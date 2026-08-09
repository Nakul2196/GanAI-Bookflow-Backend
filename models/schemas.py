from pydantic import BaseModel, validator
from typing import Optional, List, Dict, Any
import re

class BookingCreateRequest(BaseModel):
    clinic_id: str
    slot_date: str          # "2026-05-18"
    slot_time: str          # "10:00"
    slot_id: Optional[str] = None  # kept for backward compat with WhatsApp bot
    service_ids: List[str]
    service_names: List[str]
    duration_minutes: int
    total_price: float
    currency: str = "Rs"
    customer_name: str
    customer_phone: str
    customer_dob: Optional[str] = None

    @validator("customer_phone")
    def validate_phone(cls, v):
        # Remove all non-numeric characters except +
        cleaned = re.sub(r'[^0-9+]', '', v)
        
        # If it doesn't start with +, assume it's a 10-digit Indian number and add +91
        if not cleaned.startswith('+'):
            if len(cleaned) == 10:
                cleaned = "+91" + cleaned
            else:
                # Still check if it's a valid length for other countries if it has a country code but no +
                # but for now, let's just require + if not 10 digits
                pass
        
        if not re.match(r'^\+\d{10,15}$', cleaned):
            raise ValueError("Phone must be in international format (e.g., +919876543210)")
        return cleaned

    @validator("customer_name")
    def validate_name(cls, v):
        if len(v.strip()) < 2:
            raise ValueError("Name must be at least 2 characters")
        return v.strip()

    @validator("total_price")
    def validate_price(cls, v):
        if v <= 0:
            raise ValueError("Price must be greater than 0")
        return v

class BookingResponse(BaseModel):
    success: bool
    appointment: Dict[str, Any]
    customer: Dict[str, Any]

class AvailabilityResponse(BaseModel):
    date: str
    slots: List[Dict[str, Any]]
    total_available: int

class ClinicInitResponse(BaseModel):
    clinic: Dict[str, Any]
    services: List[Dict[str, Any]]
    nurses: List[Dict[str, Any]]
