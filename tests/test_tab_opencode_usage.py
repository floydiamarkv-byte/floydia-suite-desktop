# -*- coding: utf-8 -*-
"""Tests unitarios y de UI offscreen para TabOpencodeUsage (3 cuentas OpenCode Go)."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import urllib.error

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from modules.tab_opencode_usage import (
    AccountsQuotaChartWidget,
    TabOpencodeUsage,
    UsageHistoryChartWidget,
    classify_pct,
    fetch_account_usage,
    load_opencode_usage_history,
    mask_email,
)


_APP = None


def _ensure_qapp():
    global _APP
    _APP = QApplication.instance() or QApplication([])
    return _APP


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_mask_email_and_classify_pct():
    assert mask_email("eliutec.aux.ia6@gmail.com") == "el***@gmail.com"
    assert mask_email("a@example.com") == "a***@example.com"
    assert mask_email("") == "—"
    assert mask_email("sin-arroba") == "sin-arroba"

    assert classify_pct(0.0, aviso=0.80, crit=0.95) == "OK"
    assert classify_pct(79.9, aviso=0.80, crit=0.95) == "OK"
    assert classify_pct(80.0, aviso=0.80, crit=0.95) == "AVISO"
    assert classify_pct(94.9, aviso=0.80, crit=0.95) == "AVISO"
    assert classify_pct(95.0, aviso=0.80, crit=0.95) == "CRIT"


def test_load_opencode_usage_history_tolerates_corrupt_lines(tmp_path):
    p = tmp_path / "opencode_go_usage.jsonl"
    p.write_text(
        "\n".join([
            json.dumps({
                "fetched_at": "2026-12-10T10:00:00+00:00",
                "windows": [
                    {"window": "rolling", "percent": 5.0},
                    {"window": "weekly", "percent": 15.0},
                    {"window": "monthly", "percent": 20.0},
                ],
                "worst": "OK",
            }),
            "{corrupt json",
            "[]",
            json.dumps({
                "fetched_at": "2026-12-29T12:00:00+00:00",
                "windows": [
                    {"window": "rolling", "percent": 10.0},
                    {"window": "weekly", "percent": 28.0},
                    {"window": "monthly", "percent": 27.0},
                ],
                "worst": "OK",
            }),
        ]),
        encoding="utf-8",
    )

    res_7d = load_opencode_usage_history(str(p), days=7, today_utc=dt.date(2026, 12, 29))
    assert res_7d["total_samples"] == 1
    assert res_7d["bad_lines"] == 2
    assert res_7d["series"] == [("2026-12-29", 10.0, 28.0, 27.0, 1)]

    res_all = load_opencode_usage_history(str(p), days=None, today_utc=dt.date(2026, 12, 29))
    assert res_all["total_samples"] == 2
    assert len(res_all["series"]) == 2


def test_fetch_account_usage_states(monkeypatch):
    budget = {
        "caps_usd": {"rolling": 12.0, "weekly": 30.0, "monthly": 60.0},
        "aviso": 0.80,
        "crit": 0.95,
    }
    meta = {
        "alias": "ia6",
        "label": "IA6",
        "email_masked": "el***@gmail.com",
        "secret_var": "C6_OPENCODE_GO",
        "legacy_vars": [],
        "ssot_status": "active",
        "expired_reason": "",
    }

    # 1. NO_KEY
    res_no_key = fetch_account_usage(meta, {}, budget)
    assert res_no_key["status"] == "NO_KEY"
    assert res_no_key["windows"] == {}

    # 2. 200 OK
    payload_ok = {
        "usage": {
            "rolling": {"percent": 25.0, "resetsAt": "2026-12-30T05:00:00Z"},
            "weekly": {"percent": 50.0, "resetsAt": "2027-01-04T00:00:00Z"},
            "monthly": {"percent": 80.0, "resetsAt": "2027-01-23T00:00:00Z"},
        }
    }
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=2.5: _FakeResponse(payload_ok, status=200),
    )
    res_ok = fetch_account_usage(meta, {"C6_OPENCODE_GO": "sk-test-secret-value-123456"}, budget)
    assert res_ok["status"] == "AVISO"
    assert res_ok["windows"]["rolling"]["used_usd"] == 3.0
    assert res_ok["windows"]["rolling"]["remaining_usd"] == 9.0
    assert res_ok["windows"]["weekly"]["used_usd"] == 15.0
    assert res_ok["windows"]["monthly"]["used_usd"] == 48.0
    assert res_ok["windows"]["monthly"]["remaining_usd"] == 12.0

    # 3. 403 EXPIRED
    def _raise_403(req, timeout=2.5):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b""))

    monkeypatch.setattr("urllib.request.urlopen", _raise_403)
    res_403 = fetch_account_usage(meta, {"C6_OPENCODE_GO": "sk-test-secret-value-123456"}, budget)
    assert res_403["status"] == "EXPIRED_403"

    # 4. 401 AUTH
    def _raise_401(req, timeout=2.5):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr("urllib.request.urlopen", _raise_401)
    res_401 = fetch_account_usage(meta, {"C6_OPENCODE_GO": "sk-test-secret-value-123456"}, budget)
    assert res_401["status"] == "AUTH_401"

    # 5. OFFLINE con sanitización (cero fuga del token)
    fake_secret = "sk-super-secret-leak-check-999999"

    def _raise_net(req, timeout=2.5):
        raise RuntimeError(f"boom {fake_secret}")

    monkeypatch.setattr("urllib.request.urlopen", _raise_net)
    res_off = fetch_account_usage(meta, {"C6_OPENCODE_GO": fake_secret}, budget)
    assert res_off["status"] == "OFFLINE"
    assert fake_secret not in res_off["note"]


def test_tab_opencode_usage_gui_and_shutdown():
    _ensure_qapp()
    fake_secret = "sk-never-render-in-ui-777777"
    accounts = [
        {
            "alias": "ia1",
            "label": "IA1",
            "email_masked": "el***@gmail.com",
            "secret_var": "C1_OPENCODE_GO",
            "status": "EXPIRED_403",
            "is_effective": False,
            "max_pct": 0.0,
            "windows": {},
            "note": "Suscripción Go expirada / EntitlementError (403)",
        },
        {
            "alias": "ia6",
            "label": "IA6",
            "email_masked": "el***@gmail.com",
            "secret_var": "C6_OPENCODE_GO",
            "status": "OK",
            "is_effective": True,
            "max_pct": 28.0,
            "windows": {
                "rolling": {"label": "5h", "percent": 1.0, "used_usd": 0.12, "limit_usd": 12.0, "remaining_usd": 11.88, "resets_at": "2026-12-30T05:22:41Z", "status": "OK"},
                "weekly": {"label": "Semanal", "percent": 28.0, "used_usd": 8.40, "limit_usd": 30.0, "remaining_usd": 21.60, "resets_at": "2027-01-04T00:00:00Z", "status": "OK"},
                "monthly": {"label": "Mensual", "percent": 27.0, "used_usd": 16.20, "limit_usd": 60.0, "remaining_usd": 43.80, "resets_at": "2027-01-23T01:53:04Z", "status": "OK"},
            },
            "note": "Cuota en vivo (bolsa compartida)",
        },
        {
            "alias": "markv",
            "label": "MARKV",
            "email_masked": "fl***@gmail.com",
            "secret_var": "C7_OPENCODE_GO",
            "status": "EXPIRED_403",
            "is_effective": False,
            "max_pct": 0.0,
            "windows": {},
            "note": "Suscripción Go expirada / EntitlementError (403)",
        },
    ]

    qc = AccountsQuotaChartWidget()
    qc.resize(620, 240)
    qc.set_data(accounts, aviso=0.80, crit=0.95)
    assert not qc.grab().isNull()

    hc = UsageHistoryChartWidget()
    hc.resize(440, 240)
    hc.set_data([("2026-12-28", 4.0, 24.0, 26.0, 3), ("2026-12-29", 1.0, 28.0, 27.0, 5)])
    assert not hc.grab().isNull()

    tab = TabOpencodeUsage(auto_start=False)
    tab.resize(1160, 790)
    tab._on_data_loaded({
        "budget": {"caps_usd": {"rolling": 12.0, "weekly": 30.0, "monthly": 60.0}, "aviso": 0.80, "crit": 0.95},
        "catalog": {"agent_accounts": {"dsh": "ia6", "opencode": "ia6", "hermes": "ia6"}},
        "history": {
            "total_samples": 8,
            "bad_lines": 0,
            "series": [("2026-12-28", 4.0, 24.0, 26.0, 3), ("2026-12-29", 1.0, 28.0, 27.0, 5)],
        },
        "proxy_health": {"status": "ok", "opencode_go": {"account": "ia6"}},
        "effective_account": "ia6",
        "accounts": accounts,
        "fetched_at": "2026-12-30T05:00:00+00:00",
    })
    assert tab.tbl_accounts.rowCount() == 3
    assert tab.kpi_alive_v.text() == "1 / 3"
    assert tab.kpi_margin_v.text() == "$43.80"

    for row in range(tab.tbl_accounts.rowCount()):
        for col in range(tab.tbl_accounts.columnCount()):
            item = tab.tbl_accounts.item(row, col)
            txt = item.text() if item else ""
            assert fake_secret not in txt
            if col == 1:
                assert "***@" in txt

    assert not tab.grab().isNull()
    assert tab.wait_for_shutdown(2000) is True
