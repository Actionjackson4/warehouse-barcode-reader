#!/usr/bin/env bash
# One-time Mac setup for the warehouse barcode / OCR reader.
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is required. Install from https://brew.sh"
  exit 1
fi

echo "Installing zbar (needed by pyzbar)..."
brew list zbar >/dev/null 2>&1 || brew install zbar

PYTHON=""
if command -v python3.12 >/dev/null 2>&1; then
  PYTHON="$(command -v python3.12)"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
else
  echo "Python 3.12+ is required. Try: brew install python@3.12"
  exit 1
fi

echo "Using $PYTHON"
"$PYTHON" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo
echo "Setup complete."
echo "Activate later with:  source .venv/bin/activate"
echo "Then try:             python barcode_reader.py samples/pallet_example.jpg"
