#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Revisión de Tools, Accesos Clientes y Correos/Dominios
Consume SCRIPTS/audit_client_access.py --json de forma asíncrona (R0, Zero-Leak).
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
)

from theme import (
    COLOR_BG_CARD, COLOR_BORDER, COLOR_DANGER, COLOR_PRIMARY_CYAN,
    COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker
)

from modules._paths import find_workspace_root
from modules.state_store import sanitize_sensitive_text

WORKSPACE_ROOT = Path(find_workspace_root())
AUDIT_SCRIPT = WORKSPACE_ROOT / "SCRIPTS" / "audit_client_access.py"


class ClientAccessWorker(CancellableThread):
    finished_audit = pyqtSignal(dict)
    error_occurred = pyqtSignal(str)

    def __init__(self, fast: bool = False, parent=None):
        super().__init__(parent)
        self.fast = fast

    def run(self):
        if self.is_cancelled() or sys.is_finalizing():
            return
        if not AUDIT_SCRIPT.exists():
            self.error_occurred.emit(f"Script no encontrado: {AUDIT_SCRIPT}")
            return
        cmd = [sys.executable, str(AUDIT_SCRIPT), "--json"]
        if self.fast:
            cmd.append("--fast")
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
            if self.is_cancelled() or sys.is_finalizing():
                return
            if proc.returncode != 0:
                raw_err = (proc.stderr or proc.stdout or f"rc={proc.returncode}")[:300]
                self.error_occurred.emit(sanitize_sensitive_text(raw_err))
                return
            payload = json.loads(proc.stdout)
            self.finished_audit.emit(payload)
        except Exception as exc:
            if not self.is_cancelled() and not sys.is_finalizing():
                self.error_occurred.emit(sanitize_sensitive_text(str(exc)))


class TabClientAccess(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[ClientAccessWorker] = None
        self.last_data: Dict[str, Any] = {}
        self.init_ui()

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(14)

        # Header + controles
        top = QHBoxLayout()
        title = QLabel("⚡ Auditoría de Tools (MCPs), Accesos Clientes & Correos/Dominios")
        title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        top.addWidget(title)
        top.addStretch()

        self.chk_fast = QCheckBox("Modo Rápido (sin login FTP)")
        self.chk_fast.setChecked(True)
        self.chk_fast.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        top.addWidget(self.chk_fast)

        self.btn_run = QPushButton("↻ Auditar Ahora")
        self.btn_run.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run.clicked.connect(self.start_audit)
        top.addWidget(self.btn_run)
        lay.addLayout(top)

        # KPIs
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)
        self.lbl_kpi_mcps = self._make_kpi_card("MCPs Activos", "—")
        self.lbl_kpi_clients = self._make_kpi_card("Clientes Auditados", "—")
        self.lbl_kpi_mx = self._make_kpi_card("Dominios MX OK", "—")
        self.lbl_kpi_fwds = self._make_kpi_card("Correos / Reenvíos", "—")
        for i, card in enumerate([self.lbl_kpi_mcps, self.lbl_kpi_clients, self.lbl_kpi_mx, self.lbl_kpi_fwds]):
            kpi_grid.addWidget(card["frame"], 0, i)
        lay.addLayout(kpi_grid)

        self.lbl_status = QLabel("Pulsa 'Auditar Ahora' para ejecutar sondas R0 en tiempo real (Zero-Leak).")
        self.lbl_status.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        lay.addWidget(self.lbl_status)

        # Tabla 1: Clientes
        lay.addWidget(self._section_label("1. Conexiones de Clientes (Novamira / FTP / SFTP / cPanel / Bluehost)"))
        self.tbl_clients = self._make_table(["Cliente", "Dominio", "Novamira", "FTP", "SFTP", "cPanel", "Emails / Reenvíos"])
        lay.addWidget(self.tbl_clients)

        # Tabla 2: MCPs
        lay.addWidget(self._section_label("2. Servidores MCP Configurados"))
        self.tbl_mcps = self._make_table(["Servidor MCP", "Estado", "Tipo", "Detalle"])
        lay.addWidget(self.tbl_mcps)

        # Tabla 3: Dominios MX y Reenvíos
        lay.addWidget(self._section_label("3. Dominios Activos (MX), Correos SSOT y Reenvíos cPanel"))
        self.tbl_mail = self._make_table(["Tipo", "Dominio / Origen", "Estado / Destino", "Detalle"])
        lay.addWidget(self.tbl_mail)

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; margin-top: 6px;")
        return lbl

    def _make_kpi_card(self, title: str, value: str) -> Dict[str, Any]:
        frame = QFrame()
        frame.setStyleSheet(f"background-color: {COLOR_BG_CARD}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 10px;")
        v = QVBoxLayout(frame)
        t = QLabel(title)
        t.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px; border: none;")
        val = QLabel(value)
        val.setFont(QFont("Inter", 15, QFont.Weight.Bold))
        val.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN}; border: none;")
        v.addWidget(t)
        v.addWidget(val)
        return {"frame": frame, "value": val}

    def _make_table(self, headers):
        tbl = QTableWidget(0, len(headers))
        tbl.setHorizontalHeaderLabels(headers)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setMinimumHeight(170)
        return tbl

    def _status_item(self, status: str) -> QTableWidgetItem:
        it = QTableWidgetItem(status)
        st_up = status.upper()
        if st_up in ("OK", "OK_AUTH_REQUIRED", "CONFIGURED"):
            it.setForeground(QColor(COLOR_SUCCESS))
        elif st_up in ("NO_CONFIG", "N/A", "DISABLED", "PARTIAL"):
            it.setForeground(QColor(COLOR_WARNING))
        else:
            it.setForeground(QColor(COLOR_DANGER))
        return it

    def start_audit(self):
        if is_worker_running(self.worker):
            return
        self.btn_run.setEnabled(False)
        self.lbl_status.setText("⏳ Ejecutando auditoría R0 de MCPs, clientes, cPanel y MX...")
        self.worker = ClientAccessWorker(fast=self.chk_fast.isChecked(), parent=self)
        self.worker.finished_audit.connect(self._on_audit_done)
        self.worker.error_occurred.connect(self._on_audit_error)
        self.worker.start()

    def _on_audit_done(self, data: Dict[str, Any]):
        self.btn_run.setEnabled(True)
        self.last_data = data
        mcps = data.get("mcps", [])
        clients = data.get("clients", [])
        mail = data.get("mail_domains", {})

        mcp_ok = sum(1 for m in mcps if m.get("status", "").startswith("OK"))
        mx_list = mail.get("domains_mx", [])
        mx_ok = sum(1 for d in mx_list if d.get("mx_active"))
        total_emails = len(mail.get("env_emails", [])) + sum(len(c.get("emails", [])) for c in clients)
        total_fwds = sum(len(c.get("forwarders", [])) for c in clients)

        self.lbl_kpi_mcps["value"].setText(f"{mcp_ok}/{len(mcps)}")
        self.lbl_kpi_clients["value"].setText(str(len(clients)))
        self.lbl_kpi_mx["value"].setText(f"{mx_ok}/{len(mx_list)}")
        self.lbl_kpi_fwds["value"].setText(f"{total_emails} / {total_fwds}")
        self.lbl_status.setText(f"✅ Auditoría completada ({data.get('timestamp', '')[:19]} UTC · modo {data.get('mode')})")

        # Poblar clientes
        self.tbl_clients.setRowCount(len(clients))
        for r, c in enumerate(clients):
            self.tbl_clients.setItem(r, 0, QTableWidgetItem(c.get("client", "")))
            self.tbl_clients.setItem(r, 1, QTableWidgetItem(c.get("domain", "")))
            self.tbl_clients.setItem(r, 2, self._status_item(c.get("novamira", {}).get("status", "")))
            self.tbl_clients.setItem(r, 3, self._status_item(c.get("ftp", {}).get("status", "")))
            self.tbl_clients.setItem(r, 4, self._status_item(c.get("sftp", {}).get("status", "")))
            self.tbl_clients.setItem(r, 5, self._status_item(c.get("cpanel", {}).get("status", "")))
            self.tbl_clients.setItem(r, 6, QTableWidgetItem(f"{len(c.get('emails', []))} emails · {len(c.get('forwarders', []))} reenvíos"))

        # Poblar MCPs
        self.tbl_mcps.setRowCount(len(mcps))
        for r, m in enumerate(mcps):
            self.tbl_mcps.setItem(r, 0, QTableWidgetItem(m.get("name", "")))
            self.tbl_mcps.setItem(r, 1, self._status_item(m.get("status", "")))
            self.tbl_mcps.setItem(r, 2, QTableWidgetItem(m.get("type", "")))
            self.tbl_mcps.setItem(r, 3, QTableWidgetItem(sanitize_sensitive_text(str(m.get("detail", "")))))

        # Poblar Dominios MX + Correos + Reenvíos
        rows = []
        for d in mx_list:
            rows.append(("MX", d["domain"], "OK" if d["mx_active"] else "FAIL", ", ".join(d.get("mx", [])) or "Sin MX"))
        for e in mail.get("env_emails", []):
            rows.append(("SSOT Email", e["source"], "OK", e["email"]))
        for c in clients:
            for f in c.get("forwarders", []):
                rows.append((f"Reenvío ({c['client']})", f.get("from", ""), "OK", f"→ {f.get('to', '')}"))
        self.tbl_mail.setRowCount(len(rows))
        for r, (kind, src, st, det) in enumerate(rows):
            self.tbl_mail.setItem(r, 0, QTableWidgetItem(kind))
            self.tbl_mail.setItem(r, 1, QTableWidgetItem(src))
            self.tbl_mail.setItem(r, 2, self._status_item(st))
            self.tbl_mail.setItem(r, 3, QTableWidgetItem(sanitize_sensitive_text(str(det))))

    def _on_audit_error(self, msg: str):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText(f"❌ Error en auditoría: {sanitize_sensitive_text(msg)}")

    def shutdown(self):
        stop_worker(self.worker, timeout_ms=1500)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        stop_worker(self.worker, timeout_ms=timeout_ms)
        return not is_worker_running(self.worker)
