from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional
import sqlite3
import threading
import time

from .models import CandidateLink, RuleTask


class RuleDatabase:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.init_schema()

    def init_schema(self) -> None:
        with self.lock, self.conn:
            self.conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    page INTEGER NOT NULL,
                    selected_language TEXT,
                    selected_url TEXT UNIQUE,
                    filename TEXT,
                    status TEXT NOT NULL DEFAULT 'identified',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    file_size INTEGER,
                    sha256 TEXT,
                    detected_language TEXT,
                    error TEXT,
                    discovered_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    downloaded_at TEXT
                );

                CREATE TABLE IF NOT EXISTS candidate_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    page INTEGER NOT NULL,
                    language TEXT NOT NULL,
                    url TEXT NOT NULL,
                    UNIQUE(rule_url, language, url)
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    message TEXT NOT NULL,
                    rule_url TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S")

    def insert_or_update_rule(self, task: RuleTask, candidates: Iterable[CandidateLink]) -> bool:
        now = self.now()
        with self.lock, self.conn:
            cur = self.conn.execute(
                """
                INSERT OR IGNORE INTO rules
                    (title, page, selected_language, selected_url, filename, status,
                     discovered_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'identified', ?, ?)
                """,
                (
                    task.title,
                    task.page,
                    task.selected_language,
                    task.selected_url,
                    task.filename,
                    now,
                    now,
                ),
            )
            inserted = cur.rowcount > 0

            if not inserted:
                self.conn.execute(
                    """
                    UPDATE rules
                    SET title=?, page=?, selected_language=?, filename=?, updated_at=?
                    WHERE selected_url=?
                    """,
                    (
                        task.title,
                        task.page,
                        task.selected_language,
                        task.filename,
                        now,
                        task.selected_url,
                    ),
                )

            for c in candidates:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO candidate_links
                        (rule_url, title, page, language, url)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (task.selected_url, task.title, task.page, c.language, c.url),
                )

            return inserted

    def set_status(self, url: str, status: str, error: Optional[str] = None) -> None:
        now = self.now()
        with self.lock, self.conn:
            self.conn.execute(
                """
                UPDATE rules
                SET status=?, error=?, updated_at=?
                WHERE selected_url=?
                """,
                (status, error, now, url),
            )

    def mark_queued(self, url: str) -> None:
        self.set_status(url, "queued")

    def mark_downloading(self, url: str) -> None:
        now = self.now()
        with self.lock, self.conn:
            self.conn.execute(
                """
                UPDATE rules
                SET status='downloading', attempts=attempts+1, updated_at=?
                WHERE selected_url=?
                """,
                (now, url),
            )

    def mark_downloaded(
        self,
        url: str,
        file_size: int,
        sha256: Optional[str],
        detected_language: Optional[str],
    ) -> None:
        now = self.now()
        with self.lock, self.conn:
            self.conn.execute(
                """
                UPDATE rules
                SET status='downloaded', file_size=?, sha256=?, detected_language=?,
                    error=NULL, updated_at=?, downloaded_at=?
                WHERE selected_url=?
                """,
                (file_size, sha256, detected_language, now, now, url),
            )

    def mark_failed(self, url: str, error: str) -> None:
        now = self.now()
        with self.lock, self.conn:
            self.conn.execute(
                """
                UPDATE rules
                SET status='failed', error=?, updated_at=?
                WHERE selected_url=?
                """,
                (error, now, url),
            )

    def add_event(self, kind: str, message: str, rule_url: Optional[str] = None) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO events (kind, message, rule_url, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (kind, message, rule_url, self.now()),
            )

    def rule_status(self, url: str) -> Optional[str]:
        with self.lock:
            row = self.conn.execute(
                "SELECT status FROM rules WHERE selected_url=?", (url,)
            ).fetchone()
            return row["status"] if row else None

    def downloaded_hash_exists(self, sha256: str, exclude_url: str) -> bool:
        with self.lock:
            row = self.conn.execute(
                """
                SELECT 1 FROM rules
                WHERE sha256=? AND selected_url<>? AND status='downloaded'
                LIMIT 1
                """,
                (sha256, exclude_url),
            ).fetchone()
            return row is not None

    def count_by_status(self) -> dict[str, int]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT status, COUNT(*) AS n FROM rules GROUP BY status"
            ).fetchall()
            return {row["status"]: row["n"] for row in rows}

    def all_rules(self) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM rules
                ORDER BY page, title
                """
            ).fetchall()

    def failed_rules(self) -> list[RuleTask]:
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT title, page, selected_language, selected_url, filename
                FROM rules
                WHERE status='failed'
                ORDER BY page, title
                """
            ).fetchall()
            return [
                RuleTask(
                    title=row["title"],
                    page=row["page"],
                    selected_language=row["selected_language"],
                    selected_url=row["selected_url"],
                    filename=row["filename"],
                )
                for row in rows
            ]

    def close(self) -> None:
        with self.lock:
            self.conn.close()
