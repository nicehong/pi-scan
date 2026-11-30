"""엑셀 추출기: xlsx·xlsm(openpyxl 읽기 전용), xls(xlrd)."""
from __future__ import annotations

import datetime
import re

from .base import CannotScan, Segment, build_row, is_ole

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
    return bool(filled) and all(not re.search(r"\d{3,}|@", v) for v in filled)


def _rows_to_segments(sheet: str, rows, rid_start: int):
    """rows: [(행 번호, [(값, 숫자형 여부)])]"""
    headers: dict[int, str] = {}
    header_row = None
    rid = rid_start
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
                headers = {i: s.strip() for i, s in enumerate(strs) if s.strip()}
        is_header = rnum == header_row and headers
        hdrs = ["" if is_header else headers.get(i, "") for i in range(len(strs))]
        sufs = []
        for i in range(len(strs)):
            h = headers.get(i, "")
            sufs.append(f" {_col_letter(i)}열" + (f" (열 '{h}')" if h else ""))
        text, cells_off = build_row(strs, sufs, hdrs)
        rid += 1
        seg = Segment(f"시트 '{sheet}' {rnum}행", text, rid, "행", cells=cells_off)
        for i in notes_idx:
            s, e = cells_off[i][0], cells_off[i][1]
            seg.notes.append((s, e, RESTORE_NOTE))
        yield seg


def extract_xlsx(path: str, settings: dict):
    if is_ole(path):
        raise CannotScan("암호가 걸린 문서")
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise CannotScan(f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
    rid = 0
    try:
        for ws in wb.worksheets:
            def rows():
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
            for seg in _rows_to_segments(ws.title, rows(), rid):
                rid = seg.record_id
                yield seg
    finally:
        wb.close()


def extract_xls(path: str, settings: dict):
    try:
        import xlrd
    except ImportError:
        raise CannotScan("xls 파일을 읽을 구성요소(xlrd)가 없음")
    try:
        wb = xlrd.open_workbook(path, on_demand=True)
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
