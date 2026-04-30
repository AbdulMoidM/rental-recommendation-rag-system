"""CLI entrypoint for the structured price-based scam detector.

Run with:
    python -m price_scoring.cli --help
"""

from __future__ import annotations

import argparse
import json

from .pipeline import RunConfig, run_price_scam_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train and score the price-based scam detector.")
    parser.add_argument("--input-uri", default=RunConfig.input_uri)
    parser.add_argument("--bucket-prefix", default=RunConfig.bucket_prefix)
    parser.add_argument("--artifact-dir", default=RunConfig.artifact_dir)
    parser.add_argument("--min-monthly-price", type=float, default=RunConfig.min_monthly_price)
    parser.add_argument("--max-monthly-price", type=float, default=RunConfig.max_monthly_price)
    parser.add_argument("--min-sqft", type=float, default=RunConfig.min_sqft)
    parser.add_argument("--max-sqft", type=float, default=RunConfig.max_sqft)
    parser.add_argument("--max-beds", type=float, default=RunConfig.max_beds)
    parser.add_argument("--max-bathrooms", type=float, default=RunConfig.max_bathrooms)
    parser.add_argument("--target-flag-rate", type=float, default=RunConfig.target_flag_rate)
    parser.add_argument("--max-flag-rate", type=float, default=RunConfig.max_flag_rate)
    parser.add_argument("--no-upload", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    config = RunConfig(
        input_uri=args.input_uri,
        bucket_prefix=args.bucket_prefix,
        artifact_dir=args.artifact_dir,
        min_monthly_price=args.min_monthly_price,
        max_monthly_price=args.max_monthly_price,
        min_sqft=args.min_sqft,
        max_sqft=args.max_sqft,
        max_beds=args.max_beds,
        max_bathrooms=args.max_bathrooms,
        target_flag_rate=args.target_flag_rate,
        max_flag_rate=args.max_flag_rate,
        upload=not args.no_upload,
    )
    print(json.dumps(run_price_scam_pipeline(config), indent=2))


if __name__ == "__main__":
    main()
