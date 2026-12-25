"""추출기 공통: Segment(검사 단위), 검사 못함 예외, 인코딩 판별."""
from __future__ import annotations

import codecs
import errno
import io
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from ..labels import join_labels


class CannotScan(Exception):
    """오류로 멈추지 않고 '검사 못함(사유)'로 기록할 때 쓴다."""


NO_SPACE = "임시 폴더가 있는 디스크에 남은 공간이 없어"


def no_space(e: BaseException) -> bool:
    """디스크가 가득 차서 난 오류인지 (리눅스 ENOSPC·EDQUOT, Windows 39·112) — '손상된 파일'과 구분한다 (D-254)"""
    return isinstance(e, OSError) and (e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
                                       or getattr(e, "winerror", None) in (39, 112))


def fail_text(e: BaseException, verb: str = "읽지 못함") -> str:
    """압축·첨부 안의 파일 하나를 읽다가 난 오류를 결과에 적을 까닭으로"""
    if isinstance(e, CannotScan):
        return str(e)
    return f"{NO_SPACE} {verb}" if no_space(e) else f"{verb} ({type(e).__name__})"


class EncryptedArchive(CannotScan):
    """통째로 암호가 걸린 압축 파일 — 손상·오류가 아니라 'DRM·암호'로 분류 (3차 검토 U-1)."""


class OcrTimeout(CannotScan):
    """글자 인식 한 번이 정해진 시간 안에 끝나지 않음 (D-119 B1, 보안 프로그램이 tesseract.exe를 멈춘 경우 등)."""


class OcrFail(OcrTimeout):
    """글자 인식 프로그램이 오류로 끝나거나 실행되지 않음 — 그 그림·쪽·화면만 건너뜀 (D-222)."""


def note_unread(settings: dict, where: str) -> None:
    """읽지 못한 쪽의 위치를 적어 둔다 — 결과의 '일부만 검사' 안내와 엑셀·CSV 에 씀 (D-222)."""
    st = settings.get("_ocr_stats")
    if st is not None:
        st.setdefault("where", []).append(where)


def unread_mark(settings: dict) -> int:
    return len((settings.get("_ocr_stats") or {}).get("where") or ())


def unread_prefix(settings: dict, start: int, name: str) -> None:
    """start 뒤에 적힌 위치 앞에 안의 파일 이름을 붙인다 (압축·메일을 한 겹 나올 때마다)."""
    w = (settings.get("_ocr_stats") or {}).get("where")
    if w:
        w[start:] = [f"{name} › {x}" for x in w[start:]]


class OcrOff(OcrTimeout):
    """검사 중 '글자 인식 응답 없음'이 여러 파일에서 이어져 사용자가 [글자 인식 끄고 계속]을 고름 (D-121)."""


@dataclass
class Segment:
    """추출기가 내보내는 검사 단위(=레코드).

    cells: 표 형식일 때 [(시작, 끝, 위치 꼬리말, 열 제목)] — 한 행의 칸을 탭으로 이어 붙인 오프셋
    notes: [(시작, 끝, 근거 문구)] — 예: 엑셀 숫자형에서 앞 0 복원, 글자 인식(OCR)
    """
    base: str
    text: str
    record_id: int
    record_word: str = "줄"
    cells: Optional[list] = None
    notes: list = field(default_factory=list)
    char_pos: bool = False
    offset: int = 0
    pages: Optional[list] = None      # [(글자 위치, 쪽)] — 워드·한글의 저장 당시 쪽 정보 (D-54). 없으면 쪽을 적지 않음
    pages_approx: bool = False        # True 면 글자 양으로 계산한 쪽 → '약 N쪽' (D-55)
    loc_prefix: str = ""              # 압축 안 경로 등 위치 맨 앞에 붙일 말 (쪽보다 앞)
    order: int = -1                   # 나눠 검사할 때 합치는 차례 (동영상, D-94)
    zidx: int = -1
    zj: int = -1                      # 안의 파일 속 위치 표시(PDF 쪽·동영상 화면 시각) — 압축·첨부 안에서도 값 보기가 바로 건너뛰게 (D-95)                    # 맨 바깥 zip 안에서 몇 번째 파일인지 (D-77: 나눠 검사·검출 값 보기). 아니면 -1
    ctx_page: int = -1                # 앞 줄 문맥을 끊을 쪽·슬라이드 번호 — 압축·메일이 zidx 를 바꿔도 남음 (D-192)
    tbl: int = -1                     # 칸마다 한 문단으로 나오는 문서(HWP·HWPX)에서 그 칸이 든 표 묶음의 번호 (D-207)
    box: tuple = ()                   # 압축·메일 안에서 이 파일까지 가는 번호 길 (바깥부터) — 이름이 같은 파일도 가름 (D-215)
    hdr_low: Optional[str] = None     # 표 행의 열 제목을 소문자로 합친 문자열 캐시 (D-132: 행마다 다시 합치지 않음)

    def page_at(self, pos: int):
        if not self.pages:
            return None
        page = self.pages[0][1]
        for off, p in self.pages:
            if off <= pos:
                page = p
            else:
                break
        return page

    def cell_at(self, pos: int):
        cells = self.cells
        if not cells:
            return None
        n = len(cells)
        if n >= 8:
            lo, hi = 0, n - 1
            while lo <= hi:
                mid = (lo + hi) >> 1
                c = cells[mid]
                if pos < c[0]:
                    hi = mid - 1
                elif pos >= c[1] + 1:
                    lo = mid + 1
                else:
                    return c
            return None
        for c in cells:
            if c[0] <= pos < c[1] + 1:
                return c
        return None

    def header_at(self, pos: int) -> str:
        c = self.cell_at(pos)
        return (c[3] or "") if c else ""

    def cells_for_header(self):
        return [(s, e, h) for s, e, _, h in self.cells] if self.cells else None

    def locate(self, start: int, end: int) -> tuple[str, str]:
        page = self.page_at(start)
        pre = self.loc_prefix + ((f"약 {page}쪽, " if self.pages_approx else f"{page}쪽, ") if page else "")
        c = self.cell_at(start)
        if c:
            return pre + self.base + c[2], c[3] or ""
        if self.char_pos:
            return f"{pre}{self.base}, {self.offset + start + 1}~{self.offset + end}번째 글자", ""
        return pre + self.base, ""


def build_row(values: list[str], suffixes: list[str], headers: list[str]) -> tuple[str, list]:
    """칸 값들을 탭으로 이어 붙이고 칸별 오프셋 표를 만든다."""
    parts, cells, pos = [], [], 0
    append_cell = cells.append
    append_part = parts.append
    for v, suf, hdr in zip(values, suffixes, headers):
        # str.translate 는 글자마다 사전을 찾아 replace 보다 수십 배 느림 (D-135 측정: 0.27초 대 0.005초 / 6만 번)
        v = v.replace("\t", " ").replace("\r", " ").replace("\n", " ") if v else ""
        end = pos + len(v)
        append_cell((pos, end, suf, hdr))
        append_part(v)
        pos = end + 1
    return "\t".join(parts), cells


OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class MemPath(str):
    """압축·메일에서 꺼낸 파일을 디스크에 쓰지 않고 메모리에 든 채 넘기는 경로 (D-219).
    임시 폴더에 풀면 보안 프로그램(DRM)이 읽는 도중에 그 파일을 암호화해, 통째로 또는 뒤쪽을 놓치는 일이 있었음(사용자 제보 2026-12-24).
    이름은 확장자 판별용이고 디스크에는 없음 — 읽을 때는 source()·open_rb() 로."""

    def __new__(cls, name: str, data: bytes):
        p = super().__new__(cls, name)
        p.data = data
        return p


def source(path):
    """zipfile·olefile·Pillow 등에 넘길 것: 메모리에 든 파일이면 읽기 흐름, 아니면 경로 그대로"""
    return io.BytesIO(path.data) if isinstance(path, MemPath) else path


def open_rb(path):
    return io.BytesIO(path.data) if isinstance(path, MemPath) else open(path, "rb")


def is_ole(path: str) -> bool:
    try:
        with open_rb(path) as fh:
            return fh.read(8) == OLE_MAGIC
    except OSError:
        return False


def detect_encoding(sample: bytes, forced: str = "auto") -> str:
    """UTF-8 BOM → UTF-8 → CP949 → UTF-16 순서로 판별 (설계서 4.1)."""
    if forced and forced != "auto":
        return {"utf-8": "utf-8-sig", "cp949": "cp949"}.get(forced.lower(), forced)
    if sample.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    if not sample:
        return "utf-8"
    # BOM 없는 UTF-16은 NUL 바이트가 많다 → CP949로 잘못 읽히는 것을 막기 위해 먼저 본다
    nul_even = sample[0::2].count(0)
    nul_odd = sample[1::2].count(0)
    half = max(1, len(sample) // 2)
    if nul_odd / half > 0.3 and nul_even / half < 0.05:
        return "utf-16-le"
    if nul_even / half > 0.3 and nul_odd / half < 0.05:
        return "utf-16-be"
    dec = codecs.getincrementaldecoder("utf-8")()
    try:
        dec.decode(sample, final=False)
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        codecs.getincrementaldecoder("cp949")().decode(sample, final=False)
        return "cp949"
    except UnicodeDecodeError:
        pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(sample).best()
        if best:
            return best.encoding
    except Exception:
        pass
    return "cp949"


def open_text(path: str, forced: str = "auto"):
    with open_rb(path) as fh:
        sample = fh.read(65536)
    enc = detect_encoding(sample, forced)
    if isinstance(path, MemPath):
        return io.TextIOWrapper(io.BytesIO(path.data), encoding=enc, errors="replace", newline=""), enc
    return open(path, "r", encoding=enc, errors="replace", newline=""), enc


def to_extended(path: str) -> str:
    """Windows 확장 경로(\\\\?\\) — 260자 넘는 경로도 열 수 있게 한다. 네트워크 경로는 \\\\?\\UNC\\ 형식."""
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    p = os.path.abspath(path)
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def from_extended(path: str) -> str:
    """화면·결과 표시용으로 확장 경로 접두어를 뗀다."""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def long_path(path: str) -> str:
    """파일을 열 때: 248자 이상이면 확장 경로로 바꾼다 (Windows)."""
    if os.name == "nt" and len(os.path.abspath(path)) >= 248:
        return to_extended(path)
    return path


def resume_marker(ck: dict) -> "Segment":
    """큰 파일 안에서 이어서 검사 (D-109): '여기까지 끝남' 표시. 검사 단위가 아니며(글자 없음) 설정 _resumable 일 때만 내보낸다.
    ck에는 다시 시작할 위치와 추출기 상태만(원래 글자 없음)."""
    seg = Segment("", "", 0, "")
    seg.ck = ck
    return seg


def context_only(seg: "Segment") -> "Segment":
    """이어서 검사할 때 멈춘 화면·쪽을 다시 읽어 '근처 줄 문맥'만 되살리는 단위 — 탐지·집계하지 않음 (D-109)."""
    seg.ctx_only = True
    return seg


_WS = re.compile(r"\s+")


def norm_header(s: str) -> str:
    """열 제목의 줄바꿈·연속 공백을 공백 하나로 ('법인\n등록번호' → '법인 등록번호', D-146), 글자를 띄어 쓴 표지는 붙임 ('성    명' → '성명', D-252)"""
    return join_labels(_WS.sub(" ", s or "").strip()).strip()


_HDR_WORD = re.compile(r"성명|이름|성함|주소|연락처|전화|휴대|핸드폰|생년|생일|주민|외국인|이메일|메일|부서|소속|직위|직급|직책|계좌|은행|예금주|"
                       r"번호|일자|날짜|일시|구분|비고|금액|수량|단가|합계|코드|명$|자$|처$|지$|여부|사항|내용|기간|시작|종료|등급|점수|"
                       r"사번|학번|성별|나이|국적|여권|면허|차량|카드|아이디|ID|IP|e-?mail|name|phone|tel|addr|date|no\b", re.I)


_PII_DET: list = []


def has_pii_cells(cells) -> bool:
    """열 제목 후보 줄에 '확실'·'가능성 높음' 개인정보가 있는가 — 있으면 열 제목이 아니라 데이터 줄로 본다.
    '성명 홍길동' 한 칸짜리 첫 줄을 열 제목으로 삼아 이름이 가리지 않은 열 이름으로 결과에 남던 결함 (D-167)"""
    text = " ".join(str(c) for c in cells if c)
    if not text.strip():
        return False
    if not _PII_DET:
        from ..detectors import Detector
        _PII_DET.append(Detector())
    return any(f.grade in ("sure", "likely") for f in _PII_DET[0].scan(text))


_BANNER = re.compile(r"(?:19|20)\d{2}|(?:명단|명부|목록|현황|대장|내역|리스트|조서|일람표?|표)\s*(?:\(.*\))?$")


def banner_header_rows(top: list, sub: list) -> bool:
    """첫 줄은 표 제목 하나('2026년 신청자 명단,,,')이고 둘째 줄이 진짜 열 제목인가 (D-194 보완).
    둘째 줄은 두 칸 이상이 모두 짧고 숫자는 '전화1' 같은 한 자리만, 절반 이상이 열 제목 낱말이어야 한다."""
    title = top[0].strip() if top else ""
    if len(top) < 2 or not title or any(x.strip() for x in top[1:]) or not (_BANNER.search(title) or _BANNER.search(title.replace(" ", ""))):
        return False                                       # '참 석 자 명 단'처럼 띄어 쓴 제목도 (D-252)
    filled = [norm_header(x) for x in sub if x.strip()]
    if len(filled) < 2 or any(len(x) > 15 or re.search(r"\d{2}|@", x) for x in filled):
        return False
    return sum(1 for x in filled if _HDR_WORD.search(x)) * 2 >= len(filled)


def merge_header_rows(top: list, sub: list) -> Optional[list]:
    """두 줄 머리 행: 윗줄이 묶음 제목처럼 듬성듬성(채운 칸이 아랫줄보다 적음)할 때만 합친다 (D-146).
    윗줄 빈칸은 왼쪽 묶음 제목을 이어받는다(병합 셀). 합치지 않으면 None.
    '성명·부서' 아래 '홍길동·총무과' 같은 첫 데이터 행은 두 줄 다 꽉 차 있어 합치지 않는다."""
    top = [norm_header(x) for x in top]
    sub = [norm_header(x) for x in sub]
    if sum(1 for x in top if x) >= sum(1 for x in sub if x):
        return None
    if banner_header_rows(top, sub):
        return sub
    # 아랫줄이 열 제목 낱말처럼 보일 때만 — 숫자·@ 가 없고 칸이 짧고, 절반 이상이 흔한 열 제목 낱말이어야 한다.
    # '성명,,주소' 아래 첫 데이터 행('홍길동,총무과,서울특별시 …')을 머리로 합쳐 그 행을 놓치고 값이 열 이름으로 남던 결함 (D-167)
    filled = [x for x in sub if x]
    if any(re.search(r"[0-9@]", x) or len(x) > 12 for x in filled):
        return None
    if sum(1 for x in filled if _HDR_WORD.search(x)) * 2 < len(filled):
        return None
    out, carry = [], ""
    for i in range(max(len(top), len(sub))):
        t = top[i] if i < len(top) else ""
        carry = t or carry
        b = sub[i] if i < len(sub) else ""
        out.append(f"{carry} {b}".strip() if b else carry)
    return out

