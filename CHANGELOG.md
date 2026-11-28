# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
