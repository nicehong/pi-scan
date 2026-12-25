"""워드(docx)·파워포인트(pptx)·한글(hwpx) 추출기 — ZIP 안 XML을 직접 읽는다."""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET

from ..detectors import example_heading
from .base import CannotScan, Segment, build_row, is_ole, norm_header, source

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _open_zip(path: str) -> zipfile.ZipFile:
    if is_ole(path):
        raise CannotScan("암호가 걸린 문서")
    try:
        return zipfile.ZipFile(source(path))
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


def _w_text_pages(el, state) -> tuple[str, list]:
    """_w_text와 같은 글자 + 쪽 표시 [(글자 위치, 쪽)]. state["page"]를 워드가 저장할 때 남긴
    '여기서 쪽이 넘어감'(w:lastRenderedPageBreak) 표시마다 1 씩 올린다 (D-54)."""
    out, n_chars = [], 0
    marks = [(0, state["page"])]
    for n in el.iter():
        if n.tag == W + "lastRenderedPageBreak":
            state["page"] += 1
            marks.append((n_chars, state["page"]))
        elif n.tag == W + "t" and n.text:
            out.append(n.text)
            n_chars += len(n.text)
        elif n.tag in (W + "tab", W + "br", W + "cr"):
            out.append(" ")
            n_chars += 1
    return "".join(out), marks


def extract_docx(path: str, settings: dict):
    zf = _open_zip(path)
    with zf:
        names = zf.namelist()
        if "word/document.xml" not in names:
            raise CannotScan("워드 문서 구조가 아님")
        rid = 0
        raw = zf.read("word/document.xml")
        # 워드로 저장한 문서에만 쪽 표시가 있다. 없으면(다른 프로그램으로 저장 등) 쪽을 적지 않는다.
        paged = b"lastRenderedPageBreak" in raw
        try:
            body = ET.fromstring(raw).find(W + "body")
        except ET.ParseError:
            raise CannotScan("문서 내용(XML)이 손상됨")
        state = {"page": 1}
        from .pages import PageEstimator
        est = None if paged else PageEstimator("word")      # 쪽 정보가 없으면 글자 양으로 '약 N쪽' (D-55)
        pno = tno = 0
        for blk in _w_blocks(body if body is not None else []):
            if blk.tag == W + "p":
                pno += 1
                t, marks = _w_text_pages(blk, state)
                if est is not None:
                    ppr = blk.find(W + "pPr")
                    if ppr is not None and ppr.find(W + "pageBreakBefore") is not None:
                        est.page_break()
                    marks = est.paragraph(t) if t.strip() else (est.empty() or None)
                    if any(b.get(W + "type") == "page" for b in blk.iter(W + "br")):
                        est.page_break()
                if t.strip():
                    rid += 1
                    yield Segment(f"{pno}번째 문단", t, rid, "문단", pages=marks, pages_approx=est is not None)
            else:
                tno += 1
                headers: list[str] = []
                for rno, tr in enumerate(blk.findall(W + "tr"), 1):
                    row_page = state["page"]
                    vals = [_w_text_pages(tc, state)[0] for tc in tr.findall(W + "tc")]
                    row_marks = est.table_row(vals) if est is not None else [(0, row_page)]
                    if rno == 1:
                        headers = [norm_header(v) for v in vals]
                    hdrs = ["" if rno == 1 else (headers[i] if i < len(headers) else "") for i in range(len(vals))]
                    sufs = [f"의 {rno}행 {i + 1}열" for i in range(len(vals))]
                    text, cells = build_row(vals, sufs, hdrs)
                    if text.strip():
                        rid += 1
                        yield Segment(f"표 {tno}", text, rid, "행", cells=cells, pages=row_marks,
                                      pages_approx=est is not None)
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
    paras = [x for x in paras if x]
    # '〈예시〉' 제목 문단이 있는 글상자만 줄을 나눠 예시 범위를 가림 — 나머지는 한 줄로 이어 이름과 번호가 갈라지지 않게 (D-192)
    return ("\n" if len(paras) > 1 and any(example_heading(x) for x in paras) else " ").join(paras)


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
                    yield Segment(f"슬라이드 {num}", t, rid, "텍스트 상자", ctx_page=num)
            for tbl in root.iter(A + "tbl"):           # 표는 행 단위
                headers: list[str] = []
                for rno, tr in enumerate(tbl.findall(A + "tr"), 1):
                    vals = [_a_text(tc) for tc in tr.findall(A + "tc")]
                    if rno == 1:
                        headers = [norm_header(v) for v in vals]
                    hdrs = ["" if rno == 1 else (headers[i] if i < len(headers) else "") for i in range(len(vals))]
                    text, cells = build_row(vals, [""] * len(vals), hdrs)
                    if text.strip():
                        rid += 1
                        yield Segment(f"슬라이드 {num}", text, rid, "행", cells=cells, ctx_page=num)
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
                        yield Segment(f"슬라이드 {num} 노트", t, rid, "텍스트 상자", ctx_page=num)


# ------------------------------------------------------------------ HWPX
_HP_P = re.compile(r"<hp:p\b[^>]*>((?:(?!<hp:p\b).)*?)</hp:p>", re.S)
_HP_T = re.compile(r"<hp:t(?:\s[^>]*)?>(.*?)</hp:t>", re.S)
_TAG = re.compile(r"<[^>]+>")


def _unescape(s: str) -> str:
    import html
    return html.unescape(s)


_HP_TOKEN = re.compile(r"<hp:p\b[^>]*?(/?)>|</hp:p>|<hp:lineseg\b([^>]*)>")
_ATTR_NUM = re.compile(r'\b(textpos|flags)="(\d+)"')
PAGE_FIRST_LINE = 0x1        # 줄 배치 정보의 표시: '쪽의 첫 줄' (HWP 5.0 문단 레이아웃 태그 0번 비트)


def hwpx_page_spans(xmls: list[str]):
    """구역 XML 들 → 구역별 [(본문 문단 시작 위치, 끝 위치, [(글자 위치, 쪽)])], 쪽 정보 유무.
    본문(표·글상자 안이 아닌) 문단의 줄 배치 정보(hp:lineseg)에서 '쪽의 첫 줄' 표시를 센다 (D-54)."""
    page, seen, paged = 1, False, False
    out = []
    for xml in xmls:
        spans, depth, cur = [], 0, None
        for m in _HP_TOKEN.finditer(xml):
            tok = m.group(0)
            if tok.startswith("<hp:p"):
                if m.group(1):                       # <hp:p .../> 빈 문단
                    continue
                depth += 1
                if depth == 1:
                    cur = [m.start(), None, [(0, page)]]
            elif tok == "</hp:p>":
                if depth == 1 and cur is not None:
                    cur[1] = m.end()
                    spans.append(tuple(cur))
                    cur = None
                depth = max(0, depth - 1)
            elif depth == 1 and cur is not None:     # 본문 문단의 줄
                a = dict(_ATTR_NUM.findall(m.group(2) or ""))
                if not seen:     # 문서 첫 줄에 '쪽의 첫 줄' 표시가 없으면 쪽 정보가 없는 파일 → '약 N쪽' (한글 HWP 실물 확인, D-66)
                    paged = bool(int(a.get("flags", 0)) & PAGE_FIRST_LINE)
                if not paged:
                    seen = True
                    continue
                if int(a.get("flags", 0)) & PAGE_FIRST_LINE:
                    if seen:
                        page += 1
                    pos = int(a.get("textpos", 0))
                    if pos == 0:
                        cur[2][0] = (0, page)
                    else:
                        cur[2].append((pos, page))
                seen = True
        out.append(spans)
    return out, paged


def _span_for(spans, pos):
    lo, hi = 0, len(spans) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if spans[mid][0] <= pos:
            lo = mid + 1
        else:
            hi = mid - 1
    if hi >= 0 and spans[hi][0] <= pos < (spans[hi][1] or 1 << 62):
        return spans[hi]
    return None


_HP_P_OPEN = re.compile(r"<hp:p[ >]")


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
        tno = -1
        xmls = [zf.read(name).decode("utf-8", "replace") for name in secs]
        page_spans, paged = hwpx_page_spans(xmls)
        from .pages import PageEstimator
        est = None if paged else PageEstimator("hwp")
        for xml, spans in zip(xmls, page_spans):
            # 표 열림/닫힘 위치로 '표 안' 여부 판단
            tbl_marks = [(m.start(), 1) for m in re.finditer(r"<hp:tbl\b", xml)] + \
                        [(m.start(), -1) for m in re.finditer(r"</hp:tbl>", xml)]
            tbl_marks.sort()
            depth, mi, closed = 0, 0, -1
            for m in _HP_P.finditer(xml):              # 가장 안쪽 문단 기준 (중복 추출 방지)
                while mi < len(tbl_marks) and tbl_marks[mi][0] < m.start():
                    if tbl_marks[mi][1] > 0 and depth == 0 and (closed < 0 or _HP_P_OPEN.search(xml, closed, tbl_marks[mi][0])):
                        tno += 1                        # 한 문단에 나란히 놓인 표들은 한 묶음 (D-207)
                    depth += tbl_marks[mi][1]
                    if depth == 0:
                        closed = tbl_marks[mi][0]
                    mi += 1
                pno += 1
                t = _unescape(_TAG.sub("", "".join(_HP_T.findall(m.group(1)))))
                if est is not None and re.search(r'pageBreak="1"', xml[m.start():m.start() + 300].split(">", 1)[0]):
                    est.page_break()
                if t.strip():
                    rid += 1
                    label = f"{pno}번째 문단" + (" (표 안)" if depth > 0 else "")
                    pages = None
                    if paged:
                        sp = _span_for(spans, m.start())
                        if sp is not None:              # 본문 문단이면 줄별 쪽, 표 안 문단이면 그 표가 시작된 쪽
                            pages = sp[2] if sp[0] == m.start() else [(0, sp[2][0][1])]
                    elif est is not None:               # 줄 배치 정보가 없으면 글자 양으로 '약 N쪽' (D-55)
                        pages = est.paragraph(t)
                    yield Segment(label, t, rid, "문단", pages=pages, pages_approx=est is not None, tbl=tno if depth > 0 else -1)
                elif est is not None:
                    est.empty()
