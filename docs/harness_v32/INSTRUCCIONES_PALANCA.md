# Palanca del arnés — chuleta rápida

## Usar la palanca (30 segundos)

1. Suite → **Palanca Harness**.
2. Elige tarjeta: `AGY` (ro) · `DSH` · `OPENCODE` · `HERMES`.
3. Mueve la palanca a la marcha.
4. **APLICAR**.
5. Debe quedar **OK** y “Todo alineado.” Si **DRIFT** → **REFRESCAR SSOT**.
6. Abre **sesión nueva** del agente.

## Marchas

| Marcha | Modelo | Cuándo |
|---|---|---|
| **NVIDIA FREE** | `nim_local/deepseek-ai/deepseek-v4.1-flash` | Por defecto. $0.00 |
| **OPENCODE** | `opencode_go/deepseek-v4.1-flash` | Si NIM falla o necesitas visión fiable |
| **MINIMAX VISION** | `opencode_go/minimax-m3` | UI/frontend y visión |
| **OPENCODE PRO** | `opencode_go/deepseek-v4-pro` | Arquitectura / razonamiento crítico |

## Prioridades

- Modo `nim_first`: **NIM local primero**, fallback a OpenCode Go.
- Dificultad primero; luego caída descendente de modelos.
- Git sucio → solo lectura. Imagen → solo motores con visión.
- Caros ≤ 30 % de la ventana 5 h. R3 solo con token humano.

## Comandos

```bash
python3 SCRIPTS/agent_gear.py status
python3 SCRIPTS/agent_gear.py set --agent opencode --gear nvidia_free --apply
python3 SCRIPTS/agent_gear.py list --agent dsh
```

## Regla de oro

**NIM gratis** para volumen; **Flash** cuando falle o haya visión; **Pro** para decidir;
**MiniMax** para interfaz. Nunca pago sin cupo y sin token.
