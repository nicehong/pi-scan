"""큰 zip 하나를 여러 작업자가 나눠 검사 (D-77, BACKLOG B-25 ⑤).

나눌지는 '예상 검사 시간'으로 정한다: zip 의 목록(중앙 디렉터리)만 읽어 안의 파일마다 형식·크기로 시간을 어림하고,
그 합이 충분히 크고 나눠 맡길 파일이 2개 이상일 때만 나눈다. 나눌 때도 개수가 아니라 예상 시간이 비슷하도록
작업자에게 배분한다(큰 것부터 가장 덜 바쁜 작업자에게).

각 부분은 scan_file 을 settings['_zip_members'](맡은 안의 파일 번호)와 함께 부르고, 다 끝나면 merge() 가
나누지 않고 검사한 것과 **같은 결과**(건수·검출 목록 순서·상한·건너뛴 파일·안내 문구)로 합친다.

나누지 않는 경우(결과가 같다는 것을 보장하기 어려워서):
- zip 이 아닌 압축(7z·rar: 부분마다 7-Zip 이 압축을 다시 풀어야 해 오히려 느릴 수 있음)
- 안에 압축이 들어 있는 zip (안의 압축이 풀린 크기를 미리 알 수 없어, 합계 상한 4GB 판단이 나눈 경우와 달라질 수 있음)
- 풀린 크기 합계가 4GB 를 넘거나 파일 수가 상한을 넘는 zip, 모두 암호가 걸린 zip
"""
from __future__ import annotations

import os
import zipfile

MIN_SPLIT_SEC = 8.0          # 예상 검사 시간이 이보다 짧으면 나누지 않음
PART_SEC = 4.0               # 부분 하나가 맡을 예상 시간의 대략 하한 (너무 잘게 나누지 않게)
PER_MEMBER = 0.02            # 파일마다 꺼내고 지우는 고정 시간
MB = 1024 * 1024

# 초/MB (풀린 크기 기준) — 판단에만 쓰는 어림값이라 결과에는 영향이 없다
_RATE = {
    "text": 0.4, "html": 0.5, "office": 0.3, "hwp": 0.4, "excel": 3.0, "pdf": 0.6, "mail": 0.5,
    "subtitle": 0.4, "image": 0.5, "video": 0.2,
}


def _group(ext: str) -> str:
    from .extractors import GROUP_OF_EXT, IMAGE_EXT, TEXT_EXT, VIDEO_EXT
    if ext in TEXT_EXT or ext in (".csv", ".tsv"):
        return "text" if ext not in (".csv", ".tsv") else "excel_csv"
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in (".xlsx", ".xlsm", ".xls", ".ods"):
        return "excel"
    if ext in (".hwp", ".hwpx"):
        return "hwp"
    if ext == ".pdf":
        return "pdf"
    return GROUP_OF_EXT.get(ext, "office")


def estimate(ext: str, size: int, settings: dict) -> float:
    """안의 파일 하나의 예상 검사 시간(초)."""
    g = _group(ext)
    mb = size / MB
    if g == "excel_csv":
        return PER_MEMBER + 1.0 * mb
    if g == "image":
        ocr = settings.get("ocr_enabled", True)
        return PER_MEMBER + (2.0 + _RATE["image"] * mb if ocr else 0.05 + 0.02 * mb)
    if g == "video":
        return PER_MEMBER + max(2.0, _RATE["video"] * mb)
    return PER_MEMBER + _RATE.get(g, 0.5) * mb


def plan(path: str, settings: dict, workers: int):
    """나눠 검사할 묶음 [{안의 파일 번호…}, …] (2개 이상) 또는 None(나누지 않음)."""
    from .extractors import ARCHIVE_EXT, EXTRACTORS, allowed_ext
    from .extractors.archive import BOMB_MIN, BOMB_RATIO, MAX_MEMBERS, MAX_TOTAL, member_name
    if workers < 2 or os.path.splitext(path)[1].lower() != ".zip":
        return None
    try:
        from .extractors.base import long_path
        if os.path.getsize(long_path(path)) > int(settings.get("max_file_mb", 500)) * MB:
            return None
        with zipfile.ZipFile(long_path(path)) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError, EOFError):
        return None
    if len(infos) < 2 or len(infos) > MAX_MEMBERS:
        return None
    if all(i.flag_bits & 0x1 for i in infos):
        return None
    if sum(i.file_size for i in infos) > MAX_TOTAL:
        return None
    allow = allowed_ext(settings.get("file_groups"))
    limit = int(settings.get("max_file_mb", 500)) * MB
    costs = []                     # (예상 초, 번호) — 검사할 파일만
    for k, info in enumerate(infos):
        ext = os.path.splitext(member_name(info))[1].lower()
        if ext in ARCHIVE_EXT:
            return None            # 안에 압축이 있으면 나누지 않음 (위 설명)
        if (ext not in EXTRACTORS or ext not in allow or info.flag_bits & 0x1 or info.file_size == 0
                or info.file_size > limit
                or (info.file_size > BOMB_MIN and info.file_size > BOMB_RATIO * max(1, info.compress_size))):
            continue
        costs.append((estimate(ext, info.file_size, settings), k))
    total = sum(c for c, _ in costs)
    if len(costs) < 2 or total < MIN_SPLIT_SEC:
        return None
    n = max(2, min(workers, len(costs), int(total // PART_SEC)))
    parts = [[0.0, set()] for _ in range(n)]
    for c, k in sorted(costs, reverse=True):
        p = min(parts, key=lambda x: x[0])
        p[0] += c
        p[1].add(k)
    picked = {k for _, k in costs}
    parts[0][1].update(k for k in range(len(infos)) if k not in picked)   # 건너뛸 파일(사유 기록)은 첫 부분이 맡음
    out = [p[1] for p in parts if p[1]]
    return out if len(out) >= 2 else None


def merge(parts: list, settings: dict, elapsed: float) -> dict:
    """부분 결과들 → 나누지 않고 검사한 것과 같은 결과."""
    from .legal_basis import RISK_ORDER
    from .scanner import _finish
    for r in parts:                # 부분 검사 전에 멈춘 경우(예외 처리한 파일·크기 상한·손상 등)는 모든 부분이 같음
        if "_part" not in r or r.get("status") == "cannot":
            r = dict(r)
            r.pop("_part", None)
            if r.get("status") == "cannot":
                r["findings"] = []
            r["elapsed"] = round(elapsed, 3)
            return r
    res = {k: v for k, v in parts[0].items() if k != "_part"}
    res.update(status="clean", message="", counts={}, grade_counts={"sure": 0, "likely": 0, "suspect": 0},
               findings=[], truncated=False, record_combos=0, masked_count=0, sensitive=[], max_risk="",
               a_count=0, fp_count=0)
    res.pop("zip_skipped", None)
    cap = int(settings.get("max_findings_per_file", 2000))
    segs = scanned = 0
    report, findings, sens = [], [], set()
    for r in parts:
        info = r["_part"]
        segs += info["segs"]
        scanned += info["scanned"]
        report.extend(info["report"])
        findings.extend(r["findings"])
        res["truncated"] = res["truncated"] or r["truncated"]
        for t, c in r["counts"].items():
            res["counts"][t] = res["counts"].get(t, 0) + c
        for g, c in r["grade_counts"].items():
            res["grade_counts"][g] = res["grade_counts"].get(g, 0) + c
        for key in ("record_combos", "masked_count", "a_count", "fp_count"):
            res[key] += r[key]
        sens.update(r["sensitive"])
        if r["max_risk"] and (not res["max_risk"] or RISK_ORDER[r["max_risk"]] > RISK_ORDER[res["max_risk"]]):
            res["max_risk"] = r["max_risk"]
    res["sensitive"] = sorted(sens)
    report.sort(key=lambda x: x[0])                       # 안의 파일 순서 (같은 파일 안의 순서는 그대로)
    zip_report = [(n, why) for _, n, why in report]
    if scanned == 0:
        res["status"] = "cannot"
        res["message"] = "압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {len(zip_report)}개)" if zip_report else "")
        res["findings"] = []
        out = _finish(res, 0)
        out["elapsed"] = round(elapsed, 3)
        return out
    findings.sort(key=lambda x: x.get("zi", -1))
    if any(not x.get("fp") for x in findings[cap:]):
        res["truncated"] = True
    res["findings"] = findings[:cap]
    if segs == 0:
        res["message"] = "읽을 수 있는 글자가 없음"
    res["zip_skipped"] = [{"name": n, "reason": r} for n, r in zip_report[:200]]
    if zip_report:
        res["message"] = ("압축 안 파일 중 " + f"{len(zip_report)}개는 검사하지 못함 — "
                          + "; ".join(f"{n}: {r}" for n, r in zip_report[:3]) + (" 외" if len(zip_report) > 3 else ""))
    if res["truncated"]:
        res["message"] = f"상세는 앞쪽 {cap:,}건만 기록 (건수는 전체 집계)"
    out = _finish(res, 0)
    out["elapsed"] = round(elapsed, 3)
    return out
