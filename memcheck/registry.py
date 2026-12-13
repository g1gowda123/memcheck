"""Assertion registry and audit receipt store (YugabyteDB/Postgres + SQLite fallback)."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from memcheck.gate import DecisionReceipt
from memcheck.models import MemoryCapsule, VerificationResult

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memcheck_capsules (
    id TEXT PRIMARY KEY,
    claim TEXT NOT NULL,
    trust_tier TEXT NOT NULL,
    supersedes TEXT,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memcheck_verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capsule_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    verified_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memcheck_receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    changed_files_json TEXT NOT NULL,
    blocked_reasons_json TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

POSTGRES_SCHEMA_SQL = SCHEMA_SQL.replace(
    "id INTEGER PRIMARY KEY AUTOINCREMENT",
    "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY",
)


class RegistryBackend(Protocol):
    """Persistence interface for capsules, verifications, and gate receipts."""

    def upsert_capsule(self, capsule: MemoryCapsule) -> None: ...
    def record_verification(self, result: VerificationResult) -> None: ...
    def record_receipt(self, receipt: DecisionReceipt) -> None: ...
    def list_receipts(self, limit: int = 20) -> list[dict[str, Any]]: ...
    def health_summary(self) -> dict[str, Any]: ...


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteRegistry:
    """Zero-dependency local SQLite registry (mirrors YugabyteDB/Postgres schema)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def upsert_capsule(self, capsule: MemoryCapsule) -> None:
        self._conn.execute(
            """
            INSERT INTO memcheck_capsules (id, claim, trust_tier, supersedes, payload_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                claim = excluded.claim,
                trust_tier = excluded.trust_tier,
                supersedes = excluded.supersedes,
                payload_json = excluded.payload_json,
                updated_at = excluded.updated_at
            """,
            (
                capsule.id,
                capsule.claim,
                capsule.trust_tier.value,
                capsule.supersedes,
                json.dumps(capsule.to_dict()),
                _utc_now(),
            ),
        )
        self._conn.commit()

    def record_verification(self, result: VerificationResult) -> None:
        self._conn.execute(
            """
            INSERT INTO memcheck_verifications
                (capsule_id, commit_sha, status, reason, evidence_json, verified_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                result.capsule_id,
                result.commit_sha,
                result.status.value,
                result.reason,
                json.dumps(result.evidence),
                _utc_now(),
            ),
        )
        self._conn.commit()

    def record_receipt(self, receipt: DecisionReceipt) -> None:
        self._conn.execute(
            """
            INSERT INTO memcheck_receipts
                (decision, commit_sha, changed_files_json, blocked_reasons_json, receipt_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                receipt.decision,
                receipt.commit_sha,
                json.dumps(receipt.changed_files),
                json.dumps(receipt.blocked_reasons),
                json.dumps(receipt.to_dict()),
                _utc_now(),
            ),
        )
        self._conn.commit()

    def list_receipts(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id, decision, commit_sha, receipt_json, created_at "
            "FROM memcheck_receipts ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "decision": row["decision"],
                "commit_sha": row["commit_sha"],
                "created_at": row["created_at"],
                "receipt": json.loads(row["receipt_json"]),
            }
            for row in rows
        ]

    def health_summary(self) -> dict[str, Any]:
        cap_count = self._conn.execute("SELECT COUNT(*) FROM memcheck_capsules").fetchone()[0]
        rec_count = self._conn.execute("SELECT COUNT(*) FROM memcheck_receipts").fetchone()[0]
        blocked = self._conn.execute(
            "SELECT COUNT(*) FROM memcheck_receipts WHERE decision = 'BLOCK'"
        ).fetchone()[0]
        return {
            "capsules": cap_count,
            "receipts": rec_count,
            "blocked_receipts": blocked,
        }


class PostgresRegistry:
    """YugabyteDB / Postgres assertion registry (requires optional `psycopg`)."""

    def __init__(self, dsn: str) -> None:
        try:
            import psycopg  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "PostgresRegistry requires 'psycopg'. Install with: pip install -e '.[postgres]'"
            ) from exc
        self._conn = psycopg.connect(dsn)
        with self._conn.cursor() as cur:
            cur.execute(POSTGRES_SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def upsert_capsule(self, capsule: MemoryCapsule) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO memcheck_capsules (id, claim, trust_tier, supersedes, payload_json, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT(id) DO UPDATE SET
                    claim = EXCLUDED.claim,
                    trust_tier = EXCLUDED.trust_tier,
                    supersedes = EXCLUDED.supersedes,
                    payload_json = EXCLUDED.payload_json,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    capsule.id,
                    capsule.claim,
                    capsule.trust_tier.value,
                    capsule.supersedes,
                    json.dumps(capsule.to_dict()),
                    _utc_now(),
                ),
            )
        self._conn.commit()

    def record_verification(self, result: VerificationResult) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO memcheck_verifications
                    (capsule_id, commit_sha, status, reason, evidence_json, verified_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    result.capsule_id,
                    result.commit_sha,
                    result.status.value,
                    result.reason,
                    json.dumps(result.evidence),
                    _utc_now(),
                ),
            )
        self._conn.commit()

    def record_receipt(self, receipt: DecisionReceipt) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO memcheck_receipts
                    (decision, commit_sha, changed_files_json, blocked_reasons_json, receipt_json, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    receipt.decision,
                    receipt.commit_sha,
                    json.dumps(receipt.changed_files),
                    json.dumps(receipt.blocked_reasons),
                    json.dumps(receipt.to_dict()),
                    _utc_now(),
                ),
            )
        self._conn.commit()

    def list_receipts(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT id, decision, commit_sha, receipt_json, created_at "
                "FROM memcheck_receipts ORDER BY id DESC LIMIT %s",
                (limit,),
            )
            rows = cur.fetchall()
        return [
            {
                "id": row[0],
                "decision": row[1],
                "commit_sha": row[2],
                "created_at": row[4],
                "receipt": json.loads(row[3]),
            }
            for row in rows
        ]

    def health_summary(self) -> dict[str, Any]:
        with self._conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM memcheck_capsules")
            cap_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM memcheck_receipts")
            rec_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM memcheck_receipts WHERE decision = 'BLOCK'")
            blocked = cur.fetchone()[0]
        return {
            "capsules": cap_count,
            "receipts": rec_count,
            "blocked_receipts": blocked,
        }


def open_registry(db_path: Path | None = None) -> SQLiteRegistry | PostgresRegistry:
    """Open PostgresRegistry if MEMCHECK_DATABASE_URL is set, else SQLiteRegistry."""
    dsn = os.environ.get("MEMCHECK_DATABASE_URL", "").strip()
    if dsn:
        return PostgresRegistry(dsn)
    return SQLiteRegistry(db_path or Path(".memcheck/registry.db"))
