from fastapi import APIRouter, Request, HTTPException
from services import booking_service

router = APIRouter()

@router.post("/cal-webhook")
async def cal_webhook(request: Request):
    """
    Webhook handler for Cal.com events.
    Synchronizes external bookings with our database.
    """
    payload = await request.json()
    # Simple delegation to service
    await booking_service.handle_cal_webhook(payload)
    return {"status": "processed"}
