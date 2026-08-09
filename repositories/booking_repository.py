"""
ClinicFlow — Booking (Appointment) Repository.
All appointment database operations via Supabase.
"""

from datetime import date, datetime, timedelta
from supabase import create_client, Client
from config import settings
import structlog

logger = structlog.get_logger(__name__)

supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)


async def create(data: dict) -> dict:
    """Create a new appointment record."""
    try:
        result = (
            supabase.table("appointments")
            .insert(data)
            .execute()
        )
        logger.info("appointment_created", appointment_id=result.data[0]["id"])
        return result.data[0]
    except Exception as e:
        logger.error("appointment_create_failed", error=str(e))
        raise


async def get_by_id(appointment_id: str, customer_id: str | None = None) -> dict | None:
    try:
        query = supabase.table("appointments").select("*").eq("id", appointment_id)
        if customer_id:
            query = query.eq("customer_id", customer_id)
        result = query.single().execute()
        return result.data
    except Exception as e:
        logger.error("appointment_get_by_id_failed", error=str(e), appointment_id=appointment_id)
        return None


async def get_upcoming(customer_id: str) -> list[dict]:
    """Get future confirmed appointments for a customer."""
    try:
        from zoneinfo import ZoneInfo
        IST = ZoneInfo(settings.timezone if hasattr(settings, 'timezone') else "Asia/Kolkata")
        now_ist = datetime.now(IST)
        today = now_ist.date().isoformat()
        now_time = now_ist.strftime("%H:%M:%S")
        
        result = (
            supabase.table("appointments")
            .select("*")
            .eq("customer_id", customer_id)
            .eq("status", "confirmed")
            .gte("slot_date", today)
            .order("slot_date")
            .order("slot_time")
            .execute()
        )
        
        filtered = []
        for row in result.data:
            if row["slot_date"] == today and str(row["slot_time"]) < now_time:
                continue
            filtered.append(row)
            
        return filtered
    except Exception as e:
        logger.error("appointments_get_upcoming_failed", error=str(e), customer_id=customer_id)
        return []


async def get_unreminded_24h(target_date: date) -> list[dict]:
    """
    Get appointments for target_date that haven't received 24h reminder.
    status=confirmed AND reminder_24h_sent=false AND slot_date=target_date
    """
    try:
        result = (
            supabase.table("appointments")
            .select("*")
            .eq("slot_date", target_date.isoformat())
            .eq("status", "confirmed")
            .eq("reminder_24h_sent", False)
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("unreminded_24h_query_failed", error=str(e))
        return []


async def get_unreminded_1h(now: datetime) -> list[dict]:
    """
    Get appointments happening in ~60 minutes that haven't received 1h reminder.
    slot_date=today AND slot_time BETWEEN now+50min AND now+70min AND reminder_1h_sent=false
    """
    try:
        today = now.date().isoformat()
        window_start = (now + timedelta(minutes=50)).strftime("%H:%M:%S")
        window_end = (now + timedelta(minutes=70)).strftime("%H:%M:%S")

        result = (
            supabase.table("appointments")
            .select("*")
            .eq("slot_date", today)
            .eq("status", "confirmed")
            .eq("reminder_1h_sent", False)
            .gte("slot_time", window_start)
            .lte("slot_time", window_end)
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("unreminded_1h_query_failed", error=str(e))
        return []


async def mark_reminder_24h_sent(appointment_id: str) -> None:
    """Mark 24h reminder as sent."""
    try:
        supabase.table("appointments").update({
            "reminder_24h_sent": True
        }).eq("id", appointment_id).execute()
    except Exception as e:
        logger.error("mark_reminder_24h_failed", error=str(e), appointment_id=appointment_id)


async def mark_reminder_1h_sent(appointment_id: str) -> None:
    """Mark 1h reminder as sent."""
    try:
        supabase.table("appointments").update({
            "reminder_1h_sent": True
        }).eq("id", appointment_id).execute()
    except Exception as e:
        logger.error("mark_reminder_1h_failed", error=str(e), appointment_id=appointment_id)


async def update_calendar_event_id(appointment_id: str, event_id: str) -> None:
    """Save Google Calendar event ID to appointment."""
    try:
        supabase.table("appointments").update({
            "google_calendar_event_id": event_id
        }).eq("id", appointment_id).execute()
    except Exception as e:
        logger.error("update_calendar_event_id_failed", error=str(e), appointment_id=appointment_id)


async def cancel(appointment_id: str, customer_id: str) -> bool:
    """Cancel appointment if it belongs to customer and is still confirmed."""
    try:
        result = (
            supabase.table("appointments")
            .update({"status": "cancelled"})
            .eq("id", appointment_id)
            .eq("customer_id", customer_id)
            .eq("status", "confirmed")
            .execute()
        )
        return bool(result.data)
    except Exception as e:
        logger.error("appointment_cancel_failed", error=str(e), appointment_id=appointment_id)
        return False


async def free_slot_for_appointment(appointment_id: str) -> None:
    """Release the time slot linked to a cancelled appointment."""
    try:
        supabase.table("time_slots").update({
            "is_booked": False,
            "appointment_id": None,
        }).eq("appointment_id", appointment_id).execute()
    except Exception as e:
        logger.error("free_slot_failed", error=str(e), appointment_id=appointment_id)
