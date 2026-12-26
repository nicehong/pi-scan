"""결과에 줄로 적혀 있지 않은 검출에 걸리는 답 (D-264, 외부 검토 2026-12-26). 값은 모두 합성.

- 검사할 때 뺀 줄: 사건번호 목록, 명단이 아닌 표지 없는 13자리, 최소 등급보다 낮아진 것 — 값이나 자리를 골라 답하면 바로 나온다
- 찾은 것이 많아 앞쪽만 적은 파일의 나머지 줄 — 금방 읽을 수 있으면 그 자리에서 다시 읽고, 아니면 다시 읽을 파일로 알린다

어느 때나 '답만 다시 적용한 결과'는 '그 답으로 처음부터 다시 검사한 결과'와 같거나, 다르면 다시 읽을 파일로 표시되어야 한다."""
from __future__ import annotations

import os
import random
import sys
import unittest
import zlib
from itertools import islice
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pii import actions as A, answers as ANS, partscan, review as R, session_store, settings as ST, tidy as T  # noqa: E402
from pii import scanner as SC  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from test_loose13 import money, person, typo  # noqa: E402
from test_tidy import Base, look  # noqa: E402

COUNTS = ("status", "total", "counts", "grade_counts", "fp_count", "ok_count", "fp_types", "a_count", "dropped", "type_rows", "is_pii_file", "sensitive")
SEEDS = (656, 662, 682)          # 뒤의 둘은 '뺀 줄뿐인 멈춘 파일'을 고치기 전 코드에서 어긋나던 것
CASES = ("25구1234", "25구2345", "24누3456", "25두4567", "25구5678")          # 모두 법원 사건번호 꼴 — 이것뿐이면 검사할 때 뺀다
ASK = "생년월일 확인 자료\n"                                                  # 검증번호까지 틀린 13자리를 바로 빼지 않고 세어 보게 하는 말


def lines(rows, sep="", tail="") -> str:
    return "".join(f"{a}{sep}{b}{tail}\n" for a, b in rows)


def where(x) -> tuple:
    return x["type_id"], x["location"], x.get("vh")


class Unlisted(Base):
    def start(self, quick=None, **opts):
        """quick: 답한 뒤 그 자리에서 다시 읽는 한도(초). -1 이면 금방 읽을 수 없는 파일뿐인 것과 같다"""
        if quick is not None:
            p = mock.patch.object(T, "QUICK", quick)
            p.start()
            self.addCleanup(p.stop)
        return super().start(**opts)

    def no_reading(self):
        """이 안에서 파일을 다시 읽으면 시험 실패"""
        return mock.patch.object(SC, "scan_file", side_effect=AssertionError("다시 읽음"))

    def fresh(self, **opts) -> dict:
        """같은 답으로 처음부터 다시 검사한 결과"""
        sc = Scanner()
        sc.start([self.dir], dict(self.sc.options, _exceptions=None, reuse_unchanged=False, **opts))
        sc.wait(60)
        self.assertEqual(sc.state, "done")
        return {f["path"]: f for f in sc.files}

    def check_same(self, **opts):
        """다시 읽을 파일로 표시된 것 말고는 처음부터 다시 검사한 것과 적힌 줄이 모두 같다.
        앞쪽만 적은 파일은 어느 줄을 적었는지가 다를 수 있으므로 수를 견준다"""
        want = self.fresh(**opts)
        for f in self.sc.files:
            w = want[f["path"]]
            if f["index"] in self.sc.stale:
                continue
            if any(len(r["findings"]) < r["total"] + r["fp_count"] for r in (f, w)):
                self.assertEqual({k: f.get(k) or 0 for k in COUNTS}, {k: w.get(k) or 0 for k in COUNTS}, f["name"])
                yet = sum(1 for x in f["findings"] if not R.said(x))
                self.assertEqual(bool(yet), f["total"] > f["ok_count"], f["name"])       # 답하지 않은 것이 남아 있으면 적어도 하나는 보인다
            else:
                more = {*(f.get("hid_more") or ()), *(w.get("hid_more") or ())}
                if more:                                                        # 뺀 줄을 다 담지 못한 항목은 견주지 않는다 — 답한 차례에 따라 더 담겼을 수 있다
                    f, w = (dict(r, hid_more=(), rest="", hid=[h for h in r.get("hid") or () if h[1]["type_id"] not in more]) for r in (f, w))
                self.assertEqual(look(f), look(w), f["name"])

    def next_scan(self):
        """바뀌지 않은 파일은 지난 결과를 다시 쓰는 보통의 다음 검사"""
        sc, prev = Scanner(), self.sc.snapshot()
        sc.start([self.dir], dict(self.sc.options, _exceptions=None), previous=prev)
        sc.wait(60)
        return sc


class DroppedRowTest(Unlisted):
    """검사할 때 뺀 줄"""

    def put(self, case):
        """(답할 파일, 같은 값이 빠진 줄에만 있는 파일)"""
        if case == "사건번호":
            self.w("사건목록.txt", "".join(f"{n}\n" for n in CASES))
            self.w("주차메모.txt", f"주차 차량 {CASES[0]} 확인\n")
            return "주차메모.txt", "사건목록.txt"
        if case == "압축 안 사건번호":
            self.zip("모음.zip", {"가/사건목록.txt": "".join(f"{n}\n" for n in CASES), "나.txt": "회의 자료"})
            self.w("주차메모.txt", f"주차 차량 {CASES[0]} 확인\n")
            return "주차메모.txt", "모음.zip"
        rows = typo(person(12))
        self.w("명부.txt", ASK + lines(rows))
        self.w("신청서.txt", "신청인 주민등록번호 {}{}\n".format(*rows[0]))
        return "신청서.txt", "명부.txt"

    def test_answer_for_the_value_everywhere(self):
        """다른 파일에서 '모든 파일의 같은 값: 맞음'이라고 한 값은 뺀 줄에 있어도 바로 나온다. 되돌리면 다시 빠진다"""
        for case in ("사건번호", "압축 안 사건번호", "표지 없는 13자리"):
            with self.subTest(case):
                src, target = self.put(case)
                t = self.start()
                self.assertEqual(R.place(self.f(target)), "none")
                before = look(self.f(target))
                with self.no_reading():
                    self.ok(t.answer_row(self.at(src), 0, "ok", "every"))
                f = self.f(target)
                self.assertEqual((f["total"], f["ok_count"], R.place(f), t.counts()["stale"]), (1, 1, "todo", 0))
                self.assertNotIn("gone", str(t.file(f["index"])) + str(t.table({}, 0)))
                self.check_same()
                with self.no_reading():
                    later = {f["name"]: f for f in self.next_scan().files}                             # 다음 검사도 다시 읽지 않고 맞게
                self.assertEqual((later[target]["total"], later[target].get("reused")), (1, True))
                with self.no_reading():
                    self.ok(t.undo())
                self.assertEqual((look(self.f(target)), t.counts()["stale"]), (before, 0))
                self.check_same()
                for n in os.listdir(self.dir):
                    os.remove(os.path.join(self.dir, n))

    def test_change_the_answer_of_a_row_that_was_brought_back(self):
        src, target = self.put("사건번호")
        t = self.start()
        self.ok(t.answer_row(self.at(src), 0, "ok", "every"))
        i = self.at(target)
        for a, said in (("no", "x"), ("ok", "o")):
            self.ok(t.answer_row(i, 0, a, "one"))
            self.assertEqual((self.said(target), t.counts()["stale"]), (said, 0))
            self.check_same()
        self.ok(t.answer_row(i, 0, "", "one"))                                # 답을 지우면 볼 까닭이 없어져 다시 빠진다
        self.assertEqual((self.said(target), self.f(target)["dropped"]), ("", {"법원 사건번호": 5}))
        self.assertEqual(t.file(i)["end"]["what"], "나온 것이 없는 파일")                                  # 보고 있던 파일에 남은 것이 없음
        self.check_same()
        self.ok(t.undo())
        self.assertEqual(self.said(target), "o")
        self.check_same()

    def test_wide_answer_is_for_the_rows_that_are_shown(self):
        """'이 파일의 이 항목 모두'는 보이는 줄에 한 답 — 검사할 때 뺀 줄까지 되살리지 않는다"""
        rows = person(3) + typo(person(9, seed=4))
        self.w("명부.txt", ASK + lines(rows))
        self.w("표.csv", "생년월일 확인,\n" + "".join(f"가,{a}{b}\n" for a, b in rows))
        for a in ("ok", "no", ""):
            for scope in ("kind", "col"):
                for name in ("명부.txt", "표.csv"):
                    with self.subTest(a=a, scope=scope, name=name):
                        t = self.start()
                        self.assertEqual(len(self.f(name)["findings"]), 3)
                        self.ok(t.answer_row(self.at(name), 0, a, scope))
                        self.assertEqual((len(self.f(name)["findings"]), t.counts()["stale"]), (3, 0))
                        self.check_same()

    def test_answers_do_not_change_what_is_a_case_list(self):
        """사건번호 목록인지는 답과 관계없이 정한다 — 번호판 둘에 '아님'이라고 답했다고 나머지가 사건번호 목록이 되지 않는다"""
        text = "".join(f"{n}\n" for n in CASES + ("32가1234", "45나5678"))
        self.w("차량.txt", text)
        self.zip("모음.zip", {"차량.txt": text})
        for name in ("차량.txt", "모음.zip"):
            t = self.start()
            i = self.at(name)
            self.assertEqual(self.f(name)["total"], 7)
            self.ok(t.answer_row(i, 5, "no", "one"))
            self.ok(t.answer_row(i, 6, "no", "one"))
            self.assertEqual((self.f(name)["total"], t.counts()["stale"]), (5, 0))
            self.check_same()

    def test_minimum_grade(self):
        """최소 등급을 높이면 등급이 낮아진 줄은 빠진다 — 그 값에 맞다고 답하면 나온다"""
        rows = person(2)
        self.w("내역.txt", lines(rows, " ", " 입금"))
        self.w("신청서.txt", "신청인 주민등록번호 {}{}\n".format(*rows[0]))
        t = self.start(min_grade="likely")
        self.assertEqual((self.f("내역.txt")["total"], self.f("내역.txt").get("dropped")), (0, None))
        self.ok(t.answer_row(self.at("신청서.txt"), 0, "ok", "every"))
        self.assertEqual((self.f("내역.txt")["total"], self.f("내역.txt")["ok_count"], t.counts()["stale"]), (1, 1, 0))
        self.check_same()
        self.ok(t.undo())
        self.assertEqual((self.f("내역.txt")["total"], t.counts()["stale"]), (0, 0))
        self.check_same()

    def test_long_case_list(self):
        """앞쪽만 적는 상한보다 긴 사건번호 목록도 뺀다 — 압축 안에서만 빼고 있었다"""
        text = "".join(f"{i} 25누{1103 + i * 37}\n" for i in range(60))
        self.w("판결.txt", text + "휴대전화 010-5234-5612\n")
        self.start(max_findings_per_file=20)
        f = self.f("판결.txt")
        self.assertEqual((f["counts"], f["dropped"], f["truncated"], len(f["findings"])), ({"mobile": 1}, {"법원 사건번호": 60}, False, 1))

    def test_dropped_rows_stay_inside(self):
        """뺀 줄은 답을 견주는 데만 쓴다 — 화면과 결과 파일로 내보내지 않고, 보관한 결과에는 남아 다시 열어도 답하면 나온다"""
        from pii.exporter import _strip
        src, target = self.put("사건번호")
        self.start()
        f, vh = self.f(target), self.f(src)["findings"][0]["vh"]
        self.assertEqual([x["masked"][:3] for _, x in f["hid"]], [n[:3] for n in CASES])
        out, rows = _strip(f), {r["name"]: r for r in self.sc.file_rows()}
        self.assertFalse({"hid", "hid_more", "rest"} & (set(out) | set(rows[target])))
        self.assertNotIn(vh, str(out) + str(rows))
        session_store.save(self.sc.snapshot())
        again = Scanner()
        again.restore(session_store.load())
        self.assertEqual((look(again.files[f["index"]]), again.stale), (look(f), set()))
        A.confirm_value(vh, "vehicle", "")
        with self.no_reading():
            self.assertEqual(again.apply_answers(), [])
        self.assertEqual([(x["vh"], "gone" in _strip(again.files[f["index"]])["findings"][0]) for x in again.files[f["index"]]["findings"]], [(vh, False)])
        again.mark_removed(f["index"], "완전 삭제함")
        self.assertNotIn(vh, str(again.files[f["index"]]))

    def test_file_that_stops_halfway(self):
        """읽다가 멈춘 파일에서 나온 것이 뺀 줄뿐이어도 버리지 않는다 — 같은 값에 답하면 나온다 (D-265)"""
        real = SC.iter_segments

        def half(path, settings):
            yield from real(path, settings)
            if path.endswith("사건목록.txt"):
                raise PermissionError(13, "사용 중")
        src, target = self.put("사건번호")
        with mock.patch.object(SC, "iter_segments", half):
            t = self.start()
            f, before = self.f(target), look(self.f(target))
            self.assertEqual((f["status"], f["partial"]["reason"], f["total"], f["findings"], R.place(f)), ("need_check", "stop", 0, [], "unread"))
            self.assertEqual(R.unread(f)[0], "일부만 읽음")
            self.ok(t.answer_row(self.at(src), 0, "ok", "every"))
            f = self.f(target)
            self.assertEqual((f["total"], f["partial"]["reason"], R.place(f), self.sc.stale), (1, "stop", "todo", set()))
            self.check_same()
            self.ok(t.undo())
            self.assertEqual(look(self.f(target)), before)
            self.check_same()

    def test_split_file_that_stops_halfway(self):
        """여러 부분으로 나눠 읽어도 같다 — 나온 것이 없는 부분이 섞여도"""
        p, real, opts = self.w("사건목록.txt", "".join(f"{n}\n" for n in CASES[:2] + ("안내", "공지") + CASES[2:])), SC.iter_segments, ST.normalize({})

        def half(path, settings):
            yield from real(path, settings)
            raise EOFError()
        with mock.patch.object(SC, "iter_segments", half):
            whole, parts = SC.scan_file(p, opts), [SC.scan_file(p, dict(opts, _seg_blocks=(i, 3, 2))) for i in range(3)]
        self.assertEqual([r["status"] for r in parts], ["need_check", "cannot", "need_check"])
        r = partscan.merge(parts, opts, .1, "blocks")
        self.assertEqual((r["status"], r["partial"]["reason"], len(r["hid"])), ("need_check", "stop", 5))
        for k in ("message", "total", "dropped", "hid", "findings", "partial"):
            self.assertEqual(r.get(k), whole.get(k), k)

    def test_very_long_list(self):
        """뺀 줄도 파일마다 앞쪽만 들고 있다. 들고 있지 않은 것에 걸릴 수 있는 답이면 다시 읽어 맞춘다"""
        with mock.patch.object(ANS, "HID_MAX", 10), mock.patch.object(SC, "HID_MAX", 10):
            self.w("판결.txt", "".join(f"{i} 25누{1103 + i * 37}\n" for i in range(60)))
            self.w("주차메모.txt", f"주차 차량 25누{1103 + 59 * 37} 확인\n전자우편 abcd12@example.kr\n")
            t = self.start(quick=-1)
            f, j = self.f("판결.txt"), self.at("주차메모.txt")
            self.assertEqual((f["total"], f["dropped"], len(f["hid"]), f["hid_more"]), (0, {"법원 사건번호": 60}, 10, ["vehicle"]))
            k = next(s for s, x in enumerate(self.f("주차메모.txt")["findings"]) if x["type_id"] == "vehicle")
            self.ok(t.answer_row(j, 1 - k, "ok", "every"))
            self.assertEqual(t.counts()["stale"], 0)                           # 다른 항목의 답
            self.ok(t.answer_row(j, k, "ok", "every"))
            self.assertEqual((self.f("판결.txt")["total"], self.sc.stale), (0, {f["index"]}))
            self.ok(t.refresh())
            self.assertEqual((self.f("판결.txt")["total"], self.f("판결.txt")["dropped"], self.sc.stale), (1, {"법원 사건번호": 59}, set()))
            self.check_same()


class CutFileTest(Unlisted):
    """찾은 것이 많아 앞쪽만 적은 파일. 금방 읽을 수 없는 파일로 보고(quick=-1) 다시 읽는 때를 하나씩 살핀다"""

    def start(self, quick=-1, **opts):
        return super().start(quick, max_findings_per_file=3, **opts)

    def put(self, n=6):
        self.w("연락처.txt", "".join(f"담당자 전화 010-2345-67{k}\n" for k in range(10, 10 + n)))

    def tails(self) -> str:
        return " ".join(f"{x['masked'][-2:]}{ {'ok': 'o', 'no': 'x'}.get(R.said(x), '')}" for x in self.f("연락처.txt")["findings"])

    def test_undo(self):
        """되돌리면 화면의 답도 없어진다"""
        self.put()
        t = self.start()
        i = self.at("연락처.txt")
        for a in ("no", "ok"):
            self.ok(t.answer_row(i, 0, a, "one"))
            self.check_same()
            self.ok(t.undo())
            self.assertEqual((self.said("연락처.txt"), self.f("연락처.txt")["total"]), ("---", 6), a)
            self.check_same()

    def test_the_rest_is_shown_when_all_shown_rows_are_answered(self):
        """보이는 줄에 모두 답했는데 답하지 않은 것이 남아 있으면 다시 읽어 그것을 보여 준다"""
        for a in ("no", "ok"):
            self.put()
            t = self.start()
            i = self.at("연락처.txt")
            for k in range(3):
                self.assertEqual(t.counts()["stale"], 0)
                self.ok(t.answer_row(i, k, a, "one"))
            self.assertEqual(t.counts()["stale"], 1)
            self.ok(t.refresh())
            self.assertEqual(self.tails(), "13 14 15")
            self.check_same()
            for k in range(3):
                self.ok(t.answer_row(i, k, a, "one"))
            self.assertEqual(t.counts()["stale"], 0)                          # 남은 것이 없으면 다시 읽을 까닭이 없다
            self.assertEqual(R.place(self.f("연락처.txt")), "fin" if a == "no" else "todo")
            self.check_same()
            while t.hist:
                self.ok(t.undo())
                self.ok(t.refresh())
                self.check_same()

    def test_answer_for_a_value_that_is_not_shown(self):
        self.put()
        self.w("메모.txt", "담당자 전화 010-2345-6715\n전자우편 abcd12@example.kr\n")
        t = self.start()
        i, j = self.at("연락처.txt"), self.at("메모.txt")
        k = next(s for s, x in enumerate(self.f("메모.txt")["findings"]) if x["type_id"] == "email")
        self.ok(t.answer_row(j, k, "no", "every"))                             # 연락처.txt 에는 이메일이 없다 — 다시 읽지 않는다
        self.assertEqual(t.counts()["stale"], 0)
        self.ok(t.answer_row(j, 1 - k, "no", "every"))
        self.assertEqual(self.sc.stale, {i})
        self.assertEqual(next(f for f in self.next_scan().files if f["name"] == "연락처.txt")["fp_count"], 1)
        self.ok(t.refresh())
        self.assertEqual((self.f("연락처.txt")["fp_count"], self.f("연락처.txt")["total"]), (1, 5))
        self.check_same()
        self.ok(t.undo())
        self.assertEqual(self.sc.stale, {i})
        self.ok(t.refresh())
        self.check_same()

    def test_mark_survives_a_restart(self):
        """다시 읽지 않은 채 껐다 켜도 '다시 읽어야 할 파일'인 것을 안다"""
        self.put()
        t = self.start()
        self.ok(t.answer_row(0, 0, "no", "kind"))
        session_store.save(self.sc.snapshot())
        again = Scanner()
        again.restore(session_store.load())
        self.assertEqual(again.stale, {0})
        later = self.next_scan().files[0]
        self.assertEqual((later.get("reused"), later["fp_count"]), (None, 6))            # 다음 검사는 새로 읽는다

    def test_told_on_the_screen(self):
        """다시 읽어야 하는 파일은 목록과 마침 화면에 알리고, 다시 읽으면 알림이 없어진다"""
        self.put()
        t = self.start()
        self.assertEqual(t.files()["facts"], [])
        self.ok(t.answer_row(0, 0, "no", "kind"))
        for L in (t.files()["facts"], [x for x in t.done()["facts"] if x["k"] == "stale"]):
            self.assertEqual([(x["k"], "1개" in x["t"], x["act"], x["warn"]) for x in L], [("stale", True, "지금 다시 읽기", True)])
            self.assertEqual([os.path.basename(p) for p in L[0]["more"]], ["연락처.txt"])
        self.ok(t.refresh())
        self.assertEqual((t.files()["facts"], [x["k"] for x in t.done()["facts"] if x["act"]]), ([], []))

    def test_count_by_grade(self):
        """파일 화면의 등급별 건수는 적은 줄이 아니라 찾은 것 모두를 센다. 적지 않은 '아님'의 등급은 알 수 없으므로 그때는 보이지 않는다"""
        self.put()
        t = self.start()
        i = self.at("연락처.txt")
        self.assertEqual([(d["n"], [g["n"] for g in d["grades"]]) for d in [t.file(i, {})]], [(6, [6])])
        self.ok(t.answer_row(i, 0, "no", "one"))
        self.assertEqual([(d["n"], [g["n"] for g in d["grades"]]) for d in [t.file(i, {})]], [(6, [6])])
        for k in (1, 2):
            self.ok(t.answer_row(i, k, "no", "one"))
        self.ok(t.refresh())
        self.assertEqual([(d["n"], d["grades"]) for d in [t.file(i, {})]], [(6, [])])

    def test_next_row_when_another_file_was_read_again(self):
        """답하면서 다른 파일을 다시 읽어 줄 차례가 달라져도, 다음에 물을 줄은 표에서 보던 그 줄이다"""
        self.w("가.txt", "담당자 전화 010-5111-2223\n")
        self.w("나.txt", "전자우편 abcd12@example.kr\n" + "".join(f"담당자 전화 010-2345-67{k}\n" for k in range(10, 14)))
        t = self.start()
        i, j = self.at("가.txt"), self.at("나.txt")
        rows = [(x["type_id"], R.said(x)) for x in self.f("나.txt")["findings"]]
        self.assertEqual(len(rows), 3)
        self.ok(t.answer_row(j, next(s for s, x in enumerate(self.f("나.txt")["findings"]) if x["type_id"] == "email"), "no", "one"))
        self.assertEqual(self.sc.stale, set())
        self.ok(t.answer_row(j, next(s for s, x in enumerate(self.f("나.txt")["findings"]) if x["type_id"] == "email"), "no", "kind"))
        t.table({}, 0)
        want = next(where(x) for x in self.f("나.txt")["findings"] if not R.said(x))
        self.sc.stale.add(j)
        with mock.patch.object(T, "QUICK", 60):
            r = self.ok(t.answer_row(i, 0, "ok", "one"))
        self.assertEqual((self.sc.stale, where(self.sc.files[r["next"][0]]["findings"][r["next"][1]])), (set(), want))

    def test_read_at_once_when_it_is_quick(self):
        """금방 읽을 수 있는 파일은 답한 자리에서 다시 읽어 맞춘다. 되돌릴 때도 같다"""
        self.put()
        t = self.start(quick=T.QUICK)
        self.ok(t.answer_row(0, 0, "no", "kind"))
        self.assertEqual((self.f("연락처.txt")["fp_count"], R.place(self.f("연락처.txt")), t.counts()["stale"]), (6, "fin", 0))
        self.check_same()
        self.ok(t.undo())
        self.assertEqual((self.tails(), t.counts()["stale"]), ("10 11 12", 0))
        self.check_same()
        with mock.patch.object(T.Tidy, "_took", return_value=T.QUICK + .1):
            self.ok(t.answer_row(0, 0, "no", "kind"))
        self.assertEqual((self.f("연락처.txt")["fp_count"], t.counts()["stale"], self.f("연락처.txt")["truncated"]), (3, 1, True))

    def test_time_to_read(self):
        """다시 쓴 결과에도 지난번에 읽는 데 걸린 시간을 남긴다 — 오래 걸리는 파일을 답할 때마다 읽지 않게"""
        self.put()
        self.start()
        self.sc.patch(0, elapsed=61.5)
        for _ in range(2):
            self.sc = self.next_scan()
            f = self.sc.files[0]
            self.assertEqual((f["reused"], f["elapsed"], T.Tidy._took(f)), (True, 0.0, 61.5))

    def test_file_changed_since_the_scan(self):
        """그 사이 고쳤거나 지운 파일은 저절로 다시 읽지 않는다 — 앞의 결과와 답이 화면에서 사라지지 않게"""
        self.put()
        t = self.start()
        self.ok(t.answer_row(0, 0, "no", "kind"))
        was = look(self.sc.files[0])
        self.w("연락처.txt", "고친 글\n")
        self.assertEqual(self.ok(t.refresh()), {"ok": True, "n": 0, "left": 1, "unread": False})
        os.remove(os.path.join(self.dir, "연락처.txt"))
        self.assertEqual(self.ok(t.refresh())["n"], 0)
        self.assertEqual(look(self.sc.files[0]), was)

    def test_file_that_cannot_be_read_now(self):
        """다른 프로그램이 잡고 있어 다시 읽지 못하면 앞의 결과를 둔다"""
        self.put()
        t = self.start()
        self.ok(t.answer_row(0, 0, "no", "kind"))
        was = look(self.sc.files[0])
        with mock.patch.object(SC, "iter_segments", side_effect=PermissionError(13, "사용 중")):
            self.assertEqual(self.ok(t.refresh())["n"], 0)
        self.assertEqual((look(self.sc.files[0]), self.sc.stale), (was, {0}))
        self.assertEqual(self.ok(t.refresh()), {"ok": True, "n": 1, "left": 0, "unread": False})

    def test_file_that_stops_halfway(self):
        """이번에만 끝까지 읽지 못하면 앞의 결과를 둔다. 검사할 때부터 그런 파일은 새로 읽은 것으로 바꾼다 (D-265)"""
        self.put()
        t, real = self.start(), SC.iter_segments

        def half(path, settings):
            for i, seg in enumerate(real(path, settings)):
                if i == 5:
                    raise PermissionError(13, "사용 중")
                yield seg
        self.ok(t.answer_row(0, 0, "no", "kind"))
        was = look(self.sc.files[0])
        with mock.patch.object(SC, "iter_segments", half):
            self.assertEqual(self.ok(t.refresh())["n"], 0)
            self.assertEqual((look(self.sc.files[0]), self.sc.stale), (was, {0}))
            self.ok(t.undo())
            t = self.start()
            self.assertEqual((self.sc.files[0]["total"], self.sc.files[0]["partial"]["reason"]), (5, "stop"))
            self.ok(t.answer_row(0, 0, "no", "kind"))
            self.assertEqual(self.ok(t.refresh()), {"ok": True, "n": 1, "left": 0, "unread": False})
            self.assertEqual((self.sc.files[0]["total"], self.sc.files[0]["fp_count"], self.sc.files[0]["partial"]["reason"]), (0, 5, "stop"))
            self.assertEqual(R.place(self.sc.files[0]), "unread")                # 찾은 것이 모두 아니어도 나머지를 읽지 못했으므로 '끝냄'이 아니다
            self.check_same()

    def test_removed_while_reading_again(self):
        """다시 읽는 사이 지운 파일의 기록을 다시 읽은 결과로 덮어쓰지 않는다. 다른 검사를 시작했을 때도 같다"""
        self.put()
        real, sc = SC.scan_file, self.start().sc

        def meanwhile(do):
            def scan(path, opts, *a):
                res = real(path, opts, *a)
                do()
                return res
            return mock.patch.object(SC, "scan_file", scan)
        with meanwhile(lambda: sc.mark_removed(0, "완전 삭제함")):
            self.assertEqual(sc.rescan([0]), [])
        self.assertEqual((sc.files[0]["status"], sc.files[0]["total"]), ("removed", 0))
        self.start()
        kept = [dict(self.sc.files[0], name="다른 검사의 결과")]
        with meanwhile(lambda: setattr(self.sc, "files", kept)):
            self.assertEqual(self.sc.rescan([0]), [])
        self.assertEqual(self.sc.files[0]["name"], "다른 검사의 결과")


class UnreadAnswersTest(Unlisted):
    """검사할 때 답 기록을 읽지 못함: 답이 없던 것으로 보고 말없이 넘어가지 않는다"""

    def held(self):
        """다른 프로그램이 답 기록을 잡고 있음"""
        return mock.patch.object(A, "load", side_effect=A.CannotRead("시험"))

    def put(self):
        self.w("가.txt", "담당자 전화 010-2345-6789\n전자우편 abcd12@example.kr\n")
        t = self.start()
        self.ok(t.answer_row(0, 0, "no", "one"))
        self.assertEqual(self.said("가.txt"), "x-")

    def test_told_and_applied_later(self):
        self.put()
        with self.held():
            t = self.start()
            self.assertEqual((self.said("가.txt"), self.sc.unread_answers), ("--", True))
            for L in (t.files()["facts"], t.done()["facts"]):
                self.assertEqual((L[0]["k"], L[0]["act"], L[0]["more"]), ("answers", "다시 적용", [A._path()]))
            self.assertEqual((self.ok(t.refresh())["unread"], self.said("가.txt")), (True, "--"))
        self.assertEqual(self.ok(t.refresh()), {"ok": True, "n": 1, "left": 0, "unread": False})
        self.assertEqual((self.said("가.txt"), t.files()["facts"]), ("x-", []))
        self.check_same()

    def test_applied_with_the_next_answer(self):
        """다시 읽을 수 있게 되면, 다른 파일에 답할 때에도 앞의 답이 모두 돌아온다"""
        self.put()
        self.w("나.txt", "담당자 전화 010-2345-7788\n")
        with self.held():
            t = self.start()
        self.ok(t.answer_row(self.at("나.txt"), 0, "ok", "one"))
        self.assertEqual((self.said("가.txt"), self.said("나.txt"), self.sc.unread_answers), ("x-", "o", False))
        self.check_same()

    def test_answers_on_the_screen_stay(self):
        """검사한 뒤 읽을 수 없게 되면 화면의 답을 그대로 둔다. 답은 적지 않고 알린다"""
        self.put()
        was = look(self.f("가.txt"))
        with self.held():
            self.assertEqual(self.sc.apply_answers(), [])
            self.assertIn("error", self.t.answer_row(0, 1, "no", "one"))
            self.sc.rescan([0])
            self.assertEqual(self.said("가.txt"), "x-")
        self.assertEqual(look(self.f("가.txt")), was)

    def test_next_scan(self):
        """답 없이 나온 결과를 다음 검사가 그대로 쓰지 않는다. 답이 든 지난 결과는 답 기록을 읽지 못한 검사에서도 답이 든 채로 쓴다"""
        self.put()
        with self.held():
            self.start()
        with self.no_reading():
            self.sc = self.next_scan()
            self.assertEqual((self.said("가.txt"), self.sc.unread_answers), ("x-", False))
            with self.held():
                self.sc = self.next_scan()
            self.assertEqual((self.said("가.txt"), self.sc.unread_answers), ("x-", True))


class RowsMoveTest(Unlisted):
    """답한 뒤 적힌 줄이 달라지면 화면이 들고 있던 번호가 다른 줄을 가리키지 않게 한다"""

    def put(self):
        rows = typo(person(12))
        self.w("가 명부.txt", ASK + "휴대전화 010-5234-5612\n" + lines(rows) + "휴대전화 010-5234-7788\n")
        self.w("나 신청서.txt", "신청인 주민등록번호 {}{}\n전자우편 abcd12@example.kr\n".format(*rows[0]))
        return "가 명부.txt", "나 신청서.txt"

    def test_table(self):
        a, b = self.put()
        t = self.start()
        i, j = self.at(a), self.at(b)
        k = next(s for s, x in enumerate(self.f(b)["findings"]) if x["type_id"] == "rrn")
        t.table({}, 0)
        r = self.ok(t.answer_row(j, k, "ok", "every"))
        self.assertEqual([x["type_id"] for x in self.f(a)["findings"]], ["mobile", "rrn", "mobile"])
        self.assertEqual((r["at"], r["next"]), ([j, k], [j, 1 - k]))
        t.table({}, 0)
        r = self.ok(t.answer_row(i, 1, "", "one"))                             # 나왔던 줄의 답을 지우면 줄이 빠진다
        self.assertEqual((len(self.f(a)["findings"]), r["at"]), (2, None))
        self.ok(t.undo())
        t.table({}, 0)
        r = self.ok(t.answer_row(i, 0, "ok", "one"))
        self.assertEqual((r["at"], r["next"]), ([i, 0], [i, 2]))
        t.table({}, 0)
        x = where(self.f(a)["findings"][2])
        r = self.ok(t.answer_row(j, k, "", "every"))                           # 앞줄이 빠져 뒤의 줄 번호가 당겨진다
        self.assertEqual(where(self.f(a)["findings"][1]), x)

    def test_answer_from_an_old_screen(self):
        """화면이 받은 뒤 줄이 달라졌으면 그 번호의 답은 적지 않는다 — 다른 줄에 답이 적히지 않게"""
        a, b = self.put()
        t = self.start()
        i, j = self.at(a), self.at(b)
        k = next(s for s, x in enumerate(self.f(b)["findings"]) if x["type_id"] == "rrn")
        page, cells = t.file(i), {(x["i"], x["s"]): x["sig"] for x in t.table({}, 0)["rows"]}
        self.assertEqual({cells[i, s] for s in range(2)}, {page["sig"]})
        self.assertGreater(self.ok(t.answer_row(j, k, "ok", "every", False, cells[j, k]))["back"], 0)
        was = A.load()
        for r in (t.answer_row(i, 1, "no", "one", False, cells[i, 1]), t.answer_file(i, {"items": [1], "sig": page["sig"]}, "no")):
            self.assertTrue(r["error"] and r["gone"])
        self.assertEqual((A.load(), self.said(a)), (was, "-o-"))
        self.assertLess(self.ok(t.answer_file(i, {"items": [1], "sig": t.file(i)["sig"]}, ""))["back"], 0)
        self.assertEqual(self.said(a), "--")

    def test_unknown_scope(self):
        """모르는 범위 이름을 '이 한 건'으로 보고 답을 적지 않는다"""
        self.put()
        t = self.start()
        was = A.load()
        for scope in ("all", "", None, "ONE"):
            self.assertIn("범위", t.answer_row(0, 0, "ok", scope)["error"])
        self.assertEqual((A.load(), self.said("가 명부.txt")), (was, "--"))

    def test_file_page(self):
        a, b = self.put()
        t = self.start()
        i, j = self.at(a), self.at(b)
        k = next(s for s, x in enumerate(self.f(b)["findings"]) if x["type_id"] == "rrn")
        old = t.file(i, {"sel": [1]})
        self.assertEqual((old["sel"], old["moved"], old["card"]["type"]), ([1], False, "휴대전화번호"))
        self.ok(t.answer_row(i, 0, "ok", "one"))
        same = t.file(i, {"sel": [1], "sig": old["sig"], "opened": ["0"]})     # 답만 바뀌면 고른 것이 그대로다
        self.assertEqual((same["sel"], same["moved"], same["sig"]), ([1], False, old["sig"]))
        self.ok(t.answer_row(j, k, "ok", "every"))
        new = t.file(i, {"sel": [1], "sig": old["sig"], "opened": ["0"], "skip": [1]})
        self.assertEqual((new["sel"], new["opened"], new["moved"]), ([], [], True))
        self.assertEqual((t.file(i, {"sel": [1], "sig": new["sig"]})["card"]["type"]), "주민등록번호")
        self.ok(t.undo())
        self.assertEqual(t.file(i, {"sel": [1], "sig": old["sig"]})["sel"], [1])                       # 되돌리면 앞의 번호가 다시 맞는다


class RandomTest(Unlisted):
    def test_random_answers(self):
        """뺀 줄과 적지 않은 줄이 섞인 폴더에서 아무 차례로 답하고 되돌려도, 다시 읽으라는 파일만 다시 읽으면 처음부터 검사한 것과 같다"""
        moved, back = self.play(range(6))
        self.assertGreater(moved, 5)
        self.assertGreater(back, 5)

    def test_random_answers_with_files_that_stop_halfway(self):
        """끝까지 읽지 못하는 파일이 섞여도 같다 (D-265)"""
        real, stopped = SC.iter_segments, []

        def half(path, settings):
            h = zlib.crc32(f"{os.path.basename(path)}/{self.seed}".encode())
            if h % 5 > 1:
                yield from real(path, settings)
                return
            yield from islice(real(path, settings), (h >> 4) % 12)              # 다섯에 둘은 앞쪽 0~11줄만 읽고 멈춘다
            stopped.append(path)
            raise (EOFError, MemoryError, PermissionError)[(h >> 9) % 3]()
        with mock.patch.object(SC, "iter_segments", half):
            self.play(SEEDS)
        self.assertGreater(len(stopped), 50)

    def play(self, seeds) -> tuple:
        moved = back = 0
        for seed in seeds:
            self.seed = seed
            rnd = random.Random(seed)
            nums, pays = person(4, seed=seed) + typo(person(9, seed=seed + 50)), money(8, 70, 99, seed=seed)
            plates = CASES + ("25누7712", "32가1234", "45나5678")

            def text():
                L = [f"{a}{b}" for a, b in rnd.sample(nums, rnd.randrange(3, 13))] + [f"{a} {b} 입금" for a, b in rnd.sample(pays, rnd.randrange(8))]
                L += rnd.sample(plates, rnd.randrange(9)) + [f"담당자 전화 010-2345-67{rnd.randrange(10, 20)}" for _ in range(rnd.randrange(6))]
                rnd.shuffle(L)
                return ASK + "".join(x + "\n" for x in L)
            self.w("가.txt", text())
            self.w("나.txt", text())
            self.zip("다.zip", {"1.txt": text(), "2.txt": text()})
            self.w("라.csv", "생년월일,비고\n" + "".join(f"{rnd.choice(plates)},{a}{b}\n" for a, b in rnd.sample(nums, 11)))
            self.w("마.txt", "신청인 주민등록번호 {}{}\n차량번호 {}\n".format(*nums[-1], CASES[0]))
            quick = seed % 2                                                    # 답한 자리에서 다시 읽게도, 알림으로 남게도
            t = self.start(quick=60 if quick else -1, max_findings_per_file=rnd.choice((4, 9, 2000)), min_grade=rnd.choice(("suspect", "suspect", "likely")))
            for turn in range(25):
                L = [f for f in self.sc.files if f["findings"]]
                with self.subTest(seed=seed, turn=turn):
                    if t.hist and rnd.random() < .25:
                        self.ok(t.undo())
                    elif L:
                        f, a, t_ = rnd.choice(L), rnd.choice(("ok", "no", "no", "")), t.table({}, 0)
                        i, s = f["index"], rnd.randrange(len(f["findings"]))
                        x = where(f["findings"][s])
                        r = self.ok(t.answer_row(i, s, a, rnd.choice(("one", "col", "doc", "every", "every", "kind"))))
                        if r["at"]:
                            self.assertEqual(where(self.sc.files[i]["findings"][r["at"][1]]), x)
                        else:
                            self.assertNotIn(x, [where(y) for y in self.sc.files[i]["findings"]])
                        if r.get("next"):
                            self.assertEqual(R.said(self.sc.files[r["next"][0]]["findings"][r["next"][1]]), "")
                    back += sum(1 for f in self.sc.files for x in f["findings"] if x.get("gone"))
                    self.assertFalse(quick and self.sc.stale)
                    if self.sc.stale:
                        moved += 1
                        self.check_same()                                       # 표시되지 않은 파일은 다시 읽지 않아도 맞다
                        self.ok(t.refresh())
                        self.assertFalse(self.sc.stale)
                    self.check_same()
        return moved, back


del Base, Unlisted          # 시험이 없는 틀 — 불러온 시험 파일의 것까지 다시 세지 않게


if __name__ == "__main__":
    unittest.main()
