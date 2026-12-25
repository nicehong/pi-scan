"""7-Zip 이 압축을 푸는 동안의 [중지]와 강제 종료 (D-254): 7-Zip 이 혼자 남아 원본을 임시 폴더에 계속 풀던 것. 값은 합성."""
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
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings, tempfiles  # noqa: E402
from pii.extractors import sevenzip  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from test_broken_inner import Base  # noqa: E402
from test_rar import HAVE_7Z, TXT  # noqa: E402

# 진짜 7-Zip 대신 도는 프로그램: 목록은 바로 주고, 푸는 것은 파일 하나를 쓴 뒤 1분 동안 끝나지 않는다
FAKE = '''#!{py}
import os, sys, time
if sys.argv[1] == "l":
    sys.stdout.write("Path = 명부.csv\\nSize = 9\\nPacked Size = 9\\nAttributes = A\\nEncrypted = -\\n\\n")
else:
    out = next(a[2:] for a in sys.argv if a.startswith("-o"))
    os.makedirs(out)
    n = 0
    end = time.time() + 60
    while time.time() < end:
        n += 1
        with open(os.path.join(out, "원본%d.csv" % n), "w") as fh:
            fh.write("x" * 100)
        time.sleep(0.05)
'''


def wait_for(what, sec=60):
    end = time.time() + sec
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(0.05)
    raise AssertionError("기다리던 일이 일어나지 않음")


@unittest.skipIf(os.name == "nt", "7-Zip 을 다른 프로그램으로 바꿔치기할 수 없는 곳")
class StopTest(Base):
    def setUp(self):
        super().setUp()
        tmp, bin_ = self.path("tmp"), self.path("bin")
        os.makedirs(tmp)
        self.put(bin_, {"7z": FAKE.format(py=sys.executable).encode("utf-8")})
        os.chmod(os.path.join(bin_, "7z"), stat.S_IRWXU)
        env = mock.patch.dict(os.environ, {"PATH": bin_ + os.pathsep + os.environ["PATH"], "TMPDIR": tmp, "PYTHONIOENCODING": "utf-8"})      # 작업자도 같은 값을 씀
        env.start()
        self.addCleanup(env.stop)
        old = tempfile.tempdir
        self.addCleanup(setattr, tempfile, "tempdir", old)
        tempfile.tempdir = None
        self.tmp = tmp

    def folders(self):
        return [os.path.join(self.tmp, n) for n in os.listdir(self.tmp) if n.startswith(tempfiles.PREFIX)]

    def writing(self):
        """7-Zip 이 풀고 있는 임시 폴더와 그 프로세스 번호"""
        for d in self.folders():
            pid = tempfiles._marked(d, tempfiles.CHILD)[0]
            if pid and os.path.isfile(os.path.join(d, "x", "원본3.csv")):
                return d, pid

    def check(self, workers):
        pick = self.path("고른폴더")
        self.put(pick, {"묶음.7z": b"7z\xbc\xaf\x27\x1c" + bytes(26), "가.csv": TXT, "나.csv": TXT})
        sc = Scanner()
        sc.start([pick], dict(settings.defaults(), workers=workers, reuse_unchanged=False))
        self.addCleanup(sc.cancel)
        _, pid = wait_for(self.writing)
        t = time.time()
        sc.cancel()
        sc.wait(30)
        self.assertLess(time.time() - t, 8)
        self.assertEqual((sc.state, self.folders()), ("cancelled", []))
        self.assertFalse(tempfiles.pid_alive(pid))
        self.assertNotIn("묶음.7z", [f["name"] for f in sc.files])                # 끝까지 읽지 못한 파일은 결과에 넣지 않음

    def test_one_worker(self):
        self.check(1)

    def test_several_workers(self):
        self.check(2)

    def test_program_was_killed(self):
        """프로그램이 강제로 꺼져 7-Zip 만 남아 있으면, 다음에 켤 때 그 7-Zip 부터 끝내고 지운다"""
        self.put(self.d, {"묶음.7z": b"7z\xbc\xaf\x27\x1c" + bytes(26)})
        code = f"import sys; sys.path[:0] = [{ROOT!r}]\nfrom pii.extractors import sevenzip\nfrom pii.settings import defaults\nlist(sevenzip.extract_7z(sys.argv[1], dict(defaults(), _exceptions={{}})))"
        main = subprocess.Popen([sys.executable, "-c", code, self.path("묶음.7z")])
        try:
            d, pid = wait_for(self.writing)
        finally:
            main.kill()
            main.wait()
        self.assertTrue(tempfiles.pid_alive(pid))
        self.assertEqual(tempfiles.cleanup_orphans(), 1)
        self.assertEqual((self.folders(), tempfiles.pid_alive(pid)), ([], False))


class BoundTest(Base):
    """Windows: 7-Zip 을 부른 프로세스가 어떻게 끝나든 7-Zip 도 함께 끝난다"""
    @unittest.skipUnless(os.name == "nt", "Windows 에서만")
    def test_child_ends_with_us(self):
        code = (f"import subprocess, sys, time; sys.path[:0] = [{ROOT!r}]\nfrom pii.extractors import sevenzip\n"
                "p = sevenzip._launch([sys.executable, '-c', 'import time; time.sleep(60)'])\nprint(p.pid, flush=True)\ntime.sleep(60)")
        main = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
        try:
            pid = int(main.stdout.readline())
            self.assertTrue(tempfiles.pid_alive(pid))
        finally:
            main.kill()
            main.communicate()
        wait_for(lambda: not tempfiles.pid_alive(pid), 10)

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_nothing_starts_after_stop(self):
        """[중지]한 뒤에는 안의 7z 를 새로 풀지 않는다"""
        p = self.seven("a.7z", {"명부.csv": TXT})
        s = dict(settings.defaults(), _exceptions={}, _stop=lambda: True)
        with mock.patch.object(sevenzip.subprocess, "Popen", side_effect=AssertionError("불러서는 안 됨")):
            self.assertEqual(list(sevenzip.extract_7z(p, s)), [])


if __name__ == "__main__":
    unittest.main()
