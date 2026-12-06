"""시작 감시 (D-168, 사용자 제보 2026-12-06 '큰 폴더를 검사한 다음 날 켜니 창이 비어 있음').

화면 부품(WebView2)이 시작에 실패하면 창은 바탕색만 칠한 채 아무것도 그리지 않고, 실패 내용은 화면 부품의 기록에만 남아
사용자도 로그도 원인을 알 수 없었다. 정해진 시간 안에 화면이 열리지 않으면
① 로그에 남기고(임시 폴더 드라이브 남은 공간 포함 — 값만, 경로·파일 이름 없음)
② Windows 에서는 알림 창으로 알리고 브라우저 화면(D-20 대체 경로)으로 열지 묻는다.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading

log = logging.getLogger("pi-scan")

TIMEOUT = 30.0              # 느린 PC 의 WebView2 첫 시작(보통 수 초)보다 넉넉하게
LOW_FREE = 2 * 1024 ** 3    # 이보다 적으면 알림에 '공간 부족' 줄을 넣음


def temp_free() -> tuple[str, int | None]:
    """임시 폴더가 있는 드라이브 이름과 남은 바이트 수(모르면 None). WebView2 는 시작할 때 임시 폴더에 자료 폴더를 만든다."""
    tmp = tempfile.gettempdir()
    drive = os.path.splitdrive(tmp)[0] or os.path.abspath(os.sep)
    try:
        return drive, shutil.disk_usage(tmp).free
    except OSError:
        return drive, None


def stuck_message(waited: float, drive: str, free: int | None) -> str:
    msg = f"PI-Scan 화면(WebView2)이 {int(waited)}초 동안 열리지 않았습니다.\n\n"
    if free is not None and free < LOW_FREE:
        msg += (f"{drive} 드라이브 남은 공간이 {free / 1024 ** 3:.1f}GB 입니다. 공간이 부족하면 화면이 열리지 않을 수 있습니다 — "
                "필요 없는 파일을 지워 공간을 확보한 뒤 다시 실행해 주세요.\n\n")
    msg += ("브라우저(Edge·Chrome 등)로 PI-Scan 화면을 열까요?\n"
            "  예: 브라우저로 열기 (이 빈 창은 닫힙니다)\n"
            "  아니요: 이 창에서 계속 기다리기\n\n"
            "다시 실행해도 같으면 PC 를 다시 시작해 보세요(WebView2 업데이트 중일 수 있음).")
    return msg


def watch(loaded: threading.Event, ask=None, fallback=None, timeout: float = TIMEOUT) -> str:
    """loaded 가 timeout 안에 켜지지 않으면 기록하고 ask(메시지)로 묻는다. 돌려주는 값(시험용):
    'ok' 제때 열림 · 'logged' 기록만(묻지 않음) · 'wait' 계속 기다리기 · 'fallback' 브라우저 화면으로."""
    if loaded.wait(timeout):
        return "ok"
    drive, free = temp_free()
    log.error("화면(WebView2)이 %d초 안에 열리지 않음 — 임시 폴더 드라이브 남은 공간 %s",
              int(timeout), "알 수 없음" if free is None else f"{free / 1024 ** 3:.1f}GB")
    if ask is None:
        return "logged"
    try:
        yes = bool(ask(stuck_message(timeout, drive, free)))
    except Exception:
        log.exception("시작 감시 알림 실패")
        return "logged"
    if loaded.is_set():                 # 묻는 사이에 열렸으면 그대로 둠
        log.info("시작 감시: 묻는 사이에 화면이 열림")
        return "ok"
    if not yes:
        log.info("시작 감시: 사용자가 계속 기다리기를 고름")
        return "wait"
    log.info("시작 감시: 브라우저 화면으로 엶")
    if fallback is not None:
        fallback()
    return "fallback"


def win_ask(title: str):
    """Windows 알림 창(예/아니요). 창 스레드가 멈춰 있어도 뜨도록 주인 창 없이 맨 위에 띄운다."""
    def ask(msg: str) -> bool:
        import ctypes
        MB_YESNO, MB_ICONWARNING, MB_TOPMOST, MB_SETFOREGROUND = 0x4, 0x30, 0x40000, 0x10000
        return ctypes.windll.user32.MessageBoxW(None, msg, title, MB_YESNO | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND) == 6
    return ask
