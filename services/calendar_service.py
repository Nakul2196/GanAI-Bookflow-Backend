"""
ClinicFlow — Google Calendar Service.
Creates/deletes events using service account auth.
Provides real-time availability from Google Calendar free/busy API.
NEVER lets Calendar failure fail a booking — all methods are wrapped in try/except.
"""

import asyncio
from datetime import datetime, timedelta, time as dt_time, date as dt_date
from google.oauth2 import service_account
from googleapiclient.discovery import build
from config import settings
import structlog
import pytz

logger = structlog.get_logger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar"]

# Business hours config (can be moved to DB/config later)
BUSINESS_START = dt_time(10, 0)   # 10:00 AM
BUSINESS_END = dt_time(19, 0)     # 7:00 PM
LUNCH_START = dt_time(13, 0)      # 1:00 PM
LUNCH_END = dt_time(14, 0)        # 2:00 PM
SLOT_DURATION_MINUTES = 30        # Default slot granularity
from config import settings
TIMEZONE = settings.timezone


def get_calendar_service():
    """Build the Google Calendar API client using service account credentials."""
    credentials = service_account.Credentials.from_service_account_file(
        settings.google_service_account_key_path,
        scopes=SCOPES
    )
    return build("calendar", "v3", credentials=credentials)


async def get_available_slots(
    target_date: str,
    calendar_id: str | None = None,
    slot_duration: int = SLOT_DURATION_MINUTES,
) -> list[dict]:
    """
    Get real available time slots for a date by querying Google Calendar free/busy.
    
    Returns list of dicts: [{"slot_time": "10:00", "slot_date": "2026-05-18"}, ...]
    Skips busy periods and lunch break. Only returns future slots for today.
    """
    try:
        cal_id = calendar_id or settings.google_calendar_id
        tz = pytz.timezone(TIMEZONE)

        # Parse target date
        date_obj = datetime.strptime(target_date, "%Y-%m-%d").date()

        # Don't return slots for past dates
        now = datetime.now(tz)
        if date_obj < now.date():
            return []

        # Build time range for the full day
        day_start = tz.localize(datetime.combine(date_obj, BUSINESS_START))
        day_end = tz.localize(datetime.combine(date_obj, BUSINESS_END))

        # Query Google Calendar free/busy (blocking call → run in thread)
        body = {
            "timeMin": day_start.isoformat(),
            "timeMax": day_end.isoformat(),
            "timeZone": TIMEZONE,
            "items": [{"id": cal_id}],
        }

        def _query_freebusy():
            svc = get_calendar_service()
            return svc.freebusy().query(body=body).execute()

        freebusy = await asyncio.to_thread(_query_freebusy)
        busy_periods = freebusy.get("calendars", {}).get(cal_id, {}).get("busy", [])

        # Parse busy periods into datetime ranges
        busy_ranges = []
        for period in busy_periods:
            busy_start = datetime.fromisoformat(period["start"].replace("Z", "+00:00")).astimezone(tz)
            busy_end = datetime.fromisoformat(period["end"].replace("Z", "+00:00")).astimezone(tz)
            busy_ranges.append((busy_start, busy_end))

        # Generate all possible slots within business hours
        slots = []
        current = day_start
        while current + timedelta(minutes=slot_duration) <= day_end:
            slot_end = current + timedelta(minutes=slot_duration)

            # Skip lunch break
            slot_time_only = current.time()
            if LUNCH_START <= slot_time_only < LUNCH_END:
                current = tz.localize(datetime.combine(date_obj, LUNCH_END))
                continue

            # Skip past slots for today
            if date_obj == now.date() and current <= now:
                current += timedelta(minutes=slot_duration)
                continue

            # Check if slot overlaps with any busy period
            is_busy = False
            for busy_start, busy_end in busy_ranges:
                if current < busy_end and slot_end > busy_start:
                    is_busy = True
                    break

            if not is_busy:
                slots.append({
                    "slot_time": current.strftime("%H:%M"),
                    "slot_date": target_date,
                })

            current += timedelta(minutes=slot_duration)

        logger.info(
            "calendar_slots_fetched",
            date=target_date,
            total=len(slots),
            busy_periods=len(busy_ranges),
        )
        return slots

    except Exception as e:
        logger.error("calendar_get_slots_failed", error=str(e), date=target_date)
        return []


async def check_slot_available(
    target_date: str,
    target_time: str,
    duration_minutes: int = 30,
    calendar_id: str | None = None,
) -> bool:
    """
    Verify a specific time slot is still free on Google Calendar.
    Used as a race-condition check right before booking.
    """
    try:
        cal_id = calendar_id or settings.google_calendar_id
        tz = pytz.timezone(TIMEZONE)

        # Build slot start/end
        slot_start = tz.localize(
            datetime.strptime(f"{target_date}T{target_time}", "%Y-%m-%dT%H:%M")
        )
        slot_end = slot_start + timedelta(minutes=duration_minutes)

        body = {
            "timeMin": slot_start.isoformat(),
            "timeMax": slot_end.isoformat(),
            "timeZone": TIMEZONE,
            "items": [{"id": cal_id}],
        }

        def _check():
            svc = get_calendar_service()
            return svc.freebusy().query(body=body).execute()

        freebusy = await asyncio.to_thread(_check)
        busy = freebusy.get("calendars", {}).get(cal_id, {}).get("busy", [])

        is_free = len(busy) == 0
        logger.info(
            "slot_availability_check",
            date=target_date,
            time=target_time,
            is_free=is_free,
        )
        return is_free

    except Exception as e:
        logger.error("slot_check_failed", error=str(e))
        return False


async def create_calendar_event(appointment: dict, customer: dict, clinic: dict) -> str | None:
    """
    Creates a Google Calendar event for a confirmed appointment.
    Returns event ID on success, None on failure.
    NEVER raises — wrap everything in try/except.

    Event format:
        Title: "💈 [Service Names] — [Customer Name]"
        Start: slot_date + slot_time in clinic timezone
        End: start + duration_minutes
        Color: 2 (green/sage)
        Reminders: email 24h, popup 60min
    """
    try:
        service = get_calendar_service()
        service_names = ", ".join(appointment.get("service_names", ["Appointment"]))
        title = f"💈 {service_names} — {customer['name']}"

        # Build start/end datetimes
        slot_date = str(appointment["slot_date"])
        slot_time = str(appointment["slot_time"])

        # Handle time formats with or without seconds
        if len(slot_time.split(":")) == 2:
            slot_time = f"{slot_time}:00"

        start_str = f"{slot_date}T{slot_time}"
        start_dt = datetime.fromisoformat(start_str)
        end_dt = start_dt + timedelta(minutes=int(appointment.get("duration_minutes", 30)))

        timezone = clinic.get("timezone", settings.timezone)

        event = {
            "summary": title,
            "location": clinic.get("address", ""),
            "description": (
                f"👤 Customer: {customer['name']}\n"
                f"📱 Phone: {customer['phone']}\n"
                f"✂️ Services: {service_names}\n"
                f"💰 Total: ₹{appointment.get('total_price', 0)}\n"
                f"📅 Booked via: {appointment.get('booked_via', 'web').title()}\n"
                f"🕐 Booked at: {appointment.get('created_at', 'N/A')}"
            ),
            "start": {
                "dateTime": start_dt.isoformat(),
                "timeZone": timezone,
            },
            "end": {
                "dateTime": end_dt.isoformat(),
                "timeZone": timezone,
            },
            "colorId": "2",
            "reminders": {
                "useDefault": False,
                "overrides": [
                    {"method": "email", "minutes": 24 * 60},
                    {"method": "popup", "minutes": 60},
                ],
            },
        }

        cal_id_insert = clinic.get("google_calendar_id", settings.google_calendar_id)

        def _insert():
            svc = get_calendar_service()
            return svc.events().insert(calendarId=cal_id_insert, body=event).execute()

        result = await asyncio.to_thread(_insert)

        event_id = result.get("id")
        logger.info("calendar_event_created", event_id=event_id, customer=customer["name"])
        return event_id

    except Exception as e:
        logger.error(
            "calendar_event_failed",
            error=str(e),
            appointment_id=appointment.get("id"),
            customer=customer.get("name"),
        )
        return None  # ← NEVER raise. Booking continues without calendar.


async def update_calendar_event(
    event_id: str,
    appointment: dict,
    customer: dict,
    clinic: dict,
    calendar_id: str | None = None,
) -> bool:
    """Update existing calendar event on reschedule. Never raises."""
    try:
        service = get_calendar_service()
        cal_id = calendar_id or clinic.get("google_calendar_id") or settings.google_calendar_id
        service_names = ", ".join(appointment.get("service_names", ["Appointment"]))
        title = f"💈 {service_names} — {customer['name']}"

        slot_date = str(appointment["slot_date"])
        slot_time = str(appointment["slot_time"])
        if len(slot_time.split(":")) == 2:
            slot_time = f"{slot_time}:00"

        start_dt = datetime.fromisoformat(f"{slot_date}T{slot_time}")
        end_dt = start_dt + timedelta(minutes=int(appointment.get("duration_minutes", 30)))
        timezone = clinic.get("timezone", settings.timezone)

        body = {
            "summary": title,
            "location": clinic.get("address", ""),
            "description": (
                f"👤 {customer['name']} | 📱 {customer['phone']}\n"
                f"✂️ {service_names} | ₹{appointment.get('total_price', 0)}\n"
                f"📅 WhatsApp"
            ),
            "start": {"dateTime": start_dt.isoformat(), "timeZone": timezone},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": timezone},
        }
        def _patch():
            svc = get_calendar_service()
            svc.events().patch(calendarId=cal_id, eventId=event_id, body=body).execute()

        await asyncio.to_thread(_patch)
        logger.info("calendar_event_updated", event_id=event_id)
        return True
    except Exception as e:
        logger.error("calendar_update_failed", error=str(e), event_id=event_id)
        return False


async def delete_calendar_event(event_id: str, calendar_id: str = None) -> bool:
    """
    Delete a calendar event on cancellation.
    Returns True on success, False on failure. NEVER raises.
    """
    try:
        cal_id = calendar_id or settings.google_calendar_id

        def _delete():
            svc = get_calendar_service()
            svc.events().delete(calendarId=cal_id, eventId=event_id).execute()

        await asyncio.to_thread(_delete)
        logger.info("calendar_event_deleted", event_id=event_id)
        return True
    except Exception as e:
        logger.error("calendar_delete_failed", error=str(e), event_id=event_id)
        return False
