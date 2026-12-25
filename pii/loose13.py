"""표지도 붙임표도 없이 적힌 13자리를 한 파일 안에서 같은 꼴끼리 모아 보고 등급을 정한다 (D-241, BACKLOG B-43·B-57).

검증번호는 아무 숫자나 열에 하나쯤 우연히 맞는다. 그래서 날짜(여섯 자리)와 금액(일곱 자리)이 나란히 적힌 줄이나 13자리 일련번호는
값 하나만 보아서는 주민등록번호와 가를 수 없다. 같은 꼴(표는 같은 열)로 적힌 번호를 모두 세면 가를 수 있다 — 주민등록번호 명단이면 거의 다
맞고, 다른 숫자의 목록이면 열에 하나쯤만 맞는다.

- 주민·외국인이라는 표지가 붙은 값, 붙임표로 쓴 값은 이 판단에 넣지 않는다(등급을 바꾸지 않음).
- 2020년 10월 이후 출생 모양은 검증번호가 없는 새 체계라 세는 데 넣지 않는다.
- 지우지 않는다. '확실'·'가능성 높음'을 '의심'으로 낮추고 근거에 까닭과 개수를 적는다.

파일을 나눠 검사하거나(partscan) 멈췄다 이어서 검사해도 결과가 같도록, 순서와 관계없이 더할 수 있는 값만 들고 있다.
들고 있는 것은 값 지문(HMAC)과 개수뿐이고 원래 값은 없다."""
from __future__ import annotations

from typing import Callable, Optional

LIST_MIN, LIST_SHARE = 3, 0.8        # 서로 다른 번호가 이만큼 이상이고 이 비율 이상 맞으면 주민등록번호 명단으로 봄 (우연이면 셋 다 맞을 확률이 0.001 쯤)
OFF_MIN, OFF_SHARE = 10, 0.3         # 이만큼 이상인데 맞는 것이 이 비율 이하면 명단이 아님 (우연히 맞는 비율은 0.1 쯤)
SAMPLE = 1000                        # 묶음마다 들고 있는 서로 다른 번호의 수 — 넘으면 지문이 작은 것부터 (순서와 관계없이 같은 표본)

ALONE = "6자리와 7자리가 떨어져 있고 주민·외국인등록번호라는 표지가 없음 — 날짜와 금액일 수 있음"


def _least(v: dict) -> dict:
    return v if len(v) <= SAMPLE else {k: v[k] for k in sorted(v)[:SAMPLE]}


class Loose13:
    def __init__(self, keep_suspect: bool = True):
        self.keep = keep_suspect           # 설정의 최소 등급이 '의심'보다 높으면 낮춘 것은 결과에서 뺌
        self.groups: dict = {}             # 꼴|열 → {"v": {지문: 맞음}, "c": {"항목|갈래|등급|사람 답": 건수}, "r": {"항목|갈래": 표의 행 수}}

    def _group(self, key: str) -> dict:
        g = self.groups.get(key)
        if g is None:
            g = self.groups[key] = {"v": {}, "c": {}, "r": {}}
        return g

    # ---------------------------------------------------------------- 세기
    def see(self, det, seg, talk: bool, at: int, found: list) -> None:
        """한 단위(줄·행)에서 나온 표지·붙임표 없는 13자리(det.loose)를 세고, 검출에 묶음 이름을 단다.
        talk: 같은 쪽 앞쪽에 '주민등록번호·생년월일' 같은 말이 있음 — 한글·PDF 표는 열 제목이 값과 이어지지 않는다 (D-210).
        그런 쪽의 번호는 다른 쪽의 번호와 섞어 세지 않는다."""
        ours = {(f.start, f.end): f for f in found if f.type_id in ("rrn", "frn")}
        for (s, e), (tid, spaced, expect, ok, word) in det.loose.items():
            col = ""
            if seg.cells:
                from .actions import col_key
                col = col_key(seg.locate(s, e)[0])
            key = ("s" if spaced else "b") + ("+|" if talk else "|") + col
            g, f = self._group(key), ours.get((s, e))
            if expect:
                v = g["v"]
                v[(f.vh if f is not None else det.fingerprint(tid, seg.text[s:e])) or f"#{seg.zidx}:{at}:{s}"] = int(ok)
                if len(v) > 2 * SAMPLE:
                    g["v"] = _least(v)
            if f is not None:
                # 갈래 A: 떨어져 있고 표지가 전혀 없음 — 명단이라는 증거가 없으면 '의심'까지. B: 명단이 아니라고 드러날 때만 낮춤
                f.group = ("A" if spaced and not word and not talk else "B") + key

    def count(self, f) -> None:
        """건수에 넣은 검출 하나."""
        c = self._group(f.group[1:])["c"]
        k = f"{f.type_id}|{f.group[0]}|{f.grade}|{'ok' if f.ok else ''}"
        c[k] = c.get(k, 0) + 1

    def count_row(self, found: list, types) -> None:
        """표의 한 행: 그 항목이 모두 한 묶음에서 나왔으면 묶음의 행 수에도 더함 ('개인정보파일 가능성'에서 뺄 때 씀)."""
        for t in ("rrn", "frn"):
            if t in types:
                keys = {f.group for f in found if f.type_id == t}
                if len(keys) == 1 and "" not in keys:
                    key = keys.pop()
                    r, k = self._group(key[1:])["r"], f"{t}|{key[0]}"
                    r[k] = r.get(k, 0) + 1

    # ---------------------------------------------------------------- 나눠 검사·이어서 검사
    def dump(self) -> dict:
        return {k: {"v": dict(_least(g["v"])), "c": dict(g["c"]), "r": dict(g["r"])} for k, g in self.groups.items()}

    def merge(self, groups: Optional[dict]) -> None:
        for key, o in (groups or {}).items():
            g = self._group(key)
            g["v"].update(o.get("v") or {})
            g["v"] = _least(g["v"])
            for part in ("c", "r"):
                for k, n in (o.get(part) or {}).items():
                    g[part][k] = g[part].get(k, 0) + n

    # ---------------------------------------------------------------- 판정
    def close(self, res: dict, rows_by_type: Optional[dict] = None) -> Optional[Callable]:
        """파일(압축·메일은 안의 파일) 하나가 끝남: 묶음마다 판정해 res 의 건수를 고치고, 검출 줄 하나를 고쳐 돌려주는 함수를 준다
        (결과에서 뺄 줄이면 None). 고칠 묶음이 없으면 None. 묶음은 비운다."""
        groups, self.groups = self.groups, {}
        if not groups:
            return None
        off, alone = {}, set()
        for key, g in groups.items():
            v = _least(g["v"])
            n, k = len(v), sum(v.values())
            if n >= OFF_MIN and k <= OFF_SHARE * n:
                off[key] = f"표지 없이 적힌 같은 꼴 번호 {n:,}개 가운데 {k:,}개만 검증번호가 맞음 — 날짜와 금액이나 일련번호일 수 있음"
            elif key[0] == "s" and not (n >= LIST_MIN and k >= LIST_SHARE * n):
                alone.add(key)
            for name, c in g["c"].items():
                tid, kind, grade, answered = name.split("|")
                if grade == "suspect" or not (key in off or (kind == "A" and key in alone)):
                    continue
                res["grade_counts"][grade] -= c
                if self.keep or answered:                         # 사람이 '개인정보 맞음'으로 답한 줄은 결과에서 빼지 않음
                    res["grade_counts"]["suspect"] += c
                else:
                    res["a_count"] -= c
                    res["counts"][tid] -= c
                    if not res["counts"][tid]:
                        del res["counts"][tid]
            for name, c in (g["r"] if rows_by_type is not None else {}).items():
                tid, kind = name.split("|")
                # 명단이 아니라고 드러난 묶음(과 최소 등급 때문에 결과에서 빠지는 것)은 '개인정보파일 가능성' 행 수에서도 뺌
                if key in off or (not self.keep and kind == "A" and key in alone):
                    rows_by_type[tid] = rows_by_type.get(tid, 0) - c
        keep = self.keep

        def fix(row: dict) -> Optional[dict]:
            mark = row.get("_l")
            if mark is None:
                return row
            row = {k: v for k, v in row.items() if k != "_l"}    # 새 사전 — 이어서 검사용으로 남긴 줄을 바꾸지 않게
            key = mark[1:]
            why = off.get(key) or (ALONE if mark[0] == "A" and key in alone else None)
            if why:
                if row["grade"] != "suspect":
                    if not keep and not row.get("ok") and not row.get("fp"):
                        return None
                    row["grade"] = "suspect"
                row["evidence"] = list(row["evidence"]) + [why]
            return row
        return fix
