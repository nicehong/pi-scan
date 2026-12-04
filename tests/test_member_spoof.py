"""압축(zip·7z·tar)·메일 첨부 안의 확장자 변조 판별, jar 안 설정 파일 검사 (D-154). 합성 값만.

- 안의 파일도 맨 바깥 파일과 같은 규칙(내용으로 형식 판별)으로 검사하고 근거에 '확장자 변조(안의 파일)'
- 확장자를 모르는 안의 파일(.dat·.bak·확장자 없음 등)도 꺼내서 판별 — 실행 파일·글꼴·동영상 등은 그대로 건너뜀
- 설정 'sniff_content' 를 끄면 전처럼 확장자만 봄
- jar 는 설정·글자 파일(.properties·.yml·.xml 등)만 검사, .class 등은 건너뛰고 설정 파일이 없어도 '검사 못함'이 아님
- 검출 값 보기도 같은 판정으로 값을 다시 찾음
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from email.message import EmailMessage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

import make_bmt as mb  # noqa: E402
from pii import settings as cfg  # noqa: E402
from pii.extractors.sevenzip import find_7z  # noqa: E402


def _has_7z() -> bool:
    """7-Zip 이 없으면 find_7z 가 예외를 던짐 — 모듈 가져오기는 되고 7z 시험만 건너뛰게 (Rocky CI, 2026-12-04 외부 검토)"""
    try:
        return bool(find_7z())
    except Exception:
        return False
from pii.scanner import Scanner, scan_file  # noqa: E402

DOC = mb.Doc("시험 명단", "txt", False,
             [("성명|휴대전화|이메일", []), ("홍길동|010-2345-6789|hong@example.com", [])], 1)
TXT = "담당 휴대전화 010-2345-6789 이메일 hong@example.com\n".encode()


def _settings(**kw):
    return dict(cfg.defaults(), _exceptions={}, reuse_unchanged=False, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def blob(self, real: str) -> bytes:
        p = os.path.join(self.d, f"stage.{real}")
        {"docx": lambda q: mb.w_docx(q, DOC), "xlsx": lambda q: mb.w_xlsx(q, [DOC]),
         "pdf": lambda q: mb.w_pdf(q, DOC), "hwpx": lambda q: mb.w_hwpx(q, DOC)}[real](p)
        with open(p, "rb") as fh:
            data = fh.read()
        os.remove(p)
        return data

    def members(self):
        """(안의 이름, 내용) — 모두 확장자를 속인 파일"""
        inner_zip = io.BytesIO()
        with zipfile.ZipFile(inner_zip, "w") as z:
            z.writestr("명단.txt", TXT)
        return [("보고서.dat", self.blob("docx")), ("명단.doc", self.blob("xlsx")), ("스캔.png", self.blob("pdf")),
                ("신청서.bak", self.blob("hwpx")), ("메모", TXT), ("묶음.jpg", inner_zip.getvalue())]

    def counts(self, path, **kw):
        res = scan_file(path, _settings(**kw))
        return res, sum((res.get("counts") or {}).get(t, 0) for t in ("mobile",))

    def check(self, path, n):
        res, mobile = self.counts(path)
        self.assertEqual(mobile, n, res.get("message"))
        spoof = [f for f in res["findings"] if any("확장자 변조(안의 파일)" in str(e) for e in f["evidence"])]
        self.assertGreaterEqual(len({f["location"] for f in spoof}), n - 1, "변조 근거가 안의 파일 검출에 붙어야 함")
        res_off, mobile_off = self.counts(path, sniff_content=False)
        self.assertEqual(mobile_off, 0, "설정을 끄면 확장자만 봄")
        return res


class InArchives(Base):
    def test_zip(self):
        p = os.path.join(self.d, "묶음.zip")
        with zipfile.ZipFile(p, "w") as z:
            for n, data in self.members():
                z.writestr(n, data)
            z.writestr("program.exe", b"MZ" + b"\0" * 100)       # 실행 파일은 그대로 건너뜀
        self.check(p, 6)

    def test_tar_gz(self):
        p = os.path.join(self.d, "묶음.tar.gz")
        with tarfile.open(p, "w:gz") as tf:
            for n, data in self.members():
                ti = tarfile.TarInfo(n)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        self.check(p, 6)

    @unittest.skipUnless(_has_7z(), "7-Zip 없음")
    def test_7z(self):
        src = os.path.join(self.d, "src")
        os.makedirs(src)
        for n, data in self.members():
            with open(os.path.join(src, n), "wb") as fh:
                fh.write(data)
        p = os.path.join(self.d, "묶음.7z")
        subprocess.run([find_7z(), "a", "-bd", p, "."], cwd=src, check=True, stdout=subprocess.DEVNULL)
        self.check(p, 6)

    def test_mail_attachment(self):
        msg = EmailMessage()
        msg["Subject"] = "자료 보냄"
        msg["From"] = "a@example.org"
        msg["To"] = "b@example.org"
        msg.set_content("첨부 확인 부탁드립니다.")
        for n, data in self.members():
            msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=n)
        p = os.path.join(self.d, "메일.eml")
        with open(p, "wb") as fh:
            fh.write(bytes(msg))
        self.check(p, 6)

    def test_reveal_inside_zip(self):
        p = os.path.join(self.d, "묶음.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("보고서.dat", self.blob("docx"))
        sc = Scanner()
        sc.start([self.d], _settings(), previous=None)
        sc.wait(120)
        f = next(x for x in sc.files if x["path"].endswith("묶음.zip"))
        k = next(i for i, h in enumerate(f["findings"]) if h["type_id"] == "mobile")
        r = sc.reveal(sc.files.index(f), k)
        self.assertIn("010-2345-6789", str(r.get("value")), r)


class Jar(Base):
    def make_jar(self, with_conf=True):
        p = os.path.join(self.d, "app.jar")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
            z.writestr("com/example/App.class", b"\xca\xfe\xba\xbe" + b"\0" * 50)
            z.writestr("lib/inner.jar", b"PK\x05\x06" + b"\0" * 18)
            if with_conf:
                z.writestr("config/app.properties", "admin.name=홍길동\nadmin.mobile=010-2345-6789\n")
                z.writestr("BOOT-INF/classes/application.yml", "contact:\n  email: hong@example.com\n")
                z.writestr("data.dat", TXT)                     # jar 안에서는 모르는 확장자를 판별하지 않음
        return p

    def test_config_files_scanned(self):
        res = scan_file(self.make_jar(), _settings())
        c = res.get("counts") or {}
        self.assertEqual(c.get("mobile"), 1, res.get("message"))
        self.assertEqual(c.get("email"), 1)
        locs = " ".join(f["location"] for f in res["findings"])
        self.assertIn("app.properties", locs)
        self.assertNotIn("data.dat", locs)

    def test_jar_without_config_is_clean(self):
        res = scan_file(self.make_jar(with_conf=False), _settings())
        self.assertEqual(res.get("status"), "clean", res.get("message"))
        self.assertFalse(res.get("findings"))

    def test_properties_file_alone(self):
        p = os.path.join(self.d, "db.properties")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("manager.mobile=010-2345-6789\n")
        self.assertEqual((scan_file(p, _settings()).get("counts") or {}).get("mobile"), 1)



class SniffSetting(unittest.TestCase):
    """설정 화면의 '내용으로 형식 판별' 켜고 끄기 (계획 4단계)"""

    def test_ui_has_toggle_and_saves(self):
        html = open(os.path.join(ROOT, "ui", "index.html"), encoding="utf-8").read()
        js = open(os.path.join(ROOT, "ui", "app.js"), encoding="utf-8").read()
        self.assertIn('id="setSniff"', html)
        self.assertIn('$("setSniff").checked = s.sniff_content !== false', js)
        self.assertIn('sniff_content: $("setSniff") ? $("setSniff").checked : true', js)

    def test_setting_changes_reuse_fingerprint(self):
        from pii.session_store import fingerprint
        on, off = cfg.normalize(dict(cfg.defaults(), sniff_content=True)), cfg.normalize(dict(cfg.defaults(), sniff_content=False))
        self.assertNotEqual(fingerprint(on), fingerprint(off), "설정을 바꾸면 지난 결과를 다시 쓰지 않아야 함")
        self.assertIs(cfg.normalize({"sniff_content": False}).get("sniff_content"), False)

if __name__ == "__main__":
    unittest.main()
