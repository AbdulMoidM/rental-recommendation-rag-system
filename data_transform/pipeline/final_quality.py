import pandas as pd

from data_transform.pipeline.step_5_lineage import ensure_metadata_dict


REVIEW_BUCKETS = ["audit_only", "human_fixable", "pipeline_bug"]
MANUAL_REVIEW_BUCKETS = {"human_fixable", "pipeline_bug"}
NON_ACTIONABLE_REASON_SET = {"anomaly_detected", "missing_unit_details", "large_dedup_cluster"}


def _is_blank(value):
    if pd.isna(value):
        return True
    if isinstance(value, str):
        return not value.strip() or value.strip().lower() in {"nan", "none", "unknown"}
    return False


def _description_length(value):
    if _is_blank(value):
        return 0
    return len(str(value).strip())


def _metadata_description_length(raw_metadata):
    metadata = ensure_metadata_dict(raw_metadata)
    description = metadata.get("description")
    if _is_blank(description):
        return 0
    return len(str(description).strip())


def _duplicate_membership_count(raw_metadata):
    metadata = ensure_metadata_dict(raw_metadata)
    members = metadata.get("duplicate_membership")
    if isinstance(members, list):
        return len(members)
    return 0


def _ai_filled_fields(raw_metadata):
    metadata = ensure_metadata_dict(raw_metadata)
    provenance = metadata.get("ai_provenance") or {}
    if isinstance(provenance, list):
        combined = []
        for item in provenance:
            if isinstance(item, dict):
                fields = item.get("filled_fields")
                if isinstance(fields, list):
                    combined.extend(str(field) for field in fields)
        return list(dict.fromkeys(combined))

    if isinstance(provenance, dict):
        fields = provenance.get("filled_fields")
        if isinstance(fields, list):
            return [str(field) for field in fields]
    return []


def _set_bucket(current_bucket, new_bucket):
    priority = {"": 0, "audit_only": 1, "human_fixable": 2, "pipeline_bug": 3}
    if priority[new_bucket] > priority.get(current_bucket or "", 0):
        return new_bucket
    return current_bucket


def _reason_tokens(reason_text):
    if _is_blank(reason_text):
        return set()
    return {
        token.strip()
        for token in str(reason_text).split("|")
        if token and token.strip()
    }


def apply_quality_review_rules(unified_df: pd.DataFrame, anomalies_df: pd.DataFrame):
    result = unified_df.copy()
    result["review_reasons"] = ""
    result["review_bucket"] = ""
    result["recommended_action"] = ""
    result["needs_judge"] = False
    result["exclude_from_unified_rental"] = False
    result["manual_review"] = False

    anomaly_lineages = set()
    if anomalies_df is not None and not anomalies_df.empty and "lineage_id" in anomalies_df.columns:
        anomaly_lineages = set(anomalies_df["lineage_id"].dropna().astype(str).tolist())

    critical_ai_fields = {"property_type", "beds", "bathrooms", "sqft"}

    reason_strings = []
    bucket_values = []
    recommended_actions = []
    judge_flags = []
    exclude_flags = []
    manual_review_flags = []

    for _, row in result.iterrows():
        reasons = []
        bucket = ""
        recommended_action = ""
        needs_judge = False
        exclude = False

        description_length = _description_length(row.get("description"))
        metadata_description_length = _metadata_description_length(row.get("raw_metadata"))
        has_image = not _is_blank(row.get("primary_image"))
        has_coords = pd.notna(row.get("latitude")) and pd.notna(row.get("longitude"))
        has_address = not _is_blank(row.get("full_address")) or not _is_blank(row.get("city"))
        has_location_signal = has_coords or has_address
        has_content_signal = description_length > 0 or has_image
        has_beds = pd.notna(row.get("beds"))
        has_bathrooms = pd.notna(row.get("bathrooms"))
        has_sqft = pd.notna(row.get("sqft"))
        duplicate_count = _duplicate_membership_count(row.get("raw_metadata"))
        ai_fields = _ai_filled_fields(row.get("raw_metadata"))
        ai_critical_fills = [field for field in ai_fields if field in critical_ai_fields]

        if not has_image:
            reasons.append("missing_primary_image")
            bucket = _set_bucket(bucket, "audit_only")
            recommended_action = recommended_action or "keep_with_lower_confidence"

        if not has_beds and not has_bathrooms and not has_sqft:
            reasons.append("missing_unit_details")
            bucket = _set_bucket(bucket, "audit_only")
            recommended_action = recommended_action or "keep_with_lower_confidence"

        if _is_blank(row.get("property_type")):
            reasons.append("missing_property_type")
            if has_content_signal or has_location_signal:
                bucket = _set_bucket(bucket, "human_fixable")
                recommended_action = "fill_property_type"
            else:
                bucket = _set_bucket(bucket, "audit_only")
                recommended_action = "confirm_exclusion"
                exclude = True

        if description_length == 0:
            reasons.append("missing_description")
            if metadata_description_length > 0:
                reasons.append("description_dropped_by_pipeline")
                bucket = _set_bucket(bucket, "pipeline_bug")
                recommended_action = "report_parser_bug"
            elif not has_image and not has_location_signal:
                reasons.append("low_signal_listing")
                reasons.append("weak_location_and_media")
                bucket = _set_bucket(bucket, "audit_only")
                recommended_action = recommended_action or "confirm_exclusion"
                exclude = True
            else:
                bucket = _set_bucket(bucket, "audit_only")
                recommended_action = recommended_action or "keep_with_lower_confidence"

        if not has_location_signal:
            reasons.append("missing_location")
            if description_length < 40 and not has_image:
                reasons.append("weak_location_and_media")
                bucket = _set_bucket(bucket, "audit_only")
                recommended_action = recommended_action or "confirm_exclusion"
                exclude = True

        if pd.notna(row.get("price_monthly")) and float(row.get("price_monthly")) >= 10000:
            reasons.append("high_price_review")
            bucket = _set_bucket(bucket, "human_fixable")
            recommended_action = "verify_price_monthly"

        if str(row.get("lineage_id")) in anomaly_lineages:
            reasons.append("anomaly_detected")
            needs_judge = True
            if not recommended_action:
                recommended_action = "review_anomaly_context"

        if duplicate_count >= 3:
            reasons.append("large_dedup_cluster")
            needs_judge = True
            if not recommended_action:
                recommended_action = "check_dedupe_cluster"

        if ai_fields:
            reasons.append("ai_touched")
            if ai_critical_fills:
                reasons.append("ai_filled_critical_fields")
                needs_judge = True
                recommended_action = recommended_action or "verify_ai_extraction"
            elif not recommended_action:
                recommended_action = "sample_ai_output"

        if not reasons:
            bucket = ""
            recommended_action = ""

        reason_text = "|".join(dict.fromkeys(reasons))
        bucket_values.append(bucket)
        recommended_actions.append(recommended_action)
        reason_strings.append(reason_text)
        judge_flags.append(needs_judge)
        exclude_flags.append(bool(exclude))
        manual_review_flags.append(bucket in MANUAL_REVIEW_BUCKETS)

    result["review_reasons"] = reason_strings
    result["review_bucket"] = bucket_values
    result["recommended_action"] = recommended_actions
    result["needs_judge"] = judge_flags
    result["exclude_from_unified_rental"] = exclude_flags
    result["manual_review"] = manual_review_flags

    summary = {
        "audit_only_count": int((result["review_bucket"] == "audit_only").sum()),
        "judge_candidate_count": int(result["needs_judge"].fillna(False).sum()),
        "quality_manual_review_count": int(result["manual_review"].fillna(False).sum()),
        "quality_excluded_count": int(result["exclude_from_unified_rental"].fillna(False).sum()),
    }
    return result, summary


def normalize_review_buckets(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    result = df.copy()

    for index, row in result.iterrows():
        reason_tokens = _reason_tokens(row.get("review_reasons"))
        if not reason_tokens:
            continue

        has_non_actionable_only = reason_tokens.issubset(NON_ACTIONABLE_REASON_SET)
        has_manual_bucket = row.get("review_bucket") in MANUAL_REVIEW_BUCKETS

        if has_manual_bucket and has_non_actionable_only:
            result.at[index, "review_bucket"] = "audit_only"
            result.at[index, "recommended_action"] = "keep_with_lower_confidence"
            existing_reason = str(row.get("judge_reason") or "").strip()
            normalization_note = "Normalized to audit_only because the flagged issues are non-actionable quality signals."
            result.at[index, "judge_reason"] = (
                f"{existing_reason} {normalization_note}".strip()
                if existing_reason
                else normalization_note
            )
            result.at[index, "manual_review"] = False
            result.at[index, "needs_judge"] = False

    return result
