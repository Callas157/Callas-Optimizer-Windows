"""A tela "Conexão remota com Android": instalar o aplicativo, parear, ligar o PC e a Alexa."""
from __future__ import annotations

from datetime import datetime
import os
import socket
import threading

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

import remote_setup
from remote_service import APP_URL, PAIRING_TIME, RemoteService, Store, alexa_address, qr

RELAY_SITE = "https://getremoterelay.com/account?locale=pt"
SKILL_SITE = "https://www.amazon.com.br/s?k=RemoteRelay&i=alexa-skills"
TRIGGER_SITE = "https://app.voicemonkey.io/routines"
ADDRESS_SITE = "https://app.voicemonkey.io/playground"

STYLE = """
QPushButton#RemoteTab { background: transparent; border: 1px solid #3a3b61; border-radius: 10px; padding: 9px 18px; }
QPushButton#RemoteTab:checked { background: #38347c; border-color: #b87aff; }
QLineEdit#RemoteField { background: #0a1026; border: 1px solid #635e9b; border-radius: 8px; padding: 8px 10px; }
QLabel#RemoteStep { color: #dbe4ff; }
"""

CABLE_STEPS = (
    "No celular, abra Configurações > Sobre o telefone > Informações do software e toque 7 vezes em "
    "Número de compilação. Isso libera as Opções do desenvolvedor.",
    "Volte às Configurações, abra Opções do desenvolvedor (no fim da lista) e ligue Depuração USB.",
    "Conecte o celular ao computador com um cabo que passe dados e clique em Instalar no celular.",
    "Desbloqueie o celular e, na pergunta sobre a depuração USB, toque em Permitir.",
    "Quando terminar, desligue a Depuração USB.",
)


def _label(text: str, kind: str = "Muted") -> QLabel:
    label = QLabel(text)
    label.setObjectName(kind)
    label.setWordWrap(True)
    return label


def _plain(kind: str = "Muted") -> QLabel:
    """Para textos que vêm de fora (nome do celular, erros): nunca são lidos como HTML."""
    label = _label("", kind)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(9)
    layout.addWidget(_label(title, "CardTitle"))
    return frame, layout


def _button(text: str, action, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    if primary:
        button.setObjectName("Primary")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda _checked=False: action())
    return button


def _row(layout, *widgets) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(8)
    for widget in widgets:
        row.addWidget(widget)
    row.addStretch()
    layout.addLayout(row)
    return row


def _eye_icon(hidden: bool) -> QIcon:
    """Olho aberto para mostrar; riscado para voltar a esconder."""
    slash = "" if hidden else '<path d="M4 4l16 16"/>'
    markup = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#e8ecff" '
              'stroke-width="1.7" stroke-linecap="round"><path d="M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5'
              'S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>' + slash + '</svg>')
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(markup.encode())).render(painter)
    painter.end()
    return QIcon(pixmap)


class QrCode(QWidget):
    def __init__(self, name: str, side: int = 210):
        super().__init__()
        self.rows: list[str] = []
        self.setFixedSize(side, side)
        self.setAccessibleName(name)

    def set_text(self, text: str):
        self.rows = qr(text) if text else []
        self.setVisible(bool(self.rows))
        self.update()

    def paintEvent(self, _event):
        if not self.rows:
            return
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("white"))
            cell = self.width() / (len(self.rows) + 8)  # margem de 4 módulos, exigida pelos leitores
            for y, line in enumerate(self.rows):
                for x, dark in enumerate(line):
                    if dark == "1":
                        painter.fillRect(QRectF((x + 4) * cell, (y + 4) * cell, cell + .5, cell + .5), QColor("black"))


class RemotePage(QWidget):
    finished = Signal(object, object, object)  # (quem pediu, resultado, erro)
    progressed = Signal(str)
    service_changed = Signal()

    def __init__(self, desktop_factory, *, folder=None):
        """desktop_factory(caminho do FFmpeg) devolve o objeto que mexe no computador, ou None fora do Windows."""
        super().__init__()
        self.setStyleSheet(STYLE)
        self.desktop_factory = desktop_factory
        self.folder = folder or remote_setup.data_folder()
        self.store = Store(self.folder)
        self.service: RemoteService | None = None
        self.card: dict = {}
        self.code = ""
        self.busy: set[str] = set()
        self.closed = False
        self._phones = None
        self.finished.connect(self._finished)
        self.progressed.connect(lambda text: self.status.setText(text))
        self.service_changed.connect(self.refresh)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self._header(outer)
        tabs = QHBoxLayout()
        tabs.setSpacing(8)
        self.tabs, self.sections = [], []
        for index, (title, build) in enumerate((("1. Instalar no celular", self._install_tab),
                                                ("2. Parear e celulares", self._pair_tab),
                                                ("Ligar o PC e Alexa", self._power_tab))):
            tab = QPushButton(title)
            tab.setObjectName("RemoteTab")
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.clicked.connect(lambda _checked=False, place=index: self.open_tab(place))
            self.tabs.append(tab)
            tabs.addWidget(tab)
            self.sections.append(build())
        tabs.addStretch()
        outer.addLayout(tabs)
        for section in self.sections:
            outer.addWidget(section)
            section.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        outer.addStretch()
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self.refresh)
        self.open_tab(0)
        self.refresh()

    # --- Partes da tela --------------------------------------------------

    def _header(self, outer):
        frame, layout = _card("Controle este PC pelo celular")
        layout.addWidget(_label(
            "Tela, mouse, teclado, janelas entre monitores, desligar, no Wi-Fi ou no 4G. Só entra o celular "
            "que você parear, e a conexão é criptografada de ponta a ponta. Funciona enquanto o Callas estiver aberto "
            "(pode ficar minimizado ou na bandeja, veja Configurações) e o Windows desbloqueado."))
        self.status = _plain()
        layout.addWidget(self.status)
        self.toggle = _button("Ativar conexão remota", self.turn, True)
        _row(layout, self.toggle)
        outer.addWidget(frame)

    def _install_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)
        frame, layout = _card("Pelo QR Code")
        layout.addWidget(_label("Aponte a câmera do celular para o código e abra o link no navegador. O Android vai "
                                "pedir para permitir a instalação: é uma vez só."))
        code = QrCode("Código para baixar o aplicativo")
        code.set_text(APP_URL)
        layout.addWidget(code)
        self.link_status = _plain()
        _row(layout, _button("Copiar o link", lambda: self.copy(APP_URL, "Link copiado.", self.link_status)))
        layout.addWidget(self.link_status)
        layout.addStretch()
        grid.addWidget(frame, 0, 0)
        frame, layout = _card("Pelo cabo USB")
        layout.addWidget(_label("O Callas baixa o aplicativo e instala no celular. Se ele já estiver lá, é atualizado "
                                "e continua pareado."))
        for number, text in enumerate(CABLE_STEPS, 1):
            layout.addWidget(_label(f"{number}. {text}", "RemoteStep"))
        layout.addWidget(_label("A opção está apagada ou o celular recusou? Em Segurança e privacidade, desligue o "
                                "Bloqueador automático e ligue de novo no fim."))
        self.cable_button = _button("Instalar no celular", self.install_by_cable, True)
        _row(layout, self.cable_button)
        self.cable_status = _plain()
        layout.addWidget(self.cable_status)
        layout.addStretch()
        grid.addWidget(frame, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return page

    def _pair_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)
        frame, layout = _card("Parear o celular")
        layout.addWidget(_label("Abra o Callas OS no celular, toque em Ler o código do computador (ou em Adicionar PC, se já houver um) e aponte para o "
                                "código. O aplicativo guarda até 3 computadores; atualize o do celular se ele ainda guardar um só."))
        self.pair_code = QrCode("Código para parear o celular")
        self.pair_code.hide()
        layout.addWidget(self.pair_code)
        self.pair_status = _plain()
        layout.addWidget(self.pair_status)
        self.pair_button = _button("Mostrar o código", self.show_code, True)
        self.copy_code = _button("Copiar o código", lambda: self.copy(
            self.code, "Código copiado. Não mande para ninguém: ele dá acesso ao computador.", self.pair_status))
        self.copy_code.hide()
        _row(layout, self.pair_button, self.copy_code)
        layout.addStretch()
        grid.addWidget(frame, 0, 0)
        frame, layout = _card("Celulares pareados")
        self.phones = QVBoxLayout()
        self.phones.setSpacing(8)
        layout.addLayout(self.phones)
        layout.addStretch()
        grid.addWidget(frame, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return page

    def _power_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)
        frame, layout = _card("Ligar pelo cabo de rede")
        layout.addWidget(_label("A placa de rede fica esperando o sinal com o computador desligado. O Callas também "
                                "desliga a Inicialização rápida do Windows, que costuma impedir isso. Na BIOS, deixe "
                                "Wake on LAN ligado (nas placas ASUS, Power On By PCI-E) e ErP desligado."))
        self.wake_status = _plain()
        layout.addWidget(self.wake_status)
        self.mac = QLineEdit()
        self.mac.setObjectName("RemoteField")
        self.mac.setReadOnly(True)
        self.mac.setFixedWidth(170)
        self.mac.setPlaceholderText("MAC não encontrado")
        self.mac.setAccessibleName("Endereço MAC deste computador")
        self.mac_eye = _button("", self.toggle_mac)
        self.mac_eye.setIconSize(QSize(20, 20))
        self.show_mac(False)
        self.copy_mac = _button("Copiar", lambda: self.copy(self.card.get("mac", ""), "Endereço copiado.",
                                                           self.test_status))
        layout.addWidget(_label("Endereço MAC"))
        _row(layout, self.mac, self.mac_eye, self.copy_mac)
        self.wake_button = _button("Ligar esta opção", self.turn_waking, True)
        self.test_button = _button("Testar o sinal", self.test_signal)
        _row(layout, self.wake_button, self.test_button)
        self.test_status = _plain()
        layout.addWidget(self.test_status)
        layout.addStretch()
        grid.addWidget(frame, 0, 0)

        frame, layout = _card("Ligar de longe, com a Alexa")
        layout.addWidget(_label("No Wi-Fi de casa o aplicativo liga o computador sozinho. Na rua, quem manda o sinal é "
                                "o seu Echo:"))
        steps = (
            ("Abra o RemoteRelay, crie a conta grátis e cadastre o computador com o nome PC. O botão já copia o "
             "endereço MAC: é só colar lá.", "Abrir o RemoteRelay", RELAY_SITE),
            ("Ative a skill RemoteRelay na Alexa e entre com essa mesma conta.", "Abrir a skill na Amazon", SKILL_SITE),
            ("Diga “Alexa, descobrir dispositivos”. Depois clique em Testar o sinal, ao lado, e diga “Alexa, ligar "
             "PC”.", "", ""),
            ("Para o botão do aplicativo ligar o computador da rua: ative na Alexa a skill Voice Monkey (grátis), crie "
             "um gatilho e uma rotina na Alexa que ligue o PC quando ele tocar.", "Abrir a Voice Monkey", TRIGGER_SITE),
            ("No Playground do site, escolha Routine Trigger, o token e o gatilho. Copie o endereço ou o comando curl, "
             "cole abaixo e salve. Ele funciona como uma senha: não mostre a ninguém.", "Abrir o Playground",
             ADDRESS_SITE),
        )
        self.site_status = _plain()
        for number, (text, title, site) in enumerate(steps, 1):
            layout.addWidget(_label(f"{number}. {text}", "RemoteStep"))
            if title:
                _row(layout, _button(title, lambda address=site: self.open_site(address)))
        layout.addWidget(self.site_status)
        self.alexa = QLineEdit()
        self.alexa.setObjectName("RemoteField")
        self.alexa.setEchoMode(QLineEdit.EchoMode.Password)
        self.alexa.setPlaceholderText("https://…  (endereço do gatilho)")
        self.alexa.setAccessibleName("Endereço do gatilho da Alexa")
        self.alexa.returnPressed.connect(self.save_alexa)
        self.save_button = _button("Salvar", self.save_alexa)
        row = QHBoxLayout()
        row.addWidget(self.alexa, 1)
        row.addWidget(self.save_button)
        layout.addLayout(row)
        self.alexa_status = _plain()
        layout.addWidget(self.alexa_status)
        layout.addStretch()
        grid.addWidget(frame, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return page

    # --- Ações -----------------------------------------------------------

    def open_tab(self, place: int):
        for index, (tab, section) in enumerate(zip(self.tabs, self.sections)):
            tab.setChecked(index == place)
            section.setVisible(index == place)

    def show_mac(self, visible: bool):
        self.mac.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        self.mac_eye.setIcon(_eye_icon(not visible))
        text = "Ocultar o endereço MAC" if visible else "Mostrar o endereço MAC"
        self.mac_eye.setToolTip(text)
        self.mac_eye.setAccessibleName(text)

    def toggle_mac(self):
        self.show_mac(self.mac.echoMode() == QLineEdit.EchoMode.Password)

    def shown(self):
        """A pessoa abriu a tela: confere a placa de rede."""
        self.show_mac(False)  # volta a esconder a cada visita
        self.alexa.setText(self.store.options().get("alexa", ""))
        if os.name == "nt":
            self.work("card", lambda: remote_setup.network_card(fresh=True), self._card_read)
        self.refresh()

    def work(self, name: str, job, done, failed=None):
        """Roda `job` fora da linha da interface; um pedido de cada nome por vez."""
        if name in self.busy:
            return
        self.busy.add(name)
        self.refresh()

        def body():
            result = error = None
            try:
                result = job()
            except Exception as problem:
                error = str(problem) or type(problem).__name__
            try:
                self.finished.emit((name, done, failed), result, error)
            except RuntimeError:
                pass  # a janela já fechou

        threading.Thread(target=body, daemon=True).start()

    def _finished(self, asked, result, error):
        name, done, failed = asked
        self.busy.discard(name)
        if self.closed:
            if name == "turn" and result is not None:
                result[0].stop()
            return
        if error is None:
            done(result)
        elif failed:
            failed(error)
        else:
            QMessageBox.warning(self, "Conexão remota", error)
        self.refresh()

    def _activate(self):
        """Fora da linha da interface."""
        remote_setup.secure_folder(self.folder)
        remote_setup.clear_leftovers(self.folder)
        warning = ""
        ffmpeg = None
        try:
            ffmpeg = remote_setup.install_ffmpeg(self.folder, lambda percent: self.progressed.emit(
                f"Baixando o codificador de vídeo (FFmpeg)… {percent}%"))
        except Exception:
            warning = ("Não consegui baixar o FFmpeg: a tela vai aparecer mais lenta no celular. Desative e ative de "
                       "novo para tentar outra vez.")
        desktop = self.desktop_factory(ffmpeg)
        if desktop is None:
            raise RuntimeError("Disponível apenas no Windows.")
        if os.name == "nt":
            try:
                remote_setup.firewall(True)
            except (OSError, RuntimeError):
                warning = warning or "O firewall não foi liberado: fora disso, a conexão funciona por retransmissor."
        self.store.set_option("ativo", True)  # antes de ligar: se não gravar, nada fica no ar
        service = RemoteService(self.store, desktop, self._notify)
        service.start()
        return service, warning

    def _notify(self):
        try:
            self.service_changed.emit()
        except RuntimeError:
            pass

    def _activated(self, result):
        self.service, self.warning = result
        self.clock.start()

    warning = ""

    def turn(self):
        if self.service is None:
            self.status.setText("Preparando a conexão…")
            self.work("turn", self._activate, self._activated)
            return
        service, self.service = self.service, None
        self.code = self.warning = ""
        self.clock.stop()

        def stop():
            service.stop()
            self.store.set_option("ativo", False)
            if os.name == "nt":
                remote_setup.firewall(False)
        self.work("turn", stop, lambda _result: None)

    def autostart(self):
        """Ao abrir o Callas: volta a conexão que a pessoa deixou ativada."""
        if os.name != "nt" or not self.folder.is_dir():
            return

        def check():
            remote_setup.secure_folder(self.folder)
            return bool(self.store.options().get("ativo"))

        def resume(active):
            if active and self.service is None and "turn" not in self.busy:
                self.turn()
        self.work("check", check, resume, lambda _error: None)

    def shutdown(self):
        """O Callas está fechando."""
        self.closed = True
        self.clock.stop()
        service, self.service = self.service, None
        if service:
            service.stop(4)

    def install_by_cable(self):
        self.cable_status.setText("Instalando… Olhe o celular: se ele perguntar, toque em Permitir.")

        def job():
            return remote_setup.install_by_cable(remote_setup.secure_folder(self.folder))

        def done(phone):
            name = f" ({phone})" if phone else ""
            self.cable_status.setText(f"Pronto, o Callas OS está no celular{name}. Agora pareie na aba 2 e desligue "
                                      "a Depuração USB.")
        self.work("cable", job, done, self.cable_status.setText)

    def show_code(self):
        if not self.service:
            self.pair_status.setText("Primeiro ative a conexão remota no botão acima.")
            return
        try:
            self.code = self.service.pair()
        except Exception as error:
            self.pair_status.setText(str(error))
            return
        self.pair_code.set_text(self.code)
        self.pair_status.setText(f"Vale {PAIRING_TIME // 60} minutos e um celular.")
        self.refresh()

    def forget(self, phone: str, name: str):
        box = QMessageBox(QMessageBox.Icon.Question, "Remover celular",
                          f"{name} deixa de alcançar este computador. Para voltar, é só parear de novo.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setTextFormat(Qt.TextFormat.PlainText)  # o nome vem do celular
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        if self.service:
            self.service.forget(phone)
        else:
            self.work("forget", lambda: (remote_setup.secure_folder(self.folder), self.store.save_phones(
                [known for known in self.store.phones() if known["id"] != phone])), lambda _result: None)
        self.refresh()

    def _card_read(self, card):
        self.card = card

    def turn_waking(self):
        card, on = self.card, not self.card.get("liga")
        if not card:
            return
        self.test_status.setText("Configurando a placa de rede…")

        def job():
            remote_setup.secure_folder(self.folder)
            before = remote_setup.set_waking(card, on, self.store.options().get("inicializacao_rapida"))
            self.store.set_option("inicializacao_rapida", before)
            return remote_setup.network_card(fresh=True)

        def done(found):
            self.card = found
            self.test_status.setText("Pronto. Reinicie o computador uma vez antes do primeiro teste desligado."
                                     if found.get("liga") == on else
                                     "A placa não aceitou a mudança. Confira o driver e a BIOS.")
        self.work("wake", job, done, self.test_status.setText)

    def test_signal(self):
        mac = self.card.get("mac")
        if not mac:
            return
        self.test_status.setText("Ouvindo por um minuto… Diga agora: “Alexa, ligar PC”.")

        def done(heard):
            if heard["chegou"]:
                text = ("O sinal chegou. Falta só o teste com o computador desligado. Se não ligar, falta algo na BIOS.")
            elif heard.get("outro"):
                text = ("Chegou um sinal, mas para outro computador. No cadastro, troque o endereço MAC pelo "
                        "deste: use o botão Copiar.")
            else:
                text = "Nenhum sinal chegou em um minuto. Confira o MAC no cadastro e se o Echo está na mesma rede."
            self.test_status.setText(text)

        enabled = self.service is not None

        def job():
            if os.name == "nt":
                remote_setup.firewall(True)
            try:
                return remote_setup.hear_wake_signal(mac)
            finally:
                if os.name == "nt" and not enabled and self.service is None:
                    remote_setup.firewall(False)
        self.work("test", job, done, self.test_status.setText)

    def save_alexa(self):
        try:
            address = alexa_address(self.alexa.text())
        except ValueError as error:
            self.alexa_status.setText(str(error))
            return

        def job():
            remote_setup.secure_folder(self.folder)
            self.store.set_option("alexa", address)

        def done(_result):
            self.alexa.setText(address)
            self.alexa_status.setText("Salvo. No celular, feche e abra o aplicativo Callas OS." if address
                                      else "Endereço apagado.")
        self.work("alexa", job, done, self.alexa_status.setText)

    def open_site(self, address: str):
        if address == RELAY_SITE and self.card.get("mac"):
            QApplication.clipboard().setText(self.card["mac"])
        opened = QDesktopServices.openUrl(QUrl(address))
        self.site_status.setText("Página aberta no navegador." if opened else f"Abra no navegador: {address}")

    def copy(self, text: str, message: str, place: QLabel):
        QApplication.clipboard().setText(text)
        place.setText(message)

    # --- O que a tela mostra ---------------------------------------------

    def refresh(self):
        service = self.service
        state = service.state() if service else None
        turning = "turn" in self.busy
        self.toggle.setEnabled(not turning)
        self.toggle.setText("Desativar conexão remota" if service else "Ativar conexão remota")
        if state:
            connected = next((phone["nome"] for phone in state["celulares"] if phone["conectado"]), "")
            if state["erro"] or not state["funcionando"]:
                text = "A conexão parou. Desative e ative de novo. " + state["erro"]
            elif connected:
                text = f"●  {connected} está conectado agora."
            elif state["rede"]:
                text = f"●  Pronta. No celular, este computador aparece como {socket.gethostname()}."
            else:
                text = "Conectando à internet…"
            self.status.setText(text + ("\n" + self.warning if self.warning else ""))
        elif not turning:
            self.status.setText("Desativada. Nenhum celular alcança este computador.")

        if self.code and (not state or not state["pareando"]):
            self.code = ""
            self.pair_code.set_text("")
            self.pair_status.setText("Código encerrado." if state else "")
        self.copy_code.setVisible(bool(self.code))
        self.pair_button.setText("Gerar outro código" if self.code else "Mostrar o código")
        self._show_phones(state["celulares"] if state else
                          [{**phone, "conectado": False} for phone in self.store.phones()])

        card = self.card
        self.mac.setText(card.get("mac", ""))
        self.mac_eye.setEnabled(bool(card))
        self.copy_mac.setEnabled(bool(card))
        self.wake_button.setEnabled(bool(card.get("cabo")) and "wake" not in self.busy)
        self.wake_button.setText("Desligar esta opção" if card.get("liga") else "Ligar esta opção")
        self.test_button.setEnabled(bool(card) and "test" not in self.busy)
        self.wake_status.setText("" if not card else
                                 "O computador está no Wi-Fi. Para ligar à distância, ele precisa do cabo de rede."
                                 if not card["cabo"] else
                                 "Ligada: a placa está configurada para esperar o sinal." if card["liga"] else
                                 "Desligada: o computador não acorda pela rede.")
        self.cable_button.setEnabled("cable" not in self.busy)
        self.save_button.setEnabled("alexa" not in self.busy)

    def _show_phones(self, phones: list[dict]):
        if phones == self._phones:
            return
        self._phones = phones
        while self.phones.count():
            item = self.phones.takeAt(0).widget()
            if item:
                item.hide()
                item.deleteLater()
        for phone in phones:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            text = _plain()
            since = datetime.fromtimestamp(phone.get("desde", 0)).strftime("%d/%m/%Y")
            text.setText(f"{phone.get('nome', 'Celular')}\n" +
                         ("Conectado agora" if phone["conectado"] else f"Pareado em {since}"))
            row.addWidget(text, 1)
            row.addWidget(_button("Remover", lambda identity=phone["id"], name=phone.get("nome", "Celular"):
                                  self.forget(identity, name)))
            self.phones.addWidget(line)
        if not phones:
            self.phones.addWidget(_label("Nenhum ainda."))
