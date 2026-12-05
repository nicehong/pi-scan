"""0.5.34 릴리스 전 독립 검토에서 찾은 버그 (D-167, 2026-12-05) — 값은 모두 합성"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402

D = Detector(enabled=ALL_TYPES)


def has(t, tid):
    return [f.grade for f in D.scan(t) if f.type_id == tid]


CASES = [  # (문장, 항목, 찾아야 하면 True)
    # A1·A2 — D-161 '코드 속 13자리' 규칙이 진짜 주민번호를 버리던 퇴행
    ("홍길동/900101-1234568/010-2345-6789", "rrn", True), ("ID-900101-1234568", "rrn", True),
    ("Contacts: 900101-1234568", "rrn", True), ("Format: 900101-1234568", "rrn", True),
    ("Results: 9001011234568 주민", "rrn", True),
    ("https://cdn.example.com/img/9001011234568.png", "rrn", False), ("photo-9001011234568", "rrn", False),
    ("\"created_at\": 9001011234568", "rrn", False),
    # A3·A4 — 일반 낱말과 겹치는 은행 약칭·용량 표기 KB
    ("부산 2023 2024 2025 실적", "account", False), ("하나 1500 2000 2500 원", "account", False),
    ("택배 601234567890 부산으로 출발했습니다", "account", False), ("결과 123456789012 하나도 없음", "account", False),
    ("파일 크기 500 KB 123456789012", "account", False), ("첨부 2 KB 1234 5678 9012", "account", False),
    ("부산은행 110-234-567890", "account", True), ("110234-56-789012 국민은행으로", "account", True),
    ("KB 110-234-567890", "account", True), ("케이뱅크 110234567890로 설정", "account", True),
    # A5 — 자릿수 하나 밀림
    ("계좌번호 1234567890", "account", True), ("계좌번호 12 3456 789012", "account", True),
    # A6 — 괄호 설명 속 표지
    ("1990.01.15 (생년월일, 만 35세)", "birth", True), ("0312345678 (전화, 09시~18시)", "tel", True),
    ("회원코드 K48201937 여권번호 M48201937", "passport", True),
    # A7 — '현재 주소' 칸 제목
    ("생년월일: 1990-01-15 현재 주소: 서울특별시 중구", "birth", True), ("자녀(2020년 12월 31일 현재의 태아", "birth", False),
    ("1990년 12월 31일이전에 출생한 사람", "birth", False),
    # A12 — '나는' 앞 경계·흔한 낱말
    ("나는 고양이입니다", "name", False), ("떠나는 김민수입니다", "name", False), ("저는 김완수입니다.", "name", True),
    # A13 — IPv4 표지
    ("IPv4: 1.2.3.4", "ip", True),
    # A14 — 점 형식 MAC 의 다른 표지
    ("물리 주소 0a1b.2c3d.4e5f", "mac", True),
    # A15 — 0으로 시작하는 띄어 쓴 산업은행 형식
    ("계좌 031 1234 5678 901 산업은행", "account", True), ("계좌 010 9876 5432", "account", False),
]


class ReleaseReview(unittest.TestCase):
    def test_cases(self):
        bad = [(t, tid, want, has(t, tid)) for t, tid, want in CASES if bool(has(t, tid)) != want]
        self.assertEqual(bad, [])

    def test_header_dotted_rrn(self):                     # A8
        r = [f for f in D.scan("900101.1234568", header_at=lambda p: "주민등록번호") if f.type_id == "rrn"]
        self.assertTrue(r)

    def test_mask_two_digit_year(self):                   # A9
        f = [f for f in D.scan("생년월일: 88.07.14") if f.type_id == "birth"][0]
        self.assertNotIn("0", f.masked[3:])

    def test_spaced_dropped_counted_once(self):           # A10
        import collections
        d = Detector()
        d.dropped = collections.Counter()
        d.scan("1990년 1월 1일 이전에 출생한 사람 휴대 0 1 0 2 3 4 5 6 7 8 9")
        self.assertEqual(sum(v for k, v in d.dropped.items() if "기준 날짜" in k), 1)

    def test_spaced_fullwidth_nbsp(self):                 # A11
        for t in ("휴대폰：０ １ ０ ２ ３ ４ ５ ６ ７ ８ ９", "휴대 0 1 0 2 3 4 5 6 7 8 9"):
            self.assertTrue(has(t, "mobile"), t)


if __name__ == "__main__":
    unittest.main()


class ScannerReview(unittest.TestCase):
    """검토 C: 나눠 검사 때 뺀 후보 수(D-157)가 부풀던 결함, 화면 목록의 묶음 보관본, 조치 완료 뒤 뺀 후보 수 (D-167)"""

    @classmethod
    def setUpClass(cls):
        import tempfile
        import zipfile
        cls.tmp = tempfile.mkdtemp()
        w = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
        b = "900101123456"
        c = (11 - sum(int(x) * y for x, y in zip(b, w)) % 11) % 10
        bad = f"{b[:6]}-{b[6:]}{(c + 1) % 10}"          # 검증번호가 틀린 합성 값 — LOT 문맥에서 '뺀 후보'
        with zipfile.ZipFile(os.path.join(cls.tmp, "lot.zip"), "w") as z:
            for i in range(6):
                z.writestr(f"m{i}.txt", (f"LOT No. {bad}\n연락처 010-2345-67{i:02d}\n") * 20)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _scan(self, workers):
        from pii import partscan
        from pii.scanner import Scanner
        from pii.settings import defaults
        old = partscan.MIN_SPLIT_SEC
        partscan.MIN_SPLIT_SEC = 0.0
        try:
            sc = Scanner()
            sc.start([self.tmp], dict(defaults(), workers=workers, ocr_enabled=False))
            sc.wait(300)
        finally:
            partscan.MIN_SPLIT_SEC = old
        return sc

    def test_dropped_same_when_split(self):
        one, three = self._scan(1), self._scan(3)
        self.assertEqual(one.files[0].get("dropped"), three.files[0].get("dropped"))
        self.assertEqual(sum(one.files[0]["dropped"].values()), 120)

    def test_rows_and_removed(self):
        sc = self._scan(1)
        with sc.lock:
            sc.files[0] = dict(sc.files[0], zparts=[{"x": 1}])
        self.assertNotIn("zparts", sc.file_rows()[0])
        sc.mark_removed(0, "삭제")
        self.assertEqual(sc.files[0].get("dropped"), {})
        self.assertNotIn("zparts", sc.files[0])


class SpoofReview(unittest.TestCase):
    """검토 C: 문서끼리 확장자를 바꾼 파일이 '손상'으로 빠지던 것, 압축 안 자막이 확장자 변조로 잡히던 것 (D-167)"""

    @classmethod
    def setUpClass(cls):
        import tempfile
        import zipfile
        import docx
        cls.tmp = tempfile.mkdtemp()
        d = docx.Document()
        d.add_paragraph("연락처 010-2345-6789")
        d.save(os.path.join(cls.tmp, "a.docx"))
        import shutil
        shutil.copyfile(os.path.join(cls.tmp, "a.docx"), os.path.join(cls.tmp, "a_as.xlsx"))
        with zipfile.ZipFile(os.path.join(cls.tmp, "sub.zip"), "w") as z:
            z.writestr("자막.srt", "1\n00:03:25,000 --> 00:03:27,000\n연락처 010-2345-6789\n")

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_doc_renamed(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        r = scan_file(os.path.join(self.tmp, "a_as.xlsx"), defaults())
        self.assertEqual(r["status"], "detected", r.get("message"))
        self.assertIn("확장자 변조", r["format"])

    def test_subtitle_in_zip(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        r = scan_file(os.path.join(self.tmp, "sub.zip"), defaults())
        f = r["findings"][0]
        self.assertIn("00:03:25", f["location"])
        self.assertFalse(any("확장자 변조" in e for e in f["evidence"]))
