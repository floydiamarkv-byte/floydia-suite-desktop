"""
state_store.py — SSOT de persistencia atómica para FloydIA Suite 2.0.

Patrón de escritura:
    tempfile.mkstemp (en el mismo directorio para asegurar mismo filesystem)
    → json.dump → flush → fsync → os.replace (atómico en POSIX) con fcntl.flock
    como defensa en profundidad contra concurrencia.

Patrón de lectura:
    Lectura con flock compartido. Si el JSON está corrupto o truncado,
    se envía a cuarentena (*.corrupt-<ISO>) y se devuelve el default.

Garantías:
    - Cero JSONs truncados o a medio escribir.
    - Un fallo de persistencia jamás crashea la aplicación GUI.
"""

from __future__ import annotations

import contextlib
import fcntl
import glob
import json
import logging
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("floydia.state_store")


class StaleStateError(RuntimeError):
    """Conflicto de concurrencia optimista (CAS) al persistir el registro de estado."""

# Tiempo máximo de espera por el lock antes de degradar (evita congelar el QEventLoop).
FLOCK_TIMEOUT_S = 3.0
# Antigüedad máxima de archivos en cuarentena antes de purgarlos.
QUARANTINE_MAX_AGE_S = 7 * 86400


def _flock_with_timeout(fd: int, flag: int, timeout_s: float = FLOCK_TIMEOUT_S) -> bool:
    """
    fcntl.flock con deadline usando LOCK_NB + sondeo corto.
    Devuelve True si se adquirió el lock, False si se agotó el timeout.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fcntl.flock(fd, flag | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)


def _purge_stale_quarantines(path: str) -> None:
    """Elimina cuarentenas (*.corrupt-*) con más de QUARANTINE_MAX_AGE_S días."""
    try:
        for old in glob.glob(f"{path}.corrupt-*"):
            try:
                if time.time() - os.path.getmtime(old) > QUARANTINE_MAX_AGE_S:
                    os.remove(old)
            except OSError:
                pass
    except Exception:
        pass


# ── Guardia de rutas protegidas (SSOT de modelos y configs derivadas) ────────
# Política del harness (2026-10): ~/.opencode/opencode.jsonc es el SSOT curado a
# mano; ~/.hermes/*, ~/.dsh/* y SCRIPTS/dsh-settings.yaml son derivadas que SOLO
# regenera SCRIPTS/sync_models_all.sh. La suite las lee, pero NUNCA las escribe
# salvo vía explícita write_harness_owned(reason=...).
# Se resuelve con realpath (symlinks: ~/.opencode → ~/.config/opencode) y se
# recalcula en cada llamada para respetar HOME aislado en tests.
class ProtectedPathError(PermissionError):
    """Intento de escritura sobre el SSOT del harness o una config derivada."""


_guard_state = threading.local()


@contextlib.contextmanager
def _harness_write_grant(reason: str):
    prev = getattr(_guard_state, "reason", None)
    _guard_state.reason = reason
    try:
        yield
    finally:
        _guard_state.reason = prev


def _protected_real_paths() -> set:
    home = os.path.expanduser("~")
    candidates = (
        os.path.join(home, ".opencode", "opencode.jsonc"),
        os.path.join(home, ".config", "opencode", "opencode.jsonc"),
        os.path.join(home, ".hermes", "config.yaml"),
        os.path.join(home, ".hermes", "provider_models_cache.json"),
        os.path.join(home, ".dsh", "settings.yaml"),
        os.path.join(home, ".gemini", "config", "mcp_config.json"),
    )
    return {os.path.realpath(p) for p in candidates}


def is_protected_path(path) -> bool:
    """True si `path` (tras resolver symlinks) es el SSOT del harness o derivada."""
    try:
        text = os.fsdecode(path) if not isinstance(path, str) else path
        if not text:
            return False
        real = os.path.realpath(os.path.abspath(os.path.expanduser(text)))
    except (OSError, ValueError):
        return False
    if real in _protected_real_paths():
        return True
    # Config DSH derivada adicional (cualquier cosa bajo ~/.dsh)
    if real.startswith(os.path.realpath(os.path.expanduser("~/.dsh")) + os.sep):
        return True
    if real.endswith(os.sep + os.path.join("SCRIPTS", "harness_mode.json")):
        return True
    return real.endswith(os.sep + os.path.join("SCRIPTS", "dsh-settings.yaml"))


def assert_not_protected(path: str) -> None:
    """Punto de control previo a toda escritura. Lanza ProtectedPathError."""
    if getattr(_guard_state, "reason", None):
        logger.warning(
            "⚠️ ESCRITURA AUTORIZADA sobre config del harness: %s — motivo: %s",
            os.path.expanduser(os.fsdecode(path)), getattr(_guard_state, "reason"),
        )
        return
    if not is_protected_path(path):
        return
    logger.error("Escritura bloqueada sobre ruta protegida: %s", path)
    raise ProtectedPathError(
        f"Ruta protegida (SSOT/derivada del harness): {path}. "
        "Cura ~/.opencode/opencode.jsonc a mano y ejecuta SCRIPTS/sync_models_all.sh."
    )


def write_harness_owned(path: str, data, *, reason: str) -> None:
    """
    ÚNICA vía autorizada para escribir una config del harness desde la suite.

    Exige `reason` no vacío para que cada llamada sea auditable con
    grep -n "write_harness_owned". Reservar a casos con decisión explícita del
    operador; la regla por defecto es NO escribir.
    """
    if not isinstance(reason, str) or not reason.strip():
        raise ProtectedPathError("write_harness_owned() exige un 'reason' no vacío.")
    with _harness_write_grant(reason.strip()):
        atomic_write_json(path, data)


# Regex: captura strings JSON (grupo 1) para preservarlos, y elimina // y /* */.
_JSONC_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\])*")|(//[^\n]*)|(/\*.*?\*/)', re.DOTALL)


def load_jsonc(path: str) -> Dict[str, Any]:
    """
    Carga un archivo JSONC (JSON con comentarios // y /* */), tolerante a
    comentarios dentro y fuera de strings. Lanza json.JSONDecodeError si el
    contenido residual no es JSON válido.
    """
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    stripped = _JSONC_COMMENT_RE.sub(lambda m: m.group(1) or "", raw)
    return json.loads(stripped)


# ── Ownership Registry (FSU-008) ─────────────────────────────────────────────
# Regla invariable: "FloydIA solo puede borrar lo que FloydIA puede demostrar que creó."
MANAGED_RESOURCES_FILE = os.environ.get(
    "FLOYDIA_MANAGED_RESOURCES",
    os.path.expanduser("~/.config/floydia-suite/managed-resources.json"),
)


def load_managed_registry() -> Dict[str, Any]:
    """Carga el registro de recursos gestionados (tolerante a fallos)."""
    return atomic_read_json(
        MANAGED_RESOURCES_FILE,
        default={"version": 1, "_rev": 0, "resources": {}},
    )


def save_managed_registry(
    registry: Dict[str, Any],
    expected_rev: Optional[int] = None,
) -> None:
    """Persiste el registro con control de concurrencia optimista (CAS por `_rev`).

    - `_rev` se incrementa en cada escritura.
    - Si `expected_rev` no coincide con el disco, o la copia en memoria quedo obsoleta,
      lanza StaleStateError en lugar de sobrescribir cambios ajenos (lost update).
    """
    lock_path = f"{MANAGED_RESOURCES_FILE}.cas.lock"
    os.makedirs(os.path.dirname(os.path.abspath(MANAGED_RESOURCES_FILE)) or ".", exist_ok=True)
    new_rev = None
    payload = None
    with open(lock_path, "a", encoding="utf-8") as lock_file:
        if not _flock_with_timeout(lock_file.fileno(), fcntl.LOCK_EX):
            raise TimeoutError(
                f"Lock CAS ocupado tras {FLOCK_TIMEOUT_S:.1f}s en {lock_path}; escritura abortada."
            )
        try:
            disk = atomic_read_json(
                MANAGED_RESOURCES_FILE,
                default={"version": 1, "_rev": 0, "resources": {}},
            )
            disk_rev = int(disk.get("_rev", 0) or 0)
            mem_rev = int(registry.get("_rev", 0) or 0)
            if expected_rev is not None and int(expected_rev) != disk_rev:
                raise StaleStateError(
                    f"Registro desactualizado: se esperaba _rev={int(expected_rev)} y el disco tiene _rev={disk_rev}"
                )
            if "_rev" in registry and mem_rev != disk_rev:
                raise StaleStateError(
                    f"Registro desactualizado: memoria _rev={mem_rev}, disco _rev={disk_rev}"
                )
            new_rev = disk_rev + 1
            # Copia: no se muta el registro en memoria hasta confirmar la escritura.
            payload = dict(registry)
            payload["version"] = max(1, int(registry.get("version", 1)))
            payload["_rev"] = new_rev
            payload["updated_at"] = utc_now_iso()
            atomic_write_json(MANAGED_RESOURCES_FILE, payload)
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass

    if payload is not None and new_rev is not None:
        registry.update(payload)


def merge_managed_section(
    existing_section: Optional[Dict[str, Any]],
    generated: Dict[str, Any],
    resource_id: str,
    registry: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Fusión no destructiva de una sección gestionada (p.ej. "mcp" en opencode.jsonc,
    "context_servers" en Zed, "mcpServers" en Qoder).

    Reglas de propiedad (ownership):
      - Entradas NUNCA gestionadas por la suite (manuales del usuario): preservadas intactas.
      - Entradas previamente gestionadas: actualizadas, o eliminadas si la suite ya no
        las genera (= desactivadas por el usuario en la UI de la suite).
    Devuelve (seccion_fusionada, nombres_gestionados_ahora). El registry se actualiza
    en memoria; el llamador debe persistirlo SOLO si la escritura del target tuvo éxito.
    """
    if registry is None:
        registry = load_managed_registry()
    resources = registry.setdefault("resources", {})
    res_entry = resources.setdefault(resource_id, {})
    prev_managed = set(res_entry.get("managed_names", []) or [])
    managed_now = set(generated.keys())

    merged: Dict[str, Any] = dict(existing_section or {})
    for name in prev_managed - managed_now:
        merged.pop(name, None)
    merged.update(generated)

    res_entry["managed_names"] = sorted(managed_now)
    return merged, sorted(managed_now)


def atomic_write_text(path: str, text: str, mode: int = 0o644) -> None:
    """
    Escritura atómica de texto plano (YAML, etc.): temporal en el mismo directorio,
    fsync, os.replace y flock con timeout como defensa en profundidad.
    """
    assert_not_protected(path)
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    lock_path = f"{path}.lock"

    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".floydia_text_", suffix=".tmp")
    try:
        with open(lock_path, "a", encoding="utf-8") as lock_file:
            if not _flock_with_timeout(lock_file.fileno(), fcntl.LOCK_EX):
                raise TimeoutError(
                    f"Lock exclusivo ocupado tras {FLOCK_TIMEOUT_S:.1f}s en {lock_path}; escritura abortada para prevenir corrupción."
                )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.chmod(tmp_path, mode)
                except Exception:
                    pass
                os.replace(tmp_path, path)
                try:
                    dir_fd = os.open(directory, os.O_DIRECTORY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except Exception:
                    pass
                logger.debug("Texto persistido atómicamente: %s", path)
            finally:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        logger.exception("Fallo al persistir texto atómico en %s", path)
        raise


def utc_now_iso() -> str:
    """Timestamp ISO-8601 UTC conforme al Protocolo de Memoria v27."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_write_json(path: str, data: Dict[str, Any], mode: int = 0o600) -> None:
    """
    Escritura atómica y tolerante a fallos de un diccionario a JSON.

    - Escribe a un temporal en el MISMO directorio (requisito para os.replace atómico).
    - fsync fuerza el volcado al medio físico antes del rename.
    - os.replace es atómico: el lector ve la versión previa completa o la nueva completa.
    - Limpieza automática de temporales huérfanos ante cualquier error.
    - mode 0o600 por defecto para evitar fugas de secretos locales.
    """
    assert_not_protected(path)
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    lock_path = f"{path}.lock"

    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".floydia_state_", suffix=".tmp")
    try:
        with open(lock_path, "a", encoding="utf-8") as lock_file:
            if not _flock_with_timeout(lock_file.fileno(), fcntl.LOCK_EX):
                raise TimeoutError(
                    f"Lock exclusivo ocupado tras {FLOCK_TIMEOUT_S:.1f}s en {lock_path}; escritura abortada para prevenir corrupción."
                )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.chmod(tmp_path, mode)
                except Exception:
                    pass
                os.replace(tmp_path, path)
                try:
                    dir_fd = os.open(directory, os.O_DIRECTORY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except Exception:
                    pass
                logger.debug("Estado persistido atómicamente: %s", path)
            finally:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        logger.exception("Fallo al persistir estado atómico en %s", path)
        raise


# Alias canónico retrocompatible para módulos clientes de la suite
atomic_json_write = atomic_write_json


def sanitize_sensitive_text(text: str) -> str:
    """
    Sanitiza claves de API, tokens y credenciales en textos, excepciones o logs.
    Sustituye patrones sk-..., Bearer ..., key=... por versiones ofuscadas.
    """
    if not text:
        return ""
    import re
    # sk-... o claves alfanuméricas largas
    t = re.sub(r"(sk-[a-zA-Z0-9_\-]{8})[a-zA-Z0-9_\-]+", r"\1...", str(text))
    # Tokens bearer
    t = re.sub(r"(Bearer\s+)[a-zA-Z0-9_\-\.]{10,}", r"\1[REDACTED_TOKEN]", t, flags=re.IGNORECASE)
    # Patrones key= o password= en URLs / query strings
    t = re.sub(r"((?:api[_-]?key|password|secret|token|pwd)=)[^&\s]+", r"\1[REDACTED]", t, flags=re.IGNORECASE)
    return t


def atomic_read_json(
    path: str, default: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Lectura tolerante a fallos con bloqueo compartido.
    Si el archivo no existe o está corrupto, devuelve `default` y cuarentena el corrupto.
    """
    if default is None:
        default = {}
    if not os.path.exists(path):
        return default

    lock_path = f"{path}.lock"
    try:
        if os.path.exists(lock_path):
            with open(lock_path, "r", encoding="utf-8") as lock_file:
                if not _flock_with_timeout(lock_file.fileno(), fcntl.LOCK_SH):
                    logger.warning(
                        "Lock compartido ocupado tras %.1fs en %s; se lee sin lock (riesgo asumido).",
                        FLOCK_TIMEOUT_S, lock_path,
                    )
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                finally:
                    try:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
        else:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

        if not isinstance(data, dict):
            raise ValueError("La raíz del archivo JSON no es un objeto/diccionario")
        return data
    except OSError as exc:
        # Fallo temporal de I/O, permisos o lock: NO tocar ni borrar el archivo del usuario
        logger.warning("Fallo transitorio de I/O al leer %s (archivo preservado intacto): %s", path, exc)
        return default
    except (json.JSONDecodeError, ValueError) as exc:
        # Corrupción sintáctica real verificada: mover a cuarentena.
        # NUNCA sobre rutas protegidas: un JSONC con comentarios leído con
        # atomic_read_json se vería "corrupto" y se renombraría el SSOT.
        if is_protected_path(path):
            logger.error("JSON no válido en ruta protegida %s (%s); NO se mueve ni se modifica.", path, exc)
            return default
        _purge_stale_quarantines(path)
        quarantine = f"{path}.corrupt-{utc_now_iso().replace(':', '')}"
        try:
            os.replace(path, quarantine)
            logger.warning("JSON corrupto detectado y cuarentenado: %s (%s)", quarantine, exc)
        except OSError as q_err:
            logger.error("No se pudo mover el JSON corrupto a cuarentena: %s (%s)", path, q_err)
        return default
