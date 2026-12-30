"""Feishu (Lark) custom webhook bot channel."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, NoReturn, Optional

from .base import NotificationChannel, SendResult
from .exceptions import ConfigurationError, SendError


def gen_sign(timestamp: int, secret: str) -> str:
    """Compute the Feishu webhook signature (HMAC-SHA256 keyed by ``"{timestamp}\\n{secret}"``)."""
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _validate_webhook_url(url: object) -> None:
    # Messages deliberately never echo the URL: its path carries the bot token.
    if not isinstance(url, str):
        raise ConfigurationError("webhook_url must be a string")
    if not url.isascii() or any(ch.isspace() or not ch.isprintable() for ch in url):
        raise ConfigurationError("webhook_url must not contain whitespace, control or non-ASCII characters")
    try:
        parsed = urllib.parse.urlsplit(url)
        hostname = parsed.hostname
        parsed.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        raise ConfigurationError("webhook_url is not a valid URL") from None
    if parsed.scheme not in ("http", "https") or not hostname:
        raise ConfigurationError("webhook_url must be an absolute http(s) URL with a host")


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
        _validate_webhook_url(self.webhook_url)
        if self.secret is not None and (not isinstance(self.secret, str) or not self.secret):
            raise ConfigurationError("secret must be a non-empty string or None")
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise ConfigurationError("timeout must be a positive finite number")


class _RejectRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail instead of following redirects, which would turn the POST into a payload-less GET."""

    def redirect_request(self, req, fp, code, msg, headers, newurl) -> NoReturn:  # type: ignore[override]
        fp.close()
        raise SendError(f"unexpected HTTP {code} redirect from Feishu webhook", channel=FeishuChannel.name, code=code)


_OPENER = urllib.request.build_opener(_RejectRedirectHandler())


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

    def _redact(self, message: str) -> str:
        url = self.config.webhook_url
        for secret in (url, urllib.parse.urlsplit(url).path):
            if secret and secret != "/":
                message = message.replace(secret, "<redacted>")
        return message

    def _send(self, text: str, title: Optional[str]) -> SendResult:
        payload = self.build_payload(text, title)
        request = urllib.request.Request(
            self.config.webhook_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with _OPENER.open(request, timeout=self.config.timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError as exc:
            detail = _safe_read(exc)
            raise SendError(
                f"HTTP {exc.code} from Feishu webhook", channel=self.name, code=exc.code, response=detail
            ) from exc
        except urllib.error.URLError as exc:
            reason = self._redact(str(exc.reason))
            raise SendError(f"cannot reach Feishu webhook: {reason}", channel=self.name) from exc
        except http.client.HTTPException as exc:
            raise SendError(f"HTTP protocol error from Feishu webhook: {type(exc).__name__}", channel=self.name) from exc
        except OSError as exc:
            raise SendError(f"cannot reach Feishu webhook: {self._redact(str(exc))}", channel=self.name) from exc

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SendError("invalid JSON response from Feishu webhook", channel=self.name, response=body) from exc
        if not isinstance(data, dict):
            raise SendError("unexpected response from Feishu webhook", channel=self.name, response=data)

        code = data["code"] if "code" in data else data.get("StatusCode")
        if type(code) is not int:
            raise SendError("Feishu response has no integer status code", channel=self.name, response=data)
        if code != 0:
            msg = data.get("msg") or data.get("StatusMessage") or "unknown error"
            raise SendError(f"Feishu rejected message: {msg}", channel=self.name, code=code, response=data)
        return SendResult(channel=self.name, response=data)


def _safe_read(exc: urllib.error.HTTPError) -> Optional[str]:
    try:
        return exc.read().decode("utf-8", errors="replace")
    except Exception:
        return None
