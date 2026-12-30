"""Unified channel interface and send result."""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, ClassVar, Mapping, Optional

from .exceptions import MessageError


@dataclass(frozen=True)
class SendResult:
    """Outcome of a successful ``send`` call.

    Failures are never reported through ``SendResult``; they raise
    :class:`~notify_channels.exceptions.SendError` instead.
    """

    channel: str
    response: Mapping[str, Any] = field(default_factory=dict)


class NotificationChannel(abc.ABC):
    """Base class for all channels: ``channel.send(text, title=...)``."""

    name: ClassVar[str] = "base"

    def send(self, text: str, *, title: Optional[str] = None) -> SendResult:
        """Send a plain-text message.

        Args:
            text: Message body; must be a non-blank string.
            title: Optional title (email subject, or a heading line for chat bots).

        Raises:
            MessageError: ``text``/``title`` is invalid.
            SendError: The provider rejected the message or could not be reached.
        """
        if not isinstance(text, str) or not text.strip():
            raise MessageError("text must be a non-empty string")
        if title is not None and not isinstance(title, str):
            raise MessageError("title must be a string or None")
        return self._send(text, title)

    @abc.abstractmethod
    def _send(self, text: str, title: Optional[str]) -> SendResult:
        """Channel-specific delivery; inputs are already validated."""
