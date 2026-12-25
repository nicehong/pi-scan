"""7z·rar 압축 안의 파일 검사 (D-68) — 함께 넣은 7-Zip(7z.exe·7z.dll, LGPL + RAR 해제 코드의 unRAR 제한)을 부른다.

zip(D-50)과 같은 규칙: 안의 파일 형식은 설정 › 파일 형식을 따르고, 크기 상한·압축 폭탄·파일 수·풀린 크기 합계를
목록에서 먼저 검사한 뒤 고른 파일만 임시 폴더(권한 700)에 한 번에 풀고, 하나씩 읽은 직후 덮어써 지운다.
암호가 걸린 압축은 암호를 묻지 않고(-p-) '암호가 걸린 압축 파일'로 남긴다. 위치는 '안의 경로 › 위치'.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time

from .base import CannotScan, EncryptedArchive, resume_marker, unread_mark, unread_prefix

TIMEOUT_LIST, TIMEOUT_EXTRACT = 300, 3600


def find_7z() -> str:
    """함께 넣은 7-Zip → 시스템의 7z(리눅스 7zip·p7zip). 7za는 rar를 못 열어 쓰지 않는다."""
    from ..settings import app_dir
    exe = "7z.exe" if os.name == "nt" else "7z"
    p = os.path.join(app_dir(), "third_party", "7zip", exe)
    if os.path.isfile(p):
        return p
    found = shutil.which("7z") or shutil.which("7zz")
    if found:
        return found
    raise CannotScan("7-Zip 구성요소가 없어 7z·rar 압축을 열 수 없음")


DISK_CAP = 2 * 1024 ** 3        # 추출 중 임시 폴더 사용 상한 (고정 2GB — 남은 공간의 절반보다 크면 남은 공간 기준, D-139)
WATCH_SEC = 0.5                 # 추출 중 임시 폴더 크기를 재는 간격 (시험에서만 줄임)
TORN = "파일이 손상되어 읽을 수 있는 부분만 검사함"


def disk_cap(folder: str, settings: dict) -> int:
    """추출 사용 상한: 고정 2GB와 남은 공간의 절반 중 작은 값 (D-139). 시험은 _test_disk_cap으로 정함."""
    if settings.get("_test_disk_cap") is not None:
        return int(settings["_test_disk_cap"])
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return DISK_CAP
    return min(DISK_CAP, free // 2)


def _tree_size(folder: str) -> int:
    from ..links import walk_inside
    total = 0
    for dirpath, _, names in walk_inside(folder):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
            except OSError:
                pass
    return total


def _free(folder: str):
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def _kill_tree(proc):
    """7-Zip 프로세스와 그 자식을 함께 끊는다 (리눅스는 별도 프로세스 묶음, Windows는 taskkill /T)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           capture_output=True, creationflags=0x08000000)
        else:
            os.killpg(proc.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except OSError:
        pass
    try:
        proc.communicate(timeout=30)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


def _run_watched(args, timeout, watch_dir, cap, watch_sec=None):
    """7-Zip을 돌리며 watch_dir 크기를 잰다. 상한을 넘으면 프로세스를 끊는다.
    돌려주는 값: (종료 코드, 상한 때문에 끊었는지, 7-Zip 이 적은 오류 글). 제한 시간은 기존 _run과 같게 중단."""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW: 검은 창이 뜨지 않게
    else:
        kw["start_new_session"] = True            # 끊을 때 자식 프로세스까지 한 묶음으로
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except OSError as e:
        raise CannotScan(f"7-Zip을 실행하지 못함 ({type(e).__name__})")
    step = watch_sec or WATCH_SEC
    start = time.time()
    # 남은 공간 감소량은 Windows 에서만 본다 — 리눅스는 폴더 크기가 바로 보이고, 다른 작업자·프로그램의 쓰기까지 7-Zip 몫으로 세어
    # 정상 7z 를 중간에 끊던 일이 있었음 (D-167, 릴리스 전 검토). Windows 에서도 같은 위험이 있어 상한의 1.5배를 넘을 때만
    free0 = _free(watch_dir) if os.name == "nt" else None
    while True:
        try:
            err = proc.communicate(timeout=step)[1]
            return proc.returncode, False, err
        except subprocess.TimeoutExpired:
            # Windows 에서는 7-Zip 이 쓰는 중인 파일의 크기가 닫히기 전까지 0 으로 보일 수 있어(공유 없이 연 파일 —
            # 0.5.32 빌드 시험에서 발견) 남은 공간이 줄어든 만큼도 함께 본다. 다른 프로그램이 쓴 몫이 섞일 수 있으나
            # 그때는 일찍 멈출 뿐이고, 다 풀린 파일은 아래(extract_7z)에서 그대로 검사한다
            used = _tree_size(watch_dir)
            if free0 is not None:
                now = _free(watch_dir)
                if now is not None and free0 - now > cap * 1.5:
                    used = max(used, free0 - now)
            if used > cap:
                _kill_tree(proc)
                return proc.returncode, True, b""
            if time.time() - start > timeout:
                _kill_tree(proc)
                raise CannotScan("압축을 여는 데 너무 오래 걸려 중단함")


def _torn(err: bytes) -> set:
    """7-Zip 이 끝까지 풀지 못했다고 알린 안의 파일들 — 'ERROR: CRC Failed : 폴더\\명단.csv' 꼴 (D-248)"""
    return {m.group(1).strip() for m in re.finditer(r"^ERROR: .*? : (.+)$", err.decode("utf-8", errors="replace").replace("\r", ""), re.M)}


def _run(args, timeout):
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW: 검은 창이 뜨지 않게
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        raise CannotScan("압축을 여는 데 너무 오래 걸려 중단함")
    except OSError as e:
        raise CannotScan(f"7-Zip을 실행하지 못함 ({type(e).__name__})")


_MAGIC = ((b"7z\xbc\xaf\x27\x1c", "7z"), (b"Rar!\x1a\x07\x01\x00", "rar5"), (b"Rar!\x1a\x07\x00", "rar"))


def archive_type(path: str) -> str:
    """파일 앞머리로 7z·rar 를 가려 7-Zip 의 형식 지정 값(-t7z·-trar·-trar5)을 돌려준다 (D-174, 보안성 검토 2026-12-10).
    7-Zip 에서 rar(4 이하)와 rar5 는 다른 형식이다 — 둘 다 rar 로 지정해 rar5 를 하나도 열지 못했다 (0.5.40~0.5.49, D-248).
    7-Zip 은 형식을 지정하지 않으면 내용을 보고 수십 가지 형식 처리기 중 하나를 고르는데, 그 처리기들(NTFS·XZ 등)에서
    원격 코드 실행 취약점이 거듭 나왔다(CVE-2026-48095·CVE-2026-14266). 확장자만 .7z·.rar 인 다른 형식 파일이
    그 처리기까지 들어가지 않게, 앞머리가 진짜 7z·rar 일 때만 그 형식 하나로 연다."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError as e:
        raise CannotScan(f"압축 파일을 열지 못함 ({type(e).__name__})")
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return kind
    raise CannotScan("7z·rar 형식이 아님 (확장자와 내용이 다른 파일은 열지 않음)")


def list_members(path: str) -> list:
    """[{path, size, packed, dir, encrypted}]"""
    r = _run([find_7z(), "l", f"-t{archive_type(path)}", "-slt", "-ba", "-sccUTF-8", "-p-", "--", path], TIMEOUT_LIST)
    out = r.stdout.decode("utf-8", errors="replace")
    err = (r.stderr.decode("utf-8", errors="replace") + out).lower()
    if "encrypted" in err and ("wrong password" in err or "cannot open encrypted" in err):
        raise EncryptedArchive("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
    if r.returncode >= 2 or "can not open the file as archive" in err or "cannot open the file as archive" in err:
        raise CannotScan("압축 파일이 손상되었거나 열 수 없음")
    items, cur = [], {}
    for line in out.splitlines() + [""]:
        if not line.strip():
            if "Path" in cur:
                items.append({"path": cur["Path"], "size": int(cur.get("Size") or 0),
                              "packed": int(cur["Packed Size"]) if (cur.get("Packed Size") or "").isdigit() else None,
                              "dir": cur.get("Attributes", "").startswith("D") or cur.get("Folder") == "+",
                              "encrypted": cur.get("Encrypted") == "+",
                              # 심볼릭 링크 (D-167). rar5 에 든 Windows 링크는 속성이 아니라 이 칸으로만 알 수 있음 (D-248)
                              "link": bool(cur.get("Symbolic Link")) or re.search(r"(?:^|\s)l[rwx-]{9}", cur.get("Attributes", "")) is not None})
            cur = {}
            continue
        k, sep, v = line.partition(" = ")
        if sep:
            cur[k.strip()] = v.strip()
    return items


def extract_7z(path: str, settings: dict, prefix: str = "", depth: int = 0, state: dict = None):
    from . import ARCHIVE_EXT, EXTRACTORS, VIDEO_EXT, allowed_ext
    from .archive import (BOMB_MIN, BOMB_RATIO, MAX_ALL_MEMBERS, MAX_DEPTH, MAX_MEMBERS, MAX_TOTAL, SEP, _shred, count_member,
                          extract_archive, relabel, reveal_pick, to_memory)
    from .protect import check_protected
    from .sniff import can_probe, member_kind, member_note
    report = settings.get("_zip_report")
    top = state is None
    root = top and not prefix and depth == 0          # 검사하는 압축 자체: 안의 파일 번호(zidx)·그 파일만 다시 읽기 (D-95)
    only = settings.get("_zip_members") if root else None
    state = state if state is not None else {"rid": 0, "total": 0, "scanned": 0}
    # 큰 파일 안에서 이어서 검사 (D-109): 맨 바깥 압축만 '안의 몇 번째 파일까지 끝남'. 안의 파일은 표시를 남기지 않음
    zres = bool(settings.get("_resumable")) and root and only is None
    zck = settings.get("_resume_ck") if root else None
    zck = zck if (zck and zck.get("kind") == "zip") else None
    settings = dict(settings, _resumable=False, _resume_ck=None)
    if zck:
        # 고를 때 미리 적은 건너뜀 기록 중 다시 시작할 파일부터의 것은 지우고(다시 고르며 적음), 그 앞까지의 크기 합계로
        if report is not None:
            del report[int(zck.get("rep", len(report))):int(zck.get("rep_to", len(report)))]     # 그 뒤는 풀면서 적은 것 — 이미 지나간 파일의 기록 (D-248)
        state.update(total=int(zck["total"]), scanned=int(zck["scanned"]))
    tot_at, rep_at = {}, {}
    allow = allowed_ext(settings.get("file_groups"))
    limit = int(settings.get("max_file_mb", 500)) * 1024 * 1024

    def note(inner, why):
        if report is not None:
            report.append((prefix + inner, why))

    items = [i for i in list_members(path) if not i["dir"] and not i.get("link")]   # 링크는 내용이 아니라 꺼내지 않음 (D-167)
    if len(items) > MAX_MEMBERS:
        raise CannotScan(f"압축 안의 파일이 너무 많음 ({len(items):,}개, 상한 {MAX_MEMBERS:,}개)")
    if items and all(i["encrypted"] for i in items):
        raise EncryptedArchive("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)")
    chosen = []
    for k, it in enumerate(items):
        if only is not None and k not in only:
            continue
        if zck and k < int(zck["next"]):
            continue                                     # 지난번에 끝난 안의 파일
        tot_at[k], rep_at[k] = state["total"], (len(report) if report is not None else 0)
        inner = it["path"].replace("\\", "/")
        ext = os.path.splitext(inner)[1].lower()
        nested = ext in ARCHIVE_EXT
        if reveal_pick(settings, depth, prefix, inner, ext) is None:
            continue                                     # [검출 값 보기]: 검출 위치로 가는 길이 아닌 파일 (D-130)
        probe = False
        if ext not in EXTRACTORS and not nested:
            if ext in VIDEO_EXT:
                note(inner, "동영상 — 내용은 검사하지 않음")
                continue
            if not can_probe(ext, settings):
                continue
            probe = True                                 # 모르는 확장자: 꺼내서 내용으로 판별 (D-154)
        if not probe and ext not in allow:
            note(inner, "설정 › 파일 형식에서 끈 형식")
            continue
        if it["encrypted"]:
            note(inner, "암호가 걸린 파일")
            continue
        if it["size"] > limit:
            note(inner, f"파일 크기 상한({settings.get('max_file_mb', 500)}MB) 초과")
            continue
        if it["packed"] and it["size"] > BOMB_MIN and it["size"] > BOMB_RATIO * max(1, it["packed"]):
            note(inner, "압축률이 비정상적으로 높아 열지 않음 (압축 폭탄 의심)")
            continue
        if nested and depth >= MAX_DEPTH:
            note(inner, f"압축 안의 압축은 {MAX_DEPTH}단계까지만 검사")
            continue
        if count_member(state):
            note(inner, f"압축 전체에서 꺼낸 파일이 {MAX_ALL_MEMBERS:,}개를 넘어 나머지는 검사하지 않음")
            break
        if state["total"] + it["size"] > MAX_TOTAL:
            note(inner, "압축을 푼 크기 합계 상한(4GB)을 넘어 나머지는 검사하지 않음")
            break
        state["total"] += it["size"]
        chosen.append((it["path"], inner, ext, nested, it["size"], k, probe))
    rep_to = len(report) if report is not None else 0
    if not chosen:
        if top and only is None:
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {len(report)}개)" if report else ""))
        return
    from ..tempfiles import make_dir
    tmpdir = make_dir()                          # 주인 프로세스 번호를 적어 둠 — 강제 종료로 남으면 다음 실행 때 지움 (D-103)
    listfile = os.path.join(tmpdir, "_list.txt")
    out = os.path.join(tmpdir, "x")
    try:
        with open(listfile, "w", encoding="utf-8") as fh:
            fh.write("\n".join(p for p, *_ in chosen) + "\n")
        # 고른 파일만: -i@목록 (-- 뒤의 @목록은 파일 이름으로 읽혀 안 됨), -spd로 이름의 * ? 를 글자 그대로
        cap = disk_cap(tmpdir, settings)
        rc, aborted, err = _run_watched([find_7z(), "x", f"-t{archive_type(path)}", "-y", "-bd", "-p-", "-spd", "-scsUTF-8", "-sccUTF-8", f"-o{out}",
                                    f"-i@{listfile}", "--", path], TIMEOUT_EXTRACT, tmpdir, cap,
                                   settings.get("_test_watch_sec"))
        if not aborted and rc >= 2 and not os.path.isdir(out):
            raise CannotScan("압축을 풀지 못함 (손상되었거나 지원하지 않는 방식)")
        failed = rc >= 2 and not aborted             # 안의 파일 일부를 끝까지 풀지 못함 — 알리지 않으면 다 읽은 것처럼 보임 (D-248)
        torn = _torn(err) if failed else set()
        known = not failed                           # 실패한 파일이 어느 것인지 알아냈는가
        cap_txt = f"{cap / 1024 ** 3:.1f}GB" if cap >= 1024 ** 3 else f"{cap / 1024 ** 2:.0f}MB"
        out_real = os.path.realpath(out)
        used_sum = 0                                 # 지금까지 검사하려고 남긴 파일 크기 합 (상한과 비교, D-139 보완)            # 이름을 따로 — 전에는 위의 root(맨 바깥 압축인지)를 덮어써 압축 안의 7z·메일 첨부 7z의 번호가 깨졌음 (3차 검토 B-4)
        prog = settings.get("_progress")               # 파일 안 진행 정도 (D-97)
        for pos, (raw, inner, ext, nested, size, k, probe) in enumerate(chosen):
            if zres and pos > 0:
                yield resume_marker({"kind": "zip", "next": k, "total": tot_at[k], "rep": rep_at[k], "rep_to": rep_to,
                                     "scanned": state["scanned"]})
            inner_settings = dict(settings, **(reveal_pick(settings, depth, prefix, inner, ext) or {}))
            if prog is not None:
                from ..scanner import scaled_progress
                prog(frac=pos / len(chosen), text=f"{pos + 1}/{len(chosen)}", where=inner)
                inner_settings = dict(settings, _progress=scaled_progress(prog, pos, len(chosen), f"{pos + 1}/{len(chosen)}", inner))
            tmp = os.path.realpath(os.path.join(out, raw))
            if not tmp.startswith(out_real + os.sep) or not os.path.isfile(tmp):   # 밖을 가리키는 경로·풀지 못한 파일
                note(inner, f"디스크 사용 상한({cap_txt}) 초과로 푸는 중 중단 — 꺼내지 못함" if aborted else "꺼내지 못함")
                known = True
                continue
            try:
                real_size = os.path.getsize(tmp)
            except OSError:
                real_size = 0
            if aborted and real_size < size:
                # 상한을 넘어 끊을 때 쓰던 파일: 덜 풀린 것이라 검사하지 않고 지움 (D-139)
                _shred(tmp)
                note(inner, f"디스크 사용 상한({cap_txt}) 초과로 푸는 중 중단 — 덜 풀린 파일은 검사하지 않음")
                continue
            if used_sum + real_size > cap:
                # 다 풀렸더라도 상한을 넘는 몫은 검사하지 않고 지움 — 감시가 늦게 알아챈 경우(Windows)에도 결과를 같게 (D-139 보완)
                _shred(tmp)
                note(inner, f"디스크 사용 상한({cap_txt}) 초과 — 상한을 넘는 몫의 파일은 검사하지 않음")
                continue
            used_sum += real_size
            if real_size > size:
                # 목록의 크기를 속인 압축(폭탄 등): 실제로 풀린 크기가 더 크면 검사하지 않고 바로 덮어써 지움 (3차 검토 S-1)
                _shred(tmp)
                note(inner, f"압축 안 크기 정보({size:,}바이트)보다 실제로 풀린 크기({real_size:,}바이트)가 커서 건너뜀")
                continue
            cut = failed and (raw in torn or real_size < size)
            known = known or cut
            if cut and not real_size:
                _shred(tmp)
                note(inner, "꺼내지 못함 (손상되었거나 지원하지 않는 압축 방식)")
                continue
            un0, done0, read_any = unread_mark(settings), state["scanned"], False
            try:
                if root:
                    state["rid"] = 0                 # 안의 파일마다 번호를 새로 (zip과 같게, D-95)
                tmp = to_memory(tmp, ext)
                real = None
                if real_size:
                    tmp, real = member_kind(tmp, ext, settings)      # 안의 파일도 내용으로 형식 판별 (D-154)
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
                        seg.zidx, seg.zj, seg.box = (k if root else -1), -1, (k,) + seg.box
                        if real:
                            seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                        read_any = True
                        yield seg
                    if cut:
                        note(inner, TORN)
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
                if cut:
                    note(inner, TORN)
            except MemoryError:
                raise
            except Exception as e:                   # 깨진 문서는 어떤 오류든 낼 수 있음 — 그 파일만 건너뛰고 나머지는 끝까지 (D-248)
                if not read_any:
                    state["scanned"] = done0            # 읽지 못한 파일은 세지 않음 — 하나도 읽지 못한 압축이 '이상 없음'이 되지 않게
                note(inner, str(e) if isinstance(e, CannotScan) else f"읽지 못함 ({type(e).__name__})")
            finally:
                unread_prefix(settings, un0, inner)
                if os.path.exists(tmp):
                    _shred(tmp)
        if not known:
            note("(이름을 알 수 없는 파일)", "압축을 푸는 프로그램이 오류를 알림 — 다 검사하지 못했을 수 있음")
        if top and state["scanned"] == 0 and only is None:
            raise CannotScan("압축 안에 검사할 수 있는 파일이 없음" + (f" (건너뛴 파일 {len(report)}개)" if report else ""))
    finally:
        from ..links import walk_inside
        from ..tempfiles import OWNER
        for dirpath, _, names in walk_inside(tmpdir):      # 남은 파일도 덮어써 지움 (풀린 연결 폴더로는 들어가지 않음, D-247)
            for n in names:
                if dirpath == tmpdir and n == OWNER:
                    continue                            # 주인 표시는 폴더와 함께 마지막에 — 덜 지워지면 다음 실행이 주인을 알아야 함 (B-4)
                _shred(os.path.join(dirpath, n))
        shutil.rmtree(tmpdir, ignore_errors=True)
