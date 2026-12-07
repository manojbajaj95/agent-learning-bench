"""Per-job curves for baseline and icl from saved model runs."""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("pdf")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_tables import MODEL_PREFIX, TASKS, model_trials  # noqa: E402

OUT = ROOT / "paper" / "figures"
PANELS = [
    ("tally", None, "reward"),
    ("affinity-arena", "belief_acc", "chart accuracy"),
    ("report-check", None, "reward"),
    ("programming-language", None, "reward"),
    ("poker", None, "earnings (chips)"),
]
COLORS = {"baseline": "#7f7f7f", "icl": "#1f77b4"}


def curve(row: dict, key: str | None) -> list[float]:
    if key is None:
        return [s["points"] if s["points"] is not None else float("nan") for s in row["steps"]]
    return [s["extras"].get(key, float("nan")) for s in row["steps"]]


def main() -> None:
    labels = dict(TASKS)
    panels = [p for p in PANELS if model_trials(p[0], "baseline")[0] and model_trials(p[0], "icl")[0]]
    if not panels:
        return
    fig, axes = plt.subplots(1, len(panels), figsize=(2.3 * len(panels), 2.1))
    axes = [axes] if len(panels) == 1 else list(axes)
    for ax, (task, key, ylabel) in zip(axes, panels):
        for system in ("baseline", "icl"):
            rows, _ = model_trials(task, system)
            curves = [curve(r, key) for r in rows]
            n = min(len(c) for c in curves)
            mean = [sum(c[i] for c in curves) / len(curves) for i in range(n)]
            for c in curves:
                ax.plot(range(1, n + 1), c[:n], color=COLORS[system], alpha=0.2, lw=0.6)
            ax.plot(range(1, n + 1), mean, color=COLORS[system], lw=1.4,
                    label=f"{system} ({len(curves)})")
        ax.set_title(labels[task].replace("\\", ""), fontsize=8)
        ax.set_xlabel("job", fontsize=7)
        ax.set_ylabel(ylabel, fontsize=7)
        ax.tick_params(labelsize=6)
        ax.xaxis.get_major_locator().set_params(integer=True)
        ax.spines[["top", "right"]].set_visible(False)
    axes[min(1, len(axes) - 1)].legend(fontsize=6, frameon=False, loc="center right")
    fig.tight_layout()
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / "curves.pdf")
    print(f"wrote {OUT / 'curves.pdf'} ({MODEL_PREFIX}: {[p[0] for p in panels]})")


if __name__ == "__main__":
    main()
