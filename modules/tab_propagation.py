#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Propagación (Brave→Chrome Selectivo, APIs/Harness HP15 y Puente Manual HP45)
- Selector con checkboxes por perfil de Chrome (pre-marca cuentas personales, excluye clientes por defecto).
- Respaldo automático .bak-<timestamp> antes de propagar Bookmarks.
- Regla #vetado HP45: propagación a HP45 estrictamente manual con diálogo de confirmación humana explícita.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget
)

from theme import (
    COLOR_BG_CARD, COLOR_BORDER, COLOR_DANGER, COLOR_PRIMARY_CYAN,
    COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker
)

from modules._paths import find_workspace_root
from modules.state_store import atomic_write_json, sanitize_sensitive_text

WORKSPACE_ROOT = Path(find_workspace_root())
BRAVE_DEFAULT = Path.home() / ".config" / "BraveSoftware" / "Brave-Browser" / "Default"
CHROME_ROOT = Path.home() / ".config" / "google-chrome"


def _parse_profile_hints(env_name: str, default_csv: str) -> Tuple[str, ...]:
    raw = os.environ.get(env_name, default_csv)
    return tuple(tok.strip().lower() for tok in raw.split(",") if tok.strip())


def _personal_hints() -> Tuple[str, ...]:
    return _parse_profile_hints("FLOYDIA_PERSONAL_PROFILE_HINTS", "personal,work,dev,floydia")


def _client_hints() -> Tuple[str, ...]:
    return _parse_profile_hints("FLOYDIA_CLIENT_PROFILE_HINTS", "client,cliente")


def discover_chrome_profiles() -> List[Dict[str, str]]:
    ls = CHROME_ROOT / "Local State"
    if not ls.exists():
        return []
    try:
        data = json.loads(ls.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return []
    cache = data.get("profile", {}).get("info_cache", {})
    profiles = []
    personal_hints = _personal_hints()
    client_hints = _client_hints()
    for key, info in sorted(cache.items()):
        name = str(info.get("name", ""))
        email = str(info.get("user_name", ""))
        combined = f"{name} {email}".lower()
        is_client = any(h in combined for h in client_hints)
        is_personal = (not is_client) and any(h in combined for h in personal_hints)
        profiles.append({
            "profile_dir": key,
            "name": name,
            "email": email,
            "category": "Cliente" if is_client else ("Personal" if is_personal else "Otro"),
            "default_checked": "yes" if is_personal else "no",
        })
    return profiles


def list_brave_extensions() -> List[str]:
    ext_dir = BRAVE_DEFAULT / "Extensions"
    if not ext_dir.exists():
        return []
    return sorted([p.name for p in ext_dir.iterdir() if p.is_dir() and len(p.name) == 32])


def _is_safe_profile_dir(prof: str, root: Path) -> bool:
    if not prof or "/" in prof or "\\" in prof or prof in (".", ".."):
        return False
    real_root = os.path.realpath(str(root))
    real_dst = os.path.realpath(str(root / prof))
    return real_dst.startswith(real_root + os.sep)


def _atomic_copy_file(src: Path, dst: Path) -> None:
    dst_dir = str(dst.parent)
    fd, tmp_path = tempfile.mkstemp(dir=dst_dir, prefix=f".{dst.name}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out_f, src.open("rb") as in_f:
            shutil.copyfileobj(in_f, out_f)
            out_f.flush()
            os.fsync(out_f.fileno())
        os.replace(tmp_path, str(dst))
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def propagate_brave_to_chrome(target_profiles: List[str], copy_bookmarks: bool = True, copy_ext_manifest: bool = True) -> List[str]:
    logs: List[str] = []
    src_bm = BRAVE_DEFAULT / "Bookmarks"
    ts_iso = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    brave_exts = list_brave_extensions() if copy_ext_manifest else []

    for prof in target_profiles:
        if not _is_safe_profile_dir(prof, CHROME_ROOT):
            logs.append(f"🛡️ {prof}: OUT_OF_SCOPE (perfil fuera de {CHROME_ROOT}, omitido)")
            continue
        dst_dir = CHROME_ROOT / prof
        if not dst_dir.exists():
            logs.append(f"⚠ {prof}: directorio no existe, omitido")
            continue
        if copy_bookmarks:
            if not src_bm.exists():
                logs.append(f"❌ Brave Bookmarks no encontrado en {src_bm}")
            else:
                dst_bm = dst_dir / "Bookmarks"
                if dst_bm.exists():
                    bak = dst_dir / f"Bookmarks.bak-{ts_iso}"
                    _atomic_copy_file(dst_bm, bak)
                    old_baks = sorted(dst_dir.glob("Bookmarks.bak-*"))[:-5]
                    for old_bak in old_baks:
                        try:
                            old_bak.unlink()
                        except OSError:
                            pass
                _atomic_copy_file(src_bm, dst_bm)
                logs.append(f"✅ {prof}: Bookmarks propagados (respaldo .bak-{ts_iso} creado)")
        if copy_ext_manifest and brave_exts:
            ext_manifest_out = dst_dir / "floydia_brave_extensions_sync.json"
            atomic_write_json(
                str(ext_manifest_out),
                {"source": "Brave Default", "synced_at": ts_iso, "extension_ids": brave_exts},
                mode=0o600,
            )
            logs.append(f"🧩 {prof}: {len(brave_exts)} IDs de extensiones registrados en {ext_manifest_out.name}")
    return logs


class PropagationCmdWorker(CancellableThread):
    finished_cmd = pyqtSignal(str, int, str)

    def __init__(self, cmd: List[str], label: str, parent=None):
        super().__init__(parent)
        self.cmd = cmd
        self.label = label

    def run(self):
        if self.is_cancelled() or sys.is_finalizing():
            return
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        try:
            proc = subprocess.run(self.cmd, capture_output=True, text=True, timeout=60, env=env)
            if self.is_cancelled() or sys.is_finalizing():
                return
            out = sanitize_sensitive_text((proc.stdout or proc.stderr or "").strip())
            self.finished_cmd.emit(self.label, proc.returncode, out[-600:] if out else "(sin salida)")
        except Exception as exc:
            if not self.is_cancelled() and not sys.is_finalizing():
                self.finished_cmd.emit(self.label, -1, sanitize_sensitive_text(str(exc)))


class TabPropagation(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.checkboxes: Dict[str, QCheckBox] = {}
        self.profiles: List[Dict[str, str]] = []
        self.cmd_worker: Optional[PropagationCmdWorker] = None
        self._cmd_buttons: List[QPushButton] = []
        self.init_ui()
        self.load_profiles()

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)

        title = QLabel("⚡ Centro de Propagación (Brave → Chrome Selectivo · APIs/Harness · HP45 Manual)")
        title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        lay.addWidget(title)

        # Sección 1: Brave -> Chrome
        sec1 = QFrame()
        sec1.setStyleSheet(f"background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 12px;")
        s1_lay = QVBoxLayout(sec1)
        s1_lay.setSpacing(8)

        hdr1 = QHBoxLayout()
        lbl1 = QLabel("1. Propagar desde Brave (Default) → Perfiles de Chrome Seleccionados")
        lbl1.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl1.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")
        hdr1.addWidget(lbl1)
        hdr1.addStretch()

        btn_pers = QPushButton("✔ Solo Personales")
        btn_pers.clicked.connect(self.select_personal_only)
        btn_all = QPushButton("☑ Todos")
        btn_all.clicked.connect(lambda: self._set_all_checks(True))
        btn_none = QPushButton("☐ Ninguno")
        btn_none.clicked.connect(lambda: self._set_all_checks(False))
        for b in (btn_pers, btn_all, btn_none):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            hdr1.addWidget(b)
        s1_lay.addLayout(hdr1)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Propagar", "Perfil Chrome", "Nombre / Cuenta", "Tipo"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.setMinimumHeight(230)
        s1_lay.addWidget(self.tbl)

        opts = QHBoxLayout()
        self.chk_bookmarks = QCheckBox("Propagar Bookmarks (con .bak automático)")
        self.chk_bookmarks.setChecked(True)
        self.chk_bookmarks.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")
        self.chk_exts = QCheckBox("Propagar manifiesto de Extensiones Brave")
        self.chk_exts.setChecked(True)
        self.chk_exts.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")
        opts.addWidget(self.chk_bookmarks)
        opts.addWidget(self.chk_exts)
        opts.addStretch()

        btn_prop_br = QPushButton("⚡ Propagar Brave → Perfiles Marcados")
        btn_prop_br.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prop_br.clicked.connect(self.run_browser_propagation)
        opts.addWidget(btn_prop_br)
        s1_lay.addLayout(opts)
        lay.addWidget(sec1)

        # Sección 2: APIs / Harness / HP45
        sec2 = QFrame()
        sec2.setStyleSheet(f"background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 12px;")
        s2_lay = QVBoxLayout(sec2)
        lbl2 = QLabel("2. Propagación de Skills, APIs y Harness (HP15 Local y Puente Manual HP45)")
        lbl2.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl2.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")
        s2_lay.addWidget(lbl2)

        row_btns = QHBoxLayout()
        self.btn_sync_skills = QPushButton("↻ Sincronizar Skills Multi-Agente (HP15)")
        self.btn_sync_skills.clicked.connect(lambda: self._run_cmd(["bash", str(WORKSPACE_ROOT / "SCRIPTS" / "sync_skills_multiagent.sh"), "--fix"], "Sync Skills HP15"))
        self.btn_audit_surf = QPushButton("✓ Auditar Superficies Harness (HP15)")
        self.btn_audit_surf.clicked.connect(lambda: self._run_cmd(["python3", str(WORKSPACE_ROOT / "SCRIPTS" / "harness_surface_audit.py")], "Harness Surface Audit"))
        self.btn_hp45 = QPushButton("⚠ Propagar Skills/Configs a HP45 (#vetado — Manual)")
        self.btn_hp45.setStyleSheet(f"color: {COLOR_WARNING}; font-weight: bold;")
        self.btn_hp45.clicked.connect(self.run_hp45_manual_propagation)
        self._cmd_buttons = [self.btn_sync_skills, self.btn_audit_surf, self.btn_hp45]
        for b in self._cmd_buttons:
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btns.addWidget(b)
        s2_lay.addLayout(row_btns)
        lay.addWidget(sec2)

        # Log de salida
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumHeight(140)
        self.txt_log.setPlaceholderText("Registro de propagaciones...")
        lay.addWidget(self.txt_log)

    def load_profiles(self):
        self.profiles = discover_chrome_profiles()
        self.checkboxes.clear()
        self.tbl.setRowCount(len(self.profiles))
        for r, p in enumerate(self.profiles):
            chk = QCheckBox()
            chk.setChecked(p["default_checked"] == "yes")
            self.checkboxes[p["profile_dir"]] = chk
            wrap = QWidget()
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            wl.addWidget(chk)
            self.tbl.setCellWidget(r, 0, wrap)
            self.tbl.setItem(r, 1, QTableWidgetItem(p["profile_dir"]))
            self.tbl.setItem(r, 2, QTableWidgetItem(f"{p['name']} ({p['email']})" if p["email"] else p["name"]))
            self.tbl.setItem(r, 3, QTableWidgetItem(p["category"]))

    def select_personal_only(self):
        for p in self.profiles:
            chk = self.checkboxes.get(p["profile_dir"])
            if chk:
                chk.setChecked(p["category"] == "Personal")

    def _set_all_checks(self, state: bool):
        for chk in self.checkboxes.values():
            chk.setChecked(state)

    def run_browser_propagation(self):
        selected = [k for k, chk in self.checkboxes.items() if chk.isChecked()]
        if not selected:
            self.txt_log.appendPlainText("⚠ Ningún perfil seleccionado.")
            return
        logs = propagate_brave_to_chrome(
            selected,
            copy_bookmarks=self.chk_bookmarks.isChecked(),
            copy_ext_manifest=self.chk_exts.isChecked(),
        )
        for line in logs:
            self.txt_log.appendPlainText(line)

    def _run_cmd(self, cmd: List[str], label: str):
        if is_worker_running(self.cmd_worker):
            self.txt_log.appendPlainText(f"⏳ Ya hay una operación en curso; espera a que finalice antes de ejecutar {label}.")
            return
        for b in self._cmd_buttons:
            b.setEnabled(False)
        self.txt_log.appendPlainText(f"⏳ Ejecutando {label}...")
        self.cmd_worker = PropagationCmdWorker(cmd, label, parent=self)
        self.cmd_worker.finished_cmd.connect(self._on_cmd_finished)
        self.cmd_worker.start()

    def _on_cmd_finished(self, label: str, returncode: int, output: str):
        for b in self._cmd_buttons:
            b.setEnabled(True)
        if returncode == -1:
            self.txt_log.appendPlainText(f"❌ {label}: {output}")
        else:
            self.txt_log.appendPlainText(f"=== {label} (rc={returncode}) ===")
            self.txt_log.appendPlainText(output)

    def run_hp45_manual_propagation(self):
        remote_host = os.environ.get("HP45_SSH_HOST", "hp45")
        reply = QMessageBox.warning(
            self,
            "Confirmación Manual Requerida (#vetado HP45)",
            "Regla #vetado: la réplica a HP45 NUNCA es automática.\n\n"
            f"¿Confirmas explícitamente sincronizar las skills canónicas hacia {remote_host}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            self.txt_log.appendPlainText("🛡 Propagación a HP45 cancelada por el operador.")
            return
        remote_skills = os.environ.get("HP45_SKILLS_DEST", f"{remote_host}:{WORKSPACE_ROOT}/.agents/skills/")
        self._run_cmd(
            ["rsync", "-az", f"{WORKSPACE_ROOT}/.agents/skills/", remote_skills],
            "Propagación Manual Skills → HP45"
        )

    def shutdown(self):
        stop_worker(self.cmd_worker, timeout_ms=1500)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        stop_worker(self.cmd_worker, timeout_ms=timeout_ms)
        return not is_worker_running(self.cmd_worker)
