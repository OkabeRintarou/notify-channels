# notify-channels

Send plain-text, Markdown or HTML notifications through different channels with **one unified interface**.

- Email via SMTP (`EmailChannel`): plain text, or `multipart/alternative` HTML for Markdown/HTML
- Feishu / Lark custom webhook bot, with optional signing secret (`FeishuChannel`): text,
  Markdown interactive cards and native `post` rich text

Zero third-party runtime dependencies — only the Python standard library
(`smtplib`, `email`, `urllib.request`, `hmac`, `hashlib`, `json`). Python ≥ 3.9, fully typed (`py.typed`).

## Installation

```bash
# from a checkout
pip install .
# development (editable) install with test dependencies
pip install -e '.[test]'
```

## Unified interface

Every channel is a `NotificationChannel` and is used the same way:

```python
result = channel.send("text body", title="optional title")                 # plain text (v1 behaviour)
result = channel.send("**rich** body", title="optional", format="markdown")  # -> SendResult
```

| Item | Description |
| --- | --- |
| `NotificationChannel.send(text, *, title=None, format="text")` | Validates input, sends the message, returns `SendResult`. |
| `format` (`MessageFormat`) | `"text"` (default), `"markdown"` or `"html"`. Unknown or channel-unsupported formats raise `MessageError`. |
| `SendResult(channel, response)` | `channel` is the channel name (`"email"`, `"feishu"`); `response` holds provider details. |
| `NotifyError` | Base class of every library error. |
| `ConfigurationError` | Invalid configuration (also a `ValueError`); raised when building a config. |
| `MessageError` | Invalid `text`/`title`/`format`/rich content, e.g. empty text (also a `ValueError`). |
| `SendError` | Delivery failed; has `.channel`, `.code` (SMTP/HTTP/Feishu code) and `.response`. The original exception is chained as `__cause__`. |

Failures always raise; a returned `SendResult` means the provider accepted the message.

```python
from notify_channels import NotificationChannel, NotifyError

def broadcast(channels: list[NotificationChannel], text: str) -> None:
    for ch in channels:
        try:
            ch.send(text, title="Deploy finished")
        except NotifyError as exc:
            print(f"{ch.name} failed: {exc}")
```

### Format support

| `format` | `EmailChannel` | `FeishuChannel` |
| --- | --- | --- |
| `"text"` | `text/plain` (unchanged from v1) | `msg_type: "text"` (unchanged from v1) |
| `"markdown"` | `multipart/alternative`: original Markdown as `text/plain` + converted `text/html` | `msg_type: "interactive"` card with a `markdown` element; `title` becomes the card header |
| `"html"` | `multipart/alternative`: your HTML as `text/html` + plain-text fallback derived from it | not supported → `MessageError` |

```python
for ch in (email, feishu):
    ch.send("**Deploy** finished: [details](https://ci.example.com/42)", title="CI", format="markdown")
```

## Email (SMTP)

```python
from notify_channels import EmailChannel, EmailConfig

email = EmailChannel(EmailConfig(
    host="smtp.example.com",
    sender="bot@example.com",
    recipients=["alice@example.com", "bob@example.com"],  # or a single string
    username="bot@example.com",
    password="app-password",
    # use_starttls=True (default, port 587) | use_ssl=True (port 465) | both False (port 25)
    # port=..., cc=[...], timeout=10.0, default_subject="Notification"
))

result = email.send("Build #42 failed on main", title="CI alert")
print(result.response["message_id"], result.response["refused"])
```

`title` becomes the subject (falls back to `default_subject`). Messages are UTF-8 plain text.
`response["refused"]` lists recipients the server refused while still accepting the others;
if every recipient is refused a `SendError` is raised.

### Markdown and HTML email

```python
email.send("# Report\n**All green** — see [build](https://ci.example.com/42)\n\n- api: ok\n- web: ok",
           title="Nightly", format="markdown")
email.send("<h1>Report</h1><p>All <b>green</b></p>", title="Nightly", format="html")
```

Markdown is converted with a small, dependency-free converter (`notify_channels.markdown_to_html`)
supporting headings, `**bold**`/`*italic*`/`~~strike~~`, inline code and fenced code blocks,
flat unordered/ordered lists, horizontal rules, links, line breaks and paragraphs.
All text is HTML-escaped (raw HTML in Markdown is shown literally) and only `http`, `https` and
`mailto` links become `<a>` elements — `javascript:`, `data:` and other schemes render as plain text.
With `format="html"` your HTML is sent as-is (you are responsible for its content); the plain-text
part is produced by `notify_channels.html_to_text`.

## Feishu webhook bot

```python
from notify_channels import FeishuChannel, FeishuConfig

feishu = FeishuChannel(FeishuConfig(
    webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/<token>",
    secret="<signing secret>",  # optional; only if "签名校验" is enabled for the bot
    timeout=10.0,
))

feishu.send("Build #42 failed on main", title="CI alert")
```

The message is sent as `msg_type: "text"`; when `title` is given it becomes the first line.
With `secret`, the request carries `timestamp` and `sign`
(`base64(HMAC-SHA256(key=f"{timestamp}\n{secret}", msg=""))`, also exposed as `notify_channels.gen_sign`).
A non-zero Feishu `code` (or legacy `StatusCode`) raises `SendError` with that code.

### Markdown cards

`send(text, title=..., format="markdown")` sends an interactive card whose body is a card
`markdown` element (Feishu card Markdown syntax, passed through unchanged) and whose header shows `title`.
Use `send_card` to pick a header colour:

```python
feishu.send_card("**Service down**\n[runbook](https://wiki.example.com/rb)", title="P1", template="red")
```

`template` must be one of `notify_channels.CARD_TEMPLATES` (`blue`, `wathet`, `turquoise`, `green`,
`yellow`, `orange`, `red`, `carmine`, `violet`, `purple`, `indigo`, `grey`, `default`) and requires a title.
`format="html"` is rejected with `MessageError` because Feishu cannot render raw HTML.

### Native `post` rich text

```python
feishu.send_post("CI report", [
    [{"tag": "text", "text": "Build "}, {"tag": "a", "text": "#42", "href": "https://ci.example.com/42"}],
    [{"tag": "at", "user_id": "all"}, {"tag": "text", "text": " please take a look"}],
], lang="zh_cn")
```

`content` is a non-empty list of paragraphs, each a list of elements. Supported tags and required
fields: `text` (`text`), `a` (`text`, `href` — http(s) only), `at` (`user_id`, `"all"` for everyone),
`img` (`image_key`); extra keys such as `un_escape` or `user_name` are passed through.

Cards and posts share the text message's delivery path: signing, redirect rejection, response-code
checks, error wrapping and webhook-token redaction.

## Custom channels

Subclass `NotificationChannel`, set `name`, and implement `_send(text, title) -> SendResult`;
input validation is handled by the base class. To accept rich formats, extend
`supported_formats` (e.g. `frozenset({"text", "markdown"})`) and override
`_send_formatted(text, title, format)`.

## Running tests

Tests mock SMTP and HTTP, so no network access is needed:

```bash
pip install -e '.[test]'
python -m pytest
```
