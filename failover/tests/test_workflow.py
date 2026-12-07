"""Tests for the Step Functions definition.

The structural tests run anywhere. The `aws` tests use the Step Functions
ValidateStateMachineDefinition and TestState APIs, which are free and create
nothing; run them with BIX_AWS_TESTS=1 and AWS credentials.
"""

import json
import os
import string
from pathlib import Path

import pytest

DEFINITION = Path(__file__).parent.parent / "workflow" / "failover.asl.json"
VALUES = {
    "replica_identifier": "bix-standby",
    "asg_name": "bix-standby-app",
    "app_count": 2,
    "app_max": 3,
    "poll_seconds": 15,
}


class TerraformTemplate(string.Template):
    """Substitutes only ${name}, like Terraform's templatefile().

    JSONPath expressions such as $.replica are left alone.
    """

    pattern = r"""
    \$(?:
      (?P<escaped>(?!))           |
      \{(?P<braced>[_a-z][_a-z0-9]*)\} |
      (?P<named>(?!))             |
      (?P<invalid>(?!))
    )
    """


def render(**overrides) -> str:
    return TerraformTemplate(DEFINITION.read_text()).substitute({**VALUES, **overrides})


def states(definition: dict) -> dict:
    """Every state, including those inside Parallel branches."""
    found = {}
    for name, state in definition["States"].items():
        found[name] = state
        for branch in state.get("Branches", []):
            found.update(states(branch))
    return found


def test_renders_to_valid_json():
    definition = json.loads(render())
    assert definition["StartAt"] == "Describe replica"
    assert definition["TimeoutSeconds"] <= 1800


def test_every_placeholder_is_filled():
    template = TerraformTemplate(DEFINITION.read_text())
    assert set(template.get_identifiers()) == set(VALUES)


def test_only_standby_region_services():
    """The workflow must not call anything that lives in the primary region."""
    for name, state in states(json.loads(render())).items():
        if state["Type"] == "Task":
            service = state["Resource"].split(":")[-2]
            assert service in {"rds", "autoscaling"}, name


def test_every_task_retries():
    for name, state in states(json.loads(render())).items():
        if state["Type"] == "Task":
            assert state.get("Retry"), f"{name} has no Retry"


def test_scale_up_uses_the_values():
    found = states(json.loads(render(app_count=4, app_max=5)))
    params = found["Scale up app servers"]["Parameters"]
    assert params == {
        "AutoScalingGroupName": "bix-standby-app",
        "MinSize": 4,
        "DesiredCapacity": 4,
        "MaxSize": 5,
    }
    assert found["Scale up only"]["Parameters"] == params


aws = pytest.mark.skipif(
    os.environ.get("BIX_AWS_TESTS") != "1", reason="set BIX_AWS_TESTS=1 to call AWS"
)


@pytest.fixture(scope="module")
def sfn():
    import boto3

    return boto3.client("stepfunctions", region_name="us-west-1")


def run_state(sfn, name, state_input, mock=None):
    kwargs = {
        "definition": render(),
        "stateName": name,
        "input": json.dumps(state_input),
    }
    if mock:
        kwargs["mock"] = mock
    return sfn.test_state(**kwargs)


@aws
@pytest.mark.aws
def test_aws_accepts_the_definition(sfn):
    result = sfn.validate_state_machine_definition(definition=render(), type="STANDARD")
    assert result["result"] == "OK", result["diagnostics"]


SOURCE = "arn:aws:rds:us-east-1:111111111111:db:bix-primary"


@aws
@pytest.mark.aws
@pytest.mark.parametrize(
    ("db", "expected"),
    [
        ({"ReadReplicaSourceDBInstanceIdentifier": SOURCE}, "Fail over"),
        ({"ReadReplicaSourceDbInstanceIdentifier": SOURCE}, "Fail over"),
        ({"DbInstanceStatus": "available"}, "Scale up only"),
    ],
)
def test_aws_skips_promotion_when_already_promoted(sfn, db, expected):
    result = run_state(sfn, "Still a replica?", {"replica": {"db": db}})
    assert result["nextState"] == expected


@aws
@pytest.mark.aws
@pytest.mark.parametrize(
    ("db", "expected"),
    [
        ({"DbInstanceStatus": "available"}, "Database promoted"),
        ({"DbInstanceStatus": "modifying"}, "Wait for promotion"),
        ({"DbInstanceStatus": "rebooting"}, "Wait for promotion"),
        (
            {
                "DbInstanceStatus": "available",
                "ReadReplicaSourceDBInstanceIdentifier": SOURCE,
            },
            "Wait for promotion",
        ),
    ],
)
def test_aws_waits_until_promoted(sfn, db, expected):
    result = run_state(sfn, "Promoted?", {"check": {"db": db}})
    assert result["nextState"] == expected


@aws
@pytest.mark.aws
def test_aws_second_promotion_is_not_an_error(sfn):
    result = run_state(
        sfn,
        "Promote replica",
        {},
        mock={
            "errorOutput": {
                "error": "Rds.InvalidDbInstanceStateException",
                "cause": "already being promoted",
            }
        },
    )
    assert result["status"] == "CAUGHT_ERROR"
    assert result["nextState"] == "Wait for promotion"
