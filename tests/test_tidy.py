"""정리하는 흐름: 목록·답·정하기·되돌리기·한 번에 실행 (D-258). 합성 값만."""
from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii import actions as A, locs, review as R, scanner as SC, session_store, settings as ST, tidy as T          # noqa: E402
from pii.scanner import Scanner                                                                    # noqa: E402

NAMES = ("박서연", "최지훈", "김도윤", "이하은", "정민재", "강서준", "조예린", "윤지호", "장수아", "임건우")
PW = "abcd1234!!"


def look(res) -> str:
    """시간처럼 검사할 때마다 다른 것과, 다음 검사가 답을 다시 볼지 정하는 표시(exc_sig)를 뺀 결과"""
    r = {k: v for k, v in res.items() if k not in ("elapsed", "took", "rescanned", "exc_sig") and (k != "type_rows" or v)}
    r["findings"], r["hid"] = [dict(x) for x in r["findings"]], [(n, dict(x)) for n, x in r.get("hid") or ()]
    return json.dumps(r, ensure_ascii=False, sort_keys=True, default=str)


class Base(unittest.TestCase):
    def setUp(self):
        self.appdata, self.dir = tempfile.mkdtemp(), os.path.realpath(tempfile.mkdtemp())      # 본래 경로: 임시 폴더가 링크인 PC에서는 '실제 위치' 안내가 더 나옴
        for d in (self.appdata, self.dir):
            self.addCleanup(shutil.rmtree, d, True)
        p = mock.patch.dict(os.environ, {"APPDATA": self.appdata})
        p.start()
        self.addCleanup(p.stop)

    def w(self, name, text):
        p = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(text if isinstance(text, bytes) else text.encode("utf-8"))
        return p

    def zip(self, name, files):
        p = os.path.join(self.dir, name)
        with zipfile.ZipFile(p, "w") as z:
            for n, t in files.items():
                z.writestr(n, t)
        return p

    def start(self, **opts):
        self.sc = Scanner()
        self.sc.start([self.dir], ST.normalize(dict({"workers": 1}, **opts)))
        while self.sc.running:
            time.sleep(.01)
        self.assertEqual(self.sc.state, "done")
        self.told = 0
        self.t = T.Tidy(self.sc, self.tell)
        return self.t

    def tell(self):
        self.told += 1

    def at(self, name):
        return next(f["index"] for f in self.sc.files if f["name"] == name)

    def f(self, name):
        return self.sc.files[self.at(name)]

    def said(self, name):
        return "".join({"ok": "o", "no": "x", "": "-"}[R.said(x)] for x in self.f(name)["findings"])

    def ok(self, r):
        self.assertNotIn("error", r)
        return r

    def finish_run(self):
        end = time.time() + 30
        while self.t.running and time.time() < end:
            time.sleep(.01)
        self.assertFalse(self.t.running)
        return self.t.run_status()["result"]

    def people(self, n=5):
        return "성명,주민등록번호,연락처,이메일\n" + "".join(
            f"{NAMES[i % 10]},9{i % 10}0101-2{i * 7919 % 1000000:06d},010-2345-{1000 + i * 37 % 9000},abc{i}@example.kr\n" for i in range(n))


class ListTest(Base):
    def test_where_files_go_and_order(self):
        self.w("명단.csv", self.people())
        self.w("의심.txt", "문의 abcd12@example.kr\n")
        self.w("하위/많음.csv", "번호,연락처\n" + "".join(f"{i},010-4567-{2000 + i}\n" for i in range(40)))
        self.w("없음.txt", "나온 것이 없는 글\n")
        self.w("깨짐.docx", b"PK\x03\x04" + b"\x00" * 400)
        self.zip("묶음.zip", {"자료/명단.csv": self.people(3), "글.txt": "내용"})
        self.zip("그림만.zip", {"a.bin": "내용"})
        t = self.start()
        c = t.counts()
        self.assertEqual({k: c[k] for k in ("files", "todo", "unread", "fin", "none", "empty", "planned")},
                         {"files": 7, "todo": 4, "unread": 1, "fin": 0, "none": 1, "empty": 1, "planned": 0})
        r = t.files("todo")
        self.assertEqual([x["name"] for x in r["rows"]], ["명단.csv", "묶음.zip", "많음.csv", "의심.txt"])      # 위험한 것부터, 의심만 있는 것은 끝에
        self.assertEqual([x["check"] for x in r["rows"]], [False, False, False, True])
        self.assertEqual((r["rows"][1]["docs"], r["rows"][1]["hit"]), (2, 1))                                 # 문서 2개 중 1개에서
        self.assertEqual([x["name"] for x in t.files("todo", "many")["rows"]][0], "많음.csv")
        self.assertEqual([x["name"] for x in t.files("todo", "name")["rows"]], sorted(x["name"] for x in r["rows"]))
        self.assertEqual([x["name"] for x in t.files("todo", text="명단")["rows"]], ["명단.csv"])
        self.assertEqual({(os.path.basename(d["path"].rstrip(os.sep)), d["n"]) for d in r["folders"]}, {(os.path.basename(self.dir), 3), ("하위", 1)})
        sub = next(d["path"] for d in r["folders"] if d["n"] == 1)
        self.assertEqual([x["name"] for x in t.files("todo", folder=sub)["rows"]], ["많음.csv"])
        self.assertEqual([x["name"] for x in t.files("todo", offset=1, limit=2)["rows"]], ["묶음.zip", "많음.csv"])
        un = t.files("unread")["rows"][0]
        self.assertEqual((un["name"], un["kind"]), ("깨짐.docx", "손상"))
        self.assertTrue(un["how"])

    def test_folder_names(self):
        """폴더는 검사한 곳의 이름부터 적는다. 이름이 같은 곳을 둘 검사했으면 전체 경로로 적어 헷갈리지 않게 한다."""
        self.w("문서/민원/가.csv", self.people())
        self.w("문서/나.csv", self.people())
        t, d = self.start(), self.dir
        base = os.path.basename(d)
        self.assertEqual({x["name"]: x["at"] for x in t.files("todo")["rows"]}, {"가.csv": os.path.join(base, "문서", "민원"), "나.csv": os.path.join(base, "문서")})
        self.assertEqual({x["name"] for x in t.files("todo")["folders"]}, {os.path.join(base, "문서", "민원"), os.path.join(base, "문서")})
        self.w("다른/문서/다.csv", self.people())
        self.sc.targets = [os.path.join(d, "문서"), os.path.join(d, "다른", "문서")]
        self.assertEqual(t.file(self.at("가.csv"))["at"], os.path.join(d, "문서", "민원"))

    def test_what_the_scan_learned(self):
        """파일 하나에 딸리지 않은 것(열지 못한 폴더, 끈 형식)과 모아 볼 것(나온 것 없음, 가려진 값, 개인정보파일)"""
        self.w("명단.csv", self.people(20))
        self.w("안내.txt", "오늘 회의는 세 시에 시작합니다.\n")
        self.w("가림.txt", "담당 홍길동 010-****-1234\n연락처 010-****-5678\n")
        self.w("그림.png", b"not a picture")
        t = self.start(file_groups=[g for g in SC.GROUP_NAME if g != "image"])
        F = {x["k"]: x for x in t.facts()}
        self.assertEqual(F["off"]["t"], "설정에서 끈 형식의 파일 1개")
        self.assertEqual(F["off"]["more"], ["그림 1개" if SC.GROUP_NAME["image"] == "그림" else f"{SC.GROUP_NAME['image']} 1개"])
        self.assertNotIn("dirs", F)
        self.assertIn(os.path.join(self.dir, "안내.txt"), F["none"]["more"])
        self.assertTrue(F["pii"]["more"][0].startswith(os.path.join(self.dir, "명단.csv") + " — "))
        self.assertEqual((F["masked"]["t"], F["masked"]["more"]), ("이미 가려진 값 2건", [os.path.join(self.dir, "가림.txt") + " — 2건"]))
        self.sc.unreadable_dirs[:] = [{"path": f"/x/{n}", "reason": "접근 권한 없음"} for n in range(T.FACTS + 5)]
        r = t.files("unread")
        self.assertEqual([x["k"] for x in r["facts"]], ["dirs", "off"])
        d = r["facts"][0]
        self.assertTrue(d["warn"])
        self.assertEqual((d["t"], len(d["more"]), d["more"][0]), (f"열지 못한 폴더 {T.FACTS + 5}곳", T.FACTS + 1, "/x/0 — 접근 권한 없음"))
        self.assertIn("5개가 더", d["more"][-1])
        self.assertEqual((t.files("todo")["facts"], "facts" in t.files("fin")), ([], False))                 # 답과 관계된 알림만 (test_unlisted)
        self.assertEqual([x["k"] for x in t.done()["facts"]][:2], ["dirs", "off"])

    def test_word_that_is_in_another_list(self):
        self.w("명단.csv", self.people())
        self.w("안내.txt", "오늘 회의는 세 시에 시작합니다.\n")
        self.w("깨짐.xlsx", b"PK\x03\x04 broken")
        t = self.start()
        self.assertIn("나오지 않은 파일에 1개", t.files("todo", text="안내")["other"])
        self.assertIn("‘읽지 못한 파일’에 1개", t.files("todo", text="깨짐")["other"])
        self.assertIn("없습니다", t.files("todo", text="없는이름")["other"])
        self.assertNotIn("other", t.files("todo", text=""))

    def test_next_file_follows_the_list(self):
        for n in "가나다":
            self.w(f"{n}.csv", self.people(3))
        t = self.start()
        t.files("todo", "name")
        i = [self.at(f"{n}.csv") for n in "가나다"]
        self.assertEqual([(d["pos"], d["of"], d["prev"], d["next"]) for d in map(t.file, i)],
                         [(1, 3, None, i[1]), (2, 3, i[0], i[2]), (3, 3, i[1], None)])
        self.ok(t.finish([i[1]], "keep", "사유"))                               # 끝낸 파일은 건너뛴다
        self.assertEqual((t.file(i[0])["next"], t.file(i[2])["prev"], t.file(i[0])["of"]), (i[2], i[0], 2))
        self.assertEqual((t.file(i[1])["pos"], t.file(i[1])["prev"], t.file(i[1])["next"]), (0, i[0], i[2]))


class AnswerTest(Base):
    def test_answer_and_undo(self):
        self.w("명단.csv", self.people())
        t = self.start()
        i, before = self.at("명단.csv"), look(self.f("명단.csv"))
        r = self.ok(t.answer_file(i, {"items": [0]}, "no"))
        self.assertEqual((r["n"], r["moved"]), (1, []))
        self.assertEqual(self.said("명단.csv").count("x"), 1)
        self.ok(t.answer_file(i, {"items": [1]}, "ok"))
        self.assertEqual(self.f("명단.csv")["ok_count"], 1)
        self.ok(t.undo())
        self.ok(t.undo())
        self.assertEqual(look(self.f("명단.csv")), before)
        self.assertEqual(A.exceptions_for_scan()["locations"], [])
        self.assertIn("error", t.undo())
        self.assertEqual(self.told, 4)

    def test_all_no_ends_the_file(self):
        """모두 '아님'이면 끝낸 파일로 가고 정한 것은 풀린다. 되돌리면 정한 것까지 돌아온다."""
        self.w("의심.txt", "문의 abcd12@example.kr\n다른 글\nqwer34@example.kr\n")
        t = self.start()
        i = self.at("의심.txt")
        self.ok(t.decide([i], "del"))
        r = self.ok(t.answer_file(i, {"all": True}, "no"))
        self.assertEqual(r["moved"], ["의심.txt"])
        self.assertEqual((R.place(self.f("의심.txt")), self.f("의심.txt").get("plan")), ("fin", None))
        row = t.files("fin")["rows"][0]
        self.assertEqual((row["what"], row["ans"]), ("개인정보가 아닌 파일", "아님 2"))
        self.ok(t.undo())
        self.assertEqual((R.place(self.f("의심.txt")), self.f("의심.txt")["plan"]), ("todo", "del"))
        self.ok(t.answer_file(i, {"all": True}, "no"))
        self.ok(t.reopen(i))                                                   # 다시 정하기: 그 파일의 답도 모두 지운다
        self.assertEqual(self.said("의심.txt"), "--")

    def test_many_files_at_once(self):
        """고른 파일을 한꺼번에 ‘개인정보가 아닌 파일’로: 먼저 무엇이 들어 있는지 알리고, 모두 ‘아님’으로 답하고, 한 번에 되돌린다."""
        self.w("명단.csv", self.people())
        self.w("의심.txt", "문의 abcd12@example.kr\n다른 글\nqwer34@example.kr\n")
        self.w("의심2.txt", "문의 zxcv56@example.kr\n")
        t = self.start()
        weak, all_ = [self.at("의심2.txt"), self.at("의심.txt"), self.at("의심.txt")], [f["index"] for f in self.sc.files]
        a = t.about(weak)
        self.assertEqual((a["files"], a["n"], a["firm"], a["firm_files"], a["list"]), (2, 3, 0, 0, [{"name": "의심.txt", "n": 2}, {"name": "의심2.txt", "n": 1}]))
        a = t.about(all_)
        self.assertEqual((a["files"], a["firm_files"], a["list"][0]["name"]), (3, 1, "명단.csv"))
        self.assertGreaterEqual(a["firm"], 15)
        before = [look(f) for f in self.sc.files]
        r = self.ok(t.answer_files(weak, "no"))
        self.assertEqual((r["n"], sorted(r["moved"]), t.counts()["fin"]), (3, ["의심.txt", "의심2.txt"], 2))
        self.ok(t.undo())
        self.assertEqual([look(f) for f in self.sc.files], before)

    def test_other_files_with_the_same_value(self):
        same = "담당 박서연 010-2345-6789\n"
        self.w("가.txt", same)
        self.w("나.txt", "담당 최지훈 010-4567-8901\n" + same + "다시 010-2345-6789\n")
        self.w("다.txt", "담당 최지훈 010-4567-8901\n")
        t = self.start()
        i, s = self.at("가.txt"), next(k for k, x in enumerate(self.f("가.txt")["findings"]) if x["type_id"] == "mobile")
        c = t.file(i, {"sel": [s]})["card"]
        self.assertEqual((c["same"], c["n_others"], [(x["name"], x["n"]) for x in c["others"]]), ("다른 파일 1개", 1, [("나.txt", 2)]))
        o = c["others"][0]
        self.assertEqual((o["i"], self.sc.files[o["i"]]["findings"][o["s"]]["vh"]), (self.at("나.txt"), self.f("가.txt")["findings"][s]["vh"]))
        c = t.file(o["i"], {"sel": [o["s"]]})["card"]
        self.assertEqual((c["same"], c["n_here"], c["spots"]), ("이 파일에 2곳 · 다른 파일 1개", 2, [x["location"] for x in self.f("나.txt")["findings"] if x["vh"] == self.f("가.txt")["findings"][s]["vh"]]))
        self.assertEqual(t.file(i, {"sel": [s]})["card"]["spots"], [])           # 이 파일에 한 곳뿐이면 '찾은 곳'에 이미 있다

    def test_answers_to_many_say_how_many_were_seen(self):
        """묶음·파일·표에 한꺼번에 답하면 몇 건을 보고 답했는지 답 기록에 남는다 (D-237 '구현할 때 지킬 것' 2)."""
        self.w("명단.csv", "성명,휴대전화\n" + "".join(f"{n},010-2345-{6700 + k}\n" for k, n in enumerate(("박서연", "최지훈", "김하늘", "이도윤"))))
        self.w("가.txt", "담당 박서연 010-4567-8901\n")
        t = self.start()
        i, g = self.at("명단.csv"), None
        why = lambda i: {x.get("ok") or x.get("fp") or "" for x in self.sc.files[i]["findings"]}
        g = next(g for g in t.file(i, {})["groups"] if g["type"] == "휴대전화번호")
        self.ok(t.answer_file(i, {"group": g["k"], "left": True, "unseen": 3}, "ok"))
        self.assertEqual({w.split(" — ")[-1] for w in why(i) if w}, {"4건 가운데 1건을 보고 답함"})
        self.ok(t.undo())
        self.ok(t.answer_file(i, {"group": g["k"], "left": True}, "no"))
        self.assertIn("4건에 한꺼번에 답함", " ".join(why(i)))
        self.ok(t.undo())
        self.ok(t.answer_table({"file": i}, "ok"))
        self.assertIn("표에서 8건에 한꺼번에 답함", " ".join(why(i)))
        self.ok(t.undo())
        self.ok(t.answer_files([i, self.at("가.txt")], "ok"))
        self.assertIn("파일 2개의 10건에 한꺼번에 답함", " ".join(why(self.at("가.txt"))))
        self.ok(t.undo())
        self.ok(t.answer_file(i, {"items": [0]}, "ok"))
        self.assertFalse([w for w in why(i) if " — " in w])                       # 한 건씩 한 답에는 적지 않는다

    def test_what_kind_of_file(self):
        self.w("의심.txt", "문의 abcd12@example.kr\n" + "가" * 1024)
        t = self.start()
        d = t.file(self.at("의심.txt"), {})
        self.assertEqual((d["kind"], d["size"]), ("텍스트", "3KB"))
        self.assertEqual([T.size_text(n) for n in (0, 1023, 1024, 1536 * 1024, 5 * 1024 ** 3)], ["0바이트", "1,023바이트", "1KB", "1.5MB", "5.0GB"])

    def test_cut_archive_says_how_much_is_shown(self):
        """안의 문서마다 앞쪽만 적은 압축은 건수를 모두 센 것임을 알린다."""
        self.zip("모음.zip", {f"{n}.csv": "번호,연락처\n" + "".join(f"{i},010-4567-{1000 + i}\n" for i in range(150)) for n in "가나"})
        t = self.start(max_findings_per_file=100)
        i = self.at("모음.zip")
        self.assertEqual((self.f("모음.zip")["truncated"], self.f("모음.zip")["total"]), (True, 300))
        note = next(x for x in t.file(i, {})["notes"] if "앞쪽" in x["t"])
        self.assertEqual(note["t"], "안의 파일 2개는 찾은 것이 많아 앞쪽 100건씩만 적었습니다")

    def test_questions_go_on_within_the_group(self):
        """의심만 있는 파일은 묻는 것부터. 답하면 같은 묶음의 다음 것으로, 다 답하면 물음이 끝난다."""
        self.w("의심.txt", "문의 abcd12@example.kr\n다른 글\nqwer34@example.kr\n")
        t = self.start()
        i = self.at("의심.txt")
        d = t.file(i, {"enter": True})
        self.assertEqual((d["ask"], d["sel"], d["card"]["ask"]), ("0", [0], "개인이 쓰는 이메일인가요?"))
        self.ok(t.answer_file(i, {"items": [0]}, "ok"))
        d = t.file(i, {"next": {"key": "0", "after": 0}})
        self.assertEqual((d["ask"], d["sel"]), ("0", [1]))
        self.ok(t.answer_file(i, {"items": [1]}, "ok"))
        d = t.file(i, {"next": {"key": "0", "after": 1}})
        self.assertEqual((d["ask"], d["sel"], d["left"]), ("", [], 0))
        self.assertEqual(t.file(i, {"enter": True})["ask"], "")

    def test_many_answers_become_one_rule(self):
        self.w("많음.csv", "구분,연락처\n" + "".join(f"가,010-4567-{1000 + i}\n" for i in range(T.WIDE + 60)))
        t = self.start()
        i = self.at("많음.csv")
        g = t.file(i)["groups"][0]
        self.ok(t.answer_file(i, {"group": g["k"]}, "no"))
        exc = A.exceptions_for_scan()
        self.assertEqual((len(exc["file_types"]), exc["locations"]), (1, []))
        self.assertEqual(R.place(self.f("많음.csv")), "fin")
        self.ok(t.answer_file(i, {"items": [3]}, ""))                          # 하나만 답을 지움
        self.assertEqual(self.said("많음.csv"), "".join("-" if k == 3 else "x" for k in range(T.WIDE + 60)))
        self.ok(t.answer_file(i, {"items": [5]}, "ok"))                        # 하나만 다르게
        again = self.start()
        self.assertEqual(self.said("많음.csv"), "".join({3: "-", 5: "o"}.get(k, "x") for k in range(T.WIDE + 60)))
        self.ok(again.answer_file(self.at("많음.csv"), {"all": True}, ""))          # 모두 지우면 넓은 답도 없어진다
        exc = A.exceptions_for_scan()
        self.assertEqual([exc[k] for k in ("file_types", "locations", "ok_locations", "no_locations")], [[], [], [], []])

    def test_random_answers_match_what_was_asked(self):
        """마지막에 한 답이 이긴다: 어떤 범위로 어떤 차례로 답해도, 고른 것은 그 답이 되고 고르지 않은 것은 그대로다.
        새로 검사해도 같고, 하나씩 되돌리면 앞의 상태로 돌아간다."""
        two = "성명,연락처,비상 연락처,이메일\n" + "".join(
            f"{NAMES[i % 5]},010-2345-{1000 + i % 7},010-2345-{1000 + i % 3},abc{i % 4}@example.kr\n" for i in range(12))
        self.w("가.csv", two)
        self.w("나.csv", two)                                                   # 내용이 같은 파일
        self.w("다.txt", "박서연 010-2345-1001\n문의 abc1@example.kr\n010-2345-1002, 010-2345-1002\n")
        self.zip("라.zip", {"안/마.csv": two.replace("2345-100", "4567-100"), "바.txt": "최지훈 010-2345-1001\n"})
        rnd = random.Random(258)
        with mock.patch.object(T, "WIDE", 8):
            t = self.start()
            files = [f for f in self.sc.files if f["findings"]]
            self.assertEqual(len(files), 4)

            def place(i, x):                                                    # 답이 갈릴 수 없는 것끼리는 같은 열쇠
                f = self.sc.files[i]
                return (f["size"], x["type_id"], x["location"], x["vh"])

            want = {place(f["index"], x): "" for f in files for x in f["findings"]}
            was: dict = {}                                                      # 되돌릴 것의 번호 → 그 답을 하기 앞의 상태
            for turn in range(160):
                last = t._undo_id
                f = self.sc.files[rnd.choice(files)["index"]]
                i, rows = f["index"], f["findings"]
                s, a = rnd.randrange(len(rows)), rnd.choice(("ok", "no", "no", ""))
                kind = rnd.choice(("item", "items", "group", "left", "all", "one", "col", "doc", "every", "kind", "table"))
                v = t.view(f)
                g, k = v.place(s)
                if kind == "item":
                    picked, r = [(i, j) for j in g.items[k][1]], t.answer_file(i, {"items": [s]}, a)
                elif kind == "items":
                    many = rnd.sample(range(len(rows)), 3)
                    picked, r = [(i, j) for m in many for j in v.place(m)[0].items[v.place(m)[1]][1]], t.answer_file(i, {"items": many}, a)
                elif kind in ("group", "left"):
                    left = kind == "left"
                    picked = [(i, j) for item in g.items if not left or not v.answer_of(rows, item) for j in item[1]]
                    r = t.answer_file(i, {"group": g.key, "left": left}, a)
                elif kind == "all":
                    picked, r = [(i, j) for j in range(len(rows))], t.answer_file(i, {"all": True}, a)
                elif kind == "table":
                    q = {"type": rnd.choice(("mobile", "name")), "answer": "yet"}
                    a = a or "ok"
                    picked = [(h["index"], j) for h in self.sc.files for j, y in enumerate(h["findings"]) if y["type_id"] == q["type"] and not R.said(y)]
                    r = t.answer_table(q, a)
                else:
                    x = rows[s]
                    same = {"one": lambda y: y is x, "kind": lambda y: y["type_id"] == x["type_id"],
                            "doc": lambda y: y["vh"] == x["vh"], "every": lambda y: y["vh"] == x["vh"],
                            "col": lambda y: y["type_id"] == x["type_id"] and locs.col_key(y["location"]) == locs.col_key(x["location"])}[kind]
                    if kind == "col" and not locs.col_key(x["location"]):
                        picked = [(i, j) for _, L in g.items for j in L]
                    else:
                        picked = [(h["index"], j) for h in (self.sc.files if kind == "every" else [f]) for j, y in enumerate(h["findings"]) if same(y)]
                    r = t.answer_row(i, s, a, kind)
                with self.subTest(turn=turn, kind=kind, a=a, file=f["name"]):
                    if not picked:
                        self.assertIn("error", r)
                        continue
                    self.ok(r)
                    if t._undo_id != last:
                        was[t._undo_id] = dict(want)
                    for i, j in picked:
                        want[place(i, self.sc.files[i]["findings"][j])] = a
                    now = {place(h["index"], y): R.said(y) for h in self.sc.files for y in h["findings"]}
                    self.assertEqual(now, want)
            now = {f["path"]: look(f) for f in self.sc.files}
            keep = self.sc, t
            self.start()                                                        # 새로 검사해도 같다
            self.assertEqual({f["path"]: look(f) for f in self.sc.files}, now)
            self.sc, t = keep
            self.assertEqual(len(t.hist), T.Tidy.UNDO_MAX)
            while t.hist:
                r = self.ok(t.undo())
                self.assertEqual({place(h["index"], y): R.said(y) for h in self.sc.files for y in h["findings"]}, was[r["id"]])

    def test_open_the_value_chosen_in_the_table(self):
        """표에서 고른 값으로 파일을 열면 그 값이 든 묶음이 펼쳐지고 그 값이 골라져 있다."""
        self.w("메일.txt", "".join(f"문의 abcd{i}@example.kr\n" for i in range(12, 20)))
        t = self.start()
        i = self.at("메일.txt")
        r = t.file(i, {"to": 5})
        self.assertEqual((r["sel"], [bool(g["items"]) for g in r["groups"]], r["ask"]), ([5], [True], r["groups"][0]["k"]))
        self.ok(t.answer_file(i, {"items": [5]}, "ok"))
        self.assertEqual(t.file(i, {"to": 5})["ask"], "")                         # 이미 답한 값은 다시 묻지 않는다

    def test_changed_file_takes_no_answer(self):
        p = self.w("의심.txt", "문의 abcd12@example.kr\n")
        t = self.start()
        self.w("의심.txt", "문의 abcd12@example.kr\n박서연 010-2345-6789\n")
        r = t.answer_file(self.at("의심.txt"), {"items": [0]}, "no")
        self.assertTrue(r["changed"])
        self.assertEqual((self.said("의심.txt"), t.hist), ("-", []))
        r = self.ok(t.check(self.at("의심.txt")))
        self.assertEqual((r["same"], r["n"], os.path.basename(p)), (False, 3, r["name"]))

    def test_cut_file_is_read_again(self):
        """찾은 것이 많아 줄로 다 적지 못한 파일: 넓은 답은 적지 않은 것에도 걸리므로 다시 읽는다 (test_unlisted 에 자세히)."""
        self.w("많음.csv", "번호,연락처\n" + "".join(f"{i},010-4567-{1000 + i}\n" for i in range(150)))
        t = self.start(max_findings_per_file=100)
        i = self.at("많음.csv")
        self.assertTrue(self.f("많음.csv")["truncated"])
        with mock.patch.object(T, "QUICK", -1):                                   # 금방 읽을 수 없는 파일이면 알리고, 결과를 저장할 때 읽는다
            self.ok(t.answer_row(i, 0, "no", "kind"))
        self.assertEqual(t.counts()["stale"], 1)
        self.assertEqual(self.ok(t.refresh())["n"], 1)
        self.assertEqual((self.f("많음.csv")["fp_count"], R.place(self.f("많음.csv")), t.counts()["stale"]), (150, "fin", 0))


class DecideTest(Base):
    def test_plan_is_kept_in_the_saved_result(self):
        self.w("명단.csv", self.people())
        t = self.start()
        i = self.at("명단.csv")
        r = self.ok(t.decide([i], "lock"))
        self.assertEqual((r["who"], t.counts()["planned"], t.files("todo")["next"]), ("명단.csv 파일", 1, None))
        session_store.save(self.sc.snapshot())
        s2 = Scanner()
        s2.restore(session_store.load())
        self.assertEqual(s2.files[i]["plan"], "lock")
        self.ok(t.decide([i], ""))
        self.assertEqual(t.counts()["planned"], 0)
        self.ok(t.undo())
        self.assertEqual(self.f("명단.csv")["plan"], "lock")

    def test_keep_and_reopen(self):
        self.w("명단.csv", self.people())
        t = self.start()
        i, before = self.at("명단.csv"), look(self.f("명단.csv"))
        self.ok(t.answer_file(i, {"items": [0]}, "ok"))
        mine = look(self.f("명단.csv"))
        self.ok(t.finish([i], "keep", "제출 증빙"))
        f = self.f("명단.csv")
        self.assertEqual((f["status"], f["message"], R.place(f)), ("excepted", "예외: 보관 근거 있음 — 제출 증빙", "fin"))
        row = t.files("fin")["rows"][0]
        self.assertEqual((row["what"], row["why"], row["ran"]), ("그대로 두기", "제출 증빙", False))
        self.assertIn("맞음 1", row["ans"])
        self.assertIn("그대로 두기 · 제출 증빙", t.done()["rows"][0]["what"])
        self.ok(t.undo())
        self.assertEqual(look(self.f("명단.csv")), mine)
        self.ok(t.finish([i], "keep", "제출 증빙"))
        with mock.patch.object(self.sc, "rescan", side_effect=AssertionError):                  # 취소하면 다시 검사하지 않고 바로
            self.ok(t.reopen(i))
        self.assertEqual(look(self.f("명단.csv")), mine)
        self.ok(t.undo())                                                      # '다시 정하기'도 되돌린다
        self.assertEqual(self.f("명단.csv")["status"], "excepted")
        self.start()                                                            # 새 검사에서도 그대로
        f = self.f("명단.csv")
        self.assertEqual((f["status"], T.ended(f)["what"], T.ended(f)["why"]), ("excepted", "keep", "제출 증빙"))
        self.ok(self.t.reopen(self.at("명단.csv")))                                # 앞 결과가 없으면 다시 검사해 되살린다
        self.assertEqual(self.said("명단.csv").count("o"), 1)
        self.ok(self.t.answer_file(self.at("명단.csv"), {"all": True}, ""))
        self.assertEqual(look(self.f("명단.csv")), before)

    def test_unread_file(self):
        self.w("깨짐.docx", b"PK\x03\x04" + b"\x00" * 400)
        t = self.start()
        i, before = self.at("깨짐.docx"), look(self.f("깨짐.docx"))
        self.ok(t.finish([i], "seen", "직접 열어 보니 개인정보가 없음", "no"))
        row = t.files("unread")["rows"][0]
        self.assertEqual((row["said"], row["kind"]), ("no", "손상"))              # 정한 뒤에도 읽지 못한 파일 칸에 남아 바꿀 수 있다
        self.assertEqual(t.counts()["unread_set"], 1)
        self.assertEqual(t.files("fin")["rows"][0]["ans"], "검사하지 못함")
        self.ok(t.finish([i], "keep", "직접 열어 보니 개인정보가 있음", "yes"))        # 바꿈
        self.assertEqual(t.files("unread")["rows"][0]["said"], "yes")
        self.assertEqual([x["status"] for x in A.exceptions_for_scan()["files"]], ["keep"])
        self.ok(t.decide([i], "del"))                                          # 지우기로 바꿈
        self.assertEqual((self.f("깨짐.docx")["status"], self.f("깨짐.docx")["plan"], A.exceptions_for_scan()["files"]), ("cannot", "del", []))
        self.ok(t.undo())
        self.assertEqual(t.files("unread")["rows"][0]["said"], "yes")
        self.ok(t.undo())
        self.ok(t.undo())
        self.assertEqual(look(self.f("깨짐.docx")), before)
        self.ok(t.finish([i], "seen", "직접 열어 보니 개인정보가 없음", "no"))
        self.start()                                                            # 내용이 그대로면 다음 검사에서 다시 묻지 않는다
        self.assertEqual((self.f("깨짐.docx")["status"], self.t.counts()["unread"], T.ended(self.f("깨짐.docx"))["what"]), ("excepted", 0, "seen"))

    def test_unread_over_the_size_limit(self):
        """크기 상한에 걸린 파일도 직접 확인했다고 하면 다음 검사에서 다시 묻지 않는다."""
        self.w("큼.txt", "가" * 400_000)
        t = self.start(max_file_mb=1)
        self.assertEqual(t.files("unread")["rows"][0]["kind"], "크기·시간")
        self.ok(t.finish([self.at("큼.txt")], "seen", "직접 열어 보니 개인정보가 없음", "no"))
        self.assertEqual(self.start(max_file_mb=1).counts()["unread"], 0)

    def test_file_that_cannot_be_opened(self):
        """열 수 없어 파일 지문을 만들 수 없으면 이번 결과에만 적는다."""
        self.w("깨짐.docx", b"PK\x03\x04" + b"\x00" * 400)
        t = self.start()
        i = self.at("깨짐.docx")
        with mock.patch.object(A, "file_sha256", side_effect=PermissionError(13, "x")):
            self.assertTrue(self.ok(t.finish([i], "seen", "직접 확인", "no"))["once"])
        self.assertEqual((R.place(self.f("깨짐.docx")), A.exceptions_for_scan()["files"]), ("fin", []))
        self.ok(t.reopen(i))
        self.assertEqual(self.f("깨짐.docx")["status"], "cannot")


class OldResultTest(unittest.TestCase):
    """0.5.49까지의 결과에는 끝낸 기록(end)이 없다 — 상태와 문구에서 만든다"""

    def test_ended_from_status_and_message(self):
        for res, what, why in ((dict(status="excepted", exception="false_positive", message="예외: 파일 전체 오탐 — 견본 자료 — 확인함"), "fp", "견본 자료 — 확인함"),
                               (dict(status="excepted", exception="keep", message="예외: 보관 근거 있음 — 제출 증빙"), "keep", "제출 증빙"),
                               (dict(status="excepted", exception="keep", message="예외: 보관 근거 있음"), "keep", ""),
                               (dict(status="removed", message="완전 삭제함 (01:01)"), "wipe", ""),
                               (dict(status="removed", message="휴지통으로 보냄 (01:01)"), "recycle", "")):
            with self.subTest(res["message"]):
                e = T.ended(res)
                self.assertEqual((e["what"], e.get("why", "")), (what, why))


class RunTest(Base):
    def setUp(self):
        super().setUp()
        self.disk = "hdd"                             # 시험을 돌리는 PC 의 저장장치에 따라 안내가 달라지지 않게
        p = mock.patch.object(A, "disk_kind", lambda path: self.disk)
        p.start()
        self.addCleanup(p.stop)

    def plan(self, **ways):
        for way, names in ways.items():
            self.ok(self.t.decide([self.at(n) for n in names], way or "del"))

    def zips(self) -> dict:
        return {f["name"]: os.path.basename(f["end"]["zip"]) for f in self.sc.files if (f.get("end") or {}).get("zip")}

    def test_zip_names_are_the_ones_shown(self):
        """실행 화면에 적은 보관 파일의 이름이 실제로 만든 이름과 같다: 앞 이름이 같은 파일, 이미 있는 보관본 (D-260)"""
        for i, n in enumerate(("명단.csv", "명단.txt", "연락처.csv")):
            self.w(n, self.people(3 + i))
        self.w("연락처_암호화.zip", "앞서 만든 보관본")
        t = self.start()
        self.plan(lock=["명단.csv", "명단.txt", "연락처.csv"])
        info = t.run_info()
        shown = {x["name"]: x["zipname"] for x in info["lock"]}
        self.assertEqual(shown, {"명단.csv": "명단_암호화.zip", "명단.txt": "명단_암호화(2).zip", "연락처.csv": "연락처_암호화(2).zip"})
        self.ok(t.run_start(info["sig"], True, True, PW))
        self.assertEqual(self.finish_run()["ok"], 3)
        self.assertEqual(self.zips(), shown)

    def test_bundle_name_is_the_one_shown(self):
        """하나로 묶을 때도 적은 이름 그대로: 비밀번호를 적는 사이에 분이 바뀌거나, 그 사이 파일 하나가 없어지거나, 하나만 남겨도 (D-260)"""
        say = time.strftime

        def later(form, *a):                                    # 실행할 때는 화면을 연 때와 분이 다르다
            return say(form.replace("%H%M", "9999"), *a)
        for gone in (False, True):
            for n in ("가.csv", "나.csv"):
                self.w(n, self.people(3 + (n == "나.csv")))
            t = self.start()
            self.plan(lock=["가.csv", "나.csv"])
            info = t.run_info()
            if gone:
                os.remove(self.f("가.csv")["path"])
            with mock.patch.object(time, "strftime", later):
                self.ok(t.run_start(info["sig"], True, False, PW))
                self.finish_run()
            self.assertEqual(set(self.zips().values()), {info["bundle"]})
            self.assertEqual(len(self.zips()), 1 if gone else 2)
        self.w("다.csv", self.people(5))
        t = self.start()
        self.plan(lock=["다.csv"])
        info = t.run_info()
        self.ok(t.run_start(info["sig"], True, False, PW))
        self.finish_run()
        self.assertEqual(self.zips(), {"다.csv": info["lock"][0]["zipname"]})

    def test_run_deletes_then_locks(self):
        for n in ("가.csv", "나.csv", "다.csv", "라.csv"):
            self.w(n, self.people(3 + "가나다라".index(n[0])))
        t = self.start()
        self.ok(t.answer_file(self.at("가.csv"), {"items": [0]}, "ok"))
        self.plan(**{"del": ["가.csv", "나.csv"], "lock": ["다.csv"]})
        info = t.run_info()
        self.assertEqual((info["n_del"], info["n_lock"], info["lock"][0]["zipname"]), (2, 1, "다_암호화.zip"))
        self.assertEqual(t.run_notes(), [])
        for self.disk, say in (("ssd", "지울 파일과 보관할 파일의 원본이 SSD에 있습니다."), ("network", "파일 3개는 네트워크 위치에 있습니다.")):
            self.assertEqual([x["t"] for x in t.run_notes()], [say])
        self.assertIn("8자", t.run_start(info["sig"], True, True, "짧음")["error"])
        self.assertTrue(t.run_start("다른 표시", True, True, PW)["stale"])
        self.assertTrue(os.path.exists(self.f("가.csv")["path"]))
        self.ok(t.run_start(info["sig"], True, True, PW, "보존 기간"))
        r = self.finish_run()
        self.assertEqual((r["ok"], r["total"], r["left"], r["changed"], r["failed"], r["shared"], r["error"]), (3, 3, 0, [], [], [], ""))
        self.assertEqual(sorted(os.listdir(self.dir)), ["다_암호화.zip", "라.csv"])
        ends = {f["name"]: T.ended(f)["what"] for f in self.sc.files if R.place(f) == "fin"}
        self.assertEqual(ends, {"가.csv": "wipe", "나.csv": "wipe", "다.csv": "encrypt"})
        self.assertEqual((t.counts()["fin"], t.counts()["todo"], t.counts()["undo"]), (3, 1, None))
        self.assertEqual({x["name"] for x in t.files("fin")["rows"]}, {"가.csv", "나.csv", "다_암호화.zip"})
        self.assertEqual(A.exceptions_for_scan()["ok_locations"], [])                # 완전 삭제한 파일의 답은 지운다
        d = t.done()
        self.assertEqual((d["end"], d["ends"]["wipe"], d["ends"]["encrypt"], d["todo"]), (3, 2, 1, 1))
        row = next(x for x in d["rows"] if x["name"] == "다.csv")
        self.assertEqual((row["what"], row["did"], row["more"]), ("암호를 걸어 보관 · 다_암호화.zip", "암호를 걸어 보관", "다_암호화.zip"))
        self.assertEqual(row["kinds"], R.named(T.ended(self.f("다.csv"))["had"]))                 # 모두 주고, 화면이 칸에 들어가는 데까지 적는다 (D-260)
        self.assertEqual(row["kinds"][0][0], "주민등록번호")
        self.assertEqual([x["action"] for x in A.history() if x["detail"].endswith("보존 기간")], ["wipe", "wipe", "encrypt"])       # 적은 까닭은 지운 파일에도 남는다

    def test_every_table_says_the_same_contents(self):
        """정리할 파일·실행·마침의 '들어 있는 것'이 같다. 민감정보도 빠지지 않고, 끝낸 뒤에도 남는다 (D-260)."""
        for n in ("가.txt", "나.txt"):
            self.w(n, "이름 김도윤 연락처 010-4567-8901 우울증 진단\n이름 이하은 연락처 010-4567-8902\n")
        t = self.start()
        want = [["민감정보(건강)", 2], ["휴대전화번호", 2], ["성명", 2]]
        self.assertEqual([x["top"] + x["low"] for x in t.files("todo")["rows"]], [want, want])
        self.assertEqual([x["kinds"] for x in t.done()["rows"]], [want, want])
        self.ok(t.finish([self.at("나.txt")], "keep", "계속 쓰는 자료"))
        self.plan(**{"del": ["가.txt"]})
        info = t.run_info()
        self.assertEqual([x["kinds"] for x in info["del"]], [want])
        self.ok(t.run_start(info["sig"], True, True, ""))
        self.finish_run()
        self.assertEqual({x["name"]: x["kinds"] for x in t.done()["rows"]}, {"가.txt": want, "나.txt": want})

    def test_unread_file_can_be_deleted(self):
        """읽지 못한 파일을 지우면 끝낸 파일로 가고, 읽지 못한 파일 칸에 남지 않는다."""
        self.w("깨짐.docx", b"PK\x03\x04" + b"\x00" * 400)
        t = self.start()
        self.plan(**{"del": ["깨짐.docx"]})
        self.assertEqual((t.run_info()["del"][0]["unread"], t.files("unread")["rows"][0]["plan"]), (True, "del"))
        self.ok(t.run_start(t.run_info()["sig"], True, True, ""))
        self.assertEqual(self.finish_run()["ok"], 1)
        self.assertEqual((t.files("unread")["rows"], t.counts()["unread"], t.counts()["unread_set"]), ([], 0, 0))
        self.assertEqual([(x["name"], x["ran"]) for x in t.files("fin")["rows"]], [("깨짐.docx", True)])

    def test_only_doubtful_files_are_told_first(self):
        """‘의심’만 나온 파일은 실행하기 전에 먼저 알린다. 하나라도 맞다고 답했으면 알리지 않는다 (D-212)."""
        self.w("명단.csv", self.people())
        self.w("의심.txt", "문의 abcd12@example.kr\n다른 글\nqwer34@example.kr\n")
        t = self.start()
        self.plan(**{"del": ["명단.csv", "의심.txt"]})
        self.assertEqual([(x["name"], x["doubt"]) for x in t.run_info()["del"]], [("명단.csv", False), ("의심.txt", True)])
        self.assertEqual([x["t"] for x in t.run_notes()], ["의심.txt 파일에서는 ‘의심’만 나왔습니다."])
        self.ok(t.answer_file(self.at("의심.txt"), {"items": [0]}, "ok"))
        self.assertEqual(t.run_notes(), [])

    def test_progress_and_time_left(self):
        """진행 막대는 파일의 크기와 할 일의 양으로 재고, 단계는 쉬운 말로 알리고, 남은 시간을 어림한다."""
        for n, k in (("작음.csv", 3), ("큼.csv", 9000), ("보관.csv", 3000)):
            self.w(n, self.people(k))
        t = self.start()
        self.plan(**{"del": ["작음.csv", "큼.csv"], "lock": ["보관.csv"]})
        seen, wipe, lock = [], A.wipe_file, A.encrypt_files

        def note():
            s = t.run_status()
            seen.append((s["name"], s["stage"], s["frac"], s["wait"]))

        def half_way(path, on_bytes=None, **k):
            t.job["at"] = time.monotonic() - 10                                      # 10초 동안 한 것으로 본다
            on_bytes(os.path.getsize(path) // 2)
            note()
            return wipe(path, on_bytes=on_bytes, **k)

        def told(paths, password, bundle, reason, progress=None, **k):
            return lock(paths, password, bundle, reason, progress=lambda info: (progress(info), note()), **k)
        with mock.patch.object(A, "wipe_file", half_way), mock.patch.object(A, "encrypt_files", told):
            self.ok(t.run_start(t.run_info()["sig"], True, True, PW))
            self.assertEqual(self.finish_run()["ok"], 3)
        self.assertEqual([x[2] for x in seen], sorted(x[2] for x in seen))             # 막대는 뒤로 가지 않는다
        name, stage, frac, wait = next(x for x in seen if x[0] == "큼.csv")
        self.assertEqual((stage, .2 < frac < .7, abs(wait - 10 * (1 - frac) / frac) <= 1), ("덮어쓰고 지우는 중", True, True))
        self.assertLessEqual({"암호를 걸어 압축하는 중", "압축 파일을 열어 내용을 확인하는 중"}, {x[1] for x in seen if x[0] == "보관.csv"})
        self.assertEqual((t.run_status()["k"], t.run_status()["frac"]), (3, 1.0))

    def test_changed_failed_and_shared(self):
        a, b, c = (self.w(n, self.people(k)) for k, n in enumerate(("바뀜.csv", "연결.csv", "막힘.csv"), 3))
        t = self.start()
        other = os.path.join(self.appdata, "다른이름.csv")
        os.link(b, other)
        self.plan(**{"del": ["바뀜.csv", "연결.csv"], "lock": ["막힘.csv"]})
        self.w("바뀜.csv", self.people(9))
        self.assertIn("다른 파일과 함께", t.run_notes()[-1]["t"])
        real = A._check_target

        def check(p):
            if p == c:
                raise A.ActionError("다른 프로그램이 파일을 열고 있거나 권한이 없습니다")
            return real(p)
        with mock.patch.object(A, "_check_target", check):
            self.ok(t.run_start(t.run_info()["sig"], True, True, PW))
            r = self.finish_run()
        self.assertEqual((r["ok"], [x["name"] for x in r["changed"]], [x["name"] for x in r["failed"]], [x["name"] for x in r["shared"]], r["left"]),
                         (1, ["바뀜.csv"], ["막힘.csv"], ["연결.csv"], 0))
        self.assertEqual((os.path.exists(a), os.path.exists(b), os.path.exists(c), os.path.exists(other)), (True, False, True, True))
        self.assertEqual((self.f("바뀜.csv").get("plan"), self.f("막힘.csv")["plan"]), (None, "lock"))        # 바뀐 것은 다시 정하게, 실패한 것은 다시 해 볼 수 있게
        self.assertIn("그대로 있습니다", t.files("fin")["rows"][0]["rest"])
        self.assertEqual(self.ok(t.recheck([x["i"] for x in r["changed"]]))["n"], 1)
        self.assertGreater(self.f("바뀜.csv")["total"], 30)

    def test_stop_after_the_file_in_hand(self):
        for n in "가나다":
            self.w(f"{n}.csv", self.people(3))
        t = self.start()
        self.plan(**{"del": ["가.csv", "나.csv"], "lock": ["다.csv"]})
        real = A.wipe_file

        def wipe(path, **k):
            t.run_stop()
            return real(path, **k)
        with mock.patch.object(A, "wipe_file", wipe):
            self.ok(t.run_start(t.run_info()["sig"], True, True, PW))
            r = self.finish_run()
        self.assertEqual((r["ok"], r["left"], r["stopped"]), (1, 2, True))
        self.assertEqual(sorted(f["plan"] for f in self.sc.files if f.get("plan")), ["del", "lock"])
        self.ok(t.run_start(t.run_info()["sig"], True, True, PW))                   # 남은 것을 이어서
        self.assertEqual(self.finish_run()["ok"], 2)

    def test_one_archive_for_all(self):
        for n in "가나다":
            self.w(f"{n}.csv", self.people(3))
        t = self.start()
        self.plan(lock=["가.csv", "나.csv", "다.csv"])
        self.ok(t.run_start(t.run_info()["sig"], True, False, PW))
        self.assertEqual(self.finish_run()["ok"], 3)
        left = os.listdir(self.dir)
        self.assertEqual(len(left), 1)
        self.assertEqual({r["name"] for r in t.files("fin")["rows"]}, set(left))

    def test_nothing_else_while_running(self):
        self.w("가.csv", self.people(3))
        t = self.start()
        self.plan(**{"del": ["가.csv"]})
        gate, i = T.threading.Event(), self.at("가.csv")
        real = A.wipe_file

        def wipe(path, **k):
            gate.wait(10)
            return real(path, **k)
        with mock.patch.object(A, "wipe_file", wipe):
            self.ok(t.run_start(t.run_info()["sig"]))
            try:
                for r in (t.answer_file(i, {"all": True}, "no"), t.decide([i], ""), t.finish([i], "keep"), t.undo(), t.reopen(i), t.check(i), t.run_start("x")):
                    self.assertIn("error", r)
                end = time.time() + 10
                while not t.run_status()["name"] and time.time() < end:
                    time.sleep(.01)
                self.assertEqual(t.run_status()["name"], "가.csv")
            finally:
                gate.set()
            self.finish_run()


class FixTest(Base):
    def test_fixed_file(self):
        self.w("명단.csv", self.people(4))
        t = self.start()
        i = self.at("명단.csv")
        self.assertTrue(self.ok(t.check(i, True))["same"])                       # 고치지 않았으면 그대로
        self.assertEqual(R.place(self.f("명단.csv")), "todo")
        had = R.named(self.f("명단.csv")["counts"])
        self.w("명단.csv", "번호,내용\n1,가\n")
        r = self.ok(t.check(i, True))
        self.assertEqual((r["clean"], r["place"]), (True, "fin"))
        self.assertIn("주민등록번호", r["had"])
        row = t.files("fin")["rows"][0]
        self.assertEqual((row["what"], row["ran"]), ("직접 고친 뒤 다시 검사", True))
        self.assertEqual((t.done()["rows"][0]["pre"], t.done()["rows"][0]["kinds"]), ("고치기 전 ", had))

    def test_answers_go_with_the_values_that_stayed(self):
        self.w("의심.txt", "가 abcd12@example.kr\n나 qwer34@example.kr\n다 zxcv56@example.kr\n")
        t = self.start()
        i = self.at("의심.txt")
        self.ok(t.answer_file(i, {"items": [0]}, "no"))
        self.ok(t.answer_file(i, {"items": [2]}, "ok"))
        self.w("의심.txt", "첫 줄을 넣음\n가 abcd12@example.kr\n다 zxcv56@example.kr\n새것 poiu78@example.kr\n")
        r = self.ok(t.check(i, True))
        self.assertEqual((r["clean"], r["n"], self.said("의심.txt")), (False, 2, "xo-"))

    def test_archive_that_still_has_an_unread_file(self):
        """개인정보를 뺀 압축을 다시 검사했을 때, 안에 읽지 못한 문서가 있으면 '고쳐서 없앰'이 아니라 '읽지 못한 파일'이다 (D-259)."""
        bad = b"PK\x03\x04" + b"\x00" * 400
        p = self.zip("자료.zip", {"명단.csv": self.people(3), "보고서.docx": bad})
        self.zip("묶음.zip", {"보고서.docx": bad, "붙임.docx": bad})
        t = self.start()
        i, c = self.at("자료.zip"), t.counts()
        self.assertEqual((c["todo"], c["unread"], c["empty"]), (1, 1, 0))
        row = t.files("unread")["rows"][0]
        self.assertEqual((row["name"], row["skips"]), ("묶음.zip", 2))
        self.assertIn("안의 파일 2개를 하나도 읽지 못함", row["why"])
        self.assertTrue(any("검사하지 못한 파일 2개" in x["t"] and len(x["more"]) == 2 for x in t.file(row["i"], {})["notes"]))
        os.remove(p)
        self.zip("자료.zip", {"명단.csv": "번호,내용\n1,가\n", "보고서.docx": bad})
        r = self.ok(t.check(i, True))
        self.assertEqual((r["clean"], r["place"], self.f("자료.zip").get("end")), (False, "unread", None))
        os.remove(p)
        self.zip("자료.zip", {"명단.csv": "번호,내용\n1,가\n둘,나\n"})
        self.assertEqual((self.ok(t.check(i, True))["clean"], R.place(self.f("자료.zip"))), (True, "fin"))

    def test_file_that_is_gone(self):
        p = self.w("명단.csv", self.people(4))
        t = self.start()
        os.remove(p)
        r = self.ok(t.check(self.at("명단.csv"), True))
        self.assertTrue(r["gone"])
        self.assertEqual((t.files("fin")["rows"][0]["what"], t.done()["ends"]["gone"]), ("직접 지움", 1))


class TableTest(Base):
    def setUp(self):
        super().setUp()
        self.w("명단.csv", self.people(30))
        self.w("의심.txt", "문의 abcd12@example.kr\n다른 글\nabc1@example.kr\n")
        self.t = self.start()

    def test_filters_and_counts(self):
        t = self.t
        n = sum(len(f["findings"]) for f in self.sc.files)
        r = t.table({})
        self.assertEqual((r["total"], r["base"], len(r["rows"]), r["all_types"]), (n, n, T.TABLE, n))
        self.assertEqual(sum(x["n"] for x in r["types"]), n)
        self.assertEqual(sum(x["n"] for x in r["grades"]), n)
        r = t.table({"type": "email", "grade": "suspect"})
        self.assertEqual((r["total"], {x["file"] for x in r["rows"]}, r["yet"], r["yet_files"]), (2, {"의심.txt"}, 2, 1))
        self.assertEqual(sum(x["n"] for x in r["grades"]), 32)                   # 등급마다의 수는 등급 거르기를 뺀 수
        self.assertEqual({x["id"]: x["n"] for x in r["types"]}, {"email": 2})      # 항목마다의 수는 항목 거르기를 뺀 수
        self.assertEqual(t.table({"text": "의심.txt"})["total"], 2)
        self.assertEqual(t.table({"file": self.at("의심.txt")})["total"], 2)
        self.assertEqual(t.table({}, 99999)["offset"], n // T.TABLE * T.TABLE if n % T.TABLE else n - T.TABLE)
        self.assertEqual(t.table({}, 0, [self.at("의심.txt"), 0])["offset"], (n - 2) // T.TABLE * T.TABLE)

    def test_row_and_answers(self):
        t = self.t
        i = self.at("명단.csv")
        s = next(k for k, x in enumerate(self.f("명단.csv")["findings"]) if x["type_id"] == "email" and x["location"].startswith("3행"))
        r = t.row(i, s)
        self.assertEqual({x["v"]: x["name"] for x in r["scopes"]}["every"], "모든 파일의 같은 값 2건")
        self.assertTrue(r["law"])
        before = [(x["i"], x["s"]) for x in t.table({"type": "email"})["rows"]]
        self.ok(t.answer_row(i, s, "no", "every"))
        now = t.table({"type": "email"})
        self.assertEqual([(x["i"], x["s"]) for x in now["rows"]], before)          # 답해도 줄의 자리가 바뀌지 않는다
        self.assertEqual([(x["file"], x["a"]) for x in now["rows"] if x["a"]], [("명단.csv", "no"), ("의심.txt", "no")])
        self.ok(t.answer_row(i, s, "", "every"))
        self.assertEqual((A.exceptions_for_scan()["values"], A.exceptions_for_scan()["no_locations"]), ({}, []))
        r = self.ok(t.answer_table({"type": "email", "text": "example.kr"}, "ok"))
        self.assertEqual((r["n"], t.table({"type": "email", "answer": "ok"})["total"]), (32, 32))
        self.ok(t.undo())
        self.assertEqual(t.table({"answer": "ok"})["total"], 0)

    def test_files_come_in_the_same_order_every_time(self):
        """검사가 끝난 차례는 할 때마다 뒤섞인다. 표는 폴더와 이름 차례로 (D-260)."""
        self.assertEqual(list(dict.fromkeys(x["file"] for off in (0, 50, 100) for x in self.t.table({}, off)["rows"])), ["명단.csv", "의심.txt"])
        self.sc.files.reverse()
        for i, f in enumerate(self.sc.files):
            f["index"] = i
        self.sc._gen += 1
        self.assertEqual(self.t.table({})["rows"][0]["file"], "명단.csv")

    def test_what_is_beside(self):
        """함께 있는 것: 값까지 적은 것과 이름만 적은 것을 함께 준다. 자리가 모자라는 줄은 이름만 적는다 (D-260)."""
        x = next(x for x in self.t.table({"type": "email", "file": self.at("명단.csv")})["rows"])
        self.assertEqual((x["kin"], x["beside"]), (["성명", "휴대전화번호"], 2))
        self.assertTrue(all(a.startswith(b + " ") for a, b in zip(x["near"], x["kin"])))
        x = self.t.table({"file": self.at("의심.txt")})["rows"][0]
        self.assertEqual((x["near"], x["kin"], x["beside"]), ([], [], 0))

    def test_answer_goes_on_to_the_next_row(self):
        """표에서 답하면 다음의 아직 답하지 않은 줄을 알려 준다. 끝까지 답했으면 앞쪽에 남은 줄."""
        t = self.t
        L = [(x["i"], x["s"]) for x in t.table({"type": "email", "grade": "suspect"})["rows"]]
        self.assertEqual(len(L), 2)
        self.assertEqual(self.ok(t.answer_row(*L[1], "ok"))["next"], list(L[0]))
        self.assertIsNone(self.ok(t.answer_row(*L[0], "no"))["next"])
        self.assertNotIn("next", self.ok(t.answer_row(*L[0], "")))                 # 답을 지우면 그 줄에 머문다

    def test_sensitive_counts_follow_the_filters(self):
        """민감정보마다의 수도 다른 거르기를 따른다. 고른 항목·민감정보는 0건이어도 단추를 남겨 다시 눌러 풀 수 있게 한다."""
        self.w("상담.txt", "이름 김도윤 연락처 010-4567-8901 우울증 진단\n이름 이하은 연락처 010-4567-8902\n")
        t = self.start()
        all_ = {x["id"]: x["n"] for x in t.table({})["tags"]}
        self.assertEqual(list(all_), ["건강"])
        self.assertEqual({x["id"]: x["n"] for x in t.table({"file": self.at("상담.txt")})["tags"]}, all_)
        self.assertEqual(t.table({"file": self.at("명단.csv")})["tags"], [])
        self.assertEqual({x["id"]: x["n"] for x in t.table({"sens": "건강", "type": "mobile"})["tags"]}, {"건강": 1})
        r = t.table({"file": self.at("명단.csv"), "sens": "건강", "type": "card"})
        self.assertEqual((r["total"], [(x["id"], x["n"]) for x in r["tags"]], [(x["id"], x["n"]) for x in r["types"] if x["id"] == "card"]), (0, [("건강", 0)], [("card", 0)]))

    def test_same_values_together(self):
        self.w("같은값.txt", "abcd12@example.kr\n가\nabcd12@example.kr\n나\nzxcv56@example.kr\n")
        t = self.start()
        q = {"file": self.at("같은값.txt"), "group": True}
        r = t.table(q)
        self.assertEqual([x["n"] for x in r["rows"]], [2, 1])
        self.ok(t.answer_row(self.at("같은값.txt"), r["rows"][0]["s"], "no", "one", True))
        self.assertEqual(self.said("같은값.txt"), "xx-")


class ManyTest(Base):
    def test_table_says_how_many_were_found_in_all(self):
        """많이 나온 파일은 앞쪽만 적어 두므로, 표의 수와 찾은 수가 다르면 둘 다 알려 준다."""
        self.w("큰 명단.csv", "성명,휴대전화\n" + "".join(f"{NAMES[i % 10]},010-{2345 + i}-{1000 + i * 7}\n" for i in range(90)))
        self.w("메모.txt", "담당 박서연 010-5274-3618\n")
        t = self.start(max_findings_per_file=100)
        big, memo = self.f("큰 명단.csv"), self.f("메모.txt")
        self.assertTrue(big["truncated"])
        self.assertEqual((big["total"], len(big["findings"]), memo["total"]), (180, 100, 2))
        r = t.table({}, 0)
        self.assertEqual((r["found"], r["base"], r["cut"], t.counts()["found"]), (182, 102, 1, 182))
        one = t.table({"file": big["index"]}, 0)
        self.assertEqual((one["one"], one["total"]), (180, 100))
        one = t.table({"file": memo["index"]}, 0)
        self.assertEqual((one["one"], one["total"]), (2, 2))

    def test_number_to_answer_at_once_is_the_number_answered(self):
        """같은 값을 묶어 보아도, 한꺼번에 답하는 수는 묶은 줄이 아니라 실제로 답하는 건수다."""
        self.w("명단.csv", "성명,휴대전화\n" + "".join(f"{NAMES[i % 3]},010-{2345 + i}-{1000 + i * 7}\n" for i in range(12)))
        t = self.start()
        q = {"file": self.at("명단.csv"), "group": True}
        r = t.table(q, 0)
        self.assertEqual((r["total"], r["hits"], r["yet"], r["one"]), (15, 24, 24, 24))
        self.assertEqual(t.table(dict(q, group=False), 0)["hits"], 24)
        q["type"] = "name"
        r = t.table(q, 0)
        self.assertEqual((r["total"], r["hits"], r["yet"], r["yet_list"][0]["n"]), (3, 12, 12, 12))
        x = r["rows"][0]                                    # 묶은 한 줄에 답하면 묶은 것 모두에 답하므로 그렇게 적는다
        self.assertEqual([(s["v"], s["name"]) for s in t.row(x["i"], x["s"], True)["scopes"]][0], ("one", "묶은 4건 모두"))
        self.assertNotIn("doc", [s["v"] for s in t.row(x["i"], x["s"], True)["scopes"]])
        self.assertEqual([(s["v"], s["name"]) for s in t.row(x["i"], x["s"])["scopes"]][0], ("one", "이 한 건에만"))
        self.assertEqual(self.ok(t.answer_row(x["i"], x["s"], "ok", "one", True))["n"], 4)
        self.assertEqual(t.table(q, 0)["yet"], 8)
        self.assertEqual(self.ok(t.answer_table(q, "no"))["n"], 8)
        r = t.table(q, 0)
        self.assertEqual((r["hits"], r["yet"]), (12, 0))
        phone = t.table(dict(q, type="mobile"), 0)["rows"][0]
        self.assertEqual(t.row(phone["i"], phone["s"], True)["scopes"][0]["name"], "이 한 건에만")


class UnsayTest(Base):
    """설정 › 답한 기록의 [취소] (D-259): 파일을 다시 읽지 않고 바로 다시 묻고, 되돌릴 수 있다."""

    def test_every_kind_of_answer(self):
        self.w("명단.csv", self.people(6))
        self.w("의심.txt", "문의 abcd12@example.kr\n다른 글\nabc1@example.kr\n")
        t = self.start()
        i, before = self.at("명단.csv"), {f["name"]: look(f) for f in self.sc.files}
        s = next(k for k, x in enumerate(self.f("명단.csv")["findings"]) if x["type_id"] == "email" and x["location"].startswith("3행"))
        for scope, kind, make in (("one", "locations", lambda v: f"{v['sha']}|{v['type_id']}|{v['location']}"), ("col", "file_cols", lambda v: f"{v['sha']}|{v['type_id']}|{v['col']}"),
                                  ("kind", "file_types", lambda v: f"{v['sha']}|{v['type_id']}"), ("every", "values", lambda v: v["hash"])):
            for verdict, k in (("no", kind), ("ok", "ok_" + kind)):
                with self.subTest(scope=scope, verdict=verdict):
                    self.ok(t.answer_row(i, s, verdict, scope))
                    said, (v,) = {f["name"]: look(f) for f in self.sc.files}, A.list_exceptions()[k]
                    self.assertNotEqual(said, before)
                    with mock.patch.object(self.sc, "rescan", side_effect=AssertionError):         # 다시 읽지 않는다
                        self.ok(t.unsay(k, make(v)))
                    self.assertEqual({f["name"]: look(f) for f in self.sc.files}, before)
                    self.assertIn("이미 취소", t.unsay(k, make(v))["error"])
                    self.ok(t.undo())                                                 # 취소한 것도 되돌린다
                    self.assertEqual({f["name"]: look(f) for f in self.sc.files}, said)
                    self.ok(t.undo())
                    self.assertEqual({f["name"]: look(f) for f in self.sc.files}, before)

    def test_file_left_as_it_is(self):
        self.w("명단.csv", self.people())
        t = self.start()
        i, before = self.at("명단.csv"), look(self.f("명단.csv"))
        self.ok(t.finish([i], "keep", "제출 증빙"))
        sha = A.list_exceptions()["files"][0]["sha"]
        with mock.patch.object(self.sc, "rescan", side_effect=AssertionError):
            self.assertEqual(self.ok(t.unsay("files", sha))["n"], 1)
        self.assertEqual((look(self.f("명단.csv")), A.list_exceptions()["files"]), (before, []))
        self.ok(t.undo())
        self.assertEqual((self.f("명단.csv")["status"], len(A.list_exceptions()["files"])), ("excepted", 1))
        self.start()                                                                    # 새 검사: 앞 결과가 없으면 다시 검사해 되살린다
        self.ok(self.t.unsay("files", sha))
        self.assertEqual(look(self.f("명단.csv")), before)

    def test_file_that_is_not_in_the_result(self):
        """지금 결과에 없는 파일의 기록도 취소할 수 있다."""
        p = self.w("명단.csv", self.people())
        t = self.start()
        self.ok(t.finish([self.at("명단.csv")], "keep", "제출 증빙"))
        sha = A.list_exceptions()["files"][0]["sha"]
        os.remove(p)
        self.w("다른.csv", self.people(3))
        self.assertEqual(self.ok(self.start().unsay("files", sha))["n"], 0)
        self.assertEqual(A.list_exceptions()["files"], [])
        self.assertIn("error", self.t.unsay("history", "x"))

    def test_refused_while_running(self):
        self.w("명단.csv", self.people())
        t = self.start()
        with mock.patch.object(T.Tidy, "running", new_callable=mock.PropertyMock, return_value=True, create=True):
            self.assertIn("error", t.unsay("values", "x"))


class ApiTest(Base):
    """화면이 부르는 창구(app.Api)와 이어지는 곳: 이름으로 부르기, 보관, 창 닫을 때 알림, 겹치지 않게 막기."""

    def setUp(self):
        super().setUp()
        import app
        self.w("명단.csv", "성명,연락처\n박서연,010-2345-6789\n최지훈,010-4567-8901\n")
        self.w("메일.txt", "문의는 abcd12@example.kr 로 보내 주세요.\n")
        self.api = app.Api("browser")
        self.addCleanup(self.api._shutdown)
        self.scan()

    def scan(self, **opts):
        self.assertEqual(self.api.start_scan([self.dir], dict(ST.load(), workers=1, **opts)), {"ok": True})
        self.api._scanner.wait()
        self.api._flush_save()

    def index(self, name):
        return next(r["i"] for r in self.api.tidy("files")["rows"] if r["name"] == name)

    def test_call_by_name(self):
        for bad in ("_run", "reset", "sc", "changed", "__class__", None, 3):
            self.assertIn("error", self.api.tidy(bad))
        self.assertEqual(self.api.tidy("counts")["todo"], 2)
        for call in (("file", 99), ("answer_file", 0, None, "ok"), ("answer_row", 0, 999, "ok", "one"), ("row", "x", 0)):      # 목록이 바뀐 뒤의 요청
            r = self.api.tidy(*call)
            self.assertTrue(r.get("gone"), (call, r))

    def test_plan_is_saved_and_told_when_closing(self):
        import app
        self.assertEqual(self.api.close_warning(), "")
        self.assertEqual(self.api.last_result_info()["left"], {"todo": 2, "unread": 0, "planned": 0})
        self.api.tidy("decide", [self.index("명단.csv")], "del")
        self.assertIn("실행하지 않은 파일이 1개", self.api.close_warning())
        self.assertIn("이어서 할 수 있습니다", self.api.close_warning())
        self.api._flush_save()
        again = app.Api("browser")                                           # 껐다 켬
        self.assertEqual(again.last_result_info()["left"], {"todo": 2, "unread": 0, "planned": 1})
        self.assertTrue(again.open_last_result()["ok"])
        self.assertEqual(again.tidy("counts")["del"], 1)
        ST.save(dict(ST.load(), keep_last_result=False))
        self.assertIn("닫으면 정한 것이 사라집니다", again.close_warning())

    def test_nothing_starts_while_running_the_plan(self):
        i = self.index("명단.csv")
        self.assertTrue(self.api.mark_finding(i, 0, "location").get("ok"))
        self.api.tidy("decide", [i], "del")
        was = A.load(), self.api._scanner.files[i]
        # 예전 화면이 쓰던 답하기 함수도 — 실행 중 답을 적으면 지우는 중인 파일을 다시 검사해 끝낸 기록을 덮어썼다 (D-264)
        for how, value in ((mock.patch.object(type(self.api._tidy), "running", True), None), (mock.patch.object(self.api, "_acting", True), None)):
            with how:
                for r in (self.api.start_scan([self.dir]), self.api.resume_last(), self.api.open_last_result(), self.api.mark_finding(i, 1, "location"), self.api.confirm_finding(i, 1, "value"),
                          self.api.review_mark(i, [1], "no"), self.api.review_done(), self.api.undo_review()):
                    self.assertIn("조치가 끝난 뒤", r["error"])
        self.assertEqual((A.load(), self.api._scanner.files[i]), was)
        gate, on = threading.Event(), threading.Event()
        real = A.wipe_file

        def slow(path, **k):
            on.set()
            gate.wait(10)
            return real(path, **k)
        with mock.patch.object(A, "wipe_file", slow):
            info = self.api.tidy("run_info")
            self.assertTrue(self.api.tidy("run_start", info["sig"], True, True, "", "")["ok"])
            self.assertTrue(on.wait(10))
            self.assertIn("1개 중 0개 끝남", self.api.close_warning())
            self.assertIn("error", self.api.act_files([0], "wipe"))
            gate.set()
            self.api._tidy.job["thread"].join(10)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "명단.csv")))
        self.assertEqual(self.api.close_warning(), "")

    def test_resume_keeps_the_plan(self):
        """이어서 검사하면 정해 둔 것이 남고, 새로 검사하면 처음부터다."""
        self.api.tidy("decide", [self.index("명단.csv")], "lock")
        self.api._flush_save()
        self.assertTrue(self.api.resume_last()["ok"])
        self.api._scanner.wait()
        self.assertEqual(self.api.tidy("counts")["lock"], 1)
        self.scan()
        self.assertEqual(self.api.tidy("counts")["lock"], 0)

    def test_plan_made_during_a_scan_is_saved(self):
        """검사하는 동안 끝난 파일에 정한 것도 자동 보관에 들어간다."""
        self.api.AUTOSAVE_EVERY = .2
        for i in range(3):
            self.w(f"느린/{i}.txt", f"성명: 박서연, 연락처 010-2345-67{i}9\n")
        gate = threading.Event()
        real, sc = SC.scan_file, self.api._scanner

        def slow(path, *a, **k):
            if path.endswith("2.txt"):
                gate.wait(20)
            return real(path, *a, **k)
        with mock.patch.object(SC, "scan_file", slow):
            self.assertEqual(self.api.start_scan([self.dir], dict(ST.load(), workers=1, reuse_unchanged=False)), {"ok": True})
            end = time.time() + 15
            while len(sc.files) < 4 and time.time() < end:
                time.sleep(.02)
            time.sleep(1.5)                                                  # 파일이 끝난 것은 이미 보관함
            self.assertTrue(self.api.tidy("decide", [self.index("명단.csv")], "del")["ok"])
            while (self.api.last_result_info().get("left") or {}).get("planned") != 1 and time.time() < end:
                time.sleep(.1)
            self.assertEqual(self.api.last_result_info()["left"]["planned"], 1)
            gate.set()
            sc.wait()
        self.assertEqual(self.api.tidy("counts")["del"], 1)

    def test_known_places(self):
        import app
        os.makedirs(os.path.join(self.dir, "Desktop"))
        with mock.patch.dict(os.environ, {"HOME": self.dir, "USERPROFILE": self.dir}), mock.patch.object(app, "_win_known_folder", lambda g: "", create=True):
            self.assertEqual([p["name"] for p in self.api.known_places()], ["바탕 화면"])


class BatchTest(Base):
    def test_together_saves_once(self):
        """파일이 많아도 답 기록은 한 번만 저장하고, 그 사이 다른 스레드의 답은 잃지 않는다."""
        for n in range(6):
            self.w(f"{n}.txt", f"문의 abcd{n}2@example.kr\n")
        t = self.start()
        with mock.patch.object(ST, "write_private", side_effect=ST.write_private) as save:
            self.ok(t.answer_table({"type": "email"}, "no"))
        self.assertEqual(sum(1 for c in save.call_args_list if c.args[0].endswith("actions.json")), 1)
        self.assertEqual(len(A.exceptions_for_scan()["locations"]), 6)
        done = []

        def other():
            A.mark_value("ab" * 20, "name", "김*나")
            done.append(1)
        th = T.threading.Thread(target=other)
        with A.together():
            before = A.snapshot()
            A.mark_value("cd" * 20, "name", "박*연")
            th.start()
            th.join(.1)
            self.assertEqual(done, [])
            self.assertEqual(list(A.changes(before)), ["values"])
        th.join(10)
        self.assertEqual(set(A.exceptions_for_scan()["values"]), {"ab" * 20, "cd" * 20})


if __name__ == "__main__":
    unittest.main()
