"""Novos aplicativos instalados apenas pelo catálogo WinGet."""
import sys
from pathlib import Path
from unittest import TestCase, mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import extra_installers as installers

class WingetProgramsTest(TestCase):
    def test_exact_ids_and_install(self):
        for key, package in (("eartrumpet", "File-New-Project.EarTrumpet"),
                             ("windhawk", "RamenSoftware.Windhawk")):
            self.assertTrue(installers.CATALOG[key]["winget_only"])
            self.assertEqual(installers.WINGET_IDS[key], package)
            with mock.patch.object(installers.os, "name", "nt"), \
                 mock.patch.object(installers, "winget_path", return_value="winget.exe"), \
                 mock.patch.object(installers.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
                installers.download_and_open(key, mock.Mock())
                command = run.call_args.args[0]
                self.assertEqual(command[:7], ["winget.exe", "install", "--id", package, "--exact", "--source", "winget"])
                self.assertNotIn("--ignore-security-hash", command)
                self.assertFalse(run.call_args.kwargs["shell"])

    def test_eartrumpet_package(self):
        with mock.patch.object(installers.os, "name", "nt"), \
             mock.patch.object(installers, "_installed_store_program", return_value="app") as detect:
            self.assertEqual(installers.installed_program("eartrumpet"), "app")
            detect.assert_called_once_with("40459File-New-Project.EarTrumpet_725pr5jq8wr8a", "EarTrumpet")
