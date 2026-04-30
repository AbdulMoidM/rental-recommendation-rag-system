import unittest

import pandas as pd

from data_transform.pipeline.historical_seed import (
    seed_registry_from_history,
    validate_seed_registry,
)
from data_transform.pipeline.step_5_lineage import compute_lineage


class HistoricalSeedTests(unittest.TestCase):
    def test_compute_lineage_groups_matching_address_rows(self):
        rows = pd.DataFrame(
            [
                {
                    "source_uid": "a",
                    "source": "kijiji",
                    "platform": "kijiji",
                    "url": "https://example.com/a",
                    "address": "123 Main St",
                    "full_address": "123 Main St, Vancouver",
                    "description": "Bright one bedroom with laundry and parking",
                    "beds": 1,
                    "sqft": 600,
                    "latitude": 49.28,
                    "longitude": -123.12,
                },
                {
                    "source_uid": "b",
                    "source": "rew",
                    "platform": "rew",
                    "url": "https://example.com/b",
                    "address": "123 Main St",
                    "full_address": "123 Main St, Vancouver",
                    "description": "Bright 1 bedroom with parking and in suite laundry",
                    "beds": 1,
                    "sqft": 610,
                    "latitude": 49.2802,
                    "longitude": -123.1199,
                },
                {
                    "source_uid": "c",
                    "source": "rew",
                    "platform": "rew",
                    "url": "https://example.com/c",
                    "address": "999 Other St",
                    "full_address": "999 Other St, Vancouver",
                    "description": "Different apartment entirely",
                    "beds": 2,
                    "sqft": 800,
                    "latitude": 49.25,
                    "longitude": -123.09,
                },
            ]
        )

        result = compute_lineage(rows, pd.DataFrame())

        by_source = result.set_index("source_uid")
        self.assertEqual(by_source.loc["a", "lineage_id"], by_source.loc["b", "lineage_id"])
        self.assertNotEqual(by_source.loc["a", "lineage_id"], by_source.loc["c", "lineage_id"])

    def test_seed_registry_uses_historical_dates_and_ignores_stale_only_rows(self):
        run_timestamp = pd.Timestamp("2026-04-05")
        current_active = pd.DataFrame(
            [
                {
                    "source_uid": "source-1",
                    "lineage_id": "lineage-a",
                    "lineage_signature": "sig-a",
                    "source": "kijiji",
                    "platform": "kijiji",
                    "url": "https://example.com/a",
                    "price_monthly": 2100,
                    "full_address": "123 Main St",
                    "latitude": 49.28,
                    "longitude": -123.12,
                    "description_fingerprint": "desc-a",
                },
                {
                    "source_uid": "source-2",
                    "lineage_id": "lineage-b",
                    "lineage_signature": "sig-b",
                    "source": "rew",
                    "platform": "rew",
                    "url": "https://example.com/b",
                    "price_monthly": 2400,
                    "full_address": "456 Oak St",
                    "latitude": 49.26,
                    "longitude": -123.1,
                    "description_fingerprint": "desc-b",
                },
            ]
        )

        historical_observations = pd.DataFrame(
            [
                {"source_uid": "source-1", "observed_at": pd.Timestamp("2026-02-10"), "price_monthly": 2200},
                {"source_uid": "source-1", "observed_at": pd.Timestamp("2026-03-10"), "price_monthly": 2100},
                {"source_uid": "stale-old", "observed_at": pd.Timestamp("2026-02-01"), "price_monthly": 1500},
            ]
        )

        registry_df, report = seed_registry_from_history(current_active, historical_observations, run_timestamp)
        validation = validate_seed_registry(registry_df, current_active, run_timestamp)

        self.assertEqual(len(registry_df), 2)
        self.assertEqual(set(registry_df["source_uid"]), {"source-1", "source-2"})
        self.assertEqual(report["historical_match_count"], 1)
        self.assertEqual(report["seeded_row_count"], 2)
        self.assertTrue(validation["is_valid"])

        row_a = registry_df.set_index("source_uid").loc["source-1"]
        row_b = registry_df.set_index("source_uid").loc["source-2"]

        self.assertEqual(pd.Timestamp(row_a["first_seen_at"]), pd.Timestamp("2026-02-10"))
        self.assertEqual(pd.Timestamp(row_a["last_seen_at"]), pd.Timestamp("2026-03-10"))
        self.assertEqual(float(row_a["price_monthly"]), 2100.0)
        self.assertEqual(float(row_a["previous_price_monthly"]), 2200.0)
        self.assertTrue(bool(row_a["price_dropped"]))

        self.assertEqual(pd.Timestamp(row_b["first_seen_at"]), run_timestamp)
        self.assertEqual(pd.Timestamp(row_b["last_seen_at"]), run_timestamp)
        self.assertEqual(float(row_b["price_monthly"]), 2400.0)
        self.assertTrue(pd.isna(row_b["previous_price_monthly"]))


if __name__ == "__main__":
    unittest.main()
