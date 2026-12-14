# Arnés FloydIA v32 — Guía de uso

**Actualizado:** 2026-11-27 · **Host:** HP15 (Debian 13) · **Coste de decidir:** $0.00
**Fuente de verdad:** `SCRIPTS/harness_mode.json` → bloque `agent_gears`
**Evidencia:** 91/91 (SUBTOOLS) · 91/91 (PUBLIC_REPOS) · 28/28 (SCRIPTS) · palancas 4/4 OK

---

## 1. Qué es el arnés

El arnés no es “un chat con modelos detrás”. Es un **selector con reglas** que decide, antes de
llamar a nadie:

1. **qué motor** hace la tarea,
2. **cuánto** puede gastar,
3. **qué candado** se aplica (git sucio, visión obligatoria, presupuesto, escalado).

Un único archivo manda (`harness_mode.json`). Los agentes solo lo leen; la palanca escribe con
**lock exclusivo**, **backup con fecha** y **verificación posterior**.

---

## 2. Las cuatro palancas

| Agente | Marchas | Escribe en | Nota |
|---|---|---|---|
| **AGY** | GEMINI HIGH (`gemini-3.8-flash-high`) | nada | Solo lectura: CLI sobre suscripción Google Pro |
| **DSH** | NVIDIA FREE · OPENCODE · OPENCODE PRO | `~/.dsh/profiles/*/cordis.patch.yml` | Harness DeepSeek |
| **OPENCODE** | NVIDIA FREE · OPENCODE · MINIMAX VISION · OPENCODE PRO | `~/.config/opencode/opencode.jsonc` (raíz + `agent.build`) | Config global y de proyecto |
| **HERMES** | NVIDIA FREE · OPENCODE · OPENCODE PRO | `~/.hermes/config.yaml` | Config derivada del SSOT |

**Marcha de fábrica:** `NVIDIA FREE` en DSH, OpenCode y Hermes.

| Marcha | Proveedor / modelo | Coste |
|---|---|---|
| NVIDIA FREE | `nim_local/deepseek-ai/deepseek-v4.1-flash` | $0.00 |
| OPENCODE | `opencode_go/deepseek-v4.1-flash` | Bolsa Go (factor 0.6) |
| MINIMAX VISION | `opencode_go/minimax-m3` | Tope $60/mes |
| OPENCODE PRO | `opencode_go/deepseek-v4-pro` | Tope $15/mes |

---

## 3. Cómo usar la palanca

1. Abre **FloydIA Suite 2.0** y entra en **Palanca Harness**.
2. Elige la tarjeta del agente: `AGY` (solo lectura), `DSH`, `OPENCODE`, `HERMES`.
3. Mueve la palanca a la marcha deseada.
4. Pulsa **APLICAR**. La Suite:
   - escribe la config del agente,
   - persiste la marcha en el SSOT (lock + backup + verificación),
   - revierte todo el lote si algo falla.
5. Verifica el pill **OK** y el pie **“Todo alineado.”**
   - Si aparece **DRIFT** → pulsa **REFRESCAR SSOT**.
   - Si persiste → `python3 SCRIPTS/agent_gear.py status`.
6. Abre una **sesión nueva** del agente para que cargue el modelo. La sesión ya abierta conserva
   el modelo con el que nació.

### Equivalente por CLI

```bash
python3 SCRIPTS/agent_gear.py status                 # estado de las 4 palancas
python3 SCRIPTS/agent_gear.py list --agent dsh       # marchas disponibles
python3 SCRIPTS/agent_gear.py set --agent dsh --gear nvidia_free          # dry-run
python3 SCRIPTS/agent_gear.py set --agent dsh --gear nvidia_free --apply  # escribe
```

---

## 4. Prioridades y enrutado

**Modo activo:** `nim_first` (6) · **Tier:** `T1_AHORRO` (71 %)

Flujo de decisión:

1. **Clasifica la dificultad** de la tarea.
2. **¿Árbol git sucio?** (H1) → el fallback opera en **solo lectura**.
3. **¿La tarea tiene imagen?** (H3) → solo el pool con visión; si no hay, **se detiene**.
4. **NIM local primero** ($0.00): volumen y auxiliares.
5. **Fallback OpenCode Go** si NIM falla: Flash → Pro / MiniMax según la tarea.
6. **Escalado R3**: solo tras 2 iteraciones Pro fallidas y con **token humano explícito**
   (tope $3/5 h).

Reglas duras:

| Regla | Límite |
|---|---|
| H2 · modelos caros | máx. **30 %** de la ventana 5 h ($3.60 de $12) |
| H2 · Flash reservado | **70 %** ($8.40) |
| H5 · concurrencia | **2** en vuelo por cuenta NIM · **6** subagentes globales |
| H5 · circuit breaker | 60 s |
| H1 · git sucio | fallback **FREE_READONLY** |
| H8 · KV cache | al volver de Free, resumen colapsado `[FALLBACK_SUMMARY]` |

---

## 5. Motores: cuál usar y cuándo

| Motor | Coste | Úsalo para | Evítalo para |
|---|---|---|---|
| **NVIDIA NIM local** (`deepseek-v4.1-flash`, `glm-5.3-flash`) | $0.00 | Volumen, auxiliares, backend/DOM, texto, pruebas, compactación | Arquitectura de máxima dificultad |
| **OpenCode Go Flash** (`deepseek-v4.1-flash`) | Bolsa Go · factor 0.6 | Cuando NIM falla; visión fiable; sesión con criterio | Tareas triviales que NIM ya resuelve |
| **DeepSeek V4 Pro** (Go) | Tope $15/mes | Arquitectura, razonamiento crítico, 2ª iteración | Volumen; **no tiene visión** |
| **MiniMax M3** (Go) | Tope $60/mes · tramos 512K | UI/frontend y visión (94 %) | Texto masivo barato |
| **Gemini 3.8 Flash** (AGY) | Suscripción Google | QA visual 1M, validación de UI/CSS | Escritura desde la Suite (solo lectura) |
| **Qwen 3.8 Flash** (Go) | Tope $30/mes | Visión de respaldo, exploración | Trabajo principal |

Regla práctica: **empieza en NVIDIA FREE**; sube a Flash solo si el local falla o necesitas
visión fiable; usa Pro para decidir arquitectura y MiniMax para interfaz.

---

## 6. Presupuesto y candados

- **Una sola bolsa:** $60/mes ponderados ($12 por 5 h · $30 por semana).
- La cuota se **reserva antes** de la llamada; dos tareas no pueden pasarse del tope.
- Reserva huérfana **caduca en 10 minutos**.
- Los modos de pago exigen **token R3**; nunca se salta a pago en silencio.
- Cada cambio de marcha deja **backup fechado** y evento en `.session/harness_events.jsonl`.

---

## 7. Verificación y diagnóstico

```bash
python3 SCRIPTS/agent_gear.py status          # debe dar 4/4 OK
python3 SCRIPTS/agent_gear.py doctor          # (si existe) paridad SSOT/espejo
python3 -m pytest -q SCRIPTS/tests            # 28/28
./FLOYDIA/SUBTOOLS/FLOYDIA_SUITE_2.0/run.sh   # o el icono del escritorio
```

Comprobación del modelo efectivo de OpenCode:

```bash
opencode debug config | grep -m1 '"model"'
opencode run "Responde solo: OK" --print-logs | grep "llm runtime selected"
```

---

## 8. Problemas típicos

| Síntoma | Causa probable | Acción |
|---|---|---|
| Pill **DRIFT** tras aplicar | Config externa pisó el archivo | REFRESCAR SSOT; revisar `agent_gear.py status` |
| El selector sigue con el modelo viejo | Sesión antigua | Abrir sesión nueva del agente |
| `AVISO espejo raiz` | Falló la copia espejo | Re-aplicar la marcha; el SSOT real es `SCRIPTS/harness_mode.json` |
| No cambia DSH/Hermes tras propagar | Script de sync antiguo | Ya corregido: `sync_models_all.sh` respeta `agent_gears` |
| Palanca bloqueada | Agente AGY | Es de solo lectura (suscripción Google) |

---

## 9. Procedencia

- SSOT: `SCRIPTS/harness_mode.json` (bloque `agent_gears`, `orchestrator_modes`, `mitigations_h1_h8`).
- Proyector: `SCRIPTS/agent_gear.py` (dry-run por defecto).
- Escritura transaccional: `SCRIPTS/ssot_write.py` (flock + atómico + verificación).
- UI: `modules/tab_harness_lever.py` (worker asíncrono, pills OK/DRIFT).
- Video: `docs/harness_v32/build_video.sh` (HTML → PNG → TTS → MP4).
