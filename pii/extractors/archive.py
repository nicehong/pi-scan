"""압축 파일(zip) 안의 파일 검사 (D-50).

안의 파일을 하나씩 임시 폴더에 꺼내 형식별 추출기로 읽고, 위치에 '안의 경로 › 위치'를 붙여 내보낸다.
- 꺼낸 임시 파일은 읽은 직후 무작위 값으로 덮어쓴 뒤 지운다(검사 기록에는 남기지 않음).
- 안의 파일 형식은 설정 › 파일 형식을 따른다. 압축 안의 압축은 2단계까지 연다.
- 압축 폭탄 방지: 파일 수·풀린 크기 합계·압축률 상한. 크기 상한(max_file_mb)은 안의 파일에도 적용.
- 한글 이름: UTF-8 표시가 없는 이름은 Windows 기본(CP949)으로 다시 읽는다.
- 암호가 걸린 안의 파일은 건너뛰고 사유를 남긴다(모두 걸렸으면 '암호가 걸린 압축 파일').
같은 순서로 다시 읽으면 같은 레코드 번호가 나오므로 [검출 값 보기]도 그대로 동작한다.

나눠 검사 (D-77): 검사하는 zip 자체(맨 바깥)에서는 레코드 번호를 안의 파일마다 1부터 다시 매기고
seg.zidx(안의 몇 번째 파일)를 붙인다. settings['_zip_members'](번호 집합)가 있으면 그 파일만 읽는다
— 큰 zip 하나를 여러 작업자가 나눠 맡을 때와 [검출 값 보기]에서 그 파일만 다시 읽을 때 쓴다.
"""
from __future__ import annotations

import os
import secrets
import shutil
import tempfile
import zipfile

from .base import CannotScan, resume_marker

MAX_MEMBERS = 20000
MAX_TOTAL = 4 * 1024 ** 3          # 풀린 크기 합계 상한 4GB
BOMB_RATIO, BOMB_MIN = 200, 50 * 1024 ** 2   # 50MB 넘게 풀리면서 압축률이 200배를 넘으면 폭탄으로 봄
MAX_DEPTH = 2
SEP = " › "


def member_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("cp949")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _shred(path: str):
    try:
        size = os.path.getsize(path)
        with open(path, "r+b", buffering=0) as fh:
            left = size
            while left > 0:
                n = min(left, 1 << 20)
                fh.write(secrets.token_bytes(n))
                left -= n
        os.remove(path)
    except OSError:
        try:
            os.remove(path)
        except OSError:
            pass


def hinted_ext(ext: str) -> bool:
    """안에서 위치 표시(zidx: PDF 쪽·동영상 화면 시각)를 주는 형식."""
    from . import VIDEO_EXT
    return ext == ".pdf" or ext in VIDEO_EXT


def relabel(seg, k: int, root: bool, state: dict, ext: str):
    """압축 안 파일의 검사 단위에 번호를 다시 매긴다 (D-95).
    맨 바깥 압축이고 안의 파일이 PDF·동영상이면 그 쪽·화면 안 번호를 그대로 두고 위치 표시를 zj 로 옮겨,
    [검출 값 보기]가 그 쪽·화면만 다시 읽게 한다. 그 밖에는 안의 파일마다 1부터 이어 센 번호."""
    if root and hinted_ext(ext) and seg.zidx >= 0:
        seg.zj = seg.zidx
    else:
        state["rid"] += 1
        seg.record_id = state["rid"]
        seg.zj = -1
    seg.zidx = k if root else -1
    return seg


def cleanup_leftovers(since: float):
    """중지로 끝낸 작업자가 지우지 못한 임시 폴더(piscan_*)를 덮어써 지운다 — 이번 검사 시작 뒤에 만든 것만 (D-92)."""
    base = tempfile.gettempdir()
    try:
        names = [n for n in os.listdir(base) if n.startswith("piscan_")]
    except OSError:
        return
    for n in names:
        d = os.path.join(base, n)
        try:
            if not os.path.isdir(d) or os.path.getmtime(d) < since - 1:
                continue
        except OSError:
            continue
        for dirpath, _, files in os.walk(d):
            for f in files:
                _shred(os.path.join(dirpath, f))
        shutil.rmtree(d, ignore_errors=True)


def extract_archive(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    """압축 형식에 맞는 꺼내기: zip 은 Python, 7z·rar 는 함께 넣은 7-Zip (D-68). 안의 압축도 이것으로 연다."""
    if os.path.splitext(path)[1].lower() == ".zip":
        return extract_zip(path, settings, prefix, depth, state)
    from .sevenzip import extract_7z
    return extract_7z(path, settings, prefix, depth, state)


def extract_zip(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    from . import ARCHIVE_EXT, EXTRACTORS, VIDEO_EXT, allowed_ext
    from .protect import check_protected
    report = settings.get("_zip_report")
    top = state is None
    root = top and not prefix and depth == 0          # 검사하는 zip 자체 (메일 첨부 zip 은 prefix 가 있음)
    only = settings.get("_zip_members") if root else None
    state = state if state is not None else {"rid": 0, "total": 0, "scanned": 0}
    # 큰 파일 안에서 이어서 검사 (D-109): 맨 바깥 압축만 '안의 몇 번째 파일까지 끝남'. 안의 파일은 표시를 남기지 않음
    zres = bool(settings.get("_resumable")) and root and only is None
    zck = settings.get("_resume_ck") if root else None
    zck = zck if (zck and zck.get("kind") == "zip") else None
    if zck:
        state.update(total=int(zck["total"]), scanned=int(zck["scanned"]))
    settings = dict(settings, _resumable=False, _resume_ck=None)
    allow = allowed_ext(settings.get("file_groups"))
    limit = int(settings.get("max_file_mb", 500)) * 1024 * 1024

    def note(inner, why):
        if report is not None:
            report.append((prefix + inner, why))

    stats = settings.get("_zip_stats") if root else None

    def mark(seg, k):
        seg.zidx = k if root else -1               # 안의 압축에서 온 것: 위치 표시 없이 이어 센 번호 (relabel 이 이미 매김)
        seg.zj = -1
        return seg

    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise CannotScan(f"압축 파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
    from ..tempfiles import make_dir
    tmpdir = make_dir()                          # 주인 프로세스 번호를 적어 둠 — 강제 종료로 남으면 다음 실행 때 지움 (D-103)
    try:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_MEMBERS:
            raise CannotScan(f"압축 안의 파일이 너무 많음 ({len(infos):,}개, 상한 {MAX_MEMBERS:,}개)")
        if infos and all(i.flag_bits & 0x1 for i in infos):
            raise CannotScan("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
        prog = settings.get("_progress")
        n_mine = len(infos) if only is None else len([k for k in range(len(infos)) if k in only])
        pos = -1
        for k, info in enumerate(infos):
            if only is not None and k not in only:
                continue
            pos += 1
            if zck and k < int(zck["next"]):
                continue                                 # 지난번에 끝난 안의 파일
            if zres and k > 0:
                yield resume_marker({"kind": "zip", "next": k, "total": state["total"], "scanned": state["scanned"]})
            inner_settings = settings
            if prog is not None:                     # 안의 파일 진행을 압축 전체 진행으로 바꿔 알림 (D-97)
                from ..scanner import scaled_progress
                nm = member_name(info)
                prog(frac=pos / max(1, n_mine), text=f"{pos + 1}/{n_mine}", where=nm)
                inner_settings = dict(settings, _progress=scaled_progress(prog, pos, n_mine, f"{pos + 1}/{n_mine}", nm))
            if root:
                state["rid"] = 0                     # 안의 파일마다 레코드 번호를 새로 (나눠 검사해도 같은 번호)
                if stats is not None and report is not None:
                    stats.setdefault("marks", []).append((k, len(report)))   # 이 파일부터의 건너뜀 기록 시작 위치
            inner = member_name(info)
            ext = os.path.splitext(inner)[1].lower()
            nested = ext in ARCHIVE_EXT
            if ext not in EXTRACTORS and not nested:
                if ext in VIDEO_EXT:
                    note(inner, "동영상 — 내용은 검사하지 않음")
                continue                                             # 지원하지 않는 형식은 조용히 건너뜀
            if ext not in allow:
                note(inner, "설정 › 파일 형식에서 끈 형식")
                continue
            if info.flag_bits & 0x1:
                note(inner, "암호가 걸린 파일")
                continue
            if info.file_size > limit:
                note(inner, f"파일 크기 상한({settings.get('max_file_mb', 500)}MB) 초과")
                continue
            if info.file_size > BOMB_MIN and info.file_size > BOMB_RATIO * max(1, info.compress_size):
                note(inner, "압축률이 비정상적으로 높아 열지 않음 (압축 폭탄 의심)")
                continue
            state["total"] += info.file_size
            if state["total"] > MAX_TOTAL:
                note(inner, "압축을 푼 크기 합계 상한(4GB)을 넘어 나머지는 검사하지 않음")
                break
            if nested and depth >= MAX_DEPTH:
                note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
                continue
            tmp = os.path.join(tmpdir, f"m{secrets.token_hex(6)}{ext}")
            try:
                with zf.open(info) as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                if nested:
                    for seg in extract_archive(tmp, inner_settings, prefix + inner + SEP, depth + 1, state):
                        yield mark(seg, k)
                    continue
                if info.file_size == 0:
                    continue
                why = check_protected(tmp, ext)
                if why:
                    note(inner, why)
                    continue
                state["scanned"] += 1
                for seg in EXTRACTORS[ext](tmp, inner_settings):
                    seg.loc_prefix = f"{prefix}{inner}{SEP}{seg.loc_prefix}"     # 쪽보다 앞에 안의 경로
                    seg.member = prefix + inner
                    yield relabel(seg, k, root, state, ext)
            except CannotScan as e:
                note(inner, str(e))
            except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as e:
                note(inner, f"꺼내지 못함 ({type(e).__name__})")
            finally:
                if os.path.exists(tmp):
                    _shred(tmp)
        if stats is not None:
            stats["scanned"] = state["scanned"]
        if top and state["scanned"] == 0 and only is None:
            skipped = len(report) if report is not None else 0
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {skipped}개)" if skipped else ""))
    finally:
        zf.close()
        shutil.rmtree(tmpdir, ignore_errors=True)
