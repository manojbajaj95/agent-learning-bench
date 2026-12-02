#!/usr/bin/env bash
set -euo pipefail

# Download pinned Sierra tau2-bench v1.0.1 into data/tau2-bench/.
# License: MIT (Copyright (c) 2025 Sierra Research).

ROOT="$(cd "$(dirname "$0")" && pwd)"
DEST="$ROOT/data/tau2-bench"
REPO="https://github.com/sierra-research/tau2-bench.git"
TAG="v1.0.1"
EXPECTED_COMMIT="fc0055dc4e0a316c3f83133267fbd6faaa770992"

mkdir -p "$ROOT/data"

if [ -d "$DEST/.git" ]; then
  ACTUAL="$(git -C "$DEST" rev-parse HEAD 2>/dev/null || true)"
  if [ "$ACTUAL" = "$EXPECTED_COMMIT" ]; then
    echo "tau2-bench $TAG ($EXPECTED_COMMIT) already present at $DEST"
    exit 0
  fi
  rm -rf "$DEST"
fi

git clone --depth 1 --branch "$TAG" "$REPO" "$DEST"
ACTUAL="$(git -C "$DEST" rev-parse HEAD)"
if [ "$ACTUAL" != "$EXPECTED_COMMIT" ]; then
  echo "error: expected commit $EXPECTED_COMMIT for $TAG, got $ACTUAL" >&2
  exit 1
fi

echo "Downloaded tau2-bench $TAG ($ACTUAL) to $DEST"
