"""개인정보 관련 로컬 파일 권한과 비밀키 동시 생성 (2차 심층 QA ⑤, D-123). 합성 자료만.

리눅스(POSIX): umask 022 에서도 데이터 폴더 700, 비밀키(local.key)·조치 기록(actions.json)·설정 600 — 만드는 순간부터.
이미 있던 파일도 실행 때 바로잡는다. 처음 실행을 여러 개 동시에 해도 비밀키(HMAC)는 하나로 같다.
Windows 는 사용자 프로필(%APPDATA%) 권한을 따른다(chmod 로 접근 권한을 바꿀 수 없음) — 이 시험은 POSIX 에서만.
"""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


@unittest.skipIf(os.name == "nt", "POSIX 권한 시험")
class PrivateModes(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.old = (os.environ.get("APPDATA"), os.umask(0o022))
        os.environ["APPDATA"] = self.base

    def tearDown(self):
        os.umask(self.old[1])
        if self.old[0] is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self.old[0]
        shutil.rmtree(self.base, ignore_errors=True)

    def test_new_install_modes(self):
        from pii import actions as A
        from pii import settings as cfg
        A.local_key()
        A.save(A._empty())
        cfg.save(cfg.defaults())
        d = cfg.data_dir()
        self.assertEqual(mode(d), 0o700)
        for n in ("local.key", "actions.json", "settings.json"):
            self.assertEqual(mode(os.path.join(d, n)), 0o600, n)

    def test_existing_files_fixed_on_start(self):
        from pii import settings as cfg
        d = cfg.data_dir()
        os.makedirs(d, mode=0o755)
        os.chmod(d, 0o755)
        for n in ("local.key", "actions.json"):
            with open(os.path.join(d, n), "wb") as fh:
                fh.write(os.urandom(32))
            os.chmod(os.path.join(d, n), 0o644)                       # 전 판이 만든 파일
        cfg.secure_data_dir()
        self.assertEqual(mode(d), 0o700)
        for n in ("local.key", "actions.json"):
            self.assertEqual(mode(os.path.join(d, n)), 0o600, n)

    def test_concurrent_first_run_same_key(self):
        go = os.path.join(self.base, "go")
        code = ("import os,sys,time; sys.path.insert(0, %r)\n"
                "while not os.path.exists(%r): time.sleep(0.001)\n"
                "import secrets; _tb = secrets.token_bytes\n"
                "secrets.token_bytes = lambda n: (time.sleep(0.2), _tb(n))[1]\n"     # 겹치는 틈을 일부러 넓힘(결함 재현)
                "from pii import actions as A; print(A.local_key().hex())") % (ROOT, go)
        env = dict(os.environ, APPDATA=self.base)
        procs = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=env) for _ in range(8)]
        time.sleep(1.0)                                                # 모두 import 를 마치고 기다리게
        open(go, "w").close()
        keys = {p.communicate(timeout=60)[0].strip() for p in procs}
        from pii import actions as A
        self.assertEqual(len(keys), 1, "처음 실행이 겹쳐 비밀키가 여러 개 만들어짐")
        self.assertEqual(keys, {A.local_key().hex()})                   # 파일에 남은 키와 같음


if __name__ == "__main__":
    unittest.main()
