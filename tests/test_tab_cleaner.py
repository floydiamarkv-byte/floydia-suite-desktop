"""Tests de tab_cleaner.py: allowlist anti-symlink y skip de Service Worker."""
import hashlib
import json
import os
from pathlib import Path

import pytest

pytest.importorskip("PyQt6")
pytest.importorskip("psutil")

from modules import tab_cleaner as tc  # noqa: E402

BITWARDEN = "nngceckbapebfimnlniiiahkandclblb"


def test_allowlist_realpath_closes_symlink_bypass(tmp_path):
    secret_dir = tmp_path / "Extensions" / BITWARDEN
    secret_dir.mkdir(parents=True)
    link = tmp_path / "cache_evil"
    os.symlink(secret_dir, link)
    assert tc.is_path_strictly_protected(str(link)) is True


def test_service_worker_not_protected_in_clean_profile(tmp_path):
    p = str(tmp_path / "Service Worker" / "CacheStorage" / "abc")
    assert tc.is_path_strictly_protected(p) is False


def test_profile_has_protected_extension():
    import tempfile
    td = tempfile.mkdtemp()
    assert tc.profile_has_protected_extension(td) is False
    os.makedirs(os.path.join(td, "Extensions", BITWARDEN), exist_ok=True)
    assert tc.profile_has_protected_extension(td) is True

def test_cleaner_scope_contains_glob(tmp_path):
    from modules.tab_cleaner import path_within_scope

    root = tmp_path / "cache"
    root.mkdir()
    inside = root / "a.log"
    inside.write_text("x")
    outside = tmp_path / "outside.log"
    outside.write_text("x")

    assert path_within_scope(str(inside), str(root / "*.log"))
    assert not path_within_scope(str(outside), str(root / "*.log"))


def test_cleaner_skips_symlink_escaping_scope(tmp_path):
    from modules.tab_cleaner import ActionDelete

    root = tmp_path / "cache"
    root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("no tocar")
    (root / "link.txt").symlink_to(secret)

    action = ActionDelete(str(root), "walk.files")
    states = [s for _, _, s in action.execute(really_delete=True, use_sudo=False)]
    assert "PROTECTED" in states or "OUT_OF_SCOPE" in states
    assert secret.read_text() == "no tocar"


def _make_fake_profile(config_root, cache_root, folder_name, with_bitwarden=False):
    prof = config_root / folder_name
    prof.mkdir(parents=True, exist_ok=True)
    (cache_root / folder_name).mkdir(parents=True, exist_ok=True)

    # Historial
    for fname in ("History", "History-journal", "Visited Links", "Top Sites", "Shortcuts"):
        (prof / fname).write_text("history-data")

    # Datos críticos protegidos
    for fname in ("Cookies", "Login Data", "Web Data", "Preferences", "Bookmarks"):
        (prof / fname).write_text("protected-data")
    (prof / "Sessions").mkdir(exist_ok=True)
    (prof / "Sessions" / "Current Session").write_text("session-data")

    # Plugins
    ext_dir = prof / "Extensions" / (BITWARDEN if with_bitwarden else "abcdefghijklmnop")
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "manifest.json").write_text("{}")

    ext_settings = prof / "Local Extension Settings" / (BITWARDEN if with_bitwarden else "abcdefghijklmnop")
    ext_settings.mkdir(parents=True, exist_ok=True)
    (ext_settings / "000003.log").write_text("2fa-token")

    pepper = prof / "Pepper Data"
    pepper.mkdir(exist_ok=True)
    (pepper / "cache.bin").write_text("temp-plugin-cache")

    sw_script = prof / "Service Worker" / "ScriptCache"
    sw_script.mkdir(parents=True, exist_ok=True)
    (sw_script / "sw.js").write_text("sw-script")
    return prof


def test_chromium_category_has_history_and_plugin_cache_per_profile(tmp_path):
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    _make_fake_profile(cfg, cache, "Profile 1", with_bitwarden=False)

    cat = tc.build_chromium_cleaner_category(
        cat_id="google_chrome",
        browser_label="Google Chrome",
        browser_icon="🌐",
        config_base=str(cfg),
        cache_base=str(cache),
    )
    assert cat is not None
    by_id = {opt.opt_id: opt for opt in cat.options}

    for fn in ("Default", "Profile 1"):
        hist_opt = by_id[f"google_chrome__{fn}__history"]
        plug_opt = by_id[f"google_chrome__{fn}__plugin_cache"]
        assert hist_opt.default_checked is False
        assert hist_opt.is_warning is True
        assert plug_opt.default_checked is False
        assert plug_opt.is_warning is True

    # Default tiene Bitwarden -> no incluye ScriptCache en plugin_cache
    default_plug_paths = [a.path for a in by_id["google_chrome__Default__plugin_cache"].actions]
    assert not any("ScriptCache" in p for p in default_plug_paths)
    # Profile 1 no tiene Bitwarden -> sí incluye ScriptCache
    p1_plug_paths = [a.path for a in by_id["google_chrome__Profile 1__plugin_cache"].actions]
    assert any("ScriptCache" in p for p in p1_plug_paths)


def test_history_cleanup_preserves_logins_cookies_autofill_and_bitwarden(tmp_path):
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    p_default = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    p_other = _make_fake_profile(cfg, cache, "Profile 1", with_bitwarden=False)

    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))
    hist_default = next(o for o in cat.options if o.opt_id == "google_chrome__Default__history")

    for act in hist_default.actions:
        list(act.execute(really_delete=True, use_sudo=False))

    # Historial borrado solo en Default
    for fname in ("History", "History-journal", "Visited Links", "Top Sites", "Shortcuts"):
        assert not (p_default / fname).exists()
        assert (p_other / fname).exists()

    # Cookies, logins, autocompletado y Bitwarden intactos
    for fname in ("Cookies", "Login Data", "Web Data", "Preferences", "Bookmarks"):
        assert (p_default / fname).read_text() == "protected-data"
    assert (p_default / "Sessions" / "Current Session").read_text() == "session-data"
    assert (p_default / "Extensions" / BITWARDEN / "manifest.json").exists()
    assert (p_default / "Local Extension Settings" / BITWARDEN / "000003.log").read_text() == "2fa-token"


def test_plugin_cache_cleanup_never_deletes_bitwarden_or_extension_settings(tmp_path):
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    p_default = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)

    cat = tc.build_chromium_cleaner_category("brave_browser", "Brave Browser", "🦁", str(cfg), str(cache))
    plug_default = next(o for o in cat.options if o.opt_id == "brave_browser__Default__plugin_cache")

    for act in plug_default.actions:
        list(act.execute(really_delete=True, use_sudo=False))

    assert not (p_default / "Pepper Data" / "cache.bin").exists()
    assert (p_default / "Extensions" / BITWARDEN / "manifest.json").exists()
    assert (p_default / "Local Extension Settings" / BITWARDEN / "000003.log").read_text() == "2fa-token"
    assert (p_default / "Service Worker" / "ScriptCache" / "sw.js").exists()


def test_select_history_presets_checks_only_history_options(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    widget = tc.TabCleaner()
    widget.select_history_presets()

    selected_ids = {opt.opt_id for opt in widget.get_selected_options()}
    assert selected_ids == {"google_chrome__Default__history"}
    widget.close()
    assert app is not None


def test_google_logout_clears_tokens_cookies_sessions_preserving_bitwarden_and_autofill(tmp_path):
    import json
    import sqlite3

    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    p_default = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)

    # Extra Chrome 158+ session & history WAL artifacts
    (p_default / "History-wal").write_text("wal-data")
    (p_default / "History-shm").write_text("shm-data")
    (p_default / "Network").mkdir(exist_ok=True)
    (p_default / "Network" / "Cookies").write_text("net-cookies")
    (p_default / "Accounts").mkdir(exist_ok=True)
    (p_default / "Accounts" / "avatar.png").write_text("gaia")
    (p_default / "Login Data For Account").write_text("cloud-pw")
    (p_default / "Preferences").write_text(
        json.dumps({"account_info": [{"email": "user@gmail.com"}], "profile": {"name": "Test"}})
    )

    # Real SQLite Web Data with token_service + autofill
    wd = p_default / "Web Data"
    wd.unlink()
    conn = sqlite3.connect(str(wd))
    conn.execute("CREATE TABLE token_service (service TEXT, encrypted_token BLOB);")
    conn.execute("INSERT INTO token_service VALUES ('AccountId-123', X'deadbeef');")
    conn.execute("CREATE TABLE autofill (name TEXT, value TEXT);")
    conn.execute("INSERT INTO autofill VALUES ('city', 'Caracas');")
    conn.commit()
    conn.close()

    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))
    hist_opt = next(o for o in cat.options if o.opt_id == "google_chrome__Default__history")
    logout_opt = next(o for o in cat.options if o.opt_id == "google_chrome__Default__google_logout")

    for act in hist_opt.actions + logout_opt.actions:
        list(act.execute(really_delete=True, use_sudo=False))

    # History + WAL deleted
    assert not (p_default / "History").exists()
    assert not (p_default / "History-wal").exists()
    assert not (p_default / "History-shm").exists()

    # Cookies, Sessions, Accounts, Login Data For Account deleted
    assert not (p_default / "Cookies").exists()
    assert not (p_default / "Network" / "Cookies").exists()
    assert not (p_default / "Sessions" / "Current Session").exists()
    assert not (p_default / "Accounts" / "avatar.png").exists()
    assert not (p_default / "Login Data For Account").exists()

    # Preferences sanitized (account_info cleared, profile name kept)
    prefs = json.loads((p_default / "Preferences").read_text())
    assert prefs["account_info"] == []
    assert prefs["profile"]["name"] == "Test"

    # Web Data token_service emptied, autofill preserved
    conn = sqlite3.connect(str(wd))
    assert conn.execute("SELECT count(*) FROM token_service;").fetchone()[0] == 0
    assert conn.execute("SELECT value FROM autofill WHERE name='city';").fetchone()[0] == "Caracas"
    conn.close()

    # Bitwarden, Bookmarks, Login Data local & Extensions 100% intact
    assert (p_default / "Bookmarks").read_text() == "protected-data"
    assert (p_default / "Login Data").read_text() == "protected-data"
    assert (p_default / "Extensions" / BITWARDEN / "manifest.json").exists()
    assert (p_default / "Local Extension Settings" / BITWARDEN / "000003.log").read_text() == "2fa-token"


def test_matrix_ui_syncs_with_logout_presets_and_header_toggle(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    _make_fake_profile(cfg, cache, "Profile 1", with_bitwarden=False)
    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    widget = tc.TabCleaner()
    assert widget.browser_table.rowCount() == 2

    widget.select_logout_presets()
    selected_ids = {opt.opt_id for opt in widget.get_selected_options()}
    assert selected_ids == {
        "google_chrome__Default__history",
        "google_chrome__Default__google_logout",
        "google_chrome__Profile 1__history",
        "google_chrome__Profile 1__google_logout",
    }
    # Column 3 (Logout Google) must be checked in matrix
    assert widget.browser_table.item(0, 3).checkState() == Qt.CheckState.Checked
    assert widget.browser_table.item(1, 3).checkState() == Qt.CheckState.Checked

    # Header click toggles column 3 off for both rows
    widget._on_matrix_header_clicked(3)
    assert widget.browser_table.item(0, 3).checkState() == Qt.CheckState.Unchecked
    assert widget.browser_table.item(1, 3).checkState() == Qt.CheckState.Unchecked
    selected_after = {opt.opt_id for opt in widget.get_selected_options()}
    assert "google_chrome__Default__google_logout" not in selected_after
    widget.close()
    assert app is not None


def test_logout_does_not_touch_secure_preferences_nor_lock_signin(tmp_path):
    import hashlib
    import json

    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    p_default = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)

    sec_pref = p_default / "Secure Preferences"
    sec_payload = json.dumps({"protection": {"macs": {"extensions": "abc"}}, "extensions": {"settings": {BITWARDEN: {}}}})
    sec_pref.write_text(sec_payload)
    sec_hash_before = hashlib.sha256(sec_pref.read_bytes()).hexdigest()

    pref = p_default / "Preferences"
    pref.write_text(json.dumps({
        "account_info": [{"email": "u@gmail.com"}],
        "google": {"services": {"signin": {"uid": "1"}}},
        "signin": {"allowed_on_next_startup": True},
        "profile": {"name": "Work"},
    }))

    act = tc.ActionChromeLogout(str(p_default))
    list(act.execute(really_delete=True, use_sudo=False))

    # Secure Preferences must remain byte-for-byte untouched
    assert hashlib.sha256(sec_pref.read_bytes()).hexdigest() == sec_hash_before
    # Preferences sanitized without locking signin.allowed_on_next_startup
    pdata = json.loads(pref.read_text())
    assert pdata["account_info"] == []
    assert "signin" not in pdata.get("google", {}).get("services", {})
    assert pdata["signin"]["allowed_on_next_startup"] is True
    assert pdata["profile"]["name"] == "Work"


def test_logout_web_data_vacuum_in_wal_mode_and_missing_table(tmp_path):
    import sqlite3

    # Case 1: Web Data in WAL mode with token_service + autofill
    p1 = tmp_path / "p1"
    p1.mkdir()
    wd1 = p1 / "Web Data"
    conn = sqlite3.connect(str(wd1))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE token_service (service TEXT, encrypted_token BLOB);")
    conn.execute("INSERT INTO token_service VALUES ('AccountId-1', X'beef');")
    conn.execute("CREATE TABLE autofill (name TEXT, value TEXT);")
    conn.execute("INSERT INTO autofill VALUES ('zip', '1010');")
    conn.commit()
    conn.close()

    res1 = list(tc.ActionChromeLogout(str(p1)).execute(really_delete=True, use_sudo=False))
    assert any(st == "VACUUMED" for _, _, st in res1)
    conn_chk = sqlite3.connect(str(wd1))
    assert conn_chk.execute("SELECT count(*) FROM token_service;").fetchone()[0] == 0
    assert conn_chk.execute("SELECT value FROM autofill;").fetchone()[0] == "1010"
    conn_chk.close()

    # Case 2: Web Data without token_service table (fresh profile / Brave)
    p2 = tmp_path / "p2"
    p2.mkdir()
    wd2 = p2 / "Web Data"
    conn2 = sqlite3.connect(str(wd2))
    conn2.execute("CREATE TABLE autofill (name TEXT, value TEXT);")
    conn2.commit()
    conn2.close()
    res2 = list(tc.ActionChromeLogout(str(p2)).execute(really_delete=True, use_sudo=False))
    assert not any(st.startswith("ERROR") for _, _, st in res2)


def test_auto_close_scoped_to_selected_browser_and_waits_after_sigkill(monkeypatch):
    class FakeProc:
        def __init__(self, name, uid):
            self.info = {"name": name, "exe": f"/usr/bin/{name}", "uids": type("U", (), {"real": uid})()}
            self.terminated = False
            self.killed = False

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

    my_uid = os.getuid()
    chrome_p = FakeProc("chrome", my_uid)
    brave_p = FakeProc("brave", my_uid)
    electron_p = FakeProc("code", my_uid)

    monkeypatch.setattr(tc.psutil, "process_iter", lambda _attrs=None: [chrome_p, brave_p, electron_p])
    wait_calls = []

    def fake_wait(procs, timeout=None):
        wait_calls.append((list(procs), timeout))
        if len(wait_calls) == 1:
            return ([], list(procs))  # simulate still alive after SIGTERM
        return (list(procs), [])      # gone after SIGKILL

    monkeypatch.setattr(tc.psutil, "wait_procs", fake_wait)

    chrome_opt = tc.CleanerOption("google_chrome__Default__history", "Hist", "desc", [])
    worker = tc.CleanerWorker([chrome_opt], really_delete=True, auto_close_browsers=True)
    worker.run()

    assert chrome_p.terminated is True and chrome_p.killed is True
    assert brave_p.terminated is False and brave_p.killed is False
    assert electron_p.terminated is False and electron_p.killed is False
    assert len(wait_calls) == 2
    assert wait_calls[0][1] == 6.0
    assert wait_calls[1][1] == 3.0


def test_checkable_header_ignores_disabled_rows_and_resize_clicks(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt, QPoint
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    _make_fake_profile(cfg, cache, "Profile 1", with_bitwarden=False)
    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    widget = tc.TabCleaner()
    widget.show()
    app.processEvents()

    # Disable row 1 col 2; check row 0 col 2 -> header col 2 must become Checked (ignoring disabled row 1)
    it1 = widget.browser_table.item(1, 2)
    it1.setFlags(it1.flags() & ~Qt.ItemFlag.ItemIsEnabled)
    widget.browser_table.item(0, 2).setCheckState(Qt.CheckState.Checked)
    assert widget.browser_header.col_states[2] == Qt.CheckState.Checked

    # Click outside checkbox_rect (near right edge of col 2 for resizing) must NOT toggle
    hdr = widget.browser_header
    r_col2 = hdr.checkbox_rect(2)
    far_right = QPoint(hdr.sectionViewportPosition(2) + hdr.sectionSize(2) - 2, r_col2.center().y())
    ev = QMouseEvent(QEvent.Type.MouseButtonPress, far_right.toPointF(), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    hdr.mousePressEvent(ev)
    assert widget.browser_table.item(0, 2).checkState() == Qt.CheckState.Checked

    widget.close()
    assert app is not None


def test_chrome_158_local_state_and_hmac_safe_preferences(tmp_path):
    import json

    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    p_default = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    p_other = _make_fake_profile(cfg, cache, "Profile 2", with_bitwarden=False)

    # Local State with os_crypt + two profiles
    local_state = cfg / "Local State"
    local_state.write_text(json.dumps({
        "os_crypt": {"encrypted_key": "KEEP_ME"},
        "profile": {
            "info_cache": {
                "Default": {"name": "Work", "user_name": "a@gmail.com", "gaia_id": "111", "is_consented_primary_account": True},
                "Profile 2": {"name": "Other", "user_name": "b@gmail.com", "gaia_id": "222"},
            }
        }
    }))

    # Chrome 158+ extra artifacts
    (p_default / "Sessions_Encrypted").mkdir()
    (p_default / "Sessions_Encrypted" / "Tabs_1").write_text("enc")
    (p_default / "Account Web Data").write_text("acc-wd")
    (p_default / "AccountBookmarks").write_text("acc-bm")

    # Secure Preferences protecting 'account_info' in Preferences -> must NOT modify account_info
    (p_default / "Secure Preferences").write_text(json.dumps({"protection": {"macs": {"account_info": "hmac"}}}))
    (p_default / "Preferences").write_text(json.dumps({
        "account_info": [{"email": "a@gmail.com"}],
        "google": {"services": {"signin_scoped_device_id": "dev-1"}},
    }))

    list(tc.ActionChromeLogout(str(p_default)).execute(really_delete=True, use_sudo=False))

    assert not (p_default / "Sessions_Encrypted" / "Tabs_1").exists()
    assert not (p_default / "Account Web Data").exists()
    assert not (p_default / "AccountBookmarks").exists()

    ls_after = json.loads(local_state.read_text())
    assert ls_after["os_crypt"]["encrypted_key"] == "KEEP_ME"
    assert "user_name" not in ls_after["profile"]["info_cache"]["Default"]
    assert "gaia_id" not in ls_after["profile"]["info_cache"]["Default"]
    assert ls_after["profile"]["info_cache"]["Profile 2"]["user_name"] == "b@gmail.com"

    prefs_after = json.loads((p_default / "Preferences").read_text())
    # Protected by HMAC -> untouched
    assert prefs_after["account_info"] == [{"email": "a@gmail.com"}]
    # Not in protection.macs -> sanitized
    assert "signin_scoped_device_id" not in prefs_after["google"]["services"]


def test_worker_writes_start_and_final_journal(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    journal = tmp_path / "action_journal.jsonl"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)

    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))
    opt = next(o for o in cat.options if o.opt_id == "google_chrome__Default__history")

    monkeypatch.setattr(tc, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tc, "ACTION_JOURNAL_FILE", str(journal))

    # auto_close_browsers=False: nunca toca los navegadores reales del operador
    tc.CleanerWorker([opt], really_delete=True, auto_close_browsers=False).run()

    entries = [json.loads(line) for line in journal.read_text().splitlines() if line.strip()]
    actions = [e["action"] for e in entries]
    assert "bleachbit_clean_start" in actions
    assert "bleachbit_clean" in actions
    final = next(e for e in entries if e["action"] == "bleachbit_clean")
    assert "Archivos: 0" not in final["detail"]
    assert not (cfg / "Default" / "History").exists()


def test_matrix_cell_check_feeds_selection(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    widget = tc.TabCleaner()
    # Columna 2 = Historial; marcar la celda debe propagar al árbol
    widget.browser_table.item(0, 2).setCheckState(Qt.CheckState.Checked)

    selected_ids = {o.opt_id for o in widget.get_selected_options()}
    assert "google_chrome__Default__history" in selected_ids
    widget.close()
    assert app is not None


def _write_prefs(profile, data):
    (profile / "Preferences").write_text(json.dumps(data), encoding="utf-8")


def test_detect_history_sync_variants(tmp_path):
    prof = tmp_path / "p"
    prof.mkdir()
    assert tc.detect_history_sync(str(prof), "chrome") == (False, "prefs_missing")

    _write_prefs(prof, {"account_info": [{"email": "x"}],
                        "sync": {"selected_types_per_account": {"h": {"sync.typed_urls": True}}}})
    assert tc.detect_history_sync(str(prof), "chrome")[0] is True

    _write_prefs(prof, {"account_info": [],
                        "sync": {"selected_types_per_account": {"h": {"sync.typed_urls": True}}}})
    assert tc.detect_history_sync(str(prof), "chrome") == (False, "chrome_no_account")

    _write_prefs(prof, {"account_info": [{"email": "x"}], "sync": {"keep_everything_synced": True}})
    assert tc.detect_history_sync(str(prof), "chrome")[0] is True

    _write_prefs(prof, {"account_info": [{"email": "x"}],
                        "sync": {"selected_types_per_account": {"h": {"sync.typed_urls": False}}}})
    assert tc.detect_history_sync(str(prof), "chrome") == (False, "chrome_history_sync_off")

    (prof / "Preferences").write_text("{bad", encoding="utf-8")
    assert tc.detect_history_sync(str(prof), "chrome") == (False, "prefs_corrupt")

    _write_prefs(prof, {"sync": {"has_setup_completed": True, "typed_urls": True}})
    assert tc.detect_history_sync(str(prof), "brave")[0] is True

    _write_prefs(prof, {"sync": {"has_setup_completed": False, "typed_urls": True}})
    assert tc.detect_history_sync(str(prof), "brave") == (False, "brave_sync_not_configured")


def test_state_dir_resolution(monkeypatch, tmp_path):
    from modules._paths import resolve_state_dir

    monkeypatch.setenv("FLOYDIA_STATE_DIR", str(tmp_path / "S"))
    assert resolve_state_dir() == os.path.abspath(str(tmp_path / "S"))

    monkeypatch.delenv("FLOYDIA_STATE_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "X"))
    assert resolve_state_dir() == os.path.abspath(str(tmp_path / "X" / "floydia-suite"))


def test_journal_writes_to_state_dir_and_reports_failure(monkeypatch, tmp_path):
    journal = tmp_path / "j.jsonl"
    monkeypatch.setattr(tc, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tc, "ACTION_JOURNAL_FILE", str(journal))
    assert tc.log_sre_action("x", "t", "ok") is True
    assert journal.exists()

    monkeypatch.setattr(tc, "ACTION_JOURNAL_FILE", str(tmp_path))  # es un directorio
    assert tc.log_sre_action("y", "t", "ok") is False


def test_history_sidecars_deleted_and_sync_warning_status(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    journal = tmp_path / "j.jsonl"
    p = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    for suffix in ("-wal", "-shm"):
        (p / f"History{suffix}").write_text("x")
    (p / "History-journal").write_text("x")
    _write_prefs(p, {"account_info": [{"email": "u"}],
                     "sync": {"selected_types_per_account": {"h": {"sync.typed_urls": True}}}})

    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))
    opt = next(o for o in cat.options if o.opt_id == "google_chrome__Default__history")
    monkeypatch.setattr(tc, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tc, "ACTION_JOURNAL_FILE", str(journal))

    summaries = []
    worker = tc.CleanerWorker([opt], really_delete=True, auto_close_browsers=False)
    worker.sig_finished.connect(lambda s: summaries.append(s))
    worker.run()

    for name in ("History", "History-wal", "History-shm", "History-journal"):
        assert not (p / name).exists()

    entries = [json.loads(l) for l in journal.read_text().splitlines() if l.strip()]
    final = entries[-1]
    assert final["result"] == "COMPLETED_WITH_WARNINGS"
    assert str(p) in final["sync_warning_profiles"]
    assert summaries and summaries[-1]["status"] == "COMPLETED_WITH_WARNINGS"


def test_permission_error_degrades_status(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    journal = tmp_path / "j.jsonl"
    p = _make_fake_profile(cfg, cache, "Default", with_bitwarden=False)
    cat = tc.build_chromium_cleaner_category("brave_browser", "Brave Browser", "🦁", str(cfg), str(cache))
    opt = next(o for o in cat.options if o.opt_id == "brave_browser__Default__history")

    monkeypatch.setattr(tc, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tc, "ACTION_JOURNAL_FILE", str(journal))
    os.chmod(p, 0o555)
    try:
        tc.CleanerWorker([opt], really_delete=True, auto_close_browsers=False).run()
    finally:
        os.chmod(p, 0o755)

    entries = [json.loads(l) for l in journal.read_text().splitlines() if l.strip()]
    assert entries[-1]["result"] != "COMPLETED"


def test_early_return_is_visible_in_ui(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    widget = tc.TabCleaner()
    widget.select_history_presets()
    monkeypatch.setattr(tc, "is_worker_running", lambda worker: True)
    monkeypatch.setattr(tc.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(tc.QMessageBox, "information", lambda *a, **k: None)

    widget._start_worker(really_delete=True)
    assert "ya hay una limpieza" in widget.console.toPlainText().lower()
    widget.close()
    assert app is not None


def test_source_copies_are_byte_identical():
    root = Path(__file__).resolve().parents[1]
    subtools_link = root.parents[1] / "SUBTOOLS" / "FLOYDIA_SUITE_2.0"
    if not subtools_link.exists():
        pytest.skip("ruta SUBTOOLS/FLOYDIA_SUITE_2.0 ausente")
    if os.path.realpath(str(subtools_link)) == os.path.realpath(str(root)):
        assert subtools_link.is_symlink() or subtools_link.samefile(root)
        return
    for rel in ("modules/tab_cleaner.py", "modules/_paths.py", "theme.py", "floydia_suite_app.py"):
        a, b = root / rel, subtools_link / rel
        if not b.exists():
            pytest.skip(f"copia espejo incompleta: {rel}")
        assert hashlib.sha256(a.read_bytes()).hexdigest() == hashlib.sha256(b.read_bytes()).hexdigest(), rel


# ── REGRESIONES R2 (CLN-01..CLN-09) ───────────────────────────────────────────
def test_chrome_logout_dry_run_never_modifies_preferences(tmp_path):
    """CLN-01: Dry-Run jamás debe sobrescribir Preferences ni Local State."""
    cfg = tmp_path / "config"
    cache = tmp_path / "cache"
    p_default = _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)

    pref = p_default / "Preferences"
    pref.write_text(json.dumps({
        "account_info": [{"email": "user@gmail.com"}],
        "google": {"services": {"account_id": "123", "last_signed_in_username": "user@gmail.com"}},
        "profile": {"name": "Work"},
    }))
    local_state = cfg / "Local State"
    local_state.write_text(json.dumps({
        "profile": {"info_cache": {"Default": {"gaia_id": "999", "user_name": "user@gmail.com"}}},
    }))

    pref_hash_before = hashlib.sha256(pref.read_bytes()).hexdigest()
    ls_hash_before = hashlib.sha256(local_state.read_bytes()).hexdigest()

    results = list(tc.ActionChromeLogout(str(p_default)).execute(really_delete=False, use_sudo=False))
    assert any(st == "PREVIEW" and "Preferences" in p for _, p, st in results)
    assert hashlib.sha256(pref.read_bytes()).hexdigest() == pref_hash_before
    assert hashlib.sha256(local_state.read_bytes()).hexdigest() == ls_hash_before


def test_private_mounts_and_dsh_strictly_protected():
    """CLN-02: Montajes privados, vault-privado y ~/.dsh están en allowlist inmutable."""
    home = os.path.expanduser("~")
    protected_paths = [
        "/mnt/ARCHIVO-PRIVADO-P01-3",
        "/mnt/ARCHIVO-PRIVADO-P01-3/sub/file.bin",
        "/media/ARCHIVO-PRIVADO-P01-3",
        "/media/onedrive_cpp/doc.pdf",
        os.path.join(home, ".dsh", "profiles", "web", "cordis.patch.yml"),
        os.path.join(home, ".local", "share", "floydia", "vault-privado", "index.md"),
    ]
    for path in protected_paths:
        assert tc.is_path_strictly_protected(path) is True, path


def test_action_vacuum_allows_cookies_with_wal_checkpoint_and_blocks_bitwarden(tmp_path):
    """CLN-03: ActionVacuum compacta Cookies en WAL y bloquea DBs de Bitwarden/Extensions."""
    import sqlite3

    prof = tmp_path / "Default"
    prof.mkdir()
    cookies_db = prof / "Cookies"
    conn = sqlite3.connect(str(cookies_db))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE cookies (k TEXT, v TEXT);")
    for i in range(200):
        conn.execute("INSERT INTO cookies VALUES (?, ?);", (f"k{i}", "x" * 200))
    conn.execute("DELETE FROM cookies;")
    conn.commit()
    conn.close()

    res = list(tc.ActionVacuum(str(cookies_db)).execute(really_delete=True, use_sudo=False))
    assert res and res[0][2] == "VACUUMED"

    bw_db = prof / "Extensions" / BITWARDEN / "vault.sqlite"
    bw_db.parent.mkdir(parents=True)
    bw_db.write_text("secret")
    bw_res = list(tc.ActionVacuum(str(bw_db)).execute(really_delete=True, use_sudo=False))
    assert bw_res and bw_res[0][2] == "PROTECTED"


def test_tree_item_change_syncs_back_to_matrix(monkeypatch, tmp_path):
    """CLN-04: Marcar una opción en el árbol sincroniza hacia la matriz y cabecera."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    _make_fake_profile(cfg, cache, "Default", with_bitwarden=True)
    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    widget = tc.TabCleaner()
    opt_map = widget._tree_option_map()
    opt_map["google_chrome__Default__history"].setCheckState(0, Qt.CheckState.Checked)

    assert widget.browser_table.item(0, 2).checkState() == Qt.CheckState.Checked
    assert widget.browser_header.col_states[2] == Qt.CheckState.Checked
    widget.close()
    assert app is not None


def test_worker_counts_executed_truncated_and_ssh_without_false_warning(monkeypatch, tmp_path):
    """CLN-05: ActionCommand (EXECUTED) y ActionTruncate (TRUNCATED) cuentan como procesados."""
    journal = tmp_path / "j.jsonl"
    monkeypatch.setattr(tc, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(tc, "ACTION_JOURNAL_FILE", str(journal))

    log_file = tmp_path / "app.log"
    log_file.write_text("hello world\n" * 50)

    opt_cmd = tc.CleanerOption(
        "system__test_cmd",
        "Test CMD",
        "desc",
        [tc.ActionCommand(["python3", "-c", "print('ok')"], "Test cmd", require_sudo=False)],
    )
    opt_trunc = tc.CleanerOption(
        "system__test_trunc",
        "Test Trunc",
        "desc",
        [tc.ActionTruncate(str(log_file), "Truncate test log")],
    )

    summaries = []
    worker = tc.CleanerWorker([opt_cmd, opt_trunc], really_delete=True, auto_close_browsers=False)
    worker.sig_finished.connect(lambda s: summaries.append(s))
    worker.run()

    assert summaries and summaries[-1]["status"] == "COMPLETED"
    assert summaries[-1]["total_files"] == 2
    assert log_file.read_text() == ""


def test_history_sync_warnings_is_per_profile(tmp_path):
    """CLN-06: Logout en Profile 1 NO debe suprimir el aviso Sync de Default."""
    cfg = tmp_path / "cfg"
    cache = tmp_path / "cache"
    p_def = _make_fake_profile(cfg, cache, "Default", with_bitwarden=False)
    _make_fake_profile(cfg, cache, "Profile 1", with_bitwarden=False)
    _write_prefs(p_def, {
        "account_info": [{"email": "a@gmail.com"}],
        "sync": {"selected_types_per_account": {"h": {"sync.typed_urls": True}}},
    })

    cat = tc.build_chromium_cleaner_category("google_chrome", "Google Chrome", "🌐", str(cfg), str(cache))
    by_id = {o.opt_id: o for o in cat.options}

    warnings = tc.history_sync_warnings([
        by_id["google_chrome__Default__history"],
        by_id["google_chrome__Profile 1__google_logout"],
    ])
    assert str(p_def) in warnings

    warnings_cleared = tc.history_sync_warnings([
        by_id["google_chrome__Default__history"],
        by_id["google_chrome__Default__google_logout"],
    ])
    assert warnings_cleared == []


def test_action_command_respects_use_sudo_false():
    """CLN-07b: ActionCommand con require_sudo=True no fuerza sudo -n si use_sudo=False."""
    act = tc.ActionCommand(["true"], "Privileged cmd", require_sudo=True)
    res = list(act.execute(really_delete=True, use_sudo=False))
    assert res and res[0][2] == "PERMISSION_DENIED"


def test_safe_presets_skips_sudo_options_when_sudo_inactive(monkeypatch, tmp_path):
    """CLN-08: Rutina Segura omite opciones requires_sudo=True si Modo Sudo está inactivo."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    cat = tc.CleanerCategory("linux_system", "Sistema", "🐧", "desc")
    cat.add_option(tc.CleanerOption("system__safe", "Safe", "d", [], default_checked=False, requires_sudo=False))
    cat.add_option(tc.CleanerOption("system__root", "Root", "d", [], default_checked=False, requires_sudo=True))

    monkeypatch.setattr(tc.TabCleaner, "init_categories", lambda self: setattr(self, "categories", [cat]))
    monkeypatch.setattr(tc, "get_sudo_mode", lambda: "none")
    widget = tc.TabCleaner()
    widget.chk_sudo.setChecked(False)
    widget.select_safe_presets()
    selected = {o.opt_id for o in widget.get_selected_options()}
    assert selected == {"system__safe"}
    widget.close()
    assert app is not None


def test_firefox_profiles_ini_discovery(tmp_path):
    """CLN-09: Descubrimiento de Firefox vía profiles.ini genera cache2 y SQLite VACUUM."""
    ff_cfg = tmp_path / "mozilla" / "firefox"
    ff_cache = tmp_path / "cache" / "mozilla" / "firefox"
    prof = ff_cfg / "abcd1234.default-release"
    prof.mkdir(parents=True)
    (ff_cache / "abcd1234.default-release" / "cache2").mkdir(parents=True)
    (ff_cfg / "profiles.ini").write_text(
        "[Profile0]\nName=default-release\nIsRelative=1\nPath=abcd1234.default-release\n",
        encoding="utf-8",
    )

    cat = tc.build_firefox_cleaner_category(base_dir=str(ff_cfg), cache_base=str(ff_cache))
    assert cat is not None
    ids = {o.opt_id for o in cat.options}
    assert "firefox_browser__abcd1234.default-release__web_cache" in ids
    assert "firefox_browser__abcd1234.default-release__sqlite_vacuum" in ids
    assert "firefox_browser__abcd1234.default-release__sessions" in ids
