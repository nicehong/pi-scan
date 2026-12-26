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
        "start", "end", "sensitive_tags", "combo", "risk", "vh", "fp", "zi", "ok", "zj", "gone")
_KEYSET = frozenset(KEYS)
_SHARED = frozenset(("type_id", "type_name", "category", "grade", "column", "risk", "fp", "ok", "gone"))
_LISTS = frozenset(("evidence", "sensitive_tags"))
_MISSING = object()
_POOL: dict = {}            # 함께 쓰는 글자·튜플 (프로세스 하나에 하나)
_POOL_MAX = 200_000         # 지나치게 커지지 않게 (열 제목 등은 종류가 적음)


def _share(v):
    if isinstance(v, list):
        v = tuple(_POOL.get(a, a) if isinstance(a, str) else a for a in v)
    elif not isinstance(v, (str, tuple)):
        return v
    got = _POOL.get(v)
    if got is not None:
        return got
    if len(_POOL) < _POOL_MAX:
        _POOL[v] = v
    return v


def _vh(v):
    if v and isinstance(v, str) and len(v) % 2 == 0:
        try:
            return bytes.fromhex(v)
        except ValueError:
            pass
    return v


class CFinding(Mapping):
    __slots__ = KEYS

    def __init__(self, d: dict):
        g, M, sh = d.get, _MISSING, _share
        self.type_id = sh(g("type_id", M))
        self.type_name = sh(g("type_name", M))
        self.category = sh(g("category", M))
        self.grade = sh(g("grade", M))
        self.masked = g("masked", M)
        self.evidence = sh(g("evidence", M))
        self.location = g("location", M)
        self.column = sh(g("column", M))
        self.record_id = g("record_id", M)
        self.start = g("start", M)
        self.end = g("end", M)
        self.sensitive_tags = sh(g("sensitive_tags", M))
        self.combo = g("combo", M)
        self.risk = sh(g("risk", M))
        self.vh = _vh(g("vh", M))
        self.fp = sh(g("fp", M))
        self.zi = g("zi", M)
        self.ok = sh(g("ok", M))
        self.zj = g("zj", M)
        self.gone = sh(g("gone", M))

    @classmethod
    def from_row(cls, r: list):
        """보관본의 한 줄(칸 이름 없이 KEYS 순서의 값, 없는 칸은 null) → 검출 (D-79)."""
        self = cls.__new__(cls)
        M, sh = _MISSING, _share
        n = None
        self.type_id = sh(r[0])
        self.type_name = sh(r[1])
        self.category = sh(r[2])
        self.grade = sh(r[3])
        self.masked = r[4]
        self.evidence = M if r[5] is n else sh(r[5])
        self.location = r[6]
        self.column = M if r[7] is n else sh(r[7])
        self.record_id = M if r[8] is n else r[8]
        self.start = M if r[9] is n else r[9]
        self.end = M if r[10] is n else r[10]
        self.sensitive_tags = M if r[11] is n else sh(r[11])
        self.combo = M if r[12] is n else r[12]
        self.risk = M if r[13] is n else sh(r[13])
        self.vh = M if r[14] is n else _vh(r[14])
        self.fp = M if r[15] is n else sh(r[15])
        self.zi = M if r[16] is n else r[16]
        self.ok = M if len(r) < 18 or r[17] is n else sh(r[17])
        self.zj = M if len(r) < 19 or r[18] is n else r[18]
        self.gone = M if len(r) < 20 or r[19] is n else sh(r[19])
        return self

    def to_row(self) -> list:
        """보관용: KEYS 순서의 값 목록(없는 칸은 None). 값 지문은 16진 글자로."""
        M = _MISSING
        out = []
        for k in KEYS:
            v = getattr(self, k)
            if v is M:
                v = None
            elif type(v) is tuple:
                v = list(v)
            elif type(v) is bytes:
                v = v.hex()
            out.append(v)
        return out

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
    return [x if type(x) is CFinding else CFinding(x) for x in findings]


def compact_file(res: dict) -> dict:
    """파일 결과 하나의 검출을 작게 바꾼다(제자리). 이미 바꾼 것은 그대로."""
    fs, hid = res.get("findings"), res.get("hid")
    if fs and (type(fs[0]) is not CFinding or type(fs[-1]) is not CFinding):
        res["findings"] = compact_findings(fs)
    if hid and type(hid[0][1]) is not CFinding:                # 검사할 때 뺀 줄 (answers.lay)
        res["hid"] = [[n, CFinding(x)] for n, x in hid]
    return res


_TABLED = (0, 1, 2, 3, 5, 7, 11, 13, 15, 17, 19)     # 되풀이되는 칸(항목·등급·근거·열 제목·위험도·오탐 사유)은 표 번호로


def rows_file(f: dict) -> dict:
    """보관용 파일 결과: 검출을 칸 이름 없는 줄로, 되풀이되는 칸은 파일별 표(_t)의 번호로 (파일이 작아지고 읽기가 빠름)."""
    fs = f.get("findings") or []
    table, idx, rows = [], {}, []
    for x in fs:
        r = (x if type(x) is CFinding else CFinding(x)).to_row()
        for c in _TABLED:
            v = r[c]
            if v is None:
                continue
            k = tuple(v) if type(v) is list else v
            n = idx.get(k)
            if n is None:
                n = idx[k] = len(table)
                table.append(v)
            r[c] = n
        rows.append(r)
    return dict(f, findings=rows, _rows=2, _t=table)


def unrows_file(f: dict, compact: bool) -> dict:
    """rows_file의 반대. compact=False 면 사전으로."""
    kind = f.pop("_rows", None)
    if kind:
        table = [_share(v) for v in f.pop("_t", None) or []]
        rows = f.get("findings") or []
        if kind == 2:
            for r in rows:
                for c in _TABLED:
                    if c < len(r) and r[c] is not None:
                        r[c] = table[r[c]]
        fs = [CFinding.from_row(r) for r in rows]
        f["findings"] = fs if compact else [x.to_dict() for x in fs]
    return compact_file(f) if compact else f


def jsonable(obj):
    """json.dumps(default=...)용."""
    if isinstance(obj, CFinding):
        return obj.to_dict()
    raise TypeError(f"{type(obj).__name__} 는 JSON으로 바꿀 수 없음")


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
