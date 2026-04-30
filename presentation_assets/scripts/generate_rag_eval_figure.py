from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyBboxPatch


OUT = Path(__file__).resolve().parent.parent / "generated" / "rag_eval_summary.png"
OUT.parent.mkdir(parents=True, exist_ok=True)

NAVY = "#0F172A"
SLATE = "#475569"
SLATE_LIGHT = "#E2E8F0"
GREEN = "#166534"
GREEN_LIGHT = "#DCFCE7"
BLUE = "#1D4ED8"
BLUE_LIGHT = "#DBEAFE"
ORANGE = "#C2410C"
ORANGE_LIGHT = "#FFEDD5"


def card(ax, title: str, lines: list[str], edge: str, fill: str) -> None:
    ax.axis("off")
    patch = FancyBboxPatch(
        (0.03, 0.06),
        0.94,
        0.88,
        boxstyle="round,pad=0.02,rounding_size=0.03",
        facecolor=fill,
        edgecolor=edge,
        linewidth=2,
    )
    ax.add_patch(patch)
    ax.text(0.08, 0.78, title, fontsize=13.5, fontweight="bold", color=edge, ha="left", va="center")
    y = 0.52
    for line in lines:
        ax.text(0.08, y, line, fontsize=10.8, color=NAVY, ha="left", va="center")
        y -= 0.20


categories = ["Survey URL", "Survey Content", "Synthetic URL", "Synthetic Content"]
base_scores = np.array([1.42, 3.37, 1.27, 3.17])
rag_scores = np.array([4.26, 3.95, 4.53, 4.25])

fig = plt.figure(figsize=(13.6, 6.9), dpi=180)
gs = fig.add_gridspec(2, 3, width_ratios=[1.6, 1.05, 1.05], hspace=0.28, wspace=0.28)

ax = fig.add_subplot(gs[:, 0])
x = np.arange(len(categories))
w = 0.34
bars1 = ax.bar(x - w / 2, base_scores, width=w, color=SLATE_LIGHT, edgecolor="#94A3B8", linewidth=1.8, label="Base")
bars2 = ax.bar(x + w / 2, rag_scores, width=w, color=GREEN_LIGHT, edgecolor=GREEN, linewidth=1.8, label="RAG")

for bars in (bars1, bars2):
    for bar in bars:
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + 0.08, f"{h:.2f}", ha="center", va="bottom", fontsize=10.5, fontweight="bold", color=NAVY)

ax.set_ylim(0, 5.0)
ax.set_ylabel("Average score (1-5)", fontsize=12)
ax.set_xticks(x)
ax.set_xticklabels(["Survey\nURL", "Survey\nContent", "Synthetic\nURL", "Synthetic\nContent"], fontsize=11, fontweight="bold")
ax.tick_params(axis="y", labelsize=11)
ax.grid(axis="y", color=SLATE_LIGHT, linewidth=0.8)
ax.set_axisbelow(True)
for spine in ("top", "right"):
    ax.spines[spine].set_visible(False)
ax.spines["left"].set_color(SLATE_LIGHT)
ax.spines["bottom"].set_color(SLATE_LIGHT)
ax.set_title("OpenAI judge average scores", fontsize=18, fontweight="bold", color=NAVY, pad=14)
ax.legend(loc="upper left", frameon=False, fontsize=11)

card(
    fig.add_subplot(gs[0, 1]),
    "Judges used",
    ["OpenAI judge", "2 blinded human reviewers", "Gemini only generated answers"],
    GREEN,
    GREEN_LIGHT,
)
card(
    fig.add_subplot(gs[0, 2]),
    "Hypothesis test",
    ["H0: base and RAG equally likely to win", "Exact paired sign test", "OpenAI avoids Gemini self-judging"],
    ORANGE,
    ORANGE_LIGHT,
)
card(
    fig.add_subplot(gs[1, 1:]),
    "Statistical conclusion",
    [
        "OpenAI judge, survey: reject H0, p <= 7.39e-03",
        "OpenAI judge, synthetic: reject H0, p <= 4.52e-15",
        "Human survey: reject H0, p = 3.81e-06",
    ],
    BLUE,
    BLUE_LIGHT,
)

fig.savefig(OUT, bbox_inches="tight", facecolor="white")
print(OUT)
