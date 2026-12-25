"""사람의 답(맞음·오탐)을 검출 하나하나에 적용하는 규칙과, 검사한 결과에 답만 다시 적용하기 (D-257).

검사할 때(scanner.scan_file)와 답한 뒤 결과를 고칠 때(reapply)가 같은 규칙을 쓴다. 전에는 답할 때마다 파일을 다시 검사해
큰 파일이면 한 번 답하고 몇 초씩 기다려야 했다."""
from __future__ import annotations

from typing import Callable, Optional

from .compact import CFinding, compact_findings
from .detectors import TYPE_NAMES
from .extractors import TABLE_EXT
from .locs import col_key
from .loose13 import OFF_HEAD
from .session_store import exc_sig, of_size

_ORDER = {t: i for i, t in enumerate(TYPE_NAMES)}
# 답 기록의 갈래 → 결과에 적는 문구
LABEL = {"values": "오탐(항상 제외)", "locations": "오탐(이 위치)", "file_cols": "오탐(이 열의 이 항목 모두)",
         "file_types": "오탐(이 파일의 이 항목 모두)",
         "ok_values": "개인정보 맞음(어디서나)", "ok_files": "개인정보 맞음(파일 전체)", "ok_locations": "개인정보 맞음(이 위치)",
         "ok_file_cols": "개인정보 맞음(이 열의 이 항목 모두)", "ok_file_types": "개인정보 맞음(이 파일의 이 항목 모두)"}
# 파일에 걸린 갈래마다 무엇이 같아야 하는가 (크기와 파일 지문은 늘 같아야 함)
_KEYS = {"locations": ("type_id", "location", "vh"), "ok_locations": ("type_id", "location", "vh"),
         "no_locations": ("type_id", "location", "vh"), "file_cols": ("type_id", "col"), "ok_file_cols": ("type_id", "col"),
         "file_types": ("type_id",), "ok_file_types": ("type_id",), "ok_files": ()}


class Answers:
    """파일 하나에 걸리는 답. exc: actions.exceptions_for_scan() · size: 파일 크기 ·
    sha: 파일 지문을 돌려주는 함수 — 크기와 항목·위치가 맞는 답이 있을 때만 부른다(파일을 다 읽어야 하므로)."""

    def __init__(self, exc: dict, size: int, sha: Callable[[], str]):
        self._sha = sha
        self.values, self.ok_values = exc.get("values") or {}, exc.get("ok_values") or {}
        mine = of_size(exc, size)
        self.of: dict = {}
        for kind, keys in _KEYS.items():
            box = self.of[kind] = {}
            for x in mine.get(kind) or ():
                box.setdefault(tuple(x.get(k, "") for k in keys), []).append((x["sha"], x.get("reason") or ""))
        self.any = bool(self.values or self.ok_values or any(self.of.values()))

    def hit(self, kind: str, *key) -> Optional[str]:
        """맞는 답의 사유(빈 글자일 수 있음), 없으면 None."""
        for sha, why in self.of[kind].get(key, ()):
            if sha == self._sha():
                return why
        return None

    def judge(self, type_id: str, location: str, vh: str) -> tuple:
        """(오탐 문구, 맞음 문구). 둘 다 빈 글자면 아직 답하지 않은 것.
        이 자리의 이 값에만 한 답(D-257)이 가장 앞선다. 그다음 오탐: 값 항상 제외 > 이 위치 > 이 열 > 이 항목 — 좁은 범위의 '맞음'이
        있으면 그보다 넓은 오탐은 걸리지 않는다 (D-127·D-201). 맞음: 값 > 파일 전체 > 이 위치 > 이 열 > 이 항목 (D-84)."""
        if not self.any:
            return "", ""
        of, hit = self.of, self.hit

        def said(kind, why):
            text = LABEL[kind] + (f" — {why}" if why else "")
            return ("", text) if kind.startswith("ok_") else (text, "")
        if vh:
            for kind in ("no_locations", "locations", "ok_locations"):
                if of[kind] and (why := hit(kind, type_id, location, vh)) is not None:
                    return ("", "") if kind == "no_locations" else said(kind, why)
            if vh in self.values:
                return said("values", self.values[vh])
        if of["locations"] and (why := hit("locations", type_id, location, "")) is not None:
            return said("locations", why)
        loc = hit("ok_locations", type_id, location, "") if of["ok_locations"] else None
        col = None
        if loc is None:
            if of["file_cols"] and (why := hit("file_cols", type_id, col_key(location))) is not None:
                return said("file_cols", why)
            col = hit("ok_file_cols", type_id, col_key(location)) if of["ok_file_cols"] else None
            if col is None and of["file_types"] and (why := hit("file_types", type_id)) is not None:
                return said("file_types", why)
        if vh and vh in self.ok_values:
            return said("ok_values", self.ok_values[vh])
        if of["ok_files"] and (why := hit("ok_files")) is not None:
            return said("ok_files", why)
        if loc is not None:
            return said("ok_locations", loc)
        if col is not None:
            return said("ok_file_cols", col)
        if of["ok_file_types"] and (why := hit("ok_file_types", type_id)) is not None:
            return said("ok_file_types", why)
        return "", ""

    def wide(self, type_id: str, location: str, vh: str) -> list:
        """이 검출에 걸리는, 다른 검출에도 걸릴 수 있는 답 모두: [(갈래, 열쇠)]. 답을 지울 때 그 답째 지울지 이 자리만 뺄지 정하는 데 쓴다."""
        out = [(k, (vh,)) for k, box in (("values", self.values), ("ok_values", self.ok_values)) if vh and vh in box]
        same = {"locations": (type_id, location, ""), "ok_locations": (type_id, location, ""), "file_types": (type_id,),
                "ok_file_types": (type_id,), "ok_files": ()}
        for kind, box in self.of.items():
            if box and kind != "no_locations":
                key = same[kind] if kind in same else (type_id, col_key(location))
                if self.hit(kind, *key) is not None:
                    out.append((kind, key))
        return out


# ------------------------------------------------------------------ 검사한 결과에 답만 다시 적용
def all_listed(res: dict) -> bool:
    """찾은 것이 모두 줄로 적혀 있는가. 상세 상한에 걸리면 건수는 다 세지만 줄은 앞쪽만 남는다 (D-127·D-215)."""
    fp = sum(1 for x in res["findings"] if x.get("fp"))
    return fp == res.get("fp_count", 0) and len(res["findings"]) - fp == res["total"]


def unchanged(rows, exc: dict, size: int, sha: Callable[[], str]) -> bool:
    """이 줄들에 적힌 답이 지금의 답과 같은가."""
    judge = Answers(exc, size, sha).judge
    return all(judge(x["type_id"], x["location"], x.get("vh") or "") == (x.get("fp") or "", x.get("ok") or "") for x in rows)


def _add(box: dict, key, n: int):
    n += box.get(key, 0)
    if n > 0:
        box[key] = n
    else:
        box.pop(key, None)


def _record(x) -> tuple:
    return x.get("zi", -1), x.get("zj", -1), x["record_id"]


def _types_by_record(rows) -> dict:
    """표의 행마다 답(오탐)으로 빠지지 않은 항목. 표지 없는 13자리 가운데 명단이 아니라고 드러난 묶음은 검사할 때처럼 세지 않는다 (loose13)."""
    out, loose = {}, {}
    for x in rows:
        r = _record(x)
        if not x.get("fp"):
            out.setdefault(r, set()).add(x["type_id"])
        if x["type_id"] in ("rrn", "frn"):
            why = next((e for e in x["evidence"] if e.startswith(OFF_HEAD)), None)
            loose.setdefault((r, x["type_id"]), set()).add((why, x["column"]) if why else None)
    for (r, t), marks in loose.items():
        if len(marks) == 1 and None not in marks:
            out.get(r, set()).discard(t)
    return out


def pii_file(res: dict, rows: dict, need: int):
    """개인정보파일 가능성 (법 제2조제4호): 표 형식에서 같은 항목이 일정 행 이상 되풀이. rows: {항목: 그 항목이 나온 행 수} —
    답을 고칠 때 파일을 다시 읽지 않고 다시 정할 수 있게 결과에도 적어 둔다."""
    if rows or "type_rows" in res:
        res["type_rows"] = dict(rows)
    hit = sorted((t for t, n in rows.items() if n >= need), key=lambda t: (-rows[t], _ORDER[t]))      # 실행마다 차례가 달라지지 않게
    res["is_pii_file"] = bool(hit)
    if hit:
        res["pii_file_reason"] = ", ".join(f"{TYPE_NAMES[t]} {rows[t]}행" for t in hit)
    else:
        res.pop("pii_file_reason", None)


def reapply(res: dict, exc: dict, sha: Callable[[], str], need_rows: int = 10) -> tuple:
    """파일을 다시 읽지 않고, 적어 둔 검출에 지금의 답을 다시 적용한 새 결과를 만든다 (원래 결과는 고치지 않음 — 뒤에서 보관 중일 수 있음).
    돌려주는 것: (새 결과, 정확한가). 줄로 적히지 않은 검출이 있으면 넓은 범위의 답(값·열·항목·파일 전체)이 그 검출에도 걸리는지
    알 수 없으므로 False — 보이는 줄에는 적용해 두고, 부르는 쪽이 나중에 다시 검사한다."""
    from .scanner import _finish, _max_risk
    judge = Answers(exc, res["size"], sha).judge
    rows = compact_findings(res["findings"])
    table = (res.get("real_ext") or res.get("ext")) in TABLE_EXT
    new = dict(res, findings=[], counts=dict(res["counts"]), grade_counts=dict(res["grade_counts"]), fp_types=dict(res.get("fp_types") or {}))
    touched, narrow, same = set(), True, True
    for x in rows:
        old = x.get("fp") or "", x.get("ok") or ""
        now = judge(x["type_id"], x["location"], x.get("vh") or "")
        if now == old:
            new["findings"].append(x)
            continue
        same = False
        narrow = narrow and all("(이 위치)" in t or not t for t in old + now)
        d = {k: v for k, v in dict(x, fp=now[0]).items() if k != "ok"}
        new["findings"].append(CFinding(dict(d, ok=now[1]) if now[1] else d))
        new["ok_count"] = new.get("ok_count", 0) + bool(now[1]) - bool(old[1])
        n = bool(old[0]) - bool(now[0])                 # +1 오탐에서 돌아옴, -1 오탐으로 뺌
        if n:
            touched.add(_record(x))
            _add(new["counts"], x["type_id"], n)
            new["grade_counts"][x["grade"]] += n
            new["a_count"] = new.get("a_count", 0) + (n if x["category"] == "A" else 0)
            new["fp_count"] = new.get("fp_count", 0) - n
            _add(new["fp_types"], x["type_id"], -n)
    exact = narrow or all_listed(res)
    if touched:
        if table:
            per = dict(res.get("type_rows") or {})
            if "type_rows" in res:
                was, now = (_types_by_record(x for x in L if _record(x) in touched) for L in (rows, new["findings"]))
                for r in touched:
                    for t in was.get(r, set()) ^ now.get(r, set()):
                        _add(per, t, 1 if t in now.get(r, ()) else -1)
            else:                                       # 0.5.49까지의 결과: 행 수를 적어 두지 않아 줄에서 다시 센다
                for types in _types_by_record(new["findings"]).values():
                    for t in types:
                        per[t] = per.get(t, 0) + 1
                exact = exact and all_listed(res)
            pii_file(new, per, need_rows)
        new["max_risk"] = _max_risk(new, new["findings"])
    if new["status"] not in ("cannot", "excepted", "removed"):
        spent = new["elapsed"]
        _finish(new, 0, cases=False)
        new["elapsed"] = spent
    if "exc_sig" in new and all_listed(res):            # 줄로 적지 않은 검출이 있으면 옛 지문 그대로 — 다음 검사가 새로 읽게
        new["exc_sig"] = exc_sig(exc, res["size"])
    if new.get("zparts") and not (same and all_listed(res)):
        del new["zparts"]                               # 나눠 검사한 부분의 보관본(D-137)은 옛 답으로 센 것 — 다음 검사에서 처음부터
    return new, exact
