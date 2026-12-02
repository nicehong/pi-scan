; PI-Scan 설치 파일 정의 (Inno Setup 6) — 설계서 11장
; 관리자 권한 없이 %LOCALAPPDATA%\Programs\PI-SCAN 에 설치, 바로가기·제거 프로그램 제공,
; WebView2 런타임이 없으면 함께 넣은 설치본을 실행한다.
#ifndef AppVersion
  #define AppVersion "0.5.20"
#endif

[Setup]
AppId={{3DA6C8B6-8B76-49A2-A149-E1078674A0DF}
AppName=PI-Scan
AppVerName=PI-Scan {#AppVersion}
AppVersion={#AppVersion}
AppPublisher=PI-Scan
DefaultDirName={localappdata}\Programs\PI-SCAN
DefaultGroupName=PI-Scan
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=Output
#ifdef NoWebView2
; 작은 설치판(D-58): WebView2 오프라인 설치본을 넣지 않는다 — Windows 11·WebView2 가 이미 있는 PC 용
OutputBaseFilename=PI-Scan_Setup_{#AppVersion}_slim
#else
OutputBaseFilename=PI-Scan_Setup_{#AppVersion}
#endif
SetupIconFile=pi-scan.ico
UninstallDisplayIcon={app}\PI-SCAN.exe
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
; 한국어 메시지 파일이 없는 Inno Setup 판에서도 빌드되도록 확인 후 사용
#if FileExists(AddBackslash(CompilerPath) + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "바탕 화면에 바로가기 만들기"; GroupDescription: "추가 작업:"

[Files]
Source: "..\dist\PI-SCAN\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifndef NoWebView2
Source: "redist\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall skipifsourcedoesntexist; Check: NeedsWebView2
#endif

[Icons]
Name: "{group}\PI-Scan"; Filename: "{app}\PI-SCAN.exe"
Name: "{group}\PI-Scan 제거"; Filename: "{uninstallexe}"
Name: "{userdesktop}\PI-Scan"; Filename: "{app}\PI-SCAN.exe"; Tasks: desktopicon

[Run]
Filename: "{tmp}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Parameters: "/silent /install"; StatusMsg: "WebView2 런타임을 설치하는 중…"; Check: NeedsWebView2 and WebView2InstallerExists; Flags: waituntilterminated
Filename: "{app}\PI-SCAN.exe"; Description: "PI-Scan 실행"; Flags: nowait postinstall skipifsilent

[Code]
const
  WV2_KEY = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WV2_KEY32 = 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasVersion(Root: Integer; Key: String): Boolean;
var V: String;
begin
  Result := RegQueryStringValue(Root, Key, 'pv', V) and (V <> '') and (V <> '0.0.0.0');
end;

function NeedsWebView2(): Boolean;
begin
  Result := not (HasVersion(HKLM, WV2_KEY32) or HasVersion(HKLM, WV2_KEY) or HasVersion(HKCU, WV2_KEY));
end;

function WebView2InstallerExists(): Boolean;
begin
  Result := FileExists(ExpandConstant('{tmp}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe'));
  if NeedsWebView2() and (not Result) then
#ifdef NoWebView2
    MsgBox('이 PC에는 WebView2 런타임이 없습니다. 이 작은 설치판에는 WebView2가 들어 있지 않아 PI-Scan 화면이 열리지 않을 수 있습니다.' + #13#10 + 'WebView2가 들어 있는 일반 설치판(PI-Scan_Setup_{#AppVersion}.exe)으로 설치하거나, Microsoft Edge WebView2 런타임을 설치해 주세요.', mbInformation, MB_OK);
#else
    MsgBox('WebView2 런타임이 없어 PI-Scan 화면이 열리지 않을 수 있습니다. Microsoft Edge WebView2 런타임을 설치해 주세요.', mbInformation, MB_OK);
#endif
end;
