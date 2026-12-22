# Changelog

All notable changes to TakGroq are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/); versions match `APP_VERSION`
in `main.py` and the Myket releases.

## [1.3.0] — 2026-12-22

The roadmap release: every bugfix from the v1.2.x audit plus the top feature
requests (search, backup, TTS, templates, and more).

### Fixed
- **Theme "Follow system" was inverted** — when the phone was light, TakGroq
  went dark (and vice versa). `platform_brightness` is now compared with
  `== ft.Brightness.DARK`.
- **Weekly schedules couldn't pick the weekday** — they always anchored to
  "today". The schedule dialog now has a weekday selector, and the first run
  rolls forward to the chosen day.
- **Date/time entry was free text** — the schedule dialog now uses native
  Material `DatePicker` / `TimePicker` dialogs instead of typed `YYYY-MM-DD`
  and `HH:MM` fields.
- **Stale one-time schedules fired no matter how old** — a message scheduled
  three days ago now expires if it is more than 24 h late; the card shows
  "missed — expired ✓" instead of sending an outdated message.
- **Catch-up toast over-counted** — the launch toast now separates
  successes and failures ("2 sent, 1 failed — see chats").
- **Run now on a paused schedule** fires and the card status now says
  "sent (schedule still paused)" so the next tick isn't a surprise.
- **Scheduler silently idled without an API key** — the schedules page
  shows a warning banner and the launch toast counts waiting schedules when
  the key is missing.

### Added
- **Search** — full-text search across chat titles and message bodies with a
  results page that jumps straight to the matching chat.
- **Find in chat** — a find bar in the open chat highlights matches and
  steps through them.
- **Backup & restore** — Settings → Backup: export all chats, folders,
  schedules, templates and preferences (never the API key) to a single JSON
  file; import merges or overwrites. Share target supported via the Android
  share sheet.
- **TTS — read replies aloud** — speaker icon on assistant bubbles speaks
  the reply using Groq's TTS (`canopylabs/orpheus-v1-english`) **with the
  same API key you already use** — no extra account or key. Voice and speed
  are configurable in Settings → Voice.
- **Templates (saved prompts)** — save any message as a reusable template
  from the bubble menu; a Templates sheet lists them for one-tap insert into
  the composer.
- **AI auto-title** — after the first exchange a chat is titled by the model
  itself (3–6 words), unless you already named it.
- **Model favorites** — star models in Settings to pin them to the top of
  the picker; every chat remembers the model you last used in it.
- **Composer drafts persist** — unsent text survives app restarts per chat.
- **Retry with edit** — the Retry menu on an AI reply offers "Retry with
  edits…" to tweak the last user message and resend.
- **Font size setting** — S / M / L text size for chat bubbles.
- **Code block options** — line numbers and word-wrap toggles for code
  blocks, persisted as preferences (Settings → Chat).
- **Multi-select on the chats list** — long-press to select several chats,
  then pin, move or delete them in bulk.
- **Swipe actions on chats** — swipe a chat row right to pin/unpin, left to
  delete (with undo in the toast).
- **Share chat as text** — chat menu now offers sharing the Markdown export
  via the Android share sheet (in addition to clipboard copy).
- **Version chip** — Settings → About shows "check Myket for updates"
  next to the version number.

### Changed
- **Scheduler clock is injectable** — `Scheduler(app, clock=…)` accepts a
  time source, so tick/catch-up tests run instantly (no real sleeps).
- CI keeps APK artifacts for 30 days and uploads the pytest log on failure.

### Blocked (documented, not implemented)
- **Local notifications** — flet 1.1.4 ships no notification service and the
  plugin mechanism it has (`flet build` pub dependencies) has no maintained
  local-notification package compatible with the 1.1.x service API; needs a
  flet upgrade first. See ROADMAP §2.
- **Share-in (Android intents)** — receiving shared text requires a
  `ShareTarget`/intent-filter API that flet 1.1.4 does not expose (`ft.Share`
  is outbound only). See ROADMAP §2.

## [1.2.0] — 2026-12-21
### Added
- Scheduled messages: one-time and recurring (daily / weekly), persisted in
  `schedules.json` with catch-up on launch, enable/pause toggles, Run now.
- Persistent message queue: send while the AI is replying; queued messages
  survive app restarts and resume automatically.
- Approximate usage & limits page (rate-limit headers + token counts).
- Model picker refresh from Groq `/models`.
- Folders for chats (rename/delete/move, pinned-first sorting).
- Editable messages with regenerate (ChatGPT-style), copy, retry, delete.
- Markdown rendering with theme-aware code cards (copy button inside).

## [1.1.0] — 2026-12-20
### Added
- Persistent message queue and usage/limits tracking groundwork.

## [1.0.0] — 2026-12-19
### Added
- Initial release: private Groq chat with onboarding, themes, chat history,
  streaming replies, personalization, Myket store integration.
