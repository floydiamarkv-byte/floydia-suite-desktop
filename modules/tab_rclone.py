#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Cloud Mounts On-Demand (rclone VFS)
Controla las carpetas espejo en /mnt/nas_nfs/CLOUD/ gobernadas por SCRIPTS/cloud_mounts_ssot.json.
Solo descarga archivos bajo demanda (espejo de metadatos), nunca rsync masivo.
"""

import configparser
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from theme import (
    COLOR_BG_DARK, COLOR_BORDER, COLOR_DANGER, COLOR_PRIMARY_CYAN,
    COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker,
)
from modules.state_store import (
    atomic_read_json, atomic_write_json, sanitize_sensitive_text,
)

REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
AUTOSTART_DESKTOP = Path.home() / ".config" / "autostart" / "floydia-cloud-mounts.desktop"
DEFAULT_RCLONE_BIN = Path.home() / ".local" / "bin" / "rclone"
MOUNTS_BASE = Path("/mnt/nas_nfs/CLOUD")


from modules._paths import find_workspace_root


def _find_workspace_root() -> Path:
    env_ws = os.environ.get("FLOYDIA_WORKSPACE", "").strip()
    if env_ws and Path(env_ws).is_dir():
        return Path(env_ws)
    cur = Path(__file__).resolve()
    for parent in cur.parents:
        if (parent / "SCRIPTS" / "cloud_mounts_ssot.json").is_file():
            return parent
    return Path(find_workspace_root())


WORKSPACE_ROOT = _find_workspace_root()
SSOT_PATH = WORKSPACE_ROOT / "SCRIPTS" / "cloud_mounts_ssot.json"
CLOUD_SCRIPT = WORKSPACE_ROOT / "SCRIPTS" / "cloud_mounts.sh"
LOG_DIR = Path.home() / ".local" / "share" / "floydia" / "logs"

DEFAULT_SSOT: Dict[str, Any] = {
    "schema_version": 1,
    "base_dir": "/mnt/nas_nfs/CLOUD",
    "vfs_defaults": {
        "cache_mode": "writes",
        "cache_max_age": "1h",
        "cache_max_size": "2G",
        "dir_cache_time": "5m",
        "buffer_size": "16M",
        "drive_poll_interval": "1m",
    },
    "mounts": [],
}


def resolve_rclone_bin() -> Optional[str]:
    if DEFAULT_RCLONE_BIN.is_file() and os.access(DEFAULT_RCLONE_BIN, os.X_OK):
        return str(DEFAULT_RCLONE_BIN)
    return shutil.which("rclone")


def load_ssot() -> Dict[str, Any]:
    data = atomic_read_json(str(SSOT_PATH), default=DEFAULT_SSOT)
    if not isinstance(data, dict):
        return dict(DEFAULT_SSOT)
    data.setdefault("base_dir", "/mnt/nas_nfs/CLOUD")
    data.setdefault("vfs_defaults", dict(DEFAULT_SSOT["vfs_defaults"]))
    data.setdefault("mounts", [])
    return data


def save_ssot(data: Dict[str, Any]) -> bool:
    try:
        atomic_write_json(str(SSOT_PATH), data)
        return True
    except Exception:
        return False


def get_base_dir(ssot: Dict[str, Any]) -> Path:
    return Path(os.path.expanduser(str(ssot.get("base_dir", "/mnt/nas_nfs/CLOUD"))))


def _safe_mount_point(alias: str, base_dir: Optional[Path] = None) -> Optional[Path]:
    base = base_dir if base_dir is not None else MOUNTS_BASE
    name = (alias or "").strip()
    if not REMOTE_NAME_RE.match(name) or name in (".", ".."):
        return None
    base_real = Path(os.path.realpath(str(base)))
    cand_real = Path(os.path.realpath(str(base / name)))
    if not str(cand_real).startswith(str(base_real) + os.sep):
        return None
    return base / name


def _mount_one(remote: str, mount_point: Path, base_dir: Optional[Path] = None) -> str:
    base = base_dir if base_dir is not None else MOUNTS_BASE
    safe = _safe_mount_point(remote, base)
    base_real = Path(os.path.realpath(str(base)))
    mp_real = Path(os.path.realpath(str(mount_point)))
    if safe is None or not str(mp_real).startswith(str(base_real) + os.sep):
        return f"🛡 OUT_OF_SCOPE: {remote} -> {mount_point}"
    return _mount_entry(
        {"alias": remote, "remote": remote, "provider": "drive"},
        base,
        dict(DEFAULT_SSOT["vfs_defaults"]),
        list_rclone_remotes(),
    )


def list_rclone_remotes() -> Set[str]:
    rclone_bin = resolve_rclone_bin()
    if not rclone_bin:
        return set()
    try:
        proc = subprocess.run(
            [rclone_bin, "listremotes"],
            capture_output=True, text=True, timeout=5,
        )
        return {
            line.strip().rstrip(":")
            for line in proc.stdout.splitlines()
            if line.strip()
        }
    except Exception:
        return set()


RCLONE_CONF_PATH = Path.home() / ".config" / "rclone" / "rclone.conf"
SUPPORTED_CLOUD_TYPES = {"drive", "onedrive", "dropbox", "mega"}


def get_rclone_remotes_meta(conf_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Lee metadatos de remotes desde rclone.conf SIN exponer nunca token ni pass."""
    path = conf_path if conf_path is not None else RCLONE_CONF_PATH
    meta: Dict[str, Dict[str, Any]] = {}
    if not path.is_file():
        return meta
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(path, encoding="utf-8")
    except Exception:
        return meta
    aliases: Dict[str, str] = {}
    for section in cfg.sections():
        rtype = cfg[section].get("type", "").strip().lower()
        if rtype == "alias":
            raw_target = cfg[section].get("remote", "").strip()
            target = raw_target.split(":", 1)[0].strip()
            aliases[section] = target
            meta[section] = {"type": "alias", "authenticated": False, "target": target}
        else:
            has_token = bool(cfg[section].get("token", "").strip())
            has_pass = bool(cfg[section].get("pass", "").strip())
            meta[section] = {"type": rtype, "authenticated": has_token or has_pass}
    for name, target in aliases.items():
        if target in meta:
            meta[name]["authenticated"] = bool(meta[target].get("authenticated", False))
    return meta


def get_mounted_paths() -> Set[str]:
    mounted: Set[str] = set()
    try:
        for line in Path("/proc/mounts").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                mounted.add(parts[1])
    except Exception:
        pass
    return mounted


def is_path_healthy_mount(mp: str, proc_mounts: Set[str]) -> bool:
    if not mp or mp not in proc_mounts:
        return False
    try:
        os.stat(mp)
        return True
    except OSError:
        return False


def _unmount_path(target: Path) -> subprocess.CompletedProcess:
    umnt = shutil.which("fusermount3") or shutil.which("fusermount") or "umount"
    cmd = [umnt, "-u", str(target)] if "fusermount" in umnt else [umnt, str(target)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if proc.returncode != 0 and "fusermount" in umnt:
        proc = subprocess.run([umnt, "-u", "-z", str(target)], capture_output=True, text=True, timeout=10)
    return proc


def _mount_entry(entry: Dict[str, Any], base_dir: Path, vfs: Dict[str, Any], configured: Set[str]) -> str:
    alias = str(entry.get("alias", "")).strip()
    remote = str(entry.get("remote", "")).strip().rstrip(":")
    provider = str(entry.get("provider", "drive")).strip().lower()
    if not REMOTE_NAME_RE.match(remote):
        return f"🛡 {alias}: remote inválido"
    if remote not in configured:
        return f"🟡 {alias}: remote '{remote}:' pendiente de autorización OAuth"
    safe_mp = _safe_mount_point(alias, base_dir)
    if safe_mp is None:
        return f"🛡 {alias}: ruta de montaje fuera de ámbito"
    proc_mounts = get_mounted_paths()
    if is_path_healthy_mount(str(safe_mp), proc_mounts):
        return f"✓ {alias} ya está montado en {safe_mp}"

    rclone_bin = resolve_rclone_bin()
    if not rclone_bin:
        return "❌ No se encontró el binario de rclone"

    # Guarda anti-escritura local si el destino está bajo NAS
    mp_str = str(safe_mp)
    nas_root = ""
    if mp_str.startswith("/mnt/nas_nfs/"):
        nas_root = "/mnt/nas_nfs"
    elif mp_str.startswith("/mnt/nas/"):
        nas_root = "/mnt/nas"
    if nas_root and nas_root not in proc_mounts:
        return f"❌ NAS no montado en {nas_root} — abortado para no escribir en HP15"

    # Limpia mountpoint FUSE huérfano o desconectado si existiera (sin borrar archivos)
    if str(safe_mp) in proc_mounts:
        try:
            _unmount_path(safe_mp)
        except Exception:
            pass
    elif safe_mp.exists():
        try:
            list(os.scandir(safe_mp))
        except OSError:
            try:
                _unmount_path(safe_mp)
            except Exception:
                pass
    safe_mp.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"rclone-{alias.lower()}.log"

    cmd = [
        rclone_bin, "mount", f"{remote}:", str(safe_mp),
        "--vfs-cache-mode", str(vfs.get("cache_mode", "writes")),
        "--vfs-cache-max-age", str(vfs.get("cache_max_age", "1h")),
        "--vfs-cache-max-size", str(vfs.get("cache_max_size", "2G")),
        "--dir-cache-time", str(vfs.get("dir_cache_time", "5m")),
        "--buffer-size", str(vfs.get("buffer_size", "16M")),
        "--log-file", str(log_file),
        "--log-level", "NOTICE",
    ]
    if provider != "mega":
        cmd.extend(["--poll-interval", str(vfs.get("drive_poll_interval", "1m"))])

    try:
        import time
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        for _ in range(20):
            if is_path_healthy_mount(str(safe_mp), get_mounted_paths()):
                return f"✅ {alias} montado en {safe_mp} (on-demand VFS)"
            if proc.poll() is not None:
                return f"❌ {alias}: rclone terminó (código {proc.returncode}, ver {log_file})"
            time.sleep(0.4)
        return f"⚠ {alias}: no confirmó montaje en 8s (ver {log_file})"
    except Exception as exc:
        return f"❌ Error montando {alias}: {sanitize_sensitive_text(str(exc))}"


def _unmount_entry(entry: Dict[str, Any], base_dir: Path) -> str:
    alias = str(entry.get("alias", "")).strip()
    safe_mp = _safe_mount_point(alias, base_dir)
    if safe_mp is None:
        return f"🛡 {alias}: ruta de montaje fuera de ámbito"
    if str(safe_mp) not in get_mounted_paths():
        return f"· {alias} ya estaba desmontado"
    try:
        proc = _unmount_path(safe_mp)
        if proc.returncode == 0 or str(safe_mp) not in get_mounted_paths():
            return f"🛑 {alias} desmontado correctamente"
        err = sanitize_sensitive_text((proc.stderr or proc.stdout or "")[:140])
        return f"⚠ Error desmontando {alias}: {err}"
    except Exception as exc:
        return f"❌ Error desmontando {alias}: {sanitize_sensitive_text(str(exc))}"


def sync_autostart_desktop(ssot: Dict[str, Any]) -> None:
    any_auto = any(bool(m.get("autostart", False)) for m in ssot.get("mounts", []))
    if not any_auto:
        if AUTOSTART_DESKTOP.exists():
            try:
                AUTOSTART_DESKTOP.unlink()
            except OSError:
                pass
        return
    AUTOSTART_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=FloydIA Cloud Mounts On-Demand\n"
        "Comment=Automontaje VFS rclone gobernado por FloydIA Suite\n"
        f"Exec=bash {CLOUD_SCRIPT} autostart\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=10\n"
    )
    AUTOSTART_DESKTOP.write_text(content, encoding="utf-8")


class ToggleSwitch(QCheckBox):
    """Switch visual ON/OFF estilo pill pintado con QPainter."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(48, 26)
        self.setText("")

    def sizeHint(self) -> QSize:
        return QSize(48, 26)

    def hitButton(self, pos) -> bool:
        return self.contentsRect().contains(pos)

    def paintEvent(self, event) -> None:
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 2, self.width() - 2, self.height() - 4)
        radius = rect.height() / 2.0

        if not self.isEnabled():
            bg = QColor("#1E293B")
            knob = QColor("#475569")
        elif self.isChecked():
            bg = QColor(COLOR_SUCCESS)
            knob = QColor("#F8FAFC")
        else:
            bg = QColor("#334155")
            knob = QColor("#CBD5E1")

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.fillPath(path, bg)

        margin = 3.0
        knob_d = rect.height() - 2 * margin
        x = rect.right() - margin - knob_d if self.isChecked() else rect.left() + margin
        knob_rect = QRectF(x, rect.top() + margin, knob_d, knob_d)
        p.setBrush(knob)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(knob_rect)
        p.end()


class RcloneActionWorker(CancellableThread):
    finished_action = pyqtSignal(dict, list, list, str)

    def __init__(self, action: str = "refresh", target_alias: str = "", parent=None):
        super().__init__(parent)
        self.action = action
        self.target_alias = target_alias

    def run(self):
        if self.is_cancelled() or sys.is_finalizing():
            return
        ssot = load_ssot()
        base_dir = get_base_dir(ssot)
        vfs = ssot.get("vfs_defaults", {})
        mounts: List[Dict[str, Any]] = list(ssot.get("mounts", []))
        configured = list_rclone_remotes()
        msg = ""

        if self.action == "mount":
            entry = next((m for m in mounts if m.get("alias") == self.target_alias), None)
            msg = _mount_entry(entry, base_dir, vfs, configured) if entry else f"❌ Alias desconocido: {self.target_alias}"
        elif self.action == "unmount":
            entry = next((m for m in mounts if m.get("alias") == self.target_alias), None)
            msg = _unmount_entry(entry, base_dir) if entry else f"❌ Alias desconocido: {self.target_alias}"
        elif self.action == "mount_all":
            msgs: List[str] = []
            for entry in mounts:
                if self.is_cancelled() or sys.is_finalizing():
                    return
                if entry.get("primary") and entry.get("remote") in configured:
                    msgs.append(_mount_entry(entry, base_dir, vfs, configured))
            msg = " · ".join(msgs) if msgs else "ℹ No hay cuentas principales configuradas para montar."
        elif self.action == "unmount_all":
            msgs = []
            mounted_now = get_mounted_paths()
            for entry in mounts:
                if self.is_cancelled() or sys.is_finalizing():
                    return
                mp = _safe_mount_point(str(entry.get("alias", "")), base_dir)
                if mp is not None and str(mp) in mounted_now:
                    msgs.append(_unmount_entry(entry, base_dir))
            msg = " · ".join(msgs) if msgs else "ℹ No había carpetas montadas."

        if self.is_cancelled() or sys.is_finalizing():
            return
        mounted_set = get_mounted_paths()
        mounted_after = sorted(mounted_set)
        if not msg:
            cnt_mnt = 0
            cnt_auth_ok = 0
            cnt_pend = 0
            ssot_remotes = {str(e.get("remote", "")).strip().rstrip(":") for e in mounts}
            meta = get_rclone_remotes_meta()
            for entry in mounts:
                rem = str(entry.get("remote", "")).strip().rstrip(":")
                mp = _safe_mount_point(str(entry.get("alias", "")), base_dir)
                if mp is not None and is_path_healthy_mount(str(mp), mounted_set):
                    cnt_mnt += 1
                elif rem in configured:
                    cnt_auth_ok += 1
                else:
                    cnt_pend += 1
            extra_auth = sum(
                1
                for rname, info in meta.items()
                if rname not in ssot_remotes
                and info.get("authenticated")
                and info.get("type") in SUPPORTED_CLOUD_TYPES
            )
            msg = (
                f"Base: {base_dir} · Montadas: {cnt_mnt}/{len(mounts)} · "
                f"OAuth OK: {cnt_mnt + cnt_auth_ok} · Pendientes OAuth: {cnt_pend} · "
                f"Extras en rclone.conf: {extra_auth}"
            )
        if not self.is_cancelled() and not sys.is_finalizing():
            self.finished_action.emit(ssot, sorted(configured), mounted_after, msg)


class TabRclone(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[RcloneActionWorker] = None
        self._ssot: Dict[str, Any] = load_ssot()
        self.init_ui()
        self.refresh_remotes()

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("☁ Cloud Mounts On-Demand (Mega & Google Drive · VFS)")
        title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        top.addWidget(title)
        top.addStretch()

        master_box = QFrame()
        master_box.setStyleSheet(
            f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; border-radius: 6px;"
        )
        m_lay = QHBoxLayout(master_box)
        m_lay.setContentsMargins(10, 4, 10, 4)
        m_lay.setSpacing(8)
        lbl_master = QLabel("Switch Maestro:")
        lbl_master.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")
        m_lay.addWidget(lbl_master)
        self.master_switch = ToggleSwitch()
        self.master_switch.setToolTip("Montar o desmontar todas las cuentas principales configuradas")
        self.master_switch.toggled.connect(self._on_master_toggled)
        m_lay.addWidget(self.master_switch)
        top.addWidget(master_box)

        self.btn_ref = QPushButton("↻ Refrescar")
        self.btn_ref.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ref.clicked.connect(self.refresh_remotes)
        top.addWidget(self.btn_ref)
        lay.addLayout(top)

        base_dir = get_base_dir(self._ssot)
        vfs = self._ssot.get("vfs_defaults", {})
        self.lbl_info = QLabel(
            f"Carpeta base: {base_dir} · Solo espejo de metadatos "
            f"(descarga bajo demanda al abrir) · Caché VFS: {vfs.get('cache_mode', 'writes')} "
            f"(máx {vfs.get('cache_max_size', '2G')} / {vfs.get('cache_max_age', '1h')})"
        )
        self.lbl_info.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        self.lbl_info.setWordWrap(True)
        lay.addWidget(self.lbl_info)

        self.tbl = QTableWidget(0, 6)
        self.tbl.setHorizontalHeaderLabels([
            "Carpeta / Cuenta", "Remote rclone", "Estado",
            "Switch ON/OFF", "Auto-inicio", "Acciones",
        ])
        header = self.tbl.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(44)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.setMinimumHeight(340)
        lay.addWidget(self.tbl)

        self.lbl_hint = QLabel(
            f"SSOT compartido: {SSOT_PATH} · Script CLI: bash {CLOUD_SCRIPT} status"
        )
        self.lbl_hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        lay.addWidget(self.lbl_hint)

    def _set_busy(self, busy: bool) -> None:
        self.btn_ref.setEnabled(not busy)
        self.master_switch.setEnabled(not busy)

    def _start_worker(self, action: str, target_alias: str = "") -> None:
        if is_worker_running(self.worker):
            return
        self._set_busy(True)
        self.worker = RcloneActionWorker(action=action, target_alias=target_alias, parent=self)
        self.worker.finished_action.connect(self._on_worker_done)
        self.worker.start()

    def _on_master_toggled(self, checked: bool) -> None:
        self._start_worker("mount_all" if checked else "unmount_all")

    def _on_row_switch(self, alias: str, checked: bool) -> None:
        self._start_worker("mount" if checked else "unmount", target_alias=alias)

    def _on_autostart_toggled(self, alias: str, checked: bool) -> None:
        ssot = load_ssot()
        changed = False
        for m in ssot.get("mounts", []):
            if m.get("alias") == alias:
                m["autostart"] = bool(checked)
                changed = True
                break
        if changed:
            save_ssot(ssot)
            sync_autostart_desktop(ssot)
            self._ssot = ssot
            state = "activado" if checked else "desactivado"
            self.lbl_info.setText(f"⚙ Auto-inicio {state} para {alias} (SSOT actualizado).")

    def _copy_oauth_cmd(self, alias: str, remote: str, account: str) -> None:
        cmd = f"rclone config create {remote} drive config_is_local=false"
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(cmd)
        self.lbl_info.setText(
            f"🔑 Comando copiado para {alias} ({account}): {cmd} — "
            "abre la URL en el perfil de Chrome correspondiente."
        )

    def _register_in_ssot(self, remote: str, provider: str) -> None:
        clean_remote = (remote or "").strip().rstrip(":")
        if not REMOTE_NAME_RE.match(clean_remote):
            self.lbl_info.setText(f"🛡 Remote inválido para SSOT: {clean_remote}")
            return
        ssot = load_ssot()
        mounts = list(ssot.get("mounts", []))
        if any(str(m.get("remote", "")).strip().rstrip(":") == clean_remote for m in mounts):
            self.lbl_info.setText(f"ℹ Remote '{clean_remote}:' ya estaba registrado en SSOT.")
            return
        alias = clean_remote
        existing_aliases = {str(m.get("alias", "")).strip() for m in mounts}
        if alias in existing_aliases:
            alias = f"{clean_remote}_cloud"
        if not REMOTE_NAME_RE.match(alias):
            self.lbl_info.setText(f"🛡 Alias inválido para SSOT: {alias}")
            return
        mounts.append({
            "alias": alias,
            "account": f"Detectado en rclone.conf ({provider})",
            "remote": clean_remote,
            "provider": provider if provider in SUPPORTED_CLOUD_TYPES else "drive",
            "primary": False,
            "autostart": False,
        })
        ssot["mounts"] = mounts
        if save_ssot(ssot):
            self._ssot = ssot
            self.lbl_info.setText(f"✅ Remote '{clean_remote}:' registrado en SSOT como '{alias}'.")
            self.refresh_remotes()
        else:
            self.lbl_info.setText(f"❌ No se pudo guardar SSOT para '{clean_remote}:'.")

    def _open_folder(self, mp: str) -> None:
        try:
            subprocess.Popen(
                ["xdg-open", mp],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            self.lbl_info.setText(f"❌ No se pudo abrir {mp}: {sanitize_sensitive_text(str(exc))}")

    def _center_widget(self, widget: QWidget) -> QWidget:
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(6, 2, 6, 2)
        wl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        wl.addWidget(widget)
        return wrap

    def _on_worker_done(self, ssot: dict, configured_list: list, mounted_list: list, status_msg: str) -> None:
        self._ssot = ssot
        self._set_busy(False)
        base_dir = get_base_dir(ssot)
        configured = set(configured_list)
        mounted = set(mounted_list)
        mounts: List[Dict[str, Any]] = list(ssot.get("mounts", []))
        meta = get_rclone_remotes_meta()
        ssot_remotes = {str(m.get("remote", "")).strip().rstrip(":") for m in mounts}
        extra_remotes = [
            (rname, info)
            for rname, info in sorted(meta.items())
            if rname not in ssot_remotes
            and info.get("authenticated")
            and info.get("type") in SUPPORTED_CLOUD_TYPES
            and REMOTE_NAME_RE.match(rname)
        ]

        self.tbl.setRowCount(len(mounts) + len(extra_remotes))
        primary_configured = 0
        primary_mounted = 0

        for r, entry in enumerate(mounts):
            alias = str(entry.get("alias", "")).strip()
            account = str(entry.get("account", "")).strip()
            remote = str(entry.get("remote", "")).strip().rstrip(":")
            is_primary = bool(entry.get("primary", False))
            is_auto = bool(entry.get("autostart", False))
            is_cfg = remote in configured
            is_auth = bool(meta.get(remote, {}).get("authenticated", is_cfg))
            safe_mp = _safe_mount_point(alias, base_dir)
            mp = str(safe_mp) if safe_mp is not None else ""
            is_stale = bool(mp and mp in mounted and not is_path_healthy_mount(mp, mounted))
            is_mnt = bool(mp and is_path_healthy_mount(mp, mounted))

            if is_primary and is_cfg:
                primary_configured += 1
                if is_mnt:
                    primary_mounted += 1

            label_text = f"{alias}\n{account}"
            item_name = QTableWidgetItem(label_text)
            item_name.setToolTip(mp or alias)
            self.tbl.setItem(r, 0, item_name)

            item_rem = QTableWidgetItem(f"{remote}:")
            item_rem.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 1, item_rem)

            if is_mnt:
                st_text, st_color = "🟢 MONTADO", COLOR_SUCCESS
            elif is_stale:
                st_text, st_color = "🟠 DESCONECTADO", COLOR_WARNING
            elif not is_cfg or (remote in meta and not is_auth):
                st_text, st_color = "🟡 PENDIENTE OAUTH", COLOR_WARNING
            else:
                st_text, st_color = "✅ OAUTH OK · DESMONTADO", COLOR_PRIMARY_CYAN
            st = QTableWidgetItem(st_text)
            st.setForeground(QColor(st_color))
            st.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 2, st)

            sw = ToggleSwitch()
            sw.blockSignals(True)
            sw.setChecked(is_mnt)
            sw.blockSignals(False)
            sw.setEnabled(is_cfg and is_auth and safe_mp is not None)
            sw.setToolTip(
                f"Montar/desmontar {mp}" if (is_cfg and is_auth) else f"Requiere autorizar remote '{remote}:'"
            )
            sw.toggled.connect(lambda checked, a=alias: self._on_row_switch(a, checked))
            self.tbl.setCellWidget(r, 3, self._center_widget(sw))

            chk_auto = QCheckBox()
            chk_auto.blockSignals(True)
            chk_auto.setChecked(is_auto)
            chk_auto.blockSignals(False)
            chk_auto.setToolTip("Montar automáticamente al iniciar sesión")
            chk_auto.toggled.connect(lambda checked, a=alias: self._on_autostart_toggled(a, checked))
            self.tbl.setCellWidget(r, 4, self._center_widget(chk_auto))

            if is_cfg and is_auth:
                btn_act = QPushButton("↗ Abrir")
                btn_act.setEnabled(is_mnt)
                btn_act.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_act.clicked.connect(lambda checked, path=mp: self._open_folder(path))
            else:
                btn_act = QPushButton("🔑 Copiar OAuth")
                btn_act.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_act.clicked.connect(
                    lambda checked, a=alias, rem=remote, acc=account: self._copy_oauth_cmd(a, rem, acc)
                )
            self.tbl.setCellWidget(r, 5, self._center_widget(btn_act))

        for offset, (rname, info) in enumerate(extra_remotes):
            r = len(mounts) + offset
            rtype = str(info.get("type", "drive"))
            item_name = QTableWidgetItem(f"{rname}\nDetectado en rclone.conf ({rtype})")
            item_name.setToolTip(f"Remote autenticado no listado en {SSOT_PATH}")
            self.tbl.setItem(r, 0, item_name)

            item_rem = QTableWidgetItem(f"{rname}:")
            item_rem.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 1, item_rem)

            st = QTableWidgetItem("🔵 OAUTH OK (NO EN SSOT)")
            st.setForeground(QColor(COLOR_PRIMARY_CYAN))
            st.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 2, st)

            sw = ToggleSwitch()
            sw.setEnabled(False)
            sw.setToolTip("Registra primero este remote en SSOT para habilitar montaje")
            self.tbl.setCellWidget(r, 3, self._center_widget(sw))

            chk_auto = QCheckBox()
            chk_auto.setEnabled(False)
            self.tbl.setCellWidget(r, 4, self._center_widget(chk_auto))

            btn_reg = QPushButton("➕ Registrar en SSOT")
            btn_reg.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_reg.clicked.connect(
                lambda checked, rem=rname, prov=rtype: self._register_in_ssot(rem, prov)
            )
            self.tbl.setCellWidget(r, 5, self._center_widget(btn_reg))

        self.master_switch.blockSignals(True)
        self.master_switch.setChecked(primary_configured > 0 and primary_mounted == primary_configured)
        self.master_switch.blockSignals(False)
        self.master_switch.setEnabled(primary_configured > 0)

        self.lbl_info.setText(status_msg)

    def refresh_remotes(self):
        self._start_worker("refresh")

    def shutdown(self):
        stop_worker(self.worker, timeout_ms=1500)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        stop_worker(self.worker, timeout_ms=timeout_ms)
        return not is_worker_running(self.worker)
