"""표지도 붙임표도 없이 적힌 13자리를 한 파일 안에서 같은 꼴끼리 모아 보고 등급을 정한다 (D-241, BACKLOG B-43·B-57).

검증번호는 아무 숫자나 열에 하나쯤 우연히 맞는다. 그래서 날짜(여섯 자리)와 금액(일곱 자리)이 나란히 적힌 줄이나 13자리 일련번호는
값 하나만 보아서는 주민등록번호와 가를 수 없다. 같은 꼴(표는 같은 열)로 적힌 번호를 모두 세면 가를 수 있다 — 주민등록번호 명단이면 거의 다
맞고, 다른 숫자의 목록이면 열에 하나쯤만 맞는다.

- 주민·외국인이라는 표지가 붙은 값, 붙임표로 쓴 값은 이 판단에 넣지 않는다(등급을 바꾸지 않음).
- 2020년 10월 이후 출생 모양은 검증번호가 없는 새 체계라 세는 데 넣지 않는다.
- 흔한 이름이 함께 적힌 줄(행)은 따로도 센다. 진짜 명단이 다른 숫자와 한 파일이나 한 열에 섞여 있어도 명단은 명단으로 남고,
  명단을 뺀 나머지끼리 다시 견준다 (D-251).
- 등급만 낮춘다('확실'·'가능성 높음' → '의심'). 근거에 까닭과 개수를 적는다. 빼는 것은 하나뿐 — 표지가 없고 검증번호까지 틀려서 바로
  뺄 값(D-210·D-244)인데 쪽에 '신분'·'생년월일' 같은 넓은 말이 있어 남겨 둔 것이, 세어 보니 명단이 아닐 때 (D-251).
  '외국인'이 적힌 쪽의 외국인등록번호 꼴은 빼지 않는다 — 요즘 발급하는 번호에 검증번호가 있는지 공식 자료로 확인하지 못했다 (PLAN T-07).

법원 사건번호 목록인지도 여기서 함께 정한다 (D-209): 차량 표지 없는 '번호판 모양'이 한 파일에 여러 건인데 글자가 거의 다 구·누·두면 행정사건
번호다. 번호판 글자는 32가지가 고르게 섞여, 진짜 번호판 5건 이상이 이렇게 몰릴 확률은 십만 분의 1보다 작다.

무엇을 뺄지는 사람의 답과 관계없이 정한다 — 답하는 차례에 따라 결과가 달라지지 않게. 뺄 줄에는 까닭을 적어 두기만 하고(gone), 값이나 자리를 골라
답한 줄은 남긴다 (answers.shown, D-264).

파일을 나눠 검사하거나(partscan) 멈췄다 이어서 검사해도 결과가 같도록, 순서와 관계없이 더할 수 있는 값만 들고 있다.
들고 있는 것은 값 지문(HMAC)과 개수뿐이고 원래 값은 없다."""
from __future__ import annotations

import re
from typing import Callable, Optional

from .locs import col_key

LIST_MIN, LIST_SHARE = 3, 0.8        # 서로 다른 번호가 이만큼 이상이고 이 비율 이상 맞으면 주민등록번호 명단으로 봄 (우연이면 셋 다 맞을 확률이 0.001 쯤)
OFF_MIN, OFF_SHARE = 10, 0.3         # 이만큼 이상인데 맞는 것이 이 비율 이하면 명단이 아님 (우연히 맞는 비율은 0.1 쯤)
OUT_SHARE = 0.5                      # 셋 이상인데 맞는 것이 절반 이하면 진짜 명단에 섞인 오타로 볼 수 없음 (명단이면 거의 다 맞음)
SAMPLE = 1000                        # 묶음마다 들고 있는 서로 다른 번호의 수 — 넘으면 지문이 작은 것부터 (순서와 관계없이 같은 표본)

BARE13 = "붙임표·표지 없이 적은 13자리"
BARE_DROP = "표지·붙임표 없는 13자리 + 검증번호 불일치"          # 결과의 '뺀 후보' 사유
OFF_HEAD = "표지 없이 적힌 같은 꼴 번호"
ALONE = "6자리와 7자리가 떨어져 있고 주민·외국인등록번호라는 표지가 없음 — 날짜와 금액일 수 있음"

CASE_MIN = 5                         # 이 건수 이상이고
CASE_SHARE = 0.8                     # 이 비율 이상이 행정사건 부호(구·누·두)면 번호판이 아니라 사건번호 목록
CASE_DROP = "법원 사건번호"
LOW = "-"                            # 뺀 까닭: 등급을 낮추니 설정의 최소 등급보다 낮음 ('뺀 후보'로 세지 않음)
_PLATE_CASE = re.compile(r"(\d\d)([가-힣])\*\*\d\d")


def _least(v: dict) -> dict:
    return v if len(v) <= SAMPLE else {k: v[k] for k in sorted(v)[:SAMPLE]}


def _is_list(v: dict) -> bool:
    """서로 다른 번호가 셋 이상이고 거의 다 맞음 — 주민등록번호 명단"""
    return len(v) >= LIST_MIN and sum(v.values()) >= LIST_SHARE * len(v)


def _union(vs) -> dict:
    out: dict = {}
    for v in vs:
        out.update(v)
    return _least(out)


def _less(box: dict, key, n: int) -> None:
    left = box.get(key, 0) - n
    if left:
        box[key] = left
    else:
        box.pop(key, None)


class Loose13:
    def __init__(self, keep_suspect: bool = True):
        self.keep = keep_suspect           # 설정의 최소 등급이 '의심'보다 높으면 낮춘 것은 결과에서 뺌
        # 묶음 이름 '꼴·쪽의 말·이름|열' → {"v": {지문: 맞음}, "c": {"항목|갈래|등급|사람 답": 건수}}
        # 꼴 s 떨어져 있음·b 붙어 있음 / + 쪽에 번호의 이름이 적힘 / n 같은 줄에 흔한 이름이 있음
        # 갈래 A 떨어져 있고 표지가 전혀 없음 — 명단이라는 증거가 없으면 '의심'까지 / B 명단이 아니라고 드러날 때만 낮춤 /
        #      a·b 그 가운데 검증번호까지 틀려서(BARE13) 명단이 아니면 뺄 수 있는 것 / c 사건번호 꼴인 차량번호(묶음 이름은 빈 글자)
        # 사람 답 ok 맞음·fp 아님 — 값이나 자리를 골라 한 답이면 큰 글자(OK·FP): 뺄 묶음에 들어도 남는다
        # 묶음 "" 에는 그 밖에 "n" 차량 표지 없는 번호판 모양의 수, "r" {"항목·검출마다 갈래와 묶음 이름": 그런 표의 행 수}
        self.groups: dict = {}

    def _group(self, key: str) -> dict:
        g = self.groups.get(key)
        if g is None:
            g = self.groups[key] = {"v": {}, "c": {}}
        return g

    def may_drop(self, mark: str) -> bool:
        """파일을 다 읽은 뒤 결과에서 빠질 수 있는 갈래인가"""
        return mark[0] in "abc" or not self.keep

    # ---------------------------------------------------------------- 세기
    def see(self, det, seg, talk: int, at: int, found: list) -> None:
        """한 단위(줄·행)에서 나온 표지·붙임표 없는 13자리(det.loose)를 세고, 검출에 묶음 이름을 단다.
        talk: 같은 쪽 앞쪽에 적힌 말(detectors.id_talk) — 한글·PDF 표는 열 제목이 값과 이어지지 않는다 (D-210). '주민등록번호' 같은 번호의
        이름이 있는 쪽의 번호는 다른 쪽의 번호와 섞어 세지 않는다. '외국인'·'생년월일' 같은 넓은 말은 흔해서 그렇게 하지 않는다 (D-251)."""
        from .detectors import TALK_FOREIGN, TALK_NAME, has_common_name
        ours = {(f.start, f.end): f for f in found if f.type_id in ("rrn", "frn")}
        named = bool(talk & TALK_NAME)
        head = ("+" if named else "") + ("n" if has_common_name(seg.text) else "")
        for (s, e), (tid, spaced, expect, ok, word) in det.loose.items():
            col = ""
            if seg.cells:
                col = col_key(seg.locate(s, e)[0])
            key = f"{'s' if spaced else 'b'}{head}|{col}"
            g, f = self._group(key), ours.get((s, e))
            if expect:
                v = g["v"]
                v[(f.vh if f is not None else det.fingerprint(tid, seg.text[s:e])) or f"#{seg.zidx}:{at}:{s}"] = int(ok)
                if len(v) > 2 * SAMPLE:
                    g["v"] = _least(v)
            if f is not None:
                kind = "A" if spaced and not word and not named else "B"
                if BARE13 in f.evidence and not named and not (tid == "frn" and talk & TALK_FOREIGN):
                    kind = kind.lower()
                f.group = kind + key

    def plate(self, f, year: int) -> None:
        """차량 표지 없는 번호판 모양 하나를 세고, 행정사건 번호 꼴('25구**34')이면 갈래를 단다. year: 올해의 끝 두 자리"""
        from .detectors import CASE_ADMIN
        g = self._group("")
        g["n"] = g.get("n", 0) + 1
        m = _PLATE_CASE.fullmatch(f.masked)
        if m and m.group(2) in CASE_ADMIN and (int(m.group(1)) <= year or int(m.group(1)) >= 48):
            f.group = "c"

    def count(self, f, said: str) -> None:
        """갈래가 있는 검출 하나. said: 사람 답"""
        c = self._group(f.group[1:])["c"]
        k = f"{f.type_id}|{f.group[0]}|{f.grade}|{said}"
        c[k] = c.get(k, 0) + 1

    def count_row(self, marks: dict) -> None:
        """표의 한 행. marks: {항목: '아님'이라고 답하지 않은 검출마다 갈래와 묶음 이름, 값·자리를 골라 답한 것은 앞에 '!'} —
        한 행에서 나온 것이 모두 빠지거나 명단이 아니라고 드러나면 '개인정보파일 가능성'의 행 수에서 뺀다."""
        for t, L in marks.items():
            if all(L):
                r = self._group("").setdefault("r", {})
                k = "\n".join([t, *sorted(set(L))])
                r[k] = r.get(k, 0) + 1

    # ---------------------------------------------------------------- 나눠 검사·이어서 검사
    def dump(self) -> dict:
        return {k: {**g, "v": dict(_least(g["v"])), "c": dict(g["c"]), **({"r": dict(g["r"])} if "r" in g else {})} for k, g in self.groups.items()}

    def merge(self, groups: Optional[dict]) -> None:
        for key, o in (groups or {}).items():
            g = self._group(key)
            g["v"].update(o.get("v") or {})
            g["v"] = _least(g["v"])
            for part in ("c", "r"):
                for k, n in (o.get(part) or {}).items():
                    box = g.setdefault(part, {})
                    box[k] = box.get(k, 0) + n
            if "n" in o:
                g["n"] = g.get("n", 0) + o["n"]

    # ---------------------------------------------------------------- 판정
    def close(self, res: dict, rows_by_type: Optional[dict] = None) -> tuple:
        """파일(압축·메일은 안의 파일) 하나가 끝남: 묶음마다 판정해 res 의 건수와 표의 행 수를 고친다. 묶음은 비운다.
        돌려주는 것: (검출 줄 하나를 고치는 함수, {항목: 결과에서 뺀 수}). 함수는 등급·근거를 고치고, 뺄 묶음의 줄에는 까닭을 적는다(gone) —
        그 줄이 남는지는 answers.shown 이 정한다. 고칠 묶음이 없으면 (None, {})."""
        from .detectors import TYPE_MAP
        groups, self.groups = self.groups, {}
        if not groups:
            return None, {}
        off, alone, out = self._judge(groups)
        extra = groups.get("") or {"c": {}}
        cases = sum(extra["c"].values())
        is_case = cases >= CASE_MIN and cases >= CASE_SHARE * extra["n"]
        keep, gone = self.keep, {}

        def fate(mark: str, grade: str) -> tuple:
            """(결과에서 뺄 까닭, 등급을 낮출 근거)"""
            kind, key = mark[0], mark[1:]
            if kind == "c":
                return CASE_DROP if is_case else "", ""
            low = off.get(key) or (ALONE if kind in "Aa" and key in alone else "")
            if kind in "ab" and key in out:
                return BARE_DROP, low
            return LOW if low and grade != "suspect" and not keep else "", low
        for key, g in groups.items():
            for name, n in g["c"].items():
                tid, kind, grade, said = name.split("|")
                drop, low = fate(kind + key, grade)
                if drop and not said.isupper():                    # 값이나 자리를 골라 답한 줄은 빼지 않음
                    gone[tid] = gone.get(tid, 0) + n
                    if drop != LOW:
                        res["dropped"] = {**(res.get("dropped") or {}), drop: (res.get("dropped") or {}).get(drop, 0) + n}
                    if said == "fp":
                        res["fp_count"] -= n
                        _less(res["fp_types"], tid, n)
                        continue
                    res["ok_count"] -= n if said == "ok" else 0
                    res["a_count"] -= n if TYPE_MAP[tid].category == "A" else 0
                    res["grade_counts"][grade] -= n
                    _less(res["counts"], tid, n)
                elif low and grade != "suspect" and said.lower() != "fp":
                    res["grade_counts"][grade] -= n
                    res["grade_counts"]["suspect"] += n
        for name, n in (extra.get("r") or {}).items() if rows_by_type is not None else ():
            tid, *marks = name.split("\n")
            for m in marks:
                drop, low = fate(m.lstrip("!"), "")
                if (m[0] == "!" or not drop) and not low.startswith(OFF_HEAD):       # 이 행에 남는 것이 있음 (answers.types_by_record 와 같은 기준)
                    break
            else:
                _less(rows_by_type, tid, n)

        def fix(row: dict) -> dict:
            mark = row.get("_l")
            if mark is None:
                return row
            row = {k: v for k, v in row.items() if k != "_l"}    # 새 사전 — 이어서 검사용으로 남긴 줄을 바꾸지 않게
            drop, low = fate(mark, row["grade"])
            if low:
                row["grade"], row["evidence"] = "suspect", list(row["evidence"]) + [low]
            if drop:
                row["gone"] = drop
            return row
        return fix, gone

    @staticmethod
    def _judge(groups: dict) -> tuple:
        """(명단이 아니라고 드러난 묶음 → 근거, 명단이라는 증거가 없는 떨어진 꼴의 묶음, 검증번호까지 틀린 값을 뺄 묶음).
        이름이 함께 적힌 줄의 묶음과 나머지는 먼저 합쳐 보고, 합쳐서 명단이 아니면 그 가운데 저 혼자 명단인 것을 뺀 나머지로 정한다 (D-251)."""
        off, alone, out, same = {}, set(), set(), {}
        for key in filter(None, groups):
            head, col = key.split("|", 1)
            same.setdefault((head.rstrip("n"), col), []).append(key)
        for (head, _), keys in same.items():
            v = _union(groups[k]["v"] for k in keys)
            if _is_list(v):
                continue
            if len(keys) > 1:
                keys = [k for k in keys if not _is_list(_least(groups[k]["v"]))]
                v = _union(groups[k]["v"] for k in keys)
            n, k = len(v), sum(v.values())
            if n >= OFF_MIN and k <= OFF_SHARE * n:
                why = f"{OFF_HEAD} {n:,}개 가운데 {k:,}개만 검증번호가 맞음 — 날짜와 금액이나 일련번호일 수 있음"
                off.update(dict.fromkeys(keys, why))
            elif head[0] == "s" and not _is_list(v):
                alone.update(keys)
            if "+" not in head and n >= LIST_MIN and k <= OUT_SHARE * n:
                out.update(keys)
        return off, alone, out
