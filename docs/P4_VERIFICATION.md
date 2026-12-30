# P4: мобильный PWA, туннели, Telegram-бот и релизная упаковка v1.0

Проверено 2026-12-30 на Windows 10 (Python 3.14.8, Node 24.19, Vite 6, Svelte 5, Tauri 2).

## Состояние этапа (SPEC §9, §13, §14)

| № | Что | Состояние |
|---|---|---|
| 1 | Адаптивный PWA (`manifest.webmanifest`, `sw.js` без кэширования `/api/*`, `icon.svg`), динамический `DynamicTrustedHostMiddleware`, QR-привязка (`/auth/pair`), `HttpOnly; SameSite=Strict; Secure` cookie, короткоживущий WS-токен (`/api/auth/ws-token`), персистентные устройства в `paired_devices` и мгновенный отзыв | готово |
| 2 | Менеджер туннелей (`backend/remote/tunnel.py`: Cloudflare Quick Tunnel, Cloudflare Named Domain с токеном в `keyring`, Tailscale `*.ts.net`) + запрет сна ПК (`backend/remote/wake_lock.py`: `SetThreadExecutionState` на Windows / `caffeinate` на macOS с автоотключением при простое) | готово |
| 3 | Telegram-бот (`backend/remote/telegram_bot.py`): Long Polling без домена/туннеля, подтверждение владельца на экране ПК, приватный режим «Только уведомления и управление» по умолчанию, осознанный полный режим с голосовыми `.ogg` через Whisper и идемпотентным `client_request_id`, inline-кнопки управления раундами | готово |
| 4 | Контракт Telegram Mini App (`backend/remote/telegram_webapp.py`): криптографическая проверка `initData` (HMAC-SHA256 + проверка свежести `auth_date` + сверка подтверждённого `owner_telegram_id`) | готово |
| 5 | Вкладка **«Телефон и Telegram»** в `SettingsModal.svelte` (QR-код, выбор канала, настройки бота, подтверждение устройств на ПК, отзыв доступа) + проверки в «Докторе» и встроенная справка `docs/ru|en/remote-access.md` | готово |
| 6 | Релизная упаковка v1.0: системный трей в Tauri 2 (`main.rs` сворачивается в трей только при активном удалённом доступе, не ломая `smoke_app.py`), CLI-точка входа `ai-council` (`backend/cli.py` для `uvx ai-council`), workflow `.github/workflows/release.yml`, `README.md` (EN), `README.ru.md` (RU), `TRADEMARKS.md`, `CONTRIBUTING.md`, `THIRD_PARTY_LICENSES.md` | готово |

## Результаты проверок

- `npm run check` (`svelte-check --tsconfig ./tsconfig.json`): **0 ошибок**.
- `npm run build` (`vite build`): **успешно (22.6 с)**, в `frontend/dist/` включены PWA-файлы (`manifest.webmanifest`, `sw.js`, `icon.svg`, `app.js`).
- `ai-council --version` (editable install `pyproject.toml`): **`AI Council 2.0.0`**.
- `pytest tests/test_p4_remote_release.py tests/test_security.py -v`: **55 / 55 passed** (13.7 с).
- Полный регрессионный прогон `pytest tests/ -q`: **345 / 345 passed** (3 мин 41 с, 0 регрессий).

## Что не проверено вживую

- Сборка установщиков Windows (`.exe`/`.msi`) и macOS (`.dmg`) и `smoke_app.py` на раннерах GitHub Actions (запустится после отправки ветки `v2-dev` или тега `v2.0.0`).
- Реальный трафик через внешний `cloudflared` и живой токен `@BotFather` на телефоне (покрыто модульными и интеграционными тестами с проверкой протокола, HMAC, QR, идемпотентности и приватности).
