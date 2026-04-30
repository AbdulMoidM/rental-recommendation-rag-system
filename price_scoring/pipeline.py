"""Training and scoring pipeline for the price-based scam detector.

Used by:
    python -m price_scoring.cli
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupShuffleSplit, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder


DEFAULT_INPUT_URI = "gs://big-data-lab-2-project-data-store/etl/published/unified.csv"
DEFAULT_BUCKET_PREFIX = "gs://big-data-lab-2-project-data-store/fraud/price_model"
RANDOM_STATE = 42

NUMERIC_FEATURES = [
    "beds",
    "bathrooms",
    "sqft",
    "days_on_market",
    "distance_to_sfu_km",
    "distance_to_ubc_km",
    "distance_to_nearest_skytrain_km",
    "latitude",
    "longitude",
]
CATEGORICAL_FEATURES = [
    "property_type",
    "source",
    "platform",
    "city",
    "has_laundry",
    "pets_policy",
    "postal_prefix",
    "geo_cell",
]
BOOLEAN_FEATURES = [
    "is_furnished",
    "has_parking",
    "utilities_inc",
    "female_only",
    "senior_only",
    "income_restricted",
    "is_verified",
    "host_is_superhost",
]
MODEL_FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES + BOOLEAN_FEATURES
LOW_SIGMA_GRID = [1.75, 2.0, 2.25, 2.5, 2.75, 3.0, 3.25]


@dataclass
class RunConfig:
    input_uri: str = DEFAULT_INPUT_URI
    bucket_prefix: str = DEFAULT_BUCKET_PREFIX
    artifact_dir: str = "artifacts/price_model/latest"
    # Keep price-model bounds aligned with ETL hard filters so the
    # training subset does not silently contradict published inventory rules.
    min_monthly_price: float = 0.0
    max_monthly_price: float = 20000.0
    min_sqft: float = 80.0
    max_sqft: float = 5000.0
    max_beds: float = 8.0
    max_bathrooms: float = 6.0
    target_flag_rate: float = 0.01
    max_flag_rate: float = 0.03
    upload: bool = True


def _run_cmd(args: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True)
    return proc.stdout


def _coerce_bool(series: pd.Series) -> pd.Series:
    truthy = {"true", "1", "yes", "y", "t"}
    falsy = {"false", "0", "no", "n", "f"}

    def convert(value: Any) -> int:
        if pd.isna(value):
            return 0
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, np.integer)):
            return int(value != 0)
        if isinstance(value, float):
            return int(not math.isnan(value) and value != 0.0)
        text = str(value).strip().lower()
        if text in truthy:
            return 1
        if text in falsy or text == "":
            return 0
        return 0

    return series.map(convert).astype(int)


def _download_input(input_uri: str, input_dir: Path) -> Path:
    input_dir.mkdir(parents=True, exist_ok=True)
    local_path = input_dir / "unified.csv"
    _run_cmd(["gcloud", "storage", "cp", input_uri, str(local_path)])
    return local_path


def _derive_postal_prefix(series: pd.Series) -> pd.Series:
    text = series.fillna("").astype(str).str.upper().str.replace(" ", "", regex=False)
    prefix = text.str.extract(r"^([A-Z]\d[A-Z])", expand=False).fillna("unknown")
    prefix = prefix.where(prefix != "", "unknown")
    return prefix


def _derive_geo_cell(latitudes: pd.Series, longitudes: pd.Series) -> pd.Series:
    lat = pd.to_numeric(latitudes, errors="coerce").round(2)
    lon = pd.to_numeric(longitudes, errors="coerce").round(2)
    cell = lat.astype("string") + "," + lon.astype("string")
    return cell.fillna("unknown").replace("<NA>,<NA>", "unknown")


def augment_features(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()
    if "platform" not in result.columns:
        result["platform"] = result.get("source", "unknown")
    if "postal_prefix" not in result.columns:
        result["postal_prefix"] = _derive_postal_prefix(result.get("postal_code", pd.Series(index=result.index, dtype="object")))
    if "geo_cell" not in result.columns:
        result["geo_cell"] = _derive_geo_cell(result.get("latitude", pd.Series(index=result.index)), result.get("longitude", pd.Series(index=result.index)))
    return result


def load_unified(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    df = augment_features(df)
    for col in NUMERIC_FEATURES + ["price_monthly"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in CATEGORICAL_FEATURES:
        if col not in df.columns:
            df[col] = pd.NA
        df[col] = df[col].fillna("unknown").astype(str).str.strip().str.lower()
        df.loc[df[col] == "", col] = "unknown"
    for col in BOOLEAN_FEATURES:
        if col not in df.columns:
            df[col] = 0
        df[col] = _coerce_bool(df[col])
    return df


def prepare_frames(df: pd.DataFrame, config: RunConfig) -> tuple[pd.DataFrame, dict[str, int]]:
    reasons: dict[str, pd.Series] = {}
    reasons["short_term_source"] = df["source"].str.contains("airbnb", na=False)
    reasons["short_term_property_type"] = df["property_type"].eq("short term rental")
    reasons["price_out_of_bounds"] = df["price_monthly"].lt(config.min_monthly_price) | df["price_monthly"].gt(config.max_monthly_price)
    reasons["sqft_out_of_bounds"] = df["sqft"].notna() & (df["sqft"].lt(config.min_sqft) | df["sqft"].gt(config.max_sqft))
    reasons["beds_out_of_bounds"] = df["beds"].notna() & ((df["beds"] < 0) | (df["beds"] > config.max_beds))
    reasons["bathrooms_out_of_bounds"] = df["bathrooms"].notna() & ((df["bathrooms"] < 0) | (df["bathrooms"] > config.max_bathrooms))
    reasons["manual_review"] = _coerce_bool(df.get("manual_review", pd.Series([0] * len(df), index=df.index))).eq(1)
    reasons["missing_target"] = df["price_monthly"].isna()

    exclusion_mask = pd.Series(False, index=df.index)
    for mask in reasons.values():
        exclusion_mask |= mask.fillna(False)

    eligible = df.loc[~exclusion_mask].copy()
    exclusion_summary = {name: int(mask.fillna(False).sum()) for name, mask in reasons.items()}
    exclusion_summary["eligible_rows"] = int(len(eligible))
    exclusion_summary["excluded_rows"] = int(exclusion_mask.sum())
    return eligible, exclusion_summary


def _build_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        transformers=[
            ("numeric", Pipeline([("impute", SimpleImputer(strategy="median"))]), NUMERIC_FEATURES),
            (
                "categorical",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="most_frequent")),
                        ("encode", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                CATEGORICAL_FEATURES,
            ),
            ("boolean", Pipeline([("impute", SimpleImputer(strategy="most_frequent"))]), BOOLEAN_FEATURES),
        ],
        sparse_threshold=0.0,
    )


def _candidate_models() -> dict[str, Any]:
    return {
        "elasticnet": ElasticNet(alpha=0.0008, l1_ratio=0.15, max_iter=10000, random_state=RANDOM_STATE),
        "gradient_boosting": GradientBoostingRegressor(
            random_state=RANDOM_STATE,
            learning_rate=0.05,
            n_estimators=350,
            max_depth=3,
            subsample=0.8,
        ),
        "random_forest": RandomForestRegressor(
            n_estimators=400,
            min_samples_leaf=4,
            max_depth=18,
            random_state=RANDOM_STATE,
            n_jobs=-1,
        ),
    }


def _metrics_frame(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    mse = float(mean_squared_error(actual, predicted))
    return {
        "mae": float(mean_absolute_error(actual, predicted)),
        "rmse": float(math.sqrt(mse)),
        "r2": float(r2_score(actual, predicted)),
        "mape": float(np.mean(np.abs((actual - predicted) / np.maximum(actual, 1.0)))),
    }


def train_price_model(training_df: pd.DataFrame) -> tuple[Pipeline, dict[str, Any]]:
    X = training_df[MODEL_FEATURES].copy()
    y = training_df["price_monthly"].astype(float).to_numpy()
    fallback_groups = pd.Series(training_df.index.astype(str), index=training_df.index)
    groups = training_df.get("lineage_id", training_df.get("source_uid"))
    if groups is None:
        groups = fallback_groups
    else:
        groups = groups.fillna(fallback_groups)
    groups = groups.astype(str)
    if groups.nunique() >= 2:
        splitter = GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=RANDOM_STATE)
        train_idx, valid_idx = next(splitter.split(X, y, groups=groups))
        X_train, X_valid = X.iloc[train_idx], X.iloc[valid_idx]
        y_train, y_valid = y[train_idx], y[valid_idx]
        split_strategy = "group_shuffle_split_lineage"
    else:
        X_train, X_valid, y_train, y_valid = train_test_split(X, y, test_size=0.2, random_state=RANDOM_STATE)
        split_strategy = "random_split_fallback"

    results: list[dict[str, Any]] = []
    best: tuple[float, str, np.ndarray, np.ndarray] | None = None

    for model_name, model in _candidate_models().items():
        pipeline = Pipeline([("preprocess", _build_preprocessor()), ("model", model)])
        pipeline.fit(X_train, np.log1p(y_train))
        valid_pred = np.expm1(pipeline.predict(X_valid))
        train_pred = np.expm1(pipeline.predict(X_train))
        valid_metrics = _metrics_frame(y_valid, valid_pred)
        train_metrics = _metrics_frame(y_train, train_pred)
        results.append({"model_name": model_name, "train": train_metrics, "validation": valid_metrics})
        if best is None or valid_metrics["mae"] < best[0]:
            best = (valid_metrics["mae"], model_name, y_valid, valid_pred)

    assert best is not None
    best_name = best[1]
    final_pipeline = Pipeline([("preprocess", _build_preprocessor()), ("model", _candidate_models()[best_name])])
    final_pipeline.fit(X, np.log1p(y))
    valid_residuals = np.log1p(best[2]) - np.log1p(np.maximum(best[3], 1.0))
    residual_std = float(np.std(valid_residuals, ddof=1)) if len(valid_residuals) > 1 else 0.25
    residual_std = max(residual_std, 0.15)
    summary = {
        "selected_model": best_name,
        "split_strategy": split_strategy,
        "train_rows": int(len(X_train)),
        "validation_rows": int(len(X_valid)),
        "train_groups": int(groups.iloc[train_idx].nunique()) if groups.nunique() >= 2 else None,
        "validation_groups": int(groups.iloc[valid_idx].nunique()) if groups.nunique() >= 2 else None,
        "model_results": results,
        "validation_residual_std_log_space": residual_std,
        "training_rows": int(len(training_df)),
    }
    return final_pipeline, summary


def score_listings(df: pd.DataFrame, pipeline: Pipeline, residual_std: float) -> pd.DataFrame:
    scored = df.copy()
    preds = np.expm1(pipeline.predict(scored[MODEL_FEATURES]))
    preds = np.maximum(preds, 1.0)
    scored["expected_price_monthly"] = preds
    scored["residual_dollars"] = scored["price_monthly"] - scored["expected_price_monthly"]
    scored["actual_to_expected_ratio"] = scored["price_monthly"] / scored["expected_price_monthly"]
    scored["log_residual"] = np.log1p(scored["price_monthly"]) - np.log1p(scored["expected_price_monthly"])
    scored["residual_sigma"] = scored["log_residual"] / residual_std
    scored["underpricing_pct"] = 1.0 - scored["actual_to_expected_ratio"]
    return scored


def choose_threshold(scored: pd.DataFrame, config: RunConfig) -> tuple[float, pd.DataFrame]:
    experiments: list[dict[str, Any]] = []
    best_threshold = LOW_SIGMA_GRID[0]
    best_distance = float("inf")
    for threshold in LOW_SIGMA_GRID:
        flagged = scored["residual_sigma"] <= -threshold
        flag_rate = float(flagged.mean()) if len(scored) else 0.0
        avg_underpricing = float(scored.loc[flagged, "underpricing_pct"].mean()) if flagged.any() else 0.0
        experiments.append(
            {
                "sigma_threshold": threshold,
                "flagged_rows": int(flagged.sum()),
                "flag_rate": flag_rate,
                "avg_underpricing_pct": avg_underpricing,
            }
        )
        if flag_rate <= config.max_flag_rate:
            distance = abs(flag_rate - config.target_flag_rate)
            if distance < best_distance:
                best_distance = distance
                best_threshold = threshold
    return best_threshold, pd.DataFrame(experiments)


def _source_breakdown(frame: pd.DataFrame) -> dict[str, int]:
    counts = frame["source"].value_counts().to_dict() if not frame.empty else {}
    return {str(key): int(value) for key, value in counts.items()}


def write_outputs(
    artifact_dir: Path,
    config: RunConfig,
    input_uri: str,
    model_pipeline: Pipeline,
    model_summary: dict[str, Any],
    exclusion_summary: dict[str, int],
    scored: pd.DataFrame,
    threshold: float,
    threshold_experiments: pd.DataFrame,
) -> dict[str, Path]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    model_dir = artifact_dir / "model"
    reports_dir = artifact_dir / "reports"
    outputs_dir = artifact_dir / "outputs"
    for directory in (model_dir, reports_dir, outputs_dir):
        directory.mkdir(parents=True, exist_ok=True)

    model_path = model_dir / "price_model.joblib"
    bundle = {
        "pipeline": model_pipeline,
        "model_features": MODEL_FEATURES,
        "threshold_sigma": threshold,
        "residual_std_log_space": model_summary["validation_residual_std_log_space"],
        "selected_model": model_summary["selected_model"],
    }
    joblib.dump(bundle, model_path)

    flagged = scored.loc[scored["residual_sigma"] <= -threshold].copy()
    flagged = flagged.sort_values(["residual_sigma", "actual_to_expected_ratio", "price_monthly"])
    flagged["scam_method"] = "price_model"
    flagged["scam_reason"] = flagged.apply(
        lambda row: f"Actual price is {row['underpricing_pct']:.1%} below model expectation at {abs(row['residual_sigma']):.2f} sigma.",
        axis=1,
    )

    exclusions = flagged[
        [
            "source_uid",
            "lineage_id",
            "source",
            "url",
            "price_monthly",
            "expected_price_monthly",
            "residual_dollars",
            "residual_sigma",
            "actual_to_expected_ratio",
            "underpricing_pct",
            "scam_method",
            "scam_reason",
        ]
    ].copy()
    exclusions["scam_signal"] = "underpriced_vs_model"

    scored_path = outputs_dir / "scored_listings.csv"
    candidates_path = outputs_dir / "price_scam_candidates.csv"
    review_queue_path = outputs_dir / "scam_review_queue.csv"
    exclusions_path = outputs_dir / "price_scam_exclusions.csv"
    filter_list_path = outputs_dir / "scam_filter_list.csv"
    experiments_path = reports_dir / "threshold_experiments.csv"
    summary_path = reports_dir / "run_summary.json"

    scored.to_csv(scored_path, index=False)
    flagged.to_csv(candidates_path, index=False)
    flagged.to_csv(review_queue_path, index=False)
    exclusions.to_csv(exclusions_path, index=False)
    exclusions.to_csv(filter_list_path, index=False)
    threshold_experiments.to_csv(experiments_path, index=False)

    summary = {
        "run_timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_uri": input_uri,
        "artifact_dir": str(artifact_dir),
        "selected_model": model_summary["selected_model"],
        "split_strategy": model_summary.get("split_strategy"),
        "train_rows": model_summary.get("train_rows"),
        "validation_rows": model_summary.get("validation_rows"),
        "train_groups": model_summary.get("train_groups"),
        "validation_groups": model_summary.get("validation_groups"),
        "residual_std_log_space": model_summary["validation_residual_std_log_space"],
        "selected_sigma_threshold": threshold,
        "input_rows": int(scored.shape[0] + exclusion_summary["excluded_rows"]),
        "scored_rows": int(scored.shape[0]),
        "flagged_rows": int(flagged.shape[0]),
        "flagged_rate": float(flagged.shape[0] / scored.shape[0]) if len(scored) else 0.0,
        "flagged_sources": _source_breakdown(flagged),
        "exclusion_summary": exclusion_summary,
        "model_results": model_summary["model_results"],
        "paths": {
            "model": str(model_path),
            "scored_listings": str(scored_path),
            "price_scam_candidates": str(candidates_path),
            "scam_review_queue": str(review_queue_path),
            "price_scam_exclusions": str(exclusions_path),
            "scam_filter_list": str(filter_list_path),
            "threshold_experiments": str(experiments_path),
        },
        "config": asdict(config),
    }
    summary_path.write_text(json.dumps(summary, indent=2))

    return {
        "model_path": model_path,
        "scored_path": scored_path,
        "candidates_path": candidates_path,
        "review_queue_path": review_queue_path,
        "exclusions_path": exclusions_path,
        "filter_list_path": filter_list_path,
        "experiments_path": experiments_path,
        "summary_path": summary_path,
    }


def upload_outputs(artifact_dir: Path, bucket_prefix: str) -> dict[str, str]:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    latest_prefix = bucket_prefix.rstrip("/") + "/latest"
    historical_prefix = bucket_prefix.rstrip("/") + f"/historical/{timestamp}"
    _run_cmd(["gcloud", "storage", "rsync", "-r", str(artifact_dir), latest_prefix])
    _run_cmd(["gcloud", "storage", "rsync", "-r", str(artifact_dir), historical_prefix])
    return {"latest_prefix": latest_prefix, "historical_prefix": historical_prefix}


def run_price_scam_pipeline(config: RunConfig) -> dict[str, Any]:
    artifact_dir = Path(config.artifact_dir).resolve()
    if artifact_dir.exists():
        shutil.rmtree(artifact_dir)
    local_input = _download_input(config.input_uri, artifact_dir / "input")
    df = load_unified(local_input)
    eligible_df, exclusion_summary = prepare_frames(df, config)
    model_pipeline, model_summary = train_price_model(eligible_df)
    scored = score_listings(eligible_df, model_pipeline, model_summary["validation_residual_std_log_space"])
    threshold, threshold_experiments = choose_threshold(scored, config)
    paths = write_outputs(
        artifact_dir=artifact_dir,
        config=config,
        input_uri=config.input_uri,
        model_pipeline=model_pipeline,
        model_summary=model_summary,
        exclusion_summary=exclusion_summary,
        scored=scored,
        threshold=threshold,
        threshold_experiments=threshold_experiments,
    )
    bucket_paths = upload_outputs(artifact_dir, config.bucket_prefix) if config.upload else {}
    return {
        "artifact_dir": str(artifact_dir),
        "selected_model": model_summary["selected_model"],
        "selected_sigma_threshold": threshold,
        "flagged_rows": int(pd.read_csv(paths["candidates_path"]).shape[0]),
        "bucket_paths": bucket_paths,
        "paths": {key: str(value) for key, value in paths.items()},
    }


def predict_single_listing(model_path: str | Path, features: dict[str, Any]) -> dict[str, float]:
    bundle = joblib.load(model_path)
    frame = pd.DataFrame([features])
    for col in CATEGORICAL_FEATURES:
        if col not in frame.columns:
            frame[col] = "unknown"
        frame[col] = frame[col].fillna("unknown").astype(str).str.lower()
    for col in BOOLEAN_FEATURES:
        if col not in frame.columns:
            frame[col] = 0
        frame[col] = _coerce_bool(frame[col])
    for col in NUMERIC_FEATURES:
        if col not in frame.columns:
            frame[col] = np.nan
        frame[col] = pd.to_numeric(frame[col], errors="coerce")

    expected_price = float(np.expm1(bundle["pipeline"].predict(frame[MODEL_FEATURES])[0]))
    result = {"expected_price_monthly": round(expected_price, 2)}
    if features.get("price_monthly") is not None:
        actual_price = float(features["price_monthly"])
        residual_sigma = (
            math.log1p(max(actual_price, 0.0)) - math.log1p(max(expected_price, 1.0))
        ) / bundle["residual_std_log_space"]
        result.update(
            {
                "price_monthly": round(actual_price, 2),
                "residual_sigma": round(float(residual_sigma), 3),
                "actual_to_expected_ratio": round(float(actual_price / max(expected_price, 1.0)), 4),
                "flagged_as_price_scam": bool(residual_sigma <= -bundle["threshold_sigma"]),
            }
        )
    return result
