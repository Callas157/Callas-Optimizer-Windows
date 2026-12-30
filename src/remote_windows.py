"""O que o celular faz no Windows: monitores, mouse, teclado, janelas, imagem e energia.

Só usa a API do Windows (ctypes) e o Qt para gerar JPEG e PNG. O processo do Callas já é administrador e ciente
de DPI por monitor, então as coordenadas são os pixels físicos e as janelas elevadas também obedecem.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import time

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage

from extra_installers import powershell_env, powershell_path
from remote_setup import network_card, system_program

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Nomes que o aplicativo manda -> código de tecla virtual do Windows.
KEYS = {
    "esc": 0x1B, "apagar": 0x08, "tab": 0x09, "enter": 0x0D, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "espaco": 0x20,
    "altgr": 0xA5, "home": 0x24, "cima": 0x26, "pgup": 0x21, "esquerda": 0x25, "direita": 0x27, "end": 0x23,
    "baixo": 0x28, "pgdn": 0x22, "insert": 0x2D, "delete": 0x2E, "super": 0x5B, "print": 0x2C,
    **{f"f{number}": 0x6F + number for number in range(1, 13)},
    **{letter: ord(letter.upper()) for letter in "abcdefghijklmnopqrstuvwxyz"},
    **{digit: ord(digit) for digit in "0123456789"},
}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0xA5}
# botão do aplicativo: 1 esquerdo, 2 direito, 3 meio -> (apertar, soltar)
BUTTONS = {1: (0x0002, 0x0004), 2: (0x0008, 0x0010), 3: (0x0020, 0x0040)}
# O aplicativo manda a rolagem na medida do Linux (15 por dente, positivo para baixo); o Windows usa 120, positivo para cima.
WHEEL = 120 / 15
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def wheel_units(amount, vertical: bool) -> float:
    value = min(max(float(amount), -200), 200) * WHEEL
    return -value if vertical else value


def absolute(x: float, y: float, virtual: tuple[int, int, int, int]) -> tuple[int, int]:
    """Ponto da área de trabalho na escala 0..65535 que o SendInput usa para todos os monitores."""
    left, top, width, height = virtual
    return (round((x - left) * 65535 / max(width - 1, 1)), round((y - top) * 65535 / max(height - 1, 1)))


def point_on(screen: tuple[int, int, int, int], x, y) -> tuple[float, float]:
    """x e y vêm de 0 a 1 dentro do monitor mostrado no celular."""
    left, top, width, height = screen
    return (left + min(max(float(x), 0.0), 1.0) * (width - 1), top + min(max(float(y), 0.0), 1.0) * (height - 1))


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("key", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t)]


class _InputUnion(ctypes.Union):
    _fields_ = [("mouse", _MouseInput), ("keyboard", _KeyboardInput)]


class _Input(ctypes.Structure):
    _anonymous_ = ("value",)
    _fields_ = [("type", wintypes.DWORD), ("value", _InputUnion)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD),
                ("device", wintypes.WCHAR * 32)]


class _DisplayDevice(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("name", wintypes.WCHAR * 32), ("string", wintypes.WCHAR * 128),
                ("flags", wintypes.DWORD), ("id", wintypes.WCHAR * 128), ("key", wintypes.WCHAR * 128)]


class _Placement(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("show", wintypes.UINT),
                ("minimum", wintypes.POINT), ("maximum", wintypes.POINT), ("normal", wintypes.RECT)]


class _BitmapHeader(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("compression", wintypes.DWORD), ("image", wintypes.DWORD),
                ("xppm", wintypes.LONG), ("yppm", wintypes.LONG), ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


def _function(library, name, result, *arguments):
    call = getattr(library, name)
    call.restype, call.argtypes = result, list(arguments)
    return call


class Api:
    """As funções do Windows com os tipos declarados: sem isso, um identificador de 64 bits é cortado."""

    def __init__(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        H, B, D, I, P = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD, ctypes.c_int, ctypes.c_void_p
        W = wintypes.HWND
        self.enum_monitor_proc = ctypes.WINFUNCTYPE(B, H, H, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        self.enum_window_proc = ctypes.WINFUNCTYPE(B, W, wintypes.LPARAM)
        for name, result, *arguments in (
                ("SendInput", wintypes.UINT, wintypes.UINT, ctypes.POINTER(_Input), I),
                ("MapVirtualKeyW", wintypes.UINT, wintypes.UINT, wintypes.UINT),
                ("GetSystemMetrics", I, I), ("GetCursorPos", B, ctypes.POINTER(wintypes.POINT)),
                ("EnumDisplayMonitors", B, H, P, self.enum_monitor_proc, wintypes.LPARAM),
                ("GetMonitorInfoW", B, H, ctypes.POINTER(_MonitorInfo)),
                ("EnumDisplayDevicesW", B, wintypes.LPCWSTR, D, ctypes.POINTER(_DisplayDevice), D),
                ("MonitorFromRect", H, ctypes.POINTER(wintypes.RECT), D),
                ("EnumWindows", B, self.enum_window_proc, wintypes.LPARAM), ("IsWindow", B, W),
                ("IsWindowVisible", B, W), ("IsIconic", B, W), ("IsZoomed", B, W), ("IsHungAppWindow", B, W),
                ("GetWindowTextW", I, W, wintypes.LPWSTR, I), ("GetClassNameW", I, W, wintypes.LPWSTR, I),
                ("GetWindowLongW", wintypes.LONG, W, I), ("GetWindow", W, W, wintypes.UINT),
                ("GetWindowThreadProcessId", D, W, ctypes.POINTER(D)),
                ("GetWindowRect", B, W, ctypes.POINTER(wintypes.RECT)),
                ("GetWindowPlacement", B, W, ctypes.POINTER(_Placement)),
                ("SetWindowPos", B, W, W, I, I, I, I, wintypes.UINT), ("ShowWindowAsync", B, W, I),
                ("SetForegroundWindow", B, W), ("GetForegroundWindow", W), ("BringWindowToTop", B, W),
                ("AttachThreadInput", B, D, D, B), ("WindowFromPoint", W, wintypes.POINT), ("GetAncestor", W, W, wintypes.UINT),
                ("PrintWindow", B, W, H, wintypes.UINT), ("GetDC", H, W), ("ReleaseDC", I, W, H),
                ("OpenInputDesktop", H, D, B, D), ("CloseDesktop", B, H),
                ("GetUserObjectInformationW", B, H, I, P, D, ctypes.POINTER(D)),
                ("DrawIconEx", B, H, I, I, H, I, I, wintypes.UINT, H, wintypes.UINT), ("DestroyIcon", B, H)):
            setattr(self, name, _function(user, name, result, *arguments))
        for name, result, *arguments in (
                ("CreateCompatibleDC", H, H), ("CreateDIBSection", H, H, ctypes.POINTER(_BitmapHeader), wintypes.UINT,
                                               ctypes.POINTER(P), H, D),
                ("SelectObject", H, H, H), ("DeleteObject", B, H), ("DeleteDC", B, H),
                ("SetStretchBltMode", I, H, I), ("GdiFlush", B),
                ("StretchBlt", B, H, I, I, I, I, H, I, I, I, I, D)):
            setattr(self, name, _function(gdi, name, result, *arguments))
        for name, result, *arguments in (
                ("OpenProcess", H, D, B, D), ("CloseHandle", B, H), ("GetCurrentThreadId", D),
                ("QueryFullProcessImageNameW", B, H, D, wintypes.LPWSTR, ctypes.POINTER(D))):
            setattr(self, name, _function(kernel, name, result, *arguments))
        self.DwmGetWindowAttribute = _function(dwm, "DwmGetWindowAttribute", ctypes.c_long, W, D, P, D)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        self.ExtractIconExW = _function(shell, "ExtractIconExW", wintypes.UINT, wintypes.LPCWSTR, I,
                                        ctypes.POINTER(H), ctypes.POINTER(H), wintypes.UINT)


def encode(image: QImage, kind: str, quality: int = -1) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, kind, quality)
    return bytes(data)


class Hand:
    """O que é de cada celular: o monitor que ele vê e o que ele está segurando."""

    def __init__(self):
        self.screen = (0, 0, 1, 1)
        self.held: set[tuple[str, int]] = set()
        self.carried = None  # (janela, deslocamento x, y, estava maximizada)
        self.wheel = {"x": 0.0, "y": 0.0}  # o que ainda não completou uma unidade de rolagem


class WindowsDesktop:
    def __init__(self, ffmpeg: Path | None):
        self.api = Api()
        self.ffmpeg = ffmpeg

    @staticmethod
    def new_hand() -> Hand:
        return Hand()

    # --- Monitores ---------------------------------------------------------

    def monitors(self) -> list[dict]:
        found = []
        api = self.api

        def visit(handle, _dc, _rect, _data):
            info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
            if api.GetMonitorInfoW(handle, ctypes.byref(info)):
                area = info.monitor
                device = _DisplayDevice(size=ctypes.sizeof(_DisplayDevice))
                label = info.device.lstrip("\\.")
                if api.EnumDisplayDevicesW(info.device, 0, ctypes.byref(device), 0) and device.string:
                    label = device.string
                found.append({"nome": info.device, "rotulo": label, "x": area.left, "y": area.top,
                              "largura": area.right - area.left, "altura": area.bottom - area.top,
                              "principal": bool(info.flags & 1)})
            return True
        api.EnumDisplayMonitors(None, None, api.enum_monitor_proc(visit), 0)
        return sorted(found, key=lambda screen: (not screen["principal"], screen["x"], screen["y"]))

    def locked(self) -> bool:
        api = self.api
        desktop = api.OpenInputDesktop(0, False, 0x0001)
        if not desktop:
            return True
        try:
            name, needed = ctypes.create_unicode_buffer(64), wintypes.DWORD()
            if not api.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
                return False
            return name.value.lower() != "default"
        finally:
            api.CloseDesktop(desktop)

    def card(self) -> dict:
        return network_card()

    # --- Mouse e teclado ---------------------------------------------------

    def _send(self, *inputs):
        array = (_Input * len(inputs))(*inputs)
        if self.api.SendInput(len(inputs), array, ctypes.sizeof(_Input)) != len(inputs):
            raise OSError("O Windows não aceitou o mouse ou o teclado agora.")

    def _mouse(self, flags, dx=0, dy=0, data=0):
        self._send(_Input(type=0, mouse=_MouseInput(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))

    def move(self, hand: Hand, x: float, y: float):
        api = self.api
        virtual = tuple(api.GetSystemMetrics(index) for index in (76, 77, 78, 79))
        self._mouse(0x0001 | 0x8000 | 0x4000, *absolute(x, y, virtual))  # MOVE | ABSOLUTE | VIRTUALDESK
        if hand.carried:
            window, left, top, _zoomed = hand.carried
            api.SetWindowPos(window, None, round(x) - left, round(y) - top, 0, 0, 0x0001 | 0x0004 | 0x0010 | 0x4000)

    def button(self, hand: Hand, number: int, down: bool):
        flags = BUTTONS[number][0 if down else 1]
        self._mouse(flags)
        (hand.held.add if down else hand.held.discard)(("button", number))

    def key(self, hand: Hand, code: int, down: bool):
        flags = (0 if down else 0x0002) | (0x0001 if code in EXTENDED else 0)
        scan = self.api.MapVirtualKeyW(code, 0)
        self._send(_Input(type=1, keyboard=_KeyboardInput(code, scan, flags, 0, 0)))
        (hand.held.add if down else hand.held.discard)(("key", code))

    def tap(self, hand: Hand, code: int, held=()):
        for modifier in held:
            self.key(hand, modifier, True)
        try:
            self.key(hand, code, True)
            self.key(hand, code, False)
        finally:
            for modifier in reversed(held):
                self.key(hand, modifier, False)

    def type_text(self, hand: Hand, text: str):
        for letter in text.replace("\r\n", "\n"):
            if letter in ("\n", "\t"):
                self.tap(hand, KEYS["enter" if letter == "\n" else "tab"])
                continue
            data = letter.encode("utf-16-le", "surrogatepass")
            for place in range(0, len(data), 2):
                unit = int.from_bytes(data[place:place + 2], "little")
                self._send(_Input(type=1, keyboard=_KeyboardInput(0, unit, 0x0004, 0, 0)),
                           _Input(type=1, keyboard=_KeyboardInput(0, unit, 0x0004 | 0x0002, 0, 0)))

    def scroll(self, hand: Hand, axis: str, amount):
        total = hand.wheel[axis] + wheel_units(amount, axis == "y")
        whole = int(total)
        hand.wheel[axis] = total - whole
        if whole:
            self._mouse(0x0800 if axis == "y" else 0x1000, data=whole)

    def carry(self, hand: Hand, down: bool):
        """Segura a janela embaixo do ponteiro por qualquer ponto, para levá-la a outro monitor.

        Uma janela travada ("Não respondendo") fica de fora: falar com ela prenderia o Callas junto.
        """
        api = self.api
        if not down:
            if hand.carried:
                window, *_, zoomed = hand.carried
                hand.carried = None
                if zoomed:
                    api.ShowWindowAsync(window, 3)  # volta a ficar maximizada, no monitor novo
            return
        point = wintypes.POINT()
        api.GetCursorPos(ctypes.byref(point))
        window = api.GetAncestor(api.WindowFromPoint(point), 2)  # GA_ROOT
        if not window or api.IsHungAppWindow(window) or self._class(window) in SHELL_CLASSES:
            return
        zoomed = bool(api.IsZoomed(window))
        area = wintypes.RECT()
        if zoomed:
            placement = _Placement(length=ctypes.sizeof(_Placement))
            api.GetWindowPlacement(window, ctypes.byref(placement))
            area = placement.normal  # o tamanho que ela terá ao ser restaurada
            api.ShowWindowAsync(window, 9)
        else:
            api.GetWindowRect(window, ctypes.byref(area))
        width = area.right - area.left
        left, top = point.x - area.left, point.y - area.top
        if not 0 <= left < width or not 0 <= top < area.bottom - area.top:
            left, top = width // 2, 20  # ao restaurar, a janela sai debaixo do ponteiro
        hand.carried = (window, left, top, zoomed)
        api.SetForegroundWindow(window)

    def release(self, hand: Hand):
        """Nada fica apertado quando o celular sai."""
        self.carry(hand, False)
        for kind, code in list(hand.held):
            if kind == "button":
                self.button(hand, code, False)
            else:
                self.key(hand, code, False)

    def do(self, order: dict, hand: Hand):
        match order.get("t"):
            case "tela":
                hand.screen = tuple(order["lugar"])
            case "mouse":
                self.move(hand, *point_on(hand.screen, order["x"], order["y"]))
            case "botao":
                self.button(hand, order["b"], bool(order["d"]))
            case "mover":
                self.carry(hand, bool(order["d"]))
            case "soltar":
                self.release(hand)
            case "roda":
                for axis in ("y", "x"):
                    self.scroll(hand, axis, order.get(axis, 0))
            case "tecla":
                self.tap(hand, KEYS[order["k"]], [KEYS[name] for name in order.get("com", ())[:4]])
            case "texto":
                self.type_text(hand, str(order["s"])[:4000])

    # --- Imagem ------------------------------------------------------------

    def recorders(self, screen: dict, level: tuple[int, int, int]) -> list[list[str]]:
        """Comandos do FFmpeg, do codificador da placa de vídeo ao do processador. O último item é o nome dele."""
        if not self.ffmpeg or not self.ffmpeg.is_file():
            return []
        return recorder_commands(self.ffmpeg, screen, level)

    def _bitmap(self, width: int, height: int, paint) -> QImage | None:
        api = self.api
        header = _BitmapHeader(size=ctypes.sizeof(_BitmapHeader), width=width, height=-height, planes=1, bits=32)
        bits = ctypes.c_void_p()
        screen = api.GetDC(None)
        memory = api.CreateCompatibleDC(screen)
        bitmap = api.CreateDIBSection(screen, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        try:
            if not bitmap or not memory:
                return None
            previous = api.SelectObject(memory, bitmap)
            try:
                if not paint(memory, screen):
                    return None
                api.GdiFlush()
                data = ctypes.string_at(bits, width * height * 4)
            finally:
                api.SelectObject(memory, previous)
            return QImage(data, width, height, width * 4, QImage.Format.Format_RGB32).copy()
        finally:
            if bitmap:
                api.DeleteObject(bitmap)
            api.DeleteDC(memory)
            api.ReleaseDC(None, screen)

    def photo(self, screen: dict, width: int) -> bytes:
        width = min(width, screen["largura"])
        height = max(2, round(screen["altura"] * width / screen["largura"]))

        def paint(memory, desktop):
            self.api.SetStretchBltMode(memory, 4)  # HALFTONE
            return self.api.StretchBlt(memory, 0, 0, width, height, desktop, screen["x"], screen["y"],
                                       screen["largura"], screen["altura"], 0x00CC0020 | 0x40000000)
        image = self._bitmap(width, height, paint)
        return encode(image, "JPG", 60) if image else b""

    # --- Janelas -----------------------------------------------------------

    def _class(self, window) -> str:
        name = ctypes.create_unicode_buffer(256)
        self.api.GetClassNameW(window, name, len(name))
        return name.value

    def _program(self, window) -> str:
        api, owner = self.api, wintypes.DWORD()
        api.GetWindowThreadProcessId(window, ctypes.byref(owner))
        process = api.OpenProcess(0x1000, False, owner.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return ""
        try:
            path, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            return path.value if api.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)) else ""
        finally:
            api.CloseHandle(process)

    def _listed(self, window) -> bool:
        """As que têm botão na barra de tarefas, como a pessoa conhece."""
        api = self.api
        if not api.IsWindowVisible(window) or self._class(window) in SHELL_CLASSES:
            return False
        style = api.GetWindowLongW(window, -20)  # GWL_EXSTYLE
        app_window = bool(style & 0x00040000)
        if (style & 0x00000080 or api.GetWindow(window, 4)) and not app_window:  # ferramenta, ou tem dona
            return False
        cloaked = wintypes.DWORD()
        api.DwmGetWindowAttribute(window, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return not cloaked.value

    def _monitor_of(self, window) -> str:
        api = self.api
        area = wintypes.RECT()
        if api.IsIconic(window):
            placement = _Placement(length=ctypes.sizeof(_Placement))
            api.GetWindowPlacement(window, ctypes.byref(placement))
            area = placement.normal
        else:
            api.GetWindowRect(window, ctypes.byref(area))
        info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
        api.GetMonitorInfoW(api.MonitorFromRect(ctypes.byref(area), 2), ctypes.byref(info))
        return info.device

    def windows(self) -> list[dict]:
        api, found = self.api, []

        def visit(window, _data):
            if not self._listed(window):
                return True
            title = ctypes.create_unicode_buffer(512)
            api.GetWindowTextW(window, title, len(title))
            if not title.value:
                return True
            path = self._program(window)
            name = Path(path).stem if path else "Programa"
            found.append({"id": str(window), "programa": (name[:1].upper() + name[1:])[:60], "titulo": title.value[:100],
                          "monitor": self._monitor_of(window), "minimizada": bool(api.IsIconic(window)),
                          "arquivo": path[-200:], "classe": Path(path).name[:200] if path else ""})
            return len(found) < 60
        api.EnumWindows(api.enum_window_proc(visit), 0)  # já vem da frente para o fundo
        return found

    def icon(self, window: dict) -> bytes:
        api = self.api
        large = wintypes.HANDLE()
        if not window["arquivo"] or not api.ExtractIconExW(window["arquivo"], 0, ctypes.byref(large), None, 1) \
                or not large.value:
            return b""
        try:
            image = QImage.fromHICON(large.value)
            return b"" if image.isNull() else encode(image, "PNG")
        finally:
            api.DestroyIcon(large)

    def _handle(self, window: str):
        handle = int(window)
        return handle if self.api.IsWindow(handle) and self._listed(handle) else None

    def thumbnail(self, window: str) -> bytes:
        """Miniatura só em memória: mostra o que está aberto, então não vai para disco nem para registro."""
        api = self.api
        handle = self._handle(window)
        if not handle or api.IsIconic(handle) or api.IsHungAppWindow(handle):
            return b""
        area = wintypes.RECT()
        api.GetWindowRect(handle, ctypes.byref(area))
        width, height = area.right - area.left, area.bottom - area.top
        if not 0 < width <= 8192 or not 0 < height <= 8192:
            return b""
        image = self._bitmap(width, height, lambda memory, _screen: api.PrintWindow(handle, memory, 2))
        if image is None:
            return b""
        return encode(image.scaledToWidth(min(360, width), Qt.TransformationMode.SmoothTransformation), "JPG", 60)

    def pull(self, window: str, monitor: str) -> bool:
        """Traz a janela para o monitor, na frente e em uso. False quando ela já foi fechada."""
        api = self.api
        handle = self._handle(window)
        screen = next((screen for screen in self.monitors() if screen["nome"] == monitor), None)
        if not handle or not screen or api.IsHungAppWindow(handle):
            return False
        if api.IsIconic(handle):
            api.ShowWindowAsync(handle, 9)
            time.sleep(.2)
        if self._monitor_of(handle) != monitor:
            zoomed = bool(api.IsZoomed(handle))
            if zoomed:
                api.ShowWindowAsync(handle, 9)
                time.sleep(.2)
            area = wintypes.RECT()
            api.GetWindowRect(handle, ctypes.byref(area))
            width = min(area.right - area.left, screen["largura"])
            height = min(area.bottom - area.top, screen["altura"])
            api.SetWindowPos(handle, None, screen["x"] + (screen["largura"] - width) // 2,
                             screen["y"] + (screen["altura"] - height) // 2, width, height, 0x0004 | 0x4000)
            if zoomed:
                api.ShowWindowAsync(handle, 3)
        self._focus(handle)
        return True

    def _focus(self, window):
        api = self.api
        front = api.GetForegroundWindow()
        mine = api.GetCurrentThreadId()
        other = api.GetWindowThreadProcessId(front, None) if front else 0
        attached = (other and other != mine and not api.IsHungAppWindow(front)
                    and api.AttachThreadInput(mine, other, True))
        try:
            api.BringWindowToTop(window)
            api.SetForegroundWindow(window)
        finally:
            if attached:
                api.AttachThreadInput(mine, other, False)

    # --- Energia -----------------------------------------------------------

    def power(self, action: str) -> str:
        if action == "suspender":
            command = [str(powershell_path()), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                       "Add-Type -AssemblyName System.Windows.Forms; "
                       "if (-not [System.Windows.Forms.Application]::SetSuspendState('Suspend', $false, $false)) { exit 1 }"]
        else:
            command = [str(system_program("shutdown.exe")), "/s" if action == "desligar" else "/r", "/f", "/t", "3"]
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                                  creationflags=NO_WINDOW, env=powershell_env())
        except subprocess.TimeoutExpired:
            return ""  # o computador dormiu antes de o comando responder
        except OSError:
            return "O Windows não respondeu."
        return "" if done.returncode == 0 else "O Windows recusou o pedido."


def recorder_commands(ffmpeg: Path, screen: dict, level: tuple[int, int, int]) -> list[list[str]]:
    width, rate, speed = level
    width = min(width, screen["largura"]) // 2 * 2
    source = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin",
              "-f", "gdigrab", "-framerate", str(rate), "-draw_mouse", "0",  # o aplicativo desenha o próprio ponteiro

              "-offset_x", str(screen["x"]), "-offset_y", str(screen["y"]),
              "-video_size", f"{screen['largura']}x{screen['altura']}", "-i", "desktop",
              "-vf", f"scale={width}:-2,format=yuv420p"]
    output = ["-b:v", f"{speed}k", "-maxrate", f"{speed}k", "-bufsize", f"{speed // 2}k", "-g", str(rate * 2),
              "-bf", "0", "-an", "-flush_packets", "1", "-f", "flv", "pipe:1"]
    encoders = (
        ("h264_nvenc", ["-preset", "p1", "-tune", "ull", "-zerolatency", "1", "-delay", "0"]),
        ("h264_amf", ["-usage", "ultralowlatency"]),
        ("h264_qsv", ["-preset", "veryfast", "-async_depth", "1"]),
        ("libx264", ["-preset", "ultrafast", "-tune", "zerolatency"]),
    )
    return [[*source, "-c:v", name, *options, *output, name] for name, options in encoders]


def available() -> bool:
    return os.name == "nt"
