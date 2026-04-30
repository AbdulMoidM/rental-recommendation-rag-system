from __future__ import annotations

import csv
import json
from pathlib import Path
from textwrap import fill as wrap_text

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch


OUT_DIR = Path(__file__).resolve().parents[1] / "generated"
OUT_DIR.mkdir(parents=True, exist_ok=True)
REPO_ROOT = Path(__file__).resolve().parents[2]


NAVY = "#0F172A"
SLATE = "#475569"
SLATE_LIGHT = "#E2E8F0"
GREEN = "#166534"
GREEN_LIGHT = "#DCFCE7"
BLUE = "#1D4ED8"
BLUE_LIGHT = "#DBEAFE"
ORANGE = "#C2410C"
ORANGE_LIGHT = "#FFEDD5"
RED = "#B91C1C"
RED_LIGHT = "#FEE2E2"
GOLD = "#A16207"
GOLD_LIGHT = "#FEF3C7"


plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "axes.titlesize": 14,
        "axes.titleweight": "bold",
        "axes.labelsize": 11,
        "xtick.labelsize": 10,
        "ytick.labelsize": 10,
    }
)


def add_footer(fig, text: str) -> None:
    fig.text(0.99, 0.01, text, ha="right", va="bottom", fontsize=8, color=SLATE)


def save(fig: plt.Figure, name: str, include_footer: bool = True) -> None:
    if include_footer:
        add_footer(fig, "Source: docs/final_designs + findings/metrics, validated Apr 6-7 2026")
    fig.savefig(OUT_DIR / name, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def style_ax(ax) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(SLATE_LIGHT)
    ax.spines["bottom"].set_color(SLATE_LIGHT)
    ax.grid(axis="x", color=SLATE_LIGHT, linewidth=0.8)
    ax.set_axisbelow(True)


def card(ax, title: str, value: str, subtitle: str, fill: str, edge: str) -> None:
    ax.axis("off")
    patch = FancyBboxPatch(
        (0.02, 0.08),
        0.96,
        0.84,
        boxstyle="round,pad=0.02,rounding_size=0.04",
        facecolor=fill,
        edgecolor=edge,
        linewidth=2,
    )
    ax.add_patch(patch)
    ax.text(0.08, 0.72, title, fontsize=12, fontweight="bold", color=edge, ha="left", va="center")
    ax.text(0.08, 0.47, value, fontsize=26, fontweight="bold", color=NAVY, ha="left", va="center")
    ax.text(0.08, 0.23, wrap_text(subtitle, width=34), fontsize=9.8, color=SLATE, ha="left", va="center")


def generate_etl_impact() -> None:
    fig = plt.figure(figsize=(14.5, 8.2))
    gs = fig.add_gridspec(2, 3, height_ratios=[2.2, 1.1], hspace=0.35, wspace=0.25)

    ax = fig.add_subplot(gs[0, :2])
    steps = ["After unify", "After filters", "Final unified"]
    values = [10528, 9019, 5293]
    colors = [BLUE_LIGHT, GREEN_LIGHT, ORANGE_LIGHT]
    edges = [BLUE, GREEN, ORANGE]
    y = np.arange(len(steps))
    ax.barh(y, values, color=colors, edgecolor=edges, linewidth=2)
    ax.set_yticks(y, steps)
    ax.invert_yaxis()
    ax.set_xlim(0, 11500)
    ax.set_title("ETL Funnel: inventory stays large while quality improves")
    ax.set_xlabel("Rows")
    style_ax(ax)
    for yi, val in zip(y, values):
        ax.text(val + 120, yi, f"{val:,}", va="center", ha="left", fontsize=12, fontweight="bold", color=NAVY)
    ax.text(7600, 2.28, "3,726 rows collapsed\nby lineage dedupe", fontsize=10.5, color=SLATE, ha="left", va="center")

    ax2 = fig.add_subplot(gs[0, 2])
    review_steps = ["Broad gate", "Final approach"]
    review_vals = [1918, 18]
    ax2.bar(review_steps, review_vals, color=[RED_LIGHT, GREEN_LIGHT], edgecolor=[RED, GREEN], linewidth=2)
    ax2.set_title("Manual review redesign")
    ax2.set_ylabel("Blocking rows")
    style_ax(ax2)
    for i, val in enumerate(review_vals):
        ax2.text(i, val + 35 if val > 100 else val + 8, f"{val:,}", ha="center", va="bottom", fontsize=11, fontweight="bold", color=NAVY)
    ax2.text(0.95, 1200, "99.1%\nreduction", ha="center", va="center", fontsize=21, fontweight="bold", color=GREEN)

    card(fig.add_subplot(gs[1, 0]), "Latest rerun", "0", "new LLM calls needed in the cache-only validation rerun", GREEN_LIGHT, GREEN)
    card(fig.add_subplot(gs[1, 1]), "Cached AI help", "345", "source rows reused past AI extraction work", BLUE_LIGHT, BLUE)
    card(fig.add_subplot(gs[1, 2]), "Cached judge decisions", "111", "ambiguous rows that reused prior judge decisions", ORANGE_LIGHT, ORANGE)

    fig.suptitle("ETL Results: stronger data quality and lower human burden at scale", fontsize=22, fontweight="bold", color=NAVY, y=0.98)
    save(fig, "etl_impact_summary.png")


def generate_price_model() -> None:
    fig = plt.figure(figsize=(14.5, 8.2))
    gs = fig.add_gridspec(2, 3, height_ratios=[2.1, 1.05], wspace=0.32, hspace=0.38)

    ax1 = fig.add_subplot(gs[0, :2])
    models = ["ElasticNet", "Gradient Boosting", "Random Forest"]
    mae = [465.97, 417.57, 407.65]
    colors = [SLATE_LIGHT, BLUE_LIGHT, GREEN_LIGHT]
    edges = [SLATE, BLUE, GREEN]
    bars = ax1.bar(models, mae, color=colors, edgecolor=edges, linewidth=2)
    ax1.set_title("Model Comparison on Grouped Validation")
    ax1.set_ylabel("MAE (lower is better)")
    style_ax(ax1)
    for bar, val in zip(bars, mae):
        ax1.text(bar.get_x() + bar.get_width() / 2, val + 6, f"{val:.1f}", ha="center", va="bottom", fontsize=11, fontweight="bold", color=NAVY)
    ax1.text(
        0.96,
        0.98,
        "Random Forest selected\nMAE = 407.65\nMAPE = 0.1609\nR² = 0.6295",
        transform=ax1.transAxes,
        ha="right",
        va="top",
        fontsize=10.5,
        color=NAVY,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.35", facecolor="white", edgecolor=GREEN, linewidth=1.5),
    )

    ax2 = fig.add_subplot(gs[0, 2])
    labels = ["Scam", "Not scam", "Unsure"]
    sizes = [10, 9, 6]
    pie_colors = [RED, BLUE, GOLD]
    wedges, _ = ax2.pie(sizes, colors=pie_colors, startangle=100, wedgeprops=dict(width=0.45, edgecolor="white"))
    ax2.set_title("Human Review on 25 Flagged Rentals")
    ax2.text(0, 0.08, "25", ha="center", va="center", fontsize=18, fontweight="bold", color=NAVY)
    ax2.text(0, -0.06, "flagged", ha="center", va="center", fontsize=10.5, color=SLATE)
    ax2.text(0, -0.18, "rentals", ha="center", va="center", fontsize=10.5, color=SLATE)
    ax2.legend(wedges, [f"{l}: {s}" for l, s in zip(labels, sizes)], loc="lower center", bbox_to_anchor=(0.5, -0.2), ncol=3, frameon=False)

    card(fig.add_subplot(gs[1, 0]), "ETL input", "5,293", "unified ETL listings entering the downstream price-scam stage", BLUE_LIGHT, BLUE)
    card(fig.add_subplot(gs[1, 1]), "Review queue", "25", "~0.96% of scored rows flagged at the selected 2.5 sigma threshold", ORANGE_LIGHT, ORANGE)
    card(fig.add_subplot(gs[1, 2]), "Scam precision", "52.6%", "precision among resolved reviewed rental fraud flags", RED_LIGHT, RED)

    save(fig, "price_model_summary.png")


def generate_image_fraud() -> None:
    fig = plt.figure(figsize=(14.5, 8.2))
    gs = fig.add_gridspec(2, 3, width_ratios=[1.25, 1.25, 1.0], height_ratios=[1.0, 1.0], wspace=0.3, hspace=0.28)

    ax = fig.add_subplot(gs[:, :2])
    metrics = ["Accuracy", "F1", "Precision", "Recall"]
    values = [0.8712, 0.8571, 0.9677, 0.7692]
    colors = [BLUE_LIGHT, GREEN_LIGHT, ORANGE_LIGHT, RED_LIGHT]
    edges = [BLUE, GREEN, ORANGE, RED]
    bars = ax.bar(metrics, values, color=colors, edgecolor=edges, linewidth=2, width=0.62)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_title("Test-set metrics on the cleaned benchmark")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(SLATE_LIGHT)
    ax.spines["bottom"].set_color(SLATE_LIGHT)
    ax.grid(axis="y", color=SLATE_LIGHT, linewidth=0.8)
    ax.set_axisbelow(True)
    for bar, val in zip(bars, values):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.025,
            f"{val:.3f}",
            ha="center",
            va="bottom",
            fontsize=11.5,
            fontweight="bold",
            color=NAVY,
        )

    def panel(panel_ax, title: str, lines: list[str], fill: str, edge: str) -> None:
        panel_ax.axis("off")
        patch = FancyBboxPatch(
            (0.03, 0.05),
            0.94,
            0.9,
            boxstyle="round,pad=0.02,rounding_size=0.04",
            facecolor=fill,
            edgecolor=edge,
            linewidth=2,
        )
        panel_ax.add_patch(patch)
        panel_ax.text(0.09, 0.82, title, fontsize=14, fontweight="bold", color=edge, ha="left", va="center")
        y = 0.62
        for line in lines:
            panel_ax.text(0.09, y, line, fontsize=12, color=NAVY, ha="left", va="center")
            y -= 0.18

    panel(
        fig.add_subplot(gs[0, 2]),
        "Benchmark quality",
        [
            "989 cleaned images",
            "0 leakage groups remaining",
            "100-image blinded Golden Set",
            "Balanced real vs synthetic",
        ],
        BLUE_LIGHT,
        BLUE,
    )
    panel(
        fig.add_subplot(gs[1, 2]),
        "Human + ETL results",
        [
            "Agreement = 0.87",
            "Cohen's kappa = 0.741",
            "5,266 ETL rows with images",
            "0 routed at current epsilon",
        ],
        GREEN_LIGHT,
        GREEN,
    )

    fig.suptitle("AI Image Fraud Results", fontsize=24, fontweight="bold", color=NAVY, y=0.98)
    save(fig, "image_fraud_summary.png")


def generate_ai_image_model_benchmark() -> None:
    metrics_path = REPO_ROOT / "fraud_detection_cascade/artifacts/openclip_logreg_full/metrics.json"
    metrics = json.loads(metrics_path.read_text())
    test_metrics = metrics["test"]

    labels = ["Accuracy", "F1", "Precision", "Recall"]
    values = [test_metrics["accuracy"], test_metrics["f1"], test_metrics["precision"], test_metrics["recall"]]
    colors = [BLUE_LIGHT, GREEN_LIGHT, ORANGE_LIGHT, RED_LIGHT]
    edges = [BLUE, GREEN, ORANGE, RED]

    fig, ax = plt.subplots(figsize=(10.5, 6.8))
    bars = ax.bar(labels, values, color=colors, edgecolor=edges, linewidth=2, width=0.62)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_title("AI Image Model Benchmark", fontsize=22, fontweight="bold", color=NAVY, pad=18)
    style_ax(ax)
    ax.grid(axis="y", color=SLATE_LIGHT, linewidth=0.8)
    for bar, val in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, val + 0.025, f"{val:.3f}", ha="center", va="bottom", fontsize=12, fontweight="bold", color=NAVY)

    save(fig, "ai_image_model_benchmark.png", include_footer=False)


def generate_ai_image_human_similarity() -> None:
    metrics_path = REPO_ROOT / "fraud_detection_cascade/artifacts/golden_review_blinded/dataset_full_clean_20260406T191744Z/review_metrics/human_review_metrics.json"
    metrics = json.loads(metrics_path.read_text())

    labels = ["Agreement", "Kappa", "Reviewer A", "Reviewer B"]
    values = [
        metrics["agreement_rate"],
        metrics["cohens_kappa"],
        metrics["reviewer_a_accuracy_vs_truth"],
        metrics["reviewer_b_accuracy_vs_truth"],
    ]
    colors = [BLUE_LIGHT, ORANGE_LIGHT, GREEN_LIGHT, GREEN_LIGHT]
    edges = [BLUE, ORANGE, GREEN, GREEN]

    fig, ax = plt.subplots(figsize=(10.5, 6.8))
    bars = ax.bar(labels, values, color=colors, edgecolor=edges, linewidth=2, width=0.62)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_title("AI Image Human Similarity", fontsize=22, fontweight="bold", color=NAVY, pad=18)
    style_ax(ax)
    ax.grid(axis="y", color=SLATE_LIGHT, linewidth=0.8)
    for bar, val in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, val + 0.025, f"{val:.3f}", ha="center", va="bottom", fontsize=12, fontweight="bold", color=NAVY)

    save(fig, "ai_image_human_similarity.png", include_footer=False)


def generate_ai_image_rental_fraud_labels() -> None:
    audit_path = REPO_ROOT / "fraud_detection_cascade/artifacts/unified_audit_final/audit_results.csv"
    csv.field_size_limit(10**7)
    with audit_path.open() as f:
        rows = list(csv.DictReader(f))

    positive_rows = sorted(
        [row for row in rows if row.get("final_prediction") == "1"],
        key=lambda row: float(row.get("local_positive_prob") or 0.0),
        reverse=True,
    )
    suspicious_rows = sorted(
        [
            row
            for row in rows
            if row.get("final_prediction") == "0" and float(row.get("local_positive_prob") or 0.0) >= 0.17
        ],
        key=lambda row: float(row.get("local_positive_prob") or 0.0),
        reverse=True,
    )

    fig, axes = plt.subplots(1, 4, figsize=(15.2, 4.4))

    example_rows = [positive_rows[0], *suspicious_rows[:3]]
    titles = [
        f"Positive x3\nscore={float(positive_rows[0]['local_positive_prob']):.3f}",
        f"Suspicion\nscore={float(suspicious_rows[0]['local_positive_prob']):.3f}",
        f"Suspicion\nscore={float(suspicious_rows[1]['local_positive_prob']):.3f}",
        f"Suspicion\nscore={float(suspicious_rows[2]['local_positive_prob']):.3f}",
    ]
    edge_colors = [RED, ORANGE, ORANGE, ORANGE]

    for ax, row, title, edge in zip(axes, example_rows, titles, edge_colors, strict=False):
        image = plt.imread(row["cached_path"])
        ax.imshow(image)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_color(edge)
            spine.set_linewidth(2)
        ax.set_title(title, fontsize=12.5, fontweight="bold", color=edge, pad=8)

    save(fig, "ai_image_rental_fraud_labels.png", include_footer=False)


def generate_ai_image_benchmark_examples() -> None:
    real_path = REPO_ROOT / "fraud_detection_cascade/artifacts/dataset_full/processed/real/pexels_19899092_24f1af5230cc.jpg"
    synthetic_path = REPO_ROOT / "fraud_detection_cascade/artifacts/dataset_full/processed/synthetic/sd15_0009_24fff2c2c7.jpg"

    fig, axes = plt.subplots(1, 2, figsize=(12.4, 4.8))
    for ax, path, edge in zip(axes, [real_path, synthetic_path], [BLUE, RED], strict=False):
        image = plt.imread(path)
        ax.imshow(image)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_color(edge)
            spine.set_linewidth(2)

    save(fig, "ai_image_benchmark_examples.png", include_footer=False)


def flow_box(ax, x, y, w, h, title, subtitle, fill, edge):
    box = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.03", facecolor=fill, edgecolor=edge, linewidth=2)
    ax.add_patch(box)
    ax.text(x + 0.02, y + h * 0.67, title, fontsize=13, fontweight="bold", color=edge, ha="left", va="center")
    ax.text(x + 0.02, y + h * 0.32, fill_text(subtitle, 30), fontsize=9.4, color=SLATE, ha="left", va="center")


def fill_text(text: str, width: int) -> str:
    return wrap_text(text, width=width)


def flow_arrow(ax, x1, y1, x2, y2):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=18, linewidth=2, color=SLATE))


def main() -> None:
    generate_etl_impact()
    generate_price_model()
    generate_ai_image_model_benchmark()
    generate_ai_image_human_similarity()
    generate_ai_image_benchmark_examples()
    generate_ai_image_rental_fraud_labels()
    print(OUT_DIR)


if __name__ == "__main__":
    main()
