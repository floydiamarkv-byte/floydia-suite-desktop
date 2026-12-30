#!/usr/bin/env python3
"""
Catálogo dinámico y modelos de opciones para la pestaña Cleaner de FloydIA Suite.
Soporta Chromium/Chrome/Brave/Vivaldi/Edge multi-perfil, Firefox (profiles.ini),
Sistema Linux (autodetecta apt/pacman) y cachés seguros de desarrollo/IDEs.
"""

import configparser
import json
import os
import shutil
from typing import Any, Dict, List, Optional

from modules.cleaner_actions import (
    ActionChromeLogout,
    ActionCommand,
    ActionDelete,
    ActionRemoteTrash,
    ActionTrashMounts,
    ActionVacuum,
    BleachAction,
    _CAT_TO_BROWSER,
    profile_has_protected_extension,
)

CURRENT_USER = os.environ.get("USER", "tec")


# ── MODELO DE LIMPIADORES Y OPCIONES ──────────────────────────────────────────
class CleanerOption:
    def __init__(
        self,
        opt_id: str,
        label: str,
        description: str,
        actions: List[BleachAction],
        default_checked: bool = True,
        is_warning: bool = False,
        warning_msg: str = "",
        profile_dir: str = "",
        browser: str = "",
        requires_sudo: bool = False,
    ):
        self.opt_id = opt_id
        self.label = label
        self.description = description
        self.actions = actions
        self.default_checked = default_checked
        self.is_warning = is_warning
        self.warning_msg = warning_msg
        self.profile_dir = profile_dir
        self.browser = browser
        self.requires_sudo = requires_sudo


class CleanerCategory:
    def __init__(self, cat_id: str, label: str, icon: str, description: str):
        self.cat_id = cat_id
        self.label = label
        self.icon = icon
        self.description = description
        self.options: List[CleanerOption] = []

    def add_option(self, option: CleanerOption):
        self.options.append(option)


# ── DESCUBRIMIENTO DINÁMICO MULTI-PERFIL CHROMIUM ─────────────────────────────
def discover_chromium_profiles(base_config_dir: str, base_cache_dir: str) -> List[Dict[str, Any]]:
    """
    Descubre dinámicamente todos los perfiles en un navegador Chromium
    (Default, Profile 1..N, Guest Profile).
    """
    profiles: List[Dict[str, Any]] = []
    if not os.path.exists(base_config_dir):
        return profiles

    local_state_file = os.path.join(base_config_dir, "Local State")
    profile_info_cache: Dict[str, Any] = {}
    if os.path.exists(local_state_file):
        try:
            with open(local_state_file, "r", encoding="utf-8", errors="ignore") as f:
                ls_data = json.load(f)
                profile_info_cache = ls_data.get("profile", {}).get("info_cache", {})
        except Exception:
            pass

    for entry in os.listdir(base_config_dir):
        if entry == "Default" or entry.startswith("Profile ") or entry == "Guest Profile":
            config_profile_dir = os.path.join(base_config_dir, entry)
            if not os.path.isdir(config_profile_dir):
                continue

            cache_profile_dir = os.path.join(base_cache_dir, entry)
            display_name = entry
            if entry in profile_info_cache and isinstance(profile_info_cache[entry], dict):
                info = profile_info_cache[entry]
                name_val = info.get("name")
                email_val = info.get("user_name")
                if name_val and email_val and name_val != email_val:
                    display_name = f"{name_val} ({email_val})"
                elif name_val:
                    display_name = name_val
                elif email_val:
                    display_name = email_val
            else:
                pref_file = os.path.join(config_profile_dir, "Preferences")
                if os.path.exists(pref_file):
                    try:
                        with open(pref_file, "r", encoding="utf-8", errors="ignore") as pf:
                            p_data = json.load(pf)
                            name_val = p_data.get("profile", {}).get("name")
                            if name_val:
                                display_name = name_val
                    except Exception:
                        pass

            profiles.append({
                "folder_name": entry,
                "display_name": display_name,
                "config_path": config_profile_dir,
                "cache_path": cache_profile_dir,
            })

    def sort_key(p: Dict[str, Any]):
        fn = p["folder_name"]
        if fn == "Default":
            return (0, 0, fn)
        if fn.startswith("Profile "):
            try:
                return (1, int(fn.split()[1]), fn)
            except ValueError:
                return (1, 999, fn)
        return (2, 0, fn)

    profiles.sort(key=sort_key)
    return profiles


def build_chromium_cleaner_category(
    cat_id: str,
    browser_label: str,
    browser_icon: str,
    config_base: str,
    cache_base: str,
) -> Optional[CleanerCategory]:
    """Construye un CleanerCategory con soporte multi-perfil para un navegador Chromium."""
    config_dir = os.path.expanduser(config_base)
    cache_dir = os.path.expanduser(cache_base)

    if not os.path.exists(config_dir) and not os.path.exists(cache_dir):
        return None

    profiles = discover_chromium_profiles(config_dir, cache_dir)
    if not profiles:
        return None

    cat = CleanerCategory(
        cat_id=cat_id,
        label=f"{browser_label} ({len(profiles)} Perfiles)",
        icon=browser_icon,
        description=f"Limpieza granular multi-perfil de {browser_label}. Extensiones y Bitwarden 100% blindados.",
    )

    # 1. Opciones Globales del Navegador
    global_actions = [
        ActionDelete(os.path.join(config_dir, "Crashpad"), "walk.all", "Crashpad global"),
        ActionDelete(os.path.join(config_dir, "Crash Reports"), "walk.all", "Crash Reports global"),
        ActionDelete(os.path.join(config_dir, "component_crx_cache"), "walk.all", "Component CRX Cache"),
        ActionDelete(os.path.join(config_dir, "GraphiteDawnCache"), "walk.all", "Graphite Dawn Cache"),
        ActionDelete(os.path.join(config_dir, "GrShaderCache"), "walk.all", "GrShader Cache"),
        ActionDelete(os.path.join(config_dir, "ShaderCache"), "walk.all", "Shader Cache global"),
    ]
    cat.add_option(CleanerOption(
        opt_id=f"{cat_id}__global_cache",
        label="🌐 Caché Global & Crashpad del Sistema",
        description="Elimina informes de fallos y caché compartida de shaders de la aplicación.",
        actions=global_actions,
        default_checked=True,
    ))

    # 2. Opciones por cada Perfil Detectado
    for p in profiles:
        fn = p["folder_name"]
        dn = p["display_name"]
        cp = p["config_path"]
        cached = p["cache_path"]
        profile_option_idx = len(cat.options)

        # 2.1 Caché Web Principal & Code Cache
        web_cache_actions = [
            ActionDelete(os.path.join(cached, "Cache"), "walk.all", "Caché HTTP"),
            ActionDelete(os.path.join(cached, "Code Cache"), "walk.all", "Code Cache JS/Wasm"),
            ActionDelete(os.path.join(cached, "image_cache"), "walk.all", "Image Cache"),
            ActionDelete(os.path.join(cp, "Cache"), "walk.all", "Caché de perfil"),
            ActionDelete(os.path.join(cp, "Code Cache"), "walk.all", "Code Cache de perfil"),
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__web_cache",
            label=f"⚡ Caché Web — [{dn}]",
            description=f"Elimina archivos temporales de páginas web, JS compilado e imágenes en {dn}.",
            actions=web_cache_actions,
            default_checked=True,
        ))

        # 2.2 GPU & Shader Cache
        gpu_actions = [
            ActionDelete(os.path.join(cp, "GPUCache"), "walk.all", "GPUCache"),
            ActionDelete(os.path.join(cp, "DawnCache"), "walk.all", "DawnCache"),
            ActionDelete(os.path.join(cp, "ShaderCache"), "walk.all", "ShaderCache"),
            ActionDelete(os.path.join(cp, "GrShaderCache"), "walk.all", "GrShaderCache"),
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__gpu_cache",
            label=f"🎮 GPU & Shader Cache — [{dn}]",
            description=f"Caché de aceleración gráfica y shaders WebGL en {dn}.",
            actions=gpu_actions,
            default_checked=True,
        ))

        # 2.3 Service Worker Cache Storage (fail-safe si tiene Bitwarden)
        sw_skipped = profile_has_protected_extension(cp)
        sw_actions = [] if sw_skipped else [
            ActionDelete(os.path.join(cp, "Service Worker", "CacheStorage"), "walk.all", "Service Worker Cache"),
            ActionDelete(os.path.join(cp, "Service Worker", "ScriptCache"), "walk.all", "Service Worker ScriptCache"),
        ]
        sw_label = f"🛠️ Service Workers Storage — [{dn}]"
        sw_desc = (
            f"⚠️ OMITIDO — perfil con extensiones protegidas (Bitwarden); el caché de Service "
            f"Worker no es identificable de forma segura en Chromium." if sw_skipped
            else f"Caché offline de aplicaciones web en {dn} (preservando bases de datos de extensiones)."
        )
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__service_workers",
            label=sw_label,
            description=sw_desc,
            actions=sw_actions,
            default_checked=True,
        ))

        # 2.4 SQLite VACUUM (Optimización sin pérdida de datos, con WAL checkpoint)
        vacuum_actions = [
            ActionVacuum(os.path.join(cp, "History"), "VACUUM History"),
            ActionVacuum(os.path.join(cp, "Cookies"), "VACUUM Cookies"),
            ActionVacuum(os.path.join(cp, "Network", "Cookies"), "VACUUM Network Cookies"),
            ActionVacuum(os.path.join(cp, "Favicons"), "VACUUM Favicons"),
            ActionVacuum(os.path.join(cp, "Top Sites"), "VACUUM Top Sites"),
            ActionVacuum(os.path.join(cp, "Shortcuts"), "VACUUM Shortcuts"),
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__sqlite_vacuum",
            label=f"🗄️ SQLite VACUUM (Desfragmentar) — [{dn}]",
            description=f"Desfragmenta bases de datos SQLite en {dn} (con checkpoint WAL) para reducir tamaño sin borrar datos.",
            actions=vacuum_actions,
            default_checked=True,
        ))

        # 2.5 Todo el Historial del Perfil (incluyendo WAL/SHM)
        history_actions = [
            ActionDelete(os.path.join(cp, "History"), "file", "Historial de navegación"),
            ActionDelete(os.path.join(cp, "History-journal"), "file", "Journal de historial"),
            ActionDelete(os.path.join(cp, "History-wal"), "file", "WAL de historial"),
            ActionDelete(os.path.join(cp, "History-shm"), "file", "SHM de historial"),
            ActionDelete(os.path.join(cp, "Visited Links"), "file", "Enlaces visitados"),
            ActionDelete(os.path.join(cp, "Top Sites"), "file", "Sitios más visitados"),
            ActionDelete(os.path.join(cp, "Top Sites-journal"), "file", "Journal de sitios más visitados"),
            ActionDelete(os.path.join(cp, "Top Sites-wal"), "file", "WAL de sitios más visitados"),
            ActionDelete(os.path.join(cp, "Top Sites-shm"), "file", "SHM de sitios más visitados"),
            ActionDelete(os.path.join(cp, "Shortcuts"), "file", "Atajos de barra de direcciones"),
            ActionDelete(os.path.join(cp, "Shortcuts-journal"), "file", "Journal de atajos"),
            ActionDelete(os.path.join(cp, "Shortcuts-wal"), "file", "WAL de atajos"),
            ActionDelete(os.path.join(cp, "Shortcuts-shm"), "file", "SHM de atajos"),
            ActionDelete(os.path.join(cp, "Network Action Predictor"), "file", "Predictor de URLs"),
            ActionDelete(os.path.join(cp, "Network Action Predictor-journal"), "file", "Journal de predictor"),
            ActionDelete(os.path.join(cp, "Media History"), "file", "Historial multimedia"),
            ActionDelete(os.path.join(cp, "Media History-journal"), "file", "Journal multimedia"),
            ActionDelete(os.path.join(cp, "DIPS"), "file", "DIPS"),
            ActionDelete(os.path.join(cp, "DIPS-journal"), "file", "DIPS journal"),
            ActionDelete(os.path.join(cp, "DIPS-wal"), "file", "DIPS WAL"),
            ActionDelete(os.path.join(cp, "DIPS-shm"), "file", "DIPS SHM"),
            ActionDelete(os.path.join(cp, "History Provider Cache"), "file", "History Provider Cache"),
            ActionDelete(os.path.join(cp, "Sessions_Encrypted"), "walk.all", "Sesiones cifradas (Chrome 158+)"),
        ]
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__history",
            label=f"📜 Todo el Historial — [{dn}]",
            description=(
                f"Elimina el historial de navegación (incluyendo SQLite WAL/SHM), enlaces visitados y sitios frecuentes en {dn}. "
                f"Conserva intactas cookies, sesiones iniciadas, autocompletado y plugins."
            ),
            actions=history_actions,
            default_checked=False,
            is_warning=True,
            warning_msg="Se borrará el historial de navegación de este perfil (cierra el navegador antes).",
        ))

        # 2.5b Logout Google & Sesiones Activas
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__google_logout",
            label=f"🔓 Logout Google & Sesiones — [{dn}]",
            description=(
                f"Cierra sesión de cuentas Google y sitios web en {dn} purgando Cookies, Sessions, Accounts, "
                f"Sync Data, token_service (Web Data) y account_info (Preferences). Bitwarden, Bookmarks y autofill siguen 100% blindados."
            ),
            actions=[ActionChromeLogout(cp, f"Logout Google ({dn})")],
            default_checked=False,
            is_warning=True,
            warning_msg="Cerrará la sesión de Google y sitios web en este perfil (Bitwarden y Bookmarks intactos).",
        ))

        # 2.6 Caché de Plugins (excepto Bitwarden y datos de sesión de extensiones)
        plugin_cache_actions = [
            ActionDelete(os.path.join(cp, "Pepper Data"), "walk.all", "Pepper Data de plugins"),
            ActionDelete(os.path.join(cp, "File System", "Plugins"), "walk.all", "File System de plugins"),
        ]
        if not sw_skipped:
            plugin_cache_actions.append(
                ActionDelete(os.path.join(cp, "Service Worker", "ScriptCache"), "walk.all", "ScriptCache de plugins")
            )
        plugin_desc = (
            f"Limpia cachés temporales de plugins en {dn}. Bitwarden, extensiones instaladas y sus datos de sesión/2FA "
            f"permanecen 100% blindados."
        )
        if sw_skipped:
            plugin_desc += " (ScriptCache omitido por presencia de Bitwarden)."
        cat.add_option(CleanerOption(
            opt_id=f"{cat_id}__{fn}__plugin_cache",
            label=f"🧩 Caché de Plugins (excepto Bitwarden) — [{dn}]",
            description=plugin_desc,
            actions=plugin_cache_actions,
            default_checked=False,
            is_warning=True,
            warning_msg="Limpia solo cachés temporales de plugins; Bitwarden y sesiones 2FA siguen protegidos.",
        ))

        for _opt in cat.options[profile_option_idx:]:
            _opt.profile_dir = cp
            _opt.browser = _CAT_TO_BROWSER.get(cat_id, "")

    return cat


# ── DESCUBRIMIENTO Y CATÁLOGO FIREFOX (profiles.ini) ──────────────────────────
def build_firefox_cleaner_category(
    base_dir: str = "~/.mozilla/firefox",
    cache_base: str = "~/.cache/mozilla/firefox",
) -> Optional[CleanerCategory]:
    """Construye un CleanerCategory multi-perfil para Mozilla Firefox leyendo profiles.ini."""
    cfg_dir = os.path.expanduser(base_dir)
    cch_dir = os.path.expanduser(cache_base)
    if not os.path.isdir(cfg_dir):
        return None

    profiles: List[Dict[str, str]] = []
    ini_path = os.path.join(cfg_dir, "profiles.ini")
    if os.path.isfile(ini_path):
        cp_parser = configparser.ConfigParser()
        try:
            cp_parser.read(ini_path, encoding="utf-8")
            for section in cp_parser.sections():
                if not section.startswith("Profile"):
                    continue
                path_val = cp_parser.get(section, "Path", fallback="").strip()
                if not path_val:
                    continue
                is_rel = cp_parser.getboolean(section, "IsRelative", fallback=True)
                full_path = os.path.join(cfg_dir, path_val) if is_rel else path_val
                if not os.path.isdir(full_path):
                    continue
                name_val = cp_parser.get(section, "Name", fallback=os.path.basename(full_path)).strip()
                folder_name = os.path.basename(path_val.rstrip(os.sep))
                profiles.append({
                    "folder_name": folder_name,
                    "display_name": name_val or folder_name,
                    "config_path": full_path,
                    "cache_path": os.path.join(cch_dir, folder_name),
                })
        except (configparser.Error, OSError):
            profiles = []

    if not profiles:
        for entry in sorted(os.listdir(cfg_dir)):
            if ".default" in entry or ".release" in entry:
                full_path = os.path.join(cfg_dir, entry)
                if os.path.isdir(full_path):
                    profiles.append({
                        "folder_name": entry,
                        "display_name": entry,
                        "config_path": full_path,
                        "cache_path": os.path.join(cch_dir, entry),
                    })

    if not profiles:
        return None

    cat = CleanerCategory(
        cat_id="firefox_browser",
        label=f"Mozilla Firefox ({len(profiles)} Perfiles)",
        icon="🦊",
        description="Limpieza multi-perfil de Firefox: cache2, startupCache, thumbnails, crash reports y SQLite VACUUM.",
    )

    crash_dir = os.path.join(cfg_dir, "Crash Reports")
    if os.path.isdir(crash_dir):
        cat.add_option(CleanerOption(
            opt_id="firefox_browser__crash_reports",
            label="💥 Crash Reports de Firefox",
            description="Elimina informes de fallos globales de Mozilla Firefox.",
            actions=[ActionDelete(crash_dir, "walk.all", "Firefox Crash Reports")],
            default_checked=True,
            browser="firefox",
        ))

    for p in profiles:
        fn = p["folder_name"]
        dn = p["display_name"]
        pp = p["config_path"]
        pc = p["cache_path"]

        cat.add_option(CleanerOption(
            opt_id=f"firefox_browser__{fn}__web_cache",
            label=f"⚡ Caché Firefox (cache2/startupCache) — [{dn}]",
            description=f"Elimina cache2, startupCache y thumbnails del perfil Firefox {dn}.",
            actions=[
                ActionDelete(os.path.join(pc, "cache2"), "walk.all", "Firefox cache2"),
                ActionDelete(os.path.join(pc, "startupCache"), "walk.all", "Firefox startupCache"),
                ActionDelete(os.path.join(pc, "thumbnails"), "walk.all", "Firefox thumbnails"),
                ActionDelete(os.path.join(pp, "startupCache"), "walk.all", "Firefox profile startupCache"),
                ActionDelete(os.path.join(pp, "shader-cache"), "walk.all", "Firefox shader-cache"),
            ],
            default_checked=True,
            profile_dir=pp,
            browser="firefox",
        ))

        cat.add_option(CleanerOption(
            opt_id=f"firefox_browser__{fn}__sqlite_vacuum",
            label=f"🗄️ SQLite VACUUM (places/cookies/favicons) — [{dn}]",
            description=f"Desfragmenta bases SQLite de Firefox en {dn} con checkpoint WAL sin borrar datos.",
            actions=[
                ActionVacuum(os.path.join(pp, "places.sqlite"), "VACUUM places.sqlite"),
                ActionVacuum(os.path.join(pp, "cookies.sqlite"), "VACUUM cookies.sqlite"),
                ActionVacuum(os.path.join(pp, "favicons.sqlite"), "VACUUM favicons.sqlite"),
                ActionVacuum(os.path.join(pp, "webappsstore.sqlite"), "VACUUM webappsstore.sqlite"),
            ],
            default_checked=True,
            profile_dir=pp,
            browser="firefox",
        ))

        cat.add_option(CleanerOption(
            opt_id=f"firefox_browser__{fn}__sessions",
            label=f"📜 Sesiones Guardadas Firefox — [{dn}]",
            description=f"Elimina respaldos de sesión (sessionstore) en {dn}. Conserva marcadores y contraseñas.",
            actions=[
                ActionDelete(os.path.join(pp, "sessionstore-backups"), "walk.all", "Firefox sessionstore-backups"),
                ActionDelete(os.path.join(pp, "sessionstore.jsonlz4"), "file", "Firefox sessionstore.jsonlz4"),
            ],
            default_checked=False,
            is_warning=True,
            warning_msg="Se perderán las pestañas abiertas y respaldos de sesión de Firefox.",
            profile_dir=pp,
            browser="firefox",
        ))

    return cat


# ── SISTEMA LINUX (AUTODETECCIÓN APT / PACMAN) ────────────────────────────────
def build_system_cleaner_category() -> CleanerCategory:
    """Construye las opciones de limpieza del Sistema Operativo Linux."""
    cat = CleanerCategory(
        cat_id="linux_system",
        label="Sistema Linux & Entorno de Usuario",
        icon="🐧",
        description="Limpieza de miniaturas, papeleras locales y de montajes /mnt/, logs y temporales seguros.",
    )

    cat.add_option(CleanerOption(
        opt_id="system__thumbnails",
        label="🖼️ Caché de Miniaturas (Thumbnails)",
        description="Elimina miniaturas generadas por el administrador de archivos en ~/.cache/thumbnails/.",
        actions=[
            ActionDelete(os.path.expanduser("~/.cache/thumbnails"), "walk.all", "Thumbnails ~/.cache"),
        ],
        default_checked=True,
    ))

    cat.add_option(CleanerOption(
        opt_id="system__trash",
        label="🗑️ Papelera del Sistema (~/.local/share/Trash)",
        description="Vacía los archivos de la papelera en ~/.local/share/Trash/ (files, expunged, info).",
        actions=[
            ActionDelete(os.path.expanduser("~/.local/share/Trash/files"), "walk.all", "Papelera Files"),
            ActionDelete(os.path.expanduser("~/.local/share/Trash/info"), "walk.all", "Papelera Info"),
            ActionDelete(os.path.expanduser("~/.local/share/Trash/expunged"), "walk.all", "Papelera Expunged"),
        ],
        default_checked=False,
        is_warning=True,
        warning_msg="Los archivos en la papelera del sistema serán eliminados permanentemente.",
    ))

    cat.add_option(CleanerOption(
        opt_id="system__mnt_trash",
        label="💾 Papeleras en Montajes /mnt/ (.recycle, .Trash-*)",
        description=(
            "Busca y vacía carpetas .recycle y .Trash-* en montajes /mnt/ permitidos "
            "(excluye montajes privados protegidos) con timeout anti-cuelgues. Requiere Sudo."
        ),
        actions=[ActionTrashMounts("Papeleras en /mnt/*")],
        default_checked=False,
        is_warning=True,
        warning_msg="Elimina permanentemente papeleras en unidades montadas de /mnt/. Se recomienda activar Modo Sudo.",
        requires_sudo=True,
    ))

    cat.add_option(CleanerOption(
        opt_id="system__hp45_trash",
        label="💻 Papelera Remota HP45 (~/.local/share/Trash)",
        description="Vacía los archivos de la papelera en la laptop secundaria HP45 vía SSH.",
        actions=[ActionRemoteTrash("Papelera Remota HP45")],
        default_checked=False,
        is_warning=True,
        warning_msg="Los archivos en la papelera de la laptop HP45 serán eliminados permanentemente vía SSH.",
    ))

    cat.add_option(CleanerOption(
        opt_id="system__user_tmp",
        label="🧹 Archivos Temporales de Usuario (/tmp)",
        description="Elimina sockets efímeros y archivos temporales creados por el usuario en /tmp.",
        actions=[
            ActionDelete(f"/tmp/hsperfdata_{CURRENT_USER}", "walk.all", "Java TMP"),
            ActionDelete("/tmp/.org.chromium.Chromium.*", "glob", "Chromium TMP Sockets"),
            ActionDelete("/tmp/.org.chromium.*", "glob", "Chromium TMP Files"),
        ],
        default_checked=True,
    ))

    cat.add_option(CleanerOption(
        opt_id="system__user_logs",
        label="📋 Cachés Gráficos & Logs Efímeros de Usuario",
        description="Elimina cachés regenerables de fontconfig, mesa shader y gstreamer.",
        actions=[
            ActionDelete(os.path.expanduser("~/.cache/fontconfig"), "walk.all", "Fontconfig cache"),
            ActionDelete(os.path.expanduser("~/.cache/mesa_shader_cache"), "walk.all", "Mesa Shader Cache"),
            ActionDelete(os.path.expanduser("~/.cache/gstreamer-1.0"), "walk.all", "Gstreamer cache"),
        ],
        default_checked=True,
    ))

    cat.add_option(CleanerOption(
        opt_id="system__recent_files",
        label="🕘 Historial de Archivos Recientes (recently-used.xbel)",
        description="Limpia la lista de archivos abiertos recientemente por el escritorio GTK/Qt.",
        actions=[
            ActionDelete(os.path.expanduser("~/.local/share/recently-used.xbel"), "file", "recently-used.xbel"),
        ],
        default_checked=False,
        is_warning=True,
        warning_msg="Elimina el historial de archivos recientes del escritorio.",
    ))

    if shutil.which("apt-get"):
        cat.add_option(CleanerOption(
            opt_id="system__apt_cache",
            label="📦 Caché de Paquetes APT (apt-get clean)",
            description="Limpia paquetes .deb descargados en /var/cache/apt/archives/. Requiere Sudo.",
            actions=[
                ActionCommand(
                    ["apt-get", "clean"],
                    "Limpieza de caché APT vía apt-get clean",
                    preview_cmd=["du", "-sh", "/var/cache/apt/archives"],
                    require_sudo=True,
                ),
                ActionDelete("/var/cache/apt/archives/*.deb", "glob", "Paquetes .deb descargados"),
            ],
            default_checked=False,
            is_warning=True,
            warning_msg="Limpia los archivos .deb descargados. Requiere permisos Sudo.",
            requires_sudo=True,
        ))

    if shutil.which("paccache") or shutil.which("pacman"):
        if shutil.which("paccache"):
            pac_cmd = ["paccache", "-rk2"]
            pac_desc = "Conservar solo las últimas 2 versiones en caché Pacman"
        else:
            pac_cmd = ["pacman", "-Sc", "--noconfirm"]
            pac_desc = "Limpiar caché de paquetes Pacman antiguos"
        cat.add_option(CleanerOption(
            opt_id="system__pacman_cache",
            label="📦 Caché de Paquetes Pacman",
            description=f"{pac_desc}. Requiere Sudo.",
            actions=[
                ActionCommand(
                    pac_cmd,
                    pac_desc,
                    preview_cmd=["du", "-sh", "/var/cache/pacman/pkg"],
                    require_sudo=True,
                ),
            ],
            default_checked=False,
            is_warning=True,
            warning_msg="Limpia paquetes cacheados de Pacman. Requiere permisos Sudo.",
            requires_sudo=True,
        ))

    cat.add_option(CleanerOption(
        opt_id="system__journal_vacuum",
        label="📑 Compactación de Logs Systemd Journal (3d)",
        description="Compacta y retiene solo los últimos 3 días del historial de systemd journalctl. Requiere Sudo.",
        actions=[
            ActionCommand(
                ["journalctl", "--vacuum-time=3d"],
                "Compactar logs de systemd a 3 días",
                preview_cmd=["journalctl", "--disk-usage"],
                require_sudo=True,
            ),
        ],
        default_checked=False,
        is_warning=True,
        warning_msg="Elimina registros de systemd anteriores a 3 días. Requiere Sudo.",
        requires_sudo=True,
    ))

    cat.add_option(CleanerOption(
        opt_id="system__crash_reports",
        label="💥 Informes de Fallos & Core Dumps del Sistema",
        description="Elimina informes de error del kernel y volcados de memoria en /var/crash/ y systemd coredump. Requiere Sudo.",
        actions=[
            ActionDelete("/var/crash/*", "glob", "Crash reports del sistema"),
            ActionDelete("/var/lib/systemd/coredump/*", "glob", "Systemd core dumps"),
        ],
        default_checked=False,
        requires_sudo=True,
    ))

    cat.add_option(CleanerOption(
        opt_id="system__rotated_system_logs",
        label="🗜️ Logs Rotados y Comprimidos (/var/log/*.gz)",
        description="Elimina archivos de registro antiguos comprimidos y rotados en /var/log/. Requiere Sudo.",
        actions=[
            ActionDelete("/var/log/*.gz", "glob", "Logs comprimidos .gz"),
            ActionDelete("/var/log/*.1", "glob", "Logs rotados .1"),
            ActionDelete("/var/log/*.old", "glob", "Logs antiguos .old"),
        ],
        default_checked=False,
        requires_sudo=True,
    ))

    return cat


# ── DESARROLLO, IDES & APPS (CACHÉS SEGUROS) ──────────────────────────────────
def build_dev_and_apps_cleaner_category() -> Optional[CleanerCategory]:
    """
    Construye categoría de cachés seguros para entornos de desarrollo, Flatpak e IDEs.
    NUNCA toca ~/.config/Antigravity*, User/ ni settings.json.
    """
    cat = CleanerCategory(
        cat_id="dev_apps",
        label="Desarrollo, IDEs & Apps (Cachés Seguros)",
        icon="🛠️",
        description="Cachés regenerables de Python/Node/Rust/Go, Flatpak e IDEs Electron (sin tocar configuraciones).",
    )

    # 1. Python / Node / Rust / Go
    dev_targets = [
        ("~/.cache/pip", "Caché de Pip"),
        ("~/.cache/uv", "Caché de uv"),
        ("~/.npm/_cacache", "Caché de NPM"),
        ("~/.cache/yarn", "Caché de Yarn"),
        ("~/.local/share/pnpm/store", "Store de pnpm"),
        ("~/.bun/install/cache", "Caché de Bun"),
        ("~/.cache/go-build", "Caché de Go build"),
    ]
    dev_actions = [
        ActionDelete(os.path.expanduser(path), "walk.all", desc)
        for path, desc in dev_targets
        if os.path.exists(os.path.expanduser(path))
    ]
    if dev_actions:
        cat.add_option(CleanerOption(
            opt_id="system__dev_caches",
            label="⚙️ Cachés de Desarrollo (pip, uv, npm, yarn, pnpm, bun, go)",
            description="Elimina cachés regenerables de gestores de paquetes detectados en este equipo.",
            actions=dev_actions,
            default_checked=False,
        ))

    # 2. Flatpak
    flatpak_root = os.path.expanduser("~/.var/app")
    if os.path.isdir(flatpak_root):
        cat.add_option(CleanerOption(
            opt_id="dev_apps__flatpak_cache",
            label="📦 Cachés de Apps Flatpak (~/.var/app/*/cache)",
            description="Limpia cachés temporales de aplicaciones Flatpak sin tocar sus datos ni configuraciones.",
            actions=[
                ActionDelete(os.path.join(flatpak_root, "*", "cache"), "glob", "Flatpak app caches"),
            ],
            default_checked=False,
        ))

    # 3. Cachés seguros de IDEs Electron (NUNCA Antigravity, NUNCA User/ ni settings.json)
    safe_ide_subdirs = ("Cache", "Code Cache", "CachedData", "GPUCache", "DawnCache")
    ide_candidates = [
        ("vscode", "VS Code", "~/.config/Code"),
        ("cursor", "Cursor", "~/.config/Cursor"),
        ("vscodium", "VSCodium", "~/.config/VSCodium"),
    ]
    for ide_key, ide_name, ide_base in ide_candidates:
        base_exp = os.path.expanduser(ide_base)
        if not os.path.isdir(base_exp):
            continue
        ide_actions = [
            ActionDelete(os.path.join(base_exp, sub), "walk.all", f"{ide_name} {sub}")
            for sub in safe_ide_subdirs
            if os.path.isdir(os.path.join(base_exp, sub))
        ]
        if ide_actions:
            cat.add_option(CleanerOption(
                opt_id=f"dev_apps__ide_{ide_key}",
                label=f"💻 Caché Seguro {ide_name} (sin User/settings)",
                description=f"Limpia únicamente Cache/Code Cache/CachedData/GPUCache/DawnCache de {ide_name}.",
                actions=ide_actions,
                default_checked=False,
            ))

    # 4. Docker opcional
    if shutil.which("docker"):
        cat.add_option(CleanerOption(
            opt_id="dev_apps__docker_prune",
            label="🐳 Docker System Prune (contenedores/imágenes sin usar)",
            description="Ejecuta `docker system prune -f` para liberar capas, contenedores detenidos y redes huérfanas.",
            actions=[
                ActionCommand(
                    ["docker", "system", "prune", "-f"],
                    "Docker system prune",
                    preview_cmd=["docker", "system", "df"],
                    require_sudo=False,
                ),
            ],
            default_checked=False,
            is_warning=True,
            warning_msg="Elimina contenedores detenidos, redes sin usar e imágenes huérfanas de Docker.",
        ))

    if not cat.options:
        return None
    return cat
