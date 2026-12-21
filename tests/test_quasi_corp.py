"""D-190 법인등록번호 모양 판별 · D-191 주소·생년월일·차량번호 결합 판정 (사용자 결정 2026-12-21). 값은 모두 합성 값.
- D-190: 앞 4자리가 등기관서별 분류번호(별표 2), 5~6자리가 법인종류별 분류번호(별표 3)이면 법인등록번호 모양 —
  주민 검증번호가 틀리거나 1920년 이전 출생 모양이면 주민번호에서 뺌. 2020.10 이후 출생 모양·'주민' 표지가 있으면 그대로
- D-191: 이름·개인 번호·다른 준식별자와 이어지면 원래 등급, 혼자면 '의심'"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector, rrn_checksum  # noqa: E402


def mk(front, g, ok=True):
    for c in "0123456789":
        if rrn_checksum(front + g + "23456" + c) == ok:
            return f"{front}-{g}23456{c}"
    raise AssertionError


def rrn(t):
    d = Detector()
    return [f.grade for f in d.scan(t) if f.type_id == "rrn"], dict(d.dropped)


class CorpShape(unittest.TestCase):
    def test_dropped(self):
        for v in (mk("110111", "1", False), mk("110111", "1", True), mk("131111", "2", True), mk("180114", "1", False)):
            g, dr = rrn(v)
            self.assertEqual(g, [], v)
            self.assertTrue(any("법인등록번호 모양" in k for k in dr), v)

    def test_kept(self):
        self.assertEqual(rrn(mk("110111", "3", True))[0], ["sure"])          # 2011년생 진짜 번호 모양(검증번호 맞음)
        self.assertTrue(rrn(mk("210111", "3", False))[0])                    # 2021년생 — 검증번호 없는 새 체계라 빼지 않음
        self.assertTrue(rrn("주민등록번호 " + mk("110111", "1", True))[0])   # '주민' 표지
        self.assertEqual(rrn(mk("820301", "1", True))[0], ["sure"])          # 등기관서 번호가 아님


def q(t, near=None):
    return [(f.type_id, f.grade) for f in Detector().scan(t, near=near) if f.type_id in ("address", "birth", "vehicle")]


class QuasiLink(unittest.TestCase):
    def test_alone_is_suspect(self):
        self.assertEqual(q("주소: 서울특별시 종로구 대학로 12"), [("address", "suspect")])
        self.assertEqual(q("생년월일 1990.01.01"), [("birth", "suspect")])
        self.assertEqual(q("차량 12가 3456"), [("vehicle", "suspect")])

    def test_linked_keeps_grade(self):
        self.assertEqual(q("홍길동 생년월일 1990.01.01"), [("birth", "likely")])
        self.assertEqual(q("차량번호 12가3456 연락처 010-2345-6789"), [("vehicle", "likely")])
        self.assertEqual(q("생년월일 1990.01.01 주소 서울특별시 종로구 대학로 12"), [("birth", "likely"), ("address", "likely")])
        self.assertEqual(q("주소: 서울특별시 종로구 대학로 12", near=["성명: 홍길동"]), [("address", "likely")])
        self.assertEqual(q("생년월일: 1987.04.21", near=["자택 전화 02-982-3075"]), [("birth", "likely")])


if __name__ == "__main__":
    unittest.main()
