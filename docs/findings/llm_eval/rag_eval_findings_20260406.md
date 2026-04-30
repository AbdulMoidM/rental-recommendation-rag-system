# RAG Evaluation Findings (2026-04-06)

This note records the corrected rental RAG evaluation after:

- making base and RAG prompts more parallel
- requiring grounded retrieved URLs for RAG outputs
- preventing base outputs from inventing verified URLs
- adding URL verification metadata to the LLM judge
- splitting evaluation into:
  - `URL / product usefulness`
  - `content quality ignoring URL presence as much as possible`

## Evaluation Setup

Two benchmark tracks were run:

1. Survey benchmark
   - `19` real survey-derived rental queries
   - compared `base Gemini 2.5 Flash` vs `RAG Gemini 2.5 Flash`
   - OpenAI judge used in two modes:
     - `url_eval`
     - `content_eval`
   - blinded human review also collected on the survey benchmark

2. Synthetic benchmark
   - `100` Gemini-generated rental benchmark cases
   - compared `base Gemini 2.5 Flash` vs `RAG Gemini 2.5 Flash`
   - OpenAI judge used in the same two modes:
     - `url_eval`
     - `content_eval`

For both tracks:

- retrieval returned top-`5` listings on average
- RAG outputs carried grounded listing URLs from retrieved inventory
- base outputs were allowed to answer normally but could not invent verified listing URLs
- the LLM judge verified cited links by checking activity, redirects, and page titles before scoring

Statistical significance in this note uses the exact paired sign test from:

- `web/backend/scripts/analyze-benchmark-stats.py`

Unless otherwise noted, results with `p < 0.05` are treated as statistically significant.

Hypotheses used for the paired winner tests:

- null hypothesis (`H0`): `RAG` and `base` are equally likely to win on a paired benchmark item
- alternative hypothesis (`H1`): `RAG` and `base` are not equally likely to win on a paired benchmark item

Conclusion rule:

- if `p < 0.05`, reject `H0` and conclude the observed winner imbalance is statistically significant
- if `p >= 0.05`, fail to reject `H0`

## Corrected Benchmark Results

### Survey benchmark

- benchmark size: `19`
- retrieval used: `19 / 19`
- average retrieved matches: `5.0`
- base responses with verified URLs: `0 / 19`
- RAG responses with verified URLs: `19 / 19`

OpenAI judge, `url_eval`:

- `RAG wins: 17`
- `Base wins: 2`
- `Ties: 0`
- `Average base score: 1.42 / 5`
- `Average RAG score: 4.26 / 5`
- exact paired sign-test p-value: `7.29e-04`
- paired score-difference t-statistic: `5.86`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; the LLM-judge `url_eval` evidence indicates a real RAG advantage on the survey benchmark

OpenAI judge, `content_eval`:

- `RAG wins: 13`
- `Base wins: 2`
- `Ties: 4`
- `Average base score: 3.37 / 5`
- `Average RAG score: 3.95 / 5`
- exact paired sign-test p-value on decisive pairs: `7.39e-03`
- paired score-difference t-statistic: `2.36`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; the LLM-judge `content_eval` evidence indicates a real RAG advantage on the survey benchmark

### Synthetic benchmark

- benchmark size: `100`
- retrieval used: `100 / 100`
- average retrieved matches: `5.0`
- base responses with verified URLs: `0 / 100`
- RAG responses with verified URLs: `100 / 100`

OpenAI judge, `url_eval`:

- `RAG wins: 93`
- `Base wins: 7`
- `Ties: 0`
- `Average base score: 1.27 / 5`
- `Average RAG score: 4.53 / 5`
- exact paired sign-test p-value: `2.73e-20`
- paired score-difference t-statistic: `18.27`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; the LLM-judge `url_eval` evidence indicates a real RAG advantage on the synthetic benchmark

OpenAI judge, `content_eval`:

- `RAG wins: 84`
- `Base wins: 11`
- `Ties: 5`
- `Average base score: 3.17 / 5`
- `Average RAG score: 4.25 / 5`
- exact paired sign-test p-value on decisive pairs: `4.52e-15`
- paired score-difference t-statistic: `10.57`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; the LLM-judge `content_eval` evidence indicates a real RAG advantage on the synthetic benchmark

## Human Review Status

Two blinded human reviewers have now completed the survey benchmark.

Current `HUMAN1` survey results:

Overall winner:

- `RAG wins: 19`
- `Base wins: 0`
- `Ties: 0`
- exact paired sign-test p-value: `3.81e-06`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; `HUMAN1` indicates a real overall preference for RAG

Human `url_eval`:

- `RAG wins: 19`
- `Base wins: 0`
- `Ties: 0`
- mean score difference (`RAG - base`): `3.74`
- exact paired sign-test p-value: `3.81e-06`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; `HUMAN1` indicates a real RAG advantage on URL/product usefulness

Human `content_eval`:

- `RAG wins: 19`
- `Base wins: 0`
- `Ties: 0`
- mean score difference (`RAG - base`): `2.37`
- exact paired sign-test p-value: `3.81e-06`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; `HUMAN1` indicates a real RAG advantage on content quality

Current `HUMAN2` survey results:

Overall winner:

- `RAG wins: 19`
- `Base wins: 0`
- `Ties: 0`
- exact paired sign-test p-value: `3.81e-06`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; `HUMAN2` indicates a real overall preference for RAG

Human `url_eval`:

- `RAG wins: 19`
- `Base wins: 0`
- `Ties: 0`
- mean score difference (`RAG - base`): `3.63`
- exact paired sign-test p-value: `3.81e-06`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; `HUMAN2` indicates a real RAG advantage on URL/product usefulness

Human `content_eval`:

- `RAG wins: 19`
- `Base wins: 0`
- `Ties: 0`
- mean score difference (`RAG - base`): `3.11`
- exact paired sign-test p-value: `3.81e-06`
- interpretation: `statistically significant at alpha = 0.05`
- conclusion: reject `H0`; `HUMAN2` indicates a real RAG advantage on content quality

Combined human takeaway:

- both blinded human reviewers preferred `RAG` on all `19 / 19` survey prompts
- both human reviewers also preferred `RAG` on both `url_eval` and `content_eval` for all `19 / 19` prompts
- this makes the human result materially stronger than the LLM-judge survey result, especially on `content_eval`
- both reviewers individually reached statistically significant results on overall winner, `url_eval`, and `content_eval`

## Interpretation

The evaluation now supports two different claims:

1. Product usefulness / URL grounding
   - RAG strongly outperforms the plain Gemini baseline even after live URL verification is added
   - this is expected because the real product advantage is grounded listing retrieval with verified URLs

2. Content quality beyond URL access
   - RAG still outperforms base in both the survey and synthetic benchmarks
   - the margin is smaller than in the URL-grounded evaluation, which is a healthier and more informative result

So the strongest honest interpretation is:

- `RAG is a very large win for grounded rental recommendation with verified listings`
- `RAG also improves content quality, but that advantage is less extreme than the URL-grounded product advantage`

## Current Artifact Paths

Survey artifacts:

- `web/backend/data/survey_benchmark/survey_benchmark_raw.json`
- `web/backend/data/survey_benchmark/survey_benchmark_raw.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_blind_key.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_llm_judgment.json`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating_HUMAN1.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating_HUMAN1_unblinded.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating_HUMAN1_unblinded.json`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating_HUMAN2.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating_HUMAN2_unblinded.csv`
- `web/backend/data/survey_benchmark/survey_benchmark_human_rating_HUMAN2_unblinded.json`

Synthetic artifacts:

- `web/backend/data/synthetic_benchmark/synthetic_benchmark_raw.json`
- `web/backend/data/synthetic_benchmark/synthetic_benchmark_raw.csv`
- `web/backend/data/synthetic_benchmark/synthetic_benchmark_llm_judgment.json`

## Analysis Script

The helper script for benchmark statistics is:

- `web/backend/scripts/analyze-benchmark-stats.py`

It currently supports:

- dual-mode LLM judge JSON
- blinded human reviewer CSV
- blinded human reviewer `.numbers` files

The row-level unblinding/export helper is:

- `web/backend/scripts/unblind-human-benchmark.py`

Example:

```bash
python3 web/backend/scripts/analyze-benchmark-stats.py \
  --judge-json web/backend/data/survey_benchmark/survey_benchmark_llm_judgment.json \
  --judge-json web/backend/data/synthetic_benchmark/synthetic_benchmark_llm_judgment.json \
  --human-csv survey_benchmark_human_rating_HUMAN1.numbers \
  --blind-key web/backend/data/survey_benchmark/survey_benchmark_blind_key.csv
```
