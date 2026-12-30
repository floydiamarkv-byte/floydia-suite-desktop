"""Tests unitarios para los fixes 2026-12 de tab_rclone y reboot hub."""
from __future__ import annotations

import hashlib
import json
import subprocess
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QPushButton

from modules import restart_workspace_engine as rwe
from modules import tab_rclone
from modules import tab_reboot


class _FakeResp:
    def __init__(self, body: str = "", status: int = 200):
        self._body = body.encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeOpener:
    def __init__(self, handler):
        self._handler = handler
        self.requests = []

    def open(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        data = req.data if hasattr(req, "data") else None
        self.requests.append((method, url, data, timeout))
        return self._handler(method, url, data)


def test_rclone_meta_reads_auth_without_exposing_secrets(tmp_path: Path):
    conf = tmp_path / "rclone.conf"
    conf.write_text(
        "[gdrive_ok]\n"
        "type = drive\n"
        "token = {\"access_token\":\"SUPER_SECRET\"}\n\n"
        "[gdrive_alias]\n"
        "type = alias\n"
        "remote = gdrive_ok:sub\n\n"
        "[mega_ok]\n"
        "type = mega\n"
        "pass = ENCRYPTED_PASS\n\n"
        "[drive_empty]\n"
        "type = drive\n",
        encoding="utf-8",
    )
    meta = tab_rclone.get_rclone_remotes_meta(conf)
    assert meta["gdrive_ok"] == {"type": "drive", "authenticated": True}
    assert meta["gdrive_alias"]["authenticated"] is True
    assert meta["mega_ok"] == {"type": "mega", "authenticated": True}
    assert meta["drive_empty"] == {"type": "drive", "authenticated": False}
    assert "SUPER_SECRET" not in repr(meta)
    assert "ENCRYPTED_PASS" not in repr(meta)


def test_tab_rclone_shows_oauth_ok_and_extra_remotes(monkeypatch, tmp_path: Path):
    _app = QApplication.instance() or QApplication([])
    conf = tmp_path / "rclone.conf"
    conf.write_text(
        "[gdrive_iot]\n"
        "type = drive\n"
        "token = {\"access_token\":\"secret1\"}\n\n"
        "[gdrive_extra]\n"
        "type = drive\n"
        "token = {\"access_token\":\"secret2\"}\n",
        encoding="utf-8",
    )
    ssot_file = tmp_path / "cloud_mounts_ssot.json"
    ssot_data = {
        "schema_version": 1,
        "base_dir": str(tmp_path / "CLOUD"),
        "vfs_defaults": {},
        "mounts": [
            {"alias": "IoT", "account": "iot@example.com", "remote": "gdrive_iot", "provider": "drive", "primary": True, "autostart": False},
            {"alias": "Pend", "account": "pend@example.com", "remote": "gdrive_pend", "provider": "drive", "primary": True, "autostart": False},
        ],
    }
    ssot_file.write_text(json.dumps(ssot_data), encoding="utf-8")
    monkeypatch.setattr(tab_rclone, "RCLONE_CONF_PATH", conf)
    monkeypatch.setattr(tab_rclone, "SSOT_PATH", ssot_file)
    monkeypatch.setattr(tab_rclone, "list_rclone_remotes", lambda: {"gdrive_iot", "gdrive_extra"})
    monkeypatch.setattr(tab_rclone, "get_mounted_paths", lambda: set())
    monkeypatch.setattr(tab_rclone.TabRclone, "refresh_remotes", lambda self: None)

    tab = tab_rclone.TabRclone()
    try:
        tab._on_worker_done(ssot_data, ["gdrive_iot", "gdrive_extra"], [], "status ok")

        assert tab.tbl.rowCount() == 3
        assert "OAUTH OK · DESMONTADO" in tab.tbl.item(0, 2).text()
        assert "PENDIENTE OAUTH" in tab.tbl.item(1, 2).text()
        assert "NO EN SSOT" in tab.tbl.item(2, 2).text()

        btn_wrap = tab.tbl.cellWidget(2, 5)
        btn = btn_wrap.findChild(QPushButton)
        assert btn is not None
        assert "Registrar en SSOT" in btn.text()

        tab._register_in_ssot("gdrive_extra", "drive")
        assert "✅" in tab.lbl_info.text()
        saved = json.loads(ssot_file.read_text(encoding="utf-8"))
        assert any(m["remote"] == "gdrive_extra" for m in saved["mounts"])
        assert tab_rclone.save_ssot(saved) is True
    finally:
        tab.close()
        tab.deleteLater()


def test_reboot_config_has_tplink_http_tablet_ip_and_ont_huawei():
    by_id = {n["id"]: n for n in tab_reboot.DEFAULT_NODES}
    assert by_id["tplink_ap"]["check_port"] == 80
    assert by_id["tablet_sm_t550"]["default_ip"] == "192.168.100.20"
    assert "192.168.100.11" in by_id["tablet_sm_t550"]["fallback_ips"]
    assert "ont_huawei" in by_id
    ont = by_id["ont_huawei"]
    assert ont["type"] == "huawei_ont"
    assert ont["default_ip"] == "192.168.100.1"
    assert ont["check_port"] == 80
    assert ont["enabled"] is False


def test_tplink_http_reboot_success_and_missing_pass():
    node = {
        "id": "tplink_ap",
        "name": "TP-Link AP",
        "type": "tplink",
        "ip_env_key": "S20_TPLINK_AP_IP",
        "default_ip": "192.0.2.210",
        "user_env_key": "S20_TPLINK_AP_USER",
        "default_user": "admin",
        "pass_env_key": "S20_TPLINK_AP_PASS",
        "timeout": 5,
    }
    ok_missing, msg_missing = rwe.execute_reboot_node(node, {}, dry_run=False)
    assert ok_missing is False
    assert "S20_TPLINK_AP_PASS" in msg_missing

    def handler(method, url, data):
        if url.endswith("/data/login.json"):
            return _FakeResp('{"error":0,"dutMode":"EAP110"}')
        if "/data/configReboot.json" in url:
            return _FakeResp('{"success":true}')
        return _FakeResp("<html></html>")

    opener = _FakeOpener(handler)
    with patch.object(rwe.urllib.request, "build_opener", return_value=opener):
        ok, msg = rwe.execute_reboot_node(
            node,
            {"S20_TPLINK_AP_IP": "192.0.2.210", "S20_TPLINK_AP_USER": "admin", "S20_TPLINK_AP_PASS": "pwtest"},
            dry_run=False,
        )
    assert ok is True
    assert "192.0.2.210" in msg
    post_data = urllib.parse.parse_qs(opener.requests[1][2].decode("utf-8"))
    assert post_data["password"][0] == hashlib.md5(b"pwtest").hexdigest().upper()
    assert any("/data/configReboot.json" in u for _, u, _, _ in opener.requests)


def test_tplink_http_reboot_rejects_bad_login():
    node = {
        "id": "tplink_ap",
        "name": "TP-Link AP",
        "type": "tplink",
        "ip_env_key": "S20_TPLINK_AP_IP",
        "default_ip": "192.0.2.210",
        "user_env_key": "S20_TPLINK_AP_USER",
        "default_user": "admin",
        "pass_env_key": "S20_TPLINK_AP_PASS",
    }

    def handler(method, url, data):
        if url.endswith("/data/login.json"):
            return _FakeResp('{"error":1}')
        return _FakeResp("<html></html>")

    opener = _FakeOpener(handler)
    with patch.object(rwe.urllib.request, "build_opener", return_value=opener):
        ok, msg = rwe.execute_reboot_node(node, {"S20_TPLINK_AP_PASS": "bad"}, dry_run=False)
    assert ok is False
    assert "error=1" in msg


def test_adb_reuses_active_device_and_handles_unauthorized():
    node = {
        "id": "tablet_sm_t550",
        "name": "Tablet Samsung SM-T550",
        "type": "adb_android",
        "ip_env_key": "S30_TABLET_SMT550_IP",
        "default_ip": "192.0.2.20",
        "check_port": 5555,
    }
    calls = []

    def fake_run_ok(cmd, **kwargs):
        calls.append(cmd)
        if "get-state" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="device\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with patch.object(rwe.subprocess, "run", side_effect=fake_run_ok):
        ok, _ = rwe.execute_reboot_node(node, {}, dry_run=False)
    assert ok is True
    assert not any("disconnect" in c for c in calls)
    assert not any("connect" in c for c in calls)

    def fake_run_unauth(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="error: device unauthorized.\n")

    with patch.object(rwe.subprocess, "run", side_effect=fake_run_unauth):
        ok2, msg2 = rwe.execute_reboot_node(node, {}, dry_run=False)
    assert ok2 is False
    assert "RSA" in msg2


def test_huawei_ont_reboot_flow_and_missing_token():
    node = {
        "id": "ont_huawei",
        "name": "ONT Huawei CANTV",
        "type": "huawei_ont",
        "ip_env_key": "TEST_ONT_IP",
        "default_ip": "192.0.2.1",
        "user_env_key": "TEST_ONT_USER",
        "default_user": "telecomadmin",
        "pass_env_key": "TEST_ONT_PASS",
        "timeout": 5,
    }

    def handler_ok(method, url, data):
        if url.endswith("/asp/GetRandCount.asp"):
            return _FakeResp("\ufeffabc123token")
        if url.endswith("/login.cgi"):
            return _FakeResp("<html></html>")
        if url.endswith("/html/ssmp/cfgfile/cfgfile.asp"):
            return _FakeResp('<input type="hidden" id="hwonttoken" value="csrf999" />')
        if "ResetBoard" in url:
            return _FakeResp("ok")
        return _FakeResp("")

    opener = _FakeOpener(handler_ok)
    with patch.object(rwe.urllib.request, "build_opener", return_value=opener):
        ok, msg = rwe.execute_reboot_node(node, {"TEST_ONT_PASS": "pw_ont"}, dry_run=False)
    assert ok is True
    assert "192.0.2.1" in msg
    reb_req = [r for r in opener.requests if "ResetBoard" in r[1]]
    assert len(reb_req) == 1
    assert b"x.X_HW_Token=csrf999" in reb_req[0][2]


def test_huawei_ont_get_node_uptime_and_logout():
    node = {
        "id": "ont_huawei",
        "name": "ONT Huawei CANTV",
        "type": "huawei_ont",
        "ip_env_key": "TEST_ONT_IP",
        "default_ip": "192.0.2.1",
        "user_env_key": "TEST_ONT_USER",
        "default_user": "telecomadmin",
        "pass_env_key": "TEST_ONT_PASS",
    }

    def handler(method, url, data):
        if url.endswith("/asp/GetRandCount.asp"):
            return _FakeResp("\ufefftok123")
        if url.endswith("/login.cgi"):
            return _FakeResp("<html></html>")
        if url.endswith("/html/ssmp/deviceinfo/deviceinfo.asp"):
            return _FakeResp("var dev_uptime = '694769';")
        if "logout.cgi" in url:
            return _FakeResp("ok")
        return _FakeResp("")

    opener = _FakeOpener(handler)
    with patch.object(rwe.urllib.request, "build_opener", return_value=opener):
        secs, txt = rwe.get_node_uptime(node, {"TEST_ONT_PASS": "pw_ont"}, "192.0.2.1")
    assert secs == 694769.0
    assert txt == "8d 00h"
    assert any("logout.cgi" in u for _, u, _, _ in opener.requests)


def test_parse_adb_uptime_output_android_versions():
    # Android 10 /proc/uptime
    assert rwe._parse_adb_uptime_output("285619.11 491499.00") == 285619.11
    # Android 16/17 uptime -p
    assert rwe._parse_adb_uptime_output("up 3 days, 7 hours, 20 minutes") == (3 * 86400 + 7 * 3600 + 20 * 60)
    assert rwe._parse_adb_uptime_output("up 1 week, 2 days, 4 hours, 5 minutes") == (
        604800 + 2 * 86400 + 4 * 3600 + 5 * 60
    )
    # uptime clásico
    assert rwe._parse_adb_uptime_output("22:11:38 up 3 days,  7:20,  0 users,  load average: 4.06, 4.10, 4.13") == (
        3 * 86400 + 7 * 3600 + 20 * 60
    )
    assert rwe._parse_adb_uptime_output("22:11:38 up 45 min,  0 users,  load average: 0.1, 0.2, 0.3") == 45 * 60
    assert rwe._parse_adb_uptime_output("22:11:38 up 12:34,  0 users") == (12 * 3600 + 34 * 60)
    # Inválido
    assert rwe._parse_adb_uptime_output("") is None
    assert rwe._parse_adb_uptime_output("error: device not found") is None


def test_redmi_labels_and_disabled_by_default():
    by_id = {n["id"]: n for n in tab_reboot.DEFAULT_NODES}
    assert by_id["redmi_14c"]["name"] == "REDMI-14C FLOYDIA"
    assert by_id["redmi_14c"]["enabled"] is False
    assert by_id["phone_coquita_crochet"]["name"] == "REDMI-A5 C.CROCHET"
    assert by_id["phone_coquita_crochet"]["enabled"] is False

    cache_cfg = Path(__file__).resolve().parent.parent / "cache" / "restart_nodes_config.json"
    data = json.loads(cache_cfg.read_text(encoding="utf-8"))
    c_by_id = {n["id"]: n for n in data}
    assert c_by_id["redmi_14c"]["name"] == "REDMI-14C FLOYDIA"
    assert c_by_id["redmi_14c"]["enabled"] is False
    assert c_by_id["phone_coquita_crochet"]["name"] == "REDMI-A5 C.CROCHET"
    assert c_by_id["phone_coquita_crochet"]["enabled"] is False
    for idx, n in enumerate(data, 1):
        assert n["default_order"] == idx


def test_tablet_multi_subnet_mac_lookup_and_health_check():
    node = {
        "id": "tablet_sm_t550",
        "name": "Tablet Samsung SM-T550",
        "type": "adb_android",
        "ip_env_key": "S30_TABLET_SMT550_IP",
        "default_ip": "192.168.1.75",
        "fallback_ips": ["192.168.100.20", "192.168.100.11"],
        "mac": "38:d4:0b:76:dc:2c",
        "check_port": 5555,
    }
    # get_resolved_node incluye default_ip aunque .env apunte a otra subred
    resolved = rwe.get_resolved_node(node, {"S30_TABLET_SMT550_IP": "192.168.100.20"})
    assert "192.168.100.20" in resolved["candidate_ips"]
    assert "192.168.1.75" in resolved["candidate_ips"]
    assert "192.168.100.11" in resolved["candidate_ips"]

    neigh_out = (
        "192.168.1.220 dev eth0 lladdr 14:eb:b6:bf:43:69 REACHABLE\n"
        "192.168.1.75 dev eth0 lladdr 38:d4:0b:76:dc:2c REACHABLE\n"
    )
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["ip", "neigh"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=neigh_out, stderr="")
        if cmd[:2] == ["adb", "devices"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="List of devices attached\n192.168.1.75:5555\tdevice model:SM_T550\n",
                stderr="",
            )
        if "cat" in cmd and "/proc/uptime" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="285619.11 491499.00\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with patch.object(rwe.subprocess, "run", side_effect=fake_run), patch.object(
        rwe, "ping_host", return_value=(True, 4.2)
    ):
        ip_found = rwe._lookup_ip_by_mac("38:d4:0b:76:dc:2c")
        assert ip_found == "192.168.1.75"
        health = rwe.check_node_health(node, {"S30_TABLET_SMT550_IP": "192.168.100.20"})
        assert health["status"] == "ONLINE"
        assert health["ip"] == "192.168.1.75"
        assert health["uptime"] == "3d 07h"
        assert health["latency_ms"] == 4.2
        assert not any("disconnect" in c for c in calls)


def test_tab_reboot_save_and_restore_default_order(monkeypatch, tmp_path: Path):
    _app = QApplication.instance() or QApplication([])
    cfg_file = tmp_path / "restart_nodes_config.json"
    initial = [
        {"id": "a", "name": "Nodo A", "type": "localhost", "order": 1, "default_order": 1, "enabled": True, "default_ip": "127.0.0.1"},
        {"id": "b", "name": "Nodo B", "type": "localhost", "order": 2, "default_order": 2, "enabled": True, "default_ip": "127.0.0.1"},
        {"id": "c", "name": "Nodo C", "type": "localhost", "order": 3, "default_order": 3, "enabled": True, "default_ip": "127.0.0.1"},
    ]
    cfg_file.write_text(json.dumps(initial), encoding="utf-8")
    monkeypatch.setattr(tab_reboot, "CONFIG_FILE", str(cfg_file))
    monkeypatch.setattr(tab_reboot.TabReboot, "start_periodic_health_check", lambda self: None)

    tab = tab_reboot.TabReboot()
    try:
        assert [n["id"] for n in tab.nodes] == ["a", "b", "c"]
        assert hasattr(tab, "btn_restore_default_order")
        assert hasattr(tab, "btn_save_default_order")

        # Reordenar manualmente y restaurar orden predeterminado
        tab.handle_order_change("c", "up")
        tab.handle_order_change("c", "up")
        assert [n["id"] for n in tab.nodes] == ["c", "a", "b"]
        tab.restore_default_order()
        assert [n["id"] for n in tab.nodes] == ["a", "b", "c"]

        # Guardar un nuevo orden como predeterminado
        tab.handle_order_change("b", "up")
        tab.save_current_as_default_order()
        saved = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert [n["id"] for n in saved] == ["b", "a", "c"]
        assert [n["default_order"] for n in saved] == [1, 2, 3]
    finally:
        tab.cleanup()
        tab.close()
        tab.deleteLater()


def test_rclone_quota_parse_thresholds_and_ttl_cache(monkeypatch):
    tab_rclone.clear_quota_cache()
    q_ok = tab_rclone.parse_rclone_about('{"total": 1000, "used": 200, "free": 800}')
    assert q_ok["pct"] == 20.0
    assert q_ok["level"] == "ok"

    q_warn = tab_rclone.parse_rclone_about('{"total": 1000, "used": 850, "free": 150}')
    assert q_warn["pct"] == 85.0
    assert q_warn["level"] == "warn"

    q_crit = tab_rclone.parse_rclone_about('{"total": 1000, "used": 980, "free": 20}')
    assert q_crit["pct"] == 98.0
    assert q_crit["level"] == "crit"

    assert tab_rclone.parse_rclone_about("not-json") is None

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(
            cmd, 0, stdout='{"total": 1000, "used": 500, "free": 500}', stderr=""
        )

    monkeypatch.setattr(tab_rclone, "resolve_rclone_bin", lambda: "rclone")
    monkeypatch.setattr(tab_rclone.subprocess, "run", fake_run)

    r1 = tab_rclone.get_remote_quota("gdrive_test")
    r2 = tab_rclone.get_remote_quota("gdrive_test")
    assert r1["pct"] == 50.0
    assert r2["pct"] == 50.0
    assert len(calls) == 1  # caché TTL evitó segunda llamada

    # force=True refresca
    tab_rclone.get_remote_quota("gdrive_test", force=True)
    assert len(calls) == 2

    # Nombre inválido degrada a N/D sin ejecutar subproceso
    bad = tab_rclone.get_remote_quota("../escape")
    assert bad["available"] is False
    assert bad["label"] == "N/D"
    assert len(calls) == 2


def test_tab_rclone_activity_and_cleanup_confirmation(monkeypatch, tmp_path: Path):
    _app = QApplication.instance() or QApplication([])
    conf = tmp_path / "rclone.conf"
    conf.write_text("[gdrive_iot]\ntype = drive\ntoken = {\"access_token\":\"sec\"}\n", encoding="utf-8")
    ssot_file = tmp_path / "cloud_mounts_ssot.json"
    ssot_data = {
        "schema_version": 1,
        "base_dir": str(tmp_path / "CLOUD"),
        "vfs_defaults": {},
        "mounts": [
            {"alias": "IoT", "account": "iot@example.com", "remote": "gdrive_iot", "provider": "drive", "primary": True, "autostart": False},
        ],
    }
    ssot_file.write_text(json.dumps(ssot_data), encoding="utf-8")
    monkeypatch.setattr(tab_rclone, "RCLONE_CONF_PATH", conf)
    monkeypatch.setattr(tab_rclone, "SSOT_PATH", ssot_file)
    monkeypatch.setattr(tab_rclone, "list_rclone_remotes", lambda: {"gdrive_iot"})
    monkeypatch.setattr(tab_rclone, "get_mounted_paths", lambda: set())
    monkeypatch.setattr(tab_rclone.TabRclone, "refresh_remotes", lambda self: None)

    tab = tab_rclone.TabRclone()
    try:
        quotas = {"IoT": tab_rclone.parse_rclone_about('{"total": 1000, "used": 960, "free": 40}')}
        tab._on_worker_done(ssot_data, ["gdrive_iot"], [], quotas, "ok")
        assert tab.tbl.columnCount() == 8
        assert "Inactivo" in tab.tbl.item(0, 7).text()

        # Confirmación negativa bloquea cleanup
        tab.tbl.selectRow(0)
        started = []
        monkeypatch.setattr(tab, "_start_worker", lambda *a, **kw: started.append((a, kw)))
        monkeypatch.setattr(
            tab_rclone.QMessageBox,
            "question",
            lambda *a, **kw: tab_rclone.QMessageBox.StandardButton.No,
        )
        tab._run_selected_op("cleanup")
        assert started == []

        # Confirmación positiva sí dispara cleanup
        monkeypatch.setattr(
            tab_rclone.QMessageBox,
            "question",
            lambda *a, **kw: tab_rclone.QMessageBox.StandardButton.Yes,
        )
        tab._run_selected_op("cleanup")
        assert len(started) == 1
        assert started[0][0][0] == "cleanup"
    finally:
        tab.shutdown()
        tab.close()
        tab.deleteLater()


def test_tab_rclone_periodic_refresh_timer_and_manual_force(monkeypatch, tmp_path: Path):
    _app = QApplication.instance() or QApplication([])
    conf = tmp_path / "rclone.conf"
    conf.write_text("", encoding="utf-8")
    ssot_file = tmp_path / "cloud_mounts_ssot.json"
    ssot_file.write_text(json.dumps({"schema_version": 1, "base_dir": str(tmp_path / "CLOUD"), "vfs_defaults": {}, "mounts": []}), encoding="utf-8")
    monkeypatch.setattr(tab_rclone, "RCLONE_CONF_PATH", conf)
    monkeypatch.setattr(tab_rclone, "SSOT_PATH", ssot_file)
    monkeypatch.setattr(tab_rclone, "list_rclone_remotes", lambda: set())
    monkeypatch.setattr(tab_rclone, "get_mounted_paths", lambda: set())

    calls = []
    monkeypatch.setattr(tab_rclone.TabRclone, "_start_worker", lambda self, action, **kw: calls.append((action, kw)))

    tab = tab_rclone.TabRclone()
    try:
        assert tab.refresh_timer.isActive() is True
        assert tab.refresh_timer.interval() == tab_rclone.AUTO_REFRESH_INTERVAL_MS == 60_000
        calls.clear()
        tab.refresh_remotes(force_quota=True)
        assert calls == [("refresh", {"force_quota": True})]
        tab.shutdown()
        assert tab.refresh_timer.isActive() is False
    finally:
        tab.shutdown()
        tab.close()
        tab.deleteLater()
