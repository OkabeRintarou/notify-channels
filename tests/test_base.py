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
