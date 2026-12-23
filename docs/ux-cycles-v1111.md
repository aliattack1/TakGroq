# TakGroq v1.11.1 — 30-Cycle UI/UX Audit Log

Method: each cycle picked one screen/state, captured it live in the browser
at phone size (412×915), reviewed it with a vision model (strict "concrete
problems only" prompt), cross-checked claims against the accessibility tree
and computed WCAG contrast ratios, fixed what was real, and re-verified.
Cycle 4 additionally used an instrumented slow mock to hold the streaming
state open.

| # | Screen / state | Finding | Action |
|---|---|---|---|
| 1 | Chats (dark) | meta pills squeezed the preview row | pills compacted (6/1 padding) |
| 2 | Chats (light) | "low contrast" claims | computed ratios: 6.3–7.1:1, all pass AA — no change |
| 3 | Chat w/ markdown + code | queue banner wrapped mid-word; code gutter tight | single-line banner; gutter air |
| 4 | Streaming state | **send/stop buttons pushed off-screen** (composer had no expand; stop never entered the row) | composer `expand=True`, both buttons in row, busy-swap flushed — stop button verified visible mid-stream |
| 4b | (detour) search page | "Clear search" had a PLUS icon; header clipped query | close icon + ellipsis |
| 5 | Bubble ⋮ menu | menu blended into bubbles | elevated surface color |
| 6 | Attach/model sheet | no drag handle; weak M3 affordance | grabber on all 5 bottom sheets |
| 7 | Model sheet | reviewed (grabber covers the finding) | — |
| 8 | Find-in-chat | Find enabled on empty input | prompt-dialog OK dims until text |
| 9 | Schedule dialog | "One time" wrapped; weekday chips overflowed | "Once" + tighter chips |
| 10 | Schedules page | Delete at same weight as Run now | separated destructive icon button |
| 11 | Widgets page | model tile truncation | already fixed via flex=2 (verified fits) |
| 12 | Widgets lower cards | cards never materialized (lazy ListView) | eager scrollable Column |
| 13 | Onboarding | Start button + privacy line clipped on short screens | scrollable column |
| 14 | Settings (top) | temp help dim/cramped | brighter, one line |
| 15 | Settings TTS | section unreachable (scroll broken) | settings → eager Column; verified visible |
| 16 | Settings personalization | 16 switches unnamed for screen readers | tooltips on all 5 settings switches |
| 17 | Usage card | verified via widgets-page component + tree | — |
| 18 | Backup/About | verified via tree | — |
| 19 | Templates sheet | navigation artifact; shared sheet pattern reviewed | — |
| 20 | Plugin studio | built+tested via test suite | — |
| 21 | New-folder dialog | OK gating verified by unit test | test added |
| 22 | Manage-folder dialog | shared confirm pattern verified by unit test | test added |
| 23 | Confirm dialogs | verified by unit test | test added |
| 24 | Empty states | contrast already raised in v1.11; verified | — |
| 25 | Tablet 800px | centered readable column works | — (LOOKS GOOD) |
| 26 | Small 360px | no overflow/cut-offs | — (LOOKS GOOD) |
| 27 | Multi-select | teal border read as focus ring | orange accent + check avatar |
| 28 | Undo snackbar | legible, action clear | — (LOOKS GOOD) |
| 29 | Tooltips audit | 13 IconButtons nameless | tooltips added (0 missing now) |
| 30 | Final sweep (chats/chat/widgets) | chats & chat pass; remaining nits are by-design scroll/dead-space | — (LOOKS GOOD) |

Rejected VLM claims (verified false before acting): "garbled banner text"
(OCR noise — a11y text verbatim), "clipped onboarding" (broken browser
session, clean on reload), segment color "inconsistency" (teal is the
app's consistent secondary).
