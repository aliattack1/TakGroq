# TakGroq

**A private Groq AI chat app for Android.** Your own API key, your own phone, your
own chat history — nothing passes through any server except Groq itself.

Built with [Flet](https://flet.dev) (Python + Flutter), published on
[Myket](https://myket.ir).

## Features

- **Bring your own key** — the app asks for *your personal* Groq API key on first
  launch, verifies it against `api.groq.com`, and stores it only in the app's
  private storage on the device. Get a free key at
  [console.groq.com/keys](https://console.groq.com/keys).
- **Local chats & history** — every conversation is saved as JSON in the app's
  private data directory. Pin, rename, export (Markdown), share, delete.
- **Search everything** — full-text search across chat titles and every
  message, with jump-to-chat results; plus a find-in-chat bar.
- **Live model picker** — the model list is fetched from Groq's `/models`
  endpoint (with a static fallback); star your favorites to pin them on top,
  and every chat remembers the model you last used in it.
- **Streaming replies** — token-by-token streaming over SSE, with a Stop button.
- **Read replies aloud (TTS)** — the speaker icon on any AI reply speaks it via
  Groq's Orpheus TTS model — **using the same API key you already use for
  chat**; no extra signup, voice and speed configurable.
- **Scheduled messages** — one-time, daily or weekly schedules (weekly ones pick
  their weekday), with native date/time pickers, editing, pause/resume, and
  catch-up on launch. Overdue one-time schedules expire instead of sending
  stale messages.
- **Message queue** — send while the AI is replying; queued messages persist
  across app restarts.
- **Home-screen widgets** (v1.11) — real Android launcher widgets:
  Status, Queued messages, Scheduled messages, Usage & limits and Quick
  prompt. Long-press the home screen → Widgets → TakGroq. They read a
  state snapshot the app keeps in its private storage and refresh every
  30 minutes, whenever you open the app, and on tap; tapping opens the
  matching page (the quick-prompt widget lands in the app with the
  composer focused). The in-app Widgets page (app bar) previews and
  configures them — including the quick-prompt target chat. (Android
  removed third-party *lock-screen* widgets in 5.0; these live on the
  home screen, which is what launchers offer.)
- **Templates** — save any message as a reusable prompt from its ⋮ menu, then
  insert it anywhere from the Templates sheet.
- **Backup & restore** — export all chats, folders, schedules, templates and
  settings to one JSON file (the API key is never included), and import with
  merge or overwrite.
- **AI titles** — new chats name themselves after the first exchange (can be
  turned off).
- **Edit anything** — tap the ⋮ on any bubble to edit *your* messages *and* the
  AI's answers, copy them, retry, retry-with-edits, save as template, or delete.
- **System prompt** — a global default in Settings *and* a per-chat override
  (⋮ menu → “Chat system prompt”).
- **Personalization (ChatGPT-style)** — tell TakGroq your nickname, work,
  education, traits and anything else; pick tone, reply length, formality and
  reply language. It's injected into every system prompt (togglable).
- **Bulk chat management** — long-press to select chats, then pin, move or
  delete them in bulk; swipe a chat right to pin, left to delete.
- **Myket integration** — official Myket intents: check for update
  (`myket://check-update?id=…`), rate & review (`myket://comment?id=…`), and
  developer apps (`myket://developer/…`), with web fallbacks.
- **Modern mobile UI** — Material 3 dark/light themes (plus true follow-system),
  safe-area aware, thumb-friendly, tuned for everyday Samsung phones (A06/A14
  class), with S/M/L text size and code-view options.

## Build the APK

```bash
pip install flet flet-audio flet-cli
flet build apk --arch arm64-v8a
```

`flet-audio` provides the TTS playback service and is required since v1.3.0.

Or use the included GitHub Actions workflows (`.github/workflows/`):

- **Signed** (`android-apk.yml`) — requires repo secrets `KEYSTORE_BASE64`,
  `KEYSTORE_PASSWORD`, `KEY_PASSWORD`, `KEY_ALIAS`.
- **Unsigned fallback** (`android-apk-unsigned.yml`) — runs automatically when
  the signing secrets are absent.

## Run on desktop (development)

```bash
pip install flet flet-audio
python main.py
```

## Privacy

The API key and all chats live in the app's private storage
(`FLET_APP_STORAGE_DATA`). Requests go directly from the phone to
`https://api.groq.com/openai/v1` — there is no middle server. The key is never
exported, logged, or written anywhere outside the device.

## Package

`com.takgroq.takgroq` — Myket page: <https://myket.ir/app/com.takgroq.takgroq>

## License

MIT © aliattack1
