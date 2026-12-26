"""설정 불러오기·저장 (설계서 9장). 위치: %APPDATA%\\PI-SCAN\\settings.json"""
from __future__ import annotations

import copy
import json
import os
import sys
import time

from . import APP_ID

GRADES = ("sure", "likely", "suspect")
GRADE_LABEL = {"sure": "확실", "likely": "가능성 높음", "suspect": "의심"}
GRADE_SYMBOL = {"sure": "●", "likely": "◐", "suspect": "○"}
GRADE_ORDER = {"sure": 3, "likely": 2, "suspect": 1}


def app_dir() -> str:
    """실행 파일(또는 소스) 폴더. PyInstaller onedir에서는 exe가 있는 폴더."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir() -> str:
    """ui/, pii/dictionaries 같은 묶음 자료 폴더."""
    return getattr(sys, "_MEIPASS", app_dir())


def data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_ID)


def secure_data_dir() -> str:
    """데이터 폴더(비밀키·조치 기록·지난 결과·로그)를 이 사용자만 읽게 한다 (D-123 ⑤): POSIX 폴더 700·파일 600.
    이미 있던 파일도 바로잡는다. Windows는 %APPDATA%(사용자 프로필) 권한을 따른다 — chmod로는 접근 권한을 바꿀 수 없음."""
    d = data_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    if os.name == "nt":
        return d
    for root, dirs, files in os.walk(d):
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        for f in files:
            try:
                os.chmod(os.path.join(root, f), 0o600)
            except OSError:
                pass
    return d


_stuck: dict = {}                # 기다려도 되지 않은 파일 → 그때


def patiently(fn, *args):
    """파일을 읽거나 이름을 바꾸는 일(마지막 인자가 그 파일). Windows 에서는 방금 쓴 파일을 백신·색인 프로그램이 잠깐 잡고 있으면
    '접근 거부'로 실패한다 → 잠깐씩 기다렸다 다시 (모두 약 2.8초, D-113). 끝내 안 된 파일은 1분 동안 기다리지 않는다 —
    파일을 여러 개 지울 때 이력을 적을 때마다 기다리면 멈춘 것처럼 보인다 (D-250)."""
    for i in range(8):
        try:
            return fn(*args)
        except PermissionError:
            if i == 7:
                _stuck[args[-1]] = time.monotonic()
            if i == 7 or time.monotonic() - _stuck.get(args[-1], -60) < 60:
                raise
            time.sleep(0.1 * (i + 1))


def read_bytes(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def write_private(path: str, data: bytes):
    """처음 만드는 순간부터 이 사용자만 읽는 파일(600)로 쓰고 원자적으로 바꿔 끼운다 (D-123 ⑤)."""
    secure_dir = os.path.dirname(path)
    os.makedirs(secure_dir, mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        patiently(os.replace, tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def settings_path() -> str:
    return os.path.join(data_dir(), "settings.json")


def bundled_tesseract() -> str:
    exe = "tesseract.exe" if os.name == "nt" else "tesseract"
    return os.path.join(app_dir(), "third_party", "tesseract", exe)


def _read_list(name: str) -> list[str]:
    path = os.path.join(resource_dir(), "pii", "dictionaries", name)
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip() if not line.lstrip().startswith("#") else ""
            if line:
                out.append(line)
    return out


def default_exclude_dirs() -> list[str]:
    return _read_list("exclude_dirs.txt")


ALL_TYPES = ["rrn", "frn", "card", "driver", "passport", "mobile", "tel", "account", "email", "birth",
             "vehicle", "address", "name", "password", "other_id", "ip", "mac", "geo", "bizno", "corp", "health"]
DEFAULT_OFF = {"bizno", "corp", "health"}     # 선택해서 켜는 항목 (법인·건강보험증번호 D-150)

DEFAULTS = {
    "min_grade": "suspect",
    "include_subfolders": True,
    "ocr_enabled": True,
    "tesseract_path": "",                 # 비우면 묶음 경로 사용
    "ocr_timeout": 120,                   # 글자 인식 한 번의 기본 시간 제한(초, 큰 이미지는 화소 수에 맞춰 늘림) — 화면에는 없음 (D-119·D-121)
    "enabled_types": [t for t in ALL_TYPES if t not in DEFAULT_OFF],
    "sensitive_tags": True,
    "workers": "auto",
    "max_file_mb": 500,
    "csv": {"delimiter": "auto", "header": "auto", "encoding": "auto"},
    "exclude_dirs": None,                 # None → exclude_dirs.txt
    "custom_keywords": {},
    "pii_file_min_rows": 10,
    "max_findings_per_file": 2000,        # 파일별 상세 상한 (건수는 끝까지 집계)
    "theme": "auto",                      # 화면 테마: auto(시스템 따라가기) / light / dark
    "neg_keywords": [],                   # 오탐 문맥 단어: 이 단어 옆 번호는 검출하지 않음 (D-31)
    "allow_reveal": True,                 # [검출 값 보기] 허용 — 한 건씩 파일에서 다시 읽어 잠시 보여 줌 (D-45)
    "col_widths": {},                     # '찾은 것 모두'에서 사용자가 끌어 정한 칸 너비(px) {칸: 너비} — 없는 칸은 적힌 글에 맞춘다 (D-260)
    "list_width": 360,                    # 화면 왼쪽 파일 목록 너비(px) — 손잡이를 끌어 바꾸면 기억
    "file_groups": None,                  # 검사할 파일 형식 묶음(None = 전부) — 설정 › 파일 형식 (D-48)
    "sniff_content": True,                # 확장자 변조·모르는 확장자(.dat·.bak·확장자 없음 등)를 내용으로 판별해 검사 (D-149)
    "keep_last_result": True,             # 지난 검사 결과 보관(가린 값만) — 다시 켜서 [지난 결과 열기] (D-59)
    "reuse_unchanged": True,              # 바뀌지 않은 파일은 지난 결과를 다시 씀 (D-60)
    "image_meta": True,                   # 사진 부가 정보(촬영 위치 GPS·만든 사람 등, EXIF) (D-53)
    "video_meta": True,                   # 동영상 부가 정보(제목·만든 사람·촬영 위치 등) (D-51)
    "video_subs": True,                   # 동영상 내장 자막
    "video_frames": True,                 # 동영상 화면 속 글자 (글자 인식, 느림)
    "video_frame_interval": 2,            # 화면 뽑는 간격(초)
    "video_max_frames": 0,                # 영상 1개당 글자 인식 상한(장): 0 = 자동(영상 1시간당 600장, 최소 600장), -1 = 제한 없음 (D-116)
    "video_adaptive": True,               # 같은 장면은 간격을 늘리고 앞 화면과 같은 줄은 다시 검출하지 않음 (D-110)
    "update_check": None,                 # 새 버전 알림 (D-99): None = 아직 묻지 않음(처음 실행 때 물음), True 켬, False 끔
    "update_skip": "",                    # [이 버전 건너뛰기]로 고른 버전 — 그 버전은 켤 때 알리지 않음
    "progress_files_open": False,         # 검사 중 파일별 진행 막대 펼침 — 기본은 접어 한 줄 요약 (D-100, 사용자 결정)
    "shortcuts": True,                    # 정리하는 화면의 단축키: 답 O·X, 원래 값 V, 파일 정하기 1~5 (D-258)
    "open_last": False,                   # 켜면 지난 결과를 바로 열기
    "last_view": "list",                  # 정리하는 화면에서 마지막에 본 것: list 파일마다 / table 찾은 것 모두
}


VIDEO_INTERVALS = (1, 2, 3, 5, 10, 30)   # 설정에서 고를 수 있는 화면 간격(초)


def defaults() -> dict:
    d = copy.deepcopy(DEFAULTS)
    d["exclude_dirs"] = default_exclude_dirs()
    return d


COL_KEYS = ("f", "at", "ty", "v", "g", "near")       # 너비를 바꿀 수 있는 표의 칸 (ui/table.js COLS). 0.5.x 의 칸 이름은 배치가 달라 쓰지 않는다


def normalize(s: dict | None) -> dict:
    out = defaults()
    for k, v in (s or {}).items():
        if k not in out:
            continue
        if k == "csv" and isinstance(v, dict):
            out["csv"].update({kk: vv for kk, vv in v.items() if kk in out["csv"]})
        else:
            out[k] = v
    out["progress_files_open"] = bool(out["progress_files_open"])
    if out["update_check"] not in (None, True, False):
        out["update_check"] = None
    if not isinstance(out["update_skip"], str) or len(out["update_skip"]) > 20:
        out["update_skip"] = ""
    if out["theme"] not in ("auto", "light", "dark"):
        out["theme"] = "auto"
    if out["file_groups"] is not None:
        from .extractors import FILE_GROUPS
        valid = [g for g, _, _, _ in FILE_GROUPS]
        out["file_groups"] = [g for g in valid if g in set(out["file_groups"] or [])]
    try:
        out["video_frame_interval"] = float(out["video_frame_interval"])
    except (TypeError, ValueError):
        out["video_frame_interval"] = 2
    if out["video_frame_interval"] not in VIDEO_INTERVALS:
        out["video_frame_interval"] = 2
    out["video_frame_interval"] = int(out["video_frame_interval"]) if float(out["video_frame_interval"]).is_integer() else out["video_frame_interval"]
    try:
        v = int(out["video_max_frames"])
        out["video_max_frames"] = v if v in (0, -1) else max(10, min(100000, v))
    except (TypeError, ValueError):
        out["video_max_frames"] = 0
    try:
        out["ocr_timeout"] = max(1, min(3600, int(out["ocr_timeout"])))
    except (TypeError, ValueError):
        out["ocr_timeout"] = 120
    try:
        out["list_width"] = max(240, min(1200, int(out["list_width"])))
    except (TypeError, ValueError):
        out["list_width"] = 360
    cw = out.get("col_widths")
    out["col_widths"] = {k: max(60, min(1200, int(v))) for k, v in cw.items() if k in COL_KEYS and isinstance(v, (int, float))} if isinstance(cw, dict) else {}
    for k in ("keep_last_result", "reuse_unchanged", "sniff_content", "shortcuts", "open_last"):
        out[k] = bool(out[k])
    if out["last_view"] not in ("list", "table"):
        out["last_view"] = "list"
    if out["min_grade"] not in GRADES:
        out["min_grade"] = "suspect"
    out["enabled_types"] = [t for t in out["enabled_types"] if t in ALL_TYPES]
    if out["exclude_dirs"] is None:
        out["exclude_dirs"] = default_exclude_dirs()
    return out


def load() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            return normalize(json.load(fh))
    except (OSError, ValueError):
        return defaults()


def save(s: dict) -> dict:
    s = normalize(s)
    write_private(settings_path(), json.dumps(s, ensure_ascii=False, indent=1).encode("utf-8"))
    return s


def resolve_workers(value) -> int:
    if isinstance(value, int) and value > 0:
        return min(value, 8)
    return max(1, min(8, (os.cpu_count() or 2) - 1))
