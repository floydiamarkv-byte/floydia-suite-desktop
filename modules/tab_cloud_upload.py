#!/usr/bin/env python3
"""Pestaña Cloud Upload — cliente nativo del motor headless local vía socket Unix.

No contiene rutas personales, correos ni credenciales: la lista de cuentas,
etiquetas y destinos se obtiene en tiempo de ejecución desde el motor local.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from modules._paths import scripts_dir
from theme import (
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
)

WINDOW_PRESETS: List[tuple[str, Optional[tuple[str, str]]]] = [
    ("03:00 – 09:00 (defecto)", ("03:00", "09:00")),
    ("01:00 – 09:00", ("01:00", "09:00")),
    ("02:00 – 08:00", ("02:00", "08:00")),
    ("01:00 – 07:00", ("01:00", "07:00")),
    ("00:00 – 06:00", ("00:00", "06:00")),
    ("00:00 – 23:59 (24 h)", ("00:00", "23:59")),
    ("Solo manual", None),
]

PHASE_STYLE: Dict[str, tuple[str, str]] = {
    "uploading": ("SUBIENDO", COLOR_PRIMARY_CYAN),
    "waiting": ("EN ESPERA", COLOR_SECONDARY_BLUE),
    "idle": ("INACTIVO", COLOR_TEXT_MUTED),
    "paused": ("PAUSADO", COLOR_WARNING),
    "error": ("ERROR", COLOR_DANGER),
    "auth": ("REAUTORIZAR", COLOR_DANGER),
    "starting": ("INICIANDO", COLOR_TEXT_MUTED),
    "offline": ("MOTOR DETENIDO", COLOR_WARNING),
}

JOB_STATUS_LABELS: Dict[str, tuple[str, str]] = {
    "uploading": ("SUBIENDO", COLOR_PRIMARY_CYAN),
    "queued": ("EN COLA", COLOR_SECONDARY_BLUE),
    "ok": ("COMPLETADO", COLOR_SUCCESS),
    "idle": ("INACTIVO", COLOR_TEXT_MUTED),
    "error": ("ERROR", COLOR_DANGER),
    "auth": ("REAUTORIZAR", COLOR_DANGER),
    "skipped": ("OMITIDO", COLOR_WARNING),
}


def resolve_cloud_home() -> Path:
    override = os.environ.get("FLOYDIA_CLOUD_HOME")
    if override:
        return Path(override)
    return Path.home() / ".local" / "state" / "floydia_cloud_upload"


def resolve_socket_path() -> Path:
    return resolve_cloud_home() / "engine.sock"


def resolve_state_file() -> Path:
    return resolve_cloud_home() / "engine_state.json"


def resolve_wrapper_script() -> Path:
    return Path(scripts_dir()) / "floydia_cloud_upload.sh"


def resolve_auth_script() -> Path:
    return Path(scripts_dir()) / "cloud_upload_auth.sh"


def resolve_logs_dir() -> Path:
    return Path(scripts_dir()) / "logs"


def human_bytes(n: Any) -> str:
    try:
        val = float(n or 0)
    except (TypeError, ValueError):
        return "0 B"
    if val <= 0:
        return "0 B"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{val:.1f} {units[idx]}" if idx > 0 else f"{int(val)} B"


def human_seconds(sec: Any) -> str:
    if sec is None:
        return "—"
    try:
        total = max(0, int(sec))
    except (TypeError, ValueError):
        return "—"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def send_engine_command(
    req: Dict[str, Any],
    timeout: float = 3.0,
    sock_path: Optional[Path] = None,
) -> Dict[str, Any]:
    path = sock_path or resolve_socket_path()
    if not path.exists():
        return {"ok": False, "error": "motor detenido", "offline": True}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(path))
            sock.sendall((json.dumps(req) + "\n").encode("utf-8"))
            chunks: List[bytes] = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return {"ok": False, "error": "respuesta vacía del motor"}
        return json.loads(raw)
    except FileNotFoundError:
        return {"ok": False, "error": "motor detenido", "offline": True}
    except (ConnectionRefusedError, TimeoutError, OSError) as exc:
        return {"ok": False, "error": str(exc), "offline": True}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"respuesta inválida: {exc}"}


def read_cached_state(state_file: Optional[Path] = None) -> Dict[str, Any]:
    path = state_file or resolve_state_file()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


class _TaskWorker(QThread):
    finished_result = pyqtSignal(dict)

    def __init__(self, fn: Callable[[], Dict[str, Any]], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._fn = fn
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self) -> None:
        if self._cancelled.is_set():
            return
        try:
            res = self._fn()
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if not self._cancelled.is_set():
            self.finished_result.emit(res if isinstance(res, dict) else {"ok": False, "error": str(res)})


class _AccountCard(QFrame):
    toggled = pyqtSignal(str, bool)

    def __init__(self, job_id: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.job_id = job_id
        self._updating = False
        self.setObjectName(f"CloudJobCard_{job_id}")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setStyleSheet(
            f"QFrame#CloudJobCard_{job_id} {{"
            f" background-color: {COLOR_BG_CARD};"
            f" border: 1px solid {COLOR_BORDER};"
            f" border-radius: 8px; }}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.chk_enabled = QCheckBox(job_id.upper())
        self.chk_enabled.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        self.chk_enabled.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; background: transparent;")
        self.chk_enabled.toggled.connect(self._on_toggle)
        top.addWidget(self.chk_enabled, 1)

        self.lbl_badge = QLabel("INACTIVO")
        self.lbl_badge.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        self.lbl_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_badge.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; border: 1px solid {COLOR_BORDER};"
            f" border-radius: 4px; padding: 2px 8px; background: transparent;"
        )
        top.addWidget(self.lbl_badge)
        lay.addLayout(top)

        self.lbl_dest = QLabel("Destino: —")
        self.lbl_dest.setWordWrap(True)
        self.lbl_dest.setFont(QFont("JetBrains Mono", 8))
        self.lbl_dest.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN}; background: transparent; border: none;")
        lay.addWidget(self.lbl_dest)

        self.lbl_source = QLabel("Origen: —")
        self.lbl_source.setWordWrap(True)
        self.lbl_source.setFont(QFont("Inter", 8))
        self.lbl_source.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; background: transparent; border: none;")
        lay.addWidget(self.lbl_source)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.setStyleSheet(
            f"QProgressBar {{ background: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {COLOR_PRIMARY_CYAN}; border-radius: 3px; }}"
        )
        lay.addWidget(self.bar)

        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        self.lbl_progress = QLabel("0 B / 0 B")
        self.lbl_progress.setFont(QFont("JetBrains Mono", 8))
        self.lbl_progress.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; background: transparent; border: none;")
        metrics.addWidget(self.lbl_progress, 1)

        self.lbl_speed = QLabel("0 B/s · ETA —")
        self.lbl_speed.setFont(QFont("JetBrains Mono", 8))
        self.lbl_speed.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; background: transparent; border: none;")
        metrics.addWidget(self.lbl_speed)
        lay.addLayout(metrics)

        self.lbl_quota = QLabel("Espacio libre: — · Pendiente: —")
        self.lbl_quota.setWordWrap(True)
        self.lbl_quota.setFont(QFont("Inter", 8))
        self.lbl_quota.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; background: transparent; border: none;")
        lay.addWidget(self.lbl_quota)

    def _on_toggle(self, checked: bool) -> None:
        if not self._updating:
            self.toggled.emit(self.job_id, checked)

    def update_state(self, data: Dict[str, Any]) -> None:
        self._updating = True
        try:
            label = str(data.get("label") or self.job_id.upper())
            self.chk_enabled.setText(label)
            self.chk_enabled.setChecked(bool(data.get("enabled", True)))
        finally:
            self._updating = False

        status = str(data.get("status") or "idle")
        text, color = JOB_STATUS_LABELS.get(status, (status.upper(), COLOR_TEXT_MUTED))
        self.lbl_badge.setText(text)
        self.lbl_badge.setStyleSheet(
            f"color: {color}; border: 1px solid {color};"
            f" border-radius: 4px; padding: 2px 8px; background: transparent;"
        )

        self.lbl_dest.setText(f"Destino: {data.get('dest') or '—'}")
        src = data.get("source") or "origen no montado"
        self.lbl_source.setText(f"Origen: {src}")

        done = int(data.get("done") or 0)
        total = int(data.get("total") or 0)
        pct = int(min(1000, (done * 1000) / total)) if total > 0 else 0
        self.bar.setValue(pct)
        self.lbl_progress.setText(f"{human_bytes(done)} / {human_bytes(total)}")

        speed = float(data.get("speed") or 0.0)
        eta = data.get("eta")
        self.lbl_speed.setText(f"{human_bytes(speed)}/s · ETA {human_seconds(eta)}")

        free = data.get("free")
        need = data.get("need")
        detail = str(data.get("detail") or "").strip()
        quota_parts = []
        if free is not None:
            quota_parts.append(f"Libre: {human_bytes(free)}")
        if need is not None:
            quota_parts.append(f"Origen: {human_bytes(need)}")
        if detail:
            quota_parts.append(detail)
        self.lbl_quota.setText(" · ".join(quota_parts) if quota_parts else "Sin sonda de cuota reciente")


class TabCloudUpload(QWidget):
    """Panel integrado de FloydIA Cloud Upload (cliente del motor headless)."""

    def __init__(self, parent: Optional[QWidget] = None, auto_poll: bool = True):
        super().__init__(parent)
        self._workers: List[_TaskWorker] = []
        self._cards: Dict[str, _AccountCard] = {}
        self._last_state: Dict[str, Any] = {}
        self._syncing_combo = False
        self._closing = False

        self._build_ui()

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(2000)
        self.poll_timer.timeout.connect(self.refresh_status)
        if auto_poll:
            self.poll_timer.start()
            QTimer.singleShot(150, self.refresh_status)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # ── Cabecera ──────────────────────────────────────────────────────────
        hdr = QFrame()
        hdr.setObjectName("CloudHeader")
        hdr.setStyleSheet(
            f"QFrame#CloudHeader {{ background-color: {COLOR_BG_CARD};"
            f" border: 1px solid {COLOR_BORDER}; border-radius: 8px; }}"
        )
        hdr_lay = QHBoxLayout(hdr)
        hdr_lay.setContentsMargins(14, 12, 14, 12)
        hdr_lay.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_title = QLabel("FloydIA Cloud Upload")
        lbl_title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        lbl_title.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; background: transparent; border: none;")
        title_col.addWidget(lbl_title)

        self.lbl_subtitle = QLabel("Subida automática desatendida vía motor headless local (socket Unix)")
        self.lbl_subtitle.setWordWrap(True)
        self.lbl_subtitle.setFont(QFont("Inter", 8))
        self.lbl_subtitle.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; background: transparent; border: none;")
        title_col.addWidget(self.lbl_subtitle)
        hdr_lay.addLayout(title_col, 1)

        self.lbl_phase = QLabel("CONSULTANDO")
        self.lbl_phase.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        self.lbl_phase.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_phase.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; border: 1px solid {COLOR_BORDER};"
            f" border-radius: 5px; padding: 4px 10px; background: transparent;"
        )
        hdr_lay.addWidget(self.lbl_phase)

        self.btn_engine = QPushButton("Arrancar Motor")
        self.btn_engine.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_engine.clicked.connect(self._on_engine_action)
        hdr_lay.addWidget(self.btn_engine)

        root.addWidget(hdr)

        # ── Barra de controles (compacta, apta para 1366x768) ────────────────
        ctrl_frame = QFrame()
        ctrl_frame.setStyleSheet(
            f"QFrame {{ background-color: {COLOR_BG_CARD};"
            f" border: 1px solid {COLOR_BORDER}; border-radius: 8px; }}"
        )
        ctrl_grid = QGridLayout(ctrl_frame)
        ctrl_grid.setContentsMargins(12, 10, 12, 10)
        ctrl_grid.setSpacing(8)

        self.btn_start = QPushButton("▶ Iniciar ahora")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(lambda: self._send_cmd({"cmd": "start"}))
        ctrl_grid.addWidget(self.btn_start, 0, 0)

        self.btn_stop = QPushButton("■ Detener")
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.clicked.connect(lambda: self._send_cmd({"cmd": "stop"}))
        ctrl_grid.addWidget(self.btn_stop, 0, 1)

        self.btn_pause = QPushButton("⏸ Pausar")
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pause.clicked.connect(self._on_toggle_pause)
        ctrl_grid.addWidget(self.btn_pause, 0, 2)

        self.btn_probe = QPushButton("↻ Cuotas")
        self.btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_probe.clicked.connect(lambda: self._send_cmd({"cmd": "probe"}))
        ctrl_grid.addWidget(self.btn_probe, 0, 3)

        self.btn_auth = QPushButton("Reautorizar")
        self.btn_auth.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auth.clicked.connect(self._on_reauth_info)
        ctrl_grid.addWidget(self.btn_auth, 0, 4)

        lbl_win = QLabel("Ventana diaria:")
        lbl_win.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        lbl_win.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; background: transparent; border: none;")
        ctrl_grid.addWidget(lbl_win, 1, 0)

        self.combo_window = QComboBox()
        self.combo_window.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for text, _pair in WINDOW_PRESETS:
            self.combo_window.addItem(text)
        self.combo_window.currentIndexChanged.connect(self._on_window_changed)
        ctrl_grid.addWidget(self.combo_window, 1, 1, 1, 2)

        self.chk_auto = QCheckBox("Auto en ventana")
        self.chk_auto.setFont(QFont("Inter", 8))
        self.chk_auto.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; background: transparent;")
        self.chk_auto.toggled.connect(self._on_auto_toggled)
        ctrl_grid.addWidget(self.chk_auto, 1, 3)

        self.lbl_countdown = QLabel("Ventana: —")
        self.lbl_countdown.setFont(QFont("JetBrains Mono", 8))
        self.lbl_countdown.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN}; background: transparent; border: none;")
        ctrl_grid.addWidget(self.lbl_countdown, 1, 4)

        root.addWidget(ctrl_frame)

        # ── Progreso global ───────────────────────────────────────────────────
        tot_frame = QFrame()
        tot_frame.setStyleSheet(
            f"QFrame {{ background-color: {COLOR_BG_CARD};"
            f" border: 1px solid {COLOR_BORDER}; border-radius: 8px; }}"
        )
        tot_lay = QVBoxLayout(tot_frame)
        tot_lay.setContentsMargins(14, 10, 14, 10)
        tot_lay.setSpacing(5)

        tot_hdr = QHBoxLayout()
        lbl_tot = QLabel("Progreso global")
        lbl_tot.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        lbl_tot.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; background: transparent; border: none;")
        tot_hdr.addWidget(lbl_tot, 1)

        self.lbl_totals = QLabel("0 B / 0 B · 0 B/s · ETA —")
        self.lbl_totals.setFont(QFont("JetBrains Mono", 8))
        self.lbl_totals.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; background: transparent; border: none;")
        tot_hdr.addWidget(self.lbl_totals)
        tot_lay.addLayout(tot_hdr)

        self.bar_total = QProgressBar()
        self.bar_total.setRange(0, 1000)
        self.bar_total.setValue(0)
        self.bar_total.setTextVisible(False)
        self.bar_total.setFixedHeight(8)
        self.bar_total.setStyleSheet(
            f"QProgressBar {{ background: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {COLOR_PRIMARY_CYAN}; border-radius: 3px; }}"
        )
        tot_lay.addWidget(self.bar_total)
        root.addWidget(tot_frame)

        # ── Tarjetas dinámicas de cuentas ─────────────────────────────────────
        self.cards_container = QWidget()
        self.cards_layout = QGridLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(10)
        root.addWidget(self.cards_container)

        self.lbl_no_jobs = QLabel(
            "Esperando estado del motor headless… Pulsa «Arrancar Motor» si está detenido."
        )
        self.lbl_no_jobs.setWordWrap(True)
        self.lbl_no_jobs.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; padding: 10px;")
        root.addWidget(self.lbl_no_jobs)

        # ── Logs recientes ────────────────────────────────────────────────────
        log_hdr = QHBoxLayout()
        lbl_logs = QLabel("Registros recientes")
        lbl_logs.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        lbl_logs.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        log_hdr.addWidget(lbl_logs, 1)

        self.combo_log = QComboBox()
        self.combo_log.addItem("Motor headless", "floydia_cloud_upload_engine.log")
        self.combo_log.addItem("Núcleo unificado", "cloud_upload_unified.log")
        self.combo_log.addItem("rclone · ia6", "cloud_upload_ia6.log")
        self.combo_log.addItem("rclone · ia1", "cloud_upload_ia1.log")
        self.combo_log.currentIndexChanged.connect(self._refresh_log_view)
        log_hdr.addWidget(self.combo_log)

        btn_refresh_log = QPushButton("↻ Leer log")
        btn_refresh_log.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_refresh_log.clicked.connect(self._refresh_log_view)
        log_hdr.addWidget(btn_refresh_log)
        root.addLayout(log_hdr)

        self.txt_logs = QTextEdit()
        self.txt_logs.setReadOnly(True)
        self.txt_logs.setMinimumHeight(110)
        self.txt_logs.setMaximumHeight(180)
        self.txt_logs.setFont(QFont("JetBrains Mono", 8))
        self.txt_logs.setStyleSheet(
            f"QTextEdit {{ background-color: {COLOR_BG_DARK}; color: {COLOR_TEXT_MAIN};"
            f" border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 6px; }}"
        )
        root.addWidget(self.txt_logs)

        self.lbl_feedback = QLabel("")
        self.lbl_feedback.setWordWrap(True)
        self.lbl_feedback.setFont(QFont("Inter", 8))
        self.lbl_feedback.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        root.addWidget(self.lbl_feedback)
        root.addStretch()

    def _run_async(self, fn: Callable[[], Dict[str, Any]], cb: Callable[[Dict[str, Any]], None]) -> None:
        if self._closing:
            return
        worker = _TaskWorker(fn, self)
        self._workers.append(worker)

        def _done(res: Dict[str, Any]) -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            worker.deleteLater()
            if not self._closing:
                cb(res)

        worker.finished_result.connect(_done)
        worker.start()

    def refresh_status(self) -> None:
        def _fetch() -> Dict[str, Any]:
            res = send_engine_command({"cmd": "status"}, timeout=2.0)
            if not res.get("ok"):
                cached = read_cached_state()
                if cached:
                    res["cached_state"] = cached
            return res

        self._run_async(_fetch, self._on_status_result)

    def _on_status_result(self, res: Dict[str, Any]) -> None:
        if res.get("ok") and isinstance(res.get("state"), dict):
            self.apply_engine_state(res["state"], online=True)
            return
        cached = res.get("cached_state")
        if isinstance(cached, dict) and cached:
            self.apply_engine_state(cached, online=False)
        else:
            self._set_phase_badge("offline")
            self.btn_engine.setText("Arrancar Motor")
            self.lbl_feedback.setText(str(res.get("error") or "Motor headless no disponible."))

    def apply_engine_state(self, state: Dict[str, Any], online: bool = True) -> None:
        self._last_state = state
        phase = str(state.get("phase") or "idle") if online else "offline"
        self._set_phase_badge(phase)
        self.btn_engine.setText("Reiniciar Motor" if online else "Arrancar Motor")

        paused = bool(state.get("paused"))
        self.btn_pause.setText("▶ Reanudar" if paused else "⏸ Pausar")

        uploading = phase == "uploading"
        self.btn_start.setEnabled(online and not uploading)
        self.btn_stop.setEnabled(online and uploading)
        self.btn_pause.setEnabled(online)
        self.btn_probe.setEnabled(online)

        self._syncing_combo = True
        try:
            self.chk_auto.setChecked(bool(state.get("auto", True)))
            win = state.get("window")
            target_pair = (win.get("start"), win.get("end")) if isinstance(win, dict) else None
            for idx, (_label, pair) in enumerate(WINDOW_PRESETS):
                if pair == target_pair:
                    self.combo_window.setCurrentIndex(idx)
                    break
        finally:
            self._syncing_combo = False

        sched = state.get("schedule") or {}
        if sched.get("in_window"):
            self.lbl_countdown.setText(f"Fin en {human_seconds(sched.get('seconds_to_end'))}")
        elif sched.get("seconds_to_start") is not None:
            self.lbl_countdown.setText(f"Inicio en {human_seconds(sched.get('seconds_to_start'))}")
        else:
            self.lbl_countdown.setText("Solo manual")

        totals = state.get("totals") or {}
        t_done = int(totals.get("done") or 0)
        t_total = int(totals.get("total") or 0)
        t_speed = float(totals.get("speed") or 0.0)
        t_pct = int(min(1000, (t_done * 1000) / t_total)) if t_total > 0 else 0
        self.bar_total.setValue(t_pct)
        self.lbl_totals.setText(
            f"{human_bytes(t_done)} / {human_bytes(t_total)} · "
            f"{human_bytes(t_speed)}/s · ETA {human_seconds(totals.get('eta'))}"
        )

        jobs = state.get("jobs") or {}
        self.lbl_no_jobs.setVisible(not bool(jobs))
        for col, (jid, jdata) in enumerate(jobs.items()):
            card = self._cards.get(jid)
            if card is None:
                card = _AccountCard(jid, self.cards_container)
                card.toggled.connect(self._on_job_toggled)
                self._cards[jid] = card
                row, c = divmod(col, 2)
                self.cards_layout.addWidget(card, row, c)
            if isinstance(jdata, dict):
                card.update_state(jdata)

        mount_ok = state.get("mount_ok")
        updated = state.get("updated_at") or "—"
        if online:
            m_txt = "montado" if mount_ok else ("sin montar" if mount_ok is False else "sin verificar")
            self.lbl_feedback.setText(f"Motor activo · Origen {m_txt} · Actualizado {updated}")
        else:
            self.lbl_feedback.setText("Motor detenido (mostrando último estado en caché).")

    def _set_phase_badge(self, phase: str) -> None:
        text, color = PHASE_STYLE.get(phase, (phase.upper(), COLOR_TEXT_MUTED))
        self.lbl_phase.setText(text)
        self.lbl_phase.setStyleSheet(
            f"color: {color}; border: 1px solid {color};"
            f" border-radius: 5px; padding: 4px 10px; background: transparent;"
        )

    def _send_cmd(self, req: Dict[str, Any]) -> None:
        def _do() -> Dict[str, Any]:
            return send_engine_command(req, timeout=5.0)

        def _after(res: Dict[str, Any]) -> None:
            if res.get("ok"):
                self.lbl_feedback.setText(f"Orden ejecutada: {req.get('cmd')}")
            else:
                self.lbl_feedback.setText(f"Aviso ({req.get('cmd')}): {res.get('error', 'error')}")
            self.refresh_status()

        self._run_async(_do, _after)

    def _on_job_toggled(self, job_id: str, enabled: bool) -> None:
        self._send_cmd({"cmd": "toggle", "job": job_id, "enabled": enabled})

    def _on_toggle_pause(self) -> None:
        paused = bool(self._last_state.get("paused"))
        self._send_cmd({"cmd": "resume" if paused else "pause"})

    def _on_auto_toggled(self, checked: bool) -> None:
        if not self._syncing_combo:
            self._send_cmd({"cmd": "auto", "enabled": checked})

    def _on_window_changed(self, idx: int) -> None:
        if self._syncing_combo or not (0 <= idx < len(WINDOW_PRESETS)):
            return
        _label, pair = WINDOW_PRESETS[idx]
        payload = {"start": pair[0], "end": pair[1]} if pair else None
        self._send_cmd({"cmd": "window", "window": payload})

    def _on_engine_action(self) -> None:
        wrapper = resolve_wrapper_script()
        if not wrapper.is_file():
            self.lbl_feedback.setText(f"Script del motor no encontrado: {wrapper.name}")
            return
        action = "restart" if resolve_socket_path().exists() else "start"

        def _run() -> Dict[str, Any]:
            try:
                proc = subprocess.run(
                    ["bash", str(wrapper), action],
                    capture_output=True,
                    text=True,
                    timeout=18,
                )
                return {
                    "ok": proc.returncode == 0,
                    "detail": (proc.stdout or proc.stderr or "").strip(),
                }
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}

        def _after(res: Dict[str, Any]) -> None:
            if res.get("ok"):
                self.lbl_feedback.setText(res.get("detail") or f"Motor {action} OK")
            else:
                self.lbl_feedback.setText(f"Error al ejecutar {action}: {res.get('error') or res.get('detail')}")
            self.refresh_status()

        self._run_async(_run, _after)

    def _on_reauth_info(self) -> None:
        auth = resolve_auth_script()
        QMessageBox.information(
            self,
            "Reautorización de cuentas Drive",
            f"Para renovar el token OAuth en navegador ejecuta en terminal:\n\n"
            f"  bash {auth} ia1\n"
            f"  bash {auth} ia6\n\n"
            "El motor recogerá el nuevo token automáticamente al reintentar.",
        )

    def _refresh_log_view(self) -> None:
        fname = self.combo_log.currentData()
        if not fname:
            return
        path = resolve_logs_dir() / str(fname)
        if not path.is_file():
            self.txt_logs.setPlainText(f"Sin registro disponible todavía ({fname}).")
            return
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            self.txt_logs.setPlainText("\n".join(lines[-80:]))
            sb = self.txt_logs.verticalScrollBar()
            if sb is not None:
                sb.setValue(sb.maximum())
        except OSError as exc:
            self.txt_logs.setPlainText(f"Error leyendo log: {exc}")

    def wait_for_shutdown(self, timeout_ms: int = 1500) -> bool:
        self._closing = True
        self.poll_timer.stop()
        ok = True
        for worker in list(self._workers):
            worker.cancel()
            if worker.isRunning() and not worker.wait(timeout_ms):
                ok = False
        self._workers.clear()
        return ok

    def cleanup(self) -> None:
        self.wait_for_shutdown(1200)
