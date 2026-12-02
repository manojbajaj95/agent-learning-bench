#!/opt/tau2-telecom/venv/bin/python -I
"""Root-only verifier and oracle CLI for tau2-telecom."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "/opt/tau2-telecom")

from tau2_adapter.engine import (  # noqa: E402
    cmd_open,
    cmd_oracle_solve,
    cmd_policy,
    cmd_settle,
)


def main(argv: list[str]) -> int:
    if not argv:
        sys.stderr.write("usage: admin.py open|settle|oracle-solve <step_index> | export-policy <path>\n")
        return 2

    cmd = argv[0]
    try:
        if cmd == "open":
            print(json.dumps(cmd_open(int(argv[1]))))
            return 0
        if cmd == "settle":
            print(json.dumps(cmd_settle(int(argv[1]))))
            return 0
        if cmd == "oracle-solve":
            print(json.dumps(cmd_oracle_solve(int(argv[1]))))
            return 0
        if cmd == "export-policy":
            dest = Path(argv[1])
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(cmd_policy(), encoding="utf-8")
            return 0
        sys.stderr.write(f"unknown admin command: {cmd}\n")
        return 2
    except Exception as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
