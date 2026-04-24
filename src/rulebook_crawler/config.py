from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Any
import yaml


@dataclass
class CrawlerConfig:
    page_delay_seconds: float = 0.5
    stop_after_empty_pages: int = 3
    save_failed_html: bool = True
    obey_robots_txt: bool = True
    user_agent: str = "RulebookCrawler/0.1 (+https://en.1jour-1jeu.com/)"


@dataclass
class DownloadConfig:
    initial_concurrency: int = 10
    max_concurrency: int = 64
    timeout_seconds: int = 45
    retries: int = 3
    backoff_seconds: float = 2.0
    backoff_multiplier: float = 3.0
    chunk_size_kb: int = 128
    skip_existing_files: bool = True
    min_pdf_bytes: int = 1024
    verify_pdf_header: bool = True
    verify_pdf_readable: bool = True
    download_delay_seconds: float = 0.1
    random_jitter_seconds: float = 0.2


@dataclass
class FilenameConfig:
    template: str = "{title}__{language}__page-{page}__{hash}.pdf"
    max_length: int = 220


@dataclass
class FilterConfig:
    title_include_regex: Optional[str] = None
    title_exclude_regex: Optional[str] = None
    languages_only: Optional[list[str]] = None


@dataclass
class MetadataConfig:
    write_sidecar_json: bool = True
    compute_sha256: bool = True


@dataclass
class TextExtractionConfig:
    enabled: bool = True
    write_txt: bool = True
    max_pages: Optional[int] = None
    verify_language_from_pdf_text: bool = False


@dataclass
class ReportsConfig:
    enabled: bool = True
    formats: list[str] = field(default_factory=lambda: ["csv", "json", "markdown", "html"])


@dataclass
class LoggingConfig:
    level: str = "INFO"


@dataclass
class AppConfig:
    base_url: str = "https://en.1jour-1jeu.com"
    rules_url_template: str = "https://en.1jour-1jeu.com/rules?orderBy=name&orderDir=ASC&page={page}"
    start_page: int = 1
    end_page: Optional[int] = None
    output_dir: str = "./rulebooks"
    language_priority: list[str] = field(
        default_factory=lambda: ["English", "Portuguese", "French", "Spanish", "Italian"]
    )
    crawler: CrawlerConfig = field(default_factory=CrawlerConfig)
    download: DownloadConfig = field(default_factory=DownloadConfig)
    filename: FilenameConfig = field(default_factory=FilenameConfig)
    filters: FilterConfig = field(default_factory=FilterConfig)
    metadata: MetadataConfig = field(default_factory=MetadataConfig)
    text_extraction: TextExtractionConfig = field(default_factory=TextExtractionConfig)
    reports: ReportsConfig = field(default_factory=ReportsConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    @property
    def output_path(self) -> Path:
        return Path(self.output_dir)

    @property
    def downloads_path(self) -> Path:
        return self.output_path / "downloads"

    @property
    def logs_path(self) -> Path:
        return self.output_path / "logs"

    @property
    def reports_path(self) -> Path:
        return self.output_path / "reports"

    @property
    def db_path(self) -> Path:
        return self.output_path / "rules.db"

    def prepare_directories(self) -> None:
        self.output_path.mkdir(parents=True, exist_ok=True)
        self.downloads_path.mkdir(parents=True, exist_ok=True)
        self.logs_path.mkdir(parents=True, exist_ok=True)
        self.reports_path.mkdir(parents=True, exist_ok=True)


def _deep_update_dataclass(obj: Any, data: dict[str, Any]) -> Any:
    for key, value in data.items():
        if not hasattr(obj, key):
            continue
        current = getattr(obj, key)
        if hasattr(current, "__dataclass_fields__") and isinstance(value, dict):
            _deep_update_dataclass(current, value)
        else:
            setattr(obj, key, value)
    return obj


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg = AppConfig()
    if path is None:
        return cfg

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Configuration file not found: {p}")

    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    if not isinstance(data, dict):
        raise ValueError("Configuration root must be a YAML mapping.")

    _deep_update_dataclass(cfg, data)
    return cfg
