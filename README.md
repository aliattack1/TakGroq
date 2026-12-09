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
  private data directory. Pin, rename, export (Markdown), delete.
- **Live model picker** — the model list is fetched from Groq's `/models`
  endpoint (with a static fallback), so new Groq models appear automatically.
- **Streaming replies** — token-by-token streaming over SSE, with a Stop button.
- **Edit anything** — tap the ⋮ on any bubble to edit *your* messages *and* the
  AI's answers, copy them, retry an AI reply, or delete them.
- **System prompt** — a global default in Settings *and* a per-chat override
  (⋮ menu → “Chat system prompt”).
- **Personalization (ChatGPT-style)** — tell TakGroq your nickname, work,
  education, traits and anything else; pick tone, reply length, formality and
  reply language. It's injected into every system prompt (togglable).
- **Myket integration** — official Myket intents: check for update
  (`myket://check-update?id=…`), rate & review (`myket://comment?id=…`), and
  developer apps (`myket://developer/…`), with web fallbacks.
- **Modern mobile UI** — Material 3 dark/light themes, safe-area aware, thumb-
  friendly, tuned for everyday Samsung phones (A06/A14 class).

## Build the APK

```bash
pip install flet flet-cli
flet build apk --arch arm64-v8a
```

Or use the included GitHub Actions workflows (`.github/workflows/`):

- **Signed** (`android-apk.yml`) — requires repo secrets `KEYSTORE_BASE64`,
  `KEYSTORE_PASSWORD`, `KEY_PASSWORD`, `KEY_ALIAS`.
- **Unsigned fallback** (`android-apk-unsigned.yml`) — runs automatically when
  the signing secrets are absent.

## Run on desktop (development)

```bash
pip install flet
python main.py
```

## Privacy

The API key and all chats live in the app's private storage
(`FLET_APP_STORAGE_DATA`). Requests go directly from the phone to
`https://api.groq.com/openai/v1` — there is no middle server. The key is never
exported, logged, or written anywhere outside the device.

## Package

`com.takgroq.app` — Myket page: <https://myket.ir/app/com.takgroq.app>

## License

MIT © aliattack1
