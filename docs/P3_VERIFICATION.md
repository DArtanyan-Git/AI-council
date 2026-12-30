# P3: интерфейс на Svelte 5, «Зал совета», режим «Работа», голос и Доктор

Проверено 2026-12-30 на Windows 10 (Node 24.19, Vite 6, Svelte 5, TypeScript 5.8, Python 3.14.8).

## Состояние этапа (SPEC §14)

| № | Что | Состояние |
|---|---|---|
| 1 | Реализация утверждённого `concept-b3` («Обсидиан, кость и нефрит», тёмная и светлая темы, `prefers-reduced-motion`) на **Svelte 5 + TypeScript + Vite + Tailwind CSS v4** | готово |
| 2 | «Зал совета» (`CouncilHall.svelte` + `frontend/src/hall/`) с 3D-джиннами Ywon (и открытым fallback `bodies.js` без `characters/`), живым стримингом `text_delta` / `tool_event`, чашей согласия, 3-колоночным сравнением, шкалой точек (`Alt+↑/↓`) и печатью вердикта | готово |
| 3 | CommonMark/GFM-рендерер Zero-Broken-Blocks (`markdown-it` + `DOMPurify` + `highlight.js` + `mermaid`): вложенные 4-кавычные заборы, адаптивные таблицы с копированием Markdown/CSV, Artifact Cards, кликабельные ссылки, 1-клик копирование целиком и сохранение в проект | готово |
| 4 | Голос (`backend/voice/`): интерфейс `whisper.cpp` (тег `b5907`, автоподбор модели под ОЗУ), облачный Groq/OpenAI Whisper, браузерный fallback, «✨ Причесать» (AI Polish), чат один на один с персонажем и 0-токенные локальные команды (`«замолчи»`, `«собери совет»`, `«спрячься»`) | готово |
| 5 | Режим «Работа» (`WorkMode.svelte`): вкладки Чат, Файлы (CodeMirror 6), Изменения (diff + выборочный откат + 3-way merge), Терминал (xterm.js), Задачи (`.council/tasks/` + «▶ Запустить работу»), Предпросмотр | готово |
| 6 | Экран «Подключения» (API + OpenRouter `:free` + каталог и импорт MCP), Мастер первого запуска (`WizardModal.svelte`), «Доктор» (`backend/doctor/` + автопочинка + очищенный отчёт), единая справка `docs/ru|en/*.md`, EN/RU i18n, поиск `Ctrl+K` | готово |

## Архитектура фронтенда (`frontend/`)

- **Сборка:** `npm run check` (`svelte-check`: 0 ошибок) и `npm run build` (`vite build` → `frontend/dist/`, вход `/static/app.js` совместим с `desktop-tauri/sidecar/smoke.py`).
- **Один `WebGLRenderer`, одна версия Three.js (`0.188.0`):** код зала перенесён из утверждённого `docs/design/src/hall/` (`scene.js`, `bowl.js`, `bodies.js`, `parts.js`, `palettes.css`). Модели джиннов из `characters/` подгружаются лениво через `/api/characters/manifest` и `/characters/*`; при отсутствии папки `characters/` автоматически работают открытые фигуры из `bodies.js` под Apache-2.0.
- **Локальные шрифты без CDN:** `@fontsource-variable/onest` и `@fontsource-variable/unbounded` встроены в сборку.
- **Упаковка:** обновлены `desktop-tauri/sidecar/council-sidecar.spec` (включает `frontend/dist`, `docs/ru`, `docs/en` и опциональную `characters/`) и `.github/workflows/build.yml` (шаг сборки Svelte 5 перед PyInstaller).

## Новые модули бэкенда

- `backend/voice/engine.py`, `backend/voice/polish.py` — статус/настройки голоса (`/api/voice/status`, `/api/voice/settings`), транскрибация локальным `whisper.cpp` или облачным Groq/OpenAI (`/api/voice/transcribe`), «Причесать» (`/api/voice/polish`), 0-токенные локальные команды (`/api/voice/command`) и чат один на один (`/api/assistant/chat`).
- `backend/doctor/diagnostics.py` — проверки CLI, API, локальных серверов, Git, голоса, прав папок, SQLite/FTS5 (`/api/doctor`), починка в 1 клик (`/api/doctor/fix`) и очищенный от ключей и путей отчёт (`/api/doctor/report`).
- `docs/ru/*.md` и `docs/en/*.md` — единый источник справки для GitHub и встроенного раздела «Помощь» (`/api/docs`).
- `backend/agents.py` — потоковая рассылка `text_delta` (с буферизацией ~60 мс) и `tool_event` по WebSocket.
- `backend/server.py` — сохранение артефактов и файлов редактора (`/api/rooms/{id}/project/save-file` с защитой секретов и path traversal) и хранение UI-настроек (`/api/ui/prefs`).

## Результаты проверок

- `npm run check` (`svelte-check --tsconfig ./tsconfig.json`): **0 ошибок**.
- `npm run build` (`vite build`): **успешно (22.5 с)**, собраны `frontend/dist/index.html`, `frontend/dist/app.js` и чанки (`highlight`, `codemirror`, `xterm`, `three`, `mermaid`).
- `pytest tests/test_p3_ui_voice_doctor.py -v`: **8 / 8 passed** (10.7 с).
- Полный регрессионный прогон `pytest tests/ -q`: **339 / 339 passed** (3 мин 31 с, 0 регрессий).

## Что не проверено вживую

- Сравнение локальных движков GigaAM и `whisper.cpp` на реальных записях русской диктовки (отложено пользователем в P1; инфраструктура `whisper.cpp` и облачный Whisper/AI Polish готовы).
- Сборка установщиков Windows/macOS с новым `frontend/dist` в GitHub Actions (запустится после отправки ветки `v2-dev`).
- Визуальный смоук в реальном окне Tauri на мобильном экране и Safari/WKWebView.
