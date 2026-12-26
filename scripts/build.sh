#!/usr/bin/env bash
set -eu

# Vite transpiles TypeScript independently of the type checker.
tsc --noEmit &
types=$!
status=0
vite build || status=$?
wait "$types" || status=$?
exit "$status"
