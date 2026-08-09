"""
ClinicFlow — Clinic Repository.
"""
from supabase import create_client, Client
from config import settings
import structlog

logger = structlog.get_logger(__name__)
supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)

async def get_by_id(clinic_id: str) -> dict | None:
    try:
        result = supabase.table("clinics").select("*").eq("id", clinic_id).single().execute()
        return result.data
    except Exception as e:
        logger.error("clinic_get_by_id_failed", error=str(e), clinic_id=clinic_id)
        return None
