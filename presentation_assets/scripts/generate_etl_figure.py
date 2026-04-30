from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


OUT = Path(__file__).resolve().parent.parent / "generated" / "etl_validation_summary.png"
OUT.parent.mkdir(parents=True, exist_ok=True)


plt.style.use("seaborn-v0_8-whitegrid")
fig = plt.figure(figsize=(12, 6.8), dpi=180)
gs = fig.add_gridspec(2, 2, height_ratios=[1.05, 1.0], hspace=0.35, wspace=0.28)

green = "#1f7a5a"
green_light = "#dff3ea"
blue = "#1d4e89"
orange = "#c05621"
slate = "#54657E"
gray = "#d9dee5"

# Top-left: funnel-ish row counts
ax1 = fig.add_subplot(gs[0, 0])
stages = ["After unify", "After filters", "Final unified"]
counts = np.array([10528, 9019, 5293])
bars = ax1.bar(stages, counts, color=[slate, blue, green], width=0.55)
ax1.set_title("ETL Row Reduction", fontsize=18, fontweight="bold", pad=14)
ax1.set_ylabel("Rows", fontsize=12)
for b, v in zip(bars, counts):
    ax1.text(b.get_x() + b.get_width()/2, v + 180, f"{v:,}", ha="center", va="bottom", fontsize=11, fontweight="bold")
ax1.text(1.02, 0.80, "Removed by filtering:\n1,509 rows", transform=ax1.transAxes, fontsize=10.5, color=orange, fontweight="bold")
ax1.text(1.02, 0.60, "Collapsed by dedupe:\n3,726 rows", transform=ax1.transAxes, fontsize=10.5, color=green, fontweight="bold")
ax1.spines["top"].set_visible(False)
ax1.spines["right"].set_visible(False)

# Top-right: manual review reduction
ax2 = fig.add_subplot(gs[0, 1])
review_labels = ["Original\nbroad queue", "Approved\nfinal queue", "Current\npatched rerun"]
review_counts = np.array([1918, 21, 18])
bars = ax2.bar(review_labels, review_counts, color=[gray, blue, green], width=0.55)
ax2.set_title("Manual Review Burden", fontsize=18, fontweight="bold", pad=14)
for b, v in zip(bars, review_counts):
    ax2.text(b.get_x() + b.get_width()/2, v + max(8, v * 0.02), f"{v:,}", ha="center", va="bottom", fontsize=11, fontweight="bold")
ax2.text(0.98, 0.88, "99.1% reduction", transform=ax2.transAxes, ha="right", fontsize=12, color=green, fontweight="bold")
ax2.spines["top"].set_visible(False)
ax2.spines["right"].set_visible(False)

# Bottom-left: cache reuse
ax3 = fig.add_subplot(gs[1, 0])
cache_labels = ["Cache matches", "Cache-applied\nrows", "Cache-applied\nfields", "Judge cache\nhits"]
cache_vals = [375, 345, 609, 111]
bars = ax3.bar(cache_labels, cache_vals, color=[blue, green, green, slate], width=0.58)
ax3.set_title("Cache Reuse Matters", fontsize=18, fontweight="bold", pad=14)
for b, v in zip(bars, cache_vals):
    ax3.text(b.get_x() + b.get_width()/2, v + 15, f"{v:,}", ha="center", va="bottom", fontsize=11, fontweight="bold")
ax3.text(0.98, 0.87, "Fresh extract rows sent: 0\nFresh judge rows sent: 0", transform=ax3.transAxes, ha="right", fontsize=10.5, color=orange, fontweight="bold")
ax3.spines["top"].set_visible(False)
ax3.spines["right"].set_visible(False)

# Bottom-right: quality outputs
ax4 = fig.add_subplot(gs[1, 1])
quality_labels = ["Quality\nflags", "Audit\nanomalies", "Manual\nreview"]
quality_vals = [1603, 265, 18]
bars = ax4.bar(quality_labels, quality_vals, color=[slate, orange, green], width=0.55)
ax4.set_title("Review Contract Outcome", fontsize=18, fontweight="bold", pad=14)
for b, v in zip(bars, quality_vals):
    ax4.text(b.get_x() + b.get_width()/2, v + 20, f"{v:,}", ha="center", va="bottom", fontsize=11, fontweight="bold")
ax4.text(0.98, 0.86, "Broad quality issues stay in audit.\nOnly high-risk rows block export.", transform=ax4.transAxes, ha="right", fontsize=10.5, color=green, fontweight="bold")
ax4.spines["top"].set_visible(False)
ax4.spines["right"].set_visible(False)

fig.suptitle("Validated ETL Results", fontsize=24, fontweight="bold", y=0.985)
fig.text(0.99, 0.015, "Docs source: docs/etl_run_metrics_current.md + docs/findings/etl/etl_run_findings_20260406.md", ha="right", va="bottom", fontsize=9, color="#6b7280")

fig.tight_layout(rect=[0, 0.03, 1, 0.95])
fig.savefig(OUT, bbox_inches="tight")
print(OUT)
