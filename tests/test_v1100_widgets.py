"""v1.10 tests: widget engine — stats, send-or-queue, clear-all, prefs."""
import asyncio
import importlib.util
import os
import tempfile
import time
from pathlib import Path

_DIR_N = [0]


def fresh_module():
    _DIR_N[0] += 1
    os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(
        prefix=f"tak-v110t{_DIR_N[0]}-")
    spec = importlib.util.spec_from_file_location(
        f"takgroq_v110_{_DIR_N[0]}",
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

    def update(self):
        pass

    def add(self, *c):
        self.controls.extend(c)


def make_app(m):
    app = object.__new__(m.TakApp)
    app.page = _FakePage()
    m._PAGE_REF[0] = app.page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.models_cache = list(m.FALLBACK_MODELS)
    app.view = "widgets"
    app.current_folder = ""
    app.current_chat_id = None
    app.chat_screen = None
    app.scheduler = m.Scheduler(app)
    app.plugins = m.PluginManager(app.store)
    for n in ALL:
        app.plugins.register(getattr(m, n)())
    m.toast = lambda page, msg, error=False: page.toasts.append(msg)
    return app


def test_queue_and_schedule_stats():
    m = fresh_module()
    app = make_app(m)
    c1 = m.Chat(id="q1", title="Alpha chat", created=1.0, updated=2.0)
    c1.messages = [m.Msg(role="user", content="hi"),
                   m.Msg(role="user", content="waiting one", queued=True),
                   m.Msg(role="user", content="waiting two", queued=True)]
    app.store.save_chat(c1)
    c2 = m.Chat(id="q2", title="Beta chat", created=1.0, updated=3.0)
    c2.messages = [m.Msg(role="user", content="waiting three", queued=True)]
    app.store.save_chat(c2)
    rows = m.widget_queue_stats(app)
    assert [r["chat_id"] for r in rows] == ["q1", "q2"]   # busiest first
    assert rows[0]["count"] == 2 and rows[0]["preview"] == "waiting one"
    assert rows[1]["count"] == 1
    # schedules: soonest first, disabled/done excluded
    t = time.time()
    app.store.upsert_schedule(m.Schedule(
        id="s2", chat_id="q1", message="later", kind="once", at=t + 9000))
    app.store.upsert_schedule(m.Schedule(
        id="s1", chat_id="q2", message="sooner", kind="daily", at=t + 120))
    app.store.upsert_schedule(m.Schedule(
        id="s3", chat_id="q1", message="off", kind="once", at=t + 5,
        enabled=False))
    sch = m.widget_schedule_stats(app, 3)
    assert [r["schedule"].id for r in sch] == ["s1", "s2"]
    assert sch[0]["title"] == "Beta chat"
    assert sch[0]["when"].startswith("in ")


def test_limits_and_status_stats():
    m = fresh_module()
    app = make_app(m)
    lim = m.widget_limits_stats(app)
    assert not lim["has_window"]
    st = m.widget_status_stats(app)
    assert st["key_ok"] and not st["attention"]
    assert st["chats"] == 0 and st["queue_total"] == 0
    assert st["limits_synced"] == "never"
    assert st["streaming"] is False
    app.store.usage.record(
        app.prefs.model, prompt_tokens=120, completion_tokens=60,
        headers={"x-ratelimit-limit-requests": "30",
                 "x-ratelimit-remaining-requests": "22",
                 "x-ratelimit-reset-requests": "2m",
                 "x-ratelimit-limit-tokens": "9000",
                 "x-ratelimit-remaining-tokens": "8000"})
    lim = m.widget_limits_stats(app)
    assert lim["has_window"]
    assert lim["req_limit"] == 30 and lim["req_remaining"] == 22
    assert lim["tok_used"] == 0 or lim["tok_limit"] == 9000
    st = m.widget_status_stats(app)
    assert st["limits_synced"] in ("just now",) or "ago" in st["limits_synced"]
    # missing key -> attention
    app.prefs.api_key = ""
    st = m.widget_status_stats(app)
    assert not st["key_ok"] and st["attention"]


def test_send_prompt_sent():
    m = fresh_module()
    app = make_app(m)
    chat = m.Chat(id="sp1", title="Send target", created=1.0, updated=1.0)
    chat.messages = [m.Msg(role="user", content="prior turn")]
    app.store.save_chat(chat)
    calls = {}

    async def fake_reply(store, prefs, c, text, *, on_delta=None):
        calls["text"] = text
        calls["chat"] = c.id
        um = m.Msg(role="user", content=text)
        am = m.Msg(role="assistant", content="reply for " + text, model=prefs.model)
        c.messages += [um, am]
        store.save_chat(c)
        return am
    m.run_scheduled_reply = fake_reply
    res = asyncio.run(m.widget_send_prompt(app, "sp1", "hello widget"))
    assert res == "sent", res
    assert calls["text"] == "hello widget" and calls["chat"] == "sp1"
    out = app.store.load_chat("sp1")
    assert out.messages[-1].content == "reply for hello widget"
    assert not out.messages[-1].queued
    # busy guard cleaned up
    assert "sp1" not in app.scheduler.busy_chats


def test_send_prompt_queues_when_busy():
    m = fresh_module()
    app = make_app(m)
    chat = m.Chat(id="sp2", title="Busy chat", created=1.0, updated=1.0)
    chat.messages = [m.Msg(role="user", content="hi")]
    app.store.save_chat(chat)

    class _FakeCS:
        def __init__(self, c):
            self.chat = c
            self.streaming = True

        def rebuild(self):
            pass

        def _scroll_bottom(self):
            pass
    loaded = app.store.load_chat("sp2")     # same cached object
    app.chat_screen = _FakeCS(loaded)
    res = asyncio.run(m.widget_send_prompt(app, "sp2", "while busy"))
    assert res == "queued", res
    out = app.store.load_chat("sp2")
    qm = [x for x in out.messages if x.queued]
    assert len(qm) == 1 and qm[0].content == "while busy"
    # headless-busy path: no chat screen, scheduler busy set
    app.chat_screen = None
    app.scheduler.busy_chats.add("sp2")
    res = asyncio.run(m.widget_send_prompt(app, "sp2", "headless busy"))
    assert res == "queued", res
    out = app.store.load_chat("sp2")
    assert len([x for x in out.messages if x.queued]) == 2


def test_send_prompt_errors():
    m = fresh_module()
    app = make_app(m)
    assert asyncio.run(m.widget_send_prompt(app, "", "x")) == "nochat"
    assert asyncio.run(m.widget_send_prompt(app, "ghost", "x")) == "nochat"
    assert asyncio.run(m.widget_send_prompt(app, "ghost", "  ")) == "empty"
    app.prefs.api_key = ""
    chat = m.Chat(id="sp3", title="No key", created=1.0, updated=1.0)
    app.store.save_chat(chat)
    assert asyncio.run(m.widget_send_prompt(app, "sp3", "x")) == "nokey"
    # network failure surfaces as error:...
    app.prefs.api_key = "gsk_test"

    async def boom(store, prefs, c, text, *, on_delta=None):
        raise RuntimeError("network down")
    m.run_scheduled_reply = boom
    res = asyncio.run(m.widget_send_prompt(app, "sp3", "x"))
    assert res.startswith("error:"), res
    assert "sp3" not in app.scheduler.busy_chats


def test_clear_all_queues():
    m = fresh_module()
    app = make_app(m)
    for cid, n in (("ca1", 2), ("ca2", 1)):
        c = m.Chat(id=cid, title=cid, created=1.0, updated=1.0)
        c.messages = [m.Msg(role="user", content="keep")]
        for i in range(n):
            c.messages.append(m.Msg(role="user", content=f"q{i}", queued=True))
        app.store.save_chat(c)
    n = m.widget_clear_all_queues(app)
    assert n == 3
    for cid in ("ca1", "ca2"):
        c = app.store.load_chat(cid)
        assert [x.content for x in c.messages] == ["keep"]
    assert m.widget_queue_stats(app) == []


def test_prefs_widget_target_chat_roundtrip():
    m = fresh_module()
    app = make_app(m)
    app.prefs.widget_target_chat = "abc123"
    app.store.save_prefs()
    s2 = m.Store()
    s2.prefs = s2.load_prefs()
    assert s2.prefs.widget_target_chat == "abc123"


def test_send_prompt_caps_length():
    m = fresh_module()
    app = make_app(m)
    chat = m.Chat(id="sp4", title="Long", created=1.0, updated=1.0)
    app.store.save_chat(chat)

    async def fake_reply(store, prefs, c, text, *, on_delta=None):
        calls["len"] = len(text)
        return m.Msg(role="assistant", content="ok")
    calls = {}
    m.run_scheduled_reply = fake_reply
    long_text = "x" * (m.MAX_INPUT_CHARS + 50)
    res = asyncio.run(m.widget_send_prompt(app, "sp4", long_text))
    assert res == "sent"
    assert calls["len"] == m.MAX_INPUT_CHARS


def test_widget_ago():
    m = fresh_module()
    assert m._widget_ago(0) == "never"
    assert m._widget_ago(time.time()) == "just now"
    assert m._widget_ago(time.time() - 300).endswith("m ago")
    assert m._widget_ago(time.time() - 7200).endswith("h ago")
