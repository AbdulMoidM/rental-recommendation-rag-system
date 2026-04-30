# Price Scam Findings: April 6, 2026

This note summarizes the current price-based scam-detection results, including both model-run metrics and the first completed round of human review.

## Core Result

The price model is operational and clearly surfacing some real scam candidates, but it is not yet precise enough to justify immediate hard exclusion without human oversight.

## Modeling Findings

From the current run summary:

- input ETL rows: `5293`
- eligible training/scoring rows after filtering: `2612`
- selected model: `random_forest`
- split strategy: `group_shuffle_split_lineage`
- selected threshold: `2.5 sigma`
- flagged rows: `25`
- flagged rate: `0.00957`

Validation metrics for the selected model:

- MAE: `407.65`
- RMSE: `670.11`
- R²: `0.6295`
- MAPE: `0.1609`

Compared models:

- ElasticNet
- Gradient Boosting
- Random Forest

Random Forest remained the selected model because it produced the best practical validation tradeoff on the current filtered dataset.

## Candidate Queue Findings

The flagged-source mix was:

- Craigslist: `10`
- Kijiji: `7`
- PadMapper: `6`
- Trovit: `2`

This yielded a small queue that was practical for human adjudication.

## Human Review Findings

From `artifacts/price_model/latest/review/price_scam_review_summary.json`:

- reviewed rows: `25`
- labeled `scam`: `10`
- labeled `not_scam`: `9`
- labeled `unsure`: `6`
- resolved rows: `19`
- resolved fraction: `0.76`
- precision among resolved rows: `0.5263`
- scam rate across all reviewed rows: `0.40`
- notes present: `25`

## Interpretation

The price subsystem is useful, but the current threshold is best understood as:

- a review-queue generator

not:

- a final automated exclusion rule

What the human review suggests:

- the queue is finding real suspicious rows
- the model is also catching a meaningful number of false positives
- roommate-style listings and malformed field assumptions remain important failure modes

## Main Wins Over Earlier Iterations

- moved from a rough one-file baseline to a reusable package
- validation now groups by `lineage_id`
- richer location features were added
- outputs are standardized and bucketed cleanly
- the final queue is small enough for practical human review

## Main Limitation

The current threshold is still somewhat aggressive for a pure auto-filtering use case.

The best current production posture is:

- keep price-based scam output as a strong review signal
- annotate retrieval with that signal
- delay hard exclusion until the team either accepts the present precision or reruns a refined threshold sweep
