from __future__ import annotations

from pathlib import Path
from typing import Optional
import logging

from pypdf import PdfReader


def validate_pdf(
    path: Path,
    min_bytes: int,
    verify_header: bool,
    verify_readable: bool,
) -> None:
    if not path.exists():
        raise RuntimeError("Downloaded file does not exist.")

    size = path.stat().st_size
    if size < min_bytes:
        raise RuntimeError(f"PDF too small: {size} bytes.")

    if verify_header:
        with path.open("rb") as f:
            header = f.read(5)
        if header != b"%PDF-":
            raise RuntimeError("File does not start with %PDF-.")

    if verify_readable:
        try:
            reader = PdfReader(str(path))
            _ = len(reader.pages)
        except Exception as exc:
            raise RuntimeError(f"pypdf could not read the PDF: {exc}") from exc


def extract_text(path: Path, max_pages: Optional[int] = None) -> str:
    reader = PdfReader(str(path))
    pages = reader.pages
    if max_pages is not None:
        pages = pages[:max_pages]

    parts: list[str] = []
    for page in pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            parts.append("")

    return "\n\n".join(parts).strip()


def detect_language(text: str, logger: Optional[logging.Logger] = None) -> Optional[str]:
    if not text.strip():
        return None

    try:
        from langdetect import detect
    except Exception:
        if logger:
            logger.info("langdetect is not installed; skipping language detection.")
        return None

    try:
        return detect(text[:5000])
    except Exception as exc:
        if logger:
            logger.warning("Could not detect PDF language: %s", exc)
        return None
