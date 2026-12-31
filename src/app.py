"""Callas Optima para Windows, com interface PySide6."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import sys
import threading
from time import monotonic
import uuid
import webbrowser

from PySide6.QtCore import QByteArray, QEvent, QFileInfo, QRect, QRectF, QSettings, QSize, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFileIconProvider, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QLabel, QLayout, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QSystemTrayIcon, QMenu, QVBoxLayout, QWidget,
)

from cleaner import (
    clean_folders, clear_icon_cache, empty_recycle_bin, format_size, known_temp_folders,
    nvidia_dxcache_folders, windows_temp_folder,
)
from windows_actions import (
    ACTIONS, BY_ROUTE, HOME as ACTION_HOME, MAX_SHUTDOWN_MINUTES, PROFILE_MISMATCH, ElevatedAction,
    LOG_NAMES, admin, applied_action_backups, clean_work_files, desktop_user_matches, dns_provider_status, edge_installed, log_action,
    remaining_shutdown_minutes,
    worker as run_windows_action,
)
from desktop_mode import (
    AUTO_UPDATE_KEY, BACKGROUND_KEY, MINIMIZED_KEY, STARTUP_ARGUMENT, TRAY_ARGUMENT, InstanceServer, autostart_available, autostart_enabled,
    instance_name, notify_running, set_autostart, trim_memory,
)
from extra_installers import (
    CATALOG as EXTRA_APPS, available_upgrades, download_and_open, installed_program,
    official_website, open_program, powershell_env, powershell_path, upgrade_program,
)
from gpu_usage import GpuMonitor
from hardware_temperatures import read_temperatures
from network_dns import DNS_PROVIDERS, DNS_REVERSALS
from remote_page import RemotePage
from task_progress import TaskProgressBar
from ventoy_usb import SECURE_BOOT_GUIDE, list_usb_disks, prepare_ventoy_usb
from virtualbox_templates import ARCH_VM_NAME, VM_NAMES, create_arch_vm, create_test_vms, get_vboxmanage

APP_VERSION = "8.9.53"
RUNNING_MUTEX = r"Global\CallasOptimizerRunning"
AUTO_CHECK_INTERVAL = 4 * 60 * 60 * 1000  # procura versão nova com o app ligado
AUTO_RETRY_INTERVAL = 10 * 60 * 1000  # espera uma tarefa, o celular ou a rede
AUTO_FAST_RETRIES = 6  # depois de 1 h falhando, volta à procura de 4 em 4 horas
AUTO_REPEAT_SECONDS = 24 * 60 * 60  # uma versão que falhou não reinicia o app em círculo
REPO = "Callas157/Callas-Optimizer-Windows"
PROJECT_URL = f"https://github.com/{REPO}"
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CallasTeck"
NATIVE_PROGRAM_ICONS = {"steam", "discord", "epic", "medal", "lghub", "wise", "virtualbox", "curseforge"}

HOME_SHORTCUTS = (
    ("programs", "Programas", "Instale e atualize seus aplicativos."),
    ("clean", "Limpeza Total", "Libere espaço removendo arquivos temporários."),
    ("gamer", "Modo Gamer", "Ajustes de desempenho e energia para jogos."),
    ("repair", "Reparar Windows", "Diagnóstico e recuperação do sistema."),
    ("drivers", "Drivers", "Acesse ferramentas oficiais de atualização."),
    ("remote", "Acesso remoto", "Controle este PC pelo celular Android."),
)

WINDOWS_SHORTCUTS = (
    ("network", "Rede e DNS"),
    ("windows_update", "Windows Update"),
    ("startupapps", "Inicialização"),
    ("privacy", "Privacidade"),
    ("shutdown", "Desligamento"),
    ("edge", "Microsoft Edge"),
    ("classic", "Menu clássico"),
    ("winutil", "WinUtil"),
    ("restore_point", "Ponto de restauração"),
    ("restore", "Restaurar padrões"),
)

APP_SHORTCUTS = (
    ("logs", "Registros"),
)

TOOL_PAGES = {
    "gamer": ("Modo Gamer", "Ajustes para jogos, Xbox, hibernação e plano de energia."),
    "repair": ("Reparar Windows", "Ferramentas oficiais de diagnóstico e recuperação."),
    "edge": ("Microsoft Edge", "Remoção e recuperação do navegador."),
    "windows_update": ("Windows Update", "Gerencie as políticas e os serviços de atualização do Windows."),
    "network": ("Rede e DNS", "Gerencie a rede e o DNS dos adaptadores."),
    "privacy": ("Privacidade", "Controles dos dados de diagnóstico do Windows."),
    "classic": ("Menu clássico", "Alterne o menu de contexto do Windows 11."),
    "shutdown": ("Desligamento", "Agende ou cancele um desligamento automático."),
    "winutil": ("WinUtil", "Ferramenta de manutenção de Chris Titus Tech."),
    "restore_point": ("Ponto de restauração", "A proteção do sistema precisa estar habilitada no Windows."),
    "restore": ("Restaurar padrões", "Recupere as configurações salvas pelo Callas Optimizer."),
}

REVERSIBLE_ACTIONS = {
    "gamer_on": ("gamer_off", "Modo Jogo", "Aplicar"),
    "power_on": ("power_off", "Alto desempenho", "Aplicar"),
    "gamer_services_off": ("gamer_services_on", "SysMain e Pesquisa", "Desativar"),
    "hiber_off": ("hiber_on", "Hibernação", "Desativar"),
    "edge_uninstall": ("edge_restore", "Navegador Microsoft Edge", "Remover"),
    "telemetry_reduce": ("telemetry_restore", "Telemetria opcional", "Reduzir"),
    "classic_on": ("classic_off", "Menu de contexto clássico", "Ativar"),
    "dns_cloudflare": ("dns_cloudflare_auto", "DNS Cloudflare", "Aplicar"),
    "dns_google": ("dns_google_auto", "DNS Google", "Aplicar"),
}
ACTION_CARD_KEYS = {undo: code for code, (undo, _, _) in REVERSIBLE_ACTIONS.items()}

STYLE = """
* { font-family: 'Segoe UI'; font-size: 13px; color: #e8ecff; }
QMainWindow, QWidget#MainRoot { background: #07091e; }
QFrame#Topbar { background: #0a0e24; border-bottom: 1px solid #282449; }
QFrame#Card { background: #111b37; border: 1px solid #403a71; border-radius: 15px; }
QFrame#DashboardPanel { background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #15173b,stop:1 #0c1e3f); border: 1px solid #595197; border-radius: 15px; }
QFrame#Hero { background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #171b3b,stop:.5 #0a1028,stop:.77 #171044,stop:1 #0b2148); border: 1px solid #6255ba; border-radius: 18px; }
QLabel#Header { font-size: 31px; font-weight: 700; color: #f8f7ff; }
QLabel#Title { font-size: 27px; font-weight: 700; color: #f9f8ff; }
QLabel#HeroTitle { font-size: 26px; font-weight: 700; color: #fff; }
QLabel#CardTitle { font-size: 17px; font-weight: 700; color: #f8f8ff; }
QLabel#ProgramTitle { font-size: 15px; font-weight: 700; color: #f8f8ff; }
QLabel#Muted { color: #a8b9d8; }
QLabel#Section { color: #bc91ff; font-weight: 700; font-size: 11px; letter-spacing: 1px; }
QPushButton { background: #22234e; color: #f2f3ff; border: 1px solid #635e9b; border-radius: 11px; padding: 10px 13px; font-weight: 600; }
QPushButton:hover { background: #38347c; border-color: #b87aff; }
QPushButton:disabled { color: #7880a6; background: #1b2241; border-color: #3a3b61; }
QPushButton#Primary { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #a02bdf,stop:.55 #523cec,stop:1 #087bff); border: 1px solid #9e6dff; color: #fff; }
QPushButton#Primary:hover { background: #8753ee; border-color: #52e3ff; }
QPushButton[compact="true"] { padding: 5px 10px; border-radius: 8px; }
QPushButton#ProgramRemoveButton { background: transparent; color: #a8b9d8; border: 1px solid transparent; border-radius: 7px; padding: 0; font-size: 19px; font-weight: 500; }
QPushButton#ProgramRemoveButton:hover { background: #572c49; color: #fff; border-color: #d66b9b; }
QPushButton[updateAvailable="true"] { border-color: #6cc9f4; background: #213c65; }
QPushButton[updateAvailable="true"]:hover { background: #2d517d; }
QPushButton#Primary[compact="true"]:disabled { color: #a8b9d8; background: #1b2241; border-color: #3a3b61; }
QDialog#ShutdownDialog { background: #111b37; }
QSpinBox#ShutdownMinutes { background: #0a1026; border: 1px solid #635e9b; border-radius: 8px; padding: 7px 9px; }
QLabel#ActionWarning { color: #e6c890; }
QPushButton#QuickCard { background: qlineargradient(x1:0,y1:0,x2:.7,y2:1,stop:0 #28134e,stop:.64 #121332,stop:1 #321469); border: 1px solid #a466f1; border-radius: 16px; padding: 0; }
QPushButton#QuickCard[accent="cyan"] { background: qlineargradient(x1:0,y1:0,x2:.7,y2:1,stop:0 #0c2d56,stop:.64 #0e1837,stop:1 #0b3a70); border-color: #4c9bea; }
QPushButton#QuickCard:hover, QPushButton#QuickCard:focus { border: 2px solid #e6aaff; }
QPushButton#QuickCard[accent="cyan"]:hover, QPushButton#QuickCard[accent="cyan"]:focus { border: 2px solid #8deaff; }
QPushButton#ToolShortcut { text-align: left; }
QScrollArea { border: none; background: transparent; }
QWidget#PageContent { background: #07091e; }
QScrollBar:vertical { background: #10142d; width: 9px; }
QScrollBar::handle:vertical { background: #6154a0; border-radius: 4px; min-height: 35px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QCheckBox { spacing: 11px; font-size: 13px; }
QCheckBox::indicator { width: 18px; height: 18px; background: #0a1026; border: 1px solid #8a82c9; border-radius: 5px; }
QCheckBox::indicator:hover { border-color: #52e3ff; }
QCheckBox::indicator:checked { background: #6b35e8; border-color: #b87aff; image: url("@CHECK@"); }
QCheckBox::indicator:disabled { background: #1b2241; border-color: #3a3b61; }
QCheckBox:disabled { color: #7880a6; }
QProgressBar { border: 1px solid #5a4b9e; border-radius: 7px; text-align: center; background: #101631; min-height: 16px; }
QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #d337eb,stop:1 #06c8f5); border-radius: 7px; }
QPlainTextEdit { background: #0a1026; color: #c6d7f8; border: 1px solid #4c4684; border-radius: 8px; padding: 10px; font-family: Consolas; font-size: 12px; }
QMessageBox { background: #13172f; }
"""


def asset_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / "assets" / "icons"


def app_icon() -> QIcon:
    # Na instalacao, usar o mesmo ICO persistente dos atalhos do Windows.
    # Isso evita depender do caminho temporario usado pelo PyInstaller onefile.
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "CallasOptimizer.ico")
    candidates.append(asset_dir() / "callas.ico")
    for ico in candidates:
        if ico.is_file():
            icon = QIcon(str(ico))
            if not icon.isNull():
                return icon
    return svg_icon("callas")


def installed_mode() -> bool:
    return bool(getattr(sys, "frozen", False) and
                (Path(sys.executable).resolve().parent / "installed.marker").is_file())


def runtime_dir() -> Path:
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "runtime"
    return Path(__file__).resolve().parent


def svg_icon(name: str, pixels: int = 64) -> QIcon:
    # A Fênix aprovada e usada no painel e na marca do aplicativo.
    if name == "callas":
        image_file = asset_dir() / "phoenix-approved.png"
        if image_file.is_file():
            original = QPixmap(str(image_file))
            if not original.isNull():
                scaled = original.scaled(pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
                return QIcon(scaled)
    svg = asset_dir() / (name + ".svg")
    renderer = QSvgRenderer(QByteArray(svg.read_bytes()))
    result = QPixmap(pixels, pixels)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    renderer.render(painter)
    painter.end()
    return QIcon(result)


def header_logo() -> QPixmap:
    source = svg_icon("callas", 70).pixmap(60, 60)
    rounded = QPixmap(source.size())
    rounded.setDevicePixelRatio(source.devicePixelRatio())
    rounded.fill(Qt.GlobalColor.transparent)
    bounds = QRectF(0, 0, source.deviceIndependentSize().width(), source.deviceIndependentSize().height())
    with QPainter(rounded) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(source))
        painter.drawRoundedRect(bounds, 11, 11)
    return rounded


def runtime_files() -> None:
    """Prepara a pasta de dados e confere os scripts empacotados."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    clean_work_files()
    for name in ("updater.ps1", "extensions.ps1", "undo_extensions.ps1"):
        if not (runtime_dir() / name).is_file():
            raise FileNotFoundError(f"Recurso da aplicação não encontrado: {name}")


def in_windows11() -> bool:
    if os.name != "nt":
        return False
    try:
        v = sys.getwindowsversion()
        return v.major == 10 and v.build >= 22000
    except AttributeError:
        return False


def confirmar(parent, titulo: str, mensagem: str, padrao_sim: bool = False) -> bool:
    """Caixa de confirmacao PT-BR independente do pacote de traducoes Qt."""
    caixa = QMessageBox(parent)
    caixa.setWindowTitle(titulo)
    caixa.setTextFormat(Qt.TextFormat.PlainText)
    caixa.setText(mensagem)
    caixa.setIcon(QMessageBox.Icon.Question)
    botao_sim = caixa.addButton("Sim", QMessageBox.ButtonRole.YesRole)
    botao_nao = caixa.addButton("Não", QMessageBox.ButtonRole.NoRole)
    caixa.setDefaultButton(botao_sim if padrao_sim else botao_nao)
    caixa.exec()
    return caixa.clickedButton() is botao_sim


class ExtraInstallerThread(QThread):
    progress = Signal(str, int)
    result = Signal(bool, str, str)

    def __init__(self, app_id: str, upgrade: bool):
        super().__init__()
        self.app_id = app_id
        self.upgrade = upgrade

    def run(self):
        try:
            operation = upgrade_program if self.upgrade else download_and_open
            message = operation(self.app_id, self.progress.emit)
            self.result.emit(True, message or "", self.app_id)
        except OSError as exc:
            message = "A instalação foi cancelada." if getattr(exc, "winerror", None) == 1223 else str(exc)
            self.result.emit(False, message, self.app_id)
        except Exception as exc:
            self.result.emit(False, str(exc), self.app_id)


class VirtualBoxTemplateThread(QThread):
    progress = Signal(str)
    percent = Signal(int)
    result = Signal(bool, str)

    def __init__(self, folder: Path, *, arch: bool = False):
        super().__init__()
        self.folder = folder
        self.prepare = create_arch_vm if arch else create_test_vms

    def run(self):
        try:
            message = self.prepare(self.folder, self.progress.emit, report_progress=self.percent.emit)
            self.result.emit(True, message)
        except Exception as exc:
            self.result.emit(False, str(exc))


class VentoyThread(QThread):
    progress = Signal(str, int)
    result = Signal(object, str)

    def __init__(self, parent, *, target=None, update=False, secure_boot=True):
        super().__init__(parent)
        self.target = target
        self.update = update
        self.secure_boot = secure_boot

    def run(self):
        try:
            if self.target is None:
                result = list_usb_disks()
            else:
                result = prepare_ventoy_usb(self.target, update=self.update, secure_boot=self.secure_boot,
                                            report=self.progress.emit)
            self.result.emit(result, "")
        except Exception as exc:
            self.result.emit(None, str(exc))


class BraveExtensionsThread(QThread):
    result = Signal(bool, str)

    def __init__(self, undo: bool):
        super().__init__()
        self.script = "undo_extensions.ps1" if undo else "extensions.ps1"

    def run(self):
        try:
            process = subprocess.run(
                [str(powershell_path()), "-NoLogo", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-File", str(runtime_dir() / self.script)],
                cwd=DATA_DIR, capture_output=True, timeout=45,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=powershell_env(),
            )
            message = "Reinicie o Brave para carregar a alteração." if process.returncode == 0 else (
                "Falha ao configurar extensões. Consulte o log de instalações.")
            self.result.emit(process.returncode == 0, message)
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.result.emit(False, str(exc))


class CleanerThread(QThread):
    progress = Signal(str)
    percent = Signal(int)
    complete = Signal(object)
    failed = Signal(str)

    def __init__(self, roots: list[Path], recycle: bool, icons: bool):
        super().__init__()
        self.roots = roots
        self.recycle = recycle
        self.icons = icons
        self.cancel_flag = threading.Event()

    def run(self):
        try:
            self.complete.emit(self.clean())
        except Exception as exc:
            self.failed.emit(str(exc))

    def clean(self):
        total_steps = len(self.roots) + int(self.recycle) + int(self.icons)
        completed = 0

        def complete_step():
            nonlocal completed
            if not self.cancel_flag.is_set():
                completed += 1
                self.percent.emit(100 * completed // total_steps)

        stats = clean_folders(self.roots, self.cancel_flag, self.progress.emit,
                              root_finished=lambda _: complete_step())
        if self.recycle:
            if self.cancel_flag.is_set():
                stats.recycle_bin = "etapa cancelada"
                stats.cancelled = True
            else:
                try:
                    stats.recycle_bin = empty_recycle_bin()
                    self.progress.emit(f"Lixeira: {stats.recycle_bin}.")
                    complete_step()
                except (OSError, RuntimeError) as exc:
                    stats.recycle_bin = "falhou"
                    stats.recycle_error = str(exc)
                    self.progress.emit(stats.recycle_error)
        if self.icons:
            if self.cancel_flag.is_set():
                stats.icon_cache = "etapa cancelada"
                stats.cancelled = True
            else:
                try:
                    removed, skipped = clear_icon_cache()
                    stats.icon_cache = f"{removed} removido(s), {skipped} preservado(s)"
                    self.progress.emit("O Windows recebeu o pedido para reconstruir os ícones.")
                    complete_step()
                except OSError as exc:
                    stats.icon_cache = "falhou"
                    self.progress.emit(f"Cache de ícones: {exc}")
        stats.cancelled = stats.cancelled or self.cancel_flag.is_set()
        return stats


def menu_icon(route: str, color: str = "#c7cefb") -> QIcon:
    """Ícones vetoriais monocromáticos com traçado consistente."""
    # Ícones com fundo próprio, independentes das fontes de emojis do Windows.
    paths = {
        "home": '<path d="M3 11 12 3l9 8v10h-7v-7h-4v7H3z"/>',
        "gamer": '<path d="M5 12h14l2 7-5-2-2-2h-4l-2 2-5 2z"/><path d="M8 12V9m-2 1h4m7 0h.01"/>',
        "edge": '<circle cx="12" cy="12" r="9"/><path d="M5 16c3-7 12-7 14-2M8 19l4-5"/>',
        "windows_update": '<path d="M20 11a8 8 0 0 0-14-5L4 8m0-5v5h5M4 13a8 8 0 0 0 14 5l2-2m0 5v-5h-5"/>',
        "startupapps": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m10 8 6 4-6 4z"/>',
        "network": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/>',
        "privacy": '<path d="M12 2 4 6v6c0 6 4 9 8 10 4-1 8-4 8-10V6z"/><path d="m9 12 2 2 4-4"/>',
        "repair": '<path d="m4 20 9-9M14 3a5 5 0 0 0 6 6l-6 6-5-5zM3 21l4-1"/>',
        "clean": '<path d="m15 9 5-6-2-1-5 6m-3 2 6 4-3 7-10-6 7-5Zm-3 4-2 3m6-1-2 3"/>',
        "boost": '<path d="M8 14c0-6 6-11 12-11 0 6-5 12-11 12l-1-1Zm0-4H5l-2 4h5m6 2v3l-4 2v-5m-4 1-3 4"/><circle cx="15" cy="8" r="1.5"/>',
        "classic": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M8 9v11"/>',
        "shutdown": '<path d="M12 2v10M6 5a9 9 0 1 0 12 0"/>',
        "winutil": '<path d="M4 4h16v16H4zM4 9h16m-10 0v11"/>',
        "updates": '<path d="M12 3v13m-5-5 5 5 5-5M4 20h16"/>',
        "restore_point": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2M7 6 5 4"/>',
        "restore": '<path d="M4 10h10a6 6 0 1 1-6 9M4 10l4-4M4 10l4 4"/>',
        "programs": '<rect x="3" y="3" width="8" height="8" rx="1"/><rect x="13" y="3" width="8" height="8" rx="1"/><rect x="3" y="13" width="8" height="8" rx="1"/><rect x="13" y="13" width="8" height="8" rx="1"/>',
        "drivers": '<rect x="5" y="5" width="14" height="14" rx="3"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
        "logs": '<path d="M4 6h16M4 12h16M4 18h16"/>',
        "remote": '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
        "about": '<circle cx="12" cy="12" r="9"/><path d="M12 10v7M12 7h.01"/>',
        "settings": '<circle cx="12" cy="12" r="3.2"/><circle cx="12" cy="12" r="7"/>'
                    '<path d="M12 2v3m0 14v3M2 12h3m14 0h3M4.9 4.9 7 7m10 10 2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/>',
    }
    markup = paths.get(route, paths["about"])
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           f'fill="none" stroke="{color}" stroke-width="1.7" '
           'stroke-linecap="round" stroke-linejoin="round">' + markup + '</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)


def label(text: str, kind: str = "Muted", wrap: bool = True) -> QLabel:
    obj = QLabel(text)
    obj.setObjectName(kind)
    obj.setWordWrap(wrap)
    return obj


def compact_status() -> QLabel:
    status = label("")
    status.setTextFormat(Qt.TextFormat.PlainText)
    policy = status.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
    status.setSizePolicy(policy)
    return status


def card_layout(variant: str = "Card", *, compact: bool = False) -> tuple[QFrame, QVBoxLayout]:
    outer = QFrame()
    outer.setObjectName(variant)
    layout = QVBoxLayout(outer)
    margin = 14 if compact else 22
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(7 if compact else 12)
    return outer, layout


def action_button(text: str, function, primary: bool = False, *, compact: bool = False) -> QPushButton:
    button = QPushButton(text)
    if primary:
        button.setObjectName("Primary")
    if compact:
        button.setProperty("compact", True)
        button.setFixedHeight(34)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(function)
    return button


class ShortcutCard(QPushButton):
    def sizeHint(self):
        return self.layout().sizeHint()

    def minimumSizeHint(self):
        return self.layout().minimumSize()

    def heightForWidth(self, width):
        return self.layout().heightForWidth(width)


class CompactCardLayout(QLayout):
    """Measure and arrange each row using the same width, including wrapped labels."""

    MAX_COLUMNS = 3
    PREFERRED_CARD_WIDTH = 395
    GAP = 12

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(self.GAP)

    def addItem(self, item):
        self.items.append(item)
        self.invalidate()

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < self.count() else None

    def takeAt(self, index):
        if self.itemAt(index) is None:
            return None
        item = self.items.pop(index)
        self.invalidate()
        return item

    def hasHeightForWidth(self):
        return True

    def _visible_items(self):
        return [item for item in self.items
                if item.widget() is None or not item.widget().isHidden()]

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self._visible_items():
            size = size.expandedTo(item.minimumSize())
        return size

    def sizeHint(self):
        visible_count = len(self._visible_items())
        width = self.preferred_width(visible_count)
        return QSize(width, self.heightForWidth(width))

    @classmethod
    def preferred_width(cls, count: int) -> int:
        columns = min(cls.MAX_COLUMNS, count)
        return columns * cls.PREFERRED_CARD_WIDTH + max(0, columns - 1) * cls.GAP

    def _rows(self, width: int):
        visible = self._visible_items()
        if not visible:
            return
        gap = self.spacing()
        columns = min(self.MAX_COLUMNS, max(1, (width + gap) // (275 + gap)))
        card_width = max(0, (width - (columns - 1) * gap) // columns)
        for start in range(0, len(visible), columns):
            items = visible[start:start + columns]
            height = max(max(item.minimumSize().height(), item.heightForWidth(card_width)) for item in items)
            yield items, card_width, height

    def heightForWidth(self, width):
        heights = [height for _, _, height in self._rows(width)]
        return sum(heights) + max(0, len(heights) - 1) * self.spacing()

    def reflow(self):
        self.invalidate()
        self.activate()
        if self.parentWidget() is not None:
            self.parentWidget().updateGeometry()
            self.parentWidget().update()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        y = rect.y()
        gap = self.spacing()
        for items, width, height in self._rows(rect.width()):
            for column, item in enumerate(items):
                item.setGeometry(QRect(rect.x() + column * (width + gap), y, width, height))
            y += height + gap


class CompactGrid(QWidget):
    def __init__(self, cards: list[QFrame]):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        layout = CompactCardLayout(self)
        for card in cards:
            layout.addWidget(card)
        self.setMaximumWidth(layout.sizeHint().width())


class NativeActionCard:
    def __init__(self, code: str, run_action):
        task = ACTIONS[code]
        self.reversal = REVERSIBLE_ACTIONS.get(code)
        title = self.reversal[1] if self.reversal else task["name"]
        self.widget, contents = card_layout(compact=True)
        self.title = label(title, "CardTitle")
        contents.addWidget(self.title)
        self.description = label("")
        contents.addWidget(self.description)
        self.warning = label("", "ActionWarning")
        contents.addWidget(self.warning)
        contents.addStretch()
        self.button = action_button("", lambda: run_action(self.code), True, compact=True)
        self.progress = TaskProgressBar(f"Progresso de {title}")
        self.execution = QStackedWidget()
        self.execution.setFixedSize(118, 34)
        self.execution.addWidget(self.button)
        self.execution.addWidget(self.progress)
        self.progress.setFixedHeight(34)
        contents.addWidget(self.execution, alignment=Qt.AlignmentFlag.AlignLeft)
        self.status = compact_status()
        self.status.hide()
        contents.addWidget(self.status)
        self.set_action(code)

    def set_action(self, code: str):
        self.code = code
        task = ACTIONS[code]
        if self.reversal:
            text = self.reversal[2] if code != self.reversal[0] else (
                "Restaurar" if code == "edge_restore" else "Reverter")
        else:
            text = "Executar"
        self.button.setText(text)
        self.button.setAccessibleName(f"{text} — {task['name']}")
        tooltip = task["name"]
        if task["admin"]:
            tooltip += " (requer administrador)"
        self.button.setToolTip(tooltip)
        self.description.setText(task["description"])
        self.warning.setText(task["warning"])
        self.warning.setVisible(bool(task["warning"]))


class MetricRing(QWidget):
    def __init__(self, title: str, accessible_name: str, *, thermal: bool = False):
        super().__init__()
        self.title = title
        self.percent = None
        self.detail = ""
        self.thermal = thermal
        self.temperature = None
        self.setFixedSize(152, 152)
        self.setAccessibleName(accessible_name)
        self._update_description()

    def set_usage(self, percent: int | None, detail: str = ""):
        if (percent, detail) == (self.percent, self.detail):
            return
        self.percent = percent
        self.detail = detail
        self._update_description()

    def set_temperature(self, celsius: float | None):
        if celsius != self.temperature:
            self.temperature = celsius
            self._update_description()

    def _update_description(self):
        description = "Sem leitura de uso" if self.percent is None else f"{self.percent}% em uso"
        if self.detail:
            description += ", " + self.detail.replace("\n", " ")
        if self.thermal:
            temperature = f"{self.temperature:.0f} °C" if self.temperature is not None else "Temperatura indisponível"
            description += ", " + temperature
        self.setAccessibleDescription(description)
        self.setToolTip(f"{self.accessibleName()} — {description}")
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.scale(self.width() / 192, self.height() / 192)
            track = QRectF(8, 8, 176, 176)
            painter.setPen(QPen(QColor("#273154"), 9))
            painter.drawEllipse(track)
            if self.percent is not None and self.percent > 0:
                spectrum = QConicalGradient(96, 96, 90)
                spectrum.setColorAt(0, QColor("#46dcf9"))
                spectrum.setColorAt(.5, QColor("#6a8cff"))
                spectrum.setColorAt(.86, QColor("#df72fb"))
                spectrum.setColorAt(1, QColor("#46dcf9"))
                pen = QPen(QBrush(spectrum), 9)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawArc(track, 90 * 16, -round(self.percent * 57.6))
            painter.setPen(QColor("#f5f4ff"))
            font = painter.font()
            font.setBold(True)
            font.setPixelSize(16)
            painter.setFont(font)
            painter.drawText(QRectF(0, 31, 192, 24), Qt.AlignmentFlag.AlignCenter, self.title)
            font.setPixelSize(38)
            painter.setFont(font)
            value = "—" if self.percent is None else f"{self.percent}%"
            painter.drawText(QRectF(0, 58, 192, 47), Qt.AlignmentFlag.AlignCenter, value)
            font.setBold(False)
            font.setPixelSize(14)
            painter.setFont(font)
            painter.setPen(QColor("#a8b9d8"))
            if self.detail:
                painter.drawText(QRectF(0, 109, 192, 36), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                                 self.detail)
            if self.thermal:
                painter.setPen(QColor("#9fddf3"))
                temperature = f"{self.temperature:.0f} °C" if self.temperature is not None else "— °C"
                y = 144 if "\n" in self.detail else 130 if self.detail else 109
                painter.drawText(QRectF(0, y, 192, 20), Qt.AlignmentFlag.AlignCenter, temperature)


class WindowsMemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_ulonglong) for name in
        ("total", "available", "page_total", "page_available", "virtual_total",
         "virtual_available", "extended_available")
    ]


def phoenix_art() -> QPixmap:
    """Usa o recorte da fênix da arte aprovada, sem os controles desenhados."""
    source = QPixmap(str(asset_dir().parent / "optima-approved-preview.jpg"))
    if source.isNull():
        return svg_icon("callas", 220).pixmap(220, 220)
    result = QPixmap(316, 231)
    result.fill(Qt.GlobalColor.transparent)
    outline = QPainterPath()
    outline.moveTo(5, 7)
    outline.lineTo(127, 0)
    outline.cubicTo(104, 39, 148, 74, 195, 68)
    outline.lineTo(314, 63)
    outline.lineTo(306, 190)
    outline.cubicTo(231, 193, 185, 225, 30, 231)
    outline.lineTo(35, 197)
    outline.cubicTo(100, 181, 64, 164, 12, 133)
    outline.closeSubpath()
    with QPainter(result) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(outline)
        painter.drawPixmap(0, 0, source, 875, 4, 316, 231)
        painter.setClipping(False)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        mask = QLinearGradient(0, 0, 316, 0)
        mask.setColorAt(0, QColor(0, 0, 0, 0))
        mask.setColorAt(.10, QColor(0, 0, 0, 255))
        mask.setColorAt(.88, QColor(0, 0, 0, 255))
        mask.setColorAt(1, QColor(0, 0, 0, 0))
        painter.fillRect(result.rect(), mask)
    return result


def app_style() -> str:
    return STYLE.replace("@CHECK@", (asset_dir() / "check.svg").as_posix())


class MainWindow(QMainWindow):
    dns_status_result = Signal(int, object)
    program_updates_result = Signal(object, bool)
    temperature_result = Signal(object, object)
    gpu_result = Signal(object, object)
    exited = Signal()

    def __init__(self):
        super().__init__()
        self.tray: QSystemTrayIcon | None = None
        self.quitting = False
        self.background_notified = False
        self.pending_update = ""
        self.setWindowTitle(f"Callas Optima {APP_VERSION}  |  Windows Edition")
        self.setWindowIcon(app_icon())
        # Borda e controles nativos (incluindo maximizar); a janela pode ser redimensionada.
        self.setMinimumSize(810, 570)
        self.resize(1450, 850)
        self.settings = QSettings("Callas", "OptimizerWindows")
        self.cleaner: CleanerThread | None = None
        self.native_timer: QTimer | None = None
        self.native_controls: dict[str, NativeActionCard] = {}
        self.dns_status_request = 0
        self.dns_apply_buttons: dict[str, QPushButton] = {}
        self.dns_status_result.connect(self.update_dns_actions)
        self.extra_installer: ExtraInstallerThread | None = None
        self.vm_template_thread: VirtualBoxTemplateThread | None = None
        self.ventoy_thread: VentoyThread | None = None
        self.checking_program_updates = False
        self.program_updates_checked = False
        self.program_updates_result.connect(self.program_updates_done)
        self.extensions_job: BraveExtensionsThread | None = None
        self.installing_program: str | None = None
        self.program_controls = {}
        self.program_support_links = {}
        self.program_icons: dict[str, QLabel] = {}
        self.program_cards: dict[str, QFrame] = {}
        self.program_remove_buttons: dict[str, QPushButton] = {}
        # Uma lista vazia salva volta como None.
        hidden = self.settings.value("programs/hidden_cards", []) or []
        if isinstance(hidden, str):
            hidden = [hidden]
        self.hidden_programs = {str(item) for item in hidden if str(item)}
        self.program_icon_sources: dict[str, Path | None] = {}
        self.program_icon_provider = QFileIconProvider()
        self.upgradeable_programs: set[str] = set()
        self.updater_process: subprocess.Popen | None = None
        self.update_timer: QTimer | None = None
        self.update_mode = ""
        self.update_ready = False
        self.update_status = DATA_DIR / ("updater-" + uuid.uuid4().hex + ".status")
        self.update_elapsed = 0
        self.pages: dict[str, QScrollArea] = {}
        self.page_titles: dict[str, str] = {}
        self.navigation_history: list[str] = []
        self.navigation_index = -1
        self.shutdown_countdown = QTimer(self)
        self.shutdown_countdown.setInterval(1000)
        self.shutdown_countdown.timeout.connect(self.refresh_shutdown_timer)

        self._main_area()
        self.goto("home")
        QApplication.instance().installEventFilter(self)

        try:
            runtime_files()
        except Exception as e:
            QMessageBox.warning(self, "Recursos indisponíveis", str(e))
            self.status_message("Alguns recursos não puderam ser preparados.")

        self.auto_check_timer = QTimer(self)
        self.auto_check_timer.setInterval(AUTO_CHECK_INTERVAL)
        self.auto_check_timer.timeout.connect(lambda: self.check_update(False))
        self.auto_retry_timer = QTimer(self)
        self.auto_retry_timer.setSingleShot(True)
        self.auto_retry_timer.setInterval(AUTO_RETRY_INTERVAL)
        self.auto_retry_timer.timeout.connect(lambda: self.check_update(False))
        self.auto_failures = 0
        self.update_manual = self.update_automatic = False
        if self.automatic_updates():
            self.auto_check_timer.start()
        if os.environ.get("CALLAS_SMOKE") != "1" and (
                self.automatic_updates() or self.settings.value("auto_update", True, type=bool)):
            # Ao iniciar com o Windows, espera o sistema terminar de subir.
            QTimer.singleShot(60000 if STARTUP_ARGUMENT in sys.argv else 1800, lambda: self.check_update(False))
        if os.environ.get("CALLAS_SMOKE") != "1" and "--self-test" not in sys.argv:
            QTimer.singleShot(1200, self.remote_page.autostart)

    def _main_area(self):
        central = QWidget()
        central.setObjectName("MainRoot")
        self.setCentralWidget(central)
        col = QVBoxLayout(central)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("Topbar")
        bh = QHBoxLayout(bar)
        bh.setContentsMargins(25, 15, 24, 15)
        logo = QLabel()
        logo.setPixmap(header_logo())
        bh.addWidget(logo)
        bh.addSpacing(6)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(label('Callas <span style="color:#7ca7ff">Optima</span>', "Header"))
        titles.addWidget(label("Desempenho e renovação"))
        bh.addLayout(titles, 1)
        self.home_button = action_button("Início", lambda: self.goto("home"), compact=True)
        self.home_button.setIcon(menu_icon("home"))
        bh.addWidget(self.home_button)
        self.top_check = action_button("Verificar atualização", lambda: self.check_update(True), compact=True)
        bh.addWidget(self.top_check)
        self.settings_button = action_button("", lambda: self.goto("settings"), compact=True)
        self.settings_button.setIcon(menu_icon("settings", "#ffffff"))
        self.settings_button.setIconSize(QSize(20, 20))
        self.settings_button.setToolTip("Configurações")
        self.settings_button.setAccessibleName("Configurações")
        bh.addWidget(self.settings_button)
        col.addWidget(bar)

        self.stack = QStackedWidget()
        col.addWidget(self.stack, 1)
        self._build_pages()

        foot = QFrame()
        foot.setObjectName("Topbar")
        fh = QHBoxLayout(foot)
        fh.setContentsMargins(20, 9, 20, 9)
        fh.setSpacing(14)
        self.status_label = label("Pronto")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        fh.addWidget(self.status_label, 1)
        fh.addWidget(label("Windows 11 x64", "Section", wrap=False))
        self.version_label = label("v" + APP_VERSION, "Section", wrap=False)
        fh.addWidget(self.version_label)
        col.addWidget(foot)

    def _page(self, route: str, title: str, description: str = "", *,
              content_width: int | None = None) -> QVBoxLayout:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("PageContent")
        layout = QVBoxLayout(content)
        margin = 22
        layout.setContentsMargins(margin, 18, margin, margin)
        layout.setSpacing(15)
        if content_width is not None:
            content.setMaximumWidth(content_width + 2 * margin)
            scroll.viewport().setObjectName("PageContent")
            scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        if route != "home":
            layout.addWidget(label(title, "Title"))
        if description:
            layout.addWidget(label(description))
        scroll.setWidget(content)
        self.pages[route] = scroll
        self.page_titles[route] = title
        self.stack.addWidget(scroll)
        return layout

    def _build_pages(self):
        self._home_page()
        self._clean_page()
        self._program_page()
        self._drivers_page()
        self._remote_page()
        self._update_page()
        self._logs_page()
        self._settings_page()
        for route, (title, description) in TOOL_PAGES.items():
            self._tool_page(route, title, description)
        self.refresh_native_actions()

    def _home_page(self):
        col = self._page("home", "Início", content_width=1550)
        self.hero_heading = QHBoxLayout()
        self.hero_heading.addWidget(label("Visão geral do sistema", "HeroTitle"), 1)
        col.addLayout(self.hero_heading)
        hero, hero_box = card_layout("Hero")
        hero_box.setContentsMargins(22, 16, 22, 16)
        self.hero_row = QHBoxLayout()
        self.hero_row.setSpacing(16)
        self.memory_ring = MetricRing("RAM", "Uso de memória RAM")
        self.cpu_ring = MetricRing("CPU", "Uso da CPU", thermal=True)
        self.gpu_ring = MetricRing("GPU", "Uso da GPU", thermal=True)
        self.storage_ring = MetricRing("Disco", "Armazenamento do sistema", thermal=True)
        self.metric_rings = (self.memory_ring, self.cpu_ring, self.gpu_ring, self.storage_ring)
        self.metric_row = QHBoxLayout()
        for index, ring in enumerate(self.metric_rings):
            if index:
                self.metric_row.addStretch(3)
            else:
                self.metric_row.addStretch(1)
            self.metric_row.addWidget(ring, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.metric_row.addStretch(1)
        self.hero_row.addLayout(self.metric_row, 1)

        self.hero_art = phoenix_art()
        self.hero_phoenix = QLabel()
        self.hero_phoenix.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_phoenix.setAccessibleName("Fênix Callas Optima")
        hero_box.addLayout(self.hero_row)
        col.addWidget(hero)

        col.addWidget(label("Atalhos principais", "CardTitle"))
        self.home_quick_grid = QGridLayout()
        self.home_quick_grid.setSpacing(12)
        self.home_tiles = []
        for index, (route, title, description) in enumerate(HOME_SHORTCUTS):
            tile = ShortcutCard()
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tile.clicked.connect(lambda _=False, key=route: self.goto(key))
            tile_box = QVBoxLayout(tile)
            tile_box.setContentsMargins(14, 15, 14, 15)
            tile_box.setSpacing(8)
            tile.setObjectName("QuickCard")
            tile.setAccessibleName(title)
            tile.setAccessibleDescription(description)
            policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            policy.setHeightForWidth(True)
            tile.setSizePolicy(policy)
            cyan = index % 2 == 1
            tile.setProperty("accent", "cyan" if cyan else "violet")
            icon = QLabel()
            icon_route = "boost" if route == "gamer" else route
            icon.setPixmap(menu_icon(icon_route, "#37deff" if cyan else "#e6aaff").pixmap(32, 32))
            for item in (icon, label(title + "  ›", "CardTitle", wrap=False), label(description)):
                item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                tile_box.addWidget(item)
            tile_box.addStretch()
            self.home_tiles.append(tile)
        col.addLayout(self.home_quick_grid)

        tools, tools_box = card_layout("DashboardPanel", compact=True)
        tools_box.addWidget(label("Ferramentas do Windows", "CardTitle"))
        self.home_tools_grid = QGridLayout()
        self.home_tools_grid.setSpacing(8)
        self.home_tools = tools
        self.home_tool_buttons = []
        for route, title in WINDOWS_SHORTCUTS:
            action = self.open_windows_settings if route == "startupapps" else self.goto
            button = action_button(title, lambda _=False, run=action, key=route: run(key), compact=True)
            button.setObjectName("ToolShortcut")
            button.setIcon(menu_icon(route))
            self.home_tool_buttons.append(button)
        tools_box.addLayout(self.home_tools_grid)
        col.addWidget(tools)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer_buttons = []
        for route, title in APP_SHORTCUTS:
            button = action_button(title, lambda _=False, key=route: self.goto(key), compact=True)
            button.setIcon(menu_icon(route))
            footer.addWidget(button)
            footer_buttons.append(button)
        footer.addStretch()
        col.addLayout(footer)
        col.addStretch()

        self._cpu_snapshot = None
        self.gpu_monitor = GpuMonitor()
        self.gpu_pending = False
        self.gpu_adapter = None
        self.gpu_result.connect(self.update_gpu_metrics)
        self.temperature_pending = False
        self.next_temperature_refresh = 0.0
        self.temperature_adapter = None
        self.temperature_result.connect(self.update_temperatures)
        self.home_timer = QTimer(self)
        self.home_timer.setInterval(2500)
        self.home_timer.timeout.connect(self.refresh_system_metrics)
        self._refresh_home_layout()
        tab_order = [self.pages["home"], *self.home_tiles, *self.home_tool_buttons, *footer_buttons]
        for previous, current in zip(tab_order, tab_order[1:]):
            self.setTabOrder(previous, current)

    def _remote_page(self):
        col = self._page("remote", "Conexão remota com Android",
                         "Veja e controle este computador pelo celular, de qualquer rede.", content_width=1200)

        def desktop(ffmpeg):
            if os.name != "nt":
                return None
            from remote_windows import WindowsDesktop
            return WindowsDesktop(ffmpeg)

        self.remote_page = RemotePage(desktop)
        col.addWidget(self.remote_page)
        col.addStretch(1)

    def refresh_system_metrics(self):
        if self.isMinimized():
            return  # Ninguém vê o painel; evita consultas em segundo plano.
        if os.name == "nt":
            self._refresh_windows_metrics()
        self._refresh_gpu_metrics()
        if os.name == "nt":
            self._refresh_temperatures()
        drive = Path(os.environ.get("SystemDrive", "C:") + "\\") if os.name == "nt" else Path.home()
        try:
            usage = shutil.disk_usage(drive)
            occupied = (usage.total - usage.free) * 100 // usage.total
        except (OSError, ZeroDivisionError):
            self.storage_ring.set_usage(None, "Indisponível")
        else:
            free_gib = usage.free / 1024 ** 3
            total_gib = usage.total / 1024 ** 3
            self.storage_ring.set_usage(occupied, f"{free_gib:.1f} GB livres\nde {total_gib:.1f} GB")

    def _refresh_gpu_metrics(self):
        if self.gpu_pending:
            return
        self.gpu_pending = True
        monitor = self.gpu_monitor

        def check():
            try:
                percent = monitor.sample()
                adapter = monitor.adapter
            except Exception:
                percent, adapter = None, None
            try:
                self.gpu_result.emit(percent, adapter)
            except RuntimeError:
                monitor.close()

        threading.Thread(target=check, daemon=True).start()

    @Slot(object, object)
    def update_gpu_metrics(self, percent, adapter):
        self.gpu_pending = False
        self.gpu_adapter = adapter
        if adapter != self.temperature_adapter:
            self.gpu_ring.set_temperature(None)
        self.gpu_ring.set_usage(percent, "Sem dados" if percent is None else "")
        if os.name == "nt" and self.home_timer.isActive():
            self._refresh_temperatures()

    def _refresh_temperatures(self):
        now = monotonic()
        adapter = self.gpu_adapter
        if self.temperature_pending or now < self.next_temperature_refresh:
            return
        self.temperature_pending = True
        first_sample = self.next_temperature_refresh == 0
        self.next_temperature_refresh = now + (5 if first_sample and adapter is None else 10)

        def check():
            try:
                temperatures = read_temperatures(adapter)
            except Exception:
                temperatures = (None, None, None)
            try:
                self.temperature_result.emit(adapter, temperatures)
            except RuntimeError:
                pass  # A janela pode ter sido fechada durante a consulta.

        threading.Thread(target=check, daemon=True).start()

    @Slot(object, object)
    def update_temperatures(self, adapter, temperatures):
        self.temperature_pending = False
        self.temperature_adapter = adapter
        cpu, gpu, disk = temperatures
        self.cpu_ring.set_temperature(cpu)
        self.gpu_ring.set_temperature(gpu if adapter == self.gpu_adapter else None)
        self.storage_ring.set_temperature(disk)

    def _prime_cpu_metrics(self):
        if os.name == "nt" and self.home_timer.isActive():
            self._refresh_windows_metrics()

    def _refresh_windows_metrics(self):
        kernel = ctypes.windll.kernel32
        memory = WindowsMemoryStatus()
        memory.length = ctypes.sizeof(memory)
        if kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
            total = memory.total / 1024 ** 3
            used = (memory.total - memory.available) / 1024 ** 3
            self.memory_ring.set_usage(memory.load, f"{used:.1f} / {total:.1f} GB")
        idle, system, user = (ctypes.c_ulonglong() for _ in range(3))
        if kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
            current = idle.value, system.value + user.value
            if self._cpu_snapshot:
                idle_delta = current[0] - self._cpu_snapshot[0]
                total_delta = current[1] - self._cpu_snapshot[1]
                if total_delta > 0:
                    usage = max(0, min(100, round(100 * (1 - idle_delta / total_delta))))
                    self.cpu_ring.set_usage(usage)
            self._cpu_snapshot = current

    def _refresh_home_layout(self):
        if not hasattr(self, "home_tools_grid"):
            return
        width = self.width()
        page = self.pages["home"]
        page_content = page.widget()
        page_margins = page_content.layout().contentsMargins()
        tool_margins = self.home_tools.layout().contentsMargins()
        content_width = min(width - page.verticalScrollBar().sizeHint().width(), page_content.maximumWidth())
        content_width -= page_margins.left() + page_margins.right()
        tool_width = content_width - tool_margins.left() - tool_margins.right() - 2 * self.home_tools.frameWidth()
        quick_columns = self._shortcut_columns(self.home_quick_grid, self.home_tiles, content_width)
        tool_columns = self._shortcut_columns(self.home_tools_grid, self.home_tool_buttons, tool_width)
        compact = content_width < 1115
        art_width = 80 if compact else min(235, content_width // 5)
        if getattr(self, "_hero_art_width", None) != art_width:
            self._hero_art_width = art_width
            self.hero_phoenix.setPixmap(self.hero_art.scaled(
                art_width, 210, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            ))
        gap = 12 if compact else 32
        art_space = 0 if compact else self.hero_phoenix.pixmap().width() + self.hero_row.spacing()
        ring_space = content_width - 46 - art_space
        ring_size = min(152, (ring_space - 3 * gap) // len(self.metric_rings))
        layout = self.hero_heading if compact else self.hero_row
        if layout.indexOf(self.hero_phoenix) < 0:
            self.hero_heading.removeWidget(self.hero_phoenix)
            self.hero_row.removeWidget(self.hero_phoenix)
            layout.addWidget(self.hero_phoenix, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.metric_row.setSpacing(gap)
        for ring in self.metric_rings:
            ring.setFixedSize(ring_size, ring_size)
        profile = (quick_columns, tool_columns)
        if getattr(self, "_home_profile", None) == profile:
            return
        self._home_profile = profile
        for grid, widgets, columns in (
            (self.home_quick_grid, self.home_tiles, quick_columns),
            (self.home_tools_grid, self.home_tool_buttons, tool_columns),
        ):
            while grid.count():
                grid.takeAt(0)
            # Dois espaços por cartão permitem centralizar uma última linha incompleta.
            for column in range(10):
                grid.setColumnStretch(column, int(column < 2 * columns))
            for index, widget in enumerate(widgets):
                row, column = divmod(index, columns)
                cards_in_row = min(columns, len(widgets) - row * columns)
                grid.addWidget(widget, row, 2 * column + columns - cards_in_row, 1, 2)

    @staticmethod
    def _shortcut_columns(grid: QGridLayout, buttons: list[QPushButton], width: int) -> int:
        gap = grid.spacing()
        button_width = max(button.minimumSizeHint().width() for button in buttons)
        columns = min(len(buttons) if len(buttons) == 6 else 5, max(1, (width + gap) // (button_width + gap)))
        # Seis atalhos ficam em uma linha, em 3 + 3 ou em pares, sem um cartão sozinho.
        return 3 if len(buttons) == 6 and columns in (4, 5) else columns

    def open_windows_settings(self, page: str):
        """Abre somente páginas aprovadas do Windows; não altera configurações."""
        if page not in ("startupapps", "gaming-gamemode", "windowsupdate-optionalupdates"):
            return
        if os.name != "nt":
            QMessageBox.information(self, "Windows", "Disponível apenas no Windows 11.")
            return
        try:
            os.startfile("ms-settings:" + page)
            self.status_message("Configurações do Windows abertas: " + page)
        except OSError as exc:
            QMessageBox.warning(self, "Configurações", str(exc))

    def _drivers_page(self):
        col = self._page("drivers", "Drivers", "Acesso às ferramentas oficiais de atualização de drivers.")
        nvidia, body = card_layout(compact=True)
        body.addWidget(label("NVIDIA App", "CardTitle"))
        body.addWidget(label("Confira os drivers disponíveis e escolha quando instalá-los."))
        body.addStretch()
        body.addWidget(action_button("Ver em Programas", self._show_nvidia_card, True, compact=True),
                       alignment=Qt.AlignmentFlag.AlignLeft)
        windows, body = card_layout(compact=True)
        body.addWidget(label("Drivers pelo Windows", "CardTitle"))
        body.addWidget(label("Veja os drivers opcionais nas Configurações do Windows."))
        body.addStretch()
        body.addWidget(action_button("Abrir atualizações opcionais",
                                     lambda: self.open_windows_settings("windowsupdate-optionalupdates"),
                                     compact=True), alignment=Qt.AlignmentFlag.AlignLeft)
        col.addWidget(CompactGrid([nvidia, windows]))
        col.addStretch(1)

    def _show_nvidia_card(self):
        self.goto("programs")
        self.pages["programs"].ensureWidgetVisible(self.nvidia_card)

    def _tool_page(self, route, title, description):
        col = self._page(route, title, description)
        cards = []
        for action in BY_ROUTE[route]:
            code = action["id"]
            if code in ACTION_CARD_KEYS or code == "dns_auto":
                continue
            callback = self.configure_shutdown if code == "shutdown_custom" else self.native_action
            card = NativeActionCard(code, callback)
            self.native_controls[code] = card
            if code in DNS_PROVIDERS:
                button = action_button("Aplicar nas ativas",
                                       lambda _=False, selected=code: self.native_action(selected), compact=True)
                button.hide()
                card.widget.layout().addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
                self.dns_apply_buttons[code] = button
            cards.append(card.widget)
        col.addWidget(CompactGrid(cards))
        col.addWidget(action_button("Ver registros", lambda: self.goto("logs"), compact=True),
                      alignment=Qt.AlignmentFlag.AlignLeft)
        col.addStretch(1)

    def refresh_shutdown_timer(self):
        card = self.native_controls["shutdown_custom"]
        minutes = remaining_shutdown_minutes()
        if minutes is None:
            card.title.setText(ACTIONS["shutdown_custom"]["name"])
            card.description.setText(ACTIONS["shutdown_custom"]["description"])
            card.button.setText("Configurar")
        else:
            unit = "minuto" if minutes == 1 else "minutos"
            card.title.setText(f"Desligando em {minutes} {unit}")
            card.description.setText("O Windows mantém o agendamento mesmo com o Callas fechado.")
            card.button.setText("Reagendar")
        card.button.setAccessibleName(f"{card.button.text()} — {card.title.text()}")

    def configure_shutdown(self, code: str):
        if self.native_timer is not None or self.update_mode == "install":
            return
        dialog = QDialog(self)
        dialog.setObjectName("ShutdownDialog")
        dialog.setWindowTitle("Desligamento personalizado")
        dialog.setFixedWidth(360)
        panel = QVBoxLayout(dialog)
        panel.setContentsMargins(18, 16, 18, 16)
        panel.setSpacing(10)
        prompt = label("Desligar em quantos minutos?", "CardTitle")
        panel.addWidget(prompt)

        minutes = QSpinBox()
        minutes.setObjectName("ShutdownMinutes")
        minutes.setRange(1, MAX_SHUTDOWN_MINUTES)
        minutes.setSuffix(" min")
        minutes.setValue(remaining_shutdown_minutes() or 30)
        prompt.setBuddy(minutes)
        minutes.setAccessibleName("Tempo até o desligamento, em minutos")
        panel.addWidget(minutes)
        presets = QHBoxLayout()
        for value in (15, 30, 60):
            preset = action_button(f"{value} min", lambda _=False, n=value: minutes.setValue(n), compact=True)
            preset.setAutoDefault(False)
            presets.addWidget(preset)
        panel.addLayout(presets)
        panel.addWidget(label("Salve seus arquivos antes do desligamento. O novo tempo substitui o agendamento atual.",
                              "ActionWarning"))
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = action_button("Voltar", dialog.reject, compact=True)
        submit = action_button("Agendar", dialog.accept, True, compact=True)
        cancel.setAutoDefault(False)
        submit.setDefault(True)
        buttons.addWidget(cancel)
        buttons.addWidget(submit)
        panel.addLayout(buttons)

        dialog.adjustSize()
        dialog.move(self.frameGeometry().center() - dialog.rect().center())
        minutes.setFocus()
        minutes.selectAll()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.native_action(code, shutdown_minutes=minutes.value())
        dialog.deleteLater()

    def refresh_native_actions(self):
        edge = "edge_uninstall"
        self.native_controls[edge].set_action(edge if edge_installed() else "edge_restore")
        try:
            applied = applied_action_backups()
        except RuntimeError:
            return  # Preserve the current buttons if the backup cannot be read.
        for code, (undo, _, _) in REVERSIBLE_ACTIONS.items():
            if code != edge and code not in DNS_PROVIDERS:
                self.native_controls[code].set_action(undo if code in applied else code)

    def refresh_dns_actions(self):
        if os.name != "nt" or self.native_timer is not None:
            return
        self.dns_status_request += 1
        request = self.dns_status_request
        for code in DNS_PROVIDERS:
            self.native_controls[code].button.setEnabled(False)
            self.dns_apply_buttons[code].setEnabled(False)

        def check():
            try:
                active = dns_provider_status()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                active = None
            try:
                self.dns_status_result.emit(request, active)
            except RuntimeError:
                pass  # The window may have been closed during the query.

        threading.Thread(target=check, daemon=True).start()

    @Slot(int, object)
    def update_dns_actions(self, request: int, active):
        if request != self.dns_status_request:
            return
        if active is None and self.stack.currentWidget() is self.pages["network"]:
            self.status_message("Não foi possível consultar o DNS. Reabra a aba Rede e DNS para tentar novamente.")
        available = active is not None and self.native_timer is None
        for code in DNS_PROVIDERS:
            card = self.native_controls[code]
            if active is not None:
                card.set_action(card.reversal[0] if code in active else code)
            card.button.setEnabled(available)
            apply_button = self.dns_apply_buttons[code]
            apply_button.setVisible(available and active.get(code, False))
            apply_button.setEnabled(available)

    def _clean_page(self):
        col = self._page("clean", "Limpeza Total", "Limpeza nativa com progresso, cancelamento e registro de arquivos ignorados.")
        settings, content = card_layout()
        content.addWidget(label("ESCOLHA O QUE LIMPAR", "Section"))
        self.clean_user = QCheckBox("Arquivos temporários do usuário")
        self.clean_user.setChecked(True)
        self.clean_windows = QCheckBox("Pasta temporária do Windows (pode exigir administrador)")
        self.clean_recycle = QCheckBox("Esvaziar a Lixeira do Windows")
        self.clean_icons = QCheckBox("Limpar e reconstruir o cache de ícones do Windows")
        self.clean_nvidia = QCheckBox("Cache de shaders NVIDIA (DXCache)")
        self.clean_nvidia.setToolTip("Os jogos podem recompilar shaders na próxima abertura.")
        for chk in (self.clean_user, self.clean_windows, self.clean_recycle, self.clean_icons, self.clean_nvidia):
            content.addWidget(chk)
        content.addWidget(label("Não apaga Prefetch, documentos, senhas, favoritos, logs de sistema ou a pasta do Callas Optimizer."))
        buttons = QHBoxLayout()
        self.clean_start = action_button("INICIAR LIMPEZA", self.start_clean, True)
        self.clean_stop = action_button("CANCELAR", self.cancel_clean)
        self.clean_stop.setEnabled(False)
        buttons.addWidget(self.clean_start)
        buttons.addWidget(self.clean_stop)
        buttons.addStretch()
        content.addLayout(buttons)
        col.addWidget(settings)
        progress, panel = card_layout()
        panel.addWidget(label("PROGRESSO E RESULTADO", "Section"))
        self.clean_progress = TaskProgressBar("Progresso da limpeza")
        panel.addWidget(self.clean_progress)
        self.clean_output = QPlainTextEdit()
        self.clean_output.setReadOnly(True)
        self.clean_output.setMinimumHeight(145)
        self.clean_output.setPlainText("Selecione o escopo e clique em INICIAR LIMPEZA.")
        panel.addWidget(self.clean_output)
        col.addWidget(progress)
        col.addStretch()

    def set_program_icon(self, app_id: str, executable: Path | None = None):
        if app_id in self.program_icon_sources and self.program_icon_sources[app_id] == executable:
            return
        size = QSize(42, 42)
        scale = self.devicePixelRatioF()
        pixmap = QPixmap()
        if executable and QApplication.platformName() == "windows":
            pixmap = self.program_icon_provider.icon(QFileInfo(str(executable))).pixmap(size, scale)
        if pixmap.isNull():
            bundled = asset_dir() / f"{app_id}.png"
            icon = QIcon(str(bundled)) if bundled.is_file() else svg_icon(app_id, 100)
            pixmap = icon.pixmap(size, scale)
        self.program_icons[app_id].setPixmap(pixmap)
        self.program_icon_sources[app_id] = executable

    def _program_heading(self, name: str, icon: str, description: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        img = QLabel()
        img.setFixedSize(44, 44)
        img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.program_icons[icon] = img
        self.set_program_icon(icon)
        row.addWidget(img, alignment=Qt.AlignmentFlag.AlignTop)
        details = QVBoxLayout()
        details.setSpacing(3)
        details.addWidget(label(name, "ProgramTitle"))
        details.addWidget(label(description))
        details.addStretch()
        row.addLayout(details, 1)
        remove = QPushButton("×")
        remove.setObjectName("ProgramRemoveButton")
        remove.setFixedSize(25, 25)
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.setToolTip(f"Ocultar {name} desta Central")
        remove.setAccessibleName(f"Ocultar {name}")
        remove.clicked.connect(lambda checked=False, key=icon: self.hide_program_card(key))
        self.program_remove_buttons[icon] = remove
        row.addWidget(remove, alignment=Qt.AlignmentFlag.AlignTop)
        return row

    def _program_card(self, name: str, icon: str, description: str, action_title: str, action):
        outer, content = card_layout(compact=True)
        content.setContentsMargins(13, 10, 13, 10)
        content.addLayout(self._program_heading(name, icon, description))

        actions = QHBoxLayout()
        primary = action_button(action_title, action, True, compact=True)
        upgrade = action_button("Atualizar", lambda: self.install_extra(icon, upgrade=True), compact=True)
        for button in (primary, upgrade):
            button.setFixedSize(84, 32)
            actions.addWidget(button)
        actions.addStretch()
        content.addLayout(actions)

        progress = TaskProgressBar(f"Progresso de {name}")
        progress.setFixedHeight(32)
        progress.hide()
        content.addWidget(progress)
        status = compact_status()
        status.hide()
        content.addWidget(status)
        support = action_button("Abrir site oficial", lambda: webbrowser.open(official_website(icon)),
                                compact=True)
        support.hide()
        content.addWidget(support, alignment=Qt.AlignmentFlag.AlignLeft)
        self.program_support_links[icon] = support
        self.program_controls[icon] = primary, upgrade, progress, status
        self.program_cards[icon] = outer
        if icon in self.hidden_programs:
            outer.hide()
        return outer

    def _program_page(self):
        col = self._page(
            "programs", "Central de aplicativos", "Instale, abra e atualize seus aplicativos.",
            content_width=CompactCardLayout.preferred_width(CompactCardLayout.MAX_COLUMNS),
        )
        program_actions = QHBoxLayout()
        self.program_update_button = action_button("Verificar atualizações dos apps", self.check_program_updates,
                                                   compact=True)
        self.restore_programs_button = action_button(
            "Restaurar aplicativos ocultos", self.restore_hidden_program_cards, compact=True)
        program_actions.addWidget(self.program_update_button)
        program_actions.addWidget(self.restore_programs_button)
        program_actions.addStretch()
        col.addLayout(program_actions)
        self.program_updates_progress = TaskProgressBar("Progresso da verificação pelo WinGet")
        self.program_updates_progress.hide()
        col.addWidget(self.program_updates_progress)
        self.program_updates_status = label("")
        self.program_updates_status.hide()
        col.addWidget(self.program_updates_status)
        self.brave_card = self._program_card(
            "Brave Browser", "brave", "Navegador com configuração opcional de SteamDB e Bonjourr", "Instalar",
            lambda: self.install_extra("brave"))
        self.nvidia_card = self._program_card(
            "NVIDIA App", "nvidia", "Gerencie drivers e configurações da GPU", "Instalar",
            lambda: self.install_extra("nvidia"))
        self.medal_card = self._program_card(
            "Medal", "medal", "Gravação de clipes e melhores momentos", "Instalar",
            lambda: self.install_extra("medal"))
        self.lghub_card = self._program_card(
            "Logitech G HUB", "lghub", "Configuração de periféricos Logitech G", "Instalar",
            lambda: self.install_extra("lghub"))
        self.spotify_card = self._program_card(
            "Spotify", "spotify", "Aplicativo de música para Windows", "Instalar",
            lambda: self.install_extra("spotify"))
        self.discord_card = self._program_card(
            "Discord", "discord", "Conversas, comunidades e voz", "Instalar",
            lambda: self.install_extra("discord"))
        self.steam_card = self._program_card(
            "Steam", "steam", "Biblioteca de jogos para PC", "Instalar",
            lambda: self.install_extra("steam"))
        self.epic_card = self._program_card(
            "Epic Games Launcher", "epic", "Loja e biblioteca Epic Games", "Instalar",
            lambda: self.install_extra("epic"))
        self.wise_card = self._program_card(
            "Wise Program Uninstaller", "wise", "Desinstalação de aplicativos", "Instalar",
            lambda: self.install_extra("wise"))
        self.virtualbox_card = self._program_card(
            "Oracle VirtualBox", "virtualbox", "Crie e execute máquinas virtuais no Windows", "Instalar",
            lambda: self.install_extra("virtualbox"))
        self.wemod_card = self._program_card(
            "WeMod", "wemod", "Mods, mapas e trainers para jogos de PC", "Instalar",
            lambda: self.install_extra("wemod"))
        self.eartrumpet_card = self._program_card(
            "EarTrumpet", "eartrumpet", "Mixer de volume por aplicativo", "Instalar",
            lambda: self.install_extra("eartrumpet"))
        self.windhawk_card = self._program_card(
            "Windhawk", "windhawk", "Personalização do Windows por mods opcionais", "Instalar",
            lambda: self.install_extra("windhawk"))
        self.spicetify_card = self._program_card(
            "Spicetify", "spicetify", "Instale ou reaplique a personalização do Spotify", "Instalar",
            lambda: self.install_extra("spicetify"))
        self.curseforge_card = self._program_card(
            "CurseForge Standalone", "curseforge", "Gerencie mods e modpacks sem instalar o Overwolf", "Instalar",
            lambda: self.install_extra("curseforge"))
        self.all_program_cards = [
            self.brave_card, self.nvidia_card, self.discord_card, self.steam_card,
            self.epic_card, self.wise_card, self.virtualbox_card, self.medal_card,
            self.lghub_card, self.spotify_card,
            self.eartrumpet_card, self.windhawk_card, self.spicetify_card, self.curseforge_card, self.wemod_card,
        ]
        self.program_grid = CompactGrid(self.all_program_cards)
        col.addWidget(self.program_grid)
        self._sync_restore_program_button()
        lab_card, lab = card_layout(compact=True)
        lab.addWidget(label("Laboratório VirtualBox", "CardTitle"))
        lab.addWidget(label(
            "Prepare duas VMs, uma para Windows 11 Pro e outra para IoT Enterprise LTSC. "
            "Você escolhe a pasta e adiciona as ISOs depois."
        ))
        lab.addStretch()
        self.vm_template_button = action_button(
            "PREPARAR / AJUSTAR 2 VMS", self.prepare_virtualbox_templates, True, compact=True)
        lab.addWidget(self.vm_template_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.arch_vm_button = action_button(
            "Criar VM do Arch Linux", lambda: self.prepare_virtualbox_templates(arch=True), compact=True)
        lab.addWidget(self.arch_vm_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.vm_template_progress = TaskProgressBar("Progresso da preparação das VMs")
        self.vm_template_progress.hide()
        lab.addWidget(self.vm_template_progress)
        self.vm_template_status = compact_status()
        self.vm_template_status.hide()
        lab.addWidget(self.vm_template_status)
        ventoy_card, ventoy = card_layout(compact=True)
        ventoy.addLayout(self._program_heading("Ventoy", "ventoy", "Prepare um pendrive para iniciar várias ISOs."))
        self.ventoy_secure_boot = QCheckBox("Preparar para Secure Boot")
        self.ventoy_secure_boot.setChecked(True)
        ventoy.addWidget(self.ventoy_secure_boot)
        self.ventoy_prepare = action_button("Preparar pendrive", lambda: self.scan_ventoy_usb(False),
                                            True, compact=True)
        self.ventoy_update = action_button("Atualizar Ventoy", lambda: self.scan_ventoy_usb(True), compact=True)
        for button in (self.ventoy_prepare, self.ventoy_update):
            ventoy.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.ventoy_progress = TaskProgressBar("Progresso da preparação do pendrive")
        self.ventoy_progress.hide()
        ventoy.addWidget(self.ventoy_progress)
        self.ventoy_status = compact_status()
        self.ventoy_status.hide()
        ventoy.addWidget(self.ventoy_status)
        ventoy.addWidget(action_button("Guia de Secure Boot", lambda: webbrowser.open(SECURE_BOOT_GUIDE),
                                       compact=True), alignment=Qt.AlignmentFlag.AlignLeft)
        c, box = card_layout(compact=True)
        box.addWidget(label("Extensões do Brave", "CardTitle"))
        box.addWidget(label("Configure SteamDB e Bonjourr. O Brave poderá exibir 'Gerenciado pela organização'."))
        box.addStretch()
        row = QHBoxLayout()
        self.extension_buttons = (
            action_button("Configurar", lambda: self.configure_brave_extensions(False), True, compact=True),
            action_button("Desfazer", lambda: self.configure_brave_extensions(True), compact=True),
        )
        for button in self.extension_buttons:
            row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        self.extensions_progress = TaskProgressBar("Progresso das políticas do Brave")
        self.extensions_progress.hide()
        box.addWidget(self.extensions_progress)
        self.extensions_status = compact_status()
        box.addWidget(self.extensions_status)
        col.addWidget(CompactGrid([ventoy_card, lab_card, c]))
        col.addStretch(1)
        self.refresh_program_cards()

    def _update_page(self):
        col = self._page("updates", "Atualizações", "Pelo GitHub Releases. Sem a atualização automática, o Callas pergunta antes de instalar.")
        c, inner = card_layout()
        inner.addWidget(label("CANAL ESTÁVEL", "Section"))
        inner.addWidget(label("Versão atual: " + APP_VERSION, "CardTitle"))
        inner.addWidget(label("Instalado em Program Files" if installed_mode() else "Edição portátil — instalador em Configurações"))
        self.update_note = label("Pronto para consultar as Releases oficiais.")
        self.update_note.setTextFormat(Qt.TextFormat.PlainText)
        inner.addWidget(self.update_note)
        self.update_progress = TaskProgressBar("Progresso da atualização do Callas")
        inner.addWidget(self.update_progress)
        inner.addWidget(action_button("Ver releases", lambda: webbrowser.open(PROJECT_URL + "/releases"),
                                      compact=True), alignment=Qt.AlignmentFlag.AlignLeft)
        col.addWidget(c)
        options, controls = card_layout()
        controls.addWidget(label("PREFERÊNCIAS", "Section"))
        auto = QCheckBox("Verificar novas versões ao abrir o aplicativo")
        auto.setChecked(self.settings.value("auto_update", True, type=bool))
        auto.toggled.connect(lambda flag: self.settings.setValue("auto_update", flag))
        controls.addWidget(auto)
        controls.addWidget(label("A instalação usa o Setup oficial, com verificação SHA-256."))
        col.addWidget(options)
        col.addStretch()

    def _logs_page(self):
        col = self._page("logs", "Registros", "Histórico de manutenção, instalações e atualizações.")
        box, layout = card_layout()
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(370)
        layout.addWidget(self.log_view)
        row = QHBoxLayout()
        row.addWidget(action_button("RECARREGAR", self.load_logs, True))
        row.addWidget(action_button("ABRIR PASTA DE LOGS", self.open_log_folder))
        layout.addLayout(row)
        col.addWidget(box)
        col.addStretch()

    def _settings_page(self):
        col = self._page("settings", "Configurações")
        options, controls = card_layout(compact=True)
        options.setMaximumWidth(620)
        controls.addWidget(label("INICIALIZAÇÃO, SEGUNDO PLANO E ATUALIZAÇÃO", "Section"))
        self.autostart_check = QCheckBox("Iniciar junto com o Windows")
        self.background_check = QCheckBox("Continuar rodando em segundo plano ao fechar")
        self.auto_update_check = QCheckBox("Atualizar automaticamente")
        self.minimized_check = QCheckBox("Iniciar minimizado na bandeja")
        for box, hint in (
            (self.autostart_check, "O Callas abre sozinho quando você entra no Windows."),
            (self.minimized_check, "Ao ligar com o Windows, abre direto na bandeja. Precisa da primeira opção."),
            (self.background_check, "O X esconde a janela na bandeja. Para encerrar, use Sair no ícone da bandeja."),
            (self.auto_update_check, "Baixa a versão nova, instala e reabre o Callas sozinho."),
        ):
            box.setMinimumHeight(22)  # sem isto a marcação é cortada na janela pequena
            controls.addWidget(box)
            controls.addWidget(label(hint))
        self.background_check.setChecked(self.settings.value(BACKGROUND_KEY, False, type=bool))
        self.minimized_check.setChecked(self.settings.value(MINIMIZED_KEY, False, type=bool))
        self.autostart_check.toggled.connect(self.change_autostart)
        self.background_check.toggled.connect(self.change_background)
        self.minimized_check.toggled.connect(lambda flag: self.settings.setValue(MINIMIZED_KEY, flag))
        self.auto_update_check.setChecked(self.settings.value(AUTO_UPDATE_KEY, False, type=bool))
        self.auto_update_check.setEnabled(installed_mode())
        self.auto_update_check.toggled.connect(self.change_automatic_updates)
        self.autostart_note = label("Para iniciar com o Windows e atualizar sozinho, instale o Callas em Arquivos de Programas.")
        controls.addWidget(self.autostart_note)
        self.refresh_startup_options(False)
        col.addWidget(options)
        about, body = card_layout(compact=True)
        about.setMaximumWidth(620)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(svg_icon("callas", 48).pixmap(48, 48))
        brand.addWidget(logo)
        details = QVBoxLayout()
        details.setSpacing(4)
        details.addWidget(label("Sobre o Callas Optima", "CardTitle"))
        details.addWidget(label(f"Versão {APP_VERSION} · Windows 11 x64"))
        brand.addLayout(details, 1)
        body.addLayout(brand)
        body.addWidget(label(
            "Ferramentas para limpar, reparar e ajustar o Windows 11, além de instalar e atualizar programas."
        ))
        installed = installed_mode()
        body.addWidget(label("Instalado em Program Files" if installed else "Edição portátil"))
        links = QHBoxLayout()
        links.addWidget(action_button("Abrir repositório", lambda: webbrowser.open(PROJECT_URL), compact=True))
        links.addWidget(action_button(
            "Baixar a versão mais recente", lambda: webbrowser.open(PROJECT_URL + "/releases/latest"), compact=True,
        ))
        links.addStretch()
        body.addLayout(links)
        col.addWidget(about)
        col.addStretch()

    def refresh_startup_options(self, query: bool = True):
        """A caixa de início mostra o que o Windows tem de fato registrado."""
        available = autostart_available(installed_mode())
        enabled = query and autostart_enabled()
        self.autostart_check.blockSignals(True)
        self.autostart_check.setChecked(enabled)
        self.autostart_check.blockSignals(False)
        # Uma tarefa que sobrou continua podendo ser desligada.
        self.autostart_check.setEnabled(available or enabled)
        self.autostart_note.setVisible(not available)
        self.minimized_check.setEnabled(enabled)

    def change_autostart(self, enabled: bool):
        try:
            set_autostart(enabled)
        except (OSError, subprocess.SubprocessError) as error:
            QMessageBox.warning(self, "Iniciar com o Windows", str(error))
        self.refresh_startup_options()

    def automatic_updates(self) -> bool:
        return installed_mode() and self.settings.value(AUTO_UPDATE_KEY, False, type=bool)

    def change_automatic_updates(self, enabled: bool):
        self.settings.setValue(AUTO_UPDATE_KEY, enabled)
        if enabled:
            # Marcar é um pedido novo: vale tentar outra vez a versão que falhou.
            self.settings.remove("updates/attempt")
            self.auto_failures = 0
            self.auto_check_timer.start()
            self.check_update(False)
        else:
            self.auto_check_timer.stop()
            self.auto_retry_timer.stop()

    def auto_install(self, release: str):
        """Instala sem perguntar. Espera tarefas e o celular conectado terminarem."""
        if not self.automatic_updates():
            return
        if self.recently_attempted(release):
            self.update_note.setText(f"A instalação de {release} não terminou. Use Verificar atualização.")
            return
        if self.update_mode == "install" or self.busy_for_update():
            self.auto_retry_timer.start()
            return
        self.auto_release = release
        self.status_message(f"Atualizando para {release}. O Callas vai reabrir sozinho.")
        if self.tray is not None and self.isHidden():
            self.tray.showMessage("Atualizando o Callas Optima",
                                  f"Instalando {release}. Ele volta sozinho.", app_icon(), 5000)
        self.install_update(automatic=True)

    def recently_attempted(self, release: str) -> bool:
        last, _, when = str(self.settings.value("updates/attempt", "")).partition("|")
        try:
            elapsed = time.time() - float(when)
        except ValueError:
            return False
        return last == release and 0 <= elapsed < AUTO_REPEAT_SECONDS

    def busy_for_update(self) -> bool:
        """O que não pode ser derrubado por um reinício sem aviso."""
        service = self.remote_page.service
        state = service.state() if service is not None else {}
        phone = state.get("pareando") or any(item["conectado"] for item in state.get("celulares", []))
        return bool(phone or self.remote_page.busy & {"cable", "alexa", "turn"} or
                    QApplication.activeModalWidget() or self.installing_program or
                    self.ventoy_thread is not None or self.native_timer is not None or
                    any(thread and thread.isRunning() for thread in (
                        self.vm_template_thread, self.extra_installer, self.extensions_job, self.cleaner)))

    def change_background(self, enabled: bool):
        self.settings.setValue(BACKGROUND_KEY, enabled)
        self.update_tray()

    def background_enabled(self) -> bool:
        return self.settings.value(BACKGROUND_KEY, False, type=bool)

    def update_tray(self, hidden: bool = False):
        """O ícone existe enquanto o segundo plano está ligado ou a janela está escondida."""
        needed = hidden or self.background_enabled() or (self.tray is not None and self.isHidden())
        if needed and self.tray is None:
            self.tray = QSystemTrayIcon(app_icon(), self)
            self.tray.setToolTip("Callas Optima")
            menu = QMenu(self)
            menu.addAction("Abrir Callas Optima", self.show_window)
            menu.addSeparator()
            menu.addAction("Sair", self.quit_app)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self.tray_activated)
            self.tray.messageClicked.connect(self.show_window)
        if self.tray is not None:
            self.tray.setVisible(needed)

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def start_in_tray(self):
        # No logon a barra pode ainda não existir; o Qt recoloca o ícone quando ela surgir.
        self.update_tray(hidden=True)
        self.home_timer.stop()
        QTimer.singleShot(5000, trim_memory)

    def show_window(self):
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        bring_startup_to_front(self)
        self.update_tray()
        if self.pending_update:
            release, self.pending_update = self.pending_update, ""
            QTimer.singleShot(0, lambda: self.offer_update(release))

    def showEvent(self, event):
        super().showEvent(event)
        if self.stack.currentWidget() is self.pages["home"]:
            self.home_timer.start()
            QTimer.singleShot(0, self.refresh_system_metrics)
        elif self.stack.currentWidget() is self.pages.get("shutdown"):
            self.refresh_shutdown_timer()
            self.shutdown_countdown.start()

    def hide_to_tray(self):
        self.home_timer.stop()
        self.shutdown_countdown.stop()
        self._cpu_snapshot = None
        self.update_tray(hidden=True)
        self.hide()
        if not self.background_notified:
            self.background_notified = True
            self.tray.showMessage("Callas Optima continua aberto",
                                  "Clique no ícone da bandeja para abrir. Para encerrar, use Sair.", app_icon(), 5000)
        QTimer.singleShot(1000, trim_memory)

    def quit_app(self):
        """Encerramento de verdade, pela bandeja ou pelo instalador."""
        self.quitting = True
        # Com a janela escondida, a pergunta ou o aviso de tarefa precisa aparecer.
        if self.isHidden() and self.has_blocking_task():
            self.show_window()
        if not self.close():
            self.quitting = False

    def has_blocking_task(self) -> bool:
        return bool(self.ventoy_thread is not None or self.native_timer is not None or
                    self.update_mode == "install" or
                    any(thread and thread.isRunning() for thread in (
                        self.vm_template_thread, self.extra_installer, self.extensions_job, self.cleaner)))

    def session_ending(self, *_):
        """O Windows vai desligar: esconder na bandeja cancelaria o desligamento."""
        self.quitting = True
        # Se outro programa cancelar o desligamento, o X volta a esconder a janela.
        QTimer.singleShot(60000, lambda: setattr(self, "quitting", False))

    def step_navigation(self, delta: int):
        index = self.navigation_index + delta
        if 0 <= index < len(self.navigation_history):
            self.navigation_index = index
            self.goto(self.navigation_history[index], remember=False)

    def eventFilter(self, watched, event):
        if isinstance(watched, QWidget) and watched.window() is self:
            event_type = event.type()
            if event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                              QEvent.Type.MouseButtonDblClick):
                mouse_button = event.button()
                if mouse_button in (Qt.MouseButton.BackButton, Qt.MouseButton.ForwardButton):
                    if event_type == QEvent.Type.MouseButtonRelease:
                        self.step_navigation(-1 if mouse_button == Qt.MouseButton.BackButton else 1)
                    return True
            if event_type == QEvent.Type.KeyPress:
                key = event.key()
                if key in (Qt.Key.Key_Back, Qt.Key.Key_Forward):
                    if not event.isAutoRepeat():
                        self.step_navigation(-1 if key == Qt.Key.Key_Back else 1)
                    return True
        return super().eventFilter(watched, event)

    def goto(self, route: str, *, remember: bool = True):
        if route not in self.pages:
            return
        if remember and (self.navigation_index < 0 or self.navigation_history[self.navigation_index] != route):
            del self.navigation_history[self.navigation_index + 1:]
            self.navigation_history.append(route)
            self.navigation_index += 1
        self.stack.setCurrentWidget(self.pages[route])
        self.home_button.setVisible(route != "home")
        if route == "logs":
            self.load_logs()
        self.status_message("Seção aberta: " + self.page_titles[route])
        if route == "home":
            self.refresh_system_metrics()
            self.home_timer.start()
            QTimer.singleShot(250, self._prime_cpu_metrics)
        else:
            self.home_timer.stop()
            self._cpu_snapshot = None
        if route == "remote":
            self.remote_page.shown()
        if route == "settings":
            self.refresh_startup_options()
        if route == "shutdown":
            self.refresh_shutdown_timer()
            self.shutdown_countdown.start()
        else:
            self.shutdown_countdown.stop()
        if route in TOOL_PAGES and self.native_timer is None:
            self.refresh_native_actions()
        if route == "network":
            self.refresh_dns_actions()
        if route == "programs":
            self.refresh_program_cards()
            if not self.program_updates_checked:
                self.check_program_updates(automatic=True)

    def status_message(self, message: str):
        self.status_label.setText(message)

    def native_action(self, code: str, *, shutdown_minutes: int | None = None):
        if self.update_mode == "install":
            self.status_message("Aguarde a atualização do Callas Optima.")
            return
        task = ACTIONS.get(code)
        if task is None:
            return
        if self.native_timer is not None:
            self.status_message("Em execução: " + self.native_task_name)
            return
        message = task["name"] + "\n\n" + task["description"]
        if task["warning"]:
            message += "\n\nATENÇÃO: " + task["warning"]
        needs_elevation = task["admin"] and not admin()
        if needs_elevation:
            message += "\n\nO Windows solicitará permissão de administrador."
        if code == "shutdown_custom":
            if shutdown_minutes is None:
                return
        elif not confirmar(self, "Confirmação da operação", message):
            return
        if self.update_mode == "install" or self.native_timer is not None:
            return
        self.native_report = ACTION_HOME / ("acao-" + uuid.uuid4().hex + ".json")
        self.native_progress_file = self.native_report.with_suffix(".progress")
        self.native_code = code
        self.native_task_name = task["name"]
        card = self.native_controls[ACTION_CARD_KEYS.get(code, code)]
        self.active_native_card = card
        card.progress.begin()
        card.execution.setCurrentWidget(card.progress)
        card.status.setText("Aguardando permissão do Windows…" if needs_elevation else "Executando…")
        card.status.show()
        for control in self.native_controls.values():
            control.button.setEnabled(False)
        for provider, button in self.dns_apply_buttons.items():
            button.setEnabled(False)
            if task["route"] == "network" and self.native_controls[provider] is not card:
                self.native_controls[provider].status.hide()
        if os.name != "nt":
            self.finish_native_action(False, "Esta opção exige Windows.")
            return
        script_args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve())]
        args = [*script_args, "--callas-task", code, "--callas-report", self.native_report.name,
                "--callas-profile", str(ACTION_HOME)]
        if code == "shutdown_custom":
            args.extend(("--shutdown-minutes", str(shutdown_minutes)))
        try:
            ACTION_HOME.mkdir(parents=True, exist_ok=True)
            if needs_elevation:
                self.native_process = ElevatedAction(sys.executable, args)
            else:
                self.native_process = subprocess.Popen(
                    [sys.executable, *args],
                    cwd=str(ACTION_HOME),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as exc:
            detail = "Permissão UAC cancelada." if getattr(exc, "winerror", None) == 1223 else str(exc)
            self.finish_native_action(False, detail)
            return
        card.status.setText("Executando…")
        self.status_message(self.native_task_name + " em execução")
        self.native_timer = QTimer(self)
        self.native_timer.timeout.connect(self.poll_native_action)
        self.native_timer.start(230)

    def poll_native_action(self):
        if self.native_timer is None:
            return
        try:
            pending = json.loads(self.native_progress_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pending = None
        percent = pending.get("percent") if isinstance(pending, dict) else None
        if type(percent) is int and 0 <= percent <= 99:
            progress = self.active_native_card.progress
            progress.advance(max(progress.value(), percent))
        try:
            code = self.native_process.poll()
            if code is None:
                return
            try:
                outcome = json.loads(self.native_report.read_text(encoding="utf-8"))
                if (not isinstance(outcome, dict) or type(outcome.get("ok")) is not bool
                        or not isinstance(outcome.get("message"), str)):
                    raise ValueError("Relatório incompleto.")
                ok = code == 0 and outcome["ok"]
                message = outcome["message"] or f"Resultado da ferramenta (código {code})."
            except FileNotFoundError:
                ok = False
                if code == PROFILE_MISMATCH:
                    message = ("A elevação abriu outro perfil do Windows. Entre na conta de administrador, "
                               "abra o Callas e execute a ferramenta nessa conta.")
                else:
                    message = f"A ferramenta encerrou sem deixar relatório para este usuário (código {code})."
        except (OSError, ValueError) as exc:
            ok = False
            message = f"Não foi possível obter o resultado: {exc}"
        for path in (self.native_report, self.native_progress_file):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self.native_timer.stop()
        self.native_timer.deleteLater()
        self.native_timer = None
        self.native_process = None
        self.finish_native_action(ok, message)

    def finish_native_action(self, ok: bool, message: str):
        card = self.active_native_card
        self.refresh_native_actions()
        if (ok and self.native_code in ACTION_CARD_KEYS and self.native_code not in DNS_REVERSALS
                and card.code == self.native_code and self.native_code != "edge_restore"):
            ok = False  # A previous setting is still backed up after the restore attempt.
        card.progress.finish(ok)
        card.execution.setCurrentWidget(card.button)
        outcome = "Concluído." if ok else "Falhou."
        lines = [line.strip() for line in message.splitlines() if line.strip()]
        detail = "\n".join(lines)
        if len(detail) > 360 or len(lines) > 4:
            summary_prefixes = (
                "o windows verificou", "o windows examinou", "windows has scanned",
                "a proteção de recursos", "windows resource protection",
                "the restore operation", "a operação de restauração",
            )
            summary = next((line for line in reversed(lines) if line.casefold().startswith(summary_prefixes)), "")
            if not ok:
                summary = " ".join(lines[:2])
            detail = (summary[:260] + "\n" if summary else "") + "Saída em Registros."
        card.status.setText(outcome + ("\n" + detail if detail else ""))
        card.status.setVisible(not (ok and self.native_code == "shutdown_custom"))
        if ACTIONS[self.native_code]["route"] == "shutdown":
            self.refresh_shutdown_timer()
        for control in self.native_controls.values():
            control.button.setEnabled(True)
        self.status_message(self.native_task_name + (" concluído" if ok else " falhou"))
        if self.stack.currentWidget() is self.pages["network"]:
            self.refresh_dns_actions()

    def configure_brave_extensions(self, undo: bool):
        if self.update_mode == "install" or (self.extensions_job and self.extensions_job.isRunning()):
            return
        if not undo and not installed_program("brave"):
            self.extensions_status.setText("Instale o Brave antes de configurar as extensões.")
            return
        message = ("Remover as políticas de SteamDB e Bonjourr adicionadas pelo Callas?" if undo
                   else "Adicionar SteamDB e Bonjourr por política local? O Brave poderá exibir "
                        "'Gerenciado pela organização'.")
        if not confirmar(self, "Extensões do Brave", message):
            return
        if self.update_mode == "install":
            return
        self.extensions_status.setText("Aplicando alteração…")
        self.extensions_progress.begin()
        self.extensions_progress.show()
        for button in self.extension_buttons:
            button.setEnabled(False)
        self.extensions_job = BraveExtensionsThread(undo)
        self.extensions_job.result.connect(self.brave_extensions_done)
        self.extensions_job.start()

    @Slot(bool, str)
    def brave_extensions_done(self, ok: bool, message: str):
        self.extensions_progress.finish(ok)
        self.extensions_progress.hide()
        for button in self.extension_buttons:
            button.setEnabled(True)
        self.extensions_status.setText(message)
        self.status_message("Extensões do Brave: concluído." if ok else "Extensões do Brave: falha.")

    def hide_program_card(self, app_id: str):
        if app_id not in self.program_cards or app_id in self.hidden_programs:
            return
        self.hidden_programs.add(app_id)
        self.settings.setValue("programs/hidden_cards", sorted(self.hidden_programs))
        self.settings.sync()
        self.program_cards[app_id].hide()
        self.program_grid.layout().reflow()
        self._sync_restore_program_button()

    def restore_hidden_program_cards(self):
        if not self.hidden_programs:
            return
        self.hidden_programs.clear()
        self.settings.setValue("programs/hidden_cards", [])
        self.settings.sync()
        for card in self.program_cards.values():
            card.show()
        self.program_grid.layout().reflow()
        self._sync_restore_program_button()
        self.status_message("Todos os aplicativos da Central foram restaurados.")

    def _sync_restore_program_button(self):
        if hasattr(self, "restore_programs_button"):
            self.restore_programs_button.setEnabled(bool(self.hidden_programs))

    def refresh_program_cards(self):
        installed = {key: installed_program(key) for key in EXTRA_APPS}
        for app_id, (primary, upgrade, _, _) in self.program_controls.items():
            key = app_id
            if app_id in NATIVE_PROGRAM_ICONS:
                target = installed[key]
                self.set_program_icon(app_id, target if isinstance(target, Path) else None)
            primary.setText(("Reaplicar" if installed[key] else "Instalar") if key == "spicetify"
                            else ("Abrir" if installed[key] else "Instalar"))
            primary.setVisible(self.installing_program != key)
            primary.setEnabled(not self.installing_program)
            upgrade.setVisible(key != "spicetify" and installed[key] is not None and self.installing_program != key)
            upgrade.setEnabled(not self.installing_program)
            available = key in self.upgradeable_programs
            if upgrade.property("updateAvailable") != available:
                upgrade.setProperty("updateAvailable", available)
                upgrade.style().unpolish(upgrade)
                upgrade.style().polish(upgrade)
            detail = ("Atualização disponível pelo WinGet." if available
                      else "Procurar uma atualização para este aplicativo.")
            upgrade.setToolTip(detail)
            upgrade.setAccessibleDescription(detail)

    def check_program_updates(self, automatic=False):
        if self.checking_program_updates or self.installing_program:
            return
        self.checking_program_updates = True
        self.program_updates_checked = True
        self.program_update_button.setEnabled(False)
        self.program_updates_progress.begin()
        self.program_updates_progress.show()
        self.program_updates_status.setText("Verificando atualizações pelo WinGet…")
        self.program_updates_status.show()

        def check():
            try:
                upgrades = available_upgrades()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                upgrades = None
            try:
                self.program_updates_result.emit(upgrades, automatic)
            except RuntimeError:
                pass  # A janela pode ter sido fechada durante a consulta.

        threading.Thread(target=check, daemon=True).start()

    @Slot(object, bool)
    def program_updates_done(self, upgrades, automatic: bool):
        self.checking_program_updates = False
        self.program_update_button.setEnabled(True)
        self.upgradeable_programs = upgrades or set()
        self.refresh_program_cards()
        self.program_updates_progress.finish(upgrades is not None)
        self.program_updates_progress.hide()
        if upgrades is None:
            message = "Consulta do WinGet indisponível. Use Atualizar no cartão do aplicativo."
        elif upgrades:
            message = "Os botões em destaque indicam os apps com atualização no WinGet."
        else:
            message = "O WinGet não encontrou atualizações para os aplicativos do catálogo."
        self.program_updates_status.setText(message)
        self.program_updates_status.show()

    def prepare_virtualbox_templates(self, *, arch: bool = False):
        if self.update_mode == "install" or (self.vm_template_thread and self.vm_template_thread.isRunning()):
            return
        try:
            get_vboxmanage()
        except Exception as exc:
            self.vm_template_status.setText(str(exc))
            self.vm_template_status.show()
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Escolha o disco ou pasta para a VM do Arch Linux" if arch else
            "Escolha o disco ou pasta para as duas VMs",
            str(Path.home()), QFileDialog.Option.ShowDirsOnly)
        if not folder:
            return
        info = (
            "Criar as seguintes máquinas no VirtualBox?\n\n"
            + "\n".join("• " + name for name in VM_NAMES)
            + "\n\nCada máquina: 6 GB RAM, 5 vCPUs, VDI dinâmico até 80 GB, "
            "UEFI / TPM 2.0 / Secure Boot.\n"
            "Texto/links: copiar do PC para a VM (requer Guest Additions).\n"
            "Arrastar arquivos e transferir arquivos pelo clipboard: DESATIVADO.\n"
            "O Windows NÃO será instalado e nenhuma ISO será baixada.\n"
            "VMs Callas existentes e desligadas terão só CPU e compartilhamento ajustados.\n"
            "Máquinas em execução não serão alteradas. Discos e dados preservados.\n\n"
            "Destino: " + folder
        )
        title = "Preparar laboratório Windows 11"
        if arch:
            title = "Criar VM do Arch Linux"
            info = (
                f"Criar {ARCH_VM_NAME} no VirtualBox?\n\n"
                "8 GiB de RAM, 5 vCPUs, VDI dinâmico de 60 GiB em NVMe e UEFI.\n"
                "Requer VirtualBox 7.2 ou superior. Monte a ISO do Arch Linux "
                "na unidade óptica da VM após a criação.\n\n"
                f"Destino: {folder}"
            )
        if not confirmar(self, title, info):
            return
        if self.update_mode == "install":
            return
        self.vm_template_button.setEnabled(False)
        self.arch_vm_button.setEnabled(False)
        self.vm_template_progress.begin()
        self.vm_template_progress.show()
        self.vm_template_status.setText("Criando a VM do Arch Linux…" if arch else
                                        "Preparando as máquinas no VirtualBox…")
        self.vm_template_status.show()
        self.vm_template_thread = VirtualBoxTemplateThread(Path(folder), arch=arch)
        self.vm_template_thread.progress.connect(self.vm_template_status.setText)
        self.vm_template_thread.percent.connect(self.vm_template_progress.advance)
        self.vm_template_thread.result.connect(self.virtualbox_templates_finished)
        self.vm_template_thread.start()

    @Slot(bool, str)
    def virtualbox_templates_finished(self, ok: bool, message: str):
        self.vm_template_progress.finish(ok)
        self.vm_template_progress.hide()
        self.vm_template_button.setEnabled(True)
        self.arch_vm_button.setEnabled(True)
        self.vm_template_status.setText(message)
        self.status_message("Preparação concluída." if ok else "Erro ao preparar VMs.")

    def set_ventoy_busy(self, busy: bool):
        for control in (self.ventoy_prepare, self.ventoy_update, self.ventoy_secure_boot):
            control.setEnabled(not busy)

    def scan_ventoy_usb(self, update: bool):
        if self.ventoy_thread is not None or self.update_mode == "install":
            return
        if not admin():
            self.show_ventoy_progress("Abra o Callas com permissão de administrador.", -1)
            return
        self.set_ventoy_busy(True)
        self.show_ventoy_progress("Localizando pendrives USB…", -1)
        thread = VentoyThread(self, update=update, secure_boot=self.ventoy_secure_boot.isChecked())
        self.ventoy_thread = thread
        thread.result.connect(self.choose_ventoy_usb)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    @Slot(object, str)
    def choose_ventoy_usb(self, disks, error: str):
        update = self.ventoy_thread.update
        secure_boot = self.ventoy_thread.secure_boot
        self.ventoy_thread = None
        self.set_ventoy_busy(False)
        if error:
            self.show_ventoy_progress(error, -1)
            return
        if update:
            disks = [disk for disk in disks if disk.ventoy_volume()]
        if not disks:
            message = ("Nenhum pendrive Ventoy disponível para atualização." if update else
                       "Nenhum pendrive USB gravável disponível.")
            self.show_ventoy_progress(message, -1)
            return
        candidates = {disk.description: disk for disk in disks}
        title = "Atualizar Ventoy" if update else "Preparar pendrive Ventoy"
        selected, accepted = QInputDialog.getItem(self, title, "Selecione o pendrive USB:",
                                                  list(candidates), 0, False)
        if not accepted or self.update_mode == "install":
            self.ventoy_status.hide()
            return
        details = ("Atualizar o Ventoy e preservar as ISOs?" if update else
                   "Instalar o Ventoy e apagar os dados deste pendrive?")
        policy = "Preparar para Secure Boot." if secure_boot else "Suporte a Secure Boot desativado."
        if not confirmar(self, title, f"{details}\n\n{selected}\n{policy}"):
            self.ventoy_status.hide()
            return
        if self.update_mode == "install" or self.ventoy_thread is not None:
            return
        self.set_ventoy_busy(True)
        self.ventoy_progress.begin()
        self.ventoy_progress.show()
        thread = VentoyThread(self, target=candidates[selected], update=update, secure_boot=secure_boot)
        self.ventoy_thread = thread
        thread.progress.connect(self.show_ventoy_progress)
        thread.result.connect(self.ventoy_finished)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    @Slot(str, int)
    def show_ventoy_progress(self, message: str, percent: int):
        self.ventoy_progress.advance(percent)
        self.ventoy_status.setText(message)
        self.ventoy_status.show()

    @Slot(object, str)
    def ventoy_finished(self, result, error: str):
        self.ventoy_thread = None
        self.set_ventoy_busy(False)
        self.ventoy_progress.finish(not error)
        self.show_ventoy_progress(error or result, -1)
        self.status_message("A operação do Ventoy falhou." if error else "Pendrive Ventoy pronto.")
        log_action("ventoy", error or result)

    def install_extra(self, app_id: str, upgrade: bool = False):
        if self.installing_program or (self.extra_installer and self.extra_installer.isRunning()):
            return
        if self.update_mode == "install" and self.updater_process:
            self.status_message("Aguarde a atualização do Callas Optima.")
            return
        name = EXTRA_APPS[app_id]["name"]
        if app_id == "spicetify" and not desktop_user_matches():
            self.status_message("Abra o Callas na mesma conta do Spotify.")
            return
        if app_id != "spicetify" and not upgrade and (installed := installed_program(app_id)):
            try:
                open_program(installed)
                message = f"{name} aberto."
            except OSError as exc:
                message = f"Falha ao abrir {name}: {exc}"
            for card, (_, _, progress, status) in self.program_controls.items():
                if card == app_id:
                    progress.hide()
                    status.setText(message)
                    status.show()
            self.status_message(message)
            return
        if upgrade and not installed_program(app_id):
            self.refresh_program_cards()
            return
        message = (f"Verificar e atualizar {name} pela fonte oficial?" if upgrade else
                   (f"Instalar {name} pelo WinGet oficial? Nenhum mod será ativado automaticamente."
                    if app_id == "windhawk" else
                    f"Instalar {name} pelo WinGet oficial?" if app_id in {"eartrumpet", "wemod"} else
                    f"Instalar {name}? A assinatura digital será conferida antes da execução."))
        if app_id == "spicetify":
            message = ("Instalar ou reaplicar Spicetify no Spotify desta conta? "
                       "O Spotify poderá reiniciar. Temas e extensões serão preservados.")
        if not confirmar(self, "Instalador oficial", message):
            return
        if self.update_mode == "install":
            return
        self.installing_program = app_id
        self.refresh_program_cards()
        self.show_program_progress("Preparando…", -1)
        self.extra_installer = ExtraInstallerThread(app_id, upgrade)
        self.extra_installer.progress.connect(self.show_program_progress)
        self.extra_installer.result.connect(self.extra_installer_done)
        self.extra_installer.start()

    @Slot(str, int)
    def show_program_progress(self, message: str, percent: int):
        if self.installing_program is None:
            return
        for card, (primary, upgrade, progress, status) in self.program_controls.items():
            if card != self.installing_program:
                continue
            primary.hide()
            upgrade.hide()
            if not progress.running:
                progress.begin()
                self.program_support_links[card].hide()
            progress.advance(percent)
            progress.show()
            status.setText(message)
            status.show()

    @Slot(bool, str, str)
    def extra_installer_done(self, ok: bool, message: str, app_id: str):
        name = EXTRA_APPS[app_id]["name"]
        self.installing_program = None
        installed = installed_program(app_id)
        if ok:
            self.upgradeable_programs.discard(app_id)
            if not message:
                message = "Pronto para abrir." if installed else (
                    "O instalador terminou. O programa ainda não foi localizado; "
                    "revise a instalação do fabricante.")
        for card, (_, _, progress, status) in self.program_controls.items():
            if card == app_id:
                progress.finish(ok)
                progress.hide()
                status.setText(message)
                status.show()
                self.program_support_links[card].setVisible(not ok)
        self.refresh_program_cards()
        self.status_message(f"{name}: {message}")
        try:
            with (DATA_DIR / "instalacoes.log").open("a", encoding="utf-8") as log:
                log.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {name}: {message}\n")
        except OSError:
            pass
    def start_clean(self):
        if self.update_mode == "install":
            return
        if self.cleaner:
            return
        if not any(check.isChecked() for check in
                   (self.clean_user, self.clean_windows, self.clean_recycle, self.clean_icons, self.clean_nvidia)):
            self.clean_output.setPlainText("Selecione ao menos uma opção.")
            return
        selection = []
        unavailable = []
        if self.clean_user.isChecked():
            user_temp = known_temp_folders(False)
            selection.extend(user_temp)
            if not user_temp:
                unavailable.append("Pasta temporária do usuário indisponível.")
        if self.clean_windows.isChecked():
            system_temp = windows_temp_folder()
            if system_temp is None:
                unavailable.append("Pasta temporária do Windows indisponível.")
            else:
                selection.append(system_temp)
        if self.clean_nvidia.isChecked():
            dxcache = nvidia_dxcache_folders()
            selection.extend(dxcache)
            if not dxcache:
                unavailable.append("Cache NVIDIA DXCache não localizado neste perfil.")
        selection = list(dict.fromkeys(selection))
        if unavailable and not selection and not (self.clean_recycle.isChecked() or self.clean_icons.isChecked()):
            self.clean_output.setPlainText("\n".join(unavailable))
            return
        if not confirmar(self, "Confirmar limpeza", "Executar as opções selecionadas?\nArquivos protegidos ou em uso serão preservados."):
            return
        if self.update_mode == "install":
            return
        self.clean_output.clear()
        self.clean_output.appendPlainText("Iniciando limpeza...")
        for message in unavailable:
            self.clean_output.appendPlainText(message)
        self.clean_progress.begin()
        self.clean_start.setEnabled(False)
        self.clean_stop.setEnabled(True)
        self.cleaner = CleanerThread(selection, self.clean_recycle.isChecked(), self.clean_icons.isChecked())
        self.cleaner.progress.connect(self.clean_output.appendPlainText)
        self.cleaner.percent.connect(self.clean_progress.advance)
        self.cleaner.complete.connect(self.clean_finished)
        self.cleaner.failed.connect(self.clean_failed)
        self.cleaner.finished.connect(self.clean_thread_finished)
        self.cleaner.start()
        self.status_message("Limpeza em andamento...")

    def cancel_clean(self):
        if self.cleaner and self.cleaner.isRunning():
            self.cleaner.cancel_flag.set()
            self.clean_output.appendPlainText("Cancelamento solicitado. Finalizando item atual...")

    @Slot(object)
    def clean_finished(self, stats):
        failed = stats.recycle_bin == "falhou" or stats.icon_cache == "falhou"
        self.clean_progress.finish(not (stats.cancelled or failed))
        self.clean_stop.setEnabled(False)
        final = (f"Arquivos removidos: {stats.files} | Pastas vazias: {stats.folders} | "
                 f"Espaço liberado: {format_size(stats.bytes_freed)} | Ignorados: {stats.skipped} | "
                 f"Lixeira: {stats.recycle_bin}"
                 f" | Cache de ícones: {stats.icon_cache}"
                 + (" | Cancelada" if stats.cancelled else " | Concluída com falhas" if failed else ""))
        self.clean_output.appendPlainText("\n" + final)
        self.status_message(final)
        try:
            DATA_DIR.mkdir(exist_ok=True, parents=True)
            with (DATA_DIR / "limpeza.log").open("a", encoding="utf-8") as log:
                log.write(datetime.now().isoformat(timespec="seconds") + " " + final + "\n")
                if stats.recycle_error:
                    log.write(stats.recycle_error + "\n")
        except OSError:
            pass

    @Slot(str)
    def clean_failed(self, message: str):
        self.clean_progress.finish(False)
        self.clean_stop.setEnabled(False)
        self.clean_output.appendPlainText("A limpeza falhou. " + message)
        self.status_message("A limpeza falhou.")

    def clean_thread_finished(self):
        thread = self.cleaner
        self.cleaner = None
        thread.deleteLater()
        self.clean_start.setEnabled(True)

    def check_update(self, manual: bool):
        if self.update_mode:
            if manual:
                self.update_manual = True
                self.goto("updates")
            return
        self.update_manual = manual
        if not (runtime_dir() / "updater.ps1").is_file():
            if manual:
                self.goto("updates")
                self.update_failed("O atualizador ainda não está disponível.")
            return
        self.update_mode = "check"
        self.update_elapsed = 0
        self.update_status = DATA_DIR / ("updater-" + uuid.uuid4().hex + ".status")
        self.top_check.setEnabled(False)
        self.update_note.setText("Consultando a última Release estável...")
        self.update_progress.begin()
        try:
            args = ["-Check", "-CurrentVersion", APP_VERSION, "-StatusFile", str(self.update_status)]
            if installed_mode():
                args.append("-Installed")
            self._spawn_update(args)
        except Exception as e:
            self.update_failed(str(e))
            return
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.poll_update)
        self.update_timer.start(700)
        if manual:
            self.goto("updates")

    def _spawn_update(self, args: list[str]):
        if os.name != "nt":
            raise OSError("O atualizador só funciona no Windows.")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.updater_process = subprocess.Popen(
            [str(powershell_path()), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(runtime_dir() / "updater.ps1"), *args],
            cwd=str(DATA_DIR), creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=powershell_env(),
        )

    def poll_update(self):
        if not self.update_mode:
            return
        self.update_elapsed += 1
        process_exit = self.updater_process.poll() if self.updater_process is not None else None
        if self.update_status.is_file():
            try:
                status = self.update_status.read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError):
                status = ""
            if status.startswith("PROGRESS|"):
                parts = status.split("|", 2)
                if len(parts) == 3 and parts[1].isascii() and parts[1].isdecimal() and len(parts[1]) <= 2:
                    self.update_progress.advance(int(parts[1]))
                    self.update_note.setText(parts[2])
            if self.update_mode == "install" and status == "READY" and process_exit is None:
                self.update_ready = True
                self.auto_failures = 0  # baixou e conferiu
                self.update_timer.stop()
                self.status_message("Atualização verificada. Fechando para instalar...")
                self.update_note.setText("Instalador verificado. Abrindo a instalação…")
                self.update_progress.finish(True)
                QTimer.singleShot(350, self.close_to_update)
                return
            if status == "ERROR":
                self.update_failed("A atualização falhou. Consulte atualizacoes.log.")
                return
            if status == "CURRENT":
                self.auto_failures = 0
                self.stop_update_timer()
                self.update_note.setText("Você está na versão mais recente.")
                self.status_message("Callas Optimizer atualizado.")
                return
            if self.update_mode == "check" and status.startswith("AVAILABLE|v"):
                self.stop_update_timer()
                release = status.split("|", 1)[1]
                self.update_note.setText("Disponível: " + release)
                # O clique em Verificar atualização sempre responde com a pergunta.
                if self.automatic_updates() and not self.update_manual:
                    self.auto_install(release)
                    return
                if self.tray is not None and self.isHidden():
                    # Na bandeja, só avisa; a pergunta aparece quando a janela for aberta.
                    self.pending_update = release
                    self.tray.showMessage("Atualização disponível",
                                          f"Callas Optima {release}. Clique para abrir.", app_icon(), 8000)
                    return
                self.offer_update(release)
                return
        if process_exit is not None:
            self.update_failed("Atualizador encerrou sem informar o resultado. Consulte os logs.")
            return
        if self.update_elapsed > 900:
            self.update_failed("Tempo limite da atualização. Confira a conexão e os logs.")

    def offer_update(self, release: str):
        self.goto("updates")
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        question = ("Deseja baixar e atualizar agora?" if installed_mode()
                    else "Deseja abrir a página do instalador oficial?")
        if confirmar(self, "Atualização disponível",
                     f"Nova versão encontrada: {release}\nVersão em uso: {APP_VERSION}\n\n{question}", True):
            self.install_update()

    def close_to_update(self):
        if self.update_mode != "install" or self.update_timer is None:
            return
        if self.update_automatic:
            # Algo pode ter mudado durante o download.
            busy = self.busy_for_update()
            if busy or not self.automatic_updates():
                self.stop_update_timer(False)
                self.update_note.setText("Atualização adiada.")
                if busy:
                    self.auto_retry_timer.start()
                return
            # Só marca agora: se o Setup falhar, o app reabre e não tenta em círculo.
            self.settings.setValue("updates/attempt", f"{self.auto_release}|{time.time()}")
            self.settings.sync()
        self.quitting = True
        if self.close():
            QApplication.quit()
        else:
            self.quitting = False
            self.update_timer.start()

    def stop_update_timer(self, success: bool = True):
        if self.update_timer is not None:
            self.update_timer.stop()
            self.update_timer.deleteLater()
            self.update_timer = None
        try:
            self.update_status.unlink(missing_ok=True)
        except OSError:
            pass
        # Sem isto, um atualizador abandonado por tempo limite instalaria a nova
        # versão mais tarde, quando o usuário fechasse a janela.
        if not success and self.updater_process is not None and self.updater_process.poll() is None:
            try:
                self.updater_process.terminate()
            except OSError:
                pass
        self.updater_process = None
        self.update_ready = False
        self.update_mode = ""
        self.top_check.setEnabled(True)
        self.update_progress.finish(success)

    def update_failed(self, message: str):
        # PC recém-ligado sem rede, download cortado: tenta de novo logo.
        if self.automatic_updates() and not self.update_manual and self.auto_failures < AUTO_FAST_RETRIES:
            self.auto_failures += 1
            self.auto_retry_timer.start()
        self.stop_update_timer(False)
        self.update_note.setText(message)
        self.status_message(message)

    def install_update(self, automatic: bool = False):
        if (self.installing_program or (self.cleaner and self.cleaner.isRunning()) or
                (self.extensions_job and self.extensions_job.isRunning()) or
                (self.vm_template_thread and self.vm_template_thread.isRunning()) or
                self.ventoy_thread is not None or
                self.native_timer is not None):
            self.update_note.setText("Conclua a tarefa em andamento antes de instalar a atualização.")
            return
        if self.update_mode:
            return
        if not installed_mode():
            webbrowser.open(PROJECT_URL + "/releases/latest")
            return
        self.update_automatic = automatic
        self.update_mode = "install"
        self.update_elapsed = 0
        self.update_status = DATA_DIR / ("updater-" + uuid.uuid4().hex + ".status")
        self.top_check.setEnabled(False)
        self.update_progress.begin()
        self.update_note.setText("Baixando, validando e preparando a nova versão. Mantenha o aplicativo aberto.")
        try:
            args = ["-Install", "-CurrentVersion", APP_VERSION, "-StatusFile", str(self.update_status),
                    "-Target", str(Path(sys.executable).resolve()), "-WaitPid", str(os.getpid())]
            if installed_mode():
                args.append("-Installed")
            if automatic:
                args.append("-Silent")
                if self.isHidden():
                    args.append("-Tray")
            self._spawn_update(args)
        except Exception as e:
            self.update_failed(str(e))
            return
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.poll_update)
        self.update_timer.start(700)
        if not automatic:
            self.goto("updates")

    def load_logs(self):
        result = []
        for name in LOG_NAMES:
            path = DATA_DIR / name
            if not path.is_file():
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-90:]
                result.append("===== " + name + " =====\n" + "\n".join(lines))
            except OSError:
                continue
        self.log_view.setPlainText("\n\n".join(result) if result else "Ainda não há registros.")

    def open_log_folder(self):
        DATA_DIR.mkdir(exist_ok=True, parents=True)
        if os.name == "nt":
            os.startfile(DATA_DIR)
        else:
            QMessageBox.information(self, "Pasta", str(DATA_DIR))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_home_layout()

    def closeEvent(self, event):
        if not self.quitting and self.background_enabled() and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide_to_tray()
            return
        if self.ventoy_thread is not None:
            QMessageBox.information(self, "Ventoy em andamento", "Aguarde a operação do pendrive antes de fechar.")
            event.ignore()
            return
        if self.vm_template_thread and self.vm_template_thread.isRunning():
            QMessageBox.information(self, "VMs em preparação",
                                    "Conclua a preparação das máquinas antes de fechar.")
            event.ignore()
            return
        if self.extra_installer and self.extra_installer.isRunning():
            QMessageBox.information(self, "Download em andamento",
                                    "Conclua o download do instalador antes de fechar.")
            event.ignore()
            return
        if self.extensions_job and self.extensions_job.isRunning():
            self.status_message("Aguarde a configuração das extensões do Brave.")
            event.ignore()
            return
        if self.cleaner and self.cleaner.isRunning():
            QMessageBox.information(self, "Limpeza em andamento", "Cancele ou conclua a Limpeza Total antes de fechar o aplicativo.")
            event.ignore()
            return
        if self.native_timer is not None and not confirmar(
                self, "Ferramenta em execução",
                f"{self.native_task_name} continuará em segundo plano. Fechar o Callas agora?"):
            event.ignore()
            return
        if self.update_mode == "install" and not self.update_ready and self.update_automatic:
            # Ninguém pediu este download: desligar ou fechar não faz pergunta.
            self.stop_update_timer(False)
        if self.update_mode == "install" and not self.update_ready:
            if not confirmar(self, "Atualização em andamento",
                             "A nova versão ainda está sendo baixada. Cancelar a atualização e fechar o Callas?"):
                event.ignore()
                return
            # O download pode ter terminado enquanto a pergunta estava aberta.
            if self.update_mode == "install" and not self.update_ready:
                self.update_failed("Atualização cancelada.")
        self.shutdown_countdown.stop()
        self.home_timer.stop()
        self.remote_page.shutdown()
        if not self.gpu_pending:
            self.gpu_monitor.close()
        if self.tray is not None:
            self.tray.hide()
        event.accept()
        self.exited.emit()


def bring_startup_to_front(window):
    """Apresenta a janela uma vez, sem mantê-la sempre no topo."""
    if not window.isVisible():
        return
    if window.isMinimized():
        window.showNormal()
    window.raise_()
    window.activateWindow()
    if os.name != "nt" or QApplication.platformName() != "windows":
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SetWindowPos.restype = wintypes.BOOL
        hwnd = int(window.winId())
        if user32.GetForegroundWindow() == hwnd or user32.SetForegroundWindow(hwnd):
            return
        # Após o UAC, o Windows pode negar o foco. Eleva só a ordem Z e a restaura.
        flags = 0x0001 | 0x0002 | 0x0010  # NOSIZE | NOMOVE | NOACTIVATE
        if user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags):  # HWND_TOPMOST
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)  # HWND_NOTOPMOST
    except (OSError, AttributeError):
        # O comportamento padrão do Qt permanece disponível.
        pass


def hold_running_mutex():
    """Sinaliza ao desinstalador que há um processo do Callas em uso."""
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    # O Windows libera o identificador quando o processo termina.
    return kernel.CreateMutexW(None, False, RUNNING_MUTEX)


def main():
    hold_running_mutex()
    if "--callas-task" in sys.argv:
        try:
            index = sys.argv.index("--callas-task")
            report_index = sys.argv.index("--callas-report")
            profile = sys.argv[sys.argv.index("--callas-profile") + 1] if "--callas-profile" in sys.argv else None
            minutes = None
            if "--shutdown-minutes" in sys.argv:
                minutes = int(sys.argv[sys.argv.index("--shutdown-minutes") + 1])
            return run_windows_action(sys.argv[index+1], sys.argv[report_index+1], profile, minutes)
        except (ValueError, IndexError):
            return 2
    if "--self-test" in sys.argv:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        # Exercita runtime Python/Qt empacotado, imports e assets apos instalacao.
        qtapp = QApplication([])
        qtapp.setStyleSheet(app_style())
        w = MainWindow()
        qtapp.processEvents()
        if "clean" not in w.pages or "programs" not in w.pages:
            raise RuntimeError("Navegacao incompleta")
        w.goto("clean")
        w.goto("programs")
        from remote_service import load_iroh
        load_iroh()  # a biblioteca da conexão remota precisa ir junto no pacote
        if os.name == "nt":
            from remote_windows import WindowsDesktop
            WindowsDesktop(None)  # confere as assinaturas das funções do Windows
        w.goto("remote")
        if w.program_icons["ventoy"].pixmap().isNull():
            raise RuntimeError("Ícone do Ventoy não carregado.")
        w.close()
        return 0
    if os.name != "nt":
        # Os testes de layout com QT_QPA_PLATFORM=offscreen tambem podem rodar fora do Windows.
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise SystemExit("O Callas Optimizer Windows precisa de Windows 11.")
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_EnableHighDpiScaling, True) if hasattr(Qt.ApplicationAttribute, 'AA_EnableHighDpiScaling') else None
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CallasTeck.CallasOptimizer.Windows")
        except (OSError, AttributeError):
            pass
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    app.setStyleSheet(app_style())
    if os.name == "nt" and not desktop_user_matches():
        QMessageBox.warning(None, "Conta do Windows",
                            "Abra o Callas na sessão da mesma conta administradora usada na confirmação do Windows.")
        return 1
    startup = STARTUP_ARGUMENT in sys.argv
    name = instance_name()
    # Com a janela na bandeja, abrir o atalho de novo só traz a mesma janela.
    if notify_running(name, "startup" if startup or TRAY_ARGUMENT in sys.argv else "show"):
        return 0
    instance = InstanceServer(name, app)
    # A janela escondida não pode encerrar o programa; quem encerra é o closeEvent.
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow()
    window.exited.connect(app.quit, Qt.ConnectionType.QueuedConnection)
    instance.show_requested.connect(window.show_window)
    instance.quit_requested.connect(window.quit_app, Qt.ConnectionType.QueuedConnection)
    app.commitDataRequest.connect(window.session_ending, Qt.ConnectionType.DirectConnection)
    if TRAY_ARGUMENT in sys.argv or (startup and window.settings.value(MINIMIZED_KEY, False, type=bool)):
        window.start_in_tray()
    else:
        window.update_tray()
        window.show()
        QTimer.singleShot(0, lambda: bring_startup_to_front(window))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
