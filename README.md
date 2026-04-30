# Scam-Aware Rental Recommendation RAG System

Portfolio-ready version of my CMPT 733 Big Data Lab 2 project: an end-to-end rental intelligence system for Greater Vancouver that combines stateful ETL, scam-risk signals, vector search, and grounded LLM responses over real rental inventory.

The original course deployment used Google Cloud Storage and Cloud Run. Those resources are intentionally treated as temporary, so this repo preserves the source code, design documentation, evaluation writeups, and lightweight fixtures needed to understand or rebuild the system without depending on a live school bucket.

## What I Built

- A stateful Python ETL pipeline that unifies noisy rental listings, validates schemas, tracks lineage, deduplicates listings, and records manual-review decisions.
- A grounded RAG backend that retrieves rental listings from a vector index and asks Gemini to answer with listing-aware context instead of generic rental advice.
- A Next.js frontend for conversational rental search and map-based browsing.
- A price-based scam review model that turns structured listing features into a small human-review queue.
- An image-fraud research pipeline using real-vs-synthetic rental imagery, OpenCLIP embeddings, calibration, and blinded human review.
- Evaluation tooling for ETL quality, RAG-vs-base comparison, URL grounding, and fraud subsystem behavior.

Most of the implementation and product/design work in this portfolio repo is my own. The project was completed in a school setting, so the docs still preserve the broader project framing and empirical findings from the final submission.

## System Overview

```text
Raw rental sources
        |
        v
data_transform/  ->  curated unified rental inventory
        |                    |
        |                    v
        |            listing DB + vector index
        |                    |
        v                    v
price_scoring/       web/backend/ + web/frontend/
        |
        v
fraud_detection_cascade/
```

## Repository Map

- `data_transform/`: ETL orchestration, schema validation, filtering, AI extraction, judge routing, lineage, and serving DB export.
- `price_scoring/`: structured price anomaly model and scam-review queue generation.
- `fraud_detection_cascade/`: image-fraud benchmark, OpenCLIP model training, calibration, and rental-image audit tools.
- `web/backend/`: Express API, vector retrieval, Gemini response generation, benchmark scripts, and prompt contracts.
- `web/frontend/`: Next.js chat and map UI.
- `docs/`: final designs, run findings, metrics, and architecture notes.
- `tests/`: Python tests for ETL quality, AI extraction/judge parsing, historical seeding, and schema validation.
- `presentation_assets/`: small generated diagrams/figures used to explain the system.

Generated datasets, model artifacts, local vector indexes, image caches, build folders, and secret-bearing `.env` files are ignored by Git.

## Portfolio Notes

The live Cloud Run frontend/backend and the `gs://big-data-lab-2-project-data-store` bucket were course infrastructure. They may be deleted, so the repo should be evaluated as a reproducible project archive rather than as a permanently hosted SaaS app.

Recommended ways to present it:

- Link to this repository as the source-of-truth portfolio artifact.
- Use the figures in `presentation_assets/generated/` for screenshots or project writeups.
- Point reviewers to `docs/final_designs/` for architecture and to `docs/findings/` for measured results.
- Mention that full rebuilds require fresh rental source data and API keys, while the checked-in tests and fixtures cover the code-level behavior.

## Key Results

From the final documented runs:

- ETL produced `5,293` final unified rows from `10,528` raw/unified input rows, with duplicate lineage count validated at `0`.
- Manual-review load dropped from `1,918` broad-review rows to `18` blocking review rows after pipeline improvements.
- RAG beat the base Gemini baseline on the survey benchmark for URL/product usefulness: `17` RAG wins vs `2` base wins by LLM judge, and `19 / 19` RAG wins from each blinded human reviewer.
- Synthetic benchmark URL evaluation showed `93` RAG wins vs `7` base wins.
- Price scam scoring produced a `25` row review queue from `2,612` eligible rows; human review labeled `10` as scam, `9` as not scam, and `6` as unsure.
- Image-fraud benchmark reached `0.8712` test accuracy and `0.8571` test F1 on a cleaned real-vs-synthetic benchmark, with blinded human-review agreement of `0.87`.

See:

- `docs/findings/etl/etl_run_findings_20260406.md`
- `docs/findings/llm_eval/rag_eval_findings_20260406.md`
- `docs/findings/price_scam/price_scam_findings_20260406.md`
- `docs/findings/ai_scam/ai_image_findings_20260406.md`

## Local Setup

### Python

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Image-fraud experiments have heavier optional dependencies:

```bash
pip install -r fraud_detection_cascade/requirements.txt
```

### Backend

```bash
cd web/backend
npm install
cp .env.example .env
# set GEMINI_API_KEY in .env
npm run start
```

Important backend environment variables:

- `GEMINI_API_KEY`: required for live answer generation and embedding/index rebuilds.
- `VECTOR_INDEX_DIR`: local vector index path.
- `VECTOR_LISTING_DB_PATH`: local SQLite listing DB path.
- `VECTOR_*_URI`: optional GCS paths used by the original school deployment.

### Frontend

```bash
cd web/frontend
npm install
cp .env.local.example .env.local
npm run dev
```

Set `NEXT_PUBLIC_API_URL` to the backend URL, usually `http://localhost:5000`.

## Running Checks

```bash
python -m unittest discover -s tests -v
```

The tests cover:

- ETL schema validation
- historical seed behavior
- AI extraction gating and cache behavior
- AI judge parsing and cache behavior
- final quality/manual-review rules

Frontend/backend dependency checks:

```bash
cd web/backend && npm install
cd ../frontend && npm install && npm run build
```

## Reproducing Core Components

### Fixture ETL Run

```bash
python -m data_transform.run_pipeline --use-test-data
```

### Full ETL Run

```bash
python -m data_transform.run_pipeline
```

The full path expects raw rental snapshots and state files. In the original course deployment these came from GCS; for portfolio use, provide your own local data/state or update the GCS paths.

### Price Scam Detector

```bash
python -m price_scoring.cli --no-upload
```

Outputs are written under `artifacts/price_model/latest/`, which is intentionally ignored.

### Image Fraud Audit

```bash
python -m fraud_detection_cascade.unified_csv_audit \
  --unified-csv /path/to/unified.csv \
  --artifact-dir fraud_detection_cascade/artifacts/openclip_logreg_full \
  --output-dir fraud_detection_cascade/artifacts/unified_audit_local \
  --epsilon 0.08
```

See `fraud_detection_cascade/README.md` for dataset building, OpenCLIP training, calibration, and audit commands.

### RAG Index Rebuild

```bash
cd web/backend
npm run build:index
```

This requires a source rental CSV and Gemini embedding access. The original `.env.example` still shows the old GCS variables as documentation for the deployment wiring.

## Deployment Status

The original app was deployed with:

- Frontend: Google Cloud Run
- Backend: Google Cloud Run
- Artifact storage: Google Cloud Storage

Those resources are not guaranteed to remain live. For a durable portfolio version, the best next step is to add a short screen recording or static screenshots from the final UI and link them from this README.

## Data And Privacy

This repo intentionally excludes:

- local `.env` files and API keys
- `node_modules/` and Next.js build output
- scraped rental CSVs and raw source dumps
- generated model artifacts and image caches
- local vector indexes and listing SQLite databases
- human-review spreadsheets and unblinded benchmark exports

Small test fixtures and summary documentation are kept so the code remains understandable and testable.
