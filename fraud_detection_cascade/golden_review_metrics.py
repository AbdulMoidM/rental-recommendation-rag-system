import argparse
import logging
from pathlib import Path

import pandas as pd
from sklearn.metrics import cohen_kappa_score

from .config import MODULE_ROOT
from .utils import ensure_dir, load_module_env, save_json


LOGGER = logging.getLogger("fraud_detection_cascade.golden_review_metrics")


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Compute formal Golden Set reviewer agreement metrics.")
    parser.add_argument("--reviewer-a-csv", type=Path, required=True)
    parser.add_argument("--reviewer-b-csv", type=Path, required=True)
    parser.add_argument("--mapping-csv", type=Path, default=None)
    parser.add_argument("--truth-label-column", default="label")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--verbose", action="store_true")
    return parser


def _review_id_column(frame: pd.DataFrame) -> str:
    for candidate in ["review_id", "image_id"]:
        if candidate in frame.columns:
            return candidate
    raise ValueError("Reviewer files must contain either review_id or image_id.")


def _labeled_count(frame: pd.DataFrame) -> int:
    return int(frame.get("reviewer_label", pd.Series(dtype=str)).fillna("").astype(str).str.strip().str.len().gt(0).sum())


def compute_golden_review_metrics(
    reviewer_a_csv: Path,
    reviewer_b_csv: Path,
    mapping_csv: Path | None = None,
    truth_label_column: str = "label",
) -> tuple[pd.DataFrame, dict]:
    reviewer_a = pd.read_csv(reviewer_a_csv).copy()
    reviewer_b = pd.read_csv(reviewer_b_csv).copy()
    join_col_a = _review_id_column(reviewer_a)
    join_col_b = _review_id_column(reviewer_b)
    if join_col_a != join_col_b:
        raise ValueError("Reviewer files must use the same identifier column.")
    merged = reviewer_a.merge(reviewer_b, on=join_col_a, suffixes=("_a", "_b"))

    required_columns = {"reviewer_label_a", "reviewer_label_b"}
    if not required_columns.issubset(merged.columns):
        raise ValueError("Reviewer files must contain reviewer_label columns.")

    merged["reviewer_label_a"] = merged["reviewer_label_a"].fillna("").astype(str).str.strip()
    merged["reviewer_label_b"] = merged["reviewer_label_b"].fillna("").astype(str).str.strip()
    labeled = merged[
        merged["reviewer_label_a"].str.len().gt(0) & merged["reviewer_label_b"].str.len().gt(0)
    ].copy()

    if labeled.empty:
        summary = {
            "paired_review_count": 0,
            "reviewer_id_column": join_col_a,
            "reviewer_a_labeled_count": _labeled_count(reviewer_a),
            "reviewer_b_labeled_count": _labeled_count(reviewer_b),
            "agreement_rate": None,
            "cohens_kappa": None,
            "label_confusion": {},
        }
        return labeled, summary

    agreement_rate = float((labeled["reviewer_label_a"] == labeled["reviewer_label_b"]).mean())
    confusion = (
        labeled.groupby(["reviewer_label_a", "reviewer_label_b"])
        .size()
        .reset_index(name="count")
        .sort_values(["reviewer_label_a", "reviewer_label_b"])
    )
    summary = {
        "paired_review_count": int(len(labeled)),
        "reviewer_id_column": join_col_a,
        "reviewer_a_labeled_count": _labeled_count(reviewer_a),
        "reviewer_b_labeled_count": _labeled_count(reviewer_b),
        "agreement_rate": agreement_rate,
        "cohens_kappa": float(cohen_kappa_score(labeled["reviewer_label_a"], labeled["reviewer_label_b"])),
        "label_confusion": {
            f"{row.reviewer_label_a}__{row.reviewer_label_b}": int(row.count) for row in confusion.itertuples(index=False)
        },
    }

    if mapping_csv is not None:
        mapping = pd.read_csv(mapping_csv).copy()
        mapping_join_col = _review_id_column(mapping)
        if mapping_join_col != join_col_a:
            raise ValueError("Mapping file must use the same identifier column as the reviewer files.")
        if truth_label_column not in mapping.columns:
            raise ValueError(f"Mapping file is missing truth label column {truth_label_column!r}.")
        truth_frame = mapping[[mapping_join_col, truth_label_column]].copy()
        truth_frame[truth_label_column] = truth_frame[truth_label_column].fillna("").astype(str).str.strip()
        with_truth = labeled.merge(truth_frame, on=mapping_join_col, how="left")
        if with_truth[truth_label_column].str.len().gt(0).any():
            summary["reviewer_a_vs_truth_accuracy"] = float(
                (with_truth["reviewer_label_a"] == with_truth[truth_label_column]).mean()
            )
            summary["reviewer_b_vs_truth_accuracy"] = float(
                (with_truth["reviewer_label_b"] == with_truth[truth_label_column]).mean()
            )
            majority = np.where(
                with_truth["reviewer_label_a"] == with_truth["reviewer_label_b"],
                with_truth["reviewer_label_a"],
                "",
            )
            resolved = pd.Series(majority).astype(str).str.len().gt(0)
            summary["majority_label_coverage"] = float(resolved.mean())
            if resolved.any():
                summary["majority_label_vs_truth_accuracy"] = float(
                    (pd.Series(majority)[resolved].astype(str) == with_truth.loc[resolved, truth_label_column].astype(str)).mean()
                )
    return labeled, summary


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)
    load_module_env(MODULE_ROOT)

    output_dir = ensure_dir(args.output_dir)
    labeled_pairs, summary = compute_golden_review_metrics(
        args.reviewer_a_csv,
        args.reviewer_b_csv,
        mapping_csv=args.mapping_csv,
        truth_label_column=args.truth_label_column,
    )
    labeled_pairs.to_csv(output_dir / "golden_review_pairs.csv", index=False)
    save_json(summary, output_dir / "golden_review_metrics.json")
    LOGGER.info("Saved golden review metrics to %s", output_dir)
    LOGGER.info("Summary: %s", summary)


if __name__ == "__main__":
    main()
