"""v1.7 tests: the 20 new plugins (time, math, text, random, passwords,
color, notes, todos, reminders, weather, news, wikipedia, dictionary,
translate, currency, crypto, qr, geo, http, shorten)."""
import asyncio
import importlib.util
import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="tak-v17-")
APP = Path("/home/z/my-project/repos/TakGroq/main.py")
spec = importlib.util.spec_from_file_location("takgroq_v17", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ALL_PLUGINS = ["WorkspacePlugin", "WebPlugin", "GitHubPlugin", "GmailPlugin",
               "DevicePlugin", "TimePlugin", "MathPlugin", "TextPlugin",
               "RandomPlugin", "PasswordsPlugin", "ColorPlugin", "NotesPlugin",
               "TodosPlugin", "RemindersPlugin", "WeatherPlugin", "NewsPlugin",
               "WikipediaPlugin", "DictionaryPlugin", "TranslatePlugin",
               "CurrencyPlugin", "CryptoPlugin", "QrPlugin", "GeoPlugin",
               "HttpPlugin", "ShortenPlugin"]


class _FakePage:
    def __init__(self):
        self.services = []
        self._dialogs = []

    def update(self):
        pass

    def show_dialog(self, d):
        self._dialogs.append(d)

    def pop_dialog(self):
        return self._dialogs.pop() if self._dialogs else None

    def add(self, c):
        pass


def make_app(page):
    app = object.__new__(m.TakApp)
    app.page = page
    m._PAGE_REF[0] = page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.prefs.theme_mode = "dark"
    app.models_cache = list(m.FALLBACK_MODELS)
    app.view = "chats"
    app.current_folder = ""
    app.current_chat_id = None
    app.chat_screen = None
    app._key_dialog_open = False
    app._models_loading = False
    app.scheduler = m.Scheduler(app)
    app.search_query = ""
    app.chat_selection = set()
    app.plugins = m.PluginManager(app.store)
    for n in ALL_PLUGINS:
        app.plugins.register(getattr(m, n)())
    return app


def run(coro):
    return asyncio.run(coro)


def tool(app, pid, name, args):
    return run(app.plugins.execute(
        pid, name, args,
        m.ToolContext(app=app, page=app.page,
                      ws_root=app.store.workspace_for("t1"))))


def test_registry_25_plugins():
    page = _FakePage()
    app = make_app(page)
    assert len(app.plugins.all()) == 25
    total = sum(len(p.tools()) for p in app.plugins.all())
    assert total >= 70
    man = app.plugins.manifest()
    names = {t["function"]["name"] for t in man}
    assert "time__now" in names and "translate__translate" in names
    assert "crypto__crypto_price" not in names        # default off
    assert "http__http_request" not in names          # default off


# ------------------------------------------------------------------ time
def test_time_tools():
    page = _FakePage()
    app = make_app(page)
    tr = tool(app, "time", "now", {})
    assert tr.ok and "Local:" in tr.output and "UTC:" in tr.output
    tr = tool(app, "time", "convert_time",
              {"datetime": "2026-03-20 18:00", "from_tz": "+03:30",
               "to_tz": "+00:00"})
    assert tr.ok and "14:30" in tr.output
    if m._ZoneInfo is not None:
        tr = tool(app, "time", "convert_time",
                  {"datetime": "2026-03-20 18:00", "from_tz": "Asia/Tehran",
                   "to_tz": "Europe/London"})
        assert tr.ok and "14:30" in tr.output
    tr = tool(app, "time", "date_diff",
              {"a": "2026-12-22", "b": "2026-12-25"})
    assert tr.ok and "+3" in tr.output
    tr = tool(app, "time", "countdown", {"when": "2026-12-31 23:59"})
    assert tr.ok and ("until" in tr.output or "ago" in tr.output)
    assert m._parse_dt("18:30") is not None
    assert m._parse_dt("garbage") is None


# ------------------------------------------------------------------ math
def test_math_tools():
    page = _FakePage()
    app = make_app(page)
    for expr, want in [("2+2", "4"), ("sqrt(16)", "4"), ("2**10", "1024"),
                       ("sin(pi/2)", "1"), ("7 // 2", "3"),
                       ("round(2.567, 2)", "2.57"), ("max(3, 9, 4)", "9")]:
        tr = tool(app, "math", "calculate", {"expression": expr})
        assert tr.ok and tr.output.endswith(want), (expr, tr.output)
    for bad in ["2/0", "import os", "__import__('os')", "open('/etc/passwd')",
                "abc", "2**99999", ""]:
        tr = tool(app, "math", "calculate", {"expression": bad})
        assert not tr.ok, bad
    tr = tool(app, "math", "unit_convert",
              {"value": "10", "from_unit": "km", "to_unit": "mi"})
    assert tr.ok and "6.21" in tr.output
    tr = tool(app, "math", "unit_convert",
              {"value": "100", "from_unit": "f", "to_unit": "c"})
    assert tr.ok and "37.77" in tr.output
    tr = tool(app, "math", "unit_convert",
              {"value": "1", "from_unit": "gib", "to_unit": "mib"})
    assert tr.ok and "1024" in tr.output
    tr = tool(app, "math", "unit_convert",
              {"value": "1", "from_unit": "kg", "to_unit": "volts"})
    assert not tr.ok


# ------------------------------------------------------------------ text
def test_text_tools():
    page = _FakePage()
    app = make_app(page)
    tr = tool(app, "text", "text_stats", {"text": "One two three. Four five!"})
    assert tr.ok and "Words: 5" in tr.output
    cases = {"camel": "helloWorldAgain", "snake": "hello_world_again",
             "kebab": "hello-world-again", "pascal": "HelloWorldAgain"}
    for mode, want in cases.items():
        tr = tool(app, "text", "text_case",
                  {"text": "hello world again", "to": mode})
        assert tr.ok and tr.output == want, (mode, tr.output)
    tr = tool(app, "text", "text_lines",
              {"text": "b\na\nc\na", "op": "dedupe"})
    assert tr.ok and tr.output == "b\na\nc"
    tr = tool(app, "text", "text_lines", {"text": "b\na", "op": "number"})
    assert "1. b" in tr.output and "2. a" in tr.output
    tr = tool(app, "text", "text_base64", {"text": "hello takgroq"})
    assert tr.ok
    tr2 = tool(app, "text", "text_base64", {"text": tr.output, "decode": True})
    assert tr2.output == "hello takgroq"
    tr = tool(app, "text", "text_url", {"text": "a b&c"})
    assert tr.ok and tr.output == "a%20b%26c"
    tr2 = tool(app, "text", "text_url", {"text": tr.output, "decode": True})
    assert tr2.output == "a b&c"
    tr = tool(app, "text", "text_json", {"text": "{\"a\":[1,2]}"})
    assert tr.ok and '"a"' in tr.output
    tr = tool(app, "text", "text_json", {"text": "{bad json"})
    assert not tr.ok


# ---------------------------------------------------------------- random
def test_random_tools():
    page = _FakePage()
    app = make_app(page)
    tr = tool(app, "random", "dice", {"count": 3, "sides": 6})
    assert tr.ok and tr.data["rolls"] and all(1 <= r <= 6 for r in tr.data["rolls"])
    tr = tool(app, "random", "coin", {"flips": 10})
    assert tr.ok and tr.data["heads"] + tr.data["tails"] == 10
    tr = tool(app, "random", "random_number", {"min": "5", "max": "6"})
    assert tr.ok and 5 <= float(tr.data["value"]) <= 6
    tr = tool(app, "random", "random_pick", {"items": "a, b, c"})
    assert tr.ok and tr.output in ("a", "b", "c")
    tr = tool(app, "random", "random_shuffle", {"text": "x\ny\nz"})
    assert tr.ok and sorted(tr.output.splitlines()) == ["x", "y", "z"]
    tr = tool(app, "random", "random_pick", {"items": "only-one"})
    assert not tr.ok


# ------------------------------------------------------------- passwords
def test_password_tools():
    page = _FakePage()
    app = make_app(page)
    tr = tool(app, "passwords", "password", {"length": 24})
    assert tr.ok and len(tr.output) == 24
    tr = tool(app, "passwords", "password",
              {"length": 30, "symbols": False})
    assert tr.ok
    import re as _re
    assert not _re.search(r"[-!@#$%^&*_=+?]", tr.output)
    tr = tool(app, "passwords", "passphrase", {"words": 5})
    assert tr.ok and len(tr.output.split("-")) == 5
    tr = tool(app, "passwords", "password_strength", {"text": "1234"})
    assert tr.ok and "weak" in tr.output.lower()
    tr = tool(app, "passwords", "password_strength",
              {"text": "correct-horse-battery-9-staple"})
    assert tr.ok and ("strong" in tr.output or "excellent" in tr.output)


# ----------------------------------------------------------------- color
def test_color_tools():
    page = _FakePage()
    app = make_app(page)
    tr = tool(app, "color", "color_info", {"color": "#4f46e5"})
    assert tr.ok and "rgb(79, 70, 229)" in tr.output
    tr = tool(app, "color", "color_info", {"color": "rgb(79,70,229)"})
    assert tr.ok and "#4f46e5" in tr.output
    tr = tool(app, "color", "color_contrast",
              {"foreground": "#000000", "background": "#ffffff"})
    assert tr.ok and "21" in tr.output and "PASS" in tr.output
    tr = tool(app, "color", "color_contrast",
              {"foreground": "#777777", "background": "#888888"})
    assert tr.ok and "fail" in tr.output
    tr = tool(app, "color", "color_palette",
              {"base_color": "#4f46e5", "kind": "shades"})
    assert tr.ok and len(tr.data["colors"]) == 6
    tr = tool(app, "color", "color_palette",
              {"base_color": "nope", "kind": "shades"})
    assert not tr.ok


# ----------------------------------------------------------------- notes
def test_notes_roundtrip():
    page = _FakePage()
    app = make_app(page)
    ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))
    tr = run(app.plugins.execute("notes", "note_add",
                                 {"text": "buy oat milk", "title": "groceries"}, ctx))
    assert tr.ok
    nid = tr.data["id"]
    tr = run(app.plugins.execute("notes", "note_list", {}, ctx))
    assert nid in tr.output and "groceries" in tr.output
    tr = run(app.plugins.execute("notes", "note_search", {"query": "oat"}, ctx))
    assert tr.ok and "buy oat milk" in tr.output
    tr = run(app.plugins.execute("notes", "note_delete", {"id": nid}, ctx))
    assert tr.ok
    tr = run(app.plugins.execute("notes", "note_list", {}, ctx))
    assert nid not in tr.output


# ----------------------------------------------------------------- todos
def test_todos_roundtrip():
    page = _FakePage()
    app = make_app(page)
    ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))
    tr = run(app.plugins.execute("todos", "todo_add",
                                 {"text": "ship v1.7", "priority": "high"}, ctx))
    assert tr.ok
    tid = tr.data["id"]
    tr = run(app.plugins.execute("todos", "todo_list", {}, ctx))
    assert "ship v1.7" in tr.output and "high" in tr.output
    tr = run(app.plugins.execute("todos", "todo_done", {"id": tid}, ctx))
    assert tr.ok
    tr = run(app.plugins.execute("todos", "todo_list", {"status": "open"}, ctx))
    assert tid not in tr.output
    tr = run(app.plugins.execute("todos", "todo_list", {"status": "done"}, ctx))
    assert tid in tr.output
    tr = run(app.plugins.execute("todos", "todo_clear_done", {}, ctx))
    assert tr.ok and "1 finished" in tr.output
    tr = run(app.plugins.execute("todos", "todo_list", {"status": "all"}, ctx))
    assert "ship v1.7" not in tr.output


# ------------------------------------------------------------- reminders
def test_reminders_create_and_remove():
    page = _FakePage()
    app = make_app(page)
    chat = m.Chat(id="rem-chat", title="R", created=time.time(),
                  updated=time.time())
    app.store.save_chat(chat)
    ctx = m.ToolContext(app=app, chat=chat,
                        ws_root=app.store.workspace_for(chat.id))
    tr = run(app.plugins.execute("reminders", "reminder_add",
                                 {"when": "2026-12-31 09:00",
                                  "text": "call mom"}, ctx))
    assert tr.ok and "2026-12-31 09:00" in tr.output
    tr = run(app.plugins.execute("reminders", "reminder_list", {}, ctx))
    assert tr.ok and "call mom" in tr.output
    rid = tr.output.split(" ")[0].strip()     # first 6 chars of the id
    tr = run(app.plugins.execute("reminders", "reminder_remove",
                                 {"id": rid}, ctx))
    assert tr.ok
    tr = run(app.plugins.execute("reminders", "reminder_list", {}, ctx))
    assert "call mom" not in tr.output
    # persisted through the Schedule system
    when = "2099-01-01 08:00"
    tr = run(app.plugins.execute("reminders", "reminder_add",
                                 {"when": when, "text": "x"}, ctx))
    assert any("Reminder: x" in s.message
               for s in app.store.load_schedules())


# ------------------------------------------ network tools with fake server
class _Api:
    """Canned responses keyed by URL substring; also a real local HTTP
    server for _http_json/_http_bytes/http_request tests."""
    pass


def test_http_helpers_local_server():
    page = _FakePage()
    app = make_app(page)

    class _H(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/json"):
                body = b'{"ok": true, "n": 5}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            elif self.path.startswith("/png"):
                body = bytes(range(256)) * 4
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
            elif self.path.startswith("/teapot"):
                body = b'{"error": "teapot"}'
                self.send_response(418)
                self.send_header("Content-Type", "application/json")
            else:
                body = b'{"get": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            got = self.rfile.read(n)
            body = json.dumps({"echo": got.decode("utf-8")}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _H)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        st, j = m._http_json(f"http://127.0.0.1:{port}/json")
        assert st == 200 and j["n"] == 5
        st, j = m._http_json(f"http://127.0.0.1:{port}/teapot")
        assert st == 418
        st, b = m._http_bytes(f"http://127.0.0.1:{port}/png")
        assert st == 200 and len(b) == 1024
        st, x = m._http_json("ftp://nope")
        assert st == 0
        # http plugin against the local server
        tr = tool(app, "http", "http_request",
                  {"url": f"http://127.0.0.1:{port}/json"})
        assert tr.ok and "HTTP 200" in tr.output and '"ok"' in tr.output
        tr = tool(app, "http", "http_request",
                  {"url": f"http://127.0.0.1:{port}/teapot"})
        assert tr.ok and "HTTP 418" in tr.output
        tr = tool(app, "http", "http_request",
                  {"url": f"http://127.0.0.1:{port}/x",
                   "method": "POST", "body": "ping"})
        assert tr.ok and "ping" in tr.output
        tr = tool(app, "http", "http_request", {"url": "file:///etc/passwd"})
        assert not tr.ok
        tr = tool(app, "http", "http_request", {"url": "http://x", "headers_json": "{"})
        assert not tr.ok
    finally:
        srv.shutdown()


def test_network_plugins_parsing(monkeypatch=None):
    page = _FakePage()
    app = make_app(page)
    ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))

    canned = {
        "wttr.in": (200, {
            "current_condition": [{"temp_C": "31", "FeelsLikeC": "33",
                                   "humidity": "18",
                                   "windspeedKmph": "14",
                                   "weatherDesc": [{"value": "Sunny"}]}],
            "nearest_area": [{"areaName": [{"value": "Isfahan"}]}],
            "weather": [
                {"date": "2026-12-22", "mintempC": "5", "maxtempC": "16",
                 "hourly": [{"chanceofrain": "10"}, {"chanceofrain": "40"}]},
                {"date": "2026-12-23", "mintempC": "6", "maxtempC": "17",
                 "hourly": [{"chanceofrain": "5"}]}]}),
        "mymemory": (200, {"responseData": {
            "translatedText": "صبح بخیر"}}),
        "dictionaryapi": (200, [{
            "word": "serendipity", "phonetic": "/ˌsɛrənˈdɪpɪti/",
            "phonetics": [{"text": "x"}],
            "meanings": [{"partOfSpeech": "noun",
                          "definitions": [
                              {"definition": "luck that happens by chance",
                               "example": "a happy serendipity"}],
                          "synonyms": ["fluke", "luck"]}]}]),
        "frankfurter": (200, {"amount": 100.0, "base": "USD",
                              "date": "2026-12-22",
                              "rates": {"EUR": 91.2}}),
        "coingecko": (200, {"bitcoin": {"usd": 42350.5,
                                        "usd_24h_change": -1.23}}),
        "en.wikipedia.org/w/api": (200, {"query": {"search": [
            {"title": "Isfahan"}, {"title": "Isfahan province"}]}}),
        "rest_v1/page/summary": (200, {
            "type": "standard", "title": "Isfahan",
            "extract": "Isfahan is a major city in Iran.",
            "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Isfahan"}}}),
        "nominatim": (200, [{"display_name": "Isfahan, Iran",
                             "lat": "32.65", "lon": "51.67"}]),
        "is.gd": (200, {"shorturl": "https://is.gd/ab12cd"}),
        "news.google": (200, None),   # RSS handled separately
    }
    orig_json, orig_bytes = m._http_json, m._http_bytes

    def fake_json(url, timeout=12, headers=None):
        for key, val in canned.items():
            if key in url:
                return val
        return 404, "no"

    def fake_bytes(url, timeout=20):
        if "qrserver" in url:
            return 200, b"\x89PNG" + bytes(400)
        if "news.google" in url:
            rss = ("<?xml version='1.0'?><rss><channel>"
                   "<item><title>AI does thing</title><link>https://x/1</link>"
                   "<pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate>"
                   "<source>Test News</source></item>"
                   "<item><title>More news</title><link>https://x/2</link>"
                   "<pubDate>Tue, 22 Dec 2026 09:00:00 GMT</pubDate>"
                   "<source>Other</source></item></channel></rss>")
            return 200, rss.encode("utf-8")
        return 404, b""

    m._http_json = fake_json
    m._http_bytes = fake_bytes
    try:
        tr = run(app.plugins.execute("weather", "weather",
                                     {"location": "Isfahan"}, ctx))
        assert tr.ok and "31°C" in tr.output and "Isfahan" in tr.output
        assert "16°C" in tr.output and "40%" in tr.output
        tr = run(app.plugins.execute("translate", "translate",
                                      {"text": "good morning", "to": "fa",
                                       "source": "en"}, ctx))
        assert tr.ok and "صبح بخیر" in tr.output
        tr = run(app.plugins.execute("dictionary", "define",
                                      {"word": "serendipity"}, ctx))
        assert tr.ok and "serendipity" in tr.output and "fluke" in tr.output
        tr = run(app.plugins.execute("currency", "currency_convert",
                                      {"amount": "100", "from_cur": "USD",
                                       "to_cur": "EUR"}, ctx))
        assert tr.ok and "91.20" in tr.output
        tr = run(app.plugins.execute("currency", "currency_rates",
                                      {"base": "USD"}, ctx))
        assert tr.ok and "EUR 91.2000" in tr.output
        tr = run(app.plugins.execute("crypto", "crypto_price",
                                      {"coin": "btc", "currency": "usd"}, ctx))
        assert tr.ok and "42,350.5" in tr.output and "1.23" in tr.output
        tr = run(app.plugins.execute("wikipedia", "wiki_search",
                                      {"query": "isfahan"}, ctx))
        assert tr.ok and "Isfahan province" in tr.output
        tr = run(app.plugins.execute("wikipedia", "wiki_summary",
                                      {"topic": "Isfahan"}, ctx))
        assert tr.ok and "major city in Iran" in tr.output
        tr = run(app.plugins.execute("geo", "geocode",
                                      {"place": "Isfahan"}, ctx))
        assert tr.ok and "32.65" in tr.output and "51.67" in tr.output
        tr = run(app.plugins.execute("shorten", "shorten_url",
                                      {"url": "https://github.com/aliattack1/TakGroq"}, ctx))
        assert tr.ok and "https://is.gd/ab12cd" in tr.output
        tr = run(app.plugins.execute("shorten", "shorten_url",
                                      {"url": "not a url at all"}, ctx))
        assert not tr.ok
        tr = run(app.plugins.execute("qr", "qr_make",
                                      {"data": "https://takgroq.app",
                                       "name": "tak.png"}, ctx))
        assert tr.ok and "tak.png" in tr.output
        saved = app.store.workspace_for("t1") / "tak.png"
        assert saved.exists() and saved.read_bytes()[:4] == b"\x89PNG"
        tr = run(app.plugins.execute("news", "news_search",
                                      {"query": "AI", "limit": 2}, ctx))
        assert tr.ok and "AI does thing" in tr.output and "Test News" in tr.output
        tr = run(app.plugins.execute("weather", "weather",
                                      {"location": "Atlantis999"}, ctx))
        # fake returns Isfahan for everything — use a bad-HTTP fake instead
        m._http_json = lambda url, timeout=12, headers=None: (500, "boom")
        tr = run(app.plugins.execute("weather", "weather",
                                     {"location": "x"}, ctx))
        assert not tr.ok
    finally:
        m._http_json = orig_json
        m._http_bytes = orig_bytes


def test_device_stats_tools():
    page = _FakePage()
    app = make_app(page)
    ctx = m.ToolContext(app=app, page=app.page,
                        ws_root=app.store.workspace_for("t1"))
    run(app.plugins.execute("notes", "note_add", {"text": "n1"}, ctx))
    run(app.plugins.execute("todos", "todo_add", {"text": "t1"}, ctx))
    tr = run(app.plugins.execute("device", "storage_stats", {}, ctx))
    assert tr.ok and "Chats:" in tr.output and "Notes: 1" in tr.output
    assert "To-dos: 1" in tr.output and APP_SPEC_VER in tr.output
    app.store.usage.record("llama-3.3-70b-versatile", prompt_tokens=10,
                            completion_tokens=20)
    tr = run(app.plugins.execute("device", "usage_stats", {}, ctx))
    assert tr.ok and "llama-3.3-70b-versatile" in tr.output
    assert "30 tokens" in tr.output


APP_SPEC_VER = f"App version: {m.APP_VERSION}"


def test_manifest_registered_in_real_app_init():
    # the register list in TakApp.__init__ must cover all 25 classes
    src = Path(APP).read_text("utf-8")
    pos = src.index("for _p in (WorkspacePlugin()")
    init = src[pos:src.index("load_external", pos)]
    for n in ALL_PLUGINS:
        assert f"{n}()" in init, n
