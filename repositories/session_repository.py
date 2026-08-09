"""
ClinicFlow — Conversation Session Repository.
Manages WhatsApp conversation state in Supabase.
"""

import asyncio
from datetime import datetime, timezone
from supabase import create_client, Client
from config import settings
import structlog
import json

logger = structlog.get_logger(__name__)

supabase: Client = create_client(settings.supabase_url, settings.supabase_service_key)


async def get_or_create(phone: str, clinic_id: str) -> dict:
    """
    Get existing conversation session or create a new one.
    Returns session dict with state, context, last_active.
    """
    try:
        result = await asyncio.to_thread(
            lambda: supabase.table("conversation_sessions")
            .select("*")
            .eq("customer_phone", phone)
            .eq("clinic_id", clinic_id)
            .execute()
        )

        if result.data and len(result.data) > 0:
            session = result.data[0]
            # Ensure context is a dict
            if isinstance(session.get("context"), str):
                session["context"] = json.loads(session["context"])
            return session

        # Create new session
        new_session = {
            "customer_phone": phone,
            "clinic_id": clinic_id,
            "state": "idle",
            "context": {},
            "last_active": datetime.now(timezone.utc).isoformat(),
        }
        result = await asyncio.to_thread(
            lambda: supabase.table("conversation_sessions")
            .insert(new_session)
            .execute()
        )
        logger.info("session_created", phone=phone)
        return result.data[0]
    except Exception as e:
        logger.error("session_get_or_create_failed", error=str(e), phone=phone)
        # Return a default idle session so the bot never crashes
        return {
            "state": "idle",
            "context": {},
            "last_active": datetime.now(timezone.utc).isoformat(),
        }


async def update(phone: str, clinic_id: str, state: str, context: dict) -> None:
    """Update conversation state and context."""
    try:
        await asyncio.to_thread(
            lambda: supabase.table("conversation_sessions").update({
                "state": state,
                "context": context,
                "last_active": datetime.now(timezone.utc).isoformat(),
            }).eq("customer_phone", phone).eq("clinic_id", clinic_id).execute()
        )
    except Exception as e:
        logger.error("session_update_failed", error=str(e), phone=phone)

async def update_message_id(phone: str, clinic_id: str, message_id: str) -> None:
    """Update the last processed message ID to prevent duplicates (Disabled due to schema constraints)."""
    pass


async def reset(phone: str, clinic_id: str) -> dict:
    """Reset session to idle state. Returns the reset session."""
    try:
        now = datetime.now(timezone.utc).isoformat()
        await asyncio.to_thread(
            lambda: supabase.table("conversation_sessions").update({
                "state": "idle",
                "context": {},
                "last_active": now,
            }).eq("customer_phone", phone).eq("clinic_id", clinic_id).execute()
        )

        logger.info("session_reset", phone=phone)
        return {
            "state": "idle",
            "context": {},
            "last_active": now,
        }
    except Exception as e:
        logger.error("session_reset_failed", error=str(e), phone=phone)
        return {
            "state": "idle",
            "context": {},
            "last_active": datetime.now(timezone.utc).isoformat(),
        }
