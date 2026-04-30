import argparse
import logging
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import cohen_kappa_score, f1_score

from .calibration import ErrorRiskCalibrator, load_predictions
from .config import EvaluationConfig, MODULE_ROOT
from .golden_review_metrics import compute_golden_review_metrics
from .utils import ensure_dir, load_module_env, save_json


LOGGER = logging.getLogger("fraud_detection_cascade.evaluation_simulator")


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    for logger_name in ["matplotlib", "PIL"]:
        logging.getLogger(logger_name).setLevel(logging.INFO if verbose else logging.WARNING)


def build_parser():
    parser = argparse.ArgumentParser(description="Evaluate the cost-aware inference cascade.")
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--api-predictions-csv", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--api-id-column", default="image_id")
    parser.add_argument("--api-prob-column", default="api_positive_prob")
    parser.add_argument("--api-pred-column", default="api_prediction")
    parser.add_argument("--eval-split", default=None)
    parser.add_argument("--api-cost-per-image", type=float, default=EvaluationConfig().api_cost_per_image)
    parser.add_argument("--epsilon-min", type=float, default=EvaluationConfig().epsilon_min)
    parser.add_argument("--epsilon-max", type=float, default=EvaluationConfig().epsilon_max)
    parser.add_argument("--epsilon-steps", type=int, default=EvaluationConfig().epsilon_steps)
    parser.add_argument("--retain-fraction", type=float, default=EvaluationConfig().retain_fraction_of_api_f1)
    parser.add_argument("--reviewer-a-csv", type=Path, default=None)
    parser.add_argument("--reviewer-b-csv", type=Path, default=None)
    parser.add_argument("--verbose", action="store_true")
    return parser


def _infer_id_col(frame: pd.DataFrame) -> str:
    for candidate in ["image_id", "image_key", "listing_key"]:
        if candidate in frame.columns:
            return candidate
    raise ValueError("Could not infer the id column from predictions.")


def _load_api_predictions(csv_path: Path, id_column: str, prob_column: str, pred_column: str) -> pd.DataFrame:
    frame = pd.read_csv(csv_path)
    if id_column not in frame.columns:
        raise ValueError(f"{csv_path} is missing the id column {id_column!r}")
    if prob_column not in frame.columns:
        if pred_column not in frame.columns:
            raise ValueError(f"{csv_path} must contain either {prob_column!r} or {pred_column!r}")
        frame[prob_column] = frame[pred_column].astype(float)
    if pred_column not in frame.columns:
        frame[pred_column] = (frame[prob_column].astype(float) >= 0.5).astype(int)
    return frame[[id_column, prob_column, pred_column]].copy()


def _prepare_eval_frame(
    artifact_dir: Path,
    api_predictions_csv: Path,
    api_id_column: str,
    api_prob_column: str,
    api_pred_column: str,
    eval_split: str | None,
) -> tuple[pd.DataFrame, str]:
    predictions = load_predictions(artifact_dir / "predictions.csv")
    local_id_col = _infer_id_col(predictions)
    predictions[local_id_col] = predictions[local_id_col].astype(str)

    calibrator = ErrorRiskCalibrator.from_artifact_dir(artifact_dir)
    predictions["error_risk"] = calibrator.predict_error_probability(predictions["local_confidence"].to_numpy(dtype=float))

    api_frame = _load_api_predictions(api_predictions_csv, api_id_column, api_prob_column, api_pred_column)
    api_frame[api_id_column] = api_frame[api_id_column].astype(str)

    merged = predictions.merge(api_frame, left_on=local_id_col, right_on=api_id_column, how="inner")
    if eval_split and "split" in merged.columns:
        merged = merged[merged["split"].astype(str) == eval_split].copy()
    if merged.empty:
        raise ValueError("No overlapping rows were found between local predictions and API predictions.")
    return merged, local_id_col


def _simulate(merged: pd.DataFrame, epsilon_values: np.ndarray, api_cost_per_image: float, retain_fraction: float) -> tuple[pd.DataFrame, dict]:
    api_pred = merged["api_prediction"].astype(int).to_numpy()
    api_f1 = float(f1_score(merged["y_true"].astype(int), api_pred, zero_division=0))
    rows = []

    for epsilon in epsilon_values:
        route_mask = merged["error_risk"].to_numpy(dtype=float) > float(epsilon)
        cascade_prob = np.where(route_mask, merged["api_positive_prob"].to_numpy(dtype=float), merged["local_positive_prob"].to_numpy(dtype=float))
        cascade_pred = (cascade_prob >= 0.5).astype(int)
        cascade_f1 = float(f1_score(merged["y_true"].astype(int), cascade_pred, zero_division=0))

        retained_mask = ~route_mask
        threshold_only_f1 = float(
            f1_score(
                merged.loc[retained_mask, "y_true"].astype(int),
                merged.loc[retained_mask, "local_prediction"].astype(int),
                zero_division=0,
            )
        ) if retained_mask.any() else 0.0

        rows.append(
            {
                "epsilon": float(epsilon),
                "cascade_f1": cascade_f1,
                "cascade_routed_fraction": float(route_mask.mean()),
                "cascade_total_cost": float(route_mask.sum() * api_cost_per_image),
                "threshold_only_retained_fraction": float(retained_mask.mean()),
                "threshold_only_f1_on_retained": threshold_only_f1,
                "meets_constraint": cascade_f1 >= (retain_fraction * api_f1),
            }
        )

    sweep = pd.DataFrame(rows)
    feasible = sweep[sweep["meets_constraint"]].copy()
    if feasible.empty:
        best_row = sweep.sort_values(["cascade_f1", "cascade_total_cost"], ascending=[False, True]).iloc[0].to_dict()
    else:
        best_row = feasible.sort_values(["cascade_total_cost", "cascade_f1"], ascending=[True, False]).iloc[0].to_dict()

    summary = {
        "api_f1": api_f1,
        "api_total_cost": float(len(merged) * api_cost_per_image),
        "best_epsilon": float(best_row["epsilon"]),
        "best_cascade_f1": float(best_row["cascade_f1"]),
        "best_cascade_total_cost": float(best_row["cascade_total_cost"]),
        "best_routed_fraction": float(best_row["cascade_routed_fraction"]),
        "retain_fraction_constraint": float(retain_fraction),
        "cost_reduction_fraction": float(1.0 - (best_row["cascade_total_cost"] / max(len(merged) * api_cost_per_image, 1e-9))),
    }
    return sweep, summary


def _plot_sweep(sweep: pd.DataFrame, output_dir: Path):
    ensure_dir(output_dir)

    plt.figure(figsize=(8, 5))
    plt.plot(sweep["epsilon"], sweep["cascade_f1"], label="Cascade F1")
    plt.plot(sweep["epsilon"], sweep["cascade_routed_fraction"], label="Routed Fraction")
    plt.xlabel("Epsilon")
    plt.ylabel("Metric")
    plt.title("Cascade Accuracy vs Routing")
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_dir / "cascade_accuracy_vs_routing.png", dpi=160)
    plt.close()

    plt.figure(figsize=(8, 5))
    plt.plot(sweep["cascade_total_cost"], sweep["cascade_f1"], marker="o")
    plt.xlabel("Total API Cost")
    plt.ylabel("Cascade F1")
    plt.title("Cost vs Cascade F1")
    plt.tight_layout()
    plt.savefig(output_dir / "cost_vs_f1.png", dpi=160)
    plt.close()


def _compute_kappa(reviewer_a_csv: Path, reviewer_b_csv: Path) -> dict:
    _, summary = compute_golden_review_metrics(reviewer_a_csv, reviewer_b_csv)
    return {
        "cohens_kappa": summary.get("cohens_kappa"),
        "paired_review_count": summary.get("paired_review_count", 0),
        "reviewer_id_column": summary.get("reviewer_id_column"),
    }


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)
    load_module_env(MODULE_ROOT)

    output_dir = ensure_dir(args.output_dir)
    merged, local_id_col = _prepare_eval_frame(
        artifact_dir=args.artifact_dir,
        api_predictions_csv=args.api_predictions_csv,
        api_id_column=args.api_id_column,
        api_prob_column=args.api_prob_column,
        api_pred_column=args.api_pred_column,
        eval_split=args.eval_split,
    )
    if args.api_pred_column not in merged.columns:
        merged["api_prediction"] = (merged["api_positive_prob"].astype(float) >= 0.5).astype(int)
    else:
        merged["api_prediction"] = merged[args.api_pred_column].astype(int)

    epsilon_values = np.linspace(args.epsilon_min, args.epsilon_max, args.epsilon_steps)
    sweep, summary = _simulate(
        merged=merged,
        epsilon_values=epsilon_values,
        api_cost_per_image=args.api_cost_per_image,
        retain_fraction=args.retain_fraction,
    )
    sweep.to_csv(output_dir / "epsilon_sweep.csv", index=False)
    _plot_sweep(sweep, output_dir)

    if args.reviewer_a_csv and args.reviewer_b_csv:
        summary["golden_set_kappa"] = _compute_kappa(args.reviewer_a_csv, args.reviewer_b_csv)

    save_json(summary, output_dir / "summary.json")
    LOGGER.info("Saved simulator outputs to %s", output_dir)
    LOGGER.info("Summary: %s", summary)


if __name__ == "__main__":
    main()
