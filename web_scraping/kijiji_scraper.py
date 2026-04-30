"""
Kijiji Vancouver Rentals Scraper
================================

Fresh-scrape workflow for current live Kijiji listings in Vancouver.

Behavior:
- starts from an empty local dataset every run
- scrapes the live result pages currently available on Kijiji
- fetches full descriptions from each listing detail page
- saves progress incrementally to `all_rentals.csv`
- optionally uploads the finished CSV to GCS
"""

import argparse
import asyncio
import hashlib
import os
import re
from datetime import datetime, timedelta

import pandas as pd
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

from helpers.gcp_utils import GCSHelper

GCS_BUCKET_NAME = "big-data-lab-2-project-data-store"
CSV_FILENAME = "all_rentals.csv"
STATE_FILENAME = "scraper_state.json"
DESTINATION_BLOB_NAME = "raw/kijiji/all_rentals.csv"
START_URL = "https://www.kijiji.ca/b-for-rent/vancouver/c30349001l1700287"


def clean_text(text):
    if not text:
        return "No Description"
    return " ".join(text.split())


def extract_rental_type(url):
    if not url or url == "No URL":
        return "Unknown"
    match = re.search(r"/v-([^/]+)/", url)
    if match:
        return match.group(1).replace("-", " ").title()
    return "Unknown"


def parse_kijiji_date(raw_date):
    if not raw_date or raw_date == "No Date":
        return datetime.now().date()

    raw_date = raw_date.strip().lower()
    now = datetime.now()

    try:
        if any(token in raw_date for token in ["min", "hr", "hour", "today"]):
            return now.date()
        if "yesterday" in raw_date:
            return (now - timedelta(days=1)).date()

        numbers = re.findall(r"\d+", raw_date)
        if numbers:
            amount = int(numbers[0])
            if "d" in raw_date or "day" in raw_date:
                return (now - timedelta(days=amount)).date()
            if "mo" in raw_date or "month" in raw_date:
                return (now - timedelta(days=amount * 30)).date()
    except Exception:
        pass

    return now.date()


def generate_ad_hash(title, price, location):
    clean_title = re.sub(r"[^a-z0-9]", "", str(title).lower())
    clean_loc = re.sub(r"[^a-z0-9]", "", str(location).lower())
    clean_price = re.sub(r"[^0-9]", "", str(price))
    raw_string = f"{clean_title}|{clean_price}|{clean_loc}"
    return hashlib.md5(raw_string.encode("utf-8")).hexdigest()


def clear_local_kijiji_state():
    for path in (CSV_FILENAME, STATE_FILENAME):
        if os.path.exists(path):
            os.remove(path)
            print(f"🧹 Removed local file: {path}")


async def fetch_description_safe(context, item, semaphore):
    async with semaphore:
        if item["Source_URL"] == "No URL":
            return item

        page = await context.new_page()
        try:
            await page.goto(item["Source_URL"], wait_until="domcontentloaded", timeout=20000)
            next_data = await page.evaluate("document.getElementById('__NEXT_DATA__')?.innerText || ''")

            if next_data:
                matches = re.findall(r'"description"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', next_data)
                if matches:
                    longest_desc = max(matches, key=len)
                    clean_desc = longest_desc.encode("utf-8").decode("unicode_escape")
                    item["Description"] = clean_text(clean_desc)

            if item["Description"] == "To be fetched":
                desc_el = await page.query_selector('div[class^="descriptionContainer"]')
                item["Description"] = clean_text(await desc_el.inner_text()) if desc_el else "No Description"

        except Exception as error:
            print(f"Error fetching {item['Ad_ID']}: {error}")
            item["Description"] = "Error loading page"
        finally:
            await page.close()
            await asyncio.sleep(1.5)

        return item


async def scrape_vancouver_rentals(start_date_str, end_date_str, max_pages=None):
    start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()

    clear_local_kijiji_state()

    scraped_data = []
    seen_ad_ids = set()
    pages_scraped = 0
    page_num = 1
    current_url = START_URL

    async with Stealth().use_async(async_playwright()) as playwright:
        browser = await playwright.chromium.launch(headless=False, channel="chrome")
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
        )
        page = await context.new_page()
        semaphore = asyncio.Semaphore(3)

        while True:
            print(f"\n--- Scraping Kijiji Page {page_num} ---")

            await page.goto(current_url, wait_until="domcontentloaded")
            try:
                await page.wait_for_selector('[data-testid="srp-search-list"]', timeout=15000)
            except Exception:
                print("No organic search list found. Exiting loop.")
                break

            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(2)

            listings = await page.locator('[data-testid="srp-search-list"] [data-testid="listing-card"]').all()
            if not listings:
                print("No organic listings found. Reached end of results.")
                break

            temp_page_data = []
            ads_in_target_date_range = 0

            for listing in listings:
                date_el = listing.locator('[data-testid="listing-date"]')
                raw_date = await date_el.inner_text() if await date_el.count() > 0 else "No Date"
                listing_date = parse_kijiji_date(raw_date)

                if start_date <= listing_date <= end_date:
                    ads_in_target_date_range += 1

                if listing_date > end_date or listing_date < start_date:
                    continue

                ad_id = await listing.get_attribute("data-listingid")
                if not ad_id or ad_id in seen_ad_ids:
                    continue

                title_el = listing.locator('[data-testid="listing-title"]')
                price_el = listing.locator('[data-testid="listing-price"]')
                loc_el = listing.locator('[data-testid="listing-location"]')
                img_element = listing.locator('[data-testid="listing-card-image"]')
                link_el = listing.locator('[data-testid="listing-link"]')

                title_text = await title_el.inner_text() if await title_el.count() > 0 else "No Title"
                price_text = await price_el.inner_text() if await price_el.count() > 0 else "No Price"
                loc_text = await loc_el.inner_text() if await loc_el.count() > 0 else "No Location"

                source_url = await link_el.get_attribute("href") if await link_el.count() > 0 else "No URL"
                if source_url != "No URL" and not source_url.startswith("http"):
                    source_url = "https://www.kijiji.ca" + source_url

                temp_page_data.append(
                    {
                        "Ad_ID": ad_id,
                        "Type": extract_rental_type(source_url),
                        "Title": clean_text(title_text),
                        "Price": clean_text(price_text),
                        "Date_Posted": listing_date.strftime("%Y-%m-%d"),
                        "Location": clean_text(loc_text),
                        "Description": "To be fetched",
                        "Image_URL": await img_element.get_attribute("src") if await img_element.count() > 0 else "No Image",
                        "Source_URL": source_url,
                        "Hash": generate_ad_hash(title_text, price_text, loc_text),
                        "Script_Updated_Date": "",
                    }
                )

                seen_ad_ids.add(ad_id)

            if ads_in_target_date_range <= 2:
                print(f"Reached the end of the chronological timeline at page {page_num}.")
                break

            if temp_page_data:
                print(f"Found {len(temp_page_data)} ads to process. Fetching descriptions...")
                tasks = [fetch_description_safe(context, item, semaphore) for item in temp_page_data]
                completed_items = await asyncio.gather(*tasks)
                scraped_data.extend(completed_items)

                df = pd.DataFrame(scraped_data)
                df["Ad_ID"] = df["Ad_ID"].astype(str)
                df.to_csv(CSV_FILENAME, index=False, encoding="utf-8")
                print(f"💾 Progress checkpoint saved to {CSV_FILENAME} ({len(df)} rows).")
            else:
                print("No in-range listings on this page after filtering.")

            next_button = page.locator('[data-testid="pagination-next-link"] a')
            if await next_button.count() > 0:
                next_href = await next_button.first.get_attribute("href")
                if next_href:
                    current_url = "https://www.kijiji.ca" + next_href if next_href.startswith("/") else next_href
                    page_num += 1
                    pages_scraped += 1
                    if max_pages and pages_scraped >= max_pages:
                        print(f"🎯 Reached limit of {max_pages} pages scraped this run. Exiting.")
                        break
                    await asyncio.sleep(1.5)
                    continue

            print("No 'Next' button found. Reached the last page.")
            break

        await browser.close()

    print(f"\n✅ Scraping Run Complete! {CSV_FILENAME} contains {len(scraped_data)} records.")


def upload_output():
    if not os.path.exists(CSV_FILENAME):
        print(f"❌ Error: {CSV_FILENAME} does not exist locally. Please scrape first.")
        return

    try:
        GCSHelper().upload_local_file(GCS_BUCKET_NAME, CSV_FILENAME, DESTINATION_BLOB_NAME)
        print("✅ Successfully uploaded Kijiji output to GCS.")
    except Exception as error:
        print(f"❌ GCS Upload Failed: {error}")


def main():
    current_year = datetime.now().year
    default_start = f"{current_year}-02-01"
    default_end = datetime.now().strftime("%Y-%m-%d")

    parser = argparse.ArgumentParser(description="Fresh Kijiji Vancouver rentals scraper.")
    parser.add_argument(
        "--start-date",
        type=str,
        default=default_start,
        help="Start date for scraping (YYYY-MM-DD). Defaults to Feb 1 of current year.",
    )
    parser.add_argument(
        "--end-date",
        type=str,
        default=default_end,
        help="End date for scraping (YYYY-MM-DD). Defaults to today.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit the number of pages to scrape in this fresh run.",
    )
    parser.add_argument(
        "--upload",
        action="store_true",
        help="Upload the finished CSV to GCS after scraping completes.",
    )

    args = parser.parse_args()

    asyncio.run(scrape_vancouver_rentals(args.start_date, args.end_date, max_pages=args.limit))

    if args.upload:
        upload_output()


if __name__ == "__main__":
    main()
