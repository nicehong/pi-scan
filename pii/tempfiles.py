"""압축·메일 첨부에서 꺼낸 파일을 잠깐 두는 임시 폴더 (%TEMP%\\piscan_*) — 만들기와 남은 것 지우기 (D-103).

꺼낸 파일에는 개인정보 원본이 들어 있을 수 있다. 평소에는 검사가 끝나면 덮어써 지우지만, 프로그램이 강제로 꺼지면
(작업 관리자·전원·오류) 남을 수 있다 → 프로그램을 켤 때 주인 프로세스가 이미 끝난 폴더를 덮어써 지운다.
폴더마다 주인 프로세스의 번호와 시작한 때(.owner)를 적어, 같이 실행 중인 다른 PI-Scan(또는 그 작업자)이 쓰는 폴더는 건드리지 않는다.
번호는 프로세스가 끝나면 다른 프로그램에 다시 쓰이므로 시작한 때까지 같아야 그 프로세스로 본다 (D-254).
"""
from __future__ import annotations

import functools
import os
import re
import shutil
import stat
import tempfile
import time
import logging

log = logging.getLogger("pi-scan")

PREFIX = "piscan_"
OWNER = ".owner"
CHILD = ".child"          # 이 폴더에 파일을 풀고 있는 7-Zip (D-254)
_NAME_OWNER = re.compile(re.escape(PREFIX) + r"p(\d+)-", re.I)    # 이름에 적은 주인 번호 (D-199)
_SEVEN = re.compile(r"7z(?:[a-z]|zs)?(?:\.exe)?", re.I)            # 7-Zip 실행 파일의 이름
OLD_GRACE = 3600          # 주인 표시가 없는 예전 판 폴더는 1시간 넘게 지난 것만 (그 판이 아직 쓰는 중일 수 있어서)
_left: set = set()        # 이 프로세스가 지우지 못하고 남긴 폴더 — 검사가 끝날 때 다시 지워 봄 (D-254)


def make_dir() -> str:
    # 이름에도 주인 번호를 넣음 — 만든 직후 [중지]로 끝나 .owner 를 못 적어도 정리할 수 있게 (D-199)
    d = tempfile.mkdtemp(prefix=f"{PREFIX}p{os.getpid()}-")
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    _mark(d, OWNER, _mine(os.getpid()))
    return d


def _mark(d: str, name: str, text: str) -> None:
    try:
        with open(os.path.join(d, name), "w", encoding="ascii") as fh:
            fh.write(text)
    except OSError:
        pass


def _marked(d: str, name: str) -> tuple:
    """표시 파일에 적은 (프로세스 번호, 시작한 때). 없거나 읽지 못하면 (0, '')"""
    try:
        with open(os.path.join(d, name), encoding="ascii") as fh:
            pid, *since = fh.read().split()
            return int(pid), "".join(since)
    except (OSError, ValueError):
        return 0, ""


def _stamp(pid: int) -> str:
    return f"{pid} {started(pid)}".strip()


@functools.lru_cache(maxsize=1)
def _mine(pid: int) -> str:
    return _stamp(pid)


def me() -> str:
    """지금 이 프로세스를 가리키는 글자 (번호와 시작한 때) — 하던 일을 적어 둘 때 함께 적는다"""
    return _mine(os.getpid())


def alive(mark: str) -> bool:
    """me() 로 적어 둔 프로세스가 아직 살아 있는가"""
    pid, *since = mark.split()
    return running(int(pid), "".join(since))


def _proc_stat(pid: int) -> list:
    """리눅스 /proc 에 적힌 프로세스 상태: [상태 글자, …, 시작한 때(20번째)]. 없으면 []"""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            return fh.read().rpartition(b")")[2].decode("ascii").split()
    except (OSError, ValueError):
        return []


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
    return _proc_stat(pid)[:1] not in (["Z"], ["X"])    # 끝났지만 부모가 거두지 않아 번호만 남은 것은 끝난 것


def started(pid: int) -> str:
    """프로세스가 시작한 때 (운영체제가 적어 둔 값 그대로). 알 수 없으면 ''"""
    if os.name != "nt":
        return "".join(_proc_stat(pid)[19:20])
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        t = [ctypes.c_ulonglong() for _ in range(4)]    # 시작·끝·커널·사용자 시간
        return str(t[0].value) if k.GetProcessTimes(h, *map(ctypes.byref, t)) else ""
    finally:
        k.CloseHandle(h)


def running(pid: int, since: str = "") -> bool:
    """그 프로세스가 아직 살아 있는가. 시작한 때가 적혀 있으면 번호만 같은 다른 프로그램은 아닌 것으로 본다."""
    return pid_alive(pid) and (not since or started(pid) in ("", since))


def _program(pid: int) -> str:
    """그 프로세스가 돌리는 프로그램의 파일 이름. 알 수 없으면 ''"""
    if os.name != "nt":
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        name, n = ctypes.create_unicode_buffer(32768), ctypes.c_ulong(32768)
        return os.path.basename(name.value) if k.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(h)


def set_child(d: str, pid: int) -> None:
    """d 에 파일을 풀기 시작한 7-Zip 을 적어 둔다"""
    _mark(d, CHILD, _stamp(pid))


def stop_child(d: str) -> bool:
    """d 에 파일을 풀던 7-Zip 이 아직 돌고 있으면 끝낸다. 작업자를 끝내도 7-Zip 은 따로 남아, 정리한 폴더에 원본을 계속 풀었다 (D-254).
    시작한 때까지 같고 실제로 7-Zip 인 것만 끝낸다 — 번호만 같거나 표시만 있는 다른 프로그램을 건드리지 않게 (D-262)."""
    pid, since = _marked(d, CHILD)
    if not since or started(pid) != since or not pid_alive(pid) or not _SEVEN.fullmatch(_program(pid)):
        return False
    try:
        if os.name == "nt":
            os.kill(pid, 9)                             # TerminateProcess
        else:
            os.killpg(pid, 9)                           # 7z 가 셸 스크립트인 리눅스도 있어 묶음째 (sevenzip._launch)
    except OSError:
        return False
    for _ in range(50):
        if not running(pid, since):
            break
        time.sleep(0.1)
    return True


def _owner(d: str) -> tuple:
    """폴더 주인의 (번호, 시작한 때). 알 수 없으면 (0, '')"""
    pid, since = _marked(d, OWNER)
    if pid:
        return pid, since
    m = _NAME_OWNER.match(os.path.basename(d))
    return (int(m.group(1)) if m else 0), ""


def _ours(d: str) -> bool:
    """이 사용자가 만든 진짜 폴더인가. 이름만 같은 링크나 연결 폴더를 정리하면 이어진 바깥 폴더의 파일을 덮어써 지운다 (D-262)"""
    from .links import folder_info
    try:
        st = os.lstat(d)
    except OSError:
        return False
    if not stat.S_ISDIR(st.st_mode) or folder_info(d)[1]:
        return False
    return os.name == "nt" or st.st_uid == os.getuid() or st.st_uid == _uid_at(os.path.dirname(d))


@functools.lru_cache(maxsize=4)
def _uid_at(folder: str) -> int:
    """이 폴더에 파일을 만들면 적히는 사용자 번호 — 파일 서버에 따라 실제 번호와 다르게 적힌다. 알 수 없으면 -1"""
    try:
        with tempfile.TemporaryFile(dir=folder) as fh:
            return os.fstat(fh.fileno()).st_uid
    except OSError:
        return -1


def is_own(d: str) -> bool:
    """PI-Scan 이 만든 임시 폴더인가 (검사 대상에서 뺌, D-198)"""
    n = os.path.basename(d)
    return n.lower().startswith(PREFIX) and (_NAME_OWNER.match(n) is not None or os.path.isfile(os.path.join(d, OWNER)))


def _open_up(d: str) -> None:
    """읽기 전용 폴더도 안의 파일과 함께 지울 수 있게 — 압축에 든 폴더의 속성이 그대로 풀린다 (D-254)"""
    if not os.path.islink(d):
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass


def _wipe(d: str, res: dict) -> None:
    from .extractors.archive import _shred
    from .extractors.base import to_extended
    from .links import walk_inside
    top = to_extended(d)                          # 아주 긴 경로로 풀린 파일도 지우게 (Windows)
    _open_up(top)
    for dirpath, dirs, files in walk_inside(top):      # 압축 안의 연결 폴더가 풀려 있어도 이어진 바깥 파일은 건드리지 않음 (D-247)
        for n in dirs:
            _open_up(os.path.join(dirpath, n))
        for f in files:
            if dirpath == top and f == OWNER:
                continue                          # 주인 표시는 덮어쓰지 않고 맨 끝에 폴더와 함께 지움 — 정리가 덜 되면 다음 실행이 주인을 알아야 함
            r = _shred(os.path.join(dirpath, f))
            res["ok" if r == "ok" else "unwiped" if r == "deleted_unwiped" else "left"] += 1
    if not res["left"]:
        shutil.rmtree(top, ignore_errors=True)


def wipe_dir(d: str, wait: float = 0.0) -> dict:
    """폴더 안 파일을 덮어써 지우고 폴더를 지운다. 결과 수를 돌려준다 (D-123 ③):
    {"ok": 덮어쓴 뒤 지움, "unwiped": 지웠지만 덮어쓰지 못함, "left": 지우지 못하고 남음}. 남으면 폴더도 남겨 다음 실행 때 다시 정리.
    wait: 남은 것이 있으면 이만큼(초) 더 해 본다 — 방금 끝낸 프로그램이 파일을 놓을 때까지 (D-254)."""
    res = {"ok": 0, "unwiped": 0, "left": 0}
    if not _ours(d):
        _left.discard(d)
        return res
    if stop_child(d):
        wait = max(wait, 5.0)
    end = time.monotonic() + wait
    while True:
        res["left"] = 0
        _wipe(d, res)
        if not os.path.lexists(d) or time.monotonic() >= end:
            break
        time.sleep(0.2)
    if os.path.lexists(d) and _owner(d)[0] == os.getpid():
        _left.add(d)
    else:
        _left.discard(d)
    if res["unwiped"] or res["left"]:
        log.warning("임시 폴더 정리: 덮어쓴 뒤 지움 %d · 덮어쓰지 못하고 지움 %d · 남음 %d", res["ok"], res["unwiped"], res["left"])
    return res


def retry_left() -> None:
    """이 프로세스가 지우지 못하고 남긴 임시 폴더를 다시 지워 본다 (검사가 끝날 때, D-254)"""
    for d in list(_left):
        wipe_dir(d)


def cleanup_owned(pids, since: float = 0.0) -> dict:
    """이번 검사의 작업자(pids)가 남긴 임시 폴더만 정리한다 (D-123 ④). 주인이 아직 살아 있으면 건드리지 않음 —
    다른 PI-Scan(또는 그 작업자)이 쓰는 폴더는 주인 번호가 달라 대상이 아님. 남으면 다음 실행의 cleanup_orphans가 다시 정리."""
    pids = {int(p) for p in pids if p}
    total = {"dirs": 0, "ok": 0, "unwiped": 0, "left": 0}
    base = tempfile.gettempdir()
    try:
        names = [n for n in os.listdir(base) if n.startswith(PREFIX)]
    except OSError:
        return total
    end = time.monotonic() + 6                    # 남은 것을 다시 지워 보는 데 쓰는 시간 (모두 합쳐)
    for n in names:
        d = os.path.join(base, n)
        pid, at = _owner(d) if _ours(d) else (0, "")
        if pid not in pids:
            continue
        for _ in range(20):                       # 끝낸 작업자가 완전히 사라질 때까지 잠깐 기다림
            if not running(pid, at):
                break
            time.sleep(0.1)
        else:
            continue
        r = wipe_dir(d, wait=min(3.0, max(0.0, end - time.monotonic())))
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
            if not _ours(d):
                continue
            pid, at = _owner(d)
            if pid:
                if running(pid, at):
                    continue
            elif now - os.path.getmtime(d) < OLD_GRACE:
                continue
        except OSError:
            continue
        wipe_dir(d)
        if not os.path.exists(d):
            n_done += 1
    return n_done
