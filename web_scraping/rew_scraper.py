import argparse
import asyncio
import re
from datetime import datetime, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import pandas as pd
from playwright.async_api import async_playwright
from tqdm import tqdm

from helpers.common_utils import clean_text
from helpers.gcp_utils import GCSHelper

START_URL = "https://www.rew.ca/rentals/areas/vancouver-bc"
OUTPUT_CSV = "rew_rentals.csv"
GCS_BUCKET_NAME = "big-data-lab-2-project-data-store"
DESTINATION_BLOB_NAME = "raw/rew/rew_rentals.csv"

HEADLESS = True
DEFAULT_MAX_PAGES = 60
REQUEST_DELAY_SEC = 1.2
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
LISTING_LINK_SELECTOR = "a.displaycard-link"
PAGE_URL_TEMPLATE = "https://www.rew.ca/rentals/areas/vancouver-bc?page={page}"

DETAIL_SELECTORS = {
    "price": "div.listingheader-price",
    "address": "h1.listingheader-address",
    "details_list": "ul.listingheader-details",
    "description": "div.propertydetails-description",
    "image_url": "img.listing-photos-carousel_image, .listing-header_hero-image img",
}

async def safe_text(page, selector: str) -> str:
    if not selector: return ""
    try:
        el = await page.query_selector(selector)
        if not el: return ""
        return clean_text(await el.inner_text())
    except Exception:
        return ""

async def safe_attr(el, attr: str) -> str:
    try:
        v = await el.get_attribute(attr)
        return v or ""
    except Exception:
        return ""

async def extract_listing_links(page, base_url: str):
    await page.wait_for_selector(LISTING_LINK_SELECTOR, timeout=20000)
    link_els = await page.query_selector_all(LISTING_LINK_SELECTOR)
    urls = []
    for a in link_els:
        href = await safe_attr(a, "href")
        if href:
            urls.append(urljoin(base_url, href))
    return list(dict.fromkeys(urls))

async def scrape_detail_page(page, url: str, start_date, end_date):
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=40000)
    except Exception:
        return {"url": url, "error": "Timeout"}

    row = {"url": url}
    for field, selector in DETAIL_SELECTORS.items():
        row[field] = await safe_text(page, selector)

    raw_details = row.get("details_list", "")
    img_el = await page.query_selector("img[data-src], img[class*='lazy'], img.listing-photos-carousel_image")

    if img_el:
        img_url = await img_el.get_attribute("data-src")
        if not img_url: img_url = await img_el.get_attribute("src")
        row["image_url"] = img_url or "N/A"
    else:
        row["image_url"] = "N/A"

    details_items = [item.strip() for item in raw_details.split('\n') if item.strip()]
    row["beds"] = next((re.search(r'\d+', s).group() for s in details_items if 'Bed' in s), None)
    row["baths"] = next((re.search(r'\d+', s).group() for s in details_items if 'Bath' in s), None)
    row["size_sqft"] = next((re.search(r'[\d,]+', s).group().replace(',', '') for s in details_items if 'Sqft' in s), None)

    row["type"] = None
    row["date_posted"] = None
    row["pets"] = None

    sections = await page.query_selector_all("section")
    for sec in sections:
        divs = await sec.query_selector_all("div")
        if len(divs) < 2: continue

        label = clean_text(await divs[0].inner_text())
        value = clean_text(await divs[1].inner_text())

        if label == "Type": row["type"] = value
        elif label == "Days on REW":
            match = re.search(r"\d+", value)
            days_on_rew = int(match.group()) if match else 0
            posted_date = (datetime.now(ZoneInfo("America/Vancouver")) - timedelta(days=days_on_rew)).date()
            if posted_date < start_date or posted_date > end_date:
                return None
            row["date_posted"] = posted_date.isoformat()
        elif label == "Pets": row["pets"] = value

    if row.get("description"):
        row["description"] = clean_text(row["description"])

    if "details_list" in row: del row["details_list"]
    row["scraped_at"] = datetime.now(ZoneInfo("America/Vancouver")).isoformat(timespec="seconds")
    return row

async def main(start_date_str, end_date_str, max_pages):
    start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
    listing_urls_all = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=HEADLESS, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = await browser.new_context(user_agent=USER_AGENT)
        page = await context.new_page()

        for page_num in range(1, max_pages + 1):
            page_url = PAGE_URL_TEMPLATE.format(page=page_num)
            print(f"--- Scraping REW Results Page {page_num}: {page_url} ---")
            try:
                await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
                urls = await extract_listing_links(page, base_url="https://www.rew.ca")
                if not urls: break
                listing_urls_all.extend(urls)
            except Exception as e:
                print(f"Error on page {page_num}: {e}")
                break
            await asyncio.sleep(REQUEST_DELAY_SEC)

        listing_urls_all = list(dict.fromkeys(listing_urls_all))

        rows = []
        for url in tqdm(listing_urls_all, desc="Scraping detail pages"):
            try:
                row = await scrape_detail_page(page, url, start_date, end_date)
                if row is None: continue
                rows.append(row)
                await asyncio.sleep(REQUEST_DELAY_SEC)
            except Exception as e:
                rows.append({"url": url, "error": repr(e)})

        await browser.close()

    df = pd.DataFrame(rows)
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8")
    print(f"\n✅ Saved {len(df)} rows to {OUTPUT_CSV}")

def upload_output():
    GCSHelper().upload_local_file(GCS_BUCKET_NAME, OUTPUT_CSV, DESTINATION_BLOB_NAME)

if __name__ == "__main__":
    current_year = datetime.now().year
    default_start = f"{current_year}-02-01"
    default_end = datetime.now().strftime("%Y-%m-%d")

    parser = argparse.ArgumentParser(description="Fresh REW scrape for Vancouver rentals.")
    parser.add_argument("--start-date", type=str, default=default_start)
    parser.add_argument("--end-date", type=str, default=default_end)
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--upload", action="store_true", help="Upload the finished CSV to GCS.")
    args = parser.parse_args()

    asyncio.run(main(args.start_date, args.end_date, args.max_pages))

    if args.upload:
        try:
            upload_output()
            print("✅ Successfully uploaded REW output to GCS.")
        except Exception as e:
            print(f"GCS Upload Failed: {e}")
