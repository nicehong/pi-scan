"""여러 조각으로 나눈 압축 (D-254): 결과에 나오지 않거나 '확장자 변조'·'손상'·'DRM' 으로 잘못 적히던 것. 값은 합성."""
from __future__ import annotations

import gzip
import os
import struct
import sys
import tempfile
import unittest
import zlib
from email.message import EmailMessage
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import exporter, settings  # noqa: E402
from pii.extractors import pieces, sevenzip  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from test_archive_notes import notes, tarred, zipped  # noqa: E402
from test_broken_inner import Base, rows  # noqa: E402
from test_rar import HAVE_7Z, TXT, _v, rar4, rar5  # noqa: E402

BIG = rows(300, 501)
FILES = {"가.csv": TXT, "나.csv": BIG, "다.csv": TXT}


def rar_set(paths, files):
    """조각마다 내용이 비슷하게 든 rar5 (저장 방식) — 파일이 조각 사이에 걸친다"""
    room = sum(map(len, files.values())) // len(paths) + 1

    def block(body, data=b""):
        head = _v(len(body)) + body
        return struct.pack("<I", zlib.crc32(head)) + head + data
    out = []

    def begin():
        out.append(b"Rar!\x1a\x07\x01\x00" + block(_v(1) + _v(0) + (_v(3) + _v(len(out)) if out else _v(1))))
        return room
    left = begin()
    for name, data in files.items():
        nm, at = name.encode("utf-8"), 0
        while not at or at < len(data):
            if not left:
                out[-1] += block(_v(5) + _v(0) + _v(1))                       # 다음 조각이 있음
                left = begin()
            part = data[at:at + left]
            more = at + len(part) < len(data)
            body = _v(2) + _v(2 | (8 if at else 0) | (16 if more else 0)) + _v(len(part)) + _v(4) + _v(len(data)) + _v(0x20)
            out[-1] += block(body + struct.pack("<I", zlib.crc32(part if more else data)) + _v(0) + _v(0) + _v(len(nm)) + nm, part)
            at += len(part)
            left -= len(part)
    out[-1] += block(_v(5) + _v(0) + _v(0))
    for p, data in zip(paths, out, strict=True):
        with open(p, "wb") as fh:
            fh.write(data)


class NamesTest(unittest.TestCase):
    def test_order(self):
        for name, want in (("자료.7z.001", 1), ("자료.7z.012", 12), ("자료.ZIP.002", 2), ("자료.tar.003", 3), ("자료.part1.rar", 1), ("자료.part03.rar", 3), ("자료.rar", 1),
                           ("자료.r00", 2), ("자료.r01", 3), ("자료.zip", 1), ("자료.z01", 2), ("자료.z10", 11)):
            self.assertEqual(pieces.key(name)[1], want, name)
        for name in ("자료.7z", "자료.csv", "자료.001", "자료.csv.001", "part1.rar.csv", "자료.r0", "자료.z1", "자료.7z.01"):
            self.assertIsNone(pieces.key(name), name)

    def test_year_is_not_a_piece(self):
        """이름 끝에 해를 붙인 압축(백업.zip.2026)은 조각이 아니다. 네 자리 차례는 앞 조각이 함께 있을 때만 (D-262)"""
        self.assertEqual([pieces.is_piece(n) for n in ("백업.zip.2026", "백업.zip.202", "백업.zip.0001", "백업.zip.000")], [False, True, True, True])
        self.assertEqual(pieces.find(["백업.zip.2025", "백업.zip.2026", "나.part2026.rar"]), {})
        self.assertEqual(set(pieces.find(["백업.zip.998", "백업.zip.999", "백업.zip.1000"]).values()), {("백업.zip.998", 3)})
        self.assertEqual(pieces.why("백업.zip.000", 2), pieces.why("백업.zip.001", 2))       # split 은 000 부터 매긴다

    def test_groups(self):
        def got(*names):
            return {n: (lead, count) for n, (lead, count) in pieces.find(names).items()}
        self.assertEqual(got("a.7z.002", "A.7z.001", "a.csv"), {"a.7z.002": ("A.7z.001", 2), "A.7z.001": ("A.7z.001", 2)})
        self.assertEqual(got("a.zip", "a.z01", "b.zip"), {"a.zip": ("a.zip", 2), "a.z01": ("a.zip", 2)})
        self.assertEqual(got("a.rar", "b.zip", "c.7z.001", "d.part1.rar"), {})         # 혼자인 첫 조각은 보통 압축과 같이 열어 봄
        self.assertEqual(got("a.7z.002"), {"a.7z.002": ("a.7z.002", 1)})
        self.assertEqual(got("a.zip.001", "a.7z.002", "a.7z.003"), {"a.7z.002": ("a.7z.002", 2), "a.7z.003": ("a.7z.002", 2)})
        self.assertEqual(got("a.7z.001", "a.7z.003"), dict.fromkeys(("a.7z.001", "a.7z.003"), ("a.7z.001", 2)))
        self.assertEqual(got("a.part1.rar", "a.part2.rar", "a.part4.rar"),              # rar 는 끊긴 뒤에서부터 다시 읽을 수 있음
                         {"a.part1.rar": ("a.part1.rar", 2), "a.part2.rar": ("a.part1.rar", 2), "a.part4.rar": ("a.part4.rar", 1)})


class Scans(Base):
    def go(self, *targets, **opts):
        sc = Scanner()
        sc.start([self.path(t) for t in targets] or [self.d], dict(settings.defaults(), workers=1, ocr_enabled=False, **opts))
        sc.wait()
        self.assertEqual(sc.state, "done")
        self.sc = sc
        return {f["name"]: f for f in sc.files}

    def shown(self, name):
        """그 파일의 첫 휴대전화의 원래 값 ([검출 값 보기])"""
        i, f = next((i, f) for i, f in enumerate(self.sc.files) if f["name"] == name)
        return str(self.sc.reveal(i, next(k for k, x in enumerate(f["findings"]) if x["type_id"] == "mobile")).get("value"))

    def write(self, files):
        for n, data in files.items():
            with open(self.path(n), "wb") as fh:
                fh.write(data)

    def cut(self, data, names, room):
        self.write({n: data[i * room:(i + 1) * room] for i, n in enumerate(names)})


class PlainPiecesTest(Scans):
    """이어 붙여야 열리는 조각 (.001·.z01): 묶음마다 한 줄로, 무엇을 하면 되는지 알린다"""
    def test_once_with_the_right_reason(self):
        data = zipped({f"명부{i}.csv": BIG for i in range(5)})
        room = len(data) // 3 + 1
        self.cut(data, ["가.zip.001", "가.zip.002", "가.zip.003"], room)
        self.cut(data, ["나.7z.001", "나.7z.002", "나.7z.003"], room)
        self.cut(data, ["다.z01", "다.z02", "다.zip"], room)
        self.cut(data, ["라.z01", "라.z02"], room)
        self.write({"명부.csv": TXT, "보통.zip": zipped({"a.csv": TXT})})
        got = self.go()
        want = {"가.zip.001": "조각 3개", "나.7z.001": "조각 3개", "다.zip": "조각 3개", "라.z01": "조각 2개, 맞는 .zip 없음"}
        self.assertEqual(set(got), {*want, "명부.csv", "보통.zip"})
        for name, n in want.items():
            self.assertEqual((got[name]["status"], got[name]["message"], got[name].get("spoof"), got[name].get("protected")),
                             ("cannot", f"여러 조각으로 나눈 압축({n}) — {pieces.CANNOT}", None, False))
        self.assertEqual((got["보통.zip"]["total"], got["명부.csv"]["total"]), (4, 4))

    def test_files_chosen_one_by_one(self):
        data = zipped(FILES)
        self.cut(data, ["가.zip.001", "가.zip.002"], len(data) // 2 + 1)
        self.assertEqual(list(self.go("가.zip.002", "가.zip.001")), ["가.zip.001"])
        got = self.go("가.zip.002")                                              # 뒤의 조각만 골라도 까닭이 맞음
        self.assertEqual({n: f["message"] for n, f in got.items()}, {"가.zip.002": f"여러 조각으로 나눈 압축(조각 2개) — {pieces.CANNOT}"})

    def test_archives_turned_off(self):
        """설정에서 압축 파일을 뺐으면 조각도 압축으로 세고 결과에 넣지 않는다"""
        self.write({"가.7z.001": b"x" * 99, "가.7z.002": b"x" * 99, "명부.csv": TXT})
        kinds = ["csv", "excel"]
        self.assertEqual(list(self.go(file_groups=kinds)), ["명부.csv"])
        self.assertEqual(self.sc.skipped_by_type, {"zip": 1})
        self.assertEqual(set(self.go("가.7z.001", file_groups=kinds)), {"가.7z.001"})       # 직접 고른 파일은 설정과 관계없이

    def test_single_piece(self):
        """작은 압축은 나누어 만들어도 '.001' 하나로 끝난다 — 통째로 들어 있으면 보통 압축처럼 검사"""
        self.write({"가.zip.001": zipped(FILES), "나.tar.001": tarred(FILES), "다.zip.001": zipped(FILES)[:-30], "라.7z.001": b"7z\xbc\xaf\x27\x1c" + bytes(26) + b"x" * 9})
        if HAVE_7Z:
            os.replace(self.seven("마.7z", FILES), self.path("마.7z.001"))
        got = self.go()
        for name in ["가.zip.001", "나.tar.001"] + ["마.7z.001"] * HAVE_7Z:
            f = got[name]
            self.assertEqual((f["status"], f["counts"].get("mobile"), f["message"], f.get("spoof")), ("detected", 304, "", None), name)
            self.assertIn("010-2345-6789", self.shown(name))
        self.assertEqual((got["다.zip.001"]["status"], got["다.zip.001"]["message"]), ("cannot", pieces.LONE))


class WholeTest(Scans):
    """이름만 조각 같은 온전한 압축: 나눈 것이 아니라고 압축의 머리와 끝에 적혀 있으면 하나씩 검사한다 (D-262)"""
    def each(self, files, **others):
        """files 는 모두 4건, others 는 적은 까닭으로"""
        self.write({n: x for n, x in files.items() if x})
        got = self.go()
        self.assertEqual({n: (f["total"], f.get("pieces"), notes(f)) for n, f in got.items() if n in files}, dict.fromkeys(files, (4, None, [])))
        self.assertEqual({n: f["message"] for n, f in got.items() if n not in files}, others.get("others", {}))
        return got

    def test_beside_other_pieces(self):
        """자료.zip 옆의 자료.z01 이 다른 파일이면 자료.zip 을 검사하지 않고, 자료.z01 은 결과에 나오지도 않았다"""
        one = zipped({"명부.csv": TXT})
        self.write({"가.z01": "회의 메모".encode(), "라.z01": b"PK\x07\x08" + bytes(50), "라.z02": bytes(50)})
        got = self.each({"가.zip": one, "나.zip.001": one, "나.zip.002": one, "다.zip.002": one, "라.zip": one[:-2] + b"\x03\x00abc"},
                        others={"가.z01": pieces.why("가.z01", 1), "라.z01": pieces.why("라.z01", 2)})
        self.assertIsNone(got["나.zip.002"].get("spoof"))

    def test_other_kinds(self):
        tar, gz = tarred({"명부.csv": TXT}), gzip.compress(tarred({"명부.csv": TXT}))
        self.each({"가.tar.001": tar, "가.tar.002": tar, "나.tgz.001": gz, "나.tgz.002": gz, "나.tgz.003": gz, "다.zip.2026": zipped({"명부.csv": TXT})})

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_rar_and_7z(self):
        """자료.part1.rar·자료.part2.rar 가 저마다 온전하면 앞의 것만 검사하고 '조각 2개를 함께 검사함' 이라고 했다"""
        names = ["가.part1.rar", "가.part2.rar", "나.rar", "나.r00", "다.7z.001", "다.7z.002"]
        for n in names[:2]:
            rar5(self.path(n), [("명부.csv", TXT, 0, "", 0x20)])
        rar4(self.path("나.rar"), [("a.csv", TXT)])
        self.write({"나.r00": b"memo"})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self, "d", d), open(self.seven("x.7z", {"명부.csv": TXT}), "rb") as fh:
            seven = fh.read()
        self.write(dict.fromkeys(names[4:], seven))
        self.each(dict.fromkeys(n for n in names if n != "나.r00"), others={"나.r00": pieces.why("나.r00", 1)})

    def test_chosen_one_by_one(self):
        data = zipped({"명부.csv": TXT})
        self.write({"가.zip.001": data, "가.zip.002": data})
        self.assertEqual({n: f["total"] for n, f in self.go("가.zip.002", "가.zip.001").items()}, {"가.zip.001": 4, "가.zip.002": 4})

    def test_marks(self):
        """압축의 머리와 끝에 적힌 것"""
        data, cut = zipped(FILES), len(zipped(FILES)) // 2
        end = data.rfind(b"PK\x05\x06")
        far = data[:end] + b"PK\x06\x06" + bytes(52) + b"PK\x06\x07" + bytes(12) + struct.pack("<L", 1) + data[end:end + 8] + b"\xff" * 12 + b"\0\0"
        rar = struct.pack("<HBHH", 0, 0x73, 0, 13) + bytes(6)
        for name, x, want in (
                ("온전한 zip", data, True), ("설명이 붙은 zip", data[:-2] + b"\x05\x00hello", True), ("뒤가 잘린 zip", data[:cut], False), ("앞이 잘린 zip", data[cut:], False),
                ("다른 압축의 끝", b"PK\x03\x04" + data[cut:], False), ("나눈 zip 의 마지막", data[:end + 4] + b"\x01\x00\x01\x00" + data[end + 8:], False),
                ("큰 zip", far, True), ("나눈 큰 zip", far.replace(struct.pack("<L", 1) + b"PK\x05\x06", struct.pack("<L", 3) + b"PK\x05\x06"), False),
                ("온전한 rar4", b"Rar!\x1a\x07\x00" + rar, True), ("나눈 rar4", b"Rar!\x1a\x07\x00" + rar.replace(b"\x73\x00", b"\x73\x01"), False),
                ("온전한 rar5", b"Rar!\x1a\x07\x01\x00" + bytes(4) + bytes([3, 1, 0, 0]), True), ("나눈 rar5", b"Rar!\x1a\x07\x01\x00" + bytes(4) + bytes([3, 1, 0, 1]), False),
                ("덧붙은 것이 있는 rar5", b"Rar!\x1a\x07\x01\x00" + bytes(4) + bytes([5, 1, 1, 0x81, 1, 4]), True),
                ("이름까지 잠근 rar5", b"Rar!\x1a\x07\x01\x00" + bytes(4) + bytes([3, 4, 0, 0]), False), ("잘린 rar5", b"Rar!\x1a\x07\x01\x00", False),
                ("짧은 7z", b"7z\xbc\xaf\x27\x1c", False), ("빈 파일", b"", False), ("앞이 잘린 tar", tarred(FILES)[512:], False), ("뒤가 잘린 tar", tarred(FILES)[:1024], False)):
            with self.subTest(name):
                self.write({"x": x})
                self.assertIs(pieces.whole(self.path("x")), want)
        self.assertIs(pieces.whole(self.path("없는 파일")), False)

    def test_real_sets_are_not_read_through(self):
        """진짜로 나눈 압축은 앞의 두 조각만 열어 본다 — 조각이 수백 개일 수 있다. 조각이 없는 폴더에서는 아무것도 열지 않는다"""
        seen = []
        with mock.patch.object(pieces, "whole", lambda p, n=1: seen.append(os.path.basename(p))):
            got = pieces.find([f"가.7z.{i:03d}" for i in range(1, 400)] + ["나.zip", "다.rar", "라.7z.001", "마.csv", "바.r00"], self.d)
            self.assertEqual((len(got), seen), (400, ["가.7z.001", "가.7z.002", "바.r00"]))


class InsideTest(Scans):
    """압축·메일 안에 든 조각"""
    def test_year_in_the_name(self):
        """압축·메일 안에서도 해를 붙인 이름은 보통 압축으로"""
        files = {"백업.zip.2025": zipped({"가.csv": TXT}), "백업.zip.2026": zipped({"가.csv": TXT})}
        msg = EmailMessage()
        msg.set_content("붙임")
        for n, x in files.items():
            msg.add_attachment(x, maintype="application", subtype="octet-stream", filename=n)
        self.write({"a.zip": zipped(files), "a.tar": tarred(files), "a.eml": msg.as_bytes()})
        if HAVE_7Z:
            self.seven("a.7z", files)
        got = self.go()
        self.assertEqual({n: f["counts"].get("mobile") for n, f in got.items() if n[:2] == "a."}, dict.fromkeys(["a.zip", "a.tar", "a.eml"] + ["a.7z"] * HAVE_7Z, 4))

    def test_boxes(self):
        data = zipped(FILES)
        half = len(data) // 2 + 1
        files = {"가.zip.001": data[:half], "가.zip.002": data[half:], "나.7z.002": data[half:], "명부.csv": TXT, "다.zip.001": data}
        msg = EmailMessage()
        msg.set_content("붙임을 확인하세요")
        for n, x in files.items():
            msg.add_attachment(x, maintype="application", subtype="octet-stream", filename=n)
        self.write({"a.zip": zipped(files), "a.tar": tarred(files), "a.eml": msg.as_bytes()})
        want = {"a.zip": [("가.zip.001", f"여러 조각으로 나눈 압축(조각 2개) — {pieces.CANNOT}"), ("나.7z.002", f"여러 조각으로 나눈 압축(조각 1개, 첫 조각 없음) — {pieces.CANNOT}")]}
        want["a.eml"] = [(f"첨부 '{n}'", why) for n, why in want["a.zip"]]
        want["a.tar"] = [("가.zip.001", pieces.LONE), ("나.7z.002", pieces.LONE)]       # 차례로 읽어 조각 수를 미리 알 수 없음
        if HAVE_7Z:
            self.seven("a.7z", files)
            want["a.7z"] = want["a.zip"]
        got = self.go()
        for name, said in want.items():
            with self.subTest(name):
                self.assertEqual((got[name]["counts"].get("mobile"), notes(got[name])), (306, said))


@unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
class RarSetTest(Scans):
    """rar 는 앞 조각을 열면 같은 폴더의 다음 조각을 이어 읽는다 — 조각마다 따로 검사해 같은 값을 여러 번 알렸음"""
    PARTS = [f"자료.part{n}.rar" for n in (1, 2, 3)]

    def make(self, names, *without):
        rar_set([self.path(n) for n in names], FILES)
        for n in without:
            os.remove(self.path(n))

    def test_whole_set(self):
        for names in (self.PARTS, ["옛.rar", "옛.r00", "옛.r01"]):
            self.make(names)
        got = self.go()
        self.assertEqual(sorted(got), ["옛.rar", "자료.part1.rar"])
        for f in got.values():
            self.assertEqual((f["counts"]["mobile"], notes(f), f["pieces"]), (304, [], 3))
            self.assertIn("010-2345-6789", self.shown(f["name"]))
        self.assertIn("조각 3개를 함께 검사함", exporter._note(got["옛.rar"]))
        row = next(r for r in self.sc.file_rows() if r["name"] == "옛.rar")
        self.assertEqual(row["pieces"], 3)

    def test_missing_pieces(self):
        self.make(self.PARTS, self.PARTS[1])                                      # 가운데가 없음: 앞과 뒤를 따로 읽음
        got = self.go()
        a, b = got[self.PARTS[0]], got[self.PARTS[2]]
        self.assertEqual(notes(a), [("나.csv", sevenzip.TORN), ("(뒷부분)", f"조각 파일이 없어 읽지 못함 ({self.PARTS[1]})")])
        self.assertEqual(notes(b), [("(앞부분)", "앞 조각이 없어 읽지 못함"), ("나.csv", sevenzip.TORN)])
        self.assertTrue(a["counts"]["mobile"] > 90 and b["counts"]["mobile"] > 90)
        self.assertEqual((a.get("pieces"), b.get("pieces")), (None, None))

    def test_later_piece_chosen_alone(self):
        self.make(self.PARTS)
        got = self.go(self.PARTS[1])
        self.assertEqual(got[self.PARTS[1]]["message"], f"여러 조각으로 나눈 압축의 2번째 조각 — 앞 조각({self.PARTS[0]})을 검사할 때 함께 읽음")

    def test_other_piece_changed(self):
        """첫 조각이 그대로여도 함께 읽는 조각이 바뀌었으면 지난 결과를 다시 쓰지 않는다"""
        self.make(self.PARTS)
        self.go(reuse_unchanged=True)
        old = {"fingerprint": self.sc.fingerprint, "files": self.sc.files}
        os.remove(self.path(self.PARTS[2]))
        sc = Scanner()
        sc.start([self.d], dict(settings.defaults(), workers=1, ocr_enabled=False, reuse_unchanged=True), previous=old)
        sc.wait()
        self.assertEqual([(f.get("reused"), f["pieces"], notes(f)[-1][0]) for f in sc.files], [(None, 2, "(뒷부분)")])


if __name__ == "__main__":
    unittest.main()
