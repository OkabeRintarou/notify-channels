# notify-channels

Send plain-text notifications through different channels with **one unified interface**.

- Email via SMTP (`EmailChannel`)
- Feishu / Lark custom webhook bot, with optional signing secret (`FeishuChannel`)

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
result = channel.send("text body", title="optional title")  # -> SendResult
```

| Item | Description |
| --- | --- |
| `NotificationChannel.send(text, *, title=None)` | Validates input, sends the message, returns `SendResult`. |
| `SendResult(channel, response)` | `channel` is the channel name (`"email"`, `"feishu"`); `response` holds provider details. |
| `NotifyError` | Base class of every library error. |
| `ConfigurationError` | Invalid configuration (also a `ValueError`); raised when building a config. |
| `MessageError` | Invalid `text`/`title`, e.g. empty text (also a `ValueError`). |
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

## Custom channels

Subclass `NotificationChannel`, set `name`, and implement `_send(text, title) -> SendResult`;
input validation is handled by the base class.

## Running tests

Tests mock SMTP and HTTP, so no network access is needed:

```bash
pip install -e '.[test]'
python -m pytest
```
