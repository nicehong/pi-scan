"""결과 내보내기(CSV·엑셀)의 수식 삽입 방어 (2차 심층 QA ⑥, D-123). 합성 자료만.

파일 이름·경로·사유처럼 밖에서 들어온 글자가 '=', '+', '-', '@' 로 시작하거나, 그 앞에 탭·줄바꿈·공백이 붙어도
스프레드시트가 수식으로 실행하지 않게 한다. 정상적인 음수(-5, -3.2)는 그대로 숫자 모양으로 둔다.
LibreOffice 가 있으면 실제로 열어(계산된 값으로 바꿔 내보내) 수식이 실행되지 않았는지 본다. Excel 은 사용자 확인 필요.
"""
import csv
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.exporter import _safe  # noqa: E402

DANGER = ["=1+1", "+1+1", "-1+1", "@SUM(1,1)", "\t=1+1", "\r=1+1", "\n=1+1", " =1+1", "  @SUM(2,2)",
          "\t\t+3+4", "=HYPERLINK(\"http://example.invalid\",\"x\")"]
KEEP = ["-5", "-3.2", "홍길동", "C:\\문서\\명단.xlsx", "010-5234-5678", "가-나", "5-3"]


class SafeValue(unittest.TestCase):
    def test_dangerous_prefixed(self):
        for v in DANGER:
            self.assertEqual(_safe(v)[:1], "'", repr(v))

    def test_normal_kept(self):
        for v in KEEP:
            self.assertEqual(_safe(v), v, repr(v))
        self.assertEqual(_safe(5), 5)
        self.assertIsNone(_safe(None))


@unittest.skipUnless(shutil.which("soffice") and os.name != "nt", "LibreOffice 없음")
class LibreOfficeOpens(unittest.TestCase):
    """실제 내보낸 CSV·엑셀을 LibreOffice 로 열어 계산 결과로 다시 저장 — 수식이 실행됐다면 '2' 같은 값이 나온다."""

    def test_csv_and_xlsx_not_evaluated(self):
        from pii.exporter import _write_csv_rows, _write_xlsx_rows
        d = tempfile.mkdtemp()
        try:
            rows = [["값"]] + [[v] for v in DANGER]
            c = os.path.join(d, "t.csv")
            x = os.path.join(d, "t.xlsx")
            _write_csv_rows(c, rows)
            _write_xlsx_rows(x, rows)
            lo = ["soffice", "--headless", f"-env:UserInstallation=file://{d}/lo"]
            for src in (c, x):
                mid = os.path.join(d, "mid_" + os.path.basename(src).replace(".", "_"))
                out = os.path.join(d, "out_" + os.path.basename(src).replace(".", "_"))
                # CSV 는 가장 엄격하게 '수식 실행'을 켜고 연다(옵션 13번째 = 수식 계산). 엑셀 파일은 그대로 연다
                filt = ["--infilter=CSV:44,34,76,1,,0,false,true,false,false,false,-1,true"] if src.endswith(".csv") else []
                subprocess.run(lo + filt + ["--convert-to", "ods", "--outdir", mid, src], check=True, capture_output=True, timeout=120)
                subprocess.run(lo + ["--convert-to", "csv", "--outdir", out, os.path.join(mid, "t.ods")],
                               check=True, capture_output=True, timeout=120)
                got = [r[0] if r else "" for r in csv.reader(open(os.path.join(out, "t.csv"), encoding="utf-8", errors="replace"))][1:]
                self.assertEqual(len(got), len(DANGER), got)            # 실제로 읽었는지
                for v, g in zip(DANGER, got):
                    self.assertNotIn(g.strip(), ("2", "7", "4", "x"), f"{os.path.basename(src)}: {v!r} 가 수식으로 실행됨 → {g!r}")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
