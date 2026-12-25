"""연결 폴더(정션): 실제로 같은 폴더에는 한 번만 들어가고, 이어진 곳의 파일은 실제 위치를 함께 알린다 (D-247).
Windows 에서는 진짜 연결 폴더로, 그 밖에서는 심볼릭 링크를 연결 폴더로 보게 해서 같은 시험을 한다. 값은 모두 합성."""
from __future__ import annotations

import csv
import json
import os
import random
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_actions  # noqa: E402
from pii import actions as A, links, settings as cfg  # noqa: E402
from pii.scanner import Scanner  # noqa: E402

WIN = os.name == "nt"
HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
TXT = "성명,휴대전화\n박서연,010-2345-6789\n한도윤,010-4567-8901\n"


def _join(target, link):
    """link 자리에 target 으로 이어진 연결 폴더를 만든다."""
    if WIN:
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        os.symlink(target, link, target_is_directory=True)


def _can_join() -> bool:
    d = tempfile.mkdtemp()
    try:
        os.mkdir(os.path.join(d, "a"))
        _join(os.path.join(d, "a"), os.path.join(d, "b"))
        return links.folder_info(os.path.join(d, "b"))[1] if WIN else True
    except (OSError, ImportError, NotImplementedError):          # Wine 은 연결 폴더를 만들지 못함
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(_can_join(), "연결 폴더를 만들 수 없는 곳")
class Base(unittest.TestCase):
    def setUp(self):
        self.box = os.path.realpath(tempfile.mkdtemp())
        self.t = os.path.join(self.box, "고른폴더")                  # 검사하려고 고른 폴더
        self.out = os.path.join(self.box, "다른곳")                   # 고르지 않은 폴더
        os.makedirs(self.t)
        os.makedirs(self.out)
        self.attrs = {}
        if not WIN:
            self.fake()

    def tearDown(self):
        for root, dirs, _ in os.walk(self.box):                       # 연결부터 떼어 이어진 곳까지 지우지 않게
            for d in list(dirs):
                p = os.path.join(root, d)
                if links.folder_info(p)[1] or os.path.islink(p):
                    (os.rmdir if WIN else os.unlink)(p)
                    dirs.remove(d)
        shutil.rmtree(self.box, ignore_errors=True)

    def fake(self):
        """심볼릭 링크를 연결 폴더로 보게 한다 (Windows 가 아닌 곳)."""
        m = mock.patch.object(links, "folder_info", lambda p: (self.attrs.get(p, 0), os.path.islink(p)))
        m.start()
        self.addCleanup(m.stop)

    def put(self, *parts, base=None, text=TXT):
        p = os.path.join(base or self.t, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def join(self, target, *parts, base=None):
        p = os.path.join(base or self.t, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _join(target, p)
        return p

    def hide(self, p):
        if WIN:
            import ctypes
            self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(p, HIDDEN))
        else:
            self.attrs[p] = HIDDEN

    def lister(self, *targets, **opts):
        sc = Scanner()
        sc.targets, sc.options = list(targets) or [self.t], cfg.normalize(dict(cfg.defaults(), **opts))
        self.sc = sc
        return sc._list()

    def rel(self, paths):
        return sorted(os.path.relpath(p, self.box).replace(os.sep, "/") for p in paths)


class ListOnceTest(Base):
    def test_original_and_link_together(self):
        """원래 폴더와 연결 폴더가 함께 있으면 파일은 원래 경로로 한 번만 나온다."""
        self.put("원본", "a.txt")
        self.put("원본", "깊은", "b.txt")
        self.join(os.path.join(self.t, "원본"), "가나다")               # 이름순으로 원본보다 앞
        self.join(os.path.join(self.t, "원본", "깊은"), "하위연결")
        self.assertEqual(self.rel(self.lister()), ["고른폴더/원본/a.txt", "고른폴더/원본/깊은/b.txt"])
        self.assertEqual((self.sc._real, self.sc.unreadable_dirs), ({}, []))

    def test_link_back_to_upper_folder(self):
        """위 폴더로 되돌아가는 연결이 있어도 되풀이하지 않는다."""
        for i in range(3):
            self.put(f"부서{i}", "명부.txt")
            self.join(self.t, f"부서{i}", "위로")
        self.assertEqual(self.rel(self.lister()), [f"고른폴더/부서{i}/명부.txt" for i in range(3)])

    def test_link_above_the_chosen_folder(self):
        """고른 폴더보다 위로 이어진 연결: 고르지 않은 곳은 한 번 검사하고, 고른 폴더는 되풀이하지 않는다."""
        self.put("a.txt")
        self.put("b.txt", base=self.out)
        up = self.join(self.box, "위로")
        got = self.lister()
        self.assertEqual(self.rel(got), ["고른폴더/a.txt", "고른폴더/위로/다른곳/b.txt"])
        self.assertEqual(self.sc._real, {os.path.join(up, "다른곳", "b.txt"): os.path.join(self.out, "b.txt")})

    def test_link_to_outside_keeps_real_place(self):
        """고른 폴더 밖으로 이어진 곳도 검사하고, 파일마다 실제 위치를 남긴다. 고른 폴더 안의 파일에는 남기지 않는다."""
        self.put("안.txt")
        self.put("밖.txt", base=self.out)
        self.put("하위", "깊은.txt", base=self.out)
        j = self.join(self.out, "연결")
        self.assertEqual(self.rel(self.lister()), ["고른폴더/안.txt", "고른폴더/연결/밖.txt", "고른폴더/연결/하위/깊은.txt"])
        self.assertEqual(self.sc._real, {os.path.join(j, "밖.txt"): os.path.join(self.out, "밖.txt"),
                                         os.path.join(j, "하위", "깊은.txt"): os.path.join(self.out, "하위", "깊은.txt")})

    def test_two_links_to_one_place(self):
        self.put("밖.txt", base=self.out)
        self.put("하위", "깊은.txt", base=self.out)
        self.join(self.out, "나연결")
        self.join(self.out, "가연결")
        self.join(os.path.join(self.out, "하위"), "가가")               # 먼저 들어간 뒤 그 위 폴더로 들어가도 겹치지 않음
        got = self.lister()
        self.assertEqual(self.rel(got), ["고른폴더/가가/깊은.txt", "고른폴더/가연결/밖.txt"])
        self.assertEqual({self.sc._real[p] for p in got}, {os.path.join(self.out, "밖.txt"), os.path.join(self.out, "하위", "깊은.txt")})

    def test_links_pointing_at_each_other(self):
        """이어진 곳 안의 연결도 따라가되, 서로를 가리켜도 끝난다."""
        far = os.path.join(self.box, "더먼곳")
        self.put("1.txt", base=self.out)
        self.put("2.txt", base=far)
        self.join(far, "먼", base=self.out)
        self.join(self.out, "다시", base=far)
        j = self.join(self.out, "연결")
        self.assertEqual(self.rel(self.lister()), ["고른폴더/연결/1.txt", "고른폴더/연결/먼/2.txt"])
        self.assertEqual(self.sc._real[os.path.join(j, "먼", "2.txt")], os.path.join(far, "2.txt"))

    def test_chosen_folders_that_are_the_same(self):
        """연결 폴더와 원래 폴더를 함께 골라도 차례와 관계없이 원래 경로로 한 번. 연결 폴더만 골랐으면 고른 이름으로, 실제 위치를 함께 (D-254)."""
        a = self.put("a.txt", base=self.out)
        j = self.join(self.out, "연결", base=self.box)
        for order in ((j, self.out), (self.out, j)):
            with self.subTest(order=order):
                self.assertEqual(self.lister(*order), [a])
        seen = os.path.join(j, "a.txt")
        self.assertEqual(self.lister(j), [seen])
        self.assertEqual(self.sc._real, {seen: a})                       # 탐색기에서 보통 폴더처럼 보여 모르고 골랐을 수 있음

    def test_files_and_folders_chosen_together(self):
        """직접 고른 파일은 어느 길로 골랐든, 그리로 이어진 연결 폴더를 함께 골랐든 한 번만 나온다 (D-254)."""
        a = self.put("명부.csv", base=self.out)
        self.put("다른.csv", base=self.out)
        j = self.join(self.out, "바깥")
        seen = os.path.join(j, "명부.csv")
        for order in ((self.t, a), (a, self.t)):
            self.assertEqual(sorted(self.lister(*order)), sorted([a, os.path.join(j, "다른.csv")]))
        for order in ((a, seen), (seen, a), (a, a)):
            self.assertEqual((self.lister(*order), self.sc._real), ([a], {}))
        self.assertEqual((self.lister(seen), self.sc._real), ([seen], {seen: a}))
        odd = self.put("모르는형식.xyz", base=self.out)                   # 직접 골랐으면 '지원하지 않는 형식'으로라도 한 번
        self.assertEqual(self.lister(odd, os.path.join(j, "모르는형식.xyz")), [odd])

    def test_folder_and_its_subfolder_chosen(self):
        self.put("a.txt")
        self.put("인사", "b.txt")
        self.put(".보관", "c.txt")
        s, h = os.path.join(self.t, "인사"), os.path.join(self.t, ".보관")
        both = ["고른폴더/a.txt", "고른폴더/인사/b.txt"]
        for order in ((self.t, s), (s, self.t), (self.t, self.t)):
            self.assertEqual(self.rel(self.lister(*order)), both)
        for order in ((self.t, h), (h, self.t)):                        # 들어가지 않는 폴더라도 직접 골랐으면 검사
            self.assertEqual(self.rel(self.lister(*order)), sorted(both[:1] + ["고른폴더/.보관/c.txt"] + both[1:]))
        for order in ((self.t, s), (s, self.t)):                        # 하위 폴더를 끄면 고른 폴더마다 바로 아래만
            self.assertEqual(self.rel(self.lister(*order, include_subfolders=False)), both)

    def test_subfolders_off(self):
        self.put("a.txt")
        self.put("밖.txt", base=self.out)
        self.join(self.out, "연결")
        self.assertEqual(self.rel(self.lister(include_subfolders=False)), ["고른폴더/a.txt"])

    def test_excluded_names_and_hidden_links(self):
        """이름이나 숨김·시스템 표시로 빼는 규칙은 연결 폴더 자신을 본다 — Windows 가 만들어 둔 연결 폴더('My Music' 등)는 모두 숨김·시스템."""
        self.put("밖.txt", base=self.out)
        self.join(self.out, "node_modules")
        self.join(self.out, "$연결")
        self.hide(self.join(self.out, "My Music"))
        self.assertEqual((self.lister(), self.sc.unreadable_dirs), ([], []))

    def test_link_into_excluded_folder(self):
        """들어가지 않는 폴더 안으로 이어진 연결은 이미 훑은 곳이 아니므로 들어간다 (놓치지 않게)."""
        c = self.put(".보관", "하위", "c.txt")
        j = self.join(os.path.dirname(c), "연결")
        self.assertEqual(self.lister(), [os.path.join(j, "c.txt")])
        self.assertEqual(self.sc._real, {os.path.join(j, "c.txt"): c})

    def test_broken_link(self):
        """이어진 곳이 없으면 '열지 못한 폴더'로 알린다. (리눅스에서는 끊긴 링크가 폴더로 보이지 않아, 훑는 동안 없어지게 한다)"""
        self.put("a.txt")
        gone = os.path.join(self.box, "뺀디스크")
        os.mkdir(gone)
        j = self.join(gone, "연결")
        sc = Scanner()
        sc.targets, sc.options = [self.t], cfg.normalize(cfg.defaults())
        self.assertEqual(self.rel(sc._list(lambda p: os.rmdir(gone))), ["고른폴더/a.txt"])
        self.assertEqual([d["path"] for d in sc.unreadable_dirs], [j])

    def test_cancel_stops_links_too(self):
        self.put("a.txt")
        self.put("밖.txt", base=self.out)
        self.join(self.out, "연결")
        sc = Scanner()
        sc.targets, sc.options = [self.t], cfg.normalize(cfg.defaults())
        self.assertEqual(self.rel(sc._list(lambda p: sc.cancel_event.set())), ["고른폴더/a.txt"])


class RandomTreeTest(Base):
    def reachable(self, tops):
        """고른 폴더에서 폴더와 연결을 따라 닿을 수 있는 파일의 실제 경로 (검사기와 따로 짠 답)."""
        todo, dirs, files = [os.path.realpath(t) for t in tops], set(), set()
        while todo:
            d = todo.pop()
            if d in dirs:
                continue
            dirs.add(d)
            for n in os.listdir(d):
                p = os.path.join(d, n)
                if os.path.isfile(p):
                    files.add(p)
                elif not n.startswith("."):
                    todo.append(os.path.realpath(p))
        return files

    def test_every_reachable_file_exactly_once(self):
        """폴더와 연결을 아무렇게나 섞어도, 닿을 수 있는 파일은 빠짐없이 정확히 한 번씩 나온다."""
        rnd = random.Random(20261225)
        for case in range(120 if WIN else 400):
            top = os.path.join(self.box, f"벌{case}")
            dirs = [top]
            os.mkdir(top)
            for i in range(rnd.randint(3, 14)):
                d = os.path.join(rnd.choice(dirs), rnd.choice(["", "", "", "."]) + f"폴더{i}")
                os.mkdir(d)
                dirs.append(d)
            for i, d in enumerate(dirs):
                if rnd.random() < 0.8:
                    self.put(f"{i}.txt", base=d, text="")
            joined = []
            for i in range(rnd.randint(0, 7)):
                joined.append(self.join(rnd.choice(dirs), rnd.choice(["", "", "."]) + f"연결{i}", base=rnd.choice(dirs)))
            tops = rnd.sample(dirs + joined, rnd.choice([1, 1, 1, 2, 3]))
            with self.subTest(case=case):
                got = self.lister(*tops)
                self.assertEqual(sorted(os.path.realpath(p) for p in got), sorted(self.reachable(tops)))
                self.assertEqual(len(set(got)), len(got))
                for p, real in self.sc._real.items():                    # 적어 둔 실제 위치가 맞고, 보이는 경로와 다름
                    self.assertEqual((real, os.path.samefile(p, real)), (os.path.realpath(p), True))
                    self.assertNotEqual(p, real)
                self.assertEqual(self.sc.unreadable_dirs, [])


class UnknownPlaceTest(Base):
    """어디로 이어졌는지 경로로 알 수 없는 연결(파일 서버 안의 연결 폴더 등) — 폴더 번호로 되돌아가는지만 본다."""
    def setUp(self):
        super().setUp()
        m = mock.patch.object(links, "real_dir", lambda p: p)
        m.start()
        self.addCleanup(m.stop)

    def test_loop_is_not_followed(self):
        self.put("부서", "a.txt")
        self.join(self.t, "부서", "위로")
        self.join(os.path.join(self.t, "부서"), "부서", "자기")
        self.assertEqual(self.rel(self.lister()), ["고른폴더/부서/a.txt"])

    def test_other_place_is_followed_without_note(self):
        self.put("밖.txt", base=self.out)
        self.join(self.out, "연결")
        self.join(self.t, "다시", base=self.out)
        self.assertEqual(self.rel(self.lister()), ["고른폴더/연결/밖.txt"])
        self.assertEqual(self.sc._real, {})

    def test_two_links_to_one_place(self):
        """같은 곳으로 이어진 연결이 여럿이어도 한 번만 들어간다 — 서로 얽힌 연결이 많을 때 걷잡을 수 없이 늘지 않게."""
        self.put("밖.txt", base=self.out)
        self.join(self.out, "가연결")
        self.join(self.out, "나연결")
        self.assertEqual(self.rel(self.lister()), ["고른폴더/가연결/밖.txt"])

    def test_no_folder_numbers(self):
        """폴더 번호를 알려 주지 않는 곳에서는 되풀이를 막을 수 없으므로 들어가지 않고 '열지 못한 폴더'로 알린다."""
        self.put("a.txt")
        j = self.join(self.t, "위로")
        real = links.os.stat

        def no_number(p, *a, **k):
            st = real(p, *a, **k)
            return os.stat_result((st[0], 0, *st[2:]))
        with mock.patch.object(links.os, "stat", no_number):
            self.assertEqual(self.rel(self.lister()), ["고른폴더/a.txt"])
        self.assertEqual([(d["path"], d["reason"]) for d in self.sc.unreadable_dirs], [(j, "연결 폴더가 어디로 이어졌는지 알 수 없음")])


class RealPlaceTest(Base):
    def test_real_place(self):
        a = self.put("하위", "a.txt", base=self.out)
        j = self.join(self.out, "연결")
        memo = {}
        self.assertEqual(links.real_place(os.path.join(j, "하위", "a.txt"), memo), a)
        self.assertEqual(links.real_place(os.path.join(j, "하위", "b.txt"), memo), os.path.join(self.out, "하위", "b.txt"))
        self.assertEqual(links.real_place(os.path.join(self.t, "x.txt"), memo), "")
        self.assertEqual((memo[self.t], memo[j], memo[os.path.join(j, "하위")]), (False, True, True))
        self.assertEqual(links.real_place(a), "")
        self.assertEqual(links.real_place(os.path.join(self.t, "없는폴더", "x.txt")), "")

    def test_ordinary_folder_is_not_a_link(self):
        self.assertEqual(links.folder_info(self.out)[1], False)
        self.assertNotIn(links.folder_id(self.out), links.ids_above(self.out))
        self.assertIn(links.folder_id(self.box), links.ids_above(self.out))


class ResultTest(Base):
    """검사 결과·조치·내보내기에 실제 위치가 이어지는지"""
    def setUp(self):
        test_actions.ActionsTest.setUp(self)
        self.app_tmp = self.tmp
        super().setUp()
        self.real = self.put("명부.csv", base=self.out)
        self.j = self.join(self.out, "연결")
        self.shown = os.path.join(self.j, "명부.csv")
        self.inside = self.put("안쪽.csv")

    def tearDown(self):
        super().tearDown()
        self.tmp = self.app_tmp
        test_actions.ActionsTest.tearDown(self)

    def scan(self):
        self.tmp = self.t
        return test_actions.ActionsTest._scan(self)

    def test_result_carries_real_place(self):
        by = self.scan()
        self.assertEqual({k: v.get("real_path") for k, v in by.items()}, {"명부.csv": self.real, "안쪽.csv": None})
        sc = self.api._scanner
        self.assertEqual(sc.summary()["files_linked"], 1)
        rows = {f["name"]: f for f in sc.file_rows()}
        self.assertEqual((rows["명부.csv"]["path"], rows["명부.csv"]["real_path"]), (self.shown, self.real))
        self.assertNotIn("real_path", rows["안쪽.csv"])
        sc.rescan([by["명부.csv"]["index"], by["안쪽.csv"]["index"]])
        self.assertEqual({f["name"]: f.get("real_path") for f in sc.files}, {"명부.csv": self.real, "안쪽.csv": None})
        again = Scanner()
        again.restore(json.loads(json.dumps(sc.snapshot(), default=lambda x: dict(x))))
        self.assertEqual({f["name"]: f.get("real_path") for f in again.files}, {"명부.csv": self.real, "안쪽.csv": None})

    def test_place_of_a_file_known_by_content(self):
        """확장자로 형식을 알 수 없어 내용으로 알아본 파일: 알아본 형식(.zip)이 실제 위치 자리에 적혔다 (D-254)"""
        import zipfile
        for d in (self.t, self.out):
            with zipfile.ZipFile(os.path.join(d, "묶음.dat"), "w") as z:
                z.writestr("명부.csv", "성명,휴대전화\n박서연,010-2345-6789\n")
        self.scan()
        got = {f["path"]: (f["status"], f.get("real_path")) for f in self.api._scanner.files if f["name"] == "묶음.dat"}
        self.assertEqual(got, {os.path.join(self.t, "묶음.dat"): ("detected", None),
                               os.path.join(self.j, "묶음.dat"): ("detected", os.path.join(self.out, "묶음.dat"))})

    def test_reused_result_gets_the_place_of_this_scan(self):
        """바뀌지 않은 파일의 지난 결과를 다시 쓸 때, 그때의 실제 위치가 아니라 이번에 알아낸 것을 적는다."""
        self.scan()
        old = self.api._scanner
        prev = {"fingerprint": old.fingerprint, "files": [dict(f, real_path="옛 위치") for f in old.files]}
        sc = Scanner()
        sc.start([self.t], dict(old.options, reuse_unchanged=True), previous=prev)
        sc.wait()
        self.assertTrue(all(f.get("reused") for f in sc.files))
        self.assertEqual({f["name"]: f.get("real_path") for f in sc.files}, {"명부.csv": self.real, "안쪽.csv": None})

    def test_wipe_and_history(self):
        """지우면 실제 위치의 파일이 없어지고, 조치 이력에 그 위치가 남는다."""
        for action in ("wipe", "recycle"):
            with self.subTest(action=action):
                self.put("명부.csv", base=self.out)
                by = self.scan()
                i = by["명부.csv"]["index"]
                r = self.api.act_files([i], action, "", [self.shown])
                self.assertTrue(r["results"][0]["ok"], r)
                self.assertFalse(os.path.exists(self.real))
                self.assertTrue(os.path.isdir(self.j))
                h = self.api.get_history()[0]
                self.assertEqual((h["action"], h["path"], h["result"]), (action, self.shown, "완료"))
                self.assertIn(f"실제 위치: {self.real}", h["detail"])
        r = self.api.act_files([self.scan()["안쪽.csv"]["index"]], "wipe", "", [self.inside])
        self.assertTrue(r["results"][0]["ok"])
        self.assertNotIn("실제 위치", self.api.get_history()[0]["detail"])

    def test_encrypt_history(self):
        by = self.scan()
        r = self.api.encrypt_files([by["명부.csv"]["index"]], "Secret#2026")
        self.assertTrue(r["results"][0]["ok"], r)
        self.assertEqual(sorted(os.listdir(self.out)), ["명부_암호화.zip"])
        self.assertIn(f"실제 위치: {self.real}", self.api.get_history()[0]["detail"])

    def test_recycle_asks_about_the_real_place(self):
        """휴지통이 없는 네트워크 위치인지는 실제 위치로 본다 — 바로 영구 삭제되지 않게."""
        with mock.patch.object(A, "is_network_path", lambda p: p.startswith(self.out)):
            with self.assertRaises(A.ActionError):
                A.recycle_file(self.shown)
        self.assertTrue(os.path.exists(self.real))

    def test_disk_kind_of_the_real_place(self):
        self.scan()
        asked = []
        with mock.patch.object(A, "disk_kind", lambda p: asked.append(p) or "ssd"):
            r = self.api.path_kinds([self.shown, self.inside])
        self.assertEqual((asked, r["kinds"]), ([self.real, self.inside], ["ssd", "ssd"]))

    def test_network_folders_are_not_asked_one_by_one(self):
        """네트워크 드라이브의 폴더마다 연결 폴더인지 물으면 조치 창이 늦게 뜬다 (D-228) — 네트워크 위치면 묻지 않는다."""
        self.scan()
        with mock.patch.object(A, "is_network_path", lambda p: True), \
                mock.patch.object(A.links, "real_place", side_effect=AssertionError("네트워크 위치인데 물어봄")):
            self.assertEqual(self.api.path_kinds([self.shown, self.inside]), {"kinds": ["network", "network"], "shared": []})
            A.log_action("wipe", self.shown, "완료", "시험")
        self.assertEqual(self.api.get_history()[0]["detail"], "시험")

    def test_exports(self):
        import openpyxl
        from pii.exporter import DETAIL_COLS, export
        self.scan()
        sc = self.api._scanner
        ws = openpyxl.load_workbook(export(sc, os.path.join(self.app_tmp, "r.xlsx")))["파일별 결과"]
        head = [c.value for c in ws[1]]
        notes = {r[head.index("파일 이름")]: r[head.index("비고")] for r in ws.iter_rows(min_row=2, values_only=True)}
        self.assertIn(f"실제 위치: {self.real}", notes["명부.csv"])
        self.assertNotIn("실제 위치", notes["안쪽.csv"] or "")
        with open(export(sc, os.path.join(self.app_tmp, "r.csv")), encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual({len(r) for r in rows}, {len(DETAIL_COLS)})
        last = [r for r in rows if r[2] == "실제 위치"]
        self.assertEqual([(r[1], r[6]) for r in last], [(self.shown, self.real)])
        self.assertEqual([r[0] for r in rows[1:]], [str(i) for i in range(1, len(rows))])
        with open(export(sc, os.path.join(self.app_tmp, "r.json")), encoding="utf-8") as fh:
            files = {f["name"]: f.get("real_path") for f in json.load(fh)["files"]}
        self.assertEqual(files, {"명부.csv": self.real, "안쪽.csv": None})


@unittest.skipUnless(WIN, "Windows 전용")
class WindowsOwnLinksTest(unittest.TestCase):
    def test_links_windows_made(self):
        """사용자 폴더에 Windows 가 만들어 둔 연결 폴더('Application Data' 등)에는 들어가지 않는다."""
        sc = Scanner()
        sc.options = cfg.normalize(cfg.defaults())
        seen = 0
        for home in (os.environ.get("USERPROFILE", ""), os.path.join(os.environ.get("USERPROFILE", ""), "Documents")):
            for n in os.listdir(home) if os.path.isdir(home) else []:
                p = os.path.join(home, n)
                attrs, link = links.folder_info(p)
                if link and attrs & stat.FILE_ATTRIBUTE_SYSTEM:
                    seen += 1
                    self.assertTrue(sc._excluded(n, p, attrs), n)
        if not seen:
            self.skipTest("이 PC 의 사용자 폴더에는 그런 연결 폴더가 없음")


if __name__ == "__main__":
    unittest.main()
