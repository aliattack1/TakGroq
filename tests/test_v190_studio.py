"""v1.9 tests: Plugin Studio engine + integration."""
import asyncio
import importlib.util
import json
import os
import tempfile
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="tak-v19-")
APP = Path("/home/z/my-project/repos/TakGroq/main.py")
spec = importlib.util.spec_from_file_location("takgroq_v19", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ALL = ["WorkspacePlugin", "WebPlugin", "GitHubPlugin", "GmailPlugin",
       "DevicePlugin", "TimePlugin", "MathPlugin", "TextPlugin",
       "RandomPlugin", "PasswordsPlugin", "ColorPlugin", "NotesPlugin",
       "TodosPlugin", "RemindersPlugin", "WeatherPlugin", "NewsPlugin",
       "WikipediaPlugin", "DictionaryPlugin", "TranslatePlugin",
       "CurrencyPlugin", "CryptoPlugin", "QrPlugin", "GeoPlugin",
       "HttpPlugin", "ShortenPlugin", "CalendarsPlugin", "EventsPlugin",
       "HabitsPlugin", "ExpensesPlugin", "SubscriptionsPlugin",
       "FlashcardsPlugin", "CountryPlugin", "BooksPlugin", "RecipesPlugin",
       "HolidaysPlugin", "NumbersPlugin", "GpaPlugin", "RegexPlugin",
       "HashesPlugin", "SubnetPlugin", "NetworkPlugin", "RssPlugin",
       "LoremPlugin", "DiffPlugin", "AnalysisPlugin", "FinancePlugin",
       "ShoppingPlugin", "HealthPlugin", "ChatsearchPlugin", "FunPlugin",
       "MusicPlugin", "SunmoonPlugin", "PrayersPlugin", "WorldPlugin",
       "BookmarksPlugin"]


class _FakePage:
    def __init__(self):
        self.services = []
        self.controls = []
        self._dialogs = []
        self.toasts = []

    def update(self):
        pass

    def add(self, *c):
        self.controls.extend(c)

    def show_dialog(self, d):
        self._dialogs.append(d)

    def pop_dialog(self):
        return self._dialogs.pop() if self._dialogs else None

    @property
    def dialog(self):
        return self._dialogs[-1] if self._dialogs else None


_DIR_N = [0]


def make_app():
    _DIR_N[0] += 1
    os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(
        prefix=f"tak-v19t{_DIR_N[0]}-")
    app = object.__new__(m.TakApp)
    app.page = _FakePage()
    m._PAGE_REF[0] = app.page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.models_cache = list(m.FALLBACK_MODELS)
    app.view = "chats"
    app.current_folder = ""
    app.current_chat_id = None
    app.chat_screen = None
    app.scheduler = m.Scheduler(app)
    app.plugins = m.PluginManager(app.store)
    for n in ALL:
        app.plugins.register(getattr(m, n)())
    app.studio_pid = None
    app.studio_mode = "form"
    app.studio_code = ""
    app.studio_def = None
    m.toast = lambda page, msg, error=False: page.toasts.append(msg)
    return app


DEF = {
    "studio": 1, "id": "", "name": "Study pack", "icon": "SCHOOL",
    "description": "Helpers for studying.", "enabled": True,
    "tools": [
        {"name": "grade_pct", "description": "Percent from score and total",
         "kind": "formula",
         "params": [{"name": "score", "type": "number", "description": "",
                     "required": True},
                    {"name": "total", "type": "number", "description": "",
                     "required": True}],
         "expr": "score / total * 100",
         "output": "{{score}}/{{total}} = {{result}}%",
         "method": "GET", "url": "", "body": "", "extract": "",
         "options": [], "text": ""},
        {"name": "word_of_day", "description": "Random vocabulary word",
         "kind": "choice", "params": [],
         "options": ["serendipity", "ephemeral", "lucid"],
         "output": "", "expr": "", "method": "GET", "url": "",
         "body": "", "extract": "", "text": ""},
        {"name": "motivate", "description": "Personalized pep talk",
         "kind": "template",
         "params": [{"name": "name", "type": "string", "description": "",
                     "required": True}],
         "text": "You've got this, {{name}}!",
         "output": "", "expr": "", "method": "GET", "url": "",
         "body": "", "extract": "", "options": []},
    ],
}


def test_generate_and_run_all_kinds():
    app = make_app()
    src = m._studio_generate_code(DEF)
    plug, err = m._studio_exec(src, "v19_t")
    assert err == "" and plug is not None, err
    assert plug.id == "study_pack"
    assert plug.name == "Study pack"
    assert plug.icon == ft_icon_check()
    assert sorted(t.name for t in plug.tools()) == \
        ["grade_pct", "motivate", "word_of_day"]
    r = m._studio_test_tool(app, DEF, "grade_pct", {"score": "17", "total": "20"})
    assert r.ok and "17/20 = 85%" in r.output
    r = m._studio_test_tool(app, DEF, "motivate", {"name": "Dana"})
    assert r.ok and "You've got this, Dana!" in r.output
    r = m._studio_test_tool(app, DEF, "word_of_day", {})
    assert r.ok and r.output in ("serendipity", "ephemeral", "lucid")
    # params arrive as the declared types
    tool = next(t for t in plug.tools() if t.name == "grade_pct")
    assert [p.name for p in tool.params] == ["score", "total"]
    assert tool.params[0].type == "number"


def ft_icon_check():
    import flet as ft
    assert m.ft.Icons.SCHOOL
    return m.ft.Icons.SCHOOL


def test_studio_def_roundtrip():
    app = make_app()
    app.studio_def = DEF
    app.studio_save_form()
    assert any("Installed Study pack (3 tools)" in t for t in app.page.toasts)
    f = app.store.dir / "plugins" / "study_pack.py"
    assert f.is_file()
    src, d2, err = m._studio_read_file(app, "study_pack")
    assert err == ""
    assert d2 == DEF
    # loader integration: registered + manifest + enabled
    p = app.plugins.get("study_pack")
    assert p is not None
    names = [t["function"]["name"] for t in app.plugins.manifest()]
    assert "study_pack__grade_pct" in names
    assert app.plugins.is_enabled("study_pack") is True
    # the generated file itself is importable by the standard loader
    assert app.plugins._external_ids == ["study_pack"]


def test_validate_errors():
    app = make_app()
    assert m._studio_validate(app, DEF) == []
    d = dict(DEF)
    d["name"] = ""
    assert any("name" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["name"] = "time"                       # built-in collision
    assert any("collides" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["tools"] = []
    assert any("at least one tool" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["tools"] = [dict(DEF["tools"][0], expr="score * mystery")]
    assert any("isn't a parameter" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["tools"] = [dict(DEF["tools"][0], expr="score / (total - total)")]
    assert any("doesn't compute" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["tools"] = [dict(DEF["tools"][1], options=["only"])]
    assert any("at least 2" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["tools"] = [dict(DEF["tools"][2], text="Hi {{wrong}}")]
    assert any("unknown placeholders" in e for e in m._studio_validate(app, d))
    d = dict(DEF)
    d["tools"] = [dict(DEF["tools"][0], description="")]
    assert any("describe what it does" in e for e in m._studio_validate(app, d))


def test_open_studio_modes():
    app = make_app()
    app.studio_def = DEF
    app.studio_save_form()
    app.open_studio("study_pack")
    assert app.view == "studio" and app.studio_mode == "form"
    assert app.studio_def["name"] == "Study pack"
    assert app.studio_pid == "study_pack"
    # hand-written file -> code mode
    f = app.store.dir / "plugins" / "handmade.py"
    f.write_text(
        "class _T(Tool):\n"
        "    name = 'ping'\n"
        "    description = 'pong'\n"
        "    params = ()\n"
        "    def run(self, ctx, **kw):\n"
        "        return ToolResult.text('pong')\n\n"
        "class _P(Plugin):\n"
        "    id = 'handmade'\n"
        "    name = 'Handmade'\n"
        "    icon = ft.Icons.STAR\n"
        "    description = 'written by hand'\n"
        "    version = '1.0.0'\n"
        "    def tools(self):\n"
        "        return [_T()]\n\n"
        "PLUGIN = _P()\n", "utf-8")
    app.plugins.load_external()
    assert app.plugins.get("handmade") is not None
    app.open_studio("handmade")
    assert app.studio_mode == "code" and "ping" in app.studio_code


def test_studio_delete_unregisters():
    app = make_app()
    app.studio_def = DEF
    app.studio_save_form()
    assert app.plugins.get("study_pack") is not None
    app.studio_delete()
    yes = [a for a in app.page.dialog.actions
           if isinstance(a, m.ft.FilledButton)][0]
    yes.on_click(None)
    assert not (app.store.dir / "plugins" / "study_pack.py").exists()
    assert app.plugins.get("study_pack") is None
    assert "study_pack__grade_pct" not in [
        t["function"]["name"] for t in app.plugins.manifest()]


def test_rename_updates_file():
    app = make_app()
    app.studio_def = DEF
    app.studio_save_form()
    assert (app.store.dir / "plugins" / "study_pack.py").is_file()
    d2 = dict(DEF)
    d2["name"] = "Homework pack"
    app.studio_def = d2
    app.studio_pid = "study_pack"
    app.studio_save_form()
    assert (app.store.dir / "plugins" / "homework_pack.py").is_file()
    assert not (app.store.dir / "plugins" / "study_pack.py").exists()
    assert app.plugins.get("homework_pack") is not None
    assert app.plugins.get("study_pack") is None


def test_generated_http_tool():
    app = make_app()
    d = {"studio": 1, "id": "", "name": "AQ", "icon": "PUBLIC",
         "description": "air", "enabled": True,
         "tools": [
             {"name": "pm25", "description": "PM2.5 for a city",
              "kind": "http",
              "params": [{"name": "city", "type": "string",
                          "description": "", "required": True}],
              "method": "GET",
              "url": "https://api.example.com/aq?city={{city}}",
              "body": "", "extract": "data.pm25",
              "output": "{{city}}: {{result}} µg/m³",
              "expr": "", "options": [], "text": ""},
             {"name": "post_echo", "description": "POSTs JSON",
              "kind": "http",
              "params": [{"name": "q", "type": "string",
                          "description": "", "required": True}],
              "method": "POST", "url": "https://api.example.com/echo",
              "body": '{"query": "{{q}}"}', "extract": "echo.query",
              "output": "echoed {{result}}", "expr": "",
              "options": [], "text": ""},
         ]}
    orig = m._http_json
    calls = {}

    def fake_json(url, timeout=12, headers=None, retry_rate_limited=True):
        calls["url"] = url
        if "aq?" in url:
            return 200, {"data": {"pm25": 42}}
        return 404, "no"
    m._http_json = fake_json
    try:
        r = m._studio_test_tool(app, d, "pm25", {"city": "Shiraz"})
        assert r.ok and "Shiraz: 42 µg/m³" in r.output
        assert calls["url"].endswith("city=Shiraz") or "Shiraz" in calls["url"]
    finally:
        m._http_json = orig
    # POST path: exercised through the generated code directly
    import urllib.request
    import urllib.error
    src = m._studio_generate_code(d)

    class _FakeResponse:
        status = 200

        def read(self, n=-1):
            return b'{"echo": {"query": "hi"}}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    captured = {}

    def fake_urlopen(req, timeout=15):
        captured["data"] = req.data
        captured["url"] = req.full_url
        return _FakeResponse()
    orig_uo = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        plug, err = m._studio_exec(src, "v19_post")
        assert plug is not None, err
        tool = next(t for t in plug.tools() if t.name == "post_echo")
        r = tool.run(m.ToolContext(app=app, ws_root=app.store.dir),
                     q="hi")
        assert r.ok and "echoed hi" in r.output
        assert json.loads(captured["data"]) == {"query": "hi"}
    finally:
        urllib.request.urlopen = orig_uo


def test_studio_injection_for_handwritten():
    """The loader now injects stdlib + helpers into user plugins."""
    app = make_app()
    f = app.store.dir / "plugins" / "injectme.py"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(
        "class _T(Tool):\n"
        "    name = 'shout'\n"
        "    description = 'd'\n"
        "    params = (ToolParam('text', 'string', 't'),)\n"
        "    def run(self, ctx, text=''):\n"
        "        import re as _re_mod                      # injected 're'\n"
        "        hashed = _sec and 1 or 0                  # injected '_sec'\n"
        "        ok, v = _safe_eval('2 ** 8')              # injected helper\n"
        "        return ToolResult.text(re.sub(r'[^A-Z]', '', text.upper())\n"
        "                              + f' {ok} {v}')\n\n"
        "class _P(Plugin):\n"
        "    id = 'injectme'\n"
        "    name = 'Inject me'\n"
        "    icon = ft.Icons.BOLT\n"
        "    description = 'tests the injected API'\n"
        "    version = '1.0.0'\n"
        "    def tools(self):\n"
        "        return [_T()]\n\n"
        "PLUGIN = _P()\n", "utf-8")
    app.plugins.load_external()
    p = app.plugins.get("injectme")
    assert p is not None
    r = p.tools()[0].run(m.ToolContext(app=app, ws_root=app.store.dir),
                         text="Hello World 123")
    assert r.ok and "HELLOWORLD" in r.output and "256" in r.output


def test_safe_eval_env():
    assert m._safe_eval("a + b * 2", {"a": 2, "b": 3}) == (True, 8)
    assert m._safe_eval("pi * 2") == (True, round(2 * 3.141592653589793, 8))
    ok, why = m._safe_eval("a + 1", {"a": "x"})
    assert not ok                                # non-numeric env is ignored
    ok, why = m._safe_eval("2 ** 2", {"a": 1})
    assert ok and why == 4


def test_studio_page_builds():
    app = make_app()
    app.open_studio()
    ctl = m.build_studio_page(app)
    assert ctl is not None
    app.studio_def = DEF
    ctl = m.build_studio_page(app)
    assert ctl is not None
    app.studio_mode = "code"
    app.studio_code = "PLUGIN = None"
    ctl = m.build_studio_page(app)
    assert ctl is not None


def test_save_code_flow():
    app = make_app()
    app.open_studio()
    src = m._studio_generate_code(DEF)
    app.studio_save_code(src)
    assert any("from code" in t for t in app.page.toasts)
    assert app.plugins.get("study_pack") is not None
    assert app.view == "settings"


def test_studio_reserved_and_collision_ids():
    app = make_app()
    d = dict(DEF)
    d["name"] = "settings"
    errs = m._studio_validate(app, d)
    assert any("reserved" in e for e in errs)
    # file-exists collision when not editing that pid
    app.studio_pid = None
    f = app.store.dir / "plugins" / "study_pack.py"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("# placeholder", "utf-8")
    d2 = dict(DEF)
    errs = m._studio_validate(app, d2)
    assert any("already exists" in e for e in errs)
    # editing the same pid is fine
    app.studio_pid = "study_pack"
    errs = m._studio_validate(app, d2)
    assert errs == [] or not any("already exists" in e for e in errs)
