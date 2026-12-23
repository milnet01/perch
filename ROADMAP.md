<!-- ants-roadmap-format: 1 -->
<!-- Generated from the Ants Terminal roadmap store. Edit it with roadmap_log; hand edits are discarded by the next write. -->
<!-- ants-roadmap-id-high-water: PERC=256 -->

# Perch — Roadmap

Live and planned work. The milestone history (phases 0–4, M1…M9), the
known-risks list and the Phase 2 / 2.5 research logs stay in
[`docs/11-roadmap.md`](docs/11-roadmap.md), which remains the source of truth
for milestone ordering and for the ground rules cited below.

None of the items here is a hard commitment — scope and ordering may change,
and community backends land whenever a contributor picks them up.

- **Status markers:** 📋 planned · 🚧 in progress · ✅ done · 💭 considered
- **Effort tags:** S small · M medium · L large · XL spans multiple releases

---

## Full review fixes — 2026-11-30

Every valid finding from the 2026-11-30 full-codebase review, filed once. These come before all other roadmap work. Review records are kept locally in docs/reviews/ (gitignored).

Fix order. One batch per session, in this order; each fix is proven red then green, and its docs change with it. No push until batch 18. Packaging security waits for batch 15 because nothing is released before batch 18.

1. Gate and test safety (first, so later batches can test safely): PERC-0167, PERC-0195, PERC-0196, PERC-0200, PERC-0203.
2. Config file safety: PERC-0146, PERC-0147, PERC-0148, PERC-0149, PERC-0150, PERC-0151, PERC-0152, PERC-0157, PERC-0116.
3. Core state and the apply pass: PERC-0128, PERC-0129, PERC-0130, PERC-0131, PERC-0132, PERC-0133, PERC-0134, PERC-0153, PERC-0155.
4. Core matching and rules: PERC-0135, PERC-0136, PERC-0137, PERC-0138, PERC-0154, PERC-0156, PERC-0158, PERC-0159, PERC-0160, PERC-0161, PERC-0162, PERC-0163.
5. KWin backend and its security: PERC-0186, PERC-0190, PERC-0191, PERC-0192, PERC-0193, PERC-0194, PERC-0230, PERC-0232, and the KDE_SESSION_VERSION code side of PERC-0051.
6. Hotkeys end to end: PERC-0187, PERC-0188, PERC-0189, PERC-0210, PERC-0233, PERC-0218, then PERC-0115.
7. App shell and tray: PERC-0219, PERC-0126, PERC-0220, PERC-0221, PERC-0222, PERC-0223, PERC-0224, PERC-0143, PERC-0231, PERC-0234, PERC-0127.
8. X11 backend: PERC-0205, PERC-0206, PERC-0207, PERC-0208, PERC-0209, PERC-0211, PERC-0225, PERC-0227, PERC-0074.
9. X11 window-manager workarounds: PERC-0228.
10. GNOME, Hyprland and Sway: PERC-0212, PERC-0213, PERC-0214, PERC-0215, PERC-0216, PERC-0217, PERC-0226, PERC-0045, PERC-0070, PERC-0092, PERC-0229, PERC-0236.
11. Settings dialog bugs: PERC-0117, PERC-0118, PERC-0119, PERC-0120, PERC-0121, PERC-0122, PERC-0123, PERC-0124, PERC-0125, PERC-0043.
12. Promised layout features: PERC-0109, PERC-0110.
13. Promised settings features: PERC-0111, PERC-0112, PERC-0113, PERC-0114.
14. Settings tidy and the dialog.py split: PERC-0139, PERC-0140, PERC-0141, PERC-0142, PERC-0144, PERC-0145.
15. Packaging: PERC-0164, PERC-0165, PERC-0166, PERC-0168, PERC-0169, PERC-0170, PERC-0171, PERC-0172, PERC-0180, PERC-0182, PERC-0183, PERC-0185, PERC-0094.
16. Tooling: PERC-0173, PERC-0174, PERC-0175, PERC-0176, PERC-0177, PERC-0178, PERC-0179, PERC-0181, PERC-0184.
17. Remaining tests, then docs and records: PERC-0197, PERC-0198, PERC-0199, PERC-0201, PERC-0202, PERC-0204, PERC-0237; PERC-0102, PERC-0103, PERC-0104, PERC-0105, PERC-0106, PERC-0107, PERC-0108, PERC-0235, and the doc side of PERC-0051.
18. Close: the full test suite, /debt-sweep, then push.

### Security

- ✅ [PERC-0153] **Open state.json's temp file without following links, and create its folder private.**
  MEDIUM/LOW. core/state_store.py _write_atomically: tmp.write_text follows a
  symlink planted at state.json.tmp (docs/security-standards.md §Config and
  state handling says O_NOFOLLOW; config/writer.py:64-71 does it), and
  mkdir uses the umask default, not 0700 via paths.ensure_dir. Fix:
  os.open(O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW, 0o600); paths.ensure_dir.
  Records: review-code 01.
  Shipped 2026-12-04: StateStore writes through
  config.writer.atomic_write (O_NOFOLLOW, 0600) into a folder made by
  paths.ensure_dir (0700).
  **Layman:** Perch's memory file is written less carefully than its settings file, against what its security notes promise.
  Kind: security.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0164] **Pin the stable AUR package's tarball digest instead of SKIP.**
  packaging/aur/PKGBUILD:42 `sha256sums=('SKIP')` at pkgver=2.0.2. The comment at :38-41
  ("SKIP while pkgver is a placeholder … release flow rewrites this") is
  false; packaging/aur/README.md says nothing rewrites it. Fix: real sha256
  in PKGBUILD and .SRCINFO, add both to .claude/bump.json/cut-release, fix
  the comment. MEDIUM (code) / HIGH (readability). Records: review-code
  lane 12, review-readability lane 12.
  Shipped 2026-12-23: 387c31f.
  **Layman:** An Arch user installing Perch gets no check that the download is the genuine release.
  Kind: security.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0165] **Pin and hash-check the AppImage runtime stub.**
  packaging/appimage/build.sh:84-88 curls type2-runtime
  `releases/download/continuous/runtime-x86_64`, then `chmod +x`, no hash.
  Fix: pin a tagged runtime release and verify its sha256 before use (as
  generate-pip-sources.sh pins its generator to a commit). Docs:
  docs/10-packaging.md § Runtime stub. MEDIUM. Record: review-code lane 12.
  Shipped 2026-12-23: e3eae3c. Proven 2026-12-23 by a real AppImage
  build and a start of the result.
  **Layman:** Every AppImage release includes a piece downloaded from a moving upstream link with no check that it is the expected file.
  Kind: security.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0166] **Bump ESLint to clear the minimatch ReDoS advisory.**
  GHSA-g3hv-75wg-m249 (minimatch 7.0.0-11.0.0, moderate) via eslint
  10.11.0 → @eslint/config-array (package.json `"eslint": "^10.11.0"`).
  Fix: eslint ≥ 10.15 (and globals 17.14) and refresh package-lock.json.
  Dev-only. Record: check-dependencies.
  Shipped 2026-12-23: already cleared by ESLint 10.17 in the lock file;
  npm audit reports 0 vulnerabilities; globals bumped in f6688e6.
  **Layman:** A developer-only lint tool pulls in a library with a known flaw; users are not affected.
  Kind: security.
  Source: review-debt-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0186] **Make Perch and its KWin script accept only each other, and keep window titles out of the log.**
  MEDIUM (calibrated). service.py:264 ScriptReady pins whoever calls
  first; export() runs before the script loads and reset_script_sender()
  reopens the gap after each KWin restart. Remedy: accept only the
  current owner of org.kde.KWin (GetNameOwner) - check live that
  callDBus comes from KWin's own connection. main.js:15 sends every
  event to whoever owns the well-known name (squattable after a crash):
  pass Perch's unique name via readConfig(). service.py:323 logs the raw
  CommandDone payload and backend.py:414/:437 put result!r (titles) into
  BackendError text; no handler-level redaction exists - use
  redact_payload. Records: review-code lanes 05, 07.
  Shipped 2026-12-04 (b051a37): the service accepts only org.kde.KWin's
  current owner (live probe: the script's calls come from KWin's own
  connection) and follows it across restarts; the script sends to Perch's
  unique name, looked up at start. Error text and the CommandDone log carry
  no replies.
  **Layman:** Another program on your desktop could pretend to be Perch's KWin helper, or listen to the window titles it sends.
  Kind: security.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

### Bugs

- ✅ [PERC-0116] **Settings: validate the edited config before saving, and keep the Profiles page's layout list current.**
  HIGH. dialog.py:1197 `del self._layouts[name]`; ProfilesPage
  _available_layouts frozen at open (:1464); _commit_and_save writes
  staged with no validation (:2730). Remedy (dialog half): validate_text
  on the staged document before _save and show the error; refresh or
  refuse when a referenced layout is deleted/renamed. Area A files
  config/edit.py rename/delete and writer .bak rotation. Records:
  review-code lane 10 + synthesis, readability §3.
  Shipped 2026-11-30: LayoutsPage.layouts_changed keeps ProfilesPage's
  list current and carries renames into profiles/overrides; a deleted
  default shows as missing; _commit_and_save validates the staged
  document and shows the reason.
  **Layman:** Deleting or renaming a layout a profile uses can make Perch quietly throw away your save the next time it starts.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0117] **Re-running the setup wizard from Settings leaves the dialog holding a stale document.**
  MEDIUM. dialog.py:2637 refreshes _loaded_digest only; the document
  parsed at open is kept, so the next OK writes it back over the
  wizard's [general] write with no on-disk warning. Remedy: also
  self._state.document = self._load_doc(self._config_path).
  Records: review-code lane 10.
  Shipped 2026-12-07: after the wizard runs, the dialog re-reads
  config.toml as well as its digest.
  **Layman:** Changing Start at login in the wizard and then saving any other setting can undo the wizard's change.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0118] **Swapping layout or profile names in one Settings session makes the save fail.**
  MEDIUM. Layouts: dialog.py:1336 renames one at a time, so A->B with
  B->A hits rename_layout "already exists". Profiles: :1875
  set_profile_field checks name/topology uniqueness mid-save. Remedy:
  two passes via temporary keys/values. Records: review-code lane 10,
  readability §3.
  Shipped 2026-12-07: layout renames and profile name/topology changes
  go through spare values first, so a swap saves.
  **Layman:** Swapping the names of two layouts or two profiles is refused with a technical error.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0119] **Settings → Windows: Save/Forget last-seen take effect even when you press Cancel.**
  MEDIUM. dialog.py:618 record_window and :632 forget_window change
  the StateStore on click (it sets _dirty; the reducer flushes later).
  Docstring :303-304 and docs/08-ui.md say Cancel leaves it untouched.
  Remedy: queue the actions and apply them in commit(). Records:
  review-code lane 10, readability lane 10 HIGH + §3.
  Shipped 2026-12-07: Save/Forget last-seen are held on the page and
  reach state.json only on Apply/OK; Cancel drops them.
  **Layman:** Pressing Cancel does not undo saving or forgetting a window's position.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0120] **Importing a config is not applied until Perch restarts.**
  MEDIUM. dialog.py ~2394 _on_confirm_import writes and closes the
  window but never emits saved, so app.py _on_saved/_apply_saved_config
  never runs. Remedy: emit ConfigDialog.saved before closing. Add a
  test that import takes effect live. Records: review-code lane 10,
  verify-delivery, readability §3.
  Shipped 2026-12-07: ImportExportPage emits imported, which the dialog
  forwards as saved, so the app applies the import at once.
  **Layman:** After importing settings, Perch keeps using the old ones until you restart it.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0121] **Settings can edit the wrong rule when config.toml is broken and Perch loaded the backup.**
  MEDIUM. dialog.py:2508 builds pages from `config` (app.py:570
  load_or_create, which falls back to .bak) but parses the document
  from config.toml; Rules/Exclusions/Profiles edit by index. Remedy:
  build _DialogState.config from the document (validate_text), or
  refuse edit mode when they differ. Pairs with the parse-error
  banner item. Records: review-code lane 10.
  Shipped 2026-12-07: pages are built from config.toml itself; a file
  that does not load opens the dialog read-only with a banner.
  **Layman:** If your settings file is damaged, deleting or moving a rule in Settings could change a different rule.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0122] **Layout entry editor accepts monitor/desktop values the config loader rejects.**
  MEDIUM. entry_editor.py:242-252 takes any int or string; parse_monitor
  / _parse_desktop (core/actions.py) reject negatives, monitor "all",
  desktop strings other than current/all. Remedy: run those parsers in
  value() and raise their message as ValueError. Also match_editor.py
  :159-160 does not strip app_id/wm_class (pid is stripped). Records:
  review-code lane 11, readability §3.
  Shipped 2026-12-07: EntryEditorDialog checks monitor/desktop with
  parse_monitor/parse_desktop; MatchEditor strips app_id/wm_class.
  **Layman:** Typing an invalid monitor or desktop in a layout entry can save a settings file Perch then refuses to load.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0123] **Re-running the setup wizard blocks Perch on a synchronous D-Bus probe.**
  MEDIUM. onboarding.py:119 calls sni_host_available() (sdbus_block)
  when have_host is None; dialog.py ~2624 passes none while the qasync
  loop is live, against ui-standards §Async. Remedy: run the probe off
  the loop (asyncio.to_thread) before opening the wizard and pass
  have_host/gnome in. Records: review-code lanes 11 and p7.
  Shipped 2026-12-07: the wizard re-run probes the tray host with
  asyncio.to_thread, then opens the wizard from a plain callback.
  **Layman:** Opening the setup wizard again from Settings can freeze Perch briefly, delaying window restores.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0124] **Make rule/exclusion reordering, the wizard's link and two labels usable from the keyboard.**
  MEDIUM. dialog.py:725 and :845 reorder only by drag (InternalMove);
  add Move up/down buttons or Ctrl+Up/Down as the Layouts page has.
  onboarding.py:293 link label lacks TextBrowserInteraction. LOW:
  QLabel at dialog.py:1046 (Description) and :393 (Preset) have no
  buddy/accessible name. Records: review-code lanes 10 and 11.
  Shipped 2026-12-07: Rules and Exclusions get Move up/down and
  Ctrl+Up/Down; the wizard link takes keyboard focus; Description and
  Preset labels have buddies.
  **Layman:** People who cannot use a mouse cannot reorder rules or open the wizard's help link.
  Kind: accessibility.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0125] **Fix the small Settings dialog defects found on 2026-11-30.**
  LOW, dialog.py: failed profile delete only logged, save reports
  success (:1858); apply task ref overwritten on double click, other
  exceptions unreported (:609); override with no layouts gets
  layout=None (:2102); Windows-only dirty rewrites config.toml (:2677);
  message boxes auto-detect rich text (:2301, :2339; use PlainText);
  windows_model.py:198 tooltip returns the raw window title (escape
  it). Records: review-code lane 10/11, readability §3.
  Shipped 2026-12-07: a failed profile delete stops the save; apply
  tasks are all held and other errors shown; override OK is off with no
  layouts; a Windows-only save leaves config.toml alone; message text
  and the title tooltip go through as_plain.
  **Layman:** A handful of small Settings glitches, such as a failed delete that still says it succeeded.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0126] **Tray and hotkey widget: exclusive layout ticks, literal ampersands, bare key keeps the old binding.**
  LOW. tray.py:213-225 layout actions are independent checkables:
  clicking the active one unticks it; use an exclusive QActionGroup.
  tray.py:218/:246/header put names raw into QAction text (& becomes a
  mnemonic): escape &&. key_capture.py:124 self.clear() on a bare key
  emits accelChanged("") and deletes the existing binding; restore the
  previous sequence. The tray state feed from the reducer (app.py) is a
  separate item. Records: review-code lane 11.
  2026-11-30 (area B): the app.py half, feeding reducer
  profile/layout/pause state to the tray, is PERC-0219.
  Shipped in 6698bf5. Exclusive QActionGroup, && escaping (header,
  layouts, user snaps), bare key restores the previous sequence.
  **Layman:** The tray's layout list can show nothing ticked, and names with '&' display wrongly.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0127] **Translate the untranslated UI strings found on 2026-11-30.**
  LOW. dialog.py: theme combo raw values (:224, docs say Auto/Light/
  Dark), preset names (:527), "<empty>" (:890), ConfigEditError text
  (:1829, edit.py). tray.py:97 header f-string. match_editor.py:90-94,
  143, 146, 171, 194, 196. rules_model.py:66, 98, 110. onboarding.py
  :118/153/185 pass the context via a variable, so lupdate skips them
  ("Tray icon visible" absent from perch_en.ts). Records: review-code
  lanes 10/11, readability lane 11 + §3, verify-delivery.
  2026-11-30 (area B) adds two: __main__.py:190 the 'already running'
  dialog is built before install_translators runs (only in app.main) -
  install them in cli() after QApplication; autostart.py:200 the portal
  'reason' string shown in the permission dialog is not wrapped for
  translation. Records: review-code lane 04.
  Shipped in 6698bf5. Seven built-in preset ids without a tray label
  (center, top-half, bottom-half and the four *-quarter ids) still show
  raw in the Windows pane's preset list; filed as a follow-up.
  **Layman:** Some words in the tray, settings and setup wizard would stay in English even with a translation installed.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0128] **Remember which rule or layout last placed each window, so a title change does not pull it back.**
  HIGH. core/reducer.py `_evaluate_all_open_windows` never sets
  `_applied_source` (only handle_window_opened does), so the next title
  change re-applies the layout; a contested-entry loser gets the entry and
  lands on the winner. Also reducer.py ~:182 pops the source on any non-apply
  decision, so a title-regex rule re-pulls on every tab switch away and back.
  Fix: record the source per executed decision in the pass (layout source for
  losers); pop only on close. Breaks docs/07 §Reactive evaluation, docs/09
  §Apply semantics step 2. Regression tests in tests/core/test_reducer.py.
  Records: review-code 01 (H + M).
  Shipped 2026-12-04: an apply pass records the source it applied,
  and a contested entry's loser is recorded under the layout; a
  change matching nothing keeps the remembered source.
  **Layman:** After you pick a layout or reapply rules, switching a browser tab can yank windows back, even onto each other.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0129] **Choosing a layout, or (none), moves only that layout's windows.**
  MEDIUM. core/reducer.py activate_layout -> reapply() re-evaluates every
  window with USER_TRIGGER (rules + last-seen). docs/09:70-71: "(none) — no
  windows are moved"; "others are not touched". Fix: on activation execute
  only decisions whose source is layout:<name>; on (none) execute nothing.
  Records: review-code 01.
  Shipped 2026-12-04: activate_layout carries out only decisions
  from layout:<name>; (none) runs no pass.
  **Layman:** Picking "(none)" or a layout from the tray also re-runs every rule and restore, moving windows the layout does not cover.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0130] **Run one apply pass at a time and finish a pass a monitor change interrupts.**
  MEDIUM x3, core/reducer.py. (a) recompute_topology stores _topology_key
  before `await self.reapply()`; a later output event cancels the task
  mid-pass and the replacement returns early (same key), so the pass never
  completes. (b) passes are not serialised: _skipped_entries is shared and
  reset by another pass's finally; docs/01 §Failure modes promises abort. (c)
  `self._windows[window.id] = window` after awaits re-inserts a window closed
  mid-pass; _is_first_of_app then treats later windows of that app as
  secondary, and _windows leaks. Fix: one pass task at a time, local skipped
  list, store key after the pass, skip ids closed during the pass.
  Records: review-code 01 (3 M), perf p1 PQ2.
  Shipped 2026-12-04: passes serialised by a lock; skipped list per
  pass; _topology_settled makes a replacement run after a cancelled
  pass; ids closed mid-pass are skipped and not re-inserted.
  **Layman:** Docking or undocking while windows are being placed can leave them half-arranged, or make Perch forget an app's windows until restart.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0131] **Expire Perch's own geometry echo so a later user move is not dropped.**
  MEDIUM. core/reducer.py _set_geometry_safe arms _expected_geometry; it is
  consumed only by an exactly-equal geometry_changed (~:265). A set to the
  current geometry sends no echo, so it stays armed and the user's later
  restore to that rectangle is dropped. Fix: clear the expectation on the
  first geometry_changed for that window, matching or not (or after a
  timeout). docs/07 §Feedback-loop prevention. Records: review-code 01.
  Shipped 2026-12-04: the expectation is popped on the next
  geometry_changed for the window, matching or not.
  **Layman:** Sometimes Perch ignores you putting a window back to its old size and reopens it maximised.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0132] **Stop two state.json writes running at once at shutdown.**
  MEDIUM. core/state_store.py flush runs _write_atomically in a thread;
  Reducer.stop() calls flush() without awaiting or cancelling the debounced
  _flush_task. Both share state.json.tmp, so an interleaving leaves no
  state.json and a corrupt .bak. Fix: asyncio.Lock around flush; stop()
  awaits/cancels _flush_task first. Records: review-code 01.
  Shipped 2026-12-04: flush holds a write lock; the debounced write
  is shielded; StateStore.close() cancels a sleeping write, waits for a
  running one and writes; Reducer.stop() calls it.
  **Layman:** Quitting at the wrong moment can wipe every remembered window position, backup included.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0133] **Make a damaged state.json fall back to its backup in every case, and keep the backup good.**
  core/state_store.py load(): (M) non-UTF-8 file raises UnicodeDecodeError,
  not caught (~:244), so .bak is skipped and the next flush rotates the bad
  file over it; (L) non-string last_seen raises TypeError in _evict_stale;
  (L) WindowRecord.from_json never type-checks geometry ints (Geometry does
  not validate); (L) schema_version <= 0 raises StateMigrationError, latches
  read-only and logs "newer file"; (L) after a .bak fallback the first flush
  rotates the corrupt primary over the good .bak. Fix: catch ValueError and
  TypeError, type-check records, treat <1 as malformed, skip rotation after
  fallback. docs/02 §Atomic writes. Records: review-code 01, readability 01.
  Shipped 2026-12-04: ValueError/TypeError caught; record fields and
  active names type-checked (bool refused as int); schema_version < 1
  is damage; no rotation after a .bak fallback until a good write.
  **Layman:** A damaged memory file can make Perch forget everything and then overwrite the good backup.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0134] **Save the active profile and layout promptly whenever they change.**
  LOW. core/reducer.py copies active names into the store at four sites
  (start, recompute_topology, activate_layout, set_config) and they drifted:
  only two call mark_dirty(), so set_config's change waits for an unrelated
  save. Also state_store._evict_stale sets _dirty without scheduling a write
  (docs/02 §Retention says it schedules one). Fix: one private sync method
  that calls mark_dirty(); call mark_dirty() on eviction.
  Records: readability 01 (M + lead), review-code 01 (L).
  Shipped 2026-12-04: one Reducer._save_active(); set_active and
  eviction at load call mark_dirty().
  **Layman:** After editing settings, the active layout may not be saved until Perch quits.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0135] **Let a user snap preset that reuses a built-in name win everywhere.**
  core/resolver.py:186 _resolve_preset_reference checks BUILTIN_PRESETS
  first; _resolve_snap (~:305) checks the user's [snaps] first, as snaps.py
  promises ("can shadow"). So geometry = "left-half" uses the built-in and
  snap = "left-half" the user's. Fix: one lookup, user first, used by both;
  regression test in tests/core/test_resolver.py. Records: readability 01
  (HIGH), confirmed by orchestrator.
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** A snap you define with a built-in name like left-half is used by one setting and ignored by another.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0136] **Search title patterns with the same rules they were checked with.**
  MEDIUM. core/matching.py _bounded passes re flags to regex.compile; re.ASCII
  (256) is regex.VERSION1. Probed: "(?a)[[]" compiles with re, raises
  regex.error under regex; _title_matches catches only TimeoutError. Fix: map
  flags explicitly, add regex.V0, compile with regex at parse time and store
  it on MatchPattern (also ends the 256-entry LRU thrash past 256 patterns,
  perf P3, and the unexplained UNICODE mask comment). Records: review-code 02,
  perf p1, readability 02.
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** Some valid-looking title rules can crash matching on every window event.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0137] **Reject an empty title pattern instead of matching every window.**
  MEDIUM. core/matching.py _parse_title accepts ""; is_empty() is then false,
  so match = { title = "" } bypasses the catch_all guard (rules.py:96,
  layouts.py:147) and matches all windows. docs/07 §Validation rejects "".
  Fix: raise "<prefix>.title must not be empty". Records: review-code 02.
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** A blank title in a rule silently applies that rule to every window.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0138] **Reject misspelled keys in profile overrides.**
  core/profiles.py _parse_override has no unknown-key check (e.g. window for
  windows gives an empty override); parse_profiles checks unknown keys only
  after parsing every field. Fix: known = {layout, windows} check, and move
  parse_profiles' check to the top like the sibling parsers.
  Records: review-code 02 (raw M), readability 02 (Q5).
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** A typo in a monitor profile's override silently turns the override off.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0146] **Keep profile references valid when a layout is renamed or deleted, and refuse to write a config the loader rejects.**
  HIGH. config/edit.py rename_layout/delete_layout (~:232-266) leave
  [[profiles]].default_layout and [[profiles.override]].layout naming the old
  layout; set_profile_field("default_layout") never checks the layout exists;
  set_profile_field(..., None) deletes required name/topology. schema.py
  :246-252 rejects the result. Fix: rewrite or refuse dangling references,
  reject None for name/topology, and validate tomlkit.dumps(doc) with
  validate_text inside the write path. Dialog half: PERC-0116.
  Records: review-code 03 + 10 + synthesis theme, readability 03 leads.
  Shipped 2026-11-30: rename_layout rewrites default_layout and override
  layout refs; set_profile_field refuses None for name/topology;
  write_document validates through write_config_text and refuses a
  config the loader rejects.
  **Layman:** Renaming or deleting a layout a monitor profile uses can make Perch silently undo your save next start.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0147] **Never rotate a config that fails validation over the last good backup.**
  HIGH. config/writer.py ~:81 `os.replace(target, bak)` is unconditional.
  When the primary fails the schema, the loader serves .bak but the dialog
  and wizard edit the primary document; the save rotates the broken primary
  over .bak and both now fail (ConfigError). Contradicts loader.py:9-10 and
  docs/02 §Atomic writes. Fix: skip rotation when the current target does
  not validate. Related: PERC-0121. Records: review-code 03.
  Shipped 2026-11-30: write_config_text skips .bak rotation when the
  current file is broken (loader.config_is_broken); a config from a
  newer Perch still counts as worth backing up.
  **Layman:** Saving settings after a hand-edit mistake can destroy the only good copy of your settings.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0148] **Look for a symlinked config's backup where the writer puts it.**
  MEDIUM. config/writer.py:57-61 rotates .bak beside the resolved target;
  loader.py uses paths.config_backup_file() beside the link. A corrupt
  dotfiles config never reaches its .bak, and in the crash window the
  dangling link makes load_or_create seed defaults into the target. Fix: the
  loader derives the backup from realpath(primary) and treats a dangling link
  as missing-primary-with-backup. Records: review-code 03.
  Shipped 2026-11-30: loader derives the backup from realpath(primary);
  a dangling link recovers from it. paths.config_backup_file removed (no
  callers left).
  **Layman:** If your settings file is a link into a dotfiles folder, a crash at the wrong moment can replace your settings with defaults.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0149] **Check that every byte of config.toml was written, and do not report a saved file as unsaved.**
  config/writer.py:75 ignores os.write's return (MEDIUM: a short write
  installs a truncated config and rotates the good copy away). writer.py:91
  directory fsync failing after os.replace raises, so the dialog says "not
  saved" and later shows a false changed-on-disk prompt (LOW). Fix: loop or
  use a file object and raise on short write; log a dir-fsync failure
  instead of raising. Records: review-code 03.
  Shipped 2026-11-30: _write_all loops until every byte is written or
  raises; directory fsync failure is logged, not raised.
  **Layman:** On a nearly full disk Perch could save a cut-off settings file and lose some of your rules.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0150] **Let Settings edit a layout whose windows are written as an inline array.**
  MEDIUM. config/edit.py ~:377 asserts windows is an AoT. Probed: tomlkit
  parses `windows = [ {match = ...} ]` as Array, so every per-entry mutator
  fails ("Could not apply your changes"); under python -O the assert
  vanishes and a Table is appended into the Array. Fix: accept Array
  (append inline tables) or raise ConfigEditError naming the layout.
  Records: review-code 03.
  Shipped 2026-11-30: layout entry mutators accept an inline windows
  array (entries written as inline tables); any other type raises
  ConfigEditError.
  **Layman:** A layout you typed by hand in one valid style cannot be edited in Settings.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0151] **Decide how adding a [general] key affects running an older Perch on the same config.**
  MEDIUM. config/schema.py:114-122 rejects unknown [general] keys but adding
  a key (onboarding_completed) did not bump schema_version, so a downgrade
  sees "corrupt", falls back to .bak and the next save rotates the newer
  config away. Decision needed: bump schema_version with a no-op migration
  per added key, or document in docs/02 §Versioning that additive keys break
  downgrade. Records: review-code 03.
  User decision 2026-11-30: from now on the loader tolerates unknown
  [general] keys (log a note, keep them on save) instead of treating the
  file as corrupt. Document in docs/02 §Versioning that releases up to
  2.0.2 still reject them.
  Shipped 2026-11-30 per the user decision: unknown [general] keys are
  logged and kept; docs/02 §Versioning says releases up to 2.0.2 reject
  them.
  **Layman:** Going back to an older Perch version can make it treat your newer settings as damaged.
  Kind: investigate.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0152] **Decide how a migrated config reaches disk before the first real migration lands.**
  LOW, latent (registry empty). config/migrations/__init__.py: migrations
  are dict->dict over tomllib output, but the dialog edits the unmigrated
  tomlkit document, so docs/02's "written back when the user makes a change"
  has no implementation; a step raising other than MigrationError escapes as
  a traceback (loader.py:67-73). Module docstring :7-8 claims otherwise and
  counts "version 1". Decision: migrate the tomlkit document, or state that
  saves keep the on-disk form. Records: review-code 03, readability 03.
  Decided 2026-11-30: migrate the tomlkit document. Steps edit a mapping
  in place (serves tomllib dict and tomlkit doc); writer.load_document
  migrates, so the next saved change writes the current form; a step
  that raises becomes MigrationError; a step that returns a new mapping
  is refused.
  **Layman:** A future settings-format upgrade would never be saved and would rerun at every start.
  Kind: investigate.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0167] **local_CI.sh: build each matrix venv from the main checkout and fix the small shellcheck items.**
  local_CI.sh:191 `local ver="$1" dir="…/py$ver"` (SC2318) reads the caller's
  $ver. :196 `uv pip install -e .` runs from the throwaway pre-push worktree,
  so .venvs/py3.* point at a deleted src (seen 2026-11-30); concurrent gates
  also repoint each other's .venvs. Also :47 `cd` without `|| exit`
  (SC2164), :91 YELLOW unused (SC2034), :219-222 says the 600 s cap mirrors
  ci.yml (15 min). Records: check-code, review-code lane 12.
  Fixed 2026-11-30 (f9e0018): matrix venvs always install -e from the
  main worktree under a per-venv flock; the run puts its own checkout's
  src first on PYTHONPATH; shellcheck items fixed. Proven: full gate
  green from a throwaway worktree, venvs intact after its removal.
  **Layman:** The pre-push check can leave its test environments broken after it runs, so the next run fails for no real reason.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0168] **flatpak-build.sh: write the release bundle only after the smoke checks pass.**
  packaging/flathub/flatpak-build.sh:93-99 runs `flatpak build-bundle` before
  the install and the three smoke checks; on failure `set -e` exits leaving
  dist/…flatpak. Fix: bundle after smoke 3/3, or trap-delete $BUNDLE. Also
  LOW perf: :102 a second `flatpak-builder --force-clean --install` pass
  could install from $REPODIR instead (measure first). MEDIUM. Record:
  review-code lanes 12 and p8.
  Shipped 2026-12-23: 8039311.
  **Layman:** A failed Flatpak build can leave a release file behind that looks fine to upload.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0169] **aur.sh: stop on a failed clone, push HEAD:master, and fix its false messages.**
  packaging/submit/aur.sh:84 `git clone … 2>/dev/null` treats any failure
  as "repo missing" and builds an unrelated repo; :119 `push -u origin
  master` fails where init.defaultBranch=main (use HEAD:master); :101-102
  promises an identity fallback that does not exist; :74 warning claims a
  version check that perch-git skips. MEDIUM. Records: review-code lane 12,
  review-readability lane 12 (HIGH for :101).
  Shipped 2026-12-23: 349a4b7.
  **Layman:** The Arch submission script can hide a real connection error and fail on its first push.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0170] **AppImage self-containment check: include libQt6Network.**
  packaging/appimage/build.sh:124 `for lib in Core Gui Widgets DBus` omits
  Network, yet src/perch/instance.py:19 imports PySide6.QtNetwork. Fix: add
  Network to the loop and to docs/10-packaging.md § Verification, which
  lists the same four. MEDIUM. Record: review-code lane 12.
  Shipped 2026-12-23: 9f2347d; the build also bundles the Brotli
  libraries Network needs. Proven 2026-12-23 by a real AppImage build
  and a start of the result.
  **Layman:** A broken AppImage missing a networking library could still pass the release check.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0171] **Build translations in the RPM and AUR packages, or stop claiming they ship.**
  packaging/rpm/perch.spec:162-163 `lrelease-qt6 … || pyside6-lrelease … ||
  true` with neither tool in BuildRequires. packaging/aur/PKGBUILD:78-84 and
  perch-git/PKGBUILD:95 install translations/*.qm, but .gitignore excludes
  *.qm, so the archive never has them; the comment there is false. Only
  perch_en.ts exists today. LOW. Records: review-code lane 12,
  review-readability lane 12.
  Shipped 2026-12-23: 802f4e2, the claims are removed: there are no
  translations to build yet.
  **Layman:** The Linux packages would silently ship without translations once any exist.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0172] **Small packaging-script fixes: exec in the AppImage entrypoint, quoting, stale generator.**
  - packaging/appimage/entrypoint.sh:20 no `exec`: bash stays as parent and
    takes signals.
  - packaging/appimage/build.sh:94 unquoted `$WORK` (SC2086).
  - packaging/flathub/generate-pip-sources.sh:68 a GEN_REF bump without
    REFETCH=1 silently runs the cached old generator; :64 hint hard-codes
    .venv/bin/python, not $PYGEN.
  LOW. Records: review-code lane 12, check-code, readability lane 12.
  Shipped 2026-12-23: d65ab48, completed by d99465e. Proven 2026-12-23
  by a real AppImage build and a start of the result.
  **Layman:** Minor packaging script slips that could cause odd behaviour when building or stopping the AppImage.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0173] **Project hooks: run the pinned ruff and drop stale history and paths.**
  .claude/hooks/python-post-edit.sh:31 runs ruff from PATH: here
  ~/.local/bin/ruff 0.17.4, while .venv has the pinned 0.16.4 (<0.17).
  Prefer .venv/bin/ruff; say on stderr when none is found; :29-30 milestone
  history. docs-drift-check.sh:13 "Phase 0–3" history; :29 pattern includes
  a `perch/` dir that does not exist (CLAUDE.md names it too). SC2001 in
  both. Records: review-code lane 12, readability lane 12, check-code.
  Shipped 2026-12-23: e4e3889.
  **Layman:** The automatic lint check after each edit uses a different ruff version than the project's own.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0174] **intent_dispatch_audit: catch `pass` and other empty handlers, and fix its docs.**
  tools/intent_dispatch_audit.py:159-184 counts `pass`, a bare `return`,
  and `_log.info(...)` as real work; :217-244 does not flatten `try*` or
  `async with`. :150 reports `case A() | B()` / `case A() as x` as missing
  (false alarm); :124-128 rejects an async dispatcher with a misleading
  message. Docstrings :44-47 (no .set()/.clear() special case), :49 and
  ci.yml:73 ("exit code is finding count"; it is 1), :162-164. MEDIUM.
  Records: review-code lane 13, readability lane 13.
  Shipped 2026-12-23: 727e66c.
  **Layman:** The check meant to catch tray menu items that do nothing would miss some of them.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0175] **ci_lockstep_check: ignore commented-out labels and see `uses:` checks.**
  tools/ci_lockstep_check.py:86 RUN_LABEL matches raw text, so `#  run
  "mypy ($ver)" …` counts as present; labels are compared by name only.
  :110 skips every `uses:` step as setup, so a lint action added to ci.yml
  needs no local counterpart. Fix: strip comments before matching; report
  unknown `uses:` steps. MEDIUM. Record: review-code lane 13.
  Shipped 2026-12-23: bad3b1f.
  **Layman:** The check that keeps the local pre-push test in step with online CI can say all is well when a check is missing.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0176] **docs_check: report missing listed files and slug anchors the way GitHub does.**
  tools/docs_check.py:119/:145 skip a listed-but-missing file silently and
  :167-168 still print len(SCANNED). :137 slugs the link's anchor too and
  :98 strips `_`, so bad anchors pass. :110 counts headings inside code
  fences and adds no -1/-2 suffix for repeats. :82 rule named "pre-3.12"
  matches 3.11 only. :43-44 comment garbled. MEDIUM. Record: review-code
  lane 13, readability lane 13.
  Shipped 2026-12-23: c47f737.
  **Layman:** The documentation link checker can miss broken links and claims to check files it skipped.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0177] **version_lockstep_check: check every version on a matching line.**
  tools/version_lockstep_check.py:104 reads only `m.group(1)`, so the second
  {NEW} slot in the .SRCINFO `source =` line is never checked for
  staleness (question 1 covers it today). Fix: check `m.groups()`. LOW.
  Record: review-code lane 13.
  Shipped 2026-12-23: e4de12b.
  **Layman:** The version consistency check can miss an old version number left in a package file.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0178] **install-gnome-extension.py: replace a symlinked or partial install safely.**
  scripts/install-gnome-extension.py:63-66 `shutil.rmtree(target)` raises on
  a symlink, a dangling symlink then fails at copytree, and remove-then-copy
  leaves a partial extension on failure. :42 hand-builds the path and accepts
  a relative XDG_DATA_HOME, which perch.paths.xdg_base ignores. Fix: unlink
  symlinks, copy to a sibling temp dir then os.replace; use xdg_base. LOW.
  Records: review-code lane 13, readability lane 13.
  Shipped 2026-12-23: 6e82753.
  **Layman:** Reinstalling the GNOME extension with --force can crash or leave a half-copied extension.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0179] **Give `npm run lint` the same paths the gate lints.**
  package.json:8 `"lint": "eslint"` has no path and eslint.config.js no
  `ignores`: a bare run (2026-11-30) gave 115 errors from .venv, .venvs,
  .audit, packaging/flathub/.build and experiments/. local_CI.sh:166 names
  the two src dirs, so the gate is unaffected. Fix: name those dirs in the
  script or add ignores. LOW. Record: readability lane 07 (lead).
  Shipped 2026-12-23: 56905ce.
  **Layman:** Running the project's lint command by hand floods the screen with errors from files that are not Perch's.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0180] **Bring dependencies and CI versions up to latest stable, and record the remaining caps.**
  Per check-dependencies 2026-11-30: ruff `<0.17` ceiling's retest has
  fired (0.17.6 out); CI matrix lacks 3.15; release.yml python "3.12" with
  no reason; ubuntu-24.04 runners (26.04 exists); setup-python v7.0.0
  (v7.1.0); globals 17.12; Flatpak pip sources tomlkit/regex. PyYAML,
  types-PyYAML, requirements-parser `<N` caps missing from
  docs/dependency-policy.md §5, whose "none behind" line is stale.
  2026-12-22 (check-dependencies): also behind are the Flatpak wheels
  PySide6 6.12.0 (6.12.1) and qasync 0.28.0 (0.29.1). ESLint is done
  (PERC-0241). ruff is now at 0.17.8, globals at 17.15.1.
  Shipped 2026-12-23: f6688e6 and 45f5ee6. Proven 2026-12-23 by a real
  AppImage build and a start of the result.
  **Layman:** Some development tools and the test setup are behind the newest versions, which the project's own rules forbid.
  Kind: audit-fix.
  Source: review-debt-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0185] **Check whether the AppImage bundles libGL, and whether a detached Flatpak build works.**
  Unverified review-code open questions. (1) harvest-libs.sh EXCLUDE lists
  libGLU/libdrm/libglapi/libgbm but not libGL.so.1, libEGL.so.1 or
  libGLX.so.0, while docs/10-packaging.md says libGL must not be bundled.
  (2) flatpak-build.sh:48 sets BRANCH=HEAD on a detached checkout; unknown
  whether flatpak-builder accepts it. Decision needed: inspect a built
  AppImage's usr/lib and try a detached LOCAL build.
  Moved to planned 2026-12-07 (weekly considered review): both questions
  can be settled now by inspecting a built AppImage and trying a
  detached local Flatpak build; it is queued in batch 15.
  Shipped 2026-12-23: 2eba993: the AppImage does bundle the libGL dispatchers. A Flatpak
  build from a detached checkout works (branch HEAD), built the same day.
  **Layman:** Two packaging doubts nobody has tested yet; either could break graphics or a release build.
  Kind: investigate.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0187] **Fix the KGlobalAccel hotkey provider: wrong method signatures and the wrong signal interface.**
  HIGH (CRITICAL once wired). Verified vs kf6_org.kde.KGlobalAccel.xml.
  hotkeys.py:200 setShortcutKeys declared asaib->ai; real as a(ai) u ->
  a(ai) (KF6 6.8.3: 'No such method'). :214 globalShortcutPressed is on
  org.kde.kglobalaccel.Component (/component/perch), not
  org.kde.KGlobalAccel. :209 unregister declared as->(); real ss->b, and
  failures log at DEBUG only (:296/:336). Also check whether doRegister
  must precede setShortcutKeys (live). Regression test against the
  real XML signatures. Records: review-code lane 06, verify-delivery.
  Shipped in a0f4b10. KGlobalAccel proxies checked against copies of
  KDE's kf6 XML; register/invoke/conflict/cleanup measured live on
  Plasma 6.8 (2026-12-04).
  **Layman:** On KDE, a hotkey you set could never be registered or fire, even once hotkeys are wired up.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0188] **Fix the portal hotkey provider: bind all shortcuts in one call, close the probe session, translate key names.**
  MEDIUM. hotkeys.py:573 BindShortcuts once per hotkey on one session;
  GlobalShortcuts.xml: 'can only attempt bind shortcuts of a session
  once' - bind the whole set, new session to change it. :676 probe
  never closes its session (docstring says it does). :429 Qt names
  (Esc, PgUp, Del, Backspace) passed unchanged; portal wants xkb keysyms
  - add a map (portal matching rules unverified). :757 only
  BackendDisconnectedProvider falls back to KGlobalAccel; any other
  portal error fails the whole KWin start (wrapped to BackendUnavailable,
  backend.py:200) - fall back on Exception. Records: review-code lane
  06, readability lane 06.
  Shipped in a0f4b10. One BindShortcuts per session, Session.Close on
  change, xkb keysym triggers, fallback to KGlobalAccel on any portal
  error. Covered by a fake portal only; not run live.
  **Layman:** In the Flatpak, only the first hotkey could ever work.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0189] **Hotkey providers: no double firing after a second start, a back-off that resets, and Ctrl++ accepted.**
  MEDIUM. hotkeys.py:278 start() overwrites _signal_task without
  cancelling it (backend.py re-calls start on a supplied provider), so
  every press fires twice; make start() idempotent. :372 pump back-off
  never resets after a healthy run. :117 parse_accel rejects a trailing
  '+', so the translator's Ctrl++ branch (:419-432) is unreachable; one
  shared accelerator reader would stop the three copies drifting (see
  the readability item). Records: review-code lane 06, readability
  lane 06 HIGH + §3.
  Shipped in a0f4b10. start() is idempotent; pump back-off resets after
  a healthy run.
  **Layman:** A hotkey could fire twice, stay dead for 30 seconds after a hiccup, or refuse the plus key.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0190] **Keep KWin backend errors inside the backend error family.**
  HIGH. backend.py:374 unwrap_ok raises CommandError (RuntimeError) from
  list_windows/get_active_window/list_outputs; service.py:165 raises
  builtin TimeoutError; decode_window_info KeyError/ValueError/TypeError
  escape get_window. Core catches only BackendError. service.py:145
  reset_completion_state cancels futures on KWin loss, so callers get
  CancelledError: use set_exception(BackendDisconnected). backend.py:714
  _reconcile_outputs misses TimeoutError. Remedy: one _call() helper
  mapping all three. Records: review-code lane 05, readability §3.
  Shipped 2026-12-04 (b051a37): one _call() path; timeouts, refusals,
  malformed windows/outputs and a lost script all raise BackendError types
  (BackendDisconnected on KWin loss).
  **Layman:** If KWin hangs or restarts, a layout or snap in progress could silently stop part-way.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0191] **KWin: diff outputs in one place and send output events before window events that name them.**
  MEDIUM. backend.py:711 each _reconcile_outputs snapshots self._outputs,
  which every list_outputs call (also set_geometry :513) rewrites: two
  quick OutputsChanged emit output_added twice, or a refresh in between
  hides the change. :706 output signals go out after a round trip while
  WindowGeometryChanged naming the new output is emitted at once,
  against docs/03 §Event ordering. Remedy: one coalescing reconcile
  diffing against a last-emitted map; hold window events naming an
  unknown output. Records: review-code lane 05.
  Shipped 2026-12-04 (b051a37): one coalescing reconcile diffing against
  the last-announced outputs; window events naming an unannounced output
  are held until it is announced.
  **Layman:** Plugging in a monitor could be missed or reported twice, so the wrong profile might be chosen.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0192] **Notice when the KWin script stops polling while KWin stays up, and reload it.**
  MEDIUM. Only an org.kde.KWin owner change is watched (backend.py:263).
  main.js:423 re-arms the long poll only inside the success callback;
  if KWin's callDBus skips the callback on an error reply (unverified),
  one failed PollCommand ends command delivery for good. service.py:163
  queue then grows unbounded. Remedy: Python treats no PollCommand
  within POLL_CEILING_SECONDS + margin as lost and reloads; script-side
  watchdog timer re-polls. Records: review-code lanes 05, 07.
  Shipped 2026-12-04 (b051a37). Probed: KWin runs no callback on an error
  reply, so the risk was real. The script re-polls after POLL_WATCHDOG_MS;
  Python reloads a script with no PollCommand for POLL_WATCHDOG_S; queued
  commands are dropped with the lost script.
  **Layman:** If Perch's helper inside KWin stops, Perch keeps saying it is connected while nothing works.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0193] **KWin script: no events for a window after it closes, and report late app ids as soon as they arrive.**
  MEDIUM. main.js:131 WM_CLASS retry sends WindowAdded even if the
  window closed; :155 pending geometry timer fires after WindowRemoved
  (emitWindowRemoved :138 does not stop it). :130 fixed 1000 ms wait,
  no re-check, and per-window signals (:455-461) reach Python before
  WindowAdded. :30 each QTimer is never freed or referenced (leak or
  early GC; owner unverified). :430 empty batch [] reported malformed.
  Python on_window_geometry_changed emits for unseen ids. Records:
  review-code lanes 07, p4; readability §3.
  Shipped 2026-12-04 (b051a37): per-window records in main.js (nothing
  before WindowAdded or after WindowRemoved, late app ids within
  WM_CLASS_POLL_MS, timers kept referenced), empty batch ok; Python drops
  reports for closed ids. Proved in the new Node harness
  (tests/backend/kwin/js/harness.mjs).
  **Layman:** Short-lived windows like splash screens can leave ghost entries, and some apps are restored a second late.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0194] **KWin backend loose ends: stop() keeps the bus name, a stale window cache, and a command lost to an invalidated poll.**
  LOW. backend.py:315 stop() never releases the bus name (docs/05
  §Lifecycle 2c). :766 same-process restart counts as success but the
  name stays on the old connection; the PID compare never matches in
  Flatpak. service.py:310 when get and invalidate finish together the
  command goes to the dead poll - check invalidation first and requeue.
  backend.py:680 _windows not cleared on KWin loss/reload, and
  list_windows (:376) never prunes. Records: review-code lanes 05, p3;
  readability §3.
  Shipped 2026-12-04 (b051a37): stop() releases the bus name and the PID
  compare is gone; a command meeting an invalidation is requeued; the
  window cache is replaced by list_windows and cleared on KWin loss.
  **Layman:** Small internal leftovers that could make a restarted connection misbehave.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0205] **Restore X11 windows that set no _NET_WM_WINDOW_TYPE.**
  x11/identity.py _read_window_type returns UNKNOWN when the
  property is absent; core/exclusions.py is_main_window requires
  NORMAL, so reducer logs "not remembering secondary window".
  EWMH §5.6: absent type = DIALOG if WM_TRANSIENT_FOR, else NORMAL.
  Fix in _read_window_type; the identity comment already cites this.
  Regression test: an untyped xterm-class window is remembered and
  restored. Severity HIGH. Records: verify-delivery (Restore on reopen
  — X11).
  Shipped in 70e9fb7. Untyped windows read as normal, or dialog when
  transient (test_identity, live xterm test).
  **Layman:** On older X11 desktops, classic apps such as xterm are never remembered and always reopen in the default place.
  Kind: review-fix.
  Source: review-document-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0206] **Report X11 desktop moves and post-maximise geometry instead of hiding them in window_changed.**
  x11/backend.py _on_property_notify compares the whole WindowInfo
  (geometry, desktop) and writes the cache _on_configure_notify
  diffs against. A _NET_WM_DESKTOP change only emits window_changed
  (docs/03: not geometry), so it is never recorded; a maximise whose
  state notify lands first swallows the later ConfigureNotify. Fix:
  emit window_changed only for non-geometry fields; emit
  geometry_changed when geometry/monitor/desktop differ. Same
  pattern: hyprland/backend.py _on_window_event (desktop-only change
  → window_changed). Test: desktop-only move is recorded. HIGH.
  Records: review-code 08 H2, 09 low; verify-delivery (desktop).
  Shipped in 70e9fb7. X11 _update_window and Hyprland _on_window_event
  split placement (geometry_changed) from other fields (window_changed,
  first); live wmctrl desktop-move test.
  **Layman:** On X11, moving a window to another virtual desktop is forgotten, so it reopens on the first desktop.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0207] **Dispatch X11 events that python-xlib queued during a reply wait.**
  x11/backend.py _on_socket_readable drains only when the socket is
  readable. Round-trips outside the drain (list_windows, get_window,
  list_outputs, set_state read, close_window, grab sync, start's
  priming) let python-xlib read events off the wire into its queue
  (Xlib/protocol/display.py parse_response → event_queue.append), so
  QSocketNotifier never fires for them. Fix: after each public
  round-trip, schedule a drain (QTimer 0 ms) when the queue is
  non-empty. HIGH. Records: review-code 08 H1.
  Shipped in 70e9fb7. Public methods schedule a 0 ms drain when
  python-xlib holds queued events (_drains_after).
  **Layman:** On X11, Perch can miss a window opening or moving until something else happens on screen.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0208] **Make tray snap presets work on X11 by reporting the focused window.**
  X11Backend has no get_active_window, so base.py raises
  BackendUnsupported and app.py _snap_active_window only logs "does
  not report focus". Fix: read root _NET_ACTIVE_WINDOW and return
  the cached WindowInfo. Hyprland (hyprctl activewindow -j) and Sway
  (focused con) lack it too; add them. Test: _snap_active_window
  moves the focused window on X11 (none runs it today). HIGH.
  Records: verify-delivery (Snap presets from the tray).
  Shipped in 70e9fb7. get_active_window on X11 (_NET_ACTIVE_WINDOW),
  Hyprland (activewindow) and Sway (find_focused); live xterm test.
  Mutter still raises BackendUnsupported.
  **Layman:** On X11 desktops, choosing a snap preset from the tray does nothing.
  Kind: review-fix.
  Source: review-document-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0209] **Keep X11 restore working when the server has no RandR.**
  x11/outputs.py list_outputs returns [] without RandR, so windows
  carry monitor "" and set_geometry raises UnknownOutput("no output
  named ''") (backend.py set_geometry); reducer then skips placement.
  docs/04 and CHANGELOG 1.2.0 promise non-geometry work continues.
  Fix: synthesise one screen-sized output when RandR is absent (or
  accept "" when no outputs exist). MEDIUM. Records: verify-delivery
  (X11 without RandR).
  Shipped in 70e9fb7. Without RandR the screen is one output, "screen".
  **Layman:** On an X11 setup without monitor information, Perch starts but stops putting windows back.
  Kind: review-fix.
  Source: review-document-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0210] **Fix the X11 hotkey path's error leak, missing key names and lost grabs.**
  x11/backend.py register_hotkey catches only HotkeyBusyError around
  grab_hotkey; its HotkeyParseError (unknown keysym) escapes docs/03
  §Errors. x11/hotkeys.py _KEY_ALIASES lacks Qt names Del, Ins,
  CapsLock and punctuation ("," → 0). Replacement ungrabs the old
  binding before the new one parses (:555 area). _teardown keeps
  _hotkeys/_hotkey_lookup after stop. Latent until hotkeys are wired
  (area B item). MEDIUM. Records: review-code 08 M1, lows.
  Shipped in a0f4b10. X11 grabs keysym names from the shared reader; a
  failed rebind keeps the old grab.
  **Layman:** On X11, some keyboard shortcuts fail with an internal error or silently stop working.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0211] **Harden X11 window-state and connection handling.**
  x11/backend.py: (1) set_state(NORMAL) tests read_window_state,
  which ranks MAXIMIZED over HIDDEN, so a maximised+minimised window
  is not de-iconified; test _NET_WM_STATE_HIDDEN directly. (2)
  _on_socket_readable on connection loss skips _teardown; stop() then
  no-ops. (3) _reconcile_client_list treats a missing
  _NET_CLIENT_LIST (WM restart) as empty → window_closed for all. (4)
  ConfigureNotify during the 200 ms RandR debounce resolves monitor
  against stale outputs (docs/03 ordering). (5) _NET_WORKAREA changes
  ignored; comment at subscription says otherwise. MEDIUM/LOW.
  Records: review-code 08 M2-M4, lows; Set B p5 PQ1.
  Shipped in 70e9fb7. All five: HIDDEN read directly, teardown on
  loss mid-drain, missing client list kept, pending output refresh run
  before window events, _NET_WORKAREA/_NET_CURRENT_DESKTOP refresh outputs.
  **Layman:** On X11, a few edge cases leave windows minimised, report every window closed, or leak resources.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0212] **Pin the GNOME backend's D-Bus method names so it can reach the extension.**
  mutter/backend.py proxy: no @dbus_method_async sets method_name=
  (grep: 0), so sdbus calls ListWindows/Ping while extension.js
  exports list_windows/ping; start() always raises
  BackendUnavailable. The synthesis' sdbus probe confirmed. Fix: add
  method_name="<snake>" to all eleven, as kwin/scripting.py does.
  Test: proxy member names match the extension's introspection XML.
  HIGH (calibrated). Part of PERC-0092. Records: review-code 09 C1.
  Shipped in 294a586: every proxy member has method_name=; a test checks
  them against the extension XML. Proved live on headless GNOME Shell
  51.
  **Layman:** On GNOME, Perch can never talk to its own Shell extension, even when it is installed.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: mutter.

- ✅ [PERC-0213] **Port the GNOME extension's maximise calls to GNOME 49.**
  extension.js _stateString calls w.get_maximized() and maximize/
  unmaximize pass Meta.MaximizeFlags; metadata.json claims 48-50.
  GNOME 49 porting guide (gjs.guide): get_maximized removed (use
  is_maximized), flags dropped from maximize()/unmaximize(). Fix:
  branch on Config.PACKAGE_VERSION or narrow shell-version. Also
  check Meta.MonitorManager.get() still exists (unsettled). HIGH.
  Records: review-code 07 H2.
  Shipped in 294a586: branches on Config.PACKAGE_VERSION (is_maximized,
  flagless maximise, backend monitor manager, display monitor scale);
  shell-version 48-51. Tested live on GNOME 51.
  **Layman:** On GNOME 49 and 50, Perch's extension breaks when it reads or changes a maximised window.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: mutter.

- ✅ [PERC-0214] **Fix the GNOME extension's and backend's error handling and monitor names.**
  extension.js: monitor name is get_display_name (collides on
  identical monitors; use get_connector) at _describeWindow and
  _describeMonitor; _getSettings outside try (throws, no schema);
  JSON "null" request → TypeError; unknown desktop/monitor returns OK;
  idle_add source not removed in disable; type default 'normal' moves
  popups/tooltips (KWin maps unknown→unknown, popups→menu).
  mutter/backend.py: sdbus errors after start untranslated, no
  backend_disconnected; {ok:false} with no error = success; null
  desktop TypeError aborts list_windows. MEDIUM/LOW. Records:
  review-code 07, 09; readability 07.
  Shipped in 294a586: connector names; unknown workspace/monitor fails
  before any change; null request, settings, idle sources, type default,
  {ok:false}, null desktop and disconnect all fixed, each with a test.
  **Layman:** On GNOME, identical monitors get confused and some failures are reported as success or crash the window list.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: mutter.

- ✅ [PERC-0215] **Map Hyprland client monitor ids to output names.**
  hyprland/backend.py client decoder sets monitor="" unless the
  field is a string; hyprctl -j clients reports it as an integer id,
  so every window has monitor "" (docs/03 says the output name).
  Fix: map via the id field of hyprctl -j monitors. Upstream type
  not re-fetched here (wiki 404); confirm on a live session. MEDIUM
  (calibrated). Records: review-code 09 H3; verify-delivery lane 7.
  Also check while here (unverified, from the 2026-11-30 fake-transport
  work): set_geometry sends `moveactive` / `resizeactive` with an
  `,address:` suffix; those act on the active window, so the suffix may
  be ignored; `movewindowpixel` / `resizewindowpixel` take a window. The
  Hyprland compliance fake sends monitor as a number, as Hyprland does;
  no compliance test checks the decoded value yet.
  Shipped in 294a586: monitor id mapped via hyprctl -j monitors;
  confirmed live (WAYLAND-1 on Hyprland 0.57.2).
  **Layman:** On Hyprland, Perch cannot tell which monitor a window is on.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: hyprland.

- ✅ [PERC-0216] **Fix Hyprland event ordering, background errors and desktop numbering.**
  hyprland/backend.py: _spawn_bg tasks' exceptions never collected or
  logged, not cancelled in stop(); _on_window_event diffs overlap
  and share _windows with queries → duplicate/missing window_opened;
  after EOF stop() returns early, leaking writer and tasks;
  desktop_count = workspace count but current = id-1; unparseable
  version bypasses the 0.40 floor; is_primary = focused monitor;
  invalid-JSON error embeds clients stdout (titles). Fix: lock + done
  callback; translate. MEDIUM/LOW. Records: review-code 09; readability
  §3 (app.py copies).
  Shipped in 294a586: coalesced refresh with its own announced map;
  tasks cancelled in stop(), EOF cleanup; version floor enforced;
  desktop_count highest id; primary lowest id; no stdout in errors.
  **Layman:** On Hyprland, window events can arrive twice or out of order and errors vanish silently.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: hyprland.

- ✅ [PERC-0217] **Make the Sway backend see floating windows and fail cleanly.**
  sway/backend.py _prime_tree uses tree.leaves(); i3ipc's leaves()
  keeps only type == "con", and Sway floating views are
  "floating_con" → UnknownWindow. Walk descendants() + _is_managed.
  set_geometry: "move position" fails on tiled windows after the
  workspace/output moves applied (partial; raise BackendUnsupported
  first). IPC loss after start undetected. current_desktop returns a
  list index, windows use num-1. MEDIUM. Records: review-code 09.
  Shipped in 294a586: descendants(); tiled windows get only
  workspace/output moves; IPC loss disconnects; desktops by num. Found
  live too: ";" join, title-bar outer geometry, fresh tree before
  set_geometry.
  **Layman:** On Sway, the only windows Perch can move are the ones it cannot see.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: sway.

- ✅ [PERC-0219] **Feed the reducer's active profile, layout and pause state back to the tray.**
  MEDIUM. Verified: app.py:101-103 seeds active_profile/active_layout
  None and only _apply_saved_config (:122) and the backend-failure path
  (:531) ever call controller.set_state; the reducer exposes no signal
  for state changes. Remedy: reducer emits (or calls back) on
  profile/layout/pause change; app.py updates TrayState. tray.py half
  (exclusive ticks) is PERC-0126. Records: verify-delivery 'Tray shows
  current state'.
  Shipped in 6698bf5. Reducer.on_active_changed feeds the tray
  (test_app_shell).
  **Layman:** The tray menu keeps showing 'idle / no layout' and old ticks after you choose a layout or unpause.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0220] **Run the startup dialogs without blocking Perch's background work and its shutdown signal.**
  MEDIUM. app.py:496 run_setup_wizard (and the AppIndicator hint :92)
  call exec() inside the main() task. Probe (qasync): a task scheduled
  before it, here the Flatpak portal task from autostart.sync_from_config
  (:448), fails with 'Cannot enter into task' and never finishes; teardown
  then waits on it. SIGTERM only sets close_event (:459), so a modal
  survives logout (verify-delivery: wizard alive at 20 s, hint needed
  kill -9). Remedy: open()+finished awaited, or sync after the modals.
  Records: review-code lane 04, verify-delivery.
  Shipped in 6698bf5. Startup dialogs awaited via ui/modal.show_modal; a
  stop while one is open exits before the backend starts, and an
  unanswered wizard saves nothing.
  **Layman:** On first run in the Flatpak, start-at-login may never be set, and logging out while the setup wizard is open leaves Perch running.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0221] **Do not let a failed autostart write stop Perch starting.**
  MEDIUM. autostart.py:129 xdg_enable (and xdg_disable's unlink) catch
  nothing; app.py:448 runs sync_from_config at startup outside any try,
  and cli() catches only ConfigError. From _apply_saved_config (:125) the
  same raise skips apply_theme. Remedy: catch OSError in sync() and log
  at WARNING, as the portal path does. Records: review-code lane 04.
  Shipped in 6698bf5. autostart.sync logs OSError at WARNING.
  **Layman:** If your autostart folder cannot be written, Perch crashes at every launch.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0222] **Log exceptions raised by tray menu actions to perch.log.**
  MEDIUM. app.py:603 the controller.intent slot runs _handle_intent
  synchronously; load_or_create() ConfigError in open_dialog (:570) and
  _on_saved (:581), ensure_dir OSError in _open_in_file_manager (:379)
  and ConfigDialog construction go to stderr only (no sys.excepthook).
  Remedy: try/except Exception with log.exception in the slot.
  Records: review-code lane 04.
  Shipped in 6698bf5. _intent_slot logs with log.exception.
  **Layman:** A menu item that fails would do nothing, with no clue in the log file.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0223] **Open the About box's link through the same path as other links.**
  MEDIUM. app.py:298 rich-text QMessageBox; probe shows its label has
  openExternalLinks()=True, so Qt opens the link itself, outside
  hostenv.host_environment(), with the AppImage's LD_LIBRARY_PATH.
  Remedy: setOpenExternalLinks(False) on the label and route
  linkActivated through OpenUrl, or wrap box.exec() in
  host_environment(). Records: review-code lane 04.
  Shipped in 6698bf5. About box non-blocking; label link routed through
  _open_url (host_environment).
  **Layman:** In the AppImage, clicking the link in About could crash your browser.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0224] **App shell small fixes: early --settings requests, teardown intents, autostart path escaping, log before lock.**
  LOW. app.py:601 --settings arriving before the slot connects is
  dropped while the sender reports success; instance.py:100 a request
  split across reads is dropped. app.py:614 no shutdown flag (docs/01
  Teardown step 1): intents still dispatch during teardown. autostart.py
  :102 newline in $APPIMAGE not escaped in Exec. __main__.py:98 second
  copy configures the file handler before the lock and can roll over the
  live log. app.py:528 a failed backend's status signals stay wired.
  Records: review-code lane 04, readability §3.
  Shipped in 6698bf5. All six parts: held --settings request, split read
  reassembled, close event as shutdown flag, $APPIMAGE newline escaped,
  lock before file log, failed backend unwired.
  **Layman:** Rare edge cases where a request is lost or a file is written slightly wrong.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0236] **Sway list_outputs: read the refresh rate from i3ipc's OutputMode object.**
  src/perch/backend/sway/backend.py list_outputs calls
  `current_mode.get("refresh", 0)`, but in i3ipc 2.2.1 current_mode is an
  OutputMode (width/height/refresh, __getitem__, no .get) or None:
  AttributeError on every call (read in i3ipc/model.py, replies.py). The
  comment above it is wrong too: Sway reports refresh in mHz already.
  Found by the fake-transport compliance run (PERC-0200), where
  test_list_outputs_returns_frozen_dataclasses[sway] is xfail(strict)
  until this lands; remove that entry with the fix. Also check while
  here (unverified): stop() calls only main_quit(), which in i3ipc 2.2.1
  does not close the socket, so the stop() comment is wrong and the
  connection may leak. Batch 10.
  Shipped in 294a586: refresh from OutputMode.refresh (mHz); stop()
  closes both sockets; compliance xfail removed.
  **Layman:** On Sway, Perch crashes when it asks for the list of screens.
  Kind: fix.
  Source: review-test-2026-11-30.
  Lanes: sway.

- ✅ [PERC-0238] **Give the seven unlabelled built-in presets translated names in the Windows pane.**
  LOW. Follow-up to PERC-0127 (6698bf5). The Windows pane's preset
  list takes labels from tray.BUILTIN_SNAP_MENU_ITEMS; center, top-half,
  bottom-half, top-left-quarter, top-right-quarter, bottom-left-quarter
  and bottom-right-quarter have no entry there, so they show their raw
  ids. Needs a label table not tied to the tray menu's entries.
  Shipped 2026-12-23: 6a61a37.
  **Layman:** A few preset names in the settings window still show as code-like ids.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0240] **Leave windows alone while every monitor is off.**
  With every monitor off, KWin lists a stand-in output, Placeholder-1,
  and parks windows on it. Perch remembered those positions and, when
  the screen came back, reapplied them to every window. KWin's
  list_outputs now leaves the placeholder out; the reducer neither
  remembers nor reapplies while no monitor is connected, and keeps the
  old topology key. Docs: 05 §Outputs, 09 §Edge cases.
  **Layman:** Turning your screen off and on no longer shrinks and moves your windows.
  Kind: fix.
  Source: user-report-2026-12-17.

- ✅ [PERC-0241] **Clear the known vulnerabilities in the Flatpak's krb5 and the ESLint tree.**
  krb5 1.22.2 to 1.22.5 in the Flatpak manifest (five OSV advisories,
  CVE-2026-107364, -107708, -107778, -131917, -131918). 1.22.3 fixed its
  own C23 strchr() build failure, so the WARN_CFLAGS workaround is gone.
  package-lock.json: eslint 10.17.0, cross-spawn 7.1.2, minimatch
  11.0.21, clearing Dependabot alerts 1 to 5. npm audit reports none.
  **Layman:** The Flatpak carried an old Kerberos library with known security holes, and a developer tool had some too.
  Kind: security.
  Source: check-dependencies-2026-12-22.
  Lanes: packaging, tooling.

- ✅ [PERC-0242] **Show the tray icon in the AppImage.**
  Released 2.0.2 AppImage logs "tray icon perch-tray-symbolic not found"
  and "QSystemTrayIcon::setVisible: No Icon set". The SVGs are in the
  image at opt/python3.12/share/icons/hicolor/symbolic/status, but
  ui/icons.py searches only XDG_DATA_HOME, XDG_DATA_DIRS and the dev
  checkout, and packaging/appimage/entrypoint.sh sets no XDG_DATA_DIRS.
  Likely fix: also search sys.prefix/share. A pip install in a venv
  should have the same fault (not tested). Prove with a build.sh check.
  Fixed: ui/icons.py also searches sys.prefix/share, and
  packaging/appimage/build.sh fails when an icon is missing there.
  **Layman:** In the AppImage download, Perch runs but its tray icon is blank, and the tray is the main way to use it.
  Kind: fix.
  Source: in-session-2026-12-22 (found recording the 2.0.2 AppImage).
  Lanes: ui, packaging.

- ✅ [PERC-0243] **X11: fall back to a screen when none is marked primary.**
  With no RandR primary set, every output has is_primary False
  (backend/x11/outputs.py) and core/resolver.py raises "no primary
  output is connected", so each layout entry is skipped. Seen with the
  2.0.2 AppImage on Xvfb; the code is the same on main. Likely fix: treat
  the first connected output as primary, as the Hyprland backend does.
  Shipped 2026-12-23: c63a62c, with_a_primary() used by the X11 and Sway
  backends.
  **Layman:** On simple X11 desktops where no main screen has been chosen, layouts and rules that say "primary" do nothing.
  Kind: fix.
  Source: in-session-2026-12-22 (found recording 2.0.2 on Xvfb).
  Lanes: backend, core.

- ✅ [PERC-0244] **Stop the wizard test failing on a busy machine.**
  _fallback_closer counted wall time from before main() started, so a slow
  start made the timer overdue and the first processEvents() fired it. It
  now counts event-loop ticks. Proven: a 2 s stall fails the old test and
  passes the new one; a nested exec() still fails the new one.
  **Layman:** One automatic test failed when the computer was busy, which blocked updates for no real reason.
  Kind: test.
  Source: in-session-2026-12-22 (pre-push gate).
  Lanes: tests.

- ✅ [PERC-0245] **Publish the RPM for Fedora 45.**
  The OBS project home:milnet:perch builds Fedora_44 and Tumbleweed only.
  Fedora 45 was released 2026-11-03. Add the repository, check the build,
  then update README.md.
  Shipped 2026-12-23: 37ed9b6; Fedora_45 added to home:milnet:perch,
  2.1.0 built green there.
  **Layman:** People on the newest Fedora cannot install Perch as a normal package yet.
  Kind: package.
  Source: in-session-2026-12-22 (README check).
  Lanes: packaging.

- ✅ [PERC-0246] **KWin: name an app by its app id, not its program file.**
  main.js sends resourceName as app_id. For a native Wayland window KWin
  fills that with the executable file name (WaylandWindow::updateResourceName)
  and puts the xdg app_id in resourceClass (XdgToplevelWindow::
  handleAppIdChanged). So every python3.13 app shares app:python3.13, and
  finbreak-1.0.1 and finbreak-1.0.4 are two apps in a real state.json.
  Changing it renames saved keys, and breaks rules, layouts and exclusions
  written against the old name (konsole becomes org.kde.konsole). Settle the
  carry-over first: old names must keep matching and old entries must be
  found. Correct docs/05-backend-kwin.md Identity sourcing in the same change.
  Fixed: docs/specs/PERC-0246-kwin-app-names.md. The KWin script sends
  the app id, WindowInfo.old_app_id carries the old name for matching,
  and StateStore.rename_window moves the saved position.
  **Layman:** On KDE, Perch mixes up different apps written in Python, and forgets where an app belongs when its program file is renamed.
  Kind: fix.
  Source: peer report 2026-12-22 (album-builder session).
  Lanes: backend/kwin, core.

- ✅ [PERC-0247] **Keep a window with a fixed width or height out of its app's saved size.**
  Album Builder mini player: height fixed at 80, width free, opened at
  997x969. PERC-0101 skips only windows fixed in both directions: KWin
  resizeable is true while either dimension is free, and X11 resizable is
  the same test. KWin does not clamp a script frameGeometry write.
  Fix: such a window neither writes nor restores the app entry, and no
  placement (rule, layout, snap) asks for a size outside minSize/maxSize.
  Those are client sizes: convert from frame size first.
  Fixed: one fixed side is enough to count as not resizable (KWin and
  X11), and the KWin script keeps every placement within
  minSize/maxSize. KWin reports 150 for a smaller Wayland minimum, so a
  fixed side keeps its current size.
  **Layman:** A small window that should stay one height, such as a mini player, can be stretched to the size of a different window.
  Kind: fix.
  Source: peer report 2026-12-22 (album-builder session).
  Lanes: backend/kwin, backend/x11, core.

- ✅ [PERC-0248] **KWin: report a title or state change that arrives with a move.**
  main.js sends WindowGeometryChanged then WindowPropertiesChanged from
  one payload. on_window_geometry_changed stores the whole snapshot, so
  on_window_properties_changed finds it equal and emits nothing, and the
  reducer keeps the old title, state and app id. Likely fix: the geometry
  handler stores only geometry, monitor and desktop. Read in the code; not
  yet reproduced.
  Shipped 2026-12-23: 317401c. Both KWin script events now compare to
  the last reported window; also fixes a KDE desktop-only move never
  being remembered.
  **Layman:** On KDE, when a window moves and changes its title or state at the same moment, Perch can miss the second change until the window changes again.
  Kind: fix.
  Source: in-session-2026-12-22 (review of PERC-0246).
  Lanes: backend/kwin.

- ✅ [PERC-0249] **KWin: start Perch's script even when another app's script has its id.**
  load_and_run_script ran /Scripting/Script<id> with the id loadScript
  returned. KWin can give a new script the id of one still loaded, so the
  other script ran and Perch gave up waiting for ScriptReady. Reproduced
  on a virtual KWin 2026-12-23. Now Scripting.start. Reported by
  claude-config.
  Test: test_perch_starts_when_another_script_has_its_id, seen to fail
  first.
  **Layman:** On KDE, Perch could fail to connect when another app was also using a KDE script.
  Kind: fix.
  Source: peer report 2026-12-22 (claude-config).
  Lanes: backend/kwin.

- ✅ [PERC-0252] **Refresh the monitor warning in an editor that is already open.**
  ApplyEditor.connected_outputs is read when the editor opens
  (PERC-0239). Update it when the backend reports a monitor change.
  Shipped in 975e425 (2026-12-23).
  **Layman:** If you unplug a monitor while editing a rule, the warning sign appears only after you reopen the editor.
  Kind: fix.
  Source: in-session-2026-12-23.

- 🚫 [PERC-0253] **The AppImage prints many Fontconfig warnings on a system with a newer Fontconfig.**
  Seen 2026-12-23 with an unpacked 1.1.0 AppImage on Tumbleweed: the
  bundled EL8 libfontconfig rejects the host rules in
  /etc/fonts/conf.d (48-guessfamily.conf). Check whether the chosen font
  differs, then leave libfontconfig to the host or bundle a newer one.
  Measured 2026-12-23: fonts are not affected. Qt picks the same family
  for sans-serif, serif, monospace and system-ui with the bundled
  libfontconfig and with the host one, so this is terminal noise only.
  Leaving libfontconfig and libfreetype to the host silences it, but then
  a system without them could not start Perch.
  Won't fix (user, 2026-12-23): the warnings are harmless and the same
  fonts are chosen either way. Leaving Fontconfig to the host would
  silence them, but could stop the AppImage starting on a system without
  it.
  **Layman:** Starting the AppImage from a terminal prints font warnings. They are harmless: the same fonts are chosen.
  Kind: fix.
  Source: in-session-2026-12-23.

### Promised features not yet built

The docs promise these; the user ruled 2026-11-30 to build them rather than drop
the promise.

- ✅ [PERC-0109] **Build "Save current as new layout…" and "Manage layouts…" in the tray Layouts menu.**
  Promised: docs/09-layouts-profiles.md §"Save current as layout" (the
  steps it lists), docs/08-ui.md §Menu structure (both entries).
  Verified: no such action in src/perch/ui/tray.py build_tray_menu;
  layouts can only be typed in Settings -> Layouts. Manage layouts =
  OpenConfigDialog("layouts"). User ruling 2026-11-30: build it.
  Records: verify-delivery, review-code lane 11 (HIGH, tray.py:83).
  Shipped 2026-12-08 in 68546d9: tray Layouts menu has Save current as
  new layout… (captures the managed main windows, opens Settings →
  Layouts pre-filled after a name prompt; user chose this over a TOML
  preview) and Manage layouts…; docs/09 and docs/08 updated.
  **Layman:** You will be able to save where your windows are right now as a named layout, straight from the tray.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui, core.

- ✅ [PERC-0110] **Build "Revert layout" for the current activation.**
  Promised: docs/09-layouts-profiles.md "Revert layout" (held in RAM
  within the same activation, dropped on quit). Verified: no revert
  action in tray.py and the reducer keeps no pre-activation geometry.
  Remedy: record each moved window's prior geometry on ActivateLayout;
  a tray action restores them. User ruling 2026-11-30: build it.
  Records: verify-delivery.
  Shipped 2026-12-08 in 68546d9: an activation notes each window it
  moves; Layouts → Revert layout puts them back and switches the layout
  off (user's choice 2026-12-08); docs/09 §Revert layout.
  **Layman:** After applying a layout you will be able to put your windows back where they were.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui, core.

- ✅ [PERC-0111] **Build "Name this profile…" so Perch fills in the monitor topology itself.**
  Promised: docs/09-layouts-profiles.md §Profiles (current topology at
  the top, a Name this profile… button, "The user does not type a
  topology key"). Verified: ProfilesPage has a free-text topology
  QLineEdit (src/perch/ui/dialog.py ~1499) and save is refused until
  it is typed. Remedy: button that reads the live topology from the
  backend's outputs. Also update docs/08-ui.md §Profiles.
  Records: verify-delivery, review-code lane 10 (low).
  Shipped 2026-12-08 in 726c6e8: Profiles shows the live topology
  (re-read once output signals settle) with Name this profile…; topology
  is read-only and Add profile is gone; docs/08 and docs/09.
  **Layman:** Creating a monitor profile will no longer need you to type a cryptic monitor code by hand.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0112] **Add "Log verbosity (Info / Debug)" to Settings → General.**
  Promised: docs/08-ui.md §Sections item 1. Verified: GeneralPage
  (src/perch/ui/dialog.py 228-237) has no such control, and the
  config schema has no log-level key. Needs a [general] key (config/
  schema + edit.apply_general), the combo, and applying it to the
  root logger on save. Records: verify-delivery, review-code lanes 10
  and p6.
  Shipped 2026-12-08 in 726c6e8: [general] log_level (info/debug), the
  General combo, applied at startup and after each save; PERCH_DEBUG
  only raises it; docs/02 §Log file.
  **Layman:** You will be able to turn on detailed logging from the settings window instead of the command line.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui, config.

- ✅ [PERC-0113] **Add the "Open config folder" button to Settings → General.**
  Promised: docs/08-ui.md §Sections item 1; docs/02-state-format.md
  (the location is shown via this button). Verified: absent from
  GeneralPage (src/perch/ui/dialog.py 228-237); the tray already has
  Open config folder (tray.py OpenUrl intent) to reuse. Records:
  verify-delivery, review-code lanes 10 and p6.
  Shipped 2026-12-08 in 726c6e8: General has Open config folder, through
  the tray's opener (now hostenv.open_in_file_manager).
  **Layman:** A button in the settings window will open the folder where Perch keeps its settings file.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0114] **Open Settings with an error banner when config.toml fails to parse at startup.**
  Promised: docs/08-ui.md:344 (parse errors at startup open the dialog
  with a banner). Verified: with no .bak, src/perch/__main__.py ~170
  catches ConfigError, prints to stderr and exits 1. Remedy: start on
  in-memory defaults without writing, open ConfigDialog with a banner
  naming the error (dialog needs a banner slot), keep the bad file.
  Core is __main__/app plus dialog, so area D files it whole; the
  loader is unchanged. Records: verify-delivery.
  2026-12-04: the banner should also list Config.warnings, the entries
  skipped at load for an empty name (PERC-0161).
  Shipped 2026-12-08 in 726c6e8: with no loadable config or backup Perch
  runs on in-memory defaults, writes nothing, and opens Settings
  read-only with the error; Settings lists skipped entries
  (Config.warnings) and opens at startup while any exist; docs/08
  §Validation and error surfacing.
  **Layman:** If your settings file gets damaged, Perch will open and tell you what is wrong instead of silently failing to start.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui, app, config.

- ✅ [PERC-0115] **Hotkeys page: add "Load suggested bindings" and grey out rows on backends that cannot register hotkeys.**
  Promised: docs/08-ui.md §Hotkeys (Load suggested bindings; UI
  explains when can_register_hotkeys is False), security-standards.md
  §Global hotkeys. Verified: HotkeysPage (src/perch/ui/dialog.py
  ~2108-2180) has neither and holds no backend reference. Depends on
  the hotkey wiring/KGlobalAccel fix area B files. Also fix the
  module docstring dialog.py:15 ("re-registers on save"). Records:
  verify-delivery, review-code lane 10.
  Shipped in a0f4b10. User decision 2026-12-04: a built-in snap gets a
  hotkey through a hotkey-only [snaps."<name>"] entry; its shape stays
  the built-in. Suggested set uses Meta+Ctrl+Alt (checked free on Plasma
  6.8, 2026-12-04).
  **Layman:** The hotkeys page will offer a ready-made set of shortcuts and tell you when your desktop cannot use them.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: ui.
  Blocked-by: PERC-0218.

- ✅ [PERC-0218] **Wire up snap hotkeys: register saved bindings with the backend and run the snap when one fires.**
  Promised: README:94, docs/00, docs/05 §Hotkeys, docs/08 §Hotkeys.
  Verified: nothing in src/perch outside backend/ calls register_hotkey
  or connects hotkey_fired (mock spy: 0 calls; live X11 and KWin: no
  binding). Build: register [snaps.*].hotkey at startup and on save
  (unregister removed ones), route hotkey_fired to _snap_active_window,
  surface BackendUnsupported. Needs the provider fixes PERC-0187..0189.
  UI half: PERC-0115. CHANGELOG 1.2.0 PERC-0047 and 1.0.0 claims
  follow. Records: verify-delivery, review-ledger, review-code
  synthesis.
  Shipped in a0f4b10. src/perch/core/hotkeys.py registers snap hotkeys
  at startup and after every save.
  **Layman:** The hotkeys you set in Settings will actually move your windows.
  Kind: feature.
  Source: document-verify-delivery-2026-11-30.
  Lanes: app.
  Blocked-by: PERC-0187, PERC-0188, PERC-0189.

- ✅ [PERC-0228] **Decide whether to build or withdraw the documented X11 window-manager workarounds.**
  No code for: i3 tiled-window skip (x11/backend.py capability notes,
  docs/04 §WM quirks, x11-checklist); Steam _NET_WM_STATE filter
  (identity.py module docstring and read_window_info docstring;
  read_window_state maps missing → NORMAL); Electron WM_CLASS retry
  (5 over ~2 s); Openbox 50 ms geometry retry. Decision needed: build
  each (live WM to test) or remove the claims from notes, docstrings,
  docs/04 and the checklist. Records: review-code 08 H3, M5;
  readability 08.
  User decision 2026-11-30: build all four (i3 tiled skip, Steam state
  filter, Electron WM_CLASS retry, Openbox geometry retry); test each
  under a headless display running that WM.
  Shipped in 23ae10e. Built: Electron late WM_CLASS hold-back (5 re-reads over ~2 s),
  Steam geometry filter until _NET_WM_STATE (2 s cap), i3 tiled skip plus
  client-corner placement for floating windows (found live). Openbox map
  race was already handled in batch 8 by the _NET_FRAME_EXTENTS re-read;
  unit test locks it. Live tests under Xvfb+i3 and Openbox.
  **Layman:** The X11 manual promises special handling for i3, Steam, Electron and Openbox that Perch does not actually do.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0239] **Build or drop the promised yellow warning for a monitor that is not connected.**
  docs/08-ui.md §Validation and error surfacing says typing a monitor
  that names an output not present (e.g. monitor = "DP-5") shows a
  yellow warning icon. Nothing builds it (found 2026-12-07 while building
  PERC-0043). Decide: build it in the apply editor (src/perch/ui/widgets/
  apply_editor.py) against the backend's outputs, or remove the line.
  Shipped 2026-12-23: c2bea8c. Limit: the warning does not refresh in an
  editor that is already open when a monitor is unplugged.
  **Layman:** The manual promises a warning sign for a screen name Perch cannot see, but no such sign exists.
  Kind: doc-fix.
  Source: perc-0043-build-2026-12-07.
  Lanes: ui.

### Tests

- ✅ [PERC-0195] **Keep the live KWin tests out of the real KWin scripts folder.**
  HIGH. tests/backend/kwin/test_live_kwin.py:57 and every live
  KWinBackend(...): no fixture sets XDG_DATA_HOME or
  PERCH_KWIN_SCRIPT_TARGET, so ensure_installed writes
  ~/.local/share/kwin/scripts/org.milnet01.perch whenever the checkout's
  script differs (verified). Fix: temporary XDG_DATA_HOME for both the
  backend and the virtual KWin. Records: review-tests L1, check-code.
  Fixed 2026-11-30 (cc2f8bd): virtual KWin and backend share a temporary
  XDG_DATA_HOME; new test checks the script lands there.
  **Layman:** Running the KDE tests can overwrite the Perch add-on installed in your own desktop.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0196] **Make the live KWin tests reliable: one backend start per process, and wait on signals not sleeps.**
  4 of tests/backend/kwin/test_live_kwin.py fail with ScriptReady timeout;
  each passes alone; 9 back-to-back Perch processes all start (check-code
  diagnosis). Cause: module-scoped virtual_kwin_session with repeated
  start()/stop() in one process. Also fixed sleeps decide outcomes at :228
  (1 s), :337-344, :356. Fix: a subprocess per backend start, or one shared
  backend; poll against deadlines. Records: check-code, review-tests L1.
  Fixed 2026-11-30 (cc2f8bd): each live scenario runs in a fresh Python
  process; outcomes polled against deadlines. Red: 5 of 8 failed on
  3.14; green: 9 passed on 3.12, 3.13, 3.14.
  **Layman:** Four KDE tests fail at random, so nobody can tell from them whether the KDE support works.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0197] **test_windows_pane: make the save-flush and button tests able to fail.**
  HIGH tests/ui/test_windows_pane.py:257 test_commit_schedules_state_flush
  passes with mark_dirty a no-op (probe): record_window already dirtied the
  store. Fix: clear the flag before commit() or record mark_dirty calls.
  MEDIUM :223, :238, :296 call _on_* slots directly, so a dropped
  clicked.connect passes; use button.click(). Record: review-tests L7.
  Shipped 2026-12-23: 36df987.
  **Layman:** Some Settings tests would still pass if the buttons or the save stopped working.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0198] **KWin unit tests: match the expected error and check real booleans.**
  - tests/backend/kwin/test_backend.py:76, :84 bare
    pytest.raises(BackendUnavailable) also passes on the later bus failure;
    add match= for the session check.
  - test_protocol.py:45 dict equality treats 1 == True; assert `is True`.
  - test_bus_name.py:56 readline() with no deadline can hang; :58/:76 leave
    sdbus's default bus on a dead daemon; save and restore it.
  MEDIUM/LOW. Record: review-tests L1.
  Shipped 2026-12-23: 66d6e54.
  **Layman:** A few KDE tests pass for the wrong reason.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0199] **X11 tests: a keysym-aware hotkey stub and a real reset control for the session display test.**
  tests/backend/x11/test_hotkeys.py:135 _StubDisplay.keysym_to_keycode
  ignores the keysym, so swapped Num_Lock/Scroll_Lock passes; map keysym
  to keycode. tests/backend/test_session_display.py:63 fixed 0.2 s sleep
  decides whether a server reset is seen; add a positive control against an
  Xvfb without -noreset. MEDIUM. Record: review-tests L2.
  Shipped 2026-12-23: fd41ccd.
  **Layman:** Two X11 tests can pass even if the code they guard is wrong.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0200] **Compliance suite: check real windows on X11, keep x11 off the real display, and run the stub backends.**
  tests/backend/test_compliance.py:63 [x11] gets an empty list under
  pytest-xvfb (probe), so shape checks never run. tests/backend/conftest.py
  host_backends adds x11 whenever $DISPLAY is set, so without pytest-xvfb
  it runs on the real display. Stubs never join (is_available false), yet
  docs/06 says every backend must pass. Fix: spawn a window or skip with a
  reason; require the xvfb display; fake transports for stubs. Records:
  review-tests L2, verify-delivery lane 7.
  Fixed 2026-11-30: x11 joins only on pytest-xvfb's display and its
  empty shape check skips with a reason (fd49d82); sway, hyprland and
  mutter join on every host through fake transports in
  tests/backend/fakes/. Their command tests still run on the mock only.
  Found PERC-0236 (Sway list_outputs), held as a strict xfail.
  **Layman:** The shared backend test never really checks X11 windows or the GNOME, Sway and Hyprland backends.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0201] **Settings dialog tests: assert what their names promise.**
  - tests/ui/test_import_export_pane.py:190 "resets pending state" checks
    one button; also assert cancel disabled and pending path/text cleared.
    :72 promises instruction text, checks buttons; :141 "atomically"
    never checked.
  - test_dialog_keyboard.py:94-117 walks nextInFocusChain(); drive real Tab.
  - test_key_capture.py:80/:102 `event.isAccepted()` proves nothing (the
    accel() check does); drop it or ignore() first.
  MEDIUM/LOW. Record: review-tests L6.
  Shipped 2026-12-23: 2f38494.
  **Layman:** Some Settings tests check less than they claim.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0202] **Core tests: compare full values and use window types that reach the check under test.**
  - tests/core/test_layouts.py:55, test_snaps.py:25 isinstance(...,
    PercentGeometry) only; compare the value with pytest.approx.
  - test_reducer.py:868 MENU/SPLASH cases exit via is_builtin_excluded
    before the main-window check (Reducer._remember); use non-excluded types.
  - test_engine_performance.py:169 wall-clock ceiling adds no detection
    beyond the call count; drop it.
  LOW. Record: review-tests L3, L4.
  Shipped 2026-12-23: 035f56e.
  **Layman:** A few rule-engine tests check only the type of a result or never reach the code they name.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0203] **Isolate three tests from the developer's real session.**
  - tests/test_exit_watchdog.py:17 the timer runs a real logging.shutdown()
    in the pytest process; patch perch.__main__.logging.shutdown too.
  - tests/ui/test_tray_icon_states.py:93, :126 read host icons (this host
    has Perch's installed); point XDG_DATA_HOME/DIRS at tmp only.
  - tests/test_autostart.py:379 no tmp XDG_CONFIG_HOME; add it and assert
    not xdg_is_enabled().
  MEDIUM/LOW. Record: review-tests L5, L7.
  Fixed 2026-11-30 (3224a98): logging.shutdown patched; icon tests use
  tmp XDG data dirs only; autostart routing test takes xdg_env and
  asserts no file written.
  **Layman:** A few tests touch your real logging, icons or start-at-login setting.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0204] **Add end-to-end tests for the delivered features verify-delivery found untested.**
  No test covers (verify-delivery 2026-11-30): KWin restore-on-reopen end to
  end (reducer + live KWin); restart round trip; profile re-selection via
  the signal/debounce path; --debug; cold --settings; exit watchdog firing
  in a real process; shipped translations load. Regression tests for
  other open fixes (hotkeys, X11 untyped windows, Plasma 5 refusal, config
  banner, tray snap, (none), live import) ride with those items.
  Shipped 2026-12-23: 8c35da7.
  **Layman:** Several features that work today have no test that would catch them breaking.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- ✅ [PERC-0237] **Stop the live KWin fixture leaking D-Bus-activated services.**
  tests/backend/kwin/conftest.py starts a private dbus-daemon with the
  default session config, so it activates xdg-desktop-portal and
  ksecretd. Teardown stops only dbus-daemon and kwin_wayland; the two
  activated services outlive the run (seen 2026-11-30: one pair per
  pytest -m kwin run, 16 pairs from one session, stopped by hand).
  Fix: a bus config with no service directories, or reap the activated
  services at teardown; then prove no process with the run's bus
  address survives it. Batch 17.
  2026-12-04: seen again. A live-KWin test run left
  xdg-desktop-portal-kde and ksecretd running after pytest exited; they
  held the runner's stdout pipe open, so a piped command never finished.
  Shipped 2026-12-23: a29b3fa, the live KWin tests now use their own
  config folders and stop their private bus.
  **Layman:** Each run of the KDE tests leaves two background programs running until you log out.
  Kind: test.
  Source: review-test-2026-11-30.
  Lanes: tests.

- 🚫 [PERC-0254] **The live GNOME test may leave services running after it ends.**
  PERC-0237 fixed this for the KWin fixture. Check the GNOME one the
  same way: list private-bus processes before and after a run.
  Measured 2026-12-23: a full pytest -m gnome run started 188 processes
  on its private runtime folder, and none was left when it ended. No
  change needed. A run sometimes leaves one empty folder (pt*/doc) in
  $XDG_RUNTIME_DIR, which goes at logout.
  **Layman:** A developer test may leave small background programs running.
  Kind: test.
  Source: in-session-2026-12-23.

### Speed and memory

- ✅ [PERC-0139] **Free the Settings window and its sub-dialogs when they close.**
  MEDIUM, unmeasured. app.py:563-567 deletes the old ConfigDialog only
  on the next open; WindowsPage stays connected to 4 backend signals
  (dialog.py:422-425) and updates a hidden table per event
  (windows_model.py:144, linear index). EntryEditorDialog (dialog.py
  1251/1263/2075/2086) and SetupWizard (onboarding.py:372) are parented
  and never deleted; setModel per click leaves selection models
  (:1097, :1617). Remedy: WA_DeleteOnClose / deleteLater; reuse one
  model. Records: review-code p2, p6, p7 (cross-lane theme).
  Shipped 2026-12-08: Settings sets WA_DeleteOnClose; the rule, entry
  and override editors and the setup wizard are freed after use; the
  Layouts and Profiles pages keep one table model each.
  **Layman:** After you open Settings once, Perch keeps it alive in the background and keeps doing work for it all session.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0140] **Cut the avoidable Settings costs: theme reapply, live column refit, commit loops.**
  Unmeasured; measure before and after. theming.py:134 rebuilds Fusion
  + palette on every save even when the theme is unchanged (early
  return on same theme). dialog.py:371 ResizeToContents on the live
  Windows table re-measures per event (fit once). :806/:922 set(deleted)
  rebuilt per iteration. :1355 every layout's entries rewritten on any
  edit. Open-time double parse (:2508, P4): measure first. Records:
  review-code p6, p7.
  2026-11-30 (area B) adds app.py: _apply_saved_config (:125) re-syncs
  autostart on every save even when start_at_login is unchanged (on
  Flatpak a portal call), and _on_saved (:581) re-reads and re-validates
  config.toml right after the dialog wrote it. LOW, unmeasured. Records:
  review-code p2.
  Shipped 2026-12-08, measured offscreen: unchanged theme 9.2 ms to
  ~0; a window move in the live table 5.6 ms to 0.014 ms; a Layouts save
  (30x10) 40 ms to 0.3 ms, keeping untouched layouts' comments;
  autostart syncs only when Start at login changed. The open-time extra
  parse (~8 ms) and post-save re-read (~8 ms) were measured and left.
  **Layman:** Clicking Apply in Settings does more redrawing and work than it needs to.
  Kind: optimize.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0154] **Stop a slow title pattern costing 50 ms again on every window event.**
  core/matching.py ~:169: a timed-out search caches only the warning, so the
  same pattern burns 50 ms per title event and per window in an apply pass;
  no total budget per evaluation. Remedies differed: disabling the pattern
  changes what it matches; memoise (pattern, title) -> timed out, or cap per
  evaluation. UNMEASURED; harness tests/core/test_engine_performance.py.
  Records: review-code 02 (L), perf p1 (M).
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** One badly written title rule can make the desktop stutter each time a window title changes.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0155] **Make an apply pass linear in open windows.**
  core/reducer.py: _is_first_of_app scans windows per window, twice per
  pass (N^2, ~:232); has_last_seen (incl. that scan) is computed before
  evaluate and discarded on CHANGED or a rule/layout match (~:192);
  engine.py layout_entry_index scans every entry and is rerun for losers.
  Fix: one identity->first-window map per pass; compute lazily; scan
  reversed. Rename has_last_seen (it means record AND first of app) in
  reducer and engine. UNMEASURED. Records: perf p1 (M, L, L), readability 01
  (Q3).
  Shipped 2026-12-04: first-of-app computed once per pass;
  layout_entry_index scans from the end; has_last_seen renamed
  owns_last_seen. A test bounds compute_identity calls per pass
  (200 windows: 40800 calls before, linear after). Wall time not
  measured.
  **Layman:** Docking a laptop with many windows open makes Perch pause the desktop longer than it needs to.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- 💭 [PERC-0156] **Measure, then consider overlapping per-window backend calls in an apply pass.**
  MEDIUM, UNMEASURED. core/reducer.py apply pass awaits up to 3 backend round
  trips per window in series. Decision after measuring (dbus-monitor during a
  reapply): asyncio.gather per-window _execute needs _remember order and the
  abort-on-topology rule kept (PERC-0130). Large effort. Records: perf p1.
  2026-12-04: measurement not taken. A headless run against the private
  test KWin hung: it left xdg-desktop-portal-kde and ksecretd running on
  the private bus, holding the output pipe (PERC-0237), and the result
  was lost. Measure after PERC-0237 is fixed. Stays considered.
  **Layman:** Placing many windows at once happens one window at a time, which may be slow on dock.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- 💭 [PERC-0157] **Move config.toml's fsyncs off the thread that runs the tray.**
  MEDIUM, UNMEASURED. config/writer.py:76 and :91 fsync file and directory
  on the shared Qt/asyncio thread (Apply/OK, import, first-run seed). Keep
  both fsyncs (docs/02 §Atomic writes); run atomic_write in an executor and
  emit saved on completion. Measure with strace -T -e fsync. Records: perf p2.
  Parked 2026-11-30 (user decision): measured atomic_write at median 8.6
  ms, max 9.7 ms over 30 writes on idle btrfs /home. Revisit if a freeze
  is reported under heavy disk load.
  **Layman:** Clicking Apply in Settings can freeze the tray and window handling while the disk catches up.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0181] **Measure, then stop the pre-push gate repeating interpreter-independent work.**
  local_CI.sh:201 runs the matrix serially; :207-208 ruff, mypy (pinned
  py3.12) and the lockstep run per interpreter, forced by
  tools/ci_lockstep_check.py:176; :208 cold mypy/ruff caches in the
  throwaway worktree; :164 `npm ci` every hooked push; :196 three
  `uv pip install -e`. UNMEASURED: time ./local_CI.sh on a quiet machine
  first. Change ci.yml with local_CI.sh. MEDIUM. Records: review-code p8, p9.
  Shipped 2026-12-23: f6688e6, a lint job runs ruff, mypy and the audits
  once.
  **Layman:** Every push waits for the same checks to run three times when once would do.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0225] **Stop the X11 backend re-reading every window property on each event.**
  x11/backend.py: _on_property_notify calls read_window_info (~13
  round-trips) for every PropertyNotify with no event.atom filter
  (incl. _NET_WM_USER_TIME); _on_configure_notify re-reads all
  properties per drag step though it compares only geometry/monitor/
  desktop; list_windows reads ~13 per window on the UI thread;
  UnmapNotify on any root child reconciles. Fix: filter atoms, read
  only geometry on configure, serve list_windows from _info_cache,
  skip unmaps of unknown windows. Measure first (xtrace/py-spy).
  HIGH. Records: review-code Set B p5.
  Shipped in 70e9fb7. Measured on Openbox, X requests: 40 moves
  480 -> 120, 40 title changes 2184 -> 1120, list_windows 22 -> 0.
  **Layman:** On X11, Perch does far more work than needed every time any window changes, costing CPU and battery all day.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: x11.

- ✅ [PERC-0226] **Cut process starts and full refetches in the Hyprland and Sway backends.**
  hyprland/backend.py: a hyprctl -j clients process per socket2
  event incl. activewindow/v2 (not a Perch event); workspace events
  spawn two hyprctl whose result nobody reads; set_geometry runs up
  to four dispatch processes then a full list_windows (O(N²) on
  Reapply); sway/backend.py set_geometry re-primes the whole tree.
  mutter/backend.py _windows grows and is never read. Fix: coalesce,
  drop activewindow, hyprctl --batch, refetch once per batch, drop the
  dict. MEDIUM. Records: review-code Set B p5.
  Shipped in 294a586: Hyprland coalesces, ignores focus/workspace
  events, one hyprctl --batch per call, no refetch; Sway drops the
  re-prime after; mutter _windows dropped.
  **Layman:** On Hyprland and Sway, Perch starts extra helper programs on every focus or workspace change.
  Kind: perf.
  Source: review-codebase-2026-11-30.
  Lanes: hyprland, sway, mutter.

- ✅ [PERC-0230] **Measure, then cut the KWin path's per-event and idle work.**
  Unmeasured; measure first (py-spy, heaptrack on kwin_wayland).
  main.js:155 new QTimer per drag frame; :174 findWindow scans the
  whole list per op; :164 properties undebounced, full snapshot per
  caption change; :467 desktop switch sends OutputsChanged -> a
  discarded queryOutputs (backend.py:706); :445 ~5 s idle heartbeat vs
  'zero wakeups' comment (:6). backend.py:700 window_changed not
  deduped; :773 subscribes to all NameOwnerChanged; :513 extra round
  trip; service.py:287 one command per poll cycle; backend/__init__.py
  :99 imports every backend to probe. Records: review-code p3, p4.
  Shipped 2026-12-04 (b051a37), measured by counts: a 20-frame drag made
  20 QTimers, now 0 new (one per window); 10 title changes sent 10
  reports, now 1; a desktop switch sent OutputsChanged and a discarded
  queryOutputs, now nothing; repeated property reports dropped. Left as
  is, measured: NameOwnerChanged arrives about once a second on this
  desktop (36 in 30 s, 2026-12-04); probing backends at start costs about
  75 ms once (kwin 48 ms, x11 25 ms imports); one command per poll costs a
  round trip of p50 138 us (SPIKE_RESULTS.md); the set_geometry refresh
  runs only for an unknown monitor. findWindow's scan was not measured.
  **Layman:** Perch and KWin may do more work than needed while you drag windows or switch desktops.
  Kind: optimize.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

### Readability and dead code

- ✅ [PERC-0141] **Remove the drifted copies in the Settings dialog code.**
  dialog.py:874-890 ExclusionsPage._repopulate copies summarise_match
  and omits pid (a pid-only exclusion shows "<empty>"): call
  summarise_match. Profile rebuilt field by field at 4 sites (~1701-
  1761), Layout at 3 (1157/1216/1230): use replace(). Delete-renumber
  logic in 3 commit()s with different failure policy: one helper.
  geometry_editor.py:137-161 uses combo index: findData. Records:
  readability lane 10, check-code clone list.
  Shipped 2026-12-08: exclusions use summarise_match (pid shows);
  replace() for Layout and Profile; one delete_originals helper;
  GeometryEditor picks its mode by data.
  **Layman:** Copied code in Settings has drifted; one result is an exclusion matched only by process id showing as empty.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0142] **Correct the false or stale comments and docstrings in src/perch/ui.**
  Comment-only. dialog.py: 15 (hotkeys re-register), 167/2328/2445
  (late-import reasons), 2193 (_load_and_validate, Export), 2475
  (lazily), 5/180 (four toggles), 818/1169 (history), 1317, 959. key_
  capture.py 52/110-117; widgets/__init__.py:13; match_editor.py:10;
  entry_editor.py:210; onboarding.py:19 + ui/__init__.py:5 (backend
  imports); rules_model.py:4/8 (shallow, must stay); windows_model.py
  :145 range; tray.py:4, :153; theming.py:20; icons.py:88; sni_probe
  :99. Records: readability lanes 10/11.
  Shipped 2026-12-08: the listed comments corrected; dialog.py's late
  imports moved to the top.
  **Layman:** Several notes in the settings code describe things it does not do, which would mislead the next person to change it.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0143] **Make a forgotten intent handler a type error, not a silent no-op.**
  HIGH (readability). intents.py:6 says mypy --strict catches a
  forgotten branch; app.py _handle_intent's match has no
  `case _: assert_never(intent)` (no assert_never in src). Remedy: add
  it in app.py and name the handler in the intents.py docstring.
  Records: readability lane 11 + §3.
  Shipped in 6698bf5. assert_never added; proven with mypy on a probe
  intent (passes on HEAD before, rejected after).
  **Layman:** A new tray command that nobody wires up would silently do nothing instead of being caught.
  Kind: review-fix.
  Source: review-codebase-2026-11-30.
  Lanes: ui, app.

- ✅ [PERC-0144] **Drop or use the UI widget signals nothing in Perch connects.**
  LOW. MatchEditor.valueChanged/validityChanged, GeometryEditor.
  valueChanged, HotkeyEdit.accelChanged and MatchEditor.is_valid are
  connected only in tests (grep of src). Also rules_model.__all__ omits
  summarise_match/summarise_apply (imported by dialog.py:101); a
  function-local import at windows_model.py:139. Records: readability
  lanes 10/11.
  Shipped 2026-12-08: the four unconnected signals and
  MatchEditor.is_valid removed; rules_model exported summarise_*
  (since moved to ui/summaries.py).
  **Layman:** Some settings-widget code is only used by tests, not by Perch itself.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0145] **Decide whether to split src/perch/ui/dialog.py into one module per page.**
  Decision needed: 2753 lines mixing the live WindowsPage with the
  TOML-editing pages. Split is pinned by docs/08-ui.md file list and
  docs/ui-standards.md (dialog.py holds every page), so both docs
  change with it. Also: move summarise_* out of rules_model.py.
  Records: readability lanes 10 (Q2 lead) and 11.
  User decision 2026-11-30: split dialog.py into one module per page, as
  the last Settings batch after its bug fixes and features land; update
  docs/08-ui.md and docs/ui-standards.md with it.
  Shipped 2026-12-08: dialog.py holds the window; each page is in
  src/perch/ui/pages/<section>.py, shared helpers in pages/shared.py,
  summarise_* in ui/summaries.py. docs/08-ui.md and docs/ui-standards.md
  changed with it.
  **Layman:** The settings window's code is one very long file; splitting it would make changes safer.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: ui.

- ✅ [PERC-0158] **Give a decision's origin a structured field instead of parsing "layout:" back out of a string.**
  MEDIUM. engine.py builds ApplyActionDecision.source as free text;
  reducer.py reads it back with startswith("layout:") in
  _layout_entry_losers and _execute. Add a kind field, keep the string for
  logs. Also engine.py:50 comment says rule:<index>; _rule_source makes
  rule:[<index>]. Records: readability 01 (M, L).
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** Tidy how Perch tracks where a placement came from, so a small change cannot quietly break layouts.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0159] **Correct the misleading comments and names in the core engine files.**
  LOW/MEDIUM, readability 01, all confirmed: reducer.py:5 calls the state
  store pure; :178 does not say why a paused decision is not recorded; :292
  hard-codes 300 ms (it is topology_debounce_seconds); :731 trampolines give
  "tidy" as the reason. state_store.py:200 and load()'s log say only
  "newer" (also latches on StateMigrationError). actions.py:9 says
  resolution lives in the reducer (it is resolver.py); actions._resolve_monitor
  clashes with resolver._resolve_monitor; actions.MONITOR_KEYWORDS (:106) has
  no reader (dead).
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** Several notes in Perch's core code describe it wrongly, which would mislead the next person to change it.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0160] **Share the layout and rule parsing pieces that are copied by hand, and fix their stale comments.**
  readability 02 + review-code 02, confirmed: the five action keys are
  hand-listed at layouts.py:133, :156 and actions.py:138 (M); the empty-match
  guard is copied at rules.py:96, layouts.py:147, exclusions.py:73,
  ui/entry_editor.py:221 (L); parse_layout_window only forwards to
  _parse_window (L; edit.py:284 docstring); layouts.py:9 docstring says focus
  preference is unimplemented (reducer does it) (L); layouts.py:130 calls the
  flat entry shape a "doc-sample convention" (L); profiles.py:59/:74 say
  sorted by output name, the code sorts whole segments (keep code; L).
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** Parts of the rule and layout checking are written out several times, so a future change could fix one copy and miss another.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0161] **Decide whether empty names in rules and profiles are errors, then read them through one helper.**
  readability 02 (M x2 + lead). The optional-string check is copied six
  times beside matching.opt_str (rules.py:84, :131-142, layouts.py:94-99,
  profiles.py:124-129, snaps.py:70-77) and copies disagree on "": rule name,
  context.profile/layout and default_layout accept it. matching.py:184 says
  "rejected everywhere". Decision: rejecting "" makes some existing configs
  fail to load. Then route all through opt_str and fix the comment.
  User decision 2026-11-30: an empty name is a warning, not a load
  failure. Skip only that entry, keep the rest of the file, and show the
  warning in Settings naming the entry.
  Shipped in 1eb21f9 (2026-12-04). Core part: entry skipped, warning
  logged and kept on Config.warnings. Showing it in Settings rides with
  PERC-0114.
  **Layman:** A rule with an empty profile or layout name loads fine but can never fire, and nothing warns you.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: core.

- ✅ [PERC-0162] **Tidy the config package: derive the [general] key lists, delete dead code, and fix its docstrings.**
  readability 03 + review-code 03, confirmed: [general] keys hand-kept in
  five places (schema.py:96-120, dataclass, apply_general) and
  _GENERAL_BOOL_KEYS (edit.py:51) is dead and drifted (M; update the
  docs/08-ui.md touch-point list with it); VALID_THEMES typed thrice (L);
  _layout_table create branch dead (L); rename_profile has no src caller and
  duplicates set_profile_field (L; docs/08-ui.md:294 names it); docstrings
  wrong at edit.py:10, :20-21, :527, schema.py:5-14, loader.validate_text
  raises (L); schema.py:199 defaults absent version to current, loader.py:53
  to 1 (L, both records).
  Shipped in 1eb21f9 (2026-12-04).
  **Layman:** Clean up Perch's settings code so adding a new setting needs one change instead of five.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0163] **Share one reorder helper across rules, exclusions and layout entries.**
  MEDIUM. config/edit.py reorder_rules (107-121), reorder_exclusions
  (152-165), reorder_layout_entries (424-438) repeat validate, snapshot,
  delete-all, re-append; a past trivia fix is recorded on one. Extract
  _reorder_in_place. While there, time it at 100/500/1000 rules: del aot[0]
  n times may be quadratic (perf p2, L, UNMEASURED). Records: readability 03,
  perf p2.
  Shipped in 1eb21f9 (2026-12-04). Measured linear: reorder of
  100/500/1000 rules took 1.1/5.7/11.2 ms.
  **Layman:** Reordering rules is written three times; one shared piece would keep comments safe in all three.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: config.

- ✅ [PERC-0182] **Correct the stale and false comments in the packaging scripts.**
  - packaging/submit/obs.sh:3 and :164 name a _service/source service that
    does not exist; :22-23 says it creates the project (:100-104 exits);
    :25-40 history; :50 names only ~/.oscrc; :114 "cannot disagree".
  - packaging/rpm/perch.spec:13 "_service file next to this spec"; :60-62
    history.
  - packaging/aur/perch-git/PKGBUILD:51-52 "pre-v0.1.0" history.
  - packaging/appimage/build.sh:115-117 says three library paths match;
    entrypoint.sh:19 and harvest-libs.sh:46 differ.
  Records: review-code lane 12, readability lane 12.
  Shipped 2026-12-23: 56e5c6a.
  **Layman:** Notes inside the packaging scripts describe steps that no longer exist, which misleads whoever maintains them.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0183] **Check the hand-kept dependency floors and install lists across the four packages.**
  Runtime floors live in pyproject.toml:28-32, packaging/aur/PKGBUILD:15-23,
  perch-git/PKGBUILD:20-28 and perch.spec:80-94; they diverge (pyproject
  `qasync>=0.28,<1`, packaging `>=0.28`). The data-file install list is
  kept in both PKGBUILDs, perch.spec and the Flatpak manifest. Fix: a
  lockstep check like tools/version_lockstep_check.py. MEDIUM. Record:
  readability lane 12.
  Shipped 2026-12-23: 437b357, tools/packaging_lockstep_check.py.
  **Layman:** The same package list is copied into four packaging files and has already drifted.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: packaging.

- ✅ [PERC-0184] **Mark the KWin IPC spike as a frozen snapshot and fix its memory figure.**
  experiments/kwin_ipc_spike/host.py:81-101 long-poll server has drifted
  from src/perch/backend/kwin/service.py with no note saying it is frozen;
  harness.py:10-11 says results land in SPIKE_RESULTS.md (it prints JSON);
  harness.py:156-157 self_rss_mib returns peak ru_maxrss beside KWin's
  current RSS. Also tools/vulture_whitelist.py service.py line numbers are
  stale. LOW. Records: review-code lane 13, readability lane 13.
  Shipped 2026-12-23: 630148a.
  **Layman:** An old experiment's notes and one of its numbers could mislead anyone who reuses it.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: tooling.

- ✅ [PERC-0227] **Correct stale X11 and GNOME-extension comments and merge duplicated X11 helpers.**
  x11/backend.py: cache comment claims it saves round-trips (it does
  not); output snapshot built twice (list_outputs vs
  _on_randr_debounce_fired, differing errors); window lookup preamble
  x4 → _require_window; method list_outputs shadows module function;
  target_x/y aliases. x11/geometry.py docstring and x11/__init__.py
  claim frame-extent subtraction / read_client_area; identity.py step
  7 comment and del atoms (name PERC-0074). x11/hotkeys.py "grab four
  times" (up to eight). extension.js header and _getSettings comment
  point at per-GNOME branches/schema that do not exist. LOW-MEDIUM.
  Records: readability 07, 08; review-code 08 low.
  Shipped in 70e9fb7. Comments fixed; _require_window,
  _snapshot_outputs and _subscribe merge the duplicates; the outputs
  module is imported as _outputs; extension.js comments fixed.
  **Layman:** Some code comments in the X11 and GNOME parts describe behaviour that does not exist, misleading whoever fixes them next.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: x11, mutter.

- ✅ [PERC-0231] **App shell: correct false comments, share the background-task helper, and split main().**
  LOW-MEDIUM, confirmed. False: autostart.py:314 and app.py:445 'before
  the loop runs'; app.py:557 'reused'; :672 'alias'; :661 '--version
  fast path'; :408 tray conditional; :260 'existing callers';
  autostart.py:46 'match Name'. Names: _maybe_show_appindicator_hint
  (:66, del parent), _handle_sigint (:459, SIGTERM too), root in
  logging_setup.py:34. app.py:322 shadowing local import. Copies:
  spawn-and-keep-task x4 (only app.py logs); desktop-entry fields x3
  (autostart.py:75). main() ~250 lines (:394). Records: readability
  lane 04.
  2026-11-30 (area B, from area E): verified the desktop-entry copies
  have drifted on Icon=. autostart.py _XDG_DESKTOP_TEMPLATE and
  data/io.github.milnet01.Perch.desktop say
  Icon=io.github.milnet01.Perch; packaging/appimage/perch.desktop says
  Icon=perch. Under the AppImage, the autostart entry names an icon the
  host may not have installed, so the desktop's Autostart list can show
  a generic icon (LOW, user-visible). Fix with the shared source: derive
  the autostart entry from the packaged .desktop, choosing Icon per
  channel. The autostart.py:46-48 comment (says 'match Name'; it is the
  desktop file id) is already listed above.
  Shipped in 6698bf5. perch/tasks.spawn shared by app, autostart,
  Hyprland and KWin; main() split; comments and names fixed.
  Desktop-entry copies: the autostart entry is held to data/*.desktop by
  a test; the AppImage's Icon=perch stays, since appimagetool needs it
  to name the bundled icon and no host-installed name is reliable for an
  AppImage.
  **Layman:** Tidying so the next person changing Perch's startup code is not misled.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: app.

- ✅ [PERC-0232] **KWin backend: fix the wrong cache comment and stale docstrings, and fold the copied blocks.**
  Confirmed. HIGH: backend.py:165 '_windows rebuilt every query' false
  (never rebuilt; get_window never reads it). scripting.py:79
  install_and_run_script installs nothing, plugin_id gets the load name;
  _start/_reload_script copies differ (:231/:288); send-translate-raise
  x3 with unreachable except CommandError (:402, :527); decode-log-skip
  x4; service handler template x4. Stale: service.py:87, :137;
  scripting.py:101; backend.py:3, :796, :148; kwin/__init__.py:24;
  install.py:151/:164; protocol.py:37 preplace; main.js:104 resizeable,
  :252 history, :144, :99. Records: readability lanes 05, 07.
  Shipped 2026-12-04 (b051a37): every listed stale comment fixed; copies
  folded (_load_script, _call, _decode_window, _deliver, _read_kplugin);
  load_and_run_script renamed; the ignored preplace option, unwrap_ok and
  CommandError removed.
  **Layman:** Tidying so a future change to the KDE support is not misled by wrong notes in the code.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0233] **One accelerator reader for every backend, and correct the hotkey and backend-base docstrings.**
  HIGH (refactor), confirmed: parse_accel (kwin/hotkeys.py:117),
  _portable_to_xdg_accel (:408), x11 parse_portable_accel (:94) differ
  on '+', Super/Win and repeats; pinned in docs/03, 05, 08. Stale
  docstrings: hotkeys.py:56, :66, :84, :149, :676, :721; :564 trigger
  named for KGlobalAccel. base.py:50 @abstractmethod unenforced (probe:
  empty subclass instantiates) - check in __init_subclass__; :181
  'optional'; :35 connect; :132; :183 vs provider arg order.
  backend/__init__.py:53, :77; PERCH_BACKEND not trimmed (:87).
  File split of hotkeys.py: consider. Records: readability lane 06,
  review-code lane 06.
  Shipped in a0f4b10. One accelerator reader
  (src/perch/backend/accel.py) for every backend.
  **Layman:** Hotkey text is read three ways in three places, which is how the plus key broke.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: kwin.

- ✅ [PERC-0234] **Delete or justify the unused functions and constants in the app shell and KWin backend.**
  LOW. Below vulture's 80 cut-off; check each for callers before
  deleting. autostart.py xdg_is_enabled, is_flatpak re-export (tests
  only); kwin/scripting.py KWIN_OBJECT, KWinScripting.start,
  KWinScript.stop; install.py current_installed_version, bundled_source,
  uninstall (also skips the _is_our_install guard, :247); backend.py
  _script_id, _per_script (say why it is kept); :190 redundant
  condition; hotkeys.py PORTAL_RESPONSE_OTHER_ERROR,
  generate_callback_id, list_shortcuts (whitelisted), import inside
  function :746. Records: readability §4 and §3.
  Shipped in 6698bf5. Deleted the listed items; bundled_source is used
  by install() and stays; _per_script kept with its reason; redundant
  KDE condition removed.
  **Layman:** Remove leftover code nothing uses.
  Kind: refactor.
  Source: review-codebase-2026-11-30.
  Lanes: kwin, app.

- ✅ [PERC-0250] **Remove the setTabOrder calls in the settings window that appear to do nothing.**
  src/perch/ui/dialog.py: check with a keyboard-order test whether the
  calls change anything, then delete them and their comment.
  Shipped in 11d3a4e (2026-12-23).
  **Layman:** Some leftover code about the Tab key order seems to have no effect.
  Kind: refactor.
  Source: in-session-2026-12-23.

- ✅ [PERC-0251] **Remove two layout-editing functions nothing calls.**
  update_layout_entry and reorder_layout_entries in
  src/perch/config/edit.py have no caller outside tests.
  Shipped in 137fb13 (2026-12-23).
  **Layman:** Two leftover functions are never used by the app.
  Kind: refactor.
  Source: in-session-2026-12-23.

### Docs and records

- ✅ [PERC-0102] **Rename the roadmap's old version sections to match what was really released.**
  Store-only fix (roadmap_log retitle_section / amend_field section), never a hand-edit.
  - v1-0-1-get-it-downloadable: v1.0.1 was never tagged; its shipped items
    (PERC-0001) went out in 1.1.0.
  - v1-2-smarts: CHANGELOG [1.2.0] shipped none of PERC-0013..0017.
  - v2-0-wayland-native: CHANGELOG [2.0.0] shipped none of PERC-0018..0020.
  - v1-1-onboarding-robustness holds items released in 1.2.0-2.0.2.
  Retitle to themes (not versions) or file shipped items by release
  (place_by_release). Same change: README.md:78 links the anchor
  #v101--get-it-downloadable; update it. Medium. From review-ledger 1-4.
  2026-12-22: README.md no longer links #v101--get-it-downloadable.
  Shipped 2026-12-23: the four version-named sections are now named by
  theme.
  **Layman:** The roadmap's chapter names promise version numbers that never happened or shipped different things, which confuses anyone reading it.
  Kind: doc-fix.
  Source: review-debt-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0103] **Correct stale text in roadmap items PERC-0012, PERC-0042, PERC-0002 and PERC-0043.**
  Store ops only (amend_field layman, amend_headline, amend_body).
  - PERC-0012 layman says snap options show in your own language;
    translations/ holds only perch_en.ts. Reword to the fix made.
  - PERC-0042 headline 'Flathub manifest ... submission-ready' and body
    (io.qt.PySide.BaseApp, org.kde.Platform 6.11, 'PERC-0002 stays open for
    that submission'): manifest is now org.freedesktop.Platform 26.08 and
    Perch is not going to Flathub (CHANGELOG 2.0.1).
  - PERC-0002 opening 'Flathub and KDE Store are unaffected' contradicts
    its later notes retiring Flathub.
  - PERC-0043 'Sequencing: run verify-delivery AFTER this item' is stale;
    verify-delivery ran 2026-11-30.
  Low. From review-ledger 5, 6 and other observations.
  Shipped 2026-12-23: all four items corrected.
  **Layman:** A few roadmap entries describe the past wrongly, such as promising translations and a Flathub listing that do not exist.
  Kind: doc-fix.
  Source: review-debt-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0104] **Tidy CHANGELOG.md: missing release links, empty headings, and two unrecorded fixes.**
  - Link refs at the foot define [Unreleased], [1.1.0], [1.0.0] only;
    add [1.2.0], [2.0.0], [2.0.1], [2.0.2] compare links.
  - [1.0.0] has empty '### Deprecated' and '### Security' headings, and
    '### M2 exit criteria, verified' where a category belongs (move under
    Added as a sub-list or drop).
  - c41c04a (wizard autostart row no longer prints its title twice,
    user-visible, in v1.1.0) has no entry: add under [1.1.0] Fixed.
  - 24dfde8 (Flatpak manifest pinned to v2.0.2's commit) is after the tag,
    [Unreleased] is empty: add a Fixed line.
  Low. From review-ledger Q2, check-doc-facts, own check.
  Shipped 2026-12-23: missing links added, empty headings removed, both
  unrecorded fixes listed.
  **Layman:** The change history has a few gaps and loose ends, so some fixes are not listed and some version links are missing.
  Kind: doc-fix.
  Source: review-debt-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0105] **README: say how to use Perch without a tray, how to stop or remove it, and what each desktop gets.**
  README.md, from review-readme:
  - :35 tray-only; add `perch --settings` for desktops with no tray (R1.1).
  - :37 add quit, turn off start-at-login, uninstall per format, and data
    in ~/.config/perch/ (R4.14).
  - :99-109 support table comes after install; move it up (R2.8); say
    what a stub desktop does when run (R4.15).
  - :36 'snap presets', 'layouts' defined only at :86 (R2.9); one term
    for 'backend' / 'display server' / 'plug-in', defined (R3.10).
  - :139 links bare docs/; link docs/00-overview.md (R4.13).
  - :90-94 no pointer to where rules, layouts, profiles, hotkeys are set
    (Settings panes) (R4.16).
  Medium.
  2026-12-22: README rewritten. Also corrected: hotkeys and tray
  snapping on X11 do nothing in 2.0.2, the AppImage needs glibc 2.34
  (Ubuntu 22.04+, not 20.04+), and the RPM covers Fedora 44 only. When the
  next release ships, remove the v2.0.2 warnings that it fixes.
  **Layman:** The front page does not tell people what to do if they cannot see the tray icon, how to quit or uninstall, or whether their desktop is supported before they install.
  Kind: doc-fix.
  Source: review-document-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0106] **README install steps: name the supported Fedora versions, CPU, Flatpak runtime source, and the build service.**
  README.md, from review-readme:
  - :56 hard-codes Fedora_44 and dnf5-only `addrepo --from-repofile`
    syntax; say which releases OBS builds and the dnf4 form (R1.2, set-aside 4).
  - :24 say x86_64 only (R1.5).
  - :21 'no dependencies': state whether FUSE is needed; settle with
    verify-instructions (R1.4).
  - :74 runtime comes from Flathub, added automatically
    (flatpak-build.sh --runtime-repo) (R1.6).
  - :42 name the 'build repository' (openSUSE Build Service,
    home:milnet:perch) and the recipe (packaging/rpm/) (R3.11).
  - :77 AUR 'Coming soon' while sign-ups are paused indefinitely
    (PERC-0002): reword or drop.
  Low.
  Shipped 2026-12-23: 631677b.
  **Layman:** The install instructions leave some people guessing whether their computer is supported and where the downloads come from.
  Kind: doc-fix.
  Source: review-document-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0107] **Fix the run-from-source steps in README and contributing-dev-setup.md.**
  - docs/contributing-dev-setup.md Smoke-test: 'perch  # loads (or seeds)
    config.toml and exits cleanly' is wrong; __main__.py cli() starts the
    tray app; `perch --check-config` loads and exits. Same for the
    PERCH_DEBUG line and the 'exits 0' paragraph.
  - Same file: Qt system packages listed for openSUSE only; add Fedora
    and Debian lists (now 'see ci.yml').
  - README.md:126-134: say system Qt packages come first (link
    Requirements) (R2.7); `python3`/3.12+ (R1.3); show `perch` to start
    the app, not only `--version` (R4.12).
  Medium. From review-readme R1.3, R2.7, R4.12, set-asides 3 and 5.
  Added 2026-11-30 (area E leftover), same file:
  docs/contributing-dev-setup.md says each local test run stops after
  ten minutes 'as each CI job is by its timeout-minutes', but ci.yml's
  test job allows 15 (local_CI.sh:224 uses 600 s; stricter, so the gate
  is sound). It also says `--docs` is stdlib-only and finishes well
  under a second; local_CI.sh's docs job also runs eslint with a
  possible npm ci (local_CI.sh:161-165).
  Shipped 2026-12-23: 85da3cc.
  **Layman:** A developer following the setup notes is told the wrong thing about how to start Perch from source.
  Kind: doc-fix.
  Source: review-document-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0108] **Correct design-doc details in docs/02, 07, 08, 09 and filename-standards that disagree with the code.**
  - docs/02-state-format.md state.json sketch: identity as an object and
    monitor/desktop inside geometry; real file (state_store.py
    WindowRecord.to_json) has identity as a string and monitor/desktop
    top-level. A file written from the sketch fails to load.
  - docs/02:262 import shows '5 rules added...' summary; the dialog shows
    a unified diff (dialog.py _on_confirm_import).
  - docs/08-ui.md:263 'Theme (Auto / Light / Dark)'; combo shows raw
    auto/light/dark (dialog.py:223-224). Fix doc or label (one line).
  - docs/filename-standards.md 'Two kinds of document' heads three
    bullets; third is asset subdirs.
  Low. From verify-delivery other observations, check-doc-facts.
  Added 2026-11-30 (leftovers from areas A and D):
  - docs/08-ui.md:58 says the menu is rebuilt on state change and the
    previous menu 'is reparented to the new one and destroyed by Qt';
    tray.py _rebuild_menu builds with parent None and drops the old one
    by replacing self._menu. :422 says 'regenerated on every open',
    contradicting :58.
  - docs/08 menu diagram lists only 'Centre (60%)'; tray.py:145 also
    has 'Centre (keep size)'.
  - docs/08 Icon states row 'No layout / no profile: same icon, muted,
    Perch - idle': no muted icon exists and the tooltip is the header
    'Perch - idle / no layout' (tray.py header/icon_state).
  - docs/07-rules-engine.md:45,47: no `role` match field (matching.py
    parse_match known keys: app_id, wm_class, title, pid, type,
    catch_all), and 'all others are glob' is wrong for pid/type.
  - docs/09-layouts-profiles.md:87 'sorted alphabetically by output
    name': profiles.py:63 sorts whole segment strings (DP-1-1 before
    DP-1); same wording at profiles.py:59,74.
  - docs/09:70 and :144 vs code: activation re-runs every window
    (reducer.activate_layout calls reapply); the doc is the contract and
    PERC-0129 fixes the code. Revise :70's Revert text when PERC-0110
    builds Revert.
  Already covered elsewhere: docs/08 unused mutators (PERC-0051).
  Shipped 2026-12-23: e00e06b.
  **Layman:** A few technical documents describe file formats and screens slightly differently from how Perch really works.
  Kind: doc-fix.
  Source: review-document-2026-11-30.
  Lanes: docs.

- ✅ [PERC-0229] **Say in docs/06 that Hyprland restores windows on open.**
  docs/06-backend-stubs.md intro bullet: autoplacement (restore on
  open) "explicitly unsupported" on all three stubs. Hyprland declares
  can_observe_geometry=True and emits window_opened; the core reads no
  capability (docs/03 §Capability negotiation), so the reducer restores
  on open there. The doc is the wrong side: narrow the bullet to
  Mutter/Sway and pre-placement, noting Hyprland targets the right
  window only after PERC-0045. Records: verify-delivery lane 7.
  Added 2026-11-30 (area C leftover): docs/06-backend-stubs.md:165 gives
  the IPC socket as /tmp/hypr/$HIS/; hyprland/backend.py:92-116 uses
  $XDG_RUNTIME_DIR/hypr/$HIS/ (older Hyprland used /tmp). Fix in the
  same edit.
  Shipped in 294a586: docs/06 intro narrowed (restore on open runs on
  Hyprland), socket path corrected.
  **Layman:** The manual says restore-on-open never works on the community desktops, but on Hyprland it is built to.
  Kind: doc-fix.
  Source: review-document-2026-11-30.
  Lanes: docs, hyprland.

- ✅ [PERC-0235] **Correct security-standards.md, the async-slot rule, and docs/10's AppImage runtime note.**
  - docs/security-standards.md: says no file is more permissive than
    0644, umask-masked; config/writer.py:72 creates 0600 (doc wrong).
    'portal first, then KGlobalAccel': native Plasma never probes the
    portal (kwin/hotkeys.py:749 probes only in a sandbox); update with
    the hotkey fix (PERC-0188 area). Supply chain: 'freezes the exact
    built wheel ... installs in a container ... reproducible': build.sh
    builds the wheel --no-deps, requirements.txt names only that wheel so
    dependencies float, and pip runs on the host (the container only
    harvests libs).
  - asyncSlot rule: docs/01-architecture.md:205, coding-standards.md:54,
    ui-standards.md:51 say Qt slots use qasync.asyncSlot; app.py tray
    intents use _spawn (asyncio.create_task + done-callback logging,
    app.py:176). Document both patterns.
  - docs/10-packaging.md:129 says appimagetool fetches the runtime;
    build.sh:77-84 curls it itself.
  Low. From review-code 2026-11-30 (dims 2, 9), areas A, B, D, E.
  Shipped 2026-12-23: 8d8e171.
  **Layman:** Some of the project's rule documents describe file permissions, build steps and coding rules that the code no longer follows.
  Kind: doc-fix.
  Source: review-document-2026-11-30.
  Lanes: docs.

## Get it downloadable

Goal: anyone can install Perch without building from source.

- ✅ [PERC-0001] **AppImage — single-file download, zero dependencies for the user.**
  Download → mark executable → run; no system install, no root. The Python
  interpreter, PySide6/Qt and the Qt `xcb` platform libraries are all bundled,
  verified on a bare container with none of them pre-installed. Recipe at
  `packaging/appimage/`; build shape and glibc-2.28 floor in
  `docs/10-packaging.md` § AppImage. The primary channel for distros that do
  not carry Perch in their repos. [M]
  **Layman:** You download one file, double-click it, and Perch runs — nothing else to install.
  Kind: package.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0002] **Publish the packaging recipes so they are actually installable.**
  Flathub (`packaging/flathub/`), AUR (`packaging/aur/`) and KDE Store
  (`packaging/kde-store/`). The manifests exist; this is the submission and
  review round-trip. [M]

  AUR is deferred (2026-07-18) pending the maintainer completing AUR account
  setup — the post-registration confirmation step (SSH-key / email code) fails
  to load on the AUR site. The `packaging/aur/` PKGBUILDs stay CI-validated and
  ready; only the `git push` to the AUR remote waits. Flathub was
  dropped later (see below).
  Progress (2026-08-27): Flathub is now submission-ready and nothing has
  been submitted. The manifest could not be built by anyone before this --
  it based on the PyQt base app for a PySide6 application, pinned a KDE
  runtime eight months stale, and shipped its dependency includes commented
  out and uncommitted. Now io.qt.PySide.BaseApp//6.11 on
  org.kde.Platform//6.11, with the closure sha256-pinned and committed;
  verified by a real offline build of the submission manifest (commit
  e1de021). flatpak-builder-lint: 6 finish-args errors down to 3, and the
  3 survivors are load-bearing (KWin talk-name, the two filesystem paths)
  and carry written justifications in the PR body.

  REMAINING before the Flathub PR: (1) the manual live-Plasma checks a
  headless build cannot make -- tray icon, KWin script mirroring to
  ~/.local/share/kwin/scripts/ at first run, geometry restore, config
  dialog; (2) open the flathub/flathub PR against the new-pr branch, an
  outward-facing action awaiting user go-ahead.

  Scope decision (user, 2026-08-27): Fedora COPR is DROPPED -- OBS builds
  Fedora RPMs from the same spec, so COPR was a second pipeline for one
  artefact.

  Other channels unchanged: OBS is ready and the osc account is
  authenticated but nothing has been pushed; AUR stays blocked on the
  maintainer's account confirmation; KDE Store is a manual web listing that
  wants the Flathub build to be public first.
  Progress (2026-08-27, later): OBS is LIVE at home:milnet:perch (subproject,
  matching the ants-terminal / finbreak convention -- the docs' old
  "home:milnet01/perch" was wrong on both the account name and the shape).
  Repositories: openSUSE_Tumbleweed and Fedora_44, x86_64.

  Fedora_44 BUILDS GREEN: perch-1.0.0-7.1.noarch.rpm. openSUSE_Tumbleweed
  was still failing 50-check-filelist as of revision 7; revision 8 adds
  BuildRequires: hicolor-icon-theme (the check runs against the build root,
  so a runtime Requires does not satisfy it) and its result was NOT seen.
  CHECK IT FIRST next session: osc results home:milnet:perch perch

  Six real spec/tooling bugs were found and fixed by doing this, none of
  which any local check could have caught -- rpmspec -P passed throughout:
    1. obs.sh looked for ~/.oscrc; osc uses ~/.config/osc/oscrc, so the
       script refused to run at all.
    2. obs.sh targeted home:<user>/perch, not the subproject.
    3. _service was unusable: obs_scm mode="manual" never ran server-side
       ("no .obsinfo file found"), and ANY buildtime service pulls
       obs-service-* into the build root, where Fedora could not resolve
       wget. Deleted; obs.sh now uploads the release tarball instead.
    4. BuildRequires: appstream-glib / libxml2-tools were unguarded
       openSUSE names. Now %if-guarded (libappstream-glib on Fedora);
       libxml2-tools dropped as unused. Requesting it by path was tried and
       REVERTED -- OBS does not index /usr/bin file provides, and it broke
       both targets.
    5. %build carried a comment naming %pyproject_wheel unescaped. rpm
       expands macros in scriptlet comments, so the comment CALLED the
       macro with the sentence as arguments.
    6. %{_metainfodir} is Fedora-only and undefined on openSUSE.

  The Flathub PR is NOT open and must not be opened -- blocked by PERC-0036,
  found by running the built Flatpak on this live KDE Wayland session.
  Resolved for OBS (2026-08-27): BOTH targets build green at revision 8 --
  perch-1.0.0-8.1.noarch.rpm on openSUSE_Tumbleweed AND Fedora_44. The
  BuildRequires: hicolor-icon-theme was the last fix; the note above saying
  Tumbleweed's result was unseen is superseded.

  Not yet done for OBS: publishing the repository (the project builds but
  has not been announced), and a README install section pointing at
  https://software.opensuse.org//download.html?project=home%3Amilnet%3Aperch&package=perch
  once the user is happy to advertise it.

  Channels remaining on this item: Flathub (blocked, PERC-0036), AUR
  (blocked on the maintainer's account), KDE Store (manual web listing,
  wants Flathub live first).
  Progress (2026-08-27, OBS advertised): user decision -- announce the OBS
  repo now rather than waiting for Flathub. README's "Download & run" now
  carries an "openSUSE and Fedora: install the RPM" section with real
  zypper / dnf commands.

  Verified before advertising, so the README does not point at a dead
  link: both repositories return HTTP 200 and serve
  perch-1.0.0-8.1.noarch.rpm with repodata, and both .repo files fetch
  clean. NOT used: the software.opensuse.org one-click download page --
  it returns HTTP 403 even with a browser User-Agent, so the README links
  the download.opensuse.org .repo files directly, which is what the
  one-click page would have handed over anyway. Worth a look if that page
  is meant to work for this project.

  Also corrected in docs/10-packaging.md: the OBS project was recorded as
  "home:milnet01/perch" in two places, wrong on both the account name and
  the subproject shape. It is home:milnet:perch.

  Flathub status: PERC-0036, PERC-0038, PERC-0039 and PERC-0040 are all
  fixed and verified on a live Plasma Wayland session, so the tray icon,
  its menu and the KWin script all work in the sandbox now. Of the manual
  checks this item lists, two remain and both need a human at the screen:
  geometry remembered across a close/reopen, and the config dialog opening
  and saving. The PR is still not open.
  Progress (2026-08-27, build refreshed): the installed local Flatpak was
  rebuilt from HEAD after the PERC-0037 fix landed, so the manual checks
  below now run against code that includes it. Verified by finding
  _await_portal_response in the installed
  files/lib/python3.13/site-packages/perch/autostart.py; build + smoke
  green (perch --version, --check-config, sandbox imports).

  The manual list is unchanged and still needs a human at the screen:
  geometry remembered across a close/reopen, and the config dialog opening
  and saving. Worth a third glance while there, though it gates nothing:
  ticking "start Perch at login" now reaches the Background portal
  correctly, and the portal shows a one-time permission prompt.

  The Flathub PR is still not open and must not be opened before those
  checks.
  Progress (2026-08-27, build refreshed again): rebuilt from HEAD after the
  PERC-0003 / PERC-0004 wizard landed, so the installed local Flatpak carries
  both that and the PERC-0037 autostart fix. Verified by finding
  ui/onboarding.py in the installed site-packages; build + smoke green.

  The manual pass is now THREE checks, not two, and one run covers all of
  them. The setup wizard fires on the next Flatpak launch by itself: the
  sandbox config has no onboarding_completed key, and an absent key parses as
  false. So:
    1. the wizard opens, its three rows read sensibly, and Finish does not
       bring it back on the launch after;
    2. a window's geometry is remembered across a close/reopen;
    3. the config dialog opens and saves.
  Ticking "start Perch at login" in the wizard is worth a fourth glance -- it
  should now reach the Background portal and show a one-time permission
  prompt -- but it gates nothing.

  The Flathub PR is still not open and must not be opened before those
  checks.
  Progress (2026-08-28, 1.1.0 release cut): two pieces of shipped work were
  split out of this item so the 1.1.0 CHANGELOG could cite closed ids
  rather than claiming this one had shipped. PERC-0041 takes the OBS /
  RPM channel (live and advertised for openSUSE Tumbleweed and Fedora);
  PERC-0042 takes the Flathub manifest (builds offline, submission-ready).

  This item stays PLANNED and is now scoped to the SUBMISSIONS alone:
  the Flathub PR (still blocked on the three manual live-Plasma checks),
  AUR (blocked on the maintainer's account confirmation) and the KDE
  Store (manual web listing, wants Flathub live first).

  The three manual checks are unchanged and still need a human at the
  screen: the setup wizard opens and does not reappear after Finish, a
  window's geometry survives a close/reopen, and the config dialog opens
  and saves.
  Decision (user, 2026-11-11): Flathub is DROPPED -- Flathub no longer
  accepts new AI-written applications. The Flatpak ships instead as
  io.github.milnet01.Perch.flatpak on each GitHub release (BUNDLE= in
  packaging/flathub/flatpak-build.sh). packaging/submit/flathub.sh and
  packaging/flathub/SUBMISSION.md are retired. Channels left on this
  item: AUR (blocked on the maintainer's account) and KDE Store, whose
  listing pointed at Flathub and now needs the GitHub release files as
  its install source.
  AUR re-checked 2026-11-21: still blocked, now on the AUR side.
  The AUR has paused new sign-ups after a wave of automated
  account creation, and a password reset rejects the maintainer's
  email, so no account exists to push to. Ready on this machine:
  the AUR host key is verified against the fingerprint published on
  aur.archlinux.org and is in ~/.ssh/known_hosts; the key to register
  is ~/.ssh/id_ed25519.pub. Retry when AUR sign-ups reopen.
  **Layman:** Getting Perch listed in the places people normally install Linux software from.
  Kind: package.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

---

- ✅ [PERC-0033] **test_export_writes_current_config_file never calls the export code.**
  tests/ui/test_import_export_pane.py::test_export_writes_current_config_file
  hand-copies config.toml to a target path and then asserts the copy equals the
  source. It never invokes ImportExportPage._on_export, so it cannot fail for any
  defect in the export path -- a truism dressed as coverage.

  _on_export takes its target from QFileDialog.getSaveFileName, so a test has to
  monkeypatch that (the sibling import tests already monkeypatch QMessageBox the
  same way) and then assert the written file matches the on-disk config.

  Until this lands, docs/02-state-format.md § Round-trip criterion states that the
  export half is manually verified only; fix that sentence in the same change.
  Resolved (2026-08-27): the test stubs QFileDialog.getSaveFileName and
  QMessageBox.information, calls _on_export, and asserts the written file
  is byte-identical to the on-disk config -- a marker comment proves the
  copy is verbatim rather than re-serialised. Confirmed falsifiable by
  mutating the write in _on_export. docs/02-state-format.md
  § Round-trip criterion's Coverage sentence updated in the same commit
  (3612e1e).
  **Layman:** One of our tests claims to check the Export button but only copies a file itself, so the button could be broken and the test would still pass.
  Kind: test.
  Source: in-session-2026-08-27 while settling PERC-0032.

- ✅ [PERC-0034] **Give local_CI.sh a --docs mode so a docs-only push does not run the full suite.**
  The machine-wide pre-push hook detects a documentation-only push and says so:

    pre-push: documentation-only push, but ./local_CI.sh has no documentation
    mode - running all of it
      (give it one, then: git config ants.gate.docsMode --docs)

  So today every docs push pays the full gate (ruff, mypy, intent-dispatch
  audit, 806 pytest tests, and the whole packaging block) to validate prose.

  Two halves, and the second is the one that is easy to get wrong. Add a
  --docs flag to local_CI.sh running the documentation-touching checks only,
  then set the two git config keys the hook reads: ants.gate.docsMode --docs
  and ants.gate.docsGlob. The glob is not optional -- untold, the hook falls
  back to an extension list that ~/.claude/standards/commits.md 4.2 forbids,
  so a repo that sets only docsMode has not satisfied the rule.

  Decide what counts as documentation here before writing the glob. docs/**,
  README.md, CHANGELOG.md and ROADMAP.md are clear. data/ metainfo is NOT --
  appstreamcli validates it in the gate, so it is a code path wearing an XML
  extension.

  Not urgent: the full gate is ~4s of pytest plus the packaging checks, so
  this buys convenience rather than correctness.
  Resolved (2026-08-27): local_CI.sh gained --docs, ci.yml gained a third
  "docs" job, and both git config keys are set (docsMode --docs, docsGlob
  'docs/*.md|*.md|LICENSE'). A docs push now costs ~0.07s against ~25s.

  The item's premise needed correcting: nothing in the gate read a docs
  path, so "the documentation-touching checks only" was an empty set. The
  new tools/docs_check.py supplies the content -- relative links and
  #anchors resolve, and retired or forbidden strings stay inside the
  documents that record them. Both checks confirmed falsifiable by seeding
  a broken link, a bad anchor and a retired symbol.

  Two of /perch-docs-check's greps were deliberately not ported: the
  future-tense scan needs the roadmap's milestone state, and the
  swapped-library grep matches eight files here, all of them correct
  rationale -- allow-listing them would leave a check that cannot fail.
  Both stay in the skill, which the gate now names as its wider half.

  Commit 419b660.
  **Layman:** Pushing a documentation change currently runs every test, which is slow for no benefit.
  Kind: chore.
  Source: in-session-2026-08-27, prompted by the pre-push hook's own hint.

- ✅ [PERC-0036] **Flatpak writes the KWin script inside the sandbox, so KWin never sees it.**
  BLOCKS the Flathub submission (PERC-0002). Do not open that PR until this
  is fixed.

  Observed 2026-08-27 by running the built Flatpak on a live KDE Wayland
  session. The script landed at
  ~/.var/app/io.github.milnet01.Perch/data/kwin/scripts/org.milnet01.perch
  and the host path ~/.local/share/kwin/scripts/org.milnet01.perch was
  untouched (still dated 2026-04-21, from the native install).

  Cause: inside a Flatpak, XDG_DATA_HOME is redirected to
  ~/.var/app/<id>/data. KWinBackend derives the mirror target from
  XDG_DATA_HOME, so it writes to the sandbox. KWin runs on the HOST and
  cannot read that path -- which is the exact failure
  docs/10-packaging.md § "KWin script delivery from Flatpak" says the
  mirroring exists to avoid. The manifest's
  --filesystem=xdg-data/kwin/scripts:create makes the HOST directory
  writable, and the code never uses the host path, so the grant is
  correct and unused.

  Likely fix: detect Flatpak (/.flatpak-info exists) and resolve the
  mirror target to Path.home()/".local/share/kwin/scripts" rather than
  XDG_DATA_HOME. Needs a test that fails when the path resolves inside
  the sandbox, and a re-run on a live Plasma session -- a headless build
  cannot see this.

  Related, same run, smaller: config also goes to the sandbox
  (~/.var/app/.../config/perch), NOT ~/.config/perch. So
  --filesystem=xdg-config/perch:create does not do what the manifest
  comment claims (sharing one config with a native install) and should be
  dropped -- flatpak-builder-lint already flags it as unnecessary, and
  this run shows why it is right.
  Progress (2026-08-27): fix written and unit-tested, live re-verify still
  owed. target_dir() now resolves from $HOME when /.flatpak-info is
  present, so the mirror lands on the host where KWin can read it; the
  probe moved to perch.paths.is_flatpak() and autostart delegates to it.
  Two tests in tests/backend/kwin/test_install.py cover it, the first
  confirmed failing against the old resolution before the fix landed.
  Docs updated in the same change (05-backend-kwin.md, 10-packaging.md,
  02-state-format.md, the manifest, SUBMISSION.md, submit/flathub.sh).
  The config half is done too: --filesystem=xdg-config/perch:create is
  dropped, and every place that claimed it shared a config with a native
  install now says the Flatpak keeps its own.
  Outstanding, and the reason this is not shipped: rebuild the Flatpak
  and confirm on a live Plasma Wayland session that the script appears at
  ~/.local/share/kwin/scripts/org.milnet01.perch and that KWin loads it.
  A headless run cannot see this. The Flathub PR stays shut until then.
  Resolved (2026-08-27). Verified on a live Plasma Wayland session with a
  LOCAL flatpak-build.sh build of commit c76db7e. Both paths were emptied
  first so the mirror had to prove itself:
    installing KWin script v1.1.2 to
      /home/ants/.local/share/kwin/scripts/org.milnet01.perch
    loaded KWin script org.milnet01.perch as id=0
    KWin script ready (version='1.1.2')
  KWin on the host loaded it, which is the end-to-end proof a headless
  build cannot give. ~/.var/app/io.github.milnet01.Perch/data/kwin was
  never recreated.
  The config half shipped too: --filesystem=xdg-config/perch:create is
  gone from the manifest, and SUBMISSION.md, submit/flathub.sh and
  docs/02-state-format.md no longer claim the Flatpak shares a config
  with a native install.
  The same run surfaced an unrelated defect, filed as PERC-0037:
  portal_set_autostart() treats RequestBackground's return as the result
  dict when it is the Request object path, so Flatpak autostart raises.
  It does not block the Flathub submission -- autostart simply does not
  take effect.
  **Layman:** Installed as a Flatpak, Perch cannot control windows on KDE — the helper it gives KDE is saved somewhere KDE cannot read.
  Kind: fix.
  Source: in-session-2026-08-27, live Plasma Wayland run of the built Flatpak.

- ✅ [PERC-0037] **Flatpak autostart raises: RequestBackground's return is read as the result.**
  Observed 2026-08-27 running the Flatpak on a live session:

    Task exception was never retrieved
    File ".../perch/autostart.py", line 170, in portal_set_autostart
      granted = bool(result.get("autostart", False))
    AttributeError: 'str' object has no attribute 'get'

  org.freedesktop.portal.Background.RequestBackground returns the object
  path of a Request handle, not the result. The result arrives later on
  that Request's Response signal, as (uint32 response, a{sv} results).
  portal_set_autostart treats the return value as the result dict, so
  every Flatpak autostart call raises before it can read `autostart`.

  The same file's hotkey sibling already does this correctly --
  PortalGlobalShortcutsProvider correlates per-Request Response signals
  (see the M8.e CHANGELOG entry) -- so the pattern to follow is in-tree.

  Effect: autostart silently never takes effect under Flatpak, and the
  task dies unretrieved rather than logging a warning. Does NOT block the
  Flathub submission.

  Needs a test that fails when the return value is treated as a mapping,
  and a live re-run: the portal shows a permission prompt on first call.
  Resolved (2026-08-27). portal_set_autostart now takes the object path
  RequestBackground returns, subscribes to that Request's Response signal
  and reads `autostart` from the results dict, unwrapping the a{sv}
  variants. It returns whether autostart was granted, and logs a warning
  on a refusal, a non-zero response code or a timeout (300 s, generous
  because the response only arrives once the user has answered the
  permission dialog). The proxy's result signature was "a{sv}" and is now
  "o", which is what the interface actually declares.

  Pattern copied from PortalGlobalShortcutsProvider as planned; the
  Response correlation and a four-line variant unwrapper are duplicated
  rather than shared, because this module keeps its sdbus import lazy so
  `sync` imports on a box with no sdbus build.

  Verified: against the pre-fix source the same call raises
  AttributeError: 'str' object has no attribute 'get' -- the traceback
  this item recorded -- and 8 of the autostart tests fail; after the fix
  all 20 pass and local_CI.sh is green (803 passed, 16 skipped). Four new
  tests lock the behaviour: the Response is awaited on the path the portal
  handed back, a denied grant, a non-zero response code, and a timeout.

  Not done: the live re-run in the Flatpak. It needs a human to answer the
  portal's permission prompt, so it is grouped with the two eyeball checks
  PERC-0002 still lists.
  **Layman:** Ticking "start Perch at login" does nothing in the Flatpak build.
  Kind: fix.
  Source: in-session-2026-08-27, live Plasma Wayland run of the PERC-0036 Flatpak build.

- ✅ [PERC-0038] **Flatpak has no talk-name for StatusNotifierWatcher, so the tray never registers.**
  BLOCKS the Flathub submission (PERC-0002).

  Observed 2026-08-27, Flatpak on a live Plasma session:
    WARNING perch.app: no StatusNotifierHost detected; tray icon may be
      invisible
    WARNING perch.qt: KDE platform plugin is loaded but SNI unavailable

  Proved from inside the sandbox -- a QDBusInterface call to
  org.kde.StatusNotifierWatcher returns
  org.freedesktop.DBus.Error.ServiceUnknown, while `busctl --user list`
  on the host shows kded6 owning that exact name. The manifest grants
  talk-names for org.kde.KWin, org.kde.kglobalaccel and
  org.freedesktop.Notifications only, so xdg-dbus-proxy filters the
  watcher out. Perch can neither probe for a host nor register its item.

  A native run of the same code on the same session logs none of these
  warnings, which rules out the session.

  Fix: add --talk-name=org.kde.StatusNotifierWatcher to finish-args and
  justify it in SUBMISSION.md -- for a tray-only application the tray is
  the entire interface, so this is load-bearing rather than a preference.
  Re-run flatpak-builder-lint afterwards.

  Separate second cause of the same symptom: PERC-0039.
  Resolved (2026-08-27). --talk-name=org.kde.StatusNotifierWatcher added
  and justified in SUBMISSION.md and the PR body. Verified on a live
  Plasma Wayland session with a LOCAL build: the watcher's
  RegisteredStatusNotifierItems gained an entry while Perch ran, and that
  item answers Id="perch", Status="Active", with its menu at /MenuBar
  listing the real entries (Layouts, Snap focused window, Pause Perch,
  Reapply rules now). Both startup warnings are gone.
  **Layman:** Installed as a Flatpak, Perch's tray icon never appears — and the tray is the whole interface.
  Kind: fix.
  Source: in-session-2026-08-27, live Plasma Wayland run of the Flatpak.

- ✅ [PERC-0039] **Tray icons resolve to a dev-checkout path, so installed layouts get a null icon.**
  BLOCKS the Flathub submission (PERC-0002), and is NOT Flatpak-specific.

  Observed 2026-08-27, Flatpak on a live Plasma session:
    WARNING perch.qt: QSystemTrayIcon::setVisible: No Icon set

  perch.ui.icons.load_tray_icons tries QIcon.fromTheme first and falls
  back to _bundled_icon_dir(), which is
  Path(__file__).resolve().parents[3] / "data/icons/hicolor/symbolic/status".
  That arithmetic is correct for a dev checkout (src/perch/ui -> repo
  root) and wrong for every installed layout: from
  /app/lib/python3.13/site-packages/perch/ui it yields
  /app/lib/python3.13/data/..., which does not exist.

  Measured on this machine, both lookups fail in the Flatpak even though
  the three SVGs ARE installed at
  /app/share/icons/hicolor/symbolic/status/, so the theme lookup is not
  covering for the broken fallback. QIcon.hasThemeIcon returns False for
  all three names on a real Plasma session with breeze-dark, so
  load_tray_icons()'s docstring claim that the theme lookup succeeds on
  packaged installs is unverified at best.

  Suggested fix: also try sys.prefix/share/icons/hicolor/symbolic/status,
  which resolves under Flatpak (/app), an RPM (/usr) and a venv install,
  keeping the existing dev-checkout path. Needs a test that fails when
  the package is imported from a site-packages-shaped layout.

  Check the AppImage and the RPM for the same symptom before closing --
  the dev checkout is the only layout the current code gets right.
  Resolved (2026-08-27), on the second attempt. The first fix used
  sys.prefix and did NOT work: inside a Flatpak the interpreter comes from
  the runtime, so sys.prefix is /usr while Perch's data is under /app --
  measured in the sandbox, /usr/share/icons/hicolor/symbolic/status absent
  and /app/share/... present. The lookup now walks XDG_DATA_DIRS plus
  XDG_DATA_HOME, with the dev checkout last.
  Verified in the sandbox: load_tray_icons() returns three non-null icons
  resolved from /app/share/icons/hicolor/symbolic/status, and the
  "QSystemTrayIcon::setVisible: No Icon set" warning is gone from a live
  run. Regression test simulates the installed layout and was confirmed
  failing without the fix.
  Still worth checking, and NOT done here: whether the AppImage and the
  RPM had the same symptom. The dev checkout was the only layout the old
  code got right, so both are suspect.
  **Layman:** The tray icon file is looked for in a folder that only exists when running from the source code.
  Kind: fix.
  Source: in-session-2026-08-27, live Plasma Wayland run of the Flatpak.

- ✅ [PERC-0040] **The SNI host probe opens the wrong bus, so it always fails under Flatpak.**
  Found 2026-08-27 while fixing PERC-0038, by running perch.ui.sni_probe
  inside the sandbox:

    SdBusLibraryError: sd_bus_open(...) returned error number: 2

  _sdbus_probe let sdbus pick the default bus. Inside a Flatpak
  DBUS_SESSION_BUS_ADDRESS is unix:path=/run/flatpak/bus and the default
  open returns ENOENT. sni_host_available catches every exception and
  classifies it as "no host", so the failure is silent by design and
  Perch reports no StatusNotifierHost on a session that has one --
  IsStatusNotifierHostRegistered reads true on the host bus, and
  sd_bus_open_user() inside the same sandbox reaches it fine.

  Consequences, in order of severity: on GNOME Wayland the wrong branch
  fires the "install the AppIndicator extension" first-run dialog at users
  who need no such thing; everywhere else it is a spurious startup
  warning, because app.py creates the tray regardless of a negative probe.

  Fix: sd_bus_open_user() explicitly and pass the bus to both the
  FreedesktopDbus helper and the watcher proxy.

  Note the broad except in sni_host_available is what hid this. It is
  correct to fail closed, but a transport failure and a genuine "no host"
  are not the same answer and only one of them should be quiet.
  Resolved (2026-08-27). _sdbus_probe now calls sd_bus_open_user()
  explicitly and passes that bus to the FreedesktopDbus helper and the
  watcher proxy. Verified inside the sandbox: the old path raised
  SdBusLibraryError (sd_bus_open -> ENOENT) while the explicit open
  returns name_has_owner(org.kde.StatusNotifierWatcher)=True, and the
  "no StatusNotifierHost detected" warning is gone from a live run.
  **Layman:** Perch wrongly decides the desktop has no system tray when it is installed as a Flatpak.
  Kind: fix.
  Source: in-session-2026-08-27, live Plasma Wayland run of the Flatpak.

- ✅ [PERC-0041] **OBS repository live for openSUSE Tumbleweed and Fedora, and advertised.**
  Split out of PERC-0002 so the channel that actually shipped carries a
  closed record while its parent stays open for Flathub, AUR and the KDE
  Store. The CHANGELOG for 1.1.0 cites this id rather than PERC-0002,
  which is still planned.

  Shipped: home:milnet:perch on OBS builds green at revision 8 for both
  openSUSE_Tumbleweed and Fedora_44 (perch-1.0.0-8.1.noarch.rpm), and
  README's "Download &amp; run" carries an "openSUSE and Fedora: install the
  RPM" section with real zypper / dnf commands. Both repositories were
  verified serving the RPM with repodata, and both .repo files fetched
  clean, before the link went in.

  Not used: the software.opensuse.org one-click download page, which
  returns HTTP 403 even with a browser User-Agent; the README links the
  download.opensuse.org .repo files directly instead.
  **Layman:** openSUSE and Fedora users can install Perch with a normal package command.
  Kind: package.
  Source: split from PERC-0002 at the 1.1.0 release cut (in-session-2026-08-28).

- ✅ [PERC-0042] **The Flatpak manifest builds offline from pinned sources.**
  Split out of PERC-0002 alongside PERC-0041, on the same grounds: the
  manifest work shipped and is verifiable, while the Flathub PR it enables
  has not been opened. PERC-0002 stays open for that submission, for AUR
  and for the KDE Store.

  Shipped: the manifest was based on com.riverbankcomputing.PyQt.BaseApp
  for a PySide6 application, targeted a KDE runtime eight months stale, and
  shipped its dependency includes commented out and uncommitted, so a fresh
  clone could not build it at all. It is now io.qt.PySide.BaseApp//6.11 on
  org.kde.Platform//6.11 with the closure sha256-pinned and committed as
  python3-deps.yaml. Verified by a real offline build (commit e1de021).

  Alongside it: generate-pip-sources.sh regenerates the closure from
  pyproject.toml, flatpak-build.sh reproduces Flathub's build locally and
  smoke-tests the result, flathub.json restricts the buildbot to the arch
  the pinned wheels cover, and packaging/submit/flathub.sh targets the
  new-pr branch rather than master.

  flatpak-builder-lint is down from 6 finish-args errors to 3, and the 3
  survivors are load-bearing (the KWin talk-name and the two filesystem
  paths) with written justifications ready for the PR body.

  Superseded since: Perch is not going to Flathub, and the manifest now
  builds on org.freedesktop.Platform with Qt bundled (PERC-0091).
  **Layman:** The Flatpak recipe now actually builds, which it never did before.
  Kind: package.
  Source: split from PERC-0002 at the 1.1.0 release cut (in-session-2026-08-28).

## Onboarding & robustness

Goal: fewer first-run support tickets; the config is safe.

- ✅ [PERC-0003] **First-run setup wizard.**
  Detect the compositor, verify the tray works (prompt to install the
  AppIndicator extension on GNOME Wayland, per the tray-visibility risk in
  `docs/11-roadmap.md`), confirm autostart. [M]
  Started 2026-08-27. The design already exists and needed none written: docs/08-ui.md § First-run setup wizard specifies the three pages, the one-time `[general] onboarding_completed` flag, the five schema touch-points, the startup control flow and the re-run button. Its code claims were verified against the tree before starting -- `_select_backend` does run after `_maybe_show_appindicator_hint` (the documented reorder is needed), `apply_general` takes four keyword-only args with one production caller in `GeneralPage.commit` plus four test call-sites, `_GENERAL_BOOL_KEYS` is unused, and `sni_probe.is_gnome_wayland` exists. Scope confirmed with the user: PERC-0003 and PERC-0004 only; PERC-0005 stays a hook point.
  Resolved (2026-08-27). Implemented exactly as docs/08-ui.md specified:
  src/perch/ui/onboarding.py holds the three-page QWizard, the pure check_*()
  badge functions and run_setup_wizard; the `[general] onboarding_completed`
  key is carried at the five documented points; app.py selects the backend
  ahead of tray bring-up and gates the wizard on the flag; Settings > General
  gained a "Run setup wizard again..." button.

  Two things the doc did not settle, decided here and written back into it.
  The UI layer may not import perch.backend at runtime (see the package
  docstring), so the compositor map keys on type(backend).__name__ and
  BACKEND_LABELS is public, which lets a test assert one label per real
  backend rather than reaching into a private. And the re-run button re-seeds
  the General page after the wizard writes: that page owns the same "Start at
  login" checkbox, and a stale one would be committed back on the next OK and
  silently revert what the wizard saved.

  Verified: 18 new tests, 821 passing (was 803), local_CI.sh green. Each new
  assertion was proved non-vacuous by mutating one part of the behaviour at a
  time -- writing the flag as false, letting Cancel keep the checkbox, dropping
  a backend label, removing the key from the schema read loop, and clobbering
  the flag on a General save. Each reddened exactly its own test and no other.
  The AppIndicator extension URL was checked live (HTTP 200) before shipping.

  Not covered by a test: the app.py startup gate itself. No test in this repo
  imports perch.app, so covering it means building a harness for main() --
  reported rather than absorbed. It is exercised by the first-run eyeball
  check instead.
  **Layman:** A short guided setup the first time you run Perch, so it works before you touch any settings.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- ✅ [PERC-0004] **Zero-config first-run screen.**
  The wizard opens by stating the one thing that matters: just move your
  windows where you like them — Perch remembers, no rules or layouts required.
  Perch grew more capable than first envisioned (rules engine, layouts,
  per-monitor profiles, snap presets); this keeps that power opt-in rather than
  front-and-centre, so the complexity only surfaces for users who go looking
  for it. [S]
  Started 2026-08-27. Delivered as page 1 of the PERC-0003 wizard -- docs/08-ui.md § First-run setup wizard makes the Welcome page the zero-config statement, with no controls beyond Next. Not a separate surface.
  Resolved (2026-08-27). Shipped as page 1 of the PERC-0003 wizard, which is
  what docs/08-ui.md specifies -- the Welcome page states "You don't need to
  configure anything. Just move your windows where you like them -- Perch
  remembers", and carries no controls beyond Next. The rules engine, layouts
  and profiles stay opt-in and are reachable only via page 3's optional "Show
  me what else Perch can do" tick-box, so the complexity surfaces for users
  who go looking for it.
  **Layman:** The first thing Perch tells you is that you do not have to configure anything.
  Kind: ux.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0005] **Guided "create your first rule / layout" flows.**
  Promote the existing point-of-need affordances ("Add rule from this window…",
  "Save current as new layout…" in `docs/08-ui.md` § Menu structure) into
  optional one-time walkthroughs, offered from the first-run wizard and
  re-discoverable from the config dialog. Teaches the complex features by
  doing, at the moment the user wants them, instead of a manual nobody reads.
  Pairs with PERC-0010 as the "see why it did that" half of the same onboarding
  story. [M]
  **Layman:** Optional walkthroughs that teach the advanced features at the moment you reach for them.
  Kind: ux.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0006] **Config backup / restore points.**
  Snapshot the config on each write and offer "revert to a previous version" in
  the dialog; guards the window-memory data against a bad edit or a crash
  mid-write. [M]
  **Layman:** If a settings change goes wrong, you can roll back to how it was.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- ✅ [PERC-0007] **Monitor hotplug re-apply.**
  On output add/remove (dock / undock), re-resolve and re-place managed windows
  automatically. [M]
  Resolved (2026-12-23): already built. A monitor change re-evaluates
  every open window (Reducer.recompute_topology), after the changes
  settle. Proved live by tests/backend/kwin/test_live_kwin_outputs.py: a
  window opened while its monitor is away moves there when it is plugged
  in, and the test fails with the re-apply step removed.
  **Layman:** Plug in or unplug a monitor and your windows rearrange themselves without you asking.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0008] **Self-update for the AppImage and the Windows installer.**
  Perch checks for a newer release, downloads it in the background, then
  closes, swaps itself in place and relaunches (AppImage: zsync delta via the
  AppImageUpdate mechanism; Windows: download plus installer handoff). For
  store-managed installs (Flatpak / RPM / AUR) Perch does not self-update — it
  detects the managed channel and only notifies, so it never fights the system
  package manager. [L]
  **Layman:** Perch can update itself, except where your system's software manager already owns that job.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- ✅ [PERC-0009] **Runtime theme-change propagation.**
  Global re-apply without a restart. Referenced from `docs/08-ui.md`
  § Interaction. [S]
  Settings already applied a changed theme at once, and Plasma's own
  colours follow by themselves. Built: with Auto on a dark GNOME, which
  Qt draws light, Perch uses its dark palette and follows later
  switches. Measured on headless GNOME 51 from the Flatpak: right at
  startup and on both switches. Unpackaged Perch missed a dark desktop
  at startup there, because Qt first reported it as light, and was right
  after the next switch; whether that happens on a real login is not
  known.
  **Layman:** Switch your desktop theme and Perch follows immediately instead of after a restart.
  Kind: enhancement.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0010] **Explain last placement.**
  Surface a plain-language "why did this window land here?" answer in the UI
  (right-click a managed window → Explain placement): the matched rule, the
  active profile, the resolved monitor/desktop, and the last-seen fallback when
  no rule matched. The GUI companion to PERC-0016 and to the observability
  hooks in `docs/07-rules-engine.md` § Debugging and observability; turns a
  "why did it do that?" support ticket into a self-serve answer. [M]
  **Layman:** Right-click a window and Perch tells you, in plain words, why it put it there.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- ✅ [PERC-0011] **Pause Perch — full panic toggle replacing the narrow "Pause restore".**
  Done 2026-07-18. Broadened the existing narrow toggle (which suppressed only
  the last-seen auto-restore and let rules and layouts keep moving windows)
  into a full off-switch: while paused the reducer's `_execute` drops every
  placement decision — rules, layouts and last-seen restore — so no window is
  moved automatically. Manual "Snap focused" still applies (it bypasses the
  reducer); unpausing does not retroactively rearrange. Renamed the
  `TogglePauseRestore` intent → `TogglePause` and `toggle_pause_restore()` →
  `toggle_pause()`. Contract in `docs/08-ui.md` § Menu structure; locked by
  `tests/core/test_reducer.py` and `tests/ui/test_tray.py`. [S]
  **Layman:** One switch that stops Perch moving anything at all, for when you want it out of the way.
  Kind: feature.
  Source: in-session 2026-07-18.

- ✅ [PERC-0012] **Fix tray snap-preset translations.**
  Done 2026-07-18. The tray snap labels in `src/perch/ui/tray.py` were marked
  with bare `QT_TR_NOOP` (empty context) but looked up under context
  `perch.ui.tray`, so their translations never resolved. Migrated to
  `QT_TRANSLATE_NOOP("perch.ui.tray", …)` and regenerated
  `translations/perch_en.ts`, which was stale project-wide — the re-extraction
  also picked up the M3…M9 strings that had never been re-scanned. Locked by
  `tests/test_translations.py`. See `docs/accessibility-i18n-standards.md`
  § Marking strings. [S]
  **Layman:** The tray menu's snap options can now be translated, so they will appear in your language once a translation exists.
  Kind: fix.
  Source: in-session 2026-07-18.

---

- ✅ [PERC-0031] **State what "your config survives a reinstall or a new machine" actually means.**
  Found by an adopt-project cold read, 2026-08-26. Export / import is one of
  the nine v1 goals in docs/00-overview.md and is repeated in README.md, and it
  is the only one of them with no written sign of success anywhere in the docs.
  What exists (docs/02-state-format.md, docs/08-ui.md) describes the buttons and
  the file operations, which is a specification of the mechanism, not a criterion
  for the outcome.

  What is needed is a round-trip condition: a config exported on machine A and
  imported on machine B yields the same placements for the same windows -- or a
  named class of thing that must come across and a named class that need not.

  This is the single reason the project reads as workflow.md state 1 rather than
  state 2, despite v1.0.0 having shipped. Every other stated goal has a bar
  somewhere, several of them in docs/testing/*.md.
  Resolved (2026-08-27): docs/02-state-format.md § Export / import gains a Round-trip criterion naming three classes -- what must come across (all of config.toml), what need not (state.json: last-seen geometries, active profile/layout), and what comes across but stays inert until the hardware matches (monitor names in rules/layouts, profile topology strings). Coverage is stated honestly: the import half has tests, the export half has none that call _on_export (filed as PERC-0033).
  **Layman:** Perch promises your settings survive moving to a new computer, but nowhere says what counts as having survived.
  Kind: doc.
  Source: adopt-project cold read 2026-08-26.

- ✅ [PERC-0032] **docs/02-state-format.md and docs/08-ui.md disagree about what Export actually exports.**
  Found by an adopt-project cold read, 2026-08-26. The two documents describe
  the same button differently, and the difference is the substantive one.

  docs/02-state-format.md, Export / import: "A separate 'Include last-seen
  geometries' checkbox lets power users export state too, if they want to
  pre-seed a new machine."

  docs/08-ui.md, Sections item 8: the Export button "copies the current on-disk
  config.toml to the chosen path" -- no checkbox mentioned.

  So it cannot be settled from the docs whether last-seen geometries, which are
  literally where your windows were, travel with an export at all. Settle it
  against the shipped code and fix whichever document is wrong. Blocks the
  criterion in the sibling item, since that criterion has to say whether
  geometries are in scope.
  Resolved (2026-08-27): settled against src/perch/ui/dialog.py ImportExportPage._on_export, which reads config.toml and writes it verbatim to the chosen path -- no checkbox, no state.json. docs/08-ui.md was correct; docs/02-state-format.md was wrong and internally contradictory (its Export bullet already said state.json is excluded). Removed the checkbox sentence.
  **Layman:** Two of our own documents describe the Export button differently, and neither can be trusted until we check the code.
  Kind: doc-fix.
  Source: adopt-project cold read 2026-08-26.

- ✅ [PERC-0035] **Tray menu: a Donate item and a Report an issue item.**
  Two entries near the existing About action in src/perch/ui/tray.py
  (build_menu, around the About/Quit block).

  "Report an issue" opens https://github.com/milnet01/perch/issues.

  "Donate" offers the same destinations as .github/FUNDING.yml, which
  today lists three: GitHub Sponsors (milnet01), Patreon
  (AntsProjectsHub), and https://paybru.co.za/tip/ants-projects-hub.
  Three destinations do not fit one menu item, so this needs a decision:
  a submenu with one entry each, or a single item opening a chooser.
  Prefer the submenu -- it is one click fewer and needs no new dialog.

  FUNDING.yml is the source of truth for the list. Read it at build time
  rather than hardcoding the three URLs, so adding a funding source stays
  a one-file change; if that proves awkward, hardcode but add a test
  asserting the menu matches FUNDING.yml, because a donate link that
  404s is worse than no donate link.

  Both open in the user's browser. Under Flatpak that must go through the
  portal rather than a direct xdg-open, and the manifest currently grants
  no network or browser access -- check what QDesktopServices.openUrl
  needs inside the sandbox before assuming it works.
  Resolved (2026-08-27). Shape decided by the user: a Donate SUBMENU with
  one entry per destination, as this item recommended.

  The two open questions in this item are both settled by measurement
  rather than assumption. Reading FUNDING.yml at runtime is impossible:
  `.github/` is not shipped in the wheel, the RPM or the Flatpak
  (pyproject packages = ["src/perch"]), so there is nothing to read once
  Perch is installed. Taking this item's own fallback, the destinations
  are stated in the new src/perch/ui/links.py and tests/ui/test_links.py
  asserts they match FUNDING.yml, expanding the github / patreon / custom
  shorthands; a platform with no URL mapping fails loudly rather than
  being skipped.

  And QDesktopServices.openUrl needs NO new sandbox permission: the
  org.freedesktop.portal.OpenURI interface is reachable from the running
  Flatpak with the manifest as it stands, verified by introspecting the
  portal inside the sandbox. The manifest is unchanged.

  Both entries emit a new OpenUrl intent, handled in app.py beside
  OpenConfigFolder. Four tests: the documented menu order (updated in
  docs/08-ui.md in the same change), the FUNDING.yml parity check, the
  submenu's labels, and one asserting each entry carries its OWN url --
  that last one confirmed failing against a deliberately reintroduced
  lambda late-binding bug, which is the defect that would otherwise send
  every donor to the same page.

  Not verified by a click: no headless way to press a tray menu item. The
  menu is confirmed to EXPORT correctly over D-Bus.
  **Layman:** Two new entries in the tray menu — one to support the project, one to report a problem.
  Kind: feature.
  Source: user-request-2026-08-27.

- ✅ [PERC-0043] **Build the two documented features still missing: the tray's Windows submenu and the full Rules page.**
  Each is promised by a document and has no implementation behind it:
  `perch --settings` (docs/08-ui.md:47, and the only recovery route offered
  to a user whose tray icon is invisible); the tray's Windows submenu
  (docs/08-ui.md §Menu structure); the tray error state for a missing
  compositor (TrayIconState.ERROR and its icon ship, and nothing ever sets
  compositor_missing); and the Rules dry-run toggle and trace panel, which
  docs/07-rules-engine.md:116 makes the gate for a documented engine mode.
  Note (2026-09-01): the full per-lane findings from the 2026-08-31 sweep,
  including the ~130 LOW/INFO items these bullets only summarise, are at
  `.audit/review-code-2026-08-31-findings.md` (905 lines). That path is
  GITIGNORED, so it survives on this machine only — if it matters elsewhere,
  track it or fold the tail into these bodies before it is lost. Line numbers
  there are as at e336950, before the tranche-1 fixes.

  Sequencing, now past (`verify-delivery` ran 2026-11-30): run it after this item, not before. It works by
  running a feature against the promise made for it, and the four features here
  are documented-but-absent — so a run today would spend a full pass
  rediscovering exactly this bullet.
  Progress (2026-09-02): the line-number warning above has aged again. The
  numbers in .audit/review-code-2026-08-31-findings.md are as at e336950;
  since then tranche 1, PERC-0056, and now PERC-0057, PERC-0068, PERC-0059,
  PERC-0062 and PERC-0050 have all edited the files it cites. Treat every
  line number there as a hint and locate by symbol or quoted text instead.
  The findings themselves are still accurate where they have not been closed
  -- check a bullet's status here before acting on one.
  Progress (2026-09-19): two of the four shipped. (1) `perch --settings`:
  the instance-lock holder listens on a QLocalServer at perch.sock beside
  the lock (src/perch/instance.py InstanceChannel); a second
  `perch --settings` asks it to open the dialog and exits 0, and with no
  Perch running it starts and opens the dialog. Verified end to end with
  two real processes for the running case; the not-running case shares
  open_dialog and was not run end to end. (2) compositor_missing is set
  in UI-only mode (MockBackend, initially or after a failed start), and a
  save now refreshes only the config fields of TrayState, so
  backend_degraded / awaiting_extension survive (lane 9 open question).
  Still open: the tray's Windows submenu and the Rules dry-run toggle +
  trace panel.
  Decided by the user (2026-09-19): the tray Windows submenu gets simple
  per-window actions -- Forget this window, Exclude this window from
  Perch, Show in settings -- and docs/08's editable-geometry popover is
  trimmed to match. The Rules page is BUILT as documented: add and edit
  rules (reusing MatchEditor / GeometryEditor), the dry-run toggle and the
  trace panel.
  Split (2026-09-25): the two shipped halves moved to PERC-0077 so the
  1.2.0 changelog cites a shipped item. This item now covers the Windows
  submenu and the Rules page only.
  Progress (2026-09-25): the Rules table truncates its Name, Match and
  Apply columns while Context stretches (seen in
  docs/screenshots/settings-rules.png at 1280px). Size those columns to
  their contents when the page is rebuilt, then re-take the screenshot and
  send it to the ants-projects-hub-website session.
  Re-confirmed (2026-11-30 full review): review-code lane 10 HIGH
  (dialog.py:706, Rules page only reorders and deletes: no Add rule,
  per-rule editor, inline validation, Dry-run, trace panel) and lane 11
  HIGH (tray.py:83, TrayState.windows is never set or read; no Windows
  submenu). verify-delivery agrees. Tray "Save current as new layout"
  and "Manage layouts" are filed separately (PERC-0109).
  Shipped 2026-12-07: the Rules page adds and edits rules
  (RuleEditorDialog, shared ApplyEditor), with a dry-run toggle and a
  50-entry Rules trace fed by the reducer; dry run holds back only
  [[rules]] decisions and switches off when the dialog closes. The
  tray's Windows submenu lists managed windows with Forget, Exclude and
  Show in settings, rebuilt after 500 ms of quiet. Two review lanes ran
  and their findings were fixed. Still to do: re-take
  docs/screenshots/settings-rules.png and send it to the
  ants-projects-hub-website session (batch 17 or the next release).
  **Layman:** Four things the manual says Perch can do that it currently cannot do at all.
  Kind: implement.
  Source: review-code 2026-08-31 (lanes app-shell, ui-shell, ui-dialog).

- ✅ [PERC-0044] **Make the Sway and Mutter backends' declared capabilities honest.**
  Both declare can_observe_geometry and can_observe_outputs true and emit
  no observation signal at all; neither polls either, despite Mutter's
  STATUS.md saying it does. docs/03-backend-interface.md:230 gates
  restore-on-open on that bit, so the product's headline feature is dead on
  both. Mutter also declares can_register_hotkeys against a gschema its own
  STATUS.md says is not shipped, which denies GNOME users the fallback
  grabber. Set the bits to what is true, then implement the event paths.
  Resolved (2026-09-19), honesty half: Sway and Mutter now declare
  can_observe_geometry and can_observe_outputs False, and Mutter
  can_register_hotkeys False (no gschema ships); notes, both STATUS.md
  tables, Mutter STATUS's false "polls via list_windows" line and docs/06
  agree, and both capability tests pin the values. The event-path half
  needs a live Sway / GNOME session and is PERC-0073.
  **Layman:** On GNOME and Sway, Perch never notices a window opening — silently, with no error.
  Kind: fix.
  Source: review-code 2026-08-31 (lane backend-iface-stubs).

- ✅ [PERC-0045] **Target the requested window in the Hyprland dispatchers.**
  moveactive, resizeactive, movewindow and fullscreen all act on the active
  window and take no selector; the window-targeted forms are
  movewindowpixel, resizewindowpixel and movetoworkspacesilent. The
  dispatch helper only checks the reply is "ok", so acting on the wrong
  window reports success.
  Parked (2026-09-02), and not for lack of time. The fix means replacing
  moveactive / resizeactive / movewindow / fullscreen with the
  window-targeted dispatchers, and Hyprland's dispatcher grammar cannot be
  verified from this machine -- there is no Hyprland session here, and the
  repo has no reference for which dispatchers accept a `,<window>` selector.
  The raw finding names three targeted forms (movewindowpixel,
  resizewindowpixel, movetoworkspacesilent) and none for the monitor move or
  for fullscreen, so those two need an answer before anything is written.
  Guessing at another tool's CLI is how a backend silently moves the wrong
  window and reports success, which is the defect this item exists to fix.
  Start by settling the grammar against Hyprland's own dispatcher
  documentation or a live session, then write it.
  Re-found 2026-11-30 (review-code 09 C2/H1/H2; verify-delivery lane 7's
  fake hyprctl received `moveactive exact 50 60,address:0xabc`). Extra
  detail: set_state(NORMAL) sends `fullscreen 0` which toggles the
  focused window; FULLSCREEN uses mode 1, which is Hyprland's maximise.
  Map MAXIMIZED→mode 1, FULLSCREEN→mode 0 and fix docs/06 §Hyprland
  Window state with the code.
  Shipped in 294a586: window-targeted commands, Lua from 0.57 (verified
  live on 0.57.2), legacy grammar per the 0.54 wiki (not run live);
  MAXIMIZED supported via fullscreen state 1.
  **Layman:** On Hyprland, Perch moves whichever window has focus instead of the one it meant.
  Kind: fix.
  Source: review-code 2026-08-31 (lane backend-iface-stubs).

- ✅ [PERC-0046] **Give the compositor JavaScript a static-analysis gate, and fix what it finds.**
  The repo has no package.json, so check-code's detection table never
  selected eslint or tsc and 750 lines of shipped JavaScript have had no
  static analysis. What one pass would have caught: setInterval used in
  main.js where QJSEngine has no such builtin, which kills the whole
  windowAdded handler; an unused binding in extension.js; a deprecated
  global log(). Beyond a linter's reach and also open: main.js asserts both
  that QTimer.triggered.connect works and that it does not, the Plasma 5
  name sendClientToScreen with a silent read-only-property fallback, and
  the GNOME extension discarding the accel argument it is passed.
  Resolved (2026-09-19): ESLint 10 (package.json, eslint.config.js with
  each runtime's own globals) runs in both gates; its first pass found
  exactly the lane's lint-level findings. A probe of kwin_wayland
  --virtual settled the rest: no setTimeout/setInterval/Qt; QTimer's
  signal is `timeout`, and `triggered` is undefined, so the geometry
  debounce threw on EVERY frameGeometryChanged -- Perch on KWin never
  received WindowGeometryChanged. main.js now has one singleShot() helper
  for the debounce and the WM_CLASS retry; sendClientToScreen does exist
  on Plasma 6, and the read-only w.output fallback became an explicit
  "unsupported" error; a swallowed poll exception is now printed. Script
  version 1.1.3. Extension: console.warn for the deprecated log(), unused
  monitor removed, register_hotkey refuses with a reason instead of
  ignoring accel. New live test moves a real Qt window on the virtual
  KWin and waits for the geometry event: red on the old script, green now.
  The KWin test harness now uses sdbus's FreedesktopDbus (a hand-declared
  org.freedesktop.DBus class clashed with the backend's).
  **Layman:** The code Perch runs inside your desktop has never been checked by any tool.
  Kind: fix.
  Source: review-code 2026-08-31 (lane compositor-scripts); check-code 2026-08-31 tool gap.

- ✅ [PERC-0047] **Close the remaining X11 EWMH and ICCCM defects.**
  Eight survive the 2026-09-01 fix pass, which took the unmap-as-close and
  the negative-coordinate OverflowError. ScrollLock is missing from the
  modifier-mask permutations, so a hotkey silently dies with ScrollLock on;
  a server without RandR raises AttributeError out of start() rather than
  degrading, and the except BadAccess written for it cannot execute; every
  KeyPress refires the hotkey with no repeat filter; and the disjoint
  branch of outputs._intersect returns a zero-size rect that becomes an
  output's work area. close_window calls d.kill_client, which closes the
  client's whole connection and every window it owns with no save prompt,
  where docs/03:190 documents only WM_DELETE_WINDOW. There is no de-iconify
  path at all -- _NET_ACTIVE_WINDOW is interned and never used -- so
  can_set_state=True over-claims. None of the seven files imports logging
  or defines a module logger, against coding-standards.md:74, so a Perch
  that has stopped seeing windows produces no evidence at all. And the
  accelerator parser splits on "+", making the legal PortableText "Ctrl++"
  unregisterable. Two doc-side items belong with these and are carried by
  the documentation item instead: docs/04 Reading geometry describes a
  _NET_FRAME_EXTENTS subtraction the code correctly does not do, and
  docs/04:32 bans d.sync() absolutely while docs/04:117 requires catching
  an asynchronous BadAccess, which needs it.
  Resolved (2026-09-03): all eight closed.

  ScrollLock now joins the fan-out — the grab set is the power set of the
  three lock bits, compute_scrolllock_mask resolves the bit the way NumLock's
  is resolved, and normalise_modifier_state strips all three. A server
  without RandR degrades instead of killing start(): python-xlib binds the
  xrandr_* methods only when the extension is present, so its absence
  arrives as AttributeError rather than the BadAccess the handler named, and
  both the event subscription and list_outputs now catch it and log.
  Autorepeat is filtered by dispatching KeyRelease and remembering each
  release timestamp — a KeyPress matching the last release of the same key
  is the key still held. _intersect returns the output's own geometry when
  the workarea misses it, rather than the zero-size rect that became
  work_area and made every snap on that output produce a zero-size window.
  close_window no longer calls kill_client: docs/03 scopes it to a request,
  so a window advertising no WM_DELETE_WINDOW raises BackendUnsupported
  instead of having its client's whole connection torn down. set_state
  (NORMAL) sends _NET_ACTIVE_WINDOW, but only after reading the window's
  state and finding it iconified — activating also raises and focuses, so
  sending it unconditionally would shuffle focus across every window a
  layout touches. The sites that swallowed a lost connection, a failed
  _NET_CLIENT_LIST read or an unreadable window now say so, through a module
  logger in each of the three files that has something to log. The other
  three x11 modules have no except block at all — geometry.py's docstring
  says its errors propagate to the caller — so a logger there would have
  been unused code, and none was added.
  "Ctrl++" parses: a trailing "+" is the plus key, not a dropped separator.

  Verified: every new test was run against the pre-fix tree first and 15
  failed there; two are over-rejection guards that passed pre-fix and are
  labelled as such. The autorepeat premise was measured rather than assumed
  — holding a grabbed key against a live Xvfb server delivered 15 KeyPress
  events over 1.2 s, which the filter collapses to one. Suite 904 passed,
  20 skipped, up from 886. ruff, mypy and the drift analyser clean; the
  analyser's perch_drift count is unchanged.

  Also settled: the lane's open question "does the hotkey path fire at all?"
  is answered yes — an Xvfb probe confirmed a passive grab delivers KeyPress
  to root without KeyPressMask, so root's mask needs no change. A live
  autorepeat test was written and then withdrawn: openbox stops
  XTEST-synthesised keys reaching the grab, which test_live_openbox.py's own
  header already records, so the test would only have been flaky.

  Not taken here. key_capture.py's portable_to_xdg has the same "+" defect,
  but PERC-0058 owns that function as the zombie it names, so the fix
  belongs with the decision on whether it lives. Left where the lane filed
  them, outside this item's eight: the ICCCM timestamp in
  build_close_message, AtomTable.name_for's linear scan, the latin-1 WM_NAME
  decode, the unused caches, and the interlaced-mode refresh. Adding
  build_active_window_message tips ewmh.py over the analyser's god-file
  threshold; that module is a cohesive set of small protocol builders and
  splitting it would be over-engineering.
  **Layman:** Several X11 corner cases where a hotkey stops working or Perch fails to start.
  Kind: fix.
  Source: review-code 2026-08-31 (lane backend-x11).

- ✅ [PERC-0048] **Fix the KWin portal Request/Response ordering and its uncaught fallback.**
  _await_response installs the signal match after issuing the call that
  triggers it, which for CreateSession completes immediately; the module's
  own comment states the required order. The documented fallback to
  KGlobalAccel then does not happen: no except clause for
  BackendDisconnectedProvider exists anywhere in src/, so the failure
  aborts startup instead of degrading. Derive the request path from
  handle_token and subscribe before the call.
  Resolved (2026-09-19): new src/perch/portal.py call_with_response
  subscribes at the path predicted from the unique bus name and
  handle_token, then calls, and follows a portal that ignores the token.
  CreateSession and BindShortcuts both go through it (BindShortcuts
  carried no handle_token before). choose_provider now catches
  BackendDisconnectedProvider on the probed path and falls back to
  KGlobalAccel; an explicit PERCH_HOTKEY_PROVIDER=portal still raises.
  Both defects proved red against the old provider with a fake portal
  that replies during the call. docs/05 corrected on the flow, on the
  fallback, and on stop(), which never closed the session. PERC-0064's
  note that this file already solved the ordering was wrong; autostart
  can now reuse the helper.
  **Layman:** On Flatpak, the preferred way of registering shortcuts times out instead of working.
  Kind: fix.
  Source: review-code 2026-08-31 (lane backend-kwin).

- ✅ [PERC-0049] **Decide the single-instance question and implement the answer.**
  Four independent lanes looked for a guard and found none: no QLockFile,
  no flock, no pidfile anywhere in src/. docs/01-architecture.md:37 simply
  asserts "There is one process". Consequences already identified: two
  reducers writing one state.json through a fixed temp filename, and a
  suppressed SdBusRequestNameExistsError that lets the second instance
  believe it owns the bus name so every command times out. The 2026-09-01
  pass made the startup failure survivable; it did not answer whether the
  second instance should refuse or degrade.
  Decided by the user (2026-09-19): a second instance REFUSES to start,
  with a short message, and exits.
  Resolved (2026-09-19): src/perch/instance.py takes a QLockFile at
  $XDG_RUNTIME_DIR/perch.lock (state dir if unset or relative), stale
  time 0 so only a dead holder is recovered; cli() reports on stderr, in
  the log and in a dialog, then exits 1. kwin _default_bus_setup now
  re-raises SdBusRequestNameExistsError unless the owner's PID is this
  process (a restart within one run). Tests: tests/test_instance.py and
  tests/backend/kwin/test_bus_name.py on a private dbus-daemon; the
  bus-name test proved red against the old suppression. docs/01 states
  the rule, and that a Flatpak and a native copy do not share the lock.
  **Layman:** Nothing stops two copies of Perch running and fighting over the same saved file.
  Kind: implement.
  Source: review-code 2026-08-31 (lanes app-shell, core-state, config, backend-kwin).

- ✅ [PERC-0050] **Close the audit's security findings.**
  All calibrate low against docs/security-standards.md, which puts a
  same-UID attacker out of scope — filed because each is cheap and one is
  arguably not that case. The KWin D-Bus service resolves any caller's
  CommandDone payload into the state store with no sender check; the GNOME
  extension exports close_window and set_geometry to any session-bus caller
  with no validation, reachable by a Flatpak holding --socket=session-bus;
  the Hyprland backend falls back to a world-writable /tmp/hypr socket path
  built from an unvalidated instance signature; the config temp file is
  opened without O_NOFOLLOW; and XDG directories are created 0755 where the
  spec requires 0700, which does expose to other users on a shared machine.
  Two more calibrated UP rather than down and belong here. A user-authored
  `title` regex is compiled and run with re.search against window titles --
  attacker-controlled by any application the user runs -- with no length
  cap and no timeout, on the single thread driving both Qt and asyncio, so
  a catastrophic-backtracking pattern freezes the whole tray; it is
  reachable through config import, which the UI offers as a feature. And
  the import path reads the picked file twice and writes the bytes from the
  FIRST read, so a file changing between the two is written unvalidated,
  against the security standard's claim that every loaded document is
  validated.
  Resolved (2026-09-02): five closed here, one closed in half, one split out.

  paths.ensure_dir creates 0700 and re-applies the mode to a directory an
  older install left at the umask default. The config temp file is opened
  O_NOFOLLOW -- the target is still resolved deliberately, since a
  symlinked config.toml is the supported dotfiles workflow and a symlinked
  .tmp never is. Hyprland's instance signature is validated against
  ^[A-Za-z0-9_.-]+$ before it is joined under $XDG_RUNTIME_DIR or /tmp.
  PerchKWin1 pins the unique bus name that sends ScriptReady -- the script
  Perch loaded itself -- and drops every later call from anywhere else,
  which covers CommandDone and every other method feeding the reducer and
  the state store, not just the one the finding named. And the import path
  validates the bytes it will write: loader.validate_text takes the text
  already read, where _load_and_validate re-read the file, so a file
  changing between the two reads was written unvalidated.

  The GNOME extension is closed in half. set_geometry now checks its
  arguments -- integer coordinates and positive extents in range, a
  non-negative desktop index, a string monitor -- rather than handing
  JSON.parse's output to Mutter. Authenticating the CALLER is PERC-0070: the
  extension exports through Gio.DBusExportedObject.wrapJSObject, whose
  handlers never see the invocation, so there is no sender to compare
  without rewriting the D-Bus plumbing, and it cannot be written blind
  without a GNOME session to test on.

  The title-regex ReDoS is PERC-0069, split out because no cheap guard
  closes it. A pattern-length cap does not help -- `(a+)+$` is eight
  characters -- and capping the subject reduces the blowup without removing
  it while silently breaking long titles. Python's re has no step budget
  and no timeout, and a thread running it cannot be killed. The three real
  candidates are recorded there; one has to be chosen before anything is
  written.

  Ten tests; seven fail against the pre-fix tree. The three that pass there
  are guards -- a valid signature still accepted, socket probing still
  declining without one, and an in-process call still allowed when there is
  no D-Bus sender to compare. node --check confirms the extension parses.

  Noticed next door, not fixed: tests/backend/kwin/test_backend.py leaks a
  KGlobalAccelProvider._pump_signals task that prints a cross-loop
  RuntimeError at teardown. Pre-existing -- it reproduces with this run's
  tests deselected -- and it belongs to the test-suite review, PERC-0063.
  **Layman:** Tightening a few places where Perch trusts input it should check first.
  Kind: security.
  Source: review-code 2026-08-31 (lanes backend-kwin, compositor-scripts, backend-iface-stubs, config).

- ✅ [PERC-0051] **Reconcile the documentation the audit found contradicting the code.**
  Roughly thirty places where a lane named the DOCUMENT as the wrong side,
  left unfixed because each needs a contract decision rather than an edit.
  The largest: docs/05-backend-kwin.md §Pre-placement hook and
  docs/03-backend-interface.md both describe a can_preplace_windows feature
  and a QueryPlacement method that CHANGELOG.md:269 records as deliberately
  removed; docs/04-backend-x11.md §Reading geometry describes a
  _NET_FRAME_EXTENTS subtraction the code correctly does not do;
  docs/08-ui.md promises mutators with no callers; and the KWin command
  vocabulary is documented only in docs/11-roadmap.md, a milestone log,
  rather than in the design doc that calls itself authoritative. Route
  through review-contract rather than editing piecemeal.
  Added 2026-09-19 (found closing PERC-0044): docs/03 §Capability
  negotiation says the core reads capabilities at startup and on every
  backend_connected, and that every UI feature is conditional on one; it
  also says restore-on-open is gated on can_observe_geometry. Nothing
  outside src/perch/backend/ reads any capability field.
  Progress (2026-10-02): docs/03 done for its two listed items. The user
  chose to fix the doc, not the code: §Capability negotiation now says
  the core reads no capability and handles BackendUnsupported per call
  (the gating idea is filed as PERC-0090), and can_preplace_windows is
  described as claimed by no backend since M9.f.15. Next: docs/05
  §Pre-placement hook and its capabilities block, docs/04 §Reading
  geometry, docs/08's mutators, then the KWin command vocabulary.
  Added 2026-11-30 (full review, area F): (1)
  docs/05-backend-kwin.md:200 says the script exports an `Outputs()`
  method; the command is `queryOutputs` (main.js, protocol.py) -- plain
  doc fix. (2) docs/05:127 'Probe $KDE_SESSION_VERSION >= 6 ... Refuse
  older Plasmas': nothing reads the variable, KDE_SESSION_VERSION=5
  starts fine -- decide doc or code (the code side would be
  kwin/backend.py start). (3) docs/06-backend-stubs.md:8 says restore on
  open is unsupported on all three stubs, yet hyprland/backend.py:77
  declares can_observe_geometry=True -- decide which is true. Sources:
  check-doc-facts, verify-delivery, review-code 2026-11-30.
  2026-11-30 (area B), code side of docs/05:127: KWin start never reads
  KDE_SESSION_VERSION, so Plasma 5 is not refused (verify-delivery:
  KDE_SESSION_VERSION=5 starts OK). backend/kwin/backend.py
  _probe_session_env checks only XDG_SESSION_TYPE and
  XDG_CURRENT_DESKTOP. User ruling 2026-11-30 (promises are built): add
  the check there, refuse <6 with BackendUnavailable, plus a test.
  Records: review-code lane 05, verify-delivery.
  Added 2026-11-30 (leftovers from areas B and C), each verified:
  - docs/04-backend-x11.md:48 maps UnmapNotify to window_closed;
    x11/backend.py:661 reconciles the client list instead (unmap is
    iconify). :32 'Never call d.sync()': x11/hotkeys.py:246 calls
    display.sync() on purpose to surface BadAccess; state the exception.
    docs/04 frame-extent subtraction is already in this item.
  - docs/05-backend-kwin.md:187-195 says install is skipped when the
    version matches; install.py:215 also compares a content digest.
    :106 WindowAdded payload lists no `parent`, `resizable` (main.js
    sends both; the identity table at :305 has them). :110 omits that
    currentDesktopChanged also emits OutputsChanged (main.js:467).
    Lifecycle 1d waits 2 s for WindowAdded/OutputsChanged; code waits
    for ScriptReady (SCRIPT_READY_TIMEOUT_S, backend.py:94).
  - docs/03-backend-interface.md:269 says the mock has pre-seeded
    windows and outputs; mock.py MockBackend starts empty.
  - Item (3) of the earlier 2026-11-30 note (docs/06:8 Hyprland) is now
    tracked by PERC-0229.
  2026-12-04 (b051a37, batch 5): code side done -- KDE_SESSION_VERSION
  below 6 is refused (test_plasma_5_is_refused). Also settled in docs/05
  with that change: item (1) Outputs() now says queryOutputs; Lifecycle 1a
  and 1d match the code; the leftover about currentDesktopChanged is moot
  (the script no longer sends OutputsChanged on a desktop switch). Still
  open on the doc side: the rest of this item.
  Shipped 2026-12-23: 6518504, dd31b2a, 00e5025.
  **Layman:** The manual describes things the code does not do, and vice versa.
  Kind: doc-fix.
  Source: review-code 2026-08-31 (all ten lanes).

- ✅ [PERC-0052] **Audit tranche 1a: the config and state persistence data-loss defects.**
  Thirteen findings, each verified against source before it was touched.
  state.json: a file from a newer Perch was discarded then rotated into
  .bak and overwritten (CRITICAL); a malformed record raised KeyError past
  the handler so the .bak fallback never ran; the dirty flag was cleared
  after the write rather than with the snapshot, dropping a geometry saved
  mid-flush. config.toml: a missing primary beside an intact backup seeded
  defaults over it; a too-new schema was treated as corruption and answered
  by loading the older backup; UnicodeDecodeError and OSError skipped the
  fallback entirely; the first-run seed bypassed the atomic recipe;
  os.replace rotated a symlinked config, detaching a dotfiles link; a
  failed write left a stray .tmp. Layout writer: `type` was serialised as a
  TOML array its own reader refuses (CRITICAL), and fractional percents
  were rounded away on every re-serialise. Also fixed, found by the suite
  rather than by review: load_or_create paired an explicit config_path with
  a backup defaulted to the real user's ~/.config/perch/config.toml.bak.
  Six regression tests added; the state-store one proved red by reverting
  the latch.
  **Layman:** Nine ways Perch could lose your saved windows or your settings file, all closed.
  Kind: fix.
  Source: review-code 2026-08-31 (lanes core-state, config); closed 2026-09-01 in 810c1c4.

- ✅ [PERC-0053] **Audit tranche 1b: the settings dialog's commit path.**
  Six findings. The Rules and Exclusions panes never refreshed their
  baseline after a successful commit, so a second commit re-applied the
  first delete against the original index -- which by then addressed a
  surviving entry. A failed save rolled back the document but not the
  panes' dirty state, so panes that had already committed reported clean
  and were never committed again, losing their edits silently. Adding a
  layout then renaming it registered the new name as its own original, so
  the add step was skipped and a description was written to a table that
  was never created. A suppressed profile delete left the index remap
  assuming it had happened, sending every later field write to the wrong
  profile. And a confirmed import left the dialog holding the pre-import
  document, so the next Apply from any pane undid the import. commit() and
  mark_committed() are now separate, with the freeze happening only after
  the write to disk lands.
  **Layman:** Clicking Apply then OK could delete a rule you never touched. Fixed.
  Kind: fix.
  Source: review-code 2026-08-31 (lane ui-dialog); closed 2026-09-01 in 810c1c4.

- ✅ [PERC-0054] **Audit tranche 1c: startup, teardown and backend lifecycle.**
  Nine findings. `await backend.start()` ran unguarded after the tray was
  already visible -- found independently by four review lanes, the highest
  agreement in the sweep -- and now degrades to the UI-only mode docs/01
  has always described; state_store.load() beside it was equally
  unguarded. KWin's stop() was gated on a flag set on start()'s last line,
  so any earlier failure left the bus name held and the injected script
  running inside the compositor with nothing owning it; start() now unwinds
  through stop(), which is idempotent. X11 read an ICCCM iconify unmap as a
  close, emitting the terminal window_closed for a live window that nothing
  could then restore (CRITICAL), and negative coordinates raised
  OverflowError outside the error taxonomy because the wire packing is
  unsigned (CRITICAL). Hyprland's event reader returned silently on EOF
  leaving the backend marked healthy, and its connection guard had an empty
  body. Teardown now cancels in-flight intent tasks and guards each stop
  independently, per docs/01 Teardown order; intent-task exceptions are
  retrieved so they reach perch.log.
  **Layman:** Perch no longer dies with a traceback when a backend cannot start.
  Kind: fix.
  Source: review-code 2026-08-31 (lanes app-shell, backend-x11, backend-kwin, backend-iface-stubs); closed 2026-09-01 in 810c1c4.

- ✅ [PERC-0055] **Audit tranche 1d: the documentation corrected alongside those fixes.**
  Fixed in the same commit as the code, per the project's
  no-documentation-debt rule. docs/01-architecture.md Teardown order cited
  `perch/core/shutdown.py`, a file that does not exist -- found by two
  independent lanes -- and its step list omitted the reducer stop entirely;
  both corrected, with the independent guarding of steps 3 and 4 stated.
  docs/08-ui.md now records that a confirmed import closes the dialog and
  why that is load-bearing rather than a convenience, and carries a new
  section documenting the commit/mark_committed protocol every page
  implements. CLAUDE.md rule 14 was applied to both: each records what was
  just built rather than changing direction for work still to come, which
  is the amendment instance that does not re-arm the cold-read gate.
  **Layman:** Three places where the manual described something that was not true.
  Kind: doc-fix.
  Source: review-code 2026-08-31 (lanes app-shell, core-state, ui-dialog); closed 2026-09-01 in 810c1c4.

- ✅ [PERC-0056] **Repair the project's own gates and packaging scripts.**
  Nine findings, none covered elsewhere. docs/10-packaging.md claims the
  AppImage is validated by extracting it in a bare ubuntu:22.04 container;
  that check exists nowhere, and the only real one runs `--version`, which
  __main__.py states exits before touching Qt -- so the bundle's whole
  reason for existing is unverified and release.yml ships it. harvest-libs.sh
  swallows three `dnf install` failures with `|| true` and nothing asserts
  the harvested count is non-zero, which is how that unverified bundle
  becomes a published AppImage that cannot load the xcb plugin. The
  docs-drift hook offers "open a tracking TODO" as a resolution, which the
  no-documentation-debt rule forbids by name, and it diffs the working tree
  against HEAD so it is silent once the turn is committed -- wrong in both
  directions. ci_lockstep_check.py drops any `run:` step with no `name:`, so
  an unnamed check in ci.yml leaves local_CI.sh printing "safe to push".
  intent_dispatch_audit.py classifies only top-level statements, so a stub
  wrapped in an `if` counts as real work. entrypoint.sh exports
  LD_LIBRARY_PATH to every child, so opening a link launches the host
  browser against AlmaLinux 8 libraries. generate-pip-sources.sh fetches and
  executes an unpinned `master` generator with no `curl -f`. flatpak-build.sh
  does not assert its manifest rewrite matched anything. obs.sh discards and
  silences an `osc add` failure, then commits without the tarball.
  Resolved (2026-09-02): all nine closed, each checked against
  current source first. The AppImage now proves itself -- build.sh's last
  step extracts it on a bare ubuntu:22.04 and resolves the xcb plugin's and
  Qt Core/Gui/Widgets/DBus's library closure against the host-provided
  soname list harvest-libs.sh writes out, so the harvest and the check
  cannot drift; harvest-libs.sh no longer tolerates a dnf failure and
  asserts a non-zero harvest. The docs-drift hook dropped its
  tracking-TODO resolution and now looks at unpushed commits as well as the
  working tree, so it survives the commit. generate-pip-sources.sh pins the
  generator to a commit and fetches with curl -f; flatpak-build.sh fails
  unless its rewrite matched exactly one module; obs.sh aborts on any osc
  add failure but "already tracked"; ci_lockstep_check.py reports an
  unnamed run: step instead of dropping it; intent_dispatch_audit.py
  descends into compound bodies while counting an effectful guard condition
  as real work; entrypoint.sh records the host library path and
  src/perch/hostenv.py restores it at every spawn site.

  Verified rather than assumed: a full AppImage build ran the new check,
  which passed and, with one soname removed from the allowed set, failed
  naming it. tests/test_hostenv.py is six tests, three of which fail
  without the fix. local_CI.sh: "All CI checks passed -- safe to push",
  830 passed on each of 3.12/3.13/3.14.

  The first version of the bare-container check was wrong -- it scanned
  every bundled .so with an incomplete search path and reported Qt's unused
  database/GTK/speech/Wayland plugins as missing libraries. Running it is
  what caught that.

  The lane's LOW/INFO tail and its three open questions are PERC-0065.
  **Layman:** The checks that decide whether Perch is safe to release have holes in them.
  Kind: fix.
  Source: review-code 2026-08-31 (lane tooling).

- ✅ [PERC-0057] **Close the rules-engine and state semantics the docs specify and the code does not implement.**
  Eleven findings. profiles.default_layout is parsed, seeded in the sample
  config and editable in the dialog, and nothing reads it -- docking
  activates the profile and applies no layout. The most-recently-focused
  rule is stated three times (docs/09:50, :163, layouts.py:6) and the
  reducer has no focus tracking at all, so activating a layout stacks every
  matching window on one rectangle. identity.py returns a shared
  "app:unknown" for any window with neither app_id nor wm_class, so
  unrelated windows overwrite each other's geometry, while its docstring
  claims a skip the reducer does not perform. catch_all short-circuits
  before every other field and parse_match accepts the combination, so one
  typo matches every window. monitor='all' validates and then fails on
  every apply. Percent geometry is never clamped, so docs/07:81's "a rule
  cannot push a window off-screen" does not hold. The remembered-window
  store has no quota, LRU or age eviction and records windows the exclusion
  layer says must never be remembered. _opt_str exists twice and has diverged on whether an empty string is
  valid. Three more sit in the apply path: the BackendUnsupported maximize
  fallback resolves the work area of the window's cached pre-move monitor
  rather than the resolved target, which docs/02:152 and docs/07:94 both
  specify; resolver's unmaximize_first requires a geometry, while
  docs/07:89 makes it unconditional on an explicit maximized=false --
  precisely so a following move lands on Mutter -- so that move is dropped
  on the backend the rule exists for; and the layout loop returns on the
  FIRST matching entry where docs/09:31 says last one wins, which may be
  the document's error rather than the code's and needs deciding.
  Resolved (2026-09-02): nine of the eleven fixed. default_layout is
  applied on profile activation and the loader now rejects one naming no
  declared layout; identity.UNKNOWN_IDENTITY and excluded windows are
  refused by a single Reducer._remember guard covering both write paths;
  catch_all combined with any other match field is rejected at parse time
  and in the settings dialog, which builds the dataclass directly;
  monitor='all' is rejected when the config loads rather than on every
  apply; percent geometry is clamped like the absolute branch;
  unmaximize_first is unconditional on an explicit maximized=false, so a
  monitor or desktop move is no longer dropped on Mutter; the maximize
  fallback resolves the target monitor's work area and names the rule; the
  two _opt_str copies are one shared matching.opt_str that rejects an
  empty string; and the layout loop takes the LAST matching entry, which
  is what docs/09 specifies -- rules keep first-match-wins and each
  document states its own half. Fourteen tests lock the changed
  contracts; all fourteen fail against the pre-fix tree.

  Two were split out rather than fixed, both needing a decision and not an
  edit. Most-recently-focused layout disambiguation is PERC-0066: no
  backend reports a focus order, and docs/09 §Apply semantics and
  §Implementation pointers describe different algorithms. Store retention
  is PERC-0067: no doc states a rule, and the growth is milder than the
  finding reads -- identities key on the application, not the window
  instance. docs/02, /07 and /09 record both.
  **Layman:** Several rule and layout behaviours the manual describes that do not actually happen.
  Kind: fix.
  Source: review-code 2026-08-31 (lane core-state).

- ✅ [PERC-0058] **Close the UI correctness and accessibility findings.**
  The red-outline validation docs/08-ui.md promises twice sets a Qt dynamic
  property with no stylesheet consumer anywhere in src/ -- setStyleSheet has
  zero hits -- so the only signal is a mouse-only tooltip Orca never
  announces. theming.py's default `auto` returns "system" only when
  colorScheme() is Unknown, which Plasma 6 and GNOME under Qt 6.8 never
  report, so it installs Fusion plus a hardcoded palette over Breeze and
  over any high-contrast scheme the user chose, with no config value that
  leaves the palette alone. The documented backend-disconnect notification
  never fires. rules_model._summarise_geometry and
  entry_editor.summarise_apply have diverged: one handles all four
  GeometryExpr members and the other three, and they render identical
  values differently, so two tables disagree on screen. icons.py returns a
  null QIcon with no log line, making Perch's only surface invisible
  silently. status.py connects plain closures Qt cannot auto-disconnect, so
  the backend outliving the tray raises on a deleted C++ object.
  portable_to_xdg is a zombie -- the live portal boundary uses a private
  copy. Plus untranslated user-facing strings across four lanes and two
  missing setAccessibleName calls.
  Inherited from PERC-0047 (2026-09-03): portable_to_xdg splits its
  accelerator on "+" and drops empty fields, so the legal PortableText
  "Ctrl++" loses its key — the same defect fixed in the X11 hotkey parser
  that day. It was left here rather than fixed there because this item
  already owns the question of whether that function lives at all: the lane
  found it is a zombie, with the live portal boundary using a private copy.
  Decide the zombie first. If it stays, the fix is the one now in
  backend/x11/hotkeys.py parse_portable_accel — a trailing "+" splits to two
  empty fields, and that pair is the plus key rather than a dangling
  separator. If it goes, the defect goes with it.
  Resolved (2026-09-19): all sixteen lane-8/9 findings tagged PERC-0058
  closed; tests proved red on the pre-fix tree first. Zombie: deleted
  portable_to_xdg and xdg_to_portable. The live translator
  kwin/hotkeys.py _portable_to_xdg_accel had the same "+" defect, so it
  now maps "Ctrl++" to "CTRL+plus"; docs/03 also wrongly named Hyprland
  as a portal user. theme=auto now always defers to the platform
  (colorScheme() read Dark on this Plasma session) and a live switch
  back restores it. Disconnect notification: docs/08 corrected, not
  implemented -- no reconnect exists and a clean stop emits the same
  signal, so the balloon would fire on every quit and promise a retry.
  One summariser pair now lives in ui/rules_model.py; entry_editor's
  copy is gone. Save refusal shows the ConfigEditError text and opens
  the failing page. local_CI.sh green.
  Correction (2026-09-19): the backend-kwin lane also tagged two
  untranslated backend_error strings in kwin/backend.py register_hotkey
  as PERC-0058, and the close above missed them. They were fixed under
  PERC-0060, which rewrote that handler.
  **Layman:** Validation that shows nothing, a theme override that ignores your desktop, and keyboard gaps.
  Kind: fix.
  Source: review-code 2026-08-31 (lanes ui-shell, ui-dialog).

- ✅ [PERC-0059] **Close the remaining config robustness findings.**
  Four findings left after the 2026-09-01 pass. There is no stale-document
  or concurrent-writer guard: the dialog parses the document at open time
  and writes it whole on Apply, and atomic_write compares no mtime, so a
  hand edit made meanwhile is discarded silently on a file the docs call
  hand-editable. schema.validate accepts `schema_version = true`, since
  bool is an int in Python. validate() rejects unknown keys inside
  [general] and [exclusions] but ignores unknown top-level tables, so a
  typo'd [[rule]] is silently dropped -- against docs/07:157's "Perch does
  not silently drop bad rules". rename_layout deletes and re-appends every
  key in [layouts], and tomlkit standalone comments are not in the map, so
  comments detach from the tables they annotate; docs/02:46 calls that
  footgun release-blocking and it needs a fixture to confirm. Separately,
  state.json has no migration registry at all, while docs/02 describes one
  for both files.
  Resolved (2026-09-02): five of the six fixed, one dismissed on evidence.

  set_profile_field now applies add_profile's rules -- duplicate name,
  duplicate topology, and the topology-key shape, the last through
  profiles.validate_topology_key rather than a second copy of the rule
  (add_profile was not checking the shape either). The stale-document hole
  is closed by writer.document_digest: the dialog fingerprints the file it
  parsed and asks before replacing it, and re-fingerprints after its own
  write and after the wizard's, so the ordinary path stays silent.
  schema.validate rejects a bool schema_version and any unknown top-level
  table, so a typo'd [[rule]] is reported rather than dropped -- docs/07
  §Validation. A missing config migration raises MigrationError, which the
  loader turns into the ConfigError docs/02 §Schema reference promises,
  rather than a bare KeyError. And state.json has the registry docs/02
  describes for both files: STATE_MIGRATIONS plus migrate_state, with an
  unmigratable document latching the store read-only on the same reasoning
  as the too-new case.

  Dismissed: rename_layout does NOT detach comments. Probed directly --
  each standalone comment stays with the table it annotates across a
  rename; what the rebuild adds is a blank line after it, which is
  whitespace. The fixture the finding asked for is written and locks the
  attachment.

  Also settled, from the same lane's open questions: duplicate topology is
  a REFUSAL, not first-wins. parse_profiles has always raised, and
  select_profile's own docstring says the scan is unambiguous because of
  it, so docs/09 §Edge cases was the wrong side and now says so.

  Fourteen tests; eleven fail against the pre-fix tree. The three that pass
  there are two over-rejection guards and the rename_layout fixture, which
  passes because the finding does not reproduce.

  Not covered here: state_store.py's fixed temp filename and missing writer
  lock, which this bullet inherited from the lane. That is a second-instance
  question and belongs to PERC-0049.
  **Layman:** Editing config.toml by hand while the dialog is open still loses your edit.
  Kind: fix.
  Source: review-code 2026-08-31 (lane config).

- ✅ [PERC-0060] **Close the remaining KWin backend findings.**
  Six findings outside the portal item. docs/05:140 promises recovery when
  the script disappears on a KWin crash or restart -- nothing subscribes to
  NameOwnerChanged, so every execute() then times out forever while the
  tray still reports connected. service.py leaks a _completions entry on
  CancelledError, grows latencies_ns without bound for the process
  lifetime, and never drains the queue, so a command whose future already
  expired is still applied late. is_available() claims to mirror
  _probe_session_env and disagrees with it when XDG_CURRENT_DESKTOP is
  unset. _bg_tasks is never cancelled in stop(), and the signal pump loops
  end silently on any bus error, killing every hotkey with no error and no
  restart. install.py raises unhandled when the target path is a symlink,
  and accepts PERCH_KWIN_SCRIPT_TARGET unvalidated. Four exception classes
  subclass RuntimeError against docs/03:219's ban on further subclassing,
  all reachable from start().
  Resolved (2026-09-19): all six, plus the lane's seventh PERC-0060 tag.
  (1) KWinBackend watches NameOwnerChanged for org.kde.KWin: loss ->
  backend_disconnected; new owner -> reset the pinned script sender,
  reload the script, wait for ScriptReady, backend_connected (hotkeys are
  not re-registered; docs/05 says so). (2) service.execute pops its entry
  in a finally; latencies_ns is a deque(maxlen=LATENCY_SAMPLES);
  PollCommand skips a queued command whose caller gave up. (3)
  is_available's docstring now states it is deliberately stricter than
  _probe_session_env. (4) stop() cancels the watch and _bg_tasks; the
  hotkey pumps run under _supervise_pump, which logs and restarts. (5)
  install.py: a symlink is unlinked, a non-empty directory that is not a
  Perch script is refused (ScriptInstallRefused), a relative override is
  refused, XDG_DATA_HOME via paths.xdg_base. (6) start() and
  register_hotkey translate every non-taxonomy error (BackendUnavailable,
  BackendUnsupported); docs/03 said "four types" beside a list of six.
  (7) KWinCore deleted: main.js already converts the 1-based desktop,
  and docs/05 now says so.
  **Layman:** If KWin restarts, Perch keeps reporting itself connected forever.
  Kind: fix.
  Source: review-code 2026-08-31 (lane backend-kwin).

- ✅ [PERC-0061] **Triage the static-analysis backlog check-code surfaced.**
  The whole-tree run left findings nobody has dispositioned: vulture 79
  (largely pytest fixtures, D-Bus signal methods and lazy __getattr__
  hooks, but not entirely), yamllint 68 against tool defaults with no
  .yamllint in the repo, zizmor 14 (6 unpinned-uses, 4 excessive-permissions
  from ci.yml having no top-level permissions block, 4 artipacked),
  typos 24 after calibration (16 inside docs/screenshots PNG binaries),
  bandit 3, semgrep 2 (both defusedxml in one test), and 160 from the
  project's own analyser, mostly tier-4 metrics rather than defects. The
  work is deciding which are real, then either fixing or recording a
  calibration -- this project has no false-positive ledger and no
  audit-config.json, so two runs of the sweep cannot be compared. Authoring
  that config is part of this item. Note ruff runs with select E,F,I,UP,B,
  SIM,RUF, which omits S: two asserts that vanish under `python -O` were
  found by review rather than by the linter.
  Resolved (2026-09-19), each tool re-run today and triaged. zizmor:
  real -- ci.yml gained a read-only top-level permissions block,
  checkouts set persist-credentials false, actions pinned to commit SHAs
  (dependency-policy §3 now says how); now 0 findings. bandit: calibrated
  in [tool.bandit] (B101 type-narrowing asserts, B404) plus two inline
  nosec with reasons (Hyprland's legacy /tmp/hypr read, xdg-open argv);
  now clean. semgrep: both hits were stdlib XML parsing the repo's own
  .ts file in a test; nosemgrep with the reason. yamllint: new .yamllint
  states the repo's style (200-col warning, no document-start, on: key);
  one real comment-spacing fix; now clean. typos: _typos.toml with the
  seven checked words; now clean. vulture: real dead code removed
  (RulesPage.commit's hand copy of RulesModel.permutation, now
  original_indices; entry_editor._entry; dialog._original_layouts;
  match_editor _block._widget); tools/vulture_whitelist.py records the
  rest by group; five names deliberately stay reported (PERC-0051's three
  config/edit.py functions, and the X11 frame helpers, now PERC-0074).
  Analyser: 172 findings, mostly low dead_code/duplication metrics; the
  three drift markers and the eval/exec hit were false positives (the
  last was a new comment of mine, reworded); PollCommand's nesting
  (introduced by PERC-0060) was split into _next_or_invalidated.
  **Layman:** A pile of tool warnings nobody has sorted into real and noise yet.
  Kind: investigate.
  Source: check-code --tree 2026-08-31.

- ✅ [PERC-0062] **Fix the documentation that points at things which no longer exist.**
  Four, all verified absent on 2026-09-01. audit_config.yaml and CLAUDE.md
  both drive the project's analyser from
  /mnt/Storage/Scripts/Linux/3D_Engine/tools/audit/audit.py, on a drive that
  was retired -- so nobody following the documented command can run it; the
  surviving copy is under another project. docs/documentation-standards.md
  mandates the `/cold-eyes` skill for every new or edited design doc and
  names `/feature-test` for per-feature specs; both were retired and
  replaced by review-contract and write-test. docs/coding-standards.md:63
  cites `/audit`, replaced by check-code. And docs/06-backend-stubs.md:92
  with mutter/STATUS.md:54-57 promise a script that installs the GNOME
  extension into ~/.local/share/gnome-shell/extensions -- no such script
  exists in scripts/ or packaging/, and EXTENSION_UUID and
  BUNDLED_EXTENSION_DIR have zero consumers repo-wide. Separately,
  docs/git-commit-standards.md:57 and docs/testing-standards.md:106 both
  state local_CI.sh runs one interpreter, which has been false since it
  learned to read ci.yml's matrix. Two more of the same class. PERCH_LOG_TITLES
  is named as a privacy opt-in by docs/security-standards.md:54,
  docs/coding-standards.md:80, docs/02-state-format.md:272,
  docs/testing-standards.md:41 and logging_setup.py's own docstring, and is
  read by no code anywhere -- while logging_privacy.py:21 states the
  opposite policy outright, that redaction is unconditional. A control
  named in a security standard that nothing reads is worse than no control,
  because it invites a reader to conclude the redaction is switchable and
  audited when it is neither; decide which side is true before either
  document is trusted again. And several module docstrings still speak in
  the future tense about shipped code on a 1.1.0 release --
  core/__init__.py, state.py, reducer.py, engine.py, actions.py,
  layouts.py, identity.py -- against the project's own no-documentation-debt
  rule, whose own instruction is to grep for "planned", "will" and "not
  yet" before declaring work done.
  Resolved (2026-09-02): all four, plus the same class found elsewhere.

  The analyser: audit_config.yaml and CLAUDE.md now name the surviving copy
  at /mnt/Games/Scripts/Linux/Vestige/tools/audit/audit.py and the flag it
  actually takes -- the documented command used -c, which that argparse
  does not accept, so it was wrong twice over. CLAUDE.md's Parent context
  pointed at /mnt/Storage too and now says the drive is retired. The
  retired skills are replaced by name: review-contract for /cold-eyes,
  write-test for /feature-test, check-code for /audit, locate-defect for
  /triage, and CLAUDE.md's tooling block is rewritten around the live
  family. The one-interpreter claim in git-commit-standards and
  testing-standards is replaced by what local_CI.sh does -- reads ci.yml's
  matrix, one uv-managed venv per version under .venvs/ -- verified against
  the script.

  PERCH_LOG_TITLES is withdrawn rather than implemented. logging_privacy's
  own docstring says the redactions are unconditional and that --debug does
  not relax them; adding an opt-out would weaken a privacy guarantee for a
  debugging convenience, so the five documents and the logging_setup
  docstring now say what the code does. A reversible call, and the reasoning
  is recorded in the CHANGELOG entry.

  The GNOME extension installer is built rather than retracted:
  scripts/install-gnome-extension.py, which is what docs/06 §Flatpak and
  mutter/STATUS.md have described all along and the only consumer
  BUNDLED_EXTENSION_DIR and EXTENSION_UUID have ever had. Exercised in all
  three directions -- install, refuse without --force, replace with it --
  and covered by three tests.

  Beyond the bullet, and the same defect: the X11 and KWin backend module
  docstrings both said their commands and hotkey registration had not landed
  and would raise BackendUnsupported. Both are v1 backends and complete, so
  those were the worst instances of the class the bullet listed. app.py said
  real backends land in M4/M5, rules_model.py said per-cell editing was
  still to come when the design moved to dialog editing, and
  kwin/hotkeys.py said the portal path would take over in M8 when
  PortalGlobalShortcutsProvider is live. Fixed with the seven the bullet
  named, per the project's no-documentation-debt rule.

  Swept after: no /mnt/Storage reference outside the ROADMAP body describing
  this finding and one CHANGELOG release section, which is a frozen record;
  no retired skill name outside the same two; no remaining future-tense
  milestone claim in src/. doc_integrity clean over docs/, CLAUDE.md,
  README.md and CONTRIBUTING.md.
  **Layman:** Instructions in the repo that cannot be followed because what they name is gone.
  Kind: doc-fix.
  Source: review-code 2026-08-31 (lane tooling); check-code 2026-08-31.

- ✅ [PERC-0063] **Review the test suite, which this audit deliberately did not read.**
  review-code bans its lanes from reading the test tree, because reading
  the tests imports the author's model of what the code should do. So the
  2026-08-31 sweep covered src/ and the tooling and says nothing about
  whether the 855-test suite verifies what it claims, whether any test is
  flaky or leaky, or where coverage is absent. review-tests is the skill
  for that question and has never been run here. Two signals already argue
  for it: vulture reports large numbers of apparently-unused pytest
  fixtures, and the KWin compliance tests skip wholesale on any host
  without a live KWin -- 20 skips in the local run -- so what they cover is
  unestablished on the machine that gates the pushes.
  Resolved (2026-09-25): review-tests ran over all 84 test files in nine
  cold lanes; baseline 962 passed, 0 failed, 16 skipped. 70 findings,
  recorded verbatim in docs/reviews/2026-09-25-review-tests.md. Group A
  (host isolation) fixed as PERC-0078; the rest queued by subject as
  PERC-0079 to PERC-0083. The KWin compliance tests did not skip: on this
  Plasma desktop they ran against the live session, which PERC-0078 ends.
  **Layman:** The tests have not themselves been checked for whether they test anything.
  Kind: test.
  Source: review-code 2026-08-31 (coverage gap, stated in the run's report).

- ✅ [PERC-0064] **Close the app-shell and autostart findings the tranche-1 pass left open.**
  Six findings, none closed on 2026-09-01. autostart.py subscribes to the
  Background portal's Response only after RequestBackground has returned,
  so once a permission is stored the signal can fire first and the task
  blocks for the full 300 s timeout, logging a failure for a toggle that
  succeeded. The sibling copy in kwin/hotkeys.py:576 closes exactly this
  with a caller-supplied handle_token; this copy's options dict carries
  none, and the module docstring flags the duplication without naming the
  axis it has drifted on. is_enabled() returns False unconditionally while
  its docstring promises the config value, and sync() discards
  portal_set_autostart's return, so the granted result the PERC-0037 fix
  added reaches no caller and the state shown under Flatpak can never be
  right. In app.py there is still no cleanup path between the guarded
  backend.start() and the try block: reducer.start(), the ConfigDialog
  construction and open_dialog() can each raise, and backend.stop() then
  never runs. Smaller: one contextlib.suppress wraps both add_signal_handler
  calls, so a SIGINT failure silently skips SIGTERM -- the signal the
  session manager sends at logout; two asserts vanish under python -O; and
  a relative $XDG_CONFIG_HOME is honoured where the spec says to ignore it.
  Resolved (2026-09-19): all six findings. autostart.py now uses the
  shared perch.portal.call_with_response (subscribe first, with a
  handle_token), replacing its private copy; this item's claim that the
  KWin sibling already did this was wrong, and PERC-0048 fixed both.
  is_enabled() is deleted rather than repaired: it had no caller, and
  docs/08 cited it only to say the badge does not use it. app.main's
  teardown now covers everything after backend.start(); signal handlers
  install independently via _install_signal_handlers; the QApplication
  asserts are a RuntimeError. paths.xdg_base ignores a relative $XDG_*
  value, and autostart_dir and the icon loader use the same rule.
  Tests: tests/test_app_startup.py, test_paths.py, test_autostart.py.
  **Layman:** Turning autostart on under Flatpak can report failure for something that worked.
  Kind: fix.
  Source: review-code 2026-08-31 (lane app-shell).

- ✅ [PERC-0065] **Close the tooling lane's LOW/INFO tail, which PERC-0056 did not cover.**
  PERC-0056 closed the lane's HIGH and MEDIUM findings; these are the
  rest, and they are recorded here because .audit/ is gitignored.

  python-post-edit.sh never checks for jq, so without it the hook
  silently no-ops forever -- its header documents a no-op for a missing
  ruff only. docs_check.py's SCANNED set excludes
  packaging/appimage/README.md (a version-bearing entry in bump.json)
  and packaging/flathub/SUBMISSION.md, and its Python-floor rule cannot
  fire on pyproject.toml, the RPM spec or the Flatpak manifest. aur.sh
  copies .SRCINFO verbatim and checks only that it exists; nothing
  verifies pkgver/source against the PKGBUILD beside it, and
  version_lockstep_check.py -- which covers both -- is wired only into
  bump.json's post_check, so a manual AUR push has no gate. obs.sh
  assigns USER, clobbering it for osc, curl and every child, and an
  empty awk result yields the project name "home::perch".
  scripts/i18n-update.sh documents perch_<locale>.ts and passes only
  perch_en.ts. pyproject.toml carries a static version alongside a
  [tool.hatch.version] source with no dynamic entry, so it names two
  sources of truth and honours one (bump.json bumps both, so nothing is
  broken today). docs_check.py re-reads and re-slugs the whole target
  file for every link. version_lockstep_check.py's DATE_RE is unused.

  Three questions the lane raised and could not settle. release.yml
  checks out github.ref on the workflow_dispatch path but uploads to
  inputs.tag, so a manual backfill can attach an AppImage built from a
  different commit than the tag; the comment there calls it deliberate
  and versioning-release-standards.md does not address the dispatch
  path. Should version_lockstep_check.py join the push gate -- adding it
  to local_CI.sh alone would trip ci_lockstep_check.py's question 4, so
  it goes into both or neither. And obs.sh derives the version by
  grep|cut in two places, a third parsing method alongside build.sh's
  tomllib and bump.json's regex; they agree today.
  Resolved (2026-09-19): all eight, and the three open questions
  answered. python-post-edit.sh says so on stderr without jq.
  docs_check.py scans packaging/appimage/README.md and
  packaging/flathub/SUBMISSION.md, runs the drift rules (so the Python
  floor) over pyproject, the RPM spec, both PKGBUILDs and the Flatpak
  manifest, and caches anchors per target. aur.sh runs
  version_lockstep_check for perch and diffs .SRCINFO against makepkg
  --printsrcinfo where makepkg exists (warns otherwise). obs.sh no longer
  assigns USER, refuses an empty username, reads the version with the
  same tomllib parse as build.sh, and lost an ls|grep (SC2010).
  i18n-update.sh updates every translations/perch_*.ts. pyproject's dead
  [tool.hatch.version] table removed. DATE_RE removed. Questions:
  release.yml's dispatch path stays on the branch (the recipe may
  postdate the tag) but a new step refuses a pyproject version that is
  not the tag's, and versioning-release-standards.md now says so;
  version_lockstep_check joined BOTH gates (ci.yml docs job,
  local_CI.sh) with the ci_lockstep_check mapping.
  **Layman:** Small leftovers in the release and check scripts — none of them break a build, but each one hides something.
  Kind: fix.
  Source: review-code 2026-08-31 (lane tooling, LOW/INFO tail); deferred by the PERC-0056 pass 2026-09-02.

- ✅ [PERC-0066] **Settle and implement layout disambiguation when several windows match one entry.**
  docs/09 §Apply semantics says the geometry goes to the
  most-recently-focused match and the others are left alone. Nothing
  tracks focus: WindowBackend exposes get_active_window(), a
  point-in-time poll, and no focus-change signal, so no recency order
  exists to consult. docs/09 §Implementation pointers describes a
  different algorithm again -- the engine emitting one decision per
  layout-matched window, which is what the code does and which has no
  place to prefer one window. So the contract has to be settled before
  anything is built, and settling it may extend WindowBackend, which
  CLAUDE.md routes through a doc PR. Until then a layout entry matching
  two windows stacks both on one rectangle.
  Decided by the user (2026-09-19): move the currently focused matching
  window if there is one, otherwise the first match found; leave the
  others alone. No focus-history tracking.
  Resolved (2026-09-19): the apply pass
  (Reducer._evaluate_all_open_windows) decides every window first, groups
  the layout-sourced ones by engine.layout_entry_index, and keeps the
  focused window per contested entry (get_active_window, asked once),
  else the first listed; the rest are skipped, neither placed nor
  restored. A backend raising BackendUnsupported for focus (every backend
  but KWin) gets first-match. MockBackend gained get_active_window and a
  _set_active_window hook. One test used two windows on one entry to
  produce two skip reports; it now uses two entries. docs/09 §Apply
  semantics step 2 and §Implementation pointers rewritten.
  **Layman:** When two windows of the same app are open, decide which one a layout moves.
  Kind: implement.
  Source: review-code 2026-08-31 (lane core-state), split out of PERC-0057.

- ✅ [PERC-0067] **Decide a retention policy for remembered windows and stop writing last_seen unread.**
  state.json has no quota, no LRU and no age eviction, and last_seen is
  written on every record and read by nothing. The growth is milder than
  it looks -- compute_identity keys on the application, not the window
  instance, so the store holds one entry per distinct app rather than one
  per window ever opened. No doc states a retention rule, so picking one
  is a product decision, not an edit: either give last_seen a reader (age
  eviction at load) or drop the field. docs/02 needs the answer before
  the code does.
  Decided by the user (2026-09-19): forget a remembered app not seen for
  90 days, evicted at load; last_seen becomes its reader.
  Resolved (2026-09-19): StateStore.load(now=) drops windows whose
  last_seen is older than RETENTION_DAYS = 90 and marks the store dirty
  so the next flush writes; an unparseable last_seen is kept. last_seen
  now has a reader. Three existing tests hard-coded an April 2026
  last_seen that the rule would evict; they now use a current timestamp.
  docs/02 §Retention.
  **Layman:** Decide how long Perch should remember a window it has not seen in a long time.
  Kind: implement.
  Source: review-code 2026-08-31 (lane core-state), split out of PERC-0057.

- ✅ [PERC-0068] **Settle the four open questions the core-state lane left unresolved.**
  Three were real and are fixed; one was a doc-vs-doc wording mismatch.

  The X11 backend sent its move-resize before the desktop message and KWin
  sent them the other way round, so the two v1 backends disagreed and one
  contradicted docs/07 §Apply order step 2. X11 now matches: a window
  manager is free to re-place a window when its desktop changes, so the
  placement has to be the last word. Both still go out before one flush.

  docs/09 §Apply semantics step 4 requires a notification listing layout
  entries skipped for an absent output; the reducer only logged. The
  reducer now collects them across one apply pass and hands the list to a
  notify_skipped callback the composition root wires to the tray balloon.
  The pass is the unit -- a lone window event logs and does not notify --
  and the core builds no user-facing string, so wording and translation
  stay in ui/status.py.

  reducer.handle_window_changed's docstring read as though the method
  filtered events. It does not; docs/03 declares window_changed a title /
  type / state signal and a move arrives on geometry_changed. Reworded to
  say whose filtering it is.

  Not a defect: docs/07 triggered the maximize fallback on
  can_set_state=False and docs/02 on a caught BackendUnsupported, and the
  code implements only the latter. No shipped backend declares
  can_set_state=False, and a backend that cannot set the state raises
  BackendUnsupported either way, so the two sentences describe one event
  from two sides. docs/07 now says so rather than naming a second trigger.
  **Layman:** Four things the audit could not decide, now decided.
  Kind: fix.
  Source: review-code 2026-08-31 (lane core-state, OPEN QUESTIONS block).

- ✅ [PERC-0069] **Bound how long a user's title regex may run before it blocks the tray.**
  A `title` pattern from config.toml is compiled and run with re.search
  against window titles -- attacker-controlled by any application the user
  runs -- on the single thread driving both Qt and asyncio. A
  catastrophic-backtracking pattern freezes the whole tray, and the vector
  is config import, which the UI offers as a feature.

  Split out of PERC-0050 because no cheap guard closes it and shipping one
  that looks like a fix is worse than shipping none. A pattern-length cap
  does not help: `(a+)+$` is eight characters. Capping the title fed to
  search reduces the blowup and does not remove it, and it silently stops
  long titles matching. Python's `re` has no step budget and no timeout,
  and a thread running it cannot be killed.

  So the fix is a decision, and there are three candidates. Depend on the
  `regex` package, which takes `timeout=` on a match call -- a runtime
  dependency for one guard, against docs/dependency-policy.md. Reject
  nested quantifiers at parse time -- a heuristic that also rejects
  legitimate patterns. Or match in a subprocess with a deadline -- correct,
  and far too heavy for a per-window-event path. Pick one before writing
  anything.
  Decided by the user (2026-09-19): depend on the `regex` package and
  match titles with a timeout.
  Resolved (2026-09-19): patterns are still validated and stored as re
  patterns; match_window runs the search through regex.compile (cached)
  with search(timeout=0.05); a timeout is a no-match, logged once per
  pattern. Measured: re took 4.4 s on (a+)+$ against a 27-character
  title; regex needs no timeout for that shape but does for (a|aa)+$,
  and the test covers both. Floor regex>=2020.11.13, the oldest release
  verified to honour timeout=, mirrored in the RPM spec and both
  PKGBUILDs; python3-deps.yaml regenerated. docs/07 §Matching and
  docs/dependency-policy.md record the guard and the dependency.
  **Layman:** Stop a badly-written rule from freezing Perch while it tries to match a window title.
  Kind: security.
  Source: review-code 2026-08-31 (lane core-state), split out of PERC-0050.

- ✅ [PERC-0070] **Let the GNOME Shell extension tell Perch's calls from anyone else's.**
  The extension exports set_geometry, set_state and close_window on the
  session bus, so any peer at the same UID can drive them -- including a
  Flatpak holding --socket=session-bus, which is the case that is not
  simply the same-UID attacker docs/security-standards.md puts out of
  scope.

  The argument half is closed under PERC-0050: geometry fields are
  validated before they reach Mutter. The caller half is not, and it needs
  plumbing rather than a check. The extension exports through
  Gio.DBusExportedObject.wrapJSObject, whose handlers never see the
  invocation, so there is no sender to compare; reaching one means
  registering the object against the connection directly and rewriting
  every method signature. The KWin service pins its caller on first
  contact (PERC-0050) and the same shape would work here, but it cannot be
  written blind -- it needs a GNOME session to test on, which is also why
  the Mutter backend is a community stub.
  Re-found 2026-11-30 (review-code 07 H1, extension.js D-Bus export):
  still open, same remedy.
  Shipped in 294a586: Perch claims io.github.milnet01.Perch; the
  extension (*Async handlers see the invocation) answers only that
  owner, ping excepted. Proved live: gdbus caller gets AccessDenied.
  **Layman:** On GNOME, any other program on your desktop can currently ask Perch's helper to move or close your windows.
  Kind: security.
  Source: review-code 2026-08-31 (lane compositor-scripts), split out of PERC-0050.

- ✅ [PERC-0071] **Make the live Openbox tests wait for the window manager instead of racing it.**
  tests/backend/x11/test_live_openbox.py failed one run in three on
  2026-09-19 and passed on re-run, with no X11 code changed. Two sites:
  test_start_emits_backend_connected_and_lists_virtual_output asserts
  desktop_count() == 4 straight after start(), before Openbox has
  necessarily published _NET_NUMBER_OF_DESKTOPS; and a later test indexes
  opened_ids[0] after a fixed 3 s wait for xclock. Both should wait on
  the condition, and the fixture should not hand over the display until
  Openbox has set its root properties.
  Resolved (2026-09-19): _wait_for_wm now also waits for
  _NET_NUMBER_OF_DESKTOPS, and the condition waits on window open/close
  have a 10 s ceiling (they return as soon as the condition holds, so a
  fast run is unchanged). Six sequential and three concurrent runs all
  passed.
  **Layman:** One of Perch's automatic tests sometimes fails for timing reasons, not because anything is broken.
  Kind: test.
  Source: in-session-2026-09-19, full-suite run during PERC-0060.

- 📋 [PERC-0072] **Gently ask for a donation every 150 launches, with an "Already donated" way out.**
  Requested by the user 2026-09-19. Count launches in state.json. On
  every 150th, show a small, dismissable window with one button per
  platform (GitHub Sponsors, Patreon, PayBru), each opening that
  platform's page directly, plus "Not now" and "Already donated".
  "Already donated" stops every future prompt. Perch cannot see who has
  donated, so that button is the only way to know; the per-platform
  direct links already exist as the tray's Donate submenu
  (src/perch/ui/links.py, kept in step with .github/FUNDING.yml by
  tests/ui/test_links.py) and the window reuses FUNDING_LINKS rather
  than a second list. Never on the first launch or during the setup
  wizard; docs/08-ui.md needs the section first (docs-first rule).
  **Layman:** Every so often Perch politely asks whether you'd like to support it, and stops asking once you say you already have.
  Kind: feature.
  Source: user-request-2026-09-19.

- 📋 [PERC-0073] **Give the Sway backend real window and output event streams.**
  Split out of PERC-0044, which set can_observe_geometry and
  can_observe_outputs to False because the backend emits no
  observation signal. The GNOME half is built in PERC-0092. Subscribe to i3-IPC `window` and
  `output` events on the aio connection and run its main loop as a task,
  emitting window_opened / window_closed / geometry_changed /
  window_changed and the output signals. Flip the capabilities back to True only with the stream proved
  on a live session (pytest -m sway).
  **Layman:** Teach Perch to notice windows opening on Sway, so it can put them back where they belong.
  Kind: implement.
  Source: in-session-2026-09-19, split out of PERC-0044.

- ✅ [PERC-0074] **Decide whether X11 placement should compensate for window frames, then use or delete the helpers.**
  src/perch/backend/x11/geometry.py defines read_frame_extents (reads
  _NET_FRAME_EXTENTS) and client_area_from_frame; nothing outside a test
  calls either. Either X11 placement is missing the frame compensation
  they were written for -- a restored window would land offset by its
  decoration -- or they are leftovers. Settle it on a live Openbox/KWin-X11
  session (place a window, compare requested against actual client
  geometry), then wire them in or delete them. vulture reports both; the
  PERC-0061 whitelist deliberately leaves them out so they stay reported.
  Evidence 2026-11-30 (verify-delivery, Openbox on Xvfb): Settings →
  Windows Apply preset places the work-area rectangle as the CLIENT
  rectangle, so the 20 px title bar ends at y=-20, unreachable. Restore
  itself shows no offset. Frame helpers still uncalled; geometry.py and
  identity.py comments claim otherwise (filed in readability).
  Shipped in 70e9fb7. Decided with the user 2026-12-07: geometry is
  the outer frame on X11 too. Reads add _NET_FRAME_EXTENTS; writes use
  NorthWestGravity with the client size (Openbox puts StaticGravity one
  border width off). Live test: a preset at y=0 keeps the title bar on
  screen.
  **Layman:** Check whether windows land a few pixels off on older (X11) desktops because of their title bars.
  Kind: investigate.
  Source: in-session-2026-09-19, PERC-0061 vulture triage.

- ✅ [PERC-0075] **Make a settings save take effect without restarting Perch.**
  Found 2026-09-19 while starting PERC-0043's Windows submenu. app.main's
  _on_saved refreshes the tray, autostart and theme, but the Reducer keeps
  the Config it was constructed with: reducer.config is assigned only in
  Reducer.__init__. So rules, layouts, exclusions, snaps and profiles
  edited in the settings window do nothing until Perch restarts. Planned
  fix: Reducer.set_config(config) that swaps the config, re-resolves
  active_layout and active_profile by NAME against the new config
  (dropping one that was deleted) and calls _recompute_effective_layout;
  no reapply, so windows already placed stay put until their next
  trigger. Call it from _on_saved. Test first: save a new exclusion or
  rule through the dialog path and assert the next window event obeys
  it. docs/08 should say a save applies immediately. Blocks the
  Windows submenu's 'Exclude this window' action (PERC-0043).
  Resolved (2026-09-25): Reducer.set_config swaps the config and re-resolves the
  active profile and layout by name, dropping a deleted one; no reapply.
  app._apply_saved_config calls it from the dialog's saved signal, so the
  save wiring is testable. Tests: tests/core/test_reducer.py (set_config
  cases) and tests/test_app_startup.py. docs/08 §When a save takes effect.
  **Layman:** Changes you make in Perch's settings only work after you restart Perch.
  Kind: fix.
  Source: in-session-2026-09-19.

- ✅ [PERC-0076] **Cut the next release to GitHub.**
  Requested by the user 2026-09-19. Current version is 1.1.0
  (pyproject.toml); CHANGELOG.md [Unreleased] holds this session's
  fixes plus two Added entries (perch --settings, and the tray error
  state under PERC-0043), so the bump is a MINOR, 1.2.0, per
  docs/versioning-release-standards.md. Run `cut-release --check` first
  and decide with the user whether to ship before or after the
  remaining PERC-0043 work and the settings-save fix above; the KWin
  geometry-event fix (PERC-0046) is the strongest reason not to wait.
  Resolved (2026-09-25): 1.2.0 released after PERC-0075, by the user's
  choice; the rest of PERC-0043 goes in the next release. Commit 39834eb,
  tag v1.2.0, CI green. Release:
  https://github.com/milnet01/perch/releases/tag/v1.2.0 with
  Perch-1.2.0-x86_64.AppImage and SHA256SUMS.txt from release.yml.
  **Layman:** Publish a new version of Perch with this round of fixes.
  Kind: release.
  Source: user-request-2026-09-19.

- ✅ [PERC-0077] **Ship `perch --settings` and the tray's error state, split out of PERC-0043.**
  The two halves of PERC-0043 that shipped in commit 108731a, split out so
  the 1.2.0 changelog cites a shipped item. (1) `perch --settings` asks a
  running Perch to open the settings window over perch.sock
  (src/perch/instance.py InstanceChannel), or starts Perch and opens it.
  (2) UI-only mode sets compositor_missing, so the tray shows its error
  state. PERC-0043 keeps the Windows submenu and the Rules page.
  **Layman:** You can open Perch's settings from a terminal, and the tray icon shows when no supported desktop was found.
  Kind: implement.
  Source: in-session-2026-09-25, split out of PERC-0043.

- ✅ [PERC-0078] **Keep the test suite off the developer's desktop session.**
  Group A of docs/reviews/2026-09-25-review-tests.md, six findings, all
  fixed. tests/backend/conftest.py: kwin never joins the host-probed
  compliance matrix (host_backends, test_kwin_never_joins_the_host_matrix;
  verified: collected [kwin] x12 before, none after). The KWin unit tests
  pin PERCH_HOTKEY_PROVIDER=mock module-wide and the ScriptReady-timeout
  test stubs export (red run: those four failed with the session bus
  pointed at nothing). test_autostart's portal-failure test injects a
  fake subscriber and asserts the portal call was reached. openbox runs
  with a tmp HOME. CI and local_CI.sh now set DBUS_SESSION_BUS_ADDRESS to
  a dead path; docs/testing-standards.md states the rule.
  **Layman:** Running Perch's tests no longer changes anything on the computer they run on.
  Kind: test.
  Source: review-tests 2026-09-25 (PERC-0063), lanes 1, 2, 3, 6.

- ✅ [PERC-0079] **Tighten the backend tests that would pass with the feature broken.**
  Group B1 of docs/reviews/2026-09-25-review-tests.md, 13 dim-1 findings,
  each with its quotation and fix there. tests/backend/test_compliance.py
  :99 (and :111 :123 :183), :69; mutter/test_mutter_decoders.py:137;
  kwin/test_bundled_script.py:157 and :97; kwin/test_install.py:94;
  kwin/test_live_kwin.py:91; kwin/test_backend.py:204 (and :165);
  x11/test_geometry.py:78; x11/test_identity.py:282;
  x11/test_outputs.py:87 and :45; x11/test_backend_skeleton.py:324.
  Queued, not fixed with PERC-0078, because it is a different subject:
  assertion strength rather than host isolation.
  Resolved (2026-09-25): all 13 fixed. Mutation-checked: removing the X11
  primary tie-break, the primary fallback, the disconnected-output skip,
  a main.js case label, or the installer's up-to-date short-circuit each
  left the old test green and turns the new one red. The wheel test now
  reads pyproject's wheel target rather than the editable install (no
  build backend in the dev env; nothing else inspects the wheel). The
  compliance capability gates were unreachable and are gone; those tests
  say they cover the mock only. Live x11/kwin tests: 12 passed.
  **Layman:** Some backend tests would still pass if the thing they check stopped working.
  Kind: test.
  Source: review-tests 2026-09-25 (PERC-0063), lanes 1, 2, 3.

- ✅ [PERC-0080] **Tighten the core, config and app tests that would pass with the feature broken.**
  Group B2 of docs/reviews/2026-09-25-review-tests.md, 24 dim-1 findings.
  core: test_engine_performance.py:157, test_exclusions.py:71 and :55,
  test_actions.py:77, test_layouts.py:57, test_reducer.py:341 :388 :517
  :765 :922 :1016, test_resolver.py:137 :357 :299, test_state_store.py:93
  :172 :151. app/config: test_autostart.py:144 and :61, test_cli.py:60
  and :49, test_config_atomic_write.py:16, test_instance.py:102,
  test_logging_setup.py:29. Two HIGH: test_reducer.py:341 (second-
  precision last_seen hides a missed echo drop) and :388 (no assertion).
  Resolved (2026-09-25): all 24 fixed (test_instance.py:102 under
  PERC-0083). Mutation-checked where cheap: disabling the reducer's echo
  drop, keeping the closed window's cache, and bypassing the engine's
  dock short-circuit each left the old test green and turn the new one
  red. test_reducer.py:517 now pins the target monitor only; its geometry
  is PERC-0084's, found while tightening it: the core, KWin and X11
  disagree on whether set_geometry coordinates are desktop-absolute.
  **Layman:** Some tests of Perch's core logic would still pass if the thing they check stopped working.
  Kind: test.
  Source: review-tests 2026-09-25 (PERC-0063), lanes 4, 5, 6, 7.

- ✅ [PERC-0081] **Make the settings-window tests drive the real handlers instead of re-creating them.**
  Group C of docs/reviews/2026-09-25-review-tests.md, 17 findings.
  tests/ui/test_import_export_pane.py:82 and :103 (both HIGH: _on_import
  never runs); test_dialog.py:312 and :93; test_layouts_pane.py:151 :129
  :114; test_config_edit.py:271 :297 :327 :267 :48;
  test_tray_icon_states.py:139; test_onboarding.py:209;
  test_profiles_pane.py:161 and :95; test_tray.py:404. Shape of the fix:
  stub the modal (QFileDialog, QInputDialog, QMessageBox) and call the
  page's own handler, then assert on disk or on the emitted intent.
  Resolved (2026-09-25): all 17 fixed. The import, layout-rename,
  layout-delete, profile-add and profile-delete tests now press the
  page's own handler with only the modal stubbed (QFileDialog,
  QInputDialog, QMessageBox); the Layouts tests save through OK and read
  config.toml back from disk; name/topology edits and the tray middle
  click emit the connected signal instead of calling the slot. The tray
  icon tests use three distinct icons and compare cacheKey (mutation:
  the warning state showing the normal icon now fails). The sidebar test
  pins docs/08's eight labels in order; the failed-save test asserts the
  error was shown and the document rolled back.
  **Layman:** Some tests of the settings window copy what a button does instead of pressing it, so the button's own bugs go unseen.
  Kind: test.
  Source: review-tests 2026-09-25 (PERC-0063), lanes 8, 9.

- ✅ [PERC-0082] **Restore the process-wide state that tests change and leave behind.**
  Group D of docs/reviews/2026-09-25-review-tests.md, 3 findings:
  tests/test_logging_setup.py:16 (and test_instance.py:60 :103 via cli():
  the perch logger's handlers, level and propagate flag, plus the Qt
  message handler); tests/ui/test_theming.py:137 (theming._platform_style
  and _overridden, and the session QApplication's style and palette);
  tests/ui/test_status_bridge.py:151 (a logger level). Also check the
  lanes' possibly-wider notes: sdbus set_default_bus is never restored by
  the kwin conftest, and test_app_startup.py:85 leaves QApplication state.
  Resolved (2026-09-25): the 3 findings fixed. tests/conftest.py gains an
  autouse _restore_perch_logger (handlers, level, propagate; closes added
  handlers) and no-ops perch.__main__.install_qt_bridge; red run: a probe
  after test_logging_setup.py saw a non-propagating perch logger before,
  clean after. test_theming.py gains an autouse _restore_theme resetting
  theming._platform_style/_overridden and the app's style and palette;
  red run: fusion_style then auto_with_dark_scheme failed before, passed
  after. test_status_bridge.py restores the logger level and drops the
  no-op patch. Not taken: the lanes' possibly-wider notes (sdbus default
  bus, test_app_startup QApplication state) name no failing test.
  **Layman:** Some tests change shared settings and leave them changed, so later tests can pass or fail depending on order.
  Kind: test.
  Source: review-tests 2026-09-25 (PERC-0063), lanes 2, 6, 7, 9.

- ✅ [PERC-0083] **Make the live-compositor tests wait on real conditions and clean up on failure.**
  Group E of docs/reviews/2026-09-25-review-tests.md, 7 findings.
  tests/backend/x11/test_live_openbox.py:124 :166 :171 (HIGH: fixed
  0.5 s waits via _pump_until(lambda: False)), :89 (stop() not in
  finally), :109 (hard-coded PATH vs the which() skip gate);
  tests/backend/kwin/conftest.py:54 (blocking pipe read ignores its
  deadline); kwin/test_bus_name.py:21 (skip gate needs kwin_wayland it
  does not use); tests/test_instance.py:72 (socket path length) and :101
  (can hang: perch.app.main not stubbed).
  Resolved (2026-09-25): all 7 fixed. test_live_openbox.py waits on the
  real geometry/state via _poll_window (monotonic clock), stops every
  backend in a finally, and launches xclock with the real PATH; the
  fullscreen test fell from 1.14 s to under 0.2 s. kwin/conftest.py reads
  the dbus-daemon address with select() against its deadline and stops at
  EOF; test_bus_name.py gates on dbus-daemon alone. test_instance.py puts
  the socket in a short /tmp dir (red with a long --basetemp before, green
  after), shows error_string() on failure, and stubs perch.app.main. Also
  closed PERC-0080's test_instance.py:102 there: the handoff stub now
  records its call.
  **Layman:** Some tests that start a real window manager wait a fixed time instead of for the thing to happen, so they can fail on a busy machine.
  Kind: test.
  Source: review-tests 2026-09-25 (PERC-0063), lanes 2, 3, 7.

- ✅ [PERC-0084] **Settle whether set_geometry takes desktop-absolute or monitor-relative coordinates.**
  docs/03 never says which frame set_geometry's Geometry is in, and the
  code uses both. The resolver expands presets against the target
  monitor's work area in desktop-absolute pixels (a maximize on HDMI-1 at
  x=2560 sends Geometry(2560, 360, 1920, 1040)). KWin's main.js assigns
  frameGeometry as given, so absolute. X11Backend.set_geometry adds the
  named output's origin (target_x = out.geometry.x + geom.x), so it reads
  the same value as monitor-relative and places that window at x=5120,
  off-screen. The reverse case: a monitor-only rule passes the window's
  current geometry through with the new monitor (reducer._execute), which
  X11's offset moves correctly and KWin's absolute assignment leaves on
  the old monitor. The live openbox tests cannot see it: Xvfb has one
  output at 0,0. Proposed direction: desktop-absolute everywhere, as
  state.json already stores; the core translates a monitor-only move into
  the target monitor itself; X11 stops adding the origin; docs/03 states
  the frame. Needs a failing test per backend first.
  Resolved (2026-09-25): settled as desktop-absolute at the backend
  (docs/03 §Coordinate system already said so) and monitor-relative in
  the config, by the user's decision. docs/07 gated by review-contract
  (3 loops, cap; record docs/reviews/2026-09-25-docs-07-review.md).
  Code: X11Backend.set_geometry no longer adds the output origin; the
  resolver offsets absolute pixels from the target work area and
  translates a monitor-only move (_translate_to); parse_action accepts
  monitor alone; the reducer passes a desktop only when the rule sets
  one. Tests red first: resolver x3, actions, x11 skeleton, reducer.
  Sway, Hyprland and GNOME already treated geom as global.
  **Layman:** On a second monitor, Perch can put a window in the wrong place: off-screen on X11, or not moved at all on KDE.
  Kind: fix.
  Source: in-session-2026-09-25, found tightening PERC-0080's test_reducer.py:517.

- ✅ [PERC-0085] **Stop a matching rule re-applying on every title or state change.**
  docs/07 §Reactive evaluation re-evaluates on window_changed (title, type,
  state), and engine.evaluate returns the first matching rule's
  ApplyActionDecision on any trigger; reducer.handle_window_changed
  re-runs handle_window_opened(trigger=CHANGED). So a rule matching
  Firefox re-applies on each tab switch (a title change), pulling a
  window the user dragged back into place. docs/07 §Feedback-loop
  prevention promises the opposite ("Perch does not forcibly pull it
  back"). Direction to settle before the fix: on CHANGED, apply only when
  the decision's source differs from the one last applied to that window
  (a title change that makes a different rule match still moves it).
  Needs a failing test first: drag, change title, assert no set_geometry.
  Resolved (2026-09-25): the reducer remembers the source of the decision
  last applied to each window (_applied_source) and skips a
  window_changed decision with the same source; a different rule or
  layout still applies, and a non-apply decision clears the memory.
  docs/07 §Reactive evaluation states it. Tests: the snap-back test was
  red before and green after; a title change to a different rule moves
  the window.
  **Layman:** If you move a window that has a rule, switching tabs in it can snap it back to where the rule put it.
  Kind: fix.
  Source: review-contract 2026-09-25 on docs/07, loop 3 (docs/reviews/2026-09-25-docs-07-review.md).

- ✅ [PERC-0086] **Re-render the April tray-menu and rules-editor screenshots the app listing still shows.**
  docs/screenshots/tray-menu.png and rules-editor.png were last rendered
  2026-04-20 (142bc0c). The tray menu has since gained Pause Perch (renamed
  from Pause restore), Donate and Report an issue, and the settings window
  was rebuilt. The AppStream metainfo, docs/08-ui.md and the KDE Store
  listing all cite them. scripts/render-screenshots.py grabs only the
  top-level menu, so the snap presets never appear; render the Snap submenu
  beside it (a working composite, with a larger font rather than
  QT_SCALE_FACTOR, which clips offscreen, was made 2026-09-28 for the Hub
  website). Re-run after PERC-0043 rebuilds the Rules page.
  Shipped 2026-12-23: e9b58d4, tray picture now includes the Snap
  submenu.
  **Layman:** The pictures app stores show of Perch's menu are from before several menu changes.
  Kind: doc-fix.
  Source: in-session-2026-09-28 Hub website page check.

- ✅ [PERC-0087] **Size the settings tables' columns to their text instead of cutting it off.**
  The Windows, Rules, Layouts and Profiles tables leave every column at
  Qt's default width, so identities, rule names, matches and geometries
  show as "app:kons…" or "2560x14…" at any normal font size. Seen while
  recording the website demo video (2026-10-02). Covers the column-sizing
  half of PERC-0043's 2026-09-25 note; the Rules page rebuild stays there.
  Resolved (2026-10-02): one helper, _fit_columns_to_text, sizes every
  column to its text on all four tables; tests in test_dialog.py and
  test_windows_pane.py were red first.
  **Layman:** The settings window cuts words off in its tables; make each column wide enough to read.
  Kind: fix.
  Source: in-session-2026-10-02 Hub website demo video.

- ✅ [PERC-0088] **An intermittent test-suite hang must fail fast with a stack trace, not stall the push gate.**
  2026-10-02: the pre-push gate's pytest (3.13) run sat in poll() for
  over 15 minutes; the same suite takes about 5 s. It did not recur in
  15 direct runs or the next gate run. The stuck process held an sd-bus
  "user" connection with 768 bytes it could not send, so suspect a test
  whose bus outlives the private dbus-daemon it was opened on (the
  bus-name and KWin fixtures open one). Nothing bounded the run, and
  nothing printed which test hung. Fix: pytest's faulthandler_timeout
  prints the stuck stack; a per-run time limit on each pytest step,
  locally and as timeout-minutes on every GitHub job, fails the run.
  Root cause stays open until a dump names the test.
  Resolved (2026-10-02): faulthandler_timeout = 60 in pyproject prints
  the stuck stack (checked: a 4 s probe under a 1 s limit named its file
  and line); local_CI.sh stops each pytest run at 600 s (probe: exit 124);
  ci.yml jobs carry timeout-minutes 15/10/10. The root cause is
  PERC-0089.
  **Layman:** A rare freeze in the automatic tests stalled a push for a quarter of an hour; make it stop quickly and say where it froze.
  Kind: fix.
  Source: in-session-2026-10-02 push gate hang.

- ✅ [PERC-0089] **Find the test behind the 2026-10-02 intermittent pytest hang.**
  Seen once, in the pre-push gate's 3.13 run; not reproduced in 16 runs
  since. The stuck process held an sd-bus "user" connection with unsent
  bytes, which points at a bus left open after its private dbus-daemon
  was stopped (test_bus_name.py's fixture, or the KWin conftest). The
  next occurrence prints its stack (PERC-0088); read it from the push
  log rather than guessing. To keep it: push with output to
  .audit/push.log, never through `| tail`.
  Seen again 2026-10-07, pre-push gate, pytest (3.12), at 802a31c.
  The stack contradicts the D-Bus guess: tests/backend/test_compliance.py
  hung in the `backend` fixture (tests/backend/conftest.py, `await
  b.start()`), in X11Backend.start -> Xlib.display.Display() ->
  protocol/display.py send_and_recv. The X server accepted the socket and
  never answered the connection setup. Next: find which display the
  compliance run gets (pytest-xvfb's Xvfb, or the host's), and whether a
  connect timeout belongs in X11Backend.start.
  Decision (user, 2026-10-08): take a short, capped look (about an hour)
  BEFORE starting PERC-0091. If it is not solved in that time, record
  the findings here and move on to PERC-0091.
  Solved 2026-11-04. The compliance run connects to pytest-xvfb's own
  Xvfb (pyvirtualdisplay, -displayfd), not the host's. pyvirtualdisplay
  pipes Xvfb's stderr and never reads it. Xvfb resets each time its last
  client leaves and each reset writes about 530 bytes of xkbcomp
  warnings; at about the 120th connect the 64 KiB pipe filled, Xvfb
  blocked, and the next connect hung in send_and_recv (reproduced, same
  stack). Fix: xvfb_args = ["-noreset"] in pyproject.toml; 400 connects
  then ran clean. Regression test: tests/backend/test_session_display.py
  (red without -noreset, green with). CI's Ubuntu Xvfb likely prints
  fewer warnings, which is why it never hung there (unverified).
  Release note (2.0.1): no CHANGELOG entry -- a test-harness fix (the
  session Xvfb), nothing a user sees.
  **Layman:** Track down which automatic test froze once, using the clues the new safety net prints next time.
  Kind: investigate.
  Source: in-session-2026-10-02 push gate hang.

- 💭 [PERC-0090] **Hide or grey out features a backend's capabilities say it cannot do.**
  docs/03 used to promise this; the user chose on 2026-10-02 to make the
  doc describe the code instead (PERC-0051). Today every refusal is
  handled per call through BackendUnsupported. Worth building once a stub
  backend (Mutter, Sway, Hyprland) ships with real gaps, since X11 and
  KWin can do everything the UI offers.
  **Layman:** Grey out the options a desktop can't support, instead of letting them quietly do nothing.
  Kind: feature.
  Source: user-decision-2026-10-02 PERC-0051 docs/03.

- ✅ [PERC-0091] **Stop a KDE runtime update from breaking installed Flatpak copies of Perch.**
  Seen 2026-10-02: the locally installed Flatpak (built 2026-08-27 on
  org.kde.Platform//6.11 + io.qt.PySide.BaseApp//6.11) dies at import with
  `QtCore.abi3.so: undefined symbol _ZN14QObjectPrivateC2E16QtPrivate_6_11_1`.
  The runtime moved to Qt 6.11.2 on 2026-09-19; PySide6 links Qt private
  API, which is tagged with the exact Qt patch version. Perch's log stops
  2026-09-14. Reproduce: flatpak run --no-documents-portal
  --command=python3 io.github.milnet01.Perch -c "import PySide6.QtCore".
  Upstream: flathub/io.qt.PySide.BaseApp#44 (open since 2026-09-10, no
  maintainer reply); FreeCAD hit the same 6.11.1->6.11.2 break
  (flathub/org.freecad.FreeCAD#97). The KDE runtime ships no PySide6, and
  no evidence Flathub rebuilds dependent apps automatically.
  Only the Flatpak is exposed: the AppImage bundles PyPI PySide6 with its
  own Qt, and the RPM uses the distro's PySide6. The Flatpak is not yet on
  Flathub, so no user but this machine has it.
  The user's requirement (2026-10-02): no user may ever have to rebuild or
  fix anything after a runtime update. Recommended route, unverified:
  move the Flatpak to org.freedesktop.Platform with a sha256-pinned
  PySide6-Essentials wheel from PyPI (own Qt, about 80 MB), trimmed to
  QtCore/QtGui/QtWidgets/QtDBus plus xcb and wayland plugins. Prove before
  adopting: tray icon (SNI over D-Bus) works, Plasma theming acceptable,
  flatpak-builder-lint passes, Flathub accepts a binary wheel. The
  fallback, staying on the BaseApp and rebuilding the same day the runtime
  moves, does not meet the requirement. Changes docs/10-packaging.md
  §Flatpak, a contract: gate it. Also tell the ants-projects-hub-website
  session if the install story changes.
  Progress (2026-10-07/08): stopgap in place on the user's machine. The
  1.2.0 AppImage is ~/Applications/Perch-1.2.0-x86_64.AppImage, linked as
  ~/.local/bin/perch (the old April pip shim is kept, renamed
  perch.pip-shim-2026-04.bak), and it owns the login entry. Decision
  (user, 2026-10-08): keep the dead Flatpak installed; it is the test
  case the new build must replace and start cleanly from. Upstream
  flathub/io.qt.PySide.BaseApp#44 still open, no reply since 2026-09-15.
  Finding (2026-11-04): Flathub's requirements page, section "Building
  from source", says every runtime dependency in the manifest must be
  built from source, with case-by-case exceptions for well-known
  vendors (flathub-infra/documentation,
  docs/02-for-app-authors/02-requirements.md). A PyPI PySide6 wheel
  bundles prebuilt Qt, so the recommended route needs that exception or
  fails review. The current manifest's sdbus and regex wheels are
  compiled too and face the same rule. Route choice returned to the
  user.
  Routes for the user's choice (2026-11-04), each meeting the
  no-rebuild requirement unless noted:
  A. Build the trial on org.freedesktop.Platform//26.08 with the
  PyPI PySide6-Essentials wheel (6.12.0, abi3, manylinux_2_34, about
  80 MiB), prove tray, theming and lint, then ask Flathub for the
  well-known-vendor exception (the Qt Company builds those wheels).
  Asking Flathub is outward-facing and needs the user. Recommended.
  B. Same build, shipped outside Flathub as a .flatpak bundle on the
  GitHub release. No Flathub listing.
  C. Build Qt and PySide6 from source inside the manifest on the
  freedesktop runtime. Flathub-clean; very long builds, and Perch then
  owns Qt security updates.
  D. Drop the Flatpak; AppImage, RPM and AUR remain.
  Staying on the BaseApp fails the requirement (user, 2026-10-02).
  Decision (user, 2026-11-05): route A. Build the trial on
  org.freedesktop.Platform with the PyPI PySide6-Essentials wheel,
  prove tray, theming and lint; asking Flathub for the exception
  still needs the user's OK at that point. Trailer footage
  (inbox 565) comes after this item (user, 2026-11-05).
  Built (2026-11-05, 57c32b9): manifest on org.freedesktop.Platform//26.08
  with PySide6-Essentials/shiboken6 6.12.0 wheels, trimmed by
  trim-pyside6.sh, plus MIT Kerberos 1.22.2 from source (QtNetwork
  links libgssapi_krb5; the runtime lacks it). Installed over the dead
  Flatpak on this machine: the reproduce command now prints Qt 6.12.0.
  Proven: offline build, tray registers on Plasma Wayland (user saw
  icon, menu, Fusion dialog), dark scheme followed, single-instance
  socket, ldd clean, flatpak-builder-lint manifest clean.
  Left: (1) the manual checks needing a real Perch run from the
  Flatpak (KWin script install, geometry restore, settings save);
  (2) a release whose tag contains trim-pyside6.sh, since the manifest
  pins v2.0.0, which lacks it; (3) the Flathub PR asking for the Qt
  wheel exception, which needs the user's go.
  Manual checks (2026-11-08), Flatpak from 57c32b9 on the real Plasma
  Wayland desktop: start, KWin script install and load (1.1.3),
  autostart portal grant, and saving last-seen geometry on close all pass.
  Restore on reopen fails about five runs in six, from source too:
  PERC-0095. A killed Flatpak Perch cannot restart until logout:
  PERC-0096. Settings-dialog save not yet checked (needs clicks).
  Order agreed pending the user's answer, recommended: PERC-0096, then
  PERC-0095, then release 2.0.1, then the Flathub PR (the user approved
  sending the PR text in packaging/submit/flathub.sh after 2.0.1,
  2026-11-08).
  2026-11-11: settings save checked inside the Flatpak (built from
  08696a6): ConfigDialog opened as app.py does, offscreen, one General
  toggle flipped, OK; config.toml changed by exactly that line (the
  user's file restored after). PERC-0095/0096 fixed and confirmed in the
  Flatpak. Decision (user, 2026-11-11): no Flathub PR, since Flathub no
  longer accepts new AI-written apps; release 2.0.1 with the Flatpak as
  a GitHub release asset (route B's shipping), built as route A built
  it.
  2026-11-11: done. Every manual check has passed in a Flatpak built
  from 08696a6 (start, KWin script, autostart grant, geometry save and
  restore, settings save), and PERC-0095/0096 are fixed. Step (3), the
  Flathub PR, is dropped by the user's decision; the Flatpak ships as a
  GitHub release file from 2.0.1 (BUNDLE= in flatpak-build.sh). Docs
  swept of Flathub promises; SUBMISSION.md, flathub.json and
  packaging/submit/flathub.sh retired.
  **Layman:** The Flatpak version of Perch stops starting whenever KDE updates its shared libraries; users must never have to deal with that.
  Kind: fix.
  Source: user-request-2026-10-02 (Perch dead on the user's login).

- ✅ [PERC-0092] **Make Perch fully work on GNOME Wayland.**
  The user's priority (2026-10-02): next after the Flatpak runtime fix,
  because Perch is for all Linux users. Today GNOME Wayland is a stub
  (README: stub, help wanted): the Mutter backend sees no window or output
  events (so no restore-on-open), has no hotkeys, needs a GNOME Shell
  extension the user installs by hand (a Flatpak cannot install it), and
  the tray needs the AppIndicator extension (Perch already detects that and
  says so). Existing parts: PERC-0073 (event streams), PERC-0019 (publish
  the extension on extensions.gnome.org), PERC-0070 (the extension telling
  Perch's calls apart). Several subsystems and real design choices, so
  start with write-spec; the authoritative design today is
  docs/06-backend-stubs.md §Mutter / GNOME Shell and
  src/perch/backend/mutter/STATUS.md.
  Added 2026-11-30 (full review, area F): docs/06-backend-stubs.md:94
  promises the wizard text 'GNOME requires Perch's Shell extension...'
  and a tray WARNING state 'Perch -- awaiting GNOME extension'. Neither
  exists: with the extension missing the tray shows the ERROR state 'no
  compatible compositor detected' (tray.py:110-112) and the text is
  absent from src. Build it as part of this item, or correct docs/06 if
  this item is delayed. Found by verify-delivery 2026-11-30.
  Promise part done in 294a586 (batch 10): a missing extension raises
  ExtensionMissing, the tray shows the awaiting-extension state and the
  wizard says the extension is separate. The rest of the feature (window
  events, hotkeys, packaging) stays planned and needs a spec.
  Design written 2026-12-23: docs/specs/PERC-0092-gnome-wayland.md
  (events, hotkeys, monitor changes, install on a click). Reviewed twice
  independently; accepted by the user 2026-12-23.
  Built in acb6d8d, 23f74dd, eedd27d and 45defc8: window and monitor
  events, reconnect after a screen lock, shortcuts, install on a click and
  the Flatpak permissions. 24 live tests pass on a headless GNOME 51.
  Not yet run on a real GNOME login.
  **Layman:** Perch should work for GNOME users as well as it does for KDE users.
  Kind: feature.
  Source: user-decision-2026-10-02.

- ✅ [PERC-0093] **Start at login works for the AppImage.**
  Seen 2026-10-07: the XDG autostart entry always says `Exec=perch`.
  An AppImage puts no `perch` on PATH, so the session manager finds
  nothing to run and Perch silently stays off; README promises the
  toggle works. Fix: when `$APPIMAGE` is set (the AppImage runtime sets
  it to the file's absolute path), write that path, quoted per the
  Desktop Entry spec. Every startup re-syncs, so an updated AppImage
  rewrites the line itself.
  Resolved (2026-10-07): xdg_enable() writes the quoted $APPIMAGE path
  when set (src/perch/autostart.py::_exec_value); docs/10 § Autostart
  and docs/01 § Autostart updated. Red-first test in
  tests/test_autostart.py; mutation probe killed 6 of 6.
  **Layman:** An AppImage copy of Perch with Start at login switched on never actually starts at login.
  Kind: fix.
  Source: in-session-2026-10-07 (found installing the AppImage stopgap for PERC-0091).

- ✅ [PERC-0094] **The AppImage prints a libtinfo warning from the system bash at every start.**
  Seen 2026-10-07 running Perch-1.2.0-x86_64.AppImage --help:
  `/bin/bash: /tmp/.mount_perch*/usr/lib/libtinfo.so.6: no version
  information available (required by /lib64/libreadline.so.8)`.
  AppRun exports LD_LIBRARY_PATH (packaging/appimage/build.sh) before
  running the bash wrapper usr/bin/python3.12, so the host bash loads
  the bundled libtinfo. Likely fix: drop libtinfo from the harvested
  libs, or set LD_LIBRARY_PATH only on the final python exec.
  Related, unverified (review-code 2026-11-30 lane 12 open question): if
  python-appimage's AppRun sets LD_LIBRARY_PATH before entrypoint.sh
  runs, entrypoint.sh:17 records bundle paths in
  PERCH_HOST_LD_LIBRARY_PATH, so hostenv.py would hand bundle libs to
  host programs it spawns. Check both together.
  Shipped 2026-12-23: d99465e. Proven 2026-12-23 by a real AppImage build and a start of the result.
  AppRun never sets LD_LIBRARY_PATH, so the recorded host path is right.
  **Layman:** Starting the AppImage from a terminal prints a confusing warning line, though Perch works.
  Kind: fix.
  Source: in-session-2026-10-07 (AppImage 1.2.0 on openSUSE Tumbleweed).

- ✅ [PERC-0095] **Restore a reopened window reliably on KWin Wayland, not one time in six.**
  Seen 2026-11-08 on Plasma Wayland with KCalc saved at 311,207 in
  state.json, both from the Flatpak and from source (.venv), so not
  packaging. The reducer logs evaluate(app:kcalc, opened) ->
  RestoreLastSeen() and the KWin script answers ok:true for the batch
  setDesktop + setFrameGeometry 2-5 ms after windowAdded. A probe KWin
  script logging frameGeometryChanged showed two failure shapes: moved to
  311,207, then back to KWin's own spot 1600,803 one millisecond later;
  or never moved. Landed in about one run in six. A probe that set
  frameGeometry synchronously in windowAdded, or 5 ms later with the same
  setDesktop and sendClientToScreen steps, stuck every time, so the
  race is not timing alone. Where: doSetFrameGeometry in
  src/perch/backend/kwin/script/contents/code/main.js. Open question:
  what moves the window back (KWin's initial placement or configure,
  or a second request). No live test covers reopen-and-restore
  (tests/backend/kwin/test_live_kwin.py). Also stale: docs/05-backend-kwin.md
  still says can_preplace_windows = True; the code says False since M9.f.15.
  Probes: .audit/geo/ (gitignored).
  2026-11-11: fixed. Measured from source on the desktop: 4 of 12 KCalc
  reopens restored before, 12 of 12 and then 20 of 20 after. Trace:
  Perch's move, KWin's push-back 0-2 ms later, the script's re-apply
  within 1 ms, then still. Fix: main.js holds a placed window at its
  target for HOLD_MS and puts it back (at most HOLD_MAX_REAPPLY times)
  unless the user drags or resizes it, or it goes maximised, fullscreen
  or minimised; a later Perch command for the window ends the hold. What
  pushes it back inside KWin is still not known. Live test
  test_a_placed_window_pushed_straight_back_is_put_back: red without the
  fix; the virtual KWin does not push back by itself, so a second script
  does. docs/05 placement section rewritten (it described a
  QueryPlacement call and keepAbove trick that no longer exist;
  can_preplace_windows now False there too). Left: confirm in the
  rebuilt Flatpak.
  2026-11-11: confirmed in a Flatpak built from 08696a6: 12 of 12 KCalc
  reopens restored, run straight after a KWin settings reload.
  **Layman:** When you reopen a window, Perch usually fails to put it back where you left it.
  Kind: fix.
  Source: manual-check-2026-11-08 (PERC-0091 Flatpak checks).

- ✅ [PERC-0096] **Let the Flatpak start again after Perch is killed or crashes.**
  Seen 2026-11-08: after flatpak kill, a fresh start logs "another
  Perch is already running; exiting" and shows the already-running box.
  The lock file $XDG_RUNTIME_DIR/perch.lock (in the sandbox,
  /run/user/1000/.flatpak/io.github.milnet01.Perch/xdg-run/) holds PID 2,
  app python3.14. Every sandbox gives Perch PID 2, so QLockFile's
  stale-lock check finds a live process with that PID and name: the new
  Perch itself. Where: acquire_instance_lock in src/perch/instance.py.
  Blocks the 2.0.1 release for PERC-0091. Confirm by: start, kill -9,
  start again inside flatpak run.
  2026-11-11: fixed in 51f2766 — kernel flock replaces QLockFile;
  regression test red before, green after. Left: live check in a rebuilt
  Flatpak (start, kill -9, start again).
  2026-11-11: confirmed in a Flatpak built from 08696a6: flatpak kill,
  lock file left behind, next start runs and loads its script.
  **Layman:** If the Flatpak version of Perch crashes, it refuses to start again until you log out.
  Kind: fix.
  Source: manual-check-2026-11-08 (PERC-0091 Flatpak checks).

- ✅ [PERC-0097] **Keep Perch connected to KWin when KWin reloads its settings.**
  Seen 2026-11-11: a PERC-0095 baseline restored KCalc 0 times in 12.
  Perch (Flatpak, started 15:03) logged nothing after start, its state
  never saw KCalc, and isScriptLoaded(org.milnet01.perch) was false.
  Cause, proven with a dummy package: on a settings reload (/KWin
  reconfigure) KWin unloads, by name, the script of every installed
  package not enabled in kwinrc. Perch installs its package as
  org.milnet01.perch, never enabled, and loaded its live script under the
  same name, so every reload unloaded it. A script loaded under a name no
  package has survived the same reload (control run). Fix: load under
  org.milnet01.perch.live; start() also unloads a ghost under the old name.
  Regression: test_the_script_survives_a_kwin_settings_reload in
  tests/backend/kwin/test_live_kwin.py, red before the fix.
  2026-11-11: confirmed in a Flatpak built from 08696a6: /KWin
  reconfigure, isScriptLoaded(org.milnet01.perch.live) still true, and
  restores still work after it.
  **Layman:** Each time KWin reloaded its settings, Perch stopped tracking windows without a word until you restarted it.
  Kind: fix.
  Source: measurement-2026-11-11 (PERC-0095 baseline).

- ✅ [PERC-0098] **Leave menus and dialogs alone; remember and restore only an app's main window.**
  Last-seen geometry is one record per app, and every window of the app
  wrote and received it. KWin popup-menu types (10, 11, 14, 18) mapped to
  "unknown", so plasmashell tray menus were restored too. PERC-0095's
  hold then kept the wrong geometry in place. Fix: MENU and SPLASH join
  the built-in exclusions; the KWin script reports popups as menus and a
  dialog's parent; last-seen covers only a NORMAL window with no parent
  that is its app's first open window.
  Shipped 2026-11-11 in 060d3ea. Live on Plasma Wayland in the rebuilt
  Flatpak: over two runs of a test window with a QMenu and a QDialog,
  Perch issued set_geometry for the two main windows only.
  **Layman:** Tray menus opened far from the click and dialogs opened tiny, because Perch put every window of an app in the same remembered spot.
  Kind: fix.
  Source: user-report-2026-11-11.

- ✅ [PERC-0099] **Quit always quits: a hung shutdown no longer leaves Perch running.**
  Seen twice on the Flatpak 2026-11-11: SIGTERM logged "shutting down",
  backend.stop() finished (KWin script unloaded), then the process sat
  idle in its Qt loop forever. The hung run logged qasync "loop ... is not
  the running loop" for task steps after app.quit(); a clean run did not.
  Not reproduced in isolation (a pending task, or one awaiting a worker
  thread, both exit cleanly). Fix: cli() arms a 10 s exit watchdog when
  teardown begins. Root cause still open: the watchdog's warning in
  perch.log marks each time it fires.
  Shipped 2026-11-11 in 8ce0321. Rebuilt Flatpak, three SIGTERMs sent
  while test windows were opening: exits after 5 s, 1 s and 3 s, KWin
  script unloaded; the watchdog did not need to fire. Root cause of the
  hang is still unidentified.
  Root cause found and fixed 2026-11-11 in PERC-0100: a task wakeup lost
  after qasync stops the loop, on Python 3.14. The watchdog stays as a
  backstop.
  **Layman:** Sometimes Perch kept running invisibly after you quit it; now it is made to exit after ten seconds at most.
  Kind: fix.
  Source: user-report-2026-11-11.

- ✅ [PERC-0100] **Find and fix the root cause of the shutdown hang behind PERC-0099.**
  Cause: after main() returns, qasync's run_until_complete processes Qt
  events once more with the loop marked stopped. Python 3.14 refuses to
  resume a task there ("loop ... is not the running loop") and the wakeup
  is lost; asyncio.run's _cancel_all_tasks then waits on that task
  forever. Seen in the journal for the 19:59 hung run on 2026-11-11.
  Fix: main() cancels and awaits every remaining task after
  backend.stop() (docs/01-architecture.md §Teardown order, step 5).
  tests/test_shutdown_drain.py runs the real main() in a child process;
  red on 3.14 before the fix (20 s timeout, same error), green after.
  Python 3.13 never showed the error, so the test is red only on 3.14.
  **Layman:** Quitting could hang if a window was being handled at that moment; Perch now finishes that work before it exits.
  Kind: fix.
  Source: user-report-2026-11-11.

- ✅ [PERC-0101] **A fixed-size window no longer overwrites its app's saved size.**
  Rolodex (Tinbox) locks by closing its main window and showing a
  fixed-size unlock window. That window became the app's only main
  window, took the app's last-seen record, could not grow to it, and the
  echo was saved as a user resize: state.json held 380x288 under
  app:python3.13. The main window then reopened at that size.
  Fix: a window the user cannot resize is not a main window
  (is_main_window); backends report WindowInfo.resizable.
  tests/core/test_reducer.py fixed-size cases red before, green after;
  KWin probe 2026-11-21: the Rolodex unlock window reports
  resizeable=false, min=max=380x260.
  **Layman:** An app's small password or login window no longer makes its main window open tiny.
  Kind: fix.
  Source: user-report-2026-11-21.

- 🚧 [PERC-0255] **Try Perch by hand on a real GNOME login, from the Flatpak.**
  The live tests use a headless GNOME 51 and an unpackaged Perch. By hand:
  install from the Flatpak with the Install button, log out and in, open
  and reopen a window, press a snap shortcut, lock and unlock. Check too
  that the sandbox lets Perch reach io.github.milnet01.Perch.Mutter; that
  is expected from Flatpak's rule for names under the app id, not tested.
  2026-12-23: the whole journey passes from the Flatpak's sandbox in a
  headless GNOME 51: Install, a new login, restore on reopen, a snap
  shortcut, and the shortcut after a simulated lock. The sandbox reaches
  io.github.milnet01.Perch.Mutter
  (tests/backend/mutter/test_live_flatpak.py). Four defects found and
  fixed in e3274d4. Left: the same steps on a real login. This machine
  logs in through SDDM, where GNOME has no screen lock, so the lock step
  needs a machine with GDM.
  **Layman:** Perch works on a test copy of GNOME; someone should still try it on a real one.
  Kind: test.
  Source: build-PERC-0092-2026-12-23.
  Priority: 2.

- ✅ [PERC-0256] **Tell Flatpak users a Settings command that works.**
  The tray hint and the setup wizard say to run `perch --settings`. In the Flatpak the command is `flatpak run io.github.milnet01.Perch --settings`. On GNOME without a tray this is the only way to Settings. Starting Perch again from the app list only says it is already running; opening Settings there would need no command at all.
  Starting Perch while it runs opens the running copy's Settings, so no
  command is needed. The hint and the wizard say so.
  **Layman:** Without a tray icon, Perch says to run a command to open its settings; in the Flatpak that command does not exist.
  Kind: fix.
  Source: PERC-0255-2026-12-23.
  Priority: 3.

## Smarts

Goal: Perch learns instead of only obeying.

- 📋 [PERC-0013] **Learn mode.**
  Observe where windows actually land over time and offer to promote a
  recurring pattern into a rule. Builds on the topology-scoped last-seen idea
  ("remember this arrangement per topology automatically") tracked in
  `docs/09-layouts-profiles.md`. [L]
  **Layman:** Perch notices habits and offers to make them permanent, instead of waiting for you to write a rule.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0014] **CLI frontend for scripting.**
  `perch apply coding`, `perch snap left-half`. Referenced from
  `docs/06-backend-stubs.md` § Sway / Hotkeys and `docs/08-ui.md` § Hotkeys as
  the self-grabbed-hotkey fallback for compositors that do not expose a hotkey
  API. [M]
  **Layman:** Drive Perch from a terminal or a script, not only from the tray menu.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0015] **Activity-scoped rules.**
  Rules that apply only within a given KDE Activity. [M]
  **Layman:** Different window rules for different KDE Activities.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0016] **`perch --test-rules <config.toml>` replay tool.**
  Replays a saved event stream against a config for rules-engine regression
  testing. Referenced from `docs/07-rules-engine.md` § Debugging and
  observability. [S]
  **Layman:** A way to check a rules file behaves as intended without moving any real windows.
  Kind: test.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0017] **Shareable layouts.**
  Export a single named layout to a portable `.perch-layout` file and import
  someone else's — distinct from the whole-config Export / Import pane
  (`docs/08-ui.md` § Import / Export), which ships the entire `config.toml`.
  Lets users pass one layout around ("here's my ultrawide coding setup")
  without exposing the rest of their config — rules, hotkeys, profiles. Builds
  on named layouts in `docs/09-layouts-profiles.md`. [M]
  **Layman:** Send one window arrangement to a friend without handing over all your other settings.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

---

## Wayland-native

Goal: one backend for the wlroots family instead of four hand-written stubs.

- 📋 [PERC-0018] **Backend built on the standard Wayland protocols.**
  `ext-foreign-toplevel-list` for enumeration plus the maturing placement
  protocols, working across wlroots compositors — promoting the Sway and
  Hyprland stubs, and where the protocol reaches the Mutter/GNOME stub, from
  stub to real support. [XL]
  **Layman:** One properly supported backend for several Wayland desktops, instead of four partial ones.
  Kind: implement.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0019] **Publish the GNOME Shell extension to extensions.gnome.org.**
  For the parts that still need an extension. [L]
  **Layman:** GNOME users can install the piece Perch needs from the normal GNOME extensions site.
  Kind: package.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 📋 [PERC-0020] **`docs/contributing-backend-mutter.md`.**
  GJS conventions, per-GNOME-branch policy and the release-to-EGO checklist.
  Owned by the first community contributor to take the Mutter stub to a full
  backend. Referenced from `docs/06-backend-stubs.md` § Contributor path. [M]
  **Layman:** Written instructions for whoever takes on full GNOME support.
  Kind: doc.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

---

## Windows edition — separate track

Perch does not run on Windows today: the backends depend on `sdbus` (Linux
system bus) and `python-xlib` (X11), and there is no Win32 backend. But the
core (tray, rules, memory, UI) is OS-agnostic and Qt already runs on Windows,
so a port is a self-contained new backend, not a rewrite. It roughly doubles
the platform surface to maintain forever — a cost the maintainer has explicitly
accepted: a Windows edition is a committed goal (maintainer request,
2026-07-18), scheduled after the Linux v1.x line stabilises. Its published
installer is bound by ground rule 6 in `docs/11-roadmap.md` — fully
self-contained, zero dependencies for the user, the same bar as the Linux
AppImage.

- 📋 [PERC-0021] **`WindowBackend` implementation over the Win32 API.**
  Enumerate / move / resize / virtual desktop. [XL]
  **Layman:** The piece that lets Perch actually control windows on Windows.
  Kind: implement.
  Source: maintainer request 2026-07-18.

- 📋 [PERC-0022] **Windows hotkeys, signed installer and Windows CI runners.**
  Global hotkeys via `RegisterHotKey`, a signed `.msi` / `.exe` installer, and
  Windows CI. The installer must be fully self-contained — the same
  zero-dependency bar as the Linux AppImage: the user installs one thing and
  runs it, with the Python runtime and Qt bundled, never a separate
  Python/PySide6 install. [L]
  **Layman:** A normal Windows installer that brings everything with it.
  Kind: package.
  Source: maintainer request 2026-07-18.

- 📋 [PERC-0023] **Windows self-update via the installer handoff.**
  The Windows half of PERC-0008. [M]
  **Layman:** Perch updates itself on Windows too.
  Kind: feature.
  Source: maintainer request 2026-07-18.

---

## Someday / unscheduled

- 💭 [PERC-0024] **D-Bus service interface for external triggers.**
  **Layman:** Let other programs tell Perch to do things.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 💭 [PERC-0025] **Headless daemon mode for minimal window managers.**
  **Layman:** Run Perch with no tray icon, for desktops that have no tray.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 💭 [PERC-0026] **Enforcement mode per rule — pin a window, fight user drags.**
  **Layman:** An option to keep a window pinned even if it gets dragged away.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 💭 [PERC-0027] **Full Plasma 5 support.**
  Out of v1 scope; the KWin backend refuses Plasma below 6 today, per
  `docs/05-backend-kwin.md`.
  **Layman:** Support for the older KDE Plasma 5 desktop.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 💭 [PERC-0028] **Config sync across machines.**
  **Layman:** Your Perch settings follow you to another computer.
  Kind: feature.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 💭 [PERC-0029] **Accessibility pass on the config dialog.**
  **Layman:** Make the settings window work well with screen readers and keyboard-only use.
  Kind: accessibility.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).

- 💭 [PERC-0030] **Docs / marketing site for discoverability.**
  **Layman:** A website so people can find Perch in the first place.
  Kind: marketing.
  Source: docs/11-roadmap.md Post-v1 ideas (migrated 2026-08-26).
