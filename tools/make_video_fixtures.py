"""동영상 검사(D-51) 시험 파일 만들기 — 모두 가짜(합성) 값. ffmpeg 명령이 있는 개발 PC 에서 한 번 만들어 저장소에 넣는다.

    python tools/make_video_fixtures.py

만드는 것 (tests/fixtures/video):
- 교육영상.mp4 : 화면 3장(같은 화면 2번 포함, 각 4초) + 내장 자막(mov_text) + 부가 정보(제목·만든 사람·설명·촬영 위치)
- 회의녹화.mkv : 화면 1장 + 내장 자막(SubRip)
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tests", "fixtures", "video")
FONT = next(p for p in ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "C:/Windows/Fonts/malgun.ttf") if os.path.exists(p))


def slide(path, lines):
    img = Image.new("RGB", (1280, 720), "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 46)
    for i, t in enumerate(lines):
        d.text((80, 120 + i * 90), t, fill="black", font=f)
    img.save(path)


def run(args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y"] + args, check=True)


def main():
    os.makedirs(OUT, exist_ok=True)
    tmp = tempfile.mkdtemp()
    s1 = os.path.join(tmp, "s1.png")
    s2 = os.path.join(tmp, "s2.png")
    slide(s1, ["회의 참석자 명단", "성명: 홍길동", "연락처 010-2345-6789"])
    slide(s2, ["문의처 안내", "이메일 gildong.hong@example.com"])
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w", encoding="utf-8") as fh:              # s1 → s1(같은 화면) → s2, 각 4초
        for p in (s1, s1, s2):
            fh.write(f"file '{p}'\nduration 4\n")
        fh.write(f"file '{s2}'\n")
    srt = os.path.join(tmp, "a.srt")
    with open(srt, "w", encoding="utf-8") as fh:
        fh.write("1\n00:00:02,000 --> 00:00:05,000\n강사 연락처 010-4567-8901\n\n2\n00:00:07,000 --> 00:00:09,000\n질문은 게시판에 남겨 주세요\n")
    run(["-f", "concat", "-safe", "0", "-i", lst, "-i", srt, "-map", "0:v", "-map", "1:s",
         "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "10",
         "-c:s", "mov_text", "-metadata:s:s:0", "language=kor",
         "-metadata", "title=신규 직원 교육", "-metadata", "artist=김민지", "-metadata", "comment=담당자 연락처 010-3456-7890",
         "-metadata", "location=+37.5665+126.9780/", "-movflags", "+use_metadata_tags",
         os.path.join(OUT, "교육영상.mp4")])
    run(["-loop", "1", "-t", "6", "-i", s2, "-i", srt, "-map", "0:v", "-map", "1:s",
         "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "5",
         "-c:s", "srt", os.path.join(OUT, "회의녹화.mkv")])
    for n in sorted(os.listdir(OUT)):
        print(n, os.path.getsize(os.path.join(OUT, n)))


if __name__ == "__main__":
    sys.exit(main())
