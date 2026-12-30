"""Preparação da conexão remota no Windows: pasta protegida, downloads, cabo USB, firewall e ligar pela rede.

O Callas roda como administrador. Por isso a chave, os celulares pareados e os programas baixados (FFmpeg e adb)
ficam numa pasta em ProgramData que só administradores gravam, e todo programa baixado é conferido por SHA-256.
"""
from __future__ import annotations

import base64
import contextlib
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from extra_installers import powershell_env, powershell_path
from remote_service import APP_FOLDER, APP_URL

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FOLDER_NAME = "CallasOptimizerRemoto"
FIREWALL_RULE = "Callas Optimizer - Conexao remota"
APP_NAME = "io.github.callas157.remoto"
# Versões fixas, com o SHA-256 dos manifestos do WinGet (Gyan.FFmpeg.Essentials e Google.PlatformTools).
FFMPEG_URL = "https://github.com/GyanD/codexffmpeg/releases/download/8.1.1/ffmpeg-8.1.1-essentials_build.zip"
FFMPEG_SHA256 = "6f58ce889f59c311410f7d2b18895b33c03456463486f3b1ebc93d97a0f54541"
FFMPEG_MEMBER = "ffmpeg-8.1.1-essentials_build/bin/ffmpeg.exe"
FFMPEG_EXE_SHA256 = "228d7a8556258de907fdb55f36850078ebc7680b84ec30d84ea02e99bec1d1eb"
ADB_URL = "https://dl.google.com/android/repository/platform-tools_r37.0.3-win.zip"
ADB_SHA256 = "89d108360a3bf2924d3bea837239edaccc22fd6ff5befd3787c4348a9fe4f09d"
ADB_FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll")

REFUSALS = {
    "UPDATE_INCOMPATIBLE": "O celular tem um Callas OS com outra assinatura. Apague o aplicativo dele e tente de novo.",
    "VERSION_DOWNGRADE": "O celular já tem uma versão mais nova do Callas OS.",
    "INSUFFICIENT_STORAGE": "Falta espaço no celular.",
    "OLDER_SDK": "Este Android é antigo demais. O aplicativo precisa do Android 8 ou mais novo.",
    "USER_RESTRICTED": "O celular recusou a instalação. Desligue o Bloqueador automático dele, em Segurança e "
                       "privacidade, e tente de novo.",
    "VERIFICATION": "A proteção do celular recusou o aplicativo. Desligue o Bloqueador automático, em Segurança e "
                    "privacidade, e tente de novo.",
    "ABORTED": "A instalação foi recusada no celular. Tente de novo e aceite a pergunta que aparecer nele.",
}


def system_program(name: str) -> Path:
    """Programa de System32 pelo caminho completo: o processo é administrador e não pode depender do PATH."""
    if os.name == "nt":
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
        if 0 < length < len(buffer):
            return Path(buffer.value) / name
    return Path(r"C:\Windows\System32") / name


def run(command: list, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run([str(part) for part in command], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors="replace", timeout=timeout, creationflags=NO_WINDOW)


def powershell(script: str, timeout: float = 45) -> str:
    """Saída de um script do PowerShell. Levanta RuntimeError quando ele falha."""
    prelude = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
    encoded = base64.b64encode((prelude + script).encode("utf-16-le")).decode()
    try:
        done = subprocess.run(
            [str(powershell_path()), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=NO_WINDOW, env=powershell_env())
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("O PowerShell não respondeu.") from error
    if done.returncode:
        raise RuntimeError("O Windows não conseguiu concluir o pedido.")
    return done.stdout.strip()


def quote(value: str) -> str:
    """Texto entre aspas simples do PowerShell, que também trata as aspas curvas como aspas."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(value)) + "'"


# --- Pasta protegida ----------------------------------------------------------

def data_folder() -> Path:
    """ProgramData perguntado ao Windows: a variável de ambiente pode ser trocada por um programa sem privilégio."""
    if os.name != "nt":
        return Path(os.environ.get("ProgramData", "/var/tmp")) / FOLDER_NAME

    class Guid(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]
    program_data = Guid(0x62AB5D82, 0xFDC1, 0x4DC3, (ctypes.c_ubyte * 8)(0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D, 0x97))
    shell = ctypes.WinDLL("shell32")
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(Guid), ctypes.c_uint32, ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_void_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.argtypes, free.restype = [ctypes.c_void_p], None
    found = ctypes.c_void_p()
    try:
        if shell.SHGetKnownFolderPath(ctypes.byref(program_data), 0, None, ctypes.byref(found)):
            return Path(r"C:\ProgramData") / FOLDER_NAME
        return Path(ctypes.wstring_at(found.value)) / FOLDER_NAME
    finally:
        free(found)


# Dono: Administradores. Sem herança. Acesso total só para Administradores e Sistema.
FOLDER_SDDL = "O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)"


def create_protected(folder: Path):
    """Cria a pasta já fechada, de uma vez: não há instante em que outro usuário possa escrever nela."""

    class Attributes(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    convert.restype = ctypes.c_int
    create = kernel.CreateDirectoryW
    create.argtypes, create.restype = [ctypes.c_wchar_p, ctypes.POINTER(Attributes)], ctypes.c_int
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    if not convert(FOLDER_SDDL, 1, ctypes.byref(descriptor), None):
        raise RuntimeError("Não consegui proteger a pasta da conexão remota.")
    try:
        attributes = Attributes(ctypes.sizeof(Attributes), descriptor, False)
        if not create(str(folder), ctypes.byref(attributes)):
            raise RuntimeError("Não consegui criar a pasta protegida da conexão remota.")
    finally:
        kernel.LocalFree(descriptor)


def protected_sddl(sddl: str) -> bool:
    """O dono é administrador, não há herança e só Administradores e Sistema têm acesso."""
    match = re.fullmatch(r"O:(BA|SY)(?:G:[A-Z0-9-]+)?D:([A-Z]*)((?:\([^()]*\))+)", sddl.strip())
    if not match or "P" not in match[2]:
        return False
    return all(ace.split(";")[0] == "A" and ace.split(";")[-1] in ("BA", "SY")
               for ace in re.findall(r"\(([^()]*)\)", match[3]))


def secure_folder(folder: Path | None = None) -> Path:
    """A pasta que só administradores e o sistema gravam.

    Qualquer usuário pode criar uma pasta em ProgramData. Se ela já existe sem a proteção certa, alguém a preparou
    antes: nada dela é usado nem apagado (apagar como administrador uma árvore de outro é arriscado); ela só é posta
    de lado, com outro nome. Se não der para conferir, é erro: a pasta fica como está.
    """
    folder = folder or data_folder()
    if os.name != "nt":
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    if os.path.lexists(folder):
        if _trusted(folder):
            return folder
        try:
            os.rename(folder, folder.with_name(f"{folder.name}.recusada-{os.urandom(6).hex()}"))
        except OSError as error:
            raise RuntimeError("A pasta da conexão remota em ProgramData não é segura e não pude afastá-la.") from error
    create_protected(folder)
    return folder


class _FileInformation(ctypes.Structure):
    _fields_ = [("attributes", ctypes.c_uint32), ("times", ctypes.c_uint32 * 6), ("volume", ctypes.c_uint32),
                ("size_high", ctypes.c_uint32), ("size_low", ctypes.c_uint32), ("links", ctypes.c_uint32),
                ("index_high", ctypes.c_uint32), ("index_low", ctypes.c_uint32)]


def _trusted(folder: Path) -> bool:
    """Confere o tipo e a proteção pelo mesmo identificador aberto: trocar a pasta no meio não engana.

    Levanta RuntimeError quando não dá para conferir.
    """
    failed = RuntimeError("Não consegui conferir a proteção da pasta da conexão remota.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                          ctypes.c_uint32, ctypes.c_void_p]
    open_file.restype = ctypes.c_void_p
    kernel.GetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.POINTER(_FileInformation)]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    security = advapi.GetSecurityInfo
    security.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    security.restype = ctypes.c_uint32
    to_text = advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW
    to_text.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
                        ctypes.c_void_p]
    # READ_CONTROL | FILE_READ_ATTRIBUTES, abrindo o próprio atalho quando for um (OPEN_REPARSE_POINT)
    handle = open_file(str(folder), 0x00020080, 0x7, None, 3, 0x02200000, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise failed
    try:
        facts = _FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(facts)):
            raise failed
        if facts.attributes & 0x400 or not facts.attributes & 0x10:  # atalho, ou não é pasta
            return False
        descriptor, text = ctypes.c_void_p(), ctypes.c_void_p()
        if security(handle, 1, 0x5, None, None, None, None, ctypes.byref(descriptor)):  # dono e permissões
            raise failed
        try:
            if not to_text(descriptor, 1, 0x5, ctypes.byref(text), None):
                raise failed
            try:
                return protected_sddl(ctypes.wstring_at(text.value))
            finally:
                kernel.LocalFree(text)
        finally:
            kernel.LocalFree(descriptor)
    finally:
        kernel.CloseHandle(handle)


def clear_leftovers(folder: Path):
    """Downloads interrompidos por o Callas ter fechado no meio."""
    for pattern in ("baixando-*", "apk-*"):
        for path in folder.glob(pattern):
            shutil.rmtree(path, ignore_errors=True)


# --- Downloads ----------------------------------------------------------------

def download(address: str, place: Path, limit: int, digest: str = "", progress=lambda percent: None):
    check, seen = hashlib.sha256(), 0
    request = urllib.request.Request(address, headers={"User-Agent": "CallasOptimizer"})
    with urllib.request.urlopen(request, timeout=30) as answer, place.open("wb") as out:
        if not answer.geturl().startswith("https://"):
            raise RuntimeError("O download saiu da conexão segura.")
        total = int(answer.headers.get("Content-Length") or 0)
        while piece := answer.read(1 << 16):
            seen += len(piece)
            if seen > limit:
                raise RuntimeError("O download veio maior que o esperado.")
            check.update(piece)
            out.write(piece)
            if total:
                progress(min(99, seen * 100 // total))
    if digest and check.hexdigest() != digest:
        raise RuntimeError("O download veio diferente do original. Tente de novo.")


def extract(archive: Path, members: dict[str, str], target: Path):
    """Tira só os arquivos pedidos do zip: nome no zip -> nome na pasta."""
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as package:
        for member, name in members.items():
            temporary = target / (name + ".novo")
            with package.open(member) as source, temporary.open("wb") as out:
                shutil.copyfileobj(source, out)
            os.replace(temporary, target / name)


def ffmpeg_path(folder: Path) -> Path:
    return folder / "ffmpeg-8.1.1" / "ffmpeg.exe"


def file_digest(path: Path) -> str:
    check = hashlib.sha256()
    with path.open("rb") as source:
        while piece := source.read(1 << 20):
            check.update(piece)
    return check.hexdigest()


def install_ffmpeg(folder: Path, progress=lambda percent: None) -> Path:
    program = ffmpeg_path(folder)
    if program.is_file() and file_digest(program) == FFMPEG_EXE_SHA256:
        return program
    with tempfile.TemporaryDirectory(prefix="baixando-", dir=folder) as scratch:
        package = Path(scratch) / "ffmpeg.zip"
        download(FFMPEG_URL, package, 250 * 1024 * 1024, FFMPEG_SHA256, progress)
        extract(package, {FFMPEG_MEMBER: "ffmpeg.exe"}, program.parent)
    return program


def adb_path(folder: Path) -> Path:
    return folder / "adb-37.0.3" / "adb.exe"


def install_adb(folder: Path) -> Path:
    """Guarda o zip do Google e tira os programas dele a cada uso, depois de conferir o zip de novo."""
    program = adb_path(folder)
    package = program.parent / "platform-tools.zip"
    if not package.is_file() or file_digest(package) != ADB_SHA256:
        with tempfile.TemporaryDirectory(prefix="baixando-", dir=folder) as scratch:
            new = Path(scratch) / "adb.zip"
            download(ADB_URL, new, 60 * 1024 * 1024, ADB_SHA256)
            program.parent.mkdir(exist_ok=True)
            os.replace(new, package)
    try:
        extract(package, {"platform-tools/" + name: name for name in ADB_FILES}, program.parent)
    except PermissionError:
        if not adb_running():  # com o servidor do adb aberto, o programa já em uso não pode ser trocado
            raise
    return program


def download_apk(place: Path):
    """O mesmo APK que o Linux usa, conferido pela ficha publicada ao lado dele."""
    sheet = place.with_name("versao.json")
    download(APP_FOLDER + "versao.json", sheet, 16 * 1024)
    digest = str(json.loads(sheet.read_text(encoding="utf-8")).get("sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RuntimeError("A ficha do aplicativo veio inválida. Tente de novo.")
    download(APP_URL, place, 100 * 1024 * 1024, digest)


# --- O aplicativo pelo cabo USB -----------------------------------------------

def adb_running() -> bool:
    with socket.socket() as link:
        link.settimeout(1)
        return link.connect_ex(("127.0.0.1", 5037)) == 0


def adb(program: Path, *arguments: str, wait: float = 20) -> tuple[int, str]:
    try:
        done = run([program, *arguments], wait)
    except subprocess.TimeoutExpired:
        return 1, "timeout"
    return done.returncode, done.stdout + done.stderr


def cable_phones(text: str) -> list[tuple[str, str, str]]:
    """(série, estado, modelo) do que 'adb devices -l' achou pelo cabo, sem emuladores nem Wi-Fi."""
    found = []
    for line in text.splitlines():
        match = re.match(r"(\S+)\s+(device|unauthorized|authorizing|connecting|offline)\b(.*)", line)
        if match and not match[1].startswith(("emulator-", "adb-")) and ":" not in match[1]:
            model = re.search(r" model:(\S+)", line)
            found.append((match[1], match[2], model[1].replace("_", " ") if model else ""))
    return found


def cable_phone(program: Path, patience: float = 60) -> tuple[str, str]:
    """Espera enquanto a pessoa responde a pergunta que o celular faz."""
    end, quiet = time.monotonic() + patience, time.monotonic() + min(patience, 10)
    while True:
        code, text = adb(program, "devices", "-l")
        if code:
            raise RuntimeError("A ferramenta do cabo USB não abriu. Tente de novo.")
        found = cable_phones(text)
        if len(found) > 1:
            raise RuntimeError("Há mais de um celular no cabo. Deixe só um e tente de novo.")
        state = found[0][1] if found else ""
        if state == "device":
            return found[0][0], found[0][2]
        if time.monotonic() >= (end if state else quiet):
            break
        time.sleep(1)
    if state in ("unauthorized", "authorizing"):
        raise RuntimeError("Falta a sua permissão. Desbloqueie o celular, toque em Permitir na pergunta sobre a "
                           "depuração USB e tente de novo.")
    if state:
        raise RuntimeError("O celular não respondeu. Tire o cabo, coloque de novo e tente outra vez.")
    raise RuntimeError("Nenhum celular encontrado no cabo. Confira se a Depuração USB está ligada e se o cabo também "
                       "passa dados (alguns só carregam). Se continuar, instale o driver USB do fabricante do celular.")


def install_by_cable(folder: Path) -> str:
    program, before = install_adb(folder), adb_running()
    try:
        serial, model = cable_phone(program)
        with tempfile.TemporaryDirectory(prefix="apk-", dir=folder) as scratch:
            package = Path(scratch) / "callas-os.apk"
            download_apk(package)
            code, text = adb(program, "-s", serial, "install", "-r", str(package), wait=180)
        if code or "Success" not in text:
            reason = re.search(r"INSTALL_[A-Z_]+", text)
            raise RuntimeError(next(
                (words for name, words in REFUSALS.items() if reason and name in reason[0]),
                "O celular não aceitou a instalação" + (f" ({reason[0]})." if reason else
                                                       ". Confira o cabo e tente de novo.")))
        adb(program, "-s", serial, "shell", "am", "start", "-n", APP_NAME + "/.Principal")  # pronto para ler o código
        return model
    finally:
        if not before:
            adb(program, "kill-server")


# --- Firewall -----------------------------------------------------------------

def firewall(allow: bool):
    """Deixa o celular falar direto com o Callas na rede de casa. Sem a regra, a conversa passa por um retransmissor."""
    netsh = system_program("netsh.exe")
    run([netsh, "advfirewall", "firewall", "delete", "rule", f"name={FIREWALL_RULE}"])
    if allow and run([netsh, "advfirewall", "firewall", "add", "rule", f"name={FIREWALL_RULE}", "dir=in",
                      "action=allow", "protocol=udp", f"program={Path(sys.executable).resolve()}"]).returncode:
        raise RuntimeError("Não consegui liberar o Callas no firewall do Windows.")


# --- A placa de rede ----------------------------------------------------------

CARD_SCRIPT = """
$routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
    Sort-Object @{e={$_.RouteMetric + $_.InterfaceMetric}})
$physical = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')
$card = $null
foreach ($route in $routes) {
    $card = $physical | Where-Object ifIndex -eq $route.ifIndex | Select-Object -First 1
    if ($card) { break }
}
if (-not $card) { $card = $physical | Select-Object -First 1 }
if (-not $card) { return }
$ip = Get-NetIPAddress -InterfaceIndex $card.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Select-Object -First 1
$power = Get-NetAdapterPowerManagement -Name $card.Name -ErrorAction SilentlyContinue
@{ placa = $card.Name; descricao = $card.InterfaceDescription; mac = $card.MacAddress
   cabo = [bool]($card.PhysicalMediaType -eq '802.3'); ip = "$($ip.IPAddress)"; prefixo = [int]$ip.PrefixLength
   liga = [bool]("$($power.WakeOnMagicPacket)" -eq 'Enabled') } | ConvertTo-Json -Compress
"""


def broadcast(address: str, prefix: int) -> str:
    """Endereço que alcança todos na rede de casa."""
    try:
        number = int.from_bytes(socket.inet_aton(address), "big")
    except OSError:
        return ""
    if not 0 < prefix <= 32:
        return ""
    return socket.inet_ntoa((number | (0xFFFFFFFF >> prefix)).to_bytes(4, "big"))


def parse_card(text: str) -> dict:
    try:
        card = json.loads(text)
        mac = str(card["mac"]).replace("-", ":").upper()
    except (ValueError, KeyError, TypeError):
        return {}
    if not re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", mac):
        return {}
    return {"placa": card.get("placa", ""), "descricao": card.get("descricao", ""), "mac": mac,
            "cabo": bool(card.get("cabo")), "liga": bool(card.get("liga")),
            "rede": broadcast(card.get("ip", ""), card.get("prefixo") or 0)}


_card: tuple[float, dict] = (0.0, {})


def network_card(fresh: bool = False) -> dict:
    """A placa que vai para a internet. Guardada por um minuto: o celular pergunta várias vezes."""
    global _card
    if not fresh and _card[0] and time.monotonic() - _card[0] < 60:
        return _card[1]
    try:
        found = parse_card(powershell(CARD_SCRIPT))
    except RuntimeError:
        found = {}
    _card = time.monotonic(), found  # vazio também é guardado
    return found


# --- Ligar pela rede ------------------------------------------------------------

FAST_STARTUP = r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power"


def set_waking(card: dict, on: bool, previous_fast_startup: int | None) -> int | None:
    """A placa passa a esperar o sinal com o computador desligado.

    A Inicialização rápida do Windows deixa a placa dormindo em muitos computadores; ela é desligada junto, e o valor
    de antes é devolvido para ser restaurado quando a pessoa desligar a opção.
    """
    if not card.get("cabo"):
        raise RuntimeError("O computador está no Wi-Fi. Para ligar à distância ele precisa estar no cabo de rede.")
    name, description = quote(card["placa"]), quote(card["descricao"])
    state = "Enabled" if on else "Disabled"
    powershell(f"Set-NetAdapterPowerManagement -Name {name} -WakeOnMagicPacket {state} -NoRestart")
    with contextlib.suppress(RuntimeError):  # placas que não listam o dispositivo no powercfg
        powershell(f"& {quote(system_program('powercfg.exe'))} "
                   f"{'/deviceenablewake' if on else '/devicedisablewake'} {description}; exit $LASTEXITCODE")
    key = quote(FAST_STARTUP)
    if on:
        before = powershell(f"$v=(Get-ItemProperty -LiteralPath {key}).HiberbootEnabled; "
                            "if ($null -eq $v) { 1 } else { $v }")
        powershell(f"Set-ItemProperty -LiteralPath {key} -Name HiberbootEnabled -Value 0 -Type DWord")
        return previous_fast_startup if previous_fast_startup is not None else int(before or 1)
    if previous_fast_startup is not None:
        powershell(f"Set-ItemProperty -LiteralPath {key} -Name HiberbootEnabled "
                   f"-Value {int(previous_fast_startup)} -Type DWord")
    return None


def wake_signal(packet: bytes) -> str | None:
    """Endereço que o sinal de ligar chama, ou None quando o pacote não é um sinal."""
    place = packet.find(b"\xff" * 6)
    while place >= 0:
        address = packet[place + 6:place + 12]
        if len(address) == 6 and address != b"\xff" * 6 and packet[place + 6:place + 102] == address * 16:
            return ":".join(f"{byte:02X}" for byte in address)
        place = packet.find(b"\xff" * 6, place + 1)
    return None


def hear_wake_signal(mac: str, seconds: float = 60, ports: tuple[int, ...] = (9, 7)) -> dict:
    """Com o computador ligado, vê o sinal chegar: assim se confere a Alexa sem desligar nada."""
    import select
    ears = []
    try:
        for port in ports:
            link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                link.bind(("0.0.0.0", port))
            except OSError:
                link.close()
                continue
            ears.append(link)
        if not ears:
            raise RuntimeError("Outro programa está usando a porta do sinal. Feche-o e tente de novo.")
        other, end = "", time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            for link in select.select(ears, [], [], left)[0]:
                packet, origin = link.recvfrom(2048)
                found = wake_signal(packet)
                if found == mac:
                    return {"chegou": True, "de": origin[0]}
                if found:
                    other = found
        return {"chegou": False, **({"outro": other} if other else {})}
    finally:
        for link in ears:
            link.close()
