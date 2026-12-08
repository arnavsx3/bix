"""Run with: uv run --with boto3 --with pytest pytest scripts/tests"""

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "boot_time", Path(__file__).parent.parent / "boot_time.py"
)
boot_time = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot_time)

TARGET = boot_time.Target(
    asg_name="bix-standby-app",
    target_group_arn="arn:aws:elasticloadbalancing:us-west-1:1:targetgroup/x/y",
    boot_mode="baked",
    git_ref="abc1234",
)


class FakeClock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class FakeAws:
    """One Auto Scaling group and its target group, driven by the clock.

    A server launches `launch` seconds after a scale-up, turns healthy
    `healthy` seconds after it, and is gone `drain` seconds after a
    scale-down.
    """

    def __init__(self, clock, launch=10.0, healthy=60.0, drain=15.0, min_size=0):
        self.clock = clock
        self.launch, self.healthy, self.drain = launch, healthy, drain
        self.min_size = min_size
        self.desired = 0
        self.scaled_at = None
        self.removed_at = None
        self.count = 0
        self.calls = []

    # autoscaling
    def set_desired_capacity(
        self, AutoScalingGroupName, DesiredCapacity, HonorCooldown
    ):
        assert AutoScalingGroupName == TARGET.asg_name
        self.calls.append(DesiredCapacity)
        self.desired = DesiredCapacity
        if DesiredCapacity == 1:
            self.count += 1
            self.scaled_at, self.removed_at = self.clock.now(), None
        else:
            self.removed_at = self.clock.now()

    def _instance(self):
        now = self.clock.now()
        if self.scaled_at is None or now < self.scaled_at + self.launch:
            return None
        if self.removed_at is not None and now >= self.removed_at + self.drain:
            self.scaled_at = None
            return None
        return f"i-{self.count}"

    def describe_auto_scaling_groups(self, AutoScalingGroupNames):
        i = self._instance()
        return {
            "AutoScalingGroups": [
                {
                    "MinSize": self.min_size,
                    "DesiredCapacity": self.desired,
                    "Instances": [{"InstanceId": i}] if i else [],
                }
            ]
        }

    # elbv2
    def describe_target_health(self, TargetGroupArn):
        i = self._instance()
        if not i:
            return {"TargetHealthDescriptions": []}
        up = self.clock.now() >= self.scaled_at + self.healthy
        state = "draining" if self.removed_at else ("healthy" if up else "initial")
        return {
            "TargetHealthDescriptions": [
                {"Target": {"Id": i}, "TargetHealth": {"State": state}}
            ]
        }

    # ec2
    def describe_instances(self, InstanceIds):
        launched = datetime.fromtimestamp(self.scaled_at + self.launch, UTC)
        return {
            "Reservations": [
                {
                    "Instances": [
                        {
                            "InstanceId": InstanceIds[0],
                            "ImageId": "ami-1",
                            "InstanceType": "t4g.micro",
                            "LaunchTime": launched,
                        }
                    ]
                }
            ]
        }


def clients(aws):
    return {"autoscaling": aws, "elbv2": aws, "ec2": aws}


def test_rounds_measure_time_until_healthy():
    clock = FakeClock()
    aws = FakeAws(clock)
    rounds = boot_time.run(clients(aws), TARGET, 3, clock, log=lambda _: None)
    assert [r.instance_id for r in rounds] == ["i-1", "i-2", "i-3"]
    assert all(r.healthy_s == 60.0 for r in rounds)
    assert all(r.launch_s == 10.0 for r in rounds)
    assert aws.calls == [1, 0, 1, 0, 1, 0]
    assert (
        aws.describe_auto_scaling_groups([TARGET.asg_name])["AutoScalingGroups"][0][
            "Instances"
        ]
        == []
    )


def test_refuses_a_running_standby():
    clock = FakeClock()
    with pytest.raises(boot_time.BootTimeError, match="standby_app_count=0"):
        boot_time.run(clients(FakeAws(clock, min_size=1)), TARGET, 1, clock)


def test_timeout_scales_back_down():
    clock = FakeClock()
    aws = FakeAws(clock, healthy=5000)
    with pytest.raises(boot_time.BootTimeError, match="a healthy server"):
        boot_time.run_round(clients(aws), TARGET, clock, timeout=300)
    assert aws.calls == [1, 0]


def test_load_target_needs_the_standby():
    with pytest.raises(boot_time.BootTimeError, match="standby_asg_name"):
        boot_time.load_target({"standby_asg_name": {"value": None}})


def test_report(tmp_path):
    rounds = [
        boot_time.Round("i-1", "ami-1", "t4g.micro", 10.0, 60.0),
        boot_time.Round("i-2", "ami-1", "t4g.micro", 12.0, 70.0),
        boot_time.Round("i-3", "ami-1", "t4g.micro", 11.0, 64.0),
    ]
    report = boot_time.build_report(
        experiment_id="boot-baked-101500", target=TARGET, rounds=rounds, git_sha="abc"
    )
    assert report["kind"] == "boot_time"
    assert report["healthy_s"] == {"median": 64.0, "min": 60.0, "max": 70.0, "n": 3}
    json_path, md_path = boot_time.write_report(report, tmp_path)
    assert json.loads(json_path.read_text())["experiment_id"] == "boot-baked-101500"
    md = md_path.read_text()
    assert "| Until healthy | 64.0 | 60.0 | 70.0 | 3 |" in md
    assert "- **Boot mode:** baked" in md
