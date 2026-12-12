"""SQLite 本地存储。

表：
- sources：书源当前版本
- source_versions：历史版本（修复前自动备份）
- tasks：任务状态（便于刷新页面后恢复查看）

所有 SQL 均为参数化查询，避免注入。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import DB_PATH
from app.core.verification import is_source_verified

_lock = threading.RLock()
_initialized = False


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    global _initialized
    with _lock:
        if _initialized:
            return
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with get_connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL DEFAULT '',
                    group_name TEXT DEFAULT '',
                    book_source TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    verified INTEGER NOT NULL DEFAULT 0,
                    source_type TEXT NOT NULL DEFAULT 'generated',
                    warnings TEXT DEFAULT '[]',
                    report TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_test_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS source_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    book_source TEXT NOT NULL,
                    report TEXT,
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_source_versions_source
                    ON source_versions(source_id, version DESC);
                """
            )
        _initialized = True


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for key in ("book_source", "report", "warnings"):
        if key in data and isinstance(data[key], str):
            try:
                data[key] = json.loads(data[key])
            except json.JSONDecodeError:
                data[key] = {} if key != "warnings" else []
    if "verified" in data:
        # 旧数据库中的标记也必须服从当前标准；草稿保持未验证。
        data["verified"] = bool(data["verified"]) and is_source_verified(
            data.get("book_source") or {}, data.get("report")
        )
        data["status"] = "verified" if data["verified"] else "draft"
    return data


class SourceRepository:
    def __init__(self) -> None:
        init_db()

    # ------------------------------------------------------------------
    def upsert(
        self,
        book_source: dict,
        *,
        report: dict | None = None,
        warnings: list[str] | None = None,
        source_type: str = "generated",
        status: str | None = None,
        note: str = "",
    ) -> int:
        url = str(book_source.get("bookSourceUrl", "")).strip()
        name = str(book_source.get("bookSourceName", "")).strip()
        group = str(book_source.get("bookSourceGroup", "")).strip()
        verified = status != "draft" and is_source_verified(book_source, report)
        status = "verified" if verified else "draft"
        now = _now()
        with _lock, get_connection() as conn:
            existing = conn.execute(
                "SELECT id FROM sources WHERE url = ?", (url,)
            ).fetchone()
            if existing:
                source_id = int(existing["id"])
                # 修改前保存历史版本
                self._snapshot(conn, source_id, note or "更新前自动备份")
                conn.execute(
                    """UPDATE sources SET name=?, group_name=?, book_source=?, status=?,
                       verified=?, source_type=?, warnings=?, report=?, updated_at=?,
                       last_test_at=? WHERE id=?""",
                    (
                        name,
                        group,
                        json.dumps(book_source, ensure_ascii=False),
                        status,
                        int(verified),
                        source_type,
                        json.dumps(warnings or [], ensure_ascii=False),
                        json.dumps(report, ensure_ascii=False) if report else None,
                        now,
                        now if report else "",
                        source_id,
                    ),
                )
            else:
                cur = conn.execute(
                    """INSERT INTO sources
                       (url, name, group_name, book_source, status, verified, source_type,
                        warnings, report, created_at, updated_at, last_test_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        url,
                        name,
                        group,
                        json.dumps(book_source, ensure_ascii=False),
                        status,
                        int(verified),
                        source_type,
                        json.dumps(warnings or [], ensure_ascii=False),
                        json.dumps(report, ensure_ascii=False) if report else None,
                        now,
                        now,
                        now if report else "",
                    ),
                )
                source_id = int(cur.lastrowid)
                conn.execute(
                    """INSERT INTO source_versions
                       (source_id, version, book_source, report, note, created_at)
                       VALUES (?,?,?,?,?,?)""",
                    (
                        source_id,
                        1,
                        json.dumps(book_source, ensure_ascii=False),
                        json.dumps(report, ensure_ascii=False) if report else None,
                        "初始版本",
                        now,
                    ),
                )
        return source_id

    def _snapshot(self, conn: sqlite3.Connection, source_id: int, note: str) -> None:
        row = conn.execute(
            "SELECT book_source, report FROM sources WHERE id=?", (source_id,)
        ).fetchone()
        if not row:
            return
        latest = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM source_versions WHERE source_id=?",
            (source_id,),
        ).fetchone()
        version = int(latest["v"]) + 1
        conn.execute(
            """INSERT INTO source_versions
               (source_id, version, book_source, report, note, created_at)
               VALUES (?,?,?,?,?,?)""",
            (source_id, version, row["book_source"], row["report"], note, _now()),
        )

    # ------------------------------------------------------------------
    def list(self) -> list[dict]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM sources ORDER BY updated_at DESC"
            ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def get(self, source_id: int) -> dict | None:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM sources WHERE id=?", (source_id,)
            ).fetchone()
        return _row_to_dict(row) if row else None

    def delete(self, source_id: int) -> bool:
        with _lock, get_connection() as conn:
            cur = conn.execute("DELETE FROM sources WHERE id=?", (source_id,))
            return cur.rowcount > 0

    def update_status(self, source_id: int, report: dict | None) -> None:
        with _lock, get_connection() as conn:
            row = conn.execute("SELECT book_source FROM sources WHERE id=?", (source_id,)).fetchone()
            if row is None:
                return
            verified = is_source_verified(json.loads(row["book_source"]), report)
            conn.execute(
                "UPDATE sources SET verified=?, status=?, report=?, last_test_at=?, updated_at=? WHERE id=?",
                (
                    int(verified),
                    "verified" if verified else "draft",
                    json.dumps(report, ensure_ascii=False) if report else None,
                    _now(),
                    _now(),
                    source_id,
                ),
            )

    def update_book_source(
        self,
        source_id: int,
        book_source: dict,
        *,
        report: dict | None = None,
        note: str = "手动编辑",
    ) -> bool:
        """更新书源，并在更新前保存历史版本。"""
        with _lock, get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM sources WHERE id=?", (source_id,)
            ).fetchone()
            if not row:
                return False
            self._snapshot(conn, source_id, note)
            verified = is_source_verified(book_source, report)
            conn.execute(
                """UPDATE sources SET name=?, group_name=?, book_source=?, status=?,
                   verified=?, updated_at=?, report=?, last_test_at=? WHERE id=?""",
                (
                    str(book_source.get("bookSourceName", "")),
                    str(book_source.get("bookSourceGroup", "")),
                    json.dumps(book_source, ensure_ascii=False),
                    "verified" if verified else "draft",
                    int(verified),
                    _now(),
                    json.dumps(report, ensure_ascii=False) if report else None,
                    _now() if report else "",
                    source_id,
                ),
            )
            return True

    def restore_version(self, source_id: int, version: int) -> bool:
        with _lock, get_connection() as conn:
            row = conn.execute(
                "SELECT book_source FROM source_versions WHERE source_id=? AND version=?",
                (source_id, version),
            ).fetchone()
            if not row:
                return False
            self._snapshot(conn, source_id, f"恢复到 v{version} 前备份")
            book_source = row["book_source"]
            try:
                data = json.loads(book_source)
            except json.JSONDecodeError:
                return False
            conn.execute(
                """UPDATE sources SET name=?, group_name=?, book_source=?, updated_at=?,
                   status='draft', verified=0, report=NULL, last_test_at='' WHERE id=?""",
                (
                    str(data.get("bookSourceName", "")),
                    str(data.get("bookSourceGroup", "")),
                    book_source,
                    _now(),
                    source_id,
                ),
            )
            return True

    def versions(self, source_id: int) -> list[dict]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM source_versions WHERE source_id=? ORDER BY version DESC",
                (source_id,),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["book_source"] = json.loads(item["book_source"])
            except (TypeError, json.JSONDecodeError):
                item["book_source"] = {}
            out.append(item)
        return out

    # ------------------------------------------------------------------
    def save_task(self, state: dict) -> None:
        now = _now()
        with _lock, get_connection() as conn:
            conn.execute(
                """INSERT INTO tasks (id, url, status, state, created_at, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                   state=excluded.state, updated_at=excluded.updated_at""",
                (
                    state["id"],
                    state.get("url", ""),
                    state.get("status", "pending"),
                    json.dumps(state, ensure_ascii=False),
                    state.get("created_at") or now,
                    now,
                ),
            )

    def load_task(self, task_id: str) -> dict | None:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT state FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["state"])
        except json.JSONDecodeError:
            return None

    def recent_tasks(self, limit: int = 20) -> list[dict]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT state FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for row in rows:
            try:
                out.append(json.loads(row["state"]))
            except json.JSONDecodeError:
                continue
        return out


repository = SourceRepository()


def reset_for_tests(path: Path) -> None:
    """测试辅助：切换数据库文件。"""
    global repository, _initialized
    import app.core.config as config

    config.DB_PATH = path
    _initialized = False
    repository = SourceRepository()
