"""PI-Scan: PC 개인정보 탐지 프로그램."""
APP_NAME = "PI-Scan"          # 화면·문서에 쓰는 이름 (D-47)
APP_ID = "PI-SCAN"            # 실행 파일·설정 폴더 등 내부 식별자 — 바꾸면 기존 설정·예외·조치 이력을 못 찾음
APP_TITLE = "PI-Scan 개인정보 탐지"
VERSION = "0.5.50"

from . import quiet as _quiet  # noqa: E402,F401 — 주 프로그램·검사 작업자 모두 처음에 한 번 (D-205)
