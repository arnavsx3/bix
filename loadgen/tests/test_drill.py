"""The drill runner against the fake two-region app, with a fake cut."""

import json
import threading
from datetime import UTC, datetime

import pytest

from bix_loadgen import drill
from bix_loadgen.drill import (
    Clients,
    DrillAborted,
    DrillConfig,
    Environment,
    workflow_timeline,
)
from bix_loadgen.fault import CutResult
from tests.fakes import FakeApp

pytestmark = pytest.mark.anyio

ENV = Environment(
    app_url="http://app.test",
    standby_url="http://standby.test",
    primary_url="http://primary.test",
    health_check_id=None,
    primary_subnet_ids=["subnet-a", "subnet-b"],
    fault_acl_id="acl-fault",
    state_machine_arn=None,
)


def fast_config(**overrides) -> DrillConfig:
    values = dict(
        drill_id="d1",
        rate=50,
        warmup_s=0.4,
        hold_s=0.2,
        timeout_s=5,
        steady_state_window_s=0.3,
        poll_s=0.05,
        meta={"git_sha": "abc1234"},
    )
    values.update(overrides)
    return DrillConfig(**values)


def fake_cut(app: FakeApp, lose: set[int]):
    """Cuts the fake primary, then fails over: read-only, then promoted.

    Bookings in `lose` disappear at the cut, like writes that never reached
    the replica.
    """

    def cut(ec2, subnet_ids, fault_acl_id, *, clock):
        assert subnet_ids == ENV.primary_subnet_ids
        assert fault_acl_id == ENV.fault_acl_id
        app.stage = "cut"
        for seq in lose:
            app.stored.pop(seq, None)
        # run_drill calls this in a worker thread, so timers, not the loop.
        for delay, stage in ((0.2, "standby_read_only"), (0.5, "standby")):
            timer = threading.Timer(delay, setattr, (app, "stage", stage))
            timer.daemon = True
            timer.start()
        now = clock()
        return CutResult(t0=now, fault_acl_id=fault_acl_id, started_at=now, before=[])

    return cut


async def test_full_drill(tmp_path, monkeypatch):
    app = FakeApp()
    monkeypatch.setattr(drill, "cut", fake_cut(app, lose={3, 4}))
    json_path, md_path = await drill.run_drill(
        ENV,
        fast_config(),
        Clients(ec2=None, stepfunctions=None, route53=None),
        tmp_path / "events.jsonl",
        tmp_path / "reports",
        transport=app.transport(),
    )
    report = json.loads(json_path.read_text())
    assert report["drill_id"] == "d1"
    assert report["meta"]["git_sha"] == "abc1234"
    rpo = report["rpo"]
    # The two the cut removed are found by the audit.
    assert rpo["missing_after_failover"] == 2
    assert {3, 4} <= set(rpo["lost_seqs"])
    # The fake's replica keeps up, but bookings committed between the last
    # primary probe and the cut are past the position that probe saw, so
    # they count as lost too (ADR 0024). With a booking every 0.02 s and a
    # probe every 0.05 s, that is only the last few.
    assert rpo["method"] == "primary_lsn_at_cut"
    assert rpo["by_method"]["replica_at_cut"] == 0
    newest = max(rpo["lost_seqs"])
    at_cut = set(rpo["lost_seqs"]) - {3, 4}
    assert len(at_cut) == rpo["missing_at_cut"] <= 10
    assert all(seq > newest - 10 for seq in at_cut)
    assert report["replication"]["primary"]["lag_bytes_at_t0"] == 0
    assert rpo["lost_bookings"] == len(rpo["lost_seqs"])
    rto = report["rto"]
    assert 0 < rto["traffic_shift_s"] <= rto["write_recovery_s"]
    assert rto["write_recovery_s"] == pytest.approx(0.5, abs=0.3)
    assert report["requests"]["failed_bookings"] > 0
    assert report["audit"]["audited_region"] == "us-west-1"
    assert md_path.read_text().startswith("# Drill d1")
    assert (tmp_path / "events.jsonl").read_text().count('"t0"') == 1


async def test_drill_counts_bookings_past_the_flush_position(tmp_path, monkeypatch):
    app = FakeApp()
    # The replica's flush position is two bookings behind the primary.
    app.replica_lag_bytes = 0x200
    monkeypatch.setattr(drill, "cut", fake_cut(app, lose=set()))
    json_path, _ = await drill.run_drill(
        ENV,
        fast_config(),
        Clients(ec2=None, stepfunctions=None, route53=None),
        None,
        tmp_path,
        transport=app.transport(),
    )
    rpo = json.loads(json_path.read_text())["rpo"]
    assert rpo["method"] == "primary_lsn_at_cut"
    # At least the two behind at the last probe; more if bookings committed
    # between that probe and the cut.
    assert rpo["missing_at_cut"] >= 2
    assert rpo["lost_bookings"] == rpo["missing_at_cut"]
    assert rpo["missing_after_failover"] == 0
    # The replay time check cannot see the difference: the fake replays
    # at the time it stores bookings.
    assert rpo["by_method"]["replica_at_cut"] == 0


async def test_drill_without_primary_url_uses_the_replay_time(tmp_path, monkeypatch):
    app = FakeApp()
    monkeypatch.setattr(drill, "cut", fake_cut(app, lose=set()))
    env = Environment(**{**ENV.__dict__, "primary_url": None})
    json_path, _ = await drill.run_drill(
        env,
        fast_config(),
        Clients(ec2=None, stepfunctions=None, route53=None),
        None,
        tmp_path,
        transport=app.transport(),
    )
    rpo = json.loads(json_path.read_text())["rpo"]
    assert rpo["method"] == "replica_at_cut"
    assert rpo["by_method"] == {"primary_lsn_at_cut": None, "replica_at_cut": 0}


async def test_aborts_before_cut_when_primary_is_unhealthy(tmp_path, monkeypatch):
    app = FakeApp()
    app.stage = "cut"  # nothing works from the start

    def must_not_cut(*args, **kwargs):
        raise AssertionError("cut must not run")

    monkeypatch.setattr(drill, "cut", must_not_cut)
    monkeypatch.setattr(drill.LoadGenerator, "write_canary", _noop)
    with pytest.raises(DrillAborted, match="steady state"):
        await drill.run_drill(
            ENV,
            fast_config(),
            Clients(ec2=None, stepfunctions=None, route53=None),
            None,
            tmp_path,
            transport=app.transport(),
        )


def test_environment_from_terraform():
    outputs = {
        "app_url": {"value": "https://app.bix.example.com"},
        "standby_url": {"value": "https://standby.bix.example.com"},
        "health_check_id": {"value": "hc-1"},
        "primary_subnet_ids": {"value": ["subnet-a"]},
        "primary_fault_acl_id": {"value": "acl-1"},
        "failover_state_machine_arn": {"value": "arn:sm"},
    }
    env = Environment.from_terraform(outputs)
    assert env.app_url == "https://app.bix.example.com"
    # Optional: environments from before ADR 0024 work without it.
    assert env.primary_url is None
    outputs["primary_url"] = {"value": "https://primary.bix.example.com"}
    assert (
        Environment.from_terraform(outputs).primary_url
        == "https://primary.bix.example.com"
    )
    assert env.primary_subnet_ids == ["subnet-a"]


def test_environment_needs_dns_and_standby():
    with pytest.raises(DrillAborted, match="app_url"):
        Environment.from_terraform({"app_url": {"value": None}})


def test_workflow_timeline():
    t0 = 1_000.0

    def at(s):
        return datetime.fromtimestamp(t0 + s, UTC)

    class FakeSfn:
        def list_executions(self, stateMachineArn, maxResults):
            return {
                "executions": [
                    {"executionArn": "old", "name": "old", "startDate": at(-500)},
                    {"executionArn": "ex1", "name": "ex1", "startDate": at(40)},
                ]
            }

        def get_execution_history(self, executionArn, maxResults):
            assert executionArn == "ex1"
            return {
                "events": [
                    {"type": "ExecutionStarted", "timestamp": at(40)},
                    {
                        "type": "TaskStateEntered",
                        "timestamp": at(40.5),
                        "stateEnteredEventDetails": {"name": "Describe replica"},
                    },
                    {"type": "TaskScheduled", "timestamp": at(40.6)},
                    {"type": "ExecutionSucceeded", "timestamp": at(400)},
                ]
            }

    timeline = workflow_timeline(FakeSfn(), "arn:sm", t0)
    assert timeline == [
        {"execution": "ex1", "event": "ExecutionStarted", "state": None, "at_s": 40.0},
        {
            "execution": "ex1",
            "event": "TaskStateEntered",
            "state": "Describe replica",
            "at_s": 40.5,
        },
        {
            "execution": "ex1",
            "event": "ExecutionSucceeded",
            "state": None,
            "at_s": 400.0,
        },
    ]
    assert workflow_timeline(None, "arn:sm", t0) == []


def test_workflow_timeline_waits_for_running_execution():
    t0 = 1_000.0
    start = datetime.fromtimestamp(t0 + 40, UTC)
    statuses = iter(["RUNNING", "RUNNING", "SUCCEEDED"])
    sleeps = []

    class FakeSfn:
        def list_executions(self, stateMachineArn, maxResults):
            status = next(statuses)
            return {
                "executions": [
                    {
                        "executionArn": "ex1",
                        "name": "ex1",
                        "startDate": start,
                        "status": status,
                    }
                ]
            }

        def get_execution_history(self, executionArn, maxResults):
            return {"events": [{"type": "ExecutionSucceeded", "timestamp": start}]}

    timeline = workflow_timeline(
        FakeSfn(), "arn:sm", t0, poll_s=5, sleep=sleeps.append, clock=lambda: 0.0
    )
    assert sleeps == [5, 5]
    assert [e["event"] for e in timeline] == ["ExecutionSucceeded"]


def test_workflow_timeline_gives_up_waiting():
    t0 = 1_000.0
    start = datetime.fromtimestamp(t0 + 40, UTC)
    now = iter([0.0, 0.0, 700.0])

    class FakeSfn:
        def list_executions(self, stateMachineArn, maxResults):
            return {
                "executions": [
                    {
                        "executionArn": "ex1",
                        "name": "ex1",
                        "startDate": start,
                        "status": "RUNNING",
                    }
                ]
            }

        def get_execution_history(self, executionArn, maxResults):
            return {"events": [{"type": "ExecutionStarted", "timestamp": start}]}

    timeline = workflow_timeline(
        FakeSfn(), "arn:sm", t0, sleep=lambda s: None, clock=lambda: next(now)
    )
    assert [e["event"] for e in timeline] == ["ExecutionStarted"]


async def _noop(self, *args, **kwargs):
    return None


async def test_recovery_waits_out_a_second_outage():
    """RDS restarts the database after promotion. Writes held only once no
    booking failed for hold_s, but the first standby write is still returned.
    """
    from bix_loadgen.drill import wait_for_recovery
    from bix_loadgen.events import Event, EventLog, Kind, Target

    def booking(at, ok):
        return Event(
            kind=Kind.BOOKING,
            sent_at=at - 0.1,
            received_at=at,
            target=Target.MAIN,
            status=201 if ok else None,
            served_by="us-west-1" if ok else None,
            seq=int(at * 10),
            confirmed=ok,
        )

    log = EventLog(None)
    for at, ok in ((101, True), (102, True), (103, False), (104, False), (105, True)):
        log.add(booking(at, ok))
    now = iter([106.0, 106.0, 120.0, 120.0])
    config = DrillConfig(drill_id="d1", hold_s=10, timeout_s=100, poll_s=0)
    got = await wait_for_recovery(log, 100.0, config, lambda: next(now))
    assert got == 101
