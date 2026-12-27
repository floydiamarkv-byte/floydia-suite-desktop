"""Tests de regresión para las actualizaciones 2026-12 de FloydIA Suite.

Cubre:
- Caché TTL de 60 s en modules/sudo_manager.py
- Nodo chromecast y orden de nodos en modules/tab_reboot.py
- Reboot HTTP POST de chromecast, fallback_ips/candidate_ips y parseo .env
  con comentarios inline en modules/restart_workspace_engine.py
"""
from __future__ import annotations

import json
import subprocess
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules import restart_workspace_engine as rwe
from modules import sudo_manager
from modules import tab_reboot


class _FakeHttpResponse:
    def __init__(self, status: int = 200):
        self.status = status

    def getcode(self) -> int:
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_sudo_manager_ttl_cache_and_invalidation(monkeypatch):
    sudo_manager.invalidate_sudo_cache()
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode=0)

    monkeypatch.setattr(sudo_manager.subprocess, "run", fake_run)
    monkeypatch.setattr(sudo_manager, "_sudoers_mtime", lambda: 1234.0)

    assert sudo_manager.is_sudo_nopasswd_active() is True
    assert sudo_manager.is_sudo_nopasswd_active() is True
    assert len(calls) == 1

    # force=True ignora la caché
    assert sudo_manager.is_sudo_nopasswd_active(force=True) is True
    assert len(calls) == 2

    # invalidate_sudo_cache() limpia la caché
    sudo_manager.invalidate_sudo_cache()
    assert sudo_manager.is_sudo_nopasswd_active() is True
    assert len(calls) == 3

    sudo_manager.invalidate_sudo_cache()


def test_nodes_config_includes_chromecast_and_tablet_fallbacks():
    by_id = {n["id"]: n for n in tab_reboot.DEFAULT_NODES}
    assert "chromecast" in by_id
    cc = by_id["chromecast"]
    assert cc["type"] == "chromecast"
    assert cc["ip_env_key"] == "CHROMECAST_IP"
    assert cc["check_port"] == 8008
    assert cc["order"] == 7
    assert cc["enabled"] is False
    assert by_id["hp15"]["order"] == 8
    assert "192.168.100.11" in by_id["tablet_sm_t550"]["fallback_ips"]


def test_get_resolved_node_builds_candidate_ips():
    node = {
        "id": "tablet",
        "ip_env_key": "TAB_IP",
        "default_ip": "192.0.2.10",
        "fallback_ips": ["192.0.2.20", "192.0.2.10", "192.0.2.30"],
    }
    resolved = rwe.get_resolved_node(node, {"TAB_IP": "192.0.2.10"})
    assert resolved["candidate_ips"] == ["192.0.2.10", "192.0.2.20", "192.0.2.30"]


def test_chromecast_reboot_dry_run():
    node = {
        "id": "chromecast",
        "name": "Chromecast (Google Cast)",
        "type": "chromecast",
        "ip_env_key": "CHROMECAST_IP",
        "default_ip": "192.0.2.50",
        "check_port": 8008,
        "timeout": 5,
    }
    with patch.object(rwe.time, "sleep", return_value=None):
        ok, msg = rwe.execute_reboot_node(node, {}, dry_run=True)
    assert ok is True
    assert "Simulación" in msg


def test_chromecast_reboot_http_200():
    node = {
        "id": "chromecast",
        "name": "Chromecast (Google Cast)",
        "type": "chromecast",
        "ip_env_key": "CHROMECAST_IP",
        "default_ip": "192.0.2.50",
        "check_port": 8008,
        "timeout": 5,
    }
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["method"] = req.get_method()
        captured["data"] = req.data
        captured["timeout"] = timeout
        return _FakeHttpResponse(200)

    with patch.object(rwe.urllib.request, "urlopen", side_effect=fake_urlopen):
        ok, msg = rwe.execute_reboot_node(node, {"CHROMECAST_IP": "192.0.2.55"}, dry_run=False)

    assert ok is True
    assert "192.0.2.55:8008" in msg
    assert captured["url"] == "http://192.0.2.55:8008/setup/reboot"
    assert captured["method"] == "POST"
    assert json.loads(captured["data"].decode("utf-8")) == {"params": "now"}
    assert captured["timeout"] == 5


def test_chromecast_reboot_url_error_returns_false():
    node = {
        "id": "chromecast",
        "name": "Chromecast (Google Cast)",
        "type": "chromecast",
        "ip_env_key": "CHROMECAST_IP",
        "default_ip": "192.0.2.50",
        "check_port": 8008,
        "timeout": 5,
    }
    with patch.object(
        rwe.urllib.request,
        "urlopen",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        ok, msg = rwe.execute_reboot_node(node, {}, dry_run=False)

    assert ok is False
    assert "connection refused" in msg


def test_load_env_safely_strips_inline_comments(tmp_path: Path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        'API_KEY="abc123"  # inline comment\n'
        "PLAIN_KEY=xyz789  # another comment\n"
        "# FULL_COMMENT=ignored\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(rwe, "ENV_PATH", str(env_file))
    parsed = rwe.load_env_safely()
    assert parsed["API_KEY"] == "abc123"
    assert parsed["PLAIN_KEY"] == "xyz789"
    assert "FULL_COMMENT" not in parsed
