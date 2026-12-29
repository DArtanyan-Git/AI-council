"""Pages from the internet on behalf of a model (SPEC §4.4). A model must never reach this computer or the home network.

The name is resolved once, every address is checked, and the connection goes to exactly that address. So a name that
changes its address between the check and the request gains nothing. Every redirect is checked the same way.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx2

MAX_REDIRECTS = 5
MAX_BYTES = 3 * 1024 * 1024
TOTAL_TIMEOUT = 25  # seconds for the whole page with its redirects
MAX_URL = 2000
USER_AGENT = "Mozilla/5.0 (compatible; AICouncil/2.0)"
NAT64 = ipaddress.ip_network("64:ff9b::/96")


class BlockedAddress(ValueError):
    """The address is not allowed. The text is shown to the model and to the user."""


class FetchError(RuntimeError):
    """The page could not be loaded."""


@dataclass(frozen=True)
class Page:
    url: str
    content_type: str
    body: bytes
    charset: str


def is_public(address: str) -> bool:
    """False for this computer, home and company networks, cloud metadata, and IPv6 forms that hide such an IPv4."""
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or (ipaddress.ip_address(int(ip) & 0xFFFFFFFF) if ip in NAT64 else None)
        if inner:
            return is_public(str(inner))
    return ip.is_global and not ip.is_multicast


async def resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def checked_address(url: str) -> tuple[str, str]:
    """Host of the URL and the public address to connect to."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError as exc:
        raise BlockedAddress("Адрес записан с ошибкой.") from exc
    if parts.scheme not in ("http", "https"):
        raise BlockedAddress("Разрешены только адреса http и https.")
    if not host or parts.username is not None or parts.password is not None or len(url) > MAX_URL:
        raise BlockedAddress("Адрес записан с ошибкой.")
    try:
        found = await resolve(host, port or (443 if parts.scheme == "https" else 80))
    except (OSError, UnicodeError) as exc:
        raise FetchError(f"Сайт {host} не найден.") from exc
    if not found or not all(is_public(a) for a in found):
        raise BlockedAddress(f"Адрес {host} ведёт в локальную или служебную сеть, доступ к нему закрыт.")
    # Many homes have no working IPv6
    return host, sorted(found, key=lambda a: ":" in a)[0]


async def _get(client: httpx2.AsyncClient, url: str, headers: dict[str, str]) -> Page | str:
    """The page, or the address it redirects to."""
    host, address = await checked_address(url)
    parts = urlsplit(url)
    at = f"[{address}]" if ":" in address else address
    port = f":{parts.port}" if parts.port else ""
    ascii_host = host.encode("idna").decode("ascii") if not host.isascii() else host
    pinned = urlunsplit((parts.scheme, at + port, parts.path or "/", parts.query, ""))
    name = f"[{ascii_host}]" if ":" in ascii_host else ascii_host
    request = client.build_request(
        "GET", pinned, headers={**headers, "Host": name + port}, extensions={"sni_hostname": ascii_host}
    )
    response = await client.send(request, stream=True)
    try:
        if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("location"):
            return urljoin(url, response.headers["location"])
        if response.status_code >= 400:
            raise FetchError(f"Сайт {host} ответил ошибкой {response.status_code}.")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                break  # the beginning of a huge page is still useful
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        return Page(url, kind, bytes(body[:MAX_BYTES]), response.charset_encoding or "")
    finally:
        await response.aclose()


async def fetch_public(url: str, headers: dict[str, str] | None = None) -> Page:
    """Load a public page. No cookies, no proxy from the environment: a proxy would connect wherever it likes."""
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "ru,en;q=0.8", **(headers or {})}
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT), httpx2.AsyncClient(timeout=15, trust_env=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                answer = await _get(client, url, headers)
                client.cookies.clear()
                if isinstance(answer, Page):
                    return answer
                url = answer
    except TimeoutError as exc:
        raise FetchError("Сайт отвечает слишком долго.") from exc
    except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
        raise FetchError(f"Страница не загрузилась ({type(exc).__name__}).") from exc
    raise FetchError("Слишком много перенаправлений.")
