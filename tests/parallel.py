"""전체 시험을 시험 파일 단위로 나눠 함께 돌린다 (T-48, Windows 빌드 시간 줄이기).

    python tests/parallel.py            # 전체 — 코어 수에 맞춰(최대 4) 함께
    python tests/parallel.py --jobs 3

- 시험은 하나도 빼지 않는다: 시험 파일마다 따로 띄운 Python 이 돌리고, 돌린 개수의 합이 한 번에 찾은 전체 개수와 같아야 통과.
- 하나라도 실패하거나, 개수가 다르거나, 시간 안에 끝나지 않으면 종료 코드 1. 실패한 시험을 몰래 다시 돌리지 않는다.
- 파일마다 임시 폴더(TEMP)와 설정 폴더(APPDATA)를 따로 써서 서로 건드리지 않는다.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIMIT = 900                                   # 시험 파일 하나의 최대 시간(초)

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


def modules():
    return sorted(n[:-3] for n in os.listdir(HERE) if n.startswith("test_") and n.endswith(".py"))


def run_one(mod, base):
    tmp = os.path.join(base, mod)
    os.makedirs(os.path.join(tmp, "appdata"))
    env = dict(os.environ, TMP=tmp, TEMP=tmp, TMPDIR=tmp, APPDATA=os.path.join(tmp, "appdata"),
               PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    log = os.path.join(base, mod + ".log")
    t = time.time()
    with open(log, "wb") as fh:               # 관(pipe)이 아니라 파일로 — 남은 작업자가 관을 붙들어 끝나지 않는 일을 막음
        try:
            code = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", HERE, "-p", mod + ".py"],
                                  cwd=ROOT, env=env, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  timeout=LIMIT).returncode
        except subprocess.TimeoutExpired:
            code = "시간 초과"
    with open(log, encoding="utf-8", errors="replace") as fh:
        out = fh.read()
    ran = re.findall(r"^Ran (\d+) tests? in", out, re.M)
    skip = re.findall(r"^OK \(.*?skipped=(\d+)", out, re.M)
    n = int(ran[-1]) if ran else 0
    return {"mod": mod, "ok": code == 0 and n > 0, "code": code, "n": n, "skip": int(skip[-1]) if skip else 0,
            "sec": time.time() - t, "out": out}


def main(argv):
    from quick import SLOW
    jobs = int(argv[argv.index("--jobs") + 1]) if "--jobs" in argv else min(4, os.cpu_count() or 1)
    t0 = time.time()
    want = unittest.TestLoader().discover(HERE, pattern="test_*.py", top_level_dir=HERE).countTestCases()
    mods = sorted(modules(), key=lambda m: (m not in SLOW, m))      # 오래 걸리는 것부터
    print(f"시험 파일 {len(mods)}개·시험 {want}개를 {jobs}개씩 함께 돌립니다", flush=True)
    base = tempfile.mkdtemp(prefix="pi_tests_")
    res = []
    try:
        with ThreadPoolExecutor(jobs) as ex:
            for r in ex.map(lambda m: run_one(m, base), mods):
                res.append(r)
                print(f"{'통과' if r['ok'] else '실패'} {r['mod']} — {r['n']}개, {r['sec']:.0f}초", flush=True)
                if not r["ok"]:
                    print(f"---- {r['mod']} (종료 {r['code']}) ----\n{r['out'][-20000:]}\n----", flush=True)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    n, bad = sum(r["n"] for r in res), [r["mod"] for r in res if not r["ok"]]
    if n != want:
        print(f"시험 개수가 다름: 전체 {want}개인데 {n}개만 돌았음", flush=True)
    ok = not bad and n == want
    print(f"전체 시험 {n}개(건너뜀 {sum(r['skip'] for r in res)}개), {time.time() - t0:.0f}초 — "
          f"{'통과' if ok else '실패: ' + ', '.join(bad or ['개수 불일치'])}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    sys.exit(main(sys.argv[1:]))
