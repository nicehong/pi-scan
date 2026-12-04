"""동영상 검사(D-51) 시험: 부가 정보·내장 자막·화면 속 글자, 간격·상한·끄기, 검출 값 보기. 모두 합성(가짜) 자료."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii.extractors.binary import tesseract_cmd  # noqa: E402
from pii.scanner import Scanner, scan_file  # noqa: E402
from pii.settings import defaults, normalize  # noqa: E402

V = os.path.join(ROOT, "tests", "fixtures", "video")


def has_ocr():
    try:
        return bool(tesseract_cmd(defaults()))
    except Exception:
        return False


def locs(r):
    return sorted((x["type_id"], x["location"]) for x in r["findings"])


class VideoMetaSubs(unittest.TestCase):
    def setUp(self):
        self.s = defaults()
        self.s["video_frames"] = False                   # 글자 인식 없이도 도는 부분

    def test_metadata_and_embedded_subtitles(self):
        r = scan_file(os.path.join(V, "교육영상.mp4"), self.s)
        self.assertEqual(r["status"], "detected")
        L = locs(r)
        self.assertIn(("name", "부가 정보 '만든 사람'"), L)
        self.assertIn(("mobile", "부가 정보 '설명'"), L)
        self.assertIn(("geo", "부가 정보 '촬영 위치'"), L)          # GPS(ISO 6709) → 위도·경도
        self.assertIn(("mobile", "내장 자막 00:00:02 (1번째 줄)"), L)
        self.assertTrue(r["video_scanned"])
        self.assertIn("화면 속 글자는 검사하지 않음", r["message"])

    def test_mkv_subtitles(self):
        r = scan_file(os.path.join(V, "회의녹화.mkv"), self.s)
        self.assertIn(("mobile", "내장 자막 00:00:02 (1번째 줄)"), locs(r))

    def test_all_off_keeps_old_behaviour(self):
        s = dict(self.s, video_meta=False, video_subs=False, video_frames=False)
        r = scan_file(os.path.join(V, "교육영상.mp4"), s)
        self.assertEqual(r["status"], "cannot")
        self.assertTrue(r.get("video"))

    def test_broken_video(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "깨진.mp4")
            with open(p, "wb") as fh:
                fh.write(b"\x00" * 100)
            r = scan_file(p, defaults())
            self.assertEqual(r["status"], "cannot")
            self.assertIn("동영상을 열 수 없음", r["message"])
        finally:
            shutil.rmtree(d)

    def test_settings_normalize(self):
        self.assertEqual(normalize({"video_frame_interval": 7})["video_frame_interval"], 2)   # 고를 수 있는 값만
        self.assertEqual(normalize({"video_frame_interval": "5"})["video_frame_interval"], 5)
        self.assertEqual(normalize({"video_max_frames": 1})["video_max_frames"], 10)
        d = defaults()
        self.assertTrue(d["video_meta"] and d["video_subs"] and d["video_frames"])            # 기본은 모두 켬 (사용자 결정)


class ImageMeta(unittest.TestCase):
    """D-53 사진 부가 정보: EXIF(UTF-8·UTF-16 XP 칸·UserComment·GPS)와 PNG 글자 칸. 모두 합성 값."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_exif_encodings_and_gps(self):
        from PIL import Image
        from pii.extractors.binary import image_meta_lines
        ex = Image.Exif()
        ex[0x013B] = "김민지".encode("utf-8")                                  # UTF-8 (Latin-1 로 잘못 읽힘 → 복원)
        ex[0x9C9D] = "박서준".encode("utf-16-le") + b"\0\0"                      # Windows XPAuthor
        ex[0x8769] = {0x9286: b"UNICODE\0" + "메모 연락처 010-5111-2222".encode("utf-16-le")}
        ex[0x8825] = {1: "S", 2: (33.0, 30.0, 0.0), 3: "W", 4: (70.0, 15.0, 0.0)}   # 남위·서경은 음수
        p = os.path.join(self.d, "a.jpg")
        Image.new("RGB", (40, 20), "white").save(p, exif=ex)
        with Image.open(p) as im:                       # 파일 핸들을 닫아 ResourceWarning 방지
            got = dict((t, n) for n, t in image_meta_lines(im))
        self.assertIn("만든 사람 성명: 김민지", got)
        self.assertIn("만든 사람 성명: 박서준", got)
        self.assertIn("설명: 메모 연락처 010-5111-2222", got)
        self.assertIn("촬영 위치: (GPS 위도·경도) -33.5000, -70.2500", got)

    def test_png_text_and_switch(self):
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo
        pi = PngInfo()
        pi.add_text("Author", "이서연")
        pi.add_text("Comment", "연락처 010-2345-6789")
        p = os.path.join(self.d, "b.png")
        Image.new("RGB", (40, 20), "white").save(p, pnginfo=pi)
        s = dict(defaults(), ocr_enabled=False)                                 # 글자 인식을 꺼도 부가 정보는 검사
        r = scan_file(p, s)
        self.assertEqual(r["counts"], {"name": 1, "mobile": 1})
        r = scan_file(p, dict(s, image_meta=False))                            # 둘 다 끄면 예전처럼 검사 못함
        self.assertEqual(r["status"], "cannot")


@unittest.skipUnless(has_ocr(), "Tesseract 가 없어 화면 글자 인식 시험을 건너뜀")
class VideoFrames(unittest.TestCase):
    def test_frames_dedup_and_ocr(self):
        r = scan_file(os.path.join(V, "교육영상.mp4"), defaults())
        L = locs(r)
        self.assertIn(("mobile", "화면 00:00:00 (3번째 줄)"), L)
        self.assertTrue(any(t == "email" and l.startswith("화면 00:00:08") for t, l in L))
        self.assertIn("바뀐 화면 2장", r["message"])                        # 같은 화면(4~8초)은 건너뜀
        self.assertTrue(all("화면 00:00:04" not in l for _, l in L))

    def test_interval_and_cap(self):
        r = scan_file(os.path.join(V, "교육영상.mp4"), dict(defaults(), video_frame_interval=10))
        self.assertIn("10초 간격", r["message"])
        r = scan_file(os.path.join(V, "교육영상.mp4"), dict(defaults(), video_max_frames=1))
        self.assertIn("상한(1장)", r["message"])
        self.assertTrue(all(not l.startswith("화면 00:00:08") for _, l in locs(r)))

    def test_reveal_in_video(self):
        appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = appdata
        d = tempfile.mkdtemp()
        try:
            shutil.copy(os.path.join(V, "교육영상.mp4"), d)
            sc = Scanner()
            s = defaults()
            s["workers"] = 1
            sc.start([d], s)
            sc.wait()
            f = sc.files[0]
            seq = next(i for i, x in enumerate(f["findings"]) if x["location"].startswith("내장 자막"))
            r = sc.reveal(f["index"], seq)
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(r["value"], "010-4567-8901")
            # 화면 글자·부가 정보 검출도 모두 다시 읽어 보여 줌 — 화면은 그 시각으로 바로 건너뜀 (D-93)
            for i, x in enumerate(f["findings"]):
                if x["location"].startswith("화면"):
                    self.assertGreaterEqual(x.get("zi", -1), 0)       # 화면 시각(밀리초)
                r = sc.reveal(f["index"], i)
                self.assertTrue(r.get("ok"), (x["location"], r))
            # 예전 결과(0.5.17 이전: 동영상 전체에서 이어 센 레코드 번호, zi 없음)도 동작
            from pii.extractors import iter_segments
            glob = {}
            for n, seg in enumerate(iter_segments(f["path"], dict(sc.options)), 1):
                glob[(seg.zidx, seg.record_id, seg.base if hasattr(seg, "base") else "")] = n
            old = dict(f)
            old["findings"] = []
            for x in f["findings"]:
                y = dict(x)
                zi = y.pop("zi", -1)
                key = next(k for k in glob if k[0] == zi and k[1] == y["record_id"] and (zi >= 0 or y["location"].startswith(k[2].split(" ")[0])))
                y["record_id"] = glob[key]
                old["findings"].append(y)
            sc.files[f["index"]] = old
            for i, x in enumerate(old["findings"]):
                if x["location"].startswith("화면"):
                    r = sc.reveal(f["index"], i)
                    self.assertTrue(r.get("ok"), (x["location"], r))
        finally:
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(appdata, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
