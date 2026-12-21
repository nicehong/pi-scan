"""합성(가짜) 개인정보 샘플과 정답(JSON) 생성기 — 설계서 10.1

    python tests/make_samples.py [출력 폴더=tests/samples]

모든 값은 무작위로 만든 가짜이며 실존 인물 정보가 아니다.
정답 형식: {"files": {상대경로: {"status", "expect": [{"type","loc","grade"}], "exact", "masked", "sensitive", "is_pii_file"}}}
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sys
import zipfile

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

R = random.Random(20261130)
ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(ROOT, "samples")
FONT = next((p for p in ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "C:/Windows/Fonts/malgun.ttf",
                         "C:/Windows/Fonts/gulim.ttc", "C:/Windows/Fonts/batang.ttc",
                         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                         "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc")   # 마지막: RHEL 계열
             if os.path.exists(p)), None)
if FONT is None:
    sys.exit("한글 글꼴을 찾지 못했습니다 (PDF·이미지 샘플 생성에 필요). 맑은 고딕 등 한글 글꼴을 설치하세요.")


def lp(path: str) -> str:
    """Windows 260자 초과 경로 지원."""
    if os.name == "nt":
        path = os.path.abspath(path)
        if not path.startswith("\\\\?\\"):
            return "\\\\?\\" + path
    return path
ANS: dict = {"files": {}}

SURN = list("김이박최정강조윤장임한오서신권황안송전홍")
GIVEN = ["민준", "서연", "도윤", "하은", "지호", "수아", "예준", "지우", "시우", "서윤", "주원", "하윤", "건우", "채원"]
W = [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]


RAW: set = set()   # 심은 원문 값 (결과 파일에 없어야 함 — M5 검증용, 모두 가짜)


def _record(fn):
    def wrap(*a, **k):
        v = fn(*a, **k)
        RAW.add(v)
        return v
    return wrap


@_record
def name():
    return R.choice(SURN) + R.choice(GIVEN)


@_record
def rrn(valid=True, gender=None, foreign=False):
    while True:
        yy, mm, dd = R.randint(50, 99), R.randint(1, 12), R.randint(1, 28)
        g = gender or (R.choice("56") if foreign else R.choice("12"))
        body = f"{yy:02d}{mm:02d}{dd:02d}{g}{R.randint(0, 99999):05d}"
        s = sum(int(a) * b for a, b in zip(body, W))
        c = ((13 if foreign else 11) - s % 11) % 10
        if not valid:
            c = (c + R.randint(1, 9)) % 10
        if foreign and not valid and (11 - s % 11) % 10 == c:
            continue
        return f"{body[:6]}-{body[6:]}{c}"


@_record
def card(prefix="5409"):
    d = [int(x) for x in prefix] + [R.randint(0, 9) for _ in range(15 - len(prefix))]
    s = 0
    for i, n in enumerate(reversed(d)):
        n = n * 2 if i % 2 == 0 else n
        s += n - 9 if n > 9 else n
    d.append((10 - s % 10) % 10)
    x = "".join(map(str, d))
    return f"{x[:4]}-{x[4:8]}-{x[8:12]}-{x[12:]}"


@_record
def mobile(sep=True):
    a, b = R.randint(2000, 9999), R.randint(0, 9999)
    return f"010-{a}-{b:04d}" if sep else f"010{a}{b:04d}"


@_record
def email(n):
    return f"user{n:04d}.{R.choice(['kim', 'lee', 'park'])}@example.com"


@_record
def account():
    return f"{R.randint(100, 999)}-{R.randint(100, 999)}-{R.randint(100000, 999999)}"


def addr(dongho=False):
    s = f"서울특별시 {R.choice(['강남구', '서초구', '중구', '마포구'])} {R.choice(['테헤란로', '세종대로', '월드컵로'])} {R.randint(1, 400)}"
    return (s, s + (f", {R.randint(101, 115)}동 {R.randint(101, 1504)}호" if dongho else ""))


FP_LINES = [  # 3.3 오탐 방지 목록
    "작성일 2026-11-30, 시행 2026.9.11.",
    "합계 금액 1,234,567원 / 단가 12,000원",
    "프로그램 버전 1.2.3.4 (v10.0.0.1)",
    "우편번호 06236",
    "고객센터 대표번호 1588-1234, 1544-0000",
    "문서번호 제2026-123호",
    "주문번호 20261130123456",
    "송장번호 6012-3456-7890",
    "엑셀 일련번호 45291",
    "측정값 3.14159 2.71828 12.5678",
    "바코드 8801234567893",
    "회의 시각 10:30:00",
]
MASKED_LINES = ["처리 결과: 900101-1******, 010-****-1234, ab***@example.com"]


def add(path, **kw):
    rel = os.path.relpath(path, OUT).replace(os.sep, "/")
    entry = {"status": "detected", "expect": [], "exact": True, "masked": None, "sensitive": None,
             "is_pii_file": None}
    entry.update(kw)
    ANS["files"][rel] = entry
    return entry["expect"]


# ------------------------------------------------------------------ 1. CSV (CP949)
def make_csv():
    path = os.path.join(OUT, "01_고객명부.csv")
    hdr = ["번호", "성명", "주민등록번호", "휴대전화", "이메일", "주소", "메모"]
    exp = add(path, is_pii_file=True)
    with open(path, "w", encoding="cp949", newline="") as fh:
        fh.write(",".join(hdr) + "\r\n")
        for i in range(1, 301):
            n = i + 1
            nm = name()
            foreign = i % 15 == 0
            valid = R.random() < 0.8
            r = rrn(valid=valid or foreign, foreign=foreign)
            mob = mobile()
            em = email(i)
            plain, full = addr(dongho=(i % 3 == 0))
            memo = FP_LINES[i % len(FP_LINES)].replace(",", " ")
            fh.write(",".join([str(i), nm, r, mob, em, f'"{full}"', memo]) + "\r\n")
            L = lambda h: f"{n}행, 열 '{h}'"
            exp += [{"type": "name", "loc": L("성명"), "grade": "likely"},
                    {"type": "frn" if foreign else "rrn", "loc": L("주민등록번호"),
                     "grade": "sure" if (valid or foreign) else "likely"},
                    {"type": "mobile", "loc": L("휴대전화"), "grade": "sure"},
                    {"type": "email", "loc": L("이메일"), "grade": "sure"},
                    {"type": "address", "loc": L("주소"), "grade": "sure" if i % 3 == 0 else "likely"}]
    return path


# ------------------------------------------------------------------ 2. XLSX
def make_xlsx():
    import openpyxl
    path = os.path.join(OUT, "02_직원정보.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "직원"
    hdr = ["사번", "성명", "휴대전화", "은행", "급여계좌", "생년월일", "차량번호"]
    ws.append(hdr)
    exp = add(path, is_pii_file=True)
    cols = "ABCDEFG"
    for i in range(2, 102):
        mob = mobile(sep=False)
        ws.append([f"E{20240000 + i}", name(), int(mob), R.choice(["신한", "국민", "우리"]), account(),
                   f"19{R.randint(60, 99)}-{R.randint(1, 12):02d}-{R.randint(1, 28):02d}",
                   f"{R.randint(10, 99)}{R.choice('가나다라마')}{R.randint(1000, 9999)}"])
        L = lambda c: f"시트 '직원' {i}행 {c}열 (열 '{hdr[cols.index(c)]}')"
        exp += [{"type": "other_id", "loc": L("A"), "grade": "likely"},
                {"type": "name", "loc": L("B"), "grade": "likely"},
                {"type": "mobile", "loc": L("C"), "grade": "likely"},   # 숫자형 → 앞 0 복원, 구분자 없음
                {"type": "account", "loc": L("E"), "grade": "likely"},
                {"type": "birth", "loc": L("F"), "grade": "likely"},
                {"type": "vehicle", "loc": L("G"), "grade": "likely"}]
    fp = wb.create_sheet("참고")
    fp.append(["항목", "값"])
    for line in FP_LINES:
        fp.append(["오탐 방지", line])
    wb.save(path)


# ------------------------------------------------------------------ 3. XLS (구형)
def make_xls():
    import xlwt
    path = os.path.join(OUT, "03_명단_구형.xls")
    wb = xlwt.Workbook()
    ws = wb.add_sheet("명단")
    hdr = ["성명", "주민등록번호", "연락처"]
    for c, h in enumerate(hdr):
        ws.write(0, c, h)
    exp = add(path, is_pii_file=True, sensitive=[])
    for r in range(1, 21):
        ws.write(r, 0, name())
        ws.write(r, 1, rrn())
        ws.write(r, 2, mobile())
        L = lambda c: f"시트 '명단' {r + 1}행 {'ABC'[c]}열 (열 '{hdr[c]}')"
        exp += [{"type": "name", "loc": L(0), "grade": "likely"}, {"type": "rrn", "loc": L(1), "grade": "sure"},
                {"type": "mobile", "loc": L(2), "grade": "sure"}]
    wb.save(path)


# ------------------------------------------------------------------ 4. DOCX
def make_docx():
    import docx
    path = os.path.join(OUT, "04_입사지원서.docx")
    d = docx.Document()
    exp = add(path, sensitive=["건강"])
    nm, r, mob, em = name(), rrn(), mobile(), "applicant.hong@example.com"
    d.add_paragraph("입사지원서")
    d.add_paragraph(f"성명: {nm}")
    d.add_paragraph(f"주민등록번호: {r}")
    t = d.add_table(rows=3, cols=3)
    for c, h in enumerate(["성명", "휴대전화", "이메일"]):
        t.cell(0, c).text = h
    rows = [(name(), mobile(), "family.a@example.org"), (name(), mobile(), "family.b@example.org")]
    for ri, row in enumerate(rows, 1):
        for c, v in enumerate(row):
            t.cell(ri, c).text = v
    d.add_paragraph(f"건강 상태: 진단명 우울증, 비상 연락처 {mob}")
    d.add_paragraph("작성일 2026-11-30, 문서번호 제2026-123호")
    d.save(path)
    # 쪽 정보가 없는 문서라 글자 양으로 계산한 '약 1쪽' 이 붙는다 (D-55)
    exp += [{"type": "name", "loc": "약 1쪽, 2번째 문단", "grade": "likely"},
            {"type": "rrn", "loc": "약 1쪽, 3번째 문단", "grade": "sure"},
            {"type": "mobile", "loc": "약 1쪽, 4번째 문단", "grade": "sure"}]
    for ri in (2, 3):
        exp += [{"type": "name", "loc": f"약 1쪽, 표 1의 {ri}행 1열", "grade": "likely"},
                {"type": "mobile", "loc": f"약 1쪽, 표 1의 {ri}행 2열", "grade": "sure"},
                {"type": "email", "loc": f"약 1쪽, 표 1의 {ri}행 3열", "grade": "sure"}]


# ------------------------------------------------------------------ 5. PPTX
def make_pptx():
    from pptx import Presentation
    from pptx.util import Inches
    path = os.path.join(OUT, "05_사업설명.pptx")
    p = Presentation()
    s1 = p.slides.add_slide(p.slide_layouts[5])
    s1.shapes.title.text = "담당자 안내"
    tb = s1.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    tb.text_frame.text = f"담당 연락처 {mobile()} / manager.kim@example.com"
    s2 = p.slides.add_slide(p.slide_layouts[5])
    s2.shapes.title.text = "참고"
    s2.notes_slide.notes_text_frame.text = f"발표자 메모: 대상자 주민등록번호 {rrn()}"
    p.save(path)
    add(path, expect=[{"type": "mobile", "loc": "슬라이드 1", "grade": "sure"},
                      {"type": "email", "loc": "슬라이드 1", "grade": "likely"},   # 같은 줄 휴대전화와 결합 (D-188)
                      {"type": "rrn", "loc": "슬라이드 2 노트", "grade": "sure"}])


# ------------------------------------------------------------------ 6. PDF (+ 암호 PDF)
def _pdf_font() -> str:
    """PDF 용 한글 글꼴 이름. reportlab 은 PostScript 윤곽선 글꼴(RHEL 계열의 Noto Sans CJK .ttc 등)을 못 쓰므로,
    그때는 글꼴 파일이 필요 없는 reportlab 내장 한글 CID 글꼴(HYGothic-Medium)로 바꾼다.
    PI_SCAN_SAMPLE_CID=1 이면 일부러 CID 글꼴을 쓴다(대체 경로 시험용)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFError, TTFont
    if os.environ.get("PI_SCAN_SAMPLE_CID") != "1":
        try:
            pdfmetrics.registerFont(TTFont("KR", FONT, subfontIndex=0) if FONT.lower().endswith(".ttc") else TTFont("KR", FONT))
            return "KR"
        except TTFError:
            pass
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("HYGothic-Medium"))
    return "HYGothic-Medium"


def make_pdf():
    from reportlab.pdfgen import canvas
    kr = _pdf_font()
    path = os.path.join(OUT, "06_재직증명서.pdf")
    c = canvas.Canvas(path)
    c.setFont(kr, 12)
    lines = ["재직증명서", f"성명: {name()}", f"주민등록번호: {rrn()}", f"주소: {addr()[0]}", "발급일 2026-11-30"]
    for i, ln in enumerate(lines):
        c.drawString(72, 760 - i * 24, ln)
    c.showPage()
    c.setFont(kr, 12)
    c.drawString(72, 760, f"연락처 {mobile()}")
    c.drawString(72, 736, f"환불 계좌: 국민은행 {account()} 예금주 {name()}")
    c.save()
    add(path, expect=[{"type": "name", "loc": "1쪽 2번째 줄", "grade": "likely"},
                      {"type": "rrn", "loc": "1쪽 3번째 줄", "grade": "sure"},
                      {"type": "address", "loc": "1쪽 4번째 줄", "grade": "likely"},
                      {"type": "mobile", "loc": "2쪽 1번째 줄", "grade": "sure"},
                      {"type": "account", "loc": "2쪽 2번째 줄", "grade": "sure"},
                      {"type": "name", "loc": "2쪽 2번째 줄", "grade": "likely"}])
    enc = os.path.join(OUT, "91_암호문서.pdf")
    c = canvas.Canvas(enc, encrypt="secret1234")
    c.drawString(72, 760, "secret")
    c.save()
    add(enc, status="cannot", expect=[], message="암호가 걸린 문서")


# ------------------------------------------------------------------ 7. HWPX
def make_hwpx():
    path = os.path.join(OUT, "07_민원접수.hwpx")
    nm, r, mob = name(), rrn(), mobile()
    P = lambda t: f'<hp:p id="0"><hp:run charPrIDRef="0"><hp:t>{t}</hp:t></hp:run></hp:p>'
    cell = lambda t: f"<hp:tc><hp:subList>{P(t)}</hp:subList></hp:tc>"
    tbl = ('<hp:p id="0"><hp:run><hp:tbl rowCnt="2" colCnt="2"><hp:tr>' + cell("연락처") + cell(mob) +
           "</hp:tr><hp:tr>" + cell("주민등록번호") + cell(r) + "</hp:tr></hp:tbl></hp:run></hp:p>")
    sec = ('<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
           'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">' + P("민원 접수증") + P(f"민원인 성명: {nm}") + tbl +
           P("접수일 2026-11-30 &amp; 처리 예정") + "</hs:sec>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("META-INF/manifest.xml", '<?xml version="1.0"?><odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>')
        z.writestr("Contents/section0.xml", sec)
    add(path, expect=[{"type": "name", "loc": "약 1쪽, 2번째 문단", "grade": "likely"},
                      {"type": "mobile", "loc": "약 1쪽, 4번째 문단 (표 안)", "grade": "sure"},
                      {"type": "rrn", "loc": "약 1쪽, 6번째 문단 (표 안)", "grade": "sure"}])


# ------------------------------------------------------------------ 8. PNG (OCR)
def make_png():
    from PIL import Image, ImageDraw, ImageFont
    path = os.path.join(OUT, "08_신청서_스캔.png")
    img = Image.new("RGB", (1500, 330), "white")
    dr = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 44)
    lines = ["개인정보 수집 동의서", f"연락처: {mobile()}", "이메일: scan.user@example.com"]
    for i, ln in enumerate(lines):
        dr.text((40, 30 + i * 95), ln, fill="black", font=f)
    img.save(path)
    # OCR 결과는 엔진 판·학습 데이터에 따라 줄 나눔이 달라질 수 있다 (DECISIONS D-25)
    #  → 항목 검출과 위치 형식은 필수, 줄 번호 차이는 참고로만 보고(ocr=True), 정답 외 추가 검출 허용(exact=False)
    add(path, exact=False, ocr=True, expect=[{"type": "mobile", "loc": "이미지 글자 2번째 줄", "grade": "sure"},
                                   {"type": "email", "loc": "이미지 글자 3번째 줄", "grade": "likely"}])   # 앞 줄 휴대전화와 결합 (D-188)


# ------------------------------------------------------------------ 9. 오탐 방지·가려진 값
def make_fp():
    path = os.path.join(OUT, "09_오탐방지.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(FP_LINES + MASKED_LINES) + "\n")
    add(path, status=None, expect=[], exact=False, masked=3, fp_only=True)


# ------------------------------------------------------------------ 10. 여러 항목이 섞인 메모 (텍스트, 글자 위치까지 검증)
def make_memo():
    path = os.path.join(OUT, "10_업무메모.txt")
    nm, nm2 = name(), name()
    plain, full = addr(dongho=True)
    items = [
        (f"운전면허 서울 {R.randint(10, 99)}-{R.randint(100000, 999999)}-{R.randint(10, 99)}", None, "driver", "sure"),
        (f"여권번호 M{R.randint(10000000, 99999999)}", None, "passport", "likely"),
        (f"결제 카드 {card()}", None, "card", "sure"),
        (f"환불 계좌 신한은행 {account()} 예금주 {nm}", None, "account", "sure"),
        (f"비밀번호: Pa55word!", "Pa55word!", "password", "likely"),
        (f"자택 전화 02-{R.randint(200, 999)}-{R.randint(1000, 9999)}", None, "tel", "likely"),
        (f"생년월일: 1987.04.21", "1987.04.21", "birth", "likely"),
        (f"차량 {R.randint(10, 99)}나 {R.randint(1000, 9999)}", None, "vehicle", "likely"),
        (f"배송지 {full}", plain, "address", "sure"),
        (f"외국인등록번호 {rrn(foreign=True)}", None, "frn", "sure"),
        (f"성명 {nm2} 접속 IP 211.45.{R.randint(1, 254)}.{R.randint(1, 254)}", None, "ip", "sure"),
        (f"단말 MAC 3C:22:FB:{R.randint(10, 99)}:{R.randint(10, 99)}:A1", None, "mac", "likely"),
        (f"고객명 {nm} 위치 37.566535, 126.977969", "37.566535, 126.977969", "geo", "likely"),
        (f"환자번호: P{R.randint(1000000, 9999999)}", None, "other_id", "likely"),
        (f"보험 연락 011-{R.randint(200, 999)}-{R.randint(1000, 9999)}", None, "mobile", "likely"),
    ]
    exp = add(path)
    import re
    with open(path, "w", encoding="utf-8") as fh:
        for n, (line, val, tid, grade) in enumerate(items, 1):
            fh.write(line + "\n")
            if val is None:
                pats = {"driver": r"서울 \d{2}-\d{6}-\d{2}", "passport": r"M\d{8}", "card": r"\d{4}-\d{4}-\d{4}-\d{4}",
                        "account": r"\d{3}-\d{3}-\d{6}", "tel": r"02-\d{3}-\d{4}", "vehicle": r"\d{2}나 \d{4}",
                        "frn": r"\d{6}-\d{7}", "ip": r"211\.45\.\d+\.\d+", "mac": r"3C:[0-9A-F:]+", "other_id": r"P\d{7}",
                        "mobile": r"011-\d{3}-\d{4}"}
                val = re.search(pats[tid], line).group(0)
            s = line.index(val)
            exp.append({"type": tid, "loc": f"{n}번째 줄, {s + 1}~{s + len(val)}번째 글자", "grade": grade})
            for extra_name in ([nm] if tid in ("account", "geo") else []) + ([nm2] if tid == "ip" else []):
                s2 = line.index(extra_name)
                exp.append({"type": "name", "loc": f"{n}번째 줄, {s2 + 1}~{s2 + len(extra_name)}번째 글자", "grade": "likely"})


# ------------------------------------------------------------------ 11. 검사 못함·경계 사례
def make_edge():
    p = os.path.join(OUT, "90_손상문서.docx")
    with open(p, "wb") as fh:
        fh.write(b"PK\x03\x04 broken content")
    add(p, status="cannot", expect=[])
    p = os.path.join(OUT, "92_암호문서.xlsx")
    with open(p, "wb") as fh:
        fh.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504))
    add(p, status="cannot", expect=[], message="암호가 걸린 문서")
    p = os.path.join(OUT, "93_빈파일.txt")
    open(p, "w").close()
    add(p, status="clean", expect=[])
    # 사진 부가 정보 (D-53): 만든 사람(UTF-8)·설명·촬영 위치(GPS) — 그림에는 글자가 없음
    from PIL import Image as _Im
    p = os.path.join(OUT, "15_현장사진.jpg")
    ex = _Im.Exif()
    pname, pmob = name(), mobile()
    ex[0x013B] = pname.encode("utf-8")
    ex[0x010E] = f"현장 담당 연락처 {pmob}".encode("utf-8")
    ex[0x8825] = {1: "N", 2: (37.0, 33.0, 59.4), 3: "E", 4: (126.0, 58.0, 40.8)}
    _Im.new("RGB", (320, 200), "white").save(p, exif=ex)
    add(p, expect=[{"type": "name", "loc": "부가 정보 '만든 사람'", "grade": "likely"},
                   {"type": "mobile", "loc": "부가 정보 '설명'", "grade": "sure"},
                   {"type": "geo", "loc": "부가 정보 '촬영 위치'", "grade": "suspect"}])
    # 압축 안의 파일도 꺼내 검사 (D-50): 위치는 '안의 경로 › 위치'
    p = os.path.join(OUT, "94_보관자료.zip")
    zmob = mobile()
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("자료/명단.txt", f"행사 안내\n연락처 {zmob}\n")
        z.writestr("자료/설명.mp4", b"\x00" * 16)
    add(p, expect=[{"type": "mobile", "loc": f"자료/명단.txt › 2번째 줄, 5~{4 + len(zmob)}번째 글자", "grade": "sure"}])
    p = os.path.join(OUT, "95_매우긴줄.txt")
    mob = mobile()
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("가" * 450_000 + f" 연락처 {mob} " + "나" * 10)
    s = 450_000 + len(" 연락처 ")
    add(p, expect=[{"type": "mobile", "loc": f"1번째 줄, {s + 1}~{s + len(mob)}번째 글자", "grade": "sure"}])
    # PDF→HTML(pdf2htmlEX) 보도자료 구조 (0.3.0 버그 리포트 재현, D-36) — 모두 가짜 값
    n1, n2 = name(), name()
    tel1 = f"02-{R.randint(2000, 9999)}-{R.randint(1000, 9999)}"
    tel2 = f"044-{R.randint(200, 999)}-{R.randint(1000, 9999)}"
    b64 = "iVBORw0KGgo" + "AbCdNaXyZ" + "Q" * 300          # 이미지 데이터 속 'dNa' (유전정보 키워드 오탐 재현)
    sp = '<span class="_ _1"></span>'
    lines = ["보도자료", f"2026.11.0{sp}6.(금) 16:{sp}00", "담당 부서", "인공지능정책과", "책임자", "과 장", n1, f"({tel1})",
             "담당자", "사무관", n2, f"({tel2})", f"문의 메일 news.{R.randint(100, 999)}@example.go.kr",
             f"연락처 010-{R.randint(2000, 9999)}-{sp}{R.randint(1000, 9999)}"]
    body = "".join(f'<div class="t m0 x1 h2 y{i} ff1 fs0 fc0 sc0 ls0 ws0">{t}</div>' for i, t in enumerate(lines))
    html_doc = ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>보도자료(시험)</title>'
                '<style>/* pdf2htmlEX.css Copyright 2012,2013 Lu Wang <developer@example.com> */ .t{position:absolute}</style>'
                '<script>/* pdf2htmlEX.js Copyright 2013 Lu Wang <developer@example.com> */</script></head><body>'
                f'<div id="page-container"><div id="pf1" class="pf w0 h0"><img src="data:image/png;base64,{b64}"/>'
                f'{body}</div></div></body></html>')
    p = os.path.join(OUT, "13_보도자료_변환.html")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(html_doc)
    RAW.update({n1, n2, tel1, tel2})
    add(p, sensitive=[], expect=[
        {"type": "name", "loc": "1쪽 7번째 줄", "grade": "likely"},
        {"type": "tel", "loc": "1쪽 8번째 줄", "grade": "likely"},    # 이름과 이어진 업무 전화 (D-181)
        {"type": "name", "loc": "1쪽 11번째 줄", "grade": "likely"},
        {"type": "tel", "loc": "1쪽 12번째 줄", "grade": "likely"},    # D-181
        {"type": "email", "loc": "1쪽 13번째 줄", "grade": "likely"},   # 앞 줄 이름과 결합 (D-188)
        {"type": "mobile", "loc": "1쪽 14번째 줄", "grade": "sure"}])
    # 자막·동영상 (PLAN 2-A)
    mob, r = mobile(), rrn()
    p = os.path.join(OUT, "11_강의자막.srt")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(f"1\n00:00:02,000 --> 00:00:05,000\n오늘 강의를 시작합니다\n\n2\n00:03:25,500 --> 00:03:29,000\n문의 연락처는\n{mob} 입니다\n\n")
    add(p, expect=[{"type": "mobile", "loc": "자막 00:03:25 (7번째 줄)", "grade": "sure"}])
    p = os.path.join(OUT, "12_교육영상.smi")
    with open(p, "w", encoding="cp949") as fh:
        fh.write("<SAMI><BODY>\n<SYNC Start=1000><P Class=KRCC>안내\n"
                 f"<SYNC Start=125000><P Class=KRCC>수강생 주민번호<br>{r}\n<SYNC Start=130000><P Class=KRCC>&nbsp;\n</BODY></SAMI>\n")
    add(p, expect=[{"type": "rrn", "loc": "자막 00:02:05 (3번째 줄)", "grade": "sure"}])
    p = os.path.join(OUT, "12_교육영상.mp4")
    with open(p, "wb") as fh:
        fh.write(b"\x00\x00\x00\x18ftypmp42" + R.randbytes(5000))
    add(p, status="cannot", expect=[], message="동영상")
    # DRM 이 걸린 파일 흉내 (머리 표시 + 무작위 바이트) — 실제 Fasoo 형식이 아니라 동작 확인용
    for fname in ("96_DRM문서.docx", "97_DRM메모.txt", "98_DRM명단.csv"):
        p = os.path.join(OUT, fname)
        with open(p, "wb") as fh:
            fh.write(b"<!-- FasooSecureContainer (simulated) -->" + R.randbytes(30000))
        add(p, status="cannot", expect=[], message="암호화")
    # 260자 초과 긴 경로
    d = os.path.join(OUT, "long", *(["아주긴폴더이름_" + "가" * 20] * 8))
    os.makedirs(lp(d), exist_ok=True)
    p = os.path.join(d, "긴경로_연락처.txt")
    mob = mobile()
    with open(lp(p), "w", encoding="utf-16") as fh:   # UTF-16 판별도 함께 확인
        fh.write(f"연락처 {mob}\n")
    add(p, expect=[{"type": "mobile", "loc": "1번째 줄, 5~17번째 글자", "grade": "sure"}])


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(lp(OUT))
    os.makedirs(OUT)
    make_csv(); make_xlsx(); make_xls(); make_docx(); make_pptx(); make_pdf(); make_hwpx(); make_png()
    make_fp(); make_memo(); make_edge()
    with open(os.path.join(OUT, "answers.json"), "w", encoding="utf-8") as fh:
        json.dump(ANS, fh, ensure_ascii=False, indent=1)
    RAW.update({"Pa55word!", "1987.04.21", "scan.user@example.com", "manager.kim@example.com",
                "applicant.hong@example.com", "family.a@example.org", "family.b@example.org"})
    with open(os.path.join(os.path.dirname(OUT), "raw_values.json"), "w", encoding="utf-8") as fh:
        json.dump(sorted(RAW), fh, ensure_ascii=False)
    print(f"샘플 {len(ANS['files'])}개와 정답 생성: {OUT}")


if __name__ == "__main__":
    main()
