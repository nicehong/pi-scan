"""오탐 줄이기 규칙이 진짜 개인정보를 놓치게 하지 않는지 (D-157, 2026-12-04 핵심 덕목 점검). 합성 값만.

- 번호 문맥 낱말(바코드·문서번호 등)보다 값에 가까운 개인정보 표지가 있으면 그 표지를 따른다
- 로트·유통기한 문맥의 새 체계(2020.10 이후) 주민번호는 버리지 않고 '의심'
- '법인등록번호' 표지 바로 뒤라도 외국인 검증식이 맞으면 버리지 않고 '의심'(법인 탐지는 가져가지 않음)
- 오탐 방어는 그대로: 번호 문맥만 있는 값·검증번호 틀린 옛 체계 로트 번호·880 바코드는 검출하지 않음
- 검출하지 않고 뺀 후보는 사유별 개수만 결과·엑셀 요약에 남김(값·위치 없음)
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES, defaults  # noqa: E402

W = [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]


def rrn(b12: str, ok: bool = True, foreign: bool = False) -> str:
    s = sum(int(a) * w for a, w in zip(b12, W))
    c = ((13 if foreign else 11) - s % 11) % 10
    if not ok:
        c = (c + 3) % 10
    return f"{b12[:6]}-{b12[6:]}{c}"


def luhn(p15: str) -> str:
    d = [int(x) for x in p15]
    s = 0
    for i, n in enumerate(reversed(d)):
        n = n * 2 if i % 2 == 0 else n
        s += n - 9 if n > 9 else n
    return p15 + str((10 - s % 10) % 10)


R_OLD = rrn("850315123456")
R_OLD_BAD = rrn("850315123456", ok=False)
R_NEW = rrn("210315412345", ok=False)         # 새 체계(검증번호 없음)
R_88 = rrn("880512123456")
F_OK = rrn("900101512345", foreign=True)
F_BAD = rrn("900101512345", ok=False, foreign=True)
C = luhn("540912345678901")
CARD = f"{C[:4]}-{C[4:8]}-{C[8:12]}-{C[12:]}"

# (이름, 글, 항목, 기대 등급 또는 None=아무 등급)
MUST_FIND = [
    ("로트 문맥 + 옛 체계 주민(검증번호 맞음)", f"생산 로트 확인 담당자 주민 {R_OLD}", "rrn", "suspect"),
    ("로트 문맥 + 옛 체계(표지 없음)", f"배치번호 옆 메모 {R_OLD}", "rrn", "suspect"),
    ("로트 문맥 + 새 체계 주민(표지 있음)", f"제조일자 확인, 주민등록번호 {R_NEW}", "rrn", "suspect"),
    ("로트 문맥 + 새 체계 주민(표지 없음)", f"제조일자 2026-01-05 수령 아동 {R_NEW}", "rrn", "suspect"),
    ("유통기한 문맥 + 새 체계(하이픈 없음)", f"유통기한 확인 {R_NEW.replace('-', '')}", "rrn", "suspect"),
    ("1988년생 하이픈 없음(바코드 모양)", f"고객 {R_88.replace('-', '')}", "rrn", "sure"),
    ("1988년생 상품 목록", f"상품 목록 {R_88.replace('-', '')}", "rrn", "sure"),
    ("법인번호 줄의 외국인번호(외국인 표지)", f"법인등록번호 110111-0123459 대표 외국인등록번호 {F_OK}", "frn", "sure"),
    ("법인 표지 바로 뒤 외국인 검증식 맞음", f"법인등록번호: {F_OK}", "frn", "suspect"),
    ("서버 접속 기록의 사용자 IP", "서버 접속 기록 user=hong 10.20.30.40", "ip", None),
    ("주문번호 문맥의 휴대전화", "주문번호 2026120400123 연락처 010-2345-6789", "mobile", "sure"),
    ("버전 문맥 옆 이메일", "버전 1.2.3.4 문의 hong.gd@example.com", "email", "likely"),   # 주소에 이름이 드러남 (D-188)
    ("바코드 문맥 뒤 결제카드", f"바코드 8801234567893 결제카드 {CARD}", "card", "sure"),
    ("바코드 낱말 뒤 결제카드", f"바코드 확인 결제카드 {CARD}", "card", "sure"),
    ("문서번호 뒤 담당 전화", "문서번호 제2026-123호 담당 홍길동 02-2100-3456", "tel", None),   # 이름 없는 담당 직통은 D-180 에서 제외
]
MUST_SKIP = [
    ("바코드만", "바코드 8801234567893", ("rrn", "frn")),
    ("880 바코드 모양(검증번호 틀림)", f"상품 {rrn('880512123456', ok=False).replace('-', '')}", ("rrn",)),
    ("로트 문맥 + 옛 체계 검증번호 틀림", f"생산 로트 {R_OLD_BAD}", ("rrn",)),
    ("법인 표지 바로 뒤 외국인 검증번호 틀림", f"법인등록번호: {F_BAD}", ("frn",)),
    ("문서번호 뒤 번호(표지 없음)", "문서번호 02-2100-3456", ("tel",)),
    ("주문번호 뒤 카드 모양", f"주문번호 {C}", ("card",)),
]


class RecallGuard(unittest.TestCase):
    def setUp(self):
        self.det = Detector(enabled=defaults()["enabled_types"])

    def test_must_find(self):
        for name, text, tid, grade in MUST_FIND:
            with self.subTest(name):
                fs = [f for f in self.det.scan(text) if f.type_id == tid]
                self.assertTrue(fs, f"놓침: {name}")
                if grade:
                    self.assertEqual(fs[0].grade, grade, (name, fs[0].evidence))

    def test_must_skip(self):
        for name, text, tids in MUST_SKIP:
            with self.subTest(name):
                self.assertFalse([f for f in self.det.scan(text) if f.type_id in tids], f"오탐: {name}")

    def test_evidence_explains_suspect(self):
        f = next(x for x in self.det.scan(f"제조일자 2026-01-05 수령 아동 {R_NEW}") if x.type_id == "rrn")
        self.assertIn("LOT·제조번호 문맥과 충돌", " ".join(f.evidence))
        f = next(x for x in self.det.scan(f"법인등록번호: {F_OK}") if x.type_id == "frn")
        self.assertIn("법인 표지와 충돌 — 외국인 검증식 맞음", " ".join(f.evidence))

    def test_corp_detector_does_not_take_frn(self):
        """법인 탐지를 켜도 외국인 검증식이 맞는 값은 외국인 쪽 하나로만 (같은 값 두 번 세지 않음)"""
        det = Detector(enabled=ALL_TYPES)
        ids = [f.type_id for f in det.scan(f"법인등록번호: {F_OK}")]
        self.assertEqual(ids.count("frn"), 1)
        self.assertNotIn("corp", ids)

    def test_dropped_reasons_recorded(self):
        self.det.scan(f"바코드 {R_OLD_BAD.replace('-', '')}")       # 생년월일은 맞는 13자리 — 번호 문맥으로 뺌
        self.det.scan(f"생산 로트 {R_OLD_BAD}")
        self.det.scan(f"법인등록번호: {F_BAD}")
        keys = " ".join(self.det.dropped)
        self.assertIn("번호 문맥 낱말 '바코드'", keys)
        self.assertIn("LOT·제조번호 문맥", keys)
        self.assertIn("법인 표지", keys)
        for k in self.det.dropped:
            self.assertNotRegex(k, r"\d{6}", "사유에 값을 넣지 않음")


class DroppedInResult(unittest.TestCase):
    """파일 결과·요약·엑셀에 뺀 후보 사유별 개수만 (값·위치 없음)"""

    def test_scan_file_and_summary(self):
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(f"바코드 {R_OLD_BAD.replace('-', '')}\n생산 로트 {R_OLD_BAD}\n담당 휴대전화 010-2345-6789\n")
        st = dict(defaults(), reuse_unchanged=False)
        r1 = scan_file(p, st)
        r2 = scan_file(p, st)
        self.assertEqual(r1.get("dropped"), r2.get("dropped"), "같은 프로세스에서 다시 검사해도 그 파일 몫만")
        # 같은 값을 여러 항목(주민·계좌 등)이 각각 후보로 보고 뺄 수 있어 '뺀 후보 수'는 값 수와 다를 수 있음
        self.assertTrue(any("바코드" in k for k in r1["dropped"]) and any("LOT" in k for k in r1["dropped"]), r1.get("dropped"))
        self.assertEqual((r1.get("counts") or {}).get("mobile"), 1)
        raw = str(r1["dropped"])
        self.assertNotIn(R_OLD_BAD.replace("-", ""), raw)
        self.assertNotIn(R_OLD_BAD, raw)

        from pii import exporter
        from pii.scanner import Scanner
        sc = Scanner()
        sc.files = [dict(r1, path=p, index=0)]
        sc.options = st
        rows = exporter.summary_rows(sc)
        flat = [str(c) for r in rows for c in r]
        i = next(k for k, r in enumerate(rows) if r and str(r[0]).startswith("검출하지 않고 뺀 후보"))
        self.assertEqual(rows[i][1], sum(r1["dropped"].values()))
        self.assertTrue(any("바코드" in x for x in flat))
        self.assertFalse(any(R_OLD_BAD.replace("-", "")[:6] in x for x in flat))


class DroppedThroughScanner(unittest.TestCase):
    """실제 검사 경로(여러 작업자·이어서 검사 저장)에서도 압축이 깨지지 않고 사유별 개수가 요약에 모임
    (이어서 검사 저장이 '뺀 후보' 칸이 없는 결과에서 KeyError 로 압축을 '검사 못함'으로 만들던 것 재발 방지)"""

    def test_zip_and_summary(self):
        import shutil
        import zipfile

        from pii.scanner import Scanner
        d = tempfile.mkdtemp()
        try:
            with zipfile.ZipFile(os.path.join(d, "묶음.zip"), "w") as z:
                z.writestr("명단.txt", "담당 휴대전화 010-2345-6789\n")            # 뺀 후보 없음
                z.writestr("로트.txt", f"생산 로트 {R_OLD_BAD}\n")
            with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as fh:
                fh.write(f"바코드 {R_OLD_BAD.replace('-', '')}\n")
            sc = Scanner()
            sc.start([d], dict(defaults(), reuse_unchanged=False), previous=None)
            sc.wait(120)
            z = next(f for f in sc.files if f["path"].endswith("묶음.zip"))
            self.assertNotEqual(z["status"], "cannot", z.get("message"))
            self.assertEqual((z.get("counts") or {}).get("mobile"), 1)
            dr = sc.summary().get("dropped_by_reason") or {}
            self.assertTrue(any("LOT" in k for k in dr) and any("바코드" in k for k in dr), dr)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TableHeaderMemory(unittest.TestCase):
    """열 제목이 값과 이어지지 않는 형식(PDF·한글·파워포인트·이미지·글 파일 속 표)의 위쪽 표 머리 줄 (D-159)"""

    def _scan(self, lines, name="a.txt"):
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return scan_file(p, dict(defaults(), reuse_unchanged=False))

    def grades(self, res, tid):
        return [f["grade"] for f in res["findings"] if f["type_id"] == tid]

    def test_lot_table_rows_far_from_header(self):
        rows = ["품목 | 로트번호 | 제조일자 | 수량"] + [f"시약 {c} | {R_NEW} | 2026-01-0{i} | 3" for i, c in enumerate("ABCDE", 1)]
        g = self.grades(self._scan(rows), "rrn")
        self.assertEqual(g, ["suspect"] * 5, "머리 줄에서 먼 행도 로트 문맥 — 버리지 않고 '의심'")

    def test_corp_table_frn_checksum(self):
        rows = ["법인명 | 법인등록번호 | 대표번호"] + [f"(주)가나{i} | {F_OK} | 1588-0000" for i in range(4)]
        self.assertEqual(self.grades(self._scan(rows), "frn"), ["suspect"] * 4)

    def test_person_table_not_downgraded(self):
        rows = ["성명 | 주민등록번호 | 주문번호"] + [f"홍길동 | {R_OLD} | 2026120400{i}" for i in range(4)]
        self.assertEqual(self.grades(self._scan(rows), "rrn"), ["sure"] * 4, "주민 낱말이 있는 머리 줄은 기억하지 않음")

    def test_header_forgotten_after_lines_and_weak_words(self):
        rows = ["품목 | 로트번호"] + ["메모"] * 31 + [f"수령 아동 {R_NEW}"]
        self.assertEqual(self.grades(self._scan(rows), "rrn"), ["likely"], "30줄이 지나면 잊음")
        rows = ["성명 | 금액 | 합계"] + [f"수령 아동 {R_NEW}"]
        self.assertEqual(self.grades(self._scan(rows), "rrn"), ["likely"], "금액·합계 같은 약한 낱말은 머리 줄로 기억하지 않음")

    def test_page_change_resets(self):
        sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
        import edition5 as e5
        from make_bmt import Doc
        from pii.scanner import scan_file
        trap = Doc("송장", "csv", True, [("주문번호|운송장번호|바코드", [])] + [("2026120400123|1234-5678-9012|8801234567893", [])] * 3, 0)
        person = Doc("명단", "txt", False, [(f"수령 아동 {R_NEW}", [])], 0)
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.pdf")
        e5.w_pdf_multi(p, [trap, person])
        res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        self.assertEqual(self.grades(res, "rrn"), ["likely"], "다른 쪽(다른 문서)의 표 머리 줄은 쓰지 않음")


if __name__ == "__main__":
    unittest.main()
