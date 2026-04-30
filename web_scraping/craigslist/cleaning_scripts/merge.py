#!/usr/bin/env python3
import re
import os
import sys
import json
import time
import random
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import pandas as pd

BASE = "https://vancouver.craigslist.org"
CSV_PATH_OLD = "../data/detailed_craigslist_rentals_old.csv"
CSV_PATH_NEW = "../data/detailed_craigslist_rentals_updated.csv"
SAVE_PATH = "../data/detailed_craigslist_rentals_merged.csv"
cutoff = "2026-02-01"
cols = ["post_id", "posted", "updated", "price", "rent_period", "title", "description", "attribute", "region", "region_code", "GPS_coordinate", "url", "pictures"]
    


def post_id_from_url(url):
    parts = url.rstrip("/").split("/")
    last_part = parts[-1]
    post_id = last_part.split(".")[0]
    return post_id


def clean_dataframe(df):
    if df.empty:
        return df

    # fix post_id if null
    if "post_id" in df.columns:
        mask = df["post_id"].isna()
        df.loc[mask, "post_id"] = df.loc[mask, "url"].apply(post_id_from_url)

    # drop null ids
    df = df[df["post_id"].notna()]

    # convert to int safely
    df["post_id"] = pd.to_numeric(df["post_id"], errors="coerce").astype("Int64")

    # remove duplicates
    df = df.sort_values("updated", ascending=False)
    df = df.drop_duplicates(subset="post_id")
    
    # filter date
    df["updated"] = pd.to_datetime(df["updated"], errors="coerce")
    df["posted"] = pd.to_datetime(df["posted"], errors="coerce")
    df["effective_date"] = df["updated"].fillna(df["posted"])

    # Filter by cutoff
    cutoff_ts = pd.Timestamp(cutoff)
    df = df[df["effective_date"] >= cutoff_ts]

    return df
    
def main(max_requests=30, retries=3, wait_time=15):
    try:
        old_csv = pd.read_csv(CSV_PATH_OLD, on_bad_lines="skip")
        new_csv = pd.read_csv(CSV_PATH_NEW, on_bad_lines="skip")
        print("Data found in " + CSV_PATH_OLD + " " + CSV_PATH_NEW)
    except Exception as e:
        print("No previous data found , continuing...")
        pass  
    # post_id,posted,updated,price,rent_period,title,description,attribute,region,region_code,GPS_coordinate,url,pictures
   
    # clean
    old_csv = clean_dataframe(old_csv)
    new_csv = clean_dataframe(new_csv)
    
    # keep newest per post_id
    merged = pd.concat([old_csv, new_csv], ignore_index=True)
    merged = (
        merged.sort_values("updated", ascending=True)
              .drop_duplicates(subset="post_id")
              .reset_index(drop=True)
    )
    merged_to_save = merged[cols]
    
    # save
    for attempt in range(retries):
        try:
            merged.to_csv(SAVE_PATH, index=False)
            print(f"Saved {len(merged)} rows to {SAVE_PATH}")
            return
        except PermissionError as e:
            print(f"Permission error (attempt {attempt+1}/{retries})")
            time.sleep(wait_time)
        except Exception as e:
            print(f"Error saving file: {e}")
            raise

if __name__ == "__main__":
    main(max_requests=100)


