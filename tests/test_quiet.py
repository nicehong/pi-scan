"""보조 프로그램을 부를 때 명령 창이 뜨지 않는지 (D-205)."""
import inspect
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pii import quiet  # noqa: E402


class QuietTest(unittest.TestCase):
    def _popen(self):
        class P:
            def __init__(self, args, *a, creationflags=0, **k):
                self.flags = creationflags
        quiet.install(P)
        quiet.install(P)                      # 두 번 걸어도 한 번만
        return P

    def test_default_is_no_window(self):
        P = self._popen()
        self.assertEqual(P(["x"]).flags, quiet.NO_WINDOW)
        self.assertEqual(P(["x"], creationflags=0x200).flags, 0x200 | quiet.NO_WINDOW)
        self.assertEqual(P(["x"], creationflags=quiet.NO_WINDOW).flags, quiet.NO_WINDOW)

    def test_caller_choice_kept(self):
        P = self._popen()
        for f in (0x10, 0x08):                # CREATE_NEW_CONSOLE, DETACHED_PROCESS
            self.assertEqual(P(["x"], creationflags=f).flags, f)

    def test_flag_position_matches_python(self):
        names = list(inspect.signature(subprocess.Popen.__init__).parameters)
        if "creationflags" in names:          # 이미 바꿔 둔 Popen 이면 이름이 없음
            self.assertEqual(names.index("creationflags") - 1, quiet._FLAGS_POS)

    def test_not_installed_elsewhere(self):
        if os.name != "nt":
            self.assertFalse(getattr(subprocess.Popen, "_piscan_quiet", False))

    @unittest.skipUnless(os.name == "nt", "Windows 만")
    def test_windowless_parent_opens_no_console(self):
        """창 없는 프로그램(pythonw) → 라이브러리처럼 창 숨김 없이 부른 명령에 창이 없음."""
        import tempfile
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ask = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.txt")
            code = (f"import sys, subprocess; sys.path.insert(0, {root!r}); import pii\n"
                    f"r = subprocess.check_output([{sys.executable!r}, '-c', {ask!r}], stdin=subprocess.DEVNULL, text=True)\n"
                    f"open({out!r}, 'w').write(str(getattr(subprocess.Popen, '_piscan_quiet', False)) + ' ' + r.strip())\n")
            pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            if not os.path.exists(pyw):
                self.skipTest("pythonw 없음")
            subprocess.run([pyw, "-c", code], timeout=60, creationflags=0x08)          # 콘솔 없이 시작
            with open(out) as fh:
                self.assertEqual(fh.read(), "True 0")


if __name__ == "__main__":
    unittest.main()
