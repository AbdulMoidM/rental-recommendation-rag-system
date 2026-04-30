import argparse
from pathlib import Path

import pandas as pd

from data_transform.config import (
    BUCKET_NAME,
    CREDENTIALS_PATH,
    UNIFIED_RENTAL_DB_BLOB,
    UNIFIED_RENTAL_OUTPUT_BLOB,
)
from data_transform.pipeline.serving_db import export_listing_db
from helpers.gcp_utils import GCSHelper


def parse_args():
    parser = argparse.ArgumentParser(description="Build the serving-side listings.sqlite database from curated unified_rental.csv.")
    parser.add_argument("--source-csv", default=None, help="Optional local CSV path. Defaults to the published unified_rental.csv in GCS.")
    parser.add_argument("--db-path", default="artifacts/listing_db/latest/listings.sqlite", help="Local output path for the SQLite DB.")
    parser.add_argument("--upload", action="store_true", help="Upload the generated SQLite DB to GCS.")
    parser.add_argument("--credentials-path", default=CREDENTIALS_PATH)
    return parser.parse_args()


def main():
    args = parse_args()
    gcs = GCSHelper(credentials_path=args.credentials_path)

    if args.source_csv:
        source_path = Path(args.source_csv)
    else:
        source_path = Path(args.db_path).with_suffix(".csv")
        source_path.parent.mkdir(parents=True, exist_ok=True)
        gcs.download_file(
            bucket_name=BUCKET_NAME,
            source_blob_name=UNIFIED_RENTAL_OUTPUT_BLOB,
            destination_file_name=str(source_path),
        )

    unified_rental_df = pd.read_csv(source_path)
    db_path = export_listing_db(unified_rental_df, Path(args.db_path))
    print(f"Built serving DB at {db_path}")

    if args.upload:
        gcs.upload_local_file(
            bucket_name=BUCKET_NAME,
            source_file_name=str(db_path),
            destination_blob_name=UNIFIED_RENTAL_DB_BLOB,
        )
        print(f"Uploaded gs://{BUCKET_NAME}/{UNIFIED_RENTAL_DB_BLOB}")


if __name__ == "__main__":
    main()
