#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Palanca de cambios del Harness.
Lee el SSOT (`SCRIPTS/harness_mode.json`) en modo lectura y conmuta SIEMPRE
por la vía autorizada (`SCRIPTS/harness_mode.py use <clave>`), nunca escribiendo
el JSON desde la UI (SSOT_HARNESS.md: un criterio, un dueño).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QThread, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

def _find_scripts() -> Path:
    env_ws = os.environ.get("FLOYDIA_WORKSPACE", "").strip()
    roots = [Path(env_ws)] if env_ws else []
    cur = Path(__file__).resolve()
    for parent in cur.parents:
        roots.append(parent)
    for root in roots:
        cand = root / "SCRIPTS"
        if (cand / "harness_mode.json").is_file():
            return cand
    return Path(__file__).resolve().parents[4] / "SCRIPTS"


SCRIPTS = _find_scripts()
MODE_FILE = SCRIPTS / "harness_mode.json"


def _load_ssot() -> dict:
    try:
        return json.loads(MODE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _modes(d: dict) -> list[dict]:
    cat = ((d.get("orchestrator_modes") or {}).get("catalog") or {})
    out = []
    for key, raw in cat.items():
        out.append({
            "key": key,
            "number": raw.get("number", len(out) + 1),
            "label": raw.get("label", key),
            "orchestrator": raw.get("orchestrator", "—"),
            "architect": raw.get("architect", "—"),
            "visual_qa": raw.get("visual_qa", "—"),
            "fallback": raw.get("fallback", "—"),
            "vision": raw.get("vision") or {},
            "cost": raw.get("cost") or {},
            "requires_human_token": bool(raw.get("requires_human_token")),
        })
    return sorted(out, key=lambda m: m["number"])


class Lever(QWidget):
    """Palanca vertical con detents. No aplica nada: solo emite la selección."""

    selected = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(240, 420)
        self.modes: list[dict] = []
        self.index = 0
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(260)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._dragging = False

    def set_modes(self, modes: list[dict], active: str) -> None:
        self.modes = modes
        keys = [m["key"] for m in modes]
        self.index = keys.index(active) if active in keys else 0
        self._pos = float(self.index)
        self.update()

    def _slot_top(self) -> float:
        return 44.0

    def _slot_bottom(self) -> float:
        return max(self._slot_top() + 1, self.height() - 44.0)

    def _step(self) -> float:
        return (self._slot_bottom() - self._slot_top()) / max(1, len(self.modes) - 1)

    def _y_for(self, pos: float) -> float:
        return self._slot_top() + pos * self._step()

    def _index_at(self, y: float) -> int:
        if not self.modes:
            return 0
        raw = round((y - self._slot_top()) / max(1e-6, self._step()))
        return max(0, min(len(self.modes) - 1, int(raw)))

    def _on_anim(self, value) -> None:
        self._pos = float(value)
        self.update()

    def _animate_to(self, index: int) -> None:
        self.index = index
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(float(index))
        self._anim.start()
        if self.modes:
            self.selected.emit(self.modes[index]["key"])

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self.modes:
            self._dragging = True
            self._animate_to(self._index_at(ev.position().y()))
            ev.accept()

    def mouseMoveEvent(self, ev) -> None:
        if self._dragging and self.modes:
            self._pos = max(0.0, min(len(self.modes) - 1.0,
                                     (ev.position().y() - self._slot_top()) / max(1e-6, self._step())))
            self.update()
            ev.accept()

    def mouseReleaseEvent(self, ev) -> None:
        if self._dragging and self.modes:
            self._dragging = False
            self._animate_to(self._index_at(ev.position().y()))
            ev.accept()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        top, bottom = self._slot_top(), self._slot_bottom()
        cx = 54.0
        dark_theme = self.palette().window().color().lightness() < 128
        ink = QColor("#e8eef6") if dark_theme else QColor("#1c2430")
        muted = QColor("#8fa1b8") if dark_theme else QColor("#4f6076")
        slot_bg = QColor("#1c2430") if dark_theme else QColor("#c3cddb")

        slot = QPainterPath()
        slot.moveTo(cx, top)
        slot.lineTo(cx, bottom)
        p.setPen(QPen(slot_bg, 14, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(slot)
        p.setPen(QPen(QColor("#2c3a4d") if dark_theme else QColor("#9aa9bd"), 3, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx, top), QPointF(cx, bottom))

        for i, m in enumerate(self.modes):
            y = self._y_for(float(i))
            on = i == self.index
            color = QColor("#12a074") if on else (QColor("#5a6b80") if dark_theme else QColor("#93a2b5"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(cx, y), 6 if on else 4, 6 if on else 4)
            p.setPen(ink if on else muted)
            f = QFont(); f.setPointSizeF(9.4 if on else 8.6); f.setBold(on)
            p.setFont(f)
            text = f"{m['number']}. {m['label']}"
            avail = max(60, int(w - (cx + 50) - 14))
            text = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, avail)
            p.drawText(QRectF(cx + 50, y - 12, avail, 24),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)

        ky = self._y_for(self._pos)
        arm = QPainterPath()
        arm.moveTo(cx, ky)
        arm.lineTo(cx + 34, ky)
        p.setPen(QPen(QColor("#6b7d94") if dark_theme else QColor("#5d6f86"),
                      7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(arm)

        grad = QRadialGradient(QPointF(cx, ky), 26, QPointF(cx - 8, ky - 8))
        grad.setColorAt(0.0, QColor("#ffffff"))
        grad.setColorAt(0.45, QColor("#c3cede"))
        grad.setColorAt(1.0, QColor("#4b5a6e"))
        p.setPen(QPen(QColor("#0d131b"), 2))
        p.setBrush(grad)
        p.drawEllipse(QPointF(cx, ky), 24, 24)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#12a074") if self.modes and self.index < len(self.modes) else muted)
        p.drawEllipse(QPointF(cx, ky), 7, 7)


class _Switcher(QThread):
    done = pyqtSignal(int, str)

    def __init__(self, key: str, token: str = "") -> None:
        super().__init__()
        self.key = key
        self.token = token

    def run(self) -> None:
        env = {**os.environ}
        if self.token:
            env["HARNESS_MODE_TOKEN"] = self.token
        try:
            r = subprocess.run(
                [sys.executable, str(SCRIPTS / "harness_mode.py"), "use", self.key],
                capture_output=True, text=True, timeout=60, env=env,
            )
            self.done.emit(r.returncode, (r.stdout + r.stderr).strip())
        except Exception as exc:  # noqa: BLE001
            self.done.emit(1, str(exc))


class TabHarnessLever(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._worker = None
        self._pending = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)

        title = QLabel("PALANCA DE CAMBIOS DEL HARNESS")
        title.setObjectName("h1")
        f = QFont(); f.setPointSize(15); f.setBold(True)
        title.setFont(f)
        root.addWidget(title)

        self.sub = QLabel("—")
        self.sub.setStyleSheet("color:#8fa1b8;")
        root.addWidget(self.sub)

        body = QHBoxLayout()
        root.addLayout(body, 1)

        self.lever = Lever()
        self.lever.selected.connect(self._on_select)
        body.addWidget(self.lever, 3)

        panel = QVBoxLayout()
        body.addLayout(panel, 2)
        self.info = QLabel("—")
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info.setWordWrap(True)
        self.info.setStyleSheet("font-family:monospace; font-size:11px; color:#d6e0ee;")
        panel.addWidget(self.info)

        self.state = QLabel("—")
        self.state.setWordWrap(True)
        panel.addWidget(self.state)

        self.behavior = QLabel("Comportamiento: —")
        self.behavior.setWordWrap(True)
        panel.addWidget(self.behavior)

        self.apply = QPushButton("Aplicar marcha")
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self._apply)
        panel.addWidget(self.apply)

        self.refresh_btn = QPushButton("Refrescar SSOT")
        self.refresh_btn.clicked.connect(self.reload)
        panel.addWidget(self.refresh_btn)
        panel.addStretch(1)

        self.reload()

        self._timer = QTimer(self)
        self._timer.setInterval(5000)
        self._timer.timeout.connect(self.reload)
        self._timer.start()

    def reload(self) -> None:
        dark = self.palette().window().color().lightness() < 128
        ink = "#e8eef6" if dark else "#1c2430"
        muted = "#8fa1b8" if dark else "#4f6076"
        self.sub.setStyleSheet(f"color:{muted};")
        self.info.setStyleSheet(f"font-family:monospace; font-size:10px; color:{ink};")
        d = _load_ssot()
        modes = _modes(d)
        active = ((d.get("orchestrator_modes") or {}).get("active")) or (modes[0]["key"] if modes else "")
        self.lever.set_modes(modes, active)
        self.lever.update()
        tier = d.get("active_tier") or "—"
        pct = d.get("active_tier_pct")
        windows = ((d.get("subscription_pool") or {}).get("shared_windows_usd") or {})
        self.sub.setText(
            f"Activo: {active} · tier {tier}"
            + (f" ({pct}%)" if pct is not None else "")
            + f" · bolsa 5h ${windows.get('5h', '—')} / sem ${windows.get('semanal', '—')} / mes ${windows.get('mensual', '—')}"
        )
        self.state.setText(f"Selección pendiente: {active}")
        self._update_behavior()
        self._pending = active
        self.apply.setEnabled(False)
        self._show_info(active, modes)

    def _update_behavior(self) -> None:
        ws = MODE_FILE.parent.parent
        try:
            ledger = json.loads((ws / ".session" / "token_ledger.json").read_text(encoding="utf-8"))
            spent = float(ledger.get("daily_spend_usd", 0.0))
            reserved = float(ledger.get("reserved_usd", 0.0))
            limit = float(ledger.get("daily_limit_usd", 0.18) or 0.18)
            breaker = ledger.get("breaker_state", "OK")
        except Exception:
            spent = reserved = 0.0; limit = 0.18; breaker = "—"
        last_switch = "—"; blocked = 0
        try:
            for line in (ws / ".session" / "harness_events.jsonl").read_text(encoding="utf-8").splitlines():
                ev = json.loads(line)
                if ev.get("type") == "mode_switch":
                    last_switch = f"{ev.get('from')} → {ev.get('to')} ({ev.get('ts','')[:19]})"
                elif ev.get("type") == "fallback_blocked":
                    blocked += 1
        except Exception:
            pass
        try:
            man = json.loads((ws / "SCRIPTS" / "projection_manifest.json").read_text(encoding="utf-8"))
            proj = f"{len(man.get('files') or {})} proyecciones ({man.get('updated_at','')[:19]})"
        except Exception:
            proj = "sin manifiesto"
        self.behavior.setText(
            f"Comportamiento: última conmutación {last_switch} · fallbacks bloqueados {blocked} · "
            f"gasto ${spent:.4f} + reservado ${reserved:.4f} / ${limit:.2f} ({breaker}) · {proj}"
        )

    def _show_info(self, key: str, modes: list[dict]) -> None:
        m = next((x for x in modes if x["key"] == key), None)
        if not m:
            self.info.setText("Sin catálogo legible en SCRIPTS/harness_mode.json")
            return
        vis = m.get("vision") or {}
        cost = m.get("cost") or {}
        self.info.setText(
            f"modo        {m['key']} ({m['number']})\n"
            f"label       {m['label']}\n"
            f"orchestrator {m['orchestrator']}\n"
            f"architect   {m['architect']}\n"
            f"visual_qa   {m['visual_qa']}\n"
            f"fallback    {m['fallback']}\n"
            f"visión      native={vis.get('native')} reliability={vis.get('reliability')}\n"
            f"coste       factor={cost.get('factor')} tope=${cost.get('monthly_limit_usd')}\n"
            f"token R3    {'SÍ' if m.get('requires_human_token') else 'no'}"
        )

    def _on_select(self, key: str) -> None:
        self._pending = key
        d = _load_ssot()
        active = ((d.get("orchestrator_modes") or {}).get("active")) or ""
        self.state.setText(f"Selección pendiente: {key}  (activo ahora: {active})")
        self.apply.setEnabled(key != active)
        self._show_info(key, _modes(d))

    def _apply(self) -> None:
        key = self._pending
        if not key or self._worker is not None:
            return
        token = ""
        modes = _modes(_load_ssot())
        m = next((x for x in modes if x["key"] == key), None)
        if m and m.get("requires_human_token"):
            from PyQt6.QtWidgets import QInputDialog
            token, ok = QInputDialog.getText(
                self, "Token R3", f"El modo {key} exige token humano (HARNESS_MODE_TOKEN):")
            if not ok or not token.strip():
                return
            token = token.strip()
        self.apply.setEnabled(False)
        self.state.setText(f"Aplicando {key}…")
        self._worker = _Switcher(key, token)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, code: int, out: str) -> None:
        self._worker = None
        if code == 0:
            self.state.setText(f"Marcha aplicada.\n{out}")
            self.reload()
        elif code == 3:
            QMessageBox.warning(self, "Token requerido", out)
            self.state.setText("Rechazado: modo de pago sin token humano.")
        else:
            QMessageBox.critical(self, "Error al conmutar", out)
            self.state.setText("Error al conmutar; el SSOT no cambió.")
