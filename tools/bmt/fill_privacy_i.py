"""Privacy-i 검사 보고서(HTML 내보내기)를 BMT 정답표 기록표에 옮긴다 (D-140·D-141).

    python3 tools/bmt/fill_privacy_i.py <정답표.xlsx> <Privacy-i 보고서.html> <저장할 xlsx>

- 보고서 '검출 내용' 표(번호·파일명·패턴 이름·패턴 개수·변조 여부·경로)를 읽어 파일×종류 개수로 합친다.
- 시료 폴더(BMT_시료) 밖의 파일(같은 폴더에 둔 정답표 등)은 뺀다.
- '비교 포함' 열: Privacy-i가 그 형식(확장자) 파일 가운데 어느 것에서도 검출하지 않았으면 읽지 못한 형식으로 보고 N.
  판단은 (맨 위 폴더, 확장자) 단위. (두 제품이 모두 읽은 형식끼리 탐지율을 비교하기 위함 — 요약 시트 ② 표)
- 보고서의 PC 이름·IP 등은 결과 파일에 옮기지 않는다.
"""
from __future__ import annotations

import collections
import html
import re
import sys
import unicodedata

PAT = {"주민 등록 번호": "rrn", "외국인 등록 번호": "frn", "운전 면허 번호": "driver", "여권 번호": "passport",
       "신규 여권 번호": "passport", "신용 카드 번호": "card", "계좌 번호": "account", "핸드폰 번호": "mobile",
       "전화 번호": "tel", "E-Mail 주소": "email", "IP 주소": "ip", "법인 등록 번호": "corp",
       "사업자 등록 번호": "bizno", "건강 보험증 번호": "health"}
COL = {"주민등록번호": "rrn", "외국인등록번호": "frn", "운전면허번호": "driver", "여권번호": "passport", "신용카드번호": "card",
       "계좌번호": "account", "휴대전화번호": "mobile", "일반전화번호": "tel", "이메일": "email", "IP 주소": "ip",
       "법인등록번호": "corp", "사업자등록번호": "bizno", "건강보험증번호": "health"}
MARK = "\\BMT_시료\\"


def read_report(path: str):
    raw = open(path, "rb").read()
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    s = raw.decode(enc, errors="replace")
    counts, status = collections.defaultdict(collections.Counter), {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S | re.I):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", c))).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
        if len(cells) < 6 or not cells[0].isdigit():
            continue
        pat, n, p = cells[2], cells[3].replace(",", ""), unicodedata.normalize("NFC", cells[5])
        if MARK not in p:
            continue
        rel = p.split(MARK, 1)[1].replace("\\", "/")
        if pat in PAT and n.isdigit():
            counts[rel][PAT[pat]] += int(n)
        else:
            status[rel] = pat
    return counts, status


def fill(xlsx: str, report: str, out: str):
    import openpyxl
    counts, status = read_report(report)
    wb = openpyxl.load_workbook(xlsx)
    ws = wb["기록표"]
    hdr = [c.value or "" for c in ws[1]]
    pcol = {COL[h.split("\n")[0].replace(" ※", "")]: i + 1 for i, h in enumerate(hdr)
            if h.endswith("\nPrivacy-i") and h.split("\n")[0].replace(" ※", "") in COL}
    st_col = hdr.index("Privacy-i 상태") + 1
    inc_col = next(i + 1 for i, h in enumerate(hdr) if h.startswith("비교 포함"))
    # (맨 위 폴더, 확장자) 단위 — 08 폴더의 변조 .png 를 읽었다고 05 폴더의 진짜 이미지를 읽은 것으로 보지 않도록
    ext = lambda rel: rel.split("/", 1)[0][:2] + ":" + (rel.rsplit("/", 1)[-1].rsplit(".", 1)[-1].lower()  # noqa: E731
                                                        if "." in rel.rsplit("/", 1)[-1] else "(없음)")
    seen = {ext(r) for r, c in counts.items() if sum(c.values())}
    n = 0
    for row in range(2, ws.max_row + 1):
        rel = f"{ws.cell(row, 2).value}/{ws.cell(row, 3).value}"
        c = counts.get(rel, {})
        for t, col in pcol.items():
            ws.cell(row, col, c.get(t, 0))
        ws.cell(row, st_col, status.get(rel) or ("검출" if c else "검출 없음"))
        folder = str(ws.cell(row, 2).value)
        ws.cell(row, inc_col, "Y" if ext(rel) in seen and not folder.startswith("08_") else "N")
        n += bool(c)
    wb["안내"].cell(wb["안내"].max_row + 2, 1,
                   "Privacy-i 결과: 검사 보고서(HTML)에서 옮김. 검출 내역에 없는 파일은 0. "
                   f"'비교 포함' N = Privacy-i가 그 확장자에서 하나도 검출하지 않은 형식({', '.join(sorted(_unseen(ws, seen, ext)))})과 확장자 변조 폴더")
    wb.save(out)
    return n


def _unseen(ws, seen, ext):
    return {ext(f"{ws.cell(r, 2).value}/{ws.cell(r, 3).value}") for r in range(2, ws.max_row + 1)} - seen


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    print("검출 있는 파일", fill(*sys.argv[1:]))
