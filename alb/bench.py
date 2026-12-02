"""Prepare Harbor tasks, build system run commands, and slice smoke steps."""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

SMOKE_N = 10


def find_root() -> Path:
    start = Path(__file__).resolve().parent
    for path in [start, *start.parents]:
        if (path / "systems.toml").is_file() and (path / "tasks").is_dir():
            return path
    raise SystemExit("cannot find repo root (need systems.toml and tasks/)")


ROOT = find_root()
SYSTEMS_TOML = ROOT / "systems.toml"
JOBS_DIR = ROOT / "jobs"
SMOKE_DIR = ROOT / ".alb" / "smoke"
GENERATED = ("task.toml", "steps", "environment/manifest.json")

PROVIDER_KEYS = {
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "google": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "groq": "GROQ_API_KEY",
}


@functools.cache
def load_config() -> dict[str, Any]:
    if not SYSTEMS_TOML.is_file():
        raise SystemExit(f"missing {SYSTEMS_TOML}")
    with SYSTEMS_TOML.open("rb") as fh:
        return tomllib.load(fh)


def system_names() -> list[str]:
    return list(load_config()["systems"])


def system_spec(system: str) -> dict[str, Any]:
    systems = load_config()["systems"]
    if system not in systems:
        raise SystemExit(f"unknown system: {system}. See {SYSTEMS_TOML}")
    spec = dict(systems[system])
    spec.setdefault("flags", [])
    spec.setdefault("needs_model", True)
    spec.setdefault("summary", "")
    pythonpath = spec.get("pythonpath")
    if pythonpath == ".":
        spec["pythonpath"] = str(ROOT)
    elif pythonpath:
        spec["pythonpath"] = str((ROOT / pythonpath).resolve())
    return spec


def harbor_example(system: str, task: str = "tally") -> str:
    spec = system_spec(system)
    cfg = load_config()
    parts = ["harbor", "run", "-p", f"tasks/{task}", "-a", spec["agent"]]
    pythonpath = spec.get("pythonpath")
    if pythonpath:
        shown = "." if pythonpath == str(ROOT) else pythonpath
        parts = [f"PYTHONPATH={shown}"] + parts
    if spec["needs_model"]:
        parts += ["-m", str(cfg["model"])]
    parts += list(spec["flags"])
    parts += ["--agent-timeout-multiplier", str(cfg["agent_timeout_multiplier"])]
    return " ".join(str(p) for p in parts)


def task_dir(name: str) -> Path:
    path = ROOT / "tasks" / name
    if not path.is_dir():
        raise SystemExit(f"unknown task: {name}")
    if not (path / "task.toml").exists() and not (path / "generate_steps.py").exists():
        raise SystemExit(f"{name} is not a runnable Harbor task")
    return path


def task_names() -> list[str]:
    names: list[str] = []
    for path in sorted((ROOT / "tasks").iterdir()):
        if not path.is_dir():
            continue
        if (path / "task.toml").exists() or (path / "generate_steps.py").exists():
            names.append(path.name)
    return names


def script_has_flag(script: Path, flag: str) -> bool:
    text = script.read_text()
    return f'"{flag}"' in text or f"'{flag}'" in text


class CommandFailed(SystemExit):
    def __init__(self, argv: list[str], code: int) -> None:
        super().__init__(code or 1)
        self.argv = argv
        self.returncode = code


def run_command(argv: list[str], *, env: dict[str, str] | None = None, dry_run: bool = False) -> None:
    print("+", " ".join(argv), flush=True)
    if dry_run:
        return
    result = subprocess.run(argv, env=env, cwd=ROOT)
    if result.returncode != 0:
        print(f"error: {argv[0]} exited with code {result.returncode}", file=sys.stderr)
        raise CommandFailed(argv, result.returncode)


def maybe_download(path: Path, *, force: bool = False, dry_run: bool = False) -> None:
    script = path / "download.sh"
    if not script.exists():
        return
    data = path / "data"
    if not force and data.exists() and any(data.iterdir()):
        print(f"skip download; {data} already has files")
        return
    run_command(["bash", str(script)], dry_run=dry_run)


def generate_steps(path: Path, n: int | None, *, dry_run: bool = False) -> None:
    script = path / "generate_steps.py"
    if not script.exists():
        return
    cmd = [sys.executable, str(script)]
    if n is not None:
        if not script_has_flag(script, "--n"):
            return
        cmd += ["--n", str(n)]
    elif script_has_flag(script, "--all"):
        cmd.append("--all")
    run_command(cmd, dry_run=dry_run)


def _step_blocks(task_toml: str) -> tuple[str, list[str]]:
    parts = re.split(r"(?=^\[\[steps\]\])", task_toml, flags=re.M)
    return parts[0], parts[1:]


def step_names(block: str) -> str | None:
    match = re.search(r'^name\s*=\s*"([^"]+)"', block, re.M)
    return match.group(1) if match else None


def slice_task(src: Path, dest: Path, n: int) -> Path:
    """Copy a committed-step task and keep the first n Harbor steps."""
    toml_src = src / "task.toml"
    if not toml_src.exists():
        raise SystemExit(f"{src.name} has no task.toml; run prepare first")
    head, blocks = _step_blocks(toml_src.read_text())
    if not blocks:
        raise SystemExit(f"{src.name} has no [[steps]] in task.toml")
    keep = blocks[:n]
    names = [name for name in (step_names(b) for b in keep) if name]
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", ".venv", "*.pyc", ".alb"),
    )
    (dest / "task.toml").write_text(head + "".join(keep))
    steps_dir = dest / "steps"
    if steps_dir.is_dir():
        for child in steps_dir.iterdir():
            if child.name not in names:
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
    print(f"smoke slice: {len(keep)} steps -> {dest}")
    return dest


def task_is_ready(path: Path) -> bool:
    steps = path / "steps"
    return (path / "task.toml").is_file() and steps.is_dir() and any(steps.iterdir())


def needs_slice(path: Path, n: int | None) -> bool:
    del path
    return n is not None


def resolve_task_path(path: Path, n: int | None, *, dry_run: bool = False) -> Path:
    if not needs_slice(path, n):
        return path
    assert n is not None
    dest = SMOKE_DIR / path.name
    if dry_run:
        print(f"smoke slice: {n} steps -> {dest}")
        return dest
    return slice_task(path, dest, n)


def model_provider(model: str | None) -> str | None:
    if not model or "/" not in model:
        return None
    return model.split("/", 1)[0]


def provider_key(model: str | None) -> str | None:
    """Host env var holding the API key for a `provider/model` id, if known."""
    provider = model_provider(model)
    if provider is None:
        return "OPENAI_API_KEY" if model else None
    return PROVIDER_KEYS.get(provider)


def task_uses_judge(path: Path) -> bool:
    return any(path.glob("tests/**/judge.toml")) or any(path.glob("steps/*/tests/**/judge.toml"))


def task_uses_user_sim(path: Path) -> bool:
    dockerfile = path / "environment" / "Dockerfile"
    return dockerfile.is_file() and "TAU2_USER_LLM" in dockerfile.read_text()


def model_env_flags(
    path: Path,
    *,
    judge_model: str | None,
    user_model: str | None,
) -> list[str]:
    """Harbor --ve/--ae flags that point a task's judge and user simulator at a model.

    Keys are passed as `${VAR}` templates so Harbor reads them from the host
    and the printed command never holds a secret.
    """
    flags: list[str] = []
    if judge_model and task_uses_judge(path):
        flags += ["--ve", f"REWARDKIT_JUDGE={judge_model}"]
        key = provider_key(judge_model)
        if key and key in os.environ:
            flags += ["--ve", f"{key}=${{{key}}}"]
    if user_model and task_uses_user_sim(path):
        flags += ["--ae", f"TAU2_USER_LLM={user_model}"]
        key = provider_key(user_model)
        if key and key in os.environ:
            flags += ["--ae", f"{key}=${{{key}}}"]
    return flags


def harbor_run_cmd(
    path: Path,
    system: str,
    *,
    model: str,
    job_name: str,
    jobs_dir: Path,
    timeout: float,
    n_concurrent: int,
    upload: bool,
    public: bool,
    extra: list[str],
    judge_model: str | None = None,
    user_model: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    spec = system_spec(system)
    cmd = [
        "harbor",
        "run",
        "-p",
        str(path),
        "-a",
        str(spec["agent"]),
        "--jobs-dir",
        str(jobs_dir),
        "--job-name",
        job_name,
        "--agent-timeout-multiplier",
        str(timeout),
        "--n-concurrent",
        str(n_concurrent),
    ]
    if spec["needs_model"]:
        cmd += ["-m", model]
    cmd.extend(spec["flags"])
    cmd.extend(model_env_flags(path, judge_model=judge_model, user_model=user_model))
    if upload:
        cmd.append("--upload")
        if public:
            cmd.append("--public")
    cmd.extend(extra)
    env = os.environ.copy()
    pythonpath = spec.get("pythonpath")
    if pythonpath:
        old = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(pythonpath) if not old else f"{pythonpath}{os.pathsep}{old}"
    return cmd, env


def default_job_name(task: str, system: str, n: int | None, *, stamp: str | None = None) -> str:
    name = f"{task}-{system}"
    if n is not None:
        name += f"-n{n}"
    if stamp:
        name += f"-{stamp}"
    return name


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def extra_args(raw: list[str] | None) -> list[str]:
    args = list(raw or [])
    if args[:1] == ["--"]:
        return args[1:]
    return args


def job_dirs(jobs_dir: Path) -> list[Path]:
    if not jobs_dir.is_dir():
        return []
    dirs = [p for p in jobs_dir.iterdir() if p.is_dir() and (p / "config.json").exists()]
    return sorted(dirs, key=lambda p: p.stat().st_mtime)


def resolve_job_dir(jobs_dir: Path, name: str | None) -> Path:
    if name:
        given = Path(name)
        if given.is_dir():
            return given
        path = jobs_dir / name
        if not path.is_dir():
            raise SystemExit(f"no job directory {path}")
        return path
    if not jobs_dir.is_dir():
        raise SystemExit(f"no jobs directory {jobs_dir}")
    dirs = job_dirs(jobs_dir) or [p for p in jobs_dir.iterdir() if p.is_dir()]
    if not dirs:
        raise SystemExit(f"no jobs in {jobs_dir}")
    return max(dirs, key=lambda p: p.stat().st_mtime)


def prepare_task(task: str, n: int | None = None, *, force: bool = False, dry_run: bool = False) -> None:
    path = task_dir(task)
    maybe_download(path, force=force, dry_run=dry_run)
    if force or not task_is_ready(path):
        generate_steps(path, None, dry_run=dry_run)
    else:
        print(f"skip generate; {path.name} already has steps")
    if needs_slice(path, n):
        resolve_task_path(path, n, dry_run=dry_run)


def preflight(path: Path, system: str, *, model: str, judge_model: str | None, user_model: str | None) -> None:
    """Fail before slicing or building when the run cannot start."""
    problems: list[str] = []
    if shutil.which("harbor") is None:
        problems.append("harbor is not on PATH (uv tool install harbor)")
    if shutil.which("docker") is None:
        problems.append("docker is not on PATH")
    elif subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        problems.append("docker daemon is not reachable (docker info failed)")
    needed: list[tuple[str, str | None]] = []
    if system_spec(system)["needs_model"]:
        needed.append(("agent model", model))
    if task_uses_judge(path):
        needed.append(("judge model", judge_model))
    if task_uses_user_sim(path):
        needed.append(("user simulator model", user_model))
    for role, name in needed:
        key = provider_key(name)
        if key and key not in os.environ:
            problems.append(f"{role} {name} needs {key} in the environment")
    if problems:
        raise SystemExit("cannot run:\n  " + "\n  ".join(problems))


_VERIFIER_ERR = re.compile(r"\b(\w+(?:Error|Exception)\b[:\s].{0,220})")
_AGENT_ERR = re.compile(r'"errorMessage"\s*:\s*"((?:[^"\\]|\\.){0,220})')


def error_detail(trial_dir: Path) -> str | None:
    """Most useful failure line: the agent's model error, else the verifier's last error."""
    for pattern, glob in ((_AGENT_ERR, "steps/*/agent/*.txt"), (_VERIFIER_ERR, "steps/*/verifier/test-stdout.txt")):
        for path in sorted(trial_dir.glob(glob)):
            hits = pattern.findall(path.read_text(errors="replace"))
            if hits:
                return f"{path.relative_to(trial_dir)}: {hits[-1].strip()}"
    return None


def job_summary(job_dir: Path) -> dict[str, Any]:
    """Trials, errors, reward and cost for one Harbor job directory."""
    from alb.report import collect_run

    result_path = job_dir / "result.json"
    stats = {}
    if result_path.is_file():
        stats = json.loads(result_path.read_text()).get("stats") or {}
    rows = collect_run(job_dir) if job_dir.is_dir() else []
    errors = []
    for row in rows:
        if row.get("exception"):
            trial_dir = job_dir / str(row.get("trial_name"))
            errors.append(
                {
                    "trial": row.get("trial_name"),
                    "exception": row.get("exception"),
                    "detail": error_detail(trial_dir),
                    "log": str(trial_dir / "trial.log"),
                }
            )
    rewards = [row["mean_reward"] for row in rows if row.get("mean_reward") is not None]
    costs = [row["cost_usd"] for row in rows if row.get("cost_usd") is not None]
    steps_done = sum(
        1 for row in rows for step in row.get("steps") or [] if step.get("points") is not None
    )
    return {
        "job": job_dir.name,
        "path": str(job_dir),
        "finished": bool((stats or {}).get("n_running_trials", 1) == 0 and stats.get("n_pending_trials", 1) == 0),
        "trials": len(rows),
        "errors": errors,
        "steps_scored": steps_done,
        "steps_total": sum(row.get("n_steps") or 0 for row in rows),
        "mean_reward": sum(rewards) / len(rewards) if rewards else None,
        "cost_usd": sum(costs) if costs else None,
    }


def print_job_summary(summary: dict[str, Any]) -> None:
    reward = summary["mean_reward"]
    cost = summary["cost_usd"]
    print(
        f"job {summary['job']}: trials={summary['trials']} errors={len(summary['errors'])} "
        f"steps={summary['steps_scored']}/{summary['steps_total']} "
        f"reward={'-' if reward is None else f'{reward:.3f}'} "
        f"cost={'-' if cost is None else f'${cost:.4f}'}"
    )
    for err in summary["errors"]:
        print(f"  {err['trial']}: {err['exception']}")
        if err["detail"]:
            print(f"    {err['detail']}")
        print(f"    log: {err['log']}")


def run_task(
    task: str,
    system: str,
    *,
    model: str | None = None,
    judge_model: str | None = None,
    user_model: str | None = None,
    job_name: str | None = None,
    jobs_dir: Path | None = None,
    n: int | None = None,
    timeout: float | None = None,
    n_concurrent: int | None = None,
    upload: bool = False,
    public: bool = False,
    resume: bool = False,
    yes: bool = False,
    dry_run: bool = False,
    extra: list[str] | None = None,
    smoke: bool = False,
    report: bool = False,
) -> dict[str, Any] | None:
    """Run one system on one task. Returns the job summary (None on --dry-run)."""
    cfg = load_config()
    path = task_dir(task)
    if smoke and n is None:
        n = SMOKE_N
    agent_model = model or str(cfg["model"])
    judge = judge_model or cfg.get("judge_model") or agent_model
    user = user_model or cfg.get("user_model") or agent_model
    if not dry_run:
        preflight(path, system, model=agent_model, judge_model=judge, user_model=user)
    jobs = jobs_dir or JOBS_DIR
    name = job_name or default_job_name(task, system, n, stamp=None if resume else now_stamp())
    if (jobs / name).exists() and not resume:
        raise SystemExit(
            f"job {jobs / name} exists; pass --resume to continue it, or pick another --job-name"
        )
    if resume and not (jobs / name).exists() and not dry_run:
        raise SystemExit(f"--resume: no job {jobs / name}")
    if not task_is_ready(path):
        maybe_download(path, dry_run=dry_run)
        generate_steps(path, None, dry_run=dry_run)
    run_path = resolve_task_path(path, n, dry_run=dry_run)
    if not dry_run and not (run_path / "task.toml").exists():
        raise SystemExit(f"no task.toml at {run_path}; run prepare first")
    cmd, env = harbor_run_cmd(
        run_path,
        system,
        model=agent_model,
        judge_model=judge,
        user_model=user,
        job_name=name,
        jobs_dir=jobs,
        timeout=float(cfg["agent_timeout_multiplier"] if timeout is None else timeout),
        n_concurrent=int(cfg["n_concurrent"] if n_concurrent is None else n_concurrent),
        upload=upload,
        public=public,
        extra=(["--yes"] if yes else []) + extra_args(extra),
    )
    run_command(cmd, env=env, dry_run=dry_run)
    if dry_run:
        return None
    summary = job_summary(jobs / name)
    print_job_summary(summary)
    if report:
        from alb.report import write_report

        _rows, written = write_report(jobs / name, ROOT / "reports" / name)
        print(f"report: {written.get('md', ROOT / 'reports' / name)}")
    return summary


def upload_job(
    run: str,
    *,
    jobs_dir: Path | None = None,
    public: bool = False,
    dry_run: bool = False,
) -> None:
    """Upload one task run. `run` is a job name or a job directory."""
    jobs = jobs_dir or JOBS_DIR
    given = Path(run)
    if given.is_dir():
        job_dir = given
    elif dry_run:
        job_dir = jobs / run
    else:
        job_dir = resolve_job_dir(jobs, run)
    cmd = ["harbor", "upload", str(job_dir)]
    if public:
        cmd.append("--public")
    if not dry_run and shutil.which("harbor") is None:
        raise SystemExit("harbor is not on PATH")
    run_command(cmd, dry_run=dry_run)


def _git_ignored(path: Path) -> list[Path]:
    """Untracked, gitignored files and directories under path."""
    if not (ROOT / ".git").exists():
        raise SystemExit("clean needs a git checkout to tell generated files from committed ones")
    out = subprocess.run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "--", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [ROOT / line.rstrip("/") for line in out.splitlines() if line.strip()]


def _is_data(task_path: Path, path: Path) -> bool:
    rel = path.relative_to(task_path)
    return "data" in rel.parts or "state" in rel.parts


def clean_targets(names: list[str], *, data: bool = False, jobs: bool = False) -> list[Path]:
    targets: list[Path] = []
    for name in names:
        path = task_dir(name)
        smoke = SMOKE_DIR / name
        if smoke.exists():
            targets.append(smoke)
        for ignored in _git_ignored(path):
            if data or not _is_data(path, ignored):
                targets.append(ignored)
        if jobs and JOBS_DIR.is_dir():
            targets += [p for p in JOBS_DIR.iterdir() if p.is_dir() and p.name.startswith(f"{name}-")]
    return targets


def clean(names: list[str], *, data: bool = False, jobs: bool = False, dry_run: bool = False) -> list[Path]:
    """Remove smoke slices and generated steps; downloaded data and jobs only when asked."""
    targets = clean_targets(names, data=data, jobs=jobs)
    for target in targets:
        print(("would remove " if dry_run else "remove ") + str(target.relative_to(ROOT)))
        if dry_run:
            continue
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)
    if not targets:
        print("nothing to clean")
    return targets


def task_status(name: str) -> dict[str, Any]:
    path = ROOT / "tasks" / name
    steps = path / "steps"
    n_steps = sum(1 for p in steps.iterdir() if p.is_dir()) if steps.is_dir() else 0
    has_download = (path / "download.sh").exists()
    data_ready = any(
        d.is_dir() and any(d.iterdir()) for d in (path / "data", path / "environment" / "data")
    )
    if task_is_ready(path):
        state = "ready"
    elif has_download and not data_ready:
        state = "needs download"
    else:
        state = "needs generate"
    return {
        "task": name,
        "steps": n_steps,
        "state": state,
        "download": "yes" if has_download else "-",
        "judge": "yes" if task_uses_judge(path) else "-",
        "smoke": "yes" if (SMOKE_DIR / name).exists() else "-",
    }


def print_table(rows: list[dict[str, Any]], columns: list[str]) -> None:
    widths = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in columns}
    print("  ".join(c.ljust(widths[c]) for c in columns))
    for row in rows:
        print("  ".join(str(row.get(c, "")).ljust(widths[c]) for c in columns))


def print_systems() -> None:
    cfg = load_config()
    print(f"# {SYSTEMS_TOML.relative_to(ROOT)}")
    print(f"model: {cfg['model']}")
    print(f"judge model: {cfg.get('judge_model') or 'same as --model'}")
    print(f"user simulator model: {cfg.get('user_model') or 'same as --model'}")
    print()
    for name in system_names():
        spec = system_spec(name)
        print(name)
        if spec["summary"]:
            print(f"  {spec['summary']}")
        print(f"  {harbor_example(name)}")
        print(f"  alb run tally --system {name}")
        print()
