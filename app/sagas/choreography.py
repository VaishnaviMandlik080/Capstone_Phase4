from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Protocol, TypeVar
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class EventEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    correlation_id: UUID = Field(default_factory=uuid4)
    causation_id: UUID | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ProbeMarkedOffline(EventEnvelope):
    device_id: str
    message: str


class IncidentOpened(EventEnvelope):
    incident_id: str
    device_id: str


class EscalationNotified(EventEnvelope):
    incident_id: str
    channel: str = "webhook"


class EscalationFailed(EventEnvelope):
    incident_id: str
    reason: str


EventT = TypeVar("EventT", bound=EventEnvelope)
EventHandler = Callable[[Any], None]


class EventBus(Protocol):
    def subscribe(
        self, event_type: type[EventT], handler: Callable[[EventT], None]
    ) -> None: ...

    def publish(self, event: EventEnvelope) -> None: ...


class InProcessEventBus:
    """Synchronous event bus implementing the broker-swappable interface."""

    def __init__(self) -> None:
        self.published: list[EventEnvelope] = []
        self._handlers: dict[type[EventEnvelope], list[EventHandler]] = defaultdict(list)

    def subscribe(
        self, event_type: type[EventT], handler: Callable[[EventT], None]
    ) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: EventEnvelope) -> None:
        self.published.append(event)
        for handler in tuple(self._handlers.get(type(event), ())):
            handler(event)


class IncidentService:
    def __init__(self, event_bus: EventBus) -> None:
        self._event_bus = event_bus
        self.incidents: dict[str, dict[str, object]] = {}
        self._seen_event_ids: set[UUID] = set()
        event_bus.subscribe(ProbeMarkedOffline, self._on_probe_marked_offline)
        event_bus.subscribe(EscalationFailed, self._on_escalation_failed)

    def _on_probe_marked_offline(self, event: ProbeMarkedOffline) -> None:
        if event.event_id in self._seen_event_ids:
            return
        self._seen_event_ids.add(event.event_id)
        incident_id = str(uuid4())
        self.incidents[incident_id] = {
            "device_id": event.device_id,
            "status": "OPEN",
            "auto_paging_enabled": True,
            "compensation_count": 0,
        }
        self._event_bus.publish(
            IncidentOpened(
                incident_id=incident_id,
                device_id=event.device_id,
                correlation_id=event.correlation_id,
                causation_id=event.event_id,
            )
        )

    def _on_escalation_failed(self, event: EscalationFailed) -> None:
        if event.event_id in self._seen_event_ids:
            return
        self._seen_event_ids.add(event.event_id)
        incident = self.incidents.get(event.incident_id)
        if incident is None:
            return
        incident["status"] = "ESCALATION_UNDELIVERED"
        incident["auto_paging_enabled"] = False
        incident["compensation_count"] = int(incident["compensation_count"]) + 1


class NotificationService:
    def __init__(
        self,
        event_bus: EventBus,
        sender: Callable[[IncidentOpened], None],
        *,
        max_attempts: int = 3,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        self._event_bus = event_bus
        self._sender = sender
        self._max_attempts = max_attempts
        self._seen_event_ids: set[UUID] = set()
        event_bus.subscribe(IncidentOpened, self._on_incident_opened)

    def _on_incident_opened(self, event: IncidentOpened) -> None:
        if event.event_id in self._seen_event_ids:
            return
        self._seen_event_ids.add(event.event_id)

        failure: Exception | None = None
        for _ in range(self._max_attempts):
            try:
                self._sender(event)
            except Exception as error:
                failure = error
                continue
            self._event_bus.publish(
                EscalationNotified(
                    incident_id=event.incident_id,
                    correlation_id=event.correlation_id,
                    causation_id=event.event_id,
                )
            )
            return

        self._event_bus.publish(
            EscalationFailed(
                incident_id=event.incident_id,
                reason=str(failure or "Notification delivery failed"),
                correlation_id=event.correlation_id,
                causation_id=event.event_id,
            )
        )
