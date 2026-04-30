# Scam-Aware Rental Recommendation RAG System

End-to-end rental search project for Greater Vancouver. The system turns noisy rental listings into a curated searchable inventory, adds scam-risk signals, and uses grounded retrieval-augmented generation so answers cite real listings instead of giving generic rental advice.

This was built for CMPT 733 Big Data Lab 2 and then cleaned up as a portfolio repo. Most implementation and UI/product design work in this repo is my own.

## Architecture

```text
raw rental sources
  -> stateful ETL
  -> curated unified inventory
  -> listing SQLite DB + vector index
  -> scam-aware RAG backend
  -> Next.js chat/map frontend

price model and image-fraud pipeline attach scam-risk signals to the inventory.
```

## Components

- `data_transform/`: ETL pipeline for source normalization, deterministic extraction, optional LLM enrichment, filtering, lineage, deduplication, validation, and serving DB export.
- `price_scoring/`: structured price anomaly model that creates a small scam-review queue instead of hard-filtering listings.
- `fraud_detection_cascade/`: image-fraud research pipeline using real-vs-synthetic rental imagery, OpenCLIP embeddings, calibration, and audit tooling.
- `web/backend/`: Express API for vector retrieval, listing lookup, Gemini answer generation, prompt contracts, URL handling, and RAG evaluation scripts.
- `web/frontend/`: Next.js chat and map UI.
- `tests/`: focused unit tests for ETL validation, historical seeding, AI extraction, AI judge parsing, and final quality rules.

Generated datasets, raw scrape outputs, CSVs, model artifacts, vector indexes, image caches, build outputs, and local `.env` files are intentionally excluded from Git. Web-scraped rental data is not retained in this repository for platform-compliance, privacy, and data-minimization reasons.

## Design Decisions

- Use stateful ETL instead of one-off scraping so listings can carry stable lineage, first/last seen dates, tombstones, and dedupe history across runs.
- Keep deterministic parsing and validation ahead of LLM enrichment so provider calls are bounded, auditable, and only used where text context can actually improve fields.
- Separate `unified` working output from curated serving artifacts so review-only flags and audit queues do not leak into the product contract.
- Treat price scam detection as a human-review signal, not an automatic exclusion rule, because underpriced listings include real edge cases such as roommates, malformed bedrooms, and partial units.
- Treat image fraud as a research/audit subsystem, not a definitive real-world scam detector, because the benchmark is synthetic-vs-real rather than confirmed scam-vs-safe.
- Use RAG over real listing inventory because rental users need grounded options, URLs, prices, and locations; a base LLM cannot reliably invent valid current listings.
- Keep deployment artifacts disposable. The school Cloud Run and GCS resources are useful for demos, but the repo is designed to stand as the durable portfolio artifact.

## Findings

- ETL produced `5,293` final unified rows from `10,528` input rows.
- Lineage validation ended with duplicate lineage count `0`.
- Manual-review load dropped from `1,918` broad-review rows to `18` blocking review rows after cache-aware reruns and risk-based review routing.
- Cached AI extraction was reused successfully: `345` rows and `609` fields were applied from cache in the validation rerun, with no fresh API calls.
- RAG beat base Gemini on survey URL/product usefulness: LLM judge scored `17` RAG wins vs `2` base wins.
- Two blinded human reviewers preferred RAG over base on `19 / 19` survey prompts.
- Synthetic benchmark URL evaluation showed `93` RAG wins vs `7` base wins.
- Price scam scoring created a `25` row review queue from `2,612` eligible rows; human review labeled `10` as scam, `9` as not scam, and `6` as unsure.
- Image-fraud benchmark reached `0.8712` test accuracy and `0.8571` test F1 on a cleaned real-vs-synthetic benchmark.
- Blinded image-review agreement reached `0.87`, with Cohen's kappa `0.7410`.

## Local Setup

### Python

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Image-fraud experiments use heavier optional dependencies:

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

Important backend variables:

- `GEMINI_API_KEY`: required for live answer generation and embedding/index rebuilds.
- `VECTOR_INDEX_DIR`: local vector index path.
- `VECTOR_LISTING_DB_PATH`: local SQLite listing DB path.
- `VECTOR_*_URI`: optional GCS paths used by the original deployment.

### Frontend

```bash
cd web/frontend
npm install
cp .env.local.example .env.local
npm run dev
```

Set `NEXT_PUBLIC_API_URL` to the backend URL, usually `http://localhost:5000`.

## Checks

```bash
python -m unittest discover -s tests -v
```

```bash
cd web/frontend
npm install
npm run build
```

## Replication

This repository contains source code and small tests, not the scraped rental corpus. A full replication needs:

- API credentials for Gemini and any optional evaluation/provider tools.
- Fresh rental source data gathered in compliance with each source's terms.
- Either a local curated rental CSV or access to replacement object storage paths.
- Local generated artifacts for the backend: `web/backend/data/vector_index/latest/` and `web/backend/data/listing_db/latest/listings.sqlite`.

Minimal code checks:

```bash
python -m unittest discover -s tests -v
cd web/frontend && npm install && npm run build
```

Full local rebuild outline:

ETL:

```bash
python -m data_transform.run_pipeline --use-test-data
python -m data_transform.run_pipeline
```

Price scoring:

```bash
python -m price_scoring.cli --no-upload
```

Image audit:

```bash
python -m fraud_detection_cascade.unified_csv_audit \
  --unified-csv /path/to/unified.csv \
  --artifact-dir fraud_detection_cascade/artifacts/openclip_logreg_full \
  --output-dir fraud_detection_cascade/artifacts/unified_audit_local \
  --epsilon 0.08
```

RAG index:

```bash
cd web/backend
npm run build:index
```

Local app:

```bash
cd web/backend
cp .env.example .env
npm install
npm run start

cd ../frontend
cp .env.local.example .env.local
npm install
npm run dev
```

## Deployment

The original course deployment used:

- Google Cloud Run for frontend/backend
- Google Cloud Storage for ETL and evaluation artifacts
- Gemini API for answer generation and embeddings

Current restored Cloud Run demo:

- Frontend: `https://rental-recommendation-frontend-774734021046.us-west1.run.app`
- Backend health: `https://rental-recommendation-backend-774734021046.us-west1.run.app/health`

These services are still portfolio/demo infrastructure, not a production deployment. If they are down, redeploy from `web/backend/Dockerfile` and `web/frontend/Dockerfile`, then set `NEXT_PUBLIC_API_URL` to the backend Cloud Run URL before building the frontend.

## Privacy

This repo excludes:

- API keys and local `.env` files
- raw scraped rental datasets and CSV exports, including web-scraped listing content
- local GCS-derived artifacts
- vector indexes and listing databases
- generated model outputs and image caches
- reviewer workbooks and unblinded benchmark exports
