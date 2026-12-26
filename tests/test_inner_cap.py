"""압축·메일의 상세 상한과 사건번호 정리는 안의 파일마다 (D-215, 사용자 결과 2026-12-24). '주문자' 열은 성명 열. 값은 모두 합성."""
import io
import json
import os
import random
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from collections import Counter
from email.message import EmailMessage
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import partscan, scanner, settings as cfg  # noqa: E402
from pii.scanner import scan_file  # noqa: E402


def phones(n, a=5000):
    return "".join(f"휴대전화 010-{a}-{1201 + i * 7}\n" for i in range(n))


def cases(n):
    return "".join(f"{i} 25누{1103 + i * 37}\n" for i in range(n))


def inner(r):
    return Counter(x["location"].rsplit(" › ", 1)[0] for x in r["findings"])


class InnerCap(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        self.opts = dict(cfg.normalize(cfg.defaults()), ocr_enabled=False, max_findings_per_file=20)

    def zip(self, name, files):
        p = os.path.join(self.d, name)
        with zipfile.ZipFile(p, "w") as z:
            for n, data in files:
                z.writestr(n, data)
        return p

    def both(self, p, **o):
        """통째로 검사한 결과와 나눠 검사해 합친 결과가 같은지 보고 통째 결과를 돌려준다."""
        opts = dict(self.opts, **o)
        n = len(zipfile.ZipFile(p).infolist())
        whole = scan_file(p, opts)
        parts = [scan_file(p, dict(opts, _zip_members=frozenset(range(i, n, 2)))) for i in range(2)]
        merged = partscan.merge(parts, opts, 0.0)
        for r in (whole, merged):
            r.pop("elapsed")
        self.assertEqual(merged, whole)
        return whole

    def test_each_inner_file_has_its_own_cap(self):
        r = self.both(self.zip("a.zip", [("가.txt", phones(50)), ("나.txt", phones(5, 6000)), ("다.txt", phones(30, 7000)), ("라.txt", phones(20, 8000))]))
        self.assertEqual(inner(r), {"가.txt": 20, "나.txt": 5, "다.txt": 20, "라.txt": 20})
        self.assertEqual((r["total"], r["truncated"], r["cut_files"]), (105, True, 2))
        self.assertIn("안의 파일 2개", r["message"])

    def test_not_truncated_when_each_fits(self):
        r = self.both(self.zip("b.zip", [(f"{i}.txt", phones(20, 5000 + i)) for i in range(6)]))
        self.assertEqual((len(r["findings"]), r["truncated"], r["message"]), (120, False, ""))
        self.assertNotIn("cut_files", r)

    def test_skipped_note_kept(self):
        r = self.both(self.zip("c.zip", [("가.txt", phones(30)), ("나.docx", b"\xd0\xcf\x11\xe0" + b"\0" * 600), ("다.txt", phones(3, 6000))]))
        self.assertIn("안의 파일 1개", r["message"])
        self.assertIn("검사하지 못함", r["message"])

    def test_total_limit(self):
        with mock.patch.object(scanner, "ARCHIVE_ROWS", 45):
            r = self.both(self.zip("d.zip", [(f"{i}.txt", phones(18, 5000 + i)) for i in range(6)]))
            self.assertEqual((len(r["findings"]), r["total"], r["cut_total"]), (45, 108, True))
            self.assertIn("앞쪽 45건만", r["message"])

    def test_false_positive_rows_give_way(self):
        p = self.zip("e.zip", [("가.txt", phones(6)), ("나.txt", "이메일 kim.a@example.co.kr\n" * 25 + phones(20, 6000))])
        key = "ab" * 32
        first = scan_file(p, dict(self.opts, max_findings_per_file=2000, _exceptions={"key": key}))
        vh = {x["vh"] for x in first["findings"] if x["type_id"] == "email" and x.get("vh")}
        self.assertTrue(vh)
        r = self.both(p, _exceptions={"key": key, "values": {v: "" for v in vh}})
        self.assertEqual(sum(1 for x in r["findings"] if not x.get("fp")), 26)
        self.assertFalse(r["truncated"])

    def test_nested_tar_and_mail(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("안1.txt", phones(30))
            z.writestr("안2.txt", phones(30, 6000))
        r = scan_file(self.zip("f.zip", [("속.zip", b.getvalue()), ("밖.txt", phones(7, 7000))]), self.opts)
        self.assertEqual(sorted(inner(r).values()), [7, 20, 20])
        p = os.path.join(self.d, "g.tar")
        with tarfile.open(p, "w") as t:
            for k in range(3):
                data = phones(25, 5000 + k).encode()
                i = tarfile.TarInfo(f"{k}.txt")
                i.size = len(data)
                t.addfile(i, io.BytesIO(data))
        self.assertEqual(len(scan_file(p, self.opts)["findings"]), 60)
        m = EmailMessage()
        m["Subject"] = "자료"
        m.set_content("붙임을 봐 주세요")
        for k in range(2):
            m.add_attachment(phones(25, 5000 + k).encode(), maintype="text", subtype="plain", filename=f"{k}.txt")
        p = os.path.join(self.d, "h.eml")
        with open(p, "wb") as fh:
            fh.write(m.as_bytes())
        self.assertEqual(len(scan_file(p, self.opts)["findings"]), 40)

    def test_resume_inside_archive_same(self):
        """압축 검사를 어느 자리에서 멈췄다 이어도 통째로 검사한 것과 같음 (안의 파일별 상한·사건번호 정리까지)."""
        p = self.zip("r.zip", [("가.txt", phones(50)), ("나.txt", cases(3)), ("다.txt", cases(3)), ("라.txt", cases(9)), ("마.txt", phones(30, 7000)), ("바.txt", phones(4, 8000))])
        saved = []

        class Keep(dict):
            def __setitem__(self, k, v):
                saved.append(json.loads(json.dumps(v)))            # 보관본처럼 글로 바꿨다 되돌림
        opts = dict(self.opts, _resumable=True)
        full = scan_file(p, dict(opts, _resume_local=Keep()))
        self.assertGreater(len(saved), 3)
        self.assertEqual(full["counts"]["vehicle"], 6)
        for ck in saved:
            r = scan_file(p, dict(opts, _resume=ck))
            self.assertTrue(r.pop("resumed"))
            for k in ("findings", "counts", "message", "total", "truncated", "cut_files", "dropped", "max_risk", "hid", "hid_more", "rest"):
                self.assertEqual(r.get(k), full.get(k), k)

    def eml(self, atts):
        m = EmailMessage()
        m["Subject"] = "자료"
        m.set_content("본문")
        for n, b in atts:
            m.add_attachment(b, maintype="application", subtype="octet-stream", filename=n)
        return m.as_bytes()

    def test_innermost_file_is_the_unit(self):
        """압축 안의 메일·메일 안의 메일의 첨부, 안쪽 압축의 이름이 같은 파일도 저마다 센다 (외부 검토 2026-12-24)."""
        two = [("a1.txt", phones(20).encode()), ("a2.txt", phones(20, 6000).encode())]
        b = io.BytesIO()
        with warnings.catch_warnings(), zipfile.ZipFile(b, "w") as z:
            warnings.simplefilter("ignore")
            z.writestr("같음.txt", phones(20))
            z.writestr("같음.txt", phones(20, 6000))
        out = os.path.join(self.d, "o.eml")
        with open(out, "wb") as fh:
            fh.write(self.eml([("안.eml", self.eml(two))]))
        for p in (self.zip("m.zip", [("메일.eml", self.eml(two))]), out, self.zip("n.zip", [("속.zip", b.getvalue())])):
            r = scan_file(p, self.opts)
            self.assertEqual((len(r["findings"]), r["total"], r["truncated"]), (40, 40, False), p)

    def test_same_name_in_mailed_archive(self):
        """메일에 붙은 압축 안의 이름이 같은 파일 — 상한도 사건번호 정리도 저마다 (외부 검토 2026-12-24)."""
        plates = "".join(f"{i} 32가{1103 + i * 37}\n" for i in range(12))
        for a, b, want in ((phones(30), phones(30, 6000), ({"mobile": 60}, 40, 2)), (cases(12), plates, ({"vehicle": 12}, 12, None))):
            z = io.BytesIO()
            with warnings.catch_warnings(), zipfile.ZipFile(z, "w") as q:
                warnings.simplefilter("ignore")
                q.writestr("같음.txt", a)
                q.writestr("같음.txt", b)
            p = os.path.join(self.d, "v.eml")
            with open(p, "wb") as fh:
                fh.write(self.eml([("붙임.zip", z.getvalue())]))
            r = scan_file(p, self.opts)
            self.assertEqual((r["counts"], len(r["findings"]), r.get("cut_files")), want)

    def test_total_limit_does_not_change_counts(self):
        """전체 상한에 걸려도 사건번호 정리·건수·위험도는 같다 (외부 검토 2026-12-24)."""
        with mock.patch.object(scanner, "ARCHIVE_ROWS", 45):
            r = self.both(self.zip("p.zip", [(f"{i}.txt", phones(30, 5000 + i)) for i in range(3)] + [("3.txt", cases(10))]))
        self.assertEqual((r["counts"], r["cut_files"], r["cut_total"], r["dropped"]), ({"mobile": 90}, 3, True, {"법원 사건번호": 10}))
        ip = "".join(f"접속 IP 주소 121.134.{i}.{i + 9}\n" for i in range(1, 31))
        r = self.both(self.zip("q.zip", [("0.txt", ip), ("1.txt", cases(10))]))
        self.assertEqual((r["counts"], r["max_risk"]), ({"ip": 30}, "낮음"))

    def test_case_list_does_not_eat_rows(self):
        """사건번호 목록이 상한을 다 차지해 진짜 검출의 상세가 빠지지 않게."""
        r = self.both(self.zip("s.zip", [("가.txt", cases(60) + phones(15))]))
        self.assertEqual((len(r["findings"]), r["total"], r["truncated"]), (15, 15, False))

    def test_random_archives_same_result(self):
        """무작위 압축: 통째 = 나눔 = 이어서, 건수 = 안의 파일을 따로 검사한 합 (오탐 줄·상한·사건번호가 섞임)."""
        rnd, key = random.Random(11), "cd" * 32
        fp = "이메일 kim.a@example.co.kr\n"
        vh = scan_file(self.zip("t0.zip", [("가.txt", fp)]), dict(self.opts, _exceptions={"key": key}))["findings"][0]["vh"]
        for t in range(40):
            docs = []
            for i in range(rnd.randrange(1, 7)):
                x = (phones(rnd.randrange(12), rnd.randrange(4000, 9000)) + fp * rnd.randrange(9) + cases(rnd.randrange(12))
                     + "".join(f"{k} 32가{rnd.randrange(1000, 9999)}\n" for k in range(rnd.randrange(3)))).splitlines(True)
                rnd.shuffle(x)
                docs.append((f"{i}.txt", "".join(x) or "없음"))
            p = self.zip("t.zip", docs)
            o = dict(max_findings_per_file=rnd.choice((1, 5, 12, 2000)), _exceptions={"key": key, "values": {vh: ""}})
            with mock.patch.object(scanner, "ARCHIVE_ROWS", rnd.choice((1, 9, 25, 1000))):
                r = self.both(p, **o)
            each = 0
            for n, x in docs:
                with open(os.path.join(self.d, "u.txt"), "w", encoding="utf-8") as fh:
                    fh.write(x)
                each += scan_file(os.path.join(self.d, "u.txt"), dict(self.opts, **dict(o, max_findings_per_file=2000)))["total"]
            self.assertEqual(r["total"], each, t)

    def test_plain_file_unchanged(self):
        p = os.path.join(self.d, "i.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(phones(50))
        r = scan_file(p, self.opts)
        self.assertEqual((len(r["findings"]), r["message"]), (20, "상세는 앞쪽 20건만 기록 (건수는 전체 집계)"))
        self.assertNotIn("cut_files", r)

    def test_case_numbers_per_inner_file(self):
        """사건번호 목록 하나가 다른 파일의 번호판 때문에 남지 않고, 다른 파일의 번호판을 함께 지우지도 않는다."""
        rnd = random.Random(7)
        plates = "".join(f"{i} {rnd.randrange(10, 70)}{rnd.choice('가나다라마거너더러머')}{rnd.randrange(1000, 9999)}\n" for i in range(12))
        r = self.both(self.zip("j.zip", [("판결.txt", cases(12)), ("차량.txt", plates), ("많음.txt", phones(40))]))
        self.assertEqual(r["counts"]["vehicle"], 12)
        self.assertEqual(r["dropped"]["법원 사건번호"], 12)
        self.assertEqual(set(inner(r)), {"차량.txt", "많음.txt"})
        r = self.both(self.zip("k.zip", [("판결.txt", cases(12))]))
        self.assertEqual((r["status"], r["total"], r["max_risk"]), ("clean", 0, ""))


class OrdererHeader(unittest.TestCase):
    def test_header(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)

        def one(hdr, vals):
            p = os.path.join(d.name, "a.csv")
            with open(p, "w", encoding="utf-8-sig") as fh:
                fh.write(f"번호,{hdr},수량\n" + "".join(f"{i},{v},3\n" for i, v in enumerate(vals, 1)))
            return Counter(x["grade"] for x in scan_file(p, cfg.normalize(cfg.defaults()))["findings"] if x["type_id"] == "name")
        who = ["박서연", "한도윤", "최지훈"]
        for h in ("주문자", "주문자명", "주문자 이름"):
            self.assertEqual(one(h, who), {"likely": 3}, h)
        for h in ("주문자상표", "주문자 지역", "주문자수", "주문자 유형"):
            self.assertEqual(one(h, ["고양시", "해당없", "신규형"]), {}, h)


if __name__ == "__main__":
    unittest.main()
