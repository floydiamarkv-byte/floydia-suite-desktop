#!/usr/bin/env python3
"""Genera las 6 diapositivas 1920x1080 y la narración del vídeo del arnés FloydIA v32.

v32 = palanca por agente (agent_gears) + motores/prioridades actuales.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent / "slides"
OUT.mkdir(parents=True, exist_ok=True)

CSS = """
  :root{--bg:#020617;--panel:#0b1220;--line:#1e293b;--txt:#e2e8f0;--dim:#a9b4c4;
        --cyan:#22d3ee;--emerald:#34d399;--violet:#a78bfa;--amber:#fbbf24;--rose:#fb7185}
  *{margin:0;padding:0;box-sizing:border-box}
  html,body{width:1920px;height:1080px;overflow:hidden}
  body{background:var(--bg);color:var(--txt);font-family:'JetBrains Mono',monospace;
       padding:72px 92px;display:flex;flex-direction:column}
  .top{display:flex;align-items:center;gap:16px;border-bottom:1px solid var(--line);padding-bottom:22px}
  .dot{width:12px;height:12px;border-radius:50%;background:var(--emerald);box-shadow:0 0 14px var(--emerald)}
  .brand{font-size:20px;color:var(--dim);letter-spacing:2px}
  .brand b{color:var(--cyan)}
  .num{margin-left:auto;font-size:18px;color:var(--dim)}
  h1{font-size:62px;line-height:1.1;margin:44px 0 22px;letter-spacing:-1.5px}
  h1 .hl{color:var(--cyan)}
  h2{font-size:44px;margin:34px 0 18px;letter-spacing:-.5px}
  p.lead{font-size:26px;color:#c3cddd;line-height:1.55;max-width:1560px}
  ul{list-style:none;margin-top:18px}
  li{font-size:26px;line-height:1.72;color:#cfd8e6;padding-left:34px;position:relative}
  li:before{content:"›";position:absolute;left:0;color:var(--cyan);font-weight:700}
  li b{color:var(--txt)}
  table{border-collapse:collapse;margin-top:16px;font-size:21px;width:100%}
  th,td{border-bottom:1px solid var(--line);padding:9px 12px;text-align:left;vertical-align:top}
  th{color:var(--dim);font-weight:600;font-size:18px;letter-spacing:1px}
  td b{color:var(--cyan)}
  .kpi{display:flex;gap:22px;margin-top:auto;padding-top:26px;border-top:1px solid var(--line)}
  .box{flex:1;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:20px 22px}
  .box .n{font-size:36px;font-weight:700;color:var(--cyan)}
  .box .n.g{color:var(--emerald)} .box .n.a{color:var(--amber)} .box .n.v{color:var(--violet)}
  .box .l{font-size:17px;color:var(--dim);margin-top:6px;line-height:1.35}
  .foot{margin-top:20px;font-size:16px;color:#7c8ba1;display:flex;justify-content:space-between}
"""

SLIDES = [
    dict(
        n="01 / 06",
        html="""
        <h1>ARNÉS <span class="hl">FLOYDIA</span><br>v32 · PALANCA POR AGENTE</h1>
        <p class="lead">Cada agente (AGY, DSH, OpenCode, Hermes) tiene <b>su propia palanca</b> con
        marchas de motor. La palanca no inventa: lee el <b>SSOT</b>, escribe la config del agente y
        deja la marcha persistida con <b>lock, backup y verificación</b>.</p>
        """,
        kpi=[("4", "palancas", ""), ("1", "SSOT: harness_mode.json", "g"),
             ("$0.00", "marcha por defecto", "g"), ("OK", "4/4 alineadas", "g")],
        narr="""Bienvenido al arnés FloydIA versión treinta y dos. La novedad es que cada agente
        tiene su propia palanca de cambios: AGY, DSH, OpenCode y Hermes. La palanca lee el archivo
        único de verdad, escribe la configuración del agente y persiste la marcha con bloqueo,
        copia de seguridad y verificación.""",
    ),
    dict(
        n="02 / 06",
        html="""
        <h2>Las cuatro palancas y sus marchas</h2>
        <table>
          <tr><th>Agente</th><th>Marchas</th><th>Nota</th></tr>
          <tr><td><b>AGY</b></td><td>GEMINI HIGH</td><td>Solo lectura: CLI sobre suscripción Google Pro</td></tr>
          <tr><td><b>DSH</b></td><td>NVIDIA FREE · OPENCODE · OPENCODE PRO</td><td>Harness DeepSeek; escribe su perfil</td></tr>
          <tr><td><b>OpenCode</b></td><td>NVIDIA FREE · OPENCODE · MINIMAX VISION · OPENCODE PRO</td><td>Modelo raíz + agente build</td></tr>
          <tr><td><b>Hermes</b></td><td>NVIDIA FREE · OPENCODE · OPENCODE PRO</td><td>Config derivada del SSOT</td></tr>
        </table>
        <p class="lead">Marcha actual de fábrica: <b>NVIDIA FREE</b> en DSH, OpenCode y Hermes.</p>
        """,
        kpi=[("NVIDIA FREE", "marcha activa", "g"), ("nim_local", "proveedor", ""),
             ("1M", "contexto", "v"), ("4/4", "alineadas", "g")],
        narr="""Las marchas: NVIDIA FREE apunta al servidor local de NVIDIA, sin coste. OPENCODE usa
        DeepSeek flash en la suscripción de OpenCode. OPENCODE PRO usa DeepSeek pro para arquitectura.
        MINIMAX VISION, solo en OpenCode, sirve para interfaz y visión. AGY es de solo lectura porque
        va por la suscripción de Google. De fábrica, todo está en NVIDIA FREE.""",
    ),
    dict(
        n="03 / 06",
        html="""
        <h2>Motores: cuál usar y cuándo</h2>
        <table>
          <tr><th>Motor</th><th>Coste</th><th>Úsalo para</th></tr>
          <tr><td><b>NVIDIA NIM local</b> · deepseek-v4.1-flash, glm-5.3-flash</td><td>$0.00</td><td>Volumen, auxiliares, backend/DOM, texto, pruebas</td></tr>
          <tr><td><b>OpenCode Go Flash</b> · deepseek-v4.1-flash</td><td>Bolsa Go (factor 0.6)</td><td>Cuando NIM falla; visión fiable; sesión con criterio</td></tr>
          <tr><td><b>DeepSeek V4 Pro</b> (Go)</td><td>Tope $15/mes</td><td>Arquitectura y razonamiento crítico; sin visión</td></tr>
          <tr><td><b>MiniMax M3</b> (Go)</td><td>Tope $60/mes</td><td>UI/frontend y visión (94%); tramos 512K</td></tr>
          <tr><td><b>Gemini 3.8 Flash</b> (AGY)</td><td>Suscripción Google</td><td>QA visual 1M, solo lectura desde la Suite</td></tr>
          <tr><td><b>Qwen 3.8 Flash</b> (Go)</td><td>Tope $30/mes</td><td>Visión de respaldo y exploración</td></tr>
        </table>
        """,
        kpi=[("NIM", "primero", "g"), ("Flash", "fallback barato", ""),
             ("Pro", "arquitectura", "a"), ("MiniMax", "visión/UI", "v")],
        narr="""Qué motor usar: NVIDIA local primero, para volumen y tareas normales, porque es gratis.
        Si falla o necesitas visión fiable, OpenCode Flash. Para arquitectura y decisiones críticas,
        DeepSeek Pro. Para interfaz y visión, MiniMax. Gemini por la suscripción de Google para
        revisión visual. Qwen como respaldo de visión.""",
    ),
    dict(
        n="04 / 06",
        html="""
        <h2>Prioridades y enrutado</h2>
        <ul>
          <li><b>Modo:</b> NIM primero (gratis) → fallback OpenCode Go si el local falla</li>
          <li><b>Regla:</b> dificultad primero, luego caída descendente de modelos</li>
          <li><b>H1:</b> árbol git sucio ⇒ fallback en solo lectura</li>
          <li><b>H2:</b> máx. 30% de la ventana para modelos caros ($3.60 de $12)</li>
          <li><b>H3:</b> tarea con imagen ⇒ solo modelos con visión; si no hay, se detiene</li>
          <li><b>H5:</b> máx. 2 en vuelo por cuenta NIM y 6 subagentes globales</li>
          <li><b>R3:</b> 2 iteraciones Pro fallidas ⇒ escalado solo con token humano</li>
        </ul>
        """,
        kpi=[("nim_first", "modo activo", "g"), ("T1_AHORRO", "tier 71%", ""),
             ("30%", "cupo caros", "a"), ("R3", "candado humano", "v")],
        narr="""Las prioridades: el modo activo es NIM primero, que empieza gratis y solo salta a
        OpenCode si falla. El enrutado ordena por dificultad y luego baja de modelos. Hay candados:
        árbol git sucio obliga a solo lectura; los modelos caros tienen un cupo del treinta por
        ciento; una tarea con imagen exige visión; y el escalado a modelos de pago necesita tu
        llave temporal.""",
    ),
    dict(
        n="05 / 06",
        html="""
        <h2>Presupuesto y candados</h2>
        <ul>
          <li>Una sola bolsa: <b>60 USD/mes</b> ($12 por 5 h · $30 por semana)</li>
          <li>La cuota se <b>reserva antes</b> de llamar; dos tareas no se pasan del tope</li>
          <li>Reserva huérfana <b>caduca en 10 minutos</b></li>
          <li>Los modos de pago exigen <b>token R3</b>; nunca se salta a pago en silencio</li>
          <li>Cada cambio de palanca deja <b>backup con fecha</b> y evento auditable</li>
        </ul>
        """,
        kpi=[("60 $", "bolsa mensual", ""), ("12 / 30", "5h / semana", "a"),
             ("10 min", "caducidad reserva", "v"), ("0", "saltos silenciosos", "g")],
        narr="""El dinero: una sola bolsa de sesenta dólares al mes, doce por cada cinco horas y
        treinta por semana. La cuota se reserva antes de gastar; las reservas huérfanas caducan en
        diez minutos; y ningún modo salta a pago sin tu token. Cada cambio deja copia de seguridad
        y registro.""",
    ),
    dict(
        n="06 / 06",
        html="""
        <h2>Cómo usar la palanca (paso a paso)</h2>
        <ul>
          <li><b>1.</b> Abre la Suite → pestaña <b>Palanca Harness</b></li>
          <li><b>2.</b> Elige la tarjeta del agente (AGY solo lectura)</li>
          <li><b>3.</b> Mueve la palanca a la marcha (<b>NVIDIA FREE</b>, OPENCODE, PRO, VISION)</li>
          <li><b>4.</b> Pulsa <b>APLICAR</b>: escribe config + persiste SSOT (lock y backup)</li>
          <li><b>5.</b> Verifica <b>OK</b> y "Todo alineado"; si hay DRIFT, <b>REFRESCAR SSOT</b></li>
          <li><b>6.</b> Abre <b>sesión nueva</b> del agente para que cargue el modelo</li>
        </ul>
        """,
        kpi=[("OK", "estado sano", "g"), ("DRIFT", "revisar", "a"),
             ("refresh", "releer SSOT", ""), ("--apply", "CLI equivalente", "v")],
        narr="""Para usarla: abre la Suite y entra en la pestaña Palanca Harness. Elige la tarjeta del
        agente, mueve la palanca a la marcha que quieras y pulsa Aplicar. La Suite escribe la
        configuración y guarda la marcha en el archivo único, con bloqueo y copia de seguridad.
        Verifica que aparezca OK y Todo alineado. Si aparece DRIFT, pulsa Refrescar SSOT. Y abre una
        sesión nueva del agente para que cargue el modelo.""",
    ),
]


def render(s):
    kpis = "".join(
        f'<div class="box"><div class="n {c}">{n}</div><div class="l">{l}</div></div>'
        for n, l, c in s["kpi"])
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@300;400;600;700&display=swap" rel="stylesheet">
<style>{CSS}</style></head>
<body>
  <div class="top"><div class="dot"></div><div class="brand">ARNÉS <b>FLOYDIA</b> · v32</div>
    <div class="num">{s['n']}</div></div>
  {s['html']}
  <div class="kpi">{kpis}</div>
  <div class="foot"><span>Medido en HP15 · 2026-11-27</span><span>GUIA_HARNESS_FLOYDIA_V32.md</span></div>
</body></html>"""


for i, s in enumerate(SLIDES, 1):
    (OUT / f"s{i}.html").write_text(render(s), encoding="utf-8")
    (OUT / f"n{i}.txt").write_text(" ".join(s["narr"].split()), encoding="utf-8")
print("diapositivas:", len(SLIDES), "->", OUT)
