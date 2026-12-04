"""Reconcile busy-time SDK deliveries against Claude's native result UUIDs."""

from dataclasses import dataclass

from twicc.agent import session_move_gate
from twicc.request_origin import capture_origin, origin_scope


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
            response = await agent._client._query._send_control_request(
                {"subtype": "cancel_async_message", "message_uuid": delivery.uuid}, timeout=10,
            )
            if response == {"cancelled": True, "message_uuid": delivery.uuid}:
                self.pending.pop(delivery.uuid, None)
                reservation.boundary.pop(delivery.uuid, None)
                agent._turn_trigger_forget_delivery(delivery.uuid)
                session_move_gate.retain_native(
                    agent.session_id, delivery.request_id, delivery.ingress,
                    lambda item=delivery: self._redeliver(agent.session_id, item),
                )
                await agent.withdraw_move_receipt(delivery)
            elif isinstance(response, dict) and response.get("cancelled") is False:
                # The CLI can absorb it in the current turn or start a separate
                # turn before TwiCC reads the result. Only the result decides.
                reservation.boundary[delivery.uuid] = delivery
            else:
                raise session_move_gate.GateError("move_changed")

    @staticmethod
    async def _redeliver(session_id, delivery):
        from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager

        with origin_scope(delivery.origin):
            await get_claude_code_agent_manager()._send_saved_content(session_id, delivery.kwargs, delivery.logical_id)
