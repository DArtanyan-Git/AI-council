# AI Council 2.0

*Ваш личный совет нейросетей. Подключайте любые модели, устраивайте независимые дебаты и получайте выверенные решения и готовый код.*

**[English version (README.md)](README.md)** · **[Техническая спецификация (SPEC.md)](SPEC.md)** · **[Лицензия: Apache-2.0](LICENSE)**

---

## Главные возможности

- **Любая команда (`Провайдеры × Участники`, 2–5 мест):** комбинируйте подписки CLI (**Claude**, **Codex**, **Antigravity**), **OpenRouter** (включая бесплатные `:free`), прямые ключи **Anthropic / OpenAI / DeepSeek**, локальные **Ollama / LM Studio** и десктопные **MCP**-подключения.
- **Независимый совет без конформизма:** строгая изоляция Раунда 1 (участники не видят черновики коллег), перекрёстная критика по компактным `<stance>`-карточкам и «Доске дискуссии», защита рисков меньшинства и автостоп при консенсусе.
- **Измеримая экономия токенов:** Cache-First префиксы, сжатие `<stance>`, ленивое чтение проекта, атомарное резервирование бюджета комнаты и rolling-сжатие (**−79%…−89% эффективных токенов** по бенчмарку против v1).
- **Локальная память между чатами:** SQLite FTS5 (`council_search_history`, ≤1 500 токенов за запрос), персональные правила, кликабельные ссылки на источники и глобальный поиск `Ctrl+K`.
- **Безопасность без «кликни Разрешить 50 раз»:** 2 уровня доступа на папку (по умолчанию «Только чтение»), право записи только у одного исполнителя с ограниченными флагами, автоматические shadow-git снимки и выборочный откат, который **не затирает ваши ручные правки**.
- **«Зал совета» на Svelte 5 + Three.js:** 3D-сцена с живыми статусами, чашей согласия, Zero-Broken-Blocks Markdown-рендерером и Artifact Cards, режимом «Работа» (CodeMirror 6, xterm.js, Diff/Откат, `.council/tasks/`), голосовой диктовкой (`whisper.cpp` / облачный Whisper + «Причесать»), Мастером первого запуска и «Доктором».
- **Полное управление с телефона (PWA + Telegram-бот):** QR-привязка через Cloudflare Tunnel или Tailscale, запрет сна ПК, работа в системном трее и Telegram-бот (Long Polling без домена и проброса портов; приватный режим по умолчанию).

---

## Быстрый старт

### Вариант 1 — Запуск через `uvx` или Python (Windows, macOS, Linux)

```bash
git clone https://github.com/Gitbinder-hub/ai-council.git
cd ai-council
python -m venv .venv
# Windows:
.venv\Scripts\python -m pip install -e .
.venv\Scripts\ai-council
# macOS / Linux:
.venv/bin/python -m pip install -e .
.venv/bin/ai-council
```

- `ai-council` / `ai-council --web` — запускает локальный сервер и открывает браузер с одноразовой ссылкой входа.
- `ai-council --server-only --port 4317` — запуск только локального сервера.

### Вариант 2 — Установщики Tauri 2 (Windows и macOS)

Скачайте сборку из раздела **GitHub Releases**:
- **Windows:** `.exe` (NSIS) или `.msi` (при первом запуске до получения OSS-подписи: SmartScreen → «Подробнее» → «Выполнить в любом случае»).
- **macOS (Apple Silicon):** `.dmg` (на macOS 15+: «Настройки → Конфиденциальность и безопасность → Всё равно открыть», либо запуск без предупреждений через `uvx ai-council`).

---

## Сборка из исходников и тесты

```bash
cd frontend
npm install
npm run check
npm run build
cd ..

python -m pip install -e . pytest httpx
python -m pytest
```

---

## Документация

- [Быстрый старт](docs/ru/getting-started.md)
- [Провайдеры и модели](docs/ru/providers.md)
- [Экономия токенов и безопасность](docs/ru/economy-and-security.md)
- [Телефон (PWA), туннели и Telegram](docs/ru/remote-access.md)

## Лицензии

- Код: **Apache-2.0** ([LICENSE](LICENSE), [NOTICE](NOTICE), [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)).
- Персонажи в `characters/`: [characters/CHARACTERS_LICENSE.md](characters/CHARACTERS_LICENSE.md). Без папки `characters/` автоматически используются открытые фигуры из `frontend/src/hall/bodies.js`.
- Товарные знаки и участие: [TRADEMARKS.md](TRADEMARKS.md) · [CONTRIBUTING.md](CONTRIBUTING.md).
