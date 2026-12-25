"""OpenDocument (D-65): .odt(글) · .ods(스프레드시트) · .odp(발표) — 한컴오피스·LibreOffice가 쓰는 공개 표준 형식.

zip 안의 content.xml(본문)과 meta.xml(만든 사람 등)을 읽는다. 새 구성요소 없음.
- odt: 문단·제목 → 'N번째 문단', 표 → '표 N의 R행 C열'
- ods: 시트별 행 → 엑셀과 같은 처리(첫 행 열 제목, '시트 '이름' N행 B열')
- odp: '슬라이드 N' 문단
"""
from __future__ import annotations

import zipfile
import xml.etree.ElementTree as ET

from .base import CannotScan, Segment, build_row, norm_header, source

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
}
T = "{%s}" % NS["text"]
TB = "{%s}" % NS["table"]
OF = "{%s}" % NS["office"]
DR = "{%s}" % NS["draw"]
MAX_REPEAT = 200          # 같은 칸·행 반복 표시가 큰 경우(빈 칸 수천 개) 상한


def _open(path):
    try:
        zf = zipfile.ZipFile(source(path))
    except (zipfile.BadZipFile, OSError) as e:
        raise CannotScan(f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
    names = set(zf.namelist())
    if "content.xml" not in names:
        zf.close()
        raise CannotScan("OpenDocument 형식이 아님 (content.xml 없음)")
    try:
        man = zf.read("META-INF/manifest.xml") if "META-INF/manifest.xml" in names else b""
    except (zipfile.BadZipFile, OSError, RuntimeError):
        man = b""
    if b"encryption-data" in man:
        zf.close()
        raise CannotScan("암호가 걸린 문서")
    return zf


def _xml(zf, name):
    try:
        return ET.fromstring(zf.read(name))
    except (KeyError, ET.ParseError, zipfile.BadZipFile, RuntimeError) as e:
        raise CannotScan(f"문서 내용을 읽지 못함 ({type(e).__name__})")


def _text(el) -> str:
    """text:p 안의 글자: text:s(공백 n개)·text:tab·text:line-break 반영, 주석(office:annotation)은 따로 읽으므로 뺌."""
    out = []

    def walk(e):
        if e.tag == OF + "annotation":
            return
        if e.text:
            out.append(e.text)
        for c in e:
            if c.tag == T + "s":
                out.append(" " * int(c.get(T + "c", "1") or 1))
            elif c.tag in (T + "tab",):
                out.append("\t")
            elif c.tag == T + "line-break":
                out.append(" ")
            else:
                walk(c)
            if c.tail:
                out.append(c.tail)
    walk(el)
    return "".join(out).strip()


def _meta_segments(zf, rid):
    if "meta.xml" not in zf.namelist():
        return
    try:
        root = ET.fromstring(zf.read("meta.xml"))
    except (ET.ParseError, zipfile.BadZipFile, RuntimeError):
        return
    for tag, name in (("{%s}creator" % NS["dc"], "만든 사람"), ("{%s}initial-creator" % NS["meta"], "처음 만든 사람"),
                      ("{%s}title" % NS["dc"], "제목"), ("{%s}subject" % NS["dc"], "주제"), ("{%s}description" % NS["dc"], "설명")):
        el = root.find(".//" + tag)
        if el is not None and (el.text or "").strip():
            rid += 1
            yield Segment(f"문서 정보 '{name}'", el.text.strip(), rid, "항목")


def _cell_text(cell) -> str:
    return " ".join(t for t in (_text(p) for p in cell.iter(T + "p")) if t)


def extract_odt(path: str, settings: dict):
    zf = _open(path)
    try:
        root = _xml(zf, "content.xml")
        rid = 0
        for seg in _meta_segments(zf, rid):
            rid = seg.record_id
            yield seg
        body = root.find(f"{OF}body/{OF}text")
        if body is None:
            return
        para = tbl = 0

        def blocks(parent):
            nonlocal para, tbl, rid
            for el in parent:
                if el.tag in (T + "p", T + "h"):
                    para += 1
                    t = _text(el)
                    if t:
                        rid += 1
                        yield Segment(f"{para}번째 문단", t, rid, "문단")
                    for ann in el.iter(OF + "annotation"):
                        at = " ".join(_text(p) for p in ann.iter(T + "p"))
                        if at.strip():
                            rid += 1
                            yield Segment(f"{para}번째 문단의 메모", at.strip(), rid, "메모")
                elif el.tag == TB + "table":
                    tbl += 1
                    r = 0
                    rows = list(el.iter(TB + "table-row"))
                    headers = []
                    for row in rows:
                        r += 1
                        cells = [_cell_text(c) for c in row if c.tag in (TB + "table-cell", TB + "covered-table-cell")]
                        if r == 1:
                            headers = [norm_header(c) for c in cells]
                        if not any(c.strip() for c in cells):
                            continue
                        sufs = [f"표 {tbl}의 {r}행 {i + 1}열" for i in range(len(cells))]
                        hdrs = [""] * len(cells) if r == 1 else [headers[i] if i < len(headers) else "" for i in range(len(cells))]
                        text, offs = build_row(cells, sufs, hdrs)
                        rid += 1
                        yield Segment("", text, rid, "행", cells=offs)
                elif el.tag in (T + "list", T + "list-item", T + "section", T + "list-header"):
                    yield from blocks(el)
        yield from blocks(body)
    finally:
        zf.close()


def _ods_value(cell):
    vt = cell.get(OF + "value-type")
    if vt in ("float", "percentage", "currency"):
        v = cell.get(OF + "value")
        try:
            f = float(v)
            return (int(f) if f.is_integer() else f), True
        except (TypeError, ValueError):
            pass
    t = _cell_text(cell)
    return (t if t else None), False


def extract_ods(path: str, settings: dict):
    from .excel import _rows_to_segments
    zf = _open(path)
    try:
        root = _xml(zf, "content.xml")
        rid = 0
        for seg in _meta_segments(zf, rid):
            rid = seg.record_id
            yield seg
        sheet_root = root.find(f"{OF}body/{OF}spreadsheet")
        if sheet_root is None:
            return
        for sheet in sheet_root.iter(TB + "table"):
            name = sheet.get(TB + "name", "")

            def rows(sheet=sheet):
                rnum = 0
                for row in sheet.iter(TB + "table-row"):
                    rep = min(int(row.get(TB + "number-rows-repeated", "1") or 1), MAX_REPEAT)
                    cells = []
                    for c in row:
                        if c.tag not in (TB + "table-cell", TB + "covered-table-cell"):
                            continue
                        n = int(c.get(TB + "number-columns-repeated", "1") or 1)
                        val = _ods_value(c)
                        if val[0] is None and n > 1:
                            cells.extend([(None, False)] * min(n, MAX_REPEAT))
                        else:
                            cells.extend([val] * min(n, MAX_REPEAT))
                    while cells and cells[-1][0] is None:
                        cells.pop()
                    for _ in range(rep):
                        rnum += 1
                        if cells:
                            yield rnum, cells
                        if not cells:
                            rnum += rep - 1
                            break
            for seg in _rows_to_segments(name, rows(), rid):
                rid = seg.record_id
                yield seg
    finally:
        zf.close()


def extract_odp(path: str, settings: dict):
    zf = _open(path)
    try:
        root = _xml(zf, "content.xml")
        rid = 0
        for seg in _meta_segments(zf, rid):
            rid = seg.record_id
            yield seg
        pres = root.find(f"{OF}body/{OF}presentation")
        if pres is None:
            return
        for n, page in enumerate(pres.iter(DR + "page"), 1):
            k = 0
            for p in page.iter(T + "p"):
                t = _text(p)
                if t:
                    k += 1
                    rid += 1
                    yield Segment(f"슬라이드 {n} {k}번째 문단", t, rid, "문단")
    finally:
        zf.close()
