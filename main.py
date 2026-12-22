
import asyncio
import json
import os
import re
import time
import urllib.request
import urllib.error
import uuid
from dataclasses import dataclass, field, asdict
from datetime import date as _date, datetime as _datetime, time as _dtime, timedelta as _timedelta
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import flet as ft

try:                                   # optional at import time so tests can
    from flet_audio import Audio       # run where the wheel is absent; the
    _HAS_FLET_AUDIO = True             # speaker button hides without it
except Exception:  # noqa: BLE001
    Audio = None
    _HAS_FLET_AUDIO = False

APP_NAME = "TakGroq"
APP_VERSION = "1.6.0"
APP_PACKAGE = "com.takgroq.app"

# ------------------------------------------------------------ Groq endpoints
GROQ_BASE = "https://api.groq.com/openai/v1"

# Fallback model list (used offline / when /models is unreachable). Order
# matters: it's the display order in Settings.
FALLBACK_MODELS: list[tuple[str, str]] = [
    ("llama-3.3-70b-versatile", "Llama 3.3 70B — fast all-rounder"),
    ("llama-3.1-8b-instant", "Llama 3.1 8B — instant, light tasks"),
    ("openai/gpt-oss-120b", "GPT-OSS 120B — most capable"),
    ("openai/gpt-oss-20b", "GPT-OSS 20B — efficient"),
    ("moonshotai/kimi-k2-instruct", "Kimi K2 — long-form writing"),
    ("qwen/qwen3-32b", "Qwen 3 32B — multilingual, math"),
    ("deepseek-r1-distill-llama-70b", "DeepSeek R1 distill — reasoning"),
    ("gemma2-9b-it", "Gemma 2 9B — light and quick"),
]
DEFAULT_MODEL = "llama-3.3-70b-versatile"

MAX_HISTORY = 40              # messages sent to the API per turn
# --- v1.6 "never stop mid-answer" engine --------------------------------
MAX_CONTINUATIONS = 4         # extra rounds when the reply hits max_tokens
MAX_RATE_WAITS = 3            # rate-limit windows we'll wait out per reply
MAX_NET_RETRIES = 3           # connection retries per request
RATE_WAIT_CAP = 120.0         # never sleep longer than this on a 429
CONTINUE_NUDGE = (
    "Your reply hit the length limit and was cut off mid-answer. Continue "
    "EXACTLY where you stopped: do not repeat any text, do not apologize, do "
    "not summarize, do not start over — continue mid-sentence if that is "
    "where it stopped. If the answer was already complete, reply only: DONE.")
MAX_INPUT_CHARS = 12_000      # per-message character cap
DEFAULT_MAX_TOKENS = 2048
REQUEST_TIMEOUT = 180        # seconds; Groq streams can take a while

# ------------------------------------------------------------ Myket intents
# Official Myket developer docs — myket.ir/docs/en/technical/intents:
#   check-update   myket://check-update?id=<pkg>   (Myket >= 9.8.9)
#   app page       myket://details?id=<pkg>
#   download       myket://download/<pkg>
#   rate/review    myket://comment?id=<pkg>
#   developer apps myket://developer/<pkg>
# Web fallbacks open in a browser; Android App Links hop into Myket if installed.
MYKET_CHECK_UPDATE = f"myket://check-update?id={APP_PACKAGE}"
MYKET_APP_COMMENT = f"myket://comment?id={APP_PACKAGE}"
MYKET_DEVELOPER_APPS = f"myket://developer/{APP_PACKAGE}"
MYKET_WEB_APP = f"https://myket.ir/app/{APP_PACKAGE}"
MYKET_WEB_DEVELOPER = f"https://myket.ir/developer/{APP_PACKAGE.split('.')[0]}"

# ------------------------------------------------------------ TTS (Groq key)
# Groq's speech endpoint is OpenAI-compatible and uses the SAME API key as
# chat: POST {base}/audio/speech. The old playai-tts models were deprecated
# (Dec 2025) in favor of Canopy Labs' Orpheus; we try Orpheus first and fall
# back to playai-tts only if the org still allowlists it.
TTS_MODELS: list[tuple[str, str]] = [
    ("canopylabs/orpheus-v1-english", "Orpheus — English"),
    ("playai-tts", "PlayAI (legacy)"),
]
TTS_VOICES = ["tara", "leah", "jess", "leo", "dan", "mia", "zac", "zoe"]
DEFAULT_TTS_MODEL = TTS_MODELS[0][0]
DEFAULT_TTS_VOICE = "tara"
TTS_TIMEOUT = 60          # speech synthesis is quick but not instant
TTS_MAX_CHARS = 4000     # keep requests inside Groq's TTS input limits

# ------------------------------------------------------------ chat display
# MD3 type scale (px == sp at default density) — every Text size in the app
# comes from these tokens so density stays consistent across screens.
TS_TITLE_LG = 22    # page titles (app bars, empty-state headings)
TS_TITLE_MD = 16    # chat titles, section titles, tile titles
TS_TITLE_SM = 14    # rows, buttons, dialog body
TS_BODY_LG = 16     # message text at the default size
TS_BODY_MD = 14     # secondary rows, subtitles, notes
TS_BODY_SM = 12     # previews, info lines
TS_LABEL_SM = 11    # timestamps, chips, badges (MD3's smallest role)
FONT_SIZES: dict[str, int] = {"small": 14, "medium": 16, "large": 18}
DEFAULT_FONT_SIZE = "medium"
CODE_LINE_NUMBERS_DEFAULT = True
CODE_WRAP_DEFAULT = False          # scroll long lines by default (like ChatGPT)

AUTO_TITLE_TRIGGER = 2     # user+assistant msgs after which we auto-title
AUTO_TITLE_SYSTEM = (
    "Title this conversation in 3-6 words. Reply with the title ONLY — "
    "no quotes, no punctuation at the end, no explanation."
)

DEFAULT_SYSTEM_PROMPT = (
    "You are TakGroq, a helpful assistant on an Android phone app powered by "
    "the Groq API. Be concise and direct. Use Markdown when it helps."
)

# ------------------------------------------------------ personalization data
ABOUT_FIELDS: list[tuple[str, str, str]] = [
    # (prefs.about key, label, hint)
    ("work", "What do you do for work?", "e.g. Android developer, nurse"),
    ("education", "Education", "e.g. BSc in computer science"),
    ("traits", "What qualities should TakGroq have?", "e.g. curious, direct, funny"),
    ("other", "Anything else worth knowing?", "e.g. lives in Tehran, loves football"),
]
STYLE_OPTIONS: dict[str, list[tuple[str, str]]] = {
    "tone": [("auto", "Auto"), ("friendly", "Friendly"), ("casual", "Casual"),
             ("professional", "Professional"), ("witty", "Witty")],
    "length": [("auto", "Auto"), ("short", "Short"), ("medium", "Medium"), ("long", "Long")],
    "formality": [("auto", "Auto"), ("neutral", "Neutral"), ("formal", "Formal"),
                  ("informal", "Informal")],
    "language": [("auto", "Auto (match your language)"), ("English", "English"),
                 ("Persian", "Persian (فارسی)"), ("Arabic", "Arabic"),
                 ("French", "French"), ("German", "German")],
}
DEFAULT_ABOUT = {"work": "", "education": "", "traits": "", "other": ""}
DEFAULT_STYLE = {"tone": "auto", "length": "auto", "formality": "auto", "language": "auto"}

# ==================================================================== theme
TAK_DARK = ft.ColorScheme(
    primary="#F55036", on_primary="#FFFFFF",
    primary_container="#3B1408", on_primary_container="#FFD9D2",
    secondary="#22D3EE", on_secondary="#062A33",
    secondary_container="#0E3A44", on_secondary_container="#A5F3FC",
    tertiary="#22D3EE", on_tertiary="#062A33",
    tertiary_container="#0E3A44", on_tertiary_container="#A5F3FC",
    surface="#0B0F14", on_surface="#E7EDF3", on_surface_variant="#8B98A5",
    surface_container_lowest="#05080C", surface_container_low="#0E1319",
    surface_container="#131A21", surface_container_high="#1B232C",
    surface_container_highest="#232D38",
    outline="#3A4452", outline_variant="#283038",
    error="#F87171", on_error="#3B0A0A",
)
TAK_LIGHT = ft.ColorScheme(
    primary="#D93A20", on_primary="#FFFFFF",
    primary_container="#FFDBD4", on_primary_container="#3B1408",
    # secondary/tertiary: cyan-800 — #0891B2 measured only 3.08:1 on light
    # tiles (WCAG AA small text needs 4.5:1); #155E75 reaches 6.1:1.
    secondary="#155E75", on_secondary="#FFFFFF",
    secondary_container="#CFF4FB", on_secondary_container="#0E3A44",
    tertiary="#155E75", on_tertiary="#FFFFFF",
    tertiary_container="#CFF4FB", on_tertiary_container="#0E3A44",
    surface="#F5F7FA", on_surface="#0B0F14", on_surface_variant="#4A5562",
    surface_container_lowest="#FFFFFF", surface_container_low="#EEF1F5",
    surface_container="#E7EBF1", surface_container_high="#DFE5EC",
    surface_container_highest="#D5DDE6",
    outline="#9AA5B1", outline_variant="#C4CCD4",
    # red-600 #DC2626 sat exactly at 4.5:1 on the light page; red-700 clears
    # it comfortably (5.4:1 on cards) for error TEXT.
    error="#B91C1C", on_error="#FFFFFF",
)

ACCENT = "#F55036"        # Groq orange (dark theme)
ACCENT_DARK = "#D93A20"   # darkened for light theme legibility

R_BUBBLE = 18          # chat bubbles (messenger convention; between M3 large & XL)
R_CARD = 16            # cards — M3 "large"
R_FIELD = 14           # filled text fields
R_SM = 12              # inner cards, strips, code blocks — M3 "medium"
R_XS = 8               # inline chips/badges — M3 "small"
R_FULL = 999            # pills (chips, badges, composer) — M3 "full"
R_GROUP = 6            # tight corner where grouped bubbles connect

# Code-surface tones (bg, fg, border, header_bg, dim-label) per theme — one
# definition shared by the Markdown style sheet and the block code cards so
# inline `code` and ``` fences can never drift apart.
CODE_TONES = {
    True:  dict(bg="#0A1017", fg="#D8E2EC", border="#1E2833",
                header="#131C27", dim="#8FA3B8"),
    False: dict(bg="#F0F2F5", fg="#1A2330", border="#D5DAE1",
                header="#E6EAF0", dim="#5A6675"),
}

# Avatar tone pairs (fg, bg-tint) per theme — deterministic pick from the
# chat id/title hash, Contacts-style circles. All fg/bg pairs clear WCAG AA
# for their 16px/600 label (checked with scripts/ui_contrast_audit.py).
_AVATAR_TONES = {
    # fg-dark, fg-light, tint-color (shared; alpha differs per theme)
    "orange": ("#FF8A73", "#C2410C", "#F55036"),
    "cyan":   ("#67E8F9", "#0E7490", "#22D3EE"),
    "green":  ("#86EFAC", "#047857", "#34D399"),
    "violet": ("#C4B5FD", "#6D28D9", "#A78BFA"),
    "amber":  ("#FCD34D", "#B45309", "#FBBF24"),
    "rose":   ("#FDA4AF", "#BE123C", "#FB7185"),
}


def avatar_for(seed: str, dark: bool) -> tuple[str, str]:
    """(fg, bg) colors for a chat/model avatar circle — stable per seed."""
    tones = list(_AVATAR_TONES.values())
    idx = sum(ord(ch) for ch in (seed or "x")) % len(tones)
    fg_d, fg_l, tint = tones[idx]
    if dark:
        return fg_d, ft.Colors.with_opacity(0.18, tint)
    return fg_l, ft.Colors.with_opacity(0.20, tint)


def _avatar_circle(seed: str, label: str, dark: bool, *, size: int = 40,
                   icon=None, weight=ft.FontWeight.W_600, font_px: int = 16) -> ft.Control:
    """A circular tonal avatar: the label's initial (or an icon) centered on
    the seed's stable tone. 40dp in lists, 36dp in app bars."""
    fg, bg = avatar_for(seed, dark)
    content = (ft.Icon(icon, size=size // 2 + 2, color=fg) if icon else
               ft.Text((label or "?").strip()[:1].upper() or "?", size=font_px,
                       weight=weight, color=fg))
    return ft.Container(
        width=size, height=size, alignment=ft.Alignment.CENTER,
        bgcolor=bg, border_radius=R_FULL, content=content,
    )


def rel_time(ts: float, now: Optional[float] = None) -> str:
    """Compact relative label for list meta: now, 5m, 3h, 2d, then Dec 03."""
    if not ts:
        return ""
    now = now or time.time()
    d = now - ts
    if d < 60:
        return "now"
    if d < 3600:
        return f"{int(d // 60)}m"
    if d < 86400:
        return f"{int(d // 3600)}h"
    if d < 7 * 86400:
        return f"{int(d // 86400)}d"
    return time.strftime("%b %d", time.localtime(ts))


# ==================================================================== model
@dataclass
class Msg:
    role: str                      # "user" | "assistant"
    content: str
    ts: float = field(default_factory=time.time)
    model: str = ""                # model that produced an assistant reply
    edited: bool = False
    error: bool = False
    queued: bool = False           # queued while another reply was streaming
    status: str = ""              # v1.6 transient: "Rate limit — resuming…"
    # v1.6 plugins: [{name, args, ok, output}] — tool calls this turn made
    tool_calls: list = field(default_factory=list)
    local: bool = False           # slash-command turn: never sent to the API

    def to_dict(self) -> dict:
        return {"role": self.role, "content": self.content, "ts": self.ts,
                "model": self.model, "edited": self.edited, "error": self.error,
                "queued": self.queued,
                "tool_calls": [dict(tc) for tc in self.tool_calls] if self.tool_calls else [],
                "local": bool(self.local)}

    @classmethod
    def from_dict(cls, d: dict) -> "Msg":
        return cls(role=str(d.get("role", "user")), content=str(d.get("content", "")),
                   ts=float(d.get("ts") or 0), model=str(d.get("model", "")),
                   edited=bool(d.get("edited")), error=bool(d.get("error")),
                   queued=bool(d.get("queued")),
                   tool_calls=[dict(tc) for tc in (d.get("tool_calls") or [])
                               if isinstance(tc, dict)],
                   local=bool(d.get("local")))


@dataclass
class Folder:
    """A user-created project/folder chats can be grouped into."""
    id: str
    name: str
    created: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "created": self.created}

    @classmethod
    def from_dict(cls, d: dict) -> "Folder":
        return cls(id=str(d.get("id") or uuid.uuid4().hex),
                   name=str(d.get("name") or "Folder"),
                   created=float(d.get("created") or 0))


@dataclass
class Chat:
    id: str
    title: str
    created: float
    updated: float
    messages: list[Msg] = field(default_factory=list)
    system_prompt: str = ""          # per-chat override; "" = use global prompt
    pinned: bool = False
    folder_id: str = ""              # "" = no folder
    model: str = ""                  # v1.3: last model used in this chat

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "created": self.created,
                "updated": self.updated,
                "messages": [m.to_dict() for m in self.messages],
                "system_prompt": self.system_prompt, "pinned": self.pinned,
                "folder_id": self.folder_id, "model": self.model}

    @classmethod
    def from_dict(cls, d: dict) -> "Chat":
        return cls(
            id=str(d.get("id") or uuid.uuid4().hex),
            title=str(d.get("title") or "New chat"),
            created=float(d.get("created") or 0),
            updated=float(d.get("updated") or 0),
            messages=[m for m in (Msg.from_dict(x) for x in d.get("messages", []))
                      if isinstance(m, Msg)],
            system_prompt=str(d.get("system_prompt") or ""),
            pinned=bool(d.get("pinned")),
            folder_id=str(d.get("folder_id") or ""),
            model=str(d.get("model") or ""),
        )


@dataclass
class Template:
    """A saved prompt the user can insert into any composer in one tap."""
    id: str
    text: str
    created: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"id": self.id, "text": self.text, "created": self.created}

    @classmethod
    def from_dict(cls, d: dict) -> "Template":
        return cls(id=str(d.get("id") or uuid.uuid4().hex),
                   text=str(d.get("text") or ""),
                   created=float(d.get("created") or 0))


@dataclass
class Prefs:
    api_key: str = ""
    base_url: str = GROQ_BASE
    model: str = DEFAULT_MODEL
    max_tokens: int = DEFAULT_MAX_TOKENS
    temperature: float = 0.7
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    theme_mode: str = "dark"         # dark | light | system
    onboarded: bool = False
    hint_seen: bool = False           # v1.5: first-run tip card dismissed
    nickname: str = ""
    about: dict = field(default_factory=lambda: dict(DEFAULT_ABOUT))
    style: dict = field(default_factory=lambda: dict(DEFAULT_STYLE))
    personalization_enabled: bool = True
    # ---- v1.3.0
    font_size: str = DEFAULT_FONT_SIZE        # small | medium | large
    code_line_numbers: bool = CODE_LINE_NUMBERS_DEFAULT
    code_wrap: bool = CODE_WRAP_DEFAULT
    tts_enabled: bool = True
    tts_voice: str = DEFAULT_TTS_VOICE
    tts_speed: float = 1.0
    favorite_models: list[str] = field(default_factory=list)
    auto_title: bool = True
    # v1.6 plugins: enable flags + per-plugin credentials (device-local,
    # same trust level as api_key — never synced anywhere)
    plugins_enabled: dict = field(default_factory=dict)
    plugin_secrets: dict = field(default_factory=dict)
    overdue_expire_hours: float = 24.0        # once-schedules older than this expire
    drafts: dict[str, str] = field(default_factory=dict)   # chat_id → unsent composer text

    @classmethod
    def from_dict(cls, d: dict) -> "Prefs":
        p = cls()
        for k in ("base_url", "model", "system_prompt", "theme_mode", "nickname", "api_key"):
            if k in d and isinstance(d[k], str):
                setattr(p, k, d[k])
        try:
            p.max_tokens = int(d.get("max_tokens") or DEFAULT_MAX_TOKENS)
        except (TypeError, ValueError):
            pass
        try:
            p.temperature = float(d.get("temperature") or 0.0)
        except (TypeError, ValueError):
            pass
        p.onboarded = bool(d.get("onboarded"))
        p.personalization_enabled = bool(d.get("personalization_enabled", True))
        if isinstance(d.get("about"), dict):
            p.about = {k: str(v) for k, v in d["about"].items() if k in DEFAULT_ABOUT}
        if isinstance(d.get("style"), dict):
            p.style = {k: str(v) for k, v in d["style"].items() if k in DEFAULT_STYLE}
        # ---- v1.3.0 fields (tolerant: older prefs.json files skip these)
        p.font_size = str(d.get("font_size") or DEFAULT_FONT_SIZE)
        if p.font_size not in FONT_SIZES:
            p.font_size = DEFAULT_FONT_SIZE
        p.code_line_numbers = bool(d.get("code_line_numbers", CODE_LINE_NUMBERS_DEFAULT))
        p.code_wrap = bool(d.get("code_wrap", CODE_WRAP_DEFAULT))
        p.tts_enabled = bool(d.get("tts_enabled", True))
        p.tts_voice = str(d.get("tts_voice") or DEFAULT_TTS_VOICE)
        if p.tts_voice not in TTS_VOICES:
            p.tts_voice = DEFAULT_TTS_VOICE
        try:
            p.tts_speed = min(4.0, max(0.25, float(d.get("tts_speed") or 1.0)))
        except (TypeError, ValueError):
            p.tts_speed = 1.0
        if isinstance(d.get("favorite_models"), list):
            p.favorite_models = [str(x) for x in d["favorite_models"]][:20]
        p.auto_title = bool(d.get("auto_title", True))
        try:
            p.overdue_expire_hours = float(d.get("overdue_expire_hours") or 24.0)
        except (TypeError, ValueError):
            p.overdue_expire_hours = 24.0
        if isinstance(d.get("drafts"), dict):
            p.drafts = {str(k): str(v)[:MAX_INPUT_CHARS]
                        for k, v in d["drafts"].items()}
        if isinstance(d.get("plugins_enabled"), dict):
            p.plugins_enabled = {str(k): bool(v)
                                  for k, v in d["plugins_enabled"].items()}
        if isinstance(d.get("plugin_secrets"), dict):
            p.plugin_secrets = {
                str(pid): {str(k): str(v) for k, v in (sec or {}).items()
                           if str(v).strip()}
                for pid, sec in d["plugin_secrets"].items()
                if isinstance(sec, dict)}
        return p


@dataclass
class Schedule:
    """A message to send automatically: once at a set time, or recurring.

    kind: "once"  — fire at next_run, then disable (done=True)
          "daily" — fire every N days at the same local time
          "weekly"- fire every N weeks on the same weekday+time
    Stored in schedules.json so it survives app close; when the app opens,
    anything overdue fires immediately (catch-up), then the in-app loop
    handles future runs while the app is open."""
    id: str = ""
    chat_id: str = ""              # target chat
    message: str = ""
    kind: str = "once"             # once | daily | weekly
    at: float = 0.0                # "once": fire time; recurring: first fire
    interval: int = 1              # daily: every N days; weekly: every N weeks
    weekday: int = -1              # weekly: 0=Mon..6=Sun; -1 = anchor's own day
    enabled: bool = True
    done: bool = False             # "once" already fired
    expired: bool = False          # once: missed too long ago (see Prefs.overdue_expire_hours)
    last_run: float = 0.0
    created: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"id": self.id, "chat_id": self.chat_id, "message": self.message,
                "kind": self.kind, "at": self.at, "interval": self.interval,
                "weekday": self.weekday, "enabled": self.enabled, "done": self.done,
                "expired": self.expired, "last_run": self.last_run,
                "created": self.created}

    @classmethod
    def from_dict(cls, d: dict) -> "Schedule":
        def _f(name: str, default: float = 0.0) -> float:
            try:
                return float(d.get(name) or default)
            except (TypeError, ValueError):
                return default
        try:
            wd = int(d.get("weekday") if d.get("weekday") is not None else -1)
        except (TypeError, ValueError):
            wd = -1
        return cls(id=str(d.get("id") or uuid.uuid4().hex),
                   chat_id=str(d.get("chat_id") or ""),
                   message=str(d.get("message") or ""),
                   kind=str(d.get("kind") or "once"),
                   at=_f("at"), interval=max(1, int(_f("interval", 1))),
                   weekday=max(-1, min(6, wd)),
                   enabled=bool(d.get("enabled", True)),
                   done=bool(d.get("done")), expired=bool(d.get("expired")),
                   last_run=_f("last_run"), created=_f("created"))

    def next_run(self, now: Optional[float] = None) -> float:
        """When this schedule should fire next (epoch).

        A recurring schedule that has NEVER fired (last_run=0) and whose
        anchor is already past fires immediately (catch-up for the first
        run). One that HAS fired rolls to the next whole interval after
        its last fire, skipping missed periods while the app was closed."""
        now = now if now is not None else time.time()
        if self.kind == "once":
            return self.at if not self.done else 0.0
        step = self.interval * (86400.0 if self.kind == "daily" else 604800.0)
        if not self.at:
            return 0.0
        if not self.last_run:
            if self.at <= now:
                return now
            if self.kind == "weekly" and self.weekday >= 0:
                # roll the anchor forward to the chosen weekday if the
                # saved anchor isn't on it (user picked "every Monday"
                # but anchored on a Thursday)
                lt = time.localtime(self.at)
                delta = (self.weekday - lt.tm_wday) % 7
                if delta:
                    rolled = self.at + delta * 86400.0
                    return rolled if rolled > now else now
            return self.at
        t = self.at
        while t <= now:
            t += step
        if self.kind == "weekly" and self.weekday >= 0:
            # keep landing on the chosen weekday even across DST/clock jumps
            while time.localtime(t).tm_wday != self.weekday:
                t += 86400.0
        return t


@dataclass
class UsageState:
    """Approximate per-model usage: what Groq tells us in x-ratelimit
    headers + usage blocks. Groq's actual limits depend on your plan/org
    and are only knowable per-response, so these are ESTIMATES:
    - tokens_used/requests_used: cumulative counts this device has made
    - remaining/limit/reset: from the LAST response's headers (a rolling
      window snapshot, refreshed after every reply)"""
    model: str = ""
    tokens_used: int = 0
    requests_used: int = 0
    limit_requests: int = 0
    limit_tokens: int = 0
    remaining_requests: int = 0
    remaining_tokens: int = 0
    reset_requests: float = 0.0     # epoch seconds of the last-seen reset
    reset_tokens: float = 0.0
    updated: float = 0.0

    def to_dict(self) -> dict:
        return {"model": self.model, "tokens_used": self.tokens_used,
                "requests_used": self.requests_used,
                "limit_requests": self.limit_requests,
                "limit_tokens": self.limit_tokens,
                "remaining_requests": self.remaining_requests,
                "remaining_tokens": self.remaining_tokens,
                "reset_requests": self.reset_requests,
                "reset_tokens": self.reset_tokens, "updated": self.updated}

    @classmethod
    def from_dict(cls, d: dict) -> "UsageState":
        u = cls(model=str(d.get("model", "")))
        for k in ("tokens_used", "requests_used", "limit_requests", "limit_tokens",
                  "remaining_requests", "remaining_tokens"):
            try:
                setattr(u, k, int(d.get(k) or 0))
            except (TypeError, ValueError):
                pass
        for k in ("reset_requests", "reset_tokens", "updated"):
            try:
                setattr(u, k, float(d.get(k) or 0))
            except (TypeError, ValueError):
                pass
        return u


class UsageTracker:
    """Persists usage.json (all models) and records data pulled from Groq
    responses: rate-limit headers come on every response; the usage block
    (prompt+completion tokens) arrives with the final SSE chunk."""

    def __init__(self, store: "Store") -> None:
        self.store = store

    def _path(self) -> Path:
        return self.store.dir / "usage.json"

    def load_all(self) -> dict:
        try:
            raw = json.loads(self._path().read_text("utf-8"))
            return {k: UsageState.from_dict(v) for k, v in raw.items()
                    if isinstance(v, dict)} if isinstance(raw, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def save_all(self, data: dict) -> None:
        self.store._save(self._path(),
                         json.dumps({k: v.to_dict() for k, v in data.items()},
                                    ensure_ascii=False, indent=1))

    def get(self, model: str) -> UsageState:
        allu = self.load_all()
        return allu.get(model) or UsageState(model=model)

    def record(self, model: str, *, prompt_tokens: int = 0, completion_tokens: int = 0,
               headers: Optional[dict] = None,
               count_request: bool = True) -> UsageState:
        """Add one response's usage + apply the latest rate-limit snapshot.

        count_request=False is used for the header-only snapshot that fires
        on connect: it refreshes the window numbers but is NOT a request
        and adds no tokens."""
        allu = self.load_all()
        u = allu.get(model) or UsageState(model=model)
        if count_request:
            u.tokens_used += int(prompt_tokens + completion_tokens)
            u.requests_used += 1
        u.updated = time.time()
        h = headers or {}
        def _i(name: str) -> Optional[int]:
            raw = h.get(name)
            try:
                return int(raw) if raw is not None else None
            except (TypeError, ValueError):
                return None
        # Groq sends x-ratelimit-*-remaining / -limit / -reset headers
        v = _i("x-ratelimit-remaining-requests")
        if v is not None:
            u.remaining_requests = v
        v = _i("x-ratelimit-remaining-tokens")
        if v is not None:
            u.remaining_tokens = v
        v = _i("x-ratelimit-limit-requests")
        if v is not None:
            u.limit_requests = v
        v = _i("x-ratelimit-limit-tokens")
        if v is not None:
            u.limit_tokens = v
        # reset headers are durations ("1m23s", "2h", "30s") — parse to epoch
        def _reset(name: str, attr: str) -> None:
            raw = h.get(name)
            if not raw:
                return
            secs = _parse_duration(str(raw))
            if secs is not None:
                setattr(u, attr, time.time() + secs)
        _reset("x-ratelimit-reset-requests", "reset_requests")
        _reset("x-ratelimit-reset-tokens", "reset_tokens")
        allu[model] = u
        self.save_all(allu)
        return u


def _parse_duration(raw: str) -> Optional[float]:
    """'2h45m30s' / '30s' / '1m' → seconds."""
    raw = (raw or "").strip().lower()
    if not raw:
        return None
    if raw.replace(".", "").replace(",", "").isdigit():
        return float(raw.replace(",", "."))
    total = 0.0
    num = ""
    for ch in raw:
        if ch.isdigit() or ch in ".,.-":
            num += ch
        else:
            if not num:
                return None
            val = float(num.replace(",", "."))
            unit = ch
            total += val * {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit, 0)
            num = ""
    return total if total > 0 else None


def _parse_reset_to_epoch(raw: Optional[str]) -> Optional[float]:
    """Some servers send a UTC timestamp instead of a duration."""
    if not raw:
        return None
    try:
        v = float(str(raw))
        # epoch-style reset (Groq uses durations, but be tolerant)
        return v if v > 10_000_000_000 else (time.time() + v if v >= 0 else None)
    except ValueError:
        return None


# ================================================================== scheduler
async def run_scheduled_reply(store: "Store", prefs: "Prefs", chat: "Chat",
                              text: str, *, on_delta=None) -> "Msg":
    """Append `text` to `chat` and stream the AI reply — without any UI.
    Used by the scheduler: works whether or not the chat is open. If
    `on_delta` is given it is called (throttled by the caller) with the
    assistant Msg after each text delta so an open chat can repaint."""
    user_msg = Msg(role="user", content=text)
    ai_msg = Msg(role="assistant", content="", model=prefs.model or DEFAULT_MODEL)
    chat.messages += [user_msg, ai_msg]
    if not chat.title:
        chat.title = text[:48]
    store.save_chat(chat)
    # queued messages are never part of the API history (see ChatScreen._stream)
    history = [{"role": m.role, "content": m.content}
               for m in chat.messages
               if m is not ai_msg and not m.error and not m.queued]
    buf = ""
    model = prefs.model or DEFAULT_MODEL

    def _on_usage(pt: int, ct: int, headers: dict, count_request: bool = True) -> None:
        try:
            store.usage.record(model, prompt_tokens=pt, completion_tokens=ct,
                               headers=headers, count_request=count_request)
        except Exception:  # noqa: BLE001
            pass

    try:
        api_messages = build_api_messages(prefs, chat.system_prompt, history)

        def _on_delta(_d: str, full: str) -> None:
            ai_msg.content = full
            if on_delta is not None:
                on_delta(ai_msg)

        res = await run_completion(
            api_key=prefs.api_key, model=model, messages=api_messages,
            base_url=prefs.base_url or GROQ_BASE, max_tokens=prefs.max_tokens,
            temperature=prefs.temperature, usage_callback=_on_usage,
            on_delta=_on_delta,
        )
        ai_msg.content = res["content"]
        if res["aborted"]:
            ai_msg.content = (res["content"] + "\n\n*(stopped)*").strip()
        elif res["error"] is not None:
            ai_msg.error = True
            ai_msg.content = f"⚠️ {res['error'].message}"
    except Exception as ex:  # noqa: BLE001
        ai_msg.error = True
        ai_msg.content = f"⚠️ {ex}"
    finally:
        if not ai_msg.content and not ai_msg.error:
            ai_msg.content = "(empty reply)"
        store.save_chat(chat)
    return ai_msg


def fmt_next_run(epoch: float, now: Optional[float] = None) -> str:
    """Human label for a schedule's next fire time."""
    if not epoch:
        return "—"
    now = now if now is not None else time.time()
    secs = epoch - now
    if secs < 0:
        return "overdue"
    if secs < 90:
        return f"in {int(secs)}s"
    if secs < 5400:
        return f"in {int(secs // 60)}m"
    if secs < 129600:
        h = secs / 3600
        return f"in {h:.1f}h" if h < 10 else f"in {int(h)}h"
    lt = time.localtime(epoch)
    if secs < 86400 * 6:
        return time.strftime("%a %H:%M", lt)
    return time.strftime("%d %b %H:%M", lt)


class Scheduler:
    """Fires Schedule entries due to run.

    Persistence model: schedules live in schedules.json; while the app is
    OPEN this loop fires them at the right time. If the app was CLOSED when
    a schedule came due, the catch-up pass on next launch fires it once and
    (for recurring kinds) rolls the anchor to the next future slot.

    `clock` is injectable for tests: any zero-arg callable returning epoch
    seconds. Production uses time.time; tests pass a fake so ticks and
    catch-up scenarios run instantly (no real sleeps)."""

    TICK = 20.0          # seconds between checks

    def __init__(self, app: "TakApp", clock=None) -> None:
        self.app = app
        self.clock = clock or time.time
        self.busy_chats: set = set()    # chat ids with a live (headless) stream
        self._task = None

    def _now(self) -> float:
        return self.clock()

    # -------------------------------------------------------------- firing
    async def _fire(self, sch: Schedule, *, manual: bool = False) -> str:
        """Send one scheduled message. Returns "ok" | "nokey" | "busy" |
        "nochat" | "error:<msg>" so callers can report honestly."""
        app = self.app
        store = app.store
        chat = store.load_chat(sch.chat_id) if sch.chat_id else None
        if chat is None:                       # target chat was deleted
            sch.enabled = False
            store.upsert_schedule(sch)
            return "nochat"
        if not app.prefs.api_key:
            return "nokey"                     # retry on a later tick
        # if the user is streaming in this chat in the UI, retry next tick
        # (a manual Run now waits too — sending two streams into one chat
        # would interleave them)
        cs = app.chat_screen
        if cs is not None and cs.chat.id == chat.id and cs.streaming:
            return "busy"
        if chat.id in self.busy_chats:
            return "busy"
        self.busy_chats.add(chat.id)
        outcome = "ok"
        try:
            viewing = cs is not None and cs.chat.id == chat.id

            def _on_delta(ai_msg: Msg) -> None:
                cs2 = app.chat_screen
                if (cs2 is not None and cs2.chat.id == chat.id
                        and not cs2.streaming):
                    cs2._paint_streaming(ai_msg)

            try:
                await run_scheduled_reply(store, app.prefs, chat, sch.message,
                                          on_delta=_on_delta)
            except Exception as ex:  # noqa: BLE001
                outcome = f"error:{ex}"
            finally:
                # refresh UI if the target chat is open (or the list page)
                cs3 = app.chat_screen
                if cs3 is not None and cs3.chat.id == chat.id and not cs3.streaming:
                    cs3.rebuild()
                    try:
                        cs3._scroll_bottom()
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        app.page.update()
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    app.refresh_chat_list()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            self.busy_chats.discard(chat.id)
        # advance the schedule AFTER the attempt (success or error — the
        # error bubble lands in the chat so nothing fails silently)
        if outcome == "ok":
            sch.last_run = self._now()
            if sch.kind == "once":
                sch.done = True
            else:
                step = sch.interval * (86400.0 if sch.kind == "daily" else 604800.0)
                t = sch.at
                now = self._now()
                while t <= now:
                    t += step
                if sch.kind == "weekly" and sch.weekday >= 0:
                    while time.localtime(t).tm_wday != sch.weekday:
                        t += 86400.0
                sch.at = t
            store.upsert_schedule(sch)
        # if the open chat now has queued messages, hand them over
        cs4 = app.chat_screen
        if (cs4 is not None and cs4.chat.id == chat.id and not cs4.streaming
                and cs4._queued_count()):
            cs4._drain_queue()
        return outcome

    async def check(self, *, catchup: bool = False) -> tuple[int, int]:
        """Fire everything due. Returns (sent, failed) counts; expired
        one-time schedules are marked done without sending."""
        now = self._now()
        sent = failed = 0
        expiry = max(0.0, getattr(self.app.prefs, "overdue_expire_hours", 24.0)) * 3600.0
        for sch in self.app.store.load_schedules():
            if not sch.enabled or sch.done or sch.expired:
                continue
            nxt = sch.next_run(now)
            if not nxt or nxt > now:
                continue
            if sch.kind == "once" and expiry and now - sch.at > expiry:
                # too late to be useful — mark it missed instead of sending
                # a stale message days after the fact
                sch.expired = True
                self.app.store.upsert_schedule(sch)
                continue
            out = await self._fire(sch)
            out = out or "ok"     # overridden _fire (tests) → assume sent
            if out in ("nokey", "busy", "nochat"):
                failed += 1        # not sent now; will retry or user must act
            elif out.startswith("error"):
                failed += 1
            else:
                sent += 1
        return sent, failed

    # -------------------------------------------------------------- loop
    async def run(self) -> None:
        # catch-up pass: anything that came due while the app was closed
        try:
            sent, failed = await self.check(catchup=True)
            app = self.app
            if sent and not failed:
                toast(app.page, f"{sent} scheduled message{'s' if sent != 1 else ''} sent")
            elif sent or failed:
                bits = [f"{sent} sent"] if sent else []
                if failed:
                    bits.append(f"{failed} failed — see chats")
                toast(app.page, ", ".join(bits))
            # no-key warning: schedules exist but nothing can fire
            try:
                waiting = [s for s in app.store.load_schedules()
                           if s.enabled and not s.done and not s.expired]
                if waiting and not app.prefs.api_key:
                    n = len(waiting)
                    toast(app.page, f"{n} schedule{'s' if n != 1 else ''} waiting — "
                                     f"add your Groq API key", error=True)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
        while True:
            await asyncio.sleep(self.TICK)
            try:
                await self.check()
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self.run())

    async def run_now(self, sch: Schedule) -> str:
        """Manual 'Run now' from the schedules page. Fires even a paused
        schedule (the user asked for it) but does NOT re-enable it; the
        card status makes clear the schedule stays paused."""
        return await self._fire(sch, manual=True)


# ================================================================== storage
def data_dir() -> Path:
    """App-private data dir. On Android: FLET_APP_STORAGE_DATA (set by the
    Flet runtime). On desktop: ~/.takgroq."""
    base = os.environ.get("FLET_APP_STORAGE_DATA") or str(Path.home() / ".takgroq")
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write(path: Path, text: str, private: bool = True) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def safe_id(cid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", cid or "none")


class Store:
    """Local persistence: prefs.json + chats/<id>.json. Atomic writes only.
    The API key never leaves the device (no export, no logs)."""

    def __init__(self) -> None:
        self.dir = data_dir()
        self.chats_dir = self.dir / "chats"
        self.chats_dir.mkdir(parents=True, exist_ok=True)
        self.prefs_path = self.dir / "prefs.json"
        self.folders_path = self.dir / "folders.json"
        self.schedules_path = self.dir / "schedules.json"
        self.templates_path = self.dir / "templates.json"
        self.workspaces_dir = self.dir / "workspaces"    # v1.6 plugin files
        self.workspaces_dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Chat] = {}
        self.usage = UsageTracker(self)

    # ---------------------------------------------------------- templates
    def load_templates(self) -> list[Template]:
        try:
            raw = json.loads(self.templates_path.read_text("utf-8"))
            items = raw if isinstance(raw, list) else raw.get("templates", [])
            out = [Template.from_dict(x) for x in items if isinstance(x, dict)]
        except (OSError, ValueError, TypeError):
            out = []
        out.sort(key=lambda t: -t.created)
        return out

    def save_templates(self, templates: list[Template]) -> None:
        self._save(self.templates_path,
                   json.dumps({"templates": [t.to_dict() for t in templates]},
                              ensure_ascii=False, indent=1))

    def upsert_template(self, tpl: Template) -> None:
        templates = self.load_templates()
        for i, t in enumerate(templates):
            if t.id == tpl.id:
                templates[i] = tpl
                break
        else:
            templates.append(tpl)
        self.save_templates(templates)

    def delete_template(self, tid: str) -> None:
        self.save_templates([t for t in self.load_templates() if t.id != tid])

    # ---------------------------------------------------------- search
    def search_chats(self, query: str, *, folder_id: str = "") -> list[dict]:
        """Case-insensitive full-text search over titles + message bodies.

        Returns [{'chat': Chat(summary), 'hits': [{'role','content','ts',
        'snippet'}], 'score': int}] sorted best-first. Pure logic — no UI —
        so it is unit-testable without a flet session."""
        query = (query or "").strip().lower()
        if not query:
            return []
        results: dict[str, dict] = {}
        for f in self.chats_dir.glob("*.json"):
            try:
                d = json.loads(f.read_text("utf-8"))
            except (OSError, ValueError, TypeError):
                continue
            fid = str(d.get("folder_id") or "")
            if folder_id and fid != folder_id:
                continue
            cid = str(d.get("id") or f.stem)
            title = str(d.get("title") or "")
            t_title = title.lower().count(query)
            hits: list[dict] = []
            t_body = 0
            for msg in d.get("messages", []):
                if not isinstance(msg, dict):
                    continue
                content = str(msg.get("content") or "")
                low = content.lower()
                n = low.count(query)
                if not n:
                    continue
                t_body += n
                # first-match context: 48 chars around the first occurrence
                idx = low.find(query)
                start = max(0, idx - 48)
                snippet = content[start:start + 110].replace("\n", " ")
                if start > 0:
                    snippet = "…" + snippet
                hits.append({"role": str(msg.get("role") or "user"),
                             "content": content, "ts": float(msg.get("ts") or 0),
                             "count": n, "snippet": snippet})
            if t_title or t_body:
                results[cid] = {
                    "chat": Chat(id=cid, title=title,
                                 created=float(d.get("created") or 0),
                                 updated=float(d.get("updated") or 0),
                                 folder_id=fid,
                                 pinned=bool(d.get("pinned"))),
                    "hits": hits, "score": t_title * 3 + t_body,
                }
        out = list(results.values())
        out.sort(key=lambda r: (-r["chat"].pinned, -r["score"], -r["chat"].updated))
        return out

    # ---------------------------------------------------------- backup
    def export_backup(self) -> str:
        """One JSON document with everything EXCEPT the API key (it never
        leaves the device). Format: {'app':…, 'version':…, 'exported':…,
        'prefs': {...}, 'folders': […], 'schedules': […], 'templates': […],
        'chats': {cid: chat_dict}}."""
        prefs = json.loads(json.dumps(asdict(self.prefs), ensure_ascii=False))
        prefs.pop("api_key", None)
        chats: dict = {}
        for f in self.chats_dir.glob("*.json"):
            try:
                d = json.loads(f.read_text("utf-8"))
            except (OSError, ValueError, TypeError):
                continue
            if isinstance(d, dict) and d.get("id"):
                chats[str(d["id"])] = d
        doc = {
            "app": APP_NAME, "version": APP_VERSION,
            "exported": time.time(),
            "prefs": prefs,
            "folders": [f.to_dict() for f in self.load_folders()],
            "schedules": [s.to_dict() for s in self.load_schedules()],
            "templates": [t.to_dict() for t in self.load_templates()],
            "chats": chats,
        }
        return json.dumps(doc, ensure_ascii=False, indent=1)

    def import_backup(self, doc: dict, *, mode: str = "merge") -> dict:
        """Restore from export_backup() output. mode: 'merge' keeps local
        state and adds missing items (id conflicts: local wins);
        'overwrite' wipes chats/folders/schedules/templates first (prefs
        are still merged field-by-field so the key isn't lost). The API key
        in the imported prefs is IGNORED either way. Returns counts."""
        if not isinstance(doc, dict) or doc.get("app") not in (None, APP_NAME):
            raise ValueError("Not a TakGroq backup file")
        # ---- prefs (never overwrite the key with an imported one)
        imported_prefs = doc.get("prefs")
        if isinstance(imported_prefs, dict):
            sanitized = dict(imported_prefs)
            sanitized.pop("api_key", None)
            merged = Prefs.from_dict({**json.loads(
                json.dumps(asdict(self.prefs), ensure_ascii=False)), **sanitized})
            merged.api_key = self.prefs.api_key
            merged.onboarded = self.prefs.onboarded
            self.prefs = merged
            self.save_prefs()
        if mode == "overwrite":
            for c in self.list_chats():
                self.delete_chat(c.id)
            self.save_folders([])
            self.save_schedules([])
            self.save_templates([])
            self._cache.clear()
        counts = {"chats": 0, "folders": 0, "schedules": 0, "templates": 0,
                  "messages": 0}
        # ---- chats
        existing = {c.id for c in self.list_chats()}
        for cid, cd in (doc.get("chats") or {}).items():
            if not isinstance(cd, dict):
                continue
            if mode == "merge" and cid in existing:
                continue
            chat = Chat.from_dict(cd)
            chat.id = str(cid)
            self.save_chat(chat)
            self._cache.pop(chat.id, None)
            counts["chats"] += 1
            counts["messages"] += len(chat.messages)
        # ---- folders
        existing_f = {f.id for f in self.load_folders()}
        for fd in (doc.get("folders") or []):
            if not isinstance(fd, dict):
                continue
            folder = Folder.from_dict(fd)
            if mode == "merge" and folder.id in existing_f:
                continue
            folders = self.load_folders()
            folders = [x for x in folders if x.id != folder.id] + [folder]
            self.save_folders(folders)
            counts["folders"] += 1
        # ---- schedules
        existing_s = {s.id for s in self.load_schedules()}
        for sd in (doc.get("schedules") or []):
            if not isinstance(sd, dict):
                continue
            sch = Schedule.from_dict(sd)
            if mode == "merge" and sch.id in existing_s:
                continue
            self.upsert_schedule(sch)
            counts["schedules"] += 1
        # ---- templates
        existing_t = {t.id for t in self.load_templates()}
        for td in (doc.get("templates") or []):
            if not isinstance(td, dict):
                continue
            tpl = Template.from_dict(td)
            if mode == "merge" and tpl.id in existing_t:
                continue
            self.upsert_template(tpl)
            counts["templates"] += 1
        return counts

    # -------------------------------------------------------- schedules
    def load_schedules(self) -> list[Schedule]:
        try:
            raw = json.loads(self.schedules_path.read_text("utf-8"))
            items = raw if isinstance(raw, list) else raw.get("schedules", [])
            out = [Schedule.from_dict(x) for x in items if isinstance(x, dict)]
        except (OSError, ValueError, TypeError):
            out = []
        out.sort(key=lambda s: (s.done, s.next_run() or 1e18))
        return out

    def save_schedules(self, schedules: list[Schedule]) -> None:
        self._save(self.schedules_path,
                   json.dumps({"schedules": [s.to_dict() for s in schedules]},
                              ensure_ascii=False, indent=1))

    def upsert_schedule(self, sch: Schedule) -> None:
        schedules = self.load_schedules()
        for i, s in enumerate(schedules):
            if s.id == sch.id:
                schedules[i] = sch
                break
        else:
            schedules.append(sch)
        self.save_schedules(schedules)

    def delete_schedule(self, sid: str) -> None:
        self.save_schedules([s for s in self.load_schedules() if s.id != sid])

    # ---------------------------------------------------------- folders
    def load_folders(self) -> list[Folder]:
        try:
            raw = json.loads(self.folders_path.read_text("utf-8"))
            items = raw if isinstance(raw, list) else raw.get("folders", [])
            out = [Folder.from_dict(x) for x in items if isinstance(x, dict)]
        except (OSError, ValueError, TypeError):
            out = []
        out.sort(key=lambda f: f.name.lower())
        return out

    def save_folders(self, folders: list[Folder]) -> None:
        self._save(self.folders_path,
                   json.dumps({"folders": [f.to_dict() for f in folders]},
                              ensure_ascii=False, indent=1))

    def create_folder(self, name: str) -> Folder:
        name = (name or "").strip() or "New folder"
        folders = self.load_folders()
        folder = Folder(id=uuid.uuid4().hex, name=name)
        folders.append(folder)
        self.save_folders(folders)
        return folder

    def rename_folder(self, fid: str, name: str) -> None:
        folders = self.load_folders()
        for f in folders:
            if f.id == fid:
                f.name = (name or "").strip() or f.name
        self.save_folders(folders)

    def delete_folder(self, fid: str) -> None:
        """Delete a folder; its chats move back to 'All chats' (folder_id='')."""
        folders = self.load_folders()
        self.save_folders([f for f in folders if f.id != fid])
        for c in self.list_chats():
            if c.folder_id == fid:
                c.folder_id = ""
                self.save_chat(c)

    def load_prefs(self) -> Prefs:
        try:
            return Prefs.from_dict(json.loads(self.prefs_path.read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            return Prefs()

    def save_prefs(self) -> None:
        self._save(self.prefs_path, json.dumps(asdict(self.prefs), ensure_ascii=False, indent=1))

    def _save(self, path: Path, text: str) -> None:
        atomic_write(path, text)

    def _chat_path(self, cid: str) -> Path:
        return self.chats_dir / (safe_id(cid) + ".json")

    def workspace_for(self, chat_id: str) -> Path:
        """Per-chat sandboxed dir for plugin file tools."""
        ws = self.workspaces_dir / safe_id(chat_id)
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def load_chat(self, cid: str) -> Optional[Chat]:
        if cid in self._cache:
            return self._cache[cid]
        try:
            chat = Chat.from_dict(json.loads(self._chat_path(cid).read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            return None
        self._cache[cid] = chat
        return chat

    def save_chat(self, chat: Chat) -> None:
        chat.updated = time.time()
        self._save(self._chat_path(chat.id), json.dumps(chat.to_dict(), ensure_ascii=False))
        self._cache[chat.id] = chat

    def delete_chat(self, cid: str) -> None:
        self._cache.pop(cid, None)
        try:
            self._chat_path(cid).unlink()
        except FileNotFoundError:
            pass

    def list_chats(self, folder_id: str = "") -> list[Chat]:
        """Chat summaries (no messages), optionally filtered by folder
        ("" = all chats). Sorted pinned-first, newest-updated-first."""
        out: list[Chat] = []
        for f in self.chats_dir.glob("*.json"):
            try:
                d = json.loads(f.read_text("utf-8"))
                fid = str(d.get("folder_id") or "")
                if folder_id and fid != folder_id:
                    continue
                c = Chat(id=str(d.get("id") or f.stem),
                         title=str(d.get("title") or "New chat"),
                         created=float(d.get("created") or 0),
                         updated=float(d.get("updated") or 0),
                         system_prompt=str(d.get("system_prompt") or ""),
                         pinned=bool(d.get("pinned")),
                         folder_id=fid)
                out.append(c)
            except (OSError, ValueError, TypeError):
                continue
        out.sort(key=lambda c: (not c.pinned, -c.updated))
        return out

    def chat_folder_name(self, folder_id: str) -> str:
        for f in self.load_folders():
            if f.id == folder_id:
                return f.name
        return ""

    def export_markdown(self, chat: Chat) -> str:
        lines = [f"# {chat.title}", ""]
        for m in chat.messages:
            who = "## You" if m.role == "user" else "## TakGroq"
            tag = " *(edited)*" if m.edited else ""
            lines += [f"{who}{tag}", "", m.content, ""]
        return "\n".join(lines)

    # attr wired by TakApp.__init__:
    prefs: Prefs = None  # type: ignore[assignment]


# ================================================================== Groq client
class GroqError(Exception):
    def __init__(self, message: str, kind: str = "error",
                 retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind            # error | auth | rate | network | aborted
        self.retry_after = retry_after   # seconds until the limit resets (429)


def _parse_reset_seconds(raw: str) -> Optional[float]:
    """'1.2s' / '12ms' / '30' → seconds (float); None if unparseable."""
    if raw is None:
        return None
    t = str(raw).strip().lower()
    try:
        if t.endswith("ms"):
            return float(t[:-2]) / 1000.0
        if t.endswith("s"):
            return float(t[:-1])
        return float(t)
    except (ValueError, TypeError):
        return None


def _friendly_error(status: int, body: str,
                    headers: Optional[dict] = None) -> GroqError:
    """Groq HTTP error -> short actionable message."""
    msg = ""
    try:
        obj = json.loads(body)
        e = obj.get("error", obj)
        msg = str((e.get("message") if isinstance(e, dict) else e) or "")[:300]
    except (ValueError, TypeError):
        msg = body[:300]
    if status == 401:
        return GroqError("Invalid API key. Check it in Settings — console.groq.com/keys.", "auth")
    if status == 403:
        return GroqError("Groq refused the request (403). The key may lack access to this "
                         "model, or your network/region is blocked.", "auth")
    if status == 404:
        return GroqError("Model not found — it may be deprecated. Pick another model.", "error")
    if status == 429:
        # how long until the limit resets? Groq reports it in the error JSON
        # (error.retry_after, seconds) and/or response headers.
        wait = None
        try:
            if isinstance(e, dict):
                wait = _parse_reset_seconds(e.get("retry_after"))
        except Exception:  # noqa: BLE001
            pass
        if wait is None:
            wait = _parse_reset_seconds(headers.get("retry-after") if headers
                                        else None)
        if wait is None and headers:
            wait = _parse_reset_seconds(headers.get("x-ratelimit-reset-requests")
                                        or headers.get("x-ratelimit-reset-tokens"))
        return GroqError("Rate limit reached. Wait a moment or pick a smaller "
                         "model.", "rate", retry_after=wait)
    if status >= 500:
        return GroqError("Groq server error — try again in a moment.", "error")
    return GroqError(msg or f"Request failed (HTTP {status}).", "error")


async def groq_list_models(api_key: str, base_url: str = GROQ_BASE) -> list[tuple[str, str]]:
    """[(model_id, description)] from GET /models. Raises GroqError."""
    url = (base_url or GROQ_BASE).rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}",
                                                "User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    loop = asyncio.get_running_loop()

    def _fetch() -> bytes:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()

    try:
        raw = await loop.run_in_executor(None, _fetch)
        obj = json.loads(raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise _friendly_error(e.code, e.read().decode("utf-8", "replace")) from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise GroqError(f"Can't reach Groq — check your connection. ({e})", "network") from e
    data = obj.get("data", []) if isinstance(obj, dict) else []
    out = [(str(m.get("id", "")), str(m.get("description", "") or "")) for m in data if m.get("id")]
    if not out:
        raise GroqError("Groq returned an empty model list.", "error")
    return out


async def groq_tts_speech(api_key: str, text: str, *, voice: str = DEFAULT_TTS_VOICE,
                          model: str = DEFAULT_TTS_MODEL,
                          base_url: str = GROQ_BASE,
                          speed: float = 1.0) -> bytes:
    """Synthesize speech with Groq's OpenAI-compatible /audio/speech
    endpoint. Uses the SAME key as chat — no extra signup. Returns WAV
    bytes. Raises GroqError('rate'|'auth'|'network'|'error') on failure."""
    text = (text or "").strip()[:TTS_MAX_CHARS]
    if not text:
        raise GroqError("Nothing to speak.", "error")
    url = (base_url or GROQ_BASE).rstrip("/") + "/audio/speech"
    body = json.dumps({"model": model, "input": text, "voice": voice,
                       "response_format": "wav",
                       "speed": min(4.0, max(0.25, float(speed or 1.0)))}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
    })
    loop = asyncio.get_running_loop()

    def _fetch() -> bytes:
        with urllib.request.urlopen(req, timeout=TTS_TIMEOUT) as r:
            return r.read()

    try:
        return await loop.run_in_executor(None, _fetch)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            raw = ""
        raise _friendly_error(e.code, raw) from e
    except (urllib.error.URLError, OSError) as e:
        raise GroqError(f"Can't reach Groq — check your connection. ({e})",
                        "network") from e


async def groq_complete_text(api_key: str, prompt: str, *,
                             model: str = DEFAULT_MODEL,
                             base_url: str = GROQ_BASE,
                             max_tokens: int = 32,
                             temperature: float = 0.3) -> str:
    """Small non-streaming completion (used for auto-titles). Returns '' on
    any failure — a missing title must never break a chat."""
    url = (base_url or GROQ_BASE).rstrip("/") + "/chat/completions"
    body = json.dumps({"model": model, "temperature": temperature,
                       "max_tokens": max_tokens, "stream": False,
                       "messages": [{"role": "system", "content": prompt[0]},
                                    {"role": "user", "content": prompt[1]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
    })
    loop = asyncio.get_running_loop()

    def _fetch() -> bytes:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()

    try:
        raw = await loop.run_in_executor(None, _fetch)
        obj = json.loads(raw.decode("utf-8", "replace"))
        choices = obj.get("choices") or []
        if choices:
            return str((choices[0].get("message") or {}).get("content") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


async def auto_title_chat(store: "Store", prefs: "Prefs", chat: "Chat") -> str:
    """Ask the model for a 3-6 word title after the first exchange.
    Only fires for untitled chats; the title is capped and stored. No-op
    when disabled in prefs or on any error."""
    if not getattr(prefs, "auto_title", True):
        return ""
    if (chat.title or "").strip() or len(chat.messages) < AUTO_TITLE_TRIGGER:
        return ""
    if not prefs.api_key:
        return ""
    convo = "\n".join(f"{m.role}: {m.content[:400]}" for m in chat.messages[:4])
    title = await groq_complete_text(
        prefs.api_key, (AUTO_TITLE_SYSTEM, convo),
        model=prefs.model or DEFAULT_MODEL, base_url=prefs.base_url or GROQ_BASE)
    title = title.strip().strip('"').strip("'").strip(".!?:;").strip()[:48]
    if title:
        chat.title = title
        try:
            store.save_chat(chat)
        except Exception:  # noqa: BLE001
            pass
    return title


def build_api_messages(prefs: Prefs, chat_system_prompt: str,
                       history: list[dict]) -> list[dict]:
    """Messages array for one API call: system prompt (per-chat override or
    global) + the personalization block + capped history."""
    system = (chat_system_prompt or prefs.system_prompt or "").strip()
    blocks: list[str] = [system] if system else []

    if prefs.personalization_enabled:
        facts: list[str] = []
        if prefs.nickname.strip():
            facts.append(f"The user's preferred name is \"{prefs.nickname.strip()}\" — use it.")
        for key, label, _hint in ABOUT_FIELDS:
            v = str((prefs.about or {}).get(key, "")).strip()
            if v:
                facts.append(f"{label}: {v}")
        s = prefs.style or {}
        tone = str(s.get("tone", "auto")).strip()
        if tone and tone != "auto":
            facts.append(f"Reply with a {tone} tone.")
        length = str(s.get("length", "auto")).strip()
        if length and length != "auto":
            facts.append(f"Preferred reply length: {length}.")
        formality = str(s.get("formality", "auto")).strip()
        if formality and formality != "auto":
            facts.append(f"Formality level: {formality}.")
        language = str(s.get("language", "auto")).strip()
        if language and language != "auto":
            facts.append(f"Always write your replies in {language}.")
        if facts:
            blocks.append("About the user (applies to every reply):\n"
                         + "\n".join(f"- {f}" for f in facts))

    out: list[dict] = []
    if blocks:
        out.append({"role": "system", "content": "\n\n".join(blocks)})
    sliced = history[-MAX_HISTORY:]
    # tool results must follow their assistant tool_calls message — never
    # let the slice orphan them at the front
    while sliced and sliced[0].get("role") == "tool":
        sliced.pop(0)
    out.extend(sliced)
    return out



# ================================================================== streaming
async def groq_stream_chat(
    api_key: str,
    model: str,
    messages: list[dict],
    *,
    base_url: str = GROQ_BASE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.7,
    stop: Optional[asyncio.Event] = None,
    usage_callback=None,
    tools: Optional[list] = None,
) -> AsyncIterator[tuple]:
    """Yield EVENTS from Groq's OpenAI-compatible endpoint:

      ("delta", text)                     — a piece of the answer
      ("finish", "stop"|"length"|…)       — why the model stopped
      ("tool_calls", [calls])              — model wants tools executed
      (only to internal consumers) meta/usage still flow via callback

    Stdlib-only: the blocking HTTPS call runs in a worker thread; SSE lines
    flow through an asyncio Queue. A set `stop` event cancels mid-stream.
    usage_callback(prompt_tokens, completion_tokens, headers_dict) fires once
    when the response carries usage data (Groq puts it on the final chunk)
    and again with header-only info right after connect."""
    url = (base_url or GROQ_BASE).rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": temperature,
        # function calling (v1.6 plugins): sent only when tools are enabled
        **({"tools": tools} if tools else {}),
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
    })

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    DONE = object()

    def _worker() -> None:
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as r:
                if r.status >= 400:
                    raw = r.read().decode("utf-8", "replace")
                    queue.put_nowait(("err", _friendly_error(r.status, raw)))
                    return
                # rate-limit headers arrive with the response itself
                try:
                    queue.put_nowait(("meta", dict(r.headers)))
                except Exception:  # noqa: BLE001
                    pass
                buf = b""
                while True:
                    if stop is not None and stop.is_set():
                        break
                    chunk = r.read(2048)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        queue.put_nowait(("line", line.decode("utf-8", "replace")))
            queue.put_nowait(("end", None))
        except urllib.error.HTTPError as e:
            try:
                raw = e.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                raw = ""
            queue.put_nowait(("err", _friendly_error(
                e.code, raw, {str(k).lower(): str(v) for k, v in (e.headers or {}).items()})))
        except Exception as e:  # noqa: BLE001
            queue.put_nowait(("err", GroqError(f"Connection failed: {e}", "network")))

    loop.run_in_executor(None, _worker)

    aborted = False
    usage_fired = False
    resp_headers: dict = {}
    _tc_acc: dict[int, dict] = {}      # tool-call assembly (by index)
    try:
        while True:
            if stop is not None and stop.is_set():
                aborted = True
                break
            try:
                item = await asyncio.wait_for(queue.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            kind, payload = item
            if kind == "err":
                raise payload
            if kind == "end":
                break
            if kind == "meta":
                # response headers: snapshot the rate limits immediately.
                # count_request=False — the request count increments only
                # when the usage block arrives (else it would double-count)
                resp_headers = {str(k).lower(): str(v) for k, v in (payload or {}).items()}
                if usage_callback is not None:
                    try:
                        usage_callback(0, 0, resp_headers, count_request=False)
                    except Exception:  # noqa: BLE001
                        pass
                continue
            # ("line", str)
            line: str = payload
            if line.startswith("data:"):
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                if "error" in obj:
                    e = obj["error"]
                    msg = str((e.get("message") if isinstance(e, dict) else e) or "")[:300]
                    raise GroqError(msg or "Groq reported an error mid-stream.", "error")
                # final chunk carries usage (OpenAI-style "usage" or Groq's
                # "x_groq": {"usage": {...}})
                usage = obj.get("usage")
                if not usage and isinstance(obj.get("x_groq"), dict):
                    usage = obj["x_groq"].get("usage")
                if isinstance(usage, dict) and usage_callback is not None:
                    try:
                        pt = int(usage.get("prompt_tokens") or 0)
                        ct = int(usage.get("completion_tokens") or 0)
                        usage_callback(pt, ct, resp_headers)
                        usage_fired = True
                    except Exception:  # noqa: BLE001
                        pass
                choices = obj.get("choices") or []
                if not choices:
                    continue
                ch = choices[0] or {}
                delta = ch.get("delta") or {}
                text = delta.get("content")
                if text:
                    yield ("delta", text)
                # ---- tool calls: fragments arrive across chunks, assembled
                # by index into {id, name, arguments}
                for tc in (delta.get("tool_calls") or []):
                    idx = int(tc.get("index") or 0)
                    slot = _tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    fn = tc.get("function") or {}
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    if fn.get("name"):
                        slot["name"] = str(fn["name"])   # set, never accumulate
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
                # ---- finish reason
                fr = ch.get("finish_reason")
                if fr:
                    if fr == "tool_calls" and _tc_acc:
                        yield ("tool_calls", [dict(_tc_acc[i]) for i in sorted(_tc_acc)])
                    yield ("finish", str(fr))
    except GeneratorExit:
        raise
    finally:
        if aborted:
            raise GroqError("Stopped.", "aborted")


# ================================================== reply completion engine
async def _interruptible_sleep(seconds: float, stop: Optional[asyncio.Event],
                               on_status=None, template: str = "{n}s") -> bool:
    """Sleep in 1s steps; report remaining time via on_status. Returns True
    if `stop` was set during the wait (i.e. the user aborted)."""
    remaining = max(1, int(round(seconds)))
    for _ in range(remaining):
        if stop is not None and stop.is_set():
            return True
        if on_status is not None:
            try:
                on_status(template.format(n=remaining))
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(1.0)
    return stop is not None and stop.is_set()


async def run_completion(*, api_key: str, model: str, messages: list[dict],
                         base_url: str = GROQ_BASE,
                         max_tokens: int = DEFAULT_MAX_TOKENS,
                         temperature: float = 0.7,
                         stop: Optional[asyncio.Event] = None,
                         usage_callback=None,
                         on_delta=None, on_status=None,
                         tools: Optional[list] = None) -> dict:
    """Run ONE assistant turn to true completion — never stop mid-answer:

    1. finish_reason == "length" (max_tokens cut): automatically append a
       continuation round asking the model to pick up mid-sentence, until it
       finishes naturally, repeats DONE, or stops adding text (cap: rounds).
    2. HTTP 429 rate limit: wait out the reset window (live countdown via
       on_status), then RESUME — text already streamed is kept, the same
       request continues (cap: MAX_RATE_WAITS per reply).
    3. Network hiccup mid-stream: retry the request (cap: MAX_NET_RETRIES).

    on_delta(delta_text, full_so_far) fires for every token;
    on_status(text) fires while waiting/continuing, then once with "".
    Returns {"content", "tool_calls", "aborted", "error"}.
    """
    out = {"content": "", "tool_calls": [], "aborted": False, "error": None}
    base = list(messages)
    extra: list[dict] = []          # continuation history (assistant + nudge)
    buf = ""
    cont_round = 0
    rate_waits = 0
    net_retries = 0
    try:
        while True:
            reason = "stop"
            pending_calls: list = []
            try:
                async for ev in groq_stream_chat(
                        api_key=api_key, model=model, messages=base + extra,
                        base_url=base_url, max_tokens=max_tokens,
                        temperature=temperature, stop=stop,
                        usage_callback=usage_callback, tools=tools):
                    if ev[0] == "delta":
                        buf += ev[1]
                        out["content"] = buf
                        if on_delta is not None:
                            on_delta(ev[1], buf)
                    elif ev[0] == "finish":
                        reason = str(ev[1] or "stop")
                    elif ev[0] == "tool_calls":
                        pending_calls = list(ev[1])
            except GroqError as ex:
                if stop is not None and stop.is_set():
                    out["aborted"] = True
                    out["content"] = buf
                    return out
                if ex.kind == "rate" and rate_waits < MAX_RATE_WAITS:
                    rate_waits += 1
                    wait = min(ex.retry_after if ex.retry_after else 15.0,
                               RATE_WAIT_CAP)
                    if on_status is not None:
                        on_status(f"Rate limit reached — waiting for the "
                                  f"reset ({rate_waits}/{MAX_RATE_WAITS})…")
                    aborted = await _interruptible_sleep(
                        wait, stop, on_status,
                        "Rate limit — the reply resumes in {n}s…")
                    if aborted:
                        out["aborted"] = True
                        out["content"] = buf
                        return out
                    continue        # resume the SAME request
                if ex.kind == "network" and net_retries < MAX_NET_RETRIES:
                    net_retries += 1
                    if on_status is not None:
                        on_status(f"Connection hiccup — retrying "
                                  f"({net_retries}/{MAX_NET_RETRIES})…")
                    await asyncio.sleep(1.2 * net_retries)
                    continue
                out["error"] = ex
                out["content"] = buf
                return out

            net_retries = 0          # the request itself succeeded
            if pending_calls:
                out["content"] = buf
                out["tool_calls"] = pending_calls
                return out
            # model signalled it is done, or hit the length limit
            if (reason == "length" and buf.strip()
                    and cont_round < MAX_CONTINUATIONS
                    and "DONE" not in buf[-16:]
                    and not (stop is not None and stop.is_set())):
                cont_round += 1
                extra = extra + [
                    {"role": "assistant", "content": buf},
                    {"role": "user", "content": CONTINUE_NUDGE},
                ]
                if on_status is not None:
                    on_status("Hit the length limit — continuing the answer…")
                continue
            return out
    finally:
        if on_status is not None:
            on_status("")


# ================================================================== PLUGINS
# A plugin = a bundle of named tools the model can call (Groq function
# calling). The framework is deliberately small and strict:
#
#   ToolParam / ToolResult  — the wire contract
#   Tool                    — one action: name, params, danger, run()
#   Plugin                  — metadata + secrets schema + its tools
#   PluginManager           — registry, enable/secrets, OpenAI manifest,
#                              safe execution (executor + arg validation)
#
# Tools are SYNCHRONOUS (blocking IO is fine — they run in a worker thread)
# unless Tool.ui=True, which runs on the UI loop (device actions).
# Dangerous tools (external effects) require a per-call confirmation from
# the user before the manager is even asked to run them.

WS_FILE_CAP = 1_000_000        # 1 MB max per workspace file
WS_READ_CAP = 32_000           # 32 KB returned to the model per read
WEB_TEXT_CAP = 4_000           # chars of a fetched page given to the model
MAX_TOOL_HOPS = 6              # tool-calling rounds per reply
TOOLS_SYSTEM_NOTE = (
    "You can call tools (workspace files, web, GitHub, Gmail, device "
    "actions). Call a tool whenever it serves the user's request, then keep "
    "going from the results. Tool arguments must be complete and literal — "
    "never ask the user to run a tool you can run yourself. Keep file "
    "contents under 8000 characters per write.")


@dataclass(frozen=True)
class SecretSpec:
    """One credential a plugin needs (stored device-local in prefs)."""
    key: str
    label: str
    help: str = ""
    password: bool = True       # masked in the UI


@dataclass(frozen=True)
class ToolParam:
    name: str
    type: str = "string"        # string | number | boolean
    description: str = ""
    required: bool = True


@dataclass
class ToolResult:
    ok: bool
    output: str = ""
    data: dict = field(default_factory=dict)

    @classmethod
    def text(cls, output: str, **data) -> "ToolResult":
        return cls(ok=True, output=str(output), data=dict(data))

    @classmethod
    def error(cls, output: str) -> "ToolResult":
        return cls(ok=False, output=str(output))

    def short(self) -> str:
        """One compact line for tool cards."""
        line = " ".join(self.output.split())
        return line[:96] + ("…" if len(line) > 96 else "")


def _tools_unsupported(err_msg: str) -> bool:
    """Heuristic: did the API reject the tools parameter itself?"""
    m = str(err_msg or "").lower()
    return ("tool" in m or "function" in m) and (
        "not support" in m or "unsupported" in m or "does not exist" in m
        or "invalid type" in m or "invalid_request" in m)


class ToolContext:
    """Everything a tool may touch: the app, page, current chat, the chat's
    sandboxed workspace root, and this plugin's secrets. No store access —
    persistence flows through ChatScreen only."""
    __slots__ = ("app", "page", "chat", "ws_root", "secrets")

    def __init__(self, app=None, page=None, chat=None, ws_root=None,
                 secrets: Optional[dict] = None):
        self.app = app
        self.page = page
        self.chat = chat
        self.ws_root = ws_root
        self.secrets = dict(secrets or {})


class Tool:
    """One callable action. `run` must be pure Python: no UI, no flet calls
    (unless ui=True), raise nothing — return ToolResult.error instead."""
    name: str = ""
    description: str = ""
    params: tuple = ()
    danger: bool = False        # requires explicit user confirmation
    ui: bool = False            # runs on the UI loop, not a worker thread

    def run(self, ctx: ToolContext, **kwargs) -> ToolResult:  # pragma: no cover
        return ToolResult.error("Tool not implemented")

    def schema(self) -> dict:
        props = {p.name: ({"type": p.type} if p.type != "string"
                          else {"type": "string", "description": p.description})
                 for p in self.params}
        if props and all(p.type == "string" for p in self.params):
            props = {p.name: {"type": p.type, "description": p.description}
                     for p in self.params}
        return {"type": "object", "properties": props,
                "required": [p.name for p in self.params if p.required]}


class Plugin:
    """A bundle of tools + metadata + the credentials it needs."""
    id: str = ""
    name: str = ""
    icon: str = ft.Icons.EXTENSION
    description: str = ""
    version: str = "1.0.0"
    author: str = "TakGroq"
    default_on: bool = True
    secrets_schema: tuple = ()   # tuple[SecretSpec, ...]

    def tools(self) -> list[Tool]:  # pragma: no cover
        return []

    def missing_secrets(self, secrets: dict) -> list[str]:
        have = {k: str(v).strip() for k, v in (secrets or {}).items()}
        return [spec.key for spec in self.secrets_schema
                if not have.get(spec.key)]

    def test_connection(self, secrets: dict) -> tuple:  # pragma: no cover
        """(ok, message) — optional check shown in Settings."""
        return True, "No test needed"


def _ws_safe_path(root: Path, name: str) -> Optional[Path]:
    """Resolve `name` inside `root`, rejecting anything that escapes it
    (absolute paths, .., backslashes, NUL, symlinks pointing outside)."""
    if not name or not root:
        return None
    n = str(name).strip().replace("\\", "/")
    if not n or n.startswith(("/", "~")) or "\x00" in n:
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if ".." in parts or any(len(p) > 128 for p in parts):
        return None
    try:
        target = (root.joinpath(*parts)).resolve()
        root_res = root.resolve()
        if target != root_res and root_res not in target.parents:
            return None
    except (OSError, RuntimeError):
        return None
    return target


# ------------------------------------------------------------ workspace plugin
class _WsList(Tool):
    name = "list_files"
    description = ("List every file in this chat's private workspace, with "
                   "sizes. Use this before read_file to see what exists.")

    def run(self, ctx, **kw):
        root = ctx.ws_root
        try:
            files = sorted((p for p in root.iterdir() if p.is_file()),
                           key=lambda p: p.name.lower())
        except OSError as ex:
            return ToolResult.error(f"Workspace unavailable: {ex}")
        if not files:
            return ToolResult.text("The workspace is empty — nothing saved "
                                   "in this chat yet.")
        lines = [f"{p.name} ({p.stat().st_size:,} B)" for p in files]
        return ToolResult.text("\n".join(lines),
                               files=[p.name for p in files])


class _WsRead(Tool):
    name = "read_file"
    description = ("Read a text file from this chat's workspace. Returns "
                   "its full content (up to 32 KB).")
    params = (ToolParam("name", "string", "File name, e.g. notes.txt"),)

    def run(self, ctx, name="", **kw):
        target = _ws_safe_path(ctx.ws_root, str(name or ""))
        if target is None or not target.exists():
            return ToolResult.error(f"No file named \"{name}\" in this "
                                   f"workspace. Call list_files first.")
        try:
            text = target.read_text("utf-8", errors="replace")[:WS_READ_CAP]
        except OSError as ex:
            return ToolResult.error(f"Could not read the file: {ex}")
        return ToolResult.text(text or "(empty file)")


class _WsWrite(Tool):
    name = "write_file"
    description = ("Create or overwrite a text file in this chat's private "
                   "workspace (set append=true to add to an existing file). "
                   "Files stay on this device.")
    params = (ToolParam("name", "string", "File name, e.g. poem.txt"),
              ToolParam("content", "string", "Full file content"),
              ToolParam("append", "boolean", "Add to the end instead of "
                        "overwriting", required=False))

    def run(self, ctx, name="", content="", append=False, **kw):
        target = _ws_safe_path(ctx.ws_root, str(name or ""))
        if target is None:
            return ToolResult.error("That name is not allowed. Use a simple "
                                   "file name like \"notes.txt\".")
        data = str(content or "")
        if len(data.encode('utf-8', 'ignore')) > WS_FILE_CAP:
            return ToolResult.error(f"File too large — the cap is "
                                    f"{WS_FILE_CAP:,} bytes.")
        try:
            mode = "a" if append and target.exists() else "w"
            with target.open(mode, encoding="utf-8") as f:
                f.write(data)
            total = target.stat().st_size
        except OSError as ex:
            return ToolResult.error(f"Could not write the file: {ex}")
        verb = "appended to" if mode == "a" else "wrote"
        return ToolResult.text(f"Successfully {verb} \"{target.name}\" "
                               f"({total:,} bytes total).")


class _WsDelete(Tool):
    name = "delete_file"
    description = "Delete a file from this chat's workspace. Cannot be undone."
    danger = True
    params = (ToolParam("name", "string", "File to delete"),)

    def run(self, ctx, name="", **kw):
        target = _ws_safe_path(ctx.ws_root, str(name or ""))
        if target is None or not target.exists():
            return ToolResult.error(f"No file named \"{name}\".")
        try:
            target.unlink()
        except OSError as ex:
            return ToolResult.error(f"Could not delete: {ex}")
        return ToolResult.text(f"Deleted \"{target.name}\".")


class WorkspacePlugin(Plugin):
    id = "workspace"
    name = "Workspace files"
    icon = ft.Icons.FOLDER_OPEN
    description = ("Read, write, list and delete text files in each chat's "
                   "private on-device workspace. /ls /read /write /rm also "
                   "work without the model.")
    version = "1.0.0"

    def tools(self):
        return [_WsList(), _WsRead(), _WsWrite(), _WsDelete()]


# ------------------------------------------------------------------ web plugin
class _WebFetch(Tool):
    name = "fetch_url"
    description = ("Fetch a public URL and return its text (HTML stripped to "
                   "readable words, capped). Use for reading pages or APIs "
                   "the user links.")
    params = (ToolParam("url", "string", "Full http(s) URL"),)

    def run(self, ctx, url="", **kw):
        import html as _html
        u = str(url or "").strip()
        if not (u.startswith("http://") or u.startswith("https://")):
            return ToolResult.error("Only http(s) URLs can be fetched.")
        req = urllib.request.Request(u, headers={
            "User-Agent": f"{APP_NAME}/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                ctype = (r.headers.get("content-type") or "").lower()
                raw = r.read(200_000).decode("utf-8", "replace")
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Fetch failed: {ex}")
        if "html" in ctype:
            raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
            raw = re.sub(r"(?s)<[^>]+>", " ", raw)
            raw = _html.unescape(raw)
        text = re.sub(r"[ \t\r\f\v]+", " ", raw)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return ToolResult.text(text[:WEB_TEXT_CAP] +
                               ("\n…(truncated)" if len(text) > WEB_TEXT_CAP
                                else ""))


class WebPlugin(Plugin):
    id = "web"
    name = "Web fetch"
    icon = ft.Icons.PUBLIC
    description = ("Let the model read a public web page or API you link. "
                   "Read-only — no cookies, no logins.")
    version = "1.0.0"

    def tools(self):
        return [_WebFetch()]


# --------------------------------------------------------------- github plugin
GH_API = "https://api.github.com"


def _gh_request(method: str, path: str, pat: str, body: Optional[dict] = None,
                timeout: float = 20.0):
    """One GitHub REST call. Returns (status:int, parsed_json_or_text)."""
    url = path if path.startswith("http") else GH_API + path
    req = urllib.request.Request(url, method=method, headers={
        "Authorization": f"Bearer {pat}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
    })
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw) if raw else {}
            except ValueError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw
        except Exception:  # noqa: BLE001
            return e.code, ""


def _gh_short_iso(iso: str) -> str:
    """2024-01-02T15:04:05Z → '2 Jan 15:04' (compact for lists)."""
    try:
        import datetime as _dt
        d = _dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return d.strftime("%d %b %H:%M") + " UTC"
    except (ValueError, TypeError):
        return str(iso or "")[:16]


class _GhBase(Tool):
    def _pat(self, ctx):
        return (ctx.secrets.get("pat") or "").strip()


class _GhWhoami(_GhBase):
    name = "gh_whoami"
    description = "Which GitHub account the PAT belongs to (login, name, plan)."

    def run(self, ctx, **kw):
        st, j = _gh_request("GET", "/user", self._pat(ctx))
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error(f"GitHub said HTTP {st}: "
                                    f"{j if isinstance(j, str) else 'auth failed'}")
        return ToolResult.text(
            f"Logged in as {j.get('login')} (name: {j.get('name') or '—'}, "
            f"public repos: {j.get('public_repos')}, plan: {j.get('plan', {}).get('name', '—')})",
            login=j.get("login"))


class _GhListRepos(_GhBase):
    name = "gh_list_repos"
    description = "List the user's repositories, most recently pushed first."
    params = (ToolParam("limit", "number", "How many (1-30, default 10)",
                        required=False),)

    def run(self, ctx, limit=10, **kw):
        try:
            limit = max(1, min(30, int(limit)))
        except (TypeError, ValueError):
            limit = 10
        st, j = _gh_request("GET", f"/user/repos?sort=pushed&per_page={limit}",
                            self._pat(ctx))
        if st != 200 or not isinstance(j, list):
            return ToolResult.error(f"GitHub said HTTP {st}.")
        if not j:
            return ToolResult.text("No repositories yet.")
        lines = [f"{r.get('full_name')} [{'private' if r.get('private') else 'public'}]"
                 f" — pushed {_gh_short_iso(r.get('pushed_at') or '')}"
                 for r in j]
        return ToolResult.text("\n".join(lines))


def _gh_default_branch(ctx, repo: str) -> str:
    st, j = _gh_request("GET", f"/repos/{repo}", (ctx.secrets.get("pat") or ""))
    if st == 200 and isinstance(j, dict):
        return str(j.get("default_branch") or "main")
    return "main"


class _GhReadFile(_GhBase):
    name = "gh_read_file"
    description = ("Read a file from a GitHub repo you can access (public or "
                   "your own private repo via the PAT).")
    params = (ToolParam("repo", "string", "owner/name, e.g. aliattack1/TakGroq"),
              ToolParam("path", "string", "Path inside the repo"),
              ToolParam("branch", "string", "Branch (default: main)", required=False))

    def run(self, ctx, repo="", path="", branch="", **kw):
        import base64
        q = f"?ref={urllib.parse.quote(str(branch))}" if branch else ""
        st, j = _gh_request("GET",
                            f"/repos/{repo}/contents/{urllib.parse.quote(str(path))}{q}",
                            self._pat(ctx))
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error(f"HTTP {st}: "
                                    f"{(j.get('message') if isinstance(j, dict) else j)}")
        try:
            text = base64.b64decode(j.get("content") or "").decode("utf-8",
                                                                   "replace")
        except Exception:  # noqa: BLE001
            return ToolResult.error("Could not decode the file (binary?)")
        return ToolResult.text(text[:WS_READ_CAP])


class _GhWriteFile(_GhBase):
    name = "gh_write_file"
    description = ("Create or update a file in a GitHub repo — this COMMITS "
                   "immediately with the given message. Use for pushing "
                   "content the user asked you to publish.")
    danger = True
    params = (ToolParam("repo", "string", "owner/name"),
              ToolParam("path", "string", "Path inside the repo"),
              ToolParam("content", "string", "Full new file content"),
              ToolParam("message", "string", "Commit message"),
              ToolParam("branch", "string", "Branch (default: the repo's default)",
                        required=False))

    def run(self, ctx, repo="", path="", content="", message="", branch="", **kw):
        pat = self._pat(ctx)
        br = str(branch).strip() or _gh_default_branch(ctx, str(repo))
        st, j = _gh_request(
            "GET",
            f"/repos/{repo}/contents/{urllib.parse.quote(str(path))}?ref={br}",
            pat)
        sha = j.get("sha") if (st == 200 and isinstance(j, dict)) else None
        import base64
        st, j = _gh_request("PUT", f"/repos/{repo}/contents/{urllib.parse.quote(str(path))}",
                            pat, {
                                "message": str(message or "Update from TakGroq"),
                                "content": base64.b64encode(
                                    str(content).encode("utf-8")).decode("ascii"),
                                "branch": br,
                                **({"sha": sha} if sha else {}),
                            })
        if st not in (200, 201) or not isinstance(j, dict):
            return ToolResult.error(f"GitHub said HTTP {st}: "
                                    f"{j.get('message') if isinstance(j, dict) else j}")
        c = (j.get("commit") or {})
        return ToolResult.text(
            f"Committed to {repo} on branch {br} — {c.get('sha', '')[:8]}: "
            f"\"{message or 'Update from TakGroq'}\".",
            sha=c.get("sha"), url=(c.get("html_url") or ""))


class _GhListIssues(_GhBase):
    name = "gh_list_issues"
    description = "List open issues of a repo (number, title, author)."
    params = (ToolParam("repo", "string", "owner/name"),
              ToolParam("limit", "number", "How many (1-30, default 10)",
                        required=False))

    def run(self, ctx, repo="", limit=10, **kw):
        try:
            limit = max(1, min(30, int(limit)))
        except (TypeError, ValueError):
            limit = 10
        st, j = _gh_request("GET", f"/repos/{repo}/issues?state=open&per_page={limit}",
                            self._pat(ctx))
        if st != 200 or not isinstance(j, list):
            return ToolResult.error(f"GitHub said HTTP {st}.")
        issues = [i for i in j if "pull_request" not in i]
        if not issues:
            return ToolResult.text("No open issues.")
        return ToolResult.text("\n".join(
            f"#{i.get('number')} {i.get('title')} — by "
            f"{(i.get('user') or {}).get('login', '?')}" for i in issues))


class _GhCreateIssue(_GhBase):
    name = "gh_create_issue"
    description = "Open a new issue in a GitHub repo."
    danger = True
    params = (ToolParam("repo", "string", "owner/name"),
              ToolParam("title", "string", "Issue title"),
              ToolParam("body", "string", "Issue description", required=False))

    def run(self, ctx, repo="", title="", body="", **kw):
        st, j = _gh_request("POST", f"/repos/{repo}/issues", self._pat(ctx),
                            {"title": str(title), "body": str(body or "")})
        if st != 201 or not isinstance(j, dict):
            return ToolResult.error(f"GitHub said HTTP {st}: "
                                    f"{j.get('message') if isinstance(j, dict) else j}")
        return ToolResult.text(f"Issue #{j.get('number')} created: {j.get('html_url')}",
                               url=j.get("html_url"))


class _GhCreateRepo(_GhBase):
    name = "gh_create_repo"
    description = "Create a new repository under the authenticated account."
    danger = True
    params = (ToolParam("name", "string", "New repo name"),
              ToolParam("private", "boolean", "Private? (default true)",
                        required=False),
              ToolParam("description", "string", "Short description",
                        required=False))

    def run(self, ctx, name="", private=True, description="", **kw):
        st, j = _gh_request("POST", "/user/repos", self._pat(ctx), {
            "name": str(name),
            "private": bool(private),
            "description": str(description or ""),
            "auto_init": True,
        })
        if st != 201 or not isinstance(j, dict):
            return ToolResult.error(f"GitHub said HTTP {st}: "
                                    f"{j.get('message') if isinstance(j, dict) else j}")
        return ToolResult.text(f"Created {j.get('full_name')} — {j.get('html_url')}",
                               url=j.get("html_url"))


class GitHubPlugin(Plugin):
    id = "github"
    name = "GitHub"
    icon = ft.Icons.CODE_ROUNDED
    description = ("Push to GitHub: list/read/write files (commits), manage "
                   "issues, create repos. Needs a personal access token with "
                   "repo scope.")
    default_on = False
    secrets_schema = (SecretSpec("pat", "Personal access token",
                                 "github.com → Settings → Developer settings → "
                                 "Tokens (classic) — scope: repo. Stored only "
                                 "on this device."),)

    def tools(self):
        return [_GhWhoami(), _GhListRepos(), _GhReadFile(), _GhWriteFile(),
                _GhListIssues(), _GhCreateIssue(), _GhCreateRepo()]

    def test_connection(self, secrets):
        pat = (secrets or {}).get("pat", "")
        st, j = _gh_request("GET", "/user", pat)
        if st == 200 and isinstance(j, dict):
            return True, f"Logged in as {j.get('login')}"
        return False, f"GitHub said HTTP {st} — check the token."


# ---------------------------------------------------------------- gmail plugin
class _GmailSend(Tool):
    name = "gmail_send"
    description = ("Send an email through the configured Gmail account. "
                   "Double-check the recipient and content before sending.")
    danger = True
    params = (ToolParam("to", "string", "Recipient email address"),
              ToolParam("subject", "string", "Email subject"),
              ToolParam("body", "string", "Email body (plain text)"))

    def _send(self, ctx, to, subject, body):
        import smtplib
        from email.mime.text import MIMEText
        email = ctx.secrets.get("email", "")
        pwd = ctx.secrets.get("app_password", "")
        msg = MIMEText(str(body or ""))
        msg["Subject"] = str(subject or "")
        msg["From"] = email
        msg["To"] = str(to)
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(email, pwd)
            smtp.send_message(msg)
        return f"Email sent to {to}."

    def run(self, ctx, to="", subject="", body="", **kw):
        if "@" not in str(to or ""):
            return ToolResult.error("That doesn't look like an email address.")
        try:
            return ToolResult.text(self._send(ctx, to, subject, body))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Sending failed: {ex}. If Gmail rejects "
                                   "the password, create an App Password "
                                   "(Google Account → Security → 2FA → App "
                                   "passwords) and use that here.")


class _GmailSendMe(_GmailSend):
    name = "gmail_send_to_me"
    description = "Send an email to your own configured Gmail address."
    params = (ToolParam("subject", "string", "Email subject"),
              ToolParam("body", "string", "Email body"))

    def run(self, ctx, subject="", body="", **kw):
        me = (ctx.secrets.get("email") or "").strip()
        if not me:
            return ToolResult.error("No Gmail account configured in Settings → "
                                   "Plugins → Gmail.")
        return super().run(ctx, to=me, subject=subject, body=body)


class GmailPlugin(Plugin):
    id = "gmail"
    name = "Gmail"
    icon = ft.Icons.MAIL_ROUNDED
    description = ("Send emails from your Gmail account. Needs your address "
                   "plus an App Password (Google Account → Security → "
                   "2-Step Verification → App passwords). Stored only on "
                   "this device.")
    default_on = False
    secrets_schema = (SecretSpec("email", "Your Gmail address",
                                 password=False),
                      SecretSpec("app_password", "App password",
                                 "16-character code from Google — NOT your "
                                 "normal password."))

    def tools(self):
        return [_GmailSend(), _GmailSendMe()]

    def test_connection(self, secrets):
        import smtplib
        try:
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as smtp:
                smtp.starttls()
                smtp.login(secrets.get("email", ""),
                           secrets.get("app_password", ""))
            return True, "Gmail login works."
        except Exception as ex:  # noqa: BLE001
            return False, f"Login failed: {ex}"


# --------------------------------------------------------------- device plugin
class _DevOpenUrl(Tool):
    name = "open_url"
    description = "Open a URL in the phone/browser (maps, videos, docs…)."
    danger = True
    ui = True
    params = (ToolParam("url", "string", "Full http(s) URL"),)

    def run(self, ctx, url="", **kw):
        u = str(url or "").strip()
        if not (u.startswith("http://") or u.startswith("https://")):
            return ToolResult.error("Only http(s) URLs can be opened.")
        try:
            ctx.page.launch_url(u)
            return ToolResult.text(f"Opened {u}.")
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Could not open: {ex}")


class _DevClipboard(Tool):
    name = "copy_to_clipboard"
    description = "Copy text to the device clipboard."
    ui = True
    params = (ToolParam("text", "string", "Text to copy"),)

    def run(self, ctx, text="", **kw):
        asyncio.ensure_future(copy_text(ctx.page, str(text or "")))
        return ToolResult.text("Copied to the clipboard.")


class _DevNotify(Tool):
    name = "notify"
    description = ("Show a short in-app banner (finished a long task, needs "
                   "attention…).")
    ui = True
    params = (ToolParam("text", "string", "Short message to show"),)

    def run(self, ctx, text="", **kw):
        toast(ctx.page, str(text or "")[:120])
        return ToolResult.text("Notified the user in-app.")


class _DevVibrate(Tool):
    name = "vibrate"
    description = "Vibrate the device (light | medium | heavy)."
    ui = True
    params = (ToolParam("level", "string", "light | medium | heavy",
                        required=False),)

    def run(self, ctx, level="light", **kw):
        haptic(ctx.page, str(level or "light"))
        return ToolResult.text(f"Vibrated ({level}).")


class _DevSetTheme(Tool):
    name = "set_theme"
    description = "Switch the app theme: dark, light or system."
    ui = True
    params = (ToolParam("mode", "string", "dark | light | system"),)

    def run(self, ctx, mode="", **kw):
        m = str(mode or "").strip().lower()
        if m not in ("dark", "light", "system"):
            return ToolResult.error("mode must be dark, light or system.")
        app = ctx.app
        try:
            app.prefs.theme_mode = m
            app.store.save_prefs()
            app.dark = (m == "dark" or (m == "system"
                        and (ctx.page.platform_brightness == ft.Brightness.DARK)))
            app.apply_theme()
            app._render()
            return ToolResult.text(f"Theme switched to {m}.")
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Could not switch theme: {ex}")


class _DevNewChat(Tool):
    name = "new_chat"
    description = "Start a fresh TakGroq chat (optionally with a title)."
    ui = True
    params = (ToolParam("title", "string", "Title for the new chat",
                        required=False),)

    def run(self, ctx, title="", **kw):
        app = ctx.app
        chat = Chat(id=uuid.uuid4().hex, title=str(title or "")[:48],
                    created=time.time(), updated=time.time())
        app.store.save_chat(chat)
        try:
            asyncio.ensure_future(app.open_chat(chat))
            return ToolResult.text(f"Opened a new chat"
                                   f"{(' — ' + chat.title) if chat.title else ''}.")
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Could not open a chat: {ex}")


class DevicePlugin(Plugin):
    id = "device"
    name = "Device & app control"
    icon = ft.Icons.PHONE_ANDROID_ROUNDED
    description = ("Small device actions: open a URL, copy to the clipboard, "
                   "in-app banners, vibration, switch theme, start a new "
                   "chat.")
    version = "1.0.0"

    def tools(self):
        return [_DevOpenUrl(), _DevClipboard(), _DevNotify(), _DevVibrate(),
                _DevSetTheme(), _DevNewChat()]


# ------------------------------------------------------------------- manager
class PluginManager:
    """Registry + safe execution. One instance lives on TakApp."""
    def __init__(self, store: "Store"):
        self.store = store
        self._plugins: dict[str, Plugin] = {}
        self.load_errors: list[str] = []

    # ---- registry
    def register(self, plugin: Plugin) -> None:
        self._plugins[plugin.id] = plugin

    def all(self) -> list[Plugin]:
        return [self._plugins[k] for k in sorted(self._plugins)]

    def get(self, pid: str) -> Optional[Plugin]:
        return self._plugins.get(pid)

    def load_external(self) -> None:
        """User-dropped plugins: <storage>/plugins/*.py exposing PLUGIN."""
        self.load_errors = []
        pdir = self.store.dir / "plugins"
        try:
            files = sorted(pdir.glob("*.py")) if pdir.is_dir() else []
        except OSError:
            files = []
        import importlib.util as _ilu
        for f in files:
            try:
                sp = _ilu.spec_from_file_location(f"tak_plugin_{f.stem}", f)
                mod = _ilu.module_from_spec(sp)
                # the framework API is pre-injected: plugins just subclass,
                # no imports needed
                for _api in ("Plugin", "Tool", "ToolResult", "ToolParam",
                             "SecretSpec", "ft"):
                    setattr(mod, _api, globals()[_api])
                sp.loader.exec_module(mod)
                plug = getattr(mod, "PLUGIN", None)
                if isinstance(plug, Plugin) and plug.id:
                    self.register(plug)
                else:
                    self.load_errors.append(f"{f.name}: no PLUGIN instance")
            except Exception as ex:  # noqa: BLE001
                self.load_errors.append(f"{f.name}: {ex}")

    # ---- enable flags + secrets (persisted in prefs, device-local)
    def is_enabled(self, pid: str) -> bool:
        p = self.get(pid)
        if p is None:
            return False
        return bool(self.store.prefs.plugins_enabled.get(pid, p.default_on))

    def set_enabled(self, pid: str, on: bool) -> None:
        d = dict(self.store.prefs.plugins_enabled)
        d[pid] = bool(on)
        self.store.prefs.plugins_enabled = d
        self.store.save_prefs()

    def secrets(self, pid: str) -> dict:
        return dict(self.store.prefs.plugin_secrets.get(pid) or {})

    def set_secrets(self, pid: str, values: dict) -> None:
        clean = {str(k): str(v).strip() for k, v in (values or {}).items()
                 if str(v).strip()}
        all_secrets = dict(self.store.prefs.plugin_secrets)
        if clean:
            all_secrets[pid] = clean
        else:
            all_secrets.pop(pid, None)
        self.store.prefs.plugin_secrets = all_secrets
        self.store.save_prefs()

    # ---- what the model may call this turn
    def ready(self) -> list[Plugin]:
        out = []
        for p in self.all():
            if self.is_enabled(p.id) and not p.missing_secrets(self.secrets(p.id)):
                out.append(p)
        return out

    def find(self, pid: str, tool_name: str) -> Optional[tuple]:
        p = self.get(pid)
        if p is None:
            return None
        for t in p.tools():
            if t.name == tool_name:
                return (p, t)
        return None

    def manifest(self) -> list[dict]:
        """OpenAI function-calling schema for every ready tool."""
        out = []
        for p in self.ready():
            for t in p.tools():
                out.append({"type": "function", "function": {
                    "name": f"{p.id}__{t.name}",
                    "description": t.description,
                    "parameters": t.schema(),
                }})
        return out

    # ---- execution
    async def execute(self, pid: str, tool_name: str, args: dict,
                      ctx: ToolContext) -> ToolResult:
        found = self.find(pid, tool_name)
        if found is None:
            return ToolResult.error(f"Unknown tool {pid}.{tool_name}")
        plugin, tool = found
        args = args if isinstance(args, dict) else {}
        missing = [p.name for p in tool.params
                   if p.required and str(args.get(p.name, "")).strip() == ""]
        if missing:
            return ToolResult.error(f"Missing argument(s): {', '.join(missing)}")
        safe_args = {}
        for p in tool.params:
            if p.name in args:
                v = args[p.name]
                safe_args[p.name] = (bool(v) if p.type == "boolean"
                                     else int(v) if p.type == "number"
                                     else str(v))
        ctx.secrets = self.secrets(pid)
        try:
            if tool.ui:
                res = tool.run(ctx, **safe_args)
            else:
                loop = asyncio.get_running_loop()
                res = await loop.run_in_executor(
                    None, lambda: tool.run(ctx, **safe_args))
            return res if isinstance(res, ToolResult) else ToolResult.text(str(res))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"{plugin.name} failed: {ex}")


# ================================================================== UI helpers
def _current_page() -> "ft.Page":
    """The page object for clipboard/url helpers inside module-level widgets."""
    return _PAGE_REF[0] if _PAGE_REF[0] is not None else None


_PAGE_REF: list = [None]   # set by TakApp.__init__ (module-level singleton)

def haptic(page: ft.Page, level: str = "light") -> None:
    """Subtle tactile confirmation on key actions (Android). One shared
    HapticFeedback service per page; failures are silent (web/desktop)."""
    hb = getattr(page, "_tak_haptics", None)
    if hb is None:
        try:
            hb = ft.HapticFeedback()
            page.services.append(hb)
            page.update()
            page._tak_haptics = hb
        except Exception:  # noqa: BLE001
            return
    try:
        if level == "medium":
            asyncio.ensure_future(hb.medium_impact())
        elif level == "heavy":
            asyncio.ensure_future(hb.heavy_impact())
        else:
            asyncio.ensure_future(hb.light_impact())
    except Exception:  # noqa: BLE001
        pass


def toast_action(page: ft.Page, msg: str, action_label: str,
                 on_action) -> None:
    """Snackbar with one action button — the Undo pattern (NN/g: undo
    beats confirm for recoverable actions)."""
    page.show_dialog(ft.SnackBar(
        content=ft.Row([
            ft.Icon(ft.Icons.INFO_OUTLINE_ROUNDED, size=16,
                    color=ft.Colors.ON_INVERSE_SURFACE),
            ft.Text(msg, size=TS_BODY_MD, color=ft.Colors.ON_INVERSE_SURFACE,
                    expand=True),
        ], spacing=8, tight=True),
        bgcolor=ft.Colors.INVERSE_SURFACE,
        behavior=ft.SnackBarBehavior.FLOATING,
        duration=5000,
        margin=12,
        shape=ft.RoundedRectangleBorder(radius=R_SM),
        action=ft.SnackBarAction(label=action_label,
                                 on_click=lambda e: on_action()),
    ))


def toast(page: ft.Page, msg: str, error: bool = False) -> None:
    """MD3 snackbar: icon + inverse-surface color, floating behavior, ~3s."""
    icon = ft.Icons.ERROR_OUTLINE_ROUNDED if error else ft.Icons.CHECK_CIRCLE_ROUNDED
    fg = ft.Colors.ON_ERROR_CONTAINER if error else ft.Colors.ON_INVERSE_SURFACE
    page.show_dialog(ft.SnackBar(
        content=ft.Row([
            ft.Icon(icon, size=16, color=fg),
            ft.Text(msg, size=TS_BODY_MD, color=fg, expand=True),
        ], spacing=8, tight=True),
        bgcolor=ft.Colors.ERROR_CONTAINER if error else ft.Colors.INVERSE_SURFACE,
        behavior=ft.SnackBarBehavior.FLOATING,
        duration=3000,
        margin=12,
        shape=ft.RoundedRectangleBorder(radius=R_SM),
    ))


def _code_style_sheet(dark: bool):
    """Code blocks that match the app theme with readable contrast (WCAG >= 4.5:1).
    Dark theme: deep navy surface + light text (no more white blocks).
    Light theme: neutral grey surface + dark text."""
    from flet.controls.core.markdown import MarkdownStyleSheet
    t = CODE_TONES[dark]
    bg, fg, border = t["bg"], t["fg"], t["border"]
    return MarkdownStyleSheet(
        code_text_style=ft.TextStyle(font_family="monospace", size=TS_BODY_MD, color=fg),
        codeblock_decoration=ft.BoxDecoration(
            bgcolor=bg,
            border=ft.Border.all(1, border),
            border_radius=ft.BorderRadius.all(R_SM),
        ),
        codeblock_padding=ft.Padding.all(12),
        blockquote_decoration=ft.BoxDecoration(
            bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.SECONDARY),
            border=ft.Border.only(left=ft.BorderSide(3, ft.Colors.SECONDARY)),
            border_radius=ft.BorderRadius.all(R_XS),
        ),
    )


def _code_theme(dark: bool):
    """Syntax-highlight palette matching the bubble theme (contrast-aware)."""
    return (ft.MarkdownCodeTheme.ATOM_ONE_DARK if dark
            else ft.MarkdownCodeTheme.GITHUB)


async def copy_text(page: ft.Page, text: str) -> None:
    clip = getattr(page, "_tak_clip", None)
    if clip is None:
        clip = ft.Clipboard()
        try:
            page.services.append(clip)
            page.update()
        except Exception:  # noqa: BLE001
            pass
        try:
            page._tak_clip = clip
        except Exception:  # noqa: BLE001
            pass
    try:
        await clip.set(text)
        toast(page, "Copied")
    except Exception:  # noqa: BLE001
        toast(page, "Copy failed", error=True)


# ---------------------------------------------------------------- TTS player
async def speak_text(page: ft.Page, prefs: "Prefs", text: str) -> None:
    """Speak `text` aloud through Groq's TTS endpoint with the SAME API key
    used for chat (no extra signup). The Audio service plays the returned
    WAV bytes directly. One clip at a time; tapping another bubble's
    speaker stops the previous clip. flet-audio missing → friendly error."""
    if not _HAS_FLET_AUDIO:
        toast(page, "Audio playback isn't available in this build", error=True)
        return
    if not getattr(prefs, "tts_enabled", True):
        return
    if not prefs.api_key:
        toast(page, "Add your Groq API key first (Settings)", error=True)
        return
    # stop whatever is currently playing
    cur = getattr(page, "_tak_audio", None)
    if cur is not None:
        try:
            await cur.release()
        except Exception:  # noqa: BLE001
            pass
        page._tak_audio = None
    try:
        wav = await groq_tts_speech(prefs.api_key, text,
                                    voice=prefs.tts_voice,
                                    speed=prefs.tts_speed,
                                    base_url=prefs.base_url or GROQ_BASE)
        audio = Audio(src=wav, autoplay=True)
        page.services.append(audio)
        page.update()
        page._tak_audio = audio
    except GroqError as ex:
        toast(page, f"TTS failed: {ex.message}", error=True)
    except Exception as ex:  # noqa: BLE001
        toast(page, f"TTS failed: {ex}", error=True)


def _get_launcher(page: ft.Page) -> ft.UrlLauncher:
    launcher = getattr(page, "_tak_launcher", None)
    if launcher is None:
        launcher = ft.UrlLauncher()
        try:
            page.services.append(launcher)
            page.update()
        except Exception:  # noqa: BLE001
            pass
        try:
            page._tak_launcher = launcher
        except Exception:  # noqa: BLE001
            pass
    return launcher


async def open_url(page: ft.Page, url: str) -> bool:
    try:
        return await _get_launcher(page).launch_url(url)
    except Exception:  # noqa: BLE001
        return False


async def can_open_url(page: ft.Page, url: str) -> bool:
    try:
        return await _get_launcher(page).can_launch_url(url)
    except Exception:  # noqa: BLE001
        return False


async def myket_intent(page: ft.Page, intent_uri: str, web_url: str) -> bool:
    """Fire an official myket:// intent (Myket developer docs), falling back
    to the Myket web page. can_launch_url needs the <queries> entry for
    ir.mservices.market declared in pyproject.toml."""
    if await can_open_url(page, intent_uri):
        try:
            if await open_url(page, intent_uri):
                return True
        except Exception:  # noqa: BLE001
            pass
    return await open_url(page, web_url)


def _empty_state(icon, title: str, hint: str, *, dark: bool,
                 cta: str = "", on_cta=None, cta_icon=None) -> ft.Control:
    """Consistent empty-state pattern: icon in a tonal circle, title, hint,
    optional CTA. Used by every list surface (chats, search, schedules,
    templates, chat)."""
    kids: list[ft.Control] = [
        ft.Container(
            width=96, height=96, alignment=ft.Alignment.CENTER,
            bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.OUTLINE),
            border_radius=R_FULL,
            content=ft.Icon(icon, size=44, color=ft.Colors.ON_SURFACE_VARIANT),
        ),
        ft.Text(title, size=TS_TITLE_LG, weight=ft.FontWeight.W_600),
        ft.Text(hint, size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT,
                text_align=ft.TextAlign.CENTER),
    ]
    if cta:
        kids.append(ft.Container(height=8))
        kids.append(ft.FilledButton(
            content=ft.Text(cta, weight=ft.FontWeight.W_600),
            icon=cta_icon or ft.Icons.ADD,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: on_cta() if on_cta else None,
        ))
    return ft.Container(
        alignment=ft.Alignment.CENTER,
        padding=ft.Padding.only(top=64),
        content=ft.Column(kids, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                          spacing=8, tight=True),
    )


# ================================================================== dialogs
def confirm_dialog(page: ft.Page, title: str, body: str, *,
                   on_yes=None, yes_text: str = "Delete", danger: bool = True) -> None:
    color = ft.Colors.ERROR if danger else ACCENT

    def _yes(_e=None):
        page.pop_dialog()
        if on_yes is not None:
            res = on_yes()
            if asyncio.iscoroutine(res):
                asyncio.ensure_future(res)

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Row([ft.Icon(ft.Icons.ERROR_OUTLINE_ROUNDED if danger else ft.Icons.INFO_OUTLINE,
                              color=color, size=22),
                      ft.Text(title, weight=ft.FontWeight.W_600)], spacing=8),
        content=ft.Text(body, size=14),
        actions=[
            ft.TextButton("Cancel", on_click=lambda _: page.pop_dialog()),
            ft.FilledButton(content=ft.Text(yes_text), bgcolor=color,
                            on_click=_yes),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    page.show_dialog(dlg)


def prompt_dialog(page: ft.Page, title: str, *, label: str = "", value: str = "",
                  ok_text: str = "Save", on_ok=None) -> None:
    """One-field modal: on_ok(new_text) is called (coroutine allowed)."""
    tf = ft.TextField(label=label, value=value, border_radius=R_FIELD, filled=True,
                      autofocus=True, on_submit=lambda e: _ok())

    def _ok(_e=None):
        new = (tf.value or "").strip()
        page.pop_dialog()
        if on_ok is not None:
            res = on_ok(new)
            if asyncio.iscoroutine(res):
                asyncio.ensure_future(res)

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Row([ft.Icon(ft.Icons.EDIT_NOTE, color=ACCENT, size=22),
                      ft.Text(title, weight=ft.FontWeight.W_600)], spacing=8),
        # responsive width: fixed 320px + Material dialog insets overflows
        # screens narrower than ~400px (Flutter striped banner). expand=True
        # makes the field take whatever width the dialog gets on a phone.
        content=ft.Container(content=tf, expand=True),
        actions=[
            ft.TextButton("Cancel", on_click=lambda _: page.pop_dialog()),
            ft.FilledButton(content=ft.Text(ok_text), on_click=_ok),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    page.show_dialog(dlg)
# ============================================================ message bubble
_CODE_FENCE_RE = re.compile(r"```([\w+#.-]*)\n(.*?)```", re.S)


def _message_body(msg: "Msg", dark: bool, *, streaming: bool = False,
                  font_px: int = FONT_SIZES[DEFAULT_FONT_SIZE],
                  line_numbers: bool = False, wrap_code: bool = True) -> ft.Control:
    """Message content: Markdown runs + fenced code rendered as our own
    code cards (language header + Copy button INSIDE the card, next to
    the code — not as chips at the end of the bubble)."""
    if streaming and not msg.content.strip():
        # zero tokens yet: show liveness, not a bare cursor
        return ft.Row([
            ft.ProgressRing(width=12, height=12, stroke_width=2,
                            color=ft.Colors.SECONDARY),
            ft.Text("Thinking…", size=TS_BODY_MD, italic=True,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ], spacing=8)
    content = msg.content if msg.content.strip() else ("▌" if streaming else "")
    # short plain messages (no code, no newlines, short) measure their
    # intrinsic width so the bubble can hug the text; anything longer uses
    # the expanding Markdown (fit_content=False) that forces wrapping.
    hug = len(content) <= 80 and "\n" not in content and "```" not in content
    parts: list[ft.Control] = []
    pos = 0
    for m in _CODE_FENCE_RE.finditer(content):
        before = content[pos:m.start()]
        if before.strip():
            parts.append(_markdown(before, dark, hug=hug, font_px=font_px))
        parts.append(_code_card(m.group(1), m.group(2), dark,
                                line_numbers=line_numbers, wrap=wrap_code))
        pos = m.end()
    tail = content[pos:]
    if tail.strip() or not parts:
        parts.append(_markdown(tail, dark, hug=hug, font_px=font_px))
    return ft.Column(parts, spacing=8) if len(parts) > 1 else parts[0]


def _markdown(text: str, dark: bool, *, hug: bool = False,
              font_px: int = 15) -> ft.Markdown:
    md = ft.Markdown(
        text, selectable=True,
        extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
        code_theme=_code_theme(dark),
        code_style_sheet=_code_style_sheet(dark),
        soft_line_break=True,
        on_tap_link=lambda e: asyncio.ensure_future(open_url(_current_page(), e.data)),
    )
    if not hug:
        # flet defaults shrink_wrap/fit_content to True, which stops long and
        # unbroken lines from wrapping — AI replies overflowed the screen
        # (v1.0.1 bug). False makes the Markdown wrap inside the bubble.
        md.shrink_wrap = False
        md.fit_content = False
    return md


def _code_card(lang: str, code: str, dark: bool, *,
               line_numbers: bool = False, wrap: bool = True) -> ft.Container:
    """ChatGPT/Claude-style code block: a single card with a header bar
    (language label on the left, Copy button on the right) sitting ON TOP of
    the dark code surface — the copy affordance lives inside the block,
    exactly where the code is. line_numbers/wrap come from prefs so all
    blocks in the app behave consistently."""
    code = code.rstrip("\n")
    lang = (lang or "").strip().lower() or "code"
    t = CODE_TONES[dark]
    bg, header_bg, border = t["bg"], t["header"], t["border"]
    fg, dim = t["fg"], t["dim"]

    async def _do_copy():
        await copy_text(_current_page(), code)
        # in-place feedback: the button becomes "Copied ✓" for a moment
        try:
            copy_btn.content.controls[0].icon = ft.Icons.CHECK_ROUNDED
            copy_btn.content.controls[1].value = "Copied"
            copy_btn.update()
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(1.2)
        try:
            copy_btn.content.controls[0].icon = ft.Icons.CONTENT_COPY
            copy_btn.content.controls[1].value = "Copy"
            copy_btn.update()
        except Exception:  # noqa: BLE001
            pass

    def _copy(_e=None):
        return asyncio.ensure_future(_do_copy())

    copy_btn = ft.TextButton(
        content=ft.Row([
            ft.Icon(ft.Icons.CONTENT_COPY, size=TS_BODY_MD, color=dim),
            ft.Text("Copy", size=TS_LABEL_SM, color=dim, weight=ft.FontWeight.W_600),
        ], spacing=4),
        style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8, vertical=0)),
        tooltip="Copy code", on_click=_copy,
    )
    header = ft.Container(
        content=ft.Row([
            ft.Text(lang.upper(), size=TS_LABEL_SM, weight=ft.FontWeight.W_700,
                    color=dim),
            ft.Container(expand=True),
            copy_btn,
        ], spacing=4),
        padding=ft.Padding.symmetric(horizontal=12, vertical=2),
        bgcolor=header_bg,
        border=ft.Border.only(bottom=ft.BorderSide(1, border)),
    )
    shown = code
    if line_numbers:
        lines = code.split("\n")
        pad = len(str(len(lines)))
        shown = "\n".join(f"{i+1:>{pad}} │ {ln}" for i, ln in enumerate(lines))
    if not wrap:
        # scroll mode: break only pathologically long tokens (>60 chars) so
        # the row width stays bounded (same trick the wrapped view uses)
        shown = re.sub(r"\S{61,}",
                       lambda mm: "​".join(mm.group(0)[i:i + 60]
                                           for i in range(0, len(mm.group(0)), 60)),
                       shown)
    code_text = ft.Text(
        # Flutter wraps Text at word boundaries; only pathologically
        # long unbroken tokens (>60 chars) would stick out, so break
        # just those with a zero-width space. Normal code stays clean
        # for select-and-copy.
        shown,
        size=TS_BODY_MD, font_family="monospace", color=fg,
        selectable=True, expand=True,
        no_wrap=not wrap,
    )
    if shown.count("\n") + 1 > 24:
        # very long blocks get a capped, internally scrollable view
        # (~24 lines tall) so one giant paste can't dwarf the chat
        code_view = ft.Container(
            content=ft.Column([code_text], spacing=0,
                              scroll=ft.ScrollMode.AUTO),
            height=460, padding=ft.Padding.all(12), bgcolor=bg,
        )
    else:
        code_view = ft.Container(
            content=code_text, padding=ft.Padding.all(12), bgcolor=bg,
        )
    if not wrap:
        # scroll mode: a horizontally-scrolling Row carries the code text
        # (Container has no scroll param in flet 1.1.4; Row does)
        code_view = ft.Container(
            content=ft.Row([ft.Text(
                shown, size=TS_BODY_MD, font_family="monospace", color=fg,
                selectable=True, no_wrap=True,
            )], spacing=0, tight=True, scroll=ft.ScrollMode.AUTO),
            padding=ft.Padding.all(12),
            bgcolor=bg,
        )
    return ft.Container(
        content=ft.Column([header, code_view], spacing=0),
        border=ft.Border.all(1, border),
        border_radius=ft.BorderRadius.all(R_SM),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )


def _fmt_ts(ts: float) -> str:
    """Short local timestamp for a bubble: HH:MM (or yesterday's date)."""
    try:
        t = time.localtime(ts or 0)
        now = time.localtime()
        if t.tm_year == now.tm_year and t.tm_yday == now.tm_yday:
            return time.strftime("%H:%M", t)
        return time.strftime("%b %d", t)
    except Exception:  # noqa: BLE001
        return ""


def message_bubble(msg: "Msg", dark: bool, *, streaming: bool = False,
                   on_edit=None, on_copy=None, on_retry=None, on_delete=None,
                   editing: bool = False, on_edit_save=None, on_edit_cancel=None,
                   edit_value: str = "", on_edit_change=None,
                   font_px: int = FONT_SIZES[DEFAULT_FONT_SIZE], group_pos: str = "single",
                   show_speak: bool = False, on_speak=None,
                   line_numbers: bool = False, wrap_code: bool = True,
                   on_template=None, on_retry_edit=None,
                   on_queued_remove=None,
                   find_query: str = "", find_current: bool = False) -> ft.Control:
    """One chat bubble. User = right-aligned orange tint; AI = left card with
    model chip. The trailing ⋮ menu gives Edit / Copy / Retry / Delete.
    editing=True swaps the bubble body for an in-place editor.
    v1.3: speaker (TTS) button on AI bubbles, Save as template + Retry with
    edits menu actions, configurable font size, code-prefs pass-through."""
    is_user = msg.role == "user"
    err_color = ft.Colors.ERROR_CONTAINER if msg.error else None


    def _tool_cards(m: "Msg") -> ft.Control:
        """Compact rows for every tool call this turn made."""
        rows = []
        for tc in (m.tool_calls or []):
            ok = bool(tc.get("ok"))
            rows.append(ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.BUILD_CIRCLE_ROUNDED, size=13,
                            color=(ft.Colors.SECONDARY if ok
                                   else ft.Colors.ERROR)),
                    ft.Text(str(tc.get("name") or "?"), size=TS_LABEL_SM,
                            weight=ft.FontWeight.W_600),
                    ft.Container(width=1, height=12,
                                 bgcolor=ft.Colors.OUTLINE_VARIANT),
                    ft.Text(("→ " if ok else "✗ ") + str(tc.get("output") or ""),
                            size=TS_LABEL_SM, expand=True, max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                bgcolor=ft.Colors.with_opacity(
                    0.08 if ok else 0.14,
                    ft.Colors.SECONDARY if ok else ft.Colors.ERROR),
                border_radius=R_XS,
            ))
        return ft.Column(rows, spacing=4, tight=True)

    # ---- in-place edit mode (ChatGPT-style: the editor replaces the bubble)
    if editing:
        edit_field = ft.TextField(
            value=edit_value if edit_value is not None else msg.content,
            multiline=True, min_lines=3, max_lines=10,
            border_radius=R_FIELD, filled=True, autofocus=True,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=12),
            on_change=(lambda e: on_edit_change(e.control.value)) if on_edit_change else None,
            on_submit=lambda e: on_edit_save() if on_edit_save else None,
        )
        save_btn = ft.FilledButton(
            content=ft.Text("Save", weight=ft.FontWeight.W_600, size=TS_BODY_MD),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: on_edit_save() if on_edit_save else None,
        )
        cancel_btn = ft.OutlinedButton(
            content=ft.Text("Cancel", size=TS_BODY_MD),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: on_edit_cancel() if on_edit_cancel else None,
        )
        editor = ft.Column([edit_field,
                            ft.Row([cancel_btn, save_btn], spacing=8,
                                   alignment=ft.MainAxisAlignment.END)],
                           spacing=12)
        bubble = ft.Container(
            content=editor,
            padding=ft.Padding.all(12),
            bgcolor=(ft.Colors.with_opacity(0.20, ACCENT) if is_user
                     else ft.Colors.SURFACE_CONTAINER_HIGH if dark
                     else ft.Colors.SURFACE_CONTAINER_HIGHEST),
            border_radius=ft.BorderRadius.all(R_BUBBLE),
            border=ft.Border.all(1.5, ACCENT if dark else ACCENT_DARK),
            animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
        )
        return ft.Row(
            controls=[bubble],
            alignment=ft.MainAxisAlignment.END if is_user else ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )

    body = _message_body(msg, dark, streaming=streaming, font_px=font_px,
                          line_numbers=line_numbers, wrap_code=wrap_code)

    chips: list[ft.Control] = []
    if not is_user and msg.model and not streaming:
        chips.append(ft.Container(
            content=ft.Text(msg.model, size=TS_LABEL_SM, color=ft.Colors.ON_SECONDARY_CONTAINER,
                            weight=ft.FontWeight.W_500),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.SECONDARY),
            border_radius=R_XS,
        ))
    if msg.edited:
        chips.append(ft.Container(
            content=ft.Text("edited", size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.OUTLINE),
            border_radius=R_XS,
        ))
    if msg.queued and on_queued_remove is not None:
        # queued user message: waiting for the current reply to finish.
        # The chip itself is the cancel affordance — tap the ✕ to drop it.
        chips.append(ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.HOURGLASS_TOP, size=TS_LABEL_SM,
                        color=ft.Colors.ON_SECONDARY_CONTAINER),
                ft.Text("queued", size=TS_LABEL_SM, color=ft.Colors.ON_SECONDARY_CONTAINER,
                        weight=ft.FontWeight.W_500),
                ft.Icon(ft.Icons.CLOSE, size=TS_LABEL_SM,
                        color=ft.Colors.ON_SECONDARY_CONTAINER),
            ], spacing=4),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.SECONDARY),
            border_radius=R_XS, ink=True,
            tooltip="Queued — tap to remove",
            on_click=lambda e, m=msg: on_queued_remove(m),
        ))
    elif msg.queued:
        chips.append(ft.Container(
            content=ft.Text("queued", size=TS_LABEL_SM,
                            color=ft.Colors.ON_SECONDARY_CONTAINER,
                            weight=ft.FontWeight.W_500),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.SECONDARY),
            border_radius=R_XS,
        ))
    if msg.error and on_retry is not None:
        # failed send: recovery is one tap, not a menu (UX4)
        chips.append(ft.TextButton(
            content=ft.Row([
                ft.Icon(ft.Icons.REPLAY, size=TS_LABEL_SM, color=ft.Colors.ERROR),
                ft.Text("Retry", size=TS_LABEL_SM, color=ft.Colors.ERROR,
                        weight=ft.FontWeight.W_600),
            ], spacing=4),
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8, vertical=0)),
            tooltip="Send this again",
            on_click=lambda e, m=msg: asyncio.ensure_future(on_retry(m)),
        ))

    # copy affordance for code now lives INSIDE each code card (see
    # _code_card) — no more "Copy code N" chips cluttering the meta row.

    def _act(icon, label, cb):
        return ft.PopupMenuItem(icon=icon, content=ft.Text(label),
                               on_click=lambda _, f=cb: asyncio.ensure_future(f(msg)))

    menu_items = [
        _act(ft.Icons.EDIT, "Edit", on_edit or (lambda m: None)),
        _act(ft.Icons.CONTENT_COPY, "Copy", on_copy or (lambda m: None)),
    ]
    if not is_user and on_retry is not None:
        menu_items.append(_act(ft.Icons.REFRESH, "Retry", on_retry))
        if on_retry_edit is not None:
            menu_items.append(_act(ft.Icons.EDIT_NOTE,
                                   "Retry with edits…", on_retry_edit))
    if not is_user and on_template is not None:
        menu_items.append(_act(ft.Icons.TEXT_SNIPPET,
                               "Save as template", on_template))
    menu_items.append(_act(ft.Icons.DELETE_OUTLINE,
                           "Delete", on_delete or (lambda m: None)))

    actions_menu = ft.PopupMenuButton(
        icon=ft.Icons.MORE_VERT, icon_size=16,
        icon_color=ft.Colors.ON_SURFACE_VARIANT,
        tooltip="Message actions",
        items=menu_items,
    )

    # speaker (TTS) button sits in the meta row for AI bubbles: one tap
    # speaks the whole reply (Groq TTS with the same key as chat)
    speak_btn = None
    if show_speak and not is_user and not streaming and not msg.error:
        speak_btn = ft.IconButton(
            icon=ft.Icons.RECORD_VOICE_OVER, icon_size=14,
            icon_color=ft.Colors.ON_SECONDARY_CONTAINER,
            tooltip="Read aloud (Groq TTS — same key)",
            style=ft.ButtonStyle(padding=0),
            on_click=lambda e: asyncio.ensure_future(
                on_speak(msg) if on_speak else None),
        )

    # meta row as a WRAPPING Row: at phone-portrait widths a plain Row with
    # timestamp + model chip + edited chip + menu would overflow the bubble
    # (Flutter paints a striped overflow banner). Wrap flows the chips onto
    # extra lines instead. `_fmt_ts(...) or _SKIP` keeps falsy values out of
    # the controls list (a bare "" in a Row is a latent layout error).
    _SKIP = ft.Container()

    def _toggle_ts(e) -> None:
        """Tap the time chip: HH:MM ↔ full date (no menu needed)."""
        t = e.control.content
        short = _fmt_ts(msg.ts)
        t.value = (short if t.value != short
                   else time.strftime("%a %d %b %Y %H:%M", time.localtime(msg.ts or 0)))
        try:
            e.control.update()
        except Exception:  # noqa: BLE001
            pass

    meta_row = ft.Row(
        controls=[_fmt_ts(msg.ts) and ft.Container(
            content=ft.Text(_fmt_ts(msg.ts), size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            ink=True, tooltip="Tap for full time", on_click=_toggle_ts,
        ) or _SKIP] + chips + ([speak_btn] if speak_btn is not None else []) + [actions_menu],
        spacing=8, run_spacing=4, wrap=True,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    # messenger grouping: tighten the corners that touch a same-sender
    # neighbour (user = right edge, assistant = left edge); outer corners
    # keep the full bubble radius so each group reads as one block
    if is_user:
        tl, tr, br, bl = R_BUBBLE, R_BUBBLE, R_BUBBLE, R_BUBBLE
        if group_pos in ("middle", "last"):
            tr = R_GROUP      # same sender above → top-right tight
        if group_pos in ("middle", "first"):
            br = R_GROUP      # same sender below → bottom-right tight
    else:
        tl, tr, br, bl = R_BUBBLE, R_BUBBLE, R_BUBBLE, R_BUBBLE
        if group_pos in ("middle", "last"):
            tl = R_GROUP
        if group_pos in ("middle", "first"):
            bl = R_GROUP
    bubble = ft.Container(
        content=ft.Column(
            ([ft.Row([
                ft.ProgressRing(width=12, height=12, stroke_width=2,
                                color=ft.Colors.SECONDARY),
                ft.Text(msg.status, size=TS_LABEL_SM, italic=True,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8, tight=True)] if msg.status else []) +
            ([_tool_cards(msg)] if msg.tool_calls else []) +
            [body, meta_row], spacing=8),
        padding=ft.Padding.all(12),
        bgcolor=(err_color or (ft.Colors.with_opacity(0.14, ACCENT) if is_user
                               else ft.Colors.SURFACE_CONTAINER if dark
                               else ft.Colors.SURFACE_CONTAINER_LOW)),
        border_radius=ft.BorderRadius(tl, tr, br, bl),
        # failed sends get a visible error outline; find matches get a
        # highlight ring (current match in accent), normal bubbles a hairline
        border=(ft.Border.all(1, ft.Colors.ERROR) if msg.error
                else (ft.Border.all(1.5, ACCENT if dark else ACCENT_DARK)
                      if find_current
                      else (ft.Border.all(1, ft.Colors.with_opacity(0.35, ft.Colors.SECONDARY))
                            if find_query and find_query.lower() in (msg.content or "").lower()
                            else ft.Border.all(1, ft.Colors.with_opacity(0.07, ft.Colors.OUTLINE))))),
        animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
    )

    # HORIZONTAL expand inside a Row is safe (Rows give children bounded
    # width); it was VERTICAL expand in the unbounded-height ListView that
    # caused v1.0.0's gray squares. A horizontally-expanding bubble gets a
    # hard width bound, which forces the Markdown (a scrollable widget) to
    # WRAP its text instead of measuring an unbounded intrinsic width and
    # painting the text off-screen — the portrait-mode "text disappears /
    # doesn't wrap" bug seen at widths below ~800px.
    # BUT expand always fills the share, so a two-word "hi" would become a
    # fat 75% bar. For short user messages we can restore the hugging look
    # WITHOUT triggering the raster bug (Markdown in an intrinsic-width
    # context gets skipped by the flet-web raster at portrait widths):
    # keep expand=3 (bounded, always paints) but wrap the bubble in a
    # Row whose END alignment lets the CONTAINER hug while the outer Row
    # keeps the layout — i.e. paint through an expanding shell, hug with
    # an inner intrinsic bubble.
    _needs_wrap = ("\n" in msg.content or len(msg.content) > 80
                   or "```" in msg.content)
    if is_user:
        if not _needs_wrap:
            # short message: inner bubble stays intrinsic (hugs text) inside
            # a transparent expanding shell — the shell gives the raster a
            # bounded-width control to paint (v1.0.2 lesson) while the inner
            # Container aligns right within it.
            # v1.4 fix: the empty gutter goes on the LEFT so short user
            # bubbles hug the RIGHT edge like every messenger — the old
            # [shell, spacer] order left them floating at the 75% mark.
            return ft.Row(
                controls=[
                    ft.Container(expand=1),
                    ft.Container(expand=3, alignment=ft.Alignment(1, -1),
                                 content=bubble),
                ],
                spacing=0,
                vertical_alignment=ft.CrossAxisAlignment.START,
            )
        # long/complex message: 3:1 split = 75% bubble + gutter
        bubble.expand = 3
        return ft.Row(
            controls=[ft.Container(expand=1), bubble],
            spacing=0,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
    bubble.expand = True
    return ft.Row(
        controls=[bubble],
        vertical_alignment=ft.CrossAxisAlignment.START,
    )


# ============================================================ chat screen
class ChatScreen:
    """Main chat view: message list, composer, streaming, message actions."""

    def __init__(self, app: "TakApp", chat: "Chat"):
        self.app = app
        self.page = app.page
        self.chat = chat
        self.store = app.store
        self.prefs = app.store.prefs
        self.dark = app.dark
        self.streaming = False
        self.stop_event: Optional[asyncio.Event] = None
        self._last_paint = 0.0
        # tooltip reflects the queue mode: while streaming, Send = "queue it"
        busy_tooltip = "Queue message (reply in progress)"
        # in-place editing state (ChatGPT-style): which msg is being edited
        self.editing_msg: Optional[Msg] = None
        self.edit_draft: str = ""
        # find-in-chat state (v1.3): query + which match is "current"
        self.find_query: str = ""
        self.find_pos: int = 0

        self.composer = ft.TextField(
            hint_text="Message TakGroq…",
            multiline=True, min_lines=1, max_lines=5,
            border_radius=24, filled=True, shift_enter=True,  # composer pill
            content_padding=ft.Padding.symmetric(horizontal=16, vertical=12),
            on_submit=lambda e: asyncio.ensure_future(self.send()),
            on_change=lambda e: self._on_composer_change(),
        )
        self.send_btn = ft.IconButton(
            icon=ft.Icons.SEND_ROUNDED, bgcolor=ACCENT if self.dark else ACCENT_DARK,
            icon_color="#FFFFFF", tooltip=busy_tooltip, style=ft.ButtonStyle(shape=ft.CircleBorder()),
            on_click=lambda e: asyncio.ensure_future(self.send()),
        )
        self.stop_btn = ft.IconButton(
            icon=ft.Icons.STOP_CIRCLE_ROUNDED, bgcolor=ft.Colors.ERROR,
            icon_color="#FFFFFF", tooltip="Stop", visible=False,
            style=ft.ButtonStyle(shape=ft.CircleBorder()),
            on_click=lambda e: self.stop(),
        )
        # messages that arrived while the user was scrolled up
        self._new_while_away = 0
        # v1.6 tools the user marked "Always allow" in this chat session
        self._session_allowed: set = set()
        # jump-to-latest button: sits at the left of the composer row;
        # hidden while we're already at the bottom
        self.jump_btn = ft.IconButton(
            icon=ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED,
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
            icon_color=ft.Colors.ON_SURFACE_VARIANT,
            tooltip="Jump to latest", visible=False,
            style=ft.ButtonStyle(shape=ft.CircleBorder(),
                                 side=ft.BorderSide(1, ft.Colors.with_opacity(0.12, ft.Colors.OUTLINE))),
            on_click=lambda e: self._scroll_bottom(),
        )
        self.msgs_view = ft.ListView(
            spacing=4, padding=ft.Padding.symmetric(vertical=8, horizontal=12),
            expand=True, auto_scroll=True,
            on_scroll=lambda e: self._on_scroll(e),
        )
        # composer starts empty: begin with the send button dimmed
        self.send_btn.disabled = True
        self.send_btn.bgcolor = ft.Colors.with_opacity(0.30, ft.Colors.OUTLINE)
        # one-tap templates (same sheet as the ⋮ menu, now reachable
        # without leaving the keyboard) + near-cap char counter
        self.tpl_btn = ft.IconButton(
            icon=ft.Icons.TEXT_SNIPPET_OUTLINED, icon_size=20,
            icon_color=ft.Colors.ON_SURFACE_VARIANT,
            tooltip="Templates",
            on_click=lambda e: self.open_templates(),
        )
        self.counter = ft.Text("", size=TS_LABEL_SM,
                               color=ft.Colors.ON_SURFACE_VARIANT,
                               visible=False)
        self.rebuild()

    def _on_composer_change(self) -> None:
        """Composer typed → keep the send button in sync AND persist the
        per-chat draft (v1.3: unsent text survives app restarts)."""
        self._sync_send_state()
        self._save_draft()

    def _save_draft(self) -> None:
        """Remember the composer's unsent text for this chat. Drafts live
        in prefs.drafts[chat_id] so they ride along with the rest of the
        settings file; saving on every keystroke is fine (atomic write)."""
        try:
            drafts = dict(getattr(self.prefs, "drafts", None) or {})
            val = (self.composer.value or "").strip()
            if val:
                drafts[self.chat.id] = val
            else:
                drafts.pop(self.chat.id, None)
            self.prefs.drafts = drafts
            self.store.save_prefs()
        except Exception:  # noqa: BLE001
            pass

    def _load_draft(self) -> None:
        try:
            val = str((getattr(self.prefs, "drafts", None) or {}).get(self.chat.id, "")
                      or "")
            if val and not (self.composer.value or "").strip():
                self.composer.value = val
        except Exception:  # noqa: BLE001
            pass

    def _sync_send_state(self) -> None:
        """Dim the send button while the composer is empty (affordance, not
        a hard block — the send() path also guards against empty text), and
        show the char budget once the draft approaches the cap."""
        try:
            has_text = bool((self.composer.value or "").strip())
            enabled_now = not self.send_btn.disabled
            changed = False
            if has_text != enabled_now:
                # flet 1.1.4 uses `disabled` (not `enabled`)
                self.send_btn.disabled = not has_text
                self.send_btn.bgcolor = ((ACCENT if self.dark else ACCENT_DARK) if has_text
                                         else ft.Colors.with_opacity(0.30, ft.Colors.OUTLINE))
                changed = True
            n = len(self.composer.value or "")
            over_budget = n >= int(MAX_INPUT_CHARS * 0.8)
            if over_budget != self.counter.visible or (over_budget and changed):
                self.counter.visible = over_budget
                self.counter.value = f"{n:,} / {MAX_INPUT_CHARS:,}"
                changed = True
            elif over_budget:
                self.counter.value = f"{n:,} / {MAX_INPUT_CHARS:,}"
                changed = True
            if changed:
                self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _on_scroll(self, e) -> None:
        """Show the jump-to-bottom pill when the user is away from the bottom.
        While away, incoming messages bump a +N badge instead of jumping."""
        try:
            offset = float(getattr(e, "offset", 0) or 0)
            max_off = float(getattr(e, "max_scroll_extent", 0) or 0)
            at_bottom = max_off <= 0 or offset >= max_off - 400
            if at_bottom:
                self._new_while_away = 0
                self._sync_jump_badge()
            if self.jump_btn.visible == at_bottom:
                self.jump_btn.visible = not at_bottom
                self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _sync_jump_badge(self) -> None:
        """Reflect the unread count on the jump pill (0 → no badge)."""
        n = getattr(self, "_new_while_away", 0)
        badge = (ft.Badge(label=ft.Text(f"+{n}", size=9,
                                        color=ft.Colors.ON_SECONDARY),
                          bgcolor=ACCENT if self.dark else ACCENT_DARK)
                 if n > 0 else None)
        if self.jump_btn.badge != badge:
            self.jump_btn.badge = badge
            try:
                self.page.update()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ rendering
    def rebuild(self) -> None:
        msgs = self.chat.messages
        ctrls = []
        for i, m in enumerate(msgs):
            # grouping: consecutive messages from the same side form one
            # visual block — the bubble radius tightens on connected corners
            prev_role = msgs[i - 1].role if i > 0 else None
            next_role = msgs[i + 1].role if i + 1 < len(msgs) else None
            first = prev_role != m.role
            last = next_role != m.role
            pos = ("single" if first and last else
                   "first" if first else "last" if last else "middle")
            ctrls.append(self._render_msg(m, group_pos=pos))
        self.msgs_view.controls = ctrls
        if not self.chat.messages:
            self.msgs_view.controls = [self._empty_state()]

    def _render_msg(self, m: Msg, group_pos: str = "single") -> ft.Control:
        is_editing = (self.editing_msg is not None and m is self.editing_msg)
        prefs = self.prefs
        return message_bubble(
            m, self.app.dark, group_pos=group_pos,
            streaming=self.streaming and m is self.chat.messages[-1],
            on_edit=self.edit_msg, on_copy=self.copy_msg,
            on_retry=self.retry_msg, on_delete=self.delete_msg,
            editing=is_editing,
            on_edit_save=self._save_edit if is_editing else None,
            on_edit_cancel=self._cancel_edit if is_editing else None,
            edit_value=self.edit_draft if is_editing else "",
            on_edit_change=(lambda v: self._set_draft(v)) if is_editing else None,
            font_px=FONT_SIZES.get(getattr(prefs, "font_size", "medium"), 15),
            show_speak=_HAS_FLET_AUDIO and getattr(prefs, "tts_enabled", True),
            on_speak=self.speak_msg,
            line_numbers=getattr(prefs, "code_line_numbers", False),
            wrap_code=getattr(prefs, "code_wrap", True),
            on_template=self.save_template,
            on_retry_edit=self.retry_with_edit,
            on_queued_remove=self.remove_queued,
            find_query=self.find_query,
            find_current=(self._current_find_msg() is m),
        )

    def _set_draft(self, v: str) -> None:
        self.edit_draft = v

    def _current_find_msg(self) -> Optional[Msg]:
        """The message the find bar currently points at (None if no match)."""
        if not self.find_query:
            return None
        matches = self.find_matches()
        if not matches:
            return None
        return matches[self.find_pos % len(matches)][1]

    def _empty_state(self) -> ft.Control:
        pers = personalization_summary(self.prefs)
        sugg = ft.Row(
            controls=[
                ft.Container(
                    content=ft.Text("Explain something", size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                    height=40, alignment=ft.Alignment.CENTER,
                    padding=ft.Padding.symmetric(horizontal=16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_FULL, ink=True,
                    on_click=lambda e: self._suggest("Explain "),
                ),
                ft.Container(
                    content=ft.Text("Write code", size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                    height=40, alignment=ft.Alignment.CENTER,
                    padding=ft.Padding.symmetric(horizontal=16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_FULL, ink=True,
                    on_click=lambda e: self._suggest("Write code that "),
                ),
                ft.Container(
                    content=ft.Text("Summarize a topic", size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                    height=40, alignment=ft.Alignment.CENTER,
                    padding=ft.Padding.symmetric(horizontal=16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_FULL, ink=True,
                    on_click=lambda e: self._suggest("Summarize "),
                ),
            ],
            # wrap onto new lines on narrow phones instead of overflowing
            alignment=ft.MainAxisAlignment.CENTER, spacing=8, run_spacing=8, wrap=True,
        )
        return ft.Container(
            # NO expand=True here — this lives INSIDE a ListView (unbounded
            # height); expand would blow up layout (gray squares bug).
            alignment=ft.Alignment.CENTER,
            padding=ft.Padding.only(top=80),
            content=ft.Column([
                ft.Container(  # icon in a tonal circle — matches list empty states
                    width=96, height=96, alignment=ft.Alignment.CENTER,
                    bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.OUTLINE),
                    border_radius=R_FULL,
                    content=ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, size=44,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                ),
                ft.Text("Ask me anything", size=TS_TITLE_LG, weight=ft.FontWeight.W_600),
                ft.Text("Powered by Groq's fastest models.", size=TS_BODY_MD,
                        color=ft.Colors.ON_SURFACE_VARIANT),
                *([ft.Container(
                    content=ft.Text(pers, size=12, color=ft.Colors.SECONDARY),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=4),
                    bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                    border_radius=R_FULL)] if pers else []),
                ft.Container(height=8),
                sugg,
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8, tight=True),
        )

    def _suggest(self, prefix: str) -> None:
        self.composer.value = prefix
        self.page.update()
        try:
            self.composer.focus()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ TTS
    async def speak_msg(self, msg: Msg) -> None:
        """Speaker button on an AI bubble: speak the reply via Groq TTS."""
        await speak_text(self.page, self.prefs, msg.content)

    # ------------------------------------------------------------ templates
    def save_template(self, msg: Msg) -> None:
        text = (msg.content or "").strip()
        if not text:
            return
        tpl = Template(id=uuid.uuid4().hex, text=text[:MAX_INPUT_CHARS])
        self.store.upsert_template(tpl)
        toast(self.page, "Saved as template")

    def open_templates(self) -> None:
        """Bottom sheet with saved templates: tap to insert into the
        composer, long-press the icon to delete."""
        page = self.page
        dark = self.app.dark
        templates = self.store.load_templates()

        def _insert(t: Template):
            cur = (self.composer.value or "")
            add = t.text
            self.composer.value = (cur + ("\n" if cur else "") + add).strip()
            self._sync_send_state()
            self._save_draft()
            self.composer.focus()   # keep typing without re-tapping
            page.pop_dialog() if False else None
            try:
                page.close_dialog()
            except Exception:  # noqa: BLE001
                pass
            page.update()

        def _del(t: Template):
            self.store.delete_template(t.id)
            try:
                page.close_dialog()
            except Exception:  # noqa: BLE001
                pass
            self.open_templates()     # reopen refreshed

            def _undo():
                self.store.upsert_template(t)
                self.open_templates()

            toast_action(page, "Template deleted", "Undo", _undo)

        rows = []
        for t in templates:
            rows.append(ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.TEXT_SNIPPET, size=16,
                            color=ft.Colors.SECONDARY),
                    ft.Container(expand=True, content=ft.Text(
                        t.text[:90], size=TS_BODY_MD, max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS), ink=True,
                        on_click=lambda e, tt=t: _insert(tt)),
                    ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16,
                                  tooltip="Delete template",
                                  on_click=lambda e, tt=t: _del(tt)),
                ], spacing=8),
                padding=ft.Padding.symmetric(horizontal=12, vertical=4),
            ))
        if not rows:
            rows = [_empty_state(
                ft.Icons.TEXT_SNIPPET, "No templates yet",
                "Save one from a message's ⋮ menu → Save as template",
                dark=dark)]
        sheet = ft.BottomSheet(
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=8),
                content=ft.Column([
                    ft.Row([
                        ft.Text("Templates", size=16, weight=ft.FontWeight.W_700),
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=TS_TITLE_LG,
                                      on_click=lambda e: _close_sheet()),
                    ], spacing=4),
                    ft.Divider(height=1),
                    *rows[:30],
                    ft.Container(height=8),
                ], spacing=2, tight=True, scroll=ft.ScrollMode.AUTO),
            ),
        )

        def _close_sheet():
            sheet.open = False
            try:
                page.update()
            except Exception:  # noqa: BLE001
                pass

        page.show_dialog(sheet)
        sheet.open = True
        page.update()

    # ------------------------------------------------------------ find in chat
    def find_matches(self) -> list[tuple[int, Msg]]:
        """Indices+msgs whose content matches the find query, in order."""
        q = self.find_query.strip().lower()
        if not q:
            return []
        out = []
        for i, m in enumerate(self.chat.messages):
            if q in (m.content or "").lower():
                out.append((i, m))
        return out

    def open_find(self) -> None:
        """Show the find bar under the appbar (rebuild the chat view)."""
        self.find_pos = 0
        self.app.rebuild_current_view()

    def close_find(self) -> None:
        self.find_query = ""
        self.find_pos = 0
        self.app.rebuild_current_view()

    def find_next(self, delta: int = 1) -> None:
        matches = self.find_matches()
        if not matches:
            toast(self.page, "No matches" if self.find_query else "Type to search")
            return
        self.find_pos = (self.find_pos + delta) % len(matches)
        self.app.rebuild_current_view()

    # ------------------------------------------------------------ retry-with-edit
    async def retry_with_edit(self, msg: Msg) -> None:
        """Retry this AI reply, but open the PRECEDING user message for
        editing first (ChatGPT's 'edit & resubmit')."""
        if self.streaming:
            toast(self.page, "Wait for the current reply to finish", error=True)
            return
        idx = next((i for i, m in enumerate(self.chat.messages) if m is msg), None)
        if idx is None:
            return
        # find the user message right before this AI reply
        uidx = None
        for i in range(idx - 1, -1, -1):
            if self.chat.messages[i].role == "user":
                uidx = i
                break
        if uidx is None:
            toast(self.page, "No user message before this reply", error=True)
            return
        # drop the AI reply being retried (and anything after it), then
        # open the user message in the in-place editor — saving it
        # regenerates (existing _save_edit behavior)
        self.chat.messages = self.chat.messages[:uidx + 1]
        self.store.save_chat(self.chat)
        await self.edit_msg(self.chat.messages[-1])

    # ------------------------------------------------------------ auto-title
    def _maybe_auto_title(self) -> None:
        """After a successful exchange, title the chat in the background if
        it has no title yet (one tiny API call; failures are silent)."""
        chat = self.chat
        if (not getattr(self.prefs, "auto_title", True)
                or (chat.title or "").strip()
                or len(chat.messages) < AUTO_TITLE_TRIGGER):
            return

        async def _go():
            try:
                await auto_title_chat(self.store, self.prefs, chat)
            except Exception:  # noqa: BLE001
                pass
            try:
                self.app.refresh_chat_list()
                if self.app.chat_screen is self and self.app.view == "chat":
                    self.app._render()
            except Exception:  # noqa: BLE001
                pass
        asyncio.ensure_future(_go())


    # ------------------------------------------------------------ send/stream
    async def send(self) -> None:
        text = (self.composer.value or "").strip()[:MAX_INPUT_CHARS]
        if not text:
            return
        if not self.prefs.api_key:
            await self.app.show_key_dialog()
            return

        # v1.6: slash commands run instantly (local tools, no model)
        if text.startswith("/"):
            self.composer.value = ""
            self._save_draft()            # draft consumed
            self._sync_send_state()
            await self._run_command(text)
            return

        # ---- queue while a reply is streaming: the message persists to disk
        # immediately (queued=True), gets sent when the current stream ends,
        # and survives an app close/reopen.
        if self.streaming:
            q_msg = Msg(role="user", content=text, queued=True)
            self.chat.messages.append(q_msg)
            haptic(self.page, "light")
            if not self.chat.title:
                self.chat.title = text[:48]
            self.store.save_chat(self.chat)
            self.composer.value = ""
            self._save_draft()        # draft consumed: clear it on disk too
            self._sync_send_state()
            self.rebuild()
            self._scroll_bottom()
            self.page.update()
            toast(self.page, f"Queued — {self._queued_count()} waiting")
            return

        user_msg = Msg(role="user", content=text)
        ai_msg = Msg(role="assistant", content="", model=self.prefs.model)
        self.chat.messages += [user_msg, ai_msg]
        if not self.chat.title:
            self.chat.title = text[:48]
        self.store.save_chat(self.chat)

        self.composer.value = ""
        self._save_draft()            # sent: drop the persisted draft
        self._sync_send_state()      # re-dim send after clearing the composer
        self._set_busy(True)
        self.rebuild()
        self._scroll_bottom()
        self.page.update()

        self.stop_event = asyncio.Event()
        await self._stream(ai_msg)

    # ------------------------------------------------------------ queue
    def _queued_msgs(self) -> list[Msg]:
        return [m for m in self.chat.messages if m.role == "user" and m.queued]

    def _queued_count(self) -> int:
        return len(self._queued_msgs())

    def _pop_next_queued(self) -> Optional[Msg]:
        for m in self.chat.messages:
            if m.role == "user" and m.queued:
                return m
        return None

    def _drain_queue(self) -> None:
        """After a stream ends (or on app open): fire the next queued message.
        Called on the UI loop via asyncio.ensure_future by callers."""
        if self.streaming:
            return
        qm = self._pop_next_queued()
        if qm is None:
            return
        qm.queued = False            # becomes a normal, answered message
        ai_msg = Msg(role="assistant", content="", model=self.prefs.model)
        self.chat.messages.append(ai_msg)
        self.store.save_chat(self.chat)
        self._set_busy(True)
        self.rebuild()
        self._scroll_bottom()
        self.page.update()
        self.stop_event = asyncio.Event()
        asyncio.ensure_future(self._stream(ai_msg))

    def _clear_queue(self) -> None:
        """Remove all queued (still-unsent) messages from this chat."""
        had = self._queued_count()
        if not had:
            return
        self.chat.messages = [m for m in self.chat.messages if not m.queued]
        self.store.save_chat(self.chat)
        self.rebuild()
        self.page.update()
        toast(self.page, f"Cleared {had} queued message{'s' if had != 1 else ''}")

    async def _resume_queue(self) -> None:
        """App was reopened with queued messages in this chat: show a toast
        and start dispatching them one by one."""
        n = self._queued_count()
        if not n or self.streaming:
            return
        toast(self.page, f"Resuming {n} queued message{'s' if n != 1 else ''}")
        await asyncio.sleep(0.3)     # let the toast + first paint land
        self._drain_queue()

    async def _stream(self, ai_msg: Msg) -> None:
        prefs = self.prefs
        # queued (not yet dispatched) user messages stay OUT of the API
        # history; they'll join it when their turn comes
        history = []
        for m in self.chat.messages:
            if m is ai_msg or m.error or m.queued or m.local:
                continue
            if m.role == "assistant" and m.tool_calls:
                # one API assistant entry with tool_calls + one tool result
                # entry per call — Groq requires them paired
                history.append({
                    "role": "assistant", "content": m.content or "",
                    "tool_calls": [
                        {"id": tc.get("call_id") or f"call_{i}",
                         "type": "function",
                         "function": {"name": str(tc.get("name") or ""),
                                      "arguments": json.dumps(
                                          tc.get("args") or {},
                                          ensure_ascii=False)}}
                        for i, tc in enumerate(m.tool_calls)]})
                for i, tc in enumerate(m.tool_calls):
                    history.append({
                        "role": "tool",
                        "tool_call_id": tc.get("call_id") or f"call_{i}",
                        "content": str(tc.get("output") or "")[:WS_READ_CAP]})
            else:
                history.append({"role": m.role, "content": m.content})
        buf = ""
        aborted = False
        model = prefs.model or DEFAULT_MODEL

        def _on_usage(pt: int, ct: int, headers: dict, count_request: bool = True) -> None:
            try:
                self.store.usage.record(model, prompt_tokens=pt, completion_tokens=ct,
                                         headers=headers, count_request=count_request)
            except Exception:  # noqa: BLE001
                pass

        try:
            api_messages = build_api_messages(prefs, self.chat.system_prompt, history)
            # v1.6 agent mode: plugins expose tools the model may call
            tools = self.app.plugins.manifest()
            tools_broken = False      # model rejected the tools param once
            if tools:
                api_messages = api_messages + [
                    {"role": "system", "content": TOOLS_SYSTEM_NOTE}]
            loop_msgs = list(api_messages)
            hops = 0
            while True:
                res = await run_completion(
                    api_key=prefs.api_key, model=model, messages=loop_msgs,
                    base_url=prefs.base_url or GROQ_BASE,
                    max_tokens=prefs.max_tokens, temperature=prefs.temperature,
                    stop=self.stop_event, usage_callback=_on_usage,
                    tools=(None if (tools_broken or not tools) else tools),
                    on_delta=lambda d, full: (setattr(ai_msg, "content", full),
                                              self._paint_streaming(ai_msg)),
                    on_status=lambda t: (setattr(ai_msg, "status", t),
                                         self._paint_streaming(ai_msg)),
                )
                buf = res["content"]
                ai_msg.content = buf
                aborted = bool(res["aborted"])
                if aborted:
                    break
                if res["error"] is not None:
                    # some models reject function calling — retry once bare
                    if (tools and not tools_broken
                            and _tools_unsupported(res["error"].message)):
                        tools_broken = True
                        continue
                    ai_msg.error = True
                    ai_msg.content = f"⚠️ {res['error'].message}"
                    break
                if not res["tool_calls"]:
                    break
                if hops >= MAX_TOOL_HOPS:
                    ai_msg.status = ""
                    break
                hops += 1
                # execute every requested call, then let the model continue
                for i, call in enumerate(res["tool_calls"]):
                    tr = await self._execute_tool(ai_msg, call, f"call_{hops}_{i}")
                loop_msgs.append({
                    "role": "assistant", "content": res["content"] or "",
                    "tool_calls": [
                        {"id": c.get("id") or f"call_{hops}_{i}",
                         "type": "function",
                         "function": {"name": str(c.get("name") or ""),
                                      "arguments": str(c.get("arguments") or "{}")}}
                        for i, c in enumerate(res["tool_calls"])]})
                for i, call in enumerate(res["tool_calls"]):
                    tc = next((t for t in ai_msg.tool_calls
                               if t.get("call_id") == (call.get("id")
                                                      or f"call_{hops}_{i}")), None)
                    payload = (tc or {}).get("output", "")
                    loop_msgs.append({
                        "role": "tool",
                        "tool_call_id": call.get("id") or f"call_{hops}_{i}",
                        "content": str(payload)[:WS_READ_CAP]})
                ai_msg.status = ""
                self.rebuild()
                self._scroll_bottom()
                self.page.update()
                if self.stop_event is not None and self.stop_event.is_set():
                    aborted = True
                    break
        except Exception as ex:  # noqa: BLE001
            ai_msg.error = True
            ai_msg.content = f"⚠️ {ex}"
        finally:
            ai_msg.status = ""
            if aborted:
                ai_msg.content = (buf + "\n\n*(stopped)*").strip()
            elif not buf:
                if not ai_msg.error:
                    ai_msg.content = "(empty reply)"
            self._set_busy(False)
            self.stop_event = None
            self.chat.model = model        # v1.3: remember per-chat model
            self.store.save_chat(self.chat)
            self.rebuild()
            self.app.refresh_chat_list()
            self.page.update()
            # auto-title the chat after the first full exchange (v1.3)
            if not ai_msg.error:
                self._maybe_auto_title()
            # auto-process the next queued message, if any (persisted queue)
            if self._queued_count():
                self._drain_queue()

    def _paint_streaming(self, ai_msg: Msg) -> None:
        """Throttled repaint of only the streaming bubble (>=80ms apart)."""
        now = time.monotonic()
        if now - self._last_paint < 0.08:
            return
        self._last_paint = now
        if self.msgs_view.controls and self.chat.messages:
            self.msgs_view.controls[-1] = self._render_msg(ai_msg)
        if self.jump_btn.visible:
            self._new_while_away = getattr(self, "_new_while_away", 0) + 1
            self._sync_jump_badge()
        self.page.update()

    def _set_busy(self, busy: bool) -> None:
        self.streaming = busy
        # composer STAYS enabled while streaming — typing sends the message
        # to the persistent queue instead of being blocked. The hint states
        # what Enter will do RIGHT NOW so queueing is never a surprise.
        self.composer.hint_text = ("Queue a message — sent when this reply ends…"
                                   if busy else "Message TakGroq…")
        self.send_btn.visible = not busy
        self.stop_btn.visible = busy
        if not busy:
            haptic(self.page, "light")   # reply landed

    def stop(self) -> None:
        if self.stop_event:
            self.stop_event.set()

    def note_new_message(self) -> None:
        """A message arrived; badge it if the user is away from the bottom."""
        if self.jump_btn.visible:
            self._new_while_away = getattr(self, "_new_while_away", 0) + 1
            self._sync_jump_badge()
        self._scroll_bottom()

    def _scroll_bottom(self) -> None:
        try:
            coro = self.msgs_view.scroll_to(offset=-1, duration=250)
            if asyncio.iscoroutine(coro):
                asyncio.ensure_future(coro)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ actions
    async def edit_msg(self, msg: Msg) -> None:
        """ChatGPT-style in-place edit: the bubble swaps to an editor with
        Save / Cancel (no tiny dialog)."""
        if self.streaming:
            toast(self.page, "Wait for the current reply to finish", error=True)
            return
        self.editing_msg = msg
        self.edit_draft = msg.content
        self.rebuild()
        self._scroll_bottom()
        self.page.update()

    def _cancel_edit(self) -> None:
        self.editing_msg = None
        self.edit_draft = ""
        self.rebuild()
        self.page.update()

    async def _save_edit(self) -> None:
        """Apply the in-place edit. User messages: truncate the conversation
        after them and regenerate (ChatGPT behavior). AI messages: keep the
        edited text (user can then tap Retry to regenerate)."""
        msg = self.editing_msg
        new = (self.edit_draft or "").strip()
        self.editing_msg = None
        self.edit_draft = ""
        if msg is None or not new or new == msg.content:
            self.rebuild()
            self.page.update()
            return
        msg.content = new
        msg.edited = True
        if msg.role == "user":
            # drop everything after the edited user message, then regenerate
            idx = next((i for i, m in enumerate(self.chat.messages) if m is msg), None)
            if idx is not None:
                self.chat.messages = self.chat.messages[:idx + 1]
            self.store.save_chat(self.chat)
            self.rebuild()
            self.page.update()
            self._regenerate()
        else:
            self.store.save_chat(self.chat)
            self.rebuild()
            self.app.refresh_chat_list()
            self.page.update()

    async def copy_msg(self, msg: Msg) -> None:
        await copy_text(self.page, msg.content)

    async def _run_command(self, text: str) -> None:
        """Slash commands: instant local tools — no model call, works even
        while a reply is streaming."""
        parts = text[1:].split(None, 1)
        cmd = (parts[0] if parts else "").lower().strip()
        rest = parts[1].strip() if len(parts) > 1 else ""
        pm = self.app.plugins
        ctx = ToolContext(app=self.app, page=self.page, chat=self.chat,
                          ws_root=self.store.workspace_for(self.chat.id))

        def _done(output: str, ok: bool = True) -> None:
            um = Msg(role="user", content=text, local=True)
            am = Msg(role="assistant", content=output, local=True,
                     model="slash")
            if not ok:
                am.error = True
            self.chat.messages += [um, am]
            if not self.chat.title:
                self.chat.title = text[:48]
            self.store.save_chat(self.chat)
            self.rebuild()
            self._scroll_bottom()
            self.page.update()

        if cmd in ("help", "?"):
            _done("Commands (run instantly, no model):\n"
                  "/ls — list this chat's workspace files\n"
                  "/read <file> — show a file's content\n"
                  "/write <file> <text> — save a text file\n"
                  "/rm <file> — delete a file\n"
                  "/tools — tools the model can use in this chat\n"
                  "Anything else: just ask in plain language.")
            return
        if cmd == "tools":
            lines = []
            for p in pm.ready():
                for t in p.tools():
                    mark = " (needs your OK)" if t.danger else ""
                    lines.append(f"{t.name}{mark} — {t.description[:90]}")
            _done("\n".join(lines) if lines else
                  "No plugins ready — enable some in Settings → Plugins.")
            return
        if cmd == "ls":
            tr = await pm.execute("workspace", "list_files", {}, ctx)
            _done(tr.output, tr.ok)
            return
        if cmd in ("read", "cat"):
            if not rest:
                _done("Usage: /read <file>", ok=False)
                return
            tr = await pm.execute("workspace", "read_file", {"name": rest}, ctx)
            _done(tr.output, tr.ok)
            return
        if cmd == "write":
            fname, _, content = rest.partition(" ")
            if not fname or not content.strip():
                _done("Usage: /write <file> <text>", ok=False)
                return
            tr = await pm.execute("workspace", "write_file",
                                  {"name": fname, "content": content}, ctx)
            _done(tr.output, tr.ok)
            return
        if cmd in ("rm", "del"):
            if not rest:
                _done("Usage: /rm <file>", ok=False)
                return

            def _rm():
                async def _go():
                    tr = await pm.execute("workspace", "delete_file",
                                          {"name": rest}, ctx)
                    _done(tr.output, tr.ok)
                asyncio.ensure_future(_go())
            confirm_dialog(self.page, f"Delete {rest}?",
                           "This removes the file from this chat's workspace.",
                           yes_text="Delete", on_yes=_rm)
            return
        _done(f"Unknown command /{cmd} — try /help", ok=False)

    # ------------------------------------------------------------ v1.6 tools
    async def _execute_tool(self, ai_msg: Msg, call: dict, fallback_id: str) -> "ToolResult":
        """Run one tool the model asked for: permission gate → manager →
        record a card on the bubble."""
        raw_name = str(call.get("name") or "")
        pid, _, tool_name = raw_name.partition("__")
        try:
            args = json.loads(call.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except ValueError:
            args = {}
        found = self.app.plugins.find(pid, tool_name) if tool_name else None
        if found is None:
            tr = ToolResult.error(f"Unknown tool \"{raw_name}\".")
            self._record_tool_call(ai_msg, call, fallback_id, raw_name, args, tr)
            return tr
        plugin, tool = found
        gate = f"{pid}__{tool_name}"
        if tool.danger and gate not in self._session_allowed:
            verdict = await self._confirm_tool(plugin, tool, args)
            if verdict == "no":
                tr = ToolResult.error("The user denied this action.")
                self._record_tool_call(ai_msg, call, fallback_id, raw_name, args, tr)
                return tr
            if verdict == "always":
                self._session_allowed.add(gate)
        ctx = ToolContext(app=self.app, page=self.page, chat=self.chat,
                          ws_root=self.store.workspace_for(self.chat.id))
        tr = await self.app.plugins.execute(pid, tool_name, args, ctx)
        self._record_tool_call(ai_msg, call, fallback_id, raw_name, args, tr)
        return tr

    def _record_tool_call(self, ai_msg: Msg, call: dict, fallback_id: str,
                          name: str, args: dict, tr: "ToolResult") -> None:
        ai_msg.tool_calls = ai_msg.tool_calls + [{
            "call_id": call.get("id") or fallback_id,
            "name": name, "args": {k: v for k, v in (args or {}).items()
                                   if isinstance(v, (str, int, float, bool))},
            "ok": bool(tr.ok), "output": tr.short()}]
        try:
            self.store.save_chat(self.chat)
        except Exception:  # noqa: BLE001
            pass

    async def _confirm_tool(self, plugin: "Plugin", tool: "Tool",
                            args: dict) -> str:
        """Ask before a dangerous tool runs. Returns once | always | no."""
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        try:
            preview = json.dumps(args, ensure_ascii=False)
        except (TypeError, ValueError):
            preview = str(args)
        preview = preview if len(preview) <= 220 else preview[:220] + "…"

        def _done(v):
            if not fut.done():
                fut.set_result(v)
            try:
                self.page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Allow {plugin.name} to run?", size=18,
                          weight=ft.FontWeight.W_700),
            content=ft.Container(width=320, content=ft.Column([
                ft.Text(f"{tool.name}", size=TS_BODY_MD,
                        weight=ft.FontWeight.W_600),
                ft.Text(preview, size=TS_LABEL_SM,
                        font_family="monospace", selectable=True,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8, tight=True)),
            actions=[
                ft.TextButton(content=ft.Text("Always in this chat"),
                              on_click=lambda e: _done("always")),
                ft.TextButton(content=ft.Text("Allow once"),
                              on_click=lambda e: _done("once")),
                ft.FilledButton(
                    content=ft.Text("Deny", weight=ft.FontWeight.W_600),
                    style=ft.ButtonStyle(
                        bgcolor=ft.Colors.ERROR,
                        color=ft.Colors.ON_ERROR),
                    on_click=lambda e: _done("no")),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.page.show_dialog(dlg)
        try:
            return await fut
        except Exception:  # noqa: BLE001
            return "no"

    def open_workspace(self) -> None:
        """Files sheet: what's saved in this chat's private workspace."""
        page = self.page
        ws = self.store.workspace_for(self.chat.id)
        try:
            files = sorted((p for p in ws.iterdir() if p.is_file()),
                           key=lambda p: p.name.lower())
        except OSError:
            files = []

        def _close():
            try:
                page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass

        def _preview(f: Path) -> None:
            try:
                content = f.read_text("utf-8", errors="replace")[:8000]
            except OSError:
                content = "(could not read the file)"
            dlg = ft.AlertDialog(
                title=ft.Text(f.name, size=16, weight=ft.FontWeight.W_700),
                content=ft.Container(
                    width=340, height=420,
                    content=ft.Column([
                        ft.Container(content=ft.Text(
                            content or "(empty file)", size=TS_BODY_MD,
                            selectable=True, font_family="monospace"),
                            expand=True, padding=ft.Padding.all(8),
                            bgcolor=(ft.Colors.SURFACE_CONTAINER if self.dark
                                     else ft.Colors.SURFACE_CONTAINER_LOWEST),
                            border_radius=R_SM),
                    ], spacing=8, scroll=ft.ScrollMode.AUTO)),
                actions=[
                    ft.TextButton(
                        content=ft.Text("Copy"),
                        on_click=lambda e: (asyncio.ensure_future(
                            copy_text(page, content)),
                            page.pop_dialog())),
                    ft.FilledButton(content=ft.Text("Close"),
                                    on_click=lambda e: page.pop_dialog()),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            page.show_dialog(dlg)

        rows = [ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.DESCRIPTION_OUTLINED, size=16,
                        color=ft.Colors.SECONDARY),
                ft.Text(f.name, size=TS_BODY_MD, expand=True, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(f"{f.stat().st_size:,} B", size=TS_LABEL_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8), ink=True, on_click=lambda e, ff=f: _preview(ff),
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        ) for f in files]
        if not rows:
            rows = [ft.Container(padding=ft.Padding.all(12),
                                content=ft.Text(
                "No files yet. Ask the model to save one, or use "
                "/write <file> <text>.", size=TS_BODY_SM,
                color=ft.Colors.ON_SURFACE_VARIANT))]
        sheet = ft.BottomSheet(
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=8),
                content=ft.Column([
                    ft.Row([
                        ft.Icon(ft.Icons.FOLDER_OPEN, size=16,
                                color=ft.Colors.SECONDARY),
                        ft.Text("Workspace files", size=16,
                                weight=ft.FontWeight.W_700),
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=18,
                                      on_click=lambda e: _close()),
                    ], spacing=4),
                    ft.Divider(height=1),
                    ft.Container(height=8),
                    *rows,
                ], spacing=2, tight=True, scroll=ft.ScrollMode.AUTO),
            ),
            show_drag_handle=True,
            on_dismiss=lambda e: None,
        )
        page.show_dialog(sheet)

    def remove_queued(self, msg: Msg) -> None:
        """Drop one queued message (the ✕ on its chip)."""
        if msg in self.chat.messages:
            self.chat.messages.remove(msg)
            haptic(self.page, "light")
            self.store.save_chat(self.chat)
            self.rebuild()
            self.app.rebuild_current_view()   # refresh the queue banner count
            self.page.update()

    async def retry_msg(self, msg: Msg) -> None:
        """Retry an AI message: drop it (and everything after) and regenerate."""
        if self.streaming:
            toast(self.page, "Wait for the current reply to finish", error=True)
            return
        idx = next((i for i, m in enumerate(self.chat.messages) if m is msg), None)
        if idx is None:
            return
        self.chat.messages = self.chat.messages[:idx]
        self.store.save_chat(self.chat)
        self._regenerate()

    async def delete_msg(self, msg: Msg) -> None:
        confirm_dialog(
            self.page, "Delete message?",
            "This removes the message from this chat. It cannot be undone.",
            on_yes=lambda: self._do_delete(msg),
        )

    def _do_delete(self, msg: Msg) -> None:
        if msg in self.chat.messages:
            self.chat.messages.remove(msg)
            self.store.save_chat(self.chat)
            self.rebuild()
            self.page.update()

    def _regenerate(self) -> None:
        """Ask the model again with the current history (after edit/retry)."""
        if self.streaming:
            return
        ai_msg = Msg(role="assistant", content="", model=self.prefs.model)
        self.chat.messages.append(ai_msg)
        self._set_busy(True)
        self.rebuild()
        self._scroll_bottom()
        self.page.update()
        self.stop_event = asyncio.Event()
        asyncio.ensure_future(self._stream(ai_msg))


# ============================================================ schedules page
def fmt_when_label(sch: Schedule) -> str:
    """Recurring pattern label: 'Daily', 'Every 3 days', 'Weekly (Mon)'."""
    if sch.kind == "once":
        return "One time"
    if sch.kind == "daily":
        return "Daily" if sch.interval == 1 else f"Every {sch.interval} days"
    if sch.kind == "weekly" and sch.weekday >= 0:
        wd = ["Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday", "Sunday"][sch.weekday]
    else:
        try:
            wd = time.strftime("%A", time.localtime(sch.at))
        except Exception:  # noqa: BLE001
            wd = ""
    base = "Weekly" if sch.interval == 1 else f"Every {sch.interval} weeks"
    return f"{base} ({wd})" if wd else base


def build_schedules_page(app: "TakApp") -> ft.Control:
    """All scheduled messages with enable toggle, Run now, Edit and Delete."""
    page = app.page
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK
    schedules = app.store.load_schedules()
    chats = {c.id: c for c in app.store.list_chats()}
    # v1.3: schedules exist but the key is gone → nothing can ever fire;
    # say so instead of silently idling (roadmap bugfix)
    waiting = [s for s in schedules if s.enabled and not s.done and not s.expired]
    no_key_banner = None
    if waiting and not app.prefs.api_key:
        no_key_banner = ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            bgcolor=ft.Colors.ERROR_CONTAINER,
            border_radius=R_SM,
            content=ft.Row([
                ft.Icon(ft.Icons.KEY_OFF, size=16, color=ft.Colors.ON_ERROR_CONTAINER),
                ft.Text(f"{len(waiting)} schedule{'s' if len(waiting) != 1 else ''} "
                        "waiting — add your Groq API key in Settings",
                        size=12, color=ft.Colors.ON_ERROR_CONTAINER, expand=True),
            ], spacing=8),
        )

    def _toggle(sch: Schedule, sw: ft.Switch):
        sch.enabled = bool(sw.value)
        if sch.enabled and sch.expired:
            # re-enabling an expired one-time schedule re-arms it only if
            # its saved time is still in the future; else prompt an edit
            if sch.next_run() <= time.time():
                toast(page, "That time is already past — edit the schedule "
                            "to pick a new one", error=True)
                sch.enabled = False
                app.rebuild_current_view()
                return
            sch.expired = False
        app.store.upsert_schedule(sch)
        app.rebuild_current_view()

    def _delete(sch: Schedule):
        app.store.delete_schedule(sch.id)
        app.rebuild_current_view()

    def _edit(sch: Schedule):
        asyncio.ensure_future(app.show_schedule_dialog(edit=sch))

    def _run(sch: Schedule):
        async def _go():
            out = await app.scheduler.run_now(sch)
            if out == "ok":
                toast(page, "Scheduled message sent"
                      + ("" if sch.enabled else " (schedule still paused)"))
            elif out == "nokey":
                toast(page, "Add your Groq API key first (Settings)", error=True)
            elif out == "busy":
                toast(page, "That chat is busy — try again in a moment", error=True)
            else:
                toast(page, "Send failed — see the chat", error=True)
            app.rebuild_current_view()
        asyncio.ensure_future(_go())

    def _card(sch: Schedule) -> ft.Container:
        chat = chats.get(sch.chat_id)
        chat_title = chat.title if chat is not None else "(deleted chat)"
        overdue = ((not sch.done) and (not sch.expired) and sch.enabled
                   and sch.next_run() <= time.time())
        # status chip: color-coded pill instead of a bare text label
        if sch.done:
            _chip = ("sent", ft.Icons.CHECK_CIRCLE_ROUNDED, "green")
        elif sch.expired:
            _chip = ("missed", ft.Icons.EVENT_BUSY, "muted")
        elif overdue:
            _chip = ("overdue — will send now", ft.Icons.ERROR_OUTLINE_ROUNDED, "error")
        elif not sch.enabled:
            _chip = ("paused", ft.Icons.PAUSE_CIRCLE_ROUNDED, "muted")
        else:
            _chip = (fmt_next_run(sch.next_run()), ft.Icons.SCHEDULE_ROUNDED, "accent")
        if _chip[2] == "green":
            fg = "#86EFAC" if dark else "#047857"
            bg = ft.Colors.with_opacity(0.16, "#34D399")
        elif _chip[2] == "error":
            fg = ft.Colors.ERROR
            bg = ft.Colors.with_opacity(0.14, ft.Colors.ERROR)
        elif _chip[2] == "accent":
            fg = ft.Colors.SECONDARY
            bg = ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY)
        else:
            fg = ft.Colors.ON_SURFACE_VARIANT
            bg = ft.Colors.with_opacity(0.08, ft.Colors.OUTLINE)
        status_chip = ft.Container(
            content=ft.Row([
                ft.Icon(_chip[1], size=12, color=fg),
                ft.Text(_chip[0], size=TS_LABEL_SM, color=fg,
                        weight=ft.FontWeight.W_500),
            ], spacing=4),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=bg, border_radius=R_FULL,
        )
        return ft.Container(
            padding=ft.Padding.all(16),
            bgcolor=(ft.Colors.SURFACE_CONTAINER if dark
                     else ft.Colors.SURFACE_CONTAINER_LOW),
            border_radius=R_CARD,
            animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.Icons.SCHEDULE_SEND if not sch.done
                            else ft.Icons.CHECK_CIRCLE,
                            size=20, color=accent),
                    ft.Column([
                        ft.Text(fmt_when_label(sch), size=TS_BODY_MD,
                                weight=ft.FontWeight.W_700),
                        ft.Text(chat_title, size=11,
                               color=ft.Colors.ON_SURFACE_VARIANT),
                    ], spacing=2, expand=True),
                    ft.Switch(value=sch.enabled and not sch.done,
                              on_change=lambda e, s=sch: _toggle(s, e.control)),
                ], spacing=12),
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.OUTLINE),
                    border_radius=R_SM,
                    content=ft.Text(sch.message[:MAX_INPUT_CHARS],
                                    size=12, max_lines=2,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                ),
                ft.Row([
                    status_chip,
                    ft.Container(expand=True),
                    *([] if sch.done else [
                        ft.TextButton(content=ft.Text("Run now", size=12),
                                      on_click=lambda e, s=sch: _run(s)),
                        ft.TextButton(content=ft.Text("Edit", size=12),
                                      on_click=lambda e, s=sch: _edit(s)),
                    ]),
                    ft.TextButton(content=ft.Text("Delete", size=12),
                                  on_click=lambda e, s=sch: _delete(s)),
                ], spacing=0),
            ], spacing=8),
        )

    cards = [_card(s) for s in schedules]
    if not cards:
        cards = [_empty_state(
            ft.Icons.SCHEDULE_SEND, "No scheduled messages",
            "Open a chat → ⋮ → Schedule message…, or send a message "
            "while the AI is replying to queue it.", dark=dark,
            cta="New schedule",
            on_cta=lambda: asyncio.ensure_future(app.show_schedule_dialog()))]

    appbar = ft.AppBar(
        title=ft.Text("Scheduled messages", weight=ft.FontWeight.W_700, size=TS_TITLE_LG),
        bgcolor=ft.Colors.SURFACE,
        leading=ft.IconButton(icon=ft.Icons.ARROW_BACK, tooltip="Back",
                              on_click=lambda e: app.back()),
        actions=[
            ft.IconButton(icon=ft.Icons.ADD, tooltip="New schedule",
                          on_click=lambda e: asyncio.ensure_future(
                              app.show_schedule_dialog())),
        ],
    )

    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            appbar,
            *([no_key_banner] if no_key_banner is not None else []),
            ft.ListView(cards + [ft.Container(height=16)], expand=True,
                        padding=ft.Padding.symmetric(horizontal=16, vertical=12),
                        spacing=12),
        ], spacing=0, expand=True),
    )


def personalization_summary(prefs) -> str:
    bits = []
    if prefs.nickname:
        bits.append(f"calls you {prefs.nickname}")
    tone = str((prefs.style or {}).get("tone", "auto"))
    if tone not in ("", "auto"):
        bits.append(f"{tone} tone")
    lang = str((prefs.style or {}).get("language", "auto"))
    if lang not in ("", "auto"):
        bits.append(f"replies in {lang}")
    return " · ".join(bits[:2])


def build_chats_page(app: "TakApp") -> ft.Control:
    """History: all local chats, pinned first, newest first. Chats can be
    grouped into user-created folders/projects via the filter chips row.

    v1.3: search bar (full-text), schedule badges on tiles, long-press
    multi-select (pin/move/delete in bulk), swipe-to-pin / swipe-to-delete."""
    page = app.page
    dark = app.dark
    folders = app.store.load_folders()
    cur_folder = getattr(app, "current_folder", "")
    # multi-select state lives on the app so it survives rebuilds
    selection: set = getattr(app, "chat_selection", None) or set()
    app.chat_selection = selection
    schedules_by_chat: dict = {}
    for s in app.store.load_schedules():
        if s.enabled and not s.done and not s.expired:
            schedules_by_chat.setdefault(s.chat_id, []).append(s)

    async def _new_chat():
        chat = Chat(id=uuid.uuid4().hex, title="", created=time.time(), updated=time.time(),
                    folder_id=cur_folder)
        app.store.save_chat(chat)
        await app.open_chat(chat)

    # ---------------------------------------------------------- search
    search_field = ft.TextField(
        hint_text="Search chats…", dense=True, filled=True,
        border_radius=R_FIELD, prefix_icon=ft.Icons.SEARCH,
        content_padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        on_submit=lambda e: _run_search(e.control.value or ""),
        on_change=lambda e: _search_hint(e.control.value or ""),
        # (live search wired above; Enter still works for instant results)
    )

    _debounce = {"task": None}

    def _live_search(q: str):
        app.search_query = q.strip()
        app.view = "search" if app.search_query else "chats"
        app._render()

    def _run_search(q: str):
        # Enter skips the debounce and runs immediately
        _debounce["task"] and _debounce["task"].cancel()
        _live_search(q)

    def _search_hint(q: str):
        """Search-as-you-type: 300ms after the last keystroke the results
        update live; clearing the field returns to the chat list."""
        task = _debounce["task"]
        if task is not None:
            task.cancel()
            _debounce["task"] = None
        if not q.strip():
            if app.view == "search":
                _live_search("")
            return

        async def _go():
            await asyncio.sleep(0.3)
            _debounce["task"] = None
            _live_search(q)

        _debounce["task"] = asyncio.ensure_future(_go())

    # ---------------------------------------------------------- selection
    def _toggle_select(cid: str):
        if cid in selection:
            selection.discard(cid)
        else:
            selection.add(cid)
        app.rebuild_current_view()

    def _clear_selection():
        selection.clear()
        app.rebuild_current_view()

    def _bulk_pin():
        for cid in list(selection):
            cc = app.store.load_chat(cid)
            if cc:
                cc.pinned = not cc.pinned
                app.store.save_chat(cc)
        n = len(selection)
        selection.clear()
        toast(page, f"Pinned/unpinned {n} chat{'s' if n != 1 else ''}")
        app.rebuild_current_view()

    def _bulk_delete():
        n = len(selection)
        names = []
        for cid in list(selection):
            cc = app.store.load_chat(cid)
            if cc:
                names.append(cc.title or "New chat")
        confirm_dialog(page, f"Delete {n} chat{'s' if n != 1 else ''}?",
                       "; ".join(names[:6]) + ("…" if len(names) > 6 else ""),
                       on_yes=lambda: _do_bulk_delete())

    def _do_bulk_delete():
        n = len(selection)
        saved = [c for c in (app.store.load_chat(cid) for cid in list(selection))
                 if c is not None]
        for cid in list(selection):
            app.store.delete_chat(cid)
        selection.clear()
        app.rebuild_current_view()

        def _undo():
            for c in saved:
                app.store.save_chat(c)
            app.rebuild_current_view()

        toast_action(page, f"Deleted {n} chat{'s' if n != 1 else ''}",
                     "Undo", _undo)

    def _bulk_move(fid: str):
        moved = 0
        for cid in list(selection):
            cc = app.store.load_chat(cid)
            if cc:
                cc.folder_id = fid
                app.store.save_chat(cc)
                moved += 1
        name = app.store.chat_folder_name(fid) if fid else "All chats"
        selection.clear()
        toast(page, f"Moved {moved} to {name}")
        app.rebuild_current_view()

    # ---------------------------------------------------------- folder chips
    def _select_folder(fid: str):
        app.current_folder = fid
        app.rebuild_current_view()

    def _new_folder():
        prompt_dialog(page, "New folder", label="Folder name",
                      ok_text="Create", on_ok=lambda name: _do_new_folder(name))

    def _do_new_folder(name: str):
        if not (name or "").strip():
            return
        folder = app.store.create_folder(name)
        app.current_folder = folder.id
        app.rebuild_current_view()

    def _manage_folder(fid: str):
        folder = next((f for f in folders if f.id == fid), None)
        if not folder:
            return
        n = len(app.store.list_chats(fid))

        def _rename():
            prompt_dialog(page, "Rename folder", label="Folder name", value=folder.name,
                          ok_text="Rename", on_ok=lambda nm: _do_rename(fid, nm))

        def _do_rename(f_, nm):
            app.store.rename_folder(f_, nm)
            app.rebuild_current_view()

        def _delete():
            confirm_dialog(page, "Delete folder?",
                           f"\"{folder.name}\" will be deleted. Its {n} chat(s) "
                           "move back to All chats.", yes_text="Delete",
                           on_yes=lambda: _do_delete_folder(fid))

        def _do_delete_folder(f_):
            app.store.delete_folder(f_)
            if app.current_folder == f_:
                app.current_folder = ""
            app.rebuild_current_view()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Row([ft.Icon(ft.Icons.FOLDER, color=ACCENT if dark else ACCENT_DARK, size=22),
                          ft.Text(folder.name, weight=ft.FontWeight.W_600)], spacing=8),
            content=ft.Text(f"{n} chat(s) in this folder.", size=TS_BODY_MD,
                            color=ft.Colors.ON_SURFACE_VARIANT),
            actions=[
                ft.TextButton(content=ft.Text("Delete", color=ft.Colors.ERROR),
                              on_click=lambda e: _delete()),
                ft.TextButton(content=ft.Text("Rename"), on_click=lambda e: _rename()),
                ft.FilledButton(content=ft.Text("Close"),
                                on_click=lambda e: page.pop_dialog()),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)

    def _chip(label: str, fid: str, icon=None, selected: bool = False,
              on_click=None, on_long_press=None) -> ft.Container:
        icon_color = "#FFFFFF" if selected else (ACCENT if dark else ACCENT_DARK)
        bg = (ACCENT if dark else ACCENT_DARK) if selected else (
            ft.Colors.SURFACE_CONTAINER_HIGH if dark else ft.Colors.SURFACE_CONTAINER_HIGHEST)
        row = [ft.Icon(icon, size=14, color=icon_color)] if icon else []
        row.append(ft.Text(label, size=12, weight=ft.FontWeight.W_600 if selected else ft.FontWeight.W_500,
                           color=ft.Colors.ON_SURFACE if selected else ft.Colors.ON_SURFACE_VARIANT))
        return ft.Container(
            content=ft.Row(row, spacing=4),
            padding=ft.Padding.symmetric(horizontal=12),
            height=40, alignment=ft.Alignment.CENTER,   # 40dp touch target
            bgcolor=bg,
            border=ft.Border.all(1, ACCENT if selected else
                                 ft.Colors.with_opacity(0.10, ft.Colors.OUTLINE)),
            border_radius=R_FULL, ink=True,
            on_click=on_click,
            on_long_press=on_long_press,
        )

    chips_row = ft.Row(
        controls=(
            [_chip("All chats", "", icon=ft.Icons.FORUM, selected=(cur_folder == ""),
                   on_click=lambda e: _select_folder(""))] +
            [_chip(f.name, f.id, icon=ft.Icons.FOLDER, selected=(cur_folder == f.id),
                   on_click=lambda e, fid=f.id: _select_folder(fid),
                   on_long_press=lambda e, fid=f.id: _manage_folder(fid))
             for f in folders] +
            [_chip("New folder", "new", icon=ft.Icons.CREATE_NEW_FOLDER,
                   on_click=lambda e: _new_folder())]
        ),
        spacing=8, scroll=ft.ScrollMode.AUTO,
    )

    # ---------------------------------------------------------- tiles
    def _preview_text(c: "Chat") -> str:
        """One clean preview line: raw markdown fences/newlines stripped."""
        try:
            d = json.loads((app.store.chats_dir / (safe_id(c.id) + ".json")).read_text("utf-8"))
            msgs = d.get("messages", [])
            if not msgs:
                return ""
            raw = str(msgs[-1].get("content", ""))
        except Exception:  # noqa: BLE001
            return ""
        raw = raw.replace("\r", " ")
        raw = re.sub(r"```[\w+#.-]*", " ", raw)          # stray fences
        raw = re.sub(r"[#*_`>~\[\]]", " ", raw)          # md decoration
        raw = re.sub(r"\s+", " ", raw).strip()           # collapse whitespace
        return raw[:70] + ("…" if len(raw) > 70 else "")

    def _tile(c: "Chat") -> ft.Control:
        preview = _preview_text(c)
        # unsent draft? it must be visible BEFORE reopening the chat
        draft = ((getattr(app.prefs, "drafts", None) or {}).get(c.id)
                 or "").strip()
        selected = c.id in selection
        n_sch = len(schedules_by_chat.get(c.id, []))
        leading = _avatar_circle(
            c.id or c.title, c.title or "", dark, size=40,
            icon=ft.Icons.PUSH_PIN if c.pinned else None)
        folder_name = app.store.chat_folder_name(c.folder_id)

        def _menu() -> ft.PopupMenuButton:
            async def _pin():
                cc = app.store.load_chat(c.id)
                if cc:
                    cc.pinned = not cc.pinned
                    app.store.save_chat(cc)
                    app.rebuild_current_view()

            async def _rename():
                full = app.store.load_chat(c.id)
                if not full:
                    return
                prompt_dialog(page, "Rename chat", label="Title", value=full.title,
                              on_ok=lambda new: _apply_rename(full, new))

            def _apply_rename(cc: "Chat", new: str):
                cc.title = new or "New chat"
                app.store.save_chat(cc)
                app.rebuild_current_view()

            async def _export():
                full = app.store.load_chat(c.id)
                if not full:
                    return
                await copy_text(page, app.store.export_markdown(full))

            async def _share():
                full = app.store.load_chat(c.id)
                if not full:
                    return
                md = app.store.export_markdown(full)
                sh = getattr(page, "_tak_share", None)
                if sh is None:
                    sh = ft.Share()
                    try:
                        page.services.append(sh)
                        page.update()
                    except Exception:  # noqa: BLE001
                        pass
                    page._tak_share = sh
                try:
                    await sh.share_text(md[:8000], title="Share chat")
                except Exception:  # noqa: BLE001
                    await copy_text(page, md)

            def _select():
                _toggle_select(c.id)

            def _del():
                _do_delete(c)   # instant + undoable (NN/g over confirm)

            def _do_delete(cc: "Chat"):
                app.store.delete_chat(cc.id)
                selection.discard(cc.id)
                app.rebuild_current_view()

                def _undo():
                    app.store.save_chat(cc)
                    app.rebuild_current_view()

                toast_action(page, f"Deleted \"{cc.title or 'New chat'}\"",
                             "Undo", _undo)

            def _move_to(fid: str):
                cc = app.store.load_chat(c.id)
                if not cc:
                    return
                cc.folder_id = fid
                app.store.save_chat(cc)
                name = app.store.chat_folder_name(fid) if fid else "All chats"
                toast(page, f"Moved to {name}")
                app.rebuild_current_view()

            # this flet version has no nested submenus: list "Move → <folder>"
            # entries directly in the tile menu
            move_items = []
            if c.folder_id:
                move_items.append(ft.PopupMenuItem(
                    icon=ft.Icons.FOLDER_OFF,
                    content=ft.Text("Remove from folder"),
                    on_click=lambda e: _move_to("")))
            for f in folders:
                if f.id == c.folder_id:
                    continue
                move_items.append(ft.PopupMenuItem(
                    icon=ft.Icons.FOLDER,
                    content=ft.Text(f"Move to {f.name}"),
                    on_click=lambda e, fid=f.id: _move_to(fid)))
            if len(folders) < 8:
                move_items.append(ft.PopupMenuItem(
                    icon=ft.Icons.CREATE_NEW_FOLDER,
                    content=ft.Text("New folder…"),
                    on_click=lambda e: _new_folder()))

            return ft.PopupMenuButton(
                icon=ft.Icons.MORE_VERT, icon_color=ft.Colors.ON_SURFACE_VARIANT,
                tooltip="Chat actions",
                items=[
                    ft.PopupMenuItem(icon=ft.Icons.CHECKLIST, content=ft.Text("Select"),
                                     on_click=lambda e: _select()),
                    ft.PopupMenuItem(icon=ft.Icons.PUSH_PIN, content=ft.Text("Pin / Unpin"),
                                     on_click=lambda e: asyncio.ensure_future(_pin())),
                    ft.PopupMenuItem(icon=ft.Icons.EDIT, content=ft.Text("Rename"),
                                     on_click=lambda e: asyncio.ensure_future(_rename())),
                    *move_items,
                    ft.PopupMenuItem(icon=ft.Icons.CONTENT_COPY, content=ft.Text("Export (Markdown)"),
                                     on_click=lambda e: asyncio.ensure_future(_export())),
                    ft.PopupMenuItem(icon=ft.Icons.SHARE, content=ft.Text("Share chat"),
                                     on_click=lambda e: asyncio.ensure_future(_share())),
                    ft.PopupMenuItem(icon=ft.Icons.DELETE_OUTLINE, content=ft.Text("Delete"),
                                     on_click=lambda e: _del()),
                ],
            )

        # schedule badge: how many active schedules target this chat
        sch_badge = None
        if n_sch:
            sch_badge = ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.SCHEDULE_SEND, size=TS_LABEL_SM,
                            color=ft.Colors.SECONDARY),
                    ft.Text("⏰" if False else str(n_sch), size=TS_LABEL_SM,
                            color=ft.Colors.SECONDARY),
                ], spacing=4),
                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                border_radius=R_FULL, tooltip="Active scheduled messages",
            )

        tile = ft.Container(
            content=ft.Row([
                leading,
                # horizontal expand inside a Row is fine (Rows give children
                # bounded width); it's VERTICAL expand inside a ListView that
                # breaks layout.
                ft.Container(expand=True, content=ft.Column([
                    ft.Row([
                        ft.Text(c.title or "New chat", size=TS_BODY_LG, weight=ft.FontWeight.W_500,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        # time meta, end-aligned like MD3 list items
                        ft.Text(rel_time(c.updated) or "—", size=TS_LABEL_SM,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ], spacing=8),
                    ft.Row([
                        *([ft.Text("Draft", size=TS_LABEL_SM, weight=ft.FontWeight.W_600,
                                   color=ft.Colors.SECONDARY)] if draft else []),
                        ft.Text((f"Draft: {draft}" if draft else
                                (preview or "No messages yet")),
                                size=TS_BODY_SM, italic=bool(draft),
                                color=(ft.Colors.SECONDARY if draft
                                       else ft.Colors.ON_SURFACE_VARIANT if preview
                                       else ft.Colors.with_opacity(0.5, ft.Colors.ON_SURFACE_VARIANT)),
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        *([sch_badge] if sch_badge is not None else []),
                        *([ft.Container(
                            content=ft.Row([
                                ft.Icon(ft.Icons.FOLDER, size=TS_LABEL_SM,
                                        color=ft.Colors.SECONDARY),
                                ft.Text(folder_name, size=TS_LABEL_SM,
                                        color=ft.Colors.SECONDARY),
                            ], spacing=4),
                            padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                            bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                            border_radius=R_FULL)] if folder_name else []),
                    ], spacing=8),
                ], spacing=4, tight=True)),
                _menu(),
            ], spacing=12),
            padding=ft.Padding.symmetric(vertical=8, horizontal=12),
            bgcolor=(ft.Colors.with_opacity(0.14, ft.Colors.SECONDARY) if selected else
                     (ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW)),
            border=ft.Border.all(1.5, ft.Colors.SECONDARY) if selected else None,
            border_radius=R_CARD, ink=True,
            animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
            on_click=(lambda e, cc=c: _toggle_select(cc.id)) if selection
            else (lambda e, cc=c: asyncio.ensure_future(app.open_chat_by_id(cc.id))),
            on_long_press=lambda e, cc=c: _toggle_select(cc.id),
        )

        # v1.3 swipe actions: right → pin/unpin, left → delete (confirm).
        # Dismissible wraps the tile; the list rebuilds after either action.
        def _pin_swipe(_e=None):
            cc = app.store.load_chat(c.id)
            if cc:
                cc.pinned = not cc.pinned
                app.store.save_chat(cc)
                toast(page, ("Pinned" if cc.pinned else "Unpinned")
                      + f" — {cc.title or 'New chat'}")
            app.rebuild_current_view()

        def _del_swipe(_e=None):
            _tile_del(c)

        def _tile_del(cc: "Chat"):
            # instant + undoable (NN/g: undo beats confirm — same as the menu)
            _do_del_swipe(cc)

        def _do_del_swipe(cc: "Chat"):
            app.store.delete_chat(cc.id)
            selection.discard(cc.id)
            app.rebuild_current_view()

            def _undo():
                app.store.save_chat(cc)
                app.rebuild_current_view()

            toast_action(page, f"Deleted \"{cc.title or 'New chat'}\"", "Undo", _undo)

        return ft.Dismissible(
            content=tile,
            background=ft.Container(
                content=ft.Row([ft.Icon(ft.Icons.PUSH_PIN, color=ft.Colors.ON_PRIMARY)],
                               alignment=ft.MainAxisAlignment.START),
                bgcolor=(ACCENT if dark else ACCENT_DARK), padding=ft.Padding.all(12)),
            secondary_background=ft.Container(
                content=ft.Row([ft.Icon(ft.Icons.DELETE, color=ft.Colors.ON_PRIMARY)],
                               alignment=ft.MainAxisAlignment.END),
                bgcolor=ft.Colors.ERROR, padding=ft.Padding.all(12)),
            dismiss_direction=ft.DismissDirection.HORIZONTAL,
            dismiss_thresholds={ft.DismissDirection.START_TO_END: 0.25,
                                ft.DismissDirection.END_TO_START: 0.25},
            on_dismiss=lambda e: (_pin_swipe() if e.direction ==
                                  ft.DismissDirection.START_TO_END else _del_swipe()),
        )

    chats = app.store.list_chats(cur_folder)
    # ------------------------------------------------ first-run tip card
    def _tip_card() -> Optional[ft.Control]:
        if getattr(app.prefs, "hint_seen", False) or selection or app.current_folder:
            return None

        def _dismiss(_e=None):
            app.prefs.hint_seen = True
            app.store.save_prefs()
            app.rebuild_current_view()

        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=4),
            content=ft.Row([
                ft.Icon(ft.Icons.LIGHTBULB_OUTLINE, size=16,
                        color=ft.Colors.SECONDARY),
                ft.Text("Long-press a chat to select · swipe to pin · "
                        "⋮ for actions",
                        size=TS_BODY_SM, color=ft.Colors.ON_SURFACE_VARIANT,
                        expand=True),
                ft.IconButton(icon=ft.Icons.CLOSE, icon_size=14,
                              tooltip="Got it", on_click=_dismiss),
            ], spacing=8),
        )

    list_ctrl = ft.ListView(spacing=8, padding=ft.Padding.symmetric(vertical=12, horizontal=16), expand=True)
    if chats:
        _tiles = [_tile(c) for c in chats]
        _tip = _tip_card()
        if _tip is not None:
            _tiles.insert(0, _tip)
        list_ctrl.controls = _tiles
    else:
        folder_name = app.store.chat_folder_name(cur_folder)
        empty_title = f"\"{folder_name}\" is empty" if folder_name else "No chats yet"
        empty_hint = ("Move chats here with ⋮ → Move to folder, or start a new one."
                      if folder_name else "Start one — it stays on your phone.")
        list_ctrl.controls = [_empty_state(
            ft.Icons.FOLDER_OPEN if folder_name else ft.Icons.HISTORY,
            empty_title, empty_hint, dark=dark,
            cta="New chat" if not folder_name else "",
            on_cta=lambda: asyncio.ensure_future(_new_chat()))]

    # ------------------------------------------------ bulk-action bar (selection)
    bulk_bar = None
    if selection:
        move_items = []
        for f in folders:
            move_items.append(ft.PopupMenuItem(
                icon=ft.Icons.FOLDER, content=ft.Text(f"Move to {f.name}"),
                on_click=lambda e, fid=f.id: _bulk_move(fid)))
        if folders:
            move_items.append(ft.PopupMenuItem(
                icon=ft.Icons.FOLDER_OFF, content=ft.Text("Remove from folder"),
                on_click=lambda e: _bulk_move("")))
        bulk_bar = ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
            border=ft.Border.only(top=ft.BorderSide(1, ft.Colors.with_opacity(0.12, ft.Colors.OUTLINE))),
            content=ft.Row([
                ft.Text(f"{len(selection)} selected", size=TS_BODY_MD,
                        weight=ft.FontWeight.W_600),
                ft.Container(expand=True),
                ft.TextButton(content=ft.Text("Cancel"), on_click=lambda e: _clear_selection()),
                ft.TextButton(content=ft.Text("Pin"), on_click=lambda e: _bulk_pin()),
                ft.PopupMenuButton(
                    icon=ft.Icons.DRIVE_FILE_MOVE, icon_color=ft.Colors.ON_SURFACE_VARIANT,
                    tooltip="Move to folder", items=move_items or None),
                ft.TextButton(content=ft.Text("Delete", color=ft.Colors.ERROR),
                              on_click=lambda e: _bulk_delete()),
            ], spacing=4),
        )

    appbar = ft.AppBar(
        title=ft.Text(APP_NAME, weight=ft.FontWeight.W_700, size=TS_TITLE_LG),
        bgcolor=ft.Colors.SURFACE,
        actions=[
            ft.IconButton(icon=ft.Icons.SEARCH, tooltip="Search chats",
                          on_click=lambda e: _focus_search()),
            ft.IconButton(icon=ft.Icons.SCHEDULE_SEND, tooltip="Scheduled messages",
                          on_click=lambda e: app.open_schedules()),
            ft.IconButton(icon=ft.Icons.SETTINGS, tooltip="Settings",
                          on_click=lambda e: app.open_settings()),
        ],
    )
    # chats-page toolbar: never overflow at portrait width; title truncates.
    _title_txt = appbar.title
    if isinstance(_title_txt, ft.Text):
        _title_txt.max_lines = 1
        _title_txt.overflow = ft.TextOverflow.ELLIPSIS

    def _focus_search():
        try:
            search_field.focus()
        except Exception:  # noqa: BLE001
            pass

    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            appbar,
            # search bar (v1.3 full-text search)
            ft.Container(
                padding=ft.Padding.only(left=12, right=12, top=4),
                content=search_field,
            ),
            # folder filter chips (scroll if narrow)
            ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=12),
                content=chips_row,
            ),
            list_ctrl,
            *([bulk_bar] if bulk_bar is not None else []),
            ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=16),
                content=ft.Row([
                    ft.FilledButton(
                        content=ft.Text("New chat", weight=ft.FontWeight.W_600),
                        icon=ft.Icons.ADD, expand=True,
                        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                        on_click=lambda e: asyncio.ensure_future(_new_chat()),
                    ),
                ]),
            ),
        ], spacing=0, expand=True),
    )
# ============================================================ search results
def build_search_page(app: "TakApp") -> ft.Control:
    """Full-text search results (v1.3). Each row shows the chat title, the
    matching snippet, and jumps straight into the chat on tap."""
    page = app.page
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK
    query = app.search_query or ""

    def _row(r: dict) -> ft.Control:
        c: "Chat" = r["chat"]
        n_hits = sum(h.get("count", 1) for h in r["hits"])
        first = r["hits"][0] if r["hits"] else None
        snippet = (first or {}).get("snippet", "")
        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, size=16,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                    ft.Text(c.title or "New chat", size=14,
                            weight=ft.FontWeight.W_500,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                    *([ft.Container(
                        content=ft.Text(f"{n_hits} match{'es' if n_hits != 1 else ''}",
                                        size=TS_LABEL_SM, color=ft.Colors.SECONDARY),
                        padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                        bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                        border_radius=R_FULL)] if n_hits else []),
                ], spacing=8),
                *([ft.Text(snippet, size=12, color=ft.Colors.ON_SURFACE_VARIANT,
                           max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)]
                  if snippet else []),
            ], spacing=4, tight=True),
            padding=ft.Padding.symmetric(vertical=8, horizontal=12),
            bgcolor=(ft.Colors.SURFACE_CONTAINER if dark
                     else ft.Colors.SURFACE_CONTAINER_LOW),
            border_radius=R_CARD, ink=True,
            animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
            on_click=lambda e, cid=c.id: asyncio.ensure_future(app.open_chat_by_id(cid)),
        )

    results = app.store.search_chats(query) if query else []
    if results:
        body = ft.ListView([_row(r) for r in results[:50]]
                           + [ft.Container(height=16)],
                            spacing=8, expand=True,
                            padding=ft.Padding.symmetric(horizontal=16, vertical=12))
    else:
        body = ft.ListView([_empty_state(
            ft.Icons.SEARCH_OFF,
            "No matches" if query else "Type something to search",
            "Searches chat titles and every message.", dark=dark,
            cta="Clear search" if query else "",
            on_cta=lambda: (setattr(app, "search_query", ""),
                            setattr(app, "view", "chats"), app._render()))],
            expand=True)

    appbar = ft.AppBar(
        leading=ft.IconButton(icon=ft.Icons.ARROW_BACK, tooltip="Back",
                               on_click=lambda e: app.back()),
        title=ft.Text(f"Search: {query[:30]}", weight=ft.FontWeight.W_600, size=TS_TITLE_MD,
                      max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        bgcolor=ft.Colors.SURFACE,
    )
    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            appbar,
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=12),
                content=ft.Text(f"{len(results)} chat{'s' if len(results) != 1 else ''} "
                                f"match \"{query}\"" if results else "",
                                size=12, color=ft.Colors.ON_SURFACE_VARIANT),
            ) if results else ft.Container(height=0),
            body,
        ], spacing=0, expand=True),
    )


# ============================================================ onboarding
def build_onboarding(app: "TakApp") -> ft.Control:
    """First-run screen: the user enters their personal Groq API key."""
    page = app.page
    dark = app.dark
    key_field = ft.TextField(
        label="Your Groq API key", hint_text="gsk_…", password=True,
        can_reveal_password=True, border_radius=R_FIELD, filled=True,
        autofocus=True, prefix_icon=ft.Icons.KEY,
        on_submit=lambda e: asyncio.ensure_future(_check()),
    )
    status = ft.Text("", size=TS_BODY_MD)
    ring = ft.ProgressRing(width=22, height=22, visible=False)

    async def _check():
        # pasted keys often carry a trailing newline or spaces
        key_field.value = " ".join((key_field.value or "").split())
        key = (key_field.value or "").strip()
        status.color = ft.Colors.ERROR
        if not key.lower().startswith("gsk_"):
            status.value = "Groq keys start with gsk_ — check for typos."
            page.update()
            return
        ring.visible = True
        start_btn.disabled = True      # one check at a time
        start_btn.content = ft.Text("Checking…", weight=ft.FontWeight.W_600)
        status.color = ft.Colors.ON_SURFACE_VARIANT
        status.value = "Checking the key with Groq…"
        page.update()
        try:
            models = await groq_list_models(key, app.store.prefs.base_url)
            app.store.prefs.api_key = key
            app.store.prefs.onboarded = True
            app.store.save_prefs()
            app.set_models(models)
            await app.enter_app()
        except GroqError as ex:
            ring.visible = False
            start_btn.disabled = False
            start_btn.content = ft.Text("Start chatting", weight=ft.FontWeight.W_600)
            status.value = ex.message
            page.update()

    accent = ACCENT if dark else ACCENT_DARK
    start_btn = ft.FilledButton(
        content=ft.Text("Start chatting", weight=ft.FontWeight.W_600),
        icon=ft.Icons.ROCKET_LAUNCH, expand=True,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
        on_click=lambda e: asyncio.ensure_future(_check()))
    _benefit = lambda icon, text: ft.Row([   # noqa: E731  (local helper)
        ft.Icon(icon, size=16, color=ft.Colors.SECONDARY),
        ft.Text(text, size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
    ], spacing=8)
    return ft.SafeArea(
        expand=True,
        content=ft.Container(
            expand=True, alignment=ft.Alignment.CENTER,
            padding=ft.Padding.all(24),
            content=ft.Column([
                ft.Container(  # hero: app icon in a tonal circle
                    width=96, height=96, alignment=ft.Alignment.CENTER,
                    bgcolor=ft.Colors.with_opacity(0.12, ACCENT if dark else ACCENT_DARK),
                    border_radius=R_FULL,
                    content=ft.Icon(ft.Icons.AUTO_AWESOME, size=48, color=accent),
                ),
                ft.Text(APP_NAME, size=32, weight=ft.FontWeight.W_700),
                ft.Text("Chat with the fastest AI models — on your phone, with your own Groq key.",
                        size=TS_BODY_LG, color=ft.Colors.ON_SURFACE_VARIANT, text_align=ft.TextAlign.CENTER),
                ft.Container(height=8),
                # what you get — three concrete promises, not marketing filler
                _benefit(ft.Icons.BOLT, "Groq's ultra-fast models, streamed live"),
                _benefit(ft.Icons.KEY, "Your own API key — no account needed"),
                _benefit(ft.Icons.PHONE_IPHONE, "Chats stay on this phone"),
                ft.Container(height=16),
                ft.Container(
                    content=ft.Column([
                        key_field,
                        ft.Row([
                            ft.Text("No key yet?", size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.TextButton(content=ft.Text("Get one free at console.groq.com"),
                                          on_click=lambda e: asyncio.ensure_future(
                                              open_url(page, "https://console.groq.com/keys"))),
                        ], spacing=4, wrap=True,
                           alignment=ft.MainAxisAlignment.CENTER, run_spacing=4),
                        status,
                    ], spacing=12),
                    padding=ft.Padding.all(16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_CARD,
                ),
                ft.Container(height=8),
                ft.Row([ring, start_btn],
                       alignment=ft.MainAxisAlignment.CENTER, spacing=12),
                ft.Text("Your key is stored only on this phone and sent directly to api.groq.com.",
                        size=11, color=ft.Colors.ON_SURFACE_VARIANT, text_align=ft.TextAlign.CENTER),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8),
        ),
    )


# ============================================================ settings
def build_settings_page(app: "TakApp") -> ft.Control:
    page = app.page
    prefs = app.store.prefs
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK

    def card(*controls) -> ft.Container:
        return ft.Container(
            content=ft.Column(list(controls), spacing=12),
            padding=ft.Padding.all(16),
            bgcolor=ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW,
            border_radius=R_CARD,
        )

    def section(icon: str, title: str, *controls) -> ft.Column:
        return ft.Column([
            ft.Row([
                ft.Icon(icon, size=14, color=accent),
                ft.Text(title.upper(), size=TS_LABEL_SM,
                        weight=ft.FontWeight.W_700, color=accent),
            ], spacing=6),
            *controls,
        ], spacing=8)

    # ---- API key
    key_status = ft.Text(
        ("Key set — ends …" + prefs.api_key[-6:]) if prefs.api_key else "No key set",
        size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT)
    change_key = ft.OutlinedButton(
        content=ft.Text("Change API key"), icon=ft.Icons.KEY,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
        on_click=lambda e: asyncio.ensure_future(app.show_key_dialog()),
    )

    # ---- model (v1.4: tap row opens the searchable picker sheet)
    def _cur_desc() -> str:
        if getattr(app, "_models_loading", False):
            return "Syncing model list…"
        return dict(app.models_cache).get(prefs.model, "")

    model_row = ft.Container(
        content=ft.Row([
            ft.Icon(ft.Icons.SMART_TOY_OUTLINED, size=20, color=accent),
            ft.Column([
                ft.Text("Model", size=TS_BODY_MD, weight=ft.FontWeight.W_500),
                ft.Text(prefs.model, size=TS_BODY_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                *([ft.Text(_cur_desc(), size=TS_BODY_SM,
                           color=ft.Colors.with_opacity(0.6, ft.Colors.ON_SURFACE_VARIANT),
                           max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
                  if _cur_desc() else []),
            ], spacing=2, expand=True, tight=True),
            ft.IconButton(
                icon=ft.Icons.REFRESH, tooltip="Refresh model list",
                icon_color=accent, icon_size=20,
                on_click=lambda e: asyncio.ensure_future(app.refresh_models())),
            ft.Icon(ft.Icons.CHEVRON_RIGHT, size=20,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ], spacing=8),
        ink=True, border_radius=R_SM,
        on_click=lambda e: app.show_model_sheet(),
        padding=ft.Padding.symmetric(horizontal=4, vertical=4),
    )

    # ---- generation
    # ---- v1.6 plugins: one row per plugin; tap to configure
    def _plugin_rows():
        pm = getattr(app, "plugins", None)
        if pm is None:
            return [ft.Text("Plugins unavailable")]
        rows = []
        for p in pm.all():
            enabled = pm.is_enabled(p.id)
            missing = p.missing_secrets(pm.secrets(p.id))
            state = ("" if enabled and not missing
                     else " — needs setup" if enabled else "")
            rows.append(ft.Container(
                content=ft.Row([
                    ft.Icon(p.icon, size=20, color=accent),
                    ft.Column([
                        ft.Row([
                            ft.Text(p.name, size=TS_BODY_MD,
                                    weight=ft.FontWeight.W_600),
                            ft.Text(f"{len(p.tools())} tools",
                                    size=TS_LABEL_SM,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                        ], spacing=8),
                        ft.Text(p.description[:96] + ("…" if len(p.description) > 96 else ""),
                                size=TS_LABEL_SM, max_lines=2,
                                overflow=ft.TextOverflow.ELLIPSIS,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        *( [ft.Text("Add credentials to use this plugin",
                                    size=TS_LABEL_SM, color=accent)]
                           if missing and enabled else [] ),
                    ], spacing=2, expand=True),
                    ft.Switch(value=enabled, on_change=lambda e, pid=p.id: (
                        app.plugins.set_enabled(pid, e.control.value),
                        toast(page, ("Enabled" if e.control.value else "Disabled")
                              + " — affects new replies"))),
                ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ink=True, on_click=lambda e, pid=p.id: app.open_plugin_sheet(pid),
                padding=ft.Padding.symmetric(vertical=6),
            ))
        return rows

    temp_val = ft.Text(f"{prefs.temperature:.1f}", size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT)
    temp_slider = ft.Slider(min=0, max=2, divisions=20, value=prefs.temperature,
                            active_color=accent, label="{value}",
                            on_change=lambda e: _on_temp(e))
    # UX29: say what the number MEANS — a raw 0.0–2.0 asks users to guess
    temp_help = ft.Text("0 = precise and repeatable · 0.7 = balanced · "
                        "2.0 = creative (more mistakes)",
                        size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT)

    def _on_temp(e):
        prefs.temperature = round(float(e.control.value), 2)
        temp_val.value = f"{prefs.temperature:.1f}"
        app.store.save_prefs()
        page.update()

    max_tok = ft.TextField(
        label="Max tokens per reply", value=str(prefs.max_tokens), dense=True,
        border_radius=R_FIELD, filled=True, keyboard_type=ft.KeyboardType.NUMBER,
        on_blur=lambda e: _on_tok(), on_submit=lambda e: _on_tok(),
    )

    def _on_tok():
        try:
            prefs.max_tokens = max(256, min(8192, int((max_tok.value or "").strip())))
        except (TypeError, ValueError):
            prefs.max_tokens = DEFAULT_MAX_TOKENS
        max_tok.value = str(prefs.max_tokens)
        app.store.save_prefs()
        page.update()

    # ---- system prompt
    sys_field = ft.TextField(
        label="System prompt", value=prefs.system_prompt, multiline=True,
        min_lines=3, max_lines=8, border_radius=R_FIELD, filled=True,
        on_blur=lambda e: _on_sys(),
    )

    def _on_sys():
        prefs.system_prompt = (sys_field.value or "").strip() or DEFAULT_SYSTEM_PROMPT
        app.store.save_prefs()
        toast(page, "System prompt saved")

    reset_sys = ft.TextButton(content=ft.Text("Reset to default"),
                              on_click=lambda e: _reset_sys())

    def _reset_sys():
        prefs.system_prompt = DEFAULT_SYSTEM_PROMPT
        sys_field.value = DEFAULT_SYSTEM_PROMPT
        app.store.save_prefs()
        page.update()

    # ---- theme
    theme_seg = ft.SegmentedButton(
        segments=[ft.Segment(value="dark", icon=ft.Icons.DARK_MODE, label="Dark"),
                  ft.Segment(value="light", icon=ft.Icons.LIGHT_MODE, label="Light"),
                  ft.Segment(value="system", icon=ft.Icons.AUTO_AWESOME, label="System")],
        # MUST be a LIST (or set(): flet converts it) — a bare {…} set literal
        # is what msgpack chokes on: "can not serialize 'set' object" (v1.0.0
        # crash when opening Settings). Same fix as TAKVPS: selected=["…"].
        selected=[prefs.theme_mode if prefs.theme_mode in ("dark", "light", "system") else "dark"],
        allow_empty_selection=False,
        on_change=lambda e: _on_theme(e),
    )

    def _on_theme(e):
        sel = e.control.selected or []
        # flet passes a set instance back in the event; convert safely to a str
        prefs.theme_mode = list(sel)[0] if len(list(sel)) else "dark"
        app.store.save_prefs()
        app.apply_theme()
        app.rebuild_current_view()

    # ---- personalization
    nick = ft.TextField(
        label="What should TakGroq call you?", value=prefs.nickname, dense=True,
        border_radius=R_FIELD, filled=True, on_blur=lambda e: _on_nick())

    def _on_nick():
        prefs.nickname = (nick.value or "").strip()
        app.store.save_prefs()

    pers_switch = ft.Switch(value=prefs.personalization_enabled, active_color=accent,
                            on_change=lambda e: _on_pers(e))

    def _on_pers(e):
        prefs.personalization_enabled = bool(e.control.value)
        app.store.save_prefs()

    def about_field(key: str, label: str, hint: str) -> ft.TextField:
        tf = ft.TextField(label=label, hint_text=hint, dense=True, filled=True,
                          border_radius=R_FIELD, value=str((prefs.about or {}).get(key, "")),
                          on_blur=lambda e: _save_about(key, e))
        return tf

    def _save_about(key: str, e):
        prefs.about[key] = (e.control.value or "").strip()
        app.store.save_prefs()

    def style_dd(key: str, label: str) -> ft.Dropdown:
        dd = ft.Dropdown(
            label=label, value=str((prefs.style or {}).get(key, "auto")), filled=True,
            dense=True, border_radius=R_FIELD,
            options=[ft.DropdownOption(key=k, text=t) for k, t in STYLE_OPTIONS[key]],
            on_select=lambda e: _save_style(key, e),
        )
        return dd

    def _save_style(key: str, e):
        prefs.style[key] = e.control.value or "auto"
        app.store.save_prefs()

    tone_dd = style_dd("tone", "Tone")
    length_dd = style_dd("length", "Reply length")
    formal_dd = style_dd("formality", "Formality")
    lang_dd = style_dd("language", "Reply language")

    # ---- Chat display (v1.3): font size + code block options
    font_seg = ft.SegmentedButton(
        segments=[ft.Segment(value=k, label=ft.Text(v))
                  for k, v in (("small", "S"), ("medium", "M"), ("large", "L"))],
        selected=[prefs.font_size if prefs.font_size in FONT_SIZES else "medium"],
        allow_empty_selection=False,
        on_change=lambda e: _on_font(e),
    )

    def _on_font(e):
        sel = list(e.control.selected or [])
        if sel:
            prefs.font_size = str(sel[0])
            app.store.save_prefs()
            app.rebuild_current_view()

    code_ln_switch = ft.Switch(value=prefs.code_line_numbers, active_color=accent,
                               on_change=lambda e: _on_code_ln(e))

    def _on_code_ln(e):
        prefs.code_line_numbers = bool(e.control.value)
        app.store.save_prefs()

    code_wrap_switch = ft.Switch(value=prefs.code_wrap, active_color=accent,
                                 on_change=lambda e: _on_code_wrap(e))

    def _on_code_wrap(e):
        prefs.code_wrap = bool(e.control.value)
        app.store.save_prefs()

    chat_display_card = card(
        ft.Row([ft.Text("Message text size", size=14, expand=True)]),
        font_seg,
        ft.Divider(),
        ft.Row([ft.Text("Code line numbers", size=14, expand=True), code_ln_switch]),
        ft.Row([ft.Text("Wrap long code lines", size=14, expand=True), code_wrap_switch]),
    )

    # ---- Voice (v1.3): read replies aloud with the SAME Groq key
    def _voice_dd() -> ft.Dropdown:
        return ft.Dropdown(
            label="Voice", value=prefs.tts_voice, filled=True, dense=True,
            border_radius=R_FIELD,
            options=[ft.DropdownOption(key=v, text=v.capitalize()) for v in TTS_VOICES],
            on_select=lambda e: _on_voice(e),
        )

    def _on_voice(e):
        prefs.tts_voice = e.control.value or DEFAULT_TTS_VOICE
        app.store.save_prefs()

    tts_enabled_switch = ft.Switch(value=prefs.tts_enabled, active_color=accent,
                                   on_change=lambda e: _on_tts_enabled(e))

    def _on_tts_enabled(e):
        prefs.tts_enabled = bool(e.control.value)
        app.store.save_prefs()
        app.rebuild_current_view()

    speed_val = ft.Text(f"{prefs.tts_speed:.2f}×", size=TS_BODY_MD,
                        color=ft.Colors.ON_SURFACE_VARIANT)
    speed_slider = ft.Slider(min=0.5, max=2, divisions=6, value=prefs.tts_speed,
                             active_color=accent, label="{value}",
                             on_change=lambda e: _on_speed(e))

    def _on_speed(e):
        prefs.tts_speed = round(float(e.control.value), 2)
        speed_val.value = f"{prefs.tts_speed:.2f}×"
        app.store.save_prefs()
        page.update()

    _tts_note = ("Reads replies aloud via Groq's Orpheus voice — uses your "
                 "existing API key, nothing extra to sign up for.")
    voice_dd = _voice_dd()
    voice_card = card(
        ft.Row([ft.Text("Read replies aloud", size=14, expand=True), tts_enabled_switch]),
        *([voice_dd,
           ft.Row([ft.Text("Speed", size=14), ft.Container(expand=True), speed_val]),
           speed_slider,
           ft.Text(_tts_note, size=11, color=ft.Colors.ON_SURFACE_VARIANT)]
          if prefs.tts_enabled else []),
    )

    # ---- Backup & restore (v1.3)
    def _export_backup():
        asyncio.ensure_future(app.backup_export_ui())

    def _import_backup():
        def _pick_mode(merge: bool):
            page.pop_dialog()
            asyncio.ensure_future(app.backup_import_ui(merge=merge))

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Import backup", weight=ft.FontWeight.W_600),
            content=ft.Text("Merge keeps your current chats and adds the backup's.\n"
                            "Overwrite deletes your current chats, folders and\n"
                            "schedules first. Your API key is never touched.", size=TS_BODY_MD),
            actions=[
                ft.TextButton(content=ft.Text("Cancel"),
                              on_click=lambda e: page.pop_dialog()),
                ft.TextButton(content=ft.Text("Overwrite", color=ft.Colors.ERROR),
                              on_click=lambda e: _pick_mode(False)),
                ft.FilledButton(content=ft.Text("Merge"),
                                on_click=lambda e: _pick_mode(True)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)

    backup_card = card(
        ft.Text("Export all chats, folders, schedules, templates and settings "
                "to one JSON file. Your API key is NEVER included.",
                size=12, color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Row([
            ft.FilledButton(content=ft.Text("Export"), icon=ft.Icons.FILE_DOWNLOAD,
                            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                            on_click=lambda e: _export_backup()),
            ft.OutlinedButton(content=ft.Text("Import"), icon=ft.Icons.FILE_UPLOAD,
                              style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                              on_click=lambda e: _import_backup()),
        ], spacing=8),
    )

    # ---- AI auto-title (v1.3)
    auto_title_switch = ft.Switch(value=prefs.auto_title, active_color=accent,
                                  on_change=lambda e: _on_auto_title(e))

    def _on_auto_title(e):
        prefs.auto_title = bool(e.control.value)
        app.store.save_prefs()

    # ---- Myket card (official Myket intents)
    def myket_row(icon, label, subtitle, intent_uri, web_url):
        return ft.ListTile(
            leading=ft.Icon(icon, color=ft.Colors.SECONDARY, size=20),
            title=ft.Text(label, size=14),
            subtitle=ft.Text(subtitle, size=11, color=ft.Colors.ON_SURFACE_VARIANT) if subtitle else None,
            on_click=lambda e: asyncio.ensure_future(myket_intent(page, intent_uri, web_url)),
        )

    myket_card = ft.Container(
        content=ft.Column([
            myket_row(ft.Icons.REFRESH, "Check for update",
                      "Opens Myket's update dialog (Myket 9.8.9+)",
                      MYKET_CHECK_UPDATE, MYKET_WEB_APP),
            myket_row(ft.Icons.STAR_OUTLINE_ROUNDED, "Rate & review TakGroq",
                      "Opens Myket's rating page",
                      MYKET_APP_COMMENT, MYKET_WEB_APP),
            myket_row(ft.Icons.SHOP, "Other apps by this developer",
                      "Developer page on Myket",
                      MYKET_DEVELOPER_APPS, MYKET_WEB_DEVELOPER),
        ], spacing=4),
        padding=ft.Padding.all(8),
        bgcolor=ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW,
        border_radius=R_CARD,
    )

    about_card = card(
        ft.Text("TakGroq chats with Groq's ultra-fast AI models from your phone. "
                "Your API key and chats stay on this device; messages go directly "
                "to api.groq.com and nowhere else.", size=TS_BODY_MD,
                color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Text(f"Version {APP_VERSION}", size=TS_BODY_SM,
                color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Row([
            ft.TextButton(content=ft.Text("Groq console"),
                          on_click=lambda e: asyncio.ensure_future(open_url(page, "https://console.groq.com/keys"))),
            ft.TextButton(content=ft.Text("Myket page"),
                          on_click=lambda e: asyncio.ensure_future(open_url(page, MYKET_WEB_APP))),
            # v1.3: one-tap update check via the official Myket intent
            ft.TextButton(content=ft.Text("Check for updates"),
                          on_click=lambda e: asyncio.ensure_future(
                              myket_intent(page, MYKET_CHECK_UPDATE, MYKET_WEB_APP))),
        ], spacing=0, wrap=True, run_spacing=4),
    )

    # ---- usage & limits (approximate; refreshed after every reply)
    def _fmt_reset(epoch: float) -> str:
        if not epoch:
            return "—"
        secs = epoch - time.time()
        if secs <= 0:
            return "now"
        if secs < 90:
            return f"{int(secs)}s"
        if secs < 5400:
            return f"{int(secs // 60)}m"
        if secs < 129600:
            return f"{int(secs // 3600)}h"
        return f"{secs / 86400:.1f}d"

    def _usage_bar(label: str, used: int, limit: int, remaining: int,
                   reset: float, color) -> ft.Control:
        # with a known limit: show window usage (limit - remaining) of limit;
        # without one: just the lifetime/remaining numbers
        if limit:
            shown = max(0, limit - remaining)
            pct = min(1.0, shown / limit)
            right = f"{shown:,} / {limit:,}"
        else:
            shown, pct = 0, 0.0
            right = (f"{used:,} used · {remaining:,} left" if remaining
                     else f"{used:,} used")
        # threshold color: comfortable → accent, warm (>70%) → amber,
        # critical (>90%) → error (the bar mirrors the number, instantly)
        if pct > 0.9:
            color = ft.Colors.ERROR
        elif pct > 0.7:
            color = "#F59E0B"
        return ft.Column([
            ft.Row([
                ft.Text(label, size=TS_BODY_SM, color=ft.Colors.ON_SURFACE_VARIANT),
                ft.Container(expand=True),
                ft.Text(right, size=TS_BODY_SM, weight=ft.FontWeight.W_600),
            ], spacing=4),
            ft.ProgressBar(value=pct, height=6, color=color,
                           bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.OUTLINE)),
            ft.Text(f"resets in {_fmt_reset(reset)}" if reset else "—",
                    size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
        ], spacing=4)

    def _usage_card() -> ft.Container:
        allu = app.store.usage.load_all()
        cur = prefs.model
        u = allu.get(cur) or UsageState(model=cur)
        total_reqs = sum(x.requests_used for x in allu.values())
        total_toks = sum(x.tokens_used for x in allu.values())
        others = [x for x in allu.values() if x.model != cur and x.requests_used]

        def _reset_usage():
            confirm_dialog(page, "Reset usage counters?",
                           "The device-local counts are cleared. Groq's server-side "
                           "limits are unaffected.",
                           danger=False, yes_text="Reset",
                           on_yes=lambda: _do_reset_usage())

        def _do_reset_usage():
            app.store.usage.save_all({})
            toast(page, "Usage counters reset")
            app.rebuild_current_view()

        kids: list = [
            ft.Row([
                ft.Icon(ft.Icons.SPEED, size=20, color=accent),
                ft.Text(f"Current model: {cur}", size=TS_BODY_MD, weight=ft.FontWeight.W_700),
                ft.Container(expand=True),
                ft.Text("approximate", size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
            ]),
            ft.Text("Counts replies sent from this device. Groq's rolling rate-limit "
                    "windows come from each reply's headers and depend on your plan.",
                    size=11, color=ft.Colors.ON_SURFACE_VARIANT),
            ft.Divider(),
            _usage_bar("Requests (current window)", u.requests_used, u.limit_requests,
                       u.remaining_requests, u.reset_requests, accent),
            _usage_bar("Tokens (current window)", u.tokens_used, u.limit_tokens,
                       u.remaining_tokens, u.reset_tokens, accent),
            ft.Divider(),
            ft.Row([
                ft.Text("Total, all models:", size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                ft.Container(expand=True),
                ft.Text(f"{total_reqs:,} requests · {total_toks:,} tokens",
                        size=12, weight=ft.FontWeight.W_600),
            ]),
        ]
        for x in others[:4]:
            kids.append(ft.Row([
                ft.Text(x.model, size=11, color=ft.Colors.ON_SURFACE_VARIANT),
                ft.Container(expand=True),
                ft.Text(f"{x.requests_used:,} req · {x.tokens_used:,} tok",
                        size=11, color=ft.Colors.ON_SURFACE_VARIANT),
            ]))
        if not u.requests_used:
            kids.append(ft.Row([
                ft.Icon(ft.Icons.INFO_OUTLINE, size=14, color=accent),
                ft.Text("No replies yet — send a message to see usage.",
                        size=12, color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8))
        kids.append(ft.Row([
            ft.TextButton(content=ft.Text("Reset counters"),
                          on_click=lambda e: _reset_usage()),
        ]))
        return ft.Container(
            content=ft.Column(kids, spacing=8),
            padding=ft.Padding.all(16),
            bgcolor=ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW,
            border_radius=R_CARD,
        )

    usage_card = _usage_card()

    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            ft.AppBar(
                leading=ft.IconButton(icon=ft.Icons.ARROW_BACK,
                                      on_click=lambda e: app.back()),
                title=ft.Text("Settings", weight=ft.FontWeight.W_600),
                center_title=True, bgcolor=ft.Colors.SURFACE,
            ),
            ft.ListView([
                section(ft.Icons.KEY, "API", card(ft.Row([key_status, ft.Container(expand=True), change_key]),
                                   ft.Divider(),
                                   model_row)),
                section(ft.Icons.TUNE, "Generation", card(
                    ft.Row([ft.Text("Temperature", size=14), ft.Container(expand=True), temp_val]),
                    temp_slider, temp_help, max_tok)),
                section(ft.Icons.ARTICLE_OUTLINED, "System prompt", card(sys_field, ft.Row([reset_sys]))),
                section(ft.Icons.PALETTE_OUTLINED, "Theme", card(theme_seg)),
                section(ft.Icons.EXTENSION, "Plugins",
                        card(*_plugin_rows())),
                section(ft.Icons.FORMAT_SIZE, "Chat", chat_display_card),
                section(ft.Icons.RECORD_VOICE_OVER, "Voice", voice_card),
                section(ft.Icons.BACKUP, "Backup", backup_card),
                section(ft.Icons.PERSON_OUTLINE, "Personalization", card(
                    nick,
                    ft.Row([ft.Text("Enable personalization", size=14, expand=True), pers_switch]),
                    ft.Row([ft.Text("AI titles for new chats", size=14, expand=True),
                            auto_title_switch]),
                    ft.Divider(),
                    *[about_field(k, l, h) for k, l, h in ABOUT_FIELDS],
                    ft.Divider(),
                    tone_dd, length_dd, formal_dd, lang_dd,
                )),
                section(ft.Icons.STOREFRONT, "Myket", myket_card),
                section(ft.Icons.SPEED, "Usage & limits", usage_card),
                section(ft.Icons.INFO_OUTLINE, "About", about_card),
                ft.Container(height=24),
            ], spacing=12, padding=ft.Padding.symmetric(vertical=16, horizontal=16), expand=True),
        ], spacing=0, expand=True),
    )


# ============================================================ app shell
class TakApp:
    def __init__(self, page: ft.Page):
        self.page = page
        _PAGE_REF[0] = page          # for copy/link helpers inside bubbles
        self.store = Store()
        self.store.prefs = self.store.load_prefs()
        self.prefs = self.store.prefs
        self.models_cache: list[tuple[str, str]] = list(FALLBACK_MODELS)
        self.view: str = "onboarding"      # onboarding | chats | chat | settings | search
        self.current_folder: str = ""      # "" = All chats (folder filter)
        self.current_chat_id: Optional[str] = None
        self.chat_screen: Optional[ChatScreen] = None
        self._key_dialog_open = False
        self.scheduler = Scheduler(self)
        self.search_query: str = ""        # v1.3: chats-page search
        self.chat_selection: set = set()  # v1.3: multi-select chat ids
        self._models_loading: bool = False  # v1.4: model list fetch in flight
        # v1.6 plugin system: registry + builtins + user-dropped plugins
        self.plugins = PluginManager(self.store)
        for _p in (WorkspacePlugin(), WebPlugin(), GitHubPlugin(),
                   GmailPlugin(), DevicePlugin()):
            self.plugins.register(_p)
        try:
            self.plugins.load_external()
        except Exception:  # noqa: BLE001
            pass

        page.title = f"{APP_NAME} {APP_VERSION}"
        try:
            page.on_resize = self._on_resize
        except Exception:  # noqa: BLE001
            pass
        self.apply_theme()

    def _on_resize(self, e) -> None:
        """Viewport crossed the wide-column threshold → relayout."""
        if self.view in ("chats", "chat", "settings", "schedules", "search"):
            try:
                self._render()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ theme
    @property
    def dark(self) -> bool:
        mode = self.prefs.theme_mode
        if mode == "system":
            # v1.2.0 bug: `!=` made "follow system" pick the OPPOSITE theme
            # (phone light → app dark). platform_brightness IS the current
            # system brightness: dark == dark.
            return self.page.platform_brightness == ft.Brightness.DARK
        return mode != "light"

    def apply_theme(self) -> None:
        self.page.theme = ft.Theme(color_scheme=TAK_DARK if self.dark else TAK_LIGHT)
        self.page.theme_mode = (ft.ThemeMode.DARK if self.dark else ft.ThemeMode.LIGHT)
        # follow the system when it flips while the app is open
        try:
            self.page.on_platform_brightness_change = lambda e: self._on_brightness()
        except Exception:  # noqa: BLE001
            pass
        # re-render open chat too: bubbles embed theme-aware code-block styles
        if self.chat_screen is not None and not self.streaming:
            self.chat_screen.dark = self.dark

    def _on_brightness(self) -> None:
        """System brightness flipped while 'Follow system' is active."""
        if self.prefs.theme_mode == "system":
            self.apply_theme()
            try:
                self._render()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ navigation
    async def enter_app(self) -> None:
        """After onboarding: fetch models in background, show chat list."""
        self.view = "chats"
        asyncio.ensure_future(self.refresh_models(silent=True))
        self.scheduler.start()
        self._render()

    def open_plugin_sheet(self, pid: str) -> None:
        """Configure one plugin: enable switch, credentials, tool list,
        test-connection."""
        page = self.page
        pm = self.plugins
        p = pm.get(pid)
        if p is None:
            return
        stored = pm.secrets(pid)

        def _close():
            try:
                page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass

        fields: dict = {}
        for spec in p.secrets_schema:
            f = ft.TextField(
                label=spec.label, value=stored.get(spec.key, ""),
                password=spec.password, can_reveal_password=spec.password,
                hint_text=spec.help[:70], dense=True, filled=True,
                border_radius=R_FIELD)
            if spec.help:
                f.hint_text = None
                f.helper_text = spec.help[:110]
            fields[spec.key] = f

        enable = ft.Switch(value=pm.is_enabled(pid),
                           on_change=lambda e: (
                               pm.set_enabled(pid, e.control.value),
                               page.update()))

        test_lbl = ft.Text("", size=TS_BODY_SM)
        test_btn = ft.OutlinedButton(
            content=ft.Text("Test connection"),
            icon=ft.Icons.WIFI_TETHERING,
            on_click=lambda e: asyncio.ensure_future(_test()))

        async def _test():
            vals = {k: (f.value or "").strip() for k, f in fields.items()}
            missing = p.missing_secrets(vals)
            if missing:
                test_lbl.value = f"Fill in: {', '.join(missing)}"
                test_lbl.color = ft.Colors.ERROR
                page.update()
                return
            test_btn.disabled = True
            test_lbl.value = "Checking…"
            test_lbl.color = ft.Colors.ON_SURFACE_VARIANT
            page.update()
            loop = asyncio.get_running_loop()
            ok, msg = await loop.run_in_executor(
                None, lambda: p.test_connection(vals))
            test_btn.disabled = False
            test_lbl.value = ("✓ " if ok else "✗ ") + msg
            test_lbl.color = (ft.Colors.SECONDARY if ok else ft.Colors.ERROR)
            page.update()

        def _save():
            vals = {k: (f.value or "").strip() for k, f in fields.items()}
            pm.set_secrets(pid, vals)
            _close()
            toast(page, f"{p.name} settings saved")

        tool_rows = []
        for t in p.tools():
            tool_rows.append(ft.Row([
                ft.Icon(ft.Icons.BUILD_CIRCLE_ROUNDED, size=13,
                        color=ft.Colors.SECONDARY),
                ft.Text(t.name, size=TS_BODY_SM, weight=ft.FontWeight.W_600),
                ft.Text(("(needs your OK)" if t.danger else ""), size=TS_LABEL_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8))

        content_rows = [
            ft.Row([
                ft.Icon(p.icon, size=20, color=ACCENT if self.dark else ACCENT_DARK),
                ft.Column([
                    ft.Text(p.name, size=18, weight=ft.FontWeight.W_700),
                    ft.Text(f"v{p.version} · {p.author}", size=TS_LABEL_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                ], spacing=1, expand=True),
                enable,
            ], spacing=12),
            ft.Text(p.description, size=TS_BODY_SM,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ]
        if fields:
            content_rows.append(ft.Divider(height=1))
            content_rows.append(ft.Text("Credentials", size=TS_LABEL_SM,
                                        weight=ft.FontWeight.W_700,
                                        color=ACCENT if self.dark else ACCENT_DARK))
            content_rows.extend(fields.values())
            content_rows.append(ft.Row(
                [test_btn, ft.Container(expand=True), test_lbl],
                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        content_rows.append(ft.Divider(height=1))
        content_rows.append(ft.Text("Tools", size=TS_LABEL_SM,
                                    weight=ft.FontWeight.W_700,
                                    color=ACCENT if self.dark else ACCENT_DARK))
        content_rows.extend(tool_rows)

        sheet = ft.BottomSheet(
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=16),
                content=ft.Column([
                    ft.Row([
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=20,
                                      on_click=lambda e: _close()),
                    ], spacing=4),
                    *content_rows,
                    ft.Container(height=4),
                    ft.FilledButton(content=ft.Text("Save"),
                                   expand=True,
                                   style=ft.ButtonStyle(
                                       shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                                   on_click=lambda e: _save()),
                ], spacing=10, tight=True, scroll=ft.ScrollMode.AUTO,
                    expand=True),
            ),
            show_drag_handle=True,
            on_dismiss=lambda e: None,
        )
        page.show_dialog(sheet)

    def open_settings(self) -> None:
        self.view = "settings"
        self._render()

    def open_schedules(self) -> None:
        self.view = "schedules"
        self._render()

    # ------------------------------------------------------------ schedule dialog
    async def show_schedule_dialog(self, chat: Optional[Chat] = None,
                                   preset_text: str = "",
                                   edit: Optional[Schedule] = None) -> None:
        """Create or edit a scheduled message.

        v1.3: native Material DatePicker / TimePicker dialogs (no typed
        dates), a weekday selector for Weekly schedules, and full Edit
        support — passing `edit=<Schedule>` prefills every field and
        updates that schedule on Save instead of creating a new one."""
        page = self.page
        dark = self.dark
        accent = ACCENT if dark else ACCENT_DARK
        all_chats = self.store.list_chats()
        if chat is None and edit is not None:
            chat = next((c for c in all_chats if c.id == edit.chat_id), None)
        if chat is None:
            chat = (self.chat_screen.chat if self.chat_screen is not None
                    else (all_chats[0] if all_chats else None))
        if chat is None:
            toast(page, "Create a chat first", error=True)
            return

        # ------------------------------------------------ state
        is_edit = edit is not None
        kind = edit.kind if is_edit else "once"
        at_dt = _datetime.fromtimestamp(edit.at) if (is_edit and edit.at) else _datetime.now()
        # new schedules default to the NEXT 9 AM (never "right now", which
        # immediately fails the "future time" check one second later)
        if is_edit:
            _def_d, _def_t = at_dt.date(), at_dt.time()
        else:
            _now = _datetime.now()
            _nine = _dtime(9, 0)
            _def_d = (_now if _now.time() < _nine else _now + _timedelta(days=1))
            _def_d, _def_t = _def_d.date(), _nine
        picked_date: list = [at_dt.date() if is_edit else _def_d]
        picked_time: list = [at_dt.time() if is_edit else _def_t]
        weekday = edit.weekday if (is_edit and edit.weekday >= 0) else time.localtime().tm_wday

        msg_field = ft.TextField(
            label="Message", value=(edit.message if is_edit else preset_text),
            multiline=True, min_lines=1, max_lines=2, border_radius=R_FIELD,
            hint_text="What should be sent automatically?")

        date_btn = ft.OutlinedButton(
            content=ft.Row([ft.Icon(ft.Icons.CALENDAR_MONTH, size=16),
                            ft.Text(picked_date[0].strftime("%a %d %b %Y"), size=TS_BODY_MD)],
                           spacing=8),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: _pick_date())
        time_btn = ft.OutlinedButton(
            content=ft.Row([ft.Icon(ft.Icons.SCHEDULE, size=16),
                            ft.Text(picked_time[0].strftime("%H:%M"), size=TS_BODY_MD)],
                           spacing=8),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: _pick_time())

        def _pick_date():
            dp = ft.DatePicker(value=picked_date[0],
                               first_date=_datetime.now().date() - _datetime.timedelta(days=365),
                               last_date=_datetime.now().date() + _datetime.timedelta(days=3650))
            dp.on_dismiss = lambda e: _after_date(dp)
            page.show_dialog(dp)

        def _after_date(dp):
            if dp.value is not None:
                picked_date[0] = dp.value if isinstance(dp.value, _datetime) else \
                    _datetime.combine(dp.value, _dtime.min) if isinstance(dp.value, _date) else picked_date[0]
            _update_info()
            try:
                page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
            page.update()

        def _pick_time():
            tp = ft.TimePicker(value=picked_time[0],
                               entry_mode=ft.TimePickerEntryMode.INPUT_ONLY)
            tp.on_dismiss = lambda e: _after_time(tp)
            page.show_dialog(tp)

        def _after_time(tp):
            if tp.value is not None:
                picked_time[0] = tp.value
            _update_info()
            try:
                page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
            page.update()

        kind_seg = ft.SegmentedButton(
            selected=[kind],
            segments=[
                ft.Segment(value="once", label=ft.Text("One time")),
                ft.Segment(value="daily", label=ft.Text("Daily")),
                ft.Segment(value="weekly", label=ft.Text("Weekly")),
            ],
            allow_multiple_selection=False, allow_empty_selection=False,
            on_change=lambda e: _sync_kind(),
        )

        interval_field = ft.TextField(
            label="Every N days", value=str(edit.interval if is_edit else 1),
            border_radius=R_FIELD, keyboard_type=ft.KeyboardType.NUMBER)

        # weekday chips (weekly): Mon..Sun; -1 = anchor's own day
        def _wd_chip(i: int) -> ft.Container:
            sel = (weekday == i)
            label = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][i]
            return ft.Container(
                height=40, alignment=ft.Alignment.CENTER,
                content=ft.Text(label, size=TS_LABEL_SM,
                                 weight=ft.FontWeight.W_600 if sel else ft.FontWeight.W_400,
                                 color=ft.Colors.ON_PRIMARY if sel
                                 else ft.Colors.ON_SURFACE_VARIANT),
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                bgcolor=accent if sel else ft.Colors.with_opacity(0.06, ft.Colors.OUTLINE),
                border_radius=R_FULL, ink=True,
                on_click=lambda e: _pick_weekday(i),
            )

        weekday_row: list = []
        wd_row_ref: list = [None]

        def _pick_weekday(i: int):
            nonlocal weekday
            weekday = i
            _rebuild_wd_row()
            _update_info()
            page.update()

        def _rebuild_wd_row():
            row = wd_row_ref[0]
            if row is not None:
                row.controls = [_wd_chip(i) for i in range(7)]

        chat_dd = ft.Dropdown(
            label="Chat", value=(edit.chat_id if is_edit else chat.id), border_radius=R_FIELD,
            options=[ft.dropdown.Option(key=c.id, text=c.title[:40])
                     for c in all_chats[:30]])

        info = ft.Text("", size=11, color=ft.Colors.ON_SURFACE_VARIANT)

        date_time_row = ft.Row([date_btn, time_btn], spacing=8)
        wd_container = ft.Row([], spacing=8)
        wd_row_ref[0] = wd_container

        def _parse_at() -> Optional[float]:
            """once: picked date+time -> epoch. recurring: today's date with
            the picked clock time as the anchor (weekly: rolled to the
            chosen weekday at save/next_run time via sch.weekday)."""
            try:
                d = picked_date[0]
                t = picked_time[0]
                hh, mm = t.hour, t.minute
                return time.mktime((d.year, d.month, d.day, hh, mm, 0, 0, 0, -1))
            except (ValueError, OverflowError, AttributeError):
                return None

        def _update_info():
            kind_cur = next(iter(kind_seg.selected))
            at = _parse_at()
            if at is None:
                info.value = "Pick a valid date and time."
            elif kind_cur == "weekly":
                wd_name = ["Monday", "Tuesday", "Wednesday", "Thursday",
                           "Friday", "Saturday", "Sunday"][weekday]
                try:
                    interval = max(1, int((interval_field.value or "1").strip() or "1"))
                except ValueError:
                    interval = 1
                probe = Schedule(kind="weekly", at=at, interval=interval,
                                 weekday=weekday)
                info.value = (f"Every {wd_name} at {picked_time[0].strftime('%H:%M')} — "
                              f"next {fmt_next_run(probe.next_run())}")
            else:
                info.value = f"First send: {time.strftime('%a %d %b %H:%M', time.localtime(at))}"
            try:
                if info.page:
                    info.update()
                else:
                    page.update()
            except Exception:  # noqa: BLE001
                pass

        def _sync_kind():
            kind_cur = next(iter(kind_seg.selected))
            date_btn.visible = time_btn.visible = (kind_cur == "once")
            interval_field.visible = (kind_cur != "once")
            interval_field.label = "Every N weeks" if kind_cur == "weekly" else "Every N days"
            wd_container.visible = (kind_cur == "weekly")
            _rebuild_wd_row()
            _update_info()
            page.update()

        def _close():
            try:
                page.close_dialog()
            except Exception:  # noqa: BLE001
                pass

        def _first_run_preview() -> float:
            """Local preview of when this schedule would fire (approximate:
            uses the picked date/time even if it's today)."""
            try:
                return _parse_at() or time.time()
            except Exception:  # noqa: BLE001
                return time.time()

        async def _save():
            text = (msg_field.value or "").strip()[:MAX_INPUT_CHARS]
            if not text:
                toast(page, "Message is empty", error=True)
                return
            kind_cur = next(iter(kind_seg.selected))
            at = _parse_at()
            if at is None:
                toast(page, "Pick a valid date and time", error=True)
                return
            try:
                interval = max(1, int((interval_field.value or "1").strip() or "1"))
            except ValueError:
                interval = 1
            if kind_cur == "once" and at <= time.time() + 5:
                toast(page, "Pick a time in the future — schedules run in "
                            "your local time", error=True)
                return
            wd = weekday if kind_cur == "weekly" else -1
            _next_label = fmt_next_run(at)
            if is_edit:
                edit.message = text
                edit.kind = kind_cur
                edit.at = at
                edit.interval = interval
                edit.weekday = wd
                edit.enabled = True
                edit.done = False
                edit.expired = False
                edit.last_run = 0.0
                edit.chat_id = chat_dd.value or edit.chat_id
                sch = edit
            else:
                sch = Schedule(
                    id=uuid.uuid4().hex,
                    chat_id=(chat_dd.value or chat.id),
                    message=text, kind=kind_cur, at=at, interval=interval,
                    weekday=wd)
            self.store.upsert_schedule(sch)
            self.scheduler.start()      # in case it isn't ticking yet
            toast(page, ("Updated ✓ " if is_edit else "Scheduled ✓ ")
                  + fmt_next_run(sch.next_run()))
            self.rebuild_current_view()
            _close()

        dlg = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.Icons.SCHEDULE_SEND, color=accent, size=22),
                ft.Text("Edit schedule" if is_edit else "Schedule message",
                        weight=ft.FontWeight.W_700),
            ], spacing=8),
            content=ft.Column([
                chat_dd, msg_field, kind_seg,
                date_time_row,
                ft.Text(f"Runs in your local time ({time.tzname[0]})",
                        size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
                wd_container,
                interval_field, info,
            ], spacing=12, tight=True, scroll=ft.ScrollMode.AUTO),
            actions=[
                ft.TextButton(content=ft.Text("Cancel"), on_click=lambda e: _close()),
                ft.FilledButton(content=ft.Text("Save" if is_edit else "Schedule"),
                                style=ft.ButtonStyle(bgcolor=accent,
                                                     color=ft.Colors.WHITE),
                                on_click=lambda e: _save()),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        _sync_kind()
        page.show_dialog(dlg)

    def open_settings_usage(self) -> None:
        """Jump to Settings scrolled to the usage card (from the chat menu)."""
        self.open_settings()
        try:
            cs = getattr(self, "chat_screen", None)
            # let the page paint, then scroll the settings list to the bottom
            # where the Usage & limits card sits
            def _scroll(_e=None):
                try:
                    lv = next((c for c in self.page.controls[0].content.controls
                               if isinstance(c, ft.ListView)), None)
                    if lv is not None:
                        coro = lv.scroll_to(offset=-1, duration=400)
                        if asyncio.iscoroutine(coro):
                            asyncio.ensure_future(coro)
                except Exception:  # noqa: BLE001
                    pass
            self.page.run_task(_scroll)
        except Exception:  # noqa: BLE001
            pass

    def back(self) -> None:
        if self.view == "settings":
            self.view = "chats" if self.current_chat_id is None else "chat"
            self._render()
        elif self.view == "search":
            self.view = "chats"
            self._render()
        elif self.view == "chat":
            self.view = "chats"
            self._render()
        elif self.view == "schedules":
            self.view = "chat" if (self.current_chat_id is not None
                                   and self.chat_screen is not None) else "chats"
            self._render()
        else:
            self.view = "chats"
            self._render()

    async def open_chat(self, chat: Chat) -> None:
        self.current_chat_id = chat.id
        self.view = "chat"
        # v1.3: every chat remembers the model you last used in it —
        # switching back restores it (if that model still exists)
        if chat.model and chat.model in [m for m, _ in self.models_cache]:
            if chat.model != self.prefs.model:
                self.prefs.model = chat.model
                self.store.save_prefs()
        self.chat_screen = ChatScreen(self, chat)
        self.chat_screen._load_draft()      # v1.3: restore unsent text
        self._render()
        # persisted queue: if this chat has queued messages from a previous
        # session (app closed while messages were waiting), resume now
        cs = self.chat_screen
        if cs._queued_count():
            asyncio.ensure_future(cs._resume_queue())

    async def open_chat_by_id(self, cid: str) -> None:
        chat = self.store.load_chat(cid)
        if chat is None:
            toast(self.page, "Chat not found", error=True)
            return
        await self.open_chat(chat)

    def refresh_chat_list(self) -> None:
        if self.view == "chats":
            self._render()

    def rebuild_current_view(self) -> None:
        self._render()

    # ------------------------------------------------------------ models
    def set_models(self, models: list[tuple[str, str]]) -> None:
        self.models_cache = models or list(FALLBACK_MODELS)
        prefs = self.prefs
        if prefs.model not in [m for m, _ in self.models_cache]:
            prefs.model = self.models_cache[0][0]
            self.store.save_prefs()

    async def refresh_models(self, silent: bool = False) -> None:
        if not self.prefs.api_key or self._models_loading:
            return
        self._models_loading = True
        try:
            self.refresh_chat_list()   # repaint the Settings row hint
        except Exception:  # noqa: BLE001
            pass
        try:
            models = await groq_list_models(self.prefs.api_key, self.prefs.base_url)
            self.set_models(models)
            if not silent:
                toast(self.page, f"{len(models)} models available")
        except GroqError as ex:
            if not silent:
                def _retry():
                    asyncio.ensure_future(self.refresh_models())
                toast_action(self.page, ex.message + " — tap Retry when you're "
                              "back online", "Retry", _retry)
        finally:
            self._models_loading = False
            try:
                self.refresh_chat_list()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ backup UI
    async def backup_export_ui(self) -> None:
        """Export everything (never the API key) to a JSON file via the
        system save dialog; falls back to the clipboard if the picker
        is unavailable (flet-web desktop-test builds)."""
        page = self.page
        try:
            payload = self.store.export_backup().encode("utf-8")
        except Exception as ex:  # noqa: BLE001
            toast(page, f"Export failed: {ex}", error=True)
            return
        fname = f"takgroq-backup-{time.strftime('%Y%m%d-%H%M%S')}.json"
        fp = getattr(page, "_tak_fp", None)
        if fp is None:
            fp = ft.FilePicker()
            try:
                page.services.append(fp)
                page.update()
            except Exception:  # noqa: BLE001
                pass
            page._tak_fp = fp
        try:
            saved = await fp.save_file(dialog_title="Save TakGroq backup",
                                       file_name=fname,
                                       file_type=ft.FilePickerFileType.CUSTOM
                                       if hasattr(ft.FilePickerFileType, "CUSTOM")
                                       else ft.FilePickerFileType.ANY,
                                       allowed_extensions=["json"],
                                       src_bytes=payload)
            if saved:
                toast(page, f"Backup saved: {saved}")
            else:
                # user cancelled OR platform refused the bytes API — offer
                # the clipboard so the data is never lost
                await copy_text(page, self.store.export_backup())
                toast(page, "Backup copied to clipboard (picker unavailable)")
        except Exception as ex:  # noqa: BLE001
            await copy_text(page, self.store.export_backup())
            toast(page, "Backup copied to clipboard (picker unavailable)")

    async def backup_import_ui(self, *, merge: bool = True) -> None:
        """Pick a takgroq-backup-*.json and restore it (merge or wipe)."""
        page = self.page
        fp = getattr(page, "_tak_fp", None)
        if fp is None:
            fp = ft.FilePicker()
            try:
                page.services.append(fp)
                page.update()
            except Exception:  # noqa: BLE001
                pass
            page._tak_fp = fp
        try:
            files = await fp.pick_files(dialog_title="Choose a TakGroq backup",
                                        file_type=ft.FilePickerFileType.CUSTOM
                                        if hasattr(ft.FilePickerFileType, "CUSTOM")
                                        else ft.FilePickerFileType.ANY,
                                        allowed_extensions=["json", "txt"],
                                        with_data=True)
            if not files:
                return
            data = files[0].bytes
            if data is None and files[0].path:
                data = Path(files[0].path).read_bytes()
            doc = json.loads((data or b"{}").decode("utf-8", "replace"))
        except Exception as ex:  # noqa: BLE001
            toast(page, f"Could not read the backup file: {ex}", error=True)
            return
        try:
            counts = self.store.import_backup(doc, mode="merge" if merge else "overwrite")
        except ValueError as ex:
            toast(page, str(ex), error=True)
            return
        except Exception as ex:  # noqa: BLE001
            toast(page, f"Import failed: {ex}", error=True)
            return
        self.store.prefs = self.store.load_prefs()
        self.prefs = self.store.prefs
        toast(page, f"Imported ✓ {counts['chats']} chats ({counts['messages']} messages), "
                    f"{counts['folders']} folders, {counts['schedules']} schedules")
        self.rebuild_current_view()

    # ------------------------------------------------------------ model picker
    def show_model_sheet(self) -> None:
        """Searchable model picker (v1.4): favorites section, per-model avatars,
        live filtering, one-tap star. Replaces the old cramped dropdown."""
        page = self.page
        dark = self.dark
        accent = ACCENT if dark else ACCENT_DARK
        models = self.models_cache or list(FALLBACK_MODELS)
        lookup = dict(models)

        search = ft.TextField(
            hint_text="Search models…", dense=True, filled=True,
            border_radius=R_FIELD, prefix_icon=ft.Icons.SEARCH,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            on_change=lambda e: _render_rows(),
        )
        rows_col = ft.Column(spacing=4, tight=True, scroll=ft.ScrollMode.AUTO,
                              expand=True)
        sheet_h = min(600, int((page.height or 700) * 0.72))

        def _label(text: str) -> ft.Control:
            return ft.Container(
                padding=ft.Padding.only(left=12, top=8, bottom=4),
                content=ft.Text(text.upper(), size=TS_LABEL_SM,
                                weight=ft.FontWeight.W_700, color=accent),
            )

        def _row(mid: str) -> ft.Control:
            cur = mid == self.prefs.model
            desc = lookup.get(mid, "")

            def _pick(_e=None):
                if self.view == "chat" and self.chat_screen is not None:
                    # switching inside a chat changes THAT chat's model
                    # (it remembers per chat since v1.3) — say so
                    self.prefs.model = mid
                    self.chat_screen.chat.model = mid
                    self.store.save_chat(self.chat_screen.chat)
                    self.store.save_prefs()
                    _close()
                    toast(page, f"Model for this chat: {mid}")
                else:
                    self.prefs.model = mid
                    self.store.save_prefs()
                    _close()
                    toast(page, f"Default model: {mid}")
                self.rebuild_current_view()

            def _star(_e=None):
                if mid in self.prefs.favorite_models:
                    self.prefs.favorite_models = [x for x in self.prefs.favorite_models
                                                  if x != mid]
                else:
                    self.prefs.favorite_models = (self.prefs.favorite_models + [mid])[:10]
                self.store.save_prefs()
                _render_rows()

            star_btn = ft.IconButton(
                icon=(ft.Icons.STAR_ROUNDED if mid in self.prefs.favorite_models
                      else ft.Icons.STAR_OUTLINE_ROUNDED),
                icon_color=accent, icon_size=18, tooltip="Pin to top",
                on_click=lambda e: _star(),
            )
            return ft.Container(
                content=ft.Row([
                    _avatar_circle(mid, mid, dark, size=40, font_px=14),
                    ft.Column([
                        ft.Row([
                            ft.Text(mid, size=TS_BODY_MD,
                                    weight=ft.FontWeight.W_600,
                                    color=accent if cur else ft.Colors.ON_SURFACE),
                            *([ft.Icon(ft.Icons.CHECK_ROUNDED, size=16,
                                       color=accent)] if cur else []),
                        ], spacing=4),
                        *([ft.Text(desc, size=TS_BODY_SM,
                                   color=ft.Colors.ON_SURFACE_VARIANT,
                                   max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
                          if desc else []),
                    ], spacing=2, expand=True, tight=True),
                    star_btn,
                ], spacing=12),
                padding=ft.Padding.symmetric(horizontal=12, vertical=4),
                bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY) if cur else None,
                border_radius=R_SM, ink=True,
                on_click=lambda e: _pick(),
            )

        loading_bar = ft.ProgressBar(
            height=2, color=accent,
            bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.OUTLINE),
            visible=self._models_loading)

        def _render_rows():
            q = (search.value or "").strip().lower()
            favs = [m for m in self.prefs.favorite_models if m in lookup]
            rows: list[ft.Control] = []
            shown_fav = [m for m in favs
                         if not q or q in m.lower() or q in lookup.get(m, "").lower()]
            shown_all = [m for m, _ in models if m not in favs
                         and (not q or q in m.lower() or q in lookup.get(m, "").lower())]
            if shown_fav:
                rows.append(_label("Favorites"))
                rows += [_row(m) for m in shown_fav]
            if shown_all:
                rows.append(_label("All models"))
                rows += [_row(m) for m in shown_all]
            if not rows:
                rows.append(ft.Container(
                    padding=ft.Padding.all(24), alignment=ft.Alignment.CENTER,
                    content=ft.Text("No models match your search", size=TS_BODY_MD,
                                     color=ft.Colors.ON_SURFACE_VARIANT),
                ))
            rows_col.controls = rows
            try:
                page.update()
            except Exception:  # noqa: BLE001
                pass

        sheet = ft.BottomSheet(
            content=ft.Container(
                padding=ft.Padding.symmetric(horizontal=8, vertical=8),
                content=ft.Column([
                    ft.Row([
                        ft.Icon(ft.Icons.SMART_TOY_OUTLINED, size=20, color=accent),
                        ft.Text("Choose a model", size=TS_TITLE_MD,
                                weight=ft.FontWeight.W_700),
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=18,
                                      tooltip="Close", on_click=lambda e: _close()),
                    ], spacing=8),
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=4),
                        content=search),
                    loading_bar,
                    rows_col,
                ], spacing=8, tight=True, height=sheet_h),
            ),
        )

        def _close():
            sheet.open = False
            try:
                page.update()
            except Exception:  # noqa: BLE001
                pass

        page.show_dialog(sheet)
        sheet.open = True
        _render_rows()
        try:
            search.focus()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ dialogs
    async def show_key_dialog(self) -> None:
        if self._key_dialog_open:
            return
        self._key_dialog_open = True
        page = self.page
        prefs = self.prefs
        key_hint = ft.Text("", size=TS_LABEL_SM)
        tf = ft.TextField(label="Groq API key", value=prefs.api_key, password=True,
                          can_reveal_password=True, border_radius=R_FIELD, filled=True,
                          autofocus=True, hint_text="gsk_…",
                          on_change=lambda e: _live_check(),
                          on_submit=lambda e: asyncio.ensure_future(_save()))

        def _live_check():
            """Inline feedback while typing: Groq keys start with gsk_."""
            k = (tf.value or "").strip()
            if not k:
                key_hint.value = ""
            elif not k.lower().startswith("gsk_"):
                key_hint.value = "Groq keys usually start with gsk_ — double-check it"
                key_hint.color = ft.Colors.ERROR
            else:
                key_hint.value = "Looks like a Groq key ✓" if len(k) >= 20 else ""
                key_hint.color = ft.Colors.SECONDARY
            try:
                page.update()
            except Exception:  # noqa: BLE001
                pass

        async def _save():
            key = (tf.value or "").strip()
            if not key:
                return
            page.pop_dialog()
            self._key_dialog_open = False
            if key == prefs.api_key:
                return
            prefs.api_key = key
            prefs.onboarded = True
            self.store.save_prefs()
            await self.refresh_models(silent=True)

        def _cancel(_e=None):
            page.pop_dialog()
            self._key_dialog_open = False

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Row([ft.Icon(ft.Icons.KEY, color=ACCENT, size=22),
                          ft.Text("Your Groq API key", weight=ft.FontWeight.W_600)], spacing=8),
            # responsive width (fixed 320px overflowed narrow phones)
            content=ft.Container(content=ft.Column([tf, key_hint], spacing=4,
                                                   tight=True), expand=True),
            actions=[
                ft.TextButton(content=ft.Text("Cancel"), on_click=_cancel),
                ft.FilledButton(content=ft.Text("Save"), on_click=lambda e: asyncio.ensure_future(_save())),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
            on_dismiss=_cancel,
        )
        page.show_dialog(dlg)

    # ------------------------------------------------------------ render
    MAX_COLUMN_DP = 720   # tablets/desktop: keep the app column phone-like

    def _wrap_wide(self, content: ft.Control) -> ft.Control:
        """Phone-first: on viewports wider than MAX_COLUMN_DP the app keeps
        a centered, readable column instead of stretching lines edge to edge."""
        try:
            vw = self.page.width or 412
        except Exception:  # noqa: BLE001
            vw = 412
        if vw <= self.MAX_COLUMN_DP + 24:
            return content
        gutter = (vw - self.MAX_COLUMN_DP) / 2
        return ft.Row(
            controls=[ft.Container(width=gutter),
                      ft.Container(width=self.MAX_COLUMN_DP, content=content),
                      ft.Container(width=gutter)],
            spacing=0, expand=True,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )

    def _render(self) -> None:
        prefs = self.prefs
        if not prefs.onboarded or not prefs.api_key:
            self.page.clean() if hasattr(self.page, "clean") else None
            self.page.controls = []
            self.page.add(self._wrap_wide(build_onboarding(self)))
            self.page.update()
            return
        self.page.controls = []
        if self.view == "settings":
            self.page.add(self._wrap_wide(build_settings_page(self)))
        elif self.view == "schedules":
            self.page.add(self._wrap_wide(build_schedules_page(self)))
        elif self.view == "search":
            self.page.add(self._wrap_wide(build_search_page(self)))
        elif self.view == "chat" and self.chat_screen is not None:
            cs = self.chat_screen
            # queue banner: visible only when messages are waiting
            nq = cs._queued_count()
            queue_banner = ft.Container(
                visible=bool(nq),
                animate=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
                padding=ft.Padding.symmetric(vertical=4, horizontal=12),
                bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                content=ft.Row([
                    ft.Icon(ft.Icons.HOURGLASS_TOP, size=14,
                            color=ft.Colors.SECONDARY),
                    ft.Text(f"{nq} message{'s' if nq != 1 else ''} queued — sent when the current reply ends",
                            size=12, color=ft.Colors.ON_SURFACE_VARIANT, expand=True),
                    ft.TextButton(content=ft.Text("Clear", size=12),
                                  tooltip="Remove queued messages",
                                  on_click=lambda e: cs._clear_queue()),
                ], spacing=8),
            )
            # v1.3: schedules strip — active schedules targeting this chat
            chat_schedules = [s for s in self.store.load_schedules()
                              if s.chat_id == cs.chat.id and not s.done
                              and not s.expired]
            sched_strip = None
            if chat_schedules:
                def _sched_label(s) -> str:
                    if s.kind == "once":
                        return f"One time · {fmt_next_run(s.next_run())}"
                    return f"{fmt_when_label(s)} · {fmt_next_run(s.next_run())}"
                chips = []
                for s in chat_schedules[:3]:
                    chips.append(ft.Container(
                        content=ft.Text(_sched_label(s), size=TS_LABEL_SM,
                                        color=ft.Colors.SECONDARY,
                                        max_lines=1),
                        padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                        bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                        border_radius=R_FULL,
                    ))
                if len(chat_schedules) > 3:
                    chips.append(ft.Text(f"+{len(chat_schedules) - 3} more",
                                         size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT))
                sched_strip = ft.Container(
                    padding=ft.Padding.symmetric(vertical=4, horizontal=12),
                    bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.OUTLINE),
                    content=ft.Row(
                        [ft.Icon(ft.Icons.SCHEDULE_SEND, size=14,
                                 color=ft.Colors.SECONDARY)] + chips,
                        spacing=8, scroll=ft.ScrollMode.AUTO),
                )
            # v1.3: find-in-chat bar (visible while a find query is active)
            find_bar = None
            if cs.find_query:
                matches = cs.find_matches()
                pos_txt = (f"{min(cs.find_pos + 1, len(matches)) if matches else 0}"
                           f"/{len(matches)}")
                find_bar = ft.Container(
                    padding=ft.Padding.symmetric(vertical=4, horizontal=8),
                    bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
                    content=ft.Row([
                        ft.Icon(ft.Icons.SEARCH, size=16,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Text(f"\"{cs.find_query[:24]}\" · {pos_txt}",
                                size=12, color=ft.Colors.ON_SURFACE_VARIANT,
                                expand=True, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.IconButton(icon=ft.Icons.KEYBOARD_ARROW_UP, icon_size=16,
                                      tooltip="Previous",
                                      on_click=lambda e: cs.find_next(-1)),
                        ft.IconButton(icon=ft.Icons.KEYBOARD_ARROW_DOWN, icon_size=16,
                                      tooltip="Next",
                                      on_click=lambda e: cs.find_next(1)),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=16,
                                      tooltip="Close find",
                                      on_click=lambda e: cs.close_find()),
                    ], spacing=4),
                )
            self.page.add(self._wrap_wide(ft.SafeArea(
                expand=True,
                # NO Stack: flet-web's raster skipped the whole Stack content
                # at portrait widths (message list painted empty while the
                # DOM semantics kept correct rects). Plain Column paints
                # reliably; the jump button sits inside the composer row.
                content=ft.Column([
                    self._chat_appbar(),
                    *([find_bar] if find_bar is not None else []),
                    *([sched_strip] if sched_strip is not None else []),
                    queue_banner,
                    cs.msgs_view,
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8, horizontal=12),
                        bgcolor=ft.Colors.SURFACE_CONTAINER_LOW if self.dark else ft.Colors.SURFACE_CONTAINER,
                        border=ft.Border.only(top=ft.BorderSide(1, ft.Colors.with_opacity(0.10, ft.Colors.OUTLINE))),
                        content=ft.Column([
                            ft.Row(
                                [cs.tpl_btn, cs.jump_btn, cs.composer,
                                 cs.stop_btn if cs.streaming else cs.send_btn],
                                spacing=8),
                            ft.Row([ft.Container(expand=True), cs.counter],
                                   spacing=0),
                        ], spacing=2, tight=True),
                    ),
                ], spacing=0, expand=True),
            )))
        else:
            self.page.add(self._wrap_wide(build_chats_page(self)))
        self.page.update()

    def _chat_appbar(self) -> ft.AppBar:
        cs = self.chat_screen
        chat = cs.chat

        def _menu() -> ft.PopupMenuButton:
            async def _sys_prompt():
                prompt_dialog(
                    self.page, "System prompt for this chat",
                    label="Leave empty to use the global prompt",
                    value=chat.system_prompt,
                    on_ok=lambda new: _apply_sys(new),
                )

            def _apply_sys(new: str):
                chat.system_prompt = new
                self.store.save_chat(chat)
                toast(self.page, "Chat prompt saved")

            async def _export():
                await copy_text(self.page, self.store.export_markdown(chat))

            async def _share():
                md = self.store.export_markdown(chat)
                sh = getattr(self.page, "_tak_share", None)
                if sh is None:
                    sh = ft.Share()
                    try:
                        self.page.services.append(sh)
                        self.page.update()
                    except Exception:  # noqa: BLE001
                        pass
                    self.page._tak_share = sh
                try:
                    await sh.share_text(md[:8000], title="Share chat")
                except Exception:  # noqa: BLE001
                    await copy_text(self.page, md)

            def _find():
                self.chat_screen.open_find()
                # put the query prompt up: small inline dialog
                prompt_dialog(
                    self.page, "Find in chat",
                    label="Search this chat",
                    ok_text="Find",
                    on_ok=lambda q: self._apply_find(q))

            def _apply_find(q: str):
                if self.chat_screen is None:
                    return
                self.chat_screen.find_query = (q or "").strip()
                self.chat_screen.find_pos = 0
                self._render()

            def _templates():
                if self.chat_screen is not None:
                    self.chat_screen.open_templates()

            def _clear():
                confirm_dialog(self.page, "Clear messages?",
                               "All messages in this chat are removed (the chat itself stays).",
                               yes_text="Clear", on_yes=lambda: _do_clear())

            def _do_clear():
                chat.messages = []
                self.store.save_chat(chat)
                cs.rebuild()
                self.page.update()

            return ft.PopupMenuButton(
                icon=ft.Icons.MORE_VERT,
                icon_color=ft.Colors.ON_SURFACE,
                tooltip="Chat menu",
                items=[
                    ft.PopupMenuItem(icon=ft.Icons.TUNE, content=ft.Text("Chat system prompt"),
                                     on_click=lambda e: asyncio.ensure_future(_sys_prompt())),
                    ft.PopupMenuItem(icon=ft.Icons.SEARCH, content=ft.Text("Find in chat"),
                                     on_click=lambda e: _find()),
                    ft.PopupMenuItem(icon=ft.Icons.TEXT_SNIPPET, content=ft.Text("Templates"),
                                     on_click=lambda e: _templates()),
                    ft.PopupMenuItem(icon=ft.Icons.CONTENT_COPY, content=ft.Text("Copy chat (Markdown)"),
                                     on_click=lambda e: asyncio.ensure_future(_export())),
                    ft.PopupMenuItem(icon=ft.Icons.SHARE, content=ft.Text("Share chat"),
                                     on_click=lambda e: asyncio.ensure_future(_share())),
                    ft.PopupMenuItem(icon=ft.Icons.HOURGLASS_TOP,
                                     content=ft.Text("Clear queued messages"),
                                     on_click=lambda e: (cs._clear_queue()
                                                         if cs else None)),
                    ft.PopupMenuItem(icon=ft.Icons.SPEED,
                                     content=ft.Text("Usage & limits"),
                                     on_click=lambda e: self.open_settings_usage()),
                    ft.PopupMenuItem(icon=ft.Icons.SCHEDULE_SEND,
                                     content=ft.Text("Schedule message…"),
                                     on_click=lambda e: asyncio.ensure_future(
                                         self.show_schedule_dialog(
                                             chat,
                                             preset_text=((cs.composer.value or "").strip()
                                                          if cs is not None else "")))),
                    ft.PopupMenuItem(icon=ft.Icons.SCHEDULE,
                                     content=ft.Text("Scheduled messages"),
                                     on_click=lambda e: self.open_schedules()),
                    ft.PopupMenuItem(icon=ft.Icons.DELETE_SWEEP if hasattr(ft.Icons, "DELETE_SWEEP") else ft.Icons.DELETE_OUTLINE,
                                     content=ft.Text("Clear messages"),
                                     on_click=lambda e: _clear()),
                    ft.PopupMenuItem(icon=ft.Icons.SETTINGS, content=ft.Text("Settings"),
                                     on_click=lambda e: self.open_settings()),
                ],
            )

        return ft.AppBar(
            leading=ft.IconButton(icon=ft.Icons.ARROW_BACK,
                                  on_click=lambda e: self.back()),
            title=ft.Row([
                _avatar_circle(chat.id or chat.title, chat.title or "C",
                               self.dark, size=36, font_px=14),
                ft.Column([
                    ft.Text(chat.title or "New chat", size=TS_TITLE_MD, weight=ft.FontWeight.W_600,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(cs.chat.model or cs.prefs.model, size=TS_LABEL_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                ], spacing=0, tight=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            center_title=False,
            bgcolor=ft.Colors.SURFACE,
            actions=[
                # v1.6: this chat's workspace files (plugins)
                ft.IconButton(
                    icon=ft.Icons.FOLDER_OPEN, tooltip="Chat workspace files",
                    on_click=lambda e: cs.open_workspace()),
                # quick model switch without leaving the chat (v1.4)
                ft.IconButton(
                    icon=ft.Icons.TUNE, tooltip="Switch model",
                    on_click=lambda e: self.show_model_sheet()),
                _menu(),
            ],
        )


# ============================================================ main
async def app_main(page: ft.Page):
    # UX7/UX22: Escape closes the topmost dialog/sheet; Ctrl+F opens
    # find-in-chat (web/desktop keyboard conveniences)
    def _on_key(e) -> None:
        try:
            key = getattr(e, "key", "")
            app = getattr(page, "_tak_app", None)
            if key == "Escape":
                page.pop_dialog()
                page.update()
            elif key in ("F", "f") and getattr(e, "ctrl_key", False) and app:
                if app.view == "chat" and app.chat_screen is not None:
                    app.chat_screen.open_find()
        except Exception:  # noqa: BLE001
            pass
    try:
        page.on_keyboard_event = _on_key
    except Exception:  # noqa: BLE001
        pass
    app = TakApp(page)
    page._tak_app = app
    page.on_close = lambda e: None
    if app.prefs.onboarded and app.prefs.api_key:
        app.view = "chats"
        asyncio.ensure_future(app.refresh_models(silent=True))
        # scheduler: fires due/overdue scheduled messages, then keeps ticking
        app.scheduler.start()
    app._render()


def main() -> None:
    ft.run(app_main)


if __name__ == "__main__":
    main()


