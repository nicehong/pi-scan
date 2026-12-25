"""압축·메일 첨부에서 꺼낸 파일을 잠깐 두는 임시 폴더 (%TEMP%\\piscan_*) — 만들기와 남은 것 지우기 (D-103).

꺼낸 파일에는 개인정보 원본이 들어 있을 수 있다. 평소에는 검사가 끝나면 덮어써 지우지만, 프로그램이 강제로 꺼지면
(작업 관리자·전원·오류) 남을 수 있다 → 프로그램을 켤 때 주인 프로세스가 이미 끝난 폴더를 덮어써 지운다.
폴더마다 주인 프로세스 번호(.owner)를 적어, 같이 실행 중인 다른 PI-Scan(또는 그 작업자)이 쓰는 폴더는 건드리지 않는다.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
import logging

log = logging.getLogger("pi-scan")

PREFIX = "piscan_"
OWNER = ".owner"
_NAME_OWNER = re.compile(re.escape(PREFIX) + r"p(\d+)-", re.I)    # 이름에 적은 주인 번호 (D-199)
OLD_GRACE = 3600          # 주인 표시가 없는 예전 판 폴더는 1시간 넘게 지난 것만 (그 판이 아직 쓰는 중일 수 있어서)


def make_dir() -> str:
    # 이름에도 주인 번호를 넣음 — 만든 직후 [중지]로 끝나 .owner 를 못 적어도 정리할 수 있게 (D-199)
    d = tempfile.mkdtemp(prefix=f"{PREFIX}p{os.getpid()}-")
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
            n = int(fh.read().strip() or 0)
            if n:
                return n
    except (OSError, ValueError):
        pass
    m = _NAME_OWNER.match(os.path.basename(d))
    return int(m.group(1)) if m else None


def is_own(d: str) -> bool:
    """PI-Scan 이 만든 임시 폴더인가 (검사 대상에서 뺌, D-198)"""
    n = os.path.basename(d)
    return n.lower().startswith(PREFIX) and (_NAME_OWNER.match(n) is not None or os.path.isfile(os.path.join(d, OWNER)))


def wipe_dir(d: str) -> dict:
    """폴더 안 파일을 덮어써 지우고 폴더를 지운다. 결과 수를 돌려준다 (D-123 ③):
    {"ok": 덮어쓴 뒤 지움, "unwiped": 지웠지만 덮어쓰지 못함, "left": 지우지 못하고 남음}. 남으면 폴더도 남겨 다음 실행 때 다시 정리."""
    from .extractors.archive import _shred
    from .links import walk_inside
    res = {"ok": 0, "unwiped": 0, "left": 0}
    for dirpath, _, files in walk_inside(d):      # 압축 안의 연결 폴더가 풀려 있어도 이어진 바깥 파일은 건드리지 않음 (D-247)
        for f in files:
            if dirpath == d and f == OWNER:
                continue                          # 주인 표시는 덮어쓰지 않고 맨 끝에 폴더와 함께 지움 — 정리가 덜 되면 다음 실행이 주인을 알아야 함
            r = _shred(os.path.join(dirpath, f))
            res["ok" if r == "ok" else "unwiped" if r == "deleted_unwiped" else "left"] += 1
    if not res["left"]:
        shutil.rmtree(d, ignore_errors=True)
    if res["unwiped"] or res["left"]:
        log.warning("임시 폴더 정리: 덮어쓴 뒤 지움 %d · 덮어쓰지 못하고 지움 %d · 남음 %d", res["ok"], res["unwiped"], res["left"])
    return res


def cleanup_owned(pids, since: float = 0.0) -> dict:
    """이번 검사에서 끝낸 작업자(pids)가 만든 임시 폴더만 정리한다 (D-123 ④). 주인이 아직 살아 있으면 건드리지 않음 —
    다른 PI-Scan(또는 그 작업자)이 쓰는 폴더는 주인 번호가 달라 대상이 아님. 남으면 다음 실행의 cleanup_orphans가 다시 정리."""
    pids = {int(p) for p in pids if p}
    total = {"dirs": 0, "ok": 0, "unwiped": 0, "left": 0}
    base = tempfile.gettempdir()
    try:
        names = [n for n in os.listdir(base) if n.startswith(PREFIX)]
    except OSError:
        return total
    for n in names:
        d = os.path.join(base, n)
        owner = _owner(d)
        if owner is None or owner not in pids:
            continue
        for _ in range(20):                       # 끝낸 작업자가 완전히 사라질 때까지 잠깐 기다림
            if not pid_alive(owner):
                break
            time.sleep(0.1)
        else:
            continue
        r = wipe_dir(d)
        total["dirs"] += 1
        for k in ("ok", "unwiped", "left"):
            total[k] += r[k]
    return total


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
