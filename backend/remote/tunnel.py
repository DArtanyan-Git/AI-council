"""Cloudflare Tunnel (Quick & Named Domain) and Tailscale management (SPEC §9.1)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .. import config
from ..security import vault
from .wake_lock import wake_lock

CF_TOKEN_KEY = "cloudflare_tunnel_token"
_TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


def _settings_path() -> Path:
    return config.data_dir() / "remote_settings.json"


def load_remote_settings() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "tunnel_mode": "quick",  # quick | named | tailscale
        "custom_domain": "",
        "tailscale_host": "",
        "idle_minutes": 60,
        "telegram_privacy_mode": "notifications_only",  # notifications_only | full
        "telegram_full_confirmed": False,
        "telegram_autostart": False,
    }
    path = _settings_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                defaults.update({k: raw[k] for k in defaults if k in raw})
        except (OSError, ValueError):
            pass
    return defaults


def save_remote_settings(updates: dict[str, Any]) -> dict[str, Any]:
    cur = load_remote_settings()
    for key in cur:
        if key in updates and updates[key] is not None:
            cur[key] = updates[key]
    if "idle_minutes" in cur:
        cur["idle_minutes"] = wake_lock.set_idle_minutes(int(cur["idle_minutes"]))
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return cur


def find_cloudflared() -> str:
    found = shutil.which("cloudflared")
    if found:
        return found
    exe = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"
    local_bin = config.data_dir() / "bin" / exe
    if local_bin.is_file():
        return str(local_bin)
    return ""


def detect_tailscale() -> dict[str, Any]:
    """Read local Tailscale status (non-destructive) to surface the user's *.ts.net URL."""
    exe = shutil.which("tailscale")
    if not exe and sys.platform == "win32":
        cand = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
        if cand.is_file():
            exe = str(cand)
    if not exe:
        return {"installed": False, "running": False, "dns_name": "", "tailnet_ip": "", "url": ""}
    try:
        proc = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=4)
        if proc.returncode != 0:
            return {"installed": True, "running": False, "dns_name": "", "tailnet_ip": "", "url": ""}
        data = json.loads(proc.stdout or "{}")
        self_node = data.get("Self") or {}
        dns_name = str(self_node.get("DNSName") or "").rstrip(".")
        ips = self_node.get("TailscaleIPs") or []
        ip = str(ips[0]) if ips else ""
        running = str(data.get("BackendState") or "").lower() == "running"
        url = f"https://{dns_name}" if dns_name else (f"http://{ip}:{config.running_port}" if ip else "")
        return {"installed": True, "running": running, "dns_name": dns_name, "tailnet_ip": ip, "url": url}
    except Exception:
        return {"installed": True, "running": False, "dns_name": "", "tailnet_ip": "", "url": ""}


def _safe_get_secret(name: str) -> str:
    try:
        return vault.get_secret(name) or ""
    except vault.VaultUnavailable:
        return ""


class TunnelManager:
    """Manages Cloudflare Tunnel (Quick or Named Domain) and Tailscale trusted host registration."""

    def __init__(self, auth_manager: Any) -> None:
        self._auth = auth_manager
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._mode: str = ""
        self._public_url: str = ""
        self._registered_host: str = ""
        self._error: str = ""

    def status(self) -> dict[str, Any]:
        settings = load_remote_settings()
        ts = detect_tailscale()
        running = bool(self._proc and self._proc.returncode is None) or (self._mode == "tailscale" and bool(self._registered_host))
        return {
            "running": running,
            "mode": self._mode or settings["tunnel_mode"],
            "public_url": self._public_url,
            "registered_host": self._registered_host,
            "error": self._error,
            "cloudflared_installed": bool(find_cloudflared()),
            "has_cloudflare_token": bool(_safe_get_secret(CF_TOKEN_KEY)),
            "custom_domain": settings["custom_domain"],
            "tailscale": ts,
            "wake_lock": wake_lock.status(),
        }

    async def start(
        self,
        mode: str = "quick",
        custom_domain: str = "",
        cloudflare_token: str = "",
        tailscale_host: str = "",
    ) -> dict[str, Any]:
        await self.stop()
        self._error = ""
        mode = (mode or "quick").strip().lower()
        settings = load_remote_settings()

        if mode == "tailscale":
            ts = detect_tailscale()
            host = (tailscale_host or settings.get("tailscale_host") or ts.get("dns_name") or ts.get("tailnet_ip") or "").strip()
            if not host:
                raise RuntimeError("Tailscale не запущен или не удалось определить имя узла (*.ts.net).")
            host = urlsplit(host if "://" in host else f"https://{host}").hostname or host
            registered = self._auth.add_trusted_host(host)
            self._registered_host = registered
            self._mode = "tailscale"
            self._public_url = f"https://{registered}" if registered.endswith(".ts.net") else f"http://{registered}:{config.running_port}"
            save_remote_settings({"tunnel_mode": "tailscale", "tailscale_host": registered})
            wake_lock.acquire("tunnel")
            return self.status()

        exe = find_cloudflared()
        if not exe:
            raise RuntimeError("cloudflared не установлен. Установите Cloudflare Tunnel (cloudflared) или используйте Tailscale.")

        port = config.running_port
        if mode == "named":
            domain = (custom_domain or settings.get("custom_domain") or "").strip()
            if not domain:
                raise RuntimeError("Укажите ваш домен для Cloudflare Named Tunnel (например, council.example.com).")
            domain = urlsplit(domain if "://" in domain else f"https://{domain}").hostname or domain
            if cloudflare_token.strip():
                vault.set_secret(CF_TOKEN_KEY, cloudflare_token.strip())
            token = _safe_get_secret(CF_TOKEN_KEY)
            if not token:
                raise RuntimeError("Укажите токен Cloudflare Tunnel (он сохранится в системном хранилище ключей).")
            cmd = [exe, "tunnel", "--no-autoupdate", "run", "--token", token]
            self._registered_host = self._auth.add_trusted_host(domain)
            self._public_url = f"https://{self._registered_host}"
            self._mode = "named"
            save_remote_settings({"tunnel_mode": "named", "custom_domain": self._registered_host})
            self._proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            self._reader_task = asyncio.create_task(self._drain_logs(self._proc))
            wake_lock.acquire("tunnel")
            return self.status()

        # Quick Tunnel: *.trycloudflare.com
        cmd = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
        self._proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        self._mode = "quick"
        url_found = asyncio.Event()

        async def _watch() -> None:
            assert self._proc is not None
            streams = [s for s in (self._proc.stderr, self._proc.stdout) if s is not None]
            for stream in streams:
                async for raw in stream:
                    line = raw.decode("utf-8", errors="ignore")
                    m = _TRYCLOUDFLARE_RE.search(line)
                    if m and not self._public_url:
                        self._public_url = m.group(0)
                        host = urlsplit(self._public_url).hostname or ""
                        if host:
                            self._registered_host = self._auth.add_trusted_host(host)
                        url_found.set()

        self._reader_task = asyncio.create_task(_watch())
        try:
            await asyncio.wait_for(url_found.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            self._error = "cloudflared не выдал публичный адрес за 20 секунд."
            await self.stop()
            raise RuntimeError(self._error)
        save_remote_settings({"tunnel_mode": "quick"})
        wake_lock.acquire("tunnel")
        return self.status()

    async def _drain_logs(self, proc: asyncio.subprocess.Process) -> None:
        for stream in (proc.stderr, proc.stdout):
            if stream is None:
                continue
            try:
                async for _ in stream:
                    pass
            except Exception:
                pass

    async def stop(self) -> dict[str, Any]:
        if self._reader_task is not None:
            self._reader_task.cancel()
            self._reader_task = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=5.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._registered_host:
            self._auth.remove_trusted_host(self._registered_host)
            self._registered_host = ""
        self._public_url = ""
        self._mode = ""
        wake_lock.release("tunnel")
        return self.status()
