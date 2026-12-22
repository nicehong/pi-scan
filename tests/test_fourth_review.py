"""0.5.29 검토(4차) 결함 (D-127). 합성 자료만.

N-1 '이 파일의 같은 항목 모두' 오탐·맞음: 원본 지문 계산·저장은 한 번, 한 파일 상세 상한(max_findings_per_file)을 넘는
    검출까지 모두 적용, 설정의 예외 목록에는 한 줄([해제] 한 번으로 모두 되돌림). '이 파일의 같은 값 모두'도 지문·저장 한 번.
    상세 상한 칸은 처리하지 않은 검출이 먼저 차지(오탐 줄이 칸을 다 채워 남은 검출이 안 보이던 것)
N-2 지난 검사와 비교: 끝까지 마친 검사만 기준, 지난 검사 범위 밖이던 파일은 '새로 생김'이 아님, 겹치는 범위가 없으면
    비교하지 않음, 보관본은 검사 스레드에서 한 번만 읽음
"""
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class _AppData(unittest.TestCase):
    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        self._old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.appdata
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        if self._old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old
        shutil.rmtree(self.d, ignore_errors=True)
        shutil.rmtree(self.appdata, ignore_errors=True)

    def w(self, rel, text):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def scan(self, folder=None, api=None, **kw):
        import app
        from pii.settings import defaults
        api = api or app.Api("browser")
        s = defaults()
        s.update(workers=1, keep_last_result=True)
        s.update(kw)
        api.start_scan([folder or self.d], s)
        api._scanner.wait(60)
        api._flush_save()
        return api


def _ips(n):
    return "".join(f"접속 10.1.{i // 200}.{i % 200 + 1}\n" for i in range(n))


class FileTypeRule(_AppData):
    """N-1"""

    def _log(self, n_ip=50, extra=""):
        self.w("로그.txt", _ips(n_ip) + extra)
        api = self.scan(max_findings_per_file=10)
        f = api._scanner.files[0]
        seq = next(i for i, x in enumerate(f["findings"]) if x["type_id"] == "ip")
        return api, f["index"], seq

    def test_fp_type_beyond_cap_and_undo_once(self):
        api, fi, seq = self._log()
        self.assertEqual(api._scanner.files[fi]["counts"].get("ip"), 50)
        r = api.mark_finding(fi, seq, "file_type", "기술 문서")
        self.assertTrue(r.get("ok"), r)
        f = api._scanner.files[fi]
        self.assertEqual(f["counts"].get("ip", 0), 0, "상세 상한 뒤쪽 검출이 오탐 처리되지 않음")
        self.assertEqual(f["status"], "clean")
        self.assertEqual(f["fp_count"], 50)
        ex = api.list_exceptions()
        self.assertEqual(len(ex.get("file_types", [])), 1, "예외 목록에 한 줄이어야 함")
        self.assertEqual(ex["locations"], [])
        ident = ex["file_types"][0]["sha"] + "|ip"
        r = api.remove_exception("file_types", ident)
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(api._scanner.files[fi]["counts"].get("ip"), 50, "[해제] 한 번으로 모두 돌아와야 함")
        api._scanner.rescan([fi])
        self.assertEqual(api._scanner.files[fi]["counts"].get("ip"), 50)

    def test_ok_type_beyond_cap(self):
        api, fi, seq = self._log()
        r = api.confirm_finding(fi, seq, "file_type", "확인")
        self.assertTrue(r.get("ok"), r)
        f = api._scanner.files[fi]
        self.assertEqual(f["ok_count"], 50, "상세 상한 뒤쪽 검출에도 '맞음'이 붙어야 함")
        self.assertEqual(len(api.list_exceptions().get("ok_file_types", [])), 1)
        # 판단을 바꿈: 같은 파일·항목 '오탐'으로 → '맞음' 규칙은 지워짐
        api.mark_finding(fi, seq, "file_type", "")
        ex = api.list_exceptions()
        self.assertEqual(len(ex["file_types"]), 1)
        self.assertEqual(ex["ok_file_types"], [])
        self.assertEqual(api._scanner.files[fi]["ok_count"], 0)

    def test_file_changed_rule_off(self):
        api, fi, seq = self._log(n_ip=5)
        api.mark_finding(fi, seq, "file_type", "")
        self.w("로그.txt", _ips(6))                                     # 내용이 바뀌면 규칙이 맞지 않음(위치 규칙과 같음)
        api._scanner.rescan([fi])
        self.assertEqual(api._scanner.files[fi]["counts"].get("ip"), 6)

    def test_hash_and_save_once(self):
        from pii import actions as A
        api, fi, seq = self._log(n_ip=30)
        real_sha, real_save = A.file_sha256, A.save
        calls = {"sha": 0, "save": 0}

        def sha(p):
            calls["sha"] += 1
            return real_sha(p)

        def save(d):
            calls["save"] += 1
            return real_save(d)
        with mock.patch.object(A, "file_sha256", sha), mock.patch.object(A, "save", save):
            api.mark_finding(fi, seq, "file_type", "")
        # 지문: 기록할 때 1번 + 그 파일을 다시 검사할 때 1번 — 건수와 상관없이 (전에는 건마다 1번)
        self.assertLessEqual(calls["sha"], 2)          # 바로 앞과 같은 파일이면 1번 (D-201)
        self.assertEqual(calls["save"], 1)
        # 이 파일의 같은 값 모두: 같은 값 5번
        self.w("값.txt", "담당 010-5234-5678\n" * 5)
        api2 = self.scan(folder=os.path.join(self.d, "값.txt"))
        g = api2._scanner.files[0]
        calls.update(sha=0, save=0)
        with mock.patch.object(A, "file_sha256", sha), mock.patch.object(A, "save", save):
            r = api2.mark_finding(g["index"], 0, "file_value", "")
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(api2._scanner.files[0]["fp_count"], 5)
        self.assertLessEqual(calls["sha"], 2)          # 바로 앞과 같은 파일이면 1번 (D-201)
        self.assertEqual(calls["save"], 1)
        calls.update(sha=0, save=0)
        with mock.patch.object(A, "file_sha256", sha), mock.patch.object(A, "save", save):
            api2.confirm_finding(g["index"], 0, "file_value", "")
        self.assertEqual(api2._scanner.files[0]["ok_count"], 5)
        self.assertLessEqual(calls["sha"], 2)          # 바로 앞과 같은 파일이면 1번 (D-201)
        self.assertEqual(calls["save"], 1)

    def test_unprocessed_first_in_cap(self):
        # IP 20건 뒤에 휴대전화 3건, 상한 10 — IP 를 모두 오탐 처리하면 남은 휴대전화가 상세에 보여야 함
        api, fi, seq = self._log(n_ip=20, extra="담당 010-5234-5678\n담당 010-5321-7788\n담당 010-5656-7878\n")
        api.mark_finding(fi, seq, "file_type", "")
        f = api._scanner.files[fi]
        self.assertEqual(f["counts"].get("mobile"), 3)
        shown = [x["type_id"] for x in f["findings"] if not x.get("fp")]
        self.assertEqual(shown.count("mobile"), 3, "처리하지 않은 검출이 상세에 보이지 않음")
        self.assertLessEqual(len(f["findings"]), 10)


class CompareScope(_AppData):
    """N-2"""

    def test_cancelled_is_not_base(self):
        import app
        for i in range(4):
            self.w(f"src/명단{i}.txt", f"연락처 010-52{i}4-5678\n")
        src = os.path.join(self.d, "src")
        a = self.scan(src)
        sc = a._scanner                                               # 끝까지 못 한 검사(중지)처럼: 1개만 검사함
        sc.files = sc.files[:1]
        sc.files[0]["index"] = 0
        sc.state = "cancelled"
        c = self.scan(src, api=a)._scanner.summary().get("compare")
        self.assertIsNone(c, "중지한 검사를 기준으로 비교함(같은 실행)")
        sc = a._scanner
        sc.files = sc.files[:1]
        sc.state = "cancelled"
        a._persist()
        a._flush_save()
        c = self.scan(src, api=app.Api("browser"))._scanner.summary().get("compare")
        self.assertIsNone(c, "중지한 검사를 기준으로 비교함(보관본)")

    def test_widened_scope_not_new(self):
        import app
        self.w("A/sub/a.txt", "연락처 010-5234-5678\n")
        self.w("A/other/x.txt", "연락처 010-5321-7788\n")
        self.scan(os.path.join(self.d, "A", "sub"))
        self.w("A/sub/b.txt", "연락처 010-5656-7878\n")                # 지난 범위 안에서 새로 생김
        c = self.scan(os.path.join(self.d, "A"), api=app.Api("browser"))._scanner.summary()["compare"]
        new = sorted(os.path.basename(p) for p in c["new_files"])
        self.assertEqual(new, ["b.txt"], "지난 검사 범위 밖이던 파일을 '새로 생김'으로 셈")

    def test_subfolders_off_previous(self):
        import app
        self.w("A/a.txt", "연락처 010-5234-5678\n")
        self.w("A/sub/x.txt", "연락처 010-5321-7788\n")
        self.scan(os.path.join(self.d, "A"), include_subfolders=False)
        c = self.scan(os.path.join(self.d, "A"), api=app.Api("browser"))._scanner.summary()["compare"]
        self.assertEqual(c["new_files"], [], "지난번 하위 폴더를 빼고 검사했는데 하위 폴더 파일을 '새로 생김'으로 셈")

    def test_no_overlap_no_compare(self):
        import app
        self.w("P/a.txt", "연락처 010-5234-5678\n")
        self.w("Q/b.txt", "연락처 010-5321-7788\n")
        self.scan(os.path.join(self.d, "P"))
        c = self.scan(os.path.join(self.d, "Q"), api=app.Api("browser"))._scanner.summary().get("compare")
        self.assertIsNone(c, "겹치는 범위가 없는데 비교함")

    def test_load_once_off_caller_thread(self):
        import app
        from pii import session_store
        self.w("src/a.txt", "연락처 010-5234-5678\n")
        src = os.path.join(self.d, "src")
        self.scan(src)
        real = session_store.load
        seen = []

        def load(*a, **k):
            seen.append(threading.current_thread() is threading.main_thread())
            return real(*a, **k)
        with mock.patch.object(session_store, "load", load):
            b = self.scan(src, api=app.Api("browser"))
        self.assertIsNotNone(b._scanner.summary().get("compare"))
        self.assertEqual(seen, [False], "보관본을 화면 쪽에서 읽었거나 두 번 읽음")


if __name__ == "__main__":
    unittest.main()
