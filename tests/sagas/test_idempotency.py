from sqlalchemy import func, select

from app.sagas.models import (
    ProbeSlotRecord,
    SagaExecution,
    SagaIdempotencyRecord,
    SagaOutboxRecord,
)
from app.sagas.orchestrator import TargetOnboardingSaga
from app.sagas.steps import OnboardingSteps
from tests.sagas.payloads import onboarding_payload


def test_duplicate_probe_assignment_creates_one_slot_and_outbox_event(
    saga_session_factory,
):
    steps = OnboardingSteps(saga_session_factory)
    saga = TargetOnboardingSaga(saga_session_factory, steps)
    payload = onboarding_payload()
    execution = saga.execute(payload)

    result_one = steps.run_forward(
        "assign_probe_slot",
        execution.saga_id,
        execution.correlation_id,
        payload,
        lambda session, result: None,
    )
    result_two = steps.run_forward(
        "assign_probe_slot",
        execution.saga_id,
        execution.correlation_id,
        payload,
        lambda session, result: None,
    )

    with saga_session_factory() as session:
        slot_count = session.scalar(select(func.count(ProbeSlotRecord.id)))
        event_count = session.scalar(
            select(func.count(SagaOutboxRecord.id)).where(
                SagaOutboxRecord.event_name == "ProbeSlotAssigned"
            )
        )
        idem = session.get(
            SagaIdempotencyRecord,
            f"{execution.saga_id}:assign_probe_slot:FORWARD",
        )

    assert result_one == result_two
    assert slot_count == 1
    assert event_count == 1
    assert idem is not None and idem.status == "SUCCEEDED"


def test_compensating_unassigned_probe_slot_is_idempotent_noop(
    saga_session_factory,
):
    steps = OnboardingSteps(saga_session_factory)

    with saga_session_factory() as session, session.begin():
        session.add(
            SagaExecution(
                saga_id="00000000-0000-0000-0000-000000000001",
                correlation_id="00000000-0000-0000-0000-000000000001",
                workflow_type="TargetOnboarding",
                status="RUNNING",
                payload_json=onboarding_payload("NO-PROBE"),
                current_step_index=0,
                compensation_plan_json=[],
            )
        )

    noop_saga_id = "00000000-0000-0000-0000-000000000001"
    noop_payload = onboarding_payload("NO-PROBE")
    first = steps.run_compensation(
        "release_probe_slot",
        noop_saga_id,
        noop_saga_id,
        noop_payload,
        lambda session, result: None,
    )
    second = steps.run_compensation(
        "release_probe_slot",
        noop_saga_id,
        noop_saga_id,
        noop_payload,
        lambda session, result: None,
    )

    with saga_session_factory() as session:
        idem = session.get(
            SagaIdempotencyRecord,
            f"{noop_saga_id}:release_probe_slot:COMPENSATE",
        )
        event_count = session.scalar(
            select(func.count(SagaOutboxRecord.id)).where(
                SagaOutboxRecord.idempotency_key
                == f"{noop_saga_id}:release_probe_slot:COMPENSATE"
            )
        )

    assert first == second == {"device_id": "NO-PROBE"}
    assert idem is not None and idem.status == "NO_OP_COMPENSATED"
    assert event_count == 1
