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
- pyzipper — MIT License (Python 표준 라이브러리 zipfile 에서 파생, PSF License)
- pycryptodomex — BSD 2-Clause / Public Domain
- Python 표준 라이브러리 — Python Software Foundation License

[실행 환경]
- Microsoft Edge WebView2 Runtime — Microsoft 소프트웨어 사용 조건 (Windows 구성요소, 별도 배포)

빌드 시 build.bat 이 각 패키지의 라이선스 파일을 licenses/packages 폴더로 복사합니다.

## PyAV 18.0.0 · FFmpeg (동영상 검사, D-51)
- PyAV: BSD 3-Clause License — https://github.com/PyAV-Org/PyAV
- PyAV 배포 묶음(wheel)에 들어 있는 FFmpeg 라이브러리: LGPL 2.1 이상 — https://ffmpeg.org/legal.html
  PI-Scan 은 FFmpeg 를 고치지 않고 동적 라이브러리로 그대로 사용합니다. 각 라이선스 원문은 설치 폴더의
  licenses/packages 아래(빌드 때 자동 수집)에 있습니다.
