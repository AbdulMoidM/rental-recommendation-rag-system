import pandas as pd
import numpy as np
import re


# ==========================================================
# MAIN FEATURE EXTRACTION
# ==========================================================
def extract_regex_features(master_df):

    df = master_df.copy()

    expected_columns = [
        "description",
        "beds",
        "bathrooms",
        "sqft",
        "floor",
        "is_furnished",
        "utilities_inc",
        "has_parking",
        "has_laundry",
        "pets_policy",
        "female_only",
        "senior_only",
        "income_restricted",
    ]
    for col in expected_columns:
        if col not in df.columns:
            df[col] = None

    # ---------------- CLEAN TEXT ----------------
    blob = df["description"].fillna("").astype(str).str.lower()
    blob_clean = blob.str.replace(",", "", regex=False)

    # normalize words → numbers
    word_to_num = {
        "one": "1", "two": "2", "three": "3",
        "four": "4", "five": "5"
    }

    for w, n in word_to_num.items():
        blob = blob.str.replace(fr"\b{w}\b", n, regex=True)

    # ==========================================================
    # BEDS
    # ==========================================================
    beds_regex = r'\b(\d+(?:\.\d+)?)\s*[- ]?(bed(?:room)?s?|bdrm|bd|br)\b'
    beds_extracted = blob.str.extract(beds_regex)[0].astype(float)

    key_bed_regex = r'\bbed(?:room)?s?\s*[:\-]?\s*(\d+(?:\.\d+)?)\b'
    beds_key = blob.str.extract(key_bed_regex)[0].astype(float)

    combo_bed = blob.str.extract(
        r'(\d+)\s*(?:bd|br)\s*/\s*(\d+)\s*(?:ba|bath)'
    )[0].astype(float)

    invalid_context = blob.str.contains(
        r'queen bed|king bed|double bed|single bed',
        na=False
    )
    beds_extracted = beds_extracted.mask(invalid_context)

    studio_mask = blob.str.contains(r'\bstudio\b|\bbachelor\b', na=False)
    den_match = blob.str.extract(r'(\d+)\s*\+\s*den')[0].astype(float)

    df["beds"] = (
        df["beds"]
        .fillna(beds_key)
        .fillna(combo_bed)
        .fillna(beds_extracted)
        .fillna(den_match)
    )

    df.loc[studio_mask, "beds"] = 0

    # ==========================================================
    # BATHROOMS
    # ==========================================================
    bath_regex = r'\b(\d+(?:\.\d+)?)\s*[- ]?(bath(?:room)?s?|ba)\b'
    bath_extracted = blob.str.extract(bath_regex)[0].astype(float)

    key_bath_regex = r'\bbath(?:room)?s?\s*[:\-]?\s*(\d+(?:\.\d+)?)\b'
    bath_key = blob.str.extract(key_bath_regex)[0].astype(float)

    combo_bath = blob.str.extract(
        r'(\d+)\s*(?:bd|br)\s*/\s*(\d+)\s*(?:ba|bath)'
    )[1].astype(float)

    df["bathrooms"] = (
        df["bathrooms"]
        .fillna(bath_key)
        .fillna(combo_bath)
        .fillna(bath_extracted)
    )

    # ==========================================================
    # SQFT
    # ==========================================================
    sqft_regex = r'\b(\d{3,5})\b\s*(sq\.?\s*ft|sqft|sf|square\s*feet)'
    sqft_extracted = blob_clean.str.extract(sqft_regex)[0].astype(float)

    df["sqft"] = df["sqft"].fillna(sqft_extracted)

    # ==========================================================
    # FLOOR
    # ==========================================================
    basement_mask = blob.str.contains(r'\bbasement\b', na=False)
    ground_mask = blob.str.contains(r'ground floor|main floor', na=False)

    floor_regex = r'\b(\d+)(?:st|nd|rd|th)?\s*floor\b|\bfloor\s*(\d+)\b'
    floor_extracted = blob.str.extract(floor_regex)

    floor_num = (
        floor_extracted[0]
        .fillna(floor_extracted[1])
        .astype(float)
    )

    df["floor"] = df["floor"].fillna(floor_num)

    df.loc[basement_mask | ground_mask, "floor"] = 0

    # ==========================================================
    # FURNISHED
    # ==========================================================
    furnished = np.select(
        [
            blob.str.contains(r'\bunfurnished\b|not furnished', na=False),
            blob.str.contains(r'\bfurnished\b|fully furnished|turnkey', na=False)
        ],
        [False, True],
        default=None
    )

    df["is_furnished"] = df["is_furnished"].where(
        df["is_furnished"].notna(), furnished
    )

    # ==========================================================
    # UTILITIES
    # ==========================================================
    utilities = np.select(
        [
            blob.str.contains(r'no utilities included', na=False),
            blob.str.contains(
                r'utilities included|all[- ]inclusive|hydro included|heat included|water included|electricity included',
                na=False
            )
        ],
        [False, True],
        default=None
    )

    df["utilities_inc"] = df["utilities_inc"].where(
        df["utilities_inc"].notna(), utilities
    )

    # ==========================================================
    # PARKING
    # ==========================================================
    parking = np.select(
        [
            blob.str.contains(r'no parking', na=False),
            blob.str.contains(r'parking|garage|carport', na=False)
        ],
        [False, True],
        default=None
    )

    df["has_parking"] = df["has_parking"].where(
        df["has_parking"].notna(), parking
    )

    # ==========================================================
    # LAUNDRY
    # ==========================================================
    laundry = np.select(
        [
            blob.str.contains(r'in[- ]suite|in[- ]unit|ensuite|washer', na=False),
            blob.str.contains(r'shared|coin|building laundry', na=False)
        ],
        ["In-Suite", "In-Building"],
        default=None
    )

    df["has_laundry"] = df["has_laundry"].where(
        df["has_laundry"].notna(), laundry
    )

    # ==========================================================
    # PETS
    # ==========================================================
    pets = np.select(
        [
            blob.str.contains(r'no pets|no dogs|no cats', na=False),
            blob.str.contains(r'cats.*ok|cats allowed', na=False),
            blob.str.contains(r'dogs.*ok|dogs allowed', na=False),
            blob.str.contains(r'pets allowed|pet friendly', na=False)
        ],
        ["No Pets", "Cats Only", "Dogs Only", "Pets Allowed"],
        default=None
    )

    df["pets_policy"] = df["pets_policy"].where(
        df["pets_policy"].notna(), pets
    )

    # ==========================================================
    # RESTRICTIONS
    # ==========================================================
    female_only = blob.str.contains(
        r"\bfemale only\b|\bwomen only\b|\bladies only\b|\bfemale students only\b",
        na=False,
    )
    senior_only = blob.str.contains(
        r"\bsenior(?:s)? only\b|\b55\+\b|\bretirement living\b|\bolder adult\b",
        na=False,
    )
    income_restricted = blob.str.contains(
        r"\bincome restricted\b|\blow income\b|\bsubsidized housing\b|\bbelow market\b|\bbchousing\b",
        na=False,
    )

    df["female_only"] = df["female_only"].where(df["female_only"].notna(), female_only.where(female_only, None))
    df["senior_only"] = df["senior_only"].where(df["senior_only"].notna(), senior_only.where(senior_only, None))
    df["income_restricted"] = df["income_restricted"].where(
        df["income_restricted"].notna(),
        income_restricted.where(income_restricted, None),
    )

    return df


# ==========================================================
# EXPAND MULTI-BEDROOM LISTINGS
# ==========================================================
def expand_bedroom_ranges(df):

    rows = []

    for _, row in df.iterrows():
        desc = str(row.get("description", "")).lower()

        match = re.search(
            r'((\d+\s*,\s*)*\d+\s*(?:or\s*)?\d+|\d+\s*-\s*\d+)\s*bed(?:room)?',
            desc
        )

        if match:
            text = match.group(1)

            if "-" in text:
                start, end = map(int, re.findall(r'\d+', text))
                nums = list(range(start, end + 1))
            else:
                nums = sorted(set(int(n) for n in re.findall(r'\d+', text)))

            for n in nums:
                new_row = row.copy()
                new_row["beds"] = n
                rows.append(new_row)
        else:
            rows.append(row)

    return pd.DataFrame(rows).reset_index(drop=True)
