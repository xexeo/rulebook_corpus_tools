from __future__ import annotations

from pathlib import Path
import csv
import html
import json

from .database import RuleDatabase


def export_reports(db: RuleDatabase, report_dir: Path, formats: list[str]) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    rows = [dict(row) for row in db.all_rules()]
    counts = db.count_by_status()

    if "csv" in formats:
        export_csv(rows, report_dir / "report.csv")

    if "json" in formats:
        export_json(rows, counts, report_dir / "report.json")

    if "markdown" in formats:
        export_markdown(rows, counts, report_dir / "report.md")

    if "html" in formats:
        export_html(rows, counts, report_dir / "report.html")


def export_csv(rows: list[dict], path: Path) -> None:
    fieldnames = [
        "id",
        "title",
        "page",
        "selected_language",
        "selected_url",
        "filename",
        "status",
        "attempts",
        "file_size",
        "sha256",
        "detected_language",
        "error",
        "discovered_at",
        "updated_at",
        "downloaded_at",
    ]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def export_json(rows: list[dict], counts: dict[str, int], path: Path) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(
            {"summary": counts, "rules": rows},
            f,
            ensure_ascii=False,
            indent=2,
        )


def export_markdown(rows: list[dict], counts: dict[str, int], path: Path) -> None:
    lines = ["# Rulebook Crawler Report", "", "## Summary", ""]
    for status, n in sorted(counts.items()):
        lines.append(f"- {status}: {n}")

    lines += [
        "",
        "## Failed",
        "",
        "| Page | Title | Language | Error |",
        "|---:|---|---|---|",
    ]

    failed = [r for r in rows if r.get("status") == "failed"]
    for r in failed:
        lines.append(
            f"| {r.get('page')} | {escape_md(r.get('title'))} | "
            f"{escape_md(r.get('selected_language'))} | {escape_md(r.get('error'))} |"
        )

    lines += [
        "",
        "## Downloaded",
        "",
        "| Page | Title | Language | File |",
        "|---:|---|---|---|",
    ]

    downloaded = [r for r in rows if r.get("status") == "downloaded"]
    for r in downloaded:
        lines.append(
            f"| {r.get('page')} | {escape_md(r.get('title'))} | "
            f"{escape_md(r.get('selected_language'))} | {escape_md(r.get('filename'))} |"
        )

    path.write_text("\n".join(lines), encoding="utf-8")


def export_html(rows: list[dict], counts: dict[str, int], path: Path) -> None:
    body = ["<h1>Rulebook Crawler Report</h1>", "<h2>Summary</h2>", "<ul>"]
    for status, n in sorted(counts.items()):
        body.append(f"<li>{html.escape(status)}: {n}</li>")
    body.append("</ul>")

    body.append("<h2>Rules</h2>")
    body.append("<table border='1' cellspacing='0' cellpadding='4'>")
    body.append(
        "<tr><th>Page</th><th>Title</th><th>Language</th><th>Status</th>"
        "<th>File</th><th>Error</th></tr>"
    )
    for r in rows:
        body.append(
            "<tr>"
            f"<td>{html.escape(str(r.get('page') or ''))}</td>"
            f"<td>{html.escape(str(r.get('title') or ''))}</td>"
            f"<td>{html.escape(str(r.get('selected_language') or ''))}</td>"
            f"<td>{html.escape(str(r.get('status') or ''))}</td>"
            f"<td>{html.escape(str(r.get('filename') or ''))}</td>"
            f"<td>{html.escape(str(r.get('error') or ''))}</td>"
            "</tr>"
        )
    body.append("</table>")

    doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>Rulebook Crawler Report</title></head><body>"
        + "\n".join(body)
        + "</body></html>"
    )
    path.write_text(doc, encoding="utf-8")


def escape_md(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("|", "\\|").replace("\n", " ")
