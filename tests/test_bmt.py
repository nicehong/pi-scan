"""비교 시험(BMT) 시료 생성기의 정답이 맞는지 (D-140). 파일은 만들지 않고 값·위치만 확인."""
from __future__ import annotations

import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
sys.path.insert(0, ROOT)

import make_bmt as mb  # noqa: E402
from pii.detectors import corp_checksum, frn_checksum, rrn_checksum  # noqa: E402


class AnswerKey(unittest.TestCase):
    def test_spans_point_at_values(self):
        for d in mb.make_docs(20261204, 2):
            for t, sp in d.lines:
                for kind, s, e, v in sp:
                    self.assertEqual(t[s:e], v, (d.title, kind))
                    self.assertIn(kind, mb.TYPE_NAME, kind)

    def test_trap_and_new_scheme_values(self):
        r = random.Random(1)
        for _ in range(200):
            c = mb._corp(r).replace("-", "")
            self.assertTrue(corp_checksum(c))
            self.assertFalse(rrn_checksum(c), "법인번호 함정은 주민번호 검증식에 맞지 않아야 함")
            n = mb._rrn_new(r).replace("-", "")
            self.assertIn(n[6], "34")
            self.assertGreaterEqual(n[:6], "201001")
            self.assertFalse(rrn_checksum(n), "새 체계 시료는 옛 검증식에 맞지 않아야 함")
            self.assertTrue(frn_checksum(mb._frn(r).replace("-", "")))

    def test_aux_types_are_not_counted_as_pii(self):
        docs = mb.make_docs(20261204, 1)
        trap = next(d for d in docs if d.title.startswith("법인 거래처"))
        self.assertTrue(trap.neg)
        self.assertEqual(set(trap.counts()), {"corp", "bizno"})
        self.assertFalse(set(trap.counts()) & {t for t, _ in mb.MAIN})


class IpSplit(unittest.TestCase):
    """IP 정답을 사람 연결 IP(정답)와 그 밖 IP(※ 참고)로 나눔 (D-148)."""

    def test_line_classification(self):
        r = random.Random(3)
        _, sp = mb.fill("login ok user=hong01 src={P:ip}", r)
        self.assertEqual([s[0] for s in sp], ["ip"])
        _, sp = mb.fill("관리 서버 IP {P:ip}, 포트 {F:port}", r)
        self.assertEqual([s[0] for s in sp], ["ip_other"])
        _, sp = mb.fill("internal sync from {F:privip}", r)
        self.assertEqual([s[0] for s in sp], ["ip_other"])
        _, sp = mb.fill("계정 kim 접속 {P:ip}", r)
        self.assertEqual([s[0] for s in sp], ["ip"])

    def test_split_rule_same_for_both_products(self):
        sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
        import fill_vendor_report as fp
        # (사람 연결 IP, 사람 연결 없는 IP, 정답에 배정 안 된 초과) — 초과를 사람 연결 칸에 더하지 않음 (D-158)
        self.assertIs(mb.split_ip, fp.split_ip, "두 도구가 같은 함수를 씀")
        for found, a, o, exp in ((0, 1, 1, (0, 0, 0)), (1, 1, 1, (1, 0, 0)), (2, 1, 1, (1, 1, 0)), (5, 1, 1, (1, 1, 3)),
                                 (2, 0, 3, (0, 2, 0)), (4, 0, 3, (0, 3, 1))):
            self.assertEqual(mb.split_ip(found, a, o), exp, (found, a, o))
        docs = mb.make_docs(20261204, 1)
        self.assertNotIn("ip_other", {t for t, _ in mb.MAIN})


class PdfFontFallback(unittest.TestCase):
    """reportlab 이 못 쓰는 글꼴(RHEL·Rocky 의 Noto CJK .ttc)일 때 내장 한글 CID 글꼴로 — PDF 시료 생성이 멈추지 않음 (2026-12-04 Rocky CI)"""

    def test_cid_font_pdf_is_scannable(self):
        import tempfile

        from unittest import mock
        os.environ.setdefault("APPDATA", tempfile.mkdtemp())
        from pii.scanner import scan_file
        from pii.settings import defaults
        doc = mb.Doc("시험 명단", "txt", False, [("성명|휴대전화", []), ("홍길동|010-2345-6789", [])], 1)
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.pdf")
        with mock.patch.object(mb, "FONT", None), mock.patch.object(mb, "_PDF_FONT", []):
            mb.w_pdf(p, doc)
            self.assertEqual(mb._PDF_FONT, ["HYGothic-Medium"])
        res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        self.assertEqual((res.get("counts") or {}).get("mobile"), 1, res.get("message"))


if __name__ == "__main__":
    unittest.main()


class HwpxSample(unittest.TestCase):
    """한글에서 열리는 HWPX 시료 (시료 3판). 예전 최소 구성 파일은 한글에서 '파일이 손상되었습니다'였다."""

    def _make(self, doc):
        import tempfile
        import zipfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "t.hwpx")
        mb.w_hwpx(p, doc)
        return zipfile.ZipFile(p)

    def test_has_hancom_parts_and_valid_xml(self):
        import xml.dom.minidom as M
        for doc in (mb.Doc("합성 문서", "txt", False, [("연락처 010-2345-6789 & <메모>", [])], 1),
                    mb.Doc("합성 표", "csv", False, [("이름|휴대전화", []), ("가&나|010-3456-7890", [])], 1)):
            z = self._make(doc)
            names = [i.filename for i in z.infolist()]
            self.assertEqual(names[0], "mimetype")
            self.assertEqual(z.infolist()[0].compress_type, 0, "mimetype 은 압축하지 않아야 함")
            for need in ("version.xml", "Contents/header.xml", "Contents/section0.xml", "Contents/content.hpf",
                         "META-INF/container.xml", "settings.xml"):
                self.assertIn(need, names)
            for n in names:
                if n.endswith((".xml", ".hpf", ".rdf")):
                    M.parseString(z.read(n))
            sec = z.read("Contents/section0.xml").decode("utf-8")
            self.assertIn("<hp:secPr", sec)
            self.assertNotIn("{BODY}", sec)
            self.assertNotIn("{TITLE}", z.read("Contents/content.hpf").decode("utf-8"))

    def test_pi_scan_reads_text_and_table(self):
        from pii.extractors import iter_segments
        doc = mb.Doc("합성 표", "csv", False, [("이름|휴대전화", []), ("가나|010-3456-7890", [])], 1)
        z = self._make(doc)
        segs = [s.text for s in iter_segments(z.filename, {})]
        self.assertIn("010-3456-7890", segs)
