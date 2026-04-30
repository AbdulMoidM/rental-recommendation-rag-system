import pandas as pd
from sklearn.ensemble import IsolationForest


def _make_column_names_unique(columns):
    counts = {}
    unique_columns = []

    for col in columns:
        count = counts.get(col, 0)
        if count == 0:
            unique_columns.append(col)
        else:
            unique_columns.append(f"{col}__{count}")
        counts[col] = count + 1

    return unique_columns


def _normalize_object_value(value):
    if isinstance(value, (dict, list, tuple, set)):
        return str(value)
    if pd.isna(value):
        return "missing"
    return str(value)


def _prepare_features(df):
    feature_df = df.copy()
    feature_df.columns = _make_column_names_unique(feature_df.columns)

    for col in feature_df.columns:
        series = feature_df[col]

        if pd.api.types.is_datetime64_any_dtype(series):
            feature_df[col] = series.astype("int64").where(series.notna(), 0)
        elif pd.api.types.is_bool_dtype(series):
            feature_df[col] = series.fillna(False).astype(int)
        elif pd.api.types.is_numeric_dtype(series):
            feature_df[col] = series.replace([float("inf"), float("-inf")], 0).fillna(0)
        else:
            feature_df[col] = series.map(_normalize_object_value)

    feature_df = pd.get_dummies(feature_df, dummy_na=True)
    feature_df = feature_df.replace([float("inf"), float("-inf")], 0).fillna(0)

    return feature_df


def detect_anomalies(df, contamination=0.05, random_state=42):
    """
    Detect anomalous rows across all columns using Isolation Forest.
    Returns (clean_df, anomalies_df).
    """
    if df.empty:
        return df.copy(), df.copy()

    features = _prepare_features(df)

    if len(features) < 2:
        clean_df = df.copy()
        anomalies_df = df.iloc[0:0].copy()
        return clean_df, anomalies_df

    model = IsolationForest(
        contamination=contamination,
        random_state=random_state,
    )

    predictions = model.fit_predict(features)
    scores = model.decision_function(features)

    result = df.copy()
    result["anomaly_score"] = scores
    result["is_anomaly"] = predictions == -1

    anomalies_df = result[result["is_anomaly"]].copy()
    clean_df = result[~result["is_anomaly"]].copy()

    return clean_df, anomalies_df
