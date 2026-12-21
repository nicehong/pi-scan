"""D-189: 업체(사업자) 목록의 사업장 전화·주소는 개인정보로 보지 않음 (사용자 결정 2026-12-21 '안 A').
업체 현황표(업체명·대표자·등록일·사업장 주소·업체 전화·홈페이지·영업 상태)에서 대표자 이름과 같은 줄이라 사업장 전화가
'가능성 높음'으로 잡히던 것. 대표자 휴대전화는 그대로 개인정보. 값은 모두 합성 값."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector  # noqa: E402


def kinds(text, near=None):
    d = Detector()
    return sorted({f.type_id for f in d.scan(text, near=near)}), dict(d.dropped)


ROW = "1 종로구 가나결혼 홍길동 2020.01.02 서울특별시 종로구 대학로 12, 301호 02-765-4321 www.ganawed.com 영업"


class BizListing(unittest.TestCase):
    def test_status_word_rows(self):
        for t in (ROW, ROW.replace("영업", "휴업"), ROW + " 2021.3.4. 시정명령"):
            k, dr = kinds(t)
            self.assertNotIn("tel", k, t)
            self.assertNotIn("address", k, t)
            self.assertTrue(any("사업자 정보" in x for x in dr), t)

    def test_status_on_next_line(self):
        k, _ = kinds("3 종로구 다라결혼 김민수 2020.1.2. 서울특별시 종로구 대학로 12 02-765-4321", near=[ROW])
        self.assertNotIn("tel", k)

    def test_owner_mobile_kept(self):
        k, _ = kinds("2 중구 다라결혼 김민수 20.03.04. 서울특별시 중구 필동로 5 010-2345-6789 휴업")
        self.assertIn("mobile", k)

    def test_person_contacts_kept(self):
        self.assertIn("tel", kinds("담당자 홍길동 02-2345-6789 영업 관련 문의")[0])
        self.assertIn("tel", kinds("자택 02-2345-6789 영업")[0])
        self.assertIn("tel", kinds("영업부 홍길동 02-2345-6789")[0])

    def test_csv_headers(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("상호,대표자,소재지,전화번호\n가나결혼,홍길동,서울특별시 종로구 대학로 12,02-765-4321\n")
            r = scan_file(p, dict(defaults(), reuse_unchanged=False))
            self.assertNotIn("tel", r["counts"])
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("업체명,담당자,담당자 연락처\n가나결혼,홍길동,02-765-4321\n")
            r = scan_file(p, dict(defaults(), reuse_unchanged=False))
            self.assertIn("tel", r["counts"])       # 담당자 연락처 열은 사람의 번호


if __name__ == "__main__":
    unittest.main()
