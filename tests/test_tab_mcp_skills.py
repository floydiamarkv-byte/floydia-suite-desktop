"""Tests de tab_mcp_skills.py: fusión no destructiva de YAML de Hermes (FSU-008)."""
import pytest

pytest.importorskip("PyQt6")

from modules import state_store as ss  # noqa: E402
from modules import tab_mcp_skills as tms  # noqa: E402

HERMES_SAMPLE = (
    "font_size: 14\n"
    "# ── Servidores MCP (Sincronizado por Floydia Suite) ──\n"
    "mcp_servers:\n"
    "  old_srv:\n"
    "    command: x\n"
    "  user_manual:\n"
    "    command: y\n"
    "    env:\n"
    "      KEEP: 1\n"
)


def test_hermes_merge_preserves_manual_and_drops_disabled(sandboxed_registry):
    reg = ss.load_managed_registry()
    reg.setdefault("resources", {})["hermes"] = {"managed_names": ["old_srv"]}
    generated = {"obsidian": ["  obsidian:", "    command: z"]}
    out = tms._merge_hermes_mcp_content(HERMES_SAMPLE, generated, reg)

    assert "font_size: 14" in out
    assert "old_srv" not in out
    assert "  obsidian:\n    command: z" in out
    assert "user_manual:\n    command: y\n    env:\n      KEEP: 1" in out
    assert "Servidores MCP (Sincronizado" not in out, "marcador duplicado"
    assert reg["resources"]["hermes"]["managed_names"] == ["obsidian"]


def test_hermes_merge_idempotent(sandboxed_registry):
    reg = ss.load_managed_registry()
    reg.setdefault("resources", {})["hermes"] = {"managed_names": ["old_srv"]}
    generated = {"obsidian": ["  obsidian:", "    command: z"]}
    out1 = tms._merge_hermes_mcp_content(HERMES_SAMPLE, generated, reg)
    out2 = tms._merge_hermes_mcp_content(out1, generated, reg)
    assert out1 == out2


def test_mcp_metadata_labels_and_badges():
    """Valida que todos los servidores MCP tengan etiquetas, badges y descripciones de pertenencia."""
    meta = tms.DEFAULT_MCP_METADATA
    assert "novamira-mcp" in meta
    assert "DINÁMICO" in meta["novamira-mcp"]["badge"]
    assert "Multi-Tenant" in meta["novamira-mcp"]["owner"]
    
    # Validar clientes específicos
    clientes = ["novamira-wattsaver", "novamira-evergreen", "novamira-floydia", "novamira-coquita", "novamira-kuamikiachi"]
    for c in clientes:
        assert c in meta, f"Falta {c} en DEFAULT_MCP_METADATA"
        assert "badge" in meta[c] and meta[c]["badge"], f"Falta badge en {c}"
        assert "owner" in meta[c] and meta[c]["owner"], f"Falta owner en {c}"
        assert "desc" in meta[c] and meta[c]["desc"], f"Falta desc en {c}"

# ── Enjambre: render de transporte y auto-descubrimiento ─────────────────────

def test_render_hermes_entry_http_no_escribe_command_vacio():
    """Un servidor HTTP (serverUrl) debe salir como `url:`, nunca con `command:` nulo."""
    lines = tms._render_hermes_entry("canva", {"serverUrl": "https://mcp.canva.com/mcp"})
    assert lines == ["  canva:", "    url: https://mcp.canva.com/mcp", "    transport: http"]


def test_render_hermes_entry_sin_transporte_devuelve_none():
    assert tms._render_hermes_entry("roto", {"disabled": False}) is None
    assert tms._render_hermes_entry("roto", {"command": "   "}) is None


def test_render_hermes_entry_quita_sufijo_mcp_y_conserva_args_env():
    lines = tms._render_hermes_entry(
        "proxmox-mcp",
        {"command": "/x/launch.sh", "args": ["a"], "env": {"K": "v"}},
    )
    assert lines[0] == "  proxmox:"
    assert "    args:" in lines and "      - a" in lines
    assert "    env:" in lines and "      K: v" in lines


def test_merge_swarm_deduplica_alias_por_nombre_y_huella():
    ssot = {"mcpServers": {
        "crawl4ai": {"command": "/bin/crawl4ai-mcp"},
        "notebooklm-mcp": {"command": "/bin/nlm"},
    }}
    discovered = {
        "crawler": {"command": "/bin/crawl4ai-mcp"},        # mismo binario
        "notebooklm": {"command": "/bin/nlm"},              # alias sin sufijo -mcp
        "dataforseo": {"command": "/bin/launch-dataforseo.sh"},
        "sin_transporte": {},
    }
    added = tms.merge_swarm_into_ssot(ssot, discovered)
    assert added == ["dataforseo"]
    assert "sin_transporte" not in ssot["mcpServers"]
    assert ssot["mcpServers"]["dataforseo"]["disabled"] is False


def test_merge_swarm_es_idempotente():
    ssot = {"mcpServers": {}}
    discovered = {"dataforseo": {"command": "/bin/x.sh"}}
    assert tms.merge_swarm_into_ssot(ssot, discovered) == ["dataforseo"]
    assert tms.merge_swarm_into_ssot(ssot, discovered) == []


def test_read_launchers_registra_un_tenant_por_grupo_de_alias(tmp_path):
    script = tmp_path / "launch-mcp-wordpress.sh"
    script.write_text(
        "case \"$CLIENT_LOWER\" in\n"
        "    wattsaver)\n"
        "        x=1\n"
        "        ;;\n"
        "    gabriela|gabrielayejo|gyejo)\n"
        "        x=2\n"
        "        ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    out = tms._read_launchers(str(tmp_path))
    assert set(out) == {"novamira-wattsaver", "novamira-gabriela"}
    assert out["novamira-gabriela"]["args"] == ["gabriela"]
    assert out["novamira-gabriela"]["_aliases"] == ["gabrielayejo", "gyejo"]
