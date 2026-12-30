# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Native **`TabCloudUpload`** tab (`modules/tab_cloud_upload.py`, lazy-loaded)
  acting as a non-blocking Unix socket client for the local headless cloud
  upload engine (no personal paths, emails, or secrets hardcoded in the repo).
- Collapsible sidebar toggle (`☰`) and scrollable sidebar navigation
  (`QScrollArea`) in `floydia_suite_app.py`.
- Regression tests in `tests/test_cloud_upload_and_responsive.py` covering
  `TabCloudUpload` contracts and the HP45 `1366×768` responsive window bounds.
- Four new operational tabs (13 tabs total): `TabClientAccess` (tools, clients
  & MX/mail R0 audit), `TabOpencodeDashboard` (live OpenCode multi-account &
  swarm monitor), `TabRclone` (rclone mount manager), and `TabPropagation`
  (selective Brave→Chrome sync, harness sync & manual HP45 gate).
- SVG icons for MCP Cockpit actions (`assets/icons/btn_discover.svg`,
  `assets/icons/btn_save.svg`) and host-role window badge (`FLOYDIA_HOST_ROLE`).
- Regression test suite `tests/test_audit_production_2026_12.py` covering
  `FSU-AUD-01`..`FSU-AUD-10`.
- Reboot Hub support for **Chromecast** (`type: "chromecast"`, `POST /setup/reboot`
  on `:8008`, configurable via `CHROMECAST_IP`) and multi-subnet `fallback_ips` /
  `candidate_ips` health checks in `restart_workspace_engine.py` and `tab_reboot.py`.
- 60 s TTL cache in `sudo_manager.py` (`_sudoers_mtime`, `invalidate_sudo_cache`,
  `force=False`) to avoid spawning `sudo -k -n true` on every UI refresh.
- Regression tests in `tests/test_suite_updates_2026_12.py` covering the
  `sudo_manager` TTL cache, Chromecast reboot flow, `fallback_ips`, and inline
  `.env` comment parsing.

### Changed
- `restart_workspace_engine.py` now parses `.env` lines through
  `modules._paths.resolve_env_line()` (with a quote-aware fallback for inline
  comments).
- Removed duplicate `ThreadPoolExecutor` import in `modules/tab_radar.py`.
- `tab_reboot.py` updates each node subtitle dynamically with the active IP/port
  reported by `check_node_health()`.
- `tab_mcp_skills.py` now edits `~/.gemini/config/mcp_config.full.json` when
  present and invokes `SCRIPTS/sync_mcp_projection.py` instead of overwriting
  the projected `mcp_config.json` directly, removes a duplicate `opencode.jsonc`
  read block, and guards `projection_manifest.py` reconciliation against
  sandboxed `HOME` directories during automated tests.
- `reset_agent_engines.py` now delegates OpenCode, Hermes, and DSH resets to
  `SCRIPTS/agent_gear.py` when running inside a FloydIA workspace (with a
  `0o600`, MCP-preserving `state_store` fallback for standalone clones).
- `state_store.py` extends protected-path guards to `~/.gemini/config/mcp_config.json`
  and `SCRIPTS/harness_mode.json`, and `assets/icon-256.png` / `assets/icon-512.png`
  are now bundled in `assets/` (`139` automated tests passing).

### Fixed
- `FSU-NEW-01`: Enforced `0o600` permissions on `HERMES_CONFIG` (and `.bak-suite`) in `tab_mcp_skills.py` and switched `tab_radar.py` YAML fragment exports to sanitized `atomic_write_text(..., mode=0o600)`.
- `FSU-NEW-02`: Fixed `tab_rclone.save_ssot()` returning `False` on success (`bool(None)`), restoring UI confirmation and table refresh on `➕ Registrar en SSOT`.
- `FSU-NEW-03`: Implemented `_zombie_workers` retention and `wait_for_shutdown(timeout_ms)` across `TabOptimizer`, `TabCleaner`, `TabMcpSkills`, and `TabApiManager` so all 13 tabs comply with `FSU-002` without risking `QThread` destruction crashes.
- `FSU-NEW-04`: Aligned `TabOptimizer` `action_journal.jsonl` path with `resolve_state_dir()` (outside Dropbox) and added `"module": "tab_optimizer"` for `telemetry.py` ingestion.
- `FSU-NEW-06` / `FSU-NEW-07`: Removed untracked `modules/tab_reboot.py.bak-uptime`, installed `assets/*.png` in `packaging/PKGBUILD`, wired `nav_cloud.svg` to `Montador rclone`, updated `TabReboot` init node count and CLI `--tab` help, and synced `README.md` test badge.
- `FSU-AUD-01`: Removed `sandbox-policy` and `approval` directives from
  `sync_mcps_to_dsh` fragment export, added clean-clone fallback via
  `_harness_write_grant`, sanitized MCP export caches and enforced `0o600`.
- `FSU-AUD-02`: Removed private client/account hints from `tab_propagation.py`
  (now env-driven via `FLOYDIA_PERSONAL_PROFILE_HINTS` /
  `FLOYDIA_CLIENT_PROFILE_HINTS`) and sanitized process/subprocess/log output in
  `tab_opencode_dashboard.py`, `tab_client_access.py`, `tab_rclone.py`, and
  `tab_propagation.py`.
- `FSU-AUD-03`: Enforced path containment and atomic writes with 5-backup
  retention in `propagate_brave_to_chrome`, and strict remote name / mountpoint
  containment in `tab_rclone.py`.
- `FSU-AUD-04`: Added explicit `subprocess.run(..., timeout=...)` and
  `TimeoutExpired` handling in `ActionTrashMounts`, `sudo -S -v`, and
  `ProcessActionWorker` (`sudo -n systemctl restart`).
- `FSU-AUD-05`: Unpacked `_build_ssh_base` tuple in `tplink` reboot path
  (`restart_workspace_engine.py`) and initialized `size` / `processed` before
  `try:` blocks in `tab_cleaner.py`.
- `FSU-AUD-06`: Updated `.gitleaks.toml` allowlist for `*env_key` metadata and
  removed untracked `.bak-*` artifacts.
- `FSU-AUD-07`: Made `TabOpencodeDashboard`, `TabRclone`, and `TabPropagation`
  non-blocking (`CancellableThread` workers) and implemented `wait_for_shutdown`
  across all tabs including `TabHarnessLever`.
- `FSU-AUD-08`: Fixed `make_appimage.sh`, `PKGBUILD`, Flatpak manifest, desktop
  entry, and `.github/workflows/ci.yml` (`compileall`, `TMPDIR=/tmp`, portable
  path guard).
- `FSU-AUD-09`: Aligned `telemetry.py` default `action_journal.jsonl` lookup
  with `resolve_state_dir()`.
- `FSU-AUD-10`: Updated `.env.example` to `${VAR_NAME}` placeholders and synced
  `README.md` dependency/tab/test metadata.

## [0.1.1] - 2026-11-27

### Fixed (audit 2026-11-27)

- Harness lever no longer reports a permanent `DRIFT`: `agent_gear set --apply`
  now persists `agent_gears.agents.<agent>.active` in the SSOT through the
  transactional writer (`fcntl.flock`, timestamped backup, `os.replace`,
  post-write verification).
- The OpenCode gear now also projects the primary agent (`agent.build.model`) in
  both the global and the project config, so the desktop default matches the
  lever instead of staying on OpenCode Go.
- `PropagateAllWorker` backups use microsecond timestamps and keep the last 5,
  instead of overwriting `path.bak` on every propagation.
- Privileged deletions (`sudo -n rm/rmdir`) and ICMP probes have hard timeouts;
  `TimeoutExpired` is reported per item and the batch continues.
- Root `harness_mode.json` is a mirror again: divergence is surfaced as
  `mirror.ok=false` plus a `[AVISO]` line, never silent.
- `apply_agent` is transactional across the whole batch: a mid-write failure
  restores every previously written file (or removes a newly created one) and
  reports rollback errors in the `GearError`.

### Added (audit 2026-11-27)

- `path_within_scope()` containment for every cleaner deletion; symlinks that
  escape the category root are skipped (`OUT_OF_SCOPE`).
- `_StatusWorker` runs `agent_gear status --json` off the Qt thread with a
  reentry guard, so the lever never blocks the UI.
- Audit regression suite: `tests/test_audit_round1.py` (lever contract, backup
  retention, ping/sudo timeouts, worker, mirror divergence) and
  `SCRIPTS/tests/test_agent_gear.py` (SSOT persistence, rollback, concurrency).

### Fixed
- MCP → DSH sync no longer injects `sandbox-policy` (`mode: danger-full-access`)
  nor `approval` (`policy: never`) into the generated `cordis.patch.yml`.
  Those directives belong to the operator's DSH profile and are never relaxed
  by an MCP synchronization.
- `SIGABRT` (exit 134) in `TabReboot.confirm_and_start_reboot`: building a
  `QPixmap` without a `QApplication` instance triggered a Qt `qFatal` that
  aborted the whole pytest session. The icon is now only built when a
  `QApplication` exists, degrading to the native `QMessageBox` icon in
  headless mode.
- Absolute user paths removed from `tab_reboot.py`, `tab_radar.py` and
  `tab_api_manager.py`. The `SCRIPTS` directory is now resolved through
  `modules/_paths.py` (`$FLOYDIA_WORKSPACE` + upward search).

### Added
- `SECURITY.md`: private vulnerability reporting, threat model and contributor
  hardening rules.
- `CONTRIBUTING.md`: local setup, ground rules and pre-flight checklist.
- Issue templates (bug report, feature request) and a pull request template.
- `CHANGELOG.md`.
- `gitleaks` secret scanning as a dedicated CI job.

### Changed
- The DSH sync degrades gracefully in a clean clone: when the canonical
  workspace synchronizer is not present, the atomic export is used as the
  canonical patch instead of raising.
- `.env` parsing goes through the canonical `env_loader` when available and
  falls back to an equivalent local parser otherwise.
- Test fixtures for protected paths are now portable (`expanduser`) instead of
  embedding a developer machine layout.

### Removed
- Personal absolute paths from the public test suite.

## [0.1.0] - 2026-10-21

### Added
- FloydIA Suite 2.0 (F-Suite): AI Radar & model observatory, MCP Cockpit &
  Skills Studio, multi-account API Manager, SRE BleachBit Cleaner, SRE
  Governor, infrastructure/Reboot Hub and network diagnostics.
- Real 1-click propagation of MCP configuration to OpenCode, Hermes and the
  DeepSeek Harness, with atomic writes, `.bak` backups and an auditable write
  path.
- PyQt6 GUI with HiDPI support, bilingual diagnostic output and a design-web
  skills preset.
- 51-test pytest suite with a CI matrix on Python 3.10–3.12.

[Unreleased]: https://github.com/floydiamarkv-byte/floydia-suite-desktop/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/floydiamarkv-byte/floydia-suite-desktop/releases/tag/v0.1.1
[0.1.0]: https://github.com/floydiamarkv-byte/floydia-suite-desktop/releases/tag/v0.1.0
