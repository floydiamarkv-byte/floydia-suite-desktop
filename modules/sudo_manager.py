"""
Gestor SSOT de Modo Agente Sudo (NOPASSWD) para FloydIA Suite 2.0.

INV-1: La fuente de verdad de sudo NOPASSWD es `sudo -k -n true` (exit 0),
que ignora tickets cacheados y verifica la regla real en /etc/sudoers.d/.
"""
from __future__ import annotations

import getpass
import os
import shlex
import shutil
import socket
import subprocess
from typing import Optional, Tuple

SUDOERS_FILE = os.environ.get("FLOYDIA_SUDOERS_FILE", "/etc/sudoers.d/tec-nopasswd")


def get_current_user() -> str:
    return os.environ.get("USER") or getpass.getuser() or "tec"


def is_sudo_nopasswd_active() -> bool:
    """True únicamente si sudo funciona SIN contraseña de forma persistente (`sudo -k -n true`)."""
    try:
        res = subprocess.run(
            ["sudo", "-k", "-n", "true"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def is_sudo_session_active() -> bool:
    """True si sudo no pide contraseña ahora (por NOPASSWD o por ticket cacheado)."""
    try:
        res = subprocess.run(
            ["sudo", "-n", "true"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def get_sudo_mode() -> str:
    """Retorna 'nopasswd' (Modo Agente), 'ticket' (Sudo temporal) o 'locked' (Modo Seguro)."""
    if is_sudo_nopasswd_active():
        return "nopasswd"
    if is_sudo_session_active():
        return "ticket"
    return "locked"


def build_sudoers_install_cmd(user: Optional[str] = None, target: str = SUDOERS_FILE) -> str:
    """Construye comando atómico: mktemp -> chmod 440 -> visudo -cf -> mv -f."""
    username = user or get_current_user()
    directory = os.path.dirname(target) or "/etc/sudoers.d"
    template = os.path.join(directory, "." + os.path.basename(target) + ".XXXXXX")
    q_template = shlex.quote(template)
    q_target = shlex.quote(target)
    rule = shlex.quote(f"{username} ALL=(ALL:ALL) NOPASSWD: ALL")
    return (
        f"set -e; "
        f"t=$(mktemp {q_template}); "
        f"trap 'rm -f \"$t\"' EXIT; "
        f"printf '%s\\n' {rule} > \"$t\"; "
        f"chmod 440 \"$t\"; "
        f"visudo -cf \"$t\" >/dev/null; "
        f"mv -f \"$t\" {q_target}; "
        f"trap - EXIT"
    )


def sync_agent_mode_tray(active: bool) -> None:
    """Sincroniza el estado con agent_mode_tray.py si está escuchando en su socket."""
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    candidates = [
        os.path.join(runtime_dir, "agent_mode_tray.sock"),
        "/tmp/agent_mode_tray.sock",
    ]
    payload = b"on" if active else b"off"
    for sp in candidates:
        if os.path.exists(sp):
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(1.5)
                    sock.connect(sp)
                    sock.sendall(payload)
                return
            except Exception:
                continue


def enable_sudo_nopasswd(password: Optional[str] = None) -> Tuple[bool, str]:
    """Activa sudo NOPASSWD escribiendo atómicamente la regla en /etc/sudoers.d/."""
    if is_sudo_nopasswd_active():
        sync_agent_mode_tray(True)
        return True, "Modo Agente Sudo (NOPASSWD) ya estaba activo."

    cmd = build_sudoers_install_cmd()
    try:
        if is_sudo_session_active():
            res = subprocess.run(
                ["sudo", "-n", "bash", "-c", cmd],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        elif password is not None:
            res = subprocess.run(
                ["sudo", "-S", "bash", "-c", cmd],
                input=password + "\n",
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        elif shutil.which("pkexec"):
            res = subprocess.run(
                ["pkexec", "bash", "-c", cmd],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        else:
            return False, "No hay ticket sudo activo ni pkexec disponible."

        if res.returncode == 0 and is_sudo_nopasswd_active():
            sync_agent_mode_tray(True)
            return True, "Modo Agente Sudo (NOPASSWD) activado correctamente."

        err = (res.stderr or res.stdout or "").strip()
        if res.returncode in (126, 127) and not err:
            err = "Autenticación cancelada o denegada por el usuario."
        return False, err or f"Error activando sudo NOPASSWD (código {res.returncode})."
    except Exception as exc:
        return False, f"Excepción activando sudo NOPASSWD: {exc}"


def disable_sudo_nopasswd() -> Tuple[bool, str]:
    """Revoca sudo NOPASSWD eliminando la regla y limpiando el ticket sudo."""
    try:
        res = subprocess.run(
            ["sudo", "-n", "rm", "-f", SUDOERS_FILE],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode != 0 and shutil.which("pkexec"):
            res = subprocess.run(
                ["pkexec", "rm", "-f", SUDOERS_FILE],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )

        subprocess.run(["sudo", "-k"], capture_output=True, timeout=5, check=False)

        if not is_sudo_nopasswd_active():
            sync_agent_mode_tray(False)
            return True, "Modo Seguro activado: sudo ahora requiere contraseña."

        err = (res.stderr or res.stdout or "").strip()
        return False, err or "No se pudo revocar la regla sudo NOPASSWD."
    except Exception as exc:
        return False, f"Excepción desactivando sudo NOPASSWD: {exc}"
