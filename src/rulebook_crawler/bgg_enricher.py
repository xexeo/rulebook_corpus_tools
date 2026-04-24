from __future__ import annotations

import argparse
import csv
import difflib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlencode

import requests
import yaml


DEFAULT_CONFIG = {
    "corpus_dir": "./corpus",
    "rulebooks_dir": "./rulebooks",
    "bgg": {
        "enabled": True,
        "api_token_env": "BGG_API_TOKEN",
        "api_base": "https://boardgamegeek.com/xmlapi2",
        "request_delay_seconds": 5.0,
        "timeout_seconds": 60,
        "retries": 3,
        "backoff_seconds": 10.0,
        "cache_dir": "./corpus/cache/bgg",
        "match_threshold": 0.88,
        "ambiguous_threshold": 0.80,
        "max_candidates_saved": 8,
        "merge_into_public_manifest": True,
        "enrich_private_sidecars": True,
        "sidecar_bgg_key": "bgg",
        "write_raw_xml_cache": True,
        "force_refresh": False,
        "title_cleanup_patterns": [
            r"\b(rulebook|rules|rulesheet|rule sheet|règles|regles|regra|regras|reglamento|regolamento)\b",
            r"\b(in english|in french|in portuguese|in spanish|in italian)\b",
        ],
    },
}


@dataclass
class ManifestRecord:
    rule_id: str
    title: str
    selected_language: str
    source_url: str = ""
    pdf_sha256: str = ""
    original_filename: str = ""


@dataclass
class BggCandidate:
    bgg_id: str
    name: str
    year_published: Optional[int]
    score: float


ProgressCallback = Callable[[int, int, str, str], None]
LogCallback = Callable[[str], None]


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
        if p.exists():
            with p.open("r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
            cfg = deep_update(cfg, loaded)
    return cfg


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = []
    for row in rows:
        for key in row.keys():
            if key not in keys:
                keys.append(key)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def read_manifest(corpus_dir: Path) -> list[ManifestRecord]:
    rows = read_jsonl(corpus_dir / "public" / "manifest.jsonl")
    records = []
    for row in rows:
        rid = str(row.get("rule_id") or "").strip()
        title = str(row.get("title") or "").strip()
        if rid and title:
            records.append(ManifestRecord(
                rule_id=rid,
                title=title,
                selected_language=str(row.get("selected_language") or ""),
                source_url=str(row.get("source_url") or ""),
                pdf_sha256=str(row.get("pdf_sha256") or ""),
                original_filename=str(row.get("original_filename") or ""),
            ))
    return records


def normalize_title(title: str, patterns: list[str]) -> str:
    t = re.sub(r"[_\-]+", " ", title)
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\[[^]]*\]", " ", t)
    for pat in patterns:
        t = re.sub(pat, " ", t, flags=re.I)
    t = re.sub(r"\bpdf\b", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" -_:;,.")
    return t or title


def comparable_title(title: str) -> str:
    title = title.lower().replace("&", " and ")
    title = re.sub(r"[^a-z0-9]+", " ", title)
    title = re.sub(r"\b(the|a|an|and|of|for|to|de|la|le|les|des|du)\b", " ", title)
    return re.sub(r"\s+", " ", title).strip()


def title_similarity(a: str, b: str) -> float:
    ca, cb = comparable_title(a), comparable_title(b)
    if not ca or not cb:
        return 0.0
    seq = difflib.SequenceMatcher(None, ca, cb).ratio()
    ta, tb = set(ca.split()), set(cb.split())
    jac = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    cont = len(ta & tb) / min(len(ta), len(tb)) if ta and tb else 0.0
    return round(max(seq, 0.65 * jac + 0.35 * cont), 4)


class BggClient:
    def __init__(self, cfg: dict[str, Any], log: Optional[LogCallback] = None):
        self.cfg = cfg
        self.bgg = cfg["bgg"]
        self.log = log or (lambda msg: None)
        self.api_base = self.bgg["api_base"].rstrip("/")
        self.cache_dir = Path(self.bgg["cache_dir"])
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.last_request_at = 0.0
        self.session = requests.Session()
        token = os.environ.get(self.bgg.get("api_token_env", "BGG_API_TOKEN"), "").strip()
        if token:
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            self.log("Using BGG bearer token from environment.")
        else:
            self.log("No BGG bearer token found. Public/unauthorized calls may fail if BGG requires authentication.")
        self.session.headers.update({"User-Agent": "RulebookCorpusBGGEnricher/0.1"})

    def _cache_path(self, kind: str, key: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", key)[:180]
        return self.cache_dir / kind / f"{safe}.xml"

    def _rate_limit(self) -> None:
        delay = float(self.bgg["request_delay_seconds"])
        elapsed = time.time() - self.last_request_at
        if elapsed < delay:
            time.sleep(delay - elapsed)

    def fetch_xml(self, kind: str, endpoint: str, params: dict[str, Any], cache_key: str) -> str:
        cache_path = self._cache_path(kind, cache_key)
        cache_path.parent.mkdir(parents=True, exist_ok=True)

        if cache_path.exists() and not self.bgg.get("force_refresh", False):
            return cache_path.read_text(encoding="utf-8", errors="ignore")

        url = f"{self.api_base}/{endpoint}?{urlencode(params)}"
        last_error = None
        for attempt in range(1, int(self.bgg["retries"]) + 2):
            try:
                self._rate_limit()
                resp = self.session.get(url, timeout=int(self.bgg["timeout_seconds"]))
                self.last_request_at = time.time()
                if resp.status_code == 202:
                    raise RuntimeError("BGG returned HTTP 202, try again later.")
                resp.raise_for_status()
                xml = resp.text
                if self.bgg.get("write_raw_xml_cache", True):
                    cache_path.write_text(xml, encoding="utf-8")
                return xml
            except Exception as exc:
                last_error = exc
                if attempt > int(self.bgg["retries"]):
                    break
                sleep_for = float(self.bgg["backoff_seconds"]) * attempt
                self.log(f"BGG request retry {attempt}: {exc}. Sleeping {sleep_for:.1f}s.")
                time.sleep(sleep_for)
        raise RuntimeError(str(last_error))

    def search(self, query: str) -> list[BggCandidate]:
        xml = self.fetch_xml("search", "search", {"query": query, "type": "boardgame"}, query)
        root = ET.fromstring(xml)
        out = []
        for item in root.findall("item"):
            bgg_id = item.attrib.get("id") or ""
            name_el = item.find("name")
            if not bgg_id or name_el is None:
                continue
            name = name_el.attrib.get("value") or ""
            year = None
            year_el = item.find("yearpublished")
            if year_el is not None:
                try:
                    year = int(year_el.attrib.get("value", ""))
                except ValueError:
                    pass
            out.append(BggCandidate(bgg_id, name, year, title_similarity(query, name)))
        out.sort(key=lambda c: c.score, reverse=True)
        return out

    def thing(self, bgg_id: str) -> dict[str, Any]:
        xml = self.fetch_xml("thing", "thing", {"id": bgg_id, "stats": 1}, bgg_id)
        root = ET.fromstring(xml)
        item = root.find("item")
        if item is None:
            return {"bgg_id": bgg_id, "found": False}
        return parse_thing_item(item)


def int_value(item: ET.Element, tag: str) -> Optional[int]:
    el = item.find(tag)
    if el is None:
        return None
    try:
        return int(el.attrib.get("value", ""))
    except ValueError:
        return None


def float_stat(stats: Optional[ET.Element], tag: str) -> Optional[float]:
    if stats is None:
        return None
    el = stats.find(tag)
    if el is None:
        return None
    try:
        return float(el.attrib.get("value", ""))
    except ValueError:
        return None


def int_stat(stats: Optional[ET.Element], tag: str) -> Optional[int]:
    val = float_stat(stats, tag)
    return int(val) if val is not None else None


def parse_thing_item(item: ET.Element) -> dict[str, Any]:
    primary = None
    names = []
    for name_el in item.findall("name"):
        name = name_el.attrib.get("value") or ""
        if name:
            names.append(name)
        if name_el.attrib.get("type") == "primary":
            primary = name

    links = {}
    for link in item.findall("link"):
        typ, val = link.attrib.get("type"), link.attrib.get("value")
        if typ and val:
            links.setdefault(typ, []).append(val)

    stats = item.find("statistics/ratings")
    ranks = []
    if stats is not None:
        ranks_el = stats.find("ranks")
        if ranks_el is not None:
            for rank in ranks_el.findall("rank"):
                raw = rank.attrib.get("value")
                ranks.append({
                    "name": rank.attrib.get("name"),
                    "friendlyname": rank.attrib.get("friendlyname"),
                    "value": int(raw) if raw and raw.isdigit() else None,
                })

    return {
        "bgg_id": item.attrib.get("id"),
        "bgg_type": item.attrib.get("type"),
        "name": primary or (names[0] if names else None),
        "alternate_names": sorted(set(n for n in names if n != primary)),
        "year_published": int_value(item, "yearpublished"),
        "min_players": int_value(item, "minplayers"),
        "max_players": int_value(item, "maxplayers"),
        "playing_time": int_value(item, "playingtime"),
        "min_playtime": int_value(item, "minplaytime"),
        "max_playtime": int_value(item, "maxplaytime"),
        "min_age": int_value(item, "minage"),
        "thumbnail": (item.findtext("thumbnail") or "").strip() or None,
        "image": (item.findtext("image") or "").strip() or None,
        "categories": sorted(set(links.get("boardgamecategory", []))),
        "mechanics": sorted(set(links.get("boardgamemechanic", []))),
        "families": sorted(set(links.get("boardgamefamily", []))),
        "designers": sorted(set(links.get("boardgamedesigner", []))),
        "artists": sorted(set(links.get("boardgameartist", []))),
        "publishers": sorted(set(links.get("boardgamepublisher", []))),
        "average_rating": float_stat(stats, "average"),
        "bayes_average": float_stat(stats, "bayesaverage"),
        "users_rated": int_stat(stats, "usersrated"),
        "average_weight": float_stat(stats, "averageweight"),
        "num_weights": int_stat(stats, "numweights"),
        "owned": int_stat(stats, "owned"),
        "ranks": ranks,
    }


def make_match_row(rec: ManifestRecord, cleaned: str, candidates: list[BggCandidate], thing: Optional[dict[str, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    threshold = float(cfg["bgg"]["match_threshold"])
    ambiguous = float(cfg["bgg"]["ambiguous_threshold"])
    best = candidates[0] if candidates else None
    if best is None:
        status, review = "not_found", True
    elif best.score >= threshold:
        status, review = "matched", False
    elif best.score >= ambiguous:
        status, review = "ambiguous", True
    else:
        status, review = "low_confidence", True
    return {
        "rule_id": rec.rule_id,
        "title": rec.title,
        "cleaned_title": cleaned,
        "selected_language": rec.selected_language,
        "source_url": rec.source_url,
        "pdf_sha256": rec.pdf_sha256,
        "match_status": status,
        "needs_human_review": review,
        "candidate_count": len(candidates),
        "best_bgg_id": best.bgg_id if best else None,
        "best_bgg_name": best.name if best else None,
        "best_bgg_year": best.year_published if best else None,
        "match_score": best.score if best else 0.0,
        "candidates": [
            {"bgg_id": c.bgg_id, "name": c.name, "year_published": c.year_published, "score": c.score}
            for c in candidates[: int(cfg["bgg"]["max_candidates_saved"])]
        ],
        "bgg": thing if status == "matched" else None,
    }


def flatten(row: dict[str, Any]) -> dict[str, Any]:
    bgg = row.get("bgg") or {}
    rank = None
    for r in bgg.get("ranks") or []:
        if r.get("name") == "boardgame":
            rank = r.get("value")
            break
    return {
        "rule_id": row["rule_id"],
        "title": row["title"],
        "cleaned_title": row["cleaned_title"],
        "selected_language": row["selected_language"],
        "bgg_match_status": row["match_status"],
        "bgg_needs_human_review": row["needs_human_review"],
        "bgg_candidate_count": row["candidate_count"],
        "bgg_match_score": row["match_score"],
        "bgg_id": row["best_bgg_id"],
        "bgg_name": row["best_bgg_name"],
        "bgg_year_published": row["best_bgg_year"],
        "bgg_min_players": bgg.get("min_players"),
        "bgg_max_players": bgg.get("max_players"),
        "bgg_playing_time": bgg.get("playing_time"),
        "bgg_min_age": bgg.get("min_age"),
        "bgg_average_rating": bgg.get("average_rating"),
        "bgg_bayes_average": bgg.get("bayes_average"),
        "bgg_users_rated": bgg.get("users_rated"),
        "bgg_average_weight": bgg.get("average_weight"),
        "bgg_num_weights": bgg.get("num_weights"),
        "bgg_rank": rank,
        "bgg_categories": ";".join(bgg.get("categories") or []),
        "bgg_mechanics": ";".join(bgg.get("mechanics") or []),
        "bgg_families": ";".join(bgg.get("families") or []),
        "bgg_designers": ";".join(bgg.get("designers") or []),
        "bgg_publishers": ";".join(bgg.get("publishers") or []),
        "bgg_thumbnail": bgg.get("thumbnail"),
        "bgg_image": bgg.get("image"),
    }


def merge_public_manifest(corpus_dir: Path, flat: list[dict[str, Any]]) -> None:
    path = corpus_dir / "public" / "manifest.jsonl"
    manifest = read_jsonl(path)
    by_id = {r["rule_id"]: r for r in flat}
    merged = [{**row, **by_id.get(row.get("rule_id"), {})} for row in manifest]
    write_jsonl(corpus_dir / "public" / "manifest_enriched.jsonl", merged)
    write_csv(corpus_dir / "public" / "manifest_enriched.csv", merged)


def enrich_sidecars(rulebooks_dir: Path, rows: list[dict[str, Any]], key: str) -> None:
    downloads = rulebooks_dir / "downloads"
    if not downloads.exists():
        return
    by_url = {r.get("source_url"): r for r in rows if r.get("source_url")}
    by_title = {r.get("title"): r for r in rows if r.get("title")}
    for sidecar in downloads.glob("*.json"):
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except Exception:
            continue
        row = by_url.get(data.get("selected_url")) or by_title.get(data.get("title"))
        if not row:
            continue
        data[key] = {
            "match_status": row["match_status"],
            "needs_human_review": row["needs_human_review"],
            "match_score": row["match_score"],
            "bgg_id": row["best_bgg_id"],
            "bgg_name": row["best_bgg_name"],
            "bgg": row.get("bgg"),
        }
        sidecar.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def write_docs(corpus_dir: Path, cfg: dict[str, Any]) -> None:
    docs = corpus_dir / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    text = f"""# BGG Enrichment

This corpus was enriched with metadata from BoardGameGeek XML API2.

## Purpose

The enrichment connects rulebook text analysis with structured board-game metadata.

Possible analyses include:

- relation between rulebook length and BGG weight;
- relation between extracted mechanics and BGG mechanics;
- changes in rulebook style by year;
- association between end-game triggers and game categories;
- comparison of play time, player count, and textual complexity;
- validation of human mechanic annotations against BGG community metadata.

## Inputs

The script reads:

```text
corpus/public/manifest.jsonl
```

## Outputs

```text
corpus/derived/bgg_enrichment.jsonl
corpus/public/bgg_manifest.jsonl
corpus/public/bgg_manifest.csv
corpus/public/manifest_enriched.jsonl
corpus/public/manifest_enriched.csv
corpus/cache/bgg/
```

## Matching

Matching is approximate and based on title search.
Check `bgg_needs_human_review` before treating a match as validated.

Statuses:

- `matched`
- `ambiguous`
- `low_confidence`
- `not_found`
- `error`

## Authentication

If BGG requires a token, set:

```text
{cfg["bgg"].get("api_token_env", "BGG_API_TOKEN")}
```

## Rate limiting

The configured delay is:

```text
{cfg["bgg"].get("request_delay_seconds")} seconds
```

Raw XML is cached to avoid repeated calls.
"""
    (docs / "BGG_ENRICHMENT.md").write_text(text, encoding="utf-8")


def enrich_bgg(cfg: dict[str, Any], log: Optional[LogCallback] = None, progress: Optional[ProgressCallback] = None) -> None:
    log = log or (lambda msg: None)
    corpus_dir = Path(cfg["corpus_dir"])
    rulebooks_dir = Path(cfg.get("rulebooks_dir", "./rulebooks"))
    records = read_manifest(corpus_dir)
    if not records:
        raise FileNotFoundError(f"No records found in {corpus_dir / 'public' / 'manifest.jsonl'}")

    client = BggClient(cfg, log=log)
    rows, flat = [], []

    for idx, rec in enumerate(records, start=1):
        cleaned = normalize_title(rec.title, cfg["bgg"].get("title_cleanup_patterns", []))
        if progress:
            progress(idx, len(records), rec.title, "searching")
        log(f"[{idx}/{len(records)}] Searching BGG: {rec.title} -> {cleaned}")
        try:
            candidates = client.search(cleaned)
            best = candidates[0] if candidates else None
            thing = None
            if best and best.score >= float(cfg["bgg"]["match_threshold"]):
                log(f"Matched candidate {best.bgg_id}: {best.name} ({best.score:.3f}); fetching details.")
                if progress:
                    progress(idx, len(records), rec.title, "fetching details")
                thing = client.thing(best.bgg_id)
            row = make_match_row(rec, cleaned, candidates, thing, cfg)
        except Exception as exc:
            log(f"ERROR for {rec.title}: {exc}")
            row = {
                "rule_id": rec.rule_id,
                "title": rec.title,
                "cleaned_title": cleaned,
                "selected_language": rec.selected_language,
                "source_url": rec.source_url,
                "pdf_sha256": rec.pdf_sha256,
                "match_status": "error",
                "needs_human_review": True,
                "candidate_count": 0,
                "best_bgg_id": None,
                "best_bgg_name": None,
                "best_bgg_year": None,
                "match_score": 0.0,
                "candidates": [],
                "bgg": None,
                "error": str(exc),
            }
        rows.append(row)
        flat.append(flatten(row))
        if progress:
            progress(idx, len(records), rec.title, row["match_status"])

    write_jsonl(corpus_dir / "derived" / "bgg_enrichment.jsonl", rows)
    write_jsonl(corpus_dir / "public" / "bgg_manifest.jsonl", flat)
    write_csv(corpus_dir / "public" / "bgg_manifest.csv", flat)

    if cfg["bgg"].get("merge_into_public_manifest", True):
        merge_public_manifest(corpus_dir, flat)

    if cfg["bgg"].get("enrich_private_sidecars", True):
        enrich_sidecars(rulebooks_dir, rows, cfg["bgg"].get("sidecar_bgg_key", "bgg"))

    write_docs(corpus_dir, cfg)
    log("BGG enrichment completed.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Enrich corpus with BoardGameGeek XML API2 metadata.")
    p.add_argument("--config", default="config.corpus.example.yaml")
    p.add_argument("--corpus-dir", default=None)
    p.add_argument("--rulebooks-dir", default=None)
    p.add_argument("--force-refresh", action="store_true")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    if args.corpus_dir:
        cfg["corpus_dir"] = args.corpus_dir
    if args.rulebooks_dir:
        cfg["rulebooks_dir"] = args.rulebooks_dir
    if args.force_refresh:
        cfg["bgg"]["force_refresh"] = True
    enrich_bgg(cfg, log=print)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
