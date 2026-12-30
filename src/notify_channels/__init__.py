"""notify_channels: send text, Markdown or HTML notifications via email or Feishu with one interface."""

from .base import MESSAGE_FORMATS, MessageFormat, NotificationChannel, SendResult
from .email_channel import EmailChannel, EmailConfig
from .exceptions import ConfigurationError, MessageError, NotifyError, SendError
from .feishu_channel import CARD_TEMPLATES, FeishuChannel, FeishuConfig, gen_sign
from .richtext import html_to_text, markdown_to_html

__version__ = "0.2.0"

__all__ = [
    "CARD_TEMPLATES",
    "ConfigurationError",
    "EmailChannel",
    "EmailConfig",
    "FeishuChannel",
    "FeishuConfig",
    "MESSAGE_FORMATS",
    "MessageError",
    "MessageFormat",
    "NotificationChannel",
    "NotifyError",
    "SendError",
    "SendResult",
    "gen_sign",
    "html_to_text",
    "markdown_to_html",
    "__version__",
]
