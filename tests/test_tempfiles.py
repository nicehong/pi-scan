"""강제 종료 등으로 남은 임시 폴더(압축·첨부에서 꺼낸 원본) 지우기 (D-103). 합성 자료만."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii import tempfiles as tf  # noqa: E402
from pii.extractors import archive, sevenzip  # noqa: E402
from pii.extractors.base import to_extended  # noqa: E402

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def _join(target, link):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        os.symlink(target, link, target_is_directory=True)


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class TempCleanup(unittest.TestCase):
    def _make(self, owner):
        d = tempfile.mkdtemp(prefix=tf.PREFIX)
        with open(os.path.join(d, "m1.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-5234-5678")
        if owner is not None:
            with open(os.path.join(d, tf.OWNER), "w") as fh:
                fh.write(str(owner))
        return d

    def test_orphan_removed_live_kept(self):
        dead = self._make(_dead_pid())                 # 주인이 끝남 → 지움
        mine = self._make(os.getpid())                 # 지금 프로세스 → 남김
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        other = self._make(live.pid)                   # 살아 있는 다른 프로세스 → 남김
        try:
            tf.cleanup_orphans()
            self.assertFalse(os.path.exists(dead))
            self.assertTrue(os.path.exists(mine))
            self.assertTrue(os.path.exists(other))
        finally:
            live.kill()
            live.wait()
            tf.wipe_dir(mine)
            tf.wipe_dir(other)

    def test_old_version_folder_needs_age(self):
        d = self._make(None)                           # 예전 판(주인 표시 없음): 1시간 지난 것만
        try:
            tf.cleanup_orphans()
            self.assertTrue(os.path.exists(d))
            tf.cleanup_orphans(now=time.time() + tf.OLD_GRACE + 10)
            self.assertFalse(os.path.exists(d))
        finally:
            if os.path.exists(d):
                tf.wipe_dir(d)

    def test_make_dir_has_owner(self):
        d = tf.make_dir()
        try:
            self.assertEqual(tf._owner(d), (os.getpid(), tf.started(os.getpid())))
            self.assertTrue(tf.started(os.getpid()))
        finally:
            tf.wipe_dir(d)

    def test_killed_before_owner_file(self):
        """폴더를 만든 직후(.owner 를 적기 전) [중지]로 끝난 작업자의 폴더도 이름으로 주인을 알아 정리 (D-199)"""
        dead, other = _dead_pid(), os.getpid()
        a = tempfile.mkdtemp(prefix=f"{tf.PREFIX}p{dead}-")
        b = tempfile.mkdtemp(prefix=f"{tf.PREFIX}p{other}-")
        open(os.path.join(a, tf.OWNER), "w").close()        # 파일만 생기고 번호는 못 적은 경우
        try:
            self.assertTrue(tf.is_own(a) and tf.is_own(b))
            tf.cleanup_owned([dead])
            self.assertFalse(os.path.exists(a))
            self.assertTrue(os.path.exists(b))              # 다른 프로세스의 폴더는 건드리지 않음
        finally:
            for d in (a, b):
                if os.path.exists(d):
                    tf.wipe_dir(d)


    def test_reused_number_is_not_the_owner(self):
        """주인이 끝난 뒤 그 번호를 다른 프로그램이 쓰고 있어도 남은 폴더를 정리한다 — 번호만 보면 영영 남았음 (D-254)"""
        live = subprocess.Popen(SLEEP)
        try:
            old = self._make(f"{live.pid} 12345")                       # 같은 번호, 다른 때 시작
            now = self._make(f"{live.pid} {tf.started(live.pid)}")      # 지금 그 프로세스의 폴더
            tf.cleanup_orphans()
            self.assertEqual((os.path.exists(old), os.path.exists(now)), (False, True))
            tf.cleanup_owned([live.pid])                                 # 아직 살아 있으면 건드리지 않음
            self.assertTrue(os.path.exists(now))
        finally:
            live.kill()
            live.wait()
        tf.cleanup_owned([live.pid])
        self.assertFalse(os.path.exists(now))


class NotOurs(unittest.TestCase):
    """이름만 우리 임시 폴더 같은 것 (D-262)"""
    def setUp(self):
        self.box = os.path.realpath(tempfile.mkdtemp())
        self.keep = os.path.join(self.box, "바깥", "명부.csv")
        os.makedirs(os.path.dirname(self.keep))
        with open(self.keep, "w", encoding="utf-8") as fh:
            fh.write("연락처 010-5234-5678")
        self.temp = os.path.join(self.box, "temp")
        os.mkdir(self.temp)
        m = mock.patch.object(tf.tempfile, "gettempdir", lambda: self.temp)
        m.start()
        self.addCleanup(m.stop)

    def test_link_is_not_followed(self):
        """바깥 폴더로 이어진 링크·연결 폴더를 따라가 그 안의 파일을 덮어써 지웠다"""
        dead = _dead_pid()
        links = [os.path.join(self.temp, n) for n in (f"piscan_p{dead}-abc", "piscan_x")]
        try:
            for p in links:
                _join(os.path.dirname(self.keep), p)
        except (OSError, ImportError, NotImplementedError):          # Wine 은 연결 폴더를 만들지 못함
            self.skipTest("링크를 만들 수 없는 곳")
        try:
            later = time.time() + tf.OLD_GRACE + 10
            self.assertEqual((tf.cleanup_orphans(now=later), tf.cleanup_owned([dead])["dirs"]), (0, 0))
            self.assertEqual(tf.wipe_dir(links[0]), {"ok": 0, "unwiped": 0, "left": 0})
            with open(self.keep, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "연락처 010-5234-5678")
        finally:
            for p in links:
                (os.rmdir if os.name == "nt" else os.unlink)(p)      # 이어진 곳은 두고 연결만 뗌

    @unittest.skipIf(os.name == "nt", "Windows 의 임시 폴더는 사용자마다 따로 있음")
    def test_folder_of_another_user(self):
        """여러 사람이 함께 쓰는 임시 폴더(/tmp)에서 남이 만든 폴더는 건드리지 않는다"""
        d = os.path.join(self.temp, f"piscan_p{_dead_pid()}-abc")
        os.rename(os.path.dirname(self.keep), d)
        with mock.patch.object(tf.os, "getuid", lambda: os.stat(d).st_uid + 1):
            with mock.patch.object(tf, "_uid_at", lambda base: -1):
                self.assertEqual(tf.cleanup_orphans(), 0)
            self.assertEqual(os.listdir(d), ["명부.csv"])
            self.assertEqual(tf.cleanup_orphans(), 1)                # 파일 서버가 사용자 번호를 바꿔 적는 곳 — 우리가 만들어도 그 번호가 된다


class LeftBehind(unittest.TestCase):
    """작업자가 끝나도 7-Zip 은 남아 원본을 계속 풀던 것, 한 번에 지워지지 않는 폴더 (D-254)"""
    def folder(self):
        d = tf.make_dir()
        self.addCleanup(tf.wipe_dir, d)
        os.makedirs(os.path.join(d, "x", "자료"))
        with open(os.path.join(d, "x", "자료", "명부.csv"), "wb") as fh:
            fh.write(b"0" * 100)
        return d

    def running_7z(self, name="7z.exe"):
        """오래 도는 7-Zip 대신 쓰는 프로그램"""
        p = sevenzip._launch(SLEEP)
        self.addCleanup(p.communicate)
        self.addCleanup(sevenzip._kill_tree, p)
        m = mock.patch.object(tf, "_program", lambda pid: name)
        m.start()
        self.addCleanup(m.stop)
        return p

    def test_program_still_writing_there_is_stopped(self):
        d, p = self.folder(), self.running_7z()
        tf.set_child(d, p.pid)
        tf.wipe_dir(d)
        self.assertIsNotNone(p.poll())
        self.assertFalse(os.path.exists(d))

    def test_same_number_other_program_is_left_alone(self):
        d, p = self.folder(), self.running_7z()
        for text in (f"{p.pid} 12345", f"{p.pid}", "", "x"):             # 다른 때 시작했거나 시작한 때를 모르면 끝내지 않음
            tf._mark(d, tf.CHILD, text)
            self.assertFalse(tf.stop_child(d))
        self.assertIsNone(p.poll())

    def test_other_program_is_not_stopped(self):
        """표시 파일에 번호와 시작한 때가 맞게 적혀 있어도 7-Zip 이 아니면 끝내지 않는다 (D-262)"""
        real = tf._program
        d, p = self.folder(), self.running_7z()
        tf.set_child(d, p.pid)
        for name in ("python3", "7zFM.exe", "", None):
            with mock.patch.object(tf, "_program", real if name is None else lambda pid: name):       # None: 진짜 이름(파이썬)
                self.assertFalse(tf.stop_child(d), name)
        self.assertIsNone(p.poll())
        for name in ("7z", "7zz", "7zzs", "7z.exe", "7ZA.EXE"):
            self.assertTrue(tf._SEVEN.fullmatch(name), name)

    def test_our_7z_is_known(self):
        try:
            exe = sevenzip.find_7z()
        except sevenzip.CannotScan as e:
            self.skipTest(str(e))
        p = sevenzip._launch([exe, "b", "-mmt1"])                          # 속도 재기 — 몇 초 동안 돈다
        try:
            end = time.time() + 5
            while tf._program(p.pid) == tf._program(os.getpid()) and time.time() < end:      # 막 띄운 순간에는 아직 우리 이름이다
                time.sleep(0.01)
            self.assertRegex(tf._program(p.pid), r"(?i)^7zz?(\.exe)?$")
        finally:
            sevenzip._kill_tree(p)
            p.communicate()

    def test_read_only_folder(self):
        """압축에 든 읽기 전용 폴더는 속성까지 풀려, 안의 파일을 지울 수 없었음"""
        d = self.folder()
        for sub in (("x", "자료"), ("x",)):
            os.chmod(os.path.join(d, *sub), stat.S_IREAD | stat.S_IEXEC)
        self.assertEqual(tf.wipe_dir(d)["left"], 0)
        self.assertFalse(os.path.exists(d))

    def test_very_long_path(self):
        d = self.folder()
        deep = to_extended(os.path.join(d, "x", *["아주긴폴더이름" * 6] * 7))
        os.makedirs(deep)
        with open(os.path.join(deep, "명부.csv"), "wb") as fh:
            fh.write(b"0" * 100)
        self.assertEqual(tf.wipe_dir(d), {"ok": 2, "unwiped": 0, "left": 0})
        self.assertFalse(os.path.exists(d))

    def test_tried_again_when_scan_ends(self):
        d, shred = self.folder(), archive._shred
        with mock.patch.object(archive, "_shred", lambda p: "left"):      # 보안 프로그램 등이 잠깐 붙잡고 있음
            self.assertEqual(tf.wipe_dir(d)["left"], 1)
        self.assertTrue(os.path.exists(d))
        tf.retry_left()
        self.assertFalse(os.path.exists(d))
        d, tries = self.folder(), []

        def second_time(p):
            tries.append(p)
            return "left" if len(tries) < 2 else shred(p)
        with mock.patch.object(archive, "_shred", second_time):
            self.assertEqual(tf.wipe_dir(d, wait=5)["left"], 0)           # 기다려 다시 해 보면 그 자리에서 지워짐
        self.assertFalse(os.path.exists(d))


if __name__ == "__main__":
    unittest.main()
