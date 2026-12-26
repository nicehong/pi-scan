"""7z·rar 압축 안의 파일 검사 (D-68) — 함께 넣은 7-Zip(7z.exe·7z.dll, LGPL + RAR 해제 코드의 unRAR 제한)을 부른다.

zip(D-50)과 같은 규칙: 안의 파일 형식은 설정 › 파일 형식을 따르고, 크기 상한·압축 폭탄·파일 수·풀린 크기 합계를
목록에서 먼저 검사한 뒤 고른 파일만 임시 폴더(권한 700)에 한 번에 풀고, 하나씩 읽은 직후 덮어써 지운다.
암호가 걸린 압축은 암호를 묻지 않고(-p-) '암호가 걸린 압축 파일'로 남긴다. 위치는 '안의 경로 › 위치'.
7-Zip 은 따로 도는 프로그램이라 우리가 끝나도 남는다 — 중지·강제 종료 때 함께 끝내고, 푼 파일의 이름과 오류 글도 7-Zip 의 규칙대로 읽는다 (D-254).
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from collections import Counter

from .base import NO_SPACE, CannotScan, EncryptedArchive, fail_text, from_extended, long_path, resume_marker, unread_mark, unread_prefix

TIMEOUT_LIST, TIMEOUT_EXTRACT = 300, 3600


def find_7z() -> str:
    """함께 넣은 7-Zip → 시스템의 7z(리눅스 7zip·p7zip). 7za는 rar를 못 열어 쓰지 않는다."""
    from ..settings import app_dir
    exe = "7z.exe" if os.name == "nt" else "7z"
    p = os.path.join(app_dir(), "third_party", "7zip", exe)
    if os.path.isfile(p):
        return p
    found = shutil.which("7z") or shutil.which("7zz")
    if found:
        return found
    raise CannotScan("7-Zip 구성요소가 없어 7z·rar 압축을 열 수 없음")


DISK_CAP = 2 * 1024 ** 3        # 추출 중 임시 폴더 사용 상한 (고정 2GB — 남은 공간의 절반보다 크면 남은 공간 기준, D-139)
WATCH_SEC = 0.5                 # 추출 중 임시 폴더 크기를 재는 간격 (시험에서만 줄임)
TORN = "파일이 손상되어 읽을 수 있는 부분만 검사함"
BROKEN = "파일이 손상되어 읽지 못함"
TAIL = "압축 파일 뒷부분이 손상되었거나 잘려 읽지 못함"


class Stopped(Exception):
    """[중지]를 눌러 7-Zip 을 끝냄 (D-254)"""


def disk_cap(folder: str, settings: dict) -> int:
    """추출 사용 상한: 고정 2GB와 남은 공간의 절반 중 작은 값 (D-139). 시험은 _test_disk_cap으로 정함."""
    if settings.get("_test_disk_cap") is not None:
        return int(settings["_test_disk_cap"])
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return DISK_CAP
    return min(DISK_CAP, free // 2)


def _tree_size(folder: str) -> int:
    from ..links import walk_inside
    total = 0
    for dirpath, _, names in walk_inside(folder):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
            except OSError:
                pass
    return total


def _free(folder: str):
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def _kill_tree(proc):
    """7-Zip 프로세스와 그 자식을 함께 끊는다 (리눅스는 별도 프로세스 묶음, Windows는 taskkill /T)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           capture_output=True, creationflags=0x08000000, timeout=10)
        else:
            os.killpg(proc.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()                               # 위에서 끝내지 못했을 때 (이미 끝났으면 아무 일도 하지 않음)
        proc.communicate(timeout=30)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


_job = None


def _bind(proc) -> None:
    """Windows: 이 프로세스가 끝나면 7-Zip 도 함께 끝나게 묶는다. 중지할 때는 작업자를 바로 끝내는데, 7-Zip 은 남아서 원본을 계속 풀었다 (D-254).
    묶지 못하는 PC 에서는 임시 폴더에 적어 둔 번호(tempfiles.set_child)로 찾아 끝낸다."""
    global _job
    try:
        import ctypes
        from ctypes import wintypes as w

        class Limit(ctypes.Structure):               # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", w.DWORD), ("sizes", ctypes.c_size_t * 2), ("count", w.DWORD),
                        ("affinity", ctypes.c_size_t), ("classes", w.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.argtypes, k.CreateJobObjectW.restype = [ctypes.c_void_p, w.LPCWSTR], w.HANDLE
        k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        if _job is None:
            job, limit = k.CreateJobObjectW(None, None), Limit(flags=0x2000)       # KILL_ON_JOB_CLOSE
            if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(limit), ctypes.sizeof(limit)):
                return
            _job = job                               # 닫지 않음 — 이 프로세스가 어떻게 끝나든 Windows 가 닫으면서 7-Zip 을 끝냄
        k.AssignProcessToJobObject(_job, int(proc._handle))
    except Exception:
        pass


def _launch(args, stop=None):
    if stop and stop():
        raise Stopped
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW: 검은 창이 뜨지 않게
    else:
        kw["start_new_session"] = True            # 끊을 때 자식 프로세스까지 한 묶음으로
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except OSError as e:
        raise CannotScan(f"7-Zip을 실행하지 못함 ({type(e).__name__})")
    if os.name == "nt":
        _bind(proc)
    return proc


def _finish(proc, timeout, step, stop=None, over=None):
    """끝날 때까지 기다린다 → (표준 출력, 오류 글). step 초마다 보다가 over() 가 참이면 끊고 None.
    stop() 이 참이면([중지]) 끊고 Stopped, 제한 시간이 지나면 끊고 CannotScan."""
    end = time.time() + timeout
    while True:
        try:
            return proc.communicate(timeout=step)
        except subprocess.TimeoutExpired:
            if over and over():
                _kill_tree(proc)
                return None
            if stop and stop():
                _kill_tree(proc)
                raise Stopped
            if time.time() > end:
                _kill_tree(proc)
                raise CannotScan("압축을 여는 데 너무 오래 걸려 중단함")


def _run_watched(args, timeout, watch_dir, cap, watch_sec=None, stop=None):
    """7-Zip을 돌리며 watch_dir 크기를 잰다. 상한을 넘으면 프로세스를 끊는다.
    돌려주는 값: (종료 코드, 상한 때문에 끊었는지, 7-Zip 이 적은 오류 글). 제한 시간은 기존 _run과 같게 중단."""
    from ..tempfiles import set_child
    # 남은 공간 감소량은 Windows 에서만 본다 — 리눅스는 폴더 크기가 바로 보이고, 다른 작업자·프로그램의 쓰기까지 7-Zip 몫으로 세어
    # 정상 7z 를 중간에 끊던 일이 있었음 (D-167, 릴리스 전 검토). Windows 에서도 같은 위험이 있어 상한의 1.5배를 넘을 때만
    free0 = _free(watch_dir) if os.name == "nt" else None
    proc = _launch(args, stop)
    set_child(watch_dir, proc.pid)

    def over():
        # Windows 에서는 7-Zip 이 쓰는 중인 파일의 크기가 닫히기 전까지 0 으로 보일 수 있어(공유 없이 연 파일 —
        # 0.5.32 빌드 시험에서 발견) 남은 공간이 줄어든 만큼도 함께 본다. 다른 프로그램이 쓴 몫이 섞일 수 있으나
        # 그때는 일찍 멈출 뿐이고, 다 풀린 파일은 아래(extract_7z)에서 그대로 검사한다
        used = _tree_size(watch_dir)
        now = _free(watch_dir) if free0 is not None else None
        if now is not None and free0 - now > cap * 1.5:
            used = max(used, free0 - now)
        return used > cap
    got = _finish(proc, timeout, watch_sec or WATCH_SEC, stop, over)
    return proc.returncode, got is None, got[1] if got else b""


def _torn(err: bytes) -> set:
    """7-Zip 이 끝까지 풀지 못했다고 알린 안의 파일들 — 'ERROR: CRC Failed : 폴더\\명단.csv' 꼴 (D-248)"""
    return {m.group(1) for m in re.finditer(r"^ERROR: .*? : (.+)$", err.decode("utf-8", errors="replace").replace("\r", ""), re.M)}


_GONE = re.compile(r"^Missing volume : (.+)$", re.M)              # 여러 조각으로 나눈 rar 의 다음 조각이 없음


def _run(args, timeout, stop=None):
    proc = _launch(args, stop)
    out, err = _finish(proc, timeout, WATCH_SEC, stop)
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


_MAGIC = ((b"7z\xbc\xaf\x27\x1c", "7z"), (b"Rar!\x1a\x07\x01\x00", "rar5"), (b"Rar!\x1a\x07\x00", "rar"))


def archive_type(path: str) -> str:
    """파일 앞머리로 7z·rar 를 가려 7-Zip 의 형식 지정 값(-t7z·-trar·-trar5)을 돌려준다 (D-174, 보안성 검토 2026-12-10).
    7-Zip 에서 rar(4 이하)와 rar5 는 다른 형식이다 — 둘 다 rar 로 지정해 rar5 를 하나도 열지 못했다 (0.5.40~0.5.49, D-248).
    7-Zip 은 형식을 지정하지 않으면 내용을 보고 수십 가지 형식 처리기 중 하나를 고르는데, 그 처리기들(NTFS·XZ 등)에서
    원격 코드 실행 취약점이 거듭 나왔다(CVE-2026-48095·CVE-2026-14266). 확장자만 .7z·.rar 인 다른 형식 파일이
    그 처리기까지 들어가지 않게, 앞머리가 진짜 7z·rar 일 때만 그 형식 하나로 연다."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError as e:
        raise CannotScan(f"압축 파일을 열지 못함 ({type(e).__name__})")
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return kind
    raise CannotScan("7z·rar 형식이 아님 (확장자와 내용이 다른 파일은 열지 않음)")


_POSIX_MODE = re.compile(r"(?:^| )([a-zA-Z0-9-])[rwxsStT-]{9}$")
_ASK_PASSWORD = re.compile(r" : Can ?not open encrypted archive\. Wrong password\?\s*$", re.M)


class Members(list):
    cut = False                                   # 압축 뒷부분이 없거나 깨져 목록이 거기서 끝남


def _attributes(v: str) -> tuple:
    """목록의 속성 칸 → (폴더인지, 심볼릭 링크인지). 'D'·'RD'·'HSD' 처럼 Windows 속성이 먼저, 유닉스에서 만든 것은 한 칸 뒤에 'drwxr-xr-x' 꼴.
    폴더 표시(D)는 읽기 전용(R)·숨김(H) 뒤에 온다 — 첫 글자만 보아 그런 폴더를 파일로 여겼음 (D-254). '_' 뒤는 이름 없는 속성의 16진수."""
    m = _POSIX_MODE.search(v)
    return "D" in (v[:m.start()] if m else v).partition("_")[0] or bool(m and m.group(1) == "d"), bool(m and m.group(1) == "l")


def list_members(path: str, stop=None) -> list:
    """[{path, size, empty, packed, dir, encrypted, link}]. 뒷부분이 잘렸거나 깨진 rar 는 거기까지의 목록이고 cut 이 참."""
    r = _run([find_7z(), "l", f"-t{archive_type(path)}", "-slt", "-ba", "-sccUTF-8", "-p-", "--", path], TIMEOUT_LIST, stop)
    items, cur, blocks = Members(), {}, {}
    # 칸마다 한 줄, 파일 사이는 빈 줄. 이름에 든 줄바꿈은 7-Zip 이 '_' 로 적지만 U+2028 같은 글자는 그대로 나오므로 줄바꿈 글자로만 나눔 (D-254)
    for line in r.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n") + [""]:
        if line:
            k, sep, v = line.partition(" = ")
            if sep:
                cur[k] = v
            continue
        if "Path" in cur:
            packed = int(cur["Packed Size"]) if (cur.get("Packed Size") or "").isdigit() else None
            block = cur.get("Block")
            if block:                             # 여러 파일을 한 묶음으로 압축한 7z: 압축된 크기가 묶음의 첫 파일에만 적힘 (D-254)
                packed = blocks.setdefault(block, packed)
            folder, link = _attributes(cur.get("Attributes", ""))
            items.append({"path": cur["Path"], "size": int(cur.get("Size") or 0), "empty": cur.get("Size") == "0", "packed": packed,
                          "dir": folder or cur.get("Folder") == "+",
                          "encrypted": cur.get("Encrypted") == "+",
                          # 심볼릭 링크 (D-167). rar5 에 든 Windows 링크는 속성이 아니라 이 칸으로만 알 수 있음 (D-248)
                          "link": link or bool(cur.get("Symbolic Link"))})
        cur = {}
    if r.returncode >= 2:
        # 안의 파일 이름에 같은 말이 있어도 헷갈리지 않게, 실패했을 때 오류 글의 줄 끝만 본다 (D-254)
        if _ASK_PASSWORD.search(r.stderr.decode("utf-8", errors="replace").replace("\r", "")):
            raise EncryptedArchive("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
        if not items:
            raise CannotScan("압축 파일이 손상되었거나 열 수 없음")
        items.cut = True
    return items


_NT_BAD = re.compile(r'[\x00-\x1f:*?"<>|/]')
_NT_TRAIL = re.compile(r"[. ]+$")
_NT_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]) *(?:\.|$)", re.I)


def disk_name(path: str, nt: bool = os.name == "nt") -> str:
    """안의 경로 → 7-Zip 이 푸는 이름. 폴더 밖으로 나가는 '..' 등은 빼고, Windows 에서는 쓸 수 없는 글자와 끝의 점·빈칸을 '_' 로 바꾸고
    장치 이름(CON 등) 앞에 '_' 를 붙인다. 목록의 이름으로만 찾아 '시각 10:30.csv' 같은 파일을 읽지 못했음 (D-254)."""
    parts = re.split(r"[\\/]", path) if nt else path.split("/")
    out = []
    for i, s in enumerate(parts):
        if s in ("", ".", ".."):
            if i < len(parts) - 1:
                continue
            s = "_"
        elif nt:
            s = _NT_TRAIL.sub(lambda m: "_" * len(m.group()), _NT_BAD.sub("_", s))
            if _NT_DEVICE.match(s):
                s = "_" + s
        out.append(s)
    return os.path.join(*out)


def _places(items: list, names) -> dict:
    """{번호: 푼 자리}. names 는 7-Zip 에 넘기는 이름들 — 이름이 같은 것은 모두 풀리고, 겹치면 뒤의 것에 '_1' 이 붙는다(-aou)."""
    want, used, tried, out = {os.path.normcase(n) for n in names}, set(), Counter(), {}
    for k, it in enumerate(items):
        if os.path.normcase(it["path"]) not in want:
            continue
        spot = first = disk_name(it["path"])
        dot = first.rfind(".")
        if dot <= first.rfind(os.sep) + 1:                    # 점으로 시작하는 이름은 확장자가 아님
            dot = len(first)
        while os.path.normcase(spot) in used:
            tried[first] += 1
            spot = f"{first[:dot]}_{tried[first]}{first[dot:]}"
        used.add(os.path.normcase(spot))
        out[k] = spot
    return out


def extract_7z(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    from . import ARCHIVE_EXT, EXTRACTORS, VIDEO_EXT, allowed_ext, pieces
    from .archive import (BOMB_MIN, BOMB_RATIO, MAX_ALL_MEMBERS, MAX_DEPTH, MAX_MEMBERS, MAX_TOTAL, SEP, _shred, count_member,
                          extract_archive, inner_ext, relabel, reveal_pick, to_memory)
    from .protect import check_protected
    from .sniff import can_probe, member_kind, member_note
    report = settings.get("_zip_report")
    top = state is None
    root = top and not prefix and depth == 0          # 검사하는 압축 자체: 안의 파일 번호(zidx)·그 파일만 다시 읽기 (D-95)
    only = settings.get("_zip_members") if root else None
    state = state if state is not None else {"rid": 0, "total": 0, "scanned": 0}
    # 큰 파일 안에서 이어서 검사 (D-109): 맨 바깥 압축만 '안의 몇 번째 파일까지 끝남'. 안의 파일은 표시를 남기지 않음
    zres = bool(settings.get("_resumable")) and root and only is None
    zck = settings.get("_resume_ck") if root else None
    zck = zck if (zck and zck.get("kind") == "zip") else None
    settings = dict(settings, _resumable=False, _resume_ck=None)
    passed = []                                       # 이어서 검사: 지난번에 풀면서 적은 기록 (이미 지나간 파일의 것, D-248)
    if zck:
        # 고를 때 미리 적은 건너뜀 기록 중 다시 시작할 파일부터의 것은 지우고(다시 고르며 적음), 그 앞까지의 크기 합계로
        if report is not None:
            passed = report[int(zck.get("rep_to", len(report))):]
            del report[int(zck.get("rep", len(report))):]
        state.update(total=int(zck["total"]), scanned=int(zck["scanned"]))
    tot_at, rep_at = {}, {}
    allow = allowed_ext(settings.get("file_groups"))
    limit = int(settings.get("max_file_mb", 500)) * 1024 * 1024

    def note(inner, why):
        if report is not None:
            report.append((prefix + inner, why))

    stop = settings.get("_stop")                      # 같은 프로세스에서 검사할 때의 [중지] — 7-Zip 이 도는 동안에도 바로 듣게 (D-254)
    try:
        members = list_members(path, stop)
    except Stopped:
        return
    tail = TAIL if getattr(members, "cut", False) else ""       # 압축 뒷부분을 읽지 못했으면 그 까닭
    if root and pieces.headless(path):
        tail = ""                                              # 7-Zip 이 알린 것은 뒷부분이 아니라 없는 앞 조각
        if not zck:
            note("(앞부분)", "앞 조각이 없어 읽지 못함")
    items = [i for i in members if not i["dir"] and not i.get("link")]   # 링크는 내용이 아니라 꺼내지 않음 (D-167)
    if len(items) > MAX_MEMBERS:
        raise CannotScan(f"압축 안의 파일이 너무 많음 ({len(items):,}개, 상한 {MAX_MEMBERS:,}개)")
    if items and all(i["encrypted"] for i in items):
        raise EncryptedArchive("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
    chosen = []
    parts = pieces.find(i["path"].replace("\\", "/") for i in items)
    for k, it in enumerate(items):
        if only is not None and k not in only:
            continue
        if zck and k < int(zck["next"]):
            continue                                     # 지난번에 끝난 안의 파일
        tot_at[k], rep_at[k] = state["total"], (len(report) if report is not None else 0)
        inner = it["path"].replace("\\", "/")
        ext = inner_ext(inner)
        nested = ext in ARCHIVE_EXT
        if reveal_pick(settings, depth, prefix, inner, ext) is None:
            continue                                     # [검출 값 보기]: 검출 위치로 가는 길이 아닌 파일 (D-130)
        if inner in parts:                               # 여러 조각으로 나눈 압축: 묶음마다 한 번만 알림 (D-254)
            lead, count = parts[inner]
            if lead == inner:
                note(inner, pieces.why(inner, count))
            continue
        probe = False
        if ext not in EXTRACTORS and not nested:
            if ext in VIDEO_EXT:
                note(inner, "동영상 — 내용은 검사하지 않음")
                continue
            if not can_probe(ext, settings):
                continue
            probe = True                                 # 모르는 확장자: 꺼내서 내용으로 판별 (D-154)
        if not probe and ext not in allow:
            note(inner, "설정 › 파일 형식에서 끈 형식")
            continue
        if it["encrypted"]:
            note(inner, "암호가 걸린 파일")
            continue
        if it["size"] > limit:
            note(inner, f"파일 크기 상한({settings.get('max_file_mb', 500)}MB) 초과")
            continue
        if it["packed"] and it["size"] > BOMB_MIN and it["size"] > BOMB_RATIO * max(1, it["packed"]):
            note(inner, "압축률이 비정상적으로 높아 열지 않음 (압축 폭탄 의심)")
            continue
        if nested and depth >= MAX_DEPTH:
            note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
            continue
        if count_member(state):
            note(inner, f"압축 전체에서 꺼낸 파일이 {MAX_ALL_MEMBERS:,}개를 넘어 나머지는 검사하지 않음")
            break
        if state["total"] + it["size"] > MAX_TOTAL:
            note(inner, "압축을 푼 크기 합계 상한(4GB)을 넘어 나머지는 검사하지 않음")
            break
        state["total"] += it["size"]
        chosen.append((it["path"], inner, ext, nested, it["size"], k, probe))
    rep_to = len(report) if report is not None else 0
    if report is not None:
        report.extend(passed)
    if not chosen:
        if tail:
            note("(뒷부분)", tail)
        if top and only is None:
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {len(report)}개)" if report else ""))
        return
    from ..tempfiles import make_dir, wipe_dir
    tmpdir = make_dir()                          # 주인 프로세스 번호를 적어 둠 — 강제 종료로 남으면 다음 실행 때 지움 (D-103)
    listfile = os.path.join(tmpdir, "_list.txt")
    out = os.path.join(tmpdir, "x")
    try:
        with open(listfile, "w", encoding="utf-8") as fh:
            fh.write("".join(f'"{p}"\n' for p, *_ in chosen))         # 따옴표가 없으면 7-Zip 이 줄 앞뒤의 빈칸을 뗌 (D-254)
        # 고른 파일만: -i@목록 (-- 뒤의 @목록은 파일 이름으로 읽혀 안 됨), -spd로 이름의 * ? 를 글자 그대로, -aou로 이름이 겹치면 뒤의 것을 따로
        cap = disk_cap(tmpdir, settings)
        try:
            rc, aborted, err = _run_watched([find_7z(), "x", f"-t{archive_type(path)}", "-y", "-aou", "-bd", "-p-", "-spd", "-scsUTF-8", "-sccUTF-8",
                                             f"-o{out}", f"-i@{listfile}", "--", path], TIMEOUT_EXTRACT, tmpdir, cap,
                                            settings.get("_test_watch_sec"), stop=stop)
        except Stopped:
            return
        failed = rc >= 2 and not aborted             # 안의 파일 일부를 끝까지 풀지 못함 — 알리지 않으면 다 읽은 것처럼 보임 (D-248)
        free = _free(tmpdir) if failed else None
        need = sum(size for *_, size, _, _ in chosen) - _tree_size(out) if failed else 0
        full = free is not None and free < need      # 디스크가 가득 차서 못 푼 것 — '손상'이 아님 (D-254)
        if failed and not os.path.isdir(out):
            raise CannotScan(f"{NO_SPACE} 압축을 풀지 못함" if full else "압축을 풀지 못함 (손상되었거나 지원하지 않는 방식)")
        torn = _torn(err) if failed else set()
        gone = _GONE.search(err.decode("utf-8", errors="replace").replace("\r", "")) if failed else None
        if gone:
            tail = f"조각 파일이 없어 읽지 못함 ({gone.group(1)})"
        known = not failed or bool(tail)             # 실패한 파일이 어느 것인지 알아냈는가
        known = known and not (zck and zck.get("unk"))
        cap_txt = f"{cap / 1024 ** 3:.1f}GB" if cap >= 1024 ** 3 else f"{cap / 1024 ** 2:.0f}MB"
        tight = cap < DISK_CAP and settings.get("_test_disk_cap") is None       # 상한이 아니라 남은 공간 때문에 못 푼 것
        limit_txt = NO_SPACE if tight else f"디스크 사용 상한({cap_txt}) 초과로"
        places = _places(items, [p for p, *_ in chosen])
        out_real = from_extended(os.path.realpath(out))
        used_sum = 0                                 # 지금까지 검사하려고 남긴 파일 크기 합 (상한과 비교, D-139 보완)
        prog = settings.get("_progress")               # 파일 안 진행 정도 (D-97)
        for pos, (raw, inner, ext, nested, size, k, probe) in enumerate(chosen):
            if zres and pos > 0:
                yield resume_marker({"kind": "zip", "next": k, "total": tot_at[k], "rep": rep_at[k], "rep_to": rep_to,
                                     "scanned": state["scanned"], "unk": not known})
            inner_settings = dict(settings, **(reveal_pick(settings, depth, prefix, inner, ext) or {}))
            if prog is not None:
                from ..scanner import scaled_progress
                prog(frac=pos / len(chosen), text=f"{pos + 1}/{len(chosen)}", where=inner)
                inner_settings = dict(settings, _progress=scaled_progress(prog, pos, len(chosen), f"{pos + 1}/{len(chosen)}", inner))
            tmp = from_extended(os.path.realpath(long_path(os.path.join(out, places[k]))))
            inside = tmp.startswith(out_real + os.sep)
            tmp = long_path(tmp)
            if not inside or not os.path.isfile(tmp):   # 밖을 가리키는 경로·풀지 못한 파일·이름에 줄바꿈이 있어 7-Zip 에 넘기지 못한 파일
                if items[k]["empty"]:
                    continue                            # 빈 파일은 못 꺼내도 읽을 것이 없음 — 맥이 폴더마다 만드는 'Icon\r'
                note(inner, f"{limit_txt} 푸는 중 중단 — 꺼내지 못함" if aborted else f"{NO_SPACE} 꺼내지 못함" if full else "꺼내지 못함")
                known = True
                continue
            if not probe and not tmp.lower().endswith(ext):       # 읽개가 확장자로 형식을 가림 — '명부.csv.' 은 '명부.csv_' 로 풀리기도 함
                os.replace(tmp, tmp + ext)
                tmp += ext
            try:
                real_size = os.path.getsize(tmp)
            except OSError:
                real_size = 0
            if aborted and real_size < size:
                # 상한을 넘어 끊을 때 쓰던 파일: 덜 풀린 것이라 검사하지 않고 지움 (D-139)
                _shred(tmp)
                note(inner, f"{limit_txt} 푸는 중 중단 — 덜 풀린 파일은 검사하지 {'못함' if tight else '않음'}")
                continue
            if used_sum + real_size > cap:
                # 다 풀렸더라도 상한을 넘는 몫은 검사하지 않고 지움 — 감시가 늦게 알아챈 경우(Windows)에도 결과를 같게 (D-139 보완)
                _shred(tmp)
                note(inner, f"{NO_SPACE} 검사하지 못함" if tight else f"디스크 사용 상한({cap_txt}) 초과 — 상한을 넘는 몫의 파일은 검사하지 않음")
                continue
            used_sum += real_size
            if real_size > size:
                # 목록의 크기를 속인 압축(폭탄 등): 실제로 풀린 크기가 더 크면 검사하지 않고 바로 덮어써 지움 (3차 검토 S-1)
                _shred(tmp)
                note(inner, f"압축 안 크기 정보({size:,}바이트)보다 실제로 풀린 크기({real_size:,}바이트)가 커서 건너뜀")
                continue
            cut = failed and (raw in torn or real_size < size)
            known = known or cut
            if cut and full and real_size < size:
                _shred(tmp)
                note(inner, f"{NO_SPACE} 끝까지 꺼내지 못함")
                continue
            if cut and not real_size:
                _shred(tmp)
                note(inner, "꺼내지 못함 (손상되었거나 지원하지 않는 압축 방식)")
                continue
            un0, done0, read_any = unread_mark(settings), state["scanned"], False
            try:
                if root:
                    state["rid"] = 0                 # 안의 파일마다 번호를 새로 (zip과 같게, D-95)
                tmp = to_memory(tmp, ext)
                real = None
                if real_size:
                    tmp, real = member_kind(tmp, ext, settings)      # 안의 파일도 내용으로 형식 판별 (D-154)
                if pieces.is_piece(inner) and not pieces.is_whole(tmp, real):
                    note(inner, pieces.LONE)
                    continue
                if real:
                    if real not in allow:
                        note(inner, f"{member_note(real)} — 설정 › 파일 형식에서 끈 형식")
                        continue
                    ext, nested = real, real in ARCHIVE_EXT
                    if nested and depth >= MAX_DEPTH:
                        note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
                        continue
                elif probe:
                    continue
                if nested:
                    for seg in extract_archive(tmp, inner_settings, prefix + inner + SEP, depth + 1, state):
                        seg.zidx, seg.zj, seg.box = (k if root else -1), -1, (k,) + seg.box
                        if real:
                            seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                        read_any = True
                        yield seg
                    if cut:
                        note(inner, TORN)
                    continue
                if size == 0:
                    continue
                why = check_protected(tmp, ext)
                if why:
                    note(inner, BROKEN if cut else why)      # 7-Zip 이 깨졌다고 알린 파일은 DRM 이 아니라 손상 (D-254)
                    continue
                state["scanned"] += 1
                for seg in EXTRACTORS[ext](tmp, dict(inner_settings, _nest=(depth + 1, state))):
                    seg.loc_prefix = f"{prefix}{inner}{SEP}{seg.loc_prefix}"
                    seg.member = prefix + inner
                    if real:
                        seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                    read_any = True
                    yield relabel(seg, k, root, state, ext)
                if cut:
                    note(inner, TORN)
            except MemoryError:
                raise
            except Exception as e:                   # 깨진 문서는 어떤 오류든 낼 수 있음 — 그 파일만 건너뛰고 나머지는 끝까지 (D-248)
                if not read_any:
                    state["scanned"] = done0            # 읽지 못한 파일은 세지 않음 — 하나도 읽지 못한 압축이 '이상 없음'이 되지 않게
                note(inner, (TORN if read_any else BROKEN) if cut else fail_text(e))
            finally:
                unread_prefix(settings, un0, inner)
                if os.path.exists(tmp):
                    _shred(tmp)
        if tail:
            note("(뒷부분)", tail)
        if not known:
            note("(이름을 알 수 없는 파일)", "압축을 푸는 프로그램이 오류를 알림 — 다 검사하지 못했을 수 있음")
        if top and state["scanned"] == 0 and only is None:
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {len(report)}개)" if report else ""))
    finally:
        if root and settings.get("_zip_stats") is not None:
            settings["_zip_stats"]["scanned"] = state["scanned"]       # 읽다가 멈췄어도 거기까지 읽은 수 (D-265)
        wipe_dir(tmpdir)                             # 남은 파일도 덮어써 지움 (풀린 연결 폴더로는 들어가지 않음, D-247)
