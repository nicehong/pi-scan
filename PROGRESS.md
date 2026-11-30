# PI-SCAN 진행 기록

> 작업이 중단되면 이 파일부터 읽고 '다음 작업'부터 이어서 진행한다. 기준 문서: docs/DESIGN.md, 결정 기록: docs/DECISIONS.md

## 단계별 상태 (설계서 13장)
| 단계 | 상태 | 완료 기준 확인 결과 |
|---|---|---|
| M1 뼈대·설정·legal_basis·생성기 | 완료 | `tests/make_samples.py` → 형식별 샘플 17개 + answers.json(정답) + raw_values.json(심은 가짜 원문 1,388개) |
| M2 detectors·context | 완료 | 19개 항목·결합 판단·민감정보·가려진 값. A 재현율 100%, A·B 정밀도 100%, 오탐 방지 목록 0건 |
| M3 텍스트·CSV·엑셀 + scanner + cli | 완료 | `python cli.py tests/samples -o result.xlsx` 결과가 정답과 일치 (위치 정확도 100%) |
| M4 docx·pptx·pdf·hwpx·hwp·이미지 | 완료(HWP 실물 미검증) | 형식별 위치 100%, 암호 PDF·암호 xlsx·손상 docx·zip → '검사 못함'. HWP 는 합성 레코드 단위 시험만 |
| M5 exporter | 완료 | 엑셀(5개 시트)·CSV·JSON 에 심은 원문 1,388개 중 0개 (자동 테스트) |
| M6 화면 + pywebview | 완료(Windows 창 미검증) | 개발용 브라우저 모드에서 Playwright 로 끌어놓기 경로 전달·진행률·중지·결과·상세 카드·필터·더 보기·저장·설정·도움말 확인, 화면 오류 0건 |
| M7 빌드·README·성능 | 부분 완료 | GitHub Actions(windows-latest)에서 빌드 도구 자동 준비 → 시험 40개 → exe 빌드 → 묶음 OCR 점검 → 설치 파일 생성까지 **성공**(2026-11-30). **깨끗한 Windows PC 에서 설치·실행 확인은 미완료** |

## 화면 캡처 (M6)
| 화면 | 파일 |
|---|---|
| 시작 전 | ![](docs/screenshots/1_시작.png) |
| 검사 완료 요약 | ![](docs/screenshots/2_결과요약.png) |
| 다음에 할 일·파일별 결과 | ![](docs/screenshots/3_결과_파일별.png) |
| 상세 카드(3열) | ![](docs/screenshots/4_상세카드.png) |
| 설정 바꾸기(탐지 항목 선택) | ![](docs/screenshots/5_설정.png) |
| 도움말 | ![](docs/screenshots/6_도움말.png) |
| 개인정보 처리 방식 | ![](docs/screenshots/7_처리방식.png) |
| 검사 중 | ![](docs/screenshots/8_검사중.png) |

## 시험 현황
- 단위·통합 시험 39개 통과: `python -m unittest discover -s tests`
- 정확도: `python tests/accuracy.py` → a_recall 1.0, ab_precision 1.0, loc_accuracy 1.0, 누락·초과·등급 불일치·오탐 0
- 성능(리눅스 4코어): CSV 10만×20열 19.1초, 문서 1,000개(평균 0.95MB) 215.4초, 최대 메모리 567MB

## 파일 위치
- 진입점: `app.py`(화면), `cli.py`(명령줄) / 엔진: `pii/*` / 화면: `ui/*` / 빌드: `build.bat`, `installer/pi-scan.iss`
- 문서: `README.md`, `docs/DESIGN.md`, `docs/DECISIONS.md`, `docs/PERF.md`

## GitHub 빌드에서 고친 문제
- Tesseract 설치 파일 서명 없음 → 패키지 관리자 설치(D-23)
- Windows 콘솔 cp1252 한글 출력 오류 → UTF-8 고정(D-24)
- OCR 줄 번호 차이 → 참고 정보로 보고(D-25)
- pytesseract 따옴표 처리로 학습 데이터 경로 오류 → TESSDATA_PREFIX(D-26)
- Actions 구성요소 Node.js 20 지원 종료 예고 → checkout@v5·setup-python@v6·upload-artifact@v6 (upload-artifact@v5 는 여전히 Node.js 20 대상이라 v6 으로)

## 2차 보완 (사용자 요청, 진행 중)
| 항목 | 상태 |
|---|---|
| DRM·암호화 파일 식별, 열지 못한 폴더 기록 | 완료 (D-27·D-29) |
| 로딩 화면, 시작 직후 오류 페이지 제거, 끌어놓기 수정 | 완료 (D-28) — Windows 확인 필요 |
| 일시 중지 | 완료 (엔진·API·버튼) |
| 하위 폴더 검사 기본 체크, 설정 닫을 때 메뉴 스크롤 원위치 | 완료 |
| 화면 개편 (시안 확정본: 대상 모으기 → 검사 시작, 목록+상세, 파일 위치, 일시 중지, 설정 서랍, 시스템 테마) | 완료 (D-30), 화면 캡처 docs/screenshots/v2 — Windows 확인 필요 |

## 3차 보완: 조치·오탐 (D-31)
| 항목 | 상태 |
|---|---|
| 조치 상태·이력 보고서(엑셀 '조치 이력') | 완료 |
| 예외(보관 근거·파일 전체 오탐), 위치 오탐, 값 허용 목록(HMAC), 오탐 문맥 단어 | 완료 |
| 완전 삭제(기본)·휴지통 | 완료 — Windows 휴지통 API 는 Windows 확인 필요 |
| 조치 후 자동 재검사 | 완료 |
| 암호화 보관(AES-256 압축), 마스킹 사본 | 다음 단계 |
| 시험 | 57개 통과(1개는 root 권한이라 건너뜀), 화면 캡처 docs/screenshots/v2/act_* |

## 4차: PLAN 단계 2 (v0.4.0)
| 항목 | 상태 |
|---|---|
| 2-A 자막 검사·동영상 '검사하지 않음' 표시 | 완료 (D-34), 정확도 시험 포함 |
| 2-B 암호화 보관(AES-256 zip, 검증 후 원본 완전 삭제) | 완료 (D-35), 7-Zip 으로 열림 확인 |
| 시험 | 전체 통과(1개는 root 권한이라 건너뜀) |

## 버그 리포트 처리 (0.4.1, D-36)
| 제보 | 조치 |
|---|---|
| 보도자료 HTML(pdf2htmlEX)에서 이메일 오탐 4, 민감정보(유전정보) 오탐, 담당자 이름 미탐, 직통번호 '의심', 소스 기준 위치 | 보이는 글자만 추출하는 HTML 추출기, 영문 키워드 단어 경계, 근처 줄 문맥(직위어→이름·번호), 쪽 위치 — 제보 파일 결과 16건(오탐 0) |

## 남은 작업 계획
**docs/PLAN.md** 참고 — 단계 0 확정, 단계 2 완료. 남은 것: 단계 1(Windows 실물 확인 — 사용자), 보류: 단계 3(마스킹 사본)·4(영상 장면 글자 인식)는 마지막에 진행 여부 결정

## 다음 작업 (Windows PC 필요)
1. `build_all.bat` 실행(빌드 도구 자동 설치 + 빌드) 또는 GitHub Actions 'Windows 빌드' 실행 → exe·설치 파일 생성, OCR 자동 점검 통과 확인
   - `tools/setup_build_env.ps1` 은 작업 환경에 PowerShell 이 없어 **실행 검증을 못 했음** (첫 실행 결과 확인 필요)
2. 깨끗한 Windows 10/11 에서 설치 → 끌어놓기(pywebview 실제 경로 전달)·파일/폴더 선택 창·저장 창·[파일 열기] 확인
3. 실물 HWP 샘플(가짜 정보)로 위치 대조 (`tests/fixtures/manual/`)
4. `python tests/perf.py` 를 Windows 에서 다시 실행해 docs/PERF.md 갱신, 설치 파일 크기 기록(build\build_report.txt)

## 사용자 확인 필요 (docs/DECISIONS.md)
- D-01 미결 사항 기본값(민감정보 사전 그대로, 원문 저장 옵션 없음, zip·얼굴 2차)
- D-03 외국인등록번호 검증식 공식 출처
- D-14 tessdata_best / fast 선택
- D-18 엑셀(xlsx) 속도 개선을 위한 전용 파서 도입 여부
