
import asyncio
import json
import os
import re
import time
import urllib.request
import urllib.error
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import flet as ft

APP_NAME = "TakGroq"
APP_VERSION = "1.2.0"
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
    secondary="#0891B2", on_secondary="#FFFFFF",
    secondary_container="#CFF4FB", on_secondary_container="#0E3A44",
    tertiary="#0891B2", on_tertiary="#FFFFFF",
    tertiary_container="#CFF4FB", on_tertiary_container="#0E3A44",
    surface="#F5F7FA", on_surface="#0B0F14", on_surface_variant="#4A5562",
    surface_container_lowest="#FFFFFF", surface_container_low="#EEF1F5",
    surface_container="#E7EBF1", surface_container_high="#DFE5EC",
    surface_container_highest="#D5DDE6",
    outline="#9AA5B1", outline_variant="#C4CCD4",
    error="#DC2626", on_error="#FFFFFF",
)

ACCENT = "#F55036"        # Groq orange (dark theme)
ACCENT_DARK = "#D93A20"   # darkened for light theme legibility
CYAN = "#22D3EE"
CYAN_DARK = "#0891B2"

R_BUBBLE = 18
R_CARD = 16
R_FIELD = 14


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

    def to_dict(self) -> dict:
        return {"role": self.role, "content": self.content, "ts": self.ts,
                "model": self.model, "edited": self.edited, "error": self.error,
                "queued": self.queued}

    @classmethod
    def from_dict(cls, d: dict) -> "Msg":
        return cls(role=str(d.get("role", "user")), content=str(d.get("content", "")),
                   ts=float(d.get("ts") or 0), model=str(d.get("model", "")),
                   edited=bool(d.get("edited")), error=bool(d.get("error")),
                   queued=bool(d.get("queued")))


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

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "created": self.created,
                "updated": self.updated,
                "messages": [m.to_dict() for m in self.messages],
                "system_prompt": self.system_prompt, "pinned": self.pinned,
                "folder_id": self.folder_id}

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
        )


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
    nickname: str = ""
    about: dict = field(default_factory=lambda: dict(DEFAULT_ABOUT))
    style: dict = field(default_factory=lambda: dict(DEFAULT_STYLE))
    personalization_enabled: bool = True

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
    enabled: bool = True
    done: bool = False             # "once" already fired
    last_run: float = 0.0
    created: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"id": self.id, "chat_id": self.chat_id, "message": self.message,
                "kind": self.kind, "at": self.at, "interval": self.interval,
                "enabled": self.enabled, "done": self.done, "last_run": self.last_run,
                "created": self.created}

    @classmethod
    def from_dict(cls, d: dict) -> "Schedule":
        def _f(name: str, default: float = 0.0) -> float:
            try:
                return float(d.get(name) or default)
            except (TypeError, ValueError):
                return default
        return cls(id=str(d.get("id") or uuid.uuid4().hex),
                   chat_id=str(d.get("chat_id") or ""),
                   message=str(d.get("message") or ""),
                   kind=str(d.get("kind") or "once"),
                   at=_f("at"), interval=max(1, int(_f("interval", 1))),
                   enabled=bool(d.get("enabled", True)),
                   done=bool(d.get("done")), last_run=_f("last_run"),
                   created=_f("created"))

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
            return now if self.at <= now else self.at
        t = self.at
        while t <= now:
            t += step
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
        async for delta in groq_stream_chat(
            api_key=prefs.api_key, model=model, messages=api_messages,
            base_url=prefs.base_url or GROQ_BASE, max_tokens=prefs.max_tokens,
            temperature=prefs.temperature, usage_callback=_on_usage,
        ):
            buf += delta
            ai_msg.content = buf
            if on_delta is not None:
                on_delta(ai_msg)
    except GroqError as ex:
        ai_msg.error = True
        ai_msg.content = (f"⚠️ {ex.message}" if ex.kind != "aborted"
                          else (buf + "\n\n*(stopped)*").strip())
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
    (for recurring kinds) rolls the anchor to the next future slot."""

    TICK = 20.0          # seconds between checks

    def __init__(self, app: "TakApp") -> None:
        self.app = app
        self.busy_chats: set = set()    # chat ids with a live (headless) stream
        self._task = None

    # -------------------------------------------------------------- firing
    async def _fire(self, sch: Schedule) -> None:
        app = self.app
        store = app.store
        chat = store.load_chat(sch.chat_id) if sch.chat_id else None
        if chat is None:                       # target chat was deleted
            sch.enabled = False
            store.upsert_schedule(sch)
            return
        if not app.prefs.api_key:
            return                              # retry on a later tick
        # if the user is streaming in this chat in the UI, retry next tick
        cs = app.chat_screen
        if cs is not None and cs.chat.id == chat.id and cs.streaming:
            return
        if chat.id in self.busy_chats:
            return
        self.busy_chats.add(chat.id)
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
            finally:
                # refresh UI if the target chat is open (or the list page)
                cs3 = app.chat_screen
                if cs3 is not None and cs3.chat.id == chat.id and not cs3.streaming:
                    cs3.rebuild()
                    try:
                        cs3._scroll_bottom()
                    except Exception:  # noqa: BLE001
                        pass
                    app.page.update()
                app.refresh_chat_list()
        finally:
            self.busy_chats.discard(chat.id)
        # advance the schedule AFTER the attempt (success or error — the
        # error bubble lands in the chat so nothing fails silently)
        sch.last_run = time.time()
        if sch.kind == "once":
            sch.done = True
        else:
            step = sch.interval * (86400.0 if sch.kind == "daily" else 604800.0)
            t = sch.at
            now = time.time()
            while t <= now:
                t += step
            sch.at = t
        store.upsert_schedule(sch)
        # if the open chat now has queued messages, hand them over
        cs4 = app.chat_screen
        if (cs4 is not None and cs4.chat.id == chat.id and not cs4.streaming
                and cs4._queued_count()):
            cs4._drain_queue()

    async def check(self) -> int:
        """Fire everything due; returns how many fired."""
        now = time.time()
        fired = 0
        for sch in self.app.store.load_schedules():
            if not sch.enabled or sch.done:
                continue
            nxt = sch.next_run(now)
            if nxt and nxt <= now:
                await self._fire(sch)
                fired += 1
        return fired

    # -------------------------------------------------------------- loop
    async def run(self) -> None:
        # catch-up pass: anything that came due while the app was closed
        try:
            n = await self.check()
            if n:
                toast(self.app.page, f"{n} scheduled message{'s' if n != 1 else ''} sent")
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

    async def run_now(self, sch: Schedule) -> None:
        """Manual 'Run now' from the schedules page."""
        await self._fire(sch)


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
        self._cache: dict[str, Chat] = {}
        self.usage = UsageTracker(self)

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
    def __init__(self, message: str, kind: str = "error") -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind            # error | auth | rate | network | aborted


def _friendly_error(status: int, body: str) -> GroqError:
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
        return GroqError("Rate limit reached. Wait a moment or pick a smaller model.", "rate")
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
    out.extend(history[-MAX_HISTORY:])
    return out



import asyncio
import json
import urllib.request
import urllib.error
from typing import AsyncIterator, Optional

import flet as ft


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
) -> AsyncIterator[str]:
    """Yield assistant text deltas from Groq's OpenAI-compatible endpoint.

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
            queue.put_nowait(("err", _friendly_error(e.code, raw)))
        except Exception as e:  # noqa: BLE001
            queue.put_nowait(("err", GroqError(f"Connection failed: {e}", "network")))

    loop.run_in_executor(None, _worker)

    aborted = False
    usage_fired = False
    resp_headers: dict = {}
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
                if choices:
                    delta = (choices[0].get("delta") or {}).get("content")
                    if delta:
                        yield delta
    except GeneratorExit:
        raise
    finally:
        if aborted:
            raise GroqError("Stopped.", "aborted")


# ================================================================== UI helpers
def _current_page() -> "ft.Page":
    """The page object for clipboard/url helpers inside module-level widgets."""
    return _PAGE_REF[0] if _PAGE_REF[0] is not None else None


_PAGE_REF: list = [None]   # set by TakApp.__init__ (module-level singleton)

def toast(page: ft.Page, msg: str, error: bool = False) -> None:
    page.show_dialog(ft.SnackBar(
        content=ft.Text(msg),
        bgcolor=ft.Colors.ERROR_CONTAINER if error else None,
    ))


def _code_style_sheet(dark: bool):
    """Code blocks that match the app theme with readable contrast (WCAG >= 4.5:1).
    Dark theme: deep navy surface + light text (no more white blocks).
    Light theme: neutral grey surface + dark text."""
    from flet.controls.core.markdown import MarkdownStyleSheet
    if dark:
        bg, fg = "#0A1017", "#D8E2EC"
        border = "#1E2833"
    else:
        bg, fg = "#F0F2F5", "#1A2330"
        border = "#D5DAE1"
    return MarkdownStyleSheet(
        code_text_style=ft.TextStyle(font_family="monospace", size=13, color=fg),
        codeblock_decoration=ft.BoxDecoration(
            bgcolor=bg,
            border=ft.Border.all(1, border),
            border_radius=ft.BorderRadius.all(10),
        ),
        codeblock_padding=ft.Padding.all(12),
        blockquote_decoration=ft.BoxDecoration(
            bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.SECONDARY),
            border=ft.Border.only(left=ft.BorderSide(3, ft.Colors.SECONDARY)),
            border_radius=ft.BorderRadius.all(6),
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
        title=ft.Text(title, weight=ft.FontWeight.W_600),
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



import asyncio
import re
import time
import uuid
from typing import Optional

import flet as ft


# ============================================================ message bubble
_CODE_FENCE_RE = re.compile(r"```([\w+#.-]*)\n(.*?)```", re.S)


def _message_body(msg: "Msg", dark: bool, *, streaming: bool = False) -> ft.Control:
    """Message content: Markdown runs + fenced code rendered as our own
    code cards (language header + Copy button INSIDE the card, next to
    the code — not as chips at the end of the bubble)."""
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
            parts.append(_markdown(before, dark))
        parts.append(_code_card(m.group(1), m.group(2), dark))
        pos = m.end()
    tail = content[pos:]
    if tail.strip() or not parts:
        parts.append(_markdown(tail, dark, hug=hug))
    return ft.Column(parts, spacing=8) if len(parts) > 1 else parts[0]


def _markdown(text: str, dark: bool, *, hug: bool = False) -> ft.Markdown:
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


def _code_card(lang: str, code: str, dark: bool) -> ft.Container:
    """ChatGPT/Claude-style code block: a single card with a header bar
    (language label on the left, Copy button on the right) sitting ON TOP of
    the dark code surface — the copy affordance lives inside the block,
    exactly where the code is."""
    code = code.rstrip("\n")
    lang = (lang or "").strip().lower() or "code"
    if dark:
        bg, header_bg, border = "#0A1017", "#131C27", "#1E2833"
        fg, dim = "#D8E2EC", "#8FA3B8"
    else:
        bg, header_bg, border = "#F0F2F5", "#E6EAF0", "#D5DAE1"
        fg, dim = "#1A2330", "#5A6675"

    def _copy(_e=None):
        return asyncio.ensure_future(copy_text(_current_page(), code))

    header = ft.Container(
        content=ft.Row([
            ft.Text(lang, size=11, weight=ft.FontWeight.W_700, color=dim),
            ft.Container(expand=True),
            ft.TextButton(
                content=ft.Row([
                    ft.Icon(ft.Icons.CONTENT_COPY, size=13, color=dim),
                    ft.Text("Copy", size=11, color=dim, weight=ft.FontWeight.W_600),
                ], spacing=4),
                style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8, vertical=0)),
                tooltip="Copy code", on_click=_copy,
            ),
        ], spacing=4),
        padding=ft.Padding.symmetric(horizontal=10, vertical=2),
        bgcolor=header_bg,
        border=ft.Border.only(bottom=ft.BorderSide(1, border)),
    )
    code_view = ft.Container(
        content=ft.Text(
            # Flutter wraps Text at word boundaries; only pathologically
            # long unbroken tokens (>60 chars) would stick out, so break
            # just those with a zero-width space. Normal code stays clean
            # for select-and-copy.
            re.sub(r"\S{61,}", lambda mm: "​".join(mm.group(0)[i:i + 60] for i in range(0, len(mm.group(0)), 60)), code),
            size=13, font_family="monospace", color=fg,
            selectable=True, expand=True,
        ),
        padding=ft.Padding.all(10),
        bgcolor=bg,
    )
    return ft.Container(
        content=ft.Column([header, code_view], spacing=0),
        border=ft.Border.all(1, border),
        border_radius=ft.BorderRadius.all(10),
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
                   edit_value: str = "", on_edit_change=None) -> ft.Control:
    """One chat bubble. User = right-aligned orange tint; AI = left card with
    model chip. The trailing ⋮ menu gives Edit / Copy / Retry / Delete.
    editing=True swaps the bubble body for an in-place editor."""
    is_user = msg.role == "user"
    err_color = ft.Colors.ERROR_CONTAINER if msg.error else None

    # ---- in-place edit mode (ChatGPT-style: the editor replaces the bubble)
    if editing:
        edit_field = ft.TextField(
            value=edit_value if edit_value is not None else msg.content,
            multiline=True, min_lines=3, max_lines=10,
            border_radius=R_FIELD, filled=True, autofocus=True,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            on_change=(lambda e: on_edit_change(e.control.value)) if on_edit_change else None,
            on_submit=lambda e: on_edit_save() if on_edit_save else None,
        )
        save_btn = ft.FilledButton(
            content=ft.Text("Save", weight=ft.FontWeight.W_600, size=13),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: on_edit_save() if on_edit_save else None,
        )
        cancel_btn = ft.OutlinedButton(
            content=ft.Text("Cancel", size=13),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: on_edit_cancel() if on_edit_cancel else None,
        )
        editor = ft.Column([edit_field,
                            ft.Row([cancel_btn, save_btn], spacing=8,
                                   alignment=ft.MainAxisAlignment.END)],
                           spacing=10)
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

    body = _message_body(msg, dark, streaming=streaming)

    chips: list[ft.Control] = []
    if not is_user and msg.model and not streaming:
        chips.append(ft.Container(
            content=ft.Text(msg.model, size=10, color=ft.Colors.ON_SECONDARY_CONTAINER,
                            weight=ft.FontWeight.W_500),
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
            bgcolor=ft.Colors.with_opacity(0.12, CYAN if dark else CYAN_DARK),
            border_radius=8,
        ))
    if msg.edited:
        chips.append(ft.Container(
            content=ft.Text("edited", size=10, color=ft.Colors.ON_SURFACE_VARIANT),
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
            bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.OUTLINE),
            border_radius=8,
        ))
    if msg.queued:
        # queued user message: waiting for the current reply to finish
        chips.append(ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.HOURGLASS_TOP, size=10, color=ft.Colors.ON_SECONDARY_CONTAINER),
                ft.Text("queued", size=10, color=ft.Colors.ON_SECONDARY_CONTAINER,
                        weight=ft.FontWeight.W_500),
            ], spacing=4),
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
            bgcolor=ft.Colors.with_opacity(0.12, CYAN if dark else CYAN_DARK),
            border_radius=8,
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
    menu_items.append(_act(ft.Icons.DELETE_OUTLINE,
                           "Delete", on_delete or (lambda m: None)))

    actions_menu = ft.PopupMenuButton(
        icon=ft.Icons.MORE_VERT, icon_size=16,
        icon_color=ft.Colors.ON_SURFACE_VARIANT,
        items=menu_items,
    )

    # meta row as a WRAPPING Row: at phone-portrait widths a plain Row with
    # timestamp + model chip + edited chip + menu would overflow the bubble
    # (Flutter paints a striped overflow banner). Wrap flows the chips onto
    # extra lines instead. `_fmt_ts(...) or _SKIP` keeps falsy values out of
    # the controls list (a bare "" in a Row is a latent layout error).
    _SKIP = ft.Container()
    meta_row = ft.Row(
        controls=[_fmt_ts(msg.ts) and ft.Container(
            content=ft.Text(_fmt_ts(msg.ts), size=10, color=ft.Colors.ON_SURFACE_VARIANT),
            padding=ft.Padding.symmetric(horizontal=6, vertical=3),
        ) or _SKIP] + chips + [actions_menu],
        spacing=6, run_spacing=4, wrap=True,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    bubble = ft.Container(
        content=ft.Column([body, meta_row], spacing=6),
        padding=ft.Padding.all(12),
        bgcolor=(err_color or (ft.Colors.with_opacity(0.14, ACCENT) if is_user
                               else ft.Colors.SURFACE_CONTAINER if dark
                               else ft.Colors.SURFACE_CONTAINER_LOW)),
        border_radius=ft.BorderRadius.all(R_BUBBLE),
        # failed sends get a visible error outline, normal bubbles a hairline
        border=(ft.Border.all(1.25, ft.Colors.ERROR) if msg.error
                else ft.Border.all(1, ft.Colors.with_opacity(0.07, ft.Colors.OUTLINE))),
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
            return ft.Row(
                controls=[
                    ft.Container(expand=3, alignment=ft.Alignment(1, -1),
                                 content=bubble),
                    ft.Container(expand=1),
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

        self.composer = ft.TextField(
            hint_text="Message TakGroq…",
            multiline=True, min_lines=1, max_lines=5,
            border_radius=24, filled=True, shift_enter=True,
            content_padding=ft.Padding.symmetric(horizontal=16, vertical=12),
            on_submit=lambda e: asyncio.ensure_future(self.send()),
            on_change=lambda e: self._sync_send_state(),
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
        self.rebuild()

    def _sync_send_state(self) -> None:
        """Dim the send button while the composer is empty (affordance, not
        a hard block — the send() path also guards against empty text)."""
        try:
            has_text = bool((self.composer.value or "").strip())
            enabled_now = not self.send_btn.disabled
            if has_text != enabled_now:
                # flet 1.1.4 uses `disabled` (not `enabled`)
                self.send_btn.disabled = not has_text
                self.send_btn.bgcolor = ((ACCENT if self.dark else ACCENT_DARK) if has_text
                                         else ft.Colors.with_opacity(0.30, ft.Colors.OUTLINE))
                self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _on_scroll(self, e) -> None:
        """Show the jump-to-bottom pill when the user is away from the bottom."""
        try:
            offset = float(getattr(e, "offset", 0) or 0)
            max_off = float(getattr(e, "max_scroll_extent", 0) or 0)
            at_bottom = max_off <= 0 or offset >= max_off - 400
            if self.jump_btn.visible == at_bottom:
                self.jump_btn.visible = not at_bottom
                self.page.update()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ rendering
    def rebuild(self) -> None:
        self.msgs_view.controls = [
            self._render_msg(m) for m in self.chat.messages
        ]
        if not self.chat.messages:
            self.msgs_view.controls = [self._empty_state()]

    def _render_msg(self, m: Msg) -> ft.Control:
        is_editing = (self.editing_msg is not None and m is self.editing_msg)
        return message_bubble(
            m, self.app.dark,
            streaming=self.streaming and m is self.chat.messages[-1],
            on_edit=self.edit_msg, on_copy=self.copy_msg,
            on_retry=self.retry_msg, on_delete=self.delete_msg,
            editing=is_editing,
            on_edit_save=self._save_edit if is_editing else None,
            on_edit_cancel=self._cancel_edit if is_editing else None,
            edit_value=self.edit_draft if is_editing else "",
            on_edit_change=(lambda v: self._set_draft(v)) if is_editing else None,
        )

    def _set_draft(self, v: str) -> None:
        self.edit_draft = v

    def _empty_state(self) -> ft.Control:
        pers = personalization_summary(self.prefs)
        sugg = ft.Row(
            controls=[
                ft.Container(
                    content=ft.Text("Explain something", size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    bgcolor=ft.Colors.SURFACE_CONTAINER if self.dark else ft.Colors.SURFACE_CONTAINER,
                    border_radius=20, ink=True,
                    on_click=lambda e: self._suggest("Explain "),
                ),
                ft.Container(
                    content=ft.Text("Write code", size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=20, ink=True,
                    on_click=lambda e: self._suggest("Write code that "),
                ),
                ft.Container(
                    content=ft.Text("Summarize a topic", size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=20, ink=True,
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
                ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, size=56, color=ft.Colors.OUTLINE),
                ft.Text("Ask me anything", size=20, weight=ft.FontWeight.W_600),
                ft.Text("Powered by Groq's fastest models.", size=13,
                        color=ft.Colors.ON_SURFACE_VARIANT),
                *([ft.Container(
                    content=ft.Text(pers, size=12, color=CYAN if self.dark else CYAN_DARK),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=4),
                    bgcolor=ft.Colors.with_opacity(0.10, CYAN if self.dark else CYAN_DARK),
                    border_radius=20)] if pers else []),
                ft.Container(height=8),
                sugg,
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=6, tight=True),
        )

    def _suggest(self, prefix: str) -> None:
        self.composer.value = prefix
        self.page.update()
        try:
            self.composer.focus()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ send/stream
    async def send(self) -> None:
        text = (self.composer.value or "").strip()[:MAX_INPUT_CHARS]
        if not text:
            return
        if not self.prefs.api_key:
            await self.app.show_key_dialog()
            return

        # ---- queue while a reply is streaming: the message persists to disk
        # immediately (queued=True), gets sent when the current stream ends,
        # and survives an app close/reopen.
        if self.streaming:
            q_msg = Msg(role="user", content=text, queued=True)
            self.chat.messages.append(q_msg)
            if not self.chat.title:
                self.chat.title = text[:48]
            self.store.save_chat(self.chat)
            self.composer.value = ""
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
        history = [{"role": m.role, "content": m.content}
                   for m in self.chat.messages
                   if m is not ai_msg and not m.error and not m.queued]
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
            async for delta in groq_stream_chat(
                api_key=prefs.api_key,
                model=model,
                messages=api_messages,
                base_url=prefs.base_url or GROQ_BASE,
                max_tokens=prefs.max_tokens, temperature=prefs.temperature,
                stop=self.stop_event,
                usage_callback=_on_usage,
            ):
                buf += delta
                ai_msg.content = buf
                self._paint_streaming(ai_msg)
        except GroqError as ex:
            if ex.kind == "aborted":
                aborted = True
            else:
                ai_msg.error = True
                ai_msg.content = f"⚠️ {ex.message}"
        except Exception as ex:  # noqa: BLE001
            ai_msg.error = True
            ai_msg.content = f"⚠️ {ex}"
        finally:
            if aborted:
                ai_msg.content = (buf + "\n\n*(stopped)*").strip()
            elif not buf:
                if not ai_msg.error:
                    ai_msg.content = "(empty reply)"
            self._set_busy(False)
            self.stop_event = None
            self.store.save_chat(self.chat)
            self.rebuild()
            self.app.refresh_chat_list()
            self.page.update()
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
        self.page.update()

    def _set_busy(self, busy: bool) -> None:
        self.streaming = busy
        # composer STAYS enabled while streaming — typing sends the message
        # to the persistent queue instead of being blocked
        self.send_btn.visible = not busy
        self.stop_btn.visible = busy

    def stop(self) -> None:
        if self.stop_event:
            self.stop_event.set()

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
    try:
        wd = time.strftime("%A", time.localtime(sch.at))
    except Exception:  # noqa: BLE001
        wd = ""
    base = "Weekly" if sch.interval == 1 else f"Every {sch.interval} weeks"
    return f"{base} ({wd})" if wd else base


def build_schedules_page(app: "TakApp") -> ft.Control:
    """All scheduled messages with enable toggle, Run now and Delete."""
    page = app.page
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK
    schedules = app.store.load_schedules()
    chats = {c.id: c for c in app.store.list_chats()}

    def _toggle(sch: Schedule, sw: ft.Switch):
        sch.enabled = bool(sw.value)
        app.store.upsert_schedule(sch)
        app.rebuild_current_view()

    def _delete(sch: Schedule):
        app.store.delete_schedule(sch.id)
        app.rebuild_current_view()

    def _run(sch: Schedule):
        async def _go():
            await app.scheduler.run_now(sch)
            toast(page, "Scheduled message sent")
            app.rebuild_current_view()
        asyncio.ensure_future(_go())

    def _card(sch: Schedule) -> ft.Container:
        chat = chats.get(sch.chat_id)
        chat_title = chat.title if chat is not None else "(deleted chat)"
        overdue = (not sch.done) and sch.next_run() <= time.time()
        status_color = (ft.Colors.ERROR if overdue else
                        ft.Colors.ON_SURFACE_VARIANT if sch.enabled else
                        ft.Colors.OUTLINE)
        status_text = ("sent ✓" if sch.done else
                       ("overdue — will send now" if overdue else
                        ("paused" if not sch.enabled else
                         fmt_next_run(sch.next_run()))))
        return ft.Container(
            padding=ft.Padding.all(14),
            bgcolor=(ft.Colors.SURFACE_CONTAINER if dark
                     else ft.Colors.SURFACE_CONTAINER_LOW),
            border_radius=R_CARD,
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.Icons.SCHEDULE_SEND if not sch.done
                            else ft.Icons.CHECK_CIRCLE,
                            size=18, color=accent),
                    ft.Column([
                        ft.Text(fmt_when_label(sch), size=13,
                                weight=ft.FontWeight.W_700),
                        ft.Text(chat_title, size=11,
                               color=ft.Colors.ON_SURFACE_VARIANT),
                    ], spacing=1, expand=True),
                    ft.Switch(value=sch.enabled and not sch.done,
                              on_change=lambda e, s=sch: _toggle(s, e.control)),
                ], spacing=10),
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                    bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.OUTLINE),
                    border_radius=8,
                    content=ft.Text(sch.message[:MAX_INPUT_CHARS],
                                    size=12, max_lines=2,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                ),
                ft.Row([
                    ft.Text(status_text, size=11, color=status_color),
                    ft.Container(expand=True),
                    *([] if sch.done else [
                        ft.TextButton(content=ft.Text("Run now", size=12),
                                      on_click=lambda e, s=sch: _run(s)),
                    ]),
                    ft.TextButton(content=ft.Text("Delete", size=12),
                                  on_click=lambda e, s=sch: _delete(s)),
                ], spacing=0),
            ], spacing=8),
        )

    cards = [_card(s) for s in schedules]
    if not cards:
        cards = [ft.Container(
            padding=ft.Padding.symmetric(vertical=40, horizontal=20),
            alignment=ft.Alignment.CENTER,
            content=ft.Column([
                ft.Icon(ft.Icons.SCHEDULE_SEND, size=52, color=ft.Colors.OUTLINE),
                ft.Text("No scheduled messages", size=18,
                        weight=ft.FontWeight.W_600),
                ft.Text("Open a chat → ⋮ → Schedule message…, or send a message "
                        "while the AI is replying to queue it.",
                        size=13, color=ft.Colors.ON_SURFACE_VARIANT,
                        text_align=ft.TextAlign.CENTER),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER,
               spacing=6, tight=True),
        )]

    appbar = ft.AppBar(
        title=ft.Text("Scheduled messages", weight=ft.FontWeight.W_700, size=20),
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
            ft.ListView(cards + [ft.Container(height=16)], expand=True,
                        padding=ft.Padding.symmetric(horizontal=16, vertical=10),
                        spacing=10),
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
    grouped into user-created folders/projects via the filter chips row."""
    page = app.page
    dark = app.dark
    folders = app.store.load_folders()
    cur_folder = getattr(app, "current_folder", "")

    async def _new_chat():
        chat = Chat(id=uuid.uuid4().hex, title="", created=time.time(), updated=time.time(),
                    folder_id=cur_folder)
        app.store.save_chat(chat)
        await app.open_chat(chat)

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
            content=ft.Text(f"{n} chat(s) in this folder.", size=13,
                            color=ft.Colors.ON_SURFACE_VARIANT),
            actions=[
                ft.TextButton(content=ft.Text("Delete"), on_click=lambda e: _delete()),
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
            padding=ft.Padding.symmetric(horizontal=12, vertical=7),
            bgcolor=bg,
            border=ft.Border.all(1, ACCENT if selected else
                                 ft.Colors.with_opacity(0.10, ft.Colors.OUTLINE)),
            border_radius=18, ink=True,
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
        leading = ft.Icon(
            (ft.Icons.PUSH_PIN if c.pinned else ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED),
            size=20,
            color=ACCENT if (c.pinned and dark) else (ACCENT_DARK if c.pinned else ft.Colors.ON_SURFACE_VARIANT),
        )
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

            def _del():
                confirm_dialog(page, "Delete chat?",
                              f"\"{c.title or 'New chat'}\" and its whole history will be deleted.",
                              on_yes=lambda: _do_delete(c))

            def _do_delete(cc: "Chat"):
                app.store.delete_chat(cc.id)
                app.rebuild_current_view()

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
                items=[
                    ft.PopupMenuItem(icon=ft.Icons.PUSH_PIN, content=ft.Text("Pin / Unpin"),
                                     on_click=lambda e: asyncio.ensure_future(_pin())),
                    ft.PopupMenuItem(icon=ft.Icons.EDIT, content=ft.Text("Rename"),
                                     on_click=lambda e: asyncio.ensure_future(_rename())),
                    *move_items,
                    ft.PopupMenuItem(icon=ft.Icons.CONTENT_COPY, content=ft.Text("Export (Markdown)"),
                                     on_click=lambda e: asyncio.ensure_future(_export())),
                    ft.PopupMenuItem(icon=ft.Icons.DELETE_OUTLINE, content=ft.Text("Delete"),
                                     on_click=lambda e: _del()),
                ],
            )

        tile = ft.Container(
            content=ft.Row([
                leading,
                # horizontal expand inside a Row is fine (Rows give children
                # bounded width); it's VERTICAL expand inside a ListView that
                # breaks layout.
                ft.Container(expand=True, content=ft.Column([
                    ft.Row([
                        ft.Text(c.title or "New chat", size=15, weight=ft.FontWeight.W_500,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        *([ft.Container(
                            content=ft.Row([
                                ft.Icon(ft.Icons.FOLDER, size=10,
                                        color=CYAN if dark else CYAN_DARK),
                                ft.Text(folder_name, size=10,
                                        color=CYAN if dark else CYAN_DARK),
                            ], spacing=3),
                            padding=ft.Padding.symmetric(horizontal=7, vertical=2),
                            bgcolor=ft.Colors.with_opacity(0.10, CYAN if dark else CYAN_DARK),
                            border_radius=10)] if folder_name else []),
                    ], spacing=6),
                    ft.Text(preview or "No messages yet", size=12,
                            color=ft.Colors.ON_SURFACE_VARIANT if preview
                            else ft.Colors.with_opacity(0.5, ft.Colors.ON_SURFACE_VARIANT),
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ], spacing=2, tight=True)),
                _menu(),
            ], spacing=4),
            padding=ft.Padding.symmetric(vertical=6, horizontal=10),
            bgcolor=ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW,
            border_radius=R_CARD, ink=True,
            on_click=lambda e, cc=c: asyncio.ensure_future(app.open_chat_by_id(cc.id)),
        )
        return tile

    chats = app.store.list_chats(cur_folder)
    list_ctrl = ft.ListView(spacing=8, padding=ft.Padding.symmetric(vertical=12, horizontal=16), expand=True)
    if chats:
        list_ctrl.controls = [_tile(c) for c in chats]
    else:
        folder_name = app.store.chat_folder_name(cur_folder)
        empty_title = f"\"{folder_name}\" is empty" if folder_name else "No chats yet"
        empty_hint = ("Move chats here with ⋮ → Move to folder, or start a new one."
                      if folder_name else "Start one — it stays on your phone.")
        list_ctrl.controls = [ft.Container(
            # NO expand=True — inside a ListView (unbounded height); expand
            # breaks Flutter layout (gray squares). Fixed height + padding.
            alignment=ft.Alignment.CENTER,
            padding=ft.Padding.only(top=100),
            content=ft.Column([
                ft.Icon(ft.Icons.FOLDER_OPEN if folder_name else ft.Icons.HISTORY,
                        size=52, color=ft.Colors.OUTLINE),
                ft.Text(empty_title, size=18, weight=ft.FontWeight.W_600),
                ft.Text(empty_hint, size=13,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=6, tight=True),
        )]

    appbar = ft.AppBar(
        title=ft.Text(APP_NAME, weight=ft.FontWeight.W_700, size=20),
        bgcolor=ft.Colors.SURFACE,
        actions=[
            ft.IconButton(icon=ft.Icons.SCHEDULE_SEND, tooltip="Scheduled messages",
                          on_click=lambda e: app.open_schedules()),
            ft.IconButton(icon=ft.Icons.CREATE_NEW_FOLDER, tooltip="New folder",
                          on_click=lambda e: _new_folder()),
            ft.IconButton(icon=ft.Icons.SETTINGS, tooltip="Settings",
                          on_click=lambda e: app.open_settings()),
        ],
    )
    # chats-page toolbar: never overflow at portrait width; title truncates.
    _title_txt = appbar.title
    if isinstance(_title_txt, ft.Text):
        _title_txt.max_lines = 1
        _title_txt.overflow = ft.TextOverflow.ELLIPSIS

    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            appbar,
            # folder filter chips (scroll if narrow)
            ft.Container(
                padding=ft.Padding.symmetric(vertical=6, horizontal=12),
                content=chips_row,
            ),
            list_ctrl,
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



import asyncio
import time
import uuid
from typing import Optional

import flet as ft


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
    status = ft.Text("", size=13)
    ring = ft.ProgressRing(width=22, height=22, visible=False)

    async def _check():
        key = (key_field.value or "").strip()
        status.color = ft.Colors.ERROR
        if not key.lower().startswith("gsk_"):
            status.value = "Groq keys start with gsk_ — check for typos."
            page.update()
            return
        ring.visible = True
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
            status.value = ex.message
            page.update()

    accent = ACCENT if dark else ACCENT_DARK
    return ft.SafeArea(
        expand=True,
        content=ft.Container(
            expand=True, alignment=ft.Alignment.CENTER,
            padding=ft.Padding.all(24),
            content=ft.Column([
                ft.Container(height=24),
                ft.Icon(ft.Icons.AUTO_AWESOME, size=64, color=accent),
                ft.Text(APP_NAME, size=34, weight=ft.FontWeight.W_700),
                ft.Text("Chat with the fastest AI models — on your phone, with your own Groq key.",
                        size=15, color=ft.Colors.ON_SURFACE_VARIANT, text_align=ft.TextAlign.CENTER),
                ft.Container(height=18),
                ft.Container(
                    content=ft.Column([
                        key_field,
                        ft.Row([
                            ft.Text("No key yet?", size=13, color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.TextButton(content=ft.Text("Get one free at console.groq.com"),
                                          on_click=lambda e: asyncio.ensure_future(
                                              open_url(page, "https://console.groq.com/keys"))),
                        ], spacing=4, wrap=True,
                           alignment=ft.MainAxisAlignment.CENTER, run_spacing=2),
                        status,
                    ], spacing=10),
                    padding=ft.Padding.all(16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_CARD,
                ),
                ft.Container(height=8),
                ft.Row([ring,
                        ft.FilledButton(
                            content=ft.Text("Start chatting", weight=ft.FontWeight.W_600),
                            icon=ft.Icons.ROCKET_LAUNCH,
                            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                            on_click=lambda e: asyncio.ensure_future(_check()))],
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
            content=ft.Column(list(controls), spacing=10),
            padding=ft.Padding.all(16),
            bgcolor=ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW,
            border_radius=R_CARD,
        )

    def section(title: str, *controls) -> ft.Column:
        return ft.Column([
            ft.Text(title.upper(), size=12, weight=ft.FontWeight.W_700, color=accent),
            *controls,
        ], spacing=8)

    # ---- API key
    key_status = ft.Text(
        ("Key set — ends …" + prefs.api_key[-6:]) if prefs.api_key else "No key set",
        size=13, color=ft.Colors.ON_SURFACE_VARIANT)
    change_key = ft.OutlinedButton(
        content=ft.Text("Change API key"), icon=ft.Icons.KEY,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
        on_click=lambda e: asyncio.ensure_future(app.show_key_dialog()),
    )

    # ---- model
    model_dd = ft.Dropdown(
        label="Model", value=prefs.model, filled=True,
        border_radius=R_FIELD, expand=True,
        # long model+description labels must not force the dropdown wider
        # than a phone screen (portrait overflow); the button wraps below.
        options=[ft.DropdownOption(key=m, text=(m + "  —  " + d) if d else m)
                 for m, d in app.models_cache],
        on_select=lambda e: _on_model(e),
    )

    def _on_model(e):
        prefs.model = e.control.value or prefs.model
        app.store.save_prefs()
        toast(page, f"Model: {prefs.model}")

    refresh_btn = ft.IconButton(
        icon=ft.Icons.REFRESH, tooltip="Refresh model list", icon_color=accent,
        on_click=lambda e: asyncio.ensure_future(app.refresh_models()),
    )

    # ---- generation
    temp_val = ft.Text(f"{prefs.temperature:.1f}", size=13, color=ft.Colors.ON_SURFACE_VARIANT)
    temp_slider = ft.Slider(min=0, max=2, divisions=20, value=prefs.temperature,
                            active_color=accent, label="{value}",
                            on_change=lambda e: _on_temp(e))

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

    # ---- Myket card (official Myket intents)
    def myket_row(icon, label, subtitle, intent_uri, web_url):
        return ft.ListTile(
            leading=ft.Icon(icon, color=CYAN if dark else CYAN_DARK, size=20),
            title=ft.Text(label, size=14),
            subtitle=ft.Text(subtitle, size=11, color=ft.Colors.ON_SURFACE_VARIANT) if subtitle else None,
            on_click=lambda e: asyncio.ensure_future(myket_intent(page, intent_uri, web_url)),
        )

    myket_card = ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Icon(ft.Icons.STOREFRONT, size=18, color=CYAN if dark else CYAN_DARK),
                ft.Text("Myket", size=13, weight=ft.FontWeight.W_700),
                ft.Container(expand=True),
                ft.Text("official store", size=11, color=ft.Colors.ON_SURFACE_VARIANT),
            ]),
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
        ft.Row([
            ft.Icon(ft.Icons.INFO_OUTLINE, size=18, color=accent),
            ft.Text("About", size=13, weight=ft.FontWeight.W_700),
            ft.Container(expand=True),
            ft.Text(f"v{APP_VERSION}", size=11, color=ft.Colors.ON_SURFACE_VARIANT),
        ]),
        ft.Text("TakGroq chats with Groq's ultra-fast AI models from your phone. "
                "Your API key and chats stay on this device; messages go directly "
                "to api.groq.com and nowhere else.", size=13,
                color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Row([
            ft.TextButton(content=ft.Text("Groq console"),
                          on_click=lambda e: asyncio.ensure_future(open_url(page, "https://console.groq.com/keys"))),
            ft.TextButton(content=ft.Text("Myket page"),
                          on_click=lambda e: asyncio.ensure_future(open_url(page, MYKET_WEB_APP))),
        ], spacing=0),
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
        return ft.Column([
            ft.Row([
                ft.Text(label, size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                ft.Container(expand=True),
                ft.Text(right, size=12, weight=ft.FontWeight.W_600),
            ], spacing=4),
            ft.ProgressBar(value=pct, height=6, color=color,
                           bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.OUTLINE)),
            ft.Text(f"resets in {_fmt_reset(reset)}" if reset else "—",
                    size=10, color=ft.Colors.ON_SURFACE_VARIANT),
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
                ft.Icon(ft.Icons.SPEED, size=18, color=accent),
                ft.Text(f"Current model: {cur}", size=13, weight=ft.FontWeight.W_700),
                ft.Container(expand=True),
                ft.Text("approximate", size=10, color=ft.Colors.ON_SURFACE_VARIANT),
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
                section("API", card(ft.Row([key_status, ft.Container(expand=True), change_key]),
                                   ft.Row([model_dd, refresh_btn], spacing=8))),
                section("Generation", card(
                    ft.Row([ft.Text("Temperature", size=14), ft.Container(expand=True), temp_val]),
                    temp_slider, max_tok)),
                section("System prompt", card(sys_field, ft.Row([reset_sys]))),
                section("Theme", card(theme_seg)),
                section("Personalization", card(
                    nick,
                    ft.Row([ft.Text("Enable personalization", size=14, expand=True), pers_switch]),
                    ft.Divider(),
                    *[about_field(k, l, h) for k, l, h in ABOUT_FIELDS],
                    ft.Divider(),
                    tone_dd, length_dd, formal_dd, lang_dd,
                )),
                section("Myket", myket_card),
                section("Usage & limits", usage_card),
                section("About", about_card),
                ft.Container(height=24),
            ], spacing=10, padding=ft.Padding.symmetric(vertical=14, horizontal=16), expand=True),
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
        self.view: str = "onboarding"      # onboarding | chats | chat | settings
        self.current_folder: str = ""      # "" = All chats (folder filter)
        self.current_chat_id: Optional[str] = None
        self.chat_screen: Optional[ChatScreen] = None
        self._key_dialog_open = False
        self.scheduler = Scheduler(self)

        page.title = f"{APP_NAME} {APP_VERSION}"
        self.apply_theme()

    # ------------------------------------------------------------ theme
    @property
    def dark(self) -> bool:
        mode = self.prefs.theme_mode
        if mode == "system":
            return self.page.platform_brightness != ft.Brightness.DARK
        return mode != "light"

    def apply_theme(self) -> None:
        self.page.theme = ft.Theme(color_scheme=TAK_DARK if self.dark else TAK_LIGHT)
        self.page.theme_mode = (ft.ThemeMode.DARK if self.dark else ft.ThemeMode.LIGHT)
        # re-render open chat too: bubbles embed theme-aware code-block styles
        if self.chat_screen is not None and not self.streaming:
            self.chat_screen.dark = self.dark

    # ------------------------------------------------------------ navigation
    async def enter_app(self) -> None:
        """After onboarding: fetch models in background, show chat list."""
        self.view = "chats"
        asyncio.ensure_future(self.refresh_models(silent=True))
        self.scheduler.start()
        self._render()

    def open_settings(self) -> None:
        self.view = "settings"
        self._render()

    def open_schedules(self) -> None:
        self.view = "schedules"
        self._render()

    # ------------------------------------------------------------ schedule dialog
    async def show_schedule_dialog(self, chat: Optional[Chat] = None,
                                   preset_text: str = "") -> None:
        """Create a scheduled message: one-time or recurring, for a chat."""
        page = self.page
        dark = self.dark
        accent = ACCENT if dark else ACCENT_DARK
        # target chat: the one the dialog was opened from, or a picker
        all_chats = self.store.list_chats()
        if chat is None:
            chat = (self.chat_screen.chat if self.chat_screen is not None
                    else (all_chats[0] if all_chats else None))
        if chat is None:
            toast(page, "Create a chat first", error=True)
            return

        msg_field = ft.TextField(
            label="Message", value=preset_text, multiline=True, min_lines=1,
            max_lines=2, border_radius=10,
            hint_text="What should be sent automatically?")

        # ---- one-time pickers: date + time (local time)
        now_lt = time.localtime()
        date_field = ft.TextField(
            label="Date", value=time.strftime("%Y-%m-%d", now_lt),
            hint_text="YYYY-MM-DD", border_radius=10, expand=1)
        time_field = ft.TextField(
            label="Time", value=time.strftime("%H:%M", now_lt),
            hint_text="HH:MM (24h)", border_radius=10, expand=1)

        kind_seg = ft.SegmentedButton(
            selected=["once"],
            segments=[
                ft.Segment(value="once", label=ft.Text("One time")),
                ft.Segment(value="daily", label=ft.Text("Daily")),
                ft.Segment(value="weekly", label=ft.Text("Weekly")),
            ],
            allow_multiple_selection=False, allow_empty_selection=False,
            on_change=lambda e: _sync_kind(),
        )

        interval_field = ft.TextField(
            label="Every N days", value="1", border_radius=10,
            keyboard_type=ft.KeyboardType.NUMBER)

        chat_dd = ft.Dropdown(
            label="Chat", value=chat.id, border_radius=10,
            options=[ft.dropdown.Option(key=c.id, text=c.title[:40])
                     for c in all_chats[:30]])

        info = ft.Text("", size=11, color=ft.Colors.ON_SURFACE_VARIANT)

        def _sync_kind():
            kind = next(iter(kind_seg.selected))
            date_field.visible = time_field.visible = (kind == "once")
            interval_field.visible = (kind == "daily")
            if kind == "weekly":
                interval_field.label = "Every N weeks"
                interval_field.visible = True
            elif kind == "daily":
                interval_field.label = "Every N days"
            _update_info()
            page.update()

        def _parse_at() -> Optional[float]:
            """once: date+time -> epoch. daily/weekly: keep today's clock
            time as the anchor (daily) or this week's day+time (weekly)."""
            kind = next(iter(kind_seg.selected))
            try:
                hh, mm = [int(x) for x in (time_field.value or "").strip().split(":")]
                if not (0 <= hh < 24 and 0 <= mm < 60):
                    return None
                base = time.localtime()
                anchor = time.mktime((base.tm_year, base.tm_mon, base.tm_mday,
                                      hh, mm, 0, 0, 0, -1))
                if kind == "once":
                    y, mo, d = [int(x) for x in (date_field.value or "").strip().split("-")]
                    return time.mktime((y, mo, d, hh, mm, 0, 0, 0, -1))
                if kind == "weekly":
                    # anchor is today; the weekly step lands on the same weekday
                    return anchor
                return anchor
            except (ValueError, OverflowError):
                return None

        def _update_info():
            at = _parse_at()
            if at is None:
                info.value = "Enter a valid time (HH:MM) and date."
            else:
                info.value = f"First send: {time.strftime('%a %d %b %H:%M', time.localtime(at))}"
            # only repaint once the dialog is on the page (the initial call
            # happens while building, before show_dialog)
            try:
                if info.page:
                    info.update()
                else:
                    page.update()
            except Exception:  # noqa: BLE001
                pass

        msg_field.on_change = lambda e: None
        time_field.on_change = lambda e: _update_info()
        date_field.on_change = lambda e: _update_info()

        def _close():
            page.close_dialog()

        def _save():
            text = (msg_field.value or "").strip()[:MAX_INPUT_CHARS]
            if not text:
                toast(page, "Message is empty", error=True)
                return
            kind = next(iter(kind_seg.selected))
            at = _parse_at()
            if at is None:
                toast(page, "Enter a valid time (HH:MM) and date", error=True)
                return
            try:
                interval = max(1, int((interval_field.value or "1").strip() or "1"))
            except ValueError:
                interval = 1
            if kind == "once" and at <= time.time() + 5:
                toast(page, "Pick a time in the future", error=True)
                return
            sch = Schedule(
                id=uuid.uuid4().hex,
                chat_id=(chat_dd.value or chat.id),
                message=text, kind=kind, at=at, interval=interval)
            self.store.upsert_schedule(sch)
            self.scheduler.start()      # in case it isn't ticking yet
            toast(page, "Scheduled ✓ " + fmt_next_run(sch.next_run()))
            self.rebuild_current_view()
            _close()

        dlg = ft.AlertDialog(
            title=ft.Text("Schedule message", weight=ft.FontWeight.W_700),
            content=ft.Column([
                chat_dd, msg_field, kind_seg,
                ft.Row([date_field, time_field], spacing=8),
                interval_field, info,
            ], spacing=10, tight=True, scroll=ft.ScrollMode.AUTO),
            actions=[
                ft.TextButton(content=ft.Text("Cancel"), on_click=lambda e: _close()),
                ft.FilledButton(content=ft.Text("Schedule"),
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
        self.chat_screen = ChatScreen(self, chat)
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
        if not self.prefs.api_key:
            return
        try:
            models = await groq_list_models(self.prefs.api_key, self.prefs.base_url)
            self.set_models(models)
            if not silent:
                toast(self.page, f"{len(models)} models available")
        except GroqError as ex:
            if not silent:
                toast(self.page, ex.message, error=True)

    # ------------------------------------------------------------ dialogs
    async def show_key_dialog(self) -> None:
        if self._key_dialog_open:
            return
        self._key_dialog_open = True
        page = self.page
        prefs = self.prefs
        tf = ft.TextField(label="Groq API key", value=prefs.api_key, password=True,
                          can_reveal_password=True, border_radius=R_FIELD, filled=True,
                          autofocus=True, hint_text="gsk_…",
                          on_submit=lambda e: asyncio.ensure_future(_save()))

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
            content=ft.Container(content=tf, expand=True),
            actions=[
                ft.TextButton(content=ft.Text("Cancel"), on_click=_cancel),
                ft.FilledButton(content=ft.Text("Save"), on_click=lambda e: asyncio.ensure_future(_save())),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
            on_dismiss=_cancel,
        )
        page.show_dialog(dlg)

    # ------------------------------------------------------------ render
    def _render(self) -> None:
        prefs = self.prefs
        if not prefs.onboarded or not prefs.api_key:
            self.page.clean() if hasattr(self.page, "clean") else None
            self.page.controls = []
            self.page.add(build_onboarding(self))
            self.page.update()
            return
        self.page.controls = []
        if self.view == "settings":
            self.page.add(build_settings_page(self))
        elif self.view == "schedules":
            self.page.add(build_schedules_page(self))
        elif self.view == "chat" and self.chat_screen is not None:
            cs = self.chat_screen
            # queue banner: visible only when messages are waiting
            nq = cs._queued_count()
            queue_banner = ft.Container(
                visible=bool(nq),
                padding=ft.Padding.symmetric(vertical=4, horizontal=12),
                bgcolor=ft.Colors.with_opacity(0.10, CYAN if self.dark else CYAN_DARK),
                content=ft.Row([
                    ft.Icon(ft.Icons.HOURGLASS_TOP, size=14,
                            color=CYAN if self.dark else CYAN_DARK),
                    ft.Text(f"{nq} message{'s' if nq != 1 else ''} queued — sent when the current reply ends",
                            size=12, color=ft.Colors.ON_SURFACE_VARIANT, expand=True),
                    ft.TextButton(content=ft.Text("Clear", size=12),
                                  tooltip="Remove queued messages",
                                  on_click=lambda e: cs._clear_queue()),
                ], spacing=6),
            )
            self.page.add(ft.SafeArea(
                expand=True,
                # NO Stack: flet-web's raster skipped the whole Stack content
                # at portrait widths (message list painted empty while the
                # DOM semantics kept correct rects). Plain Column paints
                # reliably; the jump button sits inside the composer row.
                content=ft.Column([
                    self._chat_appbar(),
                    queue_banner,
                    cs.msgs_view,
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=6, horizontal=10),
                        bgcolor=ft.Colors.SURFACE_CONTAINER_LOW if self.dark else ft.Colors.SURFACE_CONTAINER,
                        border=ft.Border.only(top=ft.BorderSide(1, ft.Colors.with_opacity(0.10, ft.Colors.OUTLINE))),
                        content=ft.Row(
                            [cs.jump_btn, cs.composer,
                             cs.stop_btn if cs.streaming else cs.send_btn],
                            spacing=8),
                    ),
                ], spacing=0, expand=True),
            ))
        else:
            self.page.add(build_chats_page(self))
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
                items=[
                    ft.PopupMenuItem(icon=ft.Icons.TUNE, content=ft.Text("Chat system prompt"),
                                     on_click=lambda e: asyncio.ensure_future(_sys_prompt())),
                    ft.PopupMenuItem(icon=ft.Icons.CONTENT_COPY, content=ft.Text("Export chat (Markdown)"),
                                     on_click=lambda e: asyncio.ensure_future(_export())),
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
            title=ft.Column([
                ft.Text(chat.title or "New chat", size=17, weight=ft.FontWeight.W_600,
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(cs.prefs.model, size=11, color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=0, tight=True),
            center_title=False,
            bgcolor=ft.Colors.SURFACE,
            actions=[_menu()],
        )


# ============================================================ main
async def app_main(page: ft.Page):
    app = TakApp(page)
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


