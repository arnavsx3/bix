import boto3
import pytest
from botocore.stub import ANY, Stubber

from bix_loadgen.fault import CutError, CutResult, associations, cut, restore

SUBNETS = ["subnet-a", "subnet-b"]
DEFAULT_ACL = "acl-default"
FAULT_ACL = "acl-fault"


@pytest.fixture
def ec2():
    client = boto3.client(
        "ec2",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    with Stubber(client) as stub:
        yield client, stub
        stub.assert_no_pending_responses()


def acls(on_default: list[str], on_fault: list[str]) -> dict:
    def acl(acl_id, subnets):
        return {
            "NetworkAclId": acl_id,
            "Associations": [
                {
                    "NetworkAclAssociationId": f"aclassoc-{acl_id}-{s}",
                    "NetworkAclId": acl_id,
                    "SubnetId": s,
                }
                for s in subnets
            ],
        }

    result = []
    if on_default:
        result.append(acl(DEFAULT_ACL, on_default))
    if on_fault:
        result.append(acl(FAULT_ACL, on_fault))
    return {"NetworkAcls": result}


DESCRIBE = {"Filters": [{"Name": "association.subnet-id", "Values": SUBNETS}]}


def replace(stub, subnet, new_id):
    stub.add_response(
        "replace_network_acl_association",
        {"NewAssociationId": new_id},
        {
            "AssociationId": f"aclassoc-{DEFAULT_ACL}-{subnet}",
            "NetworkAclId": FAULT_ACL,
        },
    )


def test_cut_moves_every_subnet_and_returns_t0(ec2):
    client, stub = ec2
    stub.add_response("describe_network_acls", acls(SUBNETS, []), DESCRIBE)
    replace(stub, "subnet-a", "new-a")
    replace(stub, "subnet-b", "new-b")
    stub.add_response("describe_network_acls", acls([], SUBNETS), DESCRIBE)

    times = iter([1234.0, 1234.5])
    result = cut(client, SUBNETS, FAULT_ACL, clock=lambda: next(times), parallel=False)
    assert result.started_at == 1234.0
    assert result.t0 == 1234.5
    assert result.after == {"subnet-a": "new-a", "subnet-b": "new-b"}
    assert {a.acl_id for a in result.before} == {DEFAULT_ACL}


def test_cut_fails_if_a_subnet_could_not_be_moved(ec2):
    client, stub = ec2
    stub.add_response("describe_network_acls", acls(SUBNETS, []), DESCRIBE)
    replace(stub, "subnet-a", "new-a")
    stub.add_client_error(
        "replace_network_acl_association",
        service_error_code="UnauthorizedOperation",
        expected_params={"AssociationId": ANY, "NetworkAclId": FAULT_ACL},
    )
    with pytest.raises(CutError, match="subnet-b"):
        cut(client, SUBNETS, FAULT_ACL, parallel=False)


def test_cut_verifies_the_result(ec2):
    client, stub = ec2
    stub.add_response("describe_network_acls", acls(SUBNETS, []), DESCRIBE)
    replace(stub, "subnet-a", "new-a")
    replace(stub, "subnet-b", "new-b")
    # subnet-b somehow is still on the default ACL afterwards.
    stub.add_response(
        "describe_network_acls", acls(["subnet-b"], ["subnet-a"]), DESCRIBE
    )
    with pytest.raises(CutError, match="not on the fault ACL"):
        cut(client, SUBNETS, FAULT_ACL, parallel=False, verify_for_s=0)


def test_cut_reads_again_while_describe_is_stale(ec2):
    """EC2's describe calls are eventually consistent: run 48510274006 read
    the old ACL for half the subnets straight after moving them."""
    client, stub = ec2
    stub.add_response("describe_network_acls", acls(SUBNETS, []), DESCRIBE)
    replace(stub, "subnet-a", "new-a")
    replace(stub, "subnet-b", "new-b")
    stub.add_response(
        "describe_network_acls", acls(["subnet-b"], ["subnet-a"]), DESCRIBE
    )
    stub.add_response("describe_network_acls", acls([], SUBNETS), DESCRIBE)
    times = iter([1234.0, 1234.5])
    slept = []
    result = cut(
        client,
        SUBNETS,
        FAULT_ACL,
        clock=lambda: next(times),
        parallel=False,
        sleep=slept.append,
    )
    assert slept == [1.0]
    # T0 is when the moves returned, not when the read-back agreed.
    assert result.t0 == 1234.5
    stub.assert_no_pending_responses()


def test_cut_gives_up_when_still_not_cut(ec2):
    client, stub = ec2
    stub.add_response("describe_network_acls", acls(SUBNETS, []), DESCRIBE)
    replace(stub, "subnet-a", "new-a")
    replace(stub, "subnet-b", "new-b")
    for _ in range(3):
        stub.add_response(
            "describe_network_acls", acls(["subnet-b"], ["subnet-a"]), DESCRIBE
        )
    now = iter([0.0, 0.0, 1.0, 2.0])
    with pytest.raises(CutError, match=r"not on the fault ACL.*subnet-b"):
        cut(
            client,
            SUBNETS,
            FAULT_ACL,
            parallel=False,
            verify_for_s=2.0,
            sleep=lambda _: None,
            monotonic=lambda: next(now),
        )
    stub.assert_no_pending_responses()


def test_cut_skips_subnets_already_cut(ec2):
    client, stub = ec2
    stub.add_response(
        "describe_network_acls", acls(["subnet-b"], ["subnet-a"]), DESCRIBE
    )
    replace(stub, "subnet-b", "new-b")
    stub.add_response("describe_network_acls", acls([], SUBNETS), DESCRIBE)
    result = cut(client, SUBNETS, FAULT_ACL, parallel=False)
    assert result.after["subnet-a"] == f"aclassoc-{FAULT_ACL}-subnet-a"


def test_missing_association_is_an_error(ec2):
    client, stub = ec2
    stub.add_response("describe_network_acls", acls(["subnet-a"], []), DESCRIBE)
    with pytest.raises(CutError, match="subnet-b"):
        associations(client, SUBNETS)


def test_no_subnets_is_an_error(ec2):
    client, _ = ec2
    with pytest.raises(CutError):
        cut(client, [], FAULT_ACL, parallel=False)


def test_restore_moves_subnets_back(ec2):
    client, stub = ec2
    before = associations_from(acls(SUBNETS, []))
    result = CutResult(
        t0=1.0,
        fault_acl_id=FAULT_ACL,
        started_at=0.5,
        before=before,
        after={"subnet-a": "new-a", "subnet-b": "new-b"},
    )
    for subnet in SUBNETS:
        stub.add_response(
            "replace_network_acl_association",
            {"NewAssociationId": f"back-{subnet}"},
            {"AssociationId": f"new-{subnet[-1]}", "NetworkAclId": DEFAULT_ACL},
        )
    restore(client, result)


def associations_from(resp):
    from bix_loadgen.fault import Association

    return [
        Association(a["SubnetId"], a["NetworkAclAssociationId"], acl["NetworkAclId"])
        for acl in resp["NetworkAcls"]
        for a in acl["Associations"]
    ]


class FakeEc2:
    """Thread-safe fake that holds each move until all of them have started."""

    def __init__(self, subnets):
        import threading

        self.on_fault: set[str] = set()
        self.subnets = subnets
        self.barrier = threading.Barrier(len(subnets), timeout=5)
        self.lock = threading.Lock()

    def describe_network_acls(self, Filters):
        with self.lock:
            on_default = [s for s in self.subnets if s not in self.on_fault]
            on_fault = [s for s in self.subnets if s in self.on_fault]
        return acls(on_default, on_fault)

    def replace_network_acl_association(self, AssociationId, NetworkAclId):
        subnet = (
            AssociationId.rsplit("-", 2)[-2] + "-" + AssociationId.rsplit("-", 1)[-1]
        )
        # Raises BrokenBarrierError, and so fails the cut, unless every move
        # is in flight at the same time.
        self.barrier.wait()
        with self.lock:
            self.on_fault.add(subnet)
        return {"NewAssociationId": f"new-{subnet}"}


def test_cut_moves_subnets_in_parallel():
    subnets = ["subnet-a", "subnet-b", "subnet-c"]
    fake = FakeEc2(subnets)
    result = cut(fake, subnets, FAULT_ACL)
    assert result.after == {s: f"new-{s}" for s in subnets}
    assert result.started_at <= result.t0
