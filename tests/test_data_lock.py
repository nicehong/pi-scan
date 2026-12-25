"""데이터 폴더의 비밀키와 지난 결과를 Windows 계정으로 잠그기, 완전 삭제한 파일의 답 기록 지우기 (D-240), 답 기록 지키기 (D-250).
Windows 가 아니면 '잠근 계정에서만 열리는' 흉내로, Windows 에서는 진짜 기능(DPAPI)으로 돈다. 값은 모두 합성."""
from __future__ import annotations

import contextlib
import glob
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app  # noqa: E402
import test_actions  # noqa: E402
from pii import actions as A  # noqa: E402
from pii import session_store, winlock  # noqa: E402
from pii.settings import data_dir  # noqa: E402

TXT = "성명,휴대전화\n박서연,010-2345-6789\n한도윤,010-4567-8901\n"


class Account:
    """Windows 계정 잠금 흉내: 잠근 계정(user)으로만 열린다. works=False 면 이 실행에서는 쓸 수 없음."""
    def __init__(self):
        self.user, self.works = "계정1", True

    def _mix(self, data):
        pad = hashlib.sha512(self.user.encode()).digest() * (len(data) // 64 + 1)
        return (int.from_bytes(data, "big") ^ int.from_bytes(pad[:len(data)], "big")).to_bytes(len(data), "big")

    def protect(self, data):
        if not self.works:
            raise OSError("쓸 수 없음")
        return hashlib.sha256(self.user.encode() + data).digest() + self._mix(data)

    def unprotect(self, blob):
        data = self._mix(blob[32:])
        if not self.works or hashlib.sha256(self.user.encode() + data).digest() != blob[:32]:
            raise winlock.CannotUnlock(13, "열 수 없음")
        return data

    @contextlib.contextmanager
    def on(self):
        with mock.patch.object(winlock, "protect", self.protect), mock.patch.object(winlock, "unprotect", self.unprotect), \
                mock.patch.object(winlock, "available", lambda: self.works), \
                mock.patch.object(winlock, "off_for_now", lambda: not self.works, create=True):
            yield self


def read(p):
    with open(p, "rb") as fh:
        return fh.read()


class Base(unittest.TestCase):
    _w, _scan = test_actions.ActionsTest._w, test_actions.ActionsTest._scan
    fake = os.name != "nt"

    def setUp(self):
        test_actions.ActionsTest.setUp(self)
        A._spare_key.cache_clear()
        self.pc = Account()
        if self.fake:
            cm = self.pc.on()
            cm.__enter__()
            self.addCleanup(cm.__exit__, None, None, None)
        self.key, self.plain = (os.path.join(data_dir(), n) for n in ("account.key", "local.key"))

    def tearDown(self):
        test_actions.ActionsTest.tearDown(self)

    def _done(self, name="a.csv", text=TXT):
        """검사하고 결과를 보관한다."""
        self._w(name, text)
        files = self._scan()
        self.api._persist()
        self.api._flush_save()
        return files


class LockTest(Base):
    def test_new_key_is_locked(self):
        k = A.local_key()
        self.assertEqual((len(k), A.local_key()), (32, k))
        raw = read(self.key)
        self.assertTrue(raw.startswith(A.KEY_HEAD))
        self.assertNotIn(k, raw)
        self.assertNotIn(k.hex().encode(), raw)
        self.assertEqual(os.listdir(data_dir()), ["account.key"])

    def _plain(self, k=bytes(range(32))):
        os.makedirs(data_dir(), exist_ok=True)
        with open(self.plain, "wb") as fh:
            fh.write(k)
        return k

    def test_old_plain_key_keeps_working_and_is_locked(self):
        """0.5.49까지 그대로 적어 둔 비밀키: 같은 키를 이어 쓰고(답 기록이 그대로 맞음), 예전 파일은 덮어써 지운다."""
        k = self._plain()
        before = open(self.plain, "rb") if os.name != "nt" else None      # Windows 는 열어 둔 파일을 지울 수 없음
        self.assertEqual(A.local_key(), k)
        self.assertTrue(read(self.key).startswith(A.KEY_HEAD))
        self.assertEqual(A.local_key(), k)
        self.assertEqual(os.listdir(data_dir()), ["account.key"])
        if before:
            self.assertNotEqual(before.read(32), k)                       # 이름만 지운 것이 아니라 내용도 덮어씀
            before.close()

    def test_plain_key_left_beside_locked_one(self):
        """예전 파일을 지우기 전에 꺼졌거나, 예전 판을 다시 써서 local.key 가 새로 생긴 경우: 잠근 키를 쓰고 그 파일은 지운다."""
        k = A.local_key()
        for left in (k, bytes(32), b"short"):
            self._plain(left)
            self.assertEqual(A.local_key(), k)
            self.assertEqual(os.listdir(data_dir()), ["account.key"])

    def test_conversion_at_the_same_time_gives_one_key(self):
        """예전 판에서 바꾼 뒤 화면과 예약 검사가 함께 켜져도 비밀키는 하나이고 예전 키 그대로다."""
        import threading
        for turn in range(20):
            k = self._plain(os.urandom(32))
            got, gate = [], threading.Barrier(6)
            ts = [threading.Thread(target=lambda: (gate.wait(), got.append(A.local_key()))) for _ in range(6)]
            [x.start() for x in ts], [x.join(20) for x in ts]
            self.assertEqual((set(got), len(got)), ({k}, 6))
            self.assertEqual(A.local_key(), k)
            os.remove(self.key)

    def test_half_written_or_damaged_key(self):
        k = A.local_key()
        raw = read(self.key)
        with open(self.key, "wb") as fh:                                   # 쓰다가 꺼짐 → 기다렸다가 새로 만듦
            fh.write(raw[:len(raw) // 2])
        with mock.patch.object(A.time, "sleep"):
            new = A.local_key()
        self.assertEqual((len(new), A.local_key()), (32, new))
        self.assertNotEqual(new, k)
        with open(self.key, "wb") as fh:                                   # 다른 내용으로 바뀜 → 이름을 바꿔 두고 새로 만듦
            fh.write(bytes(200))
        self.assertNotIn(A.local_key(), (k, new, b""))
        self.assertEqual(len(glob.glob(self.key + ".*.lost")), 1)

    def test_last_result_is_locked(self):
        self._done()
        raw = read(session_store.path())
        self.assertTrue(raw.startswith(winlock.HEAD))
        with self.assertRaises(OSError):
            gzip.open(session_store.path()).read()
        with session_store.open_read() as fh:
            self.assertIn("a.csv", fh.read())
        self.assertTrue(session_store.info()["exists"])
        self.assertEqual(session_store.header()["files_total"], 1)
        self.assertEqual(len(session_store.load(compact=True)["files"]), 1)
        self.assertTrue(app.Api("browser").open_last_result().get("ok"))

    def test_many_blocks(self):
        """여러 토막으로 나뉘는 큰 결과도 그대로 돌아오고, 잘리거나 깨지면 읽지 않는다."""
        files = [{"path": f"/x/{hashlib.sha256(str(i).encode()).hexdigest()}.txt", "status": "clean", "findings": []} for i in range(5000)]
        with mock.patch.object(winlock, "BLOCK", 50_000):
            self.assertTrue(session_store.save({"state": "done", "targets": ["/x"], "options": {}, "files": files}))
        self.assertEqual([f["path"] for f in session_store.load()["files"]], [f["path"] for f in files])
        raw = read(session_store.path())
        for bad in (raw[:len(raw) // 2], raw[:-3], raw[:len(raw) // 2] + bytes([raw[len(raw) // 2] ^ 1]) + raw[len(raw) // 2 + 1:]):
            with open(session_store.path(), "wb") as fh:
                fh.write(bad)
            self.assertIsNone(session_store.load())

    def test_old_plain_result_is_read_then_locked(self):
        self._done()
        with session_store.open_read() as fh:
            text = fh.read()
        with gzip.open(session_store.path(), "wt", encoding="utf-8") as fh:
            fh.write(text)
        self.assertTrue(session_store.info()["exists"])                    # 예전 판이 둔 것도 읽음
        self.api._lock_old_data()
        self.assertTrue(read(session_store.path()).startswith(winlock.HEAD))
        self.assertEqual(glob.glob(data_dir() + "/*.tmp"), [])
        with session_store.open_read() as fh:
            self.assertEqual(fh.read(), text)
        self.assertFalse(session_store.lock_old())                         # 두 번 하지 않음

    def test_two_programs_saving_at_once(self):
        """두 개를 함께 켜서 같은 때에 보관해도 임시 파일이 섞이지 않는다 (D-250)."""
        def snap(n):
            return {"state": "done", "targets": ["/x"], "options": {}, "files": [{"path": f"/x/{i}.txt", "status": "clean", "findings": []} for i in range(n)]}
        real = session_store._swap

        def other_first(tmp, dst):
            with mock.patch.object(session_store, "_swap", real), mock.patch.object(session_store.os, "getpid", lambda: 1):
                self.assertTrue(session_store.save(snap(5)))
            real(tmp, dst)
        with mock.patch.object(session_store, "_swap", other_first):
            self.assertTrue(session_store.save(snap(3)))
        self.assertEqual(len(session_store.load()["files"]), 3)
        self.assertEqual(os.listdir(data_dir()), [session_store.NAME])

    def test_leftover_temp_files_are_removed(self):
        """쓰다 꺼져 남은 임시 파일은 켤 때 지운다. 방금 만든 것은 다른 쪽이 쓰는 중일 수 있어 둔다."""
        self._done()
        old, new = (os.path.join(data_dir(), n) for n in ("last_result.json.gz.tmp", "actions.json.77.tmp"))
        for p in (old, new):
            open(p, "wb").close()
        os.utime(old, (1, 1))
        self.api._lock_old_data()
        self.assertEqual((os.path.exists(old), os.path.exists(new), session_store.info()["exists"]), (False, True, True))

    @unittest.skipUnless(os.name == "nt", "Windows 전용")
    def test_real_windows_lock(self):
        self.assertTrue(winlock.available())
        blob = winlock.protect(b"abc")
        self.assertNotIn(b"abc", blob)
        self.assertEqual(winlock.unprotect(blob), b"abc")
        with self.assertRaises(winlock.CannotUnlock):
            winlock.unprotect(blob[:-4] + bytes(4))


class OtherAccountTest(Base):
    fake = True                          # 계정을 바꿔 보아야 하므로 Windows 에서도 흉내를 씀

    def _answers(self):
        """'항상 제외' 하나와 '어디서나 맞음' 하나를 적는다."""
        fi = self._done()["a.csv"]["index"]
        for how, value in ((self.api.mark_finding, "6789"), (self.api.confirm_finding, "8901")):
            fs = self.api._scanner.files[fi]["findings"]
            how(fi, next(i for i, x in enumerate(fs) if x["masked"].endswith(value)), "value")
        self.api._flush_save()
        d = A.load()
        self.assertEqual((len(d["values"]), len(d["ok_values"])), (1, 1))

    def test_copied_folder(self):
        """데이터 폴더를 다른 PC·계정으로 옮기면: 열리지 않음 → 새 비밀키, 예전 것은 지우지 않고 이름만 바꿈, 알려 줌."""
        self._answers()
        k, old = A.local_key(), read(self.key)
        self.pc.user = "다른 계정"
        info = app.Api("browser").init()["last_result"]
        self.assertEqual((info["exists"], info["locked"], info["lost_rules"]), (False, True, 2))
        self.assertIsNone(session_store.load())
        self.assertIsNone(session_store.header())
        new = A.local_key()
        self.assertNotEqual(new, k)
        self.assertEqual(A.local_key(), new)
        lost = glob.glob(self.key + ".*.lost")
        self.assertEqual([read(p) for p in lost], [old])
        ex = A.exceptions_for_scan()
        self.assertEqual((ex["values"], ex["ok_values"]), ({}, {}))        # 맞춰 볼 수 없는 지문은 검사에 넘기지 않음
        self.assertTrue(all(x["dead"] for k in ("values", "ok_values") for x in self.api.list_exceptions()[k]))
        self._done()                                                       # 다시 검사하면 새로 보관하고 알림도 없어짐
        self.assertTrue(self.api.last_result_info()["exists"])
        self.assertEqual(A.lost_rules(), 2)

    @unittest.skipIf(os.name == "nt", "Windows 가 아닌 곳에서만")
    def test_windows_folder_opened_on_another_system(self):
        """Windows 에서 쓰던 데이터 폴더를 Windows 가 아닌 곳으로 옮기면 다시 열릴 일이 없으므로, 다른 계정에서처럼 새로 시작한다."""
        self._answers()
        self.pc.works = False
        with mock.patch.object(winlock, "off_for_now", lambda: False, create=True):
            self.assertEqual({k: self.api.last_result_info()[k] for k in ("locked", "no_lock", "lost_rules")}, {"locked": True, "no_lock": False, "lost_rules": 2})
            fi = self._done()["a.csv"]["index"]
            self.assertTrue(self.api.last_result_info()["exists"])
            self.assertTrue(self.api.mark_finding(fi, 1, "value").get("ok"))
            self.assertEqual(self._scan()["a.csv"]["fp_count"], 1)

    def test_run_without_account_lock_leaves_files_alone(self):
        """암호 없이 도는 예약 작업처럼 이번 실행에서만 잠금을 쓸 수 없으면 파일과 답 기록을 건드리지 않는다."""
        self._answers()
        k, old, d = A.local_key(), read(self.key), A.load()
        self.pc.works = False
        spare = A.local_key()
        self.assertNotEqual(spare, k)
        self.assertEqual(A.local_key(), spare)                             # 한 실행 안에서는 같은 키
        self.assertEqual((read(self.key), A.load(), os.path.exists(self.plain)), (old, d, False))
        self.pc.works = True
        self.assertEqual(A.local_key(), k)

    def test_file_answers_after_moving(self):
        """파일로 정한 답도 비밀키를 거친 지문으로 찾으므로, 다른 계정에서는 '적용 안 됨'으로 보이고 다시 정할 수 있다 (D-250)."""
        idx = self._done()["a.csv"]["index"]
        self.api.act_files([idx], "keep", "근거")
        self.assertEqual(self._scan()["a.csv"]["status"], "excepted")
        self.pc.user = "다른 계정"
        self.assertEqual(self._scan()["a.csv"]["status"], "detected")
        self.assertEqual(([x.get("dead") for x in self.api.list_exceptions()["files"]], A.lost_rules()), ([True], 1))
        self.api.act_files([idx], "keep", "다시 정함")
        self.assertEqual(self._scan()["a.csv"]["status"], "excepted")
        dead, new = self.api.list_exceptions()["files"]
        self.assertEqual((dead["reason"], dead["dead"], new["reason"], "dead" in new), ("근거", True, "다시 정함", False))
        self.api.remove_exception("files", dead["sha"])
        self.assertEqual((A.lost_rules(), self._scan()["a.csv"]["status"]), (0, "excepted"))

    def test_run_without_account_lock_keeps_last_result_and_answers(self):
        """이번 실행에서만 잠금을 쓸 수 없으면: 잠가 둔 지난 결과를 덮어쓰지 않고, 다음부터 맞지 않을 답은 적지 않고 알린다 (D-250)."""
        self._answers()
        old, d = read(session_store.path()), A.load()
        self.pc.works = False
        self.api = app.Api("browser")
        info = self.api.init()["last_result"]
        self.assertEqual((info["exists"], info["locked"], info["no_lock"], info["lost_rules"]), (False, True, True, 0))
        fi = self._done()["a.csv"]["index"]
        self.assertEqual(read(session_store.path()), old)
        for scope in ("value", "location", "file_value", "file_type", "file_col"):
            for how in (self.api.mark_finding, self.api.confirm_finding):
                self.assertIn("답을 적을 수 없습니다", how(fi, 0, scope).get("error", ""), scope)
        self.assertIn("답을 적을 수 없습니다", self.api.act_files([fi], "keep")["results"][0]["error"])
        self.assertEqual({k: A.load()[k] for k in A._RULE_KINDS}, {k: d[k] for k in A._RULE_KINDS})
        self.pc.works = True                                               # 다음 보통 실행: 답도 지난 결과도 그대로
        self.api = app.Api("browser")
        info = self.api.init()["last_result"]
        self.assertEqual((info["exists"], A.lost_rules()), (True, 0))
        f = self._scan()["a.csv"]
        self.assertEqual((f["fp_count"], f["ok_count"]), (1, 1))

    def test_pc_where_lock_never_works(self):
        """계정 잠금을 쓸 수 없는 곳: 예전처럼 그대로 저장하고, 화면에 잠그지 못했다고 알릴 수 있게 한다."""
        self.pc.works = False
        self._done()
        k = A.local_key()
        self.assertEqual((read(self.plain), os.path.exists(self.key)), (k, False))
        self.assertEqual(read(session_store.path())[:2], b"\x1f\x8b")
        self.assertTrue(session_store.info()["exists"])
        self.assertFalse(self.api.init()["data_locked"])


class ForgetWipedTest(Base):
    """완전 삭제한 파일의 가린 값·위치는 답 기록과 조치 이력에 남기지 않는다."""
    def _answers(self, *names):
        for n in names:
            self._w(n, TXT)
        files = self._scan()
        for n in names:
            fi = files[n]["index"]
            i = next(i for i, x in enumerate(self.api._scanner.files[fi]["findings"]) if x["type_id"] == "mobile")
            self.api.mark_finding(fi, i, "location", "대표번호")
            self.api.confirm_finding(fi, i + 1, "value")
        self.masked = self.api._scanner.files[files[names[0]]["index"]]["findings"][0]["masked"]
        return {n: files[n]["index"] for n in names}

    def _text(self):
        return json.dumps(A.load(), ensure_ascii=False)

    def test_wiped_file_leaves_no_masked_value(self):
        idx = self._answers("a.csv", "b.csv")
        self._w("b.csv", TXT + "최지훈,010-6789-0123\n")                 # b 는 내용이 다른 파일 (크기도 다름)
        self._scan()
        self.assertTrue(self.api._undo)
        d = A.load()
        self.assertEqual(len(d["locations"]), 1)                           # 내용이 같던 두 파일의 기록은 하나 (크기 + SHA-256)
        r = self.api.act_files([idx["a.csv"]], "wipe")
        self.assertTrue(r["results"][0]["ok"])
        d = A.load()
        self.assertEqual(d["locations"], [])
        a = os.path.join(self.tmp, "a.csv")
        about = [h for h in d["history"] if h["path"] == a]
        self.assertEqual({h["action"] for h in about}, {"fp_location", "ok_value", "wipe"})     # 언제 무엇을 했는지는 남음
        for h in about:
            self.assertNotIn("***", h["detail"])
            self.assertNotIn("행", h["detail"].replace(A.WIPED_NOTE, ""))
        self.assertTrue(any("***" in h["detail"] for h in d["history"] if h["path"] != a))        # 지우지 않은 파일의 이력은 그대로
        self.assertEqual([x["first_path"] == a for x in d["ok_values"]], [False] * len(d["ok_values"]))
        self.assertTrue(d["ok_values"])                                    # '어디서나 맞음'은 값에 대한 규칙이라 둠
        self.assertFalse(any(u["path"] == a for u in self.api._undo))      # 되돌리기로 되살아나지 않음
        self.api._flush_save()
        with session_store.open_read() as fh:                              # 지난 결과에도 그 파일의 가린 값은 없음
            row = next(json.loads(x) for x in fh if '"a.csv"' in x)
        self.assertEqual((row["status"], row["findings"]), ("removed", []))

    def test_every_kind_of_file_answer_is_forgotten(self):
        """파일·위치·항목·열 단위의 맞음과 오탐 모두. 크기만 같고 내용이 다른 파일이 남아 있어도 지운다."""
        self._w("b.csv", TXT.replace("박서연", "최지훈"))
        a = self._w("a.csv", TXT)
        files = self._scan()
        size, sha = os.path.getsize(a), A.file_sha256(a)
        self.assertEqual(size, files["b.csv"]["size"])
        d = A.load()
        for k in A._FILE_RULES:
            d[k] = [{"size": size, "sha": sha, "path": "/다른 곳/사본.csv", "masked": "박*연"}, {"size": 7, "sha": "x", "path": a, "masked": "한*윤"},
                    {"size": size, "sha": "0" * 64, "path": "/다른 곳/c.csv", "masked": "이*수"}]      # 같은 내용 · 고치기 전 내용 · 관계없는 파일
        A.save(d)
        with mock.patch.object(A, "SAME_SIZE_READ", 10):                   # 비교할 양이 한도를 넘으면 같다고 보고 둔다
            A.forget_wiped([a], A.file_marks([a]), [(files["b.csv"]["path"], size)])
        self.assertEqual({tuple(x["masked"] for x in A.load()[k]) for k in A._FILE_RULES}, {("박*연", "이*수")})
        self.assertTrue(self.api.act_files([files["a.csv"]["index"]], "wipe")["results"][0]["ok"])
        self.assertEqual({tuple(x["masked"] for x in A.load()[k]) for k in A._FILE_RULES}, {("이*수",)})
        self.assertEqual(len(A._FILE_RULES), 8)

    def test_same_content_elsewhere_keeps_answers(self):
        idx = self._answers("a.csv", "b.csv")
        self.api.act_files([idx["a.csv"]], "wipe")
        self.assertEqual(len(A.load()["locations"]), 1)                    # b.csv 가 같은 내용 — 답이 없어지면 다시 물어야 함
        files = self._scan()
        self.assertEqual(files["b.csv"]["fp_count"], 1)
        self.api.act_files([files["b.csv"]["index"]], "wipe")
        self.assertEqual(A.load()["locations"], [])

    def _elsewhere(self, *names):
        """이번 결과에 없는 다른 폴더에 같은 내용의 파일을 만들고 거기서 답한다."""
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, True)
        here, self.tmp = self.tmp, other
        self._answers(*names)
        self.tmp = here
        return [os.path.join(other, n) for n in names]

    def test_original_outside_the_result_keeps_answers(self):
        """사본만 든 폴더를 검사해 사본을 지워도, 다른 폴더의 원본에 한 답은 남는다 (D-250). 원본까지 지우면 그때 지운다."""
        orig, = self._elsewhere("원본.csv")
        x = self._done("사본.csv")["사본.csv"]
        self.assertEqual(x["fp_count"], 1)
        self.assertTrue(self.api.act_files([x["index"]], "wipe")["results"][0]["ok"])
        d = A.load()
        self.assertEqual([x["path"] for x in d["locations"]], [orig])
        self.assertTrue(any("***" in h["detail"] for h in d["history"] if h["path"] == orig))
        self.assertTrue(self.api._undo)
        m = A.file_marks([orig])
        os.remove(orig)
        A.forget_wiped([orig], m)
        self.assertEqual(A.load()["locations"], [])
        self.assertFalse(any("***" in h["detail"] for h in A.load()["history"]))

    def test_rule_moves_to_the_remaining_file(self):
        """답은 지운 사본에 적혔고 원본은 이력에만 있어도 남긴다. 기록의 경로는 남은 원본으로 바꾼다."""
        copy = self._answers("사본.csv")["사본.csv"]
        orig = os.path.join(self.appdata, "원본.csv")
        shutil.copyfile(os.path.join(self.tmp, "사본.csv"), orig)
        A.confirm_file(orig)
        A.remove_exception("ok_files", A.file_print(orig))
        self.api.act_files([copy], "wipe")
        self.assertEqual([x["path"] for x in A.load()["locations"]], [orig])

    def test_place_that_cannot_be_asked_keeps_answers(self):
        """빼 둔 이동식 디스크와 연결하지 않은 네트워크 위치는 남아 있다고 본다 — 확인하느라 기다리지도 않는다."""
        for name, fake in (("디스크를 뺌", mock.patch.object(A.os.path, "splitdrive", lambda p: ("/없는 드라이브", p))),
                           ("네트워크", mock.patch.object(A, "is_network_path", lambda p: "원본" in p))):
            with self.subTest(name):
                orig, = self._elsewhere("원본.csv")
                x = self._done("사본.csv")["사본.csv"]
                os.remove(orig)
                m = A.file_marks([x["path"]])
                with fake:
                    self.assertEqual(A.forget_wiped([x["path"]], m), set())
                self.assertEqual([x["path"] for x in A.load()["locations"]], [orig])
                self.assertEqual(A.forget_wiped([x["path"]], m), set(m.values()))        # 확인할 수 있고 실제로 없으면 지움
                self.assertEqual(A.load()["locations"], [])

    def test_history_by_another_path_of_the_same_file(self):
        """연결한 드라이브와 서버 경로처럼 같은 파일을 다르게 적은 이력의 가린 값도 지운다 (D-250). 예전 판이 지문 없이 적은 이력도."""
        for old in (False, True):
            with self.subTest(old=old):
                self._answers("a.csv")
                d, p = A.load(), os.path.join(self.tmp, ".", "a.csv")
                self.assertTrue(any("***" in h["detail"] for h in d["history"]))
                if old:
                    for h in d["history"]:
                        h.pop("sha", None)
                    A.save(d)
                m = A.file_marks([p])
                os.remove(p)
                A.forget_wiped([p], m)
                d = A.load()
                self.assertEqual(d["locations"], [])
                self.assertFalse([h for h in d["history"] if h["action"] == "fp_location" and "***" in h["detail"]])
                A.save(A._empty())

    def test_other_actions_keep_answers(self):
        """되살릴 수 있거나 내용이 남는 조치에서는 답을 지우지 않는다: 휴지통, 암호 보관, 다른 파일과 내용을 함께 쓰는 이름."""
        for how in ("recycle", "encrypt", "link"):
            with self.subTest(how):
                idx = self._answers("a.csv")
                out = os.path.join(self.tmp, "남은 이름")
                if how == "link":
                    os.link(os.path.join(self.tmp, "a.csv"), out)
                r = self.api.encrypt_files([idx["a.csv"]], "Secret#2026") if how == "encrypt" else \
                    self.api.act_files([idx["a.csv"]], "wipe" if how == "link" else how)
                self.assertTrue(r["results"][0]["ok"], r)
                self.assertEqual(len(A.load()["locations"]), 1)
                A.save(A._empty())
                shutil.rmtree(self.tmp)
                os.makedirs(self.tmp)

    def test_failed_wipe_keeps_answers(self):
        idx = self._answers("a.csv")
        with mock.patch.object(A, "overwrite_passes", side_effect=OSError(5, "읽기·쓰기 오류")):
            r = self.api.act_files([idx["a.csv"]], "wipe")
        self.assertFalse(r["results"][0]["ok"])
        self.assertEqual(len(A.load()["locations"]), 1)

    def test_files_without_answers_are_not_read(self):
        self._answers("a.csv")
        big = self._w("b.csv", TXT * 3)
        with mock.patch.object(A, "_rule_sha", side_effect=AssertionError("읽지 않아야 함")):
            self.assertEqual(A.file_marks([big, os.path.join(self.tmp, "없음.csv")]), {})


class RecordTest(Base):
    """답 기록 파일 지키기 (D-250)."""
    def _some(self):
        fi = self._done()["a.csv"]["index"]
        self.api.mark_finding(fi, 1, "location")
        self.api.confirm_finding(fi, 3, "value")
        return fi

    @contextlib.contextmanager
    def _blocked(self, times=10 ** 9):
        """다른 프로그램이 답 기록 파일을 잡고 있어 읽을 수 없음."""
        real, left = open, [times]

        def deny(path, mode="r", *a, **k):
            if path == A._path() and "r" in mode and left[0] > 0:
                left[0] -= 1
                raise PermissionError(13, "Permission denied")
            return real(path, mode, *a, **k)
        with mock.patch("builtins.open", deny), mock.patch("time.sleep") as sleep:
            yield sleep

    def test_file_prints_need_the_key(self):
        """내용의 SHA-256 을 그대로 적으면 한두 건만 든 파일은 가린 자리를 하나씩 맞춰 볼 수 있다 — 비밀키를 거친 지문만 적는다."""
        p = self._w("a.csv", TXT)
        fi = self._scan()["a.csv"]["index"]
        for scope in ("location", "file_value", "file_type", "file_col"):
            for how in (self.api.mark_finding, self.api.confirm_finding):
                self.assertTrue(how(fi, 1, scope).get("ok"), scope)
        self.api.confirm_finding(fi, 1, "file")
        self.api.undo_review()
        self.api.act_files([fi], "keep")
        raw = read(A._path()).decode()
        self.assertNotIn(A.file_sha256(p), raw)
        self.assertNotRegex(raw, "[0-9a-f]{64}")
        self.assertEqual({x["sha"] for x in A._of_file(A.load())}, {A.file_print(p)})

    def test_old_records_are_changed_without_reading_files(self):
        """예전 판이 적은 파일 지문은 켤 때 그 자리에서 바꾼다. 답은 그대로 적용되고, 이제 없는 파일의 기록도 바뀐다."""
        p = self._w("a.csv", TXT)
        size, sha, gone = os.path.getsize(p), A.file_sha256(p), hashlib.sha256(b"x").hexdigest()
        d = A._empty()
        d["files"] = [{"sha": s, "size": n, "path": q, "status": "keep", "reason": "근거", "at": "", "user": ""}
                      for s, n, q in ((sha, size, p), (gone, 1, p + ".없음"))]
        A.save(d)
        with mock.patch.object(A, "file_sha256", side_effect=AssertionError("읽지 않아야 함")):
            self.api._lock_old_data()
        raw = read(A._path()).decode()
        self.assertFalse(sha in raw or gone in raw)
        f = self._scan()["a.csv"]
        self.assertEqual(f["status"], "excepted")
        self.api.act_files([f["index"]], "unexcept")
        self.assertEqual([x["path"] for x in A.load()["files"]], [p + ".없음"])
        self.assertEqual(self.api._scanner.files[0]["status"], "detected")

    def test_record_held_for_a_moment(self):
        fi = self._some()
        d = A.load()
        with self._blocked(3):
            self.assertTrue(self.api.mark_finding(fi, 0, "location").get("ok"))
        self.assertEqual((len(A.load()["locations"]), A.load()["ok_values"]), (2, d["ok_values"]))

    def test_unreadable_record_is_not_replaced_by_an_empty_one(self):
        """답 기록을 끝내 읽을 수 없으면 새 답을 적지 않고 알린다. 파일 삭제는 되고, 전에 적은 답은 모두 남는다."""
        fi, p = self._some(), self._w("b.csv", TXT * 2)
        fi, b = (self._scan()[n]["index"] for n in ("a.csv", "b.csv"))
        old = read(A._path())
        with self._blocked() as sleep:
            self.assertIn("읽을 수 없습니다", self.api.mark_finding(fi, 0, "location")["error"])
            waited = sleep.call_count
            self.assertIn("읽을 수 없습니다", self.api.list_exceptions()["error"])
            self.assertIn("읽을 수 없습니다", self.api.remove_exception("files", "x")["error"])
            self.assertIn("읽을 수 없습니다", self.api.act_files([fi], "keep")["results"][0]["error"])
            self.assertTrue(self.api.act_files([b], "wipe")["results"][0]["ok"])
            self.assertEqual((waited, sleep.call_count), (7, 7))           # 같은 파일을 되풀이해 기다리지 않음
        self.assertFalse(os.path.exists(p))
        self.assertEqual(read(A._path()), old)
        self.assertTrue(self.api.mark_finding(fi, 0, "location").get("ok"))
        self.assertEqual(len(A.load()["locations"]), 2)

    def test_record_that_cannot_be_written(self):
        """지운 뒤 이력을 적지 못해도 '지우지 못함'이라고 알리지 않는다."""
        idx = self._done()["a.csv"]["index"]
        with mock.patch.object(A, "save", side_effect=PermissionError(13, "Permission denied")):
            r = self.api.act_files([idx], "wipe")
        self.assertTrue(r["results"][0]["ok"], r)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "a.csv")))

    def test_damaged_record_is_set_aside(self):
        """쓰다 잘리거나 다른 내용이 된 기록은 지우지 않고 이름을 바꿔 둔 뒤 새로 시작한다."""
        fi = self._some()
        whole = read(A._path())
        for n, bad in enumerate((whole[:len(whole) // 2], b"", b"[]", b"\xff\xfe\x00"), 1):
            with open(A._path(), "wb") as fh:
                fh.write(bad)
            with mock.patch.object(A.time, "strftime", lambda f, n=n: f"2026-{n}"):
                self.assertTrue(self.api.mark_finding(fi, 0, "location").get("ok"))
            kept = glob.glob(A._path() + "*.broken")
            self.assertEqual(len(kept), n)
            self.assertIn(bad, [read(p) for p in kept])
            self.assertEqual(len(A.load()["locations"]), 1)


if __name__ == "__main__":
    unittest.main()
