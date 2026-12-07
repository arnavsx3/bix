import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import probe


class FakeCloudWatch:
    def __init__(self):
        self.calls = []

    def put_metric_data(self, **kwargs):
        self.calls.append(kwargs)


@pytest.fixture
def server():
    """A local HTTP server whose /readyz status can be changed."""

    class Handler(BaseHTTPRequestHandler):
        status = 200
        delay = 0.0

        def do_GET(self):
            if Handler.delay:
                threading.Event().wait(Handler.delay)
            self.send_response(Handler.status)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, Handler
    srv.shutdown()


def url(srv):
    return f"http://127.0.0.1:{srv.server_address[1]}/readyz"


def test_check_healthy(server):
    srv, _ = server
    result = probe.check(url(srv), timeout=2)
    assert result.healthy
    assert result.status == 200
    assert result.error is None


def test_check_503_is_unhealthy(server):
    srv, handler = server
    handler.status = 503
    result = probe.check(url(srv), timeout=2)
    assert not result.healthy
    assert result.status == 503
    assert result.error == "http_503"


def test_check_timeout_is_unhealthy(server):
    srv, handler = server
    handler.delay = 1.0
    result = probe.check(url(srv), timeout=0.2)
    assert not result.healthy
    assert result.status is None
    assert result.latency_s < 1.0


def test_check_connection_refused_is_unhealthy():
    result = probe.check("http://127.0.0.1:1/readyz", timeout=1)
    assert not result.healthy
    assert result.error


def test_check_rejects_other_schemes():
    with pytest.raises(ValueError):
        probe.check("file:///etc/passwd", timeout=1)


def test_run_checks_until_time_is_up():
    """With the module's 62-second Lambda timeout, a run makes 6 checks, at
    0, 10, ... 50 seconds, and finishes before the next run a minute later."""
    clock = {"t": 0.0}
    budget = 62.0

    def remaining():
        return budget - clock["t"]

    def sleep(seconds):
        clock["t"] += seconds

    def checker(url, timeout):
        return probe.CheckResult(False, None, 0.0, "ConnectError")

    cw = FakeCloudWatch()
    config = probe.Config(url="https://primary.test/readyz", interval=10, timeout=3)
    results = probe.run(
        config, cw, remaining, sleep=sleep, now=lambda: 1000.0, checker=checker
    )
    assert len(results) == 6
    assert len(cw.calls) == 6
    assert clock["t"] == pytest.approx(50, abs=0.1)
    # Never starts a check that could overrun the Lambda timeout.
    assert remaining() > config.timeout + probe.SAFETY_MARGIN_S


def test_publishes_high_resolution_metric():
    cw = FakeCloudWatch()
    probe.publish(cw, "bix/failover", probe.CheckResult(True, 200, 0.1, None), 1234.5)
    (call,) = cw.calls
    assert call["Namespace"] == "bix/failover"
    (datum,) = call["MetricData"]
    assert datum["MetricName"] == "PrimaryHealthy"
    assert datum["Value"] == 1.0
    assert datum["StorageResolution"] == 1
    assert datum["Timestamp"] == 1234.5

    probe.publish(cw, "bix/failover", probe.CheckResult(False, 503, 0.1, "x"), 1)
    assert cw.calls[1]["MetricData"][0]["Value"] == 0.0


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("PROBE_URL", "https://primary.test/readyz")
    monkeypatch.setenv("CHECK_INTERVAL", "5")
    config = probe.Config.from_env()
    assert config.url == "https://primary.test/readyz"
    assert config.interval == 5
    assert config.timeout == 3
    assert config.namespace == "bix/failover"
