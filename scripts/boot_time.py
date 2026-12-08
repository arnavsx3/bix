# /// script
# requires-python = ">=3.13"
# dependencies = ["boto3>=1.44,<2"]
# ///
"""Experiment 3: how long a new standby server takes to serve traffic.

    terraform -chdir=infra/terraform/envs/drill output -json > /tmp/outputs.json
    uv run scripts/boot_time.py --outputs /tmp/outputs.json [--rounds 5]

Scales the standby Auto Scaling group from 0 to 1 server, times how long
until the load balancer reports the new server healthy, scales back to 0,
and repeats. The boot mode (golden AMI or configure at boot) is read from
the Terraform outputs, so the report is labelled with what was built
(ADR 0019).

Needs an environment built with standby_app_count=0 and auto_failover=false.
Writes reports/drills/<date>-boot-<mode>-<time>.json and .md.
"""

import argparse
import json
import statistics
import subprocess  # noqa: S404
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REGION = "us-west-1"
SCHEMA_VERSION = 1
KIND = "boot_time"


class BootTimeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Target:
    asg_name: str
    target_group_arn: str
    boot_mode: str
    git_ref: str


@dataclass(frozen=True)
class Round:
    instance_id: str
    image_id: str
    instance_type: str
    # Seconds after the scale-up call.
    launch_s: float
    healthy_s: float


@dataclass
class Clock:
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep


def load_target(outputs: dict[str, Any]) -> Target:
    def value(name: str) -> Any:
        v = outputs.get(name, {}).get("value")
        if v in (None, ""):
            raise BootTimeError(
                f"terraform output {name} is empty; is the standby built?"
            )
        return v

    return Target(
        asg_name=value("standby_asg_name"),
        target_group_arn=value("standby_target_group_arn"),
        boot_mode=value("standby_boot_mode"),
        git_ref=value("standby_boot_git_ref"),
    )


def asg_state(autoscaling: Any, name: str) -> tuple[int, int, list[str]]:
    groups = autoscaling.describe_auto_scaling_groups(AutoScalingGroupNames=[name])
    if not groups["AutoScalingGroups"]:
        raise BootTimeError(f"no Auto Scaling group {name}")
    g = groups["AutoScalingGroups"][0]
    return g["MinSize"], g["DesiredCapacity"], [i["InstanceId"] for i in g["Instances"]]


def targets(elbv2: Any, arn: str) -> dict[str, str]:
    resp = elbv2.describe_target_health(TargetGroupArn=arn)
    return {
        t["Target"]["Id"]: t["TargetHealth"]["State"]
        for t in resp["TargetHealthDescriptions"]
    }


def wait_until(
    check: Callable[[], Any], what: str, clock: Clock, timeout: float, poll: float
) -> Any:
    deadline = clock.now() + timeout
    while True:
        if result := check():
            return result
        if clock.now() >= deadline:
            raise BootTimeError(f"timed out after {timeout:.0f} s waiting for {what}")
        clock.sleep(poll)


def wait_for_empty(
    clients: dict[str, Any], target: Target, clock: Clock, timeout: float, poll: float
) -> None:
    def empty() -> bool:
        _, _, instances = asg_state(clients["autoscaling"], target.asg_name)
        return not instances and not targets(clients["elbv2"], target.target_group_arn)

    wait_until(empty, "the group to have no servers", clock, timeout, poll)


def run_round(
    clients: dict[str, Any],
    target: Target,
    clock: Clock,
    timeout: float = 1200,
    poll: float = 2,
) -> Round:
    autoscaling, elbv2 = clients["autoscaling"], clients["elbv2"]
    wait_for_empty(clients, target, clock, timeout=600, poll=poll)
    started = clock.now()
    autoscaling.set_desired_capacity(
        AutoScalingGroupName=target.asg_name, DesiredCapacity=1, HonorCooldown=False
    )
    try:

        def healthy_server() -> str | None:
            _, _, instances = asg_state(autoscaling, target.asg_name)
            health = targets(elbv2, target.target_group_arn)
            return next((i for i in instances if health.get(i) == "healthy"), None)

        instance_id = wait_until(
            healthy_server, "a healthy server", clock, timeout, poll
        )
        healthy_s = clock.now() - started
    finally:
        autoscaling.set_desired_capacity(
            AutoScalingGroupName=target.asg_name, DesiredCapacity=0, HonorCooldown=False
        )
    instance = clients["ec2"].describe_instances(InstanceIds=[instance_id])[
        "Reservations"
    ][0]["Instances"][0]
    return Round(
        instance_id=instance_id,
        image_id=instance["ImageId"],
        instance_type=instance["InstanceType"],
        launch_s=round(instance["LaunchTime"].timestamp() - started, 1),
        healthy_s=round(healthy_s, 1),
    )


def stats(values: list[float]) -> dict[str, float | int]:
    return {
        "median": round(statistics.median(values), 1),
        "min": min(values),
        "max": max(values),
        "n": len(values),
    }


def build_report(
    *, experiment_id: str, target: Target, rounds: list[Round], git_sha: str
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "experiment_id": experiment_id,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "meta": {
            "git_sha": git_sha,
            "settings": {
                "boot_mode": target.boot_mode,
                "configured_git_ref": target.git_ref,
                "region": REGION,
                "asg": target.asg_name,
            },
        },
        "rounds": [asdict(r) for r in rounds],
        "healthy_s": stats([r.healthy_s for r in rounds]),
        "launch_s": stats([r.launch_s for r in rounds]),
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["meta"]["settings"]
    h, la = report["healthy_s"], report["launch_s"]
    lines = [
        f"# Boot time {report['experiment_id']}",
        "",
        "Experiment 3 (ADR 0019): seconds from the scale-up call until the load",
        "balancer reports the new server healthy.",
        "",
        f"- **Boot mode:** {s['boot_mode']}",
        f"- **Region:** `{s['region']}`",
        f"- **Commit:** `{report['meta']['git_sha']}`",
        "",
        "| Measure | Median | Min | Max | Rounds |",
        "|---|---|---|---|---|",
        f"| Until healthy | {h['median']:.1f} | {h['min']:.1f} | {h['max']:.1f} "
        f"| {h['n']} |",
        f"| Until EC2 launch | {la['median']:.1f} | {la['min']:.1f} "
        f"| {la['max']:.1f} | {la['n']} |",
        "",
        "## Rounds",
        "",
        "| Round | Instance | Image | Launch (s) | Healthy (s) |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {n} | `{r['instance_id']}` | `{r['image_id']}` | {r['launch_s']:.1f} "
        f"| {r['healthy_s']:.1f} |"
        for n, r in enumerate(report["rounds"], 1)
    ]
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / f"{report['generated_at'][:10]}-{report['experiment_id']}"
    json_path, md_path = stem.with_suffix(".json"), stem.with_suffix(".md")
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def run(
    clients: dict[str, Any],
    target: Target,
    rounds: int,
    clock: Clock,
    log: Callable[[str], None] = print,
) -> list[Round]:
    min_size, desired, _ = asg_state(clients["autoscaling"], target.asg_name)
    if min_size != 0 or desired != 0:
        raise BootTimeError(
            f"{target.asg_name} has min {min_size} and desired {desired}; build the "
            "environment with standby_app_count=0"
        )
    done = []
    for n in range(1, rounds + 1):
        r = run_round(clients, target, clock)
        log(f"round {n}: {r.instance_id} healthy after {r.healthy_s:.1f} s")
        done.append(r)
    wait_for_empty(clients, target, clock, timeout=600, poll=2)
    return done


def git_sha() -> str:
    try:
        out = subprocess.run(  # noqa: S603
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--outputs", required=True, type=Path, help="terraform output -json"
    )
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--out-dir", type=Path, default=Path("reports/drills"))
    args = parser.parse_args(argv)
    if args.rounds < 1:
        parser.error("--rounds must be at least 1")

    import boto3

    try:
        target = load_target(json.loads(args.outputs.read_text()))
        clients = {
            name: boto3.client(name, region_name=REGION)
            for name in ("autoscaling", "elbv2", "ec2")
        }
        rounds = run(clients, target, args.rounds, Clock())
    except BootTimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    experiment_id = f"boot-{target.boot_mode}-{datetime.now(UTC):%H%M%S}"
    report = build_report(
        experiment_id=experiment_id, target=target, rounds=rounds, git_sha=git_sha()
    )
    for path in write_report(report, args.out_dir):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
