"""지우기와 암호 보관이 도중에 막히거나 끊겨도, 내용만 잃거나 모르는 채로 남는 것이 없어야 한다 (D-262). 값은 모두 합성.

- 이름을 지울 수 없는 파일(다른 프로그램이 열고 있음, 지울 권한이 없는 폴더)은 내용도 건드리지 않는다.
- 덮어쓰는 도중에 프로그램이 꺼지면 다음에 켤 때 마저 지우고 조치 이력을 남긴다.
- 암호 압축 파일을 디스크까지 내려쓴 다음에 원본을 지운다. 압축 파일은 없는 이름으로만 새로 만든다.
"""
from __future__ import annotations

import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.dirname(os.path.abspath(__file__))]

import test_actions  # noqa: E402
from pii import actions as A, tempfiles  # noqa: E402

TXT = "성명,휴대전화\n박서연,010-2345-6789\n한도윤,010-4567-8901\n"
PW = "Secret#2026"

# 지우는 도중 정해 둔 자리에서 프로그램이 꺼진다: 실행할 폴더, 지울 파일, 꺼질 자리
CHILD = """
import os, sys
sys.path.insert(0, sys.argv[1])
from pii import actions as A
at, real = sys.argv[3], A.overwrite_passes
die = lambda *a, **k: os._exit(9)
def half(fh, size, on_bytes=None, sync=None):
    fh.write(b"\\xff" * (size // 2))
    die()
if at == "start":
    A.os.rename = A.os.replace = lambda a, b, r=A.os.replace: die() if os.path.basename(b).startswith("~pis") else r(a, b)
elif at in ("renamed", "half"):
    A.overwrite_passes = half if at == "half" else die
elif at == "wiped":
    A.log_action = die
elif at == "logged":
    A.os.remove = die
A.wipe_file(sys.argv[2])
"""


class Base(unittest.TestCase):
    _w, _scan = test_actions.ActionsTest._w, test_actions.ActionsTest._scan

    def setUp(self):
        import app
        with mock.patch.object(app, "_cleanup_temp", lambda: None):      # 켤 때 하는 정리는 시험에서 직접 부른다
            test_actions.ActionsTest.setUp(self)

    def tearDown(self):
        test_actions.ActionsTest.tearDown(self)

    def _read(self, p):
        with open(p, encoding="utf-8") as fh:
            return fh.read()

    def _marks(self):
        d = os.path.join(self.appdata, "PI-SCAN")
        return [n for n in os.listdir(d) if n.startswith("wiping")] if os.path.isdir(d) else []

    def _press(self, name, action="wipe"):
        f = next(f for f in self.api._scanner.files if f["name"] == name)
        return self.api.act_files([f["index"]], action, "", [f["path"]])["results"][0]


class NameFirstTest(Base):
    """내용을 없애기 전에 이름부터 바꿔 본다 — 지울 수 없는 파일이면 거기서 멈춘다"""

    def _held(self, p):
        """다른 프로그램이 읽기·쓰기는 허락하고 지우기는 허락하지 않은 채 열고 있는 것처럼"""
        if os.name != "nt":
            real = os.rename

            def rename(a, b):
                if os.path.realpath(a) == os.path.realpath(p):
                    raise PermissionError(13, "Permission denied")
                return real(a, b)
            m = mock.patch.object(os, "rename", rename)
            r = mock.patch.object(os, "replace", rename)
            m.start(), r.start()
            return lambda: (m.stop(), r.stop())
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = ctypes.c_void_p
        h = k.CreateFileW(p, 0x80000000, 3, None, 3, 0, None)         # 읽기로 엶, 읽기·쓰기 공유(지우기 공유 없음), 있는 파일만
        self.assertNotIn(h, (None, ctypes.c_void_p(-1).value))
        return lambda: k.CloseHandle(ctypes.c_void_p(h))

    def test_file_open_elsewhere_is_not_touched(self):
        """전에는 내용을 없앤 뒤에야 이름을 지울 수 없음을 알아, 0바이트 파일만 남기고 '삭제하지 못했습니다'라고 했다"""
        p = self._w("명부.csv", TXT)
        self._scan()
        with open(p, "rb") as fh:
            whole = fh.read()
        let_go = self._held(p)
        try:
            for _ in range(2):                                          # 다시 눌러도 '검사한 뒤 바뀜'이 되지 않는다
                r = self._press("명부.csv")
                self.assertEqual((r["ok"], r.get("changed")), (False, None), r)
                self.assertIn("그대로 있습니다", r["error"])
        finally:
            let_go()
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), whole)
        self.assertEqual((os.listdir(self.tmp), self._marks()), (["명부.csv"], []))
        self.assertEqual([h["result"] for h in A.history()], ["실패", "실패"])
        self.assertTrue(self._press("명부.csv")["ok"])                    # 닫고 다시 누르면 지워진다
        self.assertEqual((os.listdir(self.tmp), self._marks()), ([], []))

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "리눅스·맥의 일반 계정에서만 — 관리자는 권한이 없는 폴더에서도 지울 수 있음")
    def test_folder_without_the_right_to_delete(self):
        p = self._w("명부.csv", TXT)
        os.chmod(self.tmp, 0o555)
        self.addCleanup(os.chmod, self.tmp, 0o755)
        with self.assertRaises(A.ActionError) as e:
            A.wipe_file(p)
        self.assertIn("그대로 있습니다", str(e.exception))
        self.assertEqual(self._read(p), TXT)

    def test_stopped_while_overwriting(self):
        """덮어쓰다가 디스크 오류로 멈추면 이름을 돌려놓고, 일부가 없어졌다고 알린다. 다시 누를 수 있다."""
        self._w("명부.csv", TXT)
        self._scan()

        def broken(fh, size, on_bytes=None, sync=None):
            fh.write(b"\x00" * 10)
            on_bytes(10)
            raise OSError(errno.EIO, "Input/output error")
        with mock.patch.object(A, "overwrite_passes", broken):
            r = self._press("명부.csv")
        self.assertEqual((r["ok"], os.listdir(self.tmp), self._marks()), (False, ["명부.csv"], []))
        self.assertIn("일부는 이미 없어졌", r["error"])
        self.assertEqual(A.history()[-1]["result"], "일부 완료")
        self.assertTrue(self._press("명부.csv")["ok"])
        self.assertEqual(os.listdir(self.tmp), [])

    def test_nothing_overwritten_yet(self):
        """한 글자도 덮어쓰지 못했으면 파일은 그대로다"""
        p = self._w("명부.csv", TXT)
        with mock.patch.object(A, "overwrite_passes", side_effect=OSError(errno.EIO, "Input/output error")), self.assertRaises(A.ActionError) as e:
            A.wipe_file(p)
        self.assertNotIn("없어졌", str(e.exception))
        self.assertEqual((self._read(p), os.listdir(self.tmp), self._marks()), (TXT, ["명부.csv"], []))

    def test_empty_name_is_removed_next_time(self):
        """내용은 없앴는데 바꾼 이름을 다른 프로그램이 잡고 있으면, 지운 것으로 알리고 빈 파일은 다음에 켤 때 지운다"""
        self._w("명부.csv", TXT)
        self._scan()
        real = os.remove

        def held(p, *a, **k):
            if os.path.basename(p).startswith("~pis"):
                raise PermissionError(13, "Permission denied")
            return real(p, *a, **k)
        with mock.patch.object(os, "remove", held):
            self.assertTrue(self._press("명부.csv")["ok"])
        left = os.listdir(self.tmp)
        self.assertEqual([(len(left), os.path.getsize(os.path.join(self.tmp, left[0])))], [(1, 0)])
        self.assertEqual(len(self._marks()), 1)
        with mock.patch.object(tempfiles, "alive", lambda mark: False):       # 그 프로그램이 끝난 뒤 다시 켬
            A.finish_wipes()
        self.assertEqual((os.listdir(self.tmp), self._marks()), ([], []))
        self.assertEqual([h["result"] for h in A.history()], ["완료"])         # 지웠다고 이미 적었으므로 또 적지 않음

    def test_name_cannot_be_given_back(self):
        """이름을 돌려놓지도 못하면 지금 무슨 이름인지 알리고, 다시 켤 때 돌려놓거나(건드리지 않은 것) 마저 지운다(일부를 없앤 것)"""
        real = os.rename

        def one_way(a, b):
            if os.path.basename(a).startswith("~pis"):
                raise OSError(errno.EIO, "Input/output error")
            return real(a, b)

        def broken(fh, size, on_bytes=None, sync=None):
            fh.write(b"\x00" * 10)
            on_bytes(10)
            raise OSError(errno.EIO, "Input/output error")
        for hit, said, after in ((broken, "마저 지웁니다", []), (OSError(errno.EIO, "Input/output error"), "돌려놓습니다", ["명부.csv"])):
            with self.subTest(said):
                p = self._w("명부.csv", TXT)
                with mock.patch.object(os, "rename", one_way), mock.patch.object(A, "overwrite_passes", side_effect=hit), self.assertRaises(A.ActionError) as e:
                    A.wipe_file(p)
                left = os.listdir(self.tmp)
                self.assertIn(said, str(e.exception))
                self.assertIn(left[0], str(e.exception))
                with mock.patch.object(tempfiles, "alive", lambda mark: False):
                    A.finish_wipes()
                self.assertEqual((os.listdir(self.tmp), self._marks()), (after, []))
        self.assertEqual(self._read(p), TXT)

    def test_new_file_appears_while_stopped(self):
        """지우다 멈춘 사이 같은 이름의 새 파일이 생겼으면 무슨 이름으로 돌려놓았는지 알리고, 새 파일은 다시 눌러도 지우지 않는다"""
        def stop(after):
            def passes(fh, size, on_bytes=None, sync=None):
                if after:
                    fh.write(b"\x00" * 10)
                    on_bytes(10)
                self._w("명부.csv", "새로 저장한 파일\n")
                raise OSError(errno.EIO, "Input/output error")
            return passes
        for after, said in ((10, "일부는 이미 없어졌"), (0, "그대로 있습니다")):
            with self.subTest(said):
                p = self._w("명부.csv", TXT)
                st = os.stat(p)
                seen = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
                with mock.patch.object(A, "overwrite_passes", side_effect=stop(after)), self.assertRaises(A.ActionError) as e:
                    A.wipe_file(p, seen=seen)
                self.assertIn(said, str(e.exception))
                self.assertIn("'명부(2).csv'", str(e.exception))
                self.assertRaises(A.ScannedChanged, A.wipe_file, p, seen=seen)
                self.assertEqual((self._read(p), sorted(os.listdir(self.tmp)), self._marks()), ("새로 저장한 파일\n", ["명부(2).csv", "명부.csv"], []))
                os.remove(os.path.join(self.tmp, "명부(2).csv"))

    def test_other_stops_are_passed_on(self):
        """파일 오류가 아닌 것(강제로 멈춤 등)은 이름만 돌려놓고 그대로 전한다"""
        p = self._w("명부.csv", TXT)
        with mock.patch.object(A, "overwrite_passes", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt) as e:
            A.wipe_file(p)
        self.assertIsNone(e.exception.__cause__)
        self.assertEqual((self._read(p), os.listdir(self.tmp), self._marks()), (TXT, ["명부.csv"], []))

    def test_file_number_changes_with_the_name(self):
        """FAT32·exFAT(USB 메모리)는 더 긴 이름으로 바꾸면 파일 번호가 달라진다 — 번호만 보면 다른 파일로 알고 하나도 지우지 못한다.
        Windows 에서는 만든 시각까지 같으면 같은 파일로 본다."""
        real = os.lstat

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if not os.path.basename(p).startswith("~pis"):
                return st
            return mock.Mock(**{k: getattr(st, k) for k in ("st_mode", "st_dev", "st_nlink", "st_size", "st_mtime_ns")}, st_ino=st.st_ino + 1)
        for made, done in ((lambda st: 7, True), (lambda st: st.st_ino, False), (lambda st: None, False)):
            with self.subTest(done):
                p = self._w("명부.csv", TXT)
                with mock.patch.object(os, "lstat", lstat), mock.patch.object(A, "_made", made):
                    if done:
                        self.assertTrue(A.wipe_file(p)["ok"])
                    else:
                        self.assertRaises(A.ScannedChanged, A.wipe_file, p)
                self.assertEqual((os.listdir(self.tmp), self._marks()), ([] if done else ["명부.csv"], []))
        self.assertEqual(self._read(p), TXT)

    def test_time_of_creation(self):
        p = self._w("명부.csv", TXT)
        with open(p, "rb") as fh:
            before = A._made(os.fstat(fh.fileno()))
        os.rename(p, p + ".긴 이름으로 바꾼 것")
        self.assertEqual((bool(before), A._made(os.lstat(p + ".긴 이름으로 바꾼 것"))), (os.name == "nt", before))

    def test_time_zero(self):
        """고친 시각이 0(1970-01-01)인 파일도 '파일 정보가 없음'이 아니다"""
        for n in ("가.csv", "나.csv"):
            os.utime(self._w(n, TXT), ns=(0, 0))
        self._scan()
        self.assertTrue(self._press("가.csv", "keep")["ok"])
        self.assertTrue(self._press("나.csv")["ok"])
        self.assertEqual(os.listdir(self.tmp), ["가.csv"])


class CutOffTest(Base):
    """지우는 도중에 프로그램이 꺼짐"""

    def _die(self, p, at):
        r = subprocess.run([sys.executable, "-c", CHILD, ROOT, p, at], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 9, r.stderr.decode("utf-8", "replace")[-600:])

    def test_finished_at_next_start(self):
        """'logged' 는 내용을 없애고 이력까지 적은 뒤 — 빈 파일만 지우고 이력은 또 적지 않는다"""
        for at in ("renamed", "half", "wiped", "logged"):
            with self.subTest(at):
                p = self._w(f"명부-{at}.csv", TXT * 50)
                A.mark_location(p, "mobile", "2행, 열 '휴대전화'", "010-****-6789")
                before = len(A.history())
                self._die(p, at)
                self.assertFalse(os.path.exists(p))
                self.assertEqual((A.finish_wipes(), os.listdir(self.tmp), self._marks()), (1, [], []))
                h = A.history()[before:]
                self.assertEqual([(x["action"], x["result"], x["path"]) for x in h], [("wipe", "완료", p)])
                self.assertEqual("꺼져" in h[0]["detail"], at != "logged")
                self.assertEqual(A.load()["locations"], [])                    # 지운 파일의 답 기록도 함께 지움 (D-240)
                self.assertEqual(A.finish_wipes(), 0)

    def test_not_started(self):
        """이름을 바꾸기 전에 꺼졌으면 파일은 그대로이고, 다음에 켜도 지우지 않는다"""
        p = self._w("명부.csv", TXT)
        self._die(p, "start")
        self.assertEqual(len(self._marks()), 1)
        self.assertEqual((A.finish_wipes(), self._read(p), self._marks(), A.history()), (0, TXT, [], []))

    def test_other_name_of_the_same_content(self):
        """내용을 함께 쓰는 이름(하드 링크)이었으면 마저 지울 때도 그 이름만 없앤다"""
        keep = self._w("원본.csv", TXT)
        p = os.path.join(self.tmp, "명부.csv")
        os.link(keep, p)
        self._die(p, "logged")
        self.assertEqual(len(os.listdir(self.tmp)), 2)
        self.assertEqual((A.finish_wipes(), os.listdir(self.tmp), self._read(keep)), (1, ["원본.csv"], TXT))

    def test_kept_copy_is_named(self):
        """암호 보관을 하다가 원본을 지우는 도중에 꺼졌으면 이력에 암호 압축 파일의 이름도 남긴다"""
        self._w("명부.csv", TXT)
        code = CHILD.replace("A.wipe_file(sys.argv[2])", f"A.encrypt_files([sys.argv[2]], {PW!r}, reason='보존 기간이 남음')")
        r = subprocess.run([sys.executable, "-c", code, ROOT, os.path.join(self.tmp, "명부.csv"), "half"], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 9, r.stderr.decode("utf-8", "replace")[-600:])
        self.assertEqual((A.finish_wipes(), os.listdir(self.tmp)), (1, ["명부_암호화.zip"]))
        self.assertIn("명부_암호화.zip", A.history()[-1]["detail"])

    def _again(self, **change):
        """남은 표시를 고쳐 쓰고 다시 켬 → (지운 수, 폴더에 있는 이름, 남은 표시 수)"""
        mark = os.path.join(self.appdata, "PI-SCAN", self._marks()[0])
        with open(mark, encoding="utf-8") as fh:
            old = json.load(fh)
        with open(mark, "w", encoding="utf-8") as fh:
            json.dump({**old, **change}, fh)
        return A.finish_wipes(), os.listdir(self.tmp), len(self._marks())

    def test_still_being_wiped(self):
        """아직 지우고 있는 다른 PI-Scan 의 것은 건드리지 않는다"""
        p = self._w("명부.csv", TXT)
        self._die(p, "renamed")
        left = os.listdir(self.tmp)
        self.assertEqual(self._again(owner=tempfiles.me()), (0, left, 1))
        self.assertEqual(self._read(os.path.join(self.tmp, left[0])), TXT)
        self.assertEqual(self._again(owner="1 없는때"), (1, [], 0))

    def test_name_is_given_back(self):
        """이름을 돌려놓으려다 꺼졌거나 그 사이 다른 파일이 된 것은 지우지 않고 이름만 돌려놓는다. 그 이름이 또 생겼으면 덮어쓰지 않는다."""
        for change, new in (({"back": True}, False), ({"size": 1}, False), ({"back": True}, True)):
            with self.subTest(change, new=new):
                p = self._w("명부.csv", TXT)
                self._die(p, "renamed")
                if new:
                    self._w("명부.csv", "새 파일\n")
                self.assertEqual(self._again(**change), (0, ["명부.csv"] + ["명부(2).csv"] * new if not new else os.listdir(self.tmp), 0))
                self.assertEqual(self._read(os.path.join(self.tmp, "명부(2).csv" if new else "명부.csv")), TXT)
                self.assertEqual(self._read(p), "새 파일\n" if new else TXT)
                self.assertEqual((A.history()[-1]["path"], A.history()[-1]["result"]), (p, "보류"))

    def test_broken_mark(self):
        """우리가 적은 것이 아니거나 깨진 표시는 아무것도 하지 않는다"""
        self._w("명부.csv", TXT)
        d = os.path.join(self.appdata, "PI-SCAN")
        os.makedirs(d, exist_ok=True)
        for k, text in enumerate(("", "[]", "{}", '{"owner": "x"}', '{"owner": 5, "path": "a"}')):
            with open(os.path.join(d, f"wiping-{k:016x}.json"), "w") as fh:
                fh.write(text)
        self.assertEqual((A.finish_wipes(), os.listdir(self.tmp)), (0, ["명부.csv"]))

    def test_disk_not_connected_now(self):
        """빼 둔 디스크의 파일이면 표시를 남겨 두었다가 다시 꽂고 켤 때 지운다"""
        p = self._w("명부.csv", TXT)
        self._die(p, "half")
        away = self.tmp + "-뺌"
        os.rename(self.tmp, away)
        try:
            self.assertEqual((A.finish_wipes(), len(self._marks()), A.history()), (0, 1, []))
        finally:
            os.rename(away, self.tmp)
        self.assertEqual((A.finish_wipes(), os.listdir(self.tmp), self._marks()), (1, [], []))


class Full(io.FileIO):
    """1,000바이트를 쓰면 가득 차는 디스크"""
    def write(self, b):
        if self.tell() + len(b) > 1000:
            raise OSError(errno.ENOSPC, "No space left on device")
        return super().write(b)


class EncryptTest(Base):
    def _zips(self):
        return sorted(n for n in os.listdir(self.tmp) if n.endswith(".zip"))

    def _names(self, z):
        import pyzipper
        with pyzipper.AESZipFile(z) as f:
            return f.namelist()

    def test_archive_reaches_the_disk_first(self):
        """원본을 지우기 전에 압축 파일을 디스크까지 내려쓴다 — 그 사이 전원이 끊기면 원본은 없고 압축 파일은 0바이트였다"""
        for bundle in (False, True):
            with self.subTest(bundle=bundle):
                for n in ("가.csv", "나.csv"):
                    self._w(n, TXT)
                seen, sync, wipe = [], os.fsync, A.wipe_file

                def fsync(fd):
                    sync(fd)
                    st = os.fstat(fd)
                    seen.append((st.st_ino, st.st_size))

                def wipe_file(p, *a, **k):
                    for z in self._zips():
                        st = os.stat(os.path.join(self.tmp, z))
                        self.assertIn((st.st_ino, st.st_size), seen, "압축 파일을 내려쓰기 전에 원본을 지움")
                    return wipe(p, *a, **k)
                with mock.patch.object(os, "fsync", fsync), mock.patch.object(A, "wipe_file", wipe_file):
                    r = A.encrypt_files([os.path.join(self.tmp, n) for n in ("가.csv", "나.csv")], PW, bundle)
                self.assertEqual(([x["ok"] for x in r], len(self._zips())), ([True, True], 1 if bundle else 2))
                for z in self._zips():
                    os.remove(os.path.join(self.tmp, z))

    def test_cannot_reach_the_disk(self):
        """내려쓰지 못했으면 보관하지 못한 것 — 원본을 지우지 않고, 만들던 압축 파일은 남기지 않는다"""
        p, sync = self._w("가.csv", TXT), os.fsync

        def fsync(fd):
            if any(os.path.samestat(os.fstat(fd), os.stat(os.path.join(self.tmp, z))) for z in self._zips()):
                raise OSError(errno.EIO, "Input/output error")
            sync(fd)
        with mock.patch.object(os, "fsync", fsync):
            r = A.encrypt_files([p], PW)[0]
        self.assertFalse(r["ok"])
        self.assertIn("Input/output error", r["error"])
        self.assertEqual((os.listdir(self.tmp), self._read(p)), (["가.csv"], TXT))

    def test_same_name_appears_while_opening(self):
        """이름을 고른 뒤 여는 사이 다른 프로그램이 같은 이름을 만들면 그 파일을 덮어쓰지 않고 다음 이름을 쓴다"""
        p, real, made = self._w("가.csv", TXT), A._unique, []

        def unique(*a):
            out = real(*a)
            if len(made) < 2:                     # 처음 두 이름은 고르자마자 다른 프로그램이 만든다
                made.append(out)
                with open(out, "w", encoding="utf-8") as fh:
                    fh.write("다른 프로그램이 만든 파일")
            return out
        with mock.patch.object(A, "_unique", unique):
            r = A.encrypt_files([p], PW)[0]
        self.assertTrue(r["ok"], r)
        self.assertEqual([self._read(x) for x in made], ["다른 프로그램이 만든 파일"] * 2)
        self.assertNotIn(r["zip"], made)

    def test_names_that_become_one_when_unpacked(self):
        """Windows 에서 풀면 같은 이름이 되는 것(대소문자, 자음과 모음을 나눠 적은 한글)은 다른 이름을 준다"""
        paths = []
        for k, n in enumerate(("Report.txt", "report.txt", "명부.txt", "\u1106\u1167\u11bc\u1107\u116e.txt", "REPORT.TXT")):
            d = os.path.join(self.tmp, str(k))
            os.mkdir(d)
            paths.append(os.path.join(d, n))
            with open(paths[-1], "w", encoding="utf-8") as fh:
                fh.write(TXT + str(k))
        r = A.encrypt_files(paths, PW, True)
        self.assertTrue(all(x["ok"] for x in r), r)
        got = self._names(r[0]["zip"])
        import unicodedata
        self.assertEqual(len({unicodedata.normalize("NFC", n).casefold() for n in got}), 5, got)
        self.assertEqual((got[0], got[2]), ("Report.txt", "명부.txt"))

    def test_disk_is_full(self):
        """디스크가 가득 차면 그렇다고 알린다 — 전에는 '암호화하지 못했습니다 (ValueError)'"""
        p, real = os.path.join(self.tmp, "가.bin"), open
        with open(p, "wb") as fh:
            fh.write(os.urandom(5000))

        def full(path, mode="r", *a, **k):
            return Full(path, mode.replace("b", "")) if str(path).endswith(".zip") and mode[0] in "wx" else real(path, mode, *a, **k)
        with mock.patch("builtins.open", full):
            r = A.encrypt_files([p], PW)[0]
        self.assertFalse(r["ok"])
        self.assertIn("남은 공간이 없", r["error"])
        self.assertEqual((os.listdir(self.tmp), os.path.getsize(p)), (["가.bin"], 5000))

    def test_folder_that_cannot_be_written(self):
        p = self._w("가.csv", TXT)
        real = open

        def deny(path, mode="r", *a, **k):
            if str(path).endswith(".zip") and mode[0] in "wx":
                raise PermissionError(errno.EACCES, "Permission denied")
            return real(path, mode, *a, **k)
        with mock.patch("builtins.open", deny):
            r = A.encrypt_files([p], PW)[0]
        self.assertIn("만들 권한이 없", r["error"])
        self.assertEqual(self._read(p), TXT)


if __name__ == "__main__":
    unittest.main()
