import pandas as pd
import ast
import os
import hashlib
import re
import json
TODAY = pd.Timestamp.now().normalize()



# Load and Normalize
# ========================
def safe_read_csv(filepath):
    if os.path.exists(filepath):
        return pd.read_csv(filepath)
    else:
        print(f"[WARN] Missing file: {filepath} → returning empty DataFrame")
        return pd.DataFrame()

def load_raw_sources(path="./data"):

    airbnb_primary = os.path.join(path, "raw_airbnb_all_rentals.csv")
    airbnb_legacy = os.path.join(path, "raw_airbnb_airbnb_all_rentals.csv")
    airbnb_path = airbnb_primary if os.path.exists(airbnb_primary) else airbnb_legacy

    dfs = [
        ("craigslist", safe_read_csv(os.path.join(path, "raw_craigslist_all_rentals.csv"))),
        ("kijiji", safe_read_csv(os.path.join(path, "raw_kijiji_all_rentals.csv"))),
        ("trovit", safe_read_csv(os.path.join(path, "raw_trovit_all_rentals.csv"))),
        ("rew", safe_read_csv(os.path.join(path, "raw_rew_all_rentals.csv"))),
        ("padmapper", safe_read_csv(os.path.join(path, "raw_PadMapper_all_rentals.csv"))),
        ("airbnb", safe_read_csv(airbnb_path))
    ]

    cleaned = []

    for source, df in dfs:

        if not df.empty:
            df.columns = (
                df.columns.astype(str)
                .str.lower()
                .str.strip()
                .str.replace(" ", "_")
            )
        else:
            print(f"[INFO] Empty source: {source}")

        df["source"] = source
        cleaned.append(df)

    return cleaned


SOURCE_FILE_HINTS = {
    "craigslist": "raw_craigslist_all_rentals.csv",
    "kijiji": "raw_kijiji_all_rentals.csv",
    "trovit": "raw_trovit_all_rentals.csv",
    "rew": "raw_rew_all_rentals.csv",
    "padmapper": "raw_PadMapper_all_rentals.csv",
    "airbnb": "raw_airbnb_all_rentals.csv",
}


def _json_safe(value):
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass

    if isinstance(value, pd.Timestamp):
        return value.isoformat()

    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)

    if isinstance(value, (list, tuple, dict, str, int, float, bool)) or value is None:
        return value

    return str(value)


def _serialize_row(row):
    return {str(key): _json_safe(value) for key, value in row.items()}


def _first_present_row_value(row, *keys):
    for key in keys:
        value = row.get(key)
        if pd.isna(value):
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if value in (None, "", "nan"):
            continue
        return value
    return None
    
def normalize_columns(df):
    if df.empty:
        return df

    # ensure column names are strings BEFORE .str
    df.columns = (
        df.columns.astype(str)
        .str.lower()
        .str.strip()
        .str.replace(" ", "_")
    )

    return df
    
def normalize_url(df):

    df = df.copy()

    if "url" in df.columns:
        df["url"] = df["url"]
    elif "source_url" in df.columns:
        df["url"] = df["source_url"]
    elif "listing_url" in df.columns:
        df["url"] = df["listing_url"]
    else:
        df["url"] = None

    return df
    
# Helper: Generate Hash
# ========================
def generate_hash(df, col):

    df = df.copy()

    if col not in df.columns:
        raise ValueError(f"Missing column '{col}' for hashing")

    df["hash"] = df[col].astype(str).apply(
        lambda x: hashlib.md5(x.encode()).hexdigest()
    )

    return df
    


# Helper: Clean Price
# ========================
def clean_craigslist_price(df):
    if df.empty or "rent_period" not in df.columns:
        return df.copy()

    mask = df["rent_period"] == "monthly"

    return df.loc[mask].copy()


def clean_standard_price(df):
    df = df.copy()
    if "price" not in df.columns:
        df["price"] = None
        return df

    df["price"] = df["price"].astype(str).str.extract(r"([\d,.]+)")
    df["price"] = df["price"].str.replace(",", "", regex=False)
    df["price"] = pd.to_numeric(df["price"], errors="coerce").fillna(0).astype(int)

    return df


def clean_multi_price(df):
    df = df.copy()
    if "price" not in df.columns:
        df["price"] = None
        return df

    df["price"] = df["price"].astype(str)
    df["price"] = df["price"].str.extract(r"([\d,.]+)")
    df["price"] = df["price"].str.replace(",", "", regex=False)
    df["price"] = pd.to_numeric(df["price"], errors="coerce")

    return df
    


# Helper: Type Extraction
# ========================
def set_craigslist_type(df):
    def determine_type(row):
        url = str(row.get('url', '')).lower()
        attr_raw = row.get('attribute', [])
        
        # Safe evaluation of attributes
        try:
            attributes = set(eval(attr_raw) if isinstance(attr_raw, str) else attr_raw)
        except:
            attributes = set()
        
        # Check URL path tags first
        if '/roo/' in url:
            return 'room'
        if '/apa/' in url:
            return 'apartment'
        
        # Logic for /sub/ (sublets) with corrected syntax
        if '/sub/' in url:
            if 'room' in attributes:
                return 'room'
            # Correct way to check multiple items in a set:
            if any(x in attributes for x in {'apartment', 'loft', 'condo'}):
                return 'apartment'
            if 'suite' in attributes:
                return 'suite'
            if any(x in attributes for x in {'house', 'townhouse', 'duplex'}):
                return 'house'
            return 'apartment' # Default fallback for sublets

        # Final Fallback for other URL types (e.g., /vac/, /hou/)
        property_types = {'apartment', 'condo', 'house', 'townhouse', 'duplex', 'loft', 'suite'}
        found = attributes & property_types
        return next(iter(found), 'apartment')

    df['property_type'] = df.apply(determine_type, axis=1)
    return df


def set_padmapper_type(df):
    if df.empty:
        return df
    if "description" not in df.columns:
        df["description"] = None

    def extract_pm_type(desc):

        desc = str(desc).lower()

        if 'house' in desc:
            return 'house'

        if 'room' in desc:
            return 'room'

        if 'suite' in desc:
            return 'suite'

        return 'apartment'

    df['property_type'] = df['description'].apply(extract_pm_type)

    return df


def set_airbnb_type(df):
    if df.empty:
        return df

    def extract_type(row):
        room_type = row.get("room_type")
        property_type = row.get("property_type")
        description = row.get("description")
        desc = " ".join(
            str(value).lower()
            for value in [room_type, property_type, description]
            if value is not None and not pd.isna(value)
        )

        if not desc:
            return 'unknown'

        if 'room' in desc or 'shared' in desc:
            return 'room'

        if any(k in desc for k in ['apartment','condo','suite','loft']):
            return 'apartment'

        if any(k in desc for k in ['house','villa','townhouse','home']):
            return 'house'

        return 'other'

    df['property_type'] = df.apply(extract_type, axis=1)

    return df

def standardize_type(df):

    df = df.copy()

    # Normalize property_type
    type_map = {
        "apartments condos": "apartment",
        "apt/condo": "apartment",
        "condo": "apartment",
        "house ": "house",
        "townhouse": "house",
        "duplex": "house",
        "loft": "apartment"
    }
    if "property_type" in df.columns:
        df["property_type"] = (
            df["property_type"]
            .astype(str)
            .str.lower()
            .str.strip()
            .replace(type_map)
        )
    else:
        df["property_type"] = None
    return df
    
# Helpers: Date
# =============================
def extract_last_updated(row):

    source_key = row.get("source", "")
    last_updated_val = None

    if source_key == "craigslist":
        raw_updated = row.get("updated")
        if pd.notnull(raw_updated) and str(raw_updated).strip():
            last_updated_val = raw_updated

    elif source_key == "airbnb":
        last_updated_val = row.get("end_date")

    # normalize to datetime
    return pd.to_datetime(last_updated_val, errors="coerce")

def extract_date_posted(row):

    source_key = row.get("source", "")

    if source_key == "craigslist":
        updated = row.get("updated")
        if pd.notnull(updated) and str(updated).strip():
            raw_date = updated
        else:
            raw_date = row.get("posted")

    elif source_key == "airbnb":
        raw_date = row.get("start_date")

    else:
        raw_date = (
            row.get("date_posted")
            if pd.notnull(row.get("date_posted"))
            else row.get("posted")
        )

    return pd.to_datetime(raw_date, errors="coerce")
    
def fill_last_updated(df):
    if "last_updated" in df.columns and "date_posted" in df.columns:
        df["last_updated"] = df["last_updated"].fillna(df["date_posted"])
    return df
    
# Helper: Address Parsing
# ========================
def parse_address_components(location_str, source, property_type, description_str=None):
    """
    Parse address components from location string based on source format.
    Returns dict with city, address, unit_number
    """
    if not location_str or pd.isna(location_str):
        return {"city": None, "address": None, "unit_number": None}
    
    location_str = str(location_str).strip()
    
    if source == "craigslist":
        return {"city": None, "address": None, "unit_number": None}
    
    elif source == "kijiji":
        return {"city": None, "address": None, "unit_number": None}
    
    elif source == "padmapper":
        # PadMapper parsing rules:
        # Use description field and find the segment containing street + city.
        if not location_str:
            return {"city": None, "address": None, "unit_number": None, "floor": None}
        
        description = str(location_str)  # location_str is actually description for padmapper
        desc_parts = [p.strip() for p in description.split("|") if p.strip()]
        address_part = None

        # Find the description segment that looks like an address with province/city
        for part in desc_parts:
            if re.search(r'\b(British Columbia|BC)\b', part, re.IGNORECASE):
                address_part = part
                break

        if not address_part and len(desc_parts) > 1:
            address_part = desc_parts[1]
        elif not address_part and desc_parts:
            address_part = desc_parts[-1]

        if address_part:
            comma_parts = [p.strip() for p in address_part.split(",") if p.strip()]
            if len(comma_parts) >= 2:
                first_part = comma_parts[0]
                address = first_part
                unit_number = None

                if property_type == "apartment" and "#" in first_part:
                    hash_parts = first_part.split("#", 1)
                    address = hash_parts[0].strip()
                    unit_number = hash_parts[1].strip() if len(hash_parts) > 1 else None

                address = re.sub(r"[^A-Za-z0-9\s]", "", address)
                address = " ".join(address.split())

                city_raw = comma_parts[1]
                city = city_raw.replace("Bc", "").replace("BC", "").strip()

                return {"city": city, "address": address, "unit_number": unit_number, "floor": None}

        return {"city": None, "address": None, "unit_number": None, "floor": None}
    
    elif source == "rew":
        # REW address parsing rules:
        # Split by comma
        parts = [p.strip() for p in location_str.split(",") if p.strip()]
        if parts:
            first_part = parts[0]
            words = first_part.split()
            if len(words) >= 2 and property_type == "apartment":
                unit_number = None
                address = first_part
                if "#" in first_part:
                    hash_parts = first_part.split("#", 1)
                    address = hash_parts[0].strip()
                    unit_number = hash_parts[1].strip() if len(hash_parts) > 1 else None
                # Also check if first two words are both numbers (e.g., "123 456 Main St")
                elif len(words) >= 2 and words[0].isdigit() and words[1].isdigit():
                    unit_number = words[0]
                    address = " ".join(words[1:])
                city = words[-1]
                address = re.sub(r"[^A-Za-z0-9\s]", "", address)
                address = " ".join(address.split())
                
                return {"city": city, "address": address, "unit_number": unit_number}
            if len(words) >= 2 and property_type != "apartment":
                city_raw = words[-1]
                address = " ".join(words[:-1])
                address = re.sub(r"[^A-Za-z0-9\s]", "", address)
                address = " ".join(address.split())
                
                return {"city": city_raw, "address": address, "unit_number": None}
        return {"city": None, "address": None, "unit_number": None}
    
    elif source == "trovit":
        # Trovit location like "Housein V3S 4N7, Surrey, British Columbia Province"
        # Normalize the property type prefix and parse the remainder
        normalized = re.sub(r'^[A-Za-z]+\s*in\s*', '', location_str, flags=re.IGNORECASE)
        js = parse_full_address(normalized, property_type)
        return {"city": js.get("city"), "address": None, "unit_number": None}
    
    elif source == "airbnb":
        # Airbnb has no address in raw data, only lat/lon
        return {"city": None, "address": None, "unit_number": None}
    
    else:
        return {"city": None, "address": None, "unit_number": None}

def parse_full_address(address_str, property_type=None):
    """
    Parse a full address string into components.
    Handles formats like: "123 Main St, Vancouver, BC V6B 1A1"
    """
    if not address_str:
        return {"city": None, "address": None, "unit_number": None}
    
    # Remove postal code pattern (Canadian: A1A 1A1)
    address_str = re.sub(r'\b[A-Z]\d[A-Z]\s+\d[A-Z]\d\b', '', address_str).strip()
    # Also remove condensed postal codes without space (A1A1A1 or similar)
    address_str = re.sub(r'\b[A-Z]\d[A-Z]\d[A-Z]\d\b', '', address_str).strip()
    # Also remove US postal codes (12345 or 12345-6789)
    address_str = re.sub(r'\b\d{5}(-\d{4})?\b', '', address_str).strip()
    
    parts = [p.strip() for p in address_str.split(",") if p.strip()]
    
    if len(parts) >= 2:
        # Last part is likely province; second-last is likely city
        last_part = parts[-1]
        province_match = bool(re.search(r'\b(British Columbia|BC)\b', last_part, re.IGNORECASE))
        if province_match and len(parts) >= 2:
            city = parts[-2]
            address_part = ", ".join(parts[:-2])
        else:
            city = last_part
            address_part = ", ".join(parts[:-1])
        
        # Validate city is not a postal code (Canadian: A1A 1A1 or XXX XXX)
        postal_code_pattern = r'^\s*[A-Za-z]\d[A-Za-z]\s*\d[A-Za-z]\d\s*$|^\s*\d{5}\s*$'
        if re.match(postal_code_pattern, city):
            city = None
        
        # Extract unit number and address
        unit_number = None
        address = address_part.strip() if address_part else None
        
        # For apartment property types, extract unit only from "#" notation
        if property_type and str(property_type).strip().lower() == "apartment" and address:
            hash_match = re.match(r'^(.+?)\s*#\s*(.+)$', address)
            if hash_match:
                address = hash_match.group(1).strip()
                unit_number = hash_match.group(2).strip()

        return {
            "city": city,
            "address": address,
            "unit_number": unit_number
        }
    else:
        # Fallback: treat whole thing as city
        return {"city": address_str, "address": None, "unit_number": None}

def add_address_components(df):
    """
    Add parsed address components to dataframe
    """
    if df.empty:
        return df
    
    # Apply parsing to each row
    def get_address_field(row):
        source = row.get("source")
        if source == "padmapper":
            return row.get("description")  # PadMapper uses description field
        else:
            return row.get("location") or row.get("address")  # Others use location or address
    
    parsed_components = df.apply(
        lambda row: parse_address_components(
            get_address_field(row),
            row.get("source"),
            row.get("property_type"),
            row.get("description")
        ),
        axis=1
    )
    
    # Extract components into separate columns
    df = df.copy()
    df["city"] = parsed_components.apply(lambda x: x["city"])
    df["address"] = parsed_components.apply(lambda x: x["address"])
    df["unit_number"] = parsed_components.apply(lambda x: x["unit_number"])
    
    return df

def unify_rows(row):
    # Source
    source_key = row.get("source", "")
    # URL
    url = row.get("url")
    # Price 
    price_val = pd.to_numeric(row.get("price"), errors="coerce")
    # Property Type
    property_type = row.get("property_type") 
    # Beds, Baths, Sqft - copy from REW data
    beds_val = None
    baths_val = None
    sqft_val = None
    
    if source_key == "rew":
        beds_val = pd.to_numeric(row.get("beds"), errors="coerce")
        baths_val = pd.to_numeric(row.get("baths"), errors="coerce")
        sqft_val = pd.to_numeric(row.get("size_sqft"), errors="coerce")
    
    # date posted
    raw_date = extract_date_posted(row)
    # last_updated
    last_updated_val = extract_last_updated(row)
    # Days on Market
    date_dt = pd.to_datetime(raw_date, errors="coerce")
    days_on_market = (
        (TODAY - date_dt.normalize()).days
        if pd.notnull(date_dt)
        else None
    )
    # Image URL
    img_val = _first_present_row_value(
        row,
        "pictures",
        "image_url",
        "image",
        "picture_url",
        "host_picture_url",
        "host_thumbnail_url",
    )
    primary_image = None
    if isinstance(img_val, str) and img_val.strip():

        if img_val.startswith("["):
            try:
                img_list = ast.literal_eval(img_val)
                primary_image = img_list[0] if img_list else None
            except:
                primary_image = img_val.split(",")[0].strip("[]'\" ")
        else:
            primary_image = img_val.split(",")[0].strip()

    return pd.Series({
        "source": source_key,
        "price": price_val,
        "property_type": property_type,
        "beds": beds_val,
        "bathrooms": baths_val,
        "sqft": sqft_val,
        "date_posted": date_dt.date() if pd.notnull(date_dt) else None,
        "last_updated": last_updated_val,
        "days_on_market": days_on_market,
        "primary_image": primary_image,
        "url": url,
        "manual_review": False
    })

    
# Core table
# ========================
def build_core_table(cl, kj, rew, tr, pm, abnb):

    # Standardize Monthly Price 
    cl = clean_craigslist_price(cl)
    kj = clean_standard_price(kj)
    rew = clean_standard_price(rew)
    tr = clean_multi_price(tr)
    pm = clean_multi_price(pm)
    abnb = clean_standard_price(abnb)

    # Extract Property type 
    cl = set_craigslist_type(cl)
    kj["property_type"] = kj.get("type") if "type" in kj.columns else None
    rew["property_type"] = rew.get("type") if "type" in rew.columns else None
    tr["property_type"] = tr["location"].astype(str).str.split("in").str[0] if "location" in tr.columns else None
    pm = set_padmapper_type(pm)
    abnb = set_airbnb_type(abnb)

    # Standardize Property type 
    cl = standardize_type(cl)
    kj = standardize_type(kj)
    rew = standardize_type(rew)
    tr = standardize_type(tr)
    pm = standardize_type(pm)
    abnb = standardize_type(abnb)

    # Unify Rows
    combined = pd.concat(
        [cl, kj, rew, tr, pm, abnb],
        ignore_index=True
    )
    core = combined.apply(unify_rows, axis=1)

    return core
    
# Location Table
# ========================
def build_location_table(dfs):

    rows = []

    for df in dfs:
        if df is None or df.empty:
            continue

        # Add parsed address components
        df = add_address_components(df)
        
        source = df["source"].iloc[0]

        for _, row in df.iterrows():

            url = (
                row.get("url")
                or row.get("source_url")
                or row.get("listing_url")
            )

            lat = row.get("latitude")
            lon = row.get("longitude")
            
            # Set Lon Lat 
            if source == "craigslist" and pd.notnull(row.get("gps_coordinate")):
                try:
                    coords = ast.literal_eval(str(row["gps_coordinate"]))
                    lat, lon = float(coords[0]), float(coords[1])
                except:
                    pass

            # Get Address Components (now parsed)
            city = row.get("city")
            address = row.get("address") 
            unit_number = row.get("unit_number")
            
            # Extract postal code for specific sources
            postal_code = None
            if source == "trovit":
                location_str = str(row.get("location", "")).strip()
                if location_str:
                    parts = [p.strip() for p in location_str.split(",") if p.strip()]
                    if len(parts) >= 2:
                        index_0 = parts[0]
                        words = index_0.split()
                        if len(words) > 1:
                            postal_code = " ".join(words[1:])
            elif source == "rew":
                address_str = str(row.get("address")).strip()
                if address_str:
                    parts = [p.strip() for p in address_str.split(",") if p.strip()]
                    if len(parts) >= 3:
                        # Last part is postal code
                        postal_code = parts[-1]
            
            city_text = None if pd.isna(city) else str(city).strip()
            address_text = None if pd.isna(address) else str(address).strip()
            unit_text = None if pd.isna(unit_number) else str(unit_number).strip()

            # Build full address for geocoding
            full_address = None
            if address_text and city_text:
                address_parts = [unit_text, address_text, city_text]
                full_address = ", ".join([part for part in address_parts if part])
            elif city_text:
                full_address = city_text
            else:
                # Fallback to original logic
                raw_address = None
                if source == "craigslist":
                    raw_address = row.get("region")
                elif source == "rew":
                    raw_address = row.get("address")
                elif source in ["kijiji", "trovit", "padmapper"]:
                    raw_address = row.get("location")
                elif source == "airbnb":
                    neighbourhood = str(row.get("neighbourhood_cleansed", "")).strip()
                    host_loc = str(row.get("host_location", "")).strip()
                    parts = [p for p in [neighbourhood, host_loc] if p]
                    raw_address = ", ".join(parts) if parts else None
                
                full_address = str(raw_address).strip() if raw_address else "Unknown"

            # Trovit cleanup (remove redundant first word)
            if source == "trovit" and full_address and not address:
                parts = full_address.split(maxsplit=1)
                full_address = parts[1] if len(parts) > 1 else full_address

            # Date 
            date_posted = extract_date_posted(row)
            last_updated = extract_last_updated(row)
            rows.append({
                "url": url,
                "date_posted": date_posted,
                "last_updated": last_updated,
                "source": row.get("source"),
                "city": city,
                "address": address,
                "unit_number": unit_number,
                "postal_code": postal_code,
                "latitude": lat,
                "longitude": lon,
                "full_address": full_address
            })

    df_master_location = pd.DataFrame(rows)
    df_master_location = df_master_location.drop_duplicates("url")

    return df_master_location

# Metadata Table
# ========================
def build_metadata_table(dfs):

    processed = []

    for df in dfs:

        if df is None or df.empty:
            continue
        
        temp = df.copy()
        temp["date_posted"] = temp.apply(extract_date_posted, axis=1)
        temp["last_updated"] = temp.apply(extract_last_updated, axis=1)
        if "title" in temp.columns:
            temp["title"] = temp["title"]
        elif "name" in temp.columns:
            temp["title"] = temp["name"]
        else:
            temp["title"] = None
        
        temp["source_file"] = temp["source"].map(SOURCE_FILE_HINTS)
        temp["raw_metadata"] = temp.apply(
            lambda row: {
                "source": row.get("source"),
                "title": row.get("title"),
                "description": row.get("description"),
                "url": row.get("url"),
                "source_file": row.get("source_file"),
                "scraper_name": row.get("source"),
                "original_row": _serialize_row(row),
            },
            axis=1,
        )

        cols = ["url", "raw_metadata", "last_updated", "date_posted"]
        temp = temp[cols]
        processed.append(temp)

    if not processed:
        return pd.DataFrame(columns=["url", "raw_metadata", "last_updated", "date_posted"])

    combined = pd.concat(processed, ignore_index=True)

    # Remove Craigslist QR prefix
    def _clean_raw_metadata(metadata):
        meta = dict(metadata)
        description = meta.get("description")
        if meta.get("source") == "craigslist" and isinstance(description, str):
            description = re.sub(r"(?i)^qr code link to this post\s*", "", description)
            meta["description"] = description
            original_row = meta.get("original_row", {})
            if isinstance(original_row, dict):
                original_row["description"] = description
                meta["original_row"] = original_row
        return meta

    combined["raw_metadata"] = combined["raw_metadata"].apply(_clean_raw_metadata)

    return combined
    
# AirBnB Table
# ========================
def build_airbnb_extra_table(df):

    def extract_metadata(row):

        verified_raw = row.get('host_identity_verified', 'f')
        is_verified = True if verified_raw == 't' else False

        superhost_raw = row.get('host_is_superhost', 'f')
        is_superhost = True if superhost_raw == 't' else False

        return pd.Series({
            "url": row.get('listing_url'),
            "date_posted": pd.to_datetime(row.get("start_date"), errors="coerce"),
            "last_updated": pd.to_datetime(row.get("end_date"), errors="coerce"),
            "is_verified": is_verified,
            "host_is_superhost": is_superhost,
            "review_score": row.get('review_scores_value'),
            "num_reviews": row.get('number_of_reviews')
        })

    abnb_only = df[df['source'] == 'airbnb'].copy()

    if abnb_only.empty:
        return pd.DataFrame(columns=[
            'url',
            'is_verified',
            'host_is_superhost',
            'review_score',
            'num_reviews'
        ])

    result = abnb_only.apply(extract_metadata, axis=1)

    return result
    
def merge_all_tables(keys, tables):

    if not tables:
        raise ValueError("No tables provided")

    cleaned = []

    for i, df in enumerate(tables):
        if not isinstance(df, pd.DataFrame):
            raise TypeError(f"Table {i} is not a DataFrame, got {type(df)}")
        if df.empty:
            continue
            
        df = df.copy()
        # Ensure keys exist
        for k in keys:
            if k not in df.columns:
                raise ValueError(f"Table {i} missing key: {k}")
        # Drop duplicates to prevent explosion
        df = df.drop_duplicates(keys)
        cleaned.append(df)
    
    if not cleaned:
        raise ValueError("No valid tables after cleaning")
        
    merged = cleaned[0]
    for i, df in enumerate(cleaned[1:], start=1):
        # Drop overlapping columns except keys
        overlap = [c for c in df.columns if c in merged.columns and c not in keys]
        if overlap:
            print(f"Dropping overlap from table {i}: {overlap}")
            df = df.drop(columns=overlap)
        merged = pd.merge(merged, df, on=keys, how="left")
    
    return merged
   
# Enforce Schema
# ===========================
def enforce_schema(df, cols):

    # add missing columns
    for col in cols:
        if col not in df.columns:
            df[col] = None
    # reorder
    df = df[cols]

    return df
