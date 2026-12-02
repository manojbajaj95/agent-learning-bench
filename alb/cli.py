"""Typer CLI for Agent Learning Bench.

After `uv sync` and with the venv active:

    alb run tally --system icl --model openrouter/openai/gpt-5.4-mini
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from alb.bench import (
    JOBS_DIR,
    ROOT,
    SYSTEMS_TOML,
    clean as clean_tasks,
    extra_args,
    job_summary,
    prepare_task,
    print_job_summary,
    print_systems,
    print_table,
    resolve_job_dir,
    run_task,
    task_names,
    task_status,
    upload_job,
)
from alb.report import render_markdown, write_report

app = typer.Typer(
    help="Prepare, run, inspect, clean, upload, and report Agent Learning Bench jobs.",
    no_args_is_help=True,
)

_EXTRA = {"allow_extra_args": True, "ignore_unknown_options": True}

TaskArg = Annotated[str, typer.Argument(help="Task directory name under tasks/")]
SystemOpt = Annotated[
    str, typer.Option("--system", "-s", help=f"Learning system from {SYSTEMS_TOML.name}")
]
ModelOpt = Annotated[
    Optional[str],
    typer.Option(
        "--model",
        "-m",
        help="Agent model, provider/model (e.g. openrouter/openai/gpt-5.4-mini). "
        "Also the judge and user-simulator model unless those are set.",
    ),
]
JudgeOpt = Annotated[
    Optional[str], typer.Option("--judge-model", help="LLM judge model (default: --model)")
]
UserOpt = Annotated[
    Optional[str],
    typer.Option("--user-model", help="User-simulator model for tau2 tasks (default: --model)"),
]
JobNameOpt = Annotated[
    Optional[str],
    typer.Option("--job-name", help="Default: <task>-<system>[-n<N>]-<timestamp>"),
]
JobsDirOpt = Annotated[Optional[Path], typer.Option("--jobs-dir")]
TimeoutOpt = Annotated[Optional[float], typer.Option("--agent-timeout-multiplier")]
ConcurrentOpt = Annotated[Optional[int], typer.Option("--n-concurrent")]
UploadOpt = Annotated[bool, typer.Option("--upload", help="Upload to Harbor Hub after the job")]
PublicOpt = Annotated[bool, typer.Option("--public", help="Make the Hub upload public")]
ResumeOpt = Annotated[
    bool, typer.Option("--resume", help="Continue an existing --job-name instead of refusing")
]
ReportOpt = Annotated[bool, typer.Option("--report", help="Write reports/<job>/ after the run")]
YesOpt = Annotated[
    bool, typer.Option("--yes", "-y", help="Pass --yes to Harbor (needed without a terminal)")
]
DryRunOpt = Annotated[bool, typer.Option("--dry-run", help="Print the harbor command only")]


@app.command()
def systems() -> None:
    """List systems, default models, and Harbor run recipes from systems.toml."""
    print_systems()


@app.command("tasks")
def list_tasks(
    names_only: Annotated[bool, typer.Option("--names", help="Print names only")] = False,
) -> None:
    """List tasks with step count and whether they are ready to run."""
    names = task_names()
    if names_only:
        for name in names:
            print(name)
        return
    print_table(
        [task_status(name) for name in names],
        ["task", "state", "steps", "download", "judge", "smoke"],
    )


@app.command()
def prepare(
    task: TaskArg,
    n: Annotated[Optional[int], typer.Option("--n", help="First N steps; default is all")] = None,
    force: Annotated[bool, typer.Option("--force", help="Download even if data/ exists")] = False,
    dry_run: DryRunOpt = False,
) -> None:
    """Download the dataset and generate Harbor steps."""
    prepare_task(task, n, force=force, dry_run=dry_run)


def _run(ctx: typer.Context, task: str, system: str, *, smoke: bool, **kwargs) -> None:
    summary = run_task(task, system, extra=extra_args(list(ctx.args)), smoke=smoke, **kwargs)
    if summary and summary["errors"]:
        raise typer.Exit(1)


@app.command(context_settings=_EXTRA)
def run(
    ctx: typer.Context,
    task: TaskArg,
    system: SystemOpt = "baseline",
    model: ModelOpt = None,
    judge_model: JudgeOpt = None,
    user_model: UserOpt = None,
    job_name: JobNameOpt = None,
    jobs_dir: JobsDirOpt = None,
    n: Annotated[Optional[int], typer.Option("--n", help="First N steps")] = None,
    agent_timeout_multiplier: TimeoutOpt = None,
    n_concurrent: ConcurrentOpt = None,
    upload: UploadOpt = False,
    public: PublicOpt = False,
    resume: ResumeOpt = False,
    report: ReportOpt = False,
    yes: YesOpt = False,
    dry_run: DryRunOpt = False,
) -> None:
    """Run a system on a task. Extra Harbor flags go after --."""
    _run(
        ctx, task, system, smoke=False, model=model, judge_model=judge_model,
        user_model=user_model, job_name=job_name, jobs_dir=jobs_dir, n=n,
        timeout=agent_timeout_multiplier, n_concurrent=n_concurrent, upload=upload,
        public=public, resume=resume, report=report, yes=yes, dry_run=dry_run,
    )


@app.command(context_settings=_EXTRA)
def smoke(
    ctx: typer.Context,
    task: TaskArg,
    system: SystemOpt = "baseline",
    model: ModelOpt = None,
    judge_model: JudgeOpt = None,
    user_model: UserOpt = None,
    job_name: JobNameOpt = None,
    jobs_dir: JobsDirOpt = None,
    n: Annotated[Optional[int], typer.Option("--n", help="First N steps (default 10)")] = None,
    agent_timeout_multiplier: TimeoutOpt = None,
    n_concurrent: ConcurrentOpt = None,
    upload: UploadOpt = False,
    public: PublicOpt = False,
    resume: ResumeOpt = False,
    report: ReportOpt = False,
    yes: YesOpt = False,
    dry_run: DryRunOpt = False,
) -> None:
    """Run the first 10 steps (or --n). Extra Harbor flags go after --."""
    _run(
        ctx, task, system, smoke=True, model=model, judge_model=judge_model,
        user_model=user_model, job_name=job_name, jobs_dir=jobs_dir, n=n,
        timeout=agent_timeout_multiplier, n_concurrent=n_concurrent, upload=upload,
        public=public, resume=resume, report=report, yes=yes, dry_run=dry_run,
    )


@app.command()
def show(
    run: Annotated[
        Optional[str], typer.Argument(help="Job name or directory; default is the latest job")
    ] = None,
    jobs_dir: JobsDirOpt = None,
) -> None:
    """Summarize one job: trials, errors with the failing log line, reward, cost."""
    job_dir = resolve_job_dir(jobs_dir or JOBS_DIR, run)
    print_job_summary(job_summary(job_dir))


@app.command()
def clean(
    tasks: Annotated[
        Optional[list[str]], typer.Argument(help="Tasks to clean; default is all")
    ] = None,
    data: Annotated[bool, typer.Option("--data", help="Also remove downloaded data")] = False,
    jobs: Annotated[bool, typer.Option("--jobs", help="Also remove jobs/<task>-*")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="List what would be removed")] = False,
) -> None:
    """Remove smoke slices and generated steps (gitignored files only)."""
    clean_tasks(tasks or task_names(), data=data, jobs=jobs, dry_run=dry_run)


@app.command()
def upload(
    run: Annotated[str, typer.Argument(help="Task run: job name or job directory")],
    jobs_dir: JobsDirOpt = None,
    public: Annotated[bool, typer.Option("--public")] = False,
    dry_run: DryRunOpt = False,
) -> None:
    """Upload one task run to Harbor Hub."""
    upload_job(run, jobs_dir=jobs_dir, public=public, dry_run=dry_run)


@app.command()
def report(
    run: Annotated[
        Optional[str], typer.Argument(help="Job name or directory; default is the latest job")
    ] = None,
    jobs_dir: JobsDirOpt = None,
    out_dir: Annotated[
        Optional[Path], typer.Option("--out-dir", help="Default: reports/<job>")
    ] = None,
) -> None:
    """Build the reward, cost, and token charts for one task run."""
    job_dir = resolve_job_dir(jobs_dir or JOBS_DIR, run)
    rows, written = write_report(job_dir, out_dir or ROOT / "reports" / job_dir.name)
    print(render_markdown(rows))
    for path in written.values():
        print(f"Wrote {path}")
