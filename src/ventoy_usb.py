"""Prepara somente o USB autorizado com o Ventoy oficial para Windows."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.request
import zipfile

from extra_installers import NO_WINDOW, ROOT, _read_only_installer, _safe_https, official_https_opener
from windows_actions import admin, log_action, ps

SECURE_BOOT_GUIDE = "https://www.ventoy.net/en/doc_secure.html"
RELEASE_API = "https://api.github.com/repos/ventoy/Ventoy/releases/latest"
RELEASE_URL = "https://github.com/ventoy/Ventoy/releases/download"
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
MAX_ZIP = 128 * 1024 * 1024
POLICY = "VTOY_SECURE_BOOT_POLICY"
CONTROL_KEYS = ("control", "control_uefi", "control_ia32", "control_aa64", "control_mips")
VOLUME_GUID = re.compile(r"\\\\\?\\Volume\{[0-9a-f-]{36}\}\\", re.I)
EFI_PARTITION_SIZE = 32 * 1024 * 1024

# O caminho do dispositivo vem junto com o número no Get-Disk e continua válido
# depois de reparticionar, ao contrário da assinatura MBR ou do GUID GPT.
DISK_QUERY = r"""
$os = Get-Partition -DriveLetter ($env:SystemDrive.TrimEnd(':'))
if (@($os).Count -ne 1) { throw 'Disco do Windows não identificado.' }
$parts = @(Get-Partition)
$items = @(foreach ($disk in Get-Disk) {
    $layout = @($parts | Where-Object DiskNumber -eq $disk.Number)
    if ($disk.BusType -ne 'USB' -or $disk.IsBoot -or $disk.IsSystem -or
        $disk.IsReadOnly -or $disk.IsOffline -or $disk.Number -eq $os.DiskNumber -or
        @($layout | Where-Object { $_.IsBoot -or $_.IsSystem }).Count -gt 0) { continue }
    [pscustomobject]@{
        number = [int]$disk.Number
        name = [string]$disk.FriendlyName
        size = [long]$disk.Size
        identity = [string]$disk.Path
        serial = [string]$disk.SerialNumber
        partitions = @($layout | ForEach-Object {
            [pscustomobject]@{
                number = [int]$_.PartitionNumber
                size = [long]$_.Size
                letter = [string]$_.DriveLetter
                paths = @($_.AccessPaths)
            }
        })
    }
})
ConvertTo-Json -InputObject $items -Depth 5 -Compress
"""


@dataclass(frozen=True)
class VentoyRelease:
    version: str
    url: str
    size: int
    sha256: str

    @property
    def archive_root(self) -> str:
        return f"ventoy-{self.version}"


@dataclass(frozen=True)
class UsbPartition:
    number: int
    size: int
    letter: str
    volume: str


@dataclass(frozen=True)
class UsbDisk:
    number: int
    name: str
    size: int
    identity: str
    serial: str
    partitions: tuple[UsbPartition, ...]

    @property
    def fingerprint(self) -> tuple[int, str, str, int]:
        return self.number, self.identity, self.serial, self.size

    @property
    def description(self) -> str:
        letters = ", ".join(f"{item.letter}:" for item in self.partitions if item.letter)
        return f"Disco {self.number} · {self.name} · {self.size / 1024**3:.1f} GiB" + (
            f" · {letters}" if letters else "")

    def ventoy_volume(self) -> UsbPartition | None:
        data = next((item for item in self.partitions if item.number == 1 and item.volume), None)
        if any(item.number == 2 and item.size == EFI_PARTITION_SIZE for item in self.partitions):
            return data
        return None


def parse_release(metadata: dict) -> VentoyRelease:
    tag = metadata.get("tag_name")
    if (not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)
            or metadata.get("draft") is not False or metadata.get("prerelease") is not False):
        raise RuntimeError("O GitHub não retornou uma versão estável do Ventoy.")
    version = tag[1:]
    filename = f"ventoy-{version}-windows.zip"
    assets = [item for item in metadata.get("assets", []) if item.get("name") == filename]
    if len(assets) != 1:
        raise RuntimeError("Pacote Windows único do Ventoy não localizado.")
    asset = assets[0]
    expected_url = f"{RELEASE_URL}/{tag}/{filename}"
    size, digest = asset.get("size"), asset.get("digest")
    if (asset.get("browser_download_url") != expected_url or asset.get("state") != "uploaded"
            or type(size) is not int or not 0 < size <= MAX_ZIP or not isinstance(digest, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
        raise RuntimeError("Metadados inválidos ou SHA-256 ausente para o pacote Ventoy.")
    return VentoyRelease(version, expected_url, size, digest[7:])


def resolve_ventoy_release() -> VentoyRelease:
    request = urllib.request.Request(RELEASE_API, headers={"User-Agent": "CallasOptima"})
    with official_https_opener({"api.github.com"}).open(request, timeout=30) as response:
        body = response.read(256 * 1024 + 1)
    if len(body) > 256 * 1024:
        raise RuntimeError("Metadados do Ventoy excederam o limite.")
    return parse_release(json.loads(body))


def extract_ventoy_archive(archive: Path, folder: Path, release: VentoyRelease) -> Path:
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        if len(entries) > 4096 or sum(item.file_size for item in entries) > 2 * MAX_ZIP:
            raise RuntimeError("Pacote Ventoy excedeu o limite de extração.")
        seen = set()
        for item in entries:
            parts = item.filename.rstrip("/").split("/")
            key = tuple(part.casefold() for part in parts)
            if (parts[0] != release.archive_root or key in seen
                    or stat.S_ISLNK(item.external_attr >> 16)
                    or any(part in ("", ".", "..") or part.endswith((".", " "))
                           or re.search(r'[<>:"|?*\\\x00-\x1f]', part)
                           or PureWindowsPath(part).is_reserved() for part in parts)):
                raise RuntimeError("O pacote Ventoy tem um caminho de extração inválido.")
            seen.add(key)
            output = folder.joinpath(*parts)
            if item.is_dir():
                output.mkdir(parents=True, exist_ok=True)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                with package.open(item) as source, output.open("xb") as destination:
                    shutil.copyfileobj(source, destination)
    executable = folder / release.archive_root / "Ventoy2Disk.exe"
    if not executable.is_file():
        raise RuntimeError("Ventoy2Disk.exe ausente do pacote oficial.")
    return executable


def stage_ventoy(release: VentoyRelease, folder: Path, report) -> Path:
    archive = folder / "ventoy.zip"
    request = urllib.request.Request(release.url, headers={"User-Agent": "CallasOptima"})
    digest = hashlib.sha256()
    size = 0
    previous = -1
    with official_https_opener(DOWNLOAD_HOSTS).open(request, timeout=45) as response, archive.open("xb") as output:
        if not _safe_https(response.geturl(), DOWNLOAD_HOSTS):
            raise RuntimeError("Download do Ventoy redirecionado para endereço inesperado.")
        while block := response.read(256 * 1024):
            size += len(block)
            if size > release.size:
                raise RuntimeError("Pacote Ventoy excedeu o tamanho publicado.")
            output.write(block)
            digest.update(block)
            percent = size * 52 // release.size
            if percent > previous:
                report(f"Baixando Ventoy {release.version}…", percent)
                previous = percent
    if size != release.size or digest.hexdigest() != release.sha256:
        raise RuntimeError("O pacote Ventoy recebido não corresponde ao SHA-256 oficial.")
    report("Pacote conferido. Preparando os arquivos…", 53)
    return extract_ventoy_archive(archive, folder, release)


def list_usb_disks() -> list[UsbDisk]:
    rows = json.loads(ps(DISK_QUERY, timeout=20))
    result = []
    for row in rows:
        identity = row["identity"].strip().casefold()
        if not identity or row["number"] < 0 or row["size"] <= 0:
            continue
        partitions = tuple(
            UsbPartition(item["number"], item["size"],
                         item["letter"] if re.fullmatch(r"[A-Z]", item["letter"]) else "",
                         next((path for path in item["paths"]
                               if isinstance(path, str) and VOLUME_GUID.fullmatch(path)), ""))
            for item in row["partitions"]
        )
        name = " ".join(row["name"].split()) or "Dispositivo USB"
        result.append(UsbDisk(row["number"], name, row["size"],
                              identity, row["serial"].strip().casefold(), partitions))
    counts = {}
    for disk in result:
        counts[disk.identity] = counts.get(disk.identity, 0) + 1
    return sorted((disk for disk in result if counts[disk.identity] == 1), key=lambda disk: disk.number)


def require_same_usb(target: UsbDisk) -> UsbDisk:
    match = [disk for disk in list_usb_disks() if disk.fingerprint == target.fingerprint]
    if len(match) != 1:
        raise RuntimeError("O pendrive selecionado mudou, foi desconectado ou está indisponível.")
    return match[0]


@contextmanager
def _ventoy_operation():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, True, r"Global\CallasOptimaVentoyUsb")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        if error == 183:  # ERROR_ALREADY_EXISTS
            raise RuntimeError("Já existe uma operação do Ventoy em andamento.")
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


def _reject_redirected_path(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise RuntimeError("A configuração do Ventoy aponta para outro local.")


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Chave JSON repetida.")
        result[key] = value
    return result


def _policy_document(volume: Path) -> tuple[Path, dict]:
    path = volume / "ventoy" / "ventoy.json"
    _reject_redirected_path(path.parent)
    _reject_redirected_path(path)
    try:
        with path.open("rb") as stream:
            raw = stream.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Arquivo de configuração grande demais.")
        doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    except FileNotFoundError:
        doc = {}
    except ValueError as exc:
        raise RuntimeError("Revise o arquivo ventoy/ventoy.json antes de aplicar Secure Boot.") from exc
    if not isinstance(doc, dict):
        raise RuntimeError("O conteúdo de ventoy/ventoy.json precisa ser um objeto JSON.")
    for key in CONTROL_KEYS:
        if key != "control" and key not in doc:
            continue
        controls = doc.get(key, [])
        if not isinstance(controls, list) or any(not isinstance(item, dict) for item in controls):
            raise RuntimeError(f"A seção {key} de ventoy/ventoy.json é inválida.")
        preserved = [{k: v for k, v in item.items() if k != POLICY} for item in controls]
        doc[key] = [item for item in preserved if item] + [{POLICY: "1"}]
    return path, doc


def write_secure_boot_policy(volume: Path) -> None:
    path, doc = _policy_document(volume)
    path.parent.mkdir(exist_ok=True)
    _reject_redirected_path(path.parent)
    _reject_redirected_path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     dir=path.parent, prefix=".callas-", delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(doc, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        _reject_redirected_path(path.parent)
        _reject_redirected_path(path)
        staged.replace(path)
        if json.loads(path.read_text(encoding="utf-8")) != doc:
            raise RuntimeError("Não foi possível confirmar a política de Secure Boot no pendrive.")
    finally:
        staged.unlink(missing_ok=True)


def _cli_args(executable: Path, target: UsbDisk, *, update: bool, secure_boot: bool) -> list[str]:
    args = [str(executable), "VTOYCLI", "/U" if update else "/I", f"/PhyDrive:{target.number}"]
    if not update:
        args.append("/GPT")
    if not secure_boot:
        args.append("/NOSB")
    return args


def _run_ventoy(executable: Path, target: UsbDisk, *, update: bool, secure_boot: bool, report) -> None:
    report("Atualizando o Ventoy no pendrive…" if update else "Gravando o Ventoy no pendrive…", 55)
    cwd = executable.parent
    args = _cli_args(executable, target, update=update, secure_boot=secure_boot)
    for name in ("cli_done.txt", "cli_percent.txt", "cli_log.txt"):
        (cwd / name).unlink(missing_ok=True)
    try:
        with _read_only_installer(executable):
            require_same_usb(target)
            with subprocess.Popen(args, cwd=cwd, shell=False, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=NO_WINDOW) as process:
                previous = 55
                while True:
                    try:
                        code = process.wait(timeout=0.3)
                        break
                    except subprocess.TimeoutExpired:
                        try:
                            current = int((cwd / "cli_percent.txt").read_text(encoding="ascii").strip())
                        except (OSError, ValueError):
                            continue
                        percent = 55 + current * 41 // 100
                        if 0 <= current <= 100 and percent > previous:
                            report("Gravando os arquivos do Ventoy…", percent)
                            previous = percent
        try:
            marker = (cwd / "cli_done.txt").read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            marker = ""
        if code != 0 or marker != "0":
            raise RuntimeError(f"O Ventoy não confirmou a operação (código {code}). Consulte Registros.")
    finally:
        try:
            with (cwd / "cli_log.txt").open("rb") as stream:
                stream.seek(max(0, os.fstat(stream.fileno()).st_size - 8192))
                log_action("ventoy-cli", stream.read().decode("mbcs", errors="replace"))
        except (OSError, LookupError):
            pass


def _wait_ventoy_volume(target: UsbDisk) -> UsbPartition:
    for attempt in range(12):
        try:
            volume = require_same_usb(target).ventoy_volume()
        except RuntimeError:
            volume = None
        if volume:
            return volume
        if attempt != 11:
            time.sleep(0.5)
    raise RuntimeError("O Ventoy terminou, mas o Windows não confirmou o volume do pendrive selecionado.")


def prepare_ventoy_usb(target: UsbDisk, *, update: bool, secure_boot: bool, report) -> str:
    if os.name != "nt" or not admin():
        raise PermissionError("Abra o Callas com permissão de administrador para preparar o pendrive.")
    with _ventoy_operation():
        current = require_same_usb(target)
        if update:
            volume = current.ventoy_volume()
            if not volume:
                raise RuntimeError("A estrutura do Ventoy não foi encontrada no pendrive selecionado.")
            if secure_boot:
                _policy_document(Path(volume.volume))
        report("Consultando a última versão estável do Ventoy…", 0)
        release = resolve_ventoy_release()
        ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="ventoy-", dir=ROOT, ignore_cleanup_errors=True) as work:
            executable = stage_ventoy(release, Path(work), report)
            _run_ventoy(executable, target, update=update, secure_boot=secure_boot, report=report)
        report("Conferindo o pendrive…", 97)
        volume = _wait_ventoy_volume(target)
        if secure_boot:
            try:
                write_secure_boot_policy(Path(volume.volume))
            except (OSError, ValueError, RuntimeError) as exc:
                raise RuntimeError(f"Ventoy gravado. A política de Secure Boot ficou pendente. {exc}") from exc
        location = f" ({volume.letter}:)" if volume.letter else ""
        message = f"Ventoy {release.version} {'atualizado' if update else 'gravado'}{location}."
        if secure_boot:
            message += " Preparado para Secure Boot. Cadastre o certificado no primeiro boot se solicitado."
        return message
