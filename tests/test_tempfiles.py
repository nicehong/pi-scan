"""강제 종료 등으로 남은 임시 폴더(압축·첨부에서 꺼낸 원본) 지우기 (D-103). 합성 자료만."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii import tempfiles as tf  # noqa: E402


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
            with open(os.path.join(d, tf.OWNER)) as fh:
                self.assertEqual(int(fh.read()), os.getpid())
        finally:
            tf.wipe_dir(d)


if __name__ == "__main__":
    unittest.main()
