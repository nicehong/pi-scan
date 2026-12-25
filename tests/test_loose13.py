"""날짜와 금액, 일련번호를 주민등록번호로 보던 것 (D-241, BACKLOG B-43·B-57).
표지도 붙임표도 없이 적힌 13자리는 같은 꼴끼리 모아 보고 등급을 정한다. 값은 모두 이 파일에서 만드는 합성 값."""
from __future__ import annotations

import collections
import json
import os
import random
import re
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pii import loose13, partscan, settings  # noqa: E402
from pii.detectors import Detector, rrn_checksum  # noqa: E402
from pii.scanner import scan_file  # noqa: E402

NAMES = ("김서연", "이도윤", "박지호", "최수아", "정예준", "강하은", "조민준", "윤서준", "장지유", "임하준")
ID_KEY = "5a" * 32                                             # 시험용 비밀키 — 값 지문이 있어야 되풀이된 값을 하나로 셈


def money(n, y0, y1, seed=7):
    """날짜 여섯 자리와 금액 일곱 자리 n 쌍"""
    r = random.Random(seed)
    return [(f"{r.randint(y0, y1):02d}{r.randint(1, 12):02d}{r.randint(1, 28):02d}", str(r.randint(1000000, 9999999))) for _ in range(n)]


def person(n, y0=60, y1=99, sex="12", seed=3):
    """검증번호가 맞는 주민등록번호 꼴 n 개 (앞 여섯 자리, 뒤 일곱 자리)"""
    r, out = random.Random(seed), []
    while len(out) < n:
        a = f"{r.randint(y0, y1):02d}{r.randint(1, 12):02d}{r.randint(1, 28):02d}"
        b = r.choice(sex) + f"{r.randrange(10 ** 5):05d}"
        c = next((c for c in "0123456789" if rrn_checksum(a + b + c)), None)
        if c:
            out.append((a, b + c))
    return out


def opts(exc=None, **k):
    return dict(settings.defaults(), ocr_enabled=False, _exceptions={"key": ID_KEY, **(exc or {})}, **k)


def scan(text, name="a.txt", **k):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return scan_file(p, opts(**k))


def grades(res):
    """주민·외국인번호 검출의 등급별 줄 수 — 건수(grade_counts)와도 맞아야 함"""
    c = collections.Counter(f["grade"] for f in res["findings"] if f["type_id"] in ("rrn", "frn"))
    return dict(c)


class DateAndMoneyTest(unittest.TestCase):
    """날짜와 금액의 목록은 '확실'·'가능성 높음'으로 나오지 않는다"""

    FORMS = {
        "빈칸": ("{a} {b} 입금\n", "a.txt"), "빈칸 둘": ("{a}  {b} 입금\n", "a.txt"), "붙여 씀": ("{a}{b} 입금\n", "a.txt"),
        "이름 앞": ("{n} {a} {b}\n", "a.txt"), "전표번호": ("전표번호 {a}{b}\n", "a.txt"),
        "표 세 칸": ("{n},{a},{b}\n", "a.csv"), "표 한 칸 빈칸": ("{n},{a} {b}\n", "a.csv"), "표 한 칸 붙임": ("{n},{a}{b}\n", "a.csv"),
        "탭": ("{n}\t{a}\t{b}\n", "a.txt")}

    def test_never_above_suspect(self):
        for years in ((24, 26), (70, 99), (5, 19)):
            rows = money(400, *years)
            for form, (line, name) in self.FORMS.items():
                with self.subTest(years=years, form=form):
                    r = scan("".join(line.format(a=a, b=b, n=NAMES[i % 10]) for i, (a, b) in enumerate(rows)), name)
                    g = grades(r)
                    self.assertEqual((g.get("sure", 0), g.get("likely", 0)), (0, 0))
                    self.assertEqual(r["grade_counts"]["sure"], 0)
                    self.assertEqual(sum(r["grade_counts"].values()), sum(r["counts"].values()))

    def test_product_barcodes(self):
        """한국 상품 바코드(880…) 목록: 검증번호가 틀린 것은 전처럼 빠지고, 우연히 맞은 나머지가 '확실'로 남지 않는다"""
        r, codes = random.Random(11), []
        while len(codes) < 2000:
            b = "8801" + f"{r.randrange(10 ** 8):08d}"
            codes.append(b + str((10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(b))) % 10))
        for line, name in (("과자 {} 상자\n", "a.txt"), ("과자,{},상자\n", "a.csv")):
            x = scan("".join(line.format(c) for c in codes), name)
            self.assertGreater(x["dropped"]["한국 상품 바코드(EAN-13) 모양 + 검증번호 불일치"], 100)
            self.assertEqual(set(grades(x)), {"suspect"})
        self.assertEqual(grades(scan("주민등록번호 {}{}\n".format(*person(1)[0]) + "".join(f"과자 {c} 상자\n" for c in codes)))["sure"], 1)

    def test_evidence_says_how_many_matched(self):
        r = scan("".join(f"{a} {b} 입금\n" for a, b in money(400, 70, 99)))
        x = next(f for f in r["findings"] if "검증번호 일치" in f["evidence"])
        why = x["evidence"][-1]
        self.assertRegex(why, r"^표지 없이 적힌 같은 꼴 번호 \d+개 가운데 \d+개만 검증번호가 맞음")
        n, k = (int(t) for t in re.findall(r"(\d+)개", why))
        self.assertLess(k, 0.2 * n)
        self.assertFalse(any("_l" in f for f in r["findings"]))

    def test_not_called_a_personal_information_file(self):
        """명단이 아니라고 드러난 묶음은 '개인정보파일 가능성'의 행 수에서도 빠짐 — 진짜 명단은 그대로"""
        bad = scan("".join(f"{NAMES[i % 10]},{a},{b}\n" for i, (a, b) in enumerate(money(400, 70, 99))), "a.csv")
        self.assertNotIn("등록번호", bad.get("pii_file_reason") or "")
        good = scan("".join(f"{NAMES[i % 10]},{a},{b}\n" for i, (a, b) in enumerate(person(30))), "a.csv")
        self.assertIn("주민등록번호 30행", good["pii_file_reason"])


class RealListTest(unittest.TestCase):
    """진짜 주민등록번호는 전과 같은 등급으로 남는다"""

    def test_list_without_label_stays_sure(self):
        for n in (3, 5, 40):
            for line, name in (("{n} {a} {b}\n", "a.txt"), ("{a}{b}\n", "a.txt"), ("{n},{a},{b}\n", "a.csv"), ("{n},{a} {b}\n", "a.csv")):
                with self.subTest(n=n, line=line):
                    t = "".join(line.format(a=a, b=b, n=NAMES[i % 10]) for i, (a, b) in enumerate(person(n)))
                    self.assertEqual(grades(scan(t, name)), {"sure": n})

    def test_label_hyphen_or_contiguous_unchanged(self):
        a, b = person(1)[0]
        for t in (f"주민등록번호 {a} {b}\n", f"주민번호: {a}{b}\n", f"{a}-{b}\n", f"{a}{b}\n", f"성명 주민등록번호\n\n김서연 {a} {b}\n",
                  f"등록번호 {a} {b}\n", f'{{"jumin": "{a} {b}"}}\n'):
            self.assertEqual(grades(scan(t)), {"sure": 1}, t.replace(b, "#"))

    def test_labelled_values_not_lowered_among_many_others(self):
        """표지가 붙은 값은 같은 파일에 날짜·금액 목록이 있어도 그대로"""
        a, b = person(1)[0]
        t = f"주민등록번호 {a} {b}\n" + "".join(f"{x} {y} 입금\n" for x, y in money(300, 70, 99))
        r = scan(t)
        self.assertEqual([f["grade"] for f in r["findings"] if f["location"] == r["findings"][0]["location"]], ["sure"])
        self.assertEqual(r["grade_counts"]["sure"], 1)

    def test_pages_that_talk_about_ids_are_counted_apart(self):
        """'주민등록번호' 같은 말이 있는 쪽의 번호는 다른 쪽의 일련번호와 섞어 세지 않는다"""
        from pii.extractors.base import Segment
        ids, other = person(6), money(400, 70, 99)
        lines = [(1, f"{a}{b} 처리") for a, b in other] + [(2, "성명 주민등록번호 비고")] + [(2, f"{a}{b}") for a, b in ids]
        segs = [Segment(f"{z}쪽", t, i, zidx=z) for i, (z, t) in enumerate(lines)]
        with mock.patch("pii.scanner.iter_segments", lambda *a, **k: iter(segs)):
            r = scan("x", "a.pdf")
        by = collections.Counter((f["location"].split(" ")[0], f["grade"]) for f in r["findings"])
        self.assertEqual(sum(n for (w, g), n in by.items() if g == "sure"), 6)
        self.assertGreater(sum(n for (w, g), n in by.items() if g == "suspect"), 10)

    def test_columns_are_judged_separately(self):
        """머리글 없는 표: 일련번호 열이 많아도 주민등록번호 열은 그대로"""
        ids, other = person(60), money(900, 70, 99)
        rows = [(NAMES[i % 10], x + y, "".join(ids[i]) if i < 60 else "") for i, (x, y) in enumerate(other)]
        r = scan("".join(",".join(x) + "\n" for x in rows), "a.csv")
        by = collections.Counter((f["location"].split(", ")[-1], f["grade"]) for f in r["findings"] if f["type_id"] in ("rrn", "frn"))
        self.assertEqual(by["3열", "sure"], 60)
        self.assertEqual({g for (c, g) in by if c == "2열"}, {"suspect"})


class SingleValueTest(unittest.TestCase):
    def test_spaced_without_label_is_suspect(self):
        a, b = person(1)[0]
        for t in (f"{a} {b}\n", f"김서연 {a} {b} 서울\n", f"{a}  {b}\n"):
            r = scan(t)
            self.assertEqual(grades(r), {"suspect": 1})
            self.assertIn(loose13.ALONE, r["findings"][0]["evidence"])
            self.assertEqual(r["status"], "need_check")

    def test_same_number_repeated_is_not_a_list(self):
        a, b = person(1)[0]
        self.assertEqual(grades(scan(f"문서 {a} {b} 쪽\n" * 12)), {"suspect": 12})

    def test_matching_is_no_evidence_after_october_2020(self):
        """2020.10 이후 출생 번호는 검증번호가 없는 새 체계 — 우연히 맞아도 표지·붙임표가 없으면 '의심' (D-157 대로 지우지는 않음)"""
        a, b = person(1, 21, 25, "34")[0]
        for t in (f"{a}{b}\n", f"{a} {b}\n"):
            self.assertEqual(grades(scan(t)), {"suspect": 1})
        for t in (f"{a}-{b}\n", f"주민등록번호 {a}{b}\n"):
            self.assertEqual(grades(scan(t)), {"sure": 1})
        kids = "".join(f"{x} {y}\n" for x, y in person(20, 21, 25, "34"))         # 새 체계만 있는 명단: 지우지도 올리지도 않음
        self.assertEqual(grades(scan(kids)), {"suspect": 20})


class SameResultTest(unittest.TestCase):
    """상한·최소 등급·압축·나눠 검사·이어서 검사에서도 건수와 등급이 맞는다"""

    @staticmethod
    def core(r):
        return {k: r.get(k) for k in ("status", "counts", "grade_counts", "a_count", "max_risk", "is_pii_file", "pii_file_reason", "dropped", "findings")}

    def test_counts_beyond_the_detail_cap(self):
        t = "".join(f"{a} {b}\n" for a, b in money(600, 70, 99)) + "주민등록번호 {} {}\n".format(*person(1)[0])
        full, cut = scan(t), scan(t, max_findings_per_file=20)
        self.assertEqual(cut["grade_counts"], full["grade_counts"])
        self.assertEqual(cut["counts"], full["counts"])
        self.assertEqual(full["grade_counts"]["sure"], 1)
        self.assertEqual(len(cut["findings"]), 20)

    def test_minimum_grade_setting(self):
        a, b = person(1)[0]
        r = scan(f"김서연 {a} {b}\n연락처 010-5234-5612\n", min_grade="likely")
        self.assertEqual(grades(r), {})
        self.assertNotIn("rrn", r["counts"])
        self.assertEqual(r["a_count"], 0)
        self.assertEqual((r["total"], r["counts"]), (1, {"mobile": 1}))
        ok = scan("".join(f"{x} {y}\n" for x, y in person(8)), min_grade="likely")
        self.assertEqual(ok["counts"], {"rrn": 8})

    def test_answers_stay_with_the_row(self):
        """사람이 답한 줄: 등급은 같은 기준으로 정하지만, '개인정보 맞음'으로 답한 줄은 최소 등급 때문에 사라지지 않는다"""
        from pii.actions import value_hash
        a, b = person(1)[0]
        h = value_hash(bytes.fromhex(ID_KEY), "rrn", f"{a} {b}")
        for grade in ("suspect", "likely"):
            yes = scan(f"김서연 {a} {b}\n", min_grade=grade, exc={"ok_values": {h: ""}})
            self.assertEqual((yes["counts"], yes["ok_count"], grades(yes)), ({"rrn": 1}, 1, {"suspect": 1}))
            self.assertEqual(yes["status"], "detected")
            no = scan(f"김서연 {a} {b}\n", min_grade=grade, exc={"values": {h: ""}})
            self.assertEqual((no["counts"], no["fp_count"], grades(no)), ({}, 1, {"suspect": 1}))
            self.assertEqual(sum(no["grade_counts"].values()), 0)

    def test_file_that_breaks_in_the_middle(self):
        """읽다가 오류가 난 파일의 앞부분 결과에도 임시 표시가 남지 않고 같은 기준이 쓰인다"""
        from pii.extractors.base import Segment

        def broken(*a, **k):
            for i, (x, y) in enumerate(money(900, 70, 99)):
                yield Segment(f"{i + 1}줄", f"{x} {y} 입금", i)
            raise ValueError("시험")
        with mock.patch("pii.scanner.iter_segments", broken):
            r = scan("x")
        self.assertEqual((r["status"], r["error_type"]), ("cannot", "ValueError"))
        self.assertGreater(len(r["findings"]), 20)
        self.assertFalse(any("_l" in f for f in r["findings"]))
        self.assertEqual(set(grades(r)) - {"suspect"}, set())

    def test_minimum_grade_in_an_archive(self):
        a, b = person(1)[0]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.zip")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("1.txt", f"{a} {b}\n")
                z.writestr("2.txt", "휴대전화 010-5234-5612\n")
            r = scan_file(p, opts(min_grade="likely"))
            only = scan_file(p, opts())
        self.assertNotIn("rrn", r["counts"])
        self.assertEqual(only["counts"]["rrn"], 1)
        self.assertEqual(r["max_risk"], next(f["risk"] for f in only["findings"] if f["type_id"] == "mobile"))

    def test_files_in_an_archive_are_judged_separately(self):
        good = "".join(f"{a} {b}\n" for a, b in person(20))
        bad = "".join(f"{a} {b}\n" for a, b in money(300, 70, 99))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.zip")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("1.txt", bad)
                z.writestr("2.txt", good)
                z.writestr("3.txt", bad)
            r = scan_file(p, opts())
            small = scan_file(p, opts(max_findings_per_file=5))
        by = collections.Counter((f["location"][:5], f["grade"]) for f in r["findings"])
        self.assertEqual({k: n for k, n in by.items() if k[1] != "suspect"}, {("2.txt", "sure"): 20})
        self.assertEqual(r["grade_counts"]["sure"], 20)
        self.assertEqual(small["grade_counts"], r["grade_counts"])
        self.assertFalse(any("_l" in f for f in r["findings"]))

    def test_split_scan_gives_the_same_result(self):
        rows = money(500, 70, 99) + person(5)
        random.Random(1).shuffle(rows)
        head = "".join(f"{NAMES[i % 10]},{a},{b}\n" for i, (a, b) in enumerate(rows))
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("a.csv", head), ("a.txt", "".join(f"{a} {b}\n" for a, b in rows)), ("b.csv", head.replace(",", " "))):
                p = os.path.join(d, name)
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                whole = scan_file(p, opts())
                parts = [scan_file(p, opts(_seg_blocks=(i, 4, 7))) for i in range(4)]
                merged = partscan.merge(parts, opts(), 0.0, "blocks")
                self.assertEqual(self.core(merged), self.core(whole), name)

    def test_resumed_scan_gives_the_same_result(self):
        from reportlab.pdfgen import canvas
        rows = money(100, 70, 99) + money(100, 24, 26, 8) + person(4)

        class Stop:                                              # 넉 줄마다 한 쪽인 PDF 를 중간에서 멈춤
            def __init__(self, n):
                self.n, self.cancel_event = n, threading.Event()

            def _wait_if_paused(self):
                self.n -= 1
                if self.n < 0:
                    self.cancel_event.set()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.pdf")
            c = canvas.Canvas(p)
            for i in range(0, len(rows), 12):
                for j, (a, b) in enumerate(rows[i:i + 12]):
                    c.drawString(60, 780 - j * 24, f"{a} {b} KRW")
                c.showPage()
            c.save()
            whole = scan_file(p, opts())
            keep: dict = {}
            first = scan_file(p, opts(_resumable=True, _resume_local=keep), Stop(90))
            self.assertTrue(first.get("cancelled"))
            self.assertIn(p, keep)
            again = scan_file(p, opts(_resumable=True, _resume_local={}, _resume=json.loads(json.dumps(keep[p]))))      # 보관 파일을 거친 것과 같게
            self.assertTrue(again.get("resumed"))
        self.assertGreater(whole["grade_counts"]["suspect"], 40)
        self.assertEqual(self.core(again), self.core(whole))

    def test_sample_is_the_same_in_any_order(self):
        """묶음의 표본은 순서·나눔과 관계없이 같음"""
        r = random.Random(5)
        vals = [(f"{r.getrandbits(160):040x}", int(r.random() < 0.1)) for _ in range(7000)]

        def group(vs):
            x = loose13.Loose13()
            v = x._group("b|")["v"]
            for k, ok in vs:
                v[k] = ok
                if len(v) > 2 * loose13.SAMPLE:
                    v = x.groups["b|"]["v"] = loose13._least(v)
            return x
        one = group(vals).dump()
        two = loose13.Loose13()
        for i in (2, 0, 1):
            two.merge(group(vals[i::3][::-1]).dump())
        self.assertEqual(two.dump(), one)
        self.assertEqual(len(one["b|"]["v"]), loose13.SAMPLE)

    def test_no_original_value_is_kept(self):
        """이어서 검사용으로 남기는 것에도 원래 값이 없음 (지문과 개수뿐)"""
        x = loose13.Loose13()
        det = Detector(value_key=bytes.fromhex(ID_KEY))
        a, b = person(1)[0]
        f = det.scan(f"{a} {b}")

        class Seg:
            text, cells, zidx = f"{a} {b}", None, -1
        x.see(det, Seg, False, 1, f)
        s = json.dumps(x.dump())
        self.assertEqual(len(x.groups["s|"]["v"]), 1)
        for bad in (a, b, a + b):
            self.assertNotIn(bad, s)


if __name__ == "__main__":
    unittest.main()
