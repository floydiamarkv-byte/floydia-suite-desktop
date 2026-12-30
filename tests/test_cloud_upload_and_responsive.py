#!/usr/bin/env python3
"""Tests de la pestaña Cloud Upload integrada y del contrato responsivo HP45 (1366x768)."""

import os
import sys

import pytest

pytest.importorskip("PyQt6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QScrollArea

from conftest import SUITE_ROOT

if SUITE_ROOT not in sys.path:
    sys.path.insert(0, SUITE_ROOT)


_QAPP = None


def _qapp():
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


def test_cloud_upload_tab_registered_and_lazy():
    import floydia_suite_app as app

    assert "tab_cloud_upload" in app.TAB_MODULE_KEYS
    idx = app.TAB_MODULE_KEYS.index("tab_cloud_upload")
    assert app.TAB_SPECS[idx] == ("modules.tab_cloud_upload", "TabCloudUpload")


def test_cloud_upload_tab_renders_and_shuts_down():
    _qapp()
    from modules.tab_cloud_upload import TabCloudUpload

    tab = TabCloudUpload(auto_poll=False)
    try:
        # Estado offline limpio
        tab.apply_engine_state({}, online=False)
        assert tab.lbl_phase.text() == "MOTOR DETENIDO"
        assert not tab.btn_start.isEnabled()

        # Estado online mockeado con cuentas dinámicas (sin correos reales)
        sample_state = {
            "phase": "uploading",
            "auto": True,
            "paused": False,
            "window": {"start": "03:00", "end": "09:00"},
            "schedule": {"in_window": True, "seconds_to_end": 3600},
            "totals": {"done": 512 * 1024 * 1024, "total": 1024 * 1024 * 1024, "speed": 10 * 1024 * 1024, "eta": 50},
            "mount_ok": True,
            "updated_at": "2026-12-30T13:30:00",
            "jobs": {
                "acc1": {
                    "label": "Cuenta Principal",
                    "enabled": True,
                    "status": "uploading",
                    "dest": "remote_a:UPLOAD",
                    "source": "mock_src_a",
                    "done": 256 * 1024 * 1024,
                    "total": 512 * 1024 * 1024,
                    "speed": 5 * 1024 * 1024,
                    "eta": 50,
                    "free": 5 * 1024**4,
                    "need": 512 * 1024 * 1024,
                },
                "acc2": {
                    "label": "Cuenta Secundaria",
                    "enabled": False,
                    "status": "idle",
                    "dest": "remote_b:UPLOAD",
                    "source": "mock_src_b",
                    "done": 0,
                    "total": 0,
                    "speed": 0,
                    "eta": None,
                },
            },
        }
        tab.apply_engine_state(sample_state, online=True)
        assert tab.lbl_phase.text() == "SUBIENDO"
        assert tab.btn_stop.isEnabled()
        assert not tab.btn_start.isEnabled()
        assert set(tab._cards.keys()) == {"acc1", "acc2"}
        assert "5.0 TiB" in tab._cards["acc1"].lbl_quota.text()
        assert not tab._cards["acc2"].chk_enabled.isChecked()
    finally:
        assert tab.wait_for_shutdown(1500) is True


def test_responsive_window_contract_for_hp45(monkeypatch):
    _qapp()
    import floydia_suite_app as app
    import modules.tab_rclone as trc

    monkeypatch.setattr(trc, "list_rclone_remotes", lambda: [])
    win = app.FloydIASuiteApp(initial_tab=0)
    try:
        assert win.minimumWidth() <= 900, f"minimumWidth demasiado alto: {win.minimumWidth()}"
        assert win.minimumHeight() <= 600, f"minimumHeight demasiado alto: {win.minimumHeight()}"
        assert isinstance(win.sidebar_scroll, QScrollArea)
        assert len(win.nav_buttons) == len(app.TAB_MODULE_KEYS)

        # Simular viewport útil de HP45 (1366x768 menos barra/gaps = 1366x720)
        win.resize(1366, 720)
        QApplication.processEvents()
        assert win.width() <= 1366
        assert win.height() <= 720

        # Toggle de sidebar para pantallas compactas
        assert hasattr(win, "btn_toggle_sidebar")
        win.btn_toggle_sidebar.click()
        QApplication.processEvents()
        assert win.sidebar.isHidden()
        win.btn_toggle_sidebar.click()
        QApplication.processEvents()
        assert not win.sidebar.isHidden()
    finally:
        for tab_obj in win.tab_instances:
            if tab_obj is not None and callable(getattr(tab_obj, "wait_for_shutdown", None)):
                try:
                    tab_obj.wait_for_shutdown(1500)
                except Exception:
                    pass
        win.close()
