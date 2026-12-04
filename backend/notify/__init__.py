"""Messages to users outside the app: email through one provider, behind `send` (D33)."""

from backend.notify.email import Email, send

__all__ = ["Email", "send"]
