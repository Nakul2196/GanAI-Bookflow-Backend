from fastapi import APIRouter, HTTPException, status
from models.schemas import BookingCreateRequest, BookingResponse
from services import booking_service
from repositories import clinic_repository
import structlog

logger = structlog.get_logger(__name__)
router = APIRouter()

@router.post("/bookings", response_model=BookingResponse, status_code=status.HTTP_201_CREATED)
async def create_booking(request: BookingCreateRequest):
    """
    Creates a new booking from the web form.
    Uses Google Calendar for real-time slot verification and event creation.
    """
    try:
        # Prepare context for booking_service
        context = {
            "selected_service": {
                "id": request.service_ids[0],
                "name": request.service_names[0],
                "duration_minutes": request.duration_minutes,
                "price": request.total_price
            },
            "selected_slot": {
                "slot_date": request.slot_date,
                "slot_time": request.slot_time,
            },
            "customer_name": request.customer_name,
            "customer_dob": request.customer_dob
        }

        # The booking_service.create_booking signature: (context, phone, clinic_id)
        result = await booking_service.create_booking(
            context=context,
            phone=request.customer_phone,
            clinic_id=request.clinic_id
        )

        if not result["success"]:
            if result.get("error") == "slot_taken":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"error": "slot_taken", "message": "This slot was just booked. Please choose another time."}
                )
            raise HTTPException(status_code=500, detail={"error": "booking_failed", "message": "Booking failed."})

        # Fetch clinic info for the response
        clinic = await clinic_repository.get_by_id(request.clinic_id)
        
        return {
            "success": True,
            "appointment": {
                "id": result["appointment"]["id"],
                "slot_date": result["appointment"]["slot_date"],
                "slot_time": result["appointment"]["slot_time"],
                "service_names": result["appointment"]["service_names"],
                "total_price": result["appointment"]["total_price"],
                "currency": request.currency,
                "status": result["appointment"]["status"],
                "clinic_name": clinic["name"] if clinic else "Clinic",
                "clinic_address": clinic["address"] if clinic else ""
            },
            "customer": {
                "name": request.customer_name,
                "phone": request.customer_phone
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("web_booking_endpoint_failed", error=str(e))
        raise HTTPException(
            status_code=500,
            detail={"error": "booking_failed", "message": "Something went wrong. Please try again."}
        )
