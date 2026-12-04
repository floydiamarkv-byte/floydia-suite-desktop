"""Tests de coherencia para Modo Agente Sudo (sudo_manager, TabCleaner y FloydIASuiteApp)."""
import os
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6")

from modules import sudo_manager as sm  # noqa: E402
from modules import tab_cleaner as tc  # noqa: E402


def test_build_sudoers_install_cmd_atomic():
    cmd = sm.build_sudoers_install_cmd(user="tec", target="/etc/sudoers.d/tec-nopasswd")
    assert "mktemp" in cmd
    assert "chmod 440" in cmd
    assert "visudo -cf" in cmd
    assert "mv -f" in cmd
    assert "tec ALL=(ALL:ALL) NOPASSWD: ALL" in cmd


def test_get_sudo_mode_distinguishes_nopasswd_ticket_and_locked(monkeypatch):
    monkeypatch.setattr(sm, "is_sudo_nopasswd_active", lambda: True)
    monkeypatch.setattr(sm, "is_sudo_session_active", lambda: True)
    assert sm.get_sudo_mode() == "nopasswd"

    monkeypatch.setattr(sm, "is_sudo_nopasswd_active", lambda: False)
    monkeypatch.setattr(sm, "is_sudo_session_active", lambda: True)
    assert sm.get_sudo_mode() == "ticket"

    monkeypatch.setattr(sm, "is_sudo_nopasswd_active", lambda: False)
    monkeypatch.setattr(sm, "is_sudo_session_active", lambda: False)
    assert sm.get_sudo_mode() == "locked"


def test_enable_and_disable_sudo_nopasswd_via_session_without_password(monkeypatch):
    state = {"nopass": False, "ticket": True}
    monkeypatch.setattr(sm, "is_sudo_nopasswd_active", lambda: state["nopass"])
    monkeypatch.setattr(sm, "is_sudo_session_active", lambda: state["nopass"] or state["ticket"])
    monkeypatch.setattr(sm, "sync_agent_mode_tray", lambda active: None)

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["sudo", "-n", "bash"]:
            state["nopass"] = True
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[:3] == ["sudo", "-n", "rm"]:
            state["nopass"] = False
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd == ["sudo", "-k"]:
            state["ticket"] = False
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")

    monkeypatch.setattr(sm.subprocess, "run", fake_run)

    ok, _ = sm.enable_sudo_nopasswd()
    assert ok is True
    assert state["nopass"] is True
    assert any(c[:3] == ["sudo", "-n", "bash"] for c in calls)

    ok2, _ = sm.disable_sudo_nopasswd()
    assert ok2 is True
    assert state["nopass"] is False
    assert ["sudo", "-k"] in calls


def test_tab_cleaner_syncs_with_real_nopasswd_on_startup(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", []))
    monkeypatch.setattr(tc, "get_sudo_mode", lambda: "nopasswd")
    monkeypatch.setattr(tc, "is_sudo_nopasswd_active", lambda: True)
    monkeypatch.setattr(tc, "check_sudo_active", lambda: True)

    widget = tc.TabCleaner()
    assert widget.chk_sudo.isChecked() is True
    assert "NOPASSWD" in widget.lbl_sudo_status.text()

    # Si restore_state recibe sudo_enabled=False pero NOPASSWD sigue activo en sistema,
    # mantiene la coherencia con la verdad del sistema.
    widget.restore_state({"sudo_enabled": False})
    assert widget.chk_sudo.isChecked() is True
    assert "NOPASSWD" in widget.lbl_sudo_status.text()
    widget.close()


def test_main_window_header_and_tray_reflect_sudo_mode(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    import floydia_suite_app as app_mod

    app = QApplication.instance() or QApplication([])
    mode_holder = {"mode": "nopasswd"}
    monkeypatch.setattr(app_mod, "get_sudo_mode", lambda: mode_holder["mode"])
    monkeypatch.setattr(app_mod, "is_sudo_nopasswd_active", lambda: mode_holder["mode"] == "nopasswd")
    monkeypatch.setattr(app_mod.FloydIASuiteApp, "restore_session_state", lambda self, initial_tab=None: None)
    monkeypatch.setattr(app_mod.FloydIASuiteApp, "switch_tab", lambda self, idx: None)

    win = app_mod.FloydIASuiteApp(initial_tab=0)
    assert "ON" in win.btn_agent_sudo.text()
    assert "Desactivar" in win.action_toggle_sudo.text()
    assert "ON (NOPASSWD)" in win.tray_icon.toolTip()

    mode_holder["mode"] = "locked"
    win.refresh_sudo_status()
    assert "OFF" in win.btn_agent_sudo.text()
    assert "Activar" in win.action_toggle_sudo.text()
    assert "Seguro" in win.tray_icon.toolTip()
    win.close()
