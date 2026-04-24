from __future__ import annotations

from pathlib import Path
import logging


def configure_logging(log_dir: Path, level: str = "INFO") -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("rulebook_crawler")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.handlers.clear()

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(threadName)s: %(message)s"
    )

    main_handler = logging.FileHandler(log_dir / "crawler.log", encoding="utf-8")
    main_handler.setFormatter(formatter)
    main_handler.setLevel(getattr(logging, level.upper(), logging.INFO))

    error_handler = logging.FileHandler(log_dir / "errors.log", encoding="utf-8")
    error_handler.setFormatter(formatter)
    error_handler.setLevel(logging.ERROR)

    logger.addHandler(main_handler)
    logger.addHandler(error_handler)
    logger.propagate = False

    return logger
