import ctypes
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hardware_temperatures as sensors


class HardwareTemperatureTest(unittest.TestCase):
    def test_cpu_and_disk_reads_keep_present_sensor_when_the_other_is_missing(self):
        with patch.object(sensors, "powershell_path", return_value=Path("powershell.exe")), \
                patch.object(sensors, "powershell_env", return_value={}), \
                patch.object(sensors.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, '{"cpu": 58.5, "disk": null}')
            self.assertEqual(sensors._cpu_and_disk(), (58.5, None))
            run.return_value = subprocess.CompletedProcess([], 0, '{"cpu": 0, "disk": 35}')
            self.assertEqual(sensors._cpu_and_disk(), (None, 35))
            run.side_effect = subprocess.TimeoutExpired("powershell", 10)
            self.assertEqual(sensors._cpu_and_disk(), (None, None))

    def test_gpu_failure_does_not_discard_cpu_temperature(self):
        with patch.object(sensors.os, "name", "nt"), \
                patch.object(sensors, "_cpu_and_disk", return_value=(59.0, 35.0)), \
                patch.object(sensors, "_gpu_temperature", side_effect=OSError):
            self.assertEqual(sensors.read_temperatures((1, 2, 0)), (59.0, None, 35.0))

    def test_gpu_temperature_uses_active_adapter_and_converts_tenths_of_a_degree(self):
        def open_adapter(pointer):
            opened = ctypes.cast(pointer, ctypes.POINTER(sensors._OpenAdapter)).contents
            self.assertEqual((opened.low, opened.high), (0x1234, 7))
            opened.handle = 21
            return 0

        def query_adapter(pointer):
            query = ctypes.cast(pointer, ctypes.POINTER(sensors._QueryAdapter)).contents
            self.assertEqual((query.handle, query.kind, query.size), (21, 62, 64))
            data = ctypes.cast(query.data, ctypes.POINTER(sensors._AdapterPerformance)).contents
            self.assertEqual(data.physical_index, 3)
            data.temperature = 642
            return 0

        graphics = SimpleNamespace(D3DKMTOpenAdapterFromLuid=Mock(side_effect=open_adapter),
                                   D3DKMTQueryAdapterInfo=Mock(side_effect=query_adapter),
                                   D3DKMTCloseAdapter=Mock())
        with patch.object(sensors.ctypes, "WinDLL", return_value=graphics, create=True):
            self.assertEqual(sensors._gpu_temperature((0x1234, 7, 3)), 64.2)
        graphics.D3DKMTCloseAdapter.assert_called_once()
