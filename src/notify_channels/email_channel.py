"""Email (SMTP) channel."""

from __future__ import annotations

import html
import math
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Optional, Sequence, Tuple, Union

from .base import MessageFormat, NotificationChannel, SendResult
from .exceptions import ConfigurationError, MessageError, SendError
from .richtext import html_to_text, markdown_to_html

Recipients = Union[str, Sequence[str]]


_ATEXT = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
# Plain ASCII addr-spec only: no display names, angle brackets, whitespace or ESMTP parameters.
_ADDR_SPEC = re.compile(rf"{_ATEXT}(?:\.{_ATEXT})*@{_LABEL}(?:\.{_LABEL})*", re.ASCII)

# Every character str.splitlines() treats as a line boundary.
_LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


def _check_address(addr: object, field_name: str) -> str:
    if not isinstance(addr, str) or not _ADDR_SPEC.fullmatch(addr):
        raise ConfigurationError(f"{field_name}: invalid email address {addr!r}")
    return addr


def _normalize_addresses(value: Recipients, field_name: str) -> Tuple[str, ...]:
    if isinstance(value, str):
        items: Tuple[object, ...] = (value,)
    else:
        try:
            items = tuple(value)
        except TypeError:
            raise ConfigurationError(f"{field_name} must be an address or a sequence of addresses") from None
    return tuple(_check_address(addr, field_name) for addr in items)


@dataclass(frozen=True)
class EmailConfig:
    """SMTP settings for :class:`EmailChannel`.

    ``port`` defaults to 465 with ``use_ssl``, 587 with ``use_starttls`` and 25 otherwise.
    ``recipients``/``cc`` accept a single address or a sequence of addresses.
    """

    host: str
    sender: str
    recipients: Recipients
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = field(default=None, repr=False)
    use_ssl: bool = False
    use_starttls: bool = True
    timeout: float = 10.0
    cc: Recipients = ()
    default_subject: str = "Notification"

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not self.host.strip():
            raise ConfigurationError("host must be a non-empty string")
        if self.use_ssl and self.use_starttls:
            raise ConfigurationError("use_ssl and use_starttls are mutually exclusive")
        port = self.port
        if port is None:
            port = 465 if self.use_ssl else 587 if self.use_starttls else 25
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            raise ConfigurationError(f"port must be an integer in 1..65535, got {port!r}")
        object.__setattr__(self, "port", port)
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise ConfigurationError("timeout must be a positive finite number")
        _check_address(self.sender, "sender")
        recipients = _normalize_addresses(self.recipients, "recipients")
        if not recipients:
            raise ConfigurationError("recipients must contain at least one address")
        object.__setattr__(self, "recipients", recipients)
        object.__setattr__(self, "cc", _normalize_addresses(self.cc, "cc"))
        if self.password is not None and not self.username:
            raise ConfigurationError("password requires username")
        if self.username is not None and not self.username:
            raise ConfigurationError("username must be a non-empty string or None")
        _check_header("default_subject", self.default_subject, ConfigurationError)


_HTML_FALLBACK = "This message contains HTML content. Please view it in an HTML-capable mail client."


def _html_document(body: str, title: str) -> str:
    return (
        '<!DOCTYPE html>\n<html><head><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title></head>\n<body>\n{body}\n</body></html>\n"
    )


def _check_header(name: str, value: str, exc: type) -> None:
    if not isinstance(value, str) or any(ch in _LINE_BREAKS for ch in value):
        raise exc(f"{name} must be a single-line string")


class EmailChannel(NotificationChannel):
    """Send email through an SMTP server.

    ``title`` is used as the subject (falls back to ``config.default_subject``).
    ``format="text"`` sends ``text/plain``; ``"markdown"`` and ``"html"`` send
    ``multipart/alternative`` with a ``text/plain`` fallback and a ``text/html`` part.
    The returned :class:`SendResult` has ``response["message_id"]`` and
    ``response["refused"]`` (recipients refused by the server, normally empty).
    """

    name = "email"
    supported_formats = frozenset({"text", "markdown", "html"})

    def __init__(self, config: EmailConfig, *, ssl_context: Optional[ssl.SSLContext] = None) -> None:
        if not isinstance(config, EmailConfig):
            raise ConfigurationError("config must be an EmailConfig")
        self.config = config
        self._ssl_context = ssl_context

    def build_message(self, text: str, title: Optional[str] = None, format: MessageFormat = "text") -> EmailMessage:
        cfg = self.config
        subject = cfg.default_subject if title is None else title
        _check_header("title", subject, MessageError)
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg.sender
        msg["To"] = ", ".join(cfg.recipients)
        if cfg.cc:
            msg["Cc"] = ", ".join(cfg.cc)
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid()
        if format == "text":
            msg.set_content(text, charset="utf-8")
        elif format == "markdown":
            msg.set_content(text, charset="utf-8")
            msg.add_alternative(_html_document(markdown_to_html(text), subject), subtype="html", charset="utf-8")
        elif format == "html":
            msg.set_content(html_to_text(text) or _HTML_FALLBACK, charset="utf-8")
            msg.add_alternative(text, subtype="html", charset="utf-8")
        else:
            raise MessageError(f"unknown format {format!r}")
        return msg

    def _send(self, text: str, title: Optional[str]) -> SendResult:
        return self._deliver(self.build_message(text, title))

    def _send_formatted(self, text: str, title: Optional[str], format: MessageFormat) -> SendResult:
        return self._deliver(self.build_message(text, title, format))

    def _deliver(self, msg: EmailMessage) -> SendResult:
        cfg = self.config
        to_addrs = list(cfg.recipients) + list(cfg.cc)
        context = self._ssl_context or ssl.create_default_context()
        try:
            smtp: smtplib.SMTP
            if cfg.use_ssl:
                smtp = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=cfg.timeout, context=context)
            else:
                smtp = smtplib.SMTP(cfg.host, cfg.port, timeout=cfg.timeout)
            with smtp:
                if cfg.use_starttls:
                    smtp.starttls(context=context)
                if cfg.username:
                    smtp.login(cfg.username, cfg.password or "")
                refused = smtp.send_message(msg, from_addr=cfg.sender, to_addrs=to_addrs)
        except smtplib.SMTPResponseException as exc:
            raise SendError(
                f"SMTP error: {exc.smtp_error!r}", channel=self.name, code=exc.smtp_code
            ) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise SendError(
                "all recipients were refused", channel=self.name, response=dict(exc.recipients)
            ) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise SendError(f"SMTP delivery failed: {exc}", channel=self.name) from exc
        return SendResult(
            channel=self.name,
            response={"message_id": msg["Message-ID"], "refused": dict(refused or {})},
        )
