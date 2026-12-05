"""탐지기 견고성 점검 — 여러 문자권 숫자·구분자·문맥 낱말을 섞은 무작위 줄에서 오류가 나지 않는지 (D-162·D-166).

    python tools/qa/robust.py [줄 수(기본 60000)] [씨앗값(기본 5)]

오류가 하나라도 나면 종료 코드 1. 값은 모두 무작위로 만든 것이라 개인정보가 아니다.
"""
import collections
import os
import random
import sys
import tempfile

os.environ.setdefault("APPDATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402

ZEROS = (0x30, 0x0660, 0x06F0, 0x0966, 0x0E50, 0xFF10, 0x1D7CE, 0x1946)
SEPS = list("-.:/ @_()+,") + ["  ", "\t", "－", "．", "—", "·", "​", "−"]
WORDS = ["주민", "IP", "계좌", "카드", "전화", "여권", "면허", "주문번호", "사용자", "서버", "created_at", "https://a.b/",
         "photo-", "외국인", "법인등록번호", "로트", "+82", "(010)", "좌표", "MAC", "생년월일", "example.com", "user",
         "이름은", "저는", "입니다", "국민", "농협으로", "차량", "이전에 출생한"]


def run(n: int = 60000, seed: int = 5) -> collections.Counter:
    det = Detector(enabled=ALL_TYPES)
    r = random.Random(seed)
    err = collections.Counter()
    for _ in range(n):
        z = r.choice(ZEROS)
        s = ""
        for _ in range(r.randint(1, 8)):
            k = r.random()
            if k < 0.5:
                s += "".join(chr(z + r.randint(0, 9)) for _ in range(r.randint(1, 7)))
            elif k < 0.8:
                s += r.choice(SEPS)
            else:
                s += r.choice(WORDS)
        try:
            det.scan(s)
        except Exception as e:  # noqa: BLE001 — 어떤 오류든 세어 보고
            err[type(e).__name__] += 1
    return err


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    e = run(n, seed)
    print(f"무작위 {n}줄(씨앗 {seed}) 오류: {dict(e) or '없음'}")
    sys.exit(1 if e else 0)
