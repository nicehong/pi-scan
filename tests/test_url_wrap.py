"""D-186: 웹 주소가 줄바꿈으로 끊겨 다음 줄이 숫자로 시작할 때 그 숫자를 주민번호 등으로 잡던 오탐 (2026-12-21 사용자 제보).
'경향신문, …, <https://www.khan.co.kr/…/article/202204262206015>' 가 PDF·한글에서 '…/article/20' ⏎ '2204262206015>' 로 끊기면
둘째 줄의 13자리가 주민번호 '의심'으로 잡혔음. 진짜 개인정보(웹 주소 다음 줄의 휴대전화·'주민번호' 표지)는 그대로 검출.
기사 주소는 공개 기사 인용문이고, 개인정보 값은 모두 합성 값."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector  # noqa: E402

FULL = (" 경향신문, “원자력발전소, 크기 작으면 안전?”, 2022.4.26.(최종 접속일: 2024.11.21.), "
        "<https://www.khan.co.kr/economy/economy-general/article/202204262206015>")


class UrlWrap(unittest.TestCase):
    def test_every_wrap_position(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        start = FULL.index("<https")
        bad = []
        with tempfile.TemporaryDirectory() as d:
            for cut in range(start + 8, len(FULL) - 1):
                p = os.path.join(d, f"a{cut}.txt")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(FULL[:cut] + "\n" + FULL[cut:] + "\n")
                r = scan_file(p, dict(defaults(), reuse_unchanged=False))
                if r["findings"]:
                    bad.append((cut, [x["type_id"] for x in r["findings"]]))
        self.assertEqual(bad, [])

    def test_inside_one_segment(self):
        self.assertEqual(Detector().scan("<https://www.khan.co.kr/economy/article/20\n2204262206015>"), [])

    def test_real_values_after_url_line_kept(self):
        near = ["https://www.nia.or.kr/board/20"]
        self.assertIn("mobile", [f.type_id for f in Detector().scan("010-2345-6789 홍길동", near=near)])
        self.assertIn("rrn", [f.type_id for f in Detector().scan("주민번호 820301-1234565", near=near)])
        # 앞 줄이 웹 주소로 끝나지 않으면(빈칸·문장) 이어진 것이 아님
        self.assertIn("rrn", [f.type_id for f in Detector().scan("8203011234565", near=["참고 https://www.nia.or.kr/ 를 보세요."])])
        self.assertIn("rrn", [f.type_id for f in Detector().scan("8203011234565", near=["안내문 끝"])])


    def test_lone_number_after_url_line_kept(self):
        # D-187 (GPT 검토): 줄 끝에 홀로 있는 13자리는 웹 주소의 이어짐이라는 표시(>·)·/ 등)가 없으면 진짜 값으로 판정
        from pii.detectors import rrn_checksum
        v = next("820301123456" + c for c in "0123456789" if rrn_checksum("820301123456" + c))
        near = ["https://www.nia.or.kr/board/20"]
        self.assertIn("rrn", [f.type_id for f in Detector().scan(v, near=near)])
        self.assertIn("rrn", [f.type_id for f in Detector().scan(v + " 홍길동", near=near)])
        self.assertEqual([f.type_id for f in Detector().scan(v + ">", near=near)], [])


if __name__ == "__main__":
    unittest.main()
