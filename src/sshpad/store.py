import os
import sqlite3
from pathlib import Path
from typing import Optional

from sshpad.config import JumpConfig, ServerProfile, SshEndpoint


class ConnectionStore:
    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = os.environ.get("SSHPAD_DB_PATH")

        if db_path is None:
            config_dir = Path.home() / ".sshpad"
            config_dir.mkdir(parents=True, exist_ok=True)
            db_path = str(config_dir / "connections.db")
        else:
            Path(db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            db_path = str(Path(db_path).expanduser())

        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS connections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    target_host TEXT NOT NULL,
                    target_port INTEGER NOT NULL DEFAULT 22,
                    target_username TEXT NOT NULL,
                    target_key_path TEXT,
                    target_password TEXT,
                    jump_enabled INTEGER DEFAULT 0,
                    jump_host TEXT,
                    jump_port INTEGER DEFAULT 22,
                    jump_username TEXT,
                    jump_key_path TEXT,
                    jump_password TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tunnels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT,
                    profile_name TEXT NOT NULL,
                    local_host TEXT NOT NULL DEFAULT '127.0.0.1',
                    requested_local_port INTEGER NOT NULL DEFAULT 0,
                    bound_local_port INTEGER NOT NULL,
                    remote_host TEXT NOT NULL,
                    remote_port INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    approval_reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    stopped_at TIMESTAMP
                )
                """
            )
            conn.commit()

    def save(self, profile: ServerProfile) -> int:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                INSERT OR REPLACE INTO connections (
                    name,
                    target_host, target_port, target_username, target_key_path, target_password,
                    jump_enabled, jump_host, jump_port, jump_username, jump_key_path, jump_password,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    profile.name,
                    profile.target.host,
                    profile.target.port,
                    profile.target.username,
                    profile.target.key_path,
                    profile.target.password,
                    1 if profile.jump.enabled else 0,
                    profile.jump.host,
                    profile.jump.port,
                    profile.jump.username,
                    profile.jump.key_path,
                    profile.jump.password,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def load(self, name: str) -> Optional[ServerProfile]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM connections WHERE name = ?", (name,)).fetchone()
            if row is None:
                return None

            return ServerProfile(
                name=row["name"],
                target=SshEndpoint(
                    host=row["target_host"],
                    port=row["target_port"],
                    username=row["target_username"],
                    key_path=row["target_key_path"],
                    password=row["target_password"],
                ),
                jump=JumpConfig(
                    enabled=bool(row["jump_enabled"]),
                    host=row["jump_host"] or "",
                    port=row["jump_port"],
                    username=row["jump_username"] or "",
                    key_path=row["jump_key_path"],
                    password=row["jump_password"],
                ),
            )

    def list_all(self) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT id, name, target_host, target_port, target_username, jump_enabled, jump_host
                FROM connections
                ORDER BY name
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def delete(self, name: str) -> bool:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute("DELETE FROM connections WHERE name = ?", (name,))
            conn.commit()
            return cursor.rowcount > 0

    def save_tunnel(
        self,
        profile_name: str,
        remote_host: str,
        remote_port: int,
        requested_local_port: int,
        bound_local_port: int,
        name: str = "",
        approval_reason: str = "",
    ) -> int:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO tunnels (
                    name,
                    profile_name,
                    requested_local_port,
                    bound_local_port,
                    remote_host,
                    remote_port,
                    status,
                    approval_reason
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    name or None,
                    profile_name,
                    requested_local_port,
                    bound_local_port,
                    remote_host,
                    remote_port,
                    approval_reason or None,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def list_tunnels(self, active_only: bool = False) -> list[dict]:
        query = """
            SELECT id, name, profile_name, local_host, requested_local_port,
                   bound_local_port, remote_host, remote_port, status,
                   created_at, stopped_at
            FROM tunnels
        """
        params: tuple = ()
        if active_only:
            query += " WHERE status = ?"
            params = ("active",)
        query += " ORDER BY id DESC"

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def mark_tunnel_stopped(self, tunnel_id: int) -> bool:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                UPDATE tunnels
                SET status = 'stopped', stopped_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'active'
                """,
                (tunnel_id,),
            )
            conn.commit()
            return cursor.rowcount > 0
