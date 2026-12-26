## v1.12.3 — TTS actually works now

- **Fixed the TTS failure itself** — the app was sending the open-source
  Orpheus 3B voice names (tara, leah, dan…) to Groq's HOSTED
  orpheus-v1-english, which only accepts autumn, diana, hannah, austin,
  daniel and troy. So even after accepting the one-time license in the
  Groq console, speech kept failing. Voices are now correct per model,
  and stale saved voices migrate on load (dan → daniel, others → autumn).
- **Model picker in Settings → Voice** — Orpheus English and Orpheus
  Arabic (Saudi, voices fahad/sultan/lulwa/noura); the voice list follows
  the chosen model so an invalid pair can't be built.
- **The license dialog deep-links the exact model** — it now opens
  console.groq.com/playground?model=<the TTS model> instead of the bare
  playground, so the one-time agreement is one tap away.
- **Leaner request** — `speed` is only sent when it isn't the API
  default; the mock API now mirrors Groq's model/voice validation and
  the org-terms 403 so this path stays covered by tests.

170 tests green (7 new TTS tests), i18n / msgpack / cycle checks green.
## v1.12.2 — bug fixes from the field

- **Fixed the language-switch crash** — switching English/فارسی with a chat
  open raised "'TakApp' object has no attribute 'streaming'"; the guard now
  reads the chat screen's own flag. Regression-tested.
- **Fixed the unread-jump badge crash** — ft.Badge has no `size` kwarg in
  flet 1.1.4; the size moved onto the label text. Regression-tested.
- **TTS/API errors now speak Persian** — all nine Groq client messages
  (bad key, 403, model gone, rate limit, server error, empty list,
  nothing-to-speak, stopped, generic HTTP) go through the translation
  funnel, including the TTS license-acceptance guidance.
- **Removed the in-app widgets dashboard** — home-screen widgets are the
  whole story now: their engine, payload and quick-prompt send stay, the
  app-bar entry and the dashboard page are gone; widget taps open the app
  (the schedules widget still routes to its page).
- **Dialogs fit the screen again** — the plugin permission, workspace file
  preview, tool test, generated-code and studio-error dialogs had fixed
  widths up to 420px; they now cap to the viewport, and long monospace
  tool-argument previews are line-capped instead of overflowing.

163 tests green (2 new regressions), i18n completeness and msgpack checks
green, in-app widgets page removed from all three checkers.
## v1.12.1 — Persian polish (۳۰ round UI/UX QA)

Thirty QA cycles over the Persian UI, each finding fixed and verified:
- English replies inside a Persian chat now render left-aligned with a
  trailing-direction anchor (plain text path); markdown replies keep RTL
  framing — a flet engine limit, documented.
- All interactive texts translated: 54 toasts/dialogs/confirmations
  (delete/clear/schedule/import/export), undo labels, "Installed …".
- All 54 plugin names + descriptions translated (display only — model
  schemas stay English); settings rows now read e.g. «تحلیل متن · ۲ ابزار».
- Empty states covered end-to-end: schedules, templates, messages,
  draft previews — plus a new empty-store pass in the i18n checker.
- Schedule dialog: «زمان‌بندی پیام» title, local-time hint, action
  button, scheduled-toast; segments verified RTL (یکبار on the right).
- Tip banner rewritten as two clean lines (no bidi wrap at "·").
- "edited"/"queued" bubble labels translated.
- Persian-digit + Jalali audits (۱۴۰۵/۰۱/۰۱، «۵ دقیقه پیش») and a new
  automated cycle-audit script; 161 tests + completeness check green.

## v1.12.0 — full Persian UI (فارسی) + first-run language picker

Persian release for Myket: the app now opens with a language picker
(English / فارسی) before onboarding, and the ENTIRE interface is
translated — researched common terms from Telegram-fa / Material-fa /
Persian AI apps (گفت‌وگوی جدید، جست‌وجو، پیام سیستم، بازتولید، قالب،
زمان‌بندی…). Persian mode is fully right-to-left (mirrored navigation,
bubbles, app bar), uses the Vazirmatn font, Persian numerals (۱۲۳) and
Jalali dates (۲ دی ۱۴۰۵). Settings → زبان switches languages live.
Backed by a new i18n completeness check in CI: every screen is walked
and asserted to contain zero English leftovers in fa mode (plus 7 new
language tests, 161 total).

# TakGroq — Changelog

## v1.11.1 — 30-cycle UI/UX audit + Myket first-publish prep

First release prepared for the Myket store (com.takgroq.takgroq): versions
aligned everywhere (APK versionName now really is 1.11.1 — pyproject was
still 1.3.0), Persian/English store listing, privacy policy, publish
checklist, and a full E2E re-verification (boot → key → chat → streamed
reply → stop button; 154 tests + serialization + 33/33 template checks).

A screen-by-screen review loop (30 cycles: every page, dialog, sheet and
state reviewed visually with an AI vision model, verified against the
accessibility tree, fixed, re-verified). The headline find explains the
"some buttons don't work" reports:

### Critical
- **Send/Stop buttons were off-screen.** The chat composer had no
  `expand`, so it filled the full row width and pushed the buttons past
  the viewport edge — the send button was invisible and the stop button
  (built as `stop_btn if streaming else send_btn`, chosen once at build
  time) could never appear mid-reply. The composer now expands; both
  buttons live in the row and swap via `.visible` with an immediate
  update flush. Verified live: the red stop button is visible during
  streaming, the queue hint ("Queue a message — sent when this reply
  ends") shows, and the "Thinking…" affordance was confirmed working.

### Layout
- Bounded pages (settings, schedules, widgets, studio) render eagerly
  (scrollable Column) instead of lazy ListViews — below-fold sections no
  longer fail to materialize, and settings now scrolls reliably.
- Onboarding is scrollable (Start button + privacy line clipped on
  short screens/large font scales before).

### Affordances & a11y
- Every bottom sheet has an M3 grabber handle.
- Every IconButton carries a tooltip (13 were nameless — screen readers
  announced unnamed buttons).
- Prompt dialogs (Find, Rename, New folder…) dim their OK action until
  the field has text.
- Multi-select: selected tiles now use the orange accent + a check on
  the avatar (was a thin teal border that read as a focus ring).
- Message-bubble popup menus sit on an elevated surface.
- Search page: "Clear search" uses a close icon (was a plus), the
  header shows the full query with ellipsis.

### Copy & polish
- Queue banner single line ("2 queued — sent when this reply ends").
- Chat tiles' meta pills compacted; temperature help shortened to one
  line; "One time" segment → "Once"; weekday chips fit one row.
- Empty states' icon circles and hints at higher contrast.

### Verified
154 tests (new: dialog OK-gating, confirm actions, composer-row
regression guards, timedelta alias guard), all screens msgpack-safe,
33/33 template render checks, and a final visual sweep — chats, chat,
widgets all pass.

## v1.11.0 — Real Android home-screen widgets + a round of bug fixes
## v1.11.0 — Real Android home-screen widgets + a round of bug fixes

### Native home-screen widgets
The widgets are now **real launcher widgets**, not an in-app page: the
build uses a fork of flet's Android template (`android-template/`)
carrying five AppWidgetProviders (Kotlin), their RemoteViews layouts and
manifest receivers. The Python app writes a state snapshot
(`<data>/widgets.json`) on every change (stream end, queue/schedule ops,
lifecycle pause) and the widgets render it; they refresh on the 30-minute
system tick, on app open/resume, and instantly on tap. Tapping a widget
opens the app at the matching page via a `<data>/widget-nav.json` bridge
(MainActivity writes it, Python consumes it on start/resume).

- **Status** — All good / Needs attention + model, chats, plugins,
  waiting, next run, limits freshness
- **Queued messages** — count + busiest chat preview
- **Scheduled messages** — next fire, countdown, chat
- **Usage & limits** — requests + tokens with a progress bar
- **Quick prompt** — tap opens the app's quick prompt with the composer
  focused (the target chat is picked in-app; Android widgets cannot host
  text input). If that chat is mid-reply, the message queues.
- Note: Android removed third-party lock-screen widgets in 5.0 — these
  are home-screen widgets (what launchers offer today).

### Bug fixes
- **Scheduled messages**: opening the date picker crashed
  (`_datetime.timedelta` → `timedelta` alias) — the Material date and
  time pickers now open and save correctly.
- **TTS license error**: Groq gates TTS models behind a one-time license
  agreement; a 403 now opens an actionable dialog ("Open Groq console")
  instead of a cryptic toast, the dead `playai-tts` fallback (shut down
  Dec 31 2025) is gone, and the settings note explains the real model
  situation (Canopy Labs Orpheus).
- **Five dead buttons**: flet 1.1's `focus()` is async — the appbar
  search button, composer re-focus, find-in-chat and quick-prompt focus
  did nothing; all now schedule the coroutine.
- **AI open-url tool**: flet 1.1 has no `Page.launch_url` — the Device
  plugin's tool always failed; it now hops onto the app loop and uses
  the UrlLauncher.
- **Chat app bar**: long titles ran underneath the action icons (the
  title row wasn't width-constrained); now ellipsized, and the model
  subtitle too.

### UI/UX polish
- Status tiles: model name gets 2/3 width (no more "llama-3…"), labels
  brighter, "None" instead of a bare dash.
- Native-widget banner: short scannable copy instead of a dense
  paragraph.
- Empty states (chats/schedules/templates): icon circle + hint text at
  higher contrast.

Verification: 149 tests (6 new bridge groups), all screens msgpack-safe,
33/33 template-render checks, full browser E2E (schedule create via the
fixed pickers → run now → delete, quick-prompt send, live search, widget
state file updating in real time) plus a VLM visual review pass.

## v1.10.0 — Widgets dashboard: the whole app at a glance
## v1.10.0 — Widgets dashboard: the whole app at a glance

A new **Widgets** page (dashboard icon in the chat list app bar) with five
polished cards:

- **Status** — "All good / Needs attention" banner plus tiles for the
  model, chat count, plugins on, waiting messages, next scheduled run
  and how fresh the rate-limit data is.
- **Queued messages** — every chat with waiting messages: preview, count,
  tap to open, and a confirmed "Clear all".
- **Scheduled messages** — the next three upcoming fires with countdowns
  and Once/Daily/Weekly chips; tap to manage.
- **Usage & limits** — live requests/tokens progress bars for the current
  rate-limit window (used vs. limit, reset countdown) from Groq's
  response headers.
- **Quick prompt** — pick a chat (persisted as the widget's setting),
  type, send: the message runs headlessly — no need to open the chat —
  and lands in the queue automatically if that chat is mid-reply.
  Feedback shows whether it sent or queued.

Engine behind it: `widget_queue_stats / _schedule_stats / _limits_stats /
_status_stats` accessors, `widget_send_prompt` (send-or-queue with the
12k-char cap enforced in the engine, busy-chats guard, open-chat repaint)
and `widget_clear_all_queues`; `prefs.widget_target_chat` persists the
quick-prompt target.

Verification: 9 new test groups (143 total), 8/8 widget smoke checks, all
screens msgpack-safe, and a browser E2E — with seeded queue/schedule/
usage data every card rendered live values and a quick prompt sent
through the mock API landed its reply in the target chat.

## v1.9.0 — Plugin Studio: build your own plugins in the app
## v1.9.0 — Plugin Studio: build your own plugins in the app

**Settings → Plugins → "Create your own plugin"** — a full visual editor:

- **Form mode (no code)**: name/description/icon, then add tools with
  parameters (string/number/boolean, required flags) in four kinds —
  **Formula** (safe arithmetic on your params), **Web API** (GET/POST +
  JSON path extraction), **Random pick** (choice lists) and **Text**
  (templates with `{{param}}` placeholders).
- **⚡ Test this tool** per tool card: sample values → real output before
  installing.
- **Save & install** compiles the form to a readable `.py` in
  `<storage>/plugins/`, reloads it live, and enables it — the model can
  call it in the next reply. Rename and delete are handled cleanly
  (old files removed, registrations dropped).
- **View generated code** / **code mode**: hand-written or hand-edited
  plugins open directly in a Python editor with Validate + Save; the
  injected API grew to include `re`, `json`, `time`, `urllib`, `_dt`,
  `_m`, `_rnd`, `_sec`, `_http_json`, `_pnum`, `_safe_eval`.
- Studio-built plugins reopen in the form later (the definition rides
  along as `STUDIO_DEF` inside the generated file); a ✏️ edit button
  appears on every user plugin row in Settings.
- Formulas coerce all parameters numerically, so string-typed params
  still compute; JSON POST bodies keep valid quoting.

Verification: 12 new test groups (134 total), 10/10 studio smoke checks,
all screens msgpack-safe, and a full browser E2E — a plugin built
entirely through the form ("Tip helper") was installed and the model
called `tip_helper__double → 21 doubled is 42`.

## v1.8.0 — 30 more plugins: 55 total across broad usage categories
## v1.8.0 — 30 more plugins: 55 total across broad usage categories

Organized by category; tools appear to the model automatically, gated by
the same permission system and Settings → Plugins toggles as before.

### Files & personal data
- **Events countdown** — saved events with live days-remaining.
- **Habit tracker** — daily check-ins with streak counting.
- **Expenses & budget** — log expenses, monthly category totals, budget
  with over-spend flag.
- **Subscriptions** (off) — recurring costs with monthly-equivalent total.
- **Flashcards** (off) — quizzes return questions only; answers are graded
  against the stored card.
- **Read-later bookmarks** (off).

### Knowledge & web
- **Country facts** (off) — capital, region, income level, population via
  World Bank open data (restcountries v3.1 was deprecated mid-release;
  migrated).
- **Book search** (off) — Open Library. **Recipes** (off) — TheMealDB.
- **Public holidays** (off) — Nager.Date. **RSS reader** (off) — any feed.
- **Search chat history** — across every past conversation, fully local.

### Utilities, money, health, learning
- **Numbers & numerals** (off) — number facts, Roman numerals, base 2-36.
- **Text diff** — unified diffs. **Text analysis** (off) — similarity,
  keyword frequency.
- **Finance calculators** (off) — loans, compound interest, savings goals.
- **Shopping helpers** — unit-price comparison, tip split, discounts.
- **Health calculators** — BMI, calorie needs (Mifflin-St Jeor), water.
- **Grades & GPA** (off) — weighted GPA, grade-needed-on-final.
- **Passwords** gained `pwned_check` (HaveIBeenPwned k-anonymity: only a
  5-character SHA-1 prefix leaves the device).

### Calendars & sky
- **Calendars** — Gregorian ↔ Jalali (Persian) ↔ Hijri (approximate) date
  conversion, month grids, age calculator. 84-year roundtrip-tested.
- **Sun & moon** (off) — sunrise/sunset for any place, moon phase.
- **World clock** (off) — several cities at once. **Prayer times** (off).

### Dev & IT (all off)
- **Regex tester**, **UUIDs/hashes/tokens**, **Subnet calculator**
  (IPv4 CIDR), **IP & network** (public IP, DNS, port checks).

### Entertainment (off)
- **Fun & games** — jokes, quotes, trivia, magic 8-ball.
- **Music search** — iTunes with 30s previews.

### Notes
- Default-on set stays lean: 27 plugins / 80 tools ≈ 26 KB; everything
  else is one tap away in Settings → Plugins.
- 26 new test groups (122 total), all screens still msgpack-safe; 15/15
  live service checks pass in the sandbox.

## v1.7.0 — 20 new plugins (25 total)
## v1.7.0 — 20 new plugins (25 total)

Every tool below is available to the model as a function call, with the
same permission gate, tool cards and Settings → Plugins toggles as v1.6.

### Files & personal data
- **Notes** — persistent notes shared across every chat (add/list/search/delete).
- **To-do list** — add, finish, reopen, clear; shared across chats.
- **Reminders** — "remind me at 18:30" becomes a scheduled message in this
  chat, powered by the app's existing scheduler (catch-up on launch).

### Knowledge & web
- **Weather** (wttr.in), **Wikipedia** (search + summaries, REST with
  action-API fallback), **Dictionary** (definitions/phonetics/synonyms),
  **Translate** (~30 languages), **News** (Google News RSS, off by default),
  **Maps & places** (OpenStreetMap geocoding, off by default),
  **HTTP tester** (raw requests — GET safe, others need confirmation, off
  by default).

### Utilities
- **Time & dates** (now, timezone conversion, date_diff, countdown),
  **Calculator & units** (safe AST evaluator + unit conversions),
  **Text utilities** (stats/case/lines/base64/URL/JSON), **Random & dice**,
  **Passwords** (generator/passphrase/strength), **Colors**
  (convert/WCAG contrast/palettes), **QR codes** (PNG in the workspace,
  rendered by the Files sheet), **URL shortener** (is.gd).

### Money
- **Currency** (live ECB rates), **Crypto prices** (CoinGecko, off by
  default).

### Framework polish
- Device plugin grew `storage_stats` and `usage_stats`.
- `_http_json` politely retries once on 429/503; Wikipedia 403/429 falls
  back to the action API with honest error messages.
- Files sheet previews PNG/JPG images (QR codes render inline).
- 14 new unit-test groups (96 total), all screens still msgpack-safe.

## v1.6.0 — Tools & plugins: the agent upgrade
## v1.6.0 — Tools & plugins: the agent upgrade

### Never stop mid-answer (finish engine)
- Replies cut off by `max_tokens` now **continue automatically** — the model
  picks up mid-sentence (up to 4 rounds) into the same bubble.
- **Rate limits wait themselves out**: on HTTP 429 the app shows a live
  countdown ("the reply resumes in 12s…"), waits for the reset window, and
  resumes — the streamed text so far is kept (up to 3 waits per reply).
- Connection hiccups retry with backoff instead of failing the reply.

### Plugin framework
- Structured tool system: `Tool` / `ToolParam` / `ToolResult` / `Plugin` /
  `PluginManager` with an OpenAI function-calling manifest, argument
  validation, worker-thread execution, and a permission gate for dangerous
  tools (Deny / Allow once / Always in this chat).
- Plugin settings in **Settings → Plugins**: per-plugin switches, masked
  credential fields, and a Test connection button.
- User plugins: drop a `.py` file exposing `PLUGIN` into `<storage>/plugins/`.
  Framework classes are pre-injected — see PLUGINS.md.

### Built-in plugins
- **Workspace files**: every chat gets a private on-device folder;
  read/write/list/delete with sandboxed paths (no `..`, no absolute paths,
  1 MB / 32 KB caps). Slash commands: `/ls /read /write /rm /tools /help`,
  plus a 📂 Files sheet in each chat.
- **Web fetch**: the model can read public pages/APIs (tags stripped, capped).
- **GitHub**: whoami, list repos, read files, **commit/push files**,
  issues (list/create), create repo — via your PAT.
- **Gmail**: send mail through your account (address + App Password).
- **Device & app control**: open URL, clipboard, in-app banner, vibrate,
  switch theme, start a new chat.

### Tool cards
- Replies that used tools show compact cards ("`workspace__write_file →
  Successfully wrote "hello.txt"`") right on the bubble; the full history
  (calls + results) is re-sent to the model on later turns.

## v1.5.0 — UX & details pass (30 improvement cycles)
## v1.5.0 — UX & details pass (30 improvement cycles)

Interaction polish driven by UX research (NN/g undo-over-confirm, live search,
smart defaults), logged cycle-by-cycle in UX-CYCLES.md.

- **Messaging**: drafts show on chat tiles ("Draft: …"); empty replies say
  "Thinking…" with a spinner; failed messages get an inline Retry chip;
  the jump pill badges "+N" new messages while you're scrolled up; queued
  messages are individually dismissable (tap the "queued ✕" chip).
- **Deletion is undoable**: single-chat delete (menu AND swipe) and bulk
  delete offer Undo snackbars instead of confirm dialogs; template delete too.
- **Search**: results update as you type (300ms debounce), Enter still runs
  instantly, clearing returns to the list, "No matches" offers Clear search.
- **Clarity**: model switching states its scope ("Model for this chat: …"
  vs "Default model: …"); schedule dialog shows the timezone and the real
  next occurrence for weekly picks; new schedules default to the next 9 AM.
- **Forms**: Settings' key field validates live while typing; onboarding
  collapses pasted whitespace and disables Start while checking.
- **Ergonomics**: Esc closes dialogs, Ctrl+F opens find-in-chat; the composer
  regains focus after inserting a template; light haptics on key actions
  (Android); a one-time dismissible tip card on the chats list.
- **Details**: tap a timestamp for the full date; temperature setting
  explains what the number means.

## v1.4.0 — UI refresh (30 improvement cycles)
## v1.4.0 — UI refresh (30 improvement cycles)

A dedicated design pass over every screen, driven by Material 3 and WCAG
research and verified after each step (UI-CYCLES.md logs all 30 cycles).

- **Design tokens**: MD3 type scale, shape scale, 4dp grid, theme roles.
  Light-theme contrast fixed to WCAG AA (secondary 3.08→6.1:1, error ≥4.5:1).
- **Chat list**: MD3 two-line tiles with circular tonal avatars, relative
  time meta, badge row, animated selection.
- **Chat**: message grouping with connected corners; short user bubbles now
  hug the RIGHT edge (was stuck at the 75% mark since v1.2); find-in-chat
  highlights matches (current match in accent); code cards get copy
  feedback, uppercase language chips and a height cap on huge blocks;
  composer gains a Templates quick action and a near-cap char counter.
- **Model picker**: searchable bottom sheet with per-model avatars,
  favorites, current-model check — plus a Tune button in the chat app bar.
- **Settings**: icon'd sections, deduplicated cards, model summary row,
  usage bars with amber/red thresholds, "Syncing model list…" states.
- **Components**: MD3 snackbars (icon + inverse surface), unified empty
  states with tonal circles and CTAs, consistent dialogs (icon titles,
  red destructive actions), 40dp+ touch targets on custom chips.
- **Onboarding**: hero circle, three concrete benefit rows, full-width CTA.
- **Schedules**: color-coded status chips.
- **Wide screens**: centered 720dp column instead of stretched lines.

## v1.3.0 — full roadmap release
## v1.2.0 — scheduled messages
## v1.1.0 — persistent queue + usage
## v1.0.x — initial releases
