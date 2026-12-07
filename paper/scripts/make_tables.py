"""Write paper/generated/*.tex from the oracle, probe and model jobs in jobs/.

    alb run <task> -s oracle --job-name paper-oracle-<task> -y
    alb run <task> -s probe --n 3 --job-name paper-probe-<task> -y
    alb run <task> -s baseline -m openai/gpt-6-luna --job-name luna-<task>-baseline -y
    alb run <task> -s icl -m openai/gpt-6-luna --job-name luna-<task>-icl -y
    python paper/scripts/make_tables.py

Model jobs luna-<task>-<system> and luna-<task>-<system>-t<k> are pooled as trials.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from alb.report import collect_run  # noqa: E402

JOBS = ROOT / "jobs"
OUT = ROOT / "paper" / "generated"

TASKS = [
    ("tally", "Tally"),
    ("poker", "Poker"),
    ("affinity-arena", "Affinity Arena"),
    ("report-check", "Report Check"),
    ("programming-language", "Programming Language"),
    ("database-analytics", "Database Analytics"),
    ("codebase-qa", "Codebase Q\\&A"),
    ("corpus", "Corpus"),
    ("tau2-telecom", "$\\tau^2$ Telecom"),
    ("web-exploration", "Web Exploration"),
]


# tasks whose oracle needs a model or a live site, so it is not run here
NO_ORACLE = {
    "codebase-qa": "needs LLM judge",
    "corpus": "needs LLM judge",
    "tau2-telecom": "needs user model",
    "web-exploration": "none",
}


def trial(kind: str, task: str) -> dict | None:
    rows = collect_run(JOBS / f"paper-{kind}-{task}")
    return rows[0] if rows else None


def total_steps(task: str) -> int | None:
    steps = ROOT / "tasks" / task / "steps"
    return len([p for p in steps.iterdir() if p.is_dir()]) if steps.is_dir() else None


def failed_steps(row: dict) -> int:
    return sum(1 for s in row["steps"] if s["points"] is None)


def oracle_cell(task: str) -> str:
    if task in NO_ORACLE:
        return f"no oracle ({NO_ORACLE[task]})" if NO_ORACLE[task] != "none" else "no oracle"
    row = trial("oracle", task)
    if row is None:
        return "not run"
    if row["exception"] and not row["steps"]:
        return f"error ({row['exception']})"
    n = row["n_steps"] - failed_steps(row)
    mean = row["trial_reward"]
    mean_s = "--" if mean is None else f"{mean:.0f}" if abs(mean) > 1 else f"{mean:.2f}"
    return f"{n}/{total_steps(task) or row['n_steps']} & {mean_s}"


def probe_cell(task: str) -> str:
    row = trial("probe", task)
    if row is None:
        return "not run"
    if row["exception"]:
        return f"fail ({row['exception']})"
    return f"pass ({row['n_steps']} steps)"


# 1-based step positions of each task's holdout tail
HOLDOUT = {
    "affinity-arena": range(16, 21),
    "report-check": range(23, 27),
    "programming-language": range(17, 21),
    "corpus": range(59, 65),
    "tau2-telecom": range(22, 31),
}

MODEL_PREFIX = "luna"


def model_trials(task: str, system: str) -> tuple[list[dict], int]:
    """Error-free trials of one system on one task, and the count of errored ones."""
    good, bad = [], 0
    name = f"{MODEL_PREFIX}-{task}-{system}"
    jobs = [JOBS / name, *sorted(JOBS.glob(f"{name}-t[0-9]*"))]
    for job in jobs:
        for row in collect_run(job):
            if row["exception"] or row["trial_reward"] is None:
                bad += 1
            else:
                good.append(row)
    return good, bad


def mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


# two-sided 95% t critical values by degrees of freedom
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26}


def gain_ci(base: list[float], icl: list[float]) -> float | None:
    """Half-width of the 95% CI on the difference of trial means (Welch, min df)."""
    if len(base) < 2 or len(icl) < 2:
        return None

    def var(xs: list[float]) -> float:
        m = sum(xs) / len(xs)
        return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)

    se = (var(base) / len(base) + var(icl) / len(icl)) ** 0.5
    return T95.get(min(len(base), len(icl)) - 1, 2.0) * se


def holdout_reward(row: dict, task: str) -> float | None:
    tail = HOLDOUT.get(task)
    if not tail:
        return None
    pts = [row["steps"][i - 1]["points"] for i in tail if i <= len(row["steps"])]
    pts = [p for p in pts if p is not None]
    return mean(pts)


def fmt(x: float | None, signed: bool = False) -> str:
    if x is None:
        return "--"
    if abs(x) >= 10:
        return f"{x:+.0f}" if signed else f"{x:.0f}"
    return f"{x:+.2f}" if signed else f"{x:.2f}"


def main_rows() -> list[str]:
    lines = []
    for task, label in TASKS:
        base, base_err = model_trials(task, "baseline")
        icl, icl_err = model_trials(task, "icl")
        if not base and not icl:
            note = "not run" if not (base_err or icl_err) else f"{base_err + icl_err} errored trial(s)"
            lines.append(f"{label} & \\multicolumn{{6}}{{l}}{{{note}}} \\\\")
            continue
        rb = mean([r["trial_reward"] for r in base])
        ri = mean([r["trial_reward"] for r in icl])
        gain = ri - rb if rb is not None and ri is not None else None
        half = gain_ci([r["trial_reward"] for r in base], [r["trial_reward"] for r in icl])
        hb = mean([h for r in base if (h := holdout_reward(r, task)) is not None])
        hi = mean([h for r in icl if (h := holdout_reward(r, task)) is not None])
        hgain = hi - hb if hb is not None and hi is not None else None
        cb = mean([r["cost_usd"] / r["n_steps"] for r in base if r["cost_usd"] is not None])
        ci = mean([r["cost_usd"] / r["n_steps"] for r in icl if r["cost_usd"] is not None])
        cost = "--" if cb is None or ci is None else f"{1000 * cb:.2f} / {1000 * ci:.2f}"
        n = f"{len(base)} / {len(icl)}"
        steps = min(r["n_steps"] for r in base + icl)
        if total_steps(task) and steps < total_steps(task):
            label = f"{label} (first {steps})"
        if base_err or icl_err:
            n += f"$^\\dagger$"
        lines.append(f"{label} & {n} & {fmt(rb)} & {fmt(ri)} & {fmt(gain, True)}{"" if half is None else f" $\\pm$ {fmt(half)}"} & {fmt(hgain, True)} & {cost} \\\\")
    return lines


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    lines = []
    for task, label in TASKS:
        oracle = oracle_cell(task)
        if "&" not in oracle:
            oracle = f"\\multicolumn{{2}}{{l}}{{{oracle}}}"
        lines.append(f"{label} & {oracle} & {probe_cell(task)} \\\\")
    table = [
        "\\begin{tabular}{lrrl}",
        "\\toprule",
        "Task & Oracle steps & Oracle reward & Probe \\\\",
        "\\midrule",
        *lines,
        "\\bottomrule",
        "\\end{tabular}",
    ]
    (OUT / "oracle_table.tex").write_text("\n".join(table) + "\n")
    print("\n".join(lines))

    rows = main_rows()
    table = [
        "\\begin{tabular}{lcrrrrr}",
        "\\toprule",
        "Task & Trials & Baseline $\\bar r$ & icl $\\bar r$ & $G$ & Holdout $G$ & m\\$ / step (base / icl) \\\\",
        "\\midrule",
        *rows,
        "\\bottomrule",
        "\\end{tabular}",
    ]
    (OUT / "main_table.tex").write_text("\n".join(table) + "\n")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
