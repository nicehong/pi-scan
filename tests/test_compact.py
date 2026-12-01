"""검출을 작게 보관·보관본 형식 2 (D-79). 합성 값만."""
from __future__ import annotations

import copy
import gzip
import json
import os
import pickle
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import session_store  # noqa: E402
from pii.compact import CFinding, compact_file, gkey, is_fp, jsonable  # noqa: E402
from pii.scanner import Scanner  # noqa: E402

D = {"type_id": "mobile", "type_name": "휴대전화번호", "category": "C", "grade": "sure", "masked": "010-****-0000",
     "evidence": ["이동통신 식별번호 010", "열 제목 '연락처'"], "location": "2행, 열 '연락처'", "column": "연락처",
     "record_id": 2, "start": 2, "end": 15, "sensitive_tags": [], "combo": True, "risk": "보통",
     "vh": "e8f763dbd4dc4b37cb56674df96e6530ff20aef3", "fp": ""}


class CompactTest(unittest.TestCase):
    def test_reads_like_dict(self):
        x = CFinding(D)
        self.assertEqual(dict(x), D)
        self.assertEqual(x.to_dict(), D)
        self.assertEqual(x["vh"], D["vh"])
        self.assertEqual(x.get("zi", -1), -1)
        self.assertNotIn("zi", x)
        self.assertIn("start", x)
        self.assertEqual(dict(x, seq=3)["seq"], 3)
        self.assertEqual(json.loads(json.dumps([x], default=jsonable)), [D])
        self.assertEqual(dict(pickle.loads(pickle.dumps(x))), D)
        self.assertEqual(dict(copy.deepcopy(x)), D)
        with self.assertRaises(KeyError):
            x["없는 칸"]
        ev = x["evidence"]
        ev.append("바꿔도")                                  # 꺼낸 목록을 바꿔도 원본은 그대로
        self.assertEqual(x["evidence"], D["evidence"])

    def test_old_and_optional_keys(self):
        old = {k: v for k, v in D.items() if k not in ("start", "end", "vh", "fp")}
        x = CFinding(dict(old, zi=4))
        self.assertEqual(dict(x), dict(old, zi=4))
        self.assertNotIn("start", x)
        self.assertFalse(is_fp(x))
        self.assertEqual(gkey(x), "mobile|010-****-0000")   # 지문이 없으면 항목+가린 값
        self.assertTrue(is_fp(CFinding(dict(D, fp="오탐(이 위치)"))))

    def test_gkey_same_for_dict_and_compact(self):
        self.assertEqual(gkey(D), gkey(CFinding(D)))
        self.assertEqual(gkey(dict(D, vh="")), gkey(CFinding(dict(D, vh=""))))

    def test_shared_strings(self):
        a, b = CFinding(json.loads(json.dumps(D))), CFinding(json.loads(json.dumps(D)))
        self.assertIs(a.type_name, b.type_name)
        self.assertIs(a.evidence, b.evidence)

    def test_compact_file(self):
        f = {"path": "a", "findings": [dict(D), dict(D, masked="010-****-1111")]}
        compact_file(f)
        self.assertTrue(all(isinstance(x, CFinding) for x in f["findings"]))
        self.assertIs(compact_file(f)["findings"][0], f["findings"][0])

    def test_value_files(self):
        sc = Scanner()
        sc.files = [{"index": 0, "findings": [CFinding(D), CFinding(D)]},
                    {"index": 1, "findings": [CFinding(D), CFinding(dict(D, vh="ab" * 20))]},
                    {"index": 2, "findings": [CFinding(dict(D, vh="cd" * 20, fp="오탐"))]}]
        sc._gen += 1
        v = sc._value_index()
        self.assertEqual(sc.value_files(v, gkey(D)), {0: 2, 1: 1})
        self.assertEqual(sc.value_files(v, bytes.fromhex("ab" * 20)), {1: 1})
        self.assertEqual(sc.value_files(v, bytes.fromhex("cd" * 20)), {})     # 오탐 처리 건은 세지 않음
        self.assertEqual(len(v), 2)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.app = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.app

    def tearDown(self):
        shutil.rmtree(self.app, ignore_errors=True)

    def snap(self, n=5):
        files = [{"path": f"/x/{i}.txt", "status": "detected" if i % 2 else "clean",
                  "findings": [CFinding(D)] * (i % 3)} for i in range(n)]
        return {"state": "done", "targets": ["/x"], "fingerprint": "fp1", "options": {"a": 1, "_exceptions": {"key": "s"}},
                "files": files}

    def test_roundtrip_and_header(self):
        self.assertTrue(session_store.save(self.snap(4001)))           # 묶음(2000)보다 많게
        info = session_store.info()
        self.assertEqual((info["files_total"], info["files_found"]), (4001, 2000))
        d = session_store.load()
        self.assertEqual(len(d["files"]), 4001)
        self.assertEqual(d["files"][2]["findings"], [D, D])
        self.assertNotIn("_exceptions", d["options"])
        c = session_store.load(compact=True)
        self.assertIsInstance(c["files"][2]["findings"][0], CFinding)
        self.assertIsNone(session_store.load(fingerprint="다른 조건"))
        self.assertEqual(len(session_store.load(fingerprint="fp1")["files"]), 4001)
        with gzip.open(session_store.path(), "rt", encoding="utf-8") as fh:
            self.assertEqual(json.loads(fh.readline())["format"], 2)

    def test_reads_format_1(self):
        os.makedirs(os.path.dirname(session_store.path()), exist_ok=True)
        old = {"format": 1, "state": "done", "fingerprint": "fp1", "saved_at": 1.0,
               "files": [{"path": "/x/a.txt", "status": "detected", "findings": [D]}]}
        with gzip.open(session_store.path(), "wt", encoding="utf-8") as fh:
            json.dump(old, fh, ensure_ascii=False)
        self.assertEqual(session_store.info()["files_found"], 1)
        self.assertEqual(session_store.load()["files"][0]["findings"], [D])
        self.assertIsInstance(session_store.load(compact=True)["files"][0]["findings"][0], CFinding)

    def test_truncated_store_is_ignored(self):
        session_store.save(self.snap(10))
        with gzip.open(session_store.path(), "rt", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        with gzip.open(session_store.path(), "wt", encoding="utf-8") as fh:
            fh.write("\n".join(lines[:5]) + "\n")
        self.assertIsNone(session_store.load())


if __name__ == "__main__":
    unittest.main()
