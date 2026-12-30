"""Telegram Bot via Long Polling — zero domain/tunnel required, privacy-first by default (SPEC §9.1, §9.2).

Key invariants:
- Bot token is stored exclusively in the OS keyring (`telegram_bot_token`).
- Pairing requires explicit owner confirmation on the PC screen (6-digit code / Approve button).
- Privacy-first default (`notifications_only`): sends ONLY short status notifications and inline control
  buttons (Next Round / Verdict / Stop / Status), never transmitting source code or message text.
- Full mode (`full`): opt-in with explicit confirmation; supports text messages, voice `.ogg` messages
  (transcribed via local/cloud Whisper + AI Polish), and idempotent `client_request_id`.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any, Callable, Awaitable

import httpx

from .. import storage, voice
from ..security import vault
from . import pairing
from .tunnel import load_remote_settings, save_remote_settings
from .wake_lock import wake_lock

TG_TOKEN_KEY = "telegram_bot_token"
PENDING_PAIR_TTL = 600.0


def _control_keyboard(room_id: str) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "▶ Следующий раунд", "callback_data": f"next:{room_id}"},
                {"text": "⚖️ Свести итог", "callback_data": f"verdict:{room_id}"},
            ],
            [
                {"text": "⏹ Стоп", "callback_data": f"stop:{room_id}"},
                {"text": "📊 Статус", "callback_data": f"status:{room_id}"},
            ],
        ]
    }


class TelegramBotBridge:
    def __init__(
        self,
        *,
        on_send_message: Callable[[str, str, str], Awaitable[dict[str, Any]]],
        on_next_round: Callable[[str, str], Awaitable[dict[str, Any]]],
        on_verdict: Callable[[str], Awaitable[dict[str, Any]]],
        on_stop: Callable[[str], Awaitable[dict[str, Any]]],
        on_ws_broadcast: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self._on_send_message = on_send_message
        self._on_next_round = on_next_round
        self._on_verdict = on_verdict
        self._on_stop = on_stop
        self._on_ws_broadcast = on_ws_broadcast

        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._bot_username = ""
        self._error = ""
        self._offset = 0
        self._pending_pairs: dict[str, dict[str, Any]] = {}  # code -> {code, telegram_user_id, chat_id, label, expires}

    # ---------- Status & Settings ----------

    def _get_token(self) -> str:
        try:
            return vault.get_secret(TG_TOKEN_KEY) or ""
        except vault.VaultUnavailable:
            return ""

    def has_token(self) -> bool:
        return bool(self._get_token())

    def set_token(self, token: str) -> None:
        clean = (token or "").strip()
        if not clean:
            vault.delete_secret(TG_TOKEN_KEY)
        else:
            vault.set_secret(TG_TOKEN_KEY, clean)

    def pending_pairings(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        self._pending_pairs = {k: v for k, v in self._pending_pairs.items() if v["expires"] > now}
        return [
            {
                "code": v["code"],
                "telegram_user_id": v["telegram_user_id"],
                "label": v["label"],
                "created_at": v["created_at"],
            }
            for v in self._pending_pairs.values()
        ]

    def status(self) -> dict[str, Any]:
        settings = load_remote_settings()
        return {
            "running": self._running,
            "has_token": self.has_token(),
            "bot_username": self._bot_username,
            "error": self._error,
            "privacy_mode": settings["telegram_privacy_mode"],
            "full_confirmed": bool(settings["telegram_full_confirmed"]),
            "pending_pairings": self.pending_pairings(),
            "owners": pairing.active_telegram_owners(),
        }

    def set_privacy_mode(self, mode: str, confirmed: bool = False) -> dict[str, Any]:
        mode = (mode or "notifications_only").strip().lower()
        if mode not in ("notifications_only", "full"):
            raise ValueError("Режим приватности должен быть notifications_only или full.")
        if mode == "full" and not confirmed:
            raise ValueError("Для включения полной передачи текстов и голосовых через Telegram нужно явное подтверждение.")
        save_remote_settings({
            "telegram_privacy_mode": mode,
            "telegram_full_confirmed": confirmed if mode == "full" else False,
        })
        return self.status()

    # ---------- Lifecycle ----------

    async def start(self) -> dict[str, Any]:
        if self._running:
            return self.status()
        token = self._get_token()
        if not token:
            raise RuntimeError("Сначала укажите токен Telegram-бота (от @BotFather).")
        self._error = ""
        me = await self._api_call(token, "getMe", {})
        if not me.get("ok"):
            self._error = str(me.get("description") or "Не удалось подключиться к Telegram Bot API.")
            raise RuntimeError(self._error)
        self._bot_username = str((me.get("result") or {}).get("username") or "")
        self._running = True
        wake_lock.acquire("telegram")
        self._task = asyncio.create_task(self._poll_loop())
        return self.status()

    async def stop(self) -> dict[str, Any]:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        wake_lock.release("telegram")
        return self.status()

    # ---------- Owner Confirmation on PC Screen ----------

    async def approve_pairing(self, code: str, allow_write: bool = False) -> dict[str, Any]:
        pending = self._pending_pairs.pop(code.strip(), None)
        if not pending or pending["expires"] <= time.monotonic():
            raise ValueError("Запрос привязки не найден или истёк.")
        dev = pairing.add_device(
            device_name=pending["label"],
            channel="telegram",
            telegram_user_id=pending["telegram_user_id"],
            allow_write=allow_write,
        )
        token = self._get_token()
        if token and pending.get("chat_id"):
            try:
                await self._send_text(
                    token,
                    pending["chat_id"],
                    "✅ Устройство подтверждено на ПК! Используйте кнопки ниже для управления советом.",
                    reply_markup=_control_keyboard(storage.get_active_room_id()),
                )
            except Exception:
                pass
        await self._on_ws_broadcast({"type": "remote_updated"})
        return dev

    def reject_pairing(self, code: str) -> bool:
        return self._pending_pairs.pop(code.strip(), None) is not None

    # ---------- Polling & Update Handling ----------

    async def _poll_loop(self) -> None:
        while self._running:
            token = self._get_token()
            if not token:
                self._running = False
                break
            try:
                res = await self._api_call(
                    token,
                    "getUpdates",
                    {"offset": self._offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]},
                    http_timeout=35.0,
                )
                if res.get("ok"):
                    for update in res.get("result") or []:
                        uid = int(update.get("update_id") or 0)
                        if uid >= self._offset:
                            self._offset = uid + 1
                        await self.handle_update(update, token=token)
                else:
                    self._error = str(res.get("description") or "Telegram API error")
                    await asyncio.sleep(3.0)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._error = str(exc)
                await asyncio.sleep(3.0)

    async def handle_update(self, update: dict[str, Any], token: str | None = None) -> dict[str, Any]:
        """Process one Telegram update (also directly callable in unit tests)."""
        token = token or self._get_token()
        wake_lock.touch_activity()

        if "callback_query" in update:
            return await self._handle_callback(update["callback_query"], token)
        if "message" in update:
            return await self._handle_message(update["message"], token)
        return {"ignored": True}

    async def _handle_message(self, msg: dict[str, Any], token: str) -> dict[str, Any]:
        sender = msg.get("from") or {}
        tg_uid = str(sender.get("id") or "").strip()
        chat_id = str((msg.get("chat") or {}).get("id") or tg_uid)
        msg_id = str(msg.get("message_id") or secrets.token_hex(4))
        text = str(msg.get("text") or "").strip()
        label = (
            f"Telegram @{sender['username']}"
            if sender.get("username")
            else f"Telegram {sender.get('first_name') or tg_uid}"
        )

        if not tg_uid:
            return {"ignored": True}

        owner = pairing.get_telegram_owner(tg_uid)
        if not owner:
            # Never grant access without explicit confirmation on the PC screen (SPEC §9.2)
            code = f"{secrets.randbelow(1_000_000):06d}"
            self._pending_pairs[code] = {
                "code": code,
                "telegram_user_id": tg_uid,
                "chat_id": chat_id,
                "label": label,
                "created_at": time.strftime("%H:%M:%S"),
                "expires": time.monotonic() + PENDING_PAIR_TTL,
            }
            await self._on_ws_broadcast({"type": "telegram_pair_requested", "code": code, "label": label})
            if token:
                await self._send_text(
                    token,
                    chat_id,
                    f"🔐 Подтвердите подключение на экране ПК.\nКод устройства: {code}\n(Настройки → Телефон и Telegram → «Разрешить это устройство»)",
                )
            return {"action": "pair_requested", "code": code}

        pairing.touch_device(owner["id"])
        room_id = storage.get_active_room_id()
        if not room_id:
            rooms = storage.list_rooms()
            room_id = rooms[0]["id"] if rooms else storage.create_room(title="Совет с телефона")["id"]

        if text.startswith("/start") or text.startswith("/status"):
            summary = self._room_status_line(room_id)
            if token:
                await self._send_text(token, chat_id, summary, reply_markup=_control_keyboard(room_id))
            return {"action": "status", "summary": summary}

        if text.startswith("/next"):
            req_id = f"tg:next:{chat_id}:{msg_id}"
            await self._on_next_round(room_id, req_id)
            if token:
                await self._send_text(token, chat_id, "▶ Запущен следующий раунд.", reply_markup=_control_keyboard(room_id))
            return {"action": "next_round", "room_id": room_id}

        if text.startswith("/verdict"):
            await self._on_verdict(room_id)
            if token:
                await self._send_text(token, chat_id, "⚖️ Запущено сведение итога.", reply_markup=_control_keyboard(room_id))
            return {"action": "verdict", "room_id": room_id}

        if text.startswith("/stop"):
            await self._on_stop(room_id)
            if token:
                await self._send_text(token, chat_id, "⏹ Текущий раунд остановлен.")
            return {"action": "stop", "room_id": room_id}

        settings = load_remote_settings()
        privacy_mode = settings.get("telegram_privacy_mode", "notifications_only")
        if privacy_mode != "full":
            if token:
                await self._send_text(
                    token,
                    chat_id,
                    "🛡 Включён приватный режим «Только уведомления и управление». Используйте кнопки управления или переключите режим на ПК.",
                    reply_markup=_control_keyboard(room_id),
                )
            return {"action": "blocked_privacy_mode"}

        # Full mode: text or voice `.ogg` message
        voice_obj = msg.get("voice") or msg.get("audio")
        if voice_obj and not text:
            file_id = str(voice_obj.get("file_id") or "")
            audio_bytes = await self._download_file(token, file_id)
            tr = await voice.transcribe_audio(audio_bytes, filename="telegram_voice.ogg", polish=True)
            text = str(tr.get("text") or "").strip()
            if not text:
                if token:
                    await self._send_text(token, chat_id, "Не удалось распознать голосовое сообщение.")
                return {"action": "empty_voice"}

        if not text:
            return {"ignored": True}

        req_id = f"tg:msg:{chat_id}:{msg_id}"
        result = await self._on_send_message(room_id, text, req_id)
        if token:
            await self._send_text(
                token,
                chat_id,
                "📨 Сообщение передано совету.",
                reply_markup=_control_keyboard(room_id),
            )
        return {"action": "message_sent", "room_id": room_id, "client_request_id": req_id, "result": result}

    async def _handle_callback(self, cb: dict[str, Any], token: str) -> dict[str, Any]:
        sender = cb.get("from") or {}
        tg_uid = str(sender.get("id") or "").strip()
        cb_id = str(cb.get("id") or "")
        chat_id = str(((cb.get("message") or {}).get("chat") or {}).get("id") or tg_uid)
        data = str(cb.get("data") or "")

        owner = pairing.get_telegram_owner(tg_uid)
        if not owner:
            if token and cb_id:
                await self._api_call(token, "answerCallbackQuery", {"callback_query_id": cb_id, "text": "Нет доступа"})
            return {"action": "unauthorized"}

        pairing.touch_device(owner["id"])
        cmd, _, room_id = data.partition(":")
        room_id = room_id or storage.get_active_room_id()
        note = "Готово"
        if cmd == "next":
            await self._on_next_round(room_id, f"tg:cb:next:{cb_id}")
            note = "▶ Запущен следующий раунд"
        elif cmd == "verdict":
            await self._on_verdict(room_id)
            note = "⚖️ Сводим итог"
        elif cmd == "stop":
            await self._on_stop(room_id)
            note = "⏹ Остановлено"
        elif cmd == "status":
            note = self._room_status_line(room_id)
            if token and chat_id:
                await self._send_text(token, chat_id, note, reply_markup=_control_keyboard(room_id))

        if token and cb_id:
            await self._api_call(token, "answerCallbackQuery", {"callback_query_id": cb_id, "text": note[:180]})
        return {"action": f"cb:{cmd}", "room_id": room_id}

    # ---------- Outgoing Notifications (Privacy-First) ----------

    async def notify_event(self, payload: dict[str, Any]) -> None:
        """Forward key council events to confirmed Telegram owners without leaking code in privacy mode."""
        if not self._running:
            return
        token = self._get_token()
        owners = pairing.active_telegram_owners()
        if not token or not owners:
            return
        ev_type = payload.get("type")
        room_id = str(payload.get("room_id") or "")
        settings = load_remote_settings()
        full_mode = settings.get("telegram_privacy_mode") == "full"

        text = ""
        if ev_type == "round_updated":
            summary = payload.get("summary") or {}
            status = summary.get("round_status") or ""
            rnum = summary.get("current_round") or 0
            if status == "consensus_reached":
                text = f"✅ Раунд {rnum} завершён: консенсус достигнут. Можно свести итог."
            elif status == "waiting_gate":
                text = f"💬 Раунд {rnum} завершён: совет ждёт ваше решение."
        elif ev_type == "approval_requested":
            text = "🛡 Исполнитель запрашивает подтверждение действия на ПК."
        elif ev_type == "message_created" and full_mode:
            msg = payload.get("message") or {}
            if msg.get("sender_type") == "seat":
                snippet = str(msg.get("content") or "").strip()[:700]
                text = f"💬 {msg.get('sender_label') or 'Участник'}:\n{snippet}"

        if not text:
            return

        markup = _control_keyboard(room_id) if room_id else None
        for owner in owners:
            try:
                await self._send_text(token, owner["telegram_user_id"], text, reply_markup=markup)
            except Exception:
                pass

    # ---------- Helpers ----------

    @staticmethod
    def _room_status_line(room_id: str) -> str:
        room = storage.get_room(room_id)
        if not room:
            return "Активных комнат пока нет."
        return (
            f"📋 Комната: {room['title']}\n"
            f"Раунд: {room.get('current_round', 0)} · Статус: {room.get('round_status', 'idle')}\n"
            f"Профиль: {room.get('discussion_profile', 'balance')} · Доступ: {room.get('access_mode', 'readonly')}"
        )

    async def _send_text(
        self, token: str, chat_id: str, text: str, reply_markup: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"chat_id": chat_id, "text": text[:3900]}
        if reply_markup:
            body["reply_markup"] = reply_markup
        return await self._api_call(token, "sendMessage", body)

    async def _download_file(self, token: str, file_id: str) -> bytes:
        meta = await self._api_call(token, "getFile", {"file_id": file_id})
        file_path = str((meta.get("result") or {}).get("file_path") or "")
        if not file_path:
            raise RuntimeError("Telegram не вернул путь к голосовому файлу.")
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"https://api.telegram.org/file/bot{token}/{file_path}")
            resp.raise_for_status()
            return resp.content

    async def _api_call(
        self, token: str, method: str, payload: dict[str, Any], http_timeout: float = 15.0
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=http_timeout) as client:
            resp = await client.post(f"https://api.telegram.org/bot{token}/{method}", json=payload)
            return resp.json()
