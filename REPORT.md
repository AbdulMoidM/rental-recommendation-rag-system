# Big Dataverse: Scam-Aware Rental Recommendation with Grounded RAG

## Project Title

**Big Dataverse: Scam-Aware Rental Recommendation with Grounded RAG**

## Motivation and Background

Rental search is a strong real-world testbed for modern data science because it combines messy public data, operational constraints, trust and safety concerns, and a user-facing LLM product. Renters care because the marketplace is full of duplicates, missing details, stale listings, reposted units, and scams. A recommendation system built on low-quality inventory can waste time, mislead users, and surface risky listings as if they were equally trustworthy.

This project also matters beyond rentals. For data scientists, it is a practical example of how multiple data problems must be solved together rather than in isolation. A useful rental assistant needs schema unification, entity resolution, stateful ETL, bounded enrichment, fraud-aware labeling, and retrieval evaluation, all working as one system. For LLM users and builders, it addresses a broader question: when does retrieval-augmented generation actually improve a product, and what kind of cleaned, reviewable pipeline is required before an LLM can be trusted to answer real user questions?

Related work exists for each component. ETL and entity-resolution systems study normalization, deduplication, and record linkage across noisy sources. Fraud-detection work often focuses either on structured anomalies or image-based signals. RAG research focuses on grounding generated answers in retrieved evidence. Our contribution was to combine these ideas into one end-to-end data product where ETL, fraud signals, and retrieval reinforce one another and where the final user-facing behavior is evaluated directly.

## Problem Statement

Our core question was broader than whether we could build a rental chatbot. We wanted to know whether we could build a trustworthy rental intelligence system: one that helps renters find grounded recommendations, gives data scientists a realistic end-to-end pipeline, and gives LLM builders a concrete example of when retrieval over curated data actually improves a product.

That question broke into three linked challenges. First, we had to make the data usable: public rental listings come from heterogeneous sources, use inconsistent schemas, contain missing structured fields, and often include reposts and cross-posts for the same unit. Second, we had to make the data trustworthy: that meant enriching missing information without turning the pipeline into an unbounded LLM workflow, and adding scam-awareness signals without overstating what those models could prove. Third, we had to make the final product measurable: it was not enough to say that RAG felt better; we needed to test whether grounded RAG over curated rental inventory improved answer quality and URL usefulness compared with a plain Gemini baseline.

These challenges depend on one another. Better retrieval depends on better ETL. Fraud awareness depends on consistent listing identity and usable structured fields. Human review has to stay small enough to be practical, and LLM usage has to stay bounded enough to be affordable and reproducible. The project was therefore not about building one strong model in isolation, but about designing an end-to-end system in which cleaned data, bounded AI use, fraud-aware labeling, and grounded evaluation support one another.

## Data Science Pipeline

Our pipeline begins with raw rental snapshots from Kijiji, PadMapper, Trovit, REW, Craigslist, and Airbnb. Each maintained scraper writes source-faithful flat files, while Google Cloud Storage stores both the raw snapshots and the ETL state used across runs.

The ETL is stateful, meaning it does not start from scratch every time. Instead, it reuses persistent state such as the listing registry, human-approved overrides, expiration history, the AI extraction cache, and the judge cache. This lets the pipeline preserve listing history, price updates, and prior review decisions rather than recomputing everything from zero.

The transform stage first unifies all raw rows into a single schema. Deterministic extraction then fills obvious structured fields directly from listing text, and filtering removes clearly invalid rows. After that, the pipeline computes lineage, our conservative clustering step for listings that likely refer to the same real rental unit across reposts and cross-posts. Deduplication then collapses those repeated listings into one final row for downstream use while preserving useful history such as price changes over time.

Enrichment and review are layered rather than fully LLM-driven. Gemini is only used on a bounded subset of rows that still lack a small set of structured fields after deterministic extraction. A rule-based quality-review stage then handles obvious cases directly. Only the still-ambiguous subset is passed to the OpenAI judge, which routes rows into `audit_only`, `human_fixable`, or `pipeline_bug`. Finally, only the small high-risk remainder goes to manual review. This design keeps LLM use bounded and human review manageable.

Downstream of ETL, we built two fraud-aware subsystems. The first is a price-based scam detector that estimates expected monthly rent from structured rental features and flags extreme underpricing. The second is an image-based fraud detector that distinguishes real rental-style imagery from synthetic-looking imagery. These signals are not used as blanket exclusion rules. Instead, they are attached as scam-awareness metadata so the final system can annotate, caution on, or down-rank suspicious listings without overstating model confidence.

The final data product builds a local vector index over the curated reviewed ETL output in `unified_rental.csv`, with scam metadata joined onto each rental document during indexing. At query time, the backend retrieves grounded matches from this curated corpus and uses Gemini to generate answers.

## Methodology

We chose our methods based on three principles: bounded cost, explainability, and operational realism. The implementation combined Python and pandas for ETL and review workflows, rule-based extraction and quality logic for deterministic structure recovery, scikit-learn for structured and image-side classical models, OpenCLIP for image embeddings, Gemini for bounded extraction, embeddings, and answer generation, OpenAI for judge-based routing and benchmark evaluation, and a Node.js backend with a local vector index for retrieval.

For ETL, we used deterministic extraction before any LLM calls because regex and rule-based logic is cheaper, more stable, and more interpretable for obvious fields. Gemini was only used for a bounded set of still-missing structured fields, such as property type, beds, baths, square footage, and pets policy. OpenAI was deliberately used as a judge rather than a filler so that ambiguous rows could be classified for review without turning the entire quality-review stage into generative editing.

For entity resolution, we maintained two identities: `source_uid` for exact listing identity and `lineage_id` for probable same-unit identity across reposts and cross-posts. The lineage logic uses address, geographic proximity, and text similarity, with conservative blocking before pairwise comparison. We chose this strategy because it is explainable and scalable, and because the same identity model supports downstream price-history tracking, deduplication, and grouped validation.

For price-based fraud detection, we trained supervised regression models over structured rental attributes and flagged listings whose actual monthly price fell far below the model’s expectation. We compared ElasticNet, Gradient Boosting, and Random Forest using grouped validation splits by `lineage_id`, which is more defensible than naive random splitting because it reduces near-duplicate leakage. Model comparison considered standard regression metrics together with the practical usefulness of the downstream underpricing review queue after thresholding residuals. Random Forest produced the best overall tradeoff, so we selected it.

For image-based fraud detection, we built a cleaned benchmark of real and synthetic rental-style images, removed duplicate leakage, and expanded the synthetic class beyond a single generator family. OpenCLIP was used as the image embedding model, and logistic regression was trained on top of those embeddings. We then calibrated the classifier for uncertainty-aware routing and validated the benchmark itself with a blinded Golden Set, measuring agreement rate and Cohen’s kappa.

For the final RAG system, we evaluated two benchmark tracks. The first was a survey benchmark built from `19` real survey-derived Vancouver rental queries, where each response also included an example listing the respondent said would satisfy the query. The second was a synthetic benchmark of `100` Gemini-generated Vancouver-area rental-search cases designed to be diverse in city, rent, bedroom needs, and desired features. For both tracks, we compared base Gemini `2.5 Flash` against RAG Gemini `2.5 Flash`, scored outputs on URL usefulness and content quality, and used the exact paired sign test as the main hypothesis test. We deliberately used OpenAI as the LLM judge so Gemini did not judge Gemini, and also added blinded human review on the survey benchmark.

## Evaluation

Our evaluation covered three levels of the system: ETL quality, fraud-signal usefulness, and final product behavior.

For ETL, the most important result is that the pipeline became operationally viable. In the validated rerun, there were `10,528` rows after unify, `1,509` rows removed by filtering, `9,019` rows entering lineage/dedupe, and `5,293` final unified rows. Deduplication collapsed `3,726` repeated rows. The blocking manual-review queue dropped from `1,918` rows in the original broad gate to just `18` rows after the redesign. We also observed `345` cache-applied extraction rows and `111` cached judge hits.

For price-based fraud detection, the selected threshold was `2.5 sigma`, which produced a queue of `25` suspicious listings. Human review labeled `10` as scam, `9` as not scam, and `6` as unsure, giving a precision of `0.5263` among resolved rows. This was strong enough to support scam-awareness annotation, but not hard exclusion.

For image-based fraud detection, the cleaned benchmark contained `989` images, split into `622` train, `134` validation, `133` test, and `100` Golden Set images. On the held-out test split, the model achieved `87.12%` accuracy and `0.8571` F1. Blinded Golden Set human review produced `0.87` agreement and a Cohen’s kappa of `0.7410`, indicating strong reviewer agreement. These results are credible because the cleaned benchmark is harder and more defensible than the earlier leaky version.

For the final RAG system, the evidence was strongest at the user-facing level. On the survey benchmark, OpenAI favored RAG on both URL usefulness (`1.42` to `4.26`) and content quality (`3.37` to `3.95`). On the synthetic benchmark, OpenAI again favored RAG on URL usefulness (`1.27` to `4.53`) and content quality (`3.17` to `4.25`). Both blinded human reviewers also preferred RAG on all `19/19` survey prompts, including both URL usefulness and content quality. Using the exact paired sign test, we rejected the null hypothesis in every reported benchmark comparison. These results make sense because grounded rental recommendations depend heavily on curated inventory and verified listing URLs, which the plain model does not have.

Taken together, these evaluations support an honest conclusion: the ETL became operationally strong, the fraud subsystems are useful but still review-oriented, and the grounded RAG system clearly outperforms a plain Gemini baseline on the user-facing task we care about.

## Data Product

The final data product is a scam-aware rental assistant for Greater Vancouver. The user interacts with a web frontend, asks rental questions in natural language, and receives grounded answers generated by Gemini using retrieved rental context from a vector index built over curated ETL output.

The live deployment is:

- Frontend: `https://rental-recommendation-frontend-855792126775.us-west1.run.app`
- Backend health: `https://rental-recommendation-backend-855792126775.us-west1.run.app/health`

The retrieval corpus is the reviewed `unified_rental.csv`, not raw scraped data. Each indexed rental document carries price-based and image-based scam metadata, so the system can annotate, caution on, or down-rank suspicious listings rather than treating all matches equally.

The product demonstrates several useful behaviors. First, it answers concrete search questions using actual inventory rather than fabricated URLs. Second, it reflects listing quality and scam risk instead of pretending all results are equally trustworthy. Third, it demonstrates the broader design principle of the project: ETL quality, review discipline, and grounded retrieval are prerequisites for a trustworthy LLM product.

## Lessons Learnt

The biggest lesson from this project is that end-to-end data products fail when teams optimize only the model and ignore the pipeline around it. A rental assistant is only as trustworthy as the inventory beneath it, so ETL quality, bounded LLM use, and human review design matter as much as answer generation.

We also learned that proving usefulness is just as important as building the system. That is why we did not rely on anecdotal demos alone: we aligned prompts, required grounded URLs, used an independent LLM judge, added blinded human review, and used exact paired sign tests to test whether RAG truly outperformed the base model. The same principle applied to the image benchmark, which only became credible after leakage cleanup and Golden Set agreement analysis.

Finally, we learned to be honest about what is and is not solved. The fraud subsystems are useful for scam-aware retrieval, but not strong enough for automatic hard exclusion. That honesty made the final system more credible, not less.

## Summary

Big Dataverse is a scam-aware rental recommendation system that combines stateful ETL, bounded LLM enrichment, fraud-aware labeling, and grounded RAG over curated rental inventory.

The system matters because rental search is noisy, duplicated, incomplete, and vulnerable to scams, and because trustworthy LLM products depend on much more than fluent answer generation. Our pipeline cleans and deduplicates public rental data, preserves listing history, adds cautious scam-awareness signals, and builds a retrieval layer over reviewed inventory rather than raw scraped listings.

Most importantly, we did not just build the system; we tested whether it was actually useful. The ETL became operationally viable, the fraud subsystems proved useful as review-oriented signals, and grounded RAG clearly outperformed a plain Gemini baseline under independent judging, blinded human review, and null-hypothesis testing. The final result is therefore not just a chatbot demo, but a full rental intelligence system with evidence-backed claims and practical operational design.
