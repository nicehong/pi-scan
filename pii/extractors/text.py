"""텍스트·CSV 추출기 (줄 단위 스트리밍)."""
from __future__ import annotations

import csv
import re

from .base import (CannotScan, MemPath, Segment, build_row, banner_header_rows, has_pii_cells, merge_header_rows, norm_header,
                   open_text)

def _byte_progress(fh, path, settings):
    """큰 텍스트·CSV: 읽은 바이트/전체 크기로 진행 정도를 알리는 함수 (D-97). 알 수 없으면 None."""
    prog = settings.get("_progress")
    if prog is None:
        return None
    try:
        import os
        size = len(path.data) if isinstance(path, MemPath) else os.path.getsize(path)
        raw = fh.buffer
    except (AttributeError, OSError):
        return None
    if size < (8 << 20):                     # 작은 파일은 금방 끝나므로 알리지 않음
        return None

    def tell(unit, n):
        try:
            prog(frac=raw.tell() / size, text=f"{n:,}{unit}째")
        except (OSError, ValueError):
            pass
    return tell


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
        tell = _byte_progress(fh, path, settings)
        for n, line in enumerate(fh, 1):
            if tell is not None and n % 5000 == 0:
                tell("줄", n)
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
    return all(not _DIGITS3.search(c) and "@" not in c for c in cells if c) and not has_pii_cells(cells)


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
        top: list[str] = []
        hdr_cache: dict[int, list[str]] = {}
        suf_cache: dict[int, list[str]] = {}
        hlow_cache: dict[int, str] = {}
        header_mode = opt.get("header", "auto")
        tell = _byte_progress(fh, path, settings)
        for n, row in enumerate(reader, 1):
            if tell is not None and n % 5000 == 0:
                tell("행", n)
            hdr_row = n == 1
            if n == 1:
                first = row
                use = header_mode == "yes" or (header_mode == "auto" and _looks_header(row))
                if use:
                    headers = [norm_header(h) for h in row]
                    top = row
            elif n == 2 and not headers and header_mode == "auto" and banner_header_rows(first, row) and _looks_header(row):
                headers = [norm_header(h) for h in row]           # 첫 줄은 표 제목, 둘째 줄이 열 제목 (D-194 보완)
                hdr_cache.clear()
                suf_cache.clear()
                hlow_cache.clear()
                hdr_row = True
            elif n == 2 and headers and _looks_header(row):
                merged = merge_header_rows(top, row)      # 두 줄 머리 행 (D-146)
                if merged is not None:
                    headers = merged
                    hdr_cache.clear()
                    suf_cache.clear()
                    hlow_cache.clear()
                    hdr_row = True
            m = len(row)
            hdrs = hdr_cache.get(m)
            if hdrs is None:
                hdrs = hdr_cache[m] = [(headers[i] if i < len(headers) and headers[i] else "") for i in range(m)]
                hlow_cache[m] = " ".join(h for h in hdrs if h).lower()
            sufs = suf_cache.get(m)
            if sufs is None:
                sufs = suf_cache[m] = [(f", 열 '{h}'" if h else f", {i + 1}열") for i, h in enumerate(hdrs)]
            hlow = hlow_cache[m]
            if hdr_row and headers:
                hdrs = [""] * m   # 머리글 행 자체는 열 제목 문맥을 쓰지 않음
                hlow = ""
            text, cells = build_row(row, sufs, hdrs)
            if text.strip():
                yield Segment(f"{n}행", text, n, "행", cells=cells, hdr_low=hlow)
