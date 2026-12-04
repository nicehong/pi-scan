"""BMT 시료 생성 직후 무결성 검사와 재현 정보 (5판, D-158).

    python3 tools/bmt/verify5.py <출력 폴더>          (make_bmt.py --edition 5 가 끝에 자동으로 부름)

PI-Scan 코드를 쓰지 않고 표준 라이브러리·일반 문서 라이브러리만 쓴다(탐지 도구의 판단이 시료 검사에 섞이지 않게).
1) 머리 바이트: 실제 형식(확장자 변조 파일은 실제 형식)의 머리 표시가 맞는지, DRM 제품 표시가 섞이지 않았는지
2) 실제 열림: zip 목록·xlsx/docx/pptx/hwpx/OpenDocument XML 해석·OLE·PDF·이미지·7z·tar·gz·메일
3) 심은 값: 정답에 적은 합성 값이 그 파일(압축·첨부 안까지)의 글자 안에 실제로 있는지 — 글자 인식이 필요한 이미지·스캔 PDF·암호 파일은 셈에서 뺌
4) 정답표 일치: 정답.json 개수와 정답표.xlsx '기록표' 정답 칸이 같은지
결과: <출력>/무결성검사.txt, <출력>/재현정보.json (생성기 커밋·시드·명령·환경 판 번호·시료 해시·파일별 SHA-256)
"""
from __future__ import annotations

import email
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ZIPM = b"PK\x03\x04"
OLEM = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MAGIC = {"docx": ZIPM, "xlsx": ZIPM, "pptx": ZIPM, "hwpx": ZIPM, "odt": ZIPM, "ods": ZIPM, "odp": ZIPM, "zip": ZIPM,
         "jar": ZIPM, "doc": OLEM, "xls": OLEM, "ppt": OLEM, "pdf": b"%PDF", "png": b"\x89PNG", "jpg": b"\xff\xd8\xff",
         "bmp": b"BM", "tif": (b"II*\x00", b"MM\x00*"), "webp": b"RIFF", "7z": b"7z\xbc\xaf\x27\x1c", "gz": b"\x1f\x8b",
         "tgz": b"\x1f\x8b", "tar.gz": b"\x1f\x8b", "rtf": b"{\\rtf"}
DRM_MARKS = (b"fasoo", b"drmone", b"markany", b"softcamp", b"documentsafer", b"\x9b drmone")
OCR_FMT = ("이미지(", "PDF(이미지)")


def real_kind(rel: str, fmt: str) -> str:
    if "→" in fmt:
        return fmt.split("→", 1)[0].strip().lower()
    low = rel.lower()
    for k in ("tar.gz",):
        if low.endswith("." + k):
            return k
    ext = low.rsplit(".", 1)[-1] if "." in low.rsplit("/", 1)[-1] else ""
    return {"jpeg": "jpg", "tiff": "tif"}.get(ext, ext)


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ 글자 꺼내기 (심은 값 확인용, 압축·첨부 안까지)
_TAG = re.compile(rb"<[^>]+>")


def _xml_text(data: bytes) -> str:
    import html
    return html.unescape(_TAG.sub(b"\n", data).decode("utf-8", errors="replace"))      # &#48260; 같은 숫자 참조까지


def _rtf_text(raw: bytes) -> str:
    s = raw.decode("ascii", errors="replace")
    s = re.sub(r"\\u(-?\d+)\?", lambda m: chr(int(m.group(1)) % 65536), s)
    return s.replace("\\par", "\n")


def _decode_text(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if raw[:3] == b"\xef\xbb\xbf":
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp949", errors="replace")


def text_of(name: str, raw: bytes, depth: int = 0) -> str:
    """이름(확장자)과 내용으로 글자를 꺼낸다. 확장자가 속여져 있어도 머리 표시로 판단."""
    if depth > 10:
        return ""
    low = name.lower()
    if raw.startswith(ZIPM):
        out = []
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    data = z.read(info)
                    if info.filename.endswith((".xml", ".rels", ".hpf")) or info.filename == "mimetype":
                        out.append(_xml_text(data))
                    else:
                        out.append(text_of(info.filename, data, depth + 1))
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            return ""
        return "\n".join(out)
    if raw.startswith(b"7z\xbc\xaf\x27\x1c"):
        d = tempfile.mkdtemp()
        try:
            src = os.path.join(d, "a.7z")
            with open(src, "wb") as fh:
                fh.write(raw)
            subprocess.run(["7z", "x", "-y", "-bd", "-p-", f"-o{d}/x", src], capture_output=True, timeout=300)
            out = []
            for root, _, fs in os.walk(os.path.join(d, "x")):
                for f in fs:
                    with open(os.path.join(root, f), "rb") as fh:
                        out.append(text_of(f, fh.read(), depth + 1))
            return "\n".join(out)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    if raw.startswith(b"\x1f\x8b"):
        try:
            data = gzip.decompress(raw)
        except OSError:
            return ""
        if len(data) > 262 and data[257:262] == b"ustar":
            out = []
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                for m in t.getmembers():
                    if m.isfile():
                        out.append(text_of(m.name, t.extractfile(m).read(), depth + 1))
            return "\n".join(out)
        return text_of(low[:-3] if low.endswith(".gz") else low, data, depth + 1)
    if raw.startswith(b"%PDF"):
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(raw)
            out = []
            for pg in pdf:
                tp = pg.get_textpage()
                out.append(tp.get_text_range() or "")
                tp.close()
                pg.close()
            pdf.close()
            return "\n".join(out)
        except Exception:
            return ""
    if raw.startswith(OLEM):
        # doc·xls·ppt: 글자는 UTF-16LE 또는 8비트로 들어 있음 — 두 가지로 풀어 붙임
        if low.endswith(".xls") or b"W\x00o\x00r\x00k\x00b\x00o\x00o\x00k" in raw[:4096 * 16]:
            try:
                import xlrd
                wb = xlrd.open_workbook(file_contents=raw)
                return "\n".join("\t".join(str(c.value) for c in sh.row(r)) for sh in wb.sheets() for r in range(sh.nrows))
            except Exception:
                pass
        return raw.decode("utf-16-le", errors="ignore") + "\n" + raw.decode("latin-1", errors="ignore")
    if raw.startswith(b"{\\rtf"):
        return _rtf_text(raw)
    if low.endswith(".eml") or (raw[:200].find(b"From:") >= 0 and b"MIME-Version" in raw[:2000]):
        msg = email.message_from_bytes(raw)
        out = [f"From: {msg.get('From', '')}", f"To: {msg.get('To', '')}"]
        for part in msg.walk():
            if part.is_multipart():
                continue
            data = part.get_payload(decode=True) or b""
            fn = part.get_filename() or ""
            out.append(text_of(fn, data, depth + 1) if fn else _decode_text(data))
        return "\n".join(out)
    if raw[:4] in (b"\x89PNG", b"RIFF") or raw[:3] == b"\xff\xd8\xff" or raw[:2] == b"BM" or raw[:4] in (b"II*\x00", b"MM\x00*"):
        return ""                                          # 그림 — 글자 인식 필요(여기서는 하지 않음)
    return _decode_text(raw)


# ------------------------------------------------------------------ 열림 확인
def open_check(path: str, kind: str, locked: bool) -> str:
    """문제가 없으면 '' 아니면 사유"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        if kind in ("docx", "xlsx", "pptx", "hwpx", "odt", "ods", "odp", "zip", "jar"):
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if locked:
                    return ""
                bad = z.testzip()
                if bad:
                    return f"압축 내용 손상: {bad}"
                must = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml",
                        "hwpx": "Contents/section0.xml", "odt": "content.xml", "ods": "content.xml", "odp": "content.xml"}.get(kind)
                if must:
                    ET.fromstring(z.read(must))
        elif kind in ("doc", "xls", "ppt"):
            if not raw.startswith(OLEM):
                return "OLE 머리 없음"
            if kind == "xls":
                import xlrd
                xlrd.open_workbook(file_contents=raw)
        elif kind == "pdf":
            import pypdfium2 as pdfium
            try:
                pdf = pdfium.PdfDocument(raw)
                n = len(pdf)
                pdf.close()
                if n < 1:
                    return "쪽 없음"
                if locked:
                    return "암호 PDF 인데 암호 없이 열림"
            except pdfium.PdfiumError:
                if not locked:
                    return "PDF 열리지 않음"
        elif kind in ("png", "jpg", "bmp", "tif", "webp"):
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                im.verify()
        elif kind == "7z":
            r = subprocess.run(["7z", "t", "-bd", "-p-", path], capture_output=True, text=True, timeout=300)
            if locked:
                return "" if r.returncode != 0 else "암호 7z 인데 암호 없이 풀림"
            if r.returncode != 0:
                return "7z 시험 실패"
        elif kind in ("tar.gz", "tgz"):
            with tarfile.open(fileobj=io.BytesIO(raw)) as t:
                t.getmembers()
        elif kind == "gz":
            gzip.decompress(raw)
        elif kind == "eml":
            msg = email.message_from_bytes(raw)
            if not msg.get("From"):
                return "From 머리 없음"
        elif kind == "rtf":
            if raw.count(b"{") != raw.count(b"}"):
                return "중괄호 짝 안 맞음"
        else:
            _decode_text(raw)
    except Exception as e:  # 열리지 않음
        return f"열리지 않음 ({type(e).__name__}: {str(e)[:80]})"
    return ""


def env_versions() -> dict:
    v = {"python": platform.python_version(), "os": f"{platform.system()} {platform.release()}"}
    for mod in ("PIL", "reportlab", "openpyxl", "docx", "pptx", "xlwt", "pyzipper", "pypdfium2", "xlrd"):
        try:
            m = __import__(mod)
            v[mod] = getattr(m, "__version__", None) or getattr(m, "Version", None) or "있음"
        except Exception:
            v[mod] = "없음"
    for name, cmd in (("LibreOffice", ["soffice", "--version"]), ("7-Zip", ["7z"]), ("tesseract", ["tesseract", "--version"])):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            line = next((ln for ln in (out.stdout + out.stderr).splitlines() if ln.strip()), "")
            v[name] = line.strip()[:80]
        except (OSError, subprocess.SubprocessError):
            v[name] = "없음"
    return v


def _git(*a):
    try:
        return subprocess.run(["git", "-C", ROOT, *a], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def manifest(out: str, answer: dict, command: str) -> dict:
    base = os.path.join(out, "BMT_시료")
    files = {}
    for root, _, fs in os.walk(base):
        for f in sorted(fs):
            p = os.path.join(root, f)
            files[os.path.relpath(p, base).replace(os.sep, "/")] = {"sha256": _sha(p), "size": os.path.getsize(p)}
    tree = hashlib.sha256("".join(f"{k}\t{v['sha256']}\n" for k, v in sorted(files.items())).encode("utf-8")).hexdigest()
    gen = {os.path.basename(p): _sha(p) for p in (os.path.join(HERE, "make_bmt.py"), os.path.join(HERE, "edition5.py"),
                                                   os.path.join(HERE, "bmt_common.py"), os.path.join(HERE, "hwpx_base.hwpx"),
                                                   os.path.join(ROOT, "tools", "realdoc", "corpus.py"))}
    commit = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no", "--", "tools/bmt", "tools/realdoc"))
    return {"edition": answer.get("edition"), "seed": answer.get("seed"), "command": command,
            "generator_commit": commit + (" (생성기에 커밋 안 된 수정 있음)" if dirty else ""), "generator_files_sha256": gen,
            "answer_digest": (answer.get("meta") or {}).get("answer_digest"), "tree_sha256": tree,
            "files_total": len(files), "bytes_total": sum(v["size"] for v in files.values()),
            "environment": env_versions(), "files": files}


def verify(out: str, command: str = "") -> tuple[int, str]:
    with open(os.path.join(out, "정답.json"), encoding="utf-8") as fh:
        ans = json.load(fh)
    base = os.path.join(out, "BMT_시료")
    F = ans["files"]
    problems, notes = [], []
    on_disk = set()
    for root, _, fs in os.walk(base):
        for f in fs:
            on_disk.add(os.path.relpath(os.path.join(root, f), base).replace(os.sep, "/"))
    for rel in sorted(on_disk - set(F)):
        problems.append(("정답에 없는 파일", rel, ""))
    for rel in sorted(set(F) - on_disk):
        problems.append(("파일 없음", rel, "정답에는 있음"))
    # 1·2) 머리 바이트·DRM·열림
    for rel, info in sorted(F.items()):
        p = os.path.join(base, rel)
        if not os.path.exists(p):
            continue
        kind = real_kind(rel, info["fmt"])
        with open(p, "rb") as fh:
            head = fh.read(65536)
        low = head[:8192].lower()
        if any(m in low or m in head[:8192].replace(b"\x00", b"").lower() for m in DRM_MARKS):
            problems.append(("DRM 표시", rel, "파일 앞부분에 DRM 제품 표시 — 시료가 DRM 으로 암호화되었을 수 있음"))
        want = MAGIC.get(kind)
        if want and not head.startswith(want if isinstance(want, tuple) else (want,)):
            problems.append(("머리 바이트", rel, f"실제 형식 {kind} 의 머리 표시가 아님: {head[:8]!r}"))
        if kind == "webp" and head[8:12] != b"WEBP":
            problems.append(("머리 바이트", rel, "RIFF 이지만 WEBP 아님"))
        why = open_check(p, kind if kind else "txt", info["locked"])
        if why:
            problems.append(("열림", rel, why))
    # 3) 심은 값이 실제로 들어 있는지 (상세가 있는 파일, 글자 인식·암호·대용량 제외)
    detail_path = os.path.join(out, "정답상세.json")
    detail = {}
    if os.path.exists(detail_path):
        with open(detail_path, encoding="utf-8") as fh:
            detail = json.load(fh)
    checked = skipped = missing = 0
    for rel, rows in sorted(detail.items()):
        info = F.get(rel, {})
        if info.get("locked") or rel.startswith("10_") or any(info.get("fmt", "").startswith(x) for x in OCR_FMT) \
                or "png→" in info.get("fmt", ""):
            skipped += len(rows)
            continue
        with open(os.path.join(base, rel), "rb") as fh:
            blob = text_of(rel, fh.read())
        flat = re.sub(r"\s+", " ", blob)
        tight = re.sub(r"\s+", "", blob)              # 오피스가 글자 종류마다 나눈 조각('36'·'어'·'1361')도 이어 봄
        for member, title, li, t, v in rows:
            checked += 1
            if v not in blob and re.sub(r"\s+", " ", v) not in flat and re.sub(r"\s+", "", v) not in tight:
                missing += 1
                if missing <= 30:
                    problems.append(("심은 값 없음", rel, f"{member or '(본문)'} {title} {li}줄 {t} — 값이 파일 글자에 없음"))
    notes.append(f"심은 값 확인: {checked:,}개 확인, 없음 {missing}개 / 글자 인식·암호·대용량이라 뺀 값 {skipped:,}개")
    # 4) 정답표 일치
    try:
        import openpyxl
        wb = openpyxl.load_workbook(os.path.join(out, "정답표.xlsx"), read_only=True)
        ws = wb["기록표"]
        rows = ws.iter_rows(values_only=True)
        head = next(rows)
        cols = {i: str(h).split("\n")[0].replace(" ※", "") for i, h in enumerate(head) if h and str(h).endswith("\n정답")}
        import make_bmt as mb
        name2t = {v: k for k, v in mb.TYPE_NAME.items()}
        mism = 0
        for r in rows:
            rel = f"{r[1]}/{r[2]}"
            if rel not in F:
                continue
            for i, nm in cols.items():
                t = name2t.get(nm)
                if t and nm != "합계" and int(r[i] or 0) != int(F[rel]["counts"].get(t, 0)):
                    mism += 1
                    if mism <= 10:
                        problems.append(("정답표 불일치", rel, f"{nm}: 표 {r[i]} / json {F[rel]['counts'].get(t, 0)}"))
        notes.append(f"정답표.xlsx 기록표와 정답.json: 불일치 {mism}칸")
    except Exception as e:
        problems.append(("정답표 읽기", "정답표.xlsx", f"{type(e).__name__}: {e}"))
    man = manifest(out, ans, command)
    with open(os.path.join(out, "재현정보.json"), "w", encoding="utf-8") as fh:
        json.dump(man, fh, ensure_ascii=False, indent=1)
    lines = [f"BMT 시료 {ans.get('edition')}판 무결성 검사", f"파일 {len(F):,}개 · 시료 해시 {man['tree_sha256'][:16]} · "
             f"정답 지문 {man['answer_digest']} · 생성기 커밋 {man['generator_commit'][:12] or '알 수 없음'}", ""]
    lines += notes + ["", f"문제 {len(problems)}건"] + [f"- [{a}] {b} {c}" for a, b, c in problems[:200]]
    with open(os.path.join(out, "무결성검사.txt"), "w", encoding="utf-8-sig", newline="\r\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return len(problems), "\n".join(lines[:6 + len(notes)])


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    n, summary = verify(sys.argv[1], " ".join(sys.argv))
    print(summary)
    sys.exit(1 if n else 0)
