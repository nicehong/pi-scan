"""빠른 시험 — 느린 시험(일부러 긴 영상·대기로 '오래 걸리는 검사'를 흉내 내는 것)을 빼고 돌린다 (2026-12-06 사용자 지시).

    python tests/quick.py                 # 빠른 시험 전부 (약 2분)
    python tests/quick.py test_core test_ocr_fix   # 고친 부분과 관련된 시험 파일만 (몇 초)
    python tests/quick.py --slow          # 느린 시험만 (약 7분)

전체 시험(`python -m unittest discover -s tests -p "test_*.py"`, 약 7분)은 올린 뒤 리눅스 자동 시험이 매번 돌리고,
빌드 전에 한 번 더 돌린다. 시험 순서·방식은 AGENTS.md '시험' 참고.
"""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
# 파일 하나에 30초 넘게 걸리는 시험 (2026-12-06 측정: 85·70·51·39·37초 — 합쳐 전체의 약 70%)
SLOW = {"test_pause", "test_video_adaptive", "test_resume", "test_container_reveal", "test_ocr_timeout", "test_manager_fallback"}


def _flatten(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _flatten(t)
        else:
            yield t


def main(argv):
    only = [a.removesuffix(".py") for a in argv if not a.startswith("-")]
    slow_only = "--slow" in argv
    loader = unittest.TestLoader()
    full = loader.discover(HERE, pattern="test_*.py", top_level_dir=HERE)
    picked = unittest.TestSuite()
    for t in _flatten(full):
        mod = type(t).__module__.split(".")[-1]
        if mod == "unittest.loader" or type(t).__name__ == "_FailedTest":
            picked.addTest(t)                     # 가져오기 실패는 늘 보이게
            continue
        if only:
            if mod in only:
                picked.addTest(t)
        elif slow_only == (mod in SLOW):
            picked.addTest(t)
    t0 = time.time()
    r = unittest.TextTestRunner(verbosity=1).run(picked)
    kind = "지정한 시험" if only else ("느린 시험" if slow_only else "빠른 시험")
    print(f"{kind} {r.testsRun}개, {time.time() - t0:.0f}초 — {'통과' if r.wasSuccessful() else '실패'}")
    return 0 if r.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
