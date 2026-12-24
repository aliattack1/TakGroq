"""v1.12 i18n completeness check: with lang=fa, build EVERY screen and
assert no untranslated English UI strings remain. Prints the missed
strings so the FA dictionary can be extended."""
import asyncio
import importlib.util
import os
import sys
import tempfile
import time
from pathlib import Path

_DIR = tempfile.mkdtemp(prefix="takgroq-i18n-")
os.environ["FLET_APP_STORAGE_DATA"] = _DIR

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_i18n", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.data_dir = lambda: Path(_DIR)

import flet as ft


class FakeServiceList(list):
    def call(self, *a, **kw):
        return None


class FakePage:
    def __init__(self):
        self.services = FakeServiceList()
        self.title = ""
        self.theme = None
        self.theme_mode = ft.ThemeMode.DARK
        self.platform_brightness = ft.Brightness.DARK
        self.controls = []
        self.rtl = False
        self.width = 412
        self.height = 915
        self.fonts = {}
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

    def open(self, c):
        pass

    def run_task(self, fn, *a):
        pass


def make_app(page, lang="fa"):
    app = object.__new__(m.TakApp)
    app.page = page
    m._PAGE_REF[0] = page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.prefs.onboarded = True
    app.prefs.lang = lang
    m.set_lang(lang)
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
    app.quick_focus = False
    app.studio_def = None
    app.studio_mode = "form"
    app.studio_code = ""
    app.studio_pid = None
    app._widget_last = 0.0
    app.plugins = m.PluginManager(app.store)
    _regs = ["WorkspacePlugin", "WebPlugin", "GitHubPlugin", "GmailPlugin",
             "DevicePlugin", "TimePlugin", "MathPlugin", "TextPlugin",
             "RandomPlugin", "PasswordsPlugin", "ColorPlugin", "NotesPlugin",
             "TodosPlugin", "RemindersPlugin", "WeatherPlugin", "NewsPlugin",
             "WikipediaPlugin", "DictionaryPlugin", "TranslatePlugin",
             "CurrencyPlugin", "CryptoPlugin", "QrPlugin", "GeoPlugin",
             "HttpPlugin", "ShortenPlugin", "CalendarsPlugin", "EventsPlugin",
             "HabitsPlugin", "ExpensesPlugin", "SubscriptionsPlugin",
             "FlashcardsPlugin", "CountryPlugin", "BooksPlugin",
             "RecipesPlugin", "HolidaysPlugin", "NumbersPlugin", "GpaPlugin",
             "RegexPlugin", "HashesPlugin", "SubnetPlugin", "NetworkPlugin",
             "RssPlugin", "LoremPlugin", "DiffPlugin", "AnalysisPlugin",
             "FinancePlugin", "ShoppingPlugin", "HealthPlugin",
             "ChatsearchPlugin", "FunPlugin", "MusicPlugin", "SunmoonPlugin",
             "PrayersPlugin", "WorldPlugin", "BookmarksPlugin"]
    for _n in _regs:
        try:
            app.plugins.register(getattr(m, _n)())
        except Exception:
            pass
    try:
        app.plugins.load_external()
    except Exception:
        pass
    return app


# words allowed to stay Latin (technical tokens, brand names, model ids)
WHITELIST_EXACT = {
    # language picker shows both languages by design
    "Choose language", "English", "Continue in English",
    "{value}", "gsk_…",
    # widget preview stat tokens — same as the native Android widgets
    "MODEL", "CHATS", "PLUGINS ON", "WAITING", "NEXT RUN", "LIMITS",
}
WHITELIST_WORDS = {
    "takgroq", "groq", "gsk", "api", "tts", "uuid", "http", "https", "www",
    "myket", "ir", "com", "console", "json", "markdown", "python", "plugin",
    "en", "fa", "get", "post", "put", "delete", "llama", "gpt", "oss", "qwen",
    "deepseek", "gemma", "kimi", "moonshotai", "versatile", "instant",
    "instruct", "distill", "it", "b", "mb", "kb", "id", "url", "uri", "ip",
    "app", "android", "ok", "todo", "plugin", "studio", "system", "text",
    "workspace", "github", "gmail", "qr", "rss", "n", "y", "x", "v", "e",
    "test", "k", "orpheus", "tt",
    "hex", "rgb", "hsl", "wcag", "coingecko", "ecb", "openstreetmap",
    "mymemory", "uuid", "md5", "sha1", "sha256", "sha512", "ipv4", "cidr",
    "iana", "rss", "atom", "base64", "png", "qr", "tcp", "dns", "bmi",
    "itunes", "lorem", "ipsum", "theal", "nager", "date", "mealdb",
    "google", "account", "security", "step", "verification", "app",
    "passwords", "open", "library",
    "md", "mifflin", "st", "jeor", "news", "aladhan", "themealdb",
    "is", "gd", "ipv", "base", "ls", "sha", "broadcast",
}
WORD = __import__("re").compile(r"[A-Za-z]{2,}")


def collect_strings(c, out, depth=0):
    if depth > 14 or c is None or not hasattr(c, "__class__"):
        return
    if isinstance(c, ft.Text):
        if c.value:
            out.append(("Text", str(c.value)))
    for attr in ("label", "hint_text", "helper_text", "tooltip", "message"):
        v = getattr(c, attr, None)
        if isinstance(v, str) and v.strip():
            out.append((attr, v))
    if isinstance(c, ft.Text) and isinstance(getattr(c, "value", None), str):
        pass
    for ch in (getattr(c, "controls", None) or []):
        collect_strings(ch, out, depth + 1)
    for attr in ("content", "title", "subtitle", "leading", "trailing"):
        inner = getattr(c, attr, None)
        if inner is not None and hasattr(inner, "__class__"):
            collect_strings(inner, out, depth + 1)
    for attr in ("segments", "actions", "items", "options"):
        lst = getattr(c, attr, None)
        if isinstance(lst, (list, tuple)):
            for ch in lst:
                collect_strings(ch, out, depth + 1)
    badge = getattr(c, "badge", None)
    if badge is not None and hasattr(badge, "__class__"):
        collect_strings(badge, out, depth + 1)


def english_leftovers(strings):
    bad = []
    for kind, s in strings:
        if s.strip() in WHITELIST_EXACT:
            continue
        if s.strip() in {d for _, d in m.FALLBACK_MODELS}:
            continue
        for w in WORD.findall(s):
            wl = w.lower()
            if wl in WHITELIST_WORDS:
                continue
            bad.append((kind, s.strip()[:90], w))
            break
    return bad


def build_all(lang):
    page = FakePage()
    app = make_app(page, lang)
    results = {}
    # seed data: one chat with a reply, one folder, one schedule, one template
    chat = m.Chat(id="c1", title="آزمایش", created=time.time() - 3600,
                  updated=time.time() - 60,
                  messages=[m.Msg(role="user", content="سلام", ts=time.time() - 3600),
                            m.Msg(role="assistant", content="درود", ts=time.time() - 60,
                                  model="llama-3.3-70b-versatile")])
    app.store.save_chat(chat)
    app.store.save_folders([m.Folder(id="f1", name="پوشه", created=time.time())])
    sch = m.Schedule(id="s1", chat_id="c1", message="سلام",
                     kind="daily", at=time.time() + 7200)
    app.store.save_schedules([sch])
    app.store.save_templates([m.Template(id="t1", text="پرامپت")])
    app.current_chat_id = "c1"

    def _chat_root():
        cs = m.ChatScreen(app, chat)
        app.chat_screen = cs
        app.view = "chat"
        app.page.controls = []
        try:
            app._render()
        finally:
            app.view = "chats"
        root = app.page.controls[0] if app.page.controls else None
        app.page.controls = []
        return root

    builders = {
        "language": lambda: m.build_language_page(app),
        "onboarding": lambda: m.build_onboarding(app),
        "chats": lambda: m.build_chats_page(app),
        "search": lambda: m.build_search_page(app),
        "schedules": lambda: m.build_schedules_page(app),
        "settings": lambda: m.build_settings_page(app),
        "widgets": lambda: m.build_widgets_page(app),
        "chat": _chat_root,
    }
    for name, fn in builders.items():
        strings = []
        try:
            ctrl = fn()
            collect_strings(ctrl, strings)
            for d in page._dialogs:
                collect_strings(d, strings)
            results[name] = strings
        except Exception as ex:
            results[name] = [("ERROR", f"{type(ex).__name__}: {ex}")]
    return results


def build_all_empty(lang):
    """Same screens but with an EMPTY store: exercises every empty state."""
    page = FakePage()
    app = make_app(page, lang)
    results = {}
    chat = m.Chat(id="c1", title="آزمایش", created=time.time() - 3600,
                  updated=time.time() - 60, messages=[])
    app.store.save_chat(chat)
    builders = {
        "chats-empty": lambda: m.build_chats_page(app),
        "schedules-empty": lambda: m.build_schedules_page(app),
        "search-empty": lambda: m.build_search_page(app),
        "widgets-empty": lambda: m.build_widgets_page(app),
    }
    for name, fn in builders.items():
        strings = []
        try:
            ctrl = fn()
            collect_strings(ctrl, strings)
            results[name] = strings
        except Exception as ex:
            results[name] = [("ERROR", f"{type(ex).__name__}: {ex}")]
    return results


def main():
    fa = build_all("fa")
    fa.update(build_all_empty("fa"))
    total_bad = 0
    for name, strings in fa.items():
        errs = [s for k, s in strings if k == "ERROR"]
        if errs:
            print(f"[{name}] BUILD ERROR: {errs[0][:120]}")
            total_bad += 100
            continue
        bad = english_leftovers(strings)
        if bad:
            print(f"\n[{name}] {len(bad)} untranslated:")
            for kind, s, w in bad[:25]:
                print(f"   ({kind}) {s}")
            total_bad += len(bad)
    # sanity: en still builds and has no crash
    en = build_all("en")
    for name, strings in en.items():
        errs = [s for k, s in strings if k == "ERROR"]
        if errs:
            print(f"[en {name}] BUILD ERROR: {errs[0][:120]}")
            total_bad += 100
    if total_bad:
        print(f"\nTOTAL ISSUES: {total_bad}")
        sys.exit(1)
    print("ALL SCREENS FULLY PERSIAN (no English leftovers) + en builds OK")


if __name__ == "__main__":
    main()
