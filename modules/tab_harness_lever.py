#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FLOYDIA SUITE 2.0 — Palancas de cambio por agente (Rediseño Anti-Slop v3).

SSOT: SCRIPTS/harness_mode.json -> agent_gears.
La UI solo LEE el SSOT y delega toda mutación a SCRIPTS/agent_gear.py.
Nunca escribe configs de clientes por su cuenta.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve, QEvent, QPointF, QRectF, Qt, QThread, QTimer, QUrl, QVariantAnimation, pyqtSignal,
)
from PyQt6.QtGui import (
    QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QToolTip, QVBoxLayout, QWidget,
)

try:  # paleta Bento Dark Cyberpunk (theme.py)
    from theme import (
        COLOR_BG_DARK, COLOR_BORDER, COLOR_PRIMARY_CYAN, COLOR_PROV_NVIDIA,
        COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    )
except Exception:  # noqa: BLE001
    COLOR_BG_DARK = "#070D14"
    COLOR_BORDER = "#1E3A5F"
    COLOR_PRIMARY_CYAN = "#00F5D4"
    COLOR_PROV_NVIDIA = "#10B981"
    COLOR_SUCCESS = "#10B981"
    COLOR_TEXT_MAIN = "#F5F8F7"
    COLOR_TEXT_MUTED = "#94A3B8"
    COLOR_WARNING = "#F59E0B"

COLOR_BG_APP = "#070D14"
COLOR_CARD = "#0C1322"
COLOR_SURFACE = "#0A101C"
COLOR_DANGER = "#EF4444"

AGENT_ORDER = ("agy", "dsh", "opencode", "hermes")
AGENT_ACCENT = {
    "agy": "#A855F7",
    "dsh": "#00E5FF",
    "opencode": "#22C55E",
    "hermes": "#F59E0B",
}
ACCOUNT_STATUS_COLOR = {
    "active": "#10B981",
    "free": "#F59E0B",
    "expired": "#EF4444",
}


def _find_scripts() -> Path:
    env_ws = os.environ.get("FLOYDIA_WORKSPACE", "").strip()
    roots = [Path(env_ws)] if env_ws else []
    cur = Path(__file__).resolve()
    roots.extend(cur.parents)
    for root in roots:
        cand = root / "SCRIPTS"
        if (cand / "harness_mode.json").is_file():
            return cand
    return Path(__file__).resolve().parents[4] / "SCRIPTS"


SCRIPTS = _find_scripts()
WORKSPACE = SCRIPTS.parent
MODE_FILE = SCRIPTS / "harness_mode.json"
GEAR_TOOL = SCRIPTS / "agent_gear.py"
USAGE_SNAP = WORKSPACE / ".session" / "opencode_go_usage_api.json"
PROXY_HEALTH_URL = "http://127.0.0.1:8088/health"


def _load_ssot() -> dict:
    try:
        return json.loads(MODE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _agents(doc: dict) -> dict:
    return ((doc.get("agent_gears") or {}).get("agents") or {})


def _accounts(doc: dict) -> dict:
    return ((doc.get("opencode_accounts") or {}).get("accounts") or {})


def _detected() -> dict:
    try:
        r = subprocess.run(
            [sys.executable, str(GEAR_TOOL), "status", "--json"],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0:
            return {}
        return {row["agent"]: row for row in json.loads(r.stdout)}
    except Exception:  # noqa: BLE001
        return {}


def _fetch_telemetry() -> dict:
    """Lee snapshot de cuota Go y /health en vivo de :8088 sin bloquear la UI."""
    tel: dict = {"proxy": None, "usage": None}
    try:
        with urllib.request.urlopen(PROXY_HEALTH_URL, timeout=2.0) as r:
            tel["proxy"] = json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        tel["proxy"] = {"status": "down"}

    if USAGE_SNAP.is_file():
        try:
            snap = json.loads(USAGE_SNAP.read_text(encoding="utf-8"))
            age_h = max(0.0, (time.time() - USAGE_SNAP.stat().st_mtime) / 3600.0)
            wins: dict[str, dict] = {}
            for w in snap.get("windows") or []:
                name = str(w.get("window") or "").lower()
                if name:
                    wins[name] = {
                        "percent": float(w.get("percent") or 0.0),
                        "resets_at": str(w.get("resets_at") or ""),
                    }
            # Fallback al bloque autoritativo de monitor_opencode_go.py si no hay windows[]
            if not wins and isinstance(snap.get("autoritativo"), dict):
                aw = snap["autoritativo"].get("ventanas") or {}
                for k, v in aw.items():
                    if isinstance(v, dict):
                        wins[str(k).lower()] = {
                            "percent": float(v.get("pct_raw") or 0.0),
                            "resets_at": str(v.get("resets_at") or ""),
                        }
            tel["usage"] = {"windows": wins, "age_h": round(age_h, 1)}
        except Exception:  # noqa: BLE001
            tel["usage"] = None
    return tel


def _cost_badge(gear_key: str, gear_spec: dict) -> tuple[str, str]:
    prov = str(gear_spec.get("provider") or "").lower()
    if prov in ("nim_strict", "nim_local") or gear_key.startswith("nvidia"):
        return "$0.00 · NIM", "#10B981"
    if prov == "openrouter" or gear_key == "free_openrouter":
        return "$0.00 · OR", "#34D399"
    if gear_key == "opencode_flash":
        return "0.6x · GO", "#00E5FF"
    if gear_key == "opencode_pro":
        return "3x-4x R3", "#F59E0B"
    if prov == "agy":
        return "PRO CLI", "#A855F7"
    return prov.upper() or "—", COLOR_TEXT_MUTED


class _GearWorker(QThread):
    done = pyqtSignal(int, str)

    def __init__(self, agent: str, gear: str, parent=None) -> None:
        super().__init__(parent)
        self.agent = agent
        self.gear = gear

    def run(self) -> None:
        try:
            r = subprocess.run(
                [sys.executable, str(GEAR_TOOL), "set", "--agent", self.agent,
                 "--gear", self.gear, "--apply"],
                capture_output=True, text=True, timeout=90,
            )
            self.done.emit(r.returncode, (r.stdout + r.stderr).strip())
        except Exception as exc:  # noqa: BLE001
            self.done.emit(5, str(exc))


class _AccountWorker(QThread):
    """Aplica cuenta OpenCode Go por agente vía agent_gear.py (sin mutar desde UI)."""

    done = pyqtSignal(str, str, int, str)

    def __init__(self, agent: str, account: str, parent=None) -> None:
        super().__init__(parent)
        self.agent = agent
        self.account = account

    def run(self) -> None:
        try:
            r = subprocess.run(
                [sys.executable, str(GEAR_TOOL), "account-set", "--agent", self.agent,
                 "--account", self.account, "--apply"],
                capture_output=True, text=True, timeout=90,
            )
            self.done.emit(self.agent, self.account, r.returncode, (r.stdout + r.stderr).strip())
        except Exception as exc:  # noqa: BLE001
            self.done.emit(self.agent, self.account, 5, str(exc))


class _StatusWorker(QThread):
    """Ejecuta agent_gear status --json y sonda :8088 fuera del hilo UI."""

    rows = pyqtSignal(dict, dict)

    def run(self) -> None:
        self.rows.emit(_detected(), _fetch_telemetry())


class _TelemetryBar(QFrame):
    """Barra superior compacta: Bolsa OpenCode Go (5h/sem/mes) + Proxy :8088."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("telemetryBar")
        self.setStyleSheet(
            f"#telemetryBar{{background:{COLOR_CARD};border:1px solid {COLOR_BORDER};"
            f"border-radius:12px;}}"
            f"QLabel{{background:transparent;border:none;color:{COLOR_TEXT_MAIN};}}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(18)

        # Bloque Bolsa OpenCode Go (3 ventanas)
        go_box = QVBoxLayout()
        go_box.setSpacing(4)
        self.go_title = QLabel("BOLSA OPENCODE GO · 5h / SEM / MES")
        self.go_title.setStyleSheet(
            f"color:{COLOR_TEXT_MUTED};font-size:9px;font-weight:700;letter-spacing:1px;"
        )
        go_box.addWidget(self.go_title)

        bars_row = QHBoxLayout()
        bars_row.setSpacing(10)
        self._bars: dict[str, tuple[QLabel, QProgressBar]] = {}
        for key, lbl in (("5h", "5H"), ("weekly", "SEM"), ("monthly", "MES")):
            col = QHBoxLayout()
            col.setSpacing(5)
            tag = QLabel(lbl)
            tag.setStyleSheet(f"color:{COLOR_TEXT_MUTED};font-size:9px;font-weight:700;")
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(True)
            bar.setFormat("—")
            bar.setFixedSize(96, 16)
            bar.setStyleSheet(self._bar_css(0.0))
            col.addWidget(tag)
            col.addWidget(bar)
            bars_row.addLayout(col)
            self._bars[key] = (tag, bar)
        go_box.addLayout(bars_row)
        lay.addLayout(go_box, 1)

        # Separador vertical
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet(f"color:{COLOR_BORDER};background:{COLOR_BORDER};max-width:1px;")
        lay.addWidget(sep)

        # Bloque Proxy :8088 en vivo
        px_box = QVBoxLayout()
        px_box.setSpacing(3)
        self.px_title = QLabel("PROXY LOCAL :8088")
        self.px_title.setStyleSheet(
            f"color:{COLOR_TEXT_MUTED};font-size:9px;font-weight:700;letter-spacing:1px;"
        )
        px_box.addWidget(self.px_title)
        self.px_state = QLabel("Consultando :8088/health…")
        self.px_state.setStyleSheet(f"color:{COLOR_TEXT_MAIN};font-size:11px;font-weight:700;")
        px_box.addWidget(self.px_state)
        self.px_detail = QLabel("—")
        self.px_detail.setStyleSheet(f"color:{COLOR_TEXT_MUTED};font-size:9px;")
        px_box.addWidget(self.px_detail)
        lay.addLayout(px_box, 1)

    @staticmethod
    def _bar_css(pct: float) -> str:
        col = COLOR_SUCCESS if pct < 65 else (COLOR_WARNING if pct < 85 else COLOR_DANGER)
        return (
            f"QProgressBar{{background:#060B12;border:1px solid {COLOR_BORDER};border-radius:4px;"
            f"color:{COLOR_TEXT_MAIN};font-size:9px;font-weight:700;text-align:center;}}"
            f"QProgressBar::chunk{{background:{col};border-radius:3px;}}"
        )

    def update_data(self, tel: dict) -> None:
        usage = tel.get("usage") or {}
        wins = usage.get("windows") or {}
        age_h = usage.get("age_h")
        if wins:
            age_txt = f"snapshot hace {age_h:.1f}h" if age_h is not None else "snapshot"
            age_col = COLOR_TEXT_MUTED if (age_h or 0) < 24 else COLOR_WARNING
            self.go_title.setText(f"BOLSA OPENCODE GO · {age_txt.upper()}")
            self.go_title.setStyleSheet(
                f"color:{age_col};font-size:9px;font-weight:700;letter-spacing:1px;"
            )
            key_aliases = {
                "5h": ("5h", "rolling_5h", "rolling"),
                "weekly": ("weekly", "semanal"),
                "monthly": ("monthly", "mensual"),
            }
            for k, aliases in key_aliases.items():
                _, bar = self._bars[k]
                entry = next((wins[a] for a in aliases if a in wins), None)
                if entry is not None:
                    pct = max(0.0, min(100.0, float(entry["percent"])))
                    bar.setValue(int(round(pct)))
                    bar.setFormat(f"{pct:.0f}%")
                    bar.setStyleSheet(self._bar_css(pct))
                    if entry.get("resets_at"):
                        bar.setToolTip(f"Reset: {entry['resets_at']}")
                else:
                    bar.setValue(0)
                    bar.setFormat("n/d")
        else:
            self.go_title.setText("BOLSA OPENCODE GO · SIN SNAPSHOT")

        px = tel.get("proxy") or {}
        status = str(px.get("status") or "down")
        if status == "ok":
            avail = px.get("available_accounts", 0)
            cfg = px.get("config") or {}
            policy = px.get("selection_policy") or "—"
            infl = cfg.get("max_inflight_per_account", "—")
            go_acc = ((px.get("opencode_go") or {}).get("account") or "—").upper()
            totals = px.get("totals") or {}
            emp_t = int(totals.get("empty_truncated") or 0)
            fb_nim = int(totals.get("nim_fallbacks") or 0)
            fb_go = int(totals.get("go_fallbacks") or 0)
            lf = px.get("last_fallback")
            accs = px.get("accounts") or {}
            cds = [
                f"{cid}({int(round(float(meta.get('cooldown_remaining_s') or 0)))}s)"
                for cid, meta in accs.items()
                if isinstance(meta, dict) and float(meta.get("cooldown_remaining_s") or 0) > 0
            ]
            degraded = (int(avail) < 4) or bool(cds)
            st_lbl = "DEGRADADO" if degraded else "ONLINE"
            st_col = COLOR_WARNING if degraded else COLOR_SUCCESS
            self.px_state.setText(f"● {st_lbl} · {avail}/4 cuentas NIM · Go→{go_acc}")
            self.px_state.setStyleSheet(f"color:{st_col};font-size:11px;font-weight:700;")
            cd_txt = ("cooldown: " + ", ".join(cds)) if cds else "sin cooldowns"
            diag_txt = f"empty_trunc={emp_t} · fb(nim={fb_nim}/go={fb_go})"
            if isinstance(lf, dict) and lf.get("reason"):
                self.px_detail.setText(
                    f"política={policy} · inflight={infl} · {cd_txt} · {diag_txt} · último fb: {lf.get('from')}→{lf.get('to')}"
                )
            else:
                self.px_detail.setText(f"política={policy} · inflight_cap={infl} · {cd_txt} · {diag_txt}")
        else:
            self.px_state.setText("● PROXY :8088 OFFLINE / DEGRADADO")
            self.px_state.setStyleSheet(f"color:{COLOR_DANGER};font-size:11px;font-weight:700;")
            self.px_detail.setText("Ejecuta: bash SCRIPTS/dsh_proxy_daemon.sh start")


class GearLever(QWidget):
    """Selector vertical tipo palanca con subtítulos UX, tooltips y cero solape."""

    selected = pyqtSignal(str)

    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.accent = QColor(accent)
        # (key, label, badge, badge_color, subtitle, tooltip)
        self.gears: list[tuple[str, str, str, str, str, str]] = []
        self.index = 0
        self._pos = 0.0
        self._dragging = False
        self._bg: QPixmap | None = None
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setMinimumSize(215, 310)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_gears(self, gears: list[tuple[str, str, str, str, str, str]], active: str) -> None:
        self.gears = gears
        keys = [g[0] for g in gears]
        self.index = keys.index(active) if active in keys else 0
        self._pos = float(self.index)
        self.setMinimumHeight(max(310, len(gears) * 56 + 32))
        self.update()

    def _top(self) -> float:
        return 36.0

    def _bottom(self) -> float:
        return max(self._top() + 1.0, self.height() - 36.0)

    def _step(self) -> float:
        return (self._bottom() - self._top()) / max(1, len(self.gears) - 1)

    def _y(self, pos: float) -> float:
        return self._top() + pos * self._step()

    def _track_x(self) -> float:
        return 26.0

    def _index_at(self, y: float) -> int:
        if not self.gears:
            return 0
        return max(0, min(len(self.gears) - 1, round((y - self._top()) / max(1e-6, self._step()))))

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ToolTip and self.gears:
            idx = self._index_at(ev.position().y() if hasattr(ev, "position") else ev.pos().y())
            tip = self.gears[idx][5]
            if tip:
                QToolTip.showText(ev.globalPos(), tip, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(ev)

    def _on_anim(self, value) -> None:
        self._pos = float(value)
        self.update()

    def _select(self, index: int, emit: bool = True) -> None:
        if not self.gears:
            return
        index = max(0, min(len(self.gears) - 1, index))
        changed = index != self.index
        self.index = index
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(float(index))
        self._anim.start()
        if emit and changed:
            self.selected.emit(self.gears[index][0])

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self.gears:
            self._dragging = True
            self._select(self._index_at(ev.position().y()))
            ev.accept()

    def mouseMoveEvent(self, ev) -> None:
        if self._dragging and self.gears:
            self._pos = max(0.0, min(len(self.gears) - 1.0,
                                     (ev.position().y() - self._top()) / max(1e-6, self._step())))
            self.update()
            ev.accept()

    def mouseReleaseEvent(self, ev) -> None:
        if self._dragging and self.gears:
            self._dragging = False
            self._select(self._index_at(ev.position().y()))
            ev.accept()

    def _paint_bg(self) -> QPixmap:
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor("#080E18"))
        grad.setColorAt(1.0, QColor("#0B1424"))
        p.setPen(QPen(QColor(COLOR_BORDER), 1))
        p.setBrush(grad)
        p.drawRoundedRect(rect, 12, 12)
        p.end()
        return pm

    def paintEvent(self, _ev) -> None:
        dpr = self.devicePixelRatioF() or 1.0
        if (self._bg is None
                or self._bg.width() != int(self.width() * dpr)
                or self._bg.height() != int(self.height() * dpr)):
            self._bg = self._paint_bg()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawPixmap(0, 0, self._bg)

        cx = self._track_x()
        top, bottom = self._top(), self._bottom()

        # Pista vertical (solo si hay >1 marcha)
        if len(self.gears) > 1:
            p.setPen(QPen(QColor("#1B2A3E"), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx, top), QPointF(cx, bottom))
            p.setPen(QPen(QColor("#05090F"), 2))
            p.drawLine(QPointF(cx, top), QPointF(cx, bottom))

        # Etiquetas, badges de coste y subtítulo UX a la derecha de la pista
        text_x = cx + 24.0
        text_w = max(90.0, self.width() - text_x - 8.0)
        row_h = min(52.0, max(44.0, self._step() - 4.0)) if len(self.gears) > 1 else 52.0
        for i, (_key, label, badge, bcolor, subtitle, _tip) in enumerate(self.gears):
            y = self._y(float(i))
            on = i == self.index

            # Muesca horizontal
            p.setPen(QPen(self.accent if on else QColor("#2A3B52"), 1.5))
            p.drawLine(QPointF(cx + 9, y), QPointF(cx + 17, y))

            # Tarjeta de texto de la marcha
            row_rect = QRectF(text_x - 4, y - row_h / 2.0, text_w + 4, row_h)
            if on:
                bg = QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 28)
                bd = QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 180)
                p.setPen(QPen(bd, 1))
                p.setBrush(bg)
                p.drawRoundedRect(row_rect, 8, 8)
            else:
                p.setPen(QPen(QColor(255, 255, 255, 14), 1))
                p.setBrush(QColor(255, 255, 255, 5))
                p.drawRoundedRect(row_rect, 8, 8)

            top_y = y - row_h / 2.0
            # Badge de coste + proveedor
            f_badge = QFont()
            f_badge.setPointSizeF(6.6)
            f_badge.setBold(True)
            p.setFont(f_badge)
            bc = QColor(bcolor)
            p.setPen(bc)
            p.drawText(QRectF(text_x + 4, top_y + 3, text_w - 8, 12),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       badge)

            # Nombre de la marcha
            clean_lbl = label.split("·", 1)[-1].strip() if "·" in label else label
            f_lbl = QFont()
            f_lbl.setPointSizeF(8.0 if on else 7.4)
            f_lbl.setBold(on)
            p.setFont(f_lbl)
            p.setPen(QColor(COLOR_TEXT_MAIN) if on else QColor(COLOR_TEXT_MUTED))
            elided = p.fontMetrics().elidedText(clean_lbl, Qt.TextElideMode.ElideRight, int(text_w - 10))
            p.drawText(QRectF(text_x + 4, top_y + 15, text_w - 8, 16),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       elided)

            # Subtítulo UX de 1 línea (latencia / capacidades / contexto)
            if subtitle:
                f_sub = QFont()
                f_sub.setPointSizeF(6.5)
                p.setFont(f_sub)
                p.setPen(QColor("#94A3B8") if on else QColor("#64748B"))
                el_sub = p.fontMetrics().elidedText(subtitle, Qt.TextElideMode.ElideRight, int(text_w - 10))
                p.drawText(QRectF(text_x + 4, top_y + 31, text_w - 8, 13),
                           int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                           el_sub)

        # Perilla metálica sobre la pista (a la izquierda, nunca cubre texto)
        ky = self._y(self._pos)
        glow = QRadialGradient(QPointF(cx, ky), 20)
        glow.setColorAt(0.0, QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 120))
        glow.setColorAt(1.0, QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, ky), 20, 20)

        chrome = QRadialGradient(QPointF(cx - 4, ky - 4), 16, QPointF(cx - 6, ky - 7))
        chrome.setColorAt(0.0, QColor("#FFFFFF"))
        chrome.setColorAt(0.45, QColor("#CBD5E1"))
        chrome.setColorAt(1.0, QColor("#334155"))
        p.setPen(QPen(QColor("#05090F"), 1.5))
        p.setBrush(chrome)
        p.drawEllipse(QPointF(cx, ky), 13, 13)
        p.setPen(QPen(self.accent, 2))
        p.setBrush(QColor("#0B1119"))
        p.drawEllipse(QPointF(cx, ky), 7, 7)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent)
        p.drawEllipse(QPointF(cx, ky), 2.5, 2.5)


class LeverCard(QFrame):
    request = pyqtSignal(str, str)
    account_request = pyqtSignal(str, str)

    def __init__(self, agent: str, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.agent = agent
        self.accent = accent
        self._dirty = False
        self._last_active = ""
        self._last_account = ""
        self._acc_busy = False
        self._acc_buttons: dict[str, QPushButton] = {}
        self.setObjectName("leverCard")
        self.setStyleSheet(
            f"#leverCard{{border:1px solid {COLOR_BORDER};border-radius:14px;"
            f"background:{COLOR_CARD};}}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(8)

        head_row = QHBoxLayout()
        head = QLabel(agent.upper())
        f = QFont()
        f.setPointSize(10)
        f.setBold(True)
        head.setFont(f)
        head.setStyleSheet(f"color:{accent};letter-spacing:2px;background:transparent;border:none;")
        head_row.addWidget(head)
        head_row.addStretch(1)
        self.pill = QLabel("—")
        self.pill.setStyleSheet(
            f"color:{COLOR_TEXT_MUTED};font-size:9px;font-weight:800;"
            f"background:#08101A;border:1px solid {COLOR_BORDER};border-radius:5px;padding:2px 6px;"
        )
        head_row.addWidget(self.pill)
        lay.addLayout(head_row)

        self.lever = GearLever(accent)
        self.lever.selected.connect(self._on_selected)
        lay.addWidget(self.lever, 1)

        self.pending = QLabel("—")
        self.pending.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.pending.setWordWrap(True)
        self.pending.setStyleSheet(
            f"color:{COLOR_TEXT_MUTED};font-size:9.5px;background:{COLOR_SURFACE};"
            f"border:1px solid rgba(30,58,95,0.55);border-radius:6px;padding:6px 8px;"
        )
        lay.addWidget(self.pending)

        acc_box = QFrame()
        acc_box.setStyleSheet(
            f"QFrame{{border:1px solid rgba(30,58,95,0.65);border-radius:8px;"
            f"background:{COLOR_SURFACE};}}"
        )
        acc_lay = QVBoxLayout(acc_box)
        acc_lay.setContentsMargins(6, 5, 6, 6)
        acc_lay.setSpacing(4)

        self.acc_label = QLabel("CUENTA OPENCODE GO")
        self.acc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.acc_label.setStyleSheet(
            f"border:none;background:transparent;color:{COLOR_TEXT_MUTED};font-size:8px;letter-spacing:1px;"
        )
        acc_lay.addWidget(self.acc_label)

        if agent == "agy":
            self._acc_row = None
            self.acc_badge = QLabel("Google Pro · proxy :8088")
            self.acc_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.acc_badge.setWordWrap(True)
            self.acc_badge.setStyleSheet(
                f"border:none;background:transparent;color:{COLOR_TEXT_MAIN};font-size:9px;font-weight:600;"
            )
            acc_lay.addWidget(self.acc_badge)
        else:
            self.acc_badge = None
            self._acc_row = QHBoxLayout()
            self._acc_row.setContentsMargins(0, 0, 0, 0)
            self._acc_row.setSpacing(4)
            acc_lay.addLayout(self._acc_row)
        lay.addWidget(acc_box)

        self.btn = QPushButton("APLICAR")
        self.btn.setEnabled(False)
        self.btn.setStyleSheet(
            f"QPushButton{{background:{accent};color:#050B12;font-weight:800;"
            f"border:none;border-radius:8px;padding:7px;letter-spacing:1px;font-size:10px;}}"
            f"QPushButton:disabled{{background:#142030;color:#52657A;}}"
        )
        self.btn.clicked.connect(self._apply)
        lay.addWidget(self.btn)

    @staticmethod
    def _build_tooltip(k: str, g: dict) -> str:
        lbl = g.get("label") or k
        full = f"{g.get('provider','')}/{g.get('model','')}".strip("/")
        sub = g.get("subtitle") or ""
        when = g.get("when_to_use") or ""
        note = g.get("cost_note") or g.get("note") or ""
        parts = [f"<b>{lbl}</b>", f"Modelo: <code>{full}</code>"]
        if sub:
            parts.append(f"Resumen: {sub}")
        if when:
            parts.append(f"Cuándo usarla: {when}")
        if note:
            parts.append(f"Coste/notas: {note}")
        return "<br>".join(parts)

    def set_state(self, spec: dict, row: dict | None, accounts: dict | None = None) -> None:
        raw = (spec.get("gears") or {})
        self._raw_gears = raw
        active = spec.get("active", "")
        active_dep = bool((raw.get(active) or {}).get("deprecated"))
        gears: list[tuple[str, str, str, str, str, str]] = []
        for k, g in raw.items():
            if not k or g.get("deprecated"):
                continue
            badge, bcol = _cost_badge(k, g)
            subtitle = str(g.get("subtitle") or g.get("cost_note") or g.get("note") or "")
            tip = self._build_tooltip(k, g)
            gears.append((k, g.get("label", k), badge, bcol, subtitle, tip))
        if active_dep and active:
            ag = raw.get(active, {})
            badge, bcol = _cost_badge(active, ag)
            gears = [(active, ag.get("label", active) + " ⛔", badge, COLOR_WARNING, "Marcha deprecada", self._build_tooltip(active, ag))] + gears
        if not gears:
            gears = [("", "—", "—", COLOR_TEXT_MUTED, "", "")]
        active = active if active else gears[0][0]
        self._writable = bool(spec.get("writable")) and not active_dep
        self._set_account_state(spec, row, accounts or {})
        if active != self._last_active:
            self._dirty = False
            self._last_active = active
        if self._dirty:
            return
        self.lever.set_gears(gears, active)
        self._pending = active
        target = raw.get(active, {})
        full = f"{target.get('provider','')}/{target.get('model','')}".strip("/")
        when = str(target.get("when_to_use") or target.get("cost_note") or target.get("note") or "")
        ok = bool(row and row.get("match"))
        real = ((row or {}).get("detected") or {}).get("full", "—")
        pill_txt = "OK" if ok else "DRIFT"
        color = COLOR_SUCCESS if ok else COLOR_WARNING
        self.pill.setText(pill_txt)
        self.pill.setStyleSheet(
            f"color:{color};font-size:9px;font-weight:800;"
            f"background:#08101A;border:1px solid {color};border-radius:5px;padding:2px 6px;"
        )
        dep_note = (f"<br><span style='color:{COLOR_WARNING}'>⛔ marcha deprecada</span>") if active_dep else ""
        sync_txt = f"<span style='color:{color}'>{'✓ Sincronizado' if ok else '⚠ Drift: ' + real}</span>"
        when_html = f"<br><span style='color:#CBD5E1'>{when}</span>" if when else ""
        self.pending.setText(
            f"<b style='color:{COLOR_TEXT_MAIN}'>target:</b> {full or '—'} · {sync_txt}{when_html}{dep_note}"
        )
        self.pending.setToolTip(self._build_tooltip(active, target))
        self.btn.setEnabled(False)
        self.btn.setText("SOLO LECTURA" if not self._writable else "APLICAR")
        self.lever.setEnabled(True)

    def _pill_style(self, is_active: bool, status: str) -> str:
        st_col = ACCOUNT_STATUS_COLOR.get(status, COLOR_TEXT_MUTED)
        if is_active:
            return (
                f"QPushButton{{background:{self.accent};color:#050B12;font-weight:800;"
                f"border:1px solid {self.accent};border-radius:6px;padding:4px 2px;font-size:9px;}}"
                f"QPushButton:disabled{{background:{self.accent};color:#050B12;}}"
            )
        border = st_col if status == "expired" else COLOR_BORDER
        return (
            f"QPushButton{{background:#0D1520;color:{COLOR_TEXT_MAIN};font-weight:600;"
            f"border:1px solid {border};border-radius:6px;padding:4px 2px;font-size:9px;}}"
            f"QPushButton:hover{{border-color:{self.accent};background:#142234;}}"
            f"QPushButton:disabled{{background:#111923;color:#5B6B7E;}}"
        )

    def _set_account_state(self, spec: dict, row: dict | None, accounts: dict) -> None:
        if self.agent == "agy":
            px = (row or {}).get("proxy_8088_account") or "—"
            px_meta = accounts.get(px) or {}
            px_email = px_meta.get("email") or ""
            if self.acc_badge is not None:
                self.acc_badge.setText(f"Google Pro · proxy :8088 → {px.upper()}")
                self.acc_badge.setToolTip(
                    f"AGY usa suscripción Google Pro (solo lectura).\n"
                    f"Proxy local :8088 usa actualmente: {px} ({px_email or 'n/a'})"
                )
            return
        if self._acc_row is None:
            return
        current = str(spec.get("opencode_account") or "")
        self._last_account = current
        acc_ok = bool(row.get("account_match", True)) if row else True
        det_acc = (row or {}).get("detected_account") or current or "—"
        det_var = (row or {}).get("detected_secret_var") or "—"

        keys = list(accounts.keys())
        if list(self._acc_buttons.keys()) != keys:
            while self._acc_row.count():
                item = self._acc_row.takeAt(0)
                if item and item.widget():
                    item.widget().deleteLater()
            self._acc_buttons.clear()
            for alias in keys:
                btn = QPushButton(alias.upper())
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _checked=False, a=alias: self._on_account_click(a))
                self._acc_row.addWidget(btn, 1)
                self._acc_buttons[alias] = btn

        if self._acc_busy:
            return

        for alias, btn in self._acc_buttons.items():
            meta = accounts.get(alias) or {}
            st = str(meta.get("status") or "unknown")
            lbl = str(meta.get("label") or alias.upper())
            email = meta.get("email") or "—"
            cutoff = meta.get("billing_cutoff") or "sin fecha de corte"
            is_act = alias == current
            btn.setText(lbl)
            btn.setStyleSheet(self._pill_style(is_act, st))
            btn.setEnabled(bool(getattr(self, "_writable", False)) and not is_act)
            btn.setToolTip(
                f"{lbl} ({st}) · {email}\n"
                f"Variable: {meta.get('secret_var','—')} · Corte: {cutoff}\n"
                + ("Cuenta activa en este agente." if is_act else f"Clic para asignar {lbl} a {self.agent.upper()}")
            )

        st_color = COLOR_SUCCESS if acc_ok else COLOR_WARNING
        st_txt = (f"CUENTA GO · {current.upper()} ✓" if acc_ok and current
                  else f"CUENTA GO · DRIFT ({det_acc})")
        self.acc_label.setText(st_txt)
        self.acc_label.setToolTip(f"SSOT: {current} · real(archivo): {det_acc} ({det_var})")
        self.acc_label.setStyleSheet(
            f"border:none;background:transparent;color:{st_color};font-size:8px;font-weight:700;letter-spacing:1px;"
        )

    def set_account_busy(self, busy: bool, target_alias: str = "") -> None:
        self._acc_busy = busy
        for alias, btn in self._acc_buttons.items():
            if busy:
                btn.setEnabled(False)
                if alias == target_alias:
                    btn.setText("…")

    def _on_account_click(self, alias: str) -> None:
        if self._acc_busy or not getattr(self, "_writable", False):
            return
        if not alias or alias == self._last_account:
            return
        self.set_account_busy(True, alias)
        self.account_request.emit(self.agent, alias)

    def _on_selected(self, key: str) -> None:
        if not getattr(self, "_writable", False):
            return
        self._dirty = True
        self._pending = key
        self.btn.setEnabled(key != self._current_active())
        g = (getattr(self, "_raw_gears", {}) or {}).get(key, {})
        when = str(g.get("when_to_use") or g.get("cost_note") or "")
        full = f"{g.get('provider','')}/{g.get('model','')}".strip("/")
        when_html = f"<br><span style='color:#CBD5E1'>{when}</span>" if when else ""
        self.pending.setText(
            f"<b style='color:{self.accent}'>pendiente:</b> {full or key}{when_html}"
        )
        self.pending.setToolTip(self._build_tooltip(key, g))

    def _current_active(self) -> str:
        return ((_agents(_load_ssot()).get(self.agent) or {}).get("active") or "")

    def _apply(self) -> None:
        if getattr(self, "_writable", False) and self._pending:
            self.btn.setEnabled(False)
            self.btn.setText("CAMBIANDO…")
            self.request.emit(self.agent, self._pending)


class TabHarnessLever(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("tabHarnessLever")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            f"#tabHarnessLever{{background:{COLOR_BG_APP};color:{COLOR_TEXT_MAIN};}}"
            f"QPushButton{{background:{COLOR_CARD};color:{COLOR_TEXT_MAIN};"
            f"border:1px solid {COLOR_BORDER};border-radius:7px;padding:6px 12px;"
            f"font-size:10px;font-weight:700;}}"
            f"QPushButton:hover{{border-color:{COLOR_PRIMARY_CYAN};background:#112036;}}"
        )
        self._worker: QThread | None = None
        self._status_worker: QThread | None = None
        self._threads: set[QThread] = set()
        self._queue: list[tuple[str, str, str]] = []
        self._rows: dict = {}
        self._tel: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("PALANCAS DE CAMBIOS · 4 AGENTES")
        f = QFont()
        f.setPointSize(14)
        f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(f"color:{COLOR_TEXT_MAIN};letter-spacing:1.2px;background:transparent;")
        title_box.addWidget(title)

        self.master = QLabel("—")
        self.master.setStyleSheet(f"color:{COLOR_TEXT_MUTED};font-size:10.5px;background:transparent;")
        title_box.addWidget(self.master)
        head.addLayout(title_box, 1)

        self.dashboard_btn = QPushButton("CONSUMO OPENCODE")
        self.dashboard_btn.setToolTip("Abrir dashboard de consumo OpenCode Go")
        self.dashboard_btn.setStyleSheet(
            f"QPushButton{{background:{COLOR_CARD};color:{COLOR_PRIMARY_CYAN};"
            f"border:1px solid {COLOR_PRIMARY_CYAN};border-radius:7px;padding:6px 12px;"
            f"font-size:10px;font-weight:700;}}"
        )
        self.dashboard_btn.clicked.connect(self._open_dashboard)
        head.addWidget(self.dashboard_btn)

        self.refresh_btn = QPushButton("REFRESCAR")
        self.refresh_btn.clicked.connect(lambda: self._refresh(full=True))
        head.addWidget(self.refresh_btn)
        root.addLayout(head)

        # Barra superior de telemetría viva (bolsa Go + :8088)
        self.telemetry_bar = _TelemetryBar(self)
        root.addWidget(self.telemetry_bar)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        root.addLayout(cards, 1)
        self._cards: dict[str, LeverCard] = {}
        for agent in AGENT_ORDER:
            card = LeverCard(agent, AGENT_ACCENT.get(agent, COLOR_PRIMARY_CYAN))
            card.request.connect(self._on_request)
            card.account_request.connect(self._on_account_request)
            self._cards[agent] = card
            cards.addWidget(card, 1)

        self.status = QLabel("—")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color:{COLOR_TEXT_MUTED};font-size:10px;background:transparent;")
        root.addWidget(self.status)

        self._refresh(full=True)
        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(lambda: self._refresh(full=False))
        self._timer.start()

    def _open_dashboard(self) -> None:
        url = os.environ.get("S31_OPENCODE_DASHBOARD_URL", "https://floydiamarkv-byte.github.io/opencode-consumo/")
        QDesktopServices.openUrl(QUrl(url))

    def _track_thread(self, worker: QThread) -> None:
        self._threads.add(worker)
        worker.finished.connect(lambda w=worker: self._retire_thread(w))

    def _retire_thread(self, worker: QThread) -> None:
        self._threads.discard(worker)
        if self._status_worker is worker:
            self._status_worker = None
        if self._worker is worker:
            self._worker = None
            self._pump_queue()
        worker.deleteLater()

    def _refresh(self, full: bool = False) -> None:
        if full and self._status_worker is None:
            w = _StatusWorker(self)
            self._status_worker = w
            self._track_thread(w)
            w.rows.connect(self._on_rows)
            w.start()
            return
        self._render()

    def _on_rows(self, rows: dict, tel: dict) -> None:
        self._rows = rows or {}
        self._tel = tel or {}
        self.telemetry_bar.update_data(self._tel)
        self._render()

    def shutdown(self) -> None:
        if hasattr(self, "_timer") and self._timer is not None:
            self._timer.stop()
        self._queue.clear()
        for t in list(self._threads):
            t.wait(3000)
        self._threads.clear()
        self._status_worker = None
        self._worker = None

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        if hasattr(self, "_timer") and self._timer is not None:
            self._timer.stop()
        self._queue.clear()
        for t in list(self._threads):
            t.wait(timeout_ms)
        still_running = any(t.isRunning() for t in list(self._threads))
        if not still_running:
            self._threads.clear()
            self._status_worker = None
            self._worker = None
        return not still_running

    def _render(self) -> None:
        doc = _load_ssot()
        agents = _agents(doc)
        accounts = _accounts(doc)
        if not agents:
            self.master.setText("SSOT sin bloque agent_gears: ejecuta SCRIPTS/agent_gear.py")
            return
        tier = doc.get("active_tier") or "—"
        orch_active = ((doc.get("orchestrator_modes") or {}).get("active")) or "—"
        small_m = doc.get("small_model") or "—"
        def_acc = str((doc.get("opencode_accounts") or {}).get("default_account") or "—").upper()
        self.master.setText(
            f"Contrato único: agent_gears · modo {orch_active} · tier {tier} · cuenta Go {def_acc} · small/fallback: {small_m}"
        )
        for agent, card in self._cards.items():
            spec = agents.get(agent)
            if spec:
                card.set_state(spec, self._rows.get(agent), accounts)
            else:
                card.pending.setText("sin marchas en SSOT")
                card.btn.setEnabled(False)
        drift = [a for a, r in self._rows.items()
                 if (not r.get("match")) or (not r.get("account_match", True))]
        self.status.setText(
            ("✓ Todos los agentes alineados con el SSOT." if not drift else "⚠ Drift detectado: " + ", ".join(drift))
            + "  · real=archivo (SSOT → agent_gear.py) · $0.00 fail-closed en /nim/v1"
        )

    def _pump_queue(self) -> None:
        if self._worker is not None or not self._queue:
            return
        kind, agent, target = self._queue.pop(0)
        if kind == "gear":
            self.status.setText(f"Aplicando {agent} → {target}…")
            w = _GearWorker(agent, target, self)
            self._worker = w
            self._track_thread(w)
            w.done.connect(self._on_done)
            w.start()
        elif kind == "account":
            self.status.setText(f"Cambiando cuenta OpenCode Go de {agent} → {target}…")
            w = _AccountWorker(agent, target, self)
            self._worker = w
            self._track_thread(w)
            w.done.connect(self._on_account_done)
            w.start()

    def _on_request(self, agent: str, gear: str) -> None:
        self._queue.append(("gear", agent, gear))
        self._pump_queue()

    def _on_account_request(self, agent: str, account: str) -> None:
        self._queue.append(("account", agent, account))
        self._pump_queue()

    def _on_done(self, code: int, out: str) -> None:
        if code == 0:
            self.status.setText("Marcha aplicada.")
            self._refresh(full=True)
        else:
            QMessageBox.critical(self, "Error al cambiar marcha", out or f"exit {code}")
            self.status.setText("No se aplicó; el SSOT/config no cambió.")
        for card in self._cards.values():
            card.btn.setText("SOLO LECTURA" if not getattr(card, "_writable", False) else "APLICAR")

    def _on_account_done(self, agent: str, account: str, code: int, out: str) -> None:
        card = self._cards.get(agent)
        if card is not None:
            card.set_account_busy(False)
        if code == 0:
            self.status.setText(f"Cuenta OpenCode Go de {agent.upper()} → {account.upper()} aplicada.")
            self._refresh(full=True)
        else:
            QMessageBox.critical(self, "Error al cambiar cuenta OpenCode Go", out or f"exit {code}")
            self.status.setText("No se aplicó la cuenta; el SSOT/config no cambió.")
            self._render()
