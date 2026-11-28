"""Plot the threshold trade-off from eval/results.json to docs/img/threshold.png.

Run: uv run --with matplotlib python -m eval.plot_threshold
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP_THRESHOLD = 0.35
TEXT, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
SERIES = [
    # key in sweep, denominator key, label, color, marker, label anchor threshold, label offset
    ("answerable_refused", "answerable", "answerable, wrongly refused", "#f47230", "s", 0.40, (10, -16)),
    ("unanswerable_refused", "unanswerable", "out of scope, correctly refused", "#257de0", "o", 0.40, (10, 8)),
]


def main() -> None:
    results = json.loads((ROOT / "eval" / "results.json").read_text(encoding="utf-8"))
    sweep = results["sweep"]
    x = [row["threshold"] for row in sweep]

    fig, ax = plt.subplots(figsize=(10, 4.2), dpi=200)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    for key, total_key, label, color, marker, label_x, offset in SERIES:
        total = results[total_key]
        counts = [row[key] for row in sweep]
        y = [100 * c / total for c in counts]
        ax.plot(x, y, color=color, linewidth=2, marker=marker, markersize=8,
                markeredgecolor="white", markeredgewidth=2, solid_capstyle="round", label=label)
        app = x.index(APP_THRESHOLD)
        ax.annotate(f"{counts[app]}/{total}", (x[app], y[app]), textcoords="offset points",
                    xytext=(-10, 8), ha="right", color=TEXT, fontsize=10)
        anchor = x.index(label_x)
        ax.annotate(label, (x[anchor], y[anchor]), textcoords="offset points", xytext=offset,
                    ha="left", color=TEXT, fontsize=10)

    ax.axvline(APP_THRESHOLD, color=MUTED, linewidth=1)
    ax.text(APP_THRESHOLD, 50, " app: 0.35", color=MUTED, fontsize=10, va="center")
    ax.set_xticks(x, [f"{t:.2f}" for t in x])
    ax.set_ylim(-5, 114)
    ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.set_xlabel("relevance threshold", color=MUTED)
    ax.set_title("Refusals by threshold (24 answerable, 6 out-of-scope questions)",
                 loc="left", color=TEXT, fontsize=12)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.tick_params(colors=MUTED, length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.legend(loc="upper left", frameon=False, labelcolor=TEXT)

    fig.tight_layout()
    fig.savefig(ROOT / "docs" / "img" / "threshold.png", facecolor="white")


if __name__ == "__main__":
    main()
