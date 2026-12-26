"""검사 결과 저장: 엑셀·CSV·JSON (설계서 7.1).

결과 파일에는 원문 값을 넣지 않고 가린 값과 위치만 저장한다 (결과 파일이 새 개인정보파일이 되지 않게 함).
"""
from __future__ import annotations

import csv
import os
import re
import json
import time

from . import APP_NAME, VERSION
from .detectors import TYPE_MAP, TYPE_NAMES
from .legal_basis import CATEGORIES, LAW_BASE_DATE, LAW_TABLE, LAW_VERSIONS, type_basis
from .settings import GRADE_LABEL, GRADE_SYMBOL

DETAIL_COLS = ["번호", "파일", "항목", "분류", "위험도", "등급", "위치", "가린 값", "같은 값 반복 수(이 파일)",
               "같은 값이 있는 다른 파일 수", "근거", "민감정보 표지", "결합 판단", "근거 조문", "처리 상태", "검토 결과"]


_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)*")
_LEAD = " \t\r\n\x0b\x0c"


def _safe(v):
    """스프레드시트 수식으로 해석되지 않게 한다 (CSV 인젝션 방어, D-123 ⑥ 보완).
    '=', '+', '-', '@'로 시작하거나, 그 앞에 공백·탭·줄바꿈 같은 글자가 붙은 값, 탭·줄바꿈으로 시작하는 값은 앞에 작은따옴표(')를 붙인다.
    정상적인 음수(-5, -3.2)와 '010-5234-5678' 같은 값은 그대로. 전에는 '-1+1'(숫자로 시작하는 음수 모양 수식)과
    '\t=1+1'·' =1+1'이 그대로 나갔음."""
    if not isinstance(v, str) or not v:
        return v
    if v[0] in "\t\r\n":
        return "'" + v
    s = v.lstrip(_LEAD)
    if s[:1] in ("=", "+", "@"):
        return "'" + v
    if s[:1] == "-" and not (s is v and _NUMBER.fullmatch(v)):
        return "'" + v
    return v


def _ts(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else ""


def detail_rows(scanner):
    """상세는 한 줄에 검출 하나(묶지 않음). 같은 값 반복 수는 값 지문으로 센다 (BACKLOG B-01, 원문 미사용)."""
    n = 0
    vidx = scanner._value_index()
    for f in scanner.files:
        for x in f["findings"]:
            n += 1
            cat = x["category"]
            per = {} if x.get("fp") else scanner.value_files(vidx, scanner._gkey(x))
            yield [n, f["path"], x["type_name"], f"{cat} {CATEGORIES[cat]['name']}", x["risk"],
                   f"{GRADE_SYMBOL[x['grade']]} {GRADE_LABEL[x['grade']]}", x["location"], x["masked"],
                   per.get(f["index"], 0) or "", sum(1 for i in per if i != f["index"]) or "",
                   ", ".join(x["evidence"]), ", ".join(x["sensitive_tags"]),
                   "결합 식별 가능" if x["combo"] else "", type_basis(x["type_id"]), x.get("fp", ""),
                   x.get("ok") or ("오탐" if x.get("fp") else "검토 전")]       # 사람 검토 결과 (D-84)


def unread_rows(scanner):
    """읽지 못한 부분 [파일, 위치, 구분, 사유] — 압축·메일 안에서 검사하지 못한 파일(D-219), 글자 인식이 실패한 쪽 등(D-222)"""
    for f in scanner.files:
        for z in f.get("zip_skipped") or []:
            yield [f["path"], z["name"], "검사하지 못함", z["reason"]]
        pt = f.get("partial") or {}
        if pt:
            why = {"ocr_timeout": "글자 인식 응답 없음", "ocr_fail": "글자 인식 실패 등으로 읽지 못함", "ocr_off": "검사 중 글자 인식을 끔",
                   "ocr_old": "글자 인식 엔진이 지원 최소 버전 아래"}.get(pt.get("reason"), "글자 인식 상한에 닿음")
            if pt.get("why"):
                why = f"끝까지 읽지 못함 — {pt['why']}"
            if pt.get("code"):
                why += f" ({pt['code']})"
            for w in pt.get("where") or [""]:
                yield [f["path"], w, "일부만 검사", why]


def _note(f) -> str:
    """비고: 상태 안내와, 연결 폴더로 이어진 곳에서 찾은 파일의 실제 위치 (D-247), 함께 검사한 조각 압축의 수 (D-254)"""
    return " · ".join(x for x in (f["message"] if f["status"] != "cannot" else "",
                                  f"조각으로 나눈 압축 — 조각 {f['pieces']}개를 함께 검사함" if f.get("pieces") else "",
                                  f"연결 폴더로 이어진 곳의 파일 — 실제 위치: {f['real_path']}" if f.get("real_path") else "") if x)


def file_rows(scanner, type_ids):
    for f in scanner.file_rows():
        g = f["grade_counts"]
        yield ([f["path"], f["name"], f.get("format", ""), f["status_label"], f["total"]] +
               [f["counts"].get(t, 0) for t in type_ids] +
               [g["sure"], g["likely"], g["suspect"], f["masked_count"], f["record_combos"],
                ("예 (" + f.get("pii_file_reason", "") + ")") if f["is_pii_file"] else "아니오",
                ", ".join(f["sensitive"]), f["max_risk"], f["message"] if f["status"] == "cannot" else "",
                _note(f), f["size"], f["elapsed"]])


def summary_rows(scanner):
    s = scanner.summary()
    rows = [["검사 일시", f"{_ts(s['started_at'])} ~ {_ts(s['finished_at'])}"],
            ["검사 대상", "; ".join(s["targets"])],
            ["검사 상태", {"done": "완료", "cancelled": "중지됨(부분 결과)"}.get(s["state"], s["state"])],
            ["검사한 파일", s["files_total"]], ["검출 파일", s["files_detected"]],
            ["확인 필요 파일(의심만 있음)", s["files_need_check"]], ["검사 못한 파일", s["files_skipped"]],
            ["미검출 파일", s["files_clean"]], ["개인정보 검출 건수", s["findings_total"]],
            ["  서로 다른 값 (상세 기록분 기준, 같은 값 반복은 하나로 셈)", s.get("distinct_values", 0)],
            ["  확실", s["by_grade"]["sure"]], ["  가능성 높음", s["by_grade"]["likely"]],
            ["  의심", s["by_grade"]["suspect"]],
            ["가려진 값(조치 완료로 보임, 검출 건수 제외)", s["masked_total"]],
            ["개인정보파일 가능성 파일", s["pii_files"]],
            ["민감정보 동반 파일", s["sensitive_files"]],
            ["상세 기록 상한에 걸린 파일", s["truncated_files"]],
            ["DRM·암호화로 읽지 못한 파일",
             f"{s.get('files_protected', 0)} (그중 PI-Scan 암호화 보관본 {s['files_vault']}개)"
             if s.get("files_vault") else s.get("files_protected", 0)],
            ["열지 못한 폴더 (권한 없음 등)", s.get("unreadable_dirs_total", 0)],
            ["검사하지 않은 동영상", s.get("files_video", 0)],
            ["파일 형식 설정으로 건너뛴 파일", s.get("skipped_by_type_total", 0)
             if not s.get("skipped_by_type") else f"{s['skipped_by_type_total']} (" + ", ".join(f"{x['name']} {x['count']}" for x in s["skipped_by_type"]) + ")"],
            ["조치 완료 파일 (삭제·휴지통·암호화 보관)", s.get("files_removed", 0)],
            ["예외 파일 (보관 근거·파일 전체 오탐)", s.get("files_excepted", 0)],
            ["오탐 처리 건수 (검출 건수에서 뺌)", s.get("fp_total", 0)],
            ["사람 검토 '개인정보 맞음' 건수", s.get("ok_total", 0)], [], ["분류별 건수", ""]]
    for c in ("A", "B", "C", "D", "E", "X"):
        if s["by_category"].get(c):
            rows.append([f"  {c} {CATEGORIES[c]['name']} (위험도 {CATEGORIES[c]['risk']})", s["by_category"][c]])
    rows += [[], ["항목별 건수", ""]]
    rows += [[f"  {t['name']}", t["count"]] for t in s["by_type"]]
    # 설명 가능성 (D-157): 번호 모양은 맞지만 문맥으로 검출하지 않은 후보 — 사유별 개수만, 값·위치는 남기지 않음
    dr = s.get("dropped_by_reason") or {}
    rows += [[], ["검출하지 않고 뺀 후보 (사유별 개수 — 값·위치는 기록하지 않음, 한 값을 여러 항목이 각각 뺐으면 따로 셈)", sum(dr.values())]]
    rows += [[f"  {k}", v] for k, v in dr.items()] or [["  없음", 0]]
    rows += [[], ["안내", "결과 파일에는 원문 값이 없고 가린 값과 위치만 들어 있습니다. 파일별 상세는 최대 "
                  f"{scanner.options.get('max_findings_per_file', 2000):,}건까지(압축·메일은 안의 파일마다) 기록하고 건수는 끝까지 집계합니다."]]
    return rows


def scan_scope(scanner):
    """이번 검사 대상(검사한 파일·고른 폴더 아래)인지 판정하는 함수 (3차 검토 U-2) — 결과 파일에 다른 업무의 파일 이름이
    함께 나가지 않게. 내보낼 때마다 새로 만든다(같은 검사기로 다음 검사를 하면 대상이 바뀜). 경로는 대소문자·구분자를 맞춤."""
    norm = lambda p: os.path.normcase(os.path.abspath(p))   # noqa: E731
    files = {norm(f["path"]) for f in scanner.files}
    targets = [norm(t).rstrip(os.sep) for t in (scanner.targets or [])]
    sub = scanner.options.get("include_subfolders", True)

    def inside(path: str) -> bool:
        if not path:
            return False
        p = norm(path)
        return p in files or any(
            p == t or (p.startswith(t + os.sep) and (sub or os.path.dirname(p).rstrip(os.sep) == t))
            for t in targets
        )
    return inside


def export_xlsx(scanner, path: str):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook(write_only=True)
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="16324F")

    def sheet(title, header, rows, widths):
        ws = wb.create_sheet(title)
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i) if i < 26 else "A" + chr(65 + i - 26)].width = w
        ws.freeze_panes = "A2"
        if header:
            cells = []
            from openpyxl.cell import WriteOnlyCell
            for h in header:
                c = WriteOnlyCell(ws, value=h)
                c.font, c.fill = head_font, head_fill
                c.alignment = Alignment(vertical="center")
                cells.append(c)
            ws.append(cells)
        for r in rows:
            ws.append([_safe(v) for v in r])
        return ws

    sheet("요약", ["구분", "값"], summary_rows(scanner), [44, 90])
    s = scanner.summary()
    type_ids = [t["id"] for t in s["by_type"]]
    sheet("파일별 결과",
          ["경로", "파일 이름", "형식", "상태", "검출 건수"] + [TYPE_NAMES[t] for t in type_ids] +
          ["확실", "가능성 높음", "의심", "가려진 값", "결합 식별 레코드", "개인정보파일 가능성", "민감정보 동반",
           "최고 위험도", "검사 못한 사유", "비고", "크기(바이트)", "처리 시간(초)"],
          file_rows(scanner, type_ids), [60, 28, 10, 10, 10] + [12] * len(type_ids) + [8, 10, 8, 10, 14, 30, 16, 10, 30, 30, 14, 12])
    sheet("상세", DETAIL_COLS, detail_rows(scanner), [7, 60, 14, 18, 10, 14, 36, 24, 12, 12, 60, 16, 14, 50, 30, 24])
    try:
        from .actions import history
        inside = scan_scope(scanner)
        hist = [h for h in reversed(history()) if inside(h.get("path", ""))]
    except Exception:
        hist = []
    sheet("조치 이력", ["일시", "사용자", "조치", "파일", "결과", "내용"],
          ([h["at"], h["user"], h["label"], h["path"], h["result"], h["detail"]] for h in hist) if hist else [["(없음)"]],
          [20, 14, 22, 70, 10, 50])
    sheet("검사 못한 폴더", ["폴더", "사유"],
          ([d["path"], d["reason"]] for d in scanner.unreadable_dirs) if scanner.unreadable_dirs
          else [["(없음)", ""]], [90, 30])
    sheet("검사 못한 부분", ["파일", "안의 파일·쪽", "구분", "사유"], list(unread_rows(scanner)) or [["(없음)", "", "", ""]], [60, 70, 16, 60])
    law = [[a, b, c] for a, b, c in LAW_TABLE] + [[], ["항목", "근거 조문 요지", "분류"]]
    law += [[TYPE_NAMES[t.id], type_basis(t.id), f"{t.category} {CATEGORIES[t.category]['name']}"] for t in TYPE_MAP.values()]
    law += [[], ["법령 기준일", LAW_BASE_DATE, LAW_VERSIONS]]
    sheet("법적 근거", ["근거", "요지", "설계 반영"], law, [36, 90, 50])
    opt = scanner.options
    conf = [["앱", f"{APP_NAME} {VERSION}"], ["법령 기준일", LAW_BASE_DATE]]
    for k, v in ((k, v) for k, v in opt.items() if not k.startswith("_")):
        if k == "enabled_types":
            v = ", ".join(TYPE_NAMES.get(t, t) for t in v)
        elif isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        conf.append([k, v])
    sheet("검사 설정", ["항목", "값"], conf, [26, 100])
    wb.save(path)


def _write_csv_rows(path: str, rows):
    """CSV 쓰기 — 칸마다 수식 방어(_safe). 첫 줄은 머리줄로 그대로."""
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        for i, r in enumerate(rows):
            w.writerow(r if i == 0 else [_safe(v) for v in r])


def _write_xlsx_rows(path: str, rows):
    """엑셀 한 시트 쓰기(시험·간단 내보내기용) — export_xlsx와 같은 수식 방어."""
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("결과")
    for i, r in enumerate(rows):
        ws.append(r if i == 0 else [_safe(v) for v in r])
    wb.save(path)


def export_csv(scanner, path: str):
    rows = list(detail_rows(scanner))
    # 읽지 못한 부분은 검출 줄 뒤에 — CSV 만 받아 보면 빠진 파일을 알 수 없었음 (D-219)
    for n, (outer, inner, kind, why) in enumerate(unread_rows(scanner), len(rows) + 1):
        rows.append([n, outer, kind, "", "", "", inner, "", "", "", why] + [""] * (len(DETAIL_COLS) - 11))
    # 연결 폴더로 이어진 곳의 파일은 실제 위치를 맨 끝에 (D-247)
    for n, f in enumerate((f for f in scanner.files if f.get("real_path") and f["status"] in ("detected", "need_check")), len(rows) + 1):
        rows.append([n, f["path"], "실제 위치", "", "", "", f["real_path"], "", "", "", "연결 폴더로 이어진 곳의 파일"] + [""] * (len(DETAIL_COLS) - 11))
    _write_csv_rows(path, [DETAIL_COLS] + rows)


def _strip(f: dict) -> dict:
    """내부 값(값 지문 등)은 결과 파일에 넣지 않는다. zparts: 나눠 검사한 부분의 보관본 — 그 안에도 값 지문이 있다 (D-257).
    hid: 검사할 때 뺀 줄 — 결과에 없는 것이므로 내보내지 않는다. 수는 dropped 에 있다 (D-264)."""
    g = {k: v for k, v in f.items() if k not in ("sha", "exc_sig", "zparts", "type_rows", "hid", "hid_more", "rest", "took")}
    g["findings"] = [{k: v for k, v in x.items() if k not in ("vh", "gone")} for x in f.get("findings", [])]
    return g


def export_json(scanner, path: str):
    data = {"app": f"{APP_NAME} {VERSION}", "law_base_date": LAW_BASE_DATE, "summary": scanner.summary(),
            "files": [_strip(f) for f in scanner.files], "unreadable_dirs": list(scanner.unreadable_dirs)}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def export_pdf(scanner, path: str):
    """한 장 요약 보고서 (D-62)."""
    from .report import export_pdf as _pdf
    _pdf(scanner, path)


EXPORTERS = {"xlsx": export_xlsx, "csv": export_csv, "json": export_json, "pdf": export_pdf}


def check_export_path(path: str, fmt: str | None = None) -> tuple:
    """저장 경로를 검사 전에 확인한다 (3차 검토 B-5): 형식(.xlsx·.csv·.json·.pdf)과 저장할 폴더가 있는지.
    형식은 파일 이름의 확장자로만 본다 — 전에는 'C:\\v1.0\\result'의 '0\\result'를 형식으로 오인했음."""
    ext = os.path.splitext(os.path.basename(path))[1].lower().lstrip(".")
    fmt = (fmt or ext).lower()
    if fmt not in EXPORTERS:
        raise ValueError(f"지원하지 않는 결과 파일 형식입니다: {fmt or '(확장자 없음)'} (.xlsx, .csv, .json, .pdf 중 하나)")
    if not path.lower().endswith("." + fmt):
        path += "." + fmt
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        raise FileNotFoundError(f"결과를 저장할 폴더가 없습니다: {parent}")
    return path, fmt


def export(scanner, path: str, fmt: str | None = None) -> str:
    path, fmt = check_export_path(path, fmt)
    EXPORTERS[fmt](scanner, path)
    return path
