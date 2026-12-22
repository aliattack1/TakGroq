# TakGroq — Changelog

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
