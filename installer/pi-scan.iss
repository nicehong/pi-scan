; PI-Scan 설치 파일 정의 (Inno Setup 6) — 설계서 11장
; 관리자 권한 없이 %LOCALAPPDATA%\Programs\PI-SCAN에 설치, 바로가기·제거 프로그램 제공,
; WebView2 런타임이 없으면 함께 넣은 설치본을 실행한다.
#ifndef AppVersion
  #define AppVersion "0.5.49"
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
; 작은 설치판(D-58): WebView2 오프라인 설치본을 넣지 않는다 — Windows 11·WebView2가 이미 있는 PC용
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
; PI-Scan이 켜져 있으면 설치·제거 전에 닫으라고 안내 (3차 검토 S-4 — 프로그램이 같은 이름의 표시(mutex)를 만들어 둠)
AppMutex=PI-Scan-Instance-Mutex

[Languages]
; 한국어 메시지 파일이 없는 Inno Setup 판에서도 빌드되도록 확인 후 사용
#if FileExists(AddBackslash(CompilerPath) + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[InstallDelete]
; 업그레이드 때 옛 판의 구성요소(.pyd·.dll)가 남아 섞이지 않게 설치 전에 지움 (S-4). 사용자 설정·결과는 %APPDATA%\PI-SCAN에 있어 영향 없음
Type: filesandordirs; Name: "{app}\_internal"
; 0.5.48 까지 함께 넣던 Tesseract 학습용 실행 파일을 지움 (D-218). tesseract.exe 는 바로 다시 설치됨
Type: files; Name: "{app}\third_party\tesseract\*.exe"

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

// 제거할 때: 이 PC에 보관된 검사 결과·예외 설정·조치 이력·로그(%APPDATA%\PI-SCAN)도 지울지 묻는다 (3차 검토 U-4).
// 기본은 [아니요] — 다시 설치해 쓸 때 예외·조치 이력이 사라지지 않게. 조용한 제거(/SILENT)에서는 묻지 않고 남긴다.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  D: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    D := ExpandConstant('{userappdata}\PI-SCAN');
    if DirExists(D) and (not UninstallSilent()) then
      if MsgBox('이 PC에 보관된 검사 결과·예외 설정·조치 이력·로그 폴더도 함께 지울까요?' + #13#10 + D + #13#10#13#10 +
                '지우면 되돌릴 수 없습니다. 다시 설치해 쓸 계획이면 [아니요]를 누르세요.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(D, True, True, True);
  end;
end;
