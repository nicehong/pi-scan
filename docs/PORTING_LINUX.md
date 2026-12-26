# PI-Scan 리눅스(RHEL) 이식 안내서

> 대상: 이 저장소를 받아 RHEL에 맞게 고쳐 쓸 수행사 (D-39, BACKLOG B-05)
> 기준 버전: PI-Scan 0.5.0 · 작성일 2026-11-30
> 이 문서에서 "확인됨"은 개발 환경(Ubuntu 24.04, Python 3.11·3.12·3.13)에서 시험으로 확인한 내용입니다. "확인 필요"는 실제 RHEL에서 수행사가 확인해야 하는 내용입니다.

## 1. 한눈에 보기

| 구분 | 상태 |
|---|---|
| 검사 엔진 (`pii/`) — 추출·탐지·등급·예외·오탐·조치·엑셀 저장 | 리눅스에서 그대로 동작 (확인됨: 시험 82개 통과, 정확도 평가 기준 충족) |
| 화면 (`ui/`) | 브라우저 모드(`python app.py --browser`)로 동작 (확인됨). 데스크톱 창은 pywebview의 GTK 또는 Qt 백엔드가 필요 (확인 필요) |
| Windows 전용 기능 | 아래 3장의 7곳. 리눅스에서는 대체 동작으로 넘어가며, 오류로 멈추지는 않음 |
| 설치 파일 | Windows 용(Inno Setup)만 있음. RHEL용 rpm 패키징은 수행사 작업 |
| 자동 시험 | `.github/workflows/test-linux.yml` — Ubuntu 24.04(필수 통과), Rocky Linux 9(RHEL 9 호환, 참고용) |

## 2. 실행 환경

| 항목 | 요구 | 비고 |
|---|---|---|
| Python | **3.11 이상** (3.12 권장 — 설계서 기준) | Pillow 13.0.0이 3.11 이상만 지원해 3.9(RHEL 9 기본 python3)로는 설치되지 않음 (확인됨). RHEL에서 제공하는 python3.11/python3.12 패키지 사용 여부는 수행사가 확인 |
| 파이썬 패키지 | `requirements.txt` (버전 고정) | 엔진만 쓸 때는 `pyinstaller`·`pywebview`를 빼고 설치해도 됨 (리눅스 시험 작업이 이렇게 설치) |
| 글자 인식 | Tesseract 5 권장 + 한국어(kor)·영어(eng) 학습 데이터 | RHEL 9 계열은 AppStream에 `tesseract` **4.1.1**과 `tesseract-langpack-kor`·`-eng` 4.1.0이 있음 (Rocky Linux 9 자동 시험에서 확인, 2026-11-30). 아래 3-2 참고. 묶음 실행 파일이 없으면 `PATH`의 `tesseract`를 씀 (`pii/extractors/binary.py` `tesseract_cmd`) |
| 7z·rar 압축 | `7z`(또는 `7zz`) 명령 | 없으면 7z·rar 는 '검사 못함'. 배포판 꾸러미에 rar 를 푸는 부품이 빠져 있을 수 있음 — Ubuntu 24.04 의 `7zip` 은 압축된 rar 를 풀지 못하고 `7zip-rar` 를 따로 설치해야 함(확인됨, 2026-12-25). 부품이 없으면 그 rar 는 '검사 못함'으로 나옴(D-248). RHEL 은 확인 필요 |
| 시험용 한글 글꼴 | 나눔고딕 또는 Noto Sans CJK | 합성 샘플(PDF·이미지)을 만들 때만 필요 (`tests/make_samples.py`의 `FONT` 목록). Noto CJK(.ttc)는 reportlab이 못 읽어 PDF 샘플은 내장 CID 글꼴로 자동 대체 |
| 데스크톱 창 (선택) | pywebview 6.2.1 + GTK(WebKit2GTK, PyGObject) 또는 Qt(PyQt/QtWebEngine) | 없으면 자동으로 브라우저 모드로 엶 (`app.py` `main`) |

설정·조치 기록·값 지문 키는 `$APPDATA`가 없으면 `~/.config/PI-SCAN/`에 저장됩니다 (`pii/settings.py` `data_dir`). 이 위치에는 비밀키(`local.key`)가 있으므로 권한을 `600`/`700`으로 두는 것을 권장합니다. Windows 처럼 계정으로 잠그지는 않으므로(아래 10번) 폴더를 복사해 가면 원래 값을 되짚을 수 있습니다.

## 3. 고쳐야 할 부분 (Windows 전용 10곳 — 8·9는 2026-12-02, 10은 2026-12-25 추가)

| # | 기능 | 위치 | Windows 동작 | 지금 리눅스 동작 | 권장 수정 |
|---|---|---|---|---|---|
| 1 | 드라이브 목록 | `app.py` `Api.list_drives` | 드라이브 문자·종류·용량 (kernel32) | `/`와 홈 폴더 2개만 보여 줌 | `/proc/self/mounts`에서 실제 파일 시스템(ext4·xfs·btrfs·nfs·cifs·vfat·exfat·ntfs 등)만 골라 마운트 위치·용량(`shutil.disk_usage`)을 보여 주기 |
| 2 | 파일 위치 열기 | `app.py` `Api._launch`, `reveal_in_explorer` | 탐색기에서 파일 선택 | `xdg-open`으로 부모 폴더만 엶 | D-Bus `org.freedesktop.FileManager1.ShowItems`(GNOME 파일 등 지원)를 먼저 쓰고, 실패하면 `xdg-open` |
| 3 | 휴지통 | `pii/actions.py` `recycle_file` → `_freedesktop_trash` | 시스템 휴지통 (SHFileOperationW) | freedesktop 규격: `~/.local/share/Trash/files` + `info/*.trashinfo` (확인됨, 파일 관리자에서 복원 가능) | 홈과 **다른 디스크**의 파일은 규격상 그 디스크 최상위 `.Trash-<uid>`를 써야 함. 지금은 홈 휴지통으로 옮기므로(복사 후 삭제) 큰 파일은 느림 |
| 4 | SSD 판별 (완전 삭제 안내 문구) | `pii/actions.py` `disk_kind` | PowerShell `Get-PhysicalDisk` | `/sys/block/*/queue/rotational`을 주 번호로만 대조 → LVM·RAID·암호화(dm) 장치에서는 '모름'이 될 수 있음 | `lsblk -no ROTA,PKNAME <장치>`로 실제 디스크까지 따라가기 |
| 5 | 창 테마(자동) | `app.py` `_window_bg` | 레지스트리의 앱 테마 | 항상 밝은 배경으로 시작 (화면 안의 테마는 브라우저 설정을 따름) | `gsettings get org.gnome.desktop.interface color-scheme` 값이 `prefer-dark`이면 어두운 배경 |
| 6 | 긴 경로 | `pii/extractors/base.py` `to_extended`/`long_path` | `\\?\` 확장 경로 | 바꾸지 않음 (리눅스는 필요 없음) | 수정 불필요 |
| 7 | 빌드·설치 | `build.bat`, `installer/pi-scan.iss`, `tools/setup_build_env.*`, `.github/workflows/build-windows.yml` | PyInstaller + Inno Setup | 없음 | `build.sh` 작성(PyInstaller `--onedir`는 리눅스에서도 동작), rpm은 `rpmbuild` spec 또는 fpm. 실행 파일은 **가장 오래된 대상 RHEL에서 빌드** (glibc 호환). 메뉴 등록용 `.desktop` 파일 추가 |
| 8 | 검사 중 절전 막기 (D-107) | `pii/power.py` `keep_awake_tick` (검사 감시 스레드 `Scanner._watch` 가 30초마다 부름) | `SetThreadExecutionState(ES_SYSTEM_REQUIRED)` 로 자동 절전만 늦춤 | 아무것도 하지 않음 (긴 검사 중 자동 절전 가능 — 깨어나면 그 자리부터 이어지고, 걸린 시간에서 절전 시간은 빠짐) | 검사 동안 `systemd-inhibit --what=sleep:idle --mode=block` 로 자식 프로세스를 띄워 두거나 D-Bus `org.freedesktop.login1.Manager.Inhibit` 를 잡았다가 끝나면 풀기 |
| 9 | 새 버전 알림 (D-99) | `pii/update.py` `LATEST_URL`·`PAGE_PREFIX`, 설정 `update_check` | GitHub 릴리스의 latest.json 을 읽고 Windows 설치 파일 페이지를 엶 | 같은 코드가 동작하지만 **Windows 설치 파일 페이지**로 안내함 | 리눅스판은 기본값을 끔(`update_check: False`)으로 하거나, 리눅스용 배포 위치(rpm 저장소·내부 서버)의 latest.json 주소로 바꾸기 (BACKLOG B-27 내부 서버 주소와 함께) |
| 10 | 비밀키·지난 결과 잠그기 (D-240) | `pii/winlock.py` `protect`/`unprotect`/`available`/`off_for_now` | 로그인한 계정으로 잠금 (DPAPI, `crypt32.dll`) | 잠그지 않음. 비밀키는 `local.key` 그대로, 지난 결과는 gzip 그대로 두고 권한(600)만 씀 | 데스크톱은 Secret Service(GNOME 키링·KWallet), 서버는 systemd-creds 나 기관의 키 관리 도구로 이 함수들만 바꾸면 됨. `off_for_now` 는 '잠금이 있지만 이번 실행에서만 쓸 수 없음'일 때 참 — 참이면 잠가 둔 것을 덮어쓰지 않음(D-250) |

### 3-1. 이미 리눅스에 맞춰 둔 부분

- **가상 파일 시스템 제외 (D-40):** `/` 전체를 검사할 때 `/proc`·`/sys`·`/dev`·`/run`에는 들어가지 않습니다 (`pii/scanner.py` `Scanner.LINUX_PSEUDO`). `/tmp`·`/var` 등을 더 뺄지는 기관 정책에 따라 정하세요. 기본 제외 폴더 이름 목록은 `pii/dictionaries/exclude_dirs.txt`에 있고, 경로가 아닌 **폴더 이름**으로 비교합니다.
- **숨김 폴더:** 이름이 `.`으로 시작하는 폴더는 건너뜁니다 (Windows의 숨김·시스템 속성 대신).
- **남은 임시 폴더 정리 (D-103):** 압축·첨부에서 꺼낸 파일의 임시 폴더(`/tmp/piscan_*`, `TMPDIR` 를 따름)에 주인 프로세스 번호를 적고, 켤 때 주인이 끝난 폴더를 덮어써 지웁니다. 주인 확인은 리눅스에서 `os.kill(pid, 0)` 로 합니다(`pii/tempfiles.py`). `/tmp` 가 tmpfs(메모리)면 재부팅 때 함께 사라집니다.
- **일시 중지·중지·이어서 검사·동영상 개선 (D-96·D-104·D-108~D-111):** 모두 플랫폼과 관계없는 코드라 리눅스에서도 같게 동작합니다(작업자 프로세스는 spawn 방식, 공유 사전은 `multiprocessing.Manager`). 측정도 리눅스 개발 환경에서 했습니다(docs/PERF.md). 지난 결과·이어서 검사 보관본은 `$APPDATA` 가 없으면 `~/.config/PI-SCAN/` 아래에 남습니다.
- **동영상 글자 인식 동시 처리:** Tesseract 를 스레드 여럿으로 동시에 부릅니다. RHEL 기본 Tesseract 4.1 은 5.x 보다 느릴 수 있어 동영상·스캔 PDF 체감 속도가 다를 수 있습니다(3-2).
- **휴지통:** freedesktop 규격의 `.trashinfo`를 남깁니다 (3장 3번).
- **완전 삭제:** 이름을 임의의 것으로 바꿈 → 0·1·0 으로 3회 덮어쓰고 매번 `fsync` → 길이 0 → 삭제(D-175·D-262). 리눅스에서도 같은 코드로 동작합니다. 이름을 바꾸려면 파일이 아니라 폴더에 쓸 권한이 있어야 하므로, 권한이 없으면 내용을 건드리지 않고 알립니다. 암호화 보관은 압축 파일과 그 폴더를 `fsync` 한 뒤 원본을 지웁니다.
  - ext4·xfs의 저널, 스냅샷(btrfs·LVM), SSD에서는 덮어쓰기만으로 이전 내용이 사라진다고 보장할 수 없습니다. 화면 안내 문구의 "BitLocker 등"을 "LUKS 등"으로 바꾸는 것을 권장합니다 (`ui/app.js` `confirmAction`).

### 3-2. RHEL 자동 시험에서 확인된 차이 (Rocky Linux 9, 2026-11-30)

- 시험 84개 중 82개 통과, 2개 실패. 실패 2개는 같은 원인입니다.
  - 합성 이미지(`08_신청서_스캔.png`, Noto 글꼴로 그림)의 이메일 줄을 Tesseract 4.1.1이 `5030.456[「(@6@×2100!16.000`처럼 잘못 읽어 이메일을 놓쳤습니다.
  - 같은 이미지의 휴대전화번호는 찾았습니다.
- Ubuntu 24.04(Tesseract 5.3.4, 나눔 글꼴)와 Windows 빌드(Tesseract 5, tessdata_best)에서는 통과합니다.
- 원인이 Tesseract 버전 차이인지 글꼴 차이인지는 아직 가려내지 않았습니다.
- **권장:** RHEL에서도 Tesseract 5와 tessdata_best(한국어)를 쓰고, 실제 스캔 문서 몇 장으로 인식률을 확인하세요. 4.1.1을 그대로 쓰면 이미지 속 개인정보를 더 많이 놓칠 수 있습니다.

### 3-3. 지원 Tesseract 버전과 지금의 자동 시험 상태 (2026-12-03, D-123 — 2차 심층 QA ⑩)

- **지원 최소 버전: Tesseract 5.0 이상**(한국어 kor·영어 eng 학습 데이터, Windows 빌드와 같은 tessdata_best 권장). RHEL 9 의 AppStream 기본 4.1.1 은 **지원 대상이 아님** — 쓸 수는 있으나 이미지·스캔 문서 속 글자를 더 많이 놓칠 수 있는 한계가 있습니다(아래 실측). 4.1 을 쓸 수밖에 없는 환경이면 이미지 검사 결과를 '참고'로만 보고, 중요한 스캔 문서는 Windows 판으로 다시 확인하세요.
- **4.1.1 과 5.x 차이(합성 이미지 `08_신청서_스캔.png`, 같은 시험)**

  | 환경 | Tesseract | 이 이미지의 이메일 | 휴대전화번호 |
  |---|---|---|---|
  | Rocky Linux 9 (AppStream) | 4.1.1 | 처음에는 놓침(`5030.456[「(@6@×2100!16.000` 처럼 읽음). 지금은 그 부분만 확대해 다시 읽어 찾음(D-155, 2026-12-25 확인) | 찾음 |
  | Ubuntu 24.04 | 5.3.4 | 찾음 | 찾음 |
  | Windows 빌드(묶음) | 5.x + tessdata_best | 찾음 | 찾음 |

  글꼴(Noto·나눔) 차이 영향은 아직 따로 가려내지 않았습니다. 이미지 한 장의 결과라 인식률 전체를 대표하지는 않습니다.

#### 3-3-1. 배포판별 Tesseract 설치 가능 여부 (2026-12-04 저장소 목록 직접 확인, D-138)

| 저장소 | Tesseract | 한국어 데이터 | 판정 |
|---|---|---|---|
| Rocky Linux 9 AppStream · CRB | 4.1.1 | `tesseract-langpack-kor` 4.1.0 | **지원 최소 버전(5.0) 미달** |
| EPEL 9 | 없음 | — | Tesseract 5를 여기서 받을 수 없음 |
| Rocky Linux 10 AppStream | **5.3.4** | `tesseract-langpack-kor` 4.1.0 (el10) | **지원 충족** |
| EPEL 10 | 확인되지 않음 | — | — |

- 결론: **Rocky 9에서는 패키지 설치만으로 5.x를 받을 수 없습니다.** 자동 업데이트는 같은 서버의 다른 프로그램에 영향을 줄 수 있고 관리자 권한이 필요해 앱이 하지 않습니다.
- Rocky 9 선택지(관리자 결정): ① Rocky 10(또는 RHEL 10)으로 옮김 ② Tesseract 5를 소스로 빌드해 `/opt` 같은 별도 경로에 설치하고 앱 설정 `tesseract_path`로 지정 ③ Windows 묶음과 같은 5.x 실행 파일을 배포본에 함께 넣음 (새 구성요소 — 승인 필요)
- `tessdata_best`(한국어 최고 품질 모델)는 저장소 패키지에 없습니다. 4.1 언어팩(`kor`)은 5.x에서도 읽히지만 인식률이 Windows 묶음과 다를 수 있습니다.

#### 3-3-2. 앱의 감지와 표시 (D-138)
- 검사 때 `tesseract --version`과 `--list-langs`를 한 번씩 묻습니다. 설정 `tesseract_path`나 묶음 경로가 가리키는 실행 파일 기준입니다.
- 버전이 5.0 아래면 **검사는 계속하고** 결과에 `⚠ 일부만 검사 — 글자 인식 엔진 Tesseract 4.1는 지원 최소 버전(5.0) 아래 …`를 표시합니다. 그 결과는 다음 검사 때 다시 검사합니다(엔진을 바꾸면 반영되도록).
- `kor` 또는 `eng` 데이터가 없으면 이미지 검사는 **실패(상태 '검사 못함')**로 기록하고 이유를 적습니다. 조용히 정상 완료로 넘기지 않습니다.
- 묻지 못한 경우(실행 파일이 없거나 응답 없음)는 막지 않고 기존 동작을 따릅니다.
- **자동 시험(`리눅스 시험`) 상태 — 이전 기록의 '통과'는 잘못이었음**
  - Ubuntu 3.11·3.12: 0.5.25 무렵부터 일시 중지 시험(`test_pause`) 2~3개가 자주 실패했습니다. 빠른 시험 서버에서 시험 영상이 먼저 끝나는 시험 쪽 문제였고, D-123 에서 시간에 기대지 않게 고쳤습니다(제품 기능 문제 아님). 고친 뒤 결과는 저장소의 Actions 실행 기록으로 확인하세요.
  - Rocky Linux 9(참고용, `continue-on-error`): 2026-12-25 실행(커밋 f8144ec)에서 전체 999개 가운데 실패 0개, 건너뜀 45개(7-Zip 없음 22개, 한글 글꼴·글자 인식 구성요소 없음 13개, Windows 전용 4개, LibreOffice 없음 3개, 그 밖 3개). **7z·rar 는 이 환경에서 시험하지 못했습니다.**
  - 처음에는 위 이메일 때문에 매번 2개(`test_accuracy_criteria`·`test_process_pool_same_result`)가 실패했습니다. 지금은 잘못 읽은 부분만 확대해 다시 읽어(D-155) 이 이메일을 찾으므로 통과합니다. 합성 이미지 한 장의 결과이므로 4.1 이 지원 대상이 된 것은 아닙니다.

## 4. 시험 방법

```bash
# 1) 엔진·시험용 패키지 (화면 창 없이)
python3.12 -m venv .venv && . .venv/bin/activate
grep -v -i -E "^(pyinstaller|pywebview)" requirements.txt > /tmp/req-engine.txt
pip install -r /tmp/req-engine.txt -r requirements-dev.txt
```

```bash
# 2) 합성 샘플 → 단위·통합 시험 → 정확도 평가 (실제 개인정보 파일은 쓰지 않음)
python tests/make_samples.py && python -m unittest discover -s tests && python tests/accuracy.py
```

```bash
# 3) 화면 확인 (브라우저 모드 — 출력되는 주소를 브라우저로 엶)
python app.py --browser
```

```bash
# 4) 성능 (CSV 10만 행, 문서 N개, 메모리)
python tests/perf.py --docs 300 --out build/perf_linux.md
```

- **GitHub 자동 시험:** 저장소에 올릴 때마다 `리눅스 시험` 작업이 돕니다.
  - `ubuntu` 작업은 반드시 통과해야 합니다.
  - `rhel-compatible`(Rocky Linux 9) 작업은 패키지 이름이 배포판마다 달라 참고용으로 둡니다(실패해도 전체를 실패로 하지 않음 — 그래도 결과는 3-3 처럼 실패로 기록). 실제 RHEL 구성(가입 저장소, 내부 미러)에 맞게 고쳐 쓰세요.
- **OCR 위치 차이:** 학습 데이터(tessdata) 종류가 다르면 글자 인식 결과의 줄 번호가 Windows 빌드와 조금 다를 수 있습니다. 시험은 OCR 위치를 느슨하게 비교합니다 (D-25).

## 5. 수행사가 확인해야 할 사항

1. 대상 RHEL 버전과 사용할 Python(3.11/3.12) 패키지
2. Rocky 9에서 Tesseract 5를 쓸지 결정 (3-3-1 참고: EPEL 9에는 없고, Rocky 10 AppStream에 5.3.4가 있음). 쓸 수 없으면 소스 빌드 또는 배포본 포함 방식을 정함
3. 데스크톱 창 방식: GTK(WebKit2GTK) 또는 Qt. 끌어다 놓기에서 전체 경로(`pywebviewFullPath`)를 받는지 확인 (`app.py` `run_desktop` `on_drop`)
4. 검사 대상: 네트워크 마운트(NFS·CIFS) 포함 여부. 기관 정책상 제외할 경로
5. 권한: 일반 사용자 권한으로 실행. 읽을 수 없는 폴더는 '검사 못한 폴더'로 기록되고 검사는 계속됩니다
6. SELinux 정책 아래에서 홈 밖 경로의 읽기·삭제 동작
7. DRM: Fasoo 등 리눅스용 DRM 클라이언트가 있는 경우, 판별 규칙(`pii/extractors/protect.py`)이 맞는지

## 6. 바꾸면 안 되는 원칙 (설계서 0장·8장)

- 파일 내용과 결과를 PC 밖으로 보내지 않습니다 (외부 통신 없음). 예외는 사용자가 켠 새 버전 알림 하나뿐이며, 버전 정보를 받기만 하고 보내는 정보는 없습니다(D-99, 3장 9번).
- 검사 중 자동 보관·이어서 검사 보관본에도 원래 글자는 넣지 않습니다(가린 값·위치·값 지문·다시 시작할 위치만, D-108·D-109).
- 결과·기록·내보내기 파일에는 원문 값을 남기지 않습니다. 가린 값과 값 지문(HMAC)만 남깁니다.
- 비밀번호(암호화 보관)는 저장하거나 기록하지 않습니다.
- 조치(삭제·암호화 등)는 사용자가 직접 고를 때만 합니다. 자동으로 조치하지 않습니다.
- 시험 자료는 합성(가짜) 자료만 씁니다.
