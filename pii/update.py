"""새 버전 알림 (D-99, 사용자 결정 2026-12-02).

원칙: 받기만 한다(보내는 정보 없음 — 접속 기록에 IP 만 남음). 내려받기·설치는 사람이 한다(릴리스 페이지를 열기만).
실패하면 조용히 '확인할 수 없음'. 파이썬 기본 기능(urllib)만 쓰고, Windows 인터넷 옵션의 프록시를 따른다.

확인하는 것: 빌드가 릴리스에 붙이는 작은 파일 latest.json (tools/make_latest_json.py).
GitHub API 는 같은 공인 IP 에서 시간당 60회 제한이라(기관은 많은 PC 가 IP 하나를 나눠 씀) 쓰지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time

LATEST_URL = "https://github.com/nicehong/pi-scan/releases/latest/download/latest.json"
PAGE_PREFIX = "https://github.com/nicehong/pi-scan/releases/"
MAX_BYTES = 64 * 1024
TIMEOUT = 5.0
DAY = 24 * 3600
_VER = re.compile(r"^\d{1,4}(\.\d{1,4}){1,3}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_FILE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


def parse_version(v) -> tuple | None:
    v = str(v or "").strip().lstrip("vV")
    if not _VER.match(v):
        return None
    return tuple(int(x) for x in v.split("."))


def newer(a, b) -> bool:
    """a 가 b 보다 새 버전인가 (자리 수가 다르면 0 으로 채워 비교)."""
    pa, pb = parse_version(a), parse_version(b)
    if pa is None or pb is None:
        return False
    n = max(len(pa), len(pb))
    return pa + (0,) * (n - len(pa)) > pb + (0,) * (n - len(pb))


def validate(data) -> dict:
    """latest.json 을 정해진 형식으로만 받아들인다. 틀리면 ValueError."""
    if not isinstance(data, dict):
        raise ValueError("형식이 다름")
    ver = str(data.get("version", "")).lstrip("vV")
    if parse_version(ver) is None:
        raise ValueError("버전 번호가 아님")
    page = str(data.get("page", ""))
    if not page.startswith(PAGE_PREFIX) or any(c in page for c in "\"'<> \n\r\t\\"):
        raise ValueError("릴리스 페이지 주소가 다름")
    notes = data.get("notes") or []
    if not isinstance(notes, list):
        raise ValueError("바뀐 점 형식이 다름")
    notes = [str(x)[:200] for x in notes[:5] if str(x).strip()]
    files = {}
    for name, sha in (data.get("sha256") or {}).items() if isinstance(data.get("sha256"), dict) else []:
        if _FILE.match(str(name)) and _SHA.match(str(sha).lower()):
            files[str(name)] = str(sha).lower()
    date = str(data.get("date", ""))[:10]
    if date and not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        date = ""
    return {"version": ver, "date": date, "page": page, "notes": notes,
            "critical": bool(data.get("critical", False)), "sha256": files}


def fetch(url: str = LATEST_URL, timeout: float = TIMEOUT) -> dict:
    """latest.json 을 받아 검증한 결과. 실패하면 ValueError·OSError."""
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "PI-Scan", "Accept": "application/json"})
    # 보내는 것은 요청 머리글뿐(프로그램 이름). 버전·PC·사용자 정보는 넣지 않는다.
    with urllib.request.urlopen(req, timeout=timeout) as r:     # noqa: S310 — https 고정 주소(시험만 로컬 주소)
        body = r.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("응답이 너무 큼")
    return validate(json.loads(body.decode("utf-8")))


# ------------------------------------------------------------------ 상태 (마지막 확인 시각·결과)
def _state_path():
    from .settings import data_dir
    return os.path.join(data_dir(), "update.json")


def load_state() -> dict:
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            s = json.load(fh)
            return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(s: dict):
    from .settings import data_dir
    try:
        os.makedirs(data_dir(), exist_ok=True)
        with open(_state_path(), "w", encoding="utf-8") as fh:
            json.dump(s, fh, ensure_ascii=False)
    except OSError:
        pass


def check(current: str, url: str = LATEST_URL, skip: str = "", timeout: float = TIMEOUT) -> dict:
    """새 버전 확인. 결과: {status: new|latest|error, current, latest?, ..., checked_at}. 상태 파일에 남긴다."""
    now = time.time()
    try:
        info = fetch(url, timeout)
    except Exception as e:                           # 망분리·차단·프록시·형식 오류 — 조용히 '확인할 수 없음'
        res = {"status": "error", "current": current, "checked_at": now,
               "message": "확인할 수 없음 (인터넷 연결·보안 설정을 확인해 주세요)", "kind": type(e).__name__}
    else:
        is_new = newer(info["version"], current)
        res = dict(info, status="new" if is_new else "latest", current=current, checked_at=now,
                   skipped=bool(is_new and skip and skip.lstrip("vV") == info["version"]))
    st = load_state()
    st.update(last_check=now, last=res)
    save_state(st)
    return res


def due(last_check: float | None, now: float | None = None) -> bool:
    """켤 때 확인: 하루에 한 번."""
    now = now or time.time()
    return not last_check or now - float(last_check) >= DAY or now < float(last_check)


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_installer(path: str, known: dict) -> dict:
    """받은 설치 파일의 SHA-256 을 latest.json 에 적힌 값과 비교 (내려받다 깨졌는지 확인용).
    같은 곳(GitHub 릴리스)에서 받은 값끼리의 비교라 배포 계정이 뚫린 경우까지는 막지 못한다 — 화면에도 적음."""
    name = os.path.basename(path)
    got = file_sha256(path)
    want = (known or {}).get(name)
    if not want:
        return {"ok": False, "name": name, "sha256": got, "reason": "알려진 파일 이름이 아님 (최신 릴리스의 설치 파일인지 확인)"}
    return {"ok": got == want, "name": name, "sha256": got,
            "reason": "" if got == want else "값이 다름 — 내려받다 깨졌거나 다른 파일입니다. 다시 내려받아 주세요"}
