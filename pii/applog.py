"""로그: %APPDATA%\\PI-SCAN\\logs — 파일 경로, 처리 시간, 오류 유형만 남긴다 (설계서 8장)."""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

from .settings import data_dir


def setup_logging() -> str:
    d = os.path.join(data_dir(), "logs")
    try:
        from .settings import secure_data_dir
        secure_data_dir()                          # 데이터 폴더 700·파일 600 (이미 있던 것도) — D-123 ⑤
        os.makedirs(d, mode=0o700, exist_ok=True)
        path = os.path.join(d, "pi-scan.log")
        h = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError:
        return ""
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    lg = logging.getLogger("pi-scan")
    lg.setLevel(logging.INFO)
    if not any(isinstance(x, RotatingFileHandler) for x in lg.handlers):
        lg.addHandler(h)
    lg.propagate = False
    # 화면 부품(pywebview)의 경고·오류도 같은 파일에 — WebView2 시작 실패가 여기에만 남아 원인을 알 수 없었음 (D-168)
    pw = logging.getLogger("pywebview")
    if not any(x is h or isinstance(x, RotatingFileHandler) for x in pw.handlers):
        hw = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        hw.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [화면 부품] %(message)s"))
        hw.setLevel(logging.WARNING)
        pw.addHandler(hw)
    return path
