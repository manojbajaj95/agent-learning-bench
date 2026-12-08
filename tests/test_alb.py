#!/usr/bin/env python3
"""Checks for the alb CLI: Harbor argv, smoke slicing, Typer extra args."""

from __future__ import annotations

import os
from pathlib import Path

from typer.testing import CliRunner

from alb.bench import (
    ROOT,
    default_job_name,
    harbor_example,
    harbor_run_cmd,
    needs_slice,
    provider_key,
    script_has_flag,
    slice_task,
    system_names,
    system_spec,
    task_is_ready,
)
from alb.cli import app
from alb.report import collect_run, svg_lines, summarize_trial

runner = CliRunner()


def test_icl_cmd_resumes() -> None:
    cmd, _env = harbor_run_cmd(
        ROOT / "tasks" / "tally",
        "icl",
        model="openai/gpt-5.6-luna",
        job_name="tally-icl",
        jobs_dir=ROOT / "jobs",
        timeout=5.0,
        n_concurrent=1,
        upload=False,
        public=False,
        extra=[],
    )
    assert cmd[:6] == [
        "harbor",
        "run",
        "-p",
        str(ROOT / "tasks" / "tally"),
        "-a",
        "agents.pi_fresh:PiFreshAgent",
    ]
    assert "--resume-trajectory" in cmd
    assert "--yes" not in cmd
    assert "-m" in cmd
    assert "agents.pi_sessions:PiSessionsAgent" not in cmd


def test_sessions_cmd_sets_pythonpath() -> None:
    cmd, env = harbor_run_cmd(
        ROOT / "tasks" / "tally",
        "sessions",
        model="openai/gpt-5.6-luna",
        job_name="tally-sessions",
        jobs_dir=ROOT / "jobs",
        timeout=5.0,
        n_concurrent=1,
        upload=True,
        public=True,
        extra=["--force-build"],
    )
    assert "agents.pi_sessions:PiSessionsAgent" in cmd
    assert "--resume-trajectory" not in cmd
    assert "--upload" in cmd and "--public" in cmd
    assert "--force-build" in cmd
    assert env["PYTHONPATH"].split(os.pathsep)[0] == str(ROOT)


def test_oracle_skips_model() -> None:
    cmd, _env = harbor_run_cmd(
        ROOT / "tasks" / "tally",
        "oracle",
        model="openai/gpt-5.6-luna",
        job_name="tally-oracle",
        jobs_dir=ROOT / "jobs",
        timeout=5.0,
        n_concurrent=1,
        upload=False,
        public=False,
        extra=[],
    )
    assert "-m" not in cmd
    assert "oracle" in cmd


def test_slice_keeps_first_n(tmp_path: Path) -> None:
    src = tmp_path / "src"
    steps = src / "steps"
    steps.mkdir(parents=True)
    names = [f"turn-{i:02d}" for i in range(1, 13)]
    toml = 'schema_version = "1.4"\n\n'
    for name in names:
        toml += f'[[steps]]\nname = "{name}"\n\n'
        (steps / name).mkdir()
        (steps / name / "instruction.md").write_text(name)
    (src / "task.toml").write_text(toml)
    dest = tmp_path / "smoke"
    slice_task(src, dest, 10)
    kept = [p.name for p in sorted((dest / "steps").iterdir())]
    assert kept == names[:10]
    text = (dest / "task.toml").read_text()
    assert text.count("[[steps]]") == 10
    assert "turn-11" not in text


def test_prepare_regenerates_all_steps() -> None:
    # a partial `generate_steps.py --n 10` must not become the full run
    result = runner.invoke(app, ["prepare", "corpus", "--dry-run"])
    assert result.exit_code == 0
    assert "generate_steps.py --all" in result.stdout


def test_smoke_slices_without_rewriting() -> None:
    result = runner.invoke(app, ["smoke", "report-check", "--system", "baseline", "--dry-run"])
    assert result.exit_code == 0
    assert ".alb/smoke/report-check" in result.stdout
    assert "generate_steps.py --n" not in result.stdout


def test_report_reads_one_run(tmp_path: Path) -> None:
    job = tmp_path / "tally-baseline"
    trial = job / "tally__abc"
    trial.mkdir(parents=True)
    (trial / "result.json").write_text(
        '{"trial_name":"t","task_name":"tally","step_results":[]}'
    )
    other = tmp_path / "tally-icl" / "tally__def"
    other.mkdir(parents=True)
    (other / "result.json").write_text('{"trial_name":"other","step_results":[]}')
    rows = collect_run(job)
    assert len(rows) == 1
    assert rows[0]["job"] == "tally-baseline"


def test_generate_n_flag() -> None:
    poker = ROOT / "tasks" / "poker" / "generate_steps.py"
    assert not script_has_flag(poker, "--n")
    assert needs_slice(ROOT / "tasks" / "poker", 10)
    assert needs_slice(ROOT / "tasks" / "database-analytics", 10)
    assert needs_slice(ROOT / "tasks" / "codebase-qa", 10)


def test_systems_toml_is_source() -> None:
    names = system_names()
    assert names == ["baseline", "icl", "sessions", "oracle", "probe"]
    icl = system_spec("icl")
    assert icl["agent"] == "agents.pi_fresh:PiFreshAgent"
    assert "--resume-trajectory" in icl["flags"]
    sessions = system_spec("sessions")
    assert sessions["pythonpath"] == str(ROOT)
    assert "harbor run" in harbor_example("icl")
    assert "--resume-trajectory" in harbor_example("icl")
    assert "PYTHONPATH=." in harbor_example("sessions")
    assert default_job_name("tally", "icl", None) == "tally-icl"
    assert default_job_name("tally", "icl", 10) == "tally-icl-n10"


def test_svg_and_extras() -> None:
    svg = svg_lines([("baseline", [0.0, 1.0, 0.5])], "Reward vs step")
    assert "<svg" in svg and "baseline" in svg
    summary = summarize_trial(
        {
            "trial_name": "t",
            "task_name": "database-analytics",
            "step_results": [
                {
                    "name": "q-1",
                    "verifier_result": {"rewards": {"reward": 1.0, "db_queries": 4}},
                    "agent_result": {"cost_usd": 0.1, "n_input_tokens": 10},
                }
            ],
        }
    )
    assert summary["steps"][0]["extras"]["db_queries"] == 4.0
    assert summary["extras"]["db_queries"] == 4.0


def test_final_reward_task_uses_trial_reward() -> None:
    # poker scores the final hand; the trial reward is not the step mean
    step = lambda r: {"name": "h", "verifier_result": {"rewards": {"reward": r}}}
    row = summarize_trial(
        {"step_results": [step(1), step(5)], "verifier_result": {"rewards": {"reward": 5}}}
    )
    assert row["mean_reward"] == 3
    assert row["trial_reward"] == 5


def test_dry_run_smoke_icl() -> None:
    result = runner.invoke(app, ["smoke", "tally", "--system", "icl", "--dry-run"])
    assert result.exit_code == 0
    assert "--resume-trajectory" in result.stdout


def test_extra_harbor_flags_after_dash() -> None:
    result = runner.invoke(
        app,
        ["run", "tally", "--system", "icl", "--dry-run", "--", "--force-build"],
    )
    assert result.exit_code == 0
    assert "--force-build" in result.stdout


def _cmd(task: str, system: str = "baseline", **kw) -> list[str]:
    cmd, _env = harbor_run_cmd(
        ROOT / "tasks" / task,
        system,
        model=kw.pop("model", "openrouter/openai/gpt-5.4-mini"),
        job_name="j",
        jobs_dir=ROOT / "jobs",
        timeout=5.0,
        n_concurrent=1,
        upload=False,
        public=False,
        extra=[],
        **kw,
    )
    return cmd


def test_provider_key() -> None:
    assert provider_key("openrouter/openai/gpt-5.4-mini") == "OPENROUTER_API_KEY"
    assert provider_key("openai/gpt-5.6-luna") == "OPENAI_API_KEY"
    assert provider_key("gpt-4.1") == "OPENAI_API_KEY"
    assert provider_key(None) is None


def test_judge_model_reaches_verifier() -> None:
    os.environ["OPENROUTER_API_KEY"] = os.environ.get("OPENROUTER_API_KEY", "test-key")
    cmd = _cmd("codebase-qa", judge_model="openrouter/openai/gpt-5.4-mini")
    assert "REWARDKIT_JUDGE=openrouter/openai/gpt-5.4-mini" in cmd
    assert "OPENROUTER_API_KEY=${OPENROUTER_API_KEY}" in cmd
    assert os.environ["OPENROUTER_API_KEY"] not in " ".join(cmd)
    assert not any(a.startswith("TAU2_USER_LLM") for a in cmd)


def test_user_model_reaches_tau2() -> None:
    cmd = _cmd("tau2-telecom", user_model="openrouter/openai/gpt-5.4-mini")
    i = cmd.index("TAU2_USER_LLM=openrouter/openai/gpt-5.4-mini")
    assert cmd[i - 1] == "--ae"
    assert not any(a.startswith("REWARDKIT_JUDGE") for a in cmd)


def test_tally_gets_no_model_env() -> None:
    cmd = _cmd("tally", judge_model="x/y", user_model="x/y")
    assert "--ve" not in cmd and "--ae" not in cmd


def test_cli_model_flag_switches_all_models() -> None:
    result = runner.invoke(
        app,
        ["run", "codebase-qa", "-m", "openrouter/openai/gpt-5.4-mini", "--dry-run"],
    )
    assert result.exit_code == 0, result.stdout
    assert "-m openrouter/openai/gpt-5.4-mini" in result.stdout
    assert "REWARDKIT_JUDGE=openrouter/openai/gpt-5.4-mini" in result.stdout


def test_default_job_name_is_unique() -> None:
    assert default_job_name("tally", "icl", 2) == "tally-icl-n2"
    assert default_job_name("tally", "icl", None, stamp="20261202-1") == "tally-icl-20261202-1"


def test_tasks_table() -> None:
    result = runner.invoke(app, ["tasks"])
    assert result.exit_code == 0
    assert result.stdout.splitlines()[0].split()[:3] == ["task", "state", "steps"]
    assert "tally" in result.stdout


def _tmp() -> Path:
    import tempfile

    return Path(tempfile.mkdtemp())


def test_baseline_resets_agent_files() -> None:
    for system in ("baseline", "icl"):
        assert system_spec(system)["agent"] == "agents.pi_fresh:PiFreshAgent"
        assert system_spec(system)["pythonpath"] == str(ROOT)
    probe = system_spec("probe")
    assert probe["agent"] == "agents.pi_fresh:MemoryProbeAgent"
    assert probe["needs_model"] is False
    agent = (ROOT / "agents" / "pi_fresh" / "agent.py").read_text()
    assert "-cnewer {START} ! -cnewer {MARKER}" in agent
    # a resumed (icl) step must get the logs dir back from the host user
    assert "await self._own_logs(environment)" in agent
    # image files under /app (e.g. a root-dir output slot) come back after the wipe
    assert "cp -an {IMAGE_COPY}{RESTORE_ROOT}/. {RESTORE_ROOT}/" in agent


if __name__ == "__main__":
    test_icl_cmd_resumes()
    test_sessions_cmd_sets_pythonpath()
    test_oracle_skips_model()
    test_slice_keeps_first_n(_tmp())
    test_generate_n_flag()
    test_systems_toml_is_source()
    test_svg_and_extras()
    test_dry_run_smoke_icl()
    test_extra_harbor_flags_after_dash()
    test_provider_key()
    test_judge_model_reaches_verifier()
    test_user_model_reaches_tau2()
    test_tally_gets_no_model_env()
    test_cli_model_flag_switches_all_models()
    test_default_job_name_is_unique()
    test_tasks_table()
    test_baseline_resets_agent_files()
    print("ok")
