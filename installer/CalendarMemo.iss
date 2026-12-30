; CalendarMemo (달력 메모) — Inno Setup installer script (v1.2.2+)
;
; - installs the app as --onedir (no _MEI extraction delay on every launch)
; - native LZMA2 Setup EXE (no duplicated Python runtime inside the installer)
; - install folder selection (default: %LOCALAPPDATA%\Programs\CalendarMemo)
; - desktop shortcut / Start Menu entry / "Windows 시작 시 자동 실행" options
; - "설치 완료 후 바로 실행" checkbox
; - Windows Settings > Apps uninstall registration
; - user data in %APPDATA%\CalendarMemo is never removed by the installer

#define MyAppName "달력 메모 (CalendarMemo)"
#ifndef MyAppVersion
  #define MyAppVersion "1.2.2"
#endif
#define MyAppPublisher "CalendarMemo"
#define MyAppExeName "CalendarMemo.exe"
#define MyAppId "{{4E2B9D61-7C3A-4F58-A1E9-6B0D52C3A8F7}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\CalendarMemo
DefaultGroupName=CalendarMemo
DisableProgramGroupPage=yes
DisableWelcomePage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\release
OutputBaseFilename=CalendarMemo_Setup
SetupIconFile=calendar_memo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
CloseApplications=no
RestartApplications=no
UsePreviousTasks=yes
AllowNoIcons=yes
UsePreviousAppDir=yes
SetupLogging=no
ChangesAssociations=no

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면 바로가기 만들기"; GroupDescription: "바로가기 및 시작 옵션:"
Name: "startmenuicon"; Description: "시작 메뉴(Windows 검색)에 등록"; GroupDescription: "바로가기 및 시작 옵션:"
Name: "startup"; Description: "Windows 시작 시 자동 실행 (트레이 상주)"; GroupDescription: "바로가기 및 시작 옵션:"

[Files]
Source: "..\dist\CalendarMemo\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "calendar_memo.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autodesktop}\CalendarMemo"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\calendar_memo.ico"; Tasks: desktopicon
Name: "{group}\CalendarMemo"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\calendar_memo.ico"; Tasks: startmenuicon
Name: "{group}\CalendarMemo 제거"; Filename: "{uninstallexe}"; Tasks: startmenuicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "CalendarMemo"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{#MyAppName} 바로 실행"; Flags: nowait postinstall skipifsilent

; 사용자 데이터(%APPDATA%\CalendarMemo)는 제거할 때도 지우지 않는다.

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    // 'Windows 시작 시 자동 실행'을 체크하지 않았다면 설치가 남긴 Run 값을 지운다.
    if not WizardIsTaskSelected('startup') then
      RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'CalendarMemo');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  // 업데이트 설치 전에 실행 중인 CalendarMemo를 닫는다 (데이터는 즉시 저장되므로 안전).
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM CalendarMemo.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;
