import argparse
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score

from .config import MODULE_ROOT
from .utils import load_module_env, now_utc_iso, save_json


LOGGER = logging.getLogger("fraud_detection_cascade.calibration")


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Fit or apply the error-risk calibrator.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    fit = subparsers.add_parser("fit", help="Fit Platt-style error calibration on model predictions.")
    fit.add_argument("--artifact-dir", type=Path, required=True)
    fit.add_argument("--predictions-csv", type=Path, default=None)
    fit.add_argument("--split", default="val")
    fit.add_argument("--verbose", action="store_true")

    return parser


def _feature_transform(confidence: np.ndarray) -> np.ndarray:
    clipped = np.clip(confidence, 1e-6, 1.0 - 1e-6)
    logits = np.log(clipped / (1.0 - clipped))
    return logits.reshape(-1, 1)


def load_predictions(predictions_csv: Path) -> pd.DataFrame:
    frame = pd.read_csv(predictions_csv)
    required = {"local_confidence", "local_prediction", "y_true"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"Predictions file is missing required columns: {sorted(missing)}")
    return frame


def fit_calibrator(predictions_frame: pd.DataFrame, split: str) -> tuple[LogisticRegression, dict]:
    if "split" in predictions_frame.columns:
        fit_frame = predictions_frame[predictions_frame["split"].astype(str) == split].copy()
        if fit_frame.empty:
            raise ValueError(f"No rows found for split={split!r} in predictions frame.")
    else:
        fit_frame = predictions_frame.copy()

    fit_frame["error_label"] = (fit_frame["local_prediction"].astype(int) != fit_frame["y_true"].astype(int)).astype(int)
    fallback_used = False
    if fit_frame["error_label"].nunique() < 2:
        candidate = predictions_frame.copy()
        candidate["error_label"] = (candidate["local_prediction"].astype(int) != candidate["y_true"].astype(int)).astype(int)
        if candidate["error_label"].nunique() < 2:
            labels = candidate["error_label"].to_numpy(dtype=int)
            constant_probability = float(labels.mean())
            model = ConstantErrorModel(probability=constant_probability)
            metrics = {
                "split": split,
                "row_count": int(len(candidate)),
                "brier": float(brier_score_loss(labels, np.full(len(labels), constant_probability))),
                "roc_auc": None,
                "error_rate": constant_probability,
                "fallback_used": True,
                "constant_model": True,
            }
            return model, metrics
        fit_frame = candidate
        fallback_used = True

    features = _feature_transform(fit_frame["local_confidence"].to_numpy(dtype=float))
    labels = fit_frame["error_label"].to_numpy(dtype=int)

    calibrator = LogisticRegression(max_iter=1000)
    calibrator.fit(features, labels)

    error_prob = calibrator.predict_proba(features)[:, 1]
    metrics = {
        "split": split,
        "row_count": int(len(fit_frame)),
        "brier": float(brier_score_loss(labels, error_prob)),
        "roc_auc": float(roc_auc_score(labels, error_prob)),
        "error_rate": float(labels.mean()),
        "fallback_used": fallback_used,
        "constant_model": False,
    }
    return calibrator, metrics


@dataclass
class ErrorRiskCalibrator:
    model: object

    @classmethod
    def from_artifact_dir(cls, artifact_dir: Path):
        artifact_dir = Path(artifact_dir)
        json_path = artifact_dir / "error_calibrator.json"
        if json_path.exists():
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            return cls(model=ConstantErrorModel(probability=float(payload["constant_probability"])))
        return cls(model=joblib.load(artifact_dir / "error_calibrator.joblib"))

    def predict_error_probability(self, confidence: np.ndarray) -> np.ndarray:
        features = _feature_transform(np.asarray(confidence, dtype=float))
        return self.model.predict_proba(features)[:, 1]


@dataclass
class ConstantErrorModel:
    probability: float

    def predict_proba(self, features: np.ndarray) -> np.ndarray:
        features = np.asarray(features)
        rows = int(features.shape[0])
        prob = float(np.clip(self.probability, 0.0, 1.0))
        return np.column_stack([np.full(rows, 1.0 - prob), np.full(rows, prob)])



def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(getattr(args, "verbose", False))
    load_module_env(MODULE_ROOT)

    if args.command == "fit":
        artifact_dir = Path(args.artifact_dir)
        predictions_csv = args.predictions_csv or artifact_dir / "predictions.csv"
        predictions = load_predictions(predictions_csv)
        calibrator, metrics = fit_calibrator(predictions, split=args.split)
        if isinstance(calibrator, ConstantErrorModel):
            save_json({"constant_probability": calibrator.probability}, artifact_dir / "error_calibrator.json")
            if (artifact_dir / "error_calibrator.joblib").exists():
                (artifact_dir / "error_calibrator.joblib").unlink()
            saved_path = artifact_dir / "error_calibrator.json"
        else:
            joblib.dump(calibrator, artifact_dir / "error_calibrator.joblib")
            if (artifact_dir / "error_calibrator.json").exists():
                (artifact_dir / "error_calibrator.json").unlink()
            saved_path = artifact_dir / "error_calibrator.joblib"
        save_json(
            {
                **metrics,
                "created_at": now_utc_iso(),
                "predictions_csv": str(Path(predictions_csv).resolve()),
            },
            artifact_dir / "calibration_metrics.json",
        )
        LOGGER.info("Saved calibrator to %s", saved_path)
        LOGGER.info("Calibration metrics: %s", metrics)


if __name__ == "__main__":
    main()
