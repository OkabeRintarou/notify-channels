"""Exception hierarchy shared by all notification channels."""

from __future__ import annotations

from typing import Any, Optional


class NotifyError(Exception):
    """Base class for every error raised by notify_channels."""


class ConfigurationError(NotifyError, ValueError):
    """A channel configuration is invalid."""


class MessageError(NotifyError, ValueError):
    """The message passed to ``send`` is invalid (e.g. empty text)."""


class SendError(NotifyError):
    """Delivering a message through a channel failed.

    Attributes:
        channel: Name of the channel that failed (e.g. ``"email"``).
        code: Provider-specific error code, if any (SMTP or Feishu code, HTTP status).
        response: Raw provider response details, if any.
    """

    def __init__(
        self,
        message: str,
        *,
        channel: str,
        code: Optional[Any] = None,
        response: Optional[Any] = None,
    ) -> None:
        super().__init__(message)
        self.channel = channel
        self.code = code
        self.response = response

    def __str__(self) -> str:
        base = f"[{self.channel}] {super().__str__()}"
        return base if self.code is None else f"{base} (code={self.code})"
