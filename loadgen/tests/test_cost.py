import json

import pytest

from bix_loadgen.cli import main
from bix_loadgen.cost import CostError, is_standby, standby_cost


def resource(name, monthly):
    return {"name": name, "metadata": {}, "monthlyCost": monthly}


BREAKDOWN = {
    "version": "0.2",
    "currency": "USD",
    "projects": [
        {
            "name": "drill",
            "breakdown": {
                "resources": [
                    resource("module.compute_primary.aws_lb.this", "16.43"),
                    resource("module.network_standby[0].aws_nat_gateway.this", "35.04"),
                    resource("module.compute_standby[0].aws_lb.this", "16.43"),
                    resource(
                        "module.compute_standby[0].aws_autoscaling_group.app", "12.26"
                    ),
                    resource(
                        "module.database_standby[0].aws_db_instance.this", "13.14"
                    ),
                    resource("module.failover[0].aws_lambda_function.probe", None),
                    resource("module.monitoring[0].aws_cloudwatch_dashboard.main", "3"),
                ]
            },
        }
    ],
}


def test_sums_only_standby_modules():
    cost = standby_cost(BREAKDOWN)
    assert cost["standby_monthly_usd"] == 76.87
    assert cost["resources"] == 5


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("module.compute_standby[0].aws_lb.this", True),
        ("module.failover.aws_sfn_state_machine.failover", True),
        ("module.compute_standby_extra[0].aws_lb.this", False),
        ("module.compute_primary.aws_lb.this", False),
        ("aws_route53_record.app", False),
    ],
)
def test_is_standby(address, expected):
    assert is_standby(address) is expected


def test_rejects_other_currency():
    with pytest.raises(CostError, match="USD"):
        standby_cost({**BREAKDOWN, "currency": "EUR"})


def test_rejects_breakdown_without_standby():
    with pytest.raises(CostError, match="no standby"):
        standby_cost({"currency": "USD", "projects": [{"breakdown": None}]})


def test_cli_adds_cost_to_meta(tmp_path):
    infracost = tmp_path / "infracost.json"
    infracost.write_text(json.dumps(BREAKDOWN))
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"git_sha": "abc1234"}))
    assert main(["cost", "--infracost", str(infracost), "--meta", str(meta)]) == 0
    updated = json.loads(meta.read_text())
    assert updated["git_sha"] == "abc1234"
    assert updated["standby_cost"]["standby_monthly_usd"] == 76.87
