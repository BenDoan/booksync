#!/usr/bin/env bash
set -eu

# CI starts with an empty checkout. Local runs reuse installed dependencies.
frontend() {
  if [[ ${1:-} == --ci ]]; then
    npm ci --no-audit --no-fund
  fi
  npm run build
}

frontend "$@" &
build=$!
if [[ ${1:-} == --ci ]]; then
  if ! python -m pip install -r requirements-dev.txt; then
    wait "$build" || true
    exit 1
  fi
fi
python -m unittest discover -v &
backend=$!

# The browser suite needs the built app and Chromium, but uses its own
# temporary library and loopback ports, so it can overlap backend tests.
status=0
if [[ ${1:-} == --ci ]]; then
  python -m playwright install --with-deps --only-shell chromium || status=$?
fi
wait "$build" || status=$?
if (( status == 0 )); then
  python -m tests.bulk_ui || status=$?
fi
wait "$backend" || status=$?
exit "$status"
