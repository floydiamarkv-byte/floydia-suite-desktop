#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Consumo NVIDIA NIM (Gráficos & Salud del Proxy :8088)
Solo lectura: parsea .session/nim_usage.jsonl y consulta http://127.0.0.1:8088/health.
Gráficos nativos con QPainter (cero dependencias externas adicionales).
"""

from __future__ import annotations

import collections
import datetime as _dt
import json
import os
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from modules._paths import find_workspace_root
from modules.model_names import format_model_display_name, load_harness_model_labels
from theme import (
    COLOR_BG_DARK, COLOR_BORDER, COLOR_DANGER, COLOR_PRIMARY_CYAN,
    COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker,
)

PROXY_HEALTH_URL = "http://127.0.0.1:8088/health"
AUTO_REFRESH_MS = 10000


def _resolve_usage_jsonl() -> Path:
    ws = Path(find_workspace_root())
    return ws / ".session" / "nim_usage.jsonl"


def format_tokens(n: int) -> str:
    val = float(max(0, int(n or 0)))
    if val >= 1_000_000_000:
        return f"{val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.2f}M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}K"
    return f"{int(val)}"


def load_nim_usage(
    jsonl_path: Optional[str] = None,
    days: Optional[int] = 14,
    harness_labels: Optional[Dict[str, str]] = None,
    today_utc: Optional[_dt.date] = None,
) -> Dict[str, Any]:
    """Lee .session/nim_usage.jsonl tolerando líneas corruptas y agrega KPIs/series."""
    path = Path(jsonl_path) if jsonl_path else _resolve_usage_jsonl()
    if harness_labels is None:
        harness_labels = load_harness_model_labels()
    ref_today = today_utc or _dt.datetime.now(_dt.timezone.utc).date()
    cutoff_day: Optional[str] = None
    if days is not None and days > 0:
        cutoff_day = (ref_today - _dt.timedelta(days=days - 1)).isoformat()

    total_reqs = 0
    total_tokens = 0
    prompt_tokens = 0
    completion_tokens = 0
    reasoning_tokens = 0
    bad_lines = 0
    by_day_reqs: collections.Counter = collections.Counter()
    by_day_toks: collections.Counter = collections.Counter()
    by_acct_reqs: collections.Counter = collections.Counter()
    by_acct_toks: collections.Counter = collections.Counter()
    by_model_reqs: collections.Counter = collections.Counter()
    by_model_toks: collections.Counter = collections.Counter()

    if path.is_file():
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        rec = json.loads(s)
                        if not isinstance(rec, dict):
                            bad_lines += 1
                            continue
                    except Exception:
                        bad_lines += 1
                        continue
                    day = str(rec.get("day") or "")
                    if cutoff_day and day and day < cutoff_day:
                        continue
                    acct = str(rec.get("acct") or "?")
                    model = str(rec.get("model") or "desconocido")
                    pt = int(rec.get("prompt_tokens") or 0)
                    ct = int(rec.get("completion_tokens") or 0)
                    rt = int(rec.get("reasoning_tokens") or 0)
                    tt = int(rec.get("total_tokens") or (pt + ct))
                    total_reqs += 1
                    total_tokens += tt
                    prompt_tokens += pt
                    completion_tokens += ct
                    reasoning_tokens += rt
                    if day:
                        by_day_reqs[day] += 1
                        by_day_toks[day] += tt
                    by_acct_reqs[acct] += 1
                    by_acct_toks[acct] += tt
                    by_model_reqs[model] += 1
                    by_model_toks[model] += tt
        except OSError:
            pass

    by_day = [
        (d, int(by_day_reqs[d]), int(by_day_toks[d]))
        for d in sorted(by_day_toks.keys())
    ]
    by_account = {
        a: {"reqs": int(by_acct_reqs[a]), "tokens": int(by_acct_toks[a])}
        for a in sorted(by_acct_toks.keys())
    }
    by_model = [
        (format_model_display_name(m, harness_labels), m, int(by_model_reqs[m]), int(toks))
        for m, toks in by_model_toks.most_common(12)
    ]

    return {
        "path": str(path),
        "days": days,
        "total_requests": total_reqs,
        "total_tokens": total_tokens,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
        "bad_lines": bad_lines,
        "by_day": by_day,
        "by_account": by_account,
        "by_model": by_model,
    }


def fetch_proxy_health(url: str = PROXY_HEALTH_URL, timeout: float = 2.0) -> Dict[str, Any]:
    """Consulta /health del proxy local NIM con degradación graciosa si está offline."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            return data
    except Exception as exc:
        return {"status": "offline", "error": str(exc), "available_accounts": 0, "accounts": {}}
    return {"status": "offline", "error": "invalid_payload", "available_accounts": 0, "accounts": {}}


class DailyBarChartWidget(QWidget):
    """Gráfico de barras verticales nativo (QPainter) para consumo diario."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._data: List[Tuple[str, int, int]] = []  # (day, reqs, tokens)
        self._metric: str = "tokens"
        self._bars: List[Tuple[QRectF, str]] = []
        self.setMinimumHeight(210)
        self.setMouseTracking(True)

    def set_data(self, by_day: List[Tuple[str, int, int]], metric: str = "tokens") -> None:
        self._data = list(by_day or [])
        self._metric = metric if metric in ("tokens", "requests") else "tokens"
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        for rect, tip in self._bars:
            if rect.contains(pos):
                QToolTip.showText(event.globalPosition().toPoint(), tip, self)
                return
        QToolTip.hideText()
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(COLOR_BG_DARK))
        p.setPen(QPen(QColor(COLOR_BORDER), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)

        self._bars = []
        pad_l, pad_r, pad_t, pad_b = 58, 18, 28, 34
        plot_w = max(10, w - pad_l - pad_r)
        plot_h = max(10, h - pad_t - pad_b)

        p.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        p.setPen(QColor(COLOR_TEXT_MAIN))
        title_metric = "Tokens diarios" if self._metric == "tokens" else "Peticiones diarias"
        p.drawText(14, 19, f"📊 {title_metric}")

        if not self._data:
            p.setFont(QFont("Inter", 10))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Sin datos de consumo en el rango seleccionado")
            return

        vals = [d[2] if self._metric == "tokens" else d[1] for d in self._data]
        max_val = max(vals) if vals else 1
        if max_val <= 0:
            max_val = 1

        # Líneas guía horizontales
        p.setFont(QFont("Inter", 8))
        for step in (0.0, 0.5, 1.0):
            y = pad_t + plot_h * (1.0 - step)
            p.setPen(QPen(QColor("#243238"), 1, Qt.PenStyle.DashLine))
            p.drawLine(pad_l, int(y), w - pad_r, int(y))
            lbl = format_tokens(int(max_val * step)) if self._metric == "tokens" else str(int(max_val * step))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(QRectF(4, y - 8, pad_l - 10, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lbl)

        n = len(self._data)
        slot_w = plot_w / float(max(1, n))
        bar_w = max(4.0, min(38.0, slot_w * 0.66))
        label_stride = max(1, n // 10)

        for i, (day, reqs, toks) in enumerate(self._data):
            val = toks if self._metric == "tokens" else reqs
            bh = (val / float(max_val)) * plot_h
            x = pad_l + i * slot_w + (slot_w - bar_w) / 2.0
            y = pad_t + plot_h - bh
            rect = QRectF(x, y, bar_w, max(2.0 if val > 0 else 0.0, bh))
            color = QColor(COLOR_PRIMARY_CYAN if self._metric == "tokens" else COLOR_SUCCESS)
            p.fillRect(rect, color)
            tip = f"{day}\nTokens: {format_tokens(toks)} ({toks:,})\nPeticiones: {reqs:,}"
            self._bars.append((QRectF(x - 2, pad_t, bar_w + 4, plot_h), tip))

            if i % label_stride == 0 or i == n - 1:
                short_day = day[5:] if len(day) >= 10 else day
                p.setPen(QColor(COLOR_TEXT_MUTED))
                p.drawText(
                    QRectF(x - 16, pad_t + plot_h + 6, bar_w + 32, 20),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    short_day,
                )


class HorizontalBarChartWidget(QWidget):
    """Gráfico horizontal nativo (QPainter) para reparto por cuenta o modelo."""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self._title = title
        self._items: List[Tuple[str, float, str, str]] = []  # (label, value, value_text, hex_color)
        self.setMinimumHeight(200)

    def set_items(self, items: List[Tuple[str, float, str, str]]) -> None:
        self._items = list(items or [])
        min_h = max(180, 44 + len(self._items) * 28)
        self.setMinimumHeight(min_h)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(COLOR_BG_DARK))
        p.setPen(QPen(QColor(COLOR_BORDER), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)

        p.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        p.setPen(QColor(COLOR_TEXT_MAIN))
        p.drawText(14, 20, self._title)

        if not self._items:
            p.setFont(QFont("Inter", 9))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Sin datos")
            return

        max_val = max((it[1] for it in self._items), default=1.0) or 1.0
        row_h = 26
        y0 = 32
        lbl_w = min(210, max(120, int(w * 0.36)))
        val_w = 138
        bar_x = lbl_w + 16
        bar_max_w = max(40, w - bar_x - val_w - 14)

        p.setFont(QFont("Inter", 8))
        for idx, (label, val, val_text, hex_color) in enumerate(self._items):
            y = y0 + idx * row_h
            if y + row_h > h - 6:
                break
            p.setPen(QColor(COLOR_TEXT_MAIN))
            p.drawText(
                QRectF(12, y, lbl_w, row_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            track = QRectF(bar_x, y + 7, bar_max_w, 12)
            p.fillRect(track, QColor("#182428"))
            fill_w = max(3.0 if val > 0 else 0.0, (val / max_val) * bar_max_w)
            p.fillRect(QRectF(bar_x, y + 7, fill_w, 12), QColor(hex_color))

            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(
                QRectF(bar_x + bar_max_w + 8, y, val_w, row_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                val_text,
            )


class NvidiaUsageWorker(CancellableThread):
    loaded = pyqtSignal(dict, dict)

    def __init__(self, jsonl_path: Optional[str], days: Optional[int], parent=None):
        super().__init__(parent)
        self._jsonl_path = jsonl_path
        self._days = days

    def run(self):
        try:
            usage = load_nim_usage(self._jsonl_path, days=self._days)
            if self.is_cancelled():
                return
            health = fetch_proxy_health()
            if not self.is_cancelled():
                self.loaded.emit(usage, health)
        except Exception:
            if not self.is_cancelled():
                self.loaded.emit({}, {"status": "offline", "accounts": {}})


def _make_kpi_card(title: str, value: str, subtitle: str = "") -> Tuple[QFrame, QLabel, QLabel]:
    card = QFrame()
    card.setStyleSheet(
        f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; border-radius: 8px;"
    )
    lay = QVBoxLayout(card)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(2)
    lbl_t = QLabel(title)
    lbl_t.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px; border: none;")
    lbl_v = QLabel(value)
    lbl_v.setFont(QFont("Inter", 15, QFont.Weight.Bold))
    lbl_v.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN}; border: none;")
    lbl_s = QLabel(subtitle)
    lbl_s.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px; border: none;")
    lay.addWidget(lbl_t)
    lay.addWidget(lbl_v)
    lay.addWidget(lbl_s)
    return card, lbl_v, lbl_s


class TabNvidiaUsage(QWidget):
    """Pestaña de observabilidad de consumo y salud del micro-proxy NVIDIA NIM."""

    def __init__(self, parent=None, jsonl_path: Optional[str] = None, auto_start: bool = True):
        super().__init__(parent)
        self._jsonl_path = jsonl_path
        self.worker: Optional[NvidiaUsageWorker] = None
        self._zombie_workers: List[NvidiaUsageWorker] = []
        self._last_usage: Dict[str, Any] = {}
        self._last_health: Dict[str, Any] = {}
        self.init_ui()
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self._on_auto_refresh)
        if auto_start:
            self.refresh_data()
            self.refresh_timer.start(AUTO_REFRESH_MS)

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)

        # Cabecera
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title = QLabel("📈 Consumo NVIDIA NIM — Tokens, Cuentas & Proxy :8088")
        title.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        hdr.addWidget(title)
        hdr.addStretch()

        self.lbl_proxy_badge = QLabel("⚪ Consultando proxy...")
        self.lbl_proxy_badge.setStyleSheet(
            f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 6px; padding: 4px 10px; color: {COLOR_TEXT_MUTED}; font-size: 11px;"
        )
        hdr.addWidget(self.lbl_proxy_badge)

        self.cmb_range = QComboBox()
        self.cmb_range.addItem("Hoy", 1)
        self.cmb_range.addItem("7 días", 7)
        self.cmb_range.addItem("14 días", 14)
        self.cmb_range.addItem("30 días", 30)
        self.cmb_range.addItem("Todo", None)
        self.cmb_range.setCurrentIndex(2)  # 14 días
        self.cmb_range.currentIndexChanged.connect(lambda _: self.refresh_data())
        hdr.addWidget(self.cmb_range)

        self.cmb_metric = QComboBox()
        self.cmb_metric.addItem("Tokens", "tokens")
        self.cmb_metric.addItem("Peticiones", "requests")
        self.cmb_metric.currentIndexChanged.connect(lambda _: self._render_charts())
        hdr.addWidget(self.cmb_metric)

        self.chk_auto = QCheckBox("Auto 10s")
        self.chk_auto.setChecked(True)
        self.chk_auto.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        hdr.addWidget(self.chk_auto)

        self.btn_refresh = QPushButton("↻ Actualizar")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.refresh_data)
        hdr.addWidget(self.btn_refresh)
        lay.addLayout(hdr)

        # KPIs
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        c1, self.kpi_tokens_v, self.kpi_tokens_s = _make_kpi_card("Tokens en rango", "—", "Prompt + Completion")
        c2, self.kpi_reqs_v, self.kpi_reqs_s = _make_kpi_card("Peticiones en rango", "—", "Registros nim_usage.jsonl")
        c3, self.kpi_accts_v, self.kpi_accts_s = _make_kpi_card("Cuentas NIM", "—", "Estado /health")
        c4, self.kpi_policy_v, self.kpi_policy_s = _make_kpi_card("Política Proxy", "—", "Reasoning / Fast read")
        for c in (c1, c2, c3, c4):
            kpi_row.addWidget(c)
        lay.addLayout(kpi_row)

        # Gráfico diario
        self.daily_chart = DailyBarChartWidget(self)
        lay.addWidget(self.daily_chart)

        # Fila inferior: Cuentas + Top Modelos
        mid_row = QHBoxLayout()
        mid_row.setSpacing(12)
        self.acct_chart = HorizontalBarChartWidget("🔋 Consumo y salud por Cuenta NIM", self)
        self.model_chart = HorizontalBarChartWidget("🧠 Top Modelos NIM (normalizados)", self)
        mid_row.addWidget(self.acct_chart, 2)
        mid_row.addWidget(self.model_chart, 3)
        lay.addLayout(mid_row)

        # Tabla de estado en vivo de cuentas
        lbl_tbl = QLabel("Estado en vivo del Proxy (:8088/health) por cuenta")
        lbl_tbl.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl_tbl.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        lay.addWidget(lbl_tbl)

        self.tbl_accounts = QTableWidget(0, 7)
        self.tbl_accounts.setHorizontalHeaderLabels([
            "Cuenta", "Estado", "Latencia EWMA", "Error EWMA",
            "Cooldown", "In-Flight", "429 / Timeouts",
        ])
        ah = self.tbl_accounts.horizontalHeader()
        for col in range(7):
            ah.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch if col == 1 else QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_accounts.verticalHeader().setVisible(False)
        self.tbl_accounts.verticalHeader().setDefaultSectionSize(32)
        self.tbl_accounts.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_accounts.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_accounts.setMinimumHeight(155)
        lay.addWidget(self.tbl_accounts)

        self.lbl_footer = QLabel("Fuente: .session/nim_usage.jsonl · Solo lectura ($0.00)")
        self.lbl_footer.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        lay.addWidget(self.lbl_footer)

    def _on_auto_refresh(self) -> None:
        if self.chk_auto.isChecked():
            self.refresh_data()

    def refresh_data(self) -> None:
        if is_worker_running(self.worker):
            return
        days = self.cmb_range.currentData()
        w = NvidiaUsageWorker(self._jsonl_path, days=days, parent=self)
        w.loaded.connect(self._on_data_loaded)
        self.worker = w
        w.start()

    def _on_data_loaded(self, usage: Dict[str, Any], health: Dict[str, Any]) -> None:
        self._last_usage = usage or {}
        self._last_health = health or {}
        self._update_kpis()
        self._render_charts()
        self._render_accounts_table()

    def _update_kpis(self) -> None:
        u = self._last_usage
        h = self._last_health
        tt = int(u.get("total_tokens") or 0)
        pt = int(u.get("prompt_tokens") or 0)
        ct = int(u.get("completion_tokens") or 0)
        rt = int(u.get("reasoning_tokens") or 0)
        reqs = int(u.get("total_requests") or 0)
        bad = int(u.get("bad_lines") or 0)

        self.kpi_tokens_v.setText(format_tokens(tt))
        self.kpi_tokens_s.setText(f"In {format_tokens(pt)} · Out {format_tokens(ct)} · Rsn {format_tokens(rt)}")
        self.kpi_reqs_v.setText(f"{reqs:,}")
        self.kpi_reqs_s.setText(f"Líneas inválidas ignoradas: {bad}")

        status = str(h.get("status") or "offline")
        accts = h.get("accounts") or {}
        avail = int(h.get("available_accounts") or 0)
        total_a = len(accts) if isinstance(accts, dict) else 0
        if status == "ok":
            pol = str(h.get("selection_policy") or "ewma").upper()
            tp = (h.get("config") or {}).get("timeout_profiles") or {}
            rr = (tp.get("reasoning") or {}).get("read", "?")
            fr = (tp.get("fast") or {}).get("read", "?")
            self.lbl_proxy_badge.setText(f"🟢 Proxy :8088 OK · {pol} · {avail}/{total_a} cuentas")
            self.lbl_proxy_badge.setStyleSheet(
                f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_SUCCESS}; "
                f"border-radius: 6px; padding: 4px 10px; color: {COLOR_SUCCESS}; font-size: 11px;"
            )
            self.kpi_accts_v.setText(f"{avail} / {total_a}")
            self.kpi_accts_s.setText("Cuentas disponibles ahora")
            self.kpi_policy_v.setText(pol)
            self.kpi_policy_s.setText(f"Read: {rr}s rsn / {fr}s fast")
        else:
            self.lbl_proxy_badge.setText("🔴 Proxy :8088 OFFLINE")
            self.lbl_proxy_badge.setStyleSheet(
                f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_DANGER}; "
                f"border-radius: 6px; padding: 4px 10px; color: {COLOR_DANGER}; font-size: 11px;"
            )
            self.kpi_accts_v.setText("OFFLINE")
            self.kpi_accts_s.setText("Sin conexión a :8088/health")
            self.kpi_policy_v.setText("—")
            self.kpi_policy_s.setText("Proxy detenido")

    def _render_charts(self) -> None:
        u = self._last_usage
        h = self._last_health
        metric = str(self.cmb_metric.currentData() or "tokens")
        self.daily_chart.set_data(u.get("by_day") or [], metric=metric)

        accts_h = h.get("accounts") or {}
        acct_items: List[Tuple[str, float, str, str]] = []
        for acct, info in (u.get("by_account") or {}).items():
            val = float(info["tokens"] if metric == "tokens" else info["reqs"])
            err_ewma = float((accts_h.get(acct) or {}).get("ewma_error") or 0.0)
            if err_ewma >= 0.60:
                color = COLOR_DANGER
            elif err_ewma >= 0.30:
                color = COLOR_WARNING
            else:
                color = COLOR_SUCCESS
            val_txt = (
                f"{format_tokens(info['tokens'])} · {err_ewma * 100:.0f}% err"
                if metric == "tokens"
                else f"{info['reqs']:,} req · {err_ewma * 100:.0f}% err"
            )
            acct_items.append((acct, val, val_txt, color))
        self.acct_chart.set_items(acct_items)

        model_items: List[Tuple[str, float, str, str]] = []
        for disp, _raw, reqs, toks in (u.get("by_model") or [])[:8]:
            val = float(toks if metric == "tokens" else reqs)
            val_txt = f"{format_tokens(toks)} ({reqs:,})" if metric == "tokens" else f"{reqs:,} req"
            model_items.append((disp, val, val_txt, COLOR_PRIMARY_CYAN))
        self.model_chart.set_items(model_items)

    def _render_accounts_table(self) -> None:
        accts = self._last_health.get("accounts") or {}
        names = sorted(accts.keys()) if isinstance(accts, dict) else []
        self.tbl_accounts.setRowCount(len(names))
        for r, name in enumerate(names):
            info = accts[name] or {}
            avail = bool(info.get("available"))
            disabled = bool(info.get("disabled"))
            ewma_ms = float(info.get("ewma_ms") or 0.0)
            ewma_err = float(info.get("ewma_error") or 0.0)
            cd = float(info.get("cooldown_remaining_s") or 0.0)
            infl = int(info.get("in_flight") or 0)
            st = info.get("stats") or {}
            n429 = int(st.get("http_429") or 0)
            ntmo = int(st.get("timeouts") or 0)

            it_name = QTableWidgetItem(name)
            it_name.setFont(QFont("Inter", 9, QFont.Weight.Bold))
            it_name.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 0, it_name)

            if disabled:
                st_txt, st_col = "🔴 DESHABILITADA", COLOR_DANGER
            elif not avail:
                st_txt, st_col = "🟡 COOLDOWN", COLOR_WARNING
            elif ewma_err >= 0.70:
                st_txt, st_col = "🟠 DEGRADADA (EWMA penaliza)", COLOR_WARNING
            else:
                st_txt, st_col = "🟢 DISPONIBLE", COLOR_SUCCESS
            it_st = QTableWidgetItem(st_txt)
            it_st.setForeground(QColor(st_col))
            it_st.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 1, it_st)

            it_lat = QTableWidgetItem(f"{ewma_ms / 1000.0:.1f}s")
            it_lat.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 2, it_lat)

            it_err = QTableWidgetItem(f"{ewma_err * 100:.1f}%")
            it_err.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_err.setForeground(QColor(COLOR_DANGER if ewma_err >= 0.70 else (COLOR_WARNING if ewma_err >= 0.30 else COLOR_SUCCESS)))
            self.tbl_accounts.setItem(r, 3, it_err)

            it_cd = QTableWidgetItem(f"{cd:.0f}s" if cd > 0 else "0s")
            it_cd.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 4, it_cd)

            it_in = QTableWidgetItem(str(infl))
            it_in.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 5, it_in)

            it_ft = QTableWidgetItem(f"{n429} / {ntmo}")
            it_ft.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 6, it_ft)

        self.tbl_accounts.resizeRowsToContents()
        for r in range(self.tbl_accounts.rowCount()):
            if self.tbl_accounts.rowHeight(r) < 32:
                self.tbl_accounts.setRowHeight(r, 32)

    def shutdown(self) -> None:
        if hasattr(self, "refresh_timer") and self.refresh_timer is not None:
            self.refresh_timer.stop()
        self._zombie_workers = [w for w in self._zombie_workers if is_worker_running(w)]
        if self.worker is not None:
            if not stop_worker(self.worker, timeout_ms=1500):
                self._zombie_workers.append(self.worker)
            self.worker = None

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        if hasattr(self, "refresh_timer") and self.refresh_timer is not None:
            self.refresh_timer.stop()
        if self.worker is not None:
            if not stop_worker(self.worker, timeout_ms=timeout_ms):
                return False
        self._zombie_workers = [w for w in self._zombie_workers if is_worker_running(w)]
        return len(self._zombie_workers) == 0
