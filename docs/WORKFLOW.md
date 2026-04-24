# Local Corpus Construction Workflow

## Step 1: Install

Use the repository root as your working directory.

```bash
pip install -e ".[language,dev]"
```

## Step 2: Configure the crawler

Edit:

```text
config.example.yaml
```

Important fields:

```yaml
output_dir: "./rulebooks"
start_page: 1
end_page: null
download:
  initial_concurrency: 10
```

## Step 3: Crawl

GUI:

```bash
rulebook-crawler-gui
```

Headless:

```bash
rulebook-crawler --config config.example.yaml --headless
```

## Step 4: Configure the corpus

Use the corpus builder GUI:

```bash
rulebook-corpus-gui
```

Or edit:

```text
config.corpus.example.yaml
```

Important fields:

```yaml
rulebooks_dir: "./rulebooks"
corpus_dir: "./corpus"

corpus_metadata:
  corpus_name: "Game Rulebook Analysis Corpus"
  corpus_version: "0.1.0-local"
  built_by: ""
  institution: ""
  contact_email: ""
  build_date: ""
  crawl_date: ""
```

## Step 5: Build corpus

GUI:

```bash
rulebook-corpus-gui
```

Headless:

```bash
rulebook-corpus-build --config config.corpus.example.yaml
```

## Step 6: Optional BGG enrichment

```bash
rulebook-bgg-enrich --config config.corpus.example.yaml
```

## Step 7: Release public layer

Recommended public release:

```text
corpus/public/
corpus/docs/
```

Do not release the private layer without rights clearance.
