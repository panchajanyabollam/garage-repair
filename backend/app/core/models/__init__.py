"""All SQLAlchemy models. Import this package to register every table on `Base.metadata`."""

from app.core.models.platform import FeatureFlag, Plan, PlatformAdmin, VerticalPackRow
from app.core.models.plumbing import (
    AuditLog,
    ExternalRef,
    Notification,
    OutboxEvent,
    ProcessedMessage,
    UsageCost,
    WebhookReceipt,
    WeeklyReport,
)
from app.core.models.scheduling import BookingSlot, IdempotencyKey
from app.core.models.telephony import Call, PhoneNumber, RetellAgent, Transfer, Voicemail
from app.core.models.tenant import (
    BusinessHours,
    Holiday,
    OncallOverride,
    OncallSchedule,
    ProvisioningStep,
    Technician,
    Tenant,
    TenantSettings,
    TenantSettingsHistory,
    User,
)
from app.core.models.work import Callback, Contact, Conversation, Interaction, Job

__all__ = [
    "All",
    "AuditLog",
    "Base",
    "BookingSlot",
    "BusinessHours",
    "Call",
    "Callback",
    "Contact",
    "Conversation",
    "ExternalRef",
    "FeatureFlag",
    "Holiday",
    "IdempotencyKey",
    "Import",
    "Interaction",
    "Job",
    "Notification",
    "OncallOverride",
    "OncallSchedule",
    "OutboxEvent",
    "PhoneNumber",
    "Plan",
    "PlatformAdmin",
    "ProcessedMessage",
    "ProvisioningStep",
    "RetellAgent",
    "SQLAlchemy",
    "Technician",
    "Tenant",
    "TenantSettings",
    "TenantSettingsHistory",
    "Transfer",
    "UsageCost",
    "User",
    "VerticalPackRow",
    "Voicemail",
    "WebhookReceipt",
    "WeeklyReport",
]
