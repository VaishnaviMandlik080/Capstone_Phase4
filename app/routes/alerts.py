from fastapi import APIRouter, Depends

from app.models import AlertResponse
from app.services.device_service import DeviceService, get_device_service

router = APIRouter()


@router.get("/alerts", response_model=list[AlertResponse])
def get_alerts(
    device_service: DeviceService = Depends(get_device_service),
) -> list[AlertResponse]:
    return device_service.list_alerts()
