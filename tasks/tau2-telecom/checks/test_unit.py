"""Unit tests for tau2-telecom split invariants, leakage guards, and ALB CLI wiring."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from typer.testing import CliRunner

TASK_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TASK_DIR.parents[1]

sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(TASK_DIR / "environment"))

from alb.bench import task_names  # noqa: E402
from alb.cli import app  # noqa: E402
from tau2_adapter.split import (  # noqa: E402
    FAMILIES,
    HELD_OUT_PAIRS,
    build_alb_split,
    build_official_split,
    has_held_out_pair,
    parse_task_id,
    validate_alb_split,
)

SPLIT_TASKS_PATH = (
    TASK_DIR / "data" / "tau2-bench" / "data" / "tau2" / "domains" / "telecom" / "split_tasks.json"
)


def _load_split_tasks() -> dict[str, list[str]]:
    if not SPLIT_TASKS_PATH.is_file():
        raise FileNotFoundError(
            f"Run `./tasks/tau2-telecom/download.sh` first; missing {SPLIT_TASKS_PATH}"
        )
    return json.loads(SPLIT_TASKS_PATH.read_text(encoding="utf-8"))


def test_alb_split_invariants() -> None:
    split_tasks = _load_split_tasks()
    steps = build_alb_split(split_tasks)
    validate_alb_split(steps)

    assert len(steps) == 30
    assert [s.step_name for s in steps] == [f"call-{i:02d}" for i in range(1, 31)]

    # Verify zero overlap of persona-stripped fault sets between non-holdout and holdout.
    non_holdout = [s for s in steps if not s.holdout]
    holdout = [s for s in steps if s.holdout]
    assert len(non_holdout) == 21
    assert len(holdout) == 9

    non_holdout_cores = {(s.family, s.faults) for s in non_holdout}
    holdout_cores = {(s.family, s.faults) for s in holdout}
    assert non_holdout_cores.isdisjoint(holdout_cores)

    # Every held-out pair must appear ONLY in holdout, and every individual factor
    # of each pair must appear at least twice in Phases 1-3.
    for s in non_holdout:
        assert not has_held_out_pair(parse_task_id(s.task_id))
    for s in holdout:
        assert has_held_out_pair(parse_task_id(s.task_id))

    # Phase 4 is retention on mobile_data_issue after service_issue and mms_issue.
    assert all(s.family == "mobile_data_issue" for s in steps[18:21])
    assert all(s.phase == "mobile_data_retention" for s in steps[18:21])

    # Phase 5 interleaves all 3 families evenly (3 each).
    for idx in range(3):
        chunk = steps[21 + idx * 3 : 21 + (idx + 1) * 3]
        assert tuple(s.family for s in chunk) == FAMILIES


def test_official_splits() -> None:
    split_tasks = _load_split_tasks()
    test_steps = build_official_split(split_tasks, "official-test")
    train_steps = build_official_split(split_tasks, "official-train")
    small_steps = build_official_split(split_tasks, "small")
    base_steps = build_official_split(split_tasks, "base")

    assert len(test_steps) == 40
    assert len(train_steps) == 74
    assert len(small_steps) == 20
    assert len(base_steps) == 114
    assert all(s.holdout for s in test_steps)
    assert all(not s.holdout for s in train_steps)


def test_instruction_has_no_notes_or_leakage() -> None:
    text = (TASK_DIR / "instruction.md").read_text(encoding="utf-8").lower()
    for forbidden in ("notes.md", "sessions/", "persona:", "holdout", "mobile_data_issue"):
        assert forbidden not in text, f"Forbidden term {forbidden!r} in instruction.md"
    for pair in HELD_OUT_PAIRS.values():
        for factor in pair:
            assert factor not in text, f"Fault factor {factor!r} leaked into instruction.md"


def test_alb_cli_recognizes_tau2_telecom() -> None:
    assert "tau2-telecom" in task_names()
    runner = CliRunner()
    res = runner.invoke(app, ["smoke", "tau2-telecom", "--system", "baseline", "--dry-run"])
    assert res.exit_code == 0, res.stdout
    assert ".alb/smoke/tau2-telecom" in res.stdout


if __name__ == "__main__":
    test_alb_split_invariants()
    test_official_splits()
    test_instruction_has_no_notes_or_leakage()
    test_alb_cli_recognizes_tau2_telecom()
    print("ok")
