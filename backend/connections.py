"""Connections to model APIs: rows of `providers`, keys in the system store, catalogues cached for 12 hours (SPEC §4.1).

A connection is set up once for the whole app. In a room a member refers to it as `http_<id>`.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

from . import migrations, seats, storage
from .providers import REGISTRY, BaseProvider
from .providers.http_anthropic import AnthropicProvider
from .providers.http_common import ApiError, HttpProvider, ModelInfo, is_local_url
from .providers.http_ollama import OllamaProvider
from .providers.http_openai import OpenAiProvider, OpenRouterProvider
from .providers.mcp_adapter import McpApp
from .security import vault

CATALOG_TTL = 12 * 3600
MCP_APPS = {app: McpApp(cli) for app, cli in REGISTRY.items()}


class ConnectionProblem(ValueError):
    """The text is shown to the user."""


@dataclass(frozen=True)
class Preset:
    name: str
    base_url: str
    kind: str = "openai_compat"
    needs_key: bool = True
    default_model: str = ""
    key_url: str = ""


PRESETS = {
    "openrouter": Preset("OpenRouter", "https://openrouter.ai/api/v1", key_url="https://openrouter.ai/settings/keys"),
    "anthropic": Preset("Anthropic API", "https://api.anthropic.com", "anthropic_api", default_model="claude-opus-5-6",
                        key_url="https://platform.claude.com/settings/keys"),
    "ollama": Preset("Ollama", "http://127.0.0.1:11434", needs_key=False),
    "lmstudio": Preset("LM Studio", "http://127.0.0.1:1234/v1", needs_key=False),
    "openai": Preset("OpenAI", "https://api.openai.com/v1", key_url="https://platform.openai.com/api-keys"),
    "deepseek": Preset("DeepSeek", "https://api.deepseek.com", key_url="https://platform.deepseek.com/api_keys"),
    "groq": Preset("Groq", "https://api.groq.com/openai/v1", key_url="https://console.groq.com/keys"),
    "mistral": Preset("Mistral", "https://api.mistral.ai/v1", key_url="https://console.mistral.ai/api-keys"),
    "together": Preset("Together", "https://api.together.xyz/v1", key_url="https://api.together.ai/settings/api-keys"),
}


# ---------- Reading ----------

def _rows() -> list[dict[str, Any]]:
    with storage.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM providers WHERE kind IN ('openai_compat', 'anthropic_api') ORDER BY created_at"
        ).fetchall()
    return [{**dict(r), "app": r["id"].removeprefix("http_"), "config": json.loads(r["config_json"] or "{}")} for r in rows]


def _row(app: str) -> dict[str, Any]:
    row = next((r for r in _rows() if r["app"] == app), None)
    if not row:
        raise ConnectionProblem("Такого подключения нет.")
    return row


def _cached(app: str) -> dict[str, Any]:
    return json.loads(storage.get_setting(f"catalog:{app}", "{}"))


def _stored_key(app: str) -> str | None:
    try:
        return vault.get_secret(f"http_{app}")
    except vault.VaultUnavailable as exc:
        raise ApiError(str(exc), "auth") from exc


def _build(app: str, name: str, base_url: str, kind: str, default_model: str, quota_group: str, needs_key: bool,
           catalog: list[ModelInfo], key: str | None = None) -> HttpProvider:
    """`key` overrides the stored one: a new key is checked before it is saved."""
    common = {
        "app": app, "name": name, "base_url": base_url, "quota_group": quota_group, "default_model": default_model,
        "catalog": catalog, "key": (lambda: key) if key is not None else (lambda: _stored_key(app)),
    }
    if kind == "anthropic_api":
        return AnthropicProvider(**common)
    if app == "openrouter":
        return OpenRouterProvider(**common)
    if app == "ywon":  # the built-in model: its address appears when its process starts
        from .assistant_core.local_brain import LocalBrain

        return LocalBrain(**{**common, "key": lambda: None}, needs_key=False)
    if app == "ollama":
        return OllamaProvider(**common)
    if key is None and not needs_key:
        common["key"] = lambda: None
    return OpenAiProvider(**common, needs_key=needs_key)


def _provider(row: dict[str, Any], key: str | None = None) -> HttpProvider:
    models = [ModelInfo(**m) for m in _cached(row["app"]).get("models", [])]
    return _build(row["app"], row["name"], row["base_url"], row["kind"], row["default_model"], row["quota_group"],
                  bool(row["config"].get("has_key")) or bool(row["config"].get("needs_key")), models, key)


def resolve(provider_id: str) -> BaseProvider:
    """The backend of a member: a CLI, an open app or an API."""
    transport, app = seats.split_provider(provider_id)
    if transport == "cli":
        return REGISTRY[app]
    if transport == "mcp":
        return MCP_APPS[app]
    return _provider(_row(app))


def overview() -> dict[str, Any]:
    """For the page. Keys never leave the system store: the page only learns whether there is one."""
    connected = [{
        "id": r["id"], "app": r["app"], "name": r["name"], "kind": r["kind"], "base_url": r["base_url"],
        "local": is_local_url(r["base_url"]), "has_key": bool(r["config"].get("has_key")),
        "needs_key": bool(r["config"].get("needs_key")), "default_model": r["default_model"], "quota_group": r["quota_group"],
        "models": len(_cached(r["app"]).get("models", [])), "error": _cached(r["app"]).get("error", ""),
    } for r in _rows()]
    taken = {c["app"] for c in connected}
    return {
        "connected": connected,
        "presets": [{"app": app, **asdict(p), "local": is_local_url(p.base_url)} for app, p in PRESETS.items() if app not in taken],
    }


def catalog() -> list[dict[str, Any]]:
    """Every model of every connection, with the connection it belongs to."""
    favorites = set(json.loads(storage.get_setting("favorite_models", "[]")))
    return [
        {**m, "provider_id": r["id"], "provider": r["name"], "local": is_local_url(r["base_url"]),
         "favorite": f"{r['id']}|{m['id']}" in favorites}
        for r in _rows() for m in _cached(r["app"]).get("models", [])
    ]


def set_favorite(provider_id: str, model: str, on: bool) -> None:
    favorites = set(json.loads(storage.get_setting("favorite_models", "[]")))
    (favorites.add if on else favorites.discard)(f"{provider_id}|{model}")
    storage.set_setting("favorite_models", json.dumps(sorted(favorites), ensure_ascii=False))


# ---------- Changing ----------

def _clean_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None or parts.query or parts.fragment:
        raise ConnectionProblem("Адрес должен выглядеть как https://сервер/v1.")
    if parts.scheme == "http" and not is_local_url(url):
        raise ConnectionProblem("Для сервера в интернете нужен https: иначе ключ и переписка пойдут открытым текстом.")
    return url


def _save_catalog(app: str, models: list[ModelInfo] | None, error: str = "") -> None:
    old = _cached(app)
    data = {"at": time.time(), "models": [asdict(m) for m in models]} if models is not None else {**old, "error": error}
    storage.set_setting(f"catalog:{app}", json.dumps(data, ensure_ascii=False))


async def connect(app: str = "", name: str = "", base_url: str = "", key: str = "") -> dict[str, Any]:
    """Add a connection, or give an existing one a new key. Nothing is saved until the server has accepted it."""
    key = key.strip()
    old = next((r for r in _rows() if r["app"] == app), None) if app else None
    if old and not key:
        await refresh(app)
        return {"id": old["id"], "message": _cached(app).get("error") or "Список моделей обновлён"}
    if old:
        preset = Preset(old["name"], old["base_url"], old["kind"], bool(old["config"].get("needs_key")), old["default_model"])
    elif app:
        if app not in PRESETS:
            raise ConnectionProblem("Такого подключения нет.")
        preset = PRESETS[app]
    else:
        if not name.strip():
            raise ConnectionProblem("Дайте подключению название.")
        app = uuid.uuid4().hex[:8]
        preset = Preset(" ".join(name.split())[:40], _clean_url(base_url), needs_key=False)
    if preset.needs_key and not key:
        raise ConnectionProblem(f"Для {preset.name} нужен ключ.")

    provider = _build(app, preset.name, preset.base_url, preset.kind, preset.default_model, "", preset.needs_key or bool(key), [], key)
    try:
        models = await provider.fetch_catalog()
        provider.catalog = {m.id: m for m in models}
        note = await provider.check()
    except ApiError as exc:
        text = str(exc).replace(key, "•••") if key else str(exc)
        raise ConnectionProblem(f"{preset.name}: {text}") from exc
    if key:
        vault.set_secret(f"http_{app}", key)
    with storage.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO providers (id, name, kind, base_url, default_model, capabilities_json, quota_group, config_json, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET config_json = excluded.config_json
            """,
            (f"http_{app}", preset.name, preset.kind, preset.base_url, preset.default_model,
             json.dumps(asdict(provider.capabilities())), provider.quota_group,
             json.dumps({"needs_key": preset.needs_key, "has_key": bool(key)}), migrations._now()),
        )
    _save_catalog(app, models)
    return {"id": f"http_{app}", "message": note}


def disconnect(app: str) -> None:
    """Remove a connection with its key. Members who answer through it have to be moved first."""
    row = _row(app)
    with storage.get_conn() as conn:
        used = conn.execute(
            "SELECT s.name, r.title FROM room_seats s JOIN rooms r ON r.id = s.room_id WHERE s.provider_id = ?", (row["id"],)
        ).fetchall()
        if used:
            where = "; ".join(f"{u['name']} в «{u['title']}»" for u in used[:5])
            raise ConnectionProblem(f"Через {row['name']} отвечают: {where}. Сначала выберите им другое подключение.")
    if row["config"].get("has_key"):
        vault.delete_secret(row["id"])
    with storage.get_conn() as conn:
        conn.execute("DELETE FROM providers WHERE id = ?", (row["id"],))
        conn.execute("DELETE FROM settings WHERE key = ?", (f"catalog:{app}",))


async def refresh(app: str = "") -> None:
    """Load catalogues that are older than 12 hours; the named one always. Local servers change often and cost nothing."""
    async def one(row: dict[str, Any]) -> None:
        fresh = time.time() - _cached(row["app"]).get("at", 0) < CATALOG_TTL
        if fresh and row["app"] != app and not is_local_url(row["base_url"]):
            return
        try:
            _save_catalog(row["app"], await _provider(row).fetch_catalog())
        except ApiError as exc:
            _save_catalog(row["app"], None, str(exc))

    await asyncio.gather(*(one(r) for r in _rows()))


async def detect_local() -> dict[str, int]:
    """Which local servers are running right now although they are not connected yet: app -> number of models."""
    async def one(app: str) -> tuple[str, int | None]:
        p = PRESETS[app]
        try:
            return app, len(await _build(app, p.name, p.base_url, p.kind, "", "", False, []).fetch_catalog())
        except ApiError:
            return app, None

    connected = {r["app"] for r in _rows()}
    found = await asyncio.gather(*(one(a) for a in ("ollama", "lmstudio") if a not in connected))
    return {app: n for app, n in found if n is not None}
