"""지난 결과 보관(D-59)·바뀌지 않은 파일 다시 쓰기(D-60)·닫기 확인. 합성 값만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["APPDATA"] = tempfile.mkdtemp()   # 사용자 설정을 건드리지 않게 임시 폴더 사용

import app  # noqa: E402
from pii import session_store  # noqa: E402
from pii import settings as cfg  # noqa: E402

RAW = ["010-2345-6789", "hong.gildong@example.com", "880101-1234568"]


def wait_done(api, timeout=120):
    t = time.time()
    while api._scanner.running or api._scanner.state in ("listing", "scanning"):
        if time.time() - t > timeout:
            raise TimeoutError
        time.sleep(0.05)
    api._scanner.wait(5)
    time.sleep(0.05)
    api._flush_save()          # 보관은 뒤에서 함 (D-59)


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.environ["APPDATA"] = tempfile.mkdtemp()     # 시험마다 예외·보관본을 새로 (앞 시험의 예외가 남지 않게)
        cfg.save(dict(cfg.defaults(), workers=1))
        self.files = {}
        for name, text in [("명단.txt", f"연락처 {RAW[0]}\n메일 {RAW[1]}\n주민번호 {RAW[2]}\n"),
                           ("메모.txt", "회의는 내일 오후에 합니다\n"),
                           ("목록.csv", f"이름,전화\n홍길동,{RAW[0]}\n")]:
            p = os.path.join(self.d, name)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.files[name] = p

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)
        session_store.delete()

    def scan(self, api):
        r = api.start_scan([self.d], dict(cfg.load(), workers=1))
        self.assertTrue(r.get("ok"), r)
        wait_done(api)
        return api.get_summary()

    def test_keep_and_reopen_without_raw_values(self):
        api = app.Api("browser")
        s = self.scan(api)
        self.assertEqual(s["files_detected"], 2)
        self.assertTrue(os.path.exists(session_store.path()))
        with session_store.open_read() as fh:
            text = fh.read()
        for raw in RAW:
            self.assertNotIn(raw, text)                    # 원래 값은 넣지 않음
        self.assertNotIn(api._scanner.options["_exceptions"]["key"], text)   # 비밀키도 넣지 않음
        self.assertNotIn('"_exceptions"', text)
        info = api.init()["last_result"]
        self.assertTrue(info["exists"])
        self.assertEqual((info["files_total"], info["files_found"]), (3, 2))

        api2 = app.Api("browser")                          # 프로그램을 다시 켠 것과 같음
        r = api2.open_last_result()
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["summary"]["files_detected"], 2)
        self.assertTrue(r["summary"]["restored_at"] > 0)
        rows = api2.get_findings(None)
        self.assertTrue(rows["total"] if isinstance(rows, dict) else rows)
        # 다시 연 결과에서도 [검출 값 보기]가 동작(파일에서 다시 읽음)
        fi = next(f["index"] for f in api2.get_files() if f["name"] == "명단.txt")
        rv = api2.reveal_value(fi, 0)
        self.assertNotIn("error", rv)
        self.assertIn(rv.get("value"), RAW)
        # 조치 뒤 보관본도 바뀜
        api2.act_files([fi], "keep", "업무상 보관")
        api2._flush_save()
        self.assertEqual(session_store.load()["files"][fi]["status"], "excepted")

    def test_turning_off_deletes(self):
        api = app.Api("browser")
        self.scan(api)
        self.assertTrue(os.path.exists(session_store.path()))
        api.save_settings(dict(cfg.load(), keep_last_result=False))
        self.assertFalse(os.path.exists(session_store.path()))
        self.assertFalse(api.last_result_info()["exists"])
        self.assertIn("저장하지도 않았습니다", self.scan(api) and api.close_warning())
        self.assertFalse(os.path.exists(session_store.path()))
        api.save_settings(dict(cfg.load(), keep_last_result=True))

    def test_reuse_unchanged_files(self):
        api = app.Api("browser")
        self.scan(api)
        s = self.scan(api)                                 # 같은 조건 → 모두 다시 씀
        self.assertEqual(s["files_reused"], 3)
        self.assertEqual(s["files_detected"], 2)
        # 한 파일만 바꿈 → 그 파일만 다시 읽음
        p = self.files["메모.txt"]
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"담당 {RAW[0]}\n")
        st = os.stat(p)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        s = self.scan(api)
        self.assertEqual(s["files_reused"], 2)
        self.assertEqual(s["files_detected"], 3)
        # 프로그램을 다시 켜도 보관본으로 다시 씀
        s = self.scan(app.Api("browser"))
        self.assertEqual(s["files_reused"], 3)
        # 검사 설정이 바뀌면 모두 다시 읽음
        cfg.save(dict(cfg.load(), enabled_types=[t for t in cfg.load()["enabled_types"] if t != "email"]))
        s = self.scan(api)
        self.assertEqual(s["files_reused"], 0)
        # 끄면 다시 쓰지 않음
        cfg.save(dict(cfg.load(), reuse_unchanged=False))
        s = self.scan(api)
        self.assertEqual(s["files_reused"], 0)
        cfg.save(dict(cfg.load(), reuse_unchanged=True, enabled_types=cfg.defaults()["enabled_types"]))

    def test_new_build_of_same_version_scans_again(self):
        """판 번호가 같아도 다시 빌드한 프로그램이면 모두 다시 읽음 (D-221, 사용자 제보 2026-12-24)."""
        self.scan(app.Api("browser"))
        with mock.patch.object(session_store, "build_sig", lambda: "다른 빌드"):
            self.assertEqual(self.scan(app.Api("browser"))["files_reused"], 0)
            self.assertEqual(self.scan(app.Api("browser"))["files_reused"], 3)

    def test_build_sig_follows_program_file(self):
        exe = os.path.join(self.d, "PI-SCAN.exe")
        got = []
        for data in (b"first", b"second", b"second"):
            with open(exe, "wb") as fh:
                fh.write(data)
            session_store.build_sig.cache_clear()
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", exe):
                got.append(session_store.build_sig())
        session_store.build_sig.cache_clear()
        self.assertNotEqual(got[0], got[1])
        self.assertEqual(got[1], got[2])

    def test_zip_with_unread_inner_file_is_scanned_again(self):
        """읽지 못한 안의 파일이 있던 압축은 바뀌지 않았어도 다시 검사, 크기 상한 등 늘 같은 사유는 다시 씀 (D-221)."""
        with zipfile.ZipFile(os.path.join(self.d, "묶음.zip"), "w") as z:
            z.writestr("a.txt", f"연락처 {RAW[0]}")
            z.writestr("b.pdf", b"%PDF-1.4 broken")
        self.scan(app.Api("browser"))
        s = self.scan(app.Api("browser"))
        self.assertEqual((s["files_total"], s["files_reused"]), (4, 3))
        with zipfile.ZipFile(os.path.join(self.d, "묶음.zip"), "w") as z:
            z.writestr("a.txt", f"연락처 {RAW[0]}")
            z.writestr("안.mp4", b"0")
        self.scan(app.Api("browser"))
        self.assertEqual(self.scan(app.Api("browser"))["files_reused"], 4)

    def test_answers_do_not_make_the_next_scan_read_files_again(self):
        api = app.Api("browser")
        self.scan(api)
        fi = next(f["index"] for f in api.get_files() if f["name"] == "명단.txt")
        r = api.mark_finding(fi, 0, "location", "시험")
        self.assertTrue(r.get("ok"), r)
        s = self.scan(api)
        # 위치 오탐은 그 파일(크기가 같은 파일)에만 걸리므로 결과가 반영된 보관본을 그대로 다시 씀
        self.assertEqual(s["files_reused"], 3)
        self.assertEqual(s["fp_total"], 1)
        # '항상 제외' 값은 모든 파일에 걸리지만, 파일을 다시 읽지 않고 지난 결과에 그 답만 다시 적용함 (D-257)
        f = api._scanner.files[fi]
        api.mark_finding(fi, next(i for i, x in enumerate(f["findings"]) if not x.get("fp")), "value", "시험")
        s = self.scan(api)
        self.assertEqual((s["files_reused"], s["fp_total"]), (3, 2))

    def test_settings_that_do_not_change_results_keep_the_reuse(self):
        """새 버전 알림이나 진행 막대 설정만 바꾸면 다음 검사에서 파일을 다시 읽지 않는다 (D-261)."""
        from pii import settings as cfg
        from pii.session_store import fingerprint
        s = cfg.defaults()
        base = fingerprint(s)
        for k, v in (("update_check", True), ("update_skip", "0.5.51"), ("progress_files_open", True)):
            self.assertEqual(fingerprint(dict(s, **{k: v})), base, k)
        self.assertNotEqual(fingerprint(dict(s, min_grade="sure")), base)

    def test_background_save_coalesces(self):
        api = app.Api("browser")
        self.scan(api)
        for _ in range(5):                                 # 연달은 요청은 뒤에서 묶어 저장
            api._persist()
        api._flush_save()
        self.assertEqual(len(session_store.load()["files"]), 3)
        self.assertFalse(api._save_pending)

    def test_empty_cancelled_scan_keeps_previous(self):
        api = app.Api("browser")
        self.scan(api)
        empty = tempfile.mkdtemp()
        try:
            r = api.start_scan([empty], dict(cfg.load(), workers=1))
            self.assertTrue(r.get("ok"), r)
            wait_done(api)
        finally:
            shutil.rmtree(empty, ignore_errors=True)
        self.assertEqual(len(session_store.load()["files"]), 3)     # 빈 결과로 덮어쓰지 않음

    def test_close_right_after_scan_waits_for_save(self):
        """검사가 끝나자마자 닫으면, 뒤에서 하던 보관이 끝날 때까지 기다리고 묻지 않는다."""
        api = app.Api("browser")
        real = session_store.save

        def slow(snapshot):
            time.sleep(1.0)
            return real(snapshot)
        session_store.save = slow
        try:
            r = api.start_scan([self.d], dict(cfg.load(), workers=1))
            self.assertTrue(r.get("ok"), r)
            while api._scanner.state not in ("done", "cancelled") or api._scanner.running and not api._save_thread:
                time.sleep(0.01)
            self.assertEqual(api.close_warning(), "")
            self.assertTrue(os.path.exists(session_store.path()))
        finally:
            session_store.save = real

    def test_close_warning(self):
        api = app.Api("browser")
        self.assertEqual(api.close_warning(), "")
        api._enc = {"running": True}
        self.assertIn("암호화 보관", api.close_warning())
        api._enc = None
        self.scan(api)
        self.assertEqual(api.close_warning(), "")          # 보관했으므로 묻지 않음


if __name__ == "__main__":
    unittest.main()
