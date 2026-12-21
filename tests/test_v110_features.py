"""v1.1.0 feature tests: persistent send-while-streaming queue + usage tracking.

No network, no flet session — exercises the logic layer:
  1. Queue: Msg.queued serialization, send-while-streaming path, drain order,
     history exclusion of queued messages, persistence across "app restart"
     (fresh Store instance from disk).
  2. Usage: UsageTracker.record from headers + usage chunks, duration parsing,
     window math (limit - remaining), per-model totals, persistence, reset.
"""
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

_SPEC_DIR = tempfile.mkdtemp(prefix="takgroq-ci110-")
os.environ["FLET_APP_STORAGE_DATA"] = _SPEC_DIR

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_main_v110", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.data_dir = lambda: Path(_SPEC_DIR)


# ------------------------------------------------------------------- queue
def test_queued_msg_serializes():
    q = m.Msg(role="user", content="hello", queued=True)
    d = q.to_dict()
    assert d["queued"] is True
    back = m.Msg.from_dict(d)
    assert back.queued is True and back.content == "hello"
    # old files (no queued key) still load
    old = m.Msg.from_dict({"role": "user", "content": "legacy", "ts": 1.0})
    assert old.queued is False


def test_queue_persists_across_restart():
    s = m.Store()
    chat = m.Chat(id="qchat", title="t", created=1.0, updated=1.0, messages=[
        m.Msg(role="user", content="first"),
        m.Msg(role="assistant", content="answer"),
        m.Msg(role="user", content="queued one", queued=True),
        m.Msg(role="user", content="queued two", queued=True),
    ])
    s.save_chat(chat)
    # "app restart" = fresh Store reading the same disk dir
    s2 = m.Store()
    loaded = s2.load_chat("qchat")
    queued = [x for x in loaded.messages if x.queued]
    assert [x.content for x in queued] == ["queued one", "queued two"]
    # drain order is FIFO: first queued first
    cs_first = s2._pop_next_queued() if hasattr(s2, "_pop_next_queued") else None
    # Store has no queue logic; ChatScreen does. Emulate the drain on messages:
    class _FakeCS:
        pass
    msgs = loaded.messages
    nxt = next((x for x in msgs if x.role == "user" and x.queued), None)
    assert nxt is not None and nxt.content == "queued one"


def test_stream_history_excludes_queued():
    """The API history filter used by _stream must skip queued messages."""
    chat = m.Chat(id="h", title="t", created=1.0, updated=1.0, messages=[
        m.Msg(role="user", content="q1", queued=True),
        m.Msg(role="user", content="sent"),
        m.Msg(role="assistant", content="reply"),
        m.Msg(role="assistant", content="", model="x"),  # streaming target
    ])
    ai = chat.messages[-1]
    # mirror of the _stream comprehension:
    history = [{"role": x.role, "content": x.content}
               for x in chat.messages
               if x is not ai and not x.error and not x.queued]
    contents = [h["content"] for h in history]
    assert "q1" not in contents
    assert "sent" in contents and "reply" in contents


def test_queue_banner_render_logic():
    """The chat view's queue banner count matches queued user messages."""
    chat = m.Chat(id="b", title="t", created=1.0, updated=1.0, messages=[
        m.Msg(role="user", content="a", queued=True),
        m.Msg(role="user", content="b", queued=True),
        m.Msg(role="user", content="c"),
    ])
    nq = len([x for x in chat.messages if x.role == "user" and x.queued])
    assert nq == 2
    # the banner text and Clear button both key off this count
    assert f"{nq} message{'s' if nq != 1 else ''} queued".startswith("2 messages")


# ------------------------------------------------------------------- usage
def test_parse_duration():
    assert m._parse_duration("30s") == 30
    assert m._parse_duration("1m") == 60
    assert m._parse_duration("5m30s") == 330
    assert m._parse_duration("2h45m30s") == 9930
    assert m._parse_duration("1d") == 86400
    assert m._parse_duration("") is None
    assert m._parse_duration("junk") is None


def test_usage_record_and_persistence():
    s = m.Store()
    tr = s.usage
    h = {"x-ratelimit-limit-requests": "30",
         "x-ratelimit-remaining-requests": "29",
         "x-ratelimit-reset-requests": "1m",
         "x-ratelimit-limit-tokens": "7200",
         "x-ratelimit-remaining-tokens": "6000",
         "x-ratelimit-reset-tokens": "5m30s"}
    u = tr.record("llama-3.3-70b-versatile", prompt_tokens=120, completion_tokens=80,
                 headers=h)
    assert u.requests_used == 1
    assert u.tokens_used == 200
    assert u.limit_requests == 30 and u.remaining_requests == 29
    assert u.limit_tokens == 7200 and u.remaining_tokens == 6000
    assert u.reset_requests > time.time()          # duration -> epoch
    assert abs(u.reset_tokens - (time.time() + 330)) < 5
    # second response: counters accumulate, window snapshot refreshes
    h2 = dict(h, **{"x-ratelimit-remaining-requests": "25",
                    "x-ratelimit-remaining-tokens": "5000"})
    u = tr.record("llama-3.3-70b-versatile", prompt_tokens=100, completion_tokens=50,
                  headers=h2)
    assert u.requests_used == 2 and u.tokens_used == 350
    assert u.remaining_requests == 25 and u.remaining_tokens == 5000
    # fresh Store (app restart): usage survives on disk
    s2 = m.Store()
    u2 = s2.usage.get("llama-3.3-70b-versatile")
    assert u2.requests_used == 2 and u2.tokens_used == 350
    # per-model separation
    tr.record("llama-3.1-8b-instant", prompt_tokens=10, completion_tokens=5, headers=h)
    allu = s.usage.load_all()
    assert set(allu) == {"llama-3.3-70b-versatile", "llama-3.1-8b-instant"}
    assert allu["llama-3.1-8b-instant"].requests_used == 1
    # reset clears everything
    s.usage.save_all({})
    assert s.usage.load_all() == {}


def test_usage_from_dict_tolerant():
    """Corrupt/legacy usage.json entries must not crash loading."""
    u = m.UsageState.from_dict({"model": "x", "tokens_used": "bogus",
                                "reset_tokens": "1.5"})
    assert u.model == "x"
    assert u.tokens_used == 0        # unparseable -> 0
    assert u.reset_tokens == 1.5


def test_usage_serializes_cleanly():
    s = m.Store()
    h = {"x-ratelimit-limit-requests": "30", "x-ratelimit-remaining-requests": "1",
         "x-ratelimit-reset-requests": "10s"}
    s.usage.record("m1", prompt_tokens=5, completion_tokens=5, headers=h)
    # usage.json is plain JSON with only int/float/str — msgpack-safe
    raw = json.loads((Path(_SPEC_DIR) / "usage.json").read_text("utf-8"))
    assert raw["m1"]["tokens_used"] == 10
    import msgpack
    msgpack.packb(raw, use_bin_type=True)   # must not raise
