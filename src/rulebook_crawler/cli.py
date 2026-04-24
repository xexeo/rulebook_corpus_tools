from __future__ import annotations

import argparse
import sys

from .app import main as gui_main
from .config import load_config
from .core import CrawlController
from .database import RuleDatabase
from .logging_setup import configure_logging
from .reporter import export_reports


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Crawler for 1jour-1jeu rulebook PDFs.")
    p.add_argument("--config", default="config.example.yaml", help="Path to YAML configuration file.")
    p.add_argument("--gui", action="store_true", help="Run Tkinter GUI.")
    p.add_argument("--headless", action="store_true", help="Run without GUI.")
    p.add_argument("--retry-failed", action="store_true", help="Retry failed downloads only.")
    p.add_argument("--export-only", action="store_true", help="Export reports and exit.")
    p.add_argument("--start-page", type=int, default=None, help="Override start page.")
    p.add_argument("--end-page", type=int, default=None, help="Override end page.")
    p.add_argument("--output-dir", default=None, help="Override output directory.")
    p.add_argument("--concurrency", type=int, default=None, help="Override initial concurrency.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.gui or not args.headless and not args.export_only:
        gui_main()
        return 0

    cfg = load_config(args.config)

    if args.start_page is not None:
        cfg.start_page = args.start_page
    if args.end_page is not None:
        cfg.end_page = args.end_page
    if args.output_dir is not None:
        cfg.output_dir = args.output_dir
    if args.concurrency is not None:
        cfg.download.initial_concurrency = args.concurrency

    cfg.prepare_directories()
    logger = configure_logging(cfg.logs_path, cfg.logging.level)

    if args.export_only:
        db = RuleDatabase(cfg.db_path)
        export_reports(db, cfg.reports_path, cfg.reports.formats)
        db.close()
        print(f"Reports exported to {cfg.reports_path}")
        return 0

    def log(msg: str) -> None:
        print(msg, flush=True)

    controller = CrawlController(cfg, log_callback=log, logger=logger)
    try:
        controller.run_blocking(retry_failed_only=args.retry_failed)
    except KeyboardInterrupt:
        controller.stop()
        print("Interrupted by user.", file=sys.stderr)
        return 130
    finally:
        try:
            controller.db.close()
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
