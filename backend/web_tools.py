"""Internet for the members that have none of their own: search and reading of pages, with a cache per room (SPEC §4.4)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx2

from . import storage
from .security import net, vault

CACHE_TTL = 20 * 60
SNIPPET = 260
MAX_CHARS = 20_000
ENGINES = {
    "duckduckgo": "DuckDuckGo (без ключа)", "searxng": "Свой SearXNG", "tavily": "Tavily", "brave": "Brave", "exa": "Exa",
}
WITH_KEY = ("tavily", "brave", "exa")


class WebError(RuntimeError):
    """Said to the model and to the user as it is."""


@dataclass(frozen=True)
class Found:
    title: str
    url: str
    text: str


# ---------- Settings ----------

def settings() -> dict[str, Any]:
    saved = json.loads(storage.get_setting("web_search", "{}"))
    return {"engine": "duckduckgo", "searxng_url": "", "with_key": [], **saved}


def configure(engine: str, searxng_url: str = "", key: str = "") -> dict[str, Any]:
    if engine not in ENGINES:
        raise WebError("Такого поиска нет.")
    now = settings()
    if engine == "searxng":
        parts = urlsplit(searxng_url.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise WebError("Укажите адрес SearXNG, например http://localhost:8080.")
        now["searxng_url"] = searxng_url.strip().rstrip("/")
    if engine in WITH_KEY:
        if key.strip():
            vault.set_secret(f"search_{engine}", key.strip())
            now["with_key"] = sorted({*now["with_key"], engine})
        elif engine not in now["with_key"]:
            raise WebError(f"Для {ENGINES[engine]} нужен ключ.")
    now["engine"] = engine
    storage.set_setting("web_search", json.dumps(now))
    return now


def forget_key(engine: str) -> dict[str, Any]:
    now = settings()
    if engine not in WITH_KEY:
        raise WebError("У этого поиска нет ключа.")
    vault.delete_secret(f"search_{engine}")
    now["with_key"] = [e for e in now["with_key"] if e != engine]
    if now["engine"] == engine:
        now["engine"] = "duckduckgo"
    storage.set_setting("web_search", json.dumps(now))
    return now


# ---------- HTML ----------

SKIP = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form", "button", "iframe", "select"}
BLOCKS = {"p", "div", "section", "article", "main", "ul", "ol", "table", "tr", "blockquote", "pre", "br", "hr", "dl", "dt", "dd", "figure"}
HEADINGS = {f"h{n}": "#" * n + " " for n in range(1, 7)}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Reader(HTMLParser):
    """Readable text of a page with light Markdown. Menus, scripts and forms are dropped."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.title = ""
        self.out: list[str] = []
        self.main: list[str] = []
        self.skipped: list[str] = []
        self.in_title = False
        self.in_main = 0
        self.pre = 0
        self.links: list[tuple[str, int]] = []

    def _put(self, text: str) -> None:
        self.out.append(text)
        if self.in_main:
            self.main.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in VOID and tag not in ("br", "hr"):
            return
        if self.skipped or tag in SKIP:
            if tag not in VOID:
                self.skipped.append(tag)
            return
        if tag == "title":
            self.in_title = not self.title
        elif tag in ("main", "article"):
            self.in_main += 1
        if tag == "pre":
            self.pre += 1
            self._put("\n```\n")
        elif tag in HEADINGS:
            self._put("\n\n" + HEADINGS[tag])
        elif tag == "li":
            self._put("\n- ")
        elif tag in ("td", "th"):
            self._put(" | ")
        elif tag in BLOCKS:
            self._put("\n")
        elif tag == "a":
            href = urljoin(self.base, dict(attrs).get("href") or "")
            self.links.append((href if href.startswith("http") else "", len(self.out)))

    def handle_endtag(self, tag: str) -> None:
        if self.skipped:
            if tag in self.skipped:  # pages forget to close tags: everything opened since is closed too
                while self.skipped.pop() != tag:
                    pass
            return
        if tag == "title":
            self.in_title = False
        elif tag == "a" and self.links:
            href, start = self.links.pop()
            label = "".join(self.out[start:]).strip()
            if href and len(label) > 3 and len(href) <= 200 and href.split("#")[0] != self.base.split("#")[0]:
                self._put(f" ({href})")
        elif tag == "pre" and self.pre:
            self.pre -= 1
            self._put("\n```\n")
        elif tag in HEADINGS or tag in BLOCKS:
            self._put("\n")
        if tag in ("main", "article") and self.in_main:
            self.in_main -= 1

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
        elif not self.skipped:
            self._put(data if self.pre else re.sub(r"\s+", " ", data))


def _tidy(parts: list[str]) -> str:
    text = re.sub(r"[ \t\xa0]+\n", "\n", "".join(parts))
    text = re.sub(r"\n[ \t]+\|", "\n|", re.sub(r"\|\s+", "| ", text))  # blocks inside the cells of a table
    return re.sub(r"\n[ \t]*(?:\n[ \t]*)+", "\n\n", text).strip()


def read_html(html: str, url: str = "") -> tuple[str, str]:
    """Title and text."""
    reader = _Reader(url)
    reader.feed(html)
    reader.close()
    whole, main = _tidy(reader.out), _tidy(reader.main)
    return " ".join(reader.title.split()), main if len(main) > 400 else whole


def decode(page: net.Page) -> str:
    meta = re.search(rb"charset=[\"']?([\w-]+)", page.body[:3000])
    for name in (page.charset, meta[1].decode("ascii") if meta else "", "utf-8"):
        try:
            if name:
                return page.body.decode(name, "replace")
        except LookupError:
            continue
    return page.body.decode("utf-8", "replace")


# ---------- Search engines ----------

def _clean(text: Any) -> str:
    line = " ".join(re.sub(r"<[^>]+>", "", str(text or "")).split())
    return line if len(line) <= SNIPPET else line[: SNIPPET - 1] + "…"


class _DuckParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[dict[str, str]] = []
        self.field = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag != "a":
            return
        if "result__a" in classes:
            href = urljoin("https://duckduckgo.com", a.get("href") or "")
            target = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
            self.found.append({"title": "", "url": target, "text": ""})
            self.field = "title"
        elif "result__snippet" in classes and self.found:
            self.field = "text"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.field = ""

    def handle_data(self, data: str) -> None:
        if self.field:
            self.found[-1][self.field] += data


def parse_duckduckgo(html: str) -> list[Found]:
    parser = _DuckParser()
    parser.feed(html)
    # An advertisement leads back to DuckDuckGo itself
    return [Found(_clean(f["title"]), f["url"], _clean(f["text"])) for f in parser.found
            if f["url"].startswith("http") and "duckduckgo.com/y.js" not in f["url"]]


async def _duckduckgo(query: str, _n: int, _now: dict[str, Any]) -> list[Found]:
    html = decode(await net.fetch_public("https://html.duckduckgo.com/html/?" + urlencode({"q": query})))
    found = parse_duckduckgo(html)
    if not found and "anomaly" in html:
        raise WebError("DuckDuckGo принял запрос за робота. Подождите или выберите другой поиск в разделе «Подключения».")
    return found


async def _api(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    """The address comes from this file or from the user's own settings, never from a model."""
    async with httpx2.AsyncClient(timeout=20) as client:
        response = await client.request(method, url, **kwargs)
    if response.status_code != 200:
        raise WebError(f"Поиск ответил ошибкой {response.status_code}.")
    try:
        return response.json()
    except ValueError as exc:
        raise WebError("Поиск отвечает не в формате JSON.") from exc


async def _searxng(query: str, _n: int, now: dict[str, Any]) -> list[Found]:
    try:
        raw = await _api("GET", f"{now['searxng_url']}/search", params={"q": query, "format": "json"})
    except WebError as exc:
        raise WebError(f"SearXNG: {exc} Проверьте, что в его настройках разрешён формат json.") from exc
    return [Found(_clean(r.get("title")), str(r.get("url")), _clean(r.get("content"))) for r in raw.get("results") or []]


async def _tavily(query: str, n: int, _now: dict[str, Any]) -> list[Found]:
    raw = await _api("POST", "https://api.tavily.com/search", headers={"Authorization": f"Bearer {_key('tavily')}"},
                     json={"query": query, "max_results": n})
    return [Found(_clean(r.get("title")), str(r.get("url")), _clean(r.get("content"))) for r in raw.get("results") or []]


async def _brave(query: str, n: int, _now: dict[str, Any]) -> list[Found]:
    raw = await _api("GET", "https://api.search.brave.com/res/v1/web/search", headers={"X-Subscription-Token": _key("brave")},
                     params={"q": query, "count": n})
    found = (raw.get("web") or {}).get("results") or []
    return [Found(_clean(r.get("title")), str(r.get("url")), _clean(r.get("description"))) for r in found]


async def _exa(query: str, n: int, _now: dict[str, Any]) -> list[Found]:
    raw = await _api("POST", "https://api.exa.ai/search", headers={"x-api-key": _key("exa")},
                     json={"query": query, "numResults": n, "contents": {"highlights": True}})
    return [Found(_clean(r.get("title")), str(r.get("url")), _clean(" … ".join(r.get("highlights") or [])))
            for r in raw.get("results") or []]


def _key(engine: str) -> str:
    key = vault.get_secret(f"search_{engine}")
    if not key:
        raise WebError(f"Нет ключа {ENGINES[engine]}. Добавьте его в разделе «Подключения».")
    return key


SEARCH: dict[str, Callable[[str, int, dict[str, Any]], Awaitable[list[Found]]]] = {
    "duckduckgo": _duckduckgo, "searxng": _searxng, "tavily": _tavily, "brave": _brave, "exa": _exa,
}


# ---------- Cache ----------

class WebTools:
    """Members of one room often ask the same: the second one gets the same answer, or waits for it."""

    def __init__(self) -> None:
        self._cache: dict[tuple[Any, ...], tuple[float, asyncio.Task[Any]]] = {}

    async def _once(self, key: tuple[Any, ...], work: Callable[[], Awaitable[Any]]) -> Any:
        now = time.monotonic()
        self._cache = {
            k: (at, task) for k, (at, task) in self._cache.items()
            if now - at < CACHE_TTL and not (task.done() and (task.cancelled() or task.exception()))
        }
        if key not in self._cache:
            self._cache[key] = (now, asyncio.ensure_future(work()))
        task = self._cache[key][1]
        # Stop pressed by one member's round must not take the page away from the others.
        return task.result() if task.done() else await asyncio.shield(task)

    async def search(self, room_id: str, query: str, max_results: int = 5) -> list[Found]:
        query, now = " ".join(query.split())[:400], settings()
        n = max(1, min(10, max_results))
        if not query:
            raise WebError("Пустой запрос.")

        async def work() -> list[Found]:
            try:
                return await SEARCH[now["engine"]](query, 10, now)
            except (httpx2.HTTPError, net.FetchError) as exc:
                raise WebError(f"Поиск недоступен: {exc or type(exc).__name__}") from exc

        found = await self._once((room_id, "search", now["engine"], query.casefold()), work)
        return found[:n]

    async def fetch(self, room_id: str, url: str, max_chars: int = 8000) -> tuple[str, str, str]:
        """Final address, title and text."""
        url = url.strip().split("#")[0]

        async def work() -> tuple[str, str, str]:
            try:
                page = await net.fetch_public(url)
            except (net.BlockedAddress, net.FetchError) as exc:
                raise WebError(str(exc)) from exc
            raw = decode(page)
            if page.content_type in ("text/html", "application/xhtml+xml") or not page.content_type and "<html" in raw[:2000].lower():
                title, text = await asyncio.to_thread(read_html, raw, page.url)
            elif page.content_type.startswith("text/") or page.content_type.endswith(("json", "xml", "javascript", "yaml")):
                title, text = "", raw
            else:
                raise WebError(f"Это не текст, а {page.content_type or 'файл неизвестного вида'}.")
            return page.url, title, text

        final, title, text = await self._once((room_id, "fetch", url), work)
        limit = max(500, min(MAX_CHARS, max_chars))
        if len(text) > limit:
            text = text[:limit] + f"\n… [показаны первые {limit} знаков из {len(text)}]"
        return final, title, text
