"""정답(answers.json)과 검사 결과 비교 — 설계서 10.2 정확도 기준."""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import TYPE_MAP  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from pii.settings import defaults  # noqa: E402

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

SAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")


def run(samples: str = SAMPLES, workers=1):
    s = defaults()
    s["workers"] = workers
    sc = Scanner()
    sc.start([samples], s)
    sc.wait()
    return sc


def _ocr_lines(path: str):
    """진단용: OCR 이 실제로 읽은 줄 (합성 샘플이라 가짜 값만 있음)."""
    try:
        from pii.extractors import iter_segments
        return [seg.text for seg in iter_segments(path, defaults())]
    except Exception as e:
        return f"OCR 실패: {type(e).__name__}: {e}"


def evaluate(sc: Scanner, samples: str = SAMPLES) -> dict:
    with open(os.path.join(samples, "answers.json"), encoding="utf-8") as fh:
        ans = json.load(fh)["files"]
    by_rel = {os.path.relpath(f["path"], samples).replace(os.sep, "/"): f for f in sc.files}
    rep = {"a_expected": 0, "a_found": 0, "ab_reported": 0, "ab_correct": 0, "loc_expected": 0, "loc_ok": 0,
           "grade_mismatch": [], "missing": [], "extra": [], "status_errors": [], "fp_violations": [],
           "other_errors": [], "ocr_line_diff": [], "missing_ocr_old": [], "ocr_fix_grade": []}
    for rel, exp in ans.items():
        f = by_rel.get(rel)
        if f is None:
            rep["status_errors"].append(f"{rel}: 결과 없음")
            continue
        if exp.get("status") and f["status"] != exp["status"]:
            rep["status_errors"].append(f"{rel}: 상태 {f['status']} (기대 {exp['status']}) {f['message']}")
        if exp.get("message") and exp["message"] not in f["message"]:
            rep["status_errors"].append(f"{rel}: 사유 '{f['message']}' (기대 '{exp['message']}')")
        if exp.get("masked") is not None and f["masked_count"] != exp["masked"]:
            rep["other_errors"].append(f"{rel}: 가려진 값 {f['masked_count']}건 (기대 {exp['masked']})")
        if exp.get("sensitive") is not None and sorted(f["sensitive"]) != sorted(exp["sensitive"]):
            rep["other_errors"].append(f"{rel}: 민감정보 {f['sensitive']} (기대 {exp['sensitive']})")
        if exp.get("is_pii_file") is not None and f["is_pii_file"] != exp["is_pii_file"]:
            rep["other_errors"].append(f"{rel}: 개인정보파일 {f['is_pii_file']} (기대 {exp['is_pii_file']})")
        found = [(x["type_id"], x["location"], x["grade"]) for x in f["findings"]]
        # 글자 인식 보정·다시 읽기로 찾은 값(근거 '글자 인식 보정')은 설계상 '가능성 높음'까지 (D-153·D-155)
        ocr_fixed = {(x["type_id"], x["location"]) for x in f["findings"]
                     if any(str(e).startswith("글자 인식 보정") for e in x.get("evidence") or [])}
        if exp.get("fp_only"):
            bad = [x for x in found if x[2] in ("sure", "likely")]
            rep["fp_violations"] += [f"{rel}: {b}" for b in bad]
            continue
        remaining = list(found)
        for e in exp["expect"]:
            cat = TYPE_MAP[e["type"]].category
            rep["loc_expected"] += 1
            if cat == "A":
                rep["a_expected"] += 1
            hit = next((x for x in remaining if x[0] == e["type"] and x[1] == e["loc"]), None)
            if hit is None and exp.get("ocr"):
                # OCR: 같은 항목이 '이미지 글자 N번째 줄' 형식 위치에 있으면 인정, 줄 번호 차이는 참고로 기록
                hit = next((x for x in remaining if x[0] == e["type"] and re.fullmatch(r"이미지 글자 \d+번째 줄", x[1])), None)
                if hit:
                    rep["ocr_line_diff"].append(f"{rel}: {e['type']} 기대 '{e['loc']}' → 실제 '{hit[1]}'")
            if hit:
                remaining.remove(hit)
                rep["loc_ok"] += 1
                if cat == "A":
                    rep["a_found"] += 1
                if hit[2] != e["grade"] and e["grade"] == "sure" and hit[2] == "likely" and (hit[0], hit[1]) in ocr_fixed:
                    # 엔진이 뭉갠 값을 보정해 찾은 경우 — 등급 상한은 설계대로, 실패가 아니라 참고 (2026-12-04 Rocky·Tesseract 4.1)
                    rep["ocr_fix_grade"].append(f"{rel}: {e['type']} @ {e['loc']} 등급 likely (보정으로 찾음, 기대 sure)")
                elif hit[2] != e["grade"]:
                    rep["grade_mismatch"].append(f"{rel}: {e['type']} @ {e['loc']} 등급 {hit[2]} (기대 {e['grade']})")
            else:
                msg = f"{rel}: {e['type']} @ {e['loc']} ({e['grade']})"
                if exp.get("ocr"):
                    msg += f" | 파일 상태={f['status']} {f['message']} | 검출={found} | OCR 결과={_ocr_lines(f['path'])}"
                if exp.get("ocr") and (f.get("partial") or {}).get("reason") == "ocr_old":
                    # 지원 최소 버전 아래 엔진(D-138): 사용자에게 '일부만 검사'로 이미 알린 파일 — 조용한 미탐과 나눠 따로 보고 (D-144)
                    rep["missing_ocr_old"].append(msg)
                    rep["loc_expected"] -= 1
                    if cat == "A":
                        rep["a_expected"] -= 1
                    continue
                rep["missing"].append(msg)
        if exp.get("exact", True):
            rep["extra"] += [f"{rel}: {x}" for x in remaining]
        # 정밀도: 분류 A·B 의 확실·가능성 높음 검출 중 정답과 맞는 비율
        exp_keys = {(e["type"], e["loc"]) for e in exp["expect"]}
        for x in found:
            if TYPE_MAP[x[0]].category in ("A", "B") and x[2] in ("sure", "likely"):
                rep["ab_reported"] += 1
                if (x[0], x[1]) in exp_keys:
                    rep["ab_correct"] += 1
    rep["a_recall"] = rep["a_found"] / rep["a_expected"] if rep["a_expected"] else 1.0
    rep["ab_precision"] = rep["ab_correct"] / rep["ab_reported"] if rep["ab_reported"] else 1.0
    rep["loc_accuracy"] = rep["loc_ok"] / rep["loc_expected"] if rep["loc_expected"] else 1.0
    return rep


if __name__ == "__main__":
    r = evaluate(run())
    for k in ("a_recall", "ab_precision", "loc_accuracy"):
        print(f"{k}: {r[k]:.4f}")
    for k in ("status_errors", "missing", "extra", "grade_mismatch", "fp_violations", "other_errors", "ocr_line_diff",
              "missing_ocr_old"):
        print(f"[{k}] {len(r[k])}")
        for x in r[k][:15]:
            print("   ", x)
