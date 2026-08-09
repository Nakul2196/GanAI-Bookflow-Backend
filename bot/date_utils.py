"""Shared date parsing for booking flows (handlers + LLM tools)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, date as date_cls
from zoneinfo import ZoneInfo

from config import settings
import structlog

logger = structlog.get_logger(__name__)


def _tz_today() -> date_cls:
    return datetime.now(ZoneInfo(settings.timezone)).date()


def parse_booking_date(text: str) -> str | None:
    """Parse natural language date → YYYY-MM-DD. Returns None if unclear."""
    t = text.strip().lower()
    tz = ZoneInfo(settings.timezone)
    today = datetime.now(tz).date()

    m = re.search(r"(\d{4}-\d{2}-\d{2})", t)
    if m:
        return m.group(1)

    if re.search(r"\btoday\b|\bnow\b|\btonight\b", t):
        return today.strftime("%Y-%m-%d")
    if re.search(r"\btomorrow\b|\btmrw?\b|\bnext day\b", t):
        return (today + timedelta(days=1)).strftime("%Y-%m-%d")
    if re.search(r"day after tomorrow|day after tmr", t):
        return (today + timedelta(days=2)).strftime("%Y-%m-%d")

    day_names = [
        "monday", "tuesday", "wednesday", "thursday",
        "friday", "saturday", "sunday",
    ]
    for i, d in enumerate(day_names):
        if d in t or d[:3] in t:
            ahead = (i - today.weekday()) % 7 or 7
            return (today + timedelta(days=ahead)).strftime("%Y-%m-%d")

    months = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    m = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",
        t,
    )
    if not m:
        m2 = re.search(
            r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+(\d{1,2})",
            t,
        )
        if m2:
            month_num = months.get(m2.group(1)[:3])
            day_num = int(m2.group(2))
        else:
            month_num = day_num = None
    else:
        day_num = int(m.group(1))
        month_num = months.get(m.group(2)[:3])

    if month_num and day_num:
        try:
            target = date_cls(today.year, month_num, day_num)
            if target < today:
                target = date_cls(today.year + 1, month_num, day_num)
            return target.strftime("%Y-%m-%d")
        except ValueError:
            pass

    return None


def resolve_booking_date(raw: str) -> str | None:
    """
    Resolve a booking date from natural language or YYYY-MM-DD.
    Corrects past/hallucinated dates (e.g. 2023-10-13) to tomorrow.
    """
    raw = (raw or "").strip()
    today = _tz_today()
    tomorrow = (today + timedelta(days=1)).isoformat()

    if not raw:
        return tomorrow

    parsed = parse_booking_date(raw)
    if parsed:
        try:
            if date_cls.fromisoformat(parsed) < today:
                logger.warning("booking_date_corrected", original=raw, corrected=tomorrow)
                return tomorrow
        except ValueError:
            return None
        return parsed

    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        try:
            d = date_cls.fromisoformat(raw)
        except ValueError:
            return None
        if d < today:
            logger.warning("booking_date_corrected", original=raw, corrected=tomorrow)
            return tomorrow
        return raw

    return None
