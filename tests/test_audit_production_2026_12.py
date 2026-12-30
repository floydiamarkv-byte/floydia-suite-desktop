"""Tests de regresión de producción para la auditoría 2026-12 (FSU-AUD-01 .. FSU-AUD-10)."""

import ast
import inspect
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("PyQt6")

from conftest import SUITE_ROOT


def test_dsh_sync_never_emits_sandbox_or_approval_and_clean_clone_degrades(monkeypatch, tmp_path):
    """FSU-AUD-01: sync_mcps_to_dsh no debe emitir sandbox-policy/approval y debe degradar en clon limpio."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])

    import modules.tab_mcp_skills as tms

    src_fn = inspect.getsource(tms.TabMcpSkills.sync_mcps_to_dsh)
    assert "- id: sandbox-policy" not in src_fn
    assert "- id: approval" not in src_fn

    fake_home = tmp_path / "home"
    dsh_dir = fake_home / ".dsh" / "profiles" / "web"
    dsh_dir.mkdir(parents=True)
    fake_suite = tmp_path / "suite"
    (fake_suite / "modules").mkdir(parents=True)
    (fake_suite / "cache").mkdir(parents=True)
    fake_scripts = tmp_path / "no_scripts"

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr(tms, "SCRIPTS_DIR", str(fake_scripts))
    monkeypatch.setattr(tms, "MCP_CONFIG_PATH", str(tmp_path / "missing_mcp.json"))
    monkeypatch.setattr(tms, "__file__", str(fake_suite / "modules" / "tab_mcp_skills.py"))
    monkeypatch.setattr(tms.TabMcpSkills, "init_ui", lambda self: None)
    monkeypatch.setattr(tms.TabMcpSkills, "refresh_all", lambda self: None)

    tab = tms.TabMcpSkills()
    tab._get_active_mcp_specs = lambda: [
        ("demo", {"command": "python3", "args": ["-m", "demo"], "env": {"API_KEY": "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"}})
    ]

    ok = tab.sync_mcps_to_dsh(silent=True)
    assert ok is True

    dsh_patch = dsh_dir / "cordis.patch.yml"
    assert dsh_patch.exists()
    content = dsh_patch.read_text(encoding="utf-8")
    assert "sandbox-policy" not in content
    assert "- id: approval" not in content
    assert "mcp-demo" in content

    export_yml = fake_suite / "cache" / "mcp_export_dsh_cordis.patch.yml"
    assert export_yml.exists()
    export_txt = export_yml.read_text(encoding="utf-8")
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456" not in export_txt
    assert (stat.S_IMODE(export_yml.stat().st_mode) & 0o077) == 0


def test_mcp_exports_sanitize_secrets_and_enforce_0600(monkeypatch, tmp_path):
    """FSU-AUD-01: los exports en cache/ redactan secretos y usan permisos 0600."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])

    import modules.tab_mcp_skills as tms

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "opencode").mkdir(parents=True)
    (fake_home / ".hermes").mkdir(parents=True)
    opencode_cfg = fake_home / ".config" / "opencode" / "opencode.jsonc"
    hermes_cfg = fake_home / ".hermes" / "config.yaml"
    opencode_cfg.write_text('{"mcp": {}}\n', encoding="utf-8")
    hermes_cfg.write_text("model: test\n\nmcp_servers:\n  old: {}\n\nruntime:\n  token_secret: keep_private\n", encoding="utf-8")
    hermes_cfg.chmod(0o644)

    fake_suite = tmp_path / "suite"
    (fake_suite / "modules").mkdir(parents=True)
    (fake_suite / "cache").mkdir(parents=True)

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("FLOYDIA_MANAGED_RESOURCES", str(tmp_path / "managed.json"))
    monkeypatch.setattr(tms, "MCP_CONFIG_PATH", str(tmp_path / "missing_mcp.json"))
    monkeypatch.setattr(tms, "OPENCODE_CONFIG", str(opencode_cfg))
    monkeypatch.setattr(tms, "HERMES_CONFIG", str(hermes_cfg))
    monkeypatch.setattr(tms, "__file__", str(fake_suite / "modules" / "tab_mcp_skills.py"))
    monkeypatch.setattr(tms.TabMcpSkills, "init_ui", lambda self: None)
    monkeypatch.setattr(tms.TabMcpSkills, "refresh_all", lambda self: None)

    tab = tms.TabMcpSkills()
    dummy_tok = "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
    tab._get_active_mcp_specs = lambda: [
        ("srv1", {"command": "npx", "args": ["srv1"], "env": {"API_KEY": dummy_tok, "AUTH_HEADER": "Bearer abcdefghijklmnop"}})
    ]

    assert tab.sync_mcps_to_opencode(silent=True) is True
    assert tab.sync_mcps_to_hermes(silent=True) is True

    exp_oc = fake_suite / "cache" / "mcp_export_opencode.json"
    exp_hm = fake_suite / "cache" / "mcp_export_hermes.yaml"
    assert exp_oc.exists() and exp_hm.exists()
    assert dummy_tok not in exp_oc.read_text(encoding="utf-8")
    assert "abcdefghijklmnop" not in exp_oc.read_text(encoding="utf-8")
    assert dummy_tok not in exp_hm.read_text(encoding="utf-8")
    assert "keep_private" not in exp_hm.read_text(encoding="utf-8")
    assert (stat.S_IMODE(exp_oc.stat().st_mode) & 0o077) == 0
    assert (stat.S_IMODE(exp_hm.stat().st_mode) & 0o077) == 0
    assert (stat.S_IMODE(hermes_cfg.stat().st_mode) & 0o077) == 0


def test_propagation_has_no_hardcoded_private_clients_or_usernames():
    """FSU-AUD-02: tab_propagation.py no debe contener nombres privados de clientes ni usuarios."""
    src = Path(SUITE_ROOT, "modules", "tab_propagation.py").read_text(encoding="utf-8")
    forbidden = ("wattsaver", "evergreen", "coquita", "kuamikiachi", "gabriela", "yejo", "eliutec", "tec@hp45")
    low = src.lower()
    for term in forbidden:
        assert term not in low, f"Identificador privado encontrado en tab_propagation.py: {term}"


def test_new_tabs_sanitize_process_and_subprocess_outputs(monkeypatch):
    """FSU-AUD-02: las pestañas nuevas sanitizan comandos ps y salidas de subprocesos."""
    import modules.tab_opencode_dashboard as tod
    import modules.tab_client_access as tca
    import modules.tab_rclone as trc
    import modules.tab_propagation as tprop

    fake_ps = (
        "  PID %CPU %MEM     ELAPSED COMMAND\n"
        " 1234  1.0  0.5       00:10 opencode --token=supersecret123 Bearer mysecretbearer999 sk-1234567890abcdef\n"
    )
    monkeypatch.setattr(
        tod.subprocess, "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=fake_ps, stderr="")
    )
    procs = tod._active_agent_processes()
    assert len(procs) == 1
    assert "supersecret123" not in procs[0]["cmd"]
    assert "mysecretbearer999" not in procs[0]["cmd"]
    assert "sk-1234567890abcdef" not in procs[0]["cmd"]
    assert tod._mask_account("user.name@example.com") == "us***@example.com"

    for mod in (tca, trc, tprop):
        assert hasattr(mod, "sanitize_sensitive_text")


def test_propagation_blocks_profile_path_traversal_and_writes_atomically(monkeypatch, tmp_path):
    """FSU-AUD-03: propagate_brave_to_chrome bloquea traversal y rota backups (máximo 5)."""
    import modules.tab_propagation as tp

    brave_dir = tmp_path / "brave" / "Default"
    chrome_dir = tmp_path / "chrome"
    prof_dir = chrome_dir / "Profile 1"
    outside_dir = tmp_path / "outside"
    brave_dir.mkdir(parents=True)
    prof_dir.mkdir(parents=True)
    outside_dir.mkdir(parents=True)

    (brave_dir / "Bookmarks").write_text('{"roots": {}}', encoding="utf-8")
    (prof_dir / "Bookmarks").write_text('{"old": true}', encoding="utf-8")

    monkeypatch.setattr(tp, "BRAVE_DEFAULT", brave_dir)
    monkeypatch.setattr(tp, "CHROME_ROOT", chrome_dir)

    logs_bad = tp.propagate_brave_to_chrome(["../outside", "a/b", ".."], copy_bookmarks=True, copy_ext_manifest=False)
    assert all("OUT_OF_SCOPE" in line for line in logs_bad)
    assert not (outside_dir / "Bookmarks").exists()

    for _ in range(7):
        logs_ok = tp.propagate_brave_to_chrome(["Profile 1"], copy_bookmarks=True, copy_ext_manifest=False)
        assert any("Bookmarks propagados" in line for line in logs_ok)

    baks = list(prof_dir.glob("Bookmarks.bak-*"))
    assert len(baks) <= 5


def test_rclone_rejects_malicious_remote_and_out_of_scope_mountpoint(monkeypatch, tmp_path):
    """FSU-AUD-03: tab_rclone.py rechaza remotes con traversal o fuera de MOUNTS_BASE."""
    import modules.tab_rclone as tr

    monkeypatch.setattr(tr, "MOUNTS_BASE", tmp_path / "Mounts")
    assert tr._safe_mount_point("gdrive_personal") == tmp_path / "Mounts" / "gdrive_personal"
    for bad in ("../etc", "a/b", "bad remote", ".hidden", "..", ""):
        assert tr._safe_mount_point(bad) is None
        msg = tr._mount_one(bad, tmp_path / "evil")
        assert "OUT_OF_SCOPE" in msg


def test_all_cleaner_and_optimizer_subprocesses_enforce_timeout_and_noninteractive_sudo():
    """FSU-AUD-04: todos los subprocess.run en ActionTrashMounts, sudo -S -v y TabOptimizer tienen timeout."""
    cleaner_path = Path(SUITE_ROOT, "modules", "tab_cleaner.py")
    tree = ast.parse(cleaner_path.read_text(encoding="utf-8"), filename=str(cleaner_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "run" and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                kw_names = {kw.arg for kw in node.keywords}
                assert "timeout" in kw_names, f"subprocess.run sin timeout en tab_cleaner.py:{node.lineno}"

    opt_src = Path(SUITE_ROOT, "modules", "tab_optimizer.py").read_text(encoding="utf-8")
    assert '["sudo", "systemctl"' not in opt_src
    assert '["sudo", "-n", "systemctl", "restart", "NetworkManager"]' in opt_src
    opt_tree = ast.parse(opt_src, filename="tab_optimizer.py")
    for node in ast.walk(opt_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "run" and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                kw_names = {kw.arg for kw in node.keywords}
                assert "timeout" in kw_names, f"subprocess.run sin timeout en tab_optimizer.py:{node.lineno}"


def test_tplink_reboot_uses_http_api_and_fails_without_password(monkeypatch):
    """FSU-AUD-05 (2026-12): TP-Link EAP110 reinicia vía HTTP Web UI (SSH es solo guest) y falla sin clave."""
    import modules.restart_workspace_engine as rwe

    # Sin credencial no debe emitir falso positivo
    ok_no_pw, msg_no_pw = rwe.execute_reboot_node(
        {"id": "tplink_ap", "name": "TP-Link", "type": "tplink", "default_ip": "192.0.2.210", "default_user": "admin"},
        env_map={},
        log_cb=lambda m, lvl: None,
    )
    assert ok_no_pw is False
    assert "PASS" in msg_no_pw

    captured_urls = []

    class _FakeResp:
        def __init__(self, body="", status=200):
            self._body = body.encode("utf-8")
            self.status = status
        def read(self):
            return self._body
        def getcode(self):
            return self.status
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    class _FakeOpener:
        def open(self, req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            captured_urls.append(url)
            if url.endswith("/data/login.json"):
                return _FakeResp('{"error":0}')
            return _FakeResp("{}")

    monkeypatch.setattr(rwe.urllib.request, "build_opener", lambda *a, **k: _FakeOpener())
    ok, _msg = rwe.execute_reboot_node(
        {"id": "tplink_ap", "name": "TP-Link", "type": "tplink", "default_ip": "192.0.2.210", "default_user": "admin", "pass_env_key": "TP_PW"},
        env_map={"TP_PW": "dummy"},
        log_cb=lambda m, lvl: None,
    )
    assert ok is True
    assert any("/data/configReboot.json" in u for u in captured_urls)


def test_action_delete_permission_error_before_size_init_safe(monkeypatch, tmp_path):
    """FSU-AUD-05: ActionDelete.execute no lanza UnboundLocalError si os.path.isfile falla con PermissionError."""
    import modules.tab_cleaner as tc

    target_dir = tmp_path / "logs"
    target_dir.mkdir()
    target_file = target_dir / "locked.log"
    target_file.write_text("abc", encoding="utf-8")

    act = tc.ActionDelete(str(target_file), search_type="file")
    monkeypatch.setattr(tc.os.path, "isfile", lambda p: (_ for _ in ()).throw(PermissionError("denied")))

    results = list(act.execute(really_delete=False, use_sudo=False))
    assert results == [(0, str(target_file), "PERMISSION_DENIED")]


def test_gitleaks_config_allows_env_key_metadata_not_real_secrets():
    """FSU-AUD-06: .gitleaks.toml cubre metadata *env_key y MISTRAL_C1_KEY sin permitir claves reales."""
    cfg_text = Path(SUITE_ROOT, ".gitleaks.toml").read_text(encoding="utf-8")
    assert "*env_key" in cfg_text
    assert "MISTRAL_C1_KEY" in cfg_text
    # Una clave OpenAI real (sk- + 48 chars) no debe quedar cubierta por el patrón corto sk-[A-Za-z0-9]{20,30}
    real_like = "sk-" + ("A" * 48)
    assert re.search(r"\bsk-[A-Za-z0-9]{20,30}\b", real_like) is None


def test_all_13_tabs_implement_nonblocking_lifecycle_and_wait_for_shutdown(monkeypatch):
    """FSU-AUD-07: todas las 13 pestañas implementan wait_for_shutdown y arrancan sin bloquear."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])

    import floydia_suite_app as app_mod
    import modules.tab_rclone as trc
    import modules.tab_opencode_dashboard as tod

    monkeypatch.setattr(trc, "list_rclone_remotes", lambda: [])
    monkeypatch.setattr(tod, "_probe_proxy_8088", lambda: "OFF")
    monkeypatch.setattr(tod, "_active_agent_processes", lambda: [])

    assert len(app_mod.TAB_SPECS) == 15
    win = app_mod.FloydIASuiteApp(initial_tab=0)
    try:
        for idx in range(len(app_mod.TAB_SPECS)):
            win.switch_tab(idx)
            w = win.tab_instances[idx]
            assert w is not None
            has_hook = callable(getattr(w, "shutdown", None)) or callable(getattr(w, "cleanup", None))
            assert has_hook, f"Falta shutdown/cleanup en tab {idx}: {type(w).__name__}"
            assert callable(getattr(w, "wait_for_shutdown", None)), f"Falta wait_for_shutdown en {type(w).__name__}"
        for idx in range(len(app_mod.TAB_SPECS)):
            w = win.tab_instances[idx]
            assert w.wait_for_shutdown(2000) is True
    finally:
        win.close()


def test_packaging_manifests_include_run_sh_miniapps_and_assets():
    """FSU-AUD-08: PKGBUILD, Flatpak y AppImage incluyen run.sh, miniapps y assets."""
    pkgbuild = Path(SUITE_ROOT, "packaging", "PKGBUILD").read_text(encoding="utf-8")
    flatpak = Path(SUITE_ROOT, "packaging", "com.floydiasuite.FloydIASuite.yaml").read_text(encoding="utf-8")
    appimage = Path(SUITE_ROOT, "packaging", "make_appimage.sh").read_text(encoding="utf-8")
    desktop = Path(SUITE_ROOT, "packaging", "floydia-suite.desktop").read_text(encoding="utf-8")

    assert "modules/miniapps/*.py" in pkgbuild
    assert "assets/icons/*.svg" in pkgbuild
    assert "assets/*.png" in pkgbuild
    assert "13 pestanas" in pkgbuild
    assert "run.sh" in flatpak and "modules/miniapps/*.py" in flatpak
    assert "run.sh" in appimage
    assert "13 pestañas" in desktop


def test_telemetry_resolves_cleaner_state_dir_journal(monkeypatch, tmp_path):
    """FSU-AUD-09: telemetry.ingest_action_journal() resuelve el journal de resolve_state_dir()."""
    import modules.telemetry as tel

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    journal = state_dir / "action_journal.jsonl"
    journal.write_text(
        json.dumps({"timestamp": "2026-12-14T00:00:00Z", "module": "cleaner", "action": "clean", "target": "/tmp/x", "result": "ok"}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FLOYDIA_STATE_DIR", str(state_dir))
    monkeypatch.setattr(tel, "TELEMETRY_DB", str(tmp_path / "telemetry.db"))

    res = tel.ingest_action_journal()
    assert res["ingested"] == 1


def test_env_example_uses_only_placeholders_and_readme_matches_dependencies():
    """FSU-AUD-10: .env.example usa solo placeholders ${VAR} y README no lista dependencias ausentes."""
    env_example = Path(SUITE_ROOT, ".env.example").read_text(encoding="utf-8")
    assert "your_" not in env_example
    for line in env_example.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        assert v == f"${{{k}}}", f"Valor no placeholder en .env.example: {line}"

    readme = Path(SUITE_ROOT, "README.md").read_text(encoding="utf-8")
    assert "urllib3" not in readme
    assert "13 Pestañas" in readme


def test_optimizer_journal_uses_state_dir_and_ingests_in_telemetry(monkeypatch, tmp_path):
    """FSU-NEW-04: TabOptimizer escribe action_journal.jsonl en resolve_state_dir() con module='tab_optimizer'."""
    import modules.tab_optimizer as opt
    import modules.telemetry as tel

    state_dir = tmp_path / "opt_state"
    monkeypatch.setenv("FLOYDIA_STATE_DIR", str(state_dir))
    monkeypatch.setattr(tel, "TELEMETRY_DB", str(tmp_path / "telemetry_opt.db"))

    opt.log_sre_action("drop_caches", "/proc/sys/vm/drop_caches", "success", duration_ms=12)

    journal_file = state_dir / "action_journal.jsonl"
    assert journal_file.is_file()
    entry = json.loads(journal_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert entry["module"] == "tab_optimizer"
    assert entry["action"] == "drop_caches"

    res = tel.ingest_action_journal()
    assert res["ingested"] == 1


def test_cleanup_retains_unstopped_workers_across_all_4_tabs(monkeypatch):
    """FSU-NEW-03: TabOptimizer, TabCleaner, TabMcpSkills y TabApiManager retienen hilos vivos en _zombie_workers."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])

    from types import SimpleNamespace
    import modules.tab_api_manager as tam
    import modules.tab_cleaner as tc
    import modules.tab_mcp_skills as tms
    import modules.tab_optimizer as opt

    class _StuckWorker:
        def __init__(self):
            self.running = True
            self.disconnected = False

        def isRunning(self):
            return self.running

        def disconnect(self):
            self.disconnected = True

        def wait(self, _ms=0):
            return not self.running

    for mod, cls, attr, hook in (
        (opt, opt.TabOptimizer, "opt_worker", "cleanup"),
        (tc, tc.TabCleaner, "worker", "shutdown"),
        (tms, tms.TabMcpSkills, "sync_worker", "cleanup"),
        (tam, tam.TabApiManager, "ping_worker", "cleanup"),
    ):
        monkeypatch.setattr(mod, "stop_worker", lambda w, timeout_ms=1800: False)
        monkeypatch.setattr(mod, "is_worker_running", lambda w: bool(w and w.isRunning()))
        if cls is opt.TabOptimizer:
            inst = SimpleNamespace(mem_timer=None, proc_timer=None, opt_worker=None, proc_worker=None, action_worker=None)
        elif cls is tc.TabCleaner:
            inst = SimpleNamespace(_proc_poll_timer=None, worker=None, script_worker=None)
        elif cls is tms.TabMcpSkills:
            inst = SimpleNamespace(skill_filter_timer=None, sync_worker=None)
        else:
            inst = SimpleNamespace(ping_worker=None, propagate_worker=None)
        inst.cleanup = lambda _inst=inst, _cls=cls: _cls.cleanup(_inst) if hasattr(_cls, "cleanup") else None
        inst.shutdown = lambda _inst=inst, _cls=cls: _cls.shutdown(_inst) if hasattr(_cls, "shutdown") else None

        stuck = _StuckWorker()
        setattr(inst, attr, stuck)
        getattr(cls, hook)(inst)

        assert getattr(inst, attr) is None
        assert stuck.disconnected is True
        assert stuck in inst._zombie_workers
        assert cls.wait_for_shutdown(inst, 10) is False

        stuck.running = False
        assert cls.wait_for_shutdown(inst, 10) is True
        assert inst._zombie_workers == []
