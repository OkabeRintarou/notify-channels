from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import urllib.error
from typing import Any
from unittest import mock

import pytest

from notify_channels import (
    ConfigurationError,
    FeishuChannel,
    FeishuConfig,
    MessageError,
    NotificationChannel,
    SendError,
    SendResult,
    gen_sign,
)

URL = "https://open.feishu.cn/open-apis/bot/v2/hook/abc-token"


def fake_response(body: Any) -> mock.MagicMock:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    resp = mock.MagicMock()
    resp.read.return_value = raw
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


@pytest.fixture
def urlopen():
    with mock.patch("notify_channels.feishu_channel.urllib.request.urlopen") as m:
        m.return_value = fake_response({"code": 0, "msg": "success", "data": {}})
        yield m


def sent_request(urlopen_mock: mock.MagicMock):
    request = urlopen_mock.call_args[0][0]
    return request, json.loads(request.data.decode("utf-8"))


class TestFeishuConfig:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"webhook_url": ""},
            {"webhook_url": "open.feishu.cn/hook/x"},
            {"webhook_url": "ftp://open.feishu.cn/hook/x"},
            {"webhook_url": "https://"},
            {"webhook_url": None},
            {"webhook_url": URL, "secret": ""},
            {"webhook_url": URL, "secret": 123},
            {"webhook_url": URL, "timeout": 0},
            {"webhook_url": URL, "timeout": True},
        ],
    )
    def test_invalid(self, kwargs: dict) -> None:
        with pytest.raises(ConfigurationError):
            FeishuConfig(**kwargs)

    def test_secrets_hidden_from_repr(self) -> None:
        text = repr(FeishuConfig(webhook_url=URL, secret="topsecret"))
        assert "abc-token" not in text and "topsecret" not in text

    def test_channel_requires_feishu_config(self) -> None:
        with pytest.raises(ConfigurationError):
            FeishuChannel(URL)  # type: ignore[arg-type]


class TestSign:
    def test_matches_official_algorithm(self) -> None:
        timestamp, secret = 1599360473, "demo-secret"
        key = f"{timestamp}\n{secret}".encode()
        expected = base64.b64encode(hmac.new(key, digestmod=hashlib.sha256).digest()).decode()
        assert gen_sign(timestamp, secret) == expected

    def test_known_vector(self) -> None:
        # Pre-computed with the algorithm from the Feishu custom-bot documentation.
        assert gen_sign(1700000000, "abc") == "VIS10b0EBvzzSdFnuk4tznEmK5wHaruvf/WnViv2yR4="


class TestFeishuSend:
    def test_is_notification_channel(self) -> None:
        assert isinstance(FeishuChannel(FeishuConfig(webhook_url=URL)), NotificationChannel)

    def test_send_without_secret(self, urlopen) -> None:
        result = FeishuChannel(FeishuConfig(webhook_url=URL, timeout=4)).send("hello 世界")

        urlopen.assert_called_once()
        request, payload = sent_request(urlopen)
        assert urlopen.call_args.kwargs["timeout"] == 4
        assert request.full_url == URL
        assert request.get_method() == "POST"
        assert request.get_header("Content-type") == "application/json; charset=utf-8"
        assert payload == {"msg_type": "text", "content": {"text": "hello 世界"}}
        assert isinstance(result, SendResult)
        assert result.channel == "feishu"
        assert result.response == {"code": 0, "msg": "success", "data": {}}

    def test_send_with_secret_signs_payload(self, urlopen) -> None:
        with mock.patch("notify_channels.feishu_channel.time.time", return_value=1700000000.9):
            FeishuChannel(FeishuConfig(webhook_url=URL, secret="abc")).send("hi")
        _, payload = sent_request(urlopen)
        assert payload["timestamp"] == "1700000000"
        assert payload["sign"] == gen_sign(1700000000, "abc")
        assert payload["content"] == {"text": "hi"}

    def test_title_prepended(self, urlopen) -> None:
        FeishuChannel(FeishuConfig(webhook_url=URL)).send("details", title="Alert")
        _, payload = sent_request(urlopen)
        assert payload["content"]["text"] == "Alert\ndetails"

    def test_legacy_status_code_success(self, urlopen) -> None:
        urlopen.return_value = fake_response({"StatusCode": 0, "StatusMessage": "success"})
        result = FeishuChannel(FeishuConfig(webhook_url=URL)).send("hi")
        assert result.response["StatusCode"] == 0

    @pytest.mark.parametrize("text", ["", "  ", None])
    def test_invalid_text(self, urlopen, text: Any) -> None:
        with pytest.raises(MessageError):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send(text)
        urlopen.assert_not_called()


class TestFeishuErrors:
    def channel(self) -> FeishuChannel:
        return FeishuChannel(FeishuConfig(webhook_url=URL, secret="abc"))

    def test_api_error_code(self, urlopen) -> None:
        body = {"code": 19021, "msg": "sign match fail or timestamp is not within one hour from current time"}
        urlopen.return_value = fake_response(body)
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert info.value.channel == "feishu"
        assert info.value.code == 19021
        assert info.value.response == body
        assert "sign match fail" in str(info.value)

    def test_legacy_error_code(self, urlopen) -> None:
        urlopen.return_value = fake_response({"StatusCode": 9499, "StatusMessage": "Bad Request"})
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert info.value.code == 9499
        assert "Bad Request" in str(info.value)

    def test_http_error(self, urlopen) -> None:
        err = urllib.error.HTTPError(URL, 500, "Server Error", {}, io.BytesIO(b"boom"))  # type: ignore[arg-type]
        urlopen.side_effect = err
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert info.value.code == 500
        assert info.value.response == "boom"
        assert info.value.__cause__ is err

    @pytest.mark.parametrize("exc", [urllib.error.URLError("no route"), TimeoutError("timed out")])
    def test_network_error(self, urlopen, exc: Exception) -> None:
        urlopen.side_effect = exc
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert info.value.__cause__ is exc

    @pytest.mark.parametrize("body", [b"<html>oops</html>", b"\xff\xfe", b"[1, 2]"])
    def test_bad_response_body(self, urlopen, body: bytes) -> None:
        urlopen.return_value = fake_response(body)
        with pytest.raises(SendError):
            self.channel().send("hi")
