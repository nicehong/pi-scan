"""D-178: 브라우저 화면(--browser) 서버가 실제로 뜨는지 — D-172 수정 때 run_browser 함수 첫 줄이 지워져
0.5.38~0.5.40 에서 브라우저 화면이 실행 즉시 NameError 로 끝났던 결함의 재발 방지."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class BrowserMode(unittest.TestCase):
    def test_run_browser_defined(self):
        import app
        import inspect
        self.assertTrue(callable(getattr(app, "run_browser", None)))
        self.assertEqual(list(inspect.signature(app.run_browser).parameters), ["port", "open_browser"])

    def test_server_starts_and_serves(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        d = tempfile.mkdtemp()
        env = dict(os.environ, APPDATA=d, PYTHONIOENCODING="utf-8")
        p = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py"), "--browser", "--port", str(port), "--no-open"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True, encoding="utf-8")
        try:
            url = None
            t0 = time.time()
            while time.time() - t0 < 30 and url is None:
                line = p.stdout.readline()
                if not line and p.poll() is not None:
                    break
                if "http://127.0.0.1" in line:
                    url = line[line.index("http://"):].strip()
            self.assertIsNotNone(url, "브라우저 화면 서버가 뜨지 않음: " + (p.stderr.read() if p.poll() is not None else ""))
            with urllib.request.urlopen(url, timeout=10) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("PI-Scan", r.read().decode("utf-8"))
            with self.assertRaises(urllib.error.HTTPError):           # 접속 값 없이는 거절
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10)
        finally:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    unittest.main()
