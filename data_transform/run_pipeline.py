"""Stateful ETL entrypoint for the rental listing pipeline.

Run with:
    python -m data_transform.run_pipeline --help
"""

import argparse
import json
import subprocess
from pathlib import Path

import pandas as pd

from data_transform.config import (
    BUCKET_NAME,
    CREDENTIALS_PATH,
    HISTORICAL_UNIFIED_RUNS_PREFIX,
    LAST_RUN_APPROVED_OVERRIDES_SNAPSHOT_BLOB,
    LAST_RUN_AUDIT_ANOMALIES_BLOB,
    LAST_RUN_LOG_BLOB,
    LAST_RUN_MANUAL_QUEUE_BLOB,
    LAST_RUN_QUALITY_FLAGS_BLOB,
    LAST_RUN_REVIEW_DECISIONS_BLOB,
    LAST_RUN_REVIEW_SUMMARY_BLOB,
    LAST_RUN_VALIDATION_BLOB,
    OUT_PATH,
    RAW_PATH,
    STATE_PATH,
    TEST_OUT_PATH,
    TEST_RAW_PATH,
    TEST_STATE_PATH,
    TOMBSTONES_OUTPUT_BLOB,
    UNIFIED_OUTPUT_BLOB,
    UNIFIED_RENTAL_DB_BLOB,
    UNIFIED_RENTAL_OUTPUT_BLOB,
    UNIFIED_RENTAL_TOMBSTONES_BLOB,
)
from data_transform.pipeline.serving_db import build_curated_unified_rental, export_listing_db
from data_transform.pipeline.schema_validation import FINAL_COLUMNS, build_validation_report, validate_final_outputs
from data_transform.pipeline.final_quality import apply_quality_review_rules, normalize_review_buckets
from data_transform.pipeline.state_management import (
    ensure_approved_overrides_file,
    download_state,
    load_approved_overrides,
    load_expired_rentals,
    load_listing_registry,
    save_expired_rentals,
    save_listing_registry,
    upload_ai_cache,
    upload_judge_cache,
    upload_state,
)
from data_transform.pipeline.step_1_unify import (
    build_airbnb_extra_table,
    build_core_table,
    build_location_table,
    build_metadata_table,
    fill_last_updated,
    generate_hash,
    load_raw_sources,
    merge_all_tables,
    normalize_url,
)
from data_transform.pipeline.step_2_regex import extract_regex_features
from data_transform.pipeline.step_3_filter import batch_geocode
from data_transform.pipeline.step_4_ai_extract import apply_ai_enrichment
from data_transform.pipeline.step_4b_ai_judge import apply_ai_judge
from data_transform.pipeline.step_4_anomaly_detection import detect_anomalies
from data_transform.pipeline.step_5_lineage import (
    OVERRIDE_FIELDS,
    add_proximity_features,
    add_source_identity,
    apply_approved_overrides,
    compute_lineage,
    deduplicate_lineage_groups,
    ensure_metadata_dict,
    serialize_metadata,
    update_registry_and_emit_outputs,
)
from helpers.gcp_utils import GCSHelper


def parse_args():
    parser = argparse.ArgumentParser(description="Rental listing ETL pipeline")
    parser.add_argument("--raw-path", default=str(RAW_PATH), help="Directory containing raw source CSVs.")
    parser.add_argument("--out-path", default=str(OUT_PATH), help="Directory for transformed outputs.")
    parser.add_argument("--state-path", default=str(STATE_PATH), help="Directory for transform state files.")
    parser.add_argument(
        "--use-test-data",
        action="store_true",
        help="Read raw fixtures from data_transform/test and write outputs to data_transform/test/filtered.",
    )
    parser.add_argument("--geocode", action="store_true", help="Fill missing coordinates with geopy.")
    parser.add_argument("--ai_provider", choices=["gemini"], default=None)
    parser.add_argument(
        "--ai-cache-only",
        action="store_true",
        help="Reuse AI cache only and do not call Gemini for uncached extraction candidates.",
    )
    parser.add_argument("--api_key", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--ai-batch-size", type=int, default=8)
    parser.add_argument("--judge-provider", choices=["gemini", "openai"], default=None)
    parser.add_argument(
        "--judge-cache-only",
        action="store_true",
        help="Reuse judge cache only and do not call provider for uncached judge rows.",
    )
    parser.add_argument("--judge-api-key", default=None)
    parser.add_argument("--judge-model", default=None)
    parser.add_argument("--judge-batch-size", type=int, default=8)
    parser.add_argument("--download-state", action="store_true", help="Download transform state from GCS first.")
    parser.add_argument("--upload-state", action="store_true", help="Upload transform state to GCS at the end.")
    parser.add_argument("--upload-outputs", action="store_true", help="Upload unified.csv and tombstones.csv to GCS.")
    parser.add_argument(
        "--build-vector-index",
        action="store_true",
        help="After ETL finishes, rebuild the backend local vector index from unified_rental.csv and tombstones.csv.",
    )
    parser.add_argument(
        "--vector-backend-dir",
        default=str(Path(__file__).resolve().parents[1] / "web" / "backend"),
        help="Backend directory that contains scripts/build-vector-index.js.",
    )
    parser.add_argument(
        "--vector-index-dir",
        default=None,
        help="Optional override for the output directory written by scripts/build-vector-index.js.",
    )
    parser.add_argument(
        "--require-review-approval",
        action="store_true",
        help="Stop after writing manual_review_queue.csv when manual review rows exist.",
    )
    parser.add_argument(
        "--approve-review",
        action="store_true",
        help="Confirm that manual review has been completed and allow upload to proceed.",
    )
    parser.add_argument("--credentials-path", default=CREDENTIALS_PATH)
    return parser.parse_args()


def resolve_paths(args):
    output_dir = Path(args.out_path)
    state_dir = Path(args.state_path)

    if args.use_test_data:
        if args.out_path == str(OUT_PATH):
            output_dir = TEST_OUT_PATH
        if args.state_path == str(STATE_PATH):
            state_dir = TEST_STATE_PATH
        return TEST_RAW_PATH, output_dir, state_dir

    raw_path = Path(args.raw_path)
    if raw_path.exists():
        return raw_path, output_dir, state_dir

    print(f"[WARN] Raw path not found: {raw_path}. Falling back to test fixtures in {TEST_RAW_PATH}.")
    if args.out_path == str(OUT_PATH):
        output_dir = TEST_OUT_PATH
    if args.state_path == str(STATE_PATH):
        state_dir = TEST_STATE_PATH
    return TEST_RAW_PATH, output_dir, state_dir


def dedupe_latest(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df

    result = df.copy()
    if "last_updated" in result.columns:
        result["last_updated"] = pd.to_datetime(result["last_updated"], errors="coerce")
        result = result.sort_values("last_updated", ascending=False, na_position="last")
    return result.drop_duplicates(subset="url", keep="first")


def dedupe_latest_source_uid(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or "source_uid" not in df.columns:
        return df

    result = df.copy()
    if "last_updated" in result.columns:
        result["last_updated"] = pd.to_datetime(result["last_updated"], errors="coerce")
        result = result.sort_values("last_updated", ascending=False, na_position="last")
    return result.drop_duplicates(subset="source_uid", keep="first")


def save_csv(df: pd.DataFrame, path: Path):
    serializable = df.copy()
    for column in serializable.columns:
        if serializable[column].apply(lambda value: isinstance(value, dict)).astype(bool).any():
            serializable[column] = serializable[column].apply(serialize_metadata)
    path.parent.mkdir(parents=True, exist_ok=True)
    serializable.to_csv(path, index=False)


def _description_from_metadata(metadata):
    meta = ensure_metadata_dict(metadata)
    return meta.get("description")


def _clean_final_output(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()
    if "raw_metadata" in result.columns:
        result["raw_metadata"] = result["raw_metadata"].apply(serialize_metadata)
    return result


def _example_rows(df: pd.DataFrame, columns, limit=3):
    if df is None or df.empty:
        return []
    available = [column for column in columns if column in df.columns]
    if not available:
        return []
    sample = df[available].head(limit).copy()
    sample = sample.where(pd.notna(sample), None)
    return sample.to_dict(orient="records")


def _print_step_delta(step_name: str, removed_df: pd.DataFrame, columns):
    print(f"{step_name}: removed_rows={len(removed_df)}")
    examples = _example_rows(removed_df, columns)
    if examples:
        print(f"{step_name} examples: {json.dumps(examples, default=str, ensure_ascii=True)}")


def _load_prior_review_decisions(output_dir: Path) -> pd.DataFrame:
    path = output_dir / "manual_review" / "review_decisions.csv"
    expected = ["source_uid", "review_reasons", "proposed_action", "approved_by", "approved_at", "notes"]
    if not path.exists():
        return pd.DataFrame(columns=expected)
    df = pd.read_csv(path)
    for column in expected:
        if column not in df.columns:
            df[column] = None
    return df[expected]


def _reuse_prior_review_decisions(manual_review_queue: pd.DataFrame, prior_decisions: pd.DataFrame):
    if manual_review_queue.empty or prior_decisions.empty:
        return manual_review_queue, pd.DataFrame(columns=list(manual_review_queue.columns) + ["prior_proposed_action", "prior_approved_by", "prior_approved_at", "prior_notes"])

    decisions = prior_decisions.copy()
    decisions["review_reasons"] = decisions["review_reasons"].fillna("").astype(str)
    decisions["proposed_action"] = decisions["proposed_action"].fillna("").astype(str)
    decisions = decisions[decisions["proposed_action"] != ""].copy()
    if decisions.empty:
        return manual_review_queue, pd.DataFrame(columns=list(manual_review_queue.columns) + ["prior_proposed_action", "prior_approved_by", "prior_approved_at", "prior_notes"])

    decisions = decisions.drop_duplicates(["source_uid", "review_reasons"], keep="last").rename(
        columns={
            "proposed_action": "prior_proposed_action",
            "approved_by": "prior_approved_by",
            "approved_at": "prior_approved_at",
            "notes": "prior_notes",
        }
    )

    queue = manual_review_queue.copy()
    queue["review_reasons"] = queue["review_reasons"].fillna("").astype(str)
    merged = queue.merge(
        decisions,
        on=["source_uid", "review_reasons"],
        how="left",
    )
    reused = merged[merged["prior_proposed_action"].notna()].copy()
    remaining = merged[merged["prior_proposed_action"].isna()].copy()
    return remaining[manual_review_queue.columns], reused


def upload_outputs(output_dir: Path, state_dir: Path, credentials_path):
    gcs = GCSHelper(credentials_path=credentials_path)
    current_uploads = [
        ("unified.csv", UNIFIED_OUTPUT_BLOB),
        ("tombstones.csv", TOMBSTONES_OUTPUT_BLOB),
        ("unified_rental.csv", UNIFIED_RENTAL_OUTPUT_BLOB),
        ("tombstones.csv", UNIFIED_RENTAL_TOMBSTONES_BLOB),
        ("listings.sqlite", UNIFIED_RENTAL_DB_BLOB),
    ]
    for local_name, blob_name in current_uploads:
        local_path = output_dir / local_name
        if local_path.exists():
            gcs.upload_local_file(
                bucket_name=BUCKET_NAME,
                source_file_name=str(local_path),
                destination_blob_name=blob_name,
            )

    optional_uploads = [
        (output_dir / "validation_report.json", LAST_RUN_VALIDATION_BLOB),
        (output_dir / "quality_flags.csv", LAST_RUN_QUALITY_FLAGS_BLOB),
        (output_dir / "manual_review_queue.csv", LAST_RUN_MANUAL_QUEUE_BLOB),
        (output_dir / "audit_anomalies.csv", LAST_RUN_AUDIT_ANOMALIES_BLOB),
        (output_dir / "run.log", LAST_RUN_LOG_BLOB),
        (output_dir / "manual_review" / "review_decisions.csv", LAST_RUN_REVIEW_DECISIONS_BLOB),
        (output_dir / "manual_review" / "00_review_summary.csv", LAST_RUN_REVIEW_SUMMARY_BLOB),
        (state_dir / "approved_overrides.csv", LAST_RUN_APPROVED_OVERRIDES_SNAPSHOT_BLOB),
    ]
    for local_path, blob_name in optional_uploads:
        if local_path.exists():
            gcs.upload_local_file(
                bucket_name=BUCKET_NAME,
                source_file_name=str(local_path),
                destination_blob_name=blob_name,
            )

    snapshot_stamp = pd.Timestamp.utcnow().strftime("%Y%m%dT%H%M%SZ")
    historical_prefix = f"{HISTORICAL_UNIFIED_RUNS_PREFIX}/{snapshot_stamp}"
    historical_uploads = [
        (output_dir / "unified.csv", f"{historical_prefix}/unified.csv"),
        (output_dir / "tombstones.csv", f"{historical_prefix}/tombstones.csv"),
        (output_dir / "unified_rental.csv", f"{historical_prefix}/unified_rental/unified_rental.csv"),
        (output_dir / "tombstones.csv", f"{historical_prefix}/unified_rental/tombstones.csv"),
        (output_dir / "listings.sqlite", f"{historical_prefix}/unified_rental/listings.sqlite"),
        (output_dir / "validation_report.json", f"{historical_prefix}/validation_report.json"),
        (output_dir / "quality_flags.csv", f"{historical_prefix}/quality_flags.csv"),
        (output_dir / "manual_review_queue.csv", f"{historical_prefix}/manual_review_queue.csv"),
        (output_dir / "audit_anomalies.csv", f"{historical_prefix}/audit_anomalies.csv"),
        (output_dir / "run.log", f"{historical_prefix}/run.log"),
        (output_dir / "manual_review" / "review_decisions.csv", f"{historical_prefix}/review/review_decisions.csv"),
        (output_dir / "manual_review" / "00_review_summary.csv", f"{historical_prefix}/review/review_summary.csv"),
        (state_dir / "approved_overrides.csv", f"{historical_prefix}/review/approved_overrides_snapshot.csv"),
    ]
    for local_path, blob_name in historical_uploads:
        if local_path.exists():
            gcs.upload_local_file(
                bucket_name=BUCKET_NAME,
                source_file_name=str(local_path),
                destination_blob_name=blob_name,
            )


def write_review_prompt(output_dir: Path, state_dir: Path, review_df: pd.DataFrame):
    prompt_path = output_dir / "REVIEW_REQUIRED.txt"
    review_columns = [column for column in ["lineage_id", "source", "url", "review_reasons", "exclude_from_unified_rental"] if column in review_df.columns]
    lines = [
        "Manual review is required before this run can be approved for upload.",
        "",
        f"Rows requiring review: {len(review_df)}",
        f"Review queue: {output_dir / 'manual_review_queue.csv'}",
        f"Quality flags: {output_dir / 'quality_flags.csv'}",
        f"Approved overrides file: {state_dir / 'approved_overrides.csv'}",
        "",
        "Suggested flow:",
        "1. Review manual_review_queue.csv (human_fixable and pipeline_bug only).",
        "2. Use quality_flags.csv for optional audit_only spot checks.",
        "3. Copy confirmed corrections into approved_overrides.csv.",
        "4. Rerun the pipeline with --approve-review.",
    ]
    if review_columns:
        lines.extend(["", "Preview:"])
        preview = review_df[review_columns].head(10).to_csv(index=False)
        lines.append(preview)
    prompt_path.write_text("\n".join(lines), encoding="utf-8")
    return prompt_path


def build_vector_index(output_dir: Path, backend_dir: Path, index_dir: str | None = None):
    backend_dir = Path(backend_dir)
    script_path = backend_dir / "scripts" / "build-vector-index.js"
    if not script_path.exists():
        raise FileNotFoundError(f"Vector index builder not found: {script_path}")

    unified_path = output_dir / "unified_rental.csv"
    tombstone_path = output_dir / "tombstones.csv"
    if not unified_path.exists():
        raise FileNotFoundError(f"Missing curated ETL output for vector build: {unified_path}")
    if not tombstone_path.exists():
        raise FileNotFoundError(f"Missing tombstone output for vector build: {tombstone_path}")

    command = [
        "node",
        str(script_path),
        "--unified-uri",
        str(unified_path),
        "--tombstone-uri",
        str(tombstone_path),
    ]
    if index_dir:
        command.extend(["--index-dir", index_dir])

    print("Building backend vector index from fresh ETL outputs...")
    print(
        "Vector build inputs:",
        json.dumps(
            {
                "backend_dir": str(backend_dir),
                "unified_rental": str(unified_path),
                "tombstones": str(tombstone_path),
                "index_dir": index_dir,
            },
            ensure_ascii=True,
        ),
    )
    subprocess.run(command, cwd=str(backend_dir), check=True)


def main():
    args = parse_args()
    raw_path, output_dir, state_dir = resolve_paths(args)
    output_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)

    if args.download_state:
        print(f"Downloading transform state into: {state_dir}")
        download_state(state_dir, credentials_path=args.credentials_path)

    ensure_approved_overrides_file(state_dir, OVERRIDE_FIELDS)
    listing_registry = load_listing_registry(state_dir)
    expired_rentals = load_expired_rentals(state_dir)
    approved_overrides = load_approved_overrides(state_dir, OVERRIDE_FIELDS)
    prior_review_decisions = _load_prior_review_decisions(output_dir)

    print(f"Loading raw sources from: {raw_path}")
    cl_raw, kj_raw, tr_raw, rew_raw, pm_raw, bnb_raw = load_raw_sources(path=str(raw_path))
    print(f"Saving outputs to: {output_dir}")

    print("Step 1: Unifying dataset...")
    dfs = [cl_raw, kj_raw, rew_raw, tr_raw, pm_raw, bnb_raw]
    dfs = [normalize_url(df) for df in dfs]
    dfs = [generate_hash(df, "url") for df in dfs]

    df_master_core = build_core_table(*dfs)
    df_master_location = build_location_table(dfs)
    df_master_metadata = build_metadata_table(dfs)
    df_airbnb_meta = build_airbnb_extra_table(bnb_raw)

    df_master_core = dedupe_latest(fill_last_updated(df_master_core))
    df_master_location = dedupe_latest(fill_last_updated(df_master_location))
    df_master_metadata = dedupe_latest(fill_last_updated(df_master_metadata))
    df_airbnb_meta = dedupe_latest(fill_last_updated(df_airbnb_meta))

    tables = [df_master_core, df_master_location, df_master_metadata, df_airbnb_meta]
    df_master_unified = merge_all_tables(["url"], tables).reset_index(drop=True)
    df_master_unified["description"] = df_master_unified["raw_metadata"].apply(_description_from_metadata)
    df_master_unified["manual_review"] = df_master_unified.get("manual_review", False).fillna(False)
    df_master_unified = add_source_identity(df_master_unified)

    print("Final shape after unify:", df_master_unified.shape)
    save_csv(df_master_unified, output_dir / "Step_1_Unified.csv")

    print("Step 2: Running deterministic extraction...")
    df_master_unified = extract_regex_features(df_master_unified)
    save_csv(df_master_unified, output_dir / "Step_2_Regex.csv")

    print("Step 3: Filtering...")
    price_numeric = pd.to_numeric(df_master_unified["price_monthly"], errors="coerce")
    removed_nonpositive = df_master_unified[~(price_numeric > 0)].copy()
    df_master_unified = df_master_unified[price_numeric > 0].copy()
    _print_step_delta(
        "Step 3a nonpositive price filter",
        removed_nonpositive,
        ["source_uid", "source", "url", "price_monthly", "property_type"],
    )

    price_numeric = pd.to_numeric(df_master_unified["price_monthly"], errors="coerce")
    removed_over_cap = df_master_unified[~(price_numeric <= 20000)].copy()
    df_master_unified = df_master_unified[price_numeric <= 20000].copy()
    _print_step_delta(
        "Step 3b high price cap filter",
        removed_over_cap,
        ["source_uid", "source", "url", "price_monthly", "property_type"],
    )

    removed_missing_url = df_master_unified[df_master_unified["url"].isna()].copy()
    df_master_unified = df_master_unified[df_master_unified["url"].notna()].copy()
    _print_step_delta(
        "Step 3c missing URL filter",
        removed_missing_url,
        ["source_uid", "source", "url", "price_monthly", "property_type"],
    )

    commercial_mask = (
        df_master_unified["source"].astype(str).str.contains("kijiji", case=False, na=False)
        & df_master_unified["property_type"].astype(str).str.contains("commercial office space", case=False, na=False)
    )
    removed_commercial = df_master_unified[commercial_mask].copy()
    df_master_unified = df_master_unified[~commercial_mask].copy()
    _print_step_delta(
        "Step 3d kijiji commercial filter",
        removed_commercial,
        ["source_uid", "source", "url", "price_monthly", "property_type"],
    )

    if args.geocode:
        df_master_unified = batch_geocode(df_master_unified)

    pre_source_uid_count = len(df_master_unified)
    df_master_unified = dedupe_latest_source_uid(df_master_unified)
    print(f"Step 3e source_uid dedupe: removed_rows={pre_source_uid_count - len(df_master_unified)}")
    save_csv(df_master_unified, output_dir / "Step_3_Filter.csv")

    print("Step 4: Applying approved overrides before AI...")
    df_master_unified = apply_approved_overrides(df_master_unified, approved_overrides)

    if args.ai_provider == "gemini":
        print("Step 5: Running Gemini enrichment...")
        df_master_unified = apply_ai_enrichment(
            df_master_unified,
            provider=args.ai_provider,
            model=args.model,
            api_key=args.api_key,
            batch_size=args.ai_batch_size,
            cache_path=state_dir / "ai_cache.json",
            cache_only=args.ai_cache_only,
        )

        if args.upload_state:
            print("Step 5.5: Uploading AI cache snapshot...")
            upload_ai_cache(state_dir, credentials_path=args.credentials_path)

    print("Step 6: Reapplying approved overrides...")
    df_master_unified = apply_approved_overrides(df_master_unified, approved_overrides)
    save_csv(df_master_unified, output_dir / "Step_4_AI.csv")

    print("Step 7: Computing lineage and proximity features...")
    df_master_unified = compute_lineage(df_master_unified, listing_registry)
    df_master_unified = add_proximity_features(df_master_unified)

    print("Step 8: Deduplicating lineage groups...")
    lineage_group_sizes = df_master_unified.groupby("lineage_id").size().sort_values(ascending=False)
    duplicate_lineages = lineage_group_sizes[lineage_group_sizes > 1]
    deduped = deduplicate_lineage_groups(df_master_unified)
    print(
        "Step 8 summary:",
        f"pre_rows={len(df_master_unified)}",
        f"post_rows={len(deduped)}",
        f"rows_collapsed={len(df_master_unified) - len(deduped)}",
        f"duplicate_lineage_groups={len(duplicate_lineages)}",
    )
    if not duplicate_lineages.empty:
        example_lineage_id = duplicate_lineages.index[0]
        example_members = df_master_unified[df_master_unified["lineage_id"] == example_lineage_id].copy()
        print(
            "Step 8 example:",
            json.dumps(
                _example_rows(example_members, ["lineage_id", "source_uid", "source", "url", "price_monthly"], limit=5),
                default=str,
                ensure_ascii=True,
            ),
        )

    print("Step 9: Updating registry, expired listings, and tombstones...")
    current_run_time = pd.Timestamp.now().normalize()
    deduped, listing_registry_updated, expired_rentals_updated, tombstones_df = update_registry_and_emit_outputs(
        df_master_unified,
        deduped,
        listing_registry,
        expired_rentals,
        current_run_time,
    )

    print("Step 10: Detecting anomalies for audit...")
    anomaly_input = deduped.copy()
    _, df_anomalies = detect_anomalies(anomaly_input)

    final_unified = _clean_final_output(deduped)
    final_unified, quality_summary = apply_quality_review_rules(final_unified, df_anomalies)
    if args.judge_provider:
        print("Step 10.5: Running AI judge on ambiguous rows...")
        final_unified = apply_ai_judge(
            final_unified,
            provider=args.judge_provider,
            model=args.judge_model,
            api_key=args.judge_api_key,
            batch_size=args.judge_batch_size,
            cache_path=state_dir / "judge_cache.json",
            cache_only=args.judge_cache_only,
        )
        if args.upload_state:
            print("Step 10.6: Uploading judge cache snapshot...")
            upload_judge_cache(state_dir, credentials_path=args.credentials_path)

    final_unified = normalize_review_buckets(final_unified)

    quality_flags = final_unified[final_unified["review_bucket"] == "audit_only"].copy()
    manual_review_queue = final_unified[final_unified["review_bucket"].isin(["human_fixable", "pipeline_bug"])].copy()
    manual_review_queue["manual_review"] = True
    manual_review_queue, reused_review_decisions = _reuse_prior_review_decisions(manual_review_queue, prior_review_decisions)
    if not reused_review_decisions.empty:
        print(
            "Manual review reuse summary:",
            f"reused_rows={len(reused_review_decisions)}",
            f"remaining_rows={len(manual_review_queue)}",
        )
        print(
            "Manual review reuse examples:",
            json.dumps(
                _example_rows(
                    reused_review_decisions,
                    ["source_uid", "review_reasons", "prior_proposed_action", "prior_approved_by", "prior_approved_at"],
                ),
                default=str,
                ensure_ascii=True,
            ),
        )

    final_unified, tombstones_df = validate_final_outputs(final_unified, tombstones_df, manual_review_queue)
    validation_report = build_validation_report(final_unified, tombstones_df, manual_review_queue)
    final_unified_rental = build_curated_unified_rental(final_unified)

    save_listing_registry(listing_registry_updated, state_dir)
    save_expired_rentals(expired_rentals_updated, state_dir)

    save_csv(final_unified, output_dir / "unified.csv")
    save_csv(final_unified_rental, output_dir / "unified_rental.csv")
    save_csv(tombstones_df, output_dir / "tombstones.csv")
    save_csv(df_anomalies, output_dir / "audit_anomalies.csv")
    save_csv(quality_flags, output_dir / "quality_flags.csv")
    save_csv(manual_review_queue, output_dir / "manual_review_queue.csv")
    export_listing_db(final_unified_rental, output_dir / "listings.sqlite")
    if not reused_review_decisions.empty:
        save_csv(reused_review_decisions, output_dir / "manual_review" / "reused_review_decisions.csv")
    (output_dir / "validation_report.json").write_text(json.dumps(validation_report, indent=2), encoding="utf-8")

    review_gate_required = args.require_review_approval and len(manual_review_queue) > 0 and not args.approve_review
    if review_gate_required:
        prompt_path = write_review_prompt(output_dir, state_dir, manual_review_queue)
        print(f"Manual review required before upload. See: {prompt_path}")
        print("Rerun with --approve-review after checking manual_review_queue.csv and applying any overrides.")
        return

    if args.upload_outputs:
        print("Uploading transform outputs to GCS...")
        upload_outputs(output_dir, state_dir, credentials_path=args.credentials_path)

    if args.upload_state:
        print("Uploading transform state to GCS...")
        upload_state(state_dir, credentials_path=args.credentials_path)

    if args.build_vector_index:
        build_vector_index(
            output_dir=output_dir,
            backend_dir=Path(args.vector_backend_dir),
            index_dir=args.vector_index_dir,
        )

    print(f"Unified rows: {len(final_unified)}")
    print(f"Curated unified_rental rows: {len(final_unified_rental)}")
    print(f"Tombstones emitted: {len(tombstones_df)}")
    print(f"Anomalies detected (audit only): {len(df_anomalies)}")
    print(f"Quality flags rows: {len(quality_flags)}")
    print(f"Manual review rows: {len(manual_review_queue)}")
    print(f"Quality exclusions suggested for unified_rental: {quality_summary['quality_excluded_count']}")


if __name__ == "__main__":
    main()
