"""검사 중 PC 절전 막기 (D-107, 사용자 결정 2026-12-02 ⑧).

Windows SetThreadExecutionState(ES_SYSTEM_REQUIRED) 를 30초마다 불러 '자동' 절전 대기 시간만 늦춘다
(ES_CONTINUOUS 를 쓰지 않으므로 따로 풀 필요가 없고, 프로그램이 꺼지면 바로 원래대로). 화면 꺼짐은 막지 않는다.
사용자가 직접 고른 절전·노트북 덮개 닫기는 막지 않는다. 새 구성요소 없음(ctypes). Windows 가 아니면 아무것도 안 함.
"""
from __future__ import annotations

import os

ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake_tick() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_SYSTEM_REQUIRED))
    except Exception:
        return False
