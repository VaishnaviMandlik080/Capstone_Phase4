from pymongo import ASCENDING, ReturnDocument
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.config import ALERTS_COLLECTION, DEVICES_COLLECTION
from app.models import AlertResponse, DeviceResponse, DeviceStatus
from app.services.errors import DeviceAlreadyExistsError


class MongoDeviceRepository:
    def __init__(self, db: Database) -> None:
        self._devices: Collection = db[DEVICES_COLLECTION]
        self._alerts: Collection = db[ALERTS_COLLECTION]

    def add_device(self, device: DeviceResponse) -> DeviceResponse:
        document = device.model_dump()
        try:
            self._devices.insert_one(document)
        except DuplicateKeyError as error:
            raise DeviceAlreadyExistsError(
                f"Device {device.device_id} already exists"
            ) from error
        return device.model_copy(deep=True)

    def list_devices(self) -> list[DeviceResponse]:
        documents = self._devices.find({}).sort("device_id", ASCENDING)
        return [_device_from_document(document) for document in documents]

    def get_device(self, device_id: str) -> DeviceResponse | None:
        document = self._devices.find_one({"device_id": device_id})
        return _device_from_document(document) if document is not None else None

    def update_status(
        self, device_id: str, status: DeviceStatus
    ) -> DeviceResponse | None:
        document = self._devices.find_one_and_update(
            {"device_id": device_id},
            {"$set": {"status": status}},
            return_document=ReturnDocument.AFTER,
        )
        return _device_from_document(document) if document is not None else None

    def save_alert(self, alert: AlertResponse) -> AlertResponse:
        self._alerts.insert_one(alert.model_dump())
        return alert.model_copy(deep=True)

    def list_alerts(self) -> list[AlertResponse]:
        documents = self._alerts.find({}).sort("timestamp", ASCENDING)
        return [_alert_from_document(document) for document in documents]


def _device_from_document(document: dict[str, object]) -> DeviceResponse:
    fields = ("device_id", "name", "device_type", "ip_address", "status", "location")
    return DeviceResponse.model_validate(
        {field: document[field] for field in fields if field in document}
    )


def _alert_from_document(document: dict[str, object]) -> AlertResponse:
    return AlertResponse.model_validate(
        {
            "device_id": document["device_id"],
            "message": document["message"],
            "timestamp": document["timestamp"],
        }
    )
