"""A 제품 검사 보고서(HTML 내보내기)를 BMT 정답표 기록표에 옮긴다 (D-140·D-141, 보강 D-145).

    python3 tools/bmt/fill_vendor_report.py <정답표.xlsx> <A 제품 보고서.html> <저장할 xlsx> ["A 제품 검사 설정 설명"]

보고서 읽기 (D-145)
- html.parser 로 표를 읽는다(엔티티·태그 중첩·줄바꿈에 강함). UTF-8·UTF-16(BOM 있음·없음) 모두.
- '검출 내용' 표는 머리 행(No.·파일명·패턴 이름·패턴 개수·변조 여부·경로)으로 열 위치를 찾는다.
- 경로는 NFC 정규화, 구분자(\\ /) 상관없이 'BMT_시료' 다음부터를 상대 경로로 본다. 시료 폴더 밖(정답표 등)은 뺀다.
- 기록표의 번호(파일 ID)와 맞춘다. 맞출 수 없는 경로·같은 파일·패턴의 중복 행·모르는 패턴 이름은 '보고서 오류' 시트에.
- 보고서 머리의 컴퓨터명·사용자명·IP 는 읽지 않는다(결과 파일에 옮기지 않음). 검사 종류·시간·파일·패턴 합계만 옮긴다.

비교 포함 판정 (D-145 — 전에는 '그 확장자에서 하나도 검출 안 함'이면 N, 08 폴더는 모두 N)
- 형식마다 양성 대조(개인정보가 든 시료, 암호·확장자 변조 제외) 가운데 A 제품이 하나라도 검출했으면 그 형식을 읽는다고 본다.
- Y: 읽는 형식 / N: 양성 대조가 있으나 하나도 검출 못함(읽지 못한 형식) 또는 암호 파일 / 확인 불가: 양성 대조가 없는 형식
- 확장자 변조(08) 파일은 실제 형식(확장자 기준)으로 판정한다.
- 파일별 근거는 '비교 포함 근거', 형식별 판정은 '형식별 판정' 시트에 남긴다.
"""
from __future__ import annotations

import collections
import os
import re
import sys
import unicodedata
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bmt_common import split_ip  # noqa: E402  (make_bmt 와 같은 함수, D-158)

PAT = {"주민 등록 번호": "rrn", "외국인 등록 번호": "frn", "운전 면허 번호": "driver", "여권 번호": "passport",
       "신규 여권 번호": "passport", "신용 카드 번호": "card", "계좌 번호": "account", "핸드폰 번호": "mobile",
       "전화 번호": "tel", "E-Mail 주소": "email", "IP 주소": "ip", "법인 등록 번호": "corp",
       "사업자 등록 번호": "bizno", "건강 보험증 번호": "health"}
STATUS = {"텍스트 추출 실패": "확인 불가(텍스트 추출 실패)", "미승인된 암호화": "암호(미승인된 암호화)"}
COL = {"주민등록번호": "rrn", "외국인등록번호": "frn", "운전면허번호": "driver", "여권번호": "passport", "신용카드번호": "card",
       "계좌번호": "account", "휴대전화번호": "mobile", "일반전화번호": "tel", "이메일": "email", "IP 주소": "ip",
       "법인등록번호": "corp", "사업자등록번호": "bizno", "건강보험증번호": "health", "IP 주소(사람 연결 없음)": "ip_other",
       "IP 초과(정답에 배정 안 됨)": "ip_excess"}
MARK = "/BMT_시료/"
META_KEEP = ("검사 종류", "검사 시간", "총 파일 합계", "총 패턴 합계")     # 컴퓨터명·사용자명·IP 는 옮기지 않음
HEAD = {"no": ("no", "no.", "번호"), "file": ("파일명",), "pat": ("패턴이름",), "n": ("패턴개수",),
        "spoof": ("변조여부",), "path": ("경로",)}


class _Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self._row, self._cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            if self._cell is not None:                   # 앞 칸의 </td> 가 빠짐
                self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._cell is not None:                   # </td> 빠진 칸
                self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
                self._cell = None
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", errors="replace")
    head = raw[:2000]
    if head and head.count(b"\x00") > len(head) // 4:   # BOM 없는 UTF-16
        return raw.decode("utf-16-le" if head[1:2] == b"\x00" else "utf-16-be", errors="replace")
    return raw.decode("utf-8", errors="replace")


def rel_path(p: str):
    p = unicodedata.normalize("NFC", p).replace("\\", "/")
    p = re.sub(r"/+", "/", p)
    i = p.find(MARK)
    return p[i + len(MARK):] if i >= 0 else None


def _key(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


class Report:
    def __init__(self):
        self.counts = collections.defaultdict(collections.Counter)   # 상대 경로 → 종류 → 개수
        self.status = {}                                              # 상대 경로 → 상태 문구
        self.spoof = set()                                            # A 제품이 '변조 Y'로 표시한 파일
        self.errors = []                                              # (종류, 상대 경로, 내용)
        self.meta = {}
        self.outside = 0                                              # 시료 폴더 밖 행 (정답표 등)


def read_report(path: str) -> Report:
    with open(path, "rb") as fh:
        text = decode(fh.read())
    rp = _Rows()
    rp.feed(text)
    rp.close()
    rep = Report()
    cols, seen = None, set()
    for cells in rp.rows:
        while cells and not cells[0]:               # 앞 행의 닫히지 않은 칸 등으로 생긴 빈 칸 (열 위치가 밀리지 않게)
            cells = cells[1:]
        while cells and not cells[-1]:
            cells = cells[:-1]
        if len(cells) == 2 and cells[0].replace(" ", "") in [k.replace(" ", "") for k in META_KEEP]:
            rep.meta[next(k for k in META_KEEP if k.replace(" ", "") == cells[0].replace(" ", ""))] = cells[1]
            continue
        keys = [_key(c) for c in cells]
        if cols is None:
            if "경로" in keys and any(k in keys for k in HEAD["pat"]):
                cols = {f: next(i for i, k in enumerate(keys) if k in names) for f, names in HEAD.items()
                        if any(k in names for k in keys)}
            continue
        if len(cells) <= max(cols.values()) or not cells[cols.get("no", 0)].isdigit():
            continue
        pat, n = cells[cols["pat"]], cells[cols["n"]].replace(",", "")
        rel = rel_path(cells[cols["path"]])
        if rel is None:
            rep.outside += 1
            continue
        if "spoof" in cols and cells[cols["spoof"]].upper() == "Y":
            rep.spoof.add(rel)
        if pat in PAT and n.isdigit():
            if (rel, pat) in seen:
                rep.errors.append(("중복 행", rel, f"'{pat}' 행이 두 번 이상 — 첫 행만 셈"))
                continue
            seen.add((rel, pat))
            rep.counts[rel][PAT[pat]] += int(n)
        elif pat in STATUS:
            rep.status[rel] = STATUS[pat]
        else:
            rep.errors.append(("모르는 패턴 이름", rel, f"'{pat}' (개수 '{n}') — PAT·STATUS 표에 없음"))
    if cols is None:
        rep.errors.append(("표 없음", "", "'검출 내용' 표의 머리 행(파일명·패턴 이름·경로)을 찾지 못함"))
    return rep


def _real_ext(rel: str, fmt: str) -> str:
    if "→" in fmt:                                      # 확장자 변조: 실제 형식
        return fmt.split("→", 1)[0].strip().lower()
    fn = rel.rsplit("/", 1)[-1]
    return fn.rsplit(".", 1)[-1].lower() if "." in fn else "(없음)"


def judge(rows, rep: Report):
    """rows: [(번호, 상대 경로, 형식, 음성 여부, 암호 여부)] → (파일별 {번호: (판정, 기준, 근거)}, 형식별 판정표)"""
    pos = collections.defaultdict(list)                 # 판정 기준 → 양성 대조 파일
    for no, rel, fmt, neg, locked in rows:
        if neg or locked or "→" in fmt:
            continue
        pos[("형식", fmt)].append(rel)
        pos[("확장자", _real_ext(rel, fmt))].append(rel)

    def support(k):
        files = pos.get(k, [])
        hit = sum(1 for r in files if sum(rep.counts.get(r, {}).values()))
        return len(files), hit

    out, table = {}, {}
    for no, rel, fmt, neg, locked in rows:
        if locked:
            out[no] = ("N", fmt, "암호 파일 — 내용을 볼 수 없어 탐지율 비교에서 뺌")
            continue
        k = ("확장자", _real_ext(rel, fmt)) if "→" in fmt else ("형식", fmt)
        if k[0] == "형식" and not pos.get(k):          # 이 형식의 양성 대조가 없으면 같은 확장자로
            k = ("확장자", _real_ext(rel, fmt))
        n, hit = support(k)
        table[k] = (n, hit)
        label = f"{k[0]} '{k[1]}'"
        if n == 0:
            out[no] = ("확인 불가", label, "양성 대조 시료가 없어 A 제품이 이 형식을 읽는지 알 수 없음")
        elif hit == 0:
            out[no] = ("N", label, f"양성 대조 {n}개 모두 검출 없음 — 읽지 못한 형식으로 봄")
        else:
            why = f"양성 대조 {n}개 중 {hit}개 검출"
            if "→" in fmt:
                why += " (확장자 변조 — 실제 형식으로 판정" + (", A 제품 변조 표시 Y" if rel in rep.spoof else "") + ")"
            out[no] = ("Y", label, why)
    return out, table


def fill(xlsx: str, report: str, out: str, settings_note: str = ""):
    import openpyxl
    rep = read_report(report)
    wb = openpyxl.load_workbook(xlsx)
    ws = wb["기록표"]
    hdr = [c.value or "" for c in ws[1]]
    pcol = {COL[h.split("\n")[0].replace(" ※", "")]: i + 1 for i, h in enumerate(hdr)
            if h.endswith("\nA 제품") and h.split("\n")[0].replace(" ※", "") in COL}
    acol = {COL[h.split("\n")[0].replace(" ※", "")]: i + 1 for i, h in enumerate(hdr)
            if h.endswith("\n정답") and h.split("\n")[0].replace(" ※", "") in COL}
    st_col = hdr.index("A 제품 상태") + 1
    inc_col = next(i + 1 for i, h in enumerate(hdr) if h.startswith("비교 포함"))
    fmt_col = hdr.index("형식") + 1
    neg_col = next(i + 1 for i, h in enumerate(hdr) if h.startswith("음성"))
    rows, by_rel = [], {}
    for row in range(2, ws.max_row + 1):
        no = ws.cell(row, 1).value
        rel = f"{ws.cell(row, 2).value}/{ws.cell(row, 3).value}"
        fmt = str(ws.cell(row, fmt_col).value or "")
        if rel in by_rel:
            rep.errors.append(("기록표 중복", rel, f"번호 {by_rel[rel][0]}·{no}"))
        by_rel[rel] = (no, row)
        rows.append((no, rel, fmt, bool(ws.cell(row, neg_col).value), "(암호)" in fmt))
    for rel in sorted(set(rep.counts) | set(rep.status)):
        if rel not in by_rel:
            rep.errors.append(("기록표에 없는 경로", rel, "보고서에는 있으나 정답표 번호와 맞출 수 없음"))
    verdict, table = judge(rows, rep)
    n = 0
    for no, rel, fmt, neg, locked in rows:
        row = by_rel[rel][1]
        c = dict(rep.counts.get(rel, {}))
        if c.get("ip") and "ip_other" in pcol:      # A 제품 'IP 주소' 하나를 사람 연결·그 밖·초과로 나눔 (D-148, D-158)
            ip, other, extra = split_ip(c["ip"], int(ws.cell(row, acol["ip"]).value or 0),
                                        int(ws.cell(row, acol["ip_other"]).value or 0))
            if "ip_excess" in pcol:
                c["ip"], c["ip_other"], c["ip_excess"] = ip, other, extra
            else:                                   # 초과 칸이 없는 예전 정답표: 전처럼 사람 연결 IP 칸에 더함
                c["ip"], c["ip_other"] = ip + extra, other
        for t, col in pcol.items():
            ws.cell(row, col, c.get(t, 0))
        ws.cell(row, st_col, rep.status.get(rel) or ("검출" if c else "검출 없음"))
        ws.cell(row, inc_col, verdict[no][0])
        n += bool(c)

    for name in ("비교 포함 근거", "형식별 판정", "보고서 오류"):
        if name in wb.sheetnames:
            del wb[name]
    ev = wb.create_sheet("비교 포함 근거")
    ev.append(["번호", "파일", "형식", "비교 포함", "판정 기준", "근거", "A 제품 상태"])
    for no, rel, fmt, neg, locked in rows:
        v = verdict[no]
        ev.append([no, rel, fmt, v[0], v[1], v[2], ws.cell(by_rel[rel][1], st_col).value])
    ft = wb.create_sheet("형식별 판정")
    ft.append(["판정 기준", "양성 대조 수", "A 제품 검출 파일 수", "판정"])
    for (kind, val), (cnt, hit) in sorted(table.items()):
        ft.append([f"{kind} '{val}'", cnt, hit, "확인 불가" if cnt == 0 else ("N" if hit == 0 else "Y")])
    er = wb.create_sheet("보고서 오류")
    er.append(["종류", "경로(시료 폴더 기준)", "내용"])
    for e in rep.errors:
        er.append(list(e))
    if not rep.errors:
        er.append(["(없음)", "", "모든 행을 정답표 번호와 맞춤"])
    for sh, widths in ((ev, (6, 60, 18, 10, 26, 60, 26)), (ft, (34, 14, 22, 10)), (er, (20, 60, 60))):
        for i, w in enumerate(widths):
            sh.column_dimensions[chr(65 + i)].width = w

    g = wb["안내"]
    r0 = g.max_row + 2
    lines = ["A 제품 결과: 검사 보고서(HTML)에서 옮김. 검출 내역에 없는 파일은 0. 보고서의 컴퓨터명·사용자명·IP 는 옮기지 않음.",
             "A 제품 검사 정보: " + (", ".join(f"{k} {v}" for k, v in rep.meta.items()) or "(보고서에 없음)"),
             "A 제품 검사 설정: " + (settings_note or "(기록 안 함 — 네 번째 인자로 적을 수 있음)"),
             "'비교 포함': 형식마다 양성 대조 시료 가운데 A 제품이 하나라도 검출했으면 Y, 모두 검출 없음이면 N(읽지 못한 형식), "
             "양성 대조가 없으면 '확인 불가', 암호 파일은 N. 확장자 변조 파일은 실제 형식으로 판정. 근거는 '비교 포함 근거'·'형식별 판정' 시트.",
             f"보고서 오류 {len(rep.errors)}건 ('보고서 오류' 시트), 시료 폴더 밖 행 {rep.outside}개는 뺌."]
    for i, t in enumerate(lines):
        g.cell(r0 + i, 1, t)
    wb.save(out)
    return n


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    print("검출 있는 파일", fill(*sys.argv[1:]))
