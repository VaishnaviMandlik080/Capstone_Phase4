from uuid import uuid4

from app.sagas.choreography import (
    EscalationFailed,
    EscalationNotified,
    IncidentOpened,
    IncidentService,
    InProcessEventBus,
    NotificationService,
    ProbeMarkedOffline,
)


def test_notification_failure_compensates_incident_and_deduplicates_event():
    bus = InProcessEventBus()
    incidents = IncidentService(bus)
    delivery_attempts = 0

    def fail_webhook(event):
        nonlocal delivery_attempts
        delivery_attempts += 1
        raise RuntimeError("webhook unavailable")

    NotificationService(bus, fail_webhook, max_attempts=3)
    correlation_id = uuid4()
    offline_event = ProbeMarkedOffline(
        device_id="RTR-CHOREO-01",
        message="Probe missed its offline threshold",
        correlation_id=correlation_id,
    )
    bus.publish(offline_event)

    opened = next(event for event in bus.published if isinstance(event, IncidentOpened))
    failed = next(event for event in bus.published if isinstance(event, EscalationFailed))
    incident = incidents.incidents[opened.incident_id]

    assert delivery_attempts == 3
    assert incident["status"] == "ESCALATION_UNDELIVERED"
    assert incident["auto_paging_enabled"] is False
    assert incident["compensation_count"] == 1
    assert all(event.correlation_id == correlation_id for event in bus.published)
    assert opened.causation_id == offline_event.event_id
    assert failed.causation_id == opened.event_id

    bus.publish(failed)
    bus.publish(failed)

    assert incident["compensation_count"] == 1


def test_successful_notification_emits_correlated_confirmation():
    bus = InProcessEventBus()
    IncidentService(bus)
    NotificationService(bus, lambda event: None)
    correlation_id = uuid4()

    bus.publish(
        ProbeMarkedOffline(
            device_id="RTR-CHOREO-02",
            message="Offline threshold exceeded",
            correlation_id=correlation_id,
        )
    )

    opened = next(event for event in bus.published if isinstance(event, IncidentOpened))
    notified = next(
        event for event in bus.published if isinstance(event, EscalationNotified)
    )
    assert notified.correlation_id == correlation_id
    assert notified.causation_id == opened.event_id
