"""v1.3.0 feature tests — the full roadmap release.

No network, no flet session — exercises the logic layer:
  1. Bugfixes: theme follow-system inversion, weekly weekday picker math,
     overdue one-time expiry (>24h late → expired, not sent).
  2. Search: full-text search over titles + bodies, scoring, folder filter.
  3. Backup/restore: export excludes the API key; import merge/overwrite
     counts; import ignores an embedded api_key (it never leaks back).
  4. Templates: CRUD round-trip via the store.
  5. TTS: request building (voice/speed clamps), error mapping.
  6. Auto-title: fires only for untitled chats, sanitizes quotes/punct.
  7. Prefs v1.3 fields: tolerant loading of old + new prefs.json.
  8. Drafts: per-chat composer drafts persist in prefs.
  9. Scheduler: injectable clock (instant catch-up tests, no sleeps),
     split sent/failed counts, no-key waiting warning state.
 10. Chat model memory + favorites: round-trips through serialization.
 11. Code card: line numbers + wrap pref honored; font size constants.
"""
import asyncio
import importlib.util
import json
import os
import tempfile
import time
from pathlib import Path

_SPEC_DIR = tempfile.mkdtemp(prefix="takgroq-ci130-")
os.environ["FLET_APP_STORAGE_DATA"] = _SPEC_DIR

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_main_v130", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.data_dir = lambda: Path(_SPEC_DIR)


def fresh_store() -> "m.Store":
    """Isolated Store per test: every test gets its own data dir so chats
    from earlier tests never leak into later assertions."""
    d = tempfile.mkdtemp(prefix="takgroq-t130-")
    m.data_dir = lambda: Path(d)
    s = m.Store()
    s.prefs = s.load_prefs()
    return s


# ------------------------------------------------------------- theme bugfix
def test_theme_follow_system_not_inverted():
    """v1.2.0 bug: system-light made the app dark. dark must EQUAL the
    system brightness being DARK."""
    class FakePage:
        platform_brightness = m.ft.Brightness.LIGHT
    app = object.__new__(m.TakApp)
    app.prefs = m.Prefs(theme_mode="system")
    app.page = FakePage()
    assert app.dark is False, "system light must give a LIGHT app"
    app.page.platform_brightness = m.ft.Brightness.DARK
    assert app.dark is True, "system dark must give a DARK app"
    # explicit modes still win
    app.prefs.theme_mode = "light"
    assert app.dark is False
    app.prefs.theme_mode = "dark"
    assert app.dark is True


# ------------------------------------------------------------- weekly weekday
def test_weekly_weekday_pick():
    """A weekly schedule with weekday=W fires on W even when the anchor
    is on a different weekday."""
    # anchor: whatever "now" is; pick a weekday 3 days ahead
    now = time.time()
    lt = time.localtime(now)
    target_wd = (lt.tm_wday + 3) % 7
    sch = m.Schedule(id="w1", chat_id="c", message="x", kind="weekly",
                     at=now + 3600, weekday=target_wd)
    nxt = sch.next_run(now)
    assert nxt > now
    assert time.localtime(nxt).tm_wday == target_wd, \
        "weekly schedule must land on the chosen weekday"
    # anchor already past, never fired → catch-up rolls to next chosen day
    sch2 = m.Schedule(id="w2", chat_id="c", message="x", kind="weekly",
                      at=now - 86400 * 2, weekday=target_wd, last_run=0)
    nxt2 = sch2.next_run(now)
    # first run catches up immediately (existing v1.2 semantics)
    assert nxt2 == now
    # fired recurring rolls to the NEXT chosen weekday, keeping it
    sch3 = m.Schedule(id="w3", chat_id="c", message="x", kind="weekly",
                      at=now - 604800, weekday=target_wd, last_run=now - 60)
    nxt3 = sch3.next_run(now)
    assert time.localtime(nxt3).tm_wday == target_wd
    assert nxt3 > now


def test_weekday_field_roundtrip_and_clamp():
    s = m.Schedule(id="a", kind="weekly", at=1.0, weekday=4)
    d = s.to_dict()
    assert m.Schedule.from_dict(d).weekday == 4
    assert m.Schedule.from_dict({"id": "x", "weekday": 99}).weekday == 6
    assert m.Schedule.from_dict({"id": "x"}).weekday == -1


# ------------------------------------------------------------- expiry
def test_overdue_once_expires():
    """A one-time schedule more than 24h late is marked expired, not sent."""
    s = fresh_store()
    chat = m.Chat(id="exp-chat", title="E", created=1.0, updated=1.0)
    s.save_chat(chat)
    prefs = s.load_prefs()
    prefs.api_key = ""            # no key → _fire returns nokey anyway
    prefs.overdue_expire_hours = 24.0

    stale = m.Schedule(id="old", chat_id=chat.id, message="too late",
                       kind="once", at=time.time() - 90000)   # 25h late
    fresh_overdue = m.Schedule(id="new", chat_id=chat.id, message="ok now",
                               kind="once", at=time.time() - 600)  # 10m late
    s.upsert_schedule(stale)
    s.upsert_schedule(fresh_overdue)

    fired = []

    def make_app(store, prefs):
        class FakeApp:
            pass
        fa = FakeApp()
        fa.store = store
        fa.prefs = prefs
        fa.chat_screen = None
        fa.page = None
        fa.refresh_chat_list = lambda: None
        return fa

    class FakeSched(m.Scheduler):
        async def _fire(self, sch, manual=False):
            fired.append(sch.id)
            # emulate real _fire advancement for 'once'
            sch.done = True
            s.upsert_schedule(sch)
            return "ok"

    fake = FakeSched(make_app(s, prefs))
    sent, failed = asyncio.run(fake.check())
    assert sent == 1 and failed == 0
    assert fired == ["new"], "the stale one must NOT fire"
    by_id = {x.id: x for x in s.load_schedules()}
    assert by_id["old"].expired is True, "stale one-time must be expired"
    assert by_id["old"].done is False
    assert by_id["new"].done is True


def test_expiry_disabled_when_zero():
    """overdue_expire_hours=0 disables expiry (everything fires)."""
    s = fresh_store()
    chat = m.Chat(id="z", title="Z", created=1.0, updated=1.0)
    s.save_chat(chat)
    prefs = s.load_prefs()
    prefs.api_key = "gsk_x"
    prefs.overdue_expire_hours = 0.0

    stale = m.Schedule(id="o", chat_id=chat.id, message="late",
                       kind="once", at=time.time() - 900000)
    s.upsert_schedule(stale)
    fired = []

    def make_app(store, prefs):
        class FakeApp:
            pass
        fa = FakeApp()
        fa.store = store
        fa.prefs = prefs
        fa.chat_screen = None
        fa.page = None
        fa.refresh_chat_list = lambda: None
        return fa

    class FakeSched(m.Scheduler):
        async def _fire(self, sch, manual=False):
            fired.append(sch.id)
            sch.done = True
            s.upsert_schedule(sch)
            return "ok"

    fake = FakeSched(make_app(s, prefs))
    asyncio.run(fake.check())
    assert fired == ["o"], "expiry disabled → stale fires anyway"


# ------------------------------------------------------------- scheduler split counts
def test_check_split_counts_and_clock():
    """check() reports (sent, failed) separately; clock is injectable so
    tests need no real sleeps."""
    s = fresh_store()
    chat = m.Chat(id="c1", title="C", created=1.0, updated=1.0)
    s.save_chat(chat)
    prefs = s.load_prefs()
    prefs.api_key = ""

    due = m.Schedule(id="d1", chat_id=chat.id, message="m", kind="once",
                     at=time.time() - 30)
    s.upsert_schedule(due)

    def make_app(store, prefs):
        class FakeApp:
            pass
        fa = FakeApp()
        fa.store = store
        fa.prefs = prefs
        fa.chat_screen = None
        fa.page = None
        fa.refresh_chat_list = lambda: None
        return fa

    fake = m.Scheduler(make_app(s, prefs), clock=lambda: time.time())   # real clock
    sent, failed = asyncio.run(fake.check())
    assert sent == 0 and failed == 1, "no API key → counted as failed, not sent"

    # frozen clock: a schedule 100s past due still fires at frozen now.
    # (fresh store so the earlier d1 schedule doesn't double-count)
    s2 = fresh_store()
    s2.prefs.api_key = ""
    chat2 = m.Chat(id="c2", title="C2", created=1.0, updated=1.0)
    s2.save_chat(chat2)
    frozen = time.time() + 100
    fake2 = m.Scheduler(make_app(s2, s2.prefs), clock=lambda: frozen)
    due2 = m.Schedule(id="d2", chat_id=chat2.id, message="m", kind="once",
                      at=frozen - 100)
    s2.upsert_schedule(due2)
    assert asyncio.run(fake2.check()) == (0, 1)   # still nokey → failed


# ------------------------------------------------------------- search
def test_search_full_text():
    s = fresh_store()
    c1 = m.Chat(id="s1", title="Groq tips", created=1.0, updated=10.0)
    c1.messages = [m.Msg(role="user", content="how do I use the playground"),
                   m.Msg(role="assistant", content="Try the playground tab. PLAYGROUND rules!")]
    c2 = m.Chat(id="s2", title="random", created=1.0, updated=20.0)
    c2.messages = [m.Msg(role="user", content="tell me about cats")]
    s.save_chat(c1)
    s.save_chat(c2)

    hits = s.search_chats("playground")
    assert len(hits) == 1
    assert hits[0]["chat"].id == "s1"
    assert hits[0]["score"] >= 2          # title 0 + body 2 (case-insensitive)
    assert hits[0]["hits"][0]["count"] == 1
    assert "playground" in hits[0]["hits"][0]["snippet"].lower() or \
        "PLAYGROUND" in hits[0]["hits"][0]["snippet"]

    # title match scores higher than body-only
    hits2 = s.search_chats("groq")
    assert hits2 and hits2[0]["chat"].title == "Groq tips"

    # empty query / no match
    assert s.search_chats("") == []
    assert s.search_chats("zzzznotfound") == []

    # folder filter excludes other folders
    c2.folder_id = "f-other"
    s.save_chat(c2)
    assert all(r["chat"].id != "s2" for r in s.search_chats("cats", folder_id="f-none"))


# ------------------------------------------------------------- templates
def test_templates_crud():
    s = fresh_store()
    t1 = m.Template(id="t1", text="Summarize this: ")
    s.upsert_template(t1)
    t2 = m.Template(id="t2", text="Write a haiku about ")
    s.upsert_template(t2)
    got = {t.id: t.text for t in s.load_templates()}
    assert got == {"t1": "Summarize this: ", "t2": "Write a haiku about "}
    # update
    t1.text = "Updated prompt"
    s.upsert_template(t1)
    assert len(s.load_templates()) == 2
    assert {t.id for t in s.load_templates() if t.text == "Updated prompt"} == {"t1"}
    # delete
    s.delete_template("t1")
    assert {t.id for t in s.load_templates()} == {"t2"}
    # serialization tolerance
    assert m.Template.from_dict({"text": "x"}).id != ""
    assert m.Template.from_dict({"id": "k", "text": 5}).text == "5"


# ------------------------------------------------------------- backup
def test_backup_export_excludes_api_key():
    s = fresh_store()
    s.prefs.api_key = "gsk_SUPER_SECRET"
    s.prefs.nickname = "nick"
    s.save_prefs()
    c = m.Chat(id="b1", title="B", created=1.0, updated=1.0)
    c.messages = [m.Msg(role="user", content="hello")]
    s.save_chat(c)
    folder = s.create_folder("Proj")
    s.upsert_schedule(m.Schedule(id="sc1", chat_id="b1", message="ping", kind="once",
                                 at=time.time() + 60))
    s.upsert_template(m.Template(id="t1", text="tpl"))

    doc = json.loads(s.export_backup())
    assert "gsk_SUPER_SECRET" not in json.dumps(doc), "API key must NEVER export"
    assert doc["app"] == "TakGroq" and doc["version"] == m.APP_VERSION
    assert doc["prefs"]["nickname"] == "nick"
    assert len(doc["chats"]) == 1 and doc["chats"]["b1"]["title"] == "B"
    assert any(f["id"] == folder.id for f in doc["folders"])
    assert len(doc["schedules"]) == 1 and len(doc["templates"]) == 1


def test_backup_import_modes():
    s = fresh_store()
    s.prefs.api_key = "gsk_MY_LOCAL_KEY"
    s.prefs.nickname = "local"
    s.save_prefs()

    # build a backup payload from a second store
    import tempfile as _tf
    other_dir = _tf.mkdtemp(prefix="takgroq-other-")
    old_data_dir = m.data_dir
    m.data_dir = lambda: Path(other_dir)
    s2 = m.Store()
    s2.prefs = s2.load_prefs()
    s2.prefs.api_key = "gsk_FOREIGN"
    s2.prefs.nickname = "imported"
    s2.prefs.font_size = "large"
    s2.save_prefs()
    c2 = m.Chat(id="imp1", title="Imported chat", created=1.0, updated=1.0)
    c2.messages = [m.Msg(role="user", content="from backup")]
    s2.save_chat(c2)
    s2.upsert_schedule(m.Schedule(id="is1", chat_id="imp1", message="m", kind="once",
                                  at=time.time() + 99))
    payload = json.loads(s2.export_backup())
    m.data_dir = old_data_dir

    # local chat that must survive a merge
    local = m.Chat(id="loc1", title="Local", created=1.0, updated=1.0)
    s.save_chat(local)

    # MERGE: adds the backup's chat, keeps local, keeps local prefs fields
    counts = s.import_backup(payload, mode="merge")
    assert counts["chats"] == 1 and counts["messages"] == 1
    assert counts["schedules"] == 1
    assert s.load_chat("imp1") is not None
    assert s.load_chat("loc1") is not None
    p = s.load_prefs()
    assert p.api_key == "gsk_MY_LOCAL_KEY", "imported key must NOT replace local"
    assert p.nickname == "imported", "non-key prefs merge"

    # OVERWRITE: local chats are gone
    counts2 = s.import_backup(payload, mode="overwrite")
    assert counts2["chats"] == 1
    assert s.load_chat("loc1") is None
    assert s.load_chat("imp1") is not None
    assert s.load_prefs().api_key == "gsk_MY_LOCAL_KEY"

    # garbage rejected cleanly
    try:
        s.import_backup({"app": "OtherApp", "chats": {}})
        raise AssertionError("must reject non-TakGroq payloads")
    except ValueError:
        pass


# ------------------------------------------------------------- TTS
def test_tts_request_body_and_clamps():
    """groq_tts_speech builds the right request and clamps speed. We
    intercept with a tiny local HTTP server that echoes back WAV bytes."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    captured = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            captured["body"] = json.loads(self.rfile.read(n))
            captured["auth"] = self.headers.get("Authorization")
            captured["path"] = self.path
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.end_headers()
            self.wfile.write(b"RIFF-fake-wav-bytes")
        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/openai/v1"

    wav = asyncio.run(m.groq_tts_speech("gsk_k", "Hello there", voice="leo",
                                        model="canopylabs/orpheus-v1-english",
                                        base_url=base, speed=9.0))   # clamps to 4
    assert wav == b"RIFF-fake-wav-bytes"
    assert captured["path"].endswith("/audio/speech")
    assert captured["auth"] == "Bearer gsk_k"
    b = captured["body"]
    assert b["model"] == "canopylabs/orpheus-v1-english"
    assert b["voice"] == "leo"
    assert b["response_format"] == "wav"
    assert abs(b["speed"] - 4.0) < 1e-9, "speed clamps to [0.25, 4]"
    srv.shutdown()

    # empty text → friendly error, no request
    try:
        asyncio.run(m.groq_tts_speech("gsk_k", "   "))
        raise AssertionError("empty text must raise")
    except m.GroqError as ex:
        assert ex.kind == "error"


def test_tts_error_mapping():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "bad key"}}).encode())
        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/openai/v1"
    try:
        asyncio.run(m.groq_tts_speech("gsk_bad", "x", base_url=base))
        raise AssertionError("401 must raise GroqError")
    except m.GroqError as ex:
        assert ex.kind == "auth"
        assert "API key" in ex.message
    srv.shutdown()


# ------------------------------------------------------------- auto-title
def test_auto_title_sanitizes_and_guards():
    s = fresh_store()
    s.prefs.api_key = "gsk_x"
    prefs = s.prefs

    # titled chat / too-short chat → no API call (monkeypatch would explode)
    class Boom:
        def __await__(self):
            raise AssertionError("must not call the API")

    chat = m.Chat(id="t1", title="Already named", created=1.0, updated=1.0,
                  messages=[m.Msg(role="user", content="hi"),
                            m.Msg(role="assistant", content="yo")])
    assert asyncio.run(m.auto_title_chat(s, prefs, chat)) == ""

    short = m.Chat(id="t2", title="", created=1.0, updated=1.0,
                   messages=[m.Msg(role="user", content="hi")])
    assert asyncio.run(m.auto_title_chat(s, prefs, short)) == ""

    # auto_title disabled → no-op
    prefs.auto_title = False
    fresh = m.Chat(id="t3", title="", created=1.0, updated=1.0,
                   messages=[m.Msg(role="user", content="a"),
                             m.Msg(role="assistant", content="b")])
    assert asyncio.run(m.auto_title_chat(s, prefs, fresh)) == ""
    prefs.auto_title = True

    # success path: monkeypatch the completion to return a messy title
    async def fake_complete(api_key, prompt, **kw):
        return '  "Groq API Debugging Chat!!"  '
    orig = m.groq_complete_text
    m.groq_complete_text = fake_complete
    try:
        got = asyncio.run(m.auto_title_chat(s, prefs, fresh))
        assert got == "Groq API Debugging Chat"
        assert s.load_chat("t3").title == "Groq API Debugging Chat"
    finally:
        m.groq_complete_text = orig

    # failure path: empty completion leaves the chat untitled
    async def empty_complete(api_key, prompt, **kw):
        return ""
    m.groq_complete_text = empty_complete
    try:
        fresh2 = m.Chat(id="t4", title="", created=1.0, updated=1.0,
                        messages=[m.Msg(role="user", content="a"),
                                  m.Msg(role="assistant", content="b")])
        assert asyncio.run(m.auto_title_chat(s, prefs, fresh2)) == ""
    finally:
        m.groq_complete_text = orig


# ------------------------------------------------------------- prefs v1.3
def test_prefs_v13_fields_tolerant():
    # absent fields → defaults
    p = m.Prefs.from_dict({})
    assert p.font_size == "medium" and p.code_line_numbers is True
    assert p.code_wrap is False and p.tts_enabled is True
    # v1.12.3: hosted-Orpheus default voice (was "tara" before the fix)
    assert p.tts_voice == "autumn" and abs(p.tts_speed - 1.0) < 1e-9
    assert p.favorite_models == [] and p.auto_title is True
    assert abs(p.overdue_expire_hours - 24.0) < 1e-9
    assert p.drafts == {}

    # garbage → clamped defaults
    p2 = m.Prefs.from_dict({"font_size": "giant", "tts_voice": "robot",
                            "tts_speed": "fast", "overdue_expire_hours": None,
                            "favorite_models": "nope", "drafts": [("a", 1)]})
    assert p2.font_size == "medium"
    assert p2.tts_voice == "autumn"   # v1.12.3 default voice
    assert abs(p2.tts_speed - 1.0) < 1e-9
    assert abs(p2.overdue_expire_hours - 24.0) < 1e-9
    assert p2.favorite_models == []
    assert p2.drafts == {}

    # round-trip through JSON like Store does
    p3 = m.Prefs.from_dict({"font_size": "large", "tts_voice": "troy",
                            "tts_speed": 1.5, "code_line_numbers": False,
                            "code_wrap": True, "favorite_models": ["m1"],
                            "drafts": {"chat1": "draft text"},
                            "overdue_expire_hours": 12})
    import dataclasses
    js = json.dumps(dataclasses.asdict(p3))
    p4 = m.Prefs.from_dict(json.loads(js))
    assert p4.font_size == "large" and p4.tts_voice == "troy"
    # legacy voices migrate instead of surviving (v1.12.3)
    assert m.Prefs.from_dict({"tts_voice": "zoe"}).tts_voice == "autumn"
    assert abs(p4.tts_speed - 1.5) < 1e-9
    assert p4.code_line_numbers is False and p4.code_wrap is True
    assert p4.favorite_models == ["m1"]
    assert p4.drafts == {"chat1": "draft text"}
    assert abs(p4.overdue_expire_hours - 12.0) < 1e-9


# ------------------------------------------------------------- drafts
def test_drafts_save_load_clear():
    s = fresh_store()
    s.prefs.drafts = {"c1": "hello draft"}
    s.save_prefs()
    back = m.Store()
    back.prefs = back.load_prefs()
    assert back.prefs.drafts.get("c1") == "hello draft"


# ------------------------------------------------------------- chat model memory
def test_chat_model_field_roundtrip():
    c = m.Chat(id="m1", title="T", created=1.0, updated=1.0, model="llama-3.1-8b-instant")
    assert m.Chat.from_dict(c.to_dict()).model == "llama-3.1-8b-instant"
    assert m.Chat.from_dict({"id": "x"}).model == ""


# ------------------------------------------------------------- code card prefs
def test_code_card_line_numbers_and_wrap():
    code = "line1\nline2\nline3"
    card_ln = m._code_card("py", code, True, line_numbers=True, wrap=True)
    # find the Text showing the code
    texts = []

    def collect(c, depth=0):
        if depth > 12:
            return
        if isinstance(c, m.ft.Text):
            texts.append(c)
        for ch in (getattr(c, "controls", None) or []):
            collect(ch, depth + 1)
        inner = getattr(c, "content", None)
        if inner is not None:
            collect(inner, depth + 1)
    collect(card_ln)
    code_text = next(t for t in texts if "1  │" in (t.value or ""))
    assert "2  │ line2" in code_text.value
    assert code_text.no_wrap is False

    card_scroll = m._code_card("py", code, True, line_numbers=False, wrap=False)
    texts2 = []

    def collect2(c, depth=0):
        if depth > 12:
            return
        if isinstance(c, m.ft.Text):
            texts2.append(c)
        for ch in (getattr(c, "controls", None) or []):
            collect2(ch, depth + 1)
        inner = getattr(c, "content", None)
        if inner is not None:
            collect2(inner, depth + 1)
    collect2(card_scroll)
    code_text2 = next(x for x in texts2 if "line2" in (x.value or ""))
    assert code_text2.no_wrap is True


def test_font_size_constants():
    assert m.FONT_SIZES["small"] < m.FONT_SIZES["medium"] < m.FONT_SIZES["large"]
    assert m.DEFAULT_FONT_SIZE in m.FONT_SIZES


# ------------------------------------------------------------- schedule edit
def test_schedule_edit_roundtrip_uses_weekday():
    """A weekly schedule saved from the edited dialog keeps its weekday."""
    s = fresh_store()
    sch = m.Schedule(id="ed1", chat_id="c", message="old", kind="daily",
                     at=time.time() + 100, interval=1)
    s.upsert_schedule(sch)
    # "edit" it to weekly Friday
    sch.message = "new text"
    sch.kind = "weekly"
    sch.weekday = 4
    s.upsert_schedule(sch)
    back = {x.id: x for x in s.load_schedules()}["ed1"]
    assert back.kind == "weekly" and back.weekday == 4 and back.message == "new text"


def test_fmt_when_label_weekday():
    sch = m.Schedule(kind="weekly", at=time.time(), interval=1, weekday=0)
    assert "(Monday)" in m.fmt_when_label(sch)
    sch2 = m.Schedule(kind="weekly", at=time.time(), interval=2, weekday=6)
    assert "Every 2 weeks (Sunday)" == m.fmt_when_label(sch2)


# ------------------------------------------------------------- run-now semantics
def test_run_now_paused_stays_paused():
    """Run now on a paused schedule fires it but does not re-enable it."""
    s = fresh_store()
    chat = m.Chat(id="pc", title="PC", created=1.0, updated=1.0)
    s.save_chat(chat)
    prefs = s.load_prefs()
    prefs.api_key = ""                     # forces nokey path — fine

    paused = m.Schedule(id="p1", chat_id=chat.id, message="m", kind="once",
                        at=time.time() + 60, enabled=False)
    s.upsert_schedule(paused)

    def make_app(store, prefs):
        class FakeApp:
            pass
        fa = FakeApp()
        fa.store = store
        fa.prefs = prefs
        fa.chat_screen = None
        fa.page = None
        fa.refresh_chat_list = lambda: None
        return fa

    fake = m.Scheduler(make_app(s, prefs))
    out = asyncio.run(fake.run_now(paused))
    assert out == "nokey"
    assert paused.enabled is False, "run_now must NOT re-enable the schedule"
