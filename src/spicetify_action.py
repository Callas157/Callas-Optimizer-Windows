"""Install and repair Spicetify in the interactive, non-elevated user session."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from extra_installers import NO_WINDOW, powershell_path, powershell_env

# The elevated Callas process only launches a fixed command through Explorer.
# The user-session process downloads and modifies Spotify, never the elevated one.
WORKER = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Find-Spicetify {
    $paths = @(
        "$env:LOCALAPPDATA\spicetify\spicetify.exe",
        "$env:USERPROFILE\spicetify-cli\spicetify.exe",
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links\spicetify.exe"
    )
    foreach ($path in $paths) {
        if (Test-Path -LiteralPath $path -PathType Leaf) { return $path }
    }
    $package = Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Spicetify.Spicetify_*\spicetify.exe" -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($package) { return $package.FullName }
    return $null
}
function Invoke-Spice([string[]]$arguments) {
    & $script:spice @arguments | Out-Host
    return $LASTEXITCODE
}
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Spicetify precisa executar sem elevação administrativa.'
    }
    if ($identity.User.Value -ne $expectedSid) { throw 'Sessão de usuário diferente.' }
    $spice = Find-Spicetify
    if (-not $spice) {
        $winget = Get-Command winget.exe -CommandType Application -ErrorAction Stop
        & $winget.Source install --id Spicetify.Spicetify --exact --source winget --scope user --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "WinGet falhou: $LASTEXITCODE" }
        $spice = Find-Spicetify
        if (-not $spice) { throw 'Spicetify não localizado após a instalação.' }
    }
    if ((Invoke-Spice @('backup','apply')) -ne 0) {
        # Update the CLI only if normal reapplication fails. Preserve user config.
        if ($spice -like "$env:LOCALAPPDATA\Microsoft\WinGet\*") {
            $winget = Get-Command winget.exe -CommandType Application -ErrorAction Stop
            & $winget.Source upgrade --id Spicetify.Spicetify --exact --source winget --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
            $code = $LASTEXITCODE
            if ($code -ne 0 -and $code -ne -1978335189) { throw "Atualização do Spicetify falhou: $code" }
        } else {
            if ((Invoke-Spice @('upgrade')) -ne 0) { throw 'Não foi possível atualizar o Spicetify.' }
        }
        $spice = Find-Spicetify
        if (-not $spice -or (Invoke-Spice @('backup','apply')) -ne 0) {
            throw 'Não foi possível reaplicar. Abra o Spotify e faça login; confira também a compatibilidade da versão.'
        }
    }
    $result = @{ok=$true;message='Spicetify reaplicado ao Spotify.'}
} catch {
    $result = @{ok=$false;message=$_.Exception.Message}
}
$result | ConvertTo-Json -Compress | Set-Content -LiteralPath ($status + '.tmp') -Encoding UTF8
Move-Item -LiteralPath ($status + '.tmp') -Destination $status -Force
"""
def _encoded(command: str) -> str:
    return base64.b64encode(command.encode("utf-16le")).decode("ascii")

def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"

def install_or_reapply(notify) -> str:
    if os.name != "nt":
        raise OSError("Disponível apenas no Windows.")
    notify("Instalando ou reaplicando Spicetify na sessão do Spotify…", -1)
    ps = str(powershell_path())
    base = [ps, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
    with tempfile.TemporaryDirectory(prefix="callas-spicetify-") as folder:
        status = Path(folder) / "status.json"
        # Obtain the SID of the elevated caller and pass it to the limited worker.
        sid = subprocess.run(base + [_encoded("[Security.Principal.WindowsIdentity]::GetCurrent().User.Value")],
                             check=True, capture_output=True, text=True, timeout=20,
                             creationflags=NO_WINDOW, env=powershell_env()).stdout.strip()
        worker = "$status=" + _quote(str(status)) + ";$expectedSid=" + _quote(sid) + ";" + WORKER
        args = "-NoLogo -NoProfile -NonInteractive -EncodedCommand " + _encoded(worker)
        launch = (
            "$ErrorActionPreference='Stop';"
            "$shell=New-Object -ComObject Shell.Application;"
            "$loc=0;$root=0;$hwnd=0;"
            "$desktop=$shell.Windows().FindWindowSW([ref]$loc,[ref]$root,8,[ref]$hwnd,1);"
            "if (!$desktop) { throw 'Sessão do Explorer indisponível.' };"
            "$desktop.Document.Application.ShellExecute(" + _quote(ps) + "," +
            _quote(args) + ",'','open',0)"
        )
        subprocess.run(base + [_encoded(launch)], check=True, timeout=30,
                       creationflags=NO_WINDOW, env=powershell_env())
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if status.is_file():
                result = json.loads(status.read_text(encoding="utf-8-sig"))
                if result.get("ok") is True:
                    return str(result["message"])
                raise RuntimeError(str(result.get("message", "Falha ao reaplicar Spicetify.")))
            time.sleep(0.5)
        raise RuntimeError("Spicetify não retornou resultado. Confira o Spotify e tente novamente.")
