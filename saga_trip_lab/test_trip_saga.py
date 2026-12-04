import asyncio
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, patch

import trip_saga_lab as lab


def baseline_steps():
    return [
        lab.BookingStep("book_flight", lab.book_flight, lab.cancel_flight),
        lab.BookingStep("book_hotel", lab.book_hotel, lab.cancel_hotel),
        lab.BookingStep("book_cab", lab.book_cab, lab.cancel_cab),
        lab.BookingStep("book_concert", lab.book_concert_ticket, lab.cannot_refund_concert),
    ]


class TripSagaTests(unittest.IsolatedAsyncioTestCase):
    async def test_scenario_a_orchestration_rollback(self):
        ctx = lab.TripContext(fail_cab=True)
        output = io.StringIO()
        with redirect_stdout(output):
            orchestrator = lab.TripSagaOrchestrator(baseline_steps(), lab.IdempotencyRegistry())
            await orchestrator.execute(ctx)

        text = output.getvalue()
        self.assertEqual(orchestrator.status, "ROLLED_BACK")
        self.assertIn("Cancelled reservation", text)
        self.assertIn("Cancelled flight", text)
        self.assertLess(text.index("Cancelled reservation"), text.index("Cancelled flight"))
        self.assertIsNone(ctx.flight_ref)
        self.assertIsNone(ctx.hotel_ref)
        self.assertIsNone(ctx.concert_ref)

    async def test_scenario_b_choreography_failure_chain(self):
        ctx = lab.TripContext(fail_cab=True)
        bus = lab.TripEventBus(lab.IdempotencyRegistry())
        lab.build_choreographed_trip(bus)
        await bus.publish(lab.BookingEvent("TripRequested", ctx.correlation_id), ctx)

        self.assertEqual(
            bus.event_log,
            ["TripRequested", "FlightBooked", "HotelBooked", "CabBookingFailed", "HotelCancelled", "FlightCancelled"],
        )
        self.assertIsNone(ctx.flight_ref)
        self.assertIsNone(ctx.hotel_ref)
        self.assertIsNone(ctx.concert_ref)

    async def test_scenario_c_full_success(self):
        ctx = lab.TripContext(fail_cab=False)
        orchestrator = lab.TripSagaOrchestrator(baseline_steps(), lab.IdempotencyRegistry())
        await orchestrator.execute(ctx)

        self.assertEqual(orchestrator.status, "COMPLETED")
        self.assertTrue(all((ctx.flight_ref, ctx.hotel_ref, ctx.cab_ref, ctx.concert_ref)))

    async def test_choreography_success_chain(self):
        ctx = lab.TripContext(fail_cab=False)
        bus = lab.TripEventBus(lab.IdempotencyRegistry())
        lab.build_choreographed_trip(bus)
        await bus.publish(lab.BookingEvent("TripRequested", ctx.correlation_id), ctx)

        self.assertEqual(
            bus.event_log,
            ["TripRequested", "FlightBooked", "HotelBooked", "CabBooked", "ConcertBooked"],
        )
        self.assertTrue(all((ctx.flight_ref, ctx.hotel_ref, ctx.cab_ref, ctx.concert_ref)))

    async def test_event_correlation_and_causation_chain(self):
        ctx = lab.TripContext(fail_cab=False)
        bus = lab.TripEventBus(lab.IdempotencyRegistry())
        lab.build_choreographed_trip(bus)
        original_publish = bus.publish
        published_events = []

        async def recording_publish(event, context):
            published_events.append(event)
            await original_publish(event, context)

        bus.publish = recording_publish
        root = lab.BookingEvent("TripRequested", ctx.correlation_id)
        await bus.publish(root, ctx)

        self.assertEqual(
            [event.event_type for event in published_events],
            ["TripRequested", "FlightBooked", "HotelBooked", "CabBooked", "ConcertBooked"],
        )
        self.assertTrue(all(event.correlation_id == ctx.correlation_id for event in published_events))
        self.assertIsNone(published_events[0].causation_id)
        for child, parent in zip(published_events[1:], published_events):
            self.assertEqual(child.causation_id, parent.event_id)

    async def test_replaying_same_event_is_ignored(self):
        ctx = lab.TripContext(fail_cab=False)
        bus = lab.TripEventBus(lab.IdempotencyRegistry())
        lab.build_choreographed_trip(bus)
        event = lab.BookingEvent("TripRequested", ctx.correlation_id)
        await bus.publish(event, ctx)
        log_length = len(bus.event_log)
        await bus.publish(event, ctx)
        self.assertEqual(len(bus.event_log), log_length)

    async def test_misplaced_pivot_is_unrecoverable(self):
        ctx = lab.TripContext(fail_cab=True)
        steps = [
            lab.BookingStep("book_concert", lab.book_concert_ticket, lab.cannot_refund_concert),
            lab.BookingStep("book_flight", lab.book_flight, lab.cancel_flight),
            lab.BookingStep("book_hotel", lab.book_hotel, lab.cancel_hotel),
            lab.BookingStep("book_cab", lab.book_cab, lab.cancel_cab),
        ]
        orchestrator = lab.TripSagaOrchestrator(steps, lab.IdempotencyRegistry())

        with self.assertRaises(lab.NonRefundablePivotError):
            await orchestrator.execute(ctx)
        self.assertIsNotNone(ctx.concert_ref)

    async def test_retry_idempotency_reuses_references_and_actions_once(self):
        ctx = lab.TripContext(fail_cab=False)
        registry = lab.IdempotencyRegistry()
        orchestrator = lab.TripSagaOrchestrator(baseline_steps(), registry)

        with patch.object(lab, "book_flight", wraps=lab.book_flight) as flight, \
             patch.object(lab, "book_hotel", wraps=lab.book_hotel) as hotel, \
             patch.object(lab, "book_cab", wraps=lab.book_cab) as cab, \
             patch.object(lab, "book_concert_ticket", wraps=lab.book_concert_ticket) as concert:
            steps = [
                lab.BookingStep("book_flight", flight, lab.cancel_flight),
                lab.BookingStep("book_hotel", hotel, lab.cancel_hotel),
                lab.BookingStep("book_cab", cab, lab.cancel_cab),
                lab.BookingStep("book_concert", concert, lab.cannot_refund_concert),
            ]
            orchestrator = lab.TripSagaOrchestrator(steps, registry)
            await orchestrator.execute(ctx)
            original_refs = (ctx.flight_ref, ctx.hotel_ref, ctx.cab_ref, ctx.concert_ref)
            await orchestrator.execute(ctx)

        self.assertEqual((ctx.flight_ref, ctx.hotel_ref, ctx.cab_ref, ctx.concert_ref), original_refs)
        flight.assert_called_once_with(ctx)
        hotel.assert_called_once_with(ctx)
        cab.assert_called_once_with(ctx)
        concert.assert_called_once_with(ctx)

    async def test_netpulse_rule_failure_prevents_paging(self):
        calls = []

        async def register_node(ctx):
            calls.append("register_node")
            return True

        async def assign_probe_slot(ctx):
            calls.append("assign_probe_slot")
            return True

        async def enable_alert_rule(ctx):
            calls.append("enable_alert_rule")
            raise RuntimeError("rule setup failed")

        async def page_oncall_sre(ctx):
            calls.append("page_oncall_sre")
            return True

        handlers = [register_node, assign_probe_slot, enable_alert_rule, page_oncall_sre]
        ctx = lab.TripContext()
        for handler in handlers:
            try:
                await handler(ctx)
            except RuntimeError:
                break
        self.assertEqual(calls, ["register_node", "assign_probe_slot", "enable_alert_rule"])
        self.assertNotIn("page_oncall_sre", calls)

    async def test_post_pivot_notification_retries_then_deduplicates(self):
        registry = lab.IdempotencyRegistry()
        ctx = lab.TripContext(fail_cab=False)
        ctx.concert_ref = "VIP-TEST"
        key = f"trip:{ctx.trip_id}:itinerary"
        attempt_count = {"value": 0}
        sent = {"value": 0}

        async def send_notification():
            attempt_count["value"] += 1
            if attempt_count["value"] == 1:
                raise RuntimeError("temporary delivery failure")
            sent["value"] += 1

        async def deliver_with_bounded_retries():
            if await registry.has_succeeded(key):
                return
            for _ in range(3):
                try:
                    await send_notification()
                    await registry.record_success(key, {"sent": True})
                    return
                except RuntimeError:
                    continue

        await deliver_with_bounded_retries()
        await deliver_with_bounded_retries()
        self.assertEqual(sent["value"], 1)
        self.assertEqual(attempt_count["value"], 2)
        self.assertIsNotNone(ctx.concert_ref)

    async def test_post_pivot_notification_exhaustion_remains_unfinished(self):
        registry = lab.IdempotencyRegistry()
        ctx = lab.TripContext(fail_cab=False)
        ctx.concert_ref = "VIP-TEST"
        key = f"trip:{ctx.trip_id}:loyalty"
        attempts = 0

        async def send_notification():
            nonlocal attempts
            attempts += 1
            raise RuntimeError("delivery unavailable")

        async def deliver():
            if await registry.has_succeeded(key):
                return True
            for _ in range(3):
                try:
                    await send_notification()
                    await registry.record_success(key, {"sent": True})
                    return True
                except RuntimeError:
                    continue
            return False

        complete = await deliver()
        self.assertFalse(complete)
        self.assertEqual(attempts, 3)
        self.assertIsNotNone(ctx.concert_ref)
        self.assertFalse(await registry.has_succeeded(key))


if __name__ == "__main__":
    unittest.main()
