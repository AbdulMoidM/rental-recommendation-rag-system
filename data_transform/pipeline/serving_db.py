import json
import sqlite3
from pathlib import Path

import pandas as pd


def _normalize_sql_value(value):
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, ensure_ascii=True, sort_keys=True)
    return value


def build_curated_unified_rental(final_unified: pd.DataFrame) -> pd.DataFrame:
    if final_unified.empty:
        return final_unified.copy()

    if "exclude_from_unified_rental" not in final_unified.columns:
        return final_unified.copy()

    curated = final_unified[~final_unified["exclude_from_unified_rental"].fillna(False)].copy()
    return curated.reset_index(drop=True)


def export_listing_db(unified_rental_df: pd.DataFrame, db_path: Path):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    export_df = unified_rental_df.copy()
    for column in export_df.columns:
        export_df[column] = export_df[column].map(_normalize_sql_value)

    with sqlite3.connect(db_path) as connection:
        export_df.to_sql("listings", connection, index=False, if_exists="replace")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_listings_lineage_id ON listings(lineage_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_listings_source_uid ON listings(source_uid)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_listings_url ON listings(url)")
        connection.commit()

    return db_path
