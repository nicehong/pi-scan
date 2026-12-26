"""압축 파일(zip) 안의 파일 검사 (D-50).

안의 파일을 하나씩 임시 폴더에 꺼내 형식별 추출기로 읽고, 위치에 '안의 경로 › 위치'를 붙여 내보낸다.
- 꺼낸 임시 파일은 읽은 직후 무작위 값으로 덮어쓴 뒤 지운다(검사 기록에는 남기지 않음).
- 안의 파일 형식은 설정 › 파일 형식을 따른다. 압축 안의 압축은 8단계까지 연다(D-149). tar·gz 는 tarball.py.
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
import re
import secrets
import shutil
import tempfile
import time
import zipfile
import logging

log = logging.getLogger("pi-scan")

from .base import CannotScan, EncryptedArchive, MemPath, fail_text, resume_marker, source, unread_mark, unread_prefix

MAX_MEMBERS = 20000
MAX_ALL_MEMBERS = 100_000          # 중첩 압축·메일 첨부 전체에서 꺼내는 파일 수 상한 (D-167 — 같은 안쪽 zip 을 여러 번 넣은 증폭 방지)


def count_member(state: dict) -> bool:
    """꺼낼 파일 하나를 세고 전체 상한을 넘었으면 True"""
    state["members"] = state.get("members", 0) + 1
    return state["members"] > MAX_ALL_MEMBERS
MAX_TOTAL = 4 * 1024 ** 3          # 풀린 크기 합계 상한 4GB
BOMB_RATIO, BOMB_MIN = 200, 50 * 1024 ** 2   # 50MB 넘게 풀리면서 압축률이 200배를 넘으면 폭탄으로 봄
MAX_DEPTH = 8                      # 압축 안의 압축 단계 (D-149: 2→8, 크기·개수·폭탄 상한은 그대로)
SEP = " › "


def member_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("cp949")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def inner_ext(name: str) -> str:
    """안의 파일의 확장자. 이름 끝의 점과 빈칸은 Windows 가 없는 것으로 치는 글자 — '명부.csv.' 도 csv (D-254)"""
    return os.path.splitext(name.rstrip(". "))[1].lower()


def _names(path: str) -> int:
    """같은 내용을 가리키는 파일 이름의 수 (하드 링크)"""
    try:
        return os.stat(path).st_nlink
    except OSError:
        return 1


def _shred(path: str) -> str:
    """꺼낸 임시 파일을 무작위 값으로 덮어쓰고(디스크 반영 fsync) 지운다. 결과를 구분해 돌려준다 (D-123 ③):
    'ok' 덮어쓴 뒤 지움 · 'deleted_unwiped' 지웠지만 덮어쓰기가 실패하거나 일부만 됨 · 'left' 지우지 못하고 남음.
    덮어쓰기를 다 못 한 파일을 '안전하게 지웠다'고 하지 않는다. SSD·일부 파일 시스템은 덮어쓰기만으로 물리적 완전 삭제가
    보장되지 않는다(내부 재배치·저널·스냅숏). 링크는 그 이름만 지운다 — 가리키는 바깥 파일을 덮어쓰지 않게 (D-239).
    내용을 함께 쓰는 이름이 더 있으면(rar5 의 하드 링크) 이름만 지우고, 마지막 이름을 지울 때 덮어쓴다 — 아직 읽지 않은 파일이 깨지지 않게 (D-248)."""
    if not os.path.islink(path):
        try:
            os.chmod(path, 0o600)      # 압축 안에서 '읽기 전용'이던 파일은 Windows 에서 덮어쓰지도 지우지도 못해 원본이 임시 폴더에 남았음 (D-248)
        except OSError:
            pass
    if os.path.islink(path) or _names(path) > 1:
        try:
            os.remove(path)
        except OSError:
            return "left"
        return "ok"
    wiped = False
    try:
        size = os.path.getsize(path)
        with open(path, "r+b", buffering=0) as fh:
            left = size
            while left > 0:
                n = min(left, 1 << 20)
                fh.write(secrets.token_bytes(n))
                left -= n
            fh.flush()
            os.fsync(fh.fileno())
        wiped = True
    except OSError:
        pass
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        log.warning("임시 파일을 지우지 못함 — 다음 실행 때 다시 정리")      # 경로는 남기지 않음(안의 파일 이름이 개인정보일 수 있음)
        return "left"
    if not wiped:
        log.warning("임시 파일을 덮어쓰지 못하고 지움(덮어쓰기 실패·일부만 기록)")
        return "deleted_unwiped"
    return "ok"


MEMORY_MAX = 100 * 1024 * 1024      # 이보다 큰 안의 파일은 임시 폴더에 풀어 읽음 (작업자 여럿이 함께 읽어도 메모리가 넘치지 않게)
DISK_ONLY = {".7z", ".rar", ".tar", ".tgz", ".gz"}      # 7-Zip 이 파일로만 받거나 풀면 커지는 압축


def in_memory(ext: str, size: int) -> bool:
    from . import VIDEO_EXT
    return size <= MEMORY_MAX and ext not in DISK_ONLY and ext not in VIDEO_EXT


def _read_member(zf, info) -> bytes:
    """안의 파일을 읽는다. 압축 파일을 읽는 순간의 오류(공유 폴더·보안 프로그램)는 그때뿐일 수 있어 두 번 더 읽어 봄 (D-222)."""
    for i in range(3):
        try:
            with zf.open(info) as src:
                return src.read()
        except (zipfile.BadZipFile, OSError):
            if i == 2:
                raise
            time.sleep(0.2)


def on_disk(path):
    """메모리에 든 파일이 디스크가 필요한 형식(7z·동영상 등)이거나 너무 크면 그 이름으로 풀어 놓고 경로를 돌려준다."""
    if not isinstance(path, MemPath) or in_memory(os.path.splitext(path)[1].lower(), len(path.data)):
        return path
    with open(path, "wb") as fh:
        fh.write(path.data)
    return str(path)


def to_memory(path: str, ext: str):
    """이미 임시 폴더에 풀린 파일(7z·tar)을 바로 메모리로 옮기고 디스크에서는 덮어써 지운다 — 디스크에 있는 시간을 줄임 (D-219)."""
    if not in_memory(ext, os.path.getsize(path)):
        return path
    with open(path, "rb") as fh:
        mem = MemPath(path, fh.read())
    _shred(path)
    return mem


def hinted_ext(ext: str) -> bool:
    """안에서 위치 표시(zidx: PDF 쪽·동영상 화면 시각)를 주는 형식."""
    from . import VIDEO_EXT
    return ext == ".pdf" or ext in VIDEO_EXT


def relabel(seg, k: int, root: bool, state: dict, ext: str):
    """압축 안 파일의 검사 단위에 번호를 다시 매긴다 (D-95).
    맨 바깥 압축이고 안의 파일이 PDF·동영상이면 그 쪽·화면 안 번호를 그대로 두고 위치 표시를 zj로 옮겨,
    [검출 값 보기]가 그 쪽·화면만 다시 읽게 한다. 그 밖에는 안의 파일마다 1부터 이어 센 번호."""
    if root and hinted_ext(ext) and seg.zidx >= 0:
        seg.zj = seg.zidx
    else:
        state["rid"] += 1
        seg.record_id = state["rid"]
        seg.zj = -1
    seg.zidx = k if root else -1
    seg.box = (k,) + seg.box
    return seg


def reveal_pick(settings: dict, depth: int, prefix: str, inner: str, ext: str):
    """[검출 값 보기]에서 압축 안의 압축을 다시 읽을 때 (D-130): 검출 위치(settings['_reveal_loc'])로 가는 길에 있는
    파일만 읽고, 그 파일이 PDF면 그 쪽만 읽는다. 전에는 안쪽 압축 전체(모든 쪽 글자 인식)를 다시 읽어 수 분 걸렸다.
    돌려주는 값: None = 이 파일은 건너뜀, 아니면 이 파일에 더할 설정(dict). 힌트가 없거나 맨 바깥이면 {} (그대로)."""
    loc = settings.get("_reveal_loc")
    if not loc or depth < 1:
        return {}
    here = prefix + inner + SEP
    if not loc.startswith(here):
        return None
    if ext == ".pdf":
        m = re.match(r"(?:약 )?(\d+)쪽", loc[len(here):])
        if m:
            return {"_pdf_pages": {int(m.group(1)) - 1}}
    return {}


def extract_archive(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    """압축 형식에 맞는 꺼내기: zip은 Python, 7z·rar는 함께 넣은 7-Zip (D-68). 안의 압축도 이것으로 연다."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".zip", ".jar"):
        return extract_zip(path, settings, prefix, depth, state)     # jar 는 zip 구조 — 설정 파일만 (D-154)
    from .tarball import TAR_EXT, extract_tar
    if ext in TAR_EXT:
        return extract_tar(path, settings, prefix, depth, state)      # tar·tar.gz·tgz·gz (D-149)
    from .sevenzip import extract_7z
    return extract_7z(path, settings, prefix, depth, state)


def extract_zip(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    from . import ARCHIVE_EXT, EXTRACTORS, VIDEO_EXT, allowed_ext, pieces
    from .protect import check_protected
    from .sniff import JAR_SCAN_EXT, can_probe, member_kind, member_note
    report = settings.get("_zip_report")
    jar = path.lower().endswith(".jar")               # 자바 꾸러미: 설정·글자 파일만 (D-154)
    top = state is None
    root = top and not prefix and depth == 0          # 검사하는 zip 자체 (메일 첨부 zip은 prefix가 있음)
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
        seg.zidx = k if root else -1               # 안의 압축에서 온 것: 위치 표시 없이 이어 센 번호 (relabel이 이미 매김)
        seg.zj = -1
        seg.box = (k,) + seg.box
        return seg

    try:
        zf = zipfile.ZipFile(source(path))
    except (zipfile.BadZipFile, OSError) as e:
        raise CannotScan(f"압축 파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
    from ..tempfiles import make_dir, wipe_dir
    tmpdir = make_dir()                          # 주인 프로세스 번호를 적어 둠 — 강제 종료로 남으면 다음 실행 때 지움 (D-103)
    try:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_MEMBERS:
            raise CannotScan(f"압축 안의 파일이 너무 많음 ({len(infos):,}개, 상한 {MAX_MEMBERS:,}개)")
        if infos and all(i.flag_bits & 0x1 for i in infos):
            raise EncryptedArchive("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
        parts = pieces.find(map(member_name, infos))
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
            ext = inner_ext(inner)
            if jar and ext not in JAR_SCAN_EXT:
                continue                                 # jar 안의 .class·라이브러리 등은 건너뜀 (D-154)
            nested = ext in ARCHIVE_EXT
            pick = reveal_pick(settings, depth, prefix, inner, ext)
            if pick is None:
                continue                                 # [검출 값 보기]: 검출 위치로 가는 길이 아닌 파일 (D-130)
            if pick:
                inner_settings = dict(inner_settings, **pick)
            if inner in parts:                               # 여러 조각으로 나눈 압축: 묶음마다 한 번만 알림 (D-254)
                lead, count = parts[inner]
                if lead == inner:
                    note(inner, pieces.why(inner, count))
                continue
            probe = False
            if ext not in EXTRACTORS and not nested:
                if ext in VIDEO_EXT:
                    note(inner, "동영상 — 내용은 검사하지 않음")
                    continue
                if not can_probe(ext, settings):
                    continue                                         # 지원하지 않는 형식은 조용히 건너뜀
                probe = True                                         # 모르는 확장자: 꺼내서 내용으로 판별 (D-154)
            if not probe and ext not in allow:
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
            if count_member(state):
                note(inner, f"압축 전체에서 꺼낸 파일이 {MAX_ALL_MEMBERS:,}개를 넘어 나머지는 검사하지 않음")
                break
            state["total"] += info.file_size
            if state["total"] > MAX_TOTAL:
                note(inner, "압축을 푼 크기 합계 상한(4GB)을 넘어 나머지는 검사하지 않음")
                break
            if nested and depth >= MAX_DEPTH:
                note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
                continue
            tmp = os.path.join(tmpdir, f"m{secrets.token_hex(6)}{ext}")
            un0, done0, read_any = unread_mark(settings), state["scanned"], False
            try:
                if in_memory(ext, info.file_size):
                    tmp = MemPath(tmp, _read_member(zf, info))       # 디스크에 풀지 않음 (D-219)
                else:
                    with zf.open(info) as src, open(tmp, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
                real = None
                if not jar and info.file_size:
                    tmp, real = member_kind(tmp, ext, settings)      # 안의 파일도 내용으로 형식 판별 (D-154)
                if pieces.is_piece(inner) and not pieces.is_whole(tmp, real):
                    note(inner, pieces.LONE)
                    continue
                if real:
                    if real not in allow:
                        note(inner, f"{member_note(real)} — 설정 › 파일 형식에서 끈 형식")
                        continue
                    ext, nested = real, real in ARCHIVE_EXT
                    if nested and depth >= MAX_DEPTH:
                        note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
                        continue
                elif probe:
                    continue                                         # 내용으로도 모르는 형식
                if nested:
                    for seg in extract_archive(tmp, inner_settings, prefix + inner + SEP, depth + 1, state):
                        if real:
                            seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                        read_any = True
                        yield mark(seg, k)
                    continue
                if info.file_size == 0:
                    continue
                why = check_protected(tmp, ext)
                if why:
                    note(inner, why)
                    continue
                state["scanned"] += 1
                for seg in EXTRACTORS[ext](tmp, dict(inner_settings, _nest=(depth + 1, state))):   # 안의 메일도 깊이·상한을 이어 셈 (D-167)
                    seg.loc_prefix = f"{prefix}{inner}{SEP}{seg.loc_prefix}"     # 쪽보다 앞에 안의 경로
                    seg.member = prefix + inner
                    if real:
                        seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                    read_any = True
                    yield relabel(seg, k, root, state, ext)
            except MemoryError:
                raise
            except Exception as e:                   # 깨진 문서는 어떤 오류든 낼 수 있음 — 그 파일만 건너뛰고 나머지는 끝까지 (D-248)
                if not read_any:
                    state["scanned"] = done0            # 읽지 못한 파일은 세지 않음 — 하나도 읽지 못한 압축이 '이상 없음'이 되지 않게
                note(inner, fail_text(e, "꺼내지 못함"))
            finally:
                unread_prefix(settings, un0, inner)
                if os.path.exists(tmp):
                    _shred(tmp)
        if top and state["scanned"] == 0 and only is None and not jar:     # 설정 파일 없는 jar 는 '검사 못함'이 아님
            skipped = len(report) if report is not None else 0
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {skipped}개)" if skipped else ""))
    finally:
        if stats is not None:
            stats["scanned"] = state["scanned"]          # 읽다가 멈췄어도 거기까지 읽은 수 (D-265)
        zf.close()
        wipe_dir(tmpdir)
