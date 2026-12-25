# AI 에이전트 작업 안내 (PI-Scan)

이 저장소에서 코드를 고치는 모든 AI 에이전트(도구 종류와 상관없이)를 위한 안내입니다.
작업을 시작하기 전에 끝까지 읽고 따르세요. 사람 개발자에게도 같이 적용됩니다.

## 1. 반드시 지킬 것 (사용자 지시)
- **모든 대답·설명·기록은 한국어 존댓말로 씁니다.** 진행 중 짧은 안내, 표, 커밋 메시지, 문서까지 모두 해당합니다. 한자는 쓰지 않습니다.
- **영문·숫자 뒤의 조사는 붙여 씁니다**: `PI-Scan을`, `Windows에서`, `SSD는`, `tesseract.exe가` (띄우지 않음). 지시어 '이'(이 파일·이 위치)는 앞말과 띄웁니다 (D-128).
- **Windows 빌드는 사용자가 "빌드해 줘"라고 할 때만** 돌립니다. 리눅스 시험은 올릴 때마다 자동으로 돕니다.
- **새 구성요소(의존성·패키지)를 넣기 전에 사용자 승인을 받습니다.** `requirements*.txt` 는 승인 없이 바꾸지 않습니다.
- **실제 개인정보 원래 값은 어디에도 남기지 않습니다.** 화면·결과 파일·로그·시험 코드·커밋·문서 모두 해당합니다. 시험 자료는 **지어낸(합성) 값만** 씁니다.
  - 합성 번호도 탐지기가 걸러내는 반복 무늬(예: `010-1212-3434`)는 피하세요. 실제로 검출되는지 먼저 확인합니다.
- **확인하지 않은 일을 완료했다고 보고하지 않습니다.** 시험을 돌리지 않았으면 "돌리지 않았다"고 씁니다.
- **기존 파일과 원본 자료는 임의로 지우거나 덮어쓰지 않습니다.** 셸에서 변수로 만든 경로를 `rm -rf` 하지 마세요.
- 이 내용은 `CLAUDE.md` 와 같습니다. 두 파일이 다르면 `CLAUDE.md` 와 사용자 지시가 우선합니다.

## 2. 작업 전에 읽을 문서
| 문서 | 내용 |
|---|---|
| `PROGRESS.md` 맨 위 '현재 상태' | 지금 판, 시험 상태, 최근 반영, 사용자 확인이 필요한 것, 다음 작업 |
| `docs/DECISIONS.md` | 사용자가 정한 결정(D-번호). **이미 정한 동작을 임의로 바꾸지 마세요.** 예: 암호화 보관은 검증 뒤 원본 삭제만(원본 유지 선택지 없음), '같은 값 묶어 보기'는 기본 켬, 리눅스는 Tesseract 5.0 이상 지원 |
| `docs/PLAN.md` · `docs/BACKLOG.md` | 남은 일과 결정 대기 항목 |
| `docs/UI_0.6.0_PLAN.md` | 0.6.0 화면 개편 단계와 올리는 조건 (별도 갈래 `ui-0.6.0` 에서 작업) |
| `docs/DESIGN.md` | 처음 설계(6.3a 는 지금의 결과 화면) |
| `README.md` | 사용법·개인정보 처리 방식·알려진 한계 |
| `docs/PORTING_LINUX.md` | 리눅스·RHEL 차이와 한계 |
| `docs/EXTERNAL_BENCHMARK.md` · `docs/RESEARCH_PII_ENGINES.md` | 외부 공개 시료(KDPII 등)·다른 엔진과의 비교 측정, 다른 엔진에서 배운 점 |
| `docs/BLIND_PLAN.md` · `docs/ACCURACY_PLAN.md` | 블라인드 시험(C단계)·실제 업무 자료 검증 계획 |
| `docs/COMMERCIAL_ROADMAP.md` | 상용화에 필요한 빈칸·순서·진행 상태(4장을 작업 때마다 갱신) |

## 3. 코드 구조
| 위치 | 역할 |
|---|---|
| `pii/scanner.py` | 검사 엔진(파일 목록, 여러 작업자, 일시 중지·이어서 검사, 결과 조회·요약·지난 검사와 비교) |
| `pii/detectors.py` · `pii/context.py` | 탐지 규칙·등급·결합 판단 |
| `pii/extractors/` | 파일 형식별 글자 꺼내기(문서·표·PDF·이미지 글자 인식·동영상·압축·메일). 내용으로 실제 형식 판별은 `sniff.py`, 글자 인식 보정·다시 읽기는 `binary.py` |
| `pii/actions.py` | 조치(암호화 보관·완전 삭제 0·1·0 3회·휴지통·예외·오탐·검토 기록. 암호화 보관은 KCMVP 검증필 아님, 기관은 `PISCAN_DISABLE_ENCRYPT=1` 로 끔 — D-177. 검사한 뒤 바뀐 파일에는 하지 않음: `seen=scan_mark(결과)` 를 넘김 — D-228) |
| `pii/exporter.py` · `pii/report.py` | 결과 저장(엑셀·CSV·JSON)·한 장 요약 보고서(PDF) |
| `pii/session_store.py` · `pii/settings.py` · `pii/tempfiles.py` | 지난 결과 보관·설정·임시 폴더 정리 |
| `pii/links.py` | 연결 폴더(정션) 알아보기와 파일의 실제 위치(D-247). `os.walk` 은 Windows 의 연결 폴더로 들어가므로, 임시 폴더를 훑어 지우는 코드는 `links.walk_inside` 를 씀 |
| `app.py` | 화면과 엔진을 잇는 API(데스크톱 창·개발용 브라우저 모드) |
| `ui/` | 화면(`index.html`·`app.js`·`style.css`) |
| `cli.py` | 명령줄 검사(결과 코드 0 없음·1 있음·2 오류) |
| `installer/pi-scan.iss` · `build.bat` · `.github/workflows/` | 설치 파일·빌드·자동 시험 |
| `tests/` · `tools/ui_test.py` | 단위·통합 시험, 화면 자동 시험 |
| `tools/bmt/` | 다른 제품과의 비교 시험(BMT) 합성 시료·정답표 생성(`make_bmt.py`), 다른 제품 결과를 정답표에 채우기(`fill_vendor_report.py`). 만든 시료·결과는 저장소에 넣지 않음 |

## 4. 개인정보 처리 원칙 (코드를 고칠 때도 유지)
- 원래 값은 메모리에서 판정에만 씁니다. 결과·로그·보관본에는 **가린 값·위치·값 지문(HMAC)** 만 남깁니다. 지문은 비밀키·가린 값과 함께 있으면 원래 값을 되짚을 수 있으므로 '복원할 수 없다'고 적지 마세요. 비밀키와 지난 결과는 Windows 계정으로 잠급니다(`pii/winlock.py`, D-240) — 데이터 폴더에 값 지문이 든 파일을 새로 만들면 같은 방법으로 잠그세요.
- 로그에는 파일 경로·처리 시간·오류 종류만 남깁니다. 압축 안의 파일 이름처럼 개인정보일 수 있는 것은 로그에 쓰지 말고 **수만** 남기세요.
- 조치는 **사람이 고를 때만** 실행합니다. 자동으로 지우거나 옮기지 않으며, 실행 전에 확인 창을 띄웁니다.
- 원본 삭제·암호화 보관을 바꿀 때는 시험(`tests/test_encrypt_safety.py`, `tests/test_actions.py`)으로 안전을 확인하기 전에 완료로 보고하지 않습니다.
- 데이터 폴더(`%APPDATA%\PI-SCAN`, 리눅스 `~/.config/PI-SCAN`)의 파일은 `pii.settings.write_private`(600·원자적)로 씁니다.

## 5. 시험 (고친 뒤 반드시) — 단계별로 (사용자 지시 2026-12-06: 매번 전체 시험은 시간이 너무 걸림)
| 언제 | 돌릴 것 | 시간 |
|---|---|---|
| 고치는 중 | 관련 시험 파일만 `python tests/quick.py test_core test_ocr_fix` | 몇 초 |
| 커밋·올리기 전 | 빠른 시험 `python tests/quick.py` (느린 시험 6개 파일 제외) | 약 2분 |
| 올린 뒤 | 리눅스 자동 시험이 전체를 돌림 — 기다리지 말고 다음 일을 하다 결과를 확인, 실패하면 고침 | 기다림 없음 |
| 빌드 전 | 전체 시험 (아래 첫 줄)과 화면 자동 시험 두 크기 | 약 4분 |
| 탐지 규칙을 바꿨을 때만 | 정확도·외부 시료(`tools/qa/external_bench.py`)·BMT 재검사·법령 전문 오탐 | 필요할 때 |
| 검사기·일시정지·이어서 검사·동영상·글자 인식 시간 제한을 고쳤을 때 | 느린 시험 `python tests/quick.py --slow` | 약 7분 |
```bash
python tests/parallel.py                              # 전체를 나눠 함께(리눅스 4코어 약 4분) — 빌드 전에는 이것, build.bat 도 같음 (D-206)
python -m unittest discover -s tests -p "test_*.py"   # 전체 — 빌드 전·리눅스 자동 시험 (2026-12-25 기준 999개, 건너뜀은 환경에 따라 3~8개, 7-Zip 이 없는 Rocky 9 는 45개 — 5판 전체 생성 시험은 BMT_FULL=1)
python tests/quick.py                                 # 빠른 시험 — 커밋 전 (2026-12-25 기준 959개, 약 2분 — 취소 시험이 가끔 경합으로 실패하면 단독 재실행)
python tests/accuracy.py                              # 정확도(합성 시료 기준) — missing·extra 등 모두 0
python tools/realdoc/eval.py                         # 업무 문서 모양 항목별 오탐·누락 (tests/test_realdoc.py 가 기준과 비교)
```
- 결함을 고칠 때는 **재현 시험을 먼저** 쓰고, 고치기 전에 실패하는 것을 확인한 뒤 고칩니다.
- 시간에 기대는 시험(`sleep` 후 '아직 검사 중'이라고 가정)은 쓰지 마세요. 빠른 시험 서버에서 실패합니다. 동영상 시험은 시험 전용 설정 `_test_frame_sleep` 와 '진행이 보고될 때까지 기다리기'를 씁니다(`tests/test_pause.py` 참고).
- BMT 재검사는 주요 탐지율만 보지 말고 **대용량 폴더(10_)까지 파일별 차이**를 반드시 확인합니다(D-173 — 대용량 엑셀의 카드 퇴행이 주요 탐지율 집계에서 빠져 두 판 동안 드러나지 않았음).
- 모듈 몇 개만 골라 돌릴 때는 `python tests/quick.py 모듈이름` 을 씁니다(경로를 맞춰 줌 — `python -m unittest tests.test_core` 처럼 직접 부르면 준비 단계가 실패할 수 있음). 최종 판정은 빌드 전 전체 실행으로 합니다.
- **화면을 고쳤다면** 화면 자동 시험도 돌립니다(Python 용 Playwright 1.49.0 필요 — 프로젝트 구성요소가 아니므로 개발 환경에만 설치):
  ```bash
  python tools/ui_test.py 출력폴더                 # 개발용 브라우저 모드(Chromium). 다른 Chromium 을 쓰려면 PW_CHROMIUM_PATH
  PISCAN_UI_SIZE=1028x753 python tools/ui_test.py 출력폴더   # 빌드 서버(1024x768)와 같은 작은 창. 빌드 전에는 두 크기 모두 돌린다
  ```
  Windows 빌드는 빌드한 프로그램의 실제 창으로 같은 시험을 돌리고, **실패하면 설치 파일을 올리지 않습니다.**
- 리눅스 CI 의 Rocky 9 작업은 참고용이라 실패해도 전체 결과는 성공으로 나옵니다. **전체 결과만 보고 '통과'라고 적지 말고** 실행 요약의 'Rocky Linux 9 시험' 칸이나 경고를 확인하세요.
- `ui/app.js` 를 고친 뒤 `node --check ui/app.js` 로 문법을 확인합니다.
- 화면 확인용 실행: `python app.py --browser --port 8800 --no-open` (설정·결과는 `APPDATA` 를 임시 폴더로 바꿔서 실행하세요).

## 6. 기록
- **진행**: `PROGRESS.md` 에 무엇을 고쳤는지, 재현 시험과 고치기 전·후 결과, 아직 확인하지 못한 환경을 적습니다. 맨 위 '현재 상태' 표도 최신으로 맞춥니다.
- **결정**: 사용자가 정한 것과 설계에 영향을 주는 변경은 `docs/DECISIONS.md` 맨 아래에 다음 번호(맨 아래 번호 + 1, 2026-12-05 기준 D-168부터)로 한 줄 표를 추가합니다.
- 사용자 화면에 보이는 동작을 바꿨으면 `README.md` 와 앱 도움말(`ui/index.html`)도 맞춥니다.

## 7. 브랜치와 올리기
- 같은 변경을 **`main` 과 `release-0.5.0` 두 브랜치에 모두** 올립니다. 한쪽에만 올리면 두 브랜치 내용이 갈라집니다.
- **다른 에이전트·사람과 동시에 작업할 수 있습니다.**
  - 강제로 덮어쓰기(`push --force`)는 하지 않습니다.
  - 올리기가 거절되면 최신 내용을 받아 합친 뒤 다시 올립니다.
  - 큰 변경은 별도 브랜치에서 작업하고 끌어오기 요청(PR)으로 올리는 것을 권장합니다.
- 작업을 시작할 때 `git fetch` 로 최신 내용을 받고, `PROGRESS.md` 에 다른 에이전트의 진행 중 작업이 있는지 확인하세요.
- 커밋 메시지는 한국어로, 무엇을 왜 바꿨는지 씁니다. 결정 번호가 있으면 함께 적습니다(예: `(D-126)`).

## 8. 빌드·릴리스 (사용자가 요청할 때만)
- 판 번호는 세 곳을 함께 올립니다: `pii/__init__.py`(VERSION), `build.bat`(set VERSION), `installer/pi-scan.iss`(AppVersion).
- 빌드 전 점검(D-166): 리눅스 자동 시험의 '무작위 글자 견고성 점검'(`tools/qa/robust.py`)과 '외부 공개 시료 회귀 점검'(`tools/qa/external_bench.py`, 기준 `tools/qa/external_baseline.json`)이 통과한 커밋만 빌드합니다. 탐지가 일부러 좋아졌으면 `python tools/qa/external_bench.py --update` 로 기준을 올리고 이유를 DECISIONS 에 적습니다(기준을 낮추는 것은 사용자 승인).
- 출시 안내는 `docs/RELEASE_NOTES_<판>.md` 에 씁니다. '주요 변경' 아래 첫 다섯 줄(`- ` 로 시작)이 새 버전 알림(latest.json)에 나옵니다. 바뀐 점은 마지막 공개 릴리스(2026-12-24 기준 v0.5.49) 이후를 모두 담습니다. 0.5.47 은 `docs/RELEASE_NOTES_0.5.47.md`(공개됨, 게시하지 않은 0.5.46 내용 포함), 0.5.48 은 `docs/RELEASE_NOTES_0.5.48.md`(공개됨), 0.5.49 는 `docs/RELEASE_NOTES_0.5.49.md`(공개됨), 다음 판은 `docs/RELEASE_NOTES_0.5.50.md`(초안). 함께 배포하는 구성요소의 판·취약점은 `docs/THIRD_PARTY_SECURITY.md` 에서 관리합니다 — 판을 바꾸면 그 문서도 같이 고치고, 매달 첫 주에 취약점을 확인합니다(D-174).
- Windows 빌드: `gh workflow run build-windows.yml --repo nicehong/pi-scan --ref main`. 결과는 실행의 Artifacts(`build-report`의 `ui_test`·`perf_windows.md`·`build_report.txt`)에서 확인합니다.
- 빌드 서버마다 성능 측정이 30~45% 달라질 수 있습니다. 목표를 넘으면 같은 기계에서 이전 판과 비교해 코드 탓인지 확인합니다(`docs/PERF.md`).
- 릴리스 게시는 사용자가 웹 화면에서 합니다.
