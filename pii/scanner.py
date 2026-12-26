"""파일 목록 작성, 병렬 검사, 진행률, 취소 (설계서 5.3)."""
from __future__ import annotations

import itertools
import logging
import multiprocessing
from multiprocessing.reduction import ForkingPickler
import os
import re
import stat
import threading
import time
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from typing import Callable, Optional

from .context import apply_record_rules, load_sensitive
from .detectors import CASE_ADMIN, Detector, TALK_NAME, TYPE_MAP, TYPE_NAMES, lot_header_line, id_talk, example_heading, example_title
from .extractors import (ARCHIVE_EXT, FORMAT_NAME, IMAGE_EXT, MAIL_EXT, GROUP_NAME, GROUP_OF_EXT, SUB_EXT, SUPPORTED_EXT, TABLE_EXT, VIDEO_EXT, CannotScan,
                         allowed_ext, iter_segments)
from .extractors import pieces
from .extractors.base import NO_SPACE, from_extended, long_path, no_space, to_extended
from .extractors.protect import GENERIC_PROTECT, check_protected
from .extractors.sniff import SPOOF_NOTE, drop_copy, real_copy, real_kind
from .labels import join_labels
from .legal_basis import CATEGORIES, RISK_ORDER
from .locs import col_key
from .loose13 import BARE13, BARE_DROP, Loose13
from . import links, session_store, tempfiles
from .session_store import answers_for, exc_sig, fingerprint, of_size
from .answers import Answers, all_listed, pii_file, reapply, unchanged
from .compact import CFinding, compact_file, gkey, is_fp
from .settings import GRADE_ORDER, normalize, resolve_workers

log = logging.getLogger("pi-scan")

# 화면의 위험도 거름 (매우 높음=A, 높음 이상=A·B, 보통 이상=A·B·C)
RISK_LEVELS = {"A": "A", "AB": "AB", "ABC": "ABC"}

STATUS_LABEL = {"detected": "검출", "need_check": "확인 필요", "clean": "미검출", "cannot": "검사 못함",
                "excepted": "예외", "removed": "조치 완료"}

# ------------------------------------------------------------------ 작업자(프로세스)에서 실행
_cache: dict = {}



EXAMPLE_SPAN = 3      # 예시 제목 줄 뒤로 예시로 보는 줄 수 (빈 줄은 세지 않음) — D-179
EXAMPLE_ROWS = 30     # 예시 표에서 예시로 보는 행 수 — 더 길면 실제 자료일 수 있어 다시 검사 (D-207)
EXAMPLE_CELLS = 150   # 칸마다 한 줄로 나오는 문서(HWPX)·줄로 풀린 PDF 표의 한도
_HANGUL = re.compile(r"[가-힣]")
_HANGUL_RUN = re.compile(r"[가-힣]+")


def _ctx_line(text: str) -> str:
    """근처 줄로 기억할 글: 짧으면 그대로, 길면 앞 30자 + 끝 60자 — 줄 앞의 '성명: 홍길동' 이 잘리지 않게 (D-182, H-07)"""
    if len(text) <= 90:
        return text
    tail = 60
    u = max(text.rfind("://"), text.rfind("www."))
    if u >= 0 and not any(c.isspace() for c in text[u:]):          # 줄 끝에서 끊긴 긴 웹 주소는 머리까지 남김 (D-192)
        tail = min(300, max(60, len(text) - u + 5))
    return text[:30] + " … " + text[-tail:]


_INNER_FAIL = re.compile(r"못[함했]|열 수 없음|손상|해석할 수 없음")   # 안의 파일을 열거나 읽다가 실패한 사유 ('다 검사하지 못했을 수 있음'도)


def _page_key(seg) -> tuple:
    """앞 줄 문맥·예시 상태가 이어지는 단위 — 쪽·화면·슬라이드. 압축·메일 안에서도 구분되게 ctx_page 를 함께 (D-192)"""
    return getattr(seg, "zidx", -1), getattr(seg, "zj", -1), getattr(seg, "ctx_page", -1)


def _example_reset() -> list:
    """예시 상태: [남은 줄 수, 표 제목인가, 지금 예시로 보는 표, 그 표에서 지난 단위 수, 제목이 든 한 칸짜리 표, 제목이 있던 쪽(워드·한글),
    제목과 표 사이에 다른 글이 있었는가, 줄로 풀린 표에서 지난 행 수(-1 = 제목 뒤에 표가 아닌 글이 나와 행을 잇지 않음), 행 사이에 낀 토막글 수(D-223), 지난 행의 모양들]"""
    return [0, False, None, 0, None, None, False, 0, 0, ()]


# PDF 는 표가 줄로 풀려 나옴: '신사임당 010-1234-5678 여 1974.10.1. 3' — 값이 있고 한글은 짧은 낱말뿐인 줄을 표의 행으로 봄 (D-220)
_ROW_VALUE = re.compile(r"\d{2,4}[-.]\d{3,4}[-.]\d{4}|\d{6}-[\d*]|(?:19|20)\d\d[-./]\s?\d{1,2}[-./]\s?\d{1,2}|\S@\S")
_HANGUL_LONG = re.compile(r"[가-힣]{6,}")
_SEX_CELL = re.compile(r"\s*[남여](?:성|자)?\s*")
_HDR_WORD = re.compile(r"성\s?명|이름|전화|연락처|휴대|핸드폰|생년월일|주민|성별|주소|이메일|메일|나이|연령|번호|아이디")


# 표 옆 설명('동질집합'·'(k=3)')이 PDF 에서는 행 사이에 끼거나 행 앞뒤에 붙어 나옴 — '권율 02-2345-6789 D 20대 2 }' → '동질집합' →
# '(k=3) 이순신 010-4567-9876 D 20대 2' (D-223, 공개 안내서 원문으로 확인).
# 새 목록의 제목일 수 있는 말('신청 현황'·'참석자')이나 글머리표·번호가 있으면 토막글로 보지 않음
_FRAG_MAX = 12
_NOT_FRAG = re.compile(r"현황|명단|목록|명부|내역|대상|결과|정보|자료|신청|접수|안내|양식|서식|실제|연락|직원|회원|교육생|지역|[가-힣]자(?![가-힣])|"
                       r"(?:과|팀|반|조|부|국|실|처|청|원|단|소|센터|지사|학년|년|월|일|차)\s*$|"
                       r"^\s*(?:[□■○●◦ㅇ▪▶◆*※·\-–—❶-❿①-⑳]|\d+\s*[.)]|[가-하]\s*[.)])|[.:：]\s*$")


def _fragment(text: str) -> bool:
    return len(text.strip()) <= _FRAG_MAX and _NOT_FRAG.search(text) is None


_SIDE_NOTE = re.compile(r"^\s*\([^()]{1,10}\)\s*|\s*[{}⎧⎨⎩⎫⎬⎭]\s*$")


def _row_shape(text: str) -> str:
    """행의 모양: '(k=3) 이황 010-8901-2345 D 30대 5 }' → '가 9-9-9 a 9가 9' (앞뒤에 붙은 표 옆 설명은 빼고 봄)"""
    text = _SIDE_NOTE.sub("", text)
    return re.sub(r"[A-Za-z]+", "a", re.sub(r"[가-힣]+", "가", re.sub(r"\d+", "9", " ".join(text.split()))))


def _value_row(text: str) -> bool:
    return len(text) <= 120 and _ROW_VALUE.search(text) is not None and _HANGUL_LONG.search(text) is None \
        and len(_HANGUL_RUN.findall(text)) <= 8


_TITLE_NOTE = re.compile(r"\s*(?:[(\[<〈《【※*·\-–—○●□■◦▪]|단위|주\s*[:)])|"
                         r".*(?:작성|기재|입력|예시|견본|(?:아래|다음)(?:와|과)\s*같)")     # 제목과 표 사이에 흔한 '(단위: 명)'·'아래와 같이 작성' 줄


def _example_step(ex: list, seg) -> bool:
    """이 줄이 예시 문맥인지 돌려주고 상태를 넘긴다. 짧은 '〈예시〉' 줄 자체는 예시 문맥 시작, 그 뒤 빈 줄이 아닌 3줄까지 (D-179).
    표 행(칸 정보가 있는 행)은 제목을 시작하지 않음 — '예시 | 010-0000-0000' 행 뒤 실제 행을 지우지 않게 (D-182, H-04).
    '< (예시) 가명처리 방법 >'·'작성 예시' 같은 표 제목이면 바로 뒤에 오는 표가 끝날 때까지 (D-207, 사용자 제보 2026-12-22)."""
    text = seg.text
    if not text or not text.strip():
        return False
    tid = seg.tbl if seg.tbl >= 0 else (seg.base if seg.cells else None)          # 이 줄이 든 표 (표 밖이면 None)
    if ex[2] is not None:                                  # 예시 표 안
        if tid == ex[2] and ex[3] < (EXAMPLE_ROWS if seg.cells else EXAMPLE_CELLS):
            ex[3] += 1
            return True
        ex[:] = _example_reset()                           # 표가 끝났거나 너무 긺 — 그 뒤는 실제 자료로 봄
    elif ex[0] > 0 and tid is None and ex[5] is not None and seg.page_at(0) not in (None, ex[5]) and not example_heading(text):
        ex[:] = _example_reset()                           # 표가 아닌 글이 다음 쪽에 나옴 — 앞 쪽 예시 제목과 관계없는 글 (D-211)
        return False
    elif ex[0] > 0 and ex[6] and tid is not None and tid != ex[4]:
        ex[:] = _example_reset()                           # 제목 → 다른 글('신청 현황') → 표: 예시 표가 아니라 실제 자료로 봄 (D-211)
        return False
    elif ex[0] > 0 and ex[1] and tid is not None and tid != ex[4]:
        ex[2], ex[3] = tid, 1                              # 표 제목 바로 뒤의 표
        return True
    if (not seg.cells or len(seg.cells) == 1) and example_heading(text):
        title = example_title(text)
        if not seg.cells or title:
            ex[:] = [EXAMPLE_SPAN, title, None, 0, tid, seg.page_at(max(0, len(text) - 1)), False, 0, 0, ()]
            return True
    if ex[0] > 0:
        if ex[4] is not None and tid == ex[4] and seg.cells:
            ex[:] = _example_reset()                       # 제목 줄과 같은 표의 다음 행 — 지금처럼 예시로 보지 않음
            return False
        if ex[1] and tid is None and ex[3] < EXAMPLE_CELLS and not _HANGUL.search(text):
            ex[3] += 1                                     # PDF: 표가 줄로 풀려 나옴 — 한글 없는 줄(번호·암호화 값)은 줄 수를 세지 않음
            return True
        if ex[1] and tid is None and ex[7] >= 0:           # PDF: 제목 바로 아래(열 제목·'(단위: 명)' 줄까지)에서 이어지는 표의 행 (D-220)
            row = _value_row(text)
            if ex[7] > 0:                                  # 이미 행이 이어지는 중
                if row and (not ex[8] or _row_shape(text) in ex[9]):
                    ex[7] += 1
                    ex[8] = 0
                    ex[9] = (*ex[9], _row_shape(text))
                    if ex[7] <= EXAMPLE_ROWS:
                        return True                        # 30행이 넘으면 실제 자료일 수 있어 아래에서 끝냄
                elif not row and _SEX_CELL.fullmatch(text):
                    return True                            # 칸마다 줄이 나뉜 행의 성별 칸
                elif not row and ex[8] < 2 and _fragment(text) and len(ex[9][-1].split()) >= 4:
                    ex[8] += 1                             # 행 사이에 낀 토막글 — 다음 행의 모양이 앞 행과 같을 때만 표가 이어진 것으로 봄.
                    # '이름 전화'처럼 칸이 적은 행은 어느 명단이나 모양이 같아 잇지 않음 (D-223)
                    return True
                ex[:] = _example_reset()                   # 다른 글이 나오거나 모양이 다른 행 — 표가 끝남
                return False
            if row:
                ex[7], ex[8], ex[9] = 1, 0, (_row_shape(text),)
                return True
            n = len(_HDR_WORD.findall(join_labels(text)))
            if n >= 2 and not text.rstrip().endswith(("다.", "오.", "요.")) or (len(text.strip()) <= 12 and (n or ex[3] and _HANGUL_RUN.fullmatch(text.strip()))):
                ex[3] += 1                                 # 열 제목 줄(칸마다 한 줄이어도) — 줄 수를 세지 않음
                if ex[3] < EXAMPLE_CELLS:
                    return True
            elif not _TITLE_NOTE.match(text):
                ex[7] = -1                                 # 제목 → 다른 글 → 표: 전처럼 세 줄까지만
        if tid is None and not _TITLE_NOTE.match(text):
            ex[6] = True
        ex[0] -= 1
        return True
    return False


def _detector(settings: dict):
    exc = settings.get("_exceptions") or {}
    key = (tuple(sorted(settings["enabled_types"])), repr(sorted(settings.get("custom_keywords", {}).items())),
           tuple(settings.get("neg_keywords") or []), exc.get("key", ""))
    if _cache.get("key") != key:
        _cache["key"] = key
        _cache["det"] = Detector(settings["enabled_types"], settings.get("custom_keywords"),
                                 settings.get("neg_keywords"), bytes.fromhex(exc["key"]) if exc.get("key") else b"")
        _cache["sens"] = load_sensitive()
    return _cache["det"], _cache["sens"]


class _Sha:
    """예외 대조에 필요할 때만 파일 지문(내용의 SHA-256 을 비밀키로 한 번 더 계산한 것, D-250)을 한 번 계산한다.
    keep: 바로 앞과 같은 파일이면 파일을 다시 읽지 않는다 — 한 파일에 잇달아 답할 때."""

    def __init__(self, path, key="", keep=False):
        self.path, self.key, self.keep, self.value = path, key, keep, None

    def get(self):
        if self.value is None:
            from .actions import _rule_sha, file_mac, file_sha256
            self.value = file_mac(bytes.fromhex(self.key), (_rule_sha if self.keep else file_sha256)(self.path))
        return self.value


WHERE_MAX = 200          # 읽지 못한 위치를 결과에 적는 상한


def ocr_partial(st: dict) -> Optional[dict]:
    """글자 인식 상태 집계 → '일부만 검사' 정보 (없으면 None). 응답 없음(D-119 B1) > 실패(D-222) > 낮은 엔진(D-138) > 사용자가 끔(D-121)."""
    if st.get("timeouts"):
        pt = {"reason": "ocr_timeout", "count": st["timeouts"]}
    elif st.get("fails"):
        pt = {"reason": "ocr_fail", "count": st["fails"], "code": st.get("code") or ""}
    elif st.get("old"):
        return {"reason": "ocr_old", "version": st["old"]}
    elif st.get("off"):
        return {"reason": "ocr_off", "count": st["off"]}
    else:
        return None
    if st.get("where"):                      # 나눠 검사해도 같은 순서가 되게 이름·쪽 번호 순으로
        pt["where"] = sorted(st["where"], key=lambda w: [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", w) if x])[:WHERE_MAX]
    return pt


def partial_message(res: dict):
    """'일부만 검사'인 파일의 안내 문구를 앞에 붙인다 (D-116 동영상 글자 인식 상한, D-119 B1 글자 인식 응답 없음)."""
    pt = res.get("partial")
    if not pt:
        return
    if pt.get("reason") == "ocr_timeout":
        head = (f"⚠ 일부만 검사 — 글자 인식 응답 없음 {pt['count']}번(보안 프로그램이 글자 인식을 멈췄을 수 있음), "
                "그 화면·쪽은 검사하지 않음")
    elif pt.get("reason") == "ocr_fail":
        w = pt.get("where") or []
        head = (f"⚠ 일부만 검사 — 글자 인식 실패 등으로 읽지 못한 그림·쪽 {pt['count']}개"
                + (f"({', '.join(w[:3])}{' 외' if len(w) > 3 else ''})" if w else "") + ", 나머지는 검사함")
    elif pt.get("reason") == "ocr_old":
        head = (f"⚠ 일부만 검사 — 글자 인식 엔진 Tesseract {pt.get('version', '?')}는 지원 최소 버전(5.0) 아래: "
                "이미지·스캔 속 글자가 빠지거나 틀릴 수 있음 (설치 안내 참고)")
    elif pt.get("reason") == "ocr_off":
        head = "⚠ 일부만 검사 — 검사 중 글자 인식을 꺼서 화면·쪽 속 글자는 읽지 않음"
    else:
        head = f"⚠ 일부만 검사 — {pt['at']} 이후 화면은 글자를 읽지 않음(글자 인식 상한 {pt['cap']}, 설정 › 파일 형식 › 동영상)"
    res["message"] = head + (" · " + res["message"] if res.get("message") else "")


_DOC_FAMILY_EXT = frozenset((".docx", ".xlsx", ".xlsm", ".pptx", ".hwpx", ".odt", ".ods", ".odp", ".doc", ".xls", ".ppt", ".hwp"))


def _with_worker_meta(res: dict, settings: dict) -> dict:
    if settings.get("_progress_key") and _cache.get("box_err"):
        res["_box_err"] = _cache.pop("box_err")
    return res


def scan_file(path: str, settings: dict, control=None) -> dict:
    """파일 1개 검사 → FileResult(dict). 원문 값은 결과에 넣지 않는다.
    control: 같은 프로세스에서 검사할 때 일시 중지·중지를 파일 도중에도 반영하기 위한 Scanner (작업자 프로세스는 None)"""
    if settings.get("_progress_key") and _cache.get("pause_ev") is not None and _cache["pause_ev"].value:
        return _with_worker_meta({"_requeue": True, "path": path}, settings)
    t0 = time.time()
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    res = {"path": path, "name": name, "ext": ext, "format": FORMAT_NAME.get(ext, ext), "size": 0,
           "status": "clean", "message": "", "counts": {}, "grade_counts": {"sure": 0, "likely": 0, "suspect": 0},
           "findings": [], "truncated": False, "record_combos": 0, "is_pii_file": False, "elapsed": 0.0,
           "masked_count": 0, "sensitive": [], "max_risk": "", "a_count": 0, "protected": False, "fp_count": 0, "ok_count": 0,
           "fp_types": {}}
    exc = settings.get("_exceptions") or {}
    sha = _Sha(long_path(path), exc.get("key", ""))
    ocr_stats: dict = {}                                 # 글자 인식 응답 없음·끔 수 (D-119 B1·D-121)
    zip_report: list = []                                # 압축·메일 안에서 건너뛴 파일 [(이름, 사유)]
    spoof_dir = None
    settle = None                                        # 표지·붙임표 없는 13자리의 등급 정하기 (D-241)
    drop0 = None
    has_inner = False                                    # 압축·메일: 상세 상한과 사건번호 정리를 안의 파일마다 (D-215)
    try:
        st = os.stat(long_path(path))
        res["size"] = st.st_size
        res["mtime"] = st.st_mtime
        res["mtime_ns"] = st.st_mtime_ns          # 바뀌지 않은 파일 판단(D-60)
        res["exc_sig"] = exc_sig(exc, st.st_size)
        # 파일 단위 예외(보관 근거 있음·파일 전체 오탐·직접 확인함): 내용이 그대로면 검사하지 않고 '예외'로 둔다 — 읽지 못하는 파일도 먼저 (D-258)
        for x in (of_size(exc, st.st_size).get("files") or ()) if st.st_size else ():
            if x["sha"] == sha.get():
                from .actions import FILE_STATUS_LABEL
                res["status"] = "excepted"
                res["exception"] = x["status"]
                res["message"] = f"예외: {FILE_STATUS_LABEL[x['status']]}" + (f" — {x['reason']}" if x.get("reason") else "")
                res["reason"] = x.get("reason") or ""
                res["sha"] = x["sha"]
                return _with_worker_meta(_finish(res, t0), settings)
        video = ext in VIDEO_EXT
        if video:
            base = os.path.splitext(long_path(path))[0]
            subs = [os.path.basename(base + e) for e in sorted(SUB_EXT) if os.path.exists(base + e)]
            sub_note = f" · 같은 이름의 자막 {', '.join(subs)} 은 따로 검사됨" if subs else ""
            if not (settings.get("video_meta", True) or settings.get("video_subs", True) or settings.get("video_frames", True)):
                res["video"] = True
                raise CannotScan("검사하지 않음 — 동영상 (설정에서 동영상 검사를 모두 끔)" + sub_note)
        why, together = pieces.beside(path)                # 여러 조각으로 나눈 압축 — '손상'·'DRM'·'확장자 변조'로 잘못 알리지 않게 (D-254)
        if why:
            raise CannotScan(why)
        if together > 1:
            res["pieces"] = together
        limit = int(settings["max_file_mb"]) * 1024 * 1024
        if st.st_size > limit and not video:     # 동영상은 차례로 풀어 읽어 메모리를 적게 쓰므로 크기 상한을 두지 않는다
            raise CannotScan(f"파일 크기 상한({settings['max_file_mb']}MB) 초과")
        if st.st_size == 0:
            res["message"] = "빈 파일 (0바이트)"
            return _with_worker_meta(_finish(res, t0), settings)
        src_path = long_path(path)
        reason = check_protected(src_path, ext) if ext in SUPPORTED_EXT else None
        # 확장자 변조·모르는 확장자 (D-149 ①): 확장자와 내용이 다르다고만 나온 파일(DRM 제품 표시 없음), 목록에 없는 확장자,
        # 문서를 담은 .zip 은 내용으로 실제 형식을 알아내 그 형식으로 검사한다
        # zip·OLE 계열 문서끼리 확장자를 바꾼 파일(docx → .xlsx 등)은 머리 표시가 같아 보호 확인을 통과하므로 늘 판별 (D-167)
        if settings.get("sniff_content", True) and (ext not in SUPPORTED_EXT or ext == ".zip" or reason == GENERIC_PROTECT
                                                    or (ext in _DOC_FAMILY_EXT and reason is None)):   # 암호·DRM 사유가 난 문서는 그대로
            real = real_kind(src_path, ext)
            if real and ext in _DOC_FAMILY_EXT and reason is None and real not in _DOC_FAMILY_EXT:
                real = None                  # 문서 계열은 다른 문서 형식으로 판별될 때만 — 최소 구조 hwpx 를 '일반 zip'으로 보지 않게
            piece = pieces.is_piece(name)    # 혼자 있는 첫 조각: 통째로 다 든 압축이면 보통 압축처럼 검사 (D-254)
            if real and real in SUPPORTED_EXT and not (piece and not pieces.is_whole(src_path, real)):
                spoof_dir, src_path = real_copy(src_path, real)
                if not piece:
                    res["spoof"] = {"ext": ext or "(없음)", "real": real}
                res["real_ext"] = real
                res["format"] = FORMAT_NAME.get(real, real) + ("" if piece else f" ({SPOOF_NOTE})")
                ext = real
                reason = check_protected(src_path, ext)
        if ext not in SUPPORTED_EXT and pieces.is_piece(name):
            raise CannotScan(pieces.LONE)
        if reason:
            res["protected"] = True
            raise CannotScan(reason)
        det, sens = _detector(settings)
        drop0 = Counter(det.dropped)          # 작업자 프로세스에서 탐지기를 다시 쓰므로 이 파일에서 늘어난 만큼만 (D-157)
        judge = Answers(exc, st.st_size, sha.get).judge            # 사람의 답: 오탐·개인정보 맞음 (D-31·D-84·D-127·D-201·D-257)
        fp_rows_hi = [None]          # 상세 칸을 오탐 줄이 채웠을 때 처리하지 않은 검출에 자리를 내줄 오탐 줄 찾기 시작점
        maybe_n = [0]                # 아직 뺄 수 있는 줄(may_go)의 수 — 따로 cap 개까지 담아 두고 파일이 끝나면 정함 (D-251)

        def add_row(row, is_fp):
            """상세 상한(cap): 처리하지 않은 검출이 먼저 — 칸이 차면 오탐 줄을 뒤에서부터 빼고 넣는다 (D-127 N-1).
            빼는 것은 오탐 줄의 상세 표시뿐이고 건수(fp_count)는 그대로."""
            rows = res["findings"]
            if may_go(row):
                if maybe_n[0] < cap:
                    maybe_n[0] += 1
                    rows.append(row)
                return
            if len(rows) - maybe_n[0] < cap:
                rows.append(row)
                return
            if is_fp:
                return
            j = len(rows) - 1 if fp_rows_hi[0] is None else min(fp_rows_hi[0], len(rows) - 1)
            while j >= 0 and not rows[j].get("fp"):
                j -= 1
            if j < 0:
                fp_rows_hi[0] = -1
                res["truncated"] = True
                return
            del rows[j]
            fp_rows_hi[0] = j - 1
            rows.append(row)

        min_order = GRADE_ORDER[settings["min_grade"]]
        cap = int(settings.get("max_findings_per_file", 2000))
        table = ext in TABLE_EXT
        rows_by_type: dict[str, int] = {}
        sens_tags: set = set()
        segs = 0
        recent: list[str] = []
        ex_left = _example_reset()                                # '〈예시〉' 같은 짧은 제목 줄 뒤 몇 줄은 예시 문맥 (D-179)
        ctx_z = [None]                               # 앞 줄 문맥이 속한 쪽 (D-182)
        lot_hdr = ["", 0]                        # 위쪽 로트 표 머리 줄과 그 뒤 줄 수 (D-159)
        lot_hdr_z = [None]
        id_page = [None, 0, 0]                    # [쪽, 그 쪽에서 본 신분 번호 낱말(id_talk), 지난 단위 수] (D-210·D-251)
        video_report: list = []
        has_inner = ext in ARCHIVE_EXT or ext in MAIL_EXT         # 안의 파일(압축·메일 첨부)에서 건너뛴 것 기록
        loose = Loose13(GRADE_ORDER["suspect"] >= min_order)       # 표지·붙임표 없는 13자리를 같은 꼴끼리 셈 (D-241)
        box = _InnerRows(res, cap, max(cap, ARCHIVE_ROWS), loose) if has_inner else None
        zip_stats: dict = {}
        src_settings = dict(settings, _zip_report=zip_report, _zip_stats=zip_stats) if has_inner else settings
        vstats: dict = {}
        if video:
            src_settings = dict(settings, _video_report=video_report, _video_stats=vstats)
        # 큰 파일의 한 부분만 검사 (D-77·D-78, pii/partscan.py)
        is_part = any(settings.get(k) is not None for k in ("_zip_members", "_pdf_pages", "_seg_blocks", "_video_part"))
        vpart = settings.get("_video_part") is not None
        if box is None and not is_part:                            # 나눠 검사한 부분은 합칠 때, 압축·메일은 안의 파일마다 정함
            def settle():
                settle_loose(res, loose, rows_by_type, cap)
        if settings.get("_pdf_pages") is not None:
            src_settings = dict(src_settings, _part_stats=zip_stats)
        blocks = settings.get("_seg_blocks")          # (내 번호, 부분 수, 묶음 크기): 읽기는 전부, 탐지는 내 묶음만
        member = ()                                  # 안의 파일 번호 길 (Segment.box)
        chk = settings.get("_checkpoint")
        pbox = settings.get("_progress_box")
        if pbox is None and settings.get("_progress_key") and _cache.get("box") is not None:
            pbox = (_cache["box"], settings["_progress_key"])
        progress = FileProgress(settings.get("_sub_progress"), pbox)
        progress(text="읽는 중", force=True)
        src_settings = dict(src_settings, _ocr_stats=ocr_stats)
        if pbox is not None and "_progress_box" not in src_settings:
            src_settings = dict(src_settings, _progress_box=pbox)
        if settings.get("_ocr_off") and "_ocr_off_fn" not in src_settings:
            src_settings = dict(src_settings, _ocr_off_fn=lambda: True)
        if chk is None and pbox is not None:
            chk = _worker_checkpoint(progress)       # 작업자 프로세스: 공유 사전의 일시 중지 표시를 보고 그 자리에서 기다림 (D-104)
        src_settings = dict(src_settings, _progress=progress, _checkpoint=chk)
        if control is not None:
            src_settings["_stop"] = control.cancel_event.is_set      # 7-Zip 이 압축을 푸는 동안에도 [중지]가 바로 듣게 (D-254)
        # 큰 파일 안에서 이어서 검사 (D-109): 지난번 멈춘 자리의 결과·상태로 시작하고, 추출기에는 다시 시작할 위치를 넘김
        resume = settings.get("_resume")
        if resume and not is_part and resume.get("size") == res["size"] and resume.get("mtime_ns") == res.get("mtime_ns"):
            for k in RESUME_RES_KEYS:
                if k in resume["res"]:
                    v = resume["res"][k]
                    res[k] = list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)
            rows_by_type.update(resume.get("rows") or {})
            sens_tags.update(resume.get("sens") or [])
            segs = int(resume.get("segs") or 0)
            zip_report.extend(tuple(x) for x in resume.get("zip_report") or [])
            video_report.extend(resume.get("video_report") or [])
            zip_stats.update(resume.get("zip_stats") or {})
            ocr_stats.update(resume.get("ocr_fail") or {})
            loose.merge(resume.get("loose"))
            maybe_n[0] = sum(map(may_go, res["findings"]))
            src_settings = dict(src_settings, _resume_ck=resume["ck"])
            res["resumed"] = True
        # 동영상: 같은 장면 반복 검출 줄이기 (D-110) — 화면(zidx)별 검출 값 지문
        vdedup = video and bool(settings.get("video_adaptive", True)) and settings.get("_video_part") is None
        vfr = {"z": None, "n": 0, "seen": {}, "dup": 0}
        if resume and res.get("resumed") and resume.get("vfr"):
            vfr.update(resume["vfr"])
            vfr["seen"] = dict(vfr["seen"])
        resume_sink = None
        if settings.get("_resumable") and not is_part and (settings.get("_resume_local") is not None or progress.box is not None):
            def resume_sink(ck):
                """멈춘 자리부터 이어서 할 수 있게 지금까지의 결과(가린 값·위치·건수, 원래 값 없음)와 위치를 남긴다."""
                if box is not None:
                    box.close()                         # '여기까지 끝남'은 안의 파일이 끝난 자리에만 있음
                payload = {"ck": ck, "size": res["size"], "mtime_ns": res.get("mtime_ns"), "exc_sig": res["exc_sig"],
                           "res": {k: (list(res[k]) if isinstance(res[k], list) else (dict(res[k]) if isinstance(res[k], dict) else res[k]))
                                   for k in RESUME_RES_KEYS if k in res},
                           "rows": dict(rows_by_type), "sens": sorted(sens_tags), "segs": segs,
                           "zip_report": [list(x) for x in zip_report], "video_report": list(video_report),
                           "zip_stats": {k: v for k, v in zip_stats.items() if k in ("marks", "scanned", "ocr_failed")},
                           "ocr_fail": {k: (list(v) if isinstance(v, list) else v) for k, v in ocr_stats.items() if k in ("fails", "where", "code")},
                           "vfr": {"z": vfr["z"], "n": vfr["n"], "seen": dict(vfr["seen"]), "dup": vfr["dup"]},
                           "loose": loose.dump()}
                if drop0 is not None:                   # 뺀 후보 사유별 개수도 여기까지의 몫으로 (D-157)
                    dd = dict(res.get("dropped") or {})
                    for k2, v2 in _cache["det"].dropped.items():
                        if v2 - drop0.get(k2, 0) > 0:
                            dd[k2] = dd.get(k2, 0) + v2 - drop0.get(k2, 0)
                    payload["res"]["dropped"] = dd
                local = settings.get("_resume_local")
                if local is not None:
                    local[path] = payload                # 같은 프로세스: 주 프로그램 메모리에 바로
                progress.set_resume(payload)             # 작업자: 공유 사전으로 (10초에 한 번, 일시 중지 때 바로)
        for seg in iter_segments(src_path, src_settings):
            ck = getattr(seg, "ck", None)
            if ck is not None:                       # '여기까지 끝남' 표시 (큰 파일 안에서 이어서, D-109)
                if resume_sink is not None:
                    resume_sink(ck)
                continue
            if getattr(seg, "ctx_only", False):      # 이어서 검사: 멈춘 화면·쪽의 근처 줄 문맥만 되살림
                if _page_key(seg) != ctx_z[0]:
                    recent = []
                    ex_left[:] = _example_reset()
                    ctx_z[0] = _page_key(seg)
                skip_ex = _example_step(ex_left, seg)
                _track_id(id_page, seg)
                if not seg.cells:
                    recent.append("" if skip_ex else _ctx_line(seg.text))
                    del recent[:-6]
                    _track_lot(lot_hdr, seg.text)
                continue
            segs += 1
            if segs % 50 == 0:
                progress(segs=segs)
            if seg.box != member:   # 압축·메일 안의 다른 파일로 넘어가면 앞 줄 문맥을 비운다 (메일 첨부 압축 안 파일도, D-182)
                member = seg.box
                if box is not None:
                    box.close()
                recent = []
                ex_left[:] = _example_reset()
                lot_hdr[:] = ["", 0]
            pkey = _page_key(seg)
            if pkey != ctx_z[0]:     # 쪽이 바뀌면 앞 줄 문맥·예시 상태도 비움 — 작업자 쪽 나눔과 같은 결과 (D-182, 결정 3)
                if ctx_z[0] is not None:
                    recent = []
                    ex_left[:] = _example_reset()
                ctx_z[0] = pkey
            if pkey != lot_hdr_z[0]:  # 쪽(화면·시트 묶음)이 바뀌면 표 머리 줄 기억을 비움 — 다른 문서일 수 있음 (D-159)
                lot_hdr_z[0] = pkey
                lot_hdr[:] = ["", 0]
            if blocks and ((segs - 1) // blocks[2]) % blocks[1] != blocks[0]:
                skip_ex = _example_step(ex_left, seg)
                _track_id(id_page, seg)
                if not seg.cells:                    # 내 몫이 아니어도 다음 줄의 문맥은 같게 쌓음
                    recent.append("" if skip_ex else _ctx_line(seg.text))
                    del recent[:-6]
                    _track_lot(lot_hdr, seg.text)
                continue
            if control is None and chk is not None:
                chk()                                # 작업자: 일시 중지면 여기서 기다림 (문서·엑셀 등 단위마다, 0.5초에 한 번만 확인)
            if control is not None:
                control._wait_if_paused()
                if control.cancel_event.is_set():
                    res["cancelled"] = True
                    break
            found = det.scan(seg.text, seg.header_at, seg.cells, recent if not seg.cells else None, hdr_low=seg.hdr_low,
                             lot_hdr=lot_hdr[0] if not seg.cells else "")
            in_example = _example_step(ex_left, seg)
            _track_id(id_page, seg)
            if det.loose and not in_example:
                loose.see(det, seg, id_page[1], segs, found)
            if found and not id_page[1]:
                n_all = len(found)
                found = [f for f in found if BARE13 not in f.evidence]
                if len(found) < n_all and det.dropped is not None:
                    det.dropped[BARE_DROP] += n_all - len(found)
            if found and in_example:
                n_ex = sum(1 for f in found if f.type_id != "masked")
                if n_ex and det.dropped is not None:
                    det.dropped["예시 문맥(작성 예로 든 값)"] += n_ex
                found = [f for f in found if f.type_id == "masked"]
            if not seg.cells:
                # 근처 줄 문맥: 바로 앞 두 줄 (D-36), 일반전화의 이름 확인은 여섯 줄 (D-180). 예시 줄은 빈 줄로 — 예시 속 이름이
                # 예시 밖 번호와 이어지지 않게 (D-182, M-05)
                recent.append("" if in_example else _ctx_line(seg.text))
                del recent[:-6]
                _track_lot(lot_hdr, seg.text)
            if not found:
                continue
            info = apply_record_rules(found, seg.text, seg.record_word, sens, settings.get("sensitive_tags", True), seg.cells)
            if info["combo"]:
                res["record_combos"] += 1
            sens_tags.update(info["sensitive"])
            seen_types = set()
            vframe = vdedup and seg.zidx >= 0 and seg.base.startswith("화면")
            if vframe and seg.zidx != vfr["z"]:                  # 동영상: 글자를 읽은 다음 화면
                vfr["n"] += 1
                vfr["z"] = seg.zidx
                vfr["seen"] = {k: v for k, v in vfr["seen"].items() if vfr["n"] - v <= VIDEO_DUP_GAP}
            for f in found:
                if f.type_id == "masked":
                    res["masked_count"] += 1
                    continue
                if vframe and f.vh:
                    # 같은 값(값 지문 — 원래 값 아님)이 계속 보이는 동안(최근 VIDEO_DUP_GAP 번 읽은 화면 안에 있었음)은
                    # 다시 검출하지 않음: 처음 나온 위치만. 사라졌다 나중에 다시 나오면 다시 검출 (D-110)
                    k = f.type_id + ":" + f.vh
                    before = vfr["seen"].get(k)
                    vfr["seen"][k] = vfr["n"]
                    if before is not None and before < vfr["n"]:
                        vfr["dup"] += 1
                        continue
                if GRADE_ORDER[f.grade] < min_order:
                    continue
                for s, e, note in seg.notes:
                    if s <= f.start < e + 1 and note not in f.evidence:
                        f.evidence.append(note)
                if f.grade == "sure" and any(str(x).startswith("글자 인식 보정") for x in f.evidence):
                    f.grade = "likely"                   # 글자 인식이 잘못 읽은 글자를 고친 값 — '확실'까지는 올리지 않음 (D-153)
                    if GRADE_ORDER[f.grade] < min_order:
                        continue
                f.location, f.column = seg.locate(f.start, f.end)
                f.record_id = seg.record_id
                f.fp, f.ok = judge(f.type_id, f.location, f.vh)
                if f.fp:                                 # 검출 건수에서 빼고 표시만 남긴다
                    res["fp_count"] += 1
                    res["fp_types"][f.type_id] = res["fp_types"].get(f.type_id, 0) + 1
                    row = _fdict(f, seg, seg.order if vpart else (segs if blocks else 0))
                    add_row(row, True) if box is None else box.add(row, True)
                    continue
                if f.ok:                                 # 등급은 그대로, 표시·상태만
                    res["ok_count"] += 1
                row = _fdict(f, seg, seg.order if vpart else (segs if blocks else 0))
                if box is not None and f.type_id == "vehicle" and box.hold(row):
                    continue                             # 사건번호일 수 있음 — 안의 파일이 끝나면 셈 (D-215)
                res["counts"][f.type_id] = res["counts"].get(f.type_id, 0) + 1
                res["grade_counts"][f.grade] += 1
                if f.group:
                    loose.count(f)
                if f.category == "A":
                    res["a_count"] += 1
                if not res["max_risk"] or RISK_ORDER[f.risk] > RISK_ORDER[res["max_risk"]]:
                    res["max_risk"] = f.risk
                seen_types.add(f.type_id)
                add_row(row, False) if box is None else box.add(row, False)
            if table:
                for t in seen_types:
                    rows_by_type[t] = rows_by_type.get(t, 0) + 1
                if loose.groups:
                    loose.count_row(found, seen_types)
        if box is not None:
            box.finish()
        elif not is_part:
            settle()
        if chk is not None and chk():
            res["cancelled"] = True                   # 추출기가 중지로 읽기를 멈춤 (D-92)
        res["sensitive"] = sorted(sens_tags)
        pii_file(res, rows_by_type, int(settings.get("pii_file_min_rows", 10)))
        if segs == 0:
            res["message"] = "읽을 수 있는 글자가 없음"
        if video:
            res["video_scanned"] = True
            res["video_report"] = video_report
            if vstats.get("stopped_at") is not None:
                # 글자 인식 상한에 닿아 뒷부분을 읽지 못함 — 눈에 띄게 (D-116, 사용자 제보 2026-12-02: 55분 근방에서 끝남)
                from .extractors.video import _ts
                res["partial"] = {"reason": "video_ocr_cap", "at": _ts(vstats["stopped_at"]), "cap": vstats.get("cap", "")}
            if not res["message"] or res["message"] == "읽을 수 있는 글자가 없음":
                if vfr["dup"]:
                    video_report.append(f"계속 보이던 같은 값 {vfr['dup']}건은 처음 나온 위치만 남김")
                res["message"] = "동영상: " + (" · ".join(video_report) if video_report else "부가 정보·자막 검사") + sub_note
        if is_part:                                        # 큰 파일의 한 부분 — 합칠 때 쓸 값
            marks = zip_stats.get("marks", []) + [(None, len(zip_report))]
            res["_part"] = {"segs": segs, "scanned": zip_stats.get("scanned", 0), "rows": rows_by_type, "msg": res["message"],
                            "loose": loose.dump(),
                            "ocr_failed": zip_stats.get("ocr_failed"), "ocr_timeouts": ocr_stats.get("timeouts", 0),
                            "ocr_off": ocr_stats.get("off", 0), "ocr_old": ocr_stats.get("old", ""),
                            "ocr_fails": ocr_stats.get("fails", 0), "ocr_code": ocr_stats.get("code", ""), "ocr_where": list(ocr_stats.get("where") or []),
                            "report": [(marks[i][0], n, r) for i in range(len(marks) - 1)
                                       for n, r in zip_report[marks[i][1]:marks[i + 1][1]]]}
        if has_inner:
            if ext in ARCHIVE_EXT:
                res["docs"] = zip_stats.get("scanned", 0)       # 압축 안에서 읽은 문서 수 (화면의 '문서 n개 중 m개에서')
            res["zip_skipped"] = [{"name": n, "reason": r} for n, r in zip_report[:200]]
            if zip_report:
                res["message"] = (f"{'압축' if ext in ARCHIVE_EXT else '메일 첨부'} 안 파일 중 {len(zip_report)}개는 검사하지 못함 — "
                                  + "; ".join(f"{n}: {r}" for n, r in zip_report[:3]) + (" 외" if len(zip_report) > 3 else ""))
        if res["truncated"]:
            cut_message(res, cap)
        if not res.get("partial"):
            pt = ocr_partial(ocr_stats)              # 글자 인식이 빠진 화면·쪽·이미지가 있으면 '일부만 검사'로
            if pt:
                res["partial"] = pt
        partial_message(res)
    except CannotScan as e:
        res["status"] = "cannot"
        res["message"] = str(e)
        res["findings"] = []
        if zip_report:                                    # 안의 파일을 하나도 읽지 못함 — 파일마다 까닭을 보여 줌 (D-248)
            res["zip_skipped"] = [{"name": n, "reason": r} for n, r in zip_report[:200]]
        from .extractors.base import EncryptedArchive
        if isinstance(e, EncryptedArchive):
            # 통째로 암호 걸린 압축: 손상·오류가 아니라 'DRM·암호'. PI-Scan이 만든 보관본이면 따로 표시 (3차 검토 U-1)
            res["protected"] = True
            if name.endswith("_암호화.zip") or name.startswith("PI-Scan_암호화보관_"):
                res["vault"] = True
                res["message"] = "PI-Scan으로 암호화 보관한 파일 — 암호가 걸려 있어 검사하지 않음(정상)"
    except MemoryError:
        res["status"], res["message"] = "cannot", "메모리가 부족해 검사하지 못함"
    except PermissionError:
        res["status"], res["message"] = "cannot", "파일 접근 권한 없음 (다른 프로그램에서 열려 있을 수 있음)"
    except Exception as e:  # 손상 파일 등: 멈추지 않고 기록 (4.2)
        res["status"] = "cannot"
        res["message"] = f"{NO_SPACE} 검사하지 못함" if no_space(e) else f"파일이 손상되었거나 열 수 없음 ({type(e).__name__})"
        res["error_type"] = type(e).__name__
    finally:
        if settle is not None:
            settle()                                      # 읽다가 멈춘 파일도 — 이미 정했으면 할 일이 없음 (D-241)
        drop_copy(spoof_dir)                              # 확장자 변조 파일의 임시 복사본 (D-149)
        if drop0 is not None:
            # 검출하지 않고 뺀 후보 — 사유별 개수만 (값·위치는 남기지 않음, 설명 가능성 D-157)
            dd = dict(res.get("dropped") or {})           # 이어서 검사면 지난번 몫에 더함
            for k, v in _cache["det"].dropped.items():
                if v - drop0.get(k, 0) > 0:
                    dd[k] = dd.get(k, 0) + v - drop0.get(k, 0)
            if dd:
                res["dropped"] = dd
    if ocr_stats.get("timeouts"):
        res["ocr_timeouts"] = ocr_stats["timeouts"]      # 검사 전체에서 응답 없음이 이어지는지 셈 (D-121)
    if res.get("spoof"):
        sp = res["spoof"]
        note = f"{SPOOF_NOTE} — 확장자 {sp['ext']}, 실제 형식 {FORMAT_NAME.get(sp['real'], sp['real'])}({sp['real']})로 검사"
        res["message"] = note + (f" · {res['message']}" if res.get("message") else "")
    return _with_worker_meta(_finish(res, t0, cases=not has_inner), settings)


class FileProgress:
    """파일 안 진행 정도 알림 (사용자 요청 2026-12-02, D-97).
    추출기·scan_file이 progress(frac=0~1, text="…", segs=N)로 부르면, 같은 프로세스면 local 사전에,
    작업자 프로세스면 Manager 사전(box=(사전, 열쇠))에 {frac, text, segs, at} 을 적는다. 작업자 쪽은 1초 넘게 걸리는
    파일만, 0.5초에 한 번만 (작은 파일 수만 개를 검사할 때 주고받기가 늘지 않게)."""

    def __init__(self, local=None, box=None):
        self.local, self.box, self.last = local, box, 0.0
        self.t0 = time.time()
        self.rec = {"frac": None, "text": "", "where": "", "segs": 0, "at": time.time()}

    def _drop_box(self, err: Exception):
        if self.box is not None and _cache.get("box") is self.box[0]:
            _cache["box"] = None
            _cache["box_err"] = type(err).__name__
        self.box = None

    def __call__(self, frac=None, text=None, segs=None, force=False, where=None):
        now = time.time()
        if where is not None:
            self.rec["where"] = where             # 압축·첨부 안에서 지금 읽는 파일 이름 (화면에서 마우스를 올리면, D-100)
        if frac is not None:
            self.rec["frac"] = max(0.0, min(1.0, float(frac)))
        if text is not None:
            self.rec["text"] = text
        if segs is not None:
            self.rec["segs"] = segs
        self.rec["at"] = now
        if self.local is not None:
            self.local.update(self.rec)
        self._push(now)

    def set_resume(self, payload):
        """작업자: 이어서 검사용 상태를 공유 사전에. 10초 넘게 걸리는 큰 파일만, 10초에 한 번만 (검출 목록이 커서
        작은 파일까지 보내면 주고받기가 늘어 여러 작업자 검사가 느려졌음 — 0.5.22 측정 문서 300개 약 14%)."""
        self.resume_payload = payload
        now = time.time()
        if self.box is not None and now - self.t0 >= 10.0 and now - getattr(self, "resume_at", 0.0) >= 10.0:
            self._push_resume(now)

    def _push_resume(self, now=None):
        p = getattr(self, "resume_payload", None)
        if p is None or self.box is None:
            return
        try:
            self.box[0]["ck:" + self.box[1]] = p
            self.resume_at = now or time.time()
        except Exception as e:
            self._drop_box(e)

    def mark_paused(self, on: bool):
        """작업자가 일시 중지로 기다리기 시작·끝: 주 프로그램이 '멈추는 중'→'일시 중지됨'을 알 수 있게 바로 알림 (D-104)."""
        self.rec["paused"] = on
        self.rec["at"] = time.time()
        if on:
            self._push_resume()                     # 일시 중지: 멈춘 자리를 바로 알림 (그대로 꺼도 이어서, D-109)
        if self.box is not None:
            try:
                self.box[0][self.box[1]] = dict(self.rec)
                self.last = time.time()
            except Exception as e:
                self._drop_box(e)

    def _push(self, now):
        if self.box is not None and now - self.t0 >= 1.0 and now - self.last >= 0.5:
            self.last = now
            try:
                self.box[0][self.box[1]] = dict(self.rec)
            except Exception as e:
                self._drop_box(e)                     # 주 프로세스가 끝났거나 연결이 끊김 — 알림만 그만둔다


PAUSE_KEY = "__pause__"


def _worker_checkpoint(progress: "FileProgress"):
    """작업자 프로세스용 중지·일시 중지 확인 (D-104). 주 프로그램이 공유 사전에 PAUSE_KEY를 켜면 그 자리에서 기다렸다가
    끄면 이어서 읽는다(읽던 상태가 메모리에 그대로라 처음부터 다시 읽지 않음). 중지는 주 프로그램이 작업자를 끝내므로 늘 False.
    공유 사전은 0.5초에 한 번만 읽는다(동영상은 수십 프레임마다, PDF는 쪽마다 부름)."""
    box = progress.box[0] if progress.box else None
    state = {"at": time.time(), "paused": False}          # 파일 시작 0.5초 뒤부터 확인 (작은 파일은 주고받지 않음)

    def check() -> bool:
        nonlocal box
        if box is None:
            return False
        now = time.time()
        if now - state["at"] < 0.5:
            return False
        state["at"] = now
        try:
            paused = bool(box.get(PAUSE_KEY))
        except Exception as e:
            progress._drop_box(e)
            box = None
            return False
        if not paused:
            return False
        progress.mark_paused(True)
        try:
            while True:
                time.sleep(0.3)
                try:
                    if not box.get(PAUSE_KEY):
                        break
                except Exception as e:
                    progress._drop_box(e)
                    box = None
                    break                               # 주 프로그램과 연결이 끊김 — 이어서 진행(곧 끝내짐)
        finally:
            progress.mark_paused(False)
            state["at"] = time.time()
        return False
    return check


def scaled_progress(progress, k: int, n: int, label: str, name: str = ""):
    """압축 안 k번째(0부터) 파일의 진행을 전체 진행(k+f)/n으로 바꿔 알리는 함수.
    설명은 짧게 '1/4 › 3/6 › 16/36쪽', 안의 파일 이름은 where로 따로 ('a.zip › 문서.pdf', D-100)."""
    if progress is None:
        return None

    def f(frac=None, text=None, segs=None, force=False, where=None):
        progress(frac=(k + (frac or 0.0)) / max(1, n), text=label + (f" › {text}" if text else ""), segs=segs, force=force,
                 where=name + (f" › {where}" if where else "") if name else where)
    return f


VIDEO_DUP_GAP = 3            # 동영상: 같은 값이 최근 이만큼 읽은 화면 안에 있었으면 '계속 보이는 중'으로 봄 (D-110)

# 이어서 검사(D-109)에 남기는 결과 칸 — 모두 가린 값·건수·위치뿐 (원래 값 없음)
RESUME_RES_KEYS = ("counts", "grade_counts", "findings", "truncated", "record_combos", "masked_count", "a_count",
                   "max_risk", "fp_count", "ok_count", "fp_types", "dropped", "cut_files", "cut_total")

ARCHIVE_ROWS = 100_000       # 압축·메일 하나의 상세 상한(안의 파일을 모두 더해) — 안의 파일마다의 상한은 설정값 (D-215)


def may_go(row: dict) -> bool:
    """파일을 다 읽은 뒤 결과에서 빠질 수 있는 줄 — 상세 상한을 먼저 차지해 다른 검출을 밀어내지 않게 따로 셈 (loose13 의 갈래 a·b, D-251)"""
    return row.get("_l", "B")[0] in "ab" and not row.get("fp") and not row.get("ok")


def fit_rows(rows: list, cap: int) -> tuple:
    """상세 상한: 처리하지 않은 검출이 먼저, 남는 칸에 오탐 줄 — 순서는 그대로 (D-127 N-1). (남긴 줄, 처리하지 않은 검출이 잘렸는가).
    여러 번 나눠 불러도 한 번에 부른 것과 같다 — 압축을 나눠 검사해도 결과가 같은 근거 (D-215)."""
    if len(rows) <= cap:
        return rows, False
    room = cap - min(cap, sum(1 for x in rows if not x.get("fp")))
    out, n = [], 0
    for x in rows:
        if x.get("fp"):
            if room:
                room -= 1
                out.append(x)
        else:
            n += 1
            if n <= cap:
                out.append(x)
    return out, n > cap


class _InnerRows:
    """압축·메일: 안의 파일 하나의 검출을 모았다가 그 파일이 끝나면 확정한다 (D-215).
    상세 상한과 사건번호 목록 정리를 안의 파일마다 하고, 건수는 상한과 관계없이 끝까지 센다."""

    def __init__(self, res: dict, cap: int, cap_all: int, loose: "Loose13"):
        self.res, self.cap, self.cap_all, self.loose = res, cap, cap_all, loose
        self.year = time.localtime().tm_year % 100
        self._new()

    def _new(self):
        self.seq = self.live_n = self.plates = 0
        self.live, self.maybe, self.fps, self.held = [], [], [], []      # [(차례, 줄)] — 저마다 앞쪽 cap 개까지
        self.held_grades: dict = {}

    def _keep(self, box: list, row: dict):
        self.seq += 1
        if len(box) < self.cap:
            box.append((self.seq, row))

    def add(self, row: dict, is_fp: bool):
        if not is_fp:
            self.live_n += 1
        self._keep(self.fps if is_fp else self.maybe if may_go(row) else self.live, row)

    def hold(self, row: dict) -> bool:
        """차량 표지 없는 번호판 모양: 사건번호 꼴이면 맡아 두고 True (건수도 아직 세지 않음)."""
        if row.get("ok") or any("키워드" in e for e in row["evidence"]):
            return False
        self.plates += 1
        if not _case_like(row, self.year):
            return False
        self.held_grades[row["grade"]] = self.held_grades.get(row["grade"], 0) + 1
        self._keep(self.held, row)
        return True

    def close(self):
        """안의 파일 하나가 끝남."""
        res, n = self.res, sum(self.held_grades.values())
        was = sum(res["counts"].values())
        fix = self.loose.close(res)
        if fix is not None:                                # 표지·붙임표 없는 13자리의 등급 (D-241)
            self.live, self.fps = ([(q, y) for q, x in rows if (y := fix(x)) is not None] for rows in (self.live + self.maybe, self.fps))
            self.live = sorted(self.live, key=_first)[:self.cap]
            gone = was - sum(res["counts"].values())       # 명단이 아니어서 뺀 것(D-251), 최소 등급보다 낮아진 것
            if gone:
                self.live_n -= gone
                res["max_risk"] = _max_risk(res, res["findings"] + [x for _, x in self.live])
        if n and n >= CASE_MIN and n >= CASE_SHARE * self.plates:
            dd = res.setdefault("dropped", {})
            dd["법원 사건번호"] = dd.get("법원 사건번호", 0) + n
        elif n:
            res["counts"]["vehicle"] = res["counts"].get("vehicle", 0) + n
            for g, c in self.held_grades.items():
                res["grade_counts"][g] += c
            self.live_n += n
            self.live = sorted(self.live + self.held, key=_first)[:self.cap]
            res["max_risk"] = max([res["max_risk"] or self.held[0][1]["risk"]] + [x["risk"] for _, x in self.held], key=RISK_ORDER.get)
        if self.live_n > self.cap:
            res["truncated"] = True
            res["cut_files"] = res.get("cut_files", 0) + 1
        rows = self.live + self.fps[:self.cap - len(self.live)]
        rows.sort(key=_first)
        res["findings"].extend(x for _, x in rows)
        self._new()
        if len(res["findings"]) > 2 * self.cap_all:       # 메모리: 전체 상한의 두 배를 넘기 전에 줄임
            self._fit()

    def _fit(self):
        self.res["findings"], cut = fit_rows(self.res["findings"], self.cap_all)
        if cut:
            self.res["truncated"] = self.res["cut_total"] = True

    def finish(self):
        self.close()
        self._fit()


def _first(x):
    return x[0]


def settle_loose(res: dict, loose: "Loose13", rows_by_type: dict, cap: int) -> None:
    """파일 하나를 다 읽음: 표지·붙임표 없이 적힌 13자리의 등급을 같은 꼴끼리 모아 보고 정한다 (D-241)."""
    was = sum(res["counts"].values())
    fix = loose.close(res, rows_by_type)
    if fix is None:
        return
    res["findings"], _ = fit_rows([y for x in res["findings"] if (y := fix(x)) is not None], cap)
    live = sum(res["counts"].values())
    if live > cap:                                         # 뺄 수 있는 줄(may_go)은 따로 담았으므로 정한 뒤에 다시 봄
        res["truncated"] = True
    if live < was:                                         # 명단이 아니어서 뺀 것(D-251), 최소 등급보다 낮아진 것
        res["max_risk"] = _max_risk(res, res["findings"])


def _max_risk(res: dict, rows: list) -> str:
    """남은 검출의 가장 높은 위험도 — 상세 상한에 걸려 줄이 없는 검출은 항목의 위험도로 (D-251)"""
    risks = [x["risk"] for x in rows if not x.get("fp")] + [CATEGORIES[TYPE_MAP[t].category]["risk"] for t in res["counts"]]
    return max(risks, key=RISK_ORDER.get, default="")


def cut_message(res: dict, cap: int) -> None:
    """상세 상한에 걸렸다는 안내. 압축·메일은 안의 파일 기준으로 쓰고, '검사하지 못한 파일' 안내를 지우지 않는다 (D-215)."""
    inner = res.get("cut_files", 0)
    if res.get("cut_total"):
        note = f"상세는 앞쪽 {max(cap, ARCHIVE_ROWS):,}건만 기록 — 나눠서 검사하면 나머지도 볼 수 있음 (건수는 전체 집계)"
    elif inner:
        note = f"안의 파일 {inner:,}개는 상세를 앞쪽 {cap:,}건씩만 기록 (건수는 전체 집계)"
    else:
        res["message"] = f"상세는 앞쪽 {cap:,}건만 기록 (건수는 전체 집계)"
        return
    res["message"] = note + (" · " + res["message"] if res["message"] else "")


def _fdict(f, seg, order: int = 0) -> dict:
    d = f.to_dict()
    if f.group:
        d["_l"] = f.group             # 표지·붙임표 없는 13자리의 묶음 — 파일이 끝나면 등급을 정하고 지움 (D-241)
    if getattr(seg, "zidx", -1) >= 0:
        d["zi"] = seg.zidx            # zip 안의 몇 번째 파일·PDF 몇 번째 쪽·동영상 화면 시각·메일 첨부 번호 (D-77·D-78·D-93·D-95)
    if getattr(seg, "zj", -1) >= 0:
        d["zj"] = seg.zj              # 그 안 파일 속 쪽·화면 시각 (압축·첨부 안의 PDF·동영상, D-95)
    if order:
        d["_o"] = order               # 나눠 검사할 때 합치는 순서 (합친 뒤 지움)
    return d


LOT_HDR_LINES = 30          # 로트 표 머리 줄이 영향을 주는 아래 줄 수 (D-159)


def _track_lot(state: list, text: str) -> None:
    """state = [머리 줄, 그 뒤 줄 수]. 머리 줄을 만나면 새로, 아니면 줄 수를 세다 넘으면 잊는다."""
    if lot_header_line(text):
        state[0], state[1] = text[:160], 0
    elif state[0]:
        state[1] += 1
        if state[1] > LOT_HDR_LINES:
            state[0], state[1] = "", 0


ID_TALK_ROWS = 50           # 표 행은 앞쪽 이만큼만 신분 번호 낱말을 찾음 (머리 줄은 위쪽에 있고, 수십만 행을 다 보지 않게)


def _track_id(state: list, seg) -> None:
    """이 쪽(압축 안에서는 그 파일의 그 쪽)에 '주민등록번호·생년월일' 같은 낱말이 나왔는지 기억한다. 값과 열 제목이 이어지지 않는
    한글·PDF 표에서 표기 있는 번호를 '표기 없는 번호'로 잘못 빼지 않게 (D-210)."""
    key = (seg.box, _page_key(seg))
    if key != state[0]:
        state[0], state[1], state[2] = key, 0, 0
    if state[1] & TALK_NAME or not seg.text:
        return
    if seg.cells:
        state[2] += 1
        if state[2] > ID_TALK_ROWS and BARE13_SHAPE.search(seg.text) is None and all(c[-1] for c in seg.cells):
            return                                         # 열 제목이 빈 칸이 있는 표는 중간에 나오는 표 제목도 봄 (D-211)
    state[1] |= id_talk(seg.text)


BARE13_SHAPE = re.compile(r"(?<!\d)\d{6}\s{0,2}\d{7}(?!\d)")
_PLATE_CASE = re.compile(r"(\d\d)([가-힣])\*\*\d\d")
CASE_MIN = 5                # 이 건수 이상이고
CASE_SHARE = 0.8            # 이 비율 이상이 행정사건 부호(구·누·두)면 번호판이 아니라 사건번호 목록


def _case_like(x: dict, this_year: int) -> bool:
    """행정사건 번호 꼴('25구**34')인 차량번호 검출"""
    m = _PLATE_CASE.fullmatch(x["masked"])
    return bool(m and m.group(2) in CASE_ADMIN and (int(m.group(1)) <= this_year or int(m.group(1)) >= 48))


def _drop_case_numbers(res: dict) -> None:
    """차량 표지 없는 '번호판 모양' 값이 한 파일에 여러 건인데 글자가 거의 다 구·누·두면 법원 행정사건 번호다 (D-209, 사용자 결과 2026-12-22).
    번호판 글자는 32가지가 고르게 섞여, 진짜 번호판 5건 이상이 이렇게 몰릴 확률은 십만 분의 1보다 작다."""
    if res["counts"].get("vehicle", 0) < CASE_MIN or res.get("truncated"):
        return
    rows = [x for x in res["findings"]
            if x["type_id"] == "vehicle" and not x.get("fp") and not x.get("ok") and not any("키워드" in e for e in x["evidence"])]
    this_year = time.localtime().tm_year % 100
    hit = [x for x in rows if _case_like(x, this_year)]
    if len(hit) < CASE_MIN or len(hit) < CASE_SHARE * len(rows):
        return
    gone = {id(x) for x in hit}
    res["findings"] = [x for x in res["findings"] if id(x) not in gone]
    for x in hit:
        res["counts"]["vehicle"] -= 1
        res["grade_counts"][x["grade"]] -= 1
    if not res["counts"]["vehicle"]:
        del res["counts"]["vehicle"]
    res["max_risk"] = max((x["risk"] for x in res["findings"] if not x.get("fp")), key=RISK_ORDER.get, default="")
    dd = res.setdefault("dropped", {})
    dd["법원 사건번호"] = dd.get("법원 사건번호", 0) + len(hit)
    (res.get("type_rows") or {}).pop("vehicle", None)
    if res.get("is_pii_file"):                             # '개인정보파일 가능성' 이유에서도 뺌
        left = [p for p in (res.get("pii_file_reason") or "").split(", ") if not p.startswith(TYPE_NAMES["vehicle"])]
        res["pii_file_reason"], res["is_pii_file"] = ", ".join(left), bool(left)


def _stat_mark(path: str) -> dict:
    """작업자가 죽어 결과를 받지 못한 파일의 크기·고친 시각 — 이 파일을 그대로 조치할 수 있게(D-228: 조치는 검사한 그 파일에만)."""
    try:
        st = os.stat(long_path(path))
    except OSError:
        return {}
    return {"size": st.st_size, "mtime": st.st_mtime, "mtime_ns": st.st_mtime_ns}


def _finish(res: dict, t0: float, cases: bool = True) -> dict:
    if cases and "_part" not in res and res["status"] not in ("cannot", "excepted", "removed"):
        _drop_case_numbers(res)
    if res["status"] not in ("cannot", "excepted", "removed"):
        g = res["grade_counts"]
        if g["sure"] or g["likely"]:
            res["status"] = "detected"
        elif g["suspect"]:
            # '의심'뿐이어도 사람이 '개인정보 맞음'으로 확인했으면 검출 (D-84)
            res["status"] = "detected" if res.get("ok_count") else "need_check"
        else:
            res["status"] = "clean"
        if res["status"] == "clean" and res.get("partial"):
            res["status"] = "need_check"            # 일부만 검사했는데 '없음'으로 보이지 않게 (D-116)
    res["status_label"] = STATUS_LABEL[res["status"]]
    res["total"] = sum(res["counts"].values())
    res["elapsed"] = round(time.time() - t0, 3)
    return res


def _worker_init(box_bytes=None, pause_ev=None):
    try:
        os.nice(5)  # 작업자 우선순위를 조금 낮춰 PC 사용에 지장을 줄인다
    except (AttributeError, OSError):
        pass
    _cache["box"] = None
    _cache["box_err"] = None
    _cache["pause_ev"] = pause_ev
    if box_bytes:
        try:
            _cache["box"] = ForkingPickler.loads(box_bytes)
        except Exception as e:
            _cache["box"] = None
            _cache["box_err"] = type(e).__name__


def _load_exceptions() -> dict:
    try:
        from .actions import exceptions_for_scan
        return exceptions_for_scan()
    except Exception:
        log.exception("예외 목록을 읽지 못함")
        return {}


# ------------------------------------------------------------------ 검사 관리자(주 프로세스)

def cleanup_after_kill(pids, since: float):
    """끝난 작업자가 남긴 임시 폴더만 덮어써 지운다 (D-123 ④) — 중지로 끝냈거나, 오류로 꺼졌거나, 지우지 못하고 남긴 것 (D-254).
    전에는 '이번 검사 시작 뒤에 만든 폴더'를 모두 지워 함께 실행 중인 다른 PI-Scan의 압축 해제 폴더까지 지울 수 있었음.
    결과 수는 기록(파일 이름은 남기지 않음)."""
    from .tempfiles import cleanup_owned
    r = cleanup_owned(pids, since)
    if r["dirs"]:
        log.info("scan: 끝낸 작업자 임시 폴더 %d개 정리 — 덮어쓴 뒤 지움 %d · 덮어쓰지 못하고 지움 %d · 남음 %d",
                 r["dirs"], r["ok"], r["unwiped"], r["left"])
    return r

_MEDIA_EXT = frozenset(IMAGE_EXT) | frozenset(VIDEO_EXT)


class _Feed:
    """찾는 대로 검사에 넘기는 파일 줄 (D-198). 오래 걸리는 것은 뒤로 미룬다: 문서·표 → 압축(D-212) → 이미지·동영상(글자 인식·화면 읽기)."""

    def __init__(self):
        self._fast: deque = deque()
        self._arch: deque = deque()
        self._slow: deque = deque()
        self._lock = threading.Lock()
        self.found = threading.Event()
        self.done = False
        self.stop = False
        self.error: Optional[Exception] = None
        self.count = 0
        self.media = 0                     # 찾은 이미지·동영상 수
        self.arch = 0                      # 찾은 압축 파일 수

    def run(self, scanner):
        try:
            scanner._list(self.put, lambda: self.stop)
        except Exception as e:
            log.exception("파일 목록을 만들다 오류")
            self.error = e
        finally:
            self.done = True
            self.found.set()

    def put(self, p: str):
        ext = os.path.splitext(p)[1].lower()
        with self._lock:
            if ext in _MEDIA_EXT:
                self._slow.append(p)
                self.media += 1
            elif ext in ARCHIVE_EXT:
                self._arch.append(p)
                self.arch += 1
            else:
                self._fast.append(p)
            self.count += 1
        self.found.set()

    def pop(self):
        """(파일, 차례: 0 문서 · 1 압축 · 2 이미지·동영상) — 지금 넘길 것이 없으면 (None, 0)"""
        with self._lock:
            for turn, q in enumerate((self._fast, self._arch, self._slow)):
                if q:
                    return q.popleft(), turn
        return None, 0

    def peek(self) -> list:
        with self._lock:
            return list(self._fast) + list(self._arch) + list(self._slow)

    def active(self) -> bool:
        # done 을 먼저 읽음 — 마지막 파일을 넣은 뒤 done 이 서므로 놓치는 파일이 없음
        return not self.done or bool(self._fast or self._arch or self._slow)


class Scanner:
    def __init__(self):
        self.lock = threading.Lock()
        self.thread: Optional[threading.Thread] = None
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()     # 설정되어 있으면 일시 중지 상태
        self._reset()

    def _reset(self):
        self.files: list[dict] = []
        self._refs_cache = None                  # 검출 목록 거른 결과 (D-79)
        self.targets: list[str] = []
        self.options: dict = {}
        self.state = "idle"          # idle / listing / scanning / done / cancelled
        self.current = ""
        self.current_since = 0.0      # 지금 보여 주는 파일을 검사하기 시작한 시각
        self.in_progress = 0          # 동시에 검사 중인 파일 수(작업자 여러 개)
        self.detail: dict = {}        # 차례로 검사할 때 지금 파일 안 진행 정도 (D-91·D-97)
        self.cur_files = None         # 여러 작업자일 때 파일별 진행 (D-97), None이면 detail로 만듦
        self._held = False            # 차례로 검사: 일시 중지로 읽던 자리에서 기다리는 중 (D-104)
        self.partials: dict = {}      # 검사 중인 큰 파일의 '멈춘 자리'(지금까지 결과·위치) — 보관해 두면 이어서 (D-109)
        self._prev_partials: dict = {}
        self._reading = False         # 차례로 검사: 파일 하나를 읽는 중
        self.total = 0
        self._feed = None
        self._late_mark = {}         # 압축(1)·이미지·동영상(2) 차례가 시작된 때 {차례: (경과 초, 그때까지 끝난 그 종류 수)}
        self._late_done = {1: 0, 2: 0}
        self.started_at = self.finished_at = 0.0
        self.listed = 0
        self.paused_total = 0.0
        self.pause_spans: list = []    # 끝난 일시 중지 구간 [(시작, 끝)] — 파일별 경과 시간에서 뺌 (사용자 제보 2026-12-03)
        self.slept_total = 0.0        # 검사 중 PC가 절전했던 시간 — 걸린 시간에서 뺌 (D-107)
        self.pause_started = 0.0
        self.unreadable_dirs: list[dict] = []    # 열지 못한 폴더 (권한 없음 등)
        self.skipped_by_type: dict[str, int] = {}  # 설정 › 파일 형식에서 끈 묶음별 건너뛴 파일 수 (D-48)
        self._real: dict = {}         # 연결 폴더로 이어진 곳에서 찾은 파일의 실제 위치 {경로: 실제 경로} (D-247)
        # 글자 인식 응답 없음이 여러 파일에서 이어지면 알림 (D-121) — 검사는 멈추지 않음(기본 동작이 '응답 없는 파일만
        # 건너뛰고 계속'이라 멈춰 기다릴 이유가 없음, 사용자 결정 2026-12-02). 처음엔 창, 그 뒤엔 경고 줄에 수만 갱신(화면)
        self.ocr_stall_files = 0      # 응답 없음이 한 번이라도 있었던 파일 수
        self.ocr_alert = None         # 알리는 중이면 {"files": N} (N은 계속 늘어남)
        self.ocr_off = False          # [글자 인식 끄고 계속]
        self._box = None              # 작업자 공유 사전 (글자 인식 끔 알림)
        self._pause_ev = None         # 작업자 새 파일 시작 보류 신호 (일시 중지)
        self.flips = getattr(self, "flips", 0)     # 멈추거나 이어서 한 횟수. 화면이 [이어서 검사] 뒤에 늦게 온 '멈춤' 소식을 가려낸다 (D-259)
        self._pending_count = 0       # 병렬 작업자에게 맡긴 작업 수
        self.fingerprint = ""        # 검사 조건 지문 (D-60)
        self.restored_at = 0.0        # 보관해 둔 지난 결과를 연 경우 그 저장 시각 (D-59)
        self._prev: dict = {}
        self._gen = getattr(self, "_gen", 0) + 1  # 결과가 바뀔 때마다 늘림 → 같은 값 색인 캐시 무효화
        self.touched = getattr(self, "touched", 0) + 1      # 사람이 답하거나 정할 때마다 늘림 → 검사 중에도 보관 (D-257)
        self.keep_marks = False       # 이어서 검사: 파일마다 정해 둔 것(plan)과 끝낸 기록(end)을 그대로 둠
        self.stale: set = set()       # 답을 바꾼 뒤 다시 검사해야 건수가 정확해지는 파일 번호 (D-257)
        self.carried = 0              # 이어서 검사: 지난번에 지웠거나 보관해 이번 목록에 없는 파일의 기록 수
        self._vh_cache = None

    @property
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def start(self, paths: list[str], settings: dict,
              on_progress: Optional[Callable] = None, on_done: Optional[Callable] = None,
              on_error: Optional[Callable] = None, previous: Optional[dict] = None, compare_base: Optional[dict] = None,
              keep_marks: bool = False):
        """previous: 지난 결과 {"fingerprint", "files"} — 검사 조건이 같으면 바뀌지 않은 파일은 다시 읽지 않는다 (D-60).
        compare_base: 지난 검사와 비교할 기준 {"at": 시각, "files": {경로: 상태}} (3차 검토 ②) — 없으면 비교하지 않음.
        keep_marks: 이어서 검사 — 파일마다 정해 둔 것과 끝낸 기록을 지난 결과에서 이어받음 (D-257)."""
        if self.running:
            raise RuntimeError("이미 검사가 진행 중입니다")
        self._reset()
        self.keep_marks = keep_marks
        self.compare_base = compare_base
        self.options = normalize(settings)
        # 시험 전용 키(_test_…)는 정리 단계에서 버리지 않고 넘김 — 화면·설정 파일에는 없음 (D-123)
        self.options.update({k: v for k, v in settings.items() if isinstance(k, str) and k.startswith("_test_")})
        self.options["_exceptions"] = _load_exceptions()
        self.fingerprint = fingerprint(self.options)
        self._previous = previous if self.options.get("reuse_unchanged", True) else None
        self.targets = list(paths)
        self.cancel_event.clear()
        self.pause_event.clear()
        self.thread = threading.Thread(target=self._run, args=(on_progress, on_done, on_error), daemon=True)
        self.thread.start()
        threading.Thread(target=self._watch, args=(self.thread,), daemon=True, name="pi-scan-watch").start()

    OCR_STALL_FILES = 3       # 서로 다른 파일 이만큼에서 글자 인식 응답 없음이 나오면 알린다 (D-121)

    def ocr_decision(self, choice: str):
        """글자 인식 응답 없음 알림에서 사용자가 고른 것 (D-121): off = 글자 인식 끄고 계속, stop = 중지,
        skip = 응답 없는 파일만 건너뛰고 계속(이미 그렇게 검사 중 — 바꾸는 것 없음)."""
        if choice == "off":
            self.ocr_alert = None
            self.ocr_off = True
            if self._box is not None:
                try:
                    from .extractors.binary import OCR_OFF_KEY
                    self._box[OCR_OFF_KEY] = True
                except Exception:
                    log.warning("작업자에게 글자 인식 끔을 알리지 못함", exc_info=True)
            log.info("scan: 사용자가 글자 인식을 끄고 계속 (응답 없음 파일 %d개)", self.ocr_stall_files)
        elif choice == "stop":
            self.ocr_alert = None
            self.cancel()

    SLEEP_GAP = 30.0          # 1초마다 깨는 감시가 이만큼 넘게 건너뛰면 PC가 절전(대기·최대 절전)했던 것으로 봄

    def _watch(self, th):
        """검사 중 감시 (D-107): ① 일시 중지가 아니면 30초마다 PC 자동 절전을 늦춤 ② 절전했던 시간은 걸린 시간에서 뺌.
        (절전하면 이 감시도 함께 멈추므로, 깨어난 뒤 시계가 크게 건너뛴 만큼을 절전 시간으로 봄. 일시 중지 중이면 이미 빠지므로 더하지 않음)"""
        from .power import keep_awake_tick
        last = time.time()
        last_tick = 0.0
        while th.is_alive():
            time.sleep(1.0)
            now = time.time()
            gap = now - last
            last = now
            if gap > self.SLEEP_GAP and not self.pause_event.is_set():
                self.slept_total += gap - 1.0
                log.info("scan: PC 절전으로 %.0f초 멈췄다가 이어서 검사", gap - 1.0)
            if not self.pause_event.is_set() and now - last_tick >= 30:
                keep_awake_tick()
                last_tick = now

    def cancel(self):
        self.cancel_event.set()
        self.resume()            # 일시 중지 중이어도 바로 멈출 수 있게

    def pause(self):
        """일시 중지: 새 파일을 시작하지 않는다. 한 프로세스로 검사 중인 파일은 그 자리에서 멈추고,
        여러 작업자로 검사 중인 파일은 그 파일까지 마친 뒤 멈춘다."""
        if self.running and not self.pause_event.is_set():
            self.pause_started = time.time()
            self.flips += 1
            self.pause_event.set()
            if self._pause_ev is not None:
                self._pause_ev.value = 1

    def resume(self):
        if self.pause_event.is_set():
            now = time.time()
            self.paused_total += now - self.pause_started
            self.pause_spans.append((self.pause_started, now))
            self.pause_started = 0.0
            self.flips += 1
            self.pause_event.clear()
        if self._pause_ev is not None:
            self._pause_ev.value = 0

    @property
    def paused(self) -> bool:
        return self.pause_event.is_set()

    def _active(self, t0: float, now: float) -> float:
        """t0부터 now까지 중 일시 중지가 아니었던 시간(초). 파일별 'n초째'·'마지막 진행 n초 전'이 일시 중지 동안 늘지 않게
        (사용자 제보 2026-12-03: 일시 중지했는데 두 번째 파일 시간이 계속 늘어 멈추지 않은 것처럼 보임)."""
        if not t0:
            return 0.0
        spans = list(self.pause_spans)
        if self.pause_event.is_set() and self.pause_started:
            spans.append((self.pause_started, now))
        paused = sum(max(0.0, min(e, now) - max(s, t0)) for s, e in spans)
        return max(0.0, now - t0 - paused)

    def _wait_if_paused(self):
        if not self.pause_event.is_set():
            return
        self._held = True                           # 차례로 검사: 읽던 자리에서 기다리는 중 ('일시 중지됨', D-104)
        try:
            while self.pause_event.is_set() and not self.cancel_event.is_set():
                time.sleep(0.1)
        finally:
            self._held = False

    def _checkpoint(self) -> bool:
        """같은 프로세스에서 읽는 추출기가 자주 부른다: 일시 중지면 기다리고, 중지면 True (D-92).
        글자가 없는 동영상 화면·PDF 쪽처럼 검사 단위(Segment)가 한참 안 나와도 중지·일시 중지가 바로 듣게."""
        self._wait_if_paused()
        return self.cancel_event.is_set()

    def _elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        end = self.finished_at or time.time()
        paused_now = (time.time() - self.pause_started) if self.pause_event.is_set() else 0.0
        return max(0.0, end - self.started_at - self.paused_total - paused_now - self.slept_total)

    def _dir_error(self, e: OSError):
        reason = "접근 권한 없음" if isinstance(e, PermissionError) else (e.strerror or type(e).__name__)
        with self.lock:
            if len(self.unreadable_dirs) < 5000:
                self.unreadable_dirs.append({"path": from_extended(str(e.filename or "")), "reason": reason})
        log.info("dir_error path=%s err=%s", from_extended(str(e.filename or "")), type(e).__name__)

    def wait(self, timeout=None):
        if self.thread:
            self.thread.join(timeout)

    # ---- 파일 목록
    # 리눅스 가상 파일 시스템(실제 파일이 아님) — '/' 전체 검사 때 들어가면 느려지거나 멈출 수 있다 (D-40)
    LINUX_PSEUDO = ("/proc", "/sys", "/dev", "/run")

    def _excluded(self, name: str, full: str, attrs: Optional[int] = None) -> bool:
        """들어가지 않는 폴더인지. attrs: 이미 알아낸 폴더 속성(없으면 물어봄) — 연결 폴더는 그 폴더 자신의 속성 (D-247)."""
        if os.name != "nt" and os.path.abspath(full) in self.LINUX_PSEUDO:
            return True
        low = name.lower()
        if low in {d.lower() for d in self.options["exclude_dirs"]}:
            return True
        if name.startswith((".", "$", "~")):
            return True
        if tempfiles.is_own(full):
            return True          # 검사하면서 압축 등을 풀어 둔 우리 임시 폴더 — 목록을 만들면서 검사하므로 끼어들 수 있음 (D-198)
        if attrs is None:
            attrs = links.folder_info(full)[0]
        return bool(attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))

    def _list(self, emit=None, stop=lambda: False) -> list[str]:
        """검사할 파일 목록. emit 을 주면 찾는 대로 하나씩 넘긴다 — 목록을 만들면서 바로 검사 (D-198).
        실제로 같은 폴더에는 한 번만 들어간다 (D-247). 연결 폴더는 고른 폴더를 모두 훑은 뒤에 보고, 이미 훑은 곳으로 이어져 있으면 들어가지
        않는다 — 원래 폴더와 함께 있어도, 위 폴더로 되돌아가는 연결이 있어도 파일은 원래 경로로 한 번만 나온다.
        직접 고른 파일도 실제 위치로 견주어 한 번만 넣고, 여러 조각으로 나눈 압축은 묶음마다 하나만 넣는다 (D-254)."""
        out, seen = [], set()
        allow = allowed_ext(self.options.get("file_groups"))
        sniff = bool(self.options.get("sniff_content", True))
        sub = self.options["include_subfolders"]
        tops = set()                  # 들어간 곳의 실제 위치 (고른 폴더, 연결 폴더로 이어진 곳)
        pending = deque()             # 나중에 볼 연결 폴더: (보이는 경로, 그 자리의 실제 경로)
        ids = set()                   # 어디로 이어졌는지 모르는 채 들어간 연결 폴더의 폴더 번호

        def halted():
            return self.cancel_event.is_set() or stop()

        def push(p, real=""):
            seen.add(p)
            out.append(p)
            self.listed = len(out)
            if real:
                self._real[p] = real
            if emit:
                emit(p)

        def add(p, explicit=False, real=""):
            ext = os.path.splitext(p)[1].lower()
            base = os.path.basename(p)
            if ext in SUPPORTED_EXT and ext not in allow and not explicit:
                g = GROUP_OF_EXT.get(ext, "")
                self.skipped_by_type[g] = self.skipped_by_type.get(g, 0) + 1
                return
            if pieces.is_piece(base):
                if ".zip" not in allow and not explicit:           # 여러 조각으로 나눈 압축 (D-254)
                    self.skipped_by_type["zip"] = self.skipped_by_type.get("zip", 0) + 1
                    return
            elif ext not in SUPPORTED_EXT:
                # 모르는 확장자(.dat·.bak·확장자 없음 등): 내용으로 본 실제 형식이 검사 대상이면 넣음 (D-149 ①)
                if not sniff or base.startswith("~$") or p in seen:
                    return
                try:
                    kind = real_kind(long_path(p), ext)
                except Exception:          # 판별 실패는 건너뜀 (목록 만들기를 멈추지 않음)
                    kind = None
                if not kind or kind not in SUPPORTED_EXT or kind not in allow:
                    return
            if not base.startswith("~$") and p not in seen:
                push(p, real)

        def walked(real):
            """실제 위치가 real 인 폴더를 이미 훑었는지. 위로 올라가며 들어간 곳을 찾되, 사이에 들어가지 않는 폴더가 있으면 훑지 않은 것."""
            while tops:
                if links.key(real) in tops:
                    return True
                up = os.path.dirname(real)
                attrs, link = links.folder_info(real)
                if not sub or up == real or link or self._excluded(os.path.basename(real), real, attrs):
                    break
                real = up
            return False

        def walk(top, real, linked=False):
            """top 아래를 훑는다. real: top 의 실제 위치. linked: 연결 폴더를 따라온 것 — 파일마다 실제 위치를 남긴다."""
            def at(p):                       # top 아래의 보이는 경로 → 실제 경로
                return os.path.join(real, p[len(top):].lstrip(os.sep))
            tops.add(links.key(real))
            for root, dirs, files in os.walk(to_extended(top), onerror=self._dir_error):
                root = from_extended(root)   # 화면·결과에는 일반 경로 (읽을 때 다시 long_path 적용)
                while self.pause_event.is_set() and not halted():
                    time.sleep(0.1)          # 목록 스레드의 기다림은 '읽던 자리에서 멈춤'(_held)과 따로
                if halted():
                    return
                if self.state == "listing":
                    self.current = root
                keep = []
                for d in sorted(dirs) if sub else ():
                    full = os.path.join(root, d)
                    attrs, link = links.folder_info(full)
                    if self._excluded(d, full, attrs):
                        continue
                    if link:
                        pending.append((full, at(full)))
                    elif len(tops) == 1 or links.key(at(full)) not in tops:      # 이미 들어간 곳(따로 고른 폴더 등)은 건너뜀
                        keep.append(d)
                dirs[:] = keep
                part = pieces.find(files, root)
                for f in sorted(files):
                    p = os.path.join(root, f)
                    if part.get(f, (f,))[0] == f and not (picked and links.key(at(p)) in picked):
                        add(p, real=at(p) if linked else "")

        later = []                    # 실제 위치가 다른 이름(연결 폴더·네트워크 드라이브 등)으로 고른 폴더 — 원래 이름으로도 골랐으면 그쪽을 먼저
        memo: dict = {}
        chosen = [os.path.abspath(t) for t in self.targets]
        picked: dict = {}             # 직접 고른 파일: 실제 위치 → 고른 경로. 같은 파일을 두 길로 골랐으면 원래 경로로
        homes: dict = {}
        for t in filter(os.path.isfile, chosen):
            up, name = os.path.split(t)
            if up not in homes:
                homes[up] = links.real_dir(up)
            spot = links.key(os.path.join(homes[up], name))
            if spot not in picked or spot == links.key(t):
                picked[spot] = t
        part = pieces.find(picked.values(), "")
        firsts = {t for t in picked.values() if part.get(t, (t,))[0] == t}
        for t in chosen:
            if halted():
                break
            if os.path.isfile(t):
                if t not in firsts:
                    continue
                if os.path.splitext(t)[1].lower() in SUPPORTED_EXT:
                    add(t, explicit=True, real=links.real_place(t, memo))   # 직접 고른 파일은 형식 설정과 관계없이 검사
                elif t not in seen:
                    push(t, links.real_place(t, memo))        # 직접 고른 파일은 '지원하지 않는 형식'으로라도 결과에 남긴다
            elif os.path.isdir(t):
                real = links.real_dir(t)
                if links.key(real) != links.key(t):
                    later.append((t, real))
                elif not walked(real):
                    walk(t, real)
        for t, real in later:
            if not halted() and not walked(real):
                # 연결 폴더인 줄 모르고 골랐을 수 있으므로 실제 위치를 남긴다 (네트워크 드라이브 등은 연결 폴더가 아님, D-254)
                walk(t, real, linked=bool(links.real_place(os.path.join(t, "_"), memo)))
        while pending and not halted():
            link, spot = pending.popleft()
            real = links.real_dir(link)
            known = links.key(real) not in (links.key(spot), links.key(link))      # 어디로 이어졌는지 아는지 (파일 서버 안의 연결 폴더 등은 모름)
            again = walked(real)
            if not known and not again:
                try:
                    me = links.folder_id(link)
                except OSError as e:             # 열 수 없거나, 되돌아가는지 알 수 없는 곳 — 조용히 빠뜨리지 않고 '열지 못한 폴더'로
                    self._dir_error(e)
                    continue
                again = me in ids or me in links.ids_above(link)
                ids.add(me)
            if again:
                log.info("link_skip path=%s real=%s", link, real)
            else:
                walk(link, real, linked=known)
        return out

    # ---- 바뀌지 않은 파일 (D-60)
    def _reuse(self, p: str) -> Optional[dict]:
        """지난 결과 중 크기·수정 시각(나노초)·파일별 예외 지문이 같은 파일의 결과를 돌려준다.
        '검사 못함'·'조치 완료'는 다시 검사한다(잠김·권한 등 일시적일 수 있음)."""
        old = self._prev.get(p)
        if not old or old.get("status") in ("cannot", "removed") or "mtime_ns" not in old:
            return None
        if (old.get("partial") or {}).get("reason") in ("ocr_timeout", "ocr_off", "ocr_old", "ocr_fail"):
            return None                        # 글자 인식 응답 없음·끔은 그때뿐일 수 있어 다시 검사 (D-121)
        if any(_INNER_FAIL.search(z.get("reason", "")) for z in old.get("zip_skipped") or []):
            return None                        # 읽지 못한 안의 파일이 있던 압축·메일도 그때뿐일 수 있음 (D-221)
        if old.get("pieces") or any(pieces.beside(p)):
            return None                        # 함께 읽는 다른 조각이 바뀌었을 수 있음 (D-254)
        try:
            st = os.stat(long_path(p))
        except OSError:
            return None
        if old.get("size") != st.st_size or old.get("mtime_ns") != st.st_mtime_ns:
            return None
        old = self._answered(old)
        if old is None:
            return None
        res = dict(old)                        # 얕은 복사: 검출은 바뀌지 않는 객체라 함께 써도 됨 (D-79)
        for k in ("index", "rescanned", *(() if self.keep_marks else ("plan", "end"))):
            res.pop(k, None)
        res["reused"] = True
        res["elapsed"] = 0.0
        return res

    def _answered(self, old: dict) -> Optional[dict]:
        """지난 결과에 그 뒤 바뀐 답을 맞춘 것 (D-257). 파일을 다시 검사해야 알 수 있으면 None:
        파일째 뺀 것이 걸려 있거나, 상세 상한에 걸려 줄로 적지 않은 검출이 있을 때."""
        exc = self.options.get("_exceptions") or {}
        if old.get("exc_sig") == exc_sig(exc, old["size"]):
            return old
        if old["status"] == "excepted" or of_size(exc, old["size"]).get("files") or not all_listed(old):
            return None
        try:
            return reapply(old, exc, _Sha(long_path(old["path"]), exc.get("key", "")).get,
                           int(self.options.get("pii_file_min_rows", 10)))[0]
        except OSError:
            return None

    def _gap_group(self, p: str):
        """글자 인식 응답 없음·끔이 났던 zip·PDF가 그 뒤 바뀌지 않았으면 묶음별 보관본으로 계획을 만든다 (D-137).
        돌려주는 값: (묶음 설정 목록, {번호: 보관한 멀쩡한 묶음 결과}) 또는 None (전체를 다시 검사)."""
        from .partscan import gap_plan
        old = self._prev.get(p)
        if not old or not old.get("zparts") or old.get("status") in ("cannot", "removed"):
            return None
        try:
            st = os.stat(long_path(p))
        except OSError:
            return None
        if old.get("size") != st.st_size or old.get("mtime_ns") != st.st_mtime_ns:
            return None
        return gap_plan(self._answered(old))

    # ---- 실행
    def _load_previous(self):
        """지난 결과(dict 또는 그것을 돌려주는 함수 — 보관본은 크면 읽는 데 수 초라 검사 스레드에서 읽음)."""
        prev, self._previous = getattr(self, "_previous", None), None
        try:
            prev = prev(self.fingerprint) if callable(prev) else prev
        except Exception:
            log.exception("지난 결과를 읽지 못함")
            prev = None
        if prev and prev.get("fingerprint") == self.fingerprint:
            self._prev = {f["path"]: f for f in prev.get("files") or [] if isinstance(f, dict) and f.get("path")}
            self._prev_partials = {p: v for p, v in (prev.get("partials") or {}).items() if isinstance(v, dict) and v.get("ck")}

    def _partial_for(self, p: str):
        """지난번 읽다 멈춘 큰 파일이고 그 뒤 바뀌지 않았으면 그 자리(결과·위치) (D-109)."""
        pp = self._prev_partials.get(p)
        if not pp:
            return None
        try:
            st = os.stat(long_path(p))
        except OSError:
            return None
        if pp.get("size") != st.st_size or pp.get("mtime_ns") != st.st_mtime_ns:
            return None
        exc = self.options.get("_exceptions") or {}
        if pp.get("exc_sig") != exc_sig(exc, st.st_size):          # 그 뒤 답이 바뀜: 이미 읽은 줄에 걸리면 처음부터 (D-257)
            r = pp.get("res") or {}
            try:
                if r.get("truncated") or not unchanged(r.get("findings") or [], exc, st.st_size,
                                                       _Sha(long_path(p), exc.get("key", "")).get):
                    return None
            except OSError:
                return None
        return pp

    def _run(self, on_progress, on_done, on_error):
        self.started_at = time.time()
        last_tick = 0.0
        lister = None
        try:
            self.state = "listing"
            self._load_previous()
            if callable(self.compare_base):           # 보관본에서 읽는 비교 기준 — 검사 스레드에서 (D-127 N-2)
                try:
                    self.compare_base = self.compare_base()
                except Exception:
                    log.exception("지난 검사 비교 기준을 읽지 못함")
                    self.compare_base = None
            if self.keep_marks:
                gone = [f for f in self._prev.values() if f.get("status") == "removed" and not os.path.exists(long_path(f["path"]))]
                with self.lock:
                    self.files = [dict(f, index=i) for i, f in enumerate(gone)]
                    self.carried = len(gone)
            feed = self._feed = _Feed()
            lister = threading.Thread(target=feed.run, args=(self,), daemon=True, name="pi-scan-list")
            lister.start()
            # 파일 세 개를 찾으면 바로 검사를 시작 — 드라이브 전체의 목록을 다 만들 때까지 기다리지 않음 (D-198)
            while not feed.done and feed.count < 3 and not self.cancel_event.is_set():
                feed.found.wait(0.1)
                feed.found.clear()
            self.state = "scanning"
            workers = resolve_workers(self.options.get("workers"))
            opts = self.options

            def tick(force=False):
                nonlocal last_tick
                now = time.time()
                if on_progress and (force or now - last_tick >= 0.2):
                    last_tick = now
                    on_progress(self.progress())

            # 파일이 1~2개라도 나눠 검사할 수 있는 큰 파일이 있으면 병렬로 (D-77·D-78). 금방 끝나는 작은 표·글은 작업자를 띄우지 않음 (D-212)
            from .partscan import needs_workers, splittable
            if self.cancel_event.is_set():
                pass                       # 목록을 시작하자마자 중지 — 작업자를 띄우지 않음 (D-199)
            elif workers <= 1 or (feed.done and feed.count <= 2 and not any(needs_workers(p) for p in feed.peek())):
                # 파일 하나를 오래 읽는 동안에도 경과 시간·진행 정도가 바뀌도록 1초마다 알린다
                # (사용자 제보 2026-12-02: 250MB 동영상 하나를 검사하는 동안 '경과 0초'에 멈춰 보임, D-91)
                beat_stop = threading.Event()

                def beat():
                    while not beat_stop.wait(1.0):
                        tick(True)
                hb = threading.Thread(target=beat, daemon=True)
                hb.start()
                try:
                    while True:
                        p = self._take(feed)
                        if p is None:
                            if not feed.active() or self.cancel_event.is_set():
                                break
                            tick()
                            time.sleep(0.05)
                            continue
                        while self.paused and not self.cancel_event.is_set():
                            tick()
                            time.sleep(0.1)
                        if self.cancel_event.is_set():
                            break
                        self.current, self.current_since, self.in_progress = p, time.time(), 1
                        self.detail = {"at": time.time()}
                        tick()
                        self._reading = True
                        try:
                            res = self._reuse(p) or scan_file(p, dict(opts, _sub_progress=self.detail, _checkpoint=self._checkpoint,
                                                                      _ocr_off_fn=lambda: self.ocr_off,
                                                                      _ocr_threads=workers, _resumable=True,
                                                                      _resume_local=self.partials, _resume=self._partial_for(p)),
                                                              control=self)
                        finally:
                            self._reading = False
                        if res.get("cancelled"):
                            break                    # 중지로 끝까지 읽지 못한 파일은 결과에 넣지 않음 (D-92)
                        self._add(res)
                        self.detail = {}
                        tick()
                finally:
                    beat_stop.set()
            else:
                # Windows와 같은 spawn 방식으로 통일 (fork는 스레드와 함께 쓰면 교착 위험)
                ctx = multiprocessing.get_context("spawn")
                # 작업자가 파일 안 진행 정도를 알려 줄 공유 사전 (파일별 진행 막대, D-97). 못 만들면 막대 없이 검사.
                try:
                    mgr = ctx.Manager()
                    box = mgr.dict()
                    box_bytes = bytes(ForkingPickler.dumps(box))
                    self._box = box
                except Exception:
                    log.warning("진행 공유 사전을 만들지 못함", exc_info=True)
                    mgr = box = box_bytes = None
                try:
                    # 잠금 없는 공유 값: Event 는 작업자가 확인하는 순간 [중지]로 끝내지면 잠금이 남아 주 프로세스가 멈춤
                    pause_ev = ctx.RawValue("b", int(self.pause_event.is_set() and not self.cancel_event.is_set()))
                    self._pause_ev = pause_ev
                except Exception:
                    pause_ev = None
                keys: dict = {}                    # 작업 → 공유 사전 열쇠
                key_seq = itertools.count()
                try:
                    self._parallel(ctx, feed, workers, opts, splittable, tick, box, keys, key_seq, box_bytes, pause_ev)
                finally:
                    self._pause_ev = None
                    self._pending_count = 0
                    if mgr is not None:
                        try:
                            mgr.shutdown()
                        except Exception:
                            pass
                    self.cur_files = []
            lister.join()                        # 중지하면 지금 읽는 폴더까지만 보고 끝남
            if feed.error is not None and not self.cancel_event.is_set():
                raise feed.error                 # 목록을 만들다 난 오류 — 그때까지 찾은 파일은 검사하고 알림
            try:
                self.apply_answers(during_scan=True)
            except Exception:                # 다 읽은 결과를 버리지 않는다. 답은 기록에 있어 다음 검사에서 맞춰진다 (D-259)
                log.exception("검사하는 동안 한 답을 결과에 맞추지 못함")
            self.state = "cancelled" if self.cancel_event.is_set() else "done"
        except Exception as e:
            log.exception("검사 오류")
            self.state = "done" if lister is None else "cancelled"     # 일부만 검사한 결과를 '검사 완료'로 보이지 않게 (D-199)
            if on_error:
                on_error({"message": f"검사 중 오류가 발생했습니다 ({type(e).__name__})"})
        finally:
            if lister is not None and lister.is_alive():      # 검사 쪽 오류로 먼저 끝남 — 다음 검사와 섞이지 않게 목록도 끝냄
                feed.stop = True
                lister.join()
            tempfiles.retry_left()
            self._prev = {}
            self.total = self.listed
            self._feed = None
            self.finished_at = time.time()
            if on_progress:
                on_progress(self.progress())
            if on_done:
                on_done(self.summary())

    def _take(self, feed):
        """다음에 검사할 파일 (없으면 None). 압축·이미지·동영상 차례가 오면 남은 시간 어림의 기준을 새로 잡는다."""
        p, turn = feed.pop()
        if p is not None:
            for t in [t for t in self._late_mark if t > turn]:
                del self._late_mark[t]               # 목록에서 앞 차례 파일이 뒤늦게 더 나옴
            if turn and turn not in self._late_mark:
                self._late_mark[turn] = (self._elapsed(), self._late_done[turn])
        return p

    def _parallel(self, ctx, feed, workers, opts, splittable, tick, box, keys, key_seq, box_bytes=None, pause_ev=None):
        """여러 작업자 검사 (run에서 분리, D-97)."""
        pids: set = set()                  # 이번 검사에서 띄운 작업자 — 끝난 뒤 그들의 임시 폴더만 정리 (D-123 ④)
        try:
            self._serve(ctx, feed, workers, opts, splittable, tick, box, keys, key_seq, box_bytes, pause_ev, pids)
        finally:
            cleanup_after_kill(pids, self.started_at)

    def _serve(self, ctx, feed, workers, opts, splittable, tick, box, keys, key_seq, box_bytes, pause_ev, pids):
        if box is not None and box_bytes is None:
            try:
                box_bytes = bytes(ForkingPickler.dumps(box))
            except Exception:
                box = box_bytes = None
        with ProcessPoolExecutor(max_workers=workers, initializer=_worker_init, initargs=(box_bytes, pause_ev), mp_context=ctx) as ex:
            remaining = deque()            # 되돌린 파일과 큰 zip의 부분: (묶음 번호, 부분 번호) — 새 파일(feed)보다 먼저
            pending: dict = {}             # 작업자에게 맡긴 파일·부분
            groups: dict = {}              # 나눠 검사 중인 큰 파일 (D-77·D-78)
            gid_seq = itertools.count()
            killed = False
            box_warned = False

            def path_of(job):
                return groups[job[0]]["path"] if isinstance(job, tuple) else job

            def submit(job):
                k = keys[job] = f"j{next(key_seq)}"
                o = dict(opts, _progress_key=k) if box is not None else opts
                if self.ocr_off:
                    o = dict(o, _ocr_off=True)
                path = path_of(job)
                try:
                    o = dict(o, _exceptions=answers_for(opts["_exceptions"], os.path.getsize(long_path(path))))
                except OSError:
                    pass                                 # 작업자가 까닭을 결과에 적음
                if not isinstance(job, tuple):
                    partial = self._partial_for(job)
                    if box is not None or partial is not None:
                        o = dict(o, _resumable=bool(box is not None), _resume=partial)   # 큰 파일 안에서 이어서 (D-109)
                if isinstance(job, tuple):
                    g = groups[job[0]]
                    return ex.submit(scan_file, path, dict(o, **g["members"][job[1]]))
                return ex.submit(scan_file, job, o)

            snap_box = {"at": 0.0, "d": {}}

            def live_files(now):
                """지금 검사 중인 파일별 진행 (파일 하나를 나눠 검사하면 부분들을 합쳐 하나로)."""
                if box is not None and now - snap_box["at"] >= 0.5:
                    snap_box["at"] = now
                    try:
                        snap_box["d"] = box.copy()
                    except Exception:
                        snap_box["d"] = {}
                d = snap_box["d"]
                for job in list(pending.values()):        # 작업자가 알려 준 '멈춘 자리' (이어서 검사, D-109)
                    if not isinstance(job, tuple):
                        v = d.get("ck:" + keys.get(job, ""))
                        if v:
                            self.partials[job] = v
                # 작업자 묶음은 다음 작업 몇 개를 미리 '실행 중'으로 대기열에 넣어 둠 → 진행을 알려 온 작업이
                # 작업자 수만큼이면 나머지는 아직 시작 전(대기 중). 알려 오지 않은 작업은 먼저 맡긴 것부터 빈 작업자 몫으로 봄
                # (사용자 제보 2026-12-02: 시작도 안 한 파일이 '멈추는 중'으로 계속 남음, D-117)
                live_jobs = [(f, t0, pending[f]) for f, t0 in started.items() if f in pending]
                reported = {f for f, _, job in live_jobs if d.get(keys.get(job))}
                free = max(0, workers - len(reported))
                silent = sorted((f for f, _, _ in live_jobs if f not in reported),
                                key=lambda f: int(keys.get(pending[f], "j0")[1:] or 0))
                queued = set(silent[free:])
                by_path: dict = {}
                for fut, t0, job in live_jobs:
                    p = path_of(job)
                    e = by_path.setdefault(p, {"t0": t0, "recs": [], "job": job, "queued": True})
                    e["t0"] = min(e["t0"], t0)
                    if fut not in queued:
                        e["queued"] = False
                    r = d.get(keys.get(job))
                    if r:
                        e["recs"].append(r)
                out = []
                for p, e in sorted(by_path.items(), key=lambda kv: kv[1]["t0"]):
                    at = max([r.get("at", 0) for r in e["recs"]] + [e["t0"]])
                    job = e["job"]
                    if isinstance(job, tuple) and job[0] in groups:
                        g = groups[job[0]]
                        n = len(g["members"])
                        fin = len(g["results"])
                        frac = (fin + sum((r.get("frac") or 0) for r in e["recs"])) / n
                        text = f"{n}부분으로 나눠 검사 · {fin}부분 끝남"
                        t0 = g["t0"]
                    else:
                        r = e["recs"][0] if e["recs"] else {}
                        frac, text, t0 = r.get("frac"), r.get("text", ""), e["t0"]
                    where = " · ".join(r.get("where", "") for r in e["recs"] if r.get("where"))
                    held = bool(e["recs"]) and all(r.get("paused") for r in e["recs"])   # 작업자가 일시 중지로 기다리는 중
                    if e["queued"]:
                        held = True                                       # 시작 전이라 멈출 것도 없음
                    out.append({"path": p, "frac": frac, "text": text, "where": where, "since": t0, "at": at, "held": held,
                                "queued": e["queued"]})
                return out

            def part_done(job, res):
                g = groups[job[0]]
                g["results"][job[1]] = res
                if len(g["results"]) == len(g["members"]):
                    del groups[job[0]]
                    from .partscan import finish_group
                    self._add(finish_group(g, opts, time.time() - g["t0"]))
            started: dict = {}             # 작업자가 실제로 검사를 시작한 시각
            # 한꺼번에 다 넣지 않고 작업자 수의 2배만 유지 → 중지·일시 중지가 빠르고 메모리 절약
            queue_limit = workers * 2
            sent_pause = False
            while (pending or remaining or feed.active()) and not (self.cancel_event.is_set() and not pending):
                pids.update(getattr(ex, "_processes", None) or ())
                want = bool(self.paused) and not self.cancel_event.is_set()
                if pause_ev is not None:
                    pause_ev.value = int(want)
                if box is not None and want != sent_pause:
                    try:
                        box[PAUSE_KEY] = want            # 작업자에게 일시 중지·계속 알림 → 읽던 자리에서 기다림 (D-104)
                        sent_pause = want
                    except Exception:
                        pass
                if self.cancel_event.is_set() or self.paused:
                    # 아직 시작 전인 작업은 되돌려 둔다 (일시 중지면 재개 때 다시 맡김)
                    for fut in list(pending):
                        if fut.cancel():
                            back = pending.pop(fut)
                            keys.pop(back, None)
                            if not self.cancel_event.is_set():
                                remaining.appendleft(back)
                    self._pending_count = len(pending)
                    if self.cancel_event.is_set() and pending and not killed:
                        # 중지: 검사 중인 작업자를 끝까지 기다리지 않고 바로 끝낸다 (큰 동영상 등, D-92)
                        killed = True
                        for proc in list(getattr(ex, "_processes", {}).values()):
                            try:
                                proc.terminate()
                            except Exception:
                                pass
                else:
                    while len(pending) < queue_limit:
                        job = remaining.popleft() if remaining else self._take(feed)
                        if job is None:
                            break
                        if not isinstance(job, tuple):
                            again = self._reuse(job)
                            if again:
                                self._add(again)
                                continue
                            gap = None if self._partial_for(job) else self._gap_group(job)
                            if gap is not None:             # 글자 인식 응답 없음이 난 묶음만 다시 검사 (D-137)
                                from .partscan import finish_group
                                members, pre = gap
                                gid = next(gid_seq)
                                groups[gid] = {"path": job, "members": members, "results": dict(pre), "t0": time.time()}
                                todo = [i for i in range(len(members)) if i not in pre]
                                log.info("gap rescan path=%s parts=%d redo=%d", job, len(members), len(todo))
                                if not todo:
                                    del groups[gid]
                                    self._add(finish_group({"members": members, "results": pre}, opts, 0.0))
                                    continue
                                jobs = [(gid, i) for i in todo]
                                remaining.extendleft(reversed(jobs[1:]))
                                job = jobs[0]
                            elif splittable(job) and not self._partial_for(job):   # 지난번 멈춘 자리가 있으면 나누지 않고 이어서
                                from .partscan import plan
                                members = plan(job, opts, workers)
                                if members:
                                    gid = next(gid_seq)
                                    groups[gid] = {"path": job, "members": members, "results": {},
                                                   "t0": time.time()}
                                    log.info("split path=%s parts=%d", job, len(members))
                                    jobs = [(gid, i) for i in range(len(members))]
                                    remaining.extendleft(reversed(jobs[1:]))
                                    job = jobs[0]
                        pending[submit(job)] = job
                    self._pending_count = len(pending)
                if not pending:
                    # 진행 중인 파일이 없고 일시 중지 상태 → 재개(또는 중지)까지 기다린다
                    tick()
                    if self.paused:
                        time.sleep(0.1)
                    else:
                        feed.found.wait(0.05)      # 목록을 만드는 중 — 다음 파일을 찾을 때까지
                        feed.found.clear()
                    continue
                done, _ = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                # 화면의 '현재'는 끝난 파일이 아니라 지금 가장 오래 검사 중인 파일 (전에는 마지막으로 끝난 파일이
                # 남아, 금방 끝난 DRM 파일이 오래 걸리는 것처럼 보였음)
                now = time.time()
                for fut in pending:
                    if fut not in started and fut.running():
                        started[fut] = now
                ran_since = {}
                for fut in done:
                    ran_since[fut] = started.pop(fut, None)
                live = [(t0, path_of(pending[f])) for f, t0 in started.items() if f in pending and f not in done]
                self.in_progress = len({p for _, p in live})
                if live:
                    self.current_since, self.current = min(live)
                for fut in done:
                    job = pending.pop(fut)
                    k = keys.pop(job, None)
                    if box is not None and k in snap_box["d"]:
                        try:
                            del box[k]       # 1초 넘게 걸려 알림을 남긴 파일만 지움 (작은 파일은 남기지 않음)
                        except Exception:
                            pass
                    t_run = ran_since.get(fut)
                    if box is not None and k and (("ck:" + k) in snap_box["d"] or (t_run and time.time() - t_run >= 9)):
                        try:
                            box.pop("ck:" + k, None)          # 10초 넘게 걸린 파일만 '멈춘 자리'를 남기므로 그때만 지움
                        except Exception:
                            pass
                    p = path_of(job)
                    try:
                        res = fut.result()
                    except Exception as e:  # 작업자 프로세스 비정상 종료 등
                        if self.cancel_event.is_set():
                            continue             # 중지로 끝낸 작업은 결과에 넣지 않음 (D-92)
                        res = _finish({"path": p, "name": os.path.basename(p), "ext": "", "format": "",
                                           "size": 0, "status": "cannot", "message": f"검사 중 오류 ({type(e).__name__})",
                                           "counts": {}, "grade_counts": {"sure": 0, "likely": 0, "suspect": 0},
                                           "findings": [], "truncated": False, "record_combos": 0,
                                           "is_pii_file": False, "masked_count": 0, "sensitive": [],
                                           "max_risk": "", "a_count": 0, "protected": False, **_stat_mark(p)}, time.time())
                    if isinstance(res, dict):
                        box_err = res.pop("_box_err", None)
                        if box_err and not box_warned:
                            box_warned = True
                            log.warning("scan: 작업자 진행 공유 사전 연결 실패 (%s) — 세부 진행 표시 없이 계속 검사", box_err)
                        if res.get("_requeue"):
                            if not self.cancel_event.is_set():
                                remaining.appendleft(job)
                            continue
                    if isinstance(job, tuple):
                        part_done(job, res)
                    else:
                        self._add(res)
                self._pending_count = len(pending)
                # 파일별 진행은 끝난 작업을 반영한 뒤에 (전에는 나눠 검사하는 큰 파일의 한 부분이 끝나는 순간
                # 그 부분 진행은 빠지고 '끝난 부분 수'엔 아직 안 들어가 막대가 잠깐 내려갔다 올라왔음, D-114)
                self.cur_files = live_files(time.time())
                tick()
            pids.update(getattr(ex, "_processes", None) or ())

    def _add(self, res: dict):
        self.partials.pop(res.get("path"), None)   # 끝까지 읽은 파일 — 멈춘 자리는 필요 없음
        if res.get("ocr_timeouts") and not res.get("reused"):
            # 보안 프로그램이 글자 인식을 모두 멈추면 파일마다 2분씩 헛돎 → 여러 파일에서 이어지면 알림 (D-121)
            self.ocr_stall_files += 1
            if self.ocr_stall_files >= self.OCR_STALL_FILES and not self.ocr_off and not self.cancel_event.is_set():
                if self.ocr_alert is None:
                    log.warning("scan: 글자 인식 응답 없음이 파일 %d개에서 이어짐 — 알림", self.ocr_stall_files)
                self.ocr_alert = {"files": self.ocr_stall_files}
        compact_file(res)                      # 검출을 작게 보관 (D-79)
        res.pop("real_path", None)             # 지난 결과를 다시 쓴 것이면 그때의 값
        if res["path"] in self._real:          # 연결 폴더로 이어진 곳에서 찾은 파일 (D-247)
            res["real_path"] = self._real[res["path"]]
        with self.lock:
            res["index"] = len(self.files)
            self.files.append(res)
            self._gen += 1
            ext = os.path.splitext(res["path"])[1].lower()
            if ext in _MEDIA_EXT or ext in ARCHIVE_EXT:
                self._late_done[2 if ext in _MEDIA_EXT else 1] += 1
        log.info("scan path=%s status=%s elapsed=%.3f err=%s%s", res["path"], res["status"], res.get("elapsed", 0),
                 res.get("error_type", ""), " reused" if res.get("reused") else "")

    # ------------------------------------------------------------ 조회
    def progress(self) -> dict:
        flips = self.flips                         # 상태보다 먼저 읽는다: 그 사이 바뀌면 옛 소식으로 보고 버리게
        with self.lock:
            done = len(self.files) - self.carried
            found = sum(f["total"] for f in self.files)
        state = "paused" if (self.pause_event.is_set() and self.running) else self.state
        cur_secs = round(self._active(self.current_since, time.time())) if self.current_since and state in ("scanning", "paused") else 0
        active = state in ("scanning", "paused")
        d = getattr(self, "detail", None) or {}
        detail = d.get("text", "") if active else ""
        now = time.time()
        feed = getattr(self, "_feed", None)
        listing = feed is not None and not feed.done
        total = self.listed if feed is not None else self.total
        files = []
        if active:
            src = getattr(self, "cur_files", None)
            if src is None and self.current and d:
                src = [{"path": self.current, "frac": d.get("frac"), "text": d.get("text", ""), "where": d.get("where", ""),
                        "since": self.current_since, "at": d.get("at", self.current_since)}]
            for e in (src or [])[:8]:              # 작업자 수(최대 8)만큼 — 전에는 4개만 보여 줄이 밀려 올라갔음
                files.append({"name": os.path.basename(e["path"]), "frac": e.get("frac"), "text": e.get("text", ""),
                              "where": e.get("where", ""), "path": e["path"],
                              # 일시 중지 때 이 파일이 이미 읽던 자리에서 멈췄는지 (여러 작업자: 작업자가 알려 줌, 차례로: 검사기)
                              "held": bool(e["held"]) if "held" in e else bool(self._held),
                              "queued": bool(e.get("queued")),             # 작업자 대기열에 있음(아직 시작 전, D-117)
                              "secs": round(self._active(e.get("since") or now, now)),
                              "ago": round(self._active(e.get("at") or now, now))})
        # 일시 중지를 눌렀지만 아직 읽던 자리에서 멈추지 않은 파일 수 → 화면 '멈추는 중' (0이면 '일시 중지됨', D-104)
        settling = 0
        if state == "paused":
            if getattr(self, "cur_files", None) is not None:
                settling = sum(1 for e in self.cur_files if not e.get("held"))
                if not settling and not self.cur_files and self._pending_count > 0:
                    settling = min(max(1, resolve_workers(self.options.get("workers"))), self._pending_count)
            elif self._pending_count > 0:
                settling = min(max(1, resolve_workers(self.options.get("workers"))), self._pending_count)
            else:
                settling = 1 if self._reading and not self._held else 0
        return {"state": state, "flips": flips, "current": self.current, "current_secs": cur_secs, "in_progress": self.in_progress,
                "pause_settling": settling,
                "ocr_alert": self.ocr_alert if active else None,      # 글자 인식 응답 없음이 이어져 묻는 중 (D-121)
                "ocr_off": self.ocr_off,
                "current_detail": detail,                     # 파일 안 진행 정도 (예: 동영상 '화면 00:12:34 / 01:05:00', D-91)
                "current_files": files,                       # 파일별 진행 막대 (최대 4개, D-97): 이름·0~1·설명·경과·마지막 진행 n초 전
                "done": done, "total": total,
                "listing": listing,                           # 아직 파일을 찾는 중 → 전체 개수가 늘어남 (D-198)
                "eta": self._eta(feed, done, total),
                "listed": self.listed, "findings": found, "unreadable_dirs": len(self.unreadable_dirs),
                "elapsed": round(self._elapsed(), 1)}

    def _eta(self, feed, done: int, total: int):
        """남은 시간 어림(초) 또는 None. 문서를 먼저 검사하므로 이미지·동영상이 남아 있는 동안은 문서 속도로 어림하지 않는다."""
        if feed is None or not feed.done or not done or total <= done:
            return None
        last = 2 if feed.media else 1 if feed.arch else 0         # 맨 뒤 차례 — 거기 이르기 전에는 앞 차례 속도로 어림하지 않음
        if not last:
            return round(self._elapsed() / done * (total - done), 1)
        if last not in self._late_mark:
            return None
        t0, d0 = self._late_mark[last]
        many, ended = (feed.media if last == 2 else feed.arch), self._late_done[last]
        n = ended - d0                               # 문서가 아니라 그 차례에서 실제로 끝난 수로 (D-199)
        if n < min(5, max(1, many // 2)):
            return None
        return round((self._elapsed() - t0) / n * max(0, many - ended), 1)

    def summary(self) -> dict:
        with self.lock:
            files = list(self.files)
        by_type: dict[str, int] = {}
        by_cat: dict[str, int] = {}
        by_grade = {"sure": 0, "likely": 0, "suspect": 0}
        for f in files:
            for t, n in f["counts"].items():
                by_type[t] = by_type.get(t, 0) + n
            for g, n in f["grade_counts"].items():
                by_grade[g] += n
        from .detectors import TYPE_MAP
        for t, n in by_type.items():
            c = TYPE_MAP[t].category
            by_cat[c] = by_cat.get(c, 0) + n
        types = [{"id": t, "name": TYPE_NAMES[t], "count": n, "category": TYPE_MAP[t].category}
                 for t, n in sorted(by_type.items(), key=lambda kv: (-kv[1], TYPE_MAP[kv[0]].rank))]
        return {
            "state": self.state, "targets": self.targets,
            "options": {k: v for k, v in self.options.items() if not k.startswith("_")},
            "files_total": len(files),
            "files_detected": sum(1 for f in files if f["status"] == "detected"),
            "files_need_check": sum(1 for f in files if f["status"] == "need_check"),
            "files_skipped": sum(1 for f in files if f["status"] == "cannot"),
            "files_clean": sum(1 for f in files if f["status"] == "clean"),
            "findings_total": sum(by_type.values()),
            "by_type": types, "by_category": by_cat, "by_grade": by_grade,
            "a_total": by_cat.get("A", 0),
            "rrn_total": by_type.get("rrn", 0),
            "ab_total": by_cat.get("A", 0) + by_cat.get("B", 0),
            "masked_total": sum(f["masked_count"] for f in files),
            "dropped_by_reason": dict(sum((Counter(f.get("dropped") or {}) for f in files), Counter()).most_common()),   # 뺀 후보 사유별 (D-157)
            "sensitive_files": sum(1 for f in files if f["sensitive"]),
            "sensitive_tags": sorted({t for f in files for t in f["sensitive"]}),
            "pii_files": sum(1 for f in files if f["is_pii_file"]),
            "truncated_files": sum(1 for f in files if f["truncated"]),
            "files_protected": sum(1 for f in files if f.get("protected")),
            "files_vault": sum(1 for f in files if f.get("vault")),                 # 그중 PI-Scan 암호화 보관본 (U-1)
            "files_video": sum(1 for f in files if f.get("video")),
            "files_excepted": sum(1 for f in files if f["status"] == "excepted"),
            "files_removed": sum(1 for f in files if f["status"] == "removed"),
            "fp_total": sum(f.get("fp_count", 0) for f in files),
            "ok_total": sum(f.get("ok_count", 0) for f in files),            # 사람 검토 '개인정보 맞음' (D-84)
            "distinct_values": len(self._value_index()),
            "findings_recorded": sum(1 for f in files for x in f["findings"] if not x.get("fp")),
            "skipped_by_type": [{"group": g, "name": GROUP_NAME.get(g, g), "count": n}
                                for g, n in sorted(self.skipped_by_type.items(), key=lambda kv: -kv[1])],
            "skipped_by_type_total": sum(self.skipped_by_type.values()),
            "unreadable_dirs": list(self.unreadable_dirs[:200]),
            "unreadable_dirs_total": len(self.unreadable_dirs),
            "started_at": self.started_at, "finished_at": self.finished_at,
            "elapsed": round(self._elapsed(), 2),
            "slept": round(self.slept_total),
            "files_reused": sum(1 for f in files if f.get("reused")),
            "files_partial": sum(1 for f in files if f.get("partial")),      # 일부만 검사한 파일 (동영상 글자 인식 상한, D-116)
            "files_linked": sum(1 for f in files if f.get("real_path")),     # 연결 폴더로 이어진 곳에서 찾은 파일 (D-247)
            "restored_at": self.restored_at,
            "compare": self.compare(files) if isinstance(getattr(self, "compare_base", None), dict) else None,   # 지난 검사와 비교 (3차 검토 ②)
        }

    def compare(self, files: list):
        """지난 검사와 비교 (3차 검토 ②). 경로 기준 — 이름이 바뀐 파일은 '없어짐 + 새로 생김'으로 센다.
        새로 생김: 이번에 개인정보(검출·확인 필요)인데 지난번엔 없던 파일이거나 개인정보가 아니었던 파일.
        없어짐: 지난번 개인정보였는데 지금 파일이 없거나(지움·옮김) 검사해 보니 개인정보가 없는 파일.
        이번에 '검사 못함'은 없어짐으로 세지 않고 따로(cannot_now). 파일은 있는데 이번 검사에 들지 않은 것(형식·제외 폴더
        설정 등)은 비교하지 않음. 두 검사 범위가 겹치는 곳만 비교: 새로 생김은 지난 검사 범위 안, 없어짐은 이번 검사 범위
        안(하위 폴더 포함 여부까지). 겹치는 범위가 없으면 None (D-127 N-2). 경로·상태만 쓰고 원문은 쓰지 않음."""
        norm = lambda p: os.path.normcase(os.path.abspath(p))   # noqa: E731
        base = self.compare_base or {}
        prev = {norm(p): st for p, st in (base.get("files") or {}).items()}
        if not prev:
            return None

        def scope(raw_targets, sub):
            ts = [norm(t).rstrip(os.sep) for t in raw_targets]

            def inside(p):
                for t in ts:
                    if p == t or (p.startswith(t + os.sep) and (sub or os.path.dirname(p).rstrip(os.sep) == t)):
                        return True
                return False
            return inside
        inside_cur = scope(self.targets, self.options.get("include_subfolders", True))
        prev_targets = base.get("targets")
        inside_prev = scope(prev_targets, base.get("include_subfolders", True)) if prev_targets else (lambda p: True)
        cur = {norm(f["path"]): f for f in files}
        if prev_targets and not any(inside_prev(k) for k in cur) and not any(inside_cur(k) for k in prev):
            return None                                    # 전혀 다른 곳을 검사함 — 비교할 것이 없음
        pii = ("detected", "need_check")
        new = [f["path"] for k, f in cur.items() if f["status"] in pii and inside_prev(k) and prev.get(k) not in pii]
        gone, cannot_now = [], []
        for k, st in prev.items():
            if st not in pii or not inside_cur(k):
                continue
            f = cur.get(k)
            if f is None:
                if not os.path.exists(long_path(k)):
                    gone.append(k)                    # 지웠거나 옮김
            elif f["status"] == "clean":
                gone.append(f["path"])
            elif f["status"] == "cannot":
                cannot_now.append(f["path"])
        return {"base_at": base.get("at") or 0, "new_files": sorted(new), "gone_files": sorted(gone),
                "cannot_now": sorted(cannot_now)}

    # ------------------------------------------------------------ 지난 결과 보관 (D-59)
    def snapshot(self) -> dict:
        """보관할 결과. 원래 값은 결과에 처음부터 없고, 비밀키가 든 _exceptions는 넣지 않는다.
        파일 결과는 추가·통째 교체만 하고 고치지 않으므로 목록만 복사해 두면 잠금 밖에서 써도 된다 (D-79)."""
        with self.lock:
            files = list(self.files)
        st = "paused" if (self.state == "scanning" and self.pause_event.is_set()) else self.state
        return {"state": st, "targets": list(self.targets), "fingerprint": self.fingerprint,
                "options": {k: v for k, v in self.options.items() if not k.startswith("_")},
                "files": files, "skipped_by_type": dict(self.skipped_by_type),
                "partials": {p: v for p, v in list(self.partials.items()) if st in ("scanning", "paused", "cancelled")},
                "unreadable_dirs": list(self.unreadable_dirs), "started_at": self.started_at,
                "finished_at": self.finished_at, "elapsed": round(self._elapsed(), 2)}

    def clear(self):
        """열려 있는 결과를 비운다 ([지난 결과 지우기]). 검사한 파일과 답 기록은 건드리지 않는다."""
        if self.running:
            raise RuntimeError("검사 중에는 결과를 지울 수 없습니다")
        self._reset()
        self._gen += 1

    def restore(self, data: dict):
        """보관해 둔 결과를 연다. 이후 조치·오탐·[검출 값 보기]는 지금 결과처럼 동작한다(파일이 바뀌었으면 값 보기 거부)."""
        if self.running:
            raise RuntimeError("검사 중에는 지난 결과를 열 수 없습니다")
        self._reset()
        self.options = normalize(data.get("options") or {})
        self.options["_exceptions"] = _load_exceptions()
        self.fingerprint = data.get("fingerprint", "")
        self.targets = list(data.get("targets") or [])
        files = [compact_file(f) for f in data.get("files") or [] if isinstance(f, dict) and f.get("path")]
        for i, f in enumerate(files):
            f["index"] = i
        self.files = files
        self.total = self.listed = len(files)
        self.skipped_by_type = dict(data.get("skipped_by_type") or {})
        self.unreadable_dirs = list(data.get("unreadable_dirs") or [])
        self.finished_at = float(data.get("finished_at") or data.get("saved_at") or time.time())
        self.started_at = self.finished_at - float(data.get("elapsed") or 0)
        st = data.get("state")
        # 검사 중에 보관한 것(프로그램이 꺼져 끝나지 못함)은 '중지한 검사'처럼 연다 (D-108)
        self.state = st if st in ("done", "cancelled") else ("cancelled" if st in ("scanning", "paused", "listing") else "done")
        self.restored_at = float(data.get("saved_at") or 0)
        self._gen += 1

    def patch(self, index: int, **keys) -> dict:
        """결과 하나에 사람이 정한 것(plan)·끝낸 기록(end) 등을 적는다. None 이면 지운다. 고치지 않고 바꿔 넣는다 (뒤에서 보관 중일 수 있음)."""
        with self.lock:
            f = {k: v for k, v in dict(self.files[index], **keys).items() if v is not None or k not in keys}
            self.files[index] = f
            self.touched += 1
        return f

    def put(self, index: int, res: dict):
        """결과 하나를 통째로 바꿔 넣는다 (되돌리기·답 다시 적용)."""
        with self.lock:
            self.files[index] = dict(res, index=index)
            self.stale.discard(index)
            self._gen += 1
            self.touched += 1

    def apply_answers(self, indices=None, during_scan: bool = False) -> list:
        """지금의 답을 파일 결과에 다시 적용한다 — 파일을 다시 검사하지 않는다 (D-257). indices 가 없으면 모든 파일.
        돌려주는 것: 다시 검사해야 맞는 파일 번호 — 상세 상한에 걸려 줄로 적지 않은 검출에도 걸릴 수 있는 답이거나, 파일째 뺀 것과
        내용이 같은 파일. self.stale 에도 적어 둔다.
        검사한 뒤 바뀐 파일은 그대로 둔다 — 답은 내용이 같은 파일에만 걸리므로 다시 검사해야 맞다.
        during_scan: 검사하는 동안 한 답을, 그 답보다 먼저 또는 나중에 끝난 파일에도 적용한다(검사 끝에 한 번)."""
        exc = _load_exceptions()
        if not exc or during_scan and all(exc.get(k) == v for k, v in (self.options.get("_exceptions") or {}).items() if k != "_sizes"):
            return []
        if not self.running or during_scan:
            self.options["_exceptions"] = exc
        need, again = int(self.options.get("pii_file_min_rows", 10)), []
        for i in range(len(self.files)) if indices is None else indices:
            old = self.files[i]
            if old["status"] in ("cannot", "excepted", "removed") or old.get("exc_sig") == exc_sig(exc, old["size"]):
                continue
            path, mine = long_path(old["path"]), of_size(exc, old["size"])
            sha = _Sha(path, exc.get("key", ""), keep=True).get
            try:
                if mine:
                    st = os.stat(path)
                    if (st.st_size, st.st_mtime_ns) != (old["size"], old.get("mtime_ns")):
                        continue
                whole = any(x["sha"] == sha() for x in mine.get("files") or ())
                new, exact = reapply(old, exc, sha, need)
            except OSError as e:
                log.warning("답을 다시 적용하지 못함 (%s)", type(e).__name__)
                continue
            if whole:
                new, exact = old, False
            else:
                self.put(i, new)
            if not exact:
                again.append(i)
        self.stale.update(again)
        return again

    def rescan(self, indices) -> list[dict]:
        """조치·예외 뒤 해당 파일만 다시 검사해 결과를 바꾼다 (D-31 조치 후 재검사)."""
        if self.running:
            raise RuntimeError("검사 중에는 다시 검사할 수 없습니다")
        opts = dict(self.options)
        opts["_exceptions"] = _load_exceptions()
        out = []
        for i in indices:
            old = self.files[i]
            res = scan_file(old["path"], opts)
            res["index"] = i
            res["rescanned"] = time.strftime("%H:%M:%S")
            real = links.real_place(old["path"]) if old.get("real_path") else ""       # 그사이 연결이 바뀌었을 수 있어 다시 알아봄 (D-247)
            if real:
                res["real_path"] = real
            if old.get("plan") and all(res.get(k) == old.get(k) for k in ("size", "mtime_ns")):
                res["plan"] = old["plan"]                          # 내용이 그대로면 정해 둔 것도 그대로
            compact_file(res)
            self.put(i, res)
            out.append(self.files[i])
        return out

    def mark_removed(self, index: int, how: str, end: dict = None):
        """지웠거나 보관한 파일. end: 화면에 적을 기록 {what, at, had …}"""
        with self.lock:
            f = self.files[index] = dict(self.files[index])     # 고치지 않고 바꿔 넣음 (뒤에서 보관 중일 수 있음, D-79)
            f.update({"status": "removed", "status_label": STATUS_LABEL["removed"], "message": how, "counts": {},
                      "grade_counts": {"sure": 0, "likely": 0, "suspect": 0}, "findings": [], "total": 0,
                      "is_pii_file": False, "sensitive": [], "max_risk": "", "a_count": 0, "fp_count": 0, "ok_count": 0, "fp_types": {},
                      "dropped": {}})                         # 조치한 파일의 뺀 후보 수도 비움 (D-167)
            for k in ("zparts", "type_rows", "plan"):
                f.pop(k, None)
            if end:
                f["end"] = end
            self._gen += 1
            self.touched += 1

    def file_rows(self) -> list[dict]:
        with self.lock:
            files = list(self.files)
        order = {"detected": 0, "need_check": 1, "cannot": 2, "excepted": 3, "removed": 4, "clean": 5}
        rows = [{k: v for k, v in f.items() if k not in ("findings", "zparts")} for f in files]   # 묶음 보관본은 화면에 보내지 않음 (D-167)
        rows.sort(key=lambda f: (order[f["status"]], -RISK_ORDER.get(f["max_risk"], 0), -f["total"], f["path"]))
        return rows

    # ------------------------------------------------------------ 같은 값 묶기 (BACKLOG B-01)
    @staticmethod
    def _gkey(x):
        """같은 값 판별 열쇠: 값 지문(HMAC). 원문은 쓰지 않는다. 지문이 없으면 항목+가린 값으로 대신한다."""
        return gkey(x)

    def _value_index(self) -> dict:
        """값 열쇠 → 파일별 건수 (오탐 처리 건 제외). 결과가 바뀌기 전까지 다시 만들지 않는다.
        값은 한 파일에만 있으면 정수(파일 번호 << 32 | 건수), 여러 파일이면 {파일 번호: 건수} — 메모리 절약 (D-79).
        읽을 때는 value_files()를 쓴다."""
        c = self._vh_cache
        if c is not None and c[0] == self._gen:
            return c[1]
        with self.lock:
            files = list(self.files)
            gen = self._gen
        idx: dict = {}
        for f in files:
            fi = f["index"]
            one = (fi << 32) | 1
            for x in f["findings"]:
                if is_fp(x):
                    continue
                k = gkey(x)
                v = idx.get(k)
                if v is None:
                    idx[k] = one
                elif type(v) is int:
                    if v >> 32 == fi:
                        idx[k] = v + 1
                    else:
                        idx[k] = {v >> 32: v & 0xFFFFFFFF, fi: 1}
                else:
                    v[fi] = v.get(fi, 0) + 1
        self._vh_cache = (gen, idx)
        return idx

    @staticmethod
    def value_files(vidx: dict, key) -> dict:
        """_value_index의 한 값 → {파일 번호: 건수}."""
        v = vidx.get(key)
        if v is None:
            return {}
        if type(v) is int:
            return {v >> 32: v & 0xFFFFFFFF}
        return v

    @staticmethod
    def _review_ok(x, review: str) -> bool:
        """검토 거름 (D-84): ok(개인정보 맞음) / fp(오탐) / todo(검토 안 함)."""
        if not review:
            return True
        fp, ok = is_fp(x), bool(x.get("ok"))
        return (review == "ok" and ok) or (review == "fp" and fp) or (review == "todo" and not fp and not ok)

    def _match(self, f: dict, x, type_id, cats, grade, tl, order, review: str = "") -> bool:
        if review and not self._review_ok(x, review):
            return False
        if type_id and x.type_id != type_id:
            return False
        if cats and x.category not in cats:
            return False
        if grade and x.grade != grade:
            return False
        # 검색: 경로·위치·항목에 더해 화면에 보이는 가린 값·근거로도 (3차 검토 U-3 — 원문은 쓰지 않음)
        if tl and tl not in (f["path"] + " " + x.location + " " + x.type_name + " " + (x.masked or "") + " "
                             + " ".join(x.evidence or ())).lower():
            return False
        if order == "risk" and is_fp(x):
            return False                                   # 오탐 처리 건은 '위험도 높은 순'에서 뺀다
        return True

    @staticmethod
    def _compact_findings(f: dict) -> list:
        fx = f["findings"]
        if fx and (type(fx[0]) is not CFinding or type(fx[-1]) is not CFinding):
            compact_file(f)
            fx = f["findings"]
        return fx

    def _refs(self, files, type_id, cats, grade, tl, order, group, review: str = "") -> list:
        """거르고 정렬(·묶기)한 검출 목록 — 정수 (파일 번호 << 32 | 검출 번호)로만 (D-79).
        같은 조건으로 쪽만 넘기면 다시 계산하지 않는다(결과가 바뀌면 새로 만듦)."""
        key = (self._gen, tuple(f["index"] for f in files) if len(files) == 1 else None,
               type_id, tuple(sorted(cats)), grade, tl, order, group, review)
        c = self._refs_cache
        if c is not None and c[0] == key:
            return c[1]
        plain = not (type_id or cats or grade or tl or review or order in ("risk", "byfile"))
        if order in ("risk", "byfile"):
            # 위험도·등급 순 (같으면 파일 순서) — 정렬 열쇠가 몇 가지뿐이라 칸별로 모아 이어 붙인다(안정 정렬과 같음)
            buckets: dict = {}
            kc: dict = {}                              # (위험도, 등급) → 칸 (열쇠 계산을 줄임)
            other = type_id or cats or grade or tl or review
            for f in files:
                fx = self._compact_findings(f)
                fi = f["index"]
                base = fi << 32
                for i, x in enumerate(fx):
                    if other and not self._match(f, x, type_id, cats, grade, tl, order, review):
                        continue
                    fpv = x.fp
                    if fpv and type(fpv) is str:       # 오탐 처리 건은 '위험도 높은 순'에서 뺀다 (파일별 보기는 파일 안 맨 뒤로)
                        if order == "risk":
                            continue
                        rg = ("_fp", "")
                        b = kc.get(rg)
                        if b is None:
                            b = kc[rg] = buckets.setdefault((1, 0), [])
                        b.append((base | i, (fi, x.type_id, "fp", gkey(x))) if group else base | i)
                        continue
                    rg = (x.risk, x.grade)
                    b = kc.get(rg)
                    if b is None:
                        k = (-RISK_ORDER.get(x.risk, 0), -GRADE_ORDER[x.grade])
                        b = buckets.get(k)
                        if b is None:
                            b = buckets[k] = []
                        kc[rg] = b
                    if group:
                        v = x.vh
                        b.append((base | i, (fi, x.type_id, v if type(v) is bytes else gkey(x))))
                    else:
                        b.append(base | i)
            refs = []
            for k in sorted(buckets):
                refs.extend(buckets[k])
            if group:                                  # 오탐 처리 건은 이미 빠짐(파일별 보기는 따로 묶음)
                seen, out = set(), []
                for r, gk in refs:
                    if gk not in seen:
                        seen.add(gk)
                        out.append(r)
                refs = out
            if order == "byfile":
                # 파일별로 모음 (D-118 ⑤): 파일 순서는 가장 높은 위험도·등급 → 검출 수 → 파일 순서, 파일 안은 위험도 순
                per: dict = {}
                firstk: dict = {}
                for pos, r in enumerate(refs):
                    fi = r >> 32
                    if fi not in per:
                        per[fi] = []
                        firstk[fi] = pos
                    per[fi].append(r)
                rank = {}
                for fi in per:
                    x0 = self.files[fi]["findings"][per[fi][0] & 0xFFFFFFFF]
                    rank[fi] = (-RISK_ORDER.get(x0["risk"], 0), -GRADE_ORDER[x0["grade"]], -self.files[fi]["total"], fi)
                refs = [r for fi in sorted(per, key=lambda f: rank[f]) for r in per[fi]]
        else:
            keep, fps = [], []                         # 오탐 처리 건은 뒤로 (순서는 그대로)
            for f in files:
                fx = self._compact_findings(f)
                base = f["index"] << 32
                seen = set() if group else None        # 묶음 열쇠에 파일이 들어 있어 파일마다 따로 봐도 같음
                for i, x in enumerate(fx):
                    if not plain and not self._match(f, x, type_id, cats, grade, tl, order, review):
                        continue
                    fp = is_fp(x)
                    if group:
                        gk = (x.type_id, fp, gkey(x))
                        if gk in seen:
                            continue
                        seen.add(gk)
                    (fps if fp else keep).append(base | i)
            refs = keep + fps
        self._refs_cache = (key, refs)
        return refs

    def get_findings(self, file_index=None, type_id: str = "", grade: str = "", offset: int = 0, limit: int = 60,
                     text: str = "", order: str = "file", group: bool = False, risk: str = "", review: str = "",
                     per_file: int = 0, file_offset: int = 0, file_limit: int = 0) -> dict:
        """group=True: 같은 파일·같은 항목·같은 값을 한 줄로 묶고 위치를 모두 붙인다 (B-01 ①③).
        모든 줄에 '이 파일 안 같은 값 N곳', '같은 값이 있는 다른 파일'을 붙인다 (B-01 ②).
        거르기·정렬·묶기는 (파일, 번호)만으로 하고, 화면에 보낼 쪽의 줄만 사전으로 만든다 (D-79)."""
        with self.lock:
            files = list(self.files)
        if file_index not in (None, "", -1):
            files = [files[int(file_index)]]
        cats = set(RISK_LEVELS.get(risk, ""))         # 위험도 거름: "A" / "AB" / "ABC" (빈 값이면 모두)
        tl = text.lower() if text else ""
        refs = self._refs(files, type_id, cats, grade, tl, order, group, review)
        total_all = len(refs)                          # 거름 조건에 맞는 전체 줄 수 (파일마다 줄이기 전)
        if per_file > 0:                               # 요약: 파일마다 앞 몇 줄만 (한 파일이 목록을 다 차지하지 않게)
            cnt: dict = {}
            kept = []
            for r in refs:
                fi = r >> 32
                if cnt.get(fi, 0) < per_file:
                    cnt[fi] = cnt.get(fi, 0) + 1
                    kept.append(r)
            refs = kept
        total_files = None
        if file_limit > 0:                             # 파일 단위 쪽 나누기 (0.5.27): 파일 순서대로 file_offset부터 file_limit 개
            order_fi: list = []
            seen_fi: set = set()
            for r in refs:
                fi = r >> 32
                if fi not in seen_fi:
                    seen_fi.add(fi)
                    order_fi.append(fi)
            total_files = len(order_fi)
            want = set(order_fi[file_offset: file_offset + file_limit])
            refs = [r for r in refs if (r >> 32) in want]
        total = len(refs)
        page = []
        for r in refs[offset: offset + limit]:
            f = self.files[r >> 32]
            i = r & 0xFFFFFFFF
            x = f["findings"][i]
            item = dict(x, file_index=f["index"], path=f["path"], file_name=f["name"], seq=i)
            if group:                                  # 같은 묶음(같은 거름 조건을 통과한 같은 항목·같은 값)
                k = (x.type_id, is_fp(x), gkey(x))
                seqs = [j for j, y in enumerate(f["findings"])
                        if (y.type_id, is_fp(y), gkey(y)) == k and self._match(f, y, type_id, cats, grade, tl, order, review)]
                item["group_seqs"] = seqs
                item["group_locations"] = [f["findings"][j]["location"] for j in seqs[:200]]
                item["group_count"] = len(seqs)
            page.append(item)
        vidx = self._value_index()
        cols: dict = {}                                  # 파일별 (항목, 열) → [오탐 아닌 건수, 전체] (D-201)
        for x in page:
            f = self.files[x["file_index"]]
            x["col"] = col_key(x["location"])
            if x["col"]:
                fi = x["file_index"]
                if fi not in cols:
                    cc = cols[fi] = {}
                    for y in f["findings"]:
                        n = cc.setdefault((y["type_id"], col_key(y["location"])), [0, 0])
                        n[0] += not is_fp(y)
                        n[1] += 1
                x["col_count"], x["col_total"] = cols[fi][(x["type_id"], x["col"])]
            # 같은 레코드의 다른 검출 (결합 판단 표시용)
            same = [{"type_name": y["type_name"], "masked": y["masked"], "location": y["location"]}
                    for j, y in enumerate(f["findings"]) if y["record_id"] == x["record_id"] and j != x["seq"]
                    and y.get("zi", -1) == x.get("zi", -1) and y.get("zj", -1) == x.get("zj", -1)]
            x["same_record"], x["same_record_total"] = same[:8], len(same)
            per_file = self.value_files(vidx, gkey(x)) if not x.get("fp") else {}
            x["repeat_in_file"] = per_file.get(x["file_index"], 0)
            others = [i for i in per_file if i != x["file_index"]]
            x["other_files"] = len(others)
            x["other_file_list"] = [{"index": i, "name": self.files[i]["name"], "count": per_file[i]}
                                    for i in sorted(others, key=lambda i: -per_file[i])[:5]]
            x.pop("vh", None)                                   # 값 지문은 화면에 보내지 않는다
        out = {"total": total, "offset": offset, "limit": limit, "items": page, "grouped": bool(group)}
        if total_files is not None:
            out.update(total_files=total_files, file_offset=file_offset, file_limit=file_limit, total_all=total_all)
        return out

    # ------------------------------------------------------------ 검출 값 보기 (D-45)
    REVEAL_CONTEXT = 30

    def reveal(self, file_index: int, seq: int) -> dict:
        """검출 한 건의 원래 값과 앞뒤 문맥을 파일에서 **지금** 다시 읽어 돌려준다.
        결과에는 원래 값을 저장하지 않으므로 매번 파일을 다시 읽는다. 돌려준 값은 어디에도 저장·기록하지 않는다.
        - 검사 때와 같은 위치·같은 값(값 지문 비교)일 때만 보여 준다.
        - 앞뒤 문맥 안의 다른 검출 값은 가린 값으로 바꿔 보여 준다."""
        from .actions import value_hash
        from .detectors import normalize as _norm
        with self.lock:                       # 검사 중이면 목록이 늘어나므로 잠근 채 꺼냄 (D-75)
            f = self.files[int(file_index)]
            opts = dict(self.options)
        if f["status"] in ("removed", "excepted"):
            return {"error": "조치·예외 처리한 파일이라 보여 줄 수 없습니다."}
        x = f["findings"][int(seq)]
        if "start" not in x:
            return {"error": "이전 버전에서 검사한 결과입니다. [다시 검사]한 뒤 확인하세요."}
        path = f["path"]
        if not os.path.exists(long_path(path)):
            return {"error": "파일을 찾을 수 없습니다."}
        key = (opts.get("_exceptions") or {}).get("key", "")
        changed = {"error": "파일 내용이 검사 때와 달라 보여 줄 수 없습니다. [다시 검사]한 뒤 확인하세요."}
        zi, zj, want = x.get("zi", -1), x.get("zj", -1), x["record_id"]
        ext = f.get("real_ext") or f.get("ext") or os.path.splitext(path)[1].lower()     # 확장자 변조: 실제 형식으로 (D-149)
        video = ext in VIDEO_EXT
        container = ext in ARCHIVE_EXT or ext in MAIL_EXT
        # 예전 결과: 파일 전체에서 이어 센 레코드 번호 (zip·pdf 0.5.14 이전, 동영상 0.5.17 이전, 7z·rar·메일 첨부 0.5.17 이전)
        old_count = zi < 0 and (ext in (".zip", ".pdf", ".7z", ".rar") or (video and x["location"].startswith("화면 "))
                                or (ext in MAIL_EXT and x["location"].startswith("첨부 ")))
        # 그 안의 파일·그 쪽·그 화면·그 첨부만 다시 읽음 (D-77·D-78·D-93·D-95)
        if zi >= 0:
            if ext in ARCHIVE_EXT:
                opts = dict(opts, _zip_members={zi})
            elif ext in MAIL_EXT:
                opts = dict(opts, _mail_attach={zi})
            elif video:
                opts = dict(opts, _video_at=zi)
            else:
                opts = dict(opts, _pdf_pages={zi})
            if zj >= 0:                                 # 압축·첨부 안의 PDF 쪽·동영상 화면
                opts = dict(opts, _pdf_pages={zj}, _video_at=zj)
            elif ext in ARCHIVE_EXT:
                # 압축 안의 압축: 검출 위치로 가는 길의 파일·그 쪽만 다시 읽음 (D-130 — 전에는 안쪽 압축 전체를 다시 읽음)
                opts = dict(opts, _reveal_loc=x["location"])
        elif video and not old_count:
            opts = dict(opts, video_frames=False)       # 부가 정보·자막 검출: 화면 글자 인식 없이 (D-93)
        spoof_dir = None
        try:
            src = long_path(path)
            if f.get("real_ext"):
                spoof_dir, src = real_copy(src, f["real_ext"])
            count = scope = 0
            for seg in iter_segments(src, opts):
                count += 1
                if zi >= 0 and seg.zidx != zi:
                    continue
                scope += 1
                if zj >= 0:
                    hit = seg.zj == zj and seg.record_id == want
                elif container and zi >= 0 and " › " in (getattr(seg, "member", None) or ""):
                    # 압축 안의 압축: 건너뛴 파일이 있어 이어 센 번호가 검사 때와 다름 → 위치(아래)와 값 지문으로 맞춤 (D-130)
                    hit = True
                elif container and zi >= 0:
                    # 안의 파일마다 센 번호. 쪽·화면 표시가 있는 검사 단위는 예전 결과(그 안에서 모두 센 번호)와도 맞춰 봄
                    hit = (seg.record_id == want) if seg.zj < 0 else (scope == want)
                elif old_count:
                    hit = count == want
                else:
                    hit = seg.record_id == want
                if not hit:
                    continue
                s, e = x["start"], x["end"]
                text = seg.text
                if e > len(text) or seg.locate(s, e)[0] != x["location"]:
                    continue                    # 번호만 같은 다른 검사 단위 — 계속 찾고, 끝까지 없으면 '바뀜'
                value = text[s:e]
                if key and x.get("vh") and value_hash(bytes.fromhex(key), x["type_id"], _norm(value)) != x["vh"]:
                    continue
                n = self.REVEAL_CONTEXT
                b0, a1 = max(0, s - n), min(len(text), e + n)
                # 문맥 안의 다른 검출은 가린 값으로
                spans = sorted((y["start"], y["end"], y["masked"]) for j, y in enumerate(f["findings"])
                               if j != int(seq) and y["record_id"] == x["record_id"] and "start" in y
                               and y.get("zi", -1) == zi and y.get("zj", -1) == zj
                               and y["end"] > b0 and y["start"] < a1 and not (y["start"] < e and s < y["end"]))

                def piece(lo, hi):
                    out, pos = [], lo
                    for ys, ye, ym in spans:
                        if ye <= lo or ys >= hi:
                            continue
                        out.append(text[pos:max(pos, ys)])
                        out.append(ym)
                        pos = max(pos, ye)
                    out.append(text[pos:hi] if pos < hi else "")
                    return "".join(out).replace("\t", " | ").replace("\r", " ").replace("\n", " ")
                return {"ok": True, "value": value, "before": ("…" if b0 > 0 else "") + piece(b0, s),
                        "after": piece(e, a1) + ("…" if a1 < len(text) else ""), "type_name": x["type_name"]}
        except CannotScan as err:
            return {"error": f"파일을 다시 읽지 못했습니다 ({err})"}
        except Exception as err:          # 원래 값이 오류 문구에 섞이지 않게 종류만 알린다
            return {"error": f"파일을 다시 읽지 못했습니다 ({type(err).__name__})"}
        finally:
            drop_copy(spoof_dir)
        return changed

    def same_value_seqs(self, file_index: int, seq: int, include_fp: bool = False) -> list:
        """이 파일에서 seq 검출과 같은 값(같은 항목)인 검출 번호들 — '이 파일의 같은 값 모두 오탐'용 (B-01 ④)."""
        f = self.files[int(file_index)]
        x = f["findings"][int(seq)]
        k = gkey(x)
        return [i for i, y in enumerate(f["findings"])
                if y["type_id"] == x["type_id"] and gkey(y) == k and (include_fp or not is_fp(y))]

    def same_col(self, file_index: int, seq: int) -> list:
        """이 파일의 같은 열에서 같은 항목으로 나온 검출 번호들(기록된 상세 안에서). 열을 알 수 없으면 빈 목록 (D-201)."""
        f = self.files[int(file_index)]
        x = f["findings"][int(seq)]
        c = col_key(x["location"])
        return [i for i, y in enumerate(f["findings"]) if y["type_id"] == x["type_id"] and col_key(y["location"]) == c] if c else []

    def top_findings(self, n: int = 20) -> list[dict]:
        """요약 표: 파일 1개면 앞 20건, 여러 개면 위험도 높은 순 20건 (6.3)."""
        if len(self.files) == 1:
            return self.get_findings(0, limit=n, group=True)["items"]
        return self.get_findings(None, limit=n, order="risk", group=True)["items"]
