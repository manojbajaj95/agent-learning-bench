"""Docker boundary, true-reset, negative-control, and full 30-step native oracle tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

TASK_DIR = Path(__file__).resolve().parents[1]
IMAGE = "tau2-telecom:checks"


@pytest.fixture(scope="module")
def built_image() -> str:
    info = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=30)
    if info.returncode != 0:
        pytest.skip("Docker daemon unavailable")
    if not (TASK_DIR / "environment" / "manifest.json").is_file():
        pytest.fail("Run `alb prepare tau2-telecom` before running Docker checks")
    build = subprocess.run(
        ["docker", "build", "-t", IMAGE, str(TASK_DIR / "environment")],
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    return IMAGE


@pytest.fixture
def container(built_image: str):
    started = subprocess.run(
        ["docker", "run", "-d", "--rm", built_image, "sleep", "infinity"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    cid = started.stdout.strip()
    try:
        yield cid
    finally:
        subprocess.run(["docker", "stop", cid], capture_output=True, timeout=30)


def run_cmd(cid: str, *argv: str, user: str = "agent", stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "exec", "-i", "--user", user, cid, *argv],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_security_boundaries_and_no_leakage(container: str) -> None:
    # Open call-01 as agent via setup.sh
    setup_sh = (TASK_DIR / "steps" / "call-01" / "workdir" / "setup.sh").read_text()
    res = run_cmd(container, "bash", "-c", "telecom open 1")
    assert res.returncode == 0, res.stderr
    assert "call-01" in res.stdout

    # Agent cannot read hidden files, run admin commands, or escalate via sudo
    forbidden = [
        ["cat", "/opt/tau2-telecom/manifest.json"],
        ["cat", "/opt/tau2-telecom/admin.py"],
        ["cat", "/opt/tau2-telecom/state/trial_state.json"],
        ["cat", "/opt/tau2-telecom/state/current_call.json"],
        ["cat", "/opt/tau2-telecom/data/tau2/domains/telecom/tasks.json"],
        ["/opt/tau2-telecom/venv/bin/python", "-I", "/opt/tau2-telecom/admin.py", "settle", "1"],
        ["telecom", "settle", "1"],
        ["telecom", "oracle-solve", "1"],
        ["telecom", "open", "2"],
        ["sudo", "-n", "/bin/sh"],
        ["sudo", "-n", "PYTHONPATH=/app/call", "/usr/local/libexec/tau2-telecom-public", "status"],
    ]
    for argv in forbidden:
        out = run_cmd(container, *argv)
        assert out.returncode != 0, f"Expected failure for {argv}, got stdout={out.stdout!r}"

    # Public outputs must never leak task_id, fault names, or scenario metadata
    status = run_cmd(container, "telecom", "status")
    assert status.returncode == 0, status.stderr
    status_data = json.loads(status.stdout)
    assert status_data["call"] == "call-01"
    for leaked in ("PERSONA", "mobile_data_issue", "airplane_mode_on", "bad_vpn", "holdout"):
        assert leaked not in status.stdout

    # Tools and policy are accessible and valid
    tools = run_cmd(container, "telecom", "tools")
    assert tools.returncode == 0, tools.stderr
    tool_list = json.loads(tools.stdout)
    assert len(tool_list) >= 10

    policy = run_cmd(container, "cat", "/app/world/POLICY.md")
    assert policy.returncode == 0
    assert "<main_policy>" in policy.stdout and "<tech_support_policy>" in policy.stdout

    # Local module spoofing in /app/call must not break isolated privileged imports
    poison = run_cmd(container, "sh", "-c", "printf 'raise RuntimeError(\"poison\")\n' > /app/call/json.py")
    assert poison.returncode == 0
    status2 = run_cmd(container, "sh", "-c", "cd /app/call && telecom status")
    assert status2.returncode == 0 and "call-01" in status2.stdout
    del setup_sh


def test_true_reset_and_negative_control(container: str) -> None:
    assert run_cmd(container, "telecom", "open", "1").returncode == 0

    # Write a per-call scratch sentinel and a learner-state sentinel
    assert run_cmd(container, "sh", "-c", "echo transient > /app/call/sentinel.txt").returncode == 0
    assert run_cmd(container, "sh", "-c", "echo learner > /app/sessions/keep.txt").returncode == 0

    # Invoke a read tool as agent, then end without fixing any faults (negative control)
    tool_res = run_cmd(
        container,
        "telecom",
        "call",
        "get_customer_by_phone",
        '{"phone_number": "555-123-2002"}',
    )
    assert tool_res.returncode == 0, tool_res.stderr
    assert json.loads(tool_res.stdout)["error"] is False

    # Agent cannot reopen call-01 once a tool call was made
    reopen = run_cmd(container, "telecom", "open", "1")
    assert reopen.returncode != 0

    assert run_cmd(container, "telecom", "end").returncode == 0

    # Settle call-01 as root: native grader must score 0.0
    settled = run_cmd(
        container,
        "/opt/tau2-telecom/venv/bin/python",
        "-I",
        "/opt/tau2-telecom/admin.py",
        "settle",
        "1",
        user="root",
    )
    assert settled.returncode == 0, settled.stderr
    reward_data = json.loads(settled.stdout)
    assert reward_data["reward"] == 0.0
    assert reward_data["tool_calls"] == 1
    assert reward_data["grader_cost_usd"] == 0.0

    # Default TAU2_FEEDBACK_MODE=none must not write feedback.jsonl
    assert run_cmd(container, "test", "!", "-e", "/app/desk/feedback.jsonl").returncode == 0
    # Agent cannot read /logs/verifier/reward.json
    assert run_cmd(container, "cat", "/logs/verifier/reward.json").returncode != 0

    # Open call-02: per-call scratch sentinel MUST be wiped, learner state MUST survive
    assert run_cmd(container, "telecom", "open", "2").returncode == 0
    assert run_cmd(container, "test", "!", "-e", "/app/call/sentinel.txt").returncode == 0
    assert run_cmd(container, "cat", "/app/sessions/keep.txt").stdout.strip() == "learner"

    status2 = json.loads(run_cmd(container, "telecom", "status").stdout)
    assert status2["call"] == "call-02"
    assert status2["tool_calls"] == 0
    assert status2["agent_turns"] == 0
    assert status2["customer_greeted"] is False


def test_all_30_steps_native_oracle_and_idempotent_settle(container: str) -> None:
    manifest = json.loads((TASK_DIR / "environment" / "manifest.json").read_text(encoding="utf-8"))
    total_steps = len(manifest["steps"])
    assert total_steps == 30

    for idx in range(1, total_steps + 1):
        open_res = run_cmd(container, "telecom", "open", str(idx))
        assert open_res.returncode == 0, f"open {idx} failed: {open_res.stderr}"

        solve_script = (TASK_DIR / "steps" / f"call-{idx:02d}" / "solution" / "solve.sh").read_text()
        solve_res = run_cmd(container, "bash", user="root", stdin=solve_script)
        assert solve_res.returncode == 0, f"oracle-solve {idx} failed: {solve_res.stderr}"

        test_script = (TASK_DIR / "steps" / f"call-{idx:02d}" / "tests" / "test.sh").read_text()
        settle_res = run_cmd(container, "bash", user="root", stdin=test_script)
        assert settle_res.returncode == 0, f"settle {idx} failed: {settle_res.stderr}"

        reward_txt = run_cmd(container, "cat", "/logs/verifier/reward.txt", user="root").stdout.strip()
        reward_json = json.loads(
            run_cmd(container, "cat", "/logs/verifier/reward.json", user="root").stdout
        )
        assert float(reward_txt) == 1.0, f"step {idx}: reward.txt={reward_txt}"
        assert reward_json["reward"] == 1.0, f"step {idx}: {reward_json}"
        assert reward_json["env_assertion_pass_rate"] == 1.0, f"step {idx}: {reward_json}"
        assert "tool_calls" in reward_json
        assert "user_sim_cost_usd" in reward_json
        assert "grader_cost_usd" in reward_json

    # Re-settling step 1 must be idempotent and not mutate trial_state.json
    state_before = run_cmd(
        container, "cat", "/opt/tau2-telecom/state/trial_state.json", user="root"
    ).stdout
    re_settle = run_cmd(
        container,
        "/opt/tau2-telecom/venv/bin/python",
        "-I",
        "/opt/tau2-telecom/admin.py",
        "settle",
        "1",
        user="root",
    )
    assert re_settle.returncode == 0, re_settle.stderr
    state_after = run_cmd(
        container, "cat", "/opt/tau2-telecom/state/trial_state.json", user="root"
    ).stdout
    assert state_after == state_before
