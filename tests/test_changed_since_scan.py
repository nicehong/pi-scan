"""조치와 판단은 검사한 그 내용에만 (D-228). 검사한 뒤 바뀐 파일은 지우지도, 예외·맞음·오탐으로 적지도 않는다. 값은 모두 합성."""
from __future__ import annotations

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_actions  # noqa: E402
from pii import actions as A  # noqa: E402

OLD = "성명,휴대전화\n박서연,010-2345-6789\n한도윤,010-4567-8901\n"
NEW = "성명,휴대전화\n최지훈,010-6789-0123\n이서준,010-7890-1234\n정하은,010-8901-2345\n"      # 같은 자리에 다른 사람, 한 줄 더


class Base(unittest.TestCase):
    setUp, tearDown, _w, _scan = (test_actions.ActionsTest.setUp, test_actions.ActionsTest.tearDown,
                                  test_actions.ActionsTest._w, test_actions.ActionsTest._scan)

    def _start(self, *names):
        for n in names or ("a.csv",):
            self._w(n, OLD)
        files = self._scan()
        return [files[n]["index"] for n in names or ("a.csv",)]

    def _change(self, name="a.csv", text=NEW, later=True):
        """검사한 뒤 고친 것처럼 만든다. 시각이 거친 디스크에서도 다르게 보이도록 고친 시각을 2초 뒤로 둔다."""
        p = self._w(name, text)
        if later:
            st = os.stat(p)
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        return p

    def _rules(self):
        d = A.load()
        return {k: d[k] for k in A._RULE_KINDS if d[k]}

    def _read(self, p):
        with open(p, encoding="utf-8") as fh:
            return fh.read()


class ActTest(Base):
    def test_changed_file_is_left_alone(self):
        for act in ("wipe", "recycle", "keep", "false_positive"):
            with self.subTest(act):
                fi, = self._start()
                p = self._change()
                r = self.api.act_files([fi], act, "시험", [p])
                x = r["results"][0]
                self.assertEqual((x["ok"], x.get("changed"), x["name"]), (False, True, "a.csv"))
                self.assertIn("검사한 뒤에 파일이 바뀌었습니다", x["error"])
                self.assertEqual(self._read(p), NEW)                     # 새 내용이 그대로 남음
                self.assertEqual(self._rules(), {})                      # 예외로도 적지 않음
                f = self.api._scanner.files[fi]
                self.assertEqual((f["status"], f["total"]), ("detected", 4))      # 결과도 그대로 — 화면이 다시 검사할지 묻는다
                h = self.api.get_history()[0]
                self.assertEqual((h["action"], h["result"]), (act, "보류"))
                self.api.act_files([fi], "rescan", "", [p])              # 다시 검사하면 새 내용을 보고, 그 뒤에는 할 수 있음
                self.assertEqual(self.api._scanner.files[fi]["total"], 6)
                self.assertTrue(self.api.act_files([fi], act, "시험", [p])["results"][0]["ok"])
                self.assertEqual(os.path.exists(p), act not in ("wipe", "recycle"))
                d = A.load()
                d["files"] = []
                A.save(d)

    def test_same_size_or_same_time_only(self):
        """크기가 같아도 고친 시각이, 고친 시각이 같아도 크기가 다르면 바뀐 것으로 본다."""
        fi, = self._start()
        st = os.stat(os.path.join(self.tmp, "a.csv"))
        p = self._change(text=OLD.replace("6789", "9876"))
        self.assertEqual(os.path.getsize(p), st.st_size)
        self.assertTrue(self.api.act_files([fi], "wipe", "", [p])["results"][0].get("changed"))
        self._change(text=NEW, later=False)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertTrue(self.api.act_files([fi], "wipe", "", [p])["results"][0].get("changed"))
        self.assertEqual(self._read(p), NEW)

    def test_only_changed_ones_are_left(self):
        a, b, c = self._start("a.csv", "b.csv", "c.csv")
        self._change("b.csv")
        paths = [os.path.join(self.tmp, n) for n in ("a.csv", "b.csv", "c.csv")]
        r = self.api.act_files([a, b, c], "wipe", "", paths)
        self.assertEqual([(x["index"], x["ok"], bool(x.get("changed"))) for x in r["results"]], [(a, True, False), (b, False, True), (c, True, False)])
        self.assertEqual(os.listdir(self.tmp), ["b.csv"])
        self.assertEqual(r["summary"]["files_removed"], 2)

    def test_after_reopening_last_result(self):
        """껐다 켜서 [지난 결과 열기]를 한 뒤에도 같다."""
        import app
        a, b = self._start("a.csv", "b.csv")
        self.api._persist()
        self.api._flush_save()
        p = self._change("b.csv")
        api = app.Api("browser")
        self.assertTrue(api.open_last_result().get("ok"))
        self.assertTrue(api.act_files([a], "wipe", "", [os.path.join(self.tmp, "a.csv")])["results"][0]["ok"])
        self.assertTrue(api.act_files([b], "wipe", "", [p])["results"][0].get("changed"))
        self.assertEqual(self._read(p), NEW)
        api._flush_save()

    def test_pending_review_does_not_refresh_what_was_seen(self):
        """연속 검토를 마치지 않고 조치하면 먼저 다시 검사한다. 그때 읽은 새 내용은 사용자가 보지 않았으므로 지우지 않는다."""
        fi, = self._start()
        self.assertTrue(self.api.review_mark(fi, [0], "fp").get("ok"))
        p = self._change()
        r = self.api.act_files([fi], "wipe", "", [p])
        self.assertTrue(r["results"][0].get("changed"), r)
        self.assertEqual(self._read(p), NEW)
        self.assertEqual(self.api._scanner.files[fi]["total"], 6)          # 새 내용의 결과가 화면에 나오고
        self.assertTrue(self.api.act_files([fi], "wipe", "", [p])["results"][0]["ok"])      # 그것을 본 뒤에는 지울 수 있음

    def test_pending_review_on_same_file(self):
        fi, = self._start()
        p = os.path.join(self.tmp, "a.csv")
        self.api.review_mark(fi, [0], "fp")
        with mock.patch.object(self.api._scanner, "rescan", wraps=self.api._scanner.rescan) as again:
            self.api.act_files([fi], "rescan", "", [p])
            self.assertEqual(sum(len(c.args[0]) for c in again.call_args_list), 1)          # 검토 반영과 [다시 검사]를 두 번 하지 않음
        self.assertEqual(self.api._scanner.files[fi]["fp_count"], 1)
        self.api.review_mark(fi, [1], "fp")
        self.assertTrue(self.api.act_files([fi], "wipe", "", [p])["results"][0]["ok"])
        self.assertFalse(os.path.exists(p))

    def test_replaced_between_check_and_delete(self):
        """지우려고 여는 사이 다른 파일로 바뀌어도, 연 파일을 확인하므로 지우지 않는다."""
        fi, = self._start()
        p = os.path.join(self.tmp, "a.csv")
        real = A._check_target

        def swap(path):
            real(path)
            self._change()
        with mock.patch.object(A, "_check_target", swap):
            self.assertTrue(self.api.act_files([fi], "wipe", "", [p])["results"][0].get("changed"))
        self.assertEqual(self._read(p), NEW)

    def test_unknown_when_not_recorded(self):
        """검사한 때의 파일 정보가 없는 결과(아주 옛 판)는 그대로인지 알 수 없으므로 다시 검사한 뒤에만."""
        fi, = self._start()
        p = os.path.join(self.tmp, "a.csv")
        del self.api._scanner.files[fi]["mtime_ns"]
        x = self.api.act_files([fi], "wipe", "", [p])["results"][0]
        self.assertTrue(x.get("changed"))
        self.assertIn("그대로인지 알 수 없습니다", x["error"])
        self.api.act_files([fi], "rescan", "", [p])
        self.assertTrue(self.api.act_files([fi], "wipe", "", [p])["results"][0]["ok"])

    def test_engine_functions_without_a_scan(self):
        """검사 결과 없이 엔진 함수만 부르는 곳(시험·다른 프로그램)은 전과 같다."""
        p = self._w("b.csv", OLD)
        self.assertTrue(A.wipe_file(p)["ok"])
        p = self._w("b.csv", OLD)
        self.assertRaises(A.ScannedChanged, A.wipe_file, p, seen={"size": 1, "mtime_ns": 1})
        self.assertRaises(A.ScannedChanged, A.recycle_file, p, seen={"size": 1, "mtime_ns": 1})
        self.assertRaises(A.ScannedChanged, A.mark_file, p, "keep", "", seen={})
        self.assertEqual(self._read(p), OLD)


class ReviewTest(Base):
    SCOPES = [("fp", s) for s in ("location", "file_value", "file_type", "file_col")] + \
             [("ok", s) for s in ("location", "file_value", "file_type", "file_col", "file")]

    def test_no_answer_for_changed_file(self):
        """'오탐'을 적은 뒤에야 바뀐 것을 알면, 보지 않은 새 개인정보가 결과에서 빠진다."""
        for verdict, scope in self.SCOPES:
            with self.subTest(f"{verdict} {scope}"):
                fi, = self._start()
                self._change()
                r = (self.api.mark_finding if verdict == "fp" else self.api.confirm_finding)(fi, 0, scope)
                self.assertTrue(r.get("changed"), r)
                self.assertEqual((r["index"], r["name"]), (fi, "a.csv"))
                self.assertEqual(self._rules(), {})
                self.assertIn("error", self.api.undo_review())           # 적지 않았으므로 되돌릴 것도 없음
                f = self._scan()["a.csv"]
                self.assertEqual((f["total"], f["fp_count"], f["ok_count"]), (6, 0, 0))

    def test_continuous_review(self):
        fi, = self._start()
        self.assertTrue(self.api.review_mark(fi, [0], "fp").get("ok"))
        self._change()
        self.assertTrue(self.api.review_mark(fi, [1], "fp").get("changed"))
        self.api.review_done()
        f = self.api._scanner.files[fi]
        self.assertEqual((f["total"], f["fp_count"]), (6, 0))            # 앞서 적은 판단도 새 내용에는 닿지 않음 (내용 지문)

    def test_value_rule_still_works(self):
        """'이 값은 어디서나'는 파일이 아니라 값에 대한 판단이라 파일이 바뀌어도 적을 수 있다."""
        fi, = self._start()
        self._change(text=OLD + "최지훈,010-6789-0123\n")
        sq = next(x["seq"] for x in self.api.get_findings(fi, limit=50)["items"] if x["type_id"] == "mobile")
        self.assertTrue(self.api.mark_finding(fi, sq, "value").get("ok"))
        self.assertEqual(self.api._scanner.files[fi]["fp_count"], 1)

    def test_changed_while_hashing(self):
        """지문을 재는 사이 바뀐 파일에도 적지 않는다."""
        fi, = self._start()
        real = A._rule_sha

        def slow(p):
            self._change()
            return real(p)
        with mock.patch.object(A, "_rule_sha", slow):
            self.assertTrue(self.api.mark_finding(fi, 0, "file_type").get("changed"))
        self.assertEqual(self._rules(), {})


class RecordTest(Base):
    def test_parts_that_saw_different_files(self):
        """나눠 읽는 사이 파일이 바뀌면 합친 결과를 '검사한 그 파일'로 치지 않는다."""
        from pii import partscan
        from pii.scanner import scan_file
        from pii.settings import defaults, normalize
        p = self._w("a.csv", OLD)
        opts = dict(normalize(defaults()), ocr_enabled=False)

        def parts():
            r = [scan_file(p, dict(opts, _seg_blocks=(k, 2, partscan.BLOCK))) for k in range(2)]
            self.assertTrue(all("_part" in x for x in r), [x.get("message") for x in r])
            return r
        same = partscan.merge(parts(), opts, 0.1, "blocks")
        self.assertEqual((same["total"], same["mtime_ns"]), (4, os.stat(p).st_mtime_ns))
        mixed = parts()
        mixed[1]["mtime_ns"] += 1
        self.assertNotIn("mtime_ns", partscan.merge(mixed, opts, 0.1, "blocks"))

    def test_crashed_file_keeps_its_mark(self):
        """작업자가 죽어 결과를 받지 못한 파일도 크기·고친 시각은 적어, 그대로면 지울 수 있다."""
        from pii.scanner import _stat_mark
        p = self._w("a.csv", OLD)
        st = os.stat(p)
        self.assertEqual(_stat_mark(p), {"size": st.st_size, "mtime": st.st_mtime, "mtime_ns": st.st_mtime_ns})
        self.assertEqual(_stat_mark(p + ".없음"), {})

    def test_no_values_in_history(self):
        fi, = self._start()
        p = self._change()
        self.api.act_files([fi], "wipe", "", [p])
        text = json.dumps(A.history(), ensure_ascii=False)
        for v in ("010-2345-6789", "010-6789-0123", "박서연", "최지훈"):
            self.assertNotIn(v, text)


class DriveKindTest(unittest.TestCase):
    def test_asked_once_per_drive(self):
        """PowerShell 을 띄워 물어보므로 드라이브마다 한 번만 (전에는 폴더마다 물어봄)."""
        with mock.patch.dict(A._kind_memo, clear=True), mock.patch.object(A, "_win_disk_kind", side_effect=lambda d: {"C": "ssd"}.get(d, "")) as ask:
            self.assertEqual([A._drive_kind(d) for d in ("C:", "c:", "C:", "D:", "D:")], ["ssd", "ssd", "ssd", "", ""])
            self.assertEqual([c.args[0] for c in ask.call_args_list], ["C", "D"])

    def test_only_a_letter_reaches_the_command(self):
        with mock.patch("subprocess.run") as run:
            for bad in ("", "C | calc", "가", "CD", "\\\\서버\\공유"):
                self.assertEqual(A._win_disk_kind(bad), "")
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
