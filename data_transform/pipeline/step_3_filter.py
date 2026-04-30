import pandas as pd
import ast
import re

try:
    from geopy.extra.rate_limiter import RateLimiter
    from geopy.exc import GeocoderQuotaExceeded, GeocoderServiceError, GeocoderTimedOut, GeocoderUnavailable
    from geopy.geocoders import Nominatim
except ModuleNotFoundError:
    RateLimiter = None
    Nominatim = None
    GeocoderQuotaExceeded = None
    GeocoderTimedOut = None
    GeocoderUnavailable = None
    GeocoderServiceError = None

if Nominatim and RateLimiter:
    geolocator = Nominatim(user_agent="my_geocoder", timeout=5)
    geocode = RateLimiter(
        geolocator.geocode,
        min_delay_seconds=1,
        swallow_exceptions=False
    )
else:
    geolocator = None
    geocode = None

def _clean_address_part(value):
    if pd.isna(value):
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "nan"}:
        return None
    return text

def build_lookup_address(row):
    unit_number = _clean_address_part(row.get("unit_number"))
    address = _clean_address_part(row.get("address"))
    city = _clean_address_part(row.get("city"))

    street_parts = [part for part in [unit_number, address] if part]
    location_parts = []

    if street_parts:
        location_parts.append(" ".join(street_parts))
    if city:
        location_parts.append(city)

    return ", ".join(location_parts) if location_parts else None

def fill_lon_lat(row):
    # Skip craigslist and airbnb 
    if row.get('source') in ['craigslist', 'airbnb']:
        return row

    # Skip if already filled
    if pd.notna(row.get('latitude')) and pd.notna(row.get('longitude')):
        return row

    # Create lookup address from components
    lookup_address = build_lookup_address(row)
    
    if not lookup_address or lookup_address == ', ':
        row['latitude'], row['longitude'] = None, None
        return row

    try:
        location = geocode(lookup_address)
        if location:
            row['latitude'] = location.latitude
            row['longitude'] = location.longitude
        else:
            row['latitude'], row['longitude'] = None, None
    except Exception:
        row['latitude'], row['longitude'] = None, None

    return row

def deduplicate_by_url(df):

    # Ensure datetime
    df["last_updated"] = pd.to_datetime(df["last_updated"], errors="coerce")
    df["date_posted"] = pd.to_datetime(df["date_posted"], errors="coerce")

    # Create helper flags
    df["_has_update"] = df["last_updated"].notna()

    # Sort priority:
    # 1. rows WITH last_updated first
    # 2. latest last_updated
    # 3. latest date_posted
    df = df.sort_values(
        by=["url", "_has_update", "last_updated", "date_posted"],
        ascending=[True, False, False, False]
    )

    # Keep best row per url
    df = df.drop_duplicates("url", keep="first")

    # Cleanup
    df = df.drop(columns=["_has_update"])

    return df


def hard_filter(row):
    """
    Extract features from description using regex patterns.
    Fill in columns if they are NaN or empty.
    For craigslist, also check the attributes column.
    """
    description = str(row.get('description', '')).lower()
    source = row.get('source', '').lower()
    
    # For craigslist, parse attributes
    attributes = []
    if source == 'craigslist' and row.get('attribute'):
        try:
            # The attribute column is a string representation of a list
            attr_str = str(row.get('attribute', ''))
            if attr_str.startswith('[') and attr_str.endswith(']'):
                attributes = ast.literal_eval(attr_str)
                attributes = [attr.lower() for attr in attributes]
        except:
            attributes = []
    
    # Beds
    if pd.isna(row.get('beds')) or row.get('beds') == '':
        # Check description
        bed_match = re.search(r'(\d+)\s*(?:bed|br|bedroom)', description)
        if bed_match:
            row['beds'] = int(bed_match.group(1))
        # Check attributes for craigslist
        elif source == 'craigslist' and attributes:
            for attr in attributes:
                bed_attr_match = re.search(r'(\d+)br?', attr)
                if bed_attr_match:
                    row['beds'] = int(bed_attr_match.group(1))
                    break
    
    # Bathrooms
    if pd.isna(row.get('bathrooms')) or row.get('bathrooms') == '':
        # Check description
        bath_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:bath|ba|bathroom)', description)
        if bath_match:
            row['bathrooms'] = float(bath_match.group(1))
        # Check attributes for craigslist
        elif source == 'craigslist' and attributes:
            for attr in attributes:
                bath_attr_match = re.search(r'(\d+(?:\.\d+)?)ba?', attr)
                if bath_attr_match:
                    row['bathrooms'] = float(bath_attr_match.group(1))
                    break
    
    # Sqft
    if pd.isna(row.get('sqft')) or row.get('sqft') == '':
        # Check description
        sqft_match = re.search(r'(\d+)\s*(?:sq\s*ft|sqft|square\s*feet|sq\.?\s?ft)', description)
        if sqft_match:
            row['sqft'] = int(sqft_match.group(1))
        # Check attributes for craigslist
        elif source == 'craigslist' and attributes:
            for attr in attributes:
                sqft_attr_match = re.search(r'(\d+)\s*(?:sq\s*ft|sqft|ft2?)', attr)
                if sqft_attr_match:
                    row['sqft'] = int(sqft_attr_match.group(1))
                    break
    
    # Is furnished
    if pd.isna(row.get('is_furnished')) or row.get('is_furnished') == '':
        if re.search(r'\bfurnished\b', description) or 'furnished' in attributes:
            row['is_furnished'] = True
        elif re.search(r'\bunfurnished\b', description):
            row['is_furnished'] = False
    
    # Has parking
    if pd.isna(row.get('has_parking')) or row.get('has_parking') == '':
        if (re.search(r'\bparking\b|\bgarage\b|\bcarport\b', description) or 
            any(attr in ['attached garage', 'detached garage', 'off-street parking', 'garage', 'carport'] for attr in attributes)):
            row['has_parking'] = True
    
    # Utilities included
    if pd.isna(row.get('utilities_inc')) or row.get('utilities_inc') == '':
        if re.search(r'\butilities\s*(?:included|inc|in)\b|\bhydro\s*(?:included|inc|in)\b|\bheat\s*(?:included|inc|in)\b|\bwater\s*(?:included|inc|in)\b', description):
            row['utilities_inc'] = True
    
    # Has laundry
    if pd.isna(row.get('has_laundry')) or row.get('has_laundry') == '':
        if (re.search(r'\blaundry\b|\bwasher\b|\bdryer\b|\binsuite\s*laundry\b', description) or 
            any(attr in ['w/d in unit', 'laundry on site', 'laundry in bldg'] for attr in attributes)):
            row['has_laundry'] = True
    
    # Pets policy
    if pd.isna(row.get('pets_policy')) or row.get('pets_policy') == '':
        # Check description
        if re.search(r'\bpets?\s*(?:allowed|welcome|ok)\b|\bdog\s*(?:allowed|welcome)\b|\bcat\s*(?:allowed|welcome)\b', description):
            row['pets_policy'] = 'allowed'
        elif re.search(r'\bno\s*pets?\b|\bpets?\s*not\s*allowed\b|\bno\s*dogs?\b|\bno\s*cats?\b', description):
            row['pets_policy'] = 'not allowed'
        # Check attributes for craigslist
        elif source == 'craigslist' and attributes:
            if any('cats are ok' in attr or 'dogs are ok' in attr for attr in attributes):
                row['pets_policy'] = 'allowed'
            elif any('no pets' in attr for attr in attributes):
                row['pets_policy'] = 'not allowed'
    
    # Floor
    if pd.isna(row.get('floor')) or row.get('floor') == '':
        floor_match = re.search(r'\b(\d+)(?:st|nd|rd|th)\s*floor\b|\bfloor\s*(\d+)\b|\bbasement\b|\bmain\s*floor\b|\bground\s*floor\b', description)
        if floor_match:
            if 'basement' in description:
                row['floor'] = 'basement'
            elif 'main floor' in description or 'ground floor' in description:
                row['floor'] = 'main'
            else:
                floor_num = floor_match.group(1) or floor_match.group(2)
                if floor_num:
                    row['floor'] = int(floor_num)
    
    return row

import json
import os

CACHE_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "geo_cache.json")

def load_cache():
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, "r") as f:
            return json.load(f)
    return {}

def save_cache(cache):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f)

def batch_geocode(df):
    if geocode is None:
        raise ModuleNotFoundError("geopy is required for --geocode but is not installed.")

    df = df.copy()
    cache = load_cache()
    throttled = False

    for col in ["latitude", "longitude", "address", "unit_number", "city", "source"]:
        if col not in df.columns:
            df[col] = None

    missing_coords = df["latitude"].isna() & df["longitude"].isna()

    mask = (
        (~df['source'].isin(['craigslist', 'airbnb'])) &
        (df['address'].notna() | df['unit_number'].notna() | df['city'].notna()) &
        missing_coords
    )

    if not mask.any():
        print("Total unique addresses to geocode: 0")
        print("New API calls made: 0")
        return df

    # Create address strings only for rows that still need coordinates
    df.loc[mask, '_address'] = df.loc[mask].apply(build_lookup_address, axis=1)
     
    # Filter valid addresses
    valid_mask = mask & df['_address'].notna() & (df['_address'] != '') & (df['_address'] != ', ')
    unique_addresses = df.loc[valid_mask, '_address'].dropna().unique()

    print(f"Total unique addresses to geocode: {len(unique_addresses)}")

    new_requests = 0

    for address in unique_addresses:
        if throttled:
            break

        if address in cache:
            continue

        try:
            location = geocode(address)
            if location:
                cache[address] = [location.latitude, location.longitude]
            else:
                cache[address] = [None, None]
        except (GeocoderQuotaExceeded, GeocoderTimedOut, GeocoderUnavailable, GeocoderServiceError) as e:
            print(f"Geocoding throttled/unavailable at {address}: {e}")
            throttled = True
            break
        except Exception as e:
            print(f"Geocoding failed for {address}: {e}")
            cache[address] = [None, None]

        new_requests += 1

        # Save every 50 calls (important!)
        if new_requests % 50 == 0:
            save_cache(cache)
            print(f"Saved cache at {new_requests} new requests")

        if new_requests % 100 == 0:
            print(f"{new_requests} new geocodes done")

    # Final save
    save_cache(cache)

    print(f"New API calls made: {new_requests}")
    if throttled:
        print("Skipping remaining geocoding requests and continuing to the next pipeline step.")

    # Map back only to rows that were actually geocoded candidates
    coords_series = df.loc[valid_mask, '_address'].map(lambda address: cache.get(address, [None, None]))
    coords_df = pd.DataFrame(coords_series.tolist(), index=df.index[valid_mask], columns=['latitude', 'longitude'])
    df.loc[valid_mask, ['latitude', 'longitude']] = coords_df

    # Clean up temporary column
    df = df.drop(columns=['_address'])

    return df
