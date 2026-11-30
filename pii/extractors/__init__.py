"""형식별 추출기 선택 (설계서 4.1)."""
from __future__ import annotations

import os

from .base import CannotScan, Segment  # noqa: F401
from .binary import extract_hwp, extract_image, extract_pdf
from .excel import extract_xls, extract_xlsx
from .office import extract_docx, extract_hwpx, extract_pptx
from .text import extract_csv, extract_text

TEXT_EXT = {".txt", ".log", ".md", ".json", ".xml", ".html", ".htm", ".sql", ".ini", ".yaml", ".yml"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
EXTRACTORS = {
    **{e: extract_text for e in TEXT_EXT},
    ".csv": extract_csv, ".tsv": extract_csv,
    ".xlsx": extract_xlsx, ".xlsm": extract_xlsx, ".xls": extract_xls,
    ".docx": extract_docx, ".pptx": extract_pptx, ".pdf": extract_pdf,
    ".hwpx": extract_hwpx, ".hwp": extract_hwp,
    **{e: extract_image for e in IMAGE_EXT},
}
ARCHIVE_EXT = {".zip"}
SUPPORTED_EXT = set(EXTRACTORS) | ARCHIVE_EXT
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls"}

FORMAT_NAME = {
    **{e: "텍스트" for e in TEXT_EXT}, ".csv": "CSV", ".tsv": "CSV", ".xlsx": "엑셀", ".xlsm": "엑셀", ".xls": "엑셀(구형)",
    ".docx": "워드", ".pptx": "파워포인트", ".pdf": "PDF", ".hwpx": "한글", ".hwp": "한글(구형)",
    **{e: "이미지" for e in IMAGE_EXT}, ".zip": "압축",
}


def iter_segments(path: str, settings: dict):
    ext = os.path.splitext(path)[1].lower()
    if ext in ARCHIVE_EXT:
        raise CannotScan("압축 파일은 풀어서 검사하세요")
    fn = EXTRACTORS.get(ext)
    if fn is None:
        raise CannotScan("지원하지 않는 파일 형식")
    return fn(path, settings)
