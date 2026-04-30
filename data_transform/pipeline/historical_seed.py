import json
import re
from pathlib import Path

import pandas as pd

from data_transform.config import BUCKET_NAME, CREDENTIALS_PATH, HISTORICAL_BOOTSTRAP_PREFIX
from data_transform.pipeline.state_management import REGISTRY_COLUMNS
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
from data_transform.pipeline.step_5_lineage import add_source_identity, compute_lineage, ensure_metadata_dict
from helpers.gcp_utils import GCSHelper


RAW_DOWNLOAD_CANDIDATES = {
    "raw_craigslist_all_rentals.csv": [
        "raw/craigslist/all_rentals.csv",
        "raw/craigslist/craigslist_rentals.csv",
    ],
    "raw_airbnb_all_rentals.csv": [
        "raw/airbnb/all_rentals.csv",
        "raw/airbnb/airbnb_all_rentals.csv",
    ],
    "raw_kijiji_all_rentals.csv": [
        "raw/kijiji/all_rentals.csv",
    ],
    "raw_PadMapper_all_rentals.csv": [
        "raw/PadMapper/all_rentals.csv",
    ],
    "raw_rew_all_rentals.csv": [
        "raw/rew/rew_rentals.csv",
        "raw/rew/rew_all_rentals.csv",
        "raw/rew/all_rentals.csv",
    ],
    "raw_trovit_all_rentals.csv": [
        "raw/trovit/all_rentals.csv",
    ],
}

HISTORICAL_DOWNLOADS = {
    "raw_craigslist_all_rentals.csv": f"{HISTORICAL_BOOTSTRAP_PREFIX}/craigslist_historical.csv",
    "raw_kijiji_all_rentals.csv": f"{HISTORICAL_BOOTSTRAP_PREFIX}/kijiji_historical.csv",
    "raw_PadMapper_all_rentals.csv": f"{HISTORICAL_BOOTSTRAP_PREFIX}/PadMapper_historical.csv",
    "raw_rew_all_rentals.csv": f"{HISTORICAL_BOOTSTRAP_PREFIX}/rew_historical.csv",
    "raw_trovit_all_rentals.csv": f"{HISTORICAL_BOOTSTRAP_PREFIX}/trovit_historical.csv",
}

HISTORICAL_SOURCE_SPECS = {
    "craigslist": {
        "file_name": "raw_craigslist_all_rentals.csv",
        "url_columns": ["url", "source_url"],
        "date_columns": ["updated", "posted"],
        "price_columns": ["price"],
    },
    "kijiji": {
        "file_name": "raw_kijiji_all_rentals.csv",
        "url_columns": ["source_url", "url"],
        "date_columns": ["script_updated_date", "date_posted"],
        "price_columns": ["price"],
    },
    "padmapper": {
        "file_name": "raw_PadMapper_all_rentals.csv",
        "url_columns": ["listing_url", "url"],
        "date_columns": ["date_posted", "date"],
        "price_columns": ["price"],
    },
    "rew": {
        "file_name": "raw_rew_all_rentals.csv",
        "url_columns": ["url", "listing_url"],
        "date_columns": ["scraped_at", "date_posted"],
        "price_columns": ["price"],
    },
    "trovit": {
        "file_name": "raw_trovit_all_rentals.csv",
        "url_columns": ["listing_url", "url"],
        "date_columns": ["date_posted"],
        "price_columns": ["price"],
    },
}


def _dedupe_latest(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df

    result = df.copy()
    if "last_updated" in result.columns:
        result["last_updated"] = pd.to_datetime(result["last_updated"], errors="coerce")
        result = result.sort_values("last_updated", ascending=False, na_position="last")
    return result.drop_duplicates(subset="url", keep="first")


def _dedupe_latest_source_uid(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or "source_uid" not in df.columns:
        return df

    result = df.copy()
    if "last_updated" in result.columns:
        result["last_updated"] = pd.to_datetime(result["last_updated"], errors="coerce")
        result = result.sort_values("last_updated", ascending=False, na_position="last")
    return result.drop_duplicates(subset="source_uid", keep="first")


def download_blob_candidates(target_dir: Path, blob_candidates, credentials_path=CREDENTIALS_PATH):
    target_dir.mkdir(parents=True, exist_ok=True)
    gcs = GCSHelper(credentials_path=credentials_path)
    downloaded = {}

    for local_name, candidates in blob_candidates.items():
        destination = target_dir / local_name
        if isinstance(candidates, str):
            candidates = [candidates]

        last_error = None
        for blob_name in candidates:
            try:
                gcs.download_file(
                    bucket_name=BUCKET_NAME,
                    source_blob_name=blob_name,
                    destination_file_name=str(destination),
                )
                downloaded[local_name] = blob_name
                last_error = None
                break
            except Exception as error:
                last_error = error

        if last_error is not None:
            print(f"[WARN] Could not download {local_name}: {last_error}")

    return downloaded


def download_current_raw_sources(target_dir: Path, credentials_path=CREDENTIALS_PATH):
    return download_blob_candidates(target_dir, RAW_DOWNLOAD_CANDIDATES, credentials_path=credentials_path)


def download_historical_flat_sources(target_dir: Path, credentials_path=CREDENTIALS_PATH):
    return download_blob_candidates(target_dir, HISTORICAL_DOWNLOADS, credentials_path=credentials_path)


def build_current_active_rows(raw_dir: Path) -> pd.DataFrame:
    cl_raw, kj_raw, tr_raw, rew_raw, pm_raw, bnb_raw = load_raw_sources(path=str(raw_dir))
    dfs = [cl_raw, kj_raw, rew_raw, tr_raw, pm_raw, bnb_raw]
    dfs = [normalize_url(df) for df in dfs]
    dfs = [generate_hash(df, "url") for df in dfs]

    df_master_core = _dedupe_latest(fill_last_updated(build_core_table(*dfs)))
    df_master_location = _dedupe_latest(fill_last_updated(build_location_table(dfs)))
    df_master_metadata = _dedupe_latest(fill_last_updated(build_metadata_table(dfs)))
    df_airbnb_meta = _dedupe_latest(fill_last_updated(build_airbnb_extra_table(bnb_raw)))

    unified = merge_all_tables(["url"], [df_master_core, df_master_location, df_master_metadata, df_airbnb_meta]).reset_index(
        drop=True
    )
    unified["description"] = unified["raw_metadata"].apply(lambda metadata: ensure_metadata_dict(metadata).get("description"))
    unified["manual_review"] = unified.get("manual_review", False).fillna(False)
    unified = add_source_identity(unified)
    unified = extract_regex_features(unified)

    unified = unified[pd.to_numeric(unified["price_monthly"], errors="coerce") > 0].copy()
    unified = unified[pd.to_numeric(unified["price_monthly"], errors="coerce") <= 20000].copy()
    unified = unified[unified["url"].notna()].copy()
    unified = unified[
        ~(
            unified["source"].astype(str).str.contains("kijiji", case=False, na=False)
            & unified["property_type"].astype(str).str.contains("commercial office space", case=False, na=False)
        )
    ].copy()
    unified = _dedupe_latest_source_uid(unified)
    return unified.reset_index(drop=True)


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()
    result.columns = (
        result.columns.astype(str)
        .str.lower()
        .str.strip()
        .str.replace(" ", "_")
    )
    return result


def _first_non_null_frame_value(df: pd.DataFrame, columns) -> pd.Series:
    result = pd.Series([None] * len(df), index=df.index, dtype="object")
    for column in columns:
        if column not in df.columns:
            continue
        values = df[column]
        mask = result.isna() & values.notna() & (values.astype(str).str.strip() != "")
        result.loc[mask] = values.loc[mask]
    return result


def _extract_observed_at(df: pd.DataFrame, columns) -> pd.Series:
    result = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
    for column in columns:
        if column not in df.columns:
            continue
        parsed = pd.to_datetime(df[column], errors="coerce", utc=True)
        parsed = parsed.dt.tz_localize(None).dt.normalize()
        result = result.fillna(parsed)
    return result


def _clean_price_series(df: pd.DataFrame, columns) -> pd.Series:
    raw = _first_non_null_frame_value(df, columns)
    extracted = raw.astype(str).str.extract(r"([\d,.]+)")[0]
    extracted = extracted.str.replace(",", "", regex=False)
    return pd.to_numeric(extracted, errors="coerce")


def load_historical_observations(historical_dir: Path) -> pd.DataFrame:
    observation_frames = []

    for source, spec in HISTORICAL_SOURCE_SPECS.items():
        path = historical_dir / spec["file_name"]
        if not path.exists():
            print(f"[WARN] Missing historical file: {path}")
            continue

        df = _normalize_columns(pd.read_csv(path))
        url_series = _first_non_null_frame_value(df, spec["url_columns"])
        observed_at = _extract_observed_at(df, spec["date_columns"])
        price_monthly = _clean_price_series(df, spec["price_columns"])

        standardized = pd.DataFrame(
            {
                "source": source,
                "platform": source,
                "url": url_series,
                "price_monthly": price_monthly,
                "observed_at": observed_at,
                "raw_metadata": [
                    {
                        "source_file": spec["file_name"],
                        "original_row": {
                            str(key): (None if pd.isna(value) else value)
                            for key, value in row.items()
                        },
                    }
                    for row in df.to_dict(orient="records")
                ],
            }
        )
        standardized = standardized[standardized["url"].notna()].copy()
        standardized = add_source_identity(standardized)
        standardized["observed_at"] = pd.to_datetime(standardized["observed_at"], errors="coerce")
        observation_frames.append(
            standardized[["source", "platform", "url", "source_uid", "price_monthly", "observed_at"]]
        )

    if not observation_frames:
        return pd.DataFrame(columns=["source", "platform", "url", "source_uid", "price_monthly", "observed_at"])

    observations = pd.concat(observation_frames, ignore_index=True)
    observations = observations.dropna(subset=["source_uid", "observed_at"]).copy()
    observations = observations.sort_values(["source_uid", "observed_at", "price_monthly"]).reset_index(drop=True)
    return observations


def _latest_price_summary(history: pd.DataFrame):
    prices = history.dropna(subset=["price_monthly"]).sort_values("observed_at")
    if prices.empty:
        return None, None, pd.NaT, False

    latest = prices.iloc[-1]
    latest_price = latest["price_monthly"]
    previous_distinct = None
    change_at = pd.NaT

    for _, row in prices.iloc[:-1][::-1].iterrows():
        if float(row["price_monthly"]) != float(latest_price):
            previous_distinct = row["price_monthly"]
            change_at = latest["observed_at"]
            break

    price_dropped = (
        previous_distinct is not None
        and pd.notna(previous_distinct)
        and pd.notna(latest_price)
        and float(latest_price) < float(previous_distinct)
    )
    return latest_price, previous_distinct, change_at, bool(price_dropped)


def summarize_historical_observations(observations: pd.DataFrame) -> pd.DataFrame:
    if observations.empty:
        return pd.DataFrame(
            columns=[
                "source_uid",
                "first_seen_at",
                "last_seen_at",
                "latest_price_monthly",
                "previous_price_monthly",
                "price_changed_at",
                "price_dropped",
                "observation_count",
            ]
        )

    summaries = []
    for source_uid, group in observations.groupby("source_uid", sort=False):
        latest_price, previous_price, changed_at, price_dropped = _latest_price_summary(group)
        summaries.append(
            {
                "source_uid": source_uid,
                "first_seen_at": group["observed_at"].min(),
                "last_seen_at": group["observed_at"].max(),
                "latest_price_monthly": latest_price,
                "previous_price_monthly": previous_price,
                "price_changed_at": changed_at,
                "price_dropped": price_dropped,
                "observation_count": int(len(group)),
            }
        )

    return pd.DataFrame(summaries)


def seed_registry_from_history(
    current_active_df: pd.DataFrame,
    historical_observations: pd.DataFrame,
    run_timestamp,
):
    current = current_active_df.copy()
    run_timestamp = pd.Timestamp(run_timestamp).normalize()

    if current.empty:
        return pd.DataFrame(columns=REGISTRY_COLUMNS), {
            "current_active_source_rows": 0,
            "historical_match_count": 0,
            "lineage_match_count": 0,
            "seeded_row_count": 0,
        }

    historical_summary = summarize_historical_observations(historical_observations)
    current = current.merge(historical_summary, on="source_uid", how="left")

    lineage_history = {}
    if not historical_observations.empty:
        for lineage_id, group in current.groupby("lineage_id", dropna=False):
            source_uids = group["source_uid"].tolist()
            lineage_observations = historical_observations[historical_observations["source_uid"].isin(source_uids)].copy()
            if lineage_observations.empty:
                continue

            latest_price, previous_price, changed_at, price_dropped = _latest_price_summary(lineage_observations)
            lineage_history[lineage_id] = {
                "first_seen_at": lineage_observations["observed_at"].min(),
                "last_seen_at": lineage_observations["observed_at"].max(),
                "latest_price_monthly": latest_price,
                "previous_price_monthly": previous_price,
                "price_changed_at": changed_at,
                "price_dropped": price_dropped,
            }

    registry_rows = []
    exact_match_count = 0
    lineage_match_count = 0

    for _, row in current.iterrows():
        lineage_id = row["lineage_id"]
        history = lineage_history.get(lineage_id, {})

        exact_first_seen = row.get("first_seen_at")
        first_seen = exact_first_seen if pd.notna(exact_first_seen) else history.get("first_seen_at", run_timestamp)
        last_seen = history.get("last_seen_at", row.get("last_seen_at", run_timestamp))
        historical_price = history.get("latest_price_monthly")
        seeded_price = historical_price if pd.notna(historical_price) else row.get("price_monthly")

        if pd.notna(row.get("first_seen_at")):
            exact_match_count += 1
        elif history:
            lineage_match_count += 1

        registry_rows.append(
            {
                "source_uid": row["source_uid"],
                "lineage_id": lineage_id,
                "lineage_signature": row.get("lineage_signature"),
                "source": row.get("source"),
                "platform": row.get("platform"),
                "url": row.get("url"),
                "price_monthly": seeded_price,
                "previous_price_monthly": history.get("previous_price_monthly"),
                "price_changed_at": history.get("price_changed_at"),
                "price_dropped": bool(history.get("price_dropped", False)),
                "full_address": row.get("full_address"),
                "latitude": row.get("latitude"),
                "longitude": row.get("longitude"),
                "description_fingerprint": row.get("description_fingerprint"),
                "first_seen_at": _normalize_timestamp_or_fallback(first_seen, run_timestamp),
                "last_seen_at": _normalize_timestamp_or_fallback(last_seen, run_timestamp),
                "expired_at": pd.NaT,
                "status": "active",
            }
        )

    registry = pd.DataFrame(registry_rows, columns=REGISTRY_COLUMNS)
    report = {
        "current_active_source_rows": int(len(current)),
        "historical_observation_rows": int(len(historical_observations)),
        "historical_match_count": int(exact_match_count),
        "lineage_match_count": int(lineage_match_count),
        "seeded_row_count": int(len(registry)),
    }
    return registry, report


def validate_seed_registry(registry_df: pd.DataFrame, current_active_df: pd.DataFrame, run_timestamp):
    run_timestamp = pd.Timestamp(run_timestamp).normalize()
    registry = registry_df.copy()
    current_active = current_active_df.copy()

    failures = []
    if registry["source_uid"].duplicated().any():
        failures.append("duplicate source_uid values in seed registry")

    current_source_uids = set(current_active["source_uid"].tolist())
    registry_source_uids = set(registry["source_uid"].tolist())
    missing = sorted(current_source_uids - registry_source_uids)
    extra = sorted(registry_source_uids - current_source_uids)
    if missing:
        failures.append(f"missing source_uid values in seed registry: {missing[:10]}")
    if extra:
        failures.append(f"unexpected source_uid values in seed registry: {extra[:10]}")

    invalid_status = registry[registry["status"] != "active"]
    if not invalid_status.empty:
        failures.append("seed registry contains non-active rows")

    first_seen = pd.to_datetime(registry["first_seen_at"], errors="coerce")
    last_seen = pd.to_datetime(registry["last_seen_at"], errors="coerce")
    if (first_seen.isna()).any():
        failures.append("seed registry contains null first_seen_at values")
    if (last_seen.isna()).any():
        failures.append("seed registry contains null last_seen_at values")
    if ((first_seen > run_timestamp).fillna(False)).any():
        failures.append("seed registry contains first_seen_at after run date")
    if ((last_seen > run_timestamp).fillna(False)).any():
        failures.append("seed registry contains last_seen_at after run date")
    if ((first_seen > last_seen).fillna(False)).any():
        failures.append("seed registry contains first_seen_at after last_seen_at")

    report = {
        "seeded_row_count": int(len(registry)),
        "current_active_source_rows": int(len(current_active)),
        "missing_source_uid_count": int(len(missing)),
        "extra_source_uid_count": int(len(extra)),
        "duplicate_source_uid_count": int(registry["source_uid"].duplicated().sum()),
        "non_active_status_count": int(len(invalid_status)),
        "is_valid": not failures,
        "failures": failures,
    }

    if failures:
        raise ValueError("; ".join(failures))

    return report


def write_json_report(payload, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str, sort_keys=True), encoding="utf-8")


def _normalize_timestamp_or_fallback(value, fallback):
    timestamp = pd.to_datetime(value, errors="coerce")
    if pd.isna(timestamp):
        timestamp = pd.Timestamp(fallback)
    return pd.Timestamp(timestamp).normalize()


def prepare_seed_registry(raw_dir: Path, historical_dir: Path, run_timestamp):
    current_active = build_current_active_rows(raw_dir)
    current_active = compute_lineage(current_active, pd.DataFrame(columns=REGISTRY_COLUMNS))
    historical_observations = load_historical_observations(historical_dir)
    registry_df, seed_report = seed_registry_from_history(current_active, historical_observations, run_timestamp)
    validation_report = validate_seed_registry(registry_df, current_active, run_timestamp)
    merged_report = {**seed_report, **validation_report}
    return current_active, registry_df, historical_observations, merged_report
