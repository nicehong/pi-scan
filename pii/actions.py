"""조치·예외(오탐) 관리 (DECISIONS D-31).

- 조치: 완전 삭제(덮어쓰기 후 삭제, 기본) / 휴지통으로 보내기 — 사용자가 직접 실행할 때만.
- 예외: 파일 단위(보관 근거 있음·오탐), 위치 단위 오탐, 값 단위 허용 목록(원문 대신 가린 값과 HMAC 지문을 저장).
- 이력: 누가·언제·무엇을 했는지 기록 (원문 값은 기록하지 않음).
저장 위치: %APPDATA%\\PI-SCAN\\actions.json, 지문용 비밀키 %APPDATA%\\PI-SCAN\\account.key
가린 자리가 몇 자리뿐이라 비밀키가 있으면 지문으로 원래 값을 되짚을 수 있다 — 그래서 비밀키는 Windows 계정으로 잠근다 (D-240).
파일 지문도 같은 비밀키를 거친다 — 그대로 적으면 한두 건만 든 작은 파일은 가린 자리를 하나씩 맞춰 볼 수 있다 (D-250).
"""
from __future__ import annotations

import contextlib
import functools
import getpass
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import stat
import threading
import time
import unicodedata

from . import links, tempfiles, winlock
from .extractors.base import from_extended, long_path, no_space
from .locs import col_key
from .settings import data_dir, patiently, read_bytes, write_private

log = logging.getLogger("pi-scan")
_lock = threading.RLock()        # 답 기록을 고치다가 비밀키를 새로 만들게 되면 같은 기록에 표시를 남긴다
FILE_STATUS_LABEL = {"keep": "보관 근거 있음", "false_positive": "파일 전체 오탐", "seen": "직접 확인함"}
ACTION_LABEL = {"encrypt": "암호화 보관", "wipe": "완전 삭제", "recycle": "휴지통으로 보내기", "keep": "예외: 보관 근거 있음",
                "false_positive": "예외: 파일 전체 오탐", "seen": "직접 확인함(검사하지 못한 파일)", "fixed": "고쳐서 없앰(다시 검사해 확인)",
                "fp_location": "오탐: 이 위치", "fp_value": "오탐: 이 값 항상 제외",
                "unexcept": "예외 해제", "rescan": "다시 검사",
                "ok_location": "검토: 이 위치 개인정보 맞음", "ok_value": "검토: 이 값 어디서나 개인정보 맞음",
                "ok_file": "검토: 이 파일 전체 개인정보 맞음", "unconfirm": "검토 확인 취소",
                "fp_file_type": "오탐: 이 파일의 이 항목 모두", "ok_file_type": "검토: 이 파일의 이 항목 모두 개인정보 맞음",
                "fp_file_col": "오탐: 이 열의 이 항목 모두", "ok_file_col": "검토: 이 열의 이 항목 모두 개인정보 맞음",
                "no_location": "검토: 답 지움",
                "undo": "검토 되돌리기"}


# ------------------------------------------------------------------ 저장소
def _path() -> str:
    return os.path.join(data_dir(), "actions.json")


def _empty() -> dict:
    return {"v": 1, "files": [], "locations": [], "values": [], "history": [],
            "ok_files": [], "ok_locations": [], "ok_values": [],      # 사람 검토 '개인정보 맞음' (D-84)
            "file_types": [], "ok_file_types": [],                    # 이 파일(크기+SHA)의 이 항목 모두 (D-127)
            "file_cols": [], "ok_file_cols": [],                      # 이 파일의 이 열에서 나온 이 항목 모두 (D-201)
            "no_locations": []}                                       # 넓은 답(열·항목·값)에서 이 자리의 이 값만 뺌 (D-257)


class ActionError(Exception):
    result = "실패"               # 조치 이력에 적는 말


class CannotRead(ActionError):
    """답 기록이 있는데 지금 읽을 수 없음. 비었다고 보고 저장하면 기록이 모두 없어지므로 저장하지 않는다 (D-250)."""


_batch: dict = {}         # together() 안에서 함께 고치는 중인 답 기록 {스레드 번호: [기록 또는 None, 고쳤는가]}


@contextlib.contextmanager
def together():
    """안에서 적는 여러 답을 끝날 때 한 번만 저장한다 — 파일 수백 개에 한꺼번에 답할 때. 다른 스레드의 답은 끝날 때까지 기다린다."""
    me = threading.get_ident()
    with _lock:
        if me in _batch:
            yield
            return
        box = _batch[me] = [None, False]
        try:
            yield
        finally:
            del _batch[me]
            if box[1]:
                save(box[0])


def load() -> dict:
    """답 기록 전체. 파일이 없을 때만 빈 기록이고, 지금 읽을 수 없으면 CannotRead. 깨졌으면 이름을 바꿔 두고 새로 시작한다."""
    box = _batch.get(threading.get_ident())
    if box is None:
        return _read()
    if box[0] is None:
        box[0] = _read()
    return {k: v[:] if type(v) is list else v for k, v in box[0].items()}      # 고치기 전 기록(snapshot)이 함께 바뀌지 않게


def _read() -> dict:
    p = _path()
    try:
        raw = patiently(read_bytes, p)
    except FileNotFoundError:
        return _empty()
    except OSError as e:
        log.warning("답 기록을 읽지 못함 (%s)", type(e).__name__)
        raise CannotRead("답 기록(오탐·맞음·조치 이력)을 지금 읽을 수 없습니다. 다른 프로그램이 잡고 있을 수 있으니 잠시 뒤 다시 하세요")
    try:
        d = json.loads(raw)
        d.update({k: d.get(k) or v for k, v in _empty().items()})
        return d
    except (ValueError, AttributeError, TypeError):
        kept = f"{p}.{time.strftime('%Y%m%d-%H%M%S')}.broken"
        patiently(os.replace, p, kept)
        log.error("답 기록 파일이 깨져 새로 시작함 — 깨진 파일은 %s 로 남겨 둠", os.path.basename(kept))
        return _empty()


def _peek() -> dict:
    """보여 주기·검사용: 지금 읽을 수 없으면 빈 기록으로 본다. 이 값으로 저장하지 않는다."""
    try:
        return load()
    except (CannotRead, OSError):
        return _empty()


def save(d: dict):
    box = _batch.get(threading.get_ident())
    if box is not None:
        box[:] = d, True
        return
    from .settings import write_private
    write_private(_path(), json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"))   # 600, 원자적 (D-123 ⑤)


KEY_HEAD = b"PI-SCAN KEY 2\n"       # account.key: 이 뒤에 [길이 4바이트][Windows 계정으로 잠근 비밀키]


def _read_plain_key(p: str) -> bytes:
    """잠그지 않은 비밀키(local.key: 0.5.49까지, 그리고 계정으로 잠글 수 없는 곳). 없거나 다른 쪽이 아직 쓰는 중이면 b""."""
    try:
        with open(p, "rb") as fh:
            k = fh.read()
    except OSError:
        return b""
    return k if len(k) >= 32 else b""


def _read_locked_key(p: str) -> bytes:
    """잠근 비밀키(account.key). 없거나 다른 쪽이 아직 쓰는 중이면 b"". 이 계정으로 열 수 없으면 CannotUnlock."""
    try:
        with open(p, "rb") as fh:
            raw = fh.read()
    except OSError:
        return b""
    n = len(KEY_HEAD) + 4
    if not raw.startswith(KEY_HEAD[:len(raw)]):
        raise winlock.CannotUnlock("비밀키 파일이 깨짐")
    if len(raw) < n or len(raw) - n < int.from_bytes(raw[n - 4:n], "little"):
        return b""
    return winlock.unprotect(raw[n:])


def _locked_key(k: bytes) -> bytes:
    blob = winlock.protect(k)
    return KEY_HEAD + len(blob).to_bytes(4, "little") + blob


def local_key() -> bytes:
    """값 지문(HMAC)용 비밀키 — 이 PC에만 있고, Windows 에서는 지금 로그인한 계정으로만 열린다 (D-240)."""
    locked, plain = (os.path.join(data_dir(), n) for n in ("account.key", "local.key"))
    can = winlock.available()
    try:
        k = _read_locked_key(locked)
    except winlock.CannotUnlock:
        if winlock.off_for_now() or not _set_aside_lost_key(locked):
            # 이번 실행에서만 계정 잠금을 쓸 수 없는 것일 수 있어(암호 없이 도는 예약 작업) 파일은 건드리지 않는다
            winlock.warn_once("비밀키를 열 수 없어 이번 실행에서만 쓸 비밀키를 만듦 — 답 기록은 적용되지 않고 새로 적지도 않음")
            return _spare_key()
        k = b""
    if not can:
        return _read_plain_key(plain) or _new_key(plain, False)
    if not k:
        k = _read_plain_key(plain)
        if k and not os.path.exists(locked):
            # 예전 비밀키를 이어 쓴다. 잠근 파일을 다 만든 뒤에야 예전 파일을 지우므로 그 사이에 꺼지거나 둘을 함께 켜도 키는 하나다
            from .settings import write_private
            try:
                write_private(locked, _locked_key(k))
            except OSError as e:
                log.warning("비밀키를 Windows 계정으로 잠그지 못해 그대로 둠 (%s)", type(e).__name__)
                return k
            log.info("예전 비밀키를 Windows 계정으로 잠금")
        else:
            k = _new_key(locked, True)
    if os.path.exists(plain):
        from .extractors.archive import _shred
        _shred(plain)
    return k


def _new_key(p: str, locked: bool) -> bytes:
    os.makedirs(data_dir(), mode=0o700, exist_ok=True)
    read = _read_locked_key if locked else _read_plain_key
    k = secrets.token_bytes(32)
    data = _locked_key(k) if locked else k
    # 처음 실행이 겹쳐도 키는 하나: '없을 때만 만들기'(O_EXCL) — 먼저 만든 쪽 키를 모두 씀 (D-123 ⑤). 처음부터 600
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        for _ in range(250):                        # 다른 쪽이 쓰는 중 — 다 쓸 때까지 (최대 약 5초)
            got = read(p)
            if got:
                return got
            time.sleep(0.02)
        from .settings import write_private        # 쓰다 끊겨 덜 적힌 키만 남은 경우(드묾) — 새로 만들어 바꿔 끼움
        write_private(p, data)
        return read(p)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    return k


@functools.lru_cache(maxsize=1)
def _spare_key() -> bytes:
    return secrets.token_bytes(32)


NO_LOCK_NOW = "이번 실행에서는 Windows 계정으로 잠가 둔 비밀키를 열 수 없어 답을 적을 수 없습니다. Windows에 로그인한 상태에서 PI-Scan을 다시 켠 뒤 하세요"


def _answer_key() -> bytes:
    """답을 적을 때의 비밀키. 이번 실행에서만 쓰는 비밀키로 적으면 다음부터 맞지 않는데 적용 중으로 보이므로, 적지 않고 알린다 (D-250)."""
    k = local_key()
    if k == _spare_key():
        raise ActionError(NO_LOCK_NOW)
    return k


def _set_aside_lost_key(p: str) -> bool:
    """이 계정으로 열 수 없는 비밀키(다른 PC·계정에서 옮겨 온 폴더, 관리자가 암호를 초기화한 계정)는 지우지 않고 이름만 바꿔 둔다.
    그 열쇠로 만든 지문은 다시 맞춰 볼 수 없으므로 그때까지 적은 답에 dead 표시를 남긴다 — 목록에서 '적용 안 됨'으로 보인다."""
    with _lock:
        try:
            d = load()                               # 먼저 — 표시를 남길 수 없으면 비밀키도 그대로 둔다
        except (OSError, CannotRead):
            return False
        try:
            os.replace(p, f"{p}.{time.strftime('%Y%m%d-%H%M%S')}.lost")
        except FileNotFoundError:
            return True                              # 함께 켠 다른 쪽이 먼저 바꿈
        except OSError:
            return False
        lost = [x for k in _RULE_KINDS for x in d[k] if not x.get("dead") and not _plain_print(x)]
        for x in lost:
            x["dead"] = True
        if lost:
            save(d)
    log.warning("비밀키를 이 Windows 계정으로 열 수 없어 새로 만듦 — 전에 적은 답 %d개는 적용되지 않음", len(lost))
    return True


def lost_rules() -> int:
    """비밀키가 바뀌어 적용되지 않는 답(오탐·맞음·보관 근거) 수."""
    local_key()
    d = _peek()
    return sum(1 for k in _RULE_KINDS if k != "no_locations" for x in d[k] if x.get("dead"))


_NON_DIGIT = re.compile(r"\D+")
_WS_RE = re.compile(r"\s+")
_TEXT_HASH_TYPES = frozenset(("email", "name", "address", "password", "passport", "other_id", "mac", "ip"))
_HMAC_STATES: dict[bytes, tuple] = {}


def _hmac_pair(key: bytes) -> tuple:
    pair = _HMAC_STATES.get(key)
    if pair is None:
        k = hashlib.sha256(key).digest() if len(key) > 64 else key
        k = k.ljust(64, b"\x00")
        inner = hashlib.sha256(bytes(b ^ 0x36 for b in k))
        outer = hashlib.sha256(bytes(b ^ 0x5C for b in k))
        if len(_HMAC_STATES) > 16:
            _HMAC_STATES.clear()
        pair = _HMAC_STATES[key] = (inner, outer)
    return pair


def value_hash(key: bytes, type_id: str, value: str) -> str:
    """원문 대신 저장하는 지문. 숫자형 항목은 숫자만, 그 밖은 공백 제거·소문자로 맞춘 뒤 계산 (D-132: HMAC 상태 재사용)."""
    if type_id not in _TEXT_HASH_TYPES:
        v = value if (value.isascii() and value.isdigit()) else _NON_DIGIT.sub("", value)
    else:
        v = (value if (" " not in value and "\t" not in value and "\n" not in value and "\r" not in value)
             else _WS_RE.sub("", value)).lower()
    inner, outer = _hmac_pair(key)
    ih = inner.copy()
    ih.update(f"{type_id}:{v}".encode("utf-8"))
    oh = outer.copy()
    oh.update(ih.digest())
    return oh.hexdigest()[:40]


def file_mac(key: bytes, sha: str) -> str:
    """답 기록에 적는 파일 지문: 내용의 SHA-256 을 비밀키로 한 번 더 계산한 40자. SHA-256(64자)을 그대로 적으면 내용이 거의 알려진
    작은 파일은 가린 자리를 하나씩 넣어 보아 원래 값을 맞힐 수 있다 (D-250)."""
    return hmac.new(key, b"file:" + sha.encode(), hashlib.sha256).hexdigest()[:40]


def _plain_print(x: dict) -> bool:
    """예전 판(0.5.49까지와 그 뒤 개발판)이 비밀키 없이 적은 파일 지문인가."""
    return len(x.get("sha") or "") == 64


def _upgrade(d: dict, key: bytes) -> bool:
    """예전 판이 적은 파일 지문을 비밀키를 거친 것으로 바꾼다 — 파일을 다시 읽지 않아도 된다. 바꾼 것이 있으면 True."""
    old = [x for k in _FILE_RULES for x in d[k] if _plain_print(x)] if key != _spare_key() else []
    for x in old:
        x["sha"] = file_mac(key, x["sha"])
    return bool(old)


def _begin() -> dict:
    """답 기록을 고치려고 연다 (_lock 안에서 부르고, 고친 뒤 save)."""
    key = local_key()
    d = load()
    _upgrade(d, key)
    return d


def current(strict: bool = False) -> dict:
    """검사·보여 주기용 답 기록. 예전 판이 적은 파일 지문은 이때 바꿔 저장한다 (켤 때도 한 번 부름).
    지금 읽을 수 없으면 빈 기록 — strict 면 CannotRead."""
    key = local_key()                                # 먼저 — 비밀키가 바뀌면 그때까지 적은 답에 dead 표시가 붙는다
    with _lock:
        d = load() if strict else _peek()
        if _upgrade(d, key):
            try:
                save(d)
                log.info("답 기록의 파일 지문을 비밀키를 거친 것으로 바꿈")
            except OSError as e:
                log.warning("답 기록의 파일 지문을 바꿔 저장하지 못함 (%s)", type(e).__name__)
        return d


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(long_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


_sha_last: tuple = ()


def _rule_sha(path: str) -> str:
    """검토 규칙용 파일 지문: 바로 앞과 같은 파일(크기·고친 때가 같음)이면 다시 계산하지 않음 — 연속 검토에서 건마다 큰 파일을 읽지 않게 (D-201)."""
    global _sha_last
    st = os.stat(long_path(path))
    key = (path, st.st_size, st.st_mtime_ns)
    last = _sha_last
    if not last or last[0] != key:
        last = _sha_last = (key, file_sha256(path))
    return last[1]


def file_print(path: str) -> str:
    """이 파일의 답 기록용 지문."""
    return file_mac(local_key(), _rule_sha(path))


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return ""


def _tname(type_id: str) -> str:
    try:
        from .detectors import TYPE_NAMES
        return TYPE_NAMES.get(type_id, type_id)
    except Exception:
        return type_id


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _history(d: dict, action: str, path: str = "", result: str = "완료", detail: str = "", of: tuple = None):
    """of: 어느 파일에 대한 답인지 (크기, 파일 지문) — 완전 삭제할 때 다른 경로로 적힌 같은 파일의 이력도 찾는다 (D-250)."""
    d["history"].append({"at": _now(), "user": _user(), "action": action, "label": ACTION_LABEL.get(action, action),
                         "path": path, "result": result, "detail": detail, **({"size": of[0], "sha": of[1]} if of and of[1] else {})})
    if len(d["history"]) > 20000:
        d["history"] = d["history"][-20000:]


# ------------------------------------------------------------------ 검사기에 넘길 예외 묶음
def exceptions_for_scan() -> dict:
    """답 기록을 지금 읽을 수 없으면 CannotRead — 답이 없다고 보면 앞에서 한 답이 결과에서 말없이 사라진다 (D-264)."""
    d = current(strict=True)

    def rows(kind, *more):
        return [{**{k: x[k] for k in ("sha", "size", *more)}, **({"vh": x["vh"]} if x.get("vh") else {}), "reason": x.get("reason", "")}
                for x in d[kind] if not x.get("dead")]
    values, ok_values = ({v["hash"]: v.get("reason", "") for v in d[k] if not v.get("dead")} for k in ("values", "ok_values"))
    types: dict = {}
    for k in ("values", "ok_values"):
        for v in d[k]:
            if not v.get("dead"):
                types.setdefault(v.get("type_id") or "", []).append((k, v["hash"]))
    return {
        "key": local_key().hex(),
        "values": values,
        "vals": hashlib.sha256(json.dumps([sorted(values.items()), sorted(ok_values.items())]).encode()).hexdigest() if values or ok_values else "",
        "by": {t: hashlib.sha256(json.dumps(sorted(L)).encode()).hexdigest() for t, L in types.items()},      # 항목마다 — 줄로 다 적지 못한 파일을 다시 읽을지 정함 (D-264)
        "locations": rows("locations", "type_id", "location"),
        "files": rows("files", "status"),
        # 사람 검토 '개인정보 맞음' (D-84): 값 지문 / 파일(크기+지문)·항목·위치 / 파일 전체
        "ok_values": ok_values,
        "ok_locations": rows("ok_locations", "type_id", "location"),
        "ok_files": rows("ok_files"),
        # 이 파일의 이 항목 모두 오탐·맞음 (D-127): 위치마다 적지 않고 규칙 한 줄 — 상세 상한 뒤의 검출까지 적용
        "file_types": rows("file_types", "type_id"),
        "ok_file_types": rows("ok_file_types", "type_id"),
        "file_cols": rows("file_cols", "type_id", "col"),
        "ok_file_cols": rows("ok_file_cols", "type_id", "col"),
        "no_locations": rows("no_locations", "type_id", "location"),
    }


# ------------------------------------------------------------------ 검사한 그 파일인지 확인 (D-228)
class ScannedChanged(ActionError):
    """검사한 뒤 파일이 바뀜(또는 그대로인지 알 수 없음) — 보지 않은 내용을 지우거나 예외·검토 판단으로 적지 않는다."""
    result = "보류"


def scan_mark(result: dict) -> dict:
    """검사 결과 하나에 적힌 '검사한 때의 크기·고친 시각'. 아래 조치·판단 함수에 seen 으로 넘긴다."""
    return {"size": result.get("size"), "mtime_ns": result.get("mtime_ns")}


def check_seen(path: str, seen: dict | None, st=None):
    """지금 파일이 검사한 그 파일인지. 다르면 ScannedChanged. seen 이 None 이면 확인하지 않음(검사 결과 없이 부르는 곳).
    st: 이미 연 손잡이의 os.fstat 값(없으면 경로로 확인). 판단 기준은 '바뀌지 않은 파일은 지난 결과 다시 쓰기'(D-60)와 같다."""
    if seen is None:
        return
    if seen.get("mtime_ns") is None:                 # 0 은 '없음'이 아니라 1970-01-01 로 적힌 파일 (D-262)
        raise ScannedChanged("검사한 때의 파일 정보가 없어 그대로인지 알 수 없습니다. 다시 검사해 결과를 확인한 뒤 하세요")
    st = st or os.stat(long_path(path))
    if (seen.get("size"), seen["mtime_ns"]) != (st.st_size, st.st_mtime_ns):
        raise ScannedChanged("검사한 뒤에 파일이 바뀌었습니다. 다시 검사해 결과를 확인한 뒤 하세요")


def _seen_sha(path: str, seen: dict | None, sha_of=None) -> tuple:
    """판단을 적을 파일의 (크기, 파일 지문). 지문을 재기 전과 잰 뒤에 모두 확인해, 그 사이 바뀐 내용에도 적지 않는다."""
    key = _answer_key()
    check_seen(path, seen)
    size = os.path.getsize(long_path(path))
    sha = (sha_of or _rule_sha)(path)
    check_seen(path, seen)
    return size, file_mac(key, sha)


# ------------------------------------------------------------------ 예외 등록·해제
def mark_file(path: str, status: str, reason: str = "", seen: dict = None) -> dict:
    if status not in FILE_STATUS_LABEL:
        raise ValueError(status)
    size, sha = _seen_sha(path, seen, file_sha256)
    with _lock:
        d = _begin()
        d["files"] = [x for x in d["files"] if x["sha"] != sha]
        d["files"].append({"sha": sha, "size": size, "path": path, "status": status, "reason": reason,
                           "at": _now(), "user": _user()})
        _history(d, status, path, detail=reason, of=(size, sha))
        save(d)
    return {"ok": True}


def _loc_detail(type_id, items, reason):
    """조치 이력 한 줄: 한 곳이면 '항목 가린값 (위치)', 여러 곳이면 '항목 가린값 N곳 (첫 위치 등)'."""
    masked, loc = items[0][1], items[0][0]
    what = f"{_tname(type_id)} {masked} " + (f"({loc})" if len(items) == 1 else f"{len(items)}곳 ({loc} 등)")
    return what + (f" — {reason}" if reason else "")


_LOC_KINDS = {"fp": "locations", "ok": "ok_locations", "": "no_locations"}


def answer_locations(path: str, items: list, verdict: str | None, reason: str = "", seen: dict = None) -> dict:
    """이 파일의 여러 자리에 같은 답을 적는다: fp 오탐 / ok 개인정보 맞음 / 빈 글자 답하지 않은 것으로 (D-84·D-127·D-257).
    None 이면 그 자리의 그 값에 한 답을 지우기만 한다 — 빈 글자는 열·항목의 넓은 답이 걸리지 않게 '답하지 않음'을 적어 두는 것.
    items: [(type_id, location, masked[, vh]), ...]. 값 지문(vh)이 있으면 그 자리의 그 값에만 걸린다 — 한 문단에 이름이 여럿이면
    자리만으로는 가를 수 없다. 없으면 그 자리의 그 항목 모두. 같은 자리의 다른 답은 지운다(판단을 바꿈).
    원본 지문 계산·저장·이력은 한 번."""
    if not items:
        return {"ok": True}
    kind = _LOC_KINDS[verdict] if verdict is not None else None
    size, sha = _seen_sha(path, seen)
    want = {(t, loc, vh[0] if vh else ""): masked for t, loc, masked, *vh in items}
    with _lock:
        d = _begin()
        have = set()
        for k in _LOC_KINDS.values():
            keep = []
            for x in d[k]:
                at = (x["type_id"], x["location"], x.get("vh", "")) if x["sha"] == sha else None
                if at in want and k == kind:
                    have.add(at)
                elif at in want or (at and k != kind and (*at[:2], "") in want):
                    continue
                keep.append(x)
            d[k] = keep
        if kind:
            d[kind] += [{"sha": sha, "size": size, "path": path, "type_id": t, "location": loc, **({"vh": vh} if vh else {}),
                         "masked": masked, "reason": reason, "at": _now(), "user": _user()}
                        for (t, loc, vh), masked in want.items() if (t, loc, vh) not in have]
        by_type: dict = {}
        for t, loc, m, *_ in items:
            by_type.setdefault(t, []).append((loc, m))
        for t, its in by_type.items():
            _history(d, {"fp": "fp_location", "ok": "ok_location"}.get(verdict, "no_location"), path, detail=_loc_detail(t, its, reason),
                     of=(size, sha))
        save(d)
    return {"ok": True}


def mark_locations(path: str, items: list, reason: str = "", seen: dict = None) -> dict:
    return answer_locations(path, items, "fp", reason, seen)


def mark_location(path: str, type_id: str, location: str, masked: str, reason: str = "", seen: dict = None) -> dict:
    return mark_locations(path, [(type_id, location, masked)], reason, seen)


def _file_type_rule(path: str, type_id: str, reason: str, kind: str, seen: dict = None) -> dict:
    """이 파일(크기+SHA)의 이 항목 모두 오탐(kind=file_types) 또는 맞음(ok_file_types) — 규칙 한 줄 (D-127 N-1).
    반대 판단(같은 파일·항목의 규칙, 그 항목의 위치 단위 반대 판단)은 지운다. 파일 내용이 바뀌면 맞지 않아 자동으로 풀린다."""
    other = "ok_file_types" if kind == "file_types" else "file_types"
    other_loc = "ok_locations" if kind == "file_types" else "locations"
    size, sha = _seen_sha(path, seen)
    same = lambda x: x["sha"] == sha and x["type_id"] == type_id      # noqa: E731
    with _lock:
        d = _begin()
        d[other] = [x for x in d[other] if not same(x)]
        for k in (other_loc, "no_locations"):
            d[k] = [x for x in d[k] if not same(x)]
        other_col = "ok_file_cols" if kind == "file_types" else "file_cols"
        d[other_col] = [x for x in d[other_col] if not same(x)]
        d[kind] = [x for x in d[kind] if not same(x)]
        d[kind].append({"sha": sha, "size": size, "path": path, "type_id": type_id, "reason": reason,
                        "at": _now(), "user": _user()})
        _history(d, "fp_file_type" if kind == "file_types" else "ok_file_type", path,
                 detail=f"{_tname(type_id)} 모두" + (f" — {reason}" if reason else ""), of=(size, sha))
        save(d)
    return {"ok": True}


def mark_file_type(path: str, type_id: str, reason: str = "", seen: dict = None) -> dict:
    return _file_type_rule(path, type_id, reason, "file_types", seen)


def confirm_file_type(path: str, type_id: str, reason: str = "", seen: dict = None) -> dict:
    return _file_type_rule(path, type_id, reason, "ok_file_types", seen)


def _file_col_rule(path: str, type_id: str, col: str, reason: str, kind: str, seen: dict = None) -> dict:
    """이 파일(크기+SHA)의 이 열에서 이 항목으로 검출된 것 모두 오탐(file_cols) 또는 맞음(ok_file_cols) — 규칙 한 줄 (D-201).
    같은 열의 반대 판단(열·위치 단위)은 지운다. 다른 열·다른 항목은 그대로."""
    if not col:
        raise ValueError("열을 알 수 없는 위치")
    other = "ok_file_cols" if kind == "file_cols" else "file_cols"
    other_loc = "ok_locations" if kind == "file_cols" else "locations"
    size, sha = _seen_sha(path, seen)
    same = lambda x: x["sha"] == sha and x["type_id"] == type_id      # noqa: E731
    with _lock:
        d = _begin()
        for k in (kind, other):
            d[k] = [x for x in d[k] if not (same(x) and x["col"] == col)]
        for k in (other_loc, "no_locations"):
            d[k] = [x for x in d[k] if not (same(x) and col_key(x["location"]) == col)]
        d[kind].append({"sha": sha, "size": size, "path": path, "type_id": type_id, "col": col, "reason": reason,
                        "at": _now(), "user": _user()})
        _history(d, "fp_file_col" if kind == "file_cols" else "ok_file_col", path,
                 detail=f"{_tname(type_id)} — {col} 모두" + (f" — {reason}" if reason else ""), of=(size, sha))
        save(d)
    return {"ok": True}


def mark_file_col(path: str, type_id: str, col: str, reason: str = "", seen: dict = None) -> dict:
    return _file_col_rule(path, type_id, col, reason, "file_cols", seen)


def confirm_file_col(path: str, type_id: str, col: str, reason: str = "", seen: dict = None) -> dict:
    return _file_col_rule(path, type_id, col, reason, "ok_file_cols", seen)


# ------------------------------------------------------------------ 되돌리기 (D-201)
_RULE_KINDS = ("files", "locations", "values", "ok_files", "ok_locations", "ok_values", "file_types", "ok_file_types",
               "file_cols", "ok_file_cols", "no_locations")


def snapshot() -> dict:
    d = _begin()
    return {k: d[k] for k in _RULE_KINDS}


def changes(before: dict) -> dict:
    """before 이후 더해진·지워진 규칙. 되돌릴 때 이것만 거꾸로 하므로 그 사이의 다른 판단은 건드리지 않는다."""
    now, out = snapshot(), {}
    for k in _RULE_KINDS:
        b, n = {json.dumps(x, sort_keys=True) for x in before[k]}, {json.dumps(x, sort_keys=True) for x in now[k]}
        if b != n:
            out[k] = ([x for x in now[k] if json.dumps(x, sort_keys=True) not in b],
                      [x for x in before[k] if json.dumps(x, sort_keys=True) not in n])
    return out


def revert(ch: dict, path: str, label: str) -> dict:
    with _lock:
        d = _begin()
        for k, (added, gone) in ch.items():
            d[k] = [x for x in d[k] if x not in added]
            d[k] += [x for x in gone if x not in d[k]]
        of = next(((x["size"], x["sha"]) for added, gone in ch.values() for x in added + gone if x.get("sha")), None)
        _history(d, "undo", path, detail=label, of=of)
        save(d)
    return {"ok": True}


def mark_value(vh: str, type_id: str, masked: str, path: str = "", reason: str = "") -> dict:
    if not vh:
        raise ValueError("지문 없음")
    _answer_key()
    with _lock:
        d = load()
        d["ok_values"] = [x for x in d["ok_values"] if x["hash"] != vh]
        for k in ("ok_locations", "no_locations"):               # 이 값에 자리마다 한 다른 답도 새 답으로 (D-257)
            d[k] = [x for x in d[k] if x.get("vh") != vh]
        if not any(x["hash"] == vh for x in d["values"]):
            d["values"].append({"hash": vh, "type_id": type_id, "masked": masked, "reason": reason, "at": _now(),
                                "user": _user(), "first_path": path})
        _history(d, "fp_value", path, detail=f"{_tname(type_id)} {masked}" + (f" — {reason}" if reason else ""))
        save(d)
    return {"ok": True}


def confirm_locations(path: str, items: list, reason: str = "", seen: dict = None) -> dict:
    return answer_locations(path, items, "ok", reason, seen)


def confirm_location(path: str, type_id: str, location: str, masked: str, reason: str = "", seen: dict = None) -> dict:
    """사람 검토: 이 파일·이 위치의 검출은 개인정보가 맞음. 같은 자리의 '오탐(이 위치)'은 지운다(판단을 바꿈)."""
    return confirm_locations(path, [(type_id, location, masked)], reason, seen)


def confirm_value(vh: str, type_id: str, masked: str, path: str = "", reason: str = "") -> dict:
    """사람 검토: 이 값은 어디서 나와도 개인정보가 맞음. 같은 값의 '오탐(항상 제외)'은 지운다."""
    if not vh:
        raise ValueError("지문 없음")
    _answer_key()
    with _lock:
        d = load()
        d["values"] = [x for x in d["values"] if x["hash"] != vh]
        for k in ("locations", "no_locations"):
            d[k] = [x for x in d[k] if x.get("vh") != vh]
        if not any(x["hash"] == vh for x in d["ok_values"]):
            d["ok_values"].append({"hash": vh, "type_id": type_id, "masked": masked, "reason": reason, "at": _now(),
                                   "user": _user(), "first_path": path})
        _history(d, "ok_value", path, detail=f"{_tname(type_id)} {masked}" + (f" — {reason}" if reason else ""))
        save(d)
    return {"ok": True}


def confirm_file(path: str, reason: str = "", seen: dict = None) -> dict:
    """사람 검토: 이 파일의 검출(오탐 처리한 것 빼고)은 모두 개인정보가 맞음. 파일 내용이 바뀌면 풀린다(크기+SHA)."""
    size, sha = _seen_sha(path, seen, file_sha256)
    with _lock:
        d = _begin()
        d["ok_files"] = [x for x in d["ok_files"] if x["sha"] != sha]
        d["ok_files"].append({"sha": sha, "size": size, "path": path, "reason": reason, "at": _now(), "user": _user()})
        _history(d, "ok_file", path, detail=reason, of=(size, sha))
        save(d)
    return {"ok": True}


def remove_exception(kind: str, ident: str, vh: str = None) -> dict:
    """kind: files(sha) / locations(sha|type|location) / values(hash) / file_types(sha|type) — ok_ 붙은 것도 같음.
    vh: 위치 단위에서 그 자리의 그 값에 한 답만 (None 이면 그 자리의 답 모두)"""
    with _lock:
        d = _begin()
        before = len(d[kind])
        if kind in ("files", "ok_files"):
            gone = [x for x in d[kind] if x["sha"] == ident]
            d[kind] = [x for x in d[kind] if x["sha"] != ident]
        elif kind in ("values", "ok_values"):
            gone = [x for x in d[kind] if x["hash"] == ident]
            d[kind] = [x for x in d[kind] if x["hash"] != ident]
        elif kind in ("file_cols", "ok_file_cols"):
            sha, type_id, col = ident.split("|", 2)
            hit = lambda x: x["sha"] == sha and x["type_id"] == type_id and x["col"] == col          # noqa: E731
            gone = [x for x in d[kind] if hit(x)]
            d[kind] = [x for x in d[kind] if not hit(x)]
        elif kind in ("file_types", "ok_file_types"):
            sha, type_id = ident.split("|", 1)
            gone = [x for x in d[kind] if x["sha"] == sha and x["type_id"] == type_id]
            d[kind] = [x for x in d[kind] if not (x["sha"] == sha and x["type_id"] == type_id)]
        else:
            sha, type_id, location = ident.split("|", 2)
            match = lambda x: (x["sha"] == sha and x["type_id"] == type_id and x["location"] == location  # noqa: E731
                               and (vh is None or x.get("vh", "") == vh))
            gone = [x for x in d[kind] if match(x)]
            d[kind] = [x for x in d[kind] if not match(x)]
        ok_kind = kind.startswith("ok_")
        for g in gone:
            what = (f"{_tname(g['type_id'])} " + (g.get("masked") or (f"— {g['col']} 모두" if g.get("col") else "모두")) if g.get("type_id")
                    else ("파일 전체" if ok_kind else FILE_STATUS_LABEL.get(g.get("status", ""), "")))
            _history(d, "unconfirm" if ok_kind else "unexcept", g.get("path") or g.get("first_path", ""),
                     detail=f"{what} " + ("'개인정보 맞음' 확인을 취소" if ok_kind else "예외를 해제"), of=(g.get("size"), g.get("sha")))
        save(d)
        return {"ok": True, "removed": before - len(d[kind])}


# ------------------------------------------------------------------ 완전 삭제한 파일의 기록 지우기 (D-240)
_FILE_RULES = tuple(k for k in _RULE_KINDS if k not in ("values", "ok_values"))
_SHOWS_VALUE = {"fp_location", "ok_location", "no_location", "fp_value", "ok_value", "unexcept", "unconfirm", "undo"}   # 이력에 가린 값을 적는 것
WIPED_NOTE = "(파일을 완전 삭제할 때 가린 값과 위치를 지움)"


SAME_SIZE_READ = 200 << 20      # 남은 파일과 내용이 같은지 볼 때 읽는 양의 한도 (넘으면 같다고 보고 기록을 둔다)


def _of_file(d: dict) -> list:
    """어느 파일에 대한 것인지 적힌 줄 모두: 맞음·오탐 기록과 조치 이력."""
    return [x for k in _FILE_RULES for x in d[k]] + [h for h in d["history"] if h.get("sha")]


def _mark_of(x: dict) -> tuple:
    return x.get("size"), x.get("sha")


def file_marks(paths) -> dict:
    """{경로: (크기, 파일 지문)} — 답하거나 조치한 기록이 있는 파일만. 지우기 전에 부른다. 크기가 같은 기록이 없는 파일은 읽지 않는다."""
    d, key = current(), local_key()
    known = {_mark_of(x) for x in _of_file(d)}
    sizes, out = {n for n, _ in known}, {}
    for p in paths:
        try:
            n = os.path.getsize(long_path(p))
            m = (n, file_mac(key, _rule_sha(p))) if n in sizes else None
            if m in known:
                out[p] = m
        except OSError:
            pass                                     # 지우는 쪽에서 사유와 함께 알림
    return out


def _still_there(marks: set, left) -> dict:
    """marks 가운데 같은 내용의 파일이 아직 남아 있는 것 → 그 경로. left: 남은 파일의 (경로, 크기). 크기가 같은 것만 읽어 비교한다.
    읽지 못하거나 읽는 양의 한도를 넘어 같을 수도 있다고 본 것은 경로를 비워 둔다."""
    same, budget, key = {}, SAME_SIZE_READ, local_key()
    for p, n in left:
        of_size = {m for m in marks if m not in same and m[0] == n}
        if not of_size:
            continue
        budget -= n
        try:
            hit = {} if budget < 0 else {(n, file_mac(key, _rule_sha(p))): p}
        except FileNotFoundError:
            continue
        except OSError:
            hit = {}
        same.update({m: hit[m] for m in of_size if m in hit} if hit else dict.fromkeys(of_size, ""))
    return same


def _other_places(d: dict, marks: set, paths: set, online: set) -> tuple:
    """지운 파일과 내용이 같은 파일이 전에 있던 다른 위치 — 이번 결과에 없는 폴더의 원본은 여기서만 안다 (D-250).
    돌려주는 것: (지금 확인할 수 없어 남아 있다고 보는 것 {지문: 경로}, 확인할 것 [(경로, 크기)]).
    online: 네트워크 위치에서 지운 것의 지문 — 이것만 네트워크에 물어본다. 연결이 끊긴 서버는 대답을 오래 기다리게 되므로."""
    unsure, look = {}, []
    for p, m in {(x["path"], _mark_of(x)) for x in _of_file(d) if x.get("path") and x["path"] not in paths and _mark_of(x) in marks}:
        try:
            if (is_network_path(p) and m not in online) or not os.path.exists(os.path.splitdrive(p)[0] + os.sep):
                unsure[m] = p                        # 빼 둔 이동식 디스크, 연결하지 않은 네트워크 드라이브
            else:
                look.append((p, os.path.getsize(long_path(p))))
        except (FileNotFoundError, NotADirectoryError):
            pass                                     # 그 뒤에 없어진 파일
        except OSError:
            unsure[m] = p
    return unsure, look


def forget_wiped(paths, marks: dict, left=()) -> set:
    """완전 삭제한 파일의 흔적을 지운다: 그 파일에만 걸린 맞음·오탐 기록(가린 값·위치)과 조치 이력에 적힌 가린 값. 돌려주는 것: 지운 지문.
    같은 내용의 파일이 결과(left)나 전에 답한 다른 위치에 남아 있으면 그 기록은 둔다 — 지우면 남은 파일을 다시 물어야 한다.
    '항상 제외'·'어디서나 맞음'은 파일이 아니라 값에 대한 규칙이라 두고, 조치 이력은 언제 누가 무엇을 했는지만 남긴다.
    이력은 같은 파일을 다른 경로로 적은 것도 지운다(연결한 드라이브와 \\서버 경로). 그 경로에 지금 파일이 있으면 다른 파일이므로 둔다."""
    paths, gone, changed = set(paths), {marks[p] for p in paths if p in marks}, False

    def mine(x):
        return _mark_of(x) in gone or x.get("path") in paths

    d = _begin()
    about = {_mark_of(x) for x in _of_file(d) if mine(x)}
    unsure, look = _other_places(d, about, paths, {marks[p] for p in paths if p in marks and is_network_path(p)})
    stay = {**unsure, **_still_there(about - set(unsure), list(left) + look)}
    there, same_file = {p for p, _ in look}, set(paths)
    with _lock:
        d = _begin()
        for k in _FILE_RULES:
            keep = [x for x in d[k] if not mine(x) or _mark_of(x) in stay]
            if len(keep) < len(d[k]):
                changed = True
                same_file |= {x.get("path") for x in d[k] if mine(x) and _mark_of(x) not in stay} - there
            d[k] = keep
            for x in keep:
                if x.get("path") in paths and stay[_mark_of(x)]:       # 남은 파일의 경로로 바꿔 적음
                    x["path"], changed = stay[_mark_of(x)], True
        for h in d["history"]:
            if h.get("action") in _SHOWS_VALUE and h.get("detail") != WIPED_NOTE and \
                    (h.get("path") in same_file or (_mark_of(h) in gone and _mark_of(h) not in stay and h.get("path") not in there)):
                h["detail"], changed = WIPED_NOTE, True
        for x in d["values"] + d["ok_values"]:
            if x.get("first_path") in paths:
                x["first_path"], changed = "", True
        if changed:
            save(d)
    return gone - set(stay)


def list_exceptions() -> dict:
    d = _begin()
    return {"files": d["files"], "locations": d["locations"],
            "values": [{k: v for k, v in x.items()} for x in d["values"]],
            "ok_files": d["ok_files"], "ok_locations": d["ok_locations"],
            "ok_values": [{k: v for k, v in x.items()} for x in d["ok_values"]],
            "file_types": d["file_types"], "ok_file_types": d["ok_file_types"],
            "file_cols": d["file_cols"], "ok_file_cols": d["ok_file_cols"]}


def history() -> list:
    return _peek()["history"]


def log_action(action: str, path: str, result: str, detail: str = ""):
    if action in ("wipe", "recycle", "encrypt"):             # 연결 폴더로 이어진 곳의 파일이면 어디의 파일을 처리했는지 남긴다 (D-247)
        real = real_place(path)
        detail += (" · " if detail and real else "") + (f"실제 위치: {real}" if real else "")
    with _lock:
        try:
            d = load()
            _history(d, action, path, result, detail)
            save(d)
        except (CannotRead, OSError) as e:           # 조치는 이미 끝났으므로 이력을 못 적었다고 실패로 알리지 않는다
            log.warning("조치 이력을 적지 못함: %s %s (%s)", action, result, type(e).__name__)


# ------------------------------------------------------------------ 삭제
def _check_target(path: str):
    lp = long_path(path)
    if not os.path.isfile(lp):
        raise ActionError("파일을 찾을 수 없습니다")
    if os.path.islink(lp):
        return                                       # 링크는 이름만 지우므로 원본에 쓸 수 있는지는 보지 않는다 (D-249)
    if not os.access(lp, os.W_OK):
        raise ActionError("읽기 전용 파일이라 조치할 수 없습니다 (파일 속성을 확인하세요)")
    try:
        with open(lp, "r+b"):
            pass
    except PermissionError:
        raise ActionError("다른 프로그램이 파일을 열고 있거나 권한이 없습니다. 파일을 닫고 다시 시도하세요")
    except OSError as e:
        raise ActionError(f"파일을 열 수 없습니다 ({e.strerror or e})")


class OriginalChanged(ActionError):
    """암호화(검증) 뒤 원본이 바뀌거나 다른 파일로 바뀜 — 지우지 않는다 (D-123)."""
    result = "보류"


class HalfWiped(ActionError):
    """덮어쓰다가 멈춤 — 내용 일부는 이미 없어졌고 파일은 남아 있다 (D-262)."""
    result = "일부 완료"


def file_mark(st) -> dict:
    """파일 식별 정보: 크기·수정 시각(나노초)·파일 번호(장치·inode, Windows는 파일 색인)."""
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "ino": getattr(st, "st_ino", 0) or 0, "dev": getattr(st, "st_dev", 0) or 0}


def _same_mark(a: dict, b: dict) -> bool:
    if a["size"] != b["size"] or a["mtime_ns"] != b["mtime_ns"]:
        return False
    if a["ino"] and b["ino"] and (a["ino"] != b["ino"] or (a["dev"] and b["dev"] and a["dev"] != b["dev"])):
        return False
    return True


WIPE_PATTERNS = (b"\x00", b"\xff", b"\x00")   # 0·1·0 으로 3회 (국가용 보안요구사항 13장 1.1.3 '0 또는 1로 3회 이상', D-175)


def overwrite_passes(fh, size: int, on_bytes=None, sync=None):
    """파일 처음부터 size 바이트를 WIPE_PATTERNS 차례로 덮어쓰고, 한 번 덮어쓸 때마다 디스크에 반영(sync)한다.
    진행 알림(on_bytes)은 세 번을 합쳐 size 만큼 — 진행 막대의 전체 크기는 그대로."""
    chunk = 1024 * 1024
    k = len(WIPE_PATTERNS)
    for i, pat in enumerate(WIPE_PATTERNS):
        fh.seek(0)
        block = pat * chunk
        left = size
        while left > 0:
            n = fh.write(block[:min(left, chunk)])          # 실제로 쓴 만큼만 셈
            if not n:
                raise OSError("파일에 쓸 수 없음")
            left -= n
            if on_bytes:
                on_bytes(n // k if i < k - 1 else n - (k - 1) * (n // k))
        fh.flush()
        if sync:
            sync()


# ------------------------------------------------------------------ 이름이 지금도 그 파일인지 (D-249)
SWAPPED = "지우는 사이 같은 이름이 다른 파일로 바뀌어 지우지 않았습니다. 다시 검사해 결과를 확인한 뒤 하세요"
SWAPPED_LATE = "원본은 덮어써 지웠지만, 그 사이 같은 이름으로 생긴 다른 파일은 지우지 않았습니다"
SWAPPED_NAME = "고른 이름은 지웠지만, 그 사이 같은 이름으로 생긴 다른 파일은 지우지 않았습니다"


def _same_file(name, opened) -> bool:
    """이름이 가리키는 파일(os.lstat)이 연 그 파일(os.fstat)인지. 파일 번호를 알려 주지 않는 저장 위치면 크기로 견준다.
    장치 번호는 아래 32비트만 본다 — Windows 는 묻는 방법에 따라 32비트나 64비트로 알려 준다."""
    if name.st_ino and opened.st_ino:
        return name.st_ino == opened.st_ino and not (name.st_dev ^ opened.st_dev) & 0xFFFFFFFF
    return name.st_size == opened.st_size


def _moved_same(now, st) -> bool:
    """이름을 바꾼 파일(now)이 바꾸기 전에 본 그 파일(st)인지. Windows 에서는 파일 번호가 달라도 만든 시각까지 같으면 같은 파일로 본다 —
    USB 메모리(FAT32·exFAT)는 더 긴 이름으로 바꾸면 번호가 달라지고, 번호를 지어내는 파일 서버도 있다 (D-262)."""
    return (now.st_size, now.st_mtime_ns) == (st.st_size, st.st_mtime_ns) and (_same_file(now, st) or None is not _made(st) == _made(now))


def _made(st):
    """만든 시각 (Windows 만 — 이름을 바꿔도 그대로). 다른 곳은 None"""
    return getattr(st, "st_birthtime_ns", st.st_ctime_ns) if os.name == "nt" else None


def _put_back(tmp: str, path: str) -> str:
    """지우려고 바꾼 이름을 원래 이름으로 돌려놓는다. 그새 그 이름이 또 생겼으면 덮어쓰지 않고 다른 이름을 준다. 돌려놓은 경로를 돌려준다."""
    back = _unique(path)
    patiently(os.rename, tmp, long_path(back))
    return back


# ------------------------------------------------------------------ 내용을 다른 이름과 함께 쓰는 파일 (D-239)
def shared_with(path: str, st=None) -> dict | None:
    """이 파일의 내용을 고르지 않은 다른 파일도 쓰는지. 그렇다면 덮어쓰지 않는다 — 그 파일까지 비게 된다.
    {"kind": "sym", "n": 1, "names": [원본]} 다른 곳의 원본을 가리키는 링크 /
    {"kind": "hard", "n": 다른 이름 수, "names": [알아낸 다른 이름]} 한 내용에 이름이 여럿(하드 링크) / None 이 이름만의 내용.
    st: 이미 연 손잡이의 os.fstat 값. 이름이 그새 다른 파일로 바뀌었으면 ScannedChanged — 링크였던 이름이 보통 파일로 바뀌면
    손잡이는 고르지 않은 바깥 원본이라, 이름만 보고 '링크 아님'으로 알면 그 원본을 덮어쓴다 (D-249)."""
    lp = long_path(path)
    name = os.lstat(lp)
    if stat.S_ISLNK(name.st_mode):
        return {"kind": "sym", "n": 1, "names": [from_extended(os.path.realpath(lp))]}
    if st is not None and not _same_file(name, st):
        raise ScannedChanged(SWAPPED)
    n = name.st_nlink - 1
    return {"kind": "hard", "n": n, "names": _hard_link_names(path)} if n > 0 else None


def _hard_link_names(path: str) -> list:
    """같은 내용을 쓰는 다른 이름의 전체 경로. Windows 에서만 알 수 있고(네트워크 위치는 안 됨) 모르면 빈 목록."""
    try:
        lp = long_path(path)
        me = from_extended(os.path.realpath(lp))             # 짧은 이름(ABCDEF~1)이나 가상 드라이브로 적힌 경로여도 자기 자신을 세지 않게
        drive, st = os.path.splitdrive(me)[0], os.stat(lp)
        return [n for n in (drive + x for x in _link_names(lp)) if os.path.normcase(n) != os.path.normcase(me) and _is_file(n, st)]
    except Exception:
        return []


def _is_file(path: str, st) -> bool:
    """그 경로에 바로 그 파일이 있는지 — 폴더에 붙인 드라이브나 가상 드라이브에서는 드라이브 글자를 붙인 경로가 다른 파일일 수 있다 (D-249)."""
    try:
        return _same_file(os.stat(long_path(path)), st)
    except OSError:
        return False


def _link_names(lp: str) -> list:
    """한 내용에 붙은 이름 모두 (Windows). 드라이브 글자 없이 '\\폴더\\파일' 로 알려 준다."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FindFirstFileNameW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(w.DWORD), w.LPWSTR]
    k.FindFirstFileNameW.restype = w.HANDLE
    k.FindNextFileNameW.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD), w.LPWSTR]
    k.FindNextFileNameW.restype = w.BOOL
    k.FindClose.argtypes = [w.HANDLE]
    size, out = 32768, []
    buf, n = ctypes.create_unicode_buffer(size), w.DWORD(size)
    h = k.FindFirstFileNameW(lp, 0, ctypes.byref(n), buf)
    if h is None or h == w.HANDLE(-1).value:
        return []
    try:
        while True:
            out.append(buf.value)
            n = w.DWORD(size)
            if not k.FindNextFileNameW(h, ctypes.byref(n), buf):
                return out
    finally:
        k.FindClose(h)


def shared_text(m: dict, did: str = "지움") -> str:
    """조치 이력에 적는 말: 무엇을 하지 않았고 내용이 어디에 남았는지."""
    where = ", ".join(m["names"][:3]) + (" 등" if len(m["names"]) > 3 else "")
    if m["kind"] == "sym":
        return f"다른 곳의 원본을 가리키는 링크라 링크만 {did}. 원본은 그대로 있음: {where}"
    return f"같은 내용을 함께 쓰는 파일이 {m['n']}개 더 있어(하드 링크) 덮어쓰지 않고 이 이름만 {did}. 그 파일은 그대로 있음" + (f": {where}" if where else "")


def links_first(paths, key=lambda p: p) -> list:
    """링크와 그 원본을 함께 골랐을 때 링크부터 — 원본을 먼저 지우면 링크가 가리키는 내용을 확인할 수 없다."""
    return sorted(paths, key=lambda x: not os.path.islink(long_path(key(x))))


def settle_shared(results: list, moved: bool = False) -> list:
    """함께 고른 파일까지 처리해 내용이 남은 곳이 없어졌으면 'shared' 표시를 뺀다. moved: 휴지통으로 옮긴 것(이름 수가 그대로)."""
    ids = [r["id"] for r in results if r.get("id")]
    whole = {r["id"] for r in results if r.get("id") and not r.get("shared")}         # 이 이름만의 내용을 통째로 처리한 것
    for r in results:
        m = r.get("shared")
        if m and (r["id"] in whole or (moved and m["kind"] == "hard" and ids.count(r["id"]) > m["n"])):
            del r["shared"]
    for r in results:
        r.pop("id", None)
    return results


def shared_before(paths) -> list:
    """누르기 전 안내용: 고른 파일마다 shared_with. 함께 쓰는 이름을 모두 골랐으면 내용까지 지워지므로 None."""
    out = []
    for p in paths:
        try:
            st = os.stat(long_path(p))
            m = shared_with(p, st)
            out.append({"id": (st.st_dev, st.st_ino), **({"shared": m} if m else {})})
        except (OSError, ActionError):
            out.append({})
    return [r.get("shared") for r in settle_shared(out, moved=True)]


# ------------------------------------------------------------------ 지우는 도중에 막히거나 꺼질 때 (D-262)
_MARK = re.compile(r"wiping-([0-9a-f]{16})\.json")
BIG_FILE = 8 << 20
_half: dict = {}                # 덮어쓰다가 멈춘 파일의 전체 경로 → 그때의 (크기, 고친 시각). 다시 누르면 '검사한 뒤 바뀜'으로 막지 않는다


def _held(e: OSError) -> bool:
    """다른 프로그램이 그 파일을 잡고 있어 난 오류인지 (Windows). 파일을 열 때는 오류 번호 없이 '접근 거부'로만 알려 준다."""
    return os.name == "nt" and (e.winerror in (32, 33) or (e.winerror is None and isinstance(e, PermissionError)))


def _briefly(fn, *args):
    """백신·색인 프로그램이 잠깐 잡고 있는 파일이면 1초쯤 다시 해 본다. 권한이 없는 것은 기다려도 같으므로 바로 알린다."""
    for wait in (0.05, 0.1, 0.2, 0.3, 0.4):
        try:
            return fn(*args)
        except OSError as e:
            if not _held(e):
                raise
        time.sleep(wait)
    return fn(*args)


def _untouched(e: OSError) -> str:
    """내용을 건드리지 않고 멈췄을 때의 안내"""
    if isinstance(e, FileNotFoundError):
        return "파일을 찾을 수 없습니다"
    if _held(e):
        return "다른 프로그램이 파일을 열고 있어 지우지 못했습니다. 파일은 그대로 있습니다. 그 프로그램을 닫고 다시 하세요"
    if isinstance(e, PermissionError):
        return "이 폴더에서 파일을 지우거나 이름을 바꿀 권한이 없어 지우지 못했습니다. 파일은 그대로 있습니다"
    return f"삭제하지 못했습니다 ({e.strerror or e}). 파일은 그대로 있습니다"


class _Wiping:
    """지우는 중인 파일 하나. 이름을 임의의 것으로 바꾼 뒤 덮어쓰므로 도중에 프로그램이 꺼지면 무슨 파일인지 알 수 없는 것이 남는다.
    그래서 무엇을 지우던 중인지 데이터 폴더에 적어 두었다가 다음에 켤 때 마저 지운다 (finish_wipes)."""

    def __init__(self, info: dict, key: str = ""):
        self.info, key = info, key or secrets.token_hex(8)
        self.tmp = long_path(os.path.join(os.path.dirname(long_path(info["path"])), f"~pis{key}.tmp"))
        self.file = os.path.join(data_dir(), f"wiping-{key}.json")

    def note(self, **more) -> bool:
        self.info.update(more)
        try:
            write_private(self.file, json.dumps(self.info).encode("ascii"))
            return True
        except OSError as e:
            log.warning("지우는 중 표시를 적지 못함 (%s)", type(e).__name__)      # 표시가 없어도 지우기는 계속한다
            return False

    def drop(self):
        try:
            _briefly(os.remove, self.file)
        except OSError:
            pass

    def give_back(self, touched: bool) -> str:
        """원래 이름으로 돌려놓고 그 경로를 돌려준다. 지금 안 되면 '' — 다음에 켤 때 내용을 건드리지 않은 파일은 돌려놓고, 일부를 없앤 파일은 마저 지운다."""
        if not touched and not self.note(back=True):
            self.drop()                              # 표시를 고치지 못했으면 없앤다 — 남겨 두면 다음에 켤 때 지워 버린다
        try:
            back = _put_back(self.tmp, self.info["path"])
        except OSError as e:
            log.warning("지우려던 파일의 이름을 돌려놓지 못함 (%s)", type(e).__name__)
            return ""
        self.drop()
        return back

    def finish(self):
        """바꾼 이름을 지운다. 다른 프로그램이 잡고 있으면 표시를 남겨 다음에 켤 때 지운다 — 내용은 이미 없앤 빈 파일이다."""
        try:
            _briefly(os.remove, self.tmp)
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("완전 삭제: 내용은 없앴으나 빈 파일이 남음 (%s)", type(e).__name__)
            return
        self.drop()


def _overwrite(tmp: str, st, step=None, changed=ScannedChanged):
    """바꾼 이름의 파일을 덮어쓰고 길이를 0으로 한다. st: 이름을 바꾼 바로 뒤에 본 정보 — 여는 사이 바뀌었으면 덮어쓰지 않는다."""
    with _briefly(open, tmp, "r+b", 0) as fh:
        now = os.fstat(fh.fileno())
        if now.st_nlink > 1 or not _moved_same(now, st):
            raise changed(SWAPPED)
        if st.st_size > BIG_FILE:                    # 큰 파일은 덮어쓰는 도중에도 조금씩 디스크에 내려간다 — 그 전에 바꾼 이름부터 남긴다 (전원이 끊길 때)
            os.fsync(fh.fileno())
        overwrite_passes(fh, st.st_size, step, lambda: os.fsync(fh.fileno()))
        try:
            fh.truncate(0)
            os.fsync(fh.fileno())
        except OSError as e:
            log.warning("완전 삭제: 덮어쓴 뒤 길이를 줄이지 못함 (%s)", type(e).__name__)


def _wiped_text(path: str, size: int) -> str:
    return f"{size:,}바이트를 0·1·0 으로 3회 덮어쓴 뒤 삭제" \
        + (" (네트워크 위치 — 파일 서버의 백업·이전 버전은 남을 수 있음)" if is_network_path(real_place(path) or path) else "")


def wipe_file(path: str, on_bytes=None, expect: dict = None, on_check=None, seen: dict = None, reason: str = "", kept: str = "") -> dict:
    """완전 삭제: 임의 이름으로 바꿈 → 0·1·0 으로 3회 덮어쓰고 매번 디스크에 반영(fsync) → 길이 0 → 삭제 (D-175).
    이름부터 바꾸는 까닭: 다른 프로그램이 열고 있거나 지울 권한이 없는 파일은 여기서 막힌다. 덮어쓴 뒤에 알면 내용만 잃고 파일은 남는다 (D-262).
    내용을 다른 파일과 함께 쓰는 이름(심볼릭 링크·하드 링크)은 덮어쓰지 않고 이 이름만 지운다 — 돌려주는 'shared' 가 남은 곳 (D-239).
    (시행령 제16조, 안전성 확보조치 기준 제13조제1항제3호. SSD는 내부 재배치 때문에 덮어쓰기만으로 완전 삭제가 보장되지 않음)
    expect: 암호화 보관에서 넘김 {size, mtime_ns, ino, dev, sha256} — 지우기 바로 전에 파일 정보와 내용 지문을 다시 확인하고,
    다르면 지우지 않고 OriginalChanged (2차 심층 QA ②, D-123). kept: 그 암호 압축 파일의 이름.
    seen: 검사 결과에서 온 조치면 scan_mark(결과) — 검사한 뒤 바뀐 파일이면 지우지 않고 ScannedChanged (D-228).
    reason: 사용자가 적은 까닭 — 조치 이력에 함께 적는다 (0.5.49까지는 화면에서 받기만 하고 적지 않았음, D-259)."""
    _check_target(path)
    lp, me, changed = long_path(path), os.path.abspath(path), OriginalChanged if expect is not None else ScannedChanged
    link = os.path.islink(lp)
    try:
        with open(lp, "rb" if link else "r+b", buffering=0) as fh:
            st = os.fstat(fh.fileno())
            if seen is not None and _half.get(me) != (st.st_size, st.st_mtime_ns):
                check_seen(path, seen, st)
            if expect is not None:
                _check_expected(fh, st, expect, on_check)
            shared = shared_with(path, st)           # 연 뒤에 봄 — 여는 사이 링크로(또는 링크에서) 바뀌어도 원본을 덮어쓰지 않게
    except OSError as e:
        raise ActionError(_untouched(e))
    if link and not shared:
        raise ScannedChanged(SWAPPED)
    size, sym, touched = st.st_size, bool(shared) and shared["kind"] == "sym", False

    def step(n):
        nonlocal touched
        touched = True
        if on_bytes:
            on_bytes(n)
    w = _Wiping({"path": me, "size": size, "dev": st.st_dev, "at": _now(), "owner": tempfiles.me(), "reason": reason, "zip": kept})
    w.note()
    try:
        _briefly(os.rename, lp, w.tmp)
    except OSError as e:
        w.drop()
        raise ActionError(_untouched(e))
    try:
        # 확인한 뒤에 같은 이름의 다른 파일로 바뀌었는지. 우리만 아는 이름으로 옮긴 뒤에 견주므로 그 사이가 없다 (D-249)
        now = os.lstat(w.tmp)
        if stat.S_ISLNK(now.st_mode) != sym or not (sym or _moved_same(now, st)):
            raise changed(SWAPPED)
        if shared:
            _briefly(os.remove, w.tmp)
            if on_bytes:
                on_bytes(size)                       # 덮어쓰지 않아도 진행 막대의 몫은 채움
        else:
            _overwrite(w.tmp, now, step, changed)
    except BaseException as e:
        err = _stopped(e, w, touched)
        if err is e:
            raise
        raise err from e
    late = os.path.lexists(lp)
    if not late:
        log_action("wipe", path, "완료", (shared_text(shared) if shared else _wiped_text(path, size)) + (f" — {reason}" if reason else ""))
    w.finish()
    _half.pop(me, None)
    if late:
        raise changed(SWAPPED_NAME if shared else SWAPPED_LATE)
    return {"ok": True, "id": (st.st_dev, st.st_ino), **({"shared": shared} if shared else {})}


def _check_expected(fh, st, expect: dict, on_check=None):
    """암호화한 뒤 원본이 그대로인지: 파일 정보와 내용 지문."""
    if not _same_mark(expect, file_mark(st)):
        raise OriginalChanged("암호화한 뒤 원본이 바뀌어(또는 다른 파일로 바뀌어) 지우지 않았습니다")
    h = hashlib.sha256()
    while True:
        b = fh.read(1024 * 1024)
        if not b:
            break
        h.update(b)
        if on_check:
            on_check(len(b))
    if h.hexdigest() != expect["sha256"]:
        raise OriginalChanged("암호화한 뒤 원본 내용이 바뀌어 지우지 않았습니다")


def _stopped(e: BaseException, w: _Wiping, touched: bool) -> BaseException:
    """이름을 바꾼 뒤 지우다가 멈춤: 이름을 돌려놓고, 파일이 지금 어떤 상태인지 알리는 오류를 돌려준다."""
    path, back = w.info["path"], w.give_back(touched)
    name = os.path.basename(back or w.tmp)
    if not isinstance(e, (OSError, ActionError)):
        return e
    if touched:
        gone = "덮어쓰다가 멈춰 내용 일부는 이미 없어졌" + (f"습니다 ({e.strerror or e}). " if isinstance(e, OSError) else "습니다. ")
        if not back:
            return HalfWiped(f"{gone}'{name}' 이라는 이름으로 남아 있고, PI-Scan을 다시 켜면 마저 지웁니다")
        if back != path:
            return HalfWiped(f"{gone}그 사이 같은 이름의 다른 파일이 생겨, 지우던 파일은 '{name}' 이라는 이름으로 남겼습니다. 그 파일을 지우세요")
        try:
            now = os.stat(long_path(path))
            _half[path] = now.st_size, now.st_mtime_ns
        except OSError:
            pass
        return HalfWiped(f"{gone}파일은 남아 있으니 다시 지우세요")
    said = _untouched(e) if isinstance(e, OSError) else str(e)
    if not back:
        said += f". 다만 이름을 돌려놓지 못해 '{name}' 이라는 이름으로 남아 있습니다. PI-Scan을 다시 켜면 돌려놓습니다"
    elif back != path:
        said += f". 그 사이 같은 이름의 다른 파일이 생겨 '{name}' 이라는 이름으로 돌려놓았습니다"
    return type(e)(said) if isinstance(e, ActionError) else ActionError(said)


def finish_wipes() -> int:
    """지우는 도중에 프로그램이 꺼져 바꾼 이름으로 남은 파일을 마저 지운다 (켤 때, D-262). 돌려주는 것: 이번에 지운 파일 수.
    아직 지우고 있는 다른 PI-Scan 의 것은 두고, 빼 둔 디스크나 끊긴 서버의 것은 다음에 켤 때 다시 본다."""
    n = 0
    try:
        names = sorted(os.listdir(data_dir()))
    except OSError:
        return 0
    for name in names:
        m = _MARK.fullmatch(name)
        if not m:
            continue
        try:
            info = json.loads(read_bytes(os.path.join(data_dir(), name)))
            if not tempfiles.alive(info["owner"]):
                n += _finish_wipe(_Wiping(info, m.group(1)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ActionError) as e:
            log.warning("지우다 멈춘 파일을 마저 지우지 못함 (%s)", type(e).__name__)
    return n


def _finish_wipe(w: _Wiping) -> int:
    path, size = w.info["path"], w.info["size"]
    try:
        st = os.lstat(w.tmp)
    except (FileNotFoundError, NotADirectoryError):
        try:                                         # 이름을 바꾸기 전에 꺼진 것 — 파일은 그대로 있다
            here = not (os.stat(os.path.dirname(w.tmp)).st_dev ^ w.info["dev"]) & 0xFFFFFFFF
        except OSError:
            here = False                             # 빼 둔 디스크면 표시를 남겨 다시 꽂았을 때 지운다
        if here:
            w.drop()
        return 0
    link = stat.S_ISLNK(st.st_mode)
    if w.info.get("back") or not (link or st.st_size in (size, 0)):
        back = _put_back(w.tmp, path)
        w.drop()
        log_action("wipe", path, "보류", "지우던 중 프로그램이 꺼져, 지우지 않고 이름만 돌려놓음" + (f": {os.path.basename(back)}" if back != path else ""))
        return 0
    name_only = link or st.st_nlink > 1              # 내용을 다른 파일과 함께 쓰는 이름 (D-239)
    if not name_only:
        _overwrite(w.tmp, st)
    if not any(h["action"] == "wipe" and h["path"] == path and h["result"] == "완료" and h["at"] >= w.info["at"] for h in history()):
        did = "내용을 다른 파일과 함께 쓰는 이름이라 이 이름만 지움" if name_only else _wiped_text(path, size)
        log_action("wipe", path, "완료", " — ".join(x for x in (
            f"{did} (지우던 중 프로그램이 꺼져 다시 켤 때 마저 지움)", w.info["zip"] and f"암호 압축 파일 {w.info['zip']}", w.info["reason"]) if x))
    w.finish()
    if not name_only:
        forget_wiped([path], {})
    return 1


# ------------------------------------------------------------------ 네트워크 위치 판별 (D-56)
NET_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "ncpfs", "afs", "9p", "fuse.sshfs", "fuse.rclone", "davfs", "fuse.davfs2",
          "glusterfs", "ceph", "lustre", "gpfs"}


def _linux_mount_fs(path: str, mounts_text: str = None) -> str:
    """경로가 속한 마운트의 파일 시스템 종류 (가장 긴 마운트 위치 기준)."""
    if mounts_text is None:
        try:
            with open("/proc/self/mounts", encoding="utf-8", errors="replace") as fh:
                mounts_text = fh.read()
        except OSError:
            return ""
    import posixpath                      # 리눅스 경로 전용 — Windows에서 시험할 때도 같은 결과가 나오게 (D-56)
    p = posixpath.normpath(path if path.startswith("/") else posixpath.abspath(path))
    best, fs = "", ""
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mnt = parts[1].replace("\\040", " ")
        if (p == mnt or p.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
            best, fs = mnt, parts[2]
    return fs


def _is_unc(p: str) -> bool:
    """\\\\서버\\공유 또는 \\\\?\\UNC\\서버\\공유 형식 (Windows 네트워크 경로)."""
    return p.startswith("\\\\?\\UNC\\") or (p.startswith("\\\\") and not p.startswith("\\\\?\\"))


def is_network_path(path: str) -> bool:
    """네트워크 위치(공유 폴더·네트워크 드라이브·NFS·CIFS 등)에 있는 파일인지.
    Windows는 네트워크 위치의 파일을 휴지통에 넣지 않고 바로 지우므로 휴지통 조치 전에 확인한다."""
    if os.name == "nt":
        p = os.path.abspath(path)
        if _is_unc(p):
            return True
        drive = os.path.splitdrive(p.replace("\\\\?\\", ""))[0]
        if not drive:
            return False
        try:
            import ctypes
            return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4      # DRIVE_REMOTE
        except Exception:
            return False
    return _linux_mount_fs(path) in NET_FS


def real_place(path: str, memo: dict = None) -> str:
    """연결 폴더로 이어진 곳의 파일이면 실제 위치, 아니면 '' (D-247). 네트워크 위치는 묻지 않는다 — 폴더마다 물어보면 오래 걸리고(D-228),
    파일 서버 안의 연결 폴더는 서버가 따라가서 어디로 이어졌는지 알 수도 없다."""
    return "" if is_network_path(path) else links.real_place(path, memo)


def recycle_file(path: str, seen: dict = None, reason: str = "") -> dict:
    """휴지통으로 보내기 (되살릴 수 있음 — 법령상 파기로 보기 어려우니 임시 조치로만 쓴다).
    네트워크 위치는 휴지통이 없어 Windows가 바로 영구 삭제하므로 하지 않는다 (D-56). seen·reason·돌려주는 값: wipe_file 과 같음."""
    _check_target(path)
    if is_network_path(real_place(path) or path):
        raise ActionError("네트워크 위치라 휴지통이 없어 보내지 않았습니다(Windows는 네트워크 파일을 바로 영구 삭제함). "
                          "완전 삭제나 암호화 보관을 쓰세요")
    st = os.stat(long_path(path))
    check_seen(path, seen, st)
    shared = shared_with(path, st)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
        op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0\0", None,
                             FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc != 0 or op.fAnyOperationsAborted:
            raise ActionError(f"휴지통으로 보내지 못했습니다 (오류 코드 {rc})")
    else:
        _freedesktop_trash(path)
    log_action("recycle", path, "완료", " — ".join(x for x in (shared_text(shared, "옮김") if shared else "", reason) if x))
    return {"ok": True, "id": (st.st_dev, st.st_ino), **({"shared": shared} if shared else {})}


def _freedesktop_trash(path: str):
    """리눅스 휴지통(freedesktop.org Trash 규격): files/ 로 옮기고 info/<이름>.trashinfo에 원래 위치·지운 때를 남긴다.
    그래야 파일 관리자(GNOME 파일 등)에서 '복원'이 된다. 홈과 다른 디스크의 파일은 그 디스크 최상위의
    .Trash-<uid>를 써야 하지만, 여기서는 홈 휴지통으로 옮긴다(옮기기 = 복사 후 삭제). — docs/PORTING_LINUX.md"""
    from urllib.parse import quote
    base = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "Trash")
    files_dir, info_dir = os.path.join(base, "files"), os.path.join(base, "info")
    os.makedirs(files_dir, exist_ok=True)
    os.makedirs(info_dir, exist_ok=True)
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    k = 1
    while True:
        try:   # 같은 이름이 있으면 '이름.2.확장자' — info 파일을 먼저 독점 생성해 이름 충돌을 막는다
            fd = os.open(os.path.join(info_dir, name + ".trashinfo"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:
            k += 1
            name = f"{stem}.{k}{ext}"
    info = os.path.join(info_dir, name + ".trashinfo")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("[Trash Info]\nPath=" + quote(os.path.abspath(path)) + "\nDeletionDate="
                 + time.strftime("%Y-%m-%dT%H:%M:%S") + "\n")
    try:
        shutil.move(path, os.path.join(files_dir, name))
    except OSError:
        os.remove(info)
        raise


_kind_memo: dict = {}          # 드라이브 글자 → 'ssd'·'hdd'·'' (Windows)


def disk_kind(path: str) -> str:
    """'network' / 'ssd' / 'hdd' / '' (모름). 완전 삭제·휴지통·암호화 보관 안내 문구에 쓴다."""
    if is_network_path(path):
        return "network"
    if os.name != "nt":
        try:
            dev = os.stat(path).st_dev
            major = os.major(dev)
            for name in os.listdir("/sys/block"):
                with open(f"/sys/block/{name}/dev") as fh:
                    if int(fh.read().split(":")[0]) == major:
                        with open(f"/sys/block/{name}/queue/rotational") as r:
                            return "hdd" if r.read().strip() == "1" else "ssd"
        except Exception:
            return ""
        return ""
    return _drive_kind(os.path.splitdrive(os.path.abspath(path).replace("\\\\?\\", ""))[0])


def _drive_kind(drive: str) -> str:
    """Windows 드라이브의 종류. PowerShell 을 띄워 물어보므로 드라이브마다 한 번만 한다 (D-228 — 전에는 폴더마다 물어봄)."""
    d = drive.rstrip(":").upper()
    if d not in _kind_memo:
        _kind_memo[d] = _win_disk_kind(d)
    return _kind_memo[d]


def _win_disk_kind(drive: str) -> str:
    if len(drive) != 1 or not ("A" <= drive <= "Z"):
        return ""
    try:
        import subprocess
        cmd = ["powershell", "-NoProfile", "-Command",
               f"(Get-Partition -DriveLetter {drive} | Get-Disk | Get-PhysicalDisk).MediaType"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip().lower()
        return "ssd" if "ssd" in out else "hdd" if "hdd" in out else ""
    except Exception:
        return ""


# ------------------------------------------------------------------ 암호화 보관 (PLAN 2-B)
PW_RULE = "8자 이상, 영문·숫자·특수문자 중 2종류 이상"          # 화면에 적는 말 — check_password 를 고치면 함께 고친다


def check_password(pw: str) -> str:
    """비밀번호 규칙(PW_RULE). 문제가 있으면 안내 문구, 없으면 ''"""
    if not pw or len(pw) < 8:
        return "비밀번호는 8자 이상이어야 합니다"
    kinds = sum(bool(re.search(p, pw)) for p in (r"[A-Za-z]", r"\d", r"[^A-Za-z0-9]"))
    if kinds < 2:
        return "비밀번호는 영문·숫자·특수문자 중 2종류 이상을 섞어야 합니다"
    return ""


def _unique(path: str, taken=(), look: bool = True) -> str:
    """아직 없는 이름. 긴 경로도 열 때와 같은 방법으로 물어본다 — 있는데 없다고 하면 앞서 만든 암호 압축 파일을 덮어쓴다 (D-249).
    taken: 앞의 파일이 쓰기로 한 경로(소문자로). look: 디스크도 볼지."""
    stem, ext = os.path.splitext(path)
    n = 1
    while path.lower() in taken or (look and os.path.lexists(long_path(path))):
        n += 1
        path = f"{stem}({n}){ext}"
    return path


def zip_path(path: str, taken=(), look: bool = True) -> str:
    """이 파일을 암호 보관하면 만들 압축 파일. 실행 화면에도 이 이름을 적는다 (D-260)."""
    return _unique(os.path.splitext(os.path.abspath(path))[0] + "_암호화.zip", taken, look)


def pack_path(first: str, name: str = "") -> str:
    """하나로 묶으면 만들 압축 파일: 첫 파일의 폴더에. name: 실행 화면에 적은 이름 — 없으면 지금 시각으로 짓는다."""
    return _unique(os.path.join(os.path.dirname(os.path.abspath(first)), name or time.strftime("PI-Scan_암호화보관_%Y%m%d_%H%M.zip")))


def _create(path: str) -> tuple:
    """아직 없는 이름으로 새 파일을 만들어 (경로, 연 파일). 이름을 고른 뒤 여는 사이 같은 이름이 생기면 덮어쓰지 않고 다음 이름을 쓴다 (D-262)."""
    for last in (False,) * 20 + (True,):
        out = _unique(path)
        try:
            return out, open(long_path(out), "x+b")
        except FileExistsError:
            if last:
                raise
        except PermissionError:
            raise ActionError("이 폴더에 파일을 만들 권한이 없어 암호 압축 파일을 만들지 못했습니다")


def _inner_name(path: str, used: set) -> str:
    """암호 압축 파일 안에서 쓸 이름. 풀었을 때 한 파일이 되는 이름(대소문자나 한글을 적은 방식만 다른 것)은 다른 이름을 준다 (D-262)."""
    base, k = os.path.basename(path), 1
    stem, ext = os.path.splitext(base)
    name = base
    while unicodedata.normalize("NFC", name).casefold() in used:
        k += 1
        name = f"{stem}({k}){ext}"
    used.add(unicodedata.normalize("NFC", name).casefold())
    return name


def _to_disk(fh):
    """새로 만든 파일의 내용과 이름을 디스크까지 내려쓴다. 원본을 먼저 지우면 전원이 끊겼을 때 둘 다 없어진다 (D-262)."""
    fh.flush()
    os.fsync(fh.fileno())
    if os.name == "nt":
        return                                       # Windows 는 폴더를 따로 내려쓰지 않는다
    try:
        folder = os.open(os.path.dirname(os.path.abspath(fh.name)), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError:
        pass                                         # 폴더를 열거나 내려쓰지 못하는 저장 위치도 있음


def _why(e: BaseException) -> str:
    """오류의 까닭. 디스크가 가득 차면 파일을 닫다가 다른 오류가 겹치므로 처음에 난 것을 찾는다 (D-262)."""
    first, x, met = None, e, []
    while x is not None and x not in met:
        met.append(x)
        first = x if isinstance(x, OSError) else first
        x = x.__cause__ or x.__context__
    if first is None:
        return type(e).__name__
    return "저장할 디스크에 남은 공간이 없습니다" if no_space(first) else first.strerror or type(first).__name__


class Cancelled(Exception):
    """사용자가 암호화 보관을 취소함."""


STAGE_LABEL = {"compress": "암호 압축", "verify": "내용 검증", "wipe": "원본 확인·삭제", "done": "마침"}


ENCRYPT_OFF_MSG = ("이 PC 에서는 암호화 보관을 끄도록 설정되어 있습니다(PISCAN_DISABLE_ENCRYPT). "
                   "암호화는 기관이 운영하는 검증필 제품으로 하고, PI-Scan 에서는 완전 삭제·예외 처리를 쓰세요.")


def encrypt_enabled() -> bool:
    """암호화 보관은 켜져 있다 (D-177, 사용자 결정 2026-12-11 — 기존 PC 보안 제품의 보조 점검 도구로 쓰므로 점검 뒤 바로 보관
    조치를 할 수 있게 되살림. D-176 에서 껐던 것을 되돌림). 암호 구성요소(pyzipper·pycryptodomex)는 KCMVP 검증필 암호모듈이
    아니며 화면·문서에 그렇게 안내한다. 기관이 끄려면 환경 변수 PISCAN_DISABLE_ENCRYPT=1."""
    return os.environ.get("PISCAN_DISABLE_ENCRYPT") != "1"


def encrypt_files(paths: list, password: str, bundle: bool = False, reason: str = "",
                  progress=None, cancel=None, enter_wipe=None, leave_wipe=None, on_result=None, name: str = "") -> list:
    """AES-256 암호 zip으로 보관한 뒤 원본을 완전 삭제한다 (안전성 확보조치 기준 제7조제5항).
    zip을 다시 열어 내용 지문(SHA-256)이 원본과 같을 때만 원본을 지운다. 비밀번호는 저장·기록하지 않는다.

    progress(info): 진행 알림 — {"stage", "stage_label", "name", "path", "done", "total", "files_done", "files_total"}.
      done/total은 바이트 기준 작업량(압축 + 검증 + 원본 다시 확인 + 원본 삭제 = 파일 크기의 4배, steps=4)이다 (BACKLOG B-02, D-123).
    cancel(): True를 돌려주면 압축·검증 단계에서 멈추고 만들던 zip을 지운다. 원본은 그대로 둔다.
      원본 삭제 단계에 들어간 묶음은 끝까지 지운다(검증이 끝난 뒤라 중간에 멈추면 일부만 지워지므로).
    on_result(r): 파일 하나가 끝날 때마다 그 결과를 바로 알린다.
    name: 하나로 묶을 때의 이름(실행 화면에 적은 것). 그 사이 하나만 남았어도 이 이름으로 만든다.
    반환(paths 와 같은 차례): [{"path", "ok", "zip"|"error", "cancelled"?, "shared"?}] — shared: 원본 내용이 남은 다른 파일 (D-239)"""
    if not encrypt_enabled():
        raise ActionError(ENCRYPT_OFF_MSG)
    import pyzipper
    msg = check_password(password)
    if msg:
        raise ActionError(msg)
    pw = password.encode("utf-8")
    for p in paths:
        _check_target(p)
    asked, paths = {p: k for k, p in enumerate(paths)}, links_first(paths)
    real = {p: os.path.getsize(long_path(p)) for p in paths}
    sizes = {p: max(1, n) for p, n in real.items()}     # 빈 파일도 진행률에 한 칸씩 잡는다
    # 압축·검증·원본 다시 확인·덮어쓰기 = 원본 크기의 4배 (D-123에서 '다시 확인' 추가)
    st = {"done": 0, "total": 4 * sum(sizes.values()), "steps": 4, "files_done": 0, "files_total": len(paths),
          "stage": "compress", "name": "", "path": ""}
    last = [0.0]

    def report(stage=None, path=None, add=0, force=False, files=0):
        st["files_done"] += files
        if stage:
            st["stage"] = stage
        if path is not None:
            st["path"], st["name"] = path, os.path.basename(path)
        st["done"] = min(st["total"], st["done"] + add)
        now = time.monotonic()
        if progress and (force or now - last[0] >= 0.1):
            last[0] = now
            progress(dict(st, stage_label=STAGE_LABEL.get(st["stage"], "")))

    def check_cancel():
        if cancel and cancel():
            raise Cancelled()

    groups = [list(paths)] if bundle else [[p] for p in paths]
    results = []

    def add(r):
        results.append(r)
        if on_result:
            on_result(r)
    cancelled = False
    for group in groups:
        if cancelled:
            for p in group:
                add({"path": p, "ok": False, "cancelled": True, "error": "취소해 암호화하지 않았습니다"})
            continue
        first = group[0]
        want = pack_path(first, name) if bundle and (name or len(group) > 1) else zip_path(first)
        out, names, used, digests, marks = "", {}, set(), {}, {}
        start_done = st["done"]
        try:
            out, made = _create(want)
            with made:
                with pyzipper.AESZipFile(made, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as z:
                    z.setpassword(pw)
                    z.setencryption(pyzipper.WZ_AES, nbits=256)
                    for p in group:
                        names[p] = arc = _inner_name(p, used)
                        report("compress", p, force=True)
                        # 원본을 한 번만 읽으며 압축과 지문 계산을 함께 한다
                        zi = z.zipinfo_cls.from_file(long_path(p), arc)
                        zi.compress_type = pyzipper.ZIP_DEFLATED
                        h = hashlib.sha256()
                        with open(long_path(p), "rb") as src, z.open(zi, "w") as dst:
                            marks[p] = file_mark(os.fstat(src.fileno()))   # 읽은 파일의 식별 정보 — 지우기 직전에 다시 비교 (D-123)
                            while True:
                                check_cancel()
                                b = src.read(1024 * 1024)
                                if not b:
                                    break
                                h.update(b)
                                dst.write(b)
                                report(add=len(b))
                        digests[p] = h.hexdigest()
                        if real[p] == 0:
                            report(add=1)
                _to_disk(made)
            # 검증: 같은 비밀번호로 열어 내용 지문 비교
            with pyzipper.AESZipFile(long_path(out)) as z:
                z.setpassword(pw)
                for p, arc in names.items():
                    report("verify", p, force=True)
                    h = hashlib.sha256()
                    with z.open(arc) as fh:
                        while True:
                            check_cancel()
                            chunk = fh.read(1024 * 1024)
                            if not chunk:
                                break
                            h.update(chunk)
                            report(add=len(chunk))
                    if real[p] == 0:
                        report(add=1)
                    if h.hexdigest() != digests[p]:
                        raise ActionError("암호 압축 파일 검증에 실패해 원본을 지우지 않았습니다")
        except Exception as e:
            try:
                if out:
                    os.remove(long_path(out))      # 만들다 만(또는 검증 실패한) 압축 파일은 남기지 않는다
            except OSError:
                pass
            st["done"] = start_done + 4 * sum(sizes[p] for p in group)
            if isinstance(e, Cancelled):
                cancelled = True
                err, word = "취소해 암호화하지 않았습니다", "취소"
            elif isinstance(e, ActionError):
                err, word = str(e), "실패"
            else:
                err, word = f"암호화하지 못했습니다 ({_why(e)})", "실패"
            for p in group:
                r = {"path": p, "ok": False, "error": err}
                if word == "취소":
                    r["cancelled"] = True
                add(r)
                log_action("encrypt", p, word, err)
            st["files_done"] += len(group)
            report(force=True)
            continue
        # 검증 완료 → 원본 삭제 단계로 넘어가는 것과 취소가 겹치면 한쪽만 확정 (2차 심층 QA ①, D-123):
        # enter_wipe()가 취소가 먼저 왔다고 하면(또는 화면 없이 부를 때 cancel() 이 참이면) 지우지 않고 압축 파일을 지운다
        go = enter_wipe() if enter_wipe else not (cancel and cancel())
        if not go:
            try:
                os.remove(long_path(out))
            except OSError:
                pass
            cancelled = True
            st["done"] = start_done + 4 * sum(sizes[p] for p in group)
            for p in group:
                add({"path": p, "ok": False, "cancelled": True, "error": "취소해 원본을 지우지 않았습니다"})
                log_action("encrypt", p, "취소", "검증까지 마쳤으나 원본 삭제 전에 취소 — 원본 그대로, 암호 압축 파일은 지움")
            st["files_done"] += len(group)
            report(force=True)
            continue
        try:
            wipe_group(group, out, digests, marks, report, real, add, reason)
        finally:
            if leave_wipe:
                leave_wipe()
    st["done"] = st["total"]
    report("done", "", force=True)
    return settle_shared(sorted(results, key=lambda r: asked[r["path"]]))


def wipe_group(group, out, digests, marks, report, real, add, reason):
    """검증한 묶음의 원본을 지운다 — 파일마다 지우기 직전에 원본이 그대로인지 다시 확인 (D-123)."""
    for p in group:
        report("wipe", p, force=True)
        try:
            w = wipe_file(p, on_bytes=lambda n: report(add=n), expect=dict(marks[p], sha256=digests[p]),
                          on_check=lambda n: report(add=n), kept=os.path.basename(out))
            if real[p] == 0:
                report(add=1)
            log_action("encrypt", p, "완료", f"AES-256 → {os.path.basename(out)}" + (f" — {reason}" if reason else "")
                       + (" (네트워크 위치)" if is_network_path(os.path.dirname(out)) else ""))
            add(dict(w, path=p, zip=out))
        except OriginalChanged as e:
            log_action("encrypt", p, "보류", f"{e} — 암호 압축 파일 {os.path.basename(out)} 에는 바뀌기 전 내용이 있음")
            add({"path": p, "ok": False, "zip": out, "changed": True,
                 "error": f"{e}. 암호 압축 파일에는 바뀌기 전 내용이 남아 있습니다"})
        except ActionError as e:
            log_action("encrypt", p, "일부 완료", f"암호 압축은 만들었으나 원본 삭제 실패: {e}")
            add({"path": p, "ok": False, "zip": out, "error": f"암호 압축은 만들었지만 원본을 지우지 못했습니다: {e}"})
        report(files=1, force=True)
