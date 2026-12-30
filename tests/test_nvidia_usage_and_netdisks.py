# -*- coding: utf-8 -*-
"""Tests de regresión para model_names, indicadores de discos de red (tab_rclone) y TabNvidiaUsage."""

from __future__ import annotations

import datetime as dt
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from modules.model_names import format_model_display_name, normalize_model_id
from modules.tab_nvidia_usage import (
    DailyBarChartWidget,
    HorizontalBarChartWidget,
    TabNvidiaUsage,
    format_tokens,
    load_nim_usage,
)
from modules.tab_rclone import (
    TabRclone,
    compute_io_rates,
    format_speed,
    parse_cifs_stats,
    parse_nfs_mountstats_bytes,
    parse_proc_mounts_network,
)


_APP = None


def _ensure_qapp():
    global _APP
    _APP = QApplication.instance() or QApplication([])
    return _APP


def test_normalize_and_format_model_names():
    assert normalize_model_id("nim_strict/poolside/laguna-xs-2.1") == "poolside/laguna-xs-2.1"
    assert normalize_model_id("nim_local/c1/qwen/qwen4-35b-a3b") == "qwen/qwen4-35b-a3b"
    assert format_model_display_name("nim_strict/poolside/laguna-xs-2.1") == "Laguna XS 2.1"
    assert format_model_display_name("qwen/qwen4-35b-a3b") == "Qwen 4 35B A3B"
    assert format_model_display_name("nvidia/nemotron-3.5-super-vl-120b-a12b") == "Nemotron 3.5 Super VL 120B"
    assert format_model_display_name("acme/custom-model-7b:free") == "Custom Model 7B (Free)"


def test_parse_proc_mounts_and_nfs_mountstats():
    mounts_sample = "\n".join([
        "/dev/sda2 / ext4 rw,relatime 0 0",
        "192.168.1.250:/mnt/nas_nfs /mnt/nas_nfs nfs rw,vers=3 0 0",
        "//192.168.1.250/nas /mnt/nas cifs rw 0 0",
        "mega: /mnt/nas_nfs/CLOUD/Mega_eliutec fuse.rclone rw 0 0",
        "gvfsd-fuse /run/user/1000/gvfs fuse.gvfsd-fuse rw 0 0",
        "Antigravity.AppImage /tmp/.mount_AntigrFuZdFs fuse.Antigravity.AppImage ro 0 0",
    ])
    parsed = parse_proc_mounts_network(mounts_sample)
    mps = {x["mountpoint"] for x in parsed}
    assert mps == {"/mnt/nas_nfs", "/mnt/nas", "/mnt/nas_nfs/CLOUD/Mega_eliutec"}

    ms_sample = "\n".join([
        "device 192.168.1.250:/mnt/nas_nfs mounted on /mnt/nas_nfs with fstype nfs statvers=1.1",
        "\topts: rw,vers=3",
        "\tbytes: 1000 2000 500 250 0 0 0 0",
        "device /dev/sda2 mounted on / with fstype ext4",
    ])
    bmap = parse_nfs_mountstats_bytes(ms_sample)
    assert bmap["/mnt/nas_nfs"] == (1500, 2250)

    cifs = parse_cifs_stats("0 session 0 share reconnects\nShare (unique mount targets): 2\nTotal vfs operations: 432 maximum at one time: 3\nMax requests in flight: 3\n")
    assert cifs["vfs_ops"] == 432
    assert cifs["shares"] == 2
    assert cifs["in_flight"] == 3


def test_compute_io_rates_and_format_speed():
    assert compute_io_rates((1000, 500), (3000, 1500), 2.0) == (1000.0, 500.0)
    assert compute_io_rates((5000, 5000), (1000, 1000), 2.0) == (0.0, 0.0)
    assert compute_io_rates((0, 0), (100, 100), 0.0) == (0.0, 0.0)
    assert format_speed(512) == "512 B/s"
    assert format_speed(2048) == "2.0 KB/s"
    assert format_speed(5 * 1024 * 1024) == "5.00 MB/s"
    assert format_tokens(1_500_000_000) == "1.50B"
    assert format_tokens(2_500_000) == "2.50M"
    assert format_tokens(12_300) == "12.3K"


def test_load_nim_usage_tolerates_corrupt_lines(tmp_path):
    p = tmp_path / "nim_usage.jsonl"
    p.write_text(
        "\n".join([
            json.dumps({"day": "2026-12-20", "acct": "C1", "model": "poolside/laguna-xs-2.1", "prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150, "reasoning_tokens": 0}),
            "{corrupt json",
            json.dumps({"day": "2026-12-29", "acct": "C9", "model": "qwen/qwen4-35b-a3b", "prompt_tokens": 200, "completion_tokens": 100, "total_tokens": 300, "reasoning_tokens": 40}),
            "[]",
        ]),
        encoding="utf-8",
    )
    res_7d = load_nim_usage(str(p), days=7, today_utc=dt.date(2026, 12, 29))
    assert res_7d["total_requests"] == 1
    assert res_7d["total_tokens"] == 300
    assert res_7d["bad_lines"] == 2
    assert res_7d["by_model"][0][0] == "Qwen 4 35B A3B"

    res_all = load_nim_usage(str(p), days=None, today_utc=dt.date(2026, 12, 29))
    assert res_all["total_requests"] == 2
    assert res_all["total_tokens"] == 450


def test_gui_charts_and_shutdown(monkeypatch, tmp_path):
    _ensure_qapp()
    daily = DailyBarChartWidget()
    daily.resize(600, 220)
    daily.set_data([("2026-12-28", 10, 50000), ("2026-12-29", 20, 120000)], metric="tokens")
    assert not daily.grab().isNull()

    hbar = HorizontalBarChartWidget("Test")
    hbar.resize(500, 200)
    hbar.set_items([("C9", 100000.0, "100K · 9% err", "#10B981")])
    assert not hbar.grab().isNull()

    tab_nv = TabNvidiaUsage(auto_start=False)
    tab_nv.resize(1120, 780)
    tab_nv._on_data_loaded(
        {
            "total_requests": 42,
            "total_tokens": 250000,
            "prompt_tokens": 200000,
            "completion_tokens": 50000,
            "reasoning_tokens": 10000,
            "bad_lines": 0,
            "by_day": [("2026-12-28", 12, 100000), ("2026-12-29", 30, 150000)],
            "by_account": {"C9": {"reqs": 30, "tokens": 150000}, "C7": {"reqs": 12, "tokens": 100000}},
            "by_model": [("Laguna XS 2.1", "poolside/laguna-xs-2.1", 42, 250000)],
        },
        {
            "status": "ok",
            "available_accounts": 2,
            "selection_policy": "ewma",
            "config": {"timeout_profiles": {"reasoning": {"read": 180.0}, "fast": {"read": 60.0}}},
            "accounts": {
                "C9": {"available": True, "disabled": False, "ewma_ms": 23000, "ewma_error": 0.09, "cooldown_remaining_s": 0, "in_flight": 0, "stats": {"http_429": 0, "timeouts": 0}},
                "C7": {"available": True, "disabled": False, "ewma_ms": 41000, "ewma_error": 0.98, "cooldown_remaining_s": 0, "in_flight": 0, "stats": {"http_429": 0, "timeouts": 0}},
            },
        },
    )
    assert not tab_nv.grab().isNull()
    assert tab_nv.wait_for_shutdown(2000) is True

    monkeypatch.setattr("modules.tab_rclone.list_rclone_remotes", lambda: [])
    tab_rc = TabRclone()
    assert hasattr(tab_rc, "tbl_netdisks")
    assert tab_rc.wait_for_shutdown(2000) is True
