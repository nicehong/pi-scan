"""외부 공개 시료(KDPII 시험 분할·표기 변형판)로 PI-Scan 을 채점하고 기준값보다 나빠졌는지 본다 (D-166, docs/EXTERNAL_BENCHMARK.md).

    python tools/qa/external_bench.py [--cache 폴더] [--update]

- 시료: 1T/veil-pii-ko-stress (Hugging Face, CC-BY-4.0, KDPII 연구진 데이터셋에서 파생). 고정 판(REV)으로 받고 SHA-256 을 확인한다.
  시료는 저장소에 넣지 않는다(기본 캐시 ~/.cache/pi-scan-bench).
- 채점: 발화 한 줄씩(앞 줄 문맥 없이), 정답 구간과 같은 항목의 검출이 겹치면 '찾음', 정답 어디에도 겹치지 않는 검출은 '오탐'.
- 기준: tools/qa/external_baseline.json — 파일별 찾음 합계·항목별 찾음은 기준 이상, 오탐은 기준 이하여야 통과.
- 종료 코드: 0 통과, 1 기준보다 나빠짐, 2 시료를 받지 못함(네트워크 — 판정 보류).
- 화면에는 값을 내지 않고 개수만 적는다.
"""
import hashlib
import json
import os
import sys
import tempfile
import urllib.request

os.environ.setdefault("APPDATA", tempfile.mkdtemp())
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))

from pii.detectors import Detector  # noqa: E402

REPO = "1T/veil-pii-ko-stress"
REV = "1a3106d85d5bfd3851128ce14535a27038f051a4"
FILES = {  # 이름: (저장소 안 경로, SHA-256)
    "kdpii_test_dedup": ("leakage/kdpii_test_dedup.jsonl", "2567966e4dd3452ec2994090a3b5a085314c056cf4df5ed4b3d57ab31150023d"),
    "stress_sep_dot": ("stress/stress_sep_dot.jsonl", "dd910f051a4c7c103be4f15fff93749e537a6ba94c2f072881be542fe6c0d640"),
    "stress_sep_space": ("stress/stress_sep_space.jsonl", "949f186c5ef6c217e03e42c5464d5467a4d60734ab0d7e64ff3da65ba11e5888"),
    "stress_sep_none": ("stress/stress_sep_none.jsonl", "22a734519d736a8e0d18d71593198305617563b46a013e5482089a7d42830a0d"),
    "stress_fullwidth": ("stress/stress_fullwidth.jsonl", "4c4786d29c1b1ffe3cb78faad06c25868eb7a316a01f3a94cc180d575469a7a1"),
    "stress_nospace": ("stress/stress_nospace.jsonl", "6c78bf6b9527b082c28a402eda080b214d4858d6ba9de3bafeb63c92b610dcf4"),
    "stress_spaced": ("stress/stress_spaced.jsonl", "36b8b41fa2181d0f59bd59ac98ab36307ab20427abc4d39f7cf7f2111ca9e906"),
}
MAP = {"PERSON": {"name"}, "ADDRESS": {"address"}, "PHONE": {"mobile", "tel"}, "EMAIL": {"email"}, "CARD_NUMBER": {"card"},
       "ACCOUNT_NUMBER": {"account"}, "DATE": {"birth"}, "VEHICLE_PLATE": {"vehicle"}, "RRN": {"rrn", "frn"},
       "FRN": {"frn", "rrn"}, "PASSPORT": {"passport"}, "DRIVER_LICENSE": {"driver"}, "IPADDRESS": {"ip"}}
BASELINE = os.path.join(HERE, "external_baseline.json")


def fetch(cache: str) -> dict:
    os.makedirs(cache, exist_ok=True)
    out = {}
    for name, (path, sha) in FILES.items():
        dst = os.path.join(cache, f"{REV[:12]}_{os.path.basename(path)}")
        if not os.path.exists(dst):
            url = f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/{path}"
            with urllib.request.urlopen(url, timeout=60) as r, open(dst + ".part", "wb") as fh:
                fh.write(r.read())
            os.replace(dst + ".part", dst)
        h = hashlib.sha256(open(dst, "rb").read()).hexdigest()
        if sha and h != sha:
            raise RuntimeError(f"{name}: SHA-256 불일치 — 시료가 바뀌었을 수 있음")
        out[name] = dst
    return out


def score(path: str, det: Detector) -> dict:
    hit, gold, fp = {}, {}, 0
    for ln in open(path, encoding="utf-8"):
        d = json.loads(ln)
        text = d["text"]
        fs = []
        off = 0
        for part in text.split("\n"):
            fs += [(f.start + off, f.end + off, f.type_id) for f in det.scan(part)]
            off += len(part) + 1
        spans = d["spans"]
        for s in spans:
            lab = s["label"]
            if lab not in MAP:
                continue
            gold[lab] = gold.get(lab, 0) + 1
            if any(f[0] < s["end"] and s["start"] < f[1] and f[2] in MAP[lab] for f in fs):
                hit[lab] = hit.get(lab, 0) + 1
        fp += sum(1 for f in fs if not any(s["start"] < f[1] and f[0] < s["end"] for s in spans))
    return {"gold": gold, "hit": hit, "hits": sum(hit.values()), "fp": fp}


def main(argv):
    cache = os.path.expanduser("~/.cache/pi-scan-bench")
    if "--cache" in argv:
        cache = argv[argv.index("--cache") + 1]
    try:
        paths = fetch(cache)
    except Exception as e:  # noqa: BLE001
        print(f"외부 시료를 받지 못했습니다 — 판정 보류: {type(e).__name__}: {e}")
        return 2
    det = Detector()
    res = {name: score(p, det) for name, p in paths.items()}
    for name, r in res.items():
        g = sum(r["gold"].values())
        print(f"{name:18s} 찾음 {r['hits']}/{g} ({r['hits'] / g:.1%})  오탐 {r['fp']}")
    if "--update" in argv:
        json.dump({n: {"hits": r["hits"], "fp": r["fp"], "hit": r["hit"]} for n, r in res.items()},
                  open(BASELINE, "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
        print(f"기준값을 고쳐 썼습니다: {BASELINE}")
        return 0
    base = json.load(open(BASELINE, encoding="utf-8"))
    bad = []
    for name, r in res.items():
        b = base.get(name)
        if not b:
            continue
        if r["hits"] < b["hits"]:
            bad.append(f"{name}: 찾음 {r['hits']} < 기준 {b['hits']}")
        if r["fp"] > b["fp"]:
            bad.append(f"{name}: 오탐 {r['fp']} > 기준 {b['fp']}")
        for lab, n in b["hit"].items():
            if r["hit"].get(lab, 0) < n:
                bad.append(f"{name}: {lab} 찾음 {r['hit'].get(lab, 0)} < 기준 {n}")
    if bad:
        print("기준보다 나빠졌습니다:\n  " + "\n  ".join(bad))
        return 1
    print("통과 — 기준 이상(찾음), 기준 이하(오탐)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
