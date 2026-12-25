"""rar 압축 (D-248): rar5 열기, 압축 안의 링크, 읽기 전용 파일. rar 를 만드는 프로그램이 없어 저장 방식(압축하지 않음)으로 직접 만든다. 값은 합성."""
from __future__ import annotations

import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import links, tempfiles  # noqa: E402
from pii.extractors import archive, sevenzip  # noqa: E402
from pii.extractors.base import CannotScan  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

try:
    sevenzip.find_7z()
    HAVE_7Z = True
except CannotScan:
    HAVE_7Z = False
TXT = "성명,휴대전화\n박서연,010-2345-6789\n한도윤,010-4567-8901\n".encode("utf-8")
UNIX_LINK, WIN_LINK, JUNCTION, HARD, COPY = 1, 2, 3, 4, 5


def _v(n: int) -> bytes:
    out = bytearray()
    while True:
        out.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(out)


def rar5(path, items):
    """items: (이름, 내용, 링크 종류, 가리키는 이름, 속성)"""
    def block(body, data=b""):
        head = _v(len(body)) + body
        return struct.pack("<I", zlib.crc32(head)) + head + data
    out = b"Rar!\x1a\x07\x01\x00" + block(_v(1) + _v(0) + _v(0))
    body_of = {i[0]: i[1] for i in items}
    for name, data, kind, target, attr in items:
        nm, extra = name.encode("utf-8"), b""
        if kind:
            t = target.encode("utf-8")
            rec = _v(5) + _v(kind) + _v(1 if attr & 0x10 else 0) + _v(len(t)) + t
            extra = _v(len(rec)) + rec
        real = body_of[target] if kind in (HARD, COPY) else data          # 하드 링크·복사는 원래 파일의 크기를 적는다
        body = _v(2) + _v((1 if extra else 0) | 2) + (_v(len(extra)) if extra else b"") + _v(len(data)) + _v(4) + _v(len(real)) + _v(attr)
        out += block(body + struct.pack("<I", zlib.crc32(real)) + _v(0) + _v(0) + _v(len(nm)) + nm + extra, data)
    with open(path, "wb") as fh:
        fh.write(out + block(_v(5) + _v(0) + _v(0)))


def rar4(path, items):
    def block(kind, flags, body, data=b""):
        head = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(head) & 0xFFFF) + head + data
    out = b"Rar!\x1a\x07\x00" + block(0x73, 0, struct.pack("<HI", 0, 0))
    for name, data in items:
        nm = name.encode("ascii")
        out += block(0x74, 0x8000, struct.pack("<IIBIIBBHI", len(data), len(data), 2, zlib.crc32(data), 0x5A210000, 20, 0x30, len(nm), 0x20) + nm, data)
    with open(path, "wb") as fh:
        fh.write(out + block(0x7B, 0x4000, b""))


class ShredTest(unittest.TestCase):
    """꺼낸 임시 파일 지우기"""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def put(self, *parts):
        p = os.path.join(self.d, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(TXT)
        return p

    def test_read_only_file(self):
        p = self.put("a.txt")
        os.chmod(p, stat.S_IREAD)
        self.assertEqual((archive._shred(p), os.path.exists(p)), ("ok", False))

    def test_shared_content_is_kept_until_last_name(self):
        a, b = self.put("a.txt"), os.path.join(self.d, "b.txt")
        try:
            os.link(a, b)
        except OSError:
            self.skipTest("하드 링크를 만들 수 없는 곳")
        self.assertEqual((archive._shred(a), os.path.exists(a)), ("ok", False))
        with open(b, "rb") as fh:
            self.assertEqual(fh.read(), TXT)
            with mock.patch.object(archive.os, "remove"):                # 마지막 이름은 덮어쓴 뒤 지움
                self.assertEqual(archive._shred(b), "ok")
            fh.seek(0)
            self.assertNotEqual(fh.read(), TXT)

    def test_leftover_read_only_folder_is_cleaned(self):
        """이전 판이 지우지 못하고 남긴 임시 폴더도 정리된다."""
        p = self.put("x", "명부.csv")
        os.chmod(p, stat.S_IREAD)
        self.assertEqual(tempfiles.wipe_dir(self.d), {"ok": 1, "unwiped": 0, "left": 0})
        self.assertFalse(os.path.exists(self.d))

    def test_linked_folder_is_not_entered(self):
        """임시 폴더 안에 연결 폴더가 풀려 있어도 이어진 바깥 파일은 건드리지 않는다 (D-247)."""
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        keep = os.path.join(out, "중요.txt")
        with open(keep, "wb") as fh:
            fh.write(TXT)
        self.put("x", "a.txt")
        j = os.path.join(self.d, "x", "연결")
        walk = os.walk
        if os.name == "nt":
            import _winapi
            try:
                _winapi.CreateJunction(out, j)
            except OSError:
                self.skipTest("연결 폴더를 만들 수 없는 곳")
            r = tempfiles.wipe_dir(self.d)
        else:                                                         # 파이썬 3.12 의 os.walk 은 연결 폴더로 들어간다 — 링크로 흉내
            os.symlink(out, j)
            with mock.patch.object(links, "folder_info", lambda p: (0, os.path.islink(p))), \
                    mock.patch.object(links.os, "walk", lambda t, **k: walk(t, followlinks=True)):
                self.assertEqual(sevenzip._tree_size(self.d), len(TXT))
                r = tempfiles.wipe_dir(self.d)
        self.assertEqual(r, {"ok": 1, "unwiped": 0, "left": 0})
        self.assertFalse(os.path.exists(self.d))
        with open(keep, "rb") as fh:
            self.assertEqual(fh.read(), TXT)


@unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
class RarTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.before = self.temps()

    def temps(self):
        return {n for n in os.listdir(tempfile.gettempdir()) if n.startswith(tempfiles.PREFIX)}

    def scan(self, make, items):
        p = os.path.join(self.d, "묶음.rar")
        make(p, items)
        s = defaults()
        s["_exceptions"] = {}
        r = scan_file(p, s)
        self.assertEqual(self.temps() - self.before, set())              # 꺼낸 파일이 남지 않음
        return r, sorted({f["location"].split(" › ")[0] for f in r["findings"]})

    def test_both_formats_open(self):
        for make, name in ((rar4, "list.csv"), (rar5, "명부.csv")):
            with self.subTest(make.__name__):
                r, where = self.scan(make, [(name, TXT)] if make is rar4 else [(name, TXT, 0, "", 0x20)])
                self.assertEqual((r["status"], r["counts"].get("mobile"), where), ("detected", 2, [name]))

    def test_only_the_matching_format_is_used(self):
        """앞머리에 맞는 형식 하나로만 연다 (D-174)."""
        for head, kind in ((b"Rar!\x1a\x07\x00", "rar"), (b"Rar!\x1a\x07\x01\x00", "rar5"), (b"7z\xbc\xaf\x27\x1c", "7z")):
            p = os.path.join(self.d, "x")
            with open(p, "wb") as fh:
                fh.write(head + b"\0" * 20)
            self.assertEqual(sevenzip.archive_type(p), kind)

    def test_read_only_member(self):
        r, where = self.scan(rar5, [("명부.csv", TXT, 0, "", 0x21)])
        self.assertEqual((r["counts"].get("mobile"), where), (2, ["명부.csv"]))

    def test_same_content_names(self):
        """같은 내용을 가리키는 이름(하드 링크·복사)도 하나하나 읽는다."""
        r, where = self.scan(rar5, [("가.csv", TXT, 0, "", 0x20), ("나.csv", b"", HARD, "가.csv", 0x20), ("다.csv", b"", HARD, "가.csv", 0x20),
                                    ("라.csv", b"", COPY, "가.csv", 0x20)])
        self.assertEqual((where, r["message"]), (["가.csv", "나.csv", "다.csv", "라.csv"], ""))

    def test_links_are_not_followed(self):
        """링크는 내용이 아니라 꺼내지 않는다 (D-167). 가리키는 바깥 파일은 읽지도 지우지도 않는다."""
        out = os.path.join(self.d, "바깥.csv")
        with open(out, "wb") as fh:
            fh.write(TXT)
        r, where = self.scan(rar5, [("앞링크.csv", b"", WIN_LINK, "명부.csv", 0x20), ("명부.csv", TXT, 0, "", 0x20), ("바깥1.csv", b"", WIN_LINK, out, 0x20),
                                    ("바깥2.csv", b"", UNIX_LINK, out, 0x20), ("폴더", b"", JUNCTION, self.d, 0x10), ("모양.csv", b"", JUNCTION, self.d, 0x20)])
        self.assertEqual((where, r["message"]), (["명부.csv"], ""))
        with open(out, "rb") as fh:
            self.assertEqual(fh.read(), TXT)


if __name__ == "__main__":
    unittest.main()
