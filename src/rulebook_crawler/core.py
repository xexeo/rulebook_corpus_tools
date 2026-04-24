from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, Future
from pathlib import Path
from queue import Queue, Empty
from typing import Callable, Optional
from urllib import robotparser
import logging
import random
import re
import threading
import time
import json

import requests

from .config import AppConfig
from .database import RuleDatabase
from .models import RuleTask, Stats
from .parser import discover_total_pages, parse_listing_page
from .pdf_tools import validate_pdf, extract_text, detect_language
from .reporter import export_reports
from .util import atomic_replace, sha256_file


LogCallback = Callable[[str], None]
StatsCallback = Callable[[Stats], None]
TaskCallback = Callable[[RuleTask, str], None]


class CrawlController:
    def __init__(
        self,
        config: AppConfig,
        log_callback: Optional[LogCallback] = None,
        stats_callback: Optional[StatsCallback] = None,
        task_callback: Optional[TaskCallback] = None,
        logger: Optional[logging.Logger] = None,
    ):
        self.config = config
        self.config.prepare_directories()

        self.db = RuleDatabase(self.config.db_path)

        self.log_callback = log_callback
        self.stats_callback = stats_callback
        self.task_callback = task_callback
        self.logger = logger or logging.getLogger("rulebook_crawler")

        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()

        self.stats = Stats()
        self.stats_lock = threading.RLock()

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.config.crawler.user_agent})

        self.task_queue: Queue[Optional[RuleTask]] = Queue()
        self.executor = ThreadPoolExecutor(
            max_workers=self.config.download.max_concurrency,
            thread_name_prefix="download",
        )
        self.scheduler_thread: Optional[threading.Thread] = None
        self.crawler_thread: Optional[threading.Thread] = None

        self.active_futures: set[Future] = set()
        self.future_lock = threading.RLock()

        self.robots: Optional[robotparser.RobotFileParser] = None
        if self.config.crawler.obey_robots_txt:
            self._load_robots()

    def _load_robots(self) -> None:
        try:
            rp = robotparser.RobotFileParser()
            rp.set_url(self.config.base_url.rstrip("/") + "/robots.txt")
            rp.read()
            self.robots = rp
            self.log("Loaded robots.txt.")
        except Exception as exc:
            self.robots = None
            self.log(f"Could not read robots.txt, continuing: {exc}")

    def allowed_by_robots(self, url: str) -> bool:
        if self.robots is None:
            return True
        return self.robots.can_fetch(self.config.crawler.user_agent, url)

    def log(self, message: str, level: int = logging.INFO) -> None:
        self.logger.log(level, message)
        if self.log_callback:
            self.log_callback(message)

    def emit_stats(self) -> None:
        if self.stats_callback:
            with self.stats_lock:
                snapshot = Stats(**self.stats.__dict__)
            self.stats_callback(snapshot)

    def start(self, retry_failed_only: bool = False) -> None:
        self.stop_event.clear()
        self.pause_event.set()

        self.scheduler_thread = threading.Thread(
            target=self._download_scheduler,
            name="download-scheduler",
            daemon=True,
        )
        self.scheduler_thread.start()

        if retry_failed_only:
            self.crawler_thread = threading.Thread(
                target=self._enqueue_failed_only,
                name="retry-failed",
                daemon=True,
            )
        else:
            self.crawler_thread = threading.Thread(
                target=self._crawl_pages,
                name="page-crawler",
                daemon=True,
            )

        self.crawler_thread.start()

    def run_blocking(self, retry_failed_only: bool = False) -> None:
        self.start(retry_failed_only=retry_failed_only)
        if self.crawler_thread:
            self.crawler_thread.join()

        self.task_queue.join()
        self._wait_active_futures()

        if self.config.reports.enabled:
            export_reports(self.db, self.config.reports_path, self.config.reports.formats)
            self.log(f"Reports exported to {self.config.reports_path}")

    def pause(self) -> None:
        self.pause_event.clear()
        self.log("Paused.")

    def resume(self) -> None:
        self.pause_event.set()
        self.log("Resumed.")

    def stop(self) -> None:
        self.stop_event.set()
        self.pause_event.set()
        self.log("Stop requested. Active downloads may finish.")

    def shutdown(self) -> None:
        self.stop()
        self.executor.shutdown(wait=False, cancel_futures=False)
        self.db.close()

    def _wait_if_paused(self) -> None:
        while not self.stop_event.is_set():
            if self.pause_event.wait(timeout=0.5):
                return

    def _get_text(self, url: str) -> str:
        if self.config.crawler.obey_robots_txt and not self.allowed_by_robots(url):
            raise RuntimeError(f"Blocked by robots.txt: {url}")

        resp = self.session.get(
            url,
            timeout=self.config.download.timeout_seconds,
        )
        resp.raise_for_status()
        return resp.text

    def _crawl_pages(self) -> None:
        first_html = ""
        try:
            first_url = self.config.rules_url_template.format(page=1)
            first_html = self._get_text(first_url)
            total_pages = discover_total_pages(first_html)

            if self.config.end_page is not None:
                total_pages = min(total_pages, self.config.end_page)

            with self.stats_lock:
                self.stats.total_pages = total_pages
            self.emit_stats()

            empty_pages = 0
            start_page = max(1, self.config.start_page)

            for page in range(start_page, total_pages + 1):
                if self.stop_event.is_set():
                    break

                self._wait_if_paused()
                if self.stop_event.is_set():
                    break

                with self.stats_lock:
                    self.stats.current_page = page
                self.emit_stats()

                url = self.config.rules_url_template.format(page=page)
                self.log(f"Crawling listing page {page}/{total_pages}.")

                html = ""
                try:
                    html = first_html if page == 1 else self._get_text(url)
                    n = self._process_page(page, html)
                except Exception as exc:
                    self.log(f"Failed to crawl page {page}: {exc}", logging.ERROR)
                    self.db.add_event("page_failed", f"Page {page}: {exc}")
                    if self.config.crawler.save_failed_html:
                        self._save_failed_html(page, html)
                    continue

                if n == 0:
                    empty_pages += 1
                    if empty_pages >= self.config.crawler.stop_after_empty_pages:
                        self.log(
                            f"Stopping after {empty_pages} empty pages.",
                            logging.WARNING,
                        )
                        break
                else:
                    empty_pages = 0

                time.sleep(self.config.crawler.page_delay_seconds)

            self.log("Finished crawling listing pages.")
        finally:
            self.task_queue.put(None)

    def _process_page(self, page: int, html: str) -> int:
        parsed = parse_listing_page(
            html=html,
            page=page,
            base_url=self.config.base_url,
            language_priority=self.config.language_priority,
            filename_template=self.config.filename.template,
            filename_max_length=self.config.filename.max_length,
            languages_only=self.config.filters.languages_only,
        )

        count = 0
        for title in parsed.skipped_titles:
            if self._title_filtered(title):
                continue
            with self.stats_lock:
                self.stats.skipped += 1

        for task, candidates in parsed.tasks:
            if self._title_filtered(task.title):
                with self.stats_lock:
                    self.stats.skipped += 1
                continue

            inserted = self.db.insert_or_update_rule(task, candidates)
            if inserted:
                with self.stats_lock:
                    self.stats.identified += 1
                self.log(f"Identified [{task.selected_language}] {task.title}")

            status = self.db.rule_status(task.selected_url)
            output_path = self.config.downloads_path / task.filename

            if (
                self.config.download.skip_existing_files
                and output_path.exists()
                and output_path.stat().st_size >= self.config.download.min_pdf_bytes
            ):
                self.db.set_status(task.selected_url, "downloaded")
                with self.stats_lock:
                    self.stats.skipped += 1
                continue

            if status == "downloaded":
                with self.stats_lock:
                    self.stats.skipped += 1
                continue

            self.db.mark_queued(task.selected_url)
            self.task_queue.put(task)
            with self.stats_lock:
                self.stats.queued += 1
            self.emit_stats()
            count += 1

        self.emit_stats()
        return count

    def _title_filtered(self, title: str) -> bool:
        inc = self.config.filters.title_include_regex
        exc = self.config.filters.title_exclude_regex

        if inc and not re.search(inc, title, re.IGNORECASE):
            return True
        if exc and re.search(exc, title, re.IGNORECASE):
            return True
        return False

    def _save_failed_html(self, page: int, html: str) -> None:
        if not html:
            return
        p = self.config.output_path / "failed_html"
        p.mkdir(parents=True, exist_ok=True)
        (p / f"page-{page}.html").write_text(html, encoding="utf-8", errors="ignore")

    def _enqueue_failed_only(self) -> None:
        try:
            failed = self.db.failed_rules()
            self.log(f"Retrying {len(failed)} failed downloads.")
            for task in failed:
                if self.stop_event.is_set():
                    break
                self.task_queue.put(task)
                self.db.mark_queued(task.selected_url)
                with self.stats_lock:
                    self.stats.queued += 1
                self.emit_stats()
        finally:
            self.task_queue.put(None)

    def _download_scheduler(self) -> None:
        while not self.stop_event.is_set():
            self._wait_if_paused()

            try:
                task = self.task_queue.get(timeout=0.5)
            except Empty:
                self._reap_futures()
                continue

            if task is None:
                self.task_queue.task_done()
                break

            while not self.stop_event.is_set():
                self._wait_if_paused()
                self._reap_futures()

                with self.future_lock:
                    active = len(self.active_futures)
                limit = max(1, min(
                    self.config.download.initial_concurrency,
                    self.config.download.max_concurrency,
                ))

                if active < limit:
                    future = self.executor.submit(self._download_task, task)
                    with self.future_lock:
                        self.active_futures.add(future)
                    break

                time.sleep(0.1)

            self.task_queue.task_done()

        self._wait_active_futures()
        if self.config.reports.enabled:
            try:
                export_reports(self.db, self.config.reports_path, self.config.reports.formats)
                self.log(f"Reports exported to {self.config.reports_path}")
            except Exception as exc:
                self.log(f"Could not export reports: {exc}", logging.ERROR)

    def set_concurrency(self, value: int) -> None:
        value = max(1, min(value, self.config.download.max_concurrency))
        self.config.download.initial_concurrency = value
        self.log(f"Concurrency set to {value}.")

    def _reap_futures(self) -> None:
        with self.future_lock:
            done = {f for f in self.active_futures if f.done()}
            self.active_futures -= done
            active_count = len(self.active_futures)

        with self.stats_lock:
            self.stats.active_downloads = active_count
        self.emit_stats()

        for f in done:
            try:
                f.result()
            except Exception as exc:
                self.log(f"Unexpected worker failure: {exc}", logging.ERROR)

    def _wait_active_futures(self) -> None:
        while True:
            self._reap_futures()
            with self.future_lock:
                if not self.active_futures:
                    break
            time.sleep(0.2)

    def _download_task(self, task: RuleTask) -> None:
        self.emit_stats()

        if self.task_callback:
            self.task_callback(task, "downloading")

        self.db.mark_downloading(task.selected_url)
        self.log(f"Downloading [{task.selected_language}] {task.title}")

        try:
            path, sha256, detected = self._download_with_retries(task)
            size = path.stat().st_size

            duplicate = bool(sha256 and self.db.downloaded_hash_exists(sha256, task.selected_url))
            if duplicate:
                self.db.set_status(task.selected_url, "duplicate")
                with self.stats_lock:
                    self.stats.duplicate += 1
                self.log(f"Duplicate PDF detected: {task.title}")
            else:
                self.db.mark_downloaded(task.selected_url, size, sha256, detected)
                with self.stats_lock:
                    self.stats.downloaded += 1
                self.log(f"Downloaded: {task.filename}")

            if self.task_callback:
                self.task_callback(task, "downloaded" if not duplicate else "duplicate")

        except Exception as exc:
            self.db.mark_failed(task.selected_url, str(exc))
            with self.stats_lock:
                self.stats.failed += 1
            self.log(f"FAILED: {task.title}: {exc}", logging.ERROR)
            if self.task_callback:
                self.task_callback(task, "failed")

        finally:
            self.emit_stats()

    def _download_with_retries(self, task: RuleTask) -> tuple[Path, Optional[str], Optional[str]]:
        last_error: Optional[Exception] = None

        for attempt in range(1, self.config.download.retries + 2):
            if self.stop_event.is_set():
                raise RuntimeError("Stopped by user.")

            try:
                return self._single_download_attempt(task)
            except Exception as exc:
                last_error = exc
                if attempt > self.config.download.retries:
                    break

                sleep_for = (
                    self.config.download.backoff_seconds
                    * (self.config.download.backoff_multiplier ** (attempt - 1))
                )
                self.log(
                    f"Retry {attempt}/{self.config.download.retries} for "
                    f"{task.title} after error: {exc}"
                )
                time.sleep(sleep_for)

        assert last_error is not None
        raise last_error

    def _single_download_attempt(self, task: RuleTask) -> tuple[Path, Optional[str], Optional[str]]:
        if self.config.crawler.obey_robots_txt and not self.allowed_by_robots(task.selected_url):
            raise RuntimeError(f"Blocked by robots.txt: {task.selected_url}")

        delay = self.config.download.download_delay_seconds
        jitter = self.config.download.random_jitter_seconds
        if delay or jitter:
            time.sleep(delay + random.random() * jitter)

        final_path = self.config.downloads_path / task.filename
        temp_path = final_path.with_suffix(final_path.suffix + ".part")

        if (
            self.config.download.skip_existing_files
            and final_path.exists()
            and final_path.stat().st_size >= self.config.download.min_pdf_bytes
        ):
            validate_pdf(
                final_path,
                self.config.download.min_pdf_bytes,
                self.config.download.verify_pdf_header,
                self.config.download.verify_pdf_readable,
            )
            sha = sha256_file(final_path) if self.config.metadata.compute_sha256 else None
            detected = self._postprocess_pdf(task, final_path, sha)
            return final_path, sha, detected

        with self.session.get(
            task.selected_url,
            stream=True,
            timeout=self.config.download.timeout_seconds,
        ) as resp:
            resp.raise_for_status()

            content_type = resp.headers.get("Content-Type", "").lower()
            if "pdf" not in content_type and ".pdf" not in task.selected_url.lower():
                raise RuntimeError(f"Unexpected content type: {content_type}")

            with temp_path.open("wb") as f:
                for chunk in resp.iter_content(
                    chunk_size=self.config.download.chunk_size_kb * 1024
                ):
                    if self.stop_event.is_set():
                        raise RuntimeError("Stopped by user.")
                    if chunk:
                        f.write(chunk)

        validate_pdf(
            temp_path,
            self.config.download.min_pdf_bytes,
            self.config.download.verify_pdf_header,
            self.config.download.verify_pdf_readable,
        )

        atomic_replace(temp_path, final_path)

        sha = sha256_file(final_path) if self.config.metadata.compute_sha256 else None
        detected = self._postprocess_pdf(task, final_path, sha)
        return final_path, sha, detected

    def _postprocess_pdf(
        self,
        task: RuleTask,
        path: Path,
        sha256: Optional[str],
    ) -> Optional[str]:
        text = ""

        if self.config.text_extraction.enabled:
            try:
                text = extract_text(path, self.config.text_extraction.max_pages)
                if self.config.text_extraction.write_txt:
                    path.with_suffix(".txt").write_text(text, encoding="utf-8")
            except Exception as exc:
                self.log(f"Could not extract text from {task.filename}: {exc}", logging.WARNING)

        detected = None
        if self.config.text_extraction.verify_language_from_pdf_text and text:
            detected = detect_language(text, self.logger)

        if self.config.metadata.write_sidecar_json:
            sidecar = {
                "title": task.title,
                "page": task.page,
                "selected_language": task.selected_language,
                "selected_url": task.selected_url,
                "filename": task.filename,
                "file_size": path.stat().st_size,
                "sha256": sha256,
                "detected_language": detected,
                "downloaded_at": RuleDatabase.now(),
            }
            path.with_suffix(".json").write_text(
                json.dumps(sidecar, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        return detected
