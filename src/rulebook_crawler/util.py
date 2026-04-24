from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse
import hashlib
import os
import re
import unicodedata


def slugify(text: str, fallback: str = "untitled") -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text or fallback


def short_hash(text: str, length: int = 10) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:length]


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_replace(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)


def make_filename(
    template: str,
    max_length: int,
    title: str,
    language: str,
    page: int,
    url: str,
) -> str:
    parsed = urlparse(url)
    url_slug = slugify(Path(parsed.path).stem)
    values = {
        "title": slugify(title),
        "language": slugify(language),
        "page": str(page),
        "url_slug": url_slug,
        "hash": short_hash(url),
    }
    name = template.format(**values)
    if not name.lower().endswith(".pdf"):
        name += ".pdf"

    if len(name) > max_length:
        stem = Path(name).stem[: max(20, max_length - 4)]
        name = f"{stem}.pdf"

    return name
