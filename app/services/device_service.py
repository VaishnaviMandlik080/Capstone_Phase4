from __future__ import annotations

from collections.abc import Iterator

from app.config import REPOSITORY_BACKEND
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
    if REPOSITORY_BACKEND == "memory":
        return InMemoryDeviceRepository()
    if REPOSITORY_BACKEND == "mongo":
        from app.db.mongo import get_db
        from app.repositories.mongo_device_repository import MongoDeviceRepository

        return MongoDeviceRepository(get_db())
    if REPOSITORY_BACKEND == "mysql":
        raise RuntimeError("MySQL repository requires a request-scoped session")
    raise ValueError(
        "NETPULSE_REPOSITORY must be 'memory', 'mongo', or 'mysql'"
    )


device_service = (
    None
    if REPOSITORY_BACKEND == "mysql"
    else DeviceService(_create_repository())
)


def get_device_service() -> Iterator[DeviceService]:
    if REPOSITORY_BACKEND == "mysql":
        from app.db.session import SessionLocal
        from app.repositories.mysql_device_repository import MySqlDeviceRepository

        with SessionLocal() as session:
            yield DeviceService(MySqlDeviceRepository(session))
        return
    if device_service is None:
        raise RuntimeError("Device service is not configured")
    yield device_service
