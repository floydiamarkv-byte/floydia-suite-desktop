#!/usr/bin/env python3
"""Pestaña GUI de mini-apps: montador de discos, duplicados y apagado programado.

La lógica vive en modules/miniapps/core.py (CLI, sin PyQt). Esta pestaña solo
presenta el resultado y ejecuta el backend en un QThread para no congelar la UI.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:  # pragma: no cover - import dual (paquete o ejecución directa)
    from modules.miniapps import core
except ImportError:  # pragma: no cover
    from . import core


class _Worker(QThread):
    """Ejecuta una función del backend fuera del hilo de UI."""

    ok = pyqtSignal(object)
    fail = pyqtSignal(str)

    def __init__(self, fn: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):  # noqa: D401
        try:
            self.ok.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.fail.emit(str(exc))


class TabMiniApps(QWidget):
    """Contenedor con las tres mini-apps."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workers: List[_Worker] = []
        self._current_report: Optional[Dict[str, Any]] = None
        self.init_ui()

    # ── UI ────────────────────────────────────────────────────────────────────
    def init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        header = QLabel("Mini-Apps de Escritorio")
        header.setStyleSheet("font-size: 17px; font-weight: 700; color: #F5F8F7;")
        root.addWidget(header)

        self.chk_dry_run = QCheckBox("Modo simulación (dry-run) — recomendado")
        self.chk_dry_run.setChecked(True)
        root.addWidget(self.chk_dry_run)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_mount_tab(), "Montador de unidades")
        self.tabs.addTab(self._build_dup_tab(), "Duplicados")
        self.tabs.addTab(self._build_schedule_tab(), "Apagado programado")
        root.addWidget(self.tabs)

        self.lbl_status = QLabel("Listo.")
        self.lbl_status.setStyleSheet("color: #94A3B8;")
        root.addWidget(self.lbl_status)

    def _build_mount_tab(self) -> QWidget:
        widget = QWidget()
        lay = QVBoxLayout(widget)

        bar = QHBoxLayout()
        self.btn_refresh_devices = QPushButton("Refrescar dispositivos")
        self.btn_refresh_devices.clicked.connect(self.refresh_devices)
        bar.addWidget(self.btn_refresh_devices)
        bar.addStretch()
        lay.addLayout(bar)

        self.tbl_devices = QTableWidget(0, 6)
        self.tbl_devices.setHorizontalHeaderLabels(
            ["Dispositivo", "Etiqueta", "FS", "Tamaño", "Montaje", "Extraíble"]
        )
        self.tbl_devices.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.tbl_devices.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.tbl_devices.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.tbl_devices)

        actions = QHBoxLayout()
        self.btn_mount = QPushButton("Montar")
        self.btn_mount.clicked.connect(lambda: self._device_action("mount"))
        self.btn_unmount = QPushButton("Desmontar")
        self.btn_unmount.clicked.connect(lambda: self._device_action("unmount"))
        self.btn_poweroff_disk = QPushButton("Apagar unidad")
        self.btn_poweroff_disk.clicked.connect(lambda: self._device_action("poweroff"))
        for btn in (self.btn_mount, self.btn_unmount, self.btn_poweroff_disk):
            actions.addWidget(btn)
        actions.addStretch()
        lay.addLayout(actions)
        return widget

    def _build_dup_tab(self) -> QWidget:
        widget = QWidget()
        lay = QVBoxLayout(widget)

        box = QGroupBox("Carpeta a analizar")
        box_lay = QHBoxLayout(box)
        self.edit_dup_root = QLineEdit(os.path.expanduser("~"))
        btn_browse = QPushButton("Elegir…")
        btn_browse.clicked.connect(self._browse_dup_root)
        self.spin_min_mb = QSpinBox()
        self.spin_min_mb.setRange(0, 1024 * 1024)
        self.spin_min_mb.setValue(1)
        self.spin_min_mb.setSuffix(" MB mín.")
        box_lay.addWidget(self.edit_dup_root, 1)
        box_lay.addWidget(btn_browse)
        box_lay.addWidget(self.spin_min_mb)
        lay.addWidget(box)

        bar = QHBoxLayout()
        self.btn_scan_dups = QPushButton("Escanear duplicados")
        self.btn_scan_dups.clicked.connect(self.scan_duplicates)
        self.btn_trash_dups = QPushButton("Mover duplicados a papelera")
        self.btn_trash_dups.setEnabled(False)
        self.btn_trash_dups.clicked.connect(self.trash_duplicates)
        bar.addWidget(self.btn_scan_dups)
        bar.addWidget(self.btn_trash_dups)
        bar.addStretch()
        lay.addLayout(bar)

        self.txt_dup_report = QTextEdit()
        self.txt_dup_report.setReadOnly(True)
        self.txt_dup_report.setPlaceholderText(
            "El informe aparecerá aquí. El escaneo nunca modifica archivos."
        )
        lay.addWidget(self.txt_dup_report, 1)
        return widget

    def _build_schedule_tab(self) -> QWidget:
        widget = QWidget()
        lay = QVBoxLayout(widget)

        box = QGroupBox("Programar acción de energía")
        box_lay = QHBoxLayout(box)
        self.combo_action = QComboBox()
        self.combo_action.addItem("Apagar", "poweroff")
        self.combo_action.addItem("Reiniciar", "reboot")
        self.combo_action.addItem("Suspender", "suspend")
        self.spin_minutes = QSpinBox()
        self.spin_minutes.setRange(1, 1440)
        self.spin_minutes.setValue(30)
        self.spin_minutes.setSuffix(" min")
        box_lay.addWidget(QLabel("Acción:"))
        box_lay.addWidget(self.combo_action)
        box_lay.addWidget(QLabel("En:"))
        box_lay.addWidget(self.spin_minutes)
        box_lay.addStretch()
        lay.addWidget(box)

        actions = QHBoxLayout()
        self.btn_schedule = QPushButton("Programar")
        self.btn_schedule.clicked.connect(self.schedule_power)
        self.btn_cancel_schedule = QPushButton("Cancelar programación")
        self.btn_cancel_schedule.clicked.connect(self.cancel_schedule)
        actions.addWidget(self.btn_schedule)
        actions.addWidget(self.btn_cancel_schedule)
        actions.addStretch()
        lay.addLayout(actions)

        warn = QLabel(
            "El apagado y la suspensión requieren autorización del sistema "
            "(pkexec/polkit). En dry-run solo se muestra el comando."
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #F59E0B;")
        lay.addWidget(warn)
        lay.addStretch()
        return widget

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _set_status(self, text: str):
        self.lbl_status.setText(text)

    def _run_async(self, fn: Callable[[], Any], on_ok: Callable[[Any], None]):
        worker = _Worker(fn, self)
        self._workers.append(worker)
        worker.ok.connect(on_ok)
        worker.fail.connect(self._on_worker_error)
        worker.finished.connect(lambda: self._reap(worker))
        worker.start()

    def _reap(self, worker: _Worker):
        if worker in self._workers:
            self._workers.remove(worker)
        worker.deleteLater()

    def _on_worker_error(self, message: str):
        self._set_status(f"Error: {message}")
        QMessageBox.warning(self, "Mini-apps", message)

    def _guard(self, fn: Callable[[], Any], label: str):
        def wrapped():
            try:
                return fn()
            except core.MiniAppError as exc:
                raise core.MiniAppError(f"{label}: {exc}") from exc
        return wrapped

    # ── Montador ──────────────────────────────────────────────────────────────
    def refresh_devices(self):
        self._set_status("Consultando dispositivos…")

        def work():
            return core.list_devices()

        self._run_async(self._guard(work, "Dispositivos"), self._render_devices)

    def _render_devices(self, devices: List[Dict[str, Any]]):
        self.tbl_devices.setRowCount(0)
        for device in devices:
            row = self.tbl_devices.rowCount()
            self.tbl_devices.insertRow(row)
            values = [
                device.get("path", ""),
                device.get("label", ""),
                device.get("fstype", ""),
                device.get("size_human", ""),
                device.get("mountpoint", "") or "—",
                "sí" if device.get("removable") else "no",
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, device.get("path", ""))
                self.tbl_devices.setItem(row, col, item)
        self._set_status(f"{len(devices)} dispositivo(s) detectado(s).")

    def _selected_device(self) -> Optional[str]:
        row = self.tbl_devices.currentRow()
        if row < 0:
            return None
        item = self.tbl_devices.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _device_action(self, action: str):
        device = self._selected_device()
        if not device:
            QMessageBox.information(self, "Mini-apps", "Selecciona un dispositivo primero.")
            return
        if action == "poweroff" and not self.chk_dry_run.isChecked():
            if QMessageBox.question(
                self, "Apagar unidad",
                f"¿Apagar la unidad {device}? Los datos en caché deben estar sincronizados.",
            ) != QMessageBox.StandardButton.Yes:
                return
        apply = not self.chk_dry_run.isChecked()
        fn = {
            "mount": core.mount_device,
            "unmount": core.unmount_device,
            "poweroff": core.power_off_device,
        }[action]

        def work():
            return fn(device, apply=apply)

        def done(result):
            self._set_status(self._format_result(result))
            self.refresh_devices()

        self._run_async(self._guard(work, action.capitalize()), done)

    # ── Duplicados ────────────────────────────────────────────────────────────
    def _browse_dup_root(self):
        path = QFileDialog.getExistingDirectory(
            self, "Seleccionar carpeta", self.edit_dup_root.text()
        )
        if path:
            self.edit_dup_root.setText(path)

    def scan_duplicates(self):
        root = self.edit_dup_root.text().strip() or os.path.expanduser("~")
        min_mb = self.spin_min_mb.value()
        self.btn_trash_dups.setEnabled(False)
        self._set_status("Escaneando duplicados…")

        def work():
            return core.scan_duplicates(root, min_size_mb=min_mb)

        self._run_async(self._guard(work, "Duplicados"), self._render_duplicates)

    def _render_duplicates(self, report: Dict[str, Any]):
        self._current_report = report
        lines = [
            f"Carpeta: {report['root']}",
            f"Motor: {report['engine']} | Tamaño mínimo: {report['min_size_mb']} MB",
            f"Grupos: {len(report['groups'])} | "
            f"Archivos duplicados: {report['duplicate_files']} | "
            f"Espacio recuperable: {report['wasted_human']}",
            "",
        ]
        for group in report["groups"]:
            lines.append(f"[{core._human_size(group['size'])}] {len(group['files'])} copias")
            for path in group["files"]:
                lines.append(f"  {path}")
            lines.append("")
        self.txt_dup_report.setPlainText("\n".join(lines).strip())
        has_groups = bool(report["groups"])
        self.btn_trash_dups.setEnabled(has_groups)
        self._set_status(
            f"Escaneo completado: {len(report['groups'])} grupo(s)."
            if has_groups else "No se encontraron duplicados."
        )

    def trash_duplicates(self):
        if not self._current_report:
            return
        if self.chk_dry_run.isChecked():
            self._set_status("Dry-run activo: no se moverá ningún archivo.")
            return
        if QMessageBox.question(
            self, "Mover a papelera",
            "Se moverán los duplicados a la papelera del sistema (recuperables). "
            "Se conserva la primera copia de cada grupo. ¿Continuar?",
        ) != QMessageBox.StandardButton.Yes:
            return

        report = self._current_report

        def work():
            return core.trash_duplicates(report, keep="first", apply=True)

        def done(result):
            moved = len(result.get("files", []))
            failures = len(result.get("failures", []))
            self._set_status(
                f"Movidos a papelera: {moved} archivo(s); fallos: {failures}."
            )
            self.scan_duplicates()

        self._run_async(self._guard(work, "Papelera"), done)

    # ── Programación ──────────────────────────────────────────────────────────
    def schedule_power(self):
        action = self.combo_action.currentData()
        minutes = self.spin_minutes.value()
        apply = not self.chk_dry_run.isChecked()
        if not apply:
            self._set_status("Dry-run activo: mostrando comando sin ejecutar.")

        def work():
            return core.schedule_power(action, minutes, apply=apply)

        self._run_async(self._guard(work, "Programación"), lambda r: self._set_status(self._format_result(r)))

    def cancel_schedule(self):
        action = self.combo_action.currentData()
        apply = not self.chk_dry_run.isChecked()

        def work():
            return core.cancel_scheduled_power(action, apply=apply)

        self._run_async(self._guard(work, "Cancelar"), lambda r: self._set_status(self._format_result(r)))

    # ── Formato / ciclo de vida ───────────────────────────────────────────────
    @staticmethod
    def _format_result(result: Dict[str, Any]) -> str:
        cmd = " ".join(str(part) for part in result.get("cmd", []))
        if result.get("simulated"):
            return f"Dry-run: {cmd}"
        if result.get("applied"):
            return f"Ejecutado: {cmd}"
        return cmd or "Sin cambios."

    def save_state(self) -> Dict[str, Any]:
        return {"dry_run": self.chk_dry_run.isChecked()}

    def restore_state(self, state: Dict[str, Any]) -> None:
        if isinstance(state, dict) and "dry_run" in state:
            self.chk_dry_run.setChecked(bool(state["dry_run"]))

    def shutdown(self) -> None:
        for worker in list(self._workers):
            worker.wait(1500)

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        deadline = timeout_ms
        for worker in list(self._workers):
            if not worker.wait(max(1, deadline)):
                return False
        return True
