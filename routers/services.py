from fastapi import APIRouter
from repositories import service_repository

router = APIRouter()

@router.get("/services")
async def get_services(clinic_id: str):
    """Returns active services for a clinic."""
    return await service_repository.get_active(clinic_id)
