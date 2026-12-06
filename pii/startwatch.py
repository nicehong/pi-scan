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
import sys
import threading
import time

log = logging.getLogger("pi-scan")
_T0 = time.monotonic()


def mark(step: str):
    """시작 단계 기록 — 빈 창일 때 어느 단계까지 갔는지 로그로 알 수 있게 (D-170)."""
    log.info("시작 단계: %s (%.1f초)", step, time.monotonic() - _T0)


def webview2_version() -> str:
    """설치된 WebView2 런타임 판(레지스트리). Windows 가 아니거나 못 찾으면 '없음/알 수 없음'."""
    if os.name != "nt":
        return "해당 없음"
    try:
        import winreg
    except ImportError:
        return "알 수 없음"
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + key), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key),
                      (winreg.HKEY_CURRENT_USER, "Software\\" + key)):
        try:
            with winreg.OpenKey(hive, sub) as k:
                v = str(winreg.QueryValueEx(k, "pv")[0])
                if v and v != "0.0.0.0":
                    return v
        except OSError:
            continue
    return "없음(레지스트리에 없음)"


def install_excepthooks():
    """처리되지 않은 오류(주 스레드·다른 스레드)를 로그에 남긴다 — 창 없는 프로그램이라 그냥 사라지던 것 (D-170)."""
    prev = sys.excepthook

    def hook(t, v, tb):
        log.error("처리되지 않은 오류", exc_info=(t, v, tb))
        if prev:
            prev(t, v, tb)

    def thook(a):
        if a.exc_type is not SystemExit:
            log.error("처리되지 않은 오류 (스레드 %s)", getattr(a.thread, "name", "?"),
                      exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    sys.excepthook = hook
    threading.excepthook = thook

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


FAIL_TEXT = "WebView2 initialization failed"


class FailSignal(logging.Handler):
    """화면 부품(pywebview)이 'WebView2 시작 실패'를 기록하면 event 를 켠다 — 30초를 기다리지 않고 바로 대처 (D-171)."""

    def __init__(self, event: threading.Event):
        super().__init__(logging.ERROR)
        self.event = event

    def emit(self, record):
        try:
            if FAIL_TEXT in record.getMessage():
                self.event.set()
        except Exception:
            pass


def failed_message() -> str:
    return ("PI-Scan 화면(WebView2)을 시작하지 못했습니다(WebView2 오류 — 자세한 내용은 로그).\n\n"
            "브라우저(Edge·Chrome 등)로 PI-Scan 화면을 열까요?\n"
            "  예: 브라우저로 열기 (이 빈 창은 닫힙니다)\n"
            "  아니요: 닫지 않고 그대로 두기\n\n"
            "이 PC 는 다음부터 처음부터 브라우저 화면으로 엽니다(WebView2 가 업데이트되면 창 화면을 다시 시도). "
            "브라우저 탭을 닫고 5분이 지나면 PI-Scan 도 저절로 끝납니다.\n\n"
            "AdGuard 같은 웹 필터 프로그램이 브라우저 화면을 막으면 잠시 보호를 끄거나 127.0.0.1 을 예외로 넣어 주세요.")


def watch(loaded: threading.Event, ask=None, fallback=None, timeout: float = TIMEOUT,
          failed: threading.Event = None, on_fail=None) -> str:
    """loaded 가 timeout 안에 켜지지 않으면 기록하고 ask(메시지)로 묻는다. 돌려주는 값(시험용):
    'ok' 제때 열림 · 'logged' 기록만(묻지 않음) · 'wait' 계속 기다리기 · 'fallback' 브라우저 화면으로 ·
    'retry' 시작 실패 신호를 받아 on_fail()이 다른 설정으로 다시 띄움(D-171)."""
    end = time.monotonic() + timeout
    while not loaded.is_set() and not (failed is not None and failed.is_set()):
        left = end - time.monotonic()
        if left <= 0:
            break
        loaded.wait(min(0.2, left))
    if loaded.is_set():
        return "ok"
    if failed is not None and failed.is_set():
        log.error("화면(WebView2) 시작 실패 신호를 받음")
        try:
            if on_fail is not None and on_fail():
                return "retry"
        except Exception:
            log.exception("다른 설정으로 다시 띄우기 실패")
        msg = failed_message()
    else:
        drive, free = temp_free()
        log.error("화면(WebView2)이 %d초 안에 열리지 않음 — 임시 폴더 드라이브 남은 공간 %s",
                  int(timeout), "알 수 없음" if free is None else f"{free / 1024 ** 3:.1f}GB")
        msg = stuck_message(timeout, drive, free)
    if ask is None:
        return "logged"
    try:
        yes = bool(ask(msg))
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
