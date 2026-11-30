from datetime import timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AlertRecord, DeviceRecord
from app.models import AlertResponse, DeviceResponse, DeviceStatus
from app.services.errors import DeviceAlreadyExistsError


class MySqlDeviceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_device(self, device: DeviceResponse) -> DeviceResponse:
        record = DeviceRecord(**device.model_dump())
        try:
            self._session.add(record)
            self._session.commit()
        except IntegrityError as error:
            self._session.rollback()
            if _is_duplicate_key(error):
                raise DeviceAlreadyExistsError(
                    f"Device {device.device_id} already exists"
                ) from error
            raise
        except Exception:
            self._session.rollback()
            raise
        return device.model_copy(deep=True)

    def list_devices(self) -> list[DeviceResponse]:
        records = self._session.scalars(
            select(DeviceRecord).order_by(DeviceRecord.device_id)
        ).all()
        return [_device_from_record(record) for record in records]

    def get_device(self, device_id: str) -> DeviceResponse | None:
        record = self._session.scalar(
            select(DeviceRecord).where(DeviceRecord.device_id == device_id)
        )
        return _device_from_record(record) if record is not None else None

    def update_status(
        self, device_id: str, status: DeviceStatus
    ) -> DeviceResponse | None:
        record = self._session.scalar(
            select(DeviceRecord).where(DeviceRecord.device_id == device_id)
        )
        if record is None:
            return None
        record.status = status
        try:
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise
        return _device_from_record(record)

    def save_alert(self, alert: AlertResponse) -> AlertResponse:
        try:
            self._session.add(
                AlertRecord(
                    device_id=alert.device_id,
                    message=alert.message,
                    timestamp=alert.timestamp.replace(tzinfo=None),
                )
            )
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise
        return alert.model_copy(deep=True)

    def list_alerts(self) -> list[AlertResponse]:
        records = self._session.scalars(
            select(AlertRecord).order_by(AlertRecord.timestamp, AlertRecord.id)
        ).all()
        return [_alert_from_record(record) for record in records]


def _is_duplicate_key(error: IntegrityError) -> bool:
    original = error.orig
    args = getattr(original, "args", ())
    return bool(args and args[0] == 1062) or "duplicate entry" in str(
        original
    ).lower()


def _device_from_record(record: DeviceRecord) -> DeviceResponse:
    return DeviceResponse(
        device_id=record.device_id,
        name=record.name,
        device_type=record.device_type,
        ip_address=record.ip_address,
        status=record.status,
        location=record.location,
    )


def _alert_from_record(record: AlertRecord) -> AlertResponse:
    timestamp = record.timestamp
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return AlertResponse(
        device_id=record.device_id,
        message=record.message,
        timestamp=timestamp,
    )
