"""
ClinicFlow — Scheduler Service.
APScheduler AsyncIOScheduler for automated reminders and birthday offers.
Runs inside FastAPI's event loop.
"""

from datetime import date, datetime, timedelta, timezone
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from repositories import customer_repository, booking_repository, session_repository
from services import gemini_service
from services.booking_service import get_clinic
from config import settings
import structlog
import asyncio
from config import settings
import structlog

logger = structlog.get_logger(__name__)

scheduler = AsyncIOScheduler()

# Reference to WhatsApp client — set by main.py
_wa_client = None


def set_wa_client(wa):
    """Set the WhatsApp client reference for sending messages."""
    global _wa_client
    _wa_client = wa


def start_scheduler():
    """Start all scheduled jobs."""
    scheduler.add_job(
        send_24h_reminders,
        "interval",
        minutes=15,
        id="reminders_24h",
        replace_existing=True,
    )
    scheduler.add_job(
        send_1h_reminders,
        "interval",
        minutes=10,
        id="reminders_1h",
        replace_existing=True,
    )
    scheduler.add_job(
        send_birthday_offers,
        "cron",
        hour=9,
        minute=0,
        id="birthdays",
        replace_existing=True,
    )
    scheduler.add_job(
        cleanup_stale_sessions,
        "cron",
        hour=3,
        minute=0,
        id="session_cleanup",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("scheduler_started", jobs=["reminders_24h(15min)", "reminders_1h(10min)", "birthdays(daily@9am)", "session_cleanup(daily@3am)"])


def stop_scheduler():
    """Gracefully shutdown the scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("scheduler_stopped")

async def cleanup_stale_sessions():
    """Daily at 3 AM: DELETE conversation_sessions WHERE last_active < NOW() - 7 days"""
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        
        await asyncio.to_thread(
            lambda: session_repository.supabase.table("conversation_sessions")
            .delete()
            .lt("last_active", cutoff)
            .execute()
        )
        logger.info("stale_sessions_cleaned")
    except Exception as e:
        logger.error("session_cleanup_failed", error=str(e))


async def send_24h_reminders():
    """
    Every 15 mins: find tomorrow's un-reminded appointments, send WhatsApp reminder.
    """
    if not _wa_client:
        logger.warning("scheduler_no_wa_client", job="24h_reminders")
        return

    tomorrow = date.today() + timedelta(days=1)
    appointments = await booking_repository.get_unreminded_24h(tomorrow)

    if not appointments:
        return

    clinic = await get_clinic(settings.clinic_id)
    clinic_name = clinic.get("name", "Sharma's Clinic") if clinic else "Sharma's Clinic"
    address = clinic.get("address", "") if clinic else ""

    for appt in appointments:
        try:
            customer = await customer_repository.get_by_id(appt["customer_id"])
            if not customer:
                continue

            service_names = ", ".join(appt.get("service_names", ["Appointment"]))
            message = await gemini_service.generate_message("reminder_24h", {
                "clinic_name": clinic_name,
                "time": str(appt["slot_time"]),
                "service_names": service_names,
                "address": address,
            })

            await _wa_client.send_message(to=customer["phone"], text=message)
            await booking_repository.mark_reminder_24h_sent(appt["id"])
            logger.info("reminder_24h_sent", appointment_id=appt["id"], customer=customer["name"])

        except Exception as e:
            logger.error("reminder_24h_failed", error=str(e), appointment_id=appt["id"])


async def send_1h_reminders():
    """
    Every 10 mins: find appointments in ~60 minutes, send WhatsApp reminder.
    """
    if not _wa_client:
        logger.warning("scheduler_no_wa_client", job="1h_reminders")
        return

    now = datetime.now()
    appointments = await booking_repository.get_unreminded_1h(now)

    if not appointments:
        return

    clinic = await get_clinic(settings.clinic_id)
    clinic_name = clinic.get("name", "Sharma's Clinic") if clinic else "Sharma's Clinic"

    for appt in appointments:
        try:
            customer = await customer_repository.get_by_id(appt["customer_id"])
            if not customer:
                continue

            message = await gemini_service.generate_message("reminder_1h", {
                "clinic_name": clinic_name,
                "time": str(appt["slot_time"]),
            })

            await _wa_client.send_message(to=customer["phone"], text=message)
            await booking_repository.mark_reminder_1h_sent(appt["id"])
            logger.info("reminder_1h_sent", appointment_id=appt["id"], customer=customer["name"])

        except Exception as e:
            logger.error("reminder_1h_failed", error=str(e), appointment_id=appt["id"])


async def send_birthday_offers():
    """
    Daily at 9AM: send personalized birthday offers to customers.
    """
    if not _wa_client:
        logger.warning("scheduler_no_wa_client", job="birthday_offers")
        return

    today = date.today()
    customers = await customer_repository.get_birthdays_today(today)

    if not customers:
        logger.info("no_birthdays_today")
        return

    clinic = await get_clinic(settings.clinic_id)
    clinic_name = clinic.get("name", "Sharma's Clinic") if clinic else "Sharma's Clinic"

    for customer in customers:
        try:
            message = await gemini_service.generate_message("birthday_offer", {
                "customer_name": customer["name"],
                "clinic_name": clinic_name,
            })

            await _wa_client.send_message(to=customer["phone"], text=message)
            logger.info("birthday_offer_sent", customer_id=customer["id"], name=customer["name"])

        except Exception as e:
            logger.error("birthday_offer_failed", error=str(e), customer_id=customer["id"])
