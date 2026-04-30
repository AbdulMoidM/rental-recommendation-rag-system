import argparse
from pathlib import Path
import sys

import pandas as pd

try:
    from data_transform.pipeline.step_5_lineage import OVERRIDE_FIELDS
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from data_transform.pipeline.step_5_lineage import OVERRIDE_FIELDS


PRIORITY_CATEGORIES = [
    ("01_blocking_exclusions", lambda df: df["exclude_from_unified_rental"].fillna(False) == True),
    ("02_missing_property_type", lambda df: _has_reason(df, "missing_property_type")),
    ("03_missing_description", lambda df: _has_reason(df, "missing_description")),
    ("04_high_price_review", lambda df: _has_reason(df, "high_price_review")),
    ("05_anomaly_detected", lambda df: _has_reason(df, "anomaly_detected")),
    ("06_large_dedup_cluster", lambda df: _has_reason(df, "large_dedup_cluster")),
    ("07_missing_primary_image", lambda df: _has_reason(df, "missing_primary_image")),
    ("08_missing_unit_details_only", lambda df: _has_reason(df, "missing_unit_details") & ~_has_other_reason(df, "missing_unit_details")),
]

CATEGORY_DESCRIPTIONS = {
    "01_blocking_exclusions": "Highest priority. These rows are currently excluded from the curated unified_rental output.",
    "02_missing_property_type": "Rows missing property type. Usually fast, high-value fixes if the listing makes the type obvious.",
    "03_missing_description": "Rows missing description text. Often parsing issues or low-signal listings.",
    "04_high_price_review": "Rows with unusually high prices that should be checked for parsing errors or genuinely premium listings.",
    "05_anomaly_detected": "Rows that look statistically unusual and may need a quick sanity check.",
    "06_large_dedup_cluster": "Rows inside larger dedupe groups where over-merging is more likely.",
    "07_missing_primary_image": "Rows missing a primary image URL.",
    "08_missing_unit_details_only": "Lower-priority rows that only lack structured unit details.",
}

REVIEW_COLUMNS = [
    "source_uid",
    "lineage_id",
    "source",
    "url",
    "review_reasons",
    "exclude_from_unified_rental",
    "price_monthly",
    "property_type",
    "beds",
    "bathrooms",
    "sqft",
    "primary_image",
    "full_address",
    "description_preview",
]

APPROVAL_TEMPLATE_COLUMNS = [
    "source_uid",
    "lineage_id",
    "source",
    "url",
    "review_reasons",
    "proposed_action",
    *OVERRIDE_FIELDS,
    "approved_by",
    "approved_at",
    "notes",
]


def _has_reason(df: pd.DataFrame, reason: str) -> pd.Series:
    pattern = rf"(?:^|\|){reason}(?:$|\|)"
    return df["review_reasons"].fillna("").astype(str).str.contains(pattern, regex=True)


def _has_other_reason(df: pd.DataFrame, excluded_reason: str) -> pd.Series:
    def check(value):
        reasons = [part for part in str(value).split("|") if part]
        return any(reason != excluded_reason for reason in reasons)

    return df["review_reasons"].fillna("").apply(check)


def _description_preview(value, length=220):
    if pd.isna(value):
        return ""
    text = str(value).strip().replace("\n", " ")
    return text if len(text) <= length else text[: length - 1] + "..."


def parse_args():
    parser = argparse.ArgumentParser(description="Split manual_review_queue.csv into human-review workbooks.")
    parser.add_argument("--queue-csv", required=True, help="Path to manual_review_queue.csv")
    parser.add_argument("--output-dir", required=True, help="Directory for split review files")
    return parser.parse_args()


def build_review_summary(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for name, selector in PRIORITY_CATEGORIES:
        subset = df[selector(df)].copy()
        rows.append(
            {
                "category": name,
                "row_count": int(len(subset)),
                "description": CATEGORY_DESCRIPTIONS.get(name, ""),
            }
        )
    return pd.DataFrame(rows)


def make_review_file(df: pd.DataFrame, path: Path):
    review_df = df.copy()
    review_df["description_preview"] = review_df.get("description", "").apply(_description_preview)
    for column in REVIEW_COLUMNS:
        if column not in review_df.columns:
            review_df[column] = None
    review_df[REVIEW_COLUMNS].to_csv(path, index=False)


def make_approval_template(df: pd.DataFrame, path: Path):
    template = pd.DataFrame(columns=APPROVAL_TEMPLATE_COLUMNS)
    if not df.empty:
        for column in ["source_uid", "lineage_id", "source", "url", "review_reasons"]:
            if column in df.columns:
                template[column] = df[column]
    for column in APPROVAL_TEMPLATE_COLUMNS:
        if column not in template.columns:
            template[column] = None
    template[APPROVAL_TEMPLATE_COLUMNS].to_csv(path, index=False)


def main():
    args = parse_args()
    queue_path = Path(args.queue_csv)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    review_dir = output_dir / "review_files"
    approved_dir = output_dir / "approved_templates"
    review_dir.mkdir(parents=True, exist_ok=True)
    approved_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(queue_path)
    if "exclude_from_unified_rental" not in df.columns:
        df["exclude_from_unified_rental"] = False

    summary = build_review_summary(df)
    summary.to_csv(output_dir / "00_review_summary.csv", index=False)

    for name, selector in PRIORITY_CATEGORIES:
        subset = df[selector(df)].copy()
        subset = subset.sort_values(
            by=["exclude_from_unified_rental", "source", "price_monthly"],
            ascending=[False, True, False],
            na_position="last",
        )
        make_review_file(subset, review_dir / f"{name}.csv")
        make_approval_template(subset, approved_dir / f"{name}_approved_fill.csv")

    make_approval_template(df.iloc[0:0].copy(), approved_dir / "00_master_approved_overrides_blank.csv")

    readme_lines = [
        "# Manual Review Workspace",
        "",
        "This folder splits the large manual_review_queue.csv into smaller review batches.",
        "",
        "Files:",
        "- 00_review_summary.csv: category counts and what each category means",
        "- review_files/: the category-specific files you should review",
        "- approved_templates/: empty override templates for you to fill in",
        "",
        "Work these review files in order:",
        "1. review_files/01_blocking_exclusions.csv",
        "2. review_files/02_missing_property_type.csv",
        "3. review_files/03_missing_description.csv",
        "4. review_files/04_high_price_review.csv",
        "5. review_files/05_anomaly_detected.csv",
        "",
        "How to use the approved_templates files:",
        "- each category has a matching *_approved_fill.csv file",
        "- fill only the override fields you want to change",
        "- leave override cells blank if no change is needed",
        "- use approved_by / approved_at / notes for audit context",
        "- 00_master_approved_overrides_blank.csv is a fully blank master template if you prefer one file",
        "",
        "Supported override fields:",
        f"- {', '.join(OVERRIDE_FIELDS)}",
        "",
        "This workspace is generated from manual_review_queue.csv for readability.",
        "The actual pipeline state file remains state/approved_overrides.csv.",
    ]
    (output_dir / "README.md").write_text("\n".join(readme_lines), encoding="utf-8")


if __name__ == "__main__":
    main()
