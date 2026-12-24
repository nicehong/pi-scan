"""압축·메일 안의 파일은 디스크에 풀지 않고 메모리에서 읽음, 읽지 못한 안의 파일은 결과 파일에도 적음 (D-219),
줄로 풀린 PDF 의 '(예시)' 표 (D-220). 값은 모두 합성."""
import csv
import io
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import exporter, extractors, settings as cfg, tempfiles  # noqa: E402
from pii.extractors import archive  # noqa: E402
from pii.scanner import scan_file  # noqa: E402

PHONES = [f"010-{5000 + i}-{1234 + i * 7}" for i in range(12)]


def pdf_bytes():
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    k = canvas.Canvas(b)
    for p in PHONES:
        k.drawString(50, 800, "Tel " + p)
        k.showPage()
    k.save()
    return b.getvalue()


def xlsx_bytes():
    from openpyxl import Workbook
    wb = Workbook()
    for p in ["휴대전화"] + PHONES:
        wb.active.append([p])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def docx_bytes():
    from docx import Document
    d = Document()
    for p in PHONES:
        d.add_paragraph("휴대전화 " + p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


class InnerMemory(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        self.opts = dict(cfg.normalize(cfg.defaults()), ocr_enabled=False)
        txt = "\n".join("휴대전화 " + p for p in PHONES)
        self.files = {"a.pdf": pdf_bytes(), "b.xlsx": xlsx_bytes(), "c.docx": docx_bytes(), "d.txt": txt.encode("cp949"),
                      "e.csv": ("휴대전화\n" + "\n".join(PHONES)).encode("utf-8"),
                      "변조.dat": pdf_bytes()}                  # 내용으로 형식을 알아낸 파일도 메모리에서

    def path(self, name):
        return os.path.join(self.d, name)

    def containers(self):
        z = self.path("a.zip")
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as q:
            for n, b in self.files.items():
                q.writestr(n, b)
        with zipfile.ZipFile(z, "w") as q:
            for n, b in self.files.items():
                q.writestr(n, b)
            q.writestr("안쪽.zip", inner.getvalue())
        t = self.path("a.tar")
        with tarfile.open(t, "w") as q:
            for n, b in self.files.items():
                i = tarfile.TarInfo(n)
                i.size = len(b)
                q.addfile(i, io.BytesIO(b))
        m = EmailMessage()
        m["Subject"] = "x"
        m.set_content("본문")
        for n, b in self.files.items():
            m.add_attachment(b, maintype="application", subtype="octet-stream", filename=n)
        e = self.path("a.eml")
        with open(e, "wb") as fh:
            fh.write(bytes(m))
        return {z: 2, t: 1, e: 1}

    def test_nothing_left_on_disk_while_reading(self):
        """읽는 동안 임시 폴더에 안의 파일이 없어야 함 — 보안 프로그램이 도중에 암호화할 것이 없음 (사용자 제보 2026-12-24)."""
        dirs, seen = [], []
        real_make = tempfiles.make_dir

        def make():
            dirs.append(real_make())
            return dirs[-1]

        def watch(fn):
            def run(path, s):
                for seg in fn(path, s):
                    for d in dirs:
                        if os.path.isdir(d):
                            seen.extend(n for n in os.listdir(d) if n != tempfiles.OWNER)
                    yield seg
            return run
        for p, times in self.containers().items():
            with mock.patch.object(tempfiles, "make_dir", make), \
                    mock.patch.dict(extractors.EXTRACTORS, {e: watch(extractors.EXTRACTORS[e])
                                                            for e in (".pdf", ".xlsx", ".docx", ".txt", ".csv")}):
                r = scan_file(p, self.opts)
            self.assertEqual(r["counts"].get("mobile"), len(PHONES) * len(self.files) * times, (p, r["message"]))
        self.assertTrue(dirs)
        self.assertEqual(seen, [])

    def test_same_result_as_from_disk(self):
        for p in self.containers():
            mem = scan_file(p, self.opts)
            with mock.patch.object(archive, "MEMORY_MAX", -1):          # 전처럼 임시 폴더에 풀어 읽기
                disk = scan_file(p, self.opts)
            for r in (mem, disk):
                r.pop("elapsed")
            self.assertEqual(mem, disk, p)

    def test_seven_zip_member_moved_to_memory(self):
        p = self.path("x.bin")
        with open(p, "wb") as fh:
            fh.write(b"abc")
        got = archive.to_memory(p, ".txt")
        self.assertEqual(got.data, b"abc")
        self.assertFalse(os.path.exists(p))
        with open(p, "wb") as fh:
            fh.write(b"abc")
        self.assertIs(archive.to_memory(p, ".7z"), p)
        self.assertTrue(os.path.exists(p))

    def test_exports_list_unreadable_inner_files(self):
        z = self.path("a.zip")
        with zipfile.ZipFile(z, "w") as q:
            q.writestr("좋음.txt", "휴대전화 " + PHONES[0])
            q.writestr("=깨짐.pdf", b"%PDF-1.4 broken")
        r = scan_file(z, self.opts)
        self.assertEqual([x["name"] for x in r["zip_skipped"]], ["=깨짐.pdf"])
        sc = SimpleNamespace(files=[dict(r, index=0)], _value_index=lambda: {}, _gkey=lambda x: None,
                             value_files=lambda v, k: {})
        out = self.path("r.csv")
        exporter.export_csv(sc, out)
        with open(out, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([x["항목"] for x in rows], ["휴대전화번호", "검사하지 못함"])
        self.assertEqual((rows[1]["번호"], rows[1]["파일"], rows[1]["위치"]), ("2", z, "'=깨짐.pdf"))   # 수식 방어 포함
        self.assertTrue(rows[1]["근거"])
        self.assertEqual(rows[1]["가린 값"], "")


class ExampleTableLines(unittest.TestCase):
    ROWS = ["신사임당 010-1234-5678 여 1974.10.1. 3", "권율 010-2345-6789 남 1990.3.26. 2", "유관순 010-3456-4321 여 1969.5.28. 1",
            "이순신 010-4567-9876 남 1993.11.3. 2", "안중근 010-6789-0123 남 1988.7.16. 3", "류성룡 010-7890-1234 남 1994.2.3. 2"]
    HEAD = "성명 전화번호 성별 생년월일 보험가입건수"

    def n(self, *lines):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            r = scan_file(p, dict(cfg.normalize(cfg.defaults())))
        return r["counts"].get("mobile", 0) + r["counts"].get("name", 0)

    def test_rows_after_example_title(self):
        t = "< (예시) 원본 정보 >"
        self.assertGreaterEqual(self.n(self.HEAD, *self.ROWS), 6)
        self.assertEqual(self.n(t, self.HEAD, *self.ROWS), 0)
        self.assertEqual(self.n(t, *self.HEAD.split(), *self.ROWS), 0)                # 열 제목이 칸마다 한 줄

    def test_side_notes_between_rows(self):
        """표 옆 설명이 행 사이에 끼거나 행 앞뒤에 붙어 나와도 같은 표로 봄 (D-223) — 공개 안내서 PDF 에서 실제로 나오는 줄 모양."""
        t = "< (예시) 익명처리된 정보 >"
        body = ["성명 전화번호 성별 나이 보험 가입", "건수", "권율 02-2345-6789 D 20대 2 }", "동질집합", "(k=3)", "이순신 010-4567-9876 D 20대 2",
                "류성룡 010-7890-1234 D 20대 2", "안중근 010-6789-0123 D 30대 3 }", "동질집합", "(k=3) 이황 010-8901-2345 D 30대 5", "이이 010-9012-3456 D 30대 2",
                "신사임당 010-1234-5678 C 40대 3 }", "동질집합", "(k=3) 유관순 010-3456-4321 C 40대 1", "선덕여왕 010-5678-9012 C 40대 3", "... ... ..."]
        self.assertEqual(self.n("❷ 익명정보", t, *body, " ㅇ 식별자(성명, 전화번호)는 삭제"), 0)
        self.assertGreaterEqual(self.n("❷ 익명정보", *body), 7)                             # 예시 제목이 없으면 그대로 찾음

    def test_title_joined_to_last_row(self):
        """앞 표의 끝줄과 다음 표의 제목이 한 줄로 붙어 나온 경우 (공개 보도자료 PDF)."""
        self.assertEqual(self.n("< (예시) 원본 정보 >", self.HEAD, *self.ROWS, "... ... ... ... ... < (예시) 가명처리된 정보 >",
                                "ID 성명 전화번호 성별 출생년도 보험가입건수", *("9A00F1155584BA5 " + r for r in self.ROWS)), 0)

    def test_real_rows_are_kept(self):
        t = "< (예시) 원본 정보 >"
        real = ["담당 010-5111-2223", "담당 010-5111-2224"]
        self.assertEqual(self.n(t, self.HEAD, *self.ROWS, "신청 현황", *real), 2)       # 표가 끝난 뒤
        self.assertEqual(self.n(t, "다음은 신청자를 정리한 내용입니다.", "가", "나", *real), 2)
        for h in ("비상 연락망", "총무과", "1반"):                                     # 칸이 적은 표는 토막글 뒤로 잇지 않음 (D-223)
            self.assertEqual(self.n("< (예시) 연락망 >", "성명 전화번호", "권율 010-4567-9876", "이황 010-7890-1234", h, *real), 2, h)
        for h in ("참석자", "총무과", "1반", "2026년"):                                   # 새 묶음을 알리는 말 — 행 모양이 같아도 잇지 않음
            self.assertEqual(self.n(t, self.HEAD, *self.ROWS, h, "김가상 010-5111-2223 여 1974.10.1. 3"), 2, h)
        many = [f"담당 010-5111-{2201 + i}" for i in range(40)]
        self.assertGreaterEqual(self.n(t, self.HEAD, *many), 10)                      # 30행이 넘으면 다시 검사


if __name__ == "__main__":
    unittest.main()
