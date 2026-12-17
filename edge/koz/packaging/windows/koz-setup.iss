; Inno Setup script of the Ko‘z box for Windows (packaging/windows/README.md): a per-user install
; (no admin) of the PyInstaller folder (koz-agent.exe, the console program, and koz-box.exe, the
; box in the background) into %LOCALAPPDATA%\Programs\Daybook Ko‘z, with the shortcuts
; "Daybook Ko‘z" (Start menu and desktop), "Ko‘z sozlash" (setup again), "Ko‘z holati" (the status
; page) and "Ko‘zni qayta ishga tushirish" (restart). Setup and the uninstaller stop a Ko‘z that
; runs (koz-agent stop, then taskkill); the uninstaller removes its start-with-Windows task.
; Saved as UTF-8 with a BOM, so Inno Setup reads the ‘ in Ko‘z. From edge/koz:
;
;   ISCC /DAppVersion=0.4.0 packaging\windows\koz-setup.iss   -> dist\DaybookKoz-Setup-0.4.0.exe

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\..\dist\koz-agent"
#endif
#ifndef IconFile
  #define IconFile "..\..\build\koz.ico"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif
#define AppName "Daybook Ko‘z"
#define ExeName "koz-agent.exe"
; the background program (docs/KOZ.md §14.1)
#define BoxName "koz-box.exe"
; The Task Scheduler task "koz-agent setup" creates (koz_agent/firstrun.py, TASK_NAME)
#define TaskName "Daybook Koz"
#define StatusUrl "http://127.0.0.1:8737"

[Setup]
AppId={{8264DF0F-618E-41B7-A774-42ED6B8F884F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Daybook
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} setup
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=DaybookKoz-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#ExeName}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
; Ko‘z running is stopped in PrepareToInstall below; Restart Manager is not needed for that
CloseApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
en.DeleteData=Also delete Ko‘z’s data on this PC: the pairing with Daybook, the NVR login, the settings and the recordings?
ru.DeleteData=Удалить и данные Ko‘z на этом компьютере: подключение к Daybook, вход в регистратор, настройки и записи?
en.StatusPage=The status page of Ko‘z on this PC
ru.StatusPage=Страница состояния Ko‘z на этом компьютере
en.Restart=Restart Ko‘z (start it when it isn't running)
ru.Restart=Перезапустить Ko‘z (запустить, если он не работает)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[INI]
Filename: "{app}\koz-holati.url"; Section: "InternetShortcut"; Key: "URL"; String: "{#StatusUrl}"

[Icons]
Name: "{autoprograms}\{#AppName}\{#AppName}"; Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName}\Ko‘z sozlash"; Filename: "{app}\{#ExeName}"; Parameters: "setup"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName}\Ko‘z holati"; Filename: "{app}\koz-holati.url"; IconFilename: "{app}\{#ExeName}"; Comment: "{cm:StatusPage}"
Name: "{autoprograms}\{#AppName}\Ko‘zni qayta ishga tushirish"; Filename: "{app}\{#ExeName}"; Parameters: "restart --pause"; WorkingDir: "{app}"; Comment: "{cm:Restart}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{autodesktop}\Ko‘z holati"; Filename: "{app}\koz-holati.url"; IconFilename: "{app}\{#ExeName}"; Comment: "{cm:StatusPage}"; Tasks: desktopicon

[Run]
; No arguments: the setup in the console when the box is new, else it starts the box in the
; background and opens its status page
Filename: "{app}\{#ExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
; A silent install (an update): the box starts again in the background when it is set up
Filename: "{app}\{#ExeName}"; Parameters: "restart"; WorkingDir: "{app}"; Flags: runhidden nowait; Check: WizardSilent

[UninstallRun]
; In order first (runs.jsonl then says "stopped"), then whatever still runs
Filename: "{app}\{#ExeName}"; Parameters: "stop"; WorkingDir: "{app}"; Flags: runhidden waituntilterminated; RunOnceId: "StopKozInOrder"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#BoxName}"; Flags: runhidden waituntilterminated; RunOnceId: "StopKozBox"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#ExeName}"; Flags: runhidden waituntilterminated; RunOnceId: "StopKoz"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""{#TaskName}"" /F"; Flags: runhidden; RunOnceId: "RemoveTask"

[UninstallDelete]
Type: files; Name: "{app}\koz-holati.url"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  { A Ko‘z already running (an update) holds its files: stop it, in order when it can (0.4 and
    later: runs.jsonl then says "stopped"), then whatever still runs. It starts again at the end
    of the setup, and the task starts it within 5 minutes anyway. }
  if FileExists(ExpandConstant('{app}\{#ExeName}')) then
    Exec(ExpandConstant('{app}\{#ExeName}'), 'stop', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#BoxName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#ExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{localappdata}\Daybook\Koz');
    if DirExists(Data) and (SuppressibleMsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES) then
      DelTree(Data, True, True, True);
  end;
end;
