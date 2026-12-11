"""암호화 보관의 원본 삭제 안전성 (2차 심층 QA ①②, D-123). 합성 자료만.

① 검증이 끝난 직후·원본 삭제 직전에 들어온 취소: 수락했으면 원본을 지우지 않고(압축 파일은 지움),
   삭제 단계에 들어간 뒤에는 거절하고 끝까지 지운다 — 화면에 알린 결과와 실제가 같아야 한다.
② 검증 뒤 원본이 바뀌거나 다른 파일로 바뀌면 지우지 않고, 암호 압축 파일(바뀌기 전 내용)은 남긴다.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["PISCAN_ENABLE_ENCRYPT"] = "1"   # 암호화 보관 코드 시험 — 배포본에서는 꺼짐 (D-176)

PW = "Secret#2026"


class _Base(unittest.TestCase):
    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.appdata
        os.environ["XDG_DATA_HOME"] = self.appdata
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.appdata, ignore_errors=True)

    def _w(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def zips(self):
        return sorted(n for n in os.listdir(self.tmp) if n.endswith(".zip"))

    def zip_text(self, zname, arc):
        import pyzipper
        with pyzipper.AESZipFile(os.path.join(self.tmp, zname)) as z:
            z.setpassword(PW.encode())
            return z.read(arc).decode("utf-8")

    def after_verify(self, hook):
        """검증(압축 파일을 다시 열어 읽기)이 끝난 바로 그 순간 hook() 을 부른다 = 검증 완료 직후·원본 삭제 직전."""
        import pyzipper
        real_exit = pyzipper.AESZipFile.__exit__

        def exit_(zf, *a):
            r = real_exit(zf, *a)
            if getattr(zf, "mode", "") == "r":
                hook()
            return r
        return mock.patch.object(pyzipper.AESZipFile, "__exit__", exit_)


class CancelAtBoundary(_Base):
    """① 취소와 삭제 단계 진입이 겹칠 때."""

    def test_engine_cancel_right_after_verify_keeps_originals(self):
        from pii import actions as A
        for bundle in (False, True):
            with self.subTest(bundle=bundle):
                a = self._w(f"가{bundle}.txt", "연락처 010-5234-5678\n" * 500)
                b = self._w(f"나{bundle}.txt", "연락처 010-2222-3333\n")
                flag = {"on": False}
                with self.after_verify(lambda: flag.update(on=True)):
                    res = A.encrypt_files([a, b], PW, bundle, cancel=lambda: flag["on"])
                self.assertTrue(os.path.exists(a) and os.path.exists(b), "취소했는데 원본이 지워짐")
                self.assertTrue(all(r.get("cancelled") for r in res), res)
                self.assertEqual(self.zips(), [])                       # 만든 압축 파일은 지움

    def _api_job(self, paths, bundle, when):
        """화면 경로(start_encrypt·cancel_encrypt)로: when='boundary' 면 검증 직후, 'wipe' 면 원본 삭제를 시작한 뒤 취소를 누름."""
        import app
        api = app.Api("browser")
        from pii.settings import defaults
        s = defaults()
        s["workers"] = 1
        api._scanner.start([self.tmp], s)
        api._scanner.wait()
        idx = [f["index"] for f in api._scanner.files if f["path"] in paths]
        answers = []

        def press():
            if not answers:
                answers.append(api.cancel_encrypt())
        from pii import actions as A
        real_wipe = A.wipe_file

        def wipe(p, *a, **k):
            if when == "wipe":
                press()
            return real_wipe(p, *a, **k)
        with self.after_verify(press if when == "boundary" else (lambda: None)), mock.patch.object(A, "wipe_file", wipe):
            st = api.start_encrypt(idx, PW, bundle, "")
            self.assertTrue(st.get("started"), st)
            for _ in range(400):
                if not api.get_encrypt_status()["running"]:
                    break
                time.sleep(0.05)
        return answers[0], api.get_encrypt_status()["result"]

    def test_api_cancel_accepted_means_originals_kept(self):
        for bundle in (False, True):
            with self.subTest(bundle=bundle):
                a = self._w(f"다{bundle}.txt", "성명: 홍길동 연락처 010-5234-5678\n")
                b = self._w(f"라{bundle}.txt", "성명: 김철수 연락처 010-2222-3333\n")
                ans, res = self._api_job([a, b], bundle, "boundary")
                self.assertTrue(ans.get("ok"), ans)                     # 검증 단계라 수락
                self.assertTrue(os.path.exists(a) and os.path.exists(b), "취소를 수락했는데 원본이 지워짐")
                self.assertEqual(self.zips(), [])
                for x in res["results"]:
                    self.assertFalse(x["ok"])
                for p in (a, b):
                    os.remove(p)

    def test_api_cancel_refused_during_wipe_finishes_wipe(self):
        for bundle in (False, True):
            with self.subTest(bundle=bundle):
                a = self._w(f"마{bundle}.txt", "성명: 홍길동 연락처 010-5234-5678\n")
                ans, res = self._api_job([a], bundle, "wipe")
                self.assertFalse(ans.get("ok"), ans)                    # 삭제 단계 — 거절
                self.assertIn("취소할 수 없습니다", ans.get("error", ""))
                self.assertFalse(os.path.exists(a))                     # 거절했으니 끝까지 지움
                self.assertTrue(res["results"][0]["ok"], res)
                self.assertEqual(len(self.zips()), 1)
                for z in self.zips():
                    os.remove(os.path.join(self.tmp, z))


class OriginalChangedAfterVerify(_Base):
    """② 검증이 끝난 뒤 원본이 바뀌면 지우지 않는다."""

    def run_with_change(self, change, bundle=False):
        from pii import actions as A
        a = self._w("명단.txt", "성명: 홍길동 연락처 010-5234-5678\n" * 50)
        b = self._w("메모.txt", "연락처 010-2222-3333\n")
        done = {"n": 0}

        def hook():
            if done["n"] == 0:
                done["n"] = 1
                change(a)
        with self.after_verify(hook):
            res = A.encrypt_files([a, b], PW, bundle)
        return a, b, {os.path.basename(r["path"]): r for r in res}

    def test_content_changed(self):
        def change(p):
            with open(p, "a", encoding="utf-8") as fh:
                fh.write("검증 뒤 덧붙인 줄\n")                         # 크기·내용이 바뀜
        a, b, res = self.run_with_change(change)
        self.assertTrue(os.path.exists(a), "바뀐 원본을 지움")
        self.assertIn("검증 뒤 덧붙인 줄", open(a, encoding="utf-8").read())
        self.assertFalse(res["명단.txt"]["ok"])
        self.assertIn("바뀌", res["명단.txt"]["error"])
        z = res["명단.txt"]["zip"]
        self.assertNotIn("검증 뒤 덧붙인 줄", self.zip_text(os.path.basename(z), "명단.txt"))   # 압축 파일엔 바뀌기 전 내용
        self.assertTrue(os.path.exists(z))
        self.assertTrue(res["메모.txt"]["ok"])                           # 다른 파일은 그대로 처리
        self.assertFalse(os.path.exists(b))

    def test_same_size_content_changed(self):
        def change(p):
            data = open(p, "rb").read()
            st = os.stat(p)
            with open(p, "r+b") as fh:
                fh.write(data[:5].replace(b"\xec", b"\xed"))             # 크기는 같고 내용만 다름
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))            # 수정 시각까지 되돌림 — 내용 지문으로 잡아야 함
        a, _, res = self.run_with_change(change)
        self.assertTrue(os.path.exists(a), "내용이 바뀐 원본을 지움")
        self.assertFalse(res["명단.txt"]["ok"])

    def test_replaced_by_other_file(self):
        def change(p):
            other = p + ".new"
            with open(other, "w", encoding="utf-8") as fh:
                fh.write("다른 파일로 바뀜\n")
            os.replace(other, p)                                         # 같은 이름의 다른 파일로 교체
        for bundle in (False, True):
            with self.subTest(bundle=bundle):
                a, b, res = self.run_with_change(change, bundle)
                self.assertTrue(os.path.exists(a), "교체된 파일을 지움")
                self.assertEqual(open(a, encoding="utf-8").read(), "다른 파일로 바뀜\n")
                self.assertFalse(res["명단.txt"]["ok"])
                self.assertIn("성명: 홍길동", self.zip_text(os.path.basename(res["명단.txt"]["zip"]), "명단.txt"))
                for p in (a, b):
                    if os.path.exists(p):
                        os.remove(p)
                for z in self.zips():
                    os.remove(os.path.join(self.tmp, z))


if __name__ == "__main__":
    unittest.main()
