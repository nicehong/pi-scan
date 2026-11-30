"""자막 파일 추출기 (PLAN 2-A): srt · vtt · sbv · smi(SAMI) · ass/ssa.
위치는 '자막 00:03:25 (12번째 줄)' — 자막이 나오는 시각과 파일의 줄 번호."""
from __future__ import annotations

import html
import re

from .base import Segment, open_text

SUB_EXT = {".srt", ".vtt", ".sbv", ".smi", ".sami", ".ass", ".ssa"}
_TS = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,:](\d{1,3})")
_TAG = re.compile(r"<[^>]+>|\{[^}]*\}")


def _hms(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _ts_to_sec(m) -> float:
    h = int(m.group(1) or 0)
    return h * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def _clean(t: str) -> str:
    return html.unescape(_TAG.sub(" ", t)).replace("\\N", " ").replace("\\n", " ").strip()


def extract_subtitle(path: str, settings: dict):
    fh, _ = open_text(path, settings.get("csv", {}).get("encoding", "auto"))
    with fh:
        lines = [ln.rstrip("\r\n") for ln in fh]
    low = path.lower()
    rid = 0
    if low.endswith((".smi", ".sami")):
        yield from _smi(lines)
        return
    if low.endswith((".ass", ".ssa")):
        for n, ln in enumerate(lines, 1):
            if ln.lower().startswith("dialogue:"):
                parts = ln.split(",", 9)
                if len(parts) == 10:
                    m = _TS.search(parts[1])
                    text = _clean(parts[9])
                    if m and text:
                        rid += 1
                        yield Segment(f"자막 {_hms(_ts_to_sec(m))} ({n}번째 줄)", text, rid, "자막")
        return
    # srt · vtt · sbv: 시각 줄 다음에 오는 글자 줄들을 한 장면(레코드)으로 묶는다
    cur_t, buf, start_line = None, [], 0
    for n, ln in enumerate(lines, 1):
        m = _TS.search(ln) if ("-->" in ln or (low.endswith(".sbv") and "," in ln)) else None
        if m:
            if cur_t is not None and buf:
                rid += 1
                yield Segment(f"자막 {_hms(cur_t)} ({start_line}번째 줄)", " ".join(buf), rid, "자막")
            cur_t, buf, start_line = _ts_to_sec(m), [], n + 1
            continue
        if cur_t is None or not ln.strip() or ln.strip().isdigit() and not buf:
            if not ln.strip() and buf:
                rid += 1
                yield Segment(f"자막 {_hms(cur_t)} ({start_line}번째 줄)", " ".join(buf), rid, "자막")
                buf, cur_t = [], None
            continue
        t = _clean(ln)
        if t:
            buf.append(t)
    if cur_t is not None and buf:
        rid += 1
        yield Segment(f"자막 {_hms(cur_t)} ({start_line}번째 줄)", " ".join(buf), rid, "자막")


_SYNC = re.compile(r"<sync\s+start\s*=\s*\"?(\d+)", re.I)


def _smi(lines):
    rid, cur_ms, start_line, buf = 0, None, 0, []

    def flush():
        nonlocal rid
        text = " ".join(x for x in buf if x)
        if cur_ms is not None and text and text != "&nbsp;":
            rid += 1
            return Segment(f"자막 {_hms(cur_ms / 1000)} ({start_line}번째 줄)", text, rid, "자막")
        return None

    for n, ln in enumerate(lines, 1):
        m = _SYNC.search(ln)
        if m:
            seg = flush()
            if seg:
                yield seg
            cur_ms, start_line, buf = int(m.group(1)), n, []
            rest = ln[m.end():]
            rest = rest[rest.find(">") + 1:] if ">" in rest else ""
            buf.append(_clean(rest))
        elif cur_ms is not None:
            if re.search(r"</body>", ln, re.I):
                break
            buf.append(_clean(ln))
    seg = flush()
    if seg:
        yield seg
