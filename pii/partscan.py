"""큰 파일 하나를 여러 작업자가 나눠 검사 (D-77 zip, D-78 PDF·CSV·텍스트·엑셀; BACKLOG B-25 ⑤).

나눌지는 '예상 검사 시간'으로 정한다: 형식·크기(·쪽 수)로 시간을 어림하고, 충분히 클 때만 나눈다.
나눌 때도 개수가 아니라 예상 시간이 비슷하도록 작업자에게 배분한다.

- zip: 안의 파일 단위. 부분은 맡은 안의 파일만 꺼내 읽는다 (settings['_zip_members']).
- PDF: 쪽 단위. 부분은 맡은 쪽만 열어 읽는다(글자 인식 포함) (settings['_pdf_pages']).
- CSV·텍스트·엑셀: 읽기는 빠르고 탐지가 대부분 → 부분마다 파일을 끝까지 읽되 탐지는 맡은 레코드 묶음만 한다
  (settings['_seg_blocks'] = (내 번호, 부분 수, 묶음 크기), 묶음을 번갈아 맡음). 레코드 번호·문맥은 그대로.

각 부분은 scan_file을 위 설정과 함께 부르고, 다 끝나면 merge()가 나누지 않고 검사한 것과 **같은 결과**
(건수·검출 목록 순서·상한·건너뛴 파일·안내 문구·개인정보파일 판단)로 합친다.

zip을 나누지 않는 경우(결과가 같다는 것을 보장하기 어려워서):
- zip이 아닌 압축(7z·rar: 부분마다 7-Zip이 압축을 다시 풀어야 해 오히려 느릴 수 있음)
- 안에 압축이 들어 있는 zip (안의 압축이 풀린 크기를 미리 알 수 없어, 합계 상한 4GB 판단이 나눈 경우와 달라질 수 있음)
- 풀린 크기 합계가 4GB를 넘거나 파일 수가 상한을 넘는 zip, 모두 암호가 걸린 zip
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
    "text": 0.8, "html": 0.5, "office": 0.3, "hwp": 0.4, "excel": 3.0, "pdf": 0.6, "mail": 0.5,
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


BLOCK = 256                  # CSV·텍스트·엑셀: 한 부분이 연달아 맡는 레코드 수
# 초/MB (파일 크기) — 리눅스 4코어 측정(개인정보가 많은 합성 자료): csv 1.6, 텍스트 0.6~1.1, xlsx 6.8
BLOCK_RATE = {".csv": 1.5, ".tsv": 1.5, ".xlsx": 6.0, ".xlsm": 6.0, ".xls": 2.0, ".ods": 6.0}
TEXT_RATE = 1.2              # 일반전화가 많은 안내문 실측 1.1 (D-192 — 0.6 이면 13MB 아래를 나누지 않았음)
PDF_TEXT_RATE = 0.6          # 초/MB — 글자 있는 PDF
PDF_OCR_PAGE = 2.0           # 초/쪽 — 글자 없는 쪽(글자 인식)
PDF_SAMPLE = 6               # 글자 있는 쪽인지 미리 보는 쪽 수


def splittable(path: str) -> bool:
    from .extractors import TEXT_EXT, VIDEO_EXT
    ext = os.path.splitext(path)[1].lower()
    return ext in (".zip", ".pdf") or ext in BLOCK_RATE or ext in TEXT_EXT   # 동영상은 한 프로세스에서 글자 인식만 동시에 (D-96)


ALONE_SEC = 1.0              # 예상 시간이 이보다 짧은 표·글 파일 한두 개는 작업자를 띄우는 시간(리눅스 0.4초, Windows 는 더 김)이 더 듦


def needs_workers(path: str) -> bool:
    """파일이 한두 개뿐일 때 작업자를 띄울지 (D-212). 작은 표·글 파일은 그 자리에서 바로 검사한다.
    pdf·zip 은 작아도 전처럼 작업자에게 — 외부 엔진 오류나 압축 폭탄이 프로그램까지 멈추지 않게."""
    from .extractors import TEXT_EXT
    if not splittable(path):
        return False
    ext = os.path.splitext(path)[1].lower()
    rate = BLOCK_RATE.get(ext, TEXT_RATE if ext in TEXT_EXT else None)
    if rate is None:
        return True
    try:
        from .extractors.base import long_path
        return rate * os.path.getsize(long_path(path)) / MB >= ALONE_SEC
    except OSError:
        return False


VIDEO_OCR_SEC = 0.3          # 바뀐 화면 한 장 글자 인식 (초, 리눅스 4코어 측정)


def _plan_video(path: str, settings: dict, workers: int):
    """동영상: 바뀐 화면의 글자 인식만 번갈아 맡김. 부분마다 영상을 끝까지 풀고 바뀐 화면 판정을 똑같이 해서
    나누지 않은 것과 같은 결과가 나온다(풀기는 부분 수만큼 되풀이하지만 시간 대부분은 글자 인식, D-94)."""
    if not (settings.get("video_frames", True) and settings.get("ocr_enabled", True)):
        return None
    try:
        import av
        from .extractors.base import long_path
        with av.open(long_path(path)) as c:
            if not c.streams.video:
                return None
            dur = float(c.duration) / 1_000_000 if c.duration else 0.0
    except Exception:
        return None
    interval = max(0.5, float(settings.get("video_frame_interval", 2)))
    frames = min(dur / interval, max(1, int(settings.get("video_max_frames", 600))))
    n = _parts_count(frames * VIDEO_OCR_SEC, int(frames), workers)
    return [{"_video_part": (i, n)} for i in range(n)] if n else None


BLOCK_PART_SEC = 2.5         # 묶음 나눔: 부분마다 읽기를 되풀이하지만 탐지가 대부분이라 더 잘게 나눠도 이득


def _parts_count(total: float, units: int, workers: int, part_sec: float = None) -> int:
    if workers < 2 or units < 2 or total < MIN_SPLIT_SEC:
        return 0
    return max(2, min(workers, units, int(total // (part_sec or PART_SEC))))


def plan(path: str, settings: dict, workers: int):
    """나눠 검사할 부분별 추가 설정 [{...}, …] (2개 이상) 또는 None(나누지 않음)."""
    from .extractors import TEXT_EXT
    from .extractors.base import long_path
    ext = os.path.splitext(path)[1].lower()
    if workers < 2:
        return None
    from .extractors import VIDEO_EXT
    if ext in VIDEO_EXT:
        # D-94(부분마다 영상 전체를 풀기)는 긴 영상에서 풀기를 작업자 수만큼 되풀이해 오히려 느려 쓰지 않음.
        # 대신 한 프로세스에서 한 번만 풀고 글자 인식을 여러 개 동시에 (D-96). _plan_video는 비교 시험용으로 남김
        return None
    try:
        size = os.path.getsize(long_path(path))
    except OSError:
        return None
    if size > int(settings.get("max_file_mb", 500)) * MB or size == 0:
        return None
    if settings.get("sniff_content", True):
        from .extractors.sniff import real_kind
        if real_kind(long_path(path), ext):
            return None            # 확장자 변조 파일은 나누지 않음 — 확장자대로 나누면(문서를 담은 .zip 등) 같은 검출을 여러 번 셈 (D-149)
    if ext == ".zip":
        m = _plan_zip(path, settings, workers)
        return [{"_zip_members": x} for x in m] if m else None
    if ext == ".pdf":
        return _plan_pdf(path, settings, workers, size)
    rate = BLOCK_RATE.get(ext, TEXT_RATE if ext in TEXT_EXT else None)
    if rate is None:
        return None
    n = _parts_count(rate * size / MB, max(2, size // (64 * 1024)), workers, BLOCK_PART_SEC)
    return [{"_seg_blocks": (i, n, BLOCK)} for i in range(n)] if n else None


def _plan_pdf(path: str, settings: dict, workers: int, size: int):
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    from .extractors.base import long_path
    from .pdfium_lock import PDFIUM_LOCK
    try:
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(long_path(path))
            try:
                n = len(pdf)
                picks = sorted({int(i * n / PDF_SAMPLE) for i in range(min(n, PDF_SAMPLE))})
                blank = 0
                for i in picks:
                    page = pdf[i]
                    tp = page.get_textpage()
                    if not (tp.get_text_range() or "").strip():
                        blank += 1
                    tp.close()
                    page.close()
            finally:
                pdf.close()
    except Exception:              # 암호·손상 등은 나누지 않고 그대로 검사(거기서 사유가 남음)
        return None
    ocr_pages = n * blank / max(1, len(picks)) if settings.get("ocr_enabled", True) else 0
    total = ocr_pages * PDF_OCR_PAGE + PDF_TEXT_RATE * size / MB + PER_MEMBER * n
    k = _parts_count(total, n, workers)
    if not k:
        return None
    step = max(1, min(8, n // (k * 4)))          # 몇 쪽씩 번갈아 맡김 (앞뒤로 글자 인식 쪽이 몰려 있어도 고르게)
    pages = [set() for _ in range(k)]
    for p in range(n):
        pages[(p // step) % k].add(p)
    return [{"_pdf_pages": x} for x in pages if x]


def _plan_zip(path: str, settings: dict, workers: int):
    """zip: 안의 파일 번호 묶음 [{…}, …] 또는 None."""
    from .extractors import ARCHIVE_EXT, EXTRACTORS, allowed_ext
    from .extractors.archive import BOMB_MIN, BOMB_RATIO, MAX_MEMBERS, MAX_TOTAL, member_name
    from .extractors.base import long_path
    try:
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


def _dead(r: dict) -> bool:
    """검사하지 못했고 찾은 것도 없는 부분"""
    return "_part" not in r or r.get("status") == "cannot"


def merge(parts: list, settings: dict, elapsed: float, kind: str = "zip") -> dict:
    """부분 결과들 → 나누지 않고 검사한 것과 같은 결과. kind: zip · pdf · blocks"""
    from .answers import lay, note_rest, pii_file, weave
    from .extractors.base import long_path
    from .legal_basis import RISK_ORDER
    from .loose13 import Loose13
    from .scanner import ARCHIVE_ROWS, _Rows, _Sha, _finish, cut_message, ocr_partial
    from .settings import GRADE_ORDER

    def done(r):
        r["elapsed"] = round(elapsed, 3)
        return r

    changed = len({(r.get("size"), r.get("mtime_ns")) for r in parts}) > 1
    dead = [r for r in parts if _dead(r)]
    parts = [r for r in parts if not _dead(r)]
    if dead and not any(r["total"] or r["fp_count"] for r in parts):      # 부분 검사 전에 멈춘 경우(예외 처리한 파일·크기 상한·손상 등)는 모든 부분이 같음
        r = dict(dead[0])
        r.pop("_part", None)
        if r.get("status") == "cannot":
            r.update(findings=[], counts={}, grade_counts={"sure": 0, "likely": 0, "suspect": 0}, total=0, max_risk="")
        for x in r.get("findings", []):
            x.pop("_o", None)
        return done(r)
    said = {r["partial"]["reason"]: r["partial"] for r in reversed(parts) if r.get("partial")}
    halt = said.get("stop") or ({"reason": "stop", "why": dead[0]["message"]} if dead else said.get("video_ocr_cap"))      # 읽다가 멈춘 부분이 있음 (D-265)
    res = {k: v for k, v in parts[0].items() if k != "_part"}
    res.update(status="clean", message="", counts={}, grade_counts={"sure": 0, "likely": 0, "suspect": 0},
               findings=[], truncated=False, record_combos=0, masked_count=0, sensitive=[], max_risk="",
               a_count=0, fp_count=0, ok_count=0, fp_types={}, is_pii_file=False, dropped={})   # dropped 는 새 사전 — 0번 묶음 몫을 두 번 더하고 보관본까지 바꾸던 결함 (D-167)
    for k in ("zip_skipped", "pii_file_reason", "type_rows", "cut_files", "cut_total", "docs", "hid", "hid_more", "partial", "error_type"):
        res.pop(k, None)
    for r in dead + parts:
        if r.get("error_type"):
            res.setdefault("error_type", r["error_type"])
    if changed:
        res.pop("mtime_ns", None)          # 나눠 읽는 사이 파일이 바뀌어 옛 내용과 새 내용이 섞임 — '검사한 그 파일'로 치지 않음 (D-228)
    cap = cap_all = int(settings.get("max_findings_per_file", 2000))
    if kind == "zip":                      # 안의 파일마다의 상한은 부분마다 이미 적용됨 — 여기서는 전체 상한만 (D-215)
        cap_all = max(cap, ARCHIVE_ROWS)
    segs = scanned = 0
    report, findings, sens, rows, ocr_failed, timeouts, off = [], [], set(), {}, None, 0, 0
    old_ver, fails, where, codes = "", 0, [], []
    loose = Loose13(GRADE_ORDER["suspect"] >= GRADE_ORDER[settings.get("min_grade", "suspect")])      # 표지·붙임표 없는 13자리 (D-241)
    for r in parts:
        info = r["_part"]
        segs = max(segs, info["segs"]) if kind == "blocks" else segs + info["segs"]   # 묶음 나눔은 부분마다 전부 읽음
        scanned += info["scanned"]
        report.extend(info["report"])
        findings.extend(weave(r))
        if r.get("hid_more"):
            res["hid_more"] = sorted({*r["hid_more"], *(res.get("hid_more") or ())})
        loose.merge(info.get("loose"))
        for t, c in (info.get("rows") or {}).items():
            rows[t] = rows.get(t, 0) + c
        timeouts += int(info.get("ocr_timeouts") or 0)
        off += int(info.get("ocr_off") or 0)
        fails += int(info.get("ocr_fails") or 0)
        where.extend(info.get("ocr_where") or [])
        codes.extend([info["ocr_code"]] if info.get("ocr_code") else [])
        old_ver = old_ver or info.get("ocr_old") or ""        # 지원 최소 버전 아래 엔진 (D-138)
        if info.get("ocr_failed") and (ocr_failed is None or info["ocr_failed"][0] > ocr_failed[0]):
            ocr_failed = info["ocr_failed"]
        res["truncated"] = res["truncated"] or r["truncated"]
        if r.get("cut_files"):
            res["cut_files"] = res.get("cut_files", 0) + r["cut_files"]
        if r.get("cut_total"):
            res["cut_total"] = True
        for t, c in r["counts"].items():
            res["counts"][t] = res["counts"].get(t, 0) + c
        for g, c in r["grade_counts"].items():
            res["grade_counts"][g] = res["grade_counts"].get(g, 0) + c
        for t, c in (r.get("fp_types") or {}).items():
            res["fp_types"][t] = res["fp_types"].get(t, 0) + c
        for t, c in (r.get("dropped") or {}).items():      # 뺀 후보 사유별 개수 (D-157)
            res.setdefault("dropped", {})[t] = res.get("dropped", {}).get(t, 0) + c
        for key in ("record_combos", "masked_count", "a_count", "fp_count", "ok_count"):
            res[key] += r.get(key, 0)
        sens.update(r["sensitive"])
        if r["max_risk"] and (not res["max_risk"] or RISK_ORDER[r["max_risk"]] > RISK_ORDER[res["max_risk"]]):
            res["max_risk"] = r["max_risk"]
    res["sensitive"] = sorted(sens)
    if not res.get("dropped"):
        res.pop("dropped", None)           # 나누지 않은 결과와 같은 모양 — 뺀 후보가 없으면 칸을 두지 않음

    def cannot(msg):
        res["status"], res["message"], res["findings"] = "cannot", msg, []
        return done(_finish(res, 0))

    report.sort(key=lambda x: x[0])                       # 안의 파일 순서 (같은 파일 안의 순서는 그대로)
    zip_report = [(n, why) for _, n, why in report]
    if timeouts:
        res["ocr_timeouts"] = timeouts
    if kind == "zip" and scanned == 0:
        if zip_report:
            res["zip_skipped"] = [{"name": n, "reason": r} for n, r in zip_report[:200]]
        return cannot("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {len(zip_report)}개)" if zip_report else ""))
    if kind == "pdf" and segs == 0 and ocr_failed:
        return cannot(f"글자 없는 PDF — {ocr_failed[1]}")
    if kind in ("blocks", "video"):
        findings.sort(key=lambda x: x["_o"])
    else:
        findings.sort(key=lambda x: x.get("zi", -1))    # 안의 파일·쪽 순서 (그 안의 순서는 그대로)
    for x in findings:
        x.pop("_o", None)
    if kind == "zip":                                     # 안의 파일마다 이미 확정함
        if lay(res, findings, cap_all):
            res["truncated"] = res["cut_total"] = True
    else:
        box = _Rows(res, cap, loose, rows)
        for x in findings:
            box.add(x)
        box.close()
    pii_file(res, rows, int(settings.get("pii_file_min_rows", 10)))
    if segs == 0:
        res["message"] = "읽을 수 있는 글자가 없음"
    if kind == "video":                      # 동영상 안내('화면 N장을 …')는 부분마다 같음 — 0번 것을 씀
        res["message"] = parts[0]["_part"].get("msg", "")
    if kind == "zip":
        res["docs"] = scanned
        res["zip_skipped"] = [{"name": n, "reason": r} for n, r in zip_report[:200]]
        if zip_report:
            res["message"] = ("압축 안 파일 중 " + f"{len(zip_report)}개는 검사하지 못함 — "
                              + "; ".join(f"{n}: {r}" for n, r in zip_report[:3]) + (" 외" if len(zip_report) > 3 else ""))
    if res["truncated"]:
        cut_message(res, cap)
    pt = halt or ocr_partial({"timeouts": timeouts, "off": off, "fails": fails, "old": old_ver, "where": where, "code": codes[0] if codes else ""})
    if pt:                                   # 부분 어딘가에서 글자 인식 응답 없음·실패·끔, 낮은 엔진
        from .scanner import partial_message
        res["partial"] = pt
        partial_message(res)
    exc = settings.get("_exceptions") or {}
    note_rest(res, exc, _Sha(long_path(res["path"]), exc.get("key", "")).get)
    return done(_finish(res, 0))


def finish_group(g: dict, settings: dict, elapsed: float) -> dict:
    """나눠 검사한 묶음들을 합친다. 글자 인식 응답 없음·끔이 난 zip·PDF는 묶음별 결과를 같이 보관한다 (D-137):
    다음 검사 때 응답 없음이 난 묶음만 다시 검사하려고 (멀쩡한 묶음은 보관본을 그대로 씀)."""
    kind = kind_of(g["members"][0])
    parts = [g["results"][i] for i in range(len(g["members"]))]
    res = merge(parts, settings, elapsed, kind)
    res["took"] = round(sum(p.get("elapsed") or 0 for p in parts), 3)       # 나누지 않고 다시 읽을 때 걸릴 시간의 어림
    if kind in ("zip", "pdf") and res.get("partial"):
        res["zparts"] = [{"extra": _enc_extra(m), "res": p} for m, p in zip(g["members"], parts)]
    return res


def _enc_extra(extra: dict) -> dict:
    """묶음 설정(집합)을 저장할 수 있게 목록으로 (JSON)."""
    return {k: sorted(v) if isinstance(v, (set, frozenset)) else v for k, v in extra.items()}


def gap_plan(old: dict):
    """보관해 둔 묶음 결과 → (묶음 설정 목록, {번호: 멀쩡한 묶음 결과}). 응답 없음·끔이 난 묶음은 빠져서 다시 검사한다.
    보관본이 없으면 None."""
    zp = (old or {}).get("zparts")
    if not zp:
        return None
    members, pre = [], {}
    for i, z in enumerate(zp):
        members.append({k: (set(v) if isinstance(v, list) else v) for k, v in z["extra"].items()})
        info = z["res"].get("_part") or {}
        if _dead(z["res"]) or (z["res"].get("partial") or {}).get("reason") == "stop":
            continue                                  # 읽지 못했거나 읽다가 멈춘 묶음 (D-265)
        if int(info.get("ocr_timeouts") or 0) or int(info.get("ocr_off") or 0) or info.get("ocr_old") or info.get("ocr_fails"):
            continue                                  # 이 묶음의 글자 인식이 빠지거나 낮은 엔진 → 다시 검사
        pre[i] = z["res"]
    return members, pre


def kind_of(extra: dict) -> str:
    return ("zip" if "_zip_members" in extra else "pdf" if "_pdf_pages" in extra
            else "video" if "_video_part" in extra else "blocks")
