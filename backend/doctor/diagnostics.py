"""Self-healing diagnostics ('Доктор'): checks CLIs, APIs, Ollama, voice, permissions, and SQLite integrity (SPEC §11.2)."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import sys
from pathlib import Path
from typing import Any

from .. import agents, config, connections, remote, storage
from ..security import permissions, vault
from ..voice import voice_status
from ..workspace.snapshots import Snapshots, find_git


async def run_diagnostics(lang: str = "ru") -> dict[str, Any]:
    """Run all local health checks and attach one-click autofix ids where possible."""
    def tr(ru: str, en: str) -> str:
        return en if lang == "en" else ru

    checks: list[dict[str, Any]] = []

    # 1. CLIs
    bins = agents.discover_binaries()
    found_cli = [b for b in bins.values() if b["cli_available"]]
    for app_id, info in bins.items():
        avail = bool(info["cli_available"])
        authed = bool(info.get("cli_authenticated"))
        if avail and authed:
            status = "ok"
            detail = tr(f"Установлен ({Path(info['cli_path']).name}), вход выполнен", f"Installed ({Path(info['cli_path']).name}), signed in")
            fix, fix_label = "", ""
        elif avail:
            status = "warn"
            detail = tr(f"Установлен ({Path(info['cli_path']).name}), требуется вход", f"Installed ({Path(info['cli_path']).name}), sign-in required")
            fix, fix_label = f"login:{app_id}", tr("Войти", "Sign in")
        else:
            status = "warn"
            detail = tr("Не установлен на этом компьютере", "Not installed on this computer")
            fix, fix_label = "", ""
        checks.append({
            "id": f"cli:{app_id}",
            "category": "cli",
            "title": f"{info['name']} CLI",
            "status": status,
            "detail": detail,
            "fix": fix,
            "fix_label": fix_label,
        })

    # 2. Connected APIs & local model servers
    ov = connections.overview()
    for conn_item in ov["connected"]:
        err = conn_item.get("error") or ""
        checks.append({
            "id": f"api:{conn_item['app']}",
            "category": "api",
            "title": conn_item["name"],
            "status": "error" if err else "ok",
            "detail": err or tr(f"Подключено, моделей: {conn_item['models']}", f"Connected, models: {conn_item['models']}"),
            "fix": f"refresh_api:{conn_item['app']}" if err else "",
            "fix_label": tr("Обновить каталог", "Refresh catalog") if err else "",
        })

    local_detected = await connections.detect_local()
    for app, count in local_detected.items():
        checks.append({
            "id": f"local:{app}",
            "category": "api",
            "title": tr(f"Локальный сервер {app.title()}", f"Local server {app.title()}"),
            "status": "warn",
            "detail": tr(f"Запущен ({count} моделей), но не подключён в совете", f"Running ({count} models), not connected to Council"),
            "fix": f"connect_local:{app}",
            "fix_label": tr("Подключить", "Connect"),
        })

    if not found_cli and not ov["connected"]:
        checks.append({
            "id": "providers:none",
            "category": "cli",
            "title": tr("Нет активных провайдеров", "No providers"),
            "status": "error",
            "detail": tr("Не найдено ни одного CLI и ни одного подключённого API. Запустите мастер настройки.", "No CLI or connected API found. Start the setup wizard."),
            "fix": "open_wizard",
            "fix_label": tr("Запустить мастер", "Start wizard"),
        })

    # 3. Git (needed for shadow-git snapshots & rollback)
    git_exe = find_git()
    checks.append({
        "id": "git",
        "category": "workspace",
        "title": tr("Git (снимки и откат)", "Git (snapshots and rollback)"),
        "status": "ok" if git_exe else "warn",
        "detail": tr("Найден, shadow-git снимки работают", "Git found, snapshots available") if git_exe else tr("Git не найден — откат и diff недоступны", "Git missing, rollback and diff unavailable"),
        "fix": "",
        "fix_label": "",
    })

    # 4. Voice engine
    vs = voice_status()
    cloud_any = any(vs["cloud_ready"].values())
    voice_ok = vs["local_ready"] or cloud_any
    checks.append({
        "id": "voice",
        "category": "voice",
        "title": tr("Голосовая диктовка", "Voice dictation"),
        "status": "ok" if voice_ok else "warn",
        "detail": (
            tr(f"Локальный whisper.cpp готов ({', '.join(vs['installed_models'])})", f"Local whisper.cpp ready ({', '.join(vs['installed_models'])})")
            if vs["local_ready"]
            else tr("Доступен облачный Whisper (Groq/OpenAI)", "Cloud Whisper available (Groq/OpenAI)")
            if cloud_any
            else tr(f"Рекомендуемая модель под {vs['ram_gb']} ГБ ОЗУ: {vs['recommended_model']} (пока используется режим браузера)", f"Recommended for {vs['ram_gb']} GB RAM: {vs['recommended_model']} (using browser mode)")
        ),
        "fix": "",
        "fix_label": "",
    })

    # 5. Folder permissions & paired remote devices
    perms = permissions.list_permissions()
    write_perms = [p for p in perms if p["trust_level"] == 2]
    checks.append({
        "id": "permissions",
        "category": "security",
        "title": tr("Права доступа к папкам", "Folder permissions"),
        "status": "ok",
        "detail": tr(f"Активных папок: {len(perms)} (с правом записи: {len(write_perms)})", f"Active folders: {len(perms)} (writable: {len(write_perms)})"),
        "fix": "revoke_all_permissions" if write_perms else "",
        "fix_label": tr("Отозвать запись", "Revoke write access") if write_perms else "",
    })

    # 5b. Remote access: Cloudflare Tunnel, Tailscale, Telegram Bot, paired devices
    cf_ok = bool(remote.tunnel.find_cloudflared())
    ts = remote.tunnel.detect_tailscale()
    devices = remote.pairing.list_devices()
    try:
        tg_token = bool(vault.get_secret("telegram_bot_token"))
    except vault.VaultUnavailable:
        tg_token = False
    checks.append({
        "id": "remote",
        "category": "remote",
        "title": tr("Удалённый доступ (PWA / Tunnel / Telegram)", "Remote access (PWA / Tunnel / Telegram)"),
        "status": "ok" if (cf_ok or ts["running"] or tg_token) else "warn",
        "detail": (
            tr(f"cloudflared: {'есть' if cf_ok else 'нет'}, ", f"cloudflared: {'installed' if cf_ok else 'missing'}, ")
            + tr(f"Tailscale: {'запущен' if ts['running'] else ('установлен' if ts['installed'] else 'нет')}, ", f"Tailscale: {'running' if ts['running'] else ('installed' if ts['installed'] else 'missing')}, ")
            + tr(f"Telegram-бот: {'настроен' if tg_token else 'не задан'}, ", f"Telegram bot: {'configured' if tg_token else 'not configured'}, ")
            + tr(f"привязано устройств: {len(devices)}", f"paired devices: {len(devices)}")
        ),
        "fix": "revoke_all_devices" if devices else "",
        "fix_label": tr("Отозвать устройства", "Revoke devices") if devices else "",
    })

    # 6. SQLite integrity & FTS5 index
    try:
        with storage.get_conn() as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            fts_count = conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
        fts_ok = integrity == "ok" and fts_count >= msg_count
        checks.append({
            "id": "sqlite",
            "category": "storage",
            "title": tr("База SQLite и индекс FTS5", "SQLite database and FTS5 index"),
            "status": "ok" if fts_ok else "warn",
            "detail": tr(f"integrity={integrity}, сообщений: {msg_count}, в FTS5: {fts_count}", f"integrity={integrity}, messages: {msg_count}, in FTS5: {fts_count}"),
            "fix": "rebuild_fts" if not fts_ok else "rebuild_fts",
            "fix_label": tr("Переиндексировать FTS5", "Rebuild FTS5 index"),
        })
    except Exception as exc:
        checks.append({
            "id": "sqlite",
            "category": "storage",
            "title": tr("База SQLite и индекс FTS5", "SQLite database and FTS5 index"),
            "status": "error",
            "detail": str(exc),
            "fix": "rebuild_fts",
            "fix_label": tr("Переиндексировать FTS5", "Rebuild FTS5 index"),
        })

    summary = {
        "ok": sum(1 for c in checks if c["status"] == "ok"),
        "warn": sum(1 for c in checks if c["status"] == "warn"),
        "error": sum(1 for c in checks if c["status"] == "error"),
    }
    return {"lang": lang, "checks": checks, "summary": summary}


async def autofix(fix_id: str) -> dict[str, Any]:
    """Run one safe self-healing action triggered by the Doctor screen."""
    if fix_id == "rebuild_fts":
        with storage.get_conn() as conn:
            conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
        return {"ok": True, "message": "Индекс FTS5 успешно пересобран."}

    if fix_id == "revoke_all_permissions":
        count = permissions.revoke_all()
        return {"ok": True, "message": f"Отозвано прав папок: {count}. Все комнаты переведены в режим чтения."}

    if fix_id == "revoke_all_devices":
        count = remote.pairing.revoke_all_devices()
        from .. import server as _srv
        _srv.auth.revoke_all_devices()
        return {"ok": True, "message": f"Отозвано привязанных устройств: {count}."}

    if fix_id == "prune_snapshots":
        removed = await asyncio.to_thread(Snapshots.prune_old, 30)
        return {"ok": True, "message": f"Очищено старых каталогов снимков: {removed}."}

    if fix_id.startswith("login:"):
        app_id = fix_id.split(":", 1)[1]
        return agents.launch_cli_login(app_id)

    if fix_id.startswith("refresh_api:"):
        app = fix_id.split(":", 1)[1]
        await connections.refresh(app)
        return {"ok": True, "message": f"Каталог {app} обновлён."}

    if fix_id.startswith("connect_local:"):
        app = fix_id.split(":", 1)[1]
        res = await connections.connect(app)
        return {"ok": True, "message": res["message"]}

    return {"ok": False, "error": f"Неизвестное действие починки: {fix_id}"}


def _strip_paths(text: str) -> str:
    """Remove OS user home directory paths and secret patterns for safe GitHub bug reports (SPEC §11.2)."""
    home = str(Path.home())
    cleaned = text.replace(home, "<USER_HOME>").replace(home.replace("\\", "/"), "<USER_HOME>")
    cleaned = re.sub(r"[A-Za-z]:\\Users\\[^\\\s\"']+", r"<USER_HOME>", cleaned)
    cleaned = re.sub(r"/Users/[^/\s\"']+", "<USER_HOME>", cleaned)
    cleaned = re.sub(r"/home/[^/\s\"']+", "<USER_HOME>", cleaned)
    return vault.mask(cleaned)


async def sanitized_report() -> str:
    """Generate a clean diagnostic report without API keys, user paths, or chat messages (SPEC §11.2)."""
    diag = await run_diagnostics()
    payload = {
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "summary": diag["summary"],
        "checks": [
            {"id": c["id"], "category": c["category"], "status": c["status"], "detail": c["detail"]}
            for c in diag["checks"]
        ],
    }
    return _strip_paths(json.dumps(payload, ensure_ascii=False, indent=2))
