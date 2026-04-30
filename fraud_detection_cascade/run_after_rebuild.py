"""Wait for a long dataset rebuild, validate outputs, then train/calibrate models.

Run with:
    python -m fraud_detection_cascade.run_after_rebuild --help
"""

import argparse
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from PIL import Image


REPO_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = REPO_ROOT / "fraud_detection_cascade" / "artifacts" / "dataset_full"
MODEL_DIR = REPO_ROOT / "fraud_detection_cascade" / "artifacts" / "openclip_logreg_full"
BLINDED_REVIEW_DIR = REPO_ROOT / "fraud_detection_cascade" / "artifacts" / "golden_review_blinded"
BUILD_CMD_MARKER = "fraud_detection_cascade.dataset_pipeline build"


def _run(args: list[str]) -> None:
    subprocess.run(args, cwd=REPO_ROOT, check=True)


def _capture(args: list[str]) -> str:
    return subprocess.run(args, cwd=REPO_ROOT, check=True, text=True, capture_output=True).stdout


def _now_utc_slug() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _active_build_processes() -> list[str]:
    output = _capture(["ps", "-Ao", "pid,command"])
    lines = []
    for line in output.splitlines():
        if BUILD_CMD_MARKER in line:
            lines.append(line.strip())
    return lines


def _is_black_image(path: Path) -> bool:
    with Image.open(path) as image:
        extrema = image.convert("RGB").getextrema()
    return all(channel_min == 0 and channel_max == 0 for channel_min, channel_max in extrema)


def _count_black_images(paths: list[Path]) -> int:
    black = 0
    for path in paths:
        if _is_black_image(path):
            black += 1
    return black


def validate_dataset(
    dataset_dir: Path,
    *,
    expected_raw_synthetic_per_backend: int = 250,
    min_manifest_synthetic_per_backend: int = 200,
) -> dict:
    raw_root = dataset_dir / "raw" / "synthetic"
    raw_counts = {
        backend: len(list((raw_root / backend).glob("*.png")))
        for backend in ["sdxl", "sd15"]
    }
    black_counts = {
        backend: _count_black_images(list((raw_root / backend).glob("*.png")))
        for backend in ["sdxl", "sd15"]
    }

    manifest = pd.read_csv(dataset_dir / "manifest.csv")
    synthetic_manifest_counts = (
        manifest[manifest["label"] == "synthetic"]["provider"].value_counts().to_dict()
    )
    duplicate_image_ids = int(manifest["image_id"].duplicated().sum())
    cross_split_dedupe_groups = int(
        (manifest.groupby("dedupe_group_id")["split"].nunique() > 1).sum()
    )

    ok = True
    reasons: list[str] = []
    for backend, count in raw_counts.items():
        if count < expected_raw_synthetic_per_backend:
            ok = False
            reasons.append(f"{backend}_raw_count={count} < {expected_raw_synthetic_per_backend}")
        if black_counts[backend] > 0:
            ok = False
            reasons.append(f"{backend}_black_images={black_counts[backend]}")
        if int(synthetic_manifest_counts.get(backend, 0)) < min_manifest_synthetic_per_backend:
            ok = False
            reasons.append(
                f"{backend}_manifest_count={int(synthetic_manifest_counts.get(backend, 0))} < {min_manifest_synthetic_per_backend}"
            )

    if duplicate_image_ids > 0:
        ok = False
        reasons.append(f"duplicate_image_ids={duplicate_image_ids}")
    if cross_split_dedupe_groups > 0:
        ok = False
        reasons.append(f"cross_split_dedupe_groups={cross_split_dedupe_groups}")

    summary = {
        "ok": ok,
        "reasons": reasons,
        "raw_synthetic_counts": raw_counts,
        "black_synthetic_counts": black_counts,
        "manifest_synthetic_counts": {key: int(value) for key, value in synthetic_manifest_counts.items()},
        "duplicate_image_ids": duplicate_image_ids,
        "cross_split_dedupe_groups": cross_split_dedupe_groups,
        "manifest_rows": int(len(manifest)),
        "split_counts": {key: int(value) for key, value in manifest["split"].value_counts().to_dict().items()},
    }
    return summary


def wait_for_build_completion(poll_seconds: int) -> None:
    while True:
        active = _active_build_processes()
        if not active:
            return
        print(json.dumps({"stage": "waiting_for_build", "active": active}, indent=2), flush=True)
        time.sleep(poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="Wait for dataset rebuild completion, validate it, then run training/calibration.")
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR)
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    parser.add_argument("--blinded-review-dir", type=Path, default=BLINDED_REVIEW_DIR)
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument("--expected-raw-synthetic-per-backend", type=int, default=250)
    parser.add_argument("--min-manifest-synthetic-per-backend", type=int, default=200)
    args = parser.parse_args()

    wait_for_build_completion(args.poll_seconds)
    validation = validate_dataset(
        args.dataset_dir,
        expected_raw_synthetic_per_backend=args.expected_raw_synthetic_per_backend,
        min_manifest_synthetic_per_backend=args.min_manifest_synthetic_per_backend,
    )
    validation_path = args.dataset_dir / "post_build_validation.json"
    validation_path.write_text(json.dumps(validation, indent=2))
    print(json.dumps({"stage": "validation", "path": str(validation_path), **validation}, indent=2), flush=True)
    if not validation["ok"]:
        raise SystemExit(1)

    _run(
        [
            "python",
            "-m",
            "fraud_detection_cascade.modeling",
            "train-openclip",
            "--manifest",
            str(args.dataset_dir / "manifest.csv"),
            "--artifact-dir",
            str(args.model_dir),
            "--batch-size",
            "32",
        ]
    )
    _run(
        [
            "python",
            "-m",
            "fraud_detection_cascade.calibration",
            "fit",
            "--artifact-dir",
            str(args.model_dir),
        ]
    )

    package_name = f"dataset_full_clean_{_now_utc_slug()}"
    _run(
        [
            "python",
            "-m",
            "fraud_detection_cascade.blinded_golden_review_package",
            "--manifest",
            str(args.dataset_dir / "manifest.csv"),
            "--output-dir",
            str(args.blinded_review_dir),
            "--package-name",
            package_name,
        ]
    )
    print(
        json.dumps(
            {
                "stage": "complete",
                "model_dir": str(args.model_dir),
                "blinded_review_package": str(args.blinded_review_dir / package_name),
            },
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
