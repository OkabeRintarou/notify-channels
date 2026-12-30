"""Unified channel interface and send result."""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, ClassVar, FrozenSet, Literal, Mapping, Optional, Tuple

from .exceptions import MessageError

MessageFormat = Literal["text", "markdown", "html"]
MESSAGE_FORMATS: Tuple[str, ...] = ("text", "markdown", "html")


@dataclass(frozen=True)
class SendResult:
    """Outcome of a successful ``send`` call.

    Failures are never reported through ``SendResult``; they raise
    :class:`~notify_channels.exceptions.SendError` instead.
    """

    channel: str
    response: Mapping[str, Any] = field(default_factory=dict)


class NotificationChannel(abc.ABC):
    """Base class for all channels: ``channel.send(text, title=..., format=...)``.

    Subclasses implement :meth:`_send` for plain text. To support rich formats, extend
    ``supported_formats`` and override :meth:`_send_formatted`.
    """

    name: ClassVar[str] = "base"
    supported_formats: ClassVar[FrozenSet[str]] = frozenset({"text"})

    def send(self, text: str, *, title: Optional[str] = None, format: MessageFormat = "text") -> SendResult:
        """Send a message.

        Args:
            text: Message body; must be a non-blank string. Interpreted according to ``format``.
            title: Optional title (email subject, or a heading for chat bots).
            format: ``"text"`` (default), ``"markdown"`` or ``"html"``.

        Raises:
            MessageError: ``text``/``title`` is invalid, ``format`` is unknown or unsupported by the channel.
            SendError: The provider rejected the message or could not be reached.
        """
        self._validate(text, title)
        if not isinstance(format, str) or format not in MESSAGE_FORMATS:
            raise MessageError(f"unknown format {format!r}; expected one of {', '.join(MESSAGE_FORMATS)}")
        if format not in self.supported_formats:
            supported = ", ".join(sorted(self.supported_formats))
            raise MessageError(f"{self.name} channel does not support format {format!r} (supported: {supported})")
        if format == "text":
            return self._send(text, title)
        return self._send_formatted(text, title, format)

    @staticmethod
    def _validate(text: object, title: object) -> None:
        if not isinstance(text, str) or not text.strip():
            raise MessageError("text must be a non-empty string")
        if title is not None and not isinstance(title, str):
            raise MessageError("title must be a string or None")

    @abc.abstractmethod
    def _send(self, text: str, title: Optional[str]) -> SendResult:
        """Plain-text delivery; inputs are already validated."""

    def _send_formatted(self, text: str, title: Optional[str], format: MessageFormat) -> SendResult:
        """Rich-format delivery for formats listed in ``supported_formats`` (other than ``"text"``)."""
        raise NotImplementedError(f"{type(self).__name__} lists {format!r} as supported but does not implement it")
