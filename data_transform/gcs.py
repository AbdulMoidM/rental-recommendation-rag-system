import argparse
from pathlib import Path

from data_transform.config import (
    BUCKET_NAME,
    CREDENTIALS_PATH,
    OUT_PATH,
    RAW_PATH,
    STATE_AI_CACHE_BLOB,
    STATE_APPROVED_OVERRIDES_BLOB,
    STATE_EXPIRED_BLOB,
    STATE_REGISTRY_BLOB,
    TOMBSTONES_OUTPUT_BLOB,
    UNIFIED_OUTPUT_BLOB,
)
from helpers.gcp_utils import GCSHelper


DOWNLOADS = {
    "raw_craigslist_all_rentals.csv": "raw/craigslist/all_rentals.csv",
    "raw_airbnb_all_rentals.csv": "raw/airbnb/all_rentals.csv",
    "raw_kijiji_all_rentals.csv": "raw/kijiji/all_rentals.csv",
    "raw_PadMapper_all_rentals.csv": "raw/PadMapper/all_rentals.csv",
    "raw_rew_all_rentals.csv": "raw/rew/rew_rentals.csv",
    "raw_trovit_all_rentals.csv": "raw/trovit/all_rentals.csv",
}

STATE_DOWNLOADS = {
    "listing_registry.parquet": STATE_REGISTRY_BLOB,
    "expired_rentals.parquet": STATE_EXPIRED_BLOB,
    "approved_overrides.csv": STATE_APPROVED_OVERRIDES_BLOB,
    "ai_cache.json": STATE_AI_CACHE_BLOB,
}


def download(gcs: GCSHelper, raw_path: Path):
    raw_path.mkdir(parents=True, exist_ok=True)

    for local_name, blob_name in DOWNLOADS.items():
        local_file = raw_path / local_name
        print(f"Downloading {blob_name} -> {local_file}")
        gcs.download_file(
            bucket_name=BUCKET_NAME,
            source_blob_name=blob_name,
            destination_file_name=str(local_file),
        )


def upload(gcs: GCSHelper, out_path: Path):
    uploads = {
        "unified.csv": UNIFIED_OUTPUT_BLOB,
        "tombstones.csv": TOMBSTONES_OUTPUT_BLOB,
    }
    for local_name, blob_name in uploads.items():
        local_file = out_path / local_name
        if not local_file.exists():
            continue
        gcs.upload_local_file(
            bucket_name=BUCKET_NAME,
            source_file_name=str(local_file),
            destination_blob_name=blob_name,
        )
        print(f"Uploaded -> gs://{BUCKET_NAME}/{blob_name}")


def download_state(gcs: GCSHelper, state_path: Path):
    state_path.mkdir(parents=True, exist_ok=True)

    for local_name, blob_name in STATE_DOWNLOADS.items():
        local_file = state_path / local_name
        print(f"Downloading {blob_name} -> {local_file}")
        try:
            gcs.download_file(
                bucket_name=BUCKET_NAME,
                source_blob_name=blob_name,
                destination_file_name=str(local_file),
            )
        except Exception as error:
            print(f"[WARN] Skipping missing state blob {blob_name}: {error}")


def parse_args():
    parser = argparse.ArgumentParser(description="Download raw data from GCS or upload the unified output.")
    parser.add_argument("-d", "--download", action="store_true", help="Download raw source CSVs.")
    parser.add_argument("-u", "--upload", action="store_true", help="Upload unified.csv to GCS.")
    parser.add_argument("--download-state", action="store_true", help="Download transform state files.")
    parser.add_argument("--raw-path", default=str(RAW_PATH), help="Directory for downloaded raw CSVs.")
    parser.add_argument("--out-path", default=str(OUT_PATH), help="Directory that contains unified.csv.")
    parser.add_argument("--state-path", default=str(RAW_PATH.parent / 'state'), help="Directory for transform state files.")
    parser.add_argument(
        "--credentials-path",
        default=CREDENTIALS_PATH,
        help="Path to the Google service-account JSON file.",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    if not args.download and not args.upload and not args.download_state:
        raise SystemExit("Use --download, --download-state and/or --upload.")

    raw_path = Path(args.raw_path)
    out_path = Path(args.out_path)
    state_path = Path(args.state_path)
    gcs = GCSHelper(credentials_path=args.credentials_path)

    if args.download:
        print(f"Downloading raw files into: {raw_path.resolve()}")
        download(gcs, raw_path)

    if args.download_state:
        print(f"Downloading transform state into: {state_path.resolve()}")
        download_state(gcs, state_path)

    if args.upload:
        print(f"Uploading unified output from: {out_path.resolve()}")
        upload(gcs, out_path)


if __name__ == "__main__":
    main()
