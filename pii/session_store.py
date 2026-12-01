"""지난 검사 결과 보관 (D-59) — 위치: %APPDATA%\\PI-SCAN\\last_result.json.gz

- 검사가 끝나거나 조치·오탐 처리로 결과가 바뀔 때마다 마지막 결과 하나만 덮어써 보관한다.
- 결과에는 처음부터 원래 값이 없다(가린 값·값 지문(HMAC)·위치만). 예외 목록의 비밀키(_exceptions)는 빼고 저장한다.
- 설정 › 결과 기준 '지난 결과 보관'을 끄면 보관 파일을 지운다.
- 바뀌지 않은 파일 다시 쓰기(D-60)는 이 결과와 검사 조건 지문(fingerprint)이 같을 때만 쓴다.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import time

from . import VERSION
from .settings import data_dir

log = logging.getLogger("pi-scan")

FORMAT = 1
NAME = "last_result.json.gz"

# 파일 하나의 검사 결과에 영향을 주지 않는 설정 — 바뀌어도 지난 결과를 다시 쓸 수 있다
NO_EFFECT = {"theme", "list_width", "allow_reveal", "workers", "keep_last_result", "reuse_unchanged",
             "include_subfolders", "exclude_dirs"}


def path() -> str:
    return os.path.join(data_dir(), NAME)


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def fingerprint(options: dict) -> str:
    """검사 조건 지문: 프로그램 판·결과에 영향을 주는 설정·이 PC 비밀키·'항상 제외' 값 목록."""
    exc = options.get("_exceptions") or {}
    opts = {k: v for k, v in options.items() if not k.startswith("_") and k not in NO_EFFECT}
    return _h({"v": VERSION, "o": opts, "k": _h(exc.get("key", "")), "vals": sorted(exc.get("values", {}))})


def exc_sig(exc: dict, size: int) -> str:
    """파일별 예외 지문: 크기가 같은 파일에만 걸릴 수 있는 위치·파일 예외만 모은다(예외는 크기+SHA-256 로 대조)."""
    exc = exc or {}
    locs = [x for x in exc.get("locations", []) if x.get("size") == size]
    files = [x for x in exc.get("files", []) if x.get("size") == size]
    return _h({"l": locs, "f": files})


class RawJSON(str):
    """이미 JSON 글자열로 바꾼 값 (Scanner.snapshot 의 files)."""


def save(snapshot: dict) -> bool:
    """원자적으로 덮어쓴다(쓰다 멈춰도 앞의 보관본이 깨지지 않게). 한 번에 글자열로 만들어 빠르게 압축한다
    (조금씩 써 넣으면 검출 100만 건에 13초, 한 번에 하면 약 1초)."""
    try:
        os.makedirs(data_dir(), exist_ok=True)
        data = dict(snapshot, format=FORMAT, app_version=VERSION, saved_at=time.time())
        data["options"] = {k: v for k, v in (data.get("options") or {}).items() if not k.startswith("_")}
        files = data.pop("files", [])
        files_json = files if isinstance(files, RawJSON) else json.dumps(files, ensure_ascii=False, separators=(",", ":"))
        head = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        text = head[:-1] + ("," if len(head) > 2 else "") + '"files":' + files_json + "}"
        tmp = path() + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(gzip.compress(text.encode("utf-8"), compresslevel=1))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path())
        return True
    except (OSError, TypeError, ValueError):
        log.exception("지난 결과를 저장하지 못함")
        return False


def load() -> dict | None:
    try:
        with gzip.open(path(), "rt", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, EOFError):
        log.exception("지난 결과를 읽지 못함")
        return None
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("files"), list):
        return None
    return data


def info() -> dict:
    """시작 화면 안내용 요약(파일 목록 없이)."""
    d = load()
    if not d:
        return {"exists": False}
    files = d["files"]
    return {"exists": True, "saved_at": d.get("saved_at", 0), "targets": d.get("targets", []),
            "state": d.get("state", "done"), "app_version": d.get("app_version", ""),
            "files_total": len(files),
            "files_found": sum(1 for f in files if f.get("status") in ("detected", "need_check"))}


def delete() -> bool:
    try:
        os.remove(path())
        return True
    except FileNotFoundError:
        return False
    except OSError:
        log.exception("지난 결과를 지우지 못함")
        return False
