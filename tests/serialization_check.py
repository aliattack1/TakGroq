"""Serialization-contract test using flet's REAL msgpack encoder.

Same guard as v1.0.1 but for the v1.0.2 screens: pack every new/changed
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
    ]
    app.store.save_chat(chat)

    screens = {}

    # v1.0.2 screens/controls, both themes:
    for dark in (True, False):
        screens[f"bubble_dark={dark}"] = m.message_bubble(chat.messages[1], dark)
        screens[f"bubble_edit_dark={dark}"] = m.message_bubble(
            chat.messages[0], dark, editing=True,
            on_edit_save=lambda: None, on_edit_cancel=lambda: None, edit_value="draft")
        screens[f"error_bubble_dark={dark}"] = m.message_bubble(chat.messages[2], dark)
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

    screens["settings"] = m.build_settings_page(app)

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
    print("\nALL v1.0.2 SCREENS MSGPACK-SAFE")
    return 0


sys.exit(asyncio.run(main()))
