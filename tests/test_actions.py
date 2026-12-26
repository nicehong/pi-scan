"""조치·예외(오탐) 시험 (D-31)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.appdata          # 조치 기록·비밀키를 임시 폴더에
        os.environ["XDG_DATA_HOME"] = self.appdata    # 리눅스 휴지통도 임시 폴더에 (실제 휴지통을 더럽히지 않게)
        self.tmp = tempfile.mkdtemp()
        import app
        self.api = app.Api("browser")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.appdata, ignore_errors=True)

    def _w(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def _scan(self):
        from pii.settings import defaults
        s = defaults()
        s["workers"] = 1
        self.api._scanner.start([self.tmp], s)
        self.api._scanner.wait()
        return {f["name"]: f for f in self.api._scanner.files}

    def test_wipe_overwrites_and_deletes(self):
        p = self._w("a.txt", "연락처 010-5234-5678\n" * 100)
        files = self._scan()
        r = self.api.act_files([files["a.txt"]["index"]], "wipe")
        self.assertTrue(r["results"][0]["ok"])
        self.assertFalse(os.path.exists(p))
        self.assertEqual(os.listdir(self.tmp), [])                # 임시 이름 파일도 남지 않음
        f = self.api._scanner.files[files["a.txt"]["index"]]
        self.assertEqual((f["status"], f["total"]), ("removed", 0))
        self.assertEqual(r["summary"]["files_removed"], 1)
        h = self.api.get_history()
        self.assertEqual((h[0]["action"], h[0]["result"]), ("wipe", "완료"))

    def test_reason_is_kept_in_the_history(self):
        """지우거나 휴지통으로 보낼 때 적은 까닭이 조치 이력에 남는다 (0.5.49까지는 받기만 하고 적지 않았음, D-259)."""
        for n in ("a.txt", "b.txt"):
            self._w(n, "연락처 010-5234-5678")
        files = self._scan()
        self.api.act_files([files["a.txt"]["index"]], "wipe", "보존 기간이 끝남")
        self.api.act_files([files["b.txt"]["index"]], "recycle", "잘못 받은 파일")
        h = self.api.get_history()
        self.assertEqual([(x["action"], x["detail"].split(" — ")[-1].split(" · 실제 위치")[0]) for x in h[:2]], [("recycle", "잘못 받은 파일"), ("wipe", "보존 기간이 끝남")])

    def test_wipe_refuses_readonly(self):
        p = self._w("b.txt", "연락처 010-5234-5678")
        files = self._scan()
        os.chmod(p, 0o444)
        if os.access(p, os.W_OK):     # 관리자(root) 권한이면 읽기 전용이 무시되어 시험 불가
            self.skipTest("root 권한에서는 읽기 전용 시험을 할 수 없음")
        r = self.api.act_files([files["b.txt"]["index"]], "wipe")
        self.assertFalse(r["results"][0]["ok"])
        self.assertIn("읽기 전용", r["results"][0]["error"])
        self.assertTrue(os.path.exists(p))

    def test_recycle(self):
        p = self._w("c.txt", "연락처 010-5234-5678")
        files = self._scan()
        r = self.api.act_files([files["c.txt"]["index"]], "recycle")
        self.assertTrue(r["results"][0]["ok"])
        self.assertFalse(os.path.exists(p))

    @unittest.skipIf(os.name == "nt", "리눅스 휴지통 규격 시험")
    def test_linux_trash_info(self):
        """리눅스: 휴지통에 .trashinfo(원래 위치·지운 때)를 남기고, 같은 이름은 '이름.2.확장자'로 피한다."""
        from pii import actions as A
        a = self._w("같은이름.txt", "가짜 자료 1")
        A.recycle_file(a)
        b = self._w("같은이름.txt", "가짜 자료 2")
        A.recycle_file(b)
        trash = os.path.join(self.appdata, "Trash")
        self.assertEqual(sorted(os.listdir(os.path.join(trash, "files"))), ["같은이름.2.txt", "같은이름.txt"])
        with open(os.path.join(trash, "info", "같은이름.txt.trashinfo"), encoding="utf-8") as fh:
            info = fh.read()
        self.assertTrue(info.startswith("[Trash Info]\nPath=/"))
        self.assertIn("%EA%B0%99", info)                        # 경로는 URL 인코딩
        self.assertIn("DeletionDate=", info)

    def test_file_exception_and_undo(self):
        self._w("d.txt", "연락처 010-5234-5678")
        files = self._scan()
        i = files["d.txt"]["index"]
        self.api.act_files([i], "keep", "법령 근거 보관 (예시)")
        f = self.api._scanner.files[i]
        self.assertEqual(f["status"], "excepted")
        self.assertIn("보관 근거 있음", f["message"])
        files = self._scan()                                        # 다음 검사에서도 예외
        self.assertEqual(files["d.txt"]["status"], "excepted")
        self.api.act_files([files["d.txt"]["index"]], "unexcept")
        self.assertEqual(self.api._scanner.files[files["d.txt"]["index"]]["status"], "detected")

    def test_file_exception_invalid_when_content_changes(self):
        p = self._w("e.txt", "연락처 010-5234-5678")
        files = self._scan()
        self.api.act_files([files["e.txt"]["index"]], "false_positive")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("\n주민 900101-1234568")
        files = self._scan()
        self.assertEqual(files["e.txt"]["status"], "detected")      # 내용이 바뀌면 다시 검사

    def test_fp_location(self):
        self._w("f.txt", "대표 연락처 010-5111-2222\n담당 010-3333-4444\n")
        files = self._scan()
        i = files["f.txt"]["index"]
        seq = next(n for n, x in enumerate(self.api._scanner.files[i]["findings"]) if x["location"].startswith("1번째 줄"))
        r = self.api.mark_finding(i, seq, "location", "회사 대표번호")
        f = self.api._scanner.files[i]
        self.assertEqual((f["total"], f["fp_count"]), (1, 1))
        self.assertEqual(r["summary"]["fp_total"], 1)
        fp = [x for x in f["findings"] if x["fp"]]
        self.assertIn("회사 대표번호", fp[0]["fp"])

    def test_fp_value_applies_everywhere_without_raw(self):
        self._w("g1.txt", "고객센터 010-9999-0000\n")
        self._w("g2.txt", "문의 010-9999-0000, 담당 010-5212-3434\n")
        files = self._scan()
        i = files["g1.txt"]["index"]
        self.api.mark_finding(i, 0, "value", "회사 공용 번호")
        files = {f["name"]: f for f in self.api._scanner.files}
        self.assertEqual(files["g1.txt"]["total"], 0)
        self.assertEqual(files["g2.txt"]["total"], 1)              # 같은 값만 빠지고 다른 번호는 남음
        files = self._scan()                                        # 다음 검사에도 적용
        self.assertEqual(files["g2.txt"]["fp_count"], 1)
        with open(os.path.join(self.appdata, "PI-SCAN", "actions.json"), encoding="utf-8") as fh:
            stored = fh.read()
        self.assertNotIn("9999-0000", stored)                       # 원문은 저장하지 않음
        self.assertNotIn("01099990000", stored)
        # 해제
        ex = self.api.list_exceptions()
        self.api.remove_exception("values", ex["values"][0]["hash"])
        files = {f["name"]: f for f in self.api._scanner.files}
        self.assertEqual(files["g1.txt"]["total"], 1)

    def test_neg_keywords_setting(self):
        self._w("h.txt", "접수번호 010-5555-6666\n연락처 010-7777-8888\n")
        from pii.settings import defaults
        s = defaults()
        s["neg_keywords"] = ["접수번호"]
        self.api._scanner.start([self.tmp], s)
        self.api._scanner.wait()
        self.assertEqual(self.api._scanner.files[0]["total"], 1)

    def test_exports_hide_fingerprints_and_include_history(self):
        from pii.exporter import export
        self._w("i.txt", "연락처 010-5234-5678\n")
        files = self._scan()
        self.api.mark_finding(files["i.txt"]["index"], 0, "location", "시험")
        out = export(self.api._scanner, os.path.join(self.appdata, "r.xlsx"))
        import openpyxl
        wb = openpyxl.load_workbook(out, read_only=True)
        xml = "\n".join([str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row
                         if v is not None] + wb.sheetnames)
        wb.close()
        self.assertIn("조치 이력", xml)
        self.assertIn("오탐(이 위치)", xml)
        self.assertNotIn("1234-5678", xml)
        j = export(self.api._scanner, os.path.join(self.appdata, "r.json"))
        with open(j, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertNotIn('"vh"', json.dumps(data))
        self.assertNotIn("_exceptions", json.dumps(data["summary"]["options"]))


class SameValueTest(unittest.TestCase):
    """BACKLOG B-01: 같은 파일·같은 항목·같은 값 묶기, 다른 파일의 같은 값, 이 파일의 같은 값 모두 오탐."""
    setUp, tearDown, _w, _scan = ActionsTest.setUp, ActionsTest.tearDown, ActionsTest._w, ActionsTest._scan

    def test_grouping_and_other_files(self):
        lines = ["안내문"] * 20
        lines[12] = "담당 연락처 010-2345-6789"
        lines[15] = "다시 안내: 연락처 010-2345-6789"
        lines[17] = "부서 연락처 010-9999-8888"
        self._w("안내.txt", "\n".join(lines) + "\n")
        self._w("다른.txt", "연락처 010-2345-6789\n")
        files = self._scan()
        fi = files["안내.txt"]["index"]
        flat = self.api.get_findings(fi)
        self.assertEqual(flat["total"], 3)
        g = self.api.get_findings(fi, "", "", 0, 60, "", True)
        self.assertEqual(g["total"], 2)
        same = next(x for x in g["items"] if x["group_count"] == 2)
        self.assertEqual([l.split(",")[0] for l in same["group_locations"]], ["13번째 줄", "16번째 줄"])
        self.assertEqual(same["repeat_in_file"], 2)
        self.assertEqual(same["other_files"], 1)
        self.assertEqual(same["other_file_list"][0]["name"], "다른.txt")
        # 값 지문은 화면에 보내지 않음 — 항목의 칸 이름으로 확인 (전에는 글자 'vh' 를 찾아, 임시 폴더 이름에 vh 가 들어가면 실패)
        self.assertFalse(any("vh" in x for x in g["items"]))
        self.assertFalse(any("vh" in x for x in flat["items"]))
        top = self.api.get_top_findings(20)
        self.assertEqual(len([x for x in top if x["masked"] == same["masked"] and x["file_index"] == fi]), 1)
        s = self.api.get_summary()
        self.assertEqual(s["findings_total"], 4)
        self.assertEqual(s["distinct_values"], 2)

    def test_mark_same_value_in_file(self):
        self._w("a.txt", "연락처 010-2345-6789\n메모\n연락처 010-2345-6789\n연락처 010-5111-2222\n")
        self._w("b.txt", "연락처 010-2345-6789\n")
        files = self._scan()
        fi = files["a.txt"]["index"]
        seq = next(x["seq"] for x in self.api.get_findings(fi)["items"] if x["location"].startswith("1번째 줄"))
        r = self.api.mark_finding(fi, seq, "file_value", "시험")
        self.assertTrue(r.get("ok"), r)
        files = self._scan()
        a = self.api.get_findings(files["a.txt"]["index"])["items"]
        self.assertEqual(sorted(bool(x.get("fp")) for x in a), [False, True, True])   # 같은 값 2곳만 오탐
        self.assertEqual(self.api.get_findings(files["b.txt"]["index"])["items"][0].get("fp"), "")   # 다른 파일은 그대로

    def test_export_repeat_columns(self):
        import openpyxl
        self._w("a.txt", "연락처 010-2345-6789\n연락처 010-2345-6789\n")
        self._w("b.txt", "연락처 010-2345-6789\n")
        self._scan()
        out = os.path.join(self.appdata, "r.xlsx")
        from pii.exporter import export
        export(self.api._scanner, out)
        ws = openpyxl.load_workbook(out, read_only=True)["상세"]
        rows = list(ws.iter_rows(values_only=True))
        h = rows[0]
        ci, co = h.index("같은 값 반복 수(이 파일)"), h.index("같은 값이 있는 다른 파일 수")
        data = {(os.path.basename(r[1]), r[6].split(",")[0]): (r[ci], r[co]) for r in rows[1:]}
        self.assertEqual(data[("a.txt", "1번째 줄")], (2, 1))
        self.assertEqual(data[("b.txt", "1번째 줄")], (1, 1))


class RevealTest(unittest.TestCase):
    """D-45 [검출 값 보기]: 파일에서 다시 읽어 한 건만 돌려주고, 저장·기록하지 않는다."""
    setUp, tearDown, _w, _scan = ActionsTest.setUp, ActionsTest.tearDown, ActionsTest._w, ActionsTest._scan

    def test_reveal_value_and_masked_context(self):
        self._w("a.txt", "안내문\n성명: 홍길동 연락처 010-2345-6789 로 문의\n")
        files = self._scan()
        fi = files["a.txt"]["index"]
        items = self.api.get_findings(fi)["items"]
        mob = next(x for x in items if x["type_id"] == "mobile")
        self.assertIn("다시 눌러", self.api.reveal_value(fi, mob["seq"], "0")["error"])      # 그 번호를 받은 뒤 적힌 줄이 달라졌으면 보이지 않는다 (D-264)
        r = self.api.reveal_value(fi, mob["seq"], self.api.tidy("file", fi)["sig"])
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["value"], "010-2345-6789")
        self.assertIn("연락처", r["before"])
        self.assertNotIn("홍길동", r["before"])                    # 문맥 속 다른 검출(이름)은 가림
        self.assertIn("홍*동", r["before"])
        # 결과·조치 이력·로그 어디에도 원래 값이 남지 않음
        import glob
        from pii.compact import jsonable
        blobs = [json.dumps(self.api._scanner.files, ensure_ascii=False, default=jsonable)]
        for p in glob.glob(os.path.join(self.appdata, "PI-SCAN", "**", "*"), recursive=True):
            if os.path.isfile(p):
                with open(p, "rb") as fh:
                    blobs.append(fh.read().decode("utf-8", "ignore"))
        self.assertFalse(any("010-2345-6789" in b for b in blobs))

    def test_reveal_refused_when_file_changed_or_disabled(self):
        p = self._w("b.txt", "연락처 010-2345-6789\n")
        files = self._scan()
        fi = files["b.txt"]["index"]
        seq = self.api.get_findings(fi)["items"][0]["seq"]
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("연락처 010-9999-1111\n")                      # 같은 자리, 다른 값
        self.assertIn("달라", self.api.reveal_value(fi, seq)["error"])
        os.remove(p)
        self.assertIn("찾을 수 없습니다", self.api.reveal_value(fi, seq)["error"])
        from pii import settings as cfg
        s = cfg.load(); s["allow_reveal"] = False; cfg.save(s)
        self.assertIn("꺼져", self.api.reveal_value(fi, seq)["error"])
        self.assertIn("error", self.api.reveal_value(fi, 999))


class FileTypeTest(unittest.TestCase):
    """D-48 설정 › 파일 형식: 끈 형식은 목록에서 빼고 수를 센다. 직접 고른 파일은 검사."""
    setUp, tearDown, _w = ActionsTest.setUp, ActionsTest.tearDown, ActionsTest._w

    def _scan(self, groups, targets=None):
        from pii.settings import defaults
        s = defaults()
        s["workers"] = 1
        s["file_groups"] = groups
        self.api._scanner.start(targets or [self.tmp], s)
        self.api._scanner.wait()
        return {f["name"]: f for f in self.api._scanner.files}

    def test_skip_disabled_groups(self):
        self._w("메모.txt", "연락처 010-5234-5678\n")
        for n in ("a.png", "b.jpg", "c.mp4", "d.zip"):
            with open(os.path.join(self.tmp, n), "wb") as fh:
                fh.write(b"0" * 10)
        files = self._scan(["text", "csv", "excel", "word", "ppt", "pdf", "hwp", "html"])   # '문서만'
        self.assertEqual(sorted(files), ["메모.txt"])
        s = self.api._scanner.summary()
        self.assertEqual(s["skipped_by_type_total"], 4)
        self.assertEqual({x["group"]: x["count"] for x in s["skipped_by_type"]}, {"image": 2, "video": 1, "zip": 1})
        files = self._scan(None)                                                             # 전부
        self.assertEqual(len(files), 5)
        self.assertEqual(self.api._scanner.summary()["skipped_by_type_total"], 0)

    def test_explicit_file_scanned_even_if_group_off(self):
        p = os.path.join(self.tmp, "직접.png")
        with open(p, "wb") as fh:
            fh.write(b"0" * 10)
        files = self._scan(["text"], [p])
        self.assertIn("직접.png", files)

    def test_settings_normalize(self):
        from pii import settings as cfg
        self.assertIsNone(cfg.normalize({})["file_groups"])
        self.assertEqual(cfg.normalize({"file_groups": ["image", "없는것", "text"]})["file_groups"], ["text", "image"])


class NetworkPathTest(unittest.TestCase):
    """D-56 네트워크 위치: 휴지통은 하지 않음(Windows 는 바로 영구 삭제), 완전 삭제·기록에 안내."""
    setUp, tearDown, _w, _scan = ActionsTest.setUp, ActionsTest.tearDown, ActionsTest._w, ActionsTest._scan

    def test_detection_rules(self):
        from pii import actions as A
        self.assertTrue(A._is_unc("\\\\fileserver\\공유\\명단.xlsx"))
        self.assertTrue(A._is_unc("\\\\?\\UNC\\fileserver\\공유\\a.txt"))
        self.assertFalse(A._is_unc("\\\\?\\C:\\자료\\a.txt"))
        self.assertFalse(A._is_unc("C:\\자료\\a.txt"))
        mounts = ("/dev/vda1 / ext4 rw 0 0\n//srv/공유 /mnt/share cifs rw 0 0\n"
                  "srv:/export /mnt/share/nfs\\040dir nfs4 rw 0 0\n/dev/vdb /mnt/share/local ext4 rw 0 0\n")
        self.assertEqual(A._linux_mount_fs("/mnt/share/a.txt", mounts), "cifs")
        self.assertEqual(A._linux_mount_fs("/mnt/share/nfs dir/b.txt", mounts), "nfs4")      # 이름의 빈칸(\\040)
        self.assertEqual(A._linux_mount_fs("/mnt/share/local/c.txt", mounts), "ext4")        # 가장 긴 마운트 기준
        self.assertEqual(A._linux_mount_fs("/mnt/sharex/d.txt", mounts), "ext4")             # 이름이 비슷한 다른 폴더

    def test_recycle_refused_and_wipe_noted(self):
        from unittest import mock
        from pii import actions as A
        a = self._w("공유명단.txt", "연락처 010-5234-5678\n")
        b = self._w("공유메모.txt", "연락처 010-2222-3333\n")
        files = self._scan()
        with mock.patch.object(A, "is_network_path", return_value=True):
            self.assertEqual(self.api.path_kinds([a, b])["kinds"], ["network", "network"])
            r = self.api.act_files([files["공유명단.txt"]["index"]], "recycle")
            self.assertFalse(r["results"][0]["ok"])
            self.assertIn("네트워크 위치라 휴지통이 없어", r["results"][0]["error"])
            self.assertTrue(os.path.exists(a))                                   # 지우지 않음
            r = self.api.act_files([files["공유메모.txt"]["index"]], "wipe")
            self.assertTrue(r["results"][0]["ok"])
        hist = json.dumps(A.history(), ensure_ascii=False)
        self.assertIn("네트워크 위치 — 파일 서버의 백업", hist)
        self.assertEqual(self.api.path_kinds(["/없는/경로.txt"])["kinds"], [""])      # 검사 결과에 없는 경로는 판별 안 함


class EncryptTest(unittest.TestCase):
    PW = "Secret#2026"
    setUp, tearDown, _w, _scan = ActionsTest.setUp, ActionsTest.tearDown, ActionsTest._w, ActionsTest._scan

    def test_encrypt_each_and_rescan_reason(self):
        import pyzipper
        a = self._w("명단1.txt", "성명: 홍길동 연락처 010-5234-5678\n")
        b = self._w("명단2.txt", "연락처 010-2222-3333\n")
        files = self._scan()
        r = self.api.encrypt_files([files["명단1.txt"]["index"], files["명단2.txt"]["index"]], self.PW, False, "보관(시험)")
        self.assertTrue(all(x["ok"] for x in r["results"]), r)
        self.assertFalse(os.path.exists(a) or os.path.exists(b))
        zips = sorted(n for n in os.listdir(self.tmp) if n.endswith("_암호화.zip"))
        self.assertEqual(len(zips), 2)
        with pyzipper.AESZipFile(os.path.join(self.tmp, zips[0])) as z:
            z.setpassword(self.PW.encode())
            self.assertIn("홍길동", z.read("명단1.txt").decode("utf-8"))
        self.assertEqual(r["summary"]["files_removed"], 2)
        files = self._scan()                                        # 다시 검사: PI-Scan 암호화 보관본으로 표시 (3차 검토 U-1)
        self.assertIn("암호화 보관한 파일", files[zips[0]]["message"])
        self.assertTrue(files[zips[0]].get("vault") and files[zips[0]].get("protected"))
        with open(os.path.join(self.appdata, "PI-SCAN", "actions.json"), encoding="utf-8") as fh:
            self.assertNotIn(self.PW, fh.read())                    # 비밀번호는 기록하지 않음

    def test_encrypt_bundle(self):
        self._w("x.txt", "연락처 010-5234-5678\n")
        self._w("y.txt", "연락처 010-2222-3333\n")
        files = self._scan()
        r = self.api.encrypt_files([files["x.txt"]["index"], files["y.txt"]["index"]], self.PW, True)
        self.assertTrue(all(x["ok"] for x in r["results"]))
        self.assertEqual(len([n for n in os.listdir(self.tmp) if n.endswith(".zip")]), 1)

    def test_progress_reports_stages(self):
        """B-02: 진행 알림이 압축 → 검증 → 원본 삭제 순으로 오고, 작업량이 끝까지 찬다."""
        from pii import actions as A
        a = self._w("큰파일.txt", "연락처 010-5234-5678\n" * 200_000)       # 약 5MB
        b = self._w("빈파일.txt", "")
        seen = []
        res = A.encrypt_files([a, b], self.PW, False, progress=lambda i: seen.append(dict(i)))
        self.assertTrue(all(r["ok"] for r in res), res)
        stages = [x["stage"] for x in seen]
        self.assertLess(stages.index("compress"), stages.index("verify"))
        self.assertLess(stages.index("verify"), stages.index("wipe"))
        dones = [x["done"] for x in seen]
        self.assertEqual(dones, sorted(dones))                         # 줄어들지 않음
        self.assertEqual(seen[-1]["done"], seen[-1]["total"])
        self.assertEqual(seen[-1]["files_done"], 2)
        self.assertNotIn(self.PW, json.dumps(seen, ensure_ascii=False))

    def test_cancel_keeps_originals(self):
        """B-02: 압축 중 취소하면 만들던 압축 파일을 지우고 원본은 그대로 둔다. 뒤 묶음도 하지 않는다."""
        from pii import actions as A
        a = self._w("가.txt", "연락처 010-5234-5678\n" * 200_000)
        b = self._w("나.txt", "연락처 010-2222-3333\n")
        flag = {"n": 0}

        def cancel():
            flag["n"] += 1
            return flag["n"] > 2                                       # 몇 조각 압축한 뒤 취소
        res = A.encrypt_files([a, b], self.PW, False, cancel=cancel)
        self.assertTrue(all(r.get("cancelled") for r in res), res)
        self.assertTrue(os.path.exists(a) and os.path.exists(b))
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".zip")], [])

    def test_background_job_api(self):
        """B-02: 화면용 start_encrypt → get_encrypt_status 로 끝까지 확인."""
        import time as _t
        self._w("명단.txt", "성명: 홍길동 연락처 010-5234-5678\n")
        files = self._scan()
        st = self.api.start_encrypt([files["명단.txt"]["index"]], self.PW, False, "")
        self.assertTrue(st.get("started"), st)
        for _ in range(200):
            s = self.api.get_encrypt_status()
            if not s["running"]:
                break
            _t.sleep(0.05)
        self.assertFalse(s["running"])
        self.assertTrue(s["result"]["results"][0]["ok"], s)
        self.assertEqual(s["info"]["done"], s["info"]["total"])
        self.assertNotIn(self.PW, json.dumps(s, ensure_ascii=False))

    def test_job_guards(self):
        """암호화 진행 중에는 다른 암호화·조치·검사를 시작하지 않는다."""
        self._w("a.txt", "연락처 010-5234-5678\n")
        files = self._scan()
        self.api._enc = {"running": True}
        try:
            self.assertIn("error", self.api.start_encrypt([files["a.txt"]["index"]], self.PW))
            self.assertIn("error", self.api.act_files([files["a.txt"]["index"]], "rescan"))
            self.assertIn("error", self.api.start_scan([self.tmp]))
        finally:
            self.api._enc = None

    def test_password_policy(self):
        self._w("z.txt", "연락처 010-5234-5678\n")
        files = self._scan()
        for bad in ("short1!", "abcdefgh", "12345678"):
            self.assertIn("error", self.api.encrypt_files([files["z.txt"]["index"]], bad))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "z.txt")))


class SubtitleVideoTest(unittest.TestCase):
    def test_subtitle_formats(self):
        from pii.extractors import iter_segments
        from pii.settings import defaults
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "a.vtt"), "w", encoding="utf-8") as fh:
                fh.write("WEBVTT\n\n01:02:03.000 --> 01:02:05.000\n<v 강사>연락처 010-5234-5678\n")
            with open(os.path.join(d, "b.ass"), "w", encoding="utf-8") as fh:
                fh.write("[Events]\nDialogue: 0,0:10:01.00,0:10:04.00,Default,,0,0,0,,메일 a.b@example.com\\N안내\n")
            segs = {n: [(x.base, x.text) for x in iter_segments(os.path.join(d, n), defaults())] for n in os.listdir(d)}
            self.assertEqual(segs["a.vtt"], [("자막 01:02:03 (4번째 줄)", "연락처 010-5234-5678")])
            self.assertEqual(segs["b.ass"], [("자막 00:10:01 (2번째 줄)", "메일 a.b@example.com 안내")])
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
