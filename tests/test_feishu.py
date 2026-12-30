from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import io
import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from unittest import mock

import pytest

from notify_channels import feishu_channel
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
    with mock.patch.object(feishu_channel._OPENER, "open") as m:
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
            {"webhook_url": URL, "timeout": float("nan")},
            {"webhook_url": URL, "timeout": float("inf")},
            {"webhook_url": "https://:8080/hook/x"},
            {"webhook_url": "https://host:99999/hook/x"},
            {"webhook_url": "https://host:abc/hook/x"},
            {"webhook_url": "https://[::1/hook/x"},
            {"webhook_url": URL + "\nfoo"},
            {"webhook_url": URL + " foo"},
            {"webhook_url": " " + URL},
            {"webhook_url": URL + "\x00"},
            {"webhook_url": URL + "\u2028"},
            {"webhook_url": URL + "é"},
        ],
    )
    def test_invalid(self, kwargs: dict) -> None:
        with pytest.raises(ConfigurationError):
            FeishuConfig(**kwargs)

    def test_error_does_not_echo_url(self) -> None:
        with pytest.raises(ConfigurationError) as info:
            FeishuConfig(webhook_url=URL + "\nfoo")
        assert "abc-token" not in str(info.value)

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

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"error": "down"},
            {"code": False},
            {"code": True},
            {"code": None},
            {"code": "0"},
            {"code": 0.0},
            {"StatusCode": False},
            {"StatusCode": "0"},
            {"code": "0", "StatusCode": 0},
        ],
    )
    def test_missing_or_non_integer_code(self, urlopen, body: dict) -> None:
        urlopen.return_value = fake_response(body)
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert info.value.response == body

    @pytest.mark.parametrize(
        "exc",
        [
            http.client.IncompleteRead(b"{", 10),
            http.client.BadStatusLine("garbage"),
            http.client.RemoteDisconnected("closed"),
            http.client.InvalidURL(f"URL can't contain control characters. {URL!r}"),
        ],
    )
    def test_http_protocol_error(self, urlopen, exc: Exception) -> None:
        urlopen.side_effect = exc
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert info.value.__cause__ is exc
        assert "abc-token" not in str(info.value)

    def test_incomplete_read_while_reading_body(self, urlopen) -> None:
        resp = fake_response(b"")
        resp.read.side_effect = http.client.IncompleteRead(b"{", 10)
        urlopen.return_value = resp
        with pytest.raises(SendError):
            self.channel().send("hi")

    def test_network_error_message_redacts_url(self, urlopen) -> None:
        urlopen.side_effect = urllib.error.URLError(f"failed for {URL}")
        with pytest.raises(SendError) as info:
            self.channel().send("hi")
        assert "abc-token" not in str(info.value)


class _Handler(BaseHTTPRequestHandler):
    requests: list = []

    def _reply(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        _Handler.requests.append((self.command, self.path, self.rfile.read(length)))
        if self.path.startswith("/redirect/"):
            self.send_response(int(self.path.rsplit("/", 1)[1]))
            self.send_header("Location", "/ok")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"{}" if self.path == "/ok-empty" else b'{"code": 0, "msg": "success"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def local_server():
    _Handler.requests = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


class TestFeishuRealHttp:
    """Exercise the real urllib stack against a localhost server (no external network)."""

    def test_success(self, local_server: str) -> None:
        result = FeishuChannel(FeishuConfig(webhook_url=local_server + "/hook")).send("hi")
        assert result.response == {"code": 0, "msg": "success"}
        method, path, body = _Handler.requests[0]
        assert (method, path) == ("POST", "/hook")
        assert json.loads(body) == {"msg_type": "text", "content": {"text": "hi"}}

    @pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
    def test_redirect_is_not_followed(self, local_server: str, status: int) -> None:
        channel = FeishuChannel(FeishuConfig(webhook_url=f"{local_server}/redirect/{status}"))
        with pytest.raises(SendError) as info:
            channel.send("hi")
        assert info.value.code == status
        assert [r[1] for r in _Handler.requests] == [f"/redirect/{status}"]

    def test_success_without_code_is_error(self, local_server: str) -> None:
        with pytest.raises(SendError):
            FeishuChannel(FeishuConfig(webhook_url=local_server + "/ok-empty")).send("hi")


class TestFeishuCard:
    def test_markdown_format_sends_interactive_card(self, urlopen) -> None:
        result = FeishuChannel(FeishuConfig(webhook_url=URL)).send("**hi** [x](https://e.com)", title="CI", format="markdown")
        _, payload = sent_request(urlopen)
        assert payload == {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {"title": {"tag": "plain_text", "content": "CI"}},
                "elements": [{"tag": "markdown", "content": "**hi** [x](https://e.com)"}],
            },
        }
        assert result.channel == "feishu"

    def test_card_without_title_has_no_header(self, urlopen) -> None:
        FeishuChannel(FeishuConfig(webhook_url=URL)).send("body", format="markdown")
        _, payload = sent_request(urlopen)
        assert "header" not in payload["card"]

    def test_card_is_signed(self, urlopen) -> None:
        with mock.patch("notify_channels.feishu_channel.time.time", return_value=1700000000):
            FeishuChannel(FeishuConfig(webhook_url=URL, secret="abc")).send("x", format="markdown")
        _, payload = sent_request(urlopen)
        assert payload["msg_type"] == "interactive"
        assert payload["timestamp"] == "1700000000"
        assert payload["sign"] == gen_sign(1700000000, "abc")

    def test_send_card_template(self, urlopen) -> None:
        FeishuChannel(FeishuConfig(webhook_url=URL)).send_card("down!", title="Alert", template="red")
        _, payload = sent_request(urlopen)
        assert payload["card"]["header"] == {"title": {"tag": "plain_text", "content": "Alert"}, "template": "red"}

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"text": "x", "title": "t", "template": "pink"},
            {"text": "x", "title": "t", "template": ["red"]},
            {"text": "x", "title": "t", "template": {"red": 1}},
            {"text": "x", "title": "t", "template": 1},
            {"text": "x", "template": "red"},
            {"text": "", "title": "t"},
            {"text": "x", "title": 1},
        ],
    )
    def test_send_card_validation(self, urlopen, kwargs: dict) -> None:
        text = kwargs.pop("text")
        with pytest.raises(MessageError):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send_card(text, **kwargs)
        urlopen.assert_not_called()

    def test_html_format_rejected(self, urlopen) -> None:
        with pytest.raises(MessageError, match="does not support format 'html'"):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send("<b>x</b>", format="html")
        urlopen.assert_not_called()

    def test_unknown_format_rejected(self, urlopen) -> None:
        with pytest.raises(MessageError):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send("x", format="card")  # type: ignore[arg-type]
        urlopen.assert_not_called()

    def test_card_api_error(self, urlopen) -> None:
        urlopen.return_value = fake_response({"code": 11246, "msg": "card content invalid"})
        with pytest.raises(SendError) as info:
            FeishuChannel(FeishuConfig(webhook_url=URL)).send("x", format="markdown")
        assert info.value.code == 11246


POST_CONTENT = [
    [{"tag": "text", "text": "Build "}, {"tag": "a", "text": "#42", "href": "https://ci.example.com/42"}],
    [{"tag": "at", "user_id": "all"}, {"tag": "text", "text": " failed", "un_escape": True}],
    [{"tag": "img", "image_key": "img_v2_xxx"}],
]


class TestFeishuPost:
    def test_post_payload(self, urlopen) -> None:
        FeishuChannel(FeishuConfig(webhook_url=URL)).send_post("CI report", POST_CONTENT)
        _, payload = sent_request(urlopen)
        assert payload == {
            "msg_type": "post",
            "content": {"post": {"zh_cn": {"title": "CI report", "content": POST_CONTENT}}},
        }

    def test_post_lang_and_signature(self, urlopen) -> None:
        with mock.patch("notify_channels.feishu_channel.time.time", return_value=1700000000):
            FeishuChannel(FeishuConfig(webhook_url=URL, secret="abc")).send_post(
                "", [[{"tag": "text", "text": "hi"}]], lang="en_us"
            )
        _, payload = sent_request(urlopen)
        assert payload["content"]["post"] == {"en_us": {"title": "", "content": [[{"tag": "text", "text": "hi"}]]}}
        assert payload["sign"] == gen_sign(1700000000, "abc")

    def test_post_does_not_alias_caller_content(self, urlopen) -> None:
        element = {"tag": "text", "text": "hi"}
        payload = FeishuChannel(FeishuConfig(webhook_url=URL)).build_post_payload("t", [[element]])
        payload["content"]["post"]["zh_cn"]["content"][0][0]["text"] = "changed"
        assert element["text"] == "hi"

    @pytest.mark.parametrize(
        "content",
        [
            [],
            None,
            "text",
            [[]],
            [[], []],
            ["text"],
            [[{"text": "no tag"}]],
            [[{"tag": "bold", "text": "x"}]],
            [[{"tag": "text"}]],
            [[{"tag": "text", "text": 1}]],
            [[{"tag": "a", "text": "x"}]],
            [[{"tag": "a", "text": "x", "href": "javascript:alert(1)"}]],
            [[{"tag": "a", "text": "x", "href": "https://ok.example/\"x"}]],
            [[{"tag": "at", "user_id": ""}]],
            [[{"tag": "img"}]],
            [["not a mapping"]],
            [[{"tag": ["text"], "text": "x"}]],
            [[{"tag": "text", "text": "x", "style": {1, 2}}]],
        ],
    )
    def test_post_content_validation(self, urlopen, content: Any) -> None:
        with pytest.raises(MessageError):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send_post("t", content)
        urlopen.assert_not_called()

    @pytest.mark.parametrize("kwargs", [{"title": None}, {"lang": "zh-CN"}, {"lang": "chinese"}, {"lang": 1}])
    def test_post_title_and_lang_validation(self, urlopen, kwargs: dict) -> None:
        params: dict = {"title": "t", "content": [[{"tag": "text", "text": "x"}]]}
        params.update(kwargs)
        title, content = params.pop("title"), params.pop("content")
        with pytest.raises(MessageError):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send_post(title, content, **params)
        urlopen.assert_not_called()

    def test_post_http_protocol_error_wrapped(self, urlopen) -> None:
        urlopen.side_effect = http.client.IncompleteRead(b"{", 10)
        with pytest.raises(SendError):
            FeishuChannel(FeishuConfig(webhook_url=URL)).send_post("t", POST_CONTENT)


class TestFeishuRichRealHttp:
    def test_card_over_real_http(self, local_server: str) -> None:
        FeishuChannel(FeishuConfig(webhook_url=local_server + "/hook")).send_card("**x**", title="T", template="green")
        method, _, body = _Handler.requests[0]
        assert method == "POST"
        assert json.loads(body)["card"]["header"]["template"] == "green"

    def test_post_redirect_rejected(self, local_server: str) -> None:
        with pytest.raises(SendError) as info:
            FeishuChannel(FeishuConfig(webhook_url=local_server + "/redirect/302")).send_post("t", POST_CONTENT)
        assert info.value.code == 302
        assert len(_Handler.requests) == 1
