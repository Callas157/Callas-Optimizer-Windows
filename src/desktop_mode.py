"""Início com o Windows, bandeja e instância única do Callas."""
from __future__ import annotations

import base64
import ctypes
import os
from pathlib import Path
import subprocess
import sys
from ctypes import wintypes
from xml.sax.saxutils import escape

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from extra_installers import powershell_env, powershell_path

STARTUP_ARGUMENT = "--startup"
TRAY_ARGUMENT = "--tray"  # reabre na bandeja depois de uma atualização automática
AUTO_UPDATE_KEY = "updates/automatic"
# O instalador apaga a tarefa com o mesmo nome (installer/CallasOptimizer.iss).
TASK_NAME = "Callas Optimizer - Iniciar com o Windows"
BACKGROUND_KEY = "window/run_in_background"
MINIMIZED_KEY = "window/start_minimized"


def _system32() -> Path:
    """Pasta do sistema pela API, sem confiar em variáveis de ambiente."""
    buffer = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    return Path(buffer.value)


def _program_files() -> list[Path]:
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion",
                        0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        return [Path(winreg.QueryValueEx(key, name)[0]) for name in ("ProgramFilesDir", "ProgramFilesDir (x86)")]


def autostart_available(installed: bool) -> bool:
    """A tarefa abre o Callas como administrador sem perguntar. Por isso só vale
    para a cópia instalada em Arquivos de Programas, que um programa comum não altera."""
    if os.name != "nt" or not installed:
        return False
    try:
        executable = Path(sys.executable).resolve()
        return any(executable.is_relative_to(folder) for folder in _program_files())
    except OSError:
        return False


def task_xml(executable: str) -> str:
    """Tarefa de logon. __USUARIO__ é preenchido pelo PowerShell com a conta atual."""
    folder = str(Path(executable).parent)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>__USUARIO__</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>__USUARIO__</UserId>
    <LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{escape(executable)}</Command>
    <Arguments>{STARTUP_ARGUMENT}</Arguments>
    <WorkingDirectory>{escape(folder)}</WorkingDirectory>
  </Exec></Actions>
</Task>"""


def _quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def register_script(executable: str) -> str:
    # O XML segue dentro do comando: um arquivo temporário poderia ser trocado
    # por outro programa antes de a tarefa elevada ser registrada.
    xml = base64.b64encode(task_xml(executable).encode("utf-8")).decode("ascii")
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$xml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{xml}'))\n"
        "$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name\n"
        "$xml = $xml.Replace('__USUARIO__', [Security.SecurityElement]::Escape($user))\n"
        f"Register-ScheduledTask -TaskName {_quoted(TASK_NAME)} -Xml $xml -Force | Out-Null\n"
    )


def _run(command: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=powershell_env())


def autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        result = _run([str(_system32() / "schtasks.exe"), "/Query", "/TN", TASK_NAME, "/XML"])
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and b"<Enabled>false</Enabled>" not in result.stdout.replace(b"\0", b"")


def set_autostart(enabled: bool) -> None:
    if os.name != "nt":
        raise OSError("Disponível apenas no Windows.")
    if enabled:
        script = register_script(str(Path(sys.executable).resolve()))
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        result = _run([str(powershell_path()), "-NoLogo", "-NoProfile", "-NonInteractive",
                       "-EncodedCommand", encoded])
    else:
        result = _run([str(_system32() / "schtasks.exe"), "/Delete", "/TN", TASK_NAME, "/F"])
    if result.returncode != 0 and (enabled or autostart_enabled()):
        raise OSError("O Windows não aceitou a alteração no Agendador de Tarefas.")


def trim_memory() -> None:
    """Devolve ao Windows a memória parada enquanto a janela está na bandeja."""
    if os.name != "nt":
        return
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
    kernel.SetProcessWorkingSetSize(kernel.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))


def instance_name() -> str:
    """Um nome por sessão do Windows; o close_running_app.ps1 usa o mesmo."""
    session = wintypes.DWORD(0)
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ctypes.byref(session))
    else:
        session.value = os.getuid()
    return f"CallasOptimizer.Instance.{session.value}"


def notify_running(name: str, message: str) -> bool:
    """Entrega o pedido ao Callas já aberto. False quando não há nenhum."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write((message + "\n").encode("ascii"))
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


class InstanceServer(QObject):
    show_requested = Signal()
    quit_requested = Signal()

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        QLocalServer.removeServer(name)
        self.listening = self.server.listen(name)
        self.server.newConnection.connect(self._accept)

    def _accept(self):
        while socket := self.server.nextPendingConnection():
            socket.readyRead.connect(lambda item=socket: self._read(item))
            socket.disconnected.connect(lambda item=socket: (self._read(item), item.deleteLater()))
            self._read(socket)

    def _read(self, socket):
        while socket.canReadLine():
            message = bytes(socket.readLine()).strip()
            if message == b"show":
                self.show_requested.emit()
            elif message == b"quit":
                self.quit_requested.emit()
