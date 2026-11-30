"""'약 N쪽' 계산(D-55) 정확도 재기 — LibreOffice 가 있는 개발 PC 에서만 (프로그램은 이 도구를 쓰지 않음).

    python tools/calibrate_pages.py [작업 폴더]

합성 문서(가짜 문장, 문단 길이·표·쪽 나누기·영문 섞임이 다른 6종)를 만들고, LibreOffice 로 .doc 과 PDF 로 바꾼 뒤
PDF 의 실제 쪽과 PI-Scan 이 .doc 에서 계산한 쪽을 '표지 NNN' 표시마다 비교한다.
앞 3종은 값을 정할 때 쓴 문서, 뒤 3종(v_*)은 확인용 문서다.
"""
from __future__ import annotations

import collections
import os
import random
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FILLS = {"a": "업무 협조 요청에 따라 관련 자료를 정리하여 보고드리며 세부 일정과 예산은 붙임 자료를 참고하시기 바랍니다 ",
         "b": "개인정보 보호 계획에 따른 점검 결과를 붙임과 같이 제출하오니 검토 후 회신 바랍니다 ",
         "e": "Report ID 2026-1130 status OK, see attachment B (v2.1) for details. "}


def make(path, seed, mode):
    import docx
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt
    R = random.Random(seed)
    d = docx.Document()
    st = d.styles["Normal"]
    st.font.size = Pt(10)
    st.font.name = "NanumGothic"
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "NanumGothic")
    st.paragraph_format.space_after = Pt(8)
    st.paragraph_format.line_spacing = 1.08
    for s in d.sections:
        s.page_height, s.page_width = Mm(297), Mm(210)
        s.top_margin = s.bottom_margin = s.left_margin = s.right_margin = Mm(25.4)
    k = 0
    for i in range(180):
        if mode == "short":
            n = R.randint(10, 60)
        elif mode == "long":
            n = R.randint(150, 600)
        else:
            n = R.choice([R.randint(5, 50), R.randint(60, 300), R.randint(300, 800)])
        fill = FILLS["e"] if mode == "eng" and R.random() < .5 else FILLS["b" if mode.startswith("v") or mode in ("eng", "table") else "a"]
        txt = (fill * 20)[:n]
        if i % 8 == 0:
            k += 1
            txt += f" 표지{k:03d}"
        d.add_paragraph(txt)
        if mode in ("mixed", "table") and i % 15 == 7:
            t = d.add_table(rows=R.randint(3, 6), cols=R.randint(2, 5))
            for row in t.rows:
                for c in row.cells:
                    c.text = fill[:R.randint(3, 50)]
        if mode != "short" and i in (60, 130):
            d.add_page_break()
    d.save(path)


def main():
    import pypdfium2 as pdfium
    from pii.extractors.legacy import extract_doc
    from pii.settings import defaults
    work = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
    os.makedirs(work, exist_ok=True)
    sets = [("short", 7, "short"), ("long", 7, "long"), ("mixed", 7, "mixed"),
            ("v_eng", 99, "eng"), ("v_table", 99, "table"), ("v_plain", 99, "v_plain")]
    total = collections.Counter()
    for name, seed, mode in sets:
        src = os.path.join(work, name + ".docx")
        make(src, seed, mode)
        for fmt in ("doc", "pdf"):
            subprocess.run(["soffice", "--headless", "--convert-to", fmt, "--outdir", work, src],
                           check=True, capture_output=True)
        pdf = pdfium.PdfDocument(os.path.join(work, name + ".pdf"))
        truth = {}
        for i in range(len(pdf)):
            for m in re.finditer(r"표지\s*(\d{3})", pdf[i].get_textpage().get_text_range()):
                truth[int(m.group(1))] = i + 1
        diffs = []
        for seg in extract_doc(os.path.join(work, name + ".doc"), defaults()):
            m = re.search(r"표지\s*(\d{3})", seg.text)
            if m and int(m.group(1)) in truth:
                diffs.append(seg.page_at(m.start()) - truth[int(m.group(1))])
        c = collections.Counter(abs(x) for x in diffs)
        total.update(c)
        print(f"{name}: 실제 {len(pdf)}쪽, 표지 {len(diffs)}개, 정확 {c[0]}, 1쪽 차이 {c[1]}, "
              f"2쪽 이상 {sum(v for d, v in c.items() if d >= 2)}")
    n = sum(total.values())
    print(f"전체: 정확 {total[0] / n:.0%}, ±1쪽 이내 {(total[0] + total[1]) / n:.0%}")


if __name__ == "__main__":
    main()
