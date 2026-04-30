from __future__ import annotations

from pathlib import Path
from typing import Any

from price_scoring.pipeline import predict_single_listing


DEFAULT_MODEL_PATH = Path("artifacts/price_model/latest/model/price_model.joblib")


def predict_rental_price(model_path: str | Path = DEFAULT_MODEL_PATH, **features: Any) -> dict[str, float]:
    return predict_single_listing(model_path=model_path, features=features)
