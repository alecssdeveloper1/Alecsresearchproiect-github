"""SQLite state: what was seen, how it was classified, what the LLM said.

All queries are parameterized; no string-built SQL.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Iterator, Optional

from .github import Repo
from .spam import Verdict
from .triage import Triage

_SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    full_name   TEXT PRIMARY KEY,
    data        TEXT NOT NULL,
    category    TEXT NOT NULL,
    reasons     TEXT NOT NULL,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prescreen (
    full_name   TEXT PRIMARY KEY REFERENCES repos(full_name),
    score       INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    model       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS triage (
    full_name   TEXT PRIMARY KEY REFERENCES repos(full_name),
    data        TEXT,
    error       TEXT,
    model       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    def upsert_repo(self, repo: Repo, verdict: Verdict) -> None:
        now = _now()
        self.db.execute(
            """INSERT INTO repos (full_name, data, category, reasons, first_seen, last_seen)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(full_name) DO UPDATE SET
                 data=excluded.data, category=excluded.category,
                 reasons=excluded.reasons, last_seen=excluded.last_seen""",
            (repo.full_name, json.dumps(asdict(repo)), verdict.category,
             json.dumps(verdict.reasons), now, now),
        )

    def commit(self) -> None:
        self.db.commit()

    def unscreened(self) -> list:
        rows = self.db.execute(
            """SELECT r.data FROM repos r
               LEFT JOIN prescreen p ON p.full_name = r.full_name
               WHERE r.category = 'ok' AND p.full_name IS NULL
               ORDER BY json_extract(r.data, '$.stars') DESC"""
        ).fetchall()
        return [_repo(d) for (d,) in rows]

    def save_prescreen(self, scores: dict, model: str) -> None:
        now = _now()
        self.db.executemany(
            """INSERT OR REPLACE INTO prescreen (full_name, score, reason, model, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            [(name, int(score), reason, model, now) for name, (score, reason) in scores.items()],
        )
        self.db.commit()

    def has_prescreen(self) -> bool:
        return self.db.execute("SELECT 1 FROM prescreen LIMIT 1").fetchone() is not None

    def untriaged(self, limit: int, min_score: Optional[int] = None) -> list:
        """Best candidates for stage 2. With prescreen scores, best score first.

        Repos whose last attempt failed (a row with data NULL) count as
        untriaged, so a transient error does not hide them for good.
        """
        if min_score is not None and self.has_prescreen():
            rows = self.db.execute(
                """SELECT r.data FROM repos r
                   JOIN prescreen p ON p.full_name = r.full_name
                   LEFT JOIN triage t ON t.full_name = r.full_name
                   WHERE r.category = 'ok' AND t.data IS NULL AND p.score >= ?
                   ORDER BY p.score DESC, json_extract(r.data, '$.stars') DESC
                   LIMIT ?""",
                (int(min_score), int(limit)),
            ).fetchall()
        else:
            rows = self.db.execute(
                """SELECT r.data FROM repos r
                   LEFT JOIN triage t ON t.full_name = r.full_name
                   WHERE r.category = 'ok' AND t.data IS NULL
                   ORDER BY json_extract(r.data, '$.stars') DESC
                   LIMIT ?""",
                (int(limit),),
            ).fetchall()
        return [_repo(d) for (d,) in rows]

    def prescreen_counts(self) -> dict:
        return dict(self.db.execute(
            "SELECT score, COUNT(*) FROM prescreen GROUP BY score").fetchall())

    def save_triage(self, full_name: str, model: str, triage: Optional[Triage],
                    error: Optional[str] = None) -> None:
        self.db.execute(
            """INSERT OR REPLACE INTO triage (full_name, data, error, model, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (full_name, triage.model_dump_json() if triage else None, error, model, _now()),
        )
        self.db.commit()

    def triaged(self) -> Iterator:
        rows = self.db.execute(
            """SELECT r.data, t.data FROM triage t JOIN repos r USING (full_name)
               WHERE t.data IS NOT NULL"""
        )
        for repo_json, triage_json in rows:
            yield _repo(repo_json), Triage.model_validate_json(triage_json)

    def all_repos(self) -> list:
        rows = self.db.execute("SELECT data, category, reasons FROM repos").fetchall()
        return [(_repo(d), Verdict(c, json.loads(r))) for d, c, r in rows]

    def counts(self) -> dict:
        return dict(self.db.execute(
            "SELECT category, COUNT(*) FROM repos GROUP BY category").fetchall())


def _repo(data: str) -> Repo:
    d = json.loads(data)
    d["topics"] = tuple(d.get("topics") or ())
    return Repo(**d)
