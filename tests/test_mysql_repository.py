from datetime import datetime
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AlertRecord, DeviceRecord
from app.models import DeviceResponse
from app.repositories.mysql_device_repository import MySqlDeviceRepository
from app.services.device_service import DeviceService
from app.services.errors import DeviceAlreadyExistsError, DeviceNotFoundError


def device() -> DeviceResponse:
    return DeviceResponse(
        device_id="RTR-101",
        name="Branch Router",
        device_type="router",
        ip_address="192.168.10.1",
    )


def device_record(status: str = "online") -> DeviceRecord:
    return DeviceRecord(
        device_id="RTR-101",
        name="Branch Router",
        device_type="router",
        ip_address="192.168.10.1",
        status=status,
        location=None,
    )


def test_mysql_repository_returns_domain_model_and_commits() -> None:
    session = Mock(spec=Session)
    repository = MySqlDeviceRepository(session)

    result = repository.add_device(device())

    assert result == device()
    session.add.assert_called_once()
    assert isinstance(session.add.call_args.args[0], DeviceRecord)
    session.commit.assert_called_once()
    session.rollback.assert_not_called()


def test_mysql_duplicate_key_rolls_back_and_maps_to_service_error() -> None:
    session = Mock(spec=Session)
    session.commit.side_effect = IntegrityError(
        "insert", {}, Exception(1062, "Duplicate entry")
    )
    repository = MySqlDeviceRepository(session)

    with pytest.raises(DeviceAlreadyExistsError, match="RTR-101"):
        repository.add_device(device())

    session.rollback.assert_called_once()


def test_mysql_service_emits_one_alert_for_online_to_offline_transition() -> None:
    session = Mock(spec=Session)
    record = device_record()
    session.scalar.side_effect = [record, record, record, record]
    repository = MySqlDeviceRepository(session)
    service = DeviceService(repository)

    first_update = service.update_status("RTR-101", "offline")
    second_update = service.update_status("RTR-101", "offline")

    assert first_update.status == second_update.status == "offline"
    alert_rows = [
        call.args[0]
        for call in session.add.call_args_list
        if isinstance(call.args[0], AlertRecord)
    ]
    assert len(alert_rows) == 1
    assert alert_rows[0].device_id == "RTR-101"
    assert alert_rows[0].timestamp.tzinfo is None
    assert session.commit.call_count == 3


def test_mysql_repository_maps_records_and_normalizes_utc_timestamp() -> None:
    session = Mock(spec=Session)
    repository = MySqlDeviceRepository(session)
    session.scalar.return_value = device_record()
    record = AlertRecord(
        id=1,
        device_id="RTR-101",
        message="Device RTR-101 changed from online to offline",
        timestamp=datetime(2026, 11, 30, 4, 0, 0),
    )
    session.scalars.return_value.all.return_value = [record]

    fetched = repository.get_device("RTR-101")
    alerts = repository.list_alerts()

    assert fetched == device()
    assert len(alerts) == 1
    assert alerts[0].timestamp.utcoffset().total_seconds() == 0


def test_mysql_service_missing_device_raises_domain_error() -> None:
    session = Mock(spec=Session)
    session.scalar.return_value = None
    service = DeviceService(MySqlDeviceRepository(session))

    with pytest.raises(DeviceNotFoundError, match="MISSING"):
        service.get("MISSING")
