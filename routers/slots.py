from fastapi import APIRouter, HTTPException, Response
from datetime import datetime, date as date_type
from models.schemas import AvailabilityResponse
from services import calendar_service
import hashlib
import json

router = APIRouter()

@router.get("/availability", response_model=AvailabilityResponse)
async def get_availability(
    date: str,
    clinic_id: str,
    response: Response,
    nurse_id: str = None,
    service_id: str = None
):
    """
    Returns available time slots for a specific date.
    Queries Google Calendar free/busy API for real-time availability.
    """
    try:
        target_date = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    today = date_type.today()
    if target_date < today:
        raise HTTPException(status_code=400, detail="Date cannot be in the past")
    
    if (target_date - today).days > 60:
        raise HTTPException(status_code=400, detail="Cannot book more than 60 days in advance")

    # Fetch real slots from Google Calendar
    slots = await calendar_service.get_available_slots(
        target_date=date,
    )

    # Generate ETag based on slot times for browser caching
    slot_keys = [f"{s['slot_date']}_{s['slot_time']}" for s in slots]
    etag = hashlib.md5(json.dumps(slot_keys).encode()).hexdigest()
    
    response.headers["ETag"] = f'"{etag}"'
    response.headers["Cache-Control"] = "max-age=15"  # shorter cache for real-time data
    
    return {
        "date": date,
        "slots": slots,
        "total_available": len(slots)
    }
