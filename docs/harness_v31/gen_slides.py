#!/usr/bin/env python3
"""Genera las 5 diapositivas 1920x1080 y la narración del vídeo del arnés FloydIA v31."""
from pathlib import Path

OUT = Path("/home/tec/Dropbox/ANTIGRAVITY_PROJECTS/docs/harness_v31/slides")
OUT.mkdir(parents=True, exist_ok=True)

CSS = """
  :root{--bg:#020617;--panel:#0b1220;--line:#1e293b;--txt:#e2e8f0;--dim:#a9b4c4;
        --cyan:#22d3ee;--emerald:#34d399;--violet:#a78bfa;--amber:#fbbf24;--rose:#fb7185}
  *{margin:0;padding:0;box-sizing:border-box}
  html,body{width:1920px;height:1080px;overflow:hidden}
  body{background:var(--bg);color:var(--txt);font-family:'JetBrains Mono',monospace;
       padding:80px 96px;display:flex;flex-direction:column}
  .top{display:flex;align-items:center;gap:16px;border-bottom:1px solid var(--line);padding-bottom:26px}
  .dot{width:12px;height:12px;border-radius:50%;background:var(--emerald);box-shadow:0 0 14px var(--emerald)}
  .brand{font-size:20px;color:var(--dim);letter-spacing:2px}
  .brand b{color:var(--cyan)}
  .num{margin-left:auto;font-size:18px;color:var(--dim)}
  h1{font-size:66px;line-height:1.1;margin:54px 0 26px;letter-spacing:-1.5px}
  h1 .hl{color:var(--cyan)}
  h2{font-size:46px;margin:44px 0 22px;letter-spacing:-.5px}
  p.lead{font-size:27px;color:#c3cddd;line-height:1.6;max-width:1520px}
  ul{list-style:none;margin-top:24px}
  li{font-size:28px;line-height:1.8;color:#cfd8e6;padding-left:36px;position:relative}
  li:before{content:"›";position:absolute;left:0;color:var(--cyan);font-weight:700}
  li b{color:var(--txt)}
  .kpi{display:flex;gap:26px;margin-top:auto;padding-top:34px;border-top:1px solid var(--line)}
  .box{flex:1;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:24px 26px}
  .box .n{font-size:40px;font-weight:700;color:var(--cyan)}
  .box .n.g{color:var(--emerald)} .box .n.a{color:var(--amber)} .box .n.v{color:var(--violet)}
  .box .l{font-size:18px;color:var(--dim);margin-top:8px;line-height:1.4}
  .foot{margin-top:26px;font-size:17px;color:#7c8ba1;display:flex;justify-content:space-between}
"""

SLIDES = [
    dict(
        n="01 / 05",
        html="""
        <h1>ARNÉS <span class="hl">FLOYDIA</span><br>v31 · LA CAJA DE CAMBIOS</h1>
        <p class="lead">No es un chat con modelos detrás: es un <b>selector con reglas</b> que decide
        qué motor hace cada tarea, cuánto puede gastar y qué candado se aplica, <b>antes</b> de llamar a nadie.</p>
        """,
        kpi=[("7", "marchas disponibles", ""), ("1", "solo mando (SSOT)", "g"),
             ("$0.00", "coste de decidir", "g"), ("2", "hosts: HP15 y HP45", "v")],
        narr="""Bienvenido al arnés FloydIA versión treinta y uno. Piénsalo como la caja de cambios
        de la inteligencia artificial: elige qué motor hace cada tarea, cuánto puede gastar y qué
        candados se aplican, antes de llamar a nadie. Todo se decide con reglas, no a ojo.""",
    ),
    dict(
        n="02 / 05",
        html="""
        <h2>Qué cambió: un solo mando</h2>
        <ul>
          <li>Antes había <b>varias listas de modos</b> que se contradecían</li>
          <li>Ahora manda <b>un único archivo</b>: los demás solo lo leen</li>
          <li>El script de modos <b>ya no borra</b> la configuración</li>
          <li>Nueva <b>palanca visual</b> en FloydIA Suite, pestaña 6</li>
          <li>Si otra herramienta cambia la config, se detecta por <b>huella SHA-256</b></li>
        </ul>
        """,
        kpi=[("1", "dueño de la config", "g"), ("7", "modos coherentes", ""),
             ("4", "archivos con huella", "v"), ("0", "escrituras a mano", "g")],
        narr="""El cambio más importante: antes había varias listas de modos que se contradecían.
        Ahora hay un solo mando. Los demás programas solo leen ese mando, no lo escriben. Y si
        alguien cambia la configuración por fuera, una huella digital lo detecta.""",
    ),
    dict(
        n="03 / 05",
        html="""
        <h2>Siete marchas, una normal</h2>
        <ul>
          <li><b>NIM primero</b> — la marcha normal: empieza gratis y salta a OpenCode si falla</li>
          <li><b>OpenCode solo cuota</b> — no sale de la suscripción</li>
          <li><b>Gratis total</b> y <b>enjambre gratis</b> — coste cero</li>
          <li><b>Pago con permiso</b> — modelos potentes solo con tu llave temporal</li>
          <li><b>Director</b> — DeepSeek dirige y reparte entre especialistas</li>
        </ul>
        """,
        kpi=[("6", "marcha por defecto", "g"), ("4", "modos sin coste", "g"),
             ("1", "modo de pago con llave", "a"), ("7", "en la palanca", "")],
        narr="""Hay siete marchas. La normal es NIM primero: empieza gratis en el servidor local y
        solo salta a OpenCode si falla. Hay modos totalmente gratuitos, un modo de solo cuota y un
        modo de pago que exige tu llave. La palanca te deja cambiar con un clic.""",
    ),
    dict(
        n="04 / 05",
        html="""
        <h2>Dinero y candados</h2>
        <ul>
          <li>Una sola bolsa: <b>60 USD al mes</b> (12 por 5 h, 30 por semana)</li>
          <li>La cuota se <b>reserva antes</b>: dos tareas no pueden pasarse del tope</li>
          <li>Si un proceso muere, su reserva <b>caduca en 10 minutos</b></li>
          <li>Los modos de pago exigen <b>llave temporal R3</b>: no se queda guardada</li>
          <li>El sistema <b>no salta a pago</b> sin cupo o sin llave: cero llamadas</li>
        </ul>
        """,
        kpi=[("60 $", "bolsa mensual", ""), ("30/70", "reparto caro/normal", "a"),
             ("10 min", "caducidad de reserva", "v"), ("0", "saltos silenciosos", "g")],
        narr="""El dinero está gobernado. Una sola bolsa de sesenta dólares al mes. La cuota se
        reserva antes de gastar, así que dos tareas a la vez no pueden pasarse. Si un proceso
        muere, la reserva caduca en diez minutos. Y nunca se salta a un proveedor de pago sin
        cupo o sin tu llave.""",
    ),
    dict(
        n="05 / 05",
        html="""
        <h2>Cómo se usa y cómo se comprueba</h2>
        <ul>
          <li>Ver la marcha: <b>harness_mode.py status</b></li>
          <li>Cambiar: <b>harness_mode.sh 7</b> … o la palanca de la Suite</li>
          <li>Comprobar: <b>ssot_check.py</b> (COHERENTE) y <b>harness_doctor.py</b> (PASS)</li>
          <li>Certificado: auditoría <b>16/16</b>, pruebas verdes, HP15 y HP45</li>
          <li>Consulta externa: <b>Neon, DeepSeek y MiniMax dicen GO</b></li>
        </ul>
        """,
        kpi=[("16/16", "auditoría", "g"), ("PASS", "doctor", "g"),
             ("GO", "3 consultas externas", "g"),("2026-11-26", "certificación", "")],
        narr="""Para usarlo: mira la marcha con status, cámbiala con el comando o con la palanca, y
        comprueba con ssot_check y doctor. Esta versión está certificada con auditoría dieciséis
        de dieciséis, pruebas en verde en los dos equipos, y consulta externa que dice GO. Listo
        para producir con supervisión humana.""",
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
  <div class="top"><div class="dot"></div><div class="brand">ARNÉS <b>FLOYDIA</b> · v31</div>
    <div class="num">{s['n']}</div></div>
  {s['html']}
  <div class="kpi">{kpis}</div>
  <div class="foot"><span>Medido en HP15 · 2026-11-26</span><span>docs/GUIA_HARNESS_FLOYDIA_V31.md</span></div>
</body></html>"""


for i, s in enumerate(SLIDES, 1):
    (OUT / f"s{i}.html").write_text(render(s), encoding="utf-8")
    (OUT / f"n{i}.txt").write_text(" ".join(s["narr"].split()), encoding="utf-8")
print("diapositivas:", len(SLIDES), "->", OUT)
