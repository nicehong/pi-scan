"""D-179: 예시 문맥과 URN 식별자 안의 번호는 개인정보로 잡지 않음 (2026-12-15 수행사 실제 공공데이터 결과의 오탐).
① 지침 문서의 '〈예시〉' 제목 줄 다음 줄 '공소외 김OO(주민등록번호 모양)에게 전달하여'
② 해양자원명 'urn:mrn:iala:aton:kr:000000-0000000' 처럼 쌍점으로 이은 영문 식별자 안의 13자리
값은 모두 합성 값(검증번호를 맞춰 만든 가짜 번호)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector, example_heading, rrn_checksum  # noqa: E402


def fake_rrn(front="820301", back6="123456"):
    for c in "0123456789":
        d = front + back6 + c
        if rrn_checksum(d):
            return f"{front}-{back6}{c}"
    raise AssertionError


RRN = fake_rrn()


def kinds(text, header=None):
    det = Detector()
    return sorted(f.type_id for f in det.scan(text, (lambda p: header) if header else None))


class InlineExample(unittest.TestCase):
    def test_example_marker_same_line(self):
        for t in (f"예시) 공소외 김가상({RRN})에게 전달",
                  f"(예: 홍길동 {RRN})",
                  f"작성예시: 연락처 010-2345-6789",
                  f"<작성 예시> 이메일 hong@test.co.kr",
                  f"sample: 010-2345-6789",                  # 영문 표지는 쌍점과 함께만 (D-182 — '시료(sample) 채취자'는 예시 아님)
                  f"담당 홍길동 010-2345-6789 (예시)"):
            self.assertEqual([k for k in kinds(t) if k != "name"], [], t)

    def test_not_example_words(self):
        # '공예시장'·'(예산)'·'예약' 은 예시 표지가 아님 — 그대로 검출
        self.assertIn("mobile", kinds("공예시장 담당 연락처 010-2345-6789"))
        self.assertIn("mobile", kinds("(예산) 담당 연락처 010-2345-6789"))
        self.assertIn("rrn", kinds(f"주민등록번호 {RRN}"))

    def test_example_column_header(self):
        self.assertNotIn("mobile", kinds("010-2345-6789", header="작성 예시"))
        self.assertIn("mobile", kinds("010-2345-6789", header="연락처"))

    def test_heading(self):
        for h in ("〈예시〉", "<작성 예시>", "[예시 1]", "<항로표지 해양자원명 부여 예시>", "예)"):
            self.assertTrue(example_heading(h), h)
        for h in ("공예시장 안내", "이 지침은 판결서 등의 이유에 기재된 주민등록번호를 비실명 처리하는 방법과 예시를 정한다", ""):
            self.assertFalse(example_heading(h), h)


class UrnIdentifier(unittest.TestCase):
    def test_urn(self):
        d = RRN
        for t in (f"urn:mrn:iala:aton:kr:{d}", f"urn:mrn:iala:obj:kr:publication:objectCard:{d}",
                  f"항로표지 대표MRN (무형) urn:mrn:iala:aton:kr:{d}"):
            self.assertNotIn("rrn", kinds(t), t)

    def test_plain_colon_label_still_found(self):
        self.assertIn("rrn", kinds(f"주민번호:{RRN}"))
        self.assertIn("rrn", kinds(f"RRN: {RRN}"))
        self.assertIn("mobile", kinds("TEL:010-2345-6789"))


class HeadingLines(unittest.TestCase):
    """실제 검사 흐름: '〈예시〉' 제목 줄 뒤 빈 줄이 아닌 3줄은 예시, 그 뒤는 다시 검사"""
    def test_scan_file(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        text = "\n".join([
            "제8조 (판결서 등의 이유에 대한 비실명 처리)",
            "",
            "〈예시〉",
            f"* 공소외 김가상({RRN})에게 전달하여 ⇒",
            "",
            "호 생략)에게 전달하여",
            "제9조 (별지에 대한 비실명 처리)",
            "판결서 등의 별지에 기재된 사건관계인의 정보도 비실명 처리한다.",
            "첫째 줄",
            f"담당 연락처 010-2345-6789 주민등록번호 {RRN}",
        ])
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "지침.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
            res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        got = sorted({f["type_id"] if isinstance(f, dict) else f.type_id for f in res["findings"]})
        self.assertIn("mobile", got)
        self.assertIn("rrn", got)
        rrn_lines = [f for f in res["findings"] if (f["type_id"] if isinstance(f, dict) else f.type_id) == "rrn"]
        self.assertEqual(len(rrn_lines), 1, "예시 줄의 번호는 빠지고 마지막 줄만 남아야 함")
        self.assertGreaterEqual((res.get("dropped") or {}).get("예시 문맥(작성 예로 든 값)", 0), 1)


if __name__ == "__main__":
    unittest.main()


class ExampleStateBoundaries(unittest.TestCase):
    """GPT 검토 2번: 예시 제목 줄 상태가 압축 안 다른 파일로 넘어가지 않고, 작업자 분할과 결과가 같으며,
    D-36 이름 규칙은 여전히 앞 두 줄만 본다"""
    def _settings(self, **kw):
        from pii.settings import defaults
        return dict(defaults(), reuse_unchanged=False, **kw)

    def test_zip_member_resets_example_state(self):
        import zipfile
        from pii.scanner import scan_file
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "묶음.zip")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("a.txt", "안내\n〈예시〉\n")
                z.writestr("b.txt", f"신청인 주민등록번호 {RRN}\n")
            res = scan_file(p, self._settings())
        self.assertEqual(res["counts"].get("rrn"), 1, "앞 파일의 예시 제목이 다음 파일 첫 줄을 가리면 안 됨")

    def test_blocks_same_as_whole(self):
        from pii.scanner import scan_file
        lines = []
        for i in range(6):
            lines += [f"본문 {i}", "〈예시〉", f"공소외 김가상({RRN})", "", f"신청인 연락처 010-2345-67{i:02d}", f"기타 {i}"]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "긴문서.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
            whole = scan_file(p, self._settings())
            n, size = 3, 2
            parts = [scan_file(p, self._settings(_seg_blocks=(k, n, size))) for k in range(n)]
        key = lambda f: (f["type_id"], f["location"])  # noqa: E731
        got = sorted(key(f) for r in parts for f in r["findings"])
        self.assertEqual(got, sorted(key(f) for f in whole["findings"]))
        self.assertNotIn("rrn", whole["counts"])

    def test_d36_name_rule_still_two_lines(self):
        det = Detector()
        near2 = [f.type_id for f in det.scan("홍길동", near=["담당자", "본문"])]
        near3 = [f.type_id for f in det.scan("홍길동", near=["담당자", "본문", "다른 줄"])]
        self.assertIn("name", near2)
        self.assertNotIn("name", near3)
