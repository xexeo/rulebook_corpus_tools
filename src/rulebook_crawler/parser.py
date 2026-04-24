from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin
import re

from bs4 import BeautifulSoup, Tag

from .models import CandidateLink, RuleTask
from .util import make_filename


LANG_ALIASES = {
    "Portugese": "Portuguese",
    "Português": "Portuguese",
    "Francais": "French",
    "Français": "French",
    "Espanol": "Spanish",
    "Español": "Spanish",
}


@dataclass
class ParsedPage:
    tasks: list[tuple[RuleTask, list[CandidateLink]]]
    skipped_titles: list[str]


def discover_total_pages(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)

    match = re.search(r"1\s*/\s*(\d+)\s+pages", text, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))

    matches = re.findall(r"page=(\d+)", html, flags=re.IGNORECASE)
    if matches:
        return max(int(m) for m in matches)

    raise RuntimeError("Could not discover total page count.")


def parse_listing_page(
    html: str,
    page: int,
    base_url: str,
    language_priority: list[str],
    filename_template: str,
    filename_max_length: int,
    languages_only: Optional[list[str]] = None,
) -> ParsedPage:
    soup = BeautifulSoup(html, "html.parser")
    tasks: list[tuple[RuleTask, list[CandidateLink]]] = []
    skipped: list[str] = []

    allowed = set(languages_only) if languages_only else None

    for h3 in soup.find_all("h3"):
        title = h3.get_text(" ", strip=True)
        if not title:
            continue

        candidates = extract_language_candidates(h3, base_url)
        if allowed is not None:
            candidates = [c for c in candidates if c.language in allowed]

        selected = select_candidate(candidates, language_priority)

        if selected is None:
            skipped.append(title)
            continue

        filename = make_filename(
            template=filename_template,
            max_length=filename_max_length,
            title=title,
            language=selected.language,
            page=page,
            url=selected.url,
        )

        task = RuleTask(
            title=title,
            page=page,
            selected_language=selected.language,
            selected_url=selected.url,
            filename=filename,
        )
        tasks.append((task, candidates))

    return ParsedPage(tasks=tasks, skipped_titles=skipped)


def extract_language_candidates(h3: Tag, base_url: str) -> list[CandidateLink]:
    found: dict[tuple[str, str], CandidateLink] = {}

    for sibling in h3.next_siblings:
        if isinstance(sibling, Tag) and sibling.name == "h3":
            break

        if not isinstance(sibling, Tag):
            continue

        for a in sibling.find_all("a", href=True):
            text = a.get_text(" ", strip=True)
            href = urljoin(base_url, a["href"])

            if ".pdf" not in href.lower():
                continue

            lang = parse_language(text)
            if lang:
                found[(lang, href)] = CandidateLink(language=lang, url=href)

    if not found:
        a = h3.find("a", href=True)
        if a:
            href = urljoin(base_url, a["href"])
            if ".pdf" in href.lower():
                lang = infer_language_from_title(h3.get_text(" ", strip=True))
                if lang:
                    found[(lang, href)] = CandidateLink(language=lang, url=href)

    return list(found.values())


def parse_language(anchor_text: str) -> Optional[str]:
    match = re.search(r"\bIn\s+([A-Za-zÀ-ÿ]+)\b", anchor_text, flags=re.IGNORECASE)
    if not match:
        return None

    raw = match.group(1).strip()
    normalized = raw[:1].upper() + raw[1:].lower()
    return LANG_ALIASES.get(normalized, normalized)


def infer_language_from_title(title: str) -> Optional[str]:
    lowered = title.lower()
    if "rulebook" in lowered:
        return "English"
    if "regra" in lowered:
        return "Portuguese"
    if "règle" in lowered or "regle" in lowered:
        return "French"
    if "reglamento" in lowered:
        return "Spanish"
    if "regolamento" in lowered:
        return "Italian"
    return None


def select_candidate(
    candidates: list[CandidateLink],
    language_priority: list[str],
) -> Optional[CandidateLink]:
    by_language: dict[str, CandidateLink] = {}
    for c in candidates:
        by_language.setdefault(c.language, c)

    for lang in language_priority:
        if lang in by_language:
            return by_language[lang]

    return None
