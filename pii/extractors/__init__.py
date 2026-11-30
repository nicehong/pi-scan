"""형식별 추출기 선택 (설계서 4.1)."""
from __future__ import annotations

import os

from .base import CannotScan, Segment  # noqa: F401
from .binary import extract_hwp, extract_image, extract_pdf
from .excel import extract_xls, extract_xlsx
from .office import extract_docx, extract_hwpx, extract_pptx
from .htmltext import extract_html
from .subtitle import SUB_EXT, extract_subtitle
from .text import extract_csv, extract_text

TEXT_EXT = {".txt", ".log", ".md", ".json", ".xml", ".sql", ".ini", ".yaml", ".yml"}
HTML_EXT = {".html", ".htm", ".xhtml", ".mht"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
EXTRACTORS = {
    **{e: extract_text for e in TEXT_EXT},
    ".csv": extract_csv, ".tsv": extract_csv,
    ".xlsx": extract_xlsx, ".xlsm": extract_xlsx, ".xls": extract_xls,
    ".docx": extract_docx, ".pptx": extract_pptx, ".pdf": extract_pdf,
    ".hwpx": extract_hwpx, ".hwp": extract_hwp,
    **{e: extract_image for e in IMAGE_EXT},
    **{e: extract_subtitle for e in SUB_EXT},
    **{e: extract_html for e in HTML_EXT if e != ".mht"},
}
ARCHIVE_EXT = {".zip"}
# 동영상: 내용은 검사하지 않지만 점검 공백이 보이도록 결과에 '검사하지 않음'으로 남긴다 (PLAN 2-A)
VIDEO_EXT = {".mp4", ".avi", ".mov", ".wmv", ".mkv", ".m4v", ".mpg", ".mpeg", ".webm", ".flv", ".3gp", ".mts", ".m2ts"}
SUPPORTED_EXT = set(EXTRACTORS) | ARCHIVE_EXT | VIDEO_EXT
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls"}

FORMAT_NAME = {
    **{e: "텍스트" for e in TEXT_EXT}, ".html": "HTML", ".htm": "HTML", ".xhtml": "HTML", ".csv": "CSV", ".tsv": "CSV", ".xlsx": "엑셀", ".xlsm": "엑셀", ".xls": "엑셀(구형)",
    ".docx": "워드", ".pptx": "파워포인트", ".pdf": "PDF", ".hwpx": "한글", ".hwp": "한글(구형)",
    **{e: "이미지" for e in IMAGE_EXT}, ".zip": "압축", **{e: "자막" for e in SUB_EXT}, **{e: "동영상" for e in VIDEO_EXT},
}


def iter_segments(path: str, settings: dict):
    ext = os.path.splitext(path)[1].lower()
    if ext in ARCHIVE_EXT:
        _check_zip(path)
        raise CannotScan("압축 파일은 풀어서 검사하세요")
    fn = EXTRACTORS.get(ext)
    if fn is None:
        raise CannotScan("지원하지 않는 파일 형식")
    return fn(path, settings)


def _check_zip(path: str):
    """암호가 걸린 zip(예: PI-Scan 의 '암호화 보관' 결과)은 사유를 따로 알려 준다."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            if any(i.flag_bits & 0x1 for i in z.infolist()):
                raise CannotScan("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
    except (zipfile.BadZipFile, OSError):
        return
