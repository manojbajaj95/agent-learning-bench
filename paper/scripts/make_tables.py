"""Write paper/generated/*.tex from the oracle and probe jobs in jobs/.

    alb run <task> -s oracle --job-name paper-oracle-<task> -y
    alb run <task> -s probe --n 3 --job-name paper-probe-<task> -y
    python paper/scripts/make_tables.py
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


if __name__ == "__main__":
    main()
