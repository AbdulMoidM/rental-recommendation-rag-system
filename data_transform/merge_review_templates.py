import argparse
from pathlib import Path
import sys

import pandas as pd

try:
    from data_transform.pipeline.state_management import ensure_approved_overrides_file, load_approved_overrides
    from data_transform.pipeline.step_5_lineage import OVERRIDE_FIELDS
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from data_transform.pipeline.state_management import ensure_approved_overrides_file, load_approved_overrides
    from data_transform.pipeline.step_5_lineage import OVERRIDE_FIELDS


REVIEW_KEY_COLUMNS = ["source_uid", "lineage_id", "source", "url", "review_reasons", "proposed_action", "approved_by", "approved_at", "notes"]


def parse_args():
    parser = argparse.ArgumentParser(description="Merge reviewed manual-review templates into approved overrides.")
    parser.add_argument("--templates-dir", required=True, help="Directory containing *_approved_fill.csv files")
    parser.add_argument("--state-dir", required=True, help="State directory containing approved_overrides.csv")
    parser.add_argument(
        "--review-decisions-out",
        default=None,
        help="Optional CSV path for preserving note-only review decisions",
    )
    return parser.parse_args()


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()
    keep = []
    seen = set()
    for column in result.columns:
        normalized = str(column).strip()
        if not normalized or normalized.startswith("Unnamed:"):
            continue
        if normalized in seen:
            continue
        keep.append(column)
        seen.add(normalized)
    result = result[keep].copy()
    result.columns = [str(column).strip() for column in result.columns]
    return result


def _nonempty_mask(df: pd.DataFrame, columns) -> pd.Series:
    if df.empty:
        return pd.Series(dtype=bool)
    present = [column for column in columns if column in df.columns]
    if not present:
        return pd.Series([False] * len(df), index=df.index)
    normalized = df[present].fillna("").astype(str).apply(lambda col: col.str.strip())
    return normalized.apply(lambda row: any(value != "" for value in row), axis=1)


def _load_template_rows(templates_dir: Path) -> pd.DataFrame:
    frames = []
    for path in sorted(templates_dir.glob("*_approved_fill.csv")):
        df = pd.read_csv(path)
        df = _normalize_columns(df)
        if df.empty:
            continue
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=[*REVIEW_KEY_COLUMNS, *OVERRIDE_FIELDS])
    combined = pd.concat(frames, ignore_index=True, sort=False)
    combined = _normalize_columns(combined)
    return combined


def main():
    args = parse_args()
    templates_dir = Path(args.templates_dir)
    state_dir = Path(args.state_dir)
    ensure_approved_overrides_file(state_dir, OVERRIDE_FIELDS)

    reviewed = _load_template_rows(templates_dir)
    if reviewed.empty:
        print("No reviewed template rows found.")
        return

    for column in [*REVIEW_KEY_COLUMNS, *OVERRIDE_FIELDS]:
        if column not in reviewed.columns:
            reviewed[column] = None

    reviewed = reviewed.drop_duplicates(subset=["source_uid"], keep="last")

    override_mask = _nonempty_mask(reviewed, OVERRIDE_FIELDS)
    decision_mask = _nonempty_mask(reviewed, ["proposed_action", "approved_by", "approved_at", "notes"])

    override_rows = reviewed.loc[override_mask, ["source_uid", *OVERRIDE_FIELDS, "approved_by", "approved_at", "notes"]].copy()
    decision_rows = reviewed.loc[decision_mask, [column for column in REVIEW_KEY_COLUMNS if column in reviewed.columns]].copy()

    existing = load_approved_overrides(state_dir, OVERRIDE_FIELDS)
    merged = pd.concat([existing, override_rows], ignore_index=True, sort=False)
    merged = merged.drop_duplicates(subset=["source_uid"], keep="last")
    merged.to_csv(state_dir / "approved_overrides.csv", index=False)

    if args.review_decisions_out:
        decision_path = Path(args.review_decisions_out)
        decision_path.parent.mkdir(parents=True, exist_ok=True)
        decision_rows.to_csv(decision_path, index=False)

    print(f"Reviewed rows loaded: {len(reviewed)}")
    print(f"Overrides merged: {len(override_rows)}")
    print(f"Review decisions saved: {len(decision_rows)}")
    print(f"Approved overrides path: {state_dir / 'approved_overrides.csv'}")


if __name__ == "__main__":
    main()
