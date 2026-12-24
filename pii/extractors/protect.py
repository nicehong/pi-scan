"""DRM·암호화 파일 식별 (DECISIONS D-27).

Fasoo 등 문서 DRM은 허용된 프로그램이 열 때만 복호화되므로, PI-Scan이 읽으면 암호문이 보인다.
이를 그대로 검사하면 텍스트 파일은 '미검출'로 잘못 판정될 수 있어, 검사 전에 다음을 확인한다.
  1) 확장자가 요구하는 파일 머리 표시(매직 넘버)가 없으면 → 암호화되었거나 형식이 다른 파일
  2) 텍스트·CSV 인데 제어문자 비율이 높거나 바이트 분포가 무작위(엔트로피 높음)이면 → 암호화 의심
  3) 위 경우 파일 앞부분에 DRM 제품 표시 문자열이 있으면 제품명을 사유에 덧붙인다
"""
from __future__ import annotations

import math
import os
from collections import Counter
from typing import Optional

from .base import OLE_MAGIC, detect_encoding, open_rb

ZIP = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
MAGIC = {
    ".docx": ZIP + (OLE_MAGIC,), ".xlsx": ZIP + (OLE_MAGIC,), ".xlsm": ZIP + (OLE_MAGIC,), ".pptx": ZIP + (OLE_MAGIC,),
    ".hwpx": ZIP, ".zip": ZIP, ".hwp": (OLE_MAGIC,), ".xls": (OLE_MAGIC,), ".doc": (OLE_MAGIC,), ".ppt": (OLE_MAGIC,),
    ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",), ".bmp": (b"BM",),
    ".tif": (b"II*\x00", b"MM\x00*"), ".tiff": (b"II*\x00", b"MM\x00*"),
    ".odt": ZIP, ".ods": ZIP, ".odp": ZIP, ".msg": (OLE_MAGIC,), ".webp": (b"RIFF",), ".gif": (b"GIF8",),
    ".rtf": (b"{\\rtf",), ".7z": (b"7z\xbc\xaf\x27\x1c",), ".rar": (b"Rar!\x1a\x07",),
}
TEXT_LIKE = {".txt", ".log", ".md", ".json", ".xml", ".html", ".htm", ".sql", ".ini", ".yaml", ".yml", ".csv", ".tsv", ".eml"}
# 파일 앞부분에서 찾는 DRM 제품 표시 (사유 문구용 — 판정 자체는 1)·2)로 한다)
DRM_HINTS = {b"fasoo": "Fasoo DRM", b"drmone": "Fasoo DRM", b"markany": "MarkAny DRM", b"softcamp": "SoftCamp DRM",
             b"documentsafer": "Document SAFER"}

GENERIC_PROTECT = "DRM 등으로 암호화되었거나 확장자와 내용이 다른 파일"   # DRM 제품 표시가 없을 때의 사유 — 확장자 변조 판별 대상 (D-149)
ENTROPY_LIMIT = 7.5      # 바이트당 비트. 한글 UTF-8·CP949 문서는 약 5~7, 암호문은 8에 가깝다
CTRL_LIMIT = 0.02        # 텍스트에 거의 없는 제어문자(NUL 등) 비율


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values())


def _hint(head: bytes) -> str:
    low = head.lower()
    low16 = head.replace(b"\x00", b"").lower()
    for k, name in DRM_HINTS.items():
        if k in low or k in low16:
            return name
    return ""


def check_protected(path: str, ext: str) -> Optional[str]:
    """암호화·DRM으로 보이면 사유 문자열, 아니면 None."""
    try:
        with open_rb(path) as fh:
            head = fh.read(65536)
    except OSError:
        return None
    if not head:
        return None
    hint = _hint(head[:8192])
    label = f"{hint} 등으로 암호화된 문서로 보임" if hint else GENERIC_PROTECT
    if head.startswith(b"\x9b DRMONE"):      # Fasoo DRMONE 머리 표시 — 짧은 텍스트·CSV도 즉시 식별 (D-132)
        return label
    if ext in (".heic", ".heif"):            # ISO 미디어 형식: 앞 4바이트는 길이, 그 뒤 'ftyp'
        return None if head[4:8] == b"ftyp" else label
    if ext in MAGIC:
        if not head.startswith(MAGIC[ext]):
            return label
        return None
    if ext == ".pdf":
        return None if b"%PDF" in head[:1024] else label
    if ext in TEXT_LIKE:
        enc = detect_encoding(head)
        if enc.startswith("utf-16"):
            return None
        sample = head
        ctrl = sum(1 for b in sample if b < 9 or 13 < b < 32 and b != 27)
        if ctrl / len(sample) > CTRL_LIMIT:
            return label
        if len(sample) >= 4096 and entropy(sample) > ENTROPY_LIMIT:
            return label
        if hint and len(sample) < 4096 and entropy(sample) > 6.5:
            return label
    return None


def check_protected_ext(path: str) -> Optional[str]:
    return check_protected(path, os.path.splitext(path)[1].lower())
