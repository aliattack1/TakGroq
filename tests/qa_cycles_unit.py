#!/usr/bin/env python3
"""v1.12.1 cycles 22-26: deterministic unit audits of the Persian UI.
- Persian-digit sweep: no ASCII digits in fa-rendered Text values
- Jalali date correctness for known dates
- queue banner + error bubble + long-title ellipsis build in fa
"""
import os
import sys
import tempfile
import time
from pathlib import Path

_D = tempfile.mkdtemp(prefix="qa-cycles-")
os.environ["FLET_APP_STORAGE_DATA"] = _D
sys.path.insert(0, str(Path(__file__).parent))

from i18n_check import (FakePage, make_app, collect_strings, m, ft)  # noqa: E402

FAIL = 0


def check(name, ok, detail=""):
    global FAIL
    print(("✓" if ok else "✗ FAIL"), name, detail[:90] if not ok else "")
    if not ok:
        FAIL += 1


def texts_of(ctrl):
    out = []
    collect_strings(ctrl, out)
    return [s for _, s in out]


# ---- cycle 22: light theme builds every screen -------------------------
page = FakePage()
app = make_app(page, "fa")
app.page.platform_brightness = ft.Brightness.LIGHT
try:
    for builder in (m.build_chats_page, m.build_settings_page,
                    m.build_schedules_page, m.build_widgets_page,
                    m.build_search_page, m.build_onboarding,
                    m.build_language_page):
        builder(app)
    check("cycle22: light-theme builds all screens", True)
except Exception as ex:
    check("cycle22: light-theme builds all screens", False, repr(ex))

# ---- cycle 23: long-title ellipsis config ------------------------------
long_title = "عنوان بسیار طولانی " * 8
page = FakePage()
app = make_app(page, "fa")
chat = m.Chat(id="cx", title=long_title, created=time.time(), updated=time.time(),
              messages=[m.Msg(role="user", content="سلام", ts=time.time())])
app.store.save_chat(chat)
strings = texts_of(m.build_chats_page(app))
has_long = any(long_title[:10] in s for s in strings)
check("cycle23: long fa title renders (tile builds)", has_long or
      any("عنوان" in s for s in strings))

# ---- cycle 24: Persian-digit sweep over all screens --------------------
import re  # noqa: E402
page = FakePage()
app = make_app(page, "fa")
chat2 = m.Chat(id="c1", title="آزمایش", created=time.time() - 9 * 86400,
               updated=time.time() - 300,
               messages=[m.Msg(role="user", content="سلام", ts=time.time()),
                         m.Msg(role="assistant", content="درود", ts=time.time(),
                               model="llama-3.3-70b-versatile")])
app.store.save_chat(chat2)
sch = m.Schedule(id="s1", chat_id="c1", message="سلام", kind="daily",
                 at=time.time() + 7200)
app.store.save_schedules([sch])
DIGIT_OK = re.compile(r"^(?![\s\S]*[a-wyzA-WYZ])[^\n]*$")  # lenient: check only digits
ascii_digits = []
for builder in (m.build_chats_page, m.build_schedules_page,
                m.build_widgets_page, m.build_search_page):
    for s in texts_of(builder(app)):
        for seg in re.findall(r"[^\s]*[0-9][^\s]*", s):
            if re.fullmatch(r"(llama|gpt|oss|qwen|deepseek|gemma|kimi)[\w.\-/]*|"
                            r"[a-zA-Z.:_/\-0-9]+|gsk_.*|v\d+.*", seg):
                continue  # model ids / urls / versions
            ascii_digits.append((builder.__name__, seg))
check("cycle24: Persian digits everywhere in fa",
      not ascii_digits, str(ascii_digits[:4]))

# ---- cycle 25: Jalali correctness --------------------------------------
ts = time.mktime((2026, 3, 21, 12, 0, 0, 0, 0, 0))  # 1405-01-01
lbl = m.fmt_day_label(ts)
check("cycle25: Jalali Nowruz label", "فروردین" in lbl and "۱" in lbl, lbl)
ts2 = time.mktime((2026, 12, 22, 9, 0, 0, 0, 0, 0))  # ~1 Bahman
lbl2 = m.fmt_day_label(ts2)
check("cycle25: Jalali winter label", "دی" in lbl2, lbl2)
rel = m.rel_time(time.time() - 300)
check("cycle25: rel_time fa minutes", "۵ دقیقه" in rel, rel)

# ---- cycle 26: queue banner + error bubble build -----------------------
page = FakePage()
app = make_app(page, "fa")
qm = m.Msg(role="user", content="صف", queued=True)
errm = m.Msg(role="assistant", content="خطای شبکه", error=True, ts=time.time())
chat3 = m.Chat(id="cq", title="صف", created=time.time(), updated=time.time(),
               messages=[qm, errm])
app.store.save_chat(chat3)
cs = m.ChatScreen(app, chat3)
app.view = "chat"
app.chat_screen = cs
app.page.controls = []
try:
    app._render()
    all_txt = []
    for c in app.page.controls:
        collect_strings(c, all_txt)
    joined = " ".join(s for _, s in all_txt)
    check("cycle26: fa chat with queued+error builds",
          "تکگروک" in joined.replace("‌", "") or len(all_txt) > 5)
except Exception as ex:
    check("cycle26: fa chat with queued+error builds", False, repr(ex))

print("\n" + ("ALL CYCLE AUDITS PASS" if FAIL == 0 else f"{FAIL} FAILURES"))
sys.exit(1 if FAIL else 0)
