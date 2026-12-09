"""Smoke tests that run on GitHub Actions: the app module imports and the
core storage/prompt logic round-trips (no network, no flet session)."""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="takgroq-ci-")

APP = Path(__file__).parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("takgroq_main", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_prefs_roundtrip():
    s = m.Store()
    p = s.load_prefs()
    p.nickname = "tester"
    p.style["tone"] = "witty"
    s.prefs = p
    s.save_prefs()
    s2 = m.Store()
    p2 = s2.load_prefs()
    assert p2.nickname == "tester"
    assert p2.style["tone"] == "witty"


def test_chat_roundtrip():
    s = m.Store()
    s.prefs = s.load_prefs()
    c = m.Chat(id="t1", title="T", created=1.0, updated=1.0)
    c.messages = [m.Msg(role="user", content="hi"),
                  m.Msg(role="assistant", content="hello", model="llama-3.3-70b-versatile")]
    s.save_chat(c)
    c2 = s.load_chat("t1")
    assert c2 is not None and len(c2.messages) == 2
    assert c2.messages[1].model == "llama-3.3-70b-versatile"


def test_personalization_prompt():
    p = m.Prefs()
    p.nickname = "Ali"
    p.about["work"] = "dev"
    p.personalization_enabled = True
    msgs = m.build_api_messages(p, "", [{"role": "user", "content": "x"}])
    assert "Ali" in msgs[0]["content"] and "dev" in msgs[0]["content"]
    p.personalization_enabled = False
    msgs2 = m.build_api_messages(p, "", [{"role": "user", "content": "x"}])
    assert msgs2[0]["content"] == m.DEFAULT_SYSTEM_PROMPT


def test_per_chat_override():
    p = m.Prefs()
    msgs = m.build_api_messages(p, "Be a pirate.", [{"role": "user", "content": "x"}])
    assert msgs[0]["content"].startswith("Be a pirate.")


def test_friendly_errors():
    assert m._friendly_error(401, "{}").kind == "auth"
    assert m._friendly_error(429, "{}").kind == "rate"
    assert m._friendly_error(500, "{}").kind == "error"
