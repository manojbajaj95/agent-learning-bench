#!/usr/bin/env bash
# Reference policy: count seen cards, bet the color with the most left.
set -euo pipefail
python3 - <<'PY'
import json
from pathlib import Path

seen = Path("/app/.oracle-seen")
cards = seen.read_text().split() if seen.exists() else []
for line in Path("/app/view.txt").read_text().splitlines():
    if line.startswith("Last card:") and "(none" not in line:
        cards.append(line.split(":", 1)[1].strip())
seen.write_text("\n".join(cards) + "\n")
left = {c: 4 - cards.count(c) for c in ("red", "blue", "yellow")}
Path("/app/bet.json").write_text(json.dumps({"color": max(left, key=left.get)}) + "\n")
PY
