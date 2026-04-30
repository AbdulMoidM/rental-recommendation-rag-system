# ETL Findings: April 6, 2026 Cache-Only Validation Rerun

This note summarizes the validated findings from the patched ETL rerun that reused current state, historical AI cache, and prior manual-review decisions without making fresh LLM calls.

## Core Result

The ETL is now in a materially stronger operational state than the earlier wide-review workflow.

The patched rerun proved that:

- the pipeline can rerun immediately from current raw/state without fresh LLM calls
- historical AI extraction work was real and reusable
- cached AI applications now surface correctly in final output provenance
- prior manual-review decisions can be reused automatically
- the blocking manual-review queue is now very small

## Key Counts

From `docs/etl_run_metrics_current.md`:

- rows after unify: `10528`
- rows removed by filtering: `1509`
- rows entering lineage dedupe: `9019`
- final unified rows: `5293`
- rows collapsed by dedupe: `3726`
- duplicate lineage groups collapsed: `452`
- audit anomalies: `265`
- quality flags: `1603`
- blocking manual review rows: `18`

Validation outcome:

- `is_valid = true`
- `review_contract_valid = true`
- duplicate lineage count: `0`

## AI Extract Findings

The most important ETL observability win was around cached AI extraction.

Patched rerun extract metrics:

- cache matches: `375`
- accepted legacy cache matches: `103`
- cache-applied rows: `345`
- cache-applied fields: `609`
- fresh API-applied rows: `0`
- fresh API-applied fields: `0`
- skipped by current send-to-AI gate: `8455`

Final-output effect:

- final unified rows carrying `ai_provenance`: `176`

Interpretation:

- earlier ETL reporting understated how much historical AI extraction was actually helping
- the patched ETL now makes those cached applications visible and auditable

## AI Judge Findings

Judge reuse is useful but still incomplete.

- cached judge hits: `111`
- uncached ambiguous rows skipped in cache-only mode: `386`
- fresh judge API rows sent: `0`

Interpretation:

- the cache-only rerun was enough to validate the pipeline and preserve cost
- a full refreshed judge pass would still need provider calls for some ambiguous rows

## Manual Review Findings

Manual-review burden dropped substantially across iterations.

- original broad queue: `1918`
- prior approved final queue: `21`
- current patched rerun queue: `18`

That is:

- `1918 -> 18`
- about `99.1%` reduction from the original broad queue

This is one of the clearest ETL wins in the project.

## Rule-Level Findings

Most frequent review triggers in the current run:

- `missing_unit_details`: `1504`
- `large_dedup_cluster`: `115`
- `anomaly_detected`: `87`
- `missing_primary_image`: `27`
- `high_price_review`: `18`
- `missing_description`: `13`
- `ai_touched`: `7`

Most common recommended actions:

- `keep_with_lower_confidence`: `1530`
- `check_dedupe_cluster`: `47`
- `review_anomaly_context`: `26`
- `verify_price_monthly`: `18`

## Main Takeaway

The ETL is now:

- cache-aware
- historically safe
- much more observable
- much lower-touch for manual review

The main remaining ETL limitation is not pipeline correctness.
It is that judge-cache coverage is still partial if the team wants a fully refreshed ambiguity pass without relying on existing cache.
