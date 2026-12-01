# 새 구성요소가 필요한 형식 조사 (2026-12-01, 사용자 지시 ④)

> 결정(사용자 2026-12-01): **B안** — heic 는 pi-heif, 7z·rar 는 7-Zip 25.01(7z.exe·7z.dll)을 함께 넣음. alz·egg 는 보류. 구현은 D-68.

조사 방법: Windows 64비트·Python 3.12 용 패키지를 `pip download` 로 실제 내려받아 패키지 안의 METADATA(라이선스 표기)·
함께 든 라이선스 파일·DLL 크기를 직접 확인했다(설치·실행하지 않음). 패키지 안에 없는 정보(7-Zip, alz·egg)는 웹 검색 결과이며
출처를 함께 적는다. 법률 자문이 아니며, 넣기 전에 해당 판의 라이선스 원문을 다시 대조한다.

| 형식 | 후보 | 라이선스(확인한 곳) | 설치 크기 | 판단 |
|---|---|---|---|---|
| .heic·.heif (아이폰 사진) | **pi-heif 1.4.0** (읽기 전용 판) | 패키지 BSD-3-Clause, 바이너리 전체는 **LGPLv3** (libheif·libde265 — 패키지의 LICENSES_bundled.txt) | 5.8MB | **권장** — PyAV(LGPL)와 같은 조건 |
| 〃 | pillow-heif 1.9.0 | 바이너리 전체 **GPLv2** (인코더 x265 21.6MB 때문 — LICENSES_bundled.txt) | 27.5MB | 비권장 — 읽기에는 인코더가 필요 없고 GPL |
| .7z | **py7zr 1.1.4** + pybcj·pyppmd·inflate64·multivolumefile(LGPL-2.1+), brotli(MIT), backports-zstd(PSF), texttable(MIT), psutil(BSD) | **LGPL-2.1-or-later** (METADATA) | 약 2.6MB (pycryptodomex 는 이미 들어 있음) | **권장** — 순수 Python, 외부 프로그램 없음 |
| .rar | rarfile 4.5 | ISC (METADATA) — 단, 압축을 푸는 것은 **외부 프로그램**(unrar·unar·7-Zip·bsdtar)이 필요 (METADATA 설명) | 0.1MB + 외부 프로그램 | 외부 프로그램을 함께 넣어야 함 |
| 〃 | 7-Zip(7z.exe·7z.dll)을 함께 넣기 | GNU LGPL + 일부 BSD + RAR 해제 코드에 **'unRAR 제한'**(RAR 압축 알고리즘 재구현에 쓰지 말 것, 문서에 표시) — 웹 검색(라이선스 사본) | 미측정 | 가능. 넣으면 7z 도 7-Zip 하나로 처리 가능(py7zr 불필요) |
| .alz·.egg (알집) | PyPI 에 패키지 없음(unegg·unalz·pyalz·alzip 이름으로 내려받기 실패 확인) | GitHub 구현: unegg(Python, MIT, 개인 프로젝트)·unalz(Rust, MIT)·EggDotNet(C#, MIT)·alzgg(C, 라이선스 없음). 이스트소프트 UnEGG 모듈은 독점. 형식 명세 문서는 CC0 — 웹 검색 | — | 보류 권장 — 쓸 만한 Python 구성요소 없음. 하려면 CC0 명세로 직접 구현(alz 는 비교적 단순, egg 는 방식이 많음)하고 알집으로 만든 시험 파일이 필요 |

출처(웹 검색): 7-Zip 라이선스 사본 https://www-1.nuget.org/packages/7z.Libs/21.2.0/License ,
https://sources.debian.org/copyright/license/7zip-rar/25.00%2Bds-1 · alz·egg: https://github.com/alkegi/docs/blob/master/README.md ,
https://github.com/jinyeong-park/unegg-egg-file-extractor , https://lib.rs/crates/unalz , https://github.com/akolman/EggDotNet ,
https://github.com/seb3773/alzgg , https://en.wikipedia.org/wiki/ALZip
