#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Cloud Mounts On-Demand (rclone VFS)
Controla las carpetas espejo en /mnt/nas_nfs/CLOUD/ gobernadas por SCRIPTS/cloud_mounts_ssot.json.
Solo descarga archivos bajo demanda (espejo de metadatos), nunca rsync masivo.
"""

import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QFileDialog, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox, QProgressBar, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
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
_DETACHED_WORKERS: List[Any] = []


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
QUOTA_CACHE_TTL_SEC = 30.0
AUTO_REFRESH_INTERVAL_MS = 60_000
_QUOTA_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _format_bytes_human(num: Optional[int]) -> str:
    """Formatea bytes en unidades legibles (KiB, MiB, GiB, TiB)."""
    if num is None or num < 0:
        return "N/D"
    val = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if val < 1024.0 or unit == "PiB":
            if unit == "B":
                return f"{int(val)} {unit}"
            return f"{val:.1f} {unit}" if val < 100 else f"{val:.0f} {unit}"
        val /= 1024.0
    return "N/D"


def _unavailable_quota() -> Dict[str, Any]:
    return {
        "available": False,
        "total": None,
        "used": None,
        "free": None,
        "pct": None,
        "level": "na",
        "label": "N/D",
    }


def parse_rclone_about(raw: str) -> Optional[Dict[str, Any]]:
    """Parsea la salida JSON de `rclone about --json` con umbrales 80% / 95%."""
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    total = data.get("total")
    used = data.get("used")
    free = data.get("free")
    if total is None and used is None and free is None:
        return None
    try:
        total_i = int(total) if total is not None else None
        used_i = int(used) if used is not None else None
        free_i = int(free) if free is not None else None
    except (TypeError, ValueError):
        return None
    if used_i is None and total_i is not None and free_i is not None:
        used_i = max(0, total_i - free_i)
    if free_i is None and total_i is not None and used_i is not None:
        free_i = max(0, total_i - used_i)
    if total_i is not None and total_i > 0 and used_i is not None:
        pct = round(max(0.0, min(100.0, (used_i / total_i) * 100.0)), 1)
        if pct >= 95.0:
            level = "crit"
        elif pct >= 80.0:
            level = "warn"
        else:
            level = "ok"
        label = f"{_format_bytes_human(used_i)} / {_format_bytes_human(total_i)} ({pct:.1f}%)"
    else:
        pct = None
        level = "na"
        label = _format_bytes_human(used_i) if used_i is not None else "N/D"
    return {
        "available": True,
        "total": total_i,
        "used": used_i,
        "free": free_i,
        "pct": pct,
        "level": level,
        "label": label,
    }


def _statvfs_quota(mount_point: Path) -> Optional[Dict[str, Any]]:
    """Fallback vía statvfs cuando el punto de montaje FUSE está activo."""
    try:
        st = os.statvfs(str(mount_point))
        total = int(st.f_blocks * st.f_frsize)
        free = int(st.f_bavail * st.f_frsize)
        if total <= 0:
            return None
        used = max(0, total - free)
        return parse_rclone_about(json.dumps({"total": total, "used": used, "free": free}))
    except Exception:
        return None


def clear_quota_cache() -> None:
    _QUOTA_CACHE.clear()


def get_remote_quota(
    remote: str,
    mount_point: Optional[Path] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Obtiene cuota/espacio de un remote con caché TTL (>=30s) y fallback statvfs / N/D."""
    clean_remote = (remote or "").strip().rstrip(":")
    if not clean_remote or not REMOTE_NAME_RE.match(clean_remote):
        return _unavailable_quota()
    now = time.monotonic()
    if not force:
        cached = _QUOTA_CACHE.get(clean_remote)
        if cached and (now - cached[0]) < QUOTA_CACHE_TTL_SEC:
            return dict(cached[1])

    result: Optional[Dict[str, Any]] = None
    rclone_bin = resolve_rclone_bin()
    if rclone_bin:
        try:
            proc = subprocess.run(
                [rclone_bin, "about", f"{clean_remote}:", "--json"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0:
                result = parse_rclone_about(proc.stdout)
        except Exception:
            result = None

    if result is None and mount_point is not None:
        if is_path_healthy_mount(str(mount_point), get_mounted_paths()):
            result = _statvfs_quota(mount_point)

    final_q = result if result is not None else _unavailable_quota()
    _QUOTA_CACHE[clean_remote] = (now, dict(final_q))
    return final_q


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
    finished_action = pyqtSignal(dict, list, list, dict, str)

    def __init__(
        self,
        action: str = "refresh",
        target_alias: str = "",
        extra_path: str = "",
        force_quota: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.action = action
        self.target_alias = target_alias
        self.extra_path = extra_path
        self.force_quota = force_quota

    def _find_entry(self, mounts: List[Dict[str, Any]], alias: str) -> Optional[Dict[str, Any]]:
        return next((m for m in mounts if m.get("alias") == alias), None)

    def run(self):
        if self.is_cancelled() or sys.is_finalizing():
            return
        ssot = load_ssot()
        base_dir = get_base_dir(ssot)
        vfs = ssot.get("vfs_defaults", {})
        mounts: List[Dict[str, Any]] = list(ssot.get("mounts", []))
        configured = list_rclone_remotes()
        rclone_bin = resolve_rclone_bin()
        msg = ""

        if self.action == "mount":
            entry = self._find_entry(mounts, self.target_alias)
            msg = _mount_entry(entry, base_dir, vfs, configured) if entry else f"❌ Alias desconocido: {self.target_alias}"
        elif self.action == "unmount":
            entry = self._find_entry(mounts, self.target_alias)
            msg = _unmount_entry(entry, base_dir) if entry else f"❌ Alias desconocido: {self.target_alias}"
        elif self.action == "remount":
            entry = self._find_entry(mounts, self.target_alias)
            if entry:
                _unmount_entry(entry, base_dir)
                msg = _mount_entry(entry, base_dir, vfs, configured)
            else:
                msg = f"❌ Alias desconocido: {self.target_alias}"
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
        elif self.action == "copy":
            entry = self._find_entry(mounts, self.target_alias)
            remote = str(entry.get("remote", "")).strip().rstrip(":") if entry else ""
            if not entry or not REMOTE_NAME_RE.match(remote):
                msg = f"❌ Remote inválido para copy: {self.target_alias}"
            elif not rclone_bin:
                msg = "❌ Binario rclone no encontrado"
            elif not self.extra_path or not os.path.exists(self.extra_path):
                msg = "❌ Ruta de origen inexistente para subir"
            else:
                try:
                    proc = subprocess.run(
                        [rclone_bin, "copy", self.extra_path, f"{remote}:"],
                        capture_output=True, text=True, timeout=18,
                    )
                    if proc.returncode == 0:
                        msg = f"✅ Subida completada hacia {remote}: ({os.path.basename(self.extra_path)})"
                    else:
                        err = sanitize_sensitive_text((proc.stderr or proc.stdout or "")[:180])
                        msg = f"❌ Error en rclone copy ({remote}:): {err}"
                except subprocess.TimeoutExpired:
                    msg = f"⚠ rclone copy hacia {remote}: superó 18s (timeout)"
                except Exception as exc:
                    msg = f"❌ Error en rclone copy: {sanitize_sensitive_text(str(exc))}"
        elif self.action == "check":
            entry = self._find_entry(mounts, self.target_alias)
            remote = str(entry.get("remote", "")).strip().rstrip(":") if entry else ""
            if not entry or not REMOTE_NAME_RE.match(remote):
                msg = f"❌ Remote inválido para check: {self.target_alias}"
            elif not rclone_bin:
                msg = "❌ Binario rclone no encontrado"
            elif not self.extra_path or not os.path.isdir(self.extra_path):
                msg = "❌ Selecciona una carpeta local válida para comprobar diferencias"
            else:
                try:
                    proc = subprocess.run(
                        [rclone_bin, "check", "--one-way", self.extra_path, f"{remote}:"],
                        capture_output=True, text=True, timeout=18,
                    )
                    out_s = sanitize_sensitive_text((proc.stderr or proc.stdout or "").strip()[:200])
                    if proc.returncode == 0:
                        msg = f"✅ Verificación OK ({remote}: sin diferencias con {os.path.basename(self.extra_path)})"
                    else:
                        msg = f"⚠ Diferencias en {remote}: {out_s or f'código {proc.returncode}'}"
                except subprocess.TimeoutExpired:
                    msg = f"⚠ rclone check ({remote}:) superó 18s (timeout)"
                except Exception as exc:
                    msg = f"❌ Error en rclone check: {sanitize_sensitive_text(str(exc))}"
        elif self.action == "reconnect":
            entry = self._find_entry(mounts, self.target_alias)
            remote = str(entry.get("remote", "")).strip().rstrip(":") if entry else ""
            if not entry or not REMOTE_NAME_RE.match(remote):
                msg = f"❌ Remote inválido para renovar OAuth: {self.target_alias}"
            elif not rclone_bin:
                msg = "❌ Binario rclone no encontrado"
            else:
                try:
                    proc = subprocess.run(
                        [rclone_bin, "config", "reconnect", f"{remote}:"],
                        input="\n",
                        capture_output=True, text=True, timeout=18,
                    )
                    out_s = sanitize_sensitive_text((proc.stderr or proc.stdout or "").strip()[:180])
                    if proc.returncode == 0:
                        msg = f"✅ OAuth renovado para {remote}:"
                    else:
                        msg = f"⚠ OAuth ({remote}:) requiere terminal interactiva: {out_s}"
                except subprocess.TimeoutExpired:
                    msg = f"ℹ OAuth ({remote}:) esperando navegador — usa 'rclone config reconnect {remote}:' en terminal"
                except Exception as exc:
                    msg = f"❌ Error renovando OAuth: {sanitize_sensitive_text(str(exc))}"
        elif self.action == "cleanup":
            entry = self._find_entry(mounts, self.target_alias)
            remote = str(entry.get("remote", "")).strip().rstrip(":") if entry else ""
            if not entry or not REMOTE_NAME_RE.match(remote):
                msg = f"❌ Remote inválido para cleanup: {self.target_alias}"
            elif not rclone_bin:
                msg = "❌ Binario rclone no encontrado"
            else:
                try:
                    proc = subprocess.run(
                        [rclone_bin, "cleanup", f"{remote}:"],
                        capture_output=True, text=True, timeout=18,
                    )
                    if proc.returncode == 0:
                        msg = f"🧹 Papelera/caché limpiada en {remote}:"
                    else:
                        err = sanitize_sensitive_text((proc.stderr or proc.stdout or "")[:180])
                        msg = f"⚠ Error en rclone cleanup ({remote}:): {err}"
                except subprocess.TimeoutExpired:
                    msg = f"⚠ rclone cleanup ({remote}:) superó 18s (timeout)"
                except Exception as exc:
                    msg = f"❌ Error en rclone cleanup: {sanitize_sensitive_text(str(exc))}"

        if self.is_cancelled() or sys.is_finalizing():
            return
        mounted_set = get_mounted_paths()
        mounted_after = sorted(mounted_set)

        quotas: Dict[str, Dict[str, Any]] = {}
        meta = get_rclone_remotes_meta()
        for entry in mounts:
            if self.is_cancelled() or sys.is_finalizing():
                return
            alias = str(entry.get("alias", "")).strip()
            rem = str(entry.get("remote", "")).strip().rstrip(":")
            if not rem or rem not in configured:
                quotas[alias] = _unavailable_quota()
                continue
            is_auth = bool(meta.get(rem, {}).get("authenticated", True))
            if not is_auth:
                quotas[alias] = _unavailable_quota()
                continue
            force_this = self.force_quota or (
                self.action in ("refresh_quota", "cleanup", "copy", "mount", "remount")
                and (not self.target_alias or self.target_alias == alias)
            )
            mp = _safe_mount_point(alias, base_dir)
            quotas[alias] = get_remote_quota(rem, mount_point=mp, force=force_this)

        if not msg:
            cnt_mnt = 0
            cnt_auth_ok = 0
            cnt_pend = 0
            ssot_remotes = {str(e.get("remote", "")).strip().rstrip(":") for e in mounts}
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
            self.finished_action.emit(ssot, sorted(configured), mounted_after, quotas, msg)


NET_DISK_REFRESH_MS = 3000
_NET_FS_TYPES = {"nfs", "nfs4", "cifs", "smb3", "sshfs", "fuse.rclone"}
_SKIP_MOUNT_SUBSTRS = ("/run/user", "/sys/", "/proc/", "gvfs", "/portal", "/doc", "AppImage", "/tmp/.mount_")


def parse_proc_mounts_network(mounts_text: str) -> List[Dict[str, str]]:
    """Detecta montajes de red/cloud (NFS, CIFS/SMB, SSHFS, rclone) desde /proc/mounts."""
    out: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for raw in (mounts_text or "").splitlines():
        parts = raw.split()
        if len(parts) < 3:
            continue
        src, dst, fstype = parts[0], parts[1], parts[2]
        if fstype.lower() not in _NET_FS_TYPES:
            continue
        if any(s in dst for s in _SKIP_MOUNT_SUBSTRS) or any(s in src for s in _SKIP_MOUNT_SUBSTRS):
            continue
        if dst in seen:
            continue
        seen.add(dst)
        out.append({"source": src, "mountpoint": dst, "fstype": fstype})
    return sorted(out, key=lambda x: (x["fstype"], x["mountpoint"]))


def parse_nfs_mountstats_bytes(mountstats_text: str) -> Dict[str, Tuple[int, int]]:
    """Extrae (normal_read_bytes, normal_write_bytes) por montaje NFS desde /proc/self/mountstats."""
    out: Dict[str, Tuple[int, int]] = {}
    current_mp: Optional[str] = None
    for raw in (mountstats_text or "").splitlines():
        if raw.startswith("device "):
            m = re.match(r"^device\s+\S+\s+mounted on\s+(\S+)\s+with fstype\s+(nfs4?|nfs)\b", raw)
            current_mp = m.group(1) if m else None
            continue
        if current_mp and raw.strip().startswith("bytes:"):
            nums = raw.strip().split()[1:]
            if len(nums) >= 2:
                try:
                    # bytes: normal_read normal_write direct_read direct_write server_read server_write ...
                    r_bytes = int(nums[0])
                    w_bytes = int(nums[1])
                    if len(nums) >= 4:
                        r_bytes += int(nums[2])
                        w_bytes += int(nums[3])
                    out[current_mp] = (r_bytes, w_bytes)
                except ValueError:
                    pass
            current_mp = None
    return out


def parse_cifs_stats(cifs_text: str) -> Dict[str, Any]:
    """Extrae contadores agregados SMB/VFS desde /proc/fs/cifs/Stats."""
    info: Dict[str, Any] = {"vfs_ops": 0, "in_flight": 0, "shares": 0, "reconnects": 0}
    if not cifs_text:
        return info
    m_vfs = re.search(r"Total vfs operations:\s*(\d+)", cifs_text)
    if m_vfs:
        info["vfs_ops"] = int(m_vfs.group(1))
    m_if = re.search(r"Max requests in flight:\s*(\d+)", cifs_text)
    if m_if:
        info["in_flight"] = int(m_if.group(1))
    m_sh = re.search(r"Share \(unique mount targets\):\s*(\d+)", cifs_text)
    if m_sh:
        info["shares"] = int(m_sh.group(1))
    m_rc = re.search(r"(\d+)\s+share reconnects", cifs_text)
    if m_rc:
        info["reconnects"] = int(m_rc.group(1))
    return info


def compute_io_rates(
    prev_bytes: Tuple[int, int],
    curr_bytes: Tuple[int, int],
    dt_s: float,
) -> Tuple[float, float]:
    """Calcula (read_bps, write_bps) >= 0. Tolera reinicio de contador o dt_s <= 0."""
    if dt_s <= 0:
        return (0.0, 0.0)
    dr = curr_bytes[0] - prev_bytes[0]
    dw = curr_bytes[1] - prev_bytes[1]
    r_bps = (dr / dt_s) if dr >= 0 else 0.0
    w_bps = (dw / dt_s) if dw >= 0 else 0.0
    return (r_bps, w_bps)


def format_speed(bps: float) -> str:
    """Formatea bytes/s a cadena legible (B/s, KB/s, MB/s, GB/s)."""
    val = max(0.0, float(bps))
    if val < 1024.0:
        return f"{val:.0f} B/s"
    if val < 1024.0 * 1024.0:
        return f"{val / 1024.0:.1f} KB/s"
    if val < 1024.0 * 1024.0 * 1024.0:
        return f"{val / (1024.0 * 1024.0):.2f} MB/s"
    return f"{val / (1024.0 * 1024.0 * 1024.0):.2f} GB/s"


def _format_bytes_short(num: int) -> str:
    val = max(0.0, float(num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{val:.0f} B"
        val /= 1024.0
    return f"{val:.1f} TB"


class NetworkDiskProbeWorker(CancellableThread):
    """Lee contadores del kernel (NO lista archivos) para discos NFS/SMB/rclone."""

    probed = pyqtSignal(list, dict, float)

    def run(self):
        try:
            ts = time.monotonic()
            mounts_txt = ""
            mountstats_txt = ""
            cifs_txt = ""
            try:
                with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
                    mounts_txt = fh.read()
            except OSError:
                pass
            if self.is_cancelled():
                return
            try:
                with open("/proc/self/mountstats", "r", encoding="utf-8", errors="replace") as fh:
                    mountstats_txt = fh.read()
            except OSError:
                pass
            if self.is_cancelled():
                return
            cifs_path = Path("/proc/fs/cifs/Stats")
            if cifs_path.is_file():
                try:
                    cifs_txt = cifs_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass

            mounts = parse_proc_mounts_network(mounts_txt)
            nfs_bytes = parse_nfs_mountstats_bytes(mountstats_txt)
            cifs_info = parse_cifs_stats(cifs_txt)

            rows: List[Dict[str, Any]] = []
            for m in mounts:
                if self.is_cancelled():
                    return
                mp = m["mountpoint"]
                fstype = m["fstype"]
                r_b, w_b = nfs_bytes.get(mp, (0, 0))
                has_byte_counters = mp in nfs_bytes
                space_txt = "N/D"
                state_txt = "MONTADO"
                try:
                    st = os.statvfs(mp)
                    total = st.f_blocks * st.f_frsize
                    avail = st.f_bavail * st.f_frsize
                    if total > 0:
                        used = max(0, total - avail)
                        pct = (used / total) * 100.0
                        space_txt = f"{_format_bytes_short(used)} / {_format_bytes_short(total)} ({pct:.0f}%)"
                except OSError:
                    state_txt = "ERROR"
                rows.append({
                    "mountpoint": mp,
                    "fstype": fstype,
                    "source": m["source"],
                    "state": state_txt,
                    "read_bytes": r_b,
                    "write_bytes": w_b,
                    "has_byte_counters": has_byte_counters,
                    "space": space_txt,
                })
            if not self.is_cancelled():
                self.probed.emit(rows, cifs_info, ts)
        except Exception:
            if not self.is_cancelled():
                self.probed.emit([], {}, time.monotonic())


class TabRclone(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[RcloneActionWorker] = None
        self.net_worker: Optional[NetworkDiskProbeWorker] = None
        self._zombie_workers: List[CancellableThread] = []
        self._ssot: Dict[str, Any] = load_ssot()
        self._activity_state: Dict[str, Dict[str, str]] = {}
        self._active_action: str = ""
        self._active_alias: str = ""
        self._prev_net_bytes: Dict[str, Tuple[int, int]] = {}
        self._prev_net_ts: float = 0.0
        self._prev_cifs_ops: int = 0
        self.init_ui()
        self.refresh_remotes()
        self.refresh_net_disks()
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self._on_auto_refresh)
        self.refresh_timer.start(AUTO_REFRESH_INTERVAL_MS)
        self.net_timer = QTimer(self)
        self.net_timer.timeout.connect(self._on_net_timer)
        self.net_timer.start(NET_DISK_REFRESH_MS)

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
        self.btn_ref.clicked.connect(lambda: self.refresh_remotes(force_quota=True))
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

        self.tbl = QTableWidget(0, 8)
        self.tbl.setHorizontalHeaderLabels([
            "Carpeta / Cuenta", "Remote rclone", "Estado",
            "Switch ON/OFF", "Auto-inicio", "Acciones",
            "Espacio", "Actividad",
        ])
        header = self.tbl.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.setColumnWidth(6, 170)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(54)
        self.tbl.setWordWrap(True)
        self.tbl.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl.setMinimumHeight(220)
        lay.addWidget(self.tbl)

        ops_bar = QHBoxLayout()
        ops_bar.setSpacing(6)
        ops_lbl = QLabel("Operaciones:")
        ops_lbl.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px; font-weight: 600;")
        ops_bar.addWidget(ops_lbl)

        self.btn_op_mount = QPushButton("Montar")
        self.btn_op_unmount = QPushButton("Desmontar")
        self.btn_op_remount = QPushButton("Remontar")
        self.btn_op_open = QPushButton("Abrir")
        self.btn_op_quota = QPushButton("Refrescar cuota")
        self.btn_op_copy_path = QPushButton("Copiar ruta")
        self.btn_op_upload = QPushButton("Subir")
        self.btn_op_check = QPushButton("Check")
        self.btn_op_oauth = QPushButton("Renovar OAuth")
        self.btn_op_cleanup = QPushButton("Cleanup")

        self._op_buttons = [
            self.btn_op_mount, self.btn_op_unmount, self.btn_op_remount,
            self.btn_op_open, self.btn_op_quota, self.btn_op_copy_path,
            self.btn_op_upload, self.btn_op_check, self.btn_op_oauth,
            self.btn_op_cleanup,
        ]
        for b in self._op_buttons:
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            ops_bar.addWidget(b)
        ops_bar.addStretch()

        self.btn_op_mount.clicked.connect(lambda: self._run_selected_op("mount"))
        self.btn_op_unmount.clicked.connect(lambda: self._run_selected_op("unmount"))
        self.btn_op_remount.clicked.connect(lambda: self._run_selected_op("remount"))
        self.btn_op_open.clicked.connect(lambda: self._run_selected_op("open"))
        self.btn_op_quota.clicked.connect(lambda: self._run_selected_op("refresh_quota"))
        self.btn_op_copy_path.clicked.connect(lambda: self._run_selected_op("copy_path"))
        self.btn_op_upload.clicked.connect(lambda: self._run_selected_op("copy"))
        self.btn_op_check.clicked.connect(lambda: self._run_selected_op("check"))
        self.btn_op_oauth.clicked.connect(lambda: self._run_selected_op("reconnect"))
        self.btn_op_cleanup.clicked.connect(lambda: self._run_selected_op("cleanup"))
        lay.addLayout(ops_bar)

        # ── Sección de Discos de Red (NFS / SMB / Cloud) — Actividad y Velocidad ──
        net_hdr = QHBoxLayout()
        net_hdr.setSpacing(8)
        lbl_net = QLabel("📡 Discos de Red (NFS / SMB / Cloud) — Actividad y Velocidad en Vivo")
        lbl_net.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        lbl_net.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN}; margin-top: 6px;")
        net_hdr.addWidget(lbl_net)
        net_hdr.addStretch()
        self.chk_net_auto = QCheckBox("Auto 3s")
        self.chk_net_auto.setChecked(True)
        self.chk_net_auto.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        net_hdr.addWidget(self.chk_net_auto)
        self.btn_net_refresh = QPushButton("↻ Refrescar red")
        self.btn_net_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_net_refresh.clicked.connect(self.refresh_net_disks)
        net_hdr.addWidget(self.btn_net_refresh)
        lay.addLayout(net_hdr)

        self.tbl_netdisks = QTableWidget(0, 8)
        self.tbl_netdisks.setHorizontalHeaderLabels([
            "Montaje", "Tipo", "Origen", "Estado",
            "Actividad", "Lectura (↓)", "Escritura (↑)", "Espacio",
        ])
        nh = self.tbl_netdisks.horizontalHeader()
        nh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        nh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        nh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        nh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        nh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        nh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        nh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        nh.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_netdisks.setColumnWidth(2, 200)
        self.tbl_netdisks.verticalHeader().setVisible(False)
        self.tbl_netdisks.verticalHeader().setDefaultSectionSize(34)
        self.tbl_netdisks.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tbl_netdisks.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_netdisks.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_netdisks.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_netdisks.setMinimumHeight(180)
        lay.addWidget(self.tbl_netdisks)

        self.lbl_net_summary = QLabel("Esperando lectura de contadores /proc/self/mountstats...")
        self.lbl_net_summary.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        lay.addWidget(self.lbl_net_summary)

        self.lbl_hint = QLabel(
            f"SSOT compartido: {SSOT_PATH} · Script CLI: bash {CLOUD_SCRIPT} status"
        )
        self.lbl_hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        lay.addWidget(self.lbl_hint)

    def _set_busy(self, busy: bool) -> None:
        self.btn_ref.setEnabled(not busy)
        self.master_switch.setEnabled(not busy)
        for b in getattr(self, "_op_buttons", []):
            b.setEnabled(not busy)

    def _set_activity(self, alias: str, state: str, last_op: str = "") -> None:
        if not alias:
            return
        ts = datetime.now().strftime("%H:%M:%S")
        prev = self._activity_state.get(alias, {})
        self._activity_state[alias] = {
            "state": state,
            "last_op": last_op or prev.get("last_op", ""),
            "updated_at": ts,
        }

    def _selected_entry(self) -> Optional[Dict[str, Any]]:
        row = self.tbl.currentRow()
        mounts = list(self._ssot.get("mounts", []))
        if row < 0 or row >= len(mounts):
            return None
        return mounts[row]

    def _run_selected_op(self, op: str) -> None:
        entry = self._selected_entry()
        if not entry:
            self.lbl_info.setText("ℹ Selecciona una fila de la tabla para ejecutar la operación.")
            return
        alias = str(entry.get("alias", "")).strip()
        remote = str(entry.get("remote", "")).strip().rstrip(":")
        base_dir = get_base_dir(self._ssot)
        safe_mp = _safe_mount_point(alias, base_dir)

        if op == "open":
            if safe_mp is None:
                self.lbl_info.setText(f"🛡 Ruta fuera de ámbito para {alias}")
                return
            self._open_folder(str(safe_mp))
            self._set_activity(alias, "Inactivo", "Abrir carpeta")
            return
        if op == "copy_path":
            if safe_mp is None:
                self.lbl_info.setText(f"🛡 Ruta fuera de ámbito para {alias}")
                return
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(str(safe_mp))
            self._set_activity(alias, "Inactivo", "Ruta copiada")
            self.lbl_info.setText(f"📋 Ruta copiada: {safe_mp}")
            return
        if op == "copy":
            src, _ = QFileDialog.getOpenFileName(self, f"Seleccionar archivo para subir a {remote}:")
            if not src:
                return
            self._start_worker("copy", target_alias=alias, extra_path=src)
            return
        if op == "check":
            src_dir = QFileDialog.getExistingDirectory(self, f"Seleccionar carpeta local para comprobar contra {remote}:")
            if not src_dir:
                return
            self._start_worker("check", target_alias=alias, extra_path=src_dir)
            return
        if op == "cleanup":
            ans = QMessageBox.question(
                self,
                "Confirmar Cleanup Cloud",
                f"¿Ejecutar 'rclone cleanup {remote}:' para vaciar papelera/caché de {alias}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self._start_worker("cleanup", target_alias=alias)
            return
        if op == "refresh_quota":
            self._start_worker("refresh_quota", target_alias=alias, force_quota=True)
            return
        self._start_worker(op, target_alias=alias)

    def _start_worker(
        self,
        action: str,
        target_alias: str = "",
        extra_path: str = "",
        force_quota: bool = False,
    ) -> None:
        if is_worker_running(self.worker):
            return
        self._active_action = action
        self._active_alias = target_alias
        if target_alias:
            if action in ("mount", "remount", "mount_all"):
                self._set_activity(target_alias, "Montando…", action)
            elif action in ("copy", "check", "cleanup", "reconnect", "refresh_quota"):
                self._set_activity(target_alias, "Transfiriendo/Activo", action)
        self._set_busy(True)
        self.worker = RcloneActionWorker(
            action=action,
            target_alias=target_alias,
            extra_path=extra_path,
            force_quota=force_quota,
            parent=self,
        )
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

    def _build_quota_widget(self, quota: Dict[str, Any]) -> QWidget:
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(6, 4, 6, 4)
        vl.setSpacing(2)
        if not quota or not quota.get("available"):
            lbl = QLabel("N/D")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
            vl.addWidget(lbl)
            return wrap
        pct = quota.get("pct")
        level = quota.get("level", "ok")
        if level == "crit":
            bar_color = COLOR_DANGER
        elif level == "warn":
            bar_color = COLOR_WARNING
        else:
            bar_color = COLOR_SUCCESS
        if pct is not None:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(round(pct)))
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            bar.setStyleSheet(
                f"QProgressBar {{ background-color: #1E293B; border-radius: 4px; border: none; }}"
                f"QProgressBar::chunk {{ background-color: {bar_color}; border-radius: 4px; }}"
            )
            vl.addWidget(bar)
        lbl = QLabel(str(quota.get("label", "N/D")))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(f"color: {bar_color if level != 'ok' else COLOR_TEXT_MAIN}; font-size: 10px;")
        vl.addWidget(lbl)
        return wrap

    def _on_worker_done(
        self,
        ssot: dict,
        configured_list: list,
        mounted_list: list,
        quotas_or_msg: Any,
        status_msg: str = "",
    ) -> None:
        # Compatibilidad con llamadas legacy de 4 argumentos (ssot, cfg, mnt, msg)
        if isinstance(quotas_or_msg, dict):
            quotas = quotas_or_msg
            msg = status_msg
        else:
            quotas = {}
            msg = str(quotas_or_msg)

        self._ssot = ssot
        self._set_busy(False)
        if self._active_alias:
            is_err = msg.startswith("❌") or "Error" in msg
            self._set_activity(
                self._active_alias,
                "Error" if is_err else "Inactivo",
                self._active_action or "refresco",
            )
        self._active_action = ""
        self._active_alias = ""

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

            q_data = quotas.get(alias, _unavailable_quota())
            self.tbl.setCellWidget(r, 6, self._build_quota_widget(q_data))

            act_info = self._activity_state.get(alias, {"state": "Inactivo", "last_op": "", "updated_at": ""})
            act_text = act_info["state"]
            if act_info.get("last_op"):
                act_text += f"\n{act_info['last_op']} {act_info.get('updated_at', '')}".rstrip()
            act_item = QTableWidgetItem(act_text)
            act_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if act_info["state"] == "Error":
                act_item.setForeground(QColor(COLOR_DANGER))
            elif act_info["state"] in ("Montando…", "Transfiriendo/Activo"):
                act_item.setForeground(QColor(COLOR_WARNING))
            else:
                act_item.setForeground(QColor(COLOR_TEXT_MUTED))
            self.tbl.setItem(r, 7, act_item)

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

            self.tbl.setCellWidget(r, 6, self._build_quota_widget(_unavailable_quota()))
            act_item = QTableWidgetItem("Inactivo")
            act_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            act_item.setForeground(QColor(COLOR_TEXT_MUTED))
            self.tbl.setItem(r, 7, act_item)

        self.tbl.resizeRowsToContents()
        for row in range(self.tbl.rowCount()):
            if self.tbl.rowHeight(row) < 52:
                self.tbl.setRowHeight(row, 52)
        self.tbl.resizeColumnToContents(5)
        min_act_w = 190
        for row in range(self.tbl.rowCount()):
            cw = self.tbl.cellWidget(row, 5)
            if cw is not None:
                min_act_w = max(min_act_w, cw.sizeHint().width() + 8)
        self.tbl.setColumnWidth(5, min_act_w)

        self.master_switch.blockSignals(True)
        self.master_switch.setChecked(primary_configured > 0 and primary_mounted == primary_configured)
        self.master_switch.blockSignals(False)
        self.master_switch.setEnabled(primary_configured > 0)

        self.lbl_info.setText(sanitize_sensitive_text(msg))

    def _on_auto_refresh(self) -> None:
        if not is_worker_running(self.worker):
            self.refresh_remotes(force_quota=False)

    def _on_net_timer(self) -> None:
        if hasattr(self, "chk_net_auto") and self.chk_net_auto.isChecked():
            self.refresh_net_disks()

    def refresh_net_disks(self) -> None:
        if is_worker_running(self.net_worker):
            return
        w = NetworkDiskProbeWorker(self)
        w.probed.connect(self._on_net_disks_probed)
        self.net_worker = w
        w.start()

    def _on_net_disks_probed(self, rows: List[Dict[str, Any]], cifs_info: Dict[str, Any], ts: float) -> None:
        dt = (ts - self._prev_net_ts) if self._prev_net_ts > 0 else 0.0
        cifs_ops = int(cifs_info.get("vfs_ops") or 0)
        cifs_delta = max(0, cifs_ops - self._prev_cifs_ops) if self._prev_net_ts > 0 else 0
        self._prev_cifs_ops = cifs_ops

        new_prev: Dict[str, Tuple[int, int]] = {}
        total_r_bps = 0.0
        total_w_bps = 0.0
        active_count = 0

        self.tbl_netdisks.setRowCount(len(rows))
        for r, info in enumerate(rows):
            mp = info["mountpoint"]
            fstype = info["fstype"]
            src = info["source"]
            state = info["state"]
            space = info["space"]

            if info.get("has_byte_counters"):
                curr = (int(info["read_bytes"]), int(info["write_bytes"]))
                prev = self._prev_net_bytes.get(mp)
                if prev is not None and dt > 0:
                    r_bps, w_bps = compute_io_rates(prev, curr, dt)
                else:
                    r_bps, w_bps = (0.0, 0.0)
                new_prev[mp] = curr
                total_r_bps += r_bps
                total_w_bps += w_bps
                is_active = (r_bps + w_bps) > 10.0
                r_txt = format_speed(r_bps)
                w_txt = format_speed(w_bps)
                act_txt = "🟢 ACTIVO" if is_active else "⚪ INACTIVO"
                act_color = COLOR_SUCCESS if is_active else COLOR_TEXT_MUTED
                if is_active:
                    active_count += 1
            elif fstype.lower() in ("cifs", "smb3"):
                is_active = cifs_delta > 0
                r_txt = "SMB VFS"
                w_txt = f"{cifs_delta} ops" if dt > 0 else "—"
                act_txt = "🟡 ACTIVO" if is_active else "⚪ INACTIVO"
                act_color = COLOR_WARNING if is_active else COLOR_TEXT_MUTED
                if is_active:
                    active_count += 1
            else:
                r_txt = "VFS"
                w_txt = "—"
                act_txt = "⚪ MONTADO" if state == "MONTADO" else "🔴 ERROR"
                act_color = COLOR_TEXT_MUTED if state == "MONTADO" else COLOR_DANGER

            it_mp = QTableWidgetItem(mp)
            it_mp.setForeground(QColor(COLOR_TEXT_MAIN))
            self.tbl_netdisks.setItem(r, 0, it_mp)

            it_ft = QTableWidgetItem(fstype.upper())
            it_ft.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_ft.setForeground(QColor(COLOR_PRIMARY_CYAN))
            self.tbl_netdisks.setItem(r, 1, it_ft)

            it_src = QTableWidgetItem(src)
            it_src.setForeground(QColor(COLOR_TEXT_MUTED))
            self.tbl_netdisks.setItem(r, 2, it_src)

            it_st = QTableWidgetItem(state)
            it_st.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_st.setForeground(QColor(COLOR_SUCCESS if state == "MONTADO" else COLOR_DANGER))
            self.tbl_netdisks.setItem(r, 3, it_st)

            it_act = QTableWidgetItem(act_txt)
            it_act.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_act.setForeground(QColor(act_color))
            self.tbl_netdisks.setItem(r, 4, it_act)

            it_r = QTableWidgetItem(r_txt)
            it_r.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl_netdisks.setItem(r, 5, it_r)

            it_w = QTableWidgetItem(w_txt)
            it_w.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl_netdisks.setItem(r, 6, it_w)

            it_sp = QTableWidgetItem(space)
            it_sp.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_sp.setForeground(QColor(COLOR_TEXT_MUTED))
            self.tbl_netdisks.setItem(r, 7, it_sp)

        self._prev_net_bytes = new_prev
        self._prev_net_ts = ts
        self.tbl_netdisks.resizeRowsToContents()
        for row in range(self.tbl_netdisks.rowCount()):
            if self.tbl_netdisks.rowHeight(row) < 32:
                self.tbl_netdisks.setRowHeight(row, 32)
        self.lbl_net_summary.setText(
            f"Montajes de red: {len(rows)} · Activos: {active_count} · "
            f"Total NFS ↓ {format_speed(total_r_bps)} · ↑ {format_speed(total_w_bps)} · "
            f"CIFS VFS ops: {cifs_ops}"
        )

    def refresh_remotes(self, force_quota: bool = False):
        self._start_worker("refresh", force_quota=force_quota)

    def shutdown(self):
        if hasattr(self, "refresh_timer") and self.refresh_timer is not None:
            self.refresh_timer.stop()
        if hasattr(self, "net_timer") and self.net_timer is not None:
            self.net_timer.stop()
        self._zombie_workers = [w for w in self._zombie_workers if is_worker_running(w)]
        if self.worker is not None:
            stopped = stop_worker(self.worker, timeout_ms=1500)
            if not stopped:
                self._zombie_workers.append(self.worker)
            self.worker = None
        if self.net_worker is not None:
            stopped_n = stop_worker(self.net_worker, timeout_ms=1500)
            if not stopped_n:
                self._zombie_workers.append(self.net_worker)
            self.net_worker = None

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        if hasattr(self, "refresh_timer") and self.refresh_timer is not None:
            self.refresh_timer.stop()
        if hasattr(self, "net_timer") and self.net_timer is not None:
            self.net_timer.stop()
        clean = True
        for attr in ("worker", "net_worker"):
            w = getattr(self, attr, None)
            if w is not None:
                if not stop_worker(w, timeout_ms=timeout_ms):
                    clean = False
                    try:
                        w.setParent(None)
                    except Exception:
                        pass
                    if is_worker_running(w):
                        _DETACHED_WORKERS.append(w)
                setattr(self, attr, None)
        _DETACHED_WORKERS[:] = [w for w in _DETACHED_WORKERS if is_worker_running(w)]
        self._zombie_workers = [w for w in self._zombie_workers if is_worker_running(w)]
        return clean and len(self._zombie_workers) == 0
