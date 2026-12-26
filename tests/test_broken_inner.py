"""안의 파일이 깨진 압축·메일 (D-248): 깨진 파일만 이름과 까닭을 알리고, 나머지는 끝까지 검사한다. 값은 합성."""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from email.message import EmailMessage
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.extractors import EXTRACTORS, sevenzip  # noqa: E402
from pii.extractors.base import CannotScan  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402
from test_rar import HAVE_7Z, rar5  # noqa: E402


def rows(n, start):
    """성명과 휴대전화가 n줄 든 표"""
    return ("성명,휴대전화\n" + "".join(f"박서연,010-{2000 + (start + i) % 7000:04d}-{(start + i * 7919) % 10000:04d}\n" for i in range(n))).encode("utf-8")


# 하위 폴더에 둔다 — 7-Zip 은 Windows 에서 폴더를 \\ 로 적으므로, 목록의 이름과 오류 글의 이름이 거기서도 같은지 함께 본다
ONE, BAD, TWO = "자료/가.csv", "자료/나.csv", "자료/다.csv"
PARTS = {ONE: rows(3, 11), BAD: rows(900, 501), TWO: rows(4, 71)}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def path(self, name):
        return os.path.join(self.d, name)

    def scan(self, p):
        return scan_file(p, dict(defaults(), _exceptions={}, ocr_enabled=False))

    def seven(self, name, files, *how):
        src = tempfile.mkdtemp(dir=self.d)
        self.put(src, files)
        p = self.path(name)
        subprocess.run([sevenzip.find_7z(), "a", "-bd", "-y", *how, p, *sorted(os.listdir(src))], cwd=src, check=True, stdout=subprocess.DEVNULL)
        return p

    def put(self, folder, files):
        for n, data in files.items():
            p = os.path.join(folder, *n.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)

    def spoil(self, p, at, new=None):
        """파일의 at 자리 한 바이트를 바꾼다"""
        with open(p, "r+b") as fh:
            fh.seek(at)
            old = fh.read(1)
            fh.seek(at)
            fh.write(new or bytes([old[0] ^ 0x01]))

    def rest_is_read(self, r, reason):
        """깨진 파일만 까닭과 함께 적히고 앞뒤의 파일은 모두 검사됨"""
        self.assertEqual(r["status"], "detected", r["message"])
        self.assertEqual([x["name"] for x in r["zip_skipped"]], [BAD])
        self.assertIn(reason, r["zip_skipped"][0]["reason"])
        self.assertIn(BAD, r["message"])
        got = {n: sum(1 for x in r["findings"] if x["type_id"] == "mobile" and x["location"].startswith(n)) for n in (ONE, TWO)}
        self.assertEqual(got, {ONE: 3, TWO: 4})


class DamagedMemberTest(Base):
    """압축에 든 내용 자체가 깨짐"""
    def test_zip(self):
        p = self.path("a.zip")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, data in PARTS.items():
                zf.writestr(n, data)
            info = zf.getinfo(BAD)
        with open(p, "rb") as fh:
            fh.seek(info.header_offset + 26)
            name_len, extra_len = struct.unpack("<HH", fh.read(4))
        self.spoil(p, info.header_offset + 30 + name_len + extra_len, b"\x07")       # 압축을 풀 수 없는 묶음 표시
        self.rest_is_read(self.scan(p), "꺼내지 못함")

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_7z_check_value_differs(self):
        """검사합만 틀리면 크기는 같다 — 7-Zip 이 알린 이름으로 안다."""
        p = self.seven("a.7z", PARTS, "-mx0", "-ms=off")
        with open(p, "rb") as fh:
            at = fh.read().index(PARTS[BAD][5000:5040])
        self.spoil(p, at + 3)
        self.rest_is_read(self.scan(p), sevenzip.TORN)

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_7z_stops_in_the_middle(self):
        p = self.seven("a.7z", PARTS, "-mx5", "-ms=off")
        self.spoil(p, os.path.getsize(p) // 2)
        r = self.scan(p)
        self.rest_is_read(r, sevenzip.TORN)

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_rar5(self):
        p = self.path("a.rar")
        rar5(p, [(n, data, 0, "", 0x20) for n, data in PARTS.items()])
        with open(p, "rb") as fh:
            at = fh.read().index(PARTS[BAD][5000:5040])
        self.spoil(p, at + 3)
        self.rest_is_read(self.scan(p), sevenzip.TORN)

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_nothing_comes_out(self):
        """7-Zip 이 모르는 방식이면 0바이트로 풀린다 — '이상 없음'이 아니라 '검사 못함'."""
        p = self.seven("a.7z", PARTS, "-mx0", "-ms=off")
        run = sevenzip._run_watched

        def no_codec(args, timeout, folder, *a, **k):
            run(args, timeout, folder, *a, **k)
            for n in PARTS:
                with open(os.path.join(folder, "x", *n.split("/")), "wb"):
                    pass
            return 2, False, "".join("ERROR: Unsupported Method : " + n.replace("/", os.sep) + "\r\n" for n in PARTS).encode("utf-8")
        with mock.patch.object(sevenzip, "_run_watched", no_codec):
            r = self.scan(p)
        self.assertEqual(r["status"], "cannot")
        self.assertEqual([x["name"] for x in r["zip_skipped"]], list(PARTS))
        self.assertIn("건너뛴 파일 3개", r["message"])

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_failure_without_a_name(self):
        """7-Zip 이 실패를 알렸는데 어느 파일인지 모르면, 모두 검사하되 그 사실을 알린다."""
        p = self.seven("a.7z", PARTS)
        run = sevenzip._run_watched
        with mock.patch.object(sevenzip, "_run_watched", lambda *a, **k: (run(*a, **k) and None) or (2, False, b"\r\nSystem ERROR:\r\nE_FAIL\r\n")):
            r = self.scan(p)
        self.assertEqual((r["status"], r["counts"]["mobile"], len(r["zip_skipped"])), ("detected", 907, 1))
        self.assertIn("다 검사하지 못했을 수 있음", r["message"])
        self.assertEqual(self.scan(p)["zip_skipped"], [])                 # 실패가 없으면 안내도 없음

    def test_names_in_7zip_messages(self):
        text = ("\r\nERROR: CRC Failed : 폴더\\명단 1.csv\r\nERROR: Data Error : a : b.csv\r\nERROR: Unsupported Method : c.txt\r\n\r\n"
                "Sub items Errors: 3\r\n\r\nArchives with Errors: 1\r\n")
        self.assertEqual(sevenzip._torn(text.encode("utf-8")), {"폴더\\명단 1.csv", "a : b.csv", "c.txt"})
        self.assertEqual(sevenzip._torn(b""), set())


class BrokenDocumentTest(Base):
    """압축은 멀쩡한데 안의 문서가 깨져, 읽는 부분이 뜻밖의 오류를 냄"""
    FILES = {"가.csv": PARTS[ONE], "나.txt": "글".encode("utf-8"), "다.csv": PARTS[TWO]}
    ERRORS = (IndexError("x"), KeyError("x"), AttributeError("x"), zlib.error("x"), struct.error("x"), zipfile.BadZipFile("x"), CannotScan("열 수 없음"))

    def boxes(self, files):
        p = self.path("a.zip")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, data in files.items():
                zf.writestr(n, data)
        yield p
        src = tempfile.mkdtemp(dir=self.d)
        p = self.path("a.tar.gz")
        with tarfile.open(p, "w:gz") as tf:
            self.put(src, files)
            for n in files:
                tf.add(os.path.join(src, n), n)
        yield p
        msg = EmailMessage()
        msg["Subject"] = "자료"
        msg.set_content("붙임을 확인하세요")
        for n, data in files.items():
            msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=n)
        p = self.path("a.eml")
        with open(p, "wb") as fh:
            fh.write(msg.as_bytes())
        yield p
        if HAVE_7Z:
            yield self.seven("a.7z", files)

    def why(self, err):
        return str(err) if isinstance(err, CannotScan) else type(err).__name__

    def boom(self, err, first=False):
        def read(path, settings):
            if first:
                yield from EXTRACTORS[".csv"](path, settings)
            raise err
            yield                                                          # 추출기는 하나씩 내보내는 함수
        return mock.patch.dict(EXTRACTORS, {".txt": read})

    def test_other_files_are_still_read(self):
        for p in self.boxes(self.FILES):
            for err in self.ERRORS:
                with self.subTest(os.path.basename(p) + " " + type(err).__name__), self.boom(err):
                    r = self.scan(p)
                    self.assertEqual((r["status"], r["counts"].get("mobile")), ("detected", 7), r["message"])
                    self.assertEqual(len(r["zip_skipped"]), 1)
                    self.assertIn("나.txt", r["zip_skipped"][0]["name"])
                    self.assertIn(self.why(err), r["zip_skipped"][0]["reason"])

    def test_nothing_was_read(self):
        """하나도 읽지 못한 압축은 '이상 없음'이 아니라 '검사 못함'이고, 파일마다 까닭이 있다."""
        for p in self.boxes({"나.txt": b"x", "라.txt": b"y"}):
            if p.endswith(".eml"):                                         # 메일은 본문을 읽었음
                continue
            for err in self.ERRORS:
                with self.subTest(os.path.basename(p) + " " + type(err).__name__), self.boom(err):
                    r = self.scan(p)
                    self.assertEqual(r["status"], "cannot", r["message"])
                    self.assertEqual([(x["name"], self.why(err) in x["reason"]) for x in r["zip_skipped"]], [("나.txt", True), ("라.txt", True)])

    def test_what_was_read_before_the_error_stays(self):
        for p in self.boxes({"나.txt": PARTS[ONE]}):
            with self.subTest(os.path.basename(p)), self.boom(KeyError("x"), first=True):
                r = self.scan(p)
                self.assertEqual((r["status"], r["counts"].get("mobile"), len(r["zip_skipped"])), ("detected", 3, 1), r["message"])

    def test_out_of_memory_is_not_hidden(self):
        for p in self.boxes(self.FILES):
            with self.subTest(os.path.basename(p)), self.boom(MemoryError()):
                r = self.scan(p)
                self.assertEqual(r["partial"], {"reason": "stop", "why": "메모리가 부족해 검사하지 못함"})      # 앞에서 찾은 것은 남긴다 (D-265)
                self.assertIn("메모리", r["message"])


@unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
class ResumeNotesTest(Base):
    """7z 를 읽다가 멈추고 이어서 검사해도, 이미 지나간 파일의 '검사하지 못함' 기록이 남는다."""
    def run_to(self, p, ck=None, notes=(), stop=None):
        rep = [tuple(x) for x in notes]
        s = dict(defaults(), _exceptions={}, ocr_enabled=False, _zip_report=rep, _resumable=True, _resume_ck=ck)
        for seg in sevenzip.extract_7z(p, s):
            at = getattr(seg, "ck", None)
            if at and at["next"] == stop:
                return rep, dict(at)
        return rep, None

    def test_notes_survive(self):
        noise = bytes(range(256)) * 12
        p = self.seven("a.7z", {"1.csv": PARTS[ONE], "2.xlsx": noise, "3.csv": PARTS[TWO], "4.xls": noise, "5.csv": PARTS[ONE]}, "-ms=off")
        full, _ = self.run_to(p)
        self.assertEqual([n for n, _ in full], ["2.xlsx", "4.xls"])
        for stop in range(1, 5):
            with self.subTest(stop=stop):
                notes, ck = self.run_to(p, stop=stop)
                self.assertIsNotNone(ck)
                again, _ = self.run_to(p, ck, notes)
                self.assertEqual(sorted(again), sorted(full))


if __name__ == "__main__":
    unittest.main()
