# AI Image Fraud Detection Design

This document describes the current implemented state of the image-based fraud detection subsystem.
It now reflects the cleaned benchmark, the retrained local model, the blinded Golden Set workflow, and the current production-style audit path against ETL outputs.

## Objective

The goal is to detect suspicious rental-listing imagery in a cost-aware cascade.
Instead of sending every listing image to an expensive second-stage model or API, the system:

`listing image -> local model -> calibrated error risk -> route uncertain rows only`

This keeps the image-fraud stage cheap enough to run on large rental snapshots while preserving a path to higher-confidence follow-up review.

## Current Status

The image subsystem is now in a materially stronger state than the earlier SDXL-only, leaky benchmark.

Current state:

- benchmark leakage has been fixed
- the synthetic benchmark now uses two generator families
- black synthetic-image poisoning was explicitly checked and eliminated
- OpenCLIP was retrained on the cleaned benchmark
- calibration now succeeds without fallback
- the Golden Set review package is blinded and uploaded
- blinded Golden Set human review has now been completed and summarized

So the subsystem is now:

- implementation-complete for the local cascade
- benchmark-cleaned and retrained
- backed by completed blinded Golden Set agreement metrics

## High-Level Architecture

The subsystem has two linked phases.

### Phase 1: Offline benchmark and local model building

This phase builds a curated real-vs-synthetic dataset, trains the local detector, calibrates confidence into error risk, and simulates routing behavior.

### Phase 2: Real unified-file audit

This phase reads the ETL `unified.csv`, resolves listing images, reuses existing image caches, scores real listing imagery with the trained detector, and writes the second-stage routing queue.

Current real-audit entrypoint:

- `fraud_detection_cascade/unified_csv_audit.py`

## Repository Components

Current module layout under `fraud_detection_cascade/`:

- `dataset_pipeline.py`
  - builds the curated benchmark dataset
- `raw_precompute.py`
  - extracts and downloads listing-image URLs before `unified.csv` exists
- `modeling.py`
  - trains and loads local image models
- `calibration.py`
  - fits the error-risk calibrator
- `evaluation_simulator.py`
  - evaluates routing thresholds and provider-stage tradeoffs
- `unified_csv_audit.py`
  - audits the final ETL `unified.csv`
- `providers.py`
  - abstraction for a future commercial API or second-stage scorer
- `blinded_golden_review_package.py`
  - builds the blinded Golden Set reviewer package
- `golden_review_metrics.py`
  - computes reviewer agreement metrics once human labels are available

## Cleaned Benchmark Dataset

### Current benchmark artifact

Main artifact:

- `fraud_detection_cascade/artifacts/dataset_full`

Validated post-rebuild summary from `post_build_validation.json`:

- `989` manifest rows total
- splits:
  - `622` train
  - `134` val
  - `133` test
  - `100` golden

Class counts from `manifest.csv`:

- `489` real
- `500` synthetic

Provider counts from `manifest.csv`:

- real:
  - `250` Pexels
  - `239` Unsplash
- synthetic:
  - `250` SDXL
  - `250` SD 1.5

### What changed versus the earlier benchmark

Wins over the previous iteration:

- duplicate leakage was removed before splitting
- synthetic diversity increased from one generator family to two
- failed or black synthetic generations are no longer accepted silently
- the benchmark became materially harder and more realistic

Resolved validation checks:

- duplicate `image_id` count: `0`
- cross-split dedupe leakage groups: `0`
- black synthetic images:
  - `sdxl = 0`
  - `sd15 = 0`

This is the main scientific improvement over the earlier provisional benchmark.

## Golden Set Design

The benchmark includes a `100`-image Golden Set for blinded human review and later agreement analysis.

### Current reviewer workflow

The old reviewer sheets were biased because they exposed label/source metadata.
That path was replaced by a blinded review package with opaque review IDs and separate internal mapping.

Current public review bucket prefix:

- `gs://big-data-lab-2-project-data-store/fraud/image_review/golden_set/dataset_full_clean_20260406T191744Z`

Current internal mapping prefix:

- `gs://big-data-lab-2-project-data-store/fraud/image_review_internal/golden_set/dataset_full_clean_20260406T191744Z`

Public reviewer CSVs now expose only:

- `review_id`
- `image_uri`
- `reviewer_label`
- `reviewer_confidence`
- `notes`

Internal mapping retains:

- original `image_id`
- true `label`
- provider
- prompt/source metadata

### Current status

The review package is final for the cleaned benchmark and both blinded reviewer CSVs have now been completed.

Computed reviewer metrics from `review_metrics/human_review_metrics.json`:

- paired review count: `100`
- agreement rate: `0.87`
- Cohen's kappa: `0.7410`
- reviewer A accuracy vs truth: `0.99`
- reviewer B accuracy vs truth: `0.88`

This means the Golden Set process now has real human agreement evidence rather than only scaffolding.

## Raw Listing-Image Precompute

The raw-precompute phase exists so the project can work with listing imagery before the final ETL `unified.csv` is ready.

Current precompute artifacts:

- `fraud_detection_cascade/artifacts/raw_precompute/raw_unique_images.csv`
- `fraud_detection_cascade/artifacts/raw_precompute/raw_image_download_report.csv`
- `fraud_detection_cascade/artifacts/raw_embeddings/embedding_index.csv`

Observed counts:

- `3207` unique listing-image URLs discovered
- `1316` successfully downloaded
- `1891` failed to download
- `1316` cached embeddings written

Most failures appear to be source-host or URL-availability issues rather than a transform bug.

## Local Model Design

### Current primary model

The current baseline local detector is:

- OpenCLIP image embeddings
- logistic regression classification head

Artifact:

- `fraud_detection_cascade/artifacts/openclip_logreg_full`

Metadata:

- `model_type = openclip_logreg`
- `model_name = ViT-L-14`
- `pretrained = openai`

### Current cleaned benchmark metrics

From `metrics.json`:

- train:
  - accuracy: `0.9068`
  - F1: `0.8990`
- val:
  - accuracy: `0.9030`
  - F1: `0.8943`
- test:
  - accuracy: `0.8712`
  - F1: `0.8571`
  - precision: `0.9677`
  - recall: `0.7692`

These are much lower than the earlier leaky benchmark and are therefore much more believable.

This is another important win over the previous iteration:

- the old benchmark reported near-perfect F1 on a leaky, too-easy setup
- the cleaned benchmark reports a materially harder but more defensible result

## Calibration Design

The local classifier is not itself the final routing decision.
Instead, the system calibrates model confidence into estimated error risk and compares that to routing threshold `epsilon`.

Current calibrator artifact:

- `fraud_detection_cascade/artifacts/openclip_logreg_full/error_calibrator.joblib`

From `calibration_metrics.json`:

- split: `val`
- row count: `134`
- Brier score: `0.0737`
- ROC AUC: `0.8620`
- error rate: `0.0970`
- `fallback_used = false`

This is a meaningful improvement over the earlier benchmark where calibration had to fall back because the task was unrealistically easy.

## Routing Design

Current routing logic:

- local model predicts `local_positive_prob`
- calibrator predicts `error_risk`
- rows with `error_risk > epsilon` are routed onward

This logic is implemented in:

- `calibration.py`
- `evaluation_simulator.py`
- `unified_csv_audit.py`

The expensive stage remains abstracted behind `providers.py`, so the local cascade stays provider-agnostic.

## Real Unified-File Audit

The real audit path applies the trained image cascade to the ETL output.

### Implemented audit flow

1. load ETL `unified.csv`
2. select rows with non-empty `primary_image`
3. normalize and deduplicate image URLs
4. reuse existing cached images where possible
5. download only cache misses
6. score usable images with the trained local detector
7. apply calibrated error risk
8. route rows above `epsilon`
9. write:
   - `download_report.csv`
   - `audit_results.csv`
   - `api_routing_queue.csv`
   - `audit_summary.json`

### Cache reuse improvement

The audit runner now accepts multiple `--existing-cache-dir` values and records reused items as `download_status = reused`.
This substantially reduces repeated network cost on large ETL snapshots.

### Current smoke result

Smoke audit summary:

- `25` input rows with images
- `25` unique image URLs
- `11` newly downloaded
- `4` reused cached images
- `0` routed rows at `epsilon = 0.08`

The full audit path exists and the main remaining limitation is not implementation, but final reporting against human-reviewed downstream truth.

## What Is Finished

The following are now genuinely in place:

- cleaned, leak-free benchmark split
- two-generator synthetic benchmark
- OpenCLIP retraining on the cleaned benchmark
- calibration without fallback
- blinded Golden Set package generation
- raw listing-image precompute
- real `unified.csv` audit runner
- cache reuse for real-audit image downloads

## Remaining Limitations

The main remaining items are now narrower:

- the benchmark is still synthetic-vs-real rather than final scam-vs-non-scam ground truth
- provider-comparison reporting is still abstracted rather than fully benchmarked
- the real listing-image audit has not yet been benchmarked against a finalized human-reviewed scam queue

So the honest current claim is:

- the benchmark and local model are now defensible as a cleaned synthetic-image detector with completed blinded human agreement
- downstream comparison against price-based scam detection and/or final real-scam labels is still pending

## Current Artifact Layout

Key local artifacts:

- benchmark dataset:
  - `fraud_detection_cascade/artifacts/dataset_full`
- local model:
  - `fraud_detection_cascade/artifacts/openclip_logreg_full`
- raw precompute:
  - `fraud_detection_cascade/artifacts/raw_precompute`
  - `fraud_detection_cascade/artifacts/raw_embeddings`
- blinded Golden Set package:
  - `fraud_detection_cascade/artifacts/golden_review_blinded/dataset_full_clean_20260406T191744Z`
- real unified audit:
  - `fraud_detection_cascade/artifacts/unified_audit_final`

Current bucket layout:

- public blinded review:
  - `gs://big-data-lab-2-project-data-store/fraud/image_review/golden_set/...`
- internal blinded review mapping:
  - `gs://big-data-lab-2-project-data-store/fraud/image_review_internal/golden_set/...`
- price-model comparison artifacts:
  - `gs://big-data-lab-2-project-data-store/fraud/price_model/...`

## Reporting Position

The honest project position now is:

- the image pipeline is implemented end to end
- the benchmark cleanup work is complete
- the previous leakage and single-generator weaknesses have been addressed
- the cleaned benchmark gives a materially more realistic performance estimate
- the system is ready for blinded human review on the final Golden Set

The next true milestone is not more engineering cleanup.
It is completion of the human review CSVs and then agreement / downstream comparison reporting.
