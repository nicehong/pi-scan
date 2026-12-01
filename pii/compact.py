"""검출을 작게 보관 (D-79, BACKLOG B-26 ①).

검사 결과의 검출 하나를 사전(dict) 대신 칸이 정해진 객체(__slots__)로 들고, 되풀이되는 글자(항목 이름·등급·근거·
위험도·열 제목 등)는 하나를 함께 쓴다. 값 지문(16진 글자)은 바이트로 줄여 둔다.
사전처럼 읽을 수 있어(x["masked"], x.get("fp"), "start" in x, dict(x, ...), x.items()) 쓰는 쪽은 그대로다.
검출은 검사 뒤 바뀌지 않는다(오탐·조치는 파일을 다시 검사해 결과를 통째로 바꿈) — 쓰기는 지원하지 않는다.
파일 5만 개·검출 240만 건 시험에서 검출 1건 약 1,050바이트 → (측정값은 DECISIONS D-79).
"""
from __future__ import annotations

from collections.abc import Mapping

KEYS = ("type_id", "type_name", "category", "grade", "masked", "evidence", "location", "column", "record_id",
        "start", "end", "sensitive_tags", "combo", "risk", "vh", "fp", "zi")
_KEYSET = frozenset(KEYS)
_SHARED = frozenset(("type_id", "type_name", "category", "grade", "column", "risk", "fp"))
_LISTS = frozenset(("evidence", "sensitive_tags"))
_MISSING = object()
_POOL: dict = {}            # 함께 쓰는 글자·튜플 (프로세스 하나에 하나)
_POOL_MAX = 200_000         # 지나치게 커지지 않게 (열 제목 등은 종류가 적음)


def _share(v):
    if isinstance(v, list):
        v = tuple(_share(a) for a in v)
    elif not isinstance(v, (str, tuple)):
        return v
    got = _POOL.get(v)
    if got is not None:
        return got
    if len(_POOL) < _POOL_MAX:
        _POOL[v] = v
    return v


class CFinding(Mapping):
    __slots__ = KEYS

    def __init__(self, d: dict):
        for k in KEYS:
            v = d.get(k, _MISSING)
            if v is not _MISSING:
                if k in _SHARED or k in _LISTS:
                    v = _share(v)
                elif k == "vh" and v and len(v) % 2 == 0:
                    try:
                        v = bytes.fromhex(v)
                    except ValueError:
                        pass
            setattr(self, k, v)

    def __getitem__(self, k):
        if k not in _KEYSET:
            raise KeyError(k)
        v = getattr(self, k)
        if v is _MISSING:
            raise KeyError(k)
        if k in _LISTS:
            return list(v)
        if k == "vh" and isinstance(v, bytes):
            return v.hex()
        return v

    def __iter__(self):
        return (k for k in KEYS if getattr(self, k) is not _MISSING)

    def __len__(self):
        return sum(1 for k in KEYS if getattr(self, k) is not _MISSING)

    def __contains__(self, k):
        return k in _KEYSET and getattr(self, k) is not _MISSING

    def get(self, k, default=None):
        if k not in _KEYSET:
            return default
        v = getattr(self, k)
        if v is _MISSING:
            return default
        if k in _LISTS:
            return list(v)
        if k == "vh" and isinstance(v, bytes):
            return v.hex()
        return v

    def to_dict(self) -> dict:
        return {k: self[k] for k in self}

    def __repr__(self):
        return f"CFinding({self.to_dict()!r})"

    def __reduce__(self):                      # 복사·피클은 사전으로
        return (CFinding, (self.to_dict(),))


def compact_findings(findings) -> list:
    return [x if isinstance(x, CFinding) else CFinding(x) for x in findings]


def compact_file(res: dict) -> dict:
    """파일 결과 하나의 검출을 작게 바꾼다(제자리). 이미 바꾼 것은 그대로."""
    fs = res.get("findings")
    if fs and not isinstance(fs[0], CFinding):
        res["findings"] = compact_findings(fs)
    return res


def jsonable(obj):
    """json.dumps(default=...)용."""
    if isinstance(obj, CFinding):
        return obj.to_dict()
    raise TypeError(f"{type(obj).__name__} 는 JSON 으로 바꿀 수 없음")


def gkey(x):
    """같은 값 판별 열쇠(내부용): 값 지문(바이트) — 없으면 항목+가린 값. 원문은 쓰지 않는다 (B-01)."""
    if type(x) is CFinding:
        v = x.vh
        if v is not _MISSING and v:
            return v
        return f"{x.type_id}|{x.masked}"
    v = x.get("vh")
    if v:
        try:
            return bytes.fromhex(v)
        except ValueError:
            return v
    return f"{x['type_id']}|{x['masked']}"


def is_fp(x) -> bool:
    if type(x) is CFinding:
        v = x.fp
        return v is not _MISSING and bool(v)
    return bool(x.get("fp"))
