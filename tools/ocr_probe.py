"""글자 인식 결과 확인용 (리눅스 CI 진단, 2026-12-04 외부 검토 3번).

합성 시료 그림을 엔진이 어떻게 읽었는지, 흔한 오인식 보정과 '다시 읽기'로 어떻게 바뀌었는지 줄마다 보여 준다.
**합성(지어낸) 시료에만 쓴다** — 실제 개인정보가 든 그림에 쓰면 원래 값이 화면·기록에 남는다.

    python tools/ocr_probe.py tests/samples/08_신청서_스캔.png
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(paths):
    from PIL import Image

    from pii.extractors import binary
    from pii.settings import defaults
    st = defaults()
    cmd = binary.tesseract_cmd(st)
    print("엔진", cmd, binary.engine_info(cmd))
    for p in paths:
        img = Image.open(p)
        orig = binary._reread
        seen = {}

        def spy(im, lines, t, limit):
            seen["before"] = [str(x) for x in lines]
            return orig(im, lines, t, limit)
        binary._reread = spy
        try:
            out = binary.ocr_lines(img, st)
        finally:
            binary._reread = orig
        print("==", os.path.basename(p))
        before = seen.get("before", [str(x) for x in out])
        for i, ln in enumerate(out):
            b = before[i] if i < len(before) else ""
            mark = "" if b == str(ln) else f"   ← 다시 읽기 전: {b}"
            fx = [f[2] for f in getattr(ln, "fixes", [])]
            print(f"{i + 1:>3}: {ln}{mark}" + (f"   [보정: {', '.join(fx)}]" if fx else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
