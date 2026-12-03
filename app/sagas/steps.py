from collections.abc import Callable
from datetime import datetime, timezone
import logging
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.sagas.models import (
    AlertRuleRecord,
    ProbeSlotRecord,
    SagaIdempotencyRecord,
    SagaOutboxRecord,
    SagaStepLog,
    SagaTargetRecord,
)

logger = logging.getLogger(__name__)

SagaDirection = Literal["FORWARD", "COMPENSATE"]
Operation = Callable[[Session, str, dict[str, Any]], dict[str, Any]]
CompletionCallback = Callable[[Session, dict[str, Any]], None]


class SagaStepError(RuntimeError):
    """Raised when a Saga step cannot complete."""


_EVENT_NAMES = {
    ("register_node", "FORWARD"): "NodeRegistered",
    ("assign_probe_slot", "FORWARD"): "ProbeSlotAssigned",
    ("enable_alert_rule", "FORWARD"): "AlertRuleEnabled",
    ("disable_alert_rule", "COMPENSATE"): "AlertRuleDisabled",
    ("release_probe_slot", "COMPENSATE"): "ProbeSlotReleased",
    ("deactivate_node", "COMPENSATE"): "NodeDeactivated",
}


class OnboardingSteps:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self.forward_operations: dict[str, Operation] = {
            "register_node": self._register_node,
            "assign_probe_slot": self._assign_probe_slot,
            "enable_alert_rule": self._enable_alert_rule,
        }
        self.compensation_operations: dict[str, Operation] = {
            "disable_alert_rule": self._disable_alert_rule,
            "release_probe_slot": self._release_probe_slot,
            "deactivate_node": self._deactivate_node,
        }

    def run_forward(
        self,
        step_name: str,
        saga_id: str,
        correlation_id: str,
        payload: dict[str, Any],
        on_success: CompletionCallback,
    ) -> dict[str, Any]:
        return self._execute(
            step_name,
            "FORWARD",
            saga_id,
            correlation_id,
            payload,
            self.forward_operations[step_name],
            on_success,
        )

    def run_compensation(
        self,
        step_name: str,
        saga_id: str,
        correlation_id: str,
        payload: dict[str, Any],
        on_success: CompletionCallback,
    ) -> dict[str, Any]:
        return self._execute(
            step_name,
            "COMPENSATE",
            saga_id,
            correlation_id,
            payload,
            self.compensation_operations[step_name],
            on_success,
        )

    def _execute(
        self,
        step_name: str,
        direction: SagaDirection,
        saga_id: str,
        correlation_id: str,
        payload: dict[str, Any],
        operation: Operation,
        on_success: CompletionCallback,
    ) -> dict[str, Any]:
        idempotency_key = f"{saga_id}:{step_name}:{direction}"
        try:
            result: dict[str, Any] | None = None
            was_cached = False
            with self._session_factory() as session, session.begin():
                existing = session.get(SagaIdempotencyRecord, idempotency_key)
                if existing is not None and existing.status in {
                    "SUCCEEDED",
                    "NO_OP_COMPENSATED",
                }:
                    result = dict(existing.result_json)
                    was_cached = True
                else:
                    record = SagaIdempotencyRecord(
                        idempotency_key=idempotency_key,
                        saga_id=saga_id,
                        step_name=step_name,
                        direction=direction,
                        status="RUNNING",
                        result_json={},
                    )
                    session.add(record)
                    session.flush()

                    operation_result = operation(session, saga_id, payload)
                    is_noop = (
                        direction == "COMPENSATE"
                        and operation_result.get("_no_op", False)
                    )
                    result = {
                        key: value
                        for key, value in operation_result.items()
                        if key != "_no_op"
                    }
                    step_status = "NO_OP_COMPENSATED" if is_noop else "SUCCEEDED"
                    record.status = step_status
                    record.result_json = result

                    session.add(
                        SagaStepLog(
                            saga_id=saga_id,
                            correlation_id=correlation_id,
                            step_name=step_name,
                            direction=direction,
                            status=step_status,
                            idempotency_key=idempotency_key,
                            completed_at=datetime.now(timezone.utc),
                        )
                    )
                    session.add(
                        SagaOutboxRecord(
                            idempotency_key=idempotency_key,
                            saga_id=saga_id,
                            correlation_id=correlation_id,
                            event_type=(
                                "StepCompensated"
                                if direction == "COMPENSATE"
                                else "StepCompleted"
                            ),
                            event_name=_EVENT_NAMES[(step_name, direction)],
                            payload_json={
                                "saga_id": saga_id,
                                "correlation_id": correlation_id,
                                "step_name": step_name,
                                "direction": direction,
                                "result": result,
                            },
                        )
                    )
                    on_success(session, result)

            if result is None:
                raise RuntimeError("Saga step completed without a result")
            if not was_cached:
                logger.info(
                    "Saga step completed",
                    extra={
                        "saga_id": saga_id,
                        "correlation_id": correlation_id,
                        "step_name": step_name,
                        "direction": direction,
                        "status": step_status,
                    },
                )
            return result
        except IntegrityError:
            with self._session_factory() as session:
                cached = session.get(SagaIdempotencyRecord, idempotency_key)
                if cached is not None and cached.status in {
                    "SUCCEEDED",
                    "NO_OP_COMPENSATED",
                }:
                    logger.info(
                        "Duplicate Saga step delivery returned cached result",
                        extra={
                            "saga_id": saga_id,
                            "correlation_id": correlation_id,
                            "step_name": step_name,
                            "direction": direction,
                            "status": cached.status,
                        },
                    )
                    return dict(cached.result_json)
            raise

    @staticmethod
    def _register_node(
        session: Session, saga_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        device_id = payload["device_id"]
        if session.get(SagaTargetRecord, device_id) is not None:
            raise SagaStepError(f"Device {device_id} already exists")
        session.add(
            SagaTargetRecord(
                device_id=device_id,
                saga_id=saga_id,
                name=payload["name"],
                device_type=payload["device_type"],
                ip_address=payload["ip_address"],
                status="PROVISIONING",
            )
        )
        return {"device_id": device_id, "status": "PROVISIONING"}

    @staticmethod
    def _assign_probe_slot(
        session: Session, saga_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        device_id = payload["device_id"]
        target = session.get(SagaTargetRecord, device_id)
        if target is None or target.saga_id != saga_id:
            raise SagaStepError(f"Cannot assign a probe to missing device {device_id}")
        existing = session.scalar(
            select(ProbeSlotRecord).where(ProbeSlotRecord.device_id == device_id)
        )
        if existing is not None:
            if existing.saga_id != saga_id:
                raise SagaStepError(f"Device {device_id} already has a probe slot")
            return {"slot_id": existing.id, "device_id": device_id}
        slot = ProbeSlotRecord(
            saga_id=saga_id,
            device_id=device_id,
            ip_address=payload["ip_address"],
        )
        session.add(slot)
        session.flush()
        return {"slot_id": slot.id, "device_id": device_id}

    @staticmethod
    def _enable_alert_rule(
        session: Session, saga_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        device = session.get(SagaTargetRecord, payload["device_id"])
        if device is None or device.saga_id != saga_id:
            raise SagaStepError("Cannot enable an alert rule for missing device")
        rule = session.get(AlertRuleRecord, device.device_id)
        if rule is None:
            rule = AlertRuleRecord(device_id=device.device_id, offline_threshold=3)
            session.add(rule)
        rule.enabled = True
        device.status = "active"
        return {"device_id": device.device_id, "enabled": True}

    @staticmethod
    def _disable_alert_rule(
        session: Session, saga_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        target = session.get(SagaTargetRecord, payload["device_id"])
        if target is None or target.saga_id != saga_id:
            return {"device_id": payload["device_id"], "enabled": False, "_no_op": True}
        rule = session.get(AlertRuleRecord, payload["device_id"])
        if rule is None or not rule.enabled:
            return {"device_id": payload["device_id"], "enabled": False, "_no_op": True}
        rule.enabled = False
        return {"device_id": payload["device_id"], "enabled": False}

    @staticmethod
    def _release_probe_slot(
        session: Session, saga_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        slot = session.scalar(
            select(ProbeSlotRecord).where(
                ProbeSlotRecord.device_id == payload["device_id"],
                ProbeSlotRecord.saga_id == saga_id,
            )
        )
        if slot is None:
            return {"device_id": payload["device_id"], "_no_op": True}
        session.delete(slot)
        return {"device_id": payload["device_id"], "released": True}

    @staticmethod
    def _deactivate_node(
        session: Session, saga_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        device = session.get(SagaTargetRecord, payload["device_id"])
        if (
            device is None
            or device.saga_id != saga_id
            or device.status == "DEPROVISIONED"
        ):
            return {
                "device_id": payload["device_id"],
                "status": "DEPROVISIONED",
                "_no_op": True,
            }
        device.status = "DEPROVISIONED"
        return {"device_id": device.device_id, "status": "DEPROVISIONED"}
