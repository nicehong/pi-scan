"""내용을 다른 파일과 함께 쓰는 이름(심볼릭 링크·하드 링크)은 덮어쓰지 않는다 (D-239).
덮어쓰면 사용자가 고르지도 검사하지도 않은 폴더의 파일까지 비게 된다. 값은 모두 합성."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_actions  # noqa: E402
from pii import actions as A  # noqa: E402

TXT = "성명,휴대전화\n박서연,010-2345-6789\n한도윤,010-4567-8901\n"
PW = "Secret#2026"


def _can_symlink() -> bool:
    d = tempfile.mkdtemp()
    try:
        os.symlink(os.path.join(d, "a"), os.path.join(d, "b"))
        return os.path.islink(os.path.join(d, "b"))
    except (OSError, NotImplementedError):          # Windows 는 관리자 권한이나 개발자 모드가 있어야 만들 수 있음
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _can_list_names() -> bool:
    """하드 링크의 다른 이름을 알려 주는 기능이 있는 곳 (Windows)"""
    if os.name != "nt":
        return False
    import ctypes
    return hasattr(ctypes.WinDLL("kernel32"), "FindFirstFileNameW")


SYM = _can_symlink()
NAMES = _can_list_names()


class Base(unittest.TestCase):
    _w, _scan = test_actions.ActionsTest._w, test_actions.ActionsTest._scan

    def setUp(self):
        test_actions.ActionsTest.setUp(self)
        self.out = tempfile.mkdtemp()                                # 검사하지 않는 폴더
        self.orig = os.path.join(self.out, "원본.csv")
        with open(self.orig, "w", encoding="utf-8") as fh:
            fh.write(TXT)

    def tearDown(self):
        test_actions.ActionsTest.tearDown(self)
        shutil.rmtree(self.out, ignore_errors=True)

    def _link(self, kind, name="명부.csv", to=None):
        p = os.path.join(self.tmp, name)
        (os.symlink if kind == "sym" else os.link)(to or self.orig, p)
        return p

    def _read(self, p):
        with open(p, encoding="utf-8") as fh:
            return fh.read()

    def _kinds(self):
        return ("sym", "hard") if SYM else ("hard",)

    def _act(self, action, *names):
        """검사한 뒤 이름 차례대로 골라 조치하고 {이름: 결과}."""
        files = self._scan()
        idx = [files[n]["index"] for n in names]
        r = self.api.act_files(idx, action, "", [files[n]["path"] for n in names])
        self.assertNotIn("error", r)
        self.assertEqual(sorted(x["index"] for x in r["results"]), sorted(idx))
        return {self.api._scanner.files[x["index"]]["name"]: x for x in r["results"]}

    def _msg(self, name):
        return next(f["message"] for f in self.api._scanner.files if f["name"] == name)


class DeleteTest(Base):
    def test_original_outside_is_kept(self):
        """검사하지 않은 폴더에 있는 원본은 그대로 두고, 고른 이름만 없앤다. 내용이 남은 곳을 알려 준다."""
        for action in ("wipe", "recycle"):
            for kind in self._kinds():
                with self.subTest(action=action, kind=kind):
                    p = self._link(kind)
                    x = self._act(action, "명부.csv")["명부.csv"]
                    self.assertTrue(x["ok"])
                    self.assertEqual((x["shared"]["kind"], x["shared"]["n"]), (kind, 1))
                    self.assertNotIn("id", x)
                    self.assertFalse(os.path.lexists(p))
                    self.assertEqual(self._read(self.orig), TXT)
                    self.assertEqual(os.listdir(self.tmp), [])                  # 임시 이름도 남지 않음
                    self.assertIn("그대로 있습니다", self._msg("명부.csv"))
                    self.assertNotIn("완전 삭제함", self._msg("명부.csv"))       # 내용이 남았는데 완전히 지웠다고 하지 않음
                    h = self.api.get_history()[0]
                    self.assertEqual((h["action"], h["result"]), (action, "완료"))
                    self.assertIn("그대로 있음", h["detail"])
                    self.assertNotIn("덮어쓴 뒤", h["detail"])
                    if kind == "sym" or NAMES:
                        self.assertEqual([os.path.normcase(os.path.realpath(n)) for n in x["shared"]["names"]],
                                         [os.path.normcase(os.path.realpath(self.orig))])

    @unittest.skipIf(os.name == "nt", "Windows 는 열어 둔 파일을 지울 수 없어 지운 뒤의 내용을 볼 수 없음")
    def test_ordinary_file_is_still_overwritten(self):
        p = self._w("보통.csv", TXT)
        with open(p, "rb") as keep:                                  # 이름이 없어져도 내용을 볼 수 있게 열어 둠
            x = self._act("wipe", "보통.csv")["보통.csv"]
            self.assertEqual(set(x), {"ok", "index"})
            self.assertEqual(keep.read(), b"")                       # 덮어쓰고 길이를 0으로 만든 뒤 지움
        self.assertIn("완전 삭제함", self._msg("보통.csv"))

    def test_both_names_chosen(self):
        """원본과 링크를 함께 고르면 둘 다 없어지고 내용도 덮어쓴다 — 고른 차례와 관계없이. 남은 곳이 없으니 알림도 없다."""
        for kind in self._kinds():
            for order in (("a.csv", "b.csv"), ("b.csv", "a.csv")):
                with self.subTest(kind=kind, order=order):
                    a = self._w("a.csv", TXT)
                    self._link(kind, "b.csv", a)
                    if os.name != "nt":
                        keep = open(a, "rb")
                        self.addCleanup(keep.close)
                    r = self._act("wipe", *order)
                    self.assertEqual({k: (v["ok"], v.get("shared")) for k, v in r.items()}, {"a.csv": (True, None), "b.csv": (True, None)})
                    self.assertEqual(os.listdir(self.tmp), [])
                    if os.name != "nt":
                        self.assertEqual(keep.read(), b"")
                    self.assertIn("완전 삭제함", self._msg("a.csv"))
                    self.assertIn("완전 삭제함", self._msg("b.csv"))

    def test_two_of_three_names(self):
        """이름 셋 가운데 둘만 고르면 남은 하나는 그대로이고, 두 결과 모두 남은 곳이 있다고 알린다."""
        self._link("hard", "a.csv")
        self._link("hard", "b.csv")
        r = self._act("wipe", "a.csv", "b.csv")
        self.assertEqual({k: v["shared"]["n"] for k, v in r.items()}, {"a.csv": 2, "b.csv": 1})
        self.assertEqual(self._read(self.orig), TXT)

    def test_recycle_both_names(self):
        a = self._w("a.csv", TXT)
        self._link("hard", "b.csv", a)
        r = self._act("recycle", "a.csv", "b.csv")
        self.assertEqual([v.get("shared") for v in r.values()], [None, None])

    @unittest.skipIf(os.name == "nt", "Windows 에서는 test_original_outside_is_kept 가 진짜 기능으로 확인")
    def test_own_name_is_not_another_file(self):
        """경로를 다르게 적어도(짧은 이름·가상 드라이브처럼 실제 이름과 다른 경로) 자기 자신을 '다른 파일'로 세지 않는다."""
        p = self._link("hard")
        alias = os.path.join(self.out, "다른경로")
        os.symlink(self.tmp, alias)
        with mock.patch.object(A, "_link_names", lambda lp: [os.path.realpath(p), self.orig, "/없는/이름.csv"]):
            self.assertEqual(A._hard_link_names(os.path.join(alias, "명부.csv")), [self.orig])

    def test_told_before_pressing(self):
        """누르기 전 안내: 고르지 않은 파일과 내용을 함께 쓰는 것만 센다 — 함께 쓰는 이름을 모두 골랐으면 내용까지 지워진다."""
        a = self._w("a.csv", TXT)
        self._link("hard", "b.csv", a)
        self._link("hard", "c.csv")
        self._w("보통.csv", TXT)
        files = self._scan()
        P = {n: f["path"] for n, f in files.items()}
        ask = lambda *names: self.api.path_kinds([P[n] for n in names])["shared"]
        self.assertEqual(ask("보통.csv", "a.csv", "c.csv"), [1, 2])
        self.assertEqual(ask("보통.csv", "a.csv", "b.csv"), [])
        self.assertEqual(self.api.path_kinds([self.orig])["shared"], [])          # 검사 결과에 없는 경로는 알아보지 않음
        os.remove(P["보통.csv"])
        self.assertEqual(ask("보통.csv", "a.csv"), [1])                             # 그사이 없어진 파일이 있어도 나머지는 알려 줌
        if SYM:
            self._link("sym", "d.csv")
            P = {n: f["path"] for n, f in self._scan().items()}
            self.assertEqual(ask("d.csv", "a.csv"), [0, 1])

    def test_changed_original_is_noticed(self):
        """링크로 본 내용이 검사한 뒤 바뀌었으면 보통 파일과 같이 그대로 두고 알린다 (D-228)."""
        for kind in self._kinds():
            with self.subTest(kind):
                p = self._link(kind)
                files = self._scan()
                with open(self.orig, "a", encoding="utf-8") as fh:
                    fh.write("최지훈,010-6789-0123\n")
                x = self.api.act_files([files["명부.csv"]["index"]], "wipe", "", [p])["results"][0]
                self.assertTrue(x.get("changed"))
                self.assertTrue(os.path.lexists(p))
                os.remove(p)
                self._w_orig()

    def _w_orig(self):
        with open(self.orig, "w", encoding="utf-8") as fh:
            fh.write(TXT)

    @unittest.skipUnless(SYM, "심볼릭 링크를 만들 수 없는 PC")
    def test_replaced_by_link_while_opening(self):
        """지우려고 여는 사이 고른 파일이 바깥 원본을 가리키는 링크로 바뀌어도 원본을 덮어쓰지 않는다."""
        p = self._w("a.csv", TXT)
        real = A._check_target

        def swap(path):
            real(path)
            os.remove(p)
            os.symlink(self.orig, p)
        with mock.patch.object(A, "_check_target", swap):
            r = A.wipe_file(p)
        self.assertEqual(r["shared"]["kind"], "sym")
        self.assertEqual(self._read(self.orig), TXT)

    def _swap_in(self, p, text="다른 내용\n"):
        """p 라는 이름을 새 보통 파일로 바꾼다 (다른 프로그램이 저장·동기화할 때처럼 한 번에)."""
        with open(p + ".new", "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(p + ".new", p)

    @unittest.skipUnless(SYM, "심볼릭 링크를 만들 수 없는 PC")
    def test_link_replaced_by_file_after_opening(self):
        """바깥 원본을 가리키는 링크를 연 바로 뒤에 그 이름이 보통 파일로 바뀜 — 연 것은 바깥 원본이므로 덮어쓰면 안 된다 (D-249)."""
        real = A.shared_with
        for name, run in (("wipe", A.wipe_file), ("recycle", A.recycle_file)):
            with self.subTest(name):
                p = self._link("sym")

                def swap(path, st=None):
                    self._swap_in(p)
                    return real(path, st)
                with mock.patch.object(A, "shared_with", swap), self.assertRaises(A.ScannedChanged):
                    run(p)
                self.assertEqual((self._read(self.orig), self._read(p)), (TXT, "다른 내용\n"))
                self.assertEqual(os.listdir(self.tmp), ["명부.csv"])
                os.remove(p)

    def test_id_not_told(self):
        """파일 번호를 알려 주지 않는 저장 위치에서도 보통 파일은 지워지고, 크기가 다르면 다른 파일로 본다."""
        class St:
            def __init__(self, size, ino=0, dev=1):
                self.st_size, self.st_ino, self.st_dev = size, ino, dev
        self.assertTrue(A._same_file(St(5), St(5)))
        self.assertFalse(A._same_file(St(5), St(6)))
        self.assertTrue(A._same_file(St(5, 7, 0x1234ABCD), St(0, 7, 0x99991234ABCD)))        # 장치 번호를 32비트로 알려 주는 곳
        self.assertFalse(A._same_file(St(5, 7, 1), St(5, 7, 2)))
        self.assertFalse(A._same_file(St(5, 7), St(5, 8)))

    @unittest.skipIf(os.name == "nt", "Windows 는 열어 둔 파일의 이름을 다른 프로그램이 바꿀 수 없음")
    def test_new_file_while_overwriting_is_kept(self):
        """덮어쓰는 사이 같은 이름으로 새 파일이 생기면 그 파일은 지우지 않고 알린다 (D-249). 본 내용은 덮어써 없앤 뒤다."""
        p = self._w("a.csv", TXT)
        real, keep = A.overwrite_passes, open(p, "rb")
        self.addCleanup(keep.close)

        def swap(*a, **k):
            real(*a, **k)
            self._swap_in(p)
        with mock.patch.object(A, "overwrite_passes", swap), self.assertRaises(A.ScannedChanged) as e:
            A.wipe_file(p)
        self.assertIn("덮어써 지웠지만", str(e.exception))
        self.assertEqual((keep.read(), self._read(p), os.listdir(self.tmp)), (b"", "다른 내용\n", ["a.csv"]))

    @unittest.skipUnless(SYM, "심볼릭 링크를 만들 수 없는 PC")
    def test_link_replaced_just_before_removing(self):
        """링크만 지우려는데 그 이름이 보통 파일로 바뀌었으면 돌려놓는다 — 돌려놓을 이름이 또 생겼으면 덮어쓰지 않는다."""
        p = self._link("sym")
        real = os.replace

        def swap(a, b):
            if os.path.basename(b).startswith("~pis"):
                self._swap_in(p)
                real(a, b)
                self._swap_in(p, "또 생김\n")
            else:
                real(a, b)
        with mock.patch.object(A.os, "replace", swap), self.assertRaises(A.ScannedChanged):
            A.wipe_file(p)
        self.assertEqual(self._read(self.orig), TXT)
        self.assertEqual({n: self._read(os.path.join(self.tmp, n)) for n in os.listdir(self.tmp)},
                         {"명부.csv": "또 생김\n", "명부(2).csv": "다른 내용\n"})

    @unittest.skipUnless(SYM, "심볼릭 링크를 만들 수 없는 PC")
    def test_link_to_read_only_original(self):
        """원본에 쓸 수 없어도 링크는 지울 수 있다 — 원본은 건드리지 않으므로 (D-249)."""
        real = open

        def deny(path, mode="r", *a, **k):
            if "+" in mode and os.path.realpath(path) == os.path.realpath(self.orig):     # 관리자로 돌리는 시험에서는 읽기 전용이 소용없어 흉내
                raise PermissionError(13, "Permission denied")
            return real(path, mode, *a, **k)
        os.chmod(self.orig, 0o444)
        for action in ("wipe", "recycle"):
            with self.subTest(action):
                p = self._link("sym")
                with mock.patch.object(A.os, "access", lambda p, m: False), mock.patch("builtins.open", deny):
                    x = self._act(action, "명부.csv")["명부.csv"]
                self.assertEqual((x["ok"], x["shared"]["kind"]), (True, "sym"), x)
                self.assertFalse(os.path.lexists(p))
                self.assertEqual(self._read(self.orig), TXT)
        os.chmod(self.orig, 0o644)                                   # Windows 는 읽기 전용이면 시험 폴더를 지울 때 남음

    def test_other_file_with_the_same_place_is_not_named(self):
        """폴더에 붙인 드라이브·가상 드라이브처럼 드라이브 글자를 붙인 경로에 다른 파일이 있으면, 그것을 '남은 곳'이라고 하지 않는다."""
        p, other = self._link("hard"), self._w("다른파일.csv", TXT)
        names = [os.path.splitdrive(os.path.realpath(x))[1] for x in (p, self.orig, other)]      # Windows 는 짧은 이름(RUNNER~1)이 아니라 본래 이름으로 알려 줌
        with mock.patch.object(A, "_link_names", lambda lp: names):
            self.assertEqual([os.path.basename(x) for x in A._hard_link_names(p)], ["원본.csv"])


class EncryptTest(Base):
    @unittest.skipUnless(SYM, "심볼릭 링크를 만들 수 없는 PC")
    def test_link_replaced_by_file(self):
        """암호 보관도 같다: 원본을 지우려고 연 뒤 이름이 바뀌면 아무것도 지우지 않고, 만든 압축은 남긴다."""
        p, real = self._link("sym"), A.shared_with

        def swap(path, st=None):
            with open(p + ".new", "w", encoding="utf-8") as fh:
                fh.write("다른 내용\n")
            os.replace(p + ".new", p)
            return real(path, st)
        with mock.patch.object(A, "shared_with", swap):
            r = A.encrypt_files([p], PW)[0]
        self.assertFalse(r["ok"])
        self.assertEqual((self._read(self.orig), self._read(p)), (TXT, "다른 내용\n"))
        self.assertEqual(self._zip(os.path.basename(r["zip"]), "명부.csv"), TXT)

    def test_name_is_asked_the_same_way_as_opened(self):
        """긴 경로는 열 때처럼 확장 경로로 물어본다 — 있는 압축 파일을 없다고 보면 덮어쓴다 (D-249)."""
        p = os.path.join(self.tmp, "a_암호화.zip")
        asked = []
        with mock.patch.object(A, "long_path", lambda x: asked.append(x) or x):
            self.assertEqual(A._unique(p), p)
            open(p, "wb").close()
            self.assertEqual(os.path.basename(A._unique(p)), "a_암호화(2).zip")
        self.assertEqual(asked, [p, p, os.path.join(self.tmp, "a_암호화(2).zip")])

    def _zip(self, name, arc):
        import pyzipper
        with pyzipper.AESZipFile(os.path.join(self.tmp, name)) as z:
            z.setpassword(PW.encode())
            return z.read(arc).decode("utf-8").replace("\r\n", "\n")          # 시험 자료를 적을 때 Windows 는 줄바꿈을 \r\n 으로 씀

    def test_original_outside_is_kept(self):
        for kind in self._kinds():
            for bundle in (False, True):
                with self.subTest(kind=kind, bundle=bundle):
                    self._link(kind)
                    self._w("보통.csv", TXT)
                    files = self._scan()
                    names = ["보통.csv", "명부.csv"]
                    r = self.api.encrypt_files([files[n]["index"] for n in names], PW, bundle)
                    self.assertEqual([(x["name"], x["ok"], bool(x["shared"])) for x in r["results"]],
                                     [("보통.csv", True, False), ("명부.csv", True, True)])      # 고른 차례대로
                    self.assertEqual(self._read(self.orig), TXT)
                    zips = sorted(os.listdir(self.tmp))
                    self.assertTrue(zips and all(z.endswith(".zip") for z in zips), zips)
                    self.assertEqual(self._zip(os.path.basename(r["results"][1]["zip"]), "명부.csv"), TXT)
                    self.assertIn("다른 파일에 그대로", self._msg("명부.csv"))
                    self.assertNotIn("다른 파일에 그대로", self._msg("보통.csv"))
                    for z in zips:
                        os.remove(os.path.join(self.tmp, z))

    def test_both_names_chosen(self):
        """원본과 링크를 함께 골라도 보관본마다 내용이 온전하고(빈 파일이 들어가지 않고) 원본은 덮어써 지운다."""
        for kind in self._kinds():
            for bundle in (False, True):
                with self.subTest(kind=kind, bundle=bundle):
                    a = self._w("a.csv", TXT)
                    self._link(kind, "b.csv", a)
                    files = self._scan()
                    r = self.api.encrypt_files([files[n]["index"] for n in ("a.csv", "b.csv")], PW, bundle)
                    self.assertEqual([(x["name"], x["ok"], x["shared"], x["error"]) for x in r["results"]],
                                     [("a.csv", True, None, ""), ("b.csv", True, None, "")])
                    for x in r["results"]:
                        self.assertEqual(self._zip(os.path.basename(x["zip"]), x["name"]), TXT)
                    left = sorted(os.listdir(self.tmp))
                    self.assertTrue(all(z.endswith(".zip") for z in left), left)
                    for z in left:
                        os.remove(os.path.join(self.tmp, z))

    def test_progress_still_reaches_the_end(self):
        self._link("hard")
        seen = []
        A.encrypt_files([os.path.join(self.tmp, "명부.csv")], PW, progress=lambda i: seen.append((i["done"], i["total"])))
        self.assertEqual(seen[-1][0], seen[-1][1])
        self.assertTrue(all(b[0] >= a[0] for a, b in zip(seen, seen[1:])))


class TempTest(Base):
    @unittest.skipUnless(SYM, "심볼릭 링크를 만들 수 없는 PC")
    def test_temp_cleanup_does_not_follow_links(self):
        """압축에서 꺼낸 임시 폴더에 링크가 섞여 있어도 정리하면서 바깥 파일을 덮어쓰지 않는다."""
        from pii import tempfiles
        d = tempfile.mkdtemp()
        os.symlink(self.orig, os.path.join(d, "명부.csv"))
        with open(os.path.join(d, "꺼낸것.csv"), "w", encoding="utf-8") as fh:
            fh.write(TXT)
        self.assertEqual(tempfiles.wipe_dir(d), {"ok": 2, "unwiped": 0, "left": 0})
        self.assertFalse(os.path.exists(d))
        self.assertEqual(self._read(self.orig), TXT)


if __name__ == "__main__":
    unittest.main()
