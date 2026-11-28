#!/usr/bin/env python3
"""Backend CLI desacoplado de las mini-apps de FloydIA Suite.

Tres utilidades, sin dependencia de la GUI:

  1. Montador de unidades  -> udisksctl (list/mount/unmount/power-off)
  2. Limpiador de duplicados -> fdupes si existe; si no, escáner SHA-256 interno.
     El modo por defecto es SIEMPRE dry-run (solo informa). El borrado mueve a
     la papelera con `gio trash`; nunca usa `rm`.
  3. Apagado/suspensión programada -> shutdown/systemd vía pkexec.

Uso:
  python3 -m modules.miniapps.core devices [--json]
  python3 -m modules.miniapps.core mount /dev/sdb1 [--apply]
  python3 -m modules.miniapps.core unmount /dev/sdb1 [--apply]
  python3 -m modules.miniapps.core poweroff-disk /dev/sdb1 [--apply]
  python3 -m modules.miniapps.core duplicates RUTA [--min-size-mb 1] [--apply]
  python3 -m modules.miniapps.core schedule poweroff --in 30 [--apply]
  python3 -m modules.miniapps.core cancel poweroff [--apply]

`--apply` ejecuta la acción; sin él, todo es simulación y devuelve el comando.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

DEVICE_RE = re.compile(r"^/dev/[A-Za-z0-9][A-Za-z0-9._-]*$")
CHUNK = 1024 * 1024
SCHEDULE_ACTIONS = ("poweroff", "reboot", "suspend")


class MiniAppError(RuntimeError):
    """Error controlado del backend (mensaje apto para UI/CLI)."""


# ──────────────────────────────────────────────────────────────────────────────
# Ejecución de comandos
# ──────────────────────────────────────────────────────────────────────────────
def _run(cmd: List[str], apply: bool, timeout: int = 60) -> Dict[str, Any]:
    result: Dict[str, Any] = {"cmd": cmd, "applied": bool(apply)}
    if not apply:
        result.update(returncode=0, stdout="", stderr="", simulated=True)
        return result
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise MiniAppError(f"Comando no disponible: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MiniAppError(f"Tiempo de espera agotado: {' '.join(cmd)}") from exc
    result.update(
        returncode=proc.returncode,
        stdout=proc.stdout.strip(),
        stderr=proc.stderr.strip(),
        simulated=False,
    )
    if proc.returncode != 0:
        raise MiniAppError(
            (proc.stderr or proc.stdout or f"Fallo {cmd[0]}").strip()
        )
    return result


def _elevate(cmd: List[str]) -> List[str]:
    """Prefija pkexec cuando no somos root y el binario está disponible."""
    if os.geteuid() == 0 or not shutil.which("pkexec"):
        return cmd
    return ["pkexec", *cmd]


def _validate_device(device: str) -> str:
    device = (device or "").strip()
    if not DEVICE_RE.match(device):
        raise MiniAppError(f"Dispositivo no válido: {device!r} (se espera /dev/...)")
    return device


# ──────────────────────────────────────────────────────────────────────────────
# 1. Montador de unidades (udisksctl)
# ──────────────────────────────────────────────────────────────────────────────
def _flatten_lsblk(node: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    yield node
    for child in node.get("children") or []:
        yield from _flatten_lsblk(child)


def list_devices() -> List[Dict[str, Any]]:
    """Lista discos y particiones con estado de montaje (lsblk JSON)."""
    if not shutil.which("lsblk"):
        raise MiniAppError("lsblk no está disponible")
    try:
        raw = subprocess.check_output(
            [
                "lsblk", "-J", "-b",
                "-o", "NAME,PATH,TYPE,FSTYPE,LABEL,SIZE,MOUNTPOINT,RM,MODEL",
            ],
            text=True, timeout=20,
        )
        payload = json.loads(raw or "{}")
    except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise MiniAppError(f"No se pudo consultar lsblk: {exc}") from exc

    devices: List[Dict[str, Any]] = []
    for top in payload.get("blockdevices") or []:
        for node in _flatten_lsblk(top):
            if node.get("type") not in ("disk", "part"):
                continue
            path = node.get("path") or ""
            if not path.startswith("/dev/"):
                continue
            size = node.get("size")
            try:
                size = int(size) if size is not None else 0
            except (TypeError, ValueError):
                size = 0
            devices.append(
                {
                    "name": node.get("name"),
                    "path": path,
                    "type": node.get("type"),
                    "fstype": node.get("fstype") or "",
                    "label": (node.get("label") or "").strip(),
                    "size": size,
                    "size_human": _human_size(size),
                    "mountpoint": node.get("mountpoint") or "",
                    "removable": bool(node.get("rm")),
                    "model": (node.get("model") or "").strip(),
                    "mounted": bool(node.get("mountpoint")),
                }
            )
    devices.sort(key=lambda d: (not d["mounted"], d["path"]))
    return devices


def mount_device(device: str, apply: bool = False) -> Dict[str, Any]:
    return _run(["udisksctl", "mount", "-b", _validate_device(device)], apply)


def unmount_device(device: str, apply: bool = False) -> Dict[str, Any]:
    return _run(["udisksctl", "unmount", "-b", _validate_device(device)], apply)


def power_off_device(device: str, apply: bool = False) -> Dict[str, Any]:
    return _run(["udisksctl", "power-off", "-b", _validate_device(device)], apply)


# ──────────────────────────────────────────────────────────────────────────────
# 2. Limpiador de duplicados (dry-run por defecto)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class DuplicateGroup:
    size: int
    digest: str
    files: List[str] = field(default_factory=list)

    @property
    def wasted_bytes(self) -> int:
        return self.size * max(0, len(self.files) - 1)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _scan_internal(root: Path, min_size: int) -> List[DuplicateGroup]:
    by_size: Dict[int, List[Path]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(".git")]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
            except OSError:
                continue
            if size < min_size:
                continue
            by_size.setdefault(size, []).append(path)

    groups: List[DuplicateGroup] = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_digest: Dict[str, List[str]] = {}
        for path in paths:
            try:
                digest = _sha256(path)
            except OSError:
                continue
            if digest == hashlib.sha256(b"").hexdigest() and size != 0:
                continue
            by_digest.setdefault(digest, []).append(str(path))
        for digest, files in by_digest.items():
            if len(files) > 1:
                groups.append(DuplicateGroup(size=size, digest=digest, files=sorted(files)))
    groups.sort(key=lambda g: g.wasted_bytes, reverse=True)
    return groups


def _scan_fdupes(root: Path, min_size: int) -> List[DuplicateGroup]:
    if not shutil.which("fdupes"):
        raise MiniAppError("fdupes no está instalado")
    cmd = ["fdupes", "-r", "-q", "-p"]
    if min_size > 0:
        cmd += ["-s", str(min_size)]
    cmd.append(str(root))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
    if proc.returncode not in (0, 1):
        raise MiniAppError(proc.stderr.strip() or "fdupes falló")
    groups: List[DuplicateGroup] = []
    block: List[str] = []
    for line in proc.stdout.splitlines() + [""]:
        if line.strip():
            block.append(line)
            continue
        if len(block) > 1:
            try:
                size = Path(block[0]).stat().st_size
            except OSError:
                size = 0
            groups.append(DuplicateGroup(size=size, digest="", files=block))
        block = []
    groups.sort(key=lambda g: g.wasted_bytes, reverse=True)
    return groups


def scan_duplicates(root: str, min_size_mb: int = 1, engine: str = "auto") -> Dict[str, Any]:
    """Escanea duplicados sin modificar nada. Devuelve grupos y métricas."""
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise MiniAppError(f"Ruta no válida o no es un directorio: {root}")
    min_size = max(0, int(min_size_mb)) * 1024 * 1024

    chosen = engine
    if engine == "auto":
        chosen = "fdupes" if shutil.which("fdupes") else "internal"
    if chosen == "fdupes":
        groups = _scan_fdupes(base, min_size)
    elif chosen == "internal":
        groups = _scan_internal(base, min_size)
    else:
        raise MiniAppError(f"Motor no soportado: {engine}")

    wasted = sum(g.wasted_bytes for g in groups)
    return {
        "root": str(base),
        "engine": chosen,
        "min_size_mb": int(min_size_mb),
        "groups": [asdict(g) for g in groups],
        "duplicate_files": sum(max(0, len(g.files) - 1) for g in groups),
        "wasted_bytes": wasted,
        "wasted_human": _human_size(wasted),
        "dry_run": True,
    }


def trash_duplicates(report: Dict[str, Any], keep: str = "first", apply: bool = False) -> Dict[str, Any]:
    """Mueve a la papelera los duplicados de un informe. Nunca borra con rm."""
    keep = (keep or "first").lower()
    if keep not in ("first", "newest", "oldest"):
        raise MiniAppError("keep debe ser first|newest|oldest")

    to_trash: List[str] = []
    for group in report.get("groups", []):
        files = list(group.get("files") or [])
        if len(files) < 2:
            continue
        if keep == "first":
            survivors = files[:1]
        else:
            try:
                ordered = sorted(files, key=lambda p: Path(p).stat().st_mtime)
            except OSError:
                ordered = files
            survivors = ordered[-1:] if keep == "newest" else ordered[:1]
        to_trash.extend(f for f in files if f not in survivors)

    if not apply:
        return {"cmd": ["gio", "trash", "--", *to_trash], "applied": False,
                "files": to_trash, "simulated": True}

    if not shutil.which("gio"):
        raise MiniAppError("gio no está disponible para mover a la papelera")

    done: List[str] = []
    failures: List[Dict[str, str]] = []
    for path in to_trash:
        proc = subprocess.run(["gio", "trash", "--", path], capture_output=True,
                              text=True, timeout=60, check=False)
        if proc.returncode == 0:
            done.append(path)
        else:
            failures.append({"path": path, "error": (proc.stderr or "").strip()})
    return {"applied": True, "files": done, "failures": failures,
            "returncode": 0 if not failures else 1}


# ──────────────────────────────────────────────────────────────────────────────
# 3. Apagado / suspensión programada
# ──────────────────────────────────────────────────────────────────────────────
def schedule_power(action: str, minutes: int, apply: bool = False) -> Dict[str, Any]:
    action = (action or "").lower()
    if action not in SCHEDULE_ACTIONS:
        raise MiniAppError(f"Acción no válida: {action!r} (poweroff|reboot|suspend)")
    try:
        minutes = int(minutes)
    except (TypeError, ValueError) as exc:
        raise MiniAppError("Los minutos deben ser un entero") from exc
    if not 1 <= minutes <= 1440:
        raise MiniAppError("El retardo debe estar entre 1 y 1440 minutos")

    if action in ("poweroff", "reboot"):
        flag = "-P" if action == "poweroff" else "-r"
        cmd = ["shutdown", flag, f"+{minutes}", "Programado desde FloydIA Suite"]
    else:
        if not shutil.which("systemd-run"):
            raise MiniAppError("systemd-run no está disponible para suspender")
        cmd = [
            "systemd-run", "--on-active", f"{minutes}m",
            "--unit", "floydia-scheduled-suspend",
            "/usr/bin/systemctl", "suspend",
        ]
    return _run(_elevate(cmd), apply)


def cancel_scheduled_power(action: str, apply: bool = False) -> Dict[str, Any]:
    action = (action or "").lower()
    if action in ("poweroff", "reboot"):
        cmd = ["shutdown", "-c"]
    elif action == "suspend":
        cmd = ["systemctl", "stop", "floydia-scheduled-suspend.timer"]
    else:
        raise MiniAppError(f"Acción no válida: {action!r}")
    return _run(_elevate(cmd), apply)


# ──────────────────────────────────────────────────────────────────────────────
# Utilidades
# ──────────────────────────────────────────────────────────────────────────────
def _human_size(num: int) -> str:
    value = float(max(0, int(num)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def _emit(payload: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    for key, value in payload.items():
        if key == "groups":
            for group in value:
                print(f"  [{_human_size(group['size'])}]")
                for path in group["files"]:
                    print(f"    {path}")
            continue
        print(f"{key}: {value}")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="Salida JSON")
    parser = argparse.ArgumentParser(
        description="FloydIA Suite — mini-apps backend", parents=[common]
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("devices", parents=[common], help="Lista dispositivos y estado de montaje")

    for name, help_text in (
        ("mount", "Monta una unidad"),
        ("unmount", "Desmonta una unidad"),
        ("poweroff-disk", "Apaga una unidad extraíble"),
    ):
        p = sub.add_parser(name, parents=[common], help=help_text)
        p.add_argument("device")
        p.add_argument("--apply", action="store_true")

    p_dup = sub.add_parser("duplicates", parents=[common], help="Escanea duplicados (dry-run)")
    p_dup.add_argument("root", nargs="?", default="~")
    p_dup.add_argument("--min-size-mb", type=int, default=1)
    p_dup.add_argument("--engine", choices=("auto", "fdupes", "internal"), default="auto")
    p_dup.add_argument("--apply", action="store_true", help="Mueve duplicados a la papelera")
    p_dup.add_argument("--keep", choices=("first", "newest", "oldest"), default="first")

    p_sched = sub.add_parser("schedule", parents=[common], help="Programa apagado/suspensión")
    p_sched.add_argument("action", choices=SCHEDULE_ACTIONS)
    p_sched.add_argument("--in", dest="minutes", type=int, default=30)
    p_sched.add_argument("--apply", action="store_true")

    p_cancel = sub.add_parser("cancel", parents=[common], help="Cancela una programación")
    p_cancel.add_argument("action", choices=SCHEDULE_ACTIONS)
    p_cancel.add_argument("--apply", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "devices":
            _emit({"devices": list_devices()}, args.json)
        elif args.command == "mount":
            _emit(mount_device(args.device, args.apply), args.json)
        elif args.command == "unmount":
            _emit(unmount_device(args.device, args.apply), args.json)
        elif args.command == "poweroff-disk":
            _emit(power_off_device(args.device, args.apply), args.json)
        elif args.command == "duplicates":
            report = scan_duplicates(args.root, args.min_size_mb, args.engine)
            if args.apply:
                result = trash_duplicates(report, keep=args.keep, apply=True)
                report["trash_result"] = result
            _emit(report, args.json)
        elif args.command == "schedule":
            _emit(schedule_power(args.action, args.minutes, args.apply), args.json)
        elif args.command == "cancel":
            _emit(cancel_scheduled_power(args.action, args.apply), args.json)
        else:  # pragma: no cover
            raise MiniAppError("Comando no reconocido")
    except MiniAppError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
