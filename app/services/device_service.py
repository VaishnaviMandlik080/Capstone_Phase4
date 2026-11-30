from __future__ import annotations

from app.events import create_offline_alert
from app.models import (
    AlertResponse,
    DeviceCreate,
    DeviceResponse,
    DeviceStatus,
)
from app.services.errors import DeviceAlreadyExistsError, DeviceNotFoundError
from app.repositories.device_repository import (
    DeviceRepository,
    InMemoryDeviceRepository,
)


class DeviceService:
    def __init__(self, repository: DeviceRepository) -> None:
        self.repository = repository

    def register(self, device: DeviceCreate) -> DeviceResponse:
        if self.repository.get_device(device.device_id) is not None:
            raise DeviceAlreadyExistsError(
                f"Device {device.device_id} already exists"
            )
        return self.repository.add_device(
            DeviceResponse.model_validate(device.model_dump())
        )

    def list(self) -> list[DeviceResponse]:
        return self.repository.list_devices()

    def get(self, device_id: str) -> DeviceResponse:
        device = self.repository.get_device(device_id)
        if device is None:
            raise DeviceNotFoundError(f"Device {device_id} not found")
        return device

    def update_status(
        self, device_id: str, status: DeviceStatus
    ) -> DeviceResponse:
        device = self.get(device_id)
        updated_device = self.repository.update_status(device_id, status)
        if updated_device is None:
            raise DeviceNotFoundError(f"Device {device_id} not found")
        if device.status == "online" and status == "offline":
            create_offline_alert(self.repository, device_id)
        return updated_device

    def list_alerts(self) -> list[AlertResponse]:
        return self.repository.list_alerts()


def _create_repository() -> DeviceRepository:
    from app.config import REPOSITORY_BACKEND

    if REPOSITORY_BACKEND == "memory":
        return InMemoryDeviceRepository()
    if REPOSITORY_BACKEND == "mongo":
        from app.db.mongo import get_db
        from app.repositories.mongo_device_repository import MongoDeviceRepository

        return MongoDeviceRepository(get_db())
    raise ValueError(
        "NETPULSE_REPOSITORY must be either 'memory' or 'mongo'"
    )


device_repository = _create_repository()
device_service = DeviceService(device_repository)
