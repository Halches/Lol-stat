# Approved graphite redesign — production EXE

> Execute with parallel ownership for independent UI modules, then one integration/review/release gate.

**Goal:** Release the approved redesign in the real Windows application without replacing its live functionality with prototype mocks.

**Spec:** Nikita approved the redesign on 29.11.2026, requested main transfer, a restore point and functional preservation. Approved references remain in `C:/Users/Nikita/.codex/worktrees/obsidian-design/LolHelper/design/obsidian/`: `prototype/AGENTS.md`, `prototype/src/graphite-theme.css`, `comparison/graphite-*.png` and the original-draft comparison. Background #0c0d11, divider #2d343b, graphite/steel; tall original draft cards and 354px sidebar.

**Architecture:** Keep current Qt/Companion/LCU, imports, assistant, live overlays, updates and automation. Port palette, journal chrome and page presentation into `beta/desktop/`, retaining existing handlers and API IDs. Add native journal summary/filter/champion presentation only on real loaded profile data. Do not ship Electron or replace live features with samples.

**Base:** origin/main d4586f21e054089739e625527b11d45d0cba0755, source v3.0.9. Installed EXE verified v3.0.8.

## Restore point (completed before editing production)

`C:/Users/Nikita/Documents/LoLHelper-Restore/2026-11-29-v3.0.8-before-redesign`

19 files + Qt application registry settings, manifest/SHA256 verification and restore script. EXE SHA256 C8F2A89518FD3B7EEA62F7022ECE0274D6372D9EA7B5E012043AB36CB76919BD. Private backups stay outside Git/public artifacts.

## Ownership and interfaces

1. Palette owner: `palette.py`, `theme.py`, painter colors in `draft.py`, `dashboard_charts.py`, `artwork.py`, `navigation.py` and overlay appearance modules. Export BG/PANEL/RAISED/ACTIVE/HOVER/LINE/LINE_STRONG/FG/MUTED/ACCENT/GOOD/BAD. Change appearance only, no visibility/session/export logic.
2. Home owner: `home.py` + `tests/test_journal_home.py`. Preserve all current class constructors, fields/callbacks and match IDs. Add summary period control `Dashboard.summary_period`, `Dashboard.summary_model()`; period values `recent`/`all`, valid-null statistics and latest-20 sparklines. Add full-history-only `MatchList.filter_champion`, `.filter_result`, `.filter_queue`; `.filter_state()` describes values, counts, loaded/incomplete status; `.set_champion_filter(key)` supports champion navigation. Filtering must not discard backend rows, pagination, additional-history loading or review actions.
3. Root: window integration (`qt.py`), native `journal_pages.py`, automation models/API docs, asset packaging, version/release, tests and delivery. Root owns home-file palette edits if any; palette owner must not edit `home.py`.

## Required preservation

- Keep `poll`, `paint_snapshot`, `set_home_active`, `set_draft_active`, import/generation/account checks and shared build-panel reparenting.
- Builds, all variants/loadouts/source links, voice/phrase channels, settings and verified updates remain reachable.
- New primary navigation can be horizontal; ancillary functions remain accessible in the sidebar. Existing menu IDs persist.
- Original Solo/Flex season/weekly figures and all chart calculations remain. Do not remove production information omitted by the prototype.
- All newly visible controls receive stable API IDs; new summary/filter/champion data are readable. Test successful interactions and invalid/hidden-state rejection.
- Real overlays retain live data and position/detection logic; the old laboratory remains explicitly separate.
- `--smoke` is not no-network mode. Use disposable Qt fixtures for visual/API tests and isolate packaged checks.

## Validation/release checklist

- [x] Read production AGENTS/API/workflow and verify packaged entry point `beta/desktop/qt.py`, spec `beta/desktop/qt.spec`.
- [x] Create and hash-verify restore point for installed v3.0.8.
- [x] Baseline: 161 tests pass with workflow PYTHONPATH=beta.
- [x] Implement approved visuals/native journal additions while preserving handlers/API.
- [x] Full regression suite: 178 tests pass. Inspect 1570×940, 1160×770 and 670×770 pages, both draft panels and dialogs.
- [x] Independent functional/release review; resolve important findings.
- [x] Build production spec; packaged CLI schema and 31 tests against embedded automation pass; five voices and journal/rank/role resources present. Clean-runner EXE startup remains the main workflow gate.
- [x] Prepare v3.0.10 and release notes.
- [x] Merge through reviewed PR #15 to main (77ad0bb); PR and main Windows workflows pass tests, build and packaged smoke.
- [x] Publish v3.0.10; download EXE + SHA256SUMS and verify checksum/version; install through the existing native updater with successful startup acknowledgment. Old snapshot retained.

## Ledger

- Initial baseline invocation missed workflow PYTHONPATH and one child-process test could not import `desktop`; rerun with the workflow environment, not a code fix.
- The prototype's live draft/import/assistant/overlays were absent. Porting its shell wholesale is rejected by the user's functional-preservation condition.
- Final QA: 54 captures / 30 scenarios, exact requested sizes, no horizontal overflow or missing keyboard controls. Fixed a ranked-profile first-resize minimum-height issue using a scrollable sidebar with semantic `profile_scroll`; fixed offscreen focused-control visibility. Both regression tests were observed failing before the fixes and passing afterwards.
- Original charts retain season range, divisions/date ticks/emblems, month coverage, calendar selection and keyboard rules. Core session/import/draft/voice/live logic and update settings remain in place. Minor pre-existing narrow draft support-heading clipping and font-fallback-sensitive external arrows do not block actions.
- Final independent review found no functional blocker. Actual live-client champion-select/import/gameplay cannot be exercised without a running LoL session; release validation uses existing isolation, lock/state and API regressions plus clean-runner EXE startup.
- Published release: https://github.com/Halches/Lol-stat/releases/tag/v3.0.10. EXE SHA256 `82802fd13fc165ddadefe7f70a3d2e664c409a8950e3fee5167c164a7fd786b8` matches SHA256SUMS and GitHub's asset digest. Published EXE embedded automation passes all 31 checks, resources/version and executable CLI schema verified.
- Installed `C:/Users/Nikita/Desktop/LoLHelper.exe` matches the release hash. Native updater transaction is complete, startup acknowledged, no error. Its running API reports v3.0.10 and the exact installed path; all eight pages, preserved/new controls and current-profile model consistency checked. Main view left on Overview.
