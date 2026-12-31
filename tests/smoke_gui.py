"""Smoke test real de Qt no runner Windows com display offscreen."""
import os
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['CALLAS_SMOKE'] = '1'
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QProgressBar, QPushButton, QSpinBox, QSplitter, QWidget
from app import MainWindow, app_style
from ventoy_usb import EFI_PARTITION_SIZE, UsbDisk, UsbPartition
import windows_actions

app = QApplication(sys.argv)
app.setStyleSheet(app_style())
QSettings('Callas', 'OptimizerWindows').remove('programs/hidden_cards')
QSettings('Callas', 'OptimizerWindows').remove('window')
# Os sensores são simulados aqui para que a consulta em segundo plano
# não interfira nos processos simulados das ferramentas do Windows.
temperature_probe = patch("app.read_temperatures", return_value=(None, None, None))
temperature_probe.start()
win = MainWindow()
win.program_updates_checked = True  # Evita concorrência com a verificação simulada mais abaixo.
win.show()
app.processEvents()
assert win.isVisible()
assert win.version_label.text().startswith("v"), win.version_label.text()
assert win.version_label.mapTo(win, win.version_label.rect().center()).y() > win.height() / 2
assert win.minimumWidth() <= 810
assert len(win.pages) == 19, len(win.pages)
win.goto("remote")
assert win.stack.currentWidget() is win.pages["remote"]
assert win.remote_page.toggle.text() == "Ativar conexão remota" and win.remote_page.service is None
for place in range(3):
    win.remote_page.tabs[place].click()
    assert [section.isVisible() for section in win.remote_page.sections] == [place == 0, place == 1, place == 2]
# O endereço MAC fica oculto até clicar no olho; copiar funciona mesmo oculto.
page = win.remote_page
page.card = {"mac": "A4:BB:6D:12:34:56", "cabo": True, "liga": False}
page.refresh()
assert page.mac.echoMode() == page.mac.EchoMode.Password and page.mac.displayText() != page.mac.text()
page.copy_mac.click()
assert QApplication.clipboard().text() == "A4:BB:6D:12:34:56"
page.mac_eye.click()
assert page.mac.displayText() == "A4:BB:6D:12:34:56"
page.shown()
assert page.mac.echoMode() == page.mac.EchoMode.Password
win.goto("home")
assert not win.findChildren(QSplitter)
header = win.findChild(QLabel, "Header").parentWidget()
logo = next(item.pixmap().toImage() for item in header.findChildren(QLabel) if not item.pixmap().isNull())
last_x, last_y = logo.width() - 1, logo.height() - 1
for x, y in ((0, 0), (last_x, 0), (0, last_y), (last_x, last_y)):
    assert logo.pixelColor(x, y).alpha() == 0, (x, y)
assert logo.pixelColor(last_x // 2, last_y // 2).alpha() == 255
home = win.pages["home"]
hero = home.findChild(QFrame, "Hero")
heading = next(item for item in home.findChildren(QLabel) if item.text() == "Visão geral do sistema")
assert heading.parentWidget() is not hero and heading.mapTo(home.viewport(), QPoint()).y() < hero.y()
rings = {item.accessibleName(): item for item in hero.findChildren(QWidget) if item.accessibleName()}
assert {"Uso de memória RAM", "Uso da CPU", "Uso da GPU", "Armazenamento do sistema"} <= rings.keys()
storage = rings["Armazenamento do sistema"]
assert not hero.findChildren(QProgressBar)
win.update_temperatures(None, (58, 64, 35))
for name, temp in (("Uso da CPU", 58), ("Uso da GPU", 64), ("Armazenamento do sistema", 35)):
    assert f"{temp} °C" in rings[name].accessibleDescription()
win.update_temperatures(None, (None, None, None))
assert "Temperatura indisponível" in rings["Uso da CPU"].accessibleDescription()
disk_usage = SimpleNamespace(total=100 * 1024**3, free=60 * 1024**3)
with patch("app.shutil.disk_usage", return_value=disk_usage):
    win.refresh_system_metrics()
    assert storage.isVisible() and storage.percent == 40
    assert "60.0 GB livres de 100.0 GB" in storage.accessibleDescription()
with patch("app.shutil.disk_usage", side_effect=OSError):
    win.refresh_system_metrics()
    assert storage.isVisible() and storage.percent is None
# GPU sampling is asynchronous; verify the GUI-side result independently.
win.update_gpu_metrics(52, None)
assert rings["Uso da GPU"].percent == 52


update_buttons = [button for button in win.findChildren(QPushButton)
                  if button.text() in ("Verificar atualização", "VERIFICAR AGORA", "Atualizações do Callas")]
assert len(update_buttons) == 1 and update_buttons[0] is win.top_check
with patch.object(win, "_spawn_update"):
    win.top_check.click()
    assert win.stack.currentWidget() is win.pages["updates"]
    win.stop_update_timer()
    win.goto("home")

# Navegação por botões laterais e novo percurso depois de retroceder.
win.goto("clean")
win.goto("gamer")
win.goto("gamer")
win.goto("repair")
QTest.mouseClick(win.pages["repair"].viewport(), Qt.MouseButton.BackButton)
assert win.stack.currentWidget() is win.pages["gamer"]
QTest.mouseClick(win.pages["gamer"].viewport(), Qt.MouseButton.ForwardButton)
assert win.stack.currentWidget() is win.pages["repair"]
QTest.keyClick(win.pages["repair"].viewport(), Qt.Key.Key_Back)
assert win.stack.currentWidget() is win.pages["gamer"]
QTest.keyClick(win.pages["gamer"].viewport(), Qt.Key.Key_Forward)
assert win.stack.currentWidget() is win.pages["repair"]
QTest.mouseClick(win.pages["repair"].viewport(), Qt.MouseButton.BackButton)
QTest.mouseClick(win.pages["gamer"].viewport(), Qt.MouseButton.BackButton)
assert win.stack.currentWidget() is win.pages["clean"]
win.goto("shutdown")
QTest.mouseClick(win.pages["shutdown"].viewport(), Qt.MouseButton.ForwardButton)
assert win.stack.currentWidget() is win.pages["shutdown"]

# Cada aba interna pode ser aberta no Início, e a navegação permanece na mesma janela.
win.goto("home")
shortcuts = {button.accessibleName() or button.text(): button
             for button in win.pages["home"].findChildren(QPushButton)}
home_button = next(button for button in win.findChildren(QPushButton) if button.text() == "Início")
assert home_button.isHidden()
for title, route in (
    ("Programas", "programs"), ("Limpeza Total", "clean"), ("Modo Gamer", "gamer"),
    ("Reparar Windows", "repair"), ("Drivers", "drivers"), ("Rede e DNS", "network"),
    ("Windows Update", "windows_update"), ("Privacidade", "privacy"), ("Desligamento", "shutdown"),
    ("Microsoft Edge", "edge"), ("Menu clássico", "classic"), ("WinUtil", "winutil"),
    ("Ponto de restauração", "restore_point"), ("Restaurar padrões", "restore"),
    ("Acesso remoto", "remote"), ("Registros", "logs"),
):
    assert not shortcuts[title].isHidden(), title
    button = shortcuts[title]
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=QPoint(20, 14))
    app.processEvents()
    assert win.stack.currentWidget() is win.pages[route], (title, route)
    assert home_button.isVisible()
    home_button.click()
    assert win.stack.currentWidget() is win.pages["home"] and home_button.isHidden()
with patch("app.os", SimpleNamespace(name="nt", startfile=Mock())) as windows:
    shortcuts["Inicialização"].click()
    windows.startfile.assert_called_once_with("ms-settings:startupapps")
    assert win.stack.currentWidget() is home
assert shortcuts["Programas"].mapTo(home.viewport(), QPoint()).x() < (
    shortcuts["Limpeza Total"].mapTo(home.viewport(), QPoint()).x()
)
assert "Sobre" not in shortcuts
home.setFocus()
for title in (
    "Programas", "Limpeza Total", "Modo Gamer", "Reparar Windows", "Drivers", "Acesso remoto",
    "Rede e DNS", "Windows Update", "Inicialização", "Privacidade", "Desligamento",
    "Microsoft Edge", "Menu clássico", "WinUtil", "Ponto de restauração", "Restaurar padrões",
    "Registros",
):
    QTest.keyClick(app.focusWidget(), Qt.Key.Key_Tab)
    assert app.focusWidget() is shortcuts[title], (title, app.focusWidget())

# Com a janela reduzida, os atalhos continuam no viewport e a Fênix segue no painel.
win.resize(810, 570)
QTest.qWait(100)  # O Qt recalcula o viewport depois de reorganizar as grades.
assert win.hero_phoenix.isVisible()
ordered_rings = (rings["Uso de memória RAM"], rings["Uso da CPU"], rings["Uso da GPU"], storage)
assert len({ring.mapTo(home.viewport(), ring.rect().center()).y() for ring in ordered_rings}) == 1
assert all(0 < ring.width() <= 152 for ring in ordered_rings)
positions = [ring.mapTo(home.viewport(), QPoint()).x() for ring in ordered_rings]
gaps = [positions[i + 1] - positions[i] - ordered_rings[i].width() for i in range(3)]
assert min(gaps) >= 12, gaps
assert max(gaps) - min(gaps) <= 2, gaps
for ring in ordered_rings:
    left = ring.mapTo(home.viewport(), QPoint()).x()
    assert ring.isVisible() and 0 <= left <= home.viewport().width() - ring.width()
for button in shortcuts.values():
    left = button.mapTo(home.viewport(), QPoint()).x()
    right = left + button.width()
    assert 0 <= left < right <= home.viewport().width(), (
        button.accessibleName() or button.text(), left, right,
        win.width(), home.viewport().width(), home.widget().width(), home.widget().minimumSizeHint().width(),
        win._home_profile, win.home_quick_grid.minimumSize(), win.home_tools_grid.minimumSize(),
        [item.minimumSizeHint().width() for item in win.home_tool_buttons],
    )
assert home.verticalScrollBar().maximum() > 0

win.settings_button.click()
app.processEvents()
assert win.stack.currentWidget() is win.pages["settings"]
assert [box.text() for box in (win.autostart_check, win.minimized_check, win.background_check)] == [
    "Iniciar junto com o Windows", "Iniciar minimizado na bandeja", "Continuar rodando em segundo plano ao fechar"]
# Fora de uma instalação, o início com o Windows fica indisponível.
assert not win.autostart_check.isEnabled() and not win.minimized_check.isEnabled()
assert win.auto_update_check.text() == "Atualizar automaticamente" and not win.auto_update_check.isEnabled()
# Automática: instala sem perguntar, em silêncio, e não repete a mesma versão que falhou.
with patch("app.installed_mode", return_value=True), patch.object(win, "_spawn_update") as spawn, \
        patch("app.confirmar") as asked:
    win.auto_update_check.setEnabled(True)
    win.settings.remove("updates")
    win.settings.setValue("updates/automatic", True)
    win.auto_install("v99.0.0")
    assert "-Silent" in spawn.call_args.args[0] and "-Tray" not in spawn.call_args.args[0]
    asked.assert_not_called()
    assert win.stack.currentWidget() is win.pages["settings"]
    # Queda do PC durante o download não bloqueia a versão.
    assert not win.settings.contains("updates/attempt")
    # Tarefa iniciada durante o download adia o reinício.
    with patch.object(win, "busy_for_update", return_value=True), patch.object(win, "close") as close:
        win.close_to_update()
        close.assert_not_called()
    assert win.update_mode == "" and win.auto_retry_timer.isActive()
    win.auto_retry_timer.stop()
    # O instalador falhou depois de fechar: o app reabre e não tenta de novo em círculo.
    win.auto_install("v99.0.0")
    with patch.object(win, "close", return_value=False):
        win.close_to_update()
    assert win.recently_attempted("v99.0.0")
    win.stop_update_timer(False)
    spawn.reset_mock()
    win.auto_install("v99.0.0")
    spawn.assert_not_called()
    win.settings.setValue("updates/attempt", "v99.0.0|estragado")
    assert not win.recently_attempted("v99.0.0")
    # Sem rede ao ligar: tenta de novo em minutos.
    win.update_manual = False
    win.update_failed("sem rede")
    assert win.auto_retry_timer.isActive()
    win.auto_retry_timer.stop()
    # Download que sempre falha não se repete de 10 em 10 minutos para sempre.
    win.auto_failures = 0
    for cycle in range(7):
        win.auto_retry_timer.stop()
        win.check_update(False)
        win.update_status.parent.mkdir(parents=True, exist_ok=True)
        win.update_status.write_text("AVAILABLE|v99.0.2", encoding="utf-8")
        win.updater_process = None
        win.poll_update()
        win.update_failed("download cortado")
    assert not win.auto_retry_timer.isActive()
    win.settings.remove("updates")
about_buttons = win.pages["settings"].findChildren(QPushButton)
repo_button = next(button for button in about_buttons if button.text() == "Abrir repositório")
assert repo_button.height() <= 36 and repo_button.width() <= repo_button.sizeHint().width(), repo_button.size()
assert repo_button.width() < repo_button.parentWidget().width() // 2
with patch("app.webbrowser.open") as browser:
    repo_button.click()
    browser.assert_called_once_with("https://github.com/Callas157/Callas-Optimizer-Windows")
setup_button = next(button for button in about_buttons if button.text() == "Baixar a versão mais recente")
with patch("app.webbrowser.open") as browser:
    setup_button.click()
    browser.assert_called_once_with("https://github.com/Callas157/Callas-Optimizer-Windows/releases/latest")

win.goto('clean')
assert win.stack.currentWidget() is win.pages['clean']
win.goto('programs')
assert win.stack.currentWidget() is win.pages['programs']
assert len(win.all_program_cards) == 15
assert win.curseforge_card in win.all_program_cards
assert win.wemod_card in win.all_program_cards
assert not win.program_icons['wemod'].pixmap().isNull()
assert win.program_remove_buttons["wemod"].text() == "×"
assert not win.restore_programs_button.isEnabled()
# Ocultar um cartão no meio da primeira linha deve puxar o próximo para a vaga.
nvidia_x = win.nvidia_card.geometry().x()
nvidia_y = win.nvidia_card.geometry().y()
win.program_remove_buttons["nvidia"].click()
app.processEvents()
assert win.discord_card.geometry().x() == nvidia_x
assert win.discord_card.geometry().y() == nvidia_y
win.restore_programs_button.click()
app.processEvents()
assert win.nvidia_card.isVisible() and win.discord_card.isVisible()
win.program_remove_buttons["wemod"].click()
app.processEvents()
assert "wemod" in win.hidden_programs and not win.wemod_card.isVisible()
assert "wemod" in QSettings("Callas", "OptimizerWindows").value("programs/hidden_cards", [])
assert win.restore_programs_button.isEnabled()
win.restore_programs_button.click()
app.processEvents()
assert "wemod" not in win.hidden_programs and win.wemod_card.isVisible()
assert not win.restore_programs_button.isEnabled()
assert not win.program_icons['curseforge'].pixmap().isNull()
assert win.spicetify_card in win.all_program_cards
assert not win.program_icons['spicetify'].pixmap().isNull()
assert win.eartrumpet_card in win.all_program_cards
assert win.windhawk_card in win.all_program_cards
for key in ('eartrumpet', 'windhawk'):
    assert not win.program_icons[key].pixmap().isNull()
assert win.vm_template_button.text() == "PREPARAR / AJUSTAR 2 VMS"
assert win.arch_vm_button.text() == "Criar VM do Arch Linux"
assert callable(win.prepare_virtualbox_templates)
assert win.program_icons["ventoy"].isVisible()
assert not win.program_icons["ventoy"].pixmap().isNull()
assert win.ventoy_secure_boot.isChecked()
usb = UsbDisk(4, "Pendrive de teste", 32 * 1024**3, "test-device", "123", (
    UsbPartition(1, 31 * 1024**3, "G", "volume"),
    UsbPartition(2, EFI_PARTITION_SIZE, "", ""),
))
with patch("app.log_action") as ventoy_log, patch("app.admin", return_value=True), \
        patch("app.list_usb_disks", return_value=[usb]), \
        patch("app.QInputDialog.getItem", return_value=(usb.description, True)), \
        patch("app.confirmar", return_value=True) as consent, \
        patch("app.prepare_ventoy_usb", return_value="Ventoy atualizado.") as write_usb:
    win.ventoy_update.click()
    assert not win.ventoy_prepare.isEnabled() and not win.ventoy_update.isEnabled()
    win.install_update()
    assert "tarefa em andamento" in win.update_note.text()
    deadline = time.monotonic() + 5
    while win.ventoy_thread is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert win.ventoy_thread is None
    assert win.ventoy_prepare.isEnabled() and win.ventoy_progress.value() == 100
    assert win.ventoy_status.text() == "Ventoy atualizado."
    assert usb.description in consent.call_args.args[2]
    assert write_usb.call_args.args == (usb,)
    assert write_usb.call_args.kwargs["update"] and write_usb.call_args.kwargs["secure_boot"]
    ventoy_log.assert_called_once_with("ventoy", "Ventoy atualizado.")
assert all(not card is None for card in win.all_program_cards)
for card in (win.discord_card, win.steam_card, win.epic_card, win.wise_card, win.virtualbox_card):
    assert card in win.all_program_cards
for key in ("steam", "discord", "epic", "medal", "lghub", "wise"):
    assert (root / "assets" / "icons" / f"{key}.png").is_file()
    assert not win.program_icons[key].pixmap().isNull()
# VirtualBox usa um SVG próprio de fallback; quando instalado usa o ícone do EXE.
assert (root / "assets" / "icons" / "virtualbox.svg").is_file()
assert not win.program_icons["virtualbox"].pixmap().isNull()
with patch("app.installed_program", return_value=None):
    win.refresh_program_cards()
    primary, upgrade, bar, status = win.program_controls["discord"]
    assert primary.text() == "Instalar"
    win.installing_program = "discord"
    win.show_program_progress("Baixando…", 42)
    assert primary.isHidden() and not bar.isHidden() and bar.value() == 42
    assert status.text() == "Baixando…"
with patch("app.installed_program", return_value=Path("Discord.exe")):
    win.extra_installer_done(True, "", "discord")
    assert primary.text() == "Abrir" and bar.isHidden() and bar.value() == 100 and not bar.running
    win.program_updates_done(set(), False)
    assert not upgrade.isHidden() and upgrade.text() == "Atualizar"
    assert all(not control[1].isHidden() for key, control in win.program_controls.items() if key != 'spicetify')
    assert win.program_controls['spicetify'][0].text() == 'Reaplicar'
    assert win.program_controls['spicetify'][1].isHidden()
    assert primary.size() == upgrade.size() and primary.width() > 2 * primary.height()
    assert primary.y() == upgrade.y() and primary.x() < upgrade.x()
medal = Path(r"C:\Medal\current\Medal.exe")
with patch("app.installed_program", return_value=medal), patch("app.open_program") as launch:
    win.refresh_program_cards()
    primary, _, _, _ = win.program_controls["medal"]
    assert primary.text() == "Abrir"
    primary.click()
    launch.assert_called_once_with(medal)
for route in ("home", "clean", "gamer", "repair", "programs", "drivers", "updates"):
    win.goto(route)
    assert win.stack.currentWidget() is win.pages[route]

# As ferramentas e a Central usam a largura disponível na janela.
win.resize(1450, 850)
for route, titles in (("repair", ("Reparar imagem com DISM", "Reparar arquivos com SFC", "Examinar disco do sistema")),
                      ("restore", ("Restaurar ajustes do Registro", "Restaurar serviços", "Restaurar ajustes salvos"))):
    win.goto(route)
    app.processEvents()
    page = win.pages[route]
    headings = {item.text(): item for item in page.findChildren(QLabel)}
    positions = [headings[title].mapTo(page.viewport(), QPoint()) for title in titles]
    assert len({point.y() for point in positions}) == 1, (route, positions)
    assert positions[0].x() < positions[1].x() < positions[2].x(), (route, positions)
win.goto("programs")
app.processEvents()
first, second, third, fourth = win.all_program_cards[:4]
assert first.y() == second.y() == third.y() < fourth.y()
normal_card_width = first.width()
win.resize(1920, 850)
app.processEvents()
viewport = win.pages["programs"].viewport()
left = first.mapTo(viewport, QPoint()).x()
right = viewport.width() - third.mapTo(viewport, third.rect().topRight()).x() - 1
heading = win.pages["programs"].findChild(QLabel, "Title")
assert abs(left - right) <= 3 and left > 22, (left, right)
assert heading.mapTo(viewport, QPoint()).x() == left
assert first.y() == second.y() == third.y() < fourth.y()
assert first.width() == normal_card_width <= 395

win.goto("repair")
win.resize(810, 680)
win.goto("programs")
app.processEvents()
assert first.mapTo(win.pages["programs"].viewport(), QPoint()).y() < 260
assert first.y() == second.y() < third.y() == fourth.y()
assert first.height() >= 100, first.size()
for card in win.all_program_cards:
    for item in card.findChildren(QLabel):
        if not item.isHidden():
            assert item.height() >= item.heightForWidth(item.width()), (item.text(), item.size())
    for button in card.findChildren(QPushButton):
        if not button.isHidden():
            assert card.rect().contains(button.mapTo(card, QPoint()) + button.rect().bottomRight())
status = win.program_controls["brave"][3]
status.setText(r"[WinError 5] Acesso negado: C:\Users\very.long.enterprise.username.fl.name\AppData\Local\CallasTeck\Downloads\brave-E7J5wxxG\BraveBrowserStandaloneSetup.exe")
status.show()
app.processEvents()
app.processEvents()
viewport = win.pages["programs"].viewport()
assert first.mapTo(viewport, first.rect().topRight()).x() < viewport.width()
assert first.y() == second.y() < third.y()
status.hide()
win.goto("winutil")
app.processEvents()
execute = next(button for button in win.pages["winutil"].findChildren(QPushButton)
               if "Executar" in button.text())
assert execute.height() <= 36 and execute.width() <= 145
winutil_card = win.native_controls["winutil_open"].widget
assert winutil_card.width() <= 410 and winutil_card.width() >= 2 * winutil_card.height(), winutil_card.size()
viewport = win.pages["winutil"].viewport()
card_bottom = winutil_card.mapTo(viewport, winutil_card.rect().bottomLeft())
logs = next(button for button in win.pages["winutil"].findChildren(QPushButton)
            if button.text() == "Ver registros")
assert card_bottom.x() <= 24
assert 0 < logs.mapTo(viewport, QPoint()).y() - card_bottom.y() <= 25
win.resize(1450, 850)
win.goto("drivers")
app.processEvents()
driver_cards = win.pages["drivers"].findChildren(QFrame, "Card")
assert len(driver_cards) == 2 and all(card.width() >= 2 * card.height() for card in driver_cards)

assert not win.clean_nvidia.isChecked()
with tempfile.TemporaryDirectory() as directory:
    local = Path(directory).resolve()
    dxcache = local / "NVIDIA" / "DXCache"
    dxcache.mkdir(parents=True)
    shader = dxcache / "test.shader"
    shader.write_bytes(b"test")
    icons = local / "IconCache.db"
    icons.write_bytes(b"test")
    win.goto("clean")
    win.clean_user.setChecked(False)
    win.clean_nvidia.setChecked(True)
    win.clean_icons.setChecked(True)
    win.clean_recycle.setChecked(True)
    with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}), patch("app.confirmar", return_value=True):
        with patch("app.empty_recycle_bin", return_value="já vazia"), patch("cleaner.refresh_shell_icons"):
            win.clean_start.click()
            deadline = time.monotonic() + 10
            while win.cleaner is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
    assert win.cleaner is None and win.clean_start.isEnabled()
    assert win.clean_progress.value() == 100 and not win.clean_progress.running
    output = win.clean_output.toPlainText()
    assert "Lixeira: já vazia" in output and "Cache de ícones: 1 removido" in output
    assert not shader.exists() and not icons.exists() and dxcache.is_dir()
win.goto("programs")
win.resize(810, 610)
app.processEvents()
win.showMaximized()
app.processEvents()
assert win.isMaximized(), 'Nao maximizou'
viewport = win.pages["programs"].viewport()
assert first.mapTo(viewport, first.rect().topRight()).x() < viewport.width()
if viewport.width() >= 900:
    assert first.y() == second.y() == third.y() < fourth.y()
    left = first.mapTo(viewport, QPoint()).x()
    right = viewport.width() - third.mapTo(viewport, third.rect().topRight()).x() - 1
    assert abs(left - right) <= 3
win.showNormal()
app.processEvents()
assert first.y() == second.y() < third.y()
# Em segundo plano, o X esconde a janela; Sair encerra de verdade.
win.background_check.setChecked(True)
with patch("app.QSystemTrayIcon.isSystemTrayAvailable", return_value=True):
    assert not win.close()
    assert win.isHidden() and win.tray.isVisible() and not win.home_timer.isActive()
    win.show_window()
    assert win.isVisible()
    exited = []
    win.exited.connect(lambda: exited.append(True))
    win.quit_app()
    assert exited and not win.tray.isVisible()
win.background_check.setChecked(False)
win.quitting = False
win.show()
app.processEvents()
win.close()
print('Navegacao, redimensionamento, maximizar e icones Qt: OK')

# As falhas dos trabalhadores e os conflitos com o atualizador devem aparecer
# na interface sem executar ações do Windows no computador do teste.
worker = MainWindow()
with tempfile.TemporaryDirectory() as directory:
    local = Path(directory).resolve()
    with patch('app.ACTION_HOME', local), patch('app.os', SimpleNamespace(name='nt')), \
            patch('app.confirmar', return_value=True), patch('app.admin', return_value=False), \
            patch('app.ElevatedAction') as elevate, \
            patch('app.QMessageBox.warning') as warning, patch('app.QMessageBox.information') as info:
        card = worker.native_controls['repair_disk']
        run, progress, stack, status = card.button, card.progress, card.execution, card.status
        worker.goto('repair')
        worker.show()
        elevate.return_value.poll.side_effect = [None, None, 0, None, 7]
        run.click()
        app.processEvents()
        assert stack.currentWidget() is progress and progress.value() == 0 and progress.running
        previous_frame = progress.grab().toImage()
        deadline = time.monotonic() + .09
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert progress.grab().toImage() != previous_frame
        intermediate = worker.native_report.with_suffix('.progress')
        intermediate.write_text('{"percent": 62}', encoding='utf-8')
        worker.poll_native_action()
        assert progress.value() == 62
        intermediate.write_text('{parcial', encoding='utf-8')
        worker.poll_native_action()
        assert progress.value() == 62 and progress.running
        outcome = {"ok": True, "message": "O Windows verificou o sistema de arquivos e não encontrou problemas.\n" + "Registro de arquivo\n" * 100}
        worker.native_report.write_text(json.dumps(outcome, ensure_ascii=False), encoding='utf-8')
        worker.poll_native_action()
        assert worker.native_timer is None and not intermediate.exists()
        assert progress.value() == 100 and not progress.running
        assert 'não encontrou problemas' in status.text() and len(status.text()) < 450
        assert stack.currentWidget() is run and run.isEnabled()
        run.click()
        worker.native_report.with_suffix('.progress').write_text('{"percent": 30}', encoding='utf-8')
        worker.poll_native_action()
        worker.poll_native_action()
        assert worker.native_timer is None and progress.value() == 30 and not progress.running
        assert '7' in status.text() and stack.currentWidget() is run
        warning.assert_not_called()
        info.assert_not_called()

    backup_path = local / "actions_backup.json"
    game_mode = "CU|Software\\Microsoft\\GameBar|AutoGameModeEnabled"
    with patch("windows_actions.BACKUP", backup_path), patch("app.ACTION_HOME", local), \
            patch("app.os", SimpleNamespace(name="nt")), patch("app.confirmar", return_value=True), \
            patch("app.subprocess.Popen") as spawn:
        worker.goto("gamer")
        card = worker.native_controls["gamer_on"]
        assert card.button.text() == "Aplicar"
        assert "gamer_off" not in worker.native_controls
        spawn.return_value.poll.return_value = 0
        card.button.click()
        assert worker.native_code == "gamer_on" and card.execution.currentWidget() is card.progress
        backup_path.write_text(json.dumps({"reg": {game_mode: {"found": False}}}), encoding="utf-8")
        worker.native_report.write_text('{"ok": true, "message": "Salvo."}', encoding="utf-8")
        worker.poll_native_action()
        assert card.button.text() == "Reverter" and card.execution.currentWidget() is card.button

        with patch("app.os", os):
            reopened = MainWindow()
        assert reopened.native_controls["gamer_on"].button.text() == "Reverter"
        reopened.close()
        card.button.click()
        assert worker.native_code == "gamer_off" and card.execution.currentWidget() is card.progress
        worker.native_report.write_text('{"ok": false, "message": "Falhou."}', encoding="utf-8")
        worker.poll_native_action()
        assert card.button.text() == "Reverter" and card.execution.currentWidget() is card.button
        card.button.click()
        backup_path.unlink()
        worker.native_report.write_text('{"ok": true, "message": "Restaurado."}', encoding="utf-8")
        worker.poll_native_action()
        assert card.button.text() == "Aplicar" and card.execution.currentWidget() is card.button

    with patch("app.ACTION_HOME", local), patch("app.os", SimpleNamespace(name="nt")), \
            patch("app.confirmar", return_value=True), patch("app.edge_installed") as edge_installed, \
            patch("app.admin", return_value=True), \
            patch("app.ElevatedAction") as elevate, patch("app.subprocess.Popen") as spawn:
        edge_installed.return_value = True
        elevate.return_value.poll.return_value = 0
        spawn.return_value.poll.return_value = 0
        worker.goto("edge")
        card = worker.native_controls["edge_uninstall"]
        assert card.button.text() == "Remover"
        card.button.click()
        assert worker.native_code == "edge_uninstall"
        elevate.assert_not_called()
        spawn.assert_called_once()
        edge_installed.return_value = False
        worker.native_report.write_text('{"ok": true, "message": "Removido."}', encoding="utf-8")
        worker.poll_native_action()
        assert card.button.text() == "Restaurar" and card.execution.currentWidget() is card.button
        card.button.click()
        assert worker.native_code == "edge_restore"
        edge_installed.return_value = True
        worker.native_report.write_text('{"ok": true, "message": "Restaurado."}', encoding="utf-8")
        worker.poll_native_action()
        assert card.button.text() == "Remover" and card.execution.currentWidget() is card.button

    provider = {}
    with patch("app.dns_provider_status", side_effect=lambda: dict(provider)), \
            patch("app.ACTION_HOME", local), patch("app.os", SimpleNamespace(name="nt")), \
            patch("app.confirmar", return_value=True), patch("app.admin", return_value=False), \
            patch("app.ElevatedAction") as elevate:
        cloudflare = worker.native_controls["dns_cloudflare"]
        google = worker.native_controls["dns_google"]

        def wait_dns():
            deadline = time.monotonic() + 2
            while (not cloudflare.button.isEnabled() or not google.button.isEnabled()) and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            assert cloudflare.button.isEnabled() and google.button.isEnabled()

        def finish_dns(selected):
            provider.clear()
            if selected:
                provider[selected] = False
            worker.native_report.write_text('{"ok": true, "message": "DNS confirmado."}', encoding="utf-8")
            worker.poll_native_action()
            wait_dns()

        elevate.return_value.poll.return_value = 0
        worker.goto("network")
        wait_dns()
        assert "dns_auto" not in worker.native_controls
        assert cloudflare.button.text() == google.button.text() == "Aplicar"
        cloudflare.button.click()
        assert worker.native_code == "dns_cloudflare"
        assert cloudflare.execution.currentWidget() is cloudflare.progress
        finish_dns("dns_cloudflare")
        assert cloudflare.button.text() == "Reverter"
        assert cloudflare.execution.currentWidget() is cloudflare.button
        assert google.button.text() == "Aplicar"
        google.button.click()
        assert worker.native_code == "dns_google"
        finish_dns("dns_google")
        assert cloudflare.button.text() == "Aplicar"
        assert google.button.text() == "Reverter"
        google.button.click()
        assert worker.native_code == "dns_google_auto"
        finish_dns(None)
        assert cloudflare.button.text() == google.button.text() == "Aplicar"
        assert google.status.text().startswith("Concluído.")
        worker.update_dns_actions(worker.dns_status_request, {"dns_cloudflare": True, "dns_google": True})
        assert cloudflare.button.text() == google.button.text() == "Reverter"
        assert not worker.dns_apply_buttons["dns_google"].isHidden()
        worker.dns_apply_buttons["dns_google"].click()
        assert worker.native_code == "dns_google"
        finish_dns("dns_google")
        assert worker.dns_apply_buttons["dns_google"].isHidden()
        assert cloudflare.status.isHidden()
        worker.update_dns_actions(worker.dns_status_request, None)
        assert not google.button.isEnabled()
        assert "Não foi possível consultar o DNS" in worker.status_label.text()

    deadline = [None]
    with patch("windows_actions._read_shutdown_deadline", side_effect=lambda: deadline[0]), \
            patch("windows_actions._write_shutdown_deadline", side_effect=lambda value: deadline.__setitem__(0, value)), \
            patch("windows_actions.cmd", return_value="OK"), \
            patch("app.ACTION_HOME", local), patch("app.confirmar", return_value=True), \
            patch("app.subprocess.Popen") as spawn:
        worker.goto("shutdown")
        timer_card = worker.native_controls["shutdown_custom"]
        assert timer_card.button.text() == "Configurar"
        seen = {}

        def choose_time():
            dialog = app.activeModalWidget()
            if not isinstance(dialog, QDialog):
                worker.close()
                return
            picker = dialog.findChild(QSpinBox)
            controls = {button.text(): button for button in dialog.findChildren(QPushButton)}
            if picker is None or not {"60 min", "Agendar"} <= controls.keys():
                dialog.reject()
                return
            seen["centered"] = (dialog.geometry().center() - worker.frameGeometry().center()).manhattanLength() < 20
            controls["60 min"].click()
            seen["preset"] = picker.value()
            picker.setValue(35)
            QTest.keyClick(picker, Qt.Key.Key_Return)
            if dialog.isVisible():
                seen["enter_submitted"] = False
                dialog.reject()
            else:
                seen["enter_submitted"] = True

        spawn.return_value.poll.return_value = 0
        with patch("app.os", SimpleNamespace(name="nt")):
            QTimer.singleShot(0, choose_time)
            timer_card.button.click()
        assert seen == {"centered": True, "preset": 60, "enter_submitted": True}, seen
        assert spawn.call_args.args[0][-2:] == ["--shutdown-minutes", "35"]
        assert timer_card.execution.currentWidget() is timer_card.progress

        windows_actions.shutdown(35)
        worker.native_report.write_text('{"ok": true, "message": "Agendado."}', encoding="utf-8")
        worker.poll_native_action()
        assert timer_card.title.text() == "Desligando em 35 minutos"
        assert timer_card.button.text() == "Reagendar"

        deadline[0] -= 30 * 60_000_000_000
        restored = MainWindow()
        restored.goto("shutdown")
        restored_card = restored.native_controls["shutdown_custom"]
        assert restored_card.title.text() == "Desligando em 5 minutos"
        deadline[0] -= 60_000_000_000
        restored.shutdown_countdown.timeout.emit()
        assert restored_card.title.text() == "Desligando em 4 minutos"
        with patch("app.os", SimpleNamespace(name="nt")):
            restored.native_controls["shutdown_cancel"].button.click()
        windows_actions.shutdown(None)
        restored.native_report.write_text('{"ok": true, "message": "Cancelado."}', encoding="utf-8")
        restored.poll_native_action()
        assert restored_card.title.text() == "Desligamento personalizado"
        assert restored_card.button.text() == "Configurar"
        restored.close()

    worker.update_mode = 'install'
    worker.update_timer = Mock()
    worker.update_status = local / 'check.status'
    worker.update_progress.begin()
    worker.update_status.write_text('PROGRESS|41|Baixando o instalador...', encoding='ascii')
    worker.updater_process = Mock()
    worker.updater_process.poll.return_value = None
    worker.poll_update()
    assert worker.update_progress.value() == 41 and worker.update_progress.running
    assert 'Baixando' in worker.update_note.text()
    worker.update_status.write_text('CURRENT', encoding='ascii')
    worker.updater_process = Mock()
    worker.updater_process.poll.return_value = 0
    with patch('app.QMessageBox.warning') as warning:
        worker.poll_update()
        warning.assert_not_called()
    assert worker.update_mode == ''
    assert worker.update_progress.value() == 100 and not worker.update_progress.running
    assert worker.update_note.text() == 'Você está na versão mais recente.'

    worker.update_mode = 'check'
    worker.update_timer = Mock()
    worker.update_progress.begin()
    worker.update_status.write_text('PROGRESS|0|Consultando o GitHub...', encoding='ascii')
    worker.updater_process = Mock()

    def finish_update_check():
        worker.update_status.write_text('AVAILABLE|v99.0.0', encoding='ascii')
        return 0

    worker.updater_process.poll.side_effect = finish_update_check
    with patch('app.confirmar', return_value=False) as offer_update:
        worker.poll_update()
        offer_update.assert_called_once()
    assert worker.update_note.text() == 'Disponível: v99.0.0'

worker.vm_template_thread = Mock()
worker.vm_template_thread.isRunning.return_value = True
with patch('app.QMessageBox.information') as info:
    worker.install_update()
    info.assert_not_called()
assert 'tarefa em andamento' in worker.update_note.text()
worker.vm_template_thread = None
worker.update_mode = 'install'
with patch('app.get_vboxmanage') as get_vbox:
    worker.prepare_virtualbox_templates()
    get_vbox.assert_not_called()
worker.update_mode = ''
def confirm_while_update_starts(*args):
    worker.update_mode = 'install'
    return True

with patch('app.confirmar', side_effect=confirm_while_update_starts), \
        patch('app.known_temp_folders', return_value=[Path(tempfile.gettempdir())]), \
        patch('app.CleanerThread') as start:
    worker.start_clean()
    start.assert_not_called()
worker.update_mode = ''

# Sem pendrive, a busca do Ventoy informa o usuário em vez de falhar.
for update, expected in ((True, 'Nenhum pendrive Ventoy'), (False, 'Nenhum pendrive USB')):
    worker.ventoy_thread = SimpleNamespace(update=update, secure_boot=True)
    worker.choose_ventoy_usb([], '')
    assert expected in worker.ventoy_status.text()

# Fechar durante o download pede confirmação e encerra o atualizador.
updater = Mock()
updater.poll.return_value = None
worker.updater_process = updater
worker.update_mode = 'install'
with patch('app.confirmar', return_value=False):
    assert not worker.close()
updater.terminate.assert_not_called()
assert worker.update_mode == 'install'
with patch('app.confirmar', return_value=True):
    assert worker.close()
updater.terminate.assert_called_once()
assert worker.update_mode == ''
temperature_probe.stop()
print('Execução e relato de tarefas, convivência com a atualização: OK')
