from __future__ import annotations

from typing import List, Optional

import pytest

from notify_channels import MessageError, NotificationChannel, SendError, SendResult


class RecordingChannel(NotificationChannel):
    name = "recording"

    def __init__(self) -> None:
        self.sent: List[tuple] = []

    def _send(self, text: str, title: Optional[str]) -> SendResult:
        self.sent.append((text, title))
        return SendResult(channel=self.name)


def test_custom_channel_uses_unified_interface() -> None:
    ch = RecordingChannel()
    result = ch.send("hello", title="t")
    assert ch.sent == [("hello", "t")]
    assert result == SendResult(channel="recording", response={})


def test_base_class_is_abstract() -> None:
    with pytest.raises(TypeError):
        NotificationChannel()  # type: ignore[abstract]


@pytest.mark.parametrize("text", ["", " \t\n", None, b"bytes"])
def test_base_validates_text(text: object) -> None:
    ch = RecordingChannel()
    with pytest.raises(MessageError):
        ch.send(text)  # type: ignore[arg-type]
    assert ch.sent == []


def test_send_error_str() -> None:
    assert str(SendError("boom", channel="x")) == "[x] boom"
    assert str(SendError("boom", channel="x", code=42)) == "[x] boom (code=42)"


class RichChannel(RecordingChannel):
    name = "rich"
    supported_formats = frozenset({"text", "markdown"})

    def _send_formatted(self, text: str, title: Optional[str], format: str) -> SendResult:
        self.sent.append((text, title, format))
        return SendResult(channel=self.name)


def test_v1_subclass_still_defaults_to_text() -> None:
    ch = RecordingChannel()
    ch.send("hello", format="text")
    assert ch.sent == [("hello", None)]


@pytest.mark.parametrize("fmt", ["markdown", "html"])
def test_unsupported_format_rejected(fmt: str) -> None:
    ch = RecordingChannel()
    with pytest.raises(MessageError, match="does not support"):
        ch.send("hello", format=fmt)  # type: ignore[arg-type]
    assert ch.sent == []


@pytest.mark.parametrize("fmt", ["rtf", "", "Text", None, ["text"]])
def test_unknown_format_rejected(fmt: object) -> None:
    with pytest.raises(MessageError, match="unknown format"):
        RichChannel().send("hello", format=fmt)  # type: ignore[arg-type]


def test_rich_format_dispatch() -> None:
    ch = RichChannel()
    ch.send("**hi**", title="t", format="markdown")
    ch.send("plain")
    assert ch.sent == [("**hi**", "t", "markdown"), ("plain", None)]
