from sqlalchemy import select

from app.db.models import DeviceRecord
from app.sagas.models import (
    AlertRuleRecord,
    ProbeSlotRecord,
    SagaDeadLetter,
    SagaExecution,
    SagaIdempotencyRecord,
    SagaOutboxRecord,
    SagaStepLog,
    SagaTargetRecord,
)
from app.sagas.orchestrator import (
    SagaCompensationFailedError,
    TargetOnboardingSaga,
)
from app.sagas.steps import OnboardingSteps, SagaStepError
from tests.sagas.payloads import onboarding_payload


def test_happy_path_completes_and_provisions_all_resources(saga_session_factory):
    saga = TargetOnboardingSaga(saga_session_factory)

    execution = saga.execute(onboarding_payload())

    assert execution.status == "COMPLETED"
    with saga_session_factory() as session:
        device = session.get(SagaTargetRecord, "SAGA-RTR-01")
        probe_slot = session.scalar(select(ProbeSlotRecord))
        alert_rule = session.get(AlertRuleRecord, "SAGA-RTR-01")
        public_device = session.get(DeviceRecord, "SAGA-RTR-01")
        logs = session.scalars(
            select(SagaStepLog).order_by(SagaStepLog.id)
        ).all()
    assert device is not None
    assert device.status == "active"
    assert probe_slot is not None
    assert alert_rule is not None and alert_rule.enabled
    assert public_device is None
    assert [log.step_name for log in logs] == [
        "register_node",
        "assign_probe_slot",
        "enable_alert_rule",
    ]
    assert all(log.correlation_id == execution.correlation_id for log in logs)


def test_step_three_failure_compensates_in_lifo_order(
    saga_session_factory,
):
    steps = OnboardingSteps(saga_session_factory)

    def fail_alert_setup(session, saga_id, payload):
        raise SagaStepError("alert rule service unavailable")

    steps.forward_operations["enable_alert_rule"] = fail_alert_setup
    saga = TargetOnboardingSaga(saga_session_factory, steps)

    try:
        saga.execute(onboarding_payload())
    except SagaStepError as error:
        assert "enable_alert_rule" in str(error)
    else:
        raise AssertionError("Expected the third onboarding step to fail")

    with saga_session_factory() as session:
        execution = session.scalar(select(SagaExecution))
        device = session.get(SagaTargetRecord, "SAGA-RTR-01")
        probe_slot = session.scalar(select(ProbeSlotRecord))
        alert_rule = session.get(AlertRuleRecord, "SAGA-RTR-01")
        compensation_logs = session.scalars(
            select(SagaStepLog)
            .where(SagaStepLog.direction == "COMPENSATE")
            .order_by(SagaStepLog.id)
        ).all()

    assert execution is not None and execution.status == "ROLLED_BACK"
    assert device is not None and device.status == "DEPROVISIONED"
    assert probe_slot is None
    assert alert_rule is None
    assert [log.step_name for log in compensation_logs] == [
        "disable_alert_rule",
        "release_probe_slot",
        "deactivate_node",
    ]
    assert compensation_logs[0].status == "NO_OP_COMPENSATED"


def test_timed_out_slot_assignment_rolls_back_before_noop_compensation(
    saga_session_factory,
):
    steps = OnboardingSteps(saga_session_factory)
    assign_slot = steps.forward_operations["assign_probe_slot"]

    def assign_then_timeout(session, saga_id, payload):
        assign_slot(session, saga_id, payload)
        raise RuntimeError("worker timed out before transaction commit")

    steps.forward_operations["assign_probe_slot"] = assign_then_timeout
    saga = TargetOnboardingSaga(saga_session_factory, steps)

    try:
        saga.execute(onboarding_payload())
    except SagaStepError:
        pass
    else:
        raise AssertionError("Expected the simulated slot assignment timeout")

    with saga_session_factory() as session:
        execution = session.scalar(select(SagaExecution))
        assert execution is not None
        slot = session.scalar(select(ProbeSlotRecord))
        assignment_key = session.get(
            SagaIdempotencyRecord,
            f"{execution.saga_id}:assign_probe_slot:FORWARD",
        )
        assignment_events = session.scalars(
            select(SagaOutboxRecord).where(
                SagaOutboxRecord.event_name == "ProbeSlotAssigned"
            )
        ).all()
        compensation_log = session.scalar(
            select(SagaStepLog).where(
                SagaStepLog.step_name == "release_probe_slot"
            )
        )

    assert slot is None
    assert assignment_key is None
    assert assignment_events == []
    assert compensation_log is not None
    assert compensation_log.status == "NO_OP_COMPENSATED"


def test_transient_compensation_failures_retry_and_rollback(
    saga_session_factory,
):
    steps = OnboardingSteps(saga_session_factory)
    original_release = steps.compensation_operations["release_probe_slot"]
    attempts = 0

    def fail_twice_then_release(session, saga_id, payload):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("simulated database deadlock")
        return original_release(session, saga_id, payload)

    def fail_alert_setup(session, saga_id, payload):
        raise SagaStepError("alert rule service unavailable")

    steps.forward_operations["enable_alert_rule"] = fail_alert_setup
    steps.compensation_operations["release_probe_slot"] = fail_twice_then_release
    saga = TargetOnboardingSaga(
        saga_session_factory,
        steps,
        backoff_base_seconds=0,
        max_backoff_seconds=0,
        sleep=lambda delay: None,
    )

    try:
        saga.execute(onboarding_payload())
    except SagaStepError:
        pass
    else:
        raise AssertionError("Expected forward failure after compensation")

    with saga_session_factory() as session:
        execution = session.scalar(select(SagaExecution))
        failed_attempts = session.scalars(
            select(SagaStepLog).where(
                SagaStepLog.step_name == "release_probe_slot",
                SagaStepLog.status == "FAILED",
            )
        ).all()

    assert attempts == 3
    assert execution is not None and execution.status == "ROLLED_BACK"
    assert len(failed_attempts) == 2


def test_persistent_failure_enters_dlq_and_resumes_after_recovery(
    saga_session_factory,
):
    steps = OnboardingSteps(saga_session_factory)
    original_release = steps.compensation_operations["release_probe_slot"]
    saga = TargetOnboardingSaga(
        saga_session_factory,
        steps,
        backoff_base_seconds=0,
        max_backoff_seconds=0,
        sleep=lambda delay: None,
    )

    def fail_alert_setup(session, saga_id, payload):
        raise SagaStepError("alert rule service unavailable")

    def fail_release(session, saga_id, payload):
        raise RuntimeError("persistent simulated database deadlock")

    steps.forward_operations["enable_alert_rule"] = fail_alert_setup
    steps.compensation_operations["release_probe_slot"] = fail_release

    try:
        saga.execute(onboarding_payload())
    except SagaCompensationFailedError as error:
        saga_id = error.saga_id
    else:
        raise AssertionError("Expected compensation to enter the dead-letter queue")

    with saga_session_factory() as session:
        execution = session.get(SagaExecution, saga_id)
        dead_letter = session.scalar(
            select(SagaDeadLetter).where(SagaDeadLetter.saga_id == saga_id)
        )
        intervention_events = session.scalars(
            select(SagaOutboxRecord).where(
                SagaOutboxRecord.event_name == "SagaInterventionRequired"
            )
        ).all()

    assert execution is not None and execution.status == "COMPENSATION_FAILED"
    assert execution.current_step_index == 1
    assert dead_letter is not None
    assert dead_letter.failed_step_index == 1
    assert dead_letter.step_name == "release_probe_slot"
    assert dead_letter.attempts == 3
    assert "persistent simulated database deadlock" in dead_letter.stack_trace
    assert len(intervention_events) == 1
    assert intervention_events[0].priority == "HIGH"
    assert intervention_events[0].event_type == "SagaInterventionRequired"

    steps.compensation_operations["release_probe_slot"] = original_release
    recovered = saga.resume_failed_compensation(saga_id)

    with saga_session_factory() as session:
        recovered_dead_letter = session.scalar(
            select(SagaDeadLetter).where(SagaDeadLetter.saga_id == saga_id)
        )
        device = session.get(SagaTargetRecord, "SAGA-RTR-01")
        remaining_slot = session.scalar(select(ProbeSlotRecord))

    assert recovered.status == "ROLLED_BACK"
    assert recovered_dead_letter is not None
    assert recovered_dead_letter.status == "RESOLVED"
    assert device is not None and device.status == "DEPROVISIONED"
    assert remaining_slot is None
