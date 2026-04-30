# ETL Run Metrics: Current Cache-Only Validation Rerun

This note records the exact counts from the current ETL validation rerun completed on April 6, 2026.
The rerun was intentionally executed in cache-only mode for both AI extraction and AI judge so no fresh LLM/API calls were required.

## Scope

- raw input path: `data_transform/bootstrap/raw`
- output path: `data_transform/bootstrap/output_final`
- state path: `data_transform/bootstrap/state`
- AI extract mode: cache only
- AI judge mode: cache only
- current manual overrides reused from `state/approved_overrides.csv`
- prior review decisions reused from `output_final/manual_review/review_decisions.csv`

## Historical Safety

Before rerunning, the previous `output_final` and `state` snapshots were copied to:

- `data_transform/bootstrap/historical/local_rerun_backups/20260406T204833Z`

This preserved the one-off historical ETL state before the patched rerun touched current outputs.

## Final Output Counts

- unified rows: `5293`
- tombstones: `0`
- audit anomalies rows: `265`
- quality flags rows: `1603`
- blocking manual review rows after reuse of prior decisions: `18`

Validation remained good:

- `is_valid = true`
- `review_contract_valid = true`
- duplicate lineage count: `0`

## Step Counts

### Step 1: Unify

- rows after unify: `10528`

### Step 3: Filters

- removed non-positive price rows: `1254`
- removed over-cap price rows (`> 20000`): `67`
- removed missing URL rows: `0`
- removed Kijiji commercial office rows: `186`
- removed duplicate `source_uid` survivors: `2`

Total rows removed in Step 3:

- `1509`

Rows entering lineage/dedupe after filtering:

- `9019`

### Step 5: AI Extract

The patched rerun proved that cache reuse is material and that earlier ETL logging had been understating what cache actually applied.

- pending uncached AI rows sent to API: `0`
- cache matches: `375`
- legacy cache matches accepted: `103`
- cache-applied rows: `345`
- cache-applied fields: `609`
- API-applied rows: `0`
- API-applied fields: `0`
- skipped by current send-to-AI gate: `8455`
- skipped because cache-only mode lacked cache: `0`

Important final-output effect:

- final unified rows carrying `ai_provenance`: `176`
- all `176` of those current final rows came from cached AI provenance

This difference between `345` cache-applied source rows and `176` final unified rows is expected because multiple source rows are later collapsed inside lineage deduplication.

### Step 8: Lineage Deduplication

- pre-dedupe rows: `9019`
- post-dedupe rows: `5293`
- rows collapsed by lineage dedupe: `3726`
- duplicate lineage groups collapsed: `452`

### Step 10.5: AI Judge

- cached judge hits: `111`
- uncached ambiguous rows skipped because cache-only mode was enabled: `386`
- fresh judge API rows sent: `0`

This means the current rerun fully avoided new judge API calls, but the judge cache is not yet complete enough to cover every ambiguous row.

## Review Bucket Counts

Using `quality_flags.csv` plus `manual_review_queue.csv`:

- `audit_only`: `1603`
- `human_fixable`: `18`

No `pipeline_bug` rows remained in the current final queue.

## Rule Trigger Counts

Counts below are based on `review_reasons` across `quality_flags.csv` and `manual_review_queue.csv`.

- `missing_unit_details`: `1504`
- `large_dedup_cluster`: `115`
- `anomaly_detected`: `87`
- `missing_primary_image`: `27`
- `high_price_review`: `18`
- `missing_description`: `13`
- `ai_touched`: `7`
- `missing_property_type`: `0`

Most common exact reason combinations:

- `missing_unit_details`: `1379`
- `missing_unit_details|large_dedup_cluster`: `58`
- `large_dedup_cluster`: `47`
- `missing_unit_details|anomaly_detected`: `38`
- `anomaly_detected`: `28`
- `high_price_review`: `16`

Most common recommended actions:

- `keep_with_lower_confidence`: `1530`
- `check_dedupe_cluster`: `47`
- `review_anomaly_context`: `26`
- `verify_price_monthly`: `18`

## Manual Review Story

Broad historical progression:

- original broad manual-review queue: `1918`
- prior approved final queue: `21`
- current patched rerun queue after reuse of prior decisions: `18`

Reduction from the original broad queue to the current queue:

- `1918 -> 18`
- about `99.1%` reduction

Additional reduction from the previously approved final queue:

- `21 -> 18`
- `4` prior review decisions were automatically reused

Reused decisions were written to:

- `data_transform/bootstrap/output_final/manual_review/reused_review_decisions.csv`

## What This Rerun Proved

- The ETL can be rerun immediately from current raw/state without fresh LLM calls.
- Historical AI extraction work was real and reusable.
- Earlier ETL observability was incomplete because cached AI applications were not being surfaced clearly.
- The patched rerun now shows exact cache coverage, dedupe reduction, filter counts, and reused manual-review decisions.

## Current Limitations

- The current `unified.csv` intentionally does not retain review-only columns such as `review_bucket` and `review_reasons`; those remain in `quality_flags.csv` and `manual_review_queue.csv`.
- Judge cache coverage is partial: `111` cached judge decisions were reused, but `386` ambiguous rows would still need provider calls if we wanted a fully refreshed judge pass outside cache-only mode.
