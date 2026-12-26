"""지난 검사 결과 보관 (D-59) — 위치: %APPDATA%\\PI-SCAN\\last_result.json.gz

- 검사가 끝나거나 조치·오탐 처리로 결과가 바뀔 때마다 마지막 결과 하나만 덮어써 보관한다.
- 결과에는 처음부터 원래 값이 없다(가린 값·값 지문(HMAC)·위치만). 예외 목록의 비밀키(_exceptions)는 빼고 저장한다.
- 파일 전체를 Windows 로그인 계정으로 잠근다(D-240). 예전 판이 잠그지 않고 둔 것도 읽으며, 켤 때 잠근다(lock_old).
- 설정 › 결과 기준 '지난 결과 보관'을 끄면 보관 파일을 지운다.
- 바뀌지 않은 파일 다시 쓰기(D-60)는 이 결과와 검사 조건 지문(fingerprint)이 같을 때만 쓴다.
- 형식 2 (D-79): 첫 줄은 머리(검사 정보·파일 수 요약), 다음 줄부터 파일 결과 하나씩. 한꺼번에 큰 글자열을 만들지 않고
  묶음으로 압축해 쓰고, 읽을 때도 한 줄씩 읽어 바로 작게 바꾼다(메모리). 시작 화면 안내는 첫 줄만 읽는다.
"""
from __future__ import annotations

import contextlib
import functools
import glob
import gzip
import hashlib
import json
import logging
import os
import shutil
import sys
import time

from . import VERSION, winlock
from .settings import data_dir, patiently

log = logging.getLogger("pi-scan")

FORMAT = 2                 # 2: 첫 줄 머리(요약) + 파일마다 한 줄 (D-79). 1(한 덩어리 JSON)도 읽는다
NAME = "last_result.json.gz"

# 파일 하나의 검사 결과에 영향을 주지 않는 설정 — 바뀌어도 지난 결과를 다시 쓸 수 있다
NO_EFFECT = {"theme", "list_width", "col_widths", "allow_reveal", "workers", "keep_last_result", "reuse_unchanged",
             "include_subfolders", "exclude_dirs", "progress_files_open", "update_check", "update_skip",
             "shortcuts", "open_last", "last_view"}


def path() -> str:
    return os.path.join(data_dir(), NAME)


def _tmp() -> str:
    """다 쓴 뒤 바꿔 끼울 임시 파일. 두 개를 함께 켜도 서로의 것을 덮어쓰지 않게 실행마다 이름이 다르다 (D-250)."""
    return f"{path()}.{os.getpid()}.tmp"


def drop_leftovers():
    """쓰다 꺼져 데이터 폴더에 남은 임시 파일을 지운다. 켤 때 한 번 — 다른 쪽이 쓰는 중일 수 있어 한 시간이 지난 것만."""
    for p in glob.glob(os.path.join(glob.escape(data_dir()), "*.tmp")):
        with contextlib.suppress(OSError):
            if time.time() - os.path.getmtime(p) > 3600:
                os.remove(p)


def sig(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


@functools.lru_cache(maxsize=1)
def build_sig() -> str:
    """프로그램 자체의 지문 — 판 번호가 같아도 다시 빌드한 프로그램이면 지난 결과를 다시 쓰지 않게 (D-221).
    빌드한 프로그램은 실행 파일, 원본 실행은 엔진 코드(*.py), 둘 다 탐지 사전의 내용으로 만든다. 읽지 못하면 그 파일은 뺀다."""
    here = os.path.dirname(os.path.abspath(__file__))
    files = [sys.executable] if getattr(sys, "frozen", False) else []
    for root, dirs, names in os.walk(here):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        files += [os.path.join(root, n) for n in sorted(names) if n.endswith((".py", ".txt", ".json", ".csv"))]
    h = hashlib.sha256()
    for p in files:
        try:
            with open(p, "rb") as fh:
                h.update(hashlib.file_digest(fh, "sha256").digest())
        except OSError:
            log.warning("프로그램 지문을 만들 파일을 읽지 못함 (%s)", os.path.basename(p))
    return h.hexdigest()


def fingerprint(options: dict) -> str:
    """검사 조건 지문: 프로그램 판·빌드·결과에 영향을 주는 설정·이 PC 비밀키. 사람의 답은 파일마다의 지문(exc_sig)에 있다 —
    답이 바뀌어도 파일을 다시 읽지 않고 그 답만 다시 적용한다 (D-257)."""
    exc = options.get("_exceptions") or {}
    opts = {k: v for k, v in options.items() if not k.startswith("_") and k not in NO_EFFECT}
    return sig({"v": VERSION, "b": build_sig(), "o": opts, "k": sig(exc.get("key", ""))})


FILE_KINDS = ("locations", "files", "ok_locations", "ok_files", "file_types", "ok_file_types", "file_cols", "ok_file_cols", "no_locations")


def of_size(exc: dict, size: int) -> dict:
    """크기가 같은 파일에만 걸릴 수 있는 답 {갈래: [답, …]} — 답은 크기와 파일 지문으로 대조한다. 한 번 나눠 두고 다시 쓴다."""
    box = exc.get("_sizes")
    if box is None:
        box = {}
        for kind in FILE_KINDS:
            for x in exc.get(kind) or ():
                box.setdefault(x.get("size"), {}).setdefault(kind, []).append(x)
        exc["_sizes"] = box
    return box.get(size) or {}


def answers_for(exc: dict, size: int) -> dict:
    """작업자 프로세스에 보낼 답: 그 파일에 걸릴 수 있는 것만 — 답이 수천 개여도 파일마다 모두 실어 보내지 않게."""
    return {**{k: v for k, v in exc.items() if k not in FILE_KINDS and k != "_sizes"}, **of_size(exc, size)}


def exc_sig(exc: dict, size: int) -> str:
    """그 파일에 걸릴 수 있는 답의 지문. 답이 없으면 늘 같다. vals: 어디서나 걸리는 값 목록의 지문."""
    return sig([of_size(exc or {}, size), (exc or {}).get("vals", "")])


class RawJSON(str):
    """(형식 1 호환용) 이미 JSON 글자열로 바꾼 값."""


_BATCH = 2000        # 파일 결과를 이만큼씩 글자열로 모아 압축 (조금씩 쓰면 느림)


def _dumps(obj) -> str:
    from .compact import jsonable
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=jsonable)


@contextlib.contextmanager
def open_read():
    """보관 파일을 글자로 읽는다 (잠근 것과 예전 판이 잠그지 않은 것 모두)."""
    with open(path(), "rb") as raw, gzip.open(winlock.reader(raw), "rt", encoding="utf-8") as fh:
        yield fh


def _swap(tmp: str, dst: str):
    """다 쓴 임시 파일을 보관 파일과 바꿔 끼운다."""
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    patiently(os.replace, tmp, dst)


def lock_old() -> bool:
    """예전 판(0.5.49까지)이 잠그지 않고 둔 보관 파일을 Windows 계정으로 잠근다. 켤 때 한 번 부른다 (D-240)."""
    if not winlock.available():
        return False
    dst = path()
    try:
        with open(dst, "rb") as raw:
            if raw.read(len(winlock.HEAD)) == winlock.HEAD:
                return False
            raw.seek(0)
            with open(_tmp(), "wb") as new, winlock.writer(new) as out:
                shutil.copyfileobj(raw, out, winlock.BLOCK)
        _swap(_tmp(), dst)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        log.exception("예전 지난 결과를 잠그지 못함")
        return False


def _is_locked() -> bool:
    try:
        with open(path(), "rb") as fh:
            return fh.read(len(winlock.HEAD)) == winlock.HEAD
    except OSError:
        return False


def save(snapshot: dict) -> bool:
    """원자적으로 덮어쓴다(쓰다 멈춰도 앞의 보관본이 깨지지 않게). 검출은 칸 이름 없는 줄로 쓴다(D-79).
    이번 실행에서만 계정 잠금을 쓸 수 없으면 잠가 둔 지난 결과를 잠그지 않은 것으로 덮어쓰지 않는다 (D-250)."""
    from .compact import rows_file
    from .review import place
    if winlock.off_for_now() and _is_locked():
        winlock.warn_once("이번 실행에서는 Windows 계정으로 잠글 수 없어 결과를 보관하지 않음 — 잠가 둔 지난 결과는 그대로 둠")
        return False
    try:
        os.makedirs(data_dir(), mode=0o700, exist_ok=True)
        data = dict(snapshot, format=FORMAT, app_version=VERSION, saved_at=time.time())
        data["options"] = {k: v for k, v in (data.get("options") or {}).items() if not k.startswith("_")}
        files = data.pop("files", [])
        if isinstance(files, RawJSON):
            files = json.loads(files)
        data["files_total"] = len(files)
        data["files_found"] = sum(1 for f in files if f.get("status") in ("detected", "need_check"))
        at = [place(f) for f in files]                         # 시작 화면에서 남은 일을 바로 알릴 수 있게 (D-258)
        data["left"] = {"todo": at.count("todo"), "unread": at.count("unread"), "planned": sum(1 for f in files if f.get("plan"))}
        with open(_tmp(), "wb") as raw, winlock.writer(raw) as out, gzip.GzipFile(fileobj=out, mode="wb", compresslevel=1, mtime=0) as gz:
            gz.write((_dumps(data) + "\n").encode("utf-8"))
            for i in range(0, len(files), _BATCH):
                gz.write(("\n".join(_dumps(rows_file(f)) for f in files[i:i + _BATCH]) + "\n").encode("utf-8"))
        _swap(_tmp(), path())
        return True
    except (OSError, TypeError, ValueError):
        log.exception("지난 결과를 저장하지 못함")
        return False


def _read(header_only: bool, compact: bool, fingerprint_: str = None):
    from .compact import compact_file, unrows_file
    try:
        with open_read() as fh:
            first = fh.readline()
            data = json.loads(first)
            if not isinstance(data, dict):
                return None
            if data.get("format") == 1:                    # 예전 형식: 한 덩어리
                if not isinstance(data.get("files"), list):
                    return None
                if header_only:
                    files = data.pop("files")
                    data["files_total"] = len(files)
                    data["files_found"] = sum(1 for f in files if isinstance(f, dict) and f.get("status") in ("detected", "need_check"))
                elif compact:
                    data["files"] = [compact_file(f) for f in data["files"] if isinstance(f, dict)]
                return data
            if data.get("format") != FORMAT:
                return None
            if fingerprint_ is not None and data.get("fingerprint") != fingerprint_:
                return None                                # 검사 조건이 달라 다시 쓸 수 없음 → 파일 목록은 읽지 않음
            if header_only:
                return data
            files = []
            import gc
            was = gc.isenabled()
            gc.disable()               # 작은 객체를 수백만 개 만들 때 쓰레기 수집이 되풀이되어 느려짐 (D-79)
            try:
                for line in fh:
                    if line.strip():
                        files.append(unrows_file(json.loads(line), compact))
            finally:
                if was:
                    gc.enable()
            if len(files) != data.get("files_total", len(files)):
                log.warning("지난 결과 파일 수가 맞지 않음 (잘린 보관본)")
                return None
            data["files"] = files
            return data
    except FileNotFoundError:
        return None
    except winlock.CannotUnlock:
        log.warning("지난 결과를 이 Windows 계정으로 열 수 없음")
        return {"locked": True} if header_only else None
    except (OSError, ValueError, EOFError):
        log.exception("지난 결과를 읽지 못함")
        return None


def load(compact: bool = False, fingerprint: str = None) -> dict | None:
    """보관본 전체. compact=True 면 읽으면서 검출을 작게 바꾼다(D-79).
    fingerprint를 주면 검사 조건 지문이 같을 때만 파일 목록까지 읽는다(다른 조건이면 None)."""
    return _read(False, compact, fingerprint)


def header() -> dict | None:
    """보관본 머리(검사 대상·설정·상태) — 이어서 검사용 (D-108)."""
    d = _read(True, False)
    return None if d and d.get("locked") else d


def info() -> dict:
    """시작 화면 안내용 요약 — 첫 줄(머리)만 읽는다. locked: 보관본이 있지만 이 Windows 계정으로 열 수 없음 (D-240).
    no_lock: 계정 잠금을 이번 실행에서 쓸 수 없어서 못 여는 것 — 보관본은 그대로 두므로 다음에 열린다 (D-250)."""
    d = _read(True, False)
    if not d or d.get("locked"):
        return {"exists": False, "locked": bool(d), "no_lock": bool(d) and winlock.off_for_now()}
    return {"exists": True, "saved_at": d.get("saved_at", 0), "targets": d.get("targets", []),
            "state": d.get("state", "done"), "app_version": d.get("app_version", ""),
            "files_total": d.get("files_total", 0), "files_found": d.get("files_found", 0), "left": d.get("left"),
            "partials": len(d.get("partials") or {})}     # 읽다 멈춘 큰 파일 수 (그 자리부터 이어서, D-109)


def delete() -> bool:
    try:
        os.remove(path())
        return True
    except FileNotFoundError:
        return False
    except OSError:
        log.exception("지난 결과를 지우지 못함")
        return False
