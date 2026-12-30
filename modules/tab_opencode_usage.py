#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña: Consumo OpenCode Go (3 Cuentas & Bolsa Compartida)
Solo lectura: consulta GET https://opencode.ai/zen/go/v1/usage por cada cuenta
registrada en SCRIPTS/harness_mode.json -> opencode_accounts.accounts, el estado
efectivo en http://127.0.0.1:8088/health y el histórico en
memory-bank/events/opencode_go_usage.jsonl.
Gráficos nativos con QPainter (cero dependencias externas adicionales).
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from modules._paths import ensure_scripts_on_path, find_workspace_root, resolve_env_line
from modules.state_store import sanitize_sensitive_text
from theme import (
    COLOR_BG_DARK, COLOR_BORDER, COLOR_DANGER, COLOR_PRIMARY_CYAN,
    COLOR_SUCCESS, COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, COLOR_WARNING,
    CancellableThread, is_worker_running, stop_worker,
)

OPENCODE_USAGE_URL = "https://opencode.ai/zen/go/v1/usage"
PROXY_HEALTH_URL = "http://127.0.0.1:8088/health"
AUTO_REFRESH_MS = 30000

DEFAULT_CAPS_USD: Dict[str, float] = {
    "rolling": 12.0,
    "weekly": 30.0,
    "monthly": 60.0,
}
DEFAULT_THRESHOLDS: Dict[str, float] = {
    "aviso": 0.80,
    "crit": 0.95,
}
WINDOW_META: Tuple[Tuple[str, str, str], ...] = (
    ("rolling", "5h", "#38BDF8"),
    ("weekly", "Semanal", "#A78BFA"),
    ("monthly", "Mensual", "#00E5FF"),
)


def _resolve_harness_mode_path(workspace_root: Optional[str] = None) -> Path:
    ws = Path(workspace_root or find_workspace_root())
    return ws / "SCRIPTS" / "harness_mode.json"


def _resolve_billing_matrix_path(workspace_root: Optional[str] = None) -> Path:
    ws = Path(workspace_root or find_workspace_root())
    return ws / "SCRIPTS" / "harness_billing_matrix.json"


def _resolve_usage_jsonl_path(workspace_root: Optional[str] = None) -> Path:
    ws = Path(workspace_root or find_workspace_root())
    return ws / "memory-bank" / "events" / "opencode_go_usage.jsonl"


def mask_email(email: str) -> str:
    """Enmascara correos electrónicos para no exponer identidades completas en la UI."""
    s = str(email or "").strip()
    if "@" not in s:
        return s or "—"
    local, dom = s.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else (local[:1] or "*")
    return f"{prefix}***@{dom}"


def _format_reset_short(iso_ts: Optional[str]) -> str:
    s = str(iso_ts or "").strip()
    if not s:
        return "—"
    try:
        dt_obj = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt_obj.strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return s[:16]


def load_env_map_safe(workspace_root: Optional[str] = None) -> Dict[str, str]:
    """Carga variables de entorno vía SSOT env_loader sin imprimir ni exponer valores."""
    merged: Dict[str, str] = {}
    ensure_scripts_on_path()
    try:
        from env_loader import load_env  # type: ignore

        loaded = load_env()
        if isinstance(loaded, dict):
            for k, v in loaded.items():
                if k and str(v).strip():
                    merged[str(k)] = str(v).strip()
    except Exception:
        pass

    if not merged:
        ws = Path(workspace_root or find_workspace_root())
        env_file = ws / ".env"
        if env_file.is_file():
            parse_line = resolve_env_line()
            try:
                for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    k, v = parse_line(raw)
                    if k and str(v).strip():
                        merged[k] = str(v).strip()
            except OSError:
                pass

    for k, v in os.environ.items():
        if "OPENCODE" in k.upper() and str(v).strip() and k not in merged:
            merged[k] = str(v).strip()
    return merged


def _read_json_safe(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_budget_policy(
    harness_path: Optional[str] = None,
    matrix_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Lee topes de bolsa compartida y umbrales de alerta desde el SSOT."""
    hm = _read_json_safe(Path(harness_path) if harness_path else _resolve_harness_mode_path())
    mx = _read_json_safe(Path(matrix_path) if matrix_path else _resolve_billing_matrix_path())

    sub = hm.get("subscription_pool") or {}
    sw = sub.get("shared_windows_usd") or {}
    caps = {
        "rolling": float(sw.get("5h") or DEFAULT_CAPS_USD["rolling"]),
        "weekly": float(sw.get("semanal") or DEFAULT_CAPS_USD["weekly"]),
        "monthly": float(sw.get("mensual") or DEFAULT_CAPS_USD["monthly"]),
    }

    spb = mx.get("shared_pool_budget") or {}
    pol = sub.get("politica_alertas") or {}
    aviso = float(
        spb.get("soft_throttle_threshold_pct")
        or pol.get("umbral_aviso")
        or DEFAULT_THRESHOLDS["aviso"]
    )
    crit = float(
        spb.get("hard_stop_non_critical_pct")
        or pol.get("umbral_crit")
        or DEFAULT_THRESHOLDS["crit"]
    )
    return {
        "caps_usd": caps,
        "aviso": aviso,
        "crit": crit,
        "monthly_flat_cost_usd": float(sub.get("monthly_flat_cost_usd") or 10.0),
    }


def load_opencode_accounts_catalog(harness_path: Optional[str] = None) -> Dict[str, Any]:
    """Lee el catálogo de cuentas OpenCode Go y asignaciones de palanca desde el SSOT."""
    hm = _read_json_safe(Path(harness_path) if harness_path else _resolve_harness_mode_path())
    oc = hm.get("opencode_accounts") or {}
    default_account = str(oc.get("default_account") or "")
    proxy_declared = str(oc.get("proxy_8088_account") or "auto")

    agent_accounts: Dict[str, str] = {}
    agents_cfg = ((hm.get("agent_gears") or {}).get("agents")) or {}
    if isinstance(agents_cfg, dict):
        for ag_name, spec in agents_cfg.items():
            if isinstance(spec, dict):
                acc = str(spec.get("opencode_account") or "").strip()
                if acc:
                    agent_accounts[str(ag_name)] = acc

    raw_accounts = oc.get("accounts") or {}
    accounts: List[Dict[str, Any]] = []
    if isinstance(raw_accounts, dict):
        for alias, meta in raw_accounts.items():
            if not isinstance(meta, dict):
                continue
            legacy = meta.get("legacy_vars") or []
            if not isinstance(legacy, list):
                legacy = []
            reason = sanitize_sensitive_text(str(meta.get("expired_reason") or "")).strip()
            if len(reason) > 120:
                reason = reason[:117] + "..."
            accounts.append({
                "alias": str(alias),
                "label": str(meta.get("label") or str(alias).upper()),
                "email_masked": mask_email(str(meta.get("email") or "")),
                "secret_var": str(meta.get("secret_var") or ""),
                "legacy_vars": [str(x) for x in legacy if str(x).strip()],
                "ssot_status": str(meta.get("status") or "unknown"),
                "expired_reason": reason,
            })

    return {
        "default_account": default_account,
        "proxy_8088_account": proxy_declared,
        "agent_accounts": agent_accounts,
        "accounts": accounts,
    }


def fetch_proxy_opencode_health(url: str = PROXY_HEALTH_URL, timeout: float = 1.5) -> Dict[str, Any]:
    """Consulta /health del proxy local :8088 para identificar la cuenta Go efectiva."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            return data
    except Exception as exc:
        return {"status": "offline", "error": sanitize_sensitive_text(str(exc)), "opencode_go": {}}
    return {"status": "offline", "error": "invalid_payload", "opencode_go": {}}


def classify_pct(pct: float, aviso: float = 0.80, crit: float = 0.95) -> str:
    """Clasifica el porcentaje consumido según los umbrales de la bolsa compartida."""
    val = float(pct or 0.0)
    if val >= crit * 100.0:
        return "CRIT"
    if val >= aviso * 100.0:
        return "AVISO"
    return "OK"


def _resolve_secret_for_account(
    account_meta: Dict[str, Any],
    env_map: Dict[str, str],
) -> Tuple[str, str]:
    """Retorna (nombre_variable, valor_secreto) sin exponer nunca el valor en la UI."""
    candidates: List[str] = []
    primary = str(account_meta.get("secret_var") or "").strip()
    if primary:
        candidates.append(primary)
    for lv in account_meta.get("legacy_vars") or []:
        lv_s = str(lv).strip()
        if lv_s and lv_s not in candidates:
            candidates.append(lv_s)
    for var_name in candidates:
        val = str(env_map.get(var_name) or "").strip()
        if val:
            return var_name, val
    return primary or "—", ""


def fetch_account_usage(
    account_meta: Dict[str, Any],
    env_map: Dict[str, str],
    budget: Dict[str, Any],
    timeout: float = 2.5,
) -> Dict[str, Any]:
    """Consulta el endpoint real /zen/go/v1/usage para una cuenta OpenCode Go."""
    caps = budget.get("caps_usd") or DEFAULT_CAPS_USD
    aviso = float(budget.get("aviso") or DEFAULT_THRESHOLDS["aviso"])
    crit = float(budget.get("crit") or DEFAULT_THRESHOLDS["crit"])

    var_name, key = _resolve_secret_for_account(account_meta, env_map)
    base: Dict[str, Any] = {
        "alias": str(account_meta.get("alias") or "?"),
        "label": str(account_meta.get("label") or "?"),
        "email_masked": str(account_meta.get("email_masked") or "—"),
        "secret_var": var_name,
        "ssot_status": str(account_meta.get("ssot_status") or "unknown"),
        "windows": {},
        "max_pct": 0.0,
        "http_code": None,
        "status": "NO_KEY",
        "note": "",
    }
    if not key:
        base["note"] = f"Variable {var_name} ausente en entorno"
        return base

    req = urllib.request.Request(
        OPENCODE_USAGE_URL,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "floydia-suite/2.0 (opencode-usage-monitor)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            base["http_code"] = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        base["http_code"] = code
        if code == 403:
            base["status"] = "EXPIRED_403"
            expired_note = str(account_meta.get("expired_reason") or "").strip()
            base["note"] = expired_note or "Suscripción Go expirada / EntitlementError (403)"
        elif code == 401:
            base["status"] = "AUTH_401"
            base["note"] = "Credencial rechazada (401)"
        else:
            base["status"] = "OFFLINE"
            base["note"] = sanitize_sensitive_text(f"HTTP {code} en consulta de cuota")
        return base
    except Exception as exc:
        err_txt = sanitize_sensitive_text(f"{type(exc).__name__}: {exc}")
        if key:
            err_txt = err_txt.replace(key, "[REDACTED]")
        base["status"] = "OFFLINE"
        base["note"] = err_txt[:110]
        return base

    usage = (payload.get("usage") if isinstance(payload, dict) else None) or {}
    windows_out: Dict[str, Dict[str, Any]] = {}
    worst = "OK"
    order = {"OK": 0, "AVISO": 1, "CRIT": 2}
    max_pct = 0.0
    for win_key, win_label, _color in WINDOW_META:
        w_raw = usage.get(win_key) if isinstance(usage, dict) else None
        w_raw = w_raw if isinstance(w_raw, dict) else {}
        pct = max(0.0, float(w_raw.get("percent") or 0.0))
        cap = float(caps.get(win_key) or DEFAULT_CAPS_USD[win_key])
        used_usd = round(cap * (pct / 100.0), 2)
        rem_usd = round(max(0.0, cap - used_usd), 2)
        st = classify_pct(pct, aviso=aviso, crit=crit)
        if order[st] > order[worst]:
            worst = st
        if pct > max_pct:
            max_pct = pct
        windows_out[win_key] = {
            "label": win_label,
            "percent": round(pct, 2),
            "used_usd": used_usd,
            "limit_usd": round(cap, 2),
            "remaining_usd": rem_usd,
            "resets_at": w_raw.get("resetsAt") or w_raw.get("resets_at"),
            "status": st,
        }

    base["windows"] = windows_out
    base["max_pct"] = round(max_pct, 2)
    base["status"] = worst
    base["note"] = "Cuota en vivo (bolsa compartida)"
    return base


def load_opencode_usage_history(
    jsonl_path: Optional[str] = None,
    days: Optional[int] = 14,
    today_utc: Optional[_dt.date] = None,
) -> Dict[str, Any]:
    """Lee memory-bank/events/opencode_go_usage.jsonl tolerando líneas corruptas."""
    path = Path(jsonl_path) if jsonl_path else _resolve_usage_jsonl_path()
    ref_today = today_utc or _dt.datetime.now(_dt.timezone.utc).date()
    cutoff_day: Optional[str] = None
    if days is not None and days > 0:
        cutoff_day = (ref_today - _dt.timedelta(days=days - 1)).isoformat()

    bad_lines = 0
    total_samples = 0
    by_day: Dict[str, Dict[str, float]] = {}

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

                    ts = str(rec.get("fetched_at") or rec.get("timestamp") or "").strip()
                    day = ts[:10] if len(ts) >= 10 else ""
                    if not day or (cutoff_day and day < cutoff_day):
                        continue

                    win_list = rec.get("windows")
                    if not isinstance(win_list, list):
                        bad_lines += 1
                        continue

                    vals = {"rolling": 0.0, "weekly": 0.0, "monthly": 0.0}
                    for w in win_list:
                        if not isinstance(w, dict):
                            continue
                        wk = str(w.get("window") or "")
                        if wk in vals:
                            vals[wk] = max(0.0, float(w.get("percent") or 0.0))

                    entry = by_day.setdefault(
                        day,
                        {"rolling": 0.0, "weekly": 0.0, "monthly": 0.0, "samples": 0.0},
                    )
                    entry["rolling"] = max(entry["rolling"], vals["rolling"])
                    entry["weekly"] = max(entry["weekly"], vals["weekly"])
                    entry["monthly"] = max(entry["monthly"], vals["monthly"])
                    entry["samples"] += 1.0
                    total_samples += 1
        except OSError:
            pass

    series: List[Tuple[str, float, float, float, int]] = [
        (
            d,
            round(by_day[d]["rolling"], 1),
            round(by_day[d]["weekly"], 1),
            round(by_day[d]["monthly"], 1),
            int(by_day[d]["samples"]),
        )
        for d in sorted(by_day.keys())
    ]

    return {
        "path": str(path),
        "days": days,
        "total_samples": total_samples,
        "bad_lines": bad_lines,
        "series": series,
    }


class AccountsQuotaChartWidget(QWidget):
    """Gráfico nativo QPainter de barras agrupadas (3 cuentas × 3 ventanas 0–100%)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._accounts: List[Dict[str, Any]] = []
        self._aviso_pct: float = 80.0
        self._crit_pct: float = 95.0
        self._hitboxes: List[Tuple[QRectF, str]] = []
        self.setMinimumHeight(230)
        self.setMouseTracking(True)

    def set_data(
        self,
        accounts: List[Dict[str, Any]],
        aviso: float = 0.80,
        crit: float = 0.95,
    ) -> None:
        self._accounts = list(accounts or [])
        self._aviso_pct = max(0.0, min(100.0, float(aviso) * 100.0))
        self._crit_pct = max(0.0, min(100.0, float(crit) * 100.0))
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        for rect, tip in self._hitboxes:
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

        self._hitboxes = []
        pad_l, pad_r, pad_t, pad_b = 46, 18, 36, 40
        plot_w = max(10, w - pad_l - pad_r)
        plot_h = max(10, h - pad_t - pad_b)

        p.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        p.setPen(QColor(COLOR_TEXT_MAIN))
        p.drawText(14, 20, "⚡ Cuota por cuenta OpenCode Go (5h / Semanal / Mensual)")

        # Leyenda compacta
        lx = w - 210
        p.setFont(QFont("Inter", 8))
        for _wk, wlbl, col_hex in WINDOW_META:
            p.fillRect(QRectF(lx, 11, 10, 10), QColor(col_hex))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(int(lx + 14), 20, wlbl)
            lx += 66

        if not self._accounts:
            p.setFont(QFont("Inter", 10))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Sin cuentas OpenCode Go configuradas")
            return

        # Guías de 0%, 50%, 100% + umbrales aviso/crit
        p.setFont(QFont("Inter", 8))
        for pct_line in (0.0, 50.0, 100.0):
            y = pad_t + plot_h * (1.0 - pct_line / 100.0)
            p.setPen(QPen(QColor("#243238"), 1, Qt.PenStyle.DashLine))
            p.drawLine(pad_l, int(y), w - pad_r, int(y))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(
                QRectF(4, y - 8, pad_l - 10, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{int(pct_line)}%",
            )

        for thresh, tcol in ((self._aviso_pct, COLOR_WARNING), (self._crit_pct, COLOR_DANGER)):
            y = pad_t + plot_h * (1.0 - thresh / 100.0)
            p.setPen(QPen(QColor(tcol), 1, Qt.PenStyle.DotLine))
            p.drawLine(pad_l, int(y), w - pad_r, int(y))

        n = len(self._accounts)
        group_w = plot_w / float(max(1, n))
        bar_gap = 6.0
        usable_w = max(24.0, group_w * 0.68)
        bar_w = max(8.0, min(32.0, (usable_w - 2 * bar_gap) / 3.0))
        total_bars_w = 3 * bar_w + 2 * bar_gap

        for idx, acc in enumerate(self._accounts):
            gx = pad_l + idx * group_w + (group_w - total_bars_w) / 2.0
            status = str(acc.get("status") or "OFFLINE")
            label = str(acc.get("label") or acc.get("alias") or "?")
            wins = acc.get("windows") or {}

            if status in ("EXPIRED_403", "AUTH_401", "NO_KEY", "OFFLINE"):
                box_rect = QRectF(gx - 6, pad_t + plot_h * 0.35, total_bars_w + 12, plot_h * 0.32)
                bcol = COLOR_DANGER if status in ("EXPIRED_403", "AUTH_401") else COLOR_WARNING
                p.setPen(QPen(QColor(bcol), 1, Qt.PenStyle.DashLine))
                p.fillRect(box_rect, QColor(24, 36, 40, 200))
                p.drawRect(box_rect)
                short_st = {
                    "EXPIRED_403": "EXPIRADA 403",
                    "AUTH_401": "AUTH 401",
                    "NO_KEY": "SIN KEY",
                    "OFFLINE": "OFFLINE",
                }.get(status, status)
                p.setPen(QColor(bcol))
                p.setFont(QFont("Inter", 8, QFont.Weight.Bold))
                p.drawText(box_rect, Qt.AlignmentFlag.AlignCenter, short_st)
                tip = f"{label} ({acc.get('email_masked', '—')})\nEstado: {short_st}\n{acc.get('note', '')}"
                self._hitboxes.append((QRectF(gx - 8, pad_t, total_bars_w + 16, plot_h), tip))
            else:
                for b_idx, (wk, wlbl, default_hex) in enumerate(WINDOW_META):
                    winfo = wins.get(wk) or {}
                    pct = max(0.0, min(100.0, float(winfo.get("percent") or 0.0)))
                    bh = (pct / 100.0) * plot_h
                    bx = gx + b_idx * (bar_w + bar_gap)
                    by = pad_t + plot_h - bh
                    wst = str(winfo.get("status") or "OK")
                    bar_col = COLOR_DANGER if wst == "CRIT" else (COLOR_WARNING if wst == "AVISO" else default_hex)
                    p.fillRect(QRectF(bx, by, bar_w, max(2.0 if pct > 0 else 1.0, bh)), QColor(bar_col))
                    p.setFont(QFont("Inter", 7))
                    p.setPen(QColor(COLOR_TEXT_MAIN))
                    p.drawText(
                        QRectF(bx - 6, max(pad_t - 12, by - 14), bar_w + 12, 13),
                        Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                        f"{pct:.0f}%",
                    )
                    tip = (
                        f"{label} · {wlbl}\n"
                        f"Uso: {pct:.1f}% (${winfo.get('used_usd', 0):.2f} / ${winfo.get('limit_usd', 0):.2f})\n"
                        f"Restante: ${winfo.get('remaining_usd', 0):.2f}\n"
                        f"Reset: {_format_reset_short(winfo.get('resets_at'))}"
                    )
                    self._hitboxes.append((QRectF(bx - 2, pad_t, bar_w + 4, plot_h), tip))

            # Etiqueta inferior de cuenta
            p.setFont(QFont("Inter", 9, QFont.Weight.Bold))
            p.setPen(QColor(COLOR_PRIMARY_CYAN if acc.get("is_effective") else COLOR_TEXT_MAIN))
            suffix = " ★" if acc.get("is_effective") else ""
            p.drawText(
                QRectF(pad_l + idx * group_w, pad_t + plot_h + 8, group_w, 18),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                f"{label}{suffix}",
            )
            p.setFont(QFont("Inter", 7))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(
                QRectF(pad_l + idx * group_w, pad_t + plot_h + 23, group_w, 14),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                str(acc.get("email_masked") or ""),
            )


class UsageHistoryChartWidget(QWidget):
    """Gráfico nativo QPainter de evolución histórica (%) desde opencode_go_usage.jsonl."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._series: List[Tuple[str, float, float, float, int]] = []
        self._mode: str = "all"
        self._aviso_pct: float = 80.0
        self._crit_pct: float = 95.0
        self._hitboxes: List[Tuple[QRectF, str]] = []
        self.setMinimumHeight(230)
        self.setMouseTracking(True)

    def set_data(
        self,
        series: List[Tuple[str, float, float, float, int]],
        mode: str = "all",
        aviso: float = 0.80,
        crit: float = 0.95,
    ) -> None:
        self._series = list(series or [])
        self._mode = mode if mode in ("all", "monthly", "weekly", "rolling") else "all"
        self._aviso_pct = max(0.0, min(100.0, float(aviso) * 100.0))
        self._crit_pct = max(0.0, min(100.0, float(crit) * 100.0))
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        for rect, tip in self._hitboxes:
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

        self._hitboxes = []
        pad_l, pad_r, pad_t, pad_b = 46, 18, 36, 36
        plot_w = max(10, w - pad_l - pad_r)
        plot_h = max(10, h - pad_t - pad_b)

        p.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        p.setPen(QColor(COLOR_TEXT_MAIN))
        p.drawText(14, 20, "📈 Evolución diaria OpenCode Go (% bolsa)")

        if not self._series:
            p.setFont(QFont("Inter", 10))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Sin muestras históricas en el rango")
            return

        p.setFont(QFont("Inter", 8))
        for pct_line in (0.0, 50.0, 100.0):
            y = pad_t + plot_h * (1.0 - pct_line / 100.0)
            p.setPen(QPen(QColor("#243238"), 1, Qt.PenStyle.DashLine))
            p.drawLine(pad_l, int(y), w - pad_r, int(y))
            p.setPen(QColor(COLOR_TEXT_MUTED))
            p.drawText(
                QRectF(4, y - 8, pad_l - 10, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{int(pct_line)}%",
            )
        for thresh, tcol in ((self._aviso_pct, COLOR_WARNING), (self._crit_pct, COLOR_DANGER)):
            y = pad_t + plot_h * (1.0 - thresh / 100.0)
            p.setPen(QPen(QColor(tcol), 1, Qt.PenStyle.DotLine))
            p.drawLine(pad_l, int(y), w - pad_r, int(y))

        n = len(self._series)
        step_x = plot_w / float(max(1, n - 1)) if n > 1 else 0.0

        def _x_at(i: int) -> float:
            return pad_l + (plot_w / 2.0 if n == 1 else i * step_x)

        def _y_at(val: float) -> float:
            return pad_t + plot_h * (1.0 - max(0.0, min(100.0, val)) / 100.0)

        idx_map = {"rolling": (1, "#38BDF8"), "weekly": (2, "#A78BFA"), "monthly": (3, "#00E5FF")}
        keys_to_draw = ("rolling", "weekly", "monthly") if self._mode == "all" else (self._mode,)
        for key in keys_to_draw:
            col_idx, col_hex = idx_map[key]
            path = QPainterPath()
            for i, row in enumerate(self._series):
                pt = QPointF(_x_at(i), _y_at(float(row[col_idx])))
                if i == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            if n > 1:
                p.setPen(QPen(QColor(col_hex), 2.0))
                p.drawPath(path)
            p.setBrush(QColor(col_hex))
            p.setPen(Qt.PenStyle.NoPen)
            for i, row in enumerate(self._series):
                p.drawEllipse(QPointF(_x_at(i), _y_at(float(row[col_idx]))), 3.0, 3.0)
            p.setBrush(Qt.BrushStyle.NoBrush)

        label_stride = max(1, n // 7)
        slot_w = plot_w / float(max(1, n))
        for i, (day, p5, pw, pm, samples) in enumerate(self._series):
            x = _x_at(i)
            tip = f"{day} ({samples} lecturas)\n5h máx: {p5:.1f}%\nSemanal máx: {pw:.1f}%\nMensual máx: {pm:.1f}%"
            self._hitboxes.append((QRectF(x - slot_w / 2.0, pad_t, max(10.0, slot_w), plot_h), tip))
            if i % label_stride == 0 or i == n - 1:
                short_day = day[5:] if len(day) >= 10 else day
                p.setPen(QColor(COLOR_TEXT_MUTED))
                p.drawText(
                    QRectF(x - 22, pad_t + plot_h + 8, 44, 18),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    short_day,
                )


class OpencodeUsageWorker(CancellableThread):
    loaded = pyqtSignal(dict)

    def __init__(
        self,
        jsonl_path: Optional[str],
        days: Optional[int],
        allow_network: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._jsonl_path = jsonl_path
        self._days = days
        self._allow_network = allow_network

    def run(self):
        try:
            budget = load_budget_policy()
            catalog = load_opencode_accounts_catalog()
            history = load_opencode_usage_history(self._jsonl_path, days=self._days)
            if self.is_cancelled():
                return

            if self._allow_network:
                proxy_health = fetch_proxy_opencode_health(timeout=1.5)
            else:
                proxy_health = {"status": "skipped", "opencode_go": {}}
            if self.is_cancelled():
                return

            effective = ""
            oc_proxy = proxy_health.get("opencode_go")
            if isinstance(oc_proxy, dict):
                effective = str(oc_proxy.get("account") or "").strip()
            if not effective:
                effective = str(catalog.get("default_account") or "")

            env_map = load_env_map_safe() if self._allow_network else {}
            accounts_out: List[Dict[str, Any]] = []
            for meta in catalog.get("accounts") or []:
                if self.is_cancelled():
                    return
                if self._allow_network:
                    acc_res = fetch_account_usage(meta, env_map, budget, timeout=2.5)
                else:
                    acc_res = {
                        "alias": meta.get("alias", "?"),
                        "label": meta.get("label", "?"),
                        "email_masked": meta.get("email_masked", "—"),
                        "secret_var": meta.get("secret_var", "—"),
                        "ssot_status": meta.get("ssot_status", "unknown"),
                        "windows": {},
                        "max_pct": 0.0,
                        "http_code": None,
                        "status": "EXPIRED_403" if meta.get("ssot_status") == "expired" else "OFFLINE",
                        "note": meta.get("expired_reason") or "Esperando actualización en vivo",
                    }
                acc_res["is_effective"] = str(acc_res.get("alias") or "") == effective
                accounts_out.append(acc_res)

            if not self.is_cancelled():
                self.loaded.emit({
                    "budget": budget,
                    "catalog": catalog,
                    "history": history,
                    "proxy_health": proxy_health,
                    "effective_account": effective,
                    "accounts": accounts_out,
                    "fetched_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
                })
        except Exception as exc:
            if not self.is_cancelled():
                self.loaded.emit({
                    "budget": load_budget_policy(),
                    "catalog": {},
                    "history": {"series": [], "total_samples": 0, "bad_lines": 0},
                    "proxy_health": {"status": "offline", "error": sanitize_sensitive_text(str(exc))},
                    "effective_account": "",
                    "accounts": [],
                    "fetched_at": "",
                })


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


class TabOpencodeUsage(QWidget):
    """Pestaña de observabilidad de consumo multi-cuenta OpenCode Go."""

    def __init__(self, parent=None, jsonl_path: Optional[str] = None, auto_start: bool = True):
        super().__init__(parent)
        self._jsonl_path = jsonl_path
        self.worker: Optional[OpencodeUsageWorker] = None
        self._zombie_workers: List[OpencodeUsageWorker] = []
        self._last_snapshot: Dict[str, Any] = {}
        self.init_ui()
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self._on_auto_refresh)
        if auto_start:
            allow_net = not bool(os.environ.get("PYTEST_CURRENT_TEST"))
            self.refresh_data(allow_network=allow_net)
            if allow_net:
                self.refresh_timer.start(AUTO_REFRESH_MS)

    def init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title = QLabel("⚡ Consumo OpenCode Go — 3 Cuentas & Bolsa Compartida ($60)")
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
        self.cmb_range.addItem("7 días", 7)
        self.cmb_range.addItem("14 días", 14)
        self.cmb_range.addItem("30 días", 30)
        self.cmb_range.addItem("Todo", None)
        self.cmb_range.setCurrentIndex(1)  # 14 días
        self.cmb_range.currentIndexChanged.connect(lambda _: self.refresh_data())
        hdr.addWidget(self.cmb_range)

        self.cmb_series = QComboBox()
        self.cmb_series.addItem("Todas las ventanas", "all")
        self.cmb_series.addItem("Mensual", "monthly")
        self.cmb_series.addItem("Semanal", "weekly")
        self.cmb_series.addItem("5h", "rolling")
        self.cmb_series.currentIndexChanged.connect(lambda _: self._render_charts())
        hdr.addWidget(self.cmb_series)

        self.chk_auto = QCheckBox("Auto 30s")
        self.chk_auto.setChecked(True)
        self.chk_auto.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        hdr.addWidget(self.chk_auto)

        self.btn_refresh = QPushButton("↻ Actualizar")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(lambda: self.refresh_data(allow_network=True))
        hdr.addWidget(self.btn_refresh)
        lay.addLayout(hdr)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        c1, self.kpi_active_v, self.kpi_active_s = _make_kpi_card(
            "Cuenta Activa (SSOT / Proxy)", "—", "Agentes: —"
        )
        c2, self.kpi_worst_v, self.kpi_worst_s = _make_kpi_card(
            "Peor Ventana Activa", "—", "Umbral 80% / 95%"
        )
        c3, self.kpi_alive_v, self.kpi_alive_s = _make_kpi_card(
            "Cuentas Go Activas", "—", "Vivas / Expiradas / Offline"
        )
        c4, self.kpi_margin_v, self.kpi_margin_s = _make_kpi_card(
            "Margen Mensual Activa", "—", "Bolsa compartida $60.00"
        )
        for c in (c1, c2, c3, c4):
            kpi_row.addWidget(c)
        lay.addLayout(kpi_row)

        mid_row = QHBoxLayout()
        mid_row.setSpacing(12)
        self.quota_chart = AccountsQuotaChartWidget(self)
        self.history_chart = UsageHistoryChartWidget(self)
        mid_row.addWidget(self.quota_chart, 3)
        mid_row.addWidget(self.history_chart, 2)
        lay.addLayout(mid_row)

        lbl_tbl = QLabel("Detalle por cuenta OpenCode Go (solo lectura — sin secretos)")
        lbl_tbl.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        lbl_tbl.setStyleSheet(f"color: {COLOR_TEXT_MAIN};")
        lay.addWidget(lbl_tbl)

        self.tbl_accounts = QTableWidget(0, 8)
        self.tbl_accounts.setHorizontalHeaderLabels([
            "Cuenta", "Correo", "Estado", "5h (% / USD)",
            "Semanal (% / USD)", "Mensual (% / USD)", "Reset Mensual", "Variable / Nota",
        ])
        ah = self.tbl_accounts.horizontalHeader()
        for col in range(8):
            mode = QHeaderView.ResizeMode.Stretch if col == 7 else QHeaderView.ResizeMode.ResizeToContents
            ah.setSectionResizeMode(col, mode)
        self.tbl_accounts.verticalHeader().setVisible(False)
        self.tbl_accounts.verticalHeader().setDefaultSectionSize(34)
        self.tbl_accounts.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_accounts.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_accounts.setWordWrap(False)
        self.tbl_accounts.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tbl_accounts.setMinimumHeight(175)
        lay.addWidget(self.tbl_accounts)

        self.lbl_footer = QLabel(
            "Fuente: GET /zen/go/v1/usage + memory-bank/events/opencode_go_usage.jsonl · "
            "Bolsa compartida $60/mes · Solo lectura"
        )
        self.lbl_footer.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px;")
        lay.addWidget(self.lbl_footer)

    def _on_auto_refresh(self) -> None:
        if self.chk_auto.isChecked():
            self.refresh_data(allow_network=True)

    def refresh_data(self, allow_network: bool = True) -> None:
        if is_worker_running(self.worker):
            return
        days = self.cmb_range.currentData()
        w = OpencodeUsageWorker(
            self._jsonl_path,
            days=days,
            allow_network=allow_network,
            parent=self,
        )
        w.loaded.connect(self._on_data_loaded)
        self.worker = w
        w.start()

    def _on_data_loaded(self, snapshot: Dict[str, Any]) -> None:
        self._last_snapshot = snapshot or {}
        self._update_kpis()
        self._render_charts()
        self._render_accounts_table()

    def _update_kpis(self) -> None:
        snap = self._last_snapshot
        budget = snap.get("budget") or {}
        caps = budget.get("caps_usd") or DEFAULT_CAPS_USD
        monthly_cap = float(caps.get("monthly") or 60.0)
        catalog = snap.get("catalog") or {}
        proxy_h = snap.get("proxy_health") or {}
        accounts = snap.get("accounts") or []
        effective = str(snap.get("effective_account") or "")

        p_status = str(proxy_h.get("status") or "offline")
        if p_status == "ok":
            self.lbl_proxy_badge.setText(f"🟢 Proxy :8088 OK · Cuenta: {effective.upper() or '—'}")
            self.lbl_proxy_badge.setStyleSheet(
                f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_SUCCESS}; "
                f"border-radius: 6px; padding: 4px 10px; color: {COLOR_SUCCESS}; font-size: 11px;"
            )
        else:
            self.lbl_proxy_badge.setText(f"🟡 Proxy :8088 {p_status.upper()} · SSOT: {effective.upper() or '—'}")
            self.lbl_proxy_badge.setStyleSheet(
                f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_WARNING}; "
                f"border-radius: 6px; padding: 4px 10px; color: {COLOR_WARNING}; font-size: 11px;"
            )

        ag_map = catalog.get("agent_accounts") or {}
        ag_txt = ", ".join(f"{k}:{v}" for k, v in sorted(ag_map.items())) if ag_map else "sin asignar"
        self.kpi_active_v.setText(effective.upper() if effective else "—")
        self.kpi_active_s.setText(f"Agentes: {ag_txt}")

        alive = [a for a in accounts if a.get("status") in ("OK", "AVISO", "CRIT")]
        expired = [a for a in accounts if a.get("status") in ("EXPIRED_403", "AUTH_401")]
        offline = [a for a in accounts if a.get("status") in ("OFFLINE", "NO_KEY")]
        self.kpi_alive_v.setText(f"{len(alive)} / {len(accounts)}")
        self.kpi_alive_s.setText(f"{len(expired)} expiradas · {len(offline)} offline/sin key")

        eff_acc = next((a for a in accounts if a.get("is_effective")), None)
        if eff_acc is None and alive:
            eff_acc = alive[0]
        if eff_acc and eff_acc.get("status") in ("OK", "AVISO", "CRIT"):
            mpct = float(eff_acc.get("max_pct") or 0.0)
            st = str(eff_acc.get("status") or "OK")
            self.kpi_worst_v.setText(f"{mpct:.1f}% ({st})")
            w_col = COLOR_DANGER if st == "CRIT" else (COLOR_WARNING if st == "AVISO" else COLOR_SUCCESS)
            self.kpi_worst_v.setStyleSheet(f"color: {w_col}; border: none;")
            self.kpi_worst_s.setText(f"Cuenta {eff_acc.get('label', '—')} · Umbral 80%/95%")

            mw = (eff_acc.get("windows") or {}).get("monthly") or {}
            rem = float(mw.get("remaining_usd") or 0.0)
            lim = float(mw.get("limit_usd") or monthly_cap)
            self.kpi_margin_v.setText(f"${rem:.2f}")
            self.kpi_margin_s.setText(f"de ${lim:.2f} ponderados/mes")
        else:
            self.kpi_worst_v.setText("—")
            self.kpi_worst_v.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; border: none;")
            self.kpi_worst_s.setText("Sin lectura en vivo activa")
            self.kpi_margin_v.setText("—")
            self.kpi_margin_s.setText(f"Bolsa compartida ${monthly_cap:.2f}")

        hist = snap.get("history") or {}
        fetched = str(snap.get("fetched_at") or "")
        ts_lbl = f" · Actualizado {fetched[11:19]} UTC" if len(fetched) >= 19 else ""
        self.lbl_footer.setText(
            f"Fuente: GET /zen/go/v1/usage + opencode_go_usage.jsonl "
            f"({hist.get('total_samples', 0)} lecturas, {hist.get('bad_lines', 0)} inválidas){ts_lbl} · Solo lectura"
        )

    def _render_charts(self) -> None:
        snap = self._last_snapshot
        budget = snap.get("budget") or {}
        aviso = float(budget.get("aviso") or DEFAULT_THRESHOLDS["aviso"])
        crit = float(budget.get("crit") or DEFAULT_THRESHOLDS["crit"])
        self.quota_chart.set_data(snap.get("accounts") or [], aviso=aviso, crit=crit)

        hist = snap.get("history") or {}
        mode = str(self.cmb_series.currentData() or "all")
        self.history_chart.set_data(hist.get("series") or [], mode=mode, aviso=aviso, crit=crit)

    def _render_accounts_table(self) -> None:
        accounts = self._last_snapshot.get("accounts") or []
        self.tbl_accounts.setRowCount(len(accounts))
        for r, acc in enumerate(accounts):
            label = str(acc.get("label") or acc.get("alias") or "?")
            if acc.get("is_effective"):
                label = f"{label} ★"
            it_lbl = QTableWidgetItem(label)
            it_lbl.setFont(QFont("Inter", 9, QFont.Weight.Bold))
            it_lbl.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 0, it_lbl)

            it_mail = QTableWidgetItem(str(acc.get("email_masked") or "—"))
            it_mail.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 1, it_mail)

            st = str(acc.get("status") or "OFFLINE")
            st_map = {
                "OK": ("● ACTIVA", COLOR_SUCCESS),
                "AVISO": ("● AVISO ≥80%", COLOR_WARNING),
                "CRIT": ("● CRIT ≥95%", COLOR_DANGER),
                "EXPIRED_403": ("● EXPIRADA (403)", COLOR_DANGER),
                "AUTH_401": ("● AUTH (401)", COLOR_DANGER),
                "NO_KEY": ("○ SIN KEY", COLOR_TEXT_MUTED),
                "OFFLINE": ("● OFFLINE", COLOR_WARNING),
            }
            st_txt, st_col = st_map.get(st, (st, COLOR_TEXT_MUTED))
            it_st = QTableWidgetItem(st_txt)
            it_st.setForeground(QColor(st_col))
            it_st.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 2, it_st)

            wins = acc.get("windows") or {}
            for col, wk in ((3, "rolling"), (4, "weekly"), (5, "monthly")):
                w = wins.get(wk)
                if isinstance(w, dict):
                    txt = f"{w.get('percent', 0):.1f}% (${w.get('used_usd', 0):.2f}/${w.get('limit_usd', 0):.0f})"
                else:
                    txt = "—"
                it_w = QTableWidgetItem(txt)
                it_w.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_accounts.setItem(r, col, it_w)

            mw = wins.get("monthly") or {}
            reset_txt = _format_reset_short(mw.get("resets_at")) if isinstance(mw, dict) else "—"
            it_rs = QTableWidgetItem(reset_txt)
            it_rs.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_accounts.setItem(r, 6, it_rs)

            var_name = str(acc.get("secret_var") or "—")
            note = sanitize_sensitive_text(str(acc.get("note") or "")).strip()
            detail = f"{var_name} — {note}" if note else var_name
            it_nt = QTableWidgetItem(detail)
            it_nt.setToolTip(detail)
            self.tbl_accounts.setItem(r, 7, it_nt)

        for r in range(self.tbl_accounts.rowCount()):
            self.tbl_accounts.setRowHeight(r, 38)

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
