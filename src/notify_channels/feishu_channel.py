"""Feishu (Lark) custom webhook bot channel."""

from __future__ import annotations

import base64
import collections.abc
import hashlib
import hmac
import http.client
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, NoReturn, Optional, Sequence, Tuple

from .base import MessageFormat, NotificationChannel, SendResult
from .exceptions import ConfigurationError, MessageError, SendError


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


CARD_TEMPLATES: FrozenSet[str] = frozenset(
    {"blue", "wathet", "turquoise", "green", "yellow", "orange", "red", "carmine", "violet", "purple", "indigo", "grey", "default"}
)
_POST_TAG_FIELDS: Dict[str, Tuple[str, ...]] = {
    "text": ("text",),
    "a": ("text", "href"),
    "at": ("user_id",),
    "img": ("image_key",),
}
_POST_LANG = re.compile(r"[a-z]{2}_[a-z]{2}", re.ASCII)
_HTTP_URL = re.compile(r"https?://[^\s<>\"'`\\\x00-\x1f\x7f]+", re.IGNORECASE | re.ASCII)


def _validate_post_content(content: object) -> List[List[Dict[str, Any]]]:
    if not isinstance(content, (list, tuple)) or not content:
        raise MessageError("post content must be a non-empty list of paragraphs")
    paragraphs: List[List[Dict[str, Any]]] = []
    for p_index, paragraph in enumerate(content):
        if not isinstance(paragraph, (list, tuple)):
            raise MessageError(f"post content[{p_index}] must be a list of elements")
        elements: List[Dict[str, Any]] = []
        for e_index, element in enumerate(paragraph):
            where = f"post content[{p_index}][{e_index}]"
            if not isinstance(element, collections.abc.Mapping):
                raise MessageError(f"{where} must be a mapping")
            tag = element.get("tag")
            if not isinstance(tag, str) or tag not in _POST_TAG_FIELDS:
                raise MessageError(f"{where}: unsupported tag {tag!r} (supported: {', '.join(sorted(_POST_TAG_FIELDS))})")
            for key in _POST_TAG_FIELDS[tag]:
                value = element.get(key)
                if not isinstance(value, str) or (key != "text" and not value):
                    raise MessageError(f"{where}: {tag!r} element requires a string {key!r}")
            if tag == "a" and not _HTTP_URL.fullmatch(element["href"]):
                raise MessageError(f"{where}: href must be an http(s) URL")
            elements.append(dict(element))
        paragraphs.append(elements)
    if not any(paragraphs):
        raise MessageError("post content must contain at least one element")
    return paragraphs


class FeishuChannel(NotificationChannel):
    """Send messages through a Feishu custom bot webhook.

    * ``send(text, title=...)`` sends a ``text`` message; ``title`` becomes the first line.
    * ``send(text, title=..., format="markdown")`` sends an ``interactive`` card whose body is a
      card ``markdown`` element and whose header (if ``title``) shows the title.
    * ``format="html"`` is not supported by Feishu and raises :class:`MessageError`.
    * :meth:`send_card` adds a header colour ``template``; :meth:`send_post` sends native ``post`` rich text.

    The returned :class:`SendResult` ``response`` is the decoded JSON reply.
    """

    name = "feishu"
    supported_formats = frozenset({"text", "markdown"})

    def __init__(self, config: FeishuConfig) -> None:
        if not isinstance(config, FeishuConfig):
            raise ConfigurationError("config must be a FeishuConfig")
        self.config = config

    def _with_signature(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.config.secret is not None:
            timestamp = int(time.time())
            payload["timestamp"] = str(timestamp)
            payload["sign"] = gen_sign(timestamp, self.config.secret)
        return payload

    def build_payload(self, text: str, title: Optional[str] = None) -> Dict[str, Any]:
        content = text if not title else f"{title}\n{text}"
        return self._with_signature({"msg_type": "text", "content": {"text": content}})

    def build_card_payload(
        self, text: str, title: Optional[str] = None, template: Optional[str] = None
    ) -> Dict[str, Any]:
        card: Dict[str, Any] = {
            "config": {"wide_screen_mode": True},
            "elements": [{"tag": "markdown", "content": text}],
        }
        if title:
            header: Dict[str, Any] = {"title": {"tag": "plain_text", "content": title}}
            if template is not None:
                header["template"] = template
            card["header"] = header
        return self._with_signature({"msg_type": "interactive", "card": card})

    def build_post_payload(self, title: str, content: Sequence[Sequence[Mapping[str, Any]]], lang: str = "zh_cn") -> Dict[str, Any]:
        post = {lang: {"title": title, "content": _validate_post_content(content)}}
        return self._with_signature({"msg_type": "post", "content": {"post": post}})

    def send_card(self, text: str, *, title: Optional[str] = None, template: Optional[str] = None) -> SendResult:
        """Send ``text`` (Feishu card Markdown) as an interactive card.

        ``template`` sets the header colour (one of :data:`CARD_TEMPLATES`) and requires ``title``.
        """
        self._validate(text, title)
        if template is not None:
            if not isinstance(template, str) or template not in CARD_TEMPLATES:
                raise MessageError(f"unknown card template {template!r} (supported: {', '.join(sorted(CARD_TEMPLATES))})")
            if not title:
                raise MessageError("card template requires a title")
        return self._post(self.build_card_payload(text, title, template))

    def send_post(self, title: str, content: Sequence[Sequence[Mapping[str, Any]]], *, lang: str = "zh_cn") -> SendResult:
        """Send a native ``post`` rich-text message.

        ``content`` is a list of paragraphs; each paragraph is a list of elements such as
        ``{"tag": "text", "text": "..."}``, ``{"tag": "a", "text": "...", "href": "https://..."}``,
        ``{"tag": "at", "user_id": "ou_xxx"}`` (``"all"`` mentions everyone) or ``{"tag": "img", "image_key": "..."}``.
        """
        if not isinstance(title, str):
            raise MessageError("post title must be a string")
        if not isinstance(lang, str) or not _POST_LANG.fullmatch(lang):
            raise MessageError(f"post lang must look like 'zh_cn' or 'en_us', got {lang!r}")
        return self._post(self.build_post_payload(title, content, lang))

    def _send(self, text: str, title: Optional[str]) -> SendResult:
        return self._post(self.build_payload(text, title))

    def _send_formatted(self, text: str, title: Optional[str], format: MessageFormat) -> SendResult:
        return self._post(self.build_card_payload(text, title))

    def _redact(self, message: str) -> str:
        url = self.config.webhook_url
        for secret in (url, urllib.parse.urlsplit(url).path):
            if secret and secret != "/":
                message = message.replace(secret, "<redacted>")
        return message

    def _post(self, payload: Dict[str, Any]) -> SendResult:
        try:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise MessageError(f"message is not JSON-serializable: {exc}") from exc
        request = urllib.request.Request(
            self.config.webhook_url,
            data=encoded,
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
