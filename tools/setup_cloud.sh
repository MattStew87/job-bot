#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

python_bin="${PYTHON:-python3.12}"
"$python_bin" -c 'import sys; assert sys.version_info[:2] == (3, 12), "Use Python 3.12"'
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); if(major < 22 || (major === 22 && minor < 12)) throw Error("Use Node 22.12 or later")'
"$python_bin" -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python -m pip check
npm ci --ignore-scripts --no-fund --no-audit
.venv/bin/python -m playwright install chromium
npm run build
