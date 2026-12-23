"""v1.11 tests: python↔native widget bridge + TTS license error."""
import asyncio
import importlib.util
import json
import os
import tempfile
import time
from pathlib import Path

_DIR_N = [0]


def fresh_module():
    _DIR_N[0] += 1
    os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(
        prefix=f"tak-v111t{_DIR_N[0]}-")
    spec = importlib.util.spec_from_file_location(
        f"takgroq_v111_{_DIR_N[0]}",
        "/home/z/my-project/repos/TakGroq/main.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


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
        self.toasts = []
        self.dialogs = []

    def update(self):
        pass

    def add(self, *c):
        self.controls.extend(c)

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        return self.dialogs.pop() if self.dialogs else None


def make_app(m):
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
    app._widget_last = 0.0
    app.quick_focus = False
    m.toast = lambda page, msg, error=False: page.toasts.append(msg)
    return app


def test_widget_state_json_schema():
    """The native TakWidgets.kt reads EXACTLY these keys — lock them."""
    m = fresh_module()
    app = make_app(m)
    c1 = m.Chat(id="w1", title="Alpha", created=1.0, updated=2.0)
    c1.messages = [m.Msg(role="user", content="hi"),
                   m.Msg(role="user", content="waiting", queued=True)]
    app.store.save_chat(c1)
    app.prefs.widget_target_chat = "w1"
    app.store.usage.record(
        app.prefs.model, prompt_tokens=100, completion_tokens=50,
        headers={"x-ratelimit-limit-requests": "30",
                 "x-ratelimit-remaining-requests": "25",
                 "x-ratelimit-reset-requests": "2m",
                 "x-ratelimit-limit-tokens": "9000",
                 "x-ratelimit-remaining-tokens": "8000"})
    app.store.upsert_schedule(m.Schedule(
        id="s1", chat_id="w1", message="standup notes", kind="daily",
        at=time.time() + 3600))
    st = m.widget_state_json(app)
    assert st["v"] == 1
    # status
    assert set(st["status"]) == {"line", "sub", "waiting", "chats", "next"}
    assert st["status"]["waiting"] == 1 and st["status"]["chats"] == 1
    assert st["status"]["line"] == "All good"
    # queue
    assert st["queue"]["total"] == 1
    assert st["queue"]["chat"] == "Alpha" and st["queue"]["preview"] == "waiting"
    # schedules
    assert st["schedules"]["message"] == "standup notes"
    assert st["schedules"]["kind"] == "Daily"
    assert st["schedules"]["when"].startswith("in ")
    # limits: used = limit - remaining (5 / 30, 17%)
    assert st["limits"]["fresh"] is True
    assert st["limits"]["req"] == "5 / 30"
    assert st["limits"]["req_pct"] == 17
    assert st["limits"]["tok"] == "1,000 / 9,000"
    assert "resets" in st["limits"]["req_reset"]
    # quick
    assert st["quick"]["chat"] == "Alpha"
    # json-serializable (this is what hits the disk)
    json.dumps(st)


def test_widget_state_json_empty():
    m = fresh_module()
    app = make_app(m)
    st = m.widget_state_json(app)
    assert st["status"]["line"] == "All good"
    assert st["status"]["waiting"] == 0
    assert st["queue"]["total"] == 0
    assert st["schedules"]["message"] == ""
    assert st["limits"]["fresh"] is False
    assert st["quick"]["chat"] == ""
    app.prefs.api_key = ""
    st = m.widget_state_json(app)
    assert st["status"]["line"] == "Needs attention"


def test_write_widget_state_debounce_and_file():
    m = fresh_module()
    app = make_app(m)
    path = Path(app.store.dir) / "widgets.json"
    m.write_widget_state(app, force=True)
    assert path.is_file()
    data = json.loads(path.read_text("utf-8"))
    assert data["v"] == 1
    # debounce: second write within 2s is a no-op (mtime unchanged)
    before = path.read_text("utf-8")
    app.prefs.api_key = ""          # would change the content
    m.write_widget_state(app)
    assert path.read_text("utf-8") == before
    # forced write goes through
    m.write_widget_state(app, force=True)
    data = json.loads(path.read_text("utf-8"))
    assert data["status"]["line"] == "Needs attention"
    # never raises even with a broken app object
    m.write_widget_state(object(), force=True)


def test_check_widget_nav_routing():
    m = fresh_module()
    app = make_app(m)
    nav = Path(app.store.dir) / "widget-nav.json"

    def _set(open_):
        nav.write_text(json.dumps({"open": open_}), "utf-8")

    _set("schedules")
    m.check_widget_nav(app)
    assert app.view == "schedules" and not nav.exists()

    _set("quick")
    m.check_widget_nav(app)
    assert app.view == "widgets" and app.quick_focus is True
    app.quick_focus = False

    _set("status")
    m.check_widget_nav(app)
    assert app.view == "widgets" and not app.quick_focus

    _set("queue")
    m.check_widget_nav(app)
    assert app.view == "widgets"

    # missing / invalid file: no routing, no crash
    app.view = "chats"
    m.check_widget_nav(app)
    assert app.view == "chats"
    nav.write_text("not json", "utf-8")
    m.check_widget_nav(app)
    assert app.view == "chats" and not nav.exists()


def test_tts_friendly_error_license():
    m = fresh_module()
    body = json.dumps({"error": {"message":
        "You must accept the PlayAI TTS license agreement before using "
        "this model. Visit console.groq.com to agree."}})
    err = m._friendly_error(403, body)
    assert err.kind == "license"
    assert "console.groq.com" in err.message
    # plain 403 (no license wording) stays an auth error
    err2 = m._friendly_error(403, json.dumps({"error": {"message": "nope"}}))
    assert err2.kind == "auth"
    # 401 still the key message
    err3 = m._friendly_error(401, "{}")
    assert "API key" in err3.message


def test_tts_model_list_current():
    m = fresh_module()
    ids = [mid for mid, _ in m.TTS_MODELS]
    assert "playai-tts" not in ids, "playai-tts was shut down Dec 31 2025"
    assert "canopylabs/orpheus-v1-english" in ids
    assert m.DEFAULT_TTS_MODEL == "canopylabs/orpheus-v1-english"
