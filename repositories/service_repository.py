"""
ClinicFlow — Service Repository.
Clinic services (Haircut, Facial, etc.) database operations.
"""

import asyncio
from supabase import create_client, Client
from config import settings
import structlog

logger = structlog.get_logger(__name__)

supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)


async def get_active(clinic_id: str) -> list[dict]:
    """Get all active services for a clinic, ordered by display_order."""
    try:
        result = await asyncio.to_thread(
            lambda: supabase.table("services")
            .select("*")
            .eq("clinic_id", clinic_id)
            .eq("is_active", True)
            .order("display_order")
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("service_get_active_failed", error=str(e), clinic_id=clinic_id)
        return []


async def get_by_id(service_id: str) -> dict | None:
    """Get a single service by ID."""
    try:
        result = await asyncio.to_thread(
            lambda: supabase.table("services")
            .select("*")
            .eq("id", service_id)
            .single()
            .execute()
        )
        return result.data
    except Exception as e:
        logger.error("service_get_by_id_failed", error=str(e), service_id=service_id)
        return None
