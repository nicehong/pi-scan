"""PI-Scan 명령줄 검사 (테스트·자동화용).

    python cli.py 검사경로 [검사경로 ...] -o result.xlsx [--min-grade suspect|likely|sure] [--workers N]

끝날 때 돌려주는 값(결과 코드, 배치 파일의 %ERRORLEVEL%·셸의 $?) — D-57:
    0  개인정보를 찾지 못함 (검사 못한 파일이 있어도 0 — 화면 출력·결과 파일에 수가 나옴)
    1  개인정보를 찾음 (검출 또는 확인 필요 파일이 1개 이상)
    2  검사를 끝내지 못함 (잘못된 경로·옵션, 결과 저장 실패, 예상 못한 오류)
"""
from __future__ import annotations

import argparse
import multiprocessing
import sys
import time

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


EXIT_CLEAN, EXIT_FOUND, EXIT_ERROR = 0, 1, 2


def main(argv=None) -> int:
    try:
        from pii.tempfiles import cleanup_orphans
        cleanup_orphans()                        # 강제 종료로 남은 임시 폴더(꺼낸 원본) 지우기 (D-103)
    except Exception:
        pass
    try:
        return _main(argv)
    except SystemExit as e:                      # argparse 의 잘못된 옵션 등
        return EXIT_ERROR if e.code not in (0, None) else EXIT_CLEAN
    except Exception as e:                       # 예상 못한 오류도 결과 코드로 알린다
        print(f"오류로 검사를 끝내지 못했습니다: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR


def _main(argv=None) -> int:
    from pii import APP_NAME, VERSION
    from pii.applog import setup_logging
    from pii.exporter import export
    from pii.scanner import Scanner
    from pii.settings import ALL_TYPES, load

    ap = argparse.ArgumentParser(prog="cli.py", description=f"{APP_NAME} {VERSION} 개인정보 탐지 (명령줄)")
    ap.add_argument("paths", nargs="+", help="검사할 파일 또는 폴더")
    ap.add_argument("-o", "--output", help="결과 저장 파일 (.xlsx / .csv / .json / .pdf 한 장 요약)")
    ap.add_argument("--min-grade", choices=["suspect", "likely", "sure"], help="결과에 남길 최소 등급")
    ap.add_argument("--workers", type=int, help="작업자 수 (기본: 자동)")
    ap.add_argument("--types", help="검사할 항목 ID (쉼표 구분). 예: rrn,mobile,email")
    ap.add_argument("--no-ocr", action="store_true", help="이미지 속 글자 읽기 끄기")
    ap.add_argument("--no-subfolders", action="store_true", help="하위 폴더 검사 안 함")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args(argv)
    import os
    missing = [p for p in a.paths if not os.path.exists(p)]
    if missing:
        print("찾을 수 없는 경로: " + ", ".join(missing), file=sys.stderr)
        return EXIT_ERROR

    setup_logging()
    s = load()
    if a.min_grade:
        s["min_grade"] = a.min_grade
    # 잘못된 옵션은 검사 전에 막는다 (3차 검토 B-5): 전에는 --types 를 모두 잘못 쓰면 아무것도 검사하지 않고 0(없음)
    if a.workers is not None:
        if a.workers < 1:
            print("--workers 는 1 이상이어야 합니다", file=sys.stderr)
            return EXIT_ERROR
        s["workers"] = a.workers
    if a.types is not None:
        raw = [t.strip() for t in a.types.split(",") if t.strip()]
        bad = [t for t in raw if t not in ALL_TYPES]
        if bad or not raw:
            print(f"알 수 없는 항목 ID: {', '.join(bad) or '(비어 있음)'}\n쓸 수 있는 항목: {', '.join(ALL_TYPES)}", file=sys.stderr)
            return EXIT_ERROR
        s["enabled_types"] = raw
    if a.output:
        from pii.exporter import check_export_path
        try:
            check_export_path(a.output)            # 형식·저장 폴더를 검사 전에 확인 — 오래 검사한 뒤 저장에서 실패하지 않게
        except (ValueError, FileNotFoundError) as e:
            print(str(e), file=sys.stderr)
            return EXIT_ERROR
    if a.no_ocr:
        s["ocr_enabled"] = False
    if a.no_subfolders:
        s["include_subfolders"] = False

    sc = Scanner()
    sc.start(a.paths, s)
    try:
        while sc.running:
            if not a.quiet:
                p = sc.progress()
                print(f"\r[{p['state']}] {p['done']}/{p['total']} 파일, 검출 {p['findings']}건   ", end="", flush=True)
            time.sleep(0.2)
    except KeyboardInterrupt:                      # Ctrl+C: 작업자를 끝내고 임시 폴더를 정리한 뒤 결과 코드 2 (B-5)
        sc.cancel()
        sc.wait(15)
        print("\n사용자가 검사를 중지했습니다.", file=sys.stderr)
        return EXIT_ERROR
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
    if sm.get("state") == "cancelled":
        return EXIT_ERROR
    found = sm["files_detected"] + sm["files_need_check"]
    print(f"결과 코드: {EXIT_FOUND if found else EXIT_CLEAN} ({'개인정보 있음' if found else '개인정보 없음'})")
    return EXIT_FOUND if found else EXIT_CLEAN


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
