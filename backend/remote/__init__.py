"""Remote access subsystem: QR pairing, Cloudflare/Tailscale tunnels, Telegram Bot, Mini App HMAC, Wake Lock (SPEC §9)."""

from . import pairing, telegram_webapp, tunnel
from .telegram_bot import TelegramBotBridge
from .tunnel import TunnelManager, load_remote_settings, save_remote_settings
from .wake_lock import wake_lock

__all__ = [
    "TelegramBotBridge",
    "TunnelManager",
    "load_remote_settings",
    "pairing",
    "save_remote_settings",
    "telegram_webapp",
    "tunnel",
    "wake_lock",
]
