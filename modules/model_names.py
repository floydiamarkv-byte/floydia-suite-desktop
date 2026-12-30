# -*- coding: utf-8 -*-
"""Normalización determinista de IDs y nombres legibles de modelos LLM."""

from __future__ import annotations

import json
import os
import re
from typing import Dict, Optional

_TRANSPORT_PREFIXES = (
    "nim_strict/",
    "nim_local/",
    "opencode_go/",
    "openrouter/",
    "opencode/",
    "agy/",
    "cf/",
    "c1/",
    "c2/",
    "c7/",
    "c9/",
)

_CANONICAL_DISPLAY_NAMES: Dict[str, str] = {
    "poolside/laguna-xs-2.1": "Laguna XS 2.1",
    "poolside/laguna-s-2.1": "Laguna S 2.1",
    "poolside/laguna-xs-2.1:free": "Laguna XS 2.1 (Free)",
    "poolside/laguna-s-2.1:free": "Laguna S 2.1 (Free)",
    "qwen/qwen4-35b-a3b": "Qwen 4 35B A3B",
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "Nemotron 3.5 Super VL 120B",
    "nvidia/nemotron-3.5-super-vl:free": "Nemotron 3.5 Super VL (Free)",
    "nvidia/nemotron-3.5-lightning-30b-a3b": "Nemotron 3.5 Lightning 30B",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": "Nemotron 3 Nano Omni 30B",
    "nvidia/nemotron-3-super-120b-a12b": "Nemotron 3 Super 120B (Legacy)",
    "nvidia/nemotron-3-ultra-550b-a55b": "Nemotron 3 Ultra 550B (EOL)",
    "minimaxai/minimax-m3.1-flash": "MiniMax M3.1 Flash",
    "minimaxai/minimax-m3": "MiniMax M3",
    "z-ai/glm-5.3-flash": "GLM 5.3 Flash",
    "stepfun-ai/step-5-preview": "Step-5 Preview",
    "thinkingmachines/inkling-2-small": "Inkling 2 Small",
    "moonshotai/kimi-k3": "Kimi K3 (EOL)",
    "mistralai/mistral-large-4-1t-a52b": "Mistral Large 4 1T",
    "meta/llama-3.2-11b-vision-instruct": "Llama 3.2 11B Vision",
    "openai/gpt-oss-20b": "GPT-OSS 20B",
    "deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
    "deepseek-ai/deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
    "deepseek-ai/deepseek-v4-pro": "DeepSeek V4 Pro",
    "gemini-3.8-flash-high": "Gemini 3.8 Flash High",
    "gemini-4-argon": "Gemini 4 Argon",
    "qwen4-max": "Qwen 4 Max",
}

_ACRONYMS = {
    "vl": "VL",
    "xs": "XS",
    "ai": "AI",
    "glm": "GLM",
    "gpt": "GPT",
    "oss": "OSS",
    "llm": "LLM",
    "r1": "R1",
    "v2": "v2",
    "v3": "v3",
}


def normalize_model_id(raw: str) -> str:
    """Elimina prefijos de transporte/cuenta redundantes para obtener el slug canónico."""
    if not raw:
        return "desconocido"
    slug = str(raw).strip()
    changed = True
    while changed:
        changed = False
        low = slug.lower()
        for pfx in _TRANSPORT_PREFIXES:
            if low.startswith(pfx):
                slug = slug[len(pfx):]
                changed = True
                break
    return slug.strip() or "desconocido"


def load_harness_model_labels(harness_mode_path: Optional[str] = None) -> Dict[str, str]:
    """Lee etiquetas legibles desde SCRIPTS/harness_mode.json si existe (solo lectura)."""
    labels: Dict[str, str] = {}
    if not harness_mode_path:
        try:
            from modules._paths import scripts_dir
            candidate = os.path.join(scripts_dir(), "harness_mode.json")
            harness_mode_path = candidate if os.path.isfile(candidate) else ""
        except Exception:
            harness_mode_path = ""
    if not harness_mode_path or not os.path.isfile(harness_mode_path):
        return labels
    try:
        with open(harness_mode_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for entry in data.get("execution_chain") or []:
            if not isinstance(entry, dict):
                continue
            mid = normalize_model_id(str(entry.get("model") or ""))
            name = str(entry.get("name") or "").strip()
            if mid and name:
                # Quita etiqueta inicial [1M-F] si viene en formato de cadena
                clean = re.sub(r"^\[[^\]]+\]\s*", "", name).strip()
                clean = re.sub(r"\s*\([^)]*\)\s*$", "", clean).strip()
                if clean:
                    labels.setdefault(mid.lower(), clean)
    except Exception:
        return labels
    return labels


def format_model_display_name(raw: str, harness_labels: Optional[Dict[str, str]] = None) -> str:
    """Devuelve un nombre legible y consistente sin prefijos de transporte rotos."""
    norm = normalize_model_id(raw)
    low = norm.lower()
    if low in _CANONICAL_DISPLAY_NAMES:
        return _CANONICAL_DISPLAY_NAMES[low]
    if harness_labels and low in harness_labels:
        return harness_labels[low]
    # Fallback legible: quitar org/ y capitalizar tokens conservando acrónimos y tamaños (35B, 120B, 1T)
    tail = norm.split("/")[-1]
    is_free = tail.endswith(":free")
    if is_free:
        tail = tail[:-5]
    parts = [p for p in re.split(r"[-_]+", tail) if p]
    out = []
    for p in parts:
        pl = p.lower()
        if pl in _ACRONYMS:
            out.append(_ACRONYMS[pl])
        elif re.match(r"^\d+(\.\d+)?[bmt]$", pl):
            out.append(p.upper())
        elif re.match(r"^a\d+b$", pl):
            out.append(p.upper())
        elif re.match(r"^m\d+(\.\d+)?$", pl):
            out.append("M" + p[1:])
        else:
            out.append(p.capitalize())
    label = " ".join(out) or norm
    if is_free:
        label += " (Free)"
    return label
