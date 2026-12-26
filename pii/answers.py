"""사람의 답(맞음·오탐)을 검출 하나하나에 적용하는 규칙과, 검사한 결과에 답만 다시 적용하기 (D-257).

검사할 때(scanner.scan_file)와 답한 뒤 결과를 고칠 때(reapply)가 같은 규칙을 쓴다. 전에는 답할 때마다 파일을 다시 검사해
큰 파일이면 한 번 답하고 몇 초씩 기다려야 했다.

답만 다시 적용한 결과는 그 답으로 처음부터 다시 검사한 결과와 같아야 한다 (D-264). 그래서
- 검사할 때 뺀 줄(사건번호 목록, 명단이 아닌 13자리, 최소 등급보다 낮은 것)도 버리지 않고 결과에 따로 둔다(hid). 값이나 자리를 골라 한 답이
  걸리면 그 줄이 나오고, 답을 지우면 다시 빠진다. 열·항목·파일 전체에 한 답은 보이는 줄을 보고 한 것이라 뺀 줄에는 걸리지 않는다.
- 많이 나와 앞쪽만 적은 파일은 적지 않은 검출에 걸릴 수 있는 답의 지문(rest)을 함께 적어 두고, 그것이 달라지면 다시 읽을 파일로 알린다."""
from __future__ import annotations

from collections import Counter
from typing import Callable, Optional

from .compact import CFinding
from .detectors import TYPE_NAMES
from .extractors import TABLE_EXT
from .locs import col_key
from .loose13 import BARE_DROP, CASE_DROP, LOW, OFF_HEAD
from .session_store import exc_sig, of_size, sig

_ORDER = {t: i for i, t in enumerate(TYPE_NAMES)}
# 답 기록의 갈래 → 결과에 적는 문구
LABEL = {"values": "오탐(항상 제외)", "locations": "오탐(이 위치)", "file_cols": "오탐(이 열의 이 항목 모두)",
         "file_types": "오탐(이 파일의 이 항목 모두)",
         "ok_values": "개인정보 맞음(어디서나)", "ok_files": "개인정보 맞음(파일 전체)", "ok_locations": "개인정보 맞음(이 위치)",
         "ok_file_cols": "개인정보 맞음(이 열의 이 항목 모두)", "ok_file_types": "개인정보 맞음(이 파일의 이 항목 모두)"}
_PICKED = tuple(LABEL[k] for k in ("values", "locations", "ok_values", "ok_locations"))
HID_MAX = 2000               # 파일 하나에 들고 있는 뺀 줄의 수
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


# ------------------------------------------------------------------ 적은 줄과 뺀 줄
def picked(said: str) -> bool:
    """값이나 자리를 골라 한 답인가 (넓은 답은 False)"""
    return said.startswith(_PICKED)


def said(x) -> tuple:
    return x.get("fp") or "", x.get("ok") or ""


def shown(x) -> bool:
    """결과에 적는 줄인가. 검사할 때 뺄 것으로 정해진 줄(gone)은 값이나 자리를 골라 답했을 때만 적는다."""
    return not x.get("gone") or picked(x.get("fp") or x.get("ok") or "")


def rank(x) -> int:
    """상세 상한에서 자리를 먼저 차지하는 차례: 답하지 않은 것, 맞다고 한 것, 아니라고 한 것"""
    return 2 if x.get("fp") else 1 if x.get("ok") else 0


def _blank(x):
    """답이 없는 줄. 뺀 줄에 걸린 넓은 답은 적지 않는다 — 답을 바꿔도 뺀 줄은 그대로다."""
    return with_answer(x, ("", "")) if x.get("fp") or x.get("ok") else x


def with_answer(x, now: tuple):
    d = {k: v for k, v in dict(x, fp=now[0]).items() if k != "ok"}
    if now[1]:
        d["ok"] = now[1]
    return CFinding(d) if type(x) is CFinding else d


def weave(res: dict) -> list:
    """적은 줄과 뺀 줄을 읽은 차례로 늘어놓는다. lay 의 반대."""
    rows, hid = res.get("findings") or [], res.get("hid")
    if not hid:
        return list(rows)
    out, k = [], 0
    for i, x in enumerate(rows):
        while k < len(hid) and hid[k][0] <= i:
            out.append(hid[k][1])
            k += 1
        out.append(x)
    return out + [x for _, x in hid[k:]]


def lay(res: dict, rows: list, cap: Optional[int] = None, hid_max: Optional[int] = None) -> bool:
    """읽은 차례로 늘어놓은 줄을 적을 줄(findings)과 뺀 줄(hid: [앞에 있는 적은 줄의 수, 줄])로 나눠 res 에 넣는다.
    cap: 상세 상한 — 답하지 않은 것부터 적고(rank), 차례는 그대로 둔다 (D-127 N-1). '아님'이 아닌 검출이 잘렸으면 True.
    여러 번 나눠 불러도 한 번에 부른 것과 같다 — 압축을 나눠 검사해도 결과가 같은 근거 (D-215)."""
    out, hid, lost, cut, room = [], [], set(res.get("hid_more") or ()), False, None
    hid_max = HID_MAX if hid_max is None else hid_max
    if cap is not None and len(rows) > cap:
        n, left, room = Counter(rank(x) for x in rows if shown(x)), cap, []
        cut = n[0] + n[1] > cap
        for r in range(3):
            room.append(min(left, n[r]))
            left -= room[r]
    for x in rows:
        if not shown(x):
            if len(hid) < hid_max:
                hid.append([len(out), _blank(x)])
            else:
                lost.add(x["type_id"])
            continue
        if room is not None:
            r = rank(x)
            if not room[r]:
                continue
            room[r] -= 1
        out.append(x)
    res["findings"] = out
    for k, v in (("hid", hid), ("hid_more", sorted(lost))):
        if v:
            res[k] = v
        else:
            res.pop(k, None)
    return cut


def unlisted(res: dict) -> set:
    """줄로 적혀 있지 않은 것이 있는 항목. 상세 상한에 걸리면 건수는 다 세지만 줄은 앞쪽만 남는다 (D-127·D-215)."""
    per, more = Counter(res.get("counts") or {}), set(res.get("hid_more") or ())
    per.update(res.get("fp_types") or {})
    if sum(per.values()) <= len(res["findings"]):          # 거의 모든 파일 — 줄을 하나씩 세지 않음
        return more
    n = Counter(x["type_id"] for x in res["findings"])
    return more | {t for t, k in per.items() if k > n[t]}


def note_rest(res: dict, exc: dict, sha: Callable[[], str]) -> None:
    """검사가 끝남: 줄로 적지 않은 것에 걸릴 수 있는 답의 지문을 적어 둔다."""
    res["rest"] = _rest(res, unlisted(res), exc, sha)


def _rest(res: dict, types: set, exc: dict, sha: Callable[[], str]) -> str:
    """줄로 적지 않은 것(types: 그 항목)에 걸릴 수 있는 답의 지문 — 이 항목의 값에 한 답 모두, 이 파일에 한 넓은 답,
    적은 줄 어디에도 맞지 않는 자리의 답. 그런 것이 없는 파일이면 빈 글자."""
    if not types:
        return ""
    by, mine, known = exc.get("by"), [], None
    for kind, rules in of_size(exc, res["size"]).items():
        for x in rules if kind != "files" else ():
            t = x.get("type_id")
            if (t is None or t in types) and x["sha"] == sha():
                if x.get("vh"):
                    known = known or {(y["type_id"], y["location"], y.get("vh")) for y in weave(res)}
                    if (t, x["location"], x["vh"]) in known:
                        continue
                mine.append([kind, t, x.get("location"), x.get("col"), x.get("vh")])
    return sig([sorted(mine, key=str), exc.get("vals", "") if by is None else sorted((t, by[t]) for t in types if t in by)])


# ------------------------------------------------------------------ 검사한 결과에 답만 다시 적용
def unchanged(rows, exc: dict, size: int, sha: Callable[[], str]) -> bool:
    """이 줄들에 적힌 답이 지금의 답과 같은가."""
    judge = Answers(exc, size, sha).judge
    return all(_now(judge, x) == said(x) for x in rows)


def _now(judge, x) -> tuple:
    """지금의 답. 뺄 것으로 정해진 줄에는 넓은 답이 걸리지 않는다."""
    a = judge(x["type_id"], x["location"], x.get("vh") or "")
    return a if not x.get("gone") or picked(a[0] or a[1]) else ("", "")


def _tally(res: dict, x, n: int) -> None:
    """줄 하나의 몫을 건수에서 빼거나(-1) 더한다(+1)."""
    t = x["type_id"]
    if not shown(x):
        if x["gone"] != LOW:                            # 뺀 후보의 수 (D-157) — 최소 등급 때문에 뺀 것은 세지 않음
            _add(res["dropped"], x["gone"], n)
    elif x.get("fp"):
        res["fp_count"] = res.get("fp_count", 0) + n
        _add(res["fp_types"], t, n)
    else:
        _add(res["counts"], t, n)
        res["grade_counts"][x["grade"]] += n
        res["a_count"] = res.get("a_count", 0) + (n if x["category"] == "A" else 0)
        res["ok_count"] = res.get("ok_count", 0) + (n if x.get("ok") else 0)


def _add(box: dict, key, n: int):
    n += box.get(key, 0)
    if n > 0:
        box[key] = n
    else:
        box.pop(key, None)


def _record(x) -> tuple:
    return x.get("zi", -1), x.get("zj", -1), x["record_id"]


def types_by_record(rows) -> dict:
    """표의 행마다 답(오탐)으로 빠지지 않은 항목. 명단이 아니라고 드러난 묶음의 13자리는 검사할 때처럼 세지 않는다 (loose13.close)."""
    out: dict = {}
    for x in rows:
        if not x.get("fp") and shown(x) and not (x["type_id"] in ("rrn", "frn") and any(e.startswith(OFF_HEAD) for e in x["evidence"])):
            out.setdefault(_record(x), set()).add(x["type_id"])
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
    돌려주는 것: (새 결과, 정확한가). 줄로 적지 않은 검출에도 걸릴 수 있는 답이 바뀌었거나, 보이는 줄에는 모두 답했는데 적지 않은 것이 남아
    있으면 False — 보이는 줄에는 적용해 두고, 부르는 쪽이 다시 검사한다."""
    from .scanner import _finish, _max_risk
    judge, hidden = Answers(exc, res["size"], sha).judge, unlisted(res)
    old = [x if type(x) is CFinding else CFinding(x) for x in weave(res)]
    new = dict(res, counts=dict(res["counts"]), grade_counts=dict(res["grade_counts"]), fp_types=dict(res.get("fp_types") or {}),
               dropped=dict(res.get("dropped") or {}))
    rows, touched = [], set()
    for x in old:
        now = _now(judge, x)
        if now != said(x):
            touched.add(_record(x))
            _tally(new, x, -1)
            x = with_answer(x, now)
            _tally(new, x, 1)
        rows.append(x)
    if not new["dropped"]:
        del new["dropped"]
    lay(new, rows)
    exact = True
    if touched:
        if (res.get("real_ext") or res.get("ext")) in TABLE_EXT:
            per = dict(res.get("type_rows") or {})
            if "type_rows" in res:
                was, now = (types_by_record(x for x in L if _record(x) in touched) for L in (old, rows))
                for r in touched:
                    for t in was.get(r, set()) ^ now.get(r, set()):
                        _add(per, t, 1 if t in now.get(r, ()) else -1)
            else:                                       # 0.5.49까지의 결과: 행 수를 적어 두지 않아 줄에서 다시 센다
                for types in types_by_record(rows).values():
                    for t in types:
                        per[t] = per.get(t, 0) + 1
                exact = not hidden
            pii_file(new, per, need_rows)
        new["max_risk"] = _max_risk(new, new["findings"])
    if new["status"] not in ("cannot", "excepted", "removed"):
        spent = new["elapsed"]
        _finish(new, 0)
        new["elapsed"] = spent
    if "rest" not in res:                               # 0.5.50까지의 결과: 뺀 줄이 무엇이었는지, 적지 않은 것에 어떤 답이 걸려 있었는지 모른다
        exact = exact and not hidden and not {BARE_DROP, CASE_DROP} & set(res.get("dropped") or ())
    elif hidden:
        exact = exact and _rest(new, hidden, exc, sha) == res["rest"] and (
            new["total"] <= new.get("ok_count", 0) or any(not rank(x) for x in new["findings"]))
    if "exc_sig" in new:
        new["exc_sig"] = exc_sig(exc, res["size"]) if exact else ""         # 정확하지 않으면 어떤 답과도 다르게 — 되돌렸을 때도 다시 맞춰 보고, 다음 검사는 새로 읽게
    if new.get("zparts") and (touched or not exact):
        del new["zparts"]                               # 나눠 검사한 부분의 보관본(D-137)은 옛 답으로 센 것 — 다음 검사에서 처음부터
    return new, exact
