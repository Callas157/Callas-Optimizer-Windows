#!/usr/bin/env python3
"""Gera Callas Optimizer Windows x64 via PyInstaller em runner Windows.

Apenas instalador: pasta do app com DLLs (onedir), evitando extracao _MEI a cada abertura.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if os.name != 'nt':
    raise SystemExit('O executavel Windows deve ser compilado em Windows x64 (GitHub Actions).')

# O mesmo icone Fen ix e rasterizado nas resolucoes do Windows.
from make_icon import make_ico
icon_file = ROOT / 'assets/icons/callas.ico'
make_ico(ROOT / 'assets/icons/phoenix-approved.png', icon_file)
assert icon_file.read_bytes()[:4] == b'\x00\x00\x01\x00', 'Arquivo ICO invalido'

version = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
numbers = tuple(int(part) for part in version.split('.')) + (0,)
(ROOT / 'build').mkdir(exist_ok=True)
version_file = ROOT / 'build/version_info.txt'
version_file.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1),
  kids=[
    StringFileInfo([StringTable('041604B0', [
      StringStruct('CompanyName', 'CallasTeck'),
      StringStruct('FileDescription', 'Callas Optimizer'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('ProductName', 'Callas Optimizer'),
      StringStruct('ProductVersion', '{version}'),
      StringStruct('OriginalFilename', 'Callas_Optimizer_Windows_x64.exe')])]),
    VarFileInfo([VarStruct('Translation', [0x0416, 1200])])
  ])
""", encoding='utf-8')
source = ROOT / 'src'
args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--onedir', '--contents-directory', '_internal', '--windowed', '--noupx', '--uac-admin',
        '--name', 'Callas_Optimizer_Windows_x64', '--icon', str(icon_file),
        '--version-file', str(version_file),
        '--hidden-import', 'PySide6.QtSvg',
        '--hidden-import', 'remote_windows',
        '--collect-all', 'iroh',
        '--distpath', str(ROOT / 'dist'),
        '--workpath', str(ROOT / 'build'),
        '--specpath', str(ROOT / 'build')]
for file in ('updater.ps1', 'extensions.ps1', 'undo_extensions.ps1'):
    args += ['--add-data', f'{source / file}{os.pathsep}runtime']
args += ['--add-data', f'{ROOT / "assets/icons"}{os.pathsep}assets/icons']
args += ['--add-data', f'{ROOT / "assets/optima-approved-preview.jpg"}{os.pathsep}assets']
args += [str(source / 'app.py')]
subprocess.run(args, cwd=ROOT, check=True)
exe = ROOT / 'dist/Callas_Optimizer_Windows_x64/Callas_Optimizer_Windows_x64.exe'
assert (exe.parent / '_internal' / 'python312.dll').is_file(), 'python312.dll nao incluido no pacote'
assert (exe.parent / '_internal' / 'PySide6').is_dir(), 'Qt nao incluido no pacote'
# A interface usa QWidgets sem OpenGL e nao carrega traducoes do Qt.
qt = exe.parent / '_internal/PySide6'
removed = 0
for unused in (qt / 'opengl32sw.dll', *(qt / 'translations').glob('*.qm')):
    if unused.is_file():
        removed += unused.stat().st_size
        unused.unlink()
print(f'Arquivos do Qt sem uso removidos do pacote: {removed} bytes')
size = exe.stat().st_size
if size > 100 * 1024 * 1024:
    raise SystemExit(f'EXE de {size} bytes ultrapassa o limite de 100 MiB do updater da versao 8.9.1.')
sha = hashlib.sha256(exe.read_bytes()).hexdigest()
print(f'PE64 Windows: {exe.name} ({size} bytes) SHA256={sha}')
