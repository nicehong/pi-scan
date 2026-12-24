@echo off
rem ======================================================================
rem  PI-Scan Windows 빌드 (설계서 11장)
rem  1) 가상환경 2) 패키지 설치 3) 테스트 4) Tesseract 점검
rem  5) PyInstaller --onedir --windowed 6) 묶음 OCR 자동 점검 7) 설치 파일
rem ======================================================================
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set VERSION=0.5.49
set DIST=dist\PI-SCAN
set TESS=third_party\tesseract
set SEVENZ=third_party\7zip
rem 한글 출력 오류 방지: Python 입출력을 UTF-8 로 고정
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo [1/7] 가상환경 준비 (Python 3.12)
if not exist .venv (
  py -3.12 -m venv .venv || python -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat || goto :err

echo [2/7] 패키지 설치 (버전 고정)
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt -r requirements-dev.txt || goto :err

echo [3/7] 테스트 (합성 샘플 생성 후 단위·통합 테스트)
python tests\make_samples.py || goto :err
python tests\parallel.py || goto :err

echo [4/7] 묶음 Tesseract 점검
if not exist "%TESS%\tesseract.exe" (
  set TSRC=
  if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set TSRC=%ProgramFiles%\Tesseract-OCR
  if exist "%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" set TSRC=%LOCALAPPDATA%\Programs\Tesseract-OCR
  if "!TSRC!"=="" (
    echo   ! third_party\tesseract\tesseract.exe 가 없습니다. 먼저 tools\setup_build_env.bat 을 실행하세요.
    goto :err
  )
  echo   - !TSRC! 에서 복사합니다
  xcopy /E /I /Y /Q "!TSRC!" "%TESS%" >nul || goto :err
)
for %%L in (kor eng osd) do (
  if not exist "%TESS%\tessdata\%%L.traineddata" (
    echo   ! %TESS%\tessdata\%%L.traineddata 가 없습니다. tools\setup_build_env.bat 을 실행하세요.
    goto :err
  )
)
rem 묶음에서 빼도 되는 큰 파일(다른 언어 학습 데이터) 정리
for %%F in ("%TESS%\tessdata\*.traineddata") do (
  set N=%%~nF
  if /I not "!N!"=="kor" if /I not "!N!"=="eng" if /I not "!N!"=="osd" del /Q "%%F"
)

if not exist "%SEVENZ%\7z.exe" (
  echo   ! third_party\7zip\7z.exe 가 없습니다. 먼저 tools\setup_build_env.bat 을 실행하세요 ^(7z·rar 검사용, D-68^).
  goto :err
)

echo [5/7] PyInstaller 빌드 (--onedir --windowed)
pyinstaller --noconfirm --clean --onedir --windowed --name PI-SCAN --icon installer\pi-scan.ico ^
  --add-data "ui;ui" --add-data "pii\dictionaries;pii\dictionaries" --add-data "licenses;licenses" ^
  --collect-submodules webview --hidden-import pypdfium2 --collect-all av --collect-all pi_heif app.py || goto :err
xcopy /E /I /Y /Q "%TESS%" "%DIST%\third_party\tesseract" >nul || goto :err
rem 글자 인식에는 tesseract.exe 만 씀 — 딸려 온 학습용·제거용 실행 파일은 묶음에서 뺌 (D-218)
for %%F in ("%DIST%\third_party\tesseract\*.exe") do if /I not "%%~nxF"=="tesseract.exe" del /Q "%%F"
echo   - 묶음 Tesseract 실행 파일:
dir /B "%DIST%\third_party\tesseract\*.exe" || goto :err
xcopy /E /I /Y /Q "%SEVENZ%" "%DIST%\third_party\7zip" >nul || goto :err
xcopy /E /I /Y /Q licenses "%DIST%\licenses" >nul || goto :err
copy /Y README.md "%DIST%\README.md" >nul
python tools\collect_licenses.py "%DIST%" || goto :err

echo [6/7] 묶음 OCR·동영상 자동 점검 (빌드된 exe 로 샘플 이미지·영상 검사)
if exist build\selftest.json del build\selftest.json
start /wait "" "%DIST%\PI-SCAN.exe" --selftest "%CD%\build\selftest.json" "%CD%\tests\samples\08_신청서_스캔.png" "%CD%\tests\fixtures\video\교육영상.mp4" "%CD%\tests\fixtures\heic\현장사진.heic" "%CD%\tests\fixtures\archive\보관자료.7z"
python -c "import json,sys;d=json.load(open(r'build\selftest.json',encoding='utf-8'));f={x['name']:x for x in d['files']};o=f['08_신청서_스캔.png'];v=f['교육영상.mp4'];print('  OCR 점검:',o['status'],o['counts'],o['message']);print('  동영상 점검:',v['status'],v['counts'],v['message']);h=f['현장사진.heic'];z=f['보관자료.7z'];print('  HEIC 점검:',h['status'],h['counts'],h['message']);print('  7z 점검:',z['status'],z['counts'],z['message']);sys.exit(0 if o['counts'].get('mobile') and v['counts'].get('mobile',0)>=3 and v['counts'].get('email') and h['counts'].get('mobile') and z['counts'].get('mobile') else 1)" || goto :err

echo [7/7] 설치 파일 (Inno Setup)
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" (
  "%ISCC%" /DAppVersion=%VERSION% installer\pi-scan.iss || goto :err
  rem 작은 설치판: WebView2 설치본 제외 (Windows 11 등 WebView2 가 이미 있는 PC 용, D-58)
  "%ISCC%" /DAppVersion=%VERSION% /DNoWebView2 installer\pi-scan.iss || goto :err
) else (
  echo   ! Inno Setup 6 이 없어 설치 파일 단계를 건너뜁니다. dist\PI-SCAN 폴더는 그대로 쓸 수 있습니다.
)

rem 크기 기록 (설계서 11장: 설치 파일 크기와 설치 후 용량)
powershell -NoProfile -Command "$d=(Get-ChildItem -Recurse '%DIST%' | Measure-Object Length -Sum).Sum/1MB; $f='installer\Output\PI-Scan_Setup_%VERSION%.exe'; $g='installer\Output\PI-Scan_Setup_%VERSION%_slim.exe'; $s=0; $t=0; if (Test-Path $f) { $s=(Get-Item $f).Length/1MB }; if (Test-Path $g) { $t=(Get-Item $g).Length/1MB }; ('설치 후 용량(dist): {0:N1} MB, 설치 파일: {1:N1} MB, 작은 설치판(WebView2 제외): {2:N1} MB' -f $d,$s,$t) | Tee-Object build\build_report.txt"
echo.
echo 완료: %DIST%\PI-SCAN.exe
exit /b 0

:err
echo.
echo *** 빌드 실패 — 위 메시지를 확인하세요 ***
exit /b 1
