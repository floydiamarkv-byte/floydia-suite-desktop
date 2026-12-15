#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Montaje rclone Integrado (Cuentas Gmail/Drive, OneDrive, Dropbox)
Lista remotes reales desde `rclone listremotes`, verifica estado en /proc/mounts y monta/desmonta en ~/Mounts/<remote>.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Set

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
)

from theme import (
    COLOR_DANGER, COLOR_PRIMARY_CYAN, COLOR_SUCCESS,
    COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker
)
from modules.state_store import sanitize_sensitive_text

MOUNTS_BASE = Path.home() / "Mounts"
REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _safe_mount_point(remote: str) -> Optional[Path]:
    name = (remote or "").strip()
    if not REMOTE_NAME_RE.match(name) or name in (".", ".."):
        return None
    base_real = Path(os.path.realpath(str(MOUNTS_BASE)))
    cand_real = Path(os.path.realpath(str(MOUNTS_BASE / name)))
    if not str(cand_real).startswith(str(base_real) + os.sep):
        return None
    return MOUNTS_BASE / name


def list_rclone_remotes() -> List[str]:
    if not shutil.which("rclone"):
        return []
    try:
        proc = subprocess.run(["rclone", "listremotes"], capture_output=True, text=True, timeout=5)
        return [line.strip().rstrip(":") for line in proc.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def get_mounted_paths() -> Set[str]:
    mounted = set()
    try:
        for line in Path("/proc/mounts").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                mounted.add(parts[1])
    except Exception:
        pass
    return mounted


def _mount_one(remote: str, mount_point: Path) -> str:
    safe_mp = _safe_mount_point(remote)
    if safe_mp is None or os.path.realpath(str(mount_point)) != os.path.realpath(str(safe_mp)):
        return f"🛡 {remote}: OUT_OF_SCOPE (remote o ruta de montaje no permitida)"
    safe_mp.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                "rclone", "mount", f"{remote}:", str(safe_mp),
                "--vfs-cache-mode", "writes",
                "--daemon",
            ],
            capture_output=True, text=True, timeout=15
        )
        if proc.returncode == 0:
            return f"✅ {remote} montado en {safe_mp}"
        err = sanitize_sensitive_text((proc.stderr or proc.stdout or "")[:120])
        return f"❌ Error montando {remote}: {err}"
    except Exception as exc:
        return f"❌ Error montando {remote}: {sanitize_sensitive_text(str(exc))}"


def _unmount_one(remote: str, mount_point: Path) -> str:
    safe_mp = _safe_mount_point(remote)
    if safe_mp is None or os.path.realpath(str(mount_point)) != os.path.realpath(str(safe_mp)):
        return f"🛡 {remote}: OUT_OF_SCOPE (remote o ruta de montaje no permitida)"
    umnt = shutil.which("fusermount3") or shutil.which("fusermount") or "umount"
    cmd = [umnt, "-u", str(safe_mp)] if "fusermount" in umnt else [umnt, str(safe_mp)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            return f"⏏ {remote} desmontado correctamente"
        err = sanitize_sensitive_text((proc.stderr or proc.stdout or "")[:120])
        return f"⚠ Error desmontando {remote}: {err}"
    except Exception as exc:
        return f"❌ Error desmontando {remote}: {sanitize_sensitive_text(str(exc))}"


class RcloneActionWorker(CancellableThread):
    finished_action = pyqtSignal(list, list, str)

    def __init__(self, action: str = "refresh", remote: str = "", mount_point: str = "", parent=None):
        super().__init__(parent)
        self.action = action
        self.remote = remote
        self.mount_point = mount_point

    def run(self):
        if self.is_cancelled() or sys.is_finalizing():
            return
        status_msg = ""
        if self.action == "mount":
            status_msg = _mount_one(self.remote, Path(self.mount_point))
        elif self.action == "unmount":
            status_msg = _unmount_one(self.remote, Path(self.mount_point))
        elif self.action == "mount_google":
            mounted = get_mounted_paths()
            msgs: List[str] = []
            for rem in list_rclone_remotes():
                if self.is_cancelled() or sys.is_finalizing():
                    return
                if any(k in rem.lower() for k in ("gdrive", "google")):
                    mp = _safe_mount_point(rem)
                    if mp is not None and str(mp) not in mounted:
                        msgs.append(_mount_one(rem, mp))
            status_msg = " · ".join(msgs) if msgs else "ℹ No había cuentas Google/Drive desmontadas."

        if self.is_cancelled() or sys.is_finalizing():
            return
        remotes = [r for r in list_rclone_remotes() if _safe_mount_point(r) is not None]
        mounted_after = sorted(get_mounted_paths())
        if not status_msg:
            cnt = sum(1 for r in remotes if str(MOUNTS_BASE / r) in mounted_after)
            status_msg = f"Remotes detectados: {len(remotes)} · Montados actualmente: {cnt}"
        if not self.is_cancelled() and not sys.is_finalizing():
            self.finished_action.emit(remotes, mounted_after, status_msg)


class TabRclone(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[RcloneActionWorker] = None
        self.init_ui()
        self.refresh_remotes()

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("☁ Montador rclone Integrado (Google Drive / Gmail / OneDrive / Dropbox)")
        title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        top.addWidget(title)
        top.addStretch()

        self.btn_mount_g = QPushButton("⚡ Montar Cuentas Google/IA")
        self.btn_mount_g.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mount_g.clicked.connect(self.mount_google_accounts)
        top.addWidget(self.btn_mount_g)

        self.btn_ref = QPushButton("↻ Refrescar")
        self.btn_ref.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ref.clicked.connect(self.refresh_remotes)
        top.addWidget(self.btn_ref)
        lay.addLayout(top)

        self.lbl_info = QLabel(f"Punto base de montaje: {MOUNTS_BASE} (modo VFS cache writes, no bloqueante)")
        self.lbl_info.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        lay.addWidget(self.lbl_info)

        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(["Remote rclone", "Punto de Montaje", "Estado", "Montar / Desmontar", "Carpeta"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.setMinimumHeight(340)
        lay.addWidget(self.tbl)

    def _start_worker(self, action: str, remote: str = "", mount_point: str = ""):
        if is_worker_running(self.worker):
            return
        self.btn_mount_g.setEnabled(False)
        self.btn_ref.setEnabled(False)
        self.worker = RcloneActionWorker(action=action, remote=remote, mount_point=mount_point, parent=self)
        self.worker.finished_action.connect(self._on_worker_done)
        self.worker.start()

    def _on_worker_done(self, remotes: List[str], mounted_list: List[str], status_msg: str):
        self.btn_mount_g.setEnabled(True)
        self.btn_ref.setEnabled(True)
        mounted = set(mounted_list)
        self.tbl.setRowCount(len(remotes))
        for r, rem in enumerate(remotes):
            safe_mp = _safe_mount_point(rem)
            if safe_mp is None:
                continue
            mp = str(safe_mp)
            is_mnt = mp in mounted
            self.tbl.setItem(r, 0, QTableWidgetItem(rem))
            self.tbl.setItem(r, 1, QTableWidgetItem(mp))
            st = QTableWidgetItem("🟢 MONTADO" if is_mnt else "⚪ DESMONTADO")
            st.setForeground(QColor(COLOR_SUCCESS if is_mnt else COLOR_WARNING))
            self.tbl.setItem(r, 2, st)

            btn_act = QPushButton("⏏ Desmontar" if is_mnt else "▶ Montar")
            btn_act.setCursor(Qt.CursorShape.PointingHandCursor)
            if is_mnt:
                btn_act.clicked.connect(lambda checked, m=mp, name=rem: self.unmount_remote(name, m))
            else:
                btn_act.clicked.connect(lambda checked, m=mp, name=rem: self.mount_remote(name, m))
            self.tbl.setCellWidget(r, 3, btn_act)

            btn_open = QPushButton("↗ Abrir")
            btn_open.setEnabled(is_mnt)
            btn_open.clicked.connect(lambda checked, m=mp: subprocess.Popen(["xdg-open", m], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            self.tbl.setCellWidget(r, 4, btn_open)

        self.lbl_info.setText(status_msg)

    def refresh_remotes(self):
        self._start_worker("refresh")

    def mount_remote(self, remote: str, mount_point: str):
        safe_mp = _safe_mount_point(remote)
        if safe_mp is None or os.path.realpath(mount_point) != os.path.realpath(str(safe_mp)):
            self.lbl_info.setText(f"🛡 {remote}: OUT_OF_SCOPE (remote o ruta de montaje no permitida)")
            return
        self._start_worker("mount", remote=remote, mount_point=str(safe_mp))

    def unmount_remote(self, remote: str, mount_point: str):
        safe_mp = _safe_mount_point(remote)
        if safe_mp is None or os.path.realpath(mount_point) != os.path.realpath(str(safe_mp)):
            self.lbl_info.setText(f"🛡 {remote}: OUT_OF_SCOPE (remote o ruta de montaje no permitida)")
            return
        self._start_worker("unmount", remote=remote, mount_point=str(safe_mp))

    def mount_google_accounts(self):
        self._start_worker("mount_google")

    def shutdown(self):
        stop_worker(self.worker, timeout_ms=1500)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        stop_worker(self.worker, timeout_ms=timeout_ms)
        return not is_worker_running(self.worker)
