"""
ClinicFlow — Customer Repository.
All customer database operations via Supabase.
"""

import asyncio
from datetime import date
from supabase import create_client, Client
from config import settings
import structlog

logger = structlog.get_logger(__name__)

supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)


async def get_by_phone(phone: str, clinic_id: str) -> dict | None:
    """Get customer by WhatsApp phone number and clinic."""
    try:
        result = await asyncio.to_thread(
            lambda: supabase.table("customers")
            .select("*")
            .eq("clinic_id", clinic_id)
            .eq("phone", phone)
            .execute()
        )
        if result.data and len(result.data) > 0:
            return result.data[0]
        return None
    except Exception as e:
        logger.error("customer_get_by_phone_failed", error=str(e), phone=phone)
        return None


async def get_by_id(customer_id: str) -> dict | None:
    """Get customer by UUID."""
    try:
        result = (
            supabase.table("customers")
            .select("*")
            .eq("id", customer_id)
            .single()
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("customer_get_by_id_failed", error=str(e), customer_id=customer_id)
        return None


async def create(data: dict) -> dict:
    """Create a new customer record."""
    try:
        insert_data = {
            "clinic_id": data["clinic_id"],
            "name": data["name"],
            "phone": data["phone"],
        }
        if data.get("date_of_birth"):
            insert_data["date_of_birth"] = data["date_of_birth"]

        result = (
            supabase.table("customers")
            .insert(insert_data)
            .execute()
        )
        logger.info("customer_created", phone=data["phone"], name=data["name"])
        return result.data[0]
    except Exception as e:
        logger.error("customer_create_failed", error=str(e), phone=data.get("phone"))
        raise


async def update_stats(customer_id: str, amount_spent: float, preferences_update: dict = None) -> None:
    """
    Update customer stats after a booking:
    - total_visits += 1
    - total_spent += amount_spent
    - last_visit = today
    - merges preferences_update into preferences
    """
    try:
        # Fetch current stats
        customer = await get_by_id(customer_id)
        if not customer:
            return

        current_visits = customer.get("total_visits", 0) or 0
        current_spent = float(customer.get("total_spent", 0) or 0)
        current_preferences = customer.get("preferences") or {}
        
        if preferences_update:
            current_preferences.update(preferences_update)
            current_preferences["visit_count"] = current_visits + 1

        supabase.table("customers").update({
            "total_visits": current_visits + 1,
            "total_spent": current_spent + float(amount_spent),
            "last_visit": date.today().isoformat(),
            "preferences": current_preferences,
        }).eq("id", customer_id).execute()

        logger.info("customer_stats_updated", customer_id=customer_id, new_visits=current_visits + 1)
    except Exception as e:
        logger.error("customer_stats_update_failed", error=str(e), customer_id=customer_id)


async def get_birthdays_today(today: date) -> list[dict]:
    """
    Get all customers whose birthday is today (matching month and day).
    Uses Supabase RPC or filters on date_of_birth.
    """
    try:
        month = today.month
        day = today.day

        # Supabase doesn't support EXTRACT natively in filters,
        # so we fetch customers with non-null DOB and filter in Python.
        # For production scale, use a Supabase RPC function.
        result = (
            supabase.table("customers")
            .select("*")
            .not_.is_("date_of_birth", "null")
            .execute()
        )

        birthday_customers = []
        for customer in result.data:
            dob = customer.get("date_of_birth")
            if dob:
                # dob is a string like "1995-03-15"
                dob_parts = dob.split("-")
                if len(dob_parts) == 3:
                    dob_month = int(dob_parts[1])
                    dob_day = int(dob_parts[2])
                    if dob_month == month and dob_day == day:
                        birthday_customers.append(customer)

        logger.info("birthdays_found", count=len(birthday_customers))
        return birthday_customers
    except Exception as e:
        logger.error("birthday_query_failed", error=str(e))
        return []
