"""Invitation delivery abstraction keeping email providers pluggable (Phase 21)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class InvitationDeliveryMessage:
    """Structured invitation payload passed to delivery providers."""

    recipient_email: str
    invitation_url: str
    expires_at: datetime
    invited_by_email: str
    idempotency_key: str


@dataclass(frozen=True)
class InvitationDeliveryResult:
    """Outcome metadata returned by an invitation delivery provider."""

    provider_name: str
    delivered: bool
    development_url: str | None = None


class InvitationDeliveryProvider(Protocol):
    """Provider contract; external providers should pass idempotency_key to their API."""

    provider_name: str

    def send_invitation(self, message: InvitationDeliveryMessage) -> InvitationDeliveryResult: ...


class DevelopmentInvitationDelivery:
    """Development delivery provider returning a controlled invite URL without logging raw tokens."""

    provider_name = "development"

    def __init__(self, expose_url: bool = True) -> None:
        self.expose_url = expose_url

    def send_invitation(self, message: InvitationDeliveryMessage) -> InvitationDeliveryResult:
        return InvitationDeliveryResult(
            provider_name=self.provider_name,
            delivered=True,
            development_url=message.invitation_url if self.expose_url else None,
        )
