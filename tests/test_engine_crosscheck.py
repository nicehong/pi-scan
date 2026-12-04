"""D-161: 공개 탐지 엔진의 시험 사례로 교차 점검해 찾은 빈틈 6가지 (2026-12-04). 값은 모두 합성."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pii.detectors import Detector  # noqa: E402

D = Detector()


def got(text, tid=None):
    return [(f.type_id, f.grade) for f in D.scan(text) if tid is None or f.type_id == tid]


class ParenMobile(unittest.TestCase):          # ①
    def test_paren(self):
        for t in ("연락처: (010) 9876-5432", "연락처 (010)9876-5432"):
            self.assertEqual(got(t, "mobile"), [("mobile", "sure")], t)

    def test_inside_paren_still(self):
        self.assertEqual(got("담당자(010-9876-5432)", "mobile")[0][0], "mobile")


class AccountNoHyphen(unittest.TestCase):      # ②
    def test_label(self):
        for t in ("계좌번호: 12345678901234", "입금계좌 1002345678901", "환불 계좌 3333012345678"):
            self.assertEqual([x[0] for x in got(t, "account")], ["account"], t)

    def test_no_label(self):
        for t in ("관리번호 12345678901234", "주문 12345678901234", "12345678901234"):
            self.assertEqual(got(t, "account"), [], t)

    def test_phone_not_account(self):
        self.assertEqual(got("계좌번호 01098765432", "account"), [])


class IntlTel(unittest.TestCase):              # ③
    def test_same_grade_as_domestic(self):
        for intl, dom in (("대표전화 +82-2-2345-6789", "대표전화 02-2345-6789"),
                          ("사무실 +82-31-234-5678", "사무실 031-234-5678"),
                          ("+82 (0)2 2345 6789", "02 2345 6789")):
            self.assertEqual(got(intl, "tel"), got(dom, "tel"), intl)
            self.assertTrue(got(intl, "tel"), intl)


class CodeLike13(unittest.TestCase):           # ④
    def test_dropped(self):
        for t in ("https://cdn.example.com/img/9001011234568.png", "C:\\data\\9001011234568.txt",
                  "photo-9001011234568", "\"created_at\": 9001011234568", "updated_ts=9001011234568"):
            self.assertEqual(got(t, "rrn"), [], t)

    def test_label_wins(self):
        self.assertEqual(got("주민번호 9001011234568", "rrn"), [("rrn", "sure")])


class NumberContextRrn(unittest.TestCase):     # ⑤
    def test_valid_checksum_suspect(self):
        self.assertEqual(got("주문번호 900101-1234568", "rrn"), [("rrn", "suspect")])

    def test_label_after_word_keeps(self):
        self.assertEqual(got("주문번호 없음, 주민등록번호 900101-1234568", "rrn"), [("rrn", "sure")])

    def test_plain_label(self):
        self.assertEqual(got("주민등록번호 900101-1234568", "rrn"), [("rrn", "sure")])


class DocIp(unittest.TestCase):                # ⑥
    def test_dropped(self):
        for v in ("192.0.2.15", "198.51.100.20", "203.0.113.7", "8.8.8.8", "1.1.1.1", "168.126.63.1", "164.124.101.2"):
            self.assertEqual(got(f"접속 IP {v}", "ip"), [], v)

    def test_normal_kept(self):
        self.assertTrue(got("접속 IP 211.234.56.7", "ip"))


if __name__ == "__main__":
    unittest.main()
