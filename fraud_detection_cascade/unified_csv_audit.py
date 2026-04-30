import argparse
import concurrent.futures
import logging
from io import BytesIO
from pathlib import Path

import pandas as pd
import requests
from PIL import Image

from .calibration import ErrorRiskCalibrator
from .config import MODULE_ROOT, UnifiedAuditConfig
from .modeling import LocalFraudDetector
from .providers import CSVPredictionProvider, FraudProviderRecord
from .utils import ensure_dir, guess_extension, image_size, load_module_env, normalize_url, save_json, sha1_text


LOGGER = logging.getLogger("fraud_detection_cascade.unified_csv_audit")


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Audit unified rental listings with the fraud cascade.")
    parser.add_argument("--unified-csv", type=Path, required=True)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--epsilon", type=float, default=UnifiedAuditConfig(Path("."), Path("."), Path(".")).epsilon)
    parser.add_argument("--image-url-column", default=UnifiedAuditConfig(Path("."), Path("."), Path(".")).image_url_column)
    parser.add_argument("--id-column", default=None)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--provider-predictions-csv", type=Path, default=None)
    parser.add_argument("--provider-id-column", default="lineage_id")
    parser.add_argument(
        "--existing-cache-dir",
        type=Path,
        action="append",
        default=None,
        help="Existing image cache directory to reuse before downloading again. Can be passed multiple times.",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def _infer_id_column(frame: pd.DataFrame, requested: str | None) -> str:
    if requested and requested in frame.columns:
        return requested
    for candidate in ["lineage_id", "source_uid", "url"]:
        if candidate in frame.columns:
            return candidate
    raise ValueError("Could not infer an id column from unified.csv.")


def _download_one(image_url: str, destination: Path) -> dict:
    try:
        response = requests.get(image_url, timeout=60)
        response.raise_for_status()
        suffix = guess_extension(image_url, response.headers.get("Content-Type", ""))
        destination = destination.with_suffix(suffix)
        ensure_dir(destination.parent)
        image = Image.open(BytesIO(response.content)).convert("RGB")
        image.save(destination)
        width, height = image_size(destination)
        return {
            "image_url": image_url,
            "cached_path": str(destination.resolve()),
            "download_status": "downloaded",
            "width": width,
            "height": height,
        }
    except Exception as exc:
        return {
            "image_url": image_url,
            "cached_path": "",
            "download_status": "failed",
            "download_error": str(exc),
            "width": None,
            "height": None,
        }


def _resolve_existing_cached_path(image_key: str, cache_dirs: list[Path]) -> Path | None:
    extensions = [".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tiff"]
    for cache_dir in cache_dirs:
        for extension in extensions:
            candidate = cache_dir / f"{image_key}{extension}"
            if candidate.exists():
                return candidate
    return None


def _cache_unique_images(unique_image_urls: list[str], output_dir: Path, workers: int, existing_cache_dirs: list[Path] | None = None) -> pd.DataFrame:
    image_cache_dir = ensure_dir(output_dir / "image_cache")
    existing_cache_dirs = [Path(path) for path in (existing_cache_dirs or []) if Path(path).exists()]
    reused_results: list[dict] = []
    urls_to_download: list[tuple[str, Path]] = []

    for image_url in unique_image_urls:
        image_key = sha1_text(image_url)
        reused_path = _resolve_existing_cached_path(image_key, existing_cache_dirs)
        if reused_path is not None:
            width, height = image_size(reused_path)
            reused_results.append(
                {
                    "image_url": image_url,
                    "cached_path": str(reused_path.resolve()),
                    "download_status": "reused",
                    "width": width,
                    "height": height,
                }
            )
        else:
            urls_to_download.append((image_url, image_cache_dir / image_key))

    downloaded_results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = []
        for image_url, destination in urls_to_download:
            futures.append(executor.submit(_download_one, image_url, destination))
        downloaded_results = [future.result() for future in concurrent.futures.as_completed(futures)]
    return pd.DataFrame([*reused_results, *downloaded_results])


def run_audit(
    unified_csv: Path,
    artifact_dir: Path,
    output_dir: Path,
    epsilon: float,
    image_url_column: str,
    id_column: str | None,
    batch_size: int,
    workers: int,
    provider_predictions_csv: Path | None,
    provider_id_column: str,
    existing_cache_dirs: list[Path] | None = None,
):
    output_dir = ensure_dir(output_dir)
    unified = pd.read_csv(unified_csv)
    resolved_id_col = _infer_id_column(unified, id_column)
    if image_url_column not in unified.columns:
        raise ValueError(f"{unified_csv} does not contain image column {image_url_column!r}")

    unified = unified.copy()
    unified[image_url_column] = unified[image_url_column].fillna("").map(normalize_url)
    unified = unified[unified[image_url_column].astype(str).str.len() > 0].reset_index(drop=True)
    if unified.empty:
        raise ValueError("No rows with valid image URLs were found in unified.csv.")

    unique_image_urls = sorted(unified[image_url_column].unique().tolist())
    download_report = _cache_unique_images(
        unique_image_urls,
        output_dir=output_dir,
        workers=workers,
        existing_cache_dirs=existing_cache_dirs,
    )
    download_report.to_csv(output_dir / "download_report.csv", index=False)

    usable_images = download_report[download_report["download_status"] == "downloaded"].copy()
    detector = LocalFraudDetector.from_artifact_dir(artifact_dir)
    calibrator = ErrorRiskCalibrator.from_artifact_dir(artifact_dir)
    scored_images = detector.predict_paths([Path(path) for path in usable_images["cached_path"].astype(str)], batch_size=batch_size)
    scored_images["cached_path"] = scored_images["image_path"]
    scored_images["error_risk"] = calibrator.predict_error_probability(scored_images["local_confidence"].to_numpy(dtype=float))
    scored_images["route_to_api"] = scored_images["error_risk"] > float(epsilon)

    scored_images = scored_images.merge(usable_images[["image_url", "cached_path"]], on="cached_path", how="left")
    merged = unified.merge(scored_images.drop(columns=["image_path"]), left_on=image_url_column, right_on="image_url", how="left")

    if provider_predictions_csv:
        provider = CSVPredictionProvider(provider_predictions_csv, id_column=provider_id_column)
        records = [FraudProviderRecord(item_id=str(value)) for value in merged.loc[merged["route_to_api"].fillna(False), resolved_id_col].astype(str).tolist()]
        provider_scores = provider.score(records)
        if "api_positive_prob" not in provider_scores.columns:
            if "api_prediction" in provider_scores.columns:
                provider_scores["api_positive_prob"] = provider_scores["api_prediction"].astype(float)
        merged = merged.merge(provider_scores, left_on=resolved_id_col, right_on=provider_id_column, how="left")
        merged["final_positive_prob"] = merged["local_positive_prob"]
        routed_with_api = merged["route_to_api"].fillna(False) & merged["api_positive_prob"].notna()
        merged.loc[routed_with_api, "final_positive_prob"] = merged.loc[routed_with_api, "api_positive_prob"].astype(float)
    else:
        merged["final_positive_prob"] = merged["local_positive_prob"]

    merged["final_prediction"] = (merged["final_positive_prob"].fillna(0.0) >= 0.5).astype(int)
    merged.to_csv(output_dir / "audit_results.csv", index=False)
    routing_queue = merged[merged["route_to_api"].fillna(False)].copy()
    routing_queue.to_csv(output_dir / "api_routing_queue.csv", index=False)

    summary = {
        "input_rows_with_images": int(len(unified)),
        "unique_image_urls": int(len(unique_image_urls)),
        "downloaded_images": int(len(usable_images)),
        "reused_cached_images": int((download_report["download_status"] == "reused").sum()) if "download_status" in download_report.columns else 0,
        "routed_rows": int(routing_queue.shape[0]),
        "routed_fraction": float(routing_queue.shape[0] / max(len(merged), 1)),
        "artifact_dir": str(Path(artifact_dir).resolve()),
        "epsilon": float(epsilon),
    }
    save_json(summary, output_dir / "audit_summary.json")
    LOGGER.info("Audit summary: %s", summary)
    return merged, summary


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)
    load_module_env(MODULE_ROOT)

    run_audit(
        unified_csv=args.unified_csv,
        artifact_dir=args.artifact_dir,
        output_dir=args.output_dir,
        epsilon=args.epsilon,
        image_url_column=args.image_url_column,
        id_column=args.id_column,
        batch_size=args.batch_size,
        workers=args.workers,
        provider_predictions_csv=args.provider_predictions_csv,
        provider_id_column=args.provider_id_column,
        existing_cache_dirs=args.existing_cache_dir,
    )


if __name__ == "__main__":
    main()
