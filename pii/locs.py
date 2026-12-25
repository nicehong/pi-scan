"""찾은 곳을 적은 글('위치')을 나누고 줄이기. 위치는 추출기가 적는다:
표 '3행, 열 '성명'' · '시트 '직원' 9행 A열 (열 '사번')' / 문서 '약 1쪽, 3번째 문단' · '슬라이드 3 노트' / 글 '9번째 줄, 3~15번째 글자' /
영상 '화면 00:01:05 (3번째 줄)' / 압축·메일 안이면 앞에 '자료/명단.txt › '."""
from __future__ import annotations

import re

SEP = " › "
_CELL = re.compile(r"^(?:(?P<doc>.*) › )?(?:(?P<sheet>시트 '.*') )?(?P<row>\d+)행"
                   r"(?:, (?P<csv>열 '.*'|\d+열)| (?P<xl>[A-Z]+열(?: \(열 '.*'\))?))$")
_HEAD = re.compile(r"열 '(.*)'")
_CHARS = re.compile(r", \d+~\d+번째 글자$")
_TIME_LINE = re.compile(r"^((?:화면|자막) [\d:]+) \(\d+번째 줄\)$")
_GROUP_AT = (re.compile(r"^(약 |)(\d+)(쪽)"), re.compile(r"^(슬라이드 )(\d+)()"), re.compile(r"^(표 )(\d+)()"),
             re.compile(r"^(본문 |이미지 글자 |)(\d+)(번째 (?:줄|문단))"))
_CLOCK = re.compile(r"^(화면|자막) ([\d:]+)")


def split(location: str) -> tuple:
    """(문서, 그 안의 위치). 압축·메일 안이 아니면 문서는 빈 글자. 열 제목에 든 ' › ' 에 속지 않는다."""
    m = _CELL.match(location)
    if m:
        doc = m["doc"] or ""
        return doc, location[len(doc) + len(SEP):] if doc else location
    doc, _, at = location.rpartition(SEP)
    return doc, at


def col_key(location: str) -> str:
    """표의 위치에서 행 번호만 뺀 '열' 이름 (D-201). CSV '3행, 열 '전화'' → '열 '전화'', 엑셀 '시트 '명단' 3행 C열 …' → '시트 '명단' C열 …'.
    압축 안의 표는 안의 경로까지 포함. 열을 알 수 없는 위치(본문·문서 표 등)는 빈 글자 — 열 단위로 처리하지 않는다."""
    m = _CELL.match(location)
    if not m or bool(m["sheet"]) != bool(m["xl"]):
        return ""
    return (m["doc"] + SEP if m["doc"] else "") + (m["csv"] or f"{m['sheet']} {m['xl']}")


def column(location: str) -> tuple:
    """표의 위치 → (사람이 읽을 열 이름, 시트 이름). 제목이 없는 열은 'C열'. 표가 아니면 빈 글자."""
    m = _CELL.match(location)
    if not m:
        return "", ""
    cell = m["csv"] or m["xl"]
    head = _HEAD.search(cell)
    return f"'{head[1]}' 열" if head and head[1].strip() else cell.split(" ")[0], (m["sheet"] or "")[4:-1]


def short(at: str) -> str:
    """줄 앞에 적을 짧은 위치: 표는 '9행', 글은 '9번째 줄', 영상은 '화면 00:01:05'."""
    m = _CELL.match(at)
    if m:
        return m["row"] + "행"
    at = _CHARS.sub("", at).replace(" (표 안)", "")
    m = _TIME_LINE.match(at)
    return m[1] if m else at


def span(places: list) -> str:
    """여러 짧은 위치를 한 마디로: '약 1~4쪽', '슬라이드 3·12', '9~57번째 줄'. 꼴이 다르면 '… 외 n곳'."""
    for shape in _GROUP_AT:
        hits = [shape.match(p) for p in places]
        if all(hits) and len({(m[1], m[3]) for m in hits}) == 1:
            nums = sorted({int(m[2]) for m in hits})
            pre, post = hits[0][1], hits[0][3]
            text = "·".join(map(str, nums)) if len(nums) < 4 and nums[-1] - nums[0] >= len(nums) else f"{nums[0]}~{nums[-1]}"
            return f"{pre}{text if len(nums) > 1 else nums[0]}{post}"
    clock = [_CLOCK.match(p) for p in places]
    if all(clock) and len({m[1] for m in clock}) == 1:
        times = [m[2] for m in clock]
        return f"{clock[0][1]} {times[0]}" + (f"~{times[-1]}" if times[-1] != times[0] else "")
    kinds = list(dict.fromkeys(places))
    return kinds[0] + (f" 외 {len(kinds) - 1}곳" if len(kinds) > 1 else "")
