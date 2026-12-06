from contextlib import nullcontext
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ventoy_usb as ventoy

GUID_PATH = "\\\\?\\Volume{4b2fabe7-583f-406d-886d-0d905790ec21}\\"
USB = ventoy.UsbDisk(4, "USB de teste", 64 * 1024**3, "usbstor#test", "123", (
    ventoy.UsbPartition(1, 63 * 1024**3, "G", GUID_PATH),
    ventoy.UsbPartition(2, ventoy.EFI_PARTITION_SIZE, "", ""),
))


def release_meta(version="1.1.19"):
    return {
        "tag_name": f"v{version}", "draft": False, "prerelease": False,
        "assets": [{
            "name": f"ventoy-{version}-windows.zip", "state": "uploaded", "size": 1024,
            "digest": "sha256:" + "c" * 64,
            "browser_download_url": f"{ventoy.RELEASE_URL}/v{version}/ventoy-{version}-windows.zip",
        }],
    }


class VentoyReleaseTests(unittest.TestCase):
    def test_reads_the_current_stable_windows_asset(self):
        release = ventoy.parse_release(release_meta("2.4.10"))
        self.assertEqual(release.version, "2.4.10")
        self.assertEqual(release.archive_root, "ventoy-2.4.10")
        self.assertEqual(release.sha256, "c" * 64)

    def test_refuses_prerelease_missing_checksum_and_replacement_url(self):
        for field, value in (("prerelease", True), ("digest", None), ("browser_download_url", "https://example.org/pkg")):
            with self.subTest(field=field):
                meta = release_meta()
                (meta if field == "prerelease" else meta["assets"][0])[field] = value
                with self.assertRaises(RuntimeError):
                    ventoy.parse_release(meta)

    def test_sha256_mismatch_never_extracts(self):
        body = b"a" * 1024
        response = io.BytesIO(body)
        response.geturl = lambda: ventoy.RELEASE_URL
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(ventoy, "official_https_opener") as opener, \
                patch.object(ventoy, "extract_ventoy_archive") as extract:
            opener.return_value.open.return_value = response
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                ventoy.stage_ventoy(ventoy.parse_release(release_meta()), Path(directory), Mock())
            extract.assert_not_called()

    def test_verifies_and_extracts_executable_and_required_payload(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("ventoy-1.1.19/Ventoy2Disk.exe", b"MZ")
            archive.writestr("ventoy-1.1.19/ventoy/version", "1.1.19\n")
        body = package.getvalue()
        release = replace(ventoy.parse_release(release_meta()), size=len(body),
                          sha256=hashlib.sha256(body).hexdigest())
        response = io.BytesIO(body)
        response.geturl = lambda: release.url
        with tempfile.TemporaryDirectory() as directory, patch.object(ventoy, "official_https_opener") as opener:
            opener.return_value.open.return_value = response
            exe = ventoy.stage_ventoy(release, Path(directory), Mock())
            self.assertEqual(exe.read_bytes(), b"MZ")
            self.assertEqual((exe.parent / "ventoy/version").read_text(), "1.1.19\n")

    def test_rejects_escape_and_windows_alias_in_zip(self):
        release = ventoy.parse_release(release_meta())
        for path in ("../Ventoy2Disk.exe", "ventoy-1.1.19/../escape", "ventoy-1.1.19/CON.txt",
                     "ventoy-1.1.19/alternate:stream", "ventoy-1.1.19/..\\escape"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                archive = folder / "ventoy.zip"
                with zipfile.ZipFile(archive, "w") as package:
                    package.writestr(path, b"MZ")
                with self.assertRaisesRegex(RuntimeError, "extração"):
                    ventoy.extract_ventoy_archive(archive, folder, release)


class VentoyDiskTests(unittest.TestCase):
    def test_inventory_accepts_the_volume_guid_and_skips_unknown_or_duplicate_devices(self):
        row = {"number": USB.number, "name": USB.name, "size": USB.size, "identity": USB.identity,
               "serial": USB.serial, "partitions": [
                   {"number": 1, "size": USB.partitions[0].size, "letter": "G", "paths": ["G:\\", GUID_PATH]},
                   {"number": 2, "size": ventoy.EFI_PARTITION_SIZE, "letter": "", "paths": []},
               ]}
        with patch.object(ventoy, "ps", return_value=json.dumps([row, dict(row, number=5, identity="")])):
            self.assertEqual(ventoy.list_usb_disks(), [USB])
        with patch.object(ventoy, "ps", return_value=json.dumps([row, dict(row, number=5)])):
            self.assertEqual(ventoy.list_usb_disks(), [])
        with patch.object(ventoy, "ps", return_value="[]"):
            self.assertEqual(ventoy.list_usb_disks(), [])
        for guard in ("$disk.BusType -ne 'USB'", "$disk.IsBoot", "$disk.IsSystem", "$disk.IsReadOnly",
                      "$disk.IsOffline", "$disk.Number -eq $os.DiskNumber"):
            self.assertIn(guard, ventoy.DISK_QUERY)

    def test_changed_or_reassigned_device_never_launches_cli(self):
        for candidate in (replace(USB, identity="usb#substituto"), replace(USB, number=7),
                          replace(USB, serial="diferente"), replace(USB, size=USB.size//2)):
            with self.subTest(candidate=candidate), \
                    patch.object(ventoy, "list_usb_disks", return_value=[candidate]), \
                    patch.object(ventoy, "_read_only_installer", return_value=nullcontext()), \
                    patch.object(ventoy.subprocess, "Popen") as spawn, patch.object(ventoy, "log_action"):
                with self.assertRaisesRegex(RuntimeError, "mudou"):
                    ventoy._run_ventoy(Path("Ventoy2Disk.exe"), USB, update=False, secure_boot=True, report=Mock())
                spawn.assert_not_called()

    def test_update_and_install_use_distinct_commands_and_keep_usb_checks(self):
        for update, secure, expected in (
            (False, True, ["/I", "/PhyDrive:4", "/GPT"]),
            (False, False, ["/I", "/PhyDrive:4", "/GPT", "/NOSB"]),
            (True, True, ["/U", "/PhyDrive:4"]),
            (True, False, ["/U", "/PhyDrive:4", "/NOSB"]),
        ):
            with self.subTest(update=update, secure=secure):
                args = ventoy._cli_args(Path("Ventoy2Disk.exe"), USB, update=update, secure_boot=secure)
                self.assertEqual(args[1:], ["VTOYCLI", *expected])

    def test_waits_for_cli_exit_and_requires_fresh_success_marker(self):
        for exit_code, marker, ok in ((0, "0", True), (0, None, False), (0, "1", False), (1, "0", False)):
            with self.subTest(exit_code=exit_code, marker=marker), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                child = MagicMock()
                child.__enter__.return_value = child
                (folder / "cli_done.txt").write_text("0", encoding="ascii")

                def finish():
                    self.assertFalse((folder / "cli_done.txt").exists())
                    (folder / "cli_percent.txt").write_text("50", encoding="ascii")
                    child.wait.side_effect = None
                    child.wait.return_value = exit_code
                    if marker is not None:
                        (folder / "cli_done.txt").write_text(marker, encoding="ascii")
                    raise subprocess.TimeoutExpired("Ventoy2Disk.exe", 0.3)

                child.wait.side_effect = lambda timeout: finish()
                callback = Mock()
                with patch.object(ventoy, "require_same_usb", return_value=USB), \
                        patch.object(ventoy, "_read_only_installer", return_value=nullcontext()), \
                        patch.object(ventoy.subprocess, "Popen", return_value=child) as spawn, \
                        patch.object(ventoy, "log_action"):
                    def run():
                        return ventoy._run_ventoy(folder / "Ventoy2Disk.exe", USB, update=True,
                                                  secure_boot=True, report=callback)
                    if ok:
                        run()
                    else:
                        with self.assertRaisesRegex(RuntimeError, "não confirmou"):
                            run()
                self.assertEqual(child.wait.call_count, 2)
                self.assertFalse(spawn.call_args.kwargs["shell"])
                self.assertIn("/U", spawn.call_args.args[0])
                self.assertNotIn("/I", spawn.call_args.args[0])
                callback.assert_any_call("Gravando os arquivos do Ventoy…", 75)

    def test_update_returns_without_falling_back_to_install(self):
        release = ventoy.parse_release(release_meta())
        expected = RuntimeError("O Ventoy não confirmou a operação")
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(ventoy, "os", type("Windows", (), {"name": "nt"})()), \
                patch.object(ventoy, "admin", return_value=True), \
                patch.object(ventoy, "_ventoy_operation", return_value=nullcontext()), \
                patch.object(ventoy, "require_same_usb", return_value=USB), \
                patch.object(ventoy, "_policy_document"), \
                patch.object(ventoy, "resolve_ventoy_release", return_value=release), \
                patch.object(ventoy, "ROOT", Path(directory)), \
                patch.object(ventoy, "stage_ventoy", return_value=Path("Ventoy2Disk.exe")), \
                patch.object(ventoy, "_run_ventoy", side_effect=expected) as operation, \
                patch.object(ventoy, "write_secure_boot_policy") as policy:
            with self.assertRaisesRegex(RuntimeError, "não confirmou"):
                ventoy.prepare_ventoy_usb(USB, update=True, secure_boot=True, report=Mock())
            self.assertEqual(operation.call_count, 1)
            self.assertTrue(operation.call_args.kwargs["update"])
            policy.assert_not_called()


class VentoyPolicyTests(unittest.TestCase):
    def test_merges_strict_policy_without_touching_isos_or_other_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            (target / "resgate.iso").write_bytes(b"imagem")
            path = target / "ventoy" / "ventoy.json"
            path.parent.mkdir()
            path.write_text(json.dumps({"control": [{"VTOY_DEFAULT_MENU_MODE": "1", ventoy.POLICY: "0"}],
                                       "control_uefi": [{ventoy.POLICY: "0"}],
                                       "theme": {"file": "/ventoy/theme.txt"}}), encoding="utf-8")
            ventoy.write_secure_boot_policy(target)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {
                "control": [{"VTOY_DEFAULT_MENU_MODE": "1"}, {ventoy.POLICY: "1"}],
                "control_uefi": [{ventoy.POLICY: "1"}],
                "theme": {"file": "/ventoy/theme.txt"},
            })
            self.assertEqual((target / "resgate.iso").read_bytes(), b"imagem")

    def test_invalid_policy_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            path = target / "ventoy" / "ventoy.json"
            path.parent.mkdir()
            original = '{"control":[],"control":[{"x":"y"}]}'
            path.write_text(original, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Revise"):
                ventoy.write_secure_boot_policy(target)
            self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
