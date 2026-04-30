import unittest

import pandas as pd

from data_transform.pipeline.schema_validation import build_validation_report, validate_final_outputs


class SchemaValidationTests(unittest.TestCase):
    def test_validate_final_outputs_and_report(self):
        unified = pd.DataFrame(
            [
                {
                    "source_uid": "source-1",
                    "lineage_id": "lineage-1",
                    "url": "https://example.com/a",
                    "price_monthly": 2100,
                    "raw_metadata": "{}",
                    "manual_review": False,
                    "days_on_market": 5,
                    "first_seen_at": "2026-04-01",
                    "last_seen_at": "2026-04-06",
                    "latitude": 49.28,
                    "longitude": -123.12,
                    "price_dropped": False,
                    "previous_price_monthly": None,
                }
            ]
        )
        tombstones = pd.DataFrame(columns=["lineage_id", "expired_at", "reason"])
        review = pd.DataFrame(columns=["manual_review"])

        validated_unified, validated_tombstones = validate_final_outputs(unified, tombstones, review)
        report = build_validation_report(validated_unified, validated_tombstones, review)

        self.assertEqual(len(validated_unified), 1)
        self.assertEqual(len(validated_tombstones), 0)
        self.assertTrue(report["is_valid"])
        self.assertTrue(report["review_contract_valid"])
        self.assertEqual(report["duplicate_lineage_count"], 0)
        self.assertEqual(report["missing_required_counts"]["source_uid"], 0)
        self.assertEqual(report["integrity_counts"]["duplicate_source_uid_count"], 0)

    def test_validate_final_outputs_rejects_bad_integrity(self):
        unified = pd.DataFrame(
            [
                {
                    "source_uid": "source-1",
                    "lineage_id": "lineage-1",
                    "url": "https://example.com/a",
                    "price_monthly": -10,
                    "raw_metadata": "{}",
                    "manual_review": False,
                    "days_on_market": -1,
                    "first_seen_at": "2026-04-06",
                    "last_seen_at": "2026-04-01",
                    "latitude": 95.0,
                    "longitude": -123.12,
                    "price_dropped": True,
                    "previous_price_monthly": None,
                }
            ]
        )
        tombstones = pd.DataFrame(columns=["lineage_id", "expired_at", "reason"])
        review = pd.DataFrame(columns=["manual_review"])

        with self.assertRaises(ValueError):
            validate_final_outputs(unified, tombstones, review)


if __name__ == "__main__":
    unittest.main()
