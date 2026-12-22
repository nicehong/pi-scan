"""성능 측정 — 설계서 5.5

    python tests/perf.py [--keep] [--docs N] [--out 파일]

    --docs N : 문서 파일 수(기본 1000). 목표 시간은 1,000개 5분에 비례해 줄인다.
    --out    : 결과를 쓸 파일(기본 docs/PERF.md). GitHub Windows 빌드는 build/perf_windows.md 에 쓴다 (BACKLOG B-04).

1) CSV 10만 행 × 20열 (목표 30초 이내)
2) 문서 파일 1,000개(평균 약 1MB) 폴더 (목표 5분 이내, 4코어 기준)
3) 최대 메모리 (목표 2GB 이하, 주 프로세스 + 작업자 합계)
결과는 docs/PERF.md 에 기록한다. 데이터는 tests/perf_data 에 만들고 끝나면 지운다(--keep 이면 남김).
"""
from __future__ import annotations

import os
import platform
import random
import shutil
import sys
import threading
import time
import zipfile

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = os.path.join(ROOT, "tests", "perf_data")
R = random.Random(5)


def mob():
    return f"010-{R.randint(2000, 9999)}-{R.randint(0, 9999):04d}"


FILLER = "업무 협조 요청에 따라 관련 자료를 정리하여 보고드립니다. 일정은 2026-12-01 이며 예산은 1,200,000원입니다. "


def make_csv(path, rows=100_000, cols=20):
    hdr = ["번호", "성명", "휴대전화", "이메일"] + [f"항목{i}" for i in range(5, cols + 1)]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(hdr) + "\n")
        for i in range(1, rows + 1):
            vals = [str(i), "김민준", mob(), f"user{i}@example.com"] + [f"값{i % 97}-{j}" for j in range(5, cols + 1)]
            fh.write(",".join(vals) + "\n")


def _zip_doc(path, files: dict, image_bytes: int):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
        if image_bytes:
            z.writestr(zipfile.ZipInfo("media/image1.png"), os.urandom(image_bytes))   # 압축되지 않는 그림 자리


def _paras(chars):
    out, size = [], 0
    while size < chars:
        t = f"{FILLER} 문서 {R.random():.8f} " + (f"담당 연락처 {mob()}" if R.random() < 0.03 else "")
        out.append(t)
        size += len(t)
    return out


def make_docs(folder, n=1000, avg_mb=1.0):
    """업무 폴더와 비슷하게 7개 형식을 섞는다. 문서형 파일은 글자 약 15만 자 + 그림으로 약 1MB."""
    os.makedirs(folder, exist_ok=True)
    target = int(avg_mb * 1024 * 1024)
    kinds = ("txt", "csv", "docx", "xlsx", "pdf", "pptx", "hwpx")
    for i in range(n):
        kind = kinds[i % len(kinds)]
        p = os.path.join(folder, f"doc{i:04d}.{kind}")
        if kind == "txt":
            with open(p, "w", encoding="utf-8") as fh:
                size = 0
                while size < target:
                    line = (FILLER * 3 + (f" 연락처 {mob()}" if R.random() < 0.02 else "")) + "\n"
                    fh.write(line)
                    size += len(line.encode())
        elif kind == "csv":
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("번호,내용,비고\n")
                size, k = 0, 0
                while size < target:
                    k += 1
                    line = f"{k},{FILLER},{mob() if k % 50 == 0 else '없음'}\n"
                    fh.write(line)
                    size += len(line.encode())
        elif kind == "docx":
            body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in _paras(150_000))
            _zip_doc(p, {"[Content_Types].xml": "<Types/>", "word/document.xml":
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f"<w:body>{body}</w:body></w:document>"}, target - 60_000)
        elif kind == "pptx":
            slides = {}
            paras = _paras(60_000)
            for si in range(20):
                chunk = paras[si::20]
                sp = "".join(f'<p:sp><p:txBody><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:txBody></p:sp>' for t in chunk)
                slides[f"ppt/slides/slide{si + 1}.xml"] = ('<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>{sp}</p:spTree></p:cSld></p:sld>')
            _zip_doc(p, slides, target - 30_000)
        elif kind == "hwpx":
            body = "".join(f"<hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p>" for t in _paras(150_000))
            _zip_doc(p, {"mimetype": "application/hwp+zip", "Contents/section0.xml":
                         f'<hs:sec xmlns:hs="s" xmlns:hp="p">{body}</hs:sec>'}, target - 60_000)
        elif kind == "pdf":
            from reportlab.pdfgen import canvas
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            font = next((f for f in ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "C:/Windows/Fonts/malgun.ttf",
                                     "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc") if os.path.exists(f)), None)
            if font is None:
                raise SystemExit("PDF 시험 파일에 쓸 한글 글꼴을 찾지 못했습니다")
            if "KR" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("KR", font))
            c = canvas.Canvas(p)
            lines = [t[k:k + 45] for t in _paras(80_000) for k in range(0, len(t), 45)]
            for pg in range(0, len(lines), 40):
                c.setFont("KR", 10)
                for j, ln in enumerate(lines[pg:pg + 40]):
                    c.drawString(40, 800 - j * 19, ln)
                c.showPage()
            c.save()
            pad = target - os.path.getsize(p)
            if pad > 0:   # 그림 등으로 1MB 가 되는 실제 PDF 를 흉내: 끝에 주석 객체로 채움
                with open(p, "ab") as fh:
                    fh.write(b"\n%" + os.urandom(pad).replace(b"\n", b" ").replace(b"\r", b" "))
        else:
            from openpyxl import Workbook
            wb = Workbook(write_only=True)
            ws = wb.create_sheet("자료")
            ws.append(["번호", "성명", "연락처", "내용"])
            size, k = 0, 0
            while size < target * 4.5:
                k += 1
                note = f"{FILLER[:60]} {R.random():.10f}"
                ws.append([k, "이서연" if k % 40 == 0 else "", mob() if k % 40 == 0 else "", note])
                size += len(note.encode()) + 20
            wb.save(p)


class MemSampler(threading.Thread):
    """주 프로세스 + 작업자 프로세스 RSS 합계의 최댓값."""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak = 0
        self.stop = threading.Event()

    def rss_tree(self):
        try:
            import psutil
            p = psutil.Process()
            total = p.memory_info().rss
            for c in p.children(recursive=True):
                try:
                    total += c.memory_info().rss
                except psutil.Error:                 # 목록을 본 사이 끝난 작업자 — 전에는 측정 스레드가 멈췄음 (0.5.44 빌드)
                    continue
            return total
        except ImportError:
            pass
        if not os.path.isdir("/proc"):
            return 0
        me = os.getpid()
        total = 0
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/stat") as fh:
                    ppid = int(fh.read().split(")")[1].split()[1])
                if int(pid) != me and ppid != me:
                    continue
                with open(f"/proc/{pid}/status") as fh:
                    for line in fh:
                        if line.startswith("VmRSS:"):
                            total += int(line.split()[1]) * 1024
            except (OSError, ValueError, IndexError):
                continue
        return total

    def run(self):
        while not self.stop.is_set():
            self.peak = max(self.peak, self.rss_tree())
            time.sleep(0.2)


_LAST: dict = {}


def timed_scan(paths):
    from pii.scanner import Scanner
    from pii.settings import defaults, resolve_workers
    s = defaults()
    sc = Scanner()
    mem = MemSampler()
    mem.start()
    t = time.time()
    sc.start(paths, s)
    sc.wait()
    el = time.time() - t
    mem.stop.set()
    mem.join()
    _LAST["files"] = list(sc.files)
    return el, sc.summary(), mem.peak, resolve_workers(s["workers"])


def folder_mb(path):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs) / 1024 / 1024


def main():
    keep = "--keep" in sys.argv
    n_docs = int(sys.argv[sys.argv.index("--docs") + 1]) if "--docs" in sys.argv else 1000
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else os.path.join(ROOT, "docs", "PERF.md")
    limit_docs = 300 * n_docs / 1000
    os.makedirs(DATA, exist_ok=True)
    lines = [f"# 성능 측정 결과 (설계서 5.5)", "",
             f"- 측정일: {time.strftime('%Y-%m-%d %H:%M')}",
             f"- 환경: {platform.system()} {platform.release()}, Python {platform.python_version()}, CPU 논리 코어 {os.cpu_count()}개",
             ""]
    csv_path = os.path.join(DATA, "csv_100k_x20.csv")
    t = time.time()
    make_csv(csv_path)
    print(f"CSV 생성 {time.time() - t:.1f}초 ({os.path.getsize(csv_path) / 1024 / 1024:.1f}MB)")
    el, sm, peak1, w = timed_scan([csv_path])
    print(f"CSV 10만×20: {el:.1f}초, 검출 {sm['findings_total']:,}건, 메모리 최대 {peak1 / 1024 / 1024:.0f}MB")
    # CSV 20만 행: 큰 파일 나눠 검사(D-78) 끔/켬 — 결과가 같은지도 확인
    csv2 = os.path.join(DATA, "csv_200k_x20.csv")
    make_csv(csv2, rows=200_000)
    from pii import partscan
    real_plan = partscan.plan
    big = {}
    for label, fn in (("나누지 않음", lambda *a: None), ("나눠 검사", real_plan)):
        partscan.plan = fn
        try:
            el_b, sm_b, peak_b, w_b = timed_scan([csv2])
        finally:
            partscan.plan = real_plan
        f0 = _LAST["files"][0]
        big[label] = (el_b, sm_b["findings_total"], peak_b, w_b,
                      [(x["location"], x["masked"]) for x in f0["findings"]], f0["is_pii_file"])
        print(f"CSV 20만×20 {label}: {el_b:.1f}초 (작업자 {w_b}개), 검출 {sm_b['findings_total']:,}건, 메모리 최대 {peak_b / 1024 / 1024:.0f}MB")
    same_b = big["나누지 않음"][1:2] + big["나누지 않음"][4:] == big["나눠 검사"][1:2] + big["나눠 검사"][4:]
    docs = os.path.join(DATA, f"docs_{n_docs}")
    t = time.time()
    make_docs(docs, n=n_docs)
    mb = folder_mb(docs)
    print(f"문서 {n_docs:,}개 생성 {time.time() - t:.1f}초 (합계 {mb:.0f}MB, 평균 {mb / n_docs:.2f}MB)")
    el2, sm2, peak2, w2 = timed_scan([docs])
    per = {}
    from pii.scanner import Scanner  # noqa: F401
    for f in _LAST["files"]:
        e = per.setdefault(f["ext"], [0, 0.0])
        e[0] += 1
        e[1] += f["elapsed"]
    print(f"문서 {n_docs:,}개: {el2:.1f}초 (작업자 {w2}개), 검출 {sm2['findings_total']:,}건, 검사 못함 {sm2['files_skipped']}개, "
          f"메모리 최대 {peak2 / 1024 / 1024:.0f}MB")
    lines += ["| 조건 | 목표 | 측정값 | 판정 |", "|---|---|---|---|",
              f"| CSV 10만 행 × 20열 ({os.path.getsize(csv_path) / 1024 / 1024:.0f}MB) | 30초 이내 | {el:.1f}초 (검출 {sm['findings_total']:,}건) | {'통과' if el <= 30 else '미달'} |",
              f"| 문서 {n_docs:,}개 (txt·csv·docx·xlsx·pdf·pptx·hwpx 혼합, 평균 {mb / n_docs:.2f}MB) | {limit_docs:.0f}초 이내{' (1,000개 5분 비례)' if n_docs != 1000 else ''} | {el2:.1f}초, 작업자 {w2}개 (검출 {sm2['findings_total']:,}건) | {'통과' if el2 <= limit_docs else '미달'} |",
              f"| 최대 메모리 (주 프로세스+작업자 합계) | 2GB 이하 | CSV {peak1 / 1024 / 1024:.0f}MB / 문서 폴더 {peak2 / 1024 / 1024:.0f}MB | {'통과' if max(peak1, peak2) <= 2 * 1024 ** 3 else '미달'} |",
              "", f"CSV 20만 행 × 20열 ({os.path.getsize(csv2) / 1024 / 1024:.0f}MB) — 큰 파일 나눠 검사(D-78):", "",
              "| 방식 | 시간 | 검출 | 메모리 최대 |", "|---|---|---|---|"] + [
              f"| {k} | {v[0]:.1f}초 (작업자 {v[3]}개) | {v[1]:,}건 | {v[2] / 1024 / 1024:.0f}MB |" for k, v in big.items()] + [
              "", f"두 방식의 검출 건수·목록·개인정보파일 판단: {'같음' if same_b else '**다름**'}",
              "", "형식별 파일 1개당 평균 처리 시간(작업자 1개 기준 CPU 시간):", "",
              "| 형식 | 파일 수 | 평균(초) |", "|---|---|---|"] + [
              f"| {k} | {v[0]} | {v[1] / v[0]:.2f} |" for k, v in sorted(per.items())] + [
              "", f"※ 측정 환경: {platform.system()} — 개발 환경·GitHub 빌드 서버 값은 실제 업무 PC 와 다를 수 있습니다."]
    # 이미지 글자 인식 동시 처리 (B-25): Tesseract 스레드 제한 없음(예전) / 1개(지금) — 결과가 같은지도 확인
    src_img = os.path.join(ROOT, "tests", "samples", "08_신청서_스캔.png")
    if os.path.isfile(src_img):
        imgs = os.path.join(DATA, "images")
        os.makedirs(imgs, exist_ok=True)
        for i in range(6):
            shutil.copy(src_img, os.path.join(imgs, f"scan{i}.png"))
        res = {}
        for label, lim in (("제한 없음(예전)", "64"), ("1개(지금)", "1")):
            old = os.environ.get("OMP_THREAD_LIMIT")
            os.environ["OMP_THREAD_LIMIT"] = lim
            try:
                el3, sm3, _, w3 = timed_scan([imgs])
            finally:
                if old is None:
                    os.environ.pop("OMP_THREAD_LIMIT", None)
                else:
                    os.environ["OMP_THREAD_LIMIT"] = old
            res[label] = (el3, sm3["findings_total"], w3)
            print(f"이미지 6장 글자 인식, Tesseract 스레드 {label}: {el3:.1f}초 (작업자 {w3}개), 검출 {sm3['findings_total']}건")
        lines += ["", "이미지 글자 인식 동시 처리 (같은 이미지 6장, B-25):", "", "| Tesseract 스레드 | 시간 | 검출 |", "|---|---|---|"] + [
            f"| {k} | {v[0]:.1f}초 (작업자 {v[2]}개) | {v[1]}건 |" for k, v in res.items()]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    if not keep:
        shutil.rmtree(DATA, ignore_errors=True)
    print(f"{out} 에 기록했습니다.")


if __name__ == "__main__":
    main()
