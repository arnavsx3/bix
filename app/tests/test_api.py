import pytest
from fastapi.testclient import TestClient


def book(client: TestClient, seq: int, client_id: str = "drill-1", **extra):
    return client.post("/bookings", json={"client_id": client_id, "seq": seq, **extra})


def lsn(text: str) -> int:
    """A PostgreSQL LSN, "X/Y" in hex, as an integer."""
    high, low = text.split("/")
    return (int(high, 16) << 32) | int(low, 16)


class TestHealth:
    def test_healthz(self, client):
        r = client.get("/healthz")
        assert r.status_code == 200
        assert r.headers["X-Bix-Region"] == "test-region-1"

    def test_readyz_when_writable(self, client):
        r = client.get("/readyz")
        assert r.status_code == 200
        assert r.json() == {"ready": True, "region": "test-region-1"}

    def test_status(self, client):
        body = client.get("/status").json()
        assert body["region"] == "test-region-1"
        assert body["instance_id"] == "i-test"
        assert body["db"] == {
            "reachable": True,
            "in_recovery": False,
            "read_only": False,
            "writable": True,
            "last_replay_at": None,
            "wal_lsn": body["db"]["wal_lsn"],
            # The test database has no replicas.
            "replicas": [],
        }
        assert lsn(body["db"]["wal_lsn"]) > 0

    def test_status_wal_position_covers_bookings(self, client):
        committed = lsn(book(client, 1).json()["commit_lsn"])
        assert lsn(client.get("/status").json()["db"]["wal_lsn"]) >= committed


class TestBookings:
    def test_create_returns_201(self, client):
        r = book(client, 0, payload="seat 1A")
        assert r.status_code == 201
        body = r.json()
        assert body["client_id"] == "drill-1"
        assert body["seq"] == 0
        assert body["payload"] == "seat 1A"
        assert body["region"] == "test-region-1"
        assert body["served_by"] == "test-region-1"
        assert body["created"] is True
        assert lsn(body["commit_lsn"]) > 0

    def test_commit_lsn_is_past_the_commit(self, client, admin):
        """The position is read after the commit, so it covers the commit
        record: the WAL holds the booking up to that position."""
        first = lsn(book(client, 1).json()["commit_lsn"])
        second = lsn(book(client, 2).json()["commit_lsn"])
        assert second > first
        flushed = admin.execute("SELECT pg_current_wal_flush_lsn()::text").fetchone()
        assert lsn(flushed[0]) >= second

    def test_retry_is_idempotent(self, client):
        first = book(client, 7).json()
        r = book(client, 7, payload="different")
        assert r.status_code == 200
        body = r.json()
        assert body["created"] is False
        assert body["id"] == first["id"]
        assert body["payload"] is None

    def test_same_seq_for_other_client_is_separate(self, client):
        assert book(client, 1, client_id="a").status_code == 201
        assert book(client, 1, client_id="b").status_code == 201

    def test_get_booking(self, client):
        created = book(client, 3).json()
        r = client.get("/bookings/drill-1/3")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == created["id"]
        assert body["created"] is None
        assert body["commit_lsn"] is None

    def test_get_missing_booking(self, client):
        assert client.get("/bookings/drill-1/99").status_code == 404

    @pytest.mark.parametrize(
        "body",
        [
            {"client_id": "drill-1", "seq": -1},
            {"client_id": "has space", "seq": 1},
            {"client_id": "", "seq": 1},
            {"client_id": "x" * 65, "seq": 1},
            {"client_id": "drill-1", "seq": 1, "payload": "p" * 257},
            {"seq": 1},
        ],
    )
    def test_rejects_invalid_input(self, client, body):
        assert client.post("/bookings", json=body).status_code == 422


class TestAuditListing:
    def test_lists_seqs_in_order(self, client):
        for seq in (5, 1, 3):
            book(client, seq)
        book(client, 2, client_id="other")
        body = client.get("/bookings/drill-1").json()
        assert body == {
            "client_id": "drill-1",
            "seqs": [1, 3, 5],
            "next_after_seq": None,
        }

    def test_pages(self, client):
        for seq in range(5):
            book(client, seq)
        page1 = client.get("/bookings/drill-1", params={"limit": 2}).json()
        assert page1["seqs"] == [0, 1]
        assert page1["next_after_seq"] == 1
        page2 = client.get(
            "/bookings/drill-1", params={"limit": 2, "after_seq": 1}
        ).json()
        assert page2["seqs"] == [2, 3]
        page3 = client.get(
            "/bookings/drill-1", params={"limit": 2, "after_seq": 3}
        ).json()
        assert page3 == {"client_id": "drill-1", "seqs": [4], "next_after_seq": None}


class TestReadOnlyDatabase:
    """The standby region before promotion: reads work, writes do not."""

    def test_reads_work(self, client, read_only_client):
        book(client, 1)
        assert read_only_client.get("/bookings/drill-1/1").status_code == 200

    def test_writes_fail_with_read_only(self, read_only_client):
        r = book(read_only_client, 2)
        assert r.status_code == 503
        assert r.json() == {"error": "read_only"}
        assert r.headers["X-Bix-Region"] == "test-region-1"

    def test_status_without_monitor_privileges(self, read_only_client):
        """A user that cannot see replication details still gets an answer."""
        db = read_only_client.get("/status").json()["db"]
        assert db["replicas"] == []
        assert db["wal_lsn"] is not None

    def test_not_ready(self, read_only_client):
        r = read_only_client.get("/readyz")
        assert r.status_code == 503
        assert r.json()["ready"] is False


class TestDatabaseDown:
    """The primary region after the cut, seen from an app server."""

    def test_healthz_still_ok(self, down_client):
        assert down_client.get("/healthz").status_code == 200

    def test_not_ready(self, down_client):
        assert down_client.get("/readyz").status_code == 503

    def test_status_reports_unreachable(self, down_client):
        r = down_client.get("/status")
        assert r.status_code == 200
        assert r.json()["db"]["reachable"] is False

    def test_writes_fail_fast(self, down_client):
        r = book(down_client, 1)
        assert r.status_code == 503
        assert r.json() == {"error": "db_unavailable"}
        assert r.elapsed.total_seconds() < 5

    def test_reads_fail(self, down_client):
        assert down_client.get("/bookings/drill-1/1").status_code == 503
