"""구형 MS 오피스 추출기: 워드 97-2003(.doc), 파워포인트 97-2003(.ppt) — olefile만 사용 (D-49).

.doc ([MS-DOC]): WordDocument 스트림의 FIB에서 조각표(CLX/PlcPcd) 위치를 찾아 글자 조각을 이어 붙인다.
  조각은 UTF-16(2바이트) 또는 압축된 cp1252(1바이트). 본문·각주·머리글/바닥글·메모·미주·글상자 순서로 나뉜다.
  필드 코드(\\x13 코드 \\x14 결과 \\x15)는 결과만 남기고, 표 칸 표시(\\x07)는 탭으로 바꾼다.
.ppt ([MS-PPT]): 'PowerPoint Document' 스트림의 레코드를 따라가며 글자 레코드(TextCharsAtom·TextBytesAtom)를 모은다.
  슬라이드 번호는 슬라이드 목록(SlideListWithText)의 순서와 슬라이드 컨테이너가 나오는 순서로 정한다.
"""
from __future__ import annotations

import re
import struct

from .base import CannotScan, Segment, build_row, norm_header, source

# ------------------------------------------------------------------ 공통
def _open_ole(path: str, kind: str):
    try:
        import olefile
    except ImportError:
        raise CannotScan("구형 오피스 문서를 읽을 구성요소(olefile)가 없음")
    if not olefile.isOleFile(source(path)):
        raise CannotScan(f"파일이 손상되었거나 {kind} 문서가 아님")
    try:
        return olefile.OleFileIO(source(path))
    except Exception as e:
        raise CannotScan(f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})")


# ------------------------------------------------------------------ 워드 97-2003 (.doc)
_DOC_PARTS = [  # FibRgLw97 안의 글자 수 칸 번호, 이름
    (3, "본문"), (4, "각주"), (5, "머리글·바닥글"), (7, "메모"), (8, "미주"), (9, "글상자"), (10, "머리글 글상자"),
]
_CTRL = re.compile(r"[\x00-\x06\x08\x0e-\x12\x16-\x1f]")


def _strip_fields(t: str) -> str:
    """\\x13 코드 \\x14 결과 \\x15 → 결과만. 겹친 필드도 처리."""
    if "\x13" not in t:
        return t
    out, stack = [], []          # stack: 지금 필드가 코드 부분(True)인지
    for ch in t:
        if ch == "\x13":
            stack.append(True)
        elif ch == "\x14":
            if stack:
                stack[-1] = False
        elif ch == "\x15":
            if stack:
                stack.pop()
        elif not stack or not any(stack):
            out.append(ch)
    return "".join(out)


def doc_text(word: bytes, table: bytes) -> list[tuple[str, str]]:
    """WordDocument·표 스트림 → [(부분 이름, 글자)]"""
    if len(word) < 0x200 or struct.unpack_from("<H", word, 0)[0] != 0xA5EC:
        raise CannotScan("워드 문서 구조가 아님")
    flags = struct.unpack_from("<H", word, 0x0A)[0]
    if flags & 0x0100:
        raise CannotScan("암호가 걸린 문서")
    pos = 32
    csw = struct.unpack_from("<H", word, pos)[0]
    pos += 2 + csw * 2
    cslw = struct.unpack_from("<H", word, pos)[0]
    lw = struct.unpack_from(f"<{cslw}i", word, pos + 2)
    pos += 2 + cslw * 4
    cb = struct.unpack_from("<H", word, pos)[0]
    pos += 2
    if cb <= 33:
        raise CannotScan("워드 문서 구조가 아님 (조각표 없음)")
    fc_clx, lcb_clx = struct.unpack_from("<II", word, pos + 33 * 8)
    clx = table[fc_clx: fc_clx + lcb_clx]
    i = 0
    while i < len(clx) and clx[i] == 0x01:            # Prc(서식) 건너뛰기
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 0x02:
        raise CannotScan("워드 문서 구조가 아님 (조각표 없음)")
    lcb = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5: i + 5 + lcb]
    n = (lcb - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    chars = []
    for k in range(n):
        off = (n + 1) * 4 + k * 8
        fc = struct.unpack_from("<I", plc, off + 2)[0]
        cnt = cps[k + 1] - cps[k]
        if fc & 0x40000000:
            start = (fc & 0x3FFFFFFF) // 2
            chars.append(word[start: start + cnt].decode("cp1252", errors="replace"))
        else:
            chars.append(word[fc: fc + cnt * 2].decode("utf-16-le", errors="replace"))
    text = "".join(chars)
    parts, cp = [], 0
    for idx, name in _DOC_PARTS:
        cnt = lw[idx] if idx < len(lw) else 0
        if cnt > 0:
            parts.append((name, text[cp: cp + cnt]))
            cp += cnt
    if not parts:
        parts = [("본문", text)]
    return parts


def _clean(t: str) -> str:
    return _CTRL.sub("", t.replace("\x0b", " ")).strip("\t ")


def doc_segments(parts):
    """[(부분 이름, 글자)] → Segment. 표는 칸 끝(\x07)·행 끝(\x07\x07)으로 나눠 워드(docx)와 같게 '표 N' 행으로 낸다.
    .doc에는 저장 당시 쪽 정보가 없으므로 본문에 글자 양으로 계산한 '약 N쪽'을 붙인다 (D-55)."""
    from .pages import PageEstimator
    est = PageEstimator("word")
    rid = tno = 0
    for name, text in parts:
        text = _strip_fields(text)
        body = name == "본문"
        pref = "" if body else f"{name} "
        pno = 0
        in_table = False
        headers: list[str] = []
        rno = 0
        # 문단 끝(\r)과 쪽·구역 나누기(\x0c)를 구분해 나눈다
        for line, brk in re.findall(r"([^\r\x0c]*)([\r\x0c]|$)", text):
            pieces = line.split("\x07\x07")
            for k, piece in enumerate(pieces):
                is_row = k < len(pieces) - 1          # 행 끝 표시 앞부분은 표의 한 행
                if is_row:
                    if not in_table:
                        in_table, tno, rno, headers = True, tno + 1, 0, []
                    rno += 1
                    vals = [_clean(v) for v in piece.split("\x07")]
                    if rno == 1:
                        headers = [norm_header(v) for v in vals]
                    hdrs = ["" if rno == 1 else (headers[i] if i < len(headers) else "") for i in range(len(vals))]
                    sufs = [f"의 {rno}행 {i + 1}열" for i in range(len(vals))]
                    row, cells = build_row(vals, sufs, hdrs)
                    pages = est.table_row(vals) if body else None
                    if row.strip():
                        rid += 1
                        yield Segment(f"{pref}표 {tno}", row, rid, "행", cells=cells, pages=pages, pages_approx=True)
                    continue
                if piece == "" and k > 0:
                    continue                           # 표 바로 뒤 빈 조각
                in_table = in_table and piece == ""
                if "\x07" in piece:                    # 칸 안의 여러 문단 중 마지막이 아닌 문단
                    piece = piece.replace("\x07", "\t")
                pno += 1
                t = _clean(piece)
                if not t.strip():
                    if body and line == "" and brk:
                        est.empty()
                    continue
                in_table = False
                pages = est.paragraph(t) if body else None
                rid += 1
                yield Segment(f"{pref}{pno}번째 문단", t, rid, "문단", pages=pages, pages_approx=True)
            if body and brk == "\x0c":
                est.page_break()


def extract_doc(path: str, settings: dict):
    ole = _open_ole(path, "워드")
    try:
        if not ole.exists("WordDocument"):
            raise CannotScan("워드 문서 구조가 아님")
        word = ole.openstream("WordDocument").read()
        flags = struct.unpack_from("<H", word, 0x0A)[0] if len(word) > 0x0C else 0
        tname = "1Table" if flags & 0x0200 else "0Table"
        if not ole.exists(tname):
            raise CannotScan("워드 문서 구조가 아님 (표 스트림 없음)")
        table = ole.openstream(tname).read()
    finally:
        ole.close()
    yield from doc_segments(doc_text(word, table))


# ------------------------------------------------------------------ 파워포인트 97-2003 (.ppt)
RT_SLIDE, RT_NOTES, RT_MAINMASTER, RT_SLWT, RT_SPA = 0x03EE, 0x03F0, 0x03F8, 0x0FF0, 0x03F3
RT_CHARS, RT_BYTES = 0x0FA0, 0x0FA8
RT_CRYPT = 0x2F14


RT_NOTESATOM = 0x03F1


def _slide_ids(stream: bytes) -> dict:
    """슬라이드 목록(SlideListWithText, 슬라이드용)의 SlidePersistAtom 순서 → {slideId: 슬라이드 번호}"""
    ids, pos, n = {}, 0, 0
    stack = [(0, len(stream), False)]
    while stack:
        start, end, in_slwt = stack.pop()
        pos = start
        while pos + 8 <= end:
            vi, rtype, rlen = struct.unpack_from("<HHI", stream, pos)
            body, nxt = pos + 8, min(end, pos + 8 + rlen)
            if vi & 0x0F == 0x0F:
                stack.append((body, nxt, rtype == RT_SLWT and (vi >> 4) == 0))
            elif rtype == RT_SPA and in_slwt and rlen >= 16:
                n += 1
                ids[struct.unpack_from("<I", stream, body + 12)[0]] = n
            pos = nxt
    return ids


def ppt_texts(stream: bytes) -> list[tuple[str, str]]:
    """'PowerPoint Document' 스트림 → [(위치 이름, 글자)]"""
    out = []
    state = {"slide": 0}
    slide_no = _slide_ids(stream)

    def notes_label(body, end):
        """노트 컨테이너의 NotesAtom이 가리키는 슬라이드 → '슬라이드 N 노트'. 노트 마스터(가리키는 슬라이드 없음)는 None"""
        pos = body
        while pos + 8 <= end:
            vi, rtype, rlen = struct.unpack_from("<HHI", stream, pos)
            if rtype == RT_NOTESATOM and rlen >= 4:
                sid = struct.unpack_from("<I", stream, pos + 8)[0]
                return f"슬라이드 {slide_no[sid]} 노트" if sid in slide_no else None
            pos += 8 + rlen
        return None

    def walk(start, end, ctx):
        pos = start
        while pos + 8 <= end:
            vi, rtype, rlen = struct.unpack_from("<HHI", stream, pos)
            ver, inst = vi & 0x0F, vi >> 4
            body, nxt = pos + 8, min(end, pos + 8 + rlen)
            if rtype == RT_CRYPT:
                raise CannotScan("암호가 걸린 문서")
            if ver == 0x0F:                                  # 컨테이너
                c = dict(ctx)
                if rtype == RT_SLIDE:
                    state["slide"] += 1
                    c["label"] = f"슬라이드 {state['slide']}"
                elif rtype == RT_NOTES:
                    c["label"] = notes_label(body, nxt)
                elif rtype == RT_MAINMASTER:
                    c["label"] = None                        # 마스터(서식 틀)의 안내 글자는 뺀다
                elif rtype == RT_SLWT:
                    c["slwt"] = inst                          # 0 슬라이드, 1 마스터, 2 노트
                    c["slwt_no"] = [0]
                walk(body, nxt, c)
            elif rtype == RT_SPA and "slwt" in ctx:
                ctx["slwt_no"][0] += 1
            elif rtype in (RT_CHARS, RT_BYTES):
                raw = stream[body:nxt]
                t = raw.decode("utf-16-le", errors="replace") if rtype == RT_CHARS else raw.decode("latin-1")
                if "slwt" in ctx:
                    if ctx["slwt"] == 1:
                        pass
                    else:
                        no = max(1, ctx["slwt_no"][0])
                        out.append((f"슬라이드 {no}" if ctx["slwt"] == 0 else f"슬라이드 {no} 노트", t))
                elif ctx.get("label"):
                    out.append((ctx["label"], t))
            pos = nxt
            if rlen == 0 and ver != 0x0F and rtype == 0:
                break

    walk(0, len(stream), {"label": "문서"})
    return out


def extract_ppt(path: str, settings: dict):
    ole = _open_ole(path, "파워포인트")
    try:
        if ole.exists("EncryptedSummary"):
            raise CannotScan("암호가 걸린 문서")
        if not ole.exists("PowerPoint Document"):
            raise CannotScan("파워포인트 문서 구조가 아님")
        stream = ole.openstream("PowerPoint Document").read()
    finally:
        ole.close()
    rid, seen = 0, set()
    for label, text in ppt_texts(stream):
        for line in re.split(r"[\r\n\x0b]", text):
            t = _CTRL.sub("", line).strip()
            if not t or t == "*" or (label, t) in seen:     # '*'는 쪽 번호 자리 표시                 # 같은 글자가 두 군데 저장된 경우 한 번만
                continue
            seen.add((label, t))
            rid += 1
            yield Segment(label, t, rid, "텍스트 상자")
