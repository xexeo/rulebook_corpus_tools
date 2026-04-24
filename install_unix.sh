#!/usr/bin/env bash
set -euo pipefail

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[language,dev]"

echo ""
echo "Installed commands:"
echo "  rulebook-crawler-gui"
echo "  rulebook-corpus-gui"
echo "  rulebook-bgg-gui"
echo "  rulebook-crawler"
echo "  rulebook-corpus-build"
echo "  rulebook-bgg-enrich"
