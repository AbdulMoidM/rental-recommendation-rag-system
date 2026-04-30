import json
from pathlib import Path

import pandas as pd

from data_transform.config import (
    BUCKET_NAME,
    CREDENTIALS_PATH,
    STATE_AI_CACHE_BLOB,
    STATE_APPROVED_OVERRIDES_BLOB,
    STATE_EXPIRED_BLOB,
    STATE_JUDGE_CACHE_BLOB,
    STATE_REGISTRY_BLOB,
)
from helpers.gcp_utils import GCSHelper


REGISTRY_COLUMNS = [
    "source_uid",
    "lineage_id",
    "lineage_signature",
    "source",
    "platform",
    "url",
    "price_monthly",
    "previous_price_monthly",
    "price_changed_at",
    "price_dropped",
    "full_address",
    "latitude",
    "longitude",
    "description_fingerprint",
    "first_seen_at",
    "last_seen_at",
    "expired_at",
    "status",
]

EXPIRED_COLUMNS = [
    "source_uid",
    "lineage_id",
    "source",
    "platform",
    "url",
    "price_monthly",
    "expired_at",
    "reason",
]

OVERRIDE_AUDIT_COLUMNS = ["source_uid", "approved_by", "approved_at", "notes"]


def _read_parquet_or_empty(path: Path, columns):
    if path.exists():
        df = pd.read_parquet(path)
    else:
        df = pd.DataFrame(columns=columns)

    for column in columns:
        if column not in df.columns:
            df[column] = None
    return df[columns]


def _write_parquet(df: pd.DataFrame, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)


def load_listing_registry(state_dir: Path) -> pd.DataFrame:
    return _read_parquet_or_empty(state_dir / "listing_registry.parquet", REGISTRY_COLUMNS)


def save_listing_registry(df: pd.DataFrame, state_dir: Path):
    _write_parquet(df[REGISTRY_COLUMNS], state_dir / "listing_registry.parquet")


def load_expired_rentals(state_dir: Path) -> pd.DataFrame:
    return _read_parquet_or_empty(state_dir / "expired_rentals.parquet", EXPIRED_COLUMNS)


def save_expired_rentals(df: pd.DataFrame, state_dir: Path):
    _write_parquet(df[EXPIRED_COLUMNS], state_dir / "expired_rentals.parquet")


def load_approved_overrides(state_dir: Path, override_fields) -> pd.DataFrame:
    path = state_dir / "approved_overrides.csv"
    expected_columns = ["source_uid", *override_fields, *OVERRIDE_AUDIT_COLUMNS[1:]]

    if path.exists():
        df = pd.read_csv(path)
    else:
        df = pd.DataFrame(columns=expected_columns)

    for column in expected_columns:
        if column not in df.columns:
            df[column] = None

    return df[expected_columns]


def ensure_approved_overrides_file(state_dir: Path, override_fields):
    path = state_dir / "approved_overrides.csv"
    if path.exists():
        return
    state_dir.mkdir(parents=True, exist_ok=True)
    columns = ["source_uid", *override_fields, *OVERRIDE_AUDIT_COLUMNS[1:]]
    pd.DataFrame(columns=columns).to_csv(path, index=False)


def load_ai_cache(state_dir: Path):
    path = state_dir / "ai_cache.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_ai_cache(cache, state_dir: Path):
    path = state_dir / "ai_cache.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def load_judge_cache(state_dir: Path):
    path = state_dir / "judge_cache.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_judge_cache(cache, state_dir: Path):
    path = state_dir / "judge_cache.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def upload_state(state_dir: Path, credentials_path=CREDENTIALS_PATH):
    gcs = GCSHelper(credentials_path=credentials_path)
    uploads = [
        (state_dir / "listing_registry.parquet", STATE_REGISTRY_BLOB),
        (state_dir / "expired_rentals.parquet", STATE_EXPIRED_BLOB),
        (state_dir / "approved_overrides.csv", STATE_APPROVED_OVERRIDES_BLOB),
        (state_dir / "ai_cache.json", STATE_AI_CACHE_BLOB),
        (state_dir / "judge_cache.json", STATE_JUDGE_CACHE_BLOB),
    ]

    for local_path, blob_name in uploads:
        if local_path.exists():
            gcs.upload_local_file(
                bucket_name=BUCKET_NAME,
                source_file_name=str(local_path),
                destination_blob_name=blob_name,
            )


def upload_ai_cache(state_dir: Path, credentials_path=CREDENTIALS_PATH):
    path = state_dir / "ai_cache.json"
    if not path.exists():
        return

    gcs = GCSHelper(credentials_path=credentials_path)
    gcs.upload_local_file(
        bucket_name=BUCKET_NAME,
        source_file_name=str(path),
        destination_blob_name=STATE_AI_CACHE_BLOB,
    )


def upload_judge_cache(state_dir: Path, credentials_path=CREDENTIALS_PATH):
    path = state_dir / "judge_cache.json"
    if not path.exists():
        return

    gcs = GCSHelper(credentials_path=credentials_path)
    gcs.upload_local_file(
        bucket_name=BUCKET_NAME,
        source_file_name=str(path),
        destination_blob_name=STATE_JUDGE_CACHE_BLOB,
    )


def download_state(state_dir: Path, credentials_path=CREDENTIALS_PATH):
    state_dir.mkdir(parents=True, exist_ok=True)
    gcs = GCSHelper(credentials_path=credentials_path)
    downloads = [
        (STATE_REGISTRY_BLOB, state_dir / "listing_registry.parquet"),
        (STATE_EXPIRED_BLOB, state_dir / "expired_rentals.parquet"),
        (STATE_APPROVED_OVERRIDES_BLOB, state_dir / "approved_overrides.csv"),
        (STATE_AI_CACHE_BLOB, state_dir / "ai_cache.json"),
        (STATE_JUDGE_CACHE_BLOB, state_dir / "judge_cache.json"),
    ]

    for blob_name, destination in downloads:
        try:
            gcs.download_file(
                bucket_name=BUCKET_NAME,
                source_blob_name=blob_name,
                destination_file_name=str(destination),
            )
        except Exception as error:
            print(f"[WARN] Skipping missing state blob {blob_name}: {error}")
