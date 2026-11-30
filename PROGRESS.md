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

## 디버깅·개선 대기 목록
**docs/BACKLOG.md** — 사용자가 '일제 반영'을 요청할 때 한꺼번에 반영 (현재 B-01~B-05)

## Windows 확인 결과 (2026-11-30, 사용자)
1-1 시작·로딩, 1-2 끌어놓기, 1-3 드라이브·파일 위치·테마, 1-4 조치, 1-7 WebView2, 1-9 0.4.1 버그 수정, 1-10 자막·동영상·암호화 보관 — **확인 완료**. 1-5 실물 HWP·DRM 보류. 1-6 은 GitHub 빌드 자동화로 대체(B-04).

## 해야 할 일
**docs/PLAN.md 맨 위 '해야 할 일' 표(T-01~T-10)** 가 최신

## 남은 작업 계획
**docs/PLAN.md** 참고 — 단계 0 확정, 단계 2 완료. 남은 것: 단계 1(Windows 실물 확인 — 사용자), 단계 5(리눅스 RHEL판 — 세부 결정 필요), 보류: 단계 3(마스킹 사본)·4(영상 장면 글자 인식)는 마지막에 진행 여부 결정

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

## 일제 반영 (2026-11-30 사용자 지시) — 진행 기록
목표: BACKLOG B-01~B-06 전부 반영 → v0.5.0
순서: ① B-06 HWP 사유 ② B-03 엑셀 빠른 해석기 ③ B-02 암호화 진행률 ④ B-01 같은 값 묶기 ⑤ B-04 빌드 성능·크기 기록 ⑥ B-05 리눅스 이식 안내서·시험 작업 ⑦ 전체 시험·문서·zip
완료: (단계마다 아래에 추가)
- ① B-06 완료: HWP 배포용 문서 사유 구분 + 시험(test_hwp_password_vs_distribution_reason)
- ② B-03 완료: 엑셀 빠른 해석기(pii/extractors/excel.py, 실패 시 openpyxl 이어 읽기), 시험 tests/test_excel_fast.py, Excel 모양 시험 파일 도구 tests/excel_like.py.
  측정(3만 행): 해석만 0.56→0.27초, 파일 전체 검사 2.32→2.13초(검출 단계가 대부분). openpyxl 의 시트 범위(dimension) 잘림 문제도 해소
- ③ B-02 완료: 암호화 진행 창(단계·막대·작업량·현재 파일·남은 시간·취소), 뒤에서 처리(start_encrypt/get_encrypt_status/cancel_encrypt), 압축과 지문 계산을 한 번 읽기로 합침, 취소·실패 시 만들던 zip 삭제. 시험 4개 추가, 화면 docs/screenshots/v5/1_암호화_진행.png
- ④ B-01 완료: ① 요약 '위험도 높은 발견 위치'를 파일+항목+같은 값으로 묶음('13·16·19번째 줄 (3곳)') ② '다른 파일 N개' 배지·펼치면 파일로 이동 ③ 파일 상세·전체 보기 '같은 값 묶어 보기' ④ [이 파일의 같은 값 모두 오탐] ⑤ 요약 막대 '검출 / 서로 다른 값'. 엑셀·CSV '상세'에 '같은 값 반복 수(이 파일)'·'같은 값이 있는 다른 파일 수' 열, '요약'에 서로 다른 값. 판별은 값 지문(HMAC). 시험 3개, 화면 v5/2·3
- ⑤ B-04 완료: build-windows.yml 에 성능 측정(perf.py --docs 300 → build/perf_windows.md, build-report 에 포함)·실행 요약(크기·성능) 단계. perf.py --docs/--out, Windows 글꼴, psutil(시험용)
- ⑥ B-05 완료: docs/PORTING_LINUX.md, .github/workflows/test-linux.yml(Ubuntu 24.04 py3.11·3.12 필수 + Rocky 9 참고용), 리눅스 휴지통 .trashinfo, 가상 파일 시스템 제외(D-40), 시험용 엑셀 도구 3.11 호환. Python 3.11 venv 에서 시험 82개 통과 확인, 3.9 는 Pillow 13 때문에 불가
- ⑦ 마무리 완료: 버전 0.5.0(pii/__init__.py·build.bat·pi-scan.iss), README·도움말, DECISIONS D-40~D-44, BACKLOG 전부 '반영', PLAN 해야 할 일 상태 갱신, PERF 엑셀 비교. 시험: Python 3.13 82개·3.11 82개 통과(건너뜀 2: Windows 전용), 정확도 A 재현율·A/B 정밀도·위치 1.0
- 남은 확인(사용자): GitHub 에서 Windows 빌드 실행 → 0.5.0 설치 후 같은 값 묶기·암호화 진행 창 확인, 성능 기록(build-report/perf_windows.md) 확인, '리눅스 시험' 작업 첫 실행 결과 확인

## GitHub 반영 (2026-11-30)
- 브랜치 release-0.5.0 으로 올림 (GitHub main 0.4.1 위에 커밋 1개 + 후속 수정). main 은 그대로
- Windows 빌드 성공(10분). 첫 자동 측정: 빌드 서버 2코어라 작업자 1개 → 문서·CSV 목표 미달(서버 사양), 메모리 통과, 설치 파일 354.8MB / 설치 후 195.7MB (docs/PERF.md)
- 리눅스 시험: Ubuntu 3.11·3.12 통과. Rocky 9(참고용)는 시험 샘플 PDF 글꼴(Noto CJK .ttc, PostScript 윤곽선)을 reportlab 이 못 읽어 실패 → make_samples 에 reportlab 내장 한글 CID 글꼴 대체 경로 추가(이 경로로 만든 PDF 도 정답과 같게 검출 확인)
- Rocky 9 재실행: 샘플 생성 통과, 시험 84개 중 82개 통과. 실패 2개는 RHEL 9 AppStream Tesseract 4.1.1 이 합성 이미지의 이메일 줄을 잘못 읽은 것(휴대전화는 검출) → 시험 기준은 유지하고 PORTING_LINUX.md 3-2 에 기록, Tesseract 5 권장

## 0.5.1 (2026-11-30, 사용자 지시로 바로 보완 — BACKLOG B-07~B-10)
- 전체 선택 늘 표시, 암호화 '압축 파일 만드는 방식' 선택(기본 파일마다 따로), 미검출·검사 못함 파일 빼기(기본), 오탐 버튼 마우스 올림 설명, 파일 목록 글자 잘림 수정, 등급 선택 상자 앞으로. 화면 확인(브라우저), Windows 글꼴은 사용자 확인 필요

## 0.5.2 (2026-11-30) — [검출 값 보기] (D-45, B-11)
- 펼친 줄에서 한 건씩 파일을 다시 읽어 원래 값·문맥 15초 표시, 조회 기록 없음, 설정으로 끄기. 시험 2개 추가, 합성 샘플 2,211건 재확인, 화면 v5/4

## 0.5.3 (2026-11-30) — 파일 목록 너비 조절 (B-12)
- 손잡이 끌기·두 번 눌러 기본값·키보드, 너비 기억. 브라우저에서 끌기·최대 너비 제한·다시 열었을 때 복원·키보드 확인

## 0.5.4 (2026-11-30) — 화면 글꼴 (D-46)
- 가린 값·검출 값 한글이 굴림체로 깨짐 → 맑은 고딕, 화면 11px 글자 → 12px. GitHub Windows 서버에서 실제 글꼴 이름·확대 캡처로 재현·확인(tools/font_check.py, '화면 글꼴 점검' 작업)

## 공식 릴리스·공개 준비 (2026-11-30)
- main 을 0.5.4 로 (release-0.5.0 빨리 감기). 릴리스 노트 docs/RELEASE_NOTES_0.5.4.md
- 이 세션은 태그 push·릴리스 생성·저장소 설정 변경이 막혀 있음(403) → 사용자가 GitHub 화면에서 릴리스 게시, 게시하면 Windows 빌드가 설치 파일·압축 해제형·SHA256 을 자동 첨부(build-windows.yml)
- 공개 전 점검(T-08): 전체 기록에 실데이터·비밀정보 없음, 그림은 합성 자료. 커밋 13개의 작성자 개인 이메일 → 사용자 결정으로 GitHub noreply 주소로 기록 재작성(파일 내용·메시지·날짜 동일 확인) 후 강제 push
- 공개(public) 전환은 사용자가 Settings 에서

## 0.5.5 (2026-11-30) — 이름 PI-Scan (D-47)
- 화면·설치 프로그램·문서 표시 이름 PI-Scan, 내부 식별자(실행 파일·폴더)는 PI-SCAN 유지. 릴리스 노트 docs/RELEASE_NOTES_0.5.5.md

## v0.5.5 공식 릴리스 (2026-11-30)
- 사용자가 GitHub 에서 v0.5.5 게시, 저장소 public 전환. 릴리스 이벤트로 빌드가 시작되지 않아 수동 실행(release_tag=v0.5.5)으로 설치 파일·압축 해제형·SHA256 첨부, 내려받아 SHA-256 일치 확인

## 0.5.6 (2026-11-30) — 설정 › 파일 형식 (D-48, B-13)
- 12개 묶음 켜고 끄기, [문서만 (빠르게)], 건너뛴 수 요약·엑셀 표시, 직접 고른 파일은 검사. 시험 3개, 브라우저 화면 확인

## 작업 규칙 (사용자 지시 2026-11-30)
- **Windows 빌드(GitHub Actions)는 사용자가 하라고 할 때만 실행한다.** 코드 수정·시험·GitHub 반영(push)까지만 하고 빌드는 묻는다.

## 0.5.7 (2026-11-30) — .doc·.ppt, 압축 안 파일 검사 (D-49, D-50, B-14)
- 시험 7개 추가(전체 97개, Python 3.13·3.11 통과), 정확도 1.0 유지, 브라우저 화면 확인. **빌드는 하지 않음(사용자 지시 때)**

## 0.5.8 (2026-11-30) — 동영상 검사 (D-51, B-15)
- 부가 정보·내장 자막·화면 속 글자(간격 선택) 모두 기본 켬, PyAV 18.0.0. 시험 8개 추가(전체 105개, 3.13·3.11 통과), 정확도 1.0 유지. **빌드 안 함** — 다음 빌드에서 묶음 동영상 점검으로 PyAV 포함 여부 확인 필요
- 라이선스: 기관 내부용 초안(scratchpad/LICENSE_초안.txt), 기관명 대기
