"""글자 인식 결과의 흔한 전화번호 오인식 보정 (D-153, BMT 시료 3판 미탐 3건). 합성 값만.

- 지역·휴대전화 번호 첫 자리 0 을 6·8·O 로 읽음 → 고친 결과가 실제 번호대일 때만 0 으로
- 번호 묶음 안에 빈칸 하나 → 빈칸을 번호 끝으로 옮김 (줄 길이 그대로 — 위치 정보 유지)
- 고친 값의 검출 등급은 '가능성 높음'까지, 근거 '글자 인식 보정'
- 문서 글자(글자 인식 아님)에는 쓰지 않는다
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.extractors import binary  # noqa: E402
from pii.extractors.binary import ocr_fix  # noqa: E402
from pii.settings import defaults  # noqa: E402


class OcrFix(unittest.TestCase):
    def test_lead_digit(self):
        for raw, want in (("주무관(631-721-8914), 이메일", "주무관(031-721-8914), 이메일"),
                          ("값 831-721-8914", "값 031-721-8914"),
                          ("휴대 610-2345-6789", "휴대 010-2345-6789"),
                          ("O10-2345-6789", "010-2345-6789"),
                          ("대표 62-123-4567", "대표 02-123-4567"),
                          ("인터넷 670-1234-5678", "인터넷 070-1234-5678")):
            r = ocr_fix(raw)
            self.assertEqual(str(r), want, raw)
            self.assertEqual(len(r), len(raw))
            self.assertTrue(r.fixes and r.fixes[0][2].startswith("글자 인식 보정"))

    def test_space_inside_number(self):
        for raw, want in (("주무관(02-4364-1 559), 이메일", "주무관(02-4364-1559 ), 이메일"),
                          ("전화 031-72 1-8914", "전화 031-721-8914 ")):
            r = ocr_fix(raw)
            self.assertEqual(str(r), want, raw)
            self.assertEqual(len(r), len(raw))

    def test_not_changed(self):
        for raw in ("생산일 2026-12-04 08:30", "상품 6312-123-4567", "6971-123-4567", "주문 691-123-4567",
                    "A631-721-8914", "1631-721-8914", "계좌 123-45-67890", "02-123-4567", "금액 1 234원",
                    "031-721-8914 외 2건", "쪽 6 / 12"):
            r = ocr_fix(raw)
            self.assertEqual(str(r), raw, raw)
            self.assertEqual(r.fixes, [], raw)


class OcrFixInScan(unittest.TestCase):
    """이미지 검사 경로: 근거·등급 상한이 결과에 들어가고, 문서 글자에는 쓰이지 않음"""

    def _scan(self, lines, name="a.png"):
        from PIL import Image

        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        Image.new("RGB", (40, 20), "white").save(p)
        fake = [ocr_fix(x) for x in lines]
        with mock.patch.object(binary, "ocr_lines", lambda img, settings: fake):
            return scan_file(p, dict(defaults(), reuse_unchanged=False))

    def test_image_finding_has_note_and_grade_cap(self):
        res = self._scan(["담당자 휴대전화 610-2345-6789", "자택 전화 631-721-8914"])
        fs = [f for f in res["findings"] if f["type_id"] in ("mobile", "tel")]
        self.assertEqual(sorted(f["type_id"] for f in fs), ["mobile", "tel"])
        for f in fs:
            self.assertTrue(any(str(e).startswith("글자 인식 보정") for e in f["evidence"]), f["evidence"])
            self.assertNotEqual(f["grade"], "sure", "고친 값은 '확실'까지 올리지 않음")

    def test_plain_text_not_fixed(self):
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("담당자 휴대전화 610-2345-6789\n")
        res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        self.assertFalse([f for f in res["findings"] if f["type_id"] == "mobile"], "문서 글자는 보정하지 않음")


class FakeTess:
    """가짜 인식기: 위치 인식 결과와 잘라 낸 부분 인식 결과를 정해 둔다"""
    class Output:
        DICT = "dict"

    class TesseractError(Exception):
        pass

    def __init__(self, words, crop_text):
        self.words, self.crop_text, self.calls = words, crop_text, []

    def image_to_data(self, img, **kw):
        self.calls.append("data")
        d = {k: [] for k in ("text", "block_num", "par_num", "line_num", "left", "top", "width", "height")}
        for n, (line, ws) in enumerate(self.words):
            for k, w in enumerate(ws):
                for key, v in (("text", w), ("block_num", 1), ("par_num", 1), ("line_num", n),
                               ("left", 10 + 60 * k), ("top", 10 + 30 * n), ("width", 50), ("height", 20)):
                    d[key].append(v)
        return d

    def image_to_string(self, img, **kw):
        self.calls.append(("crop", img.size, kw.get("config")))
        return self.crop_text


class Reread(unittest.TestCase):
    """표지 뒤 값이 뭉개진 줄만 잘라 키워 다시 읽기 (D-155)"""

    def setUp(self):
        from PIL import Image
        self.img = Image.new("L", (600, 400), 255)

    def test_garbled_email_reread(self):
        line = "문의: 홍길동 주무관(02-6381-7072), 이메일 $940201(49@6×2000126.0017"
        t = FakeTess([(0, ["문의:", "홍길동", "주무관(02-6381-7072),", "이메일", "$940201(49@6×2000126.0017"])],
                     "sypark49@example.com")
        out = binary._reread(self.img, [ocr_fix("머리말"), ocr_fix(line)], t, 5)
        self.assertEqual(str(out[0]), "머리말")
        self.assertTrue(str(out[1]).endswith("이메일 sypark49@example.com"), out[1])
        self.assertTrue(str(out[1]).startswith("문의: 홍길동 주무관(02-6381-7072)"))
        self.assertTrue(any(f[2] == binary.REREAD_NOTE for f in out[1].fixes))
        crop = [c for c in t.calls if c != "data"]
        self.assertEqual(crop[0][2], "--psm 7")
        self.assertEqual(crop[0][1], ((50 + 16) * 2, (20 + 16) * 2), "표지 뒤 단어만 잘라 2배로 키움")

    def test_reread_result_not_value_keeps_line(self):
        line = "이메일 $940201(49@6×2000126.0017"
        t = FakeTess([(0, ["이메일", "$940201(49@6×2000126.0017"])], "s9402 0l 49 6x")
        out = binary._reread(self.img, [ocr_fix(line)], t, 5)
        self.assertEqual(str(out[0]), line)

    def test_plain_sentence_not_reread(self):
        t = FakeTess([], "x")
        lines = [ocr_fix(x) for x in ("이메일 주소를 적어 주세요", "이메일 hong@example.com", "전화 031-721-8914",
                                      "휴대폰 번호는 담당자에게 문의")]
        self.assertEqual([str(x) for x in binary._reread(self.img, lines, t, 5)], [str(x) for x in lines])
        self.assertEqual(t.calls, [], "다시 읽을 줄이 없으면 인식기를 더 부르지 않음")

    def test_table_row_at_word(self):
        """표: '이메일' 표지는 제목 줄에만 있고 값 줄에는 '@' 든 뭉개진 낱말만 있음"""
        head = "성명 생년월일 휴대전화 주소 이메일"
        row = "최지훈 1999.02.25 010-5349-8968 대구광역시 수성구 610-2345-6789 22_01120081@6×200016.00ㅁ7"
        t = FakeTess([(0, head.split()), (1, row.split()[:-1] + ["22_01120081@6×200016.00", "ㅁ7"])],
                     "22 dyhan81@example.com")
        out = binary._reread(self.img, [ocr_fix(head), ocr_fix(row)], t, 5)
        self.assertEqual(str(out[0]), head)
        self.assertIn(" 22 dyhan81@example.com", str(out[1]))
        self.assertTrue(str(out[1]).startswith("최지훈 1999.02.25 010-5349-8968"))
        self.assertTrue(str(out[1]).endswith("example.com ㅁ7"), "뒤에 붙은 조각과 떼어 놓음")
        notes = {f[2]: f for f in out[1].fixes}
        self.assertIn(binary.REREAD_NOTE, notes)
        st, en, _ = notes[binary.REREAD_NOTE]
        self.assertEqual(str(out[1])[st:en].strip(), "22 dyhan81@example.com")
        lead = [f for f in out[1].fixes if "첫 자리" in f[2]]
        self.assertEqual(str(out[1])[lead[0][0] + 2:lead[0][0] + 15], "010-2345-6789", "앞쪽 보정 자리는 그대로")

    def test_at_word_not_email_unchanged(self):
        line = "공지 @hong_gildong 님 확인"
        t = FakeTess([(0, line.split())], "@hong_gildong")
        self.assertEqual(str(binary._reread(self.img, [ocr_fix(line)], t, 5)[0]), line)
        self.assertEqual(binary.bad_at_words("메일 hong@example.com, a@b"), [])

    def test_limit(self):
        words = [(n, ["이메일", f"$94{n}(49@6×20.0017"]) for n in range(10)]
        t = FakeTess(words, "nope")
        binary._reread(self.img, [ocr_fix(f"이메일 $94{n}(49@6×20.0017") for n in range(10)], t, 5)
        self.assertEqual(len([c for c in t.calls if c != "data"]), binary.REREAD_MAX)

    def test_scan_marks_grade_and_note(self):
        from PIL import Image

        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.png")
        Image.new("RGB", (40, 20), "white").save(p)
        t = FakeTess([(0, ["담당", "이메일", "$940201(49@6×2000126.0017"])], "sypark49@example.com")
        fake = binary._reread(self.img, [ocr_fix("담당 이메일 $940201(49@6×2000126.0017")], t, 5)
        with mock.patch.object(binary, "ocr_lines", lambda img, settings: fake):
            res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        fs = [f for f in res["findings"] if f["type_id"] == "email"]
        self.assertEqual(len(fs), 1)
        self.assertIn(binary.REREAD_NOTE, fs[0]["evidence"])
        self.assertNotEqual(fs[0]["grade"], "sure")


if __name__ == "__main__":
    unittest.main()
