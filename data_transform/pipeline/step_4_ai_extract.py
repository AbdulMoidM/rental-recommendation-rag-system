import hashlib
import json
import os
import random
import re
import time
from pathlib import Path

import pandas as pd
import requests
from dotenv import dotenv_values

from data_transform.config import (
    AI_BATCH_SIZE,
    AI_CACHE_PATH,
    AI_CACHE_VERSION,
    AI_DESCRIPTION_CHAR_LIMIT,
    AI_MAX_RETRIES,
    AI_MIN_CONTEXT_CHARS,
    AI_PROPERTY_TYPE_MIN_CONTEXT_CHARS,
    AI_RETRY_BASE_SECONDS,
    BACKEND_ENV_PATH,
)
from data_transform.pipeline.step_5_lineage import ensure_metadata_dict, serialize_metadata
from helpers.common_utils import clean_text


AI_TARGET_FIELDS = [
    "property_type",
    "beds",
    "bathrooms",
    "sqft",
    "pets_policy",
]
AI_CRITICAL_FIELDS = {"property_type", "beds", "bathrooms", "sqft"}
BOOL_FIELDS = {"is_furnished", "has_parking", "utilities_inc", "female_only", "senior_only", "income_restricted"}
FLOAT_FIELDS = {"beds", "bathrooms"}
INT_FIELDS = {"sqft"}
UNKNOWN_TOKENS = {"", "unknown", "n/a", "none", "nan", "no description"}
PROPERTY_TYPE_MAPPING = {
    "apartment": "apartment",
    "apt": "apartment",
    "condo": "apartment",
    "condominium": "apartment",
    "house": "house",
    "home": "house",
    "townhouse": "townhouse",
    "townhome": "townhouse",
    "basement": "basement_suite",
    "basement suite": "basement_suite",
    "suite": "suite",
    "studio": "studio",
    "room": "room",
    "shared room": "room",
}


def _is_missing(value):
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except TypeError:
        pass
    if isinstance(value, str) and value.strip().lower() in UNKNOWN_TOKENS:
        return True
    return False


def _clean_field_value(field, value):
    if value is None:
        return None
    if isinstance(value, str):
        normalized = clean_text(value)
        if normalized.lower() in UNKNOWN_TOKENS:
            return None
        value = normalized

    if field in BOOL_FIELDS:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.lower()
            if lowered in {"true", "yes", "y", "1"}:
                return True
            if lowered in {"false", "no", "n", "0"}:
                return False
        return None

    if field in FLOAT_FIELDS:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    if field in INT_FIELDS:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None

    if field == "floor":
        if isinstance(value, str):
            lowered = value.lower()
            if lowered in {"basement", "main", "ground"}:
                return lowered
            try:
                return int(float(lowered))
            except ValueError:
                return value
        return value

    if field == "has_laundry":
        if isinstance(value, str):
            lowered = value.lower()
            if "suite" in lowered or "unit" in lowered:
                return "In-Suite"
            if "building" in lowered or "shared" in lowered or "coin" in lowered:
                return "In-Building"
        return value

    if field == "pets_policy" and isinstance(value, str):
        lowered = value.lower()
        mapping = {
            "no pets": "No Pets",
            "cats only": "Cats Only",
            "dogs only": "Dogs Only",
            "pets allowed": "Pets Allowed",
            "pet friendly": "Pets Allowed",
        }
        return mapping.get(lowered, value)

    if field == "property_type" and isinstance(value, str):
        lowered = value.lower().strip()
        for key, mapped in PROPERTY_TYPE_MAPPING.items():
            if key == lowered:
                return mapped
        for key, mapped in PROPERTY_TYPE_MAPPING.items():
            if key in lowered:
                return mapped
        return lowered or None

    return value


def _compact_text(text, max_chars=AI_DESCRIPTION_CHAR_LIMIT):
    normalized = clean_text(text)
    if len(normalized) <= max_chars:
        return normalized
    head_size = max(200, max_chars - 420)
    head = normalized[:head_size].rstrip()
    tail = normalized[-380:].lstrip()
    return f"{head} ... {tail}"


def _text_fingerprint(row):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    title = clean_text(metadata.get("title", ""))
    description = clean_text(row.get("description") or metadata.get("description") or "")
    raw = f"{title}\n{description}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest(), len(raw)


def _load_cache(cache_path: Path):
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    return {}


def _save_cache(cache_path: Path, cache):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def _missing_ai_fields(row):
    return [field for field in AI_TARGET_FIELDS if field in row.index and _is_missing(row.get(field))]


def _row_text_context(row):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    title = clean_text(metadata.get("title", ""))
    description = clean_text(row.get("description") or metadata.get("description") or "")
    return title, description, len(f"{title} {description}".strip())


def _has_extractable_evidence(row, missing_fields):
    title, description, _ = _row_text_context(row)
    text = f"{title} {description}".lower()

    evidence_patterns = {
        "property_type": [
            r"\bstudio\b",
            r"\bapartment\b",
            r"\bcondo\b",
            r"\bhouse\b",
            r"\btownhouse\b",
            r"\broom\b",
            r"\bsuite\b",
            r"\bbasement(?: suite)?\b",
        ],
        "beds": [
            r"\b\d+(?:\.\d+)?\s*(?:bed|bedroom|br)\b",
            r"\bone bedroom\b",
            r"\btwo bedroom\b",
            r"\bthree bedroom\b",
        ],
        "bathrooms": [
            r"\b\d+(?:\.\d+)?\s*(?:bath|bathroom|ba)\b",
            r"\bone bathroom\b",
            r"\btwo bathroom\b",
        ],
        "sqft": [
            r"\b\d{3,5}\s*(?:sq\.?\s*ft|sqft|square feet)\b",
        ],
        "pets_policy": [
            r"\bpet[- ]?friendly\b",
            r"\bpets? allowed\b",
            r"\bno pets\b",
            r"\bcats only\b",
            r"\bdogs only\b",
        ],
    }

    for field in missing_fields:
        for pattern in evidence_patterns.get(field, []):
            if re.search(pattern, text):
                return True
    return False


def _should_send_to_ai(row, missing_fields):
    if not missing_fields:
        return False

    source = str(row.get("source") or "").strip().lower()
    if source == "airbnb":
        return False

    if _is_missing(row.get("url")):
        return False

    price = pd.to_numeric(pd.Series([row.get("price_monthly")]), errors="coerce").iloc[0]
    if pd.isna(price) or float(price) <= 0:
        return False

    has_location_signal = (
        pd.notna(row.get("latitude")) and pd.notna(row.get("longitude"))
    ) or not _is_missing(row.get("full_address")) or not _is_missing(row.get("city"))
    has_content_signal = not _is_missing(row.get("description")) or not _is_missing(row.get("primary_image"))
    if not (has_location_signal or has_content_signal):
        return False

    _, _, context_length = _row_text_context(row)
    if context_length < AI_PROPERTY_TYPE_MIN_CONTEXT_CHARS:
        return False

    if len(missing_fields) < 2:
        return False

    return _has_extractable_evidence(row, missing_fields)

def _cache_key_for_row(row):
    fingerprint, _ = _text_fingerprint(row)
    source_uid = row.get("source_uid") or row.get("url")
    return str(source_uid), fingerprint


def _cache_entry_is_reusable(cached, fingerprint):
    if not isinstance(cached, dict):
        return False
    if cached.get("fingerprint") != fingerprint:
        return False
    if not isinstance(cached.get("result"), dict):
        return False
    cache_version = cached.get("cache_version")
    return cache_version in {None, "", AI_CACHE_VERSION}


def _load_env_config(model_override=None, api_key_override=None):
    env_values = dotenv_values(BACKEND_ENV_PATH) if BACKEND_ENV_PATH.exists() else {}
    api_key = api_key_override or env_values.get("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY")
    model = model_override or env_values.get("GEMINI_ETL_MODEL") or env_values.get("GEMINI_MODEL") or "gemini-2.5-flash"

    if not api_key:
        raise RuntimeError(
            f"Gemini enrichment requested but no GEMINI_API_KEY was found in {BACKEND_ENV_PATH} or the environment."
        )

    return api_key, model


def _build_item(row_index, row, missing_fields):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    title = metadata.get("title")
    description = row.get("description") or metadata.get("description") or ""
    return {
        "row_id": str(row_index),
        "source_uid": row.get("source_uid"),
        "source": row.get("source"),
        "property_type": row.get("property_type"),
        "price_monthly": row.get("price_monthly") if "price_monthly" in row.index else row.get("price"),
        "title": _compact_text(title or "", max_chars=240),
        "description": _compact_text(description),
        "missing_fields": missing_fields,
    }


def _build_request_payload(items):
    prompt = {
        "task": "Extract only the missing structured rental fields from listing text.",
        "rules": [
            "Return strict JSON only.",
            "Do not invent details not supported by the title or description.",
            "Use null when the field is not supported by evidence.",
            "Normalize property_type to a coarse rental category such as apartment, house, townhouse, room, studio, suite, or basement_suite.",
            "Keep row_id unchanged.",
            "For every non-null extracted field, include a short evidence string grounded in the source title or description.",
        ],
        "fields": AI_TARGET_FIELDS,
        "items": items,
        "response_shape": {
            "items": [
                {
                    "row_id": "string",
                    "extracted": {field: "value or null" for field in AI_TARGET_FIELDS},
                    "evidence": {field: "short evidence string or null" for field in AI_TARGET_FIELDS},
                }
            ]
        },
    }
    return {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": json.dumps(prompt, ensure_ascii=True)}],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }


def _parse_response_json(response_json):
    candidates = response_json.get("candidates") or []
    if not candidates:
        return {"items": []}

    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    if not text:
        return {"items": []}

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        repaired = _repair_invalid_json_text(text)
        if repaired is None:
            raise RuntimeError(f"Gemini returned invalid JSON: {text}") from error
        parsed = repaired

    if isinstance(parsed, list):
        return {"items": parsed}

    if not isinstance(parsed, dict):
        raise RuntimeError(f"Gemini JSON response had unexpected type: {type(parsed).__name__}: {parsed}")

    if isinstance(parsed.get("items"), list):
        return parsed

    raise RuntimeError(f"Gemini JSON response missing items list: {parsed}")


def _repair_invalid_json_text(text):
    env_values = dotenv_values(BACKEND_ENV_PATH) if BACKEND_ENV_PATH.exists() else {}
    api_key = env_values.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
    model = env_values.get("OPENAI_MODEL") or "gpt-4.1-mini"
    if not api_key:
        return None

    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": (
                    "Return valid json only. Repair the following malformed JSON while preserving its intended structure "
                    "and values. The target shape is either an object with an 'items' array or a top-level array of "
                    "items. Do not add commentary.\n\nMalformed JSON:\n"
                    f"{text}"
                ),
            }
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    response = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=120,
    )
    if response.status_code >= 400:
        return None
    repaired_text = response.json()["choices"][0]["message"]["content"]
    try:
        parsed = json.loads(repaired_text)
    except json.JSONDecodeError:
        return None
    return parsed


def _post_with_backoff(url, headers, payload):
    last_error = None
    for attempt in range(AI_MAX_RETRIES):
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=120)
            if response.status_code < 400:
                return response.json()
            if response.status_code not in {408, 429, 500, 502, 503, 504}:
                raise RuntimeError(f"Gemini request failed with status {response.status_code}: {response.text}")
            last_error = RuntimeError(f"Gemini transient failure {response.status_code}: {response.text}")
        except requests.RequestException as error:
            last_error = error

        if attempt == AI_MAX_RETRIES - 1:
            break
        sleep_seconds = AI_RETRY_BASE_SECONDS * (2 ** attempt) + random.uniform(0, 0.75)
        time.sleep(sleep_seconds)

    raise RuntimeError(f"Gemini request failed after retries: {last_error}")


def _run_gemini_batch(items, model=None, api_key=None):
    api_key, model = _load_env_config(model_override=model, api_key_override=api_key)
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = _build_request_payload(items)
    try:
        response_json = _post_with_backoff(endpoint, headers={"Content-Type": "application/json"}, payload=payload)
        return _parse_response_json(response_json)["items"]
    except RuntimeError as error:
        text = str(error)
        if "429" in text or "RESOURCE_EXHAUSTED" in text or "quota" in text.lower():
            print("Gemini extractor quota exhausted, falling back to OpenAI for this batch...")
            return _run_openai_batch(items)
        raise


def _run_openai_batch(items, model=None, api_key=None):
    env_values = dotenv_values(BACKEND_ENV_PATH) if BACKEND_ENV_PATH.exists() else {}
    api_key = api_key or env_values.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
    model = model or env_values.get("OPENAI_MODEL") or "gpt-4.1-mini"
    if not api_key:
        raise RuntimeError("OpenAI fallback requested for extraction but OPENAI_API_KEY is not configured.")

    prompt = {
        "task": "Return valid json only. Extract only the missing structured rental fields from listing text.",
        "rules": [
            "Return strict JSON only.",
            "Do not invent details not supported by the title or description.",
            "Use null when the field is not supported by evidence.",
            "Normalize property_type to a coarse rental category such as apartment, house, townhouse, room, studio, suite, or basement_suite.",
            "Keep row_id unchanged.",
            "For every non-null extracted field, include a short evidence string grounded in the source title or description.",
        ],
        "fields": AI_TARGET_FIELDS,
        "items": items,
        "response_shape": {
            "items": [
                {
                    "row_id": "string",
                    "extracted": {field: "value or null" for field in AI_TARGET_FIELDS},
                    "evidence": {field: "short evidence string or null" for field in AI_TARGET_FIELDS},
                }
            ]
        },
    }
    response = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [{"role": "user", "content": json.dumps(prompt, ensure_ascii=True)}],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        },
        timeout=120,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"OpenAI extractor fallback failed with status {response.status_code}: {response.text}")
    text = response.json()["choices"][0]["message"]["content"]
    parsed = json.loads(text)
    if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        return parsed["items"]
    if isinstance(parsed, list):
        return parsed
    raise RuntimeError(f"OpenAI extractor fallback returned invalid JSON payload: {parsed}")


def apply_ai_enrichment(
    df,
    provider="gemini",
    model=None,
    api_key=None,
    batch_size=AI_BATCH_SIZE,
    cache_path=AI_CACHE_PATH,
    cache_only=False,
):
    if provider != "gemini" or df.empty:
        return df

    result = df.copy()
    cache_path = Path(cache_path)
    cache = _load_cache(cache_path)
    pending = []
    cache_matches = 0
    cache_applied_rows = 0
    cache_applied_fields = 0
    legacy_cache_matches = 0
    api_applied_rows = 0
    api_applied_fields = 0
    skipped_by_gate = 0
    skipped_uncached_cache_only = 0

    for index, row in result.iterrows():
        missing_fields = _missing_ai_fields(row)
        if not missing_fields:
            continue

        cache_key, fingerprint = _cache_key_for_row(row)
        cached = cache.get(str(cache_key))

        def apply_cached_updates(updates):
            applied_fields = []
            for field, value in updates.items():
                if field not in result.columns:
                    continue
                cleaned = _clean_field_value(field, value)
                if not _is_missing(cleaned) and _is_missing(result.at[index, field]):
                    result.at[index, field] = cleaned
                    applied_fields.append(field)
            return applied_fields

        if _cache_entry_is_reusable(cached, fingerprint):
            cache_matches += 1
            if cached.get("cache_version") in {None, ""}:
                legacy_cache_matches += 1
            applied_fields = apply_cached_updates(cached.get("result", {}))
            if applied_fields:
                cache_applied_rows += 1
                cache_applied_fields += len(applied_fields)
                metadata = ensure_metadata_dict(result.at[index, "raw_metadata"])
                metadata["ai_provenance"] = {
                    "provider": cached.get("provider") or "gemini",
                    "model": cached.get("model") or model,
                    "filled_fields": sorted(applied_fields),
                    "source": "cache",
                    "cache_version": cached.get("cache_version") or "legacy",
                    "row_id": str(index),
                }
                result.at[index, "raw_metadata"] = serialize_metadata(metadata)
            continue

        if not _should_send_to_ai(row, missing_fields):
            skipped_by_gate += 1
            continue

        if cache_only:
            skipped_uncached_cache_only += 1
            continue

        pending.append(_build_item(index, row, missing_fields))

    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        batch_no = start // batch_size + 1
        total_batches = (len(pending) + batch_size - 1) // batch_size
        print(f"AI enrichment batch {batch_no}/{total_batches} ({len(batch)} rows)...")
        ai_items = _run_gemini_batch(batch, model=model, api_key=api_key)
        by_row_id = {str(item.get("row_id")): item for item in ai_items if item.get("row_id") is not None}

        for payload in batch:
            row_id = payload["row_id"]
            index = int(row_id)
            item = by_row_id.get(row_id, {})
            extracted = item.get("extracted", {}) if isinstance(item, dict) else {}
            evidence = item.get("evidence", {}) if isinstance(item, dict) else {}
            applied = {}
            touched = False

            for field in AI_TARGET_FIELDS:
                if field not in extracted or field not in result.columns:
                    continue
                cleaned = _clean_field_value(field, extracted.get(field))
                if not _is_missing(cleaned) and _is_missing(result.at[index, field]):
                    result.at[index, field] = cleaned
                    applied[field] = cleaned
                    touched = True

            if touched:
                api_applied_rows += 1
                api_applied_fields += len(applied)
                metadata = ensure_metadata_dict(result.at[index, "raw_metadata"])
                metadata["ai_provenance"] = {
                    "provider": "gemini",
                    "model": model,
                    "filled_fields": sorted(applied.keys()),
                    "evidence": {
                        field: evidence.get(field)
                        for field in applied.keys()
                        if isinstance(evidence, dict) and evidence.get(field)
                    },
                    "row_id": row_id,
                    "cache_version": AI_CACHE_VERSION,
                }
                result.at[index, "raw_metadata"] = serialize_metadata(metadata)

            cache_key, fingerprint = _cache_key_for_row(result.loc[index])
            cache[cache_key] = {
                "cache_version": AI_CACHE_VERSION,
                "fingerprint": fingerprint,
                "result": applied,
                "provider": "gemini",
                "model": model,
                "source_uid": row.get("source_uid"),
                "text_length": _text_fingerprint(result.loc[index])[1],
            }

        _save_cache(cache_path, cache)

    if pending:
        _save_cache(cache_path, cache)

    print(
        "AI enrichment summary:",
        f"pending_rows={len(pending)}",
        f"cache_matches={cache_matches}",
        f"legacy_cache_matches={legacy_cache_matches}",
        f"cache_applied_rows={cache_applied_rows}",
        f"cache_applied_fields={cache_applied_fields}",
        f"api_applied_rows={api_applied_rows}",
        f"api_applied_fields={api_applied_fields}",
        f"skipped_by_gate={skipped_by_gate}",
        f"skipped_uncached_cache_only={skipped_uncached_cache_only}",
    )

    return result
