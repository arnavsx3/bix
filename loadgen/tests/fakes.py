"""A fake two-region app, as an httpx transport.

The fake moves through the stages of a failover when told to:

- primary: the primary answers and writes work.
- cut: every request fails to connect, as after the network ACL swap.
- standby_read_only: the standby answers; reads work, writes get 503.
- standby: the standby's database is promoted; writes work again.

Requests to standby.test always reach the standby. Requests to primary.test
reach the primary only in the first stage.
"""

import json

import httpx

PRIMARY = "us-east-1"
STANDBY = "us-west-1"


def lsn(value: int) -> str:
    return f"{value >> 32:X}/{value & 0xFFFFFFFF:X}"


class FakeApp:
    def __init__(self) -> None:
        self.stage = "primary"
        self.stored: dict[int, str] = {}
        self.replay_at = "2026-12-08T10:00:00+00:00"
        # The database time the fake stores new bookings at.
        self.created_at = "2026-12-08T10:00:00+00:00"
        # The primary's WAL position, which every new booking moves on, and
        # how far the replica's flush position is behind it.
        self.wal = 0x1_0000_0000
        self.replica_lag_bytes = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        standby_host = request.url.host == "standby.test"
        primary_host = request.url.host == "primary.test"
        # The primary region stays cut once the drill has cut it.
        cut = self.stage == "cut" or (primary_host and self.stage != "primary")
        if cut and not standby_host:
            raise httpx.ConnectError("cut", request=request)
        region = (
            STANDBY if standby_host or self.stage.startswith("standby") else PRIMARY
        )
        writable = region == PRIMARY or self.stage == "standby"
        path = request.url.path
        if path == "/status":
            db = {
                "writable": writable,
                "last_replay_at": None if writable else self.replay_at,
            }
            if region == PRIMARY:
                flushed = lsn(self.wal - self.replica_lag_bytes)
                db["wal_lsn"] = lsn(self.wal)
                db["replicas"] = [
                    {
                        "application_name": "standby",
                        "state": "streaming",
                        "flush_lsn": flushed,
                        "replay_lsn": flushed,
                    }
                ]
            return self._json(200, region, {"region": region, "db": db})
        if request.method == "POST" and path == "/bookings":
            if not writable:
                return self._json(503, region, {"error": "read_only"})
            body = json.loads(request.content)
            created = body["seq"] not in self.stored
            self.stored.setdefault(body["seq"], region)
            if created:
                self.wal += 0x100
            return self._json(
                201 if created else 200,
                region,
                {
                    "seq": body["seq"],
                    "created_at": self.created_at,
                    "commit_lsn": lsn(self.wal),
                },
            )
        if request.method == "GET" and path.startswith("/bookings/"):
            parts = path.split("/")
            if len(parts) == 4:
                seq = int(parts[3])
                if seq in self.stored:
                    return self._json(200, region, {"seq": seq})
                return self._json(404, region, {"error": "not_found"})
            after = int(request.url.params.get("after_seq", -1))
            limit = int(request.url.params.get("limit", 1000))
            seqs = sorted(s for s in self.stored if s > after)[:limit]
            nxt = seqs[-1] if len(seqs) == limit else None
            return self._json(200, region, {"seqs": seqs, "next_after_seq": nxt})
        return self._json(404, region, {"error": "not_found"})

    @staticmethod
    def _json(status: int, region: str, body: dict) -> httpx.Response:
        return httpx.Response(status, json=body, headers={"X-Bix-Region": region})
