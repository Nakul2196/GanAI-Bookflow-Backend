from fastapi import APIRouter, HTTPException, Response
from models.schemas import ClinicInitResponse
from repositories import clinic_repository, service_repository, nurse_repository

router = APIRouter()

@router.get("/clinic/{clinic_id}/init", response_model=ClinicInitResponse)
async def init_clinic(clinic_id: str, response: Response):
    """
    Returns everything needed to boot the frontend in ONE request.
    """
    clinic = await clinic_repository.get_by_id(clinic_id)
    if not clinic:
        raise HTTPException(status_code=404, detail="Clinic not found")
        
    services = await service_repository.get_active(clinic_id)
    nurses = await nurse_repository.get_active_by_clinic(clinic_id)
    
    response.headers["Cache-Control"] = "max-age=300"
    
    return {
        "clinic": clinic,
        "services": services,
        "nurses": nurses
    }
