# ETL Design: Current Implemented Workflow

This document describes the ETL pipeline as it is currently implemented in this repository, including the completed one-off historical bootstrap and the recurring stateful transform workflow.

It now reflects the patched cache-aware ETL rerun, the finalized bucket restructure, and the much smaller risk-based manual-review contract that replaced the earlier broad review gate.

## Objective

Build a manual, snapshot-style rental ingestion pipeline that:

- scrapes active listings from public rental sources
- stores raw source snapshots in Google Cloud Storage
- transforms raw source files into a single flat unified dataset
- enriches missing structured fields with deterministic extraction first and Gemini second
- preserves human corrections across runs
- tracks listing history across reposts and cross-posts
- outputs a clean `unified.csv` for downstream use
- can also emit a curated `unified_rental.csv` for downstream VectorDB ingestion after quality review
- minimizes human review by reserving manual approval for high-risk rows rather than all incomplete rows

Current flow:

Recurring flow:

`raw source snapshots -> transform state -> unified.csv + tombstones.csv`

One-off bootstrap flow:

`historical bucket + latest raw snapshot -> seed transform state -> unified_rental.csv + tombstones.csv`

## Current Validated State

The ETL is now in a stronger operational state than the earlier bootstrap iterations.

Current wins over previous iterations:

- bucket layout has been simplified to just `raw/`, `etl/`, and `fraud/`
- historical one-off bootstrap files were preserved and moved under `etl/history/bootstrap_raw/`
- ETL state, latest run artifacts, and published outputs now live in stable dedicated prefixes under `etl/`
- AI extract cache reuse is now visible and auditable instead of being underreported
- cached AI applications now write `ai_provenance` into final `raw_metadata`
- prior manual review decisions are reused automatically
- the manual-review queue was reduced from a broad `1918` rows to a current `18` blocking rows

Current bucket top-level layout:

- `gs://big-data-lab-2-project-data-store/raw/`
- `gs://big-data-lab-2-project-data-store/etl/`
- `gs://big-data-lab-2-project-data-store/fraud/`

## Current Validated ETL Metrics

The latest cache-only ETL validation rerun completed on April 6, 2026 and is summarized in:

- `docs/etl_run_metrics_current.md`

Key counts from that rerun:

- rows after unify: `10528`
- rows removed by filtering: `1509`
- rows entering lineage/dedupe: `9019`
- final unified rows: `5293`
- rows collapsed by dedupe: `3726`
- audit anomalies: `265`
- quality flags: `1603`
- blocking manual review rows after reuse of prior decisions: `18`

AI extract metrics:

- cache matches: `375`
- accepted legacy cache matches: `103`
- cache-applied rows: `345`
- cache-applied fields: `609`
- fresh API extract rows sent in the validation rerun: `0`
- final unified rows containing `ai_provenance`: `176`

AI judge metrics:

- cached judge hits: `111`
- uncached ambiguous rows skipped because the rerun was cache-only: `386`

Rule-level highlights:

- `missing_unit_details`: `1504`
- `large_dedup_cluster`: `115`
- `anomaly_detected`: `87`
- `missing_primary_image`: `27`
- `high_price_review`: `18`

Manual-review progression:

- original broad queue: `1918`
- prior approved final queue: `21`
- current patched rerun queue: `18`

That is about a `99.1%` reduction from the original broad queue.

## Phase 1: Extraction and Raw Load

### Sources

- Kijiji
- PadMapper
- Trovit
- REW
- Craigslist
- Airbnb remains an input to transform, not a newly maintained scraper in this repo

Airbnb raw data is provided as `raw/airbnb/all_rentals.csv` from the legacy scraper maintained outside this repo.
During the naming transition, the transform loader may also accept the older local filename `raw_airbnb_airbnb_all_rentals.csv`.

### Execution

- manual command-line runs
- typical date window defaults to February 1st through today
- overwrite-style snapshots for maintained rental scrapers

### Scraper responsibilities

Each scraper should stay simple and source-faithful:

- collect source-native listing fields
- normalize relative dates into `YYYY-MM-DD` where possible
- normalize whitespace / strip newlines from long text fields
- extract a canonical listing URL and a primary image URL
- write one flat raw CSV per source
- upload that file to GCS, overwriting the previous source snapshot

The scraper should not be responsible for:

- cross-source deduplication
- history tracking
- lineage inference
- tombstone generation
- price-change history
- AI extraction
- manual review logic

### Raw bucket layout

Raw files are stored under:

`gs://big-data-lab-2-project-data-store/raw/`

Current examples:

- `raw/kijiji/all_rentals.csv`
- `raw/PadMapper/all_rentals.csv`
- `raw/trovit/all_rentals.csv`
- `raw/rew/rew_rentals.csv`
- `raw/craigslist/all_rentals.csv`
- `raw/airbnb/all_rentals.csv`

### Credentials

Google Cloud access uses Application Default Credentials or the service account JSON configured through `GOOGLE_APPLICATION_CREDENTIALS`.

## Phase 2: Transform, History, Enrichment, Review

### Transform state

The transform stage maintains persistent state outside the raw snapshots.

Current state files:

- `listing_registry.parquet`
- `approved_overrides.csv`
- `expired_rentals.parquet`
- `ai_cache.json`
- `judge_cache.json`

Implementation note:

- parquet-backed state requires a parquet engine such as `pyarrow`

Recommended bucket location:

`gs://big-data-lab-2-project-data-store/etl/state`

These files are downloaded at the start of a transform run and uploaded back after a successful run.

### Historical bootstrap status

Historical GCS files were used for a one-time bootstrap only.

Current historical bucket layout used by the bootstrap:

- `etl/history/bootstrap_raw/kijiji_historical.csv`
- `etl/history/bootstrap_raw/craigslist_historical.csv`
- `etl/history/bootstrap_raw/PadMapper_historical.csv`
- `etl/history/bootstrap_raw/rew_historical.csv`
- `etl/history/bootstrap_raw/trovit_historical.csv`

Current bootstrap helper:

- `temp/bootstrap_unified_from_historical.py`

That bootstrap:

- downloads the latest raw snapshot
- downloads the flat historical CSVs
- seeds `listing_registry.parquet` for the current active listings
- runs the normal pipeline
- validates the outputs
- uploads curated publish files to `etl/published/unified_rental/`
- uploads latest validation/review/log artifacts to `etl/state/last_run_artifacts/`

After the bootstrap completes successfully, the recurring pipeline does not require the historical bucket anymore.

### Identity model

Two identities will be maintained:

- `source_uid`
- `lineage_id`

`source_uid`:

- exact listing identity
- stable hash of source platform plus source listing ID if present, otherwise normalized URL
- used for cache keys, override keys, and exact-listing tracking

`lineage_id`:

- inferred identity for the same real-world unit across reposts and cross-posts
- used for historical tracking and dedupe grouping
- computed in transform, not in the scraper
- should be driven primarily by stable listing characteristics such as address / coordinates and description similarity
- should not use price as a defining identity field, because price is allowed to change over time within the same listing lineage

Why `lineage_id` belongs in transform:

- it depends on normalized address, price, text similarity, and other derived features
- it is an inferred identity, not a source-native field

### Lineage computation strategy

`lineage_id` computation should be deterministic and conservative.
The goal is to group probable same-unit listings without aggressively collapsing nearby but distinct rentals.

Recommended candidate-generation signals:

- normalized address match when available
- coordinate proximity using Haversine distance
- normalized title / description similarity
- matching or near-matching `beds`, `bathrooms`, and `sqft` when present
- platform-specific source clues such as listing ID reuse

Recommended initial rules:

- exact normalized address match can create an immediate candidate pair
- otherwise require coordinates within `0.2 km` for a strong candidate, or within `1.0 km` plus high text similarity
- require `rapidfuzz` text similarity of at least `90` on normalized title + description for weak-address matches
- treat large conflicts in `beds` or `sqft` as a block unless other evidence is extremely strong
- do not require price equality; use price only as a supporting signal

Recommended implementation approach:

- use `rapidfuzz` for text similarity
- use Haversine distance for coordinate comparison
- build candidate edges conservatively
- compute `lineage_id` from connected components over accepted candidate edges

If `rapidfuzz` is unavailable in a local environment, a deterministic fallback string-similarity implementation is acceptable for development, but `rapidfuzz` remains the intended production dependency.

If we later need stronger matching, embeddings can be added as an optional refinement step, but the baseline implementation should remain deterministic and explainable.

### First-seen history

`first_seen_at` will be tracked in transform state, not in the scraper.

Recommended logic:

- if `source_uid` already exists in the registry, preserve the old `first_seen_at`
- otherwise, if the row matches an existing `lineage_id`, inherit that `first_seen_at`
- otherwise, initialize `first_seen_at = run date`

Other tracked lifecycle fields:

- `last_seen_at`
- `expired_at`
- `status`
- `price_changed_at`
- `price_dropped`

`days_on_market` should eventually be computed from `first_seen_at`, not directly from `date_posted`.

### Execution flow

Current transform order:

1. `load_raw_sources`
2. `load_transform_state`
3. `unify`
4. `deterministic_extract`
5. `filter`
6. `optional_geocode`
7. `apply_approved_overrides`
8. `ai_extract`
9. `upload_ai_cache`
10. `reapply_approved_overrides`
11. `compute_lineage`
12. `deduplicate`
13. `update_registry_and_expired`
14. `emit_tombstones`
15. `anomaly_detection`
16. `quality_review`
17. `manual_review_gate`
18. `write_outputs`
19. `upload current outputs and state`
20. `archive a historical snapshot of the published run`

Pipeline entrypoint:

```bash
python -m data_transform.run_pipeline
```

Implementation note:

- missing source files should be treated as empty inputs rather than fatal errors, so partial source availability does not block the whole transform run
- current live-scale lineage computation uses conservative address/geo blocking before pairwise matching, so the recurring pipeline remains practical on multi-thousand-row snapshots

## Unified Schema

The unified output remains a flat wide CSV intended for downstream ranking and vector indexing.

Current key fields in the final output:

- `source_uid`
- `lineage_id`
- `source`
- `platform`
- `url`
- `price_monthly`
- `property_type`
- `description`
- `beds`
- `bathrooms`
- `sqft`
- `is_furnished`
- `has_parking`
- `utilities_inc`
- `has_laundry`
- `pets_policy`
- `floor`
- `date_posted`
- `first_seen_at`
- `last_seen_at`
- `days_on_market`
- `price_dropped`
- `previous_price_monthly`
- `primary_image`
- `manual_review`
- `is_verified`
- `host_is_superhost`
- `review_score`
- `num_reviews`
- `city`
- `address`
- `unit_number`
- `postal_code`
- `latitude`
- `longitude`
- `full_address`
- `distance_to_sfu_km`
- `distance_to_ubc_km`
- `distance_to_nearest_skytrain_km`
- restriction flags such as `female_only`, `senior_only`, `income_restricted`
- `raw_metadata`

Additional review-only fields may be present in `manual_review_queue.csv`, such as:

- `review_reasons`
- `exclude_from_unified_rental`

### `raw_metadata`

We want a richer `raw_metadata` field than the current lightweight dict.

Current contents:

- normalized original raw row
- source filename
- scraper name / version when available
- ingestion warnings
- duplicate membership URLs
- AI provenance
- manual override provenance

For CSV output this can be stored as a JSON string column. If we later move to a database, the same field can become JSON/JSONB.

## Address and Coordinates

Current coordinate logic is hybrid:

- preserve raw coordinates when the source already provides them
- parse `city`, `address`, `unit_number`, and `postal_code` where possible
- optionally geocode missing coordinates from parsed address components using `--geocode`

Geocoding remains optional because it is slower and depends on external service availability.

## Deterministic Extraction

Regex extraction should continue to fill missing values for:

- `beds`
- `bathrooms`
- `sqft`
- `floor`
- `is_furnished`
- `utilities_inc`
- `has_parking`
- `has_laundry`
- `pets_policy`

Additional deterministic features to add where feasible:

- transit mentions
- school / campus proximity mentions
- restriction phrases

## Hard Filters

The agreed direction is conservative filtering to avoid throwing away useful inventory too early.

Baseline filters:

- remove rows with `price <= 0`
- remove rows with `price > 20000`
- remove obvious non-rental categories such as Kijiji `commercial office space`
- remove rows missing URL

Additional aggressive filters should only be added if they are clearly safe, otherwise rows should remain and be handled by downstream ranking or manual review.

## Gemini Enrichment

### Trigger

Gemini enrichment runs only when requested:

```bash
python -m data_transform.run_pipeline --ai_provider gemini
```

### Runtime and credentials

The ETL pipeline should call Gemini natively from Python.

The key/model configuration should still come from:

`web/backend/.env`

Expected keys:

- `GEMINI_API_KEY`
- `GEMINI_MODEL` or `GEMINI_ETL_MODEL`

The ETL path should read the same `.env` file directly from Python rather than using a Node bridge.

### Rate limits and retries

The Python Gemini integration should be designed for long manual runs, not optimistic best-case throughput.

Required protections:

- bounded batch sizes
- request chunking rather than unbounded parallel fan-out
- exponential backoff with jitter on transient failures and rate limits
- resumable cache writes after each successful batch
- fail-safe behavior that preserves transform state even if AI enrichment stops midway

The goal is for a heavy weekly run to degrade gracefully instead of crashing and leaving state inconsistent.

### Token-minimization strategy

Gemini usage should be optimized by:

- batching multiple listings into one request
- only sending rows that still have unresolved structured fields from the bounded ETL extraction set:
  - `property_type`
  - `beds`
  - `bathrooms`
  - `sqft`
  - `pets_policy`
- only sending compact row context:
  - source
  - property type
  - price
  - title
  - description
  - missing field list
- truncating very long descriptions
- requiring strict JSON output
- requiring short evidence strings for every non-null extracted field
- caching results by contract version plus `source_uid` plus exact text fingerprint
- skipping re-extraction when the cached row is unchanged under the same extraction contract

### AI output policy

Gemini is used only to fill missing structured fields, not to rewrite the listing description.

Gemini extraction does not automatically create human work by itself.
Instead:

- AI provenance is stored in `raw_metadata`
- critical AI-filled fields can become judge candidates
- only rows ultimately classified as `human_fixable` or `pipeline_bug` enter `manual_review_queue.csv`

## OpenAI Judge

### Role

OpenAI is the canonical second LLM in the current ETL design.
It is used only as a judge/categorizer for ambiguous rows after deterministic quality routing.

OpenAI does not fill listing fields.
Its job is to classify ambiguous rows into exactly one of:

- `audit_only`
- `human_fixable`
- `pipeline_bug`

### Trigger

The judge runs only when requested:

```bash
python -m data_transform.run_pipeline --judge-provider openai
```

### Output contract

For each ambiguous row, the judge returns strict JSON with:

- `review_bucket`
- `recommended_action`
- `judge_reason`
- `confidence`

The judge is not used for obvious cases.
It is reserved for the ambiguous middle so that deterministic rules continue to handle clear `audit_only`, `human_fixable`, and `pipeline_bug` cases directly.

## Manual Review Loop

Human review must survive across runs.

Current review files:

- `manual_review_queue.csv`
- `approved_overrides.csv`
- `quality_flags.csv`
- `review_decisions.csv`

Workflow:

1. pipeline writes `manual_review_queue.csv`
2. a human reviews suspect rows
3. approved corrections are copied into `approved_overrides.csv`
4. future runs load `approved_overrides.csv` before AI extraction
5. approved overrides are reapplied again after AI extraction as the last-write-wins source of truth

This prevents corrected Gemini mistakes from being reintroduced by cache or future re-extraction.

`approved_overrides.csv` should be keyed by `source_uid`.

Suggested columns:

- `source_uid`
- override fields such as `beds`, `bathrooms`, `sqft`, `pets_policy`, etc.
- `approved_by`
- `approved_at`
- `notes`

Current persisted review artifacts:

- live transform state:
  - `etl/stateapproved_overrides.csv`
  - `etl/stateai_cache.json`
  - `etl/statejudge_cache.json`
- latest run artifacts:
  - `etl/state/last_run_artifacts/manual_review_queue.csv`
  - `etl/state/last_run_artifacts/quality_flags.csv`
  - `etl/state/last_run_artifacts/validation_report.json`
  - `etl/state/last_run_artifacts/audit_anomalies.csv`
  - `etl/state/last_run_artifacts/run.log`
  - `etl/state/last_run_artifacts/review/review_decisions.csv`
  - `etl/state/last_run_artifacts/review/review_summary.csv`
  - `etl/state/last_run_artifacts/review/approved_overrides_snapshot.csv`
- historical published-run snapshot:
  - `etl/history/unified_runs/<timestamp>/...`

### Why the manual step exists

The manual step exists to catch high-impact transform mistakes before shipping a curated downstream file.
It is not meant to force a human to fill every missing field.

The main risks that justify manual review are:

- AI-enriched rows where the generated value could be wrong
- destructive exclusion decisions that would remove a valid listing from `unified_rental.csv`
- ambiguous dedupe or lineage merges that could collapse distinct units into one row
- severe critical-field anomalies such as obviously wrong price, location, or property type
- state-carryover issues where historical or override application appears inconsistent

### Review design iterations

#### Iteration 1: Broad quality gate

The first implemented review gate treated many conservative quality issues as manual-review triggers.

Examples:

- missing property type
- missing description
- missing primary image
- missing unit details
- anomaly detection hits
- low-signal listings with weak media/details
- large dedup clusters

This was useful as a safety-first bootstrap, but it was too broad for steady-state operations.

Observed outcome on the bootstrap run:

- `1918` manual review rows out of `5293` source unified rows
- `1561` of those were `missing_unit_details`
- only `18` rows were actually excluded from the curated output

Conclusion:

- the broad gate surfaced useful quality signals
- but it mixed "interesting to audit" with "must stop for human approval"
- that level of queue size is not sustainable for recurring runs

#### Iteration 2: Risk-based review gate

The next review design should reduce manual workload by at least `90%` relative to the broad gate.
On a similar run, that means targeting fewer than roughly `190` review rows, and ideally much lower.

Core design change:

- separate `quality flags` from `manual approval gates`
- keep broad quality diagnostics for audit and scoring
- stop the pipeline only for high-risk rows that can materially harm the curated output

Under this design:

- `manual_review_queue.csv` contains only rows requiring human action
- non-blocking issues move to `quality_flags.csv` or remain as row-level flags in `unified.csv`
- `approved_overrides.csv` remains the persistent human correction layer

#### Iteration 3: Bounded extractability gate for LLM 1

The first bounded LLM 1 attempt was still too permissive on real data.
Even with a limited field set, many rows remained publishable, text-rich, and partially incomplete, which caused Gemini extraction to expand far beyond the intended scope.

The next iteration adds a stricter extractability gate before Gemini is called.

LLM 1 should run only when all of the following are true:

- the row is otherwise publishable
- at least `2` bounded extraction fields are still missing
- the source text meets the minimum context threshold
- the text appears likely to contain extractable evidence for at least one missing field

Bounded extraction fields remain:

- `property_type`
- `beds`
- `bathrooms`
- `sqft`
- `pets_policy`

Likely evidence examples:

- `1 bed`, `2 bedroom`, `1 bath`
- `700 sqft`, `square feet`
- `studio`, `basement suite`, `room`
- `pet friendly`, `no pets`, `pets allowed`

This iteration is meant to reduce unnecessary Gemini calls before the judge stage.
The OpenAI judge still runs later on ambiguous rows, but it cannot reduce extractor cost after those Gemini calls have already happened.

#### Iteration 4: Post-judge normalization for non-actionable anomaly rows

The first OpenAI-judge preflight reduced the review queue substantially, but it still over-escalated rows where the only issues were non-actionable quality signals.

Observed issue:

- anomaly-only rows were frequently marked `human_fixable`
- `missing_unit_details + anomaly_detected` rows were often still escalated even when a human would have little to add
- this kept the manual queue larger than necessary despite the new three-bucket contract

Current normalization rule:

- if a row is in a manual bucket but its reasons are only drawn from:
  - `anomaly_detected`
  - `missing_unit_details`
  - `large_dedup_cluster`
- then that row is normalized back to `audit_only`

Why this is safe:

- these rows remain visible in `quality_flags.csv`
- they still carry their anomaly or dedupe signals
- they no longer create blocking human work when there is no clear corrective action

This iteration keeps the judge for ambiguous high-value cases, but adds a deterministic final guardrail so the human queue remains focused on actionable corrections and real pipeline issues.

Observed outcome after the current patched rerun:

- original broad manual queue: `1918` rows
- stabilized preflight manual queue: `23` rows
- prior approved final queue: `21` rows
- current patched rerun queue after reuse of prior decisions: `18` rows
- reduction from original to current: about `99.1%`

The remaining manual rows are now concentrated in a very small set of genuinely high-value checks, mainly:

- `high_price_review`
- a few `missing_property_type`
- a handful of mixed anomaly/high-price rows

#### Current locked design

The current implementation freezes the review contract to exactly three review buckets:

- `audit_only`
- `human_fixable`
- `pipeline_bug`

Current rules:

- `audit_only` rows are written to `quality_flags.csv` and never block export
- `human_fixable` rows are written to `manual_review_queue.csv` and block curated export until approved
- `pipeline_bug` rows are written to `manual_review_queue.csv` and block curated export until fixed or explicitly approved

The canonical ETL run should follow a strict preflight workflow:

1. run a preflight ETL into a trial output folder
2. confirm validation passes and the manual queue is within the expected target
3. rerun unchanged code for the canonical output

If a runtime error, quota error, schema mismatch, cache mismatch, or unexpected queue explosion occurs during execution, the run should stop immediately.
The plan must not be changed on the fly during that execution attempt.

Current publish behavior after approval:

- current active files are uploaded to:
  - `gs://big-data-lab-2-project-data-store/etl/published/unified.csv`
  - `gs://big-data-lab-2-project-data-store/etl/published/tombstones.csv`
- current curated reviewed files are uploaded to:
  - `gs://big-data-lab-2-project-data-store/etl/published/unified_rental/unified_rental.csv`
  - `gs://big-data-lab-2-project-data-store/etl/published/unified_rental/tombstones.csv`
- latest run artifacts are uploaded to:
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/validation_report.json`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/quality_flags.csv`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/manual_review_queue.csv`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/audit_anomalies.csv`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/run.log`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/review/review_decisions.csv`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/review/review_summary.csv`
  - `gs://big-data-lab-2-project-data-store/etl/state/last_run_artifacts/review/approved_overrides_snapshot.csv`
- the same run is also archived under:
  - `gs://big-data-lab-2-project-data-store/etl/history/unified_runs/<timestamp>/...`

That historical archive is now the durable log/snapshot mechanism for published outputs, so the system does not depend on local-only run logs.

### Current high-risk manual review triggers

Manual review is currently reserved for rows meeting one or more of these conditions:

- AI touched a critical field and the result conflicts with deterministic extraction, prior approved override, or strong source evidence
- the row is about to be excluded from `unified_rental.csv`, but the exclusion looks recoverable
- dedupe or lineage logic is uncertain enough that the surviving row may represent the wrong unit
- a severe anomaly affects a critical field such as price, location, property type, or image/url integrity
- historical carryover creates a suspicious state transition such as implausible price history or lineage reassignment

Examples of high-risk review candidates:

- a Trovit row with missing `property_type` but otherwise valid listing data
- a REW row with parsed monthly price that looks off by an order of magnitude
- a dedupe cluster where members disagree on beds/baths/address in ways that suggest over-merging
- an AI-enriched row where Gemini fills `beds = 3` but deterministic extraction or source text strongly suggests `1`

### Current non-blocking quality flags

These issues are important for quality scoring and downstream ranking, but they should not by themselves block the pipeline:

- `missing_unit_details` alone
- `missing_primary_image` alone
- `missing_description` alone when the row still has image and location signals
- generic anomaly flags without a critical-field conflict
- large dedup cluster membership without conflicting evidence
- sparse rows that are still publishable and not clearly wrong

These cases should be written to audit outputs and may lower a listing-quality score, but they should not automatically become human work.

### Publishability contract for `unified_rental.csv`

The curated file should optimize for "safe to ship" rather than "fully complete."

A row should generally remain eligible for `unified_rental.csv` if it has:

- valid `source_uid`, `lineage_id`, `source`, and `url`
- a plausible monthly price
- at least one location signal such as `full_address`, parsed address parts, city, or coordinates
- at least one user-facing content signal such as description text or primary image
- no unresolved high-risk conflicts from AI, dedupe, or critical anomalies

Important consequence:

- `property_type` can fall back to `unknown` or a coarse source-derived value instead of forcing exclusion
- missing beds/baths/sqft should usually reduce quality score, not create manual work

### Current review gate behavior

Manual review is currently an explicit stage for the shipping workflow.

Current behavior:

- the pipeline writes `manual_review_queue.csv`
- if manual review rows exist and the operator has not approved review yet, the run stops before upload
- the operator reviews `manual_review_queue.csv`
- the operator records corrections in `approved_overrides.csv`
- the operator reruns with explicit approval

This gate is the current implemented behavior.
The queue threshold has already been tightened by the shipped risk-based routing and post-judge normalization steps described above.

Current approval commands:

- bootstrap first pass: `python temp/bootstrap_unified_from_historical.py --upload`
- bootstrap approval pass: `python temp/bootstrap_unified_from_historical.py --upload --approve-review`
- recurring first pass: `python -m data_transform.run_pipeline --require-review-approval`
- recurring approval pass: `python -m data_transform.run_pipeline --require-review-approval --approve-review --upload-state --upload-outputs`

## Deduplication

Deduplication is required before VectorDB ingestion so the same unit is not recommended multiple times.

### Role of `lineage_id`

`lineage_id` is used to group likely same-unit listings across sources and reposts.
It is not the only dedupe rule; it is the grouping key for dedupe decisions.
Price should be treated as a mutable attribute within a `lineage_id`, not as part of the identity definition.

### Dedup strategy

Within a `lineage_id` group, dedupe should consider:

- location / coordinate proximity
- same or near-same price as a supporting signal, not a required identity condition
- high description similarity
- beds / sqft / property-type consistency

### Resolution policy

When multiple rows represent the same unit, keep the row with the best overall quality:

1. richest structured completeness
2. longest useful description
3. latest posting date

The surviving row should preserve all member URLs and source IDs inside `raw_metadata`.

## Price Change Signals

Deduplication and lineage tracking should preserve useful market signals, not erase them.

Within a `lineage_id`, if the current listing price differs from an earlier observed price, the pipeline should preserve that information in transform state and expose a compact signal in the final output.

This is a transform concern, not a scraper concern. Scrapers should continue to capture the currently visible source price only.

Recommended fields:

- `previous_price_monthly`
- `price_dropped`
- `price_changed_at`

This keeps the final row clean while still surfacing whether a listing became cheaper over time.

## VectorDB Deletion Signals

Because the VectorDB should not keep expired apartments, the transform pipeline must emit explicit deletion instructions in addition to the active snapshot.

Current output:

- `tombstones.csv`

Recommended contents:

- `lineage_id`
- `expired_at`
- `reason`

Typical use:

- `unified.csv` drives upserts into the VectorDB
- `tombstones.csv` drives deletes from the VectorDB

Tombstones should be emitted at the `lineage_id` level for VectorDB deletion.
A single expired `source_uid` should not trigger a VectorDB delete if another listing in the same `lineage_id` remains active.
Per-source expiration can still be tracked in `listing_registry.parquet` and `expired_rentals.parquet`.

## Curated Unified Rental Output

The standard recurring pipeline writes:

- `unified.csv`
- `tombstones.csv`
- `manual_review_queue.csv`
- `audit_anomalies.csv`
- `quality_flags.csv`
- `validation_report.json`

The reviewed publish step additionally uploads:

- `unified_rental.csv`

`unified_rental.csv` is now the curated published copy of the reviewed `unified.csv`, stored under `etl/published/unified_rental/`.
Validation, audit, and review artifacts live under `etl/state/last_run_artifacts/`, while historical published snapshots are stored under `etl/history/unified_runs/`.

Observed current validated-run counts:

- `5293` unified rows
- `0` tombstones
- `18` blocking manual-review rows
- `375` extractor cache matches
- `345` cache-applied extraction rows
- `176` final unified rows carrying `ai_provenance`
- `111` judge cache hits

## Output Files

Transform outputs should include:

- `Step_1_Unified.csv`
- `Step_2_Regex.csv`
- `Step_3_Filter.csv`
- `Step_4_AI.csv`
- `manual_review_queue.csv`
- `quality_flags.csv`
- `unified.csv`
- `tombstones.csv`
- `audit_anomalies.csv`
- `validation_report.json`

The approved publish path also writes and/or uploads:

- `unified_rental.csv`
- `review/review_decisions.csv`
- `review/review_summary.csv`
- `review/approved_overrides_snapshot.csv`

`unified.csv` should be the recurring active snapshot.
Debug-only fields like anomaly flags/scores should stay in audit files, not in final production output.
In the current implementation direction, anomaly detection is audit-only and should not silently remove live rows from `unified.csv`, because that could create false expirations and incorrect tombstones.

In the current implementation, `unified_rental.csv` is the stricter curated shipping file, while `unified.csv` remains the broader recurring active snapshot.

In the current locked design, broad non-blocking quality issues already move to `quality_flags.csv` instead of inflating `manual_review_queue.csv`.
The manual-review queue remains the smaller action-oriented subset that truly requires human approval.

## Schema Validation and Testing

Because the pipeline spans multiple sources and many transformation stages, the project should validate its intermediate and final schemas explicitly.

Recommended validation approach:

- define a typed unified-row contract using `pydantic` models or an equivalent schema validator
- validate required columns and data types before writing `unified.csv`
- validate auxiliary outputs such as `manual_review_queue.csv` and `tombstones.csv`
- fail loudly on schema drift rather than silently producing malformed output

Recommended test coverage:

- unit tests for source-specific normalize/unify logic
- unit tests for deterministic extractors
- unit tests for lineage matching and dedup rules
- fixture-based integration tests for the full transform pipeline
- regression tests for expected output columns and key invariants such as no duplicate final `lineage_id` rows

Current implemented coverage includes:

- lineage grouping tests
- historical seed-registry tests
- final schema validation tests
- quality-review rule tests
- AI extract gating/cache tests
- AI judge parsing/cache tests

Current final-output validation checks include:

- required columns present
- no duplicate final `lineage_id`
- no duplicate `source_uid`
- no nonpositive monthly prices
- no monthly prices above the hard cap
- no negative `days_on_market`
- no `first_seen_at > last_seen_at`
- no out-of-range latitude/longitude
- no `price_dropped = TRUE` rows missing `previous_price_monthly`

## Tombstones

`tombstones.csv` is always generated by the transform pipeline because expiration tracking is part of the state model.

Operationally, tombstones become necessary once the VectorDB is live and consuming delete signals.
Before that, they are still useful as a validation and auditing artifact, but they are not yet a required downstream input.

## Chosen Simplifications / Foregone for Now

The following are still intentionally out of scope for this version:

- no SQL database or `unified_rentals` / `expired_rentals` tables
- no BigQuery / PostgreSQL load step
- no DB-driven UPSERT / DELETE archival workflow
- no database-backed teammate approval interface
- no GCS lockfile workflow yet for preventing concurrent manual runs
- no attempt to fully reconstruct a listing’s true landlord-side chronology from platform bumping behavior

The current strategy is:

- snapshot raw files in GCS
- maintain transform state files in GCS
- use historical files only for the completed one-off bootstrap
- run recurring transforms from fresh raw overwrites plus transform state only
- produce `unified.csv` as the recurring active dataset
- produce `unified_rental.csv` as the curated bootstrap shipping file
- persist latest review/validation/log artifacts under `etl/state/last_run_artifacts/`
- persist published historical snapshots under `etl/history/unified_runs/<timestamp>/...`
- rely on stable cache contracts for `ai_cache.json` and `judge_cache.json` so unchanged reruns stay cheaper
