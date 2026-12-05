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


class RereadKeepsRest(unittest.TestCase):
    """외부 검토(2026-12-04) 반영: 뭉개진 구간만 바꾸고 줄의 나머지·다른 값은 그대로, 한 줄의 여러 값은 각각 (D-155)"""

    def setUp(self):
        from PIL import Image
        self.img = Image.new("L", (900, 400), 255)

    def test_trailing_value_kept(self):
        line = "담당 이메일 $940201(49@6×2000126.0017 휴대 010-2345-6789 (내선 12)"
        t = FakeTess([(0, line.split())], "sypark49@example.com")
        out = binary._reread(self.img, [ocr_fix(line)], t, 5)[0]
        self.assertEqual(str(out), "담당 이메일 sypark49@example.com 휴대 010-2345-6789 (내선 12)")

    def test_two_values_same_line(self):
        line = "이메일 $940201(49@6×20.0017 전화 O3l-72l-89l4 끝"
        t = FakeTess([(0, line.split())], "sypark49@example.com 031-721-8914")
        out = binary._reread(self.img, [ocr_fix(line)], t, 5)[0]
        self.assertEqual(str(out), "이메일 sypark49@example.com 전화 031-721-8914 끝")
        self.assertEqual(len([c for c in t.calls if c != "data"]), 2, "구간마다 따로 다시 읽음")
        spans = sorted(f for f in out.fixes if f[2] == binary.REREAD_NOTE)
        self.assertEqual([str(out)[a:b] for a, b, _ in spans], ["sypark49@example.com", "031-721-8914"])

    def test_fix_positions_follow_text(self):
        """앞의 보정 자리(첫 자리 6→0)와 뒤의 보정 자리가 바꾼 뒤에도 같은 글자를 가리킴"""
        line = "휴대 610-2345-6789 이메일 $940201(49@6×2000126.0017 자택 631-721-8914"
        fixed = ocr_fix(line)
        before = [str(fixed)[a + 2:b] for a, b, _ in fixed.fixes]
        t = FakeTess([(0, str(fixed).split())], "sypark49@example.com")
        out = binary._reread(self.img, [fixed], t, 5)[0]
        lead = [f for f in out.fixes if f[2] != binary.REREAD_NOTE]
        self.assertEqual([str(out)[a + 2:b] for a, b, _ in lead], before)
        self.assertIn("자택 031-721-8914", str(out))

    def test_label_attached_value(self):
        line = "이메일:$9402(49@6×20.0017 확인"
        t = FakeTess([(0, ["이메일:$9402(49@6×20.0017", "확인"])], "이메일:sypark49@example.com")
        out = binary._reread(self.img, [ocr_fix(line)], t, 5)[0]
        self.assertEqual(str(out), "이메일:sypark49@example.com 확인", "표지는 남기고 값만 바꿈")

    def test_detected_values_unchanged(self):
        """다시 읽기 전에도 잡히던 값은 그대로 잡히고 새 값만 늘어남 (검출 위치까지)"""
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.png")
        from PIL import Image
        Image.new("RGB", (40, 20), "white").save(p)
        line = "담당 이메일 $940201(49@6×2000126.0017 휴대 010-2345-6789"
        st = dict(defaults(), reuse_unchanged=False)
        with mock.patch.object(binary, "ocr_lines", lambda img, settings: [ocr_fix(line)]):
            before = scan_file(p, st)
        t = FakeTess([(0, line.split())], "sypark49@example.com")
        fake = binary._reread(self.img, [ocr_fix(line)], t, 5)
        with mock.patch.object(binary, "ocr_lines", lambda img, settings: fake):
            after = scan_file(p, st)
            from pii.scanner import Scanner
            sc = Scanner()
            sc.files, sc.options = [dict(after, path=p)], st
            k = next(i for i, f in enumerate(after["findings"]) if f["type_id"] == "email")
            shown = sc.reveal(0, k)
            k2 = next(i for i, f in enumerate(after["findings"]) if f["type_id"] == "mobile")
            shown2 = sc.reveal(0, k2)
        mob = lambda r: [(f["masked"], f["location"]) for f in r["findings"] if f["type_id"] == "mobile"]  # noqa: E731
        self.assertEqual(mob(before), mob(after), "휴대전화 검출(가린 값·위치)이 그대로")
        self.assertEqual((before.get("counts") or {}).get("email", 0), 0)
        self.assertEqual((after.get("counts") or {}).get("email"), 1)
        self.assertIn("sypark49@example.com", str(shown.get("value")), shown)
        self.assertIn("010-2345-6789", str(shown2.get("value")), shown2)

    def test_detector_value_not_reread(self):
        """탐지기가 이미 잡는 값(도메인 점 두 개처럼 다시 읽기 쪽 모양과 다른 값)은 다시 읽지 않고 등급도 그대로
        (Rocky·Tesseract 4.1 정확도 시험 '기대 sure, 실제 likely' 원인)"""
        from PIL import Image

        from pii.scanner import scan_file
        line = "이메일: scan.user@example..com"
        t = FakeTess([(0, line.split())], "scan.user@example.com")
        out = binary._reread(self.img, [ocr_fix(line)], t, 5)
        self.assertEqual(t.calls, [], "다시 읽지 않음")
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.png")
        Image.new("RGB", (40, 20), "white").save(p)
        with mock.patch.object(binary, "ocr_lines", lambda img, settings: out):
            res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        fs = [f for f in res["findings"] if f["type_id"] == "email"]
        self.assertTrue(fs and all(not any("글자 인식 보정" in str(e) for e in f["evidence"]) for f in fs), fs)

    def test_timeout_keeps_first_result(self):
        """다시 읽기 중 시간 초과면 처음 인식 결과(글자·보정 자리)를 그대로 씀"""
        import types

        from PIL import Image
        line = "휴대 610-2345-6789 이메일 $940201(49@6×2000126.0017"
        words = FakeTess([(0, line.split())], "")

        def to_string(img, lang=None, config="", timeout=None):
            if "--psm 7" in config:
                raise RuntimeError("Tesseract process timeout")
            return line + "\n"
        fake = types.SimpleNamespace(
            image_to_string=to_string, image_to_data=words.image_to_data, Output=FakeTess.Output,
            TesseractError=FakeTess.TesseractError, TesseractNotFoundError=type("NF", (Exception,), {}),
            pytesseract=types.SimpleNamespace(tesseract_cmd=""))
        with mock.patch.dict(sys.modules, {"pytesseract": fake}), \
                mock.patch.object(binary, "tesseract_cmd", lambda s: "/없음/tesseract"), \
                mock.patch.object(binary, "engine_info", lambda c: (None, None)):
            out = binary.ocr_lines(Image.new("L", (2400, 300), 255), dict(defaults()))
        self.assertEqual([str(x) for x in out], [str(ocr_fix(line))])
        self.assertEqual(out[0].fixes, ocr_fix(line).fixes)


if __name__ == "__main__":
    unittest.main()


class NumberRunFix(unittest.TestCase):
    """D-166: BMT 5판 남은 놓침 — 숫자 덩어리 안 빈칸·자모, 여권 'M'·가운데 영문 오인식 (합성 값)"""

    def test_fixed(self):
        from pii.extractors.binary import ocr_fix
        for src, want in (("e 3712-1 28887-59604 05", "3712-128887-59604"), ("7 01 0-9626-9630", "010-9626-9630"),
                          ("82 010 391 5 7250", "01039157250"), ("빈 3ㅋ712-872084-26647 05", "3712-872084-26647"),
                          ("안서현 457002881331 7370 03", "4570028813317370"), ("25 4570 8137 11594174 762", "4570813711594174"),
                          (" )ㅅ/59071338 베트", "M59071338"), ("윤 『/196ㄷ3331 미국", "M196E3331"), ("번호 M316)9866", "M316J9866")):
            r = ocr_fix(src)
            self.assertIn(want, str(r), src)
            self.assertEqual(len(r), len(src), src)              # 위치 정보 유지
            self.assertTrue(r.fixes, src)

    def test_not_changed(self):
        from pii.extractors.binary import ocr_fix
        for src in ("18 3712-847249-40011 31", "점수 1 2 3 4 5 6 7 8 9 10 11", "합계 120 3456 7890 원", "함수 f(x)/12345678 비율",
                    "시우 4570-4758-1 735-7192 0"):
            self.assertEqual(str(ocr_fix(src)), src, src)
