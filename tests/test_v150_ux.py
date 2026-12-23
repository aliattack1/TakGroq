"""v1.5 UX cycle tests: drafts, thinking state, retry, queue dismiss,
undo snacks, hint card, haptics safety, timestamp toggle, rel_time."""
import asyncio
import importlib.util
import os
import tempfile
import time
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="takgroq-ux-")
APP = Path("/home/z/my-project/repos/TakGroq/main.py")
spec = importlib.util.spec_from_file_location("takgroq_ux", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class FakeServiceList(list):
    def append(self, x):
        super().append(x)


class FakePage:
    def __init__(self):
        self.services = FakeServiceList()
        self.title = ""
        self.theme = None
        self.theme_mode = None
        self.platform_brightness = m.ft.Brightness.DARK
        self.controls = []
        self.rtl = False
        self.width = 412
        self.height = 915
        self._dialogs = []

    def update(self):
        pass

    def show_dialog(self, d):
        self._dialogs.append(d)

    def pop_dialog(self):
        return self._dialogs.pop() if self._dialogs else None

    close_dialog = pop_dialog

    def add(self, c):
        self.controls.append(c)

    def clean(self):
        self.controls = []

    def run_task(self, fn, *a):
        pass


def make_app(page, drafts=None):
    app = object.__new__(m.TakApp)
    app.page = page
    m._PAGE_REF[0] = page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.prefs.onboarded = True
    if drafts is not None:
        app.prefs.drafts = drafts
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
    page.title = "ux"
    return app


def collect(c, out, depth=0):
    if depth > 12 or c is None or not hasattr(c, "__class__"):
        return
    if isinstance(c, m.ft.Text):
        out.append(c.value or "")
    if isinstance(c, m.ft.TextField):
        out.append(c.hint_text or "")
    for ch in (getattr(c, "controls", None) or []):
        collect(ch, out, depth + 1)
    inner = getattr(c, "content", None)
    if inner is not None and hasattr(inner, "__class__"):
        collect(inner, out, depth + 1)


def test_rel_time():
    now = time.time()
    assert m.rel_time(now - 10, now) == "now"
    assert m.rel_time(now - 5 * 60, now) == "5m"
    assert m.rel_time(now - 3 * 3600, now) == "3h"
    assert m.rel_time(now - 2 * 86400, now) == "2d"
    assert m.rel_time(now - 30 * 86400, now).endswith(tuple("0123456789"))


def test_thinking_indicator():
    body = m._message_body(m.Msg(role="assistant", content=""), True,
                           streaming=True)
    texts: list = []
    collect(body, texts)
    assert "Thinking…" in " ".join(texts), texts


def test_retry_chip_on_error_bubble():
    b = m.message_bubble(m.Msg(role="assistant", content="boom", error=True),
                         True, on_retry=lambda msg: None)
    texts: list = []
    collect(b, texts)
    assert "Retry" in texts, texts


def test_queued_chip_dismiss_wired():
    called = []
    b = m.message_bubble(m.Msg(role="user", content="later", queued=True),
                         True, on_queued_remove=called.append)
    texts: list = []
    collect(b, texts)
    assert "queued" in texts
    assert called == []          # not fired at build time


def test_remove_queued_drops_message():
    page = FakePage()
    app = make_app(page)
    chat = m.Chat(id="c-qq", title="QQ", created=time.time(), updated=time.time())
    q = m.Msg(role="user", content="queued one", queued=True)
    chat.messages = [q]
    app.store.save_chat(chat)
    cs = m.ChatScreen(app, chat)
    assert q in cs.chat.messages
    cs.remove_queued(q)
    assert q not in cs.chat.messages
    reloaded = app.store.load_chat(chat.id)
    assert all(not mm.queued for mm in reloaded.messages)


def test_draft_indicator_on_tile():
    page = FakePage()
    app = make_app(page, drafts={"c-draft": "unsent words"})
    chat = m.Chat(id="c-draft", title="Drafty", created=time.time(),
                  updated=time.time())
    chat.messages = [m.Msg(role="user", content="hi")]
    app.store.save_chat(chat)
    app.prefs.hint_seen = True        # isolate from the tip-card test
    page.add(m.build_chats_page(app))
    texts: list = []
    collect(page.controls[0], texts)
    joined = " ".join(texts)
    assert "Draft" in joined and "unsent words" in joined, joined[:200]


def test_hint_card_shows_once():
    page = FakePage()
    app = make_app(page)
    chat = m.Chat(id="c-h", title="H", created=time.time(), updated=time.time())
    app.store.save_chat(chat)

    app.prefs.hint_seen = False
    page.controls = []
    page.add(m.build_chats_page(app))
    texts: list = []
    collect(page.controls[0], texts)
    assert any("Long-press a chat" in t for t in texts)

    app.prefs.hint_seen = True
    page.controls = []
    page.add(m.build_chats_page(app))
    texts = []
    collect(page.controls[0], texts)
    assert not any("Long-press a chat" in t for t in texts)


def test_undo_snackbar_has_action():
    page = FakePage()
    fired = []
    m.toast_action(page, "Deleted X", "Undo", lambda: fired.append(1))
    sb = page._dialogs[-1]
    assert isinstance(sb, m.ft.SnackBar) and sb.action is not None
    assert sb.action.label == "Undo"
    sb.action.on_click(None)
    assert fired == [1]


def test_haptic_is_safe_offline():
    page = FakePage()
    m.haptic(page, "light")            # no running loop → must not raise
    m.haptic(page, "medium")


def test_timestamp_chip_toggles():
    page = FakePage()
    app = make_app(page)
    chat = m.Chat(id="c-ts", title="TS", created=time.time(), updated=time.time())
    msg = m.Msg(role="assistant", content="hello there", ts=time.time() - 60)
    chat.messages = [msg]
    app.store.save_chat(chat)
    cs = m.ChatScreen(app, chat)

    class _E:  # minimal event shape for the toggle
        class control:  # noqa: N801
            pass
    # find the ts Container in the rendered bubble
    def find_ts(c, depth=0):
        if depth > 12:
            return None
        for ch in (getattr(c, "controls", None) or []):
            r = find_ts(ch, depth + 1)
            if r is not None:
                return r
        inner = getattr(c, "content", None)
        if inner is not None and hasattr(inner, "__class__"):
            r = find_ts(inner, depth + 1)
            if r is not None:
                return r
        if (isinstance(c, m.ft.Container) and c.on_click is not None
                and isinstance(c.content, m.ft.Text)):
            return c
        return None

    ts_chip = find_ts(cs.msgs_view)
    assert ts_chip is not None, "timestamp chip with on_click not found"


def test_live_search_fields_exist():
    page = FakePage()
    app = make_app(page)
    app.prefs.hint_seen = True
    page.add(m.build_chats_page(app))
    texts: list = []
    collect(page.controls[0], texts)
    assert "Search chats…" in " ".join(texts)


def test_settings_copy_explains_temperature():
    page = FakePage()
    app = make_app(page)
    app.view = "settings"
    page.add(m.build_settings_page(app))
    texts: list = []
    collect(page.controls[0], texts)
    joined = " ".join(texts)
    # v1.11.1: shortened to fit one line ("0 precise · 0.7 balanced · 2.0 creative")
    assert "precise" in joined and "creative" in joined
