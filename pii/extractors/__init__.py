"""형식별 추출기 선택 (설계서 4.1)."""
from __future__ import annotations

import os

from .base import CannotScan, Segment  # noqa: F401
from .binary import extract_hwp, extract_image, extract_pdf
from .excel import extract_xls, extract_xlsx
from .office import extract_docx, extract_hwpx, extract_pptx
from .htmltext import extract_html
from .legacy import extract_doc, extract_ppt
from .mail import extract_eml, extract_msg
from .odf import extract_odp, extract_ods, extract_odt
from .rtf import extract_rtf
from .video import extract_video
from .subtitle import SUB_EXT, extract_subtitle
from .text import extract_csv, extract_text

TEXT_EXT = {".txt", ".log", ".md", ".json", ".xml", ".sql", ".ini", ".yaml", ".yml", ".properties", ".conf", ".cfg"}   # 설정 파일 3종 (D-154)
HTML_EXT = {".html", ".htm", ".xhtml", ".mht"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".gif", ".heic", ".heif"}
MAIL_EXT = {".eml", ".msg"}           # 전자우편 저장 파일 — 첨부까지 (D-65)
EXTRACTORS = {
    **{e: extract_text for e in TEXT_EXT},
    ".csv": extract_csv, ".tsv": extract_csv,
    ".xlsx": extract_xlsx, ".xlsm": extract_xlsx, ".xls": extract_xls,
    ".docx": extract_docx, ".pptx": extract_pptx, ".pdf": extract_pdf,
    ".doc": extract_doc, ".ppt": extract_ppt,
    ".hwpx": extract_hwpx, ".hwp": extract_hwp,
    **{e: extract_image for e in IMAGE_EXT},
    **{e: extract_subtitle for e in SUB_EXT},
    **{e: extract_html for e in HTML_EXT if e != ".mht"},
    ".eml": extract_eml, ".msg": extract_msg,
    ".odt": extract_odt, ".ods": extract_ods, ".odp": extract_odp, ".rtf": extract_rtf,
}
ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".tgz", ".gz", ".jar"}   # 7z·rar는 함께 넣은 7-Zip으로 (D-68), tar·gz는 표준 라이브러리 (D-149), jar는 설정 파일만 (D-154)
# 동영상: 내용은 검사하지 않지만 점검 공백이 보이도록 결과에 '검사하지 않음'으로 남긴다 (PLAN 2-A)
VIDEO_EXT = {".mp4", ".avi", ".mov", ".wmv", ".mkv", ".m4v", ".mpg", ".mpeg", ".webm", ".flv", ".3gp", ".mts", ".m2ts"}
EXTRACTORS.update({e: extract_video for e in VIDEO_EXT})      # 동영상: 부가 정보·내장 자막·화면 속 글자 (D-51)
SUPPORTED_EXT = set(EXTRACTORS) | ARCHIVE_EXT
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".ods"}

# 설정 › 파일 형식에서 켜고 끄는 묶음 (D-48). (id, 이름, 확장자, 안내)
FILE_GROUPS = [
    ("text", "텍스트", sorted(TEXT_EXT), ""),
    ("csv", "CSV·TSV", [".csv", ".tsv"], ""),
    ("excel", "엑셀", [".xlsx", ".xlsm", ".xls", ".ods"], "ods(OpenDocument 스프레드시트) 포함"),
    ("word", "워드", [".docx", ".doc", ".odt", ".rtf"], "odt(OpenDocument 문서)·rtf(서식 있는 텍스트) 포함"),
    ("ppt", "파워포인트", [".pptx", ".ppt", ".odp"], "odp(OpenDocument 발표) 포함"),
    ("pdf", "PDF", [".pdf"], "스캔한 PDF의 글자 인식은 '이미지·스캔 PDF 속 글자 읽기' 설정을 따릅니다"),
    ("hwp", "한글", [".hwp", ".hwpx"], ""),
    ("html", "웹 문서", sorted(HTML_EXT - {".mht"}), ""),
    ("image", "이미지", sorted(IMAGE_EXT), "부가 정보(촬영 위치·만든 사람)와 이미지 속 글자를 검사합니다. 글자 인식은 파일마다 몇 초씩 걸립니다 — 가장 느림"),
    ("subtitle", "자막", sorted(SUB_EXT), ""),
    ("video", "동영상", sorted(VIDEO_EXT), "부가 정보·내장 자막·화면 속 글자를 검사합니다(아래 세부 설정). 화면 속 글자 인식은 느립니다"),
    ("mail", "전자우편", sorted(MAIL_EXT), "eml·msg(Outlook)의 제목·주소·본문과 첨부 파일(첨부 형식은 이 설정을 따름)을 검사합니다"),
    ("zip", "압축", sorted(ARCHIVE_EXT), "zip·7z·rar·tar·tar.gz·tgz·gz 안의 파일을 꺼내 검사합니다(안의 파일 형식은 이 설정을 따름, 압축 안의 압축은 8단계까지). jar는 안의 설정 파일(properties·yml·xml 등)만 검사합니다"),
]
GROUP_OF_EXT = {e: g for g, _, exts, _ in FILE_GROUPS for e in exts}
GROUP_NAME = {g: n for g, n, _, _ in FILE_GROUPS}


def allowed_ext(groups) -> set:
    """켜 둔 묶음의 확장자. groups가 None이면 전부."""
    if groups is None:
        return set(SUPPORTED_EXT)
    on = set(groups)
    return {e for g, _, exts, _ in FILE_GROUPS if g in on for e in exts}

FORMAT_NAME = {
    **{e: "텍스트" for e in TEXT_EXT}, ".html": "HTML", ".htm": "HTML", ".xhtml": "HTML", ".csv": "CSV", ".tsv": "CSV", ".xlsx": "엑셀", ".xlsm": "엑셀", ".xls": "엑셀(구형)",
    ".eml": "전자우편", ".msg": "전자우편(Outlook)", ".odt": "ODT 문서", ".ods": "ODS 스프레드시트", ".odp": "ODP 발표",
    ".rtf": "RTF 문서",
    ".docx": "워드", ".pptx": "파워포인트", ".doc": "워드(구형)", ".ppt": "파워포인트(구형)", ".pdf": "PDF", ".hwpx": "한글", ".hwp": "한글(구형)",
    **{e: "이미지" for e in IMAGE_EXT}, ".zip": "압축", ".7z": "압축(7z)", ".rar": "압축(rar)", ".tar": "압축(tar)", ".tgz": "압축(tar.gz)", ".gz": "압축(gz)", ".jar": "자바 꾸러미(jar)", **{e: "자막" for e in SUB_EXT}, **{e: "동영상" for e in VIDEO_EXT},
}


def iter_segments(path: str, settings: dict):
    ext = os.path.splitext(path)[1].lower()
    if ext in ARCHIVE_EXT:
        from .archive import extract_archive
        return extract_archive(path, settings)      # 압축 안의 파일을 꺼내 검사 (D-50, D-68)
    fn = EXTRACTORS.get(ext)
    if fn is None:
        raise CannotScan("지원하지 않는 파일 형식")
    return fn(path, settings)
