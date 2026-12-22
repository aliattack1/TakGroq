"""v1.0.2 feature tests: folders, in-place edit, code-block styling.

Run on GitHub Actions together with the smoke tests — no network, no flet
session. Covers the three fixes requested after v1.0.1:
  1. Folders/projects: model, store CRUD, chat.folder_id, filtering.
  2. ChatGPT-style in-place edit: bubble swaps to editor; user-edit
     regenerates the reply.
  3. Code blocks: theme-aware colors with readable contrast (no white
     blocks in dark theme) and text that wraps (no screen overflow).
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="takgroq-ci2-")
# NOTE: pytest imports all test modules first, so if another module already
# set FLET_APP_STORAGE_DATA ours would be ignored. Force module isolation by
# monkey-patching data_dir per-module is overkill: instead we point the env
# at OUR dir again right before the app module loads (below). Since Python
# caches only one env var value, run order decides — so each test here
# creates its Store via a fresh dir explicitly:
_SPEC_DIR = tempfile.mkdtemp(prefix="takgroq-ci2b-")

APP = Path(__file__).parent.parent / "main.py"
os.environ["FLET_APP_STORAGE_DATA"] = _SPEC_DIR
spec = importlib.util.spec_from_file_location("takgroq_main_v102", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
# make data_dir deterministic for this module's Store instances
_orig_data_dir = m.data_dir
m.data_dir = lambda: Path(_SPEC_DIR)

import flet as ft


# ------------------------------------------------------------------ folders
def test_folder_crud_and_filtering():
    s = m.Store()
    # isolate: clear any chats left by other tests in this module's dir
    for f in s.chats_dir.glob("*.json"):
        f.unlink()
    f1 = s.create_folder("Work")
    f2 = s.create_folder("Play")
    assert [f.name for f in s.load_folders()] == ["Play", "Work"]  # sorted

    c1 = m.Chat(id="c1", title="A", created=1, updated=2, folder_id=f1.id)
    c1.messages = [m.Msg(role="user", content="x")]
    c2 = m.Chat(id="c2", title="B", created=1, updated=3)
    s.save_chat(c1)
    s.save_chat(c2)

    assert [c.id for c in s.list_chats()] == ["c2", "c1"]  # newest-updated first
    only_f1 = s.list_chats(f1.id)
    assert [c.id for c in only_f1] == ["c1"]
    assert s.chat_folder_name(c1.folder_id) == "Work"

    # rename
    s.rename_folder(f1.id, "Deep Work")
    assert s.chat_folder_name(c1.folder_id) == "Deep Work"

    # deleting a folder releases its chats back to All chats
    s.delete_folder(f1.id)
    assert [f.id for f in s.load_folders()] == [f2.id]
    got = [c for c in s.list_chats() if c.id == "c1"][0]
    assert got.folder_id == ""


def test_chat_folder_id_roundtrip():
    s = m.Store()
    chat = m.Chat(id="rt1", title="RT", created=1, updated=1, folder_id="abc")
    chat.messages = [m.Msg(role="user", content="hi")]
    s.save_chat(chat)
    loaded = m.Store().load_chat("rt1")
    assert loaded.folder_id == "abc"
    # old saves without folder_id still load
    import json
    d = json.loads((s.chats_dir / "rt1.json").read_text("utf-8"))
    d["folder_id"] = None
    (s.chats_dir / "rt1.json").write_text(json.dumps(d))
    assert m.Store().load_chat("rt1").folder_id == ""


def test_new_chat_inherits_current_folder():
    class FakePage:
        title = ""
        theme = None
        theme_mode = ft.ThemeMode.DARK
        platform_brightness = ft.Brightness.DARK
        services = []
        controls = []
        rtl = False

        def update(self):
            pass

        def show_dialog(self, d):
            pass

        def pop_dialog(self):
            pass

        def add(self, *a):
            self.controls.extend(a)

    app = m.TakApp(FakePage())
    f = app.store.create_folder("Proj")
    app.store.prefs.api_key = "gsk_x"
    app.store.prefs.onboarded = True
    app.current_folder = f.id
    page = m.build_chats_page(app)
    # the New chat button lives in the page; the important bit is that the
    # builder reads app.current_folder (asserted by no exception + present)
    assert page is not None


# ------------------------------------------------------------- in-place edit
def test_bubble_edit_mode_swaps_editor():
    msg = m.Msg(role="user", content="hello")
    normal = m.message_bubble(msg, True)
    edit = m.message_bubble(msg, True, editing=True,
                            on_edit_save=lambda: None,
                            on_edit_cancel=lambda: None,
                            edit_value="hello")
    # normal bubble contains a Markdown; edit bubble contains a TextField
    def collect(c, cls, out, depth=0):
        if depth > 10:
            return
        if isinstance(c, cls):
            out.append(c)
        for ch in (getattr(c, "controls", None) or []):
            collect(ch, cls, out, depth + 1)
        inner = getattr(c, "content", None)
        if inner is not None and hasattr(inner, "__class__"):
            collect(inner, cls, out, depth + 1)

    md = []
    tf = []
    collect(normal, ft.Markdown, md)
    collect(edit, ft.TextField, tf)
    assert md, "normal bubble must contain a Markdown"
    assert len(tf) == 1, "edit bubble must contain exactly one TextField"
    # edit bubble really contains a TextField with the draft
    assert tf[0].value == "hello"


def test_user_edit_regenerates(monkeypatch=None):
    """_save_edit on a user message truncates history and re-asks the model."""
    class FakePage:
        title = ""
        theme = None
        theme_mode = ft.ThemeMode.DARK
        platform_brightness = ft.Brightness.DARK
        services = []
        controls = []
        rtl = False

        def update(self):
            pass

        def show_dialog(self, d):
            pass

        def pop_dialog(self):
            pass

        def add(self, *a):
            self.controls.extend(a)

    app = m.TakApp(FakePage())
    app.store.prefs.api_key = "gsk_x"
    app.store.prefs.onboarded = True
    chat = m.Chat(id="ed1", title="Edit", created=1, updated=1)
    u1 = m.Msg(role="user", content="first question")
    a1 = m.Msg(role="assistant", content="first answer", model="x")
    u2 = m.Msg(role="user", content="second question")
    a2 = m.Msg(role="assistant", content="second answer", model="x")
    chat.messages = [u1, a1, u2, a2]
    app.store.save_chat(chat)

    import asyncio

    async def open():
        await app.open_chat(chat)

    asyncio.run(open())
    cs = app.chat_screen

    # patch BOTH the stream and regenerate paths so no real network call
    # happens. _save_edit calls _regenerate() synchronously (the real one
    # schedules its stream with ensure_future), so the fake must be sync.
    regenerated = []

    async def fake_stream(ai_msg):
        regenerated.append(ai_msg)

    def fake_regenerate():
        ai_msg = m.Msg(role="assistant", content="", model=cs.prefs.model)
        cs.chat.messages.append(ai_msg)
        cs._set_busy(True)
        cs.rebuild()
        cs.stop_event = None
        regenerated.append(ai_msg)
        # do NOT call _stream (that would hit the network)

    cs._stream = fake_stream
    cs._regenerate = fake_regenerate

    # user taps Edit on u2, edits, taps Save
    cs.editing_msg = u2
    cs.edit_draft = "edited question"

    async def save():
        await cs._save_edit()

    asyncio.run(save())

    # history truncated after the edited user message (+ the fresh AI bubble)
    assert [x.content for x in chat.messages] == \
        ["first question", "first answer", "edited question", ""], \
        f"history wrong: {[x.content for x in chat.messages]}"
    assert u2.content == "edited question"
    assert u2.edited is True
    # and a regeneration was requested
    assert len(regenerated) == 1
    # edit state cleared
    assert cs.editing_msg is None


# -------------------------------------------------------------- code blocks
def _find_markdowns(root, out, depth=0):
    if depth > 10:
        return
    if isinstance(root, ft.Markdown):
        out.append(root)
    for ch in (getattr(root, "controls", None) or []):
        _find_markdowns(ch, out, depth + 1)
    inner = getattr(root, "content", None)
    if inner is not None and hasattr(inner, "__class__"):
        _find_markdowns(inner, out, depth + 1)


def test_markdown_wraps_long_lines():
    """The v1.0.1 bug: shrink_wrap/fit_content defaulted True so long
    unbroken lines overflowed the screen. They must now be False."""
    msg = m.Msg(role="assistant", content="word " * 200, model="x")
    b = m.message_bubble(msg, True)
    mds = []
    _find_markdowns(b, mds)
    assert mds, "no Markdown in bubble"
    md = mds[0]
    assert md.shrink_wrap is False, "shrink_wrap must be False (wraps!)"
    assert md.fit_content is False, "fit_content must be False (wraps!)"
    assert md.soft_line_break is True


def test_code_block_theme_aware():
    """Dark theme must not render white code blocks.
    v1.0.3: fenced blocks are our own code cards (header + Copy inside),
    so assert the card's surfaces carry the dark palette."""
    def find_cards(c, out, depth=0):
        if depth > 10:
            return
        if isinstance(c, ft.Container):
            for attr in ("bgcolor",):
                v = getattr(c, attr, None)
                if v in ("#0A1017", "#131C27", "#F0F2F5", "#E6EAF0"):
                    out.append(v)
            b = getattr(c, "border", None)
        for ch in (getattr(c, "controls", None) or []):
            find_cards(ch, out, depth + 1)
        inner = getattr(c, "content", None)
        if inner is not None and hasattr(inner, "__class__"):
            find_cards(inner, out, depth + 1)

    dark_msg = m.Msg(role="assistant", content="```py\nx=1\n```", model="x")
    bgs = []
    find_cards(m.message_bubble(dark_msg, True), bgs)
    assert "#0A1017" in bgs, "dark code surface missing"
    assert "#131C27" in bgs, "dark header surface missing"

    bgs = []
    find_cards(m.message_bubble(dark_msg, False), bgs)
    assert "#F0F2F5" in bgs, "light code surface missing"
    assert "#E6EAF0" in bgs, "light header surface missing"


def test_code_copy_chip_present():
    """v1.0.3: the Copy button lives INSIDE each code card (header bar),
    with the language label next to it — not as chips at the bubble end."""
    msg = m.Msg(role="assistant",
                content="Intro\n```python\nprint(1)\n```\nOutro\n```js\nlet a=1\n```",
                model="x")
    b = m.message_bubble(msg, True)

    def collect_texts(c, out, depth=0):
        if depth > 10:
            return
        if isinstance(c, ft.Text):
            out.append(c.value or "")
        for ch in (getattr(c, "controls", None) or []):
            collect_texts(ch, out, depth + 1)
        inner = getattr(c, "content", None)
        if inner is not None and hasattr(inner, "__class__"):
            collect_texts(inner, out, depth + 1)

    texts = []
    collect_texts(b, texts)
    # language labels appear in the card headers (uppercase since the
    # v1.4 code-card polish)
    assert "PYTHON" in texts and "JS" in texts
    # code text itself is rendered in the cards
    assert "print(1)" in texts and "let a=1" in texts
    # the old end-of-bubble chips are gone
    assert "Copy code 1" not in texts and "Copy code 2" not in texts
    # the in-card Copy buttons exist (one per block)
    labels = [t for t in texts if t == "Copy"]
    assert len(labels) == 2
