# Final LLM + VectorDB Design

This document describes the current design direction for the final retrieval layer that will power the web backend.
It sits on top of the ETL output, the scam-detection subsystems, and the Gemini-backed chat interface.

## Objective

The goal of the final LLM layer is to answer rental questions using retrieval over the curated rental corpus rather than a mock context block.

Target flow:

`ETL curated rentals + scam signals -> vector index -> retrieval -> Gemini answer generation`

This should let the web backend answer user questions using actual rental inventory while remaining aware of scam risk.

## Current State

The VectorDB work has started on branch:

- `feature/vectordb-integration`

Implemented so far:

- local vector-index build script
- local retrieval module in the backend
- backend retrieval path replacing the old pure mock path when an index exists
- scam-signal attachment to rental documents
- frontend copy updated so it no longer claims retrieval is always mocked

What is not being done yet:

- no deployment
- no managed vector database provisioning
- no final hard exclusion policy for scam rows

So the current design should be understood as:

- local vector-index scaffolding and retrieval architecture
- not yet the final deployed serving stack

## Repository Components

Current implementation lives primarily in:

- `web/backend/scripts/build-vector-index.js`
  - builds the local rental index from ETL and scam-signal inputs
- `web/backend/lib/vectorIndex.js`
  - loads the index, embeds queries, scores matches, and formats retrieval context
- `web/backend/server.js`
  - exposes index-aware backend endpoints and chat orchestration
- `web/frontend/components/ChatInterface.tsx`
  - updated frontend copy reflecting real retrieval support
- `web/frontend/app/layout.tsx`
  - updated metadata reflecting the real retrieval path

## Data Sources

### Base retrieval corpus

Current base source:

- `gs://big-data-lab-2-project-data-store/etl/published/unified_rental/unified_rental.csv`

This is the curated ETL output and is the correct retrieval corpus because it is already downstream of:

- source unification
- filtering
- lineage deduplication
- review gating

### Scam-signal sources

Current price-scam source:

- `gs://big-data-lab-2-project-data-store/fraud/price_model/latest/outputs/scam_review_queue.csv`

Current image-scam source:

- `gs://big-data-lab-2-project-data-store/fraud/image_audit/latest/outputs/audit_results.csv`

The current integration design joins these signals onto rental documents by:

- `source_uid`
- fallback to `lineage_id`

Current scam-awareness behavior is:

- the index builder reads the price-scam queue, the cleaned reviewed price labels, and the image-audit results
- those signals are merged into each rental document before embedding/output write
- each indexed rental receives a normalized `scam` metadata block even when the row is not excluded
- retrieval can then annotate, down-rank, or exclude a row based on that block depending on policy flags

## Core Design Decision: Annotate, Don’t Remove Yet

Right now the correct strategy is:

- annotate scam suspicion

not:

- remove suspected scam rows from retrieval

Why:

- manual scam review is not complete yet
- both scam subsystems still need human-backed evaluation
- hard-removing rows now could hide legitimate listings and create premature downstream bias

So the current retrieval contract is:

- keep the rental in the retrieval corpus
- attach `price_scam` and `image_scam` metadata
- allow the backend and final LLM prompt to use those signals for caution, down-ranking, or future filtering

Once human scam review is complete, the system can move to one of two stronger policies:

1. exclude confirmed scams from the index
2. keep them indexed but mark them as strongly discouraged or hidden from default recommendation

## Document Construction

The current index builder converts each curated rental row into one retrieval document.

### Current document identity

- primary document ID:
  - `lineage_id`
- fallback:
  - `source_uid`

### Current document metadata

The index keeps structured metadata such as:

- `source_uid`
- `lineage_id`
- `source`
- `platform`
- `url`
- `price_monthly`
- `property_type`
- `beds`
- `bathrooms`
- `sqft`
- `city`
- `full_address`
- `primary_image`
- `pets_policy`
- `is_furnished`
- `has_parking`
- `utilities_inc`

### Scam metadata block

Each document also carries a `scam` block with:

- overall `status`
- `combined_score`
- `price_model` sub-block
- `image_model` sub-block

Current semantics:

- `status = confirmed_scam` when a reviewed price-scam label marks the listing as scam
- `status = cleared` when a reviewed price-scam label explicitly clears the listing
- `status = review_recommended` when the listing is flagged by the price model or carries a meaningful image-risk signal but does not yet have a reviewed final label
- `status = clear` otherwise

Price-scam fields currently include:

- `flagged`
- `residual_sigma`
- `underpricing_pct`
- `expected_price_monthly`
- `scam_reason`
- `review_label`
- `review_notes`

Image-scam fields currently include:

- `flagged`
- `route_to_api`
- `error_risk`
- `local_positive_prob`

### How Retrieval Uses Scam Metadata

The current VectorDB path is scam-aware at retrieval time, not only at build time.

Current retrieval behavior:

- every match carries the `scam` block into retrieval formatting
- `review_recommended` rows can receive a score penalty so they rank lower than otherwise similar clear rows
- `confirmed_scam` rows can receive a stronger score penalty or be excluded entirely
- policy flags can independently exclude:
  - confirmed scams
  - review-recommended rows
- the formatted retrieval context can surface scam warnings back to Gemini so answer generation remains grounded in those risks

This is why the current system is best described as:

- `annotate by default`
- `penalize suspicious rows during retrieval`
- `optionally exclude confirmed scams once policy is locked`

## Embedding Strategy

The current implementation uses Gemini embeddings to build a local vector index.

Current default embedding model:

- `gemini-embedding-001`

This was chosen because it is supported for `embedContent` in the current environment.

### Build process

Current backend build script:

- `web/backend/scripts/build-vector-index.js`

Current NPM command:

```bash
cd web/backend
npm run build:index
```

The builder:

1. loads `unified_rental.csv`
2. loads the price-scam queue
3. loads the image-audit results
4. joins scam signals onto rental rows
5. builds a compact textual representation of each rental
6. embeds those documents with Gemini
7. writes a local index artifact

### Current local artifact layout

Current default index directory:

- `web/backend/data/vector_index/latest`

Written files:

- `documents.jsonl`
- `embeddings.jsonl`
- `index_metadata.json`

The repo currently tracks only:

- `web/backend/data/vector_index/.gitkeep`

Generated index data itself is intentionally ignored.

This keeps the repo lightweight while still making the build path reproducible from the published ETL and fraud artifacts.

## Retrieval Design

Current backend retrieval module:

- `web/backend/lib/vectorIndex.js`

Current backend server:

- `web/backend/server.js`

### Current runtime behavior

If the local vector index exists:

- the backend embeds the user query
- computes cosine-style similarity via normalized dot product
- selects top-`k` rental matches
- formats a retrieval context block for Gemini

If the index does not exist:

- the backend falls back to a placeholder retrieval message
- and tells the operator to build the index

### Current endpoints

- `/health`
  - now includes vector-index status
- `/api/index-status`
  - reports whether the local index exists
- `/api/chat`
  - uses the local retrieval path when available

## Web Backend Role

The backend remains the orchestration layer between:

- the user query
- retrieval
- Gemini generation

Current system instruction is still intentionally lightweight:

- use retrieved context when relevant
- be transparent when context is incomplete
- keep answers concise and grounded

The final production prompt will likely need to become stronger and more rental-specific once the full retrieval and scam policy are finalized.

## Recommended Final Retrieval Policy

Once manual scam review is complete, the recommended final behavior is:

### Default user-facing retrieval

- exclude confirmed scams from standard recommendation retrieval

### Audit/debug or operator mode

- optionally retain access to scam-flagged rows for diagnostics

### During the current interim stage

- keep suspected scams indexed
- pass scam warnings into retrieval context
- let Gemini answer with caution rather than pretending those rows are already adjudicated

This is the safest policy while the human review loop is still open.

## What Is Already Good

Important wins of the current design:

- retrieval is now connected to real rental inventory instead of generic canned context
- the index is built from curated ETL output, not raw scraper noise
- scam metadata is available at retrieval time
- the design does not overcommit to deleting rows before human review is finished
- the implementation is local and debuggable, which is appropriate before deployment

## Remaining Work

To fully complete the final LLM + VectorDB layer:

1. build the full local index rather than only smoke-test subsets
2. decide whether the long-term store will remain local-file-based or move to a managed VectorDB
3. finalize the response contract between backend retrieval and frontend display
4. decide how retrieved scam signals should surface to users or operators
5. after human scam review is finished:
   - exclude confirmed scams
   - or keep them with explicit penalties and warnings
6. if deployed later, add operational index refresh/update logic tied to ETL publishes

## Honest Current Position

The final LLM design is now clear and partially implemented:

- curated ETL output is the retrieval base
- price and image scam systems feed document-level risk signals
- the backend has a real local retrieval path

What remains is:

- full index build on the production-sized corpus
- final scam-policy decision after manual review
- optional deployment hardening

So the current stage is:

- architecture-established
- local retrieval scaffolding implemented
- final production behavior still awaiting human scam review and policy lock-in
