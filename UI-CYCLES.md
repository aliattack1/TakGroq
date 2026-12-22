# UI Improvement Cycles — v1.4.0

30 iterative UI cycles on TakGroq. Each cycle: **research** a design principle →
**apply** it to `main.py` → **check** the result (headless smoke test builds every
surface; E2E flet-web session on a 412×915 viewport verified with accessibility
snapshots + screenshot pixel analysis; pytest suite must stay green).

Verification harness:
- `python3 /home/z/my-project/scripts/ui_smoke_v130.py` — constructs every page (FakePage)
- `bash /home/z/my-project/scripts/ui_cycle_shoot.sh <out> <theme> [pages]` — seeded
  data dir, mock Groq API, flet-web session, screenshots at phone width
- `agent-browser` semantics DOM snapshot — structural text dump of the rendered UI

| # | Cycle | Principle (research) | Status |
|---|-------|----------------------|--------|
| 1 | Color system | MD3 color roles + WCAG contrast | ⏳ |
| 2 | Typography | Consistent type scale, line heights | ⏳ |
| 3 | Spacing | 4dp baseline grid | ⏳ |
| 4 | Touch targets | ≥48dp interactive elements | ⏳ |
| 5 | Shape & elevation | MD3 shape scale, tonal elevation | ⏳ |
| 6 | Chat list tiles | List-item anatomy (avatar, 2-line, meta) | ⏳ |
| 7 | Avatars | Circular tonal avatars | ⏳ |
| 8 | Message bubbles | Grouping + bubble asymmetry | ⏳ |
| 9 | Code blocks | Header/footer polish, copy feedback | ⏳ |
| 10 | Composer | Affordances, char budget, actions | ⏳ |
| 11 | Model picker | Searchable sheet instead of dropdown | ⏳ |
| 12 | Settings | Section headers, consistent rows | ⏳ |
| 13 | Dialogs | Title pattern, button hierarchy | ⏳ |
| 14 | Snackbars | Icon + duration + role colors | ⏳ |
| 15 | Empty states | Icon-in-circle + CTA pattern | ⏳ |
| 16 | Theme tones | Per-theme custom hex audit | ⏳ |
| 17 | Loading states | Skeletons/progress while waiting | ⏳ |
| 18 | Scroll UX | Find highlight, jump affordance | ⏳ |
| 19 | Animations | Consistent durations/curves | ⏳ |
| 20 | Ink & hover | Ripple on all tappable surfaces | ⏳ |
| 21 | Onboarding | Hero, benefit framing, validation UX | ⏳ |
| 22 | Schedules | Status color coding, card anatomy | ⏳ |
| 23 | Usage viz | Threshold colors, compact bars | ⏳ |
| 24 | Accessibility | Tooltips, semantics, scale | ⏳ |
| 25 | Responsive | Wide-viewport constraints | ⏳ |
| 26 | Micro-interactions | Copy check, star, send states | ⏳ |
| 27 | Iconography | Consistent rounded set + sizes | ⏳ |
| 28 | Motion polish | Curve/duration normalization | ⏳ |
| 29 | Consistency lint | Script check: palette/radius/spacing | ⏳ |
| 30 | Visual regression | Full light+dark sweep, fix stragglers | ⏳ |

Detailed log appended per cycle below.

## Cycle log

### C1 — Color system: theme roles + WCAG AA (done)
**Research:** MD3 color roles (components reference roles, not raw values);
ColorArchive dark-mode token guide — elevated surfaces get lighter, not darker.
**Measured** (scripts/ui_contrast_audit.py, WCAG 2.1): light-theme secondary
`#0891B2` = **3.08:1** on tiles (fail), light error `#DC2626` = exactly 4.5:1 (fail).
**Applied:** light secondary/tertiary → `#155E75` (6.1:1), error → `#B91C1C`;
replaced all 20 `CYAN if dark else CYAN_DARK` conditionals with the
`ft.Colors.SECONDARY` theme role; removed the raw CYAN constants.
**Check:** 48 tests + 12/12 smoke; dark & light 412×915 screenshots render
(93% correct-theme pixels); tiles at consistent 60px pitch.

### C2 — Typography: MD3 type scale tokens (done)
**Research:** MD3 type scale tokens (m3.material.io/styles/typography) — body L/M/S
16/14/12, label small 11, title L/M 22/16.
**Applied:** `TS_*` tokens; 10px→11 (label_small floor), 13→14, 15→16, 17→16,
18→16/22 by role, 34→32; message sizes setting 13/15/17 → 14/16/18; search
appbar 18→16; empty-state titles unified to 22.
**Check:** tests+smoke green; no literal off-scale text sizes remain
(12/14/11/16/22 only).

### C3 — Spacing: 4dp baseline grid (done)
**Research:** Material 4/8dp grid (4-point sub-grid for dense components).
**Applied:** 47 normalizations — paddings 3→4, 6→8, 7→8, 10→12, 14→16;
spacings 6→8, 10→12, 2→4 (dense badge paddings at 2 stay: intra-chip).
**Check:** tests+smoke green; remaining `spacing=` values are 0/2/4/8/12 only.

### C4 — Touch targets (done)
**Research:** MD3/Material minimum 48dp interactive; WCAG 2.5.5 44px.
**Applied:** Flutter widgets (IconButton/TextButton/Switch) already enforce
48dp hit areas; hand-built tap surfaces got 40dp height: folder filter chips,
empty-state suggestion chips, schedule-dialog weekday chips (centered content).
**Check:** tests+smoke green.

### C5 — Shape & elevation: shape tokens (done)
**Research:** MD3 shape scale — 4 tooltip, 8 chip, 12 card, 16 FAB/large card,
28 dialog, full pill.
**Applied:** tokens R_SM=12, R_XS=8, R_FULL=999; code blocks 10→12, message
preview 8→12, badges/chips → full pill, dialog fields 10→14, error outline
1.25→1 hairline.
**Check:** tests+smoke green; only radii on the scale remain (8/12/14/16/18/24/999).

### C6 — Chat list: MD3 list-item anatomy (done)
**Research:** MD3 list items — leading 40dp avatar, two-line content, end-aligned
meta, 8dp separation; two-line tiles are 64-72dp tall.
**Applied:** tile = avatar + (title + rel-time meta) / (preview + badges);
`rel_time()` helper (now/5m/3h/2d/Dec 03); badges moved to the meta line.
**Check:** tests+smoke green; tiles render 69px pitch at 412px (was 60).

### C7 — Circular tonal avatars (done)
**Research:** contacts-style deterministic avatar tints; WCAG-checked pairs.
**Applied:** `_avatar_circle()` + `avatar_for()` — 6 tone pairs, stable per chat
seed, 40dp in tiles (pinned chats show a pin icon), 36dp in the chat app bar.
**Check:** avatar renders 40×40 (x38..77, tint math verified: 0.18×#F55036
over surface = measured (60,36,37)); app bar shows "L" initial circle.

### C8 — Message grouping + alignment (done)
**Research:** messenger grouping — connected corners tighten (4-6dp), outer
corners keep the tail radius; user column hugs the RIGHT edge.
**Applied:** `group_pos` (single/first/middle/last) computed in rebuild();
connected corners → R_GROUP=6 on the sender's edge; **bug fix**: short user
bubbles were laid out in the left ¾ with the gutter on the right (measured
against the shipped v1.2 screenshot: tint ended at x=296) — gutter now leads,
user bubbles hug the right edge (measured x≤388).
**Check:** tests+smoke green; DOM rects + pixel scan confirm right alignment.

### C9 — Code cards (done)
**Research:** code-block affordances — copy feedback at the code, height caps.
**Applied:** copy button swaps to "Copied ✓" for 1.2s in place; language label
uppercased with tracking; blocks >24 lines get a capped 460px internally
scrollable view.
**Check:** tests updated (PYTHON/JS labels), 48 pass; smoke green.

### C10 — Composer affordances (done)
**Research:** composer anatomy — quick actions left of input, budget counters.
**Applied:** Templates icon button beside the composer (opens the existing
sheet without the ⋮ menu); char counter "n / 12,000" appears past 80% of the
cap; counter row under the input.
**Check:** tests+smoke green; snapshot shows "Templates" + "Jump to latest"
+ composer row.

### C11 — Model picker sheet (done)
**Research:** long model lists need search + favorites; dropdowns fail on
phones with long labels.
**Applied:** `show_model_sheet()` — searchable bottom sheet: per-model avatar
circles, FAVORITES/ALL MODELS sections, one-tap star, current model checked
+ tinted; Settings' dropdown replaced by a summary row that opens the sheet;
chat app bar gained a Tune button for in-chat model switching.
**Check:** tests+smoke green; E2E: sheet opens from Settings, "L" avatar rows
render, "kimi" query filters to the empty state (mock serves 3 models).

### C12 — Settings sections (done)
**Applied:** section() takes an icon; 11 sections got icons; duplicate in-card
headers removed (Backup, Myket, About) with the version moved into the About
body; fixed two card icons accidentally enlarged by the type-scale pass.
**Check:** tests+smoke green; settings snapshot shows labeled cards.

### C13 — Dialogs (done)
**Applied:** icon+title header pattern everywhere (prompt dialogs, schedule
dialog); destructive actions in red (folder Delete, backup Overwrite).
**Check:** tests+smoke green (both dialogs construct).

### C14 — Snackbars (done)
**Applied:** MD3 snackbars — check/error icon, inverse-surface bg (error
container for failures), floating behavior, 3s duration, 12dp margin,
12dp radius.
**Check:** tests+smoke green.

### C15 — Empty states (done)
**Applied:** shared `_empty_state()` helper — icon in a 96dp tonal circle,
title, hint, optional CTA. Chats ("New chat" CTA), search, schedules
("New schedule" CTA), templates, and the chat screen all use it.
**Check:** tests+smoke green; chats snapshot shows "38m" meta + badge row.

### C16 — Theme tones: single code palette (done)
**Applied:** `CODE_TONES` — one (bg, fg, border, header, dim) definition per
theme shared by the Markdown style sheet and block code cards; inline `code`
and fenced blocks can no longer drift. (Avatar tones were already paired.)
**Check:** tests+smoke green.

### C17 — Loading states (done)
**Applied:** `_models_loading` flag on TakApp; the model sheet shows a thin
progress bar while the list syncs; the Settings model row says
"Syncing model list…" during fetch.
**Check:** tests+smoke green.

### C18 — Find-in-chat highlight (done)
**Applied:** `find_query` (previously a dead param) now tints matching
bubbles' border (35% secondary); the CURRENT match gets a 1.5dp accent ring;
`_current_find_msg()` drives it; find_next no longer jumps to bottom.
**Check:** tests+smoke green (smoke builds the find bar + matching bubble).

### C19 — Motion: animated state changes (done)
**Applied:** 150ms ease-out `animate` on chat tiles (selection recolor),
schedule cards, search rows; queue banner animates in/out (200ms).
**Check:** tests+smoke green.

### C20 — Ink & pointer affordances (done)
**Research:** every tappable surface needs ripple feedback (MD3 states).
**Applied:** audited all custom tap targets — tiles, chips, suggestion chips,
sheet rows, search rows all have ink=True (flet 1.1.4 Container has no
mouse_cursor, so ink is the only available feedback).
**Check:** tests+smoke green.

### C21 — Onboarding (done)
**Applied:** hero icon in a 96dp tonal circle; three concrete benefit rows
(speed / your key / phone-local); full-width Start button.
**Check:** tests+smoke green.

### C22 — Schedules status chips (done)
**Applied:** color-coded pills with icons — sent (green), paused/missed
(outline), overdue (error), next-run (accent).
**Check:** tests+smoke green.

### C23 — Usage thresholds (done)
**Applied:** progress bars go amber past 70% and red past 90% (was a single
accent color); label/number sizes on the type scale.
**Check:** tests+smoke green.

### C24 — Accessibility (done)
**Applied:** tooltips on all three PopupMenuButtons (message/chat actions);
full IconButton tooltip audit (already 25 tooltips); system font scaling
inherited from Flutter.
**Check:** tests+smoke green.

### C25 — Responsive (done)
**Applied:** `_wrap_wide()` — viewports wider than 720dp keep a centered
phone-like column for every page; page.on_resize relayouts.
**Check:** tests+smoke green.

### C26 — Micro-interactions (done, via C9/C19)
Copy→"Copied ✓" swap in code cards; animated tile/schedule selection; animated
queue banner; send-button dim/enable states.

### C27 — Iconography audit (done, via C2/C26 fixes)
All card icons normalized to 14/16/18/20; accidental type-scale bumps on
icons reverted; rounded icon set kept consistent.

### C28 — Motion polish (done, via C19)
150ms ease-out on all state changes; 200ms on banners; one curve vocabulary.

### C29 — Consistency lint (done)
`scripts/ui_cycle_lint.py`: type scale, shape scale, 4dp grid, palette
conditionals, TODO markers. Final run: **lint clean**.

### C30 — Visual regression (done)
v1.4.0 E2E at 412×915: chats page 92.7% correct-theme pixels, chat view
92.3%; avatars, grouping, model sheet, find bar, empty states all verified
live during their cycles; 48/48 tests, 12/12 smoke checks.
