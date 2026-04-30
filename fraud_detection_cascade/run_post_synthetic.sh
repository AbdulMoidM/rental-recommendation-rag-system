#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <synthetic_build_pid>" >&2
  exit 1
fi

SYNTH_PID="$1"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export KMP_DUPLICATE_LIB_OK=TRUE

ARTIFACT_ROOT="fraud_detection_cascade/artifacts"
DATASET_DIR="$ARTIFACT_ROOT/dataset_full"
OPENCLIP_DIR="$ARTIFACT_ROOT/openclip_logreg_full"
VIT_DIR="$ARTIFACT_ROOT/vit_head_full"
LOG_DIR="$ARTIFACT_ROOT/logs"

mkdir -p "$LOG_DIR"

while kill -0 "$SYNTH_PID" 2>/dev/null; do
  sleep 30
done

python3 - <<'PY'
from pathlib import Path
import json, sys
summary = Path("fraud_detection_cascade/artifacts/dataset_full/summary.json")
if not summary.exists():
    print("summary missing")
    sys.exit(1)
payload = json.loads(summary.read_text())
print(payload)
if payload.get("synthetic_count", 0) < 500:
    print("synthetic build incomplete")
    sys.exit(1)
PY

python3 -m fraud_detection_cascade.modeling train-openclip \
  --manifest "$DATASET_DIR/manifest.csv" \
  --artifact-dir "$OPENCLIP_DIR" \
  --batch-size 32 \
  > "$LOG_DIR/openclip_train.log" 2>&1

python3 -m fraud_detection_cascade.calibration fit \
  --artifact-dir "$OPENCLIP_DIR" \
  > "$LOG_DIR/openclip_calibration.log" 2>&1

python3 -m fraud_detection_cascade.modeling train-vit \
  --manifest "$DATASET_DIR/manifest.csv" \
  --artifact-dir "$VIT_DIR" \
  --batch-size 16 \
  --epochs 3 \
  > "$LOG_DIR/vit_train.log" 2>&1
