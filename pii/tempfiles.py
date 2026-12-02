"""압축·메일 첨부에서 꺼낸 파일을 잠깐 두는 임시 폴더 (%TEMP%\\piscan_*) — 만들기와 남은 것 지우기 (D-103).

꺼낸 파일에는 개인정보 원본이 들어 있을 수 있다. 평소에는 검사가 끝나면 덮어써 지우지만, 프로그램이 강제로 꺼지면
(작업 관리자·전원·오류) 남을 수 있다 → 프로그램을 켤 때 주인 프로세스가 이미 끝난 폴더를 덮어써 지운다.
폴더마다 주인 프로세스 번호(.owner)를 적어, 같이 실행 중인 다른 PI-Scan(또는 그 작업자)이 쓰는 폴더는 건드리지 않는다.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time

PREFIX = "piscan_"
OWNER = ".owner"
OLD_GRACE = 3600          # 주인 표시가 없는 예전 판 폴더는 1시간 넘게 지난 것만 (그 판이 아직 쓰는 중일 수 있어서)


def make_dir() -> str:
    d = tempfile.mkdtemp(prefix=PREFIX)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    try:
        with open(os.path.join(d, OWNER), "w", encoding="ascii") as fh:
            fh.write(str(os.getpid()))
    except OSError:
        pass
    return d


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False                                # 없음 (접근 거부도 여기로 오지만 같은 사용자 프로세스라 드묾)
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return True
            return code.value == 259                    # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _owner(d: str):
    try:
        with open(os.path.join(d, OWNER), encoding="ascii") as fh:
            return int(fh.read().strip() or 0)
    except (OSError, ValueError):
        return None


def wipe_dir(d: str):
    from .extractors.archive import _shred
    for dirpath, _, files in os.walk(d):
        for f in files:
            _shred(os.path.join(dirpath, f))
    shutil.rmtree(d, ignore_errors=True)


def cleanup_orphans(now: float | None = None) -> int:
    """주인이 끝난 임시 폴더를 덮어써 지운다. 지운 폴더 수(로그에는 수만 남김)."""
    now = now or time.time()
    base = tempfile.gettempdir()
    try:
        names = [n for n in os.listdir(base) if n.startswith(PREFIX)]
    except OSError:
        return 0
    n_done = 0
    for n in names:
        d = os.path.join(base, n)
        try:
            if not os.path.isdir(d):
                continue
            owner = _owner(d)
            if owner is not None:
                if owner == os.getpid() or pid_alive(owner):
                    continue
            elif now - os.path.getmtime(d) < OLD_GRACE:
                continue
        except OSError:
            continue
        wipe_dir(d)
        if not os.path.exists(d):
            n_done += 1
    return n_done
