#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════════════════════╗
║  🧹 FLOYDIA SUITE 2.0 — Pestaña 7: SRE BleachBit Cleaner & System Optimizer      ║
║  Ecosistema FloydIA: Motor de Limpieza Profunda, Seguro y Multi-Perfil          ║
║  Arquitectura: Modular (cleaner_actions + cleaner_catalog + TabCleaner UI)       ║
║  Seguridad: Allowlist Inmutable de Bitwarden, Extensiones y Montajes Privados    ║
╚══════════════════════════════════════════════════════════════════════════════════╝
"""

import json
import os
import subprocess
import sys
import time
import traceback
from typing import Any, Dict, List, Optional, Set, Tuple

import psutil
from PyQt6.QtCore import QRect, QSize, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStyle,
    QStyleOptionButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules._paths import resolve_state_dir
from modules.cleaner_actions import (
    ActionChromeLogout,
    ActionCommand,
    ActionDelete as _BaseActionDelete,
    ActionRemoteTrash,
    ActionTrashMounts,
    ActionTruncate,
    ActionVacuum,
    BITWARDEN_EXTENSION_ID,
    BROWSER_CONFIG_BASES,
    BleachAction,
    PROTECTED_CRITICAL_FILES,
    PROTECTED_FOLDER_PATTERNS,
    _CAT_TO_BROWSER,
    _option_profile,
    _run_sudo,
    _scope_root,
    detect_history_sync,
    format_bytes,
    history_sync_warnings,
    is_path_strictly_protected,
    is_vacuum_allowed,
    path_within_scope,
    profile_has_protected_extension,
)


class ActionDelete(_BaseActionDelete):
    """Wrapper compatible con monkeypatch de modules.tab_cleaner._run_sudo."""
    def _invoke_sudo(self, cmd: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
        return _run_sudo(cmd, timeout=timeout)
from modules.cleaner_catalog import (
    CleanerCategory,
    CleanerOption,
    build_chromium_cleaner_category,
    build_dev_and_apps_cleaner_category,
    build_firefox_cleaner_category,
    build_system_cleaner_category,
    discover_chromium_profiles,
)
from modules.sudo_manager import (
    get_sudo_mode,
    is_sudo_nopasswd_active,
    is_sudo_session_active,
)
from theme import (
    COLOR_BG_ACTIVE,
    COLOR_BG_CARD,
    COLOR_BG_DARK,
    COLOR_BORDER,
    COLOR_DANGER,
    COLOR_PRIMARY_CYAN,
    COLOR_SECONDARY_BLUE,
    COLOR_SUCCESS,
    COLOR_TEXT_MAIN,
    COLOR_TEXT_MUTED,
    COLOR_WARNING,
    CancellableThread,
    FlowLayout,
    is_worker_running,
    stop_worker,
)

__all__ = [
    "ActionChromeLogout",
    "ActionCommand",
    "ActionDelete",
    "ActionRemoteTrash",
    "ActionTrashMounts",
    "ActionTruncate",
    "ActionVacuum",
    "ACTION_JOURNAL_FILE",
    "BITWARDEN_EXTENSION_ID",
    "BROWSER_CONFIG_BASES",
    "BleachAction",
    "CACHE_DIR",
    "CURRENT_USER",
    "CheckableHeaderView",
    "CleanerCategory",
    "CleanerOption",
    "CleanerWorker",
    "PROTECTED_CRITICAL_FILES",
    "PROTECTED_FOLDER_PATTERNS",
    "STATE_DIR",
    "ScriptRunnerWorker",
    "TabCleaner",
    "WORKSPACE_ROOT",
    "build_chromium_cleaner_category",
    "build_dev_and_apps_cleaner_category",
    "build_firefox_cleaner_category",
    "build_system_cleaner_category",
    "check_sudo_active",
    "detect_history_sync",
    "discover_chromium_profiles",
    "format_bytes",
    "history_sync_warnings",
    "is_path_strictly_protected",
    "is_vacuum_allowed",
    "log_sre_action",
    "path_within_scope",
    "profile_has_protected_extension",
]


def check_sudo_active() -> bool:
    """Comprueba de forma no bloqueante si sudo está habilitado sin solicitar contraseña."""
    return is_sudo_session_active()


# ── 1. CONFIGURACIÓN Y RUTAS SRE ──────────────────────────────────────────────
CURRENT_USER = os.environ.get("USER", "tec")


def find_workspace_root() -> str:
    curr = os.path.abspath(__file__)
    while curr and curr != "/":
        if (
            os.path.exists(os.path.join(curr, "SCRIPTS", "sync_models_all.sh"))
            and os.path.exists(os.path.join(curr, "memory-bank"))
        ):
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
    entry: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "module": "tab_cleaner_bleachbit",
        "action": action,
        "target": target,
        "requested_by": CURRENT_USER,
        "result": result,
        "duration_ms": duration_ms,
        "detail": detail,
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


# ── 2. WORKERS ASÍNCRONOS ─────────────────────────────────────────────────────
class ScriptRunnerWorker(CancellableThread):
    """Ejecuta un script bash y emite su salida línea por línea en tiempo real."""
    sig_line = pyqtSignal(str, str)
    sig_finished = pyqtSignal(bool, str)

    def __init__(self, script_path: str, use_sudo: bool = False, parent=None):
        super().__init__(parent)
        self.script_path = script_path
        self.use_sudo = use_sudo
        self._proc = None

    def run(self):
        start_time = time.time()
        cmd = ["sudo", "-n", "bash", self.script_path] if self.use_sudo else ["bash", self.script_path]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )

            for line in iter(self._proc.stdout.readline, ""):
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


class CleanerWorker(CancellableThread):
    """
    Worker que ejecuta el escaneo (preview) o la limpieza real
    siguiendo la arquitectura y generadores de BleachBit.
    """
    sig_log = pyqtSignal(str, str)             # (mensaje, nivel)
    sig_progress = pyqtSignal(int, int)        # (actual, total)
    sig_stats = pyqtSignal(int, int, int, int) # (bytes, files, errors, protected)
    sig_option_bytes = pyqtSignal(str, int)    # (opt_id, bytes)
    sig_finished = pyqtSignal(dict)            # resumen final

    _BROWSER_BINARIES = {
        "chrome": frozenset({"chrome", "google-chrome", "google-chrome-stable"}),
        "brave": frozenset({"brave", "brave-browser", "brave-browser-stable"}),
        "chromium": frozenset({"chromium", "chromium-browser"}),
        "vivaldi": frozenset({"vivaldi", "vivaldi-bin"}),
        "edge": frozenset({"msedge", "microsoft-edge", "microsoft-edge-stable"}),
        "firefox": frozenset({"firefox", "firefox-esr", "firefox-bin"}),
    }
    _BROWSER_CONFIG_DIRS = {
        "chrome": os.path.expanduser("~/.config/google-chrome"),
        "brave": os.path.expanduser("~/.config/BraveSoftware/Brave-Browser"),
        "chromium": os.path.expanduser("~/.config/chromium"),
        "vivaldi": os.path.expanduser("~/.config/vivaldi"),
        "edge": os.path.expanduser("~/.config/microsoft-edge"),
        "firefox": os.path.expanduser("~/.mozilla/firefox"),
    }
    _PREFIX_TO_BROWSER = {
        "google_chrome__": "chrome",
        "brave_browser__": "brave",
        "chromium_browser__": "chromium",
        "vivaldi_browser__": "vivaldi",
        "edge_browser__": "edge",
        "firefox_browser__": "firefox",
    }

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

    def _option_browser_key(self, opt_id: str) -> Optional[str]:
        for prefix, b_key in self._PREFIX_TO_BROWSER.items():
            if opt_id.startswith(prefix):
                return b_key
        return None

    def _target_browsers(self) -> Set[str]:
        targets: Set[str] = set()
        for opt in self.selected_options:
            b_key = self._option_browser_key(opt.opt_id)
            if b_key:
                targets.add(b_key)
        return targets

    def _find_running_browsers(self, target_browsers: Optional[Set[str]] = None) -> Dict[str, List[psutil.Process]]:
        targets = target_browsers if target_browsers is not None else set(self._BROWSER_BINARIES.keys())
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
                "category_bytes": {},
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

        total_actions = sum(len(opt.actions) for opt in self.selected_options)
        current_action_idx = 0
        category_bytes: Dict[str, int] = {}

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
                        "Los archivos bloqueados en uso serán omitidos de forma segura.",
                        "warning",
                    )

        for opt in self.selected_options:
            b_key = self._option_browser_key(opt.opt_id)
            if b_key and b_key in blocked_browsers:
                continue
            if self.is_cancelled():
                self.sig_log.emit("⏹️ Operación cancelada por el usuario.", "warning")
                break

            self.sig_log.emit(f"📂 Procesando: {opt.label}", "info")
            opt_bytes = 0
            cat_key = opt.opt_id.split("__", 1)[0]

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
                        elif status == "OUT_OF_SCOPE":
                            self.total_protected += 1
                            self.sig_log.emit(f"  🛡️ [OUT_OF_SCOPE] Omitido por contención: {path}", "warning")
                        elif status in ("DELETED", "PREVIEW", "DELETED (sudo)", "DELETED (SSH)", "TRUNCATED"):
                            self.total_bytes += bytes_freed
                            opt_bytes += bytes_freed
                            self.total_files += 1
                            if "sudo" in status:
                                self.sig_log.emit(f"  🔑 [SUDO] Eliminado: {os.path.basename(path)} ({format_bytes(bytes_freed)})", "success")
                            elif status == "DELETED (SSH)":
                                self.sig_log.emit(f"  🌐 [SSH] Papelera remota vaciada: {path} ({format_bytes(bytes_freed)})", "success")
                            elif status == "TRUNCATED":
                                self.sig_log.emit(f"  ✂️ [TRUNCATED] {os.path.basename(path)} ({format_bytes(bytes_freed)})", "success")
                            if self.total_files % 50 == 0:
                                self.sig_stats.emit(self.total_bytes, self.total_files, self.total_errors, self.total_protected)
                        elif status in ("DELETED_DIR", "DELETED_DIR (sudo)"):
                            self.total_files += 1
                        elif status == "EXECUTED":
                            self.total_files += 1
                            self.sig_log.emit(f"  ✅ [CMD] Ejecutado: {path}", "success")
                        elif status == "VACUUMED":
                            self.total_bytes += bytes_freed
                            opt_bytes += bytes_freed
                            self.total_files += 1
                            self.sig_log.emit(f"  ✨ [VACUUM] Compactada: {os.path.basename(path)} (Liberados: {format_bytes(bytes_freed)})", "success")
                        elif status.startswith("VACUUM_PREVIEW"):
                            self.sig_log.emit(f"  🗄️ [{status}] {os.path.basename(path)}", "info")
                        elif status.startswith("LOCKED"):
                            self.total_errors += 1
                            self.sig_log.emit(f"  🔒 Base bloqueada: {os.path.basename(path)} — {status}", "warning")
                        elif status.startswith("OFFLINE") or status.startswith("TIMEOUT"):
                            self.sig_log.emit(f"  ⚠️ {status}: {path}", "warning")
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

            category_bytes[cat_key] = category_bytes.get(cat_key, 0) + opt_bytes
            self.sig_option_bytes.emit(opt.opt_id, opt_bytes)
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
            "category_bytes": category_bytes,
            "duration_ms": duration_ms,
            "cancelled": self.is_cancelled(),
        }

        journal_ok = log_sre_action(
            action="bleachbit_clean" if self.really_delete else "bleachbit_preview",
            target=f"{len(self.selected_options)} opciones",
            result=status,
            duration_ms=duration_ms,
            detail=(
                f"Liberados: {format_bytes(self.total_bytes)}, Archivos: {self.total_files}, "
                f"Errores: {self.total_errors}, Protegidos: {self.total_protected}"
            ),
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

        if category_bytes:
            cat_parts = [f"{k}: {format_bytes(v)}" for k, v in sorted(category_bytes.items()) if v > 0]
            if cat_parts:
                self.sig_log.emit("📊 Resumen por categoría: " + " · ".join(cat_parts), "info")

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
                    "⚠️ 0 archivos/acciones procesados pese a haber opciones seleccionadas.",
                    "warning",
                )

        final_msg = (
            f"✅ {mode_str} {status} en {duration_ms / 1000:.2f}s | "
            f"Espacio: {format_bytes(self.total_bytes)} | "
            f"Procesados: {self.total_files} | "
            f"Protegidos: {self.total_protected}"
        )
        self.sig_log.emit(final_msg, "header")
        self.sig_finished.emit(summary)


# ── 3. CABECERA CON CHECKBOX TRI-STATE ────────────────────────────────────────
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


# ── 4. WIDGET PRINCIPAL DE LA PESTAÑA (TAB CLEANER) ───────────────────────────
class TabCleaner(QWidget):
    """
    Pestaña 7 de FloydIA Suite: Motor de Limpieza BleachBit+ con soporte Multi-Perfil
    (Chrome, Brave, Chromium, Vivaldi, Edge, Firefox), Sistema Linux y Dev Caches.
    """
    _MATRIX_COL_CATS = (
        "google_chrome",
        "brave_browser",
        "chromium_browser",
        "vivaldi_browser",
        "edge_browser",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.categories: List[CleanerCategory] = []
        self.worker: Optional[CleanerWorker] = None
        self.script_worker: Optional[ScriptRunnerWorker] = None
        self._syncing_header = False
        self._syncing_tree = False
        self._option_bytes: Dict[str, int] = {}
        self._zombie_workers: List[Any] = []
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
        """Inicializa los limpiadores descubriendo navegadores, Sistema y Dev Caches."""
        self.categories.clear()

        chromium_specs = [
            ("google_chrome", "Google Chrome", "🌐", "~/.config/google-chrome", "~/.cache/google-chrome"),
            ("brave_browser", "Brave Browser", "🦁", "~/.config/BraveSoftware/Brave-Browser", "~/.cache/BraveSoftware/Brave-Browser"),
            ("chromium_browser", "Chromium", "🧭", "~/.config/chromium", "~/.cache/chromium"),
            ("vivaldi_browser", "Vivaldi", "🎻", "~/.config/vivaldi", "~/.cache/vivaldi"),
            ("edge_browser", "Microsoft Edge", "🌀", "~/.config/microsoft-edge", "~/.cache/microsoft-edge"),
        ]
        for cid, label, icon, cfg_base, cch_base in chromium_specs:
            cat = build_chromium_cleaner_category(cid, label, icon, cfg_base, cch_base)
            if cat:
                self.categories.append(cat)

        ff_cat = build_firefox_cleaner_category()
        if ff_cat:
            self.categories.append(ff_cat)

        self.categories.append(build_system_cleaner_category())

        dev_cat = build_dev_and_apps_cleaner_category()
        if dev_cat:
            self.categories.append(dev_cat)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        # ── CABECERA SUPERIOR & SHIELD ────────────────────────────────────────
        header_frame = QFrame()
        header_frame.setObjectName("CleanerHeader")
        header_frame.setStyleSheet(
            f"QFrame#CleanerHeader {{ background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 8px; padding: 10px; }}"
        )
        header_lay = QHBoxLayout(header_frame)
        header_lay.setContentsMargins(12, 8, 12, 8)

        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        lbl_title = QLabel("🧹 SRE BleachBit+ Cleaner & Multi-Profile Optimizer")
        lbl_title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        lbl_title.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; border: none;")

        lbl_desc = QLabel("Limpieza profunda modular con Allowlist Inmutable, Dry-Run estricto, SQLite WAL VACUUM y soporte multi-perfil.")
        lbl_desc.setFont(QFont("Inter", 8))
        lbl_desc.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; border: none;")
        lbl_desc.setWordWrap(True)
        title_box.addWidget(lbl_title)
        title_box.addWidget(lbl_desc)
        header_lay.addLayout(title_box, stretch=1)

        shield_badge = QFrame()
        shield_badge.setObjectName("ShieldBadge")
        shield_badge.setStyleSheet(
            "QFrame#ShieldBadge { background-color: rgba(76, 168, 122, 0.14); "
            "border: 1px solid rgba(76, 168, 122, 0.35); border-radius: 6px; padding: 4px 10px; }"
        )
        shield_lay = QHBoxLayout(shield_badge)
        shield_lay.setContentsMargins(6, 4, 6, 4)
        lbl_shield = QLabel("🛡️ Bitwarden, Antigravity & Privados: Blindados")
        lbl_shield.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        lbl_shield.setStyleSheet(f"color: {COLOR_SUCCESS}; border: none;")
        shield_lay.addWidget(lbl_shield)
        header_lay.addWidget(shield_badge)
        layout.addWidget(header_frame)

        # ── KPI METRICS CARDS ─────────────────────────────────────────────────
        kpi_lay = QHBoxLayout()
        kpi_lay.setSpacing(10)
        self.kpi_space = self._create_kpi_card("📦 Espacio Liberable", "0.00 MB", COLOR_PRIMARY_CYAN)
        self.kpi_files = self._create_kpi_card("📄 Procesados / Acciones", "0", COLOR_SECONDARY_BLUE)
        self.kpi_protected = self._create_kpi_card("🛡️ Protegidos / Omitidos", "0", COLOR_SUCCESS)
        self.kpi_errors = self._create_kpi_card("⚠️ Errores / Bloqueados", "0", COLOR_WARNING)
        kpi_lay.addWidget(self.kpi_space)
        kpi_lay.addWidget(self.kpi_files)
        kpi_lay.addWidget(self.kpi_protected)
        kpi_lay.addWidget(self.kpi_errors)
        layout.addLayout(kpi_lay)

        # ── SPLITTER PRINCIPAL ────────────────────────────────────────────────
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet(f"QSplitter::handle {{ background-color: {COLOR_BORDER}; width: 2px; }}")

        # PANEL IZQUIERDO
        left_widget = QWidget()
        left_lay = QVBoxLayout(left_widget)
        left_lay.setContentsMargins(0, 0, 8, 0)
        left_lay.setSpacing(8)

        # Barra de presets inteligentes
        preset_lay = FlowLayout(h_spacing=6, v_spacing=6)
        self.btn_select_all = self._make_preset_btn("✅ Todo", lambda: self.set_all_checked(True))
        self.btn_select_safe = self._make_preset_btn(
            "🛡️ Rutina Segura",
            self.select_safe_presets,
            "Marca opciones seguras sin advertencia; omite ítems Sudo si Modo Sudo está inactivo.",
        )
        self.btn_select_browsers = self._make_preset_btn(
            "🌐 Solo Navegadores",
            self.select_browsers_presets,
            "Marca únicamente cachés seguros y SQLite VACUUM de todos los navegadores.",
        )
        self.btn_select_history = self._make_preset_btn(
            "📜 Solo Historial",
            self.select_history_presets,
            "Selecciona únicamente el historial (+WAL/SHM) de todos los perfiles Chromium.",
        )
        self.btn_select_logout = self._make_preset_btn(
            "🔓 Logout Google",
            self.select_logout_presets,
            "Selecciona Historial + Logout Google/Sesiones en todos los perfiles (Bitwarden y Bookmarks blindados).",
        )
        self.btn_select_dev = self._make_preset_btn(
            "🛠️ Dev Caches",
            self.select_dev_presets,
            "Selecciona únicamente cachés regenerables de desarrollo, Flatpak e IDEs.",
        )
        self.btn_select_none = self._make_preset_btn("❌ Nada", lambda: self.set_all_checked(False))

        for btn in (
            self.btn_select_safe,
            self.btn_select_browsers,
            self.btn_select_history,
            self.btn_select_logout,
            self.btn_select_dev,
            self.btn_select_all,
            self.btn_select_none,
        ):
            preset_lay.addWidget(btn)
        left_lay.addLayout(preset_lay)

        # Barra de estado de navegadores + contador de selección
        browser_bar = FlowLayout(h_spacing=8, v_spacing=6)
        self.lbl_browser_proc = QLabel("🟢 Navegadores: Listos")
        self.lbl_browser_proc.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.lbl_browser_proc.setStyleSheet(
            "color: #10B981; background-color: rgba(16, 185, 129, 0.12); "
            "border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;"
        )
        self.chk_auto_close = QCheckBox("🔄 Auto-cerrar navegadores marcados")
        self.chk_auto_close.setChecked(True)
        self.chk_auto_close.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.chk_auto_close.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        self.chk_auto_close.setToolTip(
            "Envía SIGTERM/SIGKILL solo a los navegadores con opciones seleccionadas antes de limpiar SQLite/WAL."
        )
        self.lbl_selection_summary = QLabel("📋 0 opciones seleccionadas")
        self.lbl_selection_summary.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.lbl_selection_summary.setStyleSheet(
            f"color: {COLOR_PRIMARY_CYAN}; background-color: rgba(0, 245, 212, 0.08); "
            f"border: 1px solid {COLOR_BORDER}; border-radius: 4px; padding: 3px 8px;"
        )
        browser_bar.addWidget(self.lbl_browser_proc)
        browser_bar.addWidget(self.chk_auto_close)
        browser_bar.addStretch()
        browser_bar.addWidget(self.lbl_selection_summary)
        left_lay.addLayout(browser_bar)

        # Sub-pestañas: Matriz de Perfiles | Sistema & Árbol Completo
        self.left_tabs = QTabWidget()
        self.left_tabs.setStyleSheet(f"""
            QTabWidget::pane {{ border: 1px solid {COLOR_BORDER}; border-radius: 6px; background-color: {COLOR_BG_CARD}; }}
            QTabBar::tab {{ background: {COLOR_BG_DARK}; color: {COLOR_TEXT_MUTED}; padding: 6px 12px; border: 1px solid {COLOR_BORDER}; border-bottom: none; border-top-left-radius: 5px; border-top-right-radius: 5px; }}
            QTabBar::tab:selected {{ background: {COLOR_BG_CARD}; color: {COLOR_PRIMARY_CYAN}; font-weight: bold; }}
        """)

        # Tab A: Matriz compacta de perfiles (7 columnas; cols 0..4 preservan compatibilidad)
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

        self.browser_table = QTableWidget(0, 7)
        self.browser_header = CheckableHeaderView({1, 2, 3, 4}, self.browser_table)
        self.browser_table.setHorizontalHeader(self.browser_header)
        self.browser_table.setHorizontalHeaderLabels(
            ["Perfil", "  Caché", "  Historial", "  Logout", "  Plugins", "Estado", "Est. MB"]
        )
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
        hdr.setMinimumSectionSize(54)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4, 5, 6):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.checkClicked.connect(self._on_matrix_header_clicked)
        self.browser_table.itemChanged.connect(self._on_matrix_item_changed)
        matrix_lay.addWidget(self.browser_table)

        lbl_hdr_hint = QLabel(
            "💡 Haz clic en el checkbox de cualquier cabecera (Caché, Historial, Logout, Plugins) para marcar/desmarcar todos los perfiles visibles. "
            "Estado: 🛡️ BW = Bitwarden blindado · ☁️ Sync = Historial sincronizado."
        )
        lbl_hdr_hint.setFont(QFont("Inter", 7))
        lbl_hdr_hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        lbl_hdr_hint.setWordWrap(True)
        matrix_lay.addWidget(lbl_hdr_hint)
        self.left_tabs.addTab(matrix_tab, "🌐 Perfiles (Matriz)")

        # Tab B: QTreeWidget completo con buscador y 2 columnas
        tree_tab = QWidget()
        tree_lay = QVBoxLayout(tree_tab)
        tree_lay.setContentsMargins(6, 6, 6, 6)
        tree_lay.setSpacing(6)

        self.txt_tree_filter = QLineEdit()
        self.txt_tree_filter.setPlaceholderText("🔍 Filtrar categoría u opción (ej. apt, journal, firefox, pip, docker)...")
        self.txt_tree_filter.setStyleSheet(
            f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 4px; padding: 4px 8px; color: {COLOR_TEXT_MAIN};"
        )
        self.txt_tree_filter.textChanged.connect(self._filter_tree)
        tree_lay.addWidget(self.txt_tree_filter)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Opción / Categoría", "Tamaño / Sudo"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setStyleSheet(f"""
            QTreeWidget {{
                background-color: {COLOR_BG_CARD};
                border: 1px solid {COLOR_BORDER};
                border-radius: 6px;
                padding: 4px;
                color: {COLOR_TEXT_MAIN};
            }}
            QTreeWidget::item {{
                padding: 3px;
                border-radius: 4px;
            }}
            QTreeWidget::item:hover {{
                background-color: rgba(0, 245, 212, 0.08);
            }}
            QTreeWidget::item:selected {{
                background-color: rgba(0, 245, 212, 0.15);
                color: {COLOR_PRIMARY_CYAN};
            }}
            QHeaderView::section {{
                background-color: #14181E;
                color: {COLOR_TEXT_MUTED};
                font-weight: 600;
                padding: 4px 8px;
                border: none;
                border-bottom: 1px solid {COLOR_BORDER};
            }}
        """)
        self.tree.itemChanged.connect(self.on_tree_item_changed)
        self.tree.itemClicked.connect(self.on_tree_item_clicked)
        self.populate_tree()
        tree_lay.addWidget(self.tree)

        self.desc_card = QFrame()
        self.desc_card.setStyleSheet(
            f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 8px;"
        )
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

        self.left_tabs.addTab(tree_tab, "🐧 Sistema && Árbol Completo")
        left_lay.addWidget(self.left_tabs)

        self.populate_browser_matrix()
        self._update_selection_summary()
        self._refresh_browser_proc_badge()

        splitter.addWidget(left_widget)

        # PANEL DERECHO: Toolbar de consola + Consola + Progreso + Sudo + Botonera
        right_widget = QWidget()
        right_lay = QVBoxLayout(right_widget)
        right_lay.setContentsMargins(8, 0, 0, 0)
        right_lay.setSpacing(8)

        console_toolbar = QHBoxLayout()
        console_toolbar.setSpacing(6)
        lbl_con = QLabel("🖥️ Consola de Auditoría")
        lbl_con.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        lbl_con.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        console_toolbar.addWidget(lbl_con)
        console_toolbar.addStretch()

        self.btn_refresh_profiles = self._make_preset_btn(
            "🔄 Refrescar",
            self.refresh_categories,
            "Vuelve a descubrir perfiles y categorías sin reiniciar FloydIA Suite.",
        )
        self.btn_clear_console = self._make_preset_btn(
            "🧹 Limpiar",
            self.clear_console,
            "Limpia el texto de la consola.",
        )
        self.btn_export_report = self._make_preset_btn(
            "💾 Exportar",
            self.export_report,
            "Guarda el reporte de la consola en el directorio de estado de FloydIA Suite.",
        )
        console_toolbar.addWidget(self.btn_refresh_profiles)
        console_toolbar.addWidget(self.btn_clear_console)
        console_toolbar.addWidget(self.btn_export_report)
        right_lay.addLayout(console_toolbar)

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

        sudo_bar = FlowLayout(h_spacing=8, v_spacing=6)
        self.chk_sudo = QCheckBox("🔑 Modo Privilegiado (sudo)")
        self.chk_sudo.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.chk_sudo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_sudo.setToolTip("Habilita permisos de root para papeleras en /mnt/, APT/Pacman, journals y logs del sistema.")
        self.chk_sudo.setStyleSheet(f"""
            QCheckBox {{ color: {COLOR_TEXT_MAIN}; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px;
                border: 1px solid {COLOR_PRIMARY_CYAN};
                border-radius: 4px;
                background-color: {COLOR_BG_DARK};
            }}
            QCheckBox::indicator:checked {{ background-color: {COLOR_PRIMARY_CYAN}; }}
        """)
        self.chk_sudo.toggled.connect(self.on_sudo_toggled)

        self.lbl_sudo_status = QLabel("🛡️ Sudo: Inactivo")
        self.lbl_sudo_status.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.lbl_sudo_status.setStyleSheet(
            "color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); "
            "border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;"
        )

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
            QPushButton:hover {{ background-color: rgba(0, 245, 212, 0.25); }}
        """)
        self.btn_run_script.clicked.connect(self.run_trash_script_directly)

        sudo_bar.addWidget(self.chk_sudo)
        sudo_bar.addWidget(self.lbl_sudo_status)
        sudo_bar.addStretch()
        sudo_bar.addWidget(self.btn_run_script)
        right_lay.addLayout(sudo_bar)

        btn_bar = FlowLayout(h_spacing=8, v_spacing=6)
        self.btn_preview = QPushButton("🔍 Vista Previa (Dry-Run)")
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
            QPushButton:hover {{ background-color: {COLOR_BG_ACTIVE}; border-color: {COLOR_PRIMARY_CYAN}; }}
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
            QPushButton:hover { background-color: #217E7B; border-color: #2E9B97; color: #FFFFFF; }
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
            QPushButton:hover {{ background-color: rgba(239, 68, 68, 0.3); }}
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
        splitter.setSizes([640, 420])
        layout.addWidget(splitter)

        # Única sincronización de estado real de Sudo al arrancar
        self.sync_sudo_status_from_system()

        self.append_log("🟢 Módulo SRE BleachBit+ Cleaner inicializado.", "success")
        self.append_log(f"🛡️ Allowlist blindada (Bitwarden {BITWARDEN_EXTENSION_ID}, Antigravity, Privados).", "info")
        self.append_log(f"🔍 Detectadas {len(self.categories)} categorías listas para analizar (Dry-Run por defecto).", "info")

    def _make_preset_btn(self, text: str, slot, tooltip: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {COLOR_BG_CARD};
                border: 1px solid {COLOR_BORDER};
                color: {COLOR_TEXT_MAIN};
                border-radius: 5px;
                padding: 4px 9px;
            }}
            QPushButton:hover {{
                background-color: {COLOR_BG_ACTIVE};
                border-color: {COLOR_PRIMARY_CYAN};
                color: {COLOR_PRIMARY_CYAN};
            }}
        """)
        if tooltip:
            btn.setToolTip(tooltip)
        btn.clicked.connect(slot)
        return btn

    def _create_kpi_card(self, title: str, val: str, color_hex: str) -> QFrame:
        card = QFrame()
        card.setObjectName("KpiCard")
        card.setStyleSheet(
            f"QFrame#KpiCard {{ background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 6px; padding: 6px; }}"
        )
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
        self._syncing_tree = True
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
                badge = "🔑 Sudo" if opt.requires_sudo else "—"
                opt_item.setText(1, badge)
                opt_item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            # Colapsar categorías grandes de navegadores para mantener el árbol legible
            expand = (cat.cat_id == "linux_system") or (len(cat.options) <= 10)
            cat_item.setExpanded(expand)

        self.tree.blockSignals(False)
        self._syncing_tree = False

    def _filter_tree(self, text: str):
        needle = text.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            cat_match = not needle or needle in top.text(0).lower()
            any_child_visible = False
            for j in range(top.childCount()):
                child = top.child(j)
                match = cat_match or (needle in child.text(0).lower())
                child.setHidden(not match)
                if match:
                    any_child_visible = True
            top.setHidden(not (cat_match or any_child_visible))
            if needle and any_child_visible:
                top.setExpanded(True)

    def _update_selection_summary(self):
        if not hasattr(self, "lbl_selection_summary"):
            return
        selected = self.get_selected_options()
        sudo_cnt = sum(1 for o in selected if o.requires_sudo)
        txt = f"📋 {len(selected)} seleccionadas"
        if sudo_cnt:
            txt += f" ({sudo_cnt} Sudo)"
        self.lbl_selection_summary.setText(txt)

    def _apply_option_predicate(self, predicate):
        self._syncing_tree = True
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "option":
                    opt: CleanerOption = data["data"]
                    child.setCheckState(0, Qt.CheckState.Checked if predicate(opt) else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._syncing_tree = False
        self._sync_matrix_from_tree()
        self._update_selection_summary()

    def set_all_checked(self, checked: bool):
        self._apply_option_predicate(lambda _opt: checked)

    def select_safe_presets(self):
        """Selecciona opciones sin advertencia; omite las que requieren sudo si Modo Sudo está inactivo."""
        sudo_active = self.chk_sudo.isChecked() if hasattr(self, "chk_sudo") else False
        self._apply_option_predicate(lambda opt: (not opt.is_warning) and (sudo_active or not opt.requires_sudo))

    def select_browsers_presets(self):
        """Selecciona cachés seguros y SQLite VACUUM de todos los navegadores detectados."""
        browser_prefixes = tuple(CleanerWorker._PREFIX_TO_BROWSER.keys())
        self._apply_option_predicate(
            lambda opt: opt.opt_id.startswith(browser_prefixes) and not opt.is_warning
        )

    def select_history_presets(self):
        """Selecciona únicamente el historial de navegación de todos los perfiles."""
        self._apply_option_predicate(lambda opt: opt.opt_id.endswith("__history"))

    def select_logout_presets(self):
        """Selecciona Historial + Logout Google/Sesiones en todos los perfiles."""
        self._apply_option_predicate(
            lambda opt: opt.opt_id.endswith("__history") or opt.opt_id.endswith("__google_logout")
        )

    def select_dev_presets(self):
        """Selecciona únicamente cachés regenerables de desarrollo, Flatpak e IDEs."""
        self._apply_option_predicate(
            lambda opt: (opt.opt_id == "system__dev_caches" or opt.opt_id.startswith("dev_apps__"))
            and not opt.is_warning
        )

    def refresh_categories(self):
        """Re-descubre perfiles y categorías sin reiniciar la aplicación."""
        if is_worker_running(self.worker) or is_worker_running(self.script_worker):
            QMessageBox.warning(self, "Ocupado", "Espera a que termine la operación actual antes de refrescar.")
            return
        self._option_bytes.clear()
        self.init_categories()
        self.populate_tree()
        self.populate_browser_matrix()
        self._update_selection_summary()
        self._refresh_browser_proc_badge()
        self.append_log(f"🔄 Perfiles y categorías refrescados ({len(self.categories)} categorías).", "success")

    def clear_console(self):
        self.console.clear()

    def export_report(self):
        """Exporta el contenido actual de la consola a STATE_DIR."""
        os.makedirs(STATE_DIR, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(STATE_DIR, f"cleaner_report_{ts}.txt")
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(self.console.toPlainText() + "\n")
            self.append_log(f"💾 Reporte exportado en: {out_path}", "success")
        except OSError as exc:
            self.append_log(f"❌ Error exportando reporte: {exc}", "error")

    # ── MATRIZ COMPACTA DE PERFILES ───────────────────────────────────────────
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

    def _profile_status_badge(self, cat_id: str, profile_dir: str, browser: str) -> Tuple[str, str]:
        parts: List[str] = []
        tips: List[str] = []
        if profile_dir and profile_has_protected_extension(profile_dir):
            parts.append("🛡️ BW")
            tips.append("Bitwarden detectado y blindado (Service Worker omitido por seguridad).")
        if profile_dir and browser:
            sync_on, reason = detect_history_sync(profile_dir, browser)
            if sync_on:
                parts.append("☁️ Sync")
                tips.append(f"Sincronización de historial activa ({reason}).")
        if not parts:
            return "OK", "Sin extensiones críticas ni Sync de historial detectado."
        return " · ".join(parts), " ".join(tips)

    def _profile_bytes(self, cat_id: str, fn: str) -> int:
        prefix = f"{cat_id}__{fn}__"
        return sum(v for k, v in self._option_bytes.items() if k.startswith(prefix))

    def populate_browser_matrix(self):
        """Puebla la matriz compacta de perfiles (1 fila por perfil Chromium)."""
        if not hasattr(self, "browser_table"):
            return
        self.browser_table.blockSignals(True)
        self.browser_table.setRowCount(0)

        rows_meta: List[Tuple[str, str, str, str, str, str]] = []
        for cat in self.categories:
            if cat.cat_id not in self._MATRIX_COL_CATS:
                continue
            seen_profiles: Set[str] = set()
            for opt in cat.options:
                parts = opt.opt_id.split("__")
                if len(parts) == 3 and parts[1] not in seen_profiles:
                    seen_profiles.add(parts[1])
                    fn = parts[1]
                    dn = opt.label.split("[", 1)[1].rstrip("]") if "[" in opt.label else fn
                    rows_meta.append((cat.cat_id, cat.icon, fn, dn, opt.profile_dir, opt.browser))

        opt_map = self._tree_option_map()
        col_suffixes = [
            ("web_cache", "gpu_cache", "service_workers", "sqlite_vacuum"),
            ("history",),
            ("google_logout",),
            ("plugin_cache",),
        ]
        for r_idx, (cat_id, icon, fn, dn, prof_dir, browser) in enumerate(rows_meta):
            self.browser_table.insertRow(r_idx)
            self.browser_table.setRowHeight(r_idx, 30)

            name_item = QTableWidgetItem(f"{icon} {dn}")
            name_item.setData(Qt.ItemDataRole.UserRole, (cat_id, fn))
            name_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.browser_table.setItem(r_idx, 0, name_item)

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

            badge_txt, badge_tip = self._profile_status_badge(cat_id, prof_dir, browser)
            status_item = QTableWidgetItem(badge_txt)
            status_item.setToolTip(badge_tip)
            status_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.browser_table.setItem(r_idx, 5, status_item)

            sz = self._profile_bytes(cat_id, fn)
            size_item = QTableWidgetItem(format_bytes(sz) if sz > 0 else "—")
            size_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.browser_table.setItem(r_idx, 6, size_item)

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
                if (
                    it is not None
                    and (it.flags() & Qt.ItemFlag.ItemIsEnabled)
                    and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable)
                ):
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
            sz_item = self.browser_table.item(r_idx, 6)
            if sz_item:
                sz = self._profile_bytes(cat_id, fn)
                sz_item.setText(format_bytes(sz) if sz > 0 else "—")
        self.browser_table.blockSignals(False)
        self._sync_matrix_header_states()

    def _on_matrix_item_changed(self, item: QTableWidgetItem):
        col = item.column()
        if col not in (1, 2, 3, 4):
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
        self._syncing_tree = True
        self.tree.blockSignals(True)
        for sfx in col_suffixes.get(col, ()):
            t_item = opt_map.get(f"{cat_id}__{fn}__{sfx}")
            if t_item:
                t_item.setCheckState(0, state)
        self.tree.blockSignals(False)
        self._syncing_tree = False
        if col == 3:
            item.setBackground(QColor(245, 158, 11, 45) if state == Qt.CheckState.Checked else QColor(0, 0, 0, 0))
        if not getattr(self, "_syncing_header", False):
            self._sync_matrix_header_states()
        self._update_selection_summary()

    def _on_matrix_header_clicked(self, col: int):
        if col not in (1, 2, 3, 4):
            return
        enabled_items = []
        for r in range(self.browser_table.rowCount()):
            if self.browser_table.isRowHidden(r):
                continue
            it = self.browser_table.item(r, col)
            if (
                it is not None
                and (it.flags() & Qt.ItemFlag.ItemIsEnabled)
                and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable)
            ):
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
        self._update_selection_summary()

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
        all_bins: Set[str] = set()
        for bins in CleanerWorker._BROWSER_BINARIES.values():
            all_bins |= bins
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
            self.lbl_browser_proc.setText("🟢 Navegadores: Detenidos")
            self.lbl_browser_proc.setStyleSheet(
                "color: #10B981; background-color: rgba(16, 185, 129, 0.12); "
                "border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;"
            )

    def on_tree_item_changed(self, item: QTreeWidgetItem, column: int):
        if self._syncing_tree or column != 0:
            return
        self._syncing_tree = True
        try:
            self._sync_matrix_from_tree()
            self._update_selection_summary()
        finally:
            self._syncing_tree = False

    def on_tree_item_clicked(self, item: QTreeWidgetItem, column: int):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return

        if data.get("type") == "option":
            opt: CleanerOption = data["data"]
            self.lbl_opt_title.setText(f"📌 {opt.label}")
            warn_str = f"\n⚠️ ADVERTENCIA: {opt.warning_msg}" if opt.is_warning else ""
            sudo_str = "\n🔑 Requiere Modo Sudo." if opt.requires_sudo else ""
            self.lbl_opt_detail.setText(f"{opt.description}{warn_str}{sudo_str}\nAcciones programadas: {len(opt.actions)}")
        elif data.get("type") == "category":
            cat: CleanerCategory = data["data"]
            self.lbl_opt_title.setText(f"{cat.icon} {cat.label}")
            self.lbl_opt_detail.setText(f"{cat.description}\nOpciones disponibles: {len(cat.options)}")

    def get_selected_options(self) -> List[CleanerOption]:
        selected: List[CleanerOption] = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                if child.checkState(0) == Qt.CheckState.Checked:
                    data = child.data(0, Qt.ItemDataRole.UserRole)
                    if data and data.get("type") == "option":
                        selected.append(data["data"])
        return selected

    def on_worker_option_bytes(self, opt_id: str, size_bytes: int):
        self._option_bytes[opt_id] = size_bytes
        opt_map = self._tree_option_map()
        t_item = opt_map.get(opt_id)
        if t_item:
            data = t_item.data(0, Qt.ItemDataRole.UserRole)
            opt: Optional[CleanerOption] = data["data"] if data else None
            suffix = " 🔑" if (opt and opt.requires_sudo) else ""
            self.tree.blockSignals(True)
            t_item.setText(1, f"{format_bytes(size_bytes)}{suffix}" if size_bytes > 0 else ("🔑 Sudo" if suffix else "0 B"))
            self.tree.blockSignals(False)

        parts = opt_id.split("__")
        if len(parts) == 3 and hasattr(self, "browser_table"):
            cat_id, fn = parts[0], parts[1]
            total = self._profile_bytes(cat_id, fn)
            for r in range(self.browser_table.rowCount()):
                nm = self.browser_table.item(r, 0)
                if nm and nm.data(Qt.ItemDataRole.UserRole) == (cat_id, fn):
                    sz_item = self.browser_table.item(r, 6)
                    if sz_item:
                        self.browser_table.blockSignals(True)
                        sz_item.setText(format_bytes(total) if total > 0 else "0 B")
                        self.browser_table.blockSignals(False)
                    break

    # ── LOGGING Y CONSOLA ─────────────────────────────────────────────────────
    def append_log(self, text: str, level: str = "info"):
        color_map = {
            "header": COLOR_PRIMARY_CYAN,
            "info": "#A8B3C2",
            "success": "#10B981",
            "warning": "#F59E0B",
            "error": "#EF4444",
        }
        color = color_map.get(level, "#A8B3C2")
        timestamp = time.strftime("%H:%M:%S")
        html = f"<span style='color: #475569;'>[{timestamp}]</span> <span style='color: {color};'>{text}</span>"
        self.console.appendHtml(html)
        self.console.verticalScrollBar().setValue(self.console.verticalScrollBar().maximum())

    # ── GESTIÓN DE SUDO Y SCRIPTS ─────────────────────────────────────────────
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
            if check_sudo_active():
                self.sync_sudo_status_from_system()
                self.append_log("🔑 Modo Sudo activado con éxito (privilegios de root verificados).", "success")
                return

            pwd, ok = QInputDialog.getText(
                self,
                "Autenticación Sudo",
                "Introduce la contraseña de sudo para habilitar permisos de root:",
                QLineEdit.EchoMode.Password,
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
                self.lbl_sudo_status.setStyleSheet(
                    "color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); "
                    "border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;"
                )
                self.append_log("🛡️ Modo Sudo desactivado.", "info")

    def _reset_sudo_ui(self):
        self.chk_sudo.blockSignals(True)
        self.chk_sudo.setChecked(False)
        self.chk_sudo.blockSignals(False)
        self.lbl_sudo_status.setText("🛡️ Sudo: Inactivo")
        self.lbl_sudo_status.setStyleSheet(
            "color: #94A3B8; background-color: rgba(148, 163, 184, 0.1); "
            "border: 1px solid #475569; border-radius: 4px; padding: 3px 8px;"
        )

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
                "💡 Nota: El Modo Sudo está inactivo. Las papeleras de /mnt/ que requieran permisos de root podrían omitirse.\n\n"
                "¿Deseas continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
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

        sudo_note = (
            "\n🔑 Modo Sudo: ACTIVO (Operaciones privilegiadas permitidas)."
            if self.chk_sudo.isChecked()
            else "\n🛡️ Modo Sudo: INACTIVO (Solo permisos de usuario normal)."
        )
        sync_note = ""
        sync_profiles = history_sync_warnings(selected)
        if sync_profiles:
            names = ", ".join(os.path.basename(p) for p in sync_profiles)
            sync_note = (
                f"\n\n⚠️ AVISO: Historial marcado sin Logout y Sync activo en: {names}.\n"
                "El historial se borrará en disco, pero el navegador puede restaurarlo al reabrir. "
                "Marca Logout en ese perfil o desactiva la sincronización de historial."
            )

        reply = QMessageBox.question(
            self,
            "Confirmar Limpieza",
            f"¿Deseas proceder con la limpieza real de {len(selected)} opciones seleccionadas?{sudo_note}{sync_note}\n\n"
            "🛡️ Bitwarden, extensiones, Antigravity y montajes privados están blindados.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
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
        self._option_bytes.clear()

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
        self.worker.sig_option_bytes.connect(self.on_worker_option_bytes)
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
        self._update_kpi(self.kpi_protected, f"{protected_count} OK")

    def on_worker_finished(self, summary: dict):
        self.btn_preview.setEnabled(True)
        self.btn_clean.setEnabled(True)
        self.btn_run_script.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress_bar.setValue(100)

        self._update_kpi(self.kpi_space, format_bytes(summary["total_bytes"]))
        self._update_kpi(self.kpi_files, f"{summary['total_files']:,}")
        self._update_kpi(self.kpi_errors, str(summary["total_errors"]))
        self._update_kpi(self.kpi_protected, f"{summary['total_protected']} OK")
        status = summary.get("status", "")
        if status == "COMPLETED_WITH_WARNINGS":
            self.append_log(
                "⚠️ Limpieza completada CON ADVERTENCIAS: revisa el log (Sync, permisos o navegador bloqueado).",
                "warning",
            )
        elif status == "FAILED":
            self.append_log("❌ La limpieza falló; el detalle quedó en el journal.", "error")
        self._refresh_browser_proc_badge()

    # ── PERSISTENCIA DE SESIÓN & SHUTDOWN ─────────────────────────────────────
    def save_state(self) -> dict:
        """Guarda los IDs de opciones seleccionadas y el estado de sudo."""
        checked_ids = [opt.opt_id for opt in self.get_selected_options()]
        return {
            "checked_options": checked_ids,
            "sudo_enabled": self.chk_sudo.isChecked(),
        }

    def restore_state(self, state: dict) -> None:
        """Restaura los checkboxes de sesión y el estado de sudo."""
        checked_ids = set(state.get("checked_options", []))
        if checked_ids:
            self._apply_option_predicate(lambda opt: opt.opt_id in checked_ids)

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
