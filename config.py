"""
ClinicFlow — Configuration via Pydantic Settings.
All environment variables are validated at import time.
"""

import sys
from typing import Optional
from pydantic_settings import BaseSettings
from pydantic import Field
import structlog

logger = structlog.get_logger(__name__)


class Settings(BaseSettings):
    """
    All environment variables for ClinicFlow.
    Missing required fields will cause a clear error at startup.
    """

    # -- Supabase ----------------------------------------------
    supabase_url: str = Field(..., description="Supabase project URL")
    supabase_service_key: str = Field(..., description="Supabase service_role key")

    # -- Google Gemini (Optional — template messages only) ------
    gemini_api_key: Optional[str] = Field(None, description="Gemini API key — optional, used only for template message generation")

    # -- OpenAI GPT-4o-mini (PRIMARY) --------------------------
    openai_api_key: str = Field(..., description="OpenAI API key — GPT-4o-mini primary model for all conversations")

    # -- Meta WhatsApp Cloud API -------------------------------
    whatsapp_phone_id: str = Field(..., description="WhatsApp Phone Number ID")
    whatsapp_token: str = Field(..., description="WhatsApp Access Token")
    whatsapp_verify_token: str = Field(default="clinicflow_verify_2024", description="Webhook verify token")
    whatsapp_app_id: int = Field(..., description="Facebook App ID")
    whatsapp_app_secret: str = Field(..., description="Facebook App Secret")

    # -- Google Calendar (Service Account) ---------------------
    google_service_account_key_path: str = Field(
        default="./google-credentials.json",
        description="Path to Google service account JSON"
    )
    google_calendar_id: str = Field(
        default="primary",
        description="Single business calendar ID (all bookings until per-nurse calendars)",
    )

    # -- App ---------------------------------------------------
    clinic_id: str = Field(..., description="Clinic UUID")
    base_url: str = Field(default="http://localhost:8000", description="Public URL")
    frontend_url: str = Field(default="http://localhost:3001", description="Public Frontend URL")
    environment: str = Field(default="development", description="'development' or 'production'")
    timezone: str = Field(default="Asia/Dubai", description="Timezone for operations")

    # -- Cal.com Webhook ---------------------------------------
    cal_webhook_secret: Optional[str] = Field(None, description="Secret from Cal.com Webhook settings")

    # -- Twilio ------------------------------------------------
    # (Removed Twilio Settings, using Meta Cloud API directly)

    class Config:
        env_file = ".env"
        case_sensitive = False


def validate_settings() -> Settings:
    """
    Validate all settings at startup.
    """
    try:
        return Settings()
    except Exception as e:
        print(f"\nConfiguration Error: {e}")
        raise SystemExit(1)


# Validate and export settings singleton
settings = validate_settings()
