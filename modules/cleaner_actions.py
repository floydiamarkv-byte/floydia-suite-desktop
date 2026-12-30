#!/usr/bin/env python3
"""
Motor de seguridad, allowlist inmutable, detección de Sync y acciones BleachBit
para la pestaña Cleaner de FloydIA Suite.
"""

import fnmatch
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from typing import Any, Dict, Generator, List, Optional, Set, Tuple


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


# ── DETECCIÓN DE SINCRONIZACIÓN DE HISTORIAL (Chromium / Brave / etc.) ────────
BROWSER_CONFIG_BASES: Dict[str, str] = {
    "google_chrome": "~/.config/google-chrome",
    "brave_browser": "~/.config/BraveSoftware/Brave-Browser",
    "chromium_browser": "~/.config/chromium",
    "vivaldi_browser": "~/.config/vivaldi",
    "edge_browser": "~/.config/microsoft-edge",
}
_CAT_TO_BROWSER: Dict[str, str] = {
    "google_chrome": "chrome",
    "brave_browser": "brave",
    "chromium_browser": "chromium",
    "vivaldi_browser": "vivaldi",
    "edge_browser": "edge",
}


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

    if browser in ("chrome", "chromium", "vivaldi", "edge"):
        accounts = data.get("account_info")
        if not isinstance(accounts, list) or not accounts:
            return False, f"{browser}_no_account"
        per_account = sync.get("selected_types_per_account")
        if isinstance(per_account, dict):
            for cfg in per_account.values():
                if isinstance(cfg, dict) and (
                    cfg.get("sync.typed_urls") is True or cfg.get("sync.history") is True
                ):
                    return True, f"{browser}_selected_types_per_account"
        if (
            sync.get("keep_everything_synced") is True
            or sync.get("typed_urls") is True
            or sync.get("history") is True
        ):
            return True, f"{browser}_legacy_sync"
        return False, f"{browser}_history_sync_off"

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


def _profile_key(opt_id: str) -> Optional[Tuple[str, str]]:
    """Devuelve (cat_id, folder) para opciones de perfil, o None."""
    parts = opt_id.split("__")
    if len(parts) < 3:
        return None
    return (parts[0], parts[1])


def history_sync_warnings(selected_options: List[Any]) -> List[str]:
    """Perfiles cuyo historial se restaurará por Sync (history marcado, sin Logout en ESE perfil)."""
    logout_profiles: Set[Tuple[str, str]] = set()
    for opt in selected_options:
        if opt.opt_id.endswith("__google_logout"):
            pkey = _profile_key(opt.opt_id)
            if pkey:
                logout_profiles.add(pkey)

    warnings: List[str] = []
    for opt in selected_options:
        if not opt.opt_id.endswith("__history"):
            continue
        pkey = _profile_key(opt.opt_id)
        if pkey and pkey in logout_profiles:
            continue
        prof = _option_profile(opt.opt_id)
        browser = getattr(opt, "browser", "") or (prof[0] if prof else "")
        profile_dir = getattr(opt, "profile_dir", "") or (prof[1] if prof else "")
        if not browser or not profile_dir:
            continue
        if detect_history_sync(profile_dir, browser)[0] and profile_dir not in warnings:
            warnings.append(profile_dir)
    return warnings


# ── ALLOWLIST INMUTABLE DE SEGURIDAD (BITWARDEN, EXTENSIONES, PRIVADOS) ───────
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
    f"*{BITWARDEN_EXTENSION_ID}*",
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
    "Sync Data",
]

_CRITICAL_EXTENSION_SEGMENTS = frozenset({
    "Extensions",
    "Extension State",
    "Extension Rules",
    "Local Extension Settings",
    "Sync Extension Settings",
})


def _critical_system_roots() -> List[str]:
    home_dir = os.path.expanduser("~")
    return [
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
        os.path.join(home_dir, ".dsh"),
        os.path.join(home_dir, ".local", "share", "floydia", "vault-privado"),
        "/mnt/ARCHIVO-PRIVADO-P01-3",
        "/media/ARCHIVO-PRIVADO-P01-3",
        "/media/onedrive_cpp",
        "/etc",
        "/usr",
        "/bin",
        "/sbin",
        "/boot",
        "/lib",
        "/lib64",
    ]


def _scope_root(pattern: str) -> str:
    """Raíz real de un patrón de limpieza (sin comodines), para contener el borrado."""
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
    """True si el destino real cae dentro de la raíz declarada por la categoría."""
    try:
        root = _scope_root(pattern)
        real = os.path.realpath(target)
    except OSError:
        return False
    return real == root or real.startswith(root + os.sep)


def is_path_strictly_protected(path: str) -> bool:
    """
    Evalúa si una ruta está protegida contra cualquier operación de borrado.
    Garantiza que Bitwarden, extensiones, configs críticas y montajes privados
    nunca sean alterados.
    """
    try:
        norm = os.path.realpath(path)
    except OSError:
        norm = os.path.normpath(path)
    base_name = os.path.basename(norm)

    # 1. Comprobar archivos críticos exactos
    if base_name in PROTECTED_CRITICAL_FILES and not norm.endswith(".tmp"):
        return True

    # 2. Comprobar si contiene el ID de Bitwarden
    if BITWARDEN_EXTENSION_ID in norm.lower():
        return True

    # 3. Comprobar patrones de carpetas de plugins
    for pattern in PROTECTED_FOLDER_PATTERNS:
        if fnmatch.fnmatch(norm, pattern):
            return True

    # 4. Comprobación de segmentos de directorio clave
    parts = norm.split(os.sep)
    if any(seg in _CRITICAL_EXTENSION_SEGMENTS for seg in parts):
        return True

    # 5. Blindaje de raíces y archivos críticos del sistema, credenciales, privados y git
    for root in _critical_system_roots():
        if norm == root or norm.startswith(root + os.sep):
            return True

    # Repositorios Git y Memory Bank inmutable
    if "/.git" in norm or "/memory-bank" in norm:
        return True

    return False


def is_vacuum_allowed(db_path: str) -> bool:
    """
    Permite VACUUM (no destructivo) sobre bases SQLite válidas de navegadores
    (incluyendo Cookies / Network/Cookies / places.sqlite), bloqueando siempre
    extensiones, Bitwarden, raíces del sistema, privados, /.git y /memory-bank.
    """
    try:
        norm = os.path.realpath(db_path)
    except OSError:
        norm = os.path.normpath(db_path)

    if BITWARDEN_EXTENSION_ID in norm.lower():
        return False

    for pattern in PROTECTED_FOLDER_PATTERNS:
        if fnmatch.fnmatch(norm, pattern):
            return False

    parts = norm.split(os.sep)
    if any(seg in _CRITICAL_EXTENSION_SEGMENTS for seg in parts):
        return False

    for root in _critical_system_roots():
        if norm == root or norm.startswith(root + os.sep):
            return False

    if "/.git" in norm or "/memory-bank" in norm:
        return False

    return True


def profile_has_protected_extension(profile_path: str) -> bool:
    """
    Detecta si el perfil Chromium tiene instalada alguna extensión de la allowlist
    (p.ej. Bitwarden), para excluir su caché de Service Worker de la limpieza.
    """
    try:
        ext_dir = os.path.join(profile_path, "Extensions", BITWARDEN_EXTENSION_ID)
        return os.path.isdir(ext_dir)
    except OSError:
        return False


def _sqlite_total_size(db_path: str) -> int:
    """Suma tamaño de la base SQLite + sidecars -wal y -shm si existen."""
    total = 0
    for suffix in ("", "-wal", "-shm"):
        p = db_path + suffix
        try:
            if os.path.isfile(p):
                total += os.path.getsize(p)
        except OSError:
            pass
    return total


# ── MOTOR DE ACCIONES BLEACHBIT (ACTION ENGINE) ───────────────────────────────
def _run_sudo(cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
    """subprocess.run con timeout duro: un sudo/NFS colgado no congela el worker."""
    return subprocess.run(cmd, capture_output=True, check=False, timeout=timeout)


class BleachAction:
    """Clase base para acciones de limpieza de BleachBit."""
    def __init__(self, description: str):
        self.description = description

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        """
        Ejecuta o previsualiza la acción.
        Yields: (bytes_liberados, ruta_procesada, estado)
        """
        raise NotImplementedError


class ActionDelete(BleachAction):
    """Acción de borrado de archivos o directorios (incluyendo broken symlinks)."""
    def __init__(self, path: str, search_type: str = "file", description: str = "Eliminar"):
        super().__init__(description)
        self.path = os.path.expanduser(os.path.expandvars(path))
        self.search_type = search_type  # 'file', 'walk.all', 'walk.files', 'glob'

    def _resolve_paths(self) -> List[str]:
        if self.search_type == "file":
            return [self.path] if os.path.lexists(self.path) else []
        elif self.search_type == "glob":
            return glob.glob(self.path, recursive=True)
        elif self.search_type in ("walk.all", "walk.files"):
            if not os.path.lexists(self.path):
                return []
            found = []
            if os.path.isfile(self.path) or os.path.islink(self.path):
                return [self.path]
            for root, dirs, files in os.walk(self.path, topdown=False):
                for f in files:
                    found.append(os.path.join(root, f))
                if self.search_type == "walk.all":
                    for d in dirs:
                        found.append(os.path.join(root, d))
            return found
        return []

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        paths = self._resolve_paths()
        for p in paths:
            # COMPROBACIÓN DE ALLOWLIST INMUTABLE + CONTENCIÓN DE RUTA
            if is_path_strictly_protected(p):
                yield (0, p, "PROTECTED")
                continue
            if not path_within_scope(p, self.path):
                yield (0, p, "OUT_OF_SCOPE")
                continue

            size = 0
            try:
                if not os.path.lexists(p):
                    continue

                if os.path.isfile(p) or os.path.islink(p):
                    try:
                        size = os.lstat(p).st_size if os.path.islink(p) else os.path.getsize(p)
                    except OSError:
                        size = 0

                if really_delete:
                    if os.path.isfile(p) or os.path.islink(p):
                        try:
                            os.remove(p)
                            if os.path.lexists(p):
                                yield (0, p, "ERROR: sigue en disco tras unlink")
                            else:
                                yield (size, p, "DELETED")
                        except PermissionError:
                            if use_sudo:
                                res = self._invoke_sudo(["sudo", "-n", "rm", "-f", p])
                                if res.returncode == 0:
                                    if os.path.lexists(p):
                                        yield (0, p, "ERROR: sigue en disco tras sudo rm")
                                    else:
                                        yield (size, p, "DELETED (sudo)")
                                else:
                                    yield (0, p, "PERMISSION_DENIED")
                            else:
                                yield (0, p, "PERMISSION_DENIED")
                    elif os.path.isdir(p) and self.search_type == "walk.all":
                        try:
                            os.rmdir(p)
                            yield (0, p, "DELETED_DIR")
                        except OSError:
                            if use_sudo:
                                res = self._invoke_sudo(["sudo", "-n", "rmdir", p])
                                if res.returncode == 0:
                                    yield (0, p, "DELETED_DIR (sudo)")
                else:
                    yield (size, p, "PREVIEW")

            except PermissionError:
                if really_delete and use_sudo:
                    real_p = os.path.realpath(p)
                    if is_path_strictly_protected(real_p):
                        yield (0, p, "PROTECTED")
                        continue
                    if os.path.isdir(real_p) and not os.path.islink(p):
                        res = self._invoke_sudo(["sudo", "-n", "rmdir", p])
                        tag = "DELETED_DIR (sudo)"
                    else:
                        res = self._invoke_sudo(["sudo", "-n", "rm", "-f", p])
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
    excluyendo montajes protegidos y con timeout estricto anti-cuelgues NFS/CIFS.
    """
    def __init__(self, description: str = "Papeleras en /mnt/"):
        super().__init__(description)

    def _get_mount_points(self) -> List[str]:
        mounts: List[str] = []
        if not os.path.exists("/mnt"):
            return mounts
        try:
            entries = os.listdir("/mnt")
        except Exception:
            return mounts

        for entry in entries:
            mount_path = os.path.join("/mnt", entry)
            if is_path_strictly_protected(mount_path):
                continue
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

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        mounts = self._get_mount_points()
        for mount in mounts:
            if is_path_strictly_protected(mount):
                yield (0, mount, "PROTECTED")
                continue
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
        self.ip = os.environ.get("S25_HP45_IP", "hp45")
        self.user = os.environ.get("S25_HP45_USER", "tec")

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        target_repr = f"{self.user}@{self.ip}:~/.local/share/Trash"
        try:
            ping_cmd = ["ssh", "-o", "ConnectTimeout=2", "-o", "BatchMode=yes", f"{self.user}@{self.ip}", "echo OK"]
            p_res = subprocess.run(ping_cmd, capture_output=True, text=True, timeout=3)
            if p_res.returncode != 0 or "OK" not in p_res.stdout:
                yield (0, target_repr, "OFFLINE (Host no accesible)")
                return

            size_cmd = [
                "ssh", "-o", "ConnectTimeout=2", "-o", "BatchMode=yes", f"{self.user}@{self.ip}",
                "du -sb ~/.local/share/Trash 2>/dev/null | cut -f1",
            ]
            s_res = subprocess.run(size_cmd, capture_output=True, text=True, timeout=4)
            size = 0
            if s_res.returncode == 0 and s_res.stdout.strip().isdigit():
                size = int(s_res.stdout.strip())

            if not really_delete:
                yield (size, target_repr, "PREVIEW")
            else:
                del_cmd = [
                    "ssh", "-o", "ConnectTimeout=3", "-o", "BatchMode=yes", f"{self.user}@{self.ip}",
                    "rm -rf ~/.local/share/Trash/files/* ~/.local/share/Trash/info/* ~/.local/share/Trash/expunged/* 2>/dev/null && echo DELETED",
                ]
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
    """Compactación y desfragmentación de base de datos SQLite (con WAL checkpoint) sin borrar datos."""
    def __init__(self, db_path: str, description: str = "SQLite VACUUM"):
        super().__init__(description)
        self.db_path = os.path.expanduser(os.path.expandvars(db_path))

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        if not os.path.exists(self.db_path) or not os.path.isfile(self.db_path):
            return

        if not is_vacuum_allowed(self.db_path):
            yield (0, self.db_path, "PROTECTED")
            return

        initial_size = _sqlite_total_size(self.db_path)
        if really_delete:
            conn = None
            try:
                conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
                conn.execute("PRAGMA busy_timeout = 5000;")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.execute("VACUUM;")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.close()
                conn = None
                final_size = _sqlite_total_size(self.db_path)
                freed = max(0, initial_size - final_size)
                yield (freed, self.db_path, "VACUUMED")
            except sqlite3.OperationalError as e:
                yield (0, self.db_path, f"LOCKED ({e})")
            except Exception as e:
                yield (0, self.db_path, f"ERROR ({e})")
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
        else:
            yield (0, self.db_path, f"VACUUM_PREVIEW ({format_bytes(initial_size)})")


class ActionTruncate(BleachAction):
    """Vacía el contenido de un archivo de log sin borrar el fichero."""
    def __init__(self, path: str, description: str = "Truncar log"):
        super().__init__(description)
        self.path = os.path.expanduser(os.path.expandvars(path))

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        if not os.path.exists(self.path) or not os.path.isfile(self.path):
            return

        if is_path_strictly_protected(self.path):
            yield (0, self.path, "PROTECTED")
            return
        if not path_within_scope(self.path, self.path):
            yield (0, self.path, "OUT_OF_SCOPE")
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
    """Acción que ejecuta un comando de mantenimiento o limpieza segura del sistema."""
    def __init__(
        self,
        cmd: List[str],
        description: str,
        preview_cmd: Optional[List[str]] = None,
        require_sudo: bool = False,
    ):
        super().__init__(description)
        self.cmd = cmd
        self.preview_cmd = preview_cmd
        self.require_sudo = require_sudo

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        cmd_str = " ".join(self.cmd)
        if not really_delete:
            if self.preview_cmd:
                pcmd = list(self.preview_cmd)
                if use_sudo and pcmd and pcmd[0] != "sudo":
                    pcmd = ["sudo", "-n"] + pcmd
                try:
                    res = subprocess.run(pcmd, capture_output=True, text=True, timeout=10, check=False)
                    out = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ""
                    if res.returncode == 0 and out:
                        yield (0, f"CMD: {cmd_str} [{out}]", "PREVIEW")
                        return
                except (subprocess.TimeoutExpired, Exception):
                    pass
            yield (0, f"CMD: {cmd_str}", "PREVIEW")
            return

        if self.require_sudo and not use_sudo:
            yield (0, f"{cmd_str} (requiere Modo Sudo)", "PERMISSION_DENIED")
            return

        final_cmd = list(self.cmd)
        if self.require_sudo and use_sudo and final_cmd[0] != "sudo":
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
    Preserva 100% Bitwarden, Bookmarks, Extensions y Login Data local.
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
        return BITWARDEN_EXTENSION_ID in path_str.lower() or "Extensions" in parts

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

    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)

    def execute(self, really_delete: bool, use_sudo: bool = False) -> Generator[Tuple[int, str, str], None, None]:
        if not os.path.isdir(self.profile_dir):
            return

        # 1. Archivos de cookies, sesiones y credenciales en nube
        for rel in self.LOGOUT_FILES:
            fp = os.path.join(self.profile_dir, rel)
            if not os.path.lexists(fp):
                continue
            if self._has_bitwarden(fp):
                yield (0, fp, "PROTECTED")
                continue
            if not path_within_scope(fp, self.profile_dir):
                yield (0, fp, "OUT_OF_SCOPE")
                continue
            try:
                sz = os.path.getsize(fp) if not os.path.islink(fp) else 0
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
                if self._has_bitwarden(child):
                    yield (0, child, "PROTECTED")
                    continue
                if os.path.islink(child):
                    continue
                if not path_within_scope(child, self.profile_dir):
                    yield (0, child, "OUT_OF_SCOPE")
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
        if os.path.isfile(web_data) and path_within_scope(web_data, self.profile_dir):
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

        # 4. Sanitizar account_info y google.services en Preferences solo si NO están protegidos por HMAC
        pref_path = os.path.join(self.profile_dir, "Preferences")
        sec_pref_path = os.path.join(self.profile_dir, "Secure Preferences")
        if os.path.isfile(pref_path) and path_within_scope(pref_path, self.profile_dir):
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
                            for k in ("account_id", "username", "last_signed_in_username", "signin_scoped_device_id", "signin"):
                                if k in gserv:
                                    del gserv[k]
                                    changed = True
                    if changed:
                        if not really_delete:
                            yield (512, f"{pref_path} (account_info)", "PREVIEW")
                        else:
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
