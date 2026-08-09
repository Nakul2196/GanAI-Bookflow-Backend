"""
ClinicFlow — Time Slot Repository.
Available appointment slots with nurse info.
"""

from datetime import date, timedelta, datetime
from zoneinfo import ZoneInfo
from supabase import create_client, Client
from config import settings
import structlog

logger = structlog.get_logger(__name__)

supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)
from config import settings
IST = ZoneInfo(settings.timezone)

def is_slot_in_past(slot_date: str, slot_time: str) -> bool:
    """
    Returns True if slot is in the past OR within next 30 minutes.
    30-minute buffer: customer needs time to travel to clinic.
    """
    try:
        now_ist = datetime.now(IST)
        # Handle cases where slot_time might be HH:MM or HH:MM:SS
        time_str = str(slot_time)
        if len(time_str) == 5:
            time_str += ":00"
        slot_dt = datetime.strptime(f"{slot_date} {time_str}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
        buffer_time = now_ist + timedelta(minutes=30)
        return slot_dt <= buffer_time
    except Exception as e:
        logger.error("is_slot_in_past_error", error=str(e), date=slot_date, time=slot_time)
        return True # fail safe


async def get_available_on_date(clinic_id: str, slot_date: str, nurse_id: str = None) -> list[dict]:
    """
    Get all available slots for a specific date.
    Returns list of dicts with: id, slot_date, slot_time, nurse_name, nurse_id
    """
    try:
        now_ist = datetime.now(IST)
        today_date = now_ist.date().isoformat()
        if slot_date < today_date:
            return []

        query = (
            supabase.table("time_slots")
            .select("id, slot_date, slot_time, nurse_id, nurses(name)")
            .eq("clinic_id", clinic_id)
            .eq("slot_date", slot_date)
            .eq("is_booked", False)
        )

        if nurse_id:
            query = query.eq("nurse_id", nurse_id)

        result = query.order("slot_time").execute()

        slots = []
        for row in result.data:
            nurse_name = "Any Nurse"
            if row.get("nurses") and isinstance(row["nurses"], dict):
                nurse_name = row["nurses"].get("name", "Any Nurse")

            if is_slot_in_past(row["slot_date"], row["slot_time"]):
                continue

            slots.append({
                "id": row["id"],
                "slot_date": row["slot_date"],
                "slot_time": row["slot_time"][:5], # Format as HH:MM
                "nurse_id": row["nurse_id"],
                "nurse_name": nurse_name,
            })

        return slots
    except Exception as e:
        logger.error("slots_get_on_date_failed", error=str(e), clinic_id=clinic_id, date=slot_date)
        return []


async def get_next_available(clinic_id: str, days_ahead: int = 3, limit: int = 6) -> list[dict]:
    """
    Get next available (unbooked) slots with nurse name.
    Looks ahead `days_ahead` days from today, returns up to `limit` slots.
    Returns list of dicts with: id, date, time, nurse_name, nurse_id
    """
    try:
        now_ist = datetime.now(IST)
        today = now_ist.date()
        end_date = today + timedelta(days=days_ahead)
        now_time = now_ist.strftime("%H:%M:%S")

        result = (
            supabase.table("time_slots")
            .select("id, slot_date, slot_time, nurse_id, nurses(name)")
            .eq("clinic_id", clinic_id)
            .eq("is_booked", False)
            .gte("slot_date", today.isoformat())
            .lte("slot_date", end_date.isoformat())
            .order("slot_date")
            .order("slot_time")
            .limit(limit * 2)
            .execute()
        )

        slots = []
        for row in result.data:
            if is_slot_in_past(row["slot_date"], row["slot_time"]):
                continue

            nurse_name = "Any Nurse"
            if row.get("nurses") and isinstance(row["nurses"], dict):
                nurse_name = row["nurses"].get("name", "Any Nurse")

            slots.append({
                "id": row["id"],
                "date": row["slot_date"],
                "time": row["slot_time"],
                "nurse_id": row["nurse_id"],
                "nurse_name": nurse_name,
            })
            if len(slots) >= limit:
                break

        logger.info("available_slots_fetched", count=len(slots), clinic_id=clinic_id)
        return slots
    except Exception as e:
        logger.error("slots_get_available_failed", error=str(e), clinic_id=clinic_id)
        return []


async def get_by_id(slot_id: str) -> dict | None:
    """Get a single slot by ID (for re-verification before booking)."""
    try:
        result = (
            supabase.table("time_slots")
            .select("*")
            .eq("id", slot_id)
            .single()
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("slot_get_by_id_failed", error=str(e), slot_id=slot_id)
        return None


async def mark_booked(slot_id: str, appointment_id: str) -> bool:
    """Mark a time slot as booked with the appointment ID. Returns True if successful."""
    try:
        result = supabase.table("time_slots").update({
            "is_booked": True,
            "appointment_id": appointment_id,
        }).eq("id", slot_id).eq("is_booked", False).execute()

        if len(result.data) > 0:
            logger.info("slot_marked_booked", slot_id=slot_id, appointment_id=appointment_id)
            return True
        return False
    except Exception as e:
        logger.error("slot_mark_booked_failed", error=str(e), slot_id=slot_id)
        return False
