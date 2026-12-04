#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FLOYDIA SUITE 2.0 — Cuatro palancas de cambio (una por agente).

SSOT: SCRIPTS/harness_mode.json -> agent_gears.
La UI solo LEE el SSOT y llama a SCRIPTS/agent_gear.py para proyectar la marcha
elegida. Nunca escribe configs por su cuenta.

Diseño racing de bajo coste: fondo de fibra de carbono cacheado en QPixmap,
animacion SOLO al cambiar de marcha (200 ms) y refresco de estado cada 3 s.
Sin GIFs, sin timers de alta frecuencia.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve, QPointF, QRectF, Qt, QThread, QTimer, QUrl, QVariantAnimation, pyqtSignal,
)
from PyQt6.QtGui import (
    QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

try:  # paleta de la Suite; fallback si el modulo cambia
    from theme import (
        COLOR_BG_DARK, COLOR_BORDER, COLOR_PRIMARY_CYAN, COLOR_PROV_NVIDIA,
        COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    )
except Exception:  # noqa: BLE001
    COLOR_BG_DARK = "#0D1117"
    COLOR_BORDER = "#1E3A5F"
    COLOR_PRIMARY_CYAN = "#00E5FF"
    COLOR_PROV_NVIDIA = "#10B981"
    COLOR_SUCCESS = "#10B981"
    COLOR_TEXT_MAIN = "#F5F8F7"
    COLOR_TEXT_MUTED = "#A8B3C2"
    COLOR_WARNING = "#F59E0B"

AGENT_ORDER = ("agy", "dsh", "opencode", "hermes")
AGENT_ACCENT = {
    "agy": "#A855F7",
    "dsh": "#00E5FF",
    "opencode": "#22C55E",
    "hermes": "#F59E0B",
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
MODE_FILE = SCRIPTS / "harness_mode.json"
GEAR_TOOL = SCRIPTS / "agent_gear.py"


def _load_ssot() -> dict:
    try:
        return json.loads(MODE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _agents(doc: dict) -> dict:
    return ((doc.get("agent_gears") or {}).get("agents") or {})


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


class _GearWorker(QThread):
    done = pyqtSignal(int, str)

    def __init__(self, agent: str, gear: str) -> None:
        super().__init__()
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



class _StatusWorker(QThread):
    """Ejecuta agent_gear status --json fuera del hilo UI (timeout acotado)."""

    rows = pyqtSignal(dict)

    def run(self) -> None:
        self.rows.emit(_detected())

class GearLever(QWidget):
    """Palanca vertical H-pattern. No aplica nada: emite la marcha elegida."""

    selected = pyqtSignal(str)

    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.accent = QColor(accent)
        self.gears: list[tuple[str, str]] = []
        self.index = 0
        self._pos = 0.0
        self._dragging = False
        self._bg: QPixmap | None = None
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setMinimumSize(150, 320)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_gears(self, gears: list[tuple[str, str]], active: str) -> None:
        self.gears = gears
        keys = [k for k, _ in gears]
        self.index = keys.index(active) if active in keys else 0
        self._pos = float(self.index)
        self.update()

    def _top(self) -> float:
        return 46.0

    def _bottom(self) -> float:
        return max(self._top() + 1.0, self.height() - 34.0)

    def _step(self) -> float:
        return (self._bottom() - self._top()) / max(1, len(self.gears) - 1)

    def _y(self, pos: float) -> float:
        return self._top() + pos * self._step()

    def _index_at(self, y: float) -> int:
        if not self.gears:
            return 0
        return max(0, min(len(self.gears) - 1, round((y - self._top()) / max(1e-6, self._step()))))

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
        grad.setColorAt(0.0, QColor("#0b1119"))
        grad.setColorAt(1.0, QColor("#0f1722"))
        p.setPen(QPen(QColor(COLOR_BORDER), 1))
        p.setBrush(grad)
        p.drawRoundedRect(rect, 14, 14)
        p.setPen(QPen(QColor(255, 255, 255, 9), 1))
        step = 13
        for x in range(-self.height(), self.width(), step):
            p.drawLine(x, 0, x + self.height(), self.height())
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

        cx = self.width() / 2.0
        top, bottom = self._top(), self._bottom()
        p.setPen(QPen(QColor("#1b2634"), 12, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, top), QPointF(cx, bottom))
        p.setPen(QPen(QColor("#0a0f16"), 2))
        p.drawLine(QPointF(cx, top), QPointF(cx, bottom))

        for i, (_key, label) in enumerate(self.gears):
            y = self._y(float(i))
            on = i == self.index
            p.setPen(QPen(QColor(255, 255, 255, 30), 1))
            p.drawLine(QPointF(cx - 22, y), QPointF(cx - 8, y))
            p.drawLine(QPointF(cx + 8, y), QPointF(cx + 22, y))
            f = QFont()
            f.setPointSizeF(7.6 if on else 7.0)
            f.setBold(on)
            p.setFont(f)
            p.setPen(self.accent if on else QColor(COLOR_TEXT_MUTED))
            text = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight,
                                              int(self.width() - 20))
            p.drawText(QRectF(8, y - 20, self.width() - 16, 12),
                       int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), text)
            p.setPen(QColor(255, 255, 255, 70))
            g = QFont()
            g.setPointSizeF(6.0)
            p.setFont(g)
            p.drawText(QRectF(cx + 16, y - 6, 14, 12),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       str(i + 1))

        ky = self._y(self._pos)
        glow = QRadialGradient(QPointF(cx, ky), 30)
        glow.setColorAt(0.0, QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 110))
        glow.setColorAt(1.0, QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, ky), 30, 30)

        chrome = QRadialGradient(QPointF(cx - 7, ky - 8), 30, QPointF(cx - 12, ky - 14))
        chrome.setColorAt(0.0, QColor("#ffffff"))
        chrome.setColorAt(0.42, QColor("#c8d3e0"))
        chrome.setColorAt(1.0, QColor("#3d4a5c"))
        p.setPen(QPen(QColor("#080c11"), 2))
        p.setBrush(chrome)
        p.drawEllipse(QPointF(cx, ky), 22, 22)
        p.setPen(QPen(self.accent, 2))
        p.setBrush(QColor(11, 17, 25))
        p.drawEllipse(QPointF(cx, ky), 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent)
        p.drawEllipse(QPointF(cx, ky), 4, 4)


class LeverCard(QFrame):
    request = pyqtSignal(str, str)

    def __init__(self, agent: str, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.agent = agent
        self.accent = accent
        self._dirty = False
        self._last_active = ""
        self.setObjectName("leverCard")
        self.setStyleSheet(
            f"#leverCard{{border:1px solid {COLOR_BORDER};border-radius:16px;"
            f"background:rgba(10,16,24,0.55);}}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 10, 8, 10)
        lay.setSpacing(6)

        head = QLabel(agent.upper())
        f = QFont(); f.setPointSize(9); f.setBold(True)
        head.setFont(f)
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.setStyleSheet(f"color:{accent};letter-spacing:2px;")
        lay.addWidget(head)

        self.lever = GearLever(accent)
        self.lever.selected.connect(self._on_selected)
        lay.addWidget(self.lever, 1)

        self.pending = QLabel("—")
        self.pending.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pending.setWordWrap(True)
        self.pending.setStyleSheet(f"color:{COLOR_TEXT_MUTED};font-size:10px;")
        lay.addWidget(self.pending)

        self.btn = QPushButton("APLICAR")
        self.btn.setEnabled(False)
        self.btn.setStyleSheet(
            f"QPushButton{{background:{accent};color:#071018;font-weight:800;"
            f"border:none;border-radius:8px;padding:7px;letter-spacing:1px;}}"
            f"QPushButton:disabled{{background:#1b2531;color:#5b6b7e;}}"
        )
        self.btn.clicked.connect(self._apply)
        lay.addWidget(self.btn)

    def set_state(self, spec: dict, row: dict | None) -> None:
        raw = (spec.get("gears") or {})
        active = spec.get("active", "")
        active_dep = bool((raw.get(active) or {}).get("deprecated"))
        gears = [(k, g.get("label", k)) for k, g in raw.items()
                 if not g.get("deprecated") and k]
        if active_dep and active:
            gears = [(active, raw.get(active, {}).get("label", active) + " ⛔ DEPRECADO")] + gears
        if not gears:
            gears = [("", "—")]
        active = active if active else gears[0][0]
        self._writable = bool(spec.get("writable")) and not active_dep
        if active != self._last_active:
            self._dirty = False
            self._last_active = active
        if self._dirty:
            # No pisar la seleccion del operador mientras el refresco automatico corre.
            return
        self.lever.set_gears(gears, active)
        self._pending = active
        target = (spec.get("gears") or {}).get(active, {})
        full = f"{target.get('provider','')}/{target.get('model','')}".strip("/")
        ok = bool(row and row.get("match"))
        real = ((row or {}).get("detected") or {}).get("full", "—")
        pill = "OK" if ok else "DRIFT"
        color = COLOR_SUCCESS if ok else COLOR_WARNING
        dep_note = ("<br><span style='color:%s'>⛔ marcha deprecada: solo rollback (CLI --allow-deprecated)</span>"
                    % COLOR_WARNING) if active_dep else ""
        self.pending.setText(
            f"<span style='color:{color};font-weight:700'>{pill}</span> · {active}<br>"
            f"<span style='font-size:9px'>{full or '—'}<br>real(archivo): {real}{dep_note}</span>"
        )
        self.btn.setEnabled(False)
        self.btn.setText("SOLO LECTURA" if not self._writable else "APLICAR")
        self.lever.setEnabled(True)

    def _on_selected(self, key: str) -> None:
        if not getattr(self, "_writable", False):
            return
        self._dirty = True
        self._pending = key
        self.btn.setEnabled(key != self._current_active())
        self.pending.setText(f"pendiente: <b>{key}</b>")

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
        self._worker = None
        self._status_worker = None
        self._rows: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = QLabel("PALANCAS DE CAMBIOS · 4 AGENTES")
        f = QFont(); f.setPointSize(15); f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(f"color:{COLOR_TEXT_MAIN};letter-spacing:1px;")
        root.addWidget(title)

        self.master = QLabel("—")
        self.master.setStyleSheet(f"color:{COLOR_TEXT_MUTED};")
        root.addWidget(self.master)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        root.addLayout(cards, 1)
        self._cards: dict[str, LeverCard] = {}
        for agent in AGENT_ORDER:
            card = LeverCard(agent, AGENT_ACCENT.get(agent, COLOR_PRIMARY_CYAN))
            card.request.connect(self._on_request)
            self._cards[agent] = card
            cards.addWidget(card, 1)

        bottom = QHBoxLayout()
        self.status = QLabel("—")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color:{COLOR_TEXT_MUTED};font-size:11px;")
        bottom.addWidget(self.status, 1)
        self.dashboard_btn = QPushButton("📊 CONSUMO OPENCODE")
        self.dashboard_btn.setToolTip("Abrir dashboard de consumo OpenCode Go")
        self.dashboard_btn.setStyleSheet(f"border-color:{COLOR_PRIMARY_CYAN};color:{COLOR_PRIMARY_CYAN};")
        self.dashboard_btn.clicked.connect(self._open_dashboard)
        bottom.addWidget(self.dashboard_btn)
        self.refresh_btn = QPushButton("REFRESCAR SSOT")
        self.refresh_btn.clicked.connect(lambda: self._refresh(full=True))
        bottom.addWidget(self.refresh_btn)
        root.addLayout(bottom)

        self._refresh(full=True)
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(lambda: self._refresh(full=False))
        self._timer.start()

    def _open_dashboard(self) -> None:
        url = os.environ.get("S31_OPENCODE_DASHBOARD_URL", "https://floydiamarkv-byte.github.io/opencode-consumo/")
        QDesktopServices.openUrl(QUrl(url))

    def _refresh(self, full: bool = False) -> None:
        if full and self._status_worker is None:
            self._status_worker = _StatusWorker(self)
            self._status_worker.rows.connect(self._on_rows)
            self._status_worker.start()
            return
        self._render()

    def _on_rows(self, rows: dict) -> None:
        self._rows = rows or {}
        self._status_worker = None
        self._render()

    def shutdown(self) -> None:
        if self._status_worker is not None:
            self._status_worker.wait(3000)
            self._status_worker = None

    def _render(self) -> None:
        doc = _load_ssot()
        agents = _agents(doc)
        if not agents:
            self.master.setText("SSOT sin bloque agent_gears: ejecuta SCRIPTS/agent_gear.py")
            return
        mode = doc.get("mode_name") or doc.get("mode")
        tier = doc.get("active_tier") or "—"
        win = ((doc.get("subscription_pool") or {}).get("shared_windows_usd") or {})
        self.master.setText(
            f"modo global {mode} · tier {tier} · bolsa 5h ${win.get('5h','—')} / "
            f"sem ${win.get('semanal','—')} / mes ${win.get('mensual','—')}"
        )
        for agent, card in self._cards.items():
            spec = agents.get(agent)
            if spec:
                card.set_state(spec, self._rows.get(agent))
            else:
                card.pending.setText("sin marchas en SSOT")
                card.btn.setEnabled(False)
        drift = [a for a, r in self._rows.items() if not r.get("match")]
        self.status.setText(
            ("Todo alineado." if not drift else "Drift: " + ", ".join(drift))
            + "  · real=archivo (runtime requiere sonda C1: agent_gear status --live)"
        )

    def _on_request(self, agent: str, gear: str) -> None:
        if self._worker is not None:
            return
        self.status.setText(f"Aplicando {agent} → {gear}…")
        self._worker = _GearWorker(agent, gear)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, code: int, out: str) -> None:
        self._worker = None
        if code == 0:
            self.status.setText("Marcha aplicada.")
            self._refresh(full=True)
        else:
            QMessageBox.critical(self, "Error al cambiar marcha", out or f"exit {code}")
            self.status.setText("No se aplicó; el SSOT/config no cambió.")
        for card in self._cards.values():
            card.btn.setText("SOLO LECTURA" if not getattr(card, "_writable", False) else "APLICAR")
