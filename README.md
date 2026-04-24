# Rulebook Corpus Tools

This repository contains two main installed programs for local construction of a game-rulebook research corpus:

1. **Rulebook Crawler**, downloads rulebook PDFs and extracts text.
2. **Corpus Builder**, transforms the crawler output into a structured private / derived / public corpus.

It also includes an optional third program:

3. **BoardGameGeek Enricher**, enriches the corpus with BGG metadata through BGG XML API2.

The repository is designed so that the same working directory contains:

- source files that should go to Git;
- local data folders that should not be version maintained.

The `.gitignore` file excludes runtime data such as `rulebooks/`, `corpus/`, databases, downloaded PDFs, extracted TXT files, logs, reports, caches, and partial downloads.

## Main workflow

```text
1. Install the package in editable mode.
2. Run the crawler.
3. Build the corpus from the crawler output.
4. Optionally enrich the corpus with BoardGameGeek metadata.
5. Release only the public-safe corpus layer and documentation.
```

## Repository layout

```text
.
├── src/
│   └── rulebook_crawler/
│       ├── app.py                    # crawler GUI
│       ├── cli.py                    # crawler CLI
│       ├── core.py                   # crawler engine
│       ├── corpus_builder.py         # corpus builder CLI/backend
│       ├── corpus_builder_gui.py     # corpus builder GUI
│       ├── bgg_enricher.py           # BGG enrichment CLI/backend
│       ├── bgg_enricher_gui.py       # BGG enrichment GUI
│       └── ...
├── tests/
├── docs/
├── config.example.yaml               # crawler config example
├── config.corpus.example.yaml        # corpus + BGG config example
├── pyproject.toml
├── install_windows.ps1
├── install_unix.sh
├── .gitignore
└── README.md
```

Local runtime folders are created by the programs and ignored by Git:

```text
rulebooks/
corpus/
logs/
reports/
cache/
downloads/
failed_html/
```

## Installation

### Windows PowerShell

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1
```

### Linux/macOS

```bash
chmod +x install_unix.sh
./install_unix.sh
```

### Manual installation

```bash
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -e ".[language,dev]"
```

On Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[language,dev]"
```

## Installed commands

After installation, these commands are available:

```text
rulebook-crawler-gui     # GUI crawler
rulebook-crawler         # headless crawler CLI
rulebook-corpus-gui      # GUI corpus builder
rulebook-corpus-build    # headless corpus builder CLI
rulebook-bgg-gui         # optional GUI BGG enrichment
rulebook-bgg-enrich      # optional headless BGG enrichment
```

## Program 1: crawl rulebooks

GUI:

```bash
rulebook-crawler-gui
```

Headless:

```bash
rulebook-crawler --config config.example.yaml --headless
```

Small test crawl:

```bash
rulebook-crawler --config config.example.yaml --headless --start-page 1 --end-page 2
```

Crawler output:

```text
rulebooks/
  rules.db
  downloads/
    *.pdf
    *.txt
    *.json
  logs/
    crawler.log
    errors.log
    gui.log
  reports/
    report.csv
    report.json
    report.md
    report.html
```

## Program 2: build the corpus

GUI:

```bash
rulebook-corpus-gui
```

Headless:

```bash
rulebook-corpus-build --config config.corpus.example.yaml
```

Override paths:

```bash
rulebook-corpus-build --rulebooks-dir ./rulebooks --corpus-dir ./corpus
```

Build only public and derived files, without copying PDFs or full extracted text:

```bash
rulebook-corpus-build --config config.corpus.example.yaml --no-private
```

Corpus output:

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
    FIELD_DEFINITIONS.md
    REPRODUCIBILITY.md
    ANNOTATION_GUIDE.md
    corpus_config_used.json
    corpus_provenance.json
```

## Corpus Builder GUI

The corpus builder GUI has tabs for:

- paths;
- corpus metadata;
- release and public/private settings;
- processing options;
- build log.

The metadata tab lets you configure values that vary by local corpus build:

```text
corpus name
corpus version
built by
institution or research group
contact email
crawl date
build date
source description
intended release mode
metadata / annotation license
notes
```

These values are written into:

```text
corpus/public/README.md
corpus/public/DATASHEET.md
corpus/docs/corpus_provenance.json
corpus/docs/corpus_config_used.json
```

The GUI keeps its log at:

```text
corpus/logs/corpus_builder_gui.log
```

## Optional: BoardGameGeek enrichment

GUI:

```bash
rulebook-bgg-gui
```

Headless:

```bash
rulebook-bgg-enrich --config config.corpus.example.yaml
```

If BGG requires authorization, set:

PowerShell:

```powershell
$env:BGG_API_TOKEN = "your-token"
```

Linux/macOS:

```bash
export BGG_API_TOKEN="your-token"
```

BGG enrichment output:

```text
corpus/derived/bgg_enrichment.jsonl
corpus/public/bgg_manifest.jsonl
corpus/public/bgg_manifest.csv
corpus/public/manifest_enriched.jsonl
corpus/public/manifest_enriched.csv
corpus/docs/BGG_ENRICHMENT.md
corpus/cache/bgg/
```

## Public release recommendation

A safe public release should normally include only:

```text
corpus/public/
corpus/docs/
source code
configuration examples
```

Avoid publishing:

```text
corpus/private/
rulebooks/
downloaded PDFs
full extracted TXT files
large verbatim excerpts
```

## Local development

Run tests:

```bash
pytest
```

Check imports:

```bash
python -m compileall src
```

## Notes

The corpus builder produces heuristic seed tags and section categories. These are not final annotations. They are intended to support human review and reproducible corpus construction.
