import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from data_transform.config import JUDGE_CACHE_VERSION
from data_transform.pipeline.step_4b_ai_judge import apply_ai_judge, _row_fingerprint


class AIJudgeTests(unittest.TestCase):
    def test_apply_ai_judge_ignores_old_cache_version_and_applies_openai_result(self):
        df = pd.DataFrame(
            [
                {
                    "source_uid": "source-1",
                    "source": "rew",
                    "url": "https://example.com/a",
                    "price_monthly": 2300,
                    "property_type": "apartment",
                    "beds": 1,
                    "bathrooms": 1,
                    "sqft": 650,
                    "primary_image": "https://example.com/a.jpg",
                    "full_address": "123 Main St, Vancouver",
                    "description": "Bright one bedroom apartment near transit.",
                    "review_reasons": "anomaly_detected",
                    "recommended_action": "review_anomaly_context",
                    "exclude_from_unified_rental": False,
                    "needs_judge": True,
                    "review_bucket": "",
                    "manual_review": False,
                    "raw_metadata": "{}",
                }
            ]
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "judge_cache.json"
            row = df.iloc[0]
            cache_path.write_text(
                json.dumps(
                    {
                        "source-1": {
                            "cache_version": "old_contract",
                            "fingerprint": _row_fingerprint(row),
                            "review_bucket": "audit_only",
                            "recommended_action": "No action needed",
                            "confidence": 0.2,
                            "judge_reason": "stale",
                        }
                    }
                ),
                encoding="utf-8",
            )

            fake_items = [
                {
                    "row_id": "0",
                    "review_bucket": "human_fixable",
                    "recommended_action": "Verify anomaly context",
                    "confidence": 0.82,
                    "judge_reason": "Price and metadata look recoverable but require human confirmation.",
                }
            ]
            with patch("data_transform.pipeline.step_4b_ai_judge._run_openai_judge", return_value=fake_items) as runner:
                judged = apply_ai_judge(df, provider="openai", cache_path=cache_path, batch_size=4)
                runner.assert_called_once()

            row = judged.iloc[0]
            self.assertEqual(row["review_bucket"], "human_fixable")
            self.assertTrue(bool(row["manual_review"]))
            self.assertFalse(bool(row["needs_judge"]))

            cache = json.loads(cache_path.read_text())
            self.assertEqual(cache["source-1"]["cache_version"], JUDGE_CACHE_VERSION)


if __name__ == "__main__":
    unittest.main()
