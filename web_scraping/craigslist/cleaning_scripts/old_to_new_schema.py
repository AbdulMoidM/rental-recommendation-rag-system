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
URL_IMAGE_CSV_PATH = "../data/picture_url_craigslist_rentals.csv"
CSV_PATH = "../data/detailed_craigslist_rentals.csv"
SAVE_PATH = "../data/detailed_craigslist_rentals_old.csv"

PREVIOUSLY_REQUESTED = "../data/scraped_url.csv"
TO_BE_REQUESTED = "../data/seen_urls.txt"
   
def main(max_requests=30, retries=3, wait_time=15):
    column_data = set()
    seen_urls = pd.Series([], dtype=str)
    try:
        old_csv = pd.read_csv(CSV_PATH, on_bad_lines="skip")
        print("Data found in " + CSV_PATH)
    except Exception as e:
        print("No previous data found , continuing...")
        pass
    
    try:
        img_csv = pd.read_csv(URL_IMAGE_CSV_PATH)
        print("Data found in " + URL_IMAGE_CSV_PATH)
    except Exception as e:
        print("No previous data found in 'picture_url_craigslist_rentals.csv', continuing...")
        pass    
        
   
    old_csv.columns = old_csv.columns.str.strip()
    img_csv.columns = img_csv.columns.str.strip()
    # post_id,posted,updated,price,rent_period,title,description,attribute,region,region_code,GPS_coordinate,url,pictures
    cols_new = ["post_id", "posted", "updated", "price", "rent_period", "title", "description", "attribute", "region", "region_code", "GPS_coordinate", "url", "pictures"]
    print("unique urls", old_csv["url"].nunique())
    print("unique urls (img)", img_csv["url"].nunique())

    old_csv = old_csv.merge(img_csv, on="url", how="left")
    final_df = old_csv[cols_new]
    
    print("final df: ", len(final_df))
    
    try:
        saved_csv = pd.read_csv(SAVE_PATH)
        print("Data found in " + SAVE_PATH)
        new_rows = final_df[~final_df["url"].isin(saved_csv["url"])]
    except Exception as e:
        print("No previous data found in " + SAVE_PATH)
        new_rows = final_df
        pass 
        
    print("final unique urls", new_rows["url"].nunique())

    # if file exists, append to .csv
    print(f"Total valid rows: {len(new_rows)}")
    for attempt in range(retries):
        try:
            data = new_rows
            if os.path.exists(SAVE_PATH):
                data.to_csv(SAVE_PATH, mode='a', header=False, index=False)
                print(f"{len(data)} lines added to " + SAVE_PATH)
                return 
            else:
                data.to_csv(SAVE_PATH, mode='w', header=True, index=False)
                print("File " + SAVE_PATH + f" created with {len(data)} lines.")
                return
        except PermissionError as e:
            print(f"Permission error on attempt {attempt + 1} of {retries}: {e}")
            if attempt < retries - 1:
                print(f"Retrying in {wait_time} seconds...")
                time.sleep(wait_time)  # Wait before retrying
            else:
                print("Maximum retry attempts reached. Could not save the file.")
                raise 

        except Exception as e:
            print(f"Error saving data to CSV: {e}")
            raise

if __name__ == "__main__":
    main(max_requests=100)


