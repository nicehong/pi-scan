#Requires -Version 5.1
<#
  PI-Scan 빌드 도구 자동 준비 (Windows)
  - Python 3.12, Inno Setup 6, Tesseract OCR 5 + 한국어 학습 데이터, WebView2 오프라인 설치본
  - 이미 있으면 건너뛰고, 없으면 winget(가능할 때) 또는 공식 배포처에서 내려받아 조용히 설치한다.
  - 내려받은 설치 파일은 전자서명(Authenticode)이 유효할 때만 실행한다.
  사용: tools\setup_build_env.bat 실행 (또는 powershell -ExecutionPolicy Bypass -File tools\setup_build_env.ps1)
#>
param([switch]$NoWinget, [switch]$TrustTesseractDownload)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'

$Root = Split-Path -Parent $PSScriptRoot
$Dl   = Join-Path $Root 'build\downloads'
$Tess = Join-Path $Root 'third_party\tesseract'
$SevenZ = Join-Path $Root 'third_party\7zip'
New-Item -ItemType Directory -Force $Dl | Out-Null

# ---- 공식 배포 주소 (버전 고정) -------------------------------------------
$PY_URL   = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
$INNO_URL = 'https://jrsoftware.org/download.php/is.exe'
$TESS_URL = 'https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe'
$TD_BEST  = 'https://github.com/tesseract-ocr/tessdata_best/raw/main'
$TD_STD   = 'https://github.com/tesseract-ocr/tessdata/raw/main'
$WV2_URL  = 'https://go.microsoft.com/fwlink/?linkid=2124701'   # WebView2 런타임 오프라인 설치본(x64)
# 7-Zip 26.06 x64 MSI (7z·rar 압축 검사, D-68). 보안성 검토(2026-12-10) 취약점(CVE-2026-48095·CVE-2026-14266 등) 대응으로 25.01 → 26.06 (D-174).
# 7-zip.org 내려받기 단추가 가리키는 GitHub 공식 릴리스(ip7z/7zip)와 SourceForge 공식 미러에서 받은 파일의 SHA256 이 같음을 확인해 고정
$SZ_VER   = '26.06'
$SZ_URL   = 'https://github.com/ip7z/7zip/releases/download/26.06/7z2606-x64.msi'
$SZ_SHA   = '6DC822569E777D9A3ECD5FFCBC22B55600AF87E6C5D9810A64E8566CF5A4AF9F'

function Step($m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "  [완료] $m" -ForegroundColor Green }
function Has-Winget { (-not $NoWinget) -and ($null -ne (Get-Command winget -ErrorAction SilentlyContinue)) }
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
# 상대 서버가 잠깐 붐벼 거절하거나(503) 연결이 끊기면 잠시 뒤에 다시 받는다. 받다 만 파일은 남기지 않는다
function Fetch($url, $out) {
  foreach ($try in 1..5) {
    try { Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing; return }
    catch {
      Remove-Item $out -Force -ErrorAction SilentlyContinue
      if ($try -eq 5) { throw }
      Write-Host "  내려받지 못함 ($try/5), $($try * 10)초 뒤에 다시 받습니다: $url"
      Start-Sleep -Seconds ($try * 10)
    }
  }
}
function Download($url, $name) {
  $out = Join-Path $Dl $name
  if (-not (Test-Path $out)) {
    Write-Host "  내려받는 중: $url"
    Fetch $url $out
  }
  return $out
}
function Assert-Signed($file) {
  $sig = Get-AuthenticodeSignature $file
  if ($sig.Status -ne 'Valid') {
    Remove-Item $file -Force -ErrorAction SilentlyContinue
    throw "전자서명이 유효하지 않아 실행하지 않습니다: $file ($($sig.Status))"
  }
  Write-Host "  서명 확인: $($sig.SignerCertificate.Subject)"
}
function Winget-Install($id, [string[]]$extra = @()) {
  if (-not (Has-Winget)) { return $false }
  Write-Host "  winget 으로 설치: $id"
  winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements @extra | Out-Host
  return ($LASTEXITCODE -eq 0)
}

# ---- 1. Python 3.12 ----------------------------------------------------------
Step '1/6 Python 3.12'
function Test-Py312 {
  try { & py -3.12 -c "import sys" 2>$null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}
if (Test-Py312) { Ok '이미 설치되어 있습니다' }
else {
  if (-not (Winget-Install 'Python.Python.3.12' @('--scope', 'user'))) {
    $f = Download $PY_URL 'python-3.12.10-amd64.exe'
    Assert-Signed $f
    Start-Process $f -Wait -ArgumentList '/quiet', 'InstallAllUsers=0', 'InstallLauncherAllUsers=0', 'PrependPath=1', 'Include_launcher=1', 'Include_test=0'
  }
  Refresh-Path
  if (-not (Test-Py312)) { throw 'Python 3.12 설치를 확인하지 못했습니다. 새 명령 창을 열어 다시 실행해 보세요.' }
  Ok 'Python 3.12 설치'
}

# ---- 2. Inno Setup 6 ---------------------------------------------------------
Step '2/6 Inno Setup 6'
$isccPaths = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")
function Find-Iscc { $isccPaths | Where-Object { Test-Path $_ } | Select-Object -First 1 }
if (Find-Iscc) { Ok "이미 설치되어 있습니다 ($(Find-Iscc))" }
else {
  if (-not (Winget-Install 'JRSoftware.InnoSetup')) {
    $f = Download $INNO_URL 'innosetup-6.exe'
    Assert-Signed $f
    Start-Process $f -Wait -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CURRENTUSER'
  }
  if (-not (Find-Iscc)) { throw 'Inno Setup 6 설치를 확인하지 못했습니다.' }
  Ok "Inno Setup 6 설치 ($(Find-Iscc))"
}

# ---- 3. Tesseract OCR → third_party\tesseract --------------------------------
Step '3/6 Tesseract OCR (묶음용 복사)'
$tessSrc = @("$env:ProgramFiles\Tesseract-OCR", "$env:LOCALAPPDATA\Programs\Tesseract-OCR") | Where-Object { Test-Path "$_\tesseract.exe" } | Select-Object -First 1
if (Test-Path "$Tess\tesseract.exe") { Ok '이미 third_party\tesseract 에 있습니다' }
else {
  if (-not $tessSrc) {
    Write-Host '  Tesseract 설치에는 관리자 권한 확인 창(UAC)이 뜰 수 있습니다.'
    # UB Mannheim 판 설치 파일은 신뢰된 전자서명이 없다 → 해시를 검증하는 패키지 관리자를 우선 사용
    $done = Winget-Install 'UB-Mannheim.TesseractOCR'
    if (-not $done -and (Get-Command choco -ErrorAction SilentlyContinue)) {
      Write-Host '  Chocolatey 로 설치 (패키지 체크섬 검증)'
      choco install tesseract -y --no-progress | Out-Host
      $done = ($LASTEXITCODE -eq 0)
    }
    if (-not $done) {
      $f = Download $TESS_URL 'tesseract-ocr-w64-setup.exe'
      $hash = (Get-FileHash $f -Algorithm SHA256).Hash
      $sig = Get-AuthenticodeSignature $f
      if ($sig.Status -ne 'Valid' -and -not $TrustTesseractDownload) {
        Write-Host "  SHA256: $hash"
        throw ("Tesseract 설치 파일에 신뢰된 전자서명이 없습니다. winget 또는 Chocolatey 를 설치해 다시 실행하거나, " +
               "위 SHA256 을 배포 페이지와 대조한 뒤 '-TrustTesseractDownload' 옵션으로 다시 실행하세요.")
      }
      Write-Host "  SHA256: $hash (서명 상태: $($sig.Status))"
      Start-Process $f -Wait -Verb RunAs -ArgumentList '/S'
    }
    $tessSrc = @("$env:ProgramFiles\Tesseract-OCR", "$env:LOCALAPPDATA\Programs\Tesseract-OCR") | Where-Object { Test-Path "$_\tesseract.exe" } | Select-Object -First 1
    if (-not $tessSrc) { throw 'Tesseract 설치를 확인하지 못했습니다.' }
  }
  New-Item -ItemType Directory -Force $Tess | Out-Null
  Copy-Item "$tessSrc\*" $Tess -Recurse -Force -Exclude 'README.md'
  Ok "복사: $tessSrc → third_party\tesseract"
}

# ---- 4. 학습 데이터 kor·eng·osd ----------------------------------------------
Step '4/6 한국어·영어 학습 데이터 (tessdata_best, DECISIONS D-14)'
$td = Join-Path $Tess 'tessdata'
New-Item -ItemType Directory -Force $td | Out-Null
foreach ($item in @(@('kor', $TD_BEST), @('eng', $TD_BEST), @('osd', $TD_STD))) {
  $lang, $base = $item
  $out = Join-Path $td "$lang.traineddata"
  $marker = Join-Path $td "$lang.source"
  if ((Test-Path $out) -and ((Get-Item $out).Length -gt 1MB) -and ($lang -eq 'osd' -or (Test-Path $marker))) { Ok "$lang 이미 있음"; continue }
  Fetch "$base/$lang.traineddata" $out
  if ((Get-Item $out).Length -lt 1MB) { throw "$lang.traineddata 내려받기가 올바르지 않습니다." }
  Set-Content $marker $base
  Ok "$lang.traineddata ($([math]::Round((Get-Item $out).Length / 1MB, 1)) MB)"
}
& "$Tess\tesseract.exe" --version 2>&1 | Select-Object -First 1 | Out-Host
& "$Tess\tesseract.exe" --list-langs --tessdata-dir $td 2>&1 | Out-Host

# ---- 5. 7-Zip → third_party\7zip (7z.exe·7z.dll·License.txt 만) -------------
Step '5/6 7-Zip (7z·rar 압축 안 파일 검사용, D-68)'
# 이미 있어도 판이 다르면(옛 판이 남은 빌드 PC) 지우고 다시 받음 — 취약한 판이 그대로 묶이지 않게 (D-174)
$szHave = ''
if (Test-Path "$SevenZ\7z.exe") { $szHave = ((& "$SevenZ\7z.exe" i 2>&1 | Select-Object -First 3) -join ' ') }
if ((Test-Path "$SevenZ\7z.dll") -and ($szHave -match "7-Zip (\(a\) )?$([regex]::Escape($SZ_VER))\b")) { Ok "이미 third_party\7zip 에 7-Zip $SZ_VER 이 있습니다" }
else {
  if (Test-Path $SevenZ) { Write-Host "  third_party\7zip 의 7-Zip 판이 $SZ_VER 이 아니어서 새로 받습니다" ; Remove-Item $SevenZ -Recurse -Force }
  $msi = Download $SZ_URL "7z$($SZ_VER -replace '\.','')-x64.msi"
  $h = (Get-FileHash $msi -Algorithm SHA256).Hash
  if ($h -ne $SZ_SHA) { Remove-Item $msi -Force; throw "7-Zip 설치본 SHA256 이 다릅니다: $h (기대 $SZ_SHA)" }
  $ex = Join-Path $Dl '7zip_msi'
  if (Test-Path $ex) { Remove-Item $ex -Recurse -Force }
  # 설치하지 않고 관리용 풀기(msiexec /a)로 파일만 꺼냄
  $p = Start-Process msiexec.exe -ArgumentList @('/a', "`"$msi`"", '/qn', "TARGETDIR=`"$ex`"") -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "7-Zip 설치본을 풀지 못했습니다 (msiexec $($p.ExitCode))" }
  New-Item -ItemType Directory -Force $SevenZ | Out-Null
  foreach ($n in @('7z.exe', '7z.dll', 'License.txt')) {
    $f = Get-ChildItem -Path $ex -Recurse -Filter $n | Select-Object -First 1
    if (-not $f) { throw "7-Zip 설치본에 $n 이 없습니다" }
    Copy-Item $f.FullName (Join-Path $SevenZ $n) -Force
  }
  Ok "7-Zip $SZ_VER → third_party\7zip (SHA256 확인)"
}
& "$SevenZ\7z.exe" i 2>&1 | Select-Object -First 3 | Out-Host

# ---- 6. WebView2 오프라인 설치본 (설치 파일에 함께 넣음, 선택) --------------
Step '6/6 WebView2 런타임 오프라인 설치본'
$wv = Join-Path $Root 'installer\redist\MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
if (Test-Path $wv) { Ok '이미 있습니다' }
else {
  try {
    Fetch $WV2_URL $wv
    Assert-Signed $wv
    Ok "내려받음 ($([math]::Round((Get-Item $wv).Length / 1MB, 1)) MB)"
  } catch {
    Write-Warning "WebView2 설치본을 받지 못했습니다: $($_.Exception.Message)  (없어도 빌드는 됩니다. Windows 11 은 기본 포함)"
  }
}

Write-Host "`n빌드 도구 준비가 끝났습니다. 이제 build.bat 을 실행하세요." -ForegroundColor Green
