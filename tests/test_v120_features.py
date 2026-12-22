"""v1.2.0 feature tests: scheduled messages (one-time + recurring).

No network, no flet session — exercises the logic layer:
  1. Schedule model: serialization round-trip, tolerant loading.
  2. Store CRUD: upsert/delete/sort in schedules.json, msgpack-safe JSON.
  3. next_run math: once vs daily vs weekly, missed-run roll-forward.
  4. Catch-up: entries overdue while the app was closed fire on launch.
  5. Headless fire: run_scheduled_reply appends to a chat + streams a reply
     with a mocked Groq endpoint (no UI, no open ChatScreen).
"""
import asyncio
import importlib.util
import json
import os
import tempfile
import time
from pathlib import Path

_SPEC_DIR = tempfile.mkdtemp(prefix="takgroq-ci120-")
os.environ["FLET_APP_STORAGE_DATA"] = _SPEC_DIR

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_main_v120", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.data_dir = lambda: Path(_SPEC_DIR)


# ------------------------------------------------------------- serialization
def test_schedule_roundtrip():
    s = m.Schedule(id="a1", chat_id="c1", message="standup time",
                   kind="weekly", at=1700000000.0, interval=2,
                   enabled=False, done=False, last_run=1.0, created=2.0)
    d = s.to_dict()
    back = m.Schedule.from_dict(d)
    assert back.id == "a1" and back.chat_id == "c1" and back.message == "standup time"
    assert back.kind == "weekly" and back.at == 1700000000.0 and back.interval == 2
    assert back.enabled is False and back.done is False and back.last_run == 1.0
    # tolerant: garbage fields fall back to defaults
    junk = m.Schedule.from_dict({"id": "x", "interval": "bogus", "kind": 7})
    assert junk.interval == 1 and junk.kind == "7" and junk.message == ""


def test_schedule_store_crud():
    s = m.Store()
    sch1 = m.Schedule(id="s1", chat_id="c1", message="one", kind="once",
                      at=time.time() + 3600)
    sch2 = m.Schedule(id="s2", chat_id="c1", message="daily report",
                      kind="daily", at=time.time() + 60)
    s.upsert_schedule(sch1)
    s.upsert_schedule(sch2)
    got = {x.id for x in s.load_schedules()}
    assert got == {"s1", "s2"}
    # update via upsert (same id)
    sch1.message = "updated"
    s.upsert_schedule(sch1)
    msgs = {x.id: x.message for x in s.load_schedules()}
    assert msgs["s1"] == "updated" and len(s.load_schedules()) == 2
    # delete
    s.delete_schedule("s1")
    assert {x.id for x in s.load_schedules()} == {"s2"}
    # schedules.json is plain JSON (msgpack-safe)
    raw = json.loads((Path(_SPEC_DIR) / "schedules.json").read_text("utf-8"))
    assert raw["schedules"][0]["message"] == "daily report"
    import msgpack
    msgpack.packb(raw, use_bin_type=True)


# ------------------------------------------------------------------ timing
def test_next_run_math():
    now = time.time()
    # once: fires at `at` until done
    once = m.Schedule(kind="once", at=now + 100)
    assert abs(once.next_run(now) - (now + 100)) < 1
    once.done = True
    assert once.next_run(now) == 0.0
    # NEVER-FIRED recurring that is overdue fires NOW (first-run catch-up)
    fresh = m.Schedule(kind="daily", at=now - 90000, interval=3, last_run=0)
    assert abs(fresh.next_run(now) - now) < 1
    # ALREADY-FIRED recurring rolls forward past misses by whole intervals
    daily = m.Schedule(kind="daily", at=now - 90000, interval=3,
                       last_run=now - 90000)
    nxt = daily.next_run(now)
    assert nxt > now
    assert abs(nxt - (daily.at + 3 * 86400)) < 1     # exactly one step ahead
    # weekly every N weeks: 86400*7*N step
    weekly = m.Schedule(kind="weekly", at=now - 100000, interval=2,
                        last_run=now - 100000)
    nxt = weekly.next_run(now)
    assert abs(nxt - (weekly.at + 2 * 604800)) < 1
    # zero anchor recurring: never
    broken = m.Schedule(kind="daily", at=0)
    assert broken.next_run(now) == 0.0


def test_fmt_next_run_labels():
    now = time.time()
    assert m.fmt_next_run(now + 30, now) == "in 30s"
    assert m.fmt_next_run(now + 240, now) == "in 4m"
    assert m.fmt_next_run(0, now) == "—"
    assert m.fmt_next_run(now - 50, now) == "overdue"
    lab = m.fmt_next_run(now + 3 * 86400, now)
    assert lab  # a date label like "Thu 14:30" / "25 Dec 14:30"


# ---------------------------------------------------------------- catch-up
def test_catchup_fires_overdue():
    """Schedules overdue while the app was closed fire at launch."""
    s = m.Store()
    # one overdue "once" + one not-yet-due: only the overdue one fires
    chat = m.Chat(id="catchup-chat", title="Catchup", created=1.0, updated=1.0)
    s.save_chat(chat)
    overdue = m.Schedule(id="o1", chat_id=chat.id, message="overdue ping",
                         kind="once", at=time.time() - 600)
    future = m.Schedule(id="f1", chat_id=chat.id, message="future ping",
                        kind="once", at=time.time() + 600)
    s.upsert_schedule(overdue)
    s.upsert_schedule(future)

    fired_ids = []

    class FakeScheduler(m.Scheduler):
        async def _fire(self, sch):
            fired_ids.append(sch.id)
            # emulate advancement so state is consistent
            sch.last_run = time.time()
            if sch.kind == "once":
                sch.done = True
            s.upsert_schedule(sch)

    class FakeApp:
        store = s
        prefs = s.load_prefs()
        chat_screen = None
        page = None
        def refresh_chat_list(self):
            pass

    fake = FakeScheduler(FakeApp())
    # v1.3: check() returns (sent, failed) — the injectable-clock refactor
    sent, failed = asyncio.run(fake.check())
    assert (sent, failed) == (1, 0)
    assert fired_ids == ["o1"]
    # overdue is now done; future is untouched
    by_id = {x.id: x for x in s.load_schedules()}
    assert by_id["o1"].done is True
    assert by_id["f1"].done is False


# ------------------------------------------------------------- headless fire
class _MockGroq:
    """Minimal SSE server speaking the subset groq_stream_chat needs."""

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        outer = self
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("x-ratelimit-limit-requests", "30")
                self.send_header("x-ratelimit-remaining-requests", "29")
                self.end_headers()
                for piece in ("Hello ", "from ", "the ", "scheduler!"):
                    evt = {"choices": [{"index": 0,
                                        "delta": {"content": piece},
                                        "finish_reason": None}]}
                    self.wfile.write(f"data: {json.dumps(evt)}\n\n".encode())
                    self.wfile.flush()
                end = {"choices": [{"index": 0, "delta": {},
                                    "finish_reason": "stop"}],
                       "x_groq": {"usage": {"prompt_tokens": 7,
                                             "completion_tokens": 5,
                                             "total_tokens": 12}}}
                self.wfile.write(f"data: {json.dumps(end)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            def log_message(self, *a):
                pass
        outer.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=outer.srv.serve_forever, daemon=True).start()
        outer.port = outer.srv.server_address[1]

    def url(self):
        return f"http://127.0.0.1:{self.port}/openai/v1"


def test_headless_fire_and_recurring_advance():
    mock = _MockGroq()
    s = m.Store()
    chat = m.Chat(id="sched-chat", title="Sched", created=1.0, updated=1.0)
    s.save_chat(chat)
    prefs = s.load_prefs()
    prefs.api_key = "gsk_test"
    prefs.base_url = mock.url()

    # daily schedule 25h overdue: catch-up fires it NOW, then rolls the
    # anchor to the next future slot
    sch = m.Schedule(id="d1", chat_id=chat.id, message="daily digest",
                     kind="daily", at=time.time() - 90000)
    s.upsert_schedule(sch)

    deltas = []
    ai = asyncio.run(m.run_scheduled_reply(s, prefs, chat, sch.message,
                                           on_delta=lambda msg: deltas.append(1)))
    assert not ai.error, ai.content
    assert ai.content == "Hello from the scheduler!"
    # user message + reply landed in the chat on disk
    disk = s.load_chat("sched-chat")
    assert disk.messages[-2].content == "daily digest"
    assert disk.messages[-1].content == "Hello from the scheduler!"
    # on_delta fired (live repaint hook works headless)
    assert len(deltas) >= 4
    # usage was recorded through the headless path
    u = s.usage.get(prefs.model)
    assert u.requests_used == 1 and u.tokens_used == 12
    assert u.limit_requests == 30

    # emulate the scheduler's post-fire advancement for recurring:
    now = time.time()
    sch.last_run = now
    t = sch.at
    while t <= now:
        t += 86400.0
    sch.at = t
    s.upsert_schedule(sch)
    nxt = s.load_schedules()[0].next_run()
    assert nxt > now                       # rolled to a future slot
    assert nxt - now < 86400               # within one day
    mock.srv.shutdown()
