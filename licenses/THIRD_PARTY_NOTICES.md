PI-Scan 오픈소스 고지

이 프로그램에는 다음 오픈소스 구성요소가 들어 있습니다. 각 라이선스 전문은 이 폴더(licenses)에 있습니다.

[글자 인식]
- Tesseract OCR 5.x — Apache License 2.0 (Apache-2.0.txt)
  Copyright (c) Google Inc. 및 Tesseract 기여자. https://github.com/tesseract-ocr/tesseract
- Tesseract 학습 데이터(tessdata: kor, eng, osd) — Apache License 2.0 (Apache-2.0.txt)
  https://github.com/tesseract-ocr/tessdata_best / tessdata_fast

[Python 라이브러리]
- pywebview — BSD 3-Clause License
- openpyxl — MIT License
- xlrd — BSD License
- pypdfium2 — Apache-2.0 또는 BSD-3-Clause (PDFium: BSD-3-Clause·Apache-2.0)
- olefile — BSD 2-Clause License
- pytesseract — Apache License 2.0
- Pillow — MIT-CMU (HPND) License
- charset-normalizer — MIT License
- pyzipper — MIT License (Python 표준 라이브러리 zipfile에서 파생, PSF License)
- pycryptodomex — BSD 2-Clause / Public Domain
- Python 표준 라이브러리 — Python Software Foundation License

[실행 환경]
- Microsoft Edge WebView2 Runtime — Microsoft 소프트웨어 사용 조건 (Windows 구성요소, 별도 배포)

빌드 시 build.bat이 각 패키지의 라이선스 파일을 licenses/packages 폴더로 복사합니다.

## PyAV 18.0.0 · FFmpeg (동영상 검사, D-51)
- PyAV: BSD 3-Clause License — https://github.com/PyAV-Org/PyAV
- PyAV 배포 묶음(wheel)에 들어 있는 FFmpeg 라이브러리: LGPL 2.1 이상 — https://ffmpeg.org/legal.html
  PI-Scan은 FFmpeg를 고치지 않고 동적 라이브러리로 그대로 사용합니다. 각 라이선스 원문은 설치 폴더의
  licenses/packages 아래(빌드 때 자동 수집)에 있습니다.

## pi-heif 1.4.0 (아이폰 사진 HEIC 읽기, D-68)
- pi-heif: BSD 3-Clause License — https://github.com/bigcat88/pillow_heif
- 함께 든 libheif·libde265: LGPL v3 (읽기 전용 판 — 인코더 x265는 들어 있지 않음). PI-Scan은 이 라이브러리를
  고치지 않고 동적 라이브러리로 그대로 사용합니다. 원문은 licenses/packages의 pi-heif 라이선스 파일(LICENSES_bundled 포함).

## 7-Zip 26.06 (7z·rar 압축 안 파일 검사, D-68 — 2026-12-10 보안성 검토로 25.01 에서 올림, D-174)
- 7z.exe·7z.dll (third_party/7zip): GNU LGPL, 일부 코드 BSD, RAR 해제 코드는 'unRAR 라이선스 제한' 적용
  Copyright (C) Igor Pavlov. https://www.7-zip.org/ — 원문: third_party/7zip/License.txt
- unRAR 제한: RAR 해제 코드는 RAR 압축 알고리즘을 다시 만드는 데 쓸 수 없습니다. PI-Scan은 RAR 파일을 읽기만 하며
  RAR 압축(만들기) 기능이 없습니다. 7-Zip은 고치지 않고 공식 배포본(MSI)에서 그대로 꺼내 씁니다.
