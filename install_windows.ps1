# Install Rulebook Corpus Tools in editable mode on Windows.
# Run from the repository root:
#   powershell -ExecutionPolicy Bypass -File install_windows.ps1

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[language,dev]"

Write-Host ""
Write-Host "Installed commands:"
Write-Host "  rulebook-crawler-gui"
Write-Host "  rulebook-corpus-gui"
Write-Host "  rulebook-bgg-gui"
Write-Host "  rulebook-crawler"
Write-Host "  rulebook-corpus-build"
Write-Host "  rulebook-bgg-enrich"
