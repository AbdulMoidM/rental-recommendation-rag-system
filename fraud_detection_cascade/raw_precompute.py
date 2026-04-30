import argparse
import concurrent.futures
import logging
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from PIL import Image

from .config import MODULE_ROOT, RawImagePrecomputeConfig
from .utils import (
    ensure_dir,
    file_sha1,
    guess_extension,
    image_size,
    load_module_env,
    normalize_url,
    now_utc_iso,
    resolve_existing_paths,
    sha1_text,
)


LOGGER = logging.getLogger("fraud_detection_cascade.raw_precompute")
PLACEHOLDER_PATTERNS = ("placeholder", "not-found", "noimage", "no-image", "default")


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    for logger_name in ["urllib3", "PIL"]:
        logging.getLogger(logger_name).setLevel(logging.INFO if verbose else logging.WARNING)


def build_parser():
    parser = argparse.ArgumentParser(description="Precompute image artifacts from raw rental source files.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    manifest = subparsers.add_parser("build-manifest", help="Create image manifests from raw rental CSVs.")
    manifest.add_argument("--output-dir", type=Path, default=RawImagePrecomputeConfig().output_dir)
    manifest.add_argument("--raw-csv", dest="raw_csv_paths", action="append", type=Path, default=None)
    manifest.add_argument("--verbose", action="store_true")

    download = subparsers.add_parser("download", help="Download the unique raw images into the cache.")
    download.add_argument("--manifest-csv", type=Path, required=True)
    download.add_argument("--image-cache-dir", type=Path, default=RawImagePrecomputeConfig().image_cache_dir)
    download.add_argument("--workers", type=int, default=RawImagePrecomputeConfig().max_download_workers)
    download.add_argument("--timeout", type=int, default=RawImagePrecomputeConfig().download_timeout_seconds)
    download.add_argument("--verbose", action="store_true")

    return parser


def _first_existing_column(frame: pd.DataFrame, candidates: list[str]) -> str | None:
    for candidate in candidates:
        if candidate in frame.columns:
            return candidate
    lowered = {column.lower(): column for column in frame.columns}
    for candidate in candidates:
        if candidate.lower() in lowered:
            return lowered[candidate.lower()]
    return None


def _source_name_for_path(path: Path) -> str:
    parts = {part.lower(): part for part in path.parts}
    for candidate in ["padmapper", "trovit", "rew", "craigslist", "airbnb"]:
        if candidate in parts:
            return parts[candidate]
    if path.name.lower() == "rew_rentals.csv":
        return "rew"
    return path.parent.name if path.parent.name not in {".", ""} else path.stem


def _is_usable_image_url(value: str) -> bool:
    value = normalize_url(value)
    if not value or not value.startswith(("http://", "https://")):
        return False
    lowered = value.lower()
    if any(pattern in lowered for pattern in PLACEHOLDER_PATTERNS):
        return False
    return True


def build_manifest(config: RawImagePrecomputeConfig) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows: list[dict[str, Any]] = []
    image_col_candidates = ["primary_image", "Image_URL", "Image URL", "image_url"]
    listing_col_candidates = ["Source_URL", "Listing URL", "url", "listing_url"]
    title_col_candidates = ["Title", "title"]
    description_col_candidates = ["Description", "description"]

    for csv_path in resolve_existing_paths(config.raw_csv_paths):
        LOGGER.info("Scanning %s", csv_path)
        frame = pd.read_csv(csv_path)
        image_col = _first_existing_column(frame, image_col_candidates)
        listing_col = _first_existing_column(frame, listing_col_candidates)
        title_col = _first_existing_column(frame, title_col_candidates)
        description_col = _first_existing_column(frame, description_col_candidates)

        if not image_col:
            LOGGER.info("Skipping %s because no image column was found", csv_path)
            continue

        source = _source_name_for_path(csv_path)
        for row_index, row in frame.iterrows():
            image_url = normalize_url(str(row.get(image_col, "")))
            if not _is_usable_image_url(image_url):
                continue
            listing_url = normalize_url(str(row.get(listing_col, ""))) if listing_col else ""
            title = str(row.get(title_col, "")) if title_col else ""
            description = str(row.get(description_col, "")) if description_col else ""
            rows.append(
                {
                    "source": source,
                    "raw_csv_path": str(csv_path.resolve()),
                    "raw_row_index": int(row_index),
                    "listing_url": listing_url,
                    "listing_key": sha1_text(listing_url or f"{source}:{row_index}:{image_url}"),
                    "image_url": image_url,
                    "image_key": sha1_text(image_url),
                    "title": title,
                    "description": description,
                    "created_at": now_utc_iso(),
                }
            )

    listing_rows = pd.DataFrame(rows)
    unique_images = (
        listing_rows[["image_key", "image_url"]]
        .drop_duplicates()
        .sort_values("image_key")
        .reset_index(drop=True)
    )
    return listing_rows, unique_images


def _download_one(session: requests.Session, image_url: str, image_key: str, image_cache_dir: Path, timeout: int) -> dict[str, Any]:
    try:
        response = session.get(image_url, timeout=timeout)
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "")
        suffix = guess_extension(image_url, content_type)
        destination = image_cache_dir / f"{image_key}{suffix}"
        ensure_dir(destination.parent)
        image = Image.open(BytesIO(response.content)).convert("RGB")
        image.save(destination)
        width, height = image_size(destination)
        return {
            "image_key": image_key,
            "image_url": image_url,
            "download_status": "downloaded",
            "cached_path": str(destination.resolve()),
            "content_sha1": file_sha1(destination),
            "width": width,
            "height": height,
            "downloaded_at": now_utc_iso(),
        }
    except Exception as exc:
        return {
            "image_key": image_key,
            "image_url": image_url,
            "download_status": "failed",
            "cached_path": "",
            "content_sha1": "",
            "width": None,
            "height": None,
            "download_error": str(exc),
            "downloaded_at": now_utc_iso(),
        }


def download_manifest(manifest_csv: Path, image_cache_dir: Path, workers: int, timeout: int) -> pd.DataFrame:
    unique_images = pd.read_csv(manifest_csv)
    ensure_dir(image_cache_dir)
    session = requests.Session()
    session.headers.update({"User-Agent": "fraud-detection-cascade/1.0"})

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(_download_one, session, row.image_url, row.image_key, image_cache_dir, timeout): row
            for row in unique_images.itertuples(index=False)
        }
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            results.append(result)
            LOGGER.info("%s %s", result["download_status"], result["image_url"])

    report = pd.DataFrame(results).sort_values("image_key").reset_index(drop=True)
    return report


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(getattr(args, "verbose", False))
    load_module_env(MODULE_ROOT)

    if args.command == "build-manifest":
        config = replace(
            RawImagePrecomputeConfig(),
            output_dir=args.output_dir,
            raw_csv_paths=args.raw_csv_paths or RawImagePrecomputeConfig().raw_csv_paths,
        )
        ensure_dir(config.output_dir)
        listing_rows, unique_images = build_manifest(config)
        listing_rows_path = config.output_dir / "raw_listing_rows.csv"
        unique_images_path = config.output_dir / "raw_unique_images.csv"
        listing_rows.to_csv(listing_rows_path, index=False)
        unique_images.to_csv(unique_images_path, index=False)
        LOGGER.info("Wrote %s listing rows to %s", len(listing_rows), listing_rows_path)
        LOGGER.info("Wrote %s unique image URLs to %s", len(unique_images), unique_images_path)

    elif args.command == "download":
        report = download_manifest(
            manifest_csv=args.manifest_csv,
            image_cache_dir=args.image_cache_dir,
            workers=args.workers,
            timeout=args.timeout,
        )
        report_path = args.manifest_csv.parent / "raw_image_download_report.csv"
        report.to_csv(report_path, index=False)
        LOGGER.info("Wrote download report to %s", report_path)


if __name__ == "__main__":
    main()
