"""압축 안의 파일을 빠뜨리거나 까닭을 잘못 적던 것 (D-254): 7-Zip 의 목록과 푸는 이름, 뒷부분이 잘린 압축, 가득 찬 디스크, 이어서 검사. 값은 합성."""
from __future__ import annotations

import builtins
import errno
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.extractors import sevenzip  # noqa: E402
from pii.extractors.base import NO_SPACE, no_space  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from pii.settings import defaults  # noqa: E402
from test_broken_inner import BAD, ONE, PARTS, TWO, Base, rows  # noqa: E402
from test_rar import HAVE_7Z, TXT, rar5  # noqa: E402

A = "신청인 박서연\n".encode("utf-8")
B = "연락처 044-205-7391\n".encode("utf-8")


def notes(r):
    return [(x["name"], x["reason"]) for x in r.get("zip_skipped") or []]


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as zf:
        for n, data in files.items():
            zf.writestr(n, data)
    return b.getvalue()


def tarred(files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w") as tf:
        for n, data in files.items():
            info = tarfile.TarInfo(n)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return b.getvalue()


class ListingTest(unittest.TestCase):
    """7-Zip 의 목록 글 읽기"""
    def items(self, text, rc=0, err=""):
        done = subprocess.CompletedProcess([], rc, text.replace("\n", "\r\n").encode("utf-8"), err.encode("utf-8"))
        with mock.patch.object(sevenzip, "_run", lambda *a, **k: done), mock.patch.object(sevenzip, "archive_type", lambda p: "7z"), \
                mock.patch.object(sevenzip, "find_7z", lambda: "7z"):
            return sevenzip.list_members("a.7z")

    def test_folder_and_link_marks(self):
        """읽기 전용·숨김 폴더는 'RD'·'HSD' — 첫 글자만 보면 파일로 여겨 폴더 안의 모두를 풀었음"""
        for text, want in (("D", (True, False)), ("RD", (True, False)), ("HSD", (True, False)), ("A", (False, False)), ("RHSA", (False, False)), ("", (False, False)),
                           ("D drwxr-xr-x", (True, False)), ("RD dr-xr-xr-x", (True, False)), ("drwxr-xr-x", (True, False)), ("A -rw-r--r--", (False, False)),
                           ("lrwxrwxrwx", (False, True)), ("A lrwxrwxrwx", (False, True)), ("A_0000D000", (False, False))):
            self.assertEqual(sevenzip._attributes(text), want, text)

    def test_size_of_a_shared_block(self):
        """한 묶음으로 압축한 7z 는 압축된 크기가 첫 파일에만 적힌다 — 뒤의 파일은 압축 폭탄인지 보지 않았음"""
        got = self.items("Path = 가.txt\nSize = 60\nPacked Size = 7\nAttributes = A\nEncrypted = -\nBlock = 0\n\n"
                         "Path = 나.txt\nSize = 60\nPacked Size = \nAttributes = A\nEncrypted = -\nBlock = 0\n\n"
                         "Path = 다.txt\nSize = 60\nPacked Size = 9\nAttributes = A\nEncrypted = -\nBlock = 1\n\n"
                         "Path = 빈.txt\nSize = 0\nPacked Size = 0\nAttributes = A\nEncrypted = -\nBlock = \n\n")
        self.assertEqual([(i["path"], i["packed"]) for i in got], [("가.txt", 7), ("나.txt", 7), ("다.txt", 9), ("빈.txt", 0)])

    def test_words_and_marks_in_names(self):
        """안의 파일 이름에 7-Zip 의 오류 글이나 줄 나눔 글자가 있어도 헷갈리지 않는다"""
        names = ["wrong password.txt", "메모 cannot open encrypted archive.txt", "명부\u2028Folder = +\u2028.csv", " 앞뒤 빈칸 ", "시각\x0b.csv"]
        text = "".join(f"Path = {n}\nSize = 5\nPacked Size = 5\nAttributes = A\nEncrypted = -\n\n" for n in names)
        got = self.items(text)
        self.assertEqual([(i["path"], i["dir"], i["size"]) for i in got], [(n, False, 5) for n in names])
        self.assertFalse(got.cut)

    def test_failure(self):
        one = "Path = 가.txt\nSize = 5\nPacked Size = 5\nAttributes = A\nEncrypted = -\n\n"
        self.assertTrue(self.items(one, 2).cut)                               # 뒷부분이 잘린 rar: 거기까지의 목록
        with self.assertRaises(sevenzip.EncryptedArchive):
            self.items("", 2, "\nERROR: C:\\자료\\a.7z : Cannot open encrypted archive. Wrong password?\n")
        with self.assertRaisesRegex(sevenzip.CannotScan, "손상되었거나 열 수 없음"):
            self.items("", 2, "\nERROR: C:\\자료\\Cannot open encrypted archive. Wrong password?.7z : Cannot open the file as [7z] archive\n")


class DiskNameTest(unittest.TestCase):
    """7-Zip 26.06 과 23.01 이 실제로 푼 이름 (Windows 용은 Windows 흉내 환경에서 잰 값)"""
    def test_windows(self):
        for name, want in (("명부.csv", "명부.csv"), ("시각 10:30.csv", "시각 10_30.csv"), ('물음?별*따옴".csv', "물음_별_따옴_.csv"), ("명부.csv.", "명부.csv_"),
                           ("명부.csv ", "명부.csv_"), ("명부.csv. .", "명부.csv___"), ("CON.csv", "_CON.csv"), ("con", "_con"), ("aux .txt", "_aux .txt"),
                           ("COM1.csv", "_COM1.csv"), ("COM.csv", "COM.csv"), ("CONFIG.csv", "CONFIG.csv"), ("lpt0", "_lpt0"), ("..", "_")):
            self.assertEqual(sevenzip.disk_name(name, nt=True), want)
        for name, want in ((r"자료\명부.csv", ("자료", "명부.csv")), ("C:/w/x.csv", ("C_", "w", "x.csv")), (r"..\..\x.csv", ("x.csv",)), ("/w//x.csv", ("w", "x.csv")),
                           (r"nul\x.csv", ("_nul", "x.csv")), (r"폴더.\x.csv", ("폴더_", "x.csv"))):
            self.assertEqual(sevenzip.disk_name(name, nt=True), os.path.join(*want))

    def test_others(self):
        for name, want in (("시각 10:30.csv", "시각 10:30.csv"), ("명부.csv.", "명부.csv."), ("CON.csv", "CON.csv"), (r"a\b.csv", r"a\b.csv"),
                           ("../../x.csv", "x.csv"), ("/w/./x.csv", os.path.join("w", "x.csv")), ("a/..", os.path.join("a", "_"))):
            self.assertEqual(sevenzip.disk_name(name, nt=False), want)

    def test_same_names(self):
        items = [{"path": p} for p in ("가.csv", "나.csv", "가.csv", "가.csv", "폴더.v1/메모", "폴더.v1/메모", ".숨김", ".숨김")]
        got = sevenzip._places(items, {i["path"] for i in items})
        in_folder = [os.path.join("폴더.v1", n) for n in ("메모", "메모_1")]
        self.assertEqual([got[k] for k in range(8)], ["가.csv", "나.csv", "가_1.csv", "가_2.csv", *in_folder, ".숨김", ".숨김_1"])


@unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
class SevenZipNamesTest(Base):
    def read(self, r):
        self.assertEqual(r["status"], "detected", r["message"])
        self.assertEqual(notes(r), [])
        return r["counts"]["mobile"]

    def test_unusual_names(self):
        """이름을 7-Zip 의 규칙대로 견주지 않으면 풀어 놓고도 찾지 못한다. 줄 앞뒤의 빈칸은 목록 파일에서 떨어져 나갔음"""
        names = [" 앞 빈칸.csv", "끝 점.csv.", "끝 빈칸.csv ", "시각 10:30.csv", "CON.csv", "명부\u2028.csv", "a;b#c.csv", "-xr.csv", "@목록.csv", '따옴"표.csv',
                 "wrong password.csv", "자료/../../밖.csv"]
        p = self.path("a.rar")
        rar5(p, [(n, TXT, 0, "", 0x20) for n in names])
        self.assertEqual(self.read(self.scan(p)), 2 * len(names))

    def test_line_break_in_a_name(self):
        """이름에 줄바꿈이 든 파일은 7-Zip 에 넘길 수 없어 못 꺼냈다고 알린다. 맥이 만드는 빈 'Icon\\r' 은 읽을 것이 없으니 알리지 않는다"""
        p = self.path("a.rar")
        rar5(p, [("줄\n바꿈.csv", TXT, 0, "", 0x20), ("Icon\r", b"", 0, "", 0x20), ("기준.csv", TXT, 0, "", 0x20)])
        r = self.scan(p)
        self.assertEqual((r["counts"]["mobile"], notes(r)), (2, [("줄_바꿈.csv", "꺼내지 못함")]))

    def test_same_name_twice(self):
        """이름이 같은 두 파일은 뒤의 것이 앞의 것을 덮어써, 하나는 읽지 못하고 하나는 두 번 읽었다"""
        p = self.path("a.rar")
        rar5(p, [("명부.csv", rows(3, 11), 0, "", 0x20), ("명부.csv", rows(5, 71), 0, "", 0x20)])
        self.assertEqual(self.read(self.scan(p)), 8)

    def test_read_only_folder(self):
        """폴더 표시를 알아보지 못하면 폴더 이름으로 안의 파일까지 모두 풀어, 크기 상한을 넘는 파일도 임시 폴더에 풀렸다"""
        src = tempfile.mkdtemp(dir=self.d)
        self.put(src, {"문서/명부.csv": TXT, "문서/설치.exe": bytes(3000)})
        os.chmod(os.path.join(src, "문서"), 0o500)
        p = self.path("a.7z")
        try:
            subprocess.run([sevenzip.find_7z(), "a", "-bd", "-y", p, "문서"], cwd=src, check=True, stdout=subprocess.DEVNULL)
        finally:
            os.chmod(os.path.join(src, "문서"), 0o700)
        self.assertEqual([(i["path"].replace("\\", "/"), i["dir"]) for i in sevenzip.list_members(p)][0], ("문서", True))
        seen, run = [], sevenzip._run_watched

        def look(args, timeout, folder, *a, **k):
            got = run(args, timeout, folder, *a, **k)
            seen.extend(n for _, _, names in os.walk(os.path.join(folder, "x")) for n in names)
            return got
        with mock.patch.object(sevenzip, "_run_watched", look):
            self.assertEqual(self.scan(p)["counts"]["mobile"], 2)
        self.assertEqual(seen, ["명부.csv"])


class TrailingDotTest(Base):
    """'명부.csv.' 처럼 이름 끝에 점이나 빈칸이 붙은 파일도 표로 읽는다 — 확장자를 몰라 조용히 건너뛰었음"""
    def test_all_boxes(self):
        files = {"명부.csv.": TXT, "명부.csv ": TXT}
        msg = EmailMessage()
        msg.set_content("붙임을 확인하세요")
        for n, data in files.items():
            msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=n)
        boxes = {"a.zip": zipped(files), "a.tar": tarred(files), "a.eml": msg.as_bytes()}
        for name, data in boxes.items():
            with self.subTest(name):
                p = self.path(name)
                with open(p, "wb") as fh:
                    fh.write(data)
                self.assertEqual(self.scan(p)["counts"].get("mobile"), 4)


class TailTest(Base):
    """뒷부분이 잘렸거나 깨진 압축: 읽을 수 있는 데까지 읽고, 뒤를 못 읽었다고 알린다"""
    def put_tar(self, change):
        p = self.path("a.tar")
        with tarfile.open(p, "w") as tf:
            self.put(self.d, PARTS)
            for n in PARTS:
                tf.add(os.path.join(self.d, *n.split("/")), n)
        with tarfile.open(p) as tf:
            at = {m.name: m.offset for m in tf.getmembers()}
        with open(p, "r+b") as fh:
            data = bytearray(fh.read())
            fh.seek(0)
            fh.truncate()
            fh.write(change(data, at))
        r = self.scan(p)
        self.assertEqual(r["status"], "detected", r["message"])
        return r["counts"]["mobile"], notes(r)

    def test_tar(self):
        def flip(data, at):
            data[at[BAD] + 100] ^= 1                                          # 머리 정보 한 바이트
            return data
        got, said = self.put_tar(flip)
        self.assertEqual((got, [n for n, _ in said]), (3, ["(뒷부분)"]))
        self.assertIn("손상되어 읽지 못함", said[0][1])
        got, said = self.put_tar(lambda data, at: data[:at[TWO] + 200])       # 머리 정보 가운데에서 잘림
        self.assertEqual((got, [n for n, _ in said]), (903, ["(뒷부분)"]))
        got, said = self.put_tar(lambda data, at: data[:at[TWO]])             # 파일과 파일 사이에서 잘림 — 끝 표시가 없는 것으로만 안다
        self.assertEqual((got, [n for n, _ in said]), (903, ["(뒷부분)"]))
        self.assertIn("끝 표시가 없음", said[0][1])
        self.assertEqual(self.put_tar(lambda data, at: data), (907, []))

    @unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
    def test_rar(self):
        p = self.path("a.rar")
        rar5(p, [(n, data, 0, "", 0x20) for n, data in PARTS.items()])
        with open(p, "r+b") as fh:
            fh.truncate(fh.read().index(PARTS[TWO]) - 5)                      # 셋째 파일의 머리 정보에서 잘림
        r = self.scan(p)
        self.assertEqual((r["status"], r["counts"]["mobile"], notes(r)), ("detected", 903, [("(뒷부분)", sevenzip.TAIL)]), r["message"])


@unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
class ReasonTest(Base):
    def test_damage_is_not_drm(self):
        """7-Zip 이 깨졌다고 알린 파일을 'DRM 등으로 암호화'로 적지 않는다"""
        p = self.path("a.rar")
        rar5(p, [(n, data, 0, "", 0x20) for n, data in PARTS.items()])
        with open(p, "r+b") as fh:
            at = fh.read().index(PARTS[BAD])
            fh.seek(at + 100)
            fh.write(bytes((i * 73 + i // 256 * 31) % 256 for i in range(len(PARTS[BAD]) - 200)))
        r = self.scan(p)
        self.assertEqual((r["counts"]["mobile"], notes(r)), (7, [(BAD, sevenzip.BROKEN)]))

    def test_full_disk(self):
        """임시 폴더가 있는 디스크가 가득 찬 것을 '손상'으로 적으면 사용자가 엉뚱한 일을 한다"""
        p = self.seven("a.7z", PARTS, "-mx0", "-ms=off")

        def full(path, mode="r", *a, **k):
            if "w" in mode:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
            return builtins.open(path, mode, *a, **k)
        with mock.patch.object(sevenzip, "open", full, create=True):
            r = self.scan(p)
        self.assertEqual((r["status"], r["message"]), ("cannot", f"{NO_SPACE} 검사하지 못함"))
        run = sevenzip._run_watched

        def half(args, timeout, folder, *a, **k):                              # 둘째 파일을 쓰다가 공간이 없어짐
            run(args, timeout, folder, *a, **k)
            out = os.path.join(folder, "x")
            os.truncate(os.path.join(out, *BAD.split("/")), 700)
            os.remove(os.path.join(out, *TWO.split("/")))
            return 2, False, ("\r\nERROR: There is not enough space on the disk. : " + BAD.replace("/", os.sep) + "\r\n").encode("utf-8")
        with mock.patch.object(sevenzip, "_run_watched", half), mock.patch.object(sevenzip, "_free", lambda d: 0):
            r = self.scan(p)
        self.assertEqual((r["status"], r["counts"]["mobile"]), ("detected", 3))
        self.assertEqual(notes(r), [(BAD, f"{NO_SPACE} 끝까지 꺼내지 못함"), (TWO, f"{NO_SPACE} 꺼내지 못함")])

    def test_unfinished_archive_is_read_again(self):
        """다 읽지 못한 압축은 바뀌지 않았어도 다음 검사에서 다시 읽는다. 다 읽은 압축은 지난 결과를 다시 쓴다."""
        whole = tarred({"가.csv": TXT})
        body = -(-len(whole.rstrip(b"\0")) // 512) * 512                            # 내용까지만 — 끝 표시가 없음
        for data, again in ((whole, True), (whole[:body], False)):
            with self.subTest(len(data)):
                p = self.path("묶음.tar")
                with open(p, "wb") as fh:
                    fh.write(data)
                sc = Scanner()
                sc.start([p], dict(defaults(), workers=1))
                sc.wait(60)
                prev = {"fingerprint": sc.fingerprint, "files": [dict(f) for f in sc.files]}
                self.assertEqual(bool(sc.files[0].get("zip_skipped")), not again, sc.files[0].get("zip_skipped"))
                two = Scanner()
                two.start([p], dict(sc.options, reuse_unchanged=True), previous=prev)
                two.wait(60)
                self.assertEqual(bool(two.files[0].get("reused")), again)

    def test_which_errors_mean_a_full_disk(self):
        full = OSError(errno.ENOSPC, "x")
        nt = OSError(errno.EINVAL, "x")
        nt.winerror = 112
        self.assertEqual([no_space(e) for e in (full, nt, OSError(errno.EACCES, "x"), ValueError("x"))], [True, True, False, False])

    def test_resume_keeps_order_and_unknown_failure(self):
        """이어서 검사해도 안내의 차례가 같고, 어느 파일인지 모르는 실패도 빠지지 않는다"""
        p = self.seven("a.7z", {"1.csv": PARTS[ONE], "2.csv": PARTS[TWO], "3.csv": PARTS[ONE]})
        run = sevenzip._run_watched

        def vague(*a, **k):
            run(*a, **k)
            return 2, False, b"\r\nSystem ERROR:\r\nE_FAIL\r\n"

        def go(ck=None, said=(), stop=None):
            rep = [tuple(x) for x in said]
            s = dict(defaults(), _exceptions={}, ocr_enabled=False, _zip_report=rep, _resumable=True, _resume_ck=ck)
            for seg in sevenzip.extract_7z(p, s):
                if getattr(seg, "ck", None) and seg.ck["next"] == stop:
                    return rep, dict(seg.ck)
            return rep, None
        real = sevenzip._run_watched
        with mock.patch.object(sevenzip, "_run_watched", vague):
            full, _ = go()
            self.assertEqual([n for n, _ in full], ["(이름을 알 수 없는 파일)"])
            for stop in (1, 2):
                said, ck = go(stop=stop)
                with mock.patch.object(sevenzip, "_run_watched", real):       # 다시 풀 때는 남은 파일만 풀어 실패가 없음
                    self.assertEqual(go(ck, said)[0], full)


class BoxTest(Base):
    def test_line_before_is_forgotten_between_archives(self):
        """압축 안의 tar 에 든 압축 두 개: 앞 압축의 이름이 뒤 압축의 업무 번호에 이어져 개인정보로 잡히던 것"""
        two = {"1.zip": zipped({"a.txt": A}), "2.zip": zipped({"a.txt": B})}
        for kind, box in (("zip", zipped(two)), ("tar", tarred(two))):
            with self.subTest(kind):
                p = self.path(f"{kind}.zip")
                with open(p, "wb") as fh:
                    fh.write(zipped({"안." + kind: box}))
                self.assertEqual(self.scan(p)["counts"], {"name": 1})


class ResultFile(unittest.TestCase):
    def test_json_has_no_value_prints(self):
        """나눠 검사한 부분의 보관본(zparts) 안에도 값 지문이 있다 — 결과 파일로 내보내지 않는다 (D-261)."""
        from pii.exporter import _strip
        row = {"type_id": "mobile", "masked": "010-****-6789", "vh": "ab" * 32}
        f = {"path": "a.zip", "findings": [row], "sha": "s", "exc_sig": "e", "zparts": [{"extra": {}, "res": {"findings": [row]}}]}
        self.assertEqual(_strip(f), {"path": "a.zip", "findings": [{"type_id": "mobile", "masked": "010-****-6789"}]})


class ManySkipped(unittest.TestCase):
    def test_count_on_screen_is_not_cut_at_200(self):
        """압축 안에서 읽지 못한 파일이 200개를 넘으면 목록은 200개까지 적지만 수는 모두 알린다 (D-261)."""
        import re
        from pii.scanner import scan_file
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "많음.zip")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("가.txt", "연락처 010-2345-6789")
                for i in range(230):
                    z.writestr(f"깨짐{i}.docx", b"PK\x03\x04" + bytes(40))
            r = scan_file(p, defaults())
        self.assertEqual(len(r["zip_skipped"]), 200)
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "app.js"), encoding="utf-8") as fh:
            rx = re.search(r"const zipMissed = .*?/(.+?)/\.exec", fh.read())
        self.assertTrue(rx, "화면이 안내 글에서 수를 읽지 않음")
        self.assertEqual(re.search(rx[1], r["message"])[1], "230")


if __name__ == "__main__":
    unittest.main()
