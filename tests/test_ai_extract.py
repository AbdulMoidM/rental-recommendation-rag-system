import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from data_transform.config import AI_CACHE_VERSION
from data_transform.pipeline.step_4_ai_extract import (
    _cache_key_for_row,
    _missing_ai_fields,
    _should_send_to_ai,
    apply_ai_enrichment,
)


class AIExtractTests(unittest.TestCase):
    def test_should_send_to_ai_for_publishable_row_with_missing_structured_fields(self):
        row = pd.Series(
            {
                "source_uid": "abc",
                "source": "rew",
                "url": "https://example.com/a",
                "price_monthly": 2400,
                "property_type": None,
                "beds": None,
                "bathrooms": None,
                "sqft": None,
                "pets_policy": None,
                "description": (
                    "Bright one bedroom apartment with full kitchen, one bathroom, "
                    "roughly 700 square feet, and pet friendly terms near transit."
                ),
                "primary_image": "https://example.com/a.jpg",
                "full_address": "123 Main St, Vancouver",
                "city": "Vancouver",
                "latitude": 49.28,
                "longitude": -123.12,
                "raw_metadata": '{"title": "Bright rental"}',
            }
        )

        missing_fields = _missing_ai_fields(row)
        self.assertEqual(missing_fields, ["property_type", "beds", "bathrooms", "sqft", "pets_policy"])
        self.assertTrue(_should_send_to_ai(row, missing_fields))

    def test_should_not_send_to_ai_when_two_missing_fields_lack_textual_evidence(self):
        row = pd.Series(
            {
                "source_uid": "def",
                "source": "rew",
                "url": "https://example.com/b",
                "price_monthly": 2100,
                "property_type": "apartment",
                "beds": None,
                "bathrooms": None,
                "sqft": 650,
                "pets_policy": "No Pets",
                "description": "Bright rental near transit and shopping. Clean, quiet building.",
                "primary_image": "https://example.com/b.jpg",
                "full_address": "456 Oak St, Vancouver",
                "city": "Vancouver",
                "latitude": 49.26,
                "longitude": -123.10,
                "raw_metadata": '{"title": "Bright rental"}',
            }
        )

        missing_fields = _missing_ai_fields(row)
        self.assertEqual(missing_fields, ["beds", "bathrooms"])
        self.assertFalse(_should_send_to_ai(row, missing_fields))

    def test_apply_ai_enrichment_reuses_only_versioned_exact_cache_match(self):
        df = pd.DataFrame(
            [
                {
                    "source_uid": "abc",
                    "source": "rew",
                    "url": "https://example.com/a",
                    "price_monthly": 2400,
                    "property_type": None,
                    "beds": None,
                    "bathrooms": None,
                    "sqft": None,
                    "pets_policy": None,
                    "description": (
                        "Bright one bedroom apartment with full kitchen, one bathroom, "
                        "roughly 700 square feet, and pet friendly terms near transit."
                    ),
                    "primary_image": "https://example.com/a.jpg",
                    "full_address": "123 Main St, Vancouver",
                    "city": "Vancouver",
                    "latitude": 49.28,
                    "longitude": -123.12,
                    "manual_review": False,
                    "raw_metadata": '{"title": "Bright rental"}',
                }
            ]
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "ai_cache.json"
            row = df.iloc[0]
            cache_key, fingerprint = _cache_key_for_row(row)
            cache_path.write_text(
                (
                    '{\n'
                    f'  "{cache_key}": {{\n'
                    f'    "cache_version": "{AI_CACHE_VERSION}",\n'
                    f'    "fingerprint": "{fingerprint}",\n'
                    '    "result": {\n'
                    '      "property_type": "apartment",\n'
                    '      "beds": 1,\n'
                    '      "bathrooms": 1,\n'
                    '      "sqft": 700,\n'
                    '      "pets_policy": "Pets Allowed"\n'
                    '    }\n'
                    '  }\n'
                    '}\n'
                ),
                encoding="utf-8",
            )

            with patch("data_transform.pipeline.step_4_ai_extract._run_gemini_batch") as runner:
                enriched = apply_ai_enrichment(df, cache_path=cache_path)
                runner.assert_not_called()

            row = enriched.iloc[0]
            self.assertEqual(row["property_type"], "apartment")
            self.assertEqual(float(row["beds"]), 1.0)
            self.assertEqual(float(row["bathrooms"]), 1.0)
            self.assertEqual(int(row["sqft"]), 700)
            self.assertEqual(row["pets_policy"], "Pets Allowed")
            self.assertFalse(bool(row["manual_review"]))


if __name__ == "__main__":
    unittest.main()
