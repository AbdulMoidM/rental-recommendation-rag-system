import pandas as pd


FINAL_COLUMNS = [
    "source_uid",
    "lineage_id",
    "source",
    "platform",
    "url",
    "price_monthly",
    "property_type",
    "description",
    "beds",
    "bathrooms",
    "sqft",
    "is_furnished",
    "has_parking",
    "utilities_inc",
    "has_laundry",
    "pets_policy",
    "floor",
    "date_posted",
    "first_seen_at",
    "last_seen_at",
    "days_on_market",
    "price_dropped",
    "previous_price_monthly",
    "price_changed_at",
    "primary_image",
    "manual_review",
    "is_verified",
    "host_is_superhost",
    "review_score",
    "num_reviews",
    "city",
    "address",
    "unit_number",
    "postal_code",
    "latitude",
    "longitude",
    "full_address",
    "distance_to_sfu_km",
    "distance_to_ubc_km",
    "distance_to_nearest_skytrain_km",
    "female_only",
    "senior_only",
    "income_restricted",
    "raw_metadata",
]

TOMBSTONE_COLUMNS = ["lineage_id", "expired_at", "reason"]


def _to_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _count_bool(series: pd.Series) -> int:
    return int(series.fillna(False).sum())


def _build_integrity_counts(unified_df: pd.DataFrame) -> dict:
    price = _to_numeric(unified_df["price_monthly"])
    days_on_market = _to_numeric(unified_df["days_on_market"])
    latitude = _to_numeric(unified_df["latitude"])
    longitude = _to_numeric(unified_df["longitude"])
    first_seen = pd.to_datetime(unified_df["first_seen_at"], errors="coerce")
    last_seen = pd.to_datetime(unified_df["last_seen_at"], errors="coerce")
    previous_price = _to_numeric(unified_df["previous_price_monthly"])

    return {
        "duplicate_source_uid_count": int(unified_df["source_uid"].duplicated().sum()),
        "nonpositive_price_count": _count_bool(price <= 0),
        "price_over_cap_count": _count_bool(price > 20000),
        "negative_days_on_market_count": _count_bool(days_on_market < 0),
        "first_seen_after_last_seen_count": _count_bool(first_seen > last_seen),
        "latitude_out_of_range_count": _count_bool(latitude.abs() > 90),
        "longitude_out_of_range_count": _count_bool(longitude.abs() > 180),
        "price_drop_without_previous_price_count": _count_bool(unified_df["price_dropped"].fillna(False) & previous_price.isna()),
    }


def ensure_columns(df: pd.DataFrame, columns):
    result = df.copy()
    for column in columns:
        if column not in result.columns:
            result[column] = None
    return result[columns]


def validate_final_outputs(unified_df: pd.DataFrame, tombstones_df: pd.DataFrame, review_df: pd.DataFrame):
    unified_df = ensure_columns(unified_df, FINAL_COLUMNS)
    tombstones_df = ensure_columns(tombstones_df, TOMBSTONE_COLUMNS)

    required_unified = ["source_uid", "lineage_id", "url", "price_monthly", "raw_metadata"]
    missing_required = [column for column in required_unified if unified_df[column].isna().any()]
    if missing_required:
        raise ValueError(f"Unified output is missing required values in columns: {missing_required}")

    if unified_df["lineage_id"].duplicated().any():
        duplicates = unified_df[unified_df["lineage_id"].duplicated(keep=False)]["lineage_id"].tolist()
        raise ValueError(f"Unified output contains duplicate lineage_id values: {duplicates[:10]}")

    integrity_counts = _build_integrity_counts(unified_df)
    failing_integrity = {key: value for key, value in integrity_counts.items() if value > 0}
    if failing_integrity:
        raise ValueError(f"Unified output failed integrity checks: {failing_integrity}")

    if review_df is not None and not review_df.empty and "manual_review" in review_df.columns:
        invalid = review_df[review_df["manual_review"] != True]
        if not invalid.empty:
            raise ValueError("manual_review_queue.csv contains rows without manual_review = True")
    if review_df is not None and not review_df.empty and "review_bucket" in review_df.columns:
        invalid_buckets = review_df[~review_df["review_bucket"].isin(["human_fixable", "pipeline_bug"])]
        if not invalid_buckets.empty:
            raise ValueError("manual_review_queue.csv contains rows outside human_fixable/pipeline_bug")

    return unified_df, tombstones_df


def build_validation_report(unified_df: pd.DataFrame, tombstones_df: pd.DataFrame, review_df: pd.DataFrame):
    unified_df = ensure_columns(unified_df, FINAL_COLUMNS)
    tombstones_df = ensure_columns(tombstones_df, TOMBSTONE_COLUMNS)

    required_unified = ["source_uid", "lineage_id", "url", "price_monthly", "raw_metadata"]
    missing_required_counts = {
        column: int(unified_df[column].isna().sum())
        for column in required_unified
    }
    duplicate_lineage_count = int(unified_df["lineage_id"].duplicated().sum())
    integrity_counts = _build_integrity_counts(unified_df)
    review_count = int(len(review_df)) if review_df is not None else 0
    invalid_review_count = (
        int((review_df["manual_review"] != True).sum())
        if review_df is not None and not review_df.empty and "manual_review" in review_df.columns
        else 0
    )
    invalid_review_bucket_count = (
        int((~review_df["review_bucket"].isin(["human_fixable", "pipeline_bug"])).sum())
        if review_df is not None and not review_df.empty and "review_bucket" in review_df.columns
        else 0
    )

    return {
        "unified_row_count": int(len(unified_df)),
        "tombstone_row_count": int(len(tombstones_df)),
        "manual_review_row_count": review_count,
        "missing_required_counts": missing_required_counts,
        "duplicate_lineage_count": duplicate_lineage_count,
        "integrity_counts": integrity_counts,
        "invalid_manual_review_count": invalid_review_count,
        "invalid_review_bucket_count": invalid_review_bucket_count,
        "is_valid": not any(missing_required_counts.values())
        and duplicate_lineage_count == 0
        and not any(integrity_counts.values())
        and invalid_review_count == 0
        and invalid_review_bucket_count == 0,
        # review_bucket validity is part of the frozen review contract
        "review_contract_valid": invalid_review_bucket_count == 0,
    }
