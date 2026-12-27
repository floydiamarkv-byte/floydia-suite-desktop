#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reset_agent_engines.py — Restablece los motores de agentes vía SSOT (agent_gear.py) o fallback seguro.
FloydIA Protocolo v30 | Ecosistema Agéntico HP15/HP45

Gobernanza SSOT (AGENTS.md §7 & SSOT_HARNESS.md):
- Si existe SCRIPTS/agent_gear.py en el workspace, el restablecimiento de OpenCode,
  Hermes y DeepSeek Harness (DSH) DELEGA estrictamente en `agent_gear.py set --gear nvidia_long --apply`
  para preservar proveedores, MCPs, permisos 0600 y hashes de `projection_manifest.json`.
- En un clon limpio externo sin SCRIPTS/agent_gear.py, utiliza `state_store` (`write_harness_owned`
  / `_harness_write_grant` con modo `0o600`) preservando bloques MCP.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from typing import Any, Dict, List, Tuple

_MODULES_DIR = os.path.dirname(os.path.abspath(__file__))
if _MODULES_DIR not in sys.path:
    sys.path.insert(0, _MODULES_DIR)

from _paths import find_workspace_root, scripts_dir  # noqa: E402
from state_store import (  # noqa: E402
    _harness_write_grant,
    atomic_write_json,
    atomic_write_text,
    load_jsonc,
    sanitize_sensitive_text,
    write_harness_owned,
)

#: Raiz del workspace del operador (FLOYDIA_WORKSPACE + upward search).
WORKSPACE_ROOT = find_workspace_root()
#: Raiz de la suite (este repositorio).
SUITE_ROOT = os.path.dirname(_MODULES_DIR)
DEFAULT_SAFE_GEAR = "nvidia_long"


def get_timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def backup_file(path: str) -> str:
    if os.path.exists(path):
        ts = get_timestamp()
        bak_path = f"{path}.bak-{ts}"
        shutil.copy2(path, bak_path)
        return bak_path
    return ""


def load_json_or_jsonc(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        return load_jsonc(path)
    except Exception:
        return {}


def _delegate_to_agent_gear(agent_name: str, gear: str = DEFAULT_SAFE_GEAR) -> Tuple[bool, str] | None:
    """Si SCRIPTS/agent_gear.py está presente, delega el reset al escritor SSOT canónico."""
    gear_script = os.path.join(scripts_dir(), "agent_gear.py")
    mode_file = os.path.join(scripts_dir(), "harness_mode.json")
    if not (os.path.isfile(gear_script) and os.path.isfile(mode_file)):
        return None
    proc = subprocess.run(
        [sys.executable, gear_script, "set", "--agent", agent_name, "--gear", gear, "--apply"],
        capture_output=True,
        text=True,
        timeout=45,
    )
    out = sanitize_sensitive_text((proc.stdout or proc.stderr or "").strip())
    if proc.returncode == 0:
        return True, f"Restablecido vía SSOT (agent_gear.py → {gear}). {out.splitlines()[-1] if out else ''}".strip()
    return False, f"agent_gear.py devolvió exit {proc.returncode}: {out[:200]}"


def reset_opencode() -> Tuple[bool, str]:
    """Restablece OpenCode vía SSOT agent_gear.py (o fallback auditable preservando MCPs)."""
    delegated = _delegate_to_agent_gear("opencode")
    if delegated is not None:
        return delegated

    target = os.path.expanduser("~/.config/opencode/opencode.jsonc")
    bak = backup_file(target) if os.path.exists(target) else ""
    data = load_json_or_jsonc(target)
    mcp_block = data.get("mcp", {})
    schema = data.get("$schema", "https://opencode.ai/config.json")

    clean_cfg: Dict[str, Any] = {"$schema": schema}
    if mcp_block:
        clean_cfg["mcp"] = mcp_block

    write_harness_owned(
        target,
        clean_cfg,
        reason="reset_agent_engines: fallback standalone opencode (sin SCRIPTS/agent_gear.py)",
    )
    msg = "OpenCode restablecido a configuración limpia standalone (MCPs preservados)."
    if bak:
        msg += f" Respaldo: {os.path.basename(bak)}"
    return True, msg


def _extract_hermes_mcp_block(raw_yaml: str) -> str:
    """Extrae el bloque top-level mcp_servers: de config.yaml para no destruirlo en fallback."""
    m = re.search(r"(?m)^mcp_servers:\s*(?:#.*)?\n(?:^(?:  .*|\s*)\n)*", raw_yaml)
    return m.group(0).rstrip() + "\n" if m else ""


def reset_hermes() -> Tuple[bool, str]:
    """Restablece Hermes Agent vía SSOT agent_gear.py (o fallback 0600 preservando mcp_servers)."""
    delegated = _delegate_to_agent_gear("hermes")
    if delegated is not None:
        return delegated

    target = os.path.expanduser("~/.hermes/config.yaml")
    cache_file = os.path.expanduser("~/.hermes/provider_models_cache.json")
    bak = ""
    mcp_block = ""
    if os.path.exists(target):
        bak = backup_file(target)
        try:
            with open(target, "r", encoding="utf-8") as fh:
                mcp_block = _extract_hermes_mcp_block(fh.read())
        except OSError:
            mcp_block = ""

    clean_hermes = (
        "# Hermes Agent — Configuración limpia standalone (FloydIA Suite)\n"
        "model:\n"
        "  default: qwen/qwen4-35b-a3b\n"
        "  provider: nim_strict\n"
        "providers: {}\n"
        "database:\n"
        "  journal_mode: wal\n"
        "runtime:\n"
        "  nofile_soft_limit: 4096\n"
    )
    if mcp_block:
        clean_hermes += "\n" + mcp_block

    with _harness_write_grant(
        "reset_agent_engines: fallback standalone hermes config.yaml 0600 (sin SCRIPTS/agent_gear.py)"
    ):
        atomic_write_text(target, clean_hermes, mode=0o600)
        if os.path.exists(cache_file):
            backup_file(cache_file)
            try:
                os.remove(cache_file)
            except OSError:
                pass

    msg = "Hermes restablecido a configuración limpia standalone (0600, MCPs preservados)."
    if bak:
        msg += f" Respaldo: {os.path.basename(bak)}"
    return True, msg


def reset_dsh() -> Tuple[bool, str]:
    """Restablece DeepSeek Harness (DSH) vía SSOT agent_gear.py (o fallback auditable)."""
    delegated = _delegate_to_agent_gear("dsh")
    if delegated is not None:
        return delegated

    target = os.path.join(scripts_dir(), "dsh-settings.yaml")
    bak = backup_file(target) if os.path.exists(target) else ""
    clean_dsh = (
        "# DeepSeek Harness (DSH) — Configuración Limpia Standalone\n"
        "version: 2\n"
        'default_provider: "nim_strict"\n'
        'default_model: "qwen/qwen4-35b-a3b"\n'
        "theme: dark\n"
        "llm-pi-ai:\n"
        "  providers: {}\n"
    )
    with _harness_write_grant(
        "reset_agent_engines: fallback standalone dsh-settings.yaml (sin SCRIPTS/agent_gear.py)"
    ):
        atomic_write_text(target, clean_dsh, mode=0o600)
        dsh_home_cfg = os.path.expanduser("~/.dsh/settings.yaml")
        if os.path.exists(dsh_home_cfg):
            backup_file(dsh_home_cfg)
            atomic_write_text(dsh_home_cfg, clean_dsh, mode=0o600)

    msg = "DeepSeek Harness restablecido a configuración limpia standalone."
    if bak:
        msg += f" Respaldo: {os.path.basename(bak)}"
    return True, msg


def reset_zed() -> Tuple[bool, str]:
    """Restablece Zed Editor eliminando el bloque 'agent' personalizado."""
    zed_target = os.path.expanduser("~/.config/zed/settings.json")
    if not os.path.exists(zed_target):
        return True, "Zed Editor no tiene archivo settings.json (ya está por defecto)."

    bak = backup_file(zed_target)
    data = load_json_or_jsonc(zed_target)
    data.pop("agent", None)
    atomic_write_json(zed_target, data, mode=0o600)

    msg = "Zed Editor restablecido a motores nativos por defecto."
    if bak:
        msg += f" Respaldo: {os.path.basename(bak)}"
    return True, msg


def reset_antigravity() -> Tuple[bool, str]:
    """Restablece configuraciones de modelos custom en Antigravity IDE."""
    agy_target = os.path.expanduser("~/.config/Antigravity IDE/User/settings.json")
    if not os.path.exists(agy_target):
        return True, "Antigravity IDE no tiene sobreescrituras en settings.json."

    bak = backup_file(agy_target)
    data = load_json_or_jsonc(agy_target)
    for k in [k for k in list(data.keys()) if "model" in k.lower() or "ai_endpoint" in k.lower()]:
        del data[k]
    atomic_write_json(agy_target, data, mode=0o600)

    msg = "Antigravity IDE configuración de modelos limpia."
    if bak:
        msg += f" Respaldo: {os.path.basename(bak)}"
    return True, msg


def reset_floydia_cache() -> Tuple[bool, str]:
    """Restablece la caché local de APIs registradas en FloydIA Suite."""
    cache_path = os.path.join(SUITE_ROOT, "cache", "custom_apis.json")
    bak = ""
    if os.path.exists(cache_path):
        bak = backup_file(cache_path)
        atomic_write_text(cache_path, "[]\n", mode=0o600)

    msg = "Caché de APIs de FloydIA Suite vaciada."
    if bak:
        msg += f" Respaldo: {os.path.basename(bak)}"
    return True, msg


RESET_DISPATCHER = {
    "opencode": ("OpenCode", reset_opencode),
    "hermes": ("Hermes Agent", reset_hermes),
    "dsh": ("DeepSeek Harness (DSH)", reset_dsh),
    "zed": ("Zed Editor", reset_zed),
    "antigravity": ("Antigravity IDE", reset_antigravity),
    "floydia_cache": ("Caché FloydIA Suite", reset_floydia_cache),
}


def execute_resets(selected_keys: List[str]) -> List[Tuple[str, bool, str]]:
    results = []
    for key in selected_keys:
        if key in RESET_DISPATCHER:
            name, func = RESET_DISPATCHER[key]
            try:
                ok, msg = func()
                results.append((name, ok, msg))
            except Exception as e:
                results.append((name, False, f"Error: {e}"))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Restablece motores de agentes vía SSOT")
    parser.add_argument("--agents", nargs="+", choices=list(RESET_DISPATCHER.keys()), help="Agentes a restablecer")
    parser.add_argument("--all", action="store_true", help="Restablecer todos los agentes soportados")
    args = parser.parse_args()

    targets = list(RESET_DISPATCHER.keys()) if args.all else (args.agents or [])
    if not targets:
        print("Uso: python3 reset_agent_engines.py --all | --agents opencode hermes dsh zed antigravity")
        sys.exit(1)

    print("🔄 Ejecutando restablecimiento determinista vía SSOT...")
    res = execute_resets(targets)
    for name, ok, msg in res:
        icon = "✅" if ok else "❌"
        print(f"  {icon} [{name}]: {msg}")
