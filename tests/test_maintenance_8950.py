"""Regressões corrigidas na v8.9.50."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import extra_installers as installers
import hardware_temperatures as sensors
import windows_actions as actions

POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


class StaticNamesTest(unittest.TestCase):
    def test_sources_have_no_undefined_names(self):
        try:
            import pyflakes  # noqa: F401
        except ImportError:
            self.skipTest("pyflakes indisponível")
        result = subprocess.run([sys.executable, "-m", "pyflakes", str(ROOT / "src")],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class WingetExitTest(unittest.TestCase):
    def test_known_codes(self):
        self.assertIsNone(installers._check_winget_exit(0, "wemod"))
        self.assertIn("já está instalado", installers._check_winget_exit(-1978335189, "wemod"))
        self.assertIn("Reinicie", installers._check_winget_exit(0x8A150109, "wemod"))
        for code, message in ((0x8A150101, "aberto"), (0x8A150011, "hash"), (0x8A150999, "8A150999")):
            with self.subTest(code=code), self.assertRaisesRegex(RuntimeError, message):
                installers._check_winget_exit(code, "wemod")


class TemperatureThrottleTest(unittest.TestCase):
    def test_missing_cpu_sensor_reduces_queries_but_keeps_disk_and_gpu(self):
        with patch.object(sensors.os, "name", "nt"), \
                patch.object(sensors, "_retry_after", 0.0), patch.object(sensors, "_last_disk", None), \
                patch.object(sensors.time, "monotonic", return_value=100.0) as clock, \
                patch.object(sensors, "_gpu_temperature", return_value=50.0), \
                patch.object(sensors, "_cpu_and_disk", return_value=(None, 35.0)) as query:
            self.assertEqual(sensors.read_temperatures((1, 2, 0)), (None, 50.0, 35.0))
            clock.return_value = 130.0
            self.assertEqual(sensors.read_temperatures((1, 2, 0)), (None, 50.0, 35.0))
            query.assert_called_once()
            clock.return_value = 161.0
            query.return_value = (60.0, 36.0)
            self.assertEqual(sensors.read_temperatures((1, 2, 0)), (60.0, 50.0, 36.0))
            sensors.read_temperatures((1, 2, 0))
            self.assertEqual(query.call_count, 3)


class WorkFilesTest(unittest.TestCase):
    def test_trims_logs_and_removes_only_old_work_files(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(actions, "HOME", Path(folder)):
            home = Path(folder)
            log = home / "acoes.log"
            log.write_bytes(b"linha antiga\n" * 100_000 + "última linha\n".encode())
            small = home / "limpeza.log"
            small.write_text("pequeno\n", encoding="utf-8")
            old = [home / f"acao-{'a' * 32}.json", home / f"updater-{'b' * 32}.status"]
            kept = [home / "actions_backup.json", home / f"acao-{'c' * 32}.json"]
            for path in (*old, *kept):
                path.write_text("{}", encoding="utf-8")
            past = time.time() - 2 * actions.WORK_FILE_MAX_AGE
            for path in (*old, kept[0]):
                os.utime(path, (past, past))
            actions.clean_work_files()
            data = log.read_bytes()
            self.assertLessEqual(len(data), actions.LOG_KEEP_BYTES)
            self.assertTrue(data.startswith(b"linha antiga\n"))
            self.assertTrue(data.endswith("última linha\n".encode()))
            self.assertEqual(small.read_text(encoding="utf-8"), "pequeno\n")
            self.assertFalse(any(path.exists() for path in old))
            self.assertTrue(all(path.exists() for path in kept))
            self.assertEqual(list(home.glob("*.tmp")), [])


class EdgeUninstallerTest(unittest.TestCase):
    def test_uses_the_highest_numeric_version(self):
        with tempfile.TemporaryDirectory() as folder:
            location = Path(folder)
            (location / "msedge.exe").touch()
            for version in ("99.0.1.0", "143.0.2.0"):
                setup = location / version / "Installer" / "setup.exe"
                setup.parent.mkdir(parents=True)
                setup.touch()
            with patch.object(actions, "edge_install_dirs", lambda: iter([location])), \
                    patch.object(actions, "verify_authenticode"), patch.object(actions, "cmd") as cmd:
                actions.edge(True)
            self.assertIn("143.0.2.0", cmd.call_args.args[0])


class AbandonedDownloadsTest(unittest.TestCase):
    @unittest.skipUnless(POWERSHELL, "PowerShell indisponível")
    def test_removes_only_old_known_downloads(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / "v8.9.1" / ("a" * 32)
            recent = root / "v8.9.2" / ("b" * 32)
            unknown = root / "v8.9.3" / ("c" * 32)
            for session in (old, recent, unknown):
                session.mkdir(parents=True)
            (old / "Callas Optimizer.exe").touch()
            (recent / "Callas Optimizer.exe").touch()
            (unknown / "documento.txt").touch()
            past = time.time() - 3 * 86400
            for session in (old, unknown):
                os.utime(session, (past, past))
            script = """
$ErrorActionPreference = 'Stop'
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:CALLAS_TEST_UPDATER, [ref]$null, [ref]$null)
$function = $ast.EndBlock.Statements | Where-Object {
    $_ -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $_.Name -eq 'Remove-AbandonedDownloads'
}
. ([scriptblock]::Create($function.Extent.Text))
Remove-AbandonedDownloads $env:CALLAS_TEST_ROOT
"""
            env = {**os.environ, "CALLAS_TEST_ROOT": folder, "CALLAS_TEST_UPDATER": str(ROOT / "src/updater.ps1"),
                   "PSModulePath": str(Path(POWERSHELL).resolve().parent / "Modules")}
            result = subprocess.run([POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                                    env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((root / "v8.9.1").exists())
            self.assertTrue((recent / "Callas Optimizer.exe").exists())
            self.assertTrue((unknown / "documento.txt").exists())


if __name__ == "__main__":
    unittest.main()
