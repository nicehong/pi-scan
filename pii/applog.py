"""로그: %APPDATA%\\PI-SCAN\\logs — 파일 경로, 처리 시간, 오류 유형만 남긴다 (설계서 8장)."""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

from .settings import data_dir


def setup_logging() -> str:
    d = os.path.join(data_dir(), "logs")
    try:
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "pi-scan.log")
        h = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    except OSError:
        return ""
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    lg = logging.getLogger("pi-scan")
    lg.setLevel(logging.INFO)
    if not any(isinstance(x, RotatingFileHandler) for x in lg.handlers):
        lg.addHandler(h)
    lg.propagate = False
    return path
