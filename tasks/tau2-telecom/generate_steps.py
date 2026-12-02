#!/usr/bin/env python3
"""Generate Harbor steps, environment data bundle, and task.toml for tau2-telecom.

  python3 generate_steps.py                     # default 30-call ALB split
  python3 generate_steps.py --split official-test  # 40-call official test split
  python3 generate_steps.py --split small       # 20-call single-fault split
  python3 generate_steps.py --n 6               # first N calls only
  python3 generate_steps.py --check             # validate split without writing
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_REPO = ROOT / "data" / "tau2-bench"
UPSTREAM_TELECOM = DATA_REPO / "data" / "tau2" / "domains" / "telecom"
UPSTREAM_USER_SIM = DATA_REPO / "data" / "tau2" / "user_simulator"

ENV_DIR = ROOT / "environment"
ENV_DATA = ENV_DIR / "data" / "tau2"
MANIFEST_PATH = ENV_DIR / "manifest.json"
STEPS_DIR = ROOT / "steps"
INSTRUCTION = (ROOT / "instruction.md").read_text(encoding="utf-8")

sys.dont_write_bytecode = True
sys.path.insert(0, str(ENV_DIR))

from tau2_adapter.split import (  # noqa: E402
    HELD_OUT_PAIRS,
    PINNED_TAU2_COMMIT,
    PINNED_TAU2_VERSION,
    StepSpec,
    build_split,
)

REQUIRED_TELECOM_FILES = (
    "db.toml",
    "user_db.toml",
    "main_policy.md",
    "main_policy_solo.md",
    "tech_support_manual.md",
    "tech_support_workflow.md",
    "tech_support_workflow_solo.md",
)

SETUP_SH = """\
#!/usr/bin/env bash
set -euo pipefail
telecom open {step_index}
rm -- "$0"
"""

TEST_SH = """\
#!/usr/bin/env bash
set -euo pipefail
/opt/tau2-telecom/venv/bin/python -I /opt/tau2-telecom/admin.py settle {step_index}
"""

SOLVE_SH = """\
#!/usr/bin/env bash
set -euo pipefail
/opt/tau2-telecom/venv/bin/python -I /opt/tau2-telecom/admin.py oracle-solve {step_index}
"""

TASK_HEAD = """\
schema_version = "1.4"
artifacts = ["/app/call", "/app/desk", "/app/sessions"]
multi_step_reward_strategy = "mean"

[task]
name = "agent-learning-bench/tau2-telecom"
version = "0.1.0"
description = "Multi-step tau2-bench Telecom technical support with held-out fault combinations"
keywords = ["tau2-bench", "telecom", "support", "multi-step", "continual-learning", "holdout"]

[[task.authors]]
name = "Manoj Bajaj"
email = "manoj@example.com"

[metadata]
difficulty = "hard"
category = "customer-support"
tags = ["tau2-bench", "telecom", "multi-step", "learning", "holdout"]
upstream_repo = "https://github.com/sierra-research/tau2-bench"
upstream_version = "{version}"
upstream_commit = "{commit}"
split = "{split}"

[agent]
timeout_sec = 420.0
user = "agent"

[verifier]
timeout_sec = 60.0
user = "root"

[environment]
network_mode = "public"
build_timeout_sec = 900.0
cpus = 2
memory_mb = 4096
storage_mb = 10240
gpus = 0
workdir = "/app"
"""

STEP_BLOCK = """
[[steps]]
name = "{name}"

[steps.agent]
timeout_sec = 420.0

[steps.verifier]
timeout_sec = 60.0
"""


def _load_upstream_data() -> tuple[dict[str, list[str]], dict[str, dict]]:
    split_path = UPSTREAM_TELECOM / "split_tasks.json"
    tasks_path = UPSTREAM_TELECOM / "tasks.json"
    if not split_path.is_file() or not tasks_path.is_file():
        raise SystemExit(
            f"Missing tau2-bench telecom data under {UPSTREAM_TELECOM}. "
            "Run `./download.sh` or `alb prepare tau2-telecom` first."
        )
    split_tasks = json.loads(split_path.read_text(encoding="utf-8"))
    raw_tasks = json.loads(tasks_path.read_text(encoding="utf-8"))
    if isinstance(raw_tasks, dict) and "tasks" in raw_tasks:
        raw_tasks = raw_tasks["tasks"]
    tasks_by_id = {task["id"]: task for task in raw_tasks}
    return split_tasks, tasks_by_id


def _stage_environment_data(
    steps: list[StepSpec],
    tasks_by_id: dict[str, dict],
    split_name: str,
) -> None:
    if ENV_DATA.exists():
        shutil.rmtree(ENV_DATA)
    telecom_dest = ENV_DATA / "domains" / "telecom"
    user_sim_dest = ENV_DATA / "user_simulator"
    telecom_dest.mkdir(parents=True)
    user_sim_dest.mkdir(parents=True)

    for filename in REQUIRED_TELECOM_FILES:
        src = UPSTREAM_TELECOM / filename
        if src.is_file():
            shutil.copy2(src, telecom_dest / filename)

    for md_file in sorted(UPSTREAM_USER_SIM.glob("*.md")):
        shutil.copy2(md_file, user_sim_dest / md_file.name)

    selected_tasks = []
    for step in steps:
        if step.task_id not in tasks_by_id:
            raise SystemExit(f"Task ID missing from upstream tasks.json: {step.task_id}")
        selected_tasks.append(tasks_by_id[step.task_id])

    (telecom_dest / "tasks.json").write_text(
        json.dumps(selected_tasks, indent=2) + "\n", encoding="utf-8"
    )
    (telecom_dest / "split_tasks.json").write_text(
        json.dumps(
            {
                "base": [s.task_id for s in steps],
                split_name: [s.task_id for s in steps],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    license_src = DATA_REPO / "LICENSE"
    if license_src.is_file():
        shutil.copy2(license_src, ENV_DATA / "UPSTREAM_LICENSE")

    manifest = {
        "upstream_repo": "https://github.com/sierra-research/tau2-bench",
        "upstream_version": PINNED_TAU2_VERSION,
        "upstream_commit": PINNED_TAU2_COMMIT,
        "upstream_license": "MIT",
        "split": split_name,
        "held_out_pairs": {k: list(v) for k, v in HELD_OUT_PAIRS.items()}
        if split_name == "alb"
        else {},
        "steps": [s.to_dict() for s in steps],
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _write_steps(steps: list[StepSpec], split_name: str) -> None:
    if STEPS_DIR.exists():
        shutil.rmtree(STEPS_DIR)
    STEPS_DIR.mkdir(parents=True)

    for step in steps:
        step_dir = STEPS_DIR / step.step_name
        (step_dir / "workdir").mkdir(parents=True)
        (step_dir / "tests").mkdir()
        (step_dir / "solution").mkdir()
        (step_dir / "instruction.md").write_text(INSTRUCTION, encoding="utf-8")

        scripts = {
            step_dir / "workdir" / "setup.sh": SETUP_SH.format(step_index=step.step_index),
            step_dir / "tests" / "test.sh": TEST_SH.format(step_index=step.step_index),
            step_dir / "solution" / "solve.sh": SOLVE_SH.format(step_index=step.step_index),
        }
        for path, body in scripts.items():
            path.write_text(body, encoding="utf-8", newline="\n")
            path.chmod(0o755)

    toml_text = TASK_HEAD.format(
        version=PINNED_TAU2_VERSION,
        commit=PINNED_TAU2_COMMIT,
        split=split_name,
    ) + "".join(STEP_BLOCK.format(name=s.step_name) for s in steps)
    (ROOT / "task.toml").write_text(toml_text, encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split",
        default="alb",
        choices=("alb", "official-test", "official-train", "small", "base"),
        help="Task split to generate (default: alb)",
    )
    parser.add_argument(
        "--n",
        type=int,
        default=0,
        help="Generate only the first N calls (default: all)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate upstream data and split without writing files",
    )
    args = parser.parse_args()

    split_tasks, tasks_by_id = _load_upstream_data()
    steps = build_split(split_tasks, args.split)
    if args.n > 0:
        steps = steps[: args.n]

    if args.check:
        for step in steps:
            if step.task_id not in tasks_by_id:
                raise SystemExit(f"Missing task in tasks.json: {step.task_id}")
        print(f"ok: split={args.split} ({len(steps)} calls) verified against {PINNED_TAU2_VERSION}")
        return

    _stage_environment_data(steps, tasks_by_id, args.split)
    _write_steps(steps, args.split)
    print(f"Generated {len(steps)} steps (split={args.split}) -> {STEPS_DIR}")


if __name__ == "__main__":
    main()
