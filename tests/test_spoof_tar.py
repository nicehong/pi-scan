"""확장자 변조(내용으로 형식 판별)·tar/gz 압축·압축 안의 압축 8단계 (D-149). 합성 값만."""
from __future__ import annotations

import gzip
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

import make_bmt as mb  # noqa: E402
from pii import settings as cfg  # noqa: E402
from pii.extractors import ARCHIVE_EXT, FILE_GROUPS  # noqa: E402
from pii.extractors.archive import MAX_DEPTH  # noqa: E402
from pii.extractors.sniff import real_kind, sniff  # noqa: E402
from pii.scanner import Scanner, scan_file  # noqa: E402

LEGACY = os.path.join(ROOT, "tests", "fixtures", "legacy")
DOC = mb.Doc("시험 명단", "txt", False,
             [("성명|휴대전화|이메일", []), ("홍길동|010-2345-6789|hong@example.com", [])], 1)
TXT = "담당 휴대전화 010-2345-6789 이메일 hong@example.com\n".encode()


def _settings(**kw):
    return dict(cfg.defaults(), _exceptions={}, **kw)


def _piscan_dirs() -> set:
    t = tempfile.gettempdir()
    return {x for x in os.listdir(t) if x.startswith("piscan_")}


def _tar_add(tf, name, data):
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    tf.addfile(ti, io.BytesIO(data))


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def make(self, real: str, fake: str) -> str:
        """실제 형식 real 의 문서를 확장자 fake 로 저장 (fake '' = 확장자 없음)."""
        stage = os.path.join(self.d, f"stage.{real}")
        {"docx": lambda p: mb.w_docx(p, DOC), "xlsx": lambda p: mb.w_xlsx(p, [DOC]), "pptx": lambda p: mb.w_pptx(p, DOC),
         "pdf": lambda p: mb.w_pdf(p, DOC), "hwpx": lambda p: mb.w_hwpx(p, DOC), "txt": lambda p: mb.w_txt(p, DOC)}[real](stage)
        out = os.path.join(self.d, f"변조_{real}" + (f".{fake}" if fake else ""))
        shutil.move(stage, out)
        return out


class Sniff(Base):
    def test_kinds(self):
        for real in ("docx", "xlsx", "pptx", "pdf", "hwpx"):
            p = self.make(real, "bin_")
            self.assertEqual(sniff(p), "." + real, real)
        self.assertEqual(sniff(os.path.join(LEGACY, "입사지원서_구형.doc")), ".doc")
        self.assertEqual(sniff(os.path.join(LEGACY, "사업설명_구형.ppt")), ".ppt")
        p = os.path.join(self.d, "a.dat")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("이름,휴대전화\n홍길동,010-2345-6789\n김철수,010-3456-7890\n")
        self.assertEqual(sniff(p, allow_text=True), ".csv")
        self.assertIsNone(sniff(p))                           # 글자 판별은 허락한 때만

    def test_same_kind_is_not_spoof(self):
        for real in ("docx", "xlsx", "pdf", "txt"):
            self.assertIsNone(real_kind(self.make(real, real), "." + real))
        p = os.path.join(self.d, "a.zip")
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("a.txt", "x")
        self.assertIsNone(real_kind(p, ".zip"))

    def test_random_and_blocked_not_sniffed(self):
        p = os.path.join(self.d, "r.tmp")
        with open(p, "wb") as fh:
            fh.write(os.urandom(50000))                       # 암호문처럼 무작위 → 글자 파일 아님
        self.assertIsNone(real_kind(p, ".tmp"))
        q = os.path.join(self.d, "x.exe")
        shutil.copy(self.make("txt", ""), q)
        self.assertIsNone(real_kind(q, ".exe"))
        r = os.path.join(self.d, "code.py2")                  # 모르는 확장자의 글자 파일(소스 코드 등)은 끌어들이지 않음
        with open(r, "w", encoding="utf-8") as fh:
            fh.write("x = '010-2345-6789'\n")
        self.assertIsNone(real_kind(r, ".py2"))


class Spoof(Base):
    CASES = [("docx", "jpg"), ("xlsx", "dat"), ("pdf", "png"), ("hwpx", "bak"), ("txt", "tmp"), ("xlsx", "doc"),
             ("pptx", "gif"), ("txt", ""), ("docx", "zip")]

    def test_scan_and_reveal(self):
        for real, fake in self.CASES:
            self.make(real, fake)
        with zipfile.ZipFile(os.path.join(self.d, "변조_zip.jpg"), "w") as zf:
            zf.writestr("명단.txt", TXT)
        for junk, data in (("r.bin2", os.urandom(4000)), ("p.exe", b"MZ" + os.urandom(500))):
            with open(os.path.join(self.d, junk), "wb") as fh:
                fh.write(data)
        self.before = _piscan_dirs()
        sc = Scanner()
        sc.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        sc.wait(600)
        names = sorted(f["name"] for f in sc.files)
        self.assertEqual(len(names), 10, names)               # 무작위·실행 파일은 목록에 없음
        for f in sc.files:
            self.assertEqual(f["status"], "detected", (f["name"], f["message"]))
            self.assertIn("확장자 변조", f["format"])
            self.assertTrue(f["message"].startswith("확장자 변조"), f["message"])
            self.assertEqual(f["counts"].get("mobile"), 1, f["name"])
            for i in range(len(f["findings"])):
                self.assertTrue(sc.reveal(f["index"], i).get("ok"), (f["name"], i))
        self.assertEqual(_piscan_dirs(), self.before, "임시 복사본 폴더가 남음")

    def test_drm_like_stays_protected(self):
        p = os.path.join(self.d, "보안문서.docx")
        with open(p, "wb") as fh:
            fh.write(os.urandom(30000))
        r = scan_file(p, _settings())
        self.assertEqual(r["status"], "cannot")
        self.assertTrue(r["protected"])
        self.assertNotIn("spoof", r)

    def test_setting_off(self):
        p = self.make("docx", "jpg")
        r = scan_file(p, _settings(sniff_content=False))
        self.assertEqual(r["status"], "cannot")
        self.assertNotIn("spoof", r)
        sc = Scanner()
        self.make("txt", "tmp")
        sc.start([self.d], dict(cfg.defaults(), workers=1, sniff_content=False, reuse_unchanged=False))
        sc.wait(120)
        self.assertEqual([f["name"] for f in sc.files], ["변조_docx.jpg"])   # .tmp 는 목록에 없음

    def test_spoof_not_split(self):
        from pii import partscan
        p = self.make("docx", "zip")
        self.assertIsNone(partscan.plan(p, _settings(), 8))

    def test_group_off_not_listed(self):
        self.make("xlsx", "dat")
        sc = Scanner()
        sc.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False,
                                file_groups=[g for g, *_ in FILE_GROUPS if g != "excel"]))
        sc.wait(120)
        self.assertEqual(sc.files, [])


class Tar(Base):
    def test_formats(self):
        self.assertTrue({".tar", ".tgz", ".gz"} <= ARCHIVE_EXT)
        for mode, fn in (("w", "a.tar"), ("w:gz", "a.tar.gz"), ("w:gz", "a.tgz")):
            p = os.path.join(self.d, fn)
            with tarfile.open(p, mode) as tf:
                _tar_add(tf, "폴더/명단.txt", TXT)
                _tar_add(tf, "../../밖.txt", TXT)               # 밖을 가리키는 이름도 임시 파일로만 꺼냄
                ln = tarfile.TarInfo("link.txt")
                ln.type, ln.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tf.addfile(ln)                                  # 링크는 건너뜀
            r = scan_file(p, _settings())
            self.assertEqual(r["counts"].get("mobile"), 2, (fn, r["message"]))
            self.assertIn("폴더/명단.txt › ", r["findings"][0]["location"])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.d), "밖.txt")))

    def test_single_gz(self):
        p = os.path.join(self.d, "명단.csv.gz")
        with open(p, "wb") as fh:
            fh.write(gzip.compress("이름,휴대전화\n홍길동,010-2345-6789\n".encode()))
        r = scan_file(p, _settings())
        self.assertEqual(r["counts"].get("mobile"), 1, r["message"])
        self.assertTrue(r["findings"][0]["location"].startswith("명단.csv › "), r["findings"][0]["location"])

    def test_gz_bomb_skipped(self):
        p = os.path.join(self.d, "큰.txt.gz")
        with open(p, "wb") as fh:
            fh.write(gzip.compress(b"0" * (60 * 1024 * 1024)))
        r = scan_file(p, _settings())
        self.assertEqual(r["status"], "cannot")
        self.assertIn("건너뛴 파일 1개", r["message"])

    def test_corrupt(self):
        p = os.path.join(self.d, "깨짐.tgz")
        with open(p, "wb") as fh:
            fh.write(b"\x1f\x8b\x08" + os.urandom(2000))
        r = scan_file(p, _settings())
        self.assertEqual(r["status"], "cannot")


class Depth(Base):
    def _nest(self, levels: int) -> str:
        data, name = TXT, "안쪽.txt"
        for i in range(levels):
            b = io.BytesIO()
            if i % 2 == 0:
                with zipfile.ZipFile(b, "w") as zf:
                    zf.writestr(name, data)
                name = f"단계{i}.zip"
            else:
                with tarfile.open(fileobj=b, mode="w:gz") as tf:
                    _tar_add(tf, "다른.txt", b"memo\n" * 1000)
                    _tar_add(tf, name, data)
                name = f"단계{i}.tar.gz"
            data = b.getvalue()
        p = os.path.join(self.d, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def test_depth_limit(self):
        self.assertEqual(MAX_DEPTH, 8)
        r = scan_file(self._nest(MAX_DEPTH + 1), _settings())         # 바깥 + 안의 압축 8단계
        self.assertEqual(r["counts"].get("mobile"), 1, r["message"])
        r = scan_file(self._nest(MAX_DEPTH + 2), _settings())       # 9단계째는 열지 않고 사유를 남김 (상한은 그대로)
        self.assertNotIn("mobile", r["counts"])
        self.assertIn("8단계까지만", str(r.get("zip_skipped")) + r["message"])

    def test_reveal_deep(self):
        p = self._nest(6)
        sc = Scanner()
        sc.start([p], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        sc.wait(120)
        f = sc.files[0]
        self.assertEqual(f["counts"].get("mobile"), 1)
        for i in range(len(f["findings"])):
            self.assertTrue(sc.reveal(f["index"], i).get("ok"), f["findings"][i]["location"])


if __name__ == "__main__":
    unittest.main()
