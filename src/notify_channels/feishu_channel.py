"""Feishu (Lark) custom webhook bot channel."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .base import NotificationChannel, SendResult
from .exceptions import ConfigurationError, SendError


def gen_sign(timestamp: int, secret: str) -> str:
    """Compute the Feishu webhook signature (HMAC-SHA256 keyed by ``"{timestamp}\\n{secret}"``)."""
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


@dataclass(frozen=True)
class FeishuConfig:
    """Settings for :class:`FeishuChannel`.

    ``secret`` enables signature verification ("加签"); leave it ``None`` if the bot
    has no signing secret configured.
    """

    webhook_url: str = field(repr=False)
    secret: Optional[str] = field(default=None, repr=False)
    timeout: float = 10.0

    def __post_init__(self) -> None:
        if not isinstance(self.webhook_url, str):
            raise ConfigurationError("webhook_url must be a string")
        parsed = urllib.parse.urlsplit(self.webhook_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ConfigurationError("webhook_url must be an absolute http(s) URL")
        if self.secret is not None and (not isinstance(self.secret, str) or not self.secret):
            raise ConfigurationError("secret must be a non-empty string or None")
        if isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float)) or self.timeout <= 0:
            raise ConfigurationError("timeout must be a positive number")


class FeishuChannel(NotificationChannel):
    """Send text messages through a Feishu custom bot webhook.

    If ``title`` is given it is placed on the first line, followed by ``text``.
    The returned :class:`SendResult` ``response`` is the decoded JSON reply.
    """

    name = "feishu"

    def __init__(self, config: FeishuConfig) -> None:
        if not isinstance(config, FeishuConfig):
            raise ConfigurationError("config must be a FeishuConfig")
        self.config = config

    def build_payload(self, text: str, title: Optional[str] = None) -> Dict[str, Any]:
        content = text if not title else f"{title}\n{text}"
        payload: Dict[str, Any] = {"msg_type": "text", "content": {"text": content}}
        if self.config.secret is not None:
            timestamp = int(time.time())
            payload["timestamp"] = str(timestamp)
            payload["sign"] = gen_sign(timestamp, self.config.secret)
        return payload

    def _send(self, text: str, title: Optional[str]) -> SendResult:
        payload = self.build_payload(text, title)
        request = urllib.request.Request(
            self.config.webhook_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError as exc:
            detail = _safe_read(exc)
            raise SendError(
                f"HTTP {exc.code} from Feishu webhook", channel=self.name, code=exc.code, response=detail
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise SendError(f"cannot reach Feishu webhook: {exc}", channel=self.name) from exc

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SendError("invalid JSON response from Feishu webhook", channel=self.name, response=body) from exc
        if not isinstance(data, dict):
            raise SendError("unexpected response from Feishu webhook", channel=self.name, response=data)

        code = data.get("code", data.get("StatusCode", 0))
        if code != 0:
            msg = data.get("msg") or data.get("StatusMessage") or "unknown error"
            raise SendError(f"Feishu rejected message: {msg}", channel=self.name, code=code, response=data)
        return SendResult(channel=self.name, response=data)


def _safe_read(exc: urllib.error.HTTPError) -> Optional[str]:
    try:
        return exc.read().decode("utf-8", errors="replace")
    except Exception:
        return None
