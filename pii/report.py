"""한 장 요약 보고서(PDF) (D-62) — 결재·보고용. A4 세로 한 쪽.

원래 값은 물론 가린 값도 넣지 않는다(건수·파일 이름·위치만). 파일별 상세는 엑셀 결과 파일을 쓴다.
"""
from __future__ import annotations

import os
import time

from . import APP_NAME, VERSION
from .legal_basis import CATEGORIES, DISCLAIMER, GUIDANCE, LAW_BASE_DATE, RISK_ORDER
from .pdfmini import Canvas

NAVY, INK, MUTED, LINE, SOFT = (22, 50, 79), (33, 37, 41), (108, 117, 125), (206, 212, 218), (244, 246, 249)
RED, AMBER, BLUE, GREEN = (192, 57, 43), (176, 108, 0), (31, 97, 141), (30, 126, 52)
STATE = {"done": "완료", "cancelled": "중지됨(멈춘 시점까지의 결과)"}


def _ts(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "-"


def _dur(s: float) -> str:
    s = int(round(s or 0))
    return f"{s // 3600}시간 {s % 3600 // 60}분" if s >= 3600 else f"{s // 60}분 {s % 60}초" if s >= 60 else f"{s}초"


def _n(v) -> str:
    return f"{int(v or 0):,}"


def top_files(scanner, n=10) -> list:
    rows = [f for f in scanner.file_rows() if f["status"] in ("detected", "need_check")]
    rows.sort(key=lambda f: (-RISK_ORDER.get(f.get("max_risk", ""), 0), -f.get("a_count", 0), -f["total"], f["path"]))
    return rows[:n]


def export_pdf(scanner, path: str):
    s = scanner.summary()
    c = Canvas()
    L, R = 40.0, Canvas.W - 40.0
    Wd = R - L

    # 머리띠
    c.rect(L, 36, Wd, 50, fill=NAVY)
    c.text(L + 16, 50, "개인정보 검사 결과 요약", 19, True, (255, 255, 255))
    sub = f"{APP_NAME} {VERSION} · 법령 기준일 {LAW_BASE_DATE}"
    c.text(R - 16 - c.width(sub, 8.5), 56, sub, 8.5, False, (220, 228, 236))
    y = 98

    # 검사 정보
    targets = s.get("targets") or []
    tgt = ", ".join(targets[:3]) + (f" 외 {len(targets) - 3}곳" if len(targets) > 3 else "")
    info = [("검사 일시", f"{_ts(s['started_at'])} ~ {_ts(s['finished_at'])} (검사 시간 {_dur(s['elapsed'])})"),
            ("검사 대상", tgt or "-"),
            ("검사 상태", STATE.get(s["state"], s["state"]) +
             (f" · 보관해 둔 결과({_ts(s['restored_at'])} 저장)" if s.get("restored_at") else "") +
             (f" · 바뀌지 않아 지난 결과를 쓴 파일 {_n(s['files_reused'])}개" if s.get("files_reused") else "")),
            ("보고서 작성", _ts(time.time()))]
    for k, v in info:
        c.text(L, y, k, 9, True, MUTED)
        c.text(L + 62, y, c.ellipsis(v, Wd - 62, 9), 9, False, INK)
        y += 15
    y += 6

    # 한 줄 결론
    found = s["files_detected"] + s["files_need_check"]
    if s["files_total"] == 0:
        head, col = "검사할 수 있는 파일이 없었습니다", MUTED
    elif found:
        head, col = f"{_n(s['files_total'])}개 파일 중 {_n(found)}개에서 개인정보 발견", RED
    else:
        head, col = f"{_n(s['files_total'])}개 파일에서 개인정보가 발견되지 않았습니다", GREEN
    c.text(L, y, head, 14, True, col)
    y += 28

    # 핵심 수치
    kpis = [("검사한 파일", s["files_total"], INK), ("검출 파일", s["files_detected"], RED),
            ("확인 필요", s["files_need_check"], AMBER), ("검사 못함", s["files_skipped"], BLUE),
            ("고유식별정보", s.get("a_total", 0), RED),
            ("조치·예외", (s.get("files_removed") or 0) + (s.get("files_excepted") or 0), GREEN)]
    gap = 6
    bw = (Wd - gap * (len(kpis) - 1)) / len(kpis)
    for i, (k, v, colr) in enumerate(kpis):
        x = L + i * (bw + gap)
        c.rect(x, y, bw, 44, fill=SOFT, stroke=LINE)
        c.text(x + 8, y + 7, k, 8, False, MUTED)
        c.text(x + 8, y + 20, _n(v), 15, True, colr)
    y += 56
    c.text(L, y, f"검출 {_n(s['findings_total'])}건 (확실 {_n(s['by_grade']['sure'])} · 가능성 높음 "
                 f"{_n(s['by_grade']['likely'])} · 의심 {_n(s['by_grade']['suspect'])}) · 서로 다른 값 "
                 f"{_n(s.get('distinct_values'))}개 · 이미 가려진 값 {_n(s['masked_total'])}건(검출에서 뺌)", 8.5, False, MUTED)
    y += 13
    c.text(L, y, f"조치 현황: 조치 완료 {_n(s.get('files_removed'))}개 · 예외 {_n(s.get('files_excepted'))}개 · "
                 f"오탐 처리 {_n(s.get('fp_total'))}건 (자세한 내용은 엑셀 '조치 이력' 시트)", 8.5, False, MUTED)
    # 검사하지 못한 범위 — 결재용 한 장에서 결과를 과대평가하지 않게 (D-119 B6)
    scope = [f"검사 못함 {_n(s['files_skipped'])}개" + (f"(DRM·암호화 {_n(s['files_protected'])}" + (f", 그중 암호화 보관본 {_n(s['files_vault'])}" if s.get("files_vault") else "") + ")"
                                                         if s.get("files_protected") else ""),
             f"일부만 검사 {_n(s.get('files_partial'))}개",
             f"열지 못한 폴더 {_n(s.get('unreadable_dirs_total'))}개",
             f"형식 설정으로 뺀 파일 {_n(s.get('skipped_by_type_total'))}개"]
    y += 13
    c.text(L, y, c.ellipsis("검사 범위: " + " · ".join(scope) + " (목록은 엑셀 '파일별 결과'·'검사 못한 폴더' 시트)", Wd, 8.5),
           8.5, False, MUTED)
    if s.get("ok_total"):                  # 사람 검토 결과 (D-84)
        y += 13
        c.text(L, y, f"사람 검토: 개인정보 맞음으로 확인 {_n(s.get('ok_total'))}건 (등급은 프로그램 판정 그대로, "
                     f"엑셀 '상세' 시트의 '검토 결과' 열)", 8.5, False, MUTED)
    y += 20

    # 분류별 · 항목별 (두 칸)
    col_w = (Wd - 16) / 2
    c.text(L, y, "분류별 건수", 10.5, True, NAVY)
    c.text(L + col_w + 16, y, "항목별 건수 (많은 순)", 10.5, True, NAVY)
    y += 17
    c.line(L, y, L + col_w, y, NAVY, 0.8)
    c.line(L + col_w + 16, y, R, y, NAVY, 0.8)
    cats = [(k, s["by_category"][k]) for k in ("A", "B", "C", "D", "E", "X") if s["by_category"].get(k)]
    types = s["by_type"][:8]
    rows = max(len(cats), len(types), 1)
    for i in range(rows):
        ry = y + 5 + i * 13
        if i < len(cats):
            k, v = cats[i]
            c.text(L + 2, ry, f"{k}  {CATEGORIES[k]['name']}", 9, False, INK)
            c.text(L + col_w - 120, ry, f"위험도 {CATEGORIES[k]['risk']}", 8.5, False, MUTED)
            c.text(L + col_w - 2 - c.width(_n(v), 9, True), ry, _n(v), 9, True, INK)
        if i < len(types):
            t = types[i]
            x0 = L + col_w + 16
            c.text(x0 + 2, ry, f"{t['name']}", 9, False, INK)
            c.text(x0 + 140, ry, t["category"], 8.5, False, MUTED)
            c.text(R - 2 - c.width(_n(t["count"]), 9, True), ry, _n(t["count"]), 9, True, INK)
    if not cats:
        c.text(L + 2, y + 5, "검출 없음", 9, False, MUTED)
    y += 5 + rows * 13 + 4
    if len(s["by_type"]) > 8:
        c.text(L + col_w + 18, y, f"그 밖의 항목 {len(s['by_type']) - 8}개는 엑셀 '요약' 시트 참고", 8, False, MUTED)
        y += 12
    y += 10

    # 다음에 할 일
    todo = []
    if s.get("rrn_total"):
        todo.append(GUIDANCE["rrn"])
    if s.get("ab_total"):
        todo.append(GUIDANCE["ab"])
    if s.get("sensitive_files"):
        todo.append(GUIDANCE["sensitive"])
    if s["findings_total"] and not s["by_grade"]["sure"] and not s["by_grade"]["likely"]:
        todo.append(GUIDANCE["suspect_only"])
    if s["files_skipped"]:
        todo.append((f"검사하지 못한 파일 {_n(s['files_skipped'])}개(DRM·암호·손상 등)는 따로 확인하세요."
                     + (f" DRM으로 읽지 못한 파일 {_n(s['files_protected'])}개는 PI-Scan을 DRM 허용 프로그램으로 등록하면 검사할 수 있습니다."
                        if s.get("files_protected") else ""), ""))
    if s.get("files_partial"):
        todo.append((f"일부만 검사한 파일 {_n(s['files_partial'])}개(끝까지 읽지 못함·동영상 글자 인식 상한·글자 인식 실패나 응답 없음)는 "
                     "프로그램에서 이유를 확인하고 다시 검사하세요.", ""))
    if not s["findings_total"]:
        todo.append(GUIDANCE["clean"])
    todo_lines = [c.wrap(t + (f" ({law})" if law else ""), Wd - 14, 9) for t, law in todo[:5]]
    todo_h = 17 + sum(len(x) * 12.5 + 2 for x in todo_lines)
    fy = Canvas.H - 112                       # 확인란 위치
    room = fy - 14 - todo_h - (y + 17 + 17 + 14 + 12)
    n_top = max(1, min(10, int(room // 15)))   # 자리가 모자라면 1줄까지 줄임 (3차 검토 S-2 — 전에는 최소 3줄)

    # 위험도 높은 파일
    tops = top_files(scanner, n_top)
    c.text(L, y, f"위험도 높은 파일 (상위 {n_top}개)", 10.5, True, NAVY)
    y += 17
    cols = [("번호", 24), ("파일 이름", 150), ("폴더", 165), ("주요 항목", 110), ("검출", 34), ("상태", Wd - 483)]
    c.rect(L, y, Wd, 17, fill=SOFT)
    x = L
    for name, w in cols:
        c.text(x + 4, y + 4, name, 8.5, True, MUTED)
        x += w
    y += 17
    if not tops:
        c.text(L + 4, y + 5, "개인정보가 검출된 파일이 없습니다.", 9, False, MUTED)
        y += 20
    from .detectors import TYPE_NAMES, catalog
    cat_of = {t["id"]: t["category"] for t in catalog()}
    for i, f in enumerate(tops, 1):
        main = sorted(f["counts"].items(), key=lambda kv: (cat_of.get(kv[0], "Z"), -kv[1]))[:2]   # 위험도 높은 항목 먼저 (D-119 A3)
        vals = [str(i), f["name"], os.path.dirname(f["path"]),
                ", ".join(f"{TYPE_NAMES.get(t, t)} {n}" for t, n in main), _n(f["total"]), f["status_label"]]
        x = L
        for (name, w), v in zip(cols, vals):
            colr = RED if name == "상태" and f["status"] == "detected" else AMBER if name == "상태" else INK
            c.text(x + 4, y + 4, c.ellipsis(v, w - 8, 8.5, middle=name in ("파일 이름", "폴더")), 8.5, False, colr)
            x += w
        y += 15
        c.line(L, y, R, y, LINE, 0.4)
    more = found - len(tops)
    if more > 0:
        c.text(L + 4, y + 4, f"그 밖에 {_n(more)}개 파일 — 엑셀 결과 파일 '파일별 결과' 시트 참고", 8, False, MUTED)
        y += 14
    y += 12

    c.text(L, y, "다음에 할 일", 10.5, True, NAVY)
    y += 17
    for n, lines in enumerate(todo_lines):
        if y + len(lines) * 12.5 > fy - 8:     # 확인란과 겹치면 남은 안내는 한 줄로 갈음 (S-2 안전장치)
            c.text(L + 12, y, f"나머지 안내 {len(todo_lines) - n}개는 엑셀 결과 파일 '요약' 시트를 참고하세요.", 9, False, MUTED)
            break
        for j, line in enumerate(lines):
            if j == 0:
                c.text(L + 2, y, "•", 9, True, NAVY)
            c.text(L + 12, y, line, 9, False, INK)
            y += 12.5
        y += 2

    # 확인란과 아래 안내 (쪽 아래에 고정)
    c.line(L, fy, R, fy, LINE, 0.6)
    c.text(L, fy + 12, "확인자", 9, True, MUTED)
    c.line(L + 40, fy + 24, L + 200, fy + 24, MUTED, 0.5)
    c.text(L + 204, fy + 12, "(서명)", 9, False, MUTED)
    c.text(L + 290, fy + 12, "확인일", 9, True, MUTED)
    c.text(L + 330, fy + 12, "        년        월        일", 9, False, MUTED)
    ny = fy + 40
    note = ("이 보고서에는 개인정보의 원래 값과 가린 값이 들어 있지 않습니다(건수·파일 이름·위치만). "
            "파일 이름에 개인정보가 들어 있을 수 있으니 보고서를 다룰 때 주의하세요. " + DISCLAIMER)
    for line in c.wrap(note, Wd, 7.5):
        c.text(L, ny, line, 7.5, False, MUTED)
        ny += 10.5
    c.save(path)
