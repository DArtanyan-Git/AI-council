"""Sign-in to remote MCP servers in the user's browser. Tokens live in the system store only (SPEC §19)."""

from __future__ import annotations

import asyncio
import json
import re
import time
import webbrowser
from functools import partial

from mcp.client.oauth import OAuthApp, StoreKey, UserAuth, authorize_in_browser

from ..security import vault

SIGN_IN_SECONDS = 300
TOKENS = re.compile(r'"(?:access_token|refresh_token|client_secret|code_verifier)"\s*:\s*("(?:[^"\\]|\\.)+")')


def _remember(record: str) -> None:
    """The vault hides a whole record in logs and answers; here also the tokens inside it."""
    for token in TOKENS.findall(record):
        vault.remember(json.loads(token))


class VaultStore:
    """What the SDK keeps for one connection: tokens and the registration of this app at the server."""

    def __init__(self, integration_id: str) -> None:
        self.name = f"mcp_{integration_id}_oauth"
        self._pending: dict[str, tuple[str, float]] = {}  # a sign-in that is going on does not outlive the program

    def _load(self) -> dict[str, tuple[str, float]]:
        now = time.time()
        values = {**json.loads(vault.get_secret(self.name) or "{}"), **self._pending}
        return {k: (v, until) for k, (v, until) in values.items() if not until or until > now}

    async def get(self, key: StoreKey) -> str | None:
        value = self._load().get(str(key), (None, 0))[0]
        _remember(value or "")
        return value

    async def compare_and_set(self, key: StoreKey, expected: str | None, value: str | None, ttl: int | None) -> bool:
        values, name = self._load(), str(key)  # no await below: nothing can come in between
        if values.get(name, (None, 0))[0] != expected:
            return False
        _remember(value or "")
        until = time.time() + ttl if ttl else 0
        if key.context is None:
            self._pending.pop(name, None)
            if value is not None:
                self._pending[name] = (value, until)
            return True
        kept = {k: v for k, v in values.items() if k not in self._pending and k != name}
        if value is not None:
            kept[name] = (value, until)
        if kept:
            vault.set_secret(self.name, json.dumps(kept))
        else:
            vault.delete_secret(self.name)
        return True


async def _open(url: str) -> None:
    await asyncio.to_thread(webbrowser.open, url)


_stores: dict[str, VaultStore] = {}


def auth_for(integration_id: str, url: str, interactive: bool = False) -> UserAuth:
    """In a turn nobody expects a browser window: without a valid token the call fails and says that a sign-in is needed."""
    store = _stores.setdefault(integration_id, VaultStore(integration_id))
    handler = partial(authorize_in_browser, open_url=_open, timeout=SIGN_IN_SECONDS) if interactive else None
    return OAuthApp("AI Council", store=store, authorization_handler=handler).auth(url, user_id="local")


async def sign_in(integration_id: str, url: str) -> None:
    await auth_for(integration_id, url, interactive=True).authorize()


async def sign_out(integration_id: str, url: str) -> None:
    await auth_for(integration_id, url).delete_tokens()
    _stores.pop(integration_id, None)
