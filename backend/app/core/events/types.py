"""Domain event types (spec 11) and which worker queues receive each one."""

from __future__ import annotations

from enum import StrEnum


class EventType(StrEnum):
    CALL_STARTED = "call.started"
    CALL_COMPLETED = "call.completed"
    CALL_ANALYZED = "call.analyzed"
    CALL_SUMMARIZED = "call.summarized"
    TRANSFER_FAILED = "transfer.failed"
    BOOKING_CREATED = "booking.created"
    BOOKING_UPDATED = "booking.updated"
    BOOKING_CANCELLED = "booking.cancelled"
    CALLBACK_CREATED = "callback.created"
    LEAD_RECEIVED = "lead.received"
    QUOTE_SENT = "quote.sent"
    QUOTE_ACCEPTED = "quote.accepted"
    QUOTE_DECLINED = "quote.declined"
    JOB_COMPLETED = "job.completed"
    JOB_UPDATED = "job.updated"  # dashboard live updates only (SSE), no worker
    REVIEW_FEEDBACK_RECEIVED = "review.feedback_received"
    CONTACT_OPTED_OUT = "contact.opted_out"
    TENANT_CREATED = "tenant.created"
    TENANT_LIVE = "tenant.live"
    TENANT_CONFIG_CHANGED = "tenant.config_changed"
    TENANT_BILLING_CHANGED = "tenant.billing_changed"
    PROVISIONING_REQUESTED = "tenant.provisioning_requested"
    INTEGRATION_UNHEALTHY = "integration.unhealthy"
    USAGE_RECORDED = "usage.recorded"


# event type -> queues. Workers that don't exist yet still get their queue so nothing is lost; each phase
# that adds a worker starts consuming. (spec 11 table)
ROUTES: dict[EventType, tuple[str, ...]] = {
    # provisioner: an onboarding tenant's first call completes the "test call" step (ignored once live)
    EventType.CALL_COMPLETED: ("summarizer", "usage_meter", "recordings", "scorer", "provisioner"),
    EventType.CALL_SUMMARIZED: ("notifier",),
    EventType.CALL_ANALYZED: ("summarizer",),
    EventType.TRANSFER_FAILED: ("notifier",),
    EventType.BOOKING_CREATED: ("notifier", "followup_scheduler", "crm_sync", "calendar_sync"),
    EventType.BOOKING_UPDATED: ("crm_sync", "calendar_sync"),
    EventType.BOOKING_CANCELLED: ("crm_sync", "calendar_sync"),
    EventType.CALLBACK_CREATED: ("notifier", "followup_scheduler"),
    EventType.LEAD_RECEIVED: ("lead_responder",),
    EventType.QUOTE_SENT: ("followup_scheduler", "crm_sync"),
    EventType.QUOTE_ACCEPTED: ("crm_sync",),
    EventType.QUOTE_DECLINED: ("crm_sync",),
    EventType.JOB_COMPLETED: ("review_engine", "crm_sync"),
    EventType.CONTACT_OPTED_OUT: ("crm_sync",),
    EventType.TENANT_CREATED: ("provisioner",),
    EventType.TENANT_CONFIG_CHANGED: ("provisioner",),
    EventType.TENANT_BILLING_CHANGED: ("provisioner",),
    EventType.PROVISIONING_REQUESTED: ("provisioner",),
}


def queues_for(event_type: str) -> tuple[str, ...]:
    try:
        return ROUTES.get(EventType(event_type), ())
    except ValueError:
        return ()
