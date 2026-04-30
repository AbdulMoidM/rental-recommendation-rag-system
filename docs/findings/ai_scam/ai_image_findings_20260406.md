# AI Image Scam Findings: April 6, 2026

This note summarizes the cleaned image-fraud benchmark, the retrained local model, and the completed blinded human-review outcome for the Golden Set.

## Core Result

The image subsystem moved from a leaky, SDXL-only benchmark to a cleaned and materially more defensible benchmark with real blinded human agreement evidence.

## Benchmark Findings

From `fraud_detection_cascade/artifacts/dataset_full/post_build_validation.json`:

- manifest rows: `989`
- train: `622`
- val: `134`
- test: `133`
- golden: `100`
- class counts:
  - real: `489`
  - synthetic: `500`
- synthetic generator counts:
  - SDXL: `250`
  - SD 1.5: `250`
- duplicate `image_id` count: `0`
- cross-split dedupe leakage groups: `0`
- black synthetic images: `0`

## Model Findings

From `fraud_detection_cascade/artifacts/openclip_logreg_full/metrics.json`:

- train accuracy: `0.9068`
- train F1: `0.8990`
- val accuracy: `0.9030`
- val F1: `0.8943`
- test accuracy: `0.8712`
- test F1: `0.8571`
- test precision: `0.9677`
- test recall: `0.7692`

Interpretation:

- these metrics are much more believable than the earlier near-perfect leaky benchmark
- the cleaned benchmark is harder, but much more defensible

## Calibration Findings

From `fraud_detection_cascade/artifacts/openclip_logreg_full/calibration_metrics.json`:

- split: `val`
- row count: `134`
- Brier score: `0.0737`
- ROC AUC: `0.8620`
- error rate: `0.0970`
- `fallback_used = false`

This is an important improvement over the earlier easy benchmark where calibration fell back because the task was unrealistically clean.

## Human Review Findings

From `fraud_detection_cascade/artifacts/golden_review_blinded/dataset_full_clean_20260406T191744Z/review_metrics/human_review_metrics.json`:

- paired review count: `100`
- agreement rate: `0.87`
- Cohen's kappa: `0.7410`
- reviewer A accuracy vs truth: `0.99`
- reviewer B accuracy vs truth: `0.88`

Label counts:

- reviewer A:
  - real: `51`
  - synthetic: `49`
- reviewer B:
  - real: `40`
  - synthetic: `60`
- true labels:
  - real: `50`
  - synthetic: `50`

Interpretation:

- reviewer agreement is strong enough to count as meaningful human evidence
- the Golden Set process is no longer just scaffolding

## Real-Audit Findings

From the current `unified.csv` image audit summary:

- input rows with images: `5266`
- unique image URLs: `5247`
- downloaded images: `2742`
- reused cached images: `533`
- routed rows at current epsilon: `0`
- routed fraction: `0.0`

This means:

- the local detector and cache-reuse plumbing work at ETL scale
- the current routing threshold is conservative enough that no rows were escalated in this particular run

## Main Wins Over Earlier Iterations

- leakage is removed
- synthetic diversity is broader
- black-image generation failures were explicitly handled
- calibration now succeeds cleanly
- the Golden Set review process is blinded
- human agreement is now measured, not merely planned

## Main Limitation

The benchmark is still:

- synthetic vs real

not yet:

- confirmed real-world scam vs non-scam

So the subsystem is now scientifically cleaner and much more defensible, but final downstream scam-utility comparison still depends on the broader price-vs-image and retrieval evaluation story.
