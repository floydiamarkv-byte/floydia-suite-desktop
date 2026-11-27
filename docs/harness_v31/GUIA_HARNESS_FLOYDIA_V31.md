# Guía del Arnés FloydIA **v31** — explicada sencillo

> **Para quién es esto:** para cualquiera. No hace falta saber programar para entender la
> primera mitad. La segunda mitad son los comandos exactos para operarlo.
>
> **Qué es este documento:** la explicación humana. La verdad técnica vive en
> `SCRIPTS/harness_mode.json`. Si algún número no coincide, gana el comando, no el texto.
>
> **Estado:** producción **supervisada** en HP15 y HP45 · 2026-11-26 · certificado por
> auditoría interna (16/16), pruebas (7/14/69/12/3) y consulta externa (Neon High, DeepSeek,
> MiniMax: **GO**).

---

## 1 · Qué es el arnés, en una frase

Es la **caja de cambios** de la inteligencia artificial de FloydIA: decide qué motor (modelo)
hace cada tarea, cuánto puede gastar y qué candados se aplican, **antes** de llamar a nadie.

No es “un chat con varios modelos detrás”. Es un **selector con reglas**:

- Si la tarea es fácil y gratis → motor local o gratuito.
- Si es difícil → motor potente, con un sustituto preparado por si falla.
- Si cuesta dinero → **tú das permiso** con una llave temporal.
- Si es delicado (producción, borrar, publicar) → se pide confirmación humana.

---

## 2 · Qué cambió en la versión 31 (respecto a la 30)

| Antes (v30) | Ahora (v31) |
|---|---|
| Varias listas de modos que se contradecían | **Un solo mando**: `harness_mode.json` |
| El script de modos podía borrar la configuración | Ya no escribe: solo **lee** el mando |
| 5 modos, sin “NIM primero” | **7 modos**, con `nim_first` por defecto |
| La palanca no existía | **Palanca visual** en FloydIA Suite (pestaña 6) |
| El candado de pago solo estaba en un sitio | Candado en **dos** sitios (defensa en profundidad) |
| No se detectaba si otra herramienta cambiaba la config | **Huella SHA-256** de 4 archivos clave |
| La reserva de dinero podía pasarse con dos tareas a la vez | Reserva **atómica** + caducidad de 10 min |
| HP45 desactualizado | HP45 **propagado y verificado** |

---

## 3 · Los 7 modos, como marchas de un coche

| # | Marcha | Qué hace | Coste |
|---|---|---|---|
| **6** | **`nim_first`** ⭐ por defecto | Empieza gratis en NIM local; si falla, pasa a OpenCode | Gratis primero |
| 7 | `opencode_only` | Solo usa la cuota de OpenCode, sin saltar a gratis | Cuota |
| 2 | `opencode_resilient` | OpenCode con red de seguridad gratuita | Cuota + gratis |
| 1 | `zero_cost_free` | Todo gratuito ($0.00) | Gratis |
| 3 | `swarm_pure_free` | Muchos ayundantes gratis en paralelo | Gratis |
| 4 | `frontier_on_demand` | Modelos de pago, **solo con tu llave R3** | Pago autorizado |
| 5 | `floydia_director` | DeepSeek dirige y reparte entre especialistas | Cuota + gratis |

**Regla de oro:** la marcha 6 es la normal. La 4 solo se usa cuando tú lo autorizas.

---

## 4 · La palanca (lo que ves en pantalla)

En FloydIA Suite hay una pestaña nueva: **“Palanca Harness”**.

- Muestra la marcha actual y el estado del dinero (5 h / semana / mes).
- Mueves la palanca y pulsas **“Aplicar marcha”**.
- Para modos de pago te pide la **llave temporal** en un cuadro de diálogo.
- La palanca **no escribe la configuración a mano**: llama al mecanismo oficial.

Analogía: es la palanca del coche. No desmontas el motor para cambiar de marcha.

---

## 5 · Uso rápido (5 minutos)

### Ver dónde estoy

```bash
python3 SCRIPTS/harness_mode.py status
```

### Cambiar de marcha por terminal

```bash
bash SCRIPTS/harness_mode.sh 7     # OpenCode solo cuota
bash SCRIPTS/harness_mode.sh 6     # volver a NIM primero (normal)
```

### Cambiar a un modo de pago (pide llave)

```bash
HARNESS_MODE_TOKEN=loquesea python3 SCRIPTS/harness_mode.py use frontier_on_demand
```

Sin la llave el sistema **se niega** (exit 3). Eso es correcto, no es un error.

### Comprobar que todo está alineado

```bash
python3 SCRIPTS/ssot_check.py            # debe decir COHERENTE
python3 SCRIPTS/harness_doctor.py        # debe decir PASS
```

### Ver la lista de modos

```bash
python3 SCRIPTS/harness_mode.py list
```

---

## 6 · El dinero: tres reglas

1. **La bolsa es una sola**: 60 USD al mes ponderados (12 USD cada 5 h, 30 USD por semana).
2. **Reserva primero, gasta después**: dos tareas simultáneas no pueden pasarse del tope.
   Si un proceso muere, su reserva caduca en 10 minutos y se libera sola.
3. **Lo caro tiene tope**: 30 % de la ventana para modelos pesados, 70 % reservado para el
   motor normal. El pago por uso (PAYG) está **apagado**.

---

## 7 · Seguridad: qué te protege

- **Candado R3**: los modos de pago exigen una llave temporal. No se queda guardada.
- **Un solo dueño**: solo un programa autorizado escribe la configuración.
- **Huella digital**: si OpenCode o DSH cambian su configuración por su cuenta, el chequeo
  lo detecta (`ssot_check` falla y dice qué archivo cambió).
- **Sin saltos silenciosos a pago**: si el motor gratis falla, el sistema no puede saltar a
  un proveedor de pago sin cupo o sin llave.
- **Evidencia**: nada se da por “verificado” sin captura, hash o código de salida.

---

## 8 · Si algo no cuadra

```bash
python3 SCRIPTS/ssot_check.py                  # ¿configuración alineada?
python3 SCRIPTS/harness_doctor.py --json       # ¿qué subsistema está mal?
python3 SCRIPTS/projection_manifest.py --check # ¿alguien cambió un archivo clave?
python3 SCRIPTS/harness_mode.py status         # ¿qué marcha está puesta?
```

- Si `ssot_check` falla: **no edites a mano**; vuelve a aplicar la sincronización oficial.
- Si `doctor` falla por modelos retirados: pide la limpieza (tombstones).
- Si `doctor` avisa de contexto: es informativo, no bloquea.

---

## 9 · Glosario mínimo

| Palabra | Significado sencillo |
|---|---|
| **Arnés / harness** | El sistema que elige modelo, presupuesto y candados |
| **Modo / marcha** | Un perfil de funcionamiento (gratis, cuota, pago…) |
| **SSOT** | El único archivo que manda; los demás solo lo leen |
| **Proyección** | Copia de la configuración en otra herramienta (OpenCode, DSH) |
| **R3** | Nivel de riesgo alto: exige permiso humano |
| **Gate** | Puerta que impide continuar si falta un requisito |
| **Fallback** | Sustituto automático si el motor principal falla |
| **NIM local** | Servidor gratuito de modelos en tu propia red (`:8088`) |
| **Palanca** | La pestaña visual para cambiar de marcha |

---

## 10 · Qué NO hacer

- No edites `harness_mode.json` a mano.
- No dejes `HARNESS_MODE_TOKEN` exportado en la terminal.
- No cambies de modelo a mitad de una edición de archivo.
- No copies configuraciones a HP45 sin backup ni orden expresa.
- No declares “verificado” sin evidencia.

---

## 11 · Certificación de esta versión

| Prueba | HP15 | HP45 |
|---|:---:|:---:|
| SSOT coherente (10 dominios) | ✅ | ✅ |
| Auditoría completa | ✅ 16/16 | — |
| Tests (budget/doctor/dispatch/ssot/contrato) | 3 / 12 / 69 / 14 / 7 | OK |
| Doctor | PASS | PASS |
| Palanca en la app real | ✅ | ✅ |
| Consulta externa (Neon High, DeepSeek, MiniMax) | **GO** | **GO** |

**Conclusión:** listo para producir **con supervisión humana**. El modo desatendido (sin nadie
mirando) no está certificado.

---

*Documento V31 · 2026-11-26 · Acompaña al vídeo `docs/harness_v31/harness_floydia_v31.mp4`.*
