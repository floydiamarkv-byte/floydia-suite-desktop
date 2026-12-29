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
