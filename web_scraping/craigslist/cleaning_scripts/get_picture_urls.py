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
from urllib.parse import urljoin
from craigslist_helpers import extract_pictures, is_page_throttled, is_page_removed, extract_posting_info
      
BASE = "https://vancouver.craigslist.org"
DETAILED_CSV_PATH = "../data/detailed_craigslist_rentals.csv"
URL_IMAGE_CSV_PATH = "../data/picture_url_craigslist_rentals.csv"

PREVIOUSLY_REQUESTED = "../data/scraped_url.csv"
TO_BE_REQUESTED = "../data/seen_urls.txt"
   
def main(max_requests=30, retries=3, wait_time=15):
    
    column_data = set()
    seen_urls = pd.Series([], dtype=str)
    try:
        saved_csv = pd.read_csv(DETAILED_CSV_PATH, on_bad_lines="skip", index_col=None)
        saved_csv["url"] = saved_csv["url"].str.strip()
        saved_csv["url"] = saved_csv["url"].str.rstrip("/")
        seen_urls = saved_csv["url"].copy()
        print("Data found in 'detailed_craigslist_rentals.csv' !")
    except Exception as e:
        print("No previous data found in 'detailed_craigslist_rentals.csv', continuing...")
        pass
    
    try:
        img_csv = pd.read_csv(URL_IMAGE_CSV_PATH, index_col=None)
        img_csv["url"] = img_csv["url"].str.strip()
        img_csv["url"] = img_csv["url"].str.rstrip("/")
        column_data = set(img_csv["url"])
        print("Data found in 'picture_url_craigslist_rentals.csv'!")
    except Exception as e:
        print("No previous data found in 'picture_url_craigslist_rentals.csv', continuing...")
        pass    
    
    print("saved_csv unique urls :", saved_csv["url"].nunique())   
    print("img_csv unique urls :", img_csv["url"].nunique())
    saved_csv = saved_csv[~saved_csv["url"].isin(column_data)]    
    filtered_urls = saved_csv["url"].unique()
    print("Number of URLs in column_data:", len(column_data))
    print(f"Number of new URLs to process: {len(filtered_urls)}")
    
    cols = ["url", "pictures", "post_id", "posted", "updated"]
    throttle_counter = 0
    scrape = []
    scraped_urls = set()
    
    for url in filtered_urls:
        throttle_counter += 1
        if throttle_counter > max_requests:
            break
           
        # system messages
        sys.stdout.write(f"\rProcessed {throttle_counter} URLs...")
        wait_time = random.uniform(1, 3)
        sys.stdout.write(f"Waiting {wait_time:.2f} seconds...")
        sys.stdout.flush()
        
        time.sleep(wait_time)
        
        # try to scrape
        try:
            response = requests.get(url)
            soup = BeautifulSoup(response.text, 'html.parser')
            
            sys.stdout.write(f"Status: {response.status_code:.2f} ")
            
            if is_page_throttled(soup):
                sys.exit("Request has been throttled {url}. Please try again later.") 

            if is_page_removed(soup) or response.status_code == 404 or response.status_code == 410:
                scrape.append([url, "page_removed","", "", ""])
                sys.stdout.write(": Page removed!           ")
                sys.stdout.flush()
                continue
            if response.status_code != 200:
                scrape.append([url, f"Status: {response.status_code}","", "", ""])
                sys.stdout.write(": Skipping           ")
                sys.stdout.flush()
                continue 
                
        except requests.exceptions.RequestException as e:
            continue
        
        sys.stdout.write(" Request Successful!")
        sys.stdout.flush()

        # get pictures url
        pictures = extract_pictures(soup) 
        
        # posting info 
        info = extract_posting_info(soup)
        post_id = info["post_id"]
        posted = info["posted"]
        updated = info["updated"]
        
        # add the scraped data to the list
        scrape.append([url, pictures, post_id, posted, updated])

    # if file exists, append to .csv
    print(f"\nTotal URLs scraped: {len(scraped_urls)}")
    print(f"Total valid rows: {len(scrape)}")
    for attempt in range(retries):
        try:
            data = pd.DataFrame(scrape, columns=cols)
            if os.path.exists(URL_IMAGE_CSV_PATH):
                data.to_csv(URL_IMAGE_CSV_PATH, mode='a', header=False, index=False)
                print(f"{len(data)} lines added to " + URL_IMAGE_CSV_PATH)
                return 
            else:
                data.to_csv(URL_IMAGE_CSV_PATH, mode='w', header=True, index=False)
                print("File " + URL_IMAGE_CSV_PATH + f" created with {len(data)} lines.")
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


