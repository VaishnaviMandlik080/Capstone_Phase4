from copy import deepcopy
from typing import Any

import pytest
from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

from app.db.collections import ensure_indexes
from app.models import DeviceCreate, DeviceResponse
from app.repositories.mongo_device_repository import MongoDeviceRepository
from app.services.device_service import DeviceService
from app.services.errors import DeviceAlreadyExistsError, DeviceNotFoundError


class FakeCursor(list[dict[str, Any]]):
    def sort(self, key: str, direction: int) -> "FakeCursor":
        return FakeCursor(
            sorted(self, key=lambda document: document[key], reverse=direction < 0)
        )


class FakeCollection:
    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []
        self.indexes: dict[str, dict[str, Any]] = {}

    def create_index(
        self,
        keys: list[tuple[str, int]],
        *,
        unique: bool = False,
        name: str,
    ) -> str:
        self.indexes[name] = {"key": keys, "unique": unique}
        return name

    def insert_one(self, document: dict[str, Any]) -> None:
        if "device_id" in document and any(
            item.get("device_id") == document["device_id"]
            for item in self.documents
        ):
            raise DuplicateKeyError("duplicate device_id")
        stored = deepcopy(document)
        stored["_id"] = object()
        self.documents.append(stored)

    def find(self, query: dict[str, Any]) -> FakeCursor:
        return FakeCursor(
            deepcopy(
                [
                    document
                    for document in self.documents
                    if all(document.get(key) == value for key, value in query.items())
                ]
            )
        )

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        matches = self.find(query)
        return matches[0] if matches else None

    def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, dict[str, Any]],
        *,
        return_document: object,
    ) -> dict[str, Any] | None:
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                document.update(update["$set"])
                return deepcopy(document)
        return None


class FakeDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection())


def device() -> DeviceResponse:
    return DeviceResponse(
        device_id="RTR-101",
        name="Branch Router",
        device_type="router",
        ip_address="192.168.10.1",
    )


def test_mongo_repository_crud_and_transition_data() -> None:
    db = FakeDatabase()
    repository = MongoDeviceRepository(db)  # type: ignore[arg-type]
    service = DeviceService(repository)

    added = service.register(
        DeviceCreate(
            device_id="RTR-101",
            name="Branch Router",
            device_type="router",
            ip_address="192.168.10.1",
        )
    )
    assert added.device_id == "RTR-101"
    assert service.get("RTR-101") == added

    updated = service.update_status("RTR-101", "offline")
    assert updated is not None
    assert updated.status == "offline"
    service.update_status("RTR-101", "offline")
    assert len(service.list()) == 1
    assert len(service.list_alerts()) == 1
    with pytest.raises(DeviceNotFoundError):
        service.update_status("MISSING", "offline")


def test_duplicate_device_is_translated_to_service_error() -> None:
    repository = MongoDeviceRepository(FakeDatabase())  # type: ignore[arg-type]
    repository.add_device(device())

    with pytest.raises(DeviceAlreadyExistsError, match="RTR-101"):
        repository.add_device(device())


def test_legacy_device_without_location_is_readable_without_mongo_id() -> None:
    db = FakeDatabase()
    db["devices"].documents.append(
        {
            "_id": object(),
            "device_id": "RTR-OLD",
            "name": "Legacy Router",
            "device_type": "router",
            "ip_address": "192.168.10.2",
            "status": "online",
        }
    )
    repository = MongoDeviceRepository(db)  # type: ignore[arg-type]

    legacy_device = repository.get_device("RTR-OLD")
    assert legacy_device is not None
    assert legacy_device.location is None
    assert "_id" not in legacy_device.model_dump()


def test_index_initialization_is_idempotent_and_enforces_unique_device_id() -> None:
    db = FakeDatabase()

    ensure_indexes(db)  # type: ignore[arg-type]
    first_indexes = deepcopy(
        {name: collection.indexes for name, collection in db.collections.items()}
    )
    ensure_indexes(db)  # type: ignore[arg-type]

    assert db["devices"].indexes["device_id_unique"] == {
        "key": [("device_id", ASCENDING)],
        "unique": True,
    }
    assert db["alerts"].indexes["alert_device_id"]["key"] == [
        ("device_id", ASCENDING)
    ]
    assert db["alerts"].indexes["alert_timestamp"]["key"] == [
        ("timestamp", ASCENDING)
    ]
    assert {
        name: collection.indexes for name, collection in db.collections.items()
    } == first_indexes
