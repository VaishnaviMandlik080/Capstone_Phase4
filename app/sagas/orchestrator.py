import random
import time
import traceback
from collections.abc import Callable
from datetime import datetime, timezone
import logging
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models import DeviceCreate
from app.sagas.models import (
    SagaDeadLetter,
    SagaExecution,
    SagaOutboxRecord,
    SagaStepLog,
)
from app.sagas.steps import OnboardingSteps, SagaStepError

logger = logging.getLogger(__name__)

_FORWARD_STEPS = (
    "register_node",
    "assign_probe_slot",
    "enable_alert_rule",
)
_COMPENSATIONS = {
    "register_node": "deactivate_node",
    "assign_probe_slot": "release_probe_slot",
    "enable_alert_rule": "disable_alert_rule",
}


class SagaCompensationFailedError(RuntimeError):
    def __init__(self, saga_id: str, step_name: str) -> None:
        super().__init__(
            f"Saga {saga_id} requires intervention; compensation failed at {step_name}"
        )
        self.saga_id = saga_id
        self.step_name = step_name


class SagaNotFoundError(LookupError):
    pass


class TargetOnboardingSaga:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        steps: OnboardingSteps | None = None,
        *,
        max_compensation_attempts: int = 3,
        backoff_base_seconds: float = 0.1,
        max_backoff_seconds: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if max_compensation_attempts < 1:
            raise ValueError("max_compensation_attempts must be at least one")
        if backoff_base_seconds < 0 or max_backoff_seconds < 0:
            raise ValueError("Backoff durations cannot be negative")

        self._session_factory = session_factory
        self.steps = steps or OnboardingSteps(session_factory)
        self._max_compensation_attempts = max_compensation_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._sleep = sleep
        self._jitter = jitter

    def execute(
        self,
        payload: DeviceCreate | dict[str, Any],
        *,
        saga_id: str | None = None,
        correlation_id: str | None = None,
    ) -> SagaExecution:
        device = (
            payload
            if isinstance(payload, DeviceCreate)
            else DeviceCreate.model_validate(payload)
        )
        data = device.model_dump(mode="json")
        saga_id = saga_id or str(uuid4())
        correlation_id = correlation_id or str(uuid4())
        self._create_execution(saga_id, correlation_id, data)
        logger.info(
            "Target onboarding Saga started",
            extra={"saga_id": saga_id, "correlation_id": correlation_id},
        )

        failed_step = "initialization"
        try:
            for index, step_name in enumerate(_FORWARD_STEPS):
                failed_step = step_name
                self._set_running_step(saga_id, index)
                self.steps.run_forward(
                    step_name,
                    saga_id,
                    correlation_id,
                    data,
                    lambda session, result, current=index: self._record_forward_success(
                        session, saga_id, current, step_name
                    ),
                )
            self._set_status(saga_id, "COMPLETED")
            logger.info(
                "Target onboarding Saga completed",
                extra={
                    "saga_id": saga_id,
                    "correlation_id": correlation_id,
                    "status": "COMPLETED",
                },
            )
        except Exception as error:
            logger.exception(
                "Target onboarding Saga step failed",
                extra={
                    "saga_id": saga_id,
                    "correlation_id": correlation_id,
                    "step_name": failed_step,
                },
            )
            self._record_failed_step(saga_id, failed_step, error)
            self._begin_compensation(saga_id, failed_step, error)
            try:
                self._run_compensations(saga_id)
            except SagaCompensationFailedError:
                raise
            raise SagaStepError(
                f"Onboarding Saga failed at {failed_step}: {error}"
            ) from error

        return self.get_execution(saga_id)

    def resume_failed_compensation(self, saga_id: str) -> SagaExecution:
        with self._session_factory() as session, session.begin():
            saga = session.get(SagaExecution, saga_id)
            if saga is None:
                raise SagaNotFoundError(f"Saga {saga_id} was not found")
            if saga.status != "COMPENSATION_FAILED":
                raise ValueError(f"Saga {saga_id} has no failed compensation to resume")
            dead_letter = session.scalar(
                select(SagaDeadLetter).where(SagaDeadLetter.saga_id == saga_id)
            )
            if dead_letter is None or dead_letter.status != "OPEN":
                raise ValueError(f"Saga {saga_id} has no open dead-letter entry")
            saga.status = "COMPENSATING"
            correlation_id = saga.correlation_id

        logger.info(
            "Resuming Saga compensation",
            extra={
                "saga_id": saga_id,
                "correlation_id": correlation_id,
                "status": "COMPENSATING",
            },
        )

        self._run_compensations(saga_id)
        return self.get_execution(saga_id)

    def get_execution(self, saga_id: str) -> SagaExecution:
        with self._session_factory() as session:
            saga = session.get(SagaExecution, saga_id)
            if saga is None:
                raise SagaNotFoundError(f"Saga {saga_id} was not found")
            session.expunge(saga)
            return saga

    def _create_execution(
        self, saga_id: str, correlation_id: str, payload: dict[str, Any]
    ) -> None:
        with self._session_factory() as session, session.begin():
            session.add(
                SagaExecution(
                    saga_id=saga_id,
                    correlation_id=correlation_id,
                    workflow_type="TargetOnboarding",
                    status="PENDING",
                    payload_json=payload,
                    compensation_plan_json=[],
                    current_step_index=0,
                )
            )

    def _set_running_step(self, saga_id: str, step_index: int) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            saga.status = "RUNNING"
            saga.current_step_index = step_index

    @staticmethod
    def _record_forward_success(
        session: Session,
        saga_id: str,
        step_index: int,
        forward_step: str,
    ) -> None:
        saga = TargetOnboardingSaga._required_saga(session, saga_id)
        compensation = _COMPENSATIONS[forward_step]
        plan = list(saga.compensation_plan_json or [])
        if compensation not in plan:
            plan.append(compensation)
        saga.compensation_plan_json = plan
        saga.current_step_index = step_index + 1
        saga.status = "RUNNING"

    def _record_failed_step(
        self, saga_id: str, step_name: str, error: Exception
    ) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            session.add(
                SagaStepLog(
                    saga_id=saga_id,
                    correlation_id=saga.correlation_id,
                    step_name=step_name,
                    direction="FORWARD",
                    status="FAILED",
                    idempotency_key=f"{saga_id}:{step_name}:FORWARD",
                    error_message=str(error),
                    completed_at=datetime.now(timezone.utc),
                )
            )

    def _begin_compensation(
        self, saga_id: str, failed_step: str, error: Exception
    ) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            saga.status = "COMPENSATING"
            saga.error_reason = str(error)
            plan = list(reversed(saga.compensation_plan_json or []))
            failed_compensation = _COMPENSATIONS.get(failed_step)
            if failed_compensation is not None and failed_compensation not in plan:
                plan.insert(0, failed_compensation)
            saga.compensation_plan_json = plan
            saga.current_step_index = 0

    def _run_compensations(self, saga_id: str) -> None:
        saga = self.get_execution(saga_id)
        plan = list(saga.compensation_plan_json or [])
        start_index = saga.current_step_index
        for index in range(start_index, len(plan)):
            step_name = plan[index]
            last_error: Exception | None = None
            for attempt in range(1, self._max_compensation_attempts + 1):
                self._set_compensating_step(saga_id, index)
                try:
                    self.steps.run_compensation(
                        step_name,
                        saga_id,
                        saga.correlation_id,
                        saga.payload_json,
                        lambda session, result, current=index: self._record_compensation_success(
                            session, saga_id, current
                        ),
                    )
                    last_error = None
                    break
                except Exception as error:
                    last_error = error
                    self._record_failed_compensation(
                        saga_id, step_name, error
                    )
                    if attempt < self._max_compensation_attempts:
                        self._sleep(self._backoff_delay(attempt))

            if last_error is not None:
                self._mark_compensation_failed(
                    saga_id, index, step_name, last_error
                )
                raise SagaCompensationFailedError(saga_id, step_name) from last_error

        self._mark_rolled_back(saga_id)

    def _set_compensating_step(self, saga_id: str, step_index: int) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            saga.status = "COMPENSATING"
            saga.current_step_index = step_index

    @staticmethod
    def _record_compensation_success(
        session: Session, saga_id: str, step_index: int
    ) -> None:
        saga = TargetOnboardingSaga._required_saga(session, saga_id)
        saga.current_step_index = step_index + 1
        saga.status = "COMPENSATING"

    def _record_failed_compensation(
        self, saga_id: str, step_name: str, error: Exception
    ) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            session.add(
                SagaStepLog(
                    saga_id=saga_id,
                    correlation_id=saga.correlation_id,
                    step_name=step_name,
                    direction="COMPENSATE",
                    status="FAILED",
                    idempotency_key=f"{saga_id}:{step_name}:COMPENSATE",
                    error_message=str(error),
                    completed_at=datetime.now(timezone.utc),
                )
            )

    def _mark_compensation_failed(
        self,
        saga_id: str,
        step_index: int,
        step_name: str,
        error: Exception,
    ) -> None:
        stack_trace = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            correlation_id = saga.correlation_id
            saga.status = "COMPENSATION_FAILED"
            saga.current_step_index = step_index
            dead_letter = session.scalar(
                select(SagaDeadLetter).where(SagaDeadLetter.saga_id == saga_id)
            )
            if dead_letter is None:
                dead_letter = SagaDeadLetter(
                    saga_id=saga_id,
                    failed_step_index=step_index,
                    step_name=step_name,
                    stack_trace=stack_trace,
                    payload_json={
                        "payload": saga.payload_json,
                        "compensation_plan": saga.compensation_plan_json,
                    },
                    attempts=self._max_compensation_attempts,
                    status="OPEN",
                )
                session.add(dead_letter)
            else:
                dead_letter.failed_step_index = step_index
                dead_letter.step_name = step_name
                dead_letter.stack_trace = stack_trace
                dead_letter.attempts += self._max_compensation_attempts
                dead_letter.status = "OPEN"
                dead_letter.resolved_at = None

            event_key = f"{saga_id}:SagaInterventionRequired:{step_index}"
            existing_event = session.scalar(
                select(SagaOutboxRecord).where(
                    SagaOutboxRecord.idempotency_key == event_key
                )
            )
            if existing_event is None:
                session.add(
                    SagaOutboxRecord(
                        idempotency_key=event_key,
                        saga_id=saga_id,
                        correlation_id=correlation_id,
                        event_type="SagaInterventionRequired",
                        event_name="SagaInterventionRequired",
                        priority="HIGH",
                        payload_json={
                            "saga_id": saga_id,
                            "step_name": step_name,
                            "failed_step_index": step_index,
                            "error": str(error),
                        },
                    )
                )
        logger.error(
            "Saga compensation exhausted retries",
            extra={
                "saga_id": saga_id,
                "correlation_id": correlation_id,
                "step_name": step_name,
                "failed_step_index": step_index,
                "status": "COMPENSATION_FAILED",
            },
        )

    def _mark_rolled_back(self, saga_id: str) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            saga.status = "ROLLED_BACK"
            dead_letter = session.scalar(
                select(SagaDeadLetter).where(SagaDeadLetter.saga_id == saga_id)
            )
            if dead_letter is not None:
                dead_letter.status = "RESOLVED"
                dead_letter.resolved_at = datetime.now(timezone.utc)

    def _backoff_delay(self, attempt: int) -> float:
        maximum = min(
            self._max_backoff_seconds,
            self._backoff_base_seconds * (2 ** (attempt - 1)),
        )
        return self._jitter(0.0, maximum)

    def _set_status(self, saga_id: str, status: str) -> None:
        with self._session_factory() as session, session.begin():
            saga = self._required_saga(session, saga_id)
            saga.status = status

    @staticmethod
    def _required_saga(session: Session, saga_id: str) -> SagaExecution:
        saga = session.get(SagaExecution, saga_id)
        if saga is None:
            raise SagaNotFoundError(f"Saga {saga_id} was not found")
        return saga
