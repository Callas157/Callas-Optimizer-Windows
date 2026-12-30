"""Conexão remota: um celular simulado conversa com o serviço pelo iroh de verdade, sem internet."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import remote_service as service_module  # noqa: E402
from remote_service import ALPN, Flv, RemoteService, Store, alexa_address, qr  # noqa: E402

try:
    import iroh
except ImportError:
    iroh = None
try:
    import remote_setup
except ImportError:
    remote_setup = None

FFMPEG = shutil.which("ffmpeg")


class FakeDesktop:
    def __init__(self, recorders=()):
        self.orders, self.released, self.powered, self.commands = [], 0, [], list(recorders)
        self.is_locked = False

    def monitors(self):
        return [{"nome": "D1", "rotulo": "Principal", "x": 0, "y": 0, "largura": 320, "altura": 240},
                {"nome": "D2", "rotulo": "Segundo", "x": 320, "y": 0, "largura": 320, "altura": 240}]

    def locked(self):
        return self.is_locked

    def card(self):
        return {"mac": "AA:BB:CC:DD:EE:FF", "rede": "192.168.0.255"}

    def new_hand(self):
        return {"held": []}

    def do(self, order, hand):
        self.orders.append(order)

    def release(self, hand):
        self.released += 1

    def windows(self):
        return [{"id": "10", "programa": "Bloco", "titulo": "nota", "monitor": "D2", "minimizada": False,
                 "arquivo": "C:\\n.exe", "classe": "n.exe"}]

    def icon(self, window):
        return b"icone"

    def thumbnail(self, window):
        return b"miniatura"

    def pull(self, window, monitor):
        return window == "10" and monitor == "D2"

    def power(self, action):
        self.powered.append(action)
        return ""

    def recorders(self, screen, level):
        return self.commands

    def photo(self, screen, width):
        return b"\xff\xd8foto"


class Phone:
    """O que o aplicativo Callas OS faz na rede."""

    def __init__(self, service, key=None):
        self.service, self.key = service, key or os.urandom(32)

    async def __aenter__(self):
        iroh.iroh_ffi.uniffi_set_default_event_loop(self.service.loop)
        self.endpoint = await iroh.Endpoint.bind(iroh.EndpointOptions(
            secret_key=self.key, preset=iroh.preset_minimal(), relay_mode=iroh.RelayMode.disabled(),
            bind_addr="127.0.0.1:0"))
        address = self.service.endpoint.addr()
        self.connection = await self.endpoint.connect(address, ALPN)
        channel = await self.connection.open_bi()
        self.out, self.into = channel.send(), channel.recv()
        return self

    async def __aexit__(self, *_error):
        self.connection.close(0, b"")
        await self.endpoint.close()

    async def say(self, **message):
        data = json.dumps(message).encode()
        await self.out.write_all(struct.pack(">I", len(data)) + data)

    async def hear(self, kind=None):
        while True:
            size = int.from_bytes(await asyncio.wait_for(self.into.read_exact(4), 15), "big")
            message = json.loads(await self.into.read_exact(size))
            if kind is None or message["t"] == kind:
                return message

    async def frame(self):
        stream = await asyncio.wait_for(self.connection.accept_uni(), 20)
        number = int.from_bytes(await stream.read_exact(4), "big")
        size, kind, key = struct.unpack(">IBB", await asyncio.wait_for(stream.read_exact(6), 20))
        return number, kind, key, await stream.read_exact(size)


@unittest.skipIf(iroh is None, "iroh não instalado")
class ConversationTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def serve(self, desktop):
        service = RemoteService(Store(self.folder.name), desktop, local="127.0.0.1:0")
        service.start()
        self.addCleanup(service.stop)
        self.assertTrue(service.ready.wait(20))
        self.assertEqual(service.error, "")
        return service

    def run_on(self, service, coroutine):
        # O iroh guarda um laço de eventos por processo: o celular simulado roda no mesmo do serviço.
        return asyncio.run_coroutine_threadsafe(coroutine, service.loop).result(90)

    def secret(self, service):
        code = service.pair()
        self.assertRegex(code, r"^callasos://parear\?id=[0-9a-f]{64}&s=[\w-]{16,}$")
        return code.rpartition("&s=")[2]

    def test_pairing_screen_input_windows_power(self):
        desktop = FakeDesktop()
        service = self.serve(desktop)

        async def scenario():
            key = os.urandom(32)
            async with Phone(service, key) as stranger:
                await stranger.say(t="ola", nome="Intruso", segredo="errado")
                self.assertEqual((await stranger.hear())["t"], "recusado")
            secret = self.secret(service)
            async with Phone(service, key) as phone:
                await phone.say(t="ola", nome="Celular do Callas", segredo=secret)
                hello = await phone.hear("ola")
                self.assertTrue(hello["sessao"])
                self.assertEqual(hello["app"], 14)
                self.assertEqual(hello["sistema"], "windows")
                self.assertEqual([screen["nome"] for screen in hello["telas"]], ["D1", "D2"])
                self.assertEqual(hello["mac"], "AA:BB:CC:DD:EE:FF")
                await phone.say(t="ping")
                await phone.hear("pong")

                await phone.say(t="ver", tela="D2", nivel=1)
                screen = await phone.hear("tela")
                self.assertEqual((screen["nome"], screen["largura"], screen["nivel"]), ("D2", 320, 1))
                number, kind, key_frame, data = await phone.frame()
                self.assertEqual((number, kind, key_frame, data), (1, 2, 1, b"\xff\xd8foto"))

                await phone.say(t="mouse", x=.5, y=.5)
                await phone.say(t="janelas", figuras=True)
                windows = await phone.hear("janelas")
                self.assertEqual(windows["janelas"][0]["programa"], "Bloco")
                self.assertEqual((await phone.hear("icone"))["classe"], "n.exe")
                self.assertEqual((await phone.hear("miniatura"))["id"], "10")
                await phone.say(t="puxar", id="10")
                self.assertTrue((await phone.hear("puxada"))["certa"])
                await phone.say(t="energia", a="suspender")
                self.assertEqual((await phone.hear("energia"))["a"], "suspender")
                await phone.say(t="ping")
                await phone.hear("pong")
                self.assertEqual(service.state()["celulares"][0]["conectado"], True)
            # Pareado, volta sem segredo; o código não vale para um segundo celular.
            async with Phone(service, key) as again:
                await again.say(t="ola", nome="Celular do Callas", segredo="")
                await again.hear("ola")
            async with Phone(service) as other:
                await other.say(t="ola", nome="Outro", segredo=secret)
                self.assertEqual((await other.hear())["t"], "recusado")
            return secret

        self.run_on(service, scenario())
        self.assertIn({"t": "tela", "lugar": [320, 0, 320, 240]}, desktop.orders)
        self.assertIn({"t": "mouse", "x": .5, "y": .5}, desktop.orders)
        self.assertEqual(desktop.powered, ["suspender"])
        self.assertEqual([phone["nome"] for phone in service.store.phones()], ["Celular do Callas"])
        self.assertGreaterEqual(desktop.released, 1)

    def test_removed_phone_is_disconnected_and_locked_screen_is_reported(self):
        desktop = FakeDesktop()
        service = self.serve(desktop)

        async def scenario():
            async with Phone(service) as phone:
                await phone.say(t="ola", nome="A", segredo=self.secret(service))
                await phone.hear("ola")
                desktop.is_locked = True
                await phone.say(t="ver", tela="D1")
                self.assertIn("bloqueado", (await phone.hear("erro"))["texto"])
                desktop.is_locked = False  # a imagem volta sozinha
                self.assertEqual((await phone.hear("tela"))["nome"], "D1")
                await phone.frame()
                desktop.photo = lambda screen, width: b""  # bloqueou no meio, sem FFmpeg
                desktop.is_locked = True
                self.assertIn("bloqueado", (await phone.hear("erro"))["texto"])
                desktop.photo = lambda screen, width: b"\xff\xd8outra"
                desktop.is_locked = False
                self.assertEqual((await phone.hear("tela"))["nome"], "D1")
                service.forget(service.store.phones()[0]["id"])
                await asyncio.wait_for(phone.connection.closed(), 10)

        self.run_on(service, scenario())
        self.assertEqual(service.store.phones(), [])

    @unittest.skipIf(FFMPEG is None, "FFmpeg não instalado")
    def test_h264_video_and_fallback_from_a_broken_encoder(self):
        def command(name, codec):
            return [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15",
                    "-pix_fmt", "yuv420p", "-c:v", codec, "-bf", "0", "-g", "30", "-flush_packets", "1",
                    "-f", "flv", "pipe:1", name]
        desktop = FakeDesktop([command("quebrado", "nao_existe"), command("libx264", "libx264")])
        service = self.serve(desktop)

        async def scenario():
            async with Phone(service) as phone:
                await phone.say(t="ola", nome="A", segredo=self.secret(service))
                await phone.hear("ola")
                await phone.say(t="ver", tela="D1", nivel=1)
                return await phone.frame()

        _number, kind, key, data = self.run_on(service, scenario())
        self.assertEqual((kind, key), (1, 1))
        self.assertTrue(data.startswith(b"\0\0\0\1"))
        units = {part[0] & 31 for part in data.split(b"\0\0\0\1") if part}
        self.assertLessEqual({7, 8, 5}, units)  # SPS, PPS e quadro inteiro
        self.assertEqual(service.broken_recorders, {"quebrado"})


@unittest.skipIf(iroh is None, "iroh não instalado")
class StoppingTest(unittest.TestCase):
    def test_hung_call_does_not_hold_the_service(self):
        with tempfile.TemporaryDirectory() as folder:
            desktop, stuck = FakeDesktop(), threading.Event()
            self.addCleanup(stuck.set)
            desktop.windows = lambda: stuck.wait(60)
            service = RemoteService(Store(folder), desktop, local="127.0.0.1:0")
            service.start()
            self.assertTrue(service.ready.wait(20))
            secret = service.pair().rpartition("&s=")[2]

            async def scenario():
                async with Phone(service) as phone:
                    await phone.say(t="ola", nome="A", segredo=secret)
                    await phone.hear("ola")
                    await phone.say(t="janelas")
                    await asyncio.sleep(.5)
            asyncio.run_coroutine_threadsafe(scenario(), service.loop).result(30)
            thread, start = service.thread, time.monotonic()
            service.stop(6)
            self.assertFalse(thread.is_alive())
            self.assertLess(time.monotonic() - start, 6)

    def test_a_key_that_cannot_be_read_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            key = store.secret_key()
            with patch.object(Path, "read_bytes", side_effect=PermissionError), self.assertRaises(PermissionError):
                store.secret_key()
            self.assertEqual(store.secret_key(), key)

    def test_pairing_survives_a_failed_save(self):
        with tempfile.TemporaryDirectory() as folder:
            service = RemoteService(Store(folder), FakeDesktop())
            service.pairing = {"segredo": "s" * 20, "ate": time.time() + 60}
            with patch.object(service.store, "save_phones", side_effect=PermissionError), \
                    self.assertRaises(PermissionError):
                service.admit("id", "A", "s" * 20)
            self.assertTrue(service.admit("id", "A", "s" * 20))


class PiecesTest(unittest.TestCase):
    def test_alexa_address(self):
        address = "https://api-v2.voicemonkey.io/trigger?token=abc&device=pc"
        self.assertEqual(alexa_address(address), address)
        self.assertEqual(alexa_address('curl -X GET "https://api-v2.voicemonkey.io/trigger" '
                                       '-d token=abc -d device=pc'), address)
        self.assertEqual(alexa_address("  "), "")
        for wrong in ("http://site/x", "https://app.voicemonkey.io/playground", "texto"):
            with self.assertRaises(ValueError):
                alexa_address(wrong)

    def test_qr_shape(self):
        rows = qr(service_module.APP_URL)
        self.assertEqual(len(rows), len(rows[0]))
        self.assertEqual(rows[0][:7], "1111111")
        with self.assertRaises(ValueError):
            qr("x" * 300)

    def test_flv_refuses_other_data(self):
        with self.assertRaises(ValueError):
            list(Flv().feed(b"isto nao e video"))


@unittest.skipIf(remote_setup is None, "dependências do aplicativo não instaladas")
class SetupTest(unittest.TestCase):
    def test_cable_listing_ignores_wifi_and_emulators(self):
        text = ("List of devices attached\nR58M123 device product:a model:SM_S918B transport_id:1\n"
                "emulator-5554 device\n192.168.0.9:5555 device model:x\n")
        self.assertEqual(remote_setup.cable_phones(text), [("R58M123", "device", "SM S918B")])

    def test_folder_protection_rules_and_quoting(self):
        self.assertTrue(remote_setup.protected_sddl("O:BAD:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)"))
        for weak in ("O:BUD:P(A;OICI;FA;;;BA)", "O:BAD:AI(A;OICI;FA;;;BA)", "O:BAD:P(A;OICI;FA;;;BA)(A;;FA;;;BU)",
                     "O:S-1-5-21-1-2-3-1001D:P(A;;FA;;;BA)", ""):
            self.assertFalse(remote_setup.protected_sddl(weak), weak)
        self.assertEqual(remote_setup.quote("Rede d\u2019Ana'"), "\x27Rede d\u2019\u2019Ana\x27\x27\x27")

    def test_card_and_wake_signal(self):
        self.assertEqual(remote_setup.broadcast("192.168.1.23", 24), "192.168.1.255")
        card = remote_setup.parse_card(json.dumps({"placa": "Ethernet", "descricao": "d", "mac": "aa-bb-cc-dd-ee-ff",
                                                   "cabo": True, "liga": False, "ip": "10.0.0.5", "prefixo": 16}))
        self.assertEqual((card["mac"], card["rede"]), ("AA:BB:CC:DD:EE:FF", "10.0.255.255"))
        self.assertEqual(remote_setup.parse_card(""), {})
        packet = b"\xff" * 6 + bytes.fromhex("aabbccddeeff") * 16
        self.assertEqual(remote_setup.wake_signal(packet), "AA:BB:CC:DD:EE:FF")
        self.assertIsNone(remote_setup.wake_signal(b"\xff" * 40))

    def test_hears_the_signal(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        packet = b"\xff" * 6 + bytes.fromhex("aabbccddeeff") * 16

        def send():
            time.sleep(.3)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
                out.sendto(packet, ("127.0.0.1", port))
        threading.Thread(target=send).start()
        self.assertTrue(remote_setup.hear_wake_signal("AA:BB:CC:DD:EE:FF", 5, (port,))["chegou"])

    def test_download_checks_digest_and_extracts_only_what_was_asked(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "a.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("x/bin/ffmpeg.exe", b"programa")
                package.writestr("../fora.txt", b"nao")
            remote_setup.extract(archive, {"x/bin/ffmpeg.exe": "ffmpeg.exe"}, Path(folder) / "saida")
            self.assertEqual(sorted(path.name for path in (Path(folder) / "saida").iterdir()), ["ffmpeg.exe"])

            class Answer:
                headers = {}

                def __init__(self):
                    self.data = [b"abc", b""]

                def __enter__(self):
                    return self

                def __exit__(self, *_error):
                    return False

                def geturl(self):
                    return "https://exemplo"

                def read(self, _size):
                    return self.data.pop(0)
            place = Path(folder) / "baixado"
            with patch("urllib.request.urlopen", lambda *a, **k: Answer()):
                remote_setup.download("https://exemplo", place, 10, hashlib.sha256(b"abc").hexdigest())
            with patch("urllib.request.urlopen", lambda *a, **k: Answer()), self.assertRaises(RuntimeError):
                remote_setup.download("https://exemplo", place, 10, "0" * 64)


@unittest.skipUnless(os.name == "nt", "somente Windows")
class WindowsTest(unittest.TestCase):
    def test_api_declarations_monitors_and_commands(self):
        from remote_windows import WindowsDesktop, recorder_commands
        desktop = WindowsDesktop(None)
        screens = desktop.monitors()
        self.assertTrue(screens and screens[0]["principal"] and screens[0]["largura"] > 0)
        self.assertIsInstance(desktop.windows(), list)
        self.assertIsInstance(desktop.locked(), bool)
        self.assertEqual(desktop.recorders(screens[0], (640, 12, 350)), [])
        commands = recorder_commands(Path("ffmpeg.exe"), screens[0], (640, 12, 350))
        self.assertEqual(commands[-1][-1], "libx264")

    def test_secure_folder_only_for_administrators(self):
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent) / "protegida"
            folder.mkdir()  # preparada "por outro": sem a proteção
            (folder / "plantado.exe").write_bytes(b"x")
            try:
                remote_setup.secure_folder(folder)
            except (PermissionError, RuntimeError) as error:
                self.skipTest(f"sem administrador: {error}")
            self.assertFalse((folder / "plantado.exe").exists())
            (folder / "chave").write_bytes(b"x")
            remote_setup.secure_folder(folder)
            self.assertTrue((folder / "chave").is_file())

    def test_data_folder(self):
        self.assertEqual(remote_setup.data_folder().name, remote_setup.FOLDER_NAME)


class MathTest(unittest.TestCase):
    def test_coordinates_and_wheel(self):
        try:
            from remote_windows import absolute, point_on, wheel_units
        except ImportError:
            self.skipTest("Qt não instalado")
        self.assertEqual(absolute(-1920, 0, (-1920, 0, 3840, 1080)), (0, 0))
        self.assertEqual(absolute(1919, 1079, (-1920, 0, 3840, 1080)), (65535, 65535))
        self.assertEqual(point_on((100, 0, 101, 11), 2, -1), (200.0, 0.0))
        self.assertEqual(wheel_units(15, True), -120)
        self.assertEqual(wheel_units(15, False), 120)


if __name__ == "__main__":
    unittest.main()
