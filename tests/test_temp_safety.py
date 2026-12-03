"""압축·메일 첨부에서 꺼낸 임시 파일 정리의 안전성 (2차 심층 QA ③④, D-123). 합성 자료만.

③ 덮어쓰기가 실패하거나 일부만 된 파일을 '안전하게 지웠다'고 하지 않는다 — 결과를 구분해 돌려주고 기록하며,
   지우지 못하고 남은 폴더는 다음 실행 때 다시 정리한다.
④ 중지로 끝낸 작업자의 임시 폴더만 정리하고, 살아 있는 다른 PI-Scan(다른 프로세스)의 임시 폴더는 건드리지 않는다.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import tempfiles as tf  # noqa: E402
from pii.extractors import archive as ar  # noqa: E402


def _file(d, name="꺼낸파일.txt", data=b"010-5234-5678\n" * 100):
    p = os.path.join(d, name)
    with open(p, "wb") as fh:
        fh.write(data)
    return p


class ShredResult(unittest.TestCase):
    """③ 덮어쓰기 성공·실패를 구분."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_ok(self):
        p = _file(self.d)
        self.assertEqual(ar._shred(p), "ok")
        self.assertFalse(os.path.exists(p))

    def test_write_fails_is_not_reported_as_wiped(self):
        p = _file(self.d)
        real_open = open

        def bad_open(path, mode="r", *a, **k):
            if path == p and "+" in mode:
                raise PermissionError(13, "잠김")                    # 덮어쓰려고 열지 못함
            return real_open(path, mode, *a, **k)
        with mock.patch("builtins.open", bad_open):
            r = ar._shred(p)
        self.assertEqual(r, "deleted_unwiped")                         # 지우기는 했지만 덮어쓰지 못함
        self.assertFalse(os.path.exists(p))

    def test_partial_write_is_not_reported_as_wiped(self):
        p = _file(self.d, data=b"x" * (3 << 20))                       # 3MB → 1MB 씩 쓰다가 두 번째에서 실패
        import secrets
        calls = {"n": 0}
        real = secrets.token_bytes

        def tb(n):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError(28, "디스크 꽉 참")
            return real(n)
        with mock.patch.object(ar.secrets, "token_bytes", tb):
            r = ar._shred(p)
        self.assertEqual(r, "deleted_unwiped")

    def test_locked_file_left_and_counted(self):
        p = _file(self.d)
        with mock.patch.object(ar.os, "remove", side_effect=PermissionError(13, "다른 프로그램이 사용 중")), \
                mock.patch.object(ar.os, "unlink", side_effect=PermissionError(13, "다른 프로그램이 사용 중")):
            r = ar._shred(p)
        self.assertEqual(r, "left")
        self.assertTrue(os.path.exists(p))

    def test_wipe_dir_reports_counts(self):
        d = tf.make_dir()
        try:
            _file(d, "a.txt")
            _file(d, "b.txt")
            with mock.patch.object(ar.os, "remove", side_effect=PermissionError(13, "잠김")), \
                    mock.patch.object(ar.os, "unlink", side_effect=PermissionError(13, "잠김")):     # 잠기면 rmtree 의 unlink 도 실패
                res = tf.wipe_dir(d)
            self.assertEqual(res["left"], 2)
            self.assertTrue(os.path.isdir(d))                            # 남은 폴더 — 다음 실행 때 다시 정리할 대상
            res = tf.wipe_dir(d)
            self.assertEqual(res["ok"], 2)
            self.assertFalse(os.path.exists(d))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_left_folder_retried_on_next_start(self):
        """정리 실패로 남은 폴더(주인 프로세스는 끝남)는 다음 실행의 cleanup_orphans 가 다시 정리."""
        d = tf.make_dir()
        _file(d)
        with open(os.path.join(d, tf.OWNER), "w") as fh:
            fh.write("999999")                                         # 끝난 프로세스
        with mock.patch.object(ar.os, "remove", side_effect=PermissionError(13, "잠김")), \
                mock.patch.object(ar.os, "unlink", side_effect=PermissionError(13, "잠김")):
            tf.cleanup_orphans()
        self.assertTrue(os.path.isdir(d))
        n = tf.cleanup_orphans()
        self.assertFalse(os.path.exists(d))
        self.assertGreaterEqual(n, 1)


@unittest.skipIf(os.name == "nt", "자식 프로세스 흉내가 POSIX 기준")
class OtherInstanceSafe(unittest.TestCase):
    """④ 다른 PI-Scan 이 쓰는 임시 폴더는 보존, 이번에 끝낸 작업자의 폴더만 정리."""

    def test_only_killed_workers_folders(self):
        # 다른 PI-Scan 흉내: 살아 있는 프로세스가 임시 폴더를 만들고 계속 씀
        code = ("import sys,time; sys.path.insert(0, %r); from pii import tempfiles as tf; d=tf.make_dir(); "
                "open(d+'/쓰는중.txt','w').write('x'); print(d, flush=True); time.sleep(60)") % ROOT
        other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            other_dir = other.stdout.readline().strip()
            # 이번 검사에서 끝낸 작업자 흉내: 끝난 프로세스가 남긴 폴더
            dead = subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, %r); from pii import tempfiles as tf; "
                                     "d=tf.make_dir(); open(d+'/남은것.txt','w').write('x'); print(d)" % ROOT],
                                    stdout=subprocess.PIPE, text=True)
            dead_dir = dead.stdout.readline().strip()
            dead.wait()
            started = time.time() - 5
            from pii.scanner import cleanup_after_kill
            cleanup_after_kill([dead.pid], started)
            self.assertTrue(os.path.isdir(other_dir) and os.path.exists(os.path.join(other_dir, "쓰는중.txt")),
                            "살아 있는 다른 PI-Scan 의 임시 폴더를 지움")
            self.assertFalse(os.path.exists(dead_dir), "끝낸 작업자의 임시 폴더가 남음")
        finally:
            other.kill()
            other.wait()
            shutil.rmtree(other_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
