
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
APP_VERSION = "1.12.1"
APP_PACKAGE = "com.takgroq.takgroq"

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

# ------------------------------------------------------------ i18n (v1.12)
# Two UI languages: en (source strings) and fa (Persian). The FIRST run
# shows a language picker before onboarding; Settings → Language changes
# it later. Persian uses the researched common terms from Telegram fa /
# Material fa / Persian AI app UIs (گفت‌وگوی جدید، جست‌وجو، پیام سیستم،
# بازتولید، قالب، زمان‌بندی…), Vazirmatn font, Persian digits and Jalali
# dates, and page.rtl for full right-to-left mirroring.
LANGS = ("en", "fa")

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_FA_MONTHS = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
              "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")
# tm_wday: 0=Mon … 6=Sun
_FA_WEEKDAYS = ("دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه",
                "شنبه", "یکشنبه")

_cur_lang: list = ["en"]


def set_lang(lang: str) -> None:
    _cur_lang[0] = "fa" if str(lang or "").lower().startswith("fa") else "en"


def cur_lang() -> str:
    return _cur_lang[0]


def is_fa() -> bool:
    return _cur_lang[0] == "fa"


def fa_digits(s: str) -> str:
    return str(s).translate(_FA_DIGITS)


def _t(s: str, **fmt) -> str:
    """Translate a UI string (English = source). Named placeholders:
    _t("{n} messages", n=3) → fa «{n} پیام». In fa, digits in the result
    become Persian numerals."""
    out = I18N_FA.get(s, s) if _cur_lang[0] == "fa" else s
    if fmt:
        try:
            out = out.format(**fmt)
        except (KeyError, IndexError, ValueError):
            pass
    if _cur_lang[0] == "fa":
        out = out.translate(_FA_DIGITS)
    return out


def _fa_date(ts: float) -> str:
    """'۱۰ دی' / full '۱۴۰۵/۱۰/۰۲' for old items."""
    lt = time.localtime(ts)
    jy, jm, jd = _g2j(lt.tm_year, lt.tm_mon, lt.tm_mday)
    if jy < 1300:                       # pre-Jalali-range date: keep gregorian
        return time.strftime("%b %d", lt)
    return fa_digits(f"{jd} {_FA_MONTHS[jm - 1]} {jy}")


def _fa_time(ts: float) -> str:
    lt = time.localtime(ts)
    return fa_digits(time.strftime("%H:%M", lt))


def fmt_day_label(ts: float) -> str:
    """Schedule / chat list date label, language aware."""
    if not is_fa():
        return time.strftime("%b %d", time.localtime(ts))
    return _fa_date(ts)


def fmt_when(ts: float) -> str:
    """'Mon 14:05' / '05 Dec 14:05' — language aware."""
    lt = time.localtime(ts)
    now = time.time()
    if is_fa():
        wd = _FA_WEEKDAYS[lt.tm_wday]
        if ts > now - 6 * 86400:
            return f"{wd} {_fa_time(ts)}"
        return f"{_fa_date(ts)} {_fa_time(ts)}"
    if ts > now - 6 * 86400:
        return time.strftime("%a %H:%M", lt)
    return time.strftime("%d %b %H:%M", lt)


I18N_FA: dict = {
    # ---------- onboarding
    "Chat with the fastest AI models — on your phone, with your own Groq key.":
        "با سریع‌ترین مدل‌های هوش مصنوعی گفت‌وگو کنید — روی گوشی خودتان، با کلید شخصی Groq.",
    "Groq's ultra-fast models, streamed live": "مدل‌های فوق‌سریع Groq، با پاسخ زنده",
    "Your own API key — no account needed": "کلید API خودتان — بدون نیاز به حساب کاربری",
    "Chats stay on this phone": "گفت‌وگوها روی همین گوشی می‌مانند",
    "Your Groq API key": "کلید Groq شما",
    "Start chatting": "شروع گفت‌وگو",
    "Checking…": "در حال بررسی…",
    "Checking the key with Groq…": "در حال بررسی کلید با Groq…",
    "Groq keys start with gsk_ — check for typos.":
        "کلیدهای Groq با gsk_ شروع می‌شوند — غلط تایپی را بررسی کنید.",
    "No key yet?": "هنوز کلید ندارید؟",
    "Get one free at console.groq.com": "از console.groq.com رایگان بگیرید",
    "Your key is stored only on this phone and sent directly to api.groq.com.":
        "کلید شما فقط روی همین گوشی ذخیره می‌شود و مستقیم به api.groq.com می‌رود.",
    # ---------- common actions
    "Cancel": "لغو", "Save": "ذخیره", "Delete": "حذف", "Edit": "ویرایش",
    "Rename": "تغییر نام", "Copy": "کپی", "Close": "بستن", "Back": "بازگشت",
    "Next": "بعدی", "Previous": "قبلی", "Send": "ارسال", "Stop": "توقف",
    "Retry": "تلاش دوباره", "Clear": "پاک‌کردن", "Clear all": "پاک‌کردن همه",
    "Select": "انتخاب", "Done": "انجام شد", "OK": "تأیید",
    "Got it": "متوجه شدم", "Not now": "فعلاً نه", "Overwrite": "بازنویسی",
    "Merge": "ادغام", "Import": "وارد کردن", "Export": "خروجی",
    "Validate": "اعتبارسنجی", "Search": "جست‌وجو", "Settings": "تنظیمات",
    "Language": "زبان", "English": "انگلیسی",
    # ---------- chat screen
    "Message": "پیام", "Chat": "گفت‌وگو",
    "Message TakGroq…": "به تک‌گروک پیام بدهید…",
    "Ask me anything": "هر چیزی بپرسید",
    "Explain something": "چیزی را توضیح بدهید",
    "Summarize a topic": "خلاصهٔ یک موضوع",
    "Write code": "کد بنویسید",
    "Find in chat": "یافتن در گفت‌وگو",
    "Close find": "بستن جست‌وجو",
    "Jump to latest": "پرش به آخرین پیام",
    "Copy code": "کپی کد",
    "Copy chat (Markdown)": "کپی گفت‌وگو (مارک‌داون)",
    "Message actions": "کنش‌های پیام",
    "Chat actions": "کنش‌های گفت‌وگو",
    "Chat menu": "منوی گفت‌وگو",
    "Queued messages": "پیام‌های در صف",
    "Queued — tap to remove": "در صف — برای حذف لمس کنید",
    "Draft": "پیش‌نویس",
    "Send this again": "ارسال دوبارهٔ این پیام",
    "Clear messages": "پاک‌کردن پیام‌ها",
    "Clear queued messages": "پاک‌کردن پیام‌های صف",
    "Remove queued messages": "حذف پیام‌های صف",
    "Thinking…": "در حال اندیشیدن…",
    "SEND TO": "ارسال به",
    "Share chat": "اشتراک‌گذاری گفت‌وگو",
    "Switch model": "تغییر مدل",
    "Current model: {cur}": "مدل فعلی: {cur}",
    "Pin to top": "سنجاق به بالا", "Pin / Unpin": "سنجاق / برداشتن سنجاق",
    "Pin": "سنجاق", "Unpin": "برداشتن سنجاق",
    # ---------- chats list
    "All chats": "همهٔ گفت‌وگوها", "New chat": "گفت‌وگوی جدید",
    "New folder": "پوشهٔ جدید", "Search chats": "جست‌وجوی گفت‌وگوها",
    "Search chats…": "جست‌وجوی گفت‌وگوها…",
    "Folder name": "نام پوشه", "Move to folder": "انتقال به پوشه",
    "Remove from folder": "حذف از پوشه",
    "No chats yet — start one with the + button.":
        "هنوز گفت‌وگویی نیست — با دکمهٔ + شروع کنید.",
    "{n} selected": "{n} انتخاب‌شده",
    "{n} chat(s) in this folder.": "{n} گفت‌وگو در این پوشه.",
    "{n} match(es)": "{n} نتیجه",
    "Search: {query}": "جست‌وجو: {query}",
    # ---------- settings sections
    "About": "درباره", "Backup": "پشتیبان", "Generation": "تولید",
    "Install": "نصب", "Limits": "محدودیت‌ها", "Myket": "مایکت",
    "Native widgets": "ویجت‌های بومی", "Personalization": "شخصی‌سازی",
    "Plugin": "افزونه", "Plugins": "افزونه‌ها", "Python source": "کد پایتون",
    "Status": "وضعیت", "System prompt": "پیام سیستم", "Theme": "پوسته",
    "Tools": "ابزارها", "Usage & limits": "مصرف و محدودیت‌ها",
    "Voice": "صدا", "Quick prompt": "پرامپت سریع",
    "Scheduled messages": "پیام‌های زمان‌بندی‌شده", "API": "API",
    "Dark": "تاریک", "Light": "روشن", "System": "سیستم",
    # ---------- settings rows
    "Change API key": "تغییر کلید API",
    "Groq API key": "کلید API گروک",
    "Open Groq console": "باز کردن کنسول Groq",
    "Groq console": "کنسول Groq",
    "Choose a model": "انتخاب مدل",
    "Refresh model list": "تازه‌سازی فهرست مدل‌ها",
    "No models match your search": "مدلی با جست‌وجوی شما مطابقت ندارد",
    "Search models…": "جست‌وجوی مدل‌ها…",
    "Max tokens per reply": "بیشینهٔ توکن هر پاسخ",
    "Temperature": "دما",
    "0 precise · 0.7 balanced · 2.0 creative": "۰ دقیق · ۰٫۷ متعادل · ۲٫۰ خلاق",
    "Leave empty to use the global prompt": "برای استفاده از پیام سراسری خالی بگذارید",
    "Message text size": "اندازهٔ متن پیام",
    "Code line numbers": "شمارهٔ خطوط کد",
    "Show line numbers in code blocks": "نمایش شمارهٔ خط در بلوک‌های کد",
    "Wrap long code lines": "شکستن خطوط بلند کد",
    "AI titles for new chats": "عنوان‌گذاری هوشمند گفت‌وگوهای جدید",
    "Auto-name new chats": "نام‌گذاری خودکار گفت‌وگوهای جدید",
    "Enable personalization": "فعال‌سازی شخصی‌سازی",
    "Use personalization in replies": "به‌کارگیری شخصی‌سازی در پاسخ‌ها",
    "What should TakGroq call you?": "تک‌گروک شما را چه صدا بزند؟",
    "Read replies aloud": "خواندن بلند پاسخ‌ها",
    "Read aloud (Groq TTS — same key)": "خواندن بلند (TTS گروک — همان کلید)",
    "One-time TTS license": "مجوز یک‌بارهٔ TTS",
    "Speed": "سرعت",
    "Version {v}": "نسخه {v}",
    "Powered by Groq's fastest models.": "قدرت‌گرفته از سریع‌ترین مدل‌های Groq.",
    "Key set — ends …{tail}": "کلید ثبت شده — پایان …{tail}",
    "No key set": "کلیدی ثبت نشده",
    "Reset counters": "صفر کردن شمارنده‌ها",
    "Total, all models:": "مجموع، همهٔ مدل‌ها:",
    "No replies yet — send a message to see usage.":
        "هنوز پاسخی نیست — برای دیدن مصرف پیامی بفرستید.",
    "Check for updates": "بررسی به‌روزرسانی",
    "Check for update": "بررسی به‌روزرسانی",
    "Opens Myket's update dialog (Myket 9.8.9+)": "پنجرهٔ به‌روزرسانی مایکت را باز می‌کند (مایکت ۹.۸.۹+)",
    "Rate & review TakGroq": "به تک‌گروک امتیاز دهید",
    "Opens Myket's rating page": "صفحهٔ امتیازدهی مایکت را باز می‌کند",
    "Other apps by this developer": "سایر برنامه‌های این توسعه‌دهنده",
    "Developer page on Myket": "صفحهٔ توسعه‌دهنده در مایکت",
    "Myket page": "صفحهٔ مایکت",
    # ---------- backup
    "Export (Markdown)": "خروجی (مارک‌داون)",
    "Import backup": "وارد کردن پشتیبان",
    # ---------- widgets page
    "Home-screen widgets": "ویجت‌های صفحهٔ اصلی",
    "Long-press your home screen → Widgets → TakGroq.":
        "انگشت خود را روی صفحهٔ اصلی نگه دارید → ویجت‌ها → تک‌گروک.",
    "Refresh widgets": "تازه‌سازی ویجت‌ها",
    "Runs the model without opening the chat": "مدل را بدون باز کردن گفت‌وگو اجرا می‌کند",
    # ---------- schedules
    "New schedule": "زمان‌بندی جدید",
    "Schedule a message": "زمان‌بندی یک پیام",
    "Schedule message…": "زمان‌بندی پیام…",
    "Once": "یک‌بار", "Daily": "روزانه", "Weekly": "هفتگی",
    "Every N days": "هر N روز",
    "Active scheduled messages": "پیام‌های زمان‌بندی‌شدهٔ فعال",
    "All schedules": "همهٔ زمان‌بندی‌ها",
    "Edit schedule": "ویرایش زمان‌بندی",
    "Message to send": "پیام برای ارسال",
    "Send prompts to…": "ارسال پرامپت‌ها به…",
    "What should be sent automatically?": "چه چیزی به‌طور خودکار ارسال شود؟",
    "Tap for full time": "برای زمان کامل لمس کنید",
    "Runs in your local time ({tz})": "بر اساس ساعت محلی شما اجرا می‌شود ({tz})",
    "in {n}m": "{n} دقیقه دیگر", "in {h}h": "{h} ساعت دیگر",
    "{n} waiting across {k} chats": "{n} مورد در انتظار در {k} گفت‌وگو",
    "{k} shown · tap to manage": "{k} مورد نمایش داده می‌شود · برای مدیریت لمس کنید",
    "Send this prompt to a chat:": "این پرامپت را به یک گفت‌وگو بفرستید:",
    # ---------- templates / studio / plugins
    "Templates": "قالب‌ها", "Delete template": "حذف قالب",
    "Title": "عنوان", "Icon": "نماد", "Parameters": "پارامترها",
    "Required?": "الزامی؟", "Credentials": "اعتبارنامه‌ها",
    "Options — one per line": "گزینه‌ها — یکی در هر خط",
    "Plugin Studio": "استودیوی افزونه",
    "Create your own plugin": "افزونهٔ خودتان را بسازید",
    "No code needed — build tools with a form":
        "بدون نیاز به کد — ابزارها را با فرم بسازید",
    "Edit in Plugin Studio": "ویرایش در استودیوی افزونه",
    "View generated code": "مشاهدهٔ کد تولیدشده",
    "Generated Python code": "کد پایتون تولیدشده",
    "A .py file exposing PLUGIN = a Plugin instance. The store never syncs it.":
        "یک فایل .py که PLUGIN = یک نمونهٔ Plugin است. هیچ‌جا همگام نمی‌شود.",
    "Save & install": "ذخیره و نصب",
    "Add tool": "افزودن ابزار", "Remove tool": "حذف ابزار",
    "Add parameter": "افزودن پارامتر", "Remove parameter": "حذف پارامتر",
    "Add credentials to use this plugin": "برای استفاده از این افزونه اعتبارنامه اضافه کنید",
    "Test this tool": "آزمایش این ابزار",
    "Test connection": "آزمودن اتصال",
    "Enabled — tools offered to the model": "فعال — ابزارها به مدل پیشنهاد می‌شوند",
    "Plugins unavailable": "افزونه‌ها در دسترس نیستند",
    "Delete this plugin": "حذف این افزونه",
    "No parameters — runs directly.": "بدون پارامتر — مستقیم اجرا می‌شود.",
    "No parameters — the tool runs bare.": "بدون پارامتر — ابزار بدون ورودی اجرا می‌شود.",
    "Chat workspace files": "پرونده‌های فضای کاری گفت‌وگو",
    "Workspace files": "پرونده‌های فضای کاری",
    "Allow {name} to run?": "اجازهٔ اجرای {name}؟",
    "Schedule message": "زمان‌بندی پیام",
    "Schedule": "زمان‌بندی",
    "Runs in your local time ({tz})": "بر اساس ساعت محلی شما اجرا می‌شود ({tz})",
    "Updated ✓ {when}": "به‌روزرسانی شد ✓ {when}",
    "Scheduled ✓ {when}": "زمان‌بندی شد ✓ {when}",
    "Installed {name} ({n} tools) — try it in a chat":
        "نصب شد: {name} ({n} ابزار) — آن را در یک گفت‌وگو امتحان کنید",
    "Allow once": "یک‌بار مجاز", "Always in this chat": "همیشه در این گفت‌وگو",
    "Deny": "رد کردن",
    "Can't save yet": "هنوز نمی‌توان ذخیره کرد",
    # ---------- misc labels
    "Model": "مدل", "Speed": "سرعت",
    "Search this chat": "جست‌وجو در این گفت‌وگو",
    "No code needed": "بدون نیاز به کد",
    "Tap for full time": "برای زمان کامل لمس کنید",
    "now": "اکنون",
    "{n}m ago": "{n} دقیقه پیش", "{n}h ago": "{n} ساعت پیش",
    "{n}d ago": "{n} روز پیش",
    # ---- round-2 additions (found by the completeness walker)
    "New folder…": "پوشهٔ جدید…", "No matches": "نتیجه‌ای نیست",
    "Type something to search": "چیزی برای جست‌وجو بنویسید",
    "Searches chat titles and every message.": "عنوان گفت‌وگوها و همهٔ پیام‌ها را جست‌وجو می‌کند.",
    "Move to {name}": "انتقال به {name}", "Run now": "اکنون اجرا کن",
    "Reset to default": "بازگردانی به پیش‌فرض", "approximate": "تقریبی",
    "Requests (current window)": "درخواست‌ها (پنجرهٔ فعلی)",
    "{n} used": "{n} استفاده‌شده", "never": "هرگز",
    "All good": "همه‌چیز خوب است", "Needs attention": "نیاز به توجه دارد",
    "Idle — ready when you are": "بیکار — آمادهٔ کار با شما",
    "Choose a chat…": "یک گفت‌وگو انتخاب کنید…", "widget": "ویجت",
    "Export failed: {ex}": "خروجی گرفتن ناموفق بود: {ex}",
    "Save TakGroq backup": "ذخیرهٔ پشتیبان تک‌گروک",
    "What do you do for work?": "شغل شما چیست؟",
    "Education": "تحصیلات",
    "What qualities should TakGroq have?": "تک‌گروک چه ویژگی‌هایی داشته باشد؟",
    "Anything else worth knowing?": "چیز دیگری ارزش دانستن دارد؟",
    "e.g. Android developer, nurse": "مثلاً برنامه‌نویس اندروید، پرستار",
    "e.g. BSc in computer science": "مثلاً کارشناسی مهندسی کامپیوتر",
    "e.g. curious, direct, funny": "مثلاً کنجکاو، رک، بامزه",
    "e.g. lives in Tehran, loves football": "مثلاً ساکن تهران، عاشق فوتبال",
    "Tone": "لحن", "Reply length": "طول پاسخ", "Formality": "رسمی‌بودن",
    "Reply language": "زبان پاسخ",
    "Auto": "خودکار", "Friendly": "خودمانی", "Casual": "غیررسمی",
    "Professional": "حرفه‌ای", "Witty": "شوخ", "Short": "کوتاه",
    "Medium": "متوسط", "Long": "بلند",
    "Concise": "موجز", "Balanced": "متعادل", "Detailed": "مفصل",
    "Formal": "رسمی", "Neutral": "بی‌طرف",
    "Same as message": "همان زبان پیام", "Persian": "فارسی", "English": "انگلیسی",
    "Reads replies aloud via Groq's Orpheus models — uses your existing API key. Groq gates TTS behind a one-time model license on console.groq.com — the app walks you there.":
        "پاسخ‌ها را با مدل‌های Orpheus گروک می‌خواند — از همان کلید API شما استفاده می‌کند. گروک TTS را پشت یک مجوز یک‌بارهٔ مدل در console.groq.com فعال می‌کند — برنامه شما را تا آنجا راهنمایی می‌کند.",
    "Reads replies aloud via Groq's Orpheus models — uses your existing API key. Groq gates TTS":
        "پاسخ‌ها را با مدل‌های Orpheus گروک می‌خواند — از همان کلید API شما استفاده می‌کند. گروک TTS",
    "Counts replies sent from this device. Groq's rolling rate-limit windows come from each reply's headers and depend on your plan.":
        "پاسخ‌های ارسالی از این دستگاه را می‌شمارد. پنجره‌های محدودیت نرخ گروک از سرصفحه‌های هر پاسخ می‌آیند و به پلن شما بستگی دارند.",
    "Counts replies sent from this device. Groq's rolling rate-limit ":
        "پاسخ‌های ارسالی از این دستگاه را می‌شمارد. پنجره‌های محدودیت نرخ گروک ",
    "Export all chats, folders, schedules, templates and settings to one JSON file. Your API key is NEVER included.":
        "همهٔ گفت‌وگوها، پوشه‌ها، زمان‌بندی‌ها، قالب‌ها و تنظیمات را در یک فایل JSON خروجی بگیرید. کلید API شما هرگز در فایل نیست.",
    "Nothing waiting — messages sent while a reply streams pile up here.":
        "چیزی در انتظار نیست — پیام‌هایی که حین تولید پاسخ فرستاده می‌شوند اینجا جمع می‌شوند.",
    "Limits appear after your next reply — Groq reports them per response.":
        "محدودیت‌ها بعد از پاسخ بعدی شما ظاهر می‌شوند — گروک آن‌ها را برای هر پاسخ گزارش می‌کند.",
    "5 widgets: Status · Queue · Scheduled · Limits · Quick prompt. Refresh: 30 min, app open, or tap.":
        "۵ ویجت: وضعیت · صف · زمان‌بندی‌شده‌ها · محدودیت‌ها · پرامپت سریع. تازه‌سازی: هر ۳۰ دقیقه، با باز شدن برنامه یا با لمس.",
    "0 precise · 0.7 balanced · 2.0 creative": "۰ دقیق · ۰٫۷ متعادل · ۲٫۰ خلاق",
    "Choose a model": "انتخاب مدل",
    "Long-press a chat to select · swipe to pin · ⋮ for actions":
        "برای انتخاب، گفت‌وگو را نگه دارید\nبرای سنجاق، بکشید · برای کنش‌ها ⋮",
    "Current model: {cur}": "مدل فعلی: {cur}",
    "Tool {n}": "ابزار {n}",
    "Key set — ends …{tail}": "کلید ثبت شده — پایان …{tail}",
    "No key set": "کلیدی ثبت نشده",
    "Delete folder": "حذف پوشه", "Rename folder": "تغییر نام پوشه",
    "Rename chat": "تغییر نام گفت‌وگو", "New chat": "گفت‌وگوی جدید",
    "All chats": "همهٔ گفت‌وگوها",
    "No chats yet — start one with the + button.":
        "هنوز گفت‌وگویی نیست — با دکمهٔ + شروع کنید.",
    "{k} shown · tap to manage": "{k} مورد نمایش داده می‌شود · برای مدیریت لمس کنید",
    "+{n} more": "+{n} بیشتر", "+{n}": "+{n}",
    "(could not read the image)": "(تصویر خوانده نشد)",
    "A .py file exposing PLUGIN = a Plugin instance. The framework API is pre-injected — no imports: Tool, ToolParam, ToolResult, Plugin, ft, _safe_eval, _http_json, _pnum, _rnd, json, urllib, re, time…":
        "یک فایل .py که PLUGIN = یک نمونهٔ Plugin است. API چارچوب از قبل تزریق شده — بدون import: Tool، ToolParam، ToolResult، Plugin، ft، _safe_eval، _http_json، _pnum، _rnd، json، urllib، re، time…",
    "No code needed — build tools with a form (or write Python)":
        "بدون نیاز به کد — ابزارها را با فرم بسازید (یا پایتون بنویسید)",
    "Version {v}": "نسخه {v}",
    "Send to {name}": "ارسال به {name}",
    "Mark all read": "خواندن همه",
    "Are you sure?": "مطمئنید؟",
    "This cannot be undone.": "این کار بازگشت‌پذیر نیست.",
    "Schedule": "زمان‌بندی", "Schedules": "زمان‌بندی‌ها",
    "Widget": "ویجت", "Widgets": "ویجت‌ها",
    "Queued — sent when this reply ends": "در صف — با پایان این پاسخ ارسال می‌شود",
    "{n} queued — sent when this reply ends": "{n} در صف — با پایان این پاسخ ارسال می‌شود",
    "Checking the key with Groq…": "در حال بررسی کلید با Groq…",
    "Moved {n} to {name}": "{n} مورد به {name} منتقل شد",
    "TakGroq chats with Groq's ultra-fast AI models from your phone. Your API key and chats stay on this device; messages go directly to api.groq.com and nowhere else.":
        "تک‌گروک با سریع‌ترین مدل‌های Groq از گوشی شما گفت‌وگو می‌کند. کلید API و گفت‌وگوهایتان روی همین دستگاه می‌مانند؛ پیام‌ها مستقیم به api.groq.com می‌روند و جایی دیگر نمی‌روند.",
    "Chat system prompt": "پیام سیستم این گفت‌وگو",
    "edited": "ویرایش‌شده", "queued": "در صف",
    # ---- interactive texts (cycle-9 sweep)
    "Copied": "کپی شد", "Copy failed": "کپی ناموفق بود",
    "Audio playback isn't available in this build": "پخش صدا در این نسخه در دسترس نیست",
    "Add your Groq API key first (Settings)": "اول کلید Groq خود را اضافه کنید (تنظیمات)",
    "That time is already past — edit the schedule to pick a new one":
        "آن زمان گذشته است — زمان‌بندی را ویرایش کنید و زمان جدیدی انتخاب کنید",
    "Scheduled message sent": "پیام زمان‌بندی‌شده ارسال شد",
    "That chat is busy — try again in a moment": "آن گفت‌وگو مشغول است — کمی بعد دوباره امتحان کنید",
    "Send failed — see the chat": "ارسال ناموفق بود — گفت‌وگو را ببینید",
    "System prompt saved": "پیام سیستم ذخیره شد",
    "Not valid yet: {ex}": "هنوز معتبر نیست: {ex}",
    "Valid — {name} with {n} tools (code validated)": "معتبر — {name} با {n} ابزار (کد تأیید شد)",
    "Can't generate code yet: {ex}": "هنوز نمی‌توان کد تولید کرد: {ex}",
    "Deleted plugin {pid}": "افزونهٔ {pid} حذف شد",
    "Delete plugin {pid}?": "حذف افزونهٔ {pid}؟",
    "Delete folder?": "حذف پوشه؟",
    "\"{name}\" will be deleted. Its {n} chats move back to All chats.":
        "«{name}» حذف می‌شود. {n} گفت‌وگوی آن به «همهٔ گفت‌وگوها» برمی‌گردند.",
    "Reset usage counters?": "صفر کردن شمارنده‌های مصرف؟",
    "The device-local counts are cleared. Groq's server-side limits are unaffected.":
        "شمارنده‌های محلی این دستگاه صفر می‌شوند. محدودیت‌های سمت سرور Groq تغییر نمی‌کنند.",
    "Reset": "صفر کردن", "Undo": "بازگردانی", "Template deleted": "قالب حذف شد",
    "Pick a chat first": "اول یک گفت‌وگو انتخاب کنید",
    "Write a message first": "اول پیامی بنویسید",
    "Create a chat first": "اول یک گفت‌وگو بسازید",
    "Message is empty": "پیام خالی است",
    "Pick a valid date and time": "تاریخ و ساعت معتبر انتخاب کنید",
    "Pick a time in the future — schedules run in your local time":
        "زمانی در آینده انتخاب کنید — زمان‌بندی‌ها به ساعت محلی شما اجرا می‌شوند",
    "Refreshed": "تازه‌سازی شد",
    "Copied the plugin source": "کد منبع افزونه کپی شد",
    "Backup copied to clipboard (picker unavailable)":
        "پشتیبان در کلیپ‌بورد کپی شد (انتخابگر فایل در دسترس نیست)",
    "Backup saved: {path}": "پشتیبان ذخیره شد: {path}",
    "Could not read the backup file: {ex}": "خواندن فایل پشتیبان ناموفق بود: {ex}",
    "Import failed: {ex}": "وارد کردن ناموفق بود: {ex}",
    "Export failed: {ex}": "خروجی گرفتن ناموفق بود: {ex}",
    "Default model: {mid}": "مدل پیش‌فرض: {mid}",
    "Model for this chat: {mid}": "مدل این گفت‌وگو: {mid}",
    "TTS failed: {ex}": "تبدیل متن به گفت ناموفق بود: {ex}",
    "{name} settings saved": "تنظیمات {name} ذخیره شد",
    "Pinned/unpinned {n} chats": "{n} گفت‌وگو سنجاق/برداشته شد",
    "Delete {n} chats?": "حذف {n} گفت‌وگو؟",
    "Deleted {n} chats": "{n} گفت‌وگو حذف شد",
    "Cleared {n} queued messages": "{n} پیام صف‌شده پاک شد",
    "Moved to {name}": "به {name} منتقل شد",
    "Deleted \"{title}\"": "«{title}» حذف شد",
    "Imported ✓ {c} chats ({m} messages), {f} folders, {s} schedules":
        "وارد شد ✓ {c} گفت‌وگو ({m} پیام)، {f} پوشه، {s} زمان‌بندی",
    "Clear messages?": "پاک‌کردن پیام‌ها؟",
    "No scheduled messages": "هیچ پیام زمان‌بندی‌شده‌ای نیست",
    "Open a chat → ⋮ → Schedule message…, or send a message while the AI is replying to queue it.":
        "یک گفت‌وگو باز کنید → ⋮ → زمان‌بندی پیام…، یا حین تولید پاسخ، پیامی بفرستید تا در صف قرار گیرد.",
    "No templates yet": "هنوز قالبی نیست",
    "No messages yet": "هنوز پیامی نیست",
    "{n} tools": "{n} ابزار",
    "v{v} · {a}": "نسخهٔ {v} · {a}",
    "Allow {name} to run?": "اجازهٔ اجرای {name}؟",
    "Draft: {x}": "پیش‌نویس: {x}",
    "Clear search": "پاک‌کردن جست‌وجو",
    "All messages in this chat are removed (the chat itself stays).":
        "همهٔ پیام‌های این گفت‌وگو حذف می‌شوند (خود گفت‌وگو می‌ماند).",
    "Every {n} days": "هر {n} روز",
    "Retry with edits…": "ویرایش و تلاش دوباره…",
    "Save as template": "ذخیره به‌عنوان قالب",
    "Save one from a message's ⋮ menu → Save as template":
        "از منوی ⋮ یک پیام → ذخیره به‌عنوان قالب",
    "Queue message (reply in progress)": "صف کردن پیام (پاسخ در حال تولید است)",
    "Tokens (current window)": "توکن‌ها (پنجرهٔ فعلی)",
    "{r} requests · {k} tokens": "{r} درخواست · {k} توکن",
    "Tokens": "توکن", "Requests": "درخواست",
    "Sent — the reply is in {name}": "ارسال شد — پاسخ در {name} است",
    "Orpheus": "Orpheus",
    "Create": "ایجاد",
}

# ------------------------------------------------------------ TTS (Groq key)
# Groq's speech endpoint is OpenAI-compatible and uses the SAME API key as
# chat: POST {base}/audio/speech. The old playai-tts models were deprecated
# (Dec 2025) in favor of Canopy Labs' Orpheus; we try Orpheus first and fall
# back to playai-tts only if the org still allowlists it.
TTS_MODELS: list[tuple[str, str]] = [
    ("canopylabs/orpheus-v1-english", "Orpheus — English"),
]
# v1.11: playai-tts (the old fallback) was shut down by Groq on Dec 31,
# 2025 — only Canopy Labs' Orpheus models remain on /audio/speech.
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
    if is_fa():
        if d < 60:
            return _t("now")
        if d < 3600:
            return _t("{n}m ago", n=int(d // 60))
        if d < 86400:
            return _t("{n}h ago", n=int(d // 3600))
        if d < 7 * 86400:
            return _t("{n}d ago", n=int(d // 86400))
        return _fa_date(ts)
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
    lang: str = ""                   # v1.12: "" → picker; en | fa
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
    widget_target_chat: str = ""              # v1.10: quick-prompt widget target

    @classmethod
    def from_dict(cls, d: dict) -> "Prefs":
        p = cls()
        for k in ("base_url", "model", "system_prompt", "theme_mode", "nickname", "api_key", "lang"):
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
        # v1.10: quick-prompt widget target chat (tolerant of old files)
        p.widget_target_chat = str(d.get("widget_target_chat") or "")[:64]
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
    if is_fa():
        if secs < 5400:
            return _t("in {n}m", n=int(secs // 60))
        if secs < 129600:
            h = secs / 3600
            return _t("in {h}h", h=(f"{h:.1f}" if h < 10 else int(h)))
        return fmt_when(epoch)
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
            write_widget_state(app)           # v1.11: widget snapshot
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
        self.kind = kind       # error|auth|rate|network|aborted|license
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
        low = msg.lower()
        # TTS models are gated behind a license agreement the ORG must
        # accept once on console.groq.com (PlayAI/Canopy commercial
        # license) — point the user there instead of a raw 403.
        if "license" in low or "agree" in low or "terms" in low:
            return GroqError(
                "Groq needs you to accept the TTS model license once: open "
                "console.groq.com → Playground → pick the TTS model → agree. "
                "Then tap the speaker again.", "license")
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


# ============================================================ shared helpers
# (used by the network/data plugins below; stdlib only)
import ast as _ast                        # noqa: E402  (safe evaluator)
import datetime as _dt                     # noqa: E402
import random as _rnd                      # noqa: E402
import secrets as _sec                     # noqa: E402
import math as _m                          # noqa: E402
try:                                       # zoneinfo: absent on some builds
    from zoneinfo import ZoneInfo as _ZoneInfo
except Exception:                           # noqa: BLE001
    _ZoneInfo = None


def _ok_url(u: str) -> bool:
    return str(u or "").strip().lower().startswith(("http://", "https://"))


def _http_json(url: str, timeout: float = 12.0, headers: Optional[dict] = None,
                retry_rate_limited: bool = True):
    """GET JSON. Returns (status, parsed_obj_or_raw_text). One polite
    retry (after 2 s) when the free service rate-limits this IP."""
    if not _ok_url(url):
        return 0, "Only http(s) URLs are allowed."
    req = urllib.request.Request(url, headers={
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        **(headers or {})})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(400_000).decode("utf-8", "replace")
                try:
                    return r.status, json.loads(raw) if raw else {}
                except ValueError:
                    return r.status, raw
        except urllib.error.HTTPError as e:
            try:
                raw = e.read().decode("utf-8", "replace")[:400]
                try:
                    obj = json.loads(raw)
                except ValueError:
                    obj = raw
            except Exception:  # noqa: BLE001
                obj = ""
            if e.code in (429, 503) and retry_rate_limited and attempt == 1:
                time.sleep(2.0)       # free services: wait out the window
                continue
            return e.code, obj
        except Exception as ex:  # noqa: BLE001
            return 0, f"Request failed: {ex}"
    return 0, "Request failed."  # unreachable


def _http_bytes(url: str, timeout: float = 20.0):
    """GET bytes (images, downloads). Returns (status, bytes)."""
    if not _ok_url(url):
        return 0, b""
    req = urllib.request.Request(url, headers={
        "User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(4_000_000)
    except Exception as ex:  # noqa: BLE001
        return 0, str(ex).encode("utf-8", "replace")


def _parse_naive(text):
    """Wall-clock datetime (naive) — no device-timezone interpretation;
    the caller attaches its own zone."""
    t = str(text or "").strip()
    if not t:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
                "%d/%m/%Y %H:%M", "%d/%m/%Y", "%H:%M", "%H:%M:%S"):
        try:
            return _dt.datetime.strptime(t, fmt)
        except ValueError:
            continue
    try:
        d = _dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
        return d.replace(tzinfo=None)
    except ValueError:
        return None


def _pnum(v, default=None):
    """Tolerant float parse for tool args."""
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


def _parse_dt(text, now: Optional[float] = None) -> Optional[float]:
    """Flexible datetime → epoch. Accepts '2026-12-22 18:00', '18:00'
    (today, or tomorrow if already past), ISO strings, 'YYYY-MM-DD'."""
    t = str(text or "").strip()
    if not t:
        return None
    now = now if now is not None else time.time()
    today = _dt.datetime.fromtimestamp(now)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
                "%d/%m/%Y %H:%M", "%d/%m/%Y", "%H:%M", "%H:%M:%S"):
        try:
            d = _dt.datetime.strptime(t, fmt)
        except ValueError:
            continue
        if fmt.startswith("%H"):
            d = d.replace(year=today.year, month=today.month, day=today.day)
            if d.timestamp() <= now:
                d = d + _dt.timedelta(days=1)
        return d.timestamp()
    try:
        return _dt.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _pdata_path(app, name: str):
    d = getattr(app, "store", None)
    base = getattr(d, "dir", None) if d is not None else None
    return (base / "plugin-data") if base is not None else None


def _pdata_load(app, name: str, default):
    p = _pdata_path(app, name)
    if p is None:
        return default
    try:
        return json.loads((p / f"{name}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _pdata_save(app, name: str, data) -> bool:
    p = _pdata_path(app, name)
    if p is None:
        return False
    try:
        p.mkdir(parents=True, exist_ok=True)
        atomic_write(p / f"{name}.json",
                      json.dumps(data, ensure_ascii=False, indent=1))
        return True
    except (OSError, ValueError):
        return False


# ================================================================ time plugin
class _TimeNow(Tool):
    name = "now"
    description = ("Current local date & time on this device, plus UTC and "
                   "the Unix epoch. Use before any time math.")

    def run(self, ctx, **kw):
        n = time.time()
        lt = time.localtime(n)
        utc = _dt.datetime.fromtimestamp(n, _dt.timezone.utc)
        return ToolResult.text(
            f"Local: {time.strftime('%Y-%m-%d %H:%M:%S', lt)} "
            f"({time.strftime('%A', lt)})\n"
            f"UTC: {utc.strftime('%Y-%m-%d %H:%M:%S')}\nEpoch: {int(n)}",
            epoch=int(n))


class _TimeConvert(Tool):
    name = "convert_time"
    description = ("Convert a date-time between time zones. Zones: IANA "
                   "names (Asia/Tehran, Europe/London) or UTC offsets "
                   "(+03:30, -5, UTC+2). Example: 2026-03-20 18:00 from "
                   "Asia/Tehran to America/New_York.")
    params = (ToolParam("datetime", "string", "e.g. 2026-03-20 18:00"),
              ToolParam("from_tz", "string", "Source zone or offset"),
              ToolParam("to_tz", "string", "Target zone or offset"))

    def _zone(self, spec: str):
        z = str(spec or "").strip()
        if not z:
            return None, "empty zone"
        low = z.upper().replace(" ", "")
        if low.startswith("UTC"):
            low = low[3:] or "+00:00"
        if low and (low[0] in "+-") and low[1:].replace(":", "").replace(".", "").isdigit():
            sign = -1 if low[0] == "-" else 1
            body = low[1:].replace(":", "")
            if "." in body:
                hh, mm = body.split(".", 1)
                mm = float("0." + mm) * 60.0
            elif len(body) <= 2:
                hh, mm = body, 0
            else:
                hh, mm = body[:-2], body[-2:]
            try:
                delta = _dt.timedelta(hours=float(hh), minutes=float(mm))
            except ValueError:
                return None, "bad offset"
            return _dt.timezone(sign * delta), None
        if _ZoneInfo is not None:
            try:
                return _ZoneInfo(z), None
            except Exception:  # noqa: BLE001
                return None, f"unknown zone \"{z}\""
        return None, ("IANA zones unavailable on this build — use offsets "
                      "like +03:30")

    def run(self, ctx, datetime="", from_tz="", to_tz="", **kw):
        z1, e1 = self._zone(from_tz)
        z2, e2 = self._zone(to_tz)
        for err in (e1, e2):
            if err:
                return ToolResult.error(err)
        naive = _parse_naive(datetime)
        if naive is None:
            return ToolResult.error("Couldn't read that date-time. Use "
                                    "e.g. 2026-03-20 18:00.")
        d = naive.replace(tzinfo=z1)
        out = d.astimezone(z2)
        return ToolResult.text(
            f"{d.strftime('%Y-%m-%d %H:%M')} {from_tz}  =  "
            f"{out.strftime('%Y-%m-%d %H:%M')} {to_tz}")


class _TimeDiff(Tool):
    name = "date_diff"
    description = "Days between two dates (b − a). Accepts YYYY-MM-DD."
    params = (ToolParam("a", "string", "First date"),
              ToolParam("b", "string", "Second date"))

    def run(self, ctx, a="", b="", **kw):
        ea, eb = _parse_dt(a), _parse_dt(b)
        if ea is None or eb is None:
            return ToolResult.error("Couldn't read one of the dates.")
        days = (eb - ea) / 86400.0
        return ToolResult.text(f"{days:+.1f} days "
                               f"(b is {'after' if days >= 0 else 'before'} a)",
                               days=round(days, 3))


class _TimeCountdown(Tool):
    name = "countdown"
    description = ("Time until (or since) a date-time. Accepts "
                   "'2026-12-31 23:59' or just '18:00'.")
    params = (ToolParam("when", "string", "Target date-time"),)

    def run(self, ctx, when="", **kw):
        ep = _parse_dt(when)
        if ep is None:
            return ToolResult.error("Couldn't read that date-time.")
        now = time.time()
        d = _dt.datetime.fromtimestamp(ep)
        delta = ep - now
        if delta >= 0:
            secs = int(delta)
            txt = (f"{secs // 86400}d {secs % 86400 // 3600}h "
                   f"{secs % 3600 // 60}m until {d.strftime('%Y-%m-%d %H:%M')}")
        else:
            secs = int(-delta)
            txt = (f"{secs // 86400}d {secs % 86400 // 3600}h "
                   f"{secs % 3600 // 60}m ago ({d.strftime('%Y-%m-%d %H:%M')})")
        return ToolResult.text(txt)


class TimePlugin(Plugin):
    id = "time"
    name = "Time & dates"
    icon = ft.Icons.SCHEDULE
    description = ("Current time, time-zone conversion (incl. IANA names "
                   "and offsets), date differences and countdowns.")
    version = "1.0.0"

    def tools(self):
        return [_TimeNow(), _TimeConvert(), _TimeDiff(), _TimeCountdown()]


# ================================================================ math plugin
_MATH_FUNCS = {}


def _safe_eval(expr: str, env: Optional[dict] = None):
    """Evaluate an arithmetic expression without eval(). Returns
    (ok, value_or_error). env optionally binds variable names to numbers
    (used by the Plugin Studio formula tools)."""
    import operator as _op
    bins = {_ast.Add: _op.add, _ast.Sub: _op.sub, _ast.Mult: _op.mul,
            _ast.Div: _op.truediv, _ast.FloorDiv: _op.floordiv,
            _ast.Mod: _op.mod, _ast.Pow: _op.pow}
    unis = {_ast.USub: _op.neg, _ast.UAdd: _op.pos}
    funcs = {"sqrt": lambda x: _m.sqrt(x), "sin": _m.sin, "cos": _m.cos,
             "tan": _m.tan, "log": _m.log, "log2": _m.log2,
             "log10": _m.log10, "log1p": _m.log1p, "exp": _m.exp,
             "abs": abs, "round": round, "floor": _m.floor,
             "ceil": _m.ceil, "min": min, "max": max, "hypot": _m.hypot,
             "degrees": _m.degrees, "radians": _m.radians}
    consts = {"pi": _m.pi, "e": _m.e, "tau": _m.tau}
    env = {k: v for k, v in (env or {}).items()
           if isinstance(k, str) and isinstance(v, (int, float))
           and not isinstance(v, bool)}
    expr = str(expr or "").strip().replace("^", "**")
    if not expr or len(expr) > 300:
        return False, "Expression missing or too long."

    def ev(node, depth=0):
        if depth > 40:
            raise ValueError("too deeply nested")
        if isinstance(node, _ast.Expression):
            return ev(node.body, depth + 1)
        if isinstance(node, _ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, _ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id in consts:
                return consts[node.id]
            raise ValueError(f"unknown name '{node.id}'")
        if isinstance(node, _ast.BinOp) and type(node.op) in bins:
            left, right = ev(node.left, depth + 1), ev(node.right, depth + 1)
            if isinstance(node.op, _ast.Pow) and abs(right) > 4096:
                raise ValueError("exponent too large")
            return bins[type(node.op)](left, right)
        if isinstance(node, _ast.UnaryOp) and type(node.op) in unis:
            return unis[type(node.op)](ev(node.operand, depth + 1))
        if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Name) \
                and node.func.id in funcs and not node.keywords:
            return funcs[node.func.id](*[ev(a, depth + 1) for a in node.args])
        raise ValueError("only numbers, + - * / // % **, ( ) and math "
                         "functions are allowed")

    try:
        tree = _ast.parse(expr, mode="eval")
        val = ev(tree)
        if isinstance(val, complex) or val != val or val in (float("inf"), float("-inf")):
            return False, "Result is not a finite number."
        out = int(val) if float(val).is_integer() and abs(val) < 1e15 else round(float(val), 8)
        return True, out
    except ZeroDivisionError:
        return False, "Division by zero."
    except (ValueError, SyntaxError, TypeError, OverflowError) as ex:
        return False, str(ex)


class _MathCalc(Tool):
    name = "calculate"
    description = ("Precise arithmetic: + - * / // % **, parentheses, "
                   "pi/e/tau, sqrt/sin/cos/tan/log/exp/abs/round/floor/"
                   "ceil/min/max. Use for ANY math instead of guessing.")
    params = (ToolParam("expression", "string", "e.g. (2+3)**4 / sqrt(2)"),)

    def run(self, ctx, expression="", **kw):
        ok, val = _safe_eval(expression)
        if not ok:
            return ToolResult.error(str(val))
        return ToolResult.text(f"{expression.strip()} = {val}", value=val)


_UNITS = {   # category -> {unit: factor-to-base}
    "length": {"mm": .001, "cm": .01, "m": 1, "km": 1000, "in": .0254,
               "inch": .0254, "ft": .3048, "foot": .3048, "yd": .9144,
               "yard": .9144, "mi": 1609.344, "mile": 1609.344,
               "nmi": 1852},
    "mass": {"mg": 1e-6, "g": .001, "kg": 1, "t": 1000, "tonne": 1000,
             "oz": .028349523125, "ounce": .028349523125,
             "lb": .45359237, "pound": .45359237, "lbs": .45359237,
             "st": 6.35029318, "stone": 6.35029318},
    "volume": {"ml": .001, "l": 1, "liter": 1, "litre": 1, "m3": 1000,
               "tsp": .00492892159375, "tbsp": .01478676478125,
               "cup": .2365882365, "pt": .473176473, "pint": .473176473,
               "qt": .946352946, "quart": .946352946,
               "gal": 3.785411784, "gallon": 3.785411784,
               "floz": .0295735295625},
    "data": {"b": 1, "byte": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12,
             "kib": 1024, "mib": 1048576, "gib": 1073741824,
             "tib": 1099511627776},
    "speed": {"mps": 1, "kmh": 1 / 3.6, "kph": 1 / 3.6, "mph": .44704,
              "knot": .514444, "kn": .514444, "fts": .3048},
}


def _temp_convert(v: float, f: str, t: str):
    src = f[0].lower()
    dst = t[0].lower()
    c = {"c": v, "f": (v - 32) * 5 / 9, "k": v - 273.15}[src]
    return {"c": c, "f": c * 9 / 5 + 32, "k": c + 273.15}[dst]


class _MathUnits(Tool):
    name = "unit_convert"
    description = ("Convert between units: length (m, km, in, ft, mi…), "
                   "mass (g, kg, oz, lb, st…), volume (ml, l, cup, gal…), "
                   "data (kb, mb, gib…), speed (kmh, mph, knot), "
                   "temperature (c, f, k).")
    params = (ToolParam("value", "string", "Number to convert"),
              ToolParam("from_unit", "string", "e.g. km"),
              ToolParam("to_unit", "string", "e.g. mi"))

    def run(self, ctx, value="", from_unit="", to_unit="", **kw):
        v = _pnum(value)
        if v is None:
            return ToolResult.error(f"'{value}' is not a number.")
        fu, tu = str(from_unit or "").strip().lower(), str(to_unit or "").strip().lower()
        if not fu or not tu:
            return ToolResult.error("Give both units, e.g. 5 km to mi.")
        if fu[0] in "cfk" and tu[0] in "cfk" and len(fu) <= 3 and len(tu) <= 3 \
                and (fu in ("c", "f", "k", "cel", "fah", "kel")
                     or fu[0] in "cfk" and fu not in _UNITS["data"]
                     and fu not in _UNITS["length"]):
            return ToolResult.text(f"{v} {fu} = {round(_temp_convert(v, fu, tu), 4)} {tu}")
        for cat, table in _UNITS.items():
            if fu in table and tu in table:
                out = v * table[fu] / table[tu]
                out = int(out) if float(out).is_integer() else round(out, 6)
                return ToolResult.text(f"{v} {fu} = {out} {tu}",
                                       value=out, category=cat)
        return ToolResult.error(
            f"Don't know that pair ({fu} → {tu}). Length, mass, volume, "
            "data, speed and temperature (c/f/k) are supported.")


class MathPlugin(Plugin):
    id = "math"
    name = "Calculator & units"
    icon = ft.Icons.CALCULATE
    description = ("Exact arithmetic (never guess numbers) and unit "
                   "conversions: length, mass, volume, data, speed, "
                   "temperature.")
    version = "1.0.0"

    def tools(self):
        return [_MathCalc(), _MathUnits()]


# ================================================================ text plugin
class _TextStats(Tool):
    name = "text_stats"
    description = "Word/character counts, sentence count and reading time."
    params = (ToolParam("text", "string", "Text to analyze"),)

    def run(self, ctx, text="", **kw):
        t = str(text or "")
        words = t.split()
        sents = [x for x in re.split(r"[.!?]+(?:\s|$)", t) if x.strip()]
        return ToolResult.text(
            f"Words: {len(words)}\nCharacters: {len(t)} "
            f"(no spaces: {len(t) - t.count(' ')})\n"
            f"Sentences: {len(sents)}\nReading time: ~"
            f"{max(1, round(len(words) / 200))} min")


class _TextCase(Tool):
    name = "text_case"
    description = ("Change case: lower, upper, title, sentence, snake, "
                   "kebab, camel, pascal.")
    params = (ToolParam("text", "string", "Text"),
              ToolParam("to", "string", "lower|upper|title|sentence|snake|kebab|camel|pascal"))

    def run(self, ctx, text="", to="", **kw):
        t = str(text or "")
        mode = str(to or "").strip().lower()
        words = re.split(r"[^A-Za-z0-9]+", t) if t else []
        words = [w for w in words if w]
        table = {
            "lower": lambda: t.lower(), "upper": lambda: t.upper(),
            "title": lambda: t.title(),
            "sentence": lambda: (t[:1].upper() + t[1:].lower()) if t else t,
            "snake": lambda: "_".join(w.lower() for w in words),
            "kebab": lambda: "-".join(w.lower() for w in words),
            "camel": lambda: (words[0].lower()
                               + "".join(w.capitalize() for w in words[1:])) if words else "",
            "pascal": lambda: "".join(w.capitalize() for w in words),
        }
        fn = table.get(mode)
        if fn is None:
            return ToolResult.error("to must be one of: " +
                                   ", ".join(table))
        return ToolResult.text(fn())


class _TextLines(Tool):
    name = "text_lines"
    description = ("Line ops: sort, sort_desc, reverse, dedupe, number, "
                   "shuffle.")
    params = (ToolParam("text", "string", "Multi-line text"),
              ToolParam("op", "string", "sort|sort_desc|reverse|dedupe|number|shuffle"))

    def run(self, ctx, text="", op="", **kw):
        lines = str(text or "").splitlines()
        op = str(op or "").strip().lower()
        table = {
            "sort": lambda: sorted(lines),
            "sort_desc": lambda: sorted(lines, reverse=True),
            "reverse": lambda: lines[::-1],
            "dedupe": lambda: list(dict.fromkeys(lines)),
            "number": lambda: [f"{i + 1}. {l}" for i, l in enumerate(lines)],
            "shuffle": lambda: _rnd.sample(lines, len(lines)),
        }
        fn = table.get(op)
        if fn is None:
            return ToolResult.error("op must be one of: " + ", ".join(table))
        return ToolResult.text("\n".join(fn()))


class _TextBase64(Tool):
    name = "text_base64"
    description = "Base64-encode or decode text."
    params = (ToolParam("text", "string", "Text or base64"),
              ToolParam("decode", "boolean", "Decode instead of encode",
                        required=False))

    def run(self, ctx, text="", decode=False, **kw):
        import base64 as _b64
        t = str(text or "")
        try:
            if decode:
                return ToolResult.text(_b64.b64decode(t.strip() + "=" *
                                (-len(t.strip()) % 4), validate=False)
                                .decode("utf-8", "replace"))
            return ToolResult.text(_b64.b64encode(t.encode("utf-8")).decode("ascii"))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Base64 failed: {ex}")


class _TextUrl(Tool):
    name = "text_url"
    description = "URL percent-encode or decode text."
    params = (ToolParam("text", "string", "Text or URL"),
              ToolParam("decode", "boolean", "Decode instead of encode",
                        required=False))

    def run(self, ctx, text="", decode=False, **kw):
        t = str(text or "")
        try:
            if decode:
                return ToolResult.text(urllib.parse.unquote(t))
            return ToolResult.text(urllib.parse.quote(t, safe=""))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"URL coding failed: {ex}")


class _TextJson(Tool):
    name = "text_json"
    description = "Validate and pretty-print JSON."
    params = (ToolParam("text", "string", "JSON text"),)

    def run(self, ctx, text="", **kw):
        try:
            obj = json.loads(str(text or ""))
            return ToolResult.text(json.dumps(obj, ensure_ascii=False, indent=2))
        except ValueError as ex:
            return ToolResult.error(f"Invalid JSON: {ex}")


class TextPlugin(Plugin):
    id = "text"
    name = "Text utilities"
    icon = ft.Icons.TEXT_FIELDS
    description = ("Word counts, case conversions, line ops (sort/dedupe), "
                   "base64, URL encoding and JSON pretty-printing.")
    version = "1.0.0"

    def tools(self):
        return [_TextStats(), _TextCase(), _TextLines(), _TextBase64(),
                _TextUrl(), _TextJson()]


# ============================================================== random plugin
class _RndDice(Tool):
    name = "dice"
    description = "Roll dice."
    params = (ToolParam("count", "number", "How many dice (1-50)", required=False),
              ToolParam("sides", "number", "Sides per die (2-1000)", required=False))

    def run(self, ctx, count=1, sides=6, **kw):
        try:
            n, sd = max(1, min(50, int(count))), max(2, min(1000, int(sides)))
        except (TypeError, ValueError):
            n, sd = 1, 6
        rolls = [_rnd.randint(1, sd) for _ in range(n)]
        return ToolResult.text(" 🂠 ".join(str(r) for r in rolls) +
                               f"  (total {sum(rolls)})", rolls=rolls)


class _RndCoin(Tool):
    name = "coin"
    description = "Flip a coin (or several)."
    params = (ToolParam("flips", "number", "How many (1-100)", required=False),)

    def run(self, ctx, flips=1, **kw):
        try:
            n = max(1, min(100, int(flips)))
        except (TypeError, ValueError):
            n = 1
        res = ["Heads" if _rnd.random() < .5 else "Tails" for _ in range(n)]
        return ToolResult.text(" ".join(res), heads=res.count("Heads"),
                              tails=res.count("Tails"))


class _RndNumber(Tool):
    name = "random_number"
    description = "Random number between min and max (inclusive)."
    params = (ToolParam("min", "string", "Lower bound", required=False),
              ToolParam("max", "string", "Upper bound", required=False))

    def run(self, ctx, min="1", max="100", **kw):
        lo = _pnum(min, 1.0)
        hi = _pnum(max, 100.0)
        if lo is None or hi is None or lo > hi:
            return ToolResult.error("Need numbers with min ≤ max.")
        v = _rnd.uniform(lo, hi)
        if float(v).is_integer():
            v = int(v)
        return ToolResult.text(f"{round(v, 4)} (between {lo} and {hi})",
                               value=v)


class _RndPick(Tool):
    name = "random_pick"
    description = ("Pick one option from a comma- or newline-separated "
                   "list (e.g. restaurants, names).")
    params = (ToolParam("items", "string", "The options"),)

    def run(self, ctx, items="", **kw):
        opts = [x.strip() for x in re.split(r"[,\n]", str(items or "")) if x.strip()]
        if len(opts) < 2:
            return ToolResult.error("Give at least two options, separated "
                                   "by commas or new lines.")
        return ToolResult.text(_rnd.choice(opts))


class _RndShuffle(Tool):
    name = "random_shuffle"
    description = "Shuffle lines (e.g. to pick a random order)."
    params = (ToolParam("text", "string", "One item per line"),)

    def run(self, ctx, text="", **kw):
        lines = [l for l in str(text or "").splitlines() if l.strip()]
        if len(lines) < 2:
            return ToolResult.error("Give at least two lines.")
        _rnd.shuffle(lines)
        return ToolResult.text("\n".join(lines))


class RandomPlugin(Plugin):
    id = "random"
    name = "Random & dice"
    icon = ft.Icons.CASINO
    description = ("Dice, coin flips, random numbers, picking from lists "
                   "and shuffling.")
    version = "1.0.0"

    def tools(self):
        return [_RndDice(), _RndCoin(), _RndNumber(), _RndPick(), _RndShuffle()]


# ============================================================ passwords plugin
_SIMILAR = "Il1O0o5S2B8"


class _PwGen(Tool):
    name = "password"
    description = ("Generate a strong random password. symbols=off gives "
                   "letters+digits only; exclude_similar drops lookalikes "
                   "(l1I 0O 5S…).")
    params = (ToolParam("length", "number", "Length 8-128 (default 20)",
                        required=False),
              ToolParam("symbols", "boolean", "Include !@#$… (default true)",
                        required=False),
              ToolParam("exclude_similar", "boolean",
                        "Drop lookalike characters", required=False))

    def run(self, ctx, length=20, symbols=True, exclude_similar=False, **kw):
        try:
            n = max(8, min(128, int(length)))
        except (TypeError, ValueError):
            n = 20
        lower = "abcdefghijkmnpqrstuvwxyz"
        upper = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        digits = "23456789"
        sym = "!@#$%^&*-_=+?"
        if not exclude_similar:
            lower += "lio"
            upper += "IO"
            digits += "01"
        pool = lower + upper + digits + (sym if symbols else "")
        pw = "".join(_sec.choice(pool) for _ in range(n))
        return ToolResult.text(pw, length=n)


class _PwPhrase(Tool):
    name = "passphrase"
    description = ("Memorable passphrase of random common words "
                   "(default 4 words joined by '-').")
    params = (ToolParam("words", "number", "Word count 3-8", required=False),
              ToolParam("separator", "string", "Join character (default '-')",
                        required=False))

    WORDS = ("apple river stone cloud light tiger forest paper ocean "
             "music bridge candle window garden silver copper planet "
             "coffee summer winter travel golden quiet clever brave "
             "meadow island anchor harbor rocket button pepper orange "
             "monkey jacket hammer velvet wonder").split()

    def run(self, ctx, words=4, separator="-", **kw):
        try:
            n = max(3, min(8, int(words)))
        except (TypeError, ValueError):
            n = 4
        sep = str(separator or "-")[:3]
        phrase = sep.join(_sec.choice(self.WORDS) for _ in range(n))
        return ToolResult.text(phrase)


class _PwStrength(Tool):
    name = "password_strength"
    description = "Estimate a password's entropy and crack resistance."
    params = (ToolParam("text", "string", "Password to check"),)

    def run(self, ctx, text="", **kw):
        pw = str(text or "")
        if not pw:
            return ToolResult.error("Give the password to check.")
        classes = 0
        if re.search(r"[a-z]", pw):
            classes += 26
        if re.search(r"[A-Z]", pw):
            classes += 26
        if re.search(r"[0-9]", pw):
            classes += 10
        if re.search(r"[^A-Za-z0-9]", pw):
            classes += 24
        if classes == 0:
            return ToolResult.error("That has no usable characters.")
        bits = len(pw) * _m.log2(classes)
        rating = ("very weak" if bits < 28 else "weak" if bits < 36
                  else "fair" if bits < 60 else "strong" if bits < 90
                  else "excellent")
        guesses = 2 ** bits / 2
        seconds = guesses / 1e10          # 10 billion guesses/sec, offline
        if seconds < 1:
            time_txt = "instantly"
        elif seconds < 3600:
            time_txt = f"~{int(seconds)} s"
        elif seconds < 86400 * 365:
            time_txt = f"~{seconds / 3600:,.0f} h"
        else:
            time_txt = f"~{seconds / (86400 * 365):,.0f} years"
        return ToolResult.text(
            f"{bits:.0f} bits of entropy — {rating}.\n"
            f"Offline brute force at 10 billion guesses/s: {time_txt}.")


class _PwPwned(Tool):
    name = "pwned_check"
    description = ("Has this password appeared in known data breaches? "
                   "Checks haveibeenpwned's k-anonymity API — only a 5-"
                   "character hash prefix leaves the device, never the "
                   "password itself.")
    params = (ToolParam("text", "string", "Password to check"),)

    def run(self, ctx, text="", **kw):
        import hashlib as _hl
        pw = str(text or "")
        if not pw:
            return ToolResult.error("Give the password to check.")
        sha1 = _hl.sha1(pw.encode("utf-8"), usedforsecurity=False) \
            .hexdigest().upper()
        st, j = _http_json(
            "https://api.pwnedpasswords.com/range/" + sha1[:5], timeout=12)
        if st != 200 or not isinstance(j, str):
            return ToolResult.error(f"Breach-check service said HTTP "
                                    f"{st}.")
        for line in j.splitlines():
            suffix, count = (line.split(":") + ["0"])[:2]
            if suffix.strip() == sha1[5:]:
                n = int(count.strip() or 0)
                return ToolResult.text(
                    f"⚠ Found in known breaches {n:,} times — this "
                    "password is NOT safe to use.", pwned=True, count=n)
        return ToolResult.text("Good news: not found in any known breach "
                               "database.", pwned=False)


class PasswordsPlugin(Plugin):
    id = "passwords"
    name = "Passwords"
    icon = ft.Icons.PASSWORD
    description = ("Generate strong passwords and passphrases; estimate "
                   "strength of existing ones.")
    version = "1.0.0"

    def tools(self):
        return [_PwGen(), _PwPhrase(), _PwStrength(), _PwPwned()]


# ================================================================ color plugin
def _color_hex(v) -> Optional[tuple]:
    """'#a1b2c3' | 'a1b2c3' | 'rgb(1,2,3)' → (r,g,b) or None."""
    t = str(v or "").strip().lower().replace(" ", "")
    m = re.match(r"^#?([0-9a-f]{6})$", t)
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.match(r"^#?([0-9a-f]{3})$", t)
    if m:
        h = m.group(1)
        return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))
    m = re.match(r"^rgb\(([0-9]{1,3}),([0-9]{1,3}),([0-9]{1,3})\)$", t)
    if m:
        rgb = tuple(int(x) for x in m.groups())
        if all(0 <= x <= 255 for x in rgb):
            return rgb
    return None


def _rgb_to_hsl(r, g, b):
    r, g, b = r / 255, g / 255, b / 255
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    if mx == mn:
        h = s = 0.0
    else:
        d = mx - mn
        s = d / (2 - mx - mn) if l > .5 else d / (mx + mn)
        if mx == r:
            h = (g - b) / d + (6 if g < b else 0)
        elif mx == g:
            h = (b - r) / d + 2
        else:
            h = (r - g) / d + 4
        h *= 60
    return round(h), round(s * 100), round(l * 100)


def _hsl_to_hex(h, s, l):
    s, l = s / 100, l / 100
    c = (1 - abs(2 * l - 1)) * s
    hp = h / 60
    x = c * (1 - abs(hp % 2 - 1))
    r1, g1, b1 = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(hp) % 6]
    m = l - c / 2
    rgb = [round((v + m) * 255) for v in (r1, g1, b1)]
    return "#{:02x}{:02x}{:02x}".format(*rgb)


class _ColorInfo(Tool):
    name = "color_info"
    description = "Convert a color between hex, rgb and hsl."
    params = (ToolParam("color", "string", "#4f46e5, 4f46e5 or rgb(79,70,229)"),)

    def run(self, ctx, color="", **kw):
        rgb = _color_hex(color)
        if rgb is None:
            return ToolResult.error("Couldn't read that color. Use hex "
                                   "(#4f46e5) or rgb(79,70,229).")
        h, s, l = _rgb_to_hsl(*rgb)
        return ToolResult.text(
            f"HEX #{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}\n"
            f"RGB rgb({rgb[0]}, {rgb[1]}, {rgb[2]})\n"
            f"HSL hsl({h}, {s}%, {l}%)")


def _rel_lum(rgb):
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return .2126 * r + .7152 * g + .0722 * b


class _ColorContrast(Tool):
    name = "color_contrast"
    description = ("WCAG contrast ratio of two colors, with AA/AAA "
                   "verdicts (normal & large text).")
    params = (ToolParam("foreground", "string", "Text color (hex or rgb)"),
              ToolParam("background", "string", "Background color"))

    def run(self, ctx, foreground="", background="", **kw):
        fg, bg = _color_hex(foreground), _color_hex(background)
        if fg is None or bg is None:
            return ToolResult.error("Couldn't read both colors.")
        l1, l2 = sorted([_rel_lum(fg), _rel_lum(bg)], reverse=True)
        ratio = (l1 + .05) / (l2 + .05)
        r = round(ratio, 2)
        return ToolResult.text(
            f"Contrast {r}:1\n"
            f"AA normal text: {'PASS' if r >= 4.5 else 'fail'}\n"
            f"AA large text: {'PASS' if r >= 3 else 'fail'}\n"
            f"AAA normal text: {'PASS' if r >= 7 else 'fail'}", ratio=r)


class _ColorPalette(Tool):
    name = "color_palette"
    description = ("Build a palette from a base color: complementary, "
                   "analogous, triadic, tetradic or shades.")
    params = (ToolParam("base_color", "string", "Hex or rgb color"),
              ToolParam("kind", "string",
                        "complementary | analogous | triadic | tetradic | shades",
                        required=False))

    def run(self, ctx, base_color="", kind="analogous", **kw):
        rgb = _color_hex(base_color)
        if rgb is None:
            return ToolResult.error("Couldn't read that base color.")
        h, s, l = _rgb_to_hsl(*rgb)
        k = str(kind or "analogous").strip().lower()
        if k == "complementary":
            hs = [(h, s, l), ((h + 180) % 360, s, l)]
        elif k == "triadic":
            hs = [(h, s, l), ((h + 120) % 360, s, l), ((h + 240) % 360, s, l)]
        elif k == "tetradic":
            hs = [(h, s, l), ((h + 90) % 360, s, l),
                  ((h + 180) % 360, s, l), ((h + 270) % 360, s, l)]
        elif k == "shades":
            hs = [(h, s, x) for x in (90, 75, 60, 45, 30, 18)]
        elif k == "analogous":
            hs = [((h + d) % 360, s, l) for d in (-30, -15, 0, 15, 30)]
        else:
            return ToolResult.error("kind must be complementary, analogous, "
                                    "triadic, tetradic or shades.")
        return ToolResult.text("\n".join(_hsl_to_hex(*x) for x in hs),
                               colors=[_hsl_to_hex(*x) for x in hs])


class ColorPlugin(Plugin):
    id = "color"
    name = "Colors"
    icon = ft.Icons.PALETTE
    description = ("Hex/rgb/hsl conversion, WCAG contrast checking and "
                   "palette generation for designers.")
    version = "1.0.0"

    def tools(self):
        return [_ColorInfo(), _ColorContrast(), _ColorPalette()]


# ================================================================ notes plugin
class _NoteAdd(Tool):
    name = "note_add"
    description = ("Save a persistent note (available in EVERY chat, "
                   "unlike workspace files). Returns its id.")
    params = (ToolParam("text", "string", "The note content"),
              ToolParam("title", "string", "Short title", required=False))

    def run(self, ctx, text="", title="", **kw):
        t = str(text or "").strip()
        if not t:
            return ToolResult.error("The note is empty.")
        notes = _pdata_load(ctx.app, "notes", [])
        if not isinstance(notes, list):
            notes = []
        note = {"id": uuid.uuid4().hex[:6], "title": str(title or "")[:60],
                "text": t[:4000], "ts": time.time()}
        notes.append(note)
        if not _pdata_save(ctx.app, "notes", notes):
            return ToolResult.error("Couldn't save the note.")
        return ToolResult.text(f"Saved note [{note['id']}] "
                               f"{('— ' + note['title']) if note['title'] else ''}",
                               id=note["id"])


class _NoteList(Tool):
    name = "note_list"
    description = "List all saved notes (newest last)."

    def run(self, ctx, **kw):
        notes = _pdata_load(ctx.app, "notes", [])
        if not isinstance(notes, list) or not notes:
            return ToolResult.text("No notes saved yet.")
        lines = [f"[{n.get('id')}] {n.get('title') or (n.get('text', '')[:50] + '…')}"
                 for n in notes[-30:]]
        return ToolResult.text("\n".join(lines))


class _NoteSearch(Tool):
    name = "note_search"
    description = "Search notes by keyword."
    params = (ToolParam("query", "string", "Keyword"),)

    def run(self, ctx, query="", **kw):
        q = str(query or "").strip().lower()
        if not q:
            return ToolResult.error("Give a keyword.")
        notes = _pdata_load(ctx.app, "notes", [])
        hits = [n for n in (notes if isinstance(notes, list) else [])
                if q in str(n.get("title", "")).lower()
                or q in str(n.get("text", "")).lower()]
        if not hits:
            return ToolResult.text(f"No notes match '{query}'.")
        return ToolResult.text("\n\n".join(
            f"[{n.get('id')}] {n.get('title', '')}\n{n.get('text', '')[:600]}"
            for n in hits))


class _NoteDelete(Tool):
    name = "note_delete"
    description = "Delete a saved note by its id."
    danger = True
    params = (ToolParam("id", "string", "Note id from note_list"),)

    def run(self, ctx, id="", **kw):
        notes = _pdata_load(ctx.app, "notes", [])
        if not isinstance(notes, list):
            notes = []
        nid = str(id or "").strip().lower()
        keep = [n for n in notes if str(n.get("id", "")).lower() != nid]
        if len(keep) == len(notes):
            return ToolResult.error(f"No note with id '{id}'.")
        _pdata_save(ctx.app, "notes", keep)
        return ToolResult.text(f"Deleted note [{nid}].")


class NotesPlugin(Plugin):
    id = "notes"
    name = "Notes"
    icon = ft.Icons.STICKY_NOTE_2
    description = ("Persistent notes shared across all chats — save, list, "
                   "search, delete.")
    version = "1.0.0"

    def tools(self):
        return [_NoteAdd(), _NoteList(), _NoteSearch(), _NoteDelete()]


# ================================================================ todos plugin
class _TodoAdd(Tool):
    name = "todo_add"
    description = ("Add a to-do item (persistent, shared across chats). "
                   "priority: low | normal | high.")
    params = (ToolParam("text", "string", "What to do"),
              ToolParam("priority", "string", "low | normal | high",
                        required=False))

    def run(self, ctx, text="", priority="normal", **kw):
        t = str(text or "").strip()
        if not t:
            return ToolResult.error("The to-do is empty.")
        pr = str(priority or "normal").strip().lower()
        if pr not in ("low", "normal", "high"):
            pr = "normal"
        todos = _pdata_load(ctx.app, "todos", [])
        if not isinstance(todos, list):
            todos = []
        item = {"id": uuid.uuid4().hex[:6], "text": t[:300], "done": False,
                "priority": pr, "ts": time.time()}
        todos.append(item)
        if not _pdata_save(ctx.app, "todos", todos):
            return ToolResult.error("Couldn't save the to-do.")
        return ToolResult.text(f"Added [{item['id']}] ({pr}) {t}",
                               id=item["id"])


class _TodoList(Tool):
    name = "todo_list"
    description = "List to-do items. status: open | done | all (default open)."
    params = (ToolParam("status", "string", "open | done | all",
                        required=False),)

    def run(self, ctx, status="open", **kw):
        todos = _pdata_load(ctx.app, "todos", [])
        if not isinstance(todos, list):
            todos = []
        st = str(status or "open").strip().lower()
        if st not in ("open", "done", "all"):
            st = "open"
        rows = []
        for t in todos:
            if st == "open" and t.get("done"):
                continue
            if st == "done" and not t.get("done"):
                continue
            mark = "x" if t.get("done") else " "
            rows.append(f"[{mark}] {t.get('id')} ({t.get('priority', 'normal')}) "
                       f"{t.get('text', '')}")
        if not rows:
            return ToolResult.text(f"No {st} to-dos — nice!")
        return ToolResult.text("\n".join(rows))


class _TodoDone(Tool):
    name = "todo_done"
    description = "Mark a to-do done by id (or reopen it with done=false)."
    params = (ToolParam("id", "string", "To-do id from todo_list"),
              ToolParam("done", "boolean", "Mark done (default true)",
                        required=False))

    def run(self, ctx, id="", done=True, **kw):
        todos = _pdata_load(ctx.app, "todos", [])
        if not isinstance(todos, list):
            todos = []
        tid = str(id or "").strip().lower()
        for t in todos:
            if str(t.get("id", "")).lower() == tid:
                t["done"] = bool(done)
                _pdata_save(ctx.app, "todos", todos)
                state = "done" if done else "reopened"
                return ToolResult.text(f"To-do [{tid}] marked {state}.")
        return ToolResult.error(f"No to-do with id '{id}'.")


class _TodoRemove(Tool):
    name = "todo_remove"
    description = "Delete a to-do item permanently."
    danger = True
    params = (ToolParam("id", "string", "To-do id"),)

    def run(self, ctx, id="", **kw):
        todos = _pdata_load(ctx.app, "todos", [])
        if not isinstance(todos, list):
            todos = []
        tid = str(id or "").strip().lower()
        keep = [t for t in todos if str(t.get("id", "")).lower() != tid]
        if len(keep) == len(todos):
            return ToolResult.error(f"No to-do with id '{id}'.")
        _pdata_save(ctx.app, "todos", keep)
        return ToolResult.text(f"Removed to-do [{tid}].")


class _TodoClear(Tool):
    name = "todo_clear_done"
    description = "Delete every finished to-do at once."
    danger = True

    def run(self, ctx, **kw):
        todos = _pdata_load(ctx.app, "todos", [])
        if not isinstance(todos, list):
            todos = []
        n = sum(1 for t in todos if t.get("done"))
        if not n:
            return ToolResult.text("Nothing to clear — no done to-dos.")
        _pdata_save(ctx.app, "todos", [t for t in todos if not t.get("done")])
        return ToolResult.text(f"Cleared {n} finished to-do{'s' if n != 1 else ''}.")


class TodosPlugin(Plugin):
    id = "todos"
    name = "To-do list"
    icon = ft.Icons.CHECKLIST
    description = ("Persistent to-do items: add, list, finish, reopen, "
                   "clear — shared across all chats.")
    version = "1.0.0"

    def tools(self):
        return [_TodoAdd(), _TodoList(), _TodoDone(), _TodoRemove(), _TodoClear()]


# ============================================================ reminders plugin
class _RemAdd(Tool):
    name = "reminder_add"
    description = ("Schedule a reminder as a message the app sends to "
                   "THIS chat. Accepts '18:00', 'tomorrow 09:00' as "
                   "'2026-12-23 09:00', etc. Fires while the app is open "
                   "and catches up on launch.")
    params = (ToolParam("when", "string", "Date-time, e.g. 2026-12-23 09:00 or 18:30"),
              ToolParam("text", "string", "What to remind"))

    def run(self, ctx, when="", text="", **kw):
        ep = _parse_dt(when)
        if ep is None:
            return ToolResult.error("Couldn't read that time. Use "
                                    "2026-12-23 09:00 or 18:30.")
        chat = getattr(ctx, "chat", None)
        chat_id = getattr(chat, "id", "") if chat is not None else ""
        if not chat_id:
            return ToolResult.error("No current chat to deliver the "
                                    "reminder to.")
        sch = Schedule(id=uuid.uuid4().hex, chat_id=chat_id,
                       message=f"⏰ Reminder: {str(text or '').strip()[:500]}",
                       kind="once", at=ep)
        try:
            ctx.app.store.upsert_schedule(sch)
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Couldn't save the reminder: {ex}")
        when_txt = _dt.datetime.fromtimestamp(ep).strftime("%Y-%m-%d %H:%M")
        return ToolResult.text(f"Reminder set for {when_txt} in this chat.",
                               at=ep)


class _RemList(Tool):
    name = "reminder_list"
    description = "List upcoming reminders/schedules for this chat."

    def run(self, ctx, **kw):
        chat = getattr(ctx, "chat", None)
        chat_id = getattr(chat, "id", "") if chat is not None else ""
        try:
            items = ctx.app.store.load_schedules()
        except Exception:  # noqa: BLE001
            items = []
        rows = []
        for s in items:
            if not s.enabled or s.done:
                continue
            if s.chat_id != chat_id:
                continue
            when = _dt.datetime.fromtimestamp(s.next_run() or s.at)
            rows.append(f"{s.id[:6]} — {when.strftime('%Y-%m-%d %H:%M')} — "
                        f"{s.message[:70]}")
        if not rows:
            return ToolResult.text("No upcoming reminders in this chat.")
        return ToolResult.text("\n".join(rows))


class _RemRemove(Tool):
    name = "reminder_remove"
    description = "Delete a reminder by its id (first 6 chars shown in reminder_list)."
    danger = True
    params = (ToolParam("id", "string", "Reminder id"),)

    def run(self, ctx, id="", **kw):
        rid = str(id or "").strip().lower()
        if not rid:
            return ToolResult.error("Give the reminder id.")
        try:
            schedules = ctx.app.store.load_schedules()
            match = [x for x in schedules if x.id.lower().startswith(rid)]
            if not match:
                return ToolResult.error(f"No reminder starts with '{id}'.")
            ctx.app.store.delete_schedule(match[0].id)
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Couldn't remove: {ex}")
        return ToolResult.text(f"Removed reminder {match[0].id[:6]}.")


class RemindersPlugin(Plugin):
    id = "reminders"
    name = "Reminders"
    icon = ft.Icons.ALARM
    description = ("Timed reminders delivered as messages in this chat — "
                   "powered by the app's scheduler (fires while the app "
                   "is open, catches up on launch).")
    version = "1.0.0"

    def tools(self):
        return [_RemAdd(), _RemList(), _RemRemove()]


# ============================================================= weather plugin
class _WeatherNow(Tool):
    name = "weather"
    description = ("Current weather + today/tomorrow forecast for a city "
                   "(free wttr.in service). e.g. weather in Isfahan.")
    params = (ToolParam("location", "string", "City name"),)

    def run(self, ctx, location="", **kw):
        loc = urllib.parse.quote(str(location or "").strip())
        if not loc:
            return ToolResult.error("Which city?")
        st, j = _http_json(f"https://wttr.in/{loc}?format=j1", timeout=15)
        if st != 200 or not isinstance(j, dict) or "current_condition" not in j:
            return ToolResult.error(f"Weather service said HTTP {st} — try "
                                    "a bigger nearby city name in English.")
        cur = (j.get("current_condition") or [{}])[0]
        desc = ""
        try:
            desc = ((cur.get("weatherDesc") or [{}])[0].get("value") or "").strip()
        except Exception:  # noqa: BLE001
            pass
        area = ""
        try:
            area = ((j.get("nearest_area") or [{}])[0]
                    .get("areaName", [{}])[0].get("value", ""))
        except Exception:  # noqa: BLE001
            pass
        lines = [
            f"{area or location} now: {cur.get('temp_C')}°C "
            f"(feels {cur.get('FeelsLikeC')}°C), {desc}, humidity "
            f"{cur.get('humidity')}%, wind {cur.get('windspeedKmph')} km/h"]
        for i, day in enumerate((j.get("weather") or [])[:2]):
            date_txt = day.get("date", "")
            label = "Today" if i == 0 else "Tomorrow"
            lines.append(f"{label} ({date_txt}): {day.get('mintempC')}–"
                         f"{day.get('maxtempC')}°C, chance of rain "
                         f"{max(int(x.get('chanceofrain', 0)) for x in day.get('hourly', [{'chanceofrain': '0'}]) if isinstance(x, dict))}%")
        return ToolResult.text("\n".join(lines))


class WeatherPlugin(Plugin):
    id = "weather"
    name = "Weather"
    icon = ft.Icons.CLOUD
    description = "Current conditions and 2-day forecast for any city."
    version = "1.0.0"

    def tools(self):
        return [_WeatherNow()]


# ================================================================ news plugin
class _NewsSearch(Tool):
    name = "news_search"
    description = ("Latest news headlines for a topic (Google News RSS, "
                   "free). Returns title, source, time and link per item.")
    params = (ToolParam("query", "string", "Topic, e.g. AI or football"),
              ToolParam("limit", "number", "Items 1-10 (default 5)",
                        required=False))

    def run(self, ctx, query="", limit=5, **kw):
        import xml.etree.ElementTree as _ET
        q = str(query or "").strip()
        if not q:
            return ToolResult.error("Which topic?")
        try:
            n = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            n = 5
        url = ("https://news.google.com/rss/search?q="
               + urllib.parse.quote(q) + "&hl=en-US&gl=US&ceid=US:en")
        st, raw = _http_bytes(url, timeout=15)
        if st != 200:
            return ToolResult.error(f"News service said HTTP {st}.")
        try:
            root = _ET.fromstring(raw.decode("utf-8", "replace"))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Couldn't parse the feed: {ex}")
        items = []
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            when = (it.findtext("pubDate") or "").strip()
            src = (it.findtext("source") or "").strip()
            if title:
                items.append(f"{title}\n  {src} · {when[:22]} · {link}")
            if len(items) >= n:
                break
        if not items:
            return ToolResult.text(f"No recent news for '{query}'.")
        return ToolResult.text("\n\n".join(items))


class NewsPlugin(Plugin):
    id = "news"
    name = "News"
    icon = ft.Icons.NEWSPAPER
    description = "Search the latest headlines on any topic (Google News RSS)."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_NewsSearch()]


# ============================================================ wikipedia plugin
class _WikiSearch(Tool):
    name = "wiki_search"
    description = "Find Wikipedia articles matching a topic."
    params = (ToolParam("query", "string", "Search words"),)

    def run(self, ctx, query="", **kw):
        q = str(query or "").strip()
        if not q:
            return ToolResult.error("Search for what?")
        url = ("https://en.wikipedia.org/w/api.php?action=query&list=search"
               "&srsearch=" + urllib.parse.quote(q) +
               "&format=json&srlimit=8")
        st, j = _http_json(url)
        hits = (j.get("query", {}).get("search", [])
                if isinstance(j, dict) else [])
        if st != 200 or not hits:
            return ToolResult.text(f"No Wikipedia results for '{query}'.")
        return ToolResult.text("\n".join(
            f"{h.get('title')} — https://en.wikipedia.org/wiki/"
            + urllib.parse.quote(str(h.get("title", "")).replace(" ", "_"))
            for h in hits))


class _WikiSummary(Tool):
    name = "wiki_summary"
    description = ("Read the summary of a Wikipedia topic (first ~2 "
                   "paragraphs). Use wiki_search first if unsure of the "
                   "exact title.")
    params = (ToolParam("topic", "string", "Article title"),)

    def run(self, ctx, topic="", **kw):
        t = str(topic or "").strip()
        if not t:
            return ToolResult.error("Which topic?")
        title = urllib.parse.quote(t.replace(" ", "_"))
        st, j = _http_json(
            "https://en.wikipedia.org/api/rest_v1/page/summary/" + title)
        if st == 200 and isinstance(j, dict) and j.get("type") == "standard":
            extract = str(j.get("extract") or "").strip()
            if extract:
                return ToolResult.text(
                    extract[:1400],
                    url=j.get("content_urls", {}).get("desktop", {})
                    .get("page", ""))
        if st in (403, 429):
            # REST endpoint blocked on this network — the action API often
            # still answers from a different rate pool
            st2, j2 = _http_json(
                "https://en.wikipedia.org/w/api.php?action=query&format=json"
                "&prop=extracts&exintro=1&explaintext=1&redirects=1&titles="
                + title)
            pages = ((j2 or {}).get("query", {}).get("pages", {})
                     if isinstance(j2, dict) else {})
            for _pid, page in pages.items():
                extract = str(page.get("extract") or "").strip()
                if extract:
                    return ToolResult.text(extract[:1400],
                                           url="https://en.wikipedia.org/wiki/" + title)
            if st == 403:
                return ToolResult.error("Wikipedia is blocking this "
                                        "network right now — try again "
                                        "later.")
        if st == 404 or (isinstance(j, dict) and
                         j.get("type", "").endswith("not_found")):
            return ToolResult.error(f"No Wikipedia article named '{t}'.")
        if st != 200:
            return ToolResult.error(f"Wikipedia said HTTP {st}.")
        extract = str((j or {}).get("extract") or "").strip() if isinstance(j, dict) else ""
        if not extract:
            return ToolResult.error(f"No summary for '{t}'.")
        return ToolResult.text(extract[:1400])


class WikipediaPlugin(Plugin):
    id = "wikipedia"
    name = "Wikipedia"
    icon = ft.Icons.MENU_BOOK
    description = "Search and read Wikipedia summaries."
    version = "1.0.0"

    def tools(self):
        return [_WikiSearch(), _WikiSummary()]


# ============================================================ dictionary plugin
class _Define(Tool):
    name = "define"
    description = ("English word: phonetics, meanings, example and up to "
                   "5 synonyms (Free Dictionary API).")
    params = (ToolParam("word", "string", "English word"),)

    def run(self, ctx, word="", **kw):
        w = str(word or "").strip().lower()
        if not w:
            return ToolResult.error("Which word?")
        st, j = _http_json("https://api.dictionaryapi.dev/api/v2/entries/en/"
                           + urllib.parse.quote(w))
        if st == 404 or not isinstance(j, list) or not j:
            return ToolResult.error(f"'{word}' isn't in the dictionary "
                                    "(English only).")
        entry = j[0]
        phon = (entry.get("phonetic") or
                next((p.get("text") for p in entry.get("phonetics", [])
                      if p.get("text")), ""))
        out = [f"{entry.get('word', w)} {phon}".strip()]
        syns = []
        for mean in entry.get("meanings", [])[:3]:
            pos = mean.get("partOfSpeech", "")
            for d in mean.get("definitions", [])[:2]:
                line = f"({pos}) {d.get('definition', '')}"
                if d.get("example"):
                    line += f" — \"{d['example']}\""
                out.append(line)
            for syn in mean.get("synonyms", [])[:5]:
                syns.append(syn)
        if syns:
            out.append("Synonyms: " + ", ".join(list(dict.fromkeys(syns))[:8]))
        return ToolResult.text("\n".join(out))


class DictionaryPlugin(Plugin):
    id = "dictionary"
    name = "Dictionary"
    icon = ft.Icons.SPELLCHECK
    description = "English definitions, phonetics, examples and synonyms."
    version = "1.0.0"

    def tools(self):
        return [_Define()]


# ============================================================ translate plugin
class _Translate(Tool):
    name = "translate"
    description = ("Translate text between languages (MyMemory, free). "
                   "Language codes like en, fa, fr, de, es, ar, tr. "
                   "e.g. translate 'good morning' from en to fa.")
    params = (ToolParam("text", "string", "Text to translate"),
              ToolParam("to", "string", "Target language code, e.g. fa"),
              ToolParam("source", "string", "Source code (default en)",
                        required=False))

    def run(self, ctx, text="", to="", source="en", **kw):
        t = str(text or "").strip()[:500]
        src = str(source or "en").strip().lower() or "en"
        dst = str(to or "").strip().lower()
        if not t:
            return ToolResult.error("What should I translate?")
        if not dst:
            return ToolResult.error("Target language code missing (fa, en, fr…).")
        url = ("https://api.mymemory.translated.net/get?q="
               + urllib.parse.quote(t) + f"&langpair={src}|{dst}")
        st, j = _http_json(url, timeout=15)
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error(f"Translator said HTTP {st}.")
        data = j.get("responseData", {}) or {}
        translated = str(data.get("translatedText") or "").strip()
        if not translated or "MYMEMORY WARNING" in translated.upper():
            return ToolResult.error(f"Couldn't translate to '{to}' — check "
                                    "the language codes.")
        return ToolResult.text(f"{src} → {dst}: {translated}")


class TranslatePlugin(Plugin):
    id = "translate"
    name = "Translate"
    icon = ft.Icons.TRANSLATE
    description = "Translate text between ~30 languages (free MyMemory API)."
    version = "1.0.0"

    def tools(self):
        return [_Translate()]


# ============================================================ currency plugin
class _CurConvert(Tool):
    name = "currency_convert"
    description = ("Convert money using live ECB rates (frankfurter.app): "
                   "currency_convert 100 usd to eur.")
    params = (ToolParam("amount", "string", "Amount"),
              ToolParam("from_cur", "string", "3-letter code, e.g. USD"),
              ToolParam("to_cur", "string", "3-letter code, e.g. EUR"))

    def run(self, ctx, amount="", from_cur="", to_cur="", **kw):
        v = _pnum(amount)
        if v is None:
            return ToolResult.error(f"'{amount}' is not a number.")
        f = str(from_cur or "").strip().upper()
        t = str(to_cur or "").strip().upper()
        if len(f) != 3 or len(t) != 3:
            return ToolResult.error("Use 3-letter codes: USD, EUR, IRR…")
        st, j = _http_json("https://api.frankfurter.app/latest?amount="
                           f"{v}&from={f}&to={t}")
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error(f"Rate service said HTTP {st} — check "
                                    "the currency codes.")
        rate = (j.get("rates") or {}).get(t)
        if rate is None:
            return ToolResult.error(f"No rate for {f} → {t} (ECB covers "
                                    "~30 major currencies).")
        return ToolResult.text(f"{v:,.2f} {f} = {rate:,.2f} {t} "
                               f"(ECB {j.get('date', '?')})", rate=rate)


class _CurRates(Tool):
    name = "currency_rates"
    description = "Live rates of one base currency vs the majors (ECB)."
    params = (ToolParam("base", "string", "3-letter code (default USD)",
                        required=False),)

    def run(self, ctx, base="USD", **kw):
        b = str(base or "USD").strip().upper()
        if len(b) != 3:
            b = "USD"
        st, j = _http_json(f"https://api.frankfurter.app/latest?from={b}")
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error(f"Rate service said HTTP {st}.")
        rates = j.get("rates") or {}
        if not rates:
            return ToolResult.error("No rates returned.")
        lines = [f"1 {b} (ECB {j.get('date', '?')}):"] + [
            f"  {k} {v:,.4f}" for k, v in sorted(rates.items())]
        return ToolResult.text("\n".join(lines))


class CurrencyPlugin(Plugin):
    id = "currency"
    name = "Currency"
    icon = ft.Icons.ATTACH_MONEY
    description = ("Live foreign-exchange conversion (ECB reference "
                   "rates) — USD, EUR, GBP, JPY, CNY and ~30 majors.")
    version = "1.0.0"

    def tools(self):
        return [_CurConvert(), _CurRates()]


# =============================================================== crypto plugin
_COIN_IDS = {"btc": "bitcoin", "eth": "ethereum", "sol": "solana",
             "doge": "dogecoin", "xrp": "ripple", "ada": "cardano",
             "bnb": "binancecoin", "ton": "the-open-network",
             "usdt": "tether", "trx": "tron", "dot": "polkadot",
             "ltc": "litecoin", "matic": "matic-network"}


class _CryptoPrice(Tool):
    name = "crypto_price"
    description = ("Live crypto price + 24h change (CoinGecko). "
                   "crypto_price btc in usd.")
    params = (ToolParam("coin", "string", "Symbol or id, e.g. btc or bitcoin"),
              ToolParam("currency", "string", "usd / eur / irrt…",
                        required=False))

    def run(self, ctx, coin="", currency="usd", **kw):
        c = str(coin or "").strip().lower()
        cur = str(currency or "usd").strip().lower() or "usd"
        if not c:
            return ToolResult.error("Which coin?")
        cid = _COIN_IDS.get(c, c)
        st, j = _http_json("https://api.coingecko.com/api/v3/simple/price"
                           f"?ids={cid}&vs_currencies={cur}"
                           "&include_24hr_change=true")
        data = (j or {}).get(cid) if isinstance(j, dict) else None
        if st != 200 or not data:
            return ToolResult.error(f"No price for '{coin}' (HTTP {st}).")
        price = data.get(cur)
        chg = data.get(f"{cur}_24h_change")
        if price is None:
            return ToolResult.error(f"No {cur.upper()} price for {coin}.")
        arrow = "↑" if (chg or 0) >= 0 else "↓"
        return ToolResult.text(
            f"{cid} ({coin}): {price:,.6f} {cur.upper()}  24h {arrow} "
            f"{abs(chg or 0):.2f}%", price=price)


class _CryptoTop(Tool):
    name = "crypto_top"
    description = "Top 10 coins by market cap with price and 24h change."

    def run(self, ctx, **kw):
        st, j = _http_json("https://api.coingecko.com/api/v3/coins/markets"
                           "?vs_currency=usd&order=market_cap_desc&per_page=10"
                           "&sparkline=false")
        if st != 200 or not isinstance(j, list):
            return ToolResult.error(f"CoinGecko said HTTP {st}.")
        lines = []
        for i, c in enumerate(j, 1):
            arrow = "↑" if (c.get("price_change_percentage_24h") or 0) >= 0 else "↓"
            lines.append(f"{i}. {c.get('name')} ({(c.get('symbol') or '').upper()}) "
                         f"${c.get('current_price'):,.4f} 24h {arrow} "
                         f"{abs(c.get('price_change_percentage_24h') or 0):.2f}%")
        return ToolResult.text("\n".join(lines))


class CryptoPlugin(Plugin):
    id = "crypto"
    name = "Crypto prices"
    icon = ft.Icons.CURRENCY_BITCOIN
    description = "Live crypto prices and the top-10 board (CoinGecko)."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_CryptoPrice(), _CryptoTop()]


# =================================================================== qr plugin
class _QrMake(Tool):
    name = "qr_make"
    description = ("Generate a QR code PNG in this chat's workspace "
                   "(links, wifi, text…). It appears in the Files sheet.")
    params = (ToolParam("data", "string", "Content to encode"),
              ToolParam("name", "string", "File name (default qr.png)",
                        required=False),
              ToolParam("size", "number", "Pixels 150-800 (default 300)",
                        required=False))

    def run(self, ctx, data="", name="qr.png", size=300, **kw):
        d = str(data or "").strip()
        if not d:
            return ToolResult.error("What should the QR contain?")
        nm = str(name or "qr.png").strip() or "qr.png"
        if not nm.lower().endswith(".png"):
            nm += ".png"
        target = _ws_safe_path(ctx.ws_root, nm)
        if target is None:
            return ToolResult.error("That file name is not allowed.")
        try:
            sz = max(150, min(800, int(size)))
        except (TypeError, ValueError):
            sz = 300
        url = ("https://api.qrserver.com/v1/create-qr-code/?size="
               f"{sz}x{sz}&data=" + urllib.parse.quote(d, safe=""))
        st, blob = _http_bytes(url, timeout=25)
        if st != 200 or not blob or len(blob) < 100:
            return ToolResult.error(f"QR service said HTTP {st}.")
        if len(blob) > 1_500_000:
            return ToolResult.error("QR image too large.")
        try:
            target.write_bytes(blob)
        except OSError as ex:
            return ToolResult.error(f"Couldn't save: {ex}")
        return ToolResult.text(
            f"QR saved to this chat's workspace as {target.name} "
            f"({len(blob):,} B) — open it with the 📂 Files button.")


class QrPlugin(Plugin):
    id = "qr"
    name = "QR codes"
    icon = ft.Icons.QR_CODE_2
    description = "Generate QR codes (saved as PNG in the chat workspace)."
    version = "1.0.0"

    def tools(self):
        return [_QrMake()]


# ================================================================== geo plugin
class _Geocode(Tool):
    name = "geocode"
    description = ("Find a place's coordinates (OpenStreetMap). Returns "
                   "the full address, lat/lon and a map link.")
    params = (ToolParam("place", "string", "Address, city or landmark"),)

    def run(self, ctx, place="", **kw):
        q = str(place or "").strip()
        if not q:
            return ToolResult.error("Which place?")
        st, j = _http_json("https://nominatim.openstreetmap.org/search?q="
                           + urllib.parse.quote(q) + "&format=json&limit=1",
                           headers={"Accept-Language": "en"})
        if st != 200 or not isinstance(j, list):
            return ToolResult.error(f"Geocoder said HTTP {st} — try a "
                                    "clearer place name.")
        if not j:
            return ToolResult.error(f"Couldn't find '{place}'.")
        hit = j[0]
        lat, lon = hit.get("lat", ""), hit.get("lon", "")
        link = (f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}"
                f"#map=14/{lat}/{lon}")
        return ToolResult.text(
            f"{hit.get('display_name', q)}\n"
            f"lat {lat}, lon {lon}\nMap: {link}",
            lat=lat, lon=lon, link=link)


class GeoPlugin(Plugin):
    id = "geo"
    name = "Maps & places"
    icon = ft.Icons.MAP
    description = ("Look up any place's coordinates and a map link "
                   "(OpenStreetMap).")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_Geocode()]


# ================================================================== http plugin
class _HttpRequest(Tool):
    name = "http_request"
    description = ("Raw HTTP request to any URL (like a mini Postman): "
                   "GET/POST/PUT/DELETE/PATCH. Non-GET methods need the "
                   "user's OK. Returns status, content type and first "
                   "2000 chars of the body.")
    danger = True            # base rule; GET is downgraded at runtime
    params = (ToolParam("url", "string", "Full http(s) URL"),
              ToolParam("method", "string", "GET/POST/PUT/DELETE/PATCH",
                        required=False),
              ToolParam("body", "string", "Request body (JSON/text)",
                        required=False),
              ToolParam("headers_json", "string",
                        'Headers as JSON, e.g. {"Authorization": "…"}',
                        required=False))

    def run(self, ctx, url="", method="GET", body="", headers_json="", **kw):
        u = str(url or "").strip()
        if not _ok_url(u):
            return ToolResult.error("Only http(s) URLs are allowed.")
        meth = str(method or "GET").strip().upper()
        if meth not in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"):
            meth = "GET"
        hdrs = {"User-Agent": f"{APP_NAME}/{APP_VERSION}"}
        if headers_json:
            try:
                extra = json.loads(headers_json)
                if isinstance(extra, dict):
                    hdrs.update({str(k): str(v) for k, v in extra.items()})
            except ValueError:
                return ToolResult.error("headers_json isn't valid JSON.")
        data = body.encode("utf-8") if (body and meth != "GET") else None
        if data is not None:
            hdrs["Content-Type"] = hdrs.get("Content-Type",
                                            "application/json")
        req = urllib.request.Request(u, data=data, method=meth, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read(300_000)
                ctype = r.headers.get("content-type", "?")
                status = r.status
        except urllib.error.HTTPError as e:
            try:
                raw = e.read()[:300_000]
            except Exception:  # noqa: BLE001
                raw = b""
            ctype = (e.headers or {}).get("content-type", "?")
            status = e.code
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Request failed: {ex}")
        text = raw.decode("utf-8", "replace")
        return ToolResult.text(
            f"HTTP {status} · {ctype}\n\n{text[:2000]}"
            + ("\n…(truncated)" if len(text) > 2000 else ""),
            status=status)


class HttpPlugin(Plugin):
    id = "http"
    name = "HTTP tester"
    icon = ft.Icons.LAN
    description = ("Raw HTTP requests to any URL — status, headers, body. "
                   "GET is safe; other methods ask first.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_HttpRequest()]


# =============================================================== shorten plugin
class _ShortenUrl(Tool):
    name = "shorten_url"
    description = "Shorten a long URL with is.gd (e.g. for sharing)."
    params = (ToolParam("url", "string", "The long URL"),)

    def run(self, ctx, url="", **kw):
        u = str(url or "").strip()
        if not u:
            return ToolResult.error("Which URL?")
        if not _ok_url(u):
            if "." in u and " " not in u:
                u = "https://" + u
            else:
                return ToolResult.error("That doesn't look like a URL.")
        st, j = _http_json("https://is.gd/create.php?format=json&url="
                           + urllib.parse.quote(u, safe=""))
        short = (j or {}).get("shorturl") if isinstance(j, dict) else None
        if st != 200 or not short:
            return ToolResult.error(f"Shortener said HTTP {st}.")
        return ToolResult.text(f"{u}\n→ {short}", short=short)


class ShortenPlugin(Plugin):
    id = "shorten"
    name = "URL shortener"
    icon = ft.Icons.LINK
    description = "Turn long links into short is.gd links."
    version = "1.0.0"

    def tools(self):
        return [_ShortenUrl()]


# ==================================================== v1.8 · personal productivity
# ------------------------------------------------------------- calendars plugin
JALALI_MONTHS = ("Farvardin", "Ordibehesht", "Khordad", "Tir", "Mordad",
                "Shahrivar", "Mehr", "Aban", "Azar", "Dey", "Bahman",
                "Esfand")
HIJRI_MONTHS = ("Muharram", "Safar", "Rabi I", "Rabi II", "Jumada I",
                "Jumada II", "Rajab", "Shaban", "Ramadan", "Shawwal",
                "Dhu al-Qidah", "Dhu al-Hijjah")


def _g2j(gy: int, gm: int, gd: int):
    """Gregorian → Jalali (33-year cycle algorithm; exact 1925-2254)."""
    g_dm = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    gy2 = gy + 1 if gm > 2 else gy
    days = (355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100
            + (gy2 + 399) // 400 + gd + g_dm[gm - 1])
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm, jd = 1 + days // 31, 1 + days % 31
    else:
        jm, jd = 7 + (days - 186) // 30, 1 + (days - 186) % 30
    return jy, jm, jd


def _j2g(jy: int, jm: int, jd: int):
    """Jalali → Gregorian (inverse of _g2j)."""
    jy += 1595
    days = (-355668 + 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4
            + jd + ((jm - 1) * 31 if jm < 7 else 186 + (jm - 7) * 30))
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    leap = (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0
    months = (31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    gm = 0
    while gd > months[gm]:
        gd -= months[gm]
        gm += 1
    return gy, gm + 1, gd


def _jd_greg(y: int, m: int, d: int) -> int:
    a = (14 - m) // 12
    y2 = y + 4800 - a
    m2 = m + 12 * a - 3
    return (d + (153 * m2 + 2) // 5 + 365 * y2 + y2 // 4
            - y2 // 100 + y2 // 400 - 32045)


def _greg_jd(jd: int):
    a = jd + 32044
    b = (4 * a + 3) // 146097
    c = a - (146097 * b) // 4
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    return (100 * b + d - 4800 + m // 10,
            m + 3 - 12 * (m // 10),
            e - (153 * m + 2) // 5 + 1)


def _g2h(gy: int, gm: int, gd: int):
    """Gregorian → Hijri, tabular (Kuwaiti) algorithm — approximate
    (±1 day vs Umm al-Qura / local moon sighting)."""
    jd = _jd_greg(gy, gm, gd)
    l0 = jd - 1948440 + 10632
    n = (l0 - 1) // 10631
    l = l0 - 10631 * n + 354
    j = ((10985 - l) // 5316) * ((50 * l) // 17719) \
        + (l // 5670) * ((43 * l) // 15238)
    l = (l - ((30 - j) // 15) * ((17719 * j) // 50)
         - (j // 16) * ((15238 * j) // 43) + 29)
    hm = (24 * l) // 709
    hd = l - (709 * hm) // 24
    hy = 30 * n + j - 30
    return hy, hm, hd


def _h2g(hy: int, hm: int, hd: int):
    jd = ((11 * hy + 3) // 30 + 354 * hy + 30 * hm
          - (hm - 1) // 2 + hd + 1948440 - 385)
    return _greg_jd(jd)


def _parse_ymd(text):
    """'2026-12-22' / '1405/10/1' / '22.12.2026' → (y, m, d) or None."""
    parts = re.split(r"[-/.]", str(text or "").strip())
    if len(parts) != 3:
        return None
    try:
        return tuple(int(x) for x in parts)
    except ValueError:
        return None


class _CalConvert(Tool):
    name = "date_convert"
    description = ("Show a date in ALL THREE calendars: Gregorian, "
                   "Persian (Jalali/Shamsi) and Hijri (approximate). "
                   "The source calendar is auto-detected (year ≥ 1600 → "
                   "Gregorian, 1000-1599 → Jalali, < 1000 → Hijri) or "
                   "forced with from_cal.")
    params = (ToolParam("date", "string", "e.g. 2026-12-22 or 1405-10-01"),
              ToolParam("from_cal", "string",
                        "gregorian | jalali | hijri | auto (default)",
                        required=False))

    def run(self, ctx, date="", from_cal="auto", **kw):
        ymd = _parse_ymd(date)
        if ymd is None or ymd[1] < 1 or ymd[1] > 12 or ymd[2] < 1 or ymd[2] > 31:
            return ToolResult.error("Use a date like 2026-12-22 or "
                                    "1405-10-01.")
        y, m, d = ymd
        cal = str(from_cal or "auto").strip().lower()
        if cal not in ("auto", "gregorian", "jalali", "hijri", "shamsi"):
            cal = "auto"
        if cal == "auto":
            if y >= 1600:
                cal = "gregorian"
            elif y >= 1000:
                cal = "jalali"
            else:
                cal = "hijri"
        if cal == "shamsi":
            cal = "jalali"
        try:
            if cal == "gregorian":
                gy, gm, gd = y, m, d
                if y < 1800 or y > 2200:
                    return ToolResult.error("Gregorian year out of range "
                                            "(1800-2200).")
                jy, jm, jd = _g2j(gy, gm, gd)
                hy, hm, hd = _g2h(gy, gm, gd)
            elif cal == "jalali":
                jy, jm, jd = y, m, d
                if jy < 1179 or jy > 1626:
                    return ToolResult.error("Jalali year out of range "
                                            "(1179-1626).")
                gy, gm, gd = _j2g(jy, jm, jd)
                hy, hm, hd = _g2h(gy, gm, gd)
            else:
                hy, hm, hd = y, m, d
                if hy < 1216 or hy > 1648:
                    return ToolResult.error("Hijri year out of range "
                                            "(1216-1648).")
                gy, gm, gd = _h2g(hy, hm, hd)
                jy, jm, jd = _g2j(gy, gm, gd)
        except (ValueError, IndexError):
            return ToolResult.error("That date doesn't exist.")
        wd = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
              "Saturday", "Sunday"][_dt.date(gy, gm, gd).weekday()]
        return ToolResult.text(
            f"Gregorian: {gy}-{gm:02d}-{gd:02d} ({wd})\n"
            f"Jalali (Persian): {jy}-{jm:02d}-{jd:02d} "
            f"{JALALI_MONTHS[jm - 1]}\n"
            f"Hijri (approx.): {hy}-{hm:02d}-{hd:02d} "
            f"{HIJRI_MONTHS[hm - 1]}")


class _CalMonth(Tool):
    name = "calendar_month"
    description = ("Text calendar grid for a month — Gregorian (week "
                   "starts Monday) or Jalali (week starts Saturday).")
    params = (ToolParam("year", "string", "e.g. 2026 or 1405"),
              ToolParam("month", "string", "1-12"),
              ToolParam("calendar", "string", "gregorian | jalali",
                        required=False))

    def run(self, ctx, year="", month="", calendar="gregorian", **kw):
        cal = str(calendar or "gregorian").strip().lower()
        if cal == "shamsi":
            cal = "jalali"
        if cal not in ("gregorian", "jalali"):
            return ToolResult.error("calendar must be gregorian or jalali.")
        try:
            y, mth = int(str(year)), int(str(month))
        except (TypeError, ValueError):
            return ToolResult.error("Year and month must be numbers.")
        if not 1 <= mth <= 12:
            return ToolResult.error("Month must be 1-12.")
        if cal == "gregorian":
            if not 1800 <= y <= 2200:
                return ToolResult.error("Gregorian year out of range.")
            import calendar as _cal
            grid = _cal.monthcalendar(y, mth)
            g_months = ("January", "February", "March", "April", "May",
                        "June", "July", "August", "September", "October",
                        "November", "December")
            title = f"{g_months[mth - 1]} {y}"
            head = "Mo Tu We Th Fr Sa Su"
        else:
            if not 1179 <= y <= 1626:
                return ToolResult.error("Jalali year out of range.")
            gy, gm, gd = _j2g(y, mth, 1)
            days = 31 if mth <= 6 else 30
            if mth == 12:
                ny, nm = (y + 1, 1)
                days = (_jd_greg(*_j2g(ny, 1, 1))
                        - _jd_greg(y, 12, 1))
            first_wd = _dt.date(gy, gm, gd).weekday()      # Mon=0..Sun=6
            sat_offset = (first_wd + 2) % 7                # Sat-first grid
            grid = []
            week = [0] * sat_offset + list(range(1, days + 1))
            while len(week) > 7:
                grid.append(week[:7])
                week = week[7:]
            grid.append(week + [0] * (7 - len(week)))
            grid = [w for w in grid if any(w)]
            title = f"{JALALI_MONTHS[mth - 1]} {y}"
            head = "Sa Su Mo Tu We Th Fr"
        rows = [title, head]
        for wk in grid:
            rows.append(" ".join(f"{d:2d}" if d else "  " for d in wk))
        return ToolResult.text("\n".join(rows))


class _CalAge(Tool):
    name = "age_calc"
    description = "Exact age from a birthdate: years/months/days, days lived, next birthday."
    params = (ToolParam("birthdate", "string", "e.g. 1998-04-15"),)

    def run(self, ctx, birthdate="", **kw):
        ymd = _parse_ymd(birthdate)
        if ymd is None or ymd[0] < 1900:
            return ToolResult.error("Give a birthdate like 1998-04-15.")
        b = _dt.date(*ymd)
        t = _dt.date.today()
        if b > t:
            return ToolResult.error("That birthdate is in the future.")
        years = t.year - b.year - ((t.month, t.day) < (b.month, b.day))
        try:
            had_birthday = t.replace(year=t.year - years)
        except ValueError:        # Feb 29 birthdays
            had_birthday = t.replace(year=t.year - years, day=28)
        days = (t - b).days
        nxt = b.replace(year=t.year)
        if nxt <= t:
            nxt = b.replace(year=t.year + 1)
        return ToolResult.text(
            f"Age: {years} years ({days:,} days lived)\n"
            f"Next birthday: {nxt.strftime('%A, %Y-%m-%d')} "
            f"(in {(nxt - t).days} days)")


class CalendarsPlugin(Plugin):
    id = "calendars"
    name = "Calendars (Jalali & Hijri)"
    icon = ft.Icons.CALENDAR_MONTH
    description = ("Date conversion Gregorian ↔ Persian (Jalali) ↔ Hijri "
                   "(approximate), month calendars and age calculator.")
    version = "1.0.0"

    def tools(self):
        return [_CalConvert(), _CalMonth(), _CalAge()]


# --------------------------------------------------------------- events plugin
class _EventAdd(Tool):
    name = "event_add"
    description = ("Save a future event (birthday, trip, deadline…) with "
                   "its date; events_list shows live day countdowns.")
    params = (ToolParam("name", "string", "What the event is"),
              ToolParam("date", "string", "e.g. 2027-03-21"))

    def run(self, ctx, name="", date="", **kw):
        ymd = _parse_ymd(date)
        if ymd is None:
            return ToolResult.error("Give the date like 2027-03-21.")
        t = str(name or "").strip()
        if not t:
            return ToolResult.error("The event needs a name.")
        events = _pdata_load(ctx.app, "events", [])
        if not isinstance(events, list):
            events = []
        ev = {"id": uuid.uuid4().hex[:6], "name": t[:120],
              "y": ymd[0], "m": ymd[1], "d": ymd[2]}
        events.append(ev)
        if not _pdata_save(ctx.app, "events", events):
            return ToolResult.error("Couldn't save the event.")
        return ToolResult.text(f"Event saved: {t} on {date}", id=ev["id"])


class _EventList(Tool):
    name = "events_list"
    description = "All saved events with days remaining (soonest first)."

    def run(self, ctx, **kw):
        events = _pdata_load(ctx.app, "events", [])
        if not isinstance(events, list) or not events:
            return ToolResult.text("No saved events yet.")
        today = _dt.date.today()
        rows = []
        for ev in sorted(events, key=lambda e: (e.get("y", 0), e.get("m", 0),
                                                e.get("d", 0))):
            try:
                d = _dt.date(int(ev.get("y")), int(ev.get("m")), int(ev.get("d")))
            except (ValueError, TypeError):
                continue
            delta = (d - today).days
            when = ("TODAY" if delta == 0 else
                    f"in {delta} days" if delta > 0 else
                    f"{-delta} days ago")
            rows.append(f"[{ev.get('id')}] {d} — {ev.get('name')} ({when})")
        return ToolResult.text("\n".join(rows) if rows else "No valid events.")


class _EventRemove(Tool):
    name = "event_remove"
    description = "Delete a saved event by id."
    danger = True
    params = (ToolParam("id", "string", "Event id from events_list"),)

    def run(self, ctx, id="", **kw):
        events = _pdata_load(ctx.app, "events", [])
        if not isinstance(events, list):
            events = []
        eid = str(id or "").strip().lower()
        keep = [e for e in events if str(e.get("id", "")).lower() != eid]
        if len(keep) == len(events):
            return ToolResult.error(f"No event with id '{id}'.")
        _pdata_save(ctx.app, "events", keep)
        return ToolResult.text(f"Removed event [{eid}].")


class EventsPlugin(Plugin):
    id = "events"
    name = "Events countdown"
    icon = ft.Icons.EVENT
    description = ("Saved events (birthdays, trips, deadlines) with live "
                   "days-remaining countdowns, shared across chats.")
    version = "1.0.0"

    def tools(self):
        return [_EventAdd(), _EventList(), _EventRemove()]


# --------------------------------------------------------------- habits plugin
class _HabitAdd(Tool):
    name = "habit_add"
    description = "Start tracking a daily habit (e.g. reading, workouts)."
    params = (ToolParam("name", "string", "Habit name"),)

    def run(self, ctx, name="", **kw):
        t = str(name or "").strip()[:60]
        if not t:
            return ToolResult.error("The habit needs a name.")
        habits = _pdata_load(ctx.app, "habits", {})
        if not isinstance(habits, dict):
            habits = {}
        key = t.lower()
        if key in habits:
            return ToolResult.error(f"Already tracking '{t}'.")
        habits[key] = {"name": t, "days": []}
        if not _pdata_save(ctx.app, "habits", habits):
            return ToolResult.error("Couldn't save the habit.")
        return ToolResult.text(f"Now tracking habit: {t}")


class _HabitCheckin(Tool):
    name = "habit_checkin"
    description = ("Mark a habit done for a day (default today). Repeat "
                   "calls for other days are fine.")
    params = (ToolParam("name", "string", "Habit name"),
              ToolParam("date", "string", "YYYY-MM-DD (default today)",
                        required=False))

    def run(self, ctx, name="", date="", **kw):
        habits = _pdata_load(ctx.app, "habits", {})
        if not isinstance(habits, dict):
            habits = {}
        key = str(name or "").strip().lower()
        if key not in habits:
            return ToolResult.error(f"Not tracking '{name}'.")
        d = str(date or "").strip()
        if not d:
            d = _dt.date.today().isoformat()
        ymd = _parse_ymd(d)
        if ymd is None:
            return ToolResult.error("Date should look like 2026-12-22.")
        iso = f"{ymd[0]:04d}-{ymd[1]:02d}-{ymd[2]:02d}"
        if iso not in habits[key]["days"]:
            habits[key]["days"].append(iso)
            habits[key]["days"].sort()
        if not _pdata_save(ctx.app, "habits", habits):
            return ToolResult.error("Couldn't save the check-in.")
        return ToolResult.text(f"✓ {habits[key]['name']} done on {iso}.")


def _habit_streak(days: list) -> int:
    """Consecutive-day streak ending today or yesterday."""
    have = set(days)
    today = _dt.date.today()
    best = 0
    start = today if today.isoformat() in have else today - _dt.timedelta(days=1)
    if start.isoformat() not in have:
        return 0
    while start.isoformat() in have:
        best += 1
        start -= _dt.timedelta(days=1)
    return best


class _HabitLog(Tool):
    name = "habits_log"
    description = "All habits with total check-ins and current streaks."

    def run(self, ctx, **kw):
        habits = _pdata_load(ctx.app, "habits", {})
        if not isinstance(habits, dict) or not habits:
            return ToolResult.text("No habits tracked yet.")
        rows = []
        for h in habits.values():
            days = h.get("days") or []
            streak = _habit_streak(days)
            mark = "🔥" if streak >= 3 else "·"
            rows.append(f"{mark} {h.get('name')}: {len(days)} check-ins, "
                        f"streak {streak} day{'s' if streak != 1 else ''}")
        return ToolResult.text("\n".join(sorted(rows)))


class _HabitRemove(Tool):
    name = "habit_remove"
    description = "Stop tracking a habit (check-in history is deleted)."
    danger = True
    params = (ToolParam("name", "string", "Habit name"),)

    def run(self, ctx, name="", **kw):
        habits = _pdata_load(ctx.app, "habits", {})
        if not isinstance(habits, dict):
            habits = {}
        key = str(name or "").strip().lower()
        if key not in habits:
            return ToolResult.error(f"Not tracking '{name}'.")
        del habits[key]
        _pdata_save(ctx.app, "habits", habits)
        return ToolResult.text(f"Stopped tracking '{name}'.")


class HabitsPlugin(Plugin):
    id = "habits"
    name = "Habit tracker"
    icon = ft.Icons.LOCAL_FIRE_DEPARTMENT
    description = ("Daily habits with check-ins and streak counts — "
                   "reading, workouts, languages, anything.")
    version = "1.0.0"

    def tools(self):
        return [_HabitAdd(), _HabitCheckin(), _HabitLog(), _HabitRemove()]


# ------------------------------------------------------------- expenses plugin
class _ExpAdd(Tool):
    name = "expense_add"
    description = ("Log an expense (amount + category, optional note). "
                   "expense_summary groups by month and category.")
    params = (ToolParam("amount", "string", "How much, e.g. 12.50"),
              ToolParam("category", "string", "e.g. food, transport, rent"),
              ToolParam("note", "string", "Optional note", required=False),
              ToolParam("date", "string", "YYYY-MM-DD (default today)",
                        required=False))

    def run(self, ctx, amount="", category="", note="", date="", **kw):
        v = _pnum(amount)
        if v is None or v <= 0:
            return ToolResult.error("Give a positive amount.")
        cat = str(category or "other").strip().lower()[:24] or "other"
        d = str(date or "").strip() or _dt.date.today().isoformat()
        ymd = _parse_ymd(d)
        if ymd is None:
            return ToolResult.error("Date should look like 2026-12-22.")
        expenses = _pdata_load(ctx.app, "expenses", [])
        if not isinstance(expenses, list):
            expenses = []
        expenses.append({"id": uuid.uuid4().hex[:6], "amount": round(v, 2),
                         "cat": cat, "note": str(note or "")[:120],
                         "date": f"{ymd[0]:04d}-{ymd[1]:02d}-{ymd[2]:02d}"})
        if not _pdata_save(ctx.app, "expenses", expenses):
            return ToolResult.error("Couldn't save the expense.")
        return ToolResult.text(f"Logged {v:,.2f} for {cat} on "
                               f"{expenses[-1]['date']}.")


class _ExpList(Tool):
    name = "expense_list"
    description = "Recent expenses (newest first)."
    params = (ToolParam("limit", "number", "How many (default 15)",
                        required=False),)

    def run(self, ctx, limit=15, **kw):
        expenses = _pdata_load(ctx.app, "expenses", [])
        if not isinstance(expenses, list) or not expenses:
            return ToolResult.text("No expenses logged yet.")
        try:
            n = max(1, min(50, int(limit)))
        except (TypeError, ValueError):
            n = 15
        rows = [f"[{e.get('id')}] {e.get('date')} {e.get('amount'):,.2f} "
                f"{e.get('cat')}{' — ' + e['note'] if e.get('note') else ''}"
                for e in sorted(expenses, key=lambda x: str(x.get("date")),
                                reverse=True)[:n]]
        return ToolResult.text("\n".join(rows))


class _ExpSummary(Tool):
    name = "expense_summary"
    description = ("Totals by category for a month (default this month) "
                   "with budget progress if a budget is set.")
    params = (ToolParam("month", "string", "YYYY-MM (default current)",
                        required=False),)

    def run(self, ctx, month="", **kw):
        expenses = _pdata_load(ctx.app, "expenses", [])
        if not isinstance(expenses, list):
            expenses = []
        mm = str(month or "").strip() or _dt.date.today().strftime("%Y-%m")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", mm):
            return ToolResult.error("Month should look like 2026-12.")
        rows = [e for e in expenses if str(e.get("date", "")).startswith(mm)]
        total = sum(float(e.get("amount", 0)) for e in rows)
        if not rows:
            return ToolResult.text(f"No expenses in {mm}.")
        by_cat = {}
        for e in rows:
            by_cat[e.get("cat", "other")] = by_cat.get(e.get("cat", "other"), 0) + float(e.get("amount", 0))
        lines = [f"{mm}: {len(rows)} expenses, {total:,.2f} total"]
        for cat, amt in sorted(by_cat.items(), key=lambda kv: -kv[1]):
            pct = amt / total * 100 if total else 0
            lines.append(f"  {cat}: {amt:,.2f} ({pct:.0f}%)")
        budget = _pdata_load(ctx.app, "budget", {})
        b = float(budget.get(mm) or 0) if isinstance(budget, dict) else 0
        if b > 0:
            lines.append(f"Budget {b:,.2f}: used {total / b * 100:.0f}%"
                         + ("" if total <= b else " — OVER"))
        return ToolResult.text("\n".join(lines), total=round(total, 2))


class _BudgetSet(Tool):
    name = "budget_set"
    description = "Set a monthly spending budget (used in expense_summary)."
    params = (ToolParam("month", "string", "YYYY-MM (default current)",
                        required=False),
              ToolParam("amount", "string", "Monthly budget"))

    def run(self, ctx, month="", amount="", **kw):
        v = _pnum(amount)
        if v is None or v < 0:
            return ToolResult.error("Give a budget amount.")
        mm = str(month or "").strip() or _dt.date.today().strftime("%Y-%m")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", mm):
            return ToolResult.error("Month should look like 2026-12.")
        budget = _pdata_load(ctx.app, "budget", {})
        if not isinstance(budget, dict):
            budget = {}
        budget[mm] = round(v, 2)
        if not _pdata_save(ctx.app, "budget", budget):
            return ToolResult.error("Couldn't save the budget.")
        return ToolResult.text(f"Budget for {mm} set to {v:,.2f}.")


class ExpensesPlugin(Plugin):
    id = "expenses"
    name = "Expenses & budget"
    icon = ft.Icons.RECEIPT_LONG
    description = ("Log expenses, monthly totals by category, and a "
                   "spending budget with progress.")
    version = "1.0.0"

    def tools(self):
        return [_ExpAdd(), _ExpList(), _ExpSummary(), _BudgetSet()]


# -------------------------------------------------------- subscriptions plugin
class _SubAdd(Tool):
    name = "sub_add"
    description = ("Track a recurring subscription (Netflix, Spotify, "
                   "domains…): name, cost, cycle, optional next-charge date.")
    params = (ToolParam("name", "string", "Subscription name"),
              ToolParam("cost", "string", "Price, e.g. 11.99"),
              ToolParam("cycle", "string", "monthly | yearly | weekly",
                        required=False),
              ToolParam("next_charge", "string",
                        "YYYY-MM-DD of next renewal", required=False))

    def run(self, ctx, name="", cost="", cycle="monthly", next_charge="", **kw):
        v = _pnum(cost)
        if v is None or v <= 0:
            return ToolResult.error("Give the cost.")
        t = str(name or "").strip()[:60]
        if not t:
            return ToolResult.error("The subscription needs a name.")
        cyc = str(cycle or "monthly").strip().lower()
        if cyc not in ("monthly", "yearly", "weekly", "year", "month", "week"):
            cyc = "monthly"
        cyc = {"year": "yearly", "month": "monthly", "week": "weekly"}.get(cyc, cyc)
        subs = _pdata_load(ctx.app, "subs", [])
        if not isinstance(subs, list):
            subs = []
        ymd = _parse_ymd(next_charge) if next_charge else None
        subs.append({"id": uuid.uuid4().hex[:6], "name": t,
                     "cost": round(v, 2), "cycle": cyc,
                     "next": (f"{ymd[0]:04d}-{ymd[1]:02d}-{ymd[2]:02d}"
                              if ymd else "")})
        if not _pdata_save(ctx.app, "subs", subs):
            return ToolResult.error("Couldn't save the subscription.")
        return ToolResult.text(f"Tracking {t} ({v:,.2f} {cyc}).")


class _SubList(Tool):
    name = "subs_list"
    description = "All subscriptions with monthly-equivalent total cost."

    def run(self, ctx, **kw):
        subs = _pdata_load(ctx.app, "subs", [])
        if not isinstance(subs, list) or not subs:
            return ToolResult.text("No subscriptions tracked.")
        monthly = 0.0
        rows = []
        for su in sorted(subs, key=lambda x: str(x.get("name", ""))):
            cost, cyc = float(su.get("cost", 0)), su.get("cycle", "monthly")
            eq = (cost if cyc == "monthly" else
                  cost / 12 if cyc == "yearly" else cost * 4.33)
            monthly += eq
            nxt = f" · renews {su.get('next')}" if su.get("next") else ""
            rows.append(f"[{su.get('id')}] {su.get('name')}: "
                        f"{cost:,.2f} {cyc} ({eq:,.2f}/mo){nxt}")
        rows.append(f"Total: {monthly:,.2f} per month "
                    f"({monthly * 12:,.2f} per year)")
        return ToolResult.text("\n".join(rows), monthly=round(monthly, 2))


class _SubRemove(Tool):
    name = "sub_remove"
    description = "Stop tracking a subscription by id."
    danger = True
    params = (ToolParam("id", "string", "Sub id from subs_list"),)

    def run(self, ctx, id="", **kw):
        subs = _pdata_load(ctx.app, "subs", [])
        if not isinstance(subs, list):
            subs = []
        sid = str(id or "").strip().lower()
        keep = [x for x in subs if str(x.get("id", "")).lower() != sid]
        if len(keep) == len(subs):
            return ToolResult.error(f"No subscription with id '{id}'.")
        _pdata_save(ctx.app, "subs", keep)
        return ToolResult.text(f"Removed subscription [{sid}].")


class SubscriptionsPlugin(Plugin):
    id = "subs"
    name = "Subscriptions"
    icon = ft.Icons.SUBSCRIPTIONS
    description = ("Recurring subscription tracker with monthly-equivalent "
                   "cost and renewal dates.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_SubAdd(), _SubList(), _SubRemove()]


# ------------------------------------------------------------ flashcards plugin
class _CardAdd(Tool):
    name = "card_add"
    description = ("Add a flashcard (front/back) to the default deck. "
                   "Vocabulary, facts, formulas — anything.")
    params = (ToolParam("front", "string", "Question / prompt side"),
              ToolParam("back", "string", "Answer side"))

    def run(self, ctx, front="", back="", **kw):
        f, b = str(front or "").strip(), str(back or "").strip()
        if not f or not b:
            return ToolResult.error("Give both front and back.")
        cards = _pdata_load(ctx.app, "flashcards", [])
        if not isinstance(cards, list):
            cards = []
        cards.append({"id": uuid.uuid4().hex[:6], "front": f[:300],
                      "back": b[:300]})
        if not _pdata_save(ctx.app, "flashcards", cards):
            return ToolResult.error("Couldn't save the card.")
        return ToolResult.text(f"Card saved ({len(cards)} total): {f[:60]}",)


class _CardList(Tool):
    name = "cards_list"
    description = "List all flashcards (front → back)."

    def run(self, ctx, **kw):
        cards = _pdata_load(ctx.app, "flashcards", [])
        if not isinstance(cards, list) or not cards:
            return ToolResult.text("No flashcards saved yet.")
        return ToolResult.text("\n".join(
            f"[{c.get('id')}] {c.get('front')} → {c.get('back')}"
            for c in cards[-40:]))


class _CardsQuiz(Tool):
    name = "cards_quiz"
    description = ("Start a quiz: returns N random questions WITHOUT their "
                   "answers. Ask them one by one; grade each reply with "
                   "card_check.")
    params = (ToolParam("n", "number", "Questions (default 5, max 10)",
                        required=False),)

    def run(self, ctx, n=5, **kw):
        cards = _pdata_load(ctx.app, "flashcards", [])
        if not isinstance(cards, list) or len(cards) < 2:
            return ToolResult.error("Save at least 2 flashcards first "
                                    "(card_add).")
        try:
            k = max(1, min(10, int(n)))
        except (TypeError, ValueError):
            k = 5
        pick = _rnd.sample(cards, min(k, len(cards)))
        rows = [f"Q{i + 1} [id {c.get('id')}]: {c.get('front')}"
                for i, c in enumerate(pick)]
        return ToolResult.text(
            "\n".join(rows)
            + "\nAsk these one at a time; check answers with card_check "
              "— don't reveal them yourself.")


class _CardCheck(Tool):
    name = "card_check"
    description = ("Grade a quiz answer: pass the card id and the user's "
                   "answer; the tool compares against the stored answer.")
    params = (ToolParam("id", "string", "Card id from cards_quiz"),
              ToolParam("user_answer", "string", "What the user replied"))

    def run(self, ctx, id="", user_answer="", **kw):
        cards = _pdata_load(ctx.app, "flashcards", [])
        if not isinstance(cards, list):
            cards = []
        cid = str(id or "").strip().lower()
        card = next((c for c in cards
                     if str(c.get("id", "")).lower() == cid), None)
        if card is None:
            return ToolResult.error(f"No card with id '{id}'.")
        want = str(card.get("back") or "").strip().lower()
        got = str(user_answer or "").strip().lower()
        exact = want == got or re.sub(r"[^a-z0-9]", "", want) == re.sub(r"[^a-z0-9]", "", got)
        verdict = ("✓ Correct!" if exact else
                   f"✗ Not quite — the answer is: {card.get('back')}")
        return ToolResult.text(verdict, correct=exact)


class FlashcardsPlugin(Plugin):
    id = "flashcards"
    name = "Flashcards"
    icon = ft.Icons.STYLE
    description = ("Save flashcards and quiz yourself — questions come "
                   "back without answers, replies are graded against the "
                   "stored answer.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_CardAdd(), _CardList(), _CardsQuiz(), _CardCheck()]


# ==================================================== v1.8 · reference & learning
# ------------------------------------------------------------- country plugin
class _CountryInfo(Tool):
    name = "country_info"
    description = ("Facts about any country: capital, region, income "
                   "level, coordinates and latest population (World Bank "
                   "open data).")
    params = (ToolParam("name", "string", "Country name, e.g. Iran"),)

    def run(self, ctx, name="", **kw):
        q = str(name or "").strip().lower()
        if not q:
            return ToolResult.error("Which country?")
        st, j = _http_json("https://api.worldbank.org/v2/country?"
                           "format=json&per_page=320", timeout=15)
        countries = (j[1] if isinstance(j, list) and len(j) > 1
                     and isinstance(j[1], list) else [])
        if st != 200 or not countries:
            return ToolResult.error(f"Country service said HTTP {st}.")
        is_agg = lambda c: (c.get("region") or {}).get("value") == "Aggregates"
        hit = None
        for c in countries:                    # exact name / ISO code
            if (c.get("name", "").lower() == q
                    or c.get("iso2Code", "").lower() == q
                    or c.get("id", "").lower() == q):
                if not is_agg(c):
                    hit = c
                    break
                hit = hit or c
        if hit is None:
            for c in countries:                # substring match
                if q in c.get("name", "").lower() and not is_agg(c):
                    hit = c
                    break
        if hit is None:
            return ToolResult.error(f"No country found for '{name}' — try "
                                    "the English name or ISO code (IR, DE…).")
        lines = [f"{hit.get('name', q)}"
                 + (" (aggregate region)" if is_agg(hit) else
                    f" ({hit.get('iso2Code', '')})")]
        if hit.get("capitalCity"):
            lines.append("Capital: " + hit["capitalCity"])
        region = (hit.get("region") or {}).get("value", "")
        income = (hit.get("incomeLevel") or {}).get("value", "")
        if region:
            extra = ""
            if income and income != "Aggregates":
                extra = " · " + (income if "income" in income.lower()
                                 else f"{income} income")
            lines.append(f"Region: {region}{extra}")
        if hit.get("latitude") and hit.get("longitude"):
            lines.append(f"Coordinates: {hit['latitude']}, {hit['longitude']}")
        if not is_agg(hit):
            st2, pj = _http_json(
                "https://api.worldbank.org/v2/country/"
                f"{hit.get('id')}/indicator/SP.POP.TOTL?format=json&mrnev=1",
                timeout=12)
            try:
                pop = (pj[1][0].get("value") if isinstance(pj, list)
                       and len(pj) > 1 and pj[1] else None)
                if pop:
                    year = pj[1][0].get("date", "")
                    lines.append(f"Population: {int(pop):,} ({year})")
            except (TypeError, IndexError, ValueError):
                pass
        return ToolResult.text("@N@".join(lines))


class CountryPlugin(Plugin):
    id = "country"
    name = "Country facts"
    icon = ft.Icons.PUBLIC
    description = ("Capital, region, income level, coordinates and "
                   "population for any country (World Bank open data).")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_CountryInfo()]


# --------------------------------------------------------------- books plugin
class _BookSearch(Tool):
    name = "book_search"
    description = ("Search ~20M books (Open Library): title, authors, "
                   "first year and a snippet.")
    params = (ToolParam("query", "string", "Title or author"),
              ToolParam("limit", "number", "Results (default 5, max 10)",
                        required=False))

    def run(self, ctx, query="", limit=5, **kw):
        q = str(query or "").strip()
        if not q:
            return ToolResult.error("Search for what?")
        try:
            n = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            n = 5
        st, j = _http_json("https://openlibrary.org/search.json?q="
                           + urllib.parse.quote(q) + f"&limit={n}")
        docs = j.get("docs", []) if isinstance(j, dict) else []
        if st != 200 or not docs:
            return ToolResult.text(f"No books found for '{query}'.")
        rows = []
        for d in docs:
            authors = ", ".join((d.get("author_name") or ["?"])[:3])
            year = d.get("first_publish_year") or "?"
            snip = ""
            fs = d.get("first_sentence")
            if isinstance(fs, list) and fs:
                snip = " — " + str(fs[0])[:120]
            rows.append(f"{d.get('title', '?')} — {authors} ({year})"
                        + snip)
        return ToolResult.text("\n".join(rows))


class BooksPlugin(Plugin):
    id = "books"
    name = "Book search"
    icon = ft.Icons.AUTO_STORIES
    description = "Find books by title or author (Open Library, 20M+ titles)."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_BookSearch()]


# ------------------------------------------------------------- recipes plugin
class _RecipeSearch(Tool):
    name = "recipe_search"
    description = ("Find recipes by dish name (TheMealDB): name, cuisine, "
                   "category and id — get instructions with recipe_get.")
    params = (ToolParam("query", "string", "Dish, e.g. chicken curry"),)

    def run(self, ctx, query="", **kw):
        q = str(query or "").strip()
        if not q:
            return ToolResult.error("Which dish?")
        st, j = _http_json("https://www.themealdb.com/api/json/v1/1/"
                           "search.php?s=" + urllib.parse.quote(q))
        meals = j.get("meals") if isinstance(j, dict) else None
        if st != 200 or not meals:
            return ToolResult.text(f"No recipes found for '{q}' — try a "
                                   "simpler dish name.")
        rows = [f"{m.get('strMeal')} [{m.get('idMeal')}] — "
                f"{m.get('strArea', '')} {m.get('strCategory', '')}"
                for m in meals[:8]]
        return ToolResult.text("\n".join(rows))


class _RecipeGet(Tool):
    name = "recipe_get"
    description = "Full recipe by id: ingredients, measures and steps."
    params = (ToolParam("id", "string", "Meal id from recipe_search"),)

    def run(self, ctx, id="", **kw):
        mid = str(id or "").strip()
        if not mid:
            return ToolResult.error("Give the recipe id.")
        st, j = _http_json("https://www.themealdb.com/api/json/v1/1/"
                           "lookup.php?i=" + urllib.parse.quote(mid))
        meals = j.get("meals") if isinstance(j, dict) else None
        if st != 200 or not meals:
            return ToolResult.error(f"No recipe with id '{id}'.")
        meal = meals[0]
        lines = [f"{meal.get('strMeal')} ({meal.get('strArea', '')} · "
                 f"{meal.get('strCategory', '')})"]
        ings = []
        for i in range(1, 21):
            ing = meal.get(f"strIngredient{i}")
            if ing and str(ing).strip():
                ms = str(meal.get(f"strMeasure{i}") or "").strip()
                ings.append(f"{ing}: {ms}" if ms else str(ing))
        if ings:
            lines.append("Ingredients: " + "; ".join(ings))
        steps = re.sub(r"\n+", "\n", str(meal.get("strInstructions")
                          or "").strip())
        lines.append("\n" + steps[:1500])
        if meal.get("strYoutube"):
            lines.append(f"Video: {meal['strYoutube']}")
        return ToolResult.text("\n".join(lines))


class RecipesPlugin(Plugin):
    id = "recipes"
    name = "Recipes"
    icon = ft.Icons.RESTAURANT
    description = ("Search recipes by dish and get ingredients + steps "
                   "(TheMealDB).")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_RecipeSearch(), _RecipeGet()]


# ------------------------------------------------------------- holidays plugin
_ISO2 = {"iran": "IR", "usa": "US", "united states": "US", "uk": "GB",
         "united kingdom": "GB", "germany": "DE", "france": "FR",
         "spain": "ES", "italy": "IT", "turkey": "TR", "japan": "JP",
         "canada": "CA", "australia": "AU", "netherlands": "NL",
         "brazil": "BR", "china": "CN", "india": "IN", "mexico": "MX",
         "russia": "RU", "sweden": "SE", "switzerland": "CH"}


class _Holidays(Tool):
    name = "holidays"
    description = ("Public holidays for a country and year (Nager.Date): "
                   "date + local and English names. ~110 countries.")
    params = (ToolParam("country", "string", "Country name or ISO2 (e.g. DE)"),
              ToolParam("year", "string", "e.g. 2027 (default this year)",
                        required=False))

    def run(self, ctx, country="", year="", **kw):
        c = str(country or "").strip()
        if not c:
            return ToolResult.error("Which country?")
        cc = _ISO2.get(c.lower())
        if cc is None:
            if re.fullmatch(r"[A-Za-z]{2}", c):
                cc = c.upper()
            else:
                cc = c.title()[:2]   # last resort; Nager wants ISO2
        yr = str(year or "").strip() or str(_dt.date.today().year)
        if not re.fullmatch(r"[0-9]{4}", yr):
            return ToolResult.error("Year should be 4 digits.")
        st, j = _http_json(f"https://date.nager.at/api/v3/publicholidays/"
                           f"{yr}/{cc}")
        if st == 404 or not isinstance(j, list):
            return ToolResult.error(f"No holiday data for '{country}' "
                                    "(~110 countries supported — try the "
                                    "ISO2 code like US, DE, FR).")
        if not j:
            return ToolResult.text(f"No public holidays found for {cc} {yr}.")
        rows = [f"{h.get('date')} — {h.get('localName', '')} "
                f"({h.get('name', '')})"
                for h in sorted(j, key=lambda x: str(x.get("date")))[:30]]
        return ToolResult.text("\n".join(rows))


class HolidaysPlugin(Plugin):
    id = "holidays"
    name = "Public holidays"
    icon = ft.Icons.CELEBRATION
    description = ("Public holidays per country/year with local names "
                   "(Nager.Date, ~110 countries).")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_Holidays()]


# ------------------------------------------------------------- numbers plugin
class _NumberFact(Tool):
    name = "number_fact"
    description = ("Fun fact about a number, year or date "
                   "(numbersapi.com). kind: trivia (default), math, year, "
                   "or date as MM-DD.")
    params = (ToolParam("value", "string", "A number, year, or MM-DD date"),
              ToolParam("kind", "string", "trivia | math | year | date",
                        required=False))

    def run(self, ctx, value="", kind="trivia", **kw):
        v = str(value or "").strip()
        if not v or len(v) > 12:
            return ToolResult.error("Give a number, year or MM-DD date.")
        k = str(kind or "trivia").strip().lower()
        if k not in ("trivia", "math", "year", "date"):
            k = "trivia"
        if k == "date":
            m = re.fullmatch(r"[0-9]{1,2}[-/][0-9]{1,2}", v)
            if not m:
                return ToolResult.error("date kind needs MM-DD.")
            v = v.replace("/", "/")
        elif not re.fullmatch(r"-?[0-9]+", v):
            return ToolResult.error("Give a plain number (or MM-DD with "
                                    "kind=date).")
        st, j = _http_json(f"https://numbersapi.com/{v}/{k}?json",
                           timeout=10)
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error(f"No fact found (HTTP {st}).")
        return ToolResult.text(str(j.get("text") or "No fact found."))


_ROMAN_MAP = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
              (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"),
              (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))


def _to_roman(n: int) -> str:
    out = []
    for val, sym in _ROMAN_MAP:
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


def _from_roman(r: str) -> int:
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    prev = 0
    for ch in reversed(r):
        v = vals.get(ch, 0)
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total


class _RomanTool(Tool):
    name = "roman_numeral"
    description = ("Convert between Roman numerals and numbers, either "
                   "direction (input digits → Roman, input letters → "
                   "number).")
    params = (ToolParam("value", "string", "e.g. 2026 or MMXXVI"),)

    def run(self, ctx, value="", **kw):
        v = str(value or "").strip().upper()
        if not v:
            return ToolResult.error("Give a number or Roman numeral.")
        if re.fullmatch(r"[0-9]+", v):
            n = int(v)
            if not 1 <= n <= 3999:
                return ToolResult.error("Roman numerals cover 1-3999.")
            return ToolResult.text(f"{n} = {_to_roman(n)}")
        if re.fullmatch(r"[MDCLXVI]+", v):
            n = _from_roman(v)
            if _to_roman(n) != v:
                return ToolResult.error(f"'{v}' is not a valid Roman "
                                        "numeral.")
            return ToolResult.text(f"{v} = {n}")
        return ToolResult.error("Use digits (2026) or Roman letters "
                                "(MMXXVI).")


class _BaseConvert(Tool):
    name = "base_convert"
    description = ("Convert numbers between bases 2-36 (binary, octal, "
                   "hex, any). e.g. FF hex → binary.")
    params = (ToolParam("value", "string", "The number, e.g. 255 or 0xFF"),
              ToolParam("from_base", "string", "Base 2-36 (default 10)"),
              ToolParam("to_base", "string", "Base 2-36 (default 16)"))

    def run(self, ctx, value="", from_base="10", to_base="16", **kw):
        v = str(value or "").strip().lower().removeprefix("0x")
        try:
            fb = int(str(from_base))
            tb = int(str(to_base))
        except (TypeError, ValueError):
            return ToolResult.error("Bases must be numbers.")
        if not (2 <= fb <= 36 and 2 <= tb <= 36):
            return ToolResult.error("Bases must be 2-36.")
        digits = "0123456789abcdefghijklmnopqrstuvwxyz"
        try:
            n = int(v, fb)
        except ValueError:
            return ToolResult.error(f"'{value}' isn't a valid base-{fb} "
                                    "number.")
        if n < 0:
            return ToolResult.error("Only non-negative numbers.")
        out = []
        x = n
        while x:
            out.append(digits[x % tb])
            x //= tb
        res = "".join(reversed(out)) or "0"
        return ToolResult.text(f"{v} (base {fb}) = {res} (base {tb})",
                               value=res)


class NumbersPlugin(Plugin):
    id = "numbers"
    name = "Numbers & numerals"
    icon = ft.Icons.PIN
    description = ("Number facts, Roman numeral conversion and base-2..36 "
                   "conversion (binary/hex/octal).")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_NumberFact(), _RomanTool(), _BaseConvert()]


# ----------------------------------------------------------------- gpa plugin
_GRADE_PTS = {"A": 4.0, "A-": 3.7, "B+": 3.3, "B": 3.0, "B-": 2.7,
              "C+": 2.3, "C": 2.0, "C-": 1.7, "D+": 1.3, "D": 1.0,
              "F": 0.0}


class _GpaCalc(Tool):
    name = "gpa_calc"
    description = ("Weighted GPA from courses. courses is a "
                   "comma-separated list of 'letter:credits', e.g. "
                   "A:3, B+:4, C:2.")
    params = (ToolParam("courses", "string", "A:3, B+:4, C:2"),)

    def run(self, ctx, courses="", **kw):
        items = [x.strip() for x in str(courses or "").split(",") if x.strip()]
        if not items:
            return ToolResult.error("Give courses like A:3, B+:4, C:2.")
        total_pts, total_cr = 0.0, 0
        for it in items:
            parts = it.split(":")
            if len(parts) != 2:
                return ToolResult.error(f"'{it}' should look like A:3.")
            g = parts[0].strip().upper()
            pts = _GRADE_PTS.get(g)
            if pts is None:
                return ToolResult.error(f"Unknown grade '{g}' — use "
                                        "A, A-, B+, … F.")
            try:
                cr = int(parts[1].strip())
            except ValueError:
                return ToolResult.error(f"'{parts[1]}' isn't a credit "
                                        "count.")
            if cr <= 0:
                return ToolResult.error("Credits must be positive.")
            total_pts += pts * cr
            total_cr += cr
        gpa = total_pts / total_cr if total_cr else 0
        return ToolResult.text(
            f"GPA: {gpa:.2f} over {total_cr} credits "
            f"({total_pts:.1f} grade points)", gpa=round(gpa, 2))


class _GradeNeeded(Tool):
    name = "grade_needed"
    description = ("Score needed on a final (or remaining work) to hit a "
                   "target grade: current grade %, target % and the "
                   "final's weight %.")
    params = (ToolParam("current", "string", "Current grade, e.g. 78"),
              ToolParam("target", "string", "Target grade, e.g. 85"),
              ToolParam("final_weight", "string", "Weight of final, e.g. 40"))

    def run(self, ctx, current="", target="", final_weight="", **kw):
        cur, tgt, w = _pnum(current), _pnum(target), _pnum(final_weight)
        if None in (cur, tgt, w):
            return ToolResult.error("Give current, target and weight as "
                                    "numbers.")
        if not 0 < w <= 100:
            return ToolResult.error("Weight must be 1-100 (%).")
        w /= 100
        needed = (tgt - cur * (1 - w)) / w
        if needed <= 100:
            verdict = "achievable" if needed <= 100 else "impossible"
            return ToolResult.text(
                f"You need {needed:.1f}% on the final ({verdict}).",
                needed=round(needed, 1))
        return ToolResult.text(
            f"Even 100% on the final only reaches "
            f"{cur * (1 - w) + 100 * w:.1f}% — target not reachable.",
            needed=None)


class GpaPlugin(Plugin):
    id = "gpa"
    name = "Grades & GPA"
    icon = ft.Icons.SCHOOL
    description = ("Weighted GPA from letter grades, and the score needed "
                   "on a final to reach a target grade.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_GpaCalc(), _GradeNeeded()]


# ========================================================= v1.8 · dev & IT
# -------------------------------------------------------------- regex plugin
class _RegexTest(Tool):
    name = "regex_test"
    description = ("Test a regular expression against text: all matches "
                   "with positions, or a clear error for bad patterns. "
                   "Python re syntax.")
    params = (ToolParam("pattern", "string", "Regex, e.g. [0-9]{3}"),
              ToolParam("text", "string", "Text to match against"))

    def run(self, ctx, pattern="", text="", **kw):
        pat = str(pattern or "")
        if not pat:
            return ToolResult.error("Give a pattern.")
        try:
            rx = re.compile(pat)
        except re.error as ex:
            return ToolResult.error(f"Invalid regex: {ex}")
        t = str(text or "")
        matches = list(rx.finditer(t))
        if not matches:
            return ToolResult.text("No matches.", matches=0)
        rows = [f"{i + 1}. '{mt.group(0)}' at {mt.start()}-{mt.end()}"
                + (f" groups={mt.groups()}" if mt.groups() else "")
                for i, mt in enumerate(matches[:20])]
        if len(matches) > 20:
            rows.append(f"…and {len(matches) - 20} more")
        return ToolResult.text("\n".join(rows), matches=len(matches))


class _RegexReplace(Tool):
    name = "regex_replace"
    description = "Replace regex matches in text (Python re.sub syntax)."
    params = (ToolParam("pattern", "string", "Regex"),
              ToolParam("replacement", "string", "Replacement text"),
              ToolParam("text", "string", "Text to transform"))

    def run(self, ctx, pattern="", replacement="", text="", **kw):
        try:
            rx = re.compile(str(pattern or ""))
        except re.error as ex:
            return ToolResult.error(f"Invalid regex: {ex}")
        out = rx.sub(str(replacement or ""), str(text or ""))
        n = len(rx.findall(str(text or "")))
        return ToolResult.text(out, replacements=n)


class RegexPlugin(Plugin):
    id = "regex"
    name = "Regex tester"
    icon = ft.Icons.FIND_REPLACE
    description = ("Test regular expressions (matches with positions) and "
                   "regex replace — Python syntax.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_RegexTest(), _RegexReplace()]


# -------------------------------------------------------------- hashes plugin
class _UuidGen(Tool):
    name = "uuid_generate"
    description = "Generate UUIDs (v4 random by default, or v5 named)."
    params = (ToolParam("count", "number", "How many (1-10, default 1)",
                        required=False),
              ToolParam("version", "string", "4 (random) or 5 (named)",
                        required=False),
              ToolParam("name", "string", "Name for v5 UUIDs",
                        required=False))

    def run(self, ctx, count=1, version="4", name="", **kw):
        try:
            n = max(1, min(10, int(count)))
        except (TypeError, ValueError):
            n = 1
        ver = str(version or "4").strip()
        out = []
        for _ in range(n):
            if ver == "5":
                if not str(name or "").strip():
                    return ToolResult.error("v5 needs a name.")
                out.append(str(uuid.uuid5(uuid.NAMESPACE_DNS,
                                           str(name).strip())))
            else:
                out.append(str(uuid.uuid4()))
        return ToolResult.text("\n".join(out))


class _HashText(Tool):
    name = "hash_text"
    description = "Hash text: md5, sha1, sha256 (default) or sha512."
    params = (ToolParam("text", "string", "Text to hash"),
              ToolParam("algo", "string", "md5 | sha1 | sha256 | sha512",
                        required=False))

    def run(self, ctx, text="", algo="sha256", **kw):
        import hashlib as _hl
        a = str(algo or "sha256").strip().lower().replace("-", "")
        if a not in ("md5", "sha1", "sha224", "sha256", "sha384", "sha512"):
            return ToolResult.error("Algo must be md5, sha1, sha256 or "
                                    "sha512.")
        h = _hl.new(a, str(text or "").encode("utf-8"), usedforsecurity=False)
        return ToolResult.text(f"{a}({str(text or '')[:40]}…) = {h.hexdigest()}")


class _TokenGen(Tool):
    name = "token_generate"
    description = ("Random hex / url-safe token (for API keys, secrets). "
                   "32 bytes default = 256 bits.")
    params = (ToolParam("bytes_", "string", "Byte length 8-128 (default 32)",
                        required=False),
              ToolParam("urlsafe", "boolean", "URL-safe alphabet",
                        required=False))

    def run(self, ctx, bytes_="32", urlsafe=False, **kw):
        n = _pnum(bytes_, 32.0)
        if n is None or n < 8 or n > 128:
            return ToolResult.error("Bytes must be 8-128.")
        n = int(n)
        tok = (_sec.token_urlsafe(n) if urlsafe
               else _sec.token_hex(n))
        return ToolResult.text(tok, bits=n * 8)


class HashesPlugin(Plugin):
    id = "hashes"
    name = "UUIDs, hashes, tokens"
    icon = ft.Icons.FINGERPRINT
    description = ("UUID generation, text hashing (md5/sha1/sha256/sha512) "
                   "and random secret tokens.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_UuidGen(), _HashText(), _TokenGen()]


# ------------------------------------------------------------- subnet plugin
class _SubnetInfo(Tool):
    name = "subnet_info"
    description = ("IPv4 subnet math: network, netmask, broadcast, usable "
                   "host range and count. e.g. 192.168.1.0/24 or "
                   "10.0.5.7/22.")
    params = (ToolParam("cidr", "string", "e.g. 192.168.1.0/24"),)

    def run(self, ctx, cidr="", **kw):
        import ipaddress as _ipa
        c = str(cidr or "").strip()
        if not c:
            return ToolResult.error("Give a CIDR like 192.168.1.0/24.")
        if "/" not in c:
            c += "/24"
        try:
            net = _ipa.ip_network(c, strict=False)
        except ValueError as ex:
            return ToolResult.error(f"Bad CIDR: {ex}")
        if net.num_addresses < 2:
            return ToolResult.text(f"{net.with_prefixlen} — single host "
                                   f"(netmask {net.netmask})")
        hosts = net.num_addresses - 2
        note = (" (point-to-point)" if net.prefixlen == 31
                else " (host route)" if net.prefixlen == 32 else "")
        return ToolResult.text(
            f"{net.with_prefixlen} — {net.network_address} to "
            f"{net.broadcast_address}\n"
            f"Netmask: {net.netmask} · wildcard: {net.hostmask}\n"
            f"Usable hosts: {hosts}{note} · first: "
            f"{net.network_address + 1} · last: {net.broadcast_address - 1}",
            hosts=hosts)


class SubnetPlugin(Plugin):
    id = "subnet"
    name = "Subnet calculator"
    icon = ft.Icons.LAN_OUTLINED
    description = "IPv4 CIDR math: ranges, masks, broadcast, host counts."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_SubnetInfo()]


# ------------------------------------------------------------ network plugin
class _PublicIp(Tool):
    name = "public_ip"
    description = "This device's public IP address (and ASN/ISP if known)."

    def run(self, ctx, **kw):
        st, j = _http_json("https://api.ipify.org?format=json", timeout=10)
        if st != 200 or not isinstance(j, dict):
            return ToolResult.error("Couldn't reach the IP service.")
        ip = str(j.get("ip") or "")
        if not ip:
            return ToolResult.error("No IP returned.")
        st2, info = _http_json(f"https://ipapi.co/{ip}/json/", timeout=10)
        extra = ""
        if st2 == 200 and isinstance(info, dict):
            extra = (f"\n{info.get('city', '')}, {info.get('country_name', '')}"
                     f" · ISP {info.get('org', '')}")
        return ToolResult.text(f"Public IP: {ip}{extra}")


class _DnsLookup(Tool):
    name = "dns_lookup"
    description = "Resolve a domain's IP addresses (A/AAAA)."
    params = (ToolParam("domain", "string", "e.g. github.com"),)

    def run(self, ctx, domain="", **kw):
        import socket as _sock
        d = str(domain or "").strip().lower().removeprefix("http://")             .removeprefix("https://").split("/")[0]
        if not d or "." not in d:
            return ToolResult.error("Give a domain like github.com.")
        try:
            infos = _sock.getaddrinfo(d, None)
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"DNS lookup failed: {ex}")
        addrs = sorted({x[4][0] for x in infos})
        rows = [("IPv6 " if ":" in a else "") + a for a in addrs]
        return ToolResult.text(f"{d} →\n" + "\n".join(rows),
                               addresses=addrs)


class _PortCheck(Tool):
    name = "port_check"
    description = ("Check if a TCP port is open on a host (connect test, "
                   "5s timeout).")
    params = (ToolParam("host", "string", "Hostname or IP"),
              ToolParam("port", "string", "Port number 1-65535"))

    def run(self, ctx, host="", port="", **kw):
        import socket as _sock
        h = str(host or "").strip()
        p = _pnum(port)
        if not h or p is None or not 1 <= p <= 65535:
            return ToolResult.error("Give a host and port 1-65535.")
        try:
            with _sock.create_connection((h, int(p)), timeout=5):
                return ToolResult.text(f"{h}:{int(p)} is OPEN.", open=True)
        except _sock.timeout:
            return ToolResult.text(f"{h}:{int(p)} timed out — likely "
                                   "filtered.", open=False)
        except OSError as ex:
            return ToolResult.text(f"{h}:{int(p)} is closed/unreachable "
                                   f"({ex}).", open=False)


class NetworkPlugin(Plugin):
    id = "network"
    name = "IP & network"
    icon = ft.Icons.WIFI
    description = ("Public IP, DNS lookups and TCP port checks — handy "
                   "for IT troubleshooting.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_PublicIp(), _DnsLookup(), _PortCheck()]


# ----------------------------------------------------------------- rss plugin
class _RssRead(Tool):
    name = "rss_read"
    description = ("Read any RSS/Atom feed: channel title + latest items "
                   "(title, date, link). e.g. a blog or podcast feed URL.")
    params = (ToolParam("url", "string", "Feed URL"),
              ToolParam("limit", "number", "Items (default 5, max 15)",
                        required=False))

    def run(self, ctx, url="", limit=5, **kw):
        import xml.etree.ElementTree as _ET
        u = str(url or "").strip()
        if not _ok_url(u):
            return ToolResult.error("Give the feed's http(s) URL.")
        try:
            n = max(1, min(15, int(limit)))
        except (TypeError, ValueError):
            n = 5
        st, raw = _http_bytes(u, timeout=15)
        if st != 200:
            return ToolResult.error(f"Feed said HTTP {st}.")
        try:
            root = _ET.fromstring(raw.decode("utf-8", "replace"))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Not valid XML: {ex}")
        # RSS 2.0: <channel><item>; Atom: <feed><entry>
        items = list(root.iter("item")) or list(root.iter("entry"))
        def _txt(el, names):
            for nm in names:
                for ns in ("", "{http://www.w3.org/2005/Atom}"):
                    v = el.findtext(ns + nm)
                    if v:
                        return v.strip()
            return ""
        if not items:
            return ToolResult.error("No items found in that feed.")
        rows = []
        for it in items[:n]:
            title = _txt(it, ("title",))
            link = _txt(it, ("link", "id"))
            when = _txt(it, ("pubDate", "published", "updated", "date"))
            rows.append(f"{title or '(untitled)'}\n  {when[:22]} · {link}")
        return ToolResult.text("\n\n".join(rows))


class RssPlugin(Plugin):
    id = "rss"
    name = "RSS reader"
    icon = ft.Icons.RSS_FEED
    description = "Read any RSS/Atom feed (blogs, podcasts, news sites)."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_RssRead()]


# --------------------------------------------------------------- lorem plugin
_LOREM_WORDS = ("lorem ipsum dolor sit amet consectetur adipiscing elit "
                "sed do eiusmod tempor incididunt ut labore et dolore "
                "magna aliqua enim ad minim veniam quis nostrud "
                "exercitation ullamco laboris nisi aliquip ex ea commodo "
                "consequat duis aute irure in reprehenderit voluptate "
                "velit esse cillum eu fugiat nulla pariatur excepteur "
                "sint occaecat cupidatat non proident sunt culpa qui "
                "officia deserunt mollit anim id est laborum").split()


class _LoremIpsum(Tool):
    name = "lorem_ipsum"
    description = ("Placeholder text for designs: N sentences or "
                   "paragraphs of classic Lorem Ipsum.")
    params = (ToolParam("count", "number", "Sentences (1-20, default 3)",
                        required=False),
              ToolParam("as_paragraph", "boolean",
                        "Join into one paragraph (default false)",
                        required=False))

    def run(self, ctx, count=3, as_paragraph=False, **kw):
        try:
            n = max(1, min(20, int(count)))
        except (TypeError, ValueError):
            n = 3
        sents = []
        for i in range(n):
            words = [_rnd.choice(_LOREM_WORDS) for _ in range(8, 18)]
            sents.append(" ".join(words).capitalize() + ".")
        body = " ".join(sents)
        if not as_paragraph:
            return ToolResult.text(body)
        paras = [body[i:i + 400] for i in range(0, len(body), 400)]
        return ToolResult.text("\n\n".join(paras))


class LoremPlugin(Plugin):
    id = "lorem"
    name = "Lorem ipsum"
    icon = ft.Icons.TEXT_SNIPPET
    description = "Generate Lorem Ipsum placeholder sentences/paragraphs."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_LoremIpsum()]


# ================================================= v1.8 · text, money, health, local
# --------------------------------------------------------------- diff plugin
class _TextDiff(Tool):
    name = "text_diff"
    description = ("Line-by-line unified diff of two texts (additions, "
                   "deletions, changes) — for spotting what changed "
                   "between versions.")
    params = (ToolParam("old_text", "string", "Original"),
              ToolParam("new_text", "string", "Changed version"))

    def run(self, ctx, old_text="", new_text="", **kw):
        import difflib as _dl
        a = str(old_text or "").splitlines()
        b = str(new_text or "").splitlines()
        if a == b:
            return ToolResult.text("The texts are identical.",
                                   changes=0)
        diff = list(_dl.unified_diff(a, b, lineterm="", n=1))
        changes = sum(1 for l in diff
                      if l.startswith(("+", "-")) and not l.startswith(("+++", "---")))
        if len(diff) > 60:
            diff = diff[:60] + [f"… ({len(diff) - 60} more diff lines)"]
        return ToolResult.text("\n".join(diff), changes=changes)


class DiffPlugin(Plugin):
    id = "diff"
    name = "Text diff"
    icon = ft.Icons.DIFFERENCE
    description = "Unified diff between two texts — see exactly what changed."
    version = "1.0.0"

    def tools(self):
        return [_TextDiff()]


# ------------------------------------------------------------ analysis plugin
_STOPWORDS = {"the", "a", "an", "and", "or", "but", "of", "to", "in", "on",
              "for", "with", "at", "by", "from", "is", "was", "are", "were",
              "be", "been", "being", "it", "its", "this", "that", "these",
              "those", "as", "not", "no", "do", "does", "did", "have", "has",
              "had", "i", "you", "he", "she", "we", "they", "them", "his",
              "her", "their", "my", "your", "so", "if", "then", "than",
              "too", "very", "can", "will", "just", "about", "there", "what",
              "which", "who", "when", "how", "all", "any", "each"}


class _TextSimilar(Tool):
    name = "text_similarity"
    description = "Similarity of two texts as a 0-100% ratio (difflib)."
    params = (ToolParam("text_a", "string", "First text"),
              ToolParam("text_b", "string", "Second text"))

    def run(self, ctx, text_a="", text_b="", **kw):
        import difflib as _dl
        ratio = _dl.SequenceMatcher(
            None, str(text_a or ""), str(text_b or "")).ratio()
        pct = round(ratio * 100)
        verdict = ("near-duplicate" if pct >= 90 else
                   "similar" if pct >= 60 else
                   "loose match" if pct >= 30 else "different")
        return ToolResult.text(f"{pct}% similar — {verdict}.", similarity=pct)


class _WordFreq(Tool):
    name = "word_frequency"
    description = ("Most frequent words in a text (stopwords removed) — "
                   "keyword extraction for writers.")
    params = (ToolParam("text", "string", "Text to analyze"),
              ToolParam("top", "number", "How many words (default 10)",
                        required=False))

    def run(self, ctx, text="", top=10, **kw):
        try:
            n = max(1, min(30, int(top)))
        except (TypeError, ValueError):
            n = 10
        words = re.findall(r"[a-zA-Z\u00c0-\u024f]+", str(text or "").lower())
        counts = {}
        for w in words:
            if len(w) < 3 or w in _STOPWORDS:
                continue
            counts[w] = counts.get(w, 0) + 1
        if not counts:
            return ToolResult.error("No countable words in that text.")
        rows = [f"{w} × {c}" for w, c in
                sorted(counts.items(), key=lambda kv: -kv[1])[:n]]
        return ToolResult.text("\n".join(rows))


class AnalysisPlugin(Plugin):
    id = "analysis"
    name = "Text analysis"
    icon = ft.Icons.QUERY_STATS
    description = ("Text similarity (plagiarism-style ratio) and keyword "
                   "extraction by word frequency.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_TextSimilar(), _WordFreq()]


# ------------------------------------------------------------- finance plugin
class _LoanPayment(Tool):
    name = "loan_payment"
    description = ("Monthly payment, total cost and interest for a loan: "
                   "amount, annual rate % and years.")
    params = (ToolParam("principal", "string", "Loan amount, e.g. 250000"),
              ToolParam("annual_rate_pct", "string", "Interest rate, e.g. 12.5"),
              ToolParam("years", "string", "Term in years, e.g. 15"))

    def run(self, ctx, principal="", annual_rate_pct="", years="", **kw):
        p = _pnum(principal)
        r = _pnum(annual_rate_pct)
        y = _pnum(years)
        if None in (p, r, y) or p <= 0 or r < 0 or y <= 0:
            return ToolResult.error("Give principal > 0, rate % and years.")
        n = int(round(y * 12))
        i = r / 100 / 12
        if i == 0:
            pay = p / n
        else:
            pay = p * i / (1 - (1 + i) ** -n)
        total = pay * n
        return ToolResult.text(
            f"Monthly payment: {pay:,.2f}\n"
            f"Total paid: {total:,.2f} (interest {total - p:,.2f}) over "
            f"{n} months", monthly=round(pay, 2))


class _Compound(Tool):
    name = "compound_interest"
    description = ("Future value with compound interest: principal, "
                   "annual rate %, years (and optional monthly deposit).")
    params = (ToolParam("principal", "string", "Starting amount"),
              ToolParam("annual_rate_pct", "string", "Rate, e.g. 20"),
              ToolParam("years", "string", "Years"),
              ToolParam("monthly_deposit", "string", "Added monthly",
                        required=False))

    def run(self, ctx, principal="", annual_rate_pct="", years="",
            monthly_deposit="0", **kw):
        p = _pnum(principal)
        r = _pnum(annual_rate_pct)
        y = _pnum(years)
        m = _pnum(monthly_deposit, 0.0)
        if None in (p, r, y, m) or p < 0 or r < 0 or y <= 0 or m < 0:
            return ToolResult.error("Give principal, rate %, years (all "
                                    "positive).")
        i = r / 100 / 12
        n = int(round(y * 12))
        fv = p * (1 + i) ** n
        if m > 0:
            fv += m * (((1 + i) ** n - 1) / i if i else n)
        return ToolResult.text(
            f"{p:,.0f} at {r:g}% for {y:g}y"
            + (f" + {m:,.0f}/mo" if m else "")
            + f" → {fv:,.2f}", future_value=round(fv, 2))


class _SavingsGoal(Tool):
    name = "savings_goal"
    description = ("Monthly saving needed to reach a target by a date: "
                   "target amount, years, and expected annual return %.")
    params = (ToolParam("target", "string", "Amount to reach"),
              ToolParam("years", "string", "Years to save"),
              ToolParam("annual_rate_pct", "string",
                        "Expected return % (default 0)", required=False))

    def run(self, ctx, target="", years="", annual_rate_pct="0", **kw):
        t = _pnum(target)
        y = _pnum(years)
        r = _pnum(annual_rate_pct, 0.0)
        if None in (t, y) or t <= 0 or y <= 0 or r is None:
            return ToolResult.error("Give target and years.")
        i = r / 100 / 12
        n = int(round(y * 12))
        if i == 0:
            m = t / n
        else:
            m = t * i / ((1 + i) ** n - 1)
        return ToolResult.text(
            f"Save {m:,.2f} monthly for {y:g} years to reach {t:,.0f}"
            + (f" (at {r:g}% return)" if r else " (no return)"),
            monthly=round(m, 2))


class FinancePlugin(Plugin):
    id = "finance"
    name = "Finance calculators"
    icon = ft.Icons.SAVINGS
    description = ("Loan payments, compound interest and savings-goal "
                   "planning.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_LoanPayment(), _Compound(), _SavingsGoal()]


# ------------------------------------------------------------ shopping plugin
class _PriceCompare(Tool):
    name = "price_compare"
    description = ("Compare two products by unit price: price and "
                   "quantity for each (any unit: liters, kg, pieces…).")
    params = (ToolParam("a_price", "string", "Product A price"),
              ToolParam("a_qty", "string", "Product A amount, e.g. 1.5"),
              ToolParam("b_price", "string", "Product B price"),
              ToolParam("b_qty", "string", "Product B amount"),
              ToolParam("unit", "string", "Unit label (e.g. L)",
                        required=False))

    def run(self, ctx, a_price="", a_qty="", b_price="", b_qty="", unit="unit", **kw):
        ap, aq, bp, bq = (_pnum(a_price), _pnum(a_qty),
                          _pnum(b_price), _pnum(b_qty))
        if None in (ap, aq, bp, bq) or min(ap, aq, bp, bq) <= 0:
            return ToolResult.error("All four numbers must be positive.")
        pa, pb = ap / aq, bp / bq
        best = "A" if pa <= pb else "B"
        saving = abs(pa - pb)
        return ToolResult.text(
            f"A: {pa:,.2f} per {unit} · B: {pb:,.2f} per {unit}\n"
            f"Better deal: {best} (saves {saving:,.2f} per {unit})",
            best=best)


class _TipSplit(Tool):
    name = "tip_split"
    description = ("Split a bill with tip: total, tip % and number of "
                   "people.")
    params = (ToolParam("bill", "string", "Bill total"),
              ToolParam("tip_pct", "string", "Tip % (default 10)",
                        required=False),
              ToolParam("people", "string", "People splitting (default 1)",
                        required=False))

    def run(self, ctx, bill="", tip_pct="10", people="1", **kw):
        b = _pnum(bill)
        t = _pnum(tip_pct, 10.0)
        n = _pnum(people, 1.0)
        if b is None or b <= 0 or t is None or t < 0 or n is None or n < 1:
            return ToolResult.error("Give bill > 0, tip % ≥ 0, people ≥ 1.")
        tip = b * t / 100
        total = b + tip
        per = total / int(n)
        return ToolResult.text(
            f"Bill {b:,.2f} + {t:g}% tip ({tip:,.2f}) = {total:,.2f}\n"
            f"Each of {int(n)} pays {per:,.2f}",
            per_person=round(per, 2))


class _Discount(Tool):
    name = "discount_calc"
    description = ("Sale price and saved amount: original price, discount "
                   "%, optional extra stacked discount %.")
    params = (ToolParam("price", "string", "Original price"),
              ToolParam("discount_pct", "string", "Discount %, e.g. 25"),
              ToolParam("extra_pct", "string", "Additional % off (optional)",
                        required=False))

    def run(self, ctx, price="", discount_pct="", extra_pct="0", **kw):
        p = _pnum(price)
        d = _pnum(discount_pct)
        e = _pnum(extra_pct, 0.0)
        if None in (p, d, e) or p <= 0 or not 0 <= d <= 100 or not 0 <= e <= 100:
            return ToolResult.error("Price > 0 and discounts 0-100%.")
        after = p * (1 - d / 100) * (1 - e / 100)
        return ToolResult.text(
            f"{p:,.2f} with {d:g}%"
            + (f" + {e:g}%" if e else "")
            + f" off → {after:,.2f} (you save {p - after:,.2f})",
            final=round(after, 2))


class ShoppingPlugin(Plugin):
    id = "shopping"
    name = "Shopping helpers"
    icon = ft.Icons.SHOPPING_CART
    description = ("Unit-price comparison (best deal), bill+tip splitting "
                   "and discount calculations.")
    version = "1.0.0"

    def tools(self):
        return [_PriceCompare(), _TipSplit(), _Discount()]


# -------------------------------------------------------------- health plugin
class _Bmi(Tool):
    name = "bmi"
    description = ("BMI from weight (kg) and height (cm), with the WHO "
                   "category and healthy-weight range.")
    params = (ToolParam("weight_kg", "string", "Weight in kg, e.g. 72"),
              ToolParam("height_cm", "string", "Height in cm, e.g. 175"))

    def run(self, ctx, weight_kg="", height_cm="", **kw):
        w, h = _pnum(weight_kg), _pnum(height_cm)
        if None in (w, h) or w <= 0 or not 50 <= h <= 250:
            return ToolResult.error("Give weight kg and height cm "
                                    "(50-250).")
        bmi = w / (h / 100) ** 2
        cat = ("underweight" if bmi < 18.5 else
               "normal" if bmi < 25 else
               "overweight" if bmi < 30 else "obese")
        lo, hi = 18.5 * (h / 100) ** 2, 24.9 * (h / 100) ** 2
        return ToolResult.text(
            f"BMI: {bmi:.1f} ({cat})\n"
            f"Healthy weight for {h:g} cm: {lo:.0f}-{hi:.0f} kg",
            bmi=round(bmi, 1))


class _Bmr(Tool):
    name = "bmr_calories"
    description = ("Daily calorie needs (Mifflin-St Jeor): weight kg, "
                   "height cm, age, sex, activity level.")
    params = (ToolParam("weight_kg", "string", "Weight kg"),
              ToolParam("height_cm", "string", "Height cm"),
              ToolParam("age", "string", "Age in years"),
              ToolParam("sex", "string", "male | female"),
              ToolParam("activity", "string",
                        "sedentary | light | moderate | active | very",
                        required=False))

    def run(self, ctx, weight_kg="", height_cm="", age="", sex="",
            activity="sedentary", **kw):
        w, h, a = _pnum(weight_kg), _pnum(height_cm), _pnum(age)
        if None in (w, h, a) or w <= 0 or not 50 <= h <= 250 or not 10 <= a <= 100:
            return ToolResult.error("Give weight kg, height cm, age.")
        sx = str(sex or "").strip().lower()
        if sx not in ("male", "female", "m", "f"):
            return ToolResult.error("sex must be male or female.")
        female = sx in ("female", "f")
        bmr = (10 * w + 6.25 * h - 5 * a) + (5 if not female else -161)
        act = str(activity or "sedentary").strip().lower()
        factors = {"sedentary": 1.2, "light": 1.375, "moderate": 1.55,
                   "active": 1.725, "very": 1.9, "very_active": 1.9}
        f = factors.get(act, 1.2)
        tdee = bmr * f
        return ToolResult.text(
            f"BMR: {bmr:,.0f} kcal · daily needs ({activity or 'sedentary'}): "
            f"{tdee:,.0f} kcal\nTo lose ~0.5 kg/week: {tdee - 500:,.0f} kcal",
            tdee=round(tdee))


class _Water(Tool):
    name = "water_intake"
    description = "Daily water intake recommendation from body weight."
    params = (ToolParam("weight_kg", "string", "Weight in kg"),)

    def run(self, ctx, weight_kg="", **kw):
        w = _pnum(weight_kg)
        if w is None or w <= 0 or w > 400:
            return ToolResult.error("Give a realistic weight in kg.")
        liters = w * 0.033
        return ToolResult.text(
            f"~{liters:.1f} L per day ({liters * 1000 / 250:.0f} glasses "
            f"of 250 ml) for {w:g} kg", liters=round(liters, 1))


class HealthPlugin(Plugin):
    id = "health"
    name = "Health calculators"
    icon = ft.Icons.FAVORITE
    description = ("BMI (with healthy range), daily calorie needs "
                   "(Mifflin-St Jeor) and water intake.")
    version = "1.0.0"

    def tools(self):
        return [_Bmi(), _Bmr(), _Water()]


# ----------------------------------------------------------- chatsearch plugin
class _ChatSearch(Tool):
    name = "search_all_chats"
    description = ("Search YOUR OWN chat history across every past "
                   "conversation: finds matching messages with chat, date "
                   "and snippet.")
    params = (ToolParam("query", "string", "Words to find"),
              ToolParam("limit", "string", "Max results (default 8)",
                        required=False))

    def run(self, ctx, query="", limit="8", **kw):
        q = str(query or "").strip().lower()
        if len(q) < 2:
            return ToolResult.error("Give at least 2 characters.")
        try:
            n = max(1, min(20, int(limit)))
        except (TypeError, ValueError):
            n = 8
        store = getattr(ctx.app, "store", None)
        if store is None:
            return ToolResult.error("Chat storage unavailable.")
        results = []
        try:
            chats = store.list_chats()
        except Exception:  # noqa: BLE001
            return ToolResult.error("Couldn't read the chat list.")
        for chat in chats:
            try:
                full = store.load_chat(chat.id) or chat
                for msg in (full.messages or []):
                    text = str(getattr(msg, "content", "") or "")
                    if q in text.lower():
                        snippet = text.strip().replace("\n", " ")
                        if len(snippet) > 90:
                            pos = snippet.lower().find(q)
                            start = max(0, pos - 40)
                            snippet = "…" + snippet[start:start + 90] + "…"
                        ts = getattr(msg, "ts", 0)
                        when = ""
                        if ts:
                            when = _dt.datetime.fromtimestamp(
                                float(ts)).strftime("%Y-%m-%d")
                        results.append(f"{chat.title} ({when}): {snippet}")
                        break           # first hit per chat
            except Exception:  # noqa: BLE001
                continue
            if len(results) >= n:
                break
        if not results:
            return ToolResult.text(f"Nothing found for '{query}' in your "
                                   "chats.")
        return ToolResult.text(
            f"{len(results)} chat(s) matched '\n'{query}':\n"
            + "\n".join(results[:n]))


class ChatsearchPlugin(Plugin):
    id = "chatsearch"
    name = "Search chat history"
    icon = ft.Icons.MANAGE_SEARCH
    description = ("Search across ALL your past conversations on this "
                   "device (private, local).")
    version = "1.0.0"

    def tools(self):
        return [_ChatSearch()]


# ============================================ v1.8 · entertainment, sky & faith
# ----------------------------------------------------------------- fun plugin
class _Joke(Tool):
    name = "joke"
    description = "A random safe joke (JokeAPI)."

    def run(self, ctx, **kw):
        st, j = _http_json(
            "https://v2.jokeapi.dev/joke/Any?safe-mode&type=single,twopart",
            timeout=10)
        if st != 200 or not isinstance(j, dict) or j.get("error"):
            return ToolResult.error("Joke service unavailable — try again.")
        if j.get("type") == "single":
            return ToolResult.text(str(j.get("joke") or "").strip())
        return ToolResult.text(f"{j.get('setup')}\n→ {j.get('delivery')}")


class _Quote(Tool):
    name = "quote"
    description = "A random famous quote with its author (ZenQuotes)."

    def run(self, ctx, **kw):
        st, j = _http_json("https://zenquotes.io/api/random", timeout=10)
        if st != 200 or not isinstance(j, list) or not j:
            return ToolResult.error("Quote service unavailable — try "
                                    "again.")
        q = j[0]
        return ToolResult.text(f"\"{q.get('q', '')}\"\n  — {q.get('a', '')}")


class _Trivia(Tool):
    name = "trivia"
    description = ("A random trivia question (Open Trivia DB). Ask it, "
                   "then reveal/grade the answer from the hidden key.")
    params = (ToolParam("category", "string",
                        "Optional category id 9-32 (see OpenTDB)",
                        required=False),)

    def run(self, ctx, category="", **kw):
        import html as _html
        # OpenTDB returns HTML-escaped text; we unescape below
        url = "https://opentdb.com/api.php?amount=1"
        if str(category or "").strip().isdigit():
            url += "&category=" + str(int(str(category).strip()))
        st, j = _http_json(url, timeout=10)
        results = j.get("results") if isinstance(j, dict) else None
        if st != 200 or not results:
            return ToolResult.error("Trivia service unavailable — try "
                                    "again.")
        r = results[0]
        q = _html.unescape(str(r.get("question") or ""))
        correct = _html.unescape(str(r.get("correct_answer") or ""))
        wrong = [_html.unescape(x) for x in (r.get("incorrect_answers") or [])]
        opts = wrong + [correct]
        _rnd.shuffle(opts)
        letters = "ABCD"
        shown = "\n".join(f"{letters[i]}) {o}" for i, o in enumerate(opts))
        key = letters[opts.index(correct)]
        return ToolResult.text(
            f"Category: {r.get('category', '?')} · {r.get('difficulty', '?')}\n"
            f"{q}\n{shown}\nCorrect: {key} ({correct}) — ask the user "
            "first, then grade their reply.")


class _Magic8(Tool):
    name = "magic_8ball"
    description = "Ask the magic 8-ball a yes/no question."
    params = (ToolParam("question", "string", "Your yes/no question"),)

    ANSWERS = ("It is certain", "It is decidedly so", "Without a doubt",
               "Yes definitely", "You may rely on it", "As I see it, yes",
               "Most likely", "Outlook good", "Yes", "Signs point to yes",
               "Reply hazy, try again", "Ask again later",
               "Better not tell you now", "Cannot predict now",
               "Concentrate and ask again", "Don't count on it",
               "My reply is no", "My sources say no",
               "Outlook not so good", "Very doubtful")

    def run(self, ctx, question="", **kw):
        q = str(question or "").strip()
        if not q:
            return ToolResult.error("Ask a question first.")
        return ToolResult.text(f"🎱 {_sec.choice(self.ANSWERS)}.")


class FunPlugin(Plugin):
    id = "fun"
    name = "Fun & games"
    icon = ft.Icons.EMOJI_EMOTIONS
    description = ("Jokes, famous quotes, trivia questions and the magic "
                   "8-ball.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_Joke(), _Quote(), _Trivia(), _Magic8()]


# --------------------------------------------------------------- music plugin
class _MusicSearch(Tool):
    name = "music_search"
    description = ("Find songs/albums: title, artist, album and a 30s "
                   "preview link (Apple iTunes search).")
    params = (ToolParam("query", "string", "Song, artist or album"),
              ToolParam("limit", "number", "Results (default 5, max 10)",
                        required=False))

    def run(self, ctx, query="", limit=5, **kw):
        q = str(query or "").strip()
        if not q:
            return ToolResult.error("Search for what?")
        try:
            n = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            n = 5
        st, j = _http_json("https://itunes.apple.com/search?term="
                           + urllib.parse.quote(q)
                           + f"&limit={n}&entity=song")
        results = j.get("results") if isinstance(j, dict) else None
        if st != 200 or not results:
            return ToolResult.text(f"No results for '{query}'.")
        rows = []
        for r in results:
            line = f"{r.get('trackName', '?')} — {r.get('artistName', '?')}"
            if r.get("collectionName"):
                line += f" · {r['collectionName']}"
            if r.get("previewUrl"):
                line += f"\n  preview: {r['previewUrl']}"
            rows.append(line)
        return ToolResult.text("\n".join(rows))


class MusicPlugin(Plugin):
    id = "music"
    name = "Music search"
    icon = ft.Icons.MUSIC_NOTE
    description = ("Look up songs: artist, album and a 30-second preview "
                   "link (iTunes).")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_MusicSearch()]


# ------------------------------------------------------------- sunmoon plugin
def _geocode_first(place: str):
    """Nominatim first hit (lat, lon, display) or (None, None, reason)."""
    st, j = _http_json(
        "https://nominatim.openstreetmap.org/search?q="
        + urllib.parse.quote(str(place)) + "&format=json&limit=1",
        headers={"Accept-Language": "en"})
    if st != 200 or not isinstance(j, list):
        return None, None, f"geocoder said HTTP {st}"
    if not j:
        return None, None, f"couldn't find '{place}'"
    hit = j[0]
    return str(hit.get("lat", "")), str(hit.get("lon", "")), str(hit.get("display_name", ""))


class _SunTimes(Tool):
    name = "sun_times"
    description = ("Sunrise, sunset and day length for a place "
                   "(sunrise-sunset.org).")
    params = (ToolParam("place", "string", "City or address"),
              ToolParam("date", "string", "YYYY-MM-DD (default today)",
                        required=False))

    def run(self, ctx, place="", date="", **kw):
        p = str(place or "").strip()
        if not p:
            return ToolResult.error("Which place?")
        d = str(date or "").strip()
        if d and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", d):
            return ToolResult.error("Date should be YYYY-MM-DD.")
        lat, lon, where = _geocode_first(p)
        if lat is None:
            return ToolResult.error(f"Couldn't locate '{p}' ({where}).")
        url = ("https://api.sunrise-sunset.org/json?lat=" + lat
               + "&lng=" + lon + "&formatted=0"
               + (f"&date={d}" if d else ""))
        st, j = _http_json(url, timeout=12)
        res = j.get("results") if isinstance(j, dict) else None
        if st != 200 or not res:
            return ToolResult.error(f"Sun service said HTTP {st}.")

        def _fmt(iso: str) -> str:
            try:
                dt = _dt.datetime.fromisoformat(iso)
                return dt.strftime("%H:%M") + " local"
            except ValueError:
                return iso or "?"
        day = res.get("day_length")
        hours = int(day) // 3600 if day else 0
        mins = (int(day) % 3600) // 60 if day else 0
        return ToolResult.text(
            f"{where}\n"
            f"Sunrise {_fmt(res.get('sunrise', ''))} · "
            f"sunset {_fmt(res.get('sunset', ''))}\n"
            f"Day length {hours}h {mins}m · solar noon "
            f"{_fmt(res.get('solar_noon', ''))}")


class _MoonPhase(Tool):
    name = "moon_phase"
    description = "Moon phase and illumination for a date (default today)."
    params = (ToolParam("date", "string", "YYYY-MM-DD (default today)",
                        required=False),)

    PHASES = ("New moon", "Waxing crescent", "First quarter",
              "Waxing gibbous", "Full moon", "Waning gibbous",
              "Last quarter", "Waning crescent")

    def run(self, ctx, date="", **kw):
        d = str(date or "").strip()
        if d:
            ymd = _parse_ymd(d)
            if ymd is None:
                return ToolResult.error("Date should be YYYY-MM-DD.")
            day = _dt.date(*ymd)
        else:
            day = _dt.date.today()
        jd = _jd_greg(day.year, day.month, day.day) + 0.5
        synodic = 29.53058867
        age = (jd - 2451550.1) % synodic
        idx = int(age / synodic * 8 + 0.5) % 8
        illum = (1 - _m.cos(2 * _m.pi * age / synodic)) / 2
        icons = ("🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘")
        return ToolResult.text(
            f"{icons[idx]} {self.PHASES[idx]} — {illum * 100:.0f}% "
            f"illuminated (moon age {age:.1f} days) on {day.isoformat()}",
            phase=self.PHASES[idx])


class SunmoonPlugin(Plugin):
    id = "sunmoon"
    name = "Sun & moon"
    icon = ft.Icons.DARK_MODE
    description = ("Sunrise/sunset times for any place and moon phase "
                   "with illumination.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_SunTimes(), _MoonPhase()]


# ------------------------------------------------------------- prayers plugin
class _PrayerTimes(Tool):
    name = "prayer_times"
    description = ("Daily Muslim prayer times for a city (Aladhan API): "
                   "Fajr, Dhuhr, Asr, Maghrib, Isha. Country helps "
                   "disambiguate the city.")
    params = (ToolParam("city", "string", "e.g. Isfahan"),
              ToolParam("country", "string", "e.g. Iran",
                        required=False))

    def run(self, ctx, city="", country="", **kw):
        c = str(city or "").strip()
        if not c:
            return ToolResult.error("Which city?")
        url = ("https://api.aladhan.com/v1/timingsByCity?city="
               + urllib.parse.quote(c))
        cc = str(country or "").strip()
        if cc:
            url += "&country=" + urllib.parse.quote(cc)
        st, j = _http_json(url, timeout=12)
        data = j.get("data") if isinstance(j, dict) else None
        if st != 200 or not isinstance(data, dict):
            return ToolResult.error(f"Prayer-time service said HTTP "
                                    f"{st} — try city + country.")
        timings = data.get("timings", {}) or {}
        date = (data.get("date") or {}).get("readable", "")
        order = ("Fajr", "Sunrise", "Dhuhr", "Asr", "Sunset",
                 "Maghrib", "Isha")
        rows = [f"{k}: {str(timings.get(k, '')).split(' ')[0]}"
                for k in order if timings.get(k)]
        return ToolResult.text(
            (f"{c}" + (f", {cc}" if cc else "") +
             (f" — {date}" if date else "")
             + "\n" + "\n".join(rows)))


class PrayersPlugin(Plugin):
    id = "prayers"
    name = "Prayer times"
    icon = ft.Icons.MOSQUE
    description = "Daily prayer times (Fajr..Isha) for any city (Aladhan)."
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_PrayerTimes()]


# --------------------------------------------------------------- world plugin
class _WorldClock(Tool):
    name = "world_clock"
    description = ("Current time in several cities at once "
                   "(comma-separated, IANA zones on device). e.g. "
                   "'Tehran, London, New York, Tokyo'.")
    params = (ToolParam("cities", "string", "Cities to show"),)

    def run(self, ctx, cities="", **kw):
        if _ZoneInfo is None:
            return ToolResult.error("Time-zone data isn't available on "
                                    "this build — use the time plugin's "
                                    "offset conversion instead.")
        names = [x.strip() for x in str(cities or "").split(",")
                 if x.strip()]
        if not names:
            return ToolResult.error("Which cities? e.g. Tehran, London, "
                                    "New York")
        _ZONE_HINTS = {"tehran": "Asia/Tehran", "london": "Europe/London",
                       "paris": "Europe/Paris", "berlin": "Europe/Berlin",
                       "moscow": "Europe/Moscow", "dubai": "Asia/Dubai",
                       "new york": "America/New_York",
                       "los angeles": "America/Los_Angeles",
                       "chicago": "America/Chicago",
                       "toronto": "America/Toronto",
                       "saopaulo": "America/Sao_Paulo",
                       "tokyo": "Asia/Tokyo", "seoul": "Asia/Seoul",
                       "beijing": "Asia/Shanghai",
                       "shanghai": "Asia/Shanghai",
                       "singapore": "Asia/Singapore",
                       "delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata",
                       "sydney": "Australia/Sydney",
                       "auckland": "Pacific/Auckland", "cairo": "Africa/Cairo",
                       "istanbul": "Europe/Istanbul", "isfahan": "Asia/Tehran"}
        rows = []
        now = _dt.datetime.now(_dt.timezone.utc)
        for name in names[:8]:
            zone = None
            try:
                zone = _ZoneInfo(_ZONE_HINTS.get(name.lower(), name
                                                 .title().replace(" ", "_")))
            except Exception:  # noqa: BLE001
                zone = None
            if zone is None:
                rows.append(f"{name}: (unknown time zone — use an IANA "
                            "name like Asia/Tehran)")
                continue
            local = now.astimezone(zone)
            rows.append(f"{name}: {local.strftime('%Y-%m-%d %H:%M')} "
                        f"({local.strftime('%A')})")
        return ToolResult.text("\n".join(rows))


class WorldPlugin(Plugin):
    id = "world"
    name = "World clock"
    icon = ft.Icons.ACCESS_TIME
    description = ("Current time in several cities at once — perfect for "
                   "planning calls across time zones.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_WorldClock()]


# ----------------------------------------------------------- bookmarks plugin
class _BmAdd(Tool):
    name = "bookmark_add"
    description = ("Save a link to read later (persistent list, shared "
                   "across chats).")
    params = (ToolParam("url", "string", "The http(s) URL"),
              ToolParam("title", "string", "Short title", required=False))

    def run(self, ctx, url="", title="", **kw):
        u = str(url or "").strip()
        if not _ok_url(u):
            if "." in u and " " not in u:
                u = "https://" + u
            else:
                return ToolResult.error("That doesn't look like a URL.")
        bm = _pdata_load(ctx.app, "bookmarks", [])
        if not isinstance(bm, list):
            bm = []
        entry = {"id": uuid.uuid4().hex[:6], "url": u[:600],
                 "title": str(title or "")[:80], "ts": time.time()}
        bm.append(entry)
        if not _pdata_save(ctx.app, "bookmarks", bm):
            return ToolResult.error("Couldn't save the bookmark.")
        return ToolResult.text(f"Bookmarked: {entry['title'] or u}",
                               id=entry["id"])


class _BmList(Tool):
    name = "bookmarks_list"
    description = "All saved bookmarks (newest last)."

    def run(self, ctx, **kw):
        bm = _pdata_load(ctx.app, "bookmarks", [])
        if not isinstance(bm, list) or not bm:
            return ToolResult.text("No bookmarks saved yet.")
        rows = [f"[{b.get('id')}] {b.get('title') or b.get('url', '')}"
                f"\n  {b.get('url', '')}"
                for b in bm[-25:]]
        return ToolResult.text("\n".join(rows))


class _BmRemove(Tool):
    name = "bookmark_remove"
    description = "Delete a bookmark by id."
    danger = True
    params = (ToolParam("id", "string", "Bookmark id"),)

    def run(self, ctx, id="", **kw):
        bm = _pdata_load(ctx.app, "bookmarks", [])
        if not isinstance(bm, list):
            bm = []
        bid = str(id or "").strip().lower()
        keep = [b for b in bm if str(b.get("id", "")).lower() != bid]
        if len(keep) == len(bm):
            return ToolResult.error(f"No bookmark with id '{id}'.")
        _pdata_save(ctx.app, "bookmarks", keep)
        return ToolResult.text(f"Removed bookmark [{bid}].")


class BookmarksPlugin(Plugin):
    id = "bookmarks"
    name = "Read-later bookmarks"
    icon = ft.Icons.BOOKMARK
    description = ("Save links to read later; list and remove them any "
                   "time.")
    default_on = False
    version = "1.0.0"

    def tools(self):
        return [_BmAdd(), _BmList(), _BmRemove()]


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
        # flet 1.1 has no Page.launch_url; hop onto the app's event loop
        # (tools may run in executor threads) and use the UrlLauncher
        try:
            loop = _MAIN_LOOP[0]
            if loop is None or loop.is_closed():
                return ToolResult.error("App not ready to open URLs.")
            asyncio.run_coroutine_threadsafe(open_url(ctx.page, u), loop)
            return ToolResult.text(f"Opening {u}.")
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


class _DevStorage(Tool):
    name = "storage_stats"
    description = ("What's stored in the app: chats, notes, to-dos, "
                   "schedules and workspace files, with sizes.")
    ui = True

    def run(self, ctx, **kw):
        app = ctx.app
        store = getattr(app, "store", None)
        if store is None:
            return ToolResult.error("Store unavailable.")
        try:
            chats = len(store.list_chats())
            notes = len(_pdata_load(app, "notes", []) or [])
            todos = len(_pdata_load(app, "todos", []) or [])
            sched = len([x for x in store.load_schedules()
                         if x.enabled and not x.done])
            ws_files = 0
            ws_bytes = 0
            if store.workspaces_dir.is_dir():
                for p in store.workspaces_dir.rglob("*"):
                    if p.is_file():
                        ws_files += 1
                        ws_bytes += p.stat().st_size
            lines = [
                f"Chats: {chats}",
                f"Notes: {notes} · To-dos: {todos} · Active schedules: {sched}",
                f"Workspace files: {ws_files} ({ws_bytes:,} B)",
                f"App version: {APP_VERSION}"]
            return ToolResult.text("@N@".join(lines))
        except Exception as ex:  # noqa: BLE001
            return ToolResult.error(f"Couldn't read storage: {ex}")


class _DevUsage(Tool):
    name = "usage_stats"
    description = ("This month's Groq usage: requests and tokens per "
                   "model, and remaining rate-limit windows.")
    ui = True

    def run(self, ctx, **kw):
        try:
            allu = ctx.app.store.usage.load_all()
        except Exception:  # noqa: BLE001
            allu = {}
        if not allu:
            return ToolResult.text("No usage recorded yet.")
        lines = []
        for model, u in sorted(allu.items(),
                               key=lambda kv: -kv[1].tokens_used):
            lines.append(f"{model}: {u.requests_used} requests, "
                         f"{u.tokens_used:,} tokens")
            if u.limit_requests or u.limit_tokens:
                left_r = (f"{u.remaining_requests}/{u.limit_requests} requests"
                          if u.limit_requests else "")
                left_t = (f"{u.remaining_tokens:,}/{u.limit_tokens:,} tokens"
                          if u.limit_tokens else "")
                sep = " · " if left_r and left_t else ""
                lines.append(f"  window: {left_r}{sep}{left_t}")
        return ToolResult.text("@N@".join(lines[:24]))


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
                _DevSetTheme(), _DevNewChat(), _DevStorage(), _DevUsage()]


# ------------------------------------------------------------------- manager
class PluginManager:
    """Registry + safe execution. One instance lives on TakApp."""
    def __init__(self, store: "Store"):
        self.store = store
        self._plugins: dict[str, Plugin] = {}
        self.load_errors: list[str] = []
        self._external_ids: list[str] = []      # v1.9: for delete/rename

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
        loaded_ids: list[str] = []
        for f in files:
            try:
                sp = _ilu.spec_from_file_location(f"tak_plugin_{f.stem}", f)
                mod = _ilu.module_from_spec(sp)
                # the framework API is pre-injected: plugins just subclass,
                # no imports needed (v1.9: + stdlib + helper modules)
                for _api in ("Plugin", "Tool", "ToolResult", "ToolParam",
                             "SecretSpec", "ft",
                             "re", "json", "time", "urllib", "_dt", "_m",
                             "_rnd", "_sec", "_http_json", "_http_bytes",
                             "_pnum", "_safe_eval"):
                    setattr(mod, _api, globals()[_api])
                sp.loader.exec_module(mod)
                plug = getattr(mod, "PLUGIN", None)
                if isinstance(plug, Plugin) and plug.id:
                    self.register(plug)
                    loaded_ids.append(plug.id)
                else:
                    self.load_errors.append(f"{f.name}: no PLUGIN instance")
            except Exception as ex:  # noqa: BLE001
                self.load_errors.append(f"{f.name}: {ex}")
        # v1.9: drop registrations whose file vanished (deleted/renamed
        # in the Studio) so they disappear from Settings and the manifest
        for pid in list(self._external_ids):
            if pid not in loaded_ids:
                self._plugins.pop(pid, None)
        self._external_ids = loaded_ids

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


_PAGE_REF: list = [None]
# main event-loop reference: sync tool code (executor threads) uses it to
# hop back onto the loop for async helpers (open_url etc.)
_MAIN_LOOP: list = [None]   # set by TakApp.__init__ (module-level singleton)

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
        toast(page, _t("Copied"))
    except Exception:  # noqa: BLE001
        toast(page, _t("Copy failed"), error=True)


# ---------------------------------------------------------------- TTS player
async def speak_text(page: ft.Page, prefs: "Prefs", text: str) -> None:
    """Speak `text` aloud through Groq's TTS endpoint with the SAME API key
    used for chat (no extra signup). The Audio service plays the returned
    WAV bytes directly. One clip at a time; tapping another bubble's
    speaker stops the previous clip. flet-audio missing → friendly error."""
    if not _HAS_FLET_AUDIO:
        toast(page, _t("Audio playback isn't available in this build"), error=True)
        return
    if not getattr(prefs, "tts_enabled", True):
        return
    if not prefs.api_key:
        toast(page, _t("Add your Groq API key first (Settings)"), error=True)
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
        if getattr(ex, "kind", "") == "license":
            _license_dialog(page, ex.message)
        else:
            toast(page, _t("TTS failed: {ex}", ex=ex.message), error=True)
    except Exception as ex:  # noqa: BLE001
        toast(page, _t("TTS failed: {ex}", ex=ex), error=True)


async def _tts_license_dialog(page: ft.Page, message: str) -> None:
    """TTS 403/license: explain + take the user straight to the Groq
    console where the one-time model agreement lives."""
    def _open():
        asyncio.ensure_future(
            open_url(page, "https://console.groq.com/playground"))
    page.show_dialog(ft.AlertDialog(
        modal=True,
        title=ft.Text(_t("One-time TTS license")),
        content=ft.Text(message, size=TS_BODY_MD),
        actions=[
            ft.TextButton(content=ft.Text(_t("Not now")),
                          on_click=lambda e: _close()),
            ft.FilledButton(content=ft.Text(_t("Open Groq console")),
                            on_click=lambda e: (_open(), _close())),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    ))

    def _close():
        try:
            page.pop_dialog()
        except Exception:  # noqa: BLE001
            pass


def _license_dialog(page: ft.Page, message: str) -> None:
    asyncio.ensure_future(_tts_license_dialog(page, message))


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


def _sheet_grabber() -> ft.Control:
    """M3 bottom-sheet drag handle: a centered 36x4 pill. Purely visual
    affordance (taps still close via the X or scrim), but every sheet
    having one keeps drag-to-dismiss discoverable."""
    return ft.Container(
        width=36, height=4, border_radius=R_FULL,
        bgcolor=ft.Colors.with_opacity(0.30, ft.Colors.OUTLINE),
        alignment=ft.Alignment.CENTER,
    )


def _empty_state(icon, title: str, hint: str, *, dark: bool,
                 cta: str = "", on_cta=None, cta_icon=None) -> ft.Control:
    """Consistent empty-state pattern: icon in a tonal circle, title, hint,
    optional CTA. Used by every list surface (chats, search, schedules,
    templates, chat)."""
    kids: list[ft.Control] = [
        ft.Container(
            width=96, height=96, alignment=ft.Alignment.CENTER,
            bgcolor=ft.Colors.with_opacity(0.14, ft.Colors.OUTLINE),
            border_radius=R_FULL,
            content=ft.Icon(icon, size=44,
                            color=ft.Colors.ON_SURFACE),
        ),
        ft.Text(_t(title), size=TS_TITLE_LG, weight=ft.FontWeight.W_600),
        ft.Text(_t(hint), size=TS_BODY_MD,
                color=ft.Colors.with_opacity(0.85, ft.Colors.ON_SURFACE),
                text_align=ft.TextAlign.CENTER),
    ]
    if cta:
        kids.append(ft.Container(height=8))
        kids.append(ft.FilledButton(
            content=ft.Text(_t(cta), weight=ft.FontWeight.W_600),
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
                   on_yes=None, yes_text: str = "Delete", danger: bool = True) -> None:  # noqa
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
                      ft.Text(_t(title), weight=ft.FontWeight.W_600)], spacing=8),
        content=ft.Text(_t(body), size=14),
        actions=[
            ft.TextButton(_t("Cancel"), on_click=lambda _: page.pop_dialog()),
            ft.FilledButton(content=ft.Text(_t(yes_text)), bgcolor=color,
                            on_click=_yes),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    page.show_dialog(dlg)


def prompt_dialog(page: ft.Page, title: str, *, label: str = "", value: str = "",
                  ok_text: str = "Save", on_ok=None) -> None:
    """One-field modal: on_ok(new_text) is called (coroutine allowed)."""
    ok_btn = ft.FilledButton(content=ft.Text(_t(ok_text)), on_click=lambda e: _ok())

    def _sync_ok():
        ok_btn.disabled = not (tf.value or "").strip()

    tf = ft.TextField(label=_t(label), value=value, border_radius=R_FIELD, filled=True,
                      autofocus=True, on_submit=lambda e: _ok(),
                      on_change=lambda e: (_sync_ok(), page.update()))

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
                      ft.Text(_t(title), weight=ft.FontWeight.W_600)], spacing=8),
        # responsive width: fixed 320px + Material dialog insets overflows
        # screens narrower than ~400px (Flutter striped banner). expand=True
        # makes the field take whatever width the dialog gets on a phone.
        content=ft.Container(content=tf, expand=True),
        actions=[
            ft.TextButton(_t("Cancel"), on_click=lambda _: page.pop_dialog()),
            ok_btn,
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    _sync_ok()
    page.show_dialog(dlg)
# ============================================================ message bubble
_CODE_FENCE_RE = re.compile(r"```([\w+#.-]*)\n(.*?)```", re.S)



# ------------------------------------------------- plugin display names
# v1.12.1: Persian display names/descriptions for the plugin rows and
# dialogs. Function schemas sent to the model intentionally stay English.
PLUGIN_FA: dict = {
    "Workspace files": "پرونده‌های فضای کاری",
    "Web fetch": "خواندن صفحه وب",
    "GitHub": "گیت‌هاب",
    "Gmail": "جیمیل",
    "Device & app control": "کنترل دستگاه و برنامه",
    "Time & dates": "زمان و تاریخ",
    "Calculator & units": "ماشین‌حساب و یکاها",
    "Text utilities": "ابزارهای متن",
    "Random & dice": "تصادفی و تاس",
    "Passwords": "گذرواژه‌ها",
    "Colors": "رنگ‌ها",
    "Notes": "یادداشت‌ها",
    "To-do list": "فهرست کارها",
    "Reminders": "یادآورها",
    "Weather": "آب‌وهوا",
    "News": "اخبار",
    "Wikipedia": "ویکی‌پدیا",
    "Dictionary": "فرهنگ لغت",
    "Translate": "ترجمه",
    "Currency": "ارز",
    "Crypto prices": "قیمت ارز دیجیتال",
    "QR codes": "کدهای QR",
    "Maps & places": "نقشه و مکان‌ها",
    "HTTP tester": "آزمونگر HTTP",
    "URL shortener": "کوتاه‌ساز لینک",
    "Calendars (Jalali & Hijri)": "تقویم (شمسی و قمری)",
    "Events countdown": "شمارش معکوس رویدادها",
    "Habit tracker": "عادت‌ها",
    "Expenses & budget": "هزینه و بودجه",
    "Subscriptions": "اشتراک‌ها",
    "Flashcards": "فلش‌کارت‌ها",
    "Country facts": "اطلاعات کشورها",
    "Book search": "جست‌وجوی کتاب",
    "Recipes": "دستور پخت",
    "Public holidays": "تعطیلات رسمی",
    "Numbers & numerals": "اعداد و ارقام",
    "Grades & GPA": "نمره و معدل",
    "Regex tester": "آزمونگر عبارت باقاعده",
    "UUIDs, hashes, tokens": "شناسه، هش و توکن",
    "Subnet calculator": "ماشین‌حساب ساب‌نت",
    "IP & network": "IP و شبکه",
    "RSS reader": "خوانندهٔ RSS",
    "Lorem ipsum": "متن ساختگی (Lorem)",
    "Text diff": "تفاوت متن",
    "Text analysis": "تحلیل متن",
    "Finance calculators": "ماشین‌حساب مالی",
    "Shopping helpers": "کمک‌خرید",
    "Health calculators": "محاسبه‌گرهای سلامت",
    "Search chat history": "جست‌وجوی تاریخچهٔ گفت‌وگوها",
    "Fun & games": "سرگرمی و بازی",
    "Music search": "جست‌وجوی موسیقی",
    "Sun & moon": "خورشید و ماه",
    "Prayer times": "اوقات شرعی",
    "World clock": "ساعت جهانی",
    "Read-later bookmarks": "نشانک‌های بعداً بخوانید",
}

PLUGIN_DESC_FA: dict = {
    "Workspace files": "خواندن، نوشتن، فهرست‌کردن و حذف پرونده‌های متنی در فضای کاری خصوصی هر گفت‌وگو. دستورهای /ls و /read و /write و /rm هم بدون مدل کار می‌کنند.",
    "Web fetch": "خواندن یک صفحه یا API عمومی برای مدل. فقط خواندنی — بدون کوکی و بدون ورود.",
    "GitHub": "کار با گیت‌هاب: فهرست/خواندن/نوشتن پرونده‌ها (کامیت)، مدیریت ایشوها و ساخت مخزن. به توکن دسترسی شخصی با دسترسی repo نیاز دارد.",
    "Gmail": "ارسال ایمیل از حساب جیمیل شما. به آدرس شما به‌علاوهٔ رمز اپ (Google Account ← Security ← 2-Step Verification ← App passwords) نیاز دارد. فقط روی همین دستگاه ذخیره می‌شود.",
    "Device & app control": "کنش‌های کوچک دستگاه: باز کردن لینک، کپی در کلیپ‌بورد، بنر درون‌برنامه‌ای، لرزش، تغییر پوسته و شروع گفت‌وگوی جدید.",
    "Time & dates": "ساعت فعلی، تبدیل منطقهٔ زمانی (با نام IANA و اختلاف ساعت)، اختلاف تاریخ‌ها و شمارش معکوس.",
    "Calculator & units": "محاسبات دقیق (بدون حدس) و تبدیل یکاها: طول، جرم، حجم، داده، سرعت و دما.",
    "Text utilities": "شمارش واژه، تغییر بزرگی/کوچکی حروف، عملیات خطی (مرتب‌سازی/حذف تکراری)، base64، کدگذاری URL و مرتب‌سازی JSON.",
    "Random & dice": "تاس، شیر یا خط، اعداد تصادفی، انتخاب از فهرست و به‌هم‌ریختن.",
    "Passwords": "تولید گذرواژه و عبارت‌رمز قوی؛ تخمین قدرت گذرواژه‌های موجود.",
    "Colors": "تبدیل hex/rgb/hsl، بررسی کنتراست WCAG و تولید پالت رنگ برای طراحان.",
    "Notes": "یادداشت‌های ماندگار مشترک بین همهٔ گفت‌وگوها — ذخیره، فهرست، جست‌وجو و حذف.",
    "To-do list": "آیتم‌های کار ماندگار: افزودن، فهرست، انجام، بازگشایی و پاک‌کردن — مشترک بین همهٔ گفت‌وگوها.",
    "Reminders": "یادآورهای زمان‌دار که به‌صورت پیام در همین گفت‌وگو می‌رسند — با زمان‌بند برنامه (در حین باز بودن اجرا و هنگام باز شدن جبران می‌شود).",
    "Weather": "وضعیت فعلی و پیش‌بینی ۲ روزه برای هر شهر.",
    "News": "جست‌وجوی جدیدترین عناوین هر موضوع (Google News RSS).",
    "Wikipedia": "جست‌وجو و خواندن خلاصه‌های ویکی‌پدیا.",
    "Dictionary": "تعریف انگلیسی، آوانگاری، مثال و مترادف‌ها.",
    "Translate": "ترجمهٔ متن بین حدود ۳۰ زبان (MyMemory رایگان).",
    "Currency": "تبدیل لحظه‌ای ارز (نرخ‌های مرجع ECB) — دلار، یورو، پوند، یِن، یوان و حدود ۳۰ ارز اصلی.",
    "Crypto prices": "قیمت لحظه‌ای ارزهای دیجیتال و جدول ۱۰ مورد برتر (CoinGecko).",
    "QR codes": "ساخت کد QR (ذخیره به‌صورت PNG در فضای کاری گفت‌وگو).",
    "Maps & places": "یافتن مختصات هر مکان و لینک نقشه (OpenStreetMap).",
    "HTTP tester": "درخواست خام HTTP به هر نشانی — وضعیت، سرصفحه‌ها و بدنه. GET بی‌خطر است؛ برای بقیهٔ متدها اول اجازه می‌گیرد.",
    "URL shortener": "تبدیل لینک‌های بلند به لینک کوتاه is.gd.",
    "Calendars (Jalali & Hijri)": "تبدیل تاریخ میلادی ↔ شمسی (جلالی) ↔ قمری (تقریبی)، تقویم ماهانه و محاسبهٔ سن.",
    "Events countdown": "رویدادهای ذخیره‌شده (تولد، سفر، ضرب‌الاجل) با روزهای باقی‌ماندهٔ زنده، مشترک بین گفت‌وگوها.",
    "Habit tracker": "عادت‌های روزانه با ثبت انجام و شمارش پیوستگی — مطالعه، ورزش، زبان، هرچیزی.",
    "Expenses & budget": "ثبت هزینه‌ها، مجموع ماهانه به تفکیک دسته و بودجهٔ خرج با پیشرفت.",
    "Subscriptions": "دنبال‌کردن اشتراک‌های تکرارشونده با هزینهٔ معادل ماهانه و تاریخ تمدید.",
    "Flashcards": "ذخیرهٔ فلش‌کارت و خودآزمایی — پرسش‌ها بدون پاسخ برمی‌گردند و پاسخ‌ها با پاسخ ذخیره‌شده نمره می‌گیرند.",
    "Country facts": "پایتخت، منطقه، سطح درآمد، مختصات و جمعیت هر کشور (داده‌های باز بانک جهانی).",
    "Book search": "یافتن کتاب با عنوان یا نویسنده (Open Library، بیش از ۲۰ میلیون عنوان).",
    "Recipes": "جست‌وجوی غذا و دریافت مواد لازم + مراحل (TheMealDB).",
    "Public holidays": "تعطیلات رسمی هر کشور/سال با نام محلی (Nager.Date، حدود ۱۱۰ کشور).",
    "Numbers & numerals": "حقایق اعداد، تبدیل اعداد رومی و تبدیل مبنای ۲ تا ۳۶ (دودویی/شانزده‌ای/هشت‌ای).",
    "Grades & GPA": "معدل وزنی از نمره‌های حرفی و نمرهٔ لازم در امتحان پایانی برای رسیدن به هدف.",
    "Regex tester": "آزمون عبارت‌های باقاعده (تطبیق‌ها با موقعیت) و جایگزینی — با نگارش پایتون.",
    "UUIDs, hashes, tokens": "ساخت UUID، هش متن (md5/sha1/sha256/sha512) و توکن‌های تصادفی امن.",
    "Subnet calculator": "ریاضیات IPv4 CIDR: بازه‌ها، ماسک، broadcast و تعداد میزبان.",
    "IP & network": "IP عمومی، جست‌وجوی DNS و بررسی پورت TCP — برای عیب‌یابی شبکه کاربردی.",
    "RSS reader": "خواندن هر فید RSS/Atom (وبلاگ، پادکست، سایت خبری).",
    "Lorem ipsum": "تولید جملات و بندهای ساختگی Lorem Ipsum.",
    "Text diff": "تفاوت یکپارچه بین دو متن — دقیقاً ببین چه چیزی تغییر کرده.",
    "Text analysis": "شباهت متن (سبک سرقت ادبی) و استخراج کلیدواژه با بسامد واژه.",
    "Finance calculators": "قسط وام، سود مرکب و برنامه‌ریزی هدف پس‌انداز.",
    "Shopping helpers": "مقایسهٔ قیمت واحد (ارزان‌ترین گزینه)، تقسیم حساب و انعام و محاسبهٔ تخفیف.",
    "Health calculators": "BMI (با بازهٔ سالم)، کالری روزانه (Mifflin-St Jeor) و آب لازم بدن.",
    "Search chat history": "جست‌وجو در همهٔ گفت‌وگوهای گذشتهٔ شما روی همین دستگاه (خصوصی و محلی).",
    "Fun & games": "جوک، نقل‌قول‌های معروف، پرسش‌های اطلاعات عمومی و توپ جادویی ۸.",
    "Music search": "یافتن آهنگ‌ها: خواننده، آلبوم و لینک پیش‌نمایش ۳۰ ثانیه‌ای (iTunes).",
    "Sun & moon": "زمان طلوع و غروب هر مکان و فاز ماه با درصد روشنایی.",
    "Prayer times": "اوقات روزانهٔ نماز (صبح تا عشا) برای هر شهر (Aladhan).",
    "World clock": "ساعت فعلی چند شهر به‌طور همزمان — برای هماهنگی تماس‌ها میان منطقه‌های زمانی.",
    "Read-later bookmarks": "ذخیرهٔ لینک برای بعداً؛ فهرست و حذف در هر زمان.",
}


def p_disp(name: str) -> str:
    """Plugin display name in the current language."""
    return PLUGIN_FA.get(name, name) if is_fa() else name


def p_disp_desc(name: str, desc: str) -> str:
    """Plugin display description in the current language."""
    return PLUGIN_DESC_FA.get(name, desc) if is_fa() else desc


def _t_slice(text: str, n: int) -> str:
    """Ellipsize AFTER translation (the old code sliced the English then
    showed a mixed line in fa)."""
    return text[:n] + ("…" if len(text) > n else "")


def _content_is_ltr(text: str) -> bool:
    """True when the text is predominantly Latin (English replies inside a
    Persian chat should render LTR — like ChatGPT's per-paragraph dir=auto)."""
    lat = sum(1 for ch in (text or "") if "a" <= ch.lower() <= "z")
    fa = sum(1 for ch in (text or "") if "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f")
    return fa == 0 or lat > fa * 2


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
            ft.Text(_t("Thinking…"), size=TS_BODY_MD, italic=True,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ], spacing=8)
    content = msg.content if msg.content.strip() else ("▌" if streaming else "")
    ltr = _content_is_ltr(content)
    # v1.12.1: plain English replies inside a Persian (RTL) chat render as
    # left-aligned Text — Markdown can't change base direction per control,
    # so non-markdown Latin content takes the Text path (align LEFT + LRM).
    if ltr and is_fa() and not _MD_SYNTAX.search(content):
        return ft.Text(content + _BIDI_LRM, selectable=True,
                       text_align=ft.TextAlign.LEFT, size=font_px,
                       color=ft.Colors.ON_SURFACE if dark else ft.Colors.ON_SURFACE)
    # short plain messages (no code, no newlines, short) measure their
    # intrinsic width so the bubble can hug the text; anything longer uses
    # the expanding Markdown (fit_content=False) that forces wrapping.
    hug = len(content) <= 80 and "\n" not in content and "```" not in content
    parts: list[ft.Control] = []
    pos = 0
    for m in _CODE_FENCE_RE.finditer(content):
        before = content[pos:m.start()]
        if before.strip():
            parts.append(_markdown(before, dark, hug=hug, font_px=font_px,
                                   rtl=(not _content_is_ltr(before))))
        parts.append(_code_card(m.group(1), m.group(2), dark,
                                line_numbers=line_numbers, wrap=wrap_code))
        pos = m.end()
    tail = content[pos:]
    if tail.strip() or not parts:
        parts.append(_markdown(tail, dark, hug=hug, font_px=font_px,
                               rtl=(not _content_is_ltr(tail))))
    return ft.Column(parts, spacing=8) if len(parts) > 1 else parts[0]


_BIDI_LRM = "\u200e"   # strong-L mark: anchors trailing neutrals (final period)
_BIDI_RLM = "\u200f"   # strong-R mark: same for Persian text in an LTR app
_MD_SYNTAX = __import__("re").compile(r"[*_`\[#|]|```|\n\s*[-+>]\s|\n\s*\d+\.\s")


def _bidi_anchor(text: str, rtl: Optional[bool]) -> str:
    """Markdown can't change base direction per control (tested against the
    flet engine: per-control rtl is ignored). But a trailing strong mark
    anchors the final period/paren so it doesn't jump to the line start."""
    if not text:
        return text
    if rtl is False:
        return text + _BIDI_LRM
    if rtl is True and not is_fa():
        return text + _BIDI_RLM     # Persian in an English-mode app
    return text


def _markdown(text: str, dark: bool, *, hug: bool = False,
              font_px: int = 15, rtl: Optional[bool] = None) -> ft.Markdown:
    md = ft.Markdown(
        _bidi_anchor(text, rtl), selectable=True,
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
            ft.Text(_t("Copy"), size=TS_LABEL_SM, color=dim, weight=ft.FontWeight.W_600),
        ], spacing=4),
        style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8, vertical=0)),
        tooltip=_t("Copy code"), on_click=_copy,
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
        shown = "\n".join(f"{i+1:>{pad}}  │ {ln}" for i, ln in enumerate(lines))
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
            content=ft.Text(_t("Save"), weight=ft.FontWeight.W_600, size=TS_BODY_MD),
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: on_edit_save() if on_edit_save else None,
        )
        cancel_btn = ft.OutlinedButton(
            content=ft.Text(_t("Cancel"), size=TS_BODY_MD),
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
            content=ft.Text(_t("edited"), size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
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
                ft.Text(_t("queued"), size=TS_LABEL_SM, color=ft.Colors.ON_SECONDARY_CONTAINER,
                        weight=ft.FontWeight.W_500),
                ft.Icon(ft.Icons.CLOSE, size=TS_LABEL_SM,
                        color=ft.Colors.ON_SECONDARY_CONTAINER),
            ], spacing=4),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.SECONDARY),
            border_radius=R_XS, ink=True,
            tooltip=_t("Queued — tap to remove"),
            on_click=lambda e, m=msg: on_queued_remove(m),
        ))
    elif msg.queued:
        chips.append(ft.Container(
            content=ft.Text(_t("queued"), size=TS_LABEL_SM,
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
                ft.Text(_t("Retry"), size=TS_LABEL_SM, color=ft.Colors.ERROR,
                        weight=ft.FontWeight.W_600),
            ], spacing=4),
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8, vertical=0)),
            tooltip=_t("Send this again"),
            on_click=lambda e, m=msg: asyncio.ensure_future(on_retry(m)),
        ))

    # copy affordance for code now lives INSIDE each code card (see
    # _code_card) — no more "Copy code N" chips cluttering the meta row.

    def _act(icon, label, cb):
        return ft.PopupMenuItem(icon=icon, content=ft.Text(_t(label)),
                               on_click=lambda _, f=cb: asyncio.ensure_future(f(msg)))

    menu_items = [
        _act(ft.Icons.EDIT, "Edit", on_edit or (lambda m: None)),
        _act(ft.Icons.CONTENT_COPY, "Copy", on_copy or (lambda m: None)),
    ]
    if not is_user and on_retry is not None:
        menu_items.append(_act(ft.Icons.REFRESH, "Retry", on_retry))
        if on_retry_edit is not None:
            menu_items.append(_act(ft.Icons.EDIT_NOTE,
                                   _t("Retry with edits…"), on_retry_edit))
    if not is_user and on_template is not None:
        menu_items.append(_act(ft.Icons.TEXT_SNIPPET,
                               _t("Save as template"), on_template))
    menu_items.append(_act(ft.Icons.DELETE_OUTLINE,
                           "Delete", on_delete or (lambda m: None)))

    actions_menu = ft.PopupMenuButton(
        icon=ft.Icons.MORE_VERT, icon_size=16,
        icon_color=ft.Colors.ON_SURFACE_VARIANT,
        tooltip=_t("Message actions"),
        # elevated surface: the menu used to blend into the bubbles
        bgcolor=(ft.Colors.SURFACE_CONTAINER_HIGH if dark
                 else ft.Colors.SURFACE_CONTAINER_HIGHEST),
        items=menu_items,
    )

    # speaker (TTS) button sits in the meta row for AI bubbles: one tap
    # speaks the whole reply (Groq TTS with the same key as chat)
    speak_btn = None
    if show_speak and not is_user and not streaming and not msg.error:
        speak_btn = ft.IconButton(
            icon=ft.Icons.RECORD_VOICE_OVER, icon_size=14,
            icon_color=ft.Colors.ON_SECONDARY_CONTAINER,
            tooltip=_t("Read aloud (Groq TTS — same key)"),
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
            ink=True, tooltip=_t("Tap for full time"), on_click=_toggle_ts,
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
        busy_tooltip = _t("Queue message (reply in progress)")
        # in-place editing state (ChatGPT-style): which msg is being edited
        self.editing_msg: Optional[Msg] = None
        self.edit_draft: str = ""
        # find-in-chat state (v1.3): query + which match is "current"
        self.find_query: str = ""
        self.find_pos: int = 0

        self.composer = ft.TextField(
            hint_text=_t("Message TakGroq…"),
            multiline=True, min_lines=1, max_lines=5,
            expand=True,   # keep stop/send buttons ON-screen (v1.11.1)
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
            icon_color="#FFFFFF", tooltip=_t("Stop"), visible=False,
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
            tooltip=_t("Jump to latest"), visible=False,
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
            tooltip=_t("Templates"),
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
        badge = (ft.Badge(label=ft.Text(_t("+{n}", n=n)), size=9,
                          color=ft.Colors.ON_SECONDARY,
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
                    content=ft.Text(_t("Explain something"), size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                    height=40, alignment=ft.Alignment.CENTER,
                    padding=ft.Padding.symmetric(horizontal=16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_FULL, ink=True,
                    on_click=lambda e: self._suggest("Explain "),
                ),
                ft.Container(
                    content=ft.Text(_t("Write code"), size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                    height=40, alignment=ft.Alignment.CENTER,
                    padding=ft.Padding.symmetric(horizontal=16),
                    bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=R_FULL, ink=True,
                    on_click=lambda e: self._suggest("Write code that "),
                ),
                ft.Container(
                    content=ft.Text(_t("Summarize a topic"), size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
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
                ft.Text(_t("Ask me anything"), size=TS_TITLE_LG, weight=ft.FontWeight.W_600),
                ft.Text(_t("Powered by Groq's fastest models."), size=TS_BODY_MD,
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
            asyncio.ensure_future(self.composer.focus())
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
            asyncio.ensure_future(self.composer.focus())   # keep typing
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

            toast_action(page, _t("Template deleted"), _t("Undo"), _undo)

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
                                  tooltip=_t("Delete template"),
                                  on_click=lambda e, tt=t: _del(tt)),
                ], spacing=8),
                padding=ft.Padding.symmetric(horizontal=12, vertical=4),
            ))
        if not rows:
            rows = [_empty_state(
                ft.Icons.TEXT_SNIPPET, "No templates yet",
                _t("Save one from a message's ⋮ menu → Save as template"),
                dark=dark)]
        sheet = ft.BottomSheet(
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=8),
                content=ft.Column([
                    _sheet_grabber(),
                    ft.Row([
                        ft.Text(_t("Templates"), size=16, weight=ft.FontWeight.W_700),
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=TS_TITLE_LG, tooltip=_t("Close"),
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
            write_widget_state(self.app)     # v1.11: widget snapshot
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
        write_widget_state(self.app)         # v1.11: widget snapshot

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
            # v1.11: a finished stream changes usage + maybe the queue —
            # refresh the home-screen widget snapshot
            write_widget_state(self.app)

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
        try:
            self.page.update()          # swap must be visible RIGHT NOW
        except Exception:  # noqa: BLE001
            pass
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
            title=ft.Text(_t("Allow {name} to run?", name=p_disp(plugin.name)), size=18,
                          weight=ft.FontWeight.W_700),
            content=ft.Container(width=320, content=ft.Column([
                ft.Text(f"{tool.name}", size=TS_BODY_MD,
                        weight=ft.FontWeight.W_600),
                ft.Text(preview, size=TS_LABEL_SM,
                        font_family="monospace", selectable=True,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8, tight=True)),
            actions=[
                ft.TextButton(content=ft.Text(_t("Always in this chat")),
                              on_click=lambda e: _done("always")),
                ft.TextButton(content=ft.Text(_t("Allow once")),
                              on_click=lambda e: _done("once")),
                ft.FilledButton(
                    content=ft.Text(_t("Deny"), weight=ft.FontWeight.W_600),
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
            import base64 as _b64
            if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                try:
                    b64 = _b64.b64encode(f.read_bytes()[:3_000_000]).decode("ascii")
                    body_view = ft.Container(
                        content=ft.Image(src_base64=b64,
                                         fit=ft.ImageFit.CONTAIN,
                                         expand=True),
                        expand=True, alignment=ft.alignment.center)
                except OSError:
                    body_view = ft.Text(_t("(could not read the image)"))
            else:
                try:
                    content = f.read_text("utf-8", errors="replace")[:8000]
                except OSError:
                    content = "(could not read the file)"
                body_view = ft.Container(
                    content=ft.Text(content or "(empty file)",
                                    size=TS_BODY_MD, selectable=True,
                                    font_family="monospace"),
                    expand=True, padding=ft.Padding.all(8),
                    bgcolor=(ft.Colors.SURFACE_CONTAINER if self.dark
                             else ft.Colors.SURFACE_CONTAINER_LOWEST),
                    border_radius=R_SM)
            dlg = ft.AlertDialog(
                title=ft.Text(f.name, size=16, weight=ft.FontWeight.W_700),
                content=ft.Container(
                    width=340, height=420,
                    content=ft.Column([
                        body_view,
                    ], spacing=8, scroll=ft.ScrollMode.AUTO)),
                actions=[
                    ft.TextButton(
                        content=ft.Text(_t("Copy")),
                        on_click=lambda e: (asyncio.ensure_future(
                            copy_text(page, content)),
                            page.pop_dialog())),
                    ft.FilledButton(content=ft.Text(_t("Close")),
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
                    _sheet_grabber(),
                    ft.Row([
                        ft.Icon(ft.Icons.FOLDER_OPEN, size=16,
                                color=ft.Colors.SECONDARY),
                        ft.Text(_t("Workspace files"), size=16,
                                weight=ft.FontWeight.W_700),
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=18, tooltip=_t("Close"),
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
        return _t("Daily") if sch.interval == 1 else _t("Every {n} days", n=sch.interval)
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
                toast(page, _t("That time is already past — edit the schedule "
                            "to pick a new one"), error=True)
                sch.enabled = False
                app.rebuild_current_view()
                return
            sch.expired = False
        app.store.upsert_schedule(sch)
        write_widget_state(app, force=True)   # v1.11: widget snapshot
        app.rebuild_current_view()

    def _delete(sch: Schedule):
        app.store.delete_schedule(sch.id)
        write_widget_state(app, force=True)   # v1.11: widget snapshot
        app.rebuild_current_view()

    def _edit(sch: Schedule):
        asyncio.ensure_future(app.show_schedule_dialog(edit=sch))

    def _run(sch: Schedule):
        async def _go():
            out = await app.scheduler.run_now(sch)
            if out == "ok":
                toast(page, _t("Scheduled message sent")
                      + ("" if sch.enabled else " (schedule still paused)"))
            elif out == "nokey":
                toast(page, _t("Add your Groq API key first (Settings)"), error=True)
            elif out == "busy":
                toast(page, _t("That chat is busy — try again in a moment"), error=True)
            else:
                toast(page, _t("Send failed — see the chat"), error=True)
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
                        ft.TextButton(content=ft.Text(_t("Run now"), size=12),
                                      on_click=lambda e, s=sch: _run(s)),
                        ft.TextButton(content=ft.Text(_t("Edit"), size=12),
                                      on_click=lambda e, s=sch: _edit(s)),
                    ]),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE, icon_size=16,
                        icon_color=ft.Colors.ERROR, tooltip=_t("Delete"),
                        style=ft.ButtonStyle(
                            shape=ft.CircleBorder(),
                            bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.ERROR)),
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
        title=ft.Text(_t("Scheduled messages"), weight=ft.FontWeight.W_700, size=TS_TITLE_LG),
        bgcolor=ft.Colors.SURFACE,
        leading=ft.IconButton(icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                              on_click=lambda e: app.back()),
        actions=[
            ft.IconButton(icon=ft.Icons.ADD, tooltip=_t("New schedule"),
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
        hint_text=_t("Search chats…"), dense=True, filled=True,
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
        toast(page, _t("Pinned/unpinned {n} chats", n=n))
        app.rebuild_current_view()

    def _bulk_delete():
        n = len(selection)
        names = []
        for cid in list(selection):
            cc = app.store.load_chat(cid)
            if cc:
                names.append(cc.title or _t("New chat"))
        confirm_dialog(page, _t("Delete {n} chats?", n=n),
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

        toast_action(page, _t("Deleted {n} chats", n=n),
                     "Undo", _undo)

    def _bulk_move(fid: str):
        moved = 0
        for cid in list(selection):
            cc = app.store.load_chat(cid)
            if cc:
                cc.folder_id = fid
                app.store.save_chat(cc)
                moved += 1
        name = _t(app.store.chat_folder_name(fid) if fid else "All chats")
        selection.clear()
        toast(page, _t("Moved {n} to {name}", n=moved, name=name))
        app.rebuild_current_view()

    # ---------------------------------------------------------- folder chips
    def _select_folder(fid: str):
        app.current_folder = fid
        app.rebuild_current_view()

    def _new_folder():
        prompt_dialog(page, _t("New folder"), label=_t("Folder name"),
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
            prompt_dialog(page, _t("Rename folder"), label=_t("Folder name"), value=folder.name,
                          ok_text="Rename", on_ok=lambda nm: _do_rename(fid, nm))

        def _do_rename(f_, nm):
            app.store.rename_folder(f_, nm)
            app.rebuild_current_view()

        def _delete():
            confirm_dialog(page, _t("Delete folder?"),
                           _t("\"{name}\" will be deleted. Its {n} chats "
                              "move back to All chats.", name=folder.name, n=n),
                           yes_text=_t("Delete"),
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
                ft.TextButton(content=ft.Text(_t("Delete"), color=ft.Colors.ERROR),
                              on_click=lambda e: _delete()),
                ft.TextButton(content=ft.Text(_t("Rename")), on_click=lambda e: _rename()),
                ft.FilledButton(content=ft.Text(_t("Close")),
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
        row.append(ft.Text(_t(label), size=12, weight=ft.FontWeight.W_600 if selected else ft.FontWeight.W_500,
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
            icon=(ft.Icons.CHECK if selected else
                  (ft.Icons.PUSH_PIN if c.pinned else None)))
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
                prompt_dialog(page, _t("Rename chat"), label=_t("Title"), value=full.title,
                              on_ok=lambda new: _apply_rename(full, new))

            def _apply_rename(cc: "Chat", new: str):
                cc.title = new or _t("New chat")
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
                name = _t(app.store.chat_folder_name(fid) if fid else "All chats")
                toast(page, _t("Moved to {name}", name=name))
                app.rebuild_current_view()

            # this flet version has no nested submenus: list "Move → <folder>"
            # entries directly in the tile menu
            move_items = []
            if c.folder_id:
                move_items.append(ft.PopupMenuItem(
                    icon=ft.Icons.FOLDER_OFF,
                    content=ft.Text(_t("Remove from folder")),
                    on_click=lambda e: _move_to("")))
            for f in folders:
                if f.id == c.folder_id:
                    continue
                move_items.append(ft.PopupMenuItem(
                    icon=ft.Icons.FOLDER,
                    content=ft.Text(_t("Move to {name}", name=f.name)),
                    on_click=lambda e, fid=f.id: _move_to(fid)))
            if len(folders) < 8:
                move_items.append(ft.PopupMenuItem(
                    icon=ft.Icons.CREATE_NEW_FOLDER,
                    content=ft.Text(_t("New folder…")),
                    on_click=lambda e: _new_folder()))

            return ft.PopupMenuButton(
                icon=ft.Icons.MORE_VERT, icon_color=ft.Colors.ON_SURFACE_VARIANT,
                tooltip=_t("Chat actions"),
                items=[
                    ft.PopupMenuItem(icon=ft.Icons.CHECKLIST, content=ft.Text(_t("Select")),
                                     on_click=lambda e: _select()),
                    ft.PopupMenuItem(icon=ft.Icons.PUSH_PIN, content=ft.Text(_t("Pin / Unpin")),
                                     on_click=lambda e: asyncio.ensure_future(_pin())),
                    ft.PopupMenuItem(icon=ft.Icons.EDIT, content=ft.Text(_t("Rename")),
                                     on_click=lambda e: asyncio.ensure_future(_rename())),
                    *move_items,
                    ft.PopupMenuItem(icon=ft.Icons.CONTENT_COPY, content=ft.Text(_t("Export (Markdown)")),
                                     on_click=lambda e: asyncio.ensure_future(_export())),
                    ft.PopupMenuItem(icon=ft.Icons.SHARE, content=ft.Text(_t("Share chat")),
                                     on_click=lambda e: asyncio.ensure_future(_share())),
                    ft.PopupMenuItem(icon=ft.Icons.DELETE_OUTLINE, content=ft.Text(_t("Delete")),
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
                    ft.Text(_t("⏰") if False else str(n_sch), size=TS_LABEL_SM,
                            color=ft.Colors.SECONDARY),
                ], spacing=4),
                padding=ft.Padding.symmetric(horizontal=6, vertical=1),
                bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                border_radius=R_FULL, tooltip=_t("Active scheduled messages"),
            )

        tile = ft.Container(
            content=ft.Row([
                leading,
                # horizontal expand inside a Row is fine (Rows give children
                # bounded width); it's VERTICAL expand inside a ListView that
                # breaks layout.
                ft.Container(expand=True, content=ft.Column([
                    ft.Row([
                        ft.Text(c.title or _t("New chat"), size=TS_BODY_LG, weight=ft.FontWeight.W_500,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        # time meta, end-aligned like MD3 list items
                        ft.Text(rel_time(c.updated) or "—", size=TS_LABEL_SM,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ], spacing=8),
                    ft.Row([
                        *([ft.Text(_t("Draft"), size=TS_LABEL_SM, weight=ft.FontWeight.W_600,
                                   color=ft.Colors.SECONDARY)] if draft else []),
                        ft.Text((_t("Draft: {x}", x=draft) if draft else
                                (preview or _t("No messages yet"))),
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
                            padding=ft.Padding.symmetric(horizontal=6, vertical=1),
                            bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.SECONDARY),
                            border_radius=R_FULL)] if folder_name else []),
                    ], spacing=8),
                ], spacing=4, tight=True)),
                _menu(),
            ], spacing=12),
            padding=ft.Padding.symmetric(vertical=8, horizontal=12),
            bgcolor=(ft.Colors.with_opacity(0.14, ACCENT if dark else ACCENT_DARK)
                     if selected else
                     (ft.Colors.SURFACE_CONTAINER if dark else ft.Colors.SURFACE_CONTAINER_LOW)),
            border=ft.Border.all(1.5, ACCENT if dark else ACCENT_DARK) if selected else None,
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

            toast_action(page, _t("Deleted \"{title}\"", title=(cc.title or _t("New chat"))),
                       _t("Undo"), _undo)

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
                ft.Text(_t("Long-press a chat to select · swipe to pin · "
                          "⋮ for actions"),
                        size=TS_BODY_SM, color=ft.Colors.ON_SURFACE_VARIANT,
                        expand=True),
                ft.IconButton(icon=ft.Icons.CLOSE, icon_size=14,
                              tooltip=_t("Got it"), on_click=_dismiss),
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
            cta=_t("New chat") if not folder_name else "",
            on_cta=lambda: asyncio.ensure_future(_new_chat()))]

    # ------------------------------------------------ bulk-action bar (selection)
    bulk_bar = None
    if selection:
        move_items = []
        for f in folders:
            move_items.append(ft.PopupMenuItem(
                icon=ft.Icons.FOLDER, content=ft.Text(_t("Move to {name}", name=f.name)),
                on_click=lambda e, fid=f.id: _bulk_move(fid)))
        if folders:
            move_items.append(ft.PopupMenuItem(
                icon=ft.Icons.FOLDER_OFF, content=ft.Text(_t("Remove from folder")),
                on_click=lambda e: _bulk_move("")))
        bulk_bar = ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
            border=ft.Border.only(top=ft.BorderSide(1, ft.Colors.with_opacity(0.12, ft.Colors.OUTLINE))),
            content=ft.Row([
                ft.Text(_t("{n} selected", n=len(selection)), size=TS_BODY_MD,
                        weight=ft.FontWeight.W_600),
                ft.Container(expand=True),
                ft.TextButton(content=ft.Text(_t("Cancel")), on_click=lambda e: _clear_selection()),
                ft.TextButton(content=ft.Text(_t("Pin")), on_click=lambda e: _bulk_pin()),
                ft.PopupMenuButton(
                    icon=ft.Icons.DRIVE_FILE_MOVE, icon_color=ft.Colors.ON_SURFACE_VARIANT,
                    tooltip=_t("Move to folder"), items=move_items or None),
                ft.TextButton(content=ft.Text(_t("Delete"), color=ft.Colors.ERROR),
                              on_click=lambda e: _bulk_delete()),
            ], spacing=4),
        )

    appbar = ft.AppBar(
        title=ft.Text(APP_NAME, weight=ft.FontWeight.W_700, size=TS_TITLE_LG),
        bgcolor=ft.Colors.SURFACE,
        actions=[
            ft.IconButton(icon=ft.Icons.DASHBOARD, tooltip=_t("Widgets"),
                          on_click=lambda e: app.open_widgets()),
            ft.IconButton(icon=ft.Icons.SEARCH, tooltip=_t("Search chats"),
                          on_click=lambda e: _focus_search()),
            ft.IconButton(icon=ft.Icons.SCHEDULE_SEND, tooltip=_t("Scheduled messages"),
                          on_click=lambda e: app.open_schedules()),
            ft.IconButton(icon=ft.Icons.SETTINGS, tooltip=_t("Settings"),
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
            # flet 1.1: focus() is async — schedule it or nothing happens
            asyncio.ensure_future(search_field.focus())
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
                        content=ft.Text(_t("New chat"), weight=ft.FontWeight.W_600),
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
                    ft.Text(c.title or _t("New chat"), size=14,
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
            _t("No matches") if query else _t("Type something to search"),
            _t("Searches chat titles and every message."), dark=dark,
            cta="Clear search" if query else "",
            cta_icon=ft.Icons.CLOSE,
            on_cta=lambda: (setattr(app, "search_query", ""),
                            setattr(app, "view", "chats"), app._render()))],
            expand=True)

    appbar = ft.AppBar(
        leading=ft.IconButton(icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                               on_click=lambda e: app.back()),
        title=ft.Text(_t("Search: {query}", query=query), weight=ft.FontWeight.W_600, size=TS_TITLE_MD,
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


# ============================================================ language
def build_language_page(app: "TakApp") -> ft.Control:
    """v1.12 first-run screen: choose the UI language (English / فارسی)."""
    page = app.page
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK

    def _opt(icon, big, small, lang):
        return ft.Container(
            border_radius=R_CARD,
            bgcolor=ft.Colors.SURFACE_CONTAINER,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.08, ft.Colors.ON_SURFACE)),
            padding=ft.Padding.all(20),
            on_click=lambda e: app.set_language(lang),
            content=ft.Column([
                ft.Icon(icon, size=34, color=accent),
                ft.Text(big, size=20, weight=ft.FontWeight.W_700),
                ft.Text(small, size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=6, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            ink=True,
        )

    return ft.SafeArea(
        expand=True,
        content=ft.Container(
            expand=True, alignment=ft.Alignment.CENTER,
            padding=ft.Padding.all(24),
            content=ft.Column([
                ft.Container(height=40),
                ft.Icon(ft.Icons.TRANSLATE, size=44, color=accent),
                ft.Text(_t("Choose language"), size=26, weight=ft.FontWeight.W_700,
                        text_align=ft.TextAlign.CENTER),
                ft.Text(_t("زبان خود را انتخاب کنید"), size=TS_BODY_LG,
                        color=ft.Colors.ON_SURFACE_VARIANT, text_align=ft.TextAlign.CENTER),
                ft.Container(height=24),
                ft.Column([
                    _opt(ft.Icons.LANGUAGE, "English", "Continue in English", "en"),
                    _opt(ft.Icons.TRANSLATE, "فارسی", "ادامه به فارسی", "fa"),
                ], spacing=12),
            ], spacing=8, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
               scroll=ft.ScrollMode.AUTO),
        ),
    )


# ============================================================ onboarding
def build_onboarding(app: "TakApp") -> ft.Control:
    """First-run screen: the user enters their personal Groq API key."""
    page = app.page
    dark = app.dark
    key_field = ft.TextField(
        label=_t("Your Groq API key"), hint_text="gsk_…", password=True,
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
        start_btn.content = ft.Text(_t("Checking…"), weight=ft.FontWeight.W_600)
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
            start_btn.content = ft.Text(_t("Start chatting"), weight=ft.FontWeight.W_600)
            status.value = ex.message
            page.update()

    accent = ACCENT if dark else ACCENT_DARK
    start_btn = ft.FilledButton(
        content=ft.Text(_t("Start chatting"), weight=ft.FontWeight.W_600),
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
            # scrollable: on short screens (or system font scale) the
            # Start button + privacy line used to clip off the bottom
            content=ft.Column([
                ft.Container(  # hero: app icon in a tonal circle
                    width=96, height=96, alignment=ft.Alignment.CENTER,
                    bgcolor=ft.Colors.with_opacity(0.12, ACCENT if dark else ACCENT_DARK),
                    border_radius=R_FULL,
                    content=ft.Icon(ft.Icons.AUTO_AWESOME, size=48, color=accent),
                ),
                ft.Text(APP_NAME, size=32, weight=ft.FontWeight.W_700),
                ft.Text(_t("Chat with the fastest AI models — on your phone, with your own Groq key."),
                        size=TS_BODY_LG, color=ft.Colors.ON_SURFACE_VARIANT, text_align=ft.TextAlign.CENTER),
                ft.Container(height=8),
                # what you get — three concrete promises, not marketing filler
                _benefit(ft.Icons.BOLT, _t("Groq's ultra-fast models, streamed live")),
                _benefit(ft.Icons.KEY, _t("Your own API key — no account needed")),
                _benefit(ft.Icons.PHONE_IPHONE, _t("Chats stay on this phone")),
                ft.Container(height=16),
                ft.Container(
                    content=ft.Column([
                        key_field,
                        ft.Row([
                            ft.Text(_t("No key yet?"), size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.TextButton(content=ft.Text(_t("Get one free at console.groq.com")),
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
                ft.Text(_t("Your key is stored only on this phone and sent directly to api.groq.com."),
                        size=11, color=ft.Colors.ON_SURFACE_VARIANT, text_align=ft.TextAlign.CENTER),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8,
               scroll=ft.ScrollMode.AUTO),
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
                ft.Text(_t(title).upper(), size=TS_LABEL_SM,
                        weight=ft.FontWeight.W_700, color=accent),
            ], spacing=6),
            *controls,
        ], spacing=8)

    # ---- API key
    key_status = ft.Text(
        _t("Key set — ends …{tail}", tail=prefs.api_key[-6:]) if prefs.api_key else _t("No key set"),
        size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT)
    change_key = ft.OutlinedButton(
        content=ft.Text(_t("Change API key")), icon=ft.Icons.KEY,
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
                ft.Text(_t("Model"), size=TS_BODY_MD, weight=ft.FontWeight.W_500),
                ft.Text(prefs.model, size=TS_BODY_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                *([ft.Text(_cur_desc(), size=TS_BODY_SM,
                           color=ft.Colors.with_opacity(0.6, ft.Colors.ON_SURFACE_VARIANT),
                           max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
                  if _cur_desc() else []),
            ], spacing=2, expand=True, tight=True),
            ft.IconButton(
                icon=ft.Icons.REFRESH, tooltip=_t("Refresh model list"),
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
            return [ft.Text(_t("Plugins unavailable"))]
        rows = []
        # v1.9: create your own plugin (opens the Plugin Studio)
        rows.append(ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.ADD_CIRCLE, size=20, color=accent),
                ft.Column([
                    ft.Text(_t("Create your own plugin"), size=TS_BODY_MD,
                            weight=ft.FontWeight.W_600),
                    ft.Text(_t("No code needed — build tools with a form "
                              "(or write Python)"),
                            size=TS_LABEL_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT, max_lines=2),
                ], spacing=2, expand=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ink=True, on_click=lambda e: app.open_studio(),
            padding=ft.Padding.symmetric(vertical=6),
        ))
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
                            ft.Text(p_disp(p.name), size=TS_BODY_MD,
                                    weight=ft.FontWeight.W_600),
                            ft.Text(_t("{n} tools", n=len(p.tools())),
                                    size=TS_LABEL_SM,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                        ], spacing=8),
                        ft.Text(_t_slice(p_disp_desc(p.name, p.description), 96),
                                size=TS_LABEL_SM, max_lines=2,
                                overflow=ft.TextOverflow.ELLIPSIS,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        *( [ft.Text(_t("Add credentials to use this plugin"),
                                    size=TS_LABEL_SM, color=accent)]
                           if missing and enabled else [] ),
                    ], spacing=2, expand=True),
                    ft.Switch(value=enabled, on_change=lambda e, pid=p.id: (
                        app.plugins.set_enabled(pid, e.control.value),
                        toast(page, ("Enabled" if e.control.value else "Disabled")
                              + " — affects new replies"))),
                    *([ft.IconButton(icon=ft.Icons.EDIT_OUTLINED,
                                     icon_size=18,
                                     tooltip=_t("Edit in Plugin Studio"),
                                     on_click=lambda e, pid=p.id:
                                     app.open_studio(pid))]
                      if _user_plugin(p.id) else []),
                ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ink=True, on_click=lambda e, pid=p.id: app.open_plugin_sheet(pid),
                padding=ft.Padding.symmetric(vertical=6),
            ))
        return rows

    def _user_plugin(pid: str) -> bool:
        """v1.9: is this plugin a file the Studio can edit?"""
        try:
            return (app.store.dir / "plugins" / (pid + ".py")).is_file()
        except (OSError, AttributeError):
            return False

    temp_val = ft.Text(f"{prefs.temperature:.1f}", size=TS_BODY_MD, color=ft.Colors.ON_SURFACE_VARIANT)
    temp_slider = ft.Slider(min=0, max=2, divisions=20, value=prefs.temperature,
                            active_color=accent, label="{value}",
                            on_change=lambda e: _on_temp(e))
    # UX29: say what the number MEANS — a raw 0.0–2.0 asks users to guess
    temp_help = ft.Text(_t("0 precise · 0.7 balanced · 2.0 creative"),
                        size=TS_LABEL_SM,
                        color=ft.Colors.with_opacity(0.85, ft.Colors.ON_SURFACE))

    def _on_temp(e):
        prefs.temperature = round(float(e.control.value), 2)
        temp_val.value = f"{prefs.temperature:.1f}"
        app.store.save_prefs()
        page.update()

    max_tok = ft.TextField(
        label=_t("Max tokens per reply"), value=str(prefs.max_tokens), dense=True,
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
        label=_t("System prompt"), value=prefs.system_prompt, multiline=True,
        min_lines=3, max_lines=8, border_radius=R_FIELD, filled=True,
        on_blur=lambda e: _on_sys(),
    )

    def _on_sys():
        prefs.system_prompt = (sys_field.value or "").strip() or DEFAULT_SYSTEM_PROMPT
        app.store.save_prefs()
        toast(page, _t("System prompt saved"))

    reset_sys = ft.TextButton(content=ft.Text(_t("Reset to default")),
                              on_click=lambda e: _reset_sys())

    def _reset_sys():
        prefs.system_prompt = DEFAULT_SYSTEM_PROMPT
        sys_field.value = DEFAULT_SYSTEM_PROMPT
        app.store.save_prefs()
        page.update()

    # ---- theme
    theme_seg = ft.SegmentedButton(
        segments=[ft.Segment(value="dark", icon=ft.Icons.DARK_MODE, label=_t("Dark")),
                  ft.Segment(value="light", icon=ft.Icons.LIGHT_MODE, label=_t("Light")),
                  ft.Segment(value="system", icon=ft.Icons.AUTO_AWESOME, label=_t("System"))],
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
        label=_t("What should TakGroq call you?"), value=prefs.nickname, dense=True,
        border_radius=R_FIELD, filled=True, on_blur=lambda e: _on_nick())

    def _on_nick():
        prefs.nickname = (nick.value or "").strip()
        app.store.save_prefs()

    pers_switch = ft.Switch(value=prefs.personalization_enabled, active_color=accent,
                         tooltip=_t("Use personalization in replies"),
                            on_change=lambda e: _on_pers(e))

    def _on_pers(e):
        prefs.personalization_enabled = bool(e.control.value)
        app.store.save_prefs()

    def about_field(key: str, label: str, hint: str) -> ft.TextField:
        tf = ft.TextField(label=_t(label), hint_text=_t(hint), dense=True, filled=True,
                          border_radius=R_FIELD, value=str((prefs.about or {}).get(key, "")),
                          on_blur=lambda e: _save_about(key, e))
        return tf

    def _save_about(key: str, e):
        prefs.about[key] = (e.control.value or "").strip()
        app.store.save_prefs()

    def style_dd(key: str, label: str) -> ft.Dropdown:
        dd = ft.Dropdown(
            label=_t(label), value=str((prefs.style or {}).get(key, "auto")), filled=True,
            dense=True, border_radius=R_FIELD,
            options=[ft.DropdownOption(key=k, text=_t(t)) for k, t in STYLE_OPTIONS[key]],
            on_select=lambda e: _save_style(key, e),
        )
        return dd

    def _save_style(key: str, e):
        prefs.style[key] = e.control.value or "auto"
        app.store.save_prefs()

    tone_dd = style_dd("tone", "Tone")
    length_dd = style_dd("length", "Reply length")
    formal_dd = style_dd("formality", "Formality")
    lang_dd = style_dd("language", "Reply language")  # labels _t() in style_dd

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
                           tooltip=_t("Show line numbers in code blocks"),
                               on_change=lambda e: _on_code_ln(e))

    def _on_code_ln(e):
        prefs.code_line_numbers = bool(e.control.value)
        app.store.save_prefs()

    code_wrap_switch = ft.Switch(value=prefs.code_wrap, active_color=accent,
                             tooltip=_t("Wrap long code lines"),
                                 on_change=lambda e: _on_code_wrap(e))

    def _on_code_wrap(e):
        prefs.code_wrap = bool(e.control.value)
        app.store.save_prefs()

    chat_display_card = card(
        ft.Row([ft.Text(_t("Message text size"), size=14, expand=True)]),
        font_seg,
        ft.Divider(),
        ft.Row([ft.Text(_t("Code line numbers"), size=14, expand=True), code_ln_switch]),
        ft.Row([ft.Text(_t("Wrap long code lines"), size=14, expand=True), code_wrap_switch]),
    )

    # ---- Voice (v1.3): read replies aloud with the SAME Groq key
    def _voice_dd() -> ft.Dropdown:
        return ft.Dropdown(
            label=_t("Voice"), value=prefs.tts_voice, filled=True, dense=True,
            border_radius=R_FIELD,
            options=[ft.DropdownOption(key=v, text=v.capitalize()) for v in TTS_VOICES],
            on_select=lambda e: _on_voice(e),
        )

    def _on_voice(e):
        prefs.tts_voice = e.control.value or DEFAULT_TTS_VOICE
        app.store.save_prefs()

    tts_enabled_switch = ft.Switch(value=prefs.tts_enabled, active_color=accent,
                               tooltip=_t("Read replies aloud"),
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

    _tts_note = _t("Reads replies aloud via Groq's Orpheus models — uses your "
                   "existing API key. Groq gates TTS behind a one-time model "
                   "license on console.groq.com — the app walks you there.")
    voice_dd = _voice_dd()
    voice_card = card(
        ft.Row([ft.Text(_t("Read replies aloud"), size=14, expand=True), tts_enabled_switch]),
        *([voice_dd,
           ft.Row([ft.Text(_t("Speed"), size=14), ft.Container(expand=True), speed_val]),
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
            title=ft.Text(_t("Import backup"), weight=ft.FontWeight.W_600),
            content=ft.Text(_t("Merge keeps your current chats and adds the backup's.\n"
                              "Overwrite deletes your current chats, folders and\n"
                              "schedules first. Your API key is never touched."), size=TS_BODY_MD),
            actions=[
                ft.TextButton(content=ft.Text(_t("Cancel")),
                              on_click=lambda e: page.pop_dialog()),
                ft.TextButton(content=ft.Text(_t("Overwrite"), color=ft.Colors.ERROR),
                              on_click=lambda e: _pick_mode(False)),
                ft.FilledButton(content=ft.Text(_t("Merge")),
                                on_click=lambda e: _pick_mode(True)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)

    backup_card = card(
        ft.Text(_t("Export all chats, folders, schedules, templates and settings "
                "to one JSON file. Your API key is NEVER included.")
,                size=12, color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Row([
            ft.FilledButton(content=ft.Text(_t("Export")), icon=ft.Icons.FILE_DOWNLOAD,
                            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                            on_click=lambda e: _export_backup()),
            ft.OutlinedButton(content=ft.Text(_t("Import")), icon=ft.Icons.FILE_UPLOAD,
                              style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                              on_click=lambda e: _import_backup()),
        ], spacing=8),
    )

    # ---- AI auto-title (v1.3)
    auto_title_switch = ft.Switch(value=prefs.auto_title, active_color=accent,
                              tooltip=_t("Auto-name new chats"),
                                  on_change=lambda e: _on_auto_title(e))

    def _on_auto_title(e):
        prefs.auto_title = bool(e.control.value)
        app.store.save_prefs()

    # ---- Language (v1.12)
    def _pick_lang(lang: str):
        app.set_language(lang)

    lang_card = ft.Container(
        content=ft.SegmentedButton(
            segments=[ft.Segment(value=k, label=ft.Text(v))
                      for k, v in (("en", "English"), ("fa", "فارسی"))],
            selected=[prefs.lang if prefs.lang in LANGS else "en"],
            allow_empty_selection=False,
            on_change=lambda e: _pick_lang(
                (list(e.control.selected) or ["en"])[0]),
        ),
        padding=ft.Padding.all(8),
    )

    # ---- Myket card (official Myket intents)
    def myket_row(icon, label, subtitle, intent_uri, web_url):
        return ft.ListTile(
            leading=ft.Icon(icon, color=ft.Colors.SECONDARY, size=20),
            title=ft.Text(_t(label), size=14),
            subtitle=ft.Text(_t(subtitle), size=11, color=ft.Colors.ON_SURFACE_VARIANT) if subtitle else None,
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
        ft.Text(_t("TakGroq chats with Groq's ultra-fast AI models from your phone. "
                  "Your API key and chats stay on this device; messages go directly "
                  "to api.groq.com and nowhere else."), size=TS_BODY_MD,
                color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Text(_t("Version {v}", v=APP_VERSION), size=TS_BODY_SM,
                color=ft.Colors.ON_SURFACE_VARIANT),
        ft.Row([
            ft.TextButton(content=ft.Text(_t("Groq console")),
                          on_click=lambda e: asyncio.ensure_future(open_url(page, "https://console.groq.com/keys"))),
            ft.TextButton(content=ft.Text(_t("Myket page")),
                          on_click=lambda e: asyncio.ensure_future(open_url(page, MYKET_WEB_APP))),
            # v1.3: one-tap update check via the official Myket intent
            ft.TextButton(content=ft.Text(_t("Check for updates")),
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
                     else _t("{n} used", n=f"{used:,}"))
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
            confirm_dialog(page, _t("Reset usage counters?"),
                           _t("The device-local counts are cleared. Groq's "
                              "server-side limits are unaffected."),
                           danger=False, yes_text=_t("Reset"),
                           on_yes=lambda: _do_reset_usage())

        def _do_reset_usage():
            app.store.usage.save_all({})
            toast(page, _t("Usage counters reset"))
            app.rebuild_current_view()

        kids: list = [
            ft.Row([
                ft.Icon(ft.Icons.SPEED, size=20, color=accent),
                ft.Text(_t("Current model: {cur}", cur=cur), size=TS_BODY_MD, weight=ft.FontWeight.W_700),
                ft.Container(expand=True),
                ft.Text(_t("approximate"), size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
            ]),
            ft.Text(_t("Counts replies sent from this device. Groq's rolling rate-limit "
                    "windows come from each reply's headers and depend on your plan.")
,                    size=11, color=ft.Colors.ON_SURFACE_VARIANT),
            ft.Divider(),
            _usage_bar(_t("Requests (current window)"), u.requests_used, u.limit_requests,
                       u.remaining_requests, u.reset_requests, accent),
            _usage_bar(_t("Tokens (current window)"), u.tokens_used, u.limit_tokens,
                       u.remaining_tokens, u.reset_tokens, accent),
            ft.Divider(),
            ft.Row([
                ft.Text(_t("Total, all models:"), size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                ft.Container(expand=True),
                ft.Text(_t("{r} requests · {k} tokens", r=f"{total_reqs:,}", k=f"{total_toks:,}"),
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
                ft.Text(_t("No replies yet — send a message to see usage."),
                        size=12, color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8))
        kids.append(ft.Row([
            ft.TextButton(content=ft.Text(_t("Reset counters")),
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
                leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                                      on_click=lambda e: app.back()),
                title=ft.Text(_t("Settings"), weight=ft.FontWeight.W_600),
                center_title=True, bgcolor=ft.Colors.SURFACE,
            ),
            ft.Container(
                padding=ft.Padding.symmetric(vertical=16, horizontal=16),
                expand=True,
                content=ft.Column([
                section(ft.Icons.KEY, "API", card(ft.Row([key_status, ft.Container(expand=True), change_key]),
                                   ft.Divider(),
                                   model_row)),
                section(ft.Icons.TUNE, "Generation", card(
                    ft.Row([ft.Text(_t("Temperature"), size=14), ft.Container(expand=True), temp_val]),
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
                    ft.Row([ft.Text(_t("Enable personalization"), size=14, expand=True), pers_switch]),
                    ft.Row([ft.Text(_t("AI titles for new chats"), size=14, expand=True),
                            auto_title_switch]),
                    ft.Divider(),
                    *[about_field(k, l, h) for k, l, h in ABOUT_FIELDS],
                    ft.Divider(),
                    tone_dd, length_dd, formal_dd, lang_dd,
                )),
                section(ft.Icons.TRANSLATE, _t("Language"), lang_card),
                section(ft.Icons.STOREFRONT, "Myket", myket_card),
                section(ft.Icons.SPEED, "Usage & limits", usage_card),
                section(ft.Icons.INFO_OUTLINE, "About", about_card),
                ft.Container(height=24),
                ], spacing=12, expand=True, scroll=ft.ScrollMode.AUTO),
            ),
        ], spacing=0, expand=True),
    )


# ================================================================== studio
def build_studio_page(app: "TakApp") -> ft.Control:
    """v1.9 Plugin Studio: build a custom plugin with a form — or in
    Python (code mode). Saving installs it for every chat."""
    page = app.page
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK
    d = app.studio_def or _studio_def_new()
    KIND_LABELS = {"formula": "Formula", "http": "Web API",
                   "choice": "Random pick", "template": "Text"}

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
                ft.Text(_t(title).upper(), size=TS_LABEL_SM,
                        weight=ft.FontWeight.W_700, color=accent),
            ], spacing=6),
            *controls,
        ], spacing=8)

    def _rend():
        app._render()

    # ------------------------------------------------------------ code mode
    if app.studio_mode == "code":
        code_field = ft.TextField(
            value=app.studio_code or "", multiline=True, min_lines=16,
            max_lines=28, border_radius=R_FIELD, filled=True,
            on_change=lambda e: setattr(app, "studio_code",
                                        e.control.value or ""))

        def _validate(_e=None):
            plug, err = _studio_exec(app.studio_code or "", "tak_studio_check")
            if plug is None:
                toast(page, _t("Not valid yet: {ex}", ex=err), error=True)
            else:
                toast(page, _t("Valid — {name} with {n} tools", name=plug.name, n=len(plug.tools()))
                      + str(len(plug.tools())) + " tool(s)")

        kids = [
            section(ft.Icons.TERMINAL, "Python source", card(
                ft.Text(_t("A .py file exposing PLUGIN = a Plugin instance. The "
                          "framework API is pre-injected — no imports: Tool, "
                          "ToolParam, ToolResult, Plugin, ft, _safe_eval, "
                          "_http_json, _pnum, _rnd, json, urllib, re, time…"),
                        size=TS_LABEL_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT),
                code_field)),
            ft.Row([
                ft.OutlinedButton(content=ft.Text(_t("Validate")),
                                  icon=ft.Icons.CHECK_OUTLINED,
                                  on_click=_validate),
                ft.FilledButton(content=ft.Text(_t("Save & install")),
                                icon=ft.Icons.SAVE, expand=True,
                                style=ft.ButtonStyle(
                                    shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                                on_click=lambda e: app.studio_save_code(
                                    app.studio_code or "")),
            ], spacing=10),
        ]
        if app.studio_pid:
            kids.append(ft.TextButton(
                content=ft.Text(_t("Delete this plugin")),
                icon=ft.Icons.DELETE_OUTLINE,
                style=ft.ButtonStyle(color=ft.Colors.ERROR),
                on_click=lambda e: app.studio_delete()))
        return ft.SafeArea(
            expand=True,
            content=ft.Column([
                ft.AppBar(
                    leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                                          on_click=lambda e: app.back()),
                    title=ft.Text(_t("Plugin Studio — code"),
                                  weight=ft.FontWeight.W_600),
                    center_title=True, bgcolor=ft.Colors.SURFACE,
                ),
                ft.Container(padding=ft.Padding.symmetric(vertical=16, horizontal=16),
                        expand=True,
                        content=ft.Column(kids, spacing=12, expand=True,
                                          scroll=ft.ScrollMode.AUTO)),
            ], spacing=0, expand=True),
        )

    # ------------------------------------------------------------ form mode
    def _field(label: str, value, key: str, t: Optional[dict] = None,
               multiline: bool = False, hint: str = "") -> ft.TextField:
        tf = ft.TextField(
            label=label, value=str(value or ""), dense=True,
            border_radius=R_FIELD, filled=True,
            hint_text=hint or None,
            multiline=multiline,
            min_lines=2 if multiline else 1,
            max_lines=6 if multiline else 1,
        )

        def _store(_e=None):
            v = tf.value or ""
            if t is None:
                d[key] = v
            else:
                t[key] = v
        tf.on_blur = _store
        if not multiline:
            tf.on_submit = _store
        return tf

    # ---- test dialog
    def _test_dialog(ti: int) -> None:
        t = (d.get("tools") or [{}])[ti]
        fmap = {}
        fields = []
        for p in (t.get("params") or []):
            f = ft.TextField(
                label=str(p.get("name") or "value"), dense=True, filled=True,
                border_radius=R_FIELD,
                hint_text=(str(p.get("type") or "string")
                           + (" · required" if p.get("required", True)
                              else " · optional")))
            fmap[str(p.get("name"))] = f
            fields.append(f)
        if not fields:
            fields.append(ft.Text(_t("No parameters — runs directly."),
                                  size=TS_BODY_MD,
                                  color=ft.Colors.ON_SURFACE_VARIANT))
        result = ft.Text("", size=TS_BODY_MD, selectable=True)

        async def _run(_e=None):
            args = {k: f.value for k, f in fmap.items()}
            result.value = "Testing…"
            result.color = ft.Colors.ON_SURFACE_VARIANT
            page.update()
            try:
                res = await asyncio.to_thread(
                    _studio_test_tool, app, d, str(t.get("name") or ""), args)
            except Exception as ex:  # noqa: BLE001
                res = ToolResult.error("Test crashed: " + str(ex))
            result.value = ("OK: " if res.ok else "Error: ") + res.output
            result.color = (ft.Colors.SECONDARY if res.ok
                            else ft.Colors.ERROR)
            try:
                page.update()
            except Exception:  # noqa: BLE001
                pass

        dlg = ft.AlertDialog(
            title=ft.Text(_t("Test — ") + str(t.get("name") or "tool"),
                          weight=ft.FontWeight.W_600),
            content=ft.Container(
                width=360,
                content=ft.Column(fields + [result], spacing=10, tight=True,
                                  scroll=ft.ScrollMode.AUTO)),
            actions=[
                ft.TextButton(_t("Close"), on_click=lambda e: page.pop_dialog()),
                ft.FilledButton(content=ft.Text(_t("Run test")), on_click=_run),
            ],
        )
        page.show_dialog(dlg)

    # ---- one parameter row
    def _param_row(t: dict, j: int) -> ft.Control:
        p = t.setdefault("params", [])[j]
        pn = ft.TextField(
            label="name", value=str(p.get("name") or ""), dense=True,
            filled=True, border_radius=R_FIELD, expand=True,
            on_change=lambda e: p.__setitem__("name", e.control.value or ""))
        pt = ft.Dropdown(
            dense=True, filled=True, border_radius=R_FIELD, width=104,
            value=p.get("type") if p.get("type") in STUDIO_PARAM_TYPES
            else "string",
            options=[ft.DropdownOption(x) for x in STUDIO_PARAM_TYPES],
            on_select=lambda e: p.__setitem__("type",
                                              e.control.value or "string"))
        pr = ft.Switch(
            value=bool(p.get("required", True)), tooltip=_t("Required?"),
            on_change=lambda e: p.__setitem__("required", e.control.value))
        px = ft.IconButton(
            icon=ft.Icons.CLOSE, icon_size=16, tooltip=_t("Remove parameter"),
            on_click=lambda e: (t["params"].pop(j), _rend()))
        return ft.Row([pn, pt, pr, px], spacing=8,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    # ---- one tool card
    def _tool_card(i: int, t: dict) -> ft.Control:
        kind = t.get("kind") if t.get("kind") in STUDIO_KINDS else "formula"
        kind_seg = ft.SegmentedButton(
            segments=[ft.Segment(value=k, label=ft.Text(KIND_LABELS[k],
                                                        size=TS_LABEL_SM))
                      for k in STUDIO_KINDS],
            selected=[kind], allow_empty_selection=False,
            on_change=lambda e: (
                t.__setitem__("kind", (list(e.control.selected)
                                       or [kind])[0]), _rend()))
        kids: list = [
            ft.Row([
                ft.Text(_t("Tool ") + str(i + 1), size=TS_BODY_MD,
                        weight=ft.FontWeight.W_700),
                ft.Container(expand=True),
                ft.IconButton(icon=ft.Icons.BOLT_OUTLINED, icon_size=18,
                              tooltip=_t("Test this tool"),
                              on_click=lambda e: _test_dialog(i)),
                ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=18,
                              tooltip=_t("Remove tool"),
                              on_click=lambda e: (d["tools"].pop(i), _rend())),
            ], spacing=4),
            _field("Tool name — the model calls this", t.get("name"),
                   "name", t, hint="letters, digits, underscore"),
            _field("Description — when should the model use it?",
                   t.get("description"), "description", t, multiline=True),
            kind_seg,
        ]
        # parameters
        pcount = len(t.setdefault("params", []))
        kids.append(ft.Row([
            ft.Text(_t("Parameters"), size=TS_LABEL_SM,
                    weight=ft.FontWeight.W_700),
            ft.Container(expand=True),
            ft.IconButton(icon=ft.Icons.ADD, icon_size=16,
                          tooltip=_t("Add parameter"),
                          on_click=lambda e: (
                              t["params"].append(
                                  {"name": "value" + str(len(t["params"]) + 1),
                                   "type": "string", "description": "",
                                   "required": True}), _rend())),
        ], spacing=6))
        for j in range(pcount):
            kids.append(_param_row(t, j))
        if not pcount:
            kids.append(ft.Text(_t("No parameters — the tool runs bare."),
                                size=TS_LABEL_SM,
                                color=ft.Colors.ON_SURFACE_VARIANT))
        kids.append(ft.Divider())
        # kind-specific fields
        if kind == "formula":
            kids.append(_field("Formula", t.get("expr"), "expr", t,
                               hint="weight / (height/100) ** 2 — use parameter "
                                    "names, + - * / ** sqrt round max min"))
            kids.append(_field("Output text", t.get("output"), "output", t,
                               hint="Your BMI is {{result}} ({{weight}} kg)"))
        elif kind == "http":
            method_seg = ft.SegmentedButton(
                segments=[ft.Segment(value="GET", label=ft.Text("GET",
                                                                size=TS_LABEL_SM)),
                          ft.Segment(value="POST", label=ft.Text("POST",
                                                                 size=TS_LABEL_SM))],
                selected=[t.get("method") if t.get("method") in ("GET", "POST")
                          else "GET"],
                allow_empty_selection=False,
                on_change=lambda e: t.__setitem__(
                    "method", (list(e.control.selected) or ["GET"])[0]))
            kids.append(method_seg)
            kids.append(_field("URL", t.get("url"), "url", t,
                               hint="https://api.site.com/data?city={{city}}"))
            if t.get("method") == "POST":
                kids.append(_field("POST body (JSON, optional)",
                                   t.get("body"), "body", t, multiline=True,
                                   hint='{"q": "{{query}}"}'))
            kids.append(_field("Extract — dotted path in the response (optional)",
                               t.get("extract"), "extract", t,
                               hint="main.temp or list.0.name"))
            kids.append(_field("Output text", t.get("output"), "output", t,
                               hint="Air quality in {{city}}: {{result}}"))
        elif kind == "choice":
            opt_f = ft.TextField(
                label=_t("Options — one per line"), dense=True, filled=True,
                border_radius=R_FIELD, multiline=True, min_lines=3, max_lines=8,
                value="\n".join(str(o) for o in (t.get("options") or [])))

            def _store_opts(_e=None):
                t["options"] = [ln.strip() for ln in (opt_f.value or "").splitlines()
                                if ln.strip()]
            opt_f.on_blur = _store_opts
            kids.append(opt_f)
        else:                                     # template
            kids.append(_field("Text to output", t.get("text"), "text", t,
                               multiline=True,
                               hint="Use placeholders like {{name}}"))
        return card(*kids)

    # ---- meta card
    name_f = _field("Plugin name", d.get("name"), "name",
                    hint="e.g. Run tracker")
    name_f.expand = True
    icon_dd = ft.Dropdown(
        label=_t("Icon"), dense=True, filled=True, border_radius=R_FIELD,
        value=d.get("icon") if d.get("icon") in STUDIO_ICONS else "EXTENSION",
        options=[ft.DropdownOption(i) for i in STUDIO_ICONS],
        on_select=lambda e: d.__setitem__("icon",
                                          e.control.value or "EXTENSION"))
    enabled_sw = ft.Switch(
        value=bool(d.get("enabled", True)),
        on_change=lambda e: d.__setitem__("enabled", e.control.value))
    meta_card = card(
        ft.Row([name_f,
                ft.Icon(getattr(ft.Icons, icon_dd.value or "EXTENSION"),
                        size=28, color=accent)], spacing=10),
        _field("What does this plugin do? (the model reads this)",
               d.get("description"), "description", multiline=True,
               hint="Helpers for my daily runs and workouts"),
        icon_dd,
        ft.Row([ft.Text(_t("Enabled — tools offered to the model"),
                        size=TS_BODY_MD, expand=True), enabled_sw]),
    )

    # ---- tools
    tool_cards = [_tool_card(i, t)
                  for i, t in enumerate(d.get("tools") or [])]
    add_tool = ft.OutlinedButton(
        icon=ft.Icons.ADD, content=ft.Text(_t("Add tool")),
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
        on_click=lambda e: (d.setdefault("tools", []).append(
            _studio_tool_new("tool_" + str(len(d.get("tools", [])) + 1))),
            _rend()))

    # ---- view code dialog
    def _view_code(_e=None) -> None:
        try:
            src = _studio_generate_code(d)
        except Exception as ex:  # noqa: BLE001
            toast(page, _t("Can't generate code yet: {ex}", ex=str(ex)), error=True)
            return
        code = ft.TextField(value=src, multiline=True, min_lines=14,
                            max_lines=22, read_only=True,
                            border_radius=R_FIELD, filled=True)

        async def _copy(_e=None):
            await copy_text(page, src)
            toast(page, _t("Copied the plugin source"))

        dlg = ft.AlertDialog(
            title=ft.Text(_t("Generated Python code"),
                          weight=ft.FontWeight.W_600),
            content=ft.Container(
                width=420,
                content=ft.Column([code], tight=True,
                                  scroll=ft.ScrollMode.AUTO)),
            actions=[
                ft.TextButton(content=ft.Text(_t("Copy")), icon=ft.Icons.CONTENT_COPY,
                              on_click=lambda e: asyncio.ensure_future(_copy())),
                ft.TextButton(_t("Close"), on_click=lambda e: page.pop_dialog()),
            ],
        )
        page.show_dialog(dlg)

    # ---- install section
    install_card = card(
        ft.FilledButton(
            content=ft.Text(_t("Save & install")), icon=ft.Icons.SAVE,
            expand=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=lambda e: app.studio_save_form()),
        ft.OutlinedButton(
            content=ft.Text(_t("View generated code")),
            icon=ft.Icons.CODE_OUTLINED, expand=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
            on_click=_view_code),
    )
    if app.studio_pid:
        install_card.content.controls.append(
            ft.TextButton(
                content=ft.Text(_t("Delete this plugin")),
                icon=ft.Icons.DELETE_OUTLINE,
                style=ft.ButtonStyle(color=ft.Colors.ERROR),
                on_click=lambda e: app.studio_delete()))

    kids = [
        ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.AUTO_AWESOME, size=16, color=accent),
                ft.Text(_t("Fill the form, Save & install — then just ask in any "
                        "chat. Everything stays on this device.")
,                        size=TS_LABEL_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT, expand=True),
            ], spacing=8),
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            bgcolor=ft.Colors.with_opacity(0.08, accent),
            border_radius=R_CARD,
        ),
        section(ft.Icons.EXTENSION, "Plugin", meta_card),
        section(ft.Icons.CONSTRUCTION, "Tools",
                *(tool_cards + [add_tool])),
        section(ft.Icons.SAVE, "Install", install_card),
    ]
    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            ft.AppBar(
                leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                                      on_click=lambda e: app.back()),
                title=ft.Text(_t("Plugin Studio"), weight=ft.FontWeight.W_600),
                center_title=True, bgcolor=ft.Colors.SURFACE,
            ),
            ft.Container(padding=ft.Padding.symmetric(vertical=16, horizontal=16),
                        expand=True,
                        content=ft.Column(kids, spacing=12, expand=True,
                                          scroll=ft.ScrollMode.AUTO)),
        ], spacing=0, expand=True),
    )


# ================================================ v1.9 · plugin studio engine
# The Studio lets users build plugins visually: a JSON "definition" is
# validated, then compiled to a normal readable .py file in
# <storage>/plugins/ that the standard external loader picks up. The
# definition is embedded as STUDIO_DEF so the form can re-open it later;
# hand-written or hand-edited files simply open in code mode.

STUDIO_INJECT = ("Plugin", "Tool", "ToolResult", "ToolParam", "SecretSpec",
                 "ft", "re", "json", "time", "urllib", "_dt", "_m", "_rnd",
                 "_sec", "_http_json", "_http_bytes", "_pnum", "_safe_eval")

STUDIO_ICONS = ("EXTENSION", "STAR", "BOLT", "CALCULATE", "TEXT_SNIPPET",
                "MONITOR_HEART", "SHOPPING_CART", "SCHOOL", "MUSIC_NOTE",
                "PUBLIC", "WIFI", "CODE", "SCIENCE", "SAVINGS", "FAVORITE",
                "VIEW_IN_AR", "TRAVEL_EXPLORE", "SMART_TOY", "EGG", "WORK",
                "SPORTS_ESPORTS", "RESTAURANT", "FLIGHT", "CAMERA_ALT")

STUDIO_KINDS = ("formula", "http", "choice", "template")

STUDIO_PARAM_TYPES = ("string", "number", "boolean")


def _studio_slug(name: str, max_len: int = 28) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    return s[:max_len]


def _studio_tool_new(name: str = "my_tool", kind: str = "formula") -> dict:
    return {"name": name, "description": "", "kind": kind, "params": [],
            "expr": "", "method": "GET", "url": "", "body": "",
            "extract": "", "options": [], "text": "", "output": ""}


def _studio_def_new() -> dict:
    return {"studio": 1, "id": "", "name": "", "icon": "EXTENSION",
            "description": "", "enabled": True,
            "tools": [_studio_tool_new()]}


def _studio_expr_names(expr: str) -> set:
    """Free variable names in a formula expression (AST walk)."""
    try:
        tree = _ast.parse(str(expr or ""), mode="eval")
    except SyntaxError:
        return set()
    names = set()
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Name):
            names.add(node.id)
    return names - {"sqrt", "sin", "cos", "tan", "log", "log2", "log10",
                    "log1p", "exp", "abs", "round", "floor", "ceil", "min",
                    "max", "hypot", "degrees", "radians", "pi", "e", "tau"}


def _studio_placeholders(text: str) -> set:
    """{{name}} placeholders used in a template string."""
    return set(re.findall(r"{{([a-zA-Z0-9_]+)}}", str(text or "")))


def _studio_validate(app, d: dict) -> list:
    """All problems with a definition, as short strings (empty = valid)."""
    errors = []
    name = str(d.get("name") or "").strip()
    pid = _studio_slug(d.get("id") or name)
    if not name:
        errors.append("Give the plugin a name.")
    if len(pid) < 2:
        errors.append("The name needs at least 2 letters or digits.")
    editing = getattr(app, "studio_pid", None)
    pfile = app.store.dir / "plugins" / (pid + ".py") if pid else None
    if pid and pfile is not None and pfile.exists() and pid != editing:
        errors.append("A plugin file for '" + pid
                      + "' already exists — pick another name.")
    if (pid and app.plugins.get(pid) is not None and pfile is not None
            and not pfile.exists() and pid != editing):
        errors.append("'" + pid + "' collides with a built-in plugin id.")
    if pid in ("chats", "chat", "settings", "search", "studio",
               "schedules", "onboarding"):
        errors.append("'" + pid + "' is a reserved id.")
    icon = str(d.get("icon") or "EXTENSION")
    if not hasattr(ft.Icons, icon):
        errors.append("Unknown icon '" + icon + "'.")
    tools = d.get("tools") or []
    if not tools:
        errors.append("Add at least one tool.")
    seen = set()
    for i, t in enumerate(tools, 1):
        tn = _studio_slug(t.get("name") or "", 40)
        label = "Tool " + str(i)
        if len(tn) < 2:
            errors.append(label + ": give it a name.")
            continue
        if tn in seen:
            errors.append(label + ": '" + tn + "' is used twice.")
        seen.add(tn)
        if not str(t.get("description") or "").strip():
            errors.append(label + " (" + tn + "): describe what it does — "
                          "the model needs this to pick the tool.")
        pnames = set()
        for p in (t.get("params") or []):
            pn = _studio_slug(p.get("name") or "", 24)
            if not pn:
                errors.append(label + ": a parameter needs a name.")
            elif pn in pnames:
                errors.append(label + ": parameter '" + pn
                              + "' is defined twice.")
            pnames.add(pn)
            if p.get("type") not in STUDIO_PARAM_TYPES:
                errors.append(label + " (" + tn + "): parameter type must "
                              "be string, number or boolean.")
        kind = t.get("kind")
        if kind not in STUDIO_KINDS:
            errors.append(label + " (" + tn + "): unknown kind '" + str(kind) + "'.")
            continue
        if kind == "formula":
            expr = str(t.get("expr") or "").strip()
            if not expr:
                errors.append(label + " (" + tn + "): write the formula.")
            else:
                free = _studio_expr_names(expr)
                bad = free - pnames
                if bad:
                    errors.append(label + " (" + tn
                                  + "): formula uses '"
                                  + ", ".join(sorted(bad))
                                  + "' which isn't a parameter.")
                else:
                    env = {n: 1.0 for n in free}
                    ok, why = _safe_eval(expr, env)
                    if not ok:
                        errors.append(label + " (" + tn
                                      + "): formula doesn't compute ("
                                      + str(why) + ").")
            out = str(t.get("output") or "").strip()
            if not out:
                errors.append(label + " (" + tn + "): write the output "
                              "text (use {{result}} for the value).")
            extra = _studio_placeholders(out) - pnames - {"result"}
            if extra:
                errors.append(label + " (" + tn + "): output uses unknown "
                              "placeholders: " + ", ".join(sorted(extra)) + ".")
        elif kind == "http":
            url = str(t.get("url") or "").strip()
            if not _ok_url(url):
                errors.append(label + " (" + tn + "): URL must start with "
                              "https:// or http://.")
            else:
                bad = _studio_placeholders(url) - pnames
                if bad:
                    errors.append(label + " (" + tn + "): URL uses unknown "
                                  "placeholders: " + ", ".join(sorted(bad)) + ".")
            body = str(t.get("body") or "")
            if body:
                bad = _studio_placeholders(body) - pnames
                if bad:
                    errors.append(label + " (" + tn + "): body uses unknown "
                                  "placeholders: " + ", ".join(sorted(bad)) + ".")
            ex = str(t.get("extract") or "").strip()
            if ex and not re.fullmatch(r"[a-zA-Z0-9_.\[\]-]+", ex):
                errors.append(label + " (" + tn + "): extract must be a "
                              "dotted path like main.temp or list.0.name.")
            out = str(t.get("output") or "").strip()
            if not out:
                errors.append(label + " (" + tn + "): write the output "
                              "text (use {{result}} for the value).")
            extra = _studio_placeholders(out) - pnames - {"result"}
            if extra:
                errors.append(label + " (" + tn + "): output uses unknown "
                              "placeholders: " + ", ".join(sorted(extra)) + ".")
        elif kind == "choice":
            opts = [o for o in (t.get("options") or [])
                    if str(o or "").strip()]
            if len(opts) < 2:
                errors.append(label + " (" + tn + "): list at least 2 "
                              "options.")
        elif kind == "template":
            if not str(t.get("text") or "").strip():
                errors.append(label + " (" + tn + "): write the text to "
                              "output.")
            extra = _studio_placeholders(t.get("text")) - pnames
            if extra:
                errors.append(label + " (" + tn + "): text uses unknown "
                              "placeholders: " + ", ".join(sorted(extra)) + ".")
    return errors


def _studio_generate_code(d: dict) -> str:
    """Definition -> readable plugin source (the loader runs this file)."""
    pid = _studio_slug(d.get("id") or d.get("name"))
    name = str(d.get("name") or pid).replace('"', "'")
    desc = str(d.get("description") or "").replace('"', "'")
    icon = str(d.get("icon") or "EXTENSION")

    def esc(v) -> str:
        """Escape user text for a double-quoted single-line literal."""
        t = str(v or "").replace(chr(92), chr(92) * 2).replace('"', "'")
        t = t.replace(chr(10), chr(92) + "n").replace(chr(13), "")
        return t

    def esc_block(v) -> str:
        """Like esc but keeps newlines as backslash-n (same thing)."""
        return esc(v)

    def esc_json(v) -> str:
        """Escape for a double-quoted literal but KEEP double quotes
        (backslash-escaped) — JSON bodies must stay valid JSON."""
        t = str(v or "").replace(chr(92), chr(92) * 2)
        t = t.replace(chr(10), chr(92) + "n").replace(chr(13), "")
        return t.replace(chr(34), chr(92) + chr(34))

    def tpl_params(params) -> str:
        rows = []
        for p in (params or []):
            pn = _studio_slug(p.get("name") or "", 24)
            pt = p.get("type") if p.get("type") in STUDIO_PARAM_TYPES else "string"
            pd = esc(p.get("description") or "")
            req = "True" if p.get("required", True) else "False"
            rows.append('        ToolParam("' + pn + '", "' + pt
                        + '", "' + pd + '", required=' + req + '),')
        if not rows:
            rows = ["        # no parameters — the model calls it bare"]
        return "\n\n".join(rows)

    def run_sig(params) -> str:
        base = ["ctx"]
        for p in (params or []):
            pn = _studio_slug(p.get("name") or "", 24)
            if p.get("type") == "number":
                base.append(pn + "=0")
            else:
                base.append(pn + '=""')
        return ", ".join(base) + ", **kw"

    def env_lines(params, numeric_all: bool = False) -> str:
        rows = []
        # formulas need numbers: coerce whatever the model sent
        for p in (params or []):
            pn = _studio_slug(p.get("name") or "", 24)
            if numeric_all or p.get("type") == "number":
                rows.append("        " + pn + " = _pnum(" + pn + ")\n"
                            "        if " + pn + " is None:\n"
                            "            return ToolResult.error('" + pn
                            + " must be a number')\n"
                            '        vals["' + pn + '"] = ' + pn)
            else:
                rows.append('        vals["' + pn + '"] = '
                            + pn + " if " + pn + " is not None else ''")
        return "\n".join(rows)

    tools_src = []
    for t in (d.get("tools") or []):
        tn = _studio_slug(t.get("name") or "", 40)
        cls = "".join(w[:1].upper() + w[1:] for w in tn.split("_")) or "T"
        tdesc = esc(t.get("description") or "")
        kind = t.get("kind")
        params = t.get("params") or []
        head = ("class _" + cls + "Tool(Tool):\n"
                '    name = "' + tn + '"\n'
                '    description = "' + tdesc + '"\n\n'
                "    params = (\n"
                + tpl_params(params) + "\n    )\n\n"
                "    def run(self, " + run_sig(params) + "):")
        env = ("        vals = {}\n"
               + env_lines(params, numeric_all=(kind == "formula")))
        if kind == "formula":
            expr = esc(t.get("expr") or "")
            out = esc(t.get("output") or "")
            body = (env + "\n"
                    '        ok, result = _safe_eval("' + expr + '", vals)\n'
                    "        if not ok:\n"
                    '            return ToolResult.error("Formula failed: " + str(result))\n'
                    '        vals["result"] = _fmt(result)\n'
                    '        return ToolResult.text(_render("' + out + '", vals))')
        elif kind == "http":
            url = esc(t.get("url") or "")
            method = "POST" if str(t.get("method") or "GET").upper() == "POST" else "GET"
            body_tpl = esc_json(t.get("body") or "")
            extract = str(t.get("extract") or "").strip()
            out = esc(t.get("output") or "")
            lines = [env,
                     '        url = _render("' + url + '", vals)']
            if method == "GET":
                lines.append("        st, j = _http_json(url, timeout=15)")
            else:
                lines.append('        payload = _render("' + body_tpl + '", vals)')
                lines.append("        data = None")
                lines.append("        try:")
                lines.append('            data = json.dumps(json.loads(payload)).encode("utf-8")')
                lines.append("        except (ValueError, TypeError):")
                lines.append('            data = payload.encode("utf-8")')
                lines.append("        req = urllib.request.Request(")
                lines.append('            url, data=data, method="POST",')
                lines.append('            headers={"Content-Type": "application/json",')
                lines.append('                     "User-Agent": "TakGroq"})')
                lines.append("        try:")
                lines.append("            with urllib.request.urlopen(req, timeout=15) as r:")
                lines.append("                st = r.status")
                lines.append('                raw = r.read(400000).decode("utf-8", "replace")')
                lines.append("                j = json.loads(raw) if raw else {}")
                lines.append("        except urllib.error.HTTPError as ex:")
                lines.append("            st, j = ex.code, {}")
                lines.append("        except Exception as ex:  # noqa: BLE001")
                lines.append('            return ToolResult.error("Request failed: " + str(ex))')
            lines.append("        if st != 200:")
            lines.append('            return ToolResult.error("Service returned HTTP " + str(st))')
            if extract:
                lines.append('        val = _extract(j, "' + extract + '")')
                lines.append("        if val is None:")
                lines.append('            return ToolResult.error("No value at '
                              + extract + ' in the response")')
                lines.append('        vals["result"] = _fmt(val)')
            else:
                lines.append('        vals["result"] = json.dumps(j)[:1500]')
            lines.append('        return ToolResult.text(_render("' + out + '", vals))')
            body = "\n".join(lines)
        elif kind == "choice":
            opts = ", ".join('"' + esc(o) + '"' for o in (t.get("options") or [])[:50])
            body = "        return ToolResult.text(_rnd.choice((" + opts + ",)))"
        else:                                    # template
            text = esc_block(t.get("text") or "")
            body = (env + "\n"
                    '        return ToolResult.text(_render("' + text + '", vals))')
        tools_src.append(head + "\n" + body)

    tools_list = ", ".join("_" + "".join(w[:1].upper() + w[1:] for w in
                                         _studio_slug(t.get("name") or "", 40)
                                         .split("_")) + "Tool()"
                           for t in (d.get("tools") or []))

    q = chr(34)
    src = (
        '"""' + name + " — created with the TakGroq Plugin Studio.\n"
        "\n"
        "Edit visually: Settings → Plugins → (this plugin) → Edit.\n"
        "Or edit this file directly — STUDIO_DEF is only the form state.\n"
        "The framework injects Tool/ToolParam/ToolResult, _safe_eval,\n"
        "_http_json, _pnum, _rnd, json, urllib and more — no imports.\n"
        '"""\n'
        "STUDIO_DEF = " + repr(d) + "\n"
        "\n"
        "\n"
        "def _render(tpl, env):\n"
        '    """Replace {{name}} placeholders with values."""\n'
        "    for k, v in env.items():\n"
        '        tpl = tpl.replace("{{" + k + "}}", _fmt(v))\n'
        "    return tpl\n"
        "\n"
        "\n"
        "def _fmt(v):\n"
        '    """Compact number formatting for results."""\n'
        "    if isinstance(v, bool):\n"
        '        return "yes" if v else "no"\n'
        "    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:\n"
        "        return str(int(v))\n"
        "    if isinstance(v, (int, float)):\n"
        '        s = format(v, ",.4f").rstrip("0").rstrip(".")\n'
        "        return s\n"
        "    return str(v)\n"
        "\n"
        "\n"
        "def _extract(obj, path):\n"
        '    """Dotted path into JSON, e.g. main.temp or list.0.name."""\n'
        "    cur = obj\n"
        '    for part in str(path or "").split("."):\n'
        '        if part == "":\n'
        "            continue\n"
        "        if isinstance(cur, list):\n"
        "            try:\n"
        "                cur = cur[int(part)]\n"
        "                continue\n"
        "            except (ValueError, IndexError):\n"
        "                return None\n"
        "        if isinstance(cur, dict):\n"
        "            cur = cur.get(part)\n"
        "        else:\n"
        "            return None\n"
        "    return cur\n"
        "\n"
        "\n"
        + "\n\n".join(tools_src) + "\n\n"
        "class _StudioPlugin(Plugin):\n"
        '    id = "' + pid + '"\n'
        '    name = "' + esc(name) + '"\n'
        "    icon = ft.Icons." + icon + "\n"
        '    description = "' + esc(desc) + '"\n'
        '    version = "1.0.0"\n'
        "    default_on = True\n"
        "\n"
        "    def tools(self):\n"
        "        return [" + tools_list + "]\n"
        "\n"
        "\n"
        "PLUGIN = _StudioPlugin()\n")
    return src


def _studio_exec_module(src: str, modname: str = "studio_module"):
    """Compile plugin source in an isolated module with the injected API.
    Returns (module or None, error string)."""
    import types as _types
    mod = _types.ModuleType(modname)
    for api in STUDIO_INJECT:
        setattr(mod, api, globals()[api])
    try:
        exec(compile(src, modname + ".py", "exec"), mod.__dict__)
    except Exception as ex:  # noqa: BLE001
        return None, type(ex).__name__ + ": " + str(ex)
    plug = getattr(mod, "PLUGIN", None)
    if isinstance(plug, Plugin) and plug.id:
        return mod, ""
    return None, "The file has no PLUGIN instance."


def _studio_exec(src: str, modname: str = "studio_module"):
    """(PLUGIN or None, error) — see _studio_exec_module."""
    mod, err = _studio_exec_module(src, modname)
    return (getattr(mod, "PLUGIN", None) if mod is not None else None), err


def _studio_read_file(app, pid: str):
    """(src, definition_or_None, error) for an installed user plugin."""
    f = app.store.dir / "plugins" / (pid + ".py")
    try:
        src = f.read_text("utf-8")
    except OSError:
        return "", None, "No plugin file for '" + pid + "'."
    mod, err = _studio_exec_module(src, "tak_studio_read_" + pid)
    if mod is None:
        return src, None, err
    d = getattr(mod, "STUDIO_DEF", None)
    return src, (d if isinstance(d, dict) and d.get("studio") else None), ""


def _studio_test_tool(app, d: dict, tool_name: str, args: dict):
    """Dry-run one tool of a (possibly unsaved) definition."""
    src = _studio_generate_code(d)
    plug, err = _studio_exec(src, "tak_studio_test")
    if plug is None:
        return ToolResult.error("Code didn't compile: " + err)
    for t in plug.tools():
        if t.name == tool_name:
            call = {}
            for p in t.params:
                if p.name in args:
                    v = args[p.name]
                    call[p.name] = (bool(v) if p.type == "boolean"
                                    else _pnum(v) if p.type == "number"
                                    else str(v))
            for p in t.params:
                if p.required and str(call.get(p.name, "")).strip() == "":
                    return ToolResult.error("Give a value for '" + p.name + "'.")
            try:
                return t.run(ToolContext(app=app, ws_root=app.store.dir), **call)
            except Exception as ex:  # noqa: BLE001
                return ToolResult.error(type(ex).__name__ + ": " + str(ex))
    return ToolResult.error("No tool named '" + tool_name + "'.")


# ================================================= v1.10 · widget engine
# The Widgets dashboard (app.view="widgets") shows glanceable cards:
# queued messages, scheduled messages, rate limits, a quick prompt that
# sends straight to a chosen chat (queueing when that chat is busy), and
# an overall status tile row. Everything here is plain data + async
# actions, so tests drive it without any UI.


def widget_queue_stats(app) -> list:
    """Per-chat waiting messages: [{chat_id, title, count, preview}],
    busiest first. Queued messages are Msg(queued=True) persisted in the
    chat — they fire when the current stream ends or the chat is opened."""
    out = []
    for c in app.store.list_chats():
        try:
            chat = app.store.load_chat(c.id)
        except (OSError, ValueError, TypeError):
            chat = None
        if chat is None:
            continue
        qm = [m for m in chat.messages if m.role == "user" and m.queued]
        if not qm:
            continue
        out.append({"chat_id": chat.id, "title": chat.title or "New chat",
                    "count": len(qm), "preview": qm[0].content})
    out.sort(key=lambda r: (-r["count"], r["title"].lower()))
    return out


def widget_schedule_stats(app, limit: int = 3) -> list:
    """Upcoming schedules: [{schedule, title, when}], soonest first.
    `when` is the human label from fmt_next_run."""
    rows = []
    titles = {c.id: (c.title or "New chat") for c in app.store.list_chats()}
    for sch in app.store.load_schedules():
        if not sch.enabled or sch.done or sch.expired or not sch.message:
            continue
        nr = sch.next_run()
        if not nr:
            continue
        rows.append((nr, sch, titles.get(sch.chat_id, "(deleted chat)")))
    rows.sort(key=lambda r: r[0])
    return [{"schedule": sch, "title": title, "when": fmt_next_run(nr),
             "next_run": nr}
            for nr, sch, title in rows[:limit]]


def widget_limits_stats(app) -> dict:
    """Live rate-limit snapshot for the current model (from the last
    response's headers). has_window=False until the first reply."""
    u = app.store.usage.get(app.prefs.model)
    return {"model": u.model or app.prefs.model,
            "req_used": u.requests_used, "req_limit": u.limit_requests,
            "req_remaining": u.remaining_requests,
            "req_reset": u.reset_requests,
            "tok_used": u.tokens_used, "tok_limit": u.limit_tokens,
            "tok_remaining": u.remaining_tokens,
            "tok_reset": u.reset_tokens,
            "updated": u.updated,
            "has_window": bool(u.limit_requests or u.limit_tokens)}


def _widget_ago(epoch: float) -> str:
    """Human label for a past timestamp: 'just now', '4m ago', …"""
    if not epoch:
        return _t("never")
    secs = max(0.0, time.time() - epoch)
    if secs < 60:
        return "just now"
    if secs < 5400:
        return f"{int(secs // 60)}m ago"
    if secs < 129600:
        return f"{int(secs // 3600)}h ago"
    return time.strftime("%d %b", time.localtime(epoch))


def widget_status_stats(app) -> dict:
    """One glance at everything: key, model, busy state, waiting work."""
    queue_rows = widget_queue_stats(app)
    next_in = ""
    nr = 0.0
    for sch in app.store.load_schedules():
        if sch.enabled and not sch.done and not sch.expired:
            t = sch.next_run()
            if t and (not nr or t < nr):
                nr = t
    if nr:
        next_in = fmt_next_run(nr)
    u = app.store.usage.get(app.prefs.model)
    cs = app.chat_screen
    try:
        plugins_on = len(app.plugins.ready())
    except Exception:  # noqa: BLE001
        plugins_on = 0
    return {"key_ok": bool(app.prefs.api_key),
            "model": app.prefs.model,
            "chats": len(app.store.list_chats()),
            "plugins_on": plugins_on,
            "queue_total": sum(r["count"] for r in queue_rows),
            "next_schedule": next_in,
            "streaming": bool(cs is not None and cs.streaming),
            "limits_synced": _widget_ago(u.updated),
            "attention": (not app.prefs.api_key)}


def widget_clear_all_queues(app) -> int:
    """Drop every waiting message in every chat. Returns how many."""
    n = 0
    for c in app.store.list_chats():
        try:
            chat = app.store.load_chat(c.id)
        except (OSError, ValueError, TypeError):
            continue
        had = [m for m in chat.messages if m.role == "user" and m.queued]
        if not had:
            continue
        chat.messages = [m for m in chat.messages
                         if not (m.role == "user" and m.queued)]
        app.store.save_chat(chat)
        n += len(had)
    cs = app.chat_screen
    if cs is not None:
        try:
            cs.rebuild()
            app.page.update()
        except Exception:  # noqa: BLE001
            pass
    write_widget_state(app, force=True)      # v1.11: widget snapshot
    return n


def widget_state_json(app) -> dict:
    """Snapshot for the native home-screen widgets (TakWidgets.kt reads
    this exact schema from <data>/widgets.json)."""
    try:
        q = widget_queue_stats(app)
        sc = widget_schedule_stats(app, 1)
        lim = widget_limits_stats(app)
        st = widget_status_stats(app)
    except Exception:  # noqa: BLE001
        q, sc, lim, st = [], [], {}, {}
    attention = bool(st.get("attention"))
    sub = (st.get("attention") and "Add your API key in Settings"
           or (st.get("streaming") and "Reply streaming now"
               or _t("Idle — ready when you are")))
    req_used = max(0, lim.get("req_limit", 0) - lim.get("req_remaining", 0))
    req_pct = int(round(100.0 * req_used / lim["req_limit"])) \
        if lim.get("req_limit") else 0
    tok_used = max(0, lim.get("tok_limit", 0) - lim.get("tok_remaining", 0))
    tok_txt = (f"{tok_used:,} / {lim.get('tok_limit', 0):,}"
               if lim.get("tok_limit") else f"{tok_used:,} tokens")
    req_reset = (lim.get("req_reset") and "resets " + fmt_next_run(lim["req_reset"])
                 or "")
    target = ""
    tid = getattr(app.prefs, "widget_target_chat", "")
    if tid:
        target = next((c.title or "New chat" for c in app.store.list_chats()
                       if c.id == tid), "")
    sch = sc[0] if sc else None
    return {
        "v": 1, "updated": time.time(),
        "status": {"line": "Needs attention" if attention else "All good",
                   "sub": sub, "waiting": st.get("queue_total", 0),
                   "chats": st.get("chats", 0),
                   "next": st.get("next_schedule") or "—"},
        "queue": {"total": st.get("queue_total", 0),
                  "chat": (q[0]["title"] if q else ""),
                  "preview": (q[0]["preview"] if q else "")},
        "schedules": ({"message": sch["schedule"].message,
                       "chat": sch["title"], "when": sch["when"],
                       "kind": {"once": _t("Once"), "daily": _t("Daily"),
                                "weekly": "Weekly"}.get(sch["schedule"].kind,
                                                        sch["schedule"].kind)}
                      if sch else {"message": "", "chat": "", "when": "",
                                   "kind": ""}),
        "limits": {"fresh": bool(lim.get("has_window")),
                   "req": f"{req_used} / {lim.get('req_limit', 0)}",
                   "req_pct": req_pct, "req_reset": req_reset,
                   "tok": tok_txt},
        "quick": {"chat": target},
    }


def write_widget_state(app, force: bool = False) -> None:
    """Persist the widget snapshot. Debounced (2s) unless force — called
    from every state change AND on app pause, so the native widgets'
    30-minute tick and on-resume refresh always see fresh data. Never
    raises: a widget must not be able to crash the app."""
    try:
        now = time.time()
        if not force and now - getattr(app, "_widget_last", 0.0) < 2.0:
            return
        app._widget_last = now
        payload = json.dumps(widget_state_json(app), ensure_ascii=False,
                             indent=1)
        atomic_write(Path(app.store.dir) / "widgets.json", payload)
    except Exception:  # noqa: BLE001
        pass


def check_widget_nav(app) -> None:
    """A home-screen widget was tapped while the app was closed/hidden:
    MainActivity/TakWidgetTapReceiver left widget-nav.json in the data
    dir. Route there, then consume (delete) the file."""
    try:
        f = Path(app.store.dir) / "widget-nav.json"
        if not f.is_file():
            return
        try:
            nav = json.loads(f.read_text("utf-8")).get("open", "")
        except (OSError, ValueError):
            nav = ""
        f.unlink(missing_ok=True)
        if not nav:
            return
        if nav == "schedules":
            app.open_schedules()
        else:
            if nav == "quick":
                app.quick_focus = True
            app.open_widgets()
    except Exception:  # noqa: BLE001
        pass


async def widget_send_prompt(app, chat_id: str, text: str) -> str:
    """Quick-prompt widget action: send `text` to `chat_id` right now.

    Returns "sent" (headless stream ran), "queued" (that chat is busy —
    the message persists and fires when the stream ends / chat opens),
    or "nochat" / "nokey" / "empty" / "error:<msg>".
    """
    text = (text or "").strip()[:MAX_INPUT_CHARS]   # hard per-message cap
    if not text:
        return "empty"
    if not chat_id:
        return "nochat"
    store = app.store
    chat = store.load_chat(chat_id)
    if chat is None:
        return "nochat"
    if not app.prefs.api_key:
        return "nokey"
    cs = app.chat_screen
    ui_busy = cs is not None and cs.chat.id == chat.id and cs.streaming
    headless_busy = chat.id in app.scheduler.busy_chats
    if ui_busy or headless_busy:
        q_msg = Msg(role="user", content=text, queued=True)
        chat.messages.append(q_msg)
        if not chat.title:
            chat.title = text[:48]
        store.save_chat(chat)
        if ui_busy and cs is not None and cs.chat is chat:
            try:
                cs.rebuild()
                cs._scroll_bottom()
                app.page.update()
            except Exception:  # noqa: BLE001
                pass
        return "queued"
    # headless send — same path the scheduler uses
    app.scheduler.busy_chats.add(chat.id)
    try:
        def _on_delta(ai_msg: Msg) -> None:
            cs2 = app.chat_screen
            if (cs2 is not None and cs2.chat.id == chat.id
                    and not cs2.streaming):
                try:
                    cs2._paint_streaming(ai_msg)
                except Exception:  # noqa: BLE001
                    pass

        await run_scheduled_reply(store, app.prefs, chat, text,
                                  on_delta=_on_delta)
        return "sent"
    except Exception as ex:  # noqa: BLE001
        return "error:" + str(ex)
    finally:
        app.scheduler.busy_chats.discard(chat.id)
        write_widget_state(app)               # v1.11: widget snapshot


# ================================================================== widgets
def build_widgets_page(app: "TakApp") -> ft.Control:
    """v1.10 Widgets dashboard: queue, schedules, limits, quick prompt and
    overall status — everything the app is doing, at a glance."""
    page = app.page
    dark = app.dark
    accent = ACCENT if dark else ACCENT_DARK
    queue_rows = widget_queue_stats(app)
    sched_rows = widget_schedule_stats(app, 3)
    lim = widget_limits_stats(app)
    st = widget_status_stats(app)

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
                ft.Text(_t(title).upper(), size=TS_LABEL_SM,
                        weight=ft.FontWeight.W_700, color=accent),
            ], spacing=6),
            *controls,
        ], spacing=8)

    def _rend():
        app._render()

    def _chip(text: str, color) -> ft.Container:
        return ft.Container(
            content=ft.Text(text, size=TS_LABEL_SM, weight=ft.FontWeight.W_700,
                            color=color),
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
            bgcolor=ft.Colors.with_opacity(0.12, color),
            border_radius=R_FULL,
        )

    def _oneline(text: str, n: int = 90) -> str:
        line = " ".join(str(text or "").split())
        return line[:n] + ("…" if len(line) > n else "")

    def _empty(icon: str, text: str) -> ft.Row:
        return ft.Row([
            ft.Icon(icon, size=18, color=ft.Colors.ON_SURFACE_VARIANT),
            ft.Text(text, size=TS_BODY_MD, expand=True,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    # ================================================== 1 · status widget
    def _tile(icon: str, value: str, label: str,
              flex: int = 1) -> ft.Container:
        return ft.Container(
            expand=flex,
            padding=ft.Padding.all(12),
            bgcolor=(ft.Colors.SURFACE_CONTAINER_HIGH if dark
                     else ft.Colors.SURFACE_CONTAINER),
            border_radius=R_FIELD,
            content=ft.Column([
                ft.Row([
                    ft.Icon(icon, size=15, color=accent),
                    ft.Text(value, size=TS_TITLE_SM, weight=ft.FontWeight.W_700,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True),
                ], spacing=6),
                ft.Text(label.upper(), size=TS_LABEL_SM,
                        color=ft.Colors.with_opacity(0.75,
                                                     ft.Colors.ON_SURFACE),
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ], spacing=4, tight=True),
        )

    ok_color = ft.Colors.ERROR if st["attention"] else ft.Colors.SECONDARY
    status_card = card(
        ft.Row([
            ft.Icon(ft.Icons.WARNING_ROUNDED if st["attention"]
                    else ft.Icons.CHECK_CIRCLE_ROUNDED,
                    size=26, color=ok_color),
            ft.Column([
                ft.Text(_t("Needs attention") if st["attention"] else _t("All good"),
                        size=TS_TITLE_MD, weight=ft.FontWeight.W_700),
                ft.Text(("Add your API key in Settings"
                         if st["attention"]
                         else ("Reply streaming now" if st["streaming"]
                               else _t("Idle — ready when you are"))),
                        size=TS_BODY_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=2, expand=True),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ft.Row([
            _tile(ft.Icons.SMART_TOY_OUTLINED, st["model"], "Model", flex=2),
            _tile(ft.Icons.FORUM_OUTLINED, str(st["chats"]), "Chats"),
        ], spacing=8),
        ft.Row([
            _tile(ft.Icons.EXTENSION, str(st["plugins_on"]), "Plugins on"),
            _tile(ft.Icons.INBOX_OUTLINED, str(st["queue_total"]), "Waiting"),
        ], spacing=8),
        ft.Row([
            _tile(ft.Icons.SCHEDULE_SEND, st["next_schedule"] or "None",
                  "Next run"),
            _tile(ft.Icons.SPEED, st["limits_synced"], "Limits"),
        ], spacing=8),
    )

    # ================================================== 2 · queue widget
    queue_kids: list = []
    q_total = sum(r["count"] for r in queue_rows)
    if queue_rows:
        for r in queue_rows[:4]:
            queue_kids.append(ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, size=20,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                    ft.Column([
                        ft.Row([
                            ft.Text(r["title"], size=TS_BODY_MD,
                                    weight=ft.FontWeight.W_600,
                                    max_lines=1, expand=True,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                            _chip(str(r["count"]),
                                  ft.Colors.SECONDARY if r["count"] < 5
                                  else accent),
                        ], spacing=8),
                        ft.Text(_oneline(r["preview"], 72), size=TS_BODY_SM,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ], spacing=2, expand=True),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT, size=18,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ink=True, border_radius=R_FIELD,
                on_click=lambda e, cid=r["chat_id"]:
                asyncio.ensure_future(app.open_chat_by_id(cid)),
                padding=ft.Padding.symmetric(vertical=4, horizontal=6),
            ))
        queue_kids.append(ft.Row([
            ft.Text(f"{q_total} waiting across {len(queue_rows)} "
                    f"chat{'s' if len(queue_rows) != 1 else ''}",
                    size=TS_BODY_SM, expand=True,
                    color=ft.Colors.ON_SURFACE_VARIANT),
            ft.TextButton(
                content=ft.Text(_t("Clear all"), color=ft.Colors.ERROR),
                on_click=lambda e: confirm_dialog(
                    page, "Clear every queued message?",
                    f"{q_total} waiting message{'s' if q_total != 1 else ''} "
                    "will be removed from all chats. Already-sent history "
                    "is kept.",
                    on_yes=lambda: _clear_queues(), danger=True)),
        ], spacing=8))
    else:
        queue_kids.append(_empty(
            ft.Icons.INBOX_OUTLINED,
            _t("Nothing waiting — messages sent while a reply streams "
               "pile up here.")))

    def _clear_queues():
        n = widget_clear_all_queues(app)
        toast(page, _t("Cleared {n} queued messages", n=n))
        _rend()

    queue_card = card(
        ft.Row([
            ft.Icon(ft.Icons.INBOX, size=20, color=accent),
            ft.Text(_t("Queued messages"), size=TS_TITLE_SM,
                    weight=ft.FontWeight.W_700, expand=True),
            _chip(str(q_total), accent) if q_total else None,
        ], spacing=8),
        *queue_kids,
    )

    # ================================================== 3 · schedules widget
    KIND_LABEL = {"once": _t("Once"), "daily": _t("Daily"), "weekly": _t("Weekly")}
    sched_kids: list = []
    if sched_rows:
        for r in sched_rows:
            sch = r["schedule"]
            sched_kids.append(ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.SCHEDULE_SEND, size=20, color=accent),
                    ft.Column([
                        ft.Text(_oneline(sch.message, 60), size=TS_BODY_MD,
                                weight=ft.FontWeight.W_600, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(f"{r['title']} · {r['when']}",
                                size=TS_BODY_SM,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=2, expand=True),
                    _chip(KIND_LABEL.get(sch.kind, sch.kind),
                          ft.Colors.SECONDARY),
                ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ink=True, border_radius=R_FIELD,
                on_click=lambda e: app.open_schedules(),
                padding=ft.Padding.symmetric(vertical=4, horizontal=6),
            ))
        sched_kids.append(ft.Row([
            ft.Text(_t("{k} shown · tap to manage", k=len(sched_rows)),
                    size=TS_BODY_SM, expand=True,
                    color=ft.Colors.ON_SURFACE_VARIANT),
            ft.TextButton(content=ft.Text(_t("All schedules")),
                          on_click=lambda e: app.open_schedules()),
        ], spacing=8))
    else:
        sched_kids.append(_empty(
            ft.Icons.SCHEDULE_SEND,
            "No scheduled messages — set one and it fires on time."))
        sched_kids.append(ft.Row([
            ft.OutlinedButton(
                content=ft.Text(_t("Schedule a message")),
                icon=ft.Icons.ADD,
                style=ft.ButtonStyle(
                    shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
                on_click=lambda e: app.open_schedules()),
        ]))
    sched_card = card(
        ft.Row([
            ft.Icon(ft.Icons.SCHEDULE, size=20, color=accent),
            ft.Text(_t("Scheduled messages"), size=TS_TITLE_SM,
                    weight=ft.FontWeight.W_700, expand=True),
            _chip(str(len(sched_rows)), accent) if sched_rows else None,
        ], spacing=8),
        *sched_kids,
    )

    # ================================================== 4 · limits widget
    def _bar(label: str, used: int, limit: int, remaining: int,
             reset: float, icon: str) -> ft.Column:
        frac = (used / limit) if limit else 0.0
        frac = max(0.0, min(1.0, frac))
        color = (ft.Colors.ERROR if frac > 0.9
                 else ft.Colors.SECONDARY if frac > 0.6 else accent)
        reset_txt = (" · resets " + fmt_next_run(reset)) if reset else ""
        return ft.Column([
            ft.Row([
                ft.Icon(icon, size=15, color=color),
                ft.Text(label, size=TS_BODY_MD, expand=True),
                ft.Text(f"{used:,} / {limit:,}{reset_txt}", size=TS_BODY_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=8),
            ft.ProgressBar(value=frac, color=color, bar_height=6,
                           bgcolor=ft.Colors.with_opacity(
                               0.12, ft.Colors.OUTLINE),
                           border_radius=3),
        ], spacing=6)

    lim_kids: list = []
    if lim["has_window"]:
        req_used = max(0, lim["req_limit"] - lim["req_remaining"])
        tok_used = max(0, lim["tok_limit"] - lim["tok_remaining"])
        lim_kids.append(_bar("Requests (current window)", req_used,
                             lim["req_limit"], lim["req_remaining"],
                             lim["req_reset"], ft.Icons.SEND_OUTLINED))
        if lim["tok_limit"]:
            lim_kids.append(_bar("Tokens (current window)", tok_used,
                                 lim["tok_limit"], lim["tok_remaining"],
                                 lim["tok_reset"], ft.Icons.DATA_USAGE))
        lim_kids.append(ft.Text(
            f"From Groq's rate-limit headers on your last reply — "
            f"approximate, plan-dependent.",
            size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT))
    else:
        lim_kids.append(_empty(
            ft.Icons.SPEED,
            _t("Limits appear after your next reply — Groq reports them "
               "per response.")))
    lim_card = card(
        ft.Row([
            ft.Icon(ft.Icons.SPEED, size=20, color=accent),
            ft.Text(_t("Usage & limits"), size=TS_TITLE_SM,
                    weight=ft.FontWeight.W_700, expand=True),
            ft.Text(lim["model"], size=TS_BODY_SM, max_lines=1,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ], spacing=8),
        *lim_kids,
    )

    # ================================================== 5 · quick prompt
    all_chats = app.store.list_chats()
    target_id = app.prefs.widget_target_chat
    target = next((c for c in all_chats if c.id == target_id), None)

    feedback = ft.Text("", size=TS_BODY_SM)

    prompt_field = ft.TextField(
        label=_t("Message to send"), value="", dense=True, filled=True,
        border_radius=R_FIELD, multiline=True, min_lines=1, max_lines=4,
        hint_text=_t("Runs the model without opening the chat"),
        on_submit=lambda e: asyncio.ensure_future(_send()))

    def _pick_chat() -> None:
        rows = []
        for c in all_chats[:60]:
            rows.append(ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, size=20,
                            color=accent),
                    ft.Column([
                        ft.Text(c.title or _t("New chat"), size=TS_BODY_MD,
                                weight=ft.FontWeight.W_600, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(time.strftime("%d %b · %H:%M",
                                              time.localtime(c.updated)),
                                size=TS_LABEL_SM,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ], spacing=2, expand=True),
                    ft.Icon(ft.Icons.CHECK_ROUNDED, size=18, color=accent,
                            visible=bool(c.id == target_id)),
                ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ink=True, border_radius=R_FIELD,
                on_click=lambda e, cid=c.id: _set_target(cid),
                padding=ft.Padding.symmetric(vertical=6, horizontal=6),
            ))
        if not all_chats:
            rows.append(_empty(ft.Icons.FORUM_OUTLINED,
                               "No chats yet — start one first."))
        sheet = ft.BottomSheet(
            ft.Container(
                padding=ft.Padding.all(16),
                content=ft.Column([
                    _sheet_grabber(),
                    ft.Text(_t("Send prompts to…"), size=TS_TITLE_MD,
                            weight=ft.FontWeight.W_700),
                    ft.Container(height=6),
                    ft.Column(rows, spacing=4, tight=True,
                              scroll=ft.ScrollMode.AUTO, expand=True),
                ], spacing=0, tight=True),
                height=460,
            ),
            show_drag_handle=True,
            on_dismiss=lambda e: None,
        )
        page.show_dialog(sheet)

    def _set_target(cid: str) -> None:
        app.prefs.widget_target_chat = cid
        app.store.save_prefs()
        try:
            page.pop_dialog()
        except Exception:  # noqa: BLE001
            pass
        _rend()

    async def _send(_e=None) -> None:
        text = (prompt_field.value or "").strip()
        if not target_id or target is None:
            toast(page, _t("Pick a chat first"), error=True)
            _pick_chat()
            return
        if not text:
            toast(page, _t("Write a message first"))
            return
        if not app.prefs.api_key:
            await app.show_key_dialog()
            return
        send_btn.disabled = True
        feedback.value = "Sending…"
        feedback.color = ft.Colors.ON_SURFACE_VARIANT
        try:
            page.update()
        except Exception:  # noqa: BLE001
            pass
        res = await widget_send_prompt(app, target_id, text)
        send_btn.disabled = False
        if res == "sent":
            prompt_field.value = ""
            feedback.value = _t("Sent — the reply is in {name}",
                                name=(target.title or _t("the chat")))
            feedback.color = ft.Colors.SECONDARY
            haptic(page, "light")
        elif res == "queued":
            prompt_field.value = ""
            feedback.value = ("Queued — that chat is busy; it fires when "
                              "the stream ends")
            feedback.color = ft.Colors.SECONDARY
            haptic(page, "light")
        elif res == "nokey":
            feedback.value = "No API key set"
            feedback.color = ft.Colors.ERROR
        else:
            feedback.value = "Couldn't send: " + res
            feedback.color = ft.Colors.ERROR
        try:
            page.update()
        except Exception:  # noqa: BLE001
            pass
        if res in ("sent", "queued"):
            await asyncio.sleep(2.5)     # let the feedback land, then
            _rend()                      # refresh the numbers

    send_btn = ft.FilledButton(
        content=ft.Text(_t("Send")), icon=ft.Icons.SEND,
        expand=True,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=R_FIELD)),
        on_click=lambda e: asyncio.ensure_future(_send()),
    )
    prompt_card = card(
        ft.Row([
            ft.Icon(ft.Icons.BOLT, size=20, color=accent),
            ft.Text(_t("Quick prompt"), size=TS_TITLE_SM,
                    weight=ft.FontWeight.W_700, expand=True),
            _chip(_t("widget"), accent),
        ], spacing=8),
        ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.FORUM_OUTLINED, size=20, color=accent),
                ft.Column([
                    ft.Text(_t("SEND TO"), size=TS_LABEL_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                    ft.Text((target.title or "New chat") if target
                            else _t("Choose a chat…"), size=TS_BODY_MD,
                            weight=ft.FontWeight.W_600, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS),
                ], spacing=2, expand=True),
                ft.Icon(ft.Icons.CHEVRON_RIGHT, size=18,
                        color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ink=True, border_radius=R_FIELD,
            on_click=lambda e: _pick_chat(),
            padding=ft.Padding.symmetric(vertical=4, horizontal=6),
        ),
        prompt_field,
        send_btn,
        feedback,
    )

    # native-widget banner: this page configures & previews what the
    # launcher widgets show (they read <data>/widgets.json)
    hs_banner = card(
        ft.Row([
            ft.Icon(ft.Icons.SMARTPHONE, size=20, color=accent),
            ft.Column([
                ft.Text(_t("Home-screen widgets"), size=TS_TITLE_SM,
                        weight=ft.FontWeight.W_700),
                ft.Column([
                    ft.Text(_t("Long-press your home screen → Widgets → TakGroq."),
                            size=TS_BODY_SM,
                            color=ft.Colors.with_opacity(0.85,
                                                         ft.Colors.ON_SURFACE)),
                    ft.Text(_t("5 widgets: Status · Queue · Scheduled · Limits · Quick prompt. Refresh: 30 min, app open, or tap.")
,                            size=TS_BODY_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                ], spacing=3),
            ], spacing=3, expand=True),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )

    kids = [
        section(ft.Icons.SMARTPHONE, "Native widgets", hs_banner),
        section(ft.Icons.DASHBOARD, "Status", status_card),
        section(ft.Icons.INBOX, "Queued messages", queue_card),
        section(ft.Icons.SCHEDULE, "Scheduled messages", sched_card),
        section(ft.Icons.SPEED, "Limits", lim_card),
        section(ft.Icons.BOLT, "Quick prompt", prompt_card),
        ft.Container(height=8),
    ]
    # v1.11.1: eager Column, not ListView — the page is bounded (banner +
    # 5 cards + quick prompt); lazy ListViews left below-fold cards
    # unmaterialized in web canvaskit and broke scroll-to-quick-prompt.
    # (Column has no padding param in flet 1.1 — the Container provides it.)
    scroll_col = ft.Column(kids, spacing=12, expand=True,
                           scroll=ft.ScrollMode.AUTO)
    list_view = ft.Container(
        expand=True,
        padding=ft.Padding.symmetric(vertical=16, horizontal=16),
        content=scroll_col,
    )

    # a Quick-prompt widget tap wants the composer ready: scroll it into
    # view (the card sits at the list's end) and focus it — after the
    # page has actually mounted
    if getattr(app, "quick_focus", False):
        app.quick_focus = False

        async def _focus_quick() -> None:
            try:
                await asyncio.sleep(0.05)     # mount
                await scroll_col.scroll_to(offset=-1, duration=1)
                await prompt_field.focus()
            except Exception:  # noqa: BLE001
                pass
        asyncio.ensure_future(_focus_quick())

    return ft.SafeArea(
        expand=True,
        content=ft.Column([
            ft.AppBar(
                leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                                      on_click=lambda e: app.back()),
                title=ft.Text(_t("Widgets"), weight=ft.FontWeight.W_600),
                center_title=True, bgcolor=ft.Colors.SURFACE,
                actions=[
                    ft.IconButton(icon=ft.Icons.REFRESH,
                                  tooltip=_t("Refresh widgets"),
                                  on_click=lambda e: (
                                      _rend(), toast(page, _t("Refreshed")))),
                ],
            ),
            list_view,
        ], spacing=0, expand=True),
    )


# ---------------------------------------------------------------- app shell
class TakApp:
    def __init__(self, page: ft.Page):
        self.page = page
        _PAGE_REF[0] = page          # for copy/link helpers inside bubbles
        self.store = Store()
        self.store.prefs = self.store.load_prefs()
        self.prefs = self.store.prefs
        self.models_cache: list[tuple[str, str]] = list(FALLBACK_MODELS)
        self.view: str = "onboarding"      # onboarding | chats | chat | settings | search | studio
        self.studio_def: Optional[dict] = None   # v1.9: form state
        self.studio_pid: Optional[str] = None    # plugin file being edited
        self.studio_mode: str = "form"           # form | code
        self.studio_code: str = ""
        self.current_folder: str = ""      # "" = All chats (folder filter)
        self.current_chat_id: Optional[str] = None
        self.chat_screen: Optional[ChatScreen] = None
        self._key_dialog_open = False
        self.scheduler = Scheduler(self)
        self._widget_last: float = 0.0   # v1.11: last widgets.json write
        self.quick_focus: bool = False   # v1.11: route to quick prompt
        self.search_query: str = ""        # v1.3: chats-page search
        self.chat_selection: set = set()  # v1.3: multi-select chat ids
        self._models_loading: bool = False  # v1.4: model list fetch in flight
        # v1.6 plugin system: registry + builtins + user-dropped plugins
        self.plugins = PluginManager(self.store)
        for _p in (WorkspacePlugin(), WebPlugin(), GitHubPlugin(),
                   GmailPlugin(), DevicePlugin(),
                   TimePlugin(), MathPlugin(), TextPlugin(), RandomPlugin(),
                   PasswordsPlugin(), ColorPlugin(), NotesPlugin(),
                   TodosPlugin(), RemindersPlugin(), WeatherPlugin(),
                   NewsPlugin(), WikipediaPlugin(), DictionaryPlugin(),
                   TranslatePlugin(), CurrencyPlugin(), CryptoPlugin(),
                   QrPlugin(), GeoPlugin(), HttpPlugin(), ShortenPlugin(),
                   CalendarsPlugin(), EventsPlugin(), HabitsPlugin(),
                   ExpensesPlugin(), SubscriptionsPlugin(),
                   FlashcardsPlugin(), CountryPlugin(), BooksPlugin(),
                   RecipesPlugin(), HolidaysPlugin(), NumbersPlugin(),
                   GpaPlugin(), RegexPlugin(), HashesPlugin(),
                   SubnetPlugin(), NetworkPlugin(), RssPlugin(),
                   LoremPlugin(), DiffPlugin(), AnalysisPlugin(),
                   FinancePlugin(), ShoppingPlugin(), HealthPlugin(),
                   ChatsearchPlugin(), FunPlugin(), MusicPlugin(),
                   SunmoonPlugin(), PrayersPlugin(), WorldPlugin(),
                   BookmarksPlugin()):
            self.plugins.register(_p)
        try:
            self.plugins.load_external()
        except Exception:  # noqa: BLE001
            pass

        set_lang(self.prefs.lang or "en")
        try:
            page.rtl = is_fa()          # full RTL mirroring for Persian
        except Exception:  # noqa: BLE001
            pass
        try:
            page.fonts = {
                "Vazirmatn": "fonts/Vazirmatn-Regular.ttf",
                "Vazirmatn-Bold": "fonts/Vazirmatn-Bold.ttf",
            }
        except Exception:  # noqa: BLE001
            pass
        page.title = f"{APP_NAME} {APP_VERSION}"
        try:
            page.on_resize = self._on_resize
        except Exception:  # noqa: BLE001
            pass
        try:
            # v1.11: pause → persist the widget snapshot (the native
            # widgets refresh on resume); resume → route a widget tap
            page.on_app_lifecycle_state_change = self._on_app_lifecycle
        except Exception:  # noqa: BLE001
            pass
        self.apply_theme()

    def _on_app_lifecycle(self, e) -> None:
        try:
            state = str(getattr(e, "state", ""))
        except Exception:  # noqa: BLE001
            state = ""
        if "pause" in state or "inactive" in state:
            write_widget_state(self, force=True)
        elif "resume" in state:
            write_widget_state(self, force=True)
            check_widget_nav(self)

    def _on_resize(self, e) -> None:
        """Viewport crossed the wide-column threshold → relayout."""
        if self.view in ("chats", "chat", "settings", "schedules",
                        "search", "studio", "widgets"):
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
        self.page.theme = ft.Theme(
            color_scheme=TAK_DARK if self.dark else TAK_LIGHT,
            font_family="Vazirmatn" if is_fa() else None)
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

    def set_language(self, lang: str) -> None:
        """v1.12: persist + apply a UI language, then rebuild everything."""
        self.prefs.lang = lang
        self.store.save_prefs()
        set_lang(lang)
        try:
            self.page.rtl = is_fa()
        except Exception:  # noqa: BLE001
            pass
        self.apply_theme()
        self._render()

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
            content=ft.Text(_t("Test connection")),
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
            toast(page, _t("{name} settings saved", name=p.name))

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
                    ft.Text(p_disp(p.name), size=18, weight=ft.FontWeight.W_700),
                    ft.Text(_t("v{v} · {a}", v=p.version, a=p.author), size=TS_LABEL_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT),
                ], spacing=1, expand=True),
                enable,
            ], spacing=12),
            ft.Text(p_disp_desc(p.name, p.description), size=TS_BODY_SM,
                    color=ft.Colors.ON_SURFACE_VARIANT),
        ]
        if fields:
            content_rows.append(ft.Divider(height=1))
            content_rows.append(ft.Text(_t("Credentials"), size=TS_LABEL_SM,
                                        weight=ft.FontWeight.W_700,
                                        color=ACCENT if self.dark else ACCENT_DARK))
            content_rows.extend(fields.values())
            content_rows.append(ft.Row(
                [test_btn, ft.Container(expand=True), test_lbl],
                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        content_rows.append(ft.Divider(height=1))
        content_rows.append(ft.Text(_t("Tools"), size=TS_LABEL_SM,
                                    weight=ft.FontWeight.W_700,
                                    color=ACCENT if self.dark else ACCENT_DARK))
        content_rows.extend(tool_rows)

        sheet = ft.BottomSheet(
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=8, horizontal=16),
                content=ft.Column([
                    _sheet_grabber(),
                    ft.Row([
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=20, tooltip=_t("Close"),
                                      on_click=lambda e: _close()),
                    ], spacing=4),
                    *content_rows,
                    ft.Container(height=4),
                    ft.FilledButton(content=ft.Text(_t("Save")),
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

    # ------------------------------------------------------ v1.9 plugin studio
    def open_studio(self, pid: Optional[str] = None) -> None:
        """Open the Plugin Studio: new definition, existing studio
        definition (form mode) or raw file (code mode)."""
        src, d, err = "", _studio_def_new(), ""
        code_mode = False
        if pid:
            src, d, err = _studio_read_file(self, pid)
            if d is None:
                code_mode = True
                if not src:
                    toast(self.page, err or "Plugin not found", error=True)
                    return
        self.studio_def = d
        self.studio_pid = pid
        self.studio_mode = "code" if code_mode else "form"
        self.studio_code = src if code_mode else ""
        self.view = "studio"
        self._render()

    def studio_save_form(self) -> None:
        """Validate -> generate -> write -> reload; toast the outcome."""
        d = self.studio_def or {}
        errors = _studio_validate(self, d)
        if errors:
            self._studio_show_errors(errors)
            return
        src = _studio_generate_code(d)
        plug, err = _studio_exec(src, "tak_studio_presave")
        if plug is None:
            self._studio_show_errors(["Generated code failed to load: " + err])
            return
        pid = plug.id
        pdir = self.store.dir / "plugins"
        try:
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / (pid + ".py")).write_text(src, "utf-8")
        except OSError as ex:
            toast(self.page, "Couldn't save: " + str(ex), error=True)
            return
        if self.studio_pid and self.studio_pid != pid:
            old = pdir / (self.studio_pid + ".py")      # renamed
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            self.plugins.load_external()
        except Exception:  # noqa: BLE001
            pass
        self.plugins.set_enabled(pid, bool(d.get("enabled", True)))
        self.studio_pid = pid
        n = len(d.get("tools") or [])
        toast(self.page, _t("Installed {name} ({n} tools) — try it in a chat",
                            name=p_disp(plug.name), n=n))
        self.view = "settings"
        self._render()

    def studio_save_code(self, src: str) -> None:
        plug, err = _studio_exec(src or "", "tak_studio_code")
        if plug is None:
            self._studio_show_errors(["Code didn't compile: " + err])
            return
        pid = plug.id
        pdir = self.store.dir / "plugins"
        try:
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / (pid + ".py")).write_text(src, "utf-8")
        except OSError as ex:
            toast(self.page, "Couldn't save: " + str(ex), error=True)
            return
        if self.studio_pid and self.studio_pid != pid:
            old = pdir / (self.studio_pid + ".py")
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            self.plugins.load_external()
        except Exception:  # noqa: BLE001
            pass
        self.studio_pid = pid
        toast(self.page, "Installed '" + plug.name + "' from code")
        self.view = "settings"
        self._render()

    def studio_delete(self) -> None:
        """Remove this user plugin file (with confirmation)."""
        pid = self.studio_pid
        if not pid:
            return
        page = self.page

        def _really():
            f = self.store.dir / "plugins" / (pid + ".py")
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
            self.studio_pid = None
            self.studio_def = None
            try:
                self.plugins.load_external()
            except Exception:  # noqa: BLE001
                pass
            self.view = "settings"
            self._render()
            toast(page, _t("Deleted plugin {pid}", pid=pid))

        confirm_dialog(page, _t("Delete plugin {pid}?", pid=pid),
                       "The plugin file is removed from this device. "
                       "Chats that used its tools keep their history.",
                       on_yes=_really, yes_text="Delete", danger=True)

    def _studio_show_errors(self, errors: list) -> None:
        page = self.page
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(_t("Can't save yet"), weight=ft.FontWeight.W_600),
            content=ft.Container(
                width=340,
                content=ft.Column([
                    ft.Text(e, size=TS_BODY_MD,
                            color=ft.Colors.ON_SURFACE_VARIANT)
                    for e in errors[:6]],
                    spacing=6, tight=True, scroll=ft.ScrollMode.AUTO,
                    height=min(300, 26 * len(errors[:6]) + 20))),
            actions=[ft.TextButton(_t("Got it"), on_click=lambda e: page.pop_dialog())],
        )
        page.show_dialog(dlg)

    def open_schedules(self) -> None:
        self.view = "schedules"
        self._render()

    def open_widgets(self) -> None:
        """v1.10: the widgets dashboard."""
        self.view = "widgets"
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
            toast(page, _t("Create a chat first"), error=True)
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
            label=_t("Message"), value=(edit.message if is_edit else preset_text),
            multiline=True, min_lines=1, max_lines=2, border_radius=R_FIELD,
            hint_text=_t("What should be sent automatically?"))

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
                               first_date=_datetime.now().date() - _timedelta(days=365),
                               last_date=_datetime.now().date() + _timedelta(days=3650))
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
                ft.Segment(value="once", label=ft.Text(_t("Once"))),
                ft.Segment(value="daily", label=ft.Text(_t("Daily"))),
                ft.Segment(value="weekly", label=ft.Text(_t("Weekly"))),
            ],
            allow_multiple_selection=False, allow_empty_selection=False,
            on_change=lambda e: _sync_kind(),
        )

        interval_field = ft.TextField(
            label=_t("Every N days"), value=str(edit.interval if is_edit else 1),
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
                padding=ft.Padding.symmetric(horizontal=9, vertical=8),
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
            label=_t("Chat"), value=(edit.chat_id if is_edit else chat.id), border_radius=R_FIELD,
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
                toast(page, _t("Message is empty"), error=True)
                return
            kind_cur = next(iter(kind_seg.selected))
            at = _parse_at()
            if at is None:
                toast(page, _t("Pick a valid date and time"), error=True)
                return
            try:
                interval = max(1, int((interval_field.value or "1").strip() or "1"))
            except ValueError:
                interval = 1
            if kind_cur == "once" and at <= time.time() + 5:
                toast(page, _t("Pick a time in the future — schedules run in "
                            "your local time"), error=True)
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
            write_widget_state(self, force=True)   # v1.11: widget snapshot
            self.scheduler.start()      # in case it isn't ticking yet
            toast(page, _t("Updated ✓ {when}" if is_edit else "Scheduled ✓ {when}",
                        when=fmt_next_run(sch.next_run())))
            self.rebuild_current_view()
            _close()

        dlg = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.Icons.SCHEDULE_SEND, color=accent, size=22),
                ft.Text(_t("Edit schedule") if is_edit else _t("Schedule message"),
                        weight=ft.FontWeight.W_700),
            ], spacing=8),
            content=ft.Column([
                chat_dd, msg_field, kind_seg,
                date_time_row,
                ft.Text(_t("Runs in your local time ({tz})", tz=(time.tzname[0] or "")),
                        size=TS_LABEL_SM, color=ft.Colors.ON_SURFACE_VARIANT),
                wd_container,
                interval_field, info,
            ], spacing=12, tight=True, scroll=ft.ScrollMode.AUTO),
            actions=[
                ft.TextButton(content=ft.Text(_t("Cancel")), on_click=lambda e: _close()),
                ft.FilledButton(content=ft.Text(_t("Save") if is_edit else _t("Schedule")),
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
        if self.view == "widgets":
            self.view = "chats"
            self._render()
        elif self.view == "studio":
            self.view = "settings"
            self._render()
        elif self.view == "settings":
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
                              "back online", _t("Retry"), _retry)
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
            toast(page, _t("Export failed: {ex}", ex=ex), error=True)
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
                toast(page, _t("Backup saved: {path}", path=saved))
            else:
                # user cancelled OR platform refused the bytes API — offer
                # the clipboard so the data is never lost
                await copy_text(page, self.store.export_backup())
                toast(page, _t("Backup copied to clipboard (picker unavailable)"))
        except Exception as ex:  # noqa: BLE001
            await copy_text(page, self.store.export_backup())
            toast(page, _t("Backup copied to clipboard (picker unavailable)"))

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
            toast(page, _t("Could not read the backup file: {ex}", ex=ex), error=True)
            return
        try:
            counts = self.store.import_backup(doc, mode="merge" if merge else "overwrite")
        except ValueError as ex:
            toast(page, str(ex), error=True)
            return
        except Exception as ex:  # noqa: BLE001
            toast(page, _t("Import failed: {ex}", ex=ex), error=True)
            return
        self.store.prefs = self.store.load_prefs()
        self.prefs = self.store.prefs
        toast(page, _t("Imported ✓ {c} chats ({m} messages), {f} folders, {s} schedules",
                c=counts['chats'], m=counts['messages'],
                f=counts['folders'], s=counts['schedules']))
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
            hint_text=_t("Search models…"), dense=True, filled=True,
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
                    toast(page, _t("Model for this chat: {mid}", mid=mid))
                else:
                    self.prefs.model = mid
                    self.store.save_prefs()
                    _close()
                    toast(page, _t("Default model: {mid}", mid=mid))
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
                icon_color=accent, icon_size=18, tooltip=_t("Pin to top"),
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
                    content=ft.Text(_t("No models match your search"), size=TS_BODY_MD,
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
                    _sheet_grabber(),
                    ft.Row([
                        ft.Icon(ft.Icons.SMART_TOY_OUTLINED, size=20, color=accent),
                        ft.Text(_t("Choose a model"), size=TS_TITLE_MD,
                                weight=ft.FontWeight.W_700),
                        ft.Container(expand=True),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=18, tooltip=_t("Close"),
                                      on_click=lambda e: _close()),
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
            asyncio.ensure_future(search.focus())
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
        tf = ft.TextField(label=_t("Groq API key"), value=prefs.api_key, password=True,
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
                          ft.Text(_t("Your Groq API key"), weight=ft.FontWeight.W_600)], spacing=8),
            # responsive width (fixed 320px overflowed narrow phones)
            content=ft.Container(content=ft.Column([tf, key_hint], spacing=4,
                                                   tight=True), expand=True),
            actions=[
                ft.TextButton(content=ft.Text(_t("Cancel")), on_click=_cancel),
                ft.FilledButton(content=ft.Text(_t("Save")), on_click=lambda e: asyncio.ensure_future(_save())),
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
        if not prefs.lang:
            # v1.12: first run — pick a UI language before anything else
            self.page.clean() if hasattr(self.page, "clean") else None
            self.page.controls = []
            self.page.add(self._wrap_wide(build_language_page(self)))
            self.page.update()
            return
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
        elif self.view == "widgets":
            self.page.add(self._wrap_wide(build_widgets_page(self)))
        elif self.view == "studio" and self.studio_def is not None:
            self.page.add(self._wrap_wide(build_studio_page(self)))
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
                    ft.Text(_t("{n} queued — sent when this reply ends", n=nq),
                            size=12, color=ft.Colors.ON_SURFACE_VARIANT,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True),
                    ft.TextButton(content=ft.Text(_t("Clear"), size=12),
                                  tooltip=_t("Remove queued messages"),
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
                    chips.append(ft.Text(_t("+{n} more", n=len(chat_schedules) - 3),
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
                                      tooltip=_t("Previous"),
                                      on_click=lambda e: cs.find_next(-1)),
                        ft.IconButton(icon=ft.Icons.KEYBOARD_ARROW_DOWN, icon_size=16,
                                      tooltip=_t("Next"),
                                      on_click=lambda e: cs.find_next(1)),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=16,
                                      tooltip=_t("Close find"),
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
                                # BOTH buttons live in the row and swap via
                                # .visible from _set_busy() — the old
                                # `stop_btn if streaming else send_btn`
                                # picked once at build time, so the stop
                                # button never actually appeared mid-reply
                                [cs.tpl_btn, cs.jump_btn, cs.composer,
                                 cs.stop_btn, cs.send_btn],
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
                    label=_t("Leave empty to use the global prompt"),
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
                    label=_t("Search this chat"),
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
                confirm_dialog(self.page, _t("Clear messages?"),
                               _t("All messages in this chat are removed "
                                  "(the chat itself stays)."),
                               yes_text=_t("Clear"), on_yes=lambda: _do_clear())

            def _do_clear():
                chat.messages = []
                self.store.save_chat(chat)
                cs.rebuild()
                self.page.update()

            return ft.PopupMenuButton(
                icon=ft.Icons.MORE_VERT,
                icon_color=ft.Colors.ON_SURFACE,
                tooltip=_t("Chat menu"),
                items=[
                    ft.PopupMenuItem(icon=ft.Icons.TUNE, content=ft.Text(_t("Chat system prompt")),
                                     on_click=lambda e: asyncio.ensure_future(_sys_prompt())),
                    ft.PopupMenuItem(icon=ft.Icons.SEARCH, content=ft.Text(_t("Find in chat")),
                                     on_click=lambda e: _find()),
                    ft.PopupMenuItem(icon=ft.Icons.TEXT_SNIPPET, content=ft.Text(_t("Templates")),
                                     on_click=lambda e: _templates()),
                    ft.PopupMenuItem(icon=ft.Icons.CONTENT_COPY, content=ft.Text(_t("Copy chat (Markdown)")),
                                     on_click=lambda e: asyncio.ensure_future(_export())),
                    ft.PopupMenuItem(icon=ft.Icons.SHARE, content=ft.Text(_t("Share chat")),
                                     on_click=lambda e: asyncio.ensure_future(_share())),
                    ft.PopupMenuItem(icon=ft.Icons.HOURGLASS_TOP,
                                     content=ft.Text(_t("Clear queued messages")),
                                     on_click=lambda e: (cs._clear_queue()
                                                         if cs else None)),
                    ft.PopupMenuItem(icon=ft.Icons.SPEED,
                                     content=ft.Text(_t("Usage & limits")),
                                     on_click=lambda e: self.open_settings_usage()),
                    ft.PopupMenuItem(icon=ft.Icons.SCHEDULE_SEND,
                                     content=ft.Text(_t("Schedule message…")),
                                     on_click=lambda e: asyncio.ensure_future(
                                         self.show_schedule_dialog(
                                             chat,
                                             preset_text=((cs.composer.value or "").strip()
                                                          if cs is not None else "")))),
                    ft.PopupMenuItem(icon=ft.Icons.SCHEDULE,
                                     content=ft.Text(_t("Scheduled messages")),
                                     on_click=lambda e: self.open_schedules()),
                    ft.PopupMenuItem(icon=ft.Icons.DELETE_SWEEP if hasattr(ft.Icons, "DELETE_SWEEP") else ft.Icons.DELETE_OUTLINE,
                                     content=ft.Text(_t("Clear messages")),
                                     on_click=lambda e: _clear()),
                    ft.PopupMenuItem(icon=ft.Icons.SETTINGS, content=ft.Text(_t("Settings")),
                                     on_click=lambda e: self.open_settings()),
                ],
            )

        return ft.AppBar(
            leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK, tooltip=_t("Back"),
                                  on_click=lambda e: self.back()),
            title=ft.Row([
                _avatar_circle(chat.id or chat.title, chat.title or "C",
                               self.dark, size=36, font_px=14),
                # expand=True + ellipsis: without it a long chat title ran
                # underneath the app-bar action icons
                ft.Column([
                    ft.Text(chat.title or _t("New chat"), size=TS_TITLE_MD, weight=ft.FontWeight.W_600,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(cs.chat.model or cs.prefs.model, size=TS_LABEL_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ], spacing=0, tight=True, expand=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            center_title=False,
            bgcolor=ft.Colors.SURFACE,
            actions=[
                # v1.6: this chat's workspace files (plugins)
                ft.IconButton(
                    icon=ft.Icons.FOLDER_OPEN, tooltip=_t("Chat workspace files"),
                    on_click=lambda e: cs.open_workspace()),
                # quick model switch without leaving the chat (v1.4)
                ft.IconButton(
                    icon=ft.Icons.TUNE, tooltip=_t("Switch model"),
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
    _MAIN_LOOP[0] = asyncio.get_running_loop()
    app = TakApp(page)
    page._tak_app = app
    page.on_close = lambda e: None
    if app.prefs.onboarded and app.prefs.api_key:
        app.view = "chats"
        asyncio.ensure_future(app.refresh_models(silent=True))
        # scheduler: fires due/overdue scheduled messages, then keeps ticking
        app.scheduler.start()
    # v1.11: seed the home-screen widget state, then honor a widget tap
    # that launched us (widget-nav.json routes to the right page)
    write_widget_state(app, force=True)
    check_widget_nav(app)
    app._render()


def main() -> None:
    ft.run(app_main)


if __name__ == "__main__":
    main()


