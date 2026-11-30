"""Excel 이 저장하는 모양 그대로(공유 문자열 UTF-8, 스타일 번호, spans 등) xlsx 를 만드는 시험용 도구.

이 개발 환경의 openpyxl 은 한글을 &#50629; 같은 숫자 문자 참조로 저장해 실제 Excel 파일과 모양이 다르다.
엑셀 빠른 해석기(B-03)의 속도·결과 비교는 이 도구로 만든 파일로도 한다. 값은 모두 가짜(합성) 자료.
"""
from __future__ import annotations

import zipfile
from xml.sax.saxutils import escape

CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
      '{sheets}'
      '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
      '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
      '</Types>')
NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
# 스타일 0: 일반, 1: 날짜(14), 2: 사용자 날짜 서식(yyyy"년" m"월" d"일"), 3: 텍스트(@)
STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
          f'<styleSheet {NS}><numFmts count="1"><numFmt numFmtId="176" formatCode="yyyy&quot;년&quot; m&quot;월&quot; d&quot;일&quot;"/></numFmts>'
          '<fonts count="1"><font><sz val="11"/><name val="맑은 고딕"/></font></fonts><fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
          '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
          '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
          '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
          '<xf numFmtId="176" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
          '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs></styleSheet>')


def col(i: int) -> str:
    s, n = "", i + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def write(path: str, sheets: dict, date1904: bool = False, inline: bool = False, bad_dimension: bool = False):
    """bad_dimension: 시트 머리의 범위(dimension)를 일부 프로그램처럼 'A1' 로 잘못 적는다.
    sheets: {시트 이름: [[값...] 행...]}. 값: str·int·float·bool·None 또는 ("date", 일련번호)·("date2", 일련번호)·
    ("f", 수식, 결과값)·("rich", [조각...])·("ph", 글자, 발음표기)."""
    ss: list[str] = []
    idx: dict[str, int] = {}

    def sidx(xml: str) -> int:
        if xml not in idx:
            idx[xml] = len(ss)
            ss.append(xml)
        return idx[xml]

    def tnode(t: str) -> str:
        sp = ' xml:space="preserve"' if t != t.strip() else ""
        return f"<t{sp}>{escape(t)}</t>"

    parts = {}
    for si, (name, rows) in enumerate(sheets.items(), 1):
        out = []
        for ri, row in enumerate(rows, 1):
            cells = []
            for ci, v in enumerate(row):
                ref = f"{col(ci)}{ri}"
                if v is None:
                    continue
                if isinstance(v, bool):
                    cells.append(f'<c r="{ref}" t="b"><v>{int(v)}</v></c>')
                elif isinstance(v, (int, float)):
                    cells.append(f'<c r="{ref}"><v>{v}</v></c>')
                elif isinstance(v, tuple) and v[0] in ("date", "date2"):
                    cells.append(f'<c r="{ref}" s="{1 if v[0] == "date" else 2}"><v>{v[1]}</v></c>')
                elif isinstance(v, tuple) and v[0] == "f":
                    res = v[2]
                    if isinstance(res, str):
                        cells.append(f'<c r="{ref}" t="str"><f>{escape(v[1])}</f><v>{escape(res)}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}"><f>{escape(v[1])}</f><v>{res}</v></c>')
                elif isinstance(v, tuple) and v[0] == "rich":
                    xml = "".join(f'<r><rPr><b/></rPr>{tnode(t)}</r>' for t in v[1])
                    cells.append(f'<c r="{ref}" t="s"><v>{sidx(xml)}</v></c>')
                elif isinstance(v, tuple) and v[0] == "ph":
                    xml = tnode(v[1]) + f'<rPh sb="0" eb="1">{tnode(v[2])}</rPh><phoneticPr fontId="1" type="noConversion"/>'
                    cells.append(f'<c r="{ref}" t="s"><v>{sidx(xml)}</v></c>')
                elif inline:
                    cells.append(f'<c r="{ref}" t="inlineStr"><is>{tnode(str(v))}</is></c>')
                else:
                    cells.append(f'<c r="{ref}" s="0" t="s"><v>{sidx(tnode(str(v)))}</v></c>')
            if cells:
                out.append(f'<row r="{ri}" spans="1:{len(row)}" x14ac:dyDescent="0.3">{"".join(cells)}</row>')
        parts[f"xl/worksheets/sheet{si}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
            f'<worksheet {NS} xmlns:x14ac="http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac">'
            f'<dimension ref="{"A1" if bad_dimension or not rows else f"A1:{col(max(len(r) for r in rows) - 1)}{len(rows)}"}"/><sheetData>{"".join(out)}</sheetData></worksheet>')
    names = list(sheets)
    d1904 = ' date1904="1"' if date1904 else ""
    wbx = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
           f'<workbook {NS}><workbookPr{d1904}/><sheets>'
           + "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(names, 1))
           + "</sheets></workbook>")
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                      for i in range(1, len(names) + 1))
            + f'<Relationship Id="rId{len(names) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            + f'<Relationship Id="rId{len(names) + 2}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            '</Relationships>')
    sst = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
           f'<sst {NS[:NS.index(" xmlns:r")]} count="{len(ss)}" uniqueCount="{len(ss)}">' + "".join(f"<si>{x}</si>" for x in ss) + "</sst>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT.format(sheets="".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(names) + 1))))
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", wbx)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/styles.xml", STYLES)
        z.writestr("xl/sharedStrings.xml", sst)
        for k, v in parts.items():
            z.writestr(k, v)
