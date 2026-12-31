# Callas Optimizer - GitHub Releases stable updater.
# A janela principal permanece aberta ate o download e a verificacao terminarem.
[CmdletBinding(DefaultParameterSetName='Check')]
param(
    [Parameter(Mandatory=$true, ParameterSetName='Check')][switch]$Check,
    [Parameter(Mandatory=$true, ParameterSetName='Install')][switch]$Install,
    [Parameter(Mandatory=$true)][string]$CurrentVersion,
    [Parameter(Mandatory=$true)][string]$StatusFile,
    [Parameter(Mandatory=$true, ParameterSetName='Install')][string]$Target,
    [Parameter(Mandatory=$true, ParameterSetName='Install')][ValidateRange(1,2147483647)][int]$WaitPid,
    [switch]$Installed,
    # Atualização automática: instalador sem nenhuma janela.
    [Parameter(ParameterSetName='Install')][switch]$Silent,
    # O Callas estava na bandeja: volta para lá depois de atualizar.
    [Parameter(ParameterSetName='Install')][switch]$Tray
)

$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$Repository='Callas157/Callas-Optimizer-Windows'
$AssetName = if ($Check -or $Installed) { 'Callas_Optimizer_Setup_x64.exe' } else { 'Callas_Optimizer_Windows_x64.exe' }
$ApiUrl='https://api.github.com/repos/'+$Repository+'/releases/latest'
$HomeFolder=Join-Path $env:LOCALAPPDATA 'CallasTeck'
$LogPath=Join-Path $HomeFolder 'atualizacoes.log'
New-Item -ItemType Directory -Path $HomeFolder -Force | Out-Null
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12

function Log([string]$message) {
    try { Add-Content -LiteralPath $LogPath -Encoding UTF8 -Value ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'),$message) } catch {}
}
function Status([string]$value) {
    $dir=Split-Path -Parent $StatusFile
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { throw 'Pasta do status indisponivel.' }
    $tmp=$StatusFile+'.'+[guid]::NewGuid().ToString('N')+'.tmp'
    try {
        [IO.File]::WriteAllText($tmp,$value,[Text.Encoding]::ASCII)
        for ($attempt=1; $attempt -le 5; $attempt++) {
            try {
                if ([IO.File]::Exists($StatusFile)) {
                    [IO.File]::Replace($tmp,$StatusFile,[NullString]::Value)
                } else {
                    [IO.File]::Move($tmp,$StatusFile)
                }
                return
            } catch [IO.IOException] {
                # A leitura do status pela janela pode manter o arquivo aberto por instantes.
                if ($attempt -eq 5) { throw }
                Start-Sleep -Milliseconds 40
            }
        }
    } finally {
        if ([IO.File]::Exists($tmp)) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }
}
function Report-UpdateProgress([int]$percent,[string]$message) {
    try { Status ('PROGRESS|{0}|{1}' -f $percent,$message) }
    catch { Log ('Falha ao informar progresso: '+$_.Exception.Message) }
}
function Get-Latest {
    $headers=@{'User-Agent'='CallasOptimizer-Updater'; 'Accept'='application/vnd.github+json'}
    $release=Invoke-RestMethod -Uri $ApiUrl -Headers $headers -TimeoutSec 20
    if ($release.draft -or $release.prerelease) { throw 'Release nao-estavel.' }
    $tag=[string]$release.tag_name
    if ($tag -cnotmatch '^v[0-9]+\.[0-9]+\.[0-9]+$') { throw 'Tag invalida.' }
    $asset=@($release.assets | Where-Object { $_.name -ceq $AssetName -and $_.state -eq 'uploaded' })
    if ($asset.Count -ne 1) { throw 'Release sem executavel unico.' }
    $expected='https://github.com/'+$Repository+'/releases/download/'+$tag+'/'+$AssetName
    if ([string]$asset[0].browser_download_url -cne $expected) { throw 'URL da release inesperada.' }
    if ([string]$asset[0].digest -cnotmatch '^sha256:[0-9a-fA-F]{64}$') { throw 'Release sem digest SHA-256.' }
    if ([long]$asset[0].size -lt 10000 -or [long]$asset[0].size -gt 250MB) { throw 'Tamanho de executavel inesperado.' }
    return @{Tag=$tag; Version=[version]$tag.Substring(1); Url=$expected; SHA256=([string]$asset[0].digest).Substring(7).ToUpperInvariant(); Size=[long]$asset[0].size}
}
function Confirm-WindowsExe([string]$path,[switch]$Installer) {
    $f=[IO.File]::OpenRead($path)
    try {
        if ($f.Length -lt 1024) { throw 'Executavel invalido.' }
        $r=New-Object IO.BinaryReader($f)
        if ($r.ReadUInt16() -ne 0x5A4D) { throw 'EXE sem cabecalho MZ.' }
        $f.Position=0x3C
        $offset=$r.ReadInt32()
        if ($offset -le 0 -or $offset -ge ($f.Length-24)) { throw 'Cabecalho PE invalido.' }
        $f.Position=$offset
        if ($r.ReadUInt32() -ne 0x00004550) { throw 'Assinatura PE invalida.' }
        $machine = $r.ReadUInt16()
        if ($Installer -and $machine -notin @(0x014c,0x8664)) { throw 'Instalador nao e Windows PE.' }
        if (-not $Installer -and $machine -ne 0x8664) { throw 'Aplicativo nao e Windows x64.' }
    } finally { $f.Dispose() }
}
function Confirm-StagedSetupIdentity([string]$path) {
    # Nome amigavel no prompt UAC mesmo quando o executavel esta sem assinatura.
    # Metadados nao provam autenticidade; SHA256 da Release e validado separadamente.
    if ((Split-Path -Path $path -Leaf) -cne 'Callas Optimizer.exe') {
        throw 'O instalador preparado nao possui nome legivel.'
    }
    $info = (Get-Item -LiteralPath $path -ErrorAction Stop).VersionInfo
    if (-not $info -or [string]$info.FileDescription -eq '') {
        throw 'Instalador sem metadados de identificacao.'
    }
    if ([string]$info.FileDescription.Trim() -cne 'Callas Optimizer' -or
        [string]$info.ProductName.Trim() -cne 'Callas Optimizer') {
        throw 'A identidade do instalador nao corresponde ao Callas Optimizer.'
    }
    Log ('Setup confirmado para UAC: '+$path+'; descricao: '+$info.FileDescription.Trim())
}
function Remove-AbandonedDownloads([string]$root) {
    # Apaga somente arquivos com os nomes criados por este script, sem recursao
    # e sem seguir links, pois a pasta fica no perfil do usuario.
    $limit=(Get-Date).AddDays(-1)
    $link=[IO.FileAttributes]::ReparsePoint
    foreach ($version in @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue)) {
        if ($version.Name -cnotmatch '^v[0-9]+\.[0-9]+\.[0-9]+$' -or ($version.Attributes -band $link)) { continue }
        foreach ($session in @(Get-ChildItem -LiteralPath $version.FullName -Directory -ErrorAction SilentlyContinue)) {
            if ($session.Name -cnotmatch '^[0-9a-f]{32}$' -or ($session.Attributes -band $link) -or
                $session.LastWriteTime -gt $limit) { continue }
            foreach ($name in @('Callas Optimizer.exe',('CallasOptimizer-'+$version.Name+'.exe'))) {
                try { [IO.File]::Delete((Join-Path $session.FullName $name)) } catch {}
            }
            try { [IO.Directory]::Delete($session.FullName) } catch {}
        }
        # Delete so remove pastas vazias.
        try { [IO.Directory]::Delete($version.FullName) } catch {}
    }
}
function Move-Retry([string]$source,[string]$destination) {
    # PyInstaller onefile mantem um processo supervisor vivo por instantes
    # apos a janela fechar. Aguarda a liberacao do arquivo com limite.
    for($i=0; $i -lt 60; $i++) {
        try {
            Move-Item -LiteralPath $source -Destination $destination -ErrorAction Stop
            return
        } catch {
            if ($i -eq 59) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
}
function Download-Verified([hashtable]$latest,[string]$staged) {
    for($attempt=1;$attempt -le 3;$attempt++) {
        try {
            if (Test-Path -LiteralPath $staged) { Remove-Item -LiteralPath $staged -Force }
            $percent=10
            Report-UpdateProgress $percent 'Baixando o arquivo...'
            # Mantenha a requisicao original e observe o tamanho gravado durante a transferencia.
            $request=[PowerShell]::Create()
            try {
                $null=$request.AddCommand('Invoke-WebRequest').AddParameters(@{
                    Uri=$latest.Url; Headers=@{'User-Agent'='CallasOptimizer-Updater'}
                    UseBasicParsing=$true; TimeoutSec=120; OutFile=$staged; ErrorAction='Stop'
                })
                $pending=$request.BeginInvoke()
                while (-not $pending.IsCompleted) {
                    Start-Sleep -Milliseconds 300
                    $file=Get-Item -LiteralPath $staged -ErrorAction SilentlyContinue
                    if (-not $file) { continue }
                    $transferred=[Math]::Min([double]$file.Length / $latest.Size,1.0)
                    $nextPercent=10+[int][Math]::Floor(79*$transferred)
                    if ($nextPercent -gt $percent) {
                        $percent=$nextPercent
                        Report-UpdateProgress $percent 'Baixando o arquivo...'
                    }
                }
                $request.EndInvoke($pending) | Out-Null
            } finally { $request.Dispose() }
            break
        } catch {
            Log ('Download tentativa '+$attempt+': '+$_.Exception.Message)
            if ($attempt -eq 3) { throw }
            Report-UpdateProgress 10 'Tentando baixar novamente...'
            Start-Sleep -Seconds (2*$attempt)
        }
    }
    Report-UpdateProgress 90 'Verificando o arquivo baixado...'
    $file=Get-Item -LiteralPath $staged
    if ($file.Length -ne $latest.Size) { throw 'Tamanho baixado diferente da Release.' }
    $hash=(Get-FileHash -LiteralPath $staged -Algorithm SHA256).Hash.ToUpperInvariant()
    if ($hash -cne $latest.SHA256) { throw 'Falha na validacao SHA-256.' }
    Confirm-WindowsExe $staged -Installer:$Installed
    Log ('Download e validacao PE64/SHA256 concluidos para '+$latest.Tag)
}
function Start-TargetIfClosed([string]$path) {
    $name = [IO.Path]::GetFileNameWithoutExtension($path)
    $running = Get-Process -Name $name -ErrorAction SilentlyContinue |
      Where-Object { [StringComparer]::OrdinalIgnoreCase.Equals($_.Path, $path) }
    if ($running) { return }
    if ($Tray) { Start-Process -FilePath $path -ArgumentList '--tray' -ErrorAction Stop | Out-Null }
    else { Start-Process -FilePath $path -ErrorAction Stop | Out-Null }
}
try {
    if ($CurrentVersion -cnotmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'Versao local invalida.' }
    Report-UpdateProgress 0 'Consultando o GitHub...'
    $latest=Get-Latest
    if ($latest.Version -le [version]$CurrentVersion) {
        Log ('Atualizado: '+$CurrentVersion+', ultima release '+$latest.Tag)
        Status 'CURRENT'
        exit 0
    }
    if ($Check) {
        Log ('Atualizacao disponivel: '+$latest.Tag)
        Status ('AVAILABLE|'+$latest.Tag)
        exit 0
    }
    Report-UpdateProgress 5 'Preparando o download...'
    $fullTarget=[IO.Path]::GetFullPath($Target)
    if (([IO.Path]::GetExtension($fullTarget) -ine '.exe') -or -not (Test-Path -LiteralPath $fullTarget -PathType Leaf)) { throw 'Executavel original nao encontrado.' }
    $targetDir=Split-Path -Parent $fullTarget
    $stageDir=Join-Path $HomeFolder 'updates'
    New-Item -ItemType Directory -Path $stageDir -Force | Out-Null
    Remove-AbandonedDownloads $stageDir
    # A elevacao UAC deve referenciar o nome legivel do produto, nunca um GUID.
    # Nome de pasta por versao evita mistura entre arquivos de Releases distintas.
    $versionDir = Join-Path $stageDir $latest.Tag
    $sessionDir = Join-Path $versionDir ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $sessionDir -Force | Out-Null
    $staged = if ($Installed) {
        Join-Path $sessionDir 'Callas Optimizer.exe'
    } else {
        Join-Path $sessionDir ('CallasOptimizer-'+$latest.Tag+'.exe')
    }
    if ($Installed) {
        try {
            if (-not (Test-Path -LiteralPath (Join-Path $targetDir 'installed.marker') -PathType Leaf)) {
                throw 'Instalacao nao reconhecida pelo Setup.'
            }
            Download-Verified $latest $staged
            Report-UpdateProgress 96 'Preparando o instalador...'
            Confirm-StagedSetupIdentity $staged
            Status 'READY'
            Log ('Setup validado; aguardando fechamento do PID '+$WaitPid)
            $process=Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
            if ($process) { Wait-Process -InputObject $process -Timeout 60 -ErrorAction Stop }
            Log ('Abrindo UAC do instalador: '+(Split-Path -Path $staged -Leaf))
            $mode = if ($Silent) { '/VERYSILENT /SUPPRESSMSGBOXES' } else { '/SILENT' }
            $guard = [IO.File]::Open($staged, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
            try {
                $verified = (Get-FileHash -InputStream $guard -Algorithm SHA256).Hash.ToUpperInvariant()
                if ($verified -cne $latest.SHA256) { throw 'O Setup foi alterado apos a verificacao.' }
                $setup=Start-Process -FilePath $staged -ArgumentList ('/CALLASUPDATE '+$mode+' /NORESTART /CLOSEAPPLICATIONS /SP- /DIR="'+$targetDir+'"') -Verb RunAs -PassThru -ErrorAction Stop
            } finally { $guard.Dispose() }
            $setup.WaitForExit()
            if ($setup.ExitCode -ne 0) { throw ('Setup devolveu codigo '+$setup.ExitCode) }
            if (-not (Test-Path -LiteralPath $fullTarget -PathType Leaf)) { throw 'Executavel ausente apos Setup.' }
            Log ('Setup aplicado: '+$latest.Tag)
            Start-TargetIfClosed $fullTarget
            exit 0
        } catch {
            Log ('Falha no Setup instalado: '+$_.Exception.Message)
            try { if (Test-Path -LiteralPath $fullTarget) { Start-TargetIfClosed $fullTarget } } catch {}
            throw
        } finally {
            Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
            try { [IO.Directory]::Delete($sessionDir) } catch {}
            try { [IO.Directory]::Delete($versionDir) } catch {}
        }
    }
    $neighbor=Join-Path $targetDir ('.callas-update-'+[guid]::NewGuid().ToString('N')+'.exe')
    $backup=$fullTarget+'.backup-'+(Get-Date -Format 'yyyyMMdd-HHmmss')
    $originalMoved=$false
    $ready=$false
    try {
        Download-Verified $latest $staged
        Report-UpdateProgress 96 'Preparando a troca de arquivos...'
        # Copiar para a mesma unidade antes de solicitar o encerramento.
        # Se nao houver permissao de escrita, o programa antigo fica aberto.
        Copy-Item -LiteralPath $staged -Destination $neighbor -ErrorAction Stop
        Confirm-WindowsExe $neighbor
        Status 'READY'
        $ready=$true
        Log ('Arquivo pronto; aguardando fechamento do PID '+$WaitPid)
        $process=Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
        if ($process) { Wait-Process -InputObject $process -Timeout 45 -ErrorAction Stop }
        Start-Sleep -Milliseconds 250
        Move-Retry $fullTarget $backup
        $originalMoved=$true
        Move-Retry $neighbor $fullTarget
        $new=Start-Process -FilePath $fullTarget -PassThru -ErrorAction Stop
        Start-Sleep -Seconds 2
        $new.Refresh()
        if ($new.HasExited) { throw 'Nova versao encerrou imediatamente; recuperando a anterior.' }
        Log ('Atualizacao '+$CurrentVersion+' -> '+$latest.Tag+' concluida. Backup: '+$backup)
        # Preservar os dois backups mais recentes desta instalacao.
        Get-ChildItem -LiteralPath $targetDir -Filter ([IO.Path]::GetFileName($fullTarget)+'.backup-*') -File -ErrorAction SilentlyContinue |
          Sort-Object LastWriteTime -Descending | Select-Object -Skip 2 |
          Remove-Item -Force -ErrorAction SilentlyContinue
    } catch {
        Log ('Falha na etapa de instalacao: '+$_.Exception.Message)
        if ($originalMoved) {
            try {
                if (Test-Path -LiteralPath $fullTarget) { Remove-Item -LiteralPath $fullTarget -Force -ErrorAction Stop }
                Move-Item -LiteralPath $backup -Destination $fullTarget -Force -ErrorAction Stop
                Start-Process -FilePath $fullTarget -ErrorAction Stop | Out-Null
                Log 'Rollback concluido; aplicativo anterior reaberto.'
            } catch { Log ('ERRO CRITICO no rollback: '+$_.Exception.Message+'; backup em '+$backup) }
        }
        throw
    } finally {
        Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $neighbor -Force -ErrorAction SilentlyContinue
    }
} catch {
    Log ('ERRO: '+$_.Exception.Message)
    if ($Install) { Write-Host ('Falha de atualizacao: '+$_.Exception.Message) -ForegroundColor Red }
    try { Status 'ERROR' } catch { Log ('Nao foi possivel gravar status: '+$_.Exception.Message) }
    exit 1
}
