"""v1.12 language tests: picker gate, persistence, fa digits/dates, RTL."""
import importlib.util
import os
import sys
import tempfile
import time
from pathlib import Path

_DIR = tempfile.mkdtemp(prefix="takgroq-v1120-")
os.environ["FLET_APP_STORAGE_DATA"] = _DIR

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_v1120", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.data_dir = lambda: Path(_DIR)

import flet as ft


class FakePage:
    def __init__(self):
        self.title = ""
        self.theme = None
        self.theme_mode = ft.ThemeMode.DARK
        self.platform_brightness = ft.Brightness.DARK
        self.controls = []
        self.rtl = False
        self.fonts = {}

    def update(self):
        pass

    def add(self, c):
        self.controls.append(c)

    def clean(self):
        self.controls = []

    def show_dialog(self, d):
        pass

    def pop_dialog(self):
        return None

    close_dialog = pop_dialog


def make_app(page, lang=""):
    app = object.__new__(m.TakApp)
    app.page = page
    m._PAGE_REF[0] = page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.prefs.onboarded = True
    app.prefs.lang = lang
    m.set_lang(lang or "en")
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
    app.streaming = False
    app.plugins = m.PluginManager(app.store)
    return app


def test_t_translation_and_digits():
    m.set_lang("fa")
    assert m._t("Cancel") == "لغو"
    assert m._t("Version {v}", v="1.12.0") == "نسخه ۱.۱۲.۰"
    assert m._t("{n} selected", n=3) == "۳ انتخاب‌شده"
    assert m._t("not-in-dict {x}", x=1) == "not-in-dict ۱"  # digits still fa
    m.set_lang("en")
    assert m._t("Cancel") == "Cancel"
    assert m._t("Version {v}", v="1.12.0") == "Version 1.12.0"


def test_fa_jalali_dates():
    m.set_lang("fa")
    out = m.rel_time(time.time() - 3 * 3600)
    assert "۳ ساعت" in out
    # 2026-12-23 → 2 Dey 1405
    ts = time.mktime((2026, 12, 23, 10, 0, 0, 0, 0, 0))
    day = m.fmt_day_label(ts)
    assert "دی" in day and "۱۴۰۵" in day
    when = m.fmt_when(time.mktime((2026, 12, 21, 9, 30, 0, 0, 0, 0)))
    assert "دوشنبه" in when  # 2026-12-21 is a Monday
    m.set_lang("en")
    assert m.rel_time(time.time() - 3 * 3600) == "3h"
    assert "Dec" in m.fmt_day_label(ts)


def test_prefs_lang_persisted():
    p = m.Prefs.from_dict({"lang": "fa", "api_key": "gsk_x"})
    assert p.lang == "fa"
    p2 = m.Prefs.from_dict({})
    assert p2.lang == ""


def test_language_picker_shown_first_run():
    page = FakePage()
    app = make_app(page, lang="")
    app._render()
    # with no language chosen, the picker — NOT onboarding — is on screen
    text = m.ft.Text if False else None
    assert page.controls, "page empty"
    assert any("فارسی" in (getattr(c, "value", "") or "")
               for c in _walk_texts(page.controls[0]))
    assert any("English" in (getattr(c, "value", "") or "")
               for c in _walk_texts(page.controls[0]))


def _walk_texts(c, out=None, depth=0):
    if out is None:
        out = []
    if depth > 12 or c is None or not hasattr(c, "__class__"):
        return out
    if isinstance(c, ft.Text):
        out.append(c)
    for ch in (getattr(c, "controls", None) or []):
        _walk_texts(ch, out, depth + 1)
    inner = getattr(c, "content", None)
    if inner is not None and hasattr(inner, "__class__"):
        _walk_texts(inner, out, depth + 1)
    return out


def test_set_language_applies_rtl_and_rebuilds():
    page = FakePage()
    app = make_app(page, lang="en")
    app.set_language("fa")
    assert app.prefs.lang == "fa"
    assert m.cur_lang() == "fa"
    assert page.rtl is True           # full RTL mirroring active
    # persisted
    reloaded = m.Store()
    reloaded.prefs = reloaded.load_prefs()
    assert reloaded.prefs.lang == "fa"
    # and back to en
    app.set_language("en")
    assert page.rtl is False
    assert reloaded.load_prefs().lang == "en"


def test_fa_theme_uses_vazirmatn():
    page = FakePage()
    app = make_app(page, lang="fa")
    app.apply_theme()
    assert page.theme.font_family == "Vazirmatn"
    m.set_lang("en")
    app.apply_theme()
    assert page.theme.font_family is None


def test_vazirmatn_assets_exist():
    for w in ("Regular", "Bold"):
        f = Path(APP).parent / "assets" / "fonts" / f"Vazirmatn-{w}.ttf"
        assert f.exists() and f.stat().st_size > 50000, f"missing {w}"


def test_language_switch_with_open_chat_v1122():
    """v1.12.2 regression: switching language with a chat open crashed
    ('TakApp' has no attribute 'streaming' in apply_theme)."""
    page = FakePage()
    app = make_app(page)
    chat = m.Chat(id="c1", title="t", created=1.0, updated=1.0, messages=[])
    app.store.save_chat(chat)
    cs = m.ChatScreen(app, chat)
    app.chat_screen = cs          # open chat → old code hit self.streaming
    app.set_language("fa")
    assert app.page.rtl is True
    app.set_language("en")
    assert app.page.rtl is False


def test_jump_badge_no_size_kwarg_v1122():
    """v1.12.2 regression: ft.Badge(size=9) raised TypeError — the size
    belongs on the label Text."""
    page = FakePage()
    app = make_app(page)
    chat = m.Chat(id="c1", title="t", created=1.0, updated=1.0, messages=[])
    app.store.save_chat(chat)
    cs = m.ChatScreen(app, chat)
    cs._new_while_away = 3
    cs._sync_jump_badge()         # must not raise; builds a Badge
    assert cs.jump_btn.badge is not None
    cs._new_while_away = 0
    cs._sync_jump_badge()
    assert cs.jump_btn.badge is None
