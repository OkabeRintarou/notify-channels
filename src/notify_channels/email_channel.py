"""Email (SMTP) channel."""

from __future__ import annotations

import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Optional, Sequence, Tuple, Union

from .base import NotificationChannel, SendResult
from .exceptions import ConfigurationError, MessageError, SendError

Recipients = Union[str, Sequence[str]]


def _normalize_addresses(value: Recipients, field_name: str) -> Tuple[str, ...]:
    items = (value,) if isinstance(value, str) else tuple(value)
    for addr in items:
        if not isinstance(addr, str) or "@" not in addr or addr.strip() != addr:
            raise ConfigurationError(f"{field_name}: invalid email address {addr!r}")
        if "\r" in addr or "\n" in addr or "," in addr:
            raise ConfigurationError(f"{field_name}: invalid email address {addr!r}")
    return items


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
        if isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float)) or self.timeout <= 0:
            raise ConfigurationError("timeout must be a positive number")
        (sender,) = _normalize_addresses(self.sender, "sender")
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


def _check_header(name: str, value: str, exc: type) -> None:
    if not isinstance(value, str) or "\r" in value or "\n" in value:
        raise exc(f"{name} must be a single-line string")


class EmailChannel(NotificationChannel):
    """Send plain-text email through an SMTP server.

    ``title`` is used as the subject (falls back to ``config.default_subject``).
    The returned :class:`SendResult` has ``response["message_id"]`` and
    ``response["refused"]`` (recipients refused by the server, normally empty).
    """

    name = "email"

    def __init__(self, config: EmailConfig, *, ssl_context: Optional[ssl.SSLContext] = None) -> None:
        if not isinstance(config, EmailConfig):
            raise ConfigurationError("config must be an EmailConfig")
        self.config = config
        self._ssl_context = ssl_context

    def build_message(self, text: str, title: Optional[str] = None) -> EmailMessage:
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
        msg.set_content(text, charset="utf-8")
        return msg

    def _send(self, text: str, title: Optional[str]) -> SendResult:
        cfg = self.config
        msg = self.build_message(text, title)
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
