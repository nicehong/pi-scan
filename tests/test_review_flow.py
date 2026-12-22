"""열 단위 처리·되돌리기·연속 검토 (D-201). 값은 모두 합성."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pii import actions as A  # noqa: E402
import test_actions  # noqa: E402

CSV = "성명,휴대전화,비상연락처\n박서연,010-2345-6789,010-3456-7890\n한도윤,010-4567-8901,010-5678-9012\n최지훈,010-6789-0123,010-7890-1234\n"


class ColKeyTest(unittest.TestCase):
    def test_forms(self):
        same = [("2행, 열 '휴대전화'", "10행, 열 '휴대전화'"), ("2행, 3열", "7행, 3열"),
                ("시트 '명단' 2행 B열 (열 '연락처')", "시트 '명단' 9행 B열 (열 '연락처')"), ("시트 '3행 표' 4행 B열", "시트 '3행 표' 5행 B열"),
                ("a.zip 안/명단.csv › 2행, 열 '전화'", "a.zip 안/명단.csv › 3행, 열 '전화'")]
        for a, b in same:
            self.assertTrue(A.col_key(a), a)
            self.assertEqual(A.col_key(a), A.col_key(b))
        for a, b in [("2행, 열 '휴대전화'", "2행, 열 '비상연락처'"), ("시트 '가' 2행 B열", "시트 '나' 2행 B열"),
                     ("a.csv › 2행, 열 '전화'", "b.csv › 2행, 열 '전화'"), ("시트 '3행 표' 4행 B열", "시트 '4행 표' 4행 B열")]:
            self.assertNotEqual(A.col_key(a), A.col_key(b))
        for x in ("13번째 줄, 5~7번째 글자", "3쪽 2번째 줄", "", "2행"):      # 열이 없는 위치는 묶지 않음
            self.assertEqual(A.col_key(x), "")


class ReviewFlowTest(unittest.TestCase):
    setUp, tearDown, _w, _scan = test_actions.ActionsTest.setUp, test_actions.ActionsTest.tearDown, test_actions.ActionsTest._w, test_actions.ActionsTest._scan

    def _items(self, fi):
        return self.api.get_findings(fi, limit=500)["items"]

    def _start(self, name="a.csv", text=CSV):
        self._w(name, text)
        fi = self._scan()[name]["index"]
        return fi, self._items(fi)

    def _seq(self, items, col, type_id="mobile"):
        return next(x["seq"] for x in items if x["type_id"] == type_id and col in x["location"])

    def _state(self, fi):
        f = self.api._scanner.files[fi]
        return (f["status"], dict(f["counts"]), f["fp_count"], f["ok_count"], [(x["type_id"], x["location"], x.get("fp"), x.get("ok")) for x in f["findings"]])

    def test_column_only(self):
        fi, it = self._start()
        sq = self._seq(it, "비상연락처")
        x = next(y for y in it if y["seq"] == sq)
        self.assertEqual((x["col_count"], x["col_total"]), (3, 3))
        r = self.api.mark_finding(fi, sq, "file_col", "시험")
        self.assertTrue(r.get("ok"), r)
        for y in self._items(fi):
            self.assertEqual(bool(y.get("fp")), y["type_id"] == "mobile" and "비상연락처" in y["location"], y["location"])
        f = self._scan()["a.csv"]                      # 다시 검사해도 유지
        self.assertEqual(f["counts"]["mobile"], 3)
        self.assertEqual(f["counts"]["name"], 3)
        self._w("a.csv", CSV + "이수민,010-8901-2345,010-9012-3456\n")      # 내용이 바뀌면 풀림
        self.assertEqual(self._scan()["a.csv"]["counts"]["mobile"], 8)

    def test_column_needs_column(self):
        fi, it = self._start("a.txt", "연락처 010-2345-6789\n")
        self.assertIn("error", self.api.mark_finding(fi, it[0]["seq"], "file_col"))

    def test_location_beats_column_beats_type(self):
        fi, it = self._start()
        sq = self._seq(it, "비상연락처")
        self.api.mark_finding(fi, sq, "file_type")                     # 휴대전화 전체 오탐
        self.api.confirm_finding(fi, sq, "file_col")                   # 그중 비상연락처 열은 맞음
        self.api.mark_finding(fi, sq, "location")                      # 그중 한 곳만 다시 오탐
        got = {y["location"]: bool(y.get("fp")) for y in self._items(fi) if y["type_id"] == "mobile"}
        self.assertEqual(sum(got.values()), 4)
        self.assertEqual(sum(v for k, v in got.items() if "비상연락처" in k), 1)
        self.api.mark_finding(fi, sq, "file_type")                     # 항목 전체로 다시 정하면 열·위치의 '맞음'은 풀림
        self.assertTrue(all(y.get("fp") for y in self._items(fi) if y["type_id"] == "mobile"))

    def test_undo_each_scope(self):
        for verdict in ("mark_finding", "confirm_finding"):
            for scope in ("location", "file_value", "file_col", "file_type", "value"):
                with self.subTest(verdict=verdict, scope=scope):
                    fi, it = self._start()
                    before, rules = self._state(fi), A.snapshot()
                    self.assertTrue(getattr(self.api, verdict)(fi, self._seq(it, "휴대전화"), scope).get("ok"))
                    self.assertNotEqual(self._state(fi), before)
                    self.assertTrue(self.api.undo_review().get("ok"))
                    self.assertEqual(self._state(fi), before)
                    self.assertEqual(A.snapshot(), rules)
        self.assertIn("error", self.api.undo_review())

    def test_undo_restores_replaced_judgment(self):
        fi, it = self._start()
        sq = self._seq(it, "휴대전화")
        self.api.confirm_finding(fi, sq, "location", "확인")
        before = self._state(fi)
        self.api.mark_finding(fi, sq, "location")                      # 맞음 → 오탐으로 바꿨다가
        self.api.undo_review()                                         # 되돌리면 '맞음'이 돌아옴
        self.assertEqual(self._state(fi), before)

    def test_continuous_review_same_as_one_by_one(self):
        fi, it = self._start()
        a, b, c = [x["seq"] for x in it if x["type_id"] == "mobile"][:3]
        stat = self._state(fi)
        for seqs, v in (([a], "fp"), ([b], "ok"), ([c], "fp")):
            r = self.api.review_mark(fi, seqs, v)
            self.assertTrue(r.get("ok"), r)
            self.assertNotIn("summary", r)
        self.assertEqual(self._state(fi), stat)                        # 아직 결과는 그대로
        self.assertTrue(self.api.undo_review().get("pending"))         # c 되돌림
        self.assertTrue(self.api.review_done().get("ok"))
        got = self._state(fi)
        self.api.undo_review(), self.api.undo_review()
        self.assertEqual(self._state(fi), stat)
        self.api.mark_finding(fi, a, "location"), self.api.confirm_finding(fi, b, "location")
        self.assertEqual(self._state(fi), got)

    def test_hash_not_reused_after_change(self):
        """같은 크기로 내용이 바뀐 파일에 앞서 계산한 지문을 쓰지 않는다."""
        p = self._w("a.csv", CSV)
        first = A._rule_sha(p)
        self._w("a.csv", CSV.replace("6789", "6788"))
        st = os.stat(p)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        self.assertNotEqual(A._rule_sha(p), first)
        self.assertEqual(A._rule_sha(p), A.file_sha256(p))

    def test_close_warns_while_reviewing(self):
        fi, it = self._start()
        self.api.review_mark(fi, [it[0]["seq"]], "fp")
        self.assertIn("연속 검토", self.api.close_warning())
        self.api.review_done()
        self.assertNotIn("연속 검토", self.api.close_warning())

    def test_export_applies_pending_review(self):
        fi, it = self._start()
        self.api.review_mark(fi, [it[0]["seq"]], "fp")
        self.api.act_files([], "rescan")                               # 조치 전에 먼저 반영
        self.assertEqual(self.api._scanner.files[fi]["fp_count"], 1)

    def test_overlapping_marks_undo_only_own(self):
        """두 판단이 겹쳐 들어와도 되돌리기는 자기 것만 (D-204, GPT 검토)."""
        import threading
        fi, it = self._start()
        real, hold, first = A._rule_sha, threading.Event(), [1]

        def slow(p):
            if first:
                first.pop()
                hold.wait(3)
            return real(p)
        A._rule_sha = slow
        try:
            a = threading.Thread(target=lambda: self.api.review_mark(fi, [0], "fp"))
            b = threading.Thread(target=lambda: self.api.review_mark(fi, [1], "fp"))
            a.start()
            while first:
                pass
            b.start()
            b.join(0.3)
            hold.set()
            a.join(5)
            b.join(5)
        finally:
            A._rule_sha = real
        self.assertEqual(len(A.load()["locations"]), 2)
        self.api.undo_review()
        self.assertEqual(len(A.load()["locations"]), 1)

    def test_action_only_on_confirmed_files(self):
        """확인 창에 보인 파일(경로)과 지금 목록이 다르면 아무것도 조치하지 않는다 (D-204, GPT 검토)."""
        p = self._w("a.csv", CSV)
        self._scan()
        other = self._w("0.csv", CSV)                     # 다시 검사하면 0번이 이 파일이 됨
        self._scan()
        for act in ("wipe", "recycle", "keep"):
            self.assertIn("error", self.api.act_files([0], act, "", [p]))
        self.assertIn("error", self.api.act_files([0, 1], "wipe", "", [other]))       # 개수가 달라도
        self.assertIn("바뀌어", self.api.start_encrypt([0], "Secret#2026", False, "", [p])["error"])
        self.assertTrue(os.path.exists(p) and os.path.exists(other))
        self.assertTrue(self.api.act_files([1], "wipe", "", [p]).get("ok"))
        self.assertTrue(os.path.exists(other) and not os.path.exists(p))

    def test_no_scan_while_acting(self):
        self._w("a.csv", CSV)
        self._scan()
        got = []
        real = A.mark_file

        def during(path, action, reason):
            got.append(self.api.start_scan([self.tmp]))
            return real(path, action, reason)
        A.mark_file = during
        try:
            self.api.act_files([0], "keep")
        finally:
            A.mark_file = real
        self.assertIn("조치가 끝난 뒤", got[0]["error"])
        self.assertFalse(self.api._acting)

    def test_settings_list_and_release(self):
        fi, it = self._start()
        self.api.mark_finding(fi, self._seq(it, "비상연락처"), "file_col", "사유")
        c = self.api.list_exceptions()["file_cols"][0]
        r = self.api.remove_exception("file_cols", f"{c['sha']}|{c['type_id']}|{c['col']}")
        self.assertEqual((r["removed"], r["rescanned"]), (1, 1))
        self.assertEqual(self.api._scanner.files[fi]["counts"]["mobile"], 6)


if __name__ == "__main__":
    unittest.main()
