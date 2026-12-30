from __future__ import annotations

import smtplib
from typing import Any, Optional
from unittest import mock

import pytest

from notify_channels import (
    ConfigurationError,
    EmailChannel,
    EmailConfig,
    MessageError,
    NotificationChannel,
    NotifyError,
    SendError,
    SendResult,
)


def make_config(**overrides: Any) -> EmailConfig:
    params: dict = dict(
        host="smtp.example.com",
        sender="bot@example.com",
        recipients=["a@example.com", "b@example.com"],
        username="bot@example.com",
        password="s3cret",
    )
    params.update(overrides)
    return EmailConfig(**params)


@pytest.fixture
def smtp_mocks():
    with mock.patch("notify_channels.email_channel.smtplib.SMTP") as smtp_cls, mock.patch(
        "notify_channels.email_channel.smtplib.SMTP_SSL"
    ) as smtp_ssl_cls:
        for cls in (smtp_cls, smtp_ssl_cls):
            server = cls.return_value
            server.__enter__.return_value = server
            server.__exit__.return_value = False
            server.send_message.return_value = {}
        yield smtp_cls, smtp_ssl_cls


# ---- config validation -------------------------------------------------------


class TestEmailConfig:
    def test_defaults_and_normalization(self) -> None:
        cfg = make_config(recipients="solo@example.com")
        assert cfg.recipients == ("solo@example.com",)
        assert cfg.cc == ()
        assert cfg.port == 587
        assert cfg.use_starttls and not cfg.use_ssl

    @pytest.mark.parametrize(
        "kwargs, port",
        [
            ({"use_ssl": True, "use_starttls": False}, 465),
            ({"use_ssl": False, "use_starttls": False}, 25),
            ({"port": 2525}, 2525),
        ],
    )
    def test_port_defaults(self, kwargs: dict, port: int) -> None:
        assert make_config(**kwargs).port == port

    def test_valid_addr_specs_accepted(self) -> None:
        cfg = make_config(
            sender="no-reply@localhost",
            recipients=["first.last+tag@sub.example-mail.com", "o'neil_x=y@EXAMPLE.org"],
        )
        assert cfg.sender == "no-reply@localhost"
        assert len(cfg.recipients) == 2

    def test_password_hidden_from_repr(self) -> None:
        assert "s3cret" not in repr(make_config())

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"host": ""},
            {"host": "   "},
            {"port": 0},
            {"port": 70000},
            {"port": "25"},
            {"port": True},
            {"timeout": 0},
            {"timeout": -1},
            {"timeout": "5"},
            {"use_ssl": True, "use_starttls": True},
            {"sender": "not-an-address"},
            {"recipients": []},
            {"recipients": ["ok@example.com", "bad"]},
            {"recipients": ["a@example.com\r\nBcc: evil@example.com"]},
            {"recipients": ["a@example.com, b@example.com"]},
            {"cc": ["bad"]},
            {"username": None, "password": "x"},
            {"username": ""},
            {"default_subject": "line1\nline2"},
            {"default_subject": "line1\u2028line2"},
            {"default_subject": "line1\x0bline2"},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"sender": ["bot@example.com"]},
            {"sender": None},
            {"sender": "Bot <bot@example.com>"},
            {"recipients": "a@"},
            {"recipients": "@example.com"},
            {"recipients": "a@@example.com"},
            {"recipients": "<v@b.com> NOTIFY=SUCCESS"},
            {"recipients": "v@b.com NOTIFY=SUCCESS"},
            {"recipients": "<a@example.com>"},
            {"recipients": "a b@example.com"},
            {"recipients": "a@example..com"},
            {"recipients": "a.@example.com"},
            {"recipients": "a@-example.com"},
            {"recipients": "a@example.com\t"},
            {"recipients": "ü@example.com"},
            {"recipients": 123},
            {"recipients": [None]},
            {"cc": "c@"},
        ],
    )
    def test_invalid_config(self, kwargs: dict) -> None:
        with pytest.raises(ConfigurationError):
            make_config(**kwargs)

    def test_configuration_error_is_value_error(self) -> None:
        with pytest.raises(ValueError):
            make_config(host="")

    def test_channel_requires_email_config(self) -> None:
        with pytest.raises(ConfigurationError):
            EmailChannel({"host": "x"})  # type: ignore[arg-type]


# ---- sending -----------------------------------------------------------------


class TestEmailSend:
    def test_is_notification_channel(self) -> None:
        assert isinstance(EmailChannel(make_config()), NotificationChannel)

    def test_send_starttls_login_and_message(self, smtp_mocks) -> None:
        smtp_cls, smtp_ssl_cls = smtp_mocks
        ctx = mock.sentinel.ctx
        channel = EmailChannel(make_config(cc=["c@example.com"]), ssl_context=ctx)  # type: ignore[arg-type]

        result = channel.send("hello 世界", title="Build failed")

        smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=10.0)
        smtp_ssl_cls.assert_not_called()
        server = smtp_cls.return_value
        server.starttls.assert_called_once_with(context=ctx)
        server.login.assert_called_once_with("bot@example.com", "s3cret")
        server.send_message.assert_called_once()
        args, kwargs = server.send_message.call_args
        msg = args[0]
        assert kwargs["from_addr"] == "bot@example.com"
        assert kwargs["to_addrs"] == ["a@example.com", "b@example.com", "c@example.com"]
        assert msg["Subject"] == "Build failed"
        assert msg["From"] == "bot@example.com"
        assert msg["To"] == "a@example.com, b@example.com"
        assert msg["Cc"] == "c@example.com"
        assert msg["Message-ID"]
        assert msg.get_content().strip() == "hello 世界"
        assert msg.get_content_charset() == "utf-8"
        server.__exit__.assert_called_once()

        assert isinstance(result, SendResult)
        assert result.channel == "email"
        assert result.response == {"message_id": msg["Message-ID"], "refused": {}}

    def test_send_ssl_without_login(self, smtp_mocks) -> None:
        smtp_cls, smtp_ssl_cls = smtp_mocks
        cfg = make_config(use_ssl=True, use_starttls=False, username=None, password=None, timeout=3)
        EmailChannel(cfg).send("hi")

        smtp_cls.assert_not_called()
        smtp_ssl_cls.assert_called_once()
        args, kwargs = smtp_ssl_cls.call_args
        assert args == ("smtp.example.com", 465)
        assert kwargs["timeout"] == 3
        assert kwargs["context"] is not None
        server = smtp_ssl_cls.return_value
        server.starttls.assert_not_called()
        server.login.assert_not_called()

    def test_plain_smtp_no_tls(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        EmailChannel(make_config(use_starttls=False)).send("hi")
        smtp_cls.return_value.starttls.assert_not_called()

    def test_default_subject(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        EmailChannel(make_config(default_subject="[alert]")).send("hi")
        msg = smtp_cls.return_value.send_message.call_args[0][0]
        assert msg["Subject"] == "[alert]"

    def test_partial_refusal_reported(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        smtp_cls.return_value.send_message.return_value = {"b@example.com": (550, b"no such user")}
        result = EmailChannel(make_config()).send("hi")
        assert result.response["refused"] == {"b@example.com": (550, b"no such user")}

    @pytest.mark.parametrize("text", ["", "   \n", None, 123])
    def test_invalid_text(self, smtp_mocks, text: Optional[object]) -> None:
        smtp_cls, _ = smtp_mocks
        with pytest.raises(MessageError):
            EmailChannel(make_config()).send(text)  # type: ignore[arg-type]
        smtp_cls.assert_not_called()

    @pytest.mark.parametrize(
        "title",
        [
            "a\r\nBcc: x@example.com",
            "Alert\n",
            *(f"Alert{ch}x" for ch in "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"),
            5,
        ],
    )
    def test_invalid_title(self, smtp_mocks, title: object) -> None:
        smtp_cls, _ = smtp_mocks
        with pytest.raises(MessageError):
            EmailChannel(make_config()).send("hi", title=title)  # type: ignore[arg-type]
        smtp_cls.assert_not_called()


class TestEmailErrors:
    @pytest.mark.parametrize(
        "exc, code",
        [
            (smtplib.SMTPAuthenticationError(535, b"bad credentials"), 535),
            (smtplib.SMTPSenderRefused(553, b"sender refused", "bot@example.com"), 553),
            (smtplib.SMTPDataError(554, b"rejected"), 554),
        ],
    )
    def test_smtp_response_errors(self, smtp_mocks, exc: Exception, code: int) -> None:
        smtp_cls, _ = smtp_mocks
        server = smtp_cls.return_value
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            server.login.side_effect = exc
        else:
            server.send_message.side_effect = exc
        with pytest.raises(SendError) as info:
            EmailChannel(make_config()).send("hi")
        assert info.value.channel == "email"
        assert info.value.code == code
        assert info.value.__cause__ is exc
        assert "email" in str(info.value) and str(code) in str(info.value)

    def test_all_recipients_refused(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        refused = {"a@example.com": (550, b"nope")}
        smtp_cls.return_value.send_message.side_effect = smtplib.SMTPRecipientsRefused(refused)
        with pytest.raises(SendError) as info:
            EmailChannel(make_config()).send("hi")
        assert info.value.response == refused

    @pytest.mark.parametrize(
        "exc",
        [ConnectionRefusedError("refused"), TimeoutError("timed out"), smtplib.SMTPServerDisconnected("bye")],
    )
    def test_connection_errors(self, smtp_mocks, exc: Exception) -> None:
        smtp_cls, _ = smtp_mocks
        smtp_cls.side_effect = exc
        with pytest.raises(SendError) as info:
            EmailChannel(make_config()).send("hi")
        assert isinstance(info.value, NotifyError)
        assert info.value.__cause__ is exc

    def test_starttls_failure(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        smtp_cls.return_value.starttls.side_effect = smtplib.SMTPNotSupportedError("no tls")
        with pytest.raises(SendError):
            EmailChannel(make_config()).send("hi")


class TestEmailRichFormats:
    def sent_message(self, smtp_cls):
        return smtp_cls.return_value.send_message.call_args[0][0]

    def test_text_format_is_single_plain_part(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        EmailChannel(make_config()).send("**not bold**", format="text")
        msg = self.sent_message(smtp_cls)
        assert not msg.is_multipart()
        assert msg.get_content_type() == "text/plain"
        assert msg.get_content().strip() == "**not bold**"

    def test_markdown_is_multipart_alternative(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        source = "# Deploy\n**done** in `prod` — [log](https://ci.example.com/1)\n\n- a\n- b"
        result = EmailChannel(make_config()).send(source, title="CI <ok> & fine", format="markdown")

        msg = self.sent_message(smtp_cls)
        assert msg.get_content_type() == "multipart/alternative"
        plain, rich = msg.get_payload()
        assert plain.get_content_type() == "text/plain"
        assert plain.get_content().strip() == source
        assert rich.get_content_type() == "text/html"
        assert rich.get_content_charset() == "utf-8"
        body = rich.get_content()
        assert "<h1>Deploy</h1>" in body
        assert "<strong>done</strong> in <code>prod</code> — " in body
        assert '<a href="https://ci.example.com/1">log</a>' in body
        assert "<ul><li>a</li><li>b</li></ul>" in body
        assert "<title>CI &lt;ok&gt; &amp; fine</title>" in body
        assert msg["Subject"] == "CI <ok> & fine"
        assert result.response["message_id"] == msg["Message-ID"]

    def test_markdown_xss_is_neutralized(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        EmailChannel(make_config()).send("<script>x()</script> [a](javascript:alert(1))", format="markdown")
        body = self.sent_message(smtp_cls).get_payload()[1].get_content()
        assert "<script>" not in body and "javascript:" not in body
        assert "&lt;script&gt;" in body

    def test_html_is_sent_verbatim_with_text_fallback(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        source = "<h1>Report</h1><p>All <b>green</b>.</p><ul><li>a</li><li>b</li></ul>"
        EmailChannel(make_config()).send(source, format="html")
        msg = self.sent_message(smtp_cls)
        assert msg.get_content_type() == "multipart/alternative"
        plain, rich = msg.get_payload()
        assert plain.get_content().strip() == "Report\n\nAll green.\n\n- a\n- b"
        assert rich.get_content().strip() == source

    def test_html_without_text_uses_generic_fallback(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        EmailChannel(make_config()).send('<img src="cid:chart">', format="html")
        plain = self.sent_message(smtp_cls).get_payload()[0].get_content()
        assert "HTML" in plain

    @pytest.mark.parametrize("fmt", ["rtf", "MARKDOWN", None, 1])
    def test_unknown_format(self, smtp_mocks, fmt: object) -> None:
        smtp_cls, _ = smtp_mocks
        with pytest.raises(MessageError):
            EmailChannel(make_config()).send("hi", format=fmt)  # type: ignore[arg-type]
        smtp_cls.assert_not_called()

    def test_rich_send_errors_are_wrapped(self, smtp_mocks) -> None:
        smtp_cls, _ = smtp_mocks
        smtp_cls.return_value.send_message.side_effect = smtplib.SMTPDataError(554, b"rejected")
        with pytest.raises(SendError) as info:
            EmailChannel(make_config()).send("**x**", format="markdown")
        assert info.value.code == 554
