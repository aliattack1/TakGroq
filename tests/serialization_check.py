"""Serialization-contract test using flet's REAL msgpack encoder.

Same guard as v1.0.1 but for the v1.1.0 screens: pack every new/changed
control tree with the exact encoder the Android runtime uses. If any
property contains a set or other unserializable object, msgpack raises
TypeError — reproducing the on-device crash.
"""
import asyncio
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

_DIR = tempfile.mkdtemp(prefix="takgroq-ser-")
os.environ["FLET_APP_STORAGE_DATA"] = _DIR

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_ser_v102", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.data_dir = lambda: Path(_DIR)

import msgpack
import flet as ft
from flet.messaging.protocol import configure_encode_object_for_msgpack
from flet.controls.base_control import BaseControl

_encode = configure_encode_object_for_msgpack(BaseControl)


def pack(ctrl) -> None:
    msgpack.packb(ctrl, default=_encode)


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


async def main() -> int:
    page = FakePage()
    app = m.TakApp(page)
    app.store.prefs.api_key = "gsk_x"
    app.store.prefs.onboarded = True
    app.store.save_prefs()

    f1 = app.store.create_folder("Work")
    chat = m.Chat(id="ser1", title="Serialization test", created=1.0, updated=1.0,
                  folder_id=f1.id)
    chat.messages = [
        m.Msg(role="user", content="hi"),
        m.Msg(role="assistant",
              content="```python\nprint('long unbroken ' + 'x' * 300)\n```\n"
                      "wrap test " + "y" * 400, model=m.DEFAULT_MODEL),
        m.Msg(role="assistant", content="⚠️ boom", error=True),
        m.Msg(role="user", content="edited", edited=True),
        m.Msg(role="user", content="queued while streaming", queued=True),
    ]
    app.store.save_chat(chat)
    # give the usage tracker real-ish data so the settings card renders bars
    app.store.usage.record(
        m.DEFAULT_MODEL, prompt_tokens=120, completion_tokens=80,
        headers={"x-ratelimit-limit-requests": "30",
                 "x-ratelimit-remaining-requests": "25",
                 "x-ratelimit-reset-requests": "1m",
                 "x-ratelimit-limit-tokens": "7200",
                 "x-ratelimit-remaining-tokens": "5000",
                 "x-ratelimit-reset-tokens": "5m30s"})

    screens = {}

    # v1.1.0 screens/controls, both themes:
    for dark in (True, False):
        screens[f"bubble_dark={dark}"] = m.message_bubble(chat.messages[1], dark)
        screens[f"bubble_edit_dark={dark}"] = m.message_bubble(
            chat.messages[0], dark, editing=True,
            on_edit_save=lambda: None, on_edit_cancel=lambda: None, edit_value="draft")
        screens[f"error_bubble_dark={dark}"] = m.message_bubble(chat.messages[2], dark)
        screens[f"queued_bubble_dark={dark}"] = m.message_bubble(chat.messages[4], dark)
        screens[f"empty_state_dark={dark}"] = None  # filled below via ChatScreen

    await app.open_chat(chat)
    screens["chat.msgs_view"] = app.chat_screen.msgs_view
    screens["chat.jump_btn"] = app.chat_screen.jump_btn
    screens["chat.composer"] = app.chat_screen.composer

    app.view = "chats"
    screens["chats_page"] = m.build_chats_page(app)
    app.current_folder = f1.id
    screens["chats_page_filtered"] = m.build_chats_page(app)
    app.current_folder = ""

    # v1.1.0: queue banner row (as built in TakApp._render for a queued chat)
    nq = len([x for x in chat.messages if x.role == "user" and x.queued])
    queue_banner = ft.Container(
        visible=bool(nq),
        padding=ft.Padding.symmetric(vertical=4, horizontal=12),
        bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
        content=ft.Row([
            ft.Icon(ft.Icons.HOURGLASS_TOP, size=14),
            ft.Text(f"{nq} message{'s' if nq != 1 else ''} queued", size=12, expand=True),
            ft.TextButton(content=ft.Text("Clear", size=12)),
        ], spacing=6),
    )
    screens["queue_banner"] = queue_banner

    # v1.2.0: schedule CRUD + schedules page
    sch = m.Schedule(id="ser-sch", chat_id=chat.id, message="daily digest",
                     kind="daily", at=1_800_000_000, interval=2)
    app.store.upsert_schedule(sch)
    screens["schedules_page"] = m.build_schedules_page(app)
    screens["schedules_empty"] = None  # empty state covered by page build

    screens["settings"] = m.build_settings_page(app)

    # v1.10: widgets dashboard (empty + populated)
    app.open_widgets()
    screens["widgets_empty"] = m.build_widgets_page(app)
    wchat = m.Chat(id="wser", title="Widget chat", created=1.0, updated=2.0)
    wchat.messages = [m.Msg(role="user", content="hi"),
                      m.Msg(role="user", content="waiting", queued=True)]
    app.store.save_chat(wchat)
    app.store.upsert_schedule(m.Schedule(
        id="wsch", chat_id="wser", message="daily hello", kind="daily",
        at=1_800_000_000))
    screens["widgets_full"] = m.build_widgets_page(app)
    app.view = "chats"

    # v1.9: plugin studio page (form + code modes)
    app.plugins.load_external()
    app.open_studio()
    screens["studio_form"] = m.build_studio_page(app)
    app.studio_def = {
        "studio": 1, "id": "", "name": "Ser pack", "icon": "STAR",
        "description": "serialization walk", "enabled": True,
        "tools": [
            {"name": "calc", "description": "C", "kind": "formula",
             "params": [{"name": "value", "type": "number",
                         "description": "", "required": True}],
             "expr": "value * 2", "output": "{{result}}",
             "method": "GET", "url": "", "body": "", "extract": "",
             "options": [], "text": ""},
            {"name": "pick", "description": "P", "kind": "choice",
             "params": [], "options": ["A", "B"], "output": "",
             "expr": "", "method": "GET", "url": "", "body": "",
             "extract": "", "text": ""},
        ],
    }
    screens["studio_form_kinds"] = m.build_studio_page(app)
    app.studio_mode = "code"
    app.studio_code = ("class _T(Tool):\n    name = 'ping'\n"
                       "    description = 'pong'\n    params = ()\n"
                       "    def run(self, ctx, **kw):\n"
                       "        return ToolResult.text('pong')\n\n"
                       "PLUGIN = None\n")
    screens["studio_code"] = m.build_studio_page(app)
    app.view = "chats"

    # v1.3.0 surfaces
    # bubble with ALL new params (speaker button, code prefs, font size)
    for dark in (True, False):
        screens[f"bubble_v13_dark={dark}"] = m.message_bubble(
            chat.messages[1], dark, show_speak=True, on_speak=lambda msg: None,
            on_template=lambda msg: None, on_retry_edit=lambda msg: None,
            line_numbers=True, wrap_code=False, font_px=17)
    # code card in both modes
    screens["code_card_ln"] = m._code_card("py", "a\nb\nc", True,
                                           line_numbers=True, wrap=True)
    screens["code_card_scroll"] = m._code_card("py", "a\nb\nc", True,
                                               line_numbers=False, wrap=False)
    # search results page (with a hit and without)
    app.search_query = "long"
    screens["search_page_hit"] = m.build_search_page(app)
    app.search_query = "zzznothing"
    screens["search_page_empty"] = m.build_search_page(app)
    app.search_query = ""
    # chats page with an active multi-selection (bulk bar + starred tiles)
    app.chat_selection.add(chat.id)
    screens["chats_page_selection"] = m.build_chats_page(app)
    app.chat_selection.clear()
    # schedules page with an expired one + weekly weekday label
    exp = m.Schedule(id="ser-exp", chat_id=chat.id, message="too late",
                     kind="once", at=1, expired=True)
    app.store.upsert_schedule(exp)
    wk = m.Schedule(id="ser-wk", chat_id=chat.id, message="weekly",
                    kind="weekly", at=m.time.time() + 700000, weekday=3)
    app.store.upsert_schedule(wk)
    screens["schedules_page_v13"] = m.build_schedules_page(app)
    # chat view with find bar + schedule strip via _render
    app.view = "chat"
    app.chat_screen.find_query = "wrap"
    app.chat_screen.find_pos = 0
    app.page.controls = []
    try:
        app._render()
        screens["chat_view_find_strip"] = app.page.controls[0] if app.page.controls else None
    finally:
        app.chat_screen.find_query = ""
        app.view = "chats"

    failures = []
    for name, ctrl in screens.items():
        if ctrl is None:
            continue
        try:
            pack(ctrl)
            print(f"PASS  {name}")
        except TypeError as e:
            failures.append((name, str(e)))
            print(f"FAIL  {name}: {e}")

    if failures:
        print(f"\n{len(failures)} screens CRASH the msgpack packer")
        return 1
    print("\nALL SCREENS MSGPACK-SAFE (v1.0–v1.3)")
    return 0


sys.exit(asyncio.run(main()))
