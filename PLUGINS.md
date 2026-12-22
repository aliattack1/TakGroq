# TakGroq Plugin Framework (v1.7)

Plugins give the model **tools** it can call mid-conversation (Groq
function calling): 25 built-in plugins spanning files, knowledge, utilities
and integrations — plus anything you drop in as a `.py` file.

## Using plugins

- **Settings → Plugins**: enable/disable each plugin, enter its credentials
  (stored only on this device, like your API key), and **Test connection**.
- In a chat, just ask in plain language — *"save a file named poem.txt with…"*,
  *"push this to my repo"*, *"translate to Persian"*, *"remind me at 6pm"*.
  The model calls the tool; a compact tool card shows what ran on the bubble.
- Tools with external or destructive effects (**commit to GitHub**, **send
  email**, **delete files**, **open URL**, **non-GET HTTP**) pop a
  confirmation first: *Deny / Allow once / Always in this chat*.
- Slash commands work instantly without the model:
  `/ls`, `/read <file>`, `/write <file> <text>`, `/rm <file>`, `/tools`, `/help`.
- The 📂 button in a chat's app bar opens this chat's **workspace files**
  (text files show content; PNG/JPG previews render, e.g. generated QR codes).

> Tip: plugins that default ON are always sent to the model (57 tools
> ≈ 17 KB per request). If you only use a few, switch the rest off in
> Settings → Plugins to keep requests lean.

## Built-in plugins

### Files & workspace

| Plugin | Tools | Credentials |
|---|---|---|
| **Workspace files** (on) | `list_files`, `read_file`, `write_file`, `delete_file` — each chat has a private on-device folder | none |
| **Notes** (on) | `note_add`, `note_list`, `note_search`, `note_delete` — persistent notes shared across chats | none |
| **To-do list** (on) | `todo_add`, `todo_list`, `todo_done`, `todo_remove`, `todo_clear_done` | none |
| **Reminders** (on) | `reminder_add`, `reminder_list`, `reminder_remove` — reminders delivered as messages in this chat via the app's scheduler | none |

### Knowledge & web

| Plugin | Tools | Credentials |
|---|---|---|
| **Web fetch** (on) | `fetch_url` — read a public page/API (tags stripped, capped) | none |
| **Wikipedia** (on) | `wiki_search`, `wiki_summary` | none |
| **Dictionary** (on) | `define` — English definitions, phonetics, synonyms | none |
| **Translate** (on) | `translate` — ~30 languages (free MyMemory API) | none |
| **News** (off) | `news_search` — latest headlines (Google News RSS) | none |
| **Weather** (on) | `weather` — current + 2-day forecast (wttr.in) | none |
| **Maps & places** (off) | `geocode` — coordinates + OpenStreetMap link | none |
| **HTTP tester** (off) | `http_request` — raw GET/POST/PUT/DELETE (mini Postman) | none |

### Utilities

| Plugin | Tools |
|---|---|
| **Time & dates** (on) | `now`, `convert_time` (IANA zones & offsets), `date_diff`, `countdown` |
| **Calculator & units** (on) | `calculate` (safe AST evaluator), `unit_convert` (length/mass/volume/data/speed/temperature) |
| **Text utilities** (on) | `text_stats`, `text_case`, `text_lines`, `text_base64`, `text_url`, `text_json` |
| **Random & dice** (on) | `dice`, `coin`, `random_number`, `random_pick`, `random_shuffle` |
| **Passwords** (on) | `password`, `passphrase`, `password_strength` |
| **Colors** (on) | `color_info`, `color_contrast` (WCAG), `color_palette` |
| **QR codes** (on) | `qr_make` — PNG saved to the chat workspace, viewable in the Files sheet |
| **URL shortener** (on) | `shorten_url` (is.gd) |

### Money

| Plugin | Tools |
|---|---|
| **Currency** (on) | `currency_convert`, `currency_rates` (live ECB rates) |
| **Crypto prices** (off) | `crypto_price`, `crypto_top` (CoinGecko) |

### Integrations & device

| Plugin | Tools | Credentials |
|---|---|---|
| **GitHub** (off) | `gh_whoami`, `gh_list_repos`, `gh_read_file`, `gh_write_file` (commit), `gh_list_issues`, `gh_create_issue`, `gh_create_repo` | personal access token (repo scope) |
| **Gmail** (off) | `gmail_send`, `gmail_send_to_me` | address + App Password |
| **Device & app control** (on) | `open_url`, `copy_to_clipboard`, `notify`, `vibrate`, `set_theme`, `new_chat`, `storage_stats`, `usage_stats` | none |

Every chat's file tools are sandboxed to `<storage>/workspaces/<chat-id>/` —
path traversal (`..`, absolute paths, symlinks) is rejected, files cap at
1 MB, reads return at most 32 KB to the model.

## Writing your own plugin

Drop a `.py` file into `<app storage>/plugins/` exposing a `PLUGIN`
instance. The framework API is pre-injected — no imports needed:

```python
# <storage>/plugins/mood.py
class _MoodTool(Tool):
    name = "mood_of"                       # model calls: mood__mood_of
    description = "Rate the mood of a text on a 1-10 scale."
    params = (ToolParam("text", "string", "Text to rate"),)

    def run(self, ctx, text=""):
        words = set(text.lower().split())
        good = {"happy", "love", "great"}
        score = 10 if words & good else 5
        return ToolResult.text(f"Mood: {score}/10")

PLUGIN = type("MoodPlugin", (Plugin,), {
    "id": "mood",
    "name": "Mood rater",
    "icon": ft.Icons.MOOD,                  # shown in Settings
    "description": "Rates text mood.",
    "default_on": True,
    "secrets_schema": (),                   # tuple[SecretSpec, ...] if needed
    "tools": lambda self: [_MoodTool()],
})()
```

Rules of the framework:

- `Tool.run()` is plain Python; blocking I/O is fine (it runs in a worker
  thread). Return `ToolResult.text/error` — never raise, never touch UI.
- `Tool.danger = True` → the user confirms before every run.
- `Tool.ui = True` → runs on the UI loop (for page/app actions).
- `Plugin.secrets_schema` (tuple of `SecretSpec`) → Settings renders masked
  fields + a Test connection button (`test_connection(secrets)`).
- Secrets live only in the device's `prefs.json`, never in chat history or
  exports; tool cards show arguments, never credentials.
- Persistent plugin data: `<storage>/plugin-data/<name>.json` (see the
  notes/to-do plugins for the pattern).

## The "never stop mid-answer" engine (bonus context)

Replies run through `run_completion()`: a `max_tokens` cut triggers an
automatic *continue-mid-sentence* round (up to 4), HTTP 429 waits out the
reset window (live countdown on the bubble, up to 3 waits), and connection
hiccups retry with backoff — the streamed text so far is always preserved.
