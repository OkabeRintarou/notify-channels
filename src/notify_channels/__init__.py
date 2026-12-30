"""notify_channels: send text notifications via email or Feishu with one interface."""

from .base import NotificationChannel, SendResult
from .email_channel import EmailChannel, EmailConfig
from .exceptions import ConfigurationError, MessageError, NotifyError, SendError
from .feishu_channel import FeishuChannel, FeishuConfig, gen_sign

__version__ = "0.1.0"

__all__ = [
    "ConfigurationError",
    "EmailChannel",
    "EmailConfig",
    "FeishuChannel",
    "FeishuConfig",
    "MessageError",
    "NotificationChannel",
    "NotifyError",
    "SendError",
    "SendResult",
    "gen_sign",
    "__version__",
]
