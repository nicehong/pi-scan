"""전자우편 저장 파일 (D-65): .eml(표준 MIME) · .msg(Outlook, OLE 복합 문서).

머리글(제목·보낸 사람·받는 사람·참조), 본문(글자·HTML), 첨부 파일을 검사한다.
첨부는 압축 파일 안의 파일처럼(D-50) 임시 폴더에 꺼내 형식별로 읽고 바로 덮어쓴 뒤 지운다.
위치: '제목', '보낸 사람', '본문 3번째 줄', "첨부 '명단.xlsx' › 시트 '자료' 2행 …"
새 구성요소 없음(.eml은 Python email, .msg는 이미 쓰는 olefile).
"""
from __future__ import annotations

import os
import re
import secrets

from .base import CannotScan, MemPath, Segment, fail_text, open_rb, source, unread_mark, unread_prefix

SEP = " › "
MAX_ATTACH = 200
MAIL_EXT = (".eml", ".msg")


def _lines(text: str):
    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if line:
            yield line


def _html_lines(html: str):
    from .htmltext import _Parser
    p = _Parser()
    p.feed(html or "")
    p.close()
    return [line for _, line in p.lines]


def _header_segments(items, rid):
    for name, value in items:
        value = re.sub(r"\s+", " ", value or "").strip()
        if value:
            rid += 1
            yield Segment(name, value, rid, "항목")


def _body_segments(text: str, html: str, rid_start: int):
    rid = rid_start
    lines = list(_lines(text)) if (text or "").strip() else _html_lines(html)
    for i, line in enumerate(lines, 1):
        rid += 1
        yield Segment(f"본문 {i}번째 줄", line, rid, "줄")


def _attachments(items, settings: dict, rid_start: int):
    """items: [(이름, 바이트)] → 안의 문서 레코드. 지원하지 않거나 꺼 둔 형식은 건너뛰고 사유를 남긴다."""
    settings = dict(settings, _resumable=False, _resume_ck=None)   # 첨부 안의 PDF·동영상은 '여기까지 끝남'을 남기지 않음 (D-109)
    from . import ARCHIVE_EXT, EXTRACTORS, allowed_ext, pieces
    from .archive import MAX_DEPTH, _shred, extract_archive, hinted_ext, inner_ext, on_disk
    from .protect import check_protected
    from .sniff import can_probe, member_kind, member_note
    report = settings.get("_zip_report")
    allow = allowed_ext(settings.get("file_groups"))
    limit = int(settings.get("max_file_mb", 500)) * 1024 * 1024
    rid = rid_start

    def note(name, why):
        if report is not None:
            report.append((f"첨부 '{name}'", why))

    def base_name(n, name):
        return os.path.basename((name or "").replace("\\", "/")) or f"첨부{n + 1}"

    parts = pieces.find(base_name(n, name) for n, (name, _) in enumerate(items)) if ".zip" in allow else {}
    from ..tempfiles import make_dir, wipe_dir
    tmpdir = make_dir()                          # 주인 프로세스 번호를 적어 둠 — 강제 종료로 남으면 다음 실행 때 지움 (D-103)
    try:
        only = settings.get("_mail_attach")          # [검출 값 보기]: 그 첨부만 다시 읽음 (D-95)
        for n, (name, data) in enumerate(items):
            if only is not None and n not in only:
                continue
            if n >= MAX_ATTACH:
                note(name, f"첨부가 {MAX_ATTACH}개를 넘어 나머지는 검사하지 않음")
                break
            name = base_name(n, name)
            ext = inner_ext(name)
            if name in parts:                        # 여러 조각으로 나눈 압축: 묶음마다 한 번만 알림 (D-254)
                if parts[name][0] == name:
                    note(name, pieces.why(name, parts[name][1]))
                continue
            probe = ext not in EXTRACTORS and ext not in ARCHIVE_EXT
            if probe and not can_probe(ext, settings):
                continue
            if not probe and ext not in allow:
                note(name, "설정 › 파일 형식에서 끈 형식")
                continue
            if data is None:
                note(name, "첨부 내용을 읽지 못함")
                continue
            if len(data) > limit:
                note(name, f"파일 크기 상한({settings.get('max_file_mb', 500)}MB) 초과")
                continue
            tmp = os.path.join(tmpdir, f"a{secrets.token_hex(6)}{ext}")
            un0 = unread_mark(settings)
            try:
                tmp = on_disk(MemPath(tmp, data))
                real = None
                if data:
                    tmp, real = member_kind(tmp, ext, settings)      # 첨부도 내용으로 형식 판별 (D-154)
                if pieces.is_piece(name) and ".zip" in allow and not pieces.is_whole(tmp, real):
                    note(name, pieces.LONE)
                    continue
                if real:
                    if real not in allow:
                        note(name, f"{member_note(real)} — 설정 › 파일 형식에서 끈 형식")
                        continue
                    ext = real
                elif probe:
                    continue
                why = check_protected(tmp, ext) if ext not in ARCHIVE_EXT else None
                if why:
                    note(name, why)
                    continue
                pref = f"첨부 '{name}'{SEP}"
                sub = settings
                if settings.get("_progress") is not None:     # 첨부 진행을 메일 전체 진행으로 (D-97)
                    from ..scanner import scaled_progress
                    m = min(len(items), MAX_ATTACH)
                    sub = dict(settings, _progress=scaled_progress(settings["_progress"], n, m, f"첨부 {n + 1}/{m}", name))
                # 압축 안의 메일이면 깊이·상한(state)을 이어 셈 — 메일↔압축을 번갈아 넣어 깊이 상한을 피하던 것 (D-167)
                nd, nst = settings.get("_nest") or (0, None)
                if nd >= MAX_DEPTH and (ext in ARCHIVE_EXT or ext in MAIL_EXT):
                    note(name, f"압축·메일 안의 압축·메일은 {MAX_DEPTH}단계까지만 검사")
                    continue
                if ext in ARCHIVE_EXT:
                    inner = extract_archive(tmp, sub, prefix=pref, depth=nd, state=nst)
                else:
                    inner = EXTRACTORS[ext](tmp, dict(sub, _nest=(nd + 1, nst)) if ext in MAIL_EXT else sub)
                c = 0
                for seg in inner:
                    if ext not in ARCHIVE_EXT:
                        seg.loc_prefix = pref + seg.loc_prefix
                    # 첨부마다 번호를 새로 세고 zidx = 첨부 번호, PDF·동영상 첨부는 쪽·화면 안 번호와 위치 표시(zj) 유지 (D-95)
                    if hinted_ext(ext) and seg.zidx >= 0:
                        seg.zj = seg.zidx
                    else:
                        c += 1
                        seg.record_id = c
                        seg.zj = -1
                    seg.box = (n,) + seg.box              # 첨부 안의 파일마다 앞 줄 문맥을 비우게 (D-182 M-06, D-215)
                    seg.member = f"첨부 '{name}'"
                    seg.zidx = n
                    if real:
                        seg.notes.append((0, max(1, len(seg.text)), member_note(real)))
                    yield seg
            except MemoryError:
                raise
            except Exception as e:                   # 깨진 첨부는 어떤 오류든 낼 수 있음 — 그 첨부만 건너뜀 (D-248)
                note(name, fail_text(e))
            finally:
                unread_prefix(settings, un0, f"첨부 '{name}'")
                if os.path.exists(tmp):
                    _shred(tmp)
    finally:
        wipe_dir(tmpdir)


# ------------------------------------------------------------------ .eml
def extract_eml(path: str, settings: dict):
    import email
    from email import policy
    try:
        with open_rb(path) as fh:
            msg = email.message_from_binary_file(fh, policy=policy.default)
    except Exception as e:
        raise CannotScan(f"전자우편을 읽지 못함 ({type(e).__name__})")
    heads = []
    for key, name in (("Subject", "제목"), ("From", "보낸 사람"), ("To", "받는 사람"), ("Cc", "참조"), ("Bcc", "숨은 참조"),
                      ("Reply-To", "회신 주소")):
        try:
            v = msg.get(key)
        except Exception:
            v = None
        if v:
            heads.append((name, str(v)))
    rid = 0
    skip = settings.get("_mail_attach") is not None     # 첨부만 다시 읽을 때는 머리글·본문을 내보내지 않음 (D-95)
    for seg in _header_segments(heads, rid):
        rid = seg.record_id
        if not skip:
            yield seg
    plain, html, atts = [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        try:
            disp = part.get_content_disposition()
            fname = part.get_filename()
        except Exception:
            disp, fname = None, None
        ctype = part.get_content_type()
        if disp == "attachment" or (fname and disp != "inline") or (fname and not ctype.startswith("text/")):
            try:
                atts.append((fname or "", part.get_payload(decode=True)))
            except Exception:
                atts.append((fname or "", None))
            continue
        if ctype in ("text/plain", "text/html"):
            try:
                content = part.get_content()
            except Exception:
                raw = part.get_payload(decode=True) or b""
                content = raw.decode(part.get_content_charset() or "cp949", errors="replace")
            (plain if ctype == "text/plain" else html).append(content)
    for seg in _body_segments("\n".join(plain), "\n".join(html), rid):
        rid = seg.record_id
        if not skip:
            yield seg
    yield from _attachments(atts, settings, rid)


# ------------------------------------------------------------------ .msg (Outlook)
_PT_UNICODE, _PT_STRING8, _PT_BINARY = "001F", "001E", "0102"


def _msg_prop(ole, base: str, tag: str, codepage: str):
    """속성 스트림 읽기: 글자(유니코드·8비트) 또는 바이트."""
    for typ in (_PT_UNICODE, _PT_STRING8, _PT_BINARY):
        name = f"{base}__substg1.0_{tag}{typ}"
        if ole.exists(name):
            data = ole.openstream(name).read()
            if typ == _PT_UNICODE:
                return data.decode("utf-16-le", errors="replace").rstrip("\x00")
            if typ == _PT_STRING8:
                return data.decode(codepage, errors="replace").rstrip("\x00")
            return data
    return None


def extract_msg(path: str, settings: dict):
    import olefile
    try:
        ole = olefile.OleFileIO(source(path))
    except Exception as e:
        raise CannotScan(f"Outlook 메일 파일을 열 수 없음 ({type(e).__name__})")
    try:
        if not ole.exists("__properties_version1.0"):
            raise CannotScan("Outlook 메일(.msg) 형식이 아님")
        cp = "cp949"
        heads = []
        for tag, name in (("0037", "제목"), ("0C1A", "보낸 사람"), ("0C1F", "보낸 사람 주소"), ("0E04", "받는 사람"),
                          ("0E03", "참조"), ("0E02", "숨은 참조")):
            v = _msg_prop(ole, "", tag, cp)
            if isinstance(v, str) and v.strip():
                heads.append((name, v))
        # 받는 사람 목록(이름·주소)
        recips = sorted({e[0] for e in ole.listdir(streams=False, storages=True) if e and e[0].startswith("__recip_version1.0_")})
        for r in recips:
            nm = _msg_prop(ole, r + "/", "3001", cp)
            addr = _msg_prop(ole, r + "/", "39FE", cp) or _msg_prop(ole, r + "/", "3003", cp)
            v = " ".join(x for x in (nm if isinstance(nm, str) else "", f"<{addr}>" if isinstance(addr, str) and addr else "") if x)
            if v.strip():
                heads.append(("받는 사람(목록)", v))
        rid = 0
        skip = settings.get("_mail_attach") is not None
        for seg in _header_segments(heads, rid):
            rid = seg.record_id
            if not skip:
                yield seg
        body = _msg_prop(ole, "", "1000", cp)
        html = _msg_prop(ole, "", "1013", cp)
        if isinstance(html, bytes):
            html = html.decode("utf-8", errors="replace") if b"charset=utf-8" in html[:2000].lower() else html.decode(cp, errors="replace")
        for seg in _body_segments(body if isinstance(body, str) else "", html if isinstance(html, str) else "", rid):
            rid = seg.record_id
            if not skip:
                yield seg
        atts = []
        for a in sorted({e[0] for e in ole.listdir(streams=False, storages=True) if e and e[0].startswith("__attach_version1.0_")}):
            fname = _msg_prop(ole, a + "/", "3707", cp) or _msg_prop(ole, a + "/", "3704", cp) or ""
            data = _msg_prop(ole, a + "/", "3701", cp)
            if isinstance(data, str):
                data = data.encode("utf-8")
            if data is None and ole.exists(a + "/__substg1.0_3701000D"):
                rep = settings.get("_zip_report")
                if rep is not None:
                    rep.append((f"첨부 '{fname or '메일'}'", "메일 안에 넣은 메일(.msg)은 검사하지 않음"))
                continue
            atts.append((fname.strip() if isinstance(fname, str) else "", data))
        yield from _attachments(atts, settings, rid)
    finally:
        ole.close()
