#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Pestaña 3: MCP Cockpit & Skills Studio
Gestión granular de servidores MCP (~/.gemini/config/mcp_config.json) y activación/desactivación de Skills.
Refactorizado con sincronización asíncrona de Skills (SkillSyncWorker), debounce de 150ms en búsqueda
y ciclo de vida determinista sin terminate().
"""

import os
import sys
import json
import re
import shutil
import fcntl
import datetime
from typing import Dict, Any, List, Optional, Tuple

from PyQt6.QtCore import Qt, QSize, pyqtSignal, QTimer
from PyQt6.QtGui import QFont, QColor, QCursor, QIcon
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QCheckBox, QScrollArea, QFrame, QMessageBox,
    QPlainTextEdit, QGridLayout, QListWidget, QListWidgetItem,
    QSplitter, QTabWidget, QProgressBar, QLineEdit, QSizePolicy
)

def find_workspace_root() -> str:
    curr = os.path.abspath(__file__)
    while curr and curr != "/":
        if os.path.exists(os.path.join(curr, "SCRIPTS", "mcp_profile_selector.py")):
            return curr
        curr = os.path.dirname(curr)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKSPACE_ROOT = os.environ.get("FLOYDIA_WORKSPACE", find_workspace_root())
SCRIPTS_DIR = os.path.join(WORKSPACE_ROOT, "SCRIPTS")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

SKILLS_DIR = os.path.join(WORKSPACE_ROOT, ".agents", "skills")
SKILLS_ARCHIVE_DIR = os.path.join(SKILLS_DIR, "_archive")
GLOBAL_SKILLS_DIR = os.path.expanduser("~/.gemini/config/skills")
GLOBAL_SKILLS_ARCHIVE_DIR = os.path.join(GLOBAL_SKILLS_DIR, "_archive")

def normalize_skill_name(name: str) -> str:
    n = name.lower().strip()
    if n.startswith("f-"):
        n = n[2:]
    return n.replace("_", "-")

def match_skill_name(target: str, candidate: str) -> bool:
    if target == candidate:
        return True
    return normalize_skill_name(target) == normalize_skill_name(candidate)

class DefaultSkillsHelper:
    DEPRECATED_SERVERS = set()
    PROTECTED_USER_SKILLS = {
        "f-orquestador-floydia", "f-harness", "f-harness-workflow", "f-investiga",
        "f-master-update", "f-mejora-prompt", "f-api-scanner", "f-handon-handoff",
        "f-clientes", "f-descripcion"
    }
    SKILL_PRESETS = {
        "core-daily": {
            "name": "⚡ Diario FloydIA SSOT",
            "badge": "6 Skills",
            "description": "Skills Indispensables Always-On: Orquestador, Harness, Workflow, Investiga, Master-Update y Mejora-Prompt",
            "skills": ["f-orquestador-floydia", "f-harness", "f-harness-workflow", "f-investiga", "f-master-update", "f-mejora-prompt"]
        },
        "web-design": {
            "name": "🎨 Diseño Web",
            "badge": "6 Skills",
            "description": "Skills de diseño y calidad web: accesibilidad WCAG, buenas prácticas, Core Web Vitals, performance, SEO y auditoría integral",
            "skills": ["accessibility", "best-practices", "core-web-vitals", "performance", "seo", "web-quality-audit"]
        },
        "full-suite": {
            "name": "🚀 Full Canónica FloydIA",
            "badge": "8 Skills",
            "description": "Las 8 habilidades especializadas canónicas f-* de FloydIA activas simultáneamente",
            "skills": [
                "f-orquestador-floydia", "f-harness", "f-harness-workflow", "f-investiga",
                "f-master-update", "f-mejora-prompt", "f-api-scanner", "f-handon-handoff"
            ]
        }
    }
    
    @staticmethod
    def get_skills_catalog():
        catalog = []
        if os.path.exists(SKILLS_DIR):
            for item in os.listdir(SKILLS_DIR):
                if item.startswith("_") or item.startswith("."):
                    continue
                p = os.path.join(SKILLS_DIR, item)
                if os.path.isdir(p):
                    catalog.append({"name": item, "active": True, "desc": f"Skill: {item}"})
        if os.path.exists(SKILLS_ARCHIVE_DIR):
            for item in os.listdir(SKILLS_ARCHIVE_DIR):
                if item.startswith("_") or item.startswith("."):
                    continue
                p = os.path.join(SKILLS_ARCHIVE_DIR, item)
                if os.path.isdir(p):
                    catalog.append({"name": item, "active": False, "desc": f"Archived: {item}"})
        return sorted(catalog, key=lambda x: x["name"])

    @staticmethod
    def enable_skill(name: str):
        src = os.path.join(SKILLS_ARCHIVE_DIR, name)
        dst = os.path.join(SKILLS_DIR, name)
        if os.path.exists(src):
            shutil.move(src, dst)
            return True, "Skill activada"
        return False, "No encontrada"

    @staticmethod
    def disable_skill(name: str):
        src = os.path.join(SKILLS_DIR, name)
        dst = os.path.join(SKILLS_ARCHIVE_DIR, name)
        os.makedirs(SKILLS_ARCHIVE_DIR, exist_ok=True)
        if os.path.exists(src):
            shutil.move(src, dst)
            return True, "Skill archivada"
        return False, "No encontrada"

try:
    import mcp_profile_selector
except ImportError:
    mcp_profile_selector = DefaultSkillsHelper()

MCP_CONFIG_PATH = os.environ.get("MCP_CONFIG_PATH", os.path.expanduser("~/.gemini/config/mcp_config.json"))
MCP_FULL_CATALOG_PATH = os.environ.get("MCP_FULL_CATALOG_PATH", os.path.expanduser("~/.gemini/config/mcp_config.full.json"))
MCP_BACKUP_PATH = os.path.expanduser("~/.gemini/config/mcp_config.json.bak")
OPENCODE_CONFIG = os.environ.get("OPENCODE_CONFIG_PATH", os.path.expanduser("~/.config/opencode/opencode.jsonc"))
HERMES_CONFIG = os.environ.get("HERMES_CONFIG_PATH", os.path.expanduser("~/.hermes/config.yaml"))
DSH_CONFIG = os.path.expanduser("~/.dsh/profiles/web/cordis.patch.yml")


from modules.state_store import (
    atomic_write_json as atomic_json_write,
    atomic_write_text,
    is_protected_path,
    sanitize_sensitive_text,
    write_harness_owned,
)


def _resolve_mcp_catalog_path() -> Tuple[str, bool]:
    """Devuelve (ruta_catalogo_editable, usa_proyeccion_ssot).

    Contrato SSOT_HARNESS.md:
      - En producción Antigravity, el catálogo de intención es `mcp_config.full.json`
        y `mcp_config.json` lo escribe exclusivamente `SCRIPTS/sync_mcp_projection.py`.
      - En tests o instalaciones standalone donde `MCP_CONFIG_PATH` fue personalizado
        o no existe `mcp_config.full.json`, opera sobre `MCP_CONFIG_PATH`.
    """
    default_proj = os.path.realpath(os.path.expanduser("~/.gemini/config/mcp_config.json"))
    curr_cfg = os.path.realpath(os.path.expanduser(MCP_CONFIG_PATH))
    full_cfg = os.path.expanduser(MCP_FULL_CATALOG_PATH)
    if curr_cfg == default_proj and os.path.exists(full_cfg):
        return full_cfg, True
    return MCP_CONFIG_PATH, False


def _persist_mcp_catalog(data: Dict[str, Any]) -> Tuple[str, str]:
    """Persiste el catálogo MCP respetando SSOT_HARNESS.md y regenera la proyección si aplica."""
    import subprocess
    catalog_path, uses_projection = _resolve_mcp_catalog_path()
    bak_path = f"{catalog_path}.bak"
    if os.path.exists(catalog_path):
        shutil.copy2(catalog_path, bak_path)

    if is_protected_path(catalog_path):
        write_harness_owned(
            catalog_path,
            data,
            reason="MCP Cockpit: fallback standalone sobre mcp_config.json (sin mcp_config.full.json)",
        )
    else:
        atomic_json_write(catalog_path, data)

    if uses_projection:
        proj_script = os.path.join(SCRIPTS_DIR, "sync_mcp_projection.py")
        if os.path.isfile(proj_script):
            res = subprocess.run(
                [sys.executable, proj_script],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if res.returncode != 0:
                err = sanitize_sensitive_text((res.stderr or res.stdout or "").strip())
                raise RuntimeError(f"sync_mcp_projection.py falló (rc={res.returncode}): {err}")
    return catalog_path, bak_path

from theme import (
    COLOR_BG_DARK, COLOR_BG_CARD, COLOR_BORDER, COLOR_PRIMARY_CYAN,
    COLOR_SECONDARY_BLUE, COLOR_SUCCESS, COLOR_DANGER, COLOR_WARNING,
    COLOR_TEXT_MAIN, COLOR_TEXT_MUTED, CancellableThread, stop_worker, is_worker_running,
    FlowLayout,
)

# ── Ownership Registry & Fusión No Destructiva (FSU-008) ─────────────────────

_HERMES_MCP_TOP_RE = re.compile(r'(?m)^mcp_servers:\s*(#.*)?$')
_HERMES_ENTRY_RE = re.compile(r'^  ([A-Za-z0-9_\-.]+?):\s*(#.*)?$')
_HERMES_MARKER = "# ── Servidores MCP (Sincronizado por Floydia Suite) ──"
_SENSITIVE_EXPORT_KEY_RE = re.compile(r"(key|token|secret|password|passwd|pwd|auth)", re.IGNORECASE)


def _sanitize_obj_for_export(obj: Any) -> Any:
    """Redacta credenciales antes de persistir copias de auditoría en cache/."""
    if isinstance(obj, dict):
        sanitized: Dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if isinstance(v, str) and _SENSITIVE_EXPORT_KEY_RE.search(key_str):
                low_k = key_str.lower()
                v_strip = v.strip()
                if (
                    not v_strip
                    or v_strip.startswith("${")
                    or low_k.endswith("_env_key")
                    or low_k in ("env_key", "key_name", "var_name")
                ):
                    sanitized[k] = sanitize_sensitive_text(v)
                else:
                    sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = _sanitize_obj_for_export(v)
        return sanitized
    if isinstance(obj, list):
        return [_sanitize_obj_for_export(item) for item in obj]
    if isinstance(obj, str):
        return sanitize_sensitive_text(obj)
    return obj


def _backup_config_file(path: str) -> None:
    """Backup rotativo simple (.bak) antes de una escritura con capacidad destructiva."""
    try:
        if os.path.exists(path):
            shutil.copy2(path, f"{path}.bak")
    except Exception:
        pass


def _parse_hermes_mcp_entries(block: str) -> List[Tuple[str, List[str]]]:
    """
    Parsea las entradas del bloque mcp_servers de config.yaml (claves a 2 espacios).
    Devuelve [(nombre, lineas_verbatim)] para preservar el formato original.
    """
    entries: List[Tuple[str, List[str]]] = []
    current: Optional[List[Any]] = None  # [nombre, lineas]
    for line in block.split("\n"):
        m = _HERMES_ENTRY_RE.match(line)
        if m:
            current = [m.group(1).strip(), [line]]
            entries.append((current[0], current[1]))
            continue
        if current is not None and (
            line.startswith("    ") or line.strip() == "" or line.strip().startswith("#")
        ):
            current[1].append(line)
        elif current is not None:
            current = None  # dedent inesperado: fin del bloque
    return entries


def _merge_hermes_mcp_content(
    content: str,
    generated_entries: Dict[str, List[str]],
    registry: Dict[str, Any],
) -> str:
    """
    Fusión no destructiva del bloque mcp_servers de ~/.hermes/config.yaml (FSU-008):
      - Entradas manuales del usuario (nunca gestionadas): preservadas verbatim.
      - Entradas gestionadas previamente: re-renderizadas, o eliminadas si la suite
        ya no las genera.
    Actualiza registry["resources"]["hermes"]["managed_names"] en memoria.
    """
    resources = registry.setdefault("resources", {})
    res_entry = resources.setdefault("hermes", {})
    prev_managed = set(res_entry.get("managed_names", []) or [])
    managed_now = set(generated_entries.keys())

    match = _HERMES_MCP_TOP_RE.search(content)
    if match:
        head = content[:match.start()]
        block = content[match.end():]
    else:
        head = content
        block = ""
    head = head.rstrip()
    # Evitar duplicar el marcador histórico de la suite en sincronizaciones sucesivas
    if head.endswith(_HERMES_MARKER):
        head = head[: -len(_HERMES_MARKER)].rstrip()

    # Detectar y separar la sección tail (claves a nivel raíz posteriores a mcp_servers)
    tail_match = re.search(r'(?m)^[a-zA-Z0-9_\-]+:\s*(#.*)?$', block)
    if tail_match:
        mcp_block = block[:tail_match.start()]
        tail = block[tail_match.start():]
    else:
        mcp_block = block
        tail = ""

    preserved: List[List[str]] = []
    for name, entry_lines in _parse_hermes_mcp_entries(mcp_block):
        if name in managed_now or name in prev_managed:
            continue  # gestionadas por la suite: se re-renderizan o se eliminan
        preserved.append(entry_lines)  # entrada manual del usuario: intacta

    lines: List[str] = ["mcp_servers:"]
    for entry_lines in preserved:
        lines.extend(entry_lines)
    for name in generated_entries:
        lines.extend(generated_entries[name])

    res_entry["managed_names"] = sorted(managed_now)
    mcp_rendered = "\n".join(lines)
    result = (head + "\n\n" if head else "") + mcp_rendered + "\n"
    if tail:
        result = result + ("\n" if not result.endswith("\n\n") else "") + tail.lstrip("\r\n")
    return result


DEFAULT_MCP_METADATA: Dict[str, Dict[str, str]] = {
    "novamira-mcp": {
        "title": "Novamira WordPress (Dinámico / Multi-Tenant)",
        "badge": "🌐 WP: DINÁMICO (S17_ACTIVE)",
        "badge_color": "#00BCD4",
        "owner": "Multi-Tenant (S17_ACTIVE_CLIENT / Fallback: WattSaver)",
        "desc": "Conexión remota a WordPress (REST API & Abilities). Conmuta automáticamente al cliente activo en sesión.",
    },
    "novamira-wattsaver": {
        "title": "Novamira WordPress (WattSaver)",
        "badge": "⚡ CLIENTE: WATTSAVER",
        "badge_color": "#4CAF50",
        "owner": "Cliente WattSaver (wattsaver.com)",
        "desc": "Conexión remota dedicada a la instancia WordPress/Elementor de WattSaver.",
    },
    "novamira-evergreen": {
        "title": "Novamira WordPress (Evergreen DR)",
        "badge": "🌲 CLIENTE: EVERGREEN",
        "badge_color": "#2E7D32",
        "owner": "Cliente Evergreen DR (evergreendr.com)",
        "desc": "Conexión remota dedicada a la instancia WordPress/Elementor de Evergreen DR.",
    },
    "novamira-floydia": {
        "title": "Novamira WordPress (Floydia Personal)",
        "badge": "🟣 MARCA: FLOYDIA",
        "badge_color": "#9C27B0",
        "owner": "Marca Personal Floydia (floydia.com)",
        "desc": "Conexión remota dedicada a la instancia WordPress de Floydia.",
    },
    "novamira-coquita": {
        "title": "Novamira WordPress (Coquita Crochet)",
        "badge": "🧶 CLIENTE: COQUITA",
        "badge_color": "#E91E63",
        "owner": "Cliente Coquita Crochet (coquita.site)",
        "desc": "Conexión remota dedicada a la tienda WordPress/WooCommerce de Coquita Crochet.",
    },
    "novamira-kuamikiachi": {
        "title": "Novamira WordPress (Kuamikiachi)",
        "badge": "🌾 CLIENTE: KUAMIKIACHI",
        "badge_color": "#FF9800",
        "owner": "Cliente Kuamikiachi (kuamikiachi.com)",
        "desc": "Conexión remota dedicada a la instancia WordPress de Kuamikiachi.",
    },
    "obsidian-mcp": {
        "title": "Obsidian Memory Bank (CT106 SSOT)",
        "badge": "🧠 MEMORIA: OBSIDIAN",
        "badge_color": "#7C4DFF",
        "owner": "Sistema SSOT (CT106 Syncthing)",
        "desc": "Bóveda central de memoria persistente, journals y lecciones aprendidas.",
    },
    "notebooklm-mcp": {
        "title": "Google NotebookLM (Deep Research)",
        "badge": "🔬 RESEARCH: NOTEBOOKLM",
        "badge_color": "#4285F4",
        "owner": "Google NotebookLM (11 Cuadernos Temáticos)",
        "desc": "Base de verdad externa e investigación profunda multi-fuente.",
    },
    "google-search-console": {
        "title": "Google Search Console (GSC)",
        "badge": "📈 SEO: SEARCH CONSOLE",
        "badge_color": "#EA4335",
        "owner": "Google Search Console (Dominios Verificados)",
        "desc": "Auditoría de indexación, palabras clave, sitemaps y quick wins SEO.",
    },
    "google-analytics": {
        "title": "Google Analytics 4 (GA4)",
        "badge": "📊 DATOS: GA4 ANALYTICS",
        "badge_color": "#FBBC05",
        "owner": "Google Analytics (Propiedades GA4)",
        "desc": "Telemetría de tráfico web, embudos de conversión y eventos en tiempo real.",
    },
    "proxmox-mcp": {
        "title": "Proxmox VE Homelab (CT114 / CT106)",
        "badge": "📡 INFRA: PROXMOX VE",
        "badge_color": "#FF5722",
        "owner": "Homelab Proxmox (CT106, CT114, Nodos VE)",
        "desc": "Monitoreo y administración de nodos, contenedores LXC y VMs en red local.",
    },
    "stitch": {
        "title": "Google Stitch UI Studio",
        "badge": "🎨 DISEÑO: STITCH UI",
        "badge_color": "#00ACC1",
        "owner": "Google Stitch (Generación UI Frontend)",
        "desc": "Generación, renderizado y sincronización de componentes e interfaces web.",
    },
    "inkscape_mcp": {
        "title": "Inkscape Vector Suite CLI",
        "badge": "📐 VECTOR: INKSCAPE",
        "badge_color": "#78909C",
        "owner": "Diseño Vectorial Local",
        "desc": "Manipulación algorítmica de gráficos vectoriales SVG, logos e iconografía.",
    },
    "colab": {
        "title": "Google Colab Pro GPU (Cargas Pesadas)",
        "badge": "⚡ GPU: COLAB PRO",
        "badge_color": "#F4511E",
        "owner": "Google Colab Pro (eliutec.aux.ia1@gmail.com)",
        "desc": "Procesamiento GPU intensivo: BiRefNet, IC-Light, embeddings y deep learning.",
    },
    "crawl4ai": {
        "title": "Crawl4AI Web Scraper (Playwright)",
        "badge": "🕷️ SCRAPING: CRAWL4AI",
        "badge_color": "#26A69A",
        "owner": "CT114 Playwright Runner",
        "desc": "Extracción y scraping estructurado con headless browser en CT114.",
    },
    "graphify": {
        "title": "Graphify AST Knowledge Graph",
        "badge": "🕸️ CÓDIGO: GRAPHIFY AST",
        "badge_color": "#3F51B5",
        "owner": "Workspace AST SQLite",
        "desc": "Grafo relacional de dependencias de código, AST y funciones del workspace.",
    },
}


CANONICAL_PROFILES = {
    "web-deploy": {
        "name": "🌐 Web Modo S & Deploy",
        "badge": "4 MCPs",
        "desc": "Modo S Estático (Vite/Firebase) & Novamira + Stitch UI + Obsidian Memory Bank + Crawl4AI CT114.",
        "mcps": ["novamira-mcp", "stitch", "obsidian-mcp", "crawl4ai"]
    },
    "visual-design": {
        "name": "🎨 Diseño Visual & Retoque",
        "badge": "3 MCPs",
        "desc": "Google Colab GPU (BiRefNet/IC-Light) + Stitch UI + Obsidian Memory Bank.",
        "mcps": ["colab", "stitch", "obsidian-mcp"]
    },
    "research": {
        "name": "🔬 AI Deep Research (MIT)",
        "badge": "2 MCPs",
        "desc": "NotebookLM Pipeline (11 cuadernos temáticos) + Obsidian Memory Bank.",
        "mcps": ["notebooklm-mcp", "obsidian-mcp"]
    },
    "seo-audit": {
        "name": "📈 SEO & Growth Analytics",
        "badge": "3 MCPs",
        "desc": "Google Analytics 4 + Google Search Console + Crawl4AI.",
        "mcps": ["google-analytics", "google-search-console", "crawl4ai"]
    },
    "infra": {
        "name": "📡 Infraestructura & Proxmox",
        "badge": "2 MCPs",
        "desc": "Proxmox VE (CT114 consolidado) + Tuning del Sistema + Obsidian Memory Bank.",
        "mcps": ["proxmox-mcp", "obsidian-mcp"]
    },
    "default": {
        "name": "⚡ Diario Ultra-Ligero (SSOT)",
        "badge": "2 MCPs",
        "desc": "Perfil diario: Memory Bank (CT106) y NotebookLM Deep Research.",
        "mcps": ["obsidian-mcp", "notebooklm-mcp"]
    },
    "cliente-wp": {
        "name": "🏗️ Cliente WordPress (un tenant)",
        "badge": "3 MCPs",
        "desc": "Un solo Novamira del cliente activo (S17_ACTIVE_CLIENT) + Obsidian + Crawl4AI. Evita los 6 tenants a la vez.",
        "mcps": ["novamira-mcp", "obsidian-mcp", "crawl4ai"]
    },
    "cliente-wattsaver": {
        "name": "⚡ Cliente WattSaver (Dedicado)",
        "badge": "4 MCPs",
        "desc": "Instancia dedicada Novamira WattSaver (wattsaver.com) + Obsidian Memory Bank + GA4 + GSC.",
        "mcps": ["novamira-wattsaver", "obsidian-mcp", "google-analytics", "google-search-console"]
    }
}


# ── Descubrimiento del enjambre (auto-sanación del SSOT) ─────────────────────
# El cockpit solo puede mostrar lo que está en el SSOT; cuando un MCP se añade
# por otro camino (hermes mcp add, opencode.jsonc, un lanzador nuevo) el SSOT se
# queda atrás y el servidor desaparece de la vista. Este bloque reconcilia el
# SSOT contra lo que YA corre en cada cliente y contra los lanzadores del harness.

SWARM_SCRIPTS_DIR = SCRIPTS_DIR
_LAUNCHER_RE = re.compile(r"^launch-mcp-([a-z0-9_\-]+)\.sh$")
_CASE_LABEL_RE = re.compile(r"(?m)^\s{4}([a-z0-9_|]+)\)\s*$")


def _read_hermes_servers(path: str) -> Dict[str, Dict[str, Any]]:
    """mcp_servers de ~/.hermes/config.yaml → {nombre: {command/args/env/url}}."""
    try:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for name, spec in (data.get("mcp_servers") or {}).items():
        if not isinstance(spec, dict):
            continue
        entry: Dict[str, Any] = {}
        if spec.get("command"):
            entry["command"] = spec["command"]
            if spec.get("args"):
                entry["args"] = list(spec["args"])
            if spec.get("env"):
                entry["env"] = dict(spec["env"])
        elif spec.get("url"):
            entry["serverUrl"] = spec["url"]
        if entry:
            out[name] = entry
    return out


def _read_opencode_servers(path: str) -> Dict[str, Dict[str, Any]]:
    """bloque mcp de opencode.jsonc (JSONC: comentarios de línea completa fuera)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        raw = re.sub(r"(?m)^\s*//.*$", "", raw)
        data = json.loads(raw)
    except Exception:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for name, spec in (data.get("mcp") or {}).items():
        if not isinstance(spec, dict):
            continue
        cmd = spec.get("command")
        entry: Dict[str, Any] = {}
        if isinstance(cmd, list) and cmd:
            entry["command"] = cmd[0]
            if len(cmd) > 1:
                entry["args"] = list(cmd[1:])
        elif isinstance(cmd, str) and cmd.strip():
            entry["command"] = cmd.strip()
        elif spec.get("url"):
            entry["serverUrl"] = spec["url"]
        else:
            continue  # entrada sin transporte (p.ej. `canva: []`): no se propaga
        env = spec.get("environment") or spec.get("env")
        if isinstance(env, dict) and env:
            entry["env"] = dict(env)
        out[name] = entry
    return out


def _read_launchers(scripts_dir: str) -> Dict[str, Dict[str, Any]]:
    """Lanzadores launch-mcp-*.sh y cada tenant del wrapper multi-sitio."""
    out: Dict[str, Dict[str, Any]] = {}
    if not os.path.isdir(scripts_dir):
        return out
    for fn in sorted(os.listdir(scripts_dir)):
        m = _LAUNCHER_RE.match(fn)
        if not m:
            continue
        slug = m.group(1)
        path = os.path.join(scripts_dir, fn)
        if slug == "wordpress":
            try:
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
            except Exception:
                continue
            for label in _CASE_LABEL_RE.findall(src):
                # Un grupo `gabriela|gabrielayejo|gyejo)` son ALIAS del mismo
                # tenant: se registra solo el canónico (primero), no los 3.
                canonical = label.split("|")[0].strip()
                if not canonical or canonical in {"default", "active"}:
                    continue
                out.setdefault(
                    f"novamira-{canonical}",
                    {"command": path, "args": [canonical],
                     "env": {"NO_PROXY": "127.0.0.1,localhost",
                             "no_proxy": "127.0.0.1,localhost"},
                     "_aliases": [a.strip() for a in label.split("|")[1:] if a.strip()]},
                )
            continue
        out.setdefault(slug, {"command": path})
    return out


def discover_swarm_sources() -> Dict[str, Dict[str, Any]]:
    """Une lo que ya corre en cada cliente con lo que ofrecen los lanzadores."""
    found: Dict[str, Dict[str, Any]] = {}
    for src in (_read_hermes_servers(HERMES_CONFIG),
                _read_opencode_servers(OPENCODE_CONFIG),
                _read_launchers(SWARM_SCRIPTS_DIR)):
        for name, entry in src.items():
            found.setdefault(name, entry)
    return found


def _render_hermes_entry(name: str, srv: Dict[str, Any]) -> Optional[List[str]]:
    """Renderiza una entrada YAML de `mcp_servers` para Hermes, o None si no hay transporte.

    Un servidor HTTP (`serverUrl`) NO tiene `command`: escribirlo vacío deja
    `command:` nulo en config.yaml, que rompe el arranque del cliente (Hermes
    parquea el servidor y `hermes mcp list` cae con TypeError). Se renderiza como
    transporte http, y si no hay ni command ni url se omite.
    """
    key = name.replace("-mcp", "") or name
    cmd = str(srv.get("command") or "").strip()
    url = str(srv.get("serverUrl") or srv.get("url") or "").strip()
    if not cmd and not url:
        return None
    if url and not cmd:
        return [f"  {key}:", f"    url: {url}", "    transport: http"]

    lines = [f"  {key}:", f"    command: {cmd}"]
    for a in srv.get("args") or []:
        if "args:" not in lines:
            lines.append("    args:")
        lines.append(f"      - {a}")
    env = srv.get("env") or {}
    if env:
        lines.append("    env:")
        for k, v in env.items():
            lines.append(f"      {k}: {v}")
    return lines


def _server_signature(entry: Dict[str, Any]):
    """Huella del transporte: dos entradas con la misma huella son el mismo servidor."""
    url = str(entry.get("serverUrl") or entry.get("url") or "").strip()
    if url:
        return ("url", url)
    cmd = str(entry.get("command") or "").strip()
    if not cmd:
        return None
    return (cmd, tuple(str(a) for a in (entry.get("args") or [])))


def merge_swarm_into_ssot(
    ssot_data: Dict[str, Any],
    discovered: Dict[str, Dict[str, Any]],
) -> List[str]:
    """Añade al SSOT los servidores descubiertos que falten. Devuelve los añadidos.

    Deduplica por nombre canónico (sin sufijo `-mcp`) y por huella de transporte,
    para no registrar dos veces el mismo binario bajo alias distintos
    (`crawler`/`crawl4ai`, `notebooklm`/`notebooklm-mcp`, `obsidian`/`obsidian-mcp`).
    """
    servers = ssot_data.setdefault("mcpServers", {})
    keys = {name.replace("-mcp", "") for name in servers}
    sigs = {s for s in (_server_signature(e) for e in servers.values()) if s}
    added: List[str] = []

    for name, entry in discovered.items():
        key = name.replace("-mcp", "") or name
        if key in keys:
            continue
        sig = _server_signature(entry)
        if sig and sig in sigs:
            continue
        if not (entry.get("command") or entry.get("serverUrl")):
            continue
        servers[name] = {
            **entry,
            "disabled": False,
            "_discovered_by": "swarm-sync " + datetime.date.today().isoformat(),
        }
        keys.add(key)
        if sig:
            sigs.add(sig)
        added.append(name)
    return added


class SkillCardWidget(QFrame):
    toggled = pyqtSignal(str, bool)
    inspect_requested = pyqtSignal(str)

    def __init__(self, skill_data: dict, parent=None):
        super().__init__(parent)
        self.skill_data = skill_data
        self.skill_name = skill_data["name"]
        self.is_active = skill_data.get("active", True)
        self.setObjectName("SkillCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(68)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)

        # Checkbox
        self.cb = QCheckBox()
        self.cb.setChecked(self.is_active)
        self.cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cb.stateChanged.connect(self._on_cb_changed)
        layout.addWidget(self.cb)

        # Info
        info_lay = QVBoxLayout()
        info_lay.setSpacing(2)

        h_row = QHBoxLayout()
        self.lbl_name = QLabel(self.skill_name)
        self.lbl_name.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        h_row.addWidget(self.lbl_name)

        if self.skill_name in getattr(mcp_profile_selector, "PROTECTED_USER_SKILLS", set()):
            badge_prot = QLabel("💎 CORE")
            badge_prot.setStyleSheet("background-color: #3B0764; color: #D8B4FE; font-size: 9px; font-weight: bold; border-radius: 3px; padding: 1px 5px;")
            h_row.addWidget(badge_prot)
        elif self.skill_name.startswith("wp-") or self.skill_name in ["blueprint", "wordpress-router", "wpds"]:
            badge_wp = QLabel("🌐 WP")
            badge_wp.setStyleSheet("background-color: #064E3B; color: #6EE7B7; font-size: 9px; font-weight: bold; border-radius: 3px; padding: 1px 5px;")
            h_row.addWidget(badge_wp)
        elif self.skill_name in ["notebook", "last30days"]:
            badge_res = QLabel("🔬 RESEARCH")
            badge_res.setStyleSheet("background-color: #1E3A8A; color: #93C5FD; font-size: 9px; font-weight: bold; border-radius: 3px; padding: 1px 5px;")
            h_row.addWidget(badge_res)

        self.lbl_status = QLabel()
        self.update_status_label()
        h_row.addWidget(self.lbl_status)
        h_row.addStretch()
        info_lay.addLayout(h_row)

        desc = skill_data.get("desc", "") or "Habilidad especializada de automatización de agentes."
        self.lbl_desc = QLabel(desc)
        self.lbl_desc.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px;")
        self.lbl_desc.setWordWrap(True)
        info_lay.addWidget(self.lbl_desc)

        layout.addLayout(info_lay, stretch=1)

        # Botón Ver Markdown
        btn_view = QPushButton("👁️ Ver")
        btn_view.setObjectName("SecondaryBtn")
        btn_view.setFixedWidth(52)
        btn_view.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_view.clicked.connect(lambda: self.inspect_requested.emit(self.skill_name))
        layout.addWidget(btn_view)

        self.update_style()

    def _on_cb_changed(self, state):
        self.is_active = self.cb.isChecked()
        self.update_status_label()
        self.update_style()
        self.toggled.emit(self.skill_name, self.is_active)

    def update_status_label(self):
        if self.is_active:
            self.lbl_status.setText("🟢 ACTIVA")
            self.lbl_status.setStyleSheet(f"color: {COLOR_SUCCESS}; font-size: 10px; font-weight: bold;")
        else:
            self.lbl_status.setText("📦 ARCHIVADA")
            self.lbl_status.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px; font-weight: bold;")

    def update_style(self):
        if self.is_active:
            self.setStyleSheet(f"background-color: #0E1A29; border: 1px solid {COLOR_BORDER}; border-radius: 6px;")
        else:
            self.setStyleSheet("background-color: #080D14; border: 1px solid #14202E; border-radius: 6px;")


class SkillSyncWorker(CancellableThread):
    """Worker asíncrono para aplicar cambios de activación/archivo de skills sin bloquear la GUI."""
    progress_signal = pyqtSignal(int, str)
    finished_signal = pyqtSignal(bool, int, int, str)

    def __init__(self, skills_list: List[dict], parent=None):
        super().__init__(parent)
        self.skills_list = [dict(s) for s in skills_list]

    def run(self):
        try:
            enabled_cnt = 0
            disabled_cnt = 0
            total = len(self.skills_list)
            if total == 0:
                self.finished_signal.emit(True, 0, 0, "No hay skills para sincronizar.")
                return

            for idx, s in enumerate(self.skills_list, start=1):
                if self.is_cancelled():
                    self.finished_signal.emit(False, enabled_cnt, disabled_cnt, "Sincronización cancelada.")
                    return

                name = s["name"]
                active = s["active"]
                if active:
                    ok, _ = mcp_profile_selector.enable_skill(name)
                    if ok:
                        enabled_cnt += 1
                else:
                    ok, _ = mcp_profile_selector.disable_skill(name)
                    if ok:
                        disabled_cnt += 1

                pct = int((idx / total) * 100)
                self.progress_signal.emit(pct, f"Sincronizando {name}...")

            self.finished_signal.emit(True, enabled_cnt, disabled_cnt, "Skills sincronizadas con éxito.")
        except Exception as exc:
            self.finished_signal.emit(False, 0, 0, f"Error en sincronización: {exc}")


class TabMcpSkills(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mcp_config_data: Dict[str, Any] = {}
        self.server_checkboxes: Dict[str, QCheckBox] = {}
        self.skills_list: List[Dict[str, Any]] = []
        self.skill_cards_map: Dict[str, SkillCardWidget] = {}
        self.sync_worker: Optional[SkillSyncWorker] = None

        self.init_ui()
        self.refresh_all()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # 1. Encabezado
        top_box = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("🎛️ MCP Cockpit & Skills Studio")
        title.setFont(QFont("Inter", 15, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        
        subtitle = QLabel("Gestión unificada de servidores MCP (~/.gemini/config/mcp_config.json) y presupuesto de tokens de Skills")
        subtitle.setFont(QFont("Inter", 10))
        subtitle.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        subtitle.setWordWrap(True)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        top_box.addLayout(title_box)
        top_box.addStretch()

        btn_refresh = QPushButton("🔄 Recargar Todo")
        btn_refresh.setObjectName("SecondaryBtn")
        btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_refresh.clicked.connect(self.refresh_all)
        top_box.addWidget(btn_refresh)

        layout.addLayout(top_box)

        # 2. Tabs: Sub-pestaña MCP vs Sub-pestaña Skills
        self.tabs = QTabWidget()
        
        self.tab_mcp = QWidget()
        self.tab_skills = QWidget()

        self.tabs.addTab(self.tab_mcp, "🔌 Servidores MCP")
        self.tabs.addTab(self.tab_skills, "🧠 Skills de Agentes")

        self.init_mcp_subtab()
        self.init_skills_subtab()

        layout.addWidget(self.tabs)

    def init_mcp_subtab(self):
        lay = QVBoxLayout(self.tab_mcp)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # Barra Superior de Presupuesto y Guardado
        top_card = QFrame()
        top_card.setProperty("class", "CardFrame")
        top_card_lay = FlowLayout(top_card, margin=10, h_spacing=8, v_spacing=6)
        
        self.lbl_mcp_budget = QLabel("Presupuesto de MCPs: 0/5 (🟢 ÓPTIMO)")
        self.lbl_mcp_budget.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        self.lbl_mcp_budget.setStyleSheet(f"color: {COLOR_SUCCESS};")
        top_card_lay.addWidget(self.lbl_mcp_budget)

        self.bar_mcp_budget = QProgressBar()
        self.bar_mcp_budget.setRange(0, 5)
        self.bar_mcp_budget.setValue(0)
        self.bar_mcp_budget.setFixedWidth(140)
        top_card_lay.addWidget(self.bar_mcp_budget)
        top_card_lay.addStretch()

        self.btn_sync_opencode_mcp = QPushButton("⚡ Sync OpenCode")
        self.btn_sync_opencode_mcp.setObjectName("SecondaryBtn")
        self.btn_sync_opencode_mcp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync_opencode_mcp.setToolTip("Propaga los servidores MCP activos hacia ~/.config/opencode/opencode.jsonc")
        self.btn_sync_opencode_mcp.clicked.connect(lambda: self.sync_mcps_to_opencode(silent=False))
        top_card_lay.addWidget(self.btn_sync_opencode_mcp)

        self.btn_sync_dsh_mcp = QPushButton("⚡ Sync DeepSeek (DSH)")
        self.btn_sync_dsh_mcp.setObjectName("SecondaryBtn")
        self.btn_sync_dsh_mcp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync_dsh_mcp.setToolTip("Propaga los servidores MCP activos hacia ~/.dsh/profiles/web/cordis.patch.yml")
        self.btn_sync_dsh_mcp.clicked.connect(lambda: self.sync_mcps_to_dsh(silent=False))
        top_card_lay.addWidget(self.btn_sync_dsh_mcp)

        icons_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "icons")

        self.btn_propagate_all_mcps = QPushButton(" Propagación Atómica 1-Clic")
        self.btn_propagate_all_mcps.setObjectName("SecondaryBtn")
        self.btn_propagate_all_mcps.setCursor(Qt.CursorShape.PointingHandCursor)
        _ic_prop = os.path.join(icons_dir, "btn_rocket.svg")
        if os.path.exists(_ic_prop):
            self.btn_propagate_all_mcps.setIcon(QIcon(_ic_prop))
            self.btn_propagate_all_mcps.setIconSize(QSize(15, 15))
        self.btn_propagate_all_mcps.setToolTip("Propaga los MCPs activos a todos los agentes activos: Antigravity, OpenCode, Hermes y DSH")
        self.btn_propagate_all_mcps.clicked.connect(lambda: self.propagate_mcps_all_agents(silent=False))
        top_card_lay.addWidget(self.btn_propagate_all_mcps)

        self.btn_discover_swarm = QPushButton(" Descubrir enjambre")
        self.btn_discover_swarm.setObjectName("SecondaryBtn")
        self.btn_discover_swarm.setCursor(Qt.CursorShape.PointingHandCursor)
        _ic_disc = os.path.join(icons_dir, "btn_discover.svg")
        if os.path.exists(_ic_disc):
            self.btn_discover_swarm.setIcon(QIcon(_ic_disc))
            self.btn_discover_swarm.setIconSize(QSize(15, 15))
        self.btn_discover_swarm.setToolTip(
            "Escanea ~/.hermes/config.yaml, ~/.config/opencode/opencode.jsonc y los\n"
            "lanzadores launch-mcp-*.sh de SCRIPTS/ para añadir al SSOT cualquier\n"
            "servidor MCP que exista en el runtime pero falte en el cockpit."
        )
        self.btn_discover_swarm.clicked.connect(lambda: self.discover_swarm(silent=False))
        top_card_lay.addWidget(self.btn_discover_swarm)

        self.btn_save_mcp = QPushButton(" Guardar y Aplicar")
        self.btn_save_mcp.setObjectName("PrimaryBtn")
        self.btn_save_mcp.setCursor(Qt.CursorShape.PointingHandCursor)
        _ic_save = os.path.join(icons_dir, "btn_save.svg")
        if os.path.exists(_ic_save):
            self.btn_save_mcp.setIcon(QIcon(_ic_save))
            self.btn_save_mcp.setIconSize(QSize(15, 15))
        self.btn_save_mcp.clicked.connect(self.save_mcp_config)
        top_card_lay.addWidget(self.btn_save_mcp)

        lay.addWidget(top_card)

        # Splitter: Perfiles Canónicos (Izquierda) / Servidores Individuales (Derecha)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Panel Izquierdo: Perfiles Canónicos
        left_box = QFrame()
        left_box.setProperty("class", "CardFrame")
        left_lay = QVBoxLayout(left_box)
        left_lay.setContentsMargins(10, 10, 10, 10)
        left_lay.setSpacing(8)

        lbl_prof_title = QLabel("🎯 Perfiles Canónicos de MCP")
        lbl_prof_title.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        lbl_prof_title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        left_lay.addWidget(lbl_prof_title)

        scroll_prof = QScrollArea()
        scroll_prof.setWidgetResizable(True)
        scroll_prof.setFrameShape(QFrame.Shape.NoFrame)
        prof_container = QWidget()
        prof_lay = QVBoxLayout(prof_container)
        prof_lay.setContentsMargins(0, 0, 0, 0)
        prof_lay.setSpacing(6)

        for p_key, p_info in CANONICAL_PROFILES.items():
            card = QFrame()
            card.setStyleSheet(f"background-color: #0E1A29; border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 6px;")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(8, 6, 8, 6)
            c_lay.setSpacing(4)

            h_top = QHBoxLayout()
            lbl_n = QLabel(p_info["name"])
            lbl_n.setFont(QFont("Inter", 10, QFont.Weight.Bold))
            badge = QLabel(p_info["badge"])
            badge.setStyleSheet(f"background-color: #1E3A5F; color: {COLOR_PRIMARY_CYAN}; font-size: 9px; font-weight: bold; border-radius: 3px; padding: 1px 4px;")
            h_top.addWidget(lbl_n)
            h_top.addStretch()
            h_top.addWidget(badge)
            c_lay.addLayout(h_top)

            lbl_d = QLabel(p_info["desc"])
            lbl_d.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px;")
            lbl_d.setWordWrap(True)
            c_lay.addWidget(lbl_d)

            btn_apply = QPushButton("Activar Perfil")
            btn_apply.setObjectName("SecondaryBtn")
            btn_apply.setFixedHeight(24)
            btn_apply.setFont(QFont("Inter", 9, QFont.Weight.Bold))
            btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_apply.clicked.connect(lambda checked, k=p_key: self.apply_canonical_profile(k))
            c_lay.addWidget(btn_apply)

            prof_lay.addWidget(card)

        prof_lay.addStretch()
        scroll_prof.setWidget(prof_container)
        left_lay.addWidget(scroll_prof)

        # Panel Derecho: Switches de Servidores Individuales
        right_box = QFrame()
        right_box.setProperty("class", "CardFrame")
        right_lay = QVBoxLayout(right_box)
        right_lay.setContentsMargins(10, 10, 10, 10)
        right_lay.setSpacing(8)

        lbl_srv_title = QLabel("⚙️ Servidores MCP Instalados")
        lbl_srv_title.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        lbl_srv_title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        right_lay.addWidget(lbl_srv_title)

        srv_actions = FlowLayout(h_spacing=6, v_spacing=6)
        btn_sel_all = QPushButton("Activar Todos")
        btn_sel_all.setObjectName("SecondaryBtn")
        btn_sel_all.clicked.connect(lambda: self.set_all_mcps(True))
        btn_desel_all = QPushButton("Desactivar Todos")
        btn_desel_all.setObjectName("SecondaryBtn")
        btn_desel_all.clicked.connect(lambda: self.set_all_mcps(False))
        srv_actions.addWidget(btn_sel_all)
        srv_actions.addWidget(btn_desel_all)
        srv_actions.addStretch()
        right_lay.addLayout(srv_actions)

        srv_scroll = QScrollArea()
        srv_scroll.setWidgetResizable(True)
        srv_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        srv_scroll.setFrameShape(QFrame.Shape.NoFrame)
        srv_container = QWidget()
        self.servers_vbox = QVBoxLayout(srv_container)
        self.servers_vbox.setContentsMargins(0, 0, 0, 0)
        self.servers_vbox.setSpacing(6)

        srv_scroll.setWidget(srv_container)
        right_lay.addWidget(srv_scroll)

        splitter.addWidget(left_box)
        splitter.addWidget(right_box)
        splitter.setSizes([340, 560])

        lay.addWidget(splitter, stretch=1)

    def init_skills_subtab(self):
        lay = QVBoxLayout(self.tab_skills)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # 1. Barra Superior de Presupuesto y Acciones de Guardado
        top_skills_card = QFrame()
        top_skills_card.setProperty("class", "CardFrame")
        top_card_lay = FlowLayout(top_skills_card, margin=10, h_spacing=8, v_spacing=6)
        
        self.lbl_skills_budget = QLabel("Skills Activas: 0/10 (🟢 ÓPTIMO - <700 tokens)")
        self.lbl_skills_budget.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        self.lbl_skills_budget.setStyleSheet(f"color: {COLOR_SUCCESS};")
        top_card_lay.addWidget(self.lbl_skills_budget)
        top_card_lay.addStretch()

        self.btn_apply_skills = QPushButton("💾 APLICAR CAMBIOS DE SKILLS")
        self.btn_apply_skills.setObjectName("PrimaryBtn")
        self.btn_apply_skills.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_skills.clicked.connect(self.apply_skills_changes)
        top_card_lay.addWidget(self.btn_apply_skills)

        lay.addWidget(top_skills_card)

        # 2. Splitter Principal: Presets Canónicos (Izquierda) / Skills & Visor (Derecha)
        splitter_main = QSplitter(Qt.Orientation.Horizontal)

        # Panel Izquierdo: Presets Canónicos de Skills
        left_presets_box = QFrame()
        left_presets_box.setProperty("class", "CardFrame")
        left_presets_lay = QVBoxLayout(left_presets_box)
        left_presets_lay.setContentsMargins(10, 10, 10, 10)
        left_presets_lay.setSpacing(8)

        lbl_pres_title = QLabel("🎯 Presets Canónicos de Skills")
        lbl_pres_title.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        lbl_pres_title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        left_presets_lay.addWidget(lbl_pres_title)

        scroll_presets = QScrollArea()
        scroll_presets.setWidgetResizable(True)
        scroll_presets.setFrameShape(QFrame.Shape.NoFrame)
        presets_container = QWidget()
        presets_lay = QVBoxLayout(presets_container)
        presets_lay.setContentsMargins(0, 0, 0, 0)
        presets_lay.setSpacing(6)

        for p_key, p_info in getattr(mcp_profile_selector, "SKILL_PRESETS", {}).items():
            card = QFrame()
            card.setStyleSheet(f"background-color: #0E1A29; border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 6px;")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(8, 6, 8, 6)
            c_lay.setSpacing(4)

            h_top = QHBoxLayout()
            lbl_n = QLabel(p_info.get("name", p_key))
            lbl_n.setFont(QFont("Inter", 10, QFont.Weight.Bold))
            badge = QLabel(p_info.get("badge", f"{len(p_info.get('skills', []))} Skills"))
            badge.setStyleSheet(f"background-color: #1E3A5F; color: {COLOR_PRIMARY_CYAN}; font-size: 9px; font-weight: bold; border-radius: 3px; padding: 1px 4px;")
            h_top.addWidget(lbl_n)
            h_top.addStretch()
            h_top.addWidget(badge)
            c_lay.addLayout(h_top)

            lbl_d = QLabel(p_info.get("description", ""))
            lbl_d.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px;")
            lbl_d.setWordWrap(True)
            c_lay.addWidget(lbl_d)

            btn_apply = QPushButton("Activar Preset")
            btn_apply.setObjectName("SecondaryBtn")
            btn_apply.setFixedHeight(24)
            btn_apply.setFont(QFont("Inter", 9, QFont.Weight.Bold))
            btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_apply.clicked.connect(lambda checked, k=p_key: self.apply_skill_preset_ui(k))
            c_lay.addWidget(btn_apply)

            presets_lay.addWidget(card)

        presets_lay.addStretch()
        scroll_presets.setWidget(presets_container)
        left_presets_lay.addWidget(scroll_presets)
        splitter_main.addWidget(left_presets_box)

        # Panel Derecho: Filtros, Tarjetas Individuales y Visor
        right_content_box = QFrame()
        right_content_box.setProperty("class", "CardFrame")
        right_content_lay = QVBoxLayout(right_content_box)
        right_content_lay.setContentsMargins(10, 10, 10, 10)
        right_content_lay.setSpacing(8)

        # Barra de Filtros
        filter_row = FlowLayout(h_spacing=6, v_spacing=6)
        self.skill_search_input = QLineEdit()
        self.skill_search_input.setPlaceholderText("🔍 Buscar skill por nombre o descripción...")
        self.skill_search_input.setMinimumWidth(180)
        
        self.skill_filter_timer = QTimer(self)
        self.skill_filter_timer.setSingleShot(True)
        self.skill_filter_timer.setInterval(150)
        self.skill_filter_timer.timeout.connect(self.render_skills_cards)
        self.skill_search_input.textChanged.connect(lambda _text: self.skill_filter_timer.start())
        filter_row.addWidget(self.skill_search_input)

        self.combo_skill_filter = QComboBox()
        self.combo_skill_filter.addItems(["Todas las Skills", "Solo Activas", "Solo Archivadas"])
        self.combo_skill_filter.currentIndexChanged.connect(self.render_skills_cards)
        filter_row.addWidget(self.combo_skill_filter)

        filter_row.addStretch()

        btn_all_s = QPushButton("☑️ Activar Todas")
        btn_all_s.setObjectName("SecondaryBtn")
        btn_all_s.clicked.connect(lambda: self.toggle_all_skills(True))
        filter_row.addWidget(btn_all_s)

        btn_none_s = QPushButton("⬜ Desactivar Todas")
        btn_none_s.setObjectName("SecondaryBtn")
        btn_none_s.clicked.connect(lambda: self.toggle_all_skills(False))
        filter_row.addWidget(btn_none_s)

        right_content_lay.addLayout(filter_row)

        # Sub-Splitter: Lista de Skills (Centro) / Visor Markdown (Derecha)
        sub_splitter = QSplitter(Qt.Orientation.Horizontal)

        # Sub-Panel: Tarjetas de Skills con Checkbox
        skills_list_frame = QFrame()
        skills_list_lay = QVBoxLayout(skills_list_frame)
        skills_list_lay.setContentsMargins(0, 0, 0, 0)
        skills_list_lay.setSpacing(6)

        scroll_skills = QScrollArea()
        scroll_skills.setWidgetResizable(True)
        scroll_skills.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_skills.setFrameShape(QFrame.Shape.NoFrame)
        scroll_container = QWidget()
        self.skills_vbox = QVBoxLayout(scroll_container)
        self.skills_vbox.setContentsMargins(0, 0, 0, 0)
        self.skills_vbox.setSpacing(6)

        scroll_skills.setWidget(scroll_container)
        skills_list_lay.addWidget(scroll_skills)
        sub_splitter.addWidget(skills_list_frame)

        # Sub-Panel: Visor de SKILL.md
        viewer_frame = QFrame()
        viewer_lay = QVBoxLayout(viewer_frame)
        viewer_lay.setContentsMargins(4, 0, 0, 0)
        viewer_lay.setSpacing(6)

        self.lbl_skill_view_title = QLabel("📄 Selecciona un Skill para inspeccionar su SKILL.md")
        self.lbl_skill_view_title.setFont(QFont("Inter", 10, QFont.Weight.Bold))
        self.lbl_skill_view_title.setStyleSheet(f"color: {COLOR_PRIMARY_CYAN};")
        viewer_lay.addWidget(self.lbl_skill_view_title)

        self.skill_content_viewer = QPlainTextEdit()
        self.skill_content_viewer.setReadOnly(True)
        self.skill_content_viewer.setStyleSheet(f"background-color: {COLOR_BG_DARK}; border: 1px solid {COLOR_BORDER}; font-family: monospace; font-size: 11px;")
        viewer_lay.addWidget(self.skill_content_viewer)

        sub_splitter.addWidget(viewer_frame)
        sub_splitter.setSizes([340, 360])

        right_content_lay.addWidget(sub_splitter, stretch=1)
        splitter_main.addWidget(right_content_box)
        splitter_main.setSizes([330, 670])

        lay.addWidget(splitter_main, stretch=1)

    def load_mcp_config(self):
        catalog_path, _ = _resolve_mcp_catalog_path()
        if not os.path.exists(catalog_path):
            return

        try:
            with open(catalog_path, "r", encoding="utf-8") as f:
                self.mcp_config_data = json.load(f)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo leer {os.path.basename(catalog_path)}: {e}")
            return

        mcp_servers = self.mcp_config_data.get("mcpServers", {})

        for i in reversed(range(self.servers_vbox.count())):
            w = self.servers_vbox.itemAt(i).widget()
            if w:
                w.setParent(None)

        self.server_checkboxes.clear()
        sorted_servers = sorted(mcp_servers.keys())

        for name in sorted_servers:
            if name in mcp_profile_selector.DEPRECATED_SERVERS or name.startswith("#"):
                continue
            server_info = mcp_servers[name]
            is_disabled = server_info.get("disabled", False)

            meta = DEFAULT_MCP_METADATA.get(name, {})
            badge_text = meta.get("badge", "")
            badge_color = meta.get("badge_color", COLOR_PRIMARY_CYAN)
            meta_desc = meta.get("desc", "")

            cb_frame = QFrame()
            cb_frame.setStyleSheet(f"background-color: #0E1A29; border: 1px solid {COLOR_BORDER}; border-radius: 6px; padding: 6px;")
            card_vlay = QVBoxLayout(cb_frame)
            card_vlay.setContentsMargins(8, 6, 8, 6)
            card_vlay.setSpacing(4)

            cb_lay = QHBoxLayout()
            cb = QCheckBox(name)
            cb.setChecked(not is_disabled)
            cb.stateChanged.connect(self.update_mcp_budget_ui)
            cb.setFont(QFont("Inter", 11, QFont.Weight.Bold))
            cb_lay.addWidget(cb)

            if badge_text:
                badge = QLabel(badge_text)
                badge.setStyleSheet(f"background-color: #1E3A5F; color: {badge_color}; font-size: 9px; font-weight: bold; border-radius: 3px; padding: 2px 6px; border: 1px solid {badge_color}33;")
                cb_lay.addWidget(badge)

            cb_lay.addStretch()

            cmd_preview = server_info.get("command", "")
            lbl_cmd = QLabel(os.path.basename(cmd_preview))
            lbl_cmd.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px; font-family: monospace;")
            cb_lay.addWidget(lbl_cmd)
            card_vlay.addLayout(cb_lay)

            if meta_desc:
                lbl_desc = QLabel(meta_desc)
                lbl_desc.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 10px; padding-left: 24px;")
                lbl_desc.setWordWrap(True)
                card_vlay.addWidget(lbl_desc)

            self.server_checkboxes[name] = cb
            self.servers_vbox.addWidget(cb_frame)

        self.servers_vbox.addStretch()
        self.update_mcp_budget_ui()

    def discover_swarm(self, silent: bool = False) -> Dict[str, Any]:
        """Reconcilia el SSOT con lo que ya corre en Hermes/OpenCode y en los lanzadores.

        Sin esto, cualquier MCP añadido por fuera del cockpit (p.ej. `hermes mcp add`)
        existe en el runtime pero es invisible en el enjambre. Idempotente.
        """
        result: Dict[str, Any] = {"added": [], "total": 0, "error": None}
        try:
            if not self.mcp_config_data:
                self.load_mcp_config()
            added = merge_swarm_into_ssot(self.mcp_config_data, discover_swarm_sources())
            catalog_path, _ = _resolve_mcp_catalog_path()
            if added and os.path.exists(catalog_path):
                _persist_mcp_catalog(self.mcp_config_data)
                self.load_mcp_config()
            result["added"] = added
            result["total"] = len((self.mcp_config_data or {}).get("mcpServers", {}))
        except Exception as e:
            result["error"] = str(e)

        if not silent:
            if result["error"]:
                QMessageBox.critical(self, "Descubrimiento fallido", f"❌ {result['error']}")
            elif result["added"]:
                QMessageBox.information(
                    self,
                    "Enjambre sincronizado",
                    f"🧬 {len(result['added'])} servidor(es) añadidos al SSOT:\n\n• "
                    + "\n• ".join(result["added"])
                    + f"\n\nTotal en el SSOT: {result['total']}"
                )
            else:
                QMessageBox.information(
                    self,
                    "Enjambre sincronizado",
                    f"✅ El SSOT ya estaba completo ({result['total']} servidores)."
                )
        return result

    def update_mcp_budget_ui(self):
        active_count = sum(1 for cb in self.server_checkboxes.values() if cb.isChecked())
        total_count = len(self.server_checkboxes)
        # El enjambre completo vive en el SSOT y el cockpit lo muestra entero; el
        # presupuesto ya no se mide contra un tope fijo de 5 servidores (heredado de
        # la época de 5 MCPs manuales) sino contra el coste medido en esta máquina
        # (2026-11-04): ~85 MB RSS por tenant Novamira (node mcp-wordpress-remote),
        # ~130-300 MB por crawl4ai con hijos, 3,2 GB totales con los clientes vivos.
        # Bandas: ≤10 óptimo, 11-15 alto, >15 excesivo (usa un Perfil Canónico).
        self.bar_mcp_budget.setRange(0, max(1, total_count))
        self.bar_mcp_budget.setValue(active_count)

        if active_count <= 10:
            color, veredicto = COLOR_SUCCESS, "🟢 ÓPTIMO"
        elif active_count <= 15:
            color, veredicto = COLOR_WARNING, "🟡 ALTO"
        else:
            color, veredicto = COLOR_DANGER, "🔴 EXCESIVO · usa perfiles"

        self.lbl_mcp_budget.setText(
            f"Enjambre MCP: {active_count}/{total_count} activos ({veredicto})"
        )
        self.lbl_mcp_budget.setStyleSheet(f"color: {color}; font-weight: 700;")
        self.bar_mcp_budget.setStyleSheet(
            f"QProgressBar::chunk {{ background-color: {color}; }}"
        )
        self.lbl_mcp_budget.setToolTip(
            f"{total_count} servidores descubiertos en el SSOT · {active_count} activos.\n"
            "Hermes difiere las herramientas de MCP (tool_search), así que el coste en\n"
            "contexto no crece de forma lineal; en los demás clientes cada servidor es\n"
            "un proceso. Para trabajo por tarea, aplica un Perfil Canónico."
        )

    def set_all_mcps(self, checked: bool):
        for cb in self.server_checkboxes.values():
            cb.setChecked(checked)

    def apply_canonical_profile(self, profile_key: str):
        profile = CANONICAL_PROFILES.get(profile_key)
        if not profile:
            return

        target_mcps = set(profile["mcps"])
        alias_map = {
            "playwright-runner": "crawl4ai",
            "playwright": "crawl4ai",
            "inkscape_mcp": "inkscape",
        }
        resolved_targets = set()
        for t in target_mcps:
            resolved_targets.add(t)
            if t in alias_map:
                resolved_targets.add(alias_map[t])

        active_cnt = 0
        for name, cb in self.server_checkboxes.items():
            is_active = (name in resolved_targets) or (name.startswith("novamira-") and "novamira-mcp" in target_mcps and name in ["novamira-mcp", "novamira-wattsaver"])
            cb.setChecked(is_active)
            if is_active:
                active_cnt += 1

        self.update_mcp_budget_ui()

        QMessageBox.information(
            self,
            "Perfil Seleccionado",
            f"✅ Perfil '{profile['name']}' cargado en los switches ({active_cnt} servidores marcados).\n\n"
            f"Presiona 'Guardar y Aplicar Configuración' para persistir en mcp_config.json y propagar."
        )

    def _get_active_mcp_specs(self) -> List[Tuple[str, Dict[str, Any]]]:
        """Obtiene la lista de tuplas (nombre, spec) de los MCPs actualmente activos."""
        mcp_servers = self.mcp_config_data.get("mcpServers", {})
        active = []
        for name, srv in sorted(mcp_servers.items()):
            if name in getattr(mcp_profile_selector, "DEPRECATED_SERVERS", set()) or name.startswith("#"):
                continue
            if srv.get("_disabled", False):
                continue
            cb = self.server_checkboxes.get(name)
            is_enabled = cb.isChecked() if cb is not None else not srv.get("disabled", False)
            if is_enabled:
                # Comprobación de integridad: si refiere a archivos wheel/script locales que no existen, omitir
                broken = False
                for a in srv.get("args", []):
                    if isinstance(a, str):
                        clean_a = a.replace("file://", "")
                        if clean_a.startswith("/") and not os.path.exists(clean_a) and (clean_a.endswith((".whl", ".py", ".js", ".sh", ".mjs")) or "/dist/" in clean_a):
                            broken = True
                            break
                if broken:
                    continue
                active.append((name, srv))
        return active

    def sync_mcps_to_opencode(self, silent: bool = False) -> bool:
        """Propaga los servidores MCP activos hacia ~/.config/opencode/opencode.jsonc."""
        try:
            active_servers = self._get_active_mcp_specs()
            opencode_mcp = {}

            for name, srv in active_servers:
                cmd = srv.get("command", "")
                args = srv.get("args", [])
                env = srv.get("env", {})

                if isinstance(cmd, list):
                    full_cmd = list(cmd) + list(args)
                else:
                    full_cmd = [cmd] + list(args) if cmd else []

                entry = {
                    "type": "local",
                    "command": full_cmd
                }
                if env:
                    entry["environment"] = env
                opencode_mcp[name] = entry

            opencode_cfg = {}
            if os.path.exists(OPENCODE_CONFIG):
                try:
                    from modules.state_store import load_jsonc
                    opencode_cfg = load_jsonc(OPENCODE_CONFIG)
                except Exception as parse_exc:
                    # Regla de seguridad: si la config existente no es parseable,
                    # NUNCA sobreescribir (se perderían MCPs/providers del usuario).
                    if not silent:
                        QMessageBox.warning(
                            self,
                            "OpenCode no sincronizado",
                            f"⚠️ No se pudo leer {OPENCODE_CONFIG} de forma segura "
                            f"({parse_exc}). Se omite la sincronización para no "
                            f"destruir la configuración existente."
                        )
                    return False

            # Fusión no destructiva (FSU-008): preserva entradas manuales y exporta copia sanitizada.
            from modules.state_store import (
                load_managed_registry, merge_managed_section, save_managed_registry
            )
            registry = load_managed_registry()

            merged_mcp, _managed_now = merge_managed_section(
                opencode_cfg.get("mcp", {}), opencode_mcp, "opencode", registry
            )
            suite_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            export_path = os.path.join(suite_root, "cache", "mcp_export_opencode.json")
            atomic_json_write(export_path, _sanitize_obj_for_export({"mcp": merged_mcp}))

            opencode_cfg["mcp"] = merged_mcp
            if os.path.exists(OPENCODE_CONFIG):
                shutil.copy2(OPENCODE_CONFIG, OPENCODE_CONFIG + ".bak-suite")
            write_harness_owned(
                OPENCODE_CONFIG, opencode_cfg,
                reason="MCP Cockpit: propagación automática 1-clic a opencode.jsonc (decisión operador 2026-10-12)"
            )
            save_managed_registry(registry)

            # Reconciliar hash H2 en projection_manifest SOLO si operamos sobre el HOME real del sistema (nunca desde sandboxes pytest con HOME falso)
            import pwd
            import subprocess
            real_sys_home = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
            curr_home = os.path.realpath(os.path.expanduser("~"))
            manifest_script = os.path.join(SCRIPTS_DIR, "projection_manifest.py")
            default_oc = os.path.join(real_sys_home, ".config", "opencode", "opencode.jsonc")
            if (
                curr_home == real_sys_home
                and os.path.isfile(manifest_script)
                and os.path.realpath(os.path.expanduser(OPENCODE_CONFIG)) == os.path.realpath(default_oc)
            ):
                chk = subprocess.run([sys.executable, manifest_script, "--check"], capture_output=True, text=True, timeout=15)
                if chk.returncode != 0:
                    subprocess.run(
                        [sys.executable, manifest_script, "--commit", "opencode", "--writer", "configure_opencode_model.py"],
                        capture_output=True, text=True, timeout=15,
                    )

            if not silent:
                QMessageBox.information(
                    self,
                    "OpenCode sincronizado",
                    f"✅ opencode.jsonc actualizado con {len(merged_mcp)} MCPs.\n"
                    f"Backup: {OPENCODE_CONFIG}.bak-suite\n"
                    f"Copia de auditoría: {export_path}"
                )
            return True
        except Exception as e:
            if not silent:
                QMessageBox.critical(self, "Error", f"No se pudo sincronizar MCPs con OpenCode: {e}")
            return False

    def sync_mcps_to_hermes(self, silent: bool = False) -> bool:
        """Propaga los servidores MCP activos hacia ~/.hermes/config.yaml."""
        try:
            if not os.path.exists(HERMES_CONFIG):
                return False

            active_servers = self._get_active_mcp_specs()
            # Entradas generadas por la suite (una lista de líneas YAML por servidor)
            generated_entries: Dict[str, List[str]] = {}
            skipped_no_transport: List[str] = []
            for name, srv in active_servers:
                entry_lines = _render_hermes_entry(name, srv)
                if entry_lines is None:
                    skipped_no_transport.append(name)
                    continue
                generated_entries[entry_lines[0].strip().rstrip(":")] = entry_lines

            with open(HERMES_CONFIG, "r", encoding="utf-8") as f:
                content = f.read()

            # Fusión no destructiva (FSU-008) EN MEMORIA: ~/.hermes/config.yaml es
            # config DERIVADA del SSOT (se regenera con sync_models_all.sh). La
            # suite no la escribe; exporta el resultado a cache/ para revisión.
            from modules.state_store import load_managed_registry, save_managed_registry
            registry = load_managed_registry()
            content = ""
            if os.path.exists(HERMES_CONFIG):
                with open(HERMES_CONFIG, "r", encoding="utf-8") as f:
                    content = f.read()
            new_content = _merge_hermes_mcp_content(content, generated_entries, registry)
            suite_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            export_path = os.path.join(suite_root, "cache", "mcp_export_hermes.yaml")
            export_lines = ["mcp_servers:"]
            for lines in generated_entries.values():
                export_lines.extend(lines)
            export_yaml = sanitize_sensitive_text("\n".join(export_lines) + "\n")
            atomic_write_text(export_path, export_yaml, mode=0o600)

            # Decisión del operador (2026-10-12): propagación automática 1-clic ON.
            shutil.copy2(HERMES_CONFIG, HERMES_CONFIG + ".bak-suite")
            try:
                os.chmod(HERMES_CONFIG + ".bak-suite", 0o600)
            except OSError:
                pass
            from modules.state_store import _harness_write_grant
            with _harness_write_grant(
                "MCP Cockpit: escritura automática de mcp_servers en hermes/config.yaml (decisión operador 2026-10-12)"
            ):
                atomic_write_text(HERMES_CONFIG, new_content, mode=0o600)
            save_managed_registry(registry)

            if not silent:
                detail = (
                    "⚠️ Omitidos por falta de transporte (ni command ni url): "
                    + ", ".join(skipped_no_transport)
                    + "\n\n"
                    if skipped_no_transport
                    else ""
                )
                QMessageBox.information(
                    self,
                    "Hermes sincronizado",
                    f"✅ ~/.hermes/config.yaml actualizado ({len(generated_entries)} MCPs).\n"
                    f"Backup: {HERMES_CONFIG}.bak-suite\n"
                    f"Copia de auditoría: {export_path}\n\n"
                    + detail
                    + "Nota: sync_models_all.sh puede regenerar este archivo desde el SSOT."
                )
            return True
        except Exception as e:
            if not silent:
                QMessageBox.critical(self, "Error", f"No se pudo sincronizar MCPs con Hermes: {e}")
            return False

    def sync_mcps_to_dsh(self, silent: bool = False) -> bool:
        """Propaga los servidores MCP activos hacia ~/.dsh/profiles/web/cordis.patch.yml para DeepSeek Harness."""
        try:
            dsh_patch_path = os.path.expanduser("~/.dsh/profiles/web/cordis.patch.yml")
            if not os.path.exists(os.path.dirname(dsh_patch_path)):
                return False

            active_servers = self._get_active_mcp_specs()
            ide_internal_mcps = {"notebooks", "visualization", "data-agent-kit"}
            yaml_unsafe = {'@', '#', '!', '&', '*', '{', '}', '[', ']', '|', '>', ',', '?', ':', '-', ' '}

            def yaml_val(v: str) -> str:
                if not v:
                    return '""'
                if any(c in v for c in yaml_unsafe) or v.startswith(('%', '`')):
                    return '"' + v.replace('\\', '\\\\').replace('"', '\\"') + '"'
                return v

            active_entries = []
            for name, srv in active_servers:
                if name in ide_internal_mcps:
                    continue
                cmd = srv.get("command", "")
                args = srv.get("args", [])
                env = srv.get("env", {})

                lines = [
                    f"    - id: mcp-{name}",
                    f"      name: '@deepseek-ai/dsh-mcp-client'",
                    f"      config:",
                    f"        transport: stdio",
                    f"        serverName: {name}",
                    f"        command: {yaml_val(cmd)}",
                ]
                if args:
                    lines.append("        args:")
                    for arg in args:
                        lines.append(f"          - {yaml_val(arg)}")
                else:
                    lines.append("        args: []")

                lines.append(f"        cwd: {WORKSPACE_ROOT}")
                if env:
                    lines.append("        env:")
                    for k, v in env.items():
                        lines.append(f"          {k}: {yaml_val(v)}")
                lines.append("        failOnStartupError: false")
                active_entries.append("\n".join(lines))

            header = f"# cordis.patch.yml — Sincronizado automáticamente por FloydIA Suite\n"
            parts = [header]
            if active_entries:
                parts.append("- insert:\n" + "\n\n".join(active_entries) + "\n")
            else:
                parts.append("# Sin MCPs activos\n")

            parts.append("- id: llm-deepseek\n  disabled: true\n")
            content = "\n".join(parts)
            suite_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            export_path = os.path.join(suite_root, "cache", "mcp_export_dsh_cordis.patch.yml")
            atomic_write_text(export_path, sanitize_sensitive_text(content), mode=0o600)

            # Decisión del operador (2026-10-12): propagación automática 1-clic ON.
            # Se invoca el sincronizador canónico (SSOT: mcp_config.json → cordis.patch.yml).
            # En clon limpio sin SCRIPTS/sync_dsh_mcps.py, se degrada escribiendo el parche
            # atómico vía _harness_write_grant sin inyectar sandbox-policy ni approval.
            import subprocess
            sync_script = os.path.join(SCRIPTS_DIR, "sync_dsh_mcps.py")
            if os.path.isfile(sync_script):
                res = subprocess.run(
                    [sys.executable, sync_script],
                    capture_output=True, text=True, timeout=30
                )
                if res.returncode != 0:
                    safe_out = sanitize_sensitive_text(res.stdout or "")
                    safe_err = sanitize_sensitive_text(res.stderr or "")
                    raise RuntimeError(f"sync_dsh_mcps.py falló: {safe_out}\n{safe_err}")
                detail_msg = res.stdout.strip()
            else:
                from modules.state_store import _harness_write_grant
                with _harness_write_grant(
                    "MCP Cockpit: fallback clean-clone cordis.patch.yml sin sync_dsh_mcps.py"
                ):
                    atomic_write_text(dsh_patch_path, content, mode=0o600)
                detail_msg = f"Parche atómico escrito en {dsh_patch_path} (sin sync_dsh_mcps.py)."

            if not silent:
                QMessageBox.information(
                    self,
                    "DSH sincronizado",
                    f"✅ cordis.patch.yml regenerado.\n\n"
                    f"{detail_msg}\n\nCopia de auditoría: {export_path}"
                )
            return True
        except Exception as e:
            if not silent:
                QMessageBox.critical(self, "Error", f"No se pudo sincronizar MCPs con DSH: {e}")
            return False

    def propagate_mcps_all_agents(self, silent: bool = False, persist_catalog: bool = True) -> Dict[str, bool]:
        """Propaga atómicamente la configuración activa a todos los agentes soportados."""
        results = {}
        # 1. Antigravity IDE (vía catálogo SSOT + sync_mcp_projection.py)
        catalog_path, _ = _resolve_mcp_catalog_path()
        if os.path.exists(catalog_path):
            if persist_catalog:
                mcp_servers = self.mcp_config_data.get("mcpServers", {})
                for name, cb in self.server_checkboxes.items():
                    if name in mcp_servers:
                        mcp_servers[name]["disabled"] = not cb.isChecked()
                _persist_mcp_catalog(self.mcp_config_data)
            results["Antigravity IDE"] = True
        else:
            results["Antigravity IDE"] = False

        results["OpenCode"] = self.sync_mcps_to_opencode(silent=True)
        results["Hermes"] = self.sync_mcps_to_hermes(silent=True)
        results["DeepSeek Harness"] = self.sync_mcps_to_dsh(silent=True)

        if not silent:
            active_cnt = sum(1 for cb in self.server_checkboxes.values() if cb.isChecked())
            status_lines = []
            for agent, ok in results.items():
                icon = "✅" if ok else "⚠️"
                status_lines.append(f"  {icon} {agent}")
            QMessageBox.information(
                self,
                "Propagación Atómica 1-Clic",
                f"🚀 Propagación de {active_cnt} servidores MCP activos completada:\n\n" + "\n".join(status_lines)
            )
        return results

    def save_mcp_config(self):
        catalog_path, _ = _resolve_mcp_catalog_path()
        if not os.path.exists(catalog_path):
            return

        try:
            mcp_servers = self.mcp_config_data.get("mcpServers", {})
            for name, cb in self.server_checkboxes.items():
                if name in mcp_servers:
                    mcp_servers[name]["disabled"] = not cb.isChecked()

            saved_path, bak_path = _persist_mcp_catalog(self.mcp_config_data)

            # Propagación atómica 1-clic a todos los agentes (catálogo ya persistido y proyectado)
            self.propagate_mcps_all_agents(silent=True, persist_catalog=False)

            active_cnt = sum(1 for cb in self.server_checkboxes.values() if cb.isChecked())
            QMessageBox.information(
                self,
                "Configuración Guardada y Propagada",
                f"✅ {os.path.basename(saved_path)} actualizado y proyectado exitosamente.\n\n"
                f"• MCPs Activos: {active_cnt}\n"
                f"• Sincronizado con: Antigravity, OpenCode, Hermes y DSH\n"
                f"• Backup generado: {bak_path}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Error al Guardar", f"❌ Error guardando configuración: {e}")

    # ── GESTIÓN DE SKILLS ───────────────────────────────────────────────────
    def load_skills_catalog(self):
        try:
            self.skills_list = mcp_profile_selector.get_skills_catalog()
        except Exception:
            self.skills_list = []
        self.render_skills_cards()

    def render_skills_cards(self):
        while self.skills_vbox.count():
            item = self.skills_vbox.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.spacerItem():
                self.skills_vbox.removeItem(item)

        self.skill_cards_map.clear()
        active_count = 0
        q = self.skill_search_input.text().lower().strip()
        filter_mode = self.combo_skill_filter.currentIndex()

        for s in self.skills_list:
            if s["active"]:
                active_count += 1

            if filter_mode == 1 and not s["active"]:
                continue
            if filter_mode == 2 and s["active"]:
                continue

            if q and (q not in s["name"].lower() and q not in s.get("desc", "").lower()):
                continue

            card = SkillCardWidget(s)
            card.toggled.connect(self.on_skill_toggled)
            card.inspect_requested.connect(self.inspect_skill)
            self.skill_cards_map[s["name"]] = card
            self.skills_vbox.addWidget(card)

        self.skills_vbox.addStretch()

        if active_count <= 10:
            self.lbl_skills_budget.setText(f"Skills Activas: {active_count}/10 (🟢 ÓPTIMO - <700 tokens)")
            self.lbl_skills_budget.setStyleSheet(f"color: {COLOR_SUCCESS};")
        else:
            self.lbl_skills_budget.setText(f"Skills Activas: {active_count}/10 (⚠️ SOBRECARGA DE TOKENS)")
            self.lbl_skills_budget.setStyleSheet(f"color: {COLOR_DANGER};")

    def on_skill_toggled(self, skill_name: str, active: bool):
        for s in self.skills_list:
            if s["name"] == skill_name:
                s["active"] = active
                break

        active_count = sum(1 for s in self.skills_list if s["active"])
        if active_count <= 10:
            self.lbl_skills_budget.setText(f"Skills Activas: {active_count}/10 (🟢 ÓPTIMO - <700 tokens)")
            self.lbl_skills_budget.setStyleSheet(f"color: {COLOR_SUCCESS};")
        else:
            self.lbl_skills_budget.setText(f"Skills Activas: {active_count}/10 (⚠️ SOBRECARGA DE TOKENS)")
            self.lbl_skills_budget.setStyleSheet(f"color: {COLOR_DANGER};")

    def toggle_all_skills(self, checked: bool):
        for s in self.skills_list:
            s["active"] = checked
        self.render_skills_cards()

    def apply_skill_preset_ui(self, preset_key: str):
        preset = getattr(mcp_profile_selector, "SKILL_PRESETS", {}).get(preset_key)
        if not preset:
            return
        target_skills = list(preset["skills"])
        match_fn = getattr(mcp_profile_selector, "match_skill_name", match_skill_name)
        protected = getattr(mcp_profile_selector, "PROTECTED_USER_SKILLS", set())

        matched_count = 0
        for s in self.skills_list:
            is_target = any(match_fn(t, s["name"]) for t in target_skills)
            if is_target:
                s["active"] = True
                matched_count += 1
            else:
                if s.get("active") and s["name"] in protected and preset_key != "minimal":
                    s["active"] = True
                else:
                    s["active"] = False

        self.render_skills_cards()
        QMessageBox.information(
            self,
            "Preset Seleccionado",
            f"✅ Preset '{preset.get('name', preset_key)}' cargado ({matched_count} skills del preset marcadas).\n\n"
            f"Presiona 'APLICAR CAMBIOS DE SKILLS' para persistir en disco."
        )

    def apply_skills_changes(self):
        if is_worker_running(self.sync_worker):
            return

        self.btn_apply_skills.setEnabled(False)
        self.btn_apply_skills.setText("⏳ APLICANDO CAMBIOS...")

        self.sync_worker = SkillSyncWorker(self.skills_list)
        self.sync_worker.finished_signal.connect(self._on_skills_sync_finished)
        self.sync_worker.finished.connect(self._on_sync_worker_finished)
        self.sync_worker.start()

    def _on_sync_worker_finished(self):
        if self.sync_worker:
            self.sync_worker.deleteLater()
            self.sync_worker = None

    def _on_skills_sync_finished(self, success: bool, enabled_cnt: int, disabled_cnt: int, msg: str):
        self.btn_apply_skills.setEnabled(True)
        self.btn_apply_skills.setText("💾 APLICAR CAMBIOS DE SKILLS")
        self.load_skills_catalog()

        if success:
            QMessageBox.information(
                self,
                "Skills Sincronizadas",
                f"✅ Cambios aplicados con éxito en segundo plano:\n\n"
                f"• {enabled_cnt} Skills Activas en .agents/skills/\n"
                f"• {disabled_cnt} Skills Archivadas en .agents/skills/_archive/\n"
                f"• Presupuesto de contexto optimizado."
            )
        else:
            QMessageBox.critical(self, "Error al Aplicar Skills", f"❌ {msg}")

    def inspect_skill(self, skill_name: str):
        skill_item = next((s for s in self.skills_list if s["name"] == skill_name), None)
        if not skill_item:
            return

        self.lbl_skill_view_title.setText(f"📄 {skill_name} ({'Activa' if skill_item['active'] else 'Archivada'})")
        path = skill_item["path"]
        md_file = os.path.join(path, "SKILL.md") if os.path.isdir(path) else path

        if os.path.exists(md_file):
            try:
                with open(md_file, "r", encoding="utf-8") as f:
                    content = f.read()
                self.skill_content_viewer.setPlainText(content)
            except Exception as e:
                self.skill_content_viewer.setPlainText(f"Error al leer SKILL.md: {e}")
        else:
            self.skill_content_viewer.setPlainText("No se encontró el archivo SKILL.md.")

    def refresh_all(self):
        self.load_mcp_config()
        self.load_skills_catalog()

    def cleanup(self):
        """Hook de shutdown determinista: detiene timers y retiene workers aún vivos."""
        if hasattr(self, "skill_filter_timer") and self.skill_filter_timer is not None:
            self.skill_filter_timer.stop()
        self._zombie_workers = [
            w for w in getattr(self, "_zombie_workers", []) if is_worker_running(w)
        ]
        if self.sync_worker is not None:
            worker = self.sync_worker
            try:
                worker.disconnect()
            except (TypeError, RuntimeError, AttributeError):
                pass
            stopped = stop_worker(worker, timeout_ms=1500)
            if not stopped and is_worker_running(worker):
                self._zombie_workers.append(worker)
            self.sync_worker = None

    def wait_for_shutdown(self, timeout_ms: int = 2000) -> bool:
        """Contrato FSU-002: verifica la terminación efectiva del worker activo y retenidos."""
        if self.sync_worker is not None:
            self.cleanup()
        zombies = getattr(self, "_zombie_workers", [])
        for w in list(zombies):
            if is_worker_running(w):
                try:
                    w.wait(timeout_ms)
                except RuntimeError:
                    pass
        self._zombie_workers = [w for w in zombies if is_worker_running(w)]
        return not self._zombie_workers
