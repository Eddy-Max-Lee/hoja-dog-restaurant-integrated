import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from qwen_agent.app.models.schemas import ConversationRecord


class ConversationRepository:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    user_id TEXT,
                    mode TEXT NOT NULL,
                    model_name TEXT,
                    app_id TEXT,
                    prompt TEXT NOT NULL,
                    response TEXT NOT NULL,
                    status TEXT NOT NULL,
                    latency_ms INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.commit()

    def add(
        self,
        *,
        request_id: str,
        session_id: str,
        user_id: str | None,
        mode: str,
        model_name: str | None,
        app_id: str | None,
        prompt: str,
        response: str,
        status: str,
        latency_ms: int,
    ) -> None:
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO conversations (
                    request_id, session_id, user_id, mode, model_name, app_id,
                    prompt, response, status, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    session_id,
                    user_id,
                    mode,
                    model_name,
                    app_id,
                    prompt,
                    response,
                    status,
                    latency_ms,
                    created_at,
                ),
            )
            connection.commit()

    def list_by_session(self, session_id: str) -> list[ConversationRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT request_id, session_id, user_id, mode, model_name, app_id,
                       prompt, response, status, latency_ms, created_at
                FROM conversations
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()

        return [
            ConversationRecord(
                request_id=row["request_id"],
                session_id=row["session_id"],
                user_id=row["user_id"],
                mode=row["mode"],
                model_name=row["model_name"],
                app_id=row["app_id"],
                prompt=row["prompt"],
                response=row["response"],
                status=row["status"],
                latency_ms=row["latency_ms"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def delete_session(self, session_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE session_id = ?",
                (session_id,),
            )
            connection.commit()
        return cursor.rowcount > 0
