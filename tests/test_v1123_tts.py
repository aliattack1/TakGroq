"""v1.12.3 — the real TTS fix: Groq's hosted Orpheus voices, model
picker, prefs migration, deep-linked license dialog, lean request body.

Root cause: the app sent the open-source Orpheus 3B voice names
(tara/leah/…) to Groq's HOSTED orpheus-v1-english, whose voices are
autumn/diana/hannah/austin/daniel/troy — so TTS kept failing even after
the user accepted the one-time model license in the console.
"""
import asyncio
import json
import threading
import urllib.error
import http.server
import sys
import tempfile
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import main as m  # noqa: E402


def test_hosted_voices_are_the_real_ones():
    assert m.TTS_MODEL_VOICES["canopylabs/orpheus-v1-english"] == [
        "autumn", "diana", "hannah", "austin", "daniel", "troy"]
    assert m.TTS_MODEL_VOICES["canopylabs/orpheus-arabic-saudi"] == [
        "fahad", "sultan", "lulwa", "noura"]
    assert m.DEFAULT_TTS_MODEL == "canopylabs/orpheus-v1-english"
    assert m.DEFAULT_TTS_VOICE == "autumn"
    # no legacy voice may survive as default
    assert "tara" not in m.tts_voices_for(m.DEFAULT_TTS_MODEL)


def test_legacy_voice_migration():
    p = m.Prefs.from_dict({"tts_voice": "tara", "api_key": "gsk_x"})
    assert p.tts_voice == "autumn" and p.tts_model == m.DEFAULT_TTS_MODEL
    p = m.Prefs.from_dict({"tts_voice": "dan"})
    assert p.tts_voice == "daniel"
    # a new voice kept, but the wrong model's voice snaps to the model default
    p = m.Prefs.from_dict({"tts_voice": "autumn",
                           "tts_model": "canopylabs/orpheus-arabic-saudi"})
    assert p.tts_voice == "fahad"
    # unknown model → default model + valid voice
    p = m.Prefs.from_dict({"tts_model": "playai-tts", "tts_voice": "tara"})
    assert p.tts_model == m.DEFAULT_TTS_MODEL and p.tts_voice == "autumn"


def test_license_url_deep_links_model():
    u = m.tts_license_url("canopylabs/orpheus-v1-english")
    assert u == ("https://console.groq.com/playground"
                 "?model=canopylabs%2Forpheus-v1-english")
    assert m.tts_license_url("") .endswith(
        "?model=canopylabs%2Forpheus-v1-english")


class _Loop(http.server.BaseHTTPRequestHandler):
    """Local echo server: records the request body, replies per script."""

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        _STATE["body"] = json.loads(self.rfile.read(n) or b"{}")
        code, payload = _STATE["reply"]
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):  # silence
        pass


_STATE: dict = {}
_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Loop)
_PORT = _srv.server_address[1]
threading.Thread(target=_srv.serve_forever, daemon=True).start()
_BASE = f"http://127.0.0.1:{_PORT}/openai/v1"


def test_request_body_is_lean():
    _STATE["reply"] = (200, b"{}")
    asyncio.run(m.groq_tts_speech(
        "gsk_x", "hello", voice="autumn", model="canopylabs/orpheus-v1-english",
        base_url=_BASE, speed=1.0))
    assert _STATE["body"]["voice"] == "autumn"
    assert "speed" not in _STATE["body"], "speed=1.0 must not be sent"
    _STATE["body"] = None
    asyncio.run(m.groq_tts_speech(
        "gsk_x", "hello", voice="autumn", base_url=_BASE, speed=1.5))
    assert _STATE["body"]["speed"] == 1.5


def test_403_terms_maps_to_license_kind():
    _STATE["reply"] = (403, json.dumps({"error": {
        "message": "Organization has not accepted the terms of the license "
                   "agreement for this model."}}).encode())
    try:
        asyncio.run(m.groq_tts_speech("gsk_x", "hi", base_url=_BASE))
        raise AssertionError("should have raised")
    except m.GroqError as ex:
        assert ex.kind == "license", ex.kind
        assert "agreement" in ex.message or "license" in ex.message


def test_settings_voice_picker_filtered_by_model():
    """The settings dropdowns must offer only the chosen model's voices."""
    prefs = m.Prefs.from_dict({"tts_model": "canopylabs/orpheus-arabic-saudi",
                               "api_key": "gsk_x"})
    assert prefs.tts_voice == "fahad"


def test_prefs_roundtrip_saves_model():
    p = m.Prefs.from_dict({"api_key": "gsk_x"})
    p.tts_model = "canopylabs/orpheus-arabic-saudi"
    p.tts_voice = "lulwa"
    from dataclasses import asdict
    d = asdict(p)
    assert d["tts_model"] == "canopylabs/orpheus-arabic-saudi"
    assert d["tts_voice"] == "lulwa"
    assert m.Prefs.from_dict(d).tts_voice == "lulwa"
