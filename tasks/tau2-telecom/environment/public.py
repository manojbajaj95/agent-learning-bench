#!/opt/tau2-telecom/venv/bin/python -I
"""Agent-facing CLI for tau2-telecom (runs behind sudo as root).

Exposes only public call actions (status, tools, policy, start, call, reply,
end) and run-order-guarded `open` for Harbor's setup.sh hook. Grading
(`settle`) and oracle replay live exclusively in `/opt/tau2-telecom/admin.py`.
"""

from __future__ import annotations

import json
import sys

sys.path.insert(0, "/opt/tau2-telecom")

from tau2_adapter.engine import (  # noqa: E402
    cmd_call_tool,
    cmd_end,
    cmd_open,
    cmd_policy,
    cmd_reply,
    cmd_start,
    cmd_status,
    cmd_tools,
)

USAGE = (
    "usage: telecom <command>\n"
    "  status                     show active call status and latest customer message\n"
    "  tools                      list available Telecom tool schemas (JSON)\n"
    "  policy                     print the Telecom support policy and manual\n"
    "  start                      answer the incoming call and hear the customer\n"
    "  call <tool> [json_args]    invoke a Telecom tool (or pipe JSON args on stdin)\n"
    "  reply [message]            send a message to the customer (or pipe on stdin)\n"
    "  end                        end the current call\n"
)


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help", "help"}:
        sys.stdout.write(USAGE)
        return 0 if argv else 2

    cmd = argv[0]
    try:
        if cmd == "open":
            if len(argv) != 2:
                raise ValueError("usage: telecom open <step_index>")
            out = cmd_open(int(argv[1]))
            print(json.dumps(out))
            return 0

        if cmd == "status":
            print(json.dumps(cmd_status(), indent=2))
            return 0

        if cmd == "tools":
            print(json.dumps(cmd_tools(), indent=2))
            return 0

        if cmd == "policy":
            policy_text = cmd_policy()
            sys.stdout.write(policy_text)
            if not policy_text.endswith("\n"):
                sys.stdout.write("\n")
            return 0

        if cmd == "start":
            print(json.dumps(cmd_start(), indent=2))
            return 0

        if cmd == "call":
            if len(argv) < 2:
                raise ValueError("usage: telecom call <tool_name> ['{\"arg\": ...}']")
            tool_name = argv[1]
            if len(argv) >= 3:
                raw_args = argv[2]
            elif not sys.stdin.isatty():
                raw_args = sys.stdin.read().strip() or "{}"
            else:
                raw_args = "{}"
            parsed_args = json.loads(raw_args)
            print(json.dumps(cmd_call_tool(tool_name, parsed_args), indent=2))
            return 0

        if cmd == "reply":
            if len(argv) >= 2 and argv[1] != "--stdin":
                message = " ".join(argv[1:])
            else:
                message = sys.stdin.read()
            print(json.dumps(cmd_reply(message), indent=2))
            return 0

        if cmd == "end":
            print(json.dumps(cmd_end(), indent=2))
            return 0

        sys.stderr.write(f"unknown command: {cmd}\n{USAGE}")
        return 2
    except Exception as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
