# 공개 개인정보 탐지 엔진 조사 (2026-12-04, 사용자 지시 '선택 반영해서 나은 부분만 가져오는 게 맞다. 조사부터')

방향: 외부 엔진을 통째로 들여오지 않고, BMT 시료로 재서 **PI-Scan 보다 나은 부분만** 골라 반영한다(규칙 아이디어 또는 약한 문맥의 확인용).
반영할 때는 라이선스 고지를 붙이고, 새 구성요소가 필요하면 사용자 승인을 먼저 받는다. 반영 결과는 C단계 블라인드 세트로 검증한다.

조사 방법: 웹 검색으로 후보를 찾고, 공개 저장소를 작업 폴더에 읽기 전용으로 받아(코드는 실행하지 않음) 라이선스 파일·최근 커밋·필수 구성요소·설명서·탐지 규칙을 직접 확인. 저장소는 이 저장소에 넣지 않음.

## 1. 후보 (2026-12-04 확인)
| 후보 | 라이선스 | 최근 커밋 | 방식 | 필수 구성요소 | 한국 항목 | 판단 |
|---|---|---|---|---|---|---|
| **Marker-Inc-Korea/ko-pii** (1.27.0) | MIT | 2026-11-18 | 규칙·사전·형식 검증(코어에 모델 없음) | 없음(표준 라이브러리) | 33개 라벨 — 주민·외국인·운전면허·여권·카드·계좌·전화·이메일·주소·이름·차량·사업자·법인·건강보험·사건번호·처방전번호·필지번호 등 | **측정 1순위** — 방식·범위가 PI-Scan 과 가장 비슷, 시험 193개·외부 평가 기록 공개 (TypeScript 판 Mineru98/ko-pii 는 같은 계열) |
| **junetapa-juncheol/pii-guard-ko** (0.1.0) | MIT | 2026-10-21 | 규칙(파일 검사 포함) | 없음 | 주민·외국인·카드(카드사 번호대·시험 카드 제외)·사업자·여권·운전면허·API 키 | **측정 2순위** — 작음, 오탐 거름 아이디어(웹 주소 속 13자리, `placeholder="010-0000-0000"`, 해시·버전 속 숫자) |
| **back2zion/ko-pii-guard** (0.2.0) | Apache-2.0 | 2026-10-14 | Microsoft Presidio 위 규칙·문맥(모델 없음) | presidio-analyzer·anonymizer, tldextract, regex, phonenumbers (+ Presidio 의 spaCy 언어 모델) | 주민·운전면허·계좌·전화·사업자 등, 여권은 문맥 있을 때 | **측정 3순위** — 은행별 계좌 형식 출처 문서(account-format-sources)가 계좌 규칙 참고 자료로 가치 |
| Microsoft Presidio | MIT | 2026-11-28 | 규칙+언어 모델 틀 | spaCy 등 | 한국 인식기 5개(주민·외국인·여권·운전면허·사업자) | 한국 규칙은 정규식+검증번호+영문 문맥 낱말 수준 — PI-Scan 보다 얕음. 참고할 점: 2020.10 이전 주민번호의 지역 코드(8~9번째 자리 00~95) 확인 |
| zafrem/privyscope (0.2.0) | Apache-2.0 | 2026-12-02 | 정규식 + 선택 ONNX 개체명 인식 | numpy, PyYAML, onnxruntime, transformers, huggingface_hub (+ 한국어 팩 별도) | 한국어 팩(privyscope-ko) | 보류 — 구성요소 무거움, 이름 인식이 필요해질 때 |
| skan0779/korean-pii | Apache-2.0 | 2026-04-06 | 정규식+검증번호, 이름은 KoELECTRA 개체명 인식(Docker) | Docker·모델 | 주민·외국인·운전면허·여권·전화·이메일 등 | 보류 — 시험 없음, 모델 무거움 (이름 인식은 D-73·D-74 에서 이미 검토) |
| haven-jeon/kotag-guard | Apache-2.0 | 2026-12-01 | 정규식+검증번호 + 0.8B 모델 | 모델 0.8B | 공인·사인 구분 | 제외 — PC 검사 도구에는 너무 무거움(LLM 앞단 차단용) |
| sotthang/kpii | MIT | 2025-06-13 | 정규식 | — | 주민·전화·이메일·카드 | 제외 — 작고 1년 넘게 멈춤 |
| taoq-ai/wuming | MIT | 2026-03-20 | 정규식(Go 언어) | — | 14개 지역 75개 이상 탐지기 | 제외 — 언어가 다름(참고만) |
| 모델류: GLiNER2-PII, pii-xlmr-bilingual 등 | 모델마다 다름 | — | 개체명 인식 모델 | 모델·런타임 | 한국어 성능 미확인 | 보류 — D-73·D-74 와 같은 부담(크기·학습 자료 라이선스) |

## 2. 다음 단계 (사용자 결정 대기)
1. 측정 1~3순위를 **별도 시험 환경**(작업 폴더의 가상환경, 제품·저장소 의존성에 넣지 않음)에 설치
2. BMT 시료 5판의 글자 파일을 같은 방식(무결성 검사 도구 verify5 의 독립 글자 꺼내기)으로 글자로 바꿔 각 엔진에 넣고, 정답과 비교해 항목별 탐지율·개인정보 없는 파일의 오탐·속도를 PI-Scan 과 같은 표로
3. PI-Scan 보다 나은 항목·사례만 골라 규칙 아이디어로 반영 후보를 정리 → 사용자 승인 → 반영 → C단계 블라인드 세트로 검증

## 출처
- [Marker-Inc-Korea/ko-pii](https://github.com/Marker-Inc-Korea/ko-pii) · [Mineru98/ko-pii](https://github.com/Mineru98/ko-pii)
- [junetapa-juncheol/pii-guard-ko](https://github.com/junetapa-juncheol/pii-guard-ko)
- [back2zion/ko-pii-guard](https://github.com/back2zion/ko-pii-guard)
- [microsoft/presidio](https://github.com/microsoft/presidio) · [지원 항목](https://microsoft.github.io/presidio/supported_entities)
- [zafrem/privyscope](https://github.com/zafrem/privyscope) · [skan0779/korean-pii](https://github.com/skan0779/korean-pii) · [haven-jeon/kotag-guard](https://github.com/haven-jeon/kotag-guard)
- [sotthang/kpii](https://pypi.org/project/kpii/) · [taoq-ai/wuming 한국 탐지기](https://taoq-ai.github.io/wuming/detectors/kr)
- [GLiNER2-PII 논문](https://arxiv.org/pdf/2605.09973) · [pii-xlmr-bilingual](https://huggingface.co/noczero/pii-xlmr-bilingual)
