"""여러 조각으로 나눈 압축 알아보기 (D-254): 자료.7z.001 …, 자료.part1.rar …, 자료.rar·자료.r00 …, 자료.zip·자료.z01 …

조각 하나로는 열 수 없는데 결과에 아예 나오지 않거나 '확장자 변조'·'손상'·'DRM' 으로 잘못 적혔다. 묶음마다 한 번, 맞는 까닭으로 알린다.
rar 는 앞 조각을 열면 7-Zip 이 같은 폴더의 다음 조각을 이어 읽으므로 앞 조각만 검사한다."""
from __future__ import annotations

import os
import re

from .base import long_path, open_rb

_NAME = re.compile(r"\.(?:7z|zip|rar|tar|tgz|gz)\.\d{3,4}$|\.part\d{1,5}\.rar$|\.[rz]\d\d$", re.I)
_LAST = frozenset("0123456789rRpP")                  # 조각이나 대표 조각이면 이름의 마지막 글자가 이 가운데 하나 — 파일이 많은 폴더에서 빨리 거르기
_BESIDE = {".rar": ".r00", ".zip": ".z01"}           # 이 이름의 파일이 옆에 있으면 보통 압축이 아니라 대표 조각
CANNOT = "조각째로는 열 수 없음. 압축을 푼 폴더를 검사해 주세요"
LONE = f"여러 조각으로 나눈 압축의 한 조각 — {CANNOT}"


def is_piece(name: str) -> bool:
    """이름만 보아도 조각인지. 대표 조각인 '자료.rar'·'자료.zip' 은 보통 압축과 이름이 같아 거짓"""
    return name[-1:] in _LAST and bool(_NAME.search(name))


def key(name: str):
    """(묶음, 차례). 차례 1 이 묶음을 대표하는 파일 — 자료.7z.001, 자료.part1.rar, 자료.rar, 자료.zip. 압축이 아니면 None"""
    low = name.lower()
    stem, ext = os.path.splitext(low)
    if ext in _BESIDE and not is_piece(low):
        return (ext, stem), 1
    if not is_piece(low):
        return None
    if ext == ".rar":
        stem, _, n = stem.rpartition(".part")
        return ("part", stem), int(n)
    n = int(ext[-2:]) if ext[1] in "rz" else int(ext[1:])
    return ({"r": ".rar", "z": ".zip"}.get(ext[1], "#"), stem), n + {"r": 2, "z": 1}.get(ext[1], 0)


def find(names) -> dict:
    """{조각 이름: (그 묶음에서 대표로 알릴 이름, 조각 수)}. 보통 압축과, 혼자 있는 첫 조각(통째로 다 든 것일 수 있음)은 넣지 않는다.
    '.partN.rar' 는 가운데 조각이 없으면 그 앞과 뒤를 따로 묶는다 — 7-Zip 이 거기서부터 다시 읽을 수 있다."""
    sets, out = {}, {}
    for name in names:
        k = key(name) if name[-1:] in _LAST else None
        if k:
            sets.setdefault(k[0], {}).setdefault(k[1], name)
    for (kind, _), got in sets.items():
        runs = {}
        for i, n in enumerate(sorted(got)):
            runs.setdefault(n - i if kind == "part" else 0, []).append(n)       # 차례가 이어지는 동안은 n - i 가 같음
        for run in runs.values():
            if len(run) > 1 or run[0] > 1:
                out.update(dict.fromkeys((got[n] for n in run), (got[run[0]], len(run))))
    return out


def why(name: str, count: int) -> str:
    """대표 조각에 적을 까닭"""
    (kind, _), n = key(name)
    gone = "" if n == 1 else f", {kind if kind in _BESIDE else '첫 조각'} 없음"
    return f"여러 조각으로 나눈 압축(조각 {count}개{gone}) — {CANNOT}"


def is_whole(path, real) -> bool:
    """이름은 조각이지만 압축이 통째로 든 파일인지 — 작은 압축은 나눠 만들어도 '.001' 하나로 끝난다. real: 내용으로 본 형식"""
    if real != ".7z":
        return bool(real)                             # zip 은 맨 끝에 목록이 있어야 알아보고, tar·gz·rar 는 있는 데까지 읽고 뒷부분을 알림
    with open_rb(path) as fh:
        head = fh.read(32)
        size = fh.seek(0, 2)
    return len(head) == 32 and 32 + int.from_bytes(head[12:20], "little") + int.from_bytes(head[20:28], "little") <= size


def beside(path: str) -> tuple:
    """검사할 파일이 조각이면 같은 폴더를 보고 (열 수 없는 까닭, 함께 읽는 조각 수). 보통 파일이면 ('', 0)"""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    mate = _BESIDE.get(ext.lower())
    if not is_piece(name) and not (mate and os.path.exists(long_path(os.path.join(folder, stem + mate)))):
        return "", 0
    try:
        got = find(os.listdir(long_path(folder or ".")))
    except OSError:
        got = {}
    lead, count = got.get(name) or find([name]).get(name, ("", 0))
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
    return bool(k) and k[0][0] == "part" and k[1] > 1
