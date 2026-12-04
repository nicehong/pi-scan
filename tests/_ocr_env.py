"""시험용: 설치된 Tesseract 가 지원 최소 버전(5.0, D-138) 아래인 환경(Rocky 9 의 4.1 등) 처리.

버전이 낮으면 제품은 D-138 대로 결과에 '일부만 검사(ocr_old)'를 붙이고 다음 검사 때 다시 읽는다.
버전 판정이 주제가 아닌 시험(묶음 재검사·이어 검사 등)은 --version 응답만 5.x 로 바꾼 감싸기 실행 파일로 돌려
그 시험의 본래 주제를 검증한다. 실제 글자 인식은 설치된 엔진 그대로다.
"""
from __future__ import annotations

import os
import shutil
import stat
import tempfile

REAL = shutil.which("tesseract") or ""


def _real_version():
    if os.name == "nt" or not REAL:
        return None
    from pii.extractors.binary import engine_info
    return engine_info(REAL)[0]


VERSION = _real_version()
ENGINE_OLD = VERSION is not None and VERSION < (5, 0)
_WRAP = None


def engine_settings() -> dict:
    """낮은 엔진이면 {'tesseract_path': 감싸기}, 아니면 {}."""
    global _WRAP
    if not ENGINE_OLD:
        return {}
    if _WRAP is None:
        d = tempfile.mkdtemp(prefix="tess-wrap-")
        p = os.path.join(d, "tesseract")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n"
                     'if [ "$1" = "--version" ]; then echo "tesseract 5.0.0 (시험용 감싸기 — 실제 %d.%d)"; exit 0; fi\n'
                     'exec "%s" "$@"\n' % (VERSION[0], VERSION[1], REAL))
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
        _WRAP = p
    return {"tesseract_path": _WRAP}
