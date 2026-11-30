"""PI-Scan 명령줄 검사 (테스트·자동화용).

    python cli.py 검사경로 [검사경로 ...] -o result.xlsx [--min-grade suspect|likely|sure] [--workers N]
"""
from __future__ import annotations

import argparse
import multiprocessing
import sys
import time

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


def main(argv=None) -> int:
    from pii import APP_NAME, VERSION
    from pii.applog import setup_logging
    from pii.exporter import export
    from pii.scanner import Scanner
    from pii.settings import ALL_TYPES, load

    ap = argparse.ArgumentParser(prog="cli.py", description=f"{APP_NAME} {VERSION} 개인정보 탐지 (명령줄)")
    ap.add_argument("paths", nargs="+", help="검사할 파일 또는 폴더")
    ap.add_argument("-o", "--output", help="결과 저장 파일 (.xlsx / .csv / .json)")
    ap.add_argument("--min-grade", choices=["suspect", "likely", "sure"], help="결과에 남길 최소 등급")
    ap.add_argument("--workers", type=int, help="작업자 수 (기본: 자동)")
    ap.add_argument("--types", help="검사할 항목 ID (쉼표 구분). 예: rrn,mobile,email")
    ap.add_argument("--no-ocr", action="store_true", help="이미지 속 글자 읽기 끄기")
    ap.add_argument("--no-subfolders", action="store_true", help="하위 폴더 검사 안 함")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args(argv)

    setup_logging()
    s = load()
    if a.min_grade:
        s["min_grade"] = a.min_grade
    if a.workers:
        s["workers"] = a.workers
    if a.types:
        s["enabled_types"] = [t.strip() for t in a.types.split(",") if t.strip() in ALL_TYPES]
    if a.no_ocr:
        s["ocr_enabled"] = False
    if a.no_subfolders:
        s["include_subfolders"] = False

    sc = Scanner()
    sc.start(a.paths, s)
    while sc.running:
        if not a.quiet:
            p = sc.progress()
            print(f"\r[{p['state']}] {p['done']}/{p['total']} 파일, 검출 {p['findings']}건   ", end="", flush=True)
        time.sleep(0.2)
    sc.wait()
    sm = sc.summary()
    if not a.quiet:
        print()
    print(f"검사 완료: 파일 {sm['files_total']}개 중 {sm['files_detected']}개 검출, 확인 필요 {sm['files_need_check']}개, "
          f"검사 못함 {sm['files_skipped']}개 / 검출 {sm['findings_total']}건 ({sm['elapsed']}초)")
    for t in sm["by_type"]:
        print(f"  - {t['name']}: {t['count']}건")
    if sm["masked_total"]:
        print(f"  (가려진 값 {sm['masked_total']}건은 검출 건수에서 제외)")
    if a.output:
        out = export(sc, a.output)
        print(f"결과 저장: {out}")
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
