"""PDF(pypdfium2)·한글 HWP(olefile)·이미지(Tesseract OCR) 추출기."""
from __future__ import annotations

import io
import os
import re
import shutil
import struct
import sys
import zlib

from .base import CannotScan, Segment

OCR_NOTE = "이미지 글자 인식(OCR) 결과"


# ------------------------------------------------------------------ OCR 공통
def tesseract_cmd(settings: dict) -> str:
    """묶음 Tesseract 를 우선 쓴다 (설계서 4.2). 개발 실행에서만 PATH 를 보조로 쓴다 (DECISIONS D-05)."""
    from ..settings import bundled_tesseract
    custom = (settings.get("tesseract_path") or "").strip()
    for cand in (custom, bundled_tesseract()):
        if cand and os.path.isfile(cand):
            return cand
    if not getattr(sys, "frozen", False):
        found = shutil.which("tesseract")
        if found:
            return found
    raise CannotScan("글자 인식 프로그램 없음 (PI-SCAN 을 다시 설치해 주세요)")


def ocr_lines(img, settings: dict) -> list[str]:
    try:
        import pytesseract
        from PIL import Image, ImageOps
    except ImportError:
        raise CannotScan("글자 인식 구성요소(pytesseract·Pillow)가 없음")
    cmd = tesseract_cmd(settings)
    pytesseract.pytesseract.tesseract_cmd = cmd
    tessdata = os.path.join(os.path.dirname(cmd), "tessdata")
    # --psm 4: 문서처럼 줄이 나열된 이미지에 맞는 분석 방식 (DECISIONS D-06)
    config = "--psm 4"
    img = ImageOps.exif_transpose(img).convert("L")
    if img.width < 2000:                                  # 작은 이미지는 2배 확대 (4.1, D-06)
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    # 학습 데이터 폴더는 환경 변수로 넘기고 끝나면 되돌린다. pytesseract 는 Windows 에서 설정 문자열의
    # 따옴표를 벗기지 않아(shlex posix=False) '--tessdata-dir "경로"' 가 깨진다 (DECISIONS D-26)
    old_prefix = os.environ.get("TESSDATA_PREFIX")
    if os.path.isdir(tessdata):
        os.environ["TESSDATA_PREFIX"] = tessdata
    try:
        text = pytesseract.image_to_string(img, lang="kor+eng", config=config)
    except pytesseract.TesseractNotFoundError:
        raise CannotScan("글자 인식 프로그램 없음 (PI-SCAN 을 다시 설치해 주세요)")
    except pytesseract.TesseractError as e:
        raise CannotScan(f"글자 인식 실패 ({str(e)[:300]})")
    finally:
        if old_prefix is None:
            os.environ.pop("TESSDATA_PREFIX", None)
        else:
            os.environ["TESSDATA_PREFIX"] = old_prefix
    return [ln for ln in text.splitlines()]


def extract_image(path: str, settings: dict):
    if not settings.get("ocr_enabled", True):
        raise CannotScan("이미지 속 글자 읽기가 꺼져 있음")
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 200_000_000
        img = Image.open(path)
        img.load()
    except Exception as e:
        raise CannotScan(f"이미지를 열 수 없음 ({type(e).__name__})")
    rid = 0
    n = 0
    for line in ocr_lines(img, settings):
        if not line.strip():
            continue
        n += 1
        rid += 1
        yield Segment(f"이미지 글자 {n}번째 줄", line, rid, "줄", notes=[(0, len(line), OCR_NOTE)])


# ------------------------------------------------------------------ PDF
def extract_pdf(path: str, settings: dict):
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise CannotScan("PDF 구성요소(pypdfium2)가 없음")
    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        msg = str(e).lower()
        if "password" in msg:
            raise CannotScan("암호가 걸린 문서")
        raise CannotScan("파일이 손상되었거나 열 수 없음")
    rid = 0
    ocr_failed = None
    try:
        for pno in range(len(pdf)):
            page = pdf[pno]
            tp = page.get_textpage()
            text = tp.get_text_range() or ""
            tp.close()
            lines = [ln for ln in re.split(r"\r\n|\r|\n", text)]
            ocr = False
            if not any(ln.strip() for ln in lines) and settings.get("ocr_enabled", True):
                try:
                    img = page.render(scale=2.5).to_pil()     # 메모리에서만 처리 (8장)
                    lines = ocr_lines(img, settings)
                    ocr = True
                except CannotScan as e:
                    ocr_failed = str(e)
                    lines = []
            page.close()
            n = 0
            for ln in lines:
                if not ln.strip():
                    continue
                n += 1
                rid += 1
                seg = Segment(f"{pno + 1}쪽 {n}번째 줄", ln, rid, "줄")
                if ocr:
                    seg.notes.append((0, len(ln), OCR_NOTE))
                yield seg
    finally:
        pdf.close()
    if rid == 0 and ocr_failed:
        raise CannotScan(f"글자 없는 PDF — {ocr_failed}")


# ------------------------------------------------------------------ HWP (한글 바이너리)
HWPTAG_PARA_HEADER = 66
HWPTAG_PARA_TEXT = 67


def hwp_para_text(body: bytes) -> str:
    """문단 텍스트 레코드 해석 (설계서 4.2).
    0·10·13·24~31 → 1글자 제어문자, 그 밖 32 미만 → 8글자(16바이트) 확장 제어문자, 탭(9)은 공백."""
    out, i = [], 0
    n = len(body) // 2
    while i < n:
        ch = struct.unpack_from("<H", body, i * 2)[0]
        if ch < 32:
            if ch in (0, 10, 13) or 24 <= ch <= 31:
                out.append(" " if ch in (10, 13) else "")
                i += 1
            elif ch == 9:
                out.append(" ")
                i += 8
            else:
                i += 8
            continue
        out.append(chr(ch))
        i += 1
    return "".join(out)


def hwp_records(data: bytes):
    """(태그, 레벨, 본문) 레코드 목록."""
    pos = 0
    while pos + 4 <= len(data):
        hdr = struct.unpack_from("<I", data, pos)[0]
        tag, level, size = hdr & 0x3FF, (hdr >> 10) & 0x3FF, (hdr >> 20) & 0xFFF
        pos += 4
        if size == 0xFFF:
            if pos + 4 > len(data):
                break
            size = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        yield tag, level, data[pos:pos + size]
        pos += size


def hwp_flags(file_header: bytes) -> dict:
    if not file_header.startswith(b"HWP Document File"):
        raise CannotScan("한글(HWP) 문서 구조가 아님")
    flags = struct.unpack_from("<I", file_header, 36)[0]
    return {"compressed": bool(flags & 0x01), "password": bool(flags & 0x02), "distribution": bool(flags & 0x04)}


def hwp_segments_from_sections(sections: list[bytes], compressed: bool):
    pno = rid = 0
    for raw in sections:
        if compressed:
            try:
                raw = zlib.decompress(raw, -15)
            except zlib.error:
                raise CannotScan("파일이 손상되었거나 열 수 없음")
        for tag, level, body in hwp_records(raw):
            if tag == HWPTAG_PARA_HEADER:
                pno += 1
            elif tag == HWPTAG_PARA_TEXT:
                t = hwp_para_text(body)
                if t.strip():
                    rid += 1
                    yield Segment(f"{pno}번째 문단", t, rid, "문단")


def extract_hwp(path: str, settings: dict):
    try:
        import olefile
    except ImportError:
        raise CannotScan("HWP 구성요소(olefile)가 없음")
    if not olefile.isOleFile(path):
        raise CannotScan("파일이 손상되었거나 한글(HWP) 문서가 아님")
    ole = olefile.OleFileIO(path)
    try:
        if not ole.exists("FileHeader"):
            raise CannotScan("한글(HWP) 문서 구조가 아님")
        f = hwp_flags(ole.openstream("FileHeader").read())
        if f["password"]:
            raise CannotScan("암호가 걸린 문서")
        if f["distribution"] or ole.exists("ViewText"):
            raise CannotScan("배포용 문서(읽기 전용) — 내용이 암호화되어 있어 검사할 수 없음")
        secs = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText"),
                      key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        data = [ole.openstream(e).read() for e in secs]
    finally:
        ole.close()
    yield from hwp_segments_from_sections(data, f["compressed"])
