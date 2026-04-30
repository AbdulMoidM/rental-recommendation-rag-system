from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd


@dataclass
class FraudProviderRecord:
    item_id: str
    image_path: str = ""
    image_url: str = ""


class BaseFraudAPIProvider:
    def score(self, records: list[FraudProviderRecord]) -> pd.DataFrame:
        raise NotImplementedError


class CSVPredictionProvider(BaseFraudAPIProvider):
    def __init__(self, csv_path: Path, id_column: str = "image_id"):
        self.csv_path = Path(csv_path)
        self.id_column = id_column
        self.frame = pd.read_csv(self.csv_path)
        if self.id_column not in self.frame.columns:
            raise ValueError(f"{self.csv_path} is missing the provider id column {self.id_column!r}")

    def score(self, records: list[FraudProviderRecord]) -> pd.DataFrame:
        requested_ids = [record.item_id for record in records]
        subset = self.frame[self.frame[self.id_column].astype(str).isin(requested_ids)].copy()
        subset[self.id_column] = subset[self.id_column].astype(str)
        return subset


class NullFraudAPIProvider(BaseFraudAPIProvider):
    def score(self, records: list[FraudProviderRecord]) -> pd.DataFrame:
        return pd.DataFrame({"item_id": [record.item_id for record in records], "api_positive_prob": [0.0] * len(records)})
