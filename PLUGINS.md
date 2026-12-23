# TakGroq Plugin Framework (v1.8)

Plugins give the model **tools** it can call mid-conversation (Groq
function calling): **55 built-in plugins / 139 tools** across ten
categories — plus anything you drop in as a `.py` file.

## Using plugins

- **Settings → Plugins**: enable/disable each plugin, enter its credentials
  (stored only on this device, like your API key), and **Test connection**.
- In a chat, just ask in plain language — *"save a file named poem.txt with…"*,
  *"what's today in the Persian calendar"*, *"log a 12.50 lunch expense"*,
  *"remind me at 6pm"*, *"tell me a joke"*. The model calls the tool; a
  compact tool card shows what ran on the bubble.
- Tools with external or destructive effects (**commit to GitHub**, **send
  email**, **delete files/data**, **open URL**, **non-GET HTTP**) pop a
  confirmation first: *Deny / Allow once / Always in this chat*.
- Slash commands work instantly without the model:
  `/ls`, `/read <file>`, `/write <file> <text>`, `/rm <file>`, `/tools`, `/help`.
- The 📂 button in a chat's app bar opens this chat's **workspace files**
  (text files show content; PNG/JPG previews render, e.g. generated QR codes).

> Tip: plugins marked **on** are always sent to the model (80 tools
> ≈ 26 KB per request). With 55 plugins available, turn off what you don't
> use in Settings → Plugins to keep requests lean — e.g. a writer might
> keep text/notes/flashcards on and switch off subnet/regex/crypto.

## Built-in plugins (55)

### Files & personal data (on by default)

| Plugin | Tools | Credentials |
|---|---|---|
| **Workspace files** | `list_files`, `read_file`, `write_file`, `delete_file` — each chat has a private on-device folder | none |
| **Notes** | `note_add`, `note_list`, `note_search`, `note_delete` — persistent notes shared across chats | none |
| **To-do list** | `todo_add`, `todo_list`, `todo_done`, `todo_remove`, `todo_clear_done` | none |
| **Reminders** | `reminder_add`, `reminder_list`, `reminder_remove` — delivered as messages in this chat via the app's scheduler | none |
| **Events countdown** | `event_add`, `events_list`, `event_remove` — saved events with days-remaining | none |
| **Habit tracker** | `habit_add`, `habit_checkin`, `habits_log`, `habit_remove` — streaks included | none |
| **Expenses & budget** | `expense_add`, `expense_list`, `expense_summary`, `budget_set` | none |
| **Subscriptions** (off) | `sub_add`, `subs_list`, `sub_remove` — monthly-equivalent total | none |
| **Flashcards** (off) | `card_add`, `cards_list`, `cards_quiz`, `card_check` — questions return without answers; replies are graded | none |
| **Read-later bookmarks** (off) | `bookmark_add`, `bookmarks_list`, `bookmark_remove` | none |

### Knowledge & web

| Plugin | Tools | Credentials |
|---|---|---|
| **Web fetch** | `fetch_url` — read a public page/API (tags stripped, capped) | none |
| **Wikipedia** | `wiki_search`, `wiki_summary` (REST + action-API fallback) | none |
| **Dictionary** | `define` — English definitions, phonetics, synonyms | none |
| **Translate** | `translate` — ~30 languages (free MyMemory API) | none |
| **News** (off) | `news_search` — latest headlines (Google News RSS) | none |
| **Weather** | `weather` — current + 2-day forecast (wttr.in) | none |
| **Maps & places** (off) | `geocode` — coordinates + OpenStreetMap link | none |
| **HTTP tester** (off) | `http_request` — raw GET/POST/PUT/DELETE (mini Postman) | none |
| **RSS reader** (off) | `rss_read` — any RSS/Atom feed (blogs, podcasts) | none |
| **Country facts** (off) | `country_info` — capital, region, income level, population (World Bank open data) | none |
| **Book search** (off) | `book_search` — 20M+ titles (Open Library) | none |
| **Recipes** (off) | `recipe_search`, `recipe_get` — ingredients + steps (TheMealDB) | none |
| **Public holidays** (off) | `holidays` — per country/year, local names (Nager.Date, ~110 countries) | none |
| **Search chat history** | `search_all_chats` — across all your local conversations | none |

### Utilities

| Plugin | Tools |
|---|---|
| **Time & dates** | `now`, `convert_time` (IANA zones & offsets), `date_diff`, `countdown` |
| **Calculator & units** | `calculate` (safe AST evaluator), `unit_convert` (length/mass/volume/data/speed/temperature) |
| **Text utilities** | `text_stats`, `text_case`, `text_lines`, `text_base64`, `text_url`, `text_json` |
| **Random & dice** | `dice`, `coin`, `random_number`, `random_pick`, `random_shuffle` |
| **Passwords** | `password`, `passphrase`, `password_strength`, `pwned_check` (k-anonymity — only a 5-char hash prefix leaves the device) |
| **Colors** | `color_info`, `color_contrast` (WCAG), `color_palette` |
| **QR codes** | `qr_make` — PNG saved to the chat workspace, viewable in the Files sheet |
| **URL shortener** | `shorten_url` (is.gd) |
| **Numbers & numerals** (off) | `number_fact` (numbersapi), `roman_numeral`, `base_convert` (bases 2-36) |
| **Text diff** | `text_diff` — unified diff between two versions |
| **Text analysis** (off) | `text_similarity` (0-100%), `word_frequency` (keywords) |
| **Lorem ipsum** (off) | `lorem_ipsum` — placeholder sentences/paragraphs |

### Money

| Plugin | Tools |
|---|---|
| **Currency** | `currency_convert`, `currency_rates` (live ECB rates) |
| **Crypto prices** (off) | `crypto_price`, `crypto_top` (CoinGecko) |
| **Finance calculators** (off) | `loan_payment`, `compound_interest`, `savings_goal` |
| **Shopping helpers** | `price_compare` (best deal per unit), `tip_split`, `discount_calc` |

### Health & learning

| Plugin | Tools |
|---|---|
| **Health calculators** | `bmi` (with healthy range), `bmr_calories` (Mifflin-St Jeor), `water_intake` |
| **Grades & GPA** (off) | `gpa_calc` (weighted letters), `grade_needed` (score for target grade) |

### Calendars & sky

| Plugin | Tools |
|---|---|
| **Calendars** (Jalali & Hijri) | `date_convert` (Gregorian ↔ Persian ↔ Hijri, all three shown), `calendar_month` (grid), `age_calc` |
| **Sun & moon** (off) | `sun_times` (sunrise/sunset for any place), `moon_phase` (phase + illumination) |
| **World clock** (off) | `world_clock` — current time in several cities at once |
| **Prayer times** (off) | `prayer_times` — Fajr..Isha for any city (Aladhan) |

### Dev & IT (all off by default)

| Plugin | Tools |
|---|---|
| **Regex tester** | `regex_test` (matches + positions), `regex_replace` |
| **UUIDs, hashes, tokens** | `uuid_generate` (v4/v5), `hash_text` (md5/sha1/sha256/sha512), `token_generate` |
| **Subnet calculator** | `subnet_info` — CIDR ranges, masks, broadcast, host counts |
| **IP & network** | `public_ip`, `dns_lookup`, `port_check` (TCP connect test) |

### Integrations & device

| Plugin | Tools | Credentials |
|---|---|---|
| **GitHub** (off) | `gh_whoami`, `gh_list_repos`, `gh_read_file`, `gh_write_file` (commit), `gh_list_issues`, `gh_create_issue`, `gh_create_repo` | personal access token (repo scope) |
| **Gmail** (off) | `gmail_send`, `gmail_send_to_me` | address + App Password |
| **Device & app control** | `open_url`, `copy_to_clipboard`, `notify`, `vibrate`, `set_theme`, `new_chat`, `storage_stats`, `usage_stats` | none |

### Entertainment (off by default)

| Plugin | Tools |
|---|---|
| **Fun & games** | `joke` (JokeAPI), `quote` (ZenQuotes), `trivia` (OpenTDB), `magic_8ball` |
| **Music search** | `music_search` — artist, album + 30s preview link (iTunes) |

Every chat's file tools are sandboxed to `<storage>/workspaces/<chat-id>/` —
path traversal (`..`, absolute paths, symlinks) is rejected, files cap at
1 MB, reads return at most 32 KB to the model. Plugin data (notes, todos,
expenses…) lives in `<storage>/plugin-data/*.json` on this device only.

## Making your own plugin — the Plugin Studio

**Settings → Plugins → "Create your own plugin"** opens the **Plugin
Studio**: build a working plugin with a form — no coding.

1. **Name it** and say what it does (the model reads the description to
   decide when to call it); pick an icon and enable it.
2. **Add tools**. Each tool has a name, a description and parameters
   (name + type: string/number/boolean + required), and one of four
   kinds:
   - **Formula** — compute with your parameters: `weight / (height/100) ** 2`
     (`+ - * / // % **`, sqrt/round/min/max…). Output text uses
     `{{param}}` and `{{result}}` placeholders.
   - **Web API** — call any JSON API: method, URL with `{{param}}`
     placeholders (e.g. `https://api.site.com/x?q={{city}}`), optional POST
     JSON body, a dotted **extract** path (`main.temp`, `list.0.name`), and
     an output template.
   - **Random pick** — random answer from a list you write (fortune
     cookie, coin variants, team assignments).
   - **Text** — a fixed template with `{{param}}` placeholders.
3. **Test this tool** (⚡ on each card): enter sample values, see the real
   output before saving.
4. **Save & install** — the plugin is installed for every chat. *View
   generated code* shows (and copies) the readable Python file the Studio
   wrote; **Delete** removes the plugin.

Editing later: the ✏️ button on your plugin's row reopens the form.
Studio plugins are normal files in `<storage>/plugins/` — you can also
edit them by hand.

### Writing a plugin in Python

Drop a `.py` file into `<app storage>/plugins/` exposing a `PLUGIN`
instance (or use the Studio's code mode). The framework API is
pre-injected — no imports needed:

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
- Persistent plugin data: `_pdata_load(app, name, default)` /
  `_pdata_save(app, name, data)` → `<storage>/plugin-data/<name>.json`
  (see the notes/expenses plugins for the pattern).
- v1.9: the injected API also includes `re`, `json`, `time`, `urllib`,
  `_dt`, `_m`, `_rnd`, `_sec`, `_http_json`, `_http_bytes`, `_pnum` and
  `_safe_eval(expr, env)` — the same helpers the built-in plugins use.

## The "never stop mid-answer" engine (bonus context)

Replies run through `run_completion()`: a `max_tokens` cut triggers an
automatic *continue-mid-sentence* round (up to 4), HTTP 429 waits out the
reset window (live countdown on the bubble, up to 3 waits), and connection
hiccups retry with backoff — the streamed text so far is always preserved.
