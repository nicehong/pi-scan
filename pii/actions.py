"""조치·예외(오탐) 관리 (DECISIONS D-31).

- 조치: 완전 삭제(덮어쓰기 후 삭제, 기본) / 휴지통으로 보내기 — 사용자가 직접 실행할 때만.
- 예외: 파일 단위(보관 근거 있음·오탐), 위치 단위 오탐, 값 단위 허용 목록(원문 대신 HMAC 지문만 저장).
- 이력: 누가·언제·무엇을 했는지 기록 (원문 값은 기록하지 않음).
저장 위치: %APPDATA%\\PI-SCAN\\actions.json, 지문용 비밀키 %APPDATA%\\PI-SCAN\\local.key
"""
from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import threading
import time

from .extractors.base import long_path
from .settings import data_dir

_lock = threading.Lock()
FILE_STATUS_LABEL = {"keep": "보관 근거 있음", "false_positive": "파일 전체 오탐"}
ACTION_LABEL = {"encrypt": "암호화 보관", "wipe": "완전 삭제", "recycle": "휴지통으로 보내기", "keep": "예외: 보관 근거 있음",
                "false_positive": "예외: 파일 전체 오탐", "fp_location": "오탐: 이 위치", "fp_value": "오탐: 이 값 항상 제외",
                "unexcept": "예외 해제", "rescan": "다시 검사"}


# ------------------------------------------------------------------ 저장소
def _path() -> str:
    return os.path.join(data_dir(), "actions.json")


def _empty() -> dict:
    return {"v": 1, "files": [], "locations": [], "values": [], "history": []}


def load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as fh:
            d = json.load(fh)
        for k, v in _empty().items():
            d.setdefault(k, v)
        return d
    except (OSError, ValueError):
        return _empty()


def save(d: dict):
    os.makedirs(data_dir(), exist_ok=True)
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path())


def local_key() -> bytes:
    """값 지문(HMAC)용 비밀키 — 이 PC 에만 있다."""
    p = os.path.join(data_dir(), "local.key")
    try:
        with open(p, "rb") as fh:
            k = fh.read()
        if len(k) >= 32:
            return k
    except OSError:
        pass
    os.makedirs(data_dir(), exist_ok=True)
    k = secrets.token_bytes(32)
    with open(p, "wb") as fh:
        fh.write(k)
    return k


def value_hash(key: bytes, type_id: str, value: str) -> str:
    """원문 대신 저장하는 지문. 숫자형 항목은 숫자만, 그 밖은 공백 제거·소문자로 맞춘 뒤 계산."""
    v = re.sub(r"\D", "", value) if type_id not in ("email", "name", "address", "password", "passport", "other_id", "mac", "ip") \
        else re.sub(r"\s+", "", value).lower()
    return hmac.new(key, f"{type_id}:{v}".encode("utf-8"), hashlib.sha256).hexdigest()[:40]


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(long_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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


def _history(d: dict, action: str, path: str = "", result: str = "완료", detail: str = ""):
    d["history"].append({"at": _now(), "user": _user(), "action": action, "label": ACTION_LABEL.get(action, action),
                         "path": path, "result": result, "detail": detail})
    if len(d["history"]) > 20000:
        d["history"] = d["history"][-20000:]


# ------------------------------------------------------------------ 검사기에 넘길 예외 묶음
def exceptions_for_scan() -> dict:
    d = load()
    return {
        "key": local_key().hex(),
        "values": {v["hash"]: v.get("reason", "") for v in d["values"]},
        "locations": [{"sha": x["sha"], "size": x["size"], "type_id": x["type_id"], "location": x["location"],
                       "reason": x.get("reason", "")} for x in d["locations"]],
        "files": [{"sha": x["sha"], "size": x["size"], "status": x["status"], "reason": x.get("reason", "")}
                  for x in d["files"]],
    }


# ------------------------------------------------------------------ 예외 등록·해제
def mark_file(path: str, status: str, reason: str = "") -> dict:
    if status not in FILE_STATUS_LABEL:
        raise ValueError(status)
    size = os.path.getsize(long_path(path))
    sha = file_sha256(path)
    with _lock:
        d = load()
        d["files"] = [x for x in d["files"] if x["sha"] != sha]
        d["files"].append({"sha": sha, "size": size, "path": path, "status": status, "reason": reason,
                           "at": _now(), "user": _user()})
        _history(d, status, path, detail=reason)
        save(d)
    return {"ok": True}


def mark_location(path: str, type_id: str, location: str, masked: str, reason: str = "") -> dict:
    size = os.path.getsize(long_path(path))
    sha = file_sha256(path)
    with _lock:
        d = load()
        if not any(x["sha"] == sha and x["type_id"] == type_id and x["location"] == location for x in d["locations"]):
            d["locations"].append({"sha": sha, "size": size, "path": path, "type_id": type_id, "location": location,
                                   "masked": masked, "reason": reason, "at": _now(), "user": _user()})
        _history(d, "fp_location", path, detail=f"{_tname(type_id)} {masked} ({location})" + (f" — {reason}" if reason else ""))
        save(d)
    return {"ok": True}


def mark_value(vh: str, type_id: str, masked: str, path: str = "", reason: str = "") -> dict:
    if not vh:
        raise ValueError("지문 없음")
    with _lock:
        d = load()
        if not any(x["hash"] == vh for x in d["values"]):
            d["values"].append({"hash": vh, "type_id": type_id, "masked": masked, "reason": reason, "at": _now(),
                                "user": _user(), "first_path": path})
        _history(d, "fp_value", path, detail=f"{_tname(type_id)} {masked}" + (f" — {reason}" if reason else ""))
        save(d)
    return {"ok": True}


def remove_exception(kind: str, ident: str) -> dict:
    """kind: files(sha) / locations(sha|type|location) / values(hash)"""
    with _lock:
        d = load()
        before = len(d[kind])
        if kind == "files":
            gone = [x for x in d["files"] if x["sha"] == ident]
            d["files"] = [x for x in d["files"] if x["sha"] != ident]
        elif kind == "values":
            gone = [x for x in d["values"] if x["hash"] == ident]
            d["values"] = [x for x in d["values"] if x["hash"] != ident]
        else:
            sha, type_id, location = ident.split("|", 2)
            match = lambda x: x["sha"] == sha and x["type_id"] == type_id and x["location"] == location  # noqa: E731
            gone = [x for x in d["locations"] if match(x)]
            d["locations"] = [x for x in d["locations"] if not match(x)]
        for g in gone:
            what = (f"{_tname(g['type_id'])} {g.get('masked', '')}" if g.get("type_id")
                    else FILE_STATUS_LABEL.get(g.get("status", ""), ""))
            _history(d, "unexcept", g.get("path") or g.get("first_path", ""), detail=f"{what} 예외를 해제")
        save(d)
        return {"ok": True, "removed": before - len(d[kind])}


def list_exceptions() -> dict:
    d = load()
    return {"files": d["files"], "locations": d["locations"],
            "values": [{k: v for k, v in x.items()} for x in d["values"]]}


def history() -> list:
    return load()["history"]


def log_action(action: str, path: str, result: str, detail: str = ""):
    with _lock:
        d = load()
        _history(d, action, path, result, detail)
        save(d)


# ------------------------------------------------------------------ 삭제
class ActionError(Exception):
    pass


def _check_target(path: str):
    lp = long_path(path)
    if not os.path.isfile(lp):
        raise ActionError("파일을 찾을 수 없습니다")
    if not os.access(lp, os.W_OK):
        raise ActionError("읽기 전용 파일이라 조치할 수 없습니다 (파일 속성을 확인하세요)")
    try:
        with open(lp, "r+b"):
            pass
    except PermissionError:
        raise ActionError("다른 프로그램이 파일을 열고 있거나 권한이 없습니다. 파일을 닫고 다시 시도하세요")
    except OSError as e:
        raise ActionError(f"파일을 열 수 없습니다 ({e.strerror or e})")


def wipe_file(path: str) -> dict:
    """완전 삭제: 무작위 값으로 덮어쓰고 디스크에 반영(fsync) → 길이 0 → 임의 이름으로 바꿈 → 삭제.
    (시행령 제16조, 안전성 확보조치 기준 제13조제1항제3호. SSD 는 내부 재배치 때문에 덮어쓰기만으로 완전 삭제가 보장되지 않음)"""
    _check_target(path)
    lp = long_path(path)
    size = os.path.getsize(lp)
    try:
        with open(lp, "r+b", buffering=0) as fh:
            left = size
            while left > 0:
                n = min(left, 1024 * 1024)
                fh.write(secrets.token_bytes(n))
                left -= n
            fh.flush()
            os.fsync(fh.fileno())
            fh.seek(0)
            fh.truncate(0)
            os.fsync(fh.fileno())
        tmp = os.path.join(os.path.dirname(lp), "~pis" + secrets.token_hex(8) + ".tmp")
        os.replace(lp, tmp)
        os.remove(tmp)
    except OSError as e:
        raise ActionError(f"삭제하지 못했습니다 ({e.strerror or e})")
    if os.path.exists(lp):
        raise ActionError("삭제 후에도 파일이 남아 있습니다")
    log_action("wipe", path, "완료", f"{size:,}바이트 덮어쓴 뒤 삭제")
    return {"ok": True}


def recycle_file(path: str) -> dict:
    """휴지통으로 보내기 (되살릴 수 있음 — 법령상 파기로 보기 어려우니 임시 조치로만 쓴다)."""
    _check_target(path)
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
        trash = os.path.join(os.path.expanduser("~"), ".local", "share", "Trash", "files")
        os.makedirs(trash, exist_ok=True)
        dest = os.path.join(trash, os.path.basename(path))
        if os.path.exists(dest):
            dest += "." + secrets.token_hex(4)
        shutil.move(path, dest)
    log_action("recycle", path, "완료")
    return {"ok": True}


def disk_kind(path: str) -> str:
    """'ssd' / 'hdd' / '' (모름). 완전 삭제 안내 문구에 쓴다."""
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
    try:
        import subprocess
        drive = os.path.splitdrive(os.path.abspath(path))[0].rstrip(":")
        cmd = ["powershell", "-NoProfile", "-Command",
               f"(Get-Partition -DriveLetter {drive} | Get-Disk | Get-PhysicalDisk).MediaType"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip().lower()
        return "ssd" if "ssd" in out else "hdd" if "hdd" in out else ""
    except Exception:
        return ""


# ------------------------------------------------------------------ 암호화 보관 (PLAN 2-B)
def check_password(pw: str) -> str:
    """비밀번호 규칙: 8자 이상, 영문·숫자·특수문자 중 2종류 이상. 문제가 있으면 안내 문구, 없으면 ''"""
    if not pw or len(pw) < 8:
        return "비밀번호는 8자 이상이어야 합니다"
    kinds = sum(bool(re.search(p, pw)) for p in (r"[A-Za-z]", r"\d", r"[^A-Za-z0-9]"))
    if kinds < 2:
        return "비밀번호는 영문·숫자·특수문자 중 2종류 이상을 섞어야 합니다"
    return ""


def _unique(path: str) -> str:
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}({n}){ext}"):
        n += 1
    return f"{stem}({n}){ext}"


def encrypt_files(paths: list, password: str, bundle: bool = False, reason: str = "") -> list:
    """AES-256 암호 zip 으로 보관한 뒤 원본을 완전 삭제한다 (안전성 확보조치 기준 제7조제5항).
    zip 을 다시 열어 내용 지문(SHA-256)이 원본과 같을 때만 원본을 지운다. 비밀번호는 저장·기록하지 않는다.
    반환: [{"path", "ok", "zip"|"error"}]"""
    import pyzipper
    msg = check_password(password)
    if msg:
        raise ActionError(msg)
    pw = password.encode("utf-8")
    for p in paths:
        _check_target(p)
    groups = [list(paths)] if bundle else [[p] for p in paths]
    results = []
    for group in groups:
        first = group[0]
        folder = os.path.dirname(os.path.abspath(first))
        if bundle and len(group) > 1:
            out = _unique(os.path.join(folder, time.strftime("PI-SCAN_암호화보관_%Y%m%d_%H%M.zip")))
        else:
            out = _unique(os.path.splitext(os.path.abspath(first))[0] + "_암호화.zip")
        names, digests = {}, {}
        try:
            with pyzipper.AESZipFile(long_path(out), "w", compression=pyzipper.ZIP_DEFLATED,
                                     encryption=pyzipper.WZ_AES) as z:
                z.setpassword(pw)
                z.setencryption(pyzipper.WZ_AES, nbits=256)
                for p in group:
                    arc = os.path.basename(p)
                    k = 2
                    while arc in names.values():
                        stem, ext = os.path.splitext(os.path.basename(p))
                        arc = f"{stem}({k}){ext}"
                        k += 1
                    names[p] = arc
                    digests[p] = file_sha256(p)
                    z.write(long_path(p), arcname=arc)
            # 검증: 같은 비밀번호로 열어 내용 지문 비교
            with pyzipper.AESZipFile(long_path(out)) as z:
                z.setpassword(pw)
                for p, arc in names.items():
                    h = hashlib.sha256()
                    with z.open(arc) as fh:
                        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                            h.update(chunk)
                    if h.hexdigest() != digests[p]:
                        raise ActionError("암호 압축 파일 검증에 실패해 원본을 지우지 않았습니다")
        except ActionError as e:
            for p in group:
                results.append({"path": p, "ok": False, "error": str(e)})
                log_action("encrypt", p, "실패", str(e))
            continue
        except Exception as e:
            try:
                os.remove(long_path(out))
            except OSError:
                pass
            for p in group:
                err = f"암호화하지 못했습니다 ({type(e).__name__})"
                results.append({"path": p, "ok": False, "error": err})
                log_action("encrypt", p, "실패", err)
            continue
        for p in group:
            try:
                wipe_file(p)
                log_action("encrypt", p, "완료", f"AES-256 → {os.path.basename(out)}" + (f" — {reason}" if reason else ""))
                results.append({"path": p, "ok": True, "zip": out})
            except ActionError as e:
                log_action("encrypt", p, "일부 완료", f"암호 압축은 만들었으나 원본 삭제 실패: {e}")
                results.append({"path": p, "ok": False, "zip": out, "error": f"암호 압축은 만들었지만 원본을 지우지 못했습니다: {e}"})
    return results
