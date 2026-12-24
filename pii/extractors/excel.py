"""엑셀 추출기: xlsx·xlsm(빠른 해석기 → 실패 시 openpyxl 읽기 전용), xls(xlrd).

빠른 해석기(D-18 확정, BACKLOG B-03): 시트 XML을 압축을 풀면서 조각 단위로 읽고
칸(<c>)만 정규식으로 골라 값을 만든다. 칸 하나마다 객체를 만드는 openpyxl보다 빠르다.
값 해석 규칙(공유 문자열, 숫자형, 날짜 서식, 참/거짓, 수식 결과값)은 openpyxl과 같게 맞춘다.
"""
from __future__ import annotations

import datetime
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

from .base import (CannotScan, MemPath, Segment, banner_header_rows, build_row, has_pii_cells, is_ole, merge_header_rows,
                   norm_header, source)

PHONE_NUM = re.compile(r"1[016789]\d{8}")
RESTORE_NOTE = "엑셀 숫자형에서 앞 0 복원"


def _col_letter(i: int) -> str:
    s, n = "", i + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell_str(v, numeric: bool):
    """(문자열, 앞 0 복원 여부)"""
    if v is None:
        return "", False
    if isinstance(v, bool):
        return str(v), False
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e16:
        v = int(v)
    if isinstance(v, int) and numeric:
        s = str(v)
        if PHONE_NUM.fullmatch(s):
            return "0" + s, True
        return s, False
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.strftime("%Y-%m-%d"), False
    return str(v), False


def _looks_header(vals: list[str]) -> bool:
    filled = [v for v in vals if v.strip()]
    return bool(filled) and all(not re.search(r"\d{3,}|@", v) for v in filled) and not has_pii_cells(filled)


def _rows_to_segments(sheet: str, rows, rid_start: int):
    """rows: [(행 번호, [(값, 숫자형 여부)])]"""
    headers: dict[int, str] = {}
    header_row = None
    second, top_strs = None, []
    rid = rid_start
    suf_cache: dict[int, list] = {}
    hdr_cache: dict[int, list] = {}
    hlow_cache: dict[int, str] = {}
    for rnum, cells in rows:
        strs, notes_idx = [], []
        for i, (v, numeric) in enumerate(cells):
            s, restored = _cell_str(v, numeric)
            strs.append(s)
            if restored:
                notes_idx.append(i)
        if not any(s.strip() for s in strs):
            continue
        if header_row is None:
            header_row = rnum
            if _looks_header(strs):
                headers = {i: norm_header(s) for i, s in enumerate(strs) if s.strip()}
            top_strs = strs
            suf_cache.clear()
            hdr_cache.clear()
            hlow_cache.clear()
        elif headers and second is None:
            second = rnum
            merged = merge_header_rows(top_strs, strs) if _looks_header(strs) else None
            if merged is not None:                 # 두 줄 머리 행 (D-146)
                headers = {i: h for i, h in enumerate(merged) if h}
                header_row = rnum
                suf_cache.clear()
                hdr_cache.clear()
                hlow_cache.clear()
        elif second is None:
            second = rnum
            top = top_strs + [""] * (len(strs) - len(top_strs))
            if banner_header_rows(top, strs) and _looks_header(strs):     # 첫 줄은 표 제목, 둘째 줄이 열 제목 (D-194 보완)
                headers = {i: norm_header(s) for i, s in enumerate(strs) if s.strip()}
                header_row = rnum
                suf_cache.clear()
                hdr_cache.clear()
                hlow_cache.clear()
        is_header = rnum == header_row and headers
        n = len(strs)
        if is_header:
            hdrs = [""] * n
            hlow = ""
        else:
            hdrs = hdr_cache.get(n)
            if hdrs is None:
                hdrs = hdr_cache[n] = [headers.get(i, "") for i in range(n)]
                hlow_cache[n] = " ".join(h for h in hdrs if h).lower()
            hlow = hlow_cache[n]
        sufs = suf_cache.get(n)
        if sufs is None:      # 열 꼬리말은 시트 안에서 같으므로 폭별로 한 번만 만든다
            sufs = suf_cache[n] = [f" {_col_letter(i)}열" + (f" (열 '{headers[i]}')" if headers.get(i) else "")
                                   for i in range(n)]
        text, cells_off = build_row(strs, sufs, hdrs)
        rid += 1
        seg = Segment(f"시트 '{sheet}' {rnum}행", text, rid, "행", cells=cells_off, hdr_low=hlow)
        seg.row = rnum
        for i in notes_idx:
            s, e = cells_off[i][0], cells_off[i][1]
            seg.notes.append((s, e, RESTORE_NOTE))
        yield seg


def _openpyxl_sheets(path: str):
    """openpyxl 경로: [(시트 이름, 행 생성기)]를 차례로 내준다."""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(source(path), read_only=True, data_only=True)
    except Exception as e:
        raise CannotScan(f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
    try:
        for ws in wb.worksheets:
            def rows(ws=ws):
                for r in ws.iter_rows():
                    cells = []
                    rnum = None
                    for c in r:
                        if rnum is None and getattr(c, "row", None):
                            rnum = c.row
                        dt = getattr(c, "data_type", None)
                        cells.append((c.value, dt == "n"))
                    if rnum is not None:
                        # 앞쪽 빈 칸이 생략될 수 있어 열 위치를 맞춘다
                        first_col = getattr(r[0], "column", 1) or 1
                        yield rnum, [(None, False)] * (first_col - 1) + cells
            yield ws.title, rows()
    finally:
        wb.close()


def extract_xlsx_openpyxl(path: str, settings: dict = None):
    if is_ole(path):
        raise CannotScan("암호가 걸린 문서")
    rid = 0
    for title, rows in _openpyxl_sheets(path):
        for seg in _rows_to_segments(title, rows, rid):
            rid = seg.record_id
            yield seg


# ------------------------------------------------------------------ 빠른 해석기
_P = r"(?:[\w.-]+:)?"          # 이름공간 접두어(x: 등)
_ROW_END = re.compile(rf"</{_P}row>")
_ROW = re.compile(rf"<{_P}row\b([^>]*?)(?:/>|>(.*?)</{_P}row>)", re.S)
_CELL = re.compile(rf"<{_P}c\b([^>]*?)(?:/>|>(.*?)</{_P}c>)", re.S)
_CATTR = re.compile(r"""(?<![\w:.-])([rst])\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_ATTR = re.compile(r"([\w:.-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
_V = re.compile(rf"<{_P}v(?:\s[^>]*)?>(.*?)</{_P}v>", re.S)
_F = re.compile(rf"<{_P}f\b")
_IS = re.compile(rf"<{_P}is(?:\s[^>]*)?>(.*?)</{_P}is>", re.S)
_SI = re.compile(rf"<{_P}si(?:\s[^>]*)?(?:/>|>(.*?)</{_P}si>)", re.S)
_RPH = re.compile(rf"<{_P}rPh\b.*?</{_P}rPh>", re.S)
_T = re.compile(rf"<{_P}t(?:\s[^>]*)?>(.*?)</{_P}t>", re.S)
_ENT = re.compile(r"&(lt|gt|amp|quot|apos|#\d+|#x[0-9A-Fa-f]+);")
_ENT_MAP = {"lt": "<", "gt": ">", "amp": "&", "quot": '"', "apos": "'"}
_REF = re.compile(r"([A-Za-z]{1,3})(\d+)")
# 빠른 길 (B-25 ②): 행은 행 번호만, 칸은 엑셀·LibreOffice가 쓰는 흔한 모양 r="D3" s="1" t="s"을 한 번에.
# 모양이 다르면(순서가 다르거나 다른 속성·이름공간이 있으면) 원래 방식으로 읽는다 → 결과는 같다.
_SI_FAST = re.compile(r'<si><t(?: xml:space="preserve")?>([^<]*)</t></si>|<si/>|<si>(.*?)</si>', re.S)
_ROW_R = re.compile(r"""(?<![\w:.-])(?:[\w.-]+:)?r\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_CELL_FAST = re.compile(r'\s+r="([A-Za-z]{1,3})(\d+)"(?:\s+s="([^"]*)")?(?:\s+t="([^"]*)")?\s*')
_NS_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
CHUNK = 1 << 20


def _xml_text(s: str) -> str:
    if "\r" in s:
        s = s.replace("\r\n", "\n").replace("\r", "\n")    # XML 줄바꿈 정규화(ElementTree와 같게)
    if "&" not in s:
        return s

    return _ENT.sub(_ent_sub, s)


_NUMREF = re.compile(r"&#(x[0-9A-Fa-f]+|X[0-9A-Fa-f]+|\d+);")
# 구조에 쓰이는 글자와 \r(줄바꿈 정규화 대상이 아님)은 그대로 두고 _xml_text가 칸마다 푼다
_KEEP_REF = {"<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&apos;", "\r": "&#13;"}


def _decode_numrefs(s: str) -> str:
    """숫자 문자 참조(&#50629; 등 — openpyxl 등으로 만든 파일은 한글을 모두 이렇게 씀)를 조각 단위로 한 번에 푼다.
    칸마다 풀던 것보다 빠름(11번 속도). 결과는 칸마다 푸는 것과 같다."""
    if "&#" not in s:
        return s
    parts = _NUMREF.split(s)
    for i in range(1, len(parts), 2):
        p = parts[i]
        try:
            ch = chr(int(p[1:], 16) if p[0] in "xX" else int(p))
        except (ValueError, OverflowError):
            ch = "&#" + p + ";"
        parts[i] = _KEEP_REF.get(ch, ch)
    return "".join(parts)


def _ent_sub(m):
    k = m.group(1)
    v = _ENT_MAP.get(k)
    if v is None:
        v = _ENT_MAP[k] = chr(int(k[2:], 16) if k[1] in "xX" else int(k[1:]))
    return v


def _rich_text(inner: str) -> str:
    """<si>·<is> 안의 글자: 서식 조각(<r><t>)을 이어 붙이고 발음 표기(<rPh>)는 뺀다 (openpyxl Text.content와 같음)."""
    if "rPh" in inner:
        inner = _RPH.sub("", inner)
    return "".join(_xml_text(t) for t in _T.findall(inner))


def _attrs(s: str) -> dict:
    out = {}
    for k, v1, v2 in _ATTR.findall(s):
        out.setdefault(k.split(":")[-1], v1 if v1 or not v2 else v2)
    return out


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _rels(z: zipfile.ZipFile, part: str) -> dict:
    d, f = posixpath.split(part)
    rp = posixpath.join(d, "_rels", f + ".rels")
    out = {}
    if rp not in z.namelist():
        return out
    for el in ET.fromstring(z.read(rp)).iter():
        if _local(el.tag) == "Relationship":
            tgt = el.get("Target", "")
            if el.get("TargetMode") == "External":
                continue
            full = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join(d, tgt))
            out[el.get("Id")] = (el.get("Type", "").rsplit("/", 1)[-1], full)
    return out


class _Book:
    """통합 문서 구조(시트 목록·공유 문자열·날짜 서식)를 먼저 읽는다. 실패하면 openpyxl로 넘긴다."""

    def __init__(self, z: zipfile.ZipFile):
        from openpyxl.styles.numbers import builtin_format_code, is_date_format, is_timedelta_format
        from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_ISO8601, from_excel
        self._from_excel = from_excel
        self._from_iso = from_ISO8601
        root_rels = _rels(z, "")
        wb_part = next((p for t, p in root_rels.values() if t == "officeDocument"), "xl/workbook.xml")
        wb = ET.fromstring(z.read(wb_part))
        rels = _rels(z, wb_part)
        self.epoch = CALENDAR_WINDOWS_1900
        self.sheets = []
        for el in wb.iter():
            n = _local(el.tag)
            if n == "workbookPr" and el.get("date1904", "").lower() in ("1", "true"):
                self.epoch = CALENDAR_MAC_1904
            elif n == "sheet":
                t = rels.get(el.get(_NS_R))
                if t and t[0] == "worksheet":
                    self.sheets.append((el.get("name", ""), t[1]))
        if not self.sheets:
            raise ValueError("시트 없음")
        self.strings = []
        ss = next((p for t, p in rels.values() if t == "sharedStrings"), None)
        if ss and ss in z.namelist():
            data = _decode_numrefs(z.read(ss).decode("utf-8"))
            if "<si " in data or ":si>" in data or ":si/>" in data:     # 속성·이름공간이 있는 드문 파일: 원래 방식
                self.strings = [(_rich_text(m) if m else "").replace("x005F_", "") for m in _SI.findall(data)]
            else:                                                        # 엑셀·LibreOffice의 흔한 모양: 빠른 길 (B-25 ②)
                self.strings = [(_xml_text(a) if a is not None else (_rich_text(b) if b else "")).replace("x005F_", "")
                                for a, b in ((m.group(1), m.group(2)) for m in _SI_FAST.finditer(data))]
        self.date_styles, self.td_styles = set(), set()
        st = next((p for t, p in rels.values() if t == "styles"), None)
        if st and st in z.namelist():
            sroot = ET.fromstring(z.read(st))
            custom = {}
            xfs = []
            for el in sroot:
                n = _local(el.tag)
                if n == "numFmts":
                    for f in el:
                        try:
                            custom[int(f.get("numFmtId"))] = f.get("formatCode", "")
                        except (TypeError, ValueError):
                            pass
                elif n == "cellXfs":
                    xfs = [x for x in el if _local(x.tag) == "xf"]
            for idx, x in enumerate(xfs):
                try:
                    nid = int(x.get("numFmtId", 0))
                except ValueError:
                    nid = 0
                fmt = custom[nid] if nid in custom else builtin_format_code(nid)
                if fmt and is_date_format(fmt):
                    self.date_styles.add(idx)
                if fmt and is_timedelta_format(fmt):
                    self.td_styles.add(idx)

    def cell_value(self, a: dict, inner: str):
        """(값, 숫자형 여부) — openpyxl WorkSheetParser.parse_cell(data_only)와 같은 규칙."""
        t = a.get("t", "n")
        if t == "inlineStr":
            m = _IS.search(inner or "")
            return (_rich_text(m.group(1)), False) if m else (None, False)
        m = _V.search(inner or "") if inner else None
        v = _xml_text(m.group(1)) if m else None
        if not v:
            return None, t == "n"
        if t == "n":
            num = float(v) if ("." in v or "E" in v or "e" in v) else int(v)
            try:
                sid = int(a.get("s", 0) or 0)
            except ValueError:
                sid = 0
            if sid in self.date_styles:
                try:
                    return self._from_excel(num, self.epoch, timedelta=sid in self.td_styles), False
                except (OverflowError, ValueError):
                    return "#VALUE!", False
            return num, True
        if t == "s":
            return self.strings[int(v)], False
        if t == "b":
            return bool(int(v)), False
        if t == "d":
            return self._from_iso(v), False
        return v, False          # str(수식 결과 글자)·e(오류 값)


def _stream_rows(z: zipfile.ZipFile, part: str, book: _Book):
    """시트 XML을 1MB 조각씩 풀면서 완성된 <row>만 해석한다 → (행 번호, [(값, 숫자형)])."""
    import codecs
    dec = codecs.getincrementaldecoder("utf-8")()
    buf = ""
    row_counter = 0
    with z.open(part) as fh:
        while True:
            chunk = fh.read(CHUNK)
            buf += dec.decode(chunk, final=not chunk)
            if chunk:
                last = None
                for last in _ROW_END.finditer(buf):
                    pass
                if last is None:
                    if len(buf) > 64 * CHUNK:
                        raise ValueError("행 구분을 찾을 수 없음")
                    continue
                work, buf = buf[:last.end()], buf[last.end():]
            else:
                work, buf = buf, ""
            work = _decode_numrefs(work)
            for rm in _ROW.finditer(work):
                rr = _ROW_R.search(rm.group(1))           # 행 속성 중 행 번호(r)만 (나머지는 쓰지 않음)
                rv = (rr.group(1) if rr.group(1) or rr.group(2) is None else rr.group(2)) if rr else None
                try:
                    rnum = int(rv) if rv is not None else row_counter + 1
                except ValueError:
                    rnum = row_counter + 1
                row_counter = rnum
                inner = rm.group(2)
                if not inner:
                    continue
                cells: dict[int, tuple] = {}
                col = 0
                for cm in _CELL.finditer(inner):
                    fast = _CELL_FAST.fullmatch(cm.group(1))
                    if fast:
                        ca = {"r": fast.group(1) + fast.group(2)}
                        if fast.group(3) is not None:
                            ca["s"] = fast.group(3)
                        if fast.group(4) is not None:
                            ca["t"] = fast.group(4)
                        col = _col_index(fast.group(1))
                    else:
                        ca = {k: (v1 if v1 or not v2 else v2) for k, v1, v2 in _CATTR.findall(cm.group(1))}
                        ref = _REF.fullmatch(ca.get("r", "")) if ca.get("r") else None
                        col = _col_index(ref.group(1)) if ref else col + 1
                    val = book.cell_value(ca, cm.group(2))
                    if val[0] is not None:
                        cells[col] = val
                if cells:
                    width = max(cells)
                    yield rnum, [cells.get(i, (None, False)) for i in range(1, width + 1)]
            if not chunk:
                break


def extract_xlsx_fast(path: str, settings: dict = None):
    """빠른 해석기. 구조를 못 읽으면 ValueError 등을 그대로 올린다(호출하는 쪽이 openpyxl로 넘김)."""
    with zipfile.ZipFile(source(path)) as z:
        book = _Book(z)
        rid = 0
        for title, part in book.sheets:
            for seg in _rows_to_segments(title, _stream_rows(z, part, book), rid):
                rid = seg.record_id
                yield title, seg


def extract_xlsx(path: str, settings: dict):
    """빠른 해석기로 읽고, 처음부터 못 읽으면 openpyxl로 읽는다.
    도중에 실패하면 그 시트부터 openpyxl로 다시 읽되 이미 내보낸 행은 건너뛴다(중복 검출 방지)."""
    if is_ole(path):
        raise CannotScan("암호가 걸린 문서")
    done_sheets: list[str] = []
    cur_title, last_row, rid = None, 0, 0
    try:
        for title, seg in extract_xlsx_fast(path, settings):
            if title != cur_title:
                if cur_title is not None:
                    done_sheets.append(cur_title)
                cur_title, last_row = title, 0
            last_row = seg.row
            rid = seg.record_id
            yield seg
        return
    except CannotScan:
        raise
    except Exception:
        pass        # 빠른 해석기로 못 읽음 → openpyxl로 이어서 읽기
    skip = set(done_sheets)
    for title, rows in _openpyxl_sheets(path):
        if title in skip:
            continue
        start = rid
        for seg in _rows_to_segments(title, rows, start):
            if title == cur_title and seg.row <= last_row:
                continue
            rid += 1
            seg.record_id = rid
            yield seg
        if title == cur_title:
            cur_title = None


def extract_xls(path: str, settings: dict):
    try:
        import xlrd
    except ImportError:
        raise CannotScan("xls 파일을 읽을 구성요소(xlrd)가 없음")
    try:
        wb = (xlrd.open_workbook(file_contents=path.data, on_demand=True) if isinstance(path, MemPath)
              else xlrd.open_workbook(path, on_demand=True))
    except Exception as e:
        msg = str(e).lower()
        if "encrypt" in msg or "password" in msg:
            raise CannotScan("암호가 걸린 문서")
        raise CannotScan(f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
    rid = 0
    try:
        for si in range(wb.nsheets):
            sh = wb.sheet_by_index(si)

            def rows():
                for r in range(sh.nrows):
                    cells = []
                    for c in range(sh.ncols):
                        cell = sh.cell(r, c)
                        v = cell.value
                        if cell.ctype == xlrd.XL_CELL_DATE:
                            try:
                                v = xlrd.xldate.xldate_as_datetime(v, wb.datemode)
                            except Exception:
                                pass
                        cells.append((v, cell.ctype == xlrd.XL_CELL_NUMBER))
                    yield r + 1, cells
            for seg in _rows_to_segments(sh.name, rows(), rid):
                rid = seg.record_id
                yield seg
            wb.unload_sheet(si)
    finally:
        wb.release_resources()
