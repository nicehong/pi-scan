"""파일을 읽다가 멈춰도 그때까지 찾은 것은 버리지 않고 '일부만 검사'로 남긴다 (D-265). 값은 모두 합성."""
from __future__ import annotations

import errno
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pii import exporter, partscan, scanner as SC, settings as ST  # noqa: E402
from pii.extractors import EXTRACTORS, CannotScan  # noqa: E402
from pii.extractors import binary  # noqa: E402
from pii.extractors.base import OcrTimeout, Segment, open_rb  # noqa: E402
from test_loose13 import person  # noqa: E402
try:
    from pii import review as R                      # 0.6.0 화면
except ImportError:
    R = None

ROWS = [f"담당 박서연 주민등록번호 {a}-{b} 휴대전화 010-5234-56{i:02d}" for i, (a, b) in enumerate(person(4), 11)]
BROKEN = "문서 내용(XML)이 손상됨"


def stops(texts, err, seen=None):
    """글을 차례로 넘기다가 오류를 내는 가짜 파일"""
    def read(path, settings):
        for i, t in enumerate(texts, 1):
            yield Segment(f"{i}번째 줄", t, i, "줄")
        if seen is not None:
            seen.append(1)
        raise err
    return mock.patch.object(SC, "iter_segments", read)


class HalfwayTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def scan(self, path, **k):
        r = SC.scan_file(path, dict(ST.normalize({}), _exceptions={"key": "11" * 32}, **k))
        self.assertEqual(r["total"], sum(r["counts"].values()))
        if "_part" not in r:
            self.assertEqual(len(r["findings"]), r["total"], "건수와 줄 수가 다름")
        return r

    def text(self, name="명단.txt"):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("안내\n")
        return p

    def slides(self, *texts):
        """슬라이드마다 글상자 하나인 파워포인트. None 이면 깨진 슬라이드"""
        p = os.path.join(self.dir, "발표.pptx")
        ns = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        with zipfile.ZipFile(p, "w") as z:
            for i, t in enumerate(texts, 1):
                xml = f"<p:sld {ns}><p:sp><a:p><a:r><a:t>{t or '안내'}</a:t></a:r></a:p></p:sp></p:sld>"
                z.writestr(f"ppt/slides/slide{i}.xml", xml if t is not None else xml[:-20])
        return p

    def test_broken_slide(self):
        whole, half = self.scan(self.slides(*ROWS[:2])), self.scan(self.slides(*ROWS[:2], None, ROWS[2]))
        self.assertGreater(whole["total"], 3)
        self.assertEqual((half["status"], half["counts"], half["grade_counts"]), (whole["status"], whole["counts"], whole["grade_counts"]))
        self.assertEqual([x["location"] for x in half["findings"]], [x["location"] for x in whole["findings"]])
        self.assertEqual(half["partial"], {"reason": "stop", "why": BROKEN})
        self.assertIn("끝까지 읽지 못함", half["message"])
        self.assertIn(BROKEN, half["message"])
        self.assertNotIn("partial", whole)

    def test_nothing_found_is_not_read(self):
        """찾은 것이 없으면 지금처럼 '검사 못함' — '개인정보 없음'으로 보이지 않게"""
        r = self.scan(self.slides("안내", None))
        self.assertEqual((r["status"], r["message"], r["total"], "partial" in r), ("cannot", BROKEN, 0, False))

    def test_every_kind_of_error(self):
        p = self.text()
        for err, why in ((CannotScan("동영상을 끝까지 읽지 못함 (EOFError)"), "동영상을 끝까지 읽지 못함"), (EOFError(), "손상되었거나"), (MemoryError(), "메모리가 부족"),
                         (PermissionError(), "접근 권한"), (OSError(errno.ENOSPC, "꽉 참"), "공간")):
            with self.subTest(why):
                with stops(ROWS, err):
                    r = self.scan(p)
                self.assertEqual((r["status"], r["partial"]["reason"], r["counts"]["rrn"]), ("detected", "stop", 4))
                self.assertIn(why, r["partial"]["why"])
                self.assertIn(why, r["message"])
                with stops(["안내", "공지"], err):
                    r = self.scan(p)
                self.assertEqual((r["status"], r["total"]), ("cannot", 0))
                self.assertIn(why, r["message"])

    def test_error_while_looking(self):
        """줄을 읽은 뒤 개인정보를 찾다가 난 오류도 같다"""
        real = SC.Detector.scan

        def bad(det, text, *a, **k):
            if text == "공지":
                raise ValueError("시험")
            return real(det, text, *a, **k)
        with mock.patch.object(SC.Detector, "scan", bad), stops(ROWS + ["공지"] + ROWS[:1], EOFError()):
            r = self.scan(self.text())
        self.assertEqual((r["status"], r["counts"]["rrn"], r["partial"]["reason"], r["error_type"]), ("detected", 4, "stop", "ValueError"))

    def test_table_and_pii_file(self):
        """표 형식이면 개인정보파일인지도 읽은 데까지로 정한다"""
        p = self.text("명단.csv")
        with stops([f"박서연 {a}-{b}" for a, b in person(12)], EOFError()):
            r = self.scan(p)
        self.assertEqual((r["is_pii_file"], r["counts"]["rrn"]), (True, 12))

    def test_photo_without_ocr(self):
        """그림의 부가 정보에서 찾은 것이 글자 인식을 못 했다고 사라지지 않게"""
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo
        p, info = os.path.join(self.dir, "사진.png"), PngInfo()
        info.add_text("Author", "담당자 박서연 010-5234-5611")
        Image.new("RGB", (40, 40), "white").save(p, pnginfo=info)
        with mock.patch.object(binary, "ocr_lines", side_effect=CannotScan("글자 인식 프로그램 없음 (PI-Scan을 다시 설치해 주세요)")):
            r = self.scan(p)
        self.assertEqual((r["counts"].get("mobile"), r["partial"]["reason"]), (1, "stop"))
        self.assertIn("글자 인식 프로그램 없음", r["message"])

        def late(img, settings):
            settings["_ocr_stats"]["timeouts"] = 1
            raise OcrTimeout("글자 인식 응답 없음 (120초 넘게 끝나지 않음)")
        with mock.patch.object(binary, "ocr_lines", late):
            r = self.scan(p)
        self.assertEqual((r["counts"].get("mobile"), r["partial"]), (1, {"reason": "ocr_timeout", "count": 1}))      # 글자 인식이 대답하지 않은 것은 그 까닭으로

    def test_split_file(self):
        """큰 파일을 나눠 읽을 때도 나누지 않은 것과 같다 — 어떤 부분에서는 나온 것이 없어도"""
        p = self.text()
        texts = ["안내"] * 6 + ROWS + ["공지"] * 5
        for err in (CannotScan(BROKEN), EOFError()):
            with stops(texts, err):
                whole = self.scan(p)
                parts = [self.scan(p, _seg_blocks=(i, 3, 2)) for i in range(3)]
            r = partscan.merge(parts, ST.normalize({}), 0.1, "blocks")
            for k in ("status", "message", "counts", "grade_counts", "total", "partial", "max_risk", "error_type"):
                self.assertEqual(r.get(k), whole.get(k), k)
            self.assertEqual([x["location"] for x in r["findings"]], [x["location"] for x in whole["findings"]])
            with stops(["안내"] * 9, err):
                r = partscan.merge([self.scan(p, _seg_blocks=(i, 3, 2)) for i in range(3)], ST.normalize({}), 0.1, "blocks")
            self.assertEqual((r["status"], sum(r["counts"].values()), r["findings"]), ("cannot", 0, []))

    def test_split_archive_out_of_memory(self):
        """압축을 나눠 읽다가 모든 부분이 첫 파일에서 메모리가 모자라도, 그 파일에서 이미 찾은 것은 남는다"""
        p = os.path.join(self.dir, "a.zip")
        with zipfile.ZipFile(p, "w") as z:
            for i, t in enumerate(ROWS[:2]):
                z.writestr(f"{i}.txt", t)

        def short(path, settings):
            with open_rb(path) as fh:
                yield Segment("1번째 줄", fh.read().decode("utf-8"), 1, "줄")
            raise MemoryError()
        with mock.patch.dict(EXTRACTORS, {".txt": short}):
            whole = self.scan(p)
            r = partscan.merge([self.scan(p, _zip_members={i}) for i in range(2)], ST.normalize({}), 0.1)
        self.assertEqual((whole["status"], whole["counts"]["rrn"], whole["partial"]["reason"]), ("detected", 1, "stop"))
        self.assertEqual((r["status"], r["counts"].get("rrn"), len(r["findings"]), r["partial"]), ("detected", 2, r["total"], whole["partial"]))

    def test_split_video_tells_where_it_stopped(self):
        """동영상을 나눠 읽어도 '글자 인식 상한에 닿음'이 사라지지 않는다"""
        p = self.text("회의.mp4")

        def video(path, settings):
            k, n = settings.get("_video_part") or (0, 1)
            for i, t in enumerate(ROWS):
                if i % n == k:
                    seg = Segment(f"화면 00:00:{i:02d}", t, 1, "줄")
                    seg.order = i * 10000 + 1
                    yield seg
            settings["_video_stats"].update(stopped_at=600.0, cap="10장")
        with mock.patch.object(SC, "iter_segments", video):
            whole = self.scan(p, video_adaptive=False)
            r = partscan.merge([self.scan(p, _video_part=(i, 2)) for i in range(2)], ST.normalize({}), 0.1, "video")
        self.assertEqual(whole["partial"]["reason"], "video_ocr_cap")
        for k in ("status", "message", "counts", "partial"):
            self.assertEqual(r.get(k), whole.get(k), k)

    def test_only_the_stopped_part_is_read_again(self):
        """나눠 검사한 압축·PDF: 다음 검사 때 멈췄던 부분만 다시 읽는다"""
        p = self.text()
        with stops(ROWS[:1], EOFError()):
            bad = self.scan(p, _pdf_pages={1})
        with stops([], EOFError()):
            worse = self.scan(p, _pdf_pages={2})
        with mock.patch.object(SC, "iter_segments", lambda path, s: iter([Segment("1번째 줄", ROWS[1], 1, "줄")])):
            good = self.scan(p, _pdf_pages={0})
        self.assertEqual(worse["status"], "cannot")
        r = partscan.finish_group({"members": [{"_pdf_pages": {i}} for i in range(3)], "results": {0: good, 1: bad, 2: worse}}, ST.normalize({}), 0.1)
        self.assertEqual((r["counts"]["rrn"], r["partial"]["reason"]), (2, "stop"))
        members, kept = partscan.gap_plan(r)
        self.assertEqual((len(members), sorted(kept)), (3, [0]))
        self.assertIn("mtime_ns", r)
        worse["size"] += 1                                                   # 나눠 읽는 사이에 바뀐 파일은 '검사한 그 파일'이 아니다 (D-228)
        self.assertNotIn("mtime_ns", partscan.merge([good, bad, worse], ST.normalize({}), 0.1, "pdf"))

    def test_read_again_next_time(self):
        p, n = self.text(), []
        with stops(ROWS, EOFError(), n):
            a = SC.Scanner()
            a.start([self.dir], dict(ST.normalize({}), workers=1))
            a.wait(60)
            b = SC.Scanner()
            b.start([self.dir], dict(ST.normalize({}), workers=1, reuse_unchanged=True), previous={"files": a.files, "fingerprint": SC.fingerprint(a.options)})
            b.wait(60)
        self.assertEqual((len(n), b.files[0].get("reused"), b.files[0]["path"]), (2, None, p))
        self.assertEqual(b.summary()["files_partial"], 1)

    def test_told_in_results(self):
        with stops(ROWS, CannotScan(BROKEN)):
            r = self.scan(self.text())
        rows = list(exporter.unread_rows(mock.Mock(files=[r])))
        self.assertEqual([x[2] for x in rows], ["일부만 검사"])
        self.assertIn("끝까지 읽지 못함", rows[0][3])
        self.assertIn(BROKEN, rows[0][3])
        if R:
            self.assertEqual(R.place(r), "todo")
            why, more, how = R.half_read(r["partial"])
            self.assertIn("끝까지", why)
            self.assertIn(BROKEN, more)
            self.assertIn("확인해 주세요", how)


if __name__ == "__main__":
    unittest.main()
