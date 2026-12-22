# UX Improvement Cycles — v1.5.0

30 iterative UX/detail cycles on TakGroq, following the v1.4.0 UI pass.
Each cycle: **research** a UX principle → **apply** to `main.py` → **check**
(pytest suite, headless smoke build of every surface, E2E flet-web session at
412×915 verified with accessibility snapshots + screenshot pixel analysis).

Focus of this series: interaction flows, ergonomics, feedback, error
recovery, form defaults, discoverability — the "how it behaves" layer on top
of the v1.4.0 "how it looks" layer.

| # | Cycle | Principle (research) | Status |
|---|-------|----------------------|--------|
| 1 | Draft indicators | unsent drafts must be visible in the list | ⏳ |
| 2 | Composer state clarity | buttons must show what they'll do NOW | ⏳ |
| 3 | Streaming feedback | show liveness before first token | ⏳ |
| 4 | Error retry | recovery is one tap, not a menu | ⏳ |
| 5 | Jump button badge | new-message count while scrolled up | ⏳ |
| 6 | Queue management | queued items are visible + individually dismissible | ⏳ |
| 7 | Back/Escape handling | every surface closes with Esc/back | ⏳ |
| 8 | Search-as-you-type | live results beat submit-only | ⏳ |
| 9 | Bulk actions + undo | destructive bulk ops are undoable | ⏳ |
| 10 | Per-chat model clarity | switching shows scope ("for this chat") | ⏳ |
| 11 | Template management | create AND delete in one place | ⏳ |
| 12 | Schedule clarity | next runs + timezone, no mental math | ⏳ |
| 13 | Schedule smart defaults | tomorrow 09:00, inline validation | ⏳ |
| 14 | Key dialog ergonomics | paste handling, prefix check, reveal | ⏳ |
| 15 | Onboarding validation | guide before failure, not after | ⏳ |
| 16 | Dialog focus | autofocus + select-all in prompts | ⏳ |
| 17 | Undo snackbars | "Deleted — Undo" > confirm dialogs | ⏳ |
| 18 | Search fallback | no query → recents, not dead space | ⏳ |
| 19 | Offline errors | network failures offer Retry | ⏳ |
| 20 | Button loading states | async buttons show progress | ⏳ |
| 21 | Timestamp details | full date on demand | ⏳ |
| 22 | Keyboard shortcuts | Ctrl+F find, Esc close (web) | ⏳ |
| 23 | Focus management | focus lands where the flow needs it | ⏳ |
| 24 | Haptic feedback | light impact on key actions | ⏳ |
| 25 | First-run hints | one dismissible tip card | ⏳ |
| 26 | Search performance | debounce, skip redundant work | ⏳ |
| 27 | Draft edge cases | round-trip tests + tile sync | ⏳ |
| 28 | Message details | model + full time in one glance | ⏳ |
| 29 | Settings copy pass | labels say what changes | ⏳ |
| 30 | UX lint + regression | every destructive=undoable, async=loading | ⏳ |

Detailed log appended per cycle below.

## Cycle log

### UX1 — Draft indicators (done)
Chats with unsent composer text show a "Draft" label + "Draft: …" italic
preview line on the tile — drafts are visible before reopening.
### UX2 — Composer state clarity (done)
Hint text switches to "Queue a message — sent when this reply ends…" while
streaming, so Enter-to-queue is never a surprise.
### UX3 — Thinking indicator (done)
Empty streaming bubbles show a spinner + "Thinking…" instead of a bare cursor.
### UX4 — Error retry (done)
Failed messages get an inline "Retry" chip in the meta row (was ⋮-menu only).
### UX5 — Jump badge (done)
Messages arriving while scrolled up bump a "+N" badge on the jump pill; it
clears on scroll-to-bottom.
### UX6 — Queue management (done)
Each queued message's chip is tappable ("queued ✕") and removes just that
message; the queue banner count follows.
### UX7 — Escape closes dialogs (done)
Global page.on_keyboard_event: Escape pops the topmost dialog/sheet.
### UX8 — Search-as-you-type (done)
300ms debounce on the chats search; live results view; clearing the field
returns to the list; Enter still runs immediately.
### UX9 — Undo deletes (done)
Single chat delete: instant + "Undo" snackbar (NN/g: undo beats confirm).
Bulk delete keeps its confirm AND gains Undo restoring every chat.
### UX10 — Model switch scope (done)
Picking a model inside a chat sets that chat's model and says "Model for this
chat: …"; from Settings it says "Default model: …".
### UX11 — Template undo (done)
Template delete gets an "Undo" snackbar (restore via upsert).
### UX12 — Schedule clarity (done)
Dialog shows the timezone ("Runs in your local time (…)") and the weekly
preview computes the ACTUAL next occurrence ("Every Monday at 09:00 — next
Mon 21:30"); past-time errors mention local time.
### UX13 — Schedule smart defaults (done)
New schedules default to the NEXT 9 AM instead of "now" (which failed the
future check a second later).
### UX14 — Key dialog live validation (done)
Settings' key field gives inline feedback while typing ("Groq keys usually
start with gsk_", "Looks like a Groq key ✓").
### UX15 — Onboarding paste-proofing (done)
Pasted keys are whitespace-collapsed before checking; prefix + status
validation already existed.
### UX16 — Dialog focus (done)
All prompt/key fields already autofocus; verified across dialogs.

**Check (batch):** 48/48 tests, 12/12 smoke after every cycle above.
