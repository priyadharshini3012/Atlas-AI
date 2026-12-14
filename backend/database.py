"""SQLite persistence layer for ATLAS.

Manages conversations, messages, research sessions, search history,
and the structured Evidence Ledger.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


class DatabaseError(Exception):
    """Raised when a SQLite operation fails."""


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


class Database:
    """SQLite database wrapper with schema initialization and typed helpers."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection with foreign keys and row dict access."""
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
            raise DatabaseError(f"Database operation failed: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    def init_db(self) -> None:
        """Create required tables and indexes if they do not exist."""
        schema_sql = """
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS research_sessions (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            query TEXT NOT NULL,
            requires_search INTEGER NOT NULL DEFAULT 1,
            plan_json TEXT,
            status TEXT NOT NULL DEFAULT 'running',
            iterations_used INTEGER NOT NULL DEFAULT 0,
            search_count INTEGER NOT NULL DEFAULT 0,
            sources_json TEXT,
            timeline_json TEXT,
            summary_notes TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL,
            completed_at TEXT,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            research_session_id TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
            FOREIGN KEY (research_session_id) REFERENCES research_sessions(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS search_history (
            id TEXT PRIMARY KEY,
            research_session_id TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            iteration INTEGER NOT NULL,
            query TEXT NOT NULL,
            normalized_query TEXT NOT NULL,
            result_count INTEGER NOT NULL DEFAULT 0,
            results_json TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (research_session_id) REFERENCES research_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS evidence_claims (
            id TEXT PRIMARY KEY,
            research_session_id TEXT NOT NULL,
            claim_text TEXT NOT NULL,
            verification_status TEXT NOT NULL CHECK (
                verification_status IN (
                    'Supported',
                    'Conflicting',
                    'Insufficient evidence',
                    'Unverified'
                )
            ),
            supporting_sources_json TEXT NOT NULL,
            contradicting_sources_json TEXT NOT NULL,
            source_urls_json TEXT NOT NULL,
            analysis_note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (research_session_id) REFERENCES research_sessions(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_messages_conv_created
            ON messages(conversation_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_sessions_conv_created
            ON research_sessions(conversation_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_search_session
            ON search_history(research_session_id, iteration);
        CREATE INDEX IF NOT EXISTS idx_claims_session
            ON evidence_claims(research_session_id);
        """
        with self.connect() as conn:
            conn.executescript(schema_sql)

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------
    def create_conversation(self, title: str = "New Research") -> dict[str, Any]:
        now = utc_now_iso()
        conv_id = str(uuid.uuid4())
        clean_title = (title or "New Research").strip()[:120] or "New Research"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (id, title, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (conv_id, clean_title, now, now),
            )
        return {
            "id": conv_id,
            "title": clean_title,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
        }

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.title,
                    c.created_at,
                    c.updated_at,
                    COUNT(m.id) AS message_count
                FROM conversations c
                LEFT JOIN messages m ON m.conversation_id = c.id
                GROUP BY c.id
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            conv_row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if conv_row is None:
                return None

            msg_rows = conn.execute(
                """
                SELECT id, conversation_id, role, content, research_session_id, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (conversation_id,),
            ).fetchall()

        conv = dict(conv_row)
        conv["messages"] = [dict(r) for r in msg_rows]
        return conv

    def update_conversation_title(self, conversation_id: str, title: str) -> bool:
        now = utc_now_iso()
        clean_title = (title or "New Research").strip()[:120] or "New Research"
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (clean_title, now, conversation_id),
            )
            return cur.rowcount > 0

    def touch_conversation(self, conversation_id: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )

    def delete_conversation(self, conversation_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM conversations WHERE id = ?",
                (conversation_id,),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        research_session_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        msg_id = str(uuid.uuid4())
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (id, conversation_id, role, content, research_session_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (msg_id, conversation_id, role, content, research_session_id, now),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return {
            "id": msg_id,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "research_session_id": research_session_id,
            "created_at": now,
        }

    def get_messages(self, conversation_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, conversation_id, role, content, research_session_id, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def search_messages_by_keywords(
        self,
        keywords: list[str],
        exclude_conversation_id: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant historical messages across conversations matching keywords."""
        clean_terms = [k.strip().lower() for k in keywords if len(k.strip()) >= 3][:8]
        if not clean_terms:
            return []

        clauses = ["LOWER(m.content) LIKE ?" for _ in clean_terms]
        params: list[Any] = [f"%{term}%" for term in clean_terms]
        where_sql = "(" + " OR ".join(clauses) + ")"
        if exclude_conversation_id:
            where_sql += " AND m.conversation_id != ?"
            params.append(exclude_conversation_id)
        params.append(limit)

        sql = f"""
            SELECT
                m.id,
                m.conversation_id,
                c.title AS conversation_title,
                m.role,
                m.content,
                m.research_session_id,
                m.created_at
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE {where_sql}
            ORDER BY m.created_at DESC
            LIMIT ?
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Research Sessions
    # ------------------------------------------------------------------
    def create_research_session(
        self,
        conversation_id: str,
        query: str,
        requires_search: bool = True,
        plan: dict[str, Any] | None = None,
        status: str = "running",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        session_id = str(uuid.uuid4())
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO research_sessions (
                    id, conversation_id, query, requires_search, plan_json,
                    status, iterations_used, search_count, sources_json,
                    timeline_json, summary_notes, error_message, created_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, 0, '[]', '[]', NULL, NULL, ?, NULL)
                """,
                (
                    session_id,
                    conversation_id,
                    query,
                    1 if requires_search else 0,
                    json.dumps(plan or {}),
                    status,
                    now,
                ),
            )
        return self.get_research_session(session_id) or {"id": session_id}

    def update_research_session(self, session_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_research_session(session_id)

        column_map = {
            "requires_search": lambda v: 1 if v else 0,
            "plan": lambda v: json.dumps(v or {}),
            "status": lambda v: str(v),
            "iterations_used": lambda v: int(v),
            "search_count": lambda v: int(v),
            "sources": lambda v: json.dumps(v or []),
            "timeline": lambda v: json.dumps(v or []),
            "summary_notes": lambda v: v,
            "error_message": lambda v: v,
            "completed_at": lambda v: v,
        }
        col_names = {
            "plan": "plan_json",
            "sources": "sources_json",
            "timeline": "timeline_json",
        }

        assignments: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in column_map:
                continue
            db_col = col_names.get(key, key)
            assignments.append(f"{db_col} = ?")
            values.append(column_map[key](value))

        if not assignments:
            return self.get_research_session(session_id)

        values.append(session_id)
        sql = f"UPDATE research_sessions SET {', '.join(assignments)} WHERE id = ?"
        with self.connect() as conn:
            conn.execute(sql, values)
        return self.get_research_session(session_id)

    def get_research_session(self, session_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM research_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return None

            claims_rows = conn.execute(
                """
                SELECT * FROM evidence_claims
                WHERE research_session_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (session_id,),
            ).fetchall()

            search_rows = conn.execute(
                """
                SELECT id, research_session_id, conversation_id, iteration, query,
                       normalized_query, result_count, results_json, created_at
                FROM search_history
                WHERE research_session_id = ?
                ORDER BY iteration ASC, rowid ASC
                """,
                (session_id,),
            ).fetchall()

        session = {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "query": row["query"],
            "requires_search": bool(row["requires_search"]),
            "plan": _safe_json_loads(row["plan_json"], {}),
            "status": row["status"],
            "iterations_used": row["iterations_used"],
            "search_count": row["search_count"],
            "sources": _safe_json_loads(row["sources_json"], []),
            "timeline": _safe_json_loads(row["timeline_json"], []),
            "summary_notes": row["summary_notes"],
            "error_message": row["error_message"],
            "created_at": row["created_at"],
            "completed_at": row["completed_at"],
            "evidence_ledger": [self._format_claim_row(c) for c in claims_rows],
            "search_history": [
                {
                    "id": s["id"],
                    "iteration": s["iteration"],
                    "query": s["query"],
                    "normalized_query": s["normalized_query"],
                    "result_count": s["result_count"],
                    "results": _safe_json_loads(s["results_json"], []),
                    "created_at": s["created_at"],
                }
                for s in search_rows
            ],
        }
        return session

    def get_recent_research_sessions(
        self, conversation_id: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, query, status, summary_notes, created_at, completed_at
                FROM research_sessions
                WHERE conversation_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            ).fetchall()
        sessions = []
        for r in rows:
            item = dict(r)
            item["claims"] = self.get_evidence_claims(r["id"])
            sessions.append(item)
        return sessions

    # ------------------------------------------------------------------
    # Search History
    # ------------------------------------------------------------------
    def add_search_history(
        self,
        research_session_id: str,
        conversation_id: str,
        iteration: int,
        query: str,
        normalized_query: str,
        results: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = utc_now_iso()
        record_id = str(uuid.uuid4())
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO search_history (
                    id, research_session_id, conversation_id, iteration,
                    query, normalized_query, result_count, results_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    research_session_id,
                    conversation_id,
                    iteration,
                    query,
                    normalized_query,
                    len(results),
                    json.dumps(results),
                    now,
                ),
            )
        return {
            "id": record_id,
            "research_session_id": research_session_id,
            "iteration": iteration,
            "query": query,
            "normalized_query": normalized_query,
            "result_count": len(results),
            "created_at": now,
        }

    def get_conversation_search_history(
        self, conversation_id: str, limit: int = 30
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, research_session_id, iteration, query, normalized_query, result_count, created_at
                FROM search_history
                WHERE conversation_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Evidence Ledger
    # ------------------------------------------------------------------
    @staticmethod
    def _format_claim_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "research_session_id": row["research_session_id"],
            "claim_text": row["claim_text"],
            "verification_status": row["verification_status"],
            "supporting_sources": _safe_json_loads(row["supporting_sources_json"], []),
            "contradicting_sources": _safe_json_loads(row["contradicting_sources_json"], []),
            "source_urls": _safe_json_loads(row["source_urls_json"], []),
            "analysis_note": row["analysis_note"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def replace_evidence_claims(
        self, research_session_id: str, claims: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Persist the latest Evidence Ledger snapshot for a research session."""
        valid_statuses = {
            "Supported",
            "Conflicting",
            "Insufficient evidence",
            "Unverified",
        }
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM evidence_claims WHERE research_session_id = ?",
                (research_session_id,),
            )
            for claim in claims:
                claim_id = claim.get("id") or str(uuid.uuid4())
                status = claim.get("verification_status", "Unverified")
                if status not in valid_statuses:
                    status = "Unverified"
                supporting = claim.get("supporting_sources", [])
                contradicting = claim.get("contradicting_sources", [])
                urls = claim.get("source_urls")
                if urls is None:
                    seen: list[str] = []
                    for src in supporting + contradicting:
                        u = src.get("url")
                        if u and u not in seen:
                            seen.append(u)
                    urls = seen

                conn.execute(
                    """
                    INSERT INTO evidence_claims (
                        id, research_session_id, claim_text, verification_status,
                        supporting_sources_json, contradicting_sources_json,
                        source_urls_json, analysis_note, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        claim_id,
                        research_session_id,
                        claim.get("claim_text", "").strip(),
                        status,
                        json.dumps(supporting),
                        json.dumps(contradicting),
                        json.dumps(urls),
                        claim.get("analysis_note", ""),
                        claim.get("created_at") or now,
                        now,
                    ),
                )
        return self.get_evidence_claims(research_session_id)

    def get_evidence_claims(self, research_session_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM evidence_claims
                WHERE research_session_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (research_session_id,),
            ).fetchall()
        return [self._format_claim_row(r) for r in rows]
