"""Run with: uv run --with boto3 --with pytest pytest scripts/tests"""

import importlib.util
from pathlib import Path

import boto3
import pytest
from botocore.stub import Stubber

spec = importlib.util.spec_from_file_location(
    "cleanup", Path(__file__).parent.parent / "cleanup.py"
)
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)

CREDS = {"aws_access_key_id": "test", "aws_secret_access_key": "test"}


def image(region, image_id, name, created, snaps=("snap-1",)):
    return cleanup.Image(region, image_id, name, created, tuple(snaps))


def test_plan_keeps_newest_names_in_both_regions():
    east = [
        image("us-east-1", "ami-e1", "bix-app-1", "2026-12-01T00:00:00Z"),
        image("us-east-1", "ami-e2", "bix-app-2", "2026-12-02T00:00:00Z"),
        image("us-east-1", "ami-e3", "bix-app-3", "2026-12-03T00:00:00Z"),
    ]
    west = [
        image("us-west-1", "ami-w1", "bix-app-1", "2026-12-01T01:00:00Z"),
        image("us-west-1", "ami-w3", "bix-app-3", "2026-12-03T01:00:00Z"),
        # A copy whose primary was already deleted.
        image("us-west-1", "ami-w0", "bix-app-0", "2026-11-30T01:00:00Z"),
    ]
    doomed = cleanup.plan_prune({"us-east-1": east, "us-west-1": west}, keep=2)
    assert {i.image_id for i in doomed} == {"ami-e1", "ami-w1", "ami-w0"}


def test_plan_with_no_images():
    assert cleanup.plan_prune({}, keep=2) == []


def test_prune_deregisters_and_deletes_snapshots():
    ec2 = boto3.client("ec2", region_name="us-east-1", **CREDS)
    with Stubber(ec2) as stub:
        stub.add_response("deregister_image", {}, {"ImageId": "ami-e1"})
        stub.add_response("delete_snapshot", {}, {"SnapshotId": "snap-a"})
        stub.add_response("delete_snapshot", {}, {"SnapshotId": "snap-b"})
        cleanup.prune(
            {"us-east-1": ec2},
            [
                image(
                    "us-east-1", "ami-e1", "bix-app-1", "x", snaps=("snap-a", "snap-b")
                )
            ],
            dry_run=False,
        )
        stub.assert_no_pending_responses()


def test_dry_run_changes_nothing(capsys):
    cleanup.prune({}, [image("us-east-1", "ami-e1", "bix-app-1", "x")], dry_run=True)
    assert "would delete us-east-1 ami-e1" in capsys.readouterr().out


def test_images_reads_snapshots():
    ec2 = boto3.client("ec2", region_name="us-east-1", **CREDS)
    with Stubber(ec2) as stub:
        stub.add_response(
            "describe_images",
            {
                "Images": [
                    {
                        "ImageId": "ami-1",
                        "Name": "bix-app-1",
                        "CreationDate": "2026-12-01T00:00:00Z",
                        "BlockDeviceMappings": [
                            {
                                "DeviceName": "/dev/xvda",
                                "Ebs": {"SnapshotId": "snap-1"},
                            },
                            {"DeviceName": "/dev/sdb", "VirtualName": "ephemeral0"},
                        ],
                    }
                ]
            },
            {
                "Owners": ["self"],
                "Filters": [{"Name": "name", "Values": ["bix-app-*"]}],
            },
        )
        (found,) = cleanup.images(ec2, "us-east-1")
    assert found.snapshot_ids == ("snap-1",)


@pytest.mark.parametrize(
    ("stack", "listed"),
    [("drill", True), ("bootstrap", False), ("images", False), (None, True)],
)
def test_leftovers_skips_long_lived_stacks(stack, listed):
    client = boto3.client("resourcegroupstaggingapi", region_name="us-east-1", **CREDS)
    tags = [{"Key": "project", "Value": "bix"}]
    if stack:
        tags.append({"Key": "stack", "Value": stack})
    with Stubber(client) as stub:
        stub.add_response(
            "get_resources",
            {
                "ResourceTagMappingList": [
                    {"ResourceARN": "arn:aws:ec2:x", "Tags": tags}
                ]
            },
            {"TagFilters": [{"Key": "project", "Values": ["bix"]}]},
        )
        found = cleanup.leftovers({"us-east-1": client})
    assert bool(found) == listed


def tagging_client(arns):
    client = boto3.client("resourcegroupstaggingapi", region_name="us-east-1", **CREDS)
    stub = Stubber(client)
    stub.add_response(
        "get_resources",
        {
            "ResourceTagMappingList": [
                {"ResourceARN": a, "Tags": [{"Key": "session", "Value": "s1"}]}
                for a in arns
            ]
        },
    )
    stub.activate()
    return client


INSTANCE = "arn:aws:ec2:us-east-1:1:instance/i-1"
VOLUME = "arn:aws:ec2:us-east-1:1:volume/vol-1"
SNAPSHOT = "arn:aws:rds:us-east-1:1:snapshot:rds:bix-primary-1"
BUCKET = "arn:aws:s3:::something"


def test_leftovers_drops_resources_that_are_gone():
    ec2 = boto3.client("ec2", region_name="us-east-1", **CREDS)
    rds = boto3.client("rds", region_name="us-east-1", **CREDS)
    with Stubber(ec2) as e, Stubber(rds) as r:
        e.add_response(
            "describe_instances",
            {"Reservations": [{"Instances": [{"State": {"Name": "terminated"}}]}]},
            {"InstanceIds": ["i-1"]},
        )
        e.add_client_error(
            "describe_volumes",
            service_error_code="InvalidVolume.NotFound",
            expected_params={"VolumeIds": ["vol-1"]},
        )
        r.add_client_error(
            "describe_db_snapshots",
            service_error_code="DBSnapshotNotFound",
            expected_params={"DBSnapshotIdentifier": "rds:bix-primary-1"},
        )
        found = cleanup.leftovers(
            {"us-east-1": tagging_client([INSTANCE, VOLUME, SNAPSHOT, BUCKET])},
            exists=lambda _, arn: cleanup.still_exists(arn, ec2, rds),
        )
    # Unknown types are kept, so nothing is hidden.
    assert found == [f"us-east-1 {BUCKET} session=s1"]


def test_leftovers_keeps_a_running_instance():
    ec2 = boto3.client("ec2", region_name="us-east-1", **CREDS)
    with Stubber(ec2) as e:
        e.add_response(
            "describe_instances",
            {"Reservations": [{"Instances": [{"State": {"Name": "running"}}]}]},
        )
        assert cleanup.still_exists(INSTANCE, ec2, None) is True


def test_other_errors_are_not_hidden():
    ec2 = boto3.client("ec2", region_name="us-east-1", **CREDS)
    with Stubber(ec2) as e:
        e.add_client_error(
            "describe_volumes", service_error_code="UnauthorizedOperation"
        )
        with pytest.raises(Exception, match="UnauthorizedOperation"):
            cleanup.still_exists(VOLUME, ec2, None)
