from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

try:
    import yaml
except Exception as exc:
    raise SystemExit("Missing dependency PyYAML. Install with: pip install PyYAML") from exc


DEFAULT_CONFIG = {
    "rulebooks_dir": "./rulebooks",
    "corpus_dir": "./corpus",
    "private": {
        "enabled": True,
        "file_strategy": "copy",
        "include_pdf": True,
        "include_txt": True,
        "include_metadata_json": True,
        "include_database_copy": True,
    },
    "public": {
        "include_source_urls": True,
        "include_hashes": True,
        "include_filenames": False,
        "include_verbatim_headings": False,
        "takedown_email": "",
    },
    "derived": {
        "write_rule_features": True,
        "write_section_structure": True,
        "write_mechanics_seed": True,
        "write_annotation_template": True,
        "write_aggregate_features": True,
    },
    "text_analysis": {
        "use_existing_txt": True,
        "extract_text_if_missing": False,
        "max_pages_if_extracting": None,
        "min_heading_length": 3,
        "max_heading_length": 80,
    },
    "corpus_metadata": {
        "corpus_name": "Game Rulebook Analysis Corpus",
        "corpus_version": "0.1.0-local",
        "built_by": "",
        "institution": "",
        "contact_email": "",
        "build_date": "",
        "crawl_date": "",
        "source_description": "Local crawl of public rulebook pages.",
        "intended_release": "local_private_plus_public_metadata",
        "license_for_original_metadata": "CC BY 4.0 suggested for original metadata and annotations",
        "notes": ""
    },
    "classification": {
        "victory_keywords": [
            "victory", "win", "winner", "end of the game", "game ends",
            "final scoring", "score", "points",
        ],
        "setup_keywords": ["setup", "set up", "preparation", "components"],
        "turn_keywords": ["turn", "round", "phase", "action", "sequence of play"],
        "combat_keywords": ["combat", "attack", "defense", "damage", "battle"],
        "resource_keywords": ["resource", "spend", "pay", "cost", "gain", "discard", "draw"],
        "movement_keywords": ["move", "movement", "place", "adjacent", "space", "area", "board"],
        "hidden_information_keywords": ["hidden", "secret", "reveal", "face down", "hand"],
        "cooperation_keywords": ["cooperative", "cooperate", "team", "together"],
    },
}


@dataclass
class RuleRecord:
    rule_id: str
    title: str
    page: Optional[int]
    selected_language: str
    selected_url: str
    filename: str
    status: str
    file_size: Optional[int]
    sha256: Optional[str]
    detected_language: Optional[str]
    pdf_path: Path
    txt_path: Path
    metadata_path: Path


def deep_update(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_update(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: Optional[str]) -> dict[str, Any]:
    cfg = DEFAULT_CONFIG
    if path:
        p = Path(path)
        with p.open("r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f) or {}
        cfg = deep_update(cfg, loaded)
    return cfg


def slugify(text: str, fallback: str = "item") -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text or fallback


def stable_rule_id(title: str, url: str, filename: str) -> str:
    seed = f"{title}|{url}|{filename}".encode("utf-8")
    return hashlib.sha1(seed).hexdigest()[:16]


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def read_crawler_db(rulebooks_dir: Path) -> list[sqlite3.Row]:
    db_path = rulebooks_dir / "rules.db"
    if not db_path.exists():
        raise FileNotFoundError(f"Could not find crawler database: {db_path}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            """
            SELECT *
            FROM rules
            WHERE status IN ('downloaded', 'duplicate')
            ORDER BY page, title
            """
        ).fetchall()
    finally:
        conn.close()


def build_records(rulebooks_dir: Path) -> list[RuleRecord]:
    downloads_dir = rulebooks_dir / "downloads"
    rows = read_crawler_db(rulebooks_dir)
    records: list[RuleRecord] = []

    for row in rows:
        filename = row["filename"]
        if not filename:
            continue

        pdf_path = downloads_dir / filename
        txt_path = pdf_path.with_suffix(".txt")
        metadata_path = pdf_path.with_suffix(".json")

        if not pdf_path.exists():
            continue

        title = row["title"] or metadata_path.stem
        url = row["selected_url"] or ""
        rule_id = stable_rule_id(title, url, filename)

        records.append(
            RuleRecord(
                rule_id=rule_id,
                title=title,
                page=row["page"],
                selected_language=row["selected_language"] or "",
                selected_url=url,
                filename=filename,
                status=row["status"] or "",
                file_size=row["file_size"] or pdf_path.stat().st_size,
                sha256=row["sha256"],
                detected_language=row["detected_language"],
                pdf_path=pdf_path,
                txt_path=txt_path,
                metadata_path=metadata_path,
            )
        )

    return records


def ensure_structure(corpus_dir: Path, private_enabled: bool) -> dict[str, Path]:
    dirs = {
        "private": corpus_dir / "private",
        "private_pdf": corpus_dir / "private" / "pdf",
        "private_txt": corpus_dir / "private" / "txt",
        "private_metadata": corpus_dir / "private" / "metadata",
        "private_db": corpus_dir / "private" / "database",
        "derived": corpus_dir / "derived",
        "public": corpus_dir / "public",
        "docs": corpus_dir / "docs",
    }

    corpus_dir.mkdir(parents=True, exist_ok=True)
    if private_enabled:
        for key in ["private", "private_pdf", "private_txt", "private_metadata", "private_db"]:
            dirs[key].mkdir(parents=True, exist_ok=True)

    for key in ["derived", "public", "docs"]:
        dirs[key].mkdir(parents=True, exist_ok=True)

    return dirs


def place_file(src: Path, dst: Path, strategy: str) -> None:
    if not src.exists():
        return

    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return

    if strategy == "copy":
        shutil.copy2(src, dst)
    elif strategy == "hardlink":
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    elif strategy == "symlink":
        try:
            dst.symlink_to(src.resolve())
        except OSError:
            shutil.copy2(src, dst)
    elif strategy == "manifest_only":
        return
    else:
        raise ValueError(f"Unknown file strategy: {strategy}")


def copy_private_files(records: list[RuleRecord], rulebooks_dir: Path, dirs: dict[str, Path], cfg: dict[str, Any]) -> None:
    private = cfg["private"]
    if not private["enabled"]:
        return

    strategy = private["file_strategy"]

    for rec in records:
        base_name = f"{rec.rule_id}__{Path(rec.filename).name}"

        if private["include_pdf"]:
            place_file(rec.pdf_path, dirs["private_pdf"] / base_name, strategy)

        if private["include_txt"] and rec.txt_path.exists():
            place_file(rec.txt_path, dirs["private_txt"] / f"{rec.rule_id}.txt", strategy)

        if private["include_metadata_json"] and rec.metadata_path.exists():
            place_file(rec.metadata_path, dirs["private_metadata"] / f"{rec.rule_id}.json", strategy)

    if private["include_database_copy"]:
        db = rulebooks_dir / "rules.db"
        if db.exists():
            place_file(db, dirs["private_db"] / "rules.db", strategy)


def read_text_for_record(rec: RuleRecord, cfg: dict[str, Any]) -> str:
    if cfg["text_analysis"]["use_existing_txt"] and rec.txt_path.exists():
        try:
            return rec.txt_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return ""

    if cfg["text_analysis"]["extract_text_if_missing"]:
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(rec.pdf_path))
            pages = reader.pages
            max_pages = cfg["text_analysis"]["max_pages_if_extracting"]
            if max_pages is not None:
                pages = pages[: int(max_pages)]
            parts = []
            for page in pages:
                parts.append(page.extract_text() or "")
            return "\n\n".join(parts)
        except Exception:
            return ""

    return ""


def tokenize(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ0-9]+(?:[-'][A-Za-zÀ-ÿ0-9]+)?", text)


def sentence_count(text: str) -> int:
    parts = re.split(r"[.!?]+(?:\s+|$)", text)
    return sum(1 for p in parts if p.strip())


def detect_candidate_headings(text: str, cfg: dict[str, Any]) -> list[str]:
    min_len = int(cfg["text_analysis"]["min_heading_length"])
    max_len = int(cfg["text_analysis"]["max_heading_length"])
    headings: list[str] = []

    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw.strip())
        if not (min_len <= len(line) <= max_len):
            continue

        # Heuristic: all-caps, title-like short line, or numbered headings.
        alpha = re.sub(r"[^A-Za-zÀ-ÿ]", "", line)
        if len(alpha) < min_len:
            continue

        is_numbered = bool(re.match(r"^\d+(\.\d+)*\s+.+", line))
        is_all_caps = alpha.isupper() and len(alpha) >= 4
        is_title_like = (
            len(line.split()) <= 7
            and not line.endswith(".")
            and sum(1 for w in line.split() if w[:1].isupper()) >= max(1, len(line.split()) // 2)
        )

        if is_numbered or is_all_caps or is_title_like:
            headings.append(line)

    # Avoid returning huge heading lists from noisy PDFs.
    return headings[:100]


SECTION_CATEGORIES = {
    "components": ["component", "contents", "material"],
    "setup": ["setup", "set up", "preparation"],
    "objective": ["objective", "goal", "aim"],
    "sequence_of_play": ["sequence of play", "turn", "round", "phase"],
    "actions": ["action", "actions"],
    "movement": ["move", "movement"],
    "combat": ["combat", "attack", "battle", "damage"],
    "scoring": ["score", "scoring", "points"],
    "end_game": ["end of the game", "game end", "game ends", "victory", "winner", "winning"],
    "variants": ["variant", "advanced", "optional"],
    "glossary": ["glossary", "reference", "summary"],
}


def normalize_section_categories(headings: list[str], include_verbatim: bool) -> dict[str, Any]:
    counts = Counter()
    matched_headings: dict[str, list[str]] = defaultdict(list)

    for heading in headings:
        low = heading.lower()
        for category, keywords in SECTION_CATEGORIES.items():
            if any(k in low for k in keywords):
                counts[category] += 1
                if include_verbatim:
                    matched_headings[category].append(heading)

    out: dict[str, Any] = {
        "section_category_counts": dict(sorted(counts.items())),
        "section_categories_present": sorted(counts.keys()),
    }
    if include_verbatim:
        out["matched_headings"] = {
            k: v[:20] for k, v in sorted(matched_headings.items())
        }
    return out


def keyword_score(text_lower: str, keywords: list[str]) -> int:
    return sum(text_lower.count(k.lower()) for k in keywords)


def seed_mechanics(text: str, cfg: dict[str, Any]) -> dict[str, Any]:
    low = text.lower()
    class_cfg = cfg["classification"]

    groups = {
        "victory_or_endgame": class_cfg["victory_keywords"],
        "setup": class_cfg["setup_keywords"],
        "turn_structure": class_cfg["turn_keywords"],
        "combat_or_conflict": class_cfg["combat_keywords"],
        "resource_economy": class_cfg["resource_keywords"],
        "movement_or_spatiality": class_cfg["movement_keywords"],
        "hidden_information": class_cfg["hidden_information_keywords"],
        "cooperation": class_cfg["cooperation_keywords"],
    }

    scores = {name: keyword_score(low, kws) for name, kws in groups.items()}
    tags = sorted([name for name, score in scores.items() if score > 0])

    return {
        "seed_tags": tags,
        "keyword_scores": scores,
        "annotation_status": "machine_seed_needs_human_review",
    }


def text_features(text: str) -> dict[str, Any]:
    tokens = tokenize(text)
    types = set(t.lower() for t in tokens)
    chars = len(text)
    sentences = sentence_count(text)
    lines = [line for line in text.splitlines() if line.strip()]

    return {
        "char_count": chars,
        "line_count": len(lines),
        "token_count": len(tokens),
        "type_count": len(types),
        "sentence_count": sentences,
        "avg_token_length": round(sum(len(t) for t in tokens) / len(tokens), 3) if tokens else 0.0,
        "avg_sentence_tokens": round(len(tokens) / sentences, 3) if sentences else 0.0,
    }


def build_corpus(cfg: dict[str, Any]) -> None:
    rulebooks_dir = Path(cfg["rulebooks_dir"])
    corpus_dir = Path(cfg["corpus_dir"])

    dirs = ensure_structure(corpus_dir, cfg["private"]["enabled"])
    records = build_records(rulebooks_dir)

    copy_private_files(records, rulebooks_dir, dirs, cfg)

    public_rows: list[dict[str, Any]] = []
    derived_feature_rows: list[dict[str, Any]] = []
    section_rows: list[dict[str, Any]] = []
    mechanics_rows: list[dict[str, Any]] = []
    annotation_template_rows: list[dict[str, Any]] = []

    language_counts = Counter()
    status_counts = Counter()
    token_counts: list[int] = []
    page_counts = Counter()

    for rec in records:
        sidecar = read_json(rec.metadata_path)

        sha = rec.sha256
        if not sha and rec.pdf_path.exists() and cfg["public"]["include_hashes"]:
            sha = sha256_file(rec.pdf_path)

        text = read_text_for_record(rec, cfg)
        feats = text_features(text)
        headings = detect_candidate_headings(text, cfg)
        section_info = normalize_section_categories(
            headings,
            include_verbatim=bool(cfg["public"]["include_verbatim_headings"]),
        )
        mechanics = seed_mechanics(text, cfg)

        language_counts[rec.selected_language] += 1
        status_counts[rec.status] += 1
        token_counts.append(feats["token_count"])
        if rec.page is not None:
            page_counts[int(rec.page)] += 1

        public_row = {
            "rule_id": rec.rule_id,
            "title": rec.title,
            "selected_language": rec.selected_language,
            "detected_language": rec.detected_language or sidecar.get("detected_language"),
            "crawler_status": rec.status,
            "source_page": rec.page,
            "file_size": rec.file_size,
            "section_categories_present": ";".join(section_info["section_categories_present"]),
            "token_count": feats["token_count"],
            "sentence_count": feats["sentence_count"],
            "line_count": feats["line_count"],
            "seed_mechanic_tags": ";".join(mechanics["seed_tags"]),
        }

        if cfg["public"]["include_source_urls"]:
            public_row["source_url"] = rec.selected_url
        if cfg["public"]["include_hashes"]:
            public_row["pdf_sha256"] = sha
        if cfg["public"]["include_filenames"]:
            public_row["original_filename"] = rec.filename

        public_rows.append(public_row)

        derived_feature_rows.append({
            "rule_id": rec.rule_id,
            "title": rec.title,
            "selected_language": rec.selected_language,
            "source_page": rec.page,
            **feats,
            **section_info,
            "pdf_sha256": sha,
        })

        section_rows.append({
            "rule_id": rec.rule_id,
            "title": rec.title,
            "selected_language": rec.selected_language,
            "heading_candidate_count": len(headings),
            **section_info,
        })

        mechanics_rows.append({
            "rule_id": rec.rule_id,
            "title": rec.title,
            "selected_language": rec.selected_language,
            **mechanics,
        })

        annotation_template_rows.append({
            "rule_id": rec.rule_id,
            "title": rec.title,
            "selected_language": rec.selected_language,
            "human_checked": False,
            "mechanic_tags": [],
            "victory_trigger": None,
            "end_condition_type": None,
            "player_count_min": None,
            "player_count_max": None,
            "estimated_complexity": None,
            "notes": "",
        })

    # Public files.
    public_fieldnames = list(public_rows[0].keys()) if public_rows else [
        "rule_id", "title", "selected_language", "crawler_status"
    ]
    write_csv(dirs["public"] / "manifest.csv", public_rows, public_fieldnames)
    write_jsonl(dirs["public"] / "manifest.jsonl", public_rows)

    # Derived files.
    if cfg["derived"]["write_rule_features"]:
        write_jsonl(dirs["derived"] / "rule_features.jsonl", derived_feature_rows)

    if cfg["derived"]["write_section_structure"]:
        write_jsonl(dirs["derived"] / "section_structure.jsonl", section_rows)

    if cfg["derived"]["write_mechanics_seed"]:
        write_jsonl(dirs["derived"] / "mechanics_seed.jsonl", mechanics_rows)

    if cfg["derived"]["write_annotation_template"]:
        write_jsonl(dirs["derived"] / "annotations_template.jsonl", annotation_template_rows)
        write_jsonl(dirs["public"] / "annotations_template.jsonl", annotation_template_rows)

    if cfg["derived"]["write_aggregate_features"]:
        aggregate = {
            "total_records": len(records),
            "language_counts": dict(language_counts),
            "status_counts": dict(status_counts),
            "token_count_min": min(token_counts) if token_counts else 0,
            "token_count_max": max(token_counts) if token_counts else 0,
            "token_count_mean": round(statistics.mean(token_counts), 3) if token_counts else 0.0,
            "token_count_median": round(statistics.median(token_counts), 3) if token_counts else 0.0,
            "source_page_count": len(page_counts),
        }
        (dirs["derived"] / "aggregate_features.json").write_text(
            json.dumps(aggregate, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        write_csv(
            dirs["public"] / "features_aggregate.csv",
            [{"metric": k, "value": json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}
             for k, v in aggregate.items()],
            ["metric", "value"],
        )

    write_documentation(corpus_dir, cfg, len(records))



def write_documentation(corpus_dir: Path, cfg: dict[str, Any], total_records: int) -> None:
    public = corpus_dir / "public"
    docs = corpus_dir / "docs"

    takedown_email = cfg["public"].get("takedown_email") or cfg.get("corpus_metadata", {}).get("contact_email") or "not provided"
    rulebooks_dir = cfg["rulebooks_dir"]
    corpus_out = cfg["corpus_dir"]
    meta = cfg.get("corpus_metadata", {})
    corpus_name = meta.get("corpus_name", "Game Rulebook Analysis Corpus")
    corpus_version = meta.get("corpus_version", "0.1.0-local")
    built_by = meta.get("built_by", "")
    institution = meta.get("institution", "")
    contact_email = meta.get("contact_email", "")
    build_date = meta.get("build_date", "")
    crawl_date = meta.get("crawl_date", "")
    source_description = meta.get("source_description", "")
    intended_release = meta.get("intended_release", "")
    metadata_license = meta.get("license_for_original_metadata", "")
    notes = meta.get("notes", "")

    readme = f"""# {corpus_name}

Version: {corpus_version}

This corpus was constructed from a local crawler output directory containing board-game rulebook metadata, downloaded PDFs, extracted text, and crawler state.

## Corpus provenance

- Built by: {built_by or "not specified"}
- Institution or group: {institution or "not specified"}
- Contact: {contact_email or "not specified"}
- Crawl date: {crawl_date or "not specified"}
- Corpus build date: {build_date or "not specified"}
- Source description: {source_description or "not specified"}
- Intended release mode: {intended_release or "not specified"}
- Metadata/annotation license: {metadata_license or "not specified"}

## Motivation

Board-game rulebooks are a rich source of formal, semi-formal, and instructional language.
They describe systems of action: components, resources, turns, phases, movement, conflict, cooperation, scoring, victory, and end-game conditions.
This makes them useful for computational analysis of how games are specified, how procedures are communicated, and how different genres encode play structures in natural language.

The main purpose of this corpus is to support text analysis of game rules without requiring public redistribution of copyrighted rulebooks.
The private layer can be used for local NLP and qualitative analysis.
The public layer exposes metadata, derived features, hashes, and annotation templates that support reproducibility and scholarly comparison while avoiding publication of full rulebook text.

## Proposed uses

This corpus can support several research and teaching tasks:

1. Rulebook structure analysis, including detection of setup, turn sequence, action, scoring, and end-game sections.
2. Classification of victory conditions and end-game triggers.
3. Extraction of game-mechanic indicators, such as movement, resource spending, hidden information, combat, cooperation, drafting, and scoring.
4. Comparison of rule complexity across games, publishers, genres, years, or languages.
5. Computational study of instructional writing in games.
6. Creation of manually validated annotation sets for game studies, NLP, information extraction, and knowledge representation.
7. Training and evaluation of classifiers that operate on rulebooks without publicly redistributing the full source text.
8. Building higher-level abstract representations of games, such as rule graphs, mechanic ontologies, or item/action algebras.
9. Studying multilingual rule availability and translation patterns.
10. Supporting reproducible research through URL manifests, hashes, derived features, and documented processing scripts.

## Folder structure

```text
corpus/
  private/
    pdf/
    txt/
    metadata/
    database/
  derived/
    rule_features.jsonl
    section_structure.jsonl
    mechanics_seed.jsonl
    annotations_template.jsonl
    aggregate_features.json
  public/
    manifest.csv
    manifest.jsonl
    annotations_template.jsonl
    features_aggregate.csv
    README.md
    DATASHEET.md
    LICENSE.md
  docs/
    corpus_config_used.json
    FIELD_DEFINITIONS.md
    REPRODUCIBILITY.md
    ANNOTATION_GUIDE.md
```

## Private layer

The `private/` folder is intended for local research use only.
It may contain full PDFs, extracted text, per-file metadata, and a copy of the crawler database.
Because rulebooks are likely protected by copyright, this folder should not be publicly released unless permission has been obtained or a legal review supports the release.

## Derived layer

The `derived/` folder contains computational outputs produced from the private files.
These include numeric features, section-category heuristics, seed mechanic tags, and annotation templates.
The derived files are intended to help researchers build validated datasets without starting from raw PDFs.

## Public layer

The `public/` folder is designed as the safer public artifact.
It excludes full PDFs and full extracted text.
It includes identifiers, metadata, source URLs if enabled, hashes if enabled, counts, seed tags, aggregate features, documentation, and templates for human annotation.

## Record count

Total records included: {total_records}

## Input and output paths

Input crawler directory:

```text
{rulebooks_dir}
```

Output corpus directory:

```text
{corpus_out}
```

## Recommended public release

For a public repository, release:

```text
corpus/public/
corpus/docs/
corpus_constructor.py
config.corpus.example.yaml
```

Do not release:

```text
corpus/private/
rulebooks/downloads/
rulebooks/rules.db
full .pdf files
full .txt files
large verbatim excerpts from rulebooks
```

## Reproducibility

The public manifest contains stable `rule_id` values and, depending on configuration, source URLs and SHA-256 hashes.
A researcher with lawful access to the same source files can rebuild the private corpus and verify whether the same files were obtained.

See `docs/REPRODUCIBILITY.md` for a step-by-step reconstruction procedure.
"""
    (public / "README.md").write_text(readme, encoding="utf-8")

    datasheet = f"""# Datasheet for {corpus_name}

## Dataset name

{corpus_name}

## Dataset version

{corpus_version}

## Responsible parties

- Built by: {built_by or "not specified"}
- Institution or group: {institution or "not specified"}
- Contact: {contact_email or "not specified"}

## Dates

- Crawl date: {crawl_date or "not specified"}
- Corpus build date: {build_date or "not specified"}

## Source description

{source_description or "not specified"}

## Dataset type

A layered corpus for computational and qualitative analysis of board-game rules.

The corpus has three layers:

1. A private layer with source PDFs, extracted text, metadata, and database files.
2. A derived layer with features, heuristic tags, and annotation templates.
3. A public layer with metadata and non-consumptive derived outputs.

## Motivation

The dataset was created to enable systematic analysis of game-rule documents.
Rulebooks are not merely explanatory texts.
They are descriptions of procedural systems.
They encode entities, actions, constraints, state changes, victory conditions, turn structures, player roles, and exceptional cases.
This makes them valuable for NLP, information extraction, game studies, game design research, computational creativity, and knowledge representation.

A central motivation is to make rulebooks analyzable as texts while avoiding unnecessary redistribution of copyrighted expression.
The public layer is therefore designed to be useful for research without containing the complete textual content of the source rulebooks.

## Intended uses

Appropriate uses include:

- descriptive statistics about rulebook length, structure, and language;
- section classification;
- game-mechanic classification;
- victory-condition and end-game trigger analysis;
- comparison of rule complexity;
- construction of manually reviewed annotation datasets;
- training and evaluation of non-generative classifiers;
- information extraction from procedural and instructional text;
- research on how games communicate rules;
- development of abstract models of games, such as mechanics taxonomies, rule graphs, or action-state schemas.

## Uses requiring additional caution

The following uses may require legal, ethical, or methodological review:

- publishing full extracted rulebook text;
- publishing the original PDFs;
- training generative models that may reproduce rulebook passages;
- creating a public search engine that returns substantial portions of rulebook text;
- distributing embeddings if they are shown to allow reconstruction of protected text;
- using the corpus commercially without rights clearance.

## Composition

Number of records included: {total_records}

Each record corresponds to one selected rulebook candidate from the crawler database with status `downloaded` or `duplicate`.

The public layer may contain:

- stable rule identifiers;
- titles;
- selected language;
- detected language if available;
- source listing page;
- source URL if enabled;
- file size;
- SHA-256 hash if enabled;
- token, sentence, and line counts;
- normalized section categories;
- seed mechanic tags;
- annotation templates.

The public layer does not contain:

- full PDFs;
- full extracted text;
- diagrams;
- full examples copied from rulebooks;
- long verbatim passages;
- images or page scans.

## Collection process

The corpus was constructed from a local crawler output directory:

```text
{rulebooks_dir}
```

The crawler selected rulebooks using a language priority list configured in YAML.
The default priority is:

```text
English, Portuguese, French, Spanish, Italian
```

If no rulebook was available in the selected languages, the crawler skipped the item.

## Processing pipeline

The corpus constructor performs the following steps:

1. Reads the crawler SQLite database.
2. Selects records with status `downloaded` or `duplicate`.
3. Locates each PDF, extracted text file, and metadata sidecar.
4. Creates a stable `rule_id`.
5. Copies, links, or references private files depending on configuration.
6. Computes or reuses file hashes.
7. Reads extracted text where available.
8. Computes numeric text features.
9. Detects candidate section headings heuristically.
10. Normalizes section headings into broad section categories.
11. Applies keyword-based seed tags for mechanics and rule functions.
12. Writes public-safe manifests, derived feature files, and documentation.

## Annotation status

The generated mechanic tags are seed annotations.
They are based on keyword heuristics and should not be treated as final ground truth.
Human review is required before using them as validated labels.

## Biases and limitations

The dataset inherits biases from:

- the source website;
- which games have downloadable rulebooks;
- which languages are available;
- the crawler language priority;
- PDF extraction quality;
- OCR absence for scanned documents;
- keyword-based heuristics;
- inconsistent rulebook formatting across publishers.

The corpus may overrepresent games whose publishers or communities make rulebooks easily accessible online.

## Release and licensing metadata

- Intended release mode: {intended_release or "not specified"}
- Metadata and annotation license: {metadata_license or "not specified"}
- Additional notes: {notes or "none"}

## Maintenance

Recommended maintenance actions:

- preserve the original configuration in `docs/corpus_config_used.json`;
- keep hashes for reproducibility;
- document any manual corrections;
- version public annotation files;
- use a changelog for future releases;
- provide a takedown contact.

## Takedown contact

```text
{takedown_email}
```
"""
    (public / "DATASHEET.md").write_text(datasheet, encoding="utf-8")

    license_text = """# License Notice

This folder is intended to contain only metadata, derived features, hashes, aggregate counts, and annotation templates.

This notice does not grant rights over third-party board-game rulebooks, PDFs, images, diagrams, layout, or extracted full text.

## Recommended licensing approach

You may license your original contributions, such as metadata schema, annotation templates, manually created annotations, derived non-expressive features, documentation, and code.

Common choices include:

- CC BY 4.0 for documentation, metadata, and annotations;
- CC0 for purely factual metadata where appropriate;
- MIT, BSD, or Apache-2.0 for code.

Do not claim ownership over third-party rulebooks.
Do not redistribute the private PDFs or extracted full text unless rights are cleared or a reviewed legal basis exists.

## Public release boundary

Recommended for public release:

```text
public/manifest.csv
public/manifest.jsonl
public/annotations_template.jsonl
public/features_aggregate.csv
public/README.md
public/DATASHEET.md
public/LICENSE.md
docs/
```

Not recommended for public release without permission or legal review:

```text
private/
rulebooks/downloads/
full PDFs
full TXT extractions
large verbatim excerpts
images or diagrams from rulebooks
```
"""
    (public / "LICENSE.md").write_text(license_text, encoding="utf-8")

    field_definitions = """# Field Definitions

This document describes the main fields created by the corpus constructor.

## Public manifest fields

`rule_id`

: A stable 16-character identifier generated from the rule title, source URL, and filename. It is intended for joining files across the corpus.

`title`

: The game or rulebook title as recorded by the crawler.

`selected_language`

: The language selected by the crawler according to the configured language-priority list.

`detected_language`

: The language detected from extracted text, when language detection is enabled. This may be empty.

`crawler_status`

: The status in the crawler database. Usually `downloaded` or `duplicate`.

`source_page`

: The listing page number where the rulebook was found.

`file_size`

: Size of the PDF file in bytes.

`section_categories_present`

: Semicolon-separated list of normalized section categories inferred from candidate headings.

`token_count`

: Number of tokens detected in the extracted text using a simple regular-expression tokenizer.

`sentence_count`

: Approximate number of sentences detected from punctuation.

`line_count`

: Number of non-empty lines in the extracted text.

`seed_mechanic_tags`

: Semicolon-separated list of heuristic tags inferred by keyword matching. These are not validated labels.

`source_url`

: The source PDF URL, included only if enabled in the corpus configuration.

`pdf_sha256`

: SHA-256 hash of the PDF file, included only if enabled in the corpus configuration.

`original_filename`

: The original local filename, included only if enabled in the corpus configuration.

## Derived feature fields

`char_count`

: Number of characters in the extracted text.

`type_count`

: Number of distinct lowercased tokens.

`avg_token_length`

: Mean token length.

`avg_sentence_tokens`

: Approximate mean number of tokens per sentence.

`section_category_counts`

: Dictionary with normalized section-category counts.

`section_categories_present`

: List of detected normalized section categories.

`heading_candidate_count`

: Number of candidate headings found by the heading heuristic.

`seed_tags`

: List of machine-generated seed mechanic tags.

`keyword_scores`

: Dictionary of keyword-count scores by tag group.

`annotation_status`

: Status marker. Current seed annotations are marked as `machine_seed_needs_human_review`.

## Normalized section categories

The constructor currently uses these broad section categories:

- `components`
- `setup`
- `objective`
- `sequence_of_play`
- `actions`
- `movement`
- `combat`
- `scoring`
- `end_game`
- `variants`
- `glossary`

These categories are heuristic and can be extended.

## Seed mechanic tags

The constructor currently uses these broad seed tags:

- `victory_or_endgame`
- `setup`
- `turn_structure`
- `combat_or_conflict`
- `resource_economy`
- `movement_or_spatiality`
- `hidden_information`
- `cooperation`

These are starting points for annotation, not final labels.
"""
    (docs / "FIELD_DEFINITIONS.md").write_text(field_definitions, encoding="utf-8")

    reproducibility = f"""# Reproducibility Guide

This guide explains how another researcher can reproduce the corpus structure.

## Required inputs

A researcher needs:

1. the crawler code;
2. the corpus constructor code;
3. the same or equivalent YAML configuration;
4. lawful access to the same source PDFs;
5. the public manifest, preferably with source URLs and SHA-256 hashes enabled.

## Reconstruction procedure

1. Install the crawler dependencies.

```bash
pip install -e .
```

2. Run the crawler with the same configuration or with an equivalent page range and language priority.

```bash
rulebook-crawler --config config.example.yaml --headless
```

3. Verify the crawler output directory.

```text
rulebooks/
  rules.db
  downloads/
  logs/
  reports/
```

4. Run the corpus constructor.

```bash
python corpus_constructor.py --config config.corpus.example.yaml
```

5. Compare the generated `public/manifest.csv` with the released manifest.

6. Compare SHA-256 hashes when available.

## Hash checking

The `pdf_sha256` field allows verification that two researchers used the same PDF file.
A mismatch may indicate:

- the source file changed;
- a different language version was selected;
- a download failed and was retried differently;
- a local file was modified;
- the crawler or language-priority configuration changed.

## Configuration preservation

The corpus constructor writes the effective configuration to:

```text
docs/corpus_config_used.json
```

This file should be kept with every corpus release.

## Versioning recommendation

Use semantic or date-based versions, for example:

```text
game-rulebook-corpus-2026-04
game-rulebook-corpus-v0.1.0
```

Record changes such as:

- new crawl date;
- new language priority;
- changed feature extraction;
- changed annotation schema;
- manual corrections;
- removed records;
- rights-holder takedown requests.
"""
    (docs / "REPRODUCIBILITY.md").write_text(reproducibility, encoding="utf-8")

    annotation_guide = """# Annotation Guide

This guide describes how to turn the machine-generated seed files into a validated research corpus.

## Core principle

The generated files are not final annotations.
They are scaffolding for human review.

Annotators should read the rulebook or extracted text in the private corpus and then validate or correct the fields in `annotations_template.jsonl`.

## Recommended annotation workflow

1. Start from `derived/annotations_template.jsonl`.
2. Assign each record to at least one annotator.
3. Annotators consult the private PDF or TXT file.
4. Annotators fill mechanic tags, victory trigger, end condition type, player count, complexity, and notes.
5. A second annotator reviews a sample or the full set.
6. Disagreements are resolved by discussion or by an expert adjudicator.
7. The validated annotation file is released in the public layer, provided it does not contain copied expressive text.

## Suggested mechanic tags

A project may define its own taxonomy. A starting vocabulary could include:

- `area_control`
- `deck_building`
- `drafting`
- `worker_placement`
- `resource_management`
- `set_collection`
- `tile_placement`
- `role_selection`
- `hidden_information`
- `cooperative_play`
- `combat_resolution`
- `auction`
- `negotiation`
- `movement`
- `variable_player_powers`
- `campaign_or_legacy`
- `real_time`
- `push_your_luck`
- `deduction`
- `trading`

## Suggested end-condition types

- `fixed_round_limit`
- `score_threshold`
- `objective_completion`
- `elimination`
- `deck_or_resource_exhaustion`
- `time_limit`
- `scenario_condition`
- `cooperative_success_or_failure`
- `player_triggered_end`
- `hybrid`

## Suggested victory-trigger fields

Possible controlled values:

- `highest_score`
- `first_to_threshold`
- `complete_objective`
- `survive_until_end`
- `eliminate_opponents`
- `team_success`
- `scenario_specific`
- `no_single_winner`
- `unknown`

## Complexity annotation

Complexity can be annotated numerically or categorically.

Example categorical scale:

- `low`
- `medium`
- `high`
- `very_high`

Possible criteria:

- rulebook length;
- number of phases;
- number of exceptions;
- number of resource types;
- amount of conditional logic;
- degree of hidden information;
- interaction complexity;
- scoring complexity.

## Inter-annotator agreement

For a publishable corpus, measure agreement.

Possible metrics:

- Cohen's kappa for two annotators;
- Krippendorff's alpha for multiple annotators;
- percentage agreement for preliminary checks;
- F1-score against adjudicated labels for model evaluation.

## Public annotation rule

Do not copy rulebook passages into public annotation notes.
Write abstract descriptions in your own words.
"""
    (docs / "ANNOTATION_GUIDE.md").write_text(annotation_guide, encoding="utf-8")

    docs.mkdir(parents=True, exist_ok=True)

    provenance = {
        "corpus_name": corpus_name,
        "corpus_version": corpus_version,
        "built_by": built_by,
        "institution": institution,
        "contact_email": contact_email,
        "build_date": build_date,
        "crawl_date": crawl_date,
        "source_description": source_description,
        "intended_release": intended_release,
        "license_for_original_metadata": metadata_license,
        "notes": notes,
        "record_count": total_records,
        "rulebooks_dir": rulebooks_dir,
        "corpus_dir": corpus_out,
    }
    (docs / "corpus_provenance.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    (docs / "corpus_config_used.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Build a public/private analysis corpus from crawler output.")
    p.add_argument("--config", default="config.corpus.example.yaml", help="Path to corpus YAML configuration.")
    p.add_argument("--rulebooks-dir", default=None, help="Override crawler output directory.")
    p.add_argument("--corpus-dir", default=None, help="Override corpus output directory.")
    p.add_argument("--no-private", action="store_true", help="Do not create/copy private PDFs/TXTs/metadata.")
    p.add_argument("--manifest-only", action="store_true", help="Do not copy/link private files, only create manifests.")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)

    if args.rulebooks_dir is not None:
        cfg["rulebooks_dir"] = args.rulebooks_dir
    if args.corpus_dir is not None:
        cfg["corpus_dir"] = args.corpus_dir
    if args.no_private:
        cfg["private"]["enabled"] = False
    if args.manifest_only:
        cfg["private"]["file_strategy"] = "manifest_only"

    build_corpus(cfg)
    print(f"Corpus created at: {Path(cfg['corpus_dir']).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
