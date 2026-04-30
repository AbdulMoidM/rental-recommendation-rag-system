import unittest

import pandas as pd

from data_transform.pipeline.final_quality import apply_quality_review_rules, normalize_review_buckets


class FinalQualityTests(unittest.TestCase):
    def test_sparse_low_signal_row_becomes_audit_only_not_manual_review(self):
        unified = pd.DataFrame(
            [
                {
                    "lineage_id": "bad-1",
                    "source_uid": "source-2",
                    "url": "https://example.com/bad",
                    "property_type": None,
                    "description": "",
                    "primary_image": None,
                    "beds": None,
                    "bathrooms": None,
                    "sqft": None,
                    "latitude": None,
                    "longitude": None,
                    "full_address": "",
                    "city": "",
                    "price_monthly": 1900,
                    "manual_review": False,
                    "raw_metadata": "{}",
                }
            ]
        )

        enriched, summary = apply_quality_review_rules(unified, pd.DataFrame())
        bad_row = enriched.iloc[0]

        self.assertFalse(bool(bad_row["manual_review"]))
        self.assertTrue(bool(bad_row["exclude_from_unified_rental"]))
        self.assertEqual(bad_row["review_bucket"], "audit_only")
        self.assertIn("missing_property_type", bad_row["review_reasons"])
        self.assertEqual(summary["quality_excluded_count"], 1)

    def test_description_dropped_by_pipeline_becomes_pipeline_bug(self):
        unified = pd.DataFrame(
            [
                {
                    "lineage_id": "bug-1",
                    "source_uid": "source-3",
                    "url": "https://example.com/bug",
                    "property_type": "apartment",
                    "description": "",
                    "primary_image": "https://example.com/img.jpg",
                    "beds": 1,
                    "bathrooms": 1,
                    "sqft": 650,
                    "latitude": 49.28,
                    "longitude": -123.12,
                    "full_address": "123 Main St, Vancouver",
                    "city": "Vancouver",
                    "price_monthly": 2200,
                    "manual_review": False,
                    "raw_metadata": '{"description": "Original source text that should not be empty downstream."}',
                }
            ]
        )

        enriched, _ = apply_quality_review_rules(unified, pd.DataFrame())
        row = enriched.iloc[0]

        self.assertTrue(bool(row["manual_review"]))
        self.assertEqual(row["review_bucket"], "pipeline_bug")
        self.assertIn("description_dropped_by_pipeline", row["review_reasons"])
        self.assertEqual(row["recommended_action"], "report_parser_bug")

    def test_non_actionable_anomaly_combos_are_normalized_back_to_audit_only(self):
        rows = pd.DataFrame(
            [
                {
                    "lineage_id": "lineage-1",
                    "source_uid": "source-4",
                    "url": "https://example.com/1",
                    "review_reasons": "anomaly_detected",
                    "review_bucket": "human_fixable",
                    "recommended_action": "review_anomaly_context",
                    "needs_judge": False,
                    "manual_review": True,
                    "judge_reason": "Judge initially escalated the anomaly.",
                },
                {
                    "lineage_id": "lineage-2",
                    "source_uid": "source-5",
                    "url": "https://example.com/2",
                    "review_reasons": "missing_unit_details|anomaly_detected|large_dedup_cluster",
                    "review_bucket": "human_fixable",
                    "recommended_action": "check_dedupe_cluster",
                    "needs_judge": False,
                    "manual_review": True,
                    "judge_reason": "",
                },
                {
                    "lineage_id": "lineage-3",
                    "source_uid": "source-6",
                    "url": "https://example.com/3",
                    "review_reasons": "anomaly_detected|ai_touched|ai_filled_critical_fields",
                    "review_bucket": "human_fixable",
                    "recommended_action": "verify_ai_extraction",
                    "needs_judge": False,
                    "manual_review": True,
                    "judge_reason": "AI changed critical fields.",
                },
            ]
        )

        normalized = normalize_review_buckets(rows)

        self.assertEqual(normalized.iloc[0]["review_bucket"], "audit_only")
        self.assertFalse(bool(normalized.iloc[0]["manual_review"]))
        self.assertEqual(normalized.iloc[1]["review_bucket"], "audit_only")
        self.assertFalse(bool(normalized.iloc[1]["manual_review"]))
        self.assertEqual(normalized.iloc[2]["review_bucket"], "human_fixable")
        self.assertTrue(bool(normalized.iloc[2]["manual_review"]))


if __name__ == "__main__":
    unittest.main()
