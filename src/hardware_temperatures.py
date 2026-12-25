"""Leituras opcionais de temperatura pelo Windows e pelos drivers instalados."""
from __future__ import annotations

import ctypes
import json
import math
import os
import subprocess
import time

from extra_installers import powershell_env, powershell_path


# Consulte apenas sensores de CPU identificados. Zonas ACPI genéricas
# podem medir a placa-mãe ou outra parte do computador.
_SENSOR_QUERY = r"""
$cpu = $null
$disk = $null
foreach ($namespace in @('root/LibreHardwareMonitor', 'root/OpenHardwareMonitor')) {
    try {
    $sensors = @(Get-CimInstance -Namespace $namespace -ClassName Sensor -Filter "SensorType = 'Temperature'" -OperationTimeoutSec 3 -ErrorAction Stop |
        Where-Object { $_.Identifier -match '^/(intelcpu|amdcpu|cpu)/' -and $_.Value -gt 0 -and $_.Value -le 150 })
    $package = @($sensors | Where-Object { $_.Name -match 'package|tctl|tdie|cpu die' })
    if ($package.Count) { $sensors = $package }
    $cpu = ($sensors | Measure-Object -Property Value -Maximum).Maximum
    if ($null -ne $cpu) { break }
    } catch {}
}
if ($null -eq $cpu) {
    try {
        $zones = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -OperationTimeoutSec 3 -ErrorAction Stop
        $cpu = ($zones |
            Where-Object { $_.InstanceName -match '(^|[\\._])CPU(Z|T|[0-9]+)?([\\._]|$)' } |
            ForEach-Object { $_.CurrentTemperature / 10.0 - 273.15 } |
            Where-Object { $_ -gt 0 -and $_ -le 150 } |
            Measure-Object -Maximum).Maximum
    } catch {}
}
try {
    $drive = if ($env:SystemDrive -match '^[a-zA-Z]:$') { $env:SystemDrive[0] } else { 'C' }
    $number = @(Get-Partition -DriveLetter $drive -ErrorAction Stop | Select-Object -ExpandProperty DiskNumber -Unique)
    if ($number.Count -eq 1) {
        $disk = (Get-Disk -Number $number[0] -ErrorAction Stop | Get-StorageReliabilityCounter -ErrorAction Stop).Temperature
    }
} catch {}
@{ cpu = $cpu; disk = $disk } | ConvertTo-Json -Compress
"""


class _OpenAdapter(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_int32), ("handle", ctypes.c_uint32)]


class _QueryAdapter(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_uint32), ("kind", ctypes.c_int32),
                ("data", ctypes.c_void_p), ("size", ctypes.c_uint32)]


class _AdapterPerformance(ctypes.Structure):
    _fields_ = [("physical_index", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in (
            "memory_frequency", "max_memory_frequency", "max_memory_frequency_oc", "memory_bandwidth", "pcie_bandwidth",
        )
    ] + [("fan", ctypes.c_uint32), ("power", ctypes.c_uint32),
         ("temperature", ctypes.c_uint32), ("power_state_override", ctypes.c_ubyte)]


def _valid_temperature(value: object) -> float | None:
    if type(value) in (int, float) and 0 < value <= 150 and math.isfinite(value):
        return float(value)
    return None


def _gpu_temperature(adapter: tuple[int, int, int]) -> float | None:
    try:
        gdi = ctypes.WinDLL("gdi32.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        open_adapter = gdi.D3DKMTOpenAdapterFromLuid
        query_adapter = gdi.D3DKMTQueryAdapterInfo
        close_adapter = gdi.D3DKMTCloseAdapter
    except (OSError, AttributeError):
        return None
    open_adapter.argtypes = [ctypes.POINTER(_OpenAdapter)]
    query_adapter.argtypes = [ctypes.POINTER(_QueryAdapter)]
    close_adapter.argtypes = [ctypes.POINTER(ctypes.c_uint32)]
    low, high, physical_index = adapter
    opened = _OpenAdapter(low, high)
    if open_adapter(ctypes.byref(opened)) != 0:
        return None
    try:
        data = _AdapterPerformance(physical_index=physical_index)
        query = _QueryAdapter(opened.handle, 62, ctypes.addressof(data), ctypes.sizeof(data))  # ADAPTERPERFDATA
        if query_adapter(ctypes.byref(query)) == 0:
            return _valid_temperature(data.temperature / 10)
        return None
    finally:
        close_adapter(ctypes.byref(ctypes.c_uint32(opened.handle)))


def _cpu_and_disk() -> tuple[float | None, float | None]:
    try:
        result = subprocess.run(
            [str(powershell_path()), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _SENSOR_QUERY],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=powershell_env(), timeout=25,
        )
        values = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None
    if not isinstance(values, dict):
        return None, None
    return _valid_temperature(values.get("cpu")), _valid_temperature(values.get("disk"))


# Sem sensor de CPU, repetir a consulta a cada poucos segundos só gasta processador:
# cada leitura abre um PowerShell. Guarda o disco e tenta de novo depois do intervalo.
_RETRY_WITHOUT_CPU_SENSOR = 60.0
_retry_after = 0.0
_last_disk: float | None = None


def _cpu_and_disk_throttled() -> tuple[float | None, float | None]:
    global _retry_after, _last_disk
    if time.monotonic() < _retry_after:
        return None, _last_disk
    cpu, disk = _cpu_and_disk()
    _last_disk = disk
    _retry_after = time.monotonic() + _RETRY_WITHOUT_CPU_SENSOR if cpu is None else 0.0
    return cpu, disk


def read_temperatures(adapter: tuple[int, int, int] | None) -> tuple[float | None, float | None, float | None]:
    if os.name != "nt":
        return None, None, None
    cpu, disk = _cpu_and_disk_throttled()
    try:
        gpu = _gpu_temperature(adapter) if adapter is not None else None
    except (OSError, ValueError, OverflowError):
        gpu = None
    return cpu, gpu, disk
