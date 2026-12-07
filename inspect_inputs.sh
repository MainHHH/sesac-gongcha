#!/bin/bash
# Read only: lists Bronze inputs and JSON field names; never writes AWS resources.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install -q -r requirements-silver-local.txt
.venv/bin/python src/glue/silver/inventory.py --output silver_inventory.json
