#!/usr/bin/env bash
set -euo pipefail

sudo -n /usr/local/libexec/tally-view

rm -- "$0"
