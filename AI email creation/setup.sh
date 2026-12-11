#!/bin/sh
set -eu
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required. Install Python 3.10 or newer and run this again."
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10 or newer is required."
  exit 1
fi

python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
echo
echo "Setup complete. Start the app with ./launch.sh"
