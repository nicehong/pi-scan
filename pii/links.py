"""연결 폴더(정션)와 실제 위치 (D-247).

Windows 의 연결 폴더는 탐색기에서 보통 폴더처럼 보이지만 안에 든 파일은 이어진 다른 곳에 있다. 검사할 때는 실제로 같은 폴더에
한 번만 들어가고(scanner._list), 연결 폴더로 찾은 파일은 결과·조치 창·조치 이력에 실제 위치를 함께 남긴다.
"""
from __future__ import annotations

import os

from .extractors.base import from_extended, long_path

MOUNT_POINT = 0xA0000003       # IO_REPARSE_TAG_MOUNT_POINT: 정션과, 폴더에 연결한 드라이브


def folder_info(path: str) -> tuple:
    """(폴더 속성, 연결 폴더인지). 이어진 곳이 아니라 그 폴더 자신의 것을 본다. Windows 가 아니면 (0, False).
    OneDrive 처럼 다른 까닭으로 표지가 붙은 폴더와 심볼릭 링크는 연결 폴더로 보지 않는다."""
    if os.name != "nt":
        return 0, False
    try:
        st = os.lstat(long_path(path))
    except (OSError, ValueError):
        return 0, False
    return st.st_file_attributes, st.st_reparse_tag == MOUNT_POINT


def key(path: str) -> str:
    """두 경로가 같은 곳인지 견줄 때 쓰는 글자 — 대소문자와 끝의 구분자를 맞춘다."""
    return os.path.normcase(path).rstrip(os.sep)


def real_dir(path: str) -> str:
    """연결을 모두 따라간 폴더의 실제 위치. 알 수 없으면 받은 경로 그대로."""
    try:
        p = from_extended(os.path.realpath(long_path(path)))
    except (OSError, ValueError):
        return path
    return p if os.path.isabs(p) else path         # 드라이브 글자가 없는 드라이브는 'Volume{…}' 로 나와 사람이 쓸 수 없음


def folder_id(path: str) -> tuple:
    """폴더 번호 (디스크, 번호) — 어디로 이어졌는지 경로로 알 수 없는 연결(파일 서버 안의 연결 폴더 등)을 견줄 때 쓴다.
    열 수 없거나 번호를 알려 주지 않는 곳이면 OSError."""
    st = os.stat(long_path(path))
    if not st.st_ino:
        raise OSError(0, "연결 폴더가 어디로 이어졌는지 알 수 없음", path)
    return st.st_dev, st.st_ino


def ids_above(link: str) -> set:
    """link 위에 있는 폴더들의 번호 — 이 가운데 하나로 이어진 연결은 되돌아가는 것."""
    out, p, up = set(), link, os.path.dirname(link)
    while up != p:
        try:
            out.add(folder_id(up))
        except OSError:
            pass                                   # 서버 이름처럼 폴더가 아닌 윗자리
        p, up = up, os.path.dirname(up)
    return out


def walk_inside(top: str):
    """os.walk 과 같되 연결 폴더로는 들어가지 않는다 — 그 안의 파일은 top 밖의 것이다. (os.walk 은 심볼릭 링크만 거른다)"""
    for root, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if not folder_info(os.path.join(root, d))[1]]
        yield root, dirs, files


def real_place(path: str, memo: dict | None = None) -> str:
    """파일 경로 가운데 연결된 폴더(정션·심볼릭 링크)가 있으면 파일의 실제 위치, 없으면 ''.
    네트워크 드라이브나 subst 로 만든 드라이브 글자는 연결 폴더가 아니다. memo: 여러 파일을 볼 때 같은 폴더를 한 번만 보게 하는 사전."""
    memo = {} if memo is None else memo

    def linked(folder: str) -> bool:
        if folder not in memo:
            up = os.path.dirname(folder)
            memo[folder] = up != folder and (os.path.islink(long_path(folder)) or folder_info(folder)[1] or linked(up))
        return memo[folder]
    folder, name = os.path.split(os.path.abspath(path))
    if not linked(folder):
        return ""
    real = os.path.join(real_dir(folder), name)
    return "" if key(real) == key(os.path.join(folder, name)) else real
