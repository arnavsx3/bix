"""A fake two-region app, as an httpx transport.

The fake moves through the stages of a failover when told to:

- primary: the primary answers and writes work.
- cut: every request fails to connect, as after the network ACL swap.
- standby_read_only: the standby answers; reads work, writes get 503.
- standby: the standby's database is promoted; writes work again.
"""

import json

import httpx

PRIMARY = "us-east-1"
STANDBY = "us-west-1"


class FakeApp:
    def __init__(self) -> None:
        self.stage = "primary"
        self.stored: dict[int, str] = {}
        self.replay_at = "2026-12-08T10:00:00+00:00"
        # The database time the fake stores new bookings at.
        self.created_at = "2026-12-08T10:00:00+00:00"

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        standby_host = request.url.host == "standby.test"
        if self.stage == "cut" and not standby_host:
            raise httpx.ConnectError("cut", request=request)
        region = (
            STANDBY if standby_host or self.stage.startswith("standby") else PRIMARY
        )
        writable = region == PRIMARY or self.stage == "standby"
        path = request.url.path

        if path == "/status":
            return self._json(
                200,
                region,
                {
                    "region": region,
                    "db": {
                        "writable": writable,
                        "last_replay_at": None if writable else self.replay_at,
                    },
                },
            )
        if request.method == "POST" and path == "/bookings":
            if not writable:
                return self._json(503, region, {"error": "read_only"})
            body = json.loads(request.content)
            created = body["seq"] not in self.stored
            self.stored.setdefault(body["seq"], region)
            return self._json(
                201 if created else 200,
                region,
                {"seq": body["seq"], "created_at": self.created_at},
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
