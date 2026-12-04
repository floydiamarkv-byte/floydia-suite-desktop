#!/usr/bin/env python3
"""
FLOYDIA SUITE 2.0 — Sistema de Diseño, Paleta y Tema QSS (FLOYDIA V6)
"""

import os
import threading
from typing import Optional
from PyQt6.QtCore import QThread, Qt, QRect, QSize, QPoint
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QLayout, QSizePolicy

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(PROJECT_ROOT, "assets")

def resolve_app_icon() -> str:
    """Busca y retorna la ruta del icono de la aplicación con prioridad visual."""
    user_icons = os.path.expanduser("~/.local/share/icons")
    candidates = [
        os.path.join(ASSETS_DIR, "icon.png"),
        os.path.join(ASSETS_DIR, "icon.svg"),
        os.path.join(ASSETS_DIR, "logo.png"),
        os.path.join(user_icons, "floydia_icon.png"),
        os.path.join(user_icons, "floydia_suite.png")
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return ""

def resolve_sidebar_logo() -> Optional[str]:
    """Busca la mejor imagen de logotipo para la cabecera del sidebar."""
    user_icons = os.path.expanduser("~/.local/share/icons")
    candidates = [
        os.path.join(ASSETS_DIR, "logo.png"),
        os.path.join(ASSETS_DIR, "logo.svg"),
        os.path.join(ASSETS_DIR, "icon.png"),
        os.path.join(user_icons, "floydia_logo.png")
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None

def load_smooth_pixmap(path: str, width: int, height: int) -> QPixmap:
    """Carga un pixmap y lo escala nítidamente con SmoothTransformation preservando aspect ratio."""
    if not path or not os.path.exists(path):
        return QPixmap()
    pix = QPixmap(path)
    if pix.isNull():
        return pix
    return pix.scaled(
        width, height,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation
    )

ICON_APP = resolve_app_icon()
SIDEBAR_LOGO = resolve_sidebar_logo()

# Colores de Marca FLOYDIA Enterprise Slate (Regla 90/8/2, cero halación)
COLOR_BG_DARK = "#111418"       # Grafito-slate elevado (base principal)
COLOR_BG_CARD = "#171B21"       # Superficie de tarjetas y tablas
COLOR_BG_CARD_HOVER = "#1D222A"
COLOR_BG_ACTIVE = "#232A35"
COLOR_BORDER = "#262D38"        # Divisor sutil silencioso
COLOR_BORDER_FOCUS = "#3B7D82"
COLOR_PRIMARY_CYAN = "#5CB3AC"  # Teal empresarial FloydIA (para acentos de texto e iconos)
COLOR_PRIMARY_ACCENT = "#1D7270"  # Teal sólido para botones primarios y marca activa
COLOR_PRIMARY_HOVER = "#217E7B"
COLOR_SECONDARY_BLUE = "#5B8EC9"
COLOR_TEXT_MAIN = "#D8DEE9"     # Off-white descansado (sin halación)
COLOR_TEXT_MUTED = "#8B95A5"
COLOR_DANGER = "#D46262"
COLOR_SUCCESS = "#4CA87A"
COLOR_WARNING = "#D49B4B"

# Colores Temáticos por Proveedor (Taxonomía Multi-Cuenta)
COLOR_PROV_GOOGLE = "#00F5D4"       # Cyan brillante
COLOR_PROV_NVIDIA = "#10B981"       # Verde esmeralda NIM
COLOR_PROV_DEEPSEEK = "#38BDF8"     # Azul cielo DeepSeek
COLOR_PROV_MISTRAL = "#F59E0B"      # Ámbar / Naranja Mistral
COLOR_PROV_OPENROUTER = "#A855F7"   # Púrpura OpenRouter
COLOR_PROV_GROQ = "#EC4899"         # Rosa LPU Groq
COLOR_PROV_ZAI = "#6366F1"          # Índigo Z.AI
COLOR_PROV_ANTHROPIC = "#F97316"    # Naranja cálido Claude
COLOR_PROV_OPENAI = "#22C55E"       # Verde OpenAI
COLOR_PROV_OLLAMA = "#94A3B8"       # Pizarra Homelab
COLOR_PROV_CLOUDFLARE = "#F38020"   # Naranja Cloudflare
COLOR_PROV_BAI = "#3B82F6"          # Azul B.AI
COLOR_PROV_TOKENROUTER = "#8B5CF6"  # Violeta TokenRouter
COLOR_PROV_ZENMUX = "#EC4899"       # Rosa ZenMux
COLOR_PROV_SEEKAI = "#06B6D4"       # Cian SeekAI
COLOR_PROV_GOROUTER = "#10B981"     # Esmeralda GoRouter
COLOR_PROV_JUSTWORKER = "#6366F1"   # Índigo JustWorker
COLOR_PROV_FIREWORKS = "#E11D48"    # Carmesí Fireworks
COLOR_PROV_DASHSCOPE = "#FF6A00"    # Naranja Alibaba
COLOR_PROV_KIMI = "#0EA5E9"         # Azul Kimi Moonshot
COLOR_PROV_CUSTOM = "#CBD5E1"       # Gris claro Custom

PROVIDER_COLORS = {
    "google": COLOR_PROV_GOOGLE,
    "nvidia": COLOR_PROV_NVIDIA,
    "deepseek": COLOR_PROV_DEEPSEEK,
    "mistral": COLOR_PROV_MISTRAL,
    "openrouter": COLOR_PROV_OPENROUTER,
    "groq": COLOR_PROV_GROQ,
    "z-ai": COLOR_PROV_ZAI,
    "zai": COLOR_PROV_ZAI,
    "anthropic": COLOR_PROV_ANTHROPIC,
    "openai": COLOR_PROV_OPENAI,
    "ollama": COLOR_PROV_OLLAMA,
    "cloudflare": COLOR_PROV_CLOUDFLARE,
    "b_ai": COLOR_PROV_BAI,
    "bai": COLOR_PROV_BAI,
    "tokenrouter": COLOR_PROV_TOKENROUTER,
    "zenmux": COLOR_PROV_ZENMUX,
    "seekai": COLOR_PROV_SEEKAI,
    "gorouter": COLOR_PROV_GOROUTER,
    "justworker": COLOR_PROV_JUSTWORKER,
    "fireworks": COLOR_PROV_FIREWORKS,
    "dashscope": COLOR_PROV_DASHSCOPE,
    "alibaba": COLOR_PROV_DASHSCOPE,
    "kimi": COLOR_PROV_KIMI,
    "moonshot": COLOR_PROV_KIMI,
    "airforce": "#14B8A6",
    "deepgram": "#10B981",
    "custom": COLOR_PROV_CUSTOM
}

def get_provider_color(provider: str) -> str:
    """Retorna el color temático HEX para el proveedor especificado."""
    if not provider:
        return COLOR_PROV_CUSTOM
    p = provider.lower().strip()
    return PROVIDER_COLORS.get(p, COLOR_PROV_CUSTOM)

def get_account_badge_label(account_tag: str, provider: str = "") -> str:
    """Formatea la etiqueta de cuenta canónica asegurando formato [C1], [C2], etc."""
    tag = (account_tag or "").strip().upper()
    if not tag:
        tag = "C1"
    if not tag.startswith("["):
        tag = f"[{tag}]"
    return tag


class CancellableThread(QThread):
    """Base de worker con cancelación cooperativa y timeout seguro."""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.requestInterruption()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set() or self.isInterruptionRequested()

    def wait_or_cancel(self, seconds: float) -> bool:
        """Cancela cooperativamente y espera la finalización del hilo con timeout (B-09 GLM)."""
        self.cancel()
        return self.wait(int(max(0.0, seconds) * 1000))


def is_worker_running(worker: Optional[QThread]) -> bool:
    """Comprueba de forma segura si un worker existe y sigue activo sin lanzar RuntimeError si fue eliminado en C++."""
    if worker is None:
        return False
    try:
        return worker.isRunning()
    except RuntimeError:
        return False


def stop_worker(worker: Optional[QThread], timeout_ms: int = 2500) -> bool:
    """Detiene un worker de forma determinista y cooperativa sin terminate() destructivo (B4 Claude)."""
    if not is_worker_running(worker):
        return True

    if hasattr(worker, "cancel"):
        try:
            worker.cancel()
        except Exception:
            pass

    try:
        worker.requestInterruption()
        if worker.wait(timeout_ms):
            return True
        worker.quit()
        if worker.wait(500):
            return True
        import logging
        logging.getLogger("theme").warning(
            "Worker %s no finalizó tras %dms + quit(); posible bloqueo en I/O.",
            type(worker).__name__, timeout_ms
        )
        return False
    except Exception as exc:
        import logging
        logging.getLogger("theme").exception("Error deteniendo worker %s: %s", type(worker).__name__, exc)
        return False


FLOYDIA_SUITE_QSS = f"""
QMainWindow {{
    background-color: {COLOR_BG_DARK};
}}

QWidget {{
    color: {COLOR_TEXT_MAIN};
    font-family: 'IBM Plex Sans', 'Inter', 'Segoe UI', sans-serif;
    font-size: 13px;
}}

/* Sidebar de Navegación */
QFrame#Sidebar {{
    background-color: {COLOR_BG_DARK};
    border-right: 1px solid {COLOR_BORDER};
    min-width: 230px;
    max-width: 250px;
}}

QFrame#HeaderFrame {{
    background-color: {COLOR_BG_CARD};
    border-bottom: 1px solid {COLOR_BORDER};
    padding: 10px 16px;
}}

/* Botones de Navegación Sidebar Estilo Empresarial */
QPushButton[class="NavBtn"], QPushButton.NavBtn, QPushButton[active] {{
    background-color: transparent;
    color: {COLOR_TEXT_MUTED};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12px;
    text-align: left;
}}

QPushButton[class="NavBtn"]:hover, QPushButton.NavBtn:hover {{
    background-color: {COLOR_BG_CARD_HOVER};
    border: 1px solid transparent;
    color: {COLOR_TEXT_MAIN};
}}

QPushButton[class="NavBtn"][active="true"], QPushButton.NavBtn[active="true"], QPushButton[active="true"] {{
    background-color: {COLOR_BG_ACTIVE};
    color: {COLOR_TEXT_MAIN};
    border: 1px solid {COLOR_BORDER};
    border-left: 3px solid {COLOR_PRIMARY_ACCENT};
    font-weight: 600;
}}

/* Tarjetas Bento */
QFrame[class="CardFrame"], QFrame.CardFrame, QFrame#CardFrame {{
    background-color: {COLOR_BG_CARD};
    border: 1px solid {COLOR_BORDER};
    border-radius: 8px;
    padding: 10px;
}}

QFrame[class="CardFrame"]:hover, QFrame.CardFrame:hover, QFrame#CardFrame:hover {{
    border: 1px solid #323B49;
    background-color: {COLOR_BG_CARD_HOVER};
}}

QFrame#NodeCard {{
    background-color: {COLOR_BG_CARD};
    border: 1px solid {COLOR_BORDER};
    border-radius: 8px;
}}

QFrame#NodeCard:hover {{
    border: 1px solid {COLOR_BORDER_FOCUS};
    background-color: {COLOR_BG_CARD_HOVER};
}}

/* Botones Generales Sobrios */
QPushButton {{
    background-color: {COLOR_BG_CARD};
    color: {COLOR_TEXT_MAIN};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12px;
}}

QPushButton:hover {{
    background-color: {COLOR_BG_CARD_HOVER};
    border: 1px solid #364152;
    color: {COLOR_TEXT_MAIN};
}}

QPushButton#PrimaryBtn {{
    background-color: {COLOR_PRIMARY_ACCENT};
    color: #F4F7F9;
    border: 1px solid #268986;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
    padding: 7px 14px;
}}

QPushButton#PrimaryBtn:hover {{
    background-color: {COLOR_PRIMARY_HOVER};
    border-color: #2E9B97;
    color: #FFFFFF;
}}

QPushButton#PrimaryBtn:disabled {{
    background-color: {COLOR_BG_ACTIVE};
    color: #596373;
    border: 1px solid {COLOR_BORDER};
}}

QPushButton#DangerBtn {{
    background-color: rgba(212, 98, 98, 0.14);
    color: {COLOR_DANGER};
    border: 1px solid rgba(212, 98, 98, 0.40);
    border-radius: 6px;
    font-weight: 600;
    font-size: 12px;
    padding: 6px 12px;
}}

QPushButton#DangerBtn:hover {{
    background-color: rgba(212, 98, 98, 0.24);
    border: 1px solid {COLOR_DANGER};
}}

QPushButton#SecondaryBtn {{
    background-color: {COLOR_BG_CARD};
    color: {COLOR_TEXT_MAIN};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 11px;
}}

QPushButton#SecondaryBtn:hover {{
    background-color: {COLOR_BG_CARD_HOVER};
    border: 1px solid #364152;
    color: #F4F7F9;
}}

QPushButton#ArrowBtn {{
    background-color: {COLOR_BG_CARD};
    color: {COLOR_TEXT_MUTED};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    padding: 2px 6px;
    font-weight: bold;
    font-size: 11px;
}}

QPushButton#ArrowBtn:hover {{
    background-color: {COLOR_PRIMARY_ACCENT};
    color: #F4F7F9;
}}

/* Botones de Acción Especial y Propagación 1-Clic */
QPushButton#ActionSyncBtn {{
    background-color: {COLOR_PRIMARY_ACCENT};
    color: #F4F7F9;
    font-weight: 600;
    font-size: 12px;
    border: 1px solid #268986;
    border-radius: 6px;
    padding: 7px 14px;
}}

QPushButton#ActionSyncBtn:hover {{
    background-color: {COLOR_PRIMARY_HOVER};
    color: #FFFFFF;
}}

QPushButton#DeepSeekActionBtn {{
    background-color: #1F3552;
    color: {COLOR_TEXT_MAIN};
    border: 1px solid #33527A;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 11px;
}}

QPushButton#DeepSeekActionBtn:hover {{
    background-color: #284468;
    border: 1px solid {COLOR_SECONDARY_BLUE};
    color: #FFFFFF;
}}

/* Entradas y Textos */
QLineEdit, QPlainTextEdit, QTextEdit {{
    background-color: {COLOR_BG_DARK};
    color: {COLOR_TEXT_MAIN};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 7px 9px;
    selection-background-color: {COLOR_PRIMARY_ACCENT};
    selection-color: #F4F7F9;
}}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid {COLOR_BORDER_FOCUS};
}}

QComboBox {{
    background-color: {COLOR_BG_CARD};
    color: {COLOR_TEXT_MAIN};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 6px 12px;
}}

QComboBox:hover {{
    border: 1px solid {COLOR_BORDER_FOCUS};
}}

QComboBox QAbstractItemView {{
    background-color: {COLOR_BG_CARD};
    color: {COLOR_TEXT_MAIN};
    selection-background-color: {COLOR_BG_ACTIVE};
    selection-color: {COLOR_TEXT_MAIN};
    border: 1px solid {COLOR_BORDER};
}}

/* Tablas y Listas */
QTableWidget {{
    background-color: {COLOR_BG_CARD};
    border: 1px solid {COLOR_BORDER};
    border-radius: 8px;
    gridline-color: #1E242E;
    selection-background-color: rgba(29, 114, 112, 0.22);
    selection-color: {COLOR_TEXT_MAIN};
}}

QTableWidget::item {{
    padding: 5px;
    border-bottom: 1px solid #1E242E;
}}

QTableWidget::item:selected {{
    background-color: rgba(29, 114, 112, 0.22);
    color: {COLOR_TEXT_MAIN};
}}

QHeaderView::section {{
    background-color: #14181E;
    color: {COLOR_TEXT_MUTED};
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid {COLOR_BORDER};
    font-weight: 600;
    font-size: 12px;
}}

QHeaderView::section:hover {{
    background-color: {COLOR_BG_CARD_HOVER};
    color: {COLOR_TEXT_MAIN};
}}

/* Scrollbars */
QScrollBar:vertical {{
    background-color: {COLOR_BG_DARK};
    width: 8px;
    margin: 0px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical {{
    background-color: #2E3746;
    min-height: 20px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {COLOR_BORDER_FOCUS};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    background-color: {COLOR_BG_DARK};
    height: 8px;
    margin: 0px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal {{
    background-color: #2E3746;
    min-width: 20px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {COLOR_BORDER_FOCUS};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

/* Barras de Progreso */
QProgressBar {{
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    text-align: center;
    background-color: {COLOR_BG_DARK};
    color: {COLOR_TEXT_MAIN};
    font-weight: 600;
    height: 18px;
}}

QProgressBar::chunk {{
    background-color: {COLOR_PRIMARY_ACCENT};
    border-radius: 5px;
}}

/* TabWidget */
QTabWidget::pane {{
    border: 1px solid {COLOR_BORDER};
    background-color: {COLOR_BG_CARD};
    border-radius: 8px;
    top: -1px;
}}

QTabBar::tab {{
    background-color: {COLOR_BG_DARK};
    color: {COLOR_TEXT_MUTED};
    border: 1px solid {COLOR_BORDER};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 14px;
    margin-right: 4px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: {COLOR_BG_CARD};
    color: {COLOR_TEXT_MAIN};
    border-top: 2px solid {COLOR_PRIMARY_ACCENT};
}}

QTabBar::tab:hover:!selected {{
    background-color: {COLOR_BG_CARD_HOVER};
    color: {COLOR_TEXT_MAIN};
}}

QCheckBox {{
    spacing: 8px;
    font-weight: 600;
    color: {COLOR_TEXT_MAIN};
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1px solid #38BDF8;
    background-color: #070D14;
}}

QCheckBox::indicator:checked {{
    background-color: {COLOR_PRIMARY_CYAN};
    border: 1px solid {COLOR_PRIMARY_CYAN};
}}

QRadioButton {{
    spacing: 8px;
    font-weight: 600;
    color: {COLOR_TEXT_MAIN};
}}

QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 8px;
    border: 1px solid #38BDF8;
    background-color: #070D14;
}}

QRadioButton::indicator:checked {{
    background-color: {COLOR_PRIMARY_CYAN};
    border: 1px solid {COLOR_PRIMARY_CYAN};
}}

/* Diálogos y Modales de Confirmación (Alto Contraste Estilo macOS Sheet) */
QMessageBox, QDialog {{
    background-color: #0A1220;
    color: {COLOR_TEXT_MAIN};
    border: 1px solid #24446C;
    border-radius: 12px;
}}

QMessageBox QLabel, QDialog QLabel {{
    color: #F8FAFC;
    font-size: 12px;
    background: transparent;
    border: none;
    padding: 6px;
}}

QMessageBox QPushButton, QDialog QPushButton {{
    background-color: #16263B;
    color: #F8FAFC;
    border: 1px solid #2D4C6B;
    border-radius: 6px;
    padding: 8px 20px;
    min-width: 90px;
    font-size: 12px;
    font-weight: 700;
}}

QMessageBox QPushButton:hover, QDialog QPushButton:hover {{
    background-color: #223D61;
    border-color: {COLOR_PRIMARY_CYAN};
    color: {COLOR_PRIMARY_CYAN};
}}

QMessageBox QPushButton:default, QDialog QPushButton:default {{
    background-color: #0369A1;
    border: 1px solid #38BDF8;
    color: #FFFFFF;
}}

QMessageBox QPushButton:default:hover, QDialog QPushButton:default:hover {{
    background-color: #0284C7;
    border: 1px solid {COLOR_PRIMARY_CYAN};
    color: #FFFFFF;
}}
"""


class FlowLayout(QLayout):
    """Layout responsivo que envuelve widgets en múltiples filas según el ancho disponible."""

    def __init__(self, parent=None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 6):
        super().__init__(parent)
        self._items = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)

    def addStretch(self, _stretch: int = 0):
        """Compatibilidad con código que llama addStretch() en barras QHBoxLayout."""
        pass

    def horizontalSpacing(self) -> int:
        return self._h_space

    def verticalSpacing(self) -> int:
        return self._v_space

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        left, top, right, bottom = self.getContentsMargins()
        size += QSize(left + right, top + bottom)
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        left, top, right, bottom = self.getContentsMargins()
        effective = rect.adjusted(left, top, -right, -bottom)
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            wid = item.widget()
            if wid is not None and not wid.isVisible():
                continue
            space_x = self._h_space
            space_y = self._v_space
            next_x = x + item.sizeHint().width() + space_x
            if next_x - space_x > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + space_y
                next_x = x + item.sizeHint().width() + space_x
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = next_x
            line_height = max(line_height, item.sizeHint().height())
        return y + line_height - rect.y() + bottom
