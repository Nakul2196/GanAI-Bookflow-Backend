from fastapi import APIRouter
from repositories import nurse_repository

router = APIRouter()

@router.get("/nurses")
async def get_nurses(clinic_id: str):
    """Returns active nurses for a clinic."""
    return await nurse_repository.get_active_by_clinic(clinic_id)
