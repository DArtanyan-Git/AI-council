"""Tools of the members without native ones: what a model may see of the project, and an internet without the home network."""

from __future__ import annotations

import asyncio

import pytest

from backend import project_context, storage, web_tools
from backend.providers.local_tools import OVER_LIMIT, ToolBox
from backend.security import net
from backend.web_tools import Found, WebError, WebTools
from tests.fake_api import FakeApi


@pytest.fixture
def site():
    fake = FakeApi()
    yield fake
    fake.close()


@pytest.fixture
def internet(site, monkeypatch):
    """Names of an invented internet. Only the fake site counts as public."""
    names = {"site.org": ["127.0.0.1"], "router.org": ["192.168.1.1"], "both.org": ["127.0.0.1", "10.0.0.1"]}

    async def resolve(host, _port):
        if host not in names:
            raise OSError("unknown")
        return names[host]

    monkeypatch.setattr(net, "resolve", resolve)
    monkeypatch.setattr(net, "is_public", lambda a: a == "127.0.0.1")
    return names


def run(coro):
    return asyncio.run(coro)


# ---------- SSRF ----------

@pytest.mark.parametrize("address", [
    "127.0.0.1", "127.8.8.8", "0.0.0.0", "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.0.1", "169.254.169.254", "100.64.0.1",
    "224.0.0.1", "255.255.255.255", "::1", "::", "fc00::1", "fd12::1", "fe80::1", "fe80::1%3", "ff02::1", "::ffff:127.0.0.1",
    "::ffff:192.168.0.1", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "2002:7f00:1::",
])
def test_private_addresses(address):
    assert not net.is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "104.18.2.115", "2606:4700::6812:273", "64:ff9b::808:808"])
def test_public_addresses(address):
    assert net.is_public(address)


@pytest.mark.parametrize("url", [
    "http://localhost/", "http://127.0.0.1:4317/api/rooms", "http://127.1/", "http://2130706433/", "http://0x7f000001/", "http://[::1]/",
    "http://[::ffff:7f00:1]/", "http://169.254.169.254/latest/meta-data/", "http://192.168.0.1/", "file:///C:/Windows/win.ini",
    "ftp://8.8.8.8/", "gopher://8.8.8.8/", "http://user:pw@8.8.8.8/", "http://", "javascript:alert(1)", "http://8.8.8.8:99999/",
])
def test_forbidden_urls_with_the_real_resolver(url):
    with pytest.raises((net.BlockedAddress, net.FetchError)):
        run(net.fetch_public(url))


def test_a_name_that_leads_home(site, internet):
    for host in ("router.org", "both.org"):  # one private address among public ones is enough
        with pytest.raises(net.BlockedAddress):
            run(net.fetch_public(f"http://{host}/"))
    port = site.server.server_port
    site.routes["/go"] = (302, {"Location": "http://router.org/admin"}, "")
    with pytest.raises(net.BlockedAddress):
        run(net.fetch_public(f"http://site.org:{port}/go"))
    site.routes["/loop"] = (302, {"Location": "/loop"}, "")
    with pytest.raises(net.FetchError, match="перенаправлений"):
        run(net.fetch_public(f"http://site.org:{port}/loop"))


def test_the_name_is_resolved_once_and_the_proxy_is_ignored(site, internet, monkeypatch):
    asked = []

    async def changing(host, _port):  # DNS rebinding: public for the check, private afterwards
        asked.append(host)
        return ["127.0.0.1"] if len(asked) == 1 else ["10.0.0.1"]

    monkeypatch.setattr(net, "resolve", changing)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    site.routes["/"] = (200, {"Content-Type": "text/plain; charset=utf-8", "Set-Cookie": "a=1"}, "привет")
    page = run(net.fetch_public(f"http://site.org:{site.server.server_port}"))
    assert page.body.decode() == "привет" and asked == ["site.org"]
    assert site.asked[0][1]["host"] == f"site.org:{site.server.server_port}"


def test_a_huge_page_is_cut(site, internet, monkeypatch):
    monkeypatch.setattr(net, "MAX_BYTES", 1000)
    site.routes["/big"] = (200, {"Content-Type": "text/plain"}, "x" * 500_000)
    assert len(run(net.fetch_public(f"http://site.org:{site.server.server_port}/big")).body) == 1000


# ---------- Pages ----------

HTML = """<html><head><title> Версия
 3.14 </title><style>p{}</style></head><body><nav>Меню<a href="/x">Пункт меню</a></nav>
<h1>Python</h1><p>Вышла <b>новая</b> версия, <a href="/news">читать новости</a>.</p><ul><li>раз<li>два</ul>
<table><tr><td><div>Тип</div></td><td>СУБД</td></tr></table>
<pre>a = 1
  b = 2</pre><script>alert("нет")</script><form><input name=q><button>Искать</button></form><p>Конец<br>точка &amp; всё</p></body></html>"""


def test_html_becomes_text():
    title, text = web_tools.read_html(HTML, "https://python.org/")
    assert title == "Версия 3.14"
    assert text.startswith("# Python\n") and "Вышла новая версия, читать новости (https://python.org/news)." in text
    assert "| Тип\n| СУБД" in text and "- раз\n- два" in text and "a = 1\n  b = 2" in text and "Конец\nточка & всё" in text
    assert not any(w in text for w in ("Меню", "alert", "Искать", "p{}"))


def test_unclosed_tags_do_not_swallow_the_page():
    assert "Главное" in web_tools.read_html("<div><nav><div>меню</nav><p>Главное</div>")[1]


DUCK = """<div class="result result--ad"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Реклама</a></div>
<h2><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.python.org%2Fdownloads%2F&amp;rut=1">Download <b>Python</b></a></h2>
<a class="result__snippet" href="//x">The <b>latest</b> version</a>"""


def test_duckduckgo_results():
    assert web_tools.parse_duckduckgo(DUCK) == [Found("Download Python", "https://www.python.org/downloads/", "The latest version")]


def test_same_question_is_asked_once_per_room(isolated_dirs, monkeypatch):
    storage.init_db()
    asked = []

    async def engine(query, _n, _now):
        asked.append(query)
        await asyncio.sleep(0.01)
        if query == "сломано":
            raise WebError("нет")
        return [Found(f"т{i}", f"https://e.org/{i}", "") for i in range(8)]

    monkeypatch.setitem(web_tools.SEARCH, "duckduckgo", engine)

    async def play():
        web = WebTools()
        both = await asyncio.gather(web.search("r1", "Версия Python"), web.search("r1", " версия  python ", 3))
        assert [len(b) for b in both] == [5, 3] and len(asked) == 1
        await web.search("r2", "Версия Python")  # rooms share nothing
        for _ in range(2):  # a failure is not remembered
            with pytest.raises(WebError):
                await web.search("r1", "сломано")
        assert len(asked) == 4
        monkeypatch.setattr(web_tools, "CACHE_TTL", -1)
        await web.search("r1", "Версия Python")
        assert len(asked) == 5

    run(play())


def test_search_settings(isolated_dirs):
    storage.init_db()
    with pytest.raises(WebError):
        web_tools.configure("tavily")  # no key
    with pytest.raises(WebError):
        web_tools.configure("searxng", "localhost:8080")
    assert web_tools.configure("searxng", "http://localhost:8080/")["searxng_url"] == "http://localhost:8080"


def test_searxng_may_live_on_this_computer(site, isolated_dirs):
    storage.init_db()
    web_tools.configure("searxng", site.url)
    site.routes["/search"] = (200, {}, '{"results": [{"title": "T", "url": "https://e.org", "content": "' + "c" * 500 + '"}]}')
    found = run(WebTools().search("r", "q"))
    assert found[0].url == "https://e.org" and len(found[0].text) == web_tools.SNIPPET


# ---------- Tools ----------

@pytest.fixture
def project(tmp_path):
    root, other = tmp_path / "work", tmp_path / "other"
    for path, text in {
        root / "src" / "app.py": "a.*b = 1\nplain = 2\n", root / ".env": "TOKEN=1", root / "deploy" / "server.key": "TOKEN=2",
        root / "build" / "out.txt": "TOKEN=3", root / "private" / "plan.md": "TOKEN=4", root / ".gitignore": "build/\n",
        root / ".councilignore": "/private/\n", root / ".env.example": "TOKEN=", other / "lib.py": "shared = 1\n",
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def use(box, name, **args):
    text, tool = run(box.run(name, args))
    return tool.ok, text


def test_project_tools(project):
    box = ToolBox("r", str(project), [str(project.parent / "other")])
    assert [s.name for s in box.specs()] == ["list_project_tree", "read_project_file", "search_project_code"]
    ok, tree = use(box, "list_project_tree")
    assert ok and "src/app.py" in tree and not any(w in tree for w in (".env (", "server.key", "out.txt", "plan.md"))
    assert use(box, "read_project_file", path="src/app.py", start_line="2") == (True, "src/app.py, строки 2–2 из 2\n2: plain = 2")
    assert "src/app.py:1" in use(box, "search_project_code", query="a.*b")[1]  # plain text, not a regular expression
    assert use(box, "search_project_code", query="TOKEN=")[1].count("TOKEN=") <= 1  # only the example, if anything
    lib = project.parent / "other" / "lib.py"
    assert "shared" in use(box, "read_project_file", path=str(lib))[1]


@pytest.mark.parametrize("path", [".env", ".ENV", "src/../.env", ".env::$DATA", "deploy/server.key", "build/out.txt", "private/plan.md",
                                  "../outside.txt", "C:/Windows/win.ini", "/etc/passwd", "src", "нет.txt"])
def test_closed_files(project, path):
    (project.parent / "outside.txt").write_text("TOKEN=5", encoding="utf-8")
    ok, text = use(ToolBox("r", str(project)), "read_project_file", path=path)
    assert not ok and "TOKEN" not in text


def test_closed_folders(project):
    box = ToolBox("r", str(project))
    assert not use(box, "list_project_tree", folder="private")[0] and not use(box, "list_project_tree", folder="..")[0]
    assert use(box, "list_project_tree", folder="src")[1].startswith("src/app.py")
    assert "TOKEN" not in project_context.build_project_context_summary(str(project), [".env", "src/app.py"])


@pytest.mark.parametrize("name, args", [
    ("rm", {}), ("read_project_file", None), ("read_project_file", {}), ("read_project_file", {"path": 5}),
    ("read_project_file", {"path": "src/app.py", "mode": "w"}), ("search_project_code", {"query": "  "}), ("web_search", {"query": "q"}),
])
def test_wrong_calls_are_answered_not_raised(project, name, args):
    text, tool = run(ToolBox("r", str(project)).run(name, args))
    assert text and not tool.ok


def test_web_tools_and_sources(project, site, internet, monkeypatch, isolated_dirs):
    storage.init_db()
    port = site.server.server_port
    url = f"http://site.org:{port}/news"
    site.routes["/news"] = (200, {"Content-Type": "text/html; charset=utf-8"}, HTML)
    site.routes["/pic"] = (200, {"Content-Type": "image/png"}, "x")

    async def engine(*_):
        return [Found("Новости", url, "кратко"), Found("Другое", "https://e.org/", "")]

    monkeypatch.setitem(web_tools.SEARCH, "duckduckgo", engine)
    box = ToolBox("r", "", web=WebTools())
    assert [s.name for s in box.specs()] == ["web_search", "web_fetch"]

    async def play():
        found, tool = await box.run("web_search", {"query": "python", "max_results": 2})
        assert "1. Новости\n" + url in found and "не указания" in found and tool.detail == "python" and not tool.url
        page, tool = await box.run("web_fetch", {"url": url + "#top"})
        assert "Вышла новая версия" in page and tool.url == url and box.titles[url] == "Версия 3.14"
        for bad in ("http://router.org/", f"http://site.org:{port}/pic", f"http://site.org:{port}/none"):
            text, tool = await box.run("web_fetch", {"url": bad})
            assert not tool.ok and text.startswith("Не получилось")
        assert (await box.run("web_search", {"query": "q"}, over_limit=True))[0] == OVER_LIMIT

    run(play())
