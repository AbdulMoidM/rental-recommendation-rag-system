#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export KMP_DUPLICATE_LIB_OK=TRUE

ARTIFACT_ROOT="fraud_detection_cascade/artifacts"
RAW_PRECOMPUTE_DIR="$ARTIFACT_ROOT/raw_precompute"
IMAGE_CACHE_DIR="$ARTIFACT_ROOT/image_cache"
RAW_EMBED_DIR="$ARTIFACT_ROOT/raw_embeddings"
DATASET_DIR="$ARTIFACT_ROOT/dataset_full"
OPENCLIP_DIR="$ARTIFACT_ROOT/openclip_logreg_full"
LOG_DIR="$ARTIFACT_ROOT/logs"

mkdir -p "$LOG_DIR"

python3 -m fraud_detection_cascade.raw_precompute build-manifest \
  --output-dir "$RAW_PRECOMPUTE_DIR" \
  > "$LOG_DIR/raw_manifest.log" 2>&1

python3 -m fraud_detection_cascade.raw_precompute download \
  --manifest-csv "$RAW_PRECOMPUTE_DIR/raw_unique_images.csv" \
  --image-cache-dir "$IMAGE_CACHE_DIR" \
  --workers 8 \
  > "$LOG_DIR/raw_download.log" 2>&1

python3 -m fraud_detection_cascade.modeling embed-manifest \
  --manifest "$RAW_PRECOMPUTE_DIR/raw_image_download_report.csv" \
  --image-path-col cached_path \
  --output-dir "$RAW_EMBED_DIR" \
  --batch-size 32 \
  > "$LOG_DIR/raw_embeddings.log" 2>&1

python3 -m fraud_detection_cascade.dataset_pipeline build \
  --output-dir "$DATASET_DIR" \
  --real-target 500 \
  --synthetic-target 0 \
  --real-provider pexels \
  --real-provider unsplash \
  --skip-synthetic-generation \
  > "$LOG_DIR/dataset_real.log" 2>&1

python3 -m fraud_detection_cascade.dataset_pipeline build \
  --output-dir "$DATASET_DIR" \
  --real-target 500 \
  --synthetic-target 500 \
  --synthetic-backend sdxl \
  --synthetic-backend sd15 \
  --skip-real-download \
  > "$LOG_DIR/dataset_synthetic.log" 2>&1

python3 -m fraud_detection_cascade.modeling train-openclip \
  --manifest "$DATASET_DIR/manifest.csv" \
  --artifact-dir "$OPENCLIP_DIR" \
  --batch-size 32 \
  > "$LOG_DIR/openclip_train.log" 2>&1

python3 -m fraud_detection_cascade.calibration fit \
  --artifact-dir "$OPENCLIP_DIR" \
  > "$LOG_DIR/openclip_calibration.log" 2>&1
