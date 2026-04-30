import argparse
import csv
import logging
import os
import random
import shutil
from pathlib import Path

import pandas as pd

from data_transform.config import BUCKET_NAME, CREDENTIALS_PATH
from helpers.gcp_utils import GCSHelper

from .config import MODULE_ROOT
from .utils import ensure_dir, load_module_env, now_utc_iso, save_json


LOGGER = logging.getLogger("fraud_detection_cascade.blinded_golden_review_package")


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Create and upload a blinded Golden Set review package.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--package-name", default=None, help="Folder name under the review prefixes. Defaults to current UTC timestamp.")
    parser.add_argument("--bucket-name", default=BUCKET_NAME)
    parser.add_argument("--public-prefix", default="fraud/image_review/golden_set")
    parser.add_argument("--internal-prefix", default="fraud/image_review_internal/golden_set")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--credentials-path", default=CREDENTIALS_PATH)
    parser.add_argument("--skip-upload", action="store_true")
    parser.add_argument("--allow-overwrite", action="store_true", help="Overwrite an existing local package directory.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def _package_name(requested: str | None) -> str:
    if requested:
        return requested
    return now_utc_iso().replace(":", "").replace("-", "").replace("+00:00", "Z")


def _browser_image_url_prefix(bucket_name: str, public_gcs_prefix: str) -> str:
    return f"https://storage.cloud.google.com/{bucket_name}/{public_gcs_prefix}/images"


def _copy_blinded_images(golden: pd.DataFrame, image_output_dir: Path, seed: int) -> tuple[pd.DataFrame, list[Path]]:
    rows = golden.copy().reset_index(drop=True)
    rng = random.Random(seed)
    indices = list(range(len(rows)))
    rng.shuffle(indices)
    rows = rows.iloc[indices].reset_index(drop=True)

    image_output_dir = ensure_dir(image_output_dir)
    blinded_rows = []
    copied_paths: list[Path] = []

    for idx, row in rows.iterrows():
        review_id = f"rev_{idx + 1:04d}"
        source_path = Path(str(row["processed_path"]))
        if not source_path.exists():
            raise FileNotFoundError(f"Golden Set image missing: {source_path}")
        destination = image_output_dir / f"{review_id}{source_path.suffix.lower()}"
        shutil.copy2(source_path, destination)
        copied_paths.append(destination)
        blinded_rows.append(
            {
                "review_id": review_id,
                "blinded_filename": destination.name,
                "blinded_local_path": str(destination.resolve()),
                "original_image_id": row["image_id"],
                "original_processed_path": str(source_path.resolve()),
                "label": row["label"],
                "provider": row.get("provider", ""),
                "query_or_prompt": row.get("query_or_prompt", ""),
            }
        )

    return pd.DataFrame(blinded_rows), copied_paths


def _write_reviewer_csv(path: Path, review_rows: pd.DataFrame, image_uri_prefix: str):
    output = review_rows[["review_id", "blinded_filename"]].copy()
    output["image_uri"] = output["blinded_filename"].map(lambda name: f"{image_uri_prefix}/{name}")
    output["reviewer_label"] = ""
    output["reviewer_confidence"] = ""
    output["notes"] = ""
    output = output[["review_id", "image_uri", "reviewer_label", "reviewer_confidence", "notes"]]
    output.to_csv(path, index=False, quoting=csv.QUOTE_MINIMAL)


def create_blinded_package(
    manifest_path: Path,
    output_dir: Path,
    package_name: str,
    bucket_name: str,
    public_prefix: str,
    internal_prefix: str,
    seed: int,
    credentials_path: str,
    skip_upload: bool,
    allow_overwrite: bool,
):
    manifest = pd.read_csv(manifest_path)
    golden = manifest[manifest["split"].astype(str) == "golden"].copy()
    if golden.empty:
        raise ValueError("Manifest does not contain any golden-set rows.")

    package_root = output_dir / package_name
    if package_root.exists() and any(package_root.iterdir()) and not allow_overwrite:
        raise FileExistsError(
            f"Blinded review package already exists at {package_root}. "
            "Use a new --package-name to create an immutable new review round, "
            "or pass --allow-overwrite if you intentionally want to replace it."
        )
    package_root = ensure_dir(package_root)
    public_root = ensure_dir(package_root / "public_review")
    internal_root = ensure_dir(package_root / "internal_review")
    image_output_dir = ensure_dir(public_root / "images")

    review_rows, copied_paths = _copy_blinded_images(golden, image_output_dir=image_output_dir, seed=seed)

    public_gcs_prefix = f"{public_prefix.rstrip('/')}/{package_name}"
    internal_gcs_prefix = f"{internal_prefix.rstrip('/')}/{package_name}"
    image_uri_prefix = _browser_image_url_prefix(bucket_name=bucket_name, public_gcs_prefix=public_gcs_prefix)

    reviewer_a_path = public_root / "golden_set_reviewer_a_blinded.csv"
    reviewer_b_path = public_root / "golden_set_reviewer_b_blinded.csv"
    _write_reviewer_csv(reviewer_a_path, review_rows, image_uri_prefix=image_uri_prefix)
    _write_reviewer_csv(reviewer_b_path, review_rows, image_uri_prefix=image_uri_prefix)

    mapping = review_rows[
        [
            "review_id",
            "original_image_id",
            "label",
            "provider",
            "query_or_prompt",
            "original_processed_path",
            "blinded_filename",
            "blinded_local_path",
        ]
    ].copy()
    mapping_path = internal_root / "review_id_mapping.csv"
    mapping.to_csv(mapping_path, index=False)

    summary = {
        "created_at": now_utc_iso(),
        "package_name": package_name,
        "bucket_name": bucket_name,
        "golden_row_count": int(len(review_rows)),
        "public_gcs_prefix": public_gcs_prefix,
        "internal_gcs_prefix": internal_gcs_prefix,
        "public_image_url_prefix": image_uri_prefix,
        "public_files": [
            str((public_root / "golden_set_reviewer_a_blinded.csv").resolve()),
            str((public_root / "golden_set_reviewer_b_blinded.csv").resolve()),
        ],
        "internal_mapping_file": str(mapping_path.resolve()),
    }
    save_json(summary, package_root / "package_summary.json")

    if not skip_upload:
        gcs = GCSHelper(credentials_path=credentials_path)
        for image_path in copied_paths:
            gcs.upload_local_file(
                bucket_name=bucket_name,
                source_file_name=str(image_path),
                destination_blob_name=f"{public_gcs_prefix}/images/{image_path.name}",
            )
        for local_path, destination in [
            (reviewer_a_path, f"{public_gcs_prefix}/golden_set_reviewer_a_blinded.csv"),
            (reviewer_b_path, f"{public_gcs_prefix}/golden_set_reviewer_b_blinded.csv"),
            (mapping_path, f"{internal_gcs_prefix}/review_id_mapping.csv"),
            (package_root / "package_summary.json", f"{internal_gcs_prefix}/package_summary.json"),
        ]:
            gcs.upload_local_file(
                bucket_name=bucket_name,
                source_file_name=str(local_path),
                destination_blob_name=destination,
            )

    LOGGER.info("Created blinded Golden Set package at %s", package_root)
    LOGGER.info("Public review prefix: gs://%s/%s", bucket_name, public_gcs_prefix)
    LOGGER.info("Internal mapping prefix: gs://%s/%s", bucket_name, internal_gcs_prefix)
    return package_root


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)
    load_module_env(MODULE_ROOT)

    package_root = create_blinded_package(
        manifest_path=args.manifest,
        output_dir=args.output_dir,
        package_name=_package_name(args.package_name),
        bucket_name=args.bucket_name,
        public_prefix=args.public_prefix,
        internal_prefix=args.internal_prefix,
        seed=args.seed,
        credentials_path=os.path.expanduser(args.credentials_path),
        skip_upload=args.skip_upload,
        allow_overwrite=args.allow_overwrite,
    )
    print(package_root)


if __name__ == "__main__":
    main()
