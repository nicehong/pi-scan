"""워드(docx)·파워포인트(pptx)·한글(hwpx) 추출기 — ZIP 안 XML 을 직접 읽는다."""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET

from .base import CannotScan, Segment, build_row, is_ole

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _open_zip(path: str) -> zipfile.ZipFile:
    if is_ole(path):
        raise CannotScan("암호가 걸린 문서")
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise CannotScan(f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})")


def _xml(zf: zipfile.ZipFile, name: str):
    try:
        return ET.fromstring(zf.read(name))
    except ET.ParseError:
        raise CannotScan("문서 내용(XML)이 손상됨")


def _natural(s: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


# ------------------------------------------------------------------ DOCX
def _w_text(el) -> str:
    out = []
    for n in el.iter():
        if n.tag == W + "t" and n.text:
            out.append(n.text)
        elif n.tag in (W + "tab", W + "br", W + "cr"):
            out.append(" ")
    return "".join(out)


def _w_blocks(parent):
    """본문 블록(w:p, w:tbl)을 순서대로. 콘텐츠 컨트롤(w:sdt) 안도 펼친다."""
    for ch in parent:
        if ch.tag in (W + "p", W + "tbl"):
            yield ch
        elif ch.tag == W + "sdt":
            content = ch.find(W + "sdtContent")
            if content is not None:
                yield from _w_blocks(content)


def extract_docx(path: str, settings: dict):
    zf = _open_zip(path)
    with zf:
        names = zf.namelist()
        if "word/document.xml" not in names:
            raise CannotScan("워드 문서 구조가 아님")
        rid = 0
        body = _xml(zf, "word/document.xml").find(W + "body")
        pno = tno = 0
        for blk in _w_blocks(body if body is not None else []):
            if blk.tag == W + "p":
                pno += 1
                t = _w_text(blk)
                if t.strip():
                    rid += 1
                    yield Segment(f"{pno}번째 문단", t, rid, "문단")
            else:
                tno += 1
                headers: list[str] = []
                for rno, tr in enumerate(blk.findall(W + "tr"), 1):
                    vals = [_w_text(tc) for tc in tr.findall(W + "tc")]
                    if rno == 1:
                        headers = [v.strip() for v in vals]
                    hdrs = ["" if rno == 1 else (headers[i] if i < len(headers) else "") for i in range(len(vals))]
                    sufs = [f"의 {rno}행 {i + 1}열" for i in range(len(vals))]
                    text, cells = build_row(vals, sufs, hdrs)
                    if text.strip():
                        rid += 1
                        yield Segment(f"표 {tno}", text, rid, "행", cells=cells)
        extra = [("머리글", r"word/header\d*\.xml"), ("바닥글", r"word/footer\d*\.xml"),
                 ("각주", r"word/footnotes\.xml"), ("미주", r"word/endnotes\.xml"), ("메모", r"word/comments\.xml")]
        for label, pat in extra:
            for name in sorted((n for n in names if re.fullmatch(pat, n)), key=_natural):
                root = _xml(zf, name)
                for i, p in enumerate((p for p in root.iter(W + "p")), 1):
                    t = _w_text(p)
                    if t.strip():
                        rid += 1
                        yield Segment(f"{label} {i}번째 문단", t, rid, "문단")


# ------------------------------------------------------------------ PPTX
def _a_text(el) -> str:
    paras = []
    for p in el.iter(A + "p"):
        paras.append("".join(n.text or "" for n in p.iter() if n.tag == A + "t"))
    return " ".join(x for x in paras if x)


def extract_pptx(path: str, settings: dict):
    zf = _open_zip(path)
    with zf:
        names = zf.namelist()
        slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=_natural)
        if not slides:
            raise CannotScan("파워포인트 문서 구조가 아님")
        rid = 0
        for name in slides:
            num = int(re.search(r"(\d+)\.xml$", name).group(1))
            root = _xml(zf, name)
            for sp in root.iter(P + "sp"):            # 텍스트 상자 단위
                t = _a_text(sp)
                if t.strip():
                    rid += 1
                    yield Segment(f"슬라이드 {num}", t, rid, "텍스트 상자")
            for tbl in root.iter(A + "tbl"):           # 표는 행 단위
                headers: list[str] = []
                for rno, tr in enumerate(tbl.findall(A + "tr"), 1):
                    vals = [_a_text(tc) for tc in tr.findall(A + "tc")]
                    if rno == 1:
                        headers = [v.strip() for v in vals]
                    hdrs = ["" if rno == 1 else (headers[i] if i < len(headers) else "") for i in range(len(vals))]
                    text, cells = build_row(vals, [""] * len(vals), hdrs)
                    if text.strip():
                        rid += 1
                        yield Segment(f"슬라이드 {num}", text, rid, "행", cells=cells)
            note = f"ppt/notesSlides/notesSlide{num}.xml"
            # 노트 파일 번호는 슬라이드 번호와 다를 수 있으므로 관계 파일로 찾는다
            rel = f"ppt/slides/_rels/slide{num}.xml.rels"
            if rel in names:
                m = re.search(rb'Target="\.\./notesSlides/(notesSlide\d+\.xml)"', zf.read(rel))
                note = f"ppt/notesSlides/{m.group(1).decode()}" if m else None
            if note and note in names:
                for sp in _xml(zf, note).iter(P + "sp"):
                    t = _a_text(sp)
                    if t.strip() and not re.fullmatch(r"\d+", t.strip()):
                        rid += 1
                        yield Segment(f"슬라이드 {num} 노트", t, rid, "텍스트 상자")


# ------------------------------------------------------------------ HWPX
_HP_P = re.compile(r"<hp:p\b[^>]*>((?:(?!<hp:p\b).)*?)</hp:p>", re.S)
_HP_T = re.compile(r"<hp:t(?:\s[^>]*)?>(.*?)</hp:t>", re.S)
_TAG = re.compile(r"<[^>]+>")


def _unescape(s: str) -> str:
    import html
    return html.unescape(s)


def extract_hwpx(path: str, settings: dict):
    zf = _open_zip(path)
    with zf:
        names = zf.namelist()
        manifest = next((n for n in names if n.lower() == "meta-inf/manifest.xml"), None)
        if manifest and b"encryption-data" in zf.read(manifest):
            raise CannotScan("암호가 걸린 문서")
        secs = sorted((n for n in names if re.fullmatch(r"Contents/section\d+\.xml", n, re.I)), key=_natural)
        if not secs:
            raise CannotScan("한글(HWPX) 문서 구조가 아님")
        pno = rid = 0
        for name in secs:
            xml = zf.read(name).decode("utf-8", "replace")
            # 표 열림/닫힘 위치로 '표 안' 여부 판단
            tbl_marks = [(m.start(), 1) for m in re.finditer(r"<hp:tbl\b", xml)] + \
                        [(m.start(), -1) for m in re.finditer(r"</hp:tbl>", xml)]
            tbl_marks.sort()
            depth, mi = 0, 0
            for m in _HP_P.finditer(xml):              # 가장 안쪽 문단 기준 (중복 추출 방지)
                while mi < len(tbl_marks) and tbl_marks[mi][0] < m.start():
                    depth += tbl_marks[mi][1]
                    mi += 1
                pno += 1
                t = _unescape(_TAG.sub("", "".join(_HP_T.findall(m.group(1)))))
                if t.strip():
                    rid += 1
                    label = f"{pno}번째 문단" + (" (표 안)" if depth > 0 else "")
                    yield Segment(label, t, rid, "문단")
