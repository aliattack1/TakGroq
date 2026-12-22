# TakGroq Plugin Framework (v1.6)

Plugins give the model **tools** it can call mid-conversation (Groq
function calling): workspace files, web fetch, GitHub, Gmail, and device
actions — plus anything you drop in as a `.py` file.

## Using plugins

- **Settings → Plugins**: enable/disable each plugin, enter its credentials
  (stored only on this device, like your API key), and **Test connection**.
- In a chat, just ask in plain language — *"save a file named poem.txt with…"*,
  *"push this to my repo"*, *"send me an email summary"*. The model calls the
  tool; a compact tool card shows what ran on the reply bubble.
- Tools with external effects (**commit to GitHub**, **send email**, **delete
  file**, **open URL**) pop a confirmation first: *Deny / Allow once /
  Always in this chat*.
- Slash commands work instantly without the model:
  `/ls`, `/read <file>`, `/write <file> <text>`, `/rm <file>`, `/tools`, `/help`.
- The 📂 button in a chat's app bar opens this chat's **workspace files**.

## Built-in plugins

| Plugin | Tools | Credentials |
|---|---|---|
| **Workspace files** (on by default) | `list_files`, `read_file`, `write_file`, `delete_file` — each chat has a private on-device folder | none |
| **Web fetch** (on by default) | `fetch_url` — reads a public page/API (HTML stripped, capped) | none |
| **GitHub** | `gh_whoami`, `gh_list_repos`, `gh_read_file`, `gh_write_file` (commit), `gh_list_issues`, `gh_create_issue`, `gh_create_repo` | personal access token (repo scope) |
| **Gmail** | `gmail_send`, `gmail_send_to_me` | your address + App Password (Google Account → Security → 2-Step Verification → App passwords) |
| **Device & app control** (on by default) | `open_url`, `copy_to_clipboard`, `notify`, `vibrate`, `set_theme`, `new_chat` | none |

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

## The "never stop mid-answer" engine (bonus context)

Replies run through `run_completion()`: a `max_tokens` cut triggers an
automatic *continue-mid-sentence* round (up to 4), HTTP 429 waits out the
reset window (live countdown on the bubble, up to 3 waits), and connection
hiccups retry with backoff — the streamed text so far is always preserved.
