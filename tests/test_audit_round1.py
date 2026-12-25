"""Ronda 1 de auditoria externa (Gemini/DeepSeek/MiniMax) — contratos de hardening.

Cubre F6 (backups que no se pisan), F7 (ping con timeout), F8 (sudo con timeout)
y F10/F12/F14 (la palanca tolera `row` vacio y `status --json` roto).
"""
from __future__ import annotations

import json
import os
import subprocess

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


# ── F6 · backups con timestamp y retencion ────────────────────────────────────
def test_propagate_backup_never_overwrites(tmp_path, monkeypatch):
    import modules.tab_api_manager as am

    target = tmp_path / "config.json"
    target.write_text('{"v": 1}')
    worker = am.PropagateAllWorker([])

    worker._backup_file(str(target))
    target.write_text('{"v": 2}')
    worker._backup_file(str(target))

    backups = sorted(tmp_path.glob("config.json.bak-*"))
    assert len(backups) == 2
    contents = {p.read_text() for p in backups}
    assert contents == {'{"v": 1}', '{"v": 2}'}


def test_propagate_backup_retention_keeps_five(tmp_path):
    import modules.tab_api_manager as am

    target = tmp_path / "x.json"
    worker = am.PropagateAllWorker([])
    for i in range(8):
        target.write_text(json.dumps({"i": i}))
        worker._backup_file(str(target))

    assert len(list(tmp_path.glob("x.json.bak-*"))) == 5


# ── F7 · ping_host nunca cuelga ───────────────────────────────────────────────
def test_ping_host_timeout_is_controlled(monkeypatch):
    import modules.restart_workspace_engine as rwe

    def boom(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="ping", timeout=1)

    monkeypatch.setattr(rwe.subprocess, "run", boom)
    ok, latency = rwe.ping_host("10.0.0.9", 0.2)
    assert ok is False and latency == -1.0


def test_ping_host_passes_timeout_kwarg(monkeypatch):
    import modules.restart_workspace_engine as rwe

    seen = {}

    class R:
        returncode = 0

    def fake(cmd, **kw):
        seen.update(kw)
        return R()

    monkeypatch.setattr(rwe.subprocess, "run", fake)
    assert rwe.ping_host("10.0.0.9", 1.0)[0] is True
    assert seen.get("timeout", 0) >= 2.0


# ── F8 · sudo del cleaner con timeout ────────────────────────────────────────
def test_run_sudo_uses_timeout(monkeypatch):
    import modules.tab_cleaner as tc

    seen = {}

    class R:
        returncode = 0

    def fake(cmd, **kw):
        seen.update(kw)
        return R()

    monkeypatch.setattr(tc.subprocess, "run", fake)
    tc._run_sudo(["sudo", "-n", "rm", "-f", "/tmp/x"])
    assert seen.get("timeout") == 10.0


def test_cleaner_delete_survives_sudo_timeout(tmp_path, monkeypatch):
    import modules.tab_cleaner as tc

    victim = tmp_path / "nodelete.txt"
    victim.write_text("x")

    def raise_perm(*a, **kw):
        raise PermissionError

    real_remove = tc.os.remove
    monkeypatch.setattr(tc.os, "remove", raise_perm)

    def timeout_sudo(cmd, timeout=10.0):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

    monkeypatch.setattr(tc, "_run_sudo", timeout_sudo)
    action = tc.ActionDelete(str(victim), "file")
    events = list(action.execute(really_delete=True, use_sudo=True))
    assert any("ERROR" in state or "TIMEOUT" in state.upper() for _, _, state in events)
    monkeypatch.setattr(tc.os, "remove", real_remove)


# ── F10/F12/F14 · la palanca tolera payloads rotos ──────────────────────────
@pytest.fixture()
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_lever_card_tolerates_missing_row(qapp):
    from modules.tab_harness_lever import LeverCard

    card = LeverCard("opencode", "#22C55E")
    spec = {
        "active": "nvidia_free",
        "gears": {"nvidia_free": {"provider": "nim_local", "model": "m"}},
    }
    card.set_state(spec, None)
    assert "DRIFT" in card.pill.text()
    assert "target:" in card.pending.text()
    card.set_state(spec, {"match": False})
    assert "DRIFT" in card.pill.text()
    card.set_state(spec, {"match": True, "detected": {}})
    assert "OK" in card.pill.text()


def test_detected_survives_broken_status(monkeypatch):
    import modules.tab_harness_lever as lv

    class R:
        returncode = 1
        stdout = ""
        stderr = "boom"

    monkeypatch.setattr(lv.subprocess, "run", lambda *a, **kw: R())
    assert lv._detected() == {}


def test_lever_apply_emits_selected_gear(qapp):
    from modules.tab_harness_lever import LeverCard

    card = LeverCard("opencode", "#22C55E")
    spec = {
        "active": "nvidia_free",
        "writable": True,
        "gears": {
            "nvidia_free": {"provider": "nim_local", "model": "m"},
            "opencode_flash": {"provider": "opencode_go", "model": "m2"},
        },
    }
    card.set_state(spec, {"match": True, "detected": {"full": "nim_local/m"}})
    seen = []
    card.request.connect(lambda agent, gear: seen.append((agent, gear)))
    card._on_selected("opencode_flash")
    card._apply()
    assert seen == [("opencode", "opencode_flash")]


def test_status_worker_reports_rows_without_blocking(qapp, monkeypatch):
    import modules.tab_harness_lever as lv

    monkeypatch.setattr(lv, "_detected", lambda: {"opencode": {"match": True}})
    worker = lv._StatusWorker()
    got = {}
    worker.rows.connect(lambda rows: got.update(rows))
    worker.start()
    assert worker.wait(5000)
    qapp.processEvents()
    assert got.get("opencode", {}).get("match") is True
