from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from .domain import ThreadResult

ANALYSIS_VERSION = "automotive-v2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    discovered_threads INTEGER NOT NULL DEFAULT 0,
    processed_threads INTEGER NOT NULL DEFAULT 0,
    collected_comments INTEGER NOT NULL DEFAULT 0,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT
);

CREATE TABLE IF NOT EXISTS threads (
    platform TEXT NOT NULL DEFAULT 'reddit',
    id TEXT NOT NULL,
    subreddit TEXT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    author_key TEXT,
    author_name TEXT,
    url TEXT NOT NULL,
    score INTEGER,
    created_utc REAL,
    reported_comment_count INTEGER,
    collected_at TEXT NOT NULL,
    last_job_id TEXT NOT NULL,
    PRIMARY KEY (platform, id)
);

CREATE TABLE IF NOT EXISTS comments (
    platform TEXT NOT NULL DEFAULT 'reddit',
    id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    parent_id TEXT,
    author_key TEXT,
    author_name TEXT,
    body TEXT NOT NULL,
    score INTEGER,
    created_utc REAL,
    permalink TEXT,
    depth INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    collected_at TEXT NOT NULL,
    last_job_id TEXT NOT NULL,
    PRIMARY KEY (platform, id)
);

CREATE INDEX IF NOT EXISTS idx_comments_thread ON comments(thread_id);
CREATE INDEX IF NOT EXISTS idx_comments_author ON comments(author_key);
CREATE INDEX IF NOT EXISTS idx_comments_created ON comments(created_utc);
CREATE INDEX IF NOT EXISTS idx_threads_subreddit ON threads(subreddit);

CREATE TABLE IF NOT EXISTS collection_results (
    job_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    collected_comments INTEGER NOT NULL,
    unresolved_more_count INTEGER NOT NULL,
    truncated INTEGER NOT NULL,
    warnings_json TEXT NOT NULL,
    PRIMARY KEY (job_id, thread_id)
);

CREATE TABLE IF NOT EXISTS raw_snapshots (
    job_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (job_id, thread_id)
);

CREATE TABLE IF NOT EXISTS job_analyses (
    job_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    result_json TEXT,
    started_at TEXT,
    finished_at TEXT,
    error TEXT,
    analysis_version TEXT NOT NULL DEFAULT 'automotive-v1'
);
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            connection.execute("PRAGMA optimize")

    def recover_interrupted_jobs(self) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE collection_jobs
                   SET status = 'FAILED', finished_at = ?,
                       error = '服务重启导致后台任务中断。'
                 WHERE status IN ('PENDING', 'RUNNING', 'ANALYZING')
                """,
                (utc_now(),),
            )
            connection.execute(
                """
                UPDATE job_analyses
                   SET status = 'FAILED', finished_at = ?,
                       error = '服务重启导致分析任务中断。'
                 WHERE status = 'RUNNING'
                """,
                (utc_now(),),
            )
            return cursor.rowcount

    def create_job(self, job_id: str, spec: dict[str, Any]) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO collection_jobs(id, status, spec_json, created_at)
                VALUES (?, 'PENDING', ?, ?)
                """,
                (job_id, json.dumps(spec, ensure_ascii=False), utc_now()),
            )

    def start_job(self, job_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE collection_jobs SET status = 'RUNNING', started_at = ? WHERE id = ?",
                (utc_now(), job_id),
            )

    def update_job_progress(
        self,
        job_id: str,
        *,
        discovered_threads: int | None = None,
        processed_threads: int | None = None,
        collected_comments: int | None = None,
        warnings: list[str] | None = None,
    ) -> None:
        values: dict[str, Any] = {}
        if discovered_threads is not None:
            values["discovered_threads"] = discovered_threads
        if processed_threads is not None:
            values["processed_threads"] = processed_threads
        if collected_comments is not None:
            values["collected_comments"] = collected_comments
        if warnings is not None:
            values["warnings_json"] = json.dumps(warnings, ensure_ascii=False)
        if not values:
            return
        clause = ", ".join(f"{column} = ?" for column in values)
        with self.connect() as connection:
            connection.execute(
                f"UPDATE collection_jobs SET {clause} WHERE id = ?",
                (*values.values(), job_id),
            )

    def finish_job(self, job_id: str, status: str, error: str | None = None) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE collection_jobs
                   SET status = ?, finished_at = ?, error = ?
                 WHERE id = ?
                """,
                (status, utc_now(), error, job_id),
            )

    def set_job_status(self, job_id: str, status: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE collection_jobs SET status = ? WHERE id = ?",
                (status, job_id),
            )

    def start_analysis(self, job_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO job_analyses(
                    job_id, status, result_json, started_at, finished_at, error, analysis_version
                ) VALUES (?, 'RUNNING', NULL, ?, NULL, NULL, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status='RUNNING', result_json=NULL, started_at=excluded.started_at,
                    finished_at=NULL, error=NULL, analysis_version=excluded.analysis_version
                """,
                (job_id, utc_now(), ANALYSIS_VERSION),
            )

    def save_analysis(self, job_id: str, result: dict[str, Any]) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO job_analyses(
                    job_id, status, result_json, started_at, finished_at, error, analysis_version
                ) VALUES (?, 'SUCCEEDED', ?, ?, ?, NULL, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status='SUCCEEDED', result_json=excluded.result_json,
                    finished_at=excluded.finished_at, error=NULL,
                    analysis_version=excluded.analysis_version
                """,
                (
                    job_id,
                    json.dumps(result, ensure_ascii=False),
                    utc_now(),
                    utc_now(),
                    ANALYSIS_VERSION,
                ),
            )

    def fail_analysis(self, job_id: str, error: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO job_analyses(
                    job_id, status, result_json, started_at, finished_at, error, analysis_version
                ) VALUES (?, 'FAILED', NULL, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status='FAILED', result_json=NULL,
                    finished_at=excluded.finished_at, error=excluded.error,
                    analysis_version=excluded.analysis_version
                """,
                (job_id, utc_now(), utc_now(), error, ANALYSIS_VERSION),
            )

    def get_analysis(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM job_analyses WHERE job_id = ?", (job_id,)
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        payload = result.pop("result_json", None)
        result["result"] = json.loads(payload) if payload else None
        return result

    def save_thread_result(self, job_id: str, result: ThreadResult) -> None:
        thread = result.thread
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO threads(
                    platform, id, subreddit, title, body, author_key, author_name,
                    url, score, created_utc, reported_comment_count, collected_at,
                    last_job_id
                ) VALUES ('reddit', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform, id) DO UPDATE SET
                    subreddit=excluded.subreddit, title=excluded.title,
                    body=excluded.body, author_key=excluded.author_key,
                    author_name=excluded.author_name, url=excluded.url,
                    score=excluded.score, created_utc=excluded.created_utc,
                    reported_comment_count=excluded.reported_comment_count,
                    collected_at=excluded.collected_at, last_job_id=excluded.last_job_id
                """,
                (
                    thread.id,
                    thread.subreddit,
                    thread.title,
                    thread.body,
                    thread.author_key,
                    thread.author_name,
                    thread.url,
                    thread.score,
                    thread.created_utc,
                    thread.reported_comment_count,
                    thread.collected_at,
                    job_id,
                ),
            )
            connection.executemany(
                """
                INSERT INTO comments(
                    platform, id, thread_id, parent_id, author_key, author_name,
                    body, score, created_utc, permalink, depth, is_deleted,
                    collected_at, last_job_id
                ) VALUES ('reddit', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform, id) DO UPDATE SET
                    thread_id=excluded.thread_id, parent_id=excluded.parent_id,
                    author_key=excluded.author_key, author_name=excluded.author_name,
                    body=excluded.body, score=excluded.score,
                    created_utc=excluded.created_utc, permalink=excluded.permalink,
                    depth=excluded.depth, is_deleted=excluded.is_deleted,
                    collected_at=excluded.collected_at, last_job_id=excluded.last_job_id
                """,
                [
                    (
                        comment.id,
                        comment.thread_id,
                        comment.parent_id,
                        comment.author_key,
                        comment.author_name,
                        comment.body,
                        comment.score,
                        comment.created_utc,
                        comment.permalink,
                        comment.depth,
                        int(comment.is_deleted),
                        comment.collected_at,
                        job_id,
                    )
                    for comment in result.comments
                ],
            )
            connection.execute(
                """
                INSERT OR REPLACE INTO collection_results(
                    job_id, thread_id, collected_comments, unresolved_more_count,
                    truncated, warnings_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    thread.id,
                    len(result.comments),
                    result.unresolved_more_count,
                    int(result.truncated),
                    json.dumps(result.warnings, ensure_ascii=False),
                ),
            )
            connection.execute(
                """
                INSERT OR REPLACE INTO raw_snapshots(
                    job_id, thread_id, payload_json, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    job_id,
                    thread.id,
                    json.dumps(result.raw_snapshot, ensure_ascii=False, default=str),
                    utc_now(),
                ),
            )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM collection_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return self._job_dict(row) if row else None

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM collection_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._job_dict(row) for row in rows]

    def list_threads(
        self,
        limit: int = 100,
        offset: int = 0,
        *,
        job_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if job_id:
            return self.get_analysis_dataset(
                job_id, include_comments=False,
            )["threads"][offset:offset + limit]
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT t.*,
                       COALESCE(
                           cr.collected_comments,
                           (SELECT COUNT(*) FROM comments c WHERE c.thread_id = t.id)
                       ) AS collected_comment_count,
                       (SELECT COUNT(*) FROM comments c WHERE c.thread_id = t.id)
                           AS stored_comment_count,
                       cr.unresolved_more_count,
                       cr.truncated,
                       cr.warnings_json AS result_warnings_json
                  FROM threads t
                  LEFT JOIN collection_results cr
                    ON cr.thread_id = t.id AND cr.job_id = t.last_job_id
                 ORDER BY COALESCE(t.created_utc, 0) DESC
                 LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._thread_dict(row) for row in rows]

    def count_threads(self, *, job_id: str | None = None) -> int:
        with self.connect() as connection:
            if job_id:
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS total
                      FROM collection_results
                     WHERE job_id = ?
                    """,
                    (job_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT COUNT(*) AS total FROM threads"
                ).fetchone()
        return int(row["total"] if row else 0)

    def get_thread(
        self, thread_id: str, *, job_id: str | None = None
    ) -> dict[str, Any] | None:
        if job_id:
            threads = self.get_analysis_dataset(
                job_id, thread_id=thread_id, include_comments=False,
            )["threads"]
            return threads[0] if threads else None
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT t.*,
                       COALESCE(
                           cr.collected_comments,
                           (SELECT COUNT(*) FROM comments c WHERE c.thread_id = t.id)
                       ) AS collected_comment_count,
                       (SELECT COUNT(*) FROM comments c WHERE c.thread_id = t.id)
                           AS stored_comment_count,
                       cr.unresolved_more_count,
                       cr.truncated,
                       cr.warnings_json AS result_warnings_json
                  FROM threads t
                  LEFT JOIN collection_results cr
                    ON cr.thread_id = t.id AND cr.job_id = t.last_job_id
                 WHERE t.id = ?
                """,
                (thread_id,),
            ).fetchone()
        return self._thread_dict(row) if row else None

    def list_comments(
        self,
        *,
        thread_id: str | None = None,
        author_key: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if thread_id:
            clauses.append("thread_id = ?")
            parameters.append(thread_id)
        if author_key:
            clauses.append("author_key = ?")
            parameters.append(author_key)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.extend((limit, offset))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM comments {where}
                 ORDER BY COALESCE(created_utc, 0) ASC, id ASC
                 LIMIT ? OFFSET ?
                """,
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def count_comments(
        self,
        *,
        thread_id: str | None = None,
        author_key: str | None = None,
    ) -> int:
        clauses: list[str] = []
        parameters: list[Any] = []
        if thread_id:
            clauses.append("thread_id = ?")
            parameters.append(thread_id)
        if author_key:
            clauses.append("author_key = ?")
            parameters.append(author_key)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS total FROM comments {where}", parameters
            ).fetchone()
        return int(row["total"] if row else 0)

    def list_authors(
        self,
        *,
        thread_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where = "WHERE author_key IS NOT NULL"
        parameters: list[Any] = []
        if thread_id:
            where += " AND thread_id = ?"
            parameters.append(thread_id)
        parameters.extend((limit, offset))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT author_key,
                       MAX(author_name) AS author_name,
                       COUNT(*) AS comment_count,
                       COUNT(DISTINCT thread_id) AS thread_count,
                       ROUND(AVG(COALESCE(score, 0)), 2) AS average_score,
                       SUM(COALESCE(score, 0)) AS total_score,
                       MIN(created_utc) AS first_comment_utc,
                       MAX(created_utc) AS last_comment_utc
                  FROM comments
                  {where}
                 GROUP BY author_key
                 ORDER BY comment_count DESC, total_score DESC, author_key ASC
                 LIMIT ? OFFSET ?
                """,
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def count_authors(self, *, thread_id: str | None = None) -> int:
        where = "WHERE author_key IS NOT NULL"
        parameters: list[Any] = []
        if thread_id:
            where += " AND thread_id = ?"
            parameters.append(thread_id)
        with self.connect() as connection:
            row = connection.execute(
                f"""
                SELECT COUNT(DISTINCT author_key) AS total
                  FROM comments
                  {where}
                """,
                parameters,
            ).fetchone()
        return int(row["total"] if row else 0)

    def get_raw_snapshot(
        self, thread_id: str, *, job_id: str | None = None
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            if job_id:
                row = connection.execute(
                    """
                    SELECT payload_json
                      FROM raw_snapshots
                     WHERE thread_id = ? AND job_id = ?
                    """,
                    (thread_id, job_id),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT payload_json
                      FROM raw_snapshots
                     WHERE thread_id = ?
                     ORDER BY created_at DESC
                     LIMIT 1
                    """,
                    (thread_id,),
                ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def get_analysis_dataset(
        self, job_id: str, *, thread_id: str | None = None, include_comments: bool = True
    ) -> dict[str, list[dict[str, Any]]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT rs.thread_id, rs.payload_json, rs.created_at,
                       cr.collected_comments, cr.unresolved_more_count,
                       cr.truncated, cr.warnings_json
                  FROM raw_snapshots rs
                  LEFT JOIN collection_results cr
                    ON cr.job_id = rs.job_id AND cr.thread_id = rs.thread_id
                 WHERE rs.job_id = ?
                   AND (? IS NULL OR rs.thread_id = ?)
                 ORDER BY rs.rowid ASC
                """,
                (job_id, thread_id, thread_id),
            ).fetchall()

        threads: list[dict[str, Any]] = []
        comments: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []
        for row in rows:
            snapshot = json.loads(row["payload_json"])
            submission = dict(snapshot.get("submission") or {})
            snapshot_thread_id = str(submission.get("id") or row["thread_id"])
            submission["id"] = snapshot_thread_id
            submission["source"] = snapshot.get("source", "reddit_oauth_praw")
            submission["body"] = submission.pop("selftext", submission.get("body", ""))
            submission["reported_comment_count"] = submission.pop(
                "num_comments", submission.get("reported_comment_count")
            )
            raw_comments = snapshot.get("comments") or []
            selected = raw_comments if include_comments else []
            parents = {
                str(comment.get("id")): self._bare_parent_id(comment.get("parent_id"))
                for comment in selected
            }
            for raw_comment in selected:
                comment = dict(raw_comment)
                comment["thread_id"] = snapshot_thread_id
                comment["parent_id"] = parents.get(str(comment.get("id")))
                comment.pop("author", None)
                comment.pop("author_name", None)
                comment["collected_at"] = row["created_at"]
                comment["is_deleted"] = bool(comment.get("is_deleted")) or (
                    str(comment.get("body") or "").strip().lower() in {"", "[deleted]", "[removed]"}
                )
                permalink = comment.get("permalink")
                if isinstance(permalink, str) and permalink.startswith("/r/"):
                    comment["permalink"] = f"https://www.reddit.com{permalink}"
                if "depth" not in comment:
                    seen = {str(comment.get("id")), snapshot_thread_id}
                    parent = comment["parent_id"]
                    while parent in parents and parent not in seen:
                        seen.add(parent)
                        parent = parents[parent]
                    comment["depth"] = len(seen) - 2
                comments.append(comment)
            warnings_json = row["warnings_json"]
            result = {
                "thread_id": snapshot_thread_id,
                "collected_comments": int(row["collected_comments"] or 0),
                "unresolved_more_count": int(row["unresolved_more_count"] or 0),
                "truncated": bool(row["truncated"]),
                "warnings": json.loads(warnings_json) if warnings_json else [],
            }
            submission.pop("author", None)
            submission.pop("author_name", None)
            submission.update(
                collected_at=row["created_at"],
                collected_comment_count=result["collected_comments"],
                stored_comment_count=len(raw_comments),
                unresolved_more_count=result["unresolved_more_count"],
                truncated=result["truncated"],
                warnings=result["warnings"],
            )
            threads.append(submission)
            results.append(result)
        return {"threads": threads, "comments": comments, "collection_results": results}

    @staticmethod
    def _bare_parent_id(value: str | None) -> str | None:
        return value[3:] if value and value.startswith(("t1_", "t3_")) else value

    @staticmethod
    def _job_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["spec"] = json.loads(result.pop("spec_json"))
        result["warnings"] = json.loads(result.pop("warnings_json"))
        return result

    @staticmethod
    def _thread_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        warnings_json = result.pop("result_warnings_json", None)
        result["warnings"] = json.loads(warnings_json) if warnings_json else []
        if result.get("truncated") is not None:
            result["truncated"] = bool(result["truncated"])
        return result
