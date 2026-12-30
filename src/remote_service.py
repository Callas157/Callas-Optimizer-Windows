"""Conexão remota com o Android: a conversa com o aplicativo Callas OS.

Versão para Windows de `remoto/callas-remoto.py` da Central Callas OS (Linux). O protocolo é o mesmo, para o mesmo
APK controlar os dois sistemas: QUIC ponto a ponto (iroh), mensagens com tamanho (4 bytes) e JSON, e um fluxo por
exibição com o número dela e, para cada quadro, tamanho, tipo (1 H.264, 2 JPEG) e se é inteiro.

Este arquivo não usa nada do Windows: tela, mouse, teclado e janelas vêm do objeto `desktop`
(`remote_windows.WindowsDesktop`). O serviço só existe enquanto o Callas está aberto.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import json
import os
from pathlib import Path
import queue
import re
import secrets
import socket
import struct
import subprocess
import tempfile
import threading
import time

ALPN = b"callas-os/remoto/1"
APP_VERSION = 14  # versionCode do APK que este computador conhece (arch-install, remoto/versao.json)
REPOSITORY = "https://github.com/Callas157/arch-install"
APP_FOLDER = REPOSITORY + "/raw/main/programas-callas-os/remoto/"
APP_URL = APP_FOLDER + "callas-os.apk"
PAIRING_TIME = 10 * 60
LARGEST = 64 * 1024  # de uma mensagem do celular
MAX_CONNECTIONS = 16
# Largura, quadros por segundo e kbps. No automático, desce sozinho quando a rede não acompanha.
LEVELS = (1920, 30, 5000), (1280, 30, 2200), (960, 20, 900), (640, 12, 350)
INPUT_ORDERS = ("mouse", "botao", "mover", "soltar", "roda", "tecla", "texto")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOCKED = "O Windows está bloqueado. Desbloqueie no computador para ver a tela e controlar."


def load_iroh():
    import iroh
    return iroh


# Linhas de execução "daemon": uma chamada do Windows presa numa janela travada não pode impedir o Callas de fechar.
# (As do asyncio são esperadas na saída do processo.)

def _settle(future: asyncio.Future, result, error):
    if future.done():
        return
    if error is None:
        future.set_result(result)
    else:
        future.set_exception(error)


def _call(loop, future, function, arguments):
    result = error = None
    try:
        result = function(*arguments)
    except BaseException as problem:
        error = problem
    with contextlib.suppress(RuntimeError):  # o serviço já parou
        loop.call_soon_threadsafe(_settle, future, result, error)


def off(function, *arguments) -> asyncio.Future:
    """Como asyncio.to_thread, numa linha que o processo não espera para sair."""
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    threading.Thread(target=_call, args=(loop, future, function, arguments), daemon=True).start()
    return future


class Hands:
    """Uma linha de execução só para mouse e teclado: os pedidos saem na ordem em que chegaram."""

    def __init__(self):
        self.orders: queue.SimpleQueue = queue.SimpleQueue()
        threading.Thread(target=self._work, name="callas-remoto-maos", daemon=True).start()

    def _work(self):
        while (order := self.orders.get()) is not None:
            _call(*order)

    def run(self, function, *arguments) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self.orders.put((loop, future, function, arguments))
        return future

    def close(self):
        self.orders.put(None)


class Store:
    """Chave do computador, celulares pareados e escolhas. A pasta precisa ser gravável só por administradores."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.lock = threading.RLock()

    def write(self, name: str, data: bytes):
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.lock:
            fd, temporary = tempfile.mkstemp(prefix=".callas-", dir=self.folder)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                self._retry(os.replace, temporary, self.folder / name)
            finally:
                Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _retry(function, *arguments):
        """No Windows, um arquivo aberto por outro (o antivírus, por exemplo) recusa por um instante."""
        for attempt in range(20):
            try:
                return function(*arguments)
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.05)

    def read_json(self, name: str, fallback):
        """`fallback` quando o arquivo não existe ou está estragado. Não conseguir ler é erro: não é "vazio"."""
        try:
            with self.lock:
                value = json.loads(self._retry((self.folder / name).read_text, "utf-8"))
        except (FileNotFoundError, ValueError):
            return fallback
        return value if isinstance(value, type(fallback)) else fallback

    def secret_key(self) -> bytes:
        with self.lock:
            try:  # não conseguir ler é erro: uma chave nova faria os celulares não acharem mais este computador
                key = self._retry((self.folder / "chave").read_bytes)
                if len(key) == 32:
                    return key
            except FileNotFoundError:
                pass
            key = secrets.token_bytes(32)
            self.write("chave", key)
            return key

    def phones(self) -> list[dict]:
        return [phone for phone in self.read_json("celulares.json", []) if isinstance(phone, dict) and phone.get("id")]

    def save_phones(self, phones: list[dict]):
        self.write("celulares.json", json.dumps(phones, ensure_ascii=False).encode())

    def options(self) -> dict:
        return self.read_json("opcoes.json", {})

    def set_option(self, name: str, value):
        with self.lock:
            self.write("opcoes.json", json.dumps({**self.options(), name: value}, ensure_ascii=False).encode())


# --- Alexa ------------------------------------------------------------------

def monkey_address(text: str) -> str:
    """O site mostra o pedido de vários jeitos; o que for copiado, sai o endereço."""
    found = re.search(r"https://api-v\d+\.voicemonkey\.io/trigger\b", text)
    if not found:
        return text
    text = text.replace('\\"', '"')
    token = re.search(r'(?:\btoken["\']?\s*[:=]\s*["\']?|Bearer\s+)([\w.~-]+)', text)
    device = re.search(r'\bdevice["\']?\s*[:=]\s*\[?\s*["\']?([\w.~-]+)', text)
    return f"{found[0]}?token={token[1]}&device={device[1]}" if token and device else text


def alexa_address(text: str) -> str:
    """Endereço validado do gatilho, ou '' para apagar."""
    address = monkey_address(text.strip())
    if address and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/\S{1,1900}", address):
        raise ValueError("Cole o endereço completo, começando com https://")
    # Outra página do mesmo site responde "ok" sem acordar nada, e o celular acreditaria.
    if "voicemonkey.io" in address and not (re.match(r"https://api-v\d+\.voicemonkey\.io/trigger\?", address)
                                            and "token=" in address and "device=" in address):
        raise ValueError("Esse não é o endereço do gatilho. No Playground da Voice Monkey, "
                         "escolha Routine Trigger e copie o GET URL.")
    return address


# --- QR code -----------------------------------------------------------------

def qr(text: str) -> list[str]:
    """QR de um texto curto, em linhas de 0 e 1: bytes, correção L, versões 1 a 9."""
    data = text.encode()
    #  versão: (letras que cabem, bytes de correção de cada bloco, blocos)
    room = {1: (17, 7, 1), 2: (32, 10, 1), 3: (53, 15, 1), 4: (78, 20, 1), 5: (106, 26, 1), 6: (134, 18, 2),
            7: (154, 20, 2), 8: (192, 24, 2), 9: (230, 30, 2)}
    version = next((number for number, (letters, _, _) in room.items() if len(data) <= letters), None)
    if version is None:
        raise ValueError("Texto grande demais para o código.")
    letters, extra, blocks = room[version]
    total = letters + 2
    bits = f"0100{len(data):08b}" + "".join(f"{byte:08b}" for byte in data) + "0000"
    words = [int(bits[place:place + 8], 2) for place in range(0, len(bits), 8)]
    words += [(236, 17)[place % 2] for place in range(total - len(words))]

    def times(a, b):
        out = 0
        while b:
            out ^= a if b & 1 else 0
            a, b = a << 1 ^ (0x11d if a & 128 else 0), b >> 1
        return out
    generator, root = [1], 1
    for _ in range(extra):
        generator = [a ^ times(b, root) for a, b in zip([*generator, 0], [0, *generator])]
        root = times(root, 2)

    def correction(block):
        rest = [*block, *[0] * extra]
        for place in range(len(block)):
            if factor := rest[place]:
                for step, value in enumerate(generator):
                    rest[place + step] ^= times(value, factor)
        return rest[-extra:]
    size = total // blocks
    parts = [words[place:place + size] for place in range(0, total, size)]
    ends = [correction(part) for part in parts]
    stream = [part[place] for place in range(size) for part in parts] + [end[place] for place in range(extra) for end in ends]

    side = 17 + 4 * version
    grid = [[None] * side for _ in range(side)]

    def square(row, column, reach, dark):
        for y in range(-reach, reach + 1):
            for x in range(-reach, reach + 1):
                if 0 <= row + y < side and 0 <= column + x < side:
                    grid[row + y][column + x] = int(max(abs(y), abs(x)) in dark)
    for place in range(side):
        grid[6][place] = grid[place][6] = 1 - place % 2
    for row, column in ((3, 3), (3, side - 4), (side - 4, 3)):
        square(row, column, 4, (0, 1, 3))
    marks = [] if version == 1 else [6, side - 7] if version < 7 else [6, (side - 1) // 2, side - 7]
    for row in marks:
        for column in marks:
            if (row, column) not in ((6, 6), (6, side - 7), (side - 7, 6)):
                square(row, column, 2, (0, 2))
    if version >= 7:
        rest = version
        for _ in range(12):
            rest = rest << 1 ^ (rest >> 11) * 0x1f25
        code = version << 12 | rest
        for place in range(18):
            row, column = place // 3, side - 11 + place % 3
            grid[row][column] = grid[column][row] = code >> place & 1
    rest = 1 << 3  # máscara 0: (linha + coluna) par
    for _ in range(10):
        rest = rest << 1 ^ (rest >> 9) * 0x537
    code = ((1 << 3) << 10 | rest) ^ 0x5412
    for place in range(15):
        value = code >> place & 1
        near = place if place < 6 else place + 1 if place < 8 else None
        if near is not None:
            grid[near][8] = value
        else:
            grid[8][7 if place == 8 else 14 - place] = value
        if place < 8:
            grid[8][side - 1 - place] = value
        else:
            grid[side - 15 + place][8] = value
    grid[side - 8][8] = 1
    bits = iter("".join(f"{word:08b}" for word in stream))
    column, up = side - 1, True
    while column > 0:
        if column == 6:
            column -= 1
        for row in range(side - 1, -1, -1) if up else range(side):
            for x in (column, column - 1):
                if grid[row][x] is None:
                    grid[row][x] = int(next(bits, "0")) ^ ((row + x) % 2 == 0)
        column, up = column - 2, not up
    return ["".join(map(str, row)) for row in grid]


# --- Vídeo ------------------------------------------------------------------

def annexb(data: bytes, size: int) -> bytes:
    """Os pedaços de um quadro H.264 com as marcas que o decodificador do celular espera."""
    out, place = bytearray(), 0
    while place + size <= len(data):
        length = int.from_bytes(data[place:place + size], "big")
        place += size
        out += b"\0\0\0\1" + data[place:place + length]
        place += length
    return bytes(out)


class Flv:
    """Tira os quadros do FLV que o FFmpeg escreve: (é inteiro, H.264)."""

    def __init__(self):
        self.buffer, self.started, self.setup, self.size = bytearray(), False, b"", 4

    def feed(self, data: bytes):
        self.buffer += data
        if not self.started:
            if len(self.buffer) < 13:
                return
            if self.buffer[:3] != b"FLV":
                raise ValueError("O FFmpeg respondeu algo que não é vídeo.")
            del self.buffer[:13]
            self.started = True
        while len(self.buffer) >= 11:
            size = int.from_bytes(self.buffer[1:4], "big")
            if len(self.buffer) < 11 + size + 4:
                return
            kind, body = self.buffer[0] & 31, bytes(self.buffer[11:11 + size])
            del self.buffer[:11 + size + 4]
            if kind != 9 or len(body) < 5 or body[0] & 15 != 7:
                continue
            if body[1] == 0:
                self.setup, self.size = self.header(body[5:])
            elif body[1] == 1:
                key = body[0] >> 4 == 1
                yield key, (self.setup if key else b"") + annexb(body[5:], self.size)

    @staticmethod
    def header(data: bytes):
        out, place = b"", 5
        for mask in (31, 255):  # SPS e depois PPS
            count = data[place] & mask
            place += 1
            for _ in range(count):
                length = int.from_bytes(data[place:place + 2], "big")
                out += b"\0\0\0\1" + data[place + 2:place + 2 + length]
                place += 2 + length
        return out, (data[4] & 3) + 1


async def stop_process(process):
    if process is None or process.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    try:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(process.wait(), 5)
    finally:  # fecha os canais mesmo se a espera for cancelada
        transport = getattr(process, "_transport", None)
        if transport is not None:
            transport.close()


class Watch:
    """A tela indo para um celular."""
    VIDEO, PICTURE = 1, 2

    def __init__(self, visit: "Visit", screen: dict, level: int, fixed: bool):
        self.visit, self.screen, self.level, self.fixed = visit, screen, level, fixed
        self.sent = self.received = 0
        visit.number += 1
        self.number = visit.number  # o que ainda está chegando da exibição anterior não é desta

    def crowded(self) -> bool:
        """Mais de um segundo ainda a caminho: o celular veria o passado."""
        return self.sent - self.received > max(120_000, LEVELS[self.level][2] * 125)

    async def frames(self):
        service = self.visit.service
        for command in service.desktop.recorders(self.screen, LEVELS[self.level]):
            if command[-1] in service.broken_recorders:
                continue
            worked = False
            async for frame in self.recorded(command[:-1]):
                worked = True
                yield frame
            if worked:
                return  # parou no meio: monitor desligado ou tela bloqueada; o celular pede de novo
            if not service.desktop.locked():
                service.broken_recorders.add(command[-1])  # este codificador não funciona neste computador
        async for frame in self.photographed():
            yield frame

    async def recorded(self, command: list[str]):
        try:
            process = await asyncio.create_subprocess_exec(
                *command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW)
        except OSError:
            return
        movie, waiting = Flv(), 8  # quando não funciona, pode não dizer nada para sempre
        try:
            while data := await asyncio.wait_for(process.stdout.read(1 << 16), waiting):
                for key, picture in movie.feed(data):
                    waiting = 10
                    yield self.VIDEO, key, picture
        except (asyncio.TimeoutError, ValueError, IndexError):
            pass
        finally:
            await stop_process(process)

    async def photographed(self):
        """Sem FFmpeg, ou quando ele falha: fotos em JPEG, mais pesadas e mais lentas."""
        width, rate, _speed = LEVELS[self.level]
        last, sent = None, 0.0
        while True:
            start = time.monotonic()
            jpeg = await off(self.visit.service.desktop.photo, self.screen, width)
            if not jpeg:
                raise RuntimeError(LOCKED if self.visit.service.desktop.locked() else "A imagem da tela parou.")
            if jpeg != last or start - sent > 5:  # tela parada não gasta o plano de dados
                last, sent = jpeg, start
                yield self.PICTURE, True, jpeg
            await asyncio.sleep(max(.02, 1 / min(rate, 8) - (time.monotonic() - start)))

    async def run(self):
        while True:
            stream = await self.visit.connection.open_uni()
            await stream.write_all(struct.pack(">I", self.number))
            again = False
            waiting, troubles = True, []
            source = self.frames()
            try:
                async for kind, key, picture in source:
                    if self.crowded() or waiting and not key:
                        if not waiting:
                            troubles = [moment for moment in troubles if time.monotonic() - moment < 12] + [time.monotonic()]
                        waiting = True
                        # Duas vezes em poucos segundos é a rede: uma imagem menor acompanha melhor.
                        if len(troubles) >= 2 and not self.fixed and self.level < len(LEVELS) - 1:
                            self.level += 1
                            again = True
                            break
                        continue
                    waiting = False
                    head = struct.pack(">IBB", len(picture), kind, int(key))
                    self.sent += len(picture) + len(head)
                    await stream.write_all(head + picture)
            finally:
                await source.aclose()
                with contextlib.suppress(Exception):
                    await stream.finish()  # o celular pode já ter saído
            if not again:
                return
            await self.visit.tell(t="qualidade", nivel=self.level)


# --- Um celular --------------------------------------------------------------

class Visit:
    """Um celular, da chegada até a saída."""

    def __init__(self, service: "RemoteService", connection):
        self.service, self.connection = service, connection
        self.id, self.since = str(connection.remote_id()), time.monotonic()
        self.name = "Celular"
        self.screens, self.number, self.monitor = [], 0, None
        self.watching = self.watch = self.figures = self.waiting = None
        self.hand = service.desktop.new_hand()  # o monitor visto e o que está apertado são de cada celular
        self.wants, self.icons = False, set()
        self.writing = asyncio.Lock()
        self.showing = asyncio.Lock()  # só uma exibição é montada ou desfeita por vez

    async def tell(self, **message):
        data = json.dumps(message, ensure_ascii=False).encode()
        async with self.writing:
            await self.out.write_all(struct.pack(">I", len(data)) + data)

    async def hear(self) -> dict:
        size = int.from_bytes(await self.into.read_exact(4), "big")
        if size > LARGEST:
            raise ValueError("Mensagem grande demais.")
        message = json.loads(await self.into.read_exact(size))
        if not isinstance(message, dict):
            raise ValueError("Mensagem inválida.")
        return message

    async def enter(self) -> bool:
        """Só passa o celular pareado aqui. Um novo prova que viu o código na tela deste computador."""
        channel = await self.connection.accept_bi()
        self.out, self.into = channel.send(), channel.recv()
        hello = await self.hear()
        self.name = " ".join(str(hello.get("nome") or "Celular").split())[:40]
        if self.service.admit(self.id, self.name, str(hello.get("segredo") or "")):
            return True
        await self.tell(t="recusado", texto="Este celular não está pareado. No computador, abra o Callas Optimizer, "
                                            "Conexão remota com Android, e leia o código.")
        return False

    async def introduce(self):
        self.service.refresh_card()
        self.screens = await off(self.service.desktop.monitors)
        await self.present()

    async def present(self):
        card = self.service.card  # lida ao fundo: perguntar ao Windows demora, e o celular não espera
        # Onde este computador está agora: com isso o celular não precisa perguntar à internet na próxima vez.
        place = self.service.endpoint.addr()
        await self.tell(
            t="ola", nome=socket.gethostname(), sessao=True,
            telas=[{name: screen[name] for name in ("nome", "rotulo", "largura", "altura")} for screen in self.screens],
            mac=card.get("mac", ""), rede=card.get("rede", ""), alexa=self.service.store.options().get("alexa", ""),
            app=APP_VERSION, sistema="windows", baixar=APP_URL, rele=place.relay_url() or "", enderecos=place.direct_addresses())

    async def act(self, order: dict):
        """Mouse e teclado, em ordem, numa linha de execução só."""
        try:
            await self.service.hands.run(self.service.desktop.do, order, self.hand)
        except (KeyError, ValueError, TypeError, OverflowError):
            pass  # um pedido estranho é ignorado
        except OSError as error:
            if time.monotonic() - self.service.complained > 5:
                self.service.complained = time.monotonic()
                await self.tell(t="erro", texto=LOCKED if self.service.desktop.locked() else str(error))

    async def list_windows(self, figures: bool):
        self.wants = figures
        await self.stop_figures()
        try:
            windows = await off(self.service.desktop.windows)
        except OSError:
            windows = None
        public = None if windows is None else [
            {name: window[name] for name in ("id", "programa", "titulo", "monitor", "minimizada", "arquivo", "classe")}
            for window in windows]
        await self.tell(t="janelas", janelas=public)
        if windows and figures:
            self.figures = asyncio.create_task(self.illustrate(windows))

    async def illustrate(self, windows: list[dict]):
        """Depois da lista, o que ajuda a reconhecer: os ícones e uma miniatura de cada janela."""
        desktop = self.service.desktop
        with contextlib.suppress(OSError, ValueError):
            for window in windows:
                program = window["arquivo"], window["classe"]
                if program not in self.icons and (data := await off(desktop.icon, window)):
                    await self.tell(t="icone", arquivo=program[0], classe=program[1], dados=base64.b64encode(data).decode())
                    self.icons.add(program)
            for window in [window for window in windows if not window["minimizada"]][:24]:
                if data := await off(desktop.thumbnail, window["id"]):
                    await self.tell(t="miniatura", id=window["id"], dados=base64.b64encode(data).decode())

    async def stop_figures(self):
        figures, self.figures = self.figures, None
        if figures is not None:
            figures.cancel()
            await asyncio.gather(figures, return_exceptions=True)

    async def pull(self, window: str):
        await self.stop_figures()
        try:
            came = bool(self.monitor) and await off(self.service.desktop.pull, window, self.monitor)
        except OSError:
            came = False
        await self.tell(t="puxada", certa=came)

    async def show(self, order: dict):
        async with self.showing:
            await self._show(order)

    async def stop_showing(self):
        async with self.showing:
            await self.hide()

    def wait_unlock(self, order: dict):
        """O aplicativo não pede de novo depois de um erro: a imagem volta sozinha quando desbloquearem."""
        self.waiting = asyncio.create_task(self.after_unlock(order))

    async def _show(self, order: dict):
        await self.hide()
        if self.service.desktop.locked():
            await self.tell(t="erro", texto=LOCKED)
            self.wait_unlock(order)
            return
        self.screens = await off(self.service.desktop.monitors)
        screen = next((screen for screen in self.screens if screen["nome"] == order.get("tela")),
                      next(iter(self.screens), None))
        if screen is None:
            await self.tell(t="erro", texto="Nenhum monitor ligado no computador.")
            return
        level = order.get("nivel")
        fixed = level in range(len(LEVELS))
        if not fixed:
            paths = [path for path in self.connection.paths() if path.is_selected]
            level = 1 if paths and paths[0].is_relay else 0
        self.monitor = screen["nome"]
        await self.act({"t": "tela", "lugar": [screen[name] for name in ("x", "y", "largura", "altura")]})
        self.watch = Watch(self, screen, level, fixed)
        await self.tell(t="tela", nome=screen["nome"], largura=screen["largura"], altura=screen["altura"], nivel=level)
        self.watching = asyncio.create_task(self.stream(self.watch))
        self.service.changed()

    async def after_unlock(self, order: dict):
        with contextlib.suppress(Exception):
            while self.service.desktop.locked():
                await asyncio.sleep(1)
            await self.show(order)

    async def stream(self, watch: Watch):
        try:
            await watch.run()
            await self.tell(t="parou")
        except asyncio.CancelledError:
            raise
        except RuntimeError as error:
            await self.tell(t="erro", texto=str(error))
            if self.service.desktop.locked():
                self.wait_unlock({"tela": watch.screen["nome"], **({"nivel": watch.level} if watch.fixed else {})})
        except Exception:
            pass  # a conexão terminou; o laço principal também vê

    async def hide(self):
        waiting, self.waiting = self.waiting, None
        if waiting is not None and waiting is not asyncio.current_task():
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
        watching, self.watching, self.watch = self.watching, None, None
        if watching is not None:
            watching.cancel()
            await asyncio.gather(watching, return_exceptions=True)
            self.service.changed()

    async def power(self, action: str):
        if action not in ("desligar", "reiniciar", "suspender"):
            return
        await self.tell(t="energia", a=action)
        await self.stop_showing()
        await asyncio.sleep(1)  # a resposta chega antes de o Windows começar a fechar
        if error := await off(self.service.desktop.power, action):
            await self.tell(t="erro", texto=error)

    async def talk(self):
        await self.introduce()
        while True:
            # O celular fala a cada 5 segundos: silêncio é rede perdida, e um botão apertado é solto.
            order = await asyncio.wait_for(self.hear(), 16)
            kind = order.get("t")
            if kind in INPUT_ORDERS:
                await self.act(order)
            elif kind == "janelas":
                await self.list_windows(bool(order.get("figuras")))
            elif kind == "puxar":
                await self.pull(str(order.get("id", ""))[:60])
            elif kind == "recebi":
                if self.watch is not None and order.get("v") == self.watch.number:
                    with contextlib.suppress(KeyError, ValueError, TypeError):
                        self.watch.received = int(order["n"])
            elif kind == "ver":
                await self.show(order)
            elif kind == "parar":
                await self.act({"t": "soltar"})
                await self.stop_showing()
            elif kind == "atualizar":
                await self.introduce()
            elif kind == "ping":
                await self.tell(t="pong")
            elif kind == "energia":
                await self.power(order.get("a"))

    async def leave(self):
        # Vai para a fila antes de qualquer espera: solta mesmo se o serviço cancelar o resto.
        released = self.service.hands.run(self.service.desktop.release, self.hand)
        await self.stop_figures()
        await self.hide()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(released, 3)


# --- O serviço ---------------------------------------------------------------

class RemoteService:
    """Roda numa linha de execução própria, dentro do Callas. `on_change` é chamado fora da linha da interface."""

    def __init__(self, store: Store, desktop, on_change=lambda: None, *, local: str | None = None):
        self.store, self.desktop, self.on_change, self.local = store, desktop, on_change, local
        self.visits: set[Visit] = set()
        self.broken_recorders: set[str] = set()
        self.online = False
        self.complained = 0.0
        self.error = ""
        self.endpoint = None
        self.thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ending: asyncio.Event | None = None
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.pairing: dict = {}
        self.hands: Hands | None = None
        self.card: dict = {}
        self.card_read = 0.0
        self.card_task: asyncio.Task | None = None

    # Chamados pela interface ------------------------------------------------

    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def start(self):
        if self.running():
            return
        self.error = ""
        self.ready.clear()
        self.thread = threading.Thread(target=self._thread, name="callas-remoto", daemon=True)
        self.thread.start()

    def stop(self, timeout: float = 8):
        thread = self.thread
        if not thread:
            return
        self.ready.wait(timeout)
        loop, ending = self.loop, self.ending
        if loop and ending:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(ending.set)
        thread.join(timeout)
        self.thread = None

    def pair(self) -> str:
        """O que o código na tela diz. Vale uma vez, por dez minutos."""
        secret = secrets.token_urlsafe(16)
        with self.lock:
            self.pairing = {"segredo": secret, "ate": time.time() + PAIRING_TIME}
        key = load_iroh().SecretKey.from_bytes(self.store.secret_key()).public()
        return f"callasos://parear?id={key}&s={secret}"

    def forget(self, phone: str):
        with self.lock:
            self.store.save_phones([known for known in self.store.phones() if known["id"] != phone])
        self.changed()

    def state(self) -> dict:
        connected = {visit.id for visit in list(self.visits)}
        with self.lock:
            pairing = self.pairing.get("ate", 0) > time.time()
        return {"funcionando": self.running(), "rede": self.online, "erro": self.error, "pareando": pairing,
                "celulares": [{**phone, "conectado": phone["id"] in connected} for phone in self.store.phones()]}

    # Dentro do serviço ------------------------------------------------------

    def admit(self, identity: str, name: str, secret: str) -> bool:
        with self.lock:
            known = self.store.phones()
            if identity in [phone["id"] for phone in known]:
                return True
            fresh = self.pairing.get("segredo") and self.pairing.get("ate", 0) > time.time()
            if not fresh or not hmac.compare_digest(secret.encode(), self.pairing["segredo"].encode()):
                return False
            self.store.save_phones([*known, {"id": identity, "nome": name, "desde": int(time.time())}])
            self.pairing = {}  # um código, um celular (só depois de gravado)
        return True

    def changed(self):
        with contextlib.suppress(Exception):
            self.on_change()

    def _thread(self):
        try:
            asyncio.run(self._serve())
        except Exception as error:
            self.error = str(error) or type(error).__name__
        finally:
            self.online = False
            self.loop = self.ending = self.endpoint = None
            self.ready.set()
            self.changed()

    async def _serve(self):
        iroh = load_iroh()
        self.loop, self.ending = asyncio.get_running_loop(), asyncio.Event()
        iroh.iroh_ffi.uniffi_set_default_event_loop(self.loop)
        settings = {"secret_key": self.store.secret_key(), "alpns": [ALPN]}
        if self.local:  # testes sem internet
            settings.update(preset=iroh.preset_minimal(), relay_mode=iroh.RelayMode.disabled(), bind_addr=self.local)
        else:
            settings["preset"] = iroh.preset_n0()
        self.endpoint = await iroh.Endpoint.bind(iroh.EndpointOptions(**settings))
        self.hands = Hands()
        tasks: set[asyncio.Task] = set()
        working = [asyncio.create_task(self._look()), asyncio.create_task(self._accept(tasks))]
        self.card_read, self.card_task = 0.0, None
        self.refresh_card()
        waiting = asyncio.create_task(self.ending.wait())
        self.ready.set()
        self.changed()
        try:
            done, _ = await asyncio.wait({*working, waiting}, return_when=asyncio.FIRST_COMPLETED)
            if waiting not in done:  # uma das partes parou sozinha: a tela precisa saber
                failure = next((task.exception() for task in done if not task.cancelled()), None)
                raise RuntimeError(str(failure) if failure else "O serviço parou. Desative e ative de novo.")
        finally:
            for task in (*working, waiting, *tasks, self.card_task):
                task.cancel()
            await asyncio.gather(*working, waiting, *tasks, return_exceptions=True)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.endpoint.close(), 5)
            self.hands.close()

    def refresh_card(self):
        """A placa de rede quase não muda: lida ao ligar o serviço e, depois, só quando um celular chega e ela
        tem mais de dez minutos (um, se a última leitura veio vazia). Nada de PowerShell rodando sozinho."""
        age = time.monotonic() - self.card_read
        if self.card_task is not None and (not self.card_task.done() or age < (600 if self.card else 60)):
            return
        self.card_task = asyncio.create_task(self._read_card())

    async def _read_card(self):
        try:
            card = await off(self.desktop.card)
        except Exception:
            card = self.card
        self.card_read = time.monotonic()
        if card != self.card:
            self.card = card
            for visit in list(self.visits):
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(visit.present(), 10)

    async def _accept(self, tasks: set):
        while (incoming := await self.endpoint.accept_next()) is not None:
            if len(tasks) >= MAX_CONNECTIONS:
                await incoming.refuse()
                continue
            task = asyncio.create_task(self._receive(incoming))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def _receive(self, incoming):
        visit = connection = None
        try:
            connecting = await asyncio.wait_for(incoming.accept(), 20)
            connection = await asyncio.wait_for(connecting.connect(), 20)
            visit = Visit(self, connection)
            if not await asyncio.wait_for(visit.enter(), 20):
                await asyncio.sleep(2)  # tempo para a resposta chegar
                return
            self.visits.add(visit)
            self.changed()
            await visit.talk()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass  # o celular saiu
        finally:
            if visit is not None:
                self.visits.discard(visit)
                await visit.leave()
                with contextlib.suppress(Exception):
                    connection.close(0, b"")
                self.changed()

    async def _look(self):
        """A rede subiu ou caiu, e celulares removidos pela pessoa."""
        while True:
            await asyncio.sleep(2)
            online = any(relay.is_connected for relay in self.endpoint.home_relay_status())
            if online != self.online:
                self.online = online
                self.changed()
            try:
                allowed = {phone["id"] for phone in self.store.phones()}
            except OSError:
                continue  # não deu para ler agora: ninguém é desconectado por isso
            for visit in list(self.visits):
                if visit.id not in allowed:
                    with contextlib.suppress(Exception):
                        visit.connection.close(1, b"")
