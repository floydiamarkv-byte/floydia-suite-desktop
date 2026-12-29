#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════════════════════╗
║  🧹 FLOYDIA SUITE 2.0 — Pestaña 7: SRE BleachBit Cleaner & System Optimizer      ║
║  Ecosistema FloydIA: Motor de Limpieza Profunda, Seguro y Multi-Perfil          ║
║  Arquitectura: BleachBit Engine (Cleaner/Option/Action) + Dynamic Chromium AST   ║
║  Seguridad: Allowlist Inmutable de Extensiones & Bóvedas de Bitwarden            ║
╚══════════════════════════════════════════════════════════════════════════════════╝
"""

import os
import sys
import glob
import json
import time
import shutil
import sqlite3
import fnmatch
import tempfile
import subprocess
import traceback
from typing import Dict, Any, List, Optional, Tuple, Set, Generator

import psutil
from PyQt6.QtCore import Qt, QSize, pyqtSignal, QTimer, QThread, QObject, QRect
from PyQt6.QtGui import QFont, QColor, QCursor, QIcon
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QCheckBox, QFrame, QProgressBar, QPlainTextEdit, QGridLayout,
    QMessageBox, QTreeWidget, QTreeWidgetItem, QHeaderView,
    QLineEdit, QSplitter, QAbstractItemView, QSizePolicy, QInputDialog,
    QTableWidget, QTableWidgetItem, QTabWidget, QStyle, QStyleOptionButton
)

from theme import (
    COLOR_BG_DARK, COLOR_BG_CARD, COLOR_BG_ACTIVE, COLOR_BORDER, COLOR_PRIMARY_CYAN,
    COLOR_SECONDARY_BLUE, COLOR_SUCCESS, COLOR_DANGER, COLOR_WARNING,
    COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, CancellableThread, stop_worker, FlowLayout,
    is_worker_running
)


from modules.sudo_manager import (
    get_sudo_mode, is_sudo_nopasswd_active, is_sudo_session_active
)
from modules._paths import resolve_state_dir


def check_sudo_active() -> bool:
    """Comprueba de forma no bloqueante si sudo está habilitado sin solicitar contraseña."""
    return is_sudo_session_active()

# ── 1. CONFIGURACIÓN Y RUTAS SRE ──────────────────────────────────────────────
CURRENT_USER = os.environ.get("USER", "tec")

def find_workspace_root() -> str:
    curr = os.path.abspath(__file__)
    while curr and curr != "/":
        if (os.path.exists(os.path.join(curr, "SCRIPTS", "sync_models_all.sh"))
                and os.path.exists(os.path.join(curr, "memory-bank"))):
            return curr
        curr = os.path.dirname(curr)
    curr = os.path.abspath(__file__)
    while curr and curr != "/":
        if os.path.exists(os.path.join(curr, ".env")) or os.path.exists(os.path.join(curr, "requirements.txt")):
            return curr
        curr = os.path.dirname(curr)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKSPACE_ROOT = os.environ.get("FLOYDIA_WORKSPACE", find_workspace_root())
STATE_DIR = resolve_state_dir()
CACHE_DIR = STATE_DIR
ACTION_JOURNAL_FILE = os.path.join(STATE_DIR, "action_journal.jsonl")


def log_sre_action(
    action: str,
    target: Any,
    result: str,
    duration_ms: int = 0,
    detail: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> bool:
    """Registra una acción estructurada en el Action Journal para auditoría."""
    entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "module": "tab_cleaner_bleachbit",
        "action": action,
        "target": target,
        "requested_by": CURRENT_USER,
        "result": result,
        "duration_ms": duration_ms,
        "detail": detail
    }
    if extra:
        entry.update(extra)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(ACTION_JOURNAL_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:
        print(
            f"[tab_cleaner] ACTION JOURNAL WRITE FAILED ({ACTION_JOURNAL_FILE}): {exc}",
            file=sys.stderr,
            flush=True,
        )
        return False


def format_bytes(b: int) -> str:
    """Formatea bytes a KB, MB, GB de forma legible."""
    if b < 1024:
        return f"{b} B"
    elif b < 1024 * 1024:
        return f"{b / 1024:.1f} KB"
    elif b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    else:
        return f"{b / (1024 * 1024 * 1024):.2f} GB"


# ── 2.0 DETECCIÓN DE SINCRONIZACIÓN DE HISTORIAL (Chrome / Brave) ──────────────
BROWSER_CONFIG_BASES = {
    "google_chrome": "~/.config/google-chrome",
    "brave_browser": "~/.config/BraveSoftware/Brave-Browser",
}
_CAT_TO_BROWSER = {"google_chrome": "chrome", "brave_browser": "brave"}


def detect_history_sync(profile_dir: str, browser: str) -> Tuple[bool, str]:
    """
    Detecta si el perfil sincroniza el historial. Nunca lanza ni modifica Preferences.
    Devuelve (activo, motivo).
    """
    prefs_path = os.path.join(profile_dir, "Preferences")
    if not os.path.isfile(prefs_path):
        return False, "prefs_missing"
    try:
        with open(prefs_path, "r", encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False, "prefs_corrupt"
    if not isinstance(data, dict):
        return False, "prefs_invalid_root"

    sync = data.get("sync")
    if not isinstance(sync, dict):
        return False, "sync_section_missing"

    if browser == "chrome":
        accounts = data.get("account_info")
        if not isinstance(accounts, list) or not accounts:
            return False, "chrome_no_account"
        per_account = sync.get("selected_types_per_account")
        if isinstance(per_account, dict):
            for cfg in per_account.values():
                if isinstance(cfg, dict) and (
                    cfg.get("sync.typed_urls") is True or cfg.get("sync.history") is True
                ):
                    return True, "chrome_selected_types_per_account"
        if (
            sync.get("keep_everything_synced") is True
            or sync.get("typed_urls") is True
            or sync.get("history") is True
        ):
            return True, "chrome_legacy_sync"
        return False, "chrome_history_sync_off"

    if browser == "brave":
        setup_done = (
            sync.get("initial_sync_feature_setup_complete") is True
            or sync.get("has_setup_completed") is True
        )
        if not setup_done:
            return False, "brave_sync_not_configured"
        if (
            sync.get("keep_everything_synced") is True
            or sync.get("typed_urls") is True
            or sync.get("history") is True
        ):
            return True, "brave_sync_active"
        return False, "brave_history_sync_off"

    return False, "unsupported_browser"


def _option_profile(opt_id: str) -> Optional[Tuple[str, str]]:
    """(browser, profile_dir) a partir de un opt_id de perfil, o None."""
    parts = opt_id.split("__")
    if len(parts) < 3:
        return None
    cat_id, folder = parts[0], parts[1]
    browser = _CAT_TO_BROWSER.get(cat_id)
    base = BROWSER_CONFIG_BASES.get(cat_id)
    if not browser or not base:
        return None
    return browser, os.path.join(os.path.expanduser(base), folder)


def history_sync_warnings(selected_options: List["CleanerOption"]) -> List[str]:
    """Perfiles cuyo historial se restaurará por Sync (history marcado, sin Logout)."""
    if any(opt.opt_id.endswith("__google_logout") for opt in selected_options):
        return []
    warnings: List[str] = []
    for opt in selected_options:
        if not opt.opt_id.endswith("__history"):
            continue
        prof = _option_profile(opt.opt_id)
        browser = getattr(opt, "browser", "") or (prof[0] if prof else "")
        profile_dir = getattr(opt, "profile_dir", "") or (prof[1] if prof else "")
        if not browser or not profile_dir:
            continue
        if detect_history_sync(profile_dir, browser)[0] and profile_dir not in warnings:
            warnings.append(profile_dir)
    return warnings


# ── 2. ALLOWLIST INMUTABLE DE SEGURIDAD (BITWARDEN & EXTENSIONES) ──────────────
# Extension ID oficial de Bitwarden en Chrome Web Store
BITWARDEN_EXTENSION_ID = "nngceckbapebfimnlniiiahkandclblb"

PROTECTED_FOLDER_PATTERNS = [
    "*/Extensions",
    "*/Extensions/*",
    "*/Extension State",
    "*/Extension State/*",
    "*/Extension Rules",
    "*/Extension Rules/*",
    "*/Local Extension Settings",
    "*/Local Extension Settings/*",
    "*/Sync Extension Settings",
    "*/Sync Extension Settings/*",
    "*/IndexedDB/chrome-extension_*",
    "*/Local Storage/leveldb/chrome-extension_*",
    "*/databases/chrome-extension_*",
    f"*{BITWARDEN_EXTENSION_ID}*"
]

PROTECTED_CRITICAL_FILES = [
    "Preferences",
    "Secure Preferences",
    "Login Data",
    "Login Data For Account",
    "Bookmarks",
    "Web Data",  # Contiene perfiles de autocompletado y cuentas
    "Cookies",
    "Cookies-journal",
    "Network/Cookies",
    "Network/Cookies-journal",
    "Sessions",
    "Current Session",
    "Current Tabs",
    "Last Session",
    "Last Tabs",
    "Session Storage",
    "Sync Data"
]


def _scope_root(pattern: str) -> str:
    """Raiz real de un patron de limpieza (sin comodines), para contener el borrado."""
    base = os.path.expanduser(os.path.expandvars(pattern or ""))
    for ch in "*?[":
        idx = base.find(ch)
        if idx >= 0:
            base = base[:idx]
    base = base.rstrip(os.sep) or os.sep
    if os.path.isdir(base):
        return os.path.realpath(base)
    return os.path.dirname(os.path.realpath(base)) or os.sep


def path_within_scope(target: str, pattern: str) -> bool:
    """True si el destino real cae dentro de la raiz declarada por la categoria."""
    try:
        root = _scope_root(pattern)
        real = os.path.realpath(target)
    except OSError:
        return False
    return real == root or real.startswith(root + os.sep)


def is_path_strictly_protected(path: str) -> bool:
    """
    Evalúa si una ruta está protegida contra cualquier operación de borrado.
    Garantiza que Bitwarden y las extensiones nunca sean alteradas.
    """
    # Fix BUG-SEC-01: resolver enlaces simbólicos (realpath) para cerrar el bypass
    # por symlink; si la ruta no existe aún, normpath mantiene el análisis textual.
    try:
        norm = os.path.realpath(path)
    except OSError:
        norm = os.path.normpath(path)
    base_name = os.path.basename(norm)

    # 1. Comprobar archivos críticos exactos
    if base_name in PROTECTED_CRITICAL_FILES and not norm.endswith(".tmp"):
        return True

    # 2. Comprobar si contiene el ID de Bitwarden
    if BITWARDEN_EXTENSION_ID in norm:
        return True

    # 3. Comprobar patrones de carpetas de plugins
    for pattern in PROTECTED_FOLDER_PATTERNS:
        if fnmatch.fnmatch(norm, pattern):
            return True

    # 4. Comprobación de segmentos de directorio clave
    parts = norm.split(os.sep)
    critical_segments = {
        "Extensions", "Extension State", "Extension Rules",
        "Local Extension Settings", "Sync Extension Settings"
    }
    if any(seg in critical_segments for seg in parts):
        return True

    # 5. Blindaje de raíces y archivos críticos del sistema, credenciales y git
    home_dir = os.path.expanduser("~")
    critical_system_roots = [
        os.path.join(home_dir, ".ssh"),
        os.path.join(home_dir, ".secrets"),
        os.path.join(home_dir, ".gnupg"),
        os.path.join(home_dir, ".config", "opencode"),
        os.path.join(home_dir, ".config", "Bitwarden"),
        os.path.join(home_dir, ".config", "Antigravity"),
        os.path.join(home_dir, ".config", "Antigravity IDE"),
        os.path.join(home_dir, ".config", "gcloud"),
        os.path.join(home_dir, ".gemini"),
        os.path.join(home_dir, ".hermes"),
        "/etc",
        "/usr",
        "/bin",
        "/sbin",
        "/boot",
        "/lib",
        "/lib64",
    ]
    for root in critical_system_roots:
        if norm == root or norm.startswith(root + os.sep):
            return True

    # Repositorios Git y Memory Bank inmutable
    if "/.git" in norm or "/memory-bank" in norm:
        return True

    return False


def profile_has_protected_extension(profile_path: str) -> bool:
    """
    Detecta si el perfil Chromium tiene instalada alguna extensión de la allowlist
    (p.ej. Bitwarden), para excluir su caché de Service Worker de la limpieza:
    Chromium la guarda bajo hashes de origen opacos no identificables de forma fiable.
    """
    try:
        ext_dir = os.path.join(profile_path, "Extensions", BITWARDEN_EXTENSION_ID)
        return os.path.isdir(ext_dir)
    except OSError:
        return False


# ── 3. ARQUITECTURA DE ACCIONES BLEACHBIT (ACTION ENGINE) ─────────────────────
def _run_sudo(cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
    """subprocess.run con timeout duro: un sudo/NFS colgado no puede congelar el worker."""
    return subprocess.run(cmd, capture_output=True, check=False, timeout=timeout)

class BleachAction:
    """Clase base para acciones de limpieza de BleachBit."""
    def __init__(self, description: str):
        self.description = description

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        """
        Ejecuta o previsualiza la acción.
        Yields: (bytes_liberados, ruta_procesada, estado)
        """
        raise NotImplementedError


class ActionDelete(BleachAction):
    """Acción de borrado de archivos o directorios al estilo BleachBit."""
    def __init__(self, path: str, search_type: str = "file", description: str = "Eliminar"):
        super().__init__(description)
        self.path = os.path.expanduser(os.path.expandvars(path))
        self.search_type = search_type  # 'file', 'walk.all', 'walk.files', 'glob'

    def _resolve_paths(self) -> List[str]:
        if self.search_type == "file":
            return [self.path] if os.path.exists(self.path) else []
        elif self.search_type == "glob":
            return glob.glob(self.path, recursive=True)
        elif self.search_type in ("walk.all", "walk.files"):
            if not os.path.exists(self.path):
                return []
            found = []
            if os.path.isfile(self.path):
                return [self.path]
            for root, dirs, files in os.walk(self.path, topdown=False):
                for f in files:
                    found.append(os.path.join(root, f))
                if self.search_type == "walk.all":
                    for d in dirs:
                        found.append(os.path.join(root, d))
            return found
        return []

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        paths = self._resolve_paths()
        for p in paths:
            # 🛡️ COMPROBACIÓN DE ALLOWLIST INMUTABLE + CONTENCIÓN DE RUTA
            if is_path_strictly_protected(p):
                yield (0, p, "PROTECTED")
                continue
            if not path_within_scope(p, self.path):
                yield (0, p, "OUT_OF_SCOPE")
                continue

            size = 0
            try:
                if not os.path.exists(p):
                    continue

                if os.path.isfile(p) or os.path.islink(p):
                    try:
                        size = os.path.getsize(p)
                    except Exception:
                        size = 0

                if really_delete:
                    if os.path.isfile(p) or os.path.islink(p):
                        try:
                            os.remove(p)
                            if os.path.exists(p):
                                yield (0, p, "ERROR: sigue en disco tras unlink")
                            else:
                                yield (size, p, "DELETED")
                        except PermissionError:
                            if use_sudo:
                                res = _run_sudo(["sudo", "-n", "rm", "-f", p])
                                if res.returncode == 0:
                                    if os.path.exists(p):
                                        yield (0, p, "ERROR: sigue en disco tras sudo rm")
                                    else:
                                        yield (size, p, "DELETED (sudo)")
                                else:
                                    yield (0, p, "PERMISSION_DENIED")
                            else:
                                yield (0, p, "PERMISSION_DENIED")
                    elif os.path.isdir(p) and self.search_type == "walk.all":
                        try:
                            # Solo borrar directorios si están vacíos o al final del walk
                            os.rmdir(p)
                            yield (0, p, "DELETED_DIR")
                        except OSError:
                            if use_sudo:
                                res = _run_sudo(["sudo", "-n", "rmdir", p])
                                if res.returncode == 0:
                                    yield (0, p, "DELETED_DIR (sudo)")
                else:
                    # Modo Vista Previa / Dry-Run
                    yield (size, p, "PREVIEW")

            except PermissionError:
                if really_delete and use_sudo:
                    real_p = os.path.realpath(p)
                    if is_path_strictly_protected(real_p):
                        yield (0, p, "PROTECTED")
                        continue
                    if os.path.isdir(real_p) and not os.path.islink(p):
                        res = _run_sudo(["sudo", "-n", "rmdir", p])
                        tag = "DELETED_DIR (sudo)"
                    else:
                        res = _run_sudo(["sudo", "-n", "rm", "-f", p])
                        tag = "DELETED (sudo)"
                    if res.returncode == 0:
                        yield (size, p, tag)
                    else:
                        yield (0, p, "PERMISSION_DENIED")
                else:
                    yield (0, p, "PERMISSION_DENIED")
            except Exception as exc:
                yield (0, p, f"ERROR: {exc}")


class ActionTrashMounts(BleachAction):
    """
    Escanea y limpia papeleras (.recycle, .Trash-*) en puntos de montaje /mnt/*/
    con timeout estricto para evitar congelamientos en sistemas de archivos de red (NFS/CIFS).
    Soporta elevación de privilegios vía sudo.
    """
    def __init__(self, description: str = "Papeleras en /mnt/"):
        super().__init__(description)

    def _get_mount_points(self) -> List[str]:
        """Obtiene montajes en /mnt/ de forma segura comprobando timeouts."""
        mounts = []
        if not os.path.exists("/mnt"):
            return mounts
        try:
            entries = os.listdir("/mnt")
        except Exception:
            return mounts

        for entry in entries:
            mount_path = os.path.join("/mnt", entry)
            # Validar si el montaje responde antes de entrar a fondo (evitar cuelgues NFS)
            try:
                res = subprocess.run(
                    ["timeout", "1.5s", "test", "-d", mount_path],
                    capture_output=True,
                    check=False,
                    timeout=4,
                )
                if res.returncode == 0:
                    mounts.append(mount_path)
            except (subprocess.TimeoutExpired, Exception):
                pass
        return mounts

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        mounts = self._get_mount_points()
        for mount in mounts:
            for pattern in [".recycle", ".Trash-*"]:
                try:
                    cmd = ["timeout", "2s", "find", mount, "-maxdepth", "1", "-name", pattern]
                    res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=5)
                    if res.returncode != 0:
                        continue
                    trash_paths = [line.strip() for line in res.stdout.strip().split("\n") if line.strip()]
                except (subprocess.TimeoutExpired, Exception):
                    continue

                for tpath in trash_paths:
                    if is_path_strictly_protected(tpath):
                        yield (0, tpath, "PROTECTED")
                        continue

                    # Obtener tamaño con du y timeout
                    size = 0
                    try:
                        du_cmd = ["timeout", "3s", "du", "-sb", tpath]
                        if use_sudo:
                            du_cmd = ["sudo", "-n"] + du_cmd
                        du_res = subprocess.run(du_cmd, capture_output=True, text=True, check=False, timeout=6)
                        if du_res.returncode == 0 and du_res.stdout.strip():
                            size = int(du_res.stdout.strip().split()[0])
                    except (subprocess.TimeoutExpired, Exception):
                        size = 0

                    if really_delete:
                        deleted = False
                        if use_sudo:
                            del_cmd = ["sudo", "-n", "timeout", "5s", "rm", "-rf", tpath]
                            try:
                                del_res = subprocess.run(del_cmd, capture_output=True, text=True, check=False, timeout=8)
                            except subprocess.TimeoutExpired:
                                yield (0, tpath, "ERROR (sudo: timeout)")
                                continue
                            if del_res.returncode == 0:
                                deleted = True
                                yield (size, tpath, "DELETED (sudo)")
                            else:
                                yield (0, tpath, f"ERROR (sudo: {del_res.stderr.strip() or 'falló'})")
                                continue

                        if not deleted:
                            try:
                                shutil.rmtree(tpath)
                                yield (size, tpath, "DELETED")
                            except PermissionError:
                                yield (0, tpath, "PERMISSION_DENIED (Activa Sudo)")
                            except Exception as exc:
                                yield (0, tpath, f"ERROR: {exc}")
                    else:
                        yield (size, tpath, "PREVIEW")


class ActionRemoteTrash(BleachAction):
    """
    Escanea y limpia la papelera remota en HP45 (~/.local/share/Trash)
    vía SSH con timeout estricto anti-cuelgues.
    """
    def __init__(self, description: str = "Papelera Remota en HP45"):
        super().__init__(description)
        self.ip = os.environ.get("S25_HP45_IP", "192.168.1.205")
        self.user = os.environ.get("S25_HP45_USER", "tec")

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        target_repr = f"{self.user}@{self.ip}:~/.local/share/Trash"
        try:
            ping_cmd = ["ssh", "-o", "ConnectTimeout=2", "-o", "BatchMode=yes", f"{self.user}@{self.ip}", "echo OK"]
            p_res = subprocess.run(ping_cmd, capture_output=True, text=True, timeout=3)
            if p_res.returncode != 0 or "OK" not in p_res.stdout:
                yield (0, target_repr, "OFFLINE (Host no accesible)")
                return

            size_cmd = ["ssh", "-o", "ConnectTimeout=2", "-o", "BatchMode=yes", f"{self.user}@{self.ip}",
                        "du -sb ~/.local/share/Trash 2>/dev/null | cut -f1"]
            s_res = subprocess.run(size_cmd, capture_output=True, text=True, timeout=4)
            size = 0
            if s_res.returncode == 0 and s_res.stdout.strip().isdigit():
                size = int(s_res.stdout.strip())

            if not really_delete:
                yield (size, target_repr, "PREVIEW")
            else:
                del_cmd = ["ssh", "-o", "ConnectTimeout=3", "-o", "BatchMode=yes", f"{self.user}@{self.ip}",
                           "rm -rf ~/.local/share/Trash/files/* ~/.local/share/Trash/info/* ~/.local/share/Trash/expunged/* 2>/dev/null && echo DELETED"]
                d_res = subprocess.run(del_cmd, capture_output=True, text=True, timeout=5)
                if d_res.returncode == 0 and "DELETED" in d_res.stdout:
                    yield (size, target_repr, "DELETED (SSH)")
                else:
                    yield (0, target_repr, "ERROR (SSH falló)")
        except subprocess.TimeoutExpired:
            yield (0, target_repr, "TIMEOUT (Host ocupado o lento)")
        except Exception as exc:
            yield (0, target_repr, f"ERROR: {exc}")


class ActionVacuum(BleachAction):
    """Compactación y desfragmentación de base de datos SQLite sin borrar datos."""
    def __init__(self, db_path: str, description: str = "SQLite VACUUM"):
        super().__init__(description)
        self.db_path = os.path.expanduser(os.path.expandvars(db_path))

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        if not os.path.exists(self.db_path) or not os.path.isfile(self.db_path):
            return

        # 🛡️ Protección
        if is_path_strictly_protected(self.db_path):
            yield (0, self.db_path, "PROTECTED")
            return

        initial_size = os.path.getsize(self.db_path)
        if really_delete:
            try:
                # Conectar y ejecutar VACUUM
                conn = sqlite3.connect(self.db_path, timeout=5.0)
                conn.execute("VACUUM;")
                conn.close()
                final_size = os.path.getsize(self.db_path)
                freed = max(0, initial_size - final_size)
                yield (freed, self.db_path, "VACUUMED")
            except sqlite3.OperationalError as e:
                yield (0, self.db_path, f"LOCKED ({e})")
            except Exception as e:
                yield (0, self.db_path, f"ERROR ({e})")
        else:
            # En preview mostramos que la BD existe y es elegible para compactación
            yield (0, self.db_path, f"VACUUM_PREVIEW ({format_bytes(initial_size)})")


class ActionTruncate(BleachAction):
    """Vacia el contenido de un archivo de log sin borrar el fichero."""
    def __init__(self, path: str, description: str = "Truncar log"):
        super().__init__(description)
        self.path = os.path.expanduser(os.path.expandvars(path))

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        if not os.path.exists(self.path) or not os.path.isfile(self.path):
            return

        if is_path_strictly_protected(self.path):
            yield (0, self.path, "PROTECTED")
            return

        size = os.path.getsize(self.path)
        if really_delete:
            try:
                with open(self.path, "w", encoding="utf-8") as f:
                    f.truncate(0)
                yield (size, self.path, "TRUNCATED")
            except Exception as exc:
                yield (0, self.path, f"ERROR: {exc}")
        else:
            yield (size, self.path, "PREVIEW")


class ActionCommand(BleachAction):
    """Acción que ejecuta un comando de mantenimiento o limpieza segura del sistema (BleachBit style)."""
    def __init__(self, cmd: List[str], description: str, preview_cmd: Optional[List[str]] = None, require_sudo: bool = False):
        super().__init__(description)
        self.cmd = cmd
        self.preview_cmd = preview_cmd
        self.require_sudo = require_sudo

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        cmd_str = " ".join(self.cmd)
        if not really_delete:
            yield (0, f"CMD: {cmd_str}", "PREVIEW")
            return

        final_cmd = list(self.cmd)
        if self.require_sudo or use_sudo:
            if not final_cmd[0] == "sudo":
                final_cmd = ["sudo", "-n"] + final_cmd

        try:
            res = subprocess.run(final_cmd, capture_output=True, text=True, timeout=30, check=False)
            if res.returncode == 0:
                out = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else "OK"
                yield (0, f"{cmd_str} ({out})", "EXECUTED")
            else:
                err = res.stderr.strip().splitlines()[-1] if res.stderr.strip() else f"rc={res.returncode}"
                yield (0, f"{cmd_str} ({err})", "ERROR")
        except Exception as exc:
            yield (0, f"{cmd_str} ({exc})", "ERROR")


class ActionChromeLogout(BleachAction):
    """
    Cierre de sesión total de cuentas Google y web en un perfil Chromium.
    Purga Cookies, Sessions, Accounts/GCM/Sync Data, Login Data For Account,
    token_service en Web Data (sin tocar autofill/tarjetas) y account_info en Preferences.
    Preserva 100% Bitwarden (nngceckbapebfimnlniiiahkandclblb), Bookmarks, Extensions y Login Data local.
    """
    LOGOUT_FILES = [
        "Cookies", "Cookies-journal", "Cookies-wal", "Cookies-shm",
        "Network/Cookies", "Network/Cookies-journal", "Network/Cookies-wal", "Network/Cookies-shm",
        "Safe Browsing Cookies", "Safe Browsing Cookies-journal",
        "Network Persistent State", "Network/Network Persistent State",
        "Network/TransportSecurity",
        "Network/Trust Tokens", "Network/Trust Tokens-journal",
        "Network/Reporting and Nel", "Network/Reporting and Nel-journal",
        "Network/Reporting and NEL", "Network/Reporting and NEL-journal",
        "Current Session", "Current Tabs", "Last Session", "Last Tabs",
        "Login Data For Account", "Login Data For Account-journal",
        "Login Data For Account-wal", "Login Data For Account-shm",
        "Account Web Data", "Account Web Data-journal", "Account Web Data-wal", "Account Web Data-shm",
        "AccountBookmarks", "AccountBookmarks.bak",
        "EncryptedAccountBookmarks2", "EncryptedAccountBookmarks2.bak",
    ]
    LOGOUT_DIRS = [
        "Sessions",
        "Sessions_Encrypted",
        "Session Storage",
        "Accounts",
        "GCM Store",
        "Sync Data",
    ]
    GAIA_CACHE_KEYS = frozenset({
        "gaia_id", "gaia_name", "gaia_given_name", "gaia_picture_file_name",
        "user_name", "hosted_domain", "is_consented_primary_account",
        "last_downloaded_gaia_picture_url_with_size", "has_gaia_picture",
        "account_categories", "signin.with_credential_provider",
    })

    def __init__(self, profile_dir: str, description: str = "Logout Google & Sesiones"):
        super().__init__(description)
        self.profile_dir = os.path.abspath(os.path.expanduser(profile_dir))

    @staticmethod
    def _has_bitwarden(path_str: str) -> bool:
        parts = os.path.normpath(path_str).split(os.sep)
        return BITWARDEN_EXTENSION_ID in path_str or "Extensions" in parts

    def _dir_size(self, dpath: str) -> int:
        total = 0
        for root, _dirs, files in os.walk(dpath):
            for fn in files:
                fp = os.path.join(root, fn)
                if not os.path.islink(fp):
                    try:
                        total += os.path.getsize(fp)
                    except OSError:
                        pass
        return total

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        if not os.path.isdir(self.profile_dir):
            return

        # 1. Archivos de cookies, sesiones y credenciales en nube
        for rel in self.LOGOUT_FILES:
            fp = os.path.join(self.profile_dir, rel)
            if os.path.exists(fp) and not self._has_bitwarden(fp):
                try:
                    sz = os.path.getsize(fp)
                except OSError:
                    sz = 0
                if not really_delete:
                    yield (sz, fp, "PREVIEW")
                else:
                    try:
                        os.unlink(fp)
                        yield (sz, fp, "DELETED")
                    except OSError as exc:
                        yield (0, fp, f"ERROR: {exc}")

        # 2. Directorios de sesiones, cuentas GAIA, GCM y Sync Data (sin tocar Bitwarden)
        for rel_dir in self.LOGOUT_DIRS:
            dp = os.path.join(self.profile_dir, rel_dir)
            if not os.path.isdir(dp):
                continue
            for entry in os.listdir(dp):
                child = os.path.join(dp, entry)
                if self._has_bitwarden(child) or is_path_strictly_protected(child) and BITWARDEN_EXTENSION_ID in child:
                    yield (0, child, "PROTECTED")
                    continue
                if os.path.islink(child):
                    continue
                try:
                    sz = self._dir_size(child) if os.path.isdir(child) else os.path.getsize(child)
                except OSError:
                    sz = 0
                if not really_delete:
                    yield (sz, child, "PREVIEW")
                else:
                    try:
                        if os.path.isdir(child):
                            shutil.rmtree(child)
                        else:
                            os.unlink(child)
                        yield (sz, child, "DELETED")
                    except OSError as exc:
                        yield (0, child, f"ERROR: {exc}")

        # 3. Purgar tabla token_service en Web Data (preserva autofill/credit_cards)
        web_data = os.path.join(self.profile_dir, "Web Data")
        if os.path.isfile(web_data):
            if not really_delete:
                try:
                    conn = sqlite3.connect(f"file:{web_data}?mode=ro", uri=True)
                    cur = conn.cursor()
                    cur.execute("SELECT count(*) FROM token_service;")
                    cnt = cur.fetchone()[0]
                    conn.close()
                    if cnt > 0:
                        yield (cnt * 256, f"{web_data} (token_service: {cnt})", "PREVIEW")
                except sqlite3.Error:
                    pass
            else:
                try:
                    conn = sqlite3.connect(web_data, timeout=5.0, isolation_level=None)
                    try:
                        conn.execute("PRAGMA busy_timeout = 5000;")
                        existing_tables = {
                            r[0]
                            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                        }
                        target_tables = [
                            t for t in ("token_service", "autofill_sync_metadata", "autofill_model_type_state")
                            if t in existing_tables
                        ]
                        if target_tables:
                            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                            for tbl in target_tables:
                                conn.execute(f"DELETE FROM {tbl};")
                            conn.execute("VACUUM;")
                            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                            yield (1024, f"{web_data} ({', '.join(target_tables)})", "VACUUMED")
                    finally:
                        conn.close()
                except sqlite3.Error as exc:
                    yield (0, web_data, f"ERROR: {exc}")

        # 4. Sanitizar account_info y google.services en Preferences solo si NO están protegidos por HMAC en Secure Preferences
        pref_path = os.path.join(self.profile_dir, "Preferences")
        sec_pref_path = os.path.join(self.profile_dir, "Secure Preferences")
        if os.path.isfile(pref_path):
            protected_roots: Set[str] = set()
            can_edit_prefs = True
            if os.path.isfile(sec_pref_path):
                try:
                    with open(sec_pref_path, "r", encoding="utf-8", errors="ignore") as sf:
                        sec_data = json.load(sf)
                    macs = sec_data.get("protection", {}).get("macs", {})
                    if isinstance(macs, dict):
                        protected_roots = set(macs.keys())
                except Exception:
                    can_edit_prefs = False
            if can_edit_prefs:
                try:
                    with open(pref_path, "r", encoding="utf-8", errors="ignore") as f:
                        pdata = json.load(f)
                    changed = False
                    if "account_info" not in protected_roots and isinstance(pdata.get("account_info"), list) and pdata["account_info"]:
                        pdata["account_info"] = []
                        changed = True
                    if "google" not in protected_roots and isinstance(pdata.get("google"), dict) and "services" in pdata["google"]:
                        gserv = pdata["google"]["services"]
                        if isinstance(gserv, dict):
                            for k in ("account_id", "username", "signin_scoped_device_id", "signin"):
                                if k in gserv:
                                    del gserv[k]
                                    changed = True
                    if changed:
                        fd, tmp_pref = tempfile.mkstemp(prefix=".prefs_", suffix=".tmp", dir=self.profile_dir)
                        try:
                            with os.fdopen(fd, "w", encoding="utf-8") as f:
                                json.dump(pdata, f, separators=(",", ":"))
                                f.flush()
                                os.fsync(f.fileno())
                            os.chmod(tmp_pref, 0o600)
                            os.replace(tmp_pref, pref_path)
                        finally:
                            if os.path.exists(tmp_pref):
                                try:
                                    os.unlink(tmp_pref)
                                except OSError:
                                    pass
                        yield (512, f"{pref_path} (account_info)", "DELETED")
                except Exception as exc:
                    yield (0, pref_path, f"ERROR: {exc}")

        # 5. Sanitizar caché GAIA del perfil en Local State (preservando os_crypt y otros perfiles)
        user_data_dir = os.path.dirname(self.profile_dir)
        prof_folder = os.path.basename(self.profile_dir)
        local_state_path = os.path.join(user_data_dir, "Local State")
        if os.path.isfile(local_state_path):
            try:
                with open(local_state_path, "r", encoding="utf-8", errors="ignore") as f:
                    ls_data = json.load(f)
                info_cache = ls_data.get("profile", {}).get("info_cache", {})
                meta = info_cache.get(prof_folder) if isinstance(info_cache, dict) else None
                if isinstance(meta, dict):
                    ls_changed = False
                    for gk in self.GAIA_CACHE_KEYS:
                        if gk in meta:
                            del meta[gk]
                            ls_changed = True
                    if ls_changed:
                        if not really_delete:
                            yield (256, f"{local_state_path} ({prof_folder})", "PREVIEW")
                        else:
                            fd, tmp_ls = tempfile.mkstemp(prefix=".localstate_", suffix=".tmp", dir=user_data_dir)
                            try:
                                with os.fdopen(fd, "w", encoding="utf-8") as f:
                                    json.dump(ls_data, f, separators=(",", ":"))
                                    f.flush()
                                    os.fsync(f.fileno())
                                os.chmod(tmp_ls, 0o600)
                                os.replace(tmp_ls, local_state_path)
                            finally:
                                if os.path.exists(tmp_ls):
                                    try:
                                        os.unlink(tmp_ls)
                                    except OSError:
                                        pass
                            yield (256, f"{local_state_path} ({prof_folder})", "DELETED")
            except Exception as exc:
                yield (0, local_state_path, f"ERROR: {exc}")


class ScriptRunnerWorker(CancellableThread):
    """Ejecuta un script bash y emite su salida línea por línea en tiempo real a la consola."""
    sig_line = pyqtSignal(str, str)
    sig_finished = pyqtSignal(bool, str)

    def __init__(self, script_path: str, use_sudo: bool = False, parent=None):
        super().__init__(parent)
        self.script_path = script_path
        self.use_sudo = use_sudo
        self._proc = None

    def run(self):
        start_time = time.time()
        cmd = ["bash", self.script_path]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )

            for line in iter(self._proc.stdout.readline, ''):
                if self.is_cancelled():
                    self._proc.terminate()
                    self.sig_line.emit("⏹️ Script cancelado por el usuario.", "warning")
                    break
                stripped = line.rstrip()
                if stripped:
                    lvl = "info"
                    if "TOTAL LIBERADO" in stripped:
                        lvl = "success"
                    elif "ERROR" in stripped or "Permission denied" in stripped:
                        lvl = "error"
                    elif "===" in stripped or "---" in stripped:
                        lvl = "header"
                    self.sig_line.emit(f"  {stripped}", lvl)

            self._proc.stdout.close()
            ret = self._proc.wait()
            duration = time.time() - start_time
            if ret == 0:
                self.sig_line.emit(f"✅ Script finalizado con éxito en {duration:.1f}s.", "success")
                self.sig_finished.emit(True, "Completado")
            else:
                self.sig_line.emit(f"⚠️ Script finalizó con código {ret}.", "warning")
                self.sig_finished.emit(False, f"Código {ret}")

        except Exception as e:
            self.sig_line.emit(f"❌ Error al ejecutar script: {e}", "error")
            self.sig_finished.emit(False, str(e))

    def cancel(self):
        super().cancel()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass


# ── 4. MODELO DE LIMPIADORES Y OPCIONES (CLEANER & OPTIONS) ───────────────────
class CleanerOption:
    def __init__(
        self,
        opt_id: str,
        label: str,
        description: str,
        actions: List[BleachAction],
        default_checked: bool = True,
        is_warning: bool = False,
        warning_msg: str = "",
        profile_dir: str = "",
        browser: str = "",
    ):
        self.opt_id = opt_id
        self.label = label
        self.description = description
        self.actions = actions
        self.default_checked = default_checked
        self.is_warning = is_warning
        self.warning_msg = warning_msg
        self.profile_dir = profile_dir
        self.browser = browser


class CleanerCategory:
    def __init__(self, cat_id: str, label: str, icon: str, description: str):
        self.cat_id = cat_id
        self.label = label
        self.icon = icon
        self.description = description
        self.options: List[CleanerOption] = []

    def add_option(self, option: CleanerOption):
        self.options.append(option)


# ── 5. DESCUBRIMIENTO DINÁMICO MULTI-PERFIL CHROMIUM ──────────────────────────
def discover_chromium_profiles(base_config_dir: str, base_cache_dir: str) -> List[Dict[str, Any]]:
    """
    Descubre dinámicamente todos los perfiles en un navegador Chromium (Chrome / Brave).
    Extrae el nombre legible del perfil desde Preferences o Local State.
    """
    profiles: List[Dict[str, Any]] = []
    if not os.path.exists(base_config_dir):
        return profiles

    # Leer Local State para nombres de perfiles si está disponible
    local_state_file = os.path.join(base_config_dir, "Local State")
    profile_info_cache = {}
    if os.path.exists(local_state_file):
        try:
            with open(local_state_file, "r", encoding="utf-8", errors="ignore") as f:
                ls_data = json.load(f)
                profile_info_cache = ls_data.get("profile", {}).get("info_cache", {})
        except Exception:
            pass

    for entry in os.listdir(base_config_dir):
        if entry == "Default" or entry.startswith("Profile "):
            config_profile_dir = os.path.join(base_config_dir, entry)
            if not os.path.isdir(config_profile_dir):
                continue

            cache_profile_dir = os.path.join(base_cache_dir, entry)

            # Extraer nombre legible
            display_name = entry
            if entry in profile_info_cache:
                info = profile_info_cache[entry]
                name_val = info.get("name")
                email_val = info.get("user_name")
                if name_val and email_val and name_val != email_val:
                    display_name = f"{name_val} ({email_val})"
                elif name_val:
                    display_name = name_val
                elif email_val:
                    display_name = email_val
            else:
                # Intentar leer desde Preferences local
                pref_file = os.path.join(config_profile_dir, "Preferences")
                if os.path.exists(pref_file):
                    try:
                        with open(pref_file, "r", encoding="utf-8", errors="ignore") as pf:
                            p_data = json.load(pf)
                            name_val = p_data.get("profile", {}).get("name")
                            if name_val:
                                display_name = name_val
                    except Exception:
                        pass

            profiles.append({
                "folder_name": entry,
                "display_name": display_name,
                "config_path": config_profile_dir,
                "cache_path": cache_profile_dir
            })

    # Ordenar: Default primero, luego Profile 1..N
    def sort_key(p):
        fn = p["folder_name"]
        if fn == "Default":
            return (0, 0)
        if fn.startswith("Profile "):
            try:
                return (1, int(fn.split()[1]))
            except ValueError:
                return (1, 999)
        return (2, fn)

    profiles.sort(key=sort_key)
    return profiles


def build_chromium_cleaner_category(
    cat_id: str,
    browser_label: str,
    browser_icon: str,
    config_base: str,
    cache_base: str
) -> Optional[CleanerCategory]:
    """Construye un CleanerCategory con soporte multi-perfil para un navegador."""
    config_dir = os.path.expanduser(config_base)
    cache_dir = os.path.expanduser(cache_base)

    if not os.path.exists(config_dir) and not os.path.exists(cache_dir):
        return None

    profiles = discover_chromium_profiles(config_dir, cache_dir)
    if not profiles:
        return None

    cat = CleanerCategory(
        cat_id=cat_id,
        label=f"{browser_label} ({len(profiles)} Perfiles)",
        icon=browser_icon,
        description=f"Limpieza granular multi-perfil de {browser_label}. Extensiones y Bitwarden 100% blindados."
    )

    # 1. Opciones Globales del Navegador (Caché Base / Crash Reports)
    global_actions = [
        ActionDelete(os.path.join(config_dir, "Crashpad"), "walk.all", "Crashpad global"),
        ActionDelete(os.path.join(config_dir, "Crash Reports"), "walk.all", "Crash Reports global"),
        ActionDelete(os.path.join(config_dir, "component_crx_cache"), "walk.all", "Component CRX Cache"),
        ActionDelete(os.path.join(config_dir, "GraphiteDawnCache"), "walk.all", "Graphite Dawn Cache"),
        ActionDelete(os.path.join(config_dir, "GrShaderCache"), "walk.all", "GrShader Cache"),
        ActionDelete(os.path.join(config_dir, "ShaderCache"), "walk.all", "Shader Cache global")
    ]
    cat.add_option(CleanerOption(
        opt_id=f"{cat_id}__global_cache",
        label="🌐 Caché Global & Crashpad del Sistema",
        description="Elimina informes de fallos y caché compartida de shaders de la aplicación.",
        actions=global_actions,
        default_checked=True
    ))

    # 2. Opciones por cada Perfil Detectado
    for p in profiles:
        fn = p["folder_name"]
        dn = p["display_name"]
        cp = p["config_path"]
        cached = p["cache_path"]
        profile_option_idx = len(cat.options)

        # 2.1 Caché Web Principal & Code Cache
        web_cache_actions = [
            ActionDelete(os.path.join(cached, "Cache"), "walk.all", "Caché HTTP"),
            ActionDelete(os.path.join(cached, "Code Cache"), "walk.all", "Code Cache JS/Wasm"),
            ActionDelete(os.path.join(cached, "image_cache"), "walk.all", "Image Cache"),
            ActionDelete(os.path.join(cp, "Cache"), "walk.all", "Caché de perfil"),
            ActionDelete(os.path.join(cp, "Code Cache"), "walk.all", "Code Cache de perfil")
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__web_cache",
            label=f"⚡ Caché Web — [{dn}]",
            description=f"Elimina archivos temporales de páginas web, JS compilado e imágenes en {dn}.",
            actions=web_cache_actions,
            default_checked=True
        ))

        # 2.2 GPU & Shader Cache
        gpu_actions = [
            ActionDelete(os.path.join(cp, "GPUCache"), "walk.all", "GPUCache"),
            ActionDelete(os.path.join(cp, "DawnCache"), "walk.all", "DawnCache"),
            ActionDelete(os.path.join(cp, "ShaderCache"), "walk.all", "ShaderCache"),
            ActionDelete(os.path.join(cp, "GrShaderCache"), "walk.all", "GrShaderCache")
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__gpu_cache",
            label=f"🎮 GPU & Shader Cache — [{dn}]",
            description=f"Caché de aceleración gráfica y shaders WebGL en {dn}.",
            actions=gpu_actions,
            default_checked=True
        ))

        # 2.3 Service Worker Cache Storage
        # Fix BUG-01 (auditoría 2026-09): Chromium guarda el caché de Service Worker de
        # extensiones MV3 (Bitwarden) bajo directorios con hash de origen, sin el ID de la
        # extensión en texto plano: el allowlist textual no puede aislarlo. Si el perfil
        # tiene una extensión protegida instalada, se OMITE toda la limpieza de Service
        # Worker (fail-safe) y se advierte explícitamente en la descripción.
        sw_skipped = profile_has_protected_extension(cp)
        sw_actions = [] if sw_skipped else [
            ActionDelete(os.path.join(cp, "Service Worker", "CacheStorage"), "walk.all", "Service Worker Cache"),
            ActionDelete(os.path.join(cp, "Service Worker", "ScriptCache"), "walk.all", "Service Worker ScriptCache")
        ]
        sw_label = f"🛠️ Service Workers Storage — [{dn}]"
        sw_desc = (
            f"⚠️ OMITIDO — perfil con extensiones protegidas (Bitwarden); el caché de Service "
            f"Worker no es identificable de forma segura en Chromium." if sw_skipped
            else f"Caché offline de aplicaciones web en {dn} (preservando bases de datos de extensiones)."
        )
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__service_workers",
            label=sw_label,
            description=sw_desc,
            actions=sw_actions,
            default_checked=True
        ))

        # 2.4 SQLite VACUUM (Optimización sin pérdida de datos)
        vacuum_actions = [
            ActionVacuum(os.path.join(cp, "History"), "VACUUM History"),
            ActionVacuum(os.path.join(cp, "Cookies"), "VACUUM Cookies"),
            ActionVacuum(os.path.join(cp, "Network", "Cookies"), "VACUUM Network Cookies"),
            ActionVacuum(os.path.join(cp, "Favicons"), "VACUUM Favicons"),
            ActionVacuum(os.path.join(cp, "Top Sites"), "VACUUM Top Sites"),
            ActionVacuum(os.path.join(cp, "Shortcuts"), "VACUUM Shortcuts")
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__sqlite_vacuum",
            label=f"🗄️ SQLite VACUUM (Desfragmentar) — [{dn}]",
            description=f"Desfragmenta bases de datos SQLite en {dn} para reducir tamaño y acelerar consultas sin borrar nada.",
            actions=vacuum_actions,
            default_checked=True
        ))

        # 2.5 Todo el Historial del Perfil (incluyendo WAL/SHM, sin tocar cookies, logins ni plugins)
        history_actions = [
            ActionDelete(os.path.join(cp, "History"), "file", "Historial de navegación"),
            ActionDelete(os.path.join(cp, "History-journal"), "file", "Journal de historial"),
            ActionDelete(os.path.join(cp, "History-wal"), "file", "WAL de historial"),
            ActionDelete(os.path.join(cp, "History-shm"), "file", "SHM de historial"),
            ActionDelete(os.path.join(cp, "Visited Links"), "file", "Enlaces visitados"),
            ActionDelete(os.path.join(cp, "Top Sites"), "file", "Sitios más visitados"),
            ActionDelete(os.path.join(cp, "Top Sites-journal"), "file", "Journal de sitios más visitados"),
            ActionDelete(os.path.join(cp, "Top Sites-wal"), "file", "WAL de sitios más visitados"),
            ActionDelete(os.path.join(cp, "Top Sites-shm"), "file", "SHM de sitios más visitados"),
            ActionDelete(os.path.join(cp, "Shortcuts"), "file", "Atajos de barra de direcciones"),
            ActionDelete(os.path.join(cp, "Shortcuts-journal"), "file", "Journal de atajos"),
            ActionDelete(os.path.join(cp, "Shortcuts-wal"), "file", "WAL de atajos"),
            ActionDelete(os.path.join(cp, "Shortcuts-shm"), "file", "SHM de atajos"),
            ActionDelete(os.path.join(cp, "Network Action Predictor"), "file", "Predictor de URLs"),
            ActionDelete(os.path.join(cp, "Network Action Predictor-journal"), "file", "Journal de predictor"),
            ActionDelete(os.path.join(cp, "Media History"), "file", "Historial multimedia"),
            ActionDelete(os.path.join(cp, "Media History-journal"), "file", "Journal multimedia"),
            ActionDelete(os.path.join(cp, "DIPS"), "file", "DIPS"),
            ActionDelete(os.path.join(cp, "DIPS-journal"), "file", "DIPS journal"),
            ActionDelete(os.path.join(cp, "DIPS-wal"), "file", "DIPS WAL"),
            ActionDelete(os.path.join(cp, "DIPS-shm"), "file", "DIPS SHM"),
            ActionDelete(os.path.join(cp, "History Provider Cache"), "file", "History Provider Cache"),
            ActionDelete(os.path.join(cp, "Favicons"), "file", "Favicons"),
            ActionDelete(os.path.join(cp, "Favicons-journal"), "file", "Favicons journal"),
            ActionDelete(os.path.join(cp, "Favicons-wal"), "file", "Favicons WAL"),
            ActionDelete(os.path.join(cp, "Favicons-shm"), "file", "Favicons SHM"),
            ActionDelete(os.path.join(cp, "Sessions_Encrypted"), "walk.all", "Sesiones cifradas (Chrome 158+)"),
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__history",
            label=f"📜 Todo el Historial — [{dn}]",
            description=(
                f"Elimina el historial de navegación (incluyendo SQLite WAL/SHM), enlaces visitados y sitios frecuentes en {dn}. "
                f"Conserva intactas cookies, sesiones iniciadas, autocompletado y plugins."
            ),
            actions=history_actions,
            default_checked=False,
            is_warning=True,
            warning_msg="Se borrará el historial de navegación de este perfil (cierra el navegador antes)."
        ))

        # 2.5b Logout Google & Sesiones Activas (Cookies, Sessions, token_service, account_info)
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__google_logout",
            label=f"🔓 Logout Google & Sesiones — [{dn}]",
            description=(
                f"Cierra sesión de cuentas Google y sitios web en {dn} purgando Cookies, Sessions, Accounts, "
                f"Sync Data, token_service (Web Data) y account_info (Preferences). Bitwarden, Bookmarks y autofill siguen 100% blindados."
            ),
            actions=[ActionChromeLogout(cp, f"Logout Google ({dn})")],
            default_checked=False,
            is_warning=True,
            warning_msg="Cerrará la sesión de Google y sitios web en este perfil (Bitwarden y Bookmarks intactos)."
        ))

        # 2.6 Caché de Plugins (excepto Bitwarden y datos de sesión de extensiones)
        plugin_cache_actions = [
            ActionDelete(os.path.join(cp, "Pepper Data"), "walk.all", "Pepper Data de plugins"),
            ActionDelete(os.path.join(cp, "File System", "Plugins"), "walk.all", "File System de plugins"),
        ]
        if not sw_skipped:
            plugin_cache_actions.append(
                ActionDelete(os.path.join(cp, "Service Worker", "ScriptCache"), "walk.all", "ScriptCache de plugins")
            )
        plugin_desc = (
            f"Limpia cachés temporales de plugins en {dn}. Bitwarden, extensiones instaladas y sus datos de sesión/2FA "
            f"permanecen 100% blindados."
        )
        if sw_skipped:
            plugin_desc += " (ScriptCache omitido por presencia de Bitwarden)."
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__plugin_cache",
            label=f"🧩 Caché de Plugins (excepto Bitwarden) — [{dn}]",
            description=plugin_desc,
            actions=plugin_cache_actions,
            default_checked=False,
            is_warning=True,
            warning_msg="Limpia solo cachés temporales de plugins; Bitwarden y sesiones 2FA siguen protegidos."
        ))

        for _opt in cat.options[profile_option_idx:]:
            _opt.profile_dir = cp
            _opt.browser = _CAT_TO_BROWSER.get(cat_id, "")

    return cat


def build_system_cleaner_category() -> CleanerCategory:
    """Construye las opciones de limpieza del Sistema Operativo Linux."""
    cat = CleanerCategory(
        cat_id="linux_system",
        label="🐧 Sistema Linux & Entorno de Usuario",
        icon="🐧",
        description="Limpieza de miniaturas, papeleras del sistema y de montajes /mnt/, y temporales seguros."
    )

    # 1. Miniaturas (Thumbnails)
    cat.add_option(CleanerOption(
        opt_id="system__thumbnails",
        label="🖼️ Caché de Miniaturas (Thumbnails)",
        description="Elimina miniaturas generadas por el administrador de archivos en ~/.cache/thumbnails/.",
        actions=[
            ActionDelete(os.path.expanduser("~/.cache/thumbnails"), "walk.all", "Thumbnails ~/.cache")
        ],
        default_checked=True
    ))

    # 2. Papelera de Reciclaje de Usuario
    cat.add_option(CleanerOption(
        opt_id="system__trash",
        label="🗑️ Papelera del Sistema (~/.local/share/Trash)",
        description="Vacía los archivos de la papelera en ~/.local/share/Trash/ (files, expunged, info).",
        actions=[
            ActionDelete(os.path.expanduser("~/.local/share/Trash/files"), "walk.all", "Papelera Files"),
            ActionDelete(os.path.expanduser("~/.local/share/Trash/info"), "walk.all", "Papelera Info"),
            ActionDelete(os.path.expanduser("~/.local/share/Trash/expunged"), "walk.all", "Papelera Expunged")
        ],
        default_checked=False,
        is_warning=True,
        warning_msg="Los archivos en la papelera del sistema serán eliminados permanentemente."
    ))

    # 3. Papeleras de Montajes en /mnt/
    cat.add_option(CleanerOption(
        opt_id="system__mnt_trash",
        label="💾 Papeleras en Montajes /mnt/ (.recycle, .Trash-*)",
        description="Busca y vacía carpetas .recycle y .Trash-* en puntos de montaje /mnt/ (discos externos y red) con timeout anti-cuelgues. Requiere Sudo para permisos de root.",
        actions=[
            ActionTrashMounts("Papeleras en /mnt/*")
        ],
        default_checked=False,
        is_warning=True,
        warning_msg="Elimina permanentemente papeleras en unidades montadas de /mnt/. Se recomienda activar Modo Sudo."
    ))

    # 3.1. Papelera Remota en HP45
    cat.add_option(CleanerOption(
        opt_id="system__hp45_trash",
        label="💻 Papelera Remota HP45 (~/.local/share/Trash)",
        description="Vacía los archivos de la papelera en la laptop secundaria HP45 (192.168.1.205) vía SSH.",
        actions=[
            ActionRemoteTrash("Papelera Remota HP45")
        ],
        default_checked=False,
        is_warning=True,
        warning_msg="Los archivos en la papelera de la laptop HP45 serán eliminados permanentemente vía SSH."
    ))

    # 4. Temporales Seguros de Usuario en /tmp
    cat.add_option(CleanerOption(
        opt_id="system__user_tmp",
        label="🧹 Archivos Temporales de Usuario (/tmp)",
        description="Elimina sockets efímeros y archivos temporales creados por el usuario en /tmp.",
        actions=[
            ActionDelete(f"/tmp/hsperfdata_{CURRENT_USER}", "walk.all", "Java TMP"),
            ActionDelete(f"/tmp/.org.chromium.Chromium.*", "glob", "Chromium TMP Sockets"),
            ActionDelete(f"/tmp/.org.chromium.*", "glob", "Chromium TMP Files")
        ],
        default_checked=True
    ))

    # 5. Logs Rotados y Crash Dumps de Usuario
    cat.add_option(CleanerOption(
        opt_id="system__user_logs",
        label="📋 Crash Dumps & Logs Efímeros",
        description="Elimina archivos de volcado de fallos y logs antiguos en ~/.local/share/xorg/ y caché.",
        actions=[
            ActionDelete(os.path.expanduser("~/.cache/fontconfig"), "walk.all", "Fontconfig cache"),
            ActionDelete(os.path.expanduser("~/.cache/mesa_shader_cache"), "walk.all", "Mesa Shader Cache"),
            ActionDelete(os.path.expanduser("~/.cache/gstreamer-1.0"), "walk.all", "Gstreamer cache")
        ],
        default_checked=True
    ))

    # 6. Limpieza Profunda APT (BleachBit APT Cleaner)
    cat.add_option(CleanerOption(
        opt_id="system__apt_cache",
        label="📦 Caché de Paquetes APT (BleachBit APT)",
        description="Limpia paquetes .deb obsoletos y descargados en /var/cache/apt/archives/. Requiere Sudo.",
        actions=[
            ActionCommand(["apt-get", "clean"], "Limpieza de caché APT vía apt-get clean", require_sudo=True),
            ActionDelete("/var/cache/apt/archives/*.deb", "glob", "Paquetes .deb descargados")
        ],
        default_checked=True,
        is_warning=True,
        warning_msg="Limpia los archivos .deb descargados. Requiere permisos Sudo."
    ))

    # 7. Compactación de Journals de Systemd
    cat.add_option(CleanerOption(
        opt_id="system__journal_vacuum",
        label="📑 Compactación de Logs Systemd Journal",
        description="Compacta y retiene solo los últimos 3 días del historial de systemd journalctl.",
        actions=[
            ActionCommand(["journalctl", "--vacuum-time=3d"], "Compactar logs de systemd a 3 días", require_sudo=True)
        ],
        default_checked=True,
        is_warning=True,
        warning_msg="Elimina registros de systemd anteriores a 3 días."
    ))

    # 8. Volcados de Fallos y Core Dumps
    cat.add_option(CleanerOption(
        opt_id="system__crash_reports",
        label="💥 Informes de Fallos & Core Dumps del Sistema",
        description="Elimina informes de error del kernel y volcados de memoria en /var/crash/ y systemd coredump.",
        actions=[
            ActionDelete("/var/crash/*", "glob", "Crash reports del sistema"),
            ActionDelete("/var/lib/systemd/coredump/*", "glob", "Systemd core dumps")
        ],
        default_checked=True
    ))

    # 9. Logs Comprimidos y Rotados del Sistema
    cat.add_option(CleanerOption(
        opt_id="system__rotated_system_logs",
        label="🗜️ Logs Rotados y Comprimidos (/var/log/*.gz)",
        description="Elimina archivos de registro antiguos comprimidos y rotados en /var/log/.",
        actions=[
            ActionDelete("/var/log/*.gz", "glob", "Logs comprimidos .gz"),
            ActionDelete("/var/log/*.1", "glob", "Logs rotados .1"),
            ActionDelete("/var/log/*.old", "glob", "Logs antiguos .old")
        ],
        default_checked=True
    ))

    # 10. Cachés de Entornos de Desarrollo (Pip / NPM / Yarn)
    cat.add_option(CleanerOption(
        opt_id="system__dev_caches",
        label="⚙️ Cachés de Desarrollo (Pip, NPM, Yarn)",
        description="Elimina cachés de paquetes temporales de Python (pip), Node.js (npm cacache) y Yarn.",
        actions=[
            ActionDelete(os.path.expanduser("~/.cache/pip"), "walk.all", "Caché de Pip"),
            ActionDelete(os.path.expanduser("~/.npm/_cacache"), "walk.all", "Caché de NPM"),
            ActionDelete(os.path.expanduser("~/.cache/yarn"), "walk.all", "Caché de Yarn")
        ],
        default_checked=False
    ))

    return cat


# ── 6. WORKER ASÍNCRONO MULTIHILO (CLEANER WORKER) ────────────────────────────
class CleanerWorker(CancellableThread):
    """
    Worker que ejecuta el escaneo (preview) o la limpieza real
    siguiendo la arquitectura y generadores de BleachBit.
    """
    sig_log = pyqtSignal(str, str)          # (mensaje, nivel: info, success, warning, error, header)
    sig_progress = pyqtSignal(int, int)     # (actual, total)
    sig_stats = pyqtSignal(int, int, int, int) # (bytes_freed, files_processed, errors, protected_count)
    sig_finished = pyqtSignal(dict)         # resumen final

    def __init__(
        self,
        selected_options: List[CleanerOption],
        really_delete: bool,
        use_sudo: bool = False,
        auto_close_browsers: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.selected_options = selected_options
        self.really_delete = really_delete
        self.use_sudo = use_sudo
        self.auto_close_browsers = auto_close_browsers
        self.total_bytes = 0
        self.total_files = 0
        self.total_errors = 0
        self.total_protected = 0
        self.blocked_browsers: Set[str] = set()
        self.sync_warning_profiles: List[str] = history_sync_warnings(selected_options)

    _BROWSER_BINARIES = {
        "chrome": frozenset({"chrome", "google-chrome", "google-chrome-stable"}),
        "brave": frozenset({"brave", "brave-browser", "brave-browser-stable"}),
    }
    _BROWSER_CONFIG_DIRS = {
        "chrome": os.path.expanduser("~/.config/google-chrome"),
        "brave": os.path.expanduser("~/.config/BraveSoftware/Brave-Browser"),
    }

    def _target_browsers(self) -> Set[str]:
        targets: Set[str] = set()
        for opt in self.selected_options:
            if opt.opt_id.startswith("google_chrome__"):
                targets.add("chrome")
            elif opt.opt_id.startswith("brave_browser__"):
                targets.add("brave")
        return targets

    def _find_running_browsers(self, target_browsers: Optional[Set[str]] = None) -> Dict[str, List[psutil.Process]]:
        targets = target_browsers if target_browsers is not None else {"chrome", "brave"}
        found: Dict[str, List[psutil.Process]] = {b: [] for b in targets}
        if not targets:
            return found
        my_uid = os.getuid()
        for proc in psutil.process_iter(["name", "exe", "uids"]):
            try:
                uids = proc.info.get("uids")
                if uids is not None and uids.real != my_uid:
                    continue
                exe_name = os.path.basename(proc.info.get("exe") or "").lower().removesuffix(" (deleted)")
                proc_name = (proc.info.get("name") or "").lower()
                for b_key in targets:
                    bins = self._BROWSER_BINARIES[b_key]
                    if exe_name in bins or proc_name in bins:
                        found[b_key].append(proc)
                        break
            except Exception:
                pass
        return found

    def run(self):
        """Garantiza cierre + journal incluso ante una excepción fatal del worker."""
        try:
            self._run_clean()
        except Exception as exc:
            tb = traceback.format_exc()
            self.total_errors += 1
            self.sig_log.emit(f"❌ Excepción fatal en CleanerWorker: {exc}", "error")
            print(tb, file=sys.stderr, flush=True)
            log_sre_action(
                action="bleachbit_clean_failed" if self.really_delete else "bleachbit_preview_failed",
                target=f"{len(self.selected_options)} opciones",
                result="FAILED",
                detail=tb[-1500:],
                extra={"status": "FAILED", "errors": self.total_errors},
            )
            self.sig_finished.emit({
                "mode": "real" if self.really_delete else "preview",
                "status": "FAILED",
                "total_bytes": self.total_bytes,
                "total_files": self.total_files,
                "total_errors": self.total_errors,
                "total_protected": self.total_protected,
                "sync_warning_profiles": list(self.sync_warning_profiles),
                "blocked_browsers": sorted(self.blocked_browsers),
                "duration_ms": 0,
                "cancelled": False,
            })

    def _run_clean(self):
        mode_str = "LIMPIEZA REAL" if self.really_delete else "VISTA PREVIA / DRY-RUN"
        sudo_tag = " [MODO SUDO]" if self.use_sudo else ""
        self.sig_log.emit(f"🚀 Iniciando {mode_str}{sudo_tag} con {len(self.selected_options)} opciones seleccionadas...", "header")
        start_time = time.time()
        start_ok = log_sre_action(
            action="bleachbit_clean_start" if self.really_delete else "bleachbit_preview_start",
            target=f"{len(self.selected_options)} opciones",
            result="STARTED",
            detail="IDs: " + ", ".join(opt.opt_id for opt in self.selected_options)[:1800],
        )
        if not start_ok:
            self.sig_log.emit(
                "⚠️ No se pudo escribir el journal de inicio; el resultado podría no quedar auditado.",
                "warning",
            )

        # Contar total de acciones para la barra de progreso
        total_actions = sum(len(opt.actions) for opt in self.selected_options)
        current_action_idx = 0

        # Verificar o cerrar únicamente los navegadores marcados antes de limpiar
        blocked_browsers = self.blocked_browsers
        if self.really_delete:
            targets = self._target_browsers()
            running_by_browser = self._find_running_browsers(targets)
            active_browsers = [b for b, procs in running_by_browser.items() if procs]
            if active_browsers:
                if self.auto_close_browsers:
                    self.sig_log.emit(
                        f"🔄 Cerrando navegadores objetivo ({', '.join(sorted(active_browsers))}) antes de limpiar SQLite/WAL...",
                        "warning",
                    )
                    for b_key in active_browsers:
                        procs = running_by_browser[b_key]
                        for p in procs:
                            try:
                                p.terminate()
                            except Exception:
                                pass
                        _gone, alive = psutil.wait_procs(procs, timeout=6.0)
                        if alive:
                            for p in alive:
                                try:
                                    p.kill()
                                except Exception:
                                    pass
                            _gone2, still_alive = psutil.wait_procs(alive, timeout=3.0)
                        else:
                            still_alive = []

                        if still_alive:
                            blocked_browsers.add(b_key)
                            self.total_errors += 1
                            self.sig_log.emit(
                                f"❌ {b_key} no cerró tras SIGKILL ({len(still_alive)} proc); se omite para evitar corrupción SQLite.",
                                "error",
                            )
                        else:
                            cfg_dir = self._BROWSER_CONFIG_DIRS.get(b_key)
                            if cfg_dir and os.path.isdir(cfg_dir):
                                for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
                                    lp = os.path.join(cfg_dir, lock_name)
                                    if os.path.lexists(lp):
                                        try:
                                            os.unlink(lp)
                                        except OSError:
                                            pass
                            self.sig_log.emit(f"🟢 {b_key} cerrado de forma determinista.", "success")
                else:
                    self.sig_log.emit(
                        f"⚠️ Advertencia: Procesos activos ({', '.join(sorted(active_browsers))}). "
                        "Los archivos bloqueados en uso serán omitidos de forma segura.", "warning"
                    )

        for opt in self.selected_options:
            if opt.opt_id.startswith("google_chrome__") and "chrome" in blocked_browsers:
                continue
            if opt.opt_id.startswith("brave_browser__") and "brave" in blocked_browsers:
                continue
            if self.is_cancelled():
                self.sig_log.emit("⏹️ Operación cancelada por el usuario.", "warning")
                break

            self.sig_log.emit(f"📂 Procesando: {opt.label}", "info")

            for action in opt.actions:
                if self.is_cancelled():
                    break

                current_action_idx += 1
                self.sig_progress.emit(current_action_idx, max(1, total_actions))

                processed = 0
                try:
                    for bytes_freed, path, status in action.execute(self.really_delete, use_sudo=self.use_sudo):
                        if self.is_cancelled():
                            break
                        processed += 1

                        if status == "PROTECTED":
                            self.total_protected += 1
                        elif status in ("DELETED", "PREVIEW") or status.startswith("DELETED (sudo)"):
                            self.total_bytes += bytes_freed
                            self.total_files += 1
                            if "sudo" in status:
                                self.sig_log.emit(f"  🔑 [SUDO] Eliminado: {os.path.basename(path)} ({format_bytes(bytes_freed)})", "success")
                            if self.total_files % 50 == 0:
                                self.sig_stats.emit(self.total_bytes, self.total_files, self.total_errors, self.total_protected)
                        elif status == "VACUUMED":
                            self.total_bytes += bytes_freed
                            self.total_files += 1
                            self.sig_log.emit(f"  ✨ [VACUUM] Base de datos compactada: {os.path.basename(path)} (Liberados: {format_bytes(bytes_freed)})", "success")
                        elif status.startswith("ERROR"):
                            self.total_errors += 1
                            self.sig_log.emit(f"  ❌ Error en {os.path.basename(path)}: {status}", "error")
                        elif status.startswith("PERMISSION_DENIED"):
                            self.total_errors += 1
                            self.sig_log.emit(f"  🔒 Permiso denegado en {path}. {status}", "warning")

                except Exception as exc:
                    self.total_errors += 1
                    self.sig_log.emit(f"  ❌ Excepción en acción: {exc}", "error")
                if processed == 0:
                    self.sig_log.emit(f"  ↪ {action.description}: 0 rutas resueltas", "info")

            self.sig_stats.emit(self.total_bytes, self.total_files, self.total_errors, self.total_protected)

        duration_ms = int((time.time() - start_time) * 1000)
        if self.is_cancelled():
            status = "CANCELLED"
        elif self.really_delete and (
            self.total_errors > 0
            or self.blocked_browsers
            or self.sync_warning_profiles
            or self.total_files == 0
        ):
            status = "COMPLETED_WITH_WARNINGS"
        else:
            status = "COMPLETED"

        summary = {
            "mode": "real" if self.really_delete else "preview",
            "status": status,
            "total_bytes": self.total_bytes,
            "total_files": self.total_files,
            "total_errors": self.total_errors,
            "total_protected": self.total_protected,
            "sync_warning_profiles": list(self.sync_warning_profiles),
            "blocked_browsers": sorted(self.blocked_browsers),
            "duration_ms": duration_ms,
            "cancelled": self.is_cancelled()
        }

        # Registrar en Action Journal SRE
        journal_ok = log_sre_action(
            action="bleachbit_clean" if self.really_delete else "bleachbit_preview",
            target=f"{len(self.selected_options)} opciones",
            result=status,
            duration_ms=duration_ms,
            detail=f"Liberados: {format_bytes(self.total_bytes)}, Archivos: {self.total_files}, Errores: {self.total_errors}, Protegidos: {self.total_protected}",
            extra={
                "status": status,
                "deleted_files": self.total_files,
                "protected_skipped": self.total_protected,
                "blocked_browsers": sorted(self.blocked_browsers),
                "sync_warning_profiles": list(self.sync_warning_profiles),
                "errors": self.total_errors,
            },
        )
        if not journal_ok:
            self.sig_log.emit(
                "⚠️ No se pudo escribir action_journal.jsonl; el resultado no quedó auditado.",
                "warning",
            )

        if status == "COMPLETED_WITH_WARNINGS":
            if self.sync_warning_profiles:
                self.sig_log.emit(
                    "⚠️ Chrome Sync restaurará el historial al reabrir en: "
                    + ", ".join(os.path.basename(p) for p in self.sync_warning_profiles)
                    + ". Marca Logout o desactiva la sincronización de historial para que no vuelva.",
                    "warning",
                )
            if self.blocked_browsers:
                self.sig_log.emit(
                    "⚠️ Navegador(es) no cerrado(s), se omitió su limpieza: "
                    + ", ".join(sorted(self.blocked_browsers)),
                    "warning",
                )
            if self.total_files == 0:
                self.sig_log.emit(
                    "⚠️ 0 archivos borrados pese a haber opciones seleccionadas.",
                    "warning",
                )

        final_msg = (
            f"✅ {mode_str} {status} en {duration_ms / 1000:.2f}s | "
            f"Espacio: {format_bytes(self.total_bytes)} | "
            f"Archivos: {self.total_files} | "
            f"Bóvedas/Extensiones Protegidas: {self.total_protected}"
        )
        self.sig_log.emit(final_msg, "header")
        self.sig_finished.emit(summary)


class CheckableHeaderView(QHeaderView):
    """Cabecera de tabla con checkbox visual en columnas seleccionables para marcar/desmarcar todo."""
    checkClicked = pyqtSignal(int)

    def __init__(self, checkable_cols: Set[int], parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.checkable_cols = set(checkable_cols)
        self.col_states: Dict[int, Qt.CheckState] = {c: Qt.CheckState.Unchecked for c in self.checkable_cols}
        self.setSectionsClickable(True)

    def set_column_state(self, col: int, state: Qt.CheckState) -> None:
        if col in self.checkable_cols and self.col_states.get(col) != state:
            self.col_states[col] = state
            self.viewport().update()

    def checkbox_rect(self, logicalIndex: int) -> QRect:
        if logicalIndex not in self.checkable_cols:
            return QRect()
        x = self.sectionViewportPosition(logicalIndex)
        box_sz = 14
        return QRect(x + 6, (self.height() - box_sz) // 2, box_sz, box_sz)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            col = self.logicalIndexAt(pos)
            if col in self.checkable_cols and self.checkbox_rect(col).adjusted(-4, -6, 6, 6).contains(pos):
                self.checkClicked.emit(col)
                event.accept()
                return
        super().mousePressEvent(event)

    def sectionSizeFromContents(self, logicalIndex: int) -> QSize:
        sz = super().sectionSizeFromContents(logicalIndex)
        if logicalIndex in self.checkable_cols:
            sz.setWidth(sz.width() + 24)
        return sz

    def paintSection(self, painter, rect, logicalIndex: int) -> None:
        painter.save()
        super().paintSection(painter, rect, logicalIndex)
        painter.restore()
        if logicalIndex not in self.checkable_cols:
            return
        opt = QStyleOptionButton()
        box_sz = 14
        opt.rect = QRect(rect.left() + 6, rect.center().y() - box_sz // 2, box_sz, box_sz)
        opt.state = QStyle.StateFlag.State_Enabled
        st = self.col_states.get(logicalIndex, Qt.CheckState.Unchecked)
        if st == Qt.CheckState.Checked:
            opt.state |= QStyle.StateFlag.State_On
        elif st == Qt.CheckState.PartiallyChecked:
            opt.state |= QStyle.StateFlag.State_NoChange
        else:
            opt.state |= QStyle.StateFlag.State_Off
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, opt, painter)


# ── 7. WIDGET PRINCIPAL DE LA PESTAÑA (TAB CLEANER) ───────────────────────────
class TabCleaner(QWidget):
    """
    Pestaña 7 de FloydIA Suite: Motor de Limpieza BleachBit con soporte Multi-Perfil
    y Protección de Bóvedas de Bitwarden.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.categories: List[CleanerCategory] = []
        self.worker: Optional[CleanerWorker] = None
        self.script_worker: Optional[ScriptRunnerWorker] = None
        self._syncing_header = False
        self._proc_poll_timer = QTimer(self)
        self._proc_poll_timer.setInterval(4500)
        self._proc_poll_timer.timeout.connect(self._refresh_browser_proc_badge)
        self.init_categories()
        self.init_ui()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_browser_proc_badge()
        if not self._proc_poll_timer.isActive():
            self._proc_poll_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._proc_poll_timer.isActive():
            self._proc_poll_timer.stop()

    def init_categories(self):
        """Inicializa los limpiadores descubriendo perfiles de Chrome, Brave y Sistema."""
        self.categories.clear()

        # 1. Google Chrome Multi-Perfil
        chrome_cat = build_chromium_cleaner_category(
            cat_id="google_chrome",
            browser_label="Google Chrome",
            browser_icon="🌐",
            config_base="~/.config/google-chrome",
            cache_base="~/.cache/google-chrome"
        )
        if chrome_cat:
            self.categories.append(chrome_cat)

        # 2. Brave Browser Multi-Perfil
        brave_cat = build_chromium_cleaner_category(
            cat_id="brave_browser",
            browser_label="Brave Browser",
            browser_icon="🦁",
            config_base="~/.config/BraveSoftware/Brave-Browser",
            cache_base="~/.cache/BraveSoftware/Brave-Browser"
        )
        if brave_cat:
            self.categories.append(brave_cat)

        # 3. Sistema Operativo Linux
        sys_cat = build_system_cleaner_category()
        self.categories.append(sys_cat)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # ── CABECERA SUPERIOR & SHIELD DE PROTECCIÓN ──────────────────────────
        header_frame = QFrame()
        header_frame.setObjectName("CleanerHeader")
        header_frame.setStyleSheet(f"QFrame#CleanerHeader {{ background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 10px; }}")
        header_lay = QHBoxLayout(header_frame)
        header_lay.setContentsMargins(12, 8, 12, 8)

        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        lbl_title = QLabel("🧹 SRE BleachBit Cleaner & Multi-Profile Optimizer")
        lbl_title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        lbl_title.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")

        lbl_desc = QLabel("Motor de limpieza profunda modular. Soporta todos los perfiles independientes de Google Chrome y Brave.")
        lbl_desc.setFont(QFont("Inter", 8))
        lbl_desc.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; border: none;")
        lbl_desc.setWordWrap(True)
        title_box.addWidget(lbl_title)
        title_box.addWidget(lbl_desc)
        header_lay.addLayout(title_box, stretch=1)

        # Shield Badge Inmutable
        shield_badge = QFrame()
        shield_badge.setObjectName("ShieldBadge")
        shield_badge.setStyleSheet("QFrame#ShieldBadge { background-color: rgba(76, 168, 122, 0.14); border: 1px solid rgba(76, 168, 122, 0.35); border-radius: 6px; padding: 4px 10px; }")
        shield_lay = QHBoxLayout(shield_badge)
        shield_lay.setContentsMargins(6, 4, 6, 4)
        lbl_shield = QLabel("🛡️ Bitwarden & Extensiones: Protegidos")
        lbl_shield.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        lbl_shield.setStyleSheet(f"color: {COLOR_SUCCESS}; border: none;")
        shield_lay.addWidget(lbl_shield)
        header_lay.addWidget(shield_badge)

        layout.addWidget(header_frame)

        # ── KPI METRICS CARDS ─────────────────────────────────────────────────
        kpi_lay = QHBoxLayout()
        kpi_lay.setSpacing(10)

        self.kpi_space = self._create_kpi_card("📦 Espacio Liberable", "0.00 MB", COLOR_PRIMARY_CYAN)
        self.kpi_files = self._create_kpi_card("📄 Archivos Analizados", "0", COLOR_SECONDARY_BLUE)
        self.kpi_protected = self._create_kpi_card("🛡️ Bóvedas Blindadas", "100% Seguras", COLOR_SUCCESS)
        self.kpi_errors = self._create_kpi_card("⚠️ Omitidos / Bloqueados", "0", COLOR_WARNING)

        kpi_lay.addWidget(self.kpi_space)
        kpi_lay.addWidget(self.kpi_files)
        kpi_lay.addWidget(self.kpi_protected)
        kpi_lay.addWidget(self.kpi_errors)
        layout.addLayout(kpi_lay)

        # ── SPLITTER PRINCIPAL: ÁRBOL BLEACHBIT + CONSOLA ─────────────────────
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet(f"QSplitter::handle {{ background-color: {COLOR_BORDER}; width: 2px; }}")

        # PANEL IZQUIERDO: Árbol de Opciones
        left_widget = QWidget()
        left_lay = QVBoxLayout(left_widget)
        left_lay.setContentsMargins(0, 0, 8, 0)
        left_lay.setSpacing(8)

        # Barra de búsqueda y presets rápidos (FlowLayout responsivo)
        preset_lay = FlowLayout(h_spacing=6, v_spacing=6)
        self.btn_select_all = QPushButton("✅ Todo")
        self.btn_select_all.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.btn_select_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_all.clicked.connect(lambda: self.set_all_checked(True))

        self.btn_select_safe = QPushButton("🛡️ Solo Cachés")
        self.btn_select_safe.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.btn_select_safe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_safe.clicked.connect(self.select_safe_presets)

        self.btn_select_history = QPushButton("📜 Solo Historial")
        self.btn_select_history.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.btn_select_history.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_history.setToolTip(
            "Selecciona únicamente el historial (+WAL/SHM) de todos los perfiles (Chrome y Brave), "
            "sin tocar cookies, logins, autocompletado ni plugins."
        )
        self.btn_select_history.clicked.connect(self.select_history_presets)

        self.btn_select_logout = QPushButton("🔓 Logout Google")
        self.btn_select_logout.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.btn_select_logout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_logout.setToolTip(
            "Selecciona Historial + Logout Google/Sesiones en todos los perfiles (Bitwarden y Bookmarks blindados)."
        )
        self.btn_select_logout.clicked.connect(self.select_logout_presets)

        self.btn_select_none = QPushButton("❌ Nada")
        self.btn_select_none.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.btn_select_none.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select_none.clicked.connect(lambda: self.set_all_checked(False))

        preset_lay.addWidget(self.btn_select_all)
        preset_lay.addWidget(self.btn_select_safe)
        preset_lay.addWidget(self.btn_select_history)
        preset_lay.addWidget(self.btn_select_logout)
        preset_lay.addWidget(self.btn_select_none)
        left_lay.addLayout(preset_lay)

        # Barra de estado de navegadores + auto-cierre seguro
        browser_bar = FlowLayout(h_spacing=8, v_spacing=6)
        self.lbl_browser_proc = QLabel("🟢 Chrome/Brave: Listos")
        self.lbl_browser_proc.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.lbl_browser_proc.setStyleSheet(
            "color: #10B981; background-color: rgba(16, 185, 129, 0.12); "
            "border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;"
        )
        self.chk_auto_close = QCheckBox("🔄 Cerrar Chrome/Brave antes de limpiar")
        self.chk_auto_close.setChecked(True)
        self.chk_auto_close.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.chk_auto_close.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        self.chk_auto_close.setToolTip(
            "Envía SIGTERM a los procesos de Chrome/Brave antes de limpiar SQLite/WAL/Cookies para evitar bloqueos."
        )
        browser_bar.addWidget(self.lbl_browser_proc)
        browser_bar.addWidget(self.chk_auto_close)
        browser_bar.addStretch()
        left_lay.addLayout(browser_bar)

        # Sub-pestañas en panel izquierdo: Matriz Perfiles (limpia) | Árbol Completo & Sistema
        self.left_tabs = QTabWidget()
        self.left_tabs.setStyleSheet(f"""
            QTabWidget::pane {{ border: 1px solid {COLOR_BORDER}; border-radius: 6px; background-color: {COLOR_BG_CARD}; }}
            QTabBar::tab {{ background: {COLOR_BG_DARK}; color: {COLOR_TEXT_MUTED}; padding: 6px 12px; border: 1px solid {COLOR_BORDER}; border-bottom: none; border-top-left-radius: 5px; border-top-right-radius: 5px; }}
            QTabBar::tab:selected {{ background: {COLOR_BG_CARD}; color: {COLOR_PRIMARY_CYAN}; font-weight: bold; }}
        """)

        # Tab A: Matriz compacta de perfiles (15 Chrome + Brave)
        matrix_tab = QWidget()
        matrix_lay = QVBoxLayout(matrix_tab)
        matrix_lay.setContentsMargins(8, 8, 8, 8)
        matrix_lay.setSpacing(6)

        self.txt_profile_filter = QLineEdit()
        self.txt_profile_filter.setPlaceholderText("🔍 Filtrar perfil (ej. Default, Profile 10, wattsaver)...")
        self.txt_profile_filter.setStyleSheet(
            f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 4px; padding: 4px 8px; color: {COLOR_TEXT_MAIN};"
        )
        self.txt_profile_filter.textChanged.connect(self._filter_browser_matrix)
        matrix_lay.addWidget(self.txt_profile_filter)

        self.browser_table = QTableWidget(0, 5)
        self.browser_header = CheckableHeaderView({1, 2, 3, 4}, self.browser_table)
        self.browser_table.setHorizontalHeader(self.browser_header)
        self.browser_table.setHorizontalHeaderLabels(["Perfil", "  Caché", "  Historial", "  Logout", "  Plugins"])
        self.browser_table.verticalHeader().setVisible(False)
        self.browser_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.browser_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.browser_table.setAlternatingRowColors(True)
        self.browser_table.setShowGrid(False)
        self.browser_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {COLOR_BG_CARD};
                alternate-background-color: #1A1F26;
                border: 1px solid {COLOR_BORDER};
                border-radius: 6px;
                color: {COLOR_TEXT_MAIN};
            }}
            QTableWidget::item {{
                border-bottom: 1px solid #1E242E;
            }}
            QHeaderView::section {{
                background-color: #14181E;
                color: {COLOR_TEXT_MUTED};
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-bottom: 1px solid {COLOR_BORDER};
            }}
        """)
        hdr = self.browser_header
        hdr.setMinimumSectionSize(56)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.checkClicked.connect(self._on_matrix_header_clicked)
        self.browser_table.itemChanged.connect(self._on_matrix_item_changed)
        matrix_lay.addWidget(self.browser_table)

        lbl_hdr_hint = QLabel("💡 Haz clic en una cabecera (Caché, Historial, Logout Google, Plugins) para marcar/desmarcar todos los perfiles.")
        lbl_hdr_hint.setFont(QFont("Inter", 7))
        lbl_hdr_hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        lbl_hdr_hint.setWordWrap(True)
        matrix_lay.addWidget(lbl_hdr_hint)
        self.left_tabs.addTab(matrix_tab, "🌐 Perfiles (Matriz)")

        # Tab B: QTreeWidget completo (Sistema Linux + detalle granular)
        tree_tab = QWidget()
        tree_lay = QVBoxLayout(tree_tab)
        tree_lay.setContentsMargins(6, 6, 6, 6)
        tree_lay.setSpacing(6)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setStyleSheet(f"""
            QTreeWidget {{
                background-color: {COLOR_BG_CARD};
                border: 1px solid {COLOR_BORDER};
                border-radius: 6px;
                padding: 6px;
                color: {COLOR_TEXT_MAIN};
            }}
            QTreeWidget::item {{
                padding: 4px;
                border-radius: 4px;
            }}
            QTreeWidget::item:hover {{
                background-color: rgba(0, 245, 212, 0.08);
            }}
            QTreeWidget::item:selected {{
                background-color: rgba(0, 245, 212, 0.15);
                color: {COLOR_PRIMARY_CYAN};
            }}
        """)
        self.tree.itemChanged.connect(self.on_tree_item_changed)
        self.tree.itemClicked.connect(self.on_tree_item_clicked)
        self.populate_tree()
        tree_lay.addWidget(self.tree)

        # Tarjeta de Descripción Contextual
        self.desc_card = QFrame()
        self.desc_card.setStyleSheet(f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 8px;")
        desc_lay = QVBoxLayout(self.desc_card)
        desc_lay.setContentsMargins(6, 6, 6, 6)
        desc_lay.setSpacing(4)
        self.lbl_opt_title = QLabel("Detalle de la Opción")
        self.lbl_opt_title.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        self.lbl_opt_title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        self.lbl_opt_detail = QLabel("Selecciona cualquier elemento del árbol para consultar su alcance.")
        self.lbl_opt_detail.setFont(QFont("Inter", 8))
        self.lbl_opt_detail.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        self.lbl_opt_detail.setWordWrap(True)
        desc_lay.addWidget(self.lbl_opt_title)
        desc_lay.addWidget(self.lbl_opt_detail)
        tree_lay.addWidget(self.desc_card)

        self.left_tabs.addTab(tree_tab, "🐧 Sistema & Árbol Completo")
        left_lay.addWidget(self.left_tabs)

        self.populate_browser_matrix()
        self._refresh_browser_proc_badge()

        splitter.addWidget(left_widget)

        # PANEL DERECHO: Consola de Salida & Barra de Progreso
        right_widget = QWidget()
        right_lay = QVBoxLayout(right_widget)
        right_lay.setContentsMargins(8, 0, 0, 0)
        right_lay.setSpacing(8)

        # Consola de Registro en Tiempo Real
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("JetBrains Mono, Fira Code, monospace", 8))
        self.console.setStyleSheet(f"""
            QPlainTextEdit {{
                background-color: {COLOR_BG_DARK};
                border: 1px solid {COLOR_BORDER};
                border-radius: 6px;
                padding: 8px;
                color: #A8B3C2;
            }}
        """)
        right_lay.addWidget(self.console)

        # Barra de Progreso
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(14)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                background-color: {COLOR_BG_DARK};
                border: 1px solid {COLOR_BORDER};
                border-radius: 4px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00BBF9, stop:1 {COLOR_PRIMARY_CYAN});
                border-radius: 3px;
            }}
        """)
        right_lay.addWidget(self.progress_bar)

        # Barra de Sudo y Acciones Rápidas
        sudo_bar = FlowLayout(h_spacing=8, v_spacing=6)

        self.chk_sudo = QCheckBox("🔑 Modo Privilegiado (sudo)")
        self.chk_sudo.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.chk_sudo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_sudo.setToolTip("Habilita permisos de root para eliminar papeleras en /mnt/ y archivos del sistema protegidos.")
        self.chk_sudo.setStyleSheet(f"""
            QCheckBox {{
                color: {COLOR_TEXT_MAIN};
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 16px;
                height: 16px;
                border: 1px solid {COLOR_PRIMARY_CYAN};
                border-radius: 4px;
                background-color: {COLOR_BG_DARK};
            }}
            QCheckBox::indicator:checked {{
                background-color: {COLOR_PRIMARY_CYAN};
            }}
        """)
        self.chk_sudo.toggled.connect(self.on_sudo_toggled)

        self.lbl_sudo_status = QLabel("🛡️ Sudo: Inactivo")
        self.lbl_sudo_status.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.lbl_sudo_status.setStyleSheet("color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;")

        self.btn_run_script = QPushButton("⚡ Limpiar Papeleras (Script)")
        self.btn_run_script.setFixedHeight(32)
        self.btn_run_script.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.btn_run_script.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_script.setToolTip("Ejecuta directamente SCRIPTS/limpiar_papeleras.sh reportando en tiempo real.")
        self.btn_run_script.setStyleSheet(f"""
            QPushButton {{
                background-color: rgba(0, 245, 212, 0.1);
                border: 1px solid {COLOR_PRIMARY_CYAN};
                color: {COLOR_PRIMARY_CYAN};
                border-radius: 5px;
                padding: 4px 12px;
            }}
            QPushButton:hover {{
                background-color: rgba(0, 245, 212, 0.25);
            }}
        """)
        self.btn_run_script.clicked.connect(self.run_trash_script_directly)

        sudo_bar.addWidget(self.chk_sudo)
        sudo_bar.addWidget(self.lbl_sudo_status)
        sudo_bar.addStretch()
        sudo_bar.addWidget(self.btn_run_script)
        right_lay.addLayout(sudo_bar)
        self.sync_sudo_status_from_system()

        # Botonera de Control Inferior
        btn_bar = FlowLayout(h_spacing=8, v_spacing=6)

        self.btn_preview = QPushButton("🔍 Vista Previa")
        self.btn_preview.setFixedHeight(38)
        self.btn_preview.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        self.btn_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview.setStyleSheet(f"""
            QPushButton {{
                background-color: {COLOR_BG_CARD};
                border: 1px solid {COLOR_BORDER};
                color: {COLOR_TEXT_MAIN};
                border-radius: 6px;
                padding: 0 12px;
            }}
            QPushButton:hover {{
                background-color: {COLOR_BG_ACTIVE};
                border-color: {COLOR_PRIMARY_CYAN};
            }}
        """)
        self.btn_preview.clicked.connect(self.run_preview)

        self.btn_clean = QPushButton("🧹 Ejecutar Limpieza")
        self.btn_clean.setObjectName("PrimaryBtn")
        self.btn_clean.setFixedHeight(38)
        self.btn_clean.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        self.btn_clean.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clean.setStyleSheet("""
            QPushButton {
                background-color: #1D7270;
                border: 1px solid #268986;
                color: #F4F7F9;
                border-radius: 6px;
                padding: 0 14px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #217E7B;
                border-color: #2E9B97;
                color: #FFFFFF;
            }
        """)
        self.btn_clean.clicked.connect(self.run_clean)

        self.btn_cancel = QPushButton("⏹️ Cancelar")
        self.btn_cancel.setFixedHeight(38)
        self.btn_cancel.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setStyleSheet(f"""
            QPushButton {{
                background-color: rgba(212, 98, 98, 0.14);
                border: 1px solid {COLOR_DANGER};
                color: {COLOR_DANGER};
                border-radius: 6px;
                padding: 0 12px;
            }}
            QPushButton:hover {{
                background-color: rgba(239, 68, 68, 0.3);
            }}
            QPushButton:disabled {{
                background-color: {COLOR_BG_ACTIVE};
                border-color: {COLOR_BORDER};
                color: #596373;
            }}
        """)
        self.btn_cancel.clicked.connect(self.cancel_operation)

        btn_bar.addWidget(self.btn_preview)
        btn_bar.addWidget(self.btn_clean)
        btn_bar.addWidget(self.btn_cancel)
        right_lay.addLayout(btn_bar)

        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 6)
        splitter.setStretchFactor(1, 4)
        splitter.setSizes([540, 360])
        layout.addWidget(splitter)

        # Sincronizar estado visual de Sudo con la verdad del sistema (INV-1)
        self.sync_sudo_status_from_system()

        # Log inicial de bienvenida
        self.append_log("🟢 Módulo SRE BleachBit Cleaner inicializado.", "success")
        self.append_log(f"🛡️ Allowlist de Bitwarden ({BITWARDEN_EXTENSION_ID}) y extensiones cargada.", "info")
        self.append_log(f"🔍 Detectadas {len(self.categories)} categorías de limpieza listas para analizar.", "info")

    def _create_kpi_card(self, title: str, val: str, color_hex: str) -> QFrame:
        card = QFrame()
        card.setObjectName("KpiCard")
        card.setStyleSheet(f"QFrame#KpiCard {{ background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 6px; }}")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(2)

        lbl_t = QLabel(title)
        lbl_t.setFont(QFont("Inter", 8))
        lbl_t.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; border: none;")

        lbl_v = QLabel(val)
        lbl_v.setObjectName("ValLabel")
        lbl_v.setFont(QFont("Inter", 12, QFont.Weight.Bold))
        lbl_v.setStyleSheet(f"color: {color_hex}; border: none;")

        lay.addWidget(lbl_t)
        lay.addWidget(lbl_v)
        return card

    def _update_kpi(self, card: QFrame, val: str):
        lbl = card.findChild(QLabel, "ValLabel")
        if lbl:
            lbl.setText(val)

    # ── POBLADO Y GESTIÓN DEL ÁRBOL ───────────────────────────────────────────
    def populate_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()

        for cat in self.categories:
            cat_item = QTreeWidgetItem(self.tree)
            cat_item.setText(0, f"{cat.icon} {cat.label}")
            cat_item.setFont(0, QFont("Inter", 9, QFont.Weight.Bold))
            cat_item.setFlags(cat_item.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
            cat_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "category", "data": cat})

            for opt in cat.options:
                opt_item = QTreeWidgetItem(cat_item)
                opt_item.setText(0, opt.label)
                opt_item.setFont(0, QFont("Inter", 8))
                opt_item.setFlags(opt_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                opt_item.setCheckState(0, Qt.CheckState.Checked if opt.default_checked else Qt.CheckState.Unchecked)
                opt_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "option", "data": opt})

            cat_item.setExpanded(True)

        self.tree.blockSignals(False)

    def set_all_checked(self, checked: bool):
        self.tree.blockSignals(True)
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top.setCheckState(0, state)
            for j in range(top.childCount()):
                top.child(j).setCheckState(0, state)
        self.tree.blockSignals(False)
        self._sync_matrix_from_tree()

    def select_safe_presets(self):
        """Selecciona únicamente cachés y deselecciona papelera y temporales críticos."""
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "option":
                    opt: CleanerOption = data["data"]
                    if not opt.is_warning:
                        child.setCheckState(0, Qt.CheckState.Checked)
                    else:
                        child.setCheckState(0, Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._sync_matrix_from_tree()

    def select_history_presets(self):
        """Selecciona únicamente el historial de navegación de todos los perfiles."""
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "option":
                    opt: CleanerOption = data["data"]
                    if opt.opt_id.endswith("__history"):
                        child.setCheckState(0, Qt.CheckState.Checked)
                    else:
                        child.setCheckState(0, Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._sync_matrix_from_tree()

    def select_logout_presets(self):
        """Selecciona Historial + Logout Google/Sesiones en todos los perfiles."""
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "option":
                    opt: CleanerOption = data["data"]
                    if opt.opt_id.endswith("__history") or opt.opt_id.endswith("__google_logout"):
                        child.setCheckState(0, Qt.CheckState.Checked)
                    else:
                        child.setCheckState(0, Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._sync_matrix_from_tree()

    # ── MATRIZ COMPACTA DE PERFILES (15 CHROME + BRAVE) ───────────────────────
    def _tree_option_map(self) -> Dict[str, QTreeWidgetItem]:
        mapping: Dict[str, QTreeWidgetItem] = {}
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "option":
                    mapping[data["data"].opt_id] = child
        return mapping

    def populate_browser_matrix(self):
        """Puebla la matriz compacta de perfiles (1 fila por perfil)."""
        if not hasattr(self, "browser_table"):
            return
        self.browser_table.blockSignals(True)
        self.browser_table.setRowCount(0)

        rows_meta: List[Tuple[str, str, str, str]] = []
        for cat in self.categories:
            if cat.cat_id not in ("google_chrome", "brave_browser"):
                continue
            seen_profiles: Set[str] = set()
            for opt in cat.options:
                parts = opt.opt_id.split("__")
                if len(parts) == 3 and parts[1] not in seen_profiles:
                    seen_profiles.add(parts[1])
                    fn = parts[1]
                    # Extraer nombre legible entre corchetes si existe
                    dn = opt.label.split("[", 1)[1].rstrip("]") if "[" in opt.label else fn
                    rows_meta.append((cat.cat_id, cat.icon, fn, dn))

        opt_map = self._tree_option_map()
        for r_idx, (cat_id, icon, fn, dn) in enumerate(rows_meta):
            self.browser_table.insertRow(r_idx)
            self.browser_table.setRowHeight(r_idx, 30)

            name_item = QTableWidgetItem(f"{icon} {dn}")
            name_item.setData(Qt.ItemDataRole.UserRole, (cat_id, fn))
            name_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.browser_table.setItem(r_idx, 0, name_item)

            col_suffixes = [
                ("web_cache", "gpu_cache", "service_workers", "sqlite_vacuum"),
                ("history",),
                ("google_logout",),
                ("plugin_cache",),
            ]
            for c_idx, suffixes in enumerate(col_suffixes, start=1):
                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                checked = any(
                    opt_map.get(f"{cat_id}__{fn}__{sfx}") is not None
                    and opt_map[f"{cat_id}__{fn}__{sfx}"].checkState(0) == Qt.CheckState.Checked
                    for sfx in suffixes
                )
                chk_item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if c_idx == 3 and checked:
                    chk_item.setBackground(QColor(245, 158, 11, 45))
                self.browser_table.setItem(r_idx, c_idx, chk_item)

        self.browser_table.blockSignals(False)
        self._sync_matrix_header_states()

    def _sync_matrix_header_states(self):
        if not hasattr(self, "browser_header"):
            return
        visible_rows = [r for r in range(self.browser_table.rowCount()) if not self.browser_table.isRowHidden(r)]
        for col in (1, 2, 3, 4):
            enabled_items = []
            for r in visible_rows:
                it = self.browser_table.item(r, col)
                if it is not None and (it.flags() & Qt.ItemFlag.ItemIsEnabled) and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                    enabled_items.append(it)
            if not enabled_items:
                self.browser_header.set_column_state(col, Qt.CheckState.Unchecked)
                continue
            checked_cnt = sum(1 for it in enabled_items if it.checkState() == Qt.CheckState.Checked)
            if checked_cnt == 0:
                self.browser_header.set_column_state(col, Qt.CheckState.Unchecked)
            elif checked_cnt == len(enabled_items):
                self.browser_header.set_column_state(col, Qt.CheckState.Checked)
            else:
                self.browser_header.set_column_state(col, Qt.CheckState.PartiallyChecked)

    def _sync_matrix_from_tree(self):
        if not hasattr(self, "browser_table"):
            return
        opt_map = self._tree_option_map()
        col_suffixes = [
            ("web_cache", "gpu_cache", "service_workers", "sqlite_vacuum"),
            ("history",),
            ("google_logout",),
            ("plugin_cache",),
        ]
        self.browser_table.blockSignals(True)
        for r_idx in range(self.browser_table.rowCount()):
            name_item = self.browser_table.item(r_idx, 0)
            if not name_item:
                continue
            cat_id, fn = name_item.data(Qt.ItemDataRole.UserRole)
            for c_idx, suffixes in enumerate(col_suffixes, start=1):
                chk_item = self.browser_table.item(r_idx, c_idx)
                if not chk_item:
                    continue
                checked = any(
                    opt_map.get(f"{cat_id}__{fn}__{sfx}") is not None
                    and opt_map[f"{cat_id}__{fn}__{sfx}"].checkState(0) == Qt.CheckState.Checked
                    for sfx in suffixes
                )
                chk_item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                chk_item.setBackground(QColor(245, 158, 11, 45) if (c_idx == 3 and checked) else QColor(0, 0, 0, 0))
        self.browser_table.blockSignals(False)
        self._sync_matrix_header_states()

    def _on_matrix_item_changed(self, item: QTableWidgetItem):
        col = item.column()
        if col == 0:
            return
        name_item = self.browser_table.item(item.row(), 0)
        if not name_item:
            return
        cat_id, fn = name_item.data(Qt.ItemDataRole.UserRole)
        col_suffixes = {
            1: ("web_cache", "gpu_cache", "service_workers", "sqlite_vacuum"),
            2: ("history",),
            3: ("google_logout",),
            4: ("plugin_cache",),
        }
        state = item.checkState()
        opt_map = self._tree_option_map()
        self.tree.blockSignals(True)
        for sfx in col_suffixes.get(col, ()):
            t_item = opt_map.get(f"{cat_id}__{fn}__{sfx}")
            if t_item:
                t_item.setCheckState(0, state)
        self.tree.blockSignals(False)
        if col == 3:
            item.setBackground(QColor(245, 158, 11, 45) if state == Qt.CheckState.Checked else QColor(0, 0, 0, 0))
        if not getattr(self, "_syncing_header", False):
            self._sync_matrix_header_states()

    def _on_matrix_header_clicked(self, col: int):
        if col not in (1, 2, 3, 4):
            return
        enabled_items = []
        for r in range(self.browser_table.rowCount()):
            if self.browser_table.isRowHidden(r):
                continue
            it = self.browser_table.item(r, col)
            if it is not None and (it.flags() & Qt.ItemFlag.ItemIsEnabled) and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                enabled_items.append(it)
        if not enabled_items:
            return
        all_checked = all(it.checkState() == Qt.CheckState.Checked for it in enabled_items)
        new_state = Qt.CheckState.Unchecked if all_checked else Qt.CheckState.Checked
        self._syncing_header = True
        try:
            for it in enabled_items:
                it.setCheckState(new_state)
        finally:
            self._syncing_header = False
        self._sync_matrix_header_states()

    def _filter_browser_matrix(self, text: str):
        needle = text.strip().lower()
        for r in range(self.browser_table.rowCount()):
            it = self.browser_table.item(r, 0)
            match = not needle or (it is not None and needle in it.text().lower())
            self.browser_table.setRowHidden(r, not match)
        self._sync_matrix_header_states()

    def _refresh_browser_proc_badge(self):
        if not hasattr(self, "lbl_browser_proc"):
            return
        all_bins = CleanerWorker._BROWSER_BINARIES["chrome"] | CleanerWorker._BROWSER_BINARIES["brave"]
        my_uid = os.getuid()
        count = 0
        for proc in psutil.process_iter(["name", "uids"]):
            try:
                uids = proc.info.get("uids")
                if uids is not None and uids.real != my_uid:
                    continue
                pname = (proc.info.get("name") or "").lower()
                if pname in all_bins:
                    count += 1
            except Exception:
                pass
        if count > 0:
            self.lbl_browser_proc.setText(f"🟡 Navegadores activos ({count} proc)")
            self.lbl_browser_proc.setStyleSheet(
                "color: #F59E0B; background-color: rgba(245, 158, 11, 0.12); "
                "border: 1px solid #F59E0B; border-radius: 4px; padding: 3px 8px;"
            )
        else:
            self.lbl_browser_proc.setText("🟢 Chrome/Brave: Detenidos")
            self.lbl_browser_proc.setStyleSheet(
                "color: #10B981; background-color: rgba(16, 185, 129, 0.12); "
                "border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;"
            )

    def on_tree_item_changed(self, item: QTreeWidgetItem, column: int):
        pass

    def on_tree_item_clicked(self, item: QTreeWidgetItem, column: int):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return

        if data.get("type") == "option":
            opt: CleanerOption = data["data"]
            self.lbl_opt_title.setText(f"📌 {opt.label}")
            warn_str = f"\n⚠️ ADVERTENCIA: {opt.warning_msg}" if opt.is_warning else ""
            self.lbl_opt_detail.setText(f"{opt.description}{warn_str}\nAcciones programadas: {len(opt.actions)}")
        elif data.get("type") == "category":
            cat: CleanerCategory = data["data"]
            self.lbl_opt_title.setText(f"{cat.icon} {cat.label}")
            self.lbl_opt_detail.setText(f"{cat.description}\nOpciones disponibles: {len(cat.options)}")

    def get_selected_options(self) -> List[CleanerOption]:
        selected = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                if child.checkState(0) == Qt.CheckState.Checked:
                    data = child.data(0, Qt.ItemDataRole.UserRole)
                    if data and data.get("type") == "option":
                        selected.append(data["data"])
        return selected

    # ── LOGGING Y CONSOLA ─────────────────────────────────────────────────────
    def append_log(self, text: str, level: str = "info"):
        color_map = {
            "header": COLOR_PRIMARY_CYAN,
            "info": "#A8B3C2",
            "success": "#10B981",
            "warning": "#F59E0B",
            "error": "#EF4444"
        }
        color = color_map.get(level, "#A8B3C2")
        timestamp = time.strftime("%H:%M:%S")
        html = f"<span style='color: #475569;'>[{timestamp}]</span> <span style='color: {color};'>{text}</span>"
        self.console.appendHtml(html)
        self.console.verticalScrollBar().setValue(self.console.verticalScrollBar().maximum())

    # ── GESTIÓN DE SUDO Y EJECUCIÓN DIRECTA DE SCRIPTS ───────────────────────
    def sync_sudo_status_from_system(self):
        """Sincroniza chk_sudo y lbl_sudo_status con el estado real del sistema (INV-1)."""
        mode = get_sudo_mode()
        self.chk_sudo.blockSignals(True)
        if mode == "nopasswd":
            self.chk_sudo.setChecked(True)
            self.lbl_sudo_status.setText("🟢 Sudo: Activo (NOPASSWD)")
            self.lbl_sudo_status.setStyleSheet(
                "color: #10B981; background-color: rgba(16, 185, 129, 0.15); "
                "border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;"
            )
        elif mode == "ticket":
            self.chk_sudo.setChecked(True)
            self.lbl_sudo_status.setText("🟢 Sudo: Activo (root)")
            self.lbl_sudo_status.setStyleSheet(
                "color: #10B981; background-color: rgba(16, 185, 129, 0.15); "
                "border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;"
            )
        else:
            self.chk_sudo.setChecked(False)
            self.lbl_sudo_status.setText("🛡️ Sudo: Inactivo")
            self.lbl_sudo_status.setStyleSheet(
                "color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); "
                "border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;"
            )
        self.chk_sudo.blockSignals(False)

    def on_sudo_toggled(self, checked: bool):
        if checked:
            # Comprobar si ya existe sesión de sudo activa o sin contraseña
            if check_sudo_active():
                self.sync_sudo_status_from_system()
                self.append_log("🔑 Modo Sudo activado con éxito (privilegios de root verificados).", "success")
                return

            # Si requiere contraseña, solicitarla mediante diálogo modal seguro
            pwd, ok = QInputDialog.getText(
                self,
                "Autenticación Sudo",
                "Introduce la contraseña de sudo para habilitar permisos de root:",
                QLineEdit.EchoMode.Password
            )
            if ok and pwd:
                try:
                    p = subprocess.run(
                        ["sudo", "-S", "-v"],
                        input=(pwd + "\n").encode(),
                        capture_output=True,
                        check=False,
                        timeout=10,
                    )
                    if p.returncode == 0:
                        self.sync_sudo_status_from_system()
                        self.append_log("🔑 Modo Sudo autenticado con éxito vía sudo -v.", "success")
                    else:
                        QMessageBox.warning(self, "Error Sudo", "Contraseña incorrecta. No se pudo habilitar Sudo.")
                        self._reset_sudo_ui()
                except subprocess.TimeoutExpired:
                    QMessageBox.warning(self, "Error Sudo", "Tiempo de espera agotado al autenticar sudo.")
                    self._reset_sudo_ui()
                except Exception as e:
                    QMessageBox.warning(self, "Error Sudo", f"Fallo al autenticar: {e}")
                    self._reset_sudo_ui()
            else:
                self._reset_sudo_ui()
        else:
            if is_sudo_nopasswd_active():
                self.lbl_sudo_status.setText("🟡 Cleaner sin sudo (NOPASSWD activo)")
                self.lbl_sudo_status.setStyleSheet(
                    "color: #F59E0B; background-color: rgba(245, 158, 11, 0.12); "
                    "border: 1px solid #F59E0B; border-radius: 4px; padding: 3px 8px;"
                )
                self.append_log("🛡️ Sudo desmarcado para Cleaner (el sistema sigue con NOPASSWD activo).", "info")
            else:
                self.lbl_sudo_status.setText("🛡️ Sudo: Inactivo")
                self.lbl_sudo_status.setStyleSheet("color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;")
                self.append_log("🛡️ Modo Sudo desactivado.", "info")

    def _reset_sudo_ui(self):
        self.chk_sudo.blockSignals(True)
        self.chk_sudo.setChecked(False)
        self.chk_sudo.blockSignals(False)
        self.lbl_sudo_status.setText("🛡️ Sudo: Inactivo")
        self.lbl_sudo_status.setStyleSheet("color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;")

    def run_trash_script_directly(self):
        """Ejecuta el script de limpieza de papeleras en streaming hacia la consola."""
        script_file = os.path.join(WORKSPACE_ROOT, "SCRIPTS", "limpiar_papeleras.sh")
        if not os.path.exists(script_file):
            global_scripts_dir = os.environ.get("FLOYDIA_GLOBAL_SCRIPTS", os.path.join(WORKSPACE_ROOT, "SCRIPTS"))
            script_file = os.path.join(global_scripts_dir, "limpiar_papeleras.sh")

        if not os.path.exists(script_file):
            QMessageBox.critical(self, "Archivo no encontrado", f"No se encontró el script en: {script_file}")
            return

        use_sudo = self.chk_sudo.isChecked()
        if not use_sudo:
            reply = QMessageBox.question(
                self,
                "Ejecutar Script de Papeleras",
                "¿Deseas ejecutar el script de limpieza de papeleras?\n\n"
                "💡 Nota: El Modo Sudo está inactivo. Las papeleras de /mnt/ que requieran permisos de root podrían omitirse si no se activa Sudo.\n\n"
                "¿Deseas continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        if is_worker_running(self.worker):
            QMessageBox.warning(self, "Ocupado", "Hay una tarea de limpieza en ejecución. Espera a que termine.")
            return

        if is_worker_running(self.script_worker):
            return

        self.btn_preview.setEnabled(False)
        self.btn_clean.setEnabled(False)
        self.btn_run_script.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress_bar.setValue(0)

        sudo_txt = " (con privilegios Sudo)" if use_sudo else ""
        self.append_log(f"🚀 Ejecutando SCRIPTS/limpiar_papeleras.sh{sudo_txt}...", "header")

        self.script_worker = ScriptRunnerWorker(script_file, use_sudo=use_sudo, parent=self)
        self.script_worker.sig_line.connect(self.append_log)
        self.script_worker.sig_finished.connect(self.on_script_worker_finished)
        self.script_worker.start()

    def on_script_worker_finished(self, success: bool, msg: str):
        self.btn_preview.setEnabled(True)
        self.btn_clean.setEnabled(True)
        self.btn_run_script.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress_bar.setValue(100)

    # ── ACCIONES DE EJECUCIÓN (PREVIEW / CLEAN) ───────────────────────────────
    def run_preview(self):
        self._start_worker(really_delete=False)

    def run_clean(self):
        selected = self.get_selected_options()
        if not selected:
            self.append_log("⚠️ Ejecutar Limpieza: no hay opciones seleccionadas.", "warning")
            QMessageBox.information(self, "Sin Selección", "Por favor selecciona al menos una opción para limpiar.")
            return

        sudo_note = "\n🔑 Modo Sudo: ACTIVO (Operaciones privilegiadas permitidas)." if self.chk_sudo.isChecked() else "\n🛡️ Modo Sudo: INACTIVO (Solo permisos de usuario normal)."
        sync_note = ""
        sync_profiles = history_sync_warnings(selected)
        if sync_profiles:
            names = ", ".join(os.path.basename(p) for p in sync_profiles)
            sync_note = (
                f"\n\n⚠️ AVISO: Historial marcado sin Logout y Chrome Sync activo en: {names}.\n"
                "El historial se borrará en disco, pero Chrome puede restaurarlo al reabrir. "
                "Marca Logout o desactiva la sincronización de historial para un borrado permanente."
            )

        # Confirmación de Seguridad
        reply = QMessageBox.question(
            self,
            "Confirmar Limpieza",
            f"¿Deseas proceder con la limpieza real de {len(selected)} opciones seleccionadas?{sudo_note}{sync_note}\n\n"
            "🛡️ Las extensiones y las credenciales de Bitwarden están protegidas y no serán modificadas.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._start_worker(really_delete=True)

    def _start_worker(self, really_delete: bool):
        selected = self.get_selected_options()
        if not selected:
            self.append_log("⚠️ Inicio de limpieza abortado: selección vacía.", "warning")
            QMessageBox.information(self, "Sin Selección", "Por favor selecciona al menos una opción en el árbol.")
            return

        if is_worker_running(self.worker):
            self.append_log("⚠️ Inicio de limpieza abortado: ya hay una limpieza en ejecución.", "warning")
            QMessageBox.warning(self, "Ocupado", "Hay una tarea de limpieza en ejecución. Espera a que termine.")
            return

        use_sudo = self.chk_sudo.isChecked()
        auto_close = self.chk_auto_close.isChecked() if hasattr(self, "chk_auto_close") else False

        self.btn_preview.setEnabled(False)
        self.btn_clean.setEnabled(False)
        self.btn_run_script.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress_bar.setValue(0)

        # Reset KPIs
        self._update_kpi(self.kpi_space, "Calculando...")
        self._update_kpi(self.kpi_files, "0")
        self._update_kpi(self.kpi_errors, "0")

        self.worker = CleanerWorker(
            selected,
            really_delete,
            use_sudo=use_sudo,
            auto_close_browsers=auto_close,
            parent=self,
        )
        self.worker.sig_log.connect(self.append_log)
        self.worker.sig_progress.connect(self.on_worker_progress)
        self.worker.sig_stats.connect(self.on_worker_stats)
        self.worker.sig_finished.connect(self.on_worker_finished)
        self.worker.start()

    def cancel_operation(self):
        if is_worker_running(self.worker):
            self.append_log("⏳ Solicitando cancelación ordenada del worker...", "warning")
            self.worker.cancel()
            self.btn_cancel.setEnabled(False)
        if is_worker_running(self.script_worker):
            self.append_log("⏳ Solicitando cancelación del script...", "warning")
            self.script_worker.cancel()
            self.btn_cancel.setEnabled(False)

    def on_worker_progress(self, current: int, total: int):
        pct = int((current / max(1, total)) * 100)
        self.progress_bar.setValue(pct)

    def on_worker_stats(self, total_bytes: int, files: int, errors: int, protected_count: int):
        self._update_kpi(self.kpi_space, format_bytes(total_bytes))
        self._update_kpi(self.kpi_files, f"{files:,}")
        self._update_kpi(self.kpi_errors, str(errors))
        self._update_kpi(self.kpi_protected, f"{protected_count} Bóvedas OK")

    def on_worker_finished(self, summary: dict):
        self.btn_preview.setEnabled(True)
        self.btn_clean.setEnabled(True)
        self.btn_run_script.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress_bar.setValue(100)

        self._update_kpi(self.kpi_space, format_bytes(summary["total_bytes"]))
        self._update_kpi(self.kpi_files, f"{summary['total_files']:,}")
        self._update_kpi(self.kpi_errors, str(summary["total_errors"]))
        self._update_kpi(self.kpi_protected, f"{summary['total_protected']} Bóvedas OK")
        status = summary.get("status", "")
        if status == "COMPLETED_WITH_WARNINGS":
            self.append_log(
                "⚠️ Limpieza completada CON ADVERTENCIAS: revisa el panel (Sync puede restaurar historial o hay navegador bloqueado).",
                "warning",
            )
        elif status == "FAILED":
            self.append_log("❌ La limpieza falló; el detalle quedó en el journal.", "error")
        self._refresh_browser_proc_badge()

    # ── PERSISTENCIA DE SESIÓN & SHUTDOWN ─────────────────────────────────────
    def save_state(self) -> dict:
        """Guarda los IDs de opciones que quedaron seleccionadas y el estado de sudo."""
        checked_ids = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                if child.checkState(0) == Qt.CheckState.Checked:
                    data = child.data(0, Qt.ItemDataRole.UserRole)
                    if data and data.get("type") == "option":
                        checked_ids.append(data["data"].opt_id)
        return {
            "checked_options": checked_ids,
            "sudo_enabled": self.chk_sudo.isChecked()
        }

    def restore_state(self, state: dict) -> None:
        """Restaura los checkboxes de sesión y el estado de sudo."""
        checked_ids = set(state.get("checked_options", []))
        if checked_ids:
            self.tree.blockSignals(True)
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                for j in range(top.childCount()):
                    child = top.child(j)
                    data = child.data(0, Qt.ItemDataRole.UserRole)
                    if data and data.get("type") == "option":
                        opt: CleanerOption = data["data"]
                        if opt.opt_id in checked_ids:
                            child.setCheckState(0, Qt.CheckState.Checked)
                        else:
                            child.setCheckState(0, Qt.CheckState.Unchecked)
            self.tree.blockSignals(False)
            self._sync_matrix_from_tree()

        if state.get("sudo_enabled", False) and not is_sudo_nopasswd_active() and not check_sudo_active():
            self._reset_sudo_ui()
        else:
            self.sync_sudo_status_from_system()

    def shutdown(self):
        """Detiene ordenadamente timers y workers; retiene los aún vivos para evitar SIGABRT."""
        if hasattr(self, "_proc_poll_timer") and self._proc_poll_timer is not None:
            self._proc_poll_timer.stop()
        self._zombie_workers = [
            w for w in getattr(self, "_zombie_workers", []) if is_worker_running(w)
        ]
        for attr in ("worker", "script_worker"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.disconnect()
                except (TypeError, RuntimeError, AttributeError):
                    pass
                stopped = stop_worker(w, timeout_ms=1800)
                if not stopped and is_worker_running(w):
                    self._zombie_workers.append(w)
                setattr(self, attr, None)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        """Contrato FSU-002: verifica la terminación efectiva de workers activos y retenidos."""
        if getattr(self, "worker", None) is not None or getattr(self, "script_worker", None) is not None:
            self.shutdown()
        zombies = getattr(self, "_zombie_workers", [])
        for w in list(zombies):
            if is_worker_running(w):
                try:
                    w.wait(timeout_ms)
                except RuntimeError:
                    pass
        self._zombie_workers = [w for w in zombies if is_worker_running(w)]
        return not self._zombie_workers
