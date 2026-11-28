"""Tests de hardening 2026-11-14: cierre de workers, secretos, CAS, PRAGMAs y deps."""
import importlib
import importlib.util
import sys
import types
from pathlib import Path

import pytest


def test_managed_registry_cas_conflict(tmp_path, monkeypatch):
    import modules.state_store as ss

    reg_file = tmp_path / "managed-resources.json"
    monkeypatch.setattr(ss, "MANAGED_RESOURCES_FILE", str(reg_file))

    ss.save_managed_registry({"version": 1, "resources": {}})
    rev1 = ss.load_managed_registry()["_rev"]
    assert rev1 == 1

    with pytest.raises(ss.StaleStateError):
        ss.save_managed_registry({"version": 1, "_rev": 0, "resources": {}})

    with pytest.raises(ss.StaleStateError):
        ss.save_managed_registry({"version": 1, "resources": {}}, expected_rev=0)

    ss.save_managed_registry({"version": 1, "resources": {}}, expected_rev=rev1)
    assert ss.load_managed_registry()["_rev"] == rev1 + 1


def test_sanitize_blanks_key_without_env_key():
    from modules import tab_api_manager as m

    sanitized = m.sanitize_api_for_disk({"id": "custom", "api_key": "sk-secreto"})
    assert sanitized["api_key"] == ""


def test_secrets_sidecar_roundtrip(tmp_path, monkeypatch):
    from modules import tab_api_manager as m

    monkeypatch.setattr(m, "SECRETS_FILE", str(tmp_path / "api_secrets.json"))
    m._save_api_secrets([{"id": "a", "api_key": "k1"}, {"id": "b"}])
    assert m._load_api_secrets() == {"a": "k1", "b": ""}


def test_telemetry_pragmas(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOYDIA_TELEMETRY_DB", str(tmp_path / "telemetry.db"))
    import modules.telemetry as telemetry

    telemetry = importlib.reload(telemetry)
    with telemetry._connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5000


def test_requirements_without_unused_urllib3(suite_root):
    req = (Path(suite_root) / "requirements.txt").read_text(encoding="utf-8")
    assert "urllib3" not in req


def test_radar_cleanup_retains_running_worker(monkeypatch):
    from modules import tab_radar as tr

    class DummyWorker:
        pass

    worker = DummyWorker()
    monkeypatch.setattr(tr, "stop_worker", lambda w, timeout_ms=0: False)
    monkeypatch.setattr(tr, "is_worker_running", lambda w: w is worker)

    tab = types.SimpleNamespace(
        probe_worker=worker,
        advisor_worker=None,
        discovery_worker=None,
        parity_worker=None,
        sync_worker=None,
    )

    tr.TabRadar.cleanup(tab)
    assert tab.probe_worker is worker
    assert tr.TabRadar.wait_for_shutdown(tab) is False


def test_reboot_cleanup_retains_running_worker(monkeypatch):
    from modules import tab_reboot as trb

    class DummyWorker:
        pass

    worker = DummyWorker()
    monkeypatch.setattr(trb, "stop_worker", lambda w, timeout_ms=0: False)
    monkeypatch.setattr(trb, "is_worker_running", lambda w: w is worker)

    tab = types.SimpleNamespace(worker=worker, timer=None)

    trb.TabReboot.cleanup(tab)
    assert worker in tab._zombie_workers
    assert trb.TabReboot.wait_for_shutdown(tab) is False


def test_engine_cancelled_precheck(suite_root):
    engine_path = Path(suite_root) / "modules" / "restart_workspace_engine.py"
    spec = importlib.util.spec_from_file_location("restart_workspace_engine_test", engine_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    ok, detail = module.execute_reboot_node({}, {}, is_cancelled=lambda: True)
    assert ok is False
    assert "Cancelado" in detail


def test_cleanup_stops_sync_worker(monkeypatch):
    from modules import tab_radar as tr

    class DummyWorker:
        def disconnect(self):
            pass

    worker = DummyWorker()
    calls = []
    monkeypatch.setattr(tr, "stop_worker", lambda w, timeout_ms=0: calls.append(w) or True)
    monkeypatch.setattr(tr, "is_worker_running", lambda w: False)

    tab = types.SimpleNamespace(
        probe_worker=None,
        advisor_worker=None,
        discovery_worker=None,
        parity_worker=None,
        sync_worker=worker,
    )
    tr.TabRadar.cleanup(tab)
    assert worker in calls
    assert tab.sync_worker is None


def test_sanitize_stderr_before_truncation():
    from modules.state_store import sanitize_sensitive_text

    key = "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
    raw = ("A" * 50) + "Bearer " + key
    safe = sanitize_sensitive_text(raw)[:60]
    assert key not in safe
    assert "sk-proj" not in safe


def test_execute_reboot_node_return_type_consistency(suite_root):
    engine_path = Path(suite_root) / "modules" / "restart_workspace_engine.py"
    spec = importlib.util.spec_from_file_location("restart_workspace_engine_types", engine_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    result = module.execute_reboot_node({}, {}, is_cancelled=lambda: True)
    assert isinstance(result, tuple) and len(result) == 2
    assert result[0] is False


def test_save_managed_registry_io_failure_rollback(tmp_path, monkeypatch):
    import modules.state_store as ss

    reg_file = tmp_path / "managed-resources.json"
    monkeypatch.setattr(ss, "MANAGED_RESOURCES_FILE", str(reg_file))
    registry = {"version": 1, "_rev": 0, "resources": {}}

    def boom(*args, **kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(ss, "atomic_write_json", boom)
    with pytest.raises(OSError):
        ss.save_managed_registry(registry)
    assert registry["_rev"] == 0


def test_api_secrets_file_permissions(tmp_path, monkeypatch):
    import stat
    from modules import tab_api_manager as m

    secret_file = tmp_path / "api_secrets.json"
    monkeypatch.setattr(m, "SECRETS_FILE", str(secret_file))
    m._save_api_secrets([{"id": "a", "api_key": "k1"}])
    mode = stat.S_IMODE(secret_file.stat().st_mode)
    assert mode == 0o600


def test_reboot_keeps_multiple_zombies(monkeypatch):
    from modules import tab_reboot as trb

    class DummyWorker:
        def disconnect(self):
            pass

    w1, w2 = DummyWorker(), DummyWorker()
    monkeypatch.setattr(trb, "stop_worker", lambda w, timeout_ms=0: False)
    monkeypatch.setattr(trb, "is_worker_running", lambda w: True)

    tab = types.SimpleNamespace(worker=w1, timer=None, _zombie_workers=[])
    trb.TabReboot.cleanup(tab)
    tab.worker = w2
    trb.TabReboot.cleanup(tab)

    assert w1 in tab._zombie_workers and w2 in tab._zombie_workers
    assert trb.TabReboot.wait_for_shutdown(tab) is False


def test_secrets_purged_when_key_removed(tmp_path, monkeypatch):
    from modules import tab_api_manager as m

    monkeypatch.setattr(m, "SECRETS_FILE", str(tmp_path / "api_secrets.json"))
    m._save_api_secrets([{"id": "a", "api_key": "k1"}])
    assert m._load_api_secrets().get("a") == "k1"

    m._save_api_secrets([{"id": "a", "api_key": ""}])
    assert not m._load_api_secrets().get("a")
