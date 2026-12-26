"""tar · tar.gz · tgz · gz 꺼내기 (D-149 ③, 표준 라이브러리 tarfile·gzip 만 — 새 구성요소 없음).

zip 과 같은 규칙을 따른다: 켜 둔 형식만, 파일 크기 상한, 풀린 크기 합계 상한(4GB), 안의 파일 수 상한,
압축 폭탄 의심(압축 파일 크기의 200배를 넘게, 50MB 넘게 풀리면 멈춤), 압축 안의 압축 단계 상한,
보호(DRM·변조) 확인, 꺼낸 임시 파일 덮어써 지우기, 건너뛴 파일 사유 기록.

tar 는 안의 파일을 앞에서부터 차례로만 읽는다(스트림 방식 'r|*'): gz 로 묶인 tar 를 두 번 풀지 않는다.
일반 파일만 꺼내고 링크·장치 파일은 건너뛴다. 꺼낸 내용은 무작위 이름의 임시 파일로만 쓰므로
안의 경로('../' 등)가 밖을 가리켜도 아무 데도 풀리지 않는다.
"""
from __future__ import annotations

import gzip
import os
import secrets
import tarfile
import zlib

from .base import CannotScan, fail_text, resume_marker, unread_mark, unread_prefix

TAR_EXT = {".tar", ".tgz", ".gz"}


def _name(raw: str) -> str:
    """tar 안 이름: UTF-8 로 읽고, 깨진 바이트(옛 한국어 Windows 에서 만든 tar)는 cp949 로 다시 읽는다."""
    if any(0xDC80 <= ord(c) <= 0xDCFF for c in raw):
        b = raw.encode("utf-8", "surrogateescape")
        for enc in ("cp949", "latin-1"):
            try:
                return b.decode(enc)
            except UnicodeDecodeError:
                continue
    return raw


def _gz_stem(name: str) -> str:
    """'자료.csv.gz' → '자료.csv'. 이름이 .gz 로 끝나지 않으면(확장자를 바꾼 gz·임시 복사본) '내용' (D-167)."""
    return (name[:-3] if name.lower().endswith(".gz") else "") or "내용"


def _copy_capped(src, dst_path: str, cap: int) -> int:
    """src 를 dst_path 로 cap 바이트까지만 복사. 넘으면 -1."""
    n = 0
    with open(dst_path, "wb") as dst:
        while True:
            b = src.read(1 << 20)
            if not b:
                return n
            n += len(b)
            if n > cap:
                return -1
            dst.write(b)


_HDR_MAX = 1 << 20          # 긴 이름(GNU LongLink)·pax 머리 정보 크기 상한 — 머리에 적힌 크기만큼 메모리로 읽기 때문 (D-167)
_HEADERS_MAX = 100_000      # 폴더·링크까지 센 항목 수 상한 — 스트림 목록이 끝없이 쌓이지 않게 (D-167)


class _SafeTarInfo(tarfile.TarInfo):
    @classmethod
    def fromtarfile(cls, tf):
        """가운데의 머리 정보가 깨졌거나 거기서 잘렸으면 tarfile 은 끝에 닿은 것처럼 조용히 멈춘다 — 까닭을 남겨 뒤에서 알린다 (D-254)"""
        try:
            return super().fromtarfile(tf)
        except tarfile.HeaderError as e:
            tf.stopped = e
            raise

    def _proc_gnulong(self, tf):
        if self.size > _HDR_MAX:
            raise tarfile.HeaderError("긴 이름 머리 정보가 비정상적으로 큼")
        return super()._proc_gnulong(tf)

    def _proc_pax(self, tf):
        if self.size > _HDR_MAX:
            raise tarfile.HeaderError("pax 머리 정보가 비정상적으로 큼")
        return super()._proc_pax(tf)


def _is_tar(path: str) -> bool:
    try:
        with tarfile.open(path, "r|*", tarinfo=_SafeTarInfo) as tf:
            tf.next()
        return True
    except (tarfile.TarError, OSError, EOFError, zlib.error):
        return False


def extract_tar(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    from . import ARCHIVE_EXT, EXTRACTORS, VIDEO_EXT, allowed_ext, pieces
    from .archive import (BOMB_MIN, BOMB_RATIO, MAX_ALL_MEMBERS, MAX_DEPTH, MAX_MEMBERS, MAX_TOTAL, SEP, _shred, count_member,
                          extract_archive, inner_ext, relabel, reveal_pick, to_memory)
    from .protect import check_protected
    from .sniff import can_probe, member_kind, member_note
    report = settings.get("_zip_report")
    top = state is None
    root = top and not prefix and depth == 0
    only = settings.get("_zip_members") if root else None
    state = state if state is not None else {"rid": 0, "total": 0, "scanned": 0}
    zres = bool(settings.get("_resumable")) and root and only is None
    zck = settings.get("_resume_ck") if root else None
    zck = zck if (zck and zck.get("kind") == "zip") else None
    if zck:
        state.update(total=int(zck["total"]), scanned=int(zck["scanned"]))
    settings = dict(settings, _resumable=False, _resume_ck=None)
    allow = allowed_ext(settings.get("file_groups"))
    limit = int(settings.get("max_file_mb", 500)) * 1024 * 1024
    stats = settings.get("_zip_stats") if root else None
    prog = settings.get("_progress")
    try:
        packed = max(1, os.path.getsize(path))
    except OSError as e:
        raise CannotScan(f"압축 파일을 열 수 없음 ({type(e).__name__})")
    bomb_cap = max(BOMB_MIN, BOMB_RATIO * packed)       # 이 압축 하나에서 풀어도 되는 크기

    def note(inner, why):
        if report is not None:
            report.append((prefix + inner, why))

    def mark(seg, k):
        seg.zidx = k if root else -1
        seg.zj = -1
        seg.box = (k,) + seg.box                 # 안의 압축이 바뀌면 앞 줄 문맥을 비우게 — zip·7z 와 같게 (D-254)
        return seg

    def members():
        """(번호, 안의 이름, 크기, 내용 읽개 또는 None). 일반 파일만. 단일 gz 는 파일 하나."""
        ext0 = os.path.splitext(path)[1].lower()
        if ext0 == ".gz" and not _is_tar(path):
            base = os.path.basename(path)
            stem = "내용" if base.startswith("real.") and not prefix else _gz_stem(base)   # 확장자 변조 임시 복사본 이름은 내보이지 않음 (D-167)
            if prefix:                                   # 안의 압축·첨부: 임시 이름 대신 바깥에서 붙인 이름의 줄기
                last = prefix.strip().rstrip(SEP.strip()).strip().split(SEP.strip())[-1].strip()
                if last.startswith("첨부 '") and last.endswith("'"):
                    last = last[4:-1]
                stem = _gz_stem(os.path.basename(last))
            with gzip.open(path, "rb") as g:
                yield 0, stem, None, g
            return
        with open(path, "rb") as raw:
            try:
                tf = tarfile.open(fileobj=raw, mode="r|*", encoding="utf-8", errors="surrogateescape", tarinfo=_SafeTarInfo)
            except (tarfile.TarError, EOFError, zlib.error) as e:
                raise CannotScan(f"압축 파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
            with tf:
                k = -1
                headers = 0
                for m in tf:
                    headers += 1
                    tf.members = []                 # 스트림 모드에서 쌓이는 목록 비움 (D-167)
                    if headers > _HEADERS_MAX:
                        over.append(("(나머지)", f"압축 안의 항목이 너무 많아({_HEADERS_MAX:,}개 넘음) 나머지는 검사하지 않음"))
                        return
                    if not m.isfile():
                        continue
                    k += 1
                    if k >= MAX_MEMBERS:
                        # 그때까지 검사한 결과는 두고 나머지만 건너뜀 — 끝에서 '검사 못함'으로 결과를 모두 잃던 것 (D-167)
                        over.append(("(나머지)", f"압축 안의 파일이 너무 많아({MAX_MEMBERS:,}개 넘음) 나머지는 검사하지 않음"))
                        return
                    if prog is not None:
                        prog(frac=min(0.99, raw.tell() / packed), text=f"{k + 1}번째", where=_name(m.name))
                    yield k, _name(m.name), m.size, (tf, m)
                end = getattr(tf, "stopped", None)
                if isinstance(end, tarfile.EmptyHeaderError):
                    over.append(("(뒷부분)", "압축 파일에 끝 표시가 없음 — 뒷부분이 잘려 읽지 못했을 수 있음"))
                elif end is not None and not isinstance(end, tarfile.EOFHeaderError):
                    over.append(("(뒷부분)", f"압축 파일 뒷부분이 손상되어 읽지 못함 ({type(end).__name__})"))

    from ..tempfiles import make_dir, wipe_dir
    tmpdir = make_dir()
    out = 0                                              # 이 압축에서 푼 크기 (폭탄 판정)
    walked = 0                                           # 건너뛴 파일까지 지나간 크기 — 스트림은 건너뛰어도 끝까지 풀며 지나감 (D-167)
    over: list = []
    told = set()                                         # 이미 본 '여러 조각으로 나눈 압축' 묶음
    on_path = bool(settings.get("_reveal_loc")) and depth >= 1
    done_path = False
    try:
        try:
            for k, inner, size, src in members():
                inner = inner.replace("\\", "/").lstrip("/")
                if only is not None and k not in only:
                    if k > max(only, default=-1):
                        break                            # [검출 값 보기]: 고른 파일을 지나면 뒤는 풀지 않음
                    continue
                if done_path:
                    break                                # [검출 값 보기]: 안쪽 압축에서 검출 위치로 가는 파일을 이미 읽음
                if zck and k < int(zck["next"]):
                    continue
                if zres and k > 0:
                    yield resume_marker({"kind": "zip", "next": k, "total": state["total"], "scanned": state["scanned"]})
                if root:
                    state["rid"] = 0
                    if stats is not None and report is not None:
                        stats.setdefault("marks", []).append((k, len(report)))
                ext = inner_ext(inner)
                if size:
                    walked += size
                    if walked > bomb_cap:
                        note(inner, "압축률이 비정상적으로 높아 열지 않음 (압축 폭탄 의심)")
                        break
                nested = ext in ARCHIVE_EXT
                pick = reveal_pick(settings, depth, prefix, inner, ext)
                if pick is None:
                    continue
                done_path = on_path
                inner_settings = dict(settings, **pick) if pick else settings
                piece = pieces.key(inner)
                if piece and (piece[1] < 1000 or piece[0] in told):      # 여러 조각으로 나눈 압축: 뒤의 이름을 미리 알 수 없어 처음 나온 조각에서 한 번만 알림 (D-254)
                    again = piece[0] in told
                    told.add(piece[0])
                    if again or piece[1] > 1:
                        if not again:
                            note(inner, pieces.LONE)
                        continue
                probe = False
                if ext not in EXTRACTORS and not nested:
                    if ext in VIDEO_EXT:
                        note(inner, "동영상 — 내용은 검사하지 않음")
                        continue
                    if not can_probe(ext, settings):
                        continue
                    probe = True                         # 모르는 확장자: 꺼내서 내용으로 판별 (D-154)
                if not probe and ext not in allow:
                    note(inner, "설정 › 파일 형식에서 끈 형식")
                    continue
                if size is not None and size > limit:
                    note(inner, f"파일 크기 상한({settings.get('max_file_mb', 500)}MB) 초과")
                    continue
                if size is not None and out + size > bomb_cap:
                    note(inner, "압축률이 비정상적으로 높아 열지 않음 (압축 폭탄 의심)")
                    break
                if nested and depth >= MAX_DEPTH:
                    note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
                    continue
                if count_member(state):
                    note(inner, f"압축 전체에서 꺼낸 파일이 {MAX_ALL_MEMBERS:,}개를 넘어 나머지는 검사하지 않음")
                    break
                if size is not None and state["total"] + size > MAX_TOTAL:
                    note(inner, "압축을 푼 크기 합계 상한(4GB)을 넘어 나머지는 검사하지 않음")
                    break
                tmp = os.path.join(tmpdir, f"m{secrets.token_hex(6)}{ext}")
                un0, done0, read_any = unread_mark(settings), state["scanned"], False
                try:
                    if size is None:                     # 단일 gz: 풀린 크기를 미리 알 수 없어 상한까지만 풂
                        cap = min(limit, bomb_cap, MAX_TOTAL - state["total"])
                        got = _copy_capped(src, tmp, cap)
                        if got < 0:
                            note(inner, "풀린 크기가 상한(파일 크기 상한·압축 폭탄 의심·합계 4GB)을 넘어 검사하지 않음")
                            continue
                        size = got
                    else:
                        tf, m = src
                        fh = tf.extractfile(m)
                        got = _copy_capped(fh, tmp, size) if fh is not None else -1
                        if got != size:
                            note(inner, "꺼내지 못함 (크기 정보와 내용이 다름)")
                            continue
                    out += size
                    state["total"] += size
                    tmp = to_memory(tmp, ext)
                    real = None
                    if size:
                        tmp, real = member_kind(tmp, ext, settings)  # 안의 파일도 내용으로 형식 판별 (D-154)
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
                        continue
                    if nested:
                        for seg in extract_archive(tmp, inner_settings, prefix + inner + SEP, depth + 1, state):
                            if real:
                                seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                            read_any = True
                            yield mark(seg, k)
                        continue
                    if size == 0:
                        continue
                    why = check_protected(tmp, ext)
                    if why:
                        note(inner, why)
                        continue
                    state["scanned"] += 1
                    for seg in EXTRACTORS[ext](tmp, dict(inner_settings, _nest=(depth + 1, state))):
                        seg.loc_prefix = f"{prefix}{inner}{SEP}{seg.loc_prefix}"
                        seg.member = prefix + inner
                        if real:
                            seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                        read_any = True
                        yield relabel(seg, k, root, state, ext)
                except MemoryError:
                    raise
                except Exception as e:               # 깨진 문서는 어떤 오류든 낼 수 있음 — 그 파일만 건너뛰고 나머지는 끝까지 (D-248)
                    if not read_any:
                        state["scanned"] = done0   # 읽지 못한 파일은 세지 않음 — 하나도 읽지 못한 압축이 '이상 없음'이 되지 않게
                    note(inner, fail_text(e, "꺼내지 못함"))
                finally:
                    unread_prefix(settings, un0, inner)
                    if os.path.exists(tmp):
                        _shred(tmp)
            for inner, why in over:
                note(inner, why)
        except (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile) as e:
            if state["scanned"] == 0:
                raise CannotScan(f"압축 파일이 손상되었거나 열 수 없음 ({type(e).__name__})")
            note("(뒷부분)", f"압축 파일 뒷부분이 손상되어 읽지 못함 ({type(e).__name__})")
        if top and state["scanned"] == 0 and only is None:
            skipped = len(report) if report is not None else 0
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {skipped}개)" if skipped else ""))
    finally:
        if stats is not None:
            stats["scanned"] = state["scanned"]          # 읽다가 멈췄어도 거기까지 읽은 수 (D-265)
        wipe_dir(tmpdir)
