"""Reconcile busy-time SDK deliveries against Claude's native result UUIDs."""

from dataclasses import dataclass

from twicc.agent import session_move_gate
from twicc.request_origin import capture_origin

from . import move_recovery


@dataclass
class Delivery:
    uuid: str
    logical_id: str
    generation: int
    kwargs: dict
    origin: object
    request_id: str | None
    ingress: str
    # Result of the *first* physical turn ending after SDK admission.
    absorbed: bool | None = None
    recovery: move_recovery.Record | None = None


class MoveBoundary:
    def __init__(self):
        self.generation = 0
        self.pending = {}

    def note(self, session_id, native_uuid, logical_id, kwargs):
        ticket = session_move_gate.current_ticket(session_id)
        self.pending[native_uuid] = Delivery(
            native_uuid, logical_id, self.generation, kwargs, capture_origin(),
            ticket.request_id if ticket else logical_id, ticket.origin if ticket else "provider",
        )

    def result(self, result):
        ids = set(getattr(result, "user_message_uuids", None) or ())
        if first := getattr(result, "user_message_uuid", None):
            ids.add(first)
        for delivery in self.pending.values():
            if delivery.generation == self.generation:
                delivery.absorbed = delivery.uuid in ids and len(ids) > 1
        self.generation += 1
        for native_id in ids:
            self.pending.pop(native_id, None)

    async def withdraw(self, agent, reservation):
        # Include an admission that held the lane when the user reserved it.
        deliveries = {**reservation.boundary, **self.pending}
        for delivery in deliveries.values():
            if delivery.absorbed is True:
                continue
            if delivery.recovery is not None:
                # A previous control request had no usable reply. Its held ticket
                # already owns this UUID. Never prepare a second recovery record.
                verdict = await delivery.recovery.reconcile()
                if verdict == "held":
                    reservation.boundary.pop(delivery.uuid, None)
                    continue
                if verdict == "delivered":
                    self.pending.pop(delivery.uuid, None)
                    raise session_move_gate.GateError("move_changed")
                raise session_move_gate.GateError("move_send_uncertain")
            record = await move_recovery.prepare(agent, reservation, delivery)
            delivery.recovery = record
            try:
                response = await agent._client._query._send_control_request(
                    {"subtype": "cancel_async_message", "message_uuid": delivery.uuid}, timeout=10,
                )
            except BaseException:
                session_move_gate.retain_native(record.session, record.request, record.origin, record.send, recovery=record)
                raise
            if response == {"cancelled": True, "message_uuid": delivery.uuid}:
                self.pending.pop(delivery.uuid, None)
                reservation.boundary.pop(delivery.uuid, None)
                agent._turn_trigger_forget_delivery(delivery.uuid)
                session_move_gate.retain_native(record.session, record.request, record.origin, record.send, recovery=record)
                await record.set_phase("held")
                await agent.withdraw_move_receipt(delivery)
            elif isinstance(response, dict) and response.get("cancelled") is False:
                # The CLI can absorb it in the current turn or start a separate
                # turn before TwiCC reads the result. Only the result decides.
                await record.forget()
                delivery.recovery = None
                reservation.boundary[delivery.uuid] = delivery
            else:
                session_move_gate.retain_native(record.session, record.request, record.origin, record.send, recovery=record)
                raise session_move_gate.GateError("move_changed")
