#!/usr/bin/env bash
set -euo pipefail

# Run from repository root.
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Critical lint rules on all source and tests; legacy formatting migration is gradual.
uv run --no-sync ruff check gateway tests
uv run --no-sync python scripts/check_submission_hygiene.py
uv run --no-sync ruff format --check gateway/__main__.py tests/test_cli.py

# Type-check the WHOLE gateway package (38 modules), not a 4-file slice.
uv run --no-sync mypy --config-file mypy.ini gateway

uv run --no-sync python -m pytest -q \
  --cov=gateway \
  --cov-report=term-missing:skip-covered \
  --cov-report=xml \
  --cov-fail-under=70
