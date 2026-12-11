"""Service-layer errors. Routers map them to HTTP codes in one place (core/api/errors.py)."""

from __future__ import annotations


class ServiceError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFound(ServiceError):
    status_code = 404
    code = "not_found"


class Conflict(ServiceError):
    status_code = 409
    code = "conflict"


class Invalid(ServiceError):
    status_code = 422
    code = "invalid"


class NotBookable(Invalid):
    """The request can't be booked (safety triage, booking disabled, out of range). The agent should
    transfer or offer a callback instead."""

    code = "not_bookable"


class SlotTaken(Conflict):
    code = "slot_taken"


class HoldInvalid(Conflict):
    code = "hold_invalid"


class PlanLimit(ServiceError):
    """The tenant's plan doesn't include this (feature off or limit reached)."""

    status_code = 402
    code = "plan_limit"
