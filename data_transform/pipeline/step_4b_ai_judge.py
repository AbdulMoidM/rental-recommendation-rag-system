import hashlib
import json
import os
import random
import time
from pathlib import Path

import pandas as pd
import requests
from dotenv import dotenv_values

from data_transform.config import BACKEND_ENV_PATH, JUDGE_BATCH_SIZE, JUDGE_CACHE_PATH
from data_transform.config import JUDGE_CACHE_VERSION
from data_transform.pipeline.final_quality import MANUAL_REVIEW_BUCKETS
from data_transform.pipeline.step_5_lineage import ensure_metadata_dict
from helpers.common_utils import clean_text


ALLOWED_BUCKETS = [
    "audit_only",
    "human_fixable",
    "pipeline_bug",
]


def _load_cache(cache_path: Path):
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    return {}


def _save_cache(cache_path: Path, cache):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def _row_fingerprint(row):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    payload = {
        "source_uid": row.get("source_uid"),
        "source": row.get("source"),
        "url": row.get("url"),
        "price_monthly": row.get("price_monthly"),
        "property_type": row.get("property_type"),
        "beds": row.get("beds"),
        "bathrooms": row.get("bathrooms"),
        "sqft": row.get("sqft"),
        "primary_image": row.get("primary_image"),
        "description": row.get("description") or metadata.get("description") or "",
        "review_reasons": row.get("review_reasons"),
        "recommended_action": row.get("recommended_action"),
        "exclude_from_unified_rental": bool(row.get("exclude_from_unified_rental")),
        "ai_provenance": metadata.get("ai_provenance"),
    }
    return hashlib.md5(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _build_item(index, row):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    return {
        "row_id": str(index),
        "source_uid": row.get("source_uid"),
        "source": row.get("source"),
        "url": row.get("url"),
        "price_monthly": row.get("price_monthly"),
        "property_type": row.get("property_type"),
        "beds": row.get("beds"),
        "bathrooms": row.get("bathrooms"),
        "sqft": row.get("sqft"),
        "primary_image": row.get("primary_image"),
        "full_address": row.get("full_address"),
        "description": clean_text(row.get("description") or metadata.get("description") or "")[:1800],
        "review_reasons": row.get("review_reasons"),
        "current_recommended_action": row.get("recommended_action"),
        "exclude_from_unified_rental": bool(row.get("exclude_from_unified_rental")),
        "ai_provenance": metadata.get("ai_provenance") or {},
    }


def _build_judge_prompt(items):
    prompt = {
        "task": "Classify ambiguous rental review rows into the smallest appropriate review bucket.",
        "guidance": [
            "Return valid JSON only.",
            "Use audit_only by default for anomaly_detected, missing_unit_details, or large_dedup_cluster when there is no specific human correction to make.",
            "Use audit_only when the issue is real but should not create meaningful human work.",
            "Use human_fixable when a human can realistically improve the row or approve a risky decision.",
            "Use pipeline_bug when the row indicates a likely parsing, transform, or dedupe bug.",
            "Prefer the least expensive bucket that preserves downstream quality.",
            "Do not invent source evidence that is not present.",
        ],
        "allowed_buckets": ALLOWED_BUCKETS,
        "response_shape": {
            "items": [
                {
                    "row_id": "string",
                    "review_bucket": "one of allowed_buckets",
                    "recommended_action": "short action label",
                    "confidence": 0.0,
                    "judge_reason": "short explanation grounded in evidence",
                }
            ]
        },
        "items": items,
    }
    return json.dumps(prompt, ensure_ascii=True)


def _load_provider_config(provider, model_override=None, api_key_override=None):
    env_values = dotenv_values(BACKEND_ENV_PATH) if BACKEND_ENV_PATH.exists() else {}
    provider = provider or "gemini"

    if provider == "openai":
        api_key = api_key_override or env_values.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
        model = model_override or env_values.get("OPENAI_JUDGE_MODEL") or env_values.get("OPENAI_MODEL") or "gpt-4.1-mini"
        if not api_key:
            raise RuntimeError("Judge provider 'openai' requested but OPENAI_API_KEY is not configured.")
        return api_key, model

    api_key = api_key_override or env_values.get("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY")
    model = model_override or env_values.get("GEMINI_JUDGE_MODEL") or env_values.get("GEMINI_MODEL") or "gemini-2.5-flash"
    if not api_key:
        raise RuntimeError("Judge provider 'gemini' requested but GEMINI_API_KEY is not configured.")
    return api_key, model


def _post_with_backoff(url, headers, payload):
    last_error = None
    for attempt in range(5):
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=120)
            if response.status_code < 400:
                return response.json()
            if response.status_code not in {408, 429, 500, 502, 503, 504}:
                raise RuntimeError(f"Judge request failed with status {response.status_code}: {response.text}")
            last_error = RuntimeError(f"Judge transient failure {response.status_code}: {response.text}")
        except requests.RequestException as error:
            last_error = error

        if attempt == 4:
            break
        sleep_seconds = 2.0 * (2 ** attempt) + random.uniform(0, 0.75)
        time.sleep(sleep_seconds)

    raise RuntimeError(f"Judge request failed after retries: {last_error}")


def _parse_items_payload(text):
    parsed = json.loads(text)
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        items = parsed.get("items")
        if isinstance(items, list):
            return items
    raise RuntimeError(f"Judge returned invalid JSON payload: {parsed}")


def _run_gemini_judge(items, model=None, api_key=None):
    api_key, model = _load_provider_config("gemini", model_override=model, api_key_override=api_key)
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": _build_judge_prompt(items)}],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    response_json = _post_with_backoff(endpoint, headers={"Content-Type": "application/json"}, payload=payload)
    candidates = response_json.get("candidates") or []
    if not candidates:
        return []
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    if not text:
        return []
    return _parse_items_payload(text)


def _run_openai_judge(items, model=None, api_key=None):
    api_key, model = _load_provider_config("openai", model_override=model, api_key_override=api_key)
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": _build_judge_prompt(items),
            }
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    response_json = _post_with_backoff(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        payload=payload,
    )
    text = response_json["choices"][0]["message"]["content"]
    return _parse_items_payload(text)


def apply_ai_judge(
    df,
    provider="gemini",
    model=None,
    api_key=None,
    batch_size=JUDGE_BATCH_SIZE,
    cache_path=JUDGE_CACHE_PATH,
    cache_only=False,
):
    if df.empty or provider is None:
        return df

    result = df.copy()
    cache_path = Path(cache_path)
    cache = _load_cache(cache_path)
    pending = []
    cache_hits = 0
    skipped_uncached_cache_only = 0

    for index, row in result.iterrows():
        if not bool(row.get("needs_judge")):
            continue

        fingerprint = _row_fingerprint(row)
        cache_key = str(row.get("source_uid") or row.get("url") or index)
        cached = cache.get(cache_key)
        if cached and cached.get("fingerprint") == fingerprint:
            if cached.get("cache_version") != JUDGE_CACHE_VERSION:
                cached = None
        if cached and cached.get("fingerprint") == fingerprint:
            result.at[index, "review_bucket"] = cached.get("review_bucket", row.get("review_bucket"))
            result.at[index, "recommended_action"] = cached.get("recommended_action", row.get("recommended_action"))
            result.at[index, "judge_confidence"] = cached.get("confidence")
            result.at[index, "judge_reason"] = cached.get("judge_reason")
            result.at[index, "needs_judge"] = False
            result.at[index, "manual_review"] = result.at[index, "review_bucket"] in MANUAL_REVIEW_BUCKETS
            cache_hits += 1
            continue

        if cache_only:
            skipped_uncached_cache_only += 1
            continue

        pending.append(_build_item(index, row))

    runner = _run_openai_judge if provider == "openai" else _run_gemini_judge

    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        batch_no = start // batch_size + 1
        total_batches = (len(pending) + batch_size - 1) // batch_size
        print(f"AI judge batch {batch_no}/{total_batches} ({len(batch)} rows)...")
        judged_items = runner(batch, model=model, api_key=api_key)
        by_row_id = {
            str(item.get("row_id")): item
            for item in judged_items
            if item.get("row_id") is not None
        }

        for payload in batch:
            row_id = payload["row_id"]
            index = int(row_id)
            judged = by_row_id.get(row_id, {})
            review_bucket = judged.get("review_bucket", "audit_only")
            if review_bucket not in ALLOWED_BUCKETS:
                review_bucket = "audit_only"
            recommended_action = judged.get("recommended_action") or result.at[index, "recommended_action"]
            confidence = judged.get("confidence")
            judge_reason = judged.get("judge_reason", "")

            result.at[index, "review_bucket"] = review_bucket
            result.at[index, "recommended_action"] = recommended_action
            result.at[index, "judge_confidence"] = confidence
            result.at[index, "judge_reason"] = judge_reason
            result.at[index, "needs_judge"] = False
            result.at[index, "manual_review"] = review_bucket in MANUAL_REVIEW_BUCKETS

            row = result.loc[index]
            cache_key = str(row.get("source_uid") or row.get("url") or row_id)
            cache[cache_key] = {
                "cache_version": JUDGE_CACHE_VERSION,
                "fingerprint": _row_fingerprint(row),
                "review_bucket": review_bucket,
                "recommended_action": recommended_action,
                "confidence": confidence,
                "judge_reason": judge_reason,
            }

        _save_cache(cache_path, cache)

    if pending:
        _save_cache(cache_path, cache)

    print(
        "AI judge summary:",
        f"pending_rows={len(pending)}",
        f"cache_hits={cache_hits}",
        f"skipped_uncached_cache_only={skipped_uncached_cache_only}",
        f"provider={provider}",
    )
    return result
