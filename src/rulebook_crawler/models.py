from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CandidateLink:
    language: str
    url: str


@dataclass(frozen=True)
class RuleTask:
    title: str
    page: int
    selected_language: str
    selected_url: str
    filename: str


@dataclass
class Stats:
    total_pages: int = 0
    current_page: int = 0
    identified: int = 0
    queued: int = 0
    downloaded: int = 0
    failed: int = 0
    skipped: int = 0
    duplicate: int = 0
    active_downloads: int = 0
