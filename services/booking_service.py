"""
ClinicFlow — Booking Service.
Atomic booking creation: verify slot via Google Calendar → create customer →
create appointment → Google Calendar event (non-blocking).
"""

from repositories import (
    customer_repository,
    booking_repository,
    slot_repository,
    nurse_repository,
)
from services import calendar_service
from supabase import create_client, Client
from config import settings
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import structlog
import math
import asyncio

logger = structlog.get_logger(__name__)
IST = ZoneInfo(settings.timezone)

supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)


async def get_clinic(clinic_id: str) -> dict | None:
    """Get clinic record from Supabase."""
    try:
        result = await asyncio.to_thread(
            lambda: supabase.table("clinics")
            .select("*")
            .eq("id", clinic_id)
            .single()
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("clinic_get_failed", error=str(e), clinic_id=clinic_id)
        return None


async def _get_default_nurse(clinic_id: str) -> str | None:
    """Get the first active nurse for a clinic (single-employee mode)."""
    try:
        nurses = await nurse_repository.get_active_by_clinic(clinic_id)
        if nurses:
            return nurses[0]["id"]
        return None
    except Exception:
        return None


async def create_booking(context: dict, phone: str, clinic_id: str) -> dict:
    """
    Creates a booking atomically. Called after customer confirms.

    Supports two flows:
      - Web flow: context has slot_date + slot_time (verified via Google Calendar)
      - WhatsApp flow: context has slot_id (verified via time_slots DB)

    Steps:
        1. Determine slot_date/slot_time (from context or DB)
        2. Verify slot is free via Google Calendar
        3. Get or create customer
        4. Create appointment record
        5. Create Google Calendar event
        6. Save calendar event_id to appointment

    Returns:
        {"success": True, "appointment": {...}}
        {"success": False, "error": "slot_taken" | "booking_failed"}
    """
    selected_service = context["selected_service"]
    selected_slot = context["selected_slot"]

    try:
        # ── Step 1: Determine slot_date and slot_time ─────────
        slot_date = selected_slot.get("slot_date")
        slot_time = selected_slot.get("slot_time")

        if slot_date and slot_time:
            # Web flow — slot_date and slot_time provided directly
            nurse_id = await _get_default_nurse(clinic_id)
        elif selected_slot.get("id"):
            # WhatsApp flow — look up from time_slots DB
            slot = await slot_repository.get_by_id(selected_slot["id"])
            if not slot or slot.get("is_booked"):
                logger.warning("slot_already_taken", slot_id=selected_slot["id"], phone=phone)
                return {"success": False, "error": "slot_taken"}
            slot_date = slot["slot_date"]
            slot_time = slot["slot_time"]
            nurse_id = slot["nurse_id"]

            now_ist = datetime.now(IST)
            today_date = now_ist.date().isoformat()
            if slot_date < today_date:
                return {"success": False, "error": "slot_in_past"}
            if slot_date == today_date:
                now_time = now_ist.strftime("%H:%M:%S")
                if str(slot_time) < now_time:
                    return {"success": False, "error": "slot_in_past"}
        else:
            return {"success": False, "error": "booking_failed"}

        # ── Step 2: Verify slot via Google Calendar ────────────
        clinic = await get_clinic(clinic_id)
        cal_id = _calendar_id(clinic) if clinic else settings.google_calendar_id

        # Normalize time to HH:MM for calendar check
        time_check = str(slot_time)[:5]
        is_free = await calendar_service.check_slot_available(
            target_date=str(slot_date),
            target_time=time_check,
            duration_minutes=int(selected_service.get("duration_minutes", 30)),
            calendar_id=cal_id,
        )

        if not is_free:
            logger.warning("calendar_slot_taken", date=slot_date, time=slot_time, phone=phone)
            return {"success": False, "error": "slot_taken"}

        # ── Step 3: Get or create customer ────────────────────
        customer = await customer_repository.get_by_phone(phone, clinic_id)
        if not customer:
            customer = await customer_repository.create({
                "clinic_id": clinic_id,
                "phone": phone,
                "name": context.get("customer_name", "Customer"),
                "date_of_birth": context.get("customer_dob"),
            })

        # ── Step 4: Create appointment ────────────────────────
        service_name_with_loc = f"{selected_service['name']} ({context.get('location', 'Clinic')})"
        appointment_data = {
            "clinic_id": clinic_id,
            "customer_id": customer["id"],
            "nurse_id": nurse_id,
            "service_ids": [selected_service["id"]],
            "service_names": [service_name_with_loc],
            "slot_date": str(slot_date),
            "slot_time": str(slot_time) if len(str(slot_time)) > 5 else f"{slot_time}:00",
            "duration_minutes": int(selected_service["duration_minutes"]),
            "total_price": float(selected_service["price"]),
            "status": "confirmed",
            "booked_via": "web",
        }
        appointment = await booking_repository.create(appointment_data)

        # Mark DB slot as booked (if it was a WhatsApp flow with a real slot ID)
        if selected_slot.get("id"):
            success = await slot_repository.mark_booked(selected_slot["id"], appointment["id"])
            if not success:
                logger.warning("concurrency_slot_taken", slot_id=selected_slot["id"])
                await booking_repository.cancel(appointment["id"], customer["id"])
                return {"success": False, "error": "slot_taken"}
            
            # Block subsequent slots if duration > interval
            duration = int(selected_service.get("duration_minutes", 30))
            interval = 30
            slots_needed = math.ceil(duration / interval)
            if slots_needed > 1:
                try:
                    slot_dt = datetime.strptime(f"{slot_date} {str(slot_time)[:5]}:00", "%Y-%m-%d %H:%M:%S")
                    for i in range(1, slots_needed):
                        next_slot_dt = slot_dt + timedelta(minutes=interval * i)
                        next_slot_time = next_slot_dt.strftime("%H:%M:%S")
                        
                        await asyncio.to_thread(
                            lambda nst=next_slot_time: supabase.table("time_slots")
                            .update({"is_booked": True, "appointment_id": appointment["id"]})
                            .eq("clinic_id", clinic_id)
                            .eq("slot_date", str(slot_date))
                            .eq("slot_time", nst)
                            .eq("is_booked", False)
                            .execute()
                        )
                except Exception as e:
                    logger.error("multi_slot_blocking_failed", error=str(e))

        # ── Step 5: Update customer stats ─────────────────────
        pref_update = {
            "last_service_id": selected_service["id"],
            "last_service_name": selected_service["name"],
            "last_slot_time": str(slot_time)[:5],
        }
        try:
            hour = int(str(slot_time)[:2])
            if hour < 12:
                pref_update["preferred_time"] = "morning"
            elif hour < 16:
                pref_update["preferred_time"] = "afternoon"
            else:
                pref_update["preferred_time"] = "evening"
        except Exception:
            pass
            
        await customer_repository.update_stats(customer["id"], float(selected_service["price"]), pref_update)

        # ── Step 6: Google Calendar event ─────────────────────
        if clinic:
            clinic = {**clinic, "google_calendar_id": cal_id}
            event_id = await calendar_service.create_calendar_event(
                appointment, customer, clinic
            )

            # ── Step 7: Save event_id ─────────────────────────
            if event_id:
                await booking_repository.update_calendar_event_id(appointment["id"], event_id)

        logger.info(
            "booking_created_successfully",
            appointment_id=appointment["id"],
            customer=customer["name"],
            phone=phone,
            service=selected_service["name"],
        )
        return {"success": True, "appointment": appointment}

    except Exception as e:
        logger.error("booking_creation_failed", error=str(e), phone=phone)
        return {"success": False, "error": "booking_failed"}


def _calendar_id(clinic: dict | None) -> str:
    """Single business calendar (one owner). Per-nurse calendars later."""
    if clinic and clinic.get("google_calendar_id") and clinic.get("google_calendar_id") != "primary":
        return clinic["google_calendar_id"]
    return settings.google_calendar_id


async def cancel_booking(appointment_id: str, phone: str, clinic_id: str) -> dict:
    """Cancel appointment, free slot, remove from Google Calendar."""
    try:
        customer = await customer_repository.get_by_phone(phone, clinic_id)
        if not customer:
            return {"success": False, "error": "no_customer"}

        apt = await booking_repository.get_by_id(appointment_id, customer["id"])
        if not apt or apt.get("status") != "confirmed":
            return {"success": False, "error": "not_found"}

        try:
            now_ist = datetime.now(IST)
            apt_dt = datetime.strptime(f"{apt['slot_date']} {str(apt['slot_time'])[:5]}:00", "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
            if apt_dt < now_ist:
                return {"success": False, "error": "past_appointment"}
        except Exception:
            pass

        event_id = apt.get("google_calendar_event_id")
        clinic = await get_clinic(clinic_id)

        if not await booking_repository.cancel(appointment_id, customer["id"]):
            return {"success": False, "error": "cancel_failed"}

        await booking_repository.free_slot_for_appointment(appointment_id)

        if event_id and clinic:
            await calendar_service.delete_calendar_event(
                event_id, calendar_id=_calendar_id(clinic)
            )

        logger.info("booking_cancelled", appointment_id=appointment_id, phone=phone)
        return {"success": True, "appointment": apt}
    except Exception as e:
        logger.error("cancel_booking_failed", error=str(e))
        return {"success": False, "error": "cancel_failed"}


async def reschedule_booking(
    appointment_id: str,
    new_slot: dict,
    phone: str,
    clinic_id: str,
) -> dict:
    """
    Move appointment to a new slot. Updates DB + single business Google Calendar.
    """
    try:
        customer = await customer_repository.get_by_phone(phone, clinic_id)
        if not customer:
            return {"success": False, "error": "no_customer"}

        old_apt = await booking_repository.get_by_id(appointment_id, customer["id"])
        if not old_apt or old_apt.get("status") != "confirmed":
            return {"success": False, "error": "not_found"}

        try:
            now_ist = datetime.now(IST)
            apt_dt = datetime.strptime(f"{old_apt['slot_date']} {str(old_apt['slot_time'])[:5]}:00", "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
            if apt_dt < now_ist:
                return {"success": False, "error": "past_appointment"}
        except Exception:
            pass

        service = {
            "id": old_apt["service_ids"][0] if old_apt.get("service_ids") else None,
            "name": old_apt["service_names"][0] if old_apt.get("service_names") else "Appointment",
            "duration_minutes": old_apt.get("duration_minutes", 30),
            "price": float(old_apt.get("total_price", 0)),
        }
        if not service["id"]:
            return {"success": False, "error": "invalid_service"}

        old_event_id = old_apt.get("google_calendar_event_id")
        clinic = await get_clinic(clinic_id)
        cal_id = _calendar_id(clinic) if clinic else settings.google_calendar_id

        # Free old slot and cancel old record
        await booking_repository.cancel(appointment_id, customer["id"])
        await booking_repository.free_slot_for_appointment(appointment_id)
        if old_event_id:
            await calendar_service.delete_calendar_event(old_event_id, calendar_id=cal_id)

        # Book new slot (creates new appointment + calendar event)
        result = await create_booking(
            {
                "selected_service": service,
                "selected_slot": new_slot,
                "customer_name": customer["name"],
            },
            phone,
            clinic_id,
        )
        if not result.get("success"):
            return result

        logger.info(
            "booking_rescheduled",
            old_id=appointment_id,
            new_id=result["appointment"]["id"],
        )
        return {"success": True, "appointment": result["appointment"], "old_appointment_id": appointment_id}
    except Exception as e:
        logger.error("reschedule_booking_failed", error=str(e))
        return {"success": False, "error": "reschedule_failed"}


async def handle_cal_webhook(payload: dict) -> None:
    """
    Placeholder for Cal.com webhook logic.
    In production, this would parse payload.booking and sync it to Supabase.
    """
    logger.info("cal_webhook_received", trigger=payload.get("triggerEvent"))
    # Implementation details would go here
    pass
