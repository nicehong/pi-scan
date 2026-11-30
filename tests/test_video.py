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
        finally:
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(appdata, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
