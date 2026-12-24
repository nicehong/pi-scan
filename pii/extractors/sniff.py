"""파일 내용으로 실제 형식 알아내기 (D-149 ①, 확장자 변조·모르는 확장자).

확장자가 내용과 다르거나(문서를 .jpg 로 바꿔 둠), 목록에 없는 확장자(.dat .bak .tmp, 확장자 없음)인 파일을
파일 머리 표시(매직 넘버)와 안의 구조로 판별한다. 새 구성요소 없음(zipfile·olefile 는 이미 쓰는 것).

판별 순서 (앞쪽일수록 확실):
  1) zip 묶음: [Content_Types].xml 의 word/·xl/·ppt/ → docx·xlsx·pptx, mimetype → hwpx·odt·ods·odp, 그 밖 → zip
  2) OLE 묶음: WordDocument → doc, Workbook·Book → xls, PowerPoint Document → ppt, FileHeader → hwp,
     __substg1.0_ → msg. 암호 걸린 OOXML(EncryptedPackage)은 판별하지 않음(None — 기존 '암호화' 처리)
  3) 머리 표시: PDF·PNG·JPEG·GIF·BMP·TIFF·WEBP·7z·rar·RTF·gzip·tar
  4) 글자 파일: allow_text 일 때만 (확장자 없음·백업·임시 확장자, 확장자와 내용이 다른 파일).
     제어문자가 거의 없고 바이트 분포가 무작위가 아니며 UTF-8·CP949·UTF-16 으로 읽히면 txt (쉼표·탭 열이 고르면 csv,
     HTML 머리면 html). 암호문(DRM)은 무작위 분포라 글자 파일로 보지 않는다.
"""
from __future__ import annotations

import os
import zipfile
from typing import Optional

from .base import OLE_MAGIC, MemPath, detect_encoding, open_rb, source
from .protect import CTRL_LIMIT, ENTROPY_LIMIT, entropy

# 내용만 보고 글자 파일로 읽어도 되는 확장자 (그 밖의 모르는 확장자는 이진 형식만 판별 — 소스 코드 등을 끌어들이지 않음)
TEXT_SNIFF_EXT = {"", ".bak", ".tmp", ".temp", ".dat", ".old", ".orig", ".backup", ".sav", ".bk", ".bkp", ".copy", ".prn"}
# 판별하지 않는 확장자: 실행 파일·글꼴·소리·디스크 이미지 등 (읽어도 개인정보 문서가 아니고 수가 많음)
BLOCK_EXT = {
    ".exe", ".dll", ".sys", ".msi", ".msp", ".cab", ".iso", ".img", ".vhd", ".vhdx", ".vmdk", ".ocx", ".drv", ".cpl",
    ".scr", ".com", ".lnk", ".url", ".ttf", ".otf", ".ttc", ".fon", ".woff", ".woff2", ".mp3", ".wav", ".flac", ".aac",
    ".ogg", ".wma", ".m4a", ".mid", ".pyc", ".pyd", ".so", ".o", ".obj", ".lib", ".a", ".class", ".jar", ".pdb",
    ".db", ".sqlite", ".mdb", ".accdb", ".pst", ".ost", ".dmp", ".etl", ".evtx", ".swp", ".ico", ".cur", ".ani",
    ".psd", ".ai", ".dwg", ".apk", ".dmg", ".pkg", ".deb", ".rpm", ".bin", ".pak", ".node", ".wasm",
    # zip 묶음이지만 프로그램 꾸러미인 것
    ".whl", ".nupkg", ".vsix", ".xpi", ".crx", ".appx", ".appxbundle", ".msix", ".egg", ".ear", ".war", ".aar", ".ipa",
}

_OOXML = (("word/", ".docx"), ("xl/", ".xlsx"), ("ppt/", ".pptx"))
_ODF = {"application/vnd.oasis.opendocument.text": ".odt", "application/vnd.oasis.opendocument.spreadsheet": ".ods",
        "application/vnd.oasis.opendocument.presentation": ".odp", "application/hwp+zip": ".hwpx"}


def _zip_kind(path: str) -> Optional[str]:
    try:
        with zipfile.ZipFile(source(path)) as zf:
            names = zf.namelist()
            if "mimetype" in names:
                try:
                    mt = zf.read("mimetype")[:100].decode("ascii", "ignore").strip()
                except (OSError, RuntimeError, zipfile.BadZipFile, ValueError):
                    mt = ""
                if mt in _ODF:
                    return _ODF[mt]
            if "[Content_Types].xml" in names:
                for pre, ext in _OOXML:
                    if any(n.startswith(pre) for n in names):
                        return ext
            if any(n.lower().startswith("contents/section") for n in names) and any(
                    n.lower() == "version.xml" for n in names):
                return ".hwpx"
            return ".zip"
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, EOFError):
        return None


def _ole_kind(path: str) -> Optional[str]:
    try:
        import olefile
        with olefile.OleFileIO(source(path)) as ole:
            streams = ["/".join(s) for s in ole.listdir(streams=True, storages=True)]
    except Exception:          # olefile 은 손상 파일에서 여러 종류의 예외를 낸다
        return None
    top = {s.split("/")[0] for s in streams}
    if "EncryptedPackage" in top:
        return None
    if "WordDocument" in top:
        return ".doc"
    if "Workbook" in top or "Book" in top:
        return ".xls"
    if "PowerPoint Document" in top:
        return ".ppt"
    if "FileHeader" in top:
        return ".hwp"
    if any(s.startswith("__substg1.0_") for s in top):
        return ".msg"
    return None


def _text_kind(head: bytes) -> Optional[str]:
    if not head:
        return None
    enc = detect_encoding(head)
    if not enc.startswith("utf-16"):
        ctrl = sum(1 for b in head if b < 9 or 13 < b < 32 and b != 27)
        if ctrl / len(head) > CTRL_LIMIT:
            return None
        if entropy(head) > (ENTROPY_LIMIT if len(head) >= 4096 else 6.8):
            return None
        if enc not in ("utf-8", "utf-8-sig", "cp949"):
            return None                  # 추정 인코딩(charset_normalizer)으로만 읽히는 것은 글자 파일로 보지 않음
    try:
        text = head.decode(enc if enc != "utf-8" else "utf-8", errors="strict" if not enc.startswith("utf-16") else "ignore")
    except UnicodeDecodeError:
        cut = head[:-4] if len(head) > 4 else head       # 끝에서 잘린 여러 바이트 글자
        try:
            text = cut.decode(enc)
        except UnicodeDecodeError:
            return None
    low = text.lstrip("﻿ \r\n\t").lower()
    if low.startswith(("<!doctype html", "<html")):
        return ".html"
    lines = [ln for ln in text.splitlines()[:30] if ln.strip()]
    if len(lines) >= 2:
        for sep in (",", "\t"):
            n = [ln.count(sep) for ln in lines[:-1] or lines]     # 마지막 줄은 잘렸을 수 있음
            if n and min(n) >= 1 and max(n) == min(n):
                return ".csv" if sep == "," else ".tsv"
    return ".txt"


def sniff(path: str, allow_text: bool = False) -> Optional[str]:
    """내용으로 본 실제 확장자(예: '.xlsx') 또는 None(모름·판별하지 않음)."""
    try:
        with open_rb(path) as fh:
            head = fh.read(65536)
    except OSError:
        return None
    if not head:
        return None
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return _zip_kind(path)
    if head.startswith(OLE_MAGIC):
        return _ole_kind(path)
    if b"%PDF-" in head[:1024]:
        return ".pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return ".tif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith(b"BM") and len(head) >= 26:
        size = int.from_bytes(head[2:6], "little")
        try:
            real = len(path.data) if isinstance(path, MemPath) else os.path.getsize(path)
        except OSError:
            real = -1
        if size == real and head[6:10] == b"\x00\x00\x00\x00":     # 'BM' 두 글자만으로는 약해 파일 크기 칸까지 맞아야
            return ".bmp"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return ".7z"
    if head.startswith(b"Rar!\x1a\x07"):
        return ".rar"
    if head.startswith(b"{\\rtf"):
        return ".rtf"
    if head.startswith(b"\x1f\x8b\x08"):
        return ".gz"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return ".tar"
    if allow_text:
        return _text_kind(head)
    return None


def real_kind(path: str, ext: str) -> Optional[str]:
    """확장자 ext 인 파일의 실제 형식이 다르면 그 확장자, 같거나 모르면 None.
    글자 파일 판별은 확장자 없음·백업·임시 확장자, 또는 확장자가 이진 형식인데 머리 표시가 맞지 않는 파일만."""
    ext = ext.lower()
    if ext in BLOCK_EXT:
        return None
    from . import SUPPORTED_EXT, TEXT_EXT
    text_ok = ext in TEXT_SNIFF_EXT or (ext in SUPPORTED_EXT and ext not in TEXT_EXT
                                         and ext not in (".csv", ".tsv", ".html", ".htm", ".xhtml", ".eml"))
    got = sniff(path, allow_text=text_ok)
    if got is None or got == ext or _same(got, ext):
        return None
    return got


def _same(a: str, b: str) -> bool:
    """같은 형식의 다른 이름 (jpg·jpeg, tif·tiff, xlsx·xlsm, gz·tgz, htm·html)."""
    groups = ({".jpg", ".jpeg"}, {".tif", ".tiff"}, {".xlsx", ".xlsm"}, {".gz", ".tgz"}, {".html", ".htm", ".xhtml"},
              {".txt", ".log", ".md", ".json", ".xml", ".sql", ".ini", ".yaml", ".yml", ".properties", ".conf", ".cfg",
               ".srt", ".vtt", ".smi", ".sami", ".ass", ".ssa", ".sbv"})      # 자막도 글자 파일 — 압축 안 자막을 변조로 보던 결함 (D-167)
    return any(a in g and b in g for g in groups)


SPOOF_NOTE = "확장자 변조"


def real_copy(path: str, real: str) -> tuple:
    """실제 형식의 확장자를 단 임시 복사본 (일부 읽개는 확장자로 형식을 가림 — openpyxl 등). (임시 폴더, 복사본 경로).
    다 쓰면 drop_copy 로 덮어써 지운다 (원본은 건드리지 않음)."""
    import shutil
    from ..tempfiles import make_dir
    d = make_dir()
    dst = os.path.join(d, "real" + real)
    shutil.copyfile(path, dst)
    return d, dst


def drop_copy(d: Optional[str]) -> None:
    if not d:
        return
    import shutil
    from .archive import _shred
    from ..tempfiles import OWNER
    for n in os.listdir(d) if os.path.isdir(d) else []:
        if n != OWNER:
            _shred(os.path.join(d, n))
    shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------------ 압축·메일 첨부 안의 파일 (D-154)
MEMBER_SPOOF_NOTE = "확장자 변조(안의 파일)"
# jar 는 프로그램 꾸러미라 설정·글자 파일만 검사한다 (사용자 결정 2026-12-04): .class·안의 jar 등은 건너뜀
JAR_SCAN_EXT = {".txt", ".log", ".md", ".json", ".xml", ".sql", ".ini", ".yaml", ".yml", ".properties", ".conf", ".cfg",
                ".csv", ".tsv"}


def can_probe(ext: str, settings: dict) -> bool:
    """확장자로 형식을 모르는 안쪽 파일을 꺼내서 내용으로 판별해 볼지 (동영상·실행 파일·글꼴 등은 아님)."""
    from . import VIDEO_EXT
    return bool(settings.get("sniff_content", True)) and ext.lower() not in BLOCK_EXT and ext.lower() not in VIDEO_EXT


def member_kind(tmp: str, ext: str, settings: dict) -> tuple:
    """꺼낸 안쪽 파일의 실제 형식이 확장자와 다르면 임시 파일 이름을 실제 확장자로 바꾼다 → (쓸 경로, 실제 확장자 또는 None).
    맨 바깥 파일과 같은 판별(real_kind)을 쓴다. 원본(압축 파일)은 건드리지 않는다."""
    if not settings.get("sniff_content", True):
        return tmp, None
    real = real_kind(tmp, ext)
    if not real:
        return tmp, None
    base = tmp[:-len(ext)] if ext and tmp.lower().endswith(ext.lower()) else tmp
    new = base + real
    if isinstance(tmp, MemPath):
        from .archive import on_disk
        return on_disk(MemPath(new, tmp.data)), real
    os.replace(tmp, new)
    return new, real


def member_note(real: str) -> str:
    return f"{MEMBER_SPOOF_NOTE} — 실제 형식 {real.lstrip('.')}"
