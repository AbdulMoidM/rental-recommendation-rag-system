import hashlib
import json
import math
import re
from collections import defaultdict
from difflib import SequenceMatcher
from itertools import combinations

import pandas as pd

from data_transform.pipeline.state_management import EXPIRED_COLUMNS, REGISTRY_COLUMNS
from helpers.common_utils import clean_text

try:
    from rapidfuzz import fuzz
except ModuleNotFoundError:  # pragma: no cover - fallback is exercised when dependency is absent
    fuzz = None


SFU_BURNABY = (49.2781, -122.9199)
UBC_VANCOUVER = (49.2606, -123.2460)
SKYTRAIN_STATIONS = {
    "Waterfront": (49.2857, -123.1119),
    "Burrard": (49.2859, -123.1194),
    "Granville": (49.2830, -123.1167),
    "Stadium-Chinatown": (49.2796, -123.1094),
    "Commercial-Broadway": (49.2629, -123.0699),
    "Metrotown": (49.2277, -123.0073),
    "Bridgeport": (49.1945, -123.1255),
    "King George": (49.1828, -122.8447),
    "Lougheed Town Centre": (49.2487, -122.8976),
    "Brentwood Town Centre": (49.2664, -123.0010),
    "Moody Centre": (49.2788, -122.8467),
}

RESTRICTION_FIELDS = ["female_only", "senior_only", "income_restricted"]
OVERRIDE_FIELDS = [
    "property_type",
    "description",
    "price_monthly",
    "primary_image",
    "beds",
    "bathrooms",
    "sqft",
    "is_furnished",
    "has_parking",
    "utilities_inc",
    "has_laundry",
    "pets_policy",
    "floor",
    *RESTRICTION_FIELDS,
]


def _json_default(value):
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)
    return value


def ensure_metadata_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {"raw": value}
    return {}


def serialize_metadata(value):
    return json.dumps(ensure_metadata_dict(value), default=_json_default, ensure_ascii=True, sort_keys=True)


def normalize_url_value(url):
    text = clean_text(url).lower()
    text = re.sub(r"#.*$", "", text)
    text = re.sub(r"\?.*$", "", text)
    return text.rstrip("/")


def _first_present(metadata, *keys):
    original_row = metadata.get("original_row", {}) if isinstance(metadata, dict) else {}
    for key in keys:
        if key in original_row and original_row.get(key) not in (None, "", "nan"):
            return original_row.get(key)
    return None


def compute_source_uid(row):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    source = clean_text(row.get("source") or row.get("platform")).lower()
    raw_identifier = _first_present(
        metadata,
        "ad_id",
        "post_id",
        "listing_id",
        "id",
        "hash",
        "source_url",
        "listing_url",
        "url",
    )

    identifier = clean_text(raw_identifier) if raw_identifier not in (None, "") else normalize_url_value(row.get("url"))
    base = f"{source}|{identifier}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def add_source_identity(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()
    result["platform"] = result.get("platform", result["source"]).fillna(result["source"])
    result["price_monthly"] = pd.to_numeric(result.get("price_monthly", result.get("price")), errors="coerce")
    result["source_uid"] = result.apply(compute_source_uid, axis=1)
    return result


def apply_approved_overrides(df: pd.DataFrame, overrides_df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or overrides_df.empty:
        return df

    result = df.copy()
    overrides = overrides_df.drop_duplicates("source_uid", keep="last").set_index("source_uid")

    for index, row in result.iterrows():
        source_uid = row.get("source_uid")
        if source_uid not in overrides.index:
            continue

        override_row = overrides.loc[source_uid]
        metadata = ensure_metadata_dict(result.at[index, "raw_metadata"])
        applied = metadata.get("manual_override_provenance", {})

        for field in OVERRIDE_FIELDS:
            if field not in result.columns or field not in override_row.index:
                continue

            value = override_row.get(field)
            if pd.isna(value) or value in {"", None}:
                continue

            result.at[index, field] = value
            applied[field] = {
                "approved_by": override_row.get("approved_by"),
                "approved_at": override_row.get("approved_at"),
                "notes": override_row.get("notes"),
            }

        if applied:
            metadata["manual_override_provenance"] = applied
            result.at[index, "raw_metadata"] = metadata

    return result


def _normalized_text(row):
    metadata = ensure_metadata_dict(row.get("raw_metadata"))
    title = clean_text(metadata.get("title", ""))
    description = clean_text(row.get("description") or metadata.get("description") or "")
    return re.sub(r"[^a-z0-9\s]", " ", f"{title} {description}".lower()).strip()


def _normalized_address(row):
    full_address = clean_text(row.get("full_address") or row.get("address") or "")
    return re.sub(r"[^a-z0-9\s]", " ", full_address.lower()).strip()


def _text_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if fuzz is not None:
        return float(fuzz.token_set_ratio(left, right))
    return SequenceMatcher(None, left, right).ratio() * 100.0


def haversine_km(lat1, lon1, lat2, lon2):
    if any(pd.isna(value) for value in [lat1, lon1, lat2, lon2]):
        return None

    radius_km = 6371.0
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    d_phi = math.radians(float(lat2) - float(lat1))
    d_lambda = math.radians(float(lon2) - float(lon1))

    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return radius_km * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def add_proximity_features(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()

    def distance_to(anchor):
        return result.apply(
            lambda row: haversine_km(row.get("latitude"), row.get("longitude"), anchor[0], anchor[1]),
            axis=1,
        )

    result["distance_to_sfu_km"] = distance_to(SFU_BURNABY)
    result["distance_to_ubc_km"] = distance_to(UBC_VANCOUVER)
    result["distance_to_nearest_skytrain_km"] = result.apply(
        lambda row: _nearest_station_distance(row.get("latitude"), row.get("longitude")),
        axis=1,
    )
    return result


def _nearest_station_distance(latitude, longitude):
    distances = [
        haversine_km(latitude, longitude, station_lat, station_lon)
        for station_lat, station_lon in SKYTRAIN_STATIONS.values()
    ]
    distances = [distance for distance in distances if distance is not None]
    return min(distances) if distances else None


class UnionFind:
    def __init__(self, values):
        self.parent = {value: value for value in values}

    def find(self, value):
        parent = self.parent[value]
        if parent != value:
            self.parent[value] = self.find(parent)
        return self.parent[value]

    def union(self, left, right):
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def _pair_is_candidate(left_row, right_row) -> bool:
    address_left = _normalized_address(left_row)
    address_right = _normalized_address(right_row)
    text_left = _normalized_text(left_row)
    text_right = _normalized_text(right_row)

    similarity = _text_similarity(text_left, text_right)
    address_match = bool(address_left) and address_left == address_right
    distance = haversine_km(
        left_row.get("latitude"),
        left_row.get("longitude"),
        right_row.get("latitude"),
        right_row.get("longitude"),
    )

    beds_left, beds_right = left_row.get("beds"), right_row.get("beds")
    if pd.notna(beds_left) and pd.notna(beds_right) and abs(float(beds_left) - float(beds_right)) > 1.0:
        return False

    sqft_left, sqft_right = left_row.get("sqft"), right_row.get("sqft")
    if pd.notna(sqft_left) and pd.notna(sqft_right):
        denom = max(float(sqft_left), float(sqft_right), 1.0)
        if abs(float(sqft_left) - float(sqft_right)) / denom > 0.35:
            return False

    if address_match and similarity >= 70:
        return True

    if distance is not None and distance <= 0.2 and similarity >= 80:
        return True

    if distance is not None and distance <= 1.0 and similarity >= 90:
        return True

    return False


def _component_signature(component_df: pd.DataFrame) -> str:
    address = next((value for value in component_df["_normalized_address"] if value), "")
    if not address:
        lat = component_df["latitude"].dropna().astype(float)
        lon = component_df["longitude"].dropna().astype(float)
        if not lat.empty and not lon.empty:
            address = f"geo:{round(lat.median(), 3)}:{round(lon.median(), 3)}"

    text = sorted(value[:240] for value in component_df["_normalized_text"] if value)
    signature_source = f"{address}|{'|'.join(text[:3])}"
    return hashlib.sha1(signature_source.encode("utf-8")).hexdigest()


def compute_lineage(df: pd.DataFrame, registry_df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df.copy()

    result = df.copy()
    result["_normalized_text"] = result.apply(_normalized_text, axis=1)
    result["_normalized_address"] = result.apply(_normalized_address, axis=1)

    ids = result["source_uid"].tolist()
    union_find = UnionFind(ids)
    indexed_rows = result.reset_index(drop=True)
    rows = list(indexed_rows.itertuples(index=False))

    candidate_pairs = set()

    address_groups = indexed_rows[indexed_rows["_normalized_address"] != ""].groupby("_normalized_address").groups
    for group_indexes in address_groups.values():
        group_indexes = list(group_indexes)
        if len(group_indexes) < 2:
            continue
        for left_index, right_index in combinations(group_indexes, 2):
            candidate_pairs.add((left_index, right_index))

    geo_rows = indexed_rows.dropna(subset=["latitude", "longitude"]).copy()
    if not geo_rows.empty:
        geo_rows["_lat_cell"] = geo_rows["latitude"].astype(float).apply(lambda value: math.floor(value * 100))
        geo_rows["_lon_cell"] = geo_rows["longitude"].astype(float).apply(lambda value: math.floor(value * 100))
        cell_map = defaultdict(list)
        for geo_index, row in geo_rows.iterrows():
            cell_map[(row["_lat_cell"], row["_lon_cell"])].append(geo_index)

        for (lat_cell, lon_cell), cell_indexes in cell_map.items():
            for left_index, right_index in combinations(cell_indexes, 2):
                candidate_pairs.add(tuple(sorted((left_index, right_index))))

            for lat_offset in (-1, 0, 1):
                for lon_offset in (-1, 0, 1):
                    neighbor_key = (lat_cell + lat_offset, lon_cell + lon_offset)
                    if neighbor_key <= (lat_cell, lon_cell):
                        continue
                    for left_index in cell_indexes:
                        for right_index in cell_map.get(neighbor_key, []):
                            candidate_pairs.add(tuple(sorted((left_index, right_index))))

    for left_index, right_index in sorted(candidate_pairs):
        left = rows[left_index]
        right = rows[right_index]
        if _pair_is_candidate(left._asdict(), right._asdict()):
            union_find.union(left.source_uid, right.source_uid)

    groups = defaultdict(list)
    for source_uid in ids:
        groups[union_find.find(source_uid)].append(source_uid)

    registry_lineage_by_source = {}
    registry_lineage_by_signature = {}
    if not registry_df.empty:
        registry_lineage_by_source = (
            registry_df.dropna(subset=["source_uid", "lineage_id"])
            .drop_duplicates("source_uid", keep="last")
            .set_index("source_uid")["lineage_id"]
            .to_dict()
        )
        registry_lineage_by_signature = (
            registry_df.dropna(subset=["lineage_signature", "lineage_id"])
            .drop_duplicates("lineage_signature", keep="last")
            .set_index("lineage_signature")["lineage_id"]
            .to_dict()
        )

    lineage_by_source = {}
    signature_by_source = {}

    for group_source_uids in groups.values():
        component_df = result[result["source_uid"].isin(group_source_uids)].copy()
        signature = _component_signature(component_df)
        prior_lineages = [registry_lineage_by_source.get(source_uid) for source_uid in group_source_uids]
        prior_lineages = [value for value in prior_lineages if value]

        if prior_lineages:
            lineage_id = sorted(prior_lineages)[0]
        elif signature in registry_lineage_by_signature:
            lineage_id = registry_lineage_by_signature[signature]
        else:
            lineage_id = hashlib.sha1(("lineage|" + signature).encode("utf-8")).hexdigest()

        for source_uid in group_source_uids:
            lineage_by_source[source_uid] = lineage_id
            signature_by_source[source_uid] = signature

    result["lineage_id"] = result["source_uid"].map(lineage_by_source)
    result["lineage_signature"] = result["source_uid"].map(signature_by_source)
    return result


def _completeness_score(row):
    fields = [
        row.get("address"),
        row.get("full_address"),
        row.get("latitude"),
        row.get("longitude"),
        row.get("primary_image"),
        row.get("beds"),
        row.get("bathrooms"),
        row.get("sqft"),
    ]
    return sum(1 for value in fields if pd.notna(value) and value not in ("", None))


def _merge_raw_metadata(group: pd.DataFrame, base_metadata):
    merged = ensure_metadata_dict(base_metadata)
    merged["member_source_uids"] = group["source_uid"].tolist()
    merged["member_urls"] = group["url"].dropna().astype(str).tolist()
    merged["duplicate_membership"] = group[["source_uid", "source", "url"]].to_dict(orient="records")
    ai_rows = []
    override_rows = []
    for metadata in group["raw_metadata"]:
        meta = ensure_metadata_dict(metadata)
        if meta.get("ai_provenance"):
            ai_rows.append(meta.get("ai_provenance"))
        if meta.get("manual_override_provenance"):
            override_rows.append(meta.get("manual_override_provenance"))
    if ai_rows:
        merged["ai_provenance"] = ai_rows
    if override_rows:
        merged["manual_override_provenance"] = override_rows
    return merged


def deduplicate_lineage_groups(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df.copy()

    result_rows = []
    for _, group in df.groupby("lineage_id", dropna=False):
        group = group.copy()
        group["_completeness_score"] = group.apply(_completeness_score, axis=1)
        group["_description_length"] = group["description"].fillna("").astype(str).str.len()
        group["_date_posted"] = pd.to_datetime(group["date_posted"], errors="coerce")
        group = group.sort_values(
            by=["_completeness_score", "_description_length", "_date_posted"],
            ascending=[False, False, False],
        )
        base = group.iloc[0].copy()

        for column in group.columns:
            if column.startswith("_"):
                continue
            if pd.isna(base.get(column)) or base.get(column) in ("", None):
                candidates = group[column].dropna()
                candidates = candidates[candidates.astype(str) != ""]
                if not candidates.empty:
                    base[column] = candidates.iloc[0]

        if "manual_review" in group.columns:
            base["manual_review"] = bool(group["manual_review"].fillna(False).any())

        if "source" in group.columns:
            base["source"] = ",".join(sorted(group["source"].dropna().astype(str).unique()))
        if "platform" in group.columns:
            base["platform"] = base.get("platform") or base.get("source")

        base["raw_metadata"] = _merge_raw_metadata(group, base.get("raw_metadata"))
        result_rows.append(base.drop(labels=[column for column in group.columns if column.startswith("_")], errors="ignore"))

    return pd.DataFrame(result_rows).reset_index(drop=True)


def update_registry_and_emit_outputs(
    active_source_df: pd.DataFrame,
    final_lineage_df: pd.DataFrame,
    registry_df: pd.DataFrame,
    expired_df: pd.DataFrame,
    run_timestamp,
):
    result = final_lineage_df.copy()
    active_rows = active_source_df.copy()
    run_timestamp = pd.Timestamp(run_timestamp).normalize()

    prior_registry = registry_df.copy()
    if not prior_registry.empty:
        prior_registry["first_seen_at"] = pd.to_datetime(prior_registry["first_seen_at"], errors="coerce")
        prior_registry["last_seen_at"] = pd.to_datetime(prior_registry["last_seen_at"], errors="coerce")
        prior_registry["expired_at"] = pd.to_datetime(prior_registry["expired_at"], errors="coerce")
        prior_registry["price_changed_at"] = pd.to_datetime(prior_registry["price_changed_at"], errors="coerce")

    prior_by_source = {}
    prior_by_lineage = {}
    if not prior_registry.empty:
        prior_by_source = (
            prior_registry.drop_duplicates("source_uid", keep="last")
            .set_index("source_uid")
            .to_dict(orient="index")
        )
        prior_by_lineage = (
            prior_registry.sort_values("last_seen_at")
            .drop_duplicates("lineage_id", keep="last")
            .set_index("lineage_id")
            .to_dict(orient="index")
        )

    registry_rows = []
    for _, row in active_rows.iterrows():
        source_uid = row["source_uid"]
        lineage_id = row["lineage_id"]
        prior_source = prior_by_source.get(source_uid, {})
        prior_lineage = prior_by_lineage.get(lineage_id, {})

        first_seen = prior_source.get("first_seen_at")
        if pd.isna(first_seen) or first_seen is None:
            first_seen = prior_lineage.get("first_seen_at")
        if pd.isna(first_seen) or first_seen is None:
            first_seen = run_timestamp

        previous_price = prior_lineage.get("price_monthly")
        current_price = row.get("price_monthly")
        price_changed = pd.notna(previous_price) and pd.notna(current_price) and float(previous_price) != float(current_price)

        row_record = {
            "source_uid": source_uid,
            "lineage_id": lineage_id,
            "lineage_signature": row.get("lineage_signature"),
            "source": row.get("source"),
            "platform": row.get("platform"),
            "url": row.get("url"),
            "price_monthly": current_price,
            "previous_price_monthly": previous_price,
            "price_changed_at": run_timestamp if price_changed else prior_lineage.get("price_changed_at"),
            "price_dropped": bool(price_changed and float(current_price) < float(previous_price)),
            "full_address": row.get("full_address"),
            "latitude": row.get("latitude"),
            "longitude": row.get("longitude"),
            "description_fingerprint": hashlib.sha1(clean_text(row.get("description", "")).encode("utf-8")).hexdigest(),
            "first_seen_at": first_seen,
            "last_seen_at": run_timestamp,
            "expired_at": pd.NaT,
            "status": "active",
        }
        registry_rows.append(row_record)

    seen_source_uids = set(active_rows["source_uid"].tolist())
    newly_expired_rows = []
    if not prior_registry.empty:
        missing = prior_registry[~prior_registry["source_uid"].isin(seen_source_uids)].copy()
        if not missing.empty:
            missing["expired_at"] = missing["expired_at"].fillna(run_timestamp)
            missing["status"] = "expired"
            missing["reason"] = "missing_from_current_snapshot"
            newly_expired_rows = missing[EXPIRED_COLUMNS].to_dict(orient="records")
            expired_registry_rows = missing.copy()
            expired_registry_rows["expired_at"] = expired_registry_rows["expired_at"].fillna(run_timestamp)
            expired_registry_rows["status"] = "expired"
            registry_rows.extend(expired_registry_rows[REGISTRY_COLUMNS].to_dict(orient="records"))

    registry_updated = pd.DataFrame(registry_rows, columns=REGISTRY_COLUMNS)
    registry_updated = registry_updated.sort_values(["status", "last_seen_at"], ascending=[True, False]).drop_duplicates(
        "source_uid", keep="first"
    )

    expired_updated = expired_df.copy()
    if newly_expired_rows:
        expired_updated = pd.concat([expired_updated, pd.DataFrame(newly_expired_rows)], ignore_index=True)
        expired_updated = expired_updated.drop_duplicates(["source_uid", "expired_at"], keep="last")

    active_lineages = set(registry_updated[registry_updated["status"] == "active"]["lineage_id"].dropna().tolist())
    prior_active_lineages = set(prior_registry[prior_registry["status"] == "active"]["lineage_id"].dropna().tolist())
    expired_lineages = sorted(prior_active_lineages - active_lineages)

    tombstones = []
    for lineage_id in expired_lineages:
        lineage_rows = registry_updated[registry_updated["lineage_id"] == lineage_id]
        if not lineage_rows.empty and not lineage_rows["status"].eq("active").any():
            expired_at = lineage_rows["expired_at"].dropna().max()
            tombstones.append(
                {
                    "lineage_id": lineage_id,
                    "expired_at": expired_at,
                    "reason": "all_source_uids_missing_from_current_snapshot",
                }
            )

    lineage_state = (
        registry_updated.sort_values("last_seen_at")
        .drop_duplicates("lineage_id", keep="last")
        .set_index("lineage_id")
        .to_dict(orient="index")
        if not registry_updated.empty
        else {}
    )

    for index, row in result.iterrows():
        lineage_id = row["lineage_id"]
        lineage_info = lineage_state.get(lineage_id, {})
        first_seen = lineage_info.get("first_seen_at", run_timestamp)
        previous_price = prior_by_lineage.get(lineage_id, {}).get("price_monthly")
        current_price = row.get("price_monthly")
        price_changed = pd.notna(previous_price) and pd.notna(current_price) and float(previous_price) != float(current_price)

        result.at[index, "first_seen_at"] = first_seen
        result.at[index, "last_seen_at"] = run_timestamp
        result.at[index, "days_on_market"] = (run_timestamp - pd.Timestamp(first_seen).normalize()).days
        result.at[index, "previous_price_monthly"] = previous_price
        result.at[index, "price_dropped"] = bool(price_changed and float(current_price) < float(previous_price))
        result.at[index, "price_changed_at"] = run_timestamp if price_changed else prior_by_lineage.get(lineage_id, {}).get("price_changed_at")

        metadata = ensure_metadata_dict(row.get("raw_metadata"))
        if price_changed:
            metadata["price_history"] = {
                "previous_price_monthly": previous_price,
                "current_price_monthly": current_price,
                "price_changed_at": run_timestamp.isoformat(),
            }
        result.at[index, "raw_metadata"] = metadata

    tombstones_df = pd.DataFrame(tombstones, columns=["lineage_id", "expired_at", "reason"])
    return result, registry_updated, expired_updated, tombstones_df
