# /// script
# requires-python = ">=3.13"
# dependencies = ["boto3>=1.44,<2"]
# ///
"""Finds leftover Bix resources and prunes old golden AMIs.

    uv run scripts/cleanup.py leftovers           # exit 1 if any drill resources exist
    uv run scripts/cleanup.py prune-amis --keep 2 [--dry-run]

`leftovers` lists every resource tagged project=bix in both regions, except
the long-lived bootstrap stack and the AMIs and snapshots, which prune-amis
handles. The tagging API keeps listing deleted resources for up to an hour
or so, so each EC2 and RDS entry is checked with a describe call and dropped
if it is gone. Other resource types are reported as listed.

`prune-amis` keeps the newest --keep AMIs named bix-app-* in the primary
region, and their copies in the standby region with the same names. It
deregisters every other bix-app-* AMI in both regions and deletes their
snapshots, which are what cost money.
"""

import argparse
import sys
from dataclasses import dataclass
from typing import Any

REGIONS = ("us-east-1", "us-west-1")
PRIMARY = REGIONS[0]
LONG_LIVED_STACKS = {"bootstrap", "images"}


@dataclass(frozen=True)
class Image:
    region: str
    image_id: str
    name: str
    created: str
    snapshot_ids: tuple[str, ...]


def still_exists(arn: str, ec2: Any, rds: Any) -> bool:
    """False if a describe call shows the resource is gone.

    Unknown resource types count as existing, so nothing is hidden.
    """
    from botocore.exceptions import ClientError

    parts = arn.split(":", 5)
    service, resource = parts[2], parts[5]
    kind, _, rid = resource.partition("/")
    try:
        if service == "ec2" and kind == "instance":
            res = ec2.describe_instances(InstanceIds=[rid])["Reservations"]
            states = [i["State"]["Name"] for r in res for i in r["Instances"]]
            return any(s != "terminated" for s in states)
        if service == "ec2" and kind == "natgateway":
            gws = ec2.describe_nat_gateways(NatGatewayIds=[rid])["NatGateways"]
            return any(g["State"] != "deleted" for g in gws)
        if service == "ec2" and kind == "network-interface":
            ec2.describe_network_interfaces(NetworkInterfaceIds=[rid])
        elif service == "ec2" and kind == "security-group":
            ec2.describe_security_groups(GroupIds=[rid])
        elif service == "ec2" and kind == "security-group-rule":
            rules = ec2.describe_security_group_rules(SecurityGroupRuleIds=[rid])
            return bool(rules["SecurityGroupRules"])
        elif service == "ec2" and kind == "volume":
            ec2.describe_volumes(VolumeIds=[rid])
        elif service == "rds" and resource.startswith("snapshot:"):
            rds.describe_db_snapshots(DBSnapshotIdentifier=resource.split(":", 1)[1])
        else:
            return True
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        # For example InvalidInstanceID.NotFound or DBSnapshotNotFound.
        if "NotFound" in code:
            return False
        raise
    return True


def leftovers(
    tagging_clients: dict[str, Any],
    exists: Any = None,
) -> list[str]:
    """Tagged drill resources that still exist. `exists(region, arn)` checks."""
    found = []
    for region, client in tagging_clients.items():
        paginator = client.get_paginator("get_resources")
        for page in paginator.paginate(
            TagFilters=[{"Key": "project", "Values": ["bix"]}]
        ):
            for r in page["ResourceTagMappingList"]:
                tags = {t["Key"]: t["Value"] for t in r.get("Tags", [])}
                if tags.get("stack") in LONG_LIVED_STACKS:
                    continue
                if exists is not None and not exists(region, r["ResourceARN"]):
                    continue
                found.append(
                    f"{region} {r['ResourceARN']} session={tags.get('session', '?')}"
                )
    return sorted(found)


def images(ec2: Any, region: str) -> list[Image]:
    resp = ec2.describe_images(
        Owners=["self"], Filters=[{"Name": "name", "Values": ["bix-app-*"]}]
    )
    return [
        Image(
            region=region,
            image_id=i["ImageId"],
            name=i["Name"],
            created=i["CreationDate"],
            snapshot_ids=tuple(
                m["Ebs"]["SnapshotId"]
                for m in i.get("BlockDeviceMappings", [])
                if "Ebs" in m and "SnapshotId" in m["Ebs"]
            ),
        )
        for i in resp["Images"]
    ]


def plan_prune(by_region: dict[str, list[Image]], keep: int) -> list[Image]:
    """AMIs to delete: everything except the newest `keep` primary names."""
    newest = sorted(by_region.get(PRIMARY, []), key=lambda i: i.created, reverse=True)
    kept_names = {i.name for i in newest[:keep]}
    return [i for imgs in by_region.values() for i in imgs if i.name not in kept_names]


def prune(ec2_clients: dict[str, Any], doomed: list[Image], dry_run: bool) -> None:
    for image in doomed:
        verb = "would delete" if dry_run else "deleting"
        print(
            f"{verb} {image.region} {image.image_id} {image.name} {image.snapshot_ids}"
        )
        if dry_run:
            continue
        ec2 = ec2_clients[image.region]
        ec2.deregister_image(ImageId=image.image_id)
        for snapshot_id in image.snapshot_ids:
            ec2.delete_snapshot(SnapshotId=snapshot_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("leftovers", help="list drill resources that still exist")
    pr = sub.add_parser("prune-amis", help="delete all but the newest golden AMIs")
    pr.add_argument("--keep", type=int, default=2)
    pr.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    import boto3

    if args.command == "leftovers":
        ec2 = {r: boto3.client("ec2", region_name=r) for r in REGIONS}
        rds = {r: boto3.client("rds", region_name=r) for r in REGIONS}
        found = leftovers(
            {
                r: boto3.client("resourcegroupstaggingapi", region_name=r)
                for r in REGIONS
            },
            exists=lambda region, arn: still_exists(arn, ec2[region], rds[region]),
        )
        for line in found:
            print(line)
        print(f"{len(found)} leftover resource(s)", file=sys.stderr)
        return 1 if found else 0

    if args.keep < 1:
        parser.error("--keep must be at least 1")
    ec2 = {r: boto3.client("ec2", region_name=r) for r in REGIONS}
    doomed = plan_prune({r: images(c, r) for r, c in ec2.items()}, args.keep)
    prune(ec2, doomed, args.dry_run)
    print(
        f"{len(doomed)} AMI(s) {'to delete' if args.dry_run else 'deleted'}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
