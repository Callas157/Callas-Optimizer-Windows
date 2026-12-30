; Callas Optimizer Setup Windows 11 x64
#define MyAppName "Callas Optimizer"
#define MyAppExe "Callas_Optimizer_Windows_x64.exe"
#define MyAppVersion GetEnv("CALLAS_VERSION")
#if MyAppVersion == ""
  #error CALLAS_VERSION nao definida
#endif
#define MyShortcutIconDir "icons-" + MyAppVersion
[Setup]
AppId={{33D8076A-342F-4AF7-8D18-1885BF08FC04}
AppName={#MyAppName}
VersionInfoDescription=Callas Optimizer
VersionInfoProductName=Callas Optimizer
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany=CallasTeck
AppVersion={#MyAppVersion}
AppPublisher=CallasTeck
AppPublisherURL=https://github.com/Callas157/Callas-Optimizer-Windows
AppSupportURL=https://github.com/Callas157/Callas-Optimizer-Windows/issues
AppUpdatesURL=https://github.com/Callas157/Callas-Optimizer-Windows/releases/latest
DefaultDirName={autopf}\Callas Optimizer
DefaultGroupName=Callas Optimizer
DisableProgramGroupPage=yes
PrivilegesRequired=admin
; Limite do Qt 6.9. O alvo testado continua sendo o Windows 11.
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
SetupIconFile=..\assets\icons\callas.ico
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\CallasOptimizer.ico
OutputDir=..\dist
OutputBaseFilename=Callas_Optimizer_Setup_x64
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
[Tasks]
Name: "desktopicon"; Description: "Criar atalho na area de trabalho"; GroupDescription: "Atalhos:"; Flags: unchecked
[InstallDelete]
; Bibliotecas de versoes anteriores nao podem se misturar com as atuais.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsCallasInstalled
[Files]
Source: "..\dist\Callas_Optimizer_Windows_x64\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\assets\icons\callas.ico"; DestDir: "{app}"; DestName: "CallasOptimizer.ico"; Flags: ignoreversion
Source: "..\assets\icons\callas.ico"; DestDir: "{app}\{#MyShortcutIconDir}"; DestName: "CallasOptimizer.ico"; Flags: ignoreversion
Source: "installed.marker"; DestDir: "{app}"; Flags: ignoreversion
Source: "close_running_app.ps1"; Flags: dontcopy
[Icons]
Name: "{autoprograms}\Callas Optimizer"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyShortcutIconDir}\CallasOptimizer.ico"; AppUserModelID: "CallasTeck.CallasOptimizer.Windows"
Name: "{autodesktop}\Callas Optimizer"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyShortcutIconDir}\CallasOptimizer.ico"; AppUserModelID: "CallasTeck.CallasOptimizer.Windows"; Tasks: desktopicon
[Registry]
Root: HKLM; Subkey: "Software\CallasTeck"; Flags: uninsdeletekeyifempty
Root: HKLM; Subkey: "Software\CallasTeck\CallasOptimizer"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletekey
[UninstallDelete]
; Chave, celulares pareados e programas baixados pela conexao remota.
Type: filesandordirs; Name: "{commonappdata}\CallasOptimizerRemoto"
[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Callas Optimizer - Conexao remota"""; Flags: runhidden; RunOnceId: "CallasRemoteFirewall"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""Callas Optimizer - Iniciar com o Windows"" /F"; Flags: runhidden; RunOnceId: "CallasAutostartTask"
[Run]
Filename: "{app}\{#MyAppExe}"; Description: "Iniciar Callas Optimizer"; Flags: shellexec nowait postinstall skipifsilent; Check: not IsCallasUpdate

[Code]
var
  RaisedUpdateWizard: Boolean;
  QueuedUpdateInstall: Boolean;

function SetWindowPos(Window, InsertAfter: HWND; X, Y, Width, Height: Integer; Flags: Cardinal): Boolean;
  external 'SetWindowPos@user32.dll stdcall';
function SetForegroundWindow(Window: HWND): Boolean;
  external 'SetForegroundWindow@user32.dll stdcall';
function PostMessageW(Window: HWND; Msg: Cardinal; WParam, LParam: LongWord): Boolean;
  external 'PostMessageW@user32.dll stdcall';

function IsCallasUpdate: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/CALLASUPDATE') = 0 then
      Result := True;
end;

function IsCallasInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\installed.marker')) and
    FileExists(ExpandConstant('{app}\{#MyAppExe}'));
end;

function IsInside(Folder, Parent: String): Boolean;
begin
  Result := Pos(Lowercase(AddBackslash(Parent)), Lowercase(AddBackslash(Folder))) = 1;
end;

{ O Callas roda como administrador. Fora de Program Files, outro programa sem
  privilégios poderia trocar os arquivos que serão executados com elevação. }
function NextButtonClick(CurPageID: Integer): Boolean;
var
  Folder: String;
begin
  Result := True;
  if (CurPageID <> wpSelectDir) or WizardSilent or IsCallasUpdate then
    Exit;
  Folder := ExpandFileName(WizardDirValue);
  if not IsInside(Folder, ExpandConstant('{commonpf64}')) and
     not IsInside(Folder, ExpandConstant('{commonpf32}')) then
    Result := MsgBox('A pasta escolhida fica fora de Arquivos de Programas.' + #13#10 +
      'O Callas é executado como administrador, e outros programas podem conseguir alterar arquivos nessa pasta.' + #13#10#13#10 +
      'Deseja instalar nela mesmo assim?',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

{ Evita uma remoção parcial enquanto o aplicativo ou uma ferramenta dele está em uso. }
function InitializeUninstall: Boolean;
var
  Attempt: Integer;
begin
  Result := True;
  Attempt := 0;
  while CheckForMutexes('Global\CallasOptimizerRunning') do
  begin
    if UninstallSilent then
    begin
      Attempt := Attempt + 1;
      if Attempt > 40 then
      begin
        Result := False;
        Exit;
      end;
      Sleep(250);
    end
    else if MsgBox('O Callas Optima está aberto. Feche o aplicativo (ou use Sair no ícone da bandeja) para continuar a desinstalação.',
      mbError, MB_RETRYCANCEL) <> IDRETRY then
    begin
      Result := False;
      Exit;
    end;
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := IsCallasUpdate and ((PageID = wpWelcome) or (PageID = wpSelectDir) or
    (PageID = wpSelectTasks) or (PageID = wpFinished));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Target, PowerShell, Arguments: String;
  ExitCode: Integer;
begin
  Result := '';
  Target := ExpandConstant('{app}\{#MyAppExe}');
  if not FileExists(Target) then
    Exit;
  ExtractTemporaryFile('close_running_app.ps1');
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Arguments := '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ' +
    AddQuotes(ExpandConstant('{tmp}\close_running_app.ps1')) + ' -Target ' + AddQuotes(Target);
  if not Exec(PowerShell, Arguments, ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, ExitCode) then
  begin
    Log(Format('Failed to start graceful application shutdown: %d', [ExitCode]));
    Result := 'Não foi possível solicitar o fechamento do Callas Optima.';
  end
  else if ExitCode <> 0 then
  begin
    Log(Format('Callas Optima is still running or close failed: %d', [ExitCode]));
    Result := 'O Callas Optima ainda está em uso. Conclua a tarefa aberta e tente atualizar novamente.';
  end
  else
    Log('Checked and closed running Callas Optima windows for the installation directory.');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if not IsCallasUpdate then
    Exit;
  if not RaisedUpdateWizard then
  begin
    RaisedUpdateWizard := True;
    SetWindowPos(WizardForm.Handle, HWND(-1), 0, 0, 0, 0, $0003);
    SetForegroundWindow(WizardForm.Handle);
  end
  else
    SetWindowPos(WizardForm.Handle, HWND(-2), 0, 0, 0, 0, $0013);

  { Versões anteriores não enviam /SILENT. O Inno sempre mostra wpReady
    inicialmente e a confirmação já foi feita dentro do Callas. }
  if (CurPageID = wpReady) and not WizardSilent and not QueuedUpdateInstall then
  begin
    QueuedUpdateInstall := True;
    PostMessageW(WizardForm.NextButton.Handle, $00F5, 0, 0);
  end;
end;
