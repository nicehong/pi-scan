"""이름 검출 보강 (D-131, 사용자 제보 2026-12-03). 합성 이름·합성 번호만.
① 역할어 뒤에 연달아 쓴 이름  ② 이름 뒤 영문 직함(PM 등)  ③ 묶음 항목명('성명 · 전화 :')·역할 표시('(총괄)')"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector, sentence_names  # noqa: E402


def names(text):
    return [text[s:e] for s, e, *_ in sorted(sentence_names(text))]


def found(text):
    return [(x.masked, x.grade) for x in Detector().scan(text) if x.type_id == "name"]


class ChainedNames(unittest.TestCase):
    def test_chain_after_role(self):
        cases = {
            "V1.0 2026.04.06 최초 작성 최초 작성 박서연 한도윤": ["박서연", "한도윤"],
            "작성 박서연, 한도윤, 최지훈": ["박서연", "한도윤", "최지훈"],
            "담당 박서연 및 한도윤": ["박서연", "한도윤"],
            "검토자: 정다은·윤서준": ["정다은", "윤서준"],
        }
        for text, want in cases.items():
            self.assertEqual(names(text), want, text)

    def test_chain_stops_at_words(self):
        cases = {
            "작성 박서연 보고서 제출": ["박서연"],
            "담당 박서연 사업관리 총괄": ["박서연"],
            "작성 박서연 검토 완료": ["박서연"],
            "작성 방법은 아래와 같습니다 공정성 확보": [],
        }
        for text, want in cases.items():
            self.assertEqual(names(text), want, text)


class EnglishTitle(unittest.TestCase):
    def test_found(self):
        for text, want in {"박서연 PM": ["박서연"], "한도윤PL 확인": ["한도윤"], "사업 책임: 최지훈 PMO": ["최지훈"],
                           "강민지 CTO가 발표": ["강민지"]}.items():
            self.assertEqual(names(text), want, text)

    def test_not_found(self):
        for text in ["프로젝트 PM 회의", "PM 박서연", "오후 PM 3시", "사업관리 PMO 운영", "제품 PO 검토", "PMP 자격"]:
            self.assertEqual(names(text), [], text)


class CompoundLabel(unittest.TestCase):
    def test_reported_shape(self):
        text = "성명 · 전화 : (총괄)박서연 PM · 010-2345-6789,"
        self.assertEqual(found(text), [("박*연", "likely")])

    def test_other_shapes(self):
        for text in ["성명/연락처: 한도윤 / 010-3456-7891", "성명: [총괄] 최지훈", "이름, 소속 : 정다은 (정보화팀)",
                     "담당자 · 연락처 : (실무)윤서준"]:
            self.assertEqual(len(found(text)), 1, text)
            self.assertEqual(found(text)[0][1], "likely", text)

    def test_not_names(self):
        for text in ["성명 · 전화 : 별도 제출", "이름/설명: 시스템관리", "성명 · 연락처 : (생략)", "성명 · 전화 : 해당 없음"]:
            self.assertEqual(found(text), [], text)


if __name__ == "__main__":
    unittest.main()
