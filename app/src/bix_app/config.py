"""Settings read from environment variables.

On EC2 the systemd unit loads these from /etc/bix/app.env, which is written
at boot. Locally they come from Docker Compose or the shell.
"""

import os
import socket
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    db_sslmode: str
    region: str
    instance_id: str
    # Seconds. Kept short so a dead database fails requests and health
    # checks quickly instead of hanging them.
    db_timeout: float
    # Seconds between heartbeat writes. 0 turns the heartbeat off.
    heartbeat_interval: float = 10.0

    def conninfo_kwargs(self) -> dict[str, str | int]:
        timeout_ms = int(self.db_timeout * 1000)
        return {
            "host": self.db_host,
            "port": self.db_port,
            "dbname": self.db_name,
            "user": self.db_user,
            "password": self.db_password,
            "sslmode": self.db_sslmode,
            "application_name": "bix-app",
            "connect_timeout": max(1, round(self.db_timeout)),
            # A network ACL drops packets silently. Without these, a request
            # on an open connection waits for the kernel's TCP timeout, which
            # is minutes.
            "tcp_user_timeout": timeout_ms,
            "keepalives": 1,
            "keepalives_idle": 5,
            "keepalives_interval": 2,
            "keepalives_count": 2,
            "options": f"-c statement_timeout={timeout_ms}",
        }


def load_settings() -> Settings:
    env = os.environ
    return Settings(
        db_host=env.get("BIX_DB_HOST", "localhost"),
        db_port=int(env.get("BIX_DB_PORT", "5432")),
        db_name=env.get("BIX_DB_NAME", "bix"),
        db_user=env.get("BIX_DB_USER", "bix"),
        db_password=env.get("BIX_DB_PASSWORD", ""),
        db_sslmode=env.get("BIX_DB_SSLMODE", "prefer"),
        region=env.get("BIX_REGION", "local"),
        instance_id=env.get("BIX_INSTANCE_ID", socket.gethostname()),
        db_timeout=float(env.get("BIX_DB_TIMEOUT", "2")),
        heartbeat_interval=float(env.get("BIX_HEARTBEAT_INTERVAL", "10")),
    )
