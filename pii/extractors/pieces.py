"""여러 조각으로 나눈 압축 알아보기 (D-254): 자료.7z.001 …, 자료.part1.rar …, 자료.rar·자료.r00 …, 자료.zip·자료.z01 …

조각 하나로는 열 수 없는데 결과에 아예 나오지 않거나 '확장자 변조'·'손상'·'DRM' 으로 잘못 적혔다. 묶음마다 한 번, 맞는 까닭으로 알린다.
rar 는 앞 조각을 열면 7-Zip 이 같은 폴더의 다음 조각을 이어 읽으므로 앞 조각만 검사한다.
이름만 조각 같은 온전한 압축(백업.zip.2026, 상관없는 자료.z01 옆의 자료.zip)은 나눈 것이 아니므로 하나씩 검사한다 (D-262)."""
from __future__ import annotations

import os
import re
import struct

from .base import long_path, open_rb

_NAME = re.compile(r"\.(?:7z|zip|rar|tar|tgz|gz)\.\d{3,4}$|\.part\d{1,5}\.rar$|\.[rz]\d\d$", re.I)
_YEAR = re.compile(r"\.[1-9]\d{3}$")                # 999번 다음의 조각과 해(백업.zip.2026)는 이름이 같은 꼴 — 앞 조각이 함께 있을 때만 조각으로 본다
_LAST = frozenset("0123456789rRpP")                  # 조각이나 대표 조각이면 이름의 마지막 글자가 이 가운데 하나 — 파일이 많은 폴더에서 빨리 거르기
_BESIDE = {".rar": ".r00", ".zip": ".z01"}           # 이 이름의 파일이 옆에 있으면 보통 압축이 아니라 대표 조각
CANNOT = "조각째로는 열 수 없음. 압축을 푼 폴더를 검사해 주세요"
LONE = f"여러 조각으로 나눈 압축의 한 조각 — {CANNOT}"


def is_piece(name: str) -> bool:
    """이름만 보아도 조각인지. 대표 조각인 '자료.rar'·'자료.zip' 은 보통 압축과 이름이 같아 거짓"""
    return name[-1:] in _LAST and bool(_NAME.search(name)) and not _YEAR.search(name)


def key(name: str):
    """(묶음, 차례). 차례 1 이 묶음을 대표하는 파일 — 자료.7z.001, 자료.part1.rar, 자료.rar, 자료.zip. 압축이 아니면 None"""
    low = name.lower()
    stem, ext = os.path.splitext(low)
    if not _NAME.search(low):
        return ((ext, stem), 1) if ext in _BESIDE else None
    if ext == ".rar":
        stem, _, n = stem.rpartition(".part")
        return ("part", stem), int(n)
    n = int(ext[-2:]) if ext[1] in "rz" else int(ext[1:])
    return ({"r": ".rar", "z": ".zip"}.get(ext[1], "#"), stem), n + {"r": 2, "z": 1}.get(ext[1], 0)


def find(names, folder=None) -> dict:
    """{조각 이름: (그 묶음에서 대표로 알릴 이름, 조각 수)}. 보통 압축과, 혼자 있는 첫 조각(통째로 다 든 것일 수 있음)은 넣지 않는다.
    '.partN.rar' 는 가운데 조각이 없으면 그 앞과 뒤를 따로 묶는다 — 7-Zip 이 거기서부터 다시 읽을 수 있다.
    folder: 그 파일들이 있는 폴더 — 주면 이름만 같은 온전한 압축을 열어 보고 뺀다. 압축·메일 안의 파일은 꺼내야 알 수 있어 이름으로만 본다."""
    sets, out = {}, {}
    for name in names:
        k = key(name) if name[-1:] in _LAST else None
        if k:
            sets.setdefault(k[0], {}).setdefault(k[1], name)
    for (kind, _), got in sets.items():
        order = sorted(got)
        if order[0] >= 1000 or order == [1]:
            continue
        if folder is not None:
            def alone(n, got=got):
                return whole(long_path(os.path.join(folder, got[n])), n)
            if any([alone(n) for n in order[:2]]):    # 앞의 둘이 모두 조각이면 진짜로 나눈 것 — 나머지(수백 개일 수 있음)는 열어 보지 않는다
                order = [n for n in order if not alone(n)]
        runs = {}
        for i, n in enumerate(order):
            runs.setdefault(n - i if kind == "part" else 0, []).append(n)       # 차례가 이어지는 동안은 n - i 가 같음
        for run in runs.values():
            if len(run) > 1 or run[0] > 1:
                out.update(dict.fromkeys((got[n] for n in run), (got[run[0]], len(run))))
    return out


def why(name: str, count: int) -> str:
    """대표 조각에 적을 까닭"""
    (kind, _), n = key(name)
    gone = "" if n < 2 else f", {f'맞는 {kind}' if kind in _BESIDE else '첫 조각'} 없음"      # split 은 000 부터 매긴다
    return f"여러 조각으로 나눈 압축(조각 {count}개{gone}) — {CANNOT}"


def is_whole(path, real) -> bool:
    """이름은 조각이지만 압축이 통째로 든 파일인지 — 작은 압축은 나눠 만들어도 '.001' 하나로 끝난다. real: 내용으로 본 형식"""
    return whole(path) if real == ".7z" else bool(real)      # zip 은 맨 끝에 목록이 있어야 알아보고, tar·gz·rar 는 있는 데까지 읽고 뒷부분을 알림


def whole(path, n: int = 1) -> bool:
    """그 파일 하나로 열리는 압축인지 — 압축의 머리와 끝에 적힌 것으로 본다 (D-262). n: 이름으로 본 차례"""
    try:
        with open_rb(path) as fh:
            head = fh.read(512)
            size = fh.seek(0, 2)
            if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
                return _one_zip(fh, size)
            if head.startswith(b"7z\xbc\xaf\x27\x1c"):
                return len(head) >= 32 and 32 + sum(struct.unpack("<2Q", head[12:28])) <= size
            if head.startswith(b"Rar!\x1a\x07"):
                return _one_rar(head)
            if head[257:262] == b"ustar":
                fh.seek(-min(size, 1024), 2)
                return fh.read() == bytes(1024)       # tar 는 빈 칸 두 개로 끝난다
            return n > 1 and head.startswith(b"\x1f\x8b\x08")      # gz 는 끝까지 풀어야 알 수 있지만, 나눈 것이면 둘째 조각부터는 머리로 시작하지 않는다
    except (OSError, IndexError):
        return False


def _one_zip(fh, size: int) -> bool:
    """끝의 기록에 디스크가 하나라고 적혀 있고, 목록이 이 파일 안에 있는지. 나눈 것의 .zip 에는 마지막 조각의 번호가 적혀 있다."""
    base = max(0, size - 65557)
    fh.seek(base)
    tail = fh.read()
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) < at + 22:
        return False
    disk, first, here, every, length, start = struct.unpack("<4H2L", tail[at + 4:at + 20])
    if 0xFFFF in (disk, first, here, every) or 0xFFFFFFFF in (length, start):      # 큰 압축은 바로 앞에 따로 적는다 (zip64)
        big = tail[max(0, at - 20):at]
        return big[:4] == b"PK\x06\x07" and int.from_bytes(big[16:20], "little") < 2
    return disk == first == 0 and start + length <= base + at


def _one_rar(head: bytes) -> bool:
    """머리에 '나눈 것' 표시가 없는지. 파일 이름까지 잠근 rar5 는 알 수 없어 거짓"""
    if head[6] == 0:                                  # rar4
        return head[9] == 0x73 and not head[10] & 1
    at = 12

    def num():
        nonlocal at
        v = shift = 0
        while True:
            at += 1
            v |= (head[at - 1] & 0x7F) << shift
            shift += 7
            if head[at - 1] < 0x80:
                return v
    num()                                             # 머리의 크기
    kind, flags = num(), num()
    if flags & 1:
        num()                                         # 덧붙은 것의 크기
    return kind == 1 and not num() & 1


def beside(path: str) -> tuple:
    """검사할 파일이 조각이면 같은 폴더를 보고 (열 수 없는 까닭, 함께 읽는 조각 수). 보통 파일이면 ('', 0)"""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    mate = _BESIDE.get(ext.lower())
    if not is_piece(name) and not (mate and os.path.exists(long_path(os.path.join(folder, stem + mate)))):
        return "", 0
    try:
        names = os.listdir(long_path(folder or "."))
    except OSError:
        names = []
    mine = key(name)[0]
    lead, count = find([name, *(n for n in names if n[-1:] in _LAST and (key(n) or ("",))[0] == mine)], folder).get(name, ("", 0))
    if not count:
        return "", 0
    (kind, _), n = key(lead)
    if kind != "part" and (kind, n) != (".rar", 1):
        return why(lead, count), 0
    if lead == name:
        return "", count
    return f"여러 조각으로 나눈 압축의 {key(name)[1]}번째 조각 — 앞 조각({lead})을 검사할 때 함께 읽음", 0


def headless(path: str) -> bool:
    """앞 조각이 없는 '.partN.rar' 인지 — 거기서 시작하는 파일부터만 읽을 수 있다"""
    k = key(os.path.basename(path))
    return bool(k) and k[0][0] == "part" and k[1] > 1 and not whole(path)
