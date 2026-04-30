import argparse
import os
import random
import re
import time
from datetime import datetime
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

from helpers.common_utils import clean_text, parse_relative_date
from helpers.gcp_utils import GCSHelper

GCS_BUCKET_NAME = "big-data-lab-2-project-data-store"
DESTINATION_BLOB_NAME = "raw/trovit/all_rentals.csv"
OUTPUT_DIR = "Trovit"
OUTPUT_FILENAME = "all_rentals.csv"

def extract_real_url(card, base_domain):
    href = card.get("href")
    if not href: return "N/A"
    return href if href.startswith("http") else urljoin(base_domain, href)

def scrape_trovit_vancouver(start_date_str, end_date_str):
    base_url = "https://property.trovit.ca/search"
    base_domain = "https://property.trovit.ca"
    start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()

    headers = {
        "User-Agent": random.choice([
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        ]),
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.google.com/"
    }

    all_listings = []
    page = 1

    while True:
        print(f"\nScraping Trovit page {page}...")
        params = {"type": "2", "text": "greater vancouver", "order_by": "date", "page": page}

        try:
            response = requests.get(base_url, headers=headers, params=params, timeout=20)
            if response.status_code != 200: break

            soup = BeautifulSoup(response.text, "html.parser")
            cards = soup.select("a.js-listing")
            if not cards: break

            for card in cards:
                date_elem = card.select_one("span.updated-date")
                relative_text = clean_text(date_elem.get_text()) if date_elem else None

                formatted_date = parse_relative_date(relative_text)
                posting_date = datetime.strptime(formatted_date, "%Y-%m-%d").date()

                if posting_date < start_date: return pd.DataFrame(all_listings).drop_duplicates(subset=["Listing URL"])
                if posting_date > end_date: continue

                price_elem = card.select_one(".price")
                desc_elem = card.select_one(".snippet-listing-content-header-description")
                loc_elem = card.select_one(".address_property-type")

                image_url = "No Image"
                img_div = card.select_one("div.snippet-listing-image")
                if img_div:
                    if "style" in img_div.attrs:
                        img_match = re.search(r'url\(["\']?(.*?)["\']?\)', img_div["style"])
                        if img_match: image_url = img_match.group(1)
                    img_tag = img_div.select_one("img")
                    if img_tag: image_url = img_tag.get("data-src") or img_tag.get("src") or image_url

                all_listings.append({
                    "Date Posted": formatted_date,
                    "Relative Label": relative_text,
                    "Price": clean_text(price_elem.get_text()) if price_elem else "N/A",
                    "Location": clean_text(loc_elem.get_text()) if loc_elem else "Vancouver",
                    "Description": clean_text(desc_elem.get_text()) if desc_elem else "N/A",
                    "Image URL": image_url,
                    "Listing URL": extract_real_url(card, base_domain)
                })

            page += 1
            time.sleep(random.uniform(3, 6))
        except Exception as e:
            print("Error:", e)
            break

    return pd.DataFrame(all_listings).drop_duplicates(subset=["Listing URL"])


def upload_output(local_file):
    GCSHelper().upload_local_file(GCS_BUCKET_NAME, local_file, DESTINATION_BLOB_NAME)


if __name__ == "__main__":
    current_year = datetime.now().year
    default_start = f"{current_year}-02-01"
    default_end = datetime.now().strftime("%Y-%m-%d")

    parser = argparse.ArgumentParser(description="Fresh Trovit scrape for Greater Vancouver.")
    parser.add_argument("--start-date", type=str, default=default_start)
    parser.add_argument("--end-date", type=str, default=default_end)
    parser.add_argument("--upload", action="store_true", help="Upload the finished CSV to GCS.")
    args = parser.parse_args()

    df = scrape_trovit_vancouver(args.start_date, args.end_date)
    print("\nTotal listings collected:", len(df))

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    local_file = os.path.join(OUTPUT_DIR, OUTPUT_FILENAME)
    df.to_csv(local_file, index=False)

    if args.upload:
        try:
            upload_output(local_file)
            print("✅ Successfully uploaded Trovit output to GCS.")
        except Exception as e:
            print(f"GCS Upload Failed: {e}")
