"""
ClinicFlow — Message Generators.
Helper functions for formatting data before sending to Gemini.
"""

from datetime import datetime
import structlog

logger = structlog.get_logger(__name__)


def format_services_for_prompt(services: list[dict]) -> str:
    """Format services list for Gemini prompt consumption."""
    lines = []
    for i, svc in enumerate(services, 1):
        price = svc.get("price", 0)
        duration = svc.get("duration_minutes", 0)
        lines.append(f"{i}. {svc['name']} — ₹{price} ({duration} min)")
    return "\n".join(lines)


def format_slots_for_prompt(slots: list[dict]) -> str:
    """Format available slots for Gemini prompt consumption."""
    lines = []
    for i, slot in enumerate(slots, 1):
        date_str = slot.get("date", "")
        time_str = slot.get("time", "")
        nurse = slot.get("nurse_name", "Any Nurse")

        # Try to format date nicely
        try:
            dt = datetime.strptime(str(date_str), "%Y-%m-%d")
            nice_date = dt.strftime("%a, %d %b")  # e.g. "Mon, 12 May"
        except (ValueError, TypeError):
            nice_date = str(date_str)

        # Format time nicely (24h → 12h)
        try:
            # Handle HH:MM:SS or HH:MM
            time_parts = str(time_str).split(":")
            hour = int(time_parts[0])
            minute = time_parts[1]
            period = "AM" if hour < 12 else "PM"
            display_hour = hour if hour <= 12 else hour - 12
            if display_hour == 0:
                display_hour = 12
            nice_time = f"{display_hour}:{minute} {period}"
        except (ValueError, IndexError, TypeError):
            nice_time = str(time_str)

        lines.append(f"{i}. {nice_date} at {nice_time} — Nurse: {nurse}")
    return "\n".join(lines)


def format_bookings_for_prompt(bookings: list[dict]) -> str:
    """Format upcoming bookings for Gemini prompt."""
    lines = []
    for i, booking in enumerate(bookings, 1):
        date_str = booking.get("slot_date", "")
        time_str = booking.get("slot_time", "")
        services = ", ".join(booking.get("service_names", ["Appointment"]))
        status = booking.get("status", "confirmed")

        try:
            dt = datetime.strptime(str(date_str), "%Y-%m-%d")
            nice_date = dt.strftime("%a, %d %b %Y")
        except (ValueError, TypeError):
            nice_date = str(date_str)

        apt_id = booking.get("id", "")
        lines.append(
            f"{i}. appointment_id={apt_id} | {nice_date} at {time_str} — {services} (Status: {status})"
        )
    return "\n".join(lines)


def parse_date(text: str) -> str | None:
    """
    Parse natural language date input to ISO format.
    Handles: "15 March 1995", "15/03/1995", "1995-03-15", "March 15, 1995"
    Returns: "1995-03-15" or None on failure.
    """
    formats = [
        "%d %B %Y",      # 15 March 1995
        "%d %b %Y",      # 15 Mar 1995
        "%d/%m/%Y",      # 15/03/1995
        "%d-%m-%Y",      # 15-03-1995
        "%Y-%m-%d",      # 1995-03-15
        "%B %d, %Y",     # March 15, 1995
        "%b %d, %Y",     # Mar 15, 1995
        "%d %B",         # 15 March (assume current year)
        "%d %b",         # 15 Mar (assume current year)
    ]

    text = text.strip()

    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            # If no year was parsed (year defaults to 1900), use a reasonable year
            if dt.year == 1900:
                # For DOB, this doesn't make sense without a year
                continue
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue

    logger.warning("date_parse_failed", input=text)
    return None
