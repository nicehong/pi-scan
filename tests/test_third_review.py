"""3차 검토 1단계 결함 (D-126). 합성 자료만.

B-2 '개인정보 맞음' 확인을 해제하면 그 파일을 다시 검사하고(의심만 있던 파일은 '확인 필요'로), 지난 결과 보관에도 반영
B-3 암호화 진행 알림이 '몇 배 작업량'인지 알려 화면이 원본 크기로 바르게 나눔 (D-123 에서 4배로 바뀐 뒤 화면은 3으로 나눴음)
B-4 압축 안의 7z(a.zip › b.7z › 문서.txt)에서 [검출 값 보기]가 원래 값을 찾음 — 7z 해제 함수의 변수 덮어쓰기
B-5 명령줄: --types 오타·--workers 0·-o 잘못된 형식/없는 폴더는 검사 전에 종료 코드 2, 폴더 이름의 점을 확장자로 오인하지 않음
B-6 앱 도움말·개인정보 처리 방식 문구가 지금 동작과 맞음
S-3 새 버전 알림 상태 파일도 600 (POSIX)
"""
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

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


class OkUndoRescans(_AppData):
    """B-2"""

    def test_remove_ok_file_rescans_and_saves(self):
        import app
        from pii import session_store
        from pii.settings import defaults
        with open(os.path.join(self.d, "메모.txt"), "w", encoding="utf-8") as fh:
            fh.write("회의 참석: 박서연 대리\n")                              # 합성 이름 → '의심'만
        api = app.Api("browser")
        s = defaults()
        s.update(workers=1, keep_last_result=True)
        api.start_scan([self.d], s)
        api._scanner.wait(60)
        f = api._scanner.files[0]
        self.assertEqual(f["status"], "need_check", f)
        r = api.confirm_finding(f["index"], 0, "file", "시험")
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(api._scanner.files[0]["status"], "detected")
        from pii import actions as A
        sha = A.load()["ok_files"][0]["sha"]
        r = api.remove_exception("ok_files", sha)
        self.assertEqual(api._scanner.files[0]["status"], "need_check", "해제했는데 다시 검사하지 않음")
        self.assertEqual(r["summary"]["ok_total"], 0)
        self.assertEqual(r.get("rescanned"), 1)
        api._flush_save()
        snap = session_store.load()
        self.assertEqual(snap["files"][0]["status"], "need_check", "해제가 지난 결과 보관에 남지 않음")


class EncryptProgressSteps(_AppData):
    """B-3"""

    def test_steps_reported(self):
        from pii import actions as A
        p = os.path.join(self.d, "명단.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("연락처 010-5234-5678\n" * 1000)
        size = os.path.getsize(p)
        seen = []
        A.encrypt_files([p], "Secret#2026", False, progress=seen.append)
        last = seen[-1]
        self.assertIn("steps", last)
        self.assertEqual(last["total"], last["steps"] * size)                # 화면은 total/steps = 원본 크기
        js = open(os.path.join(ROOT, "ui", "app.js"), encoding="utf-8").read()
        self.assertNotIn("i.total / 3", js)


@unittest.skipUnless(shutil.which("7z") or shutil.which("7zz") or os.name == "nt", "7-Zip 없음")
class NestedSevenZipReveal(_AppData):
    """B-4"""

    def test_zip_in_zip_7z_reveal(self):
        from pii.scanner import Scanner
        from pii.settings import defaults
        inner_dir = os.path.join(self.d, "in")
        os.makedirs(inner_dir)
        for i, ph in enumerate(("010-5234-5678", "010-2222-3333")):
            with open(os.path.join(inner_dir, f"문서{i}.txt"), "w", encoding="utf-8") as fh:
                fh.write(f"줄 하나\n담당 연락처 {ph}\n")
        seven = shutil.which("7z") or shutil.which("7zz")
        b7 = os.path.join(self.d, "b.7z")
        subprocess.run([seven, "a", "-bd", "-y", b7, os.path.join(inner_dir, "*")], check=True, capture_output=True)
        src = os.path.join(self.d, "src")
        os.makedirs(src)
        with zipfile.ZipFile(os.path.join(src, "a.zip"), "w") as z:
            z.write(b7, "b.7z")
            z.writestr("앞.txt", "연락처 010-9876-5432\n")
        sc = Scanner()
        s = defaults()
        s["workers"] = 1
        sc.start([src], s)
        sc.wait(120)
        f = sc.files[0]
        self.assertEqual(f["total"], 3, [x["location"] for x in f["findings"]])
        for seq, x in enumerate(f["findings"]):
            r = sc.reveal(f["index"], seq)
            self.assertTrue(r.get("ok"), (x["location"], r))
            self.assertTrue(r["value"].startswith("010-"), r)
        # 7z 안의 두 문서는 서로 다른 파일 — '같은 줄의 다른 검출'로 묶이면 안 됨(결합 식별 판단이 틀어짐)
        items = sc.get_findings(f["index"], limit=10)["items"]
        for x in items:
            others = [o["location"] for o in x["same_record"]]
            self.assertEqual(others, [], f"{x['location']} 에 다른 파일의 검출이 같은 줄로 붙음: {others}")

    def test_owner_mark_kept_until_folder_removed(self):
        """정리 반복문이 주인 표시(.owner)를 덮어쓰지 않음 — 7z·zip·메일 꺼내기 모두."""
        import re
        src = open(os.path.join(ROOT, "pii", "extractors", "sevenzip.py"), encoding="utf-8").read()
        m = re.search(r"for dirpath, _, \w+ in os\.walk\(tmpdir\):.*\n(.*\n){1,4}", src)
        self.assertIsNotNone(m, "7z 정리 반복문을 찾지 못함")             # zip·메일은 꺼낸 파일마다 지우고 폴더째 지움(반복문 없음)
        self.assertIn("OWNER", m.group(0), "7z 정리 반복문이 주인 표시까지 덮어씀")


def cli(*args, appdata):
    env = dict(os.environ, APPDATA=appdata, PYTHONUTF8="1")
    return subprocess.run([sys.executable, os.path.join(ROOT, "cli.py"), "-q", *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=ROOT, timeout=300)


class CliChecks(_AppData):
    """B-5"""

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.d, "명단.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-5234-5678\n")

    def test_bad_types(self):
        r = cli(self.d, "--types", "mboile", appdata=self.appdata)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)          # 전에는 아무것도 검사하지 않고 0(없음)
        self.assertIn("mobile", r.stderr)                               # 쓸 수 있는 항목을 안내
        r = cli(self.d, "--types", "mobile,rrnn", appdata=self.appdata)
        self.assertEqual(r.returncode, 2)

    def test_workers_zero(self):
        r = cli(self.d, "--workers", "0", appdata=self.appdata)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_output_checked_before_scan(self):
        for bad in (os.path.join(self.appdata, "r.txt"), os.path.join(self.appdata, "없는폴더", "r.xlsx")):
            t = time.time()
            r = cli(self.d, "-o", bad, appdata=self.appdata)
            self.assertEqual(r.returncode, 2, (bad, r.stdout, r.stderr))
            self.assertNotIn("검사 완료", r.stdout)                      # 검사하기 전에 막음

    def test_dotted_folder_without_extension(self):
        from pii.exporter import check_export_path
        d = os.path.join(self.appdata, "v1.0")
        os.makedirs(d)
        with self.assertRaises(ValueError):                             # 'v1.0/result' 의 '0/result' 를 형식으로 보지 않음
            check_export_path(os.path.join(d, "result"))
        self.assertEqual(check_export_path(os.path.join(d, "result"), "csv")[0], os.path.join(d, "result.csv"))

    def test_formats_save(self):
        for ext in ("csv", "json", "pdf", "xlsx"):
            out = os.path.join(self.appdata, "결과." + ext)
            r = cli(self.d, "--workers", "1", "-o", out, appdata=self.appdata)
            if ext == "pdf" and r.returncode == 2 and "글꼴" in r.stderr:
                continue                                                # 한글 글꼴이 없는 환경
            self.assertEqual(r.returncode, 1, (ext, r.stderr))
            self.assertTrue(os.path.getsize(out) > 0)


class HelpTexts(unittest.TestCase):
    """B-6"""

    def test_help_matches_behavior(self):
        html = open(os.path.join(ROOT, "ui", "index.html"), encoding="utf-8").read()
        self.assertNotIn("압축 파일(zip)은", html)
        self.assertNotIn("장면 속 글자는 검사하지 않고", html)
        self.assertNotIn("임시 파일을 남기지 않습니다.</li>", html)
        self.assertIn("7z", html)


@unittest.skipIf(os.name == "nt", "POSIX 권한 시험")
class UpdateStateMode(_AppData):
    """S-3"""

    def test_update_state_600(self):
        old = os.umask(0o022)
        try:
            from pii import update
            update.save_state({"asked": True})
            p = update._state_path()
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        finally:
            os.umask(old)


if __name__ == "__main__":
    unittest.main()
