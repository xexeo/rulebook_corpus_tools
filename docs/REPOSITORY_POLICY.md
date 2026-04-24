# Repository Policy

This repository is designed to contain both source code and local generated data, but only source code and configuration examples should be version maintained.

## Versioned

Commit:

```text
src/
tests/
docs/
README.md
pyproject.toml
config.example.yaml
config.corpus.example.yaml
install_windows.ps1
install_unix.sh
.gitignore
```

## Not versioned

Do not commit:

```text
rulebooks/
corpus/
logs/
reports/
downloads/
cache/
*.db
*.pdf
*.txt
*.part
```

## Reason

Downloaded rulebooks and extracted text may be copyright-sensitive and large.
The public corpus layer should be generated locally and reviewed before release.
