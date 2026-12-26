"""사람의 답을 적용하는 규칙과, 파일을 다시 읽지 않고 답만 다시 적용하기 (D-257). 합성 값만."""
from __future__ import annotations

import glob
import json
import os
import random
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii import actions as A, answers, locs, scanner as SC, settings as ST          # noqa: E402
from pii.compact import compact_file                                                 # noqa: E402

KEY = "11" * 32
PLACE = ("locations", "ok_locations", "no_locations")
WIDE = ("file_types", "ok_file_types", "file_cols", "ok_file_cols", "ok_files")


def look(res):
    """시간처럼 검사할 때마다 다른 것을 뺀 결과"""
    r = {k: v for k, v in res.items() if k not in ("elapsed", "took") and (k != "type_rows" or v)}
    r["findings"], r["hid"] = [dict(x) for x in r["findings"]], [(n, dict(x)) for n, x in r.get("hid") or ()]
    return json.dumps(r, ensure_ascii=False, sort_keys=True, default=str)


class SameAsScanTest(unittest.TestCase):
    """답만 다시 적용한 결과 = 그 답으로 다시 검사한 결과"""

    def test_random_answers_on_samples(self):
        opts, rnd = ST.normalize({}), random.Random(7)
        files = [p for p in sorted(glob.glob(os.path.join(ROOT, "tests", "samples", "**", "*"), recursive=True))
                 if os.path.isfile(p) and os.path.getsize(p) < 300_000]
        mac = {p: A.file_mac(bytes.fromhex(KEY), A.file_sha256(p)) for p in files}
        plain = {p: SC.scan_file(p, dict(opts, _exceptions={"key": KEY})) for p in files}
        for r in plain.values():
            compact_file(r)
        now, changed = dict(plain), 0
        for turn in range(3):
            exc = {k: [] for k in PLACE + WIDE + ("files",)}
            exc.update(key=KEY, values={}, ok_values={})
            for p, r in plain.items():
                if not r["findings"]:
                    continue
                for kind in PLACE + WIDE:
                    for _ in range(rnd.choice((0, 1, 3)) if kind in PLACE else rnd.choice((0, 0, 0, 1))):
                        x = rnd.choice(r["findings"])
                        rule = {"sha": mac[p], "size": r["size"], "type_id": x["type_id"], "location": x["location"],
                                "col": locs.col_key(x["location"]), "reason": rnd.choice(("", "사유"))}
                        if kind == "no_locations" or (kind in PLACE and rnd.random() < .7):
                            rule["vh"] = x["vh"]
                        exc[kind].append(rule)
                for kind in ("values", "ok_values"):
                    if rnd.random() < .2:
                        exc[kind][rnd.choice(r["findings"])["vh"]] = ""
            for p in files:
                with self.subTest(os.path.basename(p), turn=turn):
                    got, exact = answers.reapply(now[p], exc, lambda: mac[p])
                    want = SC.scan_file(p, dict(opts, _exceptions=exc))
                    self.assertTrue(exact)                 # 상세 상한보다 적은 파일 — 줄이 모두 적혀 있음
                    changed += look(got) != look(now[p])
                    self.assertEqual(look(got), look(want))
                    now[p] = got
        self.assertGreater(changed, 20)

    def test_cut_rows_are_reported(self):
        """상세 상한 뒤의 줄에는 넓은 범위의 답이 걸리는지 알 수 없다 — '정확하지 않음'으로 알린다."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "a.csv")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("성명,연락처\n" + "".join(f"박서연,010-2345-{1000 + i}\n" for i in range(40)))
        opts = dict(ST.normalize({}), max_findings_per_file=30)
        r = SC.scan_file(p, dict(opts, _exceptions={"key": KEY}))
        self.assertEqual(answers.unlisted(r), {"name", "mobile"})
        mac = A.file_mac(bytes.fromhex(KEY), A.file_sha256(p))
        x = r["findings"][0]
        rule = {"sha": mac, "size": r["size"], "type_id": x["type_id"], "reason": ""}
        exc = {"key": KEY, "locations": [dict(rule, location=x["location"], vh=x["vh"])]}
        self.assertTrue(answers.reapply(r, exc, lambda: mac)[1])
        self.assertFalse(answers.reapply(r, {"key": KEY, "file_types": [rule]}, lambda: mac)[1])


class AnswerPlaceTest(unittest.TestCase):
    """한 칸·한 문단에 번호가 둘 있으면 위치가 같다 — 답은 그 자리의 그 값에만 (D-257)"""

    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.appdata
        self.tmp = tempfile.mkdtemp()
        self.p = os.path.join(self.tmp, "a.csv")
        with open(self.p, "w", encoding="utf-8") as fh:
            fh.write("연락처,비고\n010-2345-6789 010-4567-8901,가\n010-5274-3618,나\n010-2345-6789,다\n")
        self.opts = ST.normalize({})

    def tearDown(self):
        shutil.rmtree(self.tmp, True)
        shutil.rmtree(self.appdata, True)

    def scan(self):
        r = SC.scan_file(self.p, dict(self.opts, _exceptions=A.exceptions_for_scan()))
        return r["findings"]

    def said(self):
        return "".join("x" if x["fp"] else "o" if x.get("ok") else "-" for x in self.scan())

    def item(self, x):
        return x["type_id"], x["location"], x["masked"], x["vh"]

    def test_two_values_at_one_place(self):
        x = self.scan()
        self.assertEqual(len(x), 4)
        self.assertEqual(x[0]["location"], x[1]["location"])
        A.answer_locations(self.p, [self.item(x[0])], "fp")
        self.assertEqual(self.said(), "x---")
        A.answer_locations(self.p, [self.item(x[1])], "ok")
        self.assertEqual(self.said(), "xo--")
        A.answer_locations(self.p, [self.item(x[0])], "ok")                     # 마지막 답이 남음
        self.assertEqual(self.said(), "oo--")
        self.assertEqual(len(A.load()["locations"]), 0)

    def test_answer_of_older_versions_covers_the_place(self):
        x = self.scan()[0]
        A.mark_locations(self.p, [(x["type_id"], x["location"], x["masked"])])           # 0.5.49까지는 값 지문 없이 적음
        self.assertEqual(self.said(), "xx--")
        A.answer_locations(self.p, [self.item(x)], "ok")
        self.assertEqual(self.said(), "ox--")

    def test_one_place_left_out_of_a_wider_answer(self):
        x = self.scan()
        A.mark_file_col(self.p, "mobile", locs.col_key(x[0]["location"]))
        self.assertEqual(self.said(), "xxxx")
        A.answer_locations(self.p, [self.item(x[2])], "")                          # 그 하나만 '답하지 않음'으로
        self.assertEqual(self.said(), "xx-x")
        A.answer_locations(self.p, [self.item(x[2])], "ok")
        self.assertEqual(self.said(), "xxox")
        A.mark_file_col(self.p, "mobile", locs.col_key(x[0]["location"]))                 # 넓은 답을 다시 하면 그 안의 답은 지워짐
        self.assertEqual(self.said(), "xxxx")

    def test_answer_for_a_value_everywhere(self):
        x = self.scan()
        A.answer_locations(self.p, [self.item(x[0])], "ok")
        A.mark_value(x[0]["vh"], "mobile", x[0]["masked"], self.p)
        self.assertEqual(self.said(), "x--x")
        A.answer_locations(self.p, [self.item(x[3])], "ok")                          # 뒤에 한 좁은 답이 앞섬
        self.assertEqual(self.said(), "x--o")


class NextScanTest(unittest.TestCase):
    """답한 뒤의 다음 검사: 바뀌지 않은 파일은 다시 읽지 않고 답만 다시 적용한다 (D-257)"""

    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.appdata
        self.tmp = tempfile.mkdtemp()
        self.opts = dict(ST.defaults(), workers=1)

    def tearDown(self):
        shutil.rmtree(self.tmp, True)
        shutil.rmtree(self.appdata, True)

    def w(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def scan(self, before=None, **kw):
        sc = SC.Scanner()
        sc.start([self.tmp], dict(self.opts, **kw.pop("opts", {})), previous=before and before.snapshot(), **kw)
        sc.wait(60)
        self.assertEqual(sc.state, "done")
        return sc

    def of(self, sc, name):
        return next(f for f in sc.files if f["name"] == name)

    def test_answers_after_the_scan(self):
        p = self.w("a.csv", "성명,연락처\n박서연,010-2345-6789\n최지훈,010-4567-8901\n")
        self.w("b.csv", "성명,연락처\n이하늘,010-2345-6789\n")
        first = self.scan()
        x = next(x for x in self.of(first, "a.csv")["findings"] if x["type_id"] == "mobile")
        A.mark_value(x["vh"], "mobile", x["masked"], p, "대표번호")
        A.confirm_file_type(p, "name")
        for how in ("다음 검사", "이 결과에"):
            with self.subTest(how):
                sc = self.scan(first) if how == "다음 검사" else first
                if sc is first:
                    self.assertEqual(sc.apply_answers(), [])
                else:
                    self.assertEqual([bool(f.get("reused")) for f in sc.files], [True, True])
                a, b = self.of(sc, "a.csv"), self.of(sc, "b.csv")
                self.assertEqual((a["fp_count"], a["ok_count"], a["total"]), (1, 2, 3))
                self.assertEqual((b["fp_count"], b["ok_count"], b["total"]), (1, 0, 1))
                fresh = {f["name"]: look({k: v for k, v in f.items() if k not in ("reused",)}) for f in self.scan().files}
                self.assertEqual({f["name"]: look({k: v for k, v in f.items() if k not in ("reused",)}) for f in sc.files}, fresh)

    def test_cut_file_and_excluded_file_are_read_again(self):
        p = self.w("a.csv", "성명,연락처\n" + "".join(f"박서연,010-2345-{1000 + i}\n" for i in range(40)))
        q = self.w("b.csv", "성명,연락처\n이하늘,010-2345-6789\n")
        opts = {"max_findings_per_file": 30}
        first = self.scan(opts=opts)
        A.mark_file_type(p, "mobile")
        A.mark_file(q, "keep", "보관 근거")
        self.assertEqual([first.files[i]["name"] for i in first.apply_answers()], ["a.csv", "b.csv"])      # 줄이 잘린 파일과 파일째 뺀 파일은 다시 검사해야 맞음
        sc = self.scan(first, opts=opts)
        self.assertEqual([bool(f.get("reused")) for f in sc.files], [False, False])
        self.assertEqual((self.of(sc, "a.csv")["fp_count"], self.of(sc, "b.csv")["status"]), (40, "excepted"))

    def test_changed_file_keeps_its_result(self):
        """검사한 뒤 바뀐 파일에는 답을 다시 적용하지 않는다 — 앞의 답이 화면에서 사라지지 않게."""
        p = self.w("a.csv", "연락처\n010-2345-6789\n010-4567-8901\n")
        sc = self.scan()
        x = sc.files[0]["findings"]
        A.answer_locations(p, [(x[0]["type_id"], x[0]["location"], x[0]["masked"], x[0]["vh"])], "ok")
        sc.apply_answers([0])
        self.assertEqual(sc.files[0]["ok_count"], 1)
        self.w("a.csv", "연락처\n010-2345-6789\n010-4567-8902\n")
        A.mark_value(x[1]["vh"], "mobile", x[1]["masked"], p)
        sc.apply_answers()
        self.assertEqual((sc.files[0]["ok_count"], sc.files[0]["fp_count"]), (1, 0))

    def test_answer_given_during_the_scan(self):
        """검사하는 동안 '모든 파일의 같은 값'에 답하면 뒤에 끝난 파일에도 걸린다 — 작업자는 검사를 시작할 때의 답만 안다."""
        for i in range(12):
            self.w(f"{i:02}.csv", f"연락처\n010-2345-6789\n010-5274-{3600 + i}\n")
        for workers in (1, 2):
            with self.subTest(workers=workers):
                sc, real = SC.Scanner(), SC.Scanner._add
                done = []

                def add(me, res):
                    real(me, res)
                    if len(me.files) == 3:
                        x = me.files[0]["findings"][0]
                        A.mark_value(x["vh"], "mobile", x["masked"], me.files[0]["path"])
                        me.apply_answers([0])
                        done.append(me.files[0]["fp_count"])
                sc._add = add.__get__(sc)
                sc.start([self.tmp], dict(self.opts, workers=workers))
                sc.wait(60)
                self.assertEqual((sc.state, done), ("done", [1]))
                self.assertEqual([f["fp_count"] for f in sc.files], [1] * 12)
                for x in A.load()["values"]:
                    A.remove_exception("values", x["hash"])

    def test_scan_is_done_even_if_answers_cannot_be_applied(self):
        """검사 끝에 답을 맞추다 오류가 나도, 다 읽은 검사를 '검사 오류'로 끝내지 않는다."""
        self.w("a.csv", "연락처\n010-2345-6789\n")
        sc, errors = SC.Scanner(), []

        def bad(indices=None, during_scan=False):
            raise ValueError("시험")
        sc.apply_answers = bad
        sc.start([self.tmp], dict(self.opts, workers=1), on_error=errors.append)
        sc.wait(60)
        self.assertEqual((sc.state, errors, len(sc.files)), ("done", [], 1))

    def test_half_read_file(self):
        """읽다 멈춘 파일: 그 뒤 바뀐 답이 이미 읽은 줄에 걸리면 처음부터, 아니면 멈춘 자리부터."""
        p = self.w("a.csv", "연락처\n010-2345-6789\n010-4567-8901\n")
        sc = self.scan()
        f = sc.files[0]
        part = {"ck": {"kind": "zip", "next": 1}, "size": f["size"], "mtime_ns": f["mtime_ns"], "exc_sig": f["exc_sig"],
                "res": {"findings": [dict(f["findings"][0])], "truncated": False}}
        sc._prev_partials = {p: part}
        self.assertIsNotNone(sc._partial_for(p))
        A.mark_value(f["findings"][1]["vh"], "mobile", "", p)
        sc.options["_exceptions"] = A.exceptions_for_scan()
        self.assertIsNotNone(sc._partial_for(p))
        A.mark_value(f["findings"][0]["vh"], "mobile", "", p)
        sc.options["_exceptions"] = A.exceptions_for_scan()
        self.assertIsNone(sc._partial_for(p))

    def test_marks_are_kept_only_when_continuing(self):
        """정해 둔 것(plan)과 끝낸 기록(end): 이어서 검사하면 남고, 새 검사에서는 지운다."""
        self.w("a.csv", "연락처\n010-2345-6789\n")
        gone = self.w("b.csv", "연락처\n010-4567-8901\n")
        sc = self.scan()
        i, j = self.of(sc, "a.csv")["index"], self.of(sc, "b.csv")["index"]
        sc.patch(i, plan="del")
        os.remove(gone)
        sc.mark_removed(j, "완전 삭제함", {"what": "wipe", "at": "2026-12-25 09:00", "had": {"mobile": 1}})
        kept = self.scan(sc, keep_marks=True)
        self.assertEqual({f["name"]: (f["status"], f.get("plan"), (f.get("end") or {}).get("what")) for f in kept.files},
                         {"a.csv": ("detected", "del", None), "b.csv": ("removed", None, "wipe")})
        self.assertEqual([f["index"] for f in kept.files], [0, 1])
        p = kept.progress()
        self.assertEqual((p["done"], p["total"]), (1, 1))
        self.assertEqual({f["name"]: f.get("plan") for f in self.scan(sc).files}, {"a.csv": None})
        kept.patch(0, plan=None)
        self.assertNotIn("plan", kept.files[0])

    def test_plan_after_checking_again(self):
        p = self.w("a.csv", "연락처\n010-2345-6789\n")
        sc = self.scan()
        sc.patch(0, plan="lock", end={"what": "fix"})
        self.assertEqual((sc.rescan([0])[0].get("plan"), sc.files[0].get("end")), ("lock", None))
        os.utime(p, (1_700_000_000, 1_700_000_000))
        self.assertIsNone(sc.rescan([0])[0].get("plan"))                    # 그사이 고친 파일은 다시 정해야 함

    def test_workers_get_only_the_answers_that_can_match(self):
        a, b = {"size": 7, "sha": "x"}, {"size": 8, "sha": "y"}
        exc = {"key": KEY, "values": {"v": ""}, "vals": "V", "locations": [a, b], "ok_files": [b]}
        want = SC.exc_sig(exc, 8)
        got = SC.answers_for(exc, 8)
        self.assertEqual(got, {"key": KEY, "values": {"v": ""}, "vals": "V", "locations": [b], "ok_files": [b]})
        self.assertEqual(SC.exc_sig(got, 8), want)
        self.assertNotEqual(SC.exc_sig(dict(exc, vals="W", _sizes=None), 8), want)
        self.assertEqual(SC.answers_for(exc, 9), {"key": KEY, "values": {"v": ""}, "vals": "V"})


class ResultFileTest(unittest.TestCase):
    def test_json_has_no_value_prints(self):
        """나눠 검사한 부분의 보관본(zparts) 안에도 값 지문이 있다 — 결과 파일로 내보내지 않는다."""
        from pii.exporter import _strip
        row = {"type_id": "mobile", "masked": "010-****-6789", "vh": "ab" * 32}
        f = {"path": "a.zip", "findings": [row], "sha": "s", "exc_sig": "e", "type_rows": {"mobile": 1},
             "zparts": [{"extra": {}, "res": {"findings": [row]}}], "plan": "del"}
        self.assertEqual(_strip(f), {"path": "a.zip", "findings": [{"type_id": "mobile", "masked": "010-****-6789"}], "plan": "del"})

    def test_number_of_documents_in_an_archive(self):
        import tarfile
        import zipfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        names = []
        for i in range(3):
            names.append(os.path.join(tmp, f"{i}.txt"))
            with open(names[-1], "w", encoding="utf-8") as fh:
                fh.write("연락처 010-2345-6789\n" if i else "")
        with zipfile.ZipFile(os.path.join(tmp, "a.zip"), "w") as z, tarfile.open(os.path.join(tmp, "a.tar"), "w") as t:
            for p in names:
                z.write(p, os.path.basename(p))
                t.add(p, os.path.basename(p))
        kinds = ["a.zip", "a.tar"]
        from pii.extractors.base import CannotScan
        from pii.extractors.sevenzip import find_7z
        try:
            exe = find_7z()
        except CannotScan:                                      # 7-Zip 이 없는 곳(Rocky 9 시험)에서는 zip·tar 만
            exe = None
        if exe:
            import subprocess
            subprocess.run([exe, "a", os.path.join(tmp, "a.7z"), *names], check=True, stdout=subprocess.DEVNULL)
            kinds.append("a.7z")
        for name in kinds:
            with self.subTest(name):
                r = SC.scan_file(os.path.join(tmp, name), ST.normalize({}))
                self.assertEqual((r["docs"], r["total"]), (2, 2))                    # 빈 파일은 세지 않음


class PlaceTextTest(unittest.TestCase):
    def test_split_short_column(self):
        for text, doc, short, col, name in (
                ("3행, 열 '성명'", "", "3행", "열 '성명'", "'성명' 열"),
                ("3행, 2열", "", "3행", "2열", "2열"),
                ("시트 '직원' 9행 A열 (열 '사번')", "", "9행", "시트 '직원' A열 (열 '사번')", "'사번' 열"),
                ("자료/명단.xlsx › 시트 '직원' 9행 B열", "자료/명단.xlsx", "9행", "자료/명단.xlsx › 시트 '직원' B열", "B열"),
                ("b.csv › 3행, 열 '가 › 나'", "b.csv", "3행", "b.csv › 열 '가 › 나'", "'가 › 나' 열"),
                ("a.txt › 9번째 줄, 3~15번째 글자", "a.txt", "9번째 줄", "", ""),
                ("약 1쪽, 3번째 문단 (표 안)", "", "약 1쪽, 3번째 문단", "", ""),
                ("화면 00:01:05 (3번째 줄)", "", "화면 00:01:05", "", "")):
            with self.subTest(text):
                got, at = locs.split(text)
                self.assertEqual((got, locs.short(at), locs.col_key(text), locs.column(text)[0]), (doc, short, col, name))
        self.assertEqual(locs.column("시트 '직원' 9행 A열 (열 '사번')")[1], "직원")

    def test_span(self):
        for places, want in ((["약 1쪽, 3번째 문단", "약 4쪽, 1번째 문단", "약 2쪽, 1번째 문단", "약 3쪽"], "약 1~4쪽"),
                             (["슬라이드 3", "슬라이드 12"], "슬라이드 3·12"), (["9번째 줄", "10번째 줄"], "9~10번째 줄"),
                             (["3번째 문단"], "3번째 문단"), (["제목", "본문 3번째 줄"], "제목 외 1곳"),
                             (["화면 00:01:05", "화면 00:02:05"], "화면 00:01:05~00:02:05")):
            self.assertEqual(locs.span(places), want)


if __name__ == "__main__":
    unittest.main()
