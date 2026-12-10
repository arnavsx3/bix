"""Cuts the primary region off by moving its subnets to a deny-all ACL.

This is what AWS FIS's network disruption action does, done directly because
the account's Free plan does not include FIS (ADR 0002). Terraform creates the
deny-all ACL with no subnets; `cut` moves every listed subnet onto it.

T0, the moment of failure in every drill measurement, is the time just after
the last subnet was moved. The moves run in parallel. Run one after another in
the first AWS test, the last booking succeeded about 2.4 seconds before T0,
so the first subnets were already cut well before it. The result records when the cut
started, so reports can show its duration.

`restore` moves the subnets back. Drills never call it, because the
environment is destroyed afterwards; it exists for debugging a cut by hand.
"""

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)


class CutError(RuntimeError):
    """The cut did not cover every subnet. The drill must not continue."""


@dataclass(frozen=True)
class Association:
    subnet_id: str
    association_id: str
    acl_id: str


@dataclass(frozen=True)
class CutResult:
    t0: float
    fault_acl_id: str
    # Just before the first subnet move.
    started_at: float
    # Where each subnet was before the cut, for restore().
    before: list[Association]
    # Association IDs after the cut, which restore() replaces.
    after: dict[str, str] = field(default_factory=dict)


def associations(ec2: Any, subnet_ids: list[str]) -> dict[str, Association]:
    """Current network ACL association of each subnet."""
    resp = ec2.describe_network_acls(
        Filters=[{"Name": "association.subnet-id", "Values": list(subnet_ids)}]
    )
    found: dict[str, Association] = {}
    for acl in resp["NetworkAcls"]:
        for a in acl.get("Associations", []):
            if a["SubnetId"] in subnet_ids:
                found[a["SubnetId"]] = Association(
                    subnet_id=a["SubnetId"],
                    association_id=a["NetworkAclAssociationId"],
                    acl_id=acl["NetworkAclId"],
                )
    missing = set(subnet_ids) - found.keys()
    if missing:
        raise CutError(f"no network ACL association found for {sorted(missing)}")
    return found


def cut(
    ec2: Any,
    subnet_ids: list[str],
    fault_acl_id: str,
    *,
    clock: Callable[[], float] = time.time,
    parallel: bool = True,
    verify_for_s: float = 30.0,
    verify_every_s: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> CutResult:
    """Moves every subnet to `fault_acl_id` and returns T0.

    Raises CutError if any subnet could not be moved, or is still not on the
    fault ACL after `verify_for_s` seconds of reading it back. The subnets
    that were moved stay moved. T0 does not wait for the read-back: the
    moves have taken effect when the calls return.
    """
    if not subnet_ids:
        raise CutError("no subnets to cut")
    before = associations(ec2, subnet_ids)
    after: dict[str, str] = {}
    errors: list[str] = []
    to_move = []
    for subnet_id in subnet_ids:
        current = before[subnet_id]
        if current.acl_id == fault_acl_id:
            after[subnet_id] = current.association_id
        else:
            to_move.append(current)

    def move(a: Association) -> tuple[str, str | None, str | None]:
        try:
            resp = ec2.replace_network_acl_association(
                AssociationId=a.association_id, NetworkAclId=fault_acl_id
            )
        except Exception as exc:  # noqa: BLE001 - every failure is reported together
            return a.subnet_id, None, str(exc)
        return a.subnet_id, resp["NewAssociationId"], None

    started_at = clock()
    # boto3 clients are thread-safe.
    workers = max(1, len(to_move)) if parallel else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(move, to_move))
    t0 = clock()
    for subnet_id, new_id, error in sorted(results):
        if error is not None:
            errors.append(f"{subnet_id}: {error}")
        else:
            after[subnet_id] = new_id
    if errors:
        raise CutError("cut incomplete: " + "; ".join(errors))

    # Every move succeeded. EC2's describe calls are eventually consistent,
    # so a read straight afterwards can still show the old ACL (it did for
    # half the subnets in run 48510274006). Read again before giving up.
    give_up_at = monotonic() + verify_for_s
    while True:
        now = associations(ec2, subnet_ids)
        not_cut = sorted(s for s, a in now.items() if a.acl_id != fault_acl_id)
        if not not_cut:
            break
        if monotonic() >= give_up_at:
            raise CutError(f"subnets not on the fault ACL after the cut: {not_cut}")
        log.info("ACL associations not updated yet for %s; reading again", not_cut)
        sleep(verify_every_s)
    log.info(
        "cut %d subnets onto %s at %.3f, in %.2f s",
        len(subnet_ids),
        fault_acl_id,
        t0,
        t0 - started_at,
    )
    return CutResult(
        t0=t0,
        fault_acl_id=fault_acl_id,
        started_at=started_at,
        before=list(before.values()),
        after=after,
    )


def restore(ec2: Any, result: CutResult) -> None:
    """Moves each subnet back to the ACL it had before the cut."""
    for a in result.before:
        if a.acl_id == result.fault_acl_id:
            continue
        ec2.replace_network_acl_association(
            AssociationId=result.after[a.subnet_id], NetworkAclId=a.acl_id
        )
