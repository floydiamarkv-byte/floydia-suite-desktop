#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Dashboard Interactivo OpenCode & Monitor de Enjambre en Tiempo Real
Muestra cuentas OpenCode (C1..C7 sin exponer claves), cuotas de bolsa compartida,
motor activo (harness_mode.json), estado proxy :8088 y procesos de agentes/enjambre en vivo.
"""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget
)

from theme import (
    COLOR_BG_CARD, COLOR_BORDER, COLOR_DANGER, COLOR_PRIMARY_CYAN,
    COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker
)

from modules._paths import ensure_scripts_on_path, find_workspace_root, resolve_env_line
from modules.state_store import sanitize_sensitive_text

WORKSPACE_ROOT = Path(find_workspace_root())
HARNESS_MODE_FILE = WORKSPACE_ROOT / "SCRIPTS" / "harness_mode.json"
EVENTS_LOG = WORKSPACE_ROOT / ".session" / "harness_events.jsonl"


def _load_env_keys_safe() -> List[str]:
    ensure_scripts_on_path()
    try:
        from env_loader import load_env  # type: ignore
        env = load_env()
        return sorted(k for k, v in env.items() if "OPENCODE" in k.upper() and str(v).strip())
    except Exception:
        pass
    env_file = WORKSPACE_ROOT / ".env"
    if not env_file.is_file():
        return []
    parse_line = resolve_env_line()
    keys: List[str] = []
    try:
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            k, v = parse_line(raw)
            if k and "OPENCODE" in k.upper() and str(v).strip():
                keys.append(k)
    except Exception:
        return []
    return sorted(set(keys))


def _mask_account(acct: str) -> str:
    s = str(acct or "").strip()
    if "@" not in s:
        return s or "—"
    local, dom = s.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else (local[:1] or "*")
    return f"{prefix}***@{dom}"


def _probe_proxy_8088() -> str:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8088/health", timeout=1.5) as r:
            return f"🟢 ACTIVO (HTTP {r.status})"
    except Exception:
        return "🔴 CAÍDO (:8088)"


def _active_agent_processes() -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    try:
        proc = subprocess.run(["ps", "-eo", "pid,pcpu,pmem,etime,cmd"], capture_output=True, text=True, timeout=3)
        keywords = ("opencode", "dsh ", "hermes", "claude", "enjambre.py", "nvidia_rate_limiter")
        for line in proc.stdout.splitlines()[1:]:
            low = line.lower()
            if any(k in low for k in keywords) and "floydia_suite_app" not in low:
                parts = line.strip().split(None, 4)
                if len(parts) == 5:
                    found.append({
                        "pid": parts[0],
                        "cpu": parts[1],
                        "mem": parts[2],
                        "etime": parts[3],
                        "cmd": sanitize_sensitive_text(parts[4])[:90],
                    })
    except Exception:
        pass
    return found


class OpencodeDashboardWorker(CancellableThread):
    snapshot_ready = pyqtSignal(dict)

    def run(self):
        if self.is_cancelled() or sys.is_finalizing():
            return
        hm_data: Dict[str, Any] = {}
        hm_err = ""
        if HARNESS_MODE_FILE.exists():
            try:
                hm_data = json.loads(HARNESS_MODE_FILE.read_text(encoding="utf-8"))
            except Exception as exc:
                hm_err = sanitize_sensitive_text(str(exc))

        if self.is_cancelled() or sys.is_finalizing():
            return
        proxy_status = _probe_proxy_8088()

        if self.is_cancelled() or sys.is_finalizing():
            return
        account_keys = _load_env_keys_safe()

        if self.is_cancelled() or sys.is_finalizing():
            return
        processes = _active_agent_processes()

        if EVENTS_LOG.exists():
            try:
                raw_lines = EVENTS_LOG.read_text(encoding="utf-8", errors="ignore").splitlines()[-15:]
                clean_lines = [sanitize_sensitive_text(ln) for ln in raw_lines]
                events_text = "\n".join(clean_lines) if clean_lines else "Sin eventos recientes."
            except Exception:
                events_text = "No se pudo leer harness_events.jsonl"
        else:
            events_text = "Archivo .session/harness_events.jsonl aún no generado."

        if not self.is_cancelled() and not sys.is_finalizing():
            self.snapshot_ready.emit({
                "harness_mode": hm_data,
                "harness_error": hm_err,
                "proxy_status": proxy_status,
                "account_keys": account_keys,
                "processes": processes,
                "events_text": events_text,
            })


class TabOpencodeDashboard(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.live_enabled = True
        self.worker: Optional[OpencodeDashboardWorker] = None
        self.init_ui()
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.refresh_dashboard)
        self.poll_timer.start(5000)
        self.refresh_dashboard()

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(14)

        top = QHBoxLayout()
        title = QLabel("⚡ OpenCode Multi-Cuenta & Monitor de Motor / Enjambre en Tiempo Real")
        title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        top.addWidget(title)
        top.addStretch()

        self.btn_toggle_live = QPushButton("⏸ Pausar Tiempo Real (5s)")
        self.btn_toggle_live.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_live.clicked.connect(self._toggle_live)
        top.addWidget(self.btn_toggle_live)

        btn_ref = QPushButton("↻ Actualizar")
        btn_ref.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ref.clicked.connect(self.refresh_dashboard)
        top.addWidget(btn_ref)
        lay.addLayout(top)

        # KPI Cards
        grid = QGridLayout()
        grid.setSpacing(10)
        self.kpi_engine = self._card("Motor Primario Activo", "—")
        self.kpi_mode = self._card("Modo / Bolsa Go", "—")
        self.kpi_proxy = self._card("Proxy NIM :8088", "—")
        self.kpi_swarm = self._card("Agentes / Enjambre Vivos", "0")
        for i, c in enumerate([self.kpi_engine, self.kpi_mode, self.kpi_proxy, self.kpi_swarm]):
            grid.addWidget(c["frame"], 0, i)
        lay.addLayout(grid)

        # Tabla cuentas OpenCode
        lbl1 = QLabel("1. Cuentas y Credenciales OpenCode Detectadas (Zero-Leak)")
        lbl1.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl1.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        lay.addWidget(lbl1)

        self.tbl_accounts = QTableWidget(0, 3)
        self.tbl_accounts.setHorizontalHeaderLabels(["Clave SSOT (.env)", "Canal / Perfil", "Estado"])
        self.tbl_accounts.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_accounts.verticalHeader().setVisible(False)
        self.tbl_accounts.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_accounts.setMinimumHeight(150)
        lay.addWidget(self.tbl_accounts)

        # Tabla procesos en tiempo real
        lbl2 = QLabel("2. Procesos de Motores y Enjambre en Ejecución (Tiempo Real)")
        lbl2.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl2.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        lay.addWidget(lbl2)

        self.tbl_procs = QTableWidget(0, 5)
        self.tbl_procs.setHorizontalHeaderLabels(["PID", "CPU %", "RAM %", "Tiempo", "Proceso / Comando"])
        self.tbl_procs.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_procs.verticalHeader().setVisible(False)
        self.tbl_procs.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_procs.setMinimumHeight(150)
        lay.addWidget(self.tbl_procs)

        # Últimos eventos del harness
        lbl3 = QLabel("3. Telemetría Reciente (.session/harness_events.jsonl)")
        lbl3.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl3.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        lay.addWidget(lbl3)

        self.txt_events = QPlainTextEdit()
        self.txt_events.setReadOnly(True)
        self.txt_events.setMaximumHeight(130)
        lay.addWidget(self.txt_events)

    def _card(self, label: str, val: str) -> Dict[str, Any]:
        f = QFrame()
        f.setStyleSheet(f"background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 10px;")
        v = QVBoxLayout(f)
        l1 = QLabel(label)
        l1.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px; border: none;")
        l2 = QLabel(val)
        l2.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        l2.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN}; border: none;")
        l2.setWordWrap(True)
        v.addWidget(l1)
        v.addWidget(l2)
        return {"frame": f, "value": l2}

    def _toggle_live(self):
        self.live_enabled = not self.live_enabled
        if self.live_enabled:
            self.poll_timer.start(5000)
            self.btn_toggle_live.setText("⏸ Pausar Tiempo Real (5s)")
        else:
            self.poll_timer.stop()
            self.btn_toggle_live.setText("▶ Reanudar Tiempo Real")

    def refresh_dashboard(self):
        if is_worker_running(self.worker):
            return
        self.worker = OpencodeDashboardWorker(parent=self)
        self.worker.snapshot_ready.connect(self._apply_snapshot)
        self.worker.start()

    def _apply_snapshot(self, snap: Dict[str, Any]):
        hm = snap.get("harness_mode") or {}
        hm_err = snap.get("harness_error") or ""
        if hm_err:
            self.kpi_engine["value"].setText(f"Error: {hm_err}")
        elif hm:
            self.kpi_engine["value"].setText(str(hm.get("default_model", "—")))
            pool = hm.get("subscription_pool", {})
            acct = _mask_account(pool.get("account", "—"))
            win = pool.get("shared_windows_usd", {})
            self.kpi_mode["value"].setText(
                f"Modo {hm.get('mode')} ({hm.get('mode_name')})\n{acct} | 5h:${win.get('5h',12)} Mes:${win.get('mensual',60)}"
            )

        self.kpi_proxy["value"].setText(str(snap.get("proxy_status", "—")))

        keys = snap.get("account_keys") or []
        self.tbl_accounts.setRowCount(len(keys))
        for r, k in enumerate(keys):
            canal = "OpenCode Go" if "GO" in k else ("OpenCode Zen" if "ZEN" in k else "OpenCode API/Dashboard")
            self.tbl_accounts.setItem(r, 0, QTableWidgetItem(k))
            self.tbl_accounts.setItem(r, 1, QTableWidgetItem(canal))
            st = QTableWidgetItem("🟢 ACTIVA EN SSOT")
            st.setForeground(QColor(COLOR_SUCCESS))
            self.tbl_accounts.setItem(r, 2, st)

        procs = snap.get("processes") or []
        self.kpi_swarm["value"].setText(str(len(procs)))
        self.tbl_procs.setRowCount(len(procs))
        for r, p in enumerate(procs):
            self.tbl_procs.setItem(r, 0, QTableWidgetItem(p["pid"]))
            self.tbl_procs.setItem(r, 1, QTableWidgetItem(p["cpu"]))
            self.tbl_procs.setItem(r, 2, QTableWidgetItem(p["mem"]))
            self.tbl_procs.setItem(r, 3, QTableWidgetItem(p["etime"]))
            self.tbl_procs.setItem(r, 4, QTableWidgetItem(p["cmd"]))

        self.txt_events.setPlainText(str(snap.get("events_text", "")))

    def shutdown(self):
        if hasattr(self, "poll_timer"):
            self.poll_timer.stop()
        stop_worker(self.worker, timeout_ms=1500)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        if hasattr(self, "poll_timer"):
            self.poll_timer.stop()
        stop_worker(self.worker, timeout_ms=timeout_ms)
        return not is_worker_running(self.worker)
