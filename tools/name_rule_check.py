"""문장 속 이름 규칙(D-61) 측정 도구.

    python tools/name_rule_check.py 파일·폴더 ...          # 줄 수·후보 수·등급별 수 (가린 값)
    python tools/name_rule_check.py --show 파일·폴더 ...   # 후보 낱말을 그대로 보여 줌 — 개인정보가 없는 글에만 쓰세요

이름이 없는 글(설계서·법령·보도자료 등)에서 나온 후보는 모두 오탐이다. 자주 나오는 오탐 낱말은
pii/detectors.py 의 SENT_STOP 에 보태고 다시 잰다. 실제 개인정보가 든 파일에는 --show 를 쓰지 않는다.
"""
from __future__ import annotations

import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import normalize, sentence_names  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

EXT = {".md", ".txt", ".py", ".js", ".html", ".csv"}


def files(args):
    for a in args:
        if os.path.isdir(a):
            for root, dirs, names in os.walk(a):
                dirs[:] = [d for d in dirs if not d.startswith((".", "__")) and d not in ("node_modules", "dist", "build")]
                for n in sorted(names):
                    if os.path.splitext(n)[1].lower() in EXT:
                        yield os.path.join(root, n)
        elif os.path.isfile(a):
            yield a


def main(argv):
    show = "--show" in argv
    args = [a for a in argv if a != "--show"]
    if not args:
        print(__doc__)
        return 2
    lines = 0
    grades = collections.Counter()
    words = collections.Counter()
    for p in files(args):
        try:
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for line in text.splitlines():
            if not line.strip():
                continue
            lines += 1
            t = normalize(line)
            for s, e, grade, ev, masked in sentence_names(t):
                grades[grade] += 1
                words[(t[s:e] if show else masked, ev[0])] += 1
    print(f"줄 {lines:,}개 · 후보 {sum(grades.values()):,}건 (의심 {grades['suspect']:,} · 가능성 높음 {grades['likely']:,})")
    for (w, why), n in words.most_common(40):
        print(f"{n:5d}  {w}  ({why})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
