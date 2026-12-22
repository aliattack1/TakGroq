"""v1.6 continuation engine tests: length auto-continue, 429 wait+resume,
network retry, stop-during-wait, reset parsing."""
import asyncio
import importlib.util
import os
import tempfile
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="tak-cont-")
APP = Path("/home/z/my-project/repos/TakGroq/main.py")
spec = importlib.util.spec_from_file_location("takgroq_cont", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fake_stream(rounds):
    """rounds: list of call behaviors. Each item is either
    ("events", [ev, ...]) or ("raise", GroqError). Returns an async gen
    factory that asserts the messages it was handed."""
    calls = []

    async def _fake(*, api_key, model, messages, base_url, max_tokens,
                   temperature, stop=None, usage_callback=None, tools=None):
        calls.append([dict(mm) for mm in messages])
        beh = rounds[len(calls) - 1] if len(calls) <= len(rounds) else rounds[-1]
        if beh[0] == "raise":
            raise beh[1]
        if beh[0] == "events_raise":
            for ev in beh[1]:
                yield ev
            raise beh[2]
        for ev in beh[1]:
            yield ev

    _fake.calls = calls
    return _fake


def run(coro):
    return asyncio.run(coro)


def test_parse_reset_seconds():
    assert m._parse_reset_seconds("1.2s") == 1.2
    assert abs(m._parse_reset_seconds("12ms") - 0.012) < 1e-9
    assert m._parse_reset_seconds("30") == 30.0
    assert m._parse_reset_seconds(None) is None
    assert m._parse_reset_seconds("soon") is None


def test_friendly_error_429_retry_after():
    import json as _json
    body = _json.dumps({"error": {"message": "rate", "retry_after": 7}})
    err = m._friendly_error(429, body)
    assert err.kind == "rate" and err.retry_after == 7
    err2 = m._friendly_error(429, "nope", {"retry-after": "12"})
    assert err2.retry_after == 12
    err3 = m._friendly_error(429, "nope",
                             {"x-ratelimit-reset-requests": "1.5s"})
    assert err3.retry_after == 1.5


def test_length_auto_continue():
    fake = fake_stream([
        ("events", [("delta", "Hello "), ("finish", "length")]),
        ("events", [("delta", "world"), ("finish", "stop")]),
    ])
    orig = m.groq_stream_chat
    m.groq_stream_chat = fake
    try:
        res = run(m.run_completion(api_key="k", model="x",
                                   messages=[{"role": "user", "content": "hi"}]))
    finally:
        m.groq_stream_chat = orig
    assert res["content"] == "Hello world", res
    assert not res["aborted"] and res["error"] is None
    # second round must carry the partial + the continue nudge
    assert fake.calls[1][-1]["role"] == "user"
    assert "Continue" in fake.calls[1][-1]["content"]
    assert fake.calls[1][-2] == {"role": "assistant", "content": "Hello "}


def test_length_cap_and_no_growth():
    # empty rounds: never loops
    fake = fake_stream([("events", [("finish", "length")])])
    orig = m.groq_stream_chat
    m.groq_stream_chat = fake
    try:
        res = run(m.run_completion(api_key="k", model="x", messages=[]))
    finally:
        m.groq_stream_chat = orig
    assert res["content"] == ""
    assert len(fake.calls) == 1


def test_rate_limit_wait_and_resume():
    fake = fake_stream([
        ("events_raise", [("delta", "par")],
         m.GroqError("rate limited", "rate", retry_after=1)),
        ("events", [("delta", "tial"), ("finish", "stop")]),
    ])
    orig = m.groq_stream_chat
    m.groq_stream_chat = fake
    statuses = []
    try:
        res = run(m.run_completion(api_key="k", model="x",
                                    messages=[],
                                    on_status=statuses.append))
    finally:
        m.groq_stream_chat = orig
    assert res["content"] == "partial", res
    assert not res["aborted"] and res["error"] is None
    assert any("resumes in" in t for t in statuses), statuses
    assert statuses[-1] == ""    # cleared at the end


def test_rate_limit_gives_up_after_cap():
    rounds = [("raise", m.GroqError("rate limited", "rate", retry_after=1))
              for _ in range(m.MAX_RATE_WAITS + 2)]
    fake = fake_stream(rounds)
    orig = m.groq_stream_chat
    m.groq_stream_chat = fake
    try:
        res = run(m.run_completion(api_key="k", model="x", messages=[]))
    finally:
        m.groq_stream_chat = orig
    assert res["error"] is not None and res["error"].kind == "rate"
    assert len(fake.calls) == m.MAX_RATE_WAITS + 1


def test_network_retry_then_success():
    fake = fake_stream([
        ("raise", m.GroqError("Connection failed: boom", "network")),
        ("events", [("delta", "ok"), ("finish", "stop")]),
    ])
    orig = m.groq_stream_chat
    m.groq_stream_chat = fake
    try:
        res = run(m.run_completion(api_key="k", model="x", messages=[]))
    finally:
        m.groq_stream_chat = orig
    assert res["content"] == "ok" and res["error"] is None


def test_stop_during_rate_wait_aborts():
    stop = asyncio.Event()

    async def _fake(**kw):
        raise m.GroqError("rate limited", "rate", retry_after=3)
        yield  # pragma: no cover

    orig = m.groq_stream_chat
    m.groq_stream_chat = _fake

    async def _go():
        async def _stopper():
            await asyncio.sleep(1.2)
            stop.set()
        asyncio.ensure_future(_stopper())
        return await m.run_completion(api_key="k", model="x", messages=[],
                                      stop=stop)

    try:
        res = run(_go())
    finally:
        m.groq_stream_chat = orig
    assert res["aborted"] is True


def test_tool_calls_forwarded():
    fake = fake_stream([("events", [
        ("tool_calls", [{"id": "1", "name": "write_file", "arguments": "{}"}]),
        ("finish", "tool_calls")])])
    orig = m.groq_stream_chat
    m.groq_stream_chat = fake
    try:
        res = run(m.run_completion(api_key="k", model="x", messages=[],
                                   tools=[{"type": "function", "function": {}}]))
    finally:
        m.groq_stream_chat = orig
    assert res["tool_calls"] == [
        {"id": "1", "name": "write_file", "arguments": "{}"}]


def test_msg_roundtrip_new_fields():
    msg = m.Msg(role="assistant", content="x")
    msg.tool_calls = [{"name": "write_file", "args": "{}", "ok": True, "output": "12 bytes"}]
    d = msg.to_dict()
    msg2 = m.Msg.from_dict(d)
    assert msg2.tool_calls[0]["name"] == "write_file"
    assert msg2.status == ""            # transient, not persisted
