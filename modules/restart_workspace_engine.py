#!/usr/bin/env python3
"""
FLOYDIA Reboot Hub — Motor de Ejecución y Telemetría de Red (PROTOCOLO v26)
Gestiona la verificación de estado (Pre-Flight Health Check) y el reinicio
ordenado y seguro de los nodos de la infraestructura.
"""

import base64
import hashlib
import http.cookiejar
import os
import re
import sys
import time
import json
import socket
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Any, List, Tuple, Callable, Optional

WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(WORKSPACE_ROOT, ".env")
CONFIG_PATH = os.path.join(WORKSPACE_ROOT, "SCRIPTS", "restart_nodes_config.json")


def _parse_env_line_safe(line_str: str) -> Tuple[str, str]:
    """Parsea una línea KEY=VAL eliminando comentarios inline fuera de comillas."""
    try:
        from modules._paths import resolve_env_line  # type: ignore
        return resolve_env_line()(line_str)
    except Exception:
        try:
            from _paths import resolve_env_line  # type: ignore
            return resolve_env_line()(line_str)
        except Exception:
            k, v = line_str.split("=", 1)
            k = k.strip()
            v = v.strip()
            if v and v[0] in ('"', "'"):
                q = v[0]
                end = v.find(q, 1)
                v = v[1:end] if end != -1 else v[1:]
            else:
                v = v.split("#", 1)[0].strip()
            return k, v


def load_env_safely() -> Dict[str, str]:
    """Carga variables del archivo .env sin exponer secretos."""
    env_vars = {}
    if not os.path.exists(ENV_PATH):
        return env_vars
    try:
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str or line_str.startswith("#") or "=" not in line_str:
                    continue
                k, v = _parse_env_line_safe(line_str)
                if k:
                    env_vars[k] = v.strip().strip('"').strip("'")
    except Exception as e:
        print(f"[WARN] Error al leer .env: {e}", file=sys.stderr)
    return env_vars


def get_resolved_node(node: Dict[str, Any], env_map: Dict[str, str]) -> Dict[str, Any]:
    """Resuelve IPs, puertos y credenciales desde .env con valores fallback y soporte de prefijos S##_."""
    resolved = dict(node)
    
    def resolve_key(key_name: Optional[str], default_val: Any) -> Any:
        if not key_name:
            return default_val
        # 1. Búsqueda exacta
        if key_name in env_map and env_map[key_name]:
            return env_map[key_name]
        # 2. Búsqueda normalizada (ignorando o añadiendo prefijo S##_)
        clean_key = key_name.split("_", 1)[-1] if key_name.startswith("S") and "_" in key_name else key_name
        for k, v in env_map.items():
            if not v:
                continue
            k_clean = k.split("_", 1)[-1] if k.startswith("S") and "_" in k else k
            if k == clean_key or k_clean == clean_key or k.endswith(f"_{clean_key}"):
                return v
        return default_val

    resolved["ip"] = resolve_key(node.get("ip_env_key"), node.get("default_ip", "127.0.0.1"))
    raw_fallbacks = node.get("fallback_ips") or []
    candidates: List[str] = [resolved["ip"]]
    default_ip = node.get("default_ip")
    if default_ip and str(default_ip) not in candidates:
        candidates.append(str(default_ip))
    for fb in raw_fallbacks:
        if fb and str(fb) not in candidates:
            candidates.append(str(fb))
    resolved["candidate_ips"] = candidates
    resolved["user"] = resolve_key(node.get("user_env_key"), node.get("default_user", "root"))
    resolved["password"] = resolve_key(node.get("pass_env_key"), "")
    return resolved


def ping_host(ip: str, timeout_sec: float = 1.5) -> Tuple[bool, float]:
    """Ejecuta un ping ICMP rápido para medir disponibilidad y latencia."""
    if ip in ["127.0.0.1", "localhost"]:
        return True, 0.1
    try:
        t_start = time.perf_counter()
        res = subprocess.run(
            ["ping", "-c", "1", "-W", str(max(1, int(timeout_sec))), ip],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=max(2.0, float(timeout_sec) + 1.0),
        )
        latency = (time.perf_counter() - t_start) * 1000.0
        if res.returncode == 0:
            return True, round(latency, 1)
        return False, -1.0
    except Exception:
        return False, -1.0


def check_tcp_port(ip: str, port: int, timeout_sec: float = 1.5) -> bool:
    """Verifica si un puerto TCP específico está abierto y respondiendo."""
    if not port:
        return True
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout_sec)
            res = s.connect_ex((ip, port))
            return res == 0
    except Exception:
        return False


def _format_uptime(seconds: float) -> str:
    """Formatea segundos de uptime en texto corto (ej.: 3d 04h / 5h 12m / 42m)."""
    try:
        total = int(max(0.0, float(seconds)))
    except Exception:
        return "\u2014"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d {hours:02d}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def _routeros_uptime_seconds(txt: str) -> Optional[float]:
    """Convierte el uptime de RouterOS (1w2d3h4m5s o 1w2d03:12:33) a segundos."""
    import re as _re
    if not txt:
        return None
    w = _re.search(r"(\d+)\s*w", txt)
    d = _re.search(r"(\d+)\s*d", txt)
    hms = _re.search(r"(\d+):(\d+):(\d+)", txt)
    if hms:
        h, m, s = (int(x) for x in hms.groups())
    else:
        hh = _re.search(r"(\d+)\s*h", txt)
        mm = _re.search(r"(\d+)\s*m", txt)
        ss = _re.search(r"(\d+)\s*s", txt)
        h = int(hh.group(1)) if hh else 0
        m = int(mm.group(1)) if mm else 0
        s = int(ss.group(1)) if ss else 0
    total = ((int(w.group(1)) if w else 0) * 604800
             + (int(d.group(1)) if d else 0) * 86400
             + h * 3600 + m * 60 + s)
    return float(total)


def _is_valid_ipv4(addr: str) -> bool:
    """Valida que una cadena sea una dirección IPv4 sintácticamente válida."""
    if not addr:
        return False
    try:
        socket.inet_pton(socket.AF_INET, addr.strip())
        return True
    except OSError:
        return False


def _lookup_ip_by_mac(mac: Optional[str]) -> Optional[str]:
    """Resuelve la IPv4 actual de un dispositivo a partir de su MAC en LAN.

    Consulta `ip neigh` (priorizando REACHABLE/DELAY/PROBE sobre STALE e ignorando
    FAILED/INCOMPLETE) y usa `/proc/net/arp` como fallback.
    """
    if not mac:
        return None
    target_mac = str(mac).strip().lower().replace("-", ":")
    if not re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", target_mac):
        return None

    clean_env = _get_clean_env()
    stale_ip: Optional[str] = None
    try:
        res = subprocess.run(
            ["ip", "neigh"],
            capture_output=True,
            text=True,
            timeout=3,
            env=clean_env,
        )
        if res.returncode == 0:
            for line in (res.stdout or "").splitlines():
                parts = line.split()
                if len(parts) < 4:
                    continue
                ip_cand = parts[0]
                if not _is_valid_ipv4(ip_cand):
                    continue
                lower_parts = [p.lower() for p in parts]
                if "lladdr" not in lower_parts:
                    continue
                mac_idx = lower_parts.index("lladdr") + 1
                if mac_idx >= len(parts):
                    continue
                if parts[mac_idx].lower() != target_mac:
                    continue
                state = parts[-1].upper()
                if state in ("FAILED", "INCOMPLETE"):
                    continue
                if state in ("REACHABLE", "DELAY", "PROBE"):
                    return ip_cand
                if stale_ip is None:
                    stale_ip = ip_cand
    except Exception:
        pass

    if stale_ip:
        return stale_ip

    try:
        with open("/proc/net/arp", "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh.read().splitlines()[1:]:
                parts = line.split()
                if len(parts) < 4:
                    continue
                ip_cand, _hw, flags, hw_addr = parts[0], parts[1], parts[2], parts[3].lower()
                if hw_addr == target_mac and flags.lower() not in ("0x0", "0x00") and _is_valid_ipv4(ip_cand):
                    return ip_cand
    except Exception:
        pass
    return None


def _list_adb_devices(clean_env: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, str]]:
    """Lista sesiones ADB actuales mediante `adb devices -l` (sin efectos secundarios)."""
    env = clean_env if clean_env is not None else _get_clean_env()
    devices: Dict[str, Dict[str, str]] = {}
    try:
        res = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
        )
        if res.returncode != 0:
            return devices
        for line in (res.stdout or "").splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            meta = " ".join(parts[2:])
            model_m = re.search(r"\bmodel:(\S+)", meta)
            devices[serial] = {
                "state": state,
                "model": model_m.group(1) if model_m else "",
                "meta": meta,
            }
    except Exception:
        pass
    return devices


def _parse_adb_uptime_output(raw: str) -> Optional[float]:
    """Parsea uptime de Android 10 / 16 / 17 (/proc/uptime, uptime -p, uptime clásico)."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None

    # 1. Formato /proc/uptime: "285619.11 491499.00"
    m_proc = re.match(r"^(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*$", text)
    if m_proc:
        try:
            return float(m_proc.group(1))
        except ValueError:
            pass

    # 2. Formato `uptime -p`: "up 1 week, 2 days, 4 hours, 5 minutes"
    if text.lower().startswith("up ") and ("hour" in text.lower() or "minute" in text.lower() or "week" in text.lower() or "day" in text.lower()):
        total = 0.0
        matched = False
        for num_s, unit in re.findall(r"(\d+)\s*(week|day|hour|minute)s?", text.lower()):
            val = int(num_s)
            matched = True
            if unit == "week":
                total += val * 604800
            elif unit == "day":
                total += val * 86400
            elif unit == "hour":
                total += val * 3600
            elif unit == "minute":
                total += val * 60
        if matched:
            return total

    # 3. Formato clásico `uptime`: "22:11:38 up 3 days, 7:20, 0 users, load average: ..."
    m_up = re.search(r"\bup\s+(.+?)(?:,\s*\d+\s+user|,\s*load average|$)", text, re.IGNORECASE)
    if m_up:
        seg = m_up.group(1).strip().rstrip(",")
        total = 0.0
        matched = False
        m_w = re.search(r"(\d+)\s*week", seg, re.IGNORECASE)
        if m_w:
            total += int(m_w.group(1)) * 604800
            matched = True
        m_d = re.search(r"(\d+)\s*day", seg, re.IGNORECASE)
        if m_d:
            total += int(m_d.group(1)) * 86400
            matched = True
        m_hm = re.search(r"\b(\d+):(\d+)\b", seg)
        if m_hm:
            total += int(m_hm.group(1)) * 3600 + int(m_hm.group(2)) * 60
            matched = True
        else:
            m_min = re.search(r"(\d+)\s*min", seg, re.IGNORECASE)
            if m_min:
                total += int(m_min.group(1)) * 60
                matched = True
            m_hr = re.search(r"(\d+)\s*hr", seg, re.IGNORECASE)
            if m_hr:
                total += int(m_hr.group(1)) * 3600
                matched = True
        if matched:
            return total

    return None


def _build_adb_candidates(node: Dict[str, Any], env_map: Dict[str, str], preferred_ip: Optional[str] = None) -> List[str]:
    """Construye la lista ordenada de IPs candidatas incluyendo lookup por MAC."""
    resolved = get_resolved_node(node, env_map)
    candidates: List[str] = []
    mac_ip = _lookup_ip_by_mac(node.get("mac"))
    if mac_ip and _is_valid_ipv4(mac_ip):
        candidates.append(mac_ip)
    if preferred_ip and preferred_ip not in candidates:
        candidates.append(str(preferred_ip))
    for ip in resolved.get("candidate_ips") or [resolved["ip"]]:
        if ip and str(ip) not in candidates:
            candidates.append(str(ip))
    if not candidates:
        candidates.append(str(resolved.get("ip") or "127.0.0.1"))
    return candidates


def _resolve_adb_target(
    node: Dict[str, Any],
    env_map: Dict[str, str],
    clean_env: Optional[Dict[str, str]] = None,
    preferred_ip: Optional[str] = None,
) -> Dict[str, Any]:
    """Resuelve sesión ADB activa o reconexión no destructiva multi-subred."""
    env = clean_env if clean_env is not None else _get_clean_env()
    default_port = int(node.get("check_port") or 5555)
    usb_serial = str(node.get("usb_serial") or "").strip()
    candidates = _build_adb_candidates(node, env_map, preferred_ip=preferred_ip)

    devices = _list_adb_devices(env)

    # 1. Reutilizar sesión TCP/Wi-Fi activa (incluyendo puerto TLS dinámico) sin adb disconnect
    for serial, info in devices.items():
        if ":" not in serial:
            continue
        host, port_s = serial.rsplit(":", 1)
        if host in candidates:
            try:
                s_port = int(port_s)
            except ValueError:
                s_port = default_port
            if info.get("state") == "device":
                return {
                    "target": serial,
                    "ip": host,
                    "port": s_port,
                    "state": "device",
                    "candidates": candidates,
                }
            if info.get("state") == "unauthorized":
                return {
                    "target": serial,
                    "ip": host,
                    "port": s_port,
                    "state": "unauthorized",
                    "candidates": candidates,
                }

    # 2. Reutilizar sesión USB si coincide usb_serial
    if usb_serial and usb_serial in devices:
        usb_state = devices[usb_serial].get("state", "")
        if usb_state == "device":
            return {
                "target": usb_serial,
                "ip": candidates[0],
                "port": default_port,
                "state": "device",
                "candidates": candidates,
            }
        if usb_state == "unauthorized":
            return {
                "target": usb_serial,
                "ip": candidates[0],
                "port": default_port,
                "state": "unauthorized",
                "candidates": candidates,
            }

    # 2.5 Sondeo directo get-state para sesiones ya registradas en el daemon ADB
    for cand_ip in candidates:
        target = f"{cand_ip}:{default_port}"
        try:
            st_res = subprocess.run(
                ["adb", "-s", target, "get-state"],
                capture_output=True, text=True, timeout=4, env=env,
            )
            st_out = ((st_res.stdout or "") + " " + (st_res.stderr or "")).strip().lower()
            if "unauthorized" in st_out:
                return {
                    "target": target,
                    "ip": cand_ip,
                    "port": default_port,
                    "state": "unauthorized",
                    "candidates": candidates,
                }
            if st_res.returncode == 0 and (st_res.stdout or "").strip() == "device":
                return {
                    "target": target,
                    "ip": cand_ip,
                    "port": default_port,
                    "state": "device",
                    "candidates": candidates,
                }
        except Exception:
            pass

    # 3. Reconexión no destructiva a <cand_ip>:<default_port> solo si el puerto TCP responde
    for cand_ip in candidates:
        if not check_tcp_port(cand_ip, default_port, timeout_sec=1.5):
            continue
        target = f"{cand_ip}:{default_port}"
        try:
            conn_res = subprocess.run(
                ["adb", "connect", target],
                capture_output=True,
                text=True,
                timeout=6,
                env=env,
            )
            conn_out = ((conn_res.stdout or "") + " " + (conn_res.stderr or "")).lower()
            st_res = subprocess.run(
                ["adb", "-s", target, "get-state"],
                capture_output=True,
                text=True,
                timeout=4,
                env=env,
            )
            st_out = ((st_res.stdout or "") + " " + (st_res.stderr or "")).strip().lower()
            if "unauthorized" in conn_out or "unauthorized" in st_out:
                return {
                    "target": target,
                    "ip": cand_ip,
                    "port": default_port,
                    "state": "unauthorized",
                    "candidates": candidates,
                }
            if st_res.returncode == 0 and (st_res.stdout or "").strip() == "device":
                return {
                    "target": target,
                    "ip": cand_ip,
                    "port": default_port,
                    "state": "device",
                    "candidates": candidates,
                }
        except Exception:
            continue

    return {
        "target": None,
        "ip": candidates[0],
        "port": default_port,
        "state": "offline",
        "candidates": candidates,
    }


def get_node_uptime(node: Dict[str, Any], env_map: Dict[str, str], ip: Optional[str] = None) -> Tuple[Optional[float], str]:
    """Lee el uptime del nodo segun su tipo (local, ADB, RouterOS o Linux por SSH).
    Devuelve (segundos, texto); (None, "\u2014") si no se puede obtener."""
    resolved = get_resolved_node(node, env_map)
    n_type = resolved.get("type", "ssh_linux")
    target_ip = ip or resolved["ip"]
    user = resolved.get("user") or "root"
    pwd = resolved.get("password") or ""
    clean_env = _get_clean_env()
    try:
        if n_type == "localhost":
            with open("/proc/uptime", "r") as fh:
                secs = float(fh.read().split()[0])
            return secs, _format_uptime(secs)

        if n_type == "adb_android":
            adb_info = _resolve_adb_target(node, env_map, clean_env=clean_env, preferred_ip=ip)
            target = adb_info.get("target")
            if adb_info.get("state") != "device" or not target:
                return None, "\u2014"
            for cmd in (
                ["adb", "-s", target, "shell", "cat", "/proc/uptime"],
                ["adb", "-s", target, "shell", "uptime", "-p"],
                ["adb", "-s", target, "shell", "uptime"],
            ):
                try:
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=6, env=clean_env)
                    if res.returncode == 0 and (res.stdout or "").strip():
                        secs = _parse_adb_uptime_output(res.stdout)
                        if secs is not None:
                            return secs, _format_uptime(secs)
                except Exception:
                    continue
            return None, "\u2014"

        if n_type == "chromecast":
            cast_port = int(node.get("check_port") or 8008)
            try:
                req = urllib.request.Request(
                    f"http://{target_ip}:{cast_port}/setup/eureka_info",
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=4) as resp:
                    data = json.loads(resp.read().decode("utf-8", "ignore"))
                up = data.get("uptime")
                if isinstance(up, (int, float)) and up >= 0:
                    secs = float(up)
                    return secs, _format_uptime(secs)
            except Exception:
                pass
            adb_port = int(node.get("adb_port") or 5555)
            target = f"{target_ip}:{adb_port}"
            try:
                st = subprocess.run(
                    ["adb", "-s", target, "get-state"],
                    capture_output=True, text=True, timeout=4, env=clean_env,
                )
                if st.returncode != 0 or st.stdout.strip() != "device":
                    if check_tcp_port(target_ip, adb_port, timeout_sec=1.5):
                        subprocess.run(
                            ["adb", "connect", target],
                            capture_output=True, text=True, timeout=6, env=clean_env,
                        )
                res = subprocess.run(
                    ["adb", "-s", target, "shell", "cat", "/proc/uptime"],
                    capture_output=True, text=True, timeout=6, env=clean_env,
                )
                if res.returncode == 0 and res.stdout.strip():
                    secs = float(res.stdout.split()[0])
                    return secs, _format_uptime(secs)
            except Exception:
                pass
            return None, "\u2014"

        if n_type == "huawei_ont":
            if not pwd:
                return None, "\u2014"
            base_url = f"http://{target_ip}"
            cj = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            try:
                req_tok = urllib.request.Request(f"{base_url}/asp/GetRandCount.asp", method="POST", data=b"")
                with opener.open(req_tok, timeout=5) as r_tok:
                    tok = r_tok.read().decode("utf-8", "ignore").lstrip("\ufeff").strip()
                if not tok:
                    return None, "\u2014"
                pw_b64 = base64.b64encode(pwd.encode("utf-8")).decode("ascii")
                form = urllib.parse.urlencode({
                    "UserName": user,
                    "PassWord": pw_b64,
                    "Language": "english",
                    "x.X_HW_Token": tok,
                }).encode("utf-8")
                req_login = urllib.request.Request(
                    f"{base_url}/login.cgi",
                    data=form,
                    method="POST",
                    headers={
                        "Cookie": "body:Language:english:id=-1",
                        "Referer": f"{base_url}/",
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                )
                with opener.open(req_login, timeout=5) as r_login:
                    r_login.read()
                with opener.open(f"{base_url}/html/ssmp/deviceinfo/deviceinfo.asp", timeout=5) as r_info:
                    html = r_info.read().decode("utf-8", "ignore")
                m = re.search(r"var\s+dev_uptime\s*=\s*['\"](\d+)['\"]", html)
                if m:
                    secs = float(m.group(1))
                    return secs, _format_uptime(secs)
                return None, "\u2014"
            finally:
                try:
                    with opener.open(f"{base_url}/logout.cgi?RequestFile=html/logout.html", timeout=3) as r_out:
                        r_out.read()
                except Exception:
                    pass

        ssh_base, extra_env = _build_ssh_base(user, target_ip, pwd, timeout_sec=4)
        if n_type == "tplink":
            ssh_base = ssh_base + list(_SSH_LEGACY_OPTS)
        remote_cmd = "/system resource print" if n_type == "mikrotik" else "cat /proc/uptime"
        res = subprocess.run(ssh_base + [f"{user}@{target_ip}", remote_cmd],
                             capture_output=True, text=True, timeout=9,
                             env={**clean_env, **extra_env})
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        if n_type == "mikrotik":
            import re as _re
            m = _re.search(r"uptime:\s*(\S+)", out)
            if m:
                secs = _routeros_uptime_seconds(m.group(1))
                if secs is not None:
                    return secs, _format_uptime(secs)
            return None, "\u2014"
        if res.returncode == 0 and res.stdout.strip():
            secs = float(res.stdout.split()[0])
            return secs, _format_uptime(secs)
    except Exception:
        return None, "\u2014"
    return None, "\u2014"


def check_node_health(node: Dict[str, Any], env_map: Dict[str, str]) -> Dict[str, Any]:
    """Realiza el Pre-Flight Health Check completo de un nodo (soporta fallback_ips multi-subred y MAC)."""
    resolved = get_resolved_node(node, env_map)
    n_type = resolved.get("type", "ssh_linux")
    port = node.get("check_port")

    if n_type == "adb_android":
        adb_info = _resolve_adb_target(node, env_map)
        active_ip = adb_info.get("ip") or resolved["ip"]
        state = adb_info.get("state")
        if state == "device":
            is_ping_ok, latency = ping_host(active_ip)
            up_s, up_txt = get_node_uptime(node, env_map, active_ip)
            return {
                "id": node["id"],
                "name": node["name"],
                "ip": active_ip,
                "port": adb_info.get("port") or port,
                "ping_ok": True,
                "port_ok": True,
                "latency_ms": latency if is_ping_ok else 0.0,
                "status": "ONLINE",
                "uptime": up_txt,
                "uptime_s": up_s,
            }
        if state == "unauthorized":
            return {
                "id": node["id"],
                "name": node["name"],
                "ip": active_ip,
                "port": adb_info.get("port") or port,
                "ping_ok": True,
                "port_ok": True,
                "latency_ms": 0.0,
                "status": "UNAUTHORIZED",
                "uptime": "\u2014",
                "uptime_s": None,
            }
        candidates = adb_info.get("candidates") or resolved.get("candidate_ips") or [resolved["ip"]]
    else:
        candidates = resolved.get("candidate_ips") or [resolved["ip"]]

    best_partial: Optional[Dict[str, Any]] = None
    for cand_ip in candidates:
        is_ping_ok, latency = ping_host(cand_ip)
        is_port_ok = check_tcp_port(cand_ip, port) if (is_ping_ok and port) else (is_ping_ok if not port else False)
        if is_ping_ok and (not port or is_port_ok):
            up_s, up_txt = get_node_uptime(node, env_map, cand_ip)
            return {
                "id": node["id"],
                "name": node["name"],
                "ip": cand_ip,
                "port": port,
                "ping_ok": True,
                "port_ok": True,
                "latency_ms": latency,
                "status": "ONLINE",
                "uptime": up_txt,
                "uptime_s": up_s
            }
        if is_ping_ok and best_partial is None:
            best_partial = {
                "id": node["id"],
                "name": node["name"],
                "ip": cand_ip,
                "port": port,
                "ping_ok": True,
                "port_ok": False,
                "latency_ms": latency,
                "status": "PUERTO CERRADO",
                "uptime": "\u2014",
                "uptime_s": None
            }

    if best_partial is not None:
        return best_partial

    return {
        "id": node["id"],
        "name": node["name"],
        "ip": candidates[0],
        "port": port,
        "ping_ok": False,
        "port_ok": False,
        "latency_ms": -1.0,
        "status": "INACCESIBLE",
        "uptime": "\u2014",
        "uptime_s": None
    }


def _get_clean_env() -> Dict[str, str]:
    """Retorna variables de entorno libres de contaminación por AppImages."""
    clean = os.environ.copy()
    clean.pop("LD_LIBRARY_PATH", None)
    clean.pop("PYTHONHOME", None)
    clean.pop("PYTHONPATH", None)
    clean.pop("QT_PLUGIN_PATH", None)
    clean.pop("GTK_PATH", None)
    return clean


# TP-Link EAP antiguo: solo acepta KEX legacy (diffie-hellman-group1-sha1) y ssh-rsa
_SSH_LEGACY_OPTS = [
    "-o", "KexAlgorithms=+diffie-hellman-group1-sha1,diffie-hellman-group14-sha1",
    "-o", "HostKeyAlgorithms=+ssh-rsa",
    "-o", "Ciphers=+aes128-cbc,3des-cbc",
    "-o", "PubkeyAuthentication=no",
    "-o", "PreferredAuthentications=password",
]


def _build_ssh_base(user: str, ip: str, pwd: str, timeout_sec: int = 6) -> Tuple[List[str], Dict[str, str]]:
    """
    Construye el comando SSH base según si hay contraseña (sshpass) o clave SSH.
    CRÍTICO (P0 Seguridad / B-02): Jamás pasa contraseñas por argv (-p). Utiliza sshpass -e
    con la variable SSHPASS inyectada exclusivamente en el entorno local del subproceso.
    """
    base = [
        "ssh",
        "-o", f"ConnectTimeout={timeout_sec}",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR",
        "-o", "SendEnv=LC_ALL",
    ]
    extra_env: Dict[str, str] = {"LC_ALL": "C"}
    if pwd:
        extra_env["SSHPASS"] = pwd
        return ["sshpass", "-e"] + base, extra_env
    else:
        return base + ["-o", "BatchMode=yes"], extra_env


def _is_reboot_disconnect(stderr_text: str, returncode: int) -> bool:
    """Detecta si el cierre de sesión SSH fue provocado por el reinicio del host remoto."""
    if returncode == 0:
        return True
    lower = stderr_text.lower()
    disconnect_indicators = [
        "connection closed",
        "closed by remote host",
        "connection reset",
        "broken pipe",
        "connection refused",
        "kex_exchange_identification",
        "banner exchange",
        "shutdown/reboot",
        "received disconnect",
        "disconnected from",
        "reboot",
        "shutdown",
        "disconnect",
        "closed",
    ]
    return any(ind in lower for ind in disconnect_indicators)


def _execute_adb_reboot(
    target: str,
    n_name: str,
    clean_env: Dict[str, str],
    log: Callable[[str, str], None],
) -> Tuple[bool, str]:
    """Ejecuta reinicio vía ADB con verificación real de desconexión y fallbacks."""
    try:
        log(f"Enviando 'adb reboot' a {n_name} ({target})...", "INFO")
        subprocess.run(
            ["adb", "-s", target, "shell", "input", "keyevent", "KEYCODE_WAKEUP"],
            capture_output=True, text=True, timeout=6, env=clean_env,
        )
        res = subprocess.run(
            ["adb", "-s", target, "reboot"],
            capture_output=True, text=True, timeout=12, env=clean_env,
        )
        out_text = ((res.stdout or "") + " " + (res.stderr or "")).strip()
        if res.returncode != 0 and _is_reboot_disconnect(out_text, res.returncode):
            log(f"Orden de reinicio enviada a {n_name} vía ADB (desconexión confirmada).", "SUCCESS")
            return True, f"Reinicio ADB enviado a {n_name}"
        if res.returncode == 0:
            time.sleep(1.5)
            chk = subprocess.run(
                ["adb", "-s", target, "get-state"],
                capture_output=True, text=True, timeout=4, env=clean_env,
            )
            if chk.returncode != 0 or (chk.stdout or "").strip().lower() != "device":
                log(f"Orden de reinicio enviada a {n_name} vía ADB.", "SUCCESS")
                return True, f"Reinicio ADB enviado a {n_name}"
            log(
                f"'adb reboot' devolvió 0 pero {n_name} sigue en estado 'device'; probando fallback 'svc power reboot'...",
                "WARN",
            )
        else:
            log(
                f"'adb reboot' devolvió código {res.returncode} ({out_text[:120]}); probando fallback 'svc power reboot'...",
                "WARN",
            )

        res_fb = subprocess.run(
            ["adb", "-s", target, "shell", "svc", "power", "reboot"],
            capture_output=True, text=True, timeout=12, env=clean_env,
        )
        fb_text = ((res_fb.stdout or "") + " " + (res_fb.stderr or "")).strip()
        if res_fb.returncode != 0 and _is_reboot_disconnect(fb_text, res_fb.returncode):
            log(f"Orden de reinicio enviada a {n_name} vía 'svc power reboot' (desconexión confirmada).", "SUCCESS")
            return True, f"Reinicio ADB (svc power reboot) enviado a {n_name}"
        if res_fb.returncode == 0:
            time.sleep(1.5)
            chk2 = subprocess.run(
                ["adb", "-s", target, "get-state"],
                capture_output=True, text=True, timeout=4, env=clean_env,
            )
            if chk2.returncode != 0 or (chk2.stdout or "").strip().lower() != "device":
                log(f"Orden de reinicio enviada a {n_name} vía 'svc power reboot'.", "SUCCESS")
                return True, f"Reinicio ADB (svc power reboot) enviado a {n_name}"
            log(
                f"'svc power reboot' devolvió 0 pero {n_name} sigue en estado 'device'; probando fallback 'shell reboot'...",
                "WARN",
            )

        res_fb2 = subprocess.run(
            ["adb", "-s", target, "shell", "reboot"],
            capture_output=True, text=True, timeout=12, env=clean_env,
        )
        fb2_text = ((res_fb2.stdout or "") + " " + (res_fb2.stderr or "")).strip()
        if res_fb2.returncode == 0 or _is_reboot_disconnect(fb2_text, res_fb2.returncode):
            log(f"Orden de reinicio enviada a {n_name} vía 'adb shell reboot'.", "SUCCESS")
            return True, f"Reinicio ADB (shell reboot) enviado a {n_name}"

        err_msg = fb2_text or fb_text or out_text or f"Código de retorno {res_fb2.returncode}"
        log(f"Error reiniciando {n_name} por ADB: {err_msg}", "ERROR")
        return False, err_msg
    except subprocess.TimeoutExpired:
        log(f"La conexión ADB se cerró (reinicio en curso en {n_name}).", "SUCCESS")
        return True, f"Reinicio enviado a {n_name} (conexión cerrada)"
    except FileNotFoundError:
        log("Error: binario 'adb' no encontrado en el host ejecutor.", "ERROR")
        return False, "adb no disponible en el host"
    except Exception as e:
        log(f"Error reiniciando {n_name} por ADB: {e}", "ERROR")
        return False, str(e)


def execute_reboot_node(
    node: Dict[str, Any],
    env_map: Dict[str, str],
    dry_run: bool = False,
    log_cb: Optional[Callable[[str, str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None
) -> Tuple[bool, str]:
    """
    Ejecuta el reinicio de un nodo específico de forma segura.
    Retorna (éxito, mensaje_detalle).
    """
    def log(msg: str, level: str = "INFO"):
        if log_cb:
            log_cb(msg, level)
        else:
            print(f"[{level}] {msg}")

    def _cancelled() -> bool:
        try:
            return bool(is_cancelled and is_cancelled())
        except Exception:
            return False

    if _cancelled():
        log("Reinicio cancelado por el usuario antes de empezar.", "WARN")
        return False, "Cancelado por el usuario"

    resolved = get_resolved_node(node, env_map)
    n_id = resolved["id"]
    n_name = resolved["name"]
    n_type = resolved.get("type", "ssh_linux")
    ip = resolved["ip"]
    if len(resolved.get("candidate_ips", [])) > 1:
        health = check_node_health(node, env_map)
        if health.get("ping_ok"):
            ip = health["ip"]
    user = resolved["user"]
    pwd = resolved["password"]
    
    log(f"Iniciando proceso para '{n_name}' ({ip}) [Tipo: {n_type}]...", "INFO")
    
    if dry_run:
        log(f"[SIMULACIÓN DRY-RUN] Enviando señal ficticia de reinicio a '{n_name}' ({ip})...", "INFO")
        time.sleep(1.2)
        log(f"[SIMULACIÓN DRY-RUN] '{n_name}' procesado con éxito (0 cambios reales).", "SUCCESS")
        return True, "Simulación completada con éxito"

    log(f"[MODO REAL] ⚡ Ejecutando orden de reinicio real para '{n_name}' ({ip}) [Tipo: {n_type}]...", "WARN")

    clean_env = _get_clean_env()

    # 1. Proxmox VE Server
    if n_type == "proxmox":
        try:
            log(f"Conectando a Proxmox ({ip})...", "INFO")
            ssh_base, extra_env = _build_ssh_base(user, ip, pwd, timeout_sec=6)
            ssh_cmd = ssh_base + [f"{user}@{ip}", "systemctl reboot || reboot"]
            sub_env = {**clean_env, **extra_env}
            
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            res = subprocess.run(ssh_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8, env=sub_env)
            if res.returncode == 0 or _is_reboot_disconnect(res.stderr, res.returncode):
                log(f"Comando de reinicio enviado a Proxmox ({ip}).", "SUCCESS")
                return True, "Reinicio enviado a Proxmox"
            else:
                err_msg = res.stderr.strip() or f"Código de retorno {res.returncode}"
                log(f"Error en SSH a Proxmox: {err_msg}", "ERROR")
                return False, err_msg
        except subprocess.TimeoutExpired:
            log(f"Timeout al esperar respuesta de Proxmox (esperado tras el corte de reboot).", "SUCCESS")
            return True, "Reinicio enviado a Proxmox (conexión cerrada)"
        except Exception as e:
            log(f"Error al reiniciar Proxmox: {e}", "ERROR")
            return False, str(e)

    # 2. HP45 (Linux SSH - MX Linux / Debian)
    elif n_type == "ssh_linux":
        try:
            log(f"Enviando orden de reinicio a {n_name} ({user}@{ip})...", "INFO")
            remote_cmd = "sudo -n reboot || sudo -n shutdown -r now || sudo systemctl reboot || reboot"
            ssh_base, extra_env = _build_ssh_base(user, ip, pwd, timeout_sec=5)
            ssh_cmd = ssh_base + [f"{user}@{ip}", remote_cmd]
            sub_env = {**clean_env, **extra_env}
            
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            res = subprocess.run(ssh_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=7, env=sub_env)
            if res.returncode == 0 or _is_reboot_disconnect(res.stderr, res.returncode):
                log(f"Orden de reinicio aceptada por {n_name}.", "SUCCESS")
                return True, f"Reinicio enviado a {n_name}"
            else:
                err_msg = res.stderr.strip() or f"Código de retorno {res.returncode}"
                log(f"Error en SSH hacia {n_name}: {err_msg}", "ERROR")
                return False, err_msg
        except subprocess.TimeoutExpired:
            log(f"Conexión con {n_name} finalizada (reinicio en curso).", "SUCCESS")
            return True, f"Reinicio ejecutado en {n_name}"
        except Exception as e:
            log(f"Fallo en SSH hacia {n_name}: {e}", "ERROR")
            return False, str(e)

    # 3. MikroTik Router & AP
    elif n_type == "mikrotik":
        try:
            log(f"Enviando comando RouterOS '/system reboot' a {n_name} ({ip})...", "INFO")
            script_reboot = "/system reboot"
            ssh_base, extra_env = _build_ssh_base(user, ip, pwd, timeout_sec=6)
            ssh_cmd = ssh_base + [f"{user}@{ip}", script_reboot]
            sub_env = {**clean_env, **extra_env}
            
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            proc = subprocess.Popen(ssh_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=sub_env)
            try:
                out, err = proc.communicate(input="y\n", timeout=6)
                if proc.returncode == 0 or _is_reboot_disconnect(err, proc.returncode):
                    log(f"Comando RouterOS enviado a {n_name} ({ip}).", "SUCCESS")
                    return True, f"Reinicio enviado a {n_name}"
                else:
                    err_msg = err.strip() or f"Código de retorno {proc.returncode}"
                    log(f"Error en RouterOS hacia {n_name}: {err_msg}", "ERROR")
                    return False, err_msg
            except subprocess.TimeoutExpired:
                proc.kill()
                log(f"MikroTik {n_name} cerró el socket (reinicio iniciado).", "SUCCESS")
                return True, f"Reinicio enviado a {n_name}"
        except Exception as e:
            log(f"Error al enviar reboot a MikroTik {n_name}: {e}", "ERROR")
            return False, str(e)

    # 4. TP-Link AP EAP110 v3 (HTTP Web UI; SSH mapea admin a perfil guest sin escritura)
    elif n_type == "tplink":
        if not pwd:
            err_msg = "Credencial S20_TPLINK_AP_PASS no configurada en .env"
            log(f"Error TP-Link ({ip}): {err_msg}", "ERROR")
            return False, err_msg
        req_timeout = min(int(node.get("timeout") or 10), 12)
        base_url = f"http://{ip}"
        try:
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            log(f"Autenticando por HTTP en TP-Link AP ({base_url})...", "INFO")
            cj = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            with opener.open(f"{base_url}/", timeout=req_timeout) as r0:
                r0.read()
            pw_md5 = hashlib.md5(pwd.encode("utf-8")).hexdigest().upper()
            login_data = urllib.parse.urlencode({"username": user, "password": pw_md5}).encode("utf-8")
            req_login = urllib.request.Request(
                f"{base_url}/",
                data=login_data,
                method="POST",
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": f"{base_url}/",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            with opener.open(req_login, timeout=req_timeout) as r_login:
                r_login.read()
            with opener.open(f"{base_url}/data/login.json", timeout=req_timeout) as r_chk:
                chk_body = r_chk.read().decode("utf-8", "ignore")
            try:
                chk_json = json.loads(chk_body)
            except ValueError:
                err_msg = "Respuesta inesperada en /data/login.json (login HTTP no confirmado)"
                log(f"Error TP-Link ({ip}): {err_msg}", "ERROR")
                return False, err_msg
            if int(chk_json.get("error", -1)) != 0:
                err_msg = f"Login HTTP rechazado por TP-Link (error={chk_json.get('error')})"
                log(f"Error TP-Link ({ip}): {err_msg}", "ERROR")
                return False, err_msg
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            log(f"Sesión HTTP confirmada. Enviando reinicio a TP-Link AP ({ip})...", "INFO")
            req_reboot = urllib.request.Request(
                f"{base_url}/data/configReboot.json?_={int(time.time() * 1000)}",
                method="GET",
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": f"{base_url}/",
                },
            )
            with opener.open(req_reboot, timeout=req_timeout) as r_reb:
                status = getattr(r_reb, "status", r_reb.getcode())
                r_reb.read()
            if 200 <= int(status) < 300:
                log(f"Orden de reinicio aceptada por TP-Link AP ({ip}) [HTTP {status}].", "SUCCESS")
                return True, f"Reinicio HTTP enviado a TP-Link AP ({ip})"
            err_msg = f"HTTP {status} al invocar /data/configReboot.json"
            log(f"Error TP-Link ({ip}): {err_msg}", "ERROR")
            return False, err_msg
        except (TimeoutError, socket.timeout) as e:
            log(f"Timeout tras enviar reinicio HTTP a TP-Link AP ({ip}): {e}", "ERROR")
            return False, f"Timeout HTTP en TP-Link AP: {e}"
        except urllib.error.HTTPError as e:
            err_msg = f"HTTP {e.code}: {e.reason}"
            log(f"Error HTTP en TP-Link AP ({ip}): {err_msg}", "ERROR")
            return False, err_msg
        except Exception as e:
            err_msg = str(e)
            log(f"Error reiniciando TP-Link AP ({ip}): {err_msg}", "ERROR")
            return False, err_msg

    # 4.5 Tablet / Dispositivo Android vía ADB over network (SM-T550, etc.)
    elif n_type == "adb_android":
        adb_port = int(node.get("check_port") or 5555)
        try:
            log(f"Resolviendo sesión ADB para {n_name}...", "INFO")
            adb_info = _resolve_adb_target(node, env_map, clean_env=clean_env, preferred_ip=ip)
            if adb_info.get("state") == "unauthorized":
                err_msg = "ADB no autorizado: acepta la clave RSA en la pantalla del dispositivo"
                log(f"Error ADB ({adb_info.get('target') or ip}): {err_msg}", "ERROR")
                return False, err_msg
            target = adb_info.get("target")
            if adb_info.get("state") == "device" and target:
                log(f"Sesión ADB activa reutilizada para {n_name} ({target}).", "INFO")
                return _execute_adb_reboot(target, n_name, clean_env, log)

            candidates = adb_info.get("candidates") or [ip]
            last_err = "sin respuesta de adb connect"
            for cand_ip in candidates:
                cand_target = f"{cand_ip}:{adb_port}"
                log(f"Conectando vía 'adb connect {cand_target}'...", "INFO")
                out_conn = ""
                connected = False
                for intento in (1, 2, 3):
                    res = subprocess.run(
                        ["adb", "connect", cand_target],
                        capture_output=True, text=True, timeout=12, env=clean_env,
                    )
                    out_conn = ((res.stdout or "") + " " + (res.stderr or "")).strip()
                    low_conn = out_conn.lower()
                    if "unauthorized" in low_conn:
                        err_msg = "ADB no autorizado: acepta la clave RSA en la pantalla del dispositivo"
                        log(f"Error ADB ({cand_target}): {err_msg}", "ERROR")
                        return False, err_msg
                    if "connected" in low_conn and "failed" not in low_conn and "cannot" not in low_conn:
                        connected = True
                        break
                    log(f"Intento {intento}/3 de adb connect ({cand_target}) falló: {out_conn[:120]}", "WARN")
                    time.sleep(2)
                if not connected:
                    last_err = out_conn or last_err
                    continue
                st_res2 = subprocess.run(
                    ["adb", "-s", cand_target, "get-state"],
                    capture_output=True, text=True, timeout=6, env=clean_env,
                )
                st_out2 = ((st_res2.stdout or "") + " " + (st_res2.stderr or "")).strip().lower()
                if "unauthorized" in st_out2:
                    err_msg = "ADB no autorizado: acepta la clave RSA en la pantalla del dispositivo"
                    log(f"Error ADB ({cand_target}): {err_msg}", "ERROR")
                    return False, err_msg
                if st_res2.returncode == 0 and "device" in (st_res2.stdout or "").strip().lower():
                    return _execute_adb_reboot(cand_target, n_name, clean_env, log)
                last_err = f"Estado ADB inválido tras conectar ({cand_target}): {st_out2 or 'desconocido'}"

            low_err = last_err.lower()
            if "no route to host" in low_err or "timed out" in low_err or "host is down" in low_err:
                last_err += " — el dispositivo está offline o con WiFi dormido (desbloquear/encender pantalla o revisar IP)"
            log(f"Fallo adb connect hacia {n_name} ({candidates}): {last_err}", "ERROR")
            return False, last_err
        except FileNotFoundError:
            log("Error: binario 'adb' no encontrado en el host ejecutor.", "ERROR")
            return False, "adb no disponible en el host"
        except Exception as e:
            log(f"Error reiniciando {n_name} por ADB: {e}", "ERROR")
            return False, str(e)

    # 4.6 ONT Huawei CANTV (HG8245W5-6T · HTTP CGI con token CSRF)
    elif n_type == "huawei_ont":
        if not pwd:
            err_msg = "Credencial S19_HUAWEI_CANTV_PASS no configurada en .env"
            log(f"Error ONT Huawei ({ip}): {err_msg}", "ERROR")
            return False, err_msg
        req_timeout = min(int(node.get("timeout") or 12), 15)
        base_url = f"http://{ip}"
        try:
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            log(f"Solicitando token de login a ONT Huawei ({base_url})...", "INFO")
            cj = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            req_tok = urllib.request.Request(f"{base_url}/asp/GetRandCount.asp", method="POST", data=b"")
            with opener.open(req_tok, timeout=req_timeout) as r_tok:
                tok = r_tok.read().decode("utf-8", "ignore").lstrip("\ufeff").strip()
            if not tok:
                err_msg = "No se obtuvo token desde /asp/GetRandCount.asp"
                log(f"Error ONT Huawei ({ip}): {err_msg}", "ERROR")
                return False, err_msg
            pw_b64 = base64.b64encode(pwd.encode("utf-8")).decode("ascii")
            form = urllib.parse.urlencode({
                "UserName": user,
                "PassWord": pw_b64,
                "Language": "english",
                "x.X_HW_Token": tok,
            }).encode("utf-8")
            req_login = urllib.request.Request(
                f"{base_url}/login.cgi",
                data=form,
                method="POST",
                headers={
                    "Cookie": "body:Language:english:id=-1",
                    "Referer": f"{base_url}/",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            with opener.open(req_login, timeout=req_timeout) as r_login:
                r_login.read()
            cfg_url = f"{base_url}/html/ssmp/cfgfile/cfgfile.asp"
            with opener.open(cfg_url, timeout=req_timeout) as r_cfg:
                cfg_html = r_cfg.read().decode("utf-8", "ignore")
            m = re.search(r'id="hwonttoken"[^>]*value="([^"]+)"', cfg_html, re.I) or re.search(
                r'name="onttoken"[^>]*value="([^"]+)"', cfg_html, re.I
            )
            if not m:
                err_msg = "Login Huawei rechazado o token CSRF (hwonttoken) no encontrado"
                log(f"Error ONT Huawei ({ip}): {err_msg}", "ERROR")
                return False, err_msg
            hw_token = m.group(1)
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            log(f"Sesión confirmada. Enviando DBSave + ResetBoard a ONT Huawei ({ip})...", "WARN")
            reboot_url = (
                f"{base_url}/html/ssmp/cfgfile/set.cgi"
                "?x=InternetGatewayDevice.X_HW_DEBUG.SSP.DBSave"
                "&y=InternetGatewayDevice.X_HW_DEBUG.SMP.DM.ResetBoard"
                "&RequestFile=html/ssmp/cfgfile/cfgfile.asp"
            )
            reb_data = urllib.parse.urlencode({"x.X_HW_Token": hw_token}).encode("utf-8")
            req_reb = urllib.request.Request(
                reboot_url,
                data=reb_data,
                method="POST",
                headers={
                    "Referer": cfg_url,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            try:
                with opener.open(req_reb, timeout=req_timeout) as r_reb:
                    status = getattr(r_reb, "status", r_reb.getcode())
                    r_reb.read()
                if 200 <= int(status) < 300:
                    log(f"Orden de reinicio aceptada por ONT Huawei ({ip}) [HTTP {status}].", "SUCCESS")
                    return True, f"Reinicio HTTP enviado a ONT Huawei ({ip})"
                err_msg = f"HTTP {status} al invocar ResetBoard"
                log(f"Error ONT Huawei ({ip}): {err_msg}", "ERROR")
                return False, err_msg
            except (TimeoutError, socket.timeout, urllib.error.URLError) as e_reb:
                if _is_reboot_disconnect(str(e_reb), 1) or isinstance(e_reb, (TimeoutError, socket.timeout)):
                    log(f"ONT Huawei ({ip}) cerró la conexión (reinicio en curso).", "SUCCESS")
                    return True, f"Reinicio enviado a ONT Huawei ({ip}, conexión cerrada)"
                err_msg = str(e_reb)
                log(f"Error de red reiniciando ONT Huawei ({ip}): {err_msg}", "ERROR")
                return False, err_msg
        except urllib.error.HTTPError as e:
            err_msg = f"HTTP {e.code}: {e.reason}"
            log(f"Error HTTP en ONT Huawei ({ip}): {err_msg}", "ERROR")
            return False, err_msg
        except Exception as e:
            err_msg = str(e)
            log(f"Error reiniciando ONT Huawei ({ip}): {err_msg}", "ERROR")
            return False, err_msg

    # 4.8 Chromecast vía ADB (:5555 si está configurado) con fallback Cast HTTP API (:8008/setup/reboot)
    elif n_type == "chromecast":
        adb_port = node.get("adb_port")
        if adb_port:
            try:
                if _cancelled():
                    log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                    return False, "Cancelado por el usuario"
                adb_node = {**node, "check_port": int(adb_port)}
                adb_info = _resolve_adb_target(adb_node, env_map, clean_env=clean_env, preferred_ip=ip)
                target = adb_info.get("target")
                if adb_info.get("state") == "device" and target:
                    log(f"Reiniciando {n_name} vía ADB ({target})...", "INFO")
                    ok_adb, msg_adb = _execute_adb_reboot(target, n_name, clean_env, log)
                    if ok_adb:
                        return True, msg_adb
                    log(f"Fallo reinicio ADB en {n_name} ({msg_adb}); probando Cast HTTP :{node.get('check_port') or 8008}...", "WARN")
                elif adb_info.get("state") == "unauthorized":
                    log(f"ADB no autorizado en {n_name}; probando Cast HTTP...", "WARN")
            except Exception as e_adb:
                log(f"Aviso intentando ADB en {n_name} ({e_adb}); probando Cast HTTP...", "WARN")

        cast_port = int(node.get("check_port") or 8008)
        url = f"http://{ip}:{cast_port}/setup/reboot"
        req_timeout = min(int(node.get("timeout") or 8), 8)
        try:
            if _cancelled():
                log(f"Reinicio cancelado antes de ejecutar en {n_name}.", "WARN")
                return False, "Cancelado por el usuario"
            log(f"Enviando POST de reinicio a {n_name} ({url})...", "INFO")
            req = urllib.request.Request(
                url,
                data=b'{"params": "now"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                status = getattr(resp, "status", resp.getcode())
                if 200 <= int(status) < 300:
                    log(f"Orden de reinicio aceptada por {n_name} ({ip}:{cast_port}) [HTTP {status}].", "SUCCESS")
                    return True, f"Reinicio enviado a {n_name} ({ip}:{cast_port})"
                err_msg = f"HTTP {status} desde {url}"
                log(f"Respuesta inesperada de {n_name}: {err_msg}", "ERROR")
                return False, err_msg
        except urllib.error.HTTPError as e:
            err_msg = f"HTTP {e.code}: {e.reason}"
            log(f"Error HTTP reiniciando {n_name} ({url}): {err_msg}", "ERROR")
            return False, err_msg
        except (urllib.error.URLError, TimeoutError) as e:
            err_msg = str(e)
            log(f"Error de red/timeout reiniciando {n_name} ({url}): {err_msg}", "ERROR")
            return False, err_msg
        except Exception as e:
            err_msg = str(e)
            log(f"Error reiniciando {n_name}: {err_msg}", "ERROR")
            return False, err_msg

    # 5. Localhost HP15 (Debian 13 SysVinit / Sudo NOPASSWD)
    elif n_type == "localhost":
        log("🚨 PREPARANDO REINICIO LOCAL DEL HOST HP15...", "WARN")
        log("Ejecutando reinicio determinista de HP15 (sin bloqueos de red ni pantallas colgadas)...", "INFO")
        try:
            cmd = ["sudo", "-n", "/usr/local/bin/hp15-safe-reboot.sh"]
            subprocess.Popen(cmd, env=clean_env)
            return True, "Reinicio limpio de HP15 emitido"
        except Exception as e:
            log(f"Aviso con hp15-safe-reboot: {e}. Intentando reboot -f...", "WARN")
            try:
                subprocess.Popen(["sudo", "-n", "reboot", "-f"], env=clean_env)
                return True, "Reinicio forzado de HP15 emitido"
            except Exception as e2:
                log(f"Error al reiniciar localmente: {e2}", "ERROR")
                return False, str(e2)

    return False, "Tipo de nodo desconocido"
