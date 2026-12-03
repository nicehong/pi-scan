"""업무 문서 모양 시료로 항목별 오탐·누락을 잰다 (D-134). 시료는 모두 지어낸 값(tools/realdoc/corpus.py).

    python tools/realdoc/eval.py             # 항목별 표 + 오탐·누락 목록(가린 값)
    python tools/realdoc/eval.py --update    # 지금 결과를 기준(tests/realdoc_baseline.json)으로 저장 — 개선을 확인한 뒤에만
    python tools/realdoc/eval.py --json      # 요약만 JSON 으로

실제 검사 흐름을 그대로 탄다: 시료를 txt·csv 파일로 쓰고 pii.scanner.scan_file 로 검사(파일 읽기 → 탐지 → 결합 판단).
모든 탐지 항목을 켜고 잰다(기본으로 꺼진 항목도 규칙 품질을 보려고).
판정: 같은 종류이고 위치가 겹치면 정답, 정답 없는 검출은 오탐, 찾지 못한 정답은 누락.
"""
from __future__ import annotations

import collections
import csv
import json
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

for _s in (sys.stdout, sys.stderr):
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

BASELINE = os.path.join(ROOT, "tests", "realdoc_baseline.json")
_LOC = re.compile(r"(\d+)(?:번째 줄|행)")


def _write(docs, folder):
    paths = []
    for i, d in enumerate(docs):
        p = os.path.join(folder, f"{i:03d}.{d['fmt']}")
        if d["fmt"] == "txt":
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("\n".join(t for t, _ in d["lines"]) + "\n")
        else:
            with open(p, "w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                for t, _ in d["lines"]:
                    w.writerow(t.split("|"))
        paths.append(p)
    return paths


def evaluate(variants: int = 3) -> dict:
    """{'types': {종류: {'expected','tp','fn','fp','fp_grade': {등급: 수}}}, 'fp_list': [...], 'fn_list': [...]}"""
    import corpus
    os.environ.setdefault("APPDATA", tempfile.mkdtemp())
    from pii.scanner import scan_file
    from pii.settings import ALL_TYPES, defaults

    docs = corpus.build(variants)
    tmp = tempfile.mkdtemp(prefix="realdoc_")
    try:
        paths = _write(docs, tmp)
        opts = dict(defaults(), enabled_types=list(ALL_TYPES), _exceptions={}, workers=1)
        stats = collections.defaultdict(lambda: {"expected": 0, "tp": 0, "fn": 0, "fp": 0,
                                                 "fp_grade": collections.Counter()})
        fp_list, fn_list = [], []
        for d, p in zip(docs, paths):
            res = scan_file(p, opts)
            if res.get("message") and not res.get("findings"):
                raise RuntimeError(f"{d['doc']}: {res['message']}")
            got = []
            for x in res["findings"]:
                m = _LOC.search(x.get("location", ""))
                got.append((int(m.group(1)) if m else -1, x))
            used = set()
            for ln, (text, spans) in enumerate(d["lines"], 1):
                for typ, s, e in spans:
                    stats[typ]["expected"] += 1
                    hit = next((k for k, (gl, x) in enumerate(got) if k not in used and gl == ln
                                and x["type_id"] == typ and x["start"] < e and s < x["end"]), None)
                    if hit is None:
                        stats[typ]["fn"] += 1
                        near = [x["type_id"] for gl, x in got if gl == ln and x["start"] < e and s < x["end"]]
                        fn_list.append((d["doc"], typ, ln, near))
                    else:
                        used.add(hit)
                        stats[typ]["tp"] += 1
            for k, (gl, x) in enumerate(got):
                if k in used:
                    continue
                st = stats[x["type_id"]]
                st["fp"] += 1
                st["fp_grade"][x["grade"]] += 1
                fp_list.append((d["doc"], "없음" if d["neg"] else "섞임", x["type_id"], x["grade"], x["masked"],
                                x.get("location", ""), "; ".join(x.get("evidence") or [])))
        types = {t: {**v, "fp_grade": dict(v["fp_grade"])} for t, v in sorted(stats.items())}
        return {"docs": len(docs), "lines": sum(len(d["lines"]) for d in docs), "types": types,
                "fp_list": fp_list, "fn_list": fn_list}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def summary(r: dict) -> dict:
    return {"fp": {t: v["fp"] for t, v in r["types"].items() if v["fp"]},
            "fn": {t: v["fn"] for t, v in r["types"].items() if v["fn"]}}


def main(argv):
    r = evaluate()
    if "--json" in argv:
        print(json.dumps(summary(r), ensure_ascii=False, indent=1))
        return 0
    from pii.detectors import TYPE_MAP
    print(f"문서 {r['docs']}개 · {r['lines']}줄(행)\n")
    print("| 항목 | 정답 | 찾음 | 누락 | 오탐(확실/가능성 높음/의심) |")
    print("|---|---|---|---|---|")
    for t, v in r["types"].items():
        g = v["fp_grade"]
        print(f"| {TYPE_MAP[t].name} | {v['expected']} | {v['tp']} | {v['fn']} | "
              f"{v['fp']} ({g.get('sure', 0)}/{g.get('likely', 0)}/{g.get('suspect', 0)}) |")
    tot = {k: sum(v[k] for v in r["types"].values()) for k in ("expected", "tp", "fn", "fp")}
    print(f"| 합계 | {tot['expected']} | {tot['tp']} | {tot['fn']} | {tot['fp']} |\n")
    if r["fp_list"]:
        print("오탐 (문서 · 개인정보 · 항목 · 등급 · 가린 값 · 위치 · 근거)")
        for row in collections.Counter(r["fp_list"]).most_common():
            print(f"  {row[1]}× " + " · ".join(row[0]))
    if r["fn_list"]:
        print("\n누락 (문서 · 항목 · 줄 · 같은 자리의 다른 검출)")
        for row, n in collections.Counter((a, b, c, tuple(dd)) for a, b, c, dd in r["fn_list"]).most_common():
            print(f"  {n}× {row[0]} · {TYPE_MAP[row[1]].name} · {row[2]} · {list(row[3]) or '-'}")
    if "--update" in argv:
        with open(BASELINE, "w", encoding="utf-8") as fh:
            json.dump(summary(r), fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        print(f"\n기준 저장: {os.path.relpath(BASELINE, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
