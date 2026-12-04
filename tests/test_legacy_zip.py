"""구형 오피스(.doc·.ppt, D-49)와 압축 안의 파일 검사(D-50) 시험. 모두 합성(가짜) 자료."""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii.extractors import CannotScan, iter_segments  # noqa: E402
from pii.scanner import Scanner, scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "legacy")
SAMPLES = os.path.join(ROOT, "tests", "samples")


def summary(r):
    """(항목, 위치) — 앞의 '약 N쪽, '·'N쪽, ' 과 뒤의 ', N~M번째 글자' 는 떼고 비교 (쪽은 따로 시험)."""
    import re as _re
    out = []
    for x in r["findings"]:
        loc = _re.sub(r"(^|› )(약 )?\d+쪽, ", r"\1", x["location"])
        out.append((x["type_id"], loc.split(",")[0]))
    return sorted(out)


class LegacyOffice(unittest.TestCase):
    def test_doc_same_as_docx(self):
        doc = scan_file(os.path.join(FIX, "입사지원서_구형.doc"), defaults())
        self.assertEqual(doc["status"], "detected")
        self.assertEqual(doc["format"], "워드(구형)")
        self.assertEqual(doc["counts"], {"name": 3, "rrn": 1, "mobile": 3, "email": 2})
        self.assertIn(("name", "표 1의 2행 1열"), summary(doc))           # 표 열 제목('성명')으로 이름 검출
        self.assertIn(("mobile", "4번째 문단"), summary(doc))
        self.assertTrue(all(x["location"].startswith("약 ") for x in doc["findings"]))     # .doc 은 늘 '약 N쪽' (D-55)
        src = os.path.join(SAMPLES, "04_입사지원서.docx")
        if os.path.exists(src):
            self.assertEqual(summary(doc), summary(scan_file(src, defaults())))

    def test_ppt_same_as_pptx(self):
        ppt = scan_file(os.path.join(FIX, "사업설명_구형.ppt"), defaults())
        self.assertEqual(ppt["counts"], {"mobile": 1, "email": 1, "rrn": 1})
        self.assertIn(("rrn", "슬라이드 2 노트"), summary(ppt))            # 노트도 올바른 슬라이드 번호로
        src = os.path.join(SAMPLES, "05_사업설명.pptx")
        if os.path.exists(src):
            self.assertEqual(summary(ppt), summary(scan_file(src, defaults())))

    def test_not_ole_or_encrypted(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "x.doc")
            with open(p, "wb") as fh:
                fh.write(b"not an ole file at all" * 20)
            r = scan_file(p, defaults())
            # 글자 파일인 .doc: 내용으로 판별해 글자 파일로 검사하고 '확장자 변조'로 표시 (D-149 — 전에는 '검사 못함')
            self.assertEqual(r["status"], "clean")
            self.assertEqual(r["spoof"]["real"], ".txt")
            with open(p, "wb") as fh:
                fh.write(os.urandom(4000))                                # 무작위(암호문 모양)는 그대로 DRM·형식 다름
            r = scan_file(p, defaults())
            self.assertEqual(r["status"], "cannot")
            self.assertTrue(r["protected"])
            from pii.extractors.legacy import doc_text
            word = bytearray(0x400)
            word[0:2] = (0xA5EC).to_bytes(2, "little")
            word[0x0A:0x0C] = (0x0100).to_bytes(2, "little")             # fEncrypted
            with self.assertRaises(CannotScan) as cm:
                doc_text(bytes(word), b"")
            self.assertIn("암호", str(cm.exception))
        finally:
            shutil.rmtree(d)


def cp949_zip(path, name, data):
    """UTF-8 표시 없이 CP949 이름으로 저장된 zip (Windows 기본 압축과 같은 모양) — 같은 길이의 ASCII 이름으로 쓴 뒤 바꿔 넣음."""
    raw = name.encode("cp949")
    ph = "A" * len(raw)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(ph, data)
    with open(path, "rb") as fh:
        b = fh.read()
    with open(path, "wb") as fh:
        fh.write(b.replace(ph.encode(), raw))


class ZipContents(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.before = set(os.listdir(tempfile.gettempdir()))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, n):
        return os.path.join(self.d, n)

    def test_members_nested_and_skips(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z2:
            z2.writestr("속/메모.txt", "비상 연락처 010-3333-4444\n")
        with zipfile.ZipFile(self.p("보관.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("명단.csv", "성명,연락처\n홍길동,010-5234-5678\n")
            z.write(os.path.join(FIX, "입사지원서_구형.doc"), "문서/지원서.doc")
            z.writestr("사진.png", b"\x89PNG" + b"0" * 20)
            z.writestr("영상.mp4", b"0" * 20)
            z.writestr("안쪽.zip", inner.getvalue())
        s = defaults()
        s["file_groups"] = ["text", "csv", "word", "zip"]                  # 이미지는 끔
        r = scan_file(self.p("보관.zip"), s)
        self.assertEqual(r["status"], "detected")
        locs = summary(r)
        self.assertIn(("mobile", "명단.csv › 2행"), locs)
        self.assertIn(("rrn", "문서/지원서.doc › 3번째 문단"), locs)
        self.assertIn(("mobile", "안쪽.zip › 속/메모.txt › 1번째 줄"), locs)   # 압축 안의 압축
        skipped = {x["name"]: x["reason"] for x in r["zip_skipped"]}
        self.assertIn("끈 형식", skipped["사진.png"])
        self.assertIn("끈 형식", skipped["영상.mp4"])              # 이 시험은 동영상 형식을 꺼 둠
        # 임시로 꺼낸 파일이 남지 않음
        left = [n for n in set(os.listdir(tempfile.gettempdir())) - self.before if n.startswith("piscan_")]
        self.assertEqual(left, [])

    def test_cp949_name(self):
        cp949_zip(self.p("한글이름.zip"), "직원명단.txt", "연락처 010-2345-6789\n".encode("utf-8"))
        r = scan_file(self.p("한글이름.zip"), defaults())
        self.assertEqual(summary(r), [("mobile", "직원명단.txt › 1번째 줄")])

    def test_encrypted_and_bomb(self):
        import pyzipper
        with pyzipper.AESZipFile(self.p("암호.zip"), "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as z:
            z.setpassword(b"Secret#2026")
            z.writestr("a.txt", "연락처 010-5234-5678")
        r = scan_file(self.p("암호.zip"), defaults())
        self.assertEqual(r["status"], "cannot")
        self.assertIn("암호가 걸린 압축 파일", r["message"])
        with zipfile.ZipFile(self.p("폭탄.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("큰.txt", b"0" * (60 * 1024 * 1024))                # 60MB → 수십 KB 로 압축
            z.writestr("보통.txt", "연락처 010-5234-5678\n")
        r = scan_file(self.p("폭탄.zip"), defaults())
        self.assertIn("압축 폭탄", r["message"])
        self.assertEqual(r["counts"], {"mobile": 1})

    def test_reveal_inside_zip(self):
        appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = appdata
        try:
            with zipfile.ZipFile(self.p("z.zip"), "w") as z:
                z.writestr("a/메모.txt", "안내\n연락처 010-2345-6789 문의\n")
            sc = Scanner()
            s = defaults()
            s["workers"] = 1
            sc.start([self.d], s)
            sc.wait()
            f = next(x for x in sc.files if x["name"] == "z.zip")
            r = sc.reveal(f["index"], 0)
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(r["value"], "010-2345-6789")
        finally:
            shutil.rmtree(appdata, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
