"""텍스트·CSV 추출기 (줄 단위 스트리밍)."""
from __future__ import annotations

import csv
import re

from .base import CannotScan, Segment, build_row, open_text

MAX_LINE = 200_000   # 매우 긴 줄은 나눠서 검사 (위치는 원래 줄 기준 글자 번호 유지)


def _split_long(line: str):
    pos = 0
    while pos < len(line):
        end = min(len(line), pos + MAX_LINE)
        if end < len(line):
            cut = max(line.rfind(" ", pos, end), line.rfind(",", pos, end), line.rfind(";", pos, end))
            if cut > pos + MAX_LINE // 2:
                end = cut + 1
        yield pos, line[pos:end]
        pos = end


def extract_text(path: str, settings: dict):
    fh, _ = open_text(path, settings.get("csv", {}).get("encoding", "auto"))
    with fh:
        rid = 0
        for n, line in enumerate(fh, 1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            for off, piece in _split_long(line):
                rid += 1
                yield Segment(f"{n}번째 줄", piece, rid, "줄", char_pos=True, offset=off)


_DIGITS3 = re.compile(r"\d{3,}")


def _looks_header(row: list[str]) -> bool:
    cells = [c.strip() for c in row]
    if not cells or sum(1 for c in cells if c) < max(1, len(cells) // 2):
        return False
    return all(not _DIGITS3.search(c) and "@" not in c for c in cells if c)


def extract_csv(path: str, settings: dict):
    opt = settings.get("csv", {})
    fh, _ = open_text(path, opt.get("encoding", "auto"))
    with fh:
        sample = fh.read(65536)
        fh.seek(0)
        delim = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|", ",": ",", "\t": "\t", ";": ";", "|": "|"}.get(
            opt.get("delimiter", "auto"))
        if not delim:
            if path.lower().endswith(".tsv"):
                delim = "\t"
            else:
                try:
                    delim = csv.Sniffer().sniff(sample[:16384], delimiters=",\t;|").delimiter
                except csv.Error:
                    delim = ","
        csv.field_size_limit(1 << 30)
        reader = csv.reader(fh, delimiter=delim)
        headers: list[str] = []
        header_mode = opt.get("header", "auto")
        for n, row in enumerate(reader, 1):
            if n == 1:
                use = header_mode == "yes" or (header_mode == "auto" and _looks_header(row))
                if use:
                    headers = [h.strip() for h in row]
            hdrs = [(headers[i] if i < len(headers) and headers[i] else "") for i in range(len(row))]
            sufs = [(f", 열 '{h}'" if h else f", {i + 1}열") for i, h in enumerate(hdrs)]
            if n == 1 and headers:
                hdrs = [""] * len(row)   # 머리글 행 자체는 열 제목 문맥을 쓰지 않음
            text, cells = build_row(row, sufs, hdrs)
            if text.strip():
                yield Segment(f"{n}행", text, n, "행", cells=cells)
