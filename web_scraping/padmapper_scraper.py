import argparse
import os
import random
import time
from datetime import datetime

import pandas as pd
import requests

from helpers.common_utils import clean_text
from helpers.gcp_utils import GCSHelper

GCS_BUCKET_NAME = "big-data-lab-2-project-data-store"
DESTINATION_BLOB_NAME = "raw/PadMapper/all_rentals.csv"
OUTPUT_DIR = "PadMapper"
OUTPUT_FILENAME = "all_rentals.csv"

def parse_timestamp(raw_time):
    if not raw_time: return None
    if raw_time > 10**12: return datetime.fromtimestamp(raw_time / 1000)
    return datetime.fromtimestamp(raw_time)

def format_price(min_price, max_price):
    if min_price and max_price and min_price != max_price:
        return f"$ {min_price:,}/month – $ {max_price:,}/month"
    elif min_price: return f"$ {min_price:,}/month"
    return ""

def get_bedroom_types(min_bedrooms, max_bedrooms):
    if min_bedrooms is None or max_bedrooms is None: return ""
    types = []
    if min_bedrooms == 0 and max_bedrooms >= 0: types.append("Studio")
    for b in range(max(1, min_bedrooms), max_bedrooms + 1): types.append(f"{b} Bed")
    return ", ".join(types)

def scrape_padmapper_greater_vancouver(start_date_str, end_date_str):
    api_url = "https://www.padmapper.com/api/svc/inventory/v1/listables/maplist/search"
    headers = {"content-type": "application/json", "user-agent": "Mozilla/5.0"}
    cities = ["vancouver-bc", "surrey-bc", "burnaby-bc", "richmond-bc", "coquitlam-bc", "langley-bc"]

    start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
    all_listings = []

    for city_slug in cities:
        print(f"\n🔎 Searching in {city_slug}")
        offset = 0

        while True:
            payload = {"url": city_slug, "limit": 50, "offset": offset, "external": True}
            try:
                response = requests.post(api_url, json=payload, headers=headers, timeout=15)
                listings = response.json().get("listables", [])
                if not listings: break

                for item in listings:
                    listing_date = parse_timestamp(item.get("listed_on") or item.get("created_on"))
                    if not listing_date:
                        continue
                    listing_day = listing_date.date()
                    if not (start_date <= listing_day <= end_date):
                        continue

                    image_url = f"https://images.padmapper.com/{item['image_ids'][0]}" if item.get("image_ids") else ""
                    location = f"{item.get('address', '')}, {city_slug.replace('-', ' ').title()}, British Columbia"
                    price = format_price(item.get("min_price"), item.get("max_price"))

                    min_bath, max_bath = item.get("min_bathrooms"), item.get("max_bathrooms")
                    min_sqft, max_sqft = item.get("min_square_feet"), item.get("max_square_feet")

                    bath_info = f"{min_bath}-{max_bath} bath(s)" if min_bath != max_bath else f"{min_bath} bath(s)" if min_bath else ""
                    sqft_info = f"{min_sqft}-{max_sqft} sqft" if min_sqft != max_sqft else f"{min_sqft} sqft" if min_sqft else ""

                    description_parts = [price, location, item.get("title") or item.get("short_description") or ""]
                    bed_types = get_bedroom_types(item.get("min_bedrooms"), item.get("max_bedrooms"))
                    if bed_types: description_parts.append(f"Available: {bed_types}")
                    if bath_info: description_parts.append(bath_info)
                    if sqft_info: description_parts.append(sqft_info)

                    all_listings.append({
                        "Date Posted": listing_day.strftime("%Y-%m-%d"),
                        "Price": price,
                        "Location": clean_text(location),
                        "Description": clean_text(" | ".join([p for p in description_parts if p])),
                        "Image URL": image_url,
                        "Listing URL": f"https://www.padmapper.com{item.get('url')}"
                    })

                offset += 50
                time.sleep(random.uniform(1, 2))
            except Exception as e:
                print(f"Error in {city_slug}: {e}")
                break

    return pd.DataFrame(all_listings).drop_duplicates(subset=["Listing URL"])


def upload_output(local_file):
    GCSHelper().upload_local_file(GCS_BUCKET_NAME, local_file, DESTINATION_BLOB_NAME)


if __name__ == "__main__":
    current_year = datetime.now().year
    default_start = f"{current_year}-02-01"
    default_end = datetime.now().strftime("%Y-%m-%d")

    parser = argparse.ArgumentParser(description="Fresh PadMapper scrape for Greater Vancouver.")
    parser.add_argument("--start-date", type=str, default=default_start)
    parser.add_argument("--end-date", type=str, default=default_end)
    parser.add_argument("--upload", action="store_true", help="Upload the finished CSV to GCS.")
    args = parser.parse_args()

    df_gv = scrape_padmapper_greater_vancouver(args.start_date, args.end_date)
    print("\nTotal listings collected:", len(df_gv))

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    local_file = os.path.join(OUTPUT_DIR, OUTPUT_FILENAME)
    df_gv.to_csv(local_file, index=False)

    if args.upload:
        try:
            upload_output(local_file)
            print("✅ Successfully uploaded PadMapper output to GCS.")
        except Exception as e:
            print(f"GCS Upload Failed: {e}")
