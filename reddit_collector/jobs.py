from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Protocol

from .analysis import AutomotiveAnalyzer
from .database import Database
from .domain import CollectionSpec, CollectionStopped, ThreadResult


class Collector(Protocol):
    def discover(self, spec: CollectionSpec) -> list[Any]: ...
    def collect_submission(self, submission: Any, spec: CollectionSpec) -> ThreadResult: ...


class JobManager:
    def __init__(
        self,
        database: Database,
        collector_factory: Callable[[], Collector],
        *,
        max_workers: int = 1,
    ) -> None:
        self.database = database
        self.collector_factory = collector_factory
        self.executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="reddit-collector"
        )
    def submit(
        self, spec: CollectionSpec, *,
        collector_factory: Callable[[], Collector] | None = None,
        source: str = "reddit_oauth_praw",
    ) -> str:
        spec.validate()
        job_id = uuid.uuid4().hex
        self.database.create_job(job_id, {**spec.to_dict(), "source": source})
        self.executor.submit(self._run, job_id, spec, collector_factory or self.collector_factory)
        return job_id

    def _run(
        self, job_id: str, spec: CollectionSpec, collector_factory: Callable[[], Collector]
    ) -> None:
        self.database.start_job(job_id)
        warnings: list[str] = []
        total_comments = 0
        processed = 0
        collector = None
        stopped = None
        try:
            collector = collector_factory()
            submissions = collector.discover(spec)
            self.database.update_job_progress(
                job_id, discovered_threads=len(submissions)
            )
            for submission in submissions:
                submission_id = str(getattr(submission, "id", "unknown"))
                try:
                    # PRAW already retries transient HTTP failures. Re-running replace_more
                    # against the same tree can raise DuplicateReplaceException.
                    result = collector.collect_submission(submission, spec)
                    self.database.save_thread_result(job_id, result)
                    total_comments += len(result.comments)
                    warnings.extend(
                        f"{result.thread.id}: {warning}" for warning in result.warnings
                    )
                except CollectionStopped as exc:
                    stopped = exc
                    warnings.append(f"{submission_id}: {exc}")
                    break
                except Exception as exc:
                    warnings.append(f"{submission_id}: 采集失败（{type(exc).__name__}）。")
                processed += 1
                self.database.update_job_progress(
                    job_id,
                    processed_threads=processed,
                    collected_comments=total_comments,
                    warnings=warnings,
                )
            if submissions and not self.database.count_threads(job_id=job_id):
                if stopped:
                    raise stopped
                raise RuntimeError("未能保存搜索结果，请检查采集来源与任务警告。")
            if stopped:
                self.database.update_job_progress(job_id, warnings=warnings)
            self.database.set_job_status(job_id, "ANALYZING")
            self.database.start_analysis(job_id)
            try:
                dataset = self.database.get_analysis_dataset(job_id)
                keywords = list(spec.keywords)
                if not keywords and spec.research_keyword:
                    keywords = [spec.research_keyword]
                analysis = AutomotiveAnalyzer().analyze(
                    dataset["threads"],
                    dataset["comments"],
                    dataset["collection_results"],
                    keywords=keywords,
                )
                analysis["coverage"].update(
                    {
                        "requested_post_limit": spec.max_posts_total,
                        "discovered_thread_count": len(submissions),
                        "requested_comment_limit_per_post": spec.comment_limit_per_post,
                        "theoretical_comment_limit": (
                            spec.max_posts_total * spec.comment_limit_per_post
                        ),
                        "search_scope": list(spec.subreddits),
                        "search_sort": spec.search_sort,
                        "comment_sort": spec.comment_sort,
                        "time_filter": spec.time_filter,
                    }
                )
                analysis["collection_spec"] = spec.to_dict()
                self.database.save_analysis(job_id, analysis)
            except Exception as exc:
                analysis_error = f"自动分析失败：{exc}"
                warnings.append(analysis_error)
                self.database.update_job_progress(job_id, warnings=warnings)
                self.database.fail_analysis(job_id, str(exc))
            status = "PARTIAL" if warnings else "SUCCEEDED"
            self.database.finish_job(job_id, status)
        except Exception as exc:
            self.database.update_job_progress(job_id, warnings=warnings)
            self.database.finish_job(job_id, "FAILED", str(exc))
        finally:
            close = getattr(collector, "close", None)
            if close is not None:
                close()

    def shutdown(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=False)
