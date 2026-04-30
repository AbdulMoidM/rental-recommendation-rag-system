import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def clean_text(text: str) -> str:
    """Normalize whitespace and strip leading/trailing spaces."""
    if not text:
        return ""
    return " ".join(str(text).split()).strip()


def parse_relative_date(text: str, timezone: str = "America/Vancouver") -> str:
    """
    Convert relative timestamps such as "9 days ago" into YYYY-MM-DD.

    The parsing is intentionally strict so values like "2 months ago" do not
    accidentally match the "h" in "month" and get treated as hours.
    """
    now = datetime.now(ZoneInfo(timezone))

    if not text:
        return now.strftime("%Y-%m-%d")

    normalized = clean_text(text).lower()
    if normalized in {"no date", "today", "just now"}:
        return now.strftime("%Y-%m-%d")
    if "yesterday" in normalized:
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")

    patterns = [
        (r"\b\d+\s*(?:minutes?|mins?|min)\b", timedelta()),
        (r"\b\d+\s*(?:hours?|hrs?|hr)\b", timedelta()),
        (r"\b(\d+)\s*(?:days?|d)\b", "days"),
        (r"\b(\d+)\s*(?:weeks?|wks?|wk)\b", "weeks"),
        (r"\b(\d+)\s*(?:months?|mos?|mo)\b", "months"),
    ]

    for pattern, unit in patterns:
        match = re.search(pattern, normalized)
        if not match:
            continue
        if isinstance(unit, timedelta):
            return now.strftime("%Y-%m-%d")

        value = int(match.group(1))
        if unit == "days":
            delta = timedelta(days=value)
        elif unit == "weeks":
            delta = timedelta(weeks=value)
        else:
            delta = timedelta(days=value * 30)
        return (now - delta).strftime("%Y-%m-%d")

    return now.strftime("%Y-%m-%d")
