"""휴대전화 바로 옆 이름·쉼표로 이은 이름 명단 — 늘 '의심' (D-214). 이름·번호는 모두 합성."""
import os
import tempfile
import time
import unittest

import tests._ocr_env  # noqa: F401
from pii import settings
from pii.detectors import Detector
from pii.scanner import scan_file

TEL = "010-2345-6781"


def names(text, header=None):
    kw = {}
    if header is not None:
        cells, pos = [], 0
        for v, h in zip(text.split("\t"), header):
            cells.append((pos, pos + len(v), h))
            pos += len(v) + 1
        kw = {"cells": cells, "header_at": lambda p: next((c[2] for c in cells if c[0] <= p <= c[1]), "")}
    return [(text[f.start:f.end], f.grade) for f in Detector().scan(text, **kw) if f.type_id == "name"]


class AdjacentNameTest(unittest.TestCase):
    def test_next_to_mobile(self):
        for t in ("박서연 {}", "박서연({})", "박서연: {}", "박서연 / HP. {}", "박서연 휴대폰 {}", "{} 박서연", "{} (박서연)", "박서연\t{}"):
            self.assertEqual(names(t.format(TEL)), [("박서연", "suspect")], t)

    def test_roster(self):
        want = [("박서연", "suspect"), ("한도윤", "suspect"), ("최지훈", "suspect")]
        for t in ("박서연, 한도윤, 최지훈", "참석: 박서연·한도윤·최지훈 등", "박서연/한도윤/최지훈"):
            self.assertEqual(names(t), want, t)
        self.assertEqual(names("박서연, 한도윤"), [])                       # 둘만 이어진 것은 낱말 나열과 가르기 어려움
        self.assertEqual(names("박서연, 예산안, 한도윤, 최지훈"), [])

    def test_not_names(self):
        for w in ("신도림", "한아름", "경희대", "신사동", "고양이", "사진은", "문의처", "담당자", "상담원", "사무실", "연락처", "운영팀"):
            self.assertEqual(names(f"{w} {TEL}"), [], w)
            self.assertEqual(names(f"{TEL} {w}"), [], w)
        for t in ("신도림, 오이도, 인덕원", "남한강, 임진강, 소양강", "백령도·선유도·선재도", "고려대, 연세대, 한양대", "도라지, 진달래, 채송화", "공덕동·용강동·소하동"):
            self.assertEqual(names(t), [], t)
        self.assertEqual(names("박서연 02-2345-6781"), [])                 # 일반전화 옆은 이 규칙의 대상이 아님
        self.assertEqual(names(f"예) 박서연 {TEL}"), [])

    def test_table_header(self):
        self.assertEqual(names(f"박서연\t{TEL}", ["주문한분", "연락처"]), [("박서연", "suspect")])
        self.assertEqual(names(f"박서연\t{TEL}", ["상호", "연락처"]), [])      # 상호·지역·품목 열은 사람 이름이 아님
        self.assertEqual(names(f"박서연\t{TEL}", ["성명", "연락처"]), [("박서연", "likely")])      # 원래 규칙이 찾은 것은 그대로

    def test_other_grades_unchanged(self):
        """이 규칙으로 찾은 이름은 주소·일반전화의 연결 판단에 쓰지 않는다 — 명단이 있다고 옆 주소의 등급이 오르지 않음."""
        roster = "이서윤, 박서연, 한도윤"
        d = Detector()
        off = Detector(enabled=d.enabled - {"name"})
        for t in (f"{roster} 서울특별시 강남구 테헤란로 12", f"{roster} 02-2345-6781", f"{roster} 1985.03.15.생"):
            a = [(f.type_id, f.grade, f.start) for f in d.scan(t) if f.type_id != "name"]
            self.assertEqual(a, [(f.type_id, f.grade, f.start) for f in off.scan(t)], t)

    def test_does_not_change_other_items(self):
        """이름 모양만 본 성명은 가린 주민번호·IP 의 등급과 결합 판단을 바꾸지 않는다 (외부 검토 2026-12-24)."""
        def rows(t):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "a.txt")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(t + "\n")
                r = scan_file(p, settings.defaults())
            return [(x["type_id"], x["grade"], x["combo"]) for x in r["findings"] if x["type_id"] != "name"], r["masked_count"], r["record_combos"], len(r["findings"])
        for t in ("850315-1******", "접속 IP 121.134.5.16", f"연락 {TEL}"):
            a, b = rows(t), rows(t + " / 참고: 박서연, 한도윤, 최지훈")
            self.assertEqual(b[:3], a[:3], t)
            self.assertEqual(b[3], a[3] + 3, t)

    def test_places_and_remarks_are_not_names(self):
        self.assertEqual(names("관할: 동대문, 서대문, 동두천"), [])
        for w in ("노인정", "태양광", "오후중", "주유소", "정비소"):
            self.assertEqual(names(f"{w} {TEL}"), [], w)
        self.assertEqual(names(f"박서연\t{TEL}", ["설치처", "휴대전화"]), [])

    def test_long_roster_is_not_quadratic(self):
        t = time.process_time()
        self.assertEqual(len(names(", ".join(["박서연"] * 8000))), 8000)
        self.assertLess(time.process_time() - t, 3)                       # 고치기 전에는 8천 명에 2초, 2만 명에 12초로 제곱으로 늘었음


if __name__ == "__main__":
    unittest.main()
