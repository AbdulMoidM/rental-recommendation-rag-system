# Price-Based Scam Detection Design

This document describes the current implemented design for the price-based rental scam detector.
It reflects the improved model pipeline, the current scoring outputs, and the remaining human-review steps needed before any hard exclusion policy is finalized.

## Objective

The goal of the price-based subsystem is to identify listings whose asking rent is implausibly low relative to comparable rentals.

The current detection idea is:

`structured rental features -> expected monthly price model -> residual analysis -> flag extreme underpricing candidates`

This is intended to surface likely scam listings, bait listings, or obviously broken pricing rows for human review.

## Current Status

The price-based path is implemented and producing a stable candidate queue.

Current state:

- model trains from the latest ETL `unified.csv`
- feature engineering is stronger than the original one-file baseline
- grouped validation is used instead of naive random row splitting
- a thresholded scam candidate queue is written
- outputs are published to GCS under the cleaned `fraud/price_model/` layout
- the current flagged queue has now received a first round of human review

What is still missing is not more core engineering.
It is threshold refinement and final policy-setting based on the reviewed outcomes.

## Data Source

Current input source:

- `gs://big-data-lab-2-project-data-store/etl/published/unified.csv`

The model is trained on ETL output rather than raw source files.
That means it benefits from the ETL cleaning, lineage logic, and structured feature extraction already performed upstream.

## Repository Components

Current price-model implementation lives in:

- `price_scoring/pipeline.py`
  - feature preparation, model training, validation, thresholding, and artifact writing
- `price_scoring/cli.py`
  - command-line entrypoint for training and scoring runs
- `predict_price.py`
  - convenience wrapper for the current pipeline

Current latest local artifacts live under:

- `artifacts/price_model/latest`

## Filtering Before Training

The price model does not train on every row in `unified.csv`.
It first removes rows that are clearly not appropriate for a monthly-price expectation model.

From the current published run summary:

- input rows: `5293`
- eligible rows after filtering: `2612`
- excluded rows: `2681`

Current exclusion summary:

- `short_term_source`: `2465`
- `short_term_property_type`: `11`
- `price_out_of_bounds`: `2279`
- `sqft_out_of_bounds`: `162`
- `beds_out_of_bounds`: `12`
- `bathrooms_out_of_bounds`: `24`
- `manual_review`: `22`

Important note:

- these exclusion counters are rule-hit counts and are not mutually exclusive
- they are best interpreted as why rows were screened out, not as additive bucket totals

## Feature Design

The current model uses a curated feature set rather than blindly feeding the whole ETL schema.

### Numeric features

- `beds`
- `bathrooms`
- `sqft`
- `days_on_market`
- `distance_to_sfu_km`
- `distance_to_ubc_km`
- `distance_to_nearest_skytrain_km`
- `latitude`
- `longitude`

### Categorical features

- `property_type`
- `source`
- `platform`
- `city`
- `has_laundry`
- `pets_policy`
- `postal_prefix`
- `geo_cell`

### Boolean features

- `is_furnished`
- `has_parking`
- `utilities_inc`
- `female_only`
- `senior_only`
- `income_restricted`
- `is_verified`
- `host_is_superhost`

This is a meaningful improvement over the original ad hoc baseline because it:

- uses richer location encoding
- uses structured housing attributes
- avoids obvious schema bloat
- remains interpretable

## Validation Strategy

The improved implementation validates by grouped splitting over `lineage_id`.

Current split strategy:

- `group_shuffle_split_lineage`

Observed split counts:

- train rows: `2089`
- validation rows: `523`
- train groups: `2089`
- validation groups: `523`

This is a stronger validation design than random row splitting because it reduces the risk of near-duplicate listings leaking across train and validation folds.

## Model Comparison

The current pipeline compares multiple regressors and selects the best validation performer among the implemented options.

Compared models:

- `elasticnet`
- `gradient_boosting`
- `random_forest`

### Current validation results

ElasticNet:

- MAE: `465.97`
- RMSE: `724.20`
- R²: `0.5673`
- MAPE: `0.1920`

Gradient Boosting:

- MAE: `417.57`
- RMSE: `662.04`
- R²: `0.6384`
- MAPE: `0.1669`

Random Forest:

- MAE: `407.65`
- RMSE: `670.11`
- R²: `0.6295`
- MAPE: `0.1609`

### Selected model

Current selected model:

- `random_forest`

Reason:

- it produced the best overall validation tradeoff on the current filtered dataset
- especially on MAE and MAPE, which are the most operationally intuitive metrics for rental-price expectation

## Scam Scoring Logic

The current scam detector does not classify scams directly.
It estimates expected rent, computes the residual, and then flags extreme underpricing.

Current selected threshold:

- `2.5 sigma`

Current run summary:

- residual std in log space: `0.2253`
- flagged rows: `25`
- flagged rate: `0.00957`

This means the current review queue is about:

- `0.96%` of scored rows

The current flagged-source mix:

- Craigslist: `10`
- Kijiji: `7`
- PadMapper: `6`
- Trovit: `2`

## Output Artifacts

Current bucket prefix:

- `gs://big-data-lab-2-project-data-store/fraud/price_model/`

Current latest outputs:

- model:
  - `fraud/price_model/latest/model/price_model.joblib`
- candidate outputs:
  - `fraud/price_model/latest/outputs/price_scam_candidates.csv`
  - `fraud/price_model/latest/outputs/scam_review_queue.csv`
  - `fraud/price_model/latest/outputs/scam_filter_list.csv`
- reports:
  - `fraud/price_model/latest/reports/run_summary.json`
  - `fraud/price_model/latest/reports/threshold_experiments.csv`

Historical run snapshots are also stored under:

- `fraud/price_model/historical/<timestamp>/...`

Current latest local artifact layout mirrors that same structure under:

- `artifacts/price_model/latest/model/`
- `artifacts/price_model/latest/outputs/`
- `artifacts/price_model/latest/reports/`

## Human Review Role

Humans are not expected to train the model.
They are expected to adjudicate the flagged candidate rows.

Current intended review file:

- `scam_review_queue.csv`

Human reviewers should decide whether each flagged row is:

- a real scam or exclusion candidate
- a legitimate but unusually cheap listing
- a malformed row or data-quality issue

After that, review-backed metrics can be computed:

- precision of price-based scam flags
- false-positive rate among flagged rows
- confirmed scam yield by source
- comparison versus the AI-image method

### Current human review outcome

From `artifacts/price_model/latest/review/price_scam_review_summary.json`:

- reviewed rows: `25`
- labeled `scam`: `10`
- labeled `not_scam`: `9`
- labeled `unsure`: `6`
- resolved fraction: `0.76`
- precision among resolved rows: `0.5263`
- scam rate across all reviewed rows: `0.40`

Interpretation:

- the current price-based queue is operationally useful because it is surfacing some real scam candidates
- but the current threshold is also still producing a meaningful false-positive burden
- roommate cases, malformed field extraction, and odd but legitimate low-price cases remain important failure modes

## Current Design Choice

The current system should treat price-model scam output as:

- `review_recommended`

not:

- `hard exclude immediately`

Why:

- the model is operationally useful now
- but the threshold is not yet locked against reviewed scam labels
- some extreme underpricing cases may still be real listings, subsidy programs, roommate situations, or malformed rows

So the correct present use is:

- attach the signal
- route to human review
- finalize exclusion policy only after review-backed evaluation

## Wins Over the Earlier Version

Important improvements already made:

- moved from a rough single-script prototype to a real reusable pipeline
- switched from naive random validation to grouped validation by `lineage_id`
- added stronger location features
- standardized outputs and reporting
- cleaned bucket structure
- produced a small, reviewable candidate queue instead of uncontrolled anomaly spam

## Remaining Work

To fully complete the price-based scam subsystem:

1. use the reviewed `25`-row outcome to refine threshold policy if desired
2. decide final policy for confirmed scams:
   - exclude from retrieval
   - or keep as indexed rows with strong scam penalties
3. compare confirmed results against the AI-image scam detector
4. optionally run another reviewed threshold sweep if the team wants a higher-precision queue

At this point the main remaining dependency is policy and comparison work, not major new modeling work.
