"""항목 정의·정규식·검증식·등급·마스킹 (설계서 3장).

등급: sure(확실) / likely(가능성 높음) / suspect(의심)
원문 값은 Finding에 넣지 않는다. 마스킹 값과 위치만 남긴다.
"""
from __future__ import annotations

import bisect
import collections
import functools
import ipaddress
import os
from . import asciire as re      # 숫자 정규식은 아스키 숫자만 (D-163)
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Callable, Optional

from .labels import join_labels
from .legal_basis import CATEGORIES
from .loose13 import BARE13
from .settings import GRADE_ORDER, resource_dir

# ------------------------------------------------------------------ 사전
_DICT_DIR = os.path.join(resource_dir(), "pii", "dictionaries")


def _load_words(name: str) -> list[str]:
    out = []
    with open(os.path.join(_DICT_DIR, name), encoding="utf-8") as fh:
        for line in fh:
            if line.lstrip().startswith("#"):
                continue
            out.extend(w for w in line.split() if w)
    return out


SURNAMES = set(_load_words("surnames_ko.txt"))
GIVEN_SYL = set(_load_words("given_syllables_ko.txt"))     # 문장 속 이름 규칙용 (D-61)
GIVEN_EXT = GIVEN_SYL | set(_load_words("given_syllables_rare_ko.txt"))   # 맥락이 확실한 규칙용: 드문 이름 글자 포함 (D-72)
COMMON2 = set(_load_words("common_nouns2_ko.txt"))           # 흔한 두 글자 명사 (D-61)
LAW_WORDS = set(_load_words("common_words_law_ko.txt"))      # 법령에 흔한 두·세 글자 낱말 (D-80)
# 흔한 낱말 뒤에 붙는 꼬리 중 이름 끝 글자로는 드문 것 (지·서·인·원·성·은·수·영·연·진·현·우·민·준·호·희·아·윤·혁·훈·주·하는 뺌)
_LAW_TAIL = set("률율세별표법식량력층계란에를을는의도만로과와나한할된될시일금비자화적상권액기건이가")
NOUN_SUFFIX = set("자원인성서금안가주의관실단회장비청부처화란")
BANKS = [w for w in _load_words("banks_ko.txt")]

# ------------------------------------------------------------------ 정규화 (3.1): 길이를 바꾸지 않는 1:1 치환 → 오프셋 유지
_FW = {ord("０") + i: ord("0") + i for i in range(10)}
_FW.update({ord("Ａ") + i: ord("A") + i for i in range(26)})
_FW.update({ord("ａ") + i: ord("a") + i for i in range(26)})
_FW.update({ord(c): ord("-") for c in "－‐‑‒–—―\u2212\ufe63\u00ad"})     # 빼기 기호·작은 붙임표·소프트 하이픈 (D-163)
_FW.update({ord(c): ord(" ") for c in "\u200b\u200c\u200e\u200f\u2060\ufeff\ufffe\uffff"})   # 보이지 않는 글자는 빈칸으로 — 길이 유지 (D-163, PDF 의 U+FFFE 는 D-207)
_FW.update({ord("＠"): ord("@"), ord("．"): ord("."), ord("："): ord(":"), ord("（"): ord("("), ord("）"): ord(")"),
            ord("　"): ord(" "), ord("\xa0"): ord(" ")})


_FW_ANY = re.compile("[" + "".join(re.escape(chr(k)) for k in sorted(_FW)) + "]")


_MIDDOT_IN_NUM = re.compile(r"(?<=\d)[·ㆍ・∙•‧](?=\d)")


_PDF_EOL_HYPHEN = re.compile(r"(?<=\d)\ufffe(?=[ \t\r]*(?:\n|$))")


def normalize(text: str) -> str:
    """전각 숫자·영문·기호를 반각으로. 바꿀 글자가 없으면 그대로(대부분의 줄 — 행마다 5µs → 0.4µs, 11번 속도).
    숫자 사이 가운뎃점(010·2345·6789)은 붙임표로 — 글자 수는 그대로 (D-163)."""
    if _FW_ANY.search(text):
        if "\ufffe" in text:                       # PDF 읽기 도구는 줄 끝 붙임표를 U+FFFE 로 줌 — 숫자 뒤 줄 끝이면 붙임표로, 나머지는 빈칸
            text = _PDF_EOL_HYPHEN.sub("-", text)
        text = text.translate(_FW)
    if "·" in text or "ㆍ" in text or "・" in text or "∙" in text or "•" in text or "‧" in text:
        text = _MIDDOT_IN_NUM.sub("-", text)
    return text


NB = r"(?<![0-9A-Za-z])"
NA = r"(?![0-9A-Za-z])"
# 숫자로 시작하는 형식: NB + \d 대신 '숫자 하나 + 그 앞 글자 확인'으로 써서 정규식 엔진이 숫자 위치로 바로 건너뛰게 함 (11번 속도, 뜻은 같음)
D1 = r"\d(?<![0-9A-Za-z]\d)"
SEP = r"[-\s.]?"
_NON_DIGIT = re.compile(r"\D+")
_SEP_CHAR = re.compile(r"[-\s.]")


def digits(s: str) -> str:
    return s if (s.isascii() and s.isdigit()) else _NON_DIGIT.sub("", s)


# ------------------------------------------------------------------ 자료형
@dataclass
class Finding:
    type_id: str
    type_name: str
    category: str
    grade: Optional[str]           # masked는 None
    masked: str
    evidence: list = field(default_factory=list)
    start: int = 0
    end: int = 0
    location: str = ""
    column: str = ""
    record_id: int = 0
    sensitive_tags: list = field(default_factory=list)
    combo: bool = False
    risk: str = ""
    priority: int = 99
    vh: str = ""                   # 값 지문(HMAC) — 원문 대신 오탐 허용 목록 대조에 쓴다 (D-31)
    fp: str = ""                   # 오탐 처리 사유 (있으면 검출 건수에서 뺀다)
    ok: str = ""                   # 사람 검토 '개인정보 맞음' (D-84) — 등급은 그대로 두고 따로 적는다
    group: str = ""                # 표지·붙임표 없는 13자리의 묶음 (loose13, D-241) — 검사하는 동안만 씀

    def to_dict(self) -> dict:
        return {
            "type_id": self.type_id, "type_name": self.type_name, "category": self.category,
            "grade": self.grade, "masked": self.masked, "evidence": list(self.evidence),
            "location": self.location, "column": self.column, "record_id": self.record_id,
            "start": self.start, "end": self.end,          # 레코드 안 글자 위치(값 아님) — [검출 값 보기]가 파일에서 다시 찾을 때 씀
            "sensitive_tags": list(self.sensitive_tags), "combo": self.combo, "risk": self.risk,
            "vh": self.vh, "fp": self.fp, **({"ok": self.ok} if self.ok else {}),
        }


class Ctx:
    """검사 중인 레코드의 문맥 정보 (3.1: 값 앞 30자, 뒤 10자, 표의 열 제목)."""

    def __init__(self, text: str, header_at: Callable[[int], str], custom: dict, near: str = "", kw_pairs: Optional[dict] = None):
        self.text = text
        self.near = near
        self.near_lines = ()                   # 앞 두 줄(줄마다) — D-192
        self.header_at = header_at
        self.custom = custom or {}
        self._kw_pairs = kw_pairs if kw_pairs is not None else {}
        self.dropped = None                    # 문맥으로 뺀 후보의 사유 Counter (D-142, Detector 가 넣어 줌)
        self.loose = {}                        # 표지·붙임표 없는 13자리: (시작, 끝) → (항목, 떨어져 있음, 검증번호가 있어야 함, 맞음, 약한 표지) (D-241)
        self.lot_hdr = ""                      # 위쪽 표 머리 줄(로트·제조번호 낱말) — 열 제목이 값과 이어지지 않는 형식용 (D-159)

    def keyword(self, type_id: str, keywords, m_start: int, m_end: int,
                before: int = 30, after: int = 10) -> Optional[str]:
        # 키워드 목록 자체로 구분 (D-133 — 전에는 개수로만 구분해 같은 항목·같은 개수의 다른 목록이 섞일 수 있었음)
        cache_key = (type_id, keywords if isinstance(keywords, tuple) else tuple(keywords))
        pairs = self._kw_pairs.get(cache_key)
        if pairs is None:
            kws = list(keywords) + list(self.custom.get(type_id, []))
            pairs = self._kw_pairs[cache_key] = tuple((k, k.lower(), _whole_word_re(k)) for k in kws if k)
        raw_hdr = self.header_at(m_start) or ""
        if raw_hdr:
            hdr_low = raw_hdr.lower()
            for orig, kl, ww in pairs:
                if kl in hdr_low and (ww is None or ww.search(hdr_low)):
                    return f"열 제목 '{raw_hdr}'"
        bwin = self.text[max(0, m_start - before): m_start].lower()
        awin = self.text[m_end: m_end + after].lower()
        for orig, kl, ww in pairs:
            if kl in bwin and (ww is None or ww.search(bwin)):
                return f"문맥 키워드 '{orig}'"
            if kl in awin:
                # 값 뒤의 낱말은 그 뒤에 다른 숫자 값이 이어지면 다음 값의 표지 — '회원코드 K… 여권번호 M…' (D-163)
                for mm in (ww.finditer(awin) if ww else re.finditer(re.escape(kl), awin)):
                    if not _NEXT_VALUE.match(self.text, m_end + mm.end()):
                        return f"문맥 키워드 '{orig}'"
        return None

    def header(self, pos: int) -> str:
        return self.header_at(pos) or ""


# 값 뒤 표지 바로 다음에 다른 값이 이어지는가 — '여권번호 M48…', '자택 031-…' (괄호 설명 '(생년월일, 만 35세)'는 아님, D-167)
_NEXT_VALUE = re.compile(r"(?:번호)?\s*[:：]?\s*[A-Za-z]?\d")


def _whole_word_re(k: str):
    """짧은 문맥 낱말은 다른 낱말 속에서 맞추지 않는다 — 'Adobe' 속 dob, 'PHP' 속 hp, 'Hotel' 속 tel, '모집' 속 집
    (D-163, Presidio 의 낱말 단위 문맥 방식). 그 밖의 낱말은 지금처럼 글자 포함으로 본다."""
    kl = k.lower()
    if kl == "ip":
        return re.compile(r"(?<![a-z])ip(?:v[46])?(?![a-z])")      # 'IPv4: …' 도 IP 표지 (D-167)
    if kl.isascii() and kl.isalpha() and len(kl) <= 3:
        return re.compile(r"(?<![a-z])" + re.escape(kl) + r"(?![a-z])")
    if len(kl) == 1 and "가" <= kl <= "힣":
        # 오른쪽도 낱말 끝이거나 조사·'전화/번호'만 — '집행'·'집계'·'집합' 속 '집'은 아님 (D-182, 제미나이 검토 M-02)
        return re.compile(r"(?<![가-힣])" + re.escape(kl) + r"(?:(?![가-힣])|(?=전화|번호|주소|에서|으로|에|은|는|이|도|의))")
    if kl in ("생년", "생일", "생년월일"):
        return re.compile(r"(?:(?<![발재학])|(?<=기재)|(?<=등재))" + kl)                  # '발생년월' 속 '생년' (D-194)
    if kl in _LEFT_BOUND_KW:
        return re.compile(r"(?<![가-힣])" + re.escape(kl))       # '중증질환자' 속 '환자', '일본인' 속 '본인' (D-182)
    return None


# '국제 전화'·'안내 번호'·'과제 번호' 속의 '제 전화'·'내 번호'·'제 번호'도 아님 (D-252)
_LEFT_BOUND_KW = {"환자", "본인", "집전화", "제 번호", "제 전화", "내 번호"}


def _kw_alt(keywords) -> str:
    """여러 표지를 한 번에 찾는 식 — 긴 것부터, 다른 낱말의 끝에서 걸리면 안 되는 것은 낱말 첫머리에서만 (D-252).
    앞 글자 확인을 낱말 뒤에 둔다 — 앞에 두면 정규식 엔진이 첫 글자로 건너뛰지 못해 일곱 배 느림"""
    return "|".join(re.escape(k) + (f"(?<![가-힣]{re.escape(k)})" if k in _LEFT_BOUND_KW else "") for k in sorted(keywords, key=len, reverse=True))


# 한 글자씩 띄운 숫자 구간 — 숫자 8개 이상이 모두 빈칸(또는 ' - ')으로 떨어져 있을 때만 (보통 묶음 '010 1234 5678' 은 해당 없음)
_SPACED_DIGITS = re.compile(r"(?<![0-9])[0-9](?:(?: | ?- ?)[0-9]){7,}(?![0-9])")
_SPACED_TYPES = frozenset(("rrn", "frn", "mobile", "tel", "card", "account", "driver"))


@dataclass
class TypeDef:
    id: str
    name: str
    category: str
    rank: int
    keywords: tuple
    pattern: re.Pattern
    check: Callable           # (m, ctx) -> (grade, [evidence], masked) | None
    needs_digit: bool = True
    group: int = 0


# 번호처럼 보여도 개인 식별번호가 아닌 문맥 (3.3 오탐 방지 목록 + 행정·계약·물품 번호 D-132)
NEG_CTX = (
    "주문번호", "송장", "운송장", "문서번호", "접수번호", "일련번호", "우편번호", "모델명", "제품번호",
    "품번", "바코드", "시리얼", "serial", "order", "invoice", "tracking", "금액", "합계",
    "공고번호", "공고 제", "고시번호", "고시 제", "훈령 제", "예규 제", "조례 제",
    "사건번호", "계약번호", "과제번호", "사업번호", "관리번호", "승인번호", "허가번호", "인가번호",
    "결재번호", "시행번호", "발급번호", "증서번호", "특허번호", "출원번호", "등록공고",
    "예산과목", "계정과목", "품목번호", "품목코드", "분류번호", "표준번호", "대표번호", "내선번호",
    "단가", "수량", "isbn", "issn", "isni", "doi", "uuid",
)
_NEG_RE = re.compile("|".join(re.escape(k.lower()) for k in sorted(NEG_CTX, key=len, reverse=True)))


# 값에 더 가까이 있는 개인정보 표지 — 번호 문맥 낱말보다 뒤(값 쪽)에 있으면 그 표지를 따른다
# ('바코드 확인 결제카드 5409-…', '문서번호 제2026-123호 담당 02-…'를 버리던 것, 2026-12-04 탐지 정확성 점검)
PII_LABELS = ("카드", "결제", "계좌", "입금", "예금주", "연락처", "전화", "휴대", "핸드폰", "담당", "문의", "성명", "이름",
              "주민", "외국인", "여권", "면허", "이메일", "고객", "신청인", "보호자", "수령인", "작성자", "자택")
_PII_LABEL_RE = re.compile("|".join(re.escape(k) for k in PII_LABELS))


def _neg_hit(ctx: Ctx, m, before: int = 25) -> Optional[str]:
    """값 바로 앞(25자)이나 열 제목의 번호 문맥 낱말(주문·문서·바코드 등) — 없으면 None. 버리지는 않는다.
    번호 문맥 낱말 뒤(값 쪽)에 개인정보 표지가 있으면 그 표지가 값의 표지이므로 None."""
    win = ctx.text[max(0, m.start() - before): m.start()].lower()
    hits = list(_NEG_RE.finditer(win))
    if hits:
        if _PII_LABEL_RE.search(win[hits[-1].end():]):
            return None
        return f"번호 문맥 낱말 '{hits[-1].group(0)}'"
    hdr = ctx.header(m.start())
    if hdr:
        h = _NEG_RE.search(hdr.lower())
        if h is not None:
            return f"번호 문맥 열 제목 '{h.group(0)}'"
    return None


def _neg_nearer(ctx, m, kws, before: int = 30) -> bool:
    """값 앞에서 번호 문맥 낱말(주문번호 등)이 항목 표지(면허 등)보다 값에 더 가까우면 True — '운전면허 소지, 주문번호 13-…' (D-163)"""
    win = ctx.text[max(0, m.start() - before): m.start()].lower()
    hits = list(_NEG_RE.finditer(win))
    if not hits:
        return False
    k = max(win.rfind(w) for w in kws)
    return hits[-1].start() > k >= 0


def _neg(ctx: Ctx, m, before: int = 25) -> bool:
    """번호 문맥이면 True 이고 버린 사유를 남긴다(설명 가능성, D-157)."""
    w = _neg_hit(ctx, m, before)
    if w:
        _drop(ctx, f"{w} 뒤의 값")
        return True
    return False


# ④ 13자리 숫자가 웹 주소·파일 경로·영문 식별자·시각 값 안에 있으면 주민·외국인번호가 아니다 (2026-12-04 공개 엔진 사례 점검, D-161)
_TIME_KEY = re.compile(r"(?<![A-Za-z])(?:created|updated|modified|deleted|expires?|expired|issued|last|start|end|update|create)?[_\-]?"
                       r"(?:at|time|timestamp|ts|date|millis|epoch|ms)[\"']?\s*[:=]\s*[\"']?$", re.I)
_TOKEN_STOP = set(" \t\r\n\"'()<>[]{},;|")


def _in_url(ctx, m) -> bool:
    """값이 웹 주소(://, www.) 낱말 안에 있는가 — 공백·따옴표·괄호에서 끊음 (D-163)"""
    s = ctx.text
    a = m.start()
    while a > 0 and s[a - 1] not in _TOKEN_STOP:
        a -= 1
    tok = s[a:m.start()]
    return "://" in tok or tok.lower().startswith("www.")


_DOI_PATH = re.compile(r"(?:^|doi:|/)10\.\d{4,9}/", re.I)
_PII_KEY_IN = re.compile(r"jumin|rrn|ssn|resident", re.I)


def _url_path(ctx, m) -> Optional[str]:
    """값이 웹 주소·DOI 의 경로 부분('?' 앞) 안에 있으면 그 이름 (D-192)"""
    s = ctx.text
    a = m.start()
    while a > 0 and s[a - 1] not in _TOKEN_STOP:
        a -= 1
    tok = s[a:m.start()]
    if "?" in tok or "=" in tok or _PII_KEY_IN.search(tok):
        return None
    if _DOI_PATH.search(tok):
        return "DOI"
    return "웹 주소" if "://" in tok or tok.lower().startswith("www.") else None


# 예시 문맥 (D-179, 2026-12-15 수행사 실제 공공데이터 결과): 지침·설명서의 '〈예시〉 공소외 김OO(9xxxxx-…)'처럼
# 작성 예로 든 값은 개인정보가 아니다. '공예시장' 같은 낱말 속 '예시'·'(예산'·이메일 도메인 'example.com' 은 빼고, '작성예시'·'기재예시' 는 넣음
EXAMPLE_WORD = re.compile(
    r"(?:(?<![가-힣])|(?<=작성)|(?<=기재)|(?<=입력)|(?<=표기)|(?<=활용)|(?<=적용)|(?<=부여)|(?<=작성\s))예시"
    r"|(?<![가-힣])예제|(?<![가-힣])샘플|(?<![가-힣])(?:작성|기재|입력)례(?=\s*[:：)\]〉>])|\(\s*ex\s*[.:：]"
    r"|(?<![\w@./-])(?:example|sample)\s*[:：]|(?<![\w@./-])ex\s*\)|(?<![\w@./-])e\.g\.(?![A-Za-z0-9])"
    r"|\(\s*예\s*[:：]|(?:^|(?<=\s))예\s*(?:\)|[:：](?=\s|$))",      # '예)홍길동(…)' 처럼 붙여 쓴 것도 (D-192)
    re.I)
# '예시'·'예제'·'샘플' 바로 뒤 한글이 조사·'문/값/란' 이 아니면 다른 낱말 — 이름 '예시원'·'샘플링' (D-182, 제미나이 검토 H-03)
_EX_QUICK = re.compile(r"예|샘|e\.g|ex|sample|[성재력]례", re.I)
_EXAMPLE_TAIL_OK = set("를는은와과로의에이가도만문값란입임처")
EXAMPLE_HEAD_MAX = 30          # 이 길이 이하의 줄에 예시 표지가 있으면 제목 줄로 보고 다음 몇 줄에도 적용 (scanner)
_EXAMPLE_NOUN = re.compile(r"자료|표|안(?![가-힣])")          # '예시자료:'·'예시표'·'예시안' (D-192)
_EXAMPLE_AFTER = re.compile(r"\s*[(\[〈<]\s*(?:예시|예)\s*[)\]〉>]")
# 줄 맨 앞의 '(예) 원본정보(1974.9.23.) → …' — 고르는 칸 '(예) (아니오)' 는 아님 (D-223)
_EXAMPLE_LEAD = re.compile(r"\s*[*※·•ㅇ○-]?\s*\(\s*예\s*\)(?!.*(?:아니|동의|□|☐|☑|√))")
_INLINE_VALUE = re.compile(r"\d{4}|@")


def _example_word_in(text: str, a: int = 0, b: Optional[int] = None) -> bool:
    b = len(text) if b is None else b
    for m in EXAMPLE_WORD.finditer(text, a, b):
        w = m.group(0)
        if w[-1] in "시제플" and m.end() < len(text) and "가" <= text[m.end()] <= "힣" and text[m.end()] not in _EXAMPLE_TAIL_OK \
                and _EXAMPLE_NOUN.match(text, m.end()) is None:
            continue
        if w[0] == "(" and _paren_closed(text, m.end(), b):
            continue                                  # '(예 : 2020-01-01), 주민번호 …' — 예시 괄호가 닫힌 뒤의 값은 예시가 아님 (D-207)
        return True
    return False


def _paren_closed(text: str, a: int, b: int) -> bool:
    depth = 1
    for c in text[a:b]:
        depth += (c == "(") - (c == ")")
        if depth == 0:
            return True
    return False


def _heading_text(line: str) -> str:
    """PDF 는 앞 표의 끝줄('...')과 제목이 한 줄로 붙어 나오기도 함: '... ... < (예시) 가명처리된 정보 >' (D-223)"""
    return line.strip().lstrip(".…· ")


def example_heading(line: str) -> bool:
    """'〈예시〉'·'<작성 예시>'·'[예시 1]' 처럼 짧은 줄에 예시 표지만 있는가 (D-179).
    '작성예시: 010-0000-0000' 처럼 값이 함께 든 줄은 그 줄만 예시이고 제목이 아님 (D-182, H-04)"""
    s = _heading_text(line)
    return 0 < len(s) <= EXAMPLE_HEAD_MAX and _INLINE_VALUE.search(s) is None and _example_word_in(s)


# 표·그림 제목으로 쓴 예시: '< (예시) 개인식별정보 가명처리 방법 >'·'[작성 예시]'·'표 3. 가명처리 예시' (D-207).
# '예시를 참고하여 작성하세요' 처럼 뒤에 실제로 채울 양식이 오는 안내는 아님
_EX_TITLE = re.compile(r"[<〈《\[【(「『].*[>〉》\]】)」』]|[(\[<〈【]\s*예시\s*\d*\s*[)\]>〉】].*|.*예시(?:\s*\d+)?")
_EX_NOT_TITLE = re.compile(r"참고|참조|따라|바랍|주세요|하세요|하십|보고\s|같이|처럼")


def example_title(line: str) -> bool:
    s = _heading_text(line)
    return example_heading(s) and _EX_TITLE.fullmatch(s) is not None and _EX_NOT_TITLE.search(s) is None


@functools.lru_cache(maxsize=4096)
def _example_hdr(hdr: str) -> bool:
    """예시를 적는 열인가 — 열 제목은 모든 행이 같아 한 번만 판정한다 (D-213)."""
    return _example_word_in(hdr)


def example_context(text: str, s: int, e: int, before: int = 40) -> bool:
    """값 바로 앞(같은 줄·같은 칸 40자)에 예시 표지가 있거나 바로 뒤에 '(예시)' 가 붙었는가 (D-179, 칸 경계 D-182)"""
    a = max(0, s - before)
    cut = max(text.rfind("\n", a, s), text.rfind("\t", a, s))
    if cut >= 0:
        a = cut + 1
    return _example_word_in(text, a, s) or _EXAMPLE_AFTER.match(text, e) is not None or _EXAMPLE_LEAD.match(text, a, s) is not None


def example_line_spans(text: str) -> list:
    """여러 줄이 한 덩어리로 들어온 글(pptx 글상자·html 문단)에서 '〈예시〉' 제목 줄과 그 뒤 빈 줄이 아닌 3줄의 구간 (D-182, M-05)"""
    out, left, pos = [], 0, 0
    for ln in text.split("\n"):
        end = pos + len(ln)
        if ln.strip():
            if example_heading(ln):
                left = 3
                out.append((pos, end))
            elif left > 0:
                left -= 1
                out.append((pos, end))
        pos = end + 1
    return out


# URN·MRN 처럼 쌍점으로 이은 영문 식별자 안의 번호 ('urn:mrn:iala:aton:kr:000306-…') — 사람에게 붙는 번호가 아님 (D-179)
# 마디는 영문·숫자만, 개인정보 표지어 마디가 없어야 함 — 'TEL:…/HP:…', 'Name:김민수/주민번호:…', 'user1:홍길동:…' 은 아님 (D-182, H-05)
_IDENT_STOP = set(" \t\r\n\"'()<>[]{},;|/=&?")
_IDENT_SEG = re.compile(r"[A-Za-z0-9._-]+")
_IDENT_PII_WORDS = {"hp", "tel", "phone", "mobile", "cell", "fax", "pw", "pwd", "passwd", "password", "pass", "rrn", "ssn", "jumin",
                    "card", "name", "id", "email", "mail", "addr", "address", "account", "acct", "birth", "dob", "user", "uid"}


_URL_TOKEN_END = re.compile(r"(?:https?://|www\.)[^\s<>\"'\[\]{}|]*[A-Za-z0-9/=_\-]$", re.I)


_URL_RIGHT = re.compile(r"[>)\]/?&#=]|\.(?:s?html?|php|jsp|aspx?|do)\b|[A-Za-z_]", re.I)


def url_continuation(text: str, s: int, e: int, prev_line: str) -> bool:
    """줄의 맨 앞에서 시작하는 숫자만으로 된 값이, 앞 줄 끝의 웹 주소(빈칸 없이 끝남)에서 줄이 바뀌어 이어진 것인가 —
    PDF·한글에서 '…/article/20' ⏎ '2204262206015>' 처럼 끊긴 웹 주소 속 숫자를 주민번호 등으로 잡던 오탐 (D-186, 2026-12-21 사용자 제보)"""
    if not text[s:e].isdigit():
        return False
    a = s
    while a > 0 and text[a - 1] not in " \t\r\n\"'()<>[]{}|,;":
        a -= 1
    if a == 0:
        before = prev_line or ""
    elif text[a - 1] == "\n":
        before = text[:a - 1]
    else:
        return False
    if text[a:s] and not re.fullmatch(r"[A-Za-z0-9/=_\-.]*", text[a:s]):
        return False
    # 값 바로 뒤가 웹 주소의 끝·이어짐(>·)·/·?·&·#·=·.html 등)이어야 함 — 줄 끝에 홀로 있는 13자리는 진짜 값일 수 있어 그대로 판정
    # (D-187, GPT 검토: 'https://…/board/20' ⏎ '8203011234565' 를 놓치던 것)
    if _URL_RIGHT.match(text, e) is None:
        return False
    return _URL_TOKEN_END.search(before) is not None


# 'telNo'·'juminNo'·'acct_no' 처럼 다른 말과 붙은 개인정보 칸 이름 (D-192). 'id'·'name'·'user' 는 일반 식별자에도 흔해 통째로 같을 때만
_IDENT_PII_PART = {"hp", "tel", "phone", "mobile", "mbl", "fax", "rrn", "ssn", "jumin", "card", "account", "acct", "birth", "pwd", "passwd",
                   "password", "email"}
_IDENT_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
_IDENT_TAIL = re.compile(r"(?:number|num|no|nm|val)$")


def _pii_key(seg: str) -> bool:
    if seg.lower().rstrip("0123456789_") in _IDENT_PII_WORDS:
        return True
    return any(p in _IDENT_PII_PART or _IDENT_TAIL.sub("", p) in _IDENT_PII_PART for p in (x.lower() for x in _IDENT_PART.findall(seg)))


def identifier_token(text: str, s: int) -> bool:
    a = s
    while a > 0 and text[a - 1] not in _IDENT_STOP:
        a -= 1
    tok = text[a:s]
    if not tok.endswith(":"):
        return False
    segs = tok[:-1].split(":")
    if segs[0].lower() in ("urn", "mrn", "oid", "did"):
        return True
    return (len(segs) >= 2 and all(_IDENT_SEG.fullmatch(x) for x in segs)
            and any(re.search(r"[G-Zg-z]", x) for x in segs)
            and not any(_pii_key(x) for x in segs))


def _code_like(ctx, m) -> Optional[str]:
    s = ctx.text
    a, b = m.start(), m.end()
    while a > 0 and s[a - 1] not in _TOKEN_STOP:
        a -= 1
    while b < len(s) and s[b] not in _TOKEN_STOP:
        b += 1
    tok = s[a:b]
    if "://" in tok or "\\" in tok or ("/" in tok and not re.search(r"[가-힣]", tok)):
        return "웹 주소·파일 경로 안"      # 한글이 섞인 빗금 목록('홍길동/9001011234568/…')은 경로가 아님 (D-167)
    pre, post = s[a:m.start()], s[m.end():b]
    if re.search(r"[A-Za-z][A-Za-z0-9]*[-_]$", pre) or re.match(r"^[-_.][A-Za-z0-9]*[A-Za-z]", post):
        return "영문 식별자에 붙은 숫자"
    if _TIME_KEY.search(s[max(0, m.start() - 30):m.start()]):
        return "시각 값(created_at 등)"
    return None


# ------------------------------------------------------------------ 마스킹
def mask_keep(v: str, head: int, tail: int) -> str:
    n = sum(c.isalnum() for c in v)
    out, i = [], 0
    for c in v:
        if c.isalnum():
            out.append(c if i < head or i >= n - tail else "*")
            i += 1
        else:
            out.append(c)
    return "".join(out)


def mask_rrn(v):
    d = digits(v)
    return f"{d[:6]}-{d[6]}******"


def mask_phone(v):
    d = digits(v)
    if d.startswith("82"):
        d = "0" + d[2:]
    head = "02" if d.startswith("02") else d[:3]
    rest = d[len(head):]
    return f"{head}-{'*' * (len(rest) - 4)}-{rest[-4:]}"


def mask_card(v):
    d = digits(v)
    return f"{d[:4]}-****-****-{d[-4:]}"


def mask_email(v):
    local, _, dom = v.partition("@")
    keep = local[:2] if len(local) > 2 else local[:1]
    return f"{keep}***@{dom}"


def mask_name(v):
    return v[0] + "*" if len(v) == 2 else v[0] + "*" * (len(v) - 2) + v[-1]


# ------------------------------------------------------------------ 검증 함수
def _birth_from_rrn(d: str) -> Optional[date]:
    if not d.isascii():
        return None             # 다른 문자권 숫자(태국 등) — 주민번호가 아니고, 아래 표에 없어 오류가 나던 결함 (2026-12-05)
    century = {"1": 1900, "2": 1900, "5": 1900, "6": 1900, "3": 2000, "4": 2000, "7": 2000, "8": 2000,
               "9": 1800, "0": 1800}[d[6]]
    try:
        b = date(century + int(d[:2]), int(d[2:4]), int(d[4:6]))
    except ValueError:
        return None
    return None if b > date.today() else b


_W = [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]


def rrn_checksum(d: str) -> bool:
    s = sum(int(a) * b for a, b in zip(d[:12], _W))
    return (11 - s % 11) % 10 == int(d[12])


def corp_checksum(d: str) -> bool:
    """법인등록번호(2024.11.29 이전 부여분)·재외국민 부동산등기용등록번호의 오류검색번호: 앞 12자리에 1·2를 번갈아 곱해
    더한 합의 (10 - 합 % 10) % 10 (「법인 및 재외국민의 부동산등기용등록번호 부여에 관한 규칙」 별표 5, D-81)."""
    s = sum(int(a) * (1 if i % 2 == 0 else 2) for i, a in enumerate(d[:12]))
    return (10 - s % 10) % 10 == int(d[12])


# 「법인 및 재외국민의 부동산등기용등록번호 부여에 관한 규칙」 별표 2(등기관서별 분류번호, 2025.10.31 개정)·별표 3(법인종류별 분류번호) — D-190
CORP_OFFICE_CODES = frozenset("""
1101 1103 2401 2501 2601 2701 2802 2841 2843 2844 2845 2846 2847 2849 2850 1201 1211 1244 1245 1301 1311 1312 1313 1314
1341 1342 1343 1344 1345 1346 1349 1354 1355 1356 1357 1360 1401 1411 1412 1413 1414 1441 1442 1443 1444 1445 1446 1447
1448 1449 1450 1451 1452 1501 1511 1512 1513 1541 1542 1543 1544 1545 1546 1601 1611 1612 1613 1614 1615 1642 1643 1644
1645 1646 1647 1648 1649 1650 1651 1701 1711 1712 1713 1714 1715 1716 1717 1718 1743 1744 1745 1747 1748 1749 1750 1751
1752 1754 1755 1756 1757 1758 1759 1760 1945 1946 1947 1948 1949 1950 1951 1952 1953 1954 1955 1801 1811 1849 1843 1844
2001 2011 2012 2013 2014 2043 2044 2045 2301 2341 1942 1915 1911 1912 1913 1914 1941 1943 1944 2046 2047 2049 2050 2052
2053 2054 2055 2056 2057 2058 2059 2060 2061 2101 2111 2112 2113 2141 2142 2143 2144 2145 2146 2147 2148 2149 2201 2241
""".split())
CORP_TYPE_CODES = frozenset("""
11 12 13 14 15 21 22 31 32 33 34 35 36 38 39 40 41 43 44 46 47 48 49 51 52 53 54 55 61 71 81 82 83 84 85 86
""".split())
RRN_NEW_SCHEME = date(2020, 10, 1)     # 이 무렵부터 뒷자리 지역번호·검증번호 없이 임의번호 (주민등록법 시행규칙 제2조, 2020.10.5 개정)
_CORP_KW = ("법인등록번호", "법인번호", "법인 등록번호", "등기번호", "법인등록")
# 같은 표지를 글자 사이를 띄어 쓴 꼴까지('법 인 등록번호'·'법 인 등 록 번 호' — PDF 표의 양쪽 맞춤, 사용자 제보 2026-12-22, D-207)
_CORP_LABEL = re.compile(r"법\s{0,3}인\s{0,3}(?:등\s{0,3}록(?:\s{0,3}번\s{0,3}호)?|번\s{0,3}호)|등\s{0,3}기\s{0,3}번\s{0,3}호")


def _corp_label_end(text: str) -> int:
    """마지막 법인 번호 표지가 끝나는 자리, 없으면 -1."""
    if "인" not in text and "기" not in text:
        return -1
    end = -1
    for x in _CORP_LABEL.finditer(text):
        end = x.end()
    return end


def _has_corp_label(text: str) -> bool:
    return _corp_label_end(text) >= 0


def frn_checksum(d: str) -> bool:
    """외국인등록번호 구 체계 검증식 (docs/DECISIONS.md D-03 참고)."""
    s = sum(int(a) * b for a, b in zip(d[:12], _W))
    return (13 - s % 11) % 10 == int(d[12])


_CORP_KW_NS = tuple(k.replace(" ", "") for k in _CORP_KW)


def _corp_header(ctx, m) -> bool:
    """표의 열 제목이 법인 번호 열인가 (D-141). '주민(법인)등록번호'처럼 개인 번호도 함께 받는 열은 아님.
    줄바꿈·공백이 낀 제목('법인\\n등록번호')도 알아본다 (D-146)."""
    hdr = re.sub(r"\s+", "", ctx.header(m.start()))
    return bool(hdr) and any(k in hdr for k in _CORP_KW_NS) and not any(k in hdr for k in ("주민", "외국인", "생년", "개인"))


# 생산·제조 식별번호 문맥 (D-142, 사용자 승인 2026-12-04). 영문은 낱말 경계로만 ('pilot'·'slot' 제외)
_LOT_RE = re.compile(r"로트|(?<![a-z])(?:lot|batch)(?![a-z])|배치\s*번호|제조\s*번호|자재\s*번호|생산\s*번호|유통\s*기한|제조\s*일자")
_PERSON_ID_RE = re.compile(r"주민|외국인")
_NUM_RUN = re.compile(r"\d{6}")


def _scope_before(ctx, m, before: int = 25) -> str:
    """값 바로 앞 문맥 — 앞에 다른 번호가 있으면 그 번호 뒤부터 (한 줄에 'LOT 번호 …, 주민번호 …'가 이어질 때 번호마다 따로 판정)"""
    win = ctx.text[max(0, m.start() - before):m.start()]
    last = None
    for last in _NUM_RUN.finditer(win):
        pass
    return (win[last.end():] if last else win).lower()


def _lot_context(ctx, m):
    """(LOT 문맥 있음, 주민·외국인 문맥 있음) — 앞 문맥과 표 열 제목에서"""
    scope = _scope_before(ctx, m)
    hdr = ctx.header(m.start()).lower()
    # 표 머리 줄 (D-159): PDF·한글·파워포인트·이미지 표는 열 제목이 값과 이어지지 않아, 위쪽에서 본 '로트번호·제조일자' 머리 줄을 씀
    lot = bool(_LOT_RE.search(scope) or (hdr and _LOT_RE.search(hdr)) or _hdr_conflict(ctx))
    person = bool(_PERSON_ID_RE.search(scope) or (hdr and _PERSON_ID_RE.search(hdr)))
    return lot, person


_LONG_NUM = re.compile(r"\d{6,}")
# 표 머리 줄로 기억할 '사람 번호가 아닌 번호 열' 낱말 — 금액·합계·수량처럼 약한 낱말은 뺀다 (D-159)
_HDR_NEG_RE = re.compile(r"바코드|주문\s*번호|송장|운송장|일련\s*번호|시리얼|serial|접수\s*번호|문서\s*번호|모델명|제품\s*번호|품번|"
                         r"품목\s*코드|isbn|관리\s*번호|승인\s*번호|계약\s*번호|사건\s*번호|공고\s*번호")


def lot_header_line(text: str) -> bool:
    """표 머리 줄로 보이는 줄 (D-159): 로트·제조번호, 번호 문맥(바코드·주문번호 등), 법인 번호 낱말이 있고
    긴 숫자(6자리 이상)가 없는 짧은 줄. 주민·외국인 낱말도 있으면 개인정보 표이므로 기억하지 않는다."""
    if len(text) > 160 or _LONG_NUM.search(text.replace("-", "")) or _PERSON_ID_RE.search(text):
        return False
    low = text.lower()
    return bool(_LOT_RE.search(low) or _HDR_NEG_RE.search(low) or _has_corp_label(text))


def _hdr_conflict(ctx) -> bool:
    """위쪽 표 머리 줄이 로트·번호 문맥인지 (값과 열 제목이 이어지지 않는 형식용, D-159)"""
    h = ctx.lot_hdr.lower() if ctx.lot_hdr else ""
    return bool(h) and bool(_LOT_RE.search(h) or _HDR_NEG_RE.search(h))


def _drop(ctx, reason: str):
    if ctx.dropped is not None:
        ctx.dropped[reason] += 1
    return None


_ORG_MARK = re.compile(r"\(주\)|㈜|주식회사|\(재\)|재단법인|\(사\)|사단법인|\(유\)|유한회사|유한책임회사|합자회사|합명회사|\(합\)")


def _org_record(ctx, d: str) -> bool:
    """줄(행)이나 바로 앞 줄에 법인 표기('(주)'·'주식회사' 등)가 있고 법인등록번호 검증식이 맞는 번호 (D-141).
    표 구조를 넘겨받지 못하는 HTML·한글·PDF 표에서 열 제목 대신 쓰는 근거. 주민·외국인 검증식이 맞는 번호에는 쓰지 않는다(호출 쪽에서 확인)."""
    return corp_checksum(d) and bool(_ORG_MARK.search(ctx.text) or (ctx.near and _ORG_MARK.search(ctx.near)))


def _surely_corp(ctx, m, d: str) -> bool:
    """주민·외국인 검증식에 우연히 맞아도(법인번호 약 10개 중 1개) 법인등록번호로 보는 값 (D-207, 사용자 제보 2026-12-22).
    넷 다 맞아야 한다: ① 앞 6자리가 등기관서·법인 종류 번호 ② 법인 검증식 맞음 ③ 법인등록번호 표지(바로 앞·열 제목·머리 줄)나
    같은 줄·앞 줄의 법인 표기(㈜·주식회사) ④ 주민·외국인·생년 표지가 없음."""
    if not (d[:4] in CORP_OFFICE_CODES and d[4:6] in CORP_TYPE_CODES and corp_checksum(d)):
        return False
    hdr = (ctx.header(m.start()) or "") + " " + (ctx.lot_hdr or "")
    if _PERSON_NO.search(_scope_before(ctx, m)) or _PERSON_NO.search(hdr):
        return False
    near = ctx.text[max(0, m.start() - 20):m.start()] + " " + hdr
    if _has_corp_label(near) or _corp_header(ctx, m):
        return True
    return _org_record(ctx, d) and not _STAFF.search(ctx.text)


# 회사 이름만으로 법인번호라고 볼 때, 같은 줄에 직원 개인을 적는 말이 있으면 빼지 않고 '의심'으로 둔다 (D-211, 외부 검토에서 재현).
# '대표·대표이사·담당자'는 업체 목록에 늘 나오는 말이라 넣지 않음. '직원 수 120명'은 사람 이름표가 아님
_STAFF = re.compile(r"(?:직원|사원|근로자|종업원|재직자|퇴직자|입사자|피보험자|수급자)(?!\s*(?:수|현황|\d[\d,]*\s*(?:명|인)|\())|재직|입사|퇴사")


_PERSON_NO = re.compile(r"주민|외국인|생년|(?<![가-힣])민번|민증\s*번호|(?<![a-z])(?:rrn|frn|jumin|ihidnum)", re.I)


def _frn_yields_to_corp(ctx, m) -> bool:
    """외국인 번호 모양 값을 법인등록번호로 넘기는 경우 (D-136·D-137·D-141): 값 바로 앞 20자 안에 법인 표지가 '외국인' 표지보다
    번호에 가깝게 있거나, 표의 열 제목이 '법인등록번호'. 외국인 탐지와 법인 탐지가 같은 규칙을 써야 둘 다 버리는 값이 없다 (D-150 보완)."""
    near_f = ctx.text[max(0, m.start() - 20):m.start()]
    corp_end = _corp_label_end(near_f)
    for_end = near_f.rfind("외국인") + len("외국인") if "외국인" in near_f else -1
    if corp_end >= 0 and corp_end > for_end:
        return True
    return bool(_corp_header(ctx, m))


def _ean13_kr(d: str) -> bool:
    """한국 상품 바코드(GS1 국가 코드 880, EAN-13 검증식 맞음). 880 으로 시작하는 13자리는 주민번호로 읽으면 1988년생 모양이 된다 (D-152)"""
    if len(d) != 13 or not d.startswith("880"):
        return False
    s = sum(int(x) * (3 if i % 2 else 1) for i, x in enumerate(d[:12]))
    return (10 - s % 10) % 10 == int(d[12])


_HYPHEN_BEFORE = re.compile(r"\d-$")
_HYPHEN_AFTER = re.compile(r"-\d")
_STD_CODE_BEFORE = re.compile(r"(?<![A-Za-z])(?:isbn|issn|isni|doi|e-?isbn)(?:-1[03])?(?![A-Za-z])[^\n]{0,6}$", re.I)


# 붙여 쓴 특허·실용신안·디자인·상표 등록번호 '10-0512322-0000' → 1005123220000 (D-207, 사용자 제보 2026-12-22):
# 권리 종류 10·20·30·40 + 7자리 + 0000. 2010년 5월 12일생 모양과 겹친다
_IP_WORD = re.compile(r"특허|실용신안|디자인\s*등록|상표|발명|출원|patent", re.I)


def _ip_right_no(ctx, m, d: str, ok: bool, birth) -> Optional[str]:
    if not m.group(0).isdigit() or _PERSON_NO.search(_scope_before(ctx, m)) or _PERSON_NO.search(ctx.header(m.start()) or ""):
        return None
    before = ctx.text[max(0, m.start() - 40):m.start()]
    word = _IP_WORD.search(before) or _IP_WORD.search(ctx.header(m.start()) or "")
    old = birth < RRN_NEW_SCHEME
    if d[:2] in ("10", "20", "30", "40") and d[9:12] == "000" and (word or (d[12] == "0" and not ok and old)):
        return "특허·상표 등 등록번호(권리 종류 + 7자리 + 0000)"
    return None


# 안내문·양식에 견본으로 적는 뒷자리: 1234567·2234567(성별 + 234567)·2345678, 1111111·2222222, 1000000 (D-207, 사용자 제보 2026-12-22)
_FILLER_TAIL = re.compile(r"\d234567|2345678|3456789|4567890|5678901|(\d)\1{6}|\d0{6}")


def _id13(foreign: bool):
    genders = "5678" if foreign else "123490"
    tid = "frn" if foreign else "rrn"
    kws = ("외국인", "등록번호", "체류") if foreign else ("주민", "주민번호", "주민등록", "등록번호", "생년")

    def check(m, ctx):
        raw = m.group(0)
        d = digits(raw)
        if len(d) != 13 or d[6] not in genders or len(set(d)) < 3:
            return None
        birth = _birth_from_rrn(d)
        if birth is None:
            return None
        if "." in raw and not (_PERSON_ID_RE.search(_scope_before(ctx, m)) or _PERSON_ID_RE.search(ctx.header(m.start()))):
            return None                          # 900101.1234567 — 소수와 구분되지 않아 '주민·외국인' 표지가 있을 때만 (D-164, KDPII 표기 변형)
        if "-" not in raw and "." not in raw and _neg(ctx, m):     # 바코드·주문번호 등 문맥의 13자리 숫자 (DECISIONS D-04)
            return None
        # 붙임표로 앞뒤 숫자 묶음과 이어진 긴 코드의 일부 ('20-820301-1234565-628' 같은 ISBN·관리번호) — 주민·외국인번호가 아님 (D-185)
        if ("-" in raw and (_HYPHEN_BEFORE.search(ctx.text, max(0, m.start() - 2), m.start()) or _HYPHEN_AFTER.match(ctx.text, m.end()))
                and not _PERSON_ID_RE.search(_scope_before(ctx, m))       # '주민번호 …' 처럼 표지가 바로 앞이나 열 제목에 있으면 그대로 판정 (열 제목은 D-192)
                and not _PERSON_ID_RE.search(ctx.header(m.start()))):
            return _drop(ctx, "붙임표로 앞뒤 숫자와 이어진 긴 코드의 일부")
        # 국제 표준 도서·연속간행물·저작자 번호 표지 바로 뒤 — 붙임표가 있어도 뺌 (전에는 '의심', D-185)
        if _STD_CODE_BEFORE.search(_scope_before(ctx, m)):
            return _drop(ctx, "ISBN·ISSN·ISNI·DOI 표지 뒤의 번호")
        code = _code_like(ctx, m) if raw.isdigit() else None      # 붙임표를 쓴 번호는 코드·경로 값이 아님(D-167 — '홍길동/900101-…', 'ID-900101-…')
        if code and not _PERSON_ID_RE.search(_scope_before(ctx, m)):
            return _drop(ctx, f"{code}의 13자리 숫자")          # D-161 ④
        ok = frn_checksum(d) if foreign else rrn_checksum(d)
        if _surely_corp(ctx, m, d):
            return _drop(ctx, "법인등록번호 — 등기관서·법인 종류 번호, 법인 검증번호, 법인 표기가 모두 맞음")     # D-207
        ip = _ip_right_no(ctx, m, d, ok, birth)
        if ip:
            return _drop(ctx, ip)                              # D-207
        filler = _FILLER_TAIL.fullmatch(d[6:]) is not None
        if d[6:] == "1234567" or (filler and not ok):          # 1234567 은 검증번호가 우연히 맞아도(약 9%) 뺌 — 사용자 결정 2026-12-22
            return _drop(ctx, "뒷자리가 이어지거나 반복되는 숫자(1234567 등) + 검증번호 불일치 — 작성 예시 번호")     # D-207
        # 웹 주소·DOI 경로 안의 붙임표 13자리 ('…/ntnadmNews/210315-3124567') — 글 번호 (D-192). '?jumin=…' 같은 물음표 뒤 값은 유출일 수
        # 있어 그대로 두고, 옛 체계 검증번호가 맞으면 지우지 않고 '의심'으로만 낮춘다(DOI 는 뺌)
        path = _url_path(ctx, m) if "-" in raw else None
        if path and not _PERSON_ID_RE.search(_scope_before(ctx, m)) and (path == "DOI" or not ok or birth >= RRN_NEW_SCHEME):
            return _drop(ctx, f"{path} 경로 안의 13자리 숫자")
        if not foreign and d[6] in "90":
            # 일곱째 자리 9·0 은 1800~1899년 출생 — 살아 있는 사람의 번호가 아니라 개인정보가 아니다(개인정보 보호법 제2조제1호).
            # 실제로는 '110111-0…' 같은 법인등록번호(등기소 4자리 + 법인 종류 2자리 + 일련번호)가 대부분 (D-184, 수행사 결과 주민번호 443건 중 259건)
            # 전에는 '주민' 표지가 있거나 검증번호가 맞으면 '의심'으로 남겼음(D-81)
            return _drop(ctx, "일곱째 자리 9·0(1800년대 출생 모양) — 살아 있는 사람 번호 아님, 법인등록번호 등")
        # 붙임표가 있어도 바로 앞이 주문·문서번호 등 번호 문맥이면 로트 문맥과 같게 다룬다 (D-161 ⑤ — 전에는 검증번호가 맞으면 '확실')
        negc = _neg_hit(ctx, m) if "-" in raw else None
        corp_near = False
        if foreign:
            # '법인등록번호'는 외국인 문맥 낱말 '등록번호'를 품고 있어 외국인 번호로 잘못 잡혔음 (D-136):
            # 바로 앞에 법인 표지가 있고 '외국인' 표지가 없으면 법인 번호로 본다
            # 같은 20자 안에 두 표지가 함께 있으면 번호에 더 가까운 쪽이 이긴다 (D-137 — 외국인 표지가 있으면 무조건 외국인으로 보던 것을 고침)
            if _frn_yields_to_corp(ctx, m):
                # 외국인 검증식이 맞으면 버리지 않고 '의심'으로 남겨 사람이 보게 한다 (2026-12-04 사용자 결정 — 개인정보 우선, D-157)
                if not ok:
                    return _drop(ctx, "법인 표지가 '외국인' 표지보다 가까움 + 외국인 검증번호 불일치 — 법인등록번호로 봄")
                corp_near = True
            elif ok and ctx.lot_hdr and _has_corp_label(ctx.lot_hdr) and "외국인" not in ctx.text[:m.start()]:
                corp_near = True                    # 위쪽 표 머리 줄이 '법인등록번호' (값과 열 제목이 이어지지 않는 형식, D-159)
            near_f = ctx.text[max(0, m.start() - 20):m.start()]
            for_end = near_f.rfind("외국인") + len("외국인") if "외국인" in near_f else -1
            if not ok and for_end < 0 and "외국인" not in ctx.header(m.start()) and _org_record(ctx, d):
                return _drop(ctx, "법인 표기 줄의 법인 번호 + 외국인 검증번호 불일치")   # (D-141 — 외국인 검증식이 맞으면 남김)
        # 로트·제조번호 문맥 (D-142): 검증번호가 틀린 옛 체계 번호면 제품 번호로 보고 뺀다(사유 기록).
        # 검증번호가 맞거나, 검증번호 없는 새 체계(2020.10 이후) 생년이거나, 주민·외국인 표지도 함께 있으면
        # 지우지 않고 '의심'으로 낮춰 사람이 보게 한다 (새 체계는 2026-12-04 사용자 결정으로 버리지 않음 — 개인정보 우선, D-157)
        lot, person = _lot_context(ctx, m)
        if negc and not person and not ok and birth < RRN_NEW_SCHEME:
            return _drop(ctx, f"{negc} + 검증번호 불일치")
        if lot and not person and not ok and birth < RRN_NEW_SCHEME:
            return _drop(ctx, "LOT·제조번호 문맥 + 검증번호 불일치")
        kw = ctx.keyword(tid, kws, m.start(), m.end())
        # 한국 상품 바코드 (D-152): 열 제목이 값과 이어지지 않는 HTML·한글·PDF 표에서는 '바코드' 문맥이 안 보여 남았음.
        # 하이픈 없음 + 주민·외국인 표지 없음 + 검증번호 틀림 + 880 EAN-13 검증식 맞음이면 뺀다.
        # 1988년생의 진짜 옛 체계 번호는 검증번호가 맞아 영향 없고, 1988년은 2020.10 이후 새 체계와도 겹치지 않는다.
        if not ok and "-" not in raw and not kw and _ean13_kr(d):
            _note13(ctx, m, tid, person)
            return _drop(ctx, "한국 상품 바코드(EAN-13) 모양 + 검증번호 불일치")
        rrn_ctx = bool(kw and "주민" in kw)        # '주민등록번호' 열·표지어처럼 주민번호라고 적혀 있음
        # 법인등록번호 모양 (D-190, 사용자 결정 2026-12-21 안 A): 앞 4자리가 등기관서별 분류번호(별표 2), 5~6자리가 법인종류별
        # 분류번호(별표 3) — 「법인 및 재외국민의 부동산등기용등록번호 부여에 관한 규칙」 제2조. '110111-…' 은 생년월일 모양(1911·2011-01-11)과 겹친다.
        # 주민 검증번호가 틀리거나 1920년 이전 출생 모양이면 법인번호로 보고 뺀다. 2020.10 이후 출생 모양(검증번호 없는 새 체계)은 빼지 않는다
        corp_shape = not foreign and d[:4] in CORP_OFFICE_CODES and d[4:6] in CORP_TYPE_CODES
        if corp_shape and not rrn_ctx and birth < RRN_NEW_SCHEME:
            if not ok:
                _note13(ctx, m, tid, person)
                return _drop(ctx, "법인등록번호 모양(등기관서·법인 종류 번호) + 주민 검증번호 불일치")
            if birth.year < 1920:
                return _drop(ctx, "법인등록번호 모양(등기관서·법인 종류 번호) + 1920년 이전 출생 모양")
        # 법인등록번호 열의 값이 주민 검증식에도 맞음 (D-146): 1800년대 생 모양(일곱째 자리 9·0)은 살아 있는 사람의 번호가
        # 아니므로 뺀다. 그 밖에는 지우지 않고 '의심'으로 낮춰 사람이 보게 한다(D-81 — 주민번호는 놓치는 피해가 큼)
        corp_col = not foreign and ok and not rrn_ctx and _corp_header(ctx, m)
        if corp_col and d[6] in "90":
            return _drop(ctx, "법인등록번호 열 + 1800년대 생 모양")
        if not foreign and not ok and not rrn_ctx:
            # 법인등록번호와 모양이 같다 (사용자 제보 2026-12-01: 140111-0049096, D-81)
            if d[6] in "90":                    # 1800년대 출생 — 살아 있는 사람의 번호가 아님(개인정보 보호법 제2조제1호)
                return None
            near = ctx.text[max(0, m.start() - 20):m.start()]
            # 법인 표기 줄 규칙은 2020.10 이전 생년 모양만 — 새 체계 주민번호(검증번호 없음)를 지우지 않도록
            if _has_corp_label(near) or _corp_header(ctx, m) or (birth < RRN_NEW_SCHEME and _org_record(ctx, d)):
                return None                     # '법인등록번호 …'처럼 법인 번호라고 적혀 있음(앞 글이나 표의 열 제목, D-141)
        # 주민 검증번호는 틀리고 법인등록번호 검증식은 맞아도 지우지 않는다: 2020.10 이후 번호를 바꾼 사람의 새 체계 번호가
        # 우연히 맞을 수 있고(약 10분의 1), 주민번호는 놓치는 피해가 커서 '의심'으로 남기고 근거를 적는다 (사용자 결정 2026-12-01, D-81 수정)
        corp_like = (not foreign and not ok and not rrn_ctx and birth < RRN_NEW_SCHEME and d[6] in "12" and corp_checksum(d))
        ev = ["생년월일 유효"]
        if corp_shape and ok:
            ev.append("법인등록번호 모양(등기관서·법인 종류 번호)과도 맞음 — 법인 번호면 '이 값은 항상 제외'로 정리")   # D-190
        hyphen = "-" in raw
        hdr = ctx.header(m.start())
        # 주민·외국인이라는 표지도, 붙임표·점도 없이 적힌 13자리 — 날짜와 금액, 일련번호도 같은 꼴이다 (D-241)
        loose = (not hyphen and "." not in raw and not person and not _PERSON_NO.search(kw or "")
                 and not _PERSON_NO.search(_scope_before(ctx, m)) and not (hdr and _type_label(tid, hdr)))
        if ok and loose and not kw and birth >= RRN_NEW_SCHEME:
            grade = "suspect"
            ev.append("검증번호 일치 — 2020.10 이후 출생 번호에는 검증번호가 없어 우연히 맞은 것일 수 있음")
        elif ok:
            grade = "sure"
            ev.append("검증번호 일치")
        elif foreign:
            ev.append("검증번호 불일치")
            grade = "likely" if (hyphen or kw) else "suspect"
        elif birth >= RRN_NEW_SCHEME:
            ev.append("검증번호 불일치(2020.10 이후 새 체계 — 검증번호 없음)")
            grade = "likely" if (hyphen or kw) else "suspect"
        else:
            # 2020.10 이전 출생은 옛 체계라 검증번호가 맞아야 함 → 틀리면 오타·다른 번호일 가능성이 큼.
            # 다만 2020.10 이후 번호를 바꾼 사람은 새 체계라 틀릴 수 있어 '의심'으로 남긴다('주민' 문맥이 있으면 '가능성 높음').
            ev.append("검증번호 불일치(2020.10 이전 출생 번호는 맞아야 함 — 번호 변경자이거나 다른 번호일 수 있음)")
            grade = "likely" if rrn_ctx else "suspect"
            if corp_like:
                ev.append("법인등록번호 형식과도 맞음 — 법인 번호면 '이 값은 항상 제외'로 정리")
        if grade == "sure" and birth.year < 1920:
            # 1920년 이전 출생 — 생존 가능성이 낮아 낮춤 (D-142). 숫자표의 13자리가 검증번호만 우연히 맞는 경우가 많아
            # '주민' 표지가 없으면 '의심'까지 (D-180, 실제 공공데이터 결과 309건)
            grade = "likely" if rrn_ctx else "suspect"
            ev.append("1920년 이전 출생 번호")
        if filler:
            grade = "suspect"
            ev.append("뒷자리가 이어지거나 반복되는 숫자 — 작성 예시 번호일 수 있음")
        if lot:
            grade = "suspect"
            ev.append("LOT·제조번호 문맥과 충돌" + (" — 주민·외국인 표지도 있음" if person else ""))
        elif negc and not person:
            grade = "suspect"
            ev.append(f"{negc} — 주민·외국인번호 판단과 충돌")
        elif path and not person:
            grade = "suspect"
            ev.append("웹 주소 경로 안의 숫자 — 글 번호일 수 있음")
        if corp_col:
            grade = "suspect"
            ev.append("법인등록번호 열과 충돌 — 주민 검증식도 맞음")
        if corp_near:
            grade = "suspect"
            ev.append("법인 표지와 충돌 — 외국인 검증식 맞음")
        if (ok and not rrn_ctx and grade == "sure" and d[:4] in CORP_OFFICE_CODES and d[4:6] in CORP_TYPE_CODES
                and not _PERSON_NO.search(ctx.header(m.start()) or "") and not _PERSON_NO.search(_scope_before(ctx, m)) and _org_record(ctx, d)):
            grade = "suspect"
            ev.append("법인 표기 줄의 법인번호 모양과도 맞음 — 직원 개인 번호일 수 있어 남김")      # D-211
        # 표지도 열 제목도 붙임표도 없고 검증번호까지 틀림 — 같은 쪽 앞쪽에도 신분 번호 낱말이 없으면 scanner 가 뺀다 (붙여 쓴 것은 D-210,
        # 6자리와 7자리가 빈칸이나 칸으로 나뉜 것은 사용자 결정 2026-12-25, D-244)
        if (not ok and not hyphen and "." not in raw and not kw and not person and birth < RRN_NEW_SCHEME
                and not (ctx.header(m.start()) + ctx.header(m.end() - 1)).strip()):
            ev.append(BARE13)
        if loose:
            ctx.loose[m.span()] = (tid, not raw.isdigit(), birth < RRN_NEW_SCHEME, ok, bool(kw))
        if kw:
            ev.append(kw)
        return grade, ev, mask_rrn(raw)
    return check


def _note13(ctx, m, tid: str, person) -> None:
    """바코드·법인번호 모양이고 검증번호가 틀려서 빼는 13자리 — 결과에는 안 나와도 같은 꼴 번호의 수에는 넣는다 (D-241).
    검증번호가 우연히 맞은 나머지(열에 하나쯤)가 '확실'로 남지 않게."""
    raw = m.group(0)
    if "-" not in raw and "." not in raw and not person:
        ctx.loose[m.span()] = (tid, not raw.isdigit(), True, False, False)


# 모든 줄에서 찾으므로 한글과 영문을 나눔 — 갈래가 모두 정해진 글자로 시작해야 빠르고(대소문자 무시는 그렇지 않음), 영문이 없는 줄은 영문을 보지 않음 (D-251)
_ID_TALK_KO = re.compile(r"주\s*민\s*(?:등\s*록|번\s*호|\(|[nN][oO](?![A-Za-z])|#)|외\s*국\s*인|생\s*년\s*월\s*일|실\s*명|고\s*유\s*식\s*별|본\s*인\s*확\s*인|신\s*분|"
                         r"개\s*인\s*(?:식별\s*)?번\s*호|민번|민증")
_ID_TALK_EN = re.compile(r"jumin|resident|foreign|alien|passport|ihidnum|(?:rrn|frn|ssn)(?<![a-z]...)|birth(?<![a-z]birth)|res[ _]?no(?<![a-z]resno)(?<![a-z]res[ _]no)(?![a-z])")
_LATIN3 = re.compile(r"[A-Za-z]{3}")
# 주민·외국인등록번호의 이름 — '외국인 투자'·'신분 확인'·'생년월일'은 번호의 이름이 아님 (D-251)
_ID_NO_NAME = re.compile(r"주\s*민\s*(?:등\s*록)?\s*번\s*호|주\s*민\s*등\s*록\s*(?=$|[\t|/·,)\]])|주\s*민\s*\([^()\n]{1,12}\)\s*(?:등\s*록)?\s*번\s*호|주\s*민\s*(?:no(?![a-z])|#)|"
                         r"(?<![가-힣])민번(?![가-힣])|민증\s*번\s*호|외\s*국\s*인\s*(?:등\s*록)?\s*번\s*호|"
                         r"(?:실\s*명|신\s*분(?:\s*증)?|고\s*유\s*식\s*별|본\s*인\s*확\s*인|개\s*인\s*식\s*별)\s*(?:확\s*인\s*)?번\s*호|jumin|ihidnum|"
                         r"(?<![a-z])(?:rrn|frn|ssn)|(?:resident|foreign(?:er)?|alien)\s*(?:reg(?:istration|\.)?)?[ _.-]*(?:no|num|id)", re.I)


_ID_FOREIGN = re.compile(r"외\s*국\s*인|foreign|alien|passport|(?<![a-z])frn", re.I)
TALK_WIDE, TALK_NAME, TALK_FOREIGN = 1, 2, 4


def id_talk(text: str) -> int:
    """사람의 신분 번호를 다루는 글인가 — 표 머리 줄·양식 제목·JSON 이름표 (D-210). 0 이면 아님. 아니면 다음을 더한 값 (D-251):
    TALK_WIDE '외국인'·'신분'·'생년월일' 같은 말이 있음 — 검증번호가 틀린 값도 바로 빼지는 않음
    TALK_NAME '주민등록번호' 같은 번호의 이름이 있음 — 표지가 있는 것으로 보아 등급도 지킴
    TALK_FOREIGN '외국인'이 있음 — 외국인등록번호 꼴은 빼지 않음"""
    if _ID_TALK_KO.search(text) is None and (_LATIN3.search(text) is None or _ID_TALK_EN.search(text.lower()) is None):
        return 0
    return TALK_WIDE | (TALK_NAME if _ID_NO_NAME.search(text) else 0) | (TALK_FOREIGN if _ID_FOREIGN.search(text) else 0)


# ------------------------------------------------------------------ 표의 칸·열 이름으로 거르기 (D-194, 수행사 정형데이터 결과)
_CELL_LABEL = {
    "rrn": re.compile(r"주민|외국인|(?<![발재학])생년|실명|고유\s*식별|본인\s*확인|개인\s*(?:식별\s*)?번호|신분|(?<![가-힣])민번|민증|(?<![a-z])(?:frn|foreign(?:er)?|alien)(?![a-z])|"
                      r"jumin|rrn|ssn|ihidnum|resident|reg(?:ist\w*)?_?no", re.I),
    "card": re.compile(r"(?<!관리)카드|결제|신용|card|credit|(?<![a-z])(?:pay|payment|pan)(?![a-z])", re.I),
    "driver": re.compile(r"면허|고유\s*식별|driver|licen[cs]e", re.I),
    "passport": re.compile(r"여권|신분|실명|고유\s*식별|본인\s*확인|passport|(?<![a-z])(?:pass|pspt)(?![a-z])", re.I),
    "mobile": re.compile(r"전화|휴대|핸드폰|연락|폰|문의|팩스|국번|지역\s*번호|phone|(?<![a-z])(?:tel|hp|mobile|cell|fax)", re.I),
    "vehicle": re.compile(r"차량|자동차|번호판|등록번호|car|vehicle", re.I),
    "birth": re.compile(r"(?:(?<![발재학])|(?<=기재)|(?<=등재))생(?:년|일)|출생|birth", re.I),
    "account": re.compile(r"계좌|통장|입금|예금|환급|환불|이체|지급|정산|출금|수납|급여|account|acct", re.I),
}
_CELL_LABEL["frn"] = _CELL_LABEL["rrn"]
_CELL_LABEL["tel"] = _CELL_LABEL["mobile"]
_PLAIN_REG_NO = re.compile(r"^\W*등록\s*번호\W*$")          # 앞에 '사업자'·'차량' 같은 말이 없는 '등록번호' 열은 주민·외국인 번호일 수 있음
_BARE_NO = re.compile(r"^\W*(?:식별\s*)?번호\W*$")           # 무슨 번호인지 알 수 없는 열 — 코드 열로 단정하지 않음
_SPLIT_PART = re.compile(r"^\s*(?:(?:앞|뒤|뒷|중간|가운데|끝|국번|가입자|지역)\s*(?:자리|번호)?|식별\s*번호|번호|년|연도|월|일)\s*\(?\d?\)?\s*$|^\s*\(?\d\)?\s*$")
_GEO_HDR = re.compile(r"위도|경도|(?<!계)좌표|지오메트리|^\W*(?:형상|도형)\W*$|공간\s*정보|(?<![a-z])(?:lat|lon|lng|latitude|longitude|geom|geometry|wkt)(?![a-z])", re.I)
# 코드·ID·날짜·치수 열, 물건·시설에 붙는 번호 열 — 사람 번호가 아님
_CODE_HDR = re.compile(r"아이디|코드|순번|식별자|년월|연월|일자|일시|날짜|년도|연도|금액|수량|면적|길이|너비|높이|중량|건수|합계|"
                       r"(?:고유|일련|관리|연계|재고|제조|자산|계량기|기물|인증|증권|간행물|토지|필지|건물|시설|화장실|조문|법인|허가|신고|출원|공개|그룹)\s*번호|"
                       r"(?-i:I[Dd](?![a-z]))|(?<![A-Za-z])(?:id|key|seq|code|cd|sn|idx)(?![A-Za-z])", re.I)
# 무슨 번호인지 모호한 열 — 버리지 않고 '의심'으로 (외부 검토에서 '신청인 번호'·'본인확인번호' 놓침 재현)
_ANY_NO_HDR = re.compile(r"번호|(?<![A-Za-z])no(?![A-Za-z])", re.I)
_PERSON_HDR_WORD = re.compile(r"회원|고객|본인|신청인|이용자|사용자|가입자|직원|사원|환자|학생|민원인|대표자|보호자|수급자|"
                              r"(?<![a-z])(?:user|member|cust(?:omer)?|person|emp(?:loyee)?|patient|student)(?![a-z])|(?-i:(?:user|member|customer|person)(?=[A-Z]))", re.I)
_FREE_HDR = re.compile(r"비고|메모|내용|특이|참고|설명|사항|기타|note|memo|remark|comment|desc", re.I)
_LIST_HEAD_BEFORE = " \t\n,;/|([:："
_ACCT_CODE_HDR = re.compile(r"사업자\s*(?:번호|코드|ID|$)|등록\s*번호|코드|고유\s*번호|(?<![A-Za-z])ID(?![A-Za-z])", re.I)
_CELL_TYPES = frozenset(("rrn", "frn", "card", "driver", "mobile", "tel", "vehicle", "birth"))
_FRACTION_TYPES = frozenset(("rrn", "frn", "card", "driver", "mobile", "account"))
_CODE_TYPES = frozenset(("rrn", "frn", "card", "passport"))
_COLUMN_TYPES = _CELL_TYPES | _FRACTION_TYPES | _CODE_TYPES

# '외국인 적립근로자수'·'카드 결제건수' 같은 집계 열 — 낱말은 맞아도 번호 열이 아님 (수행사 원본 확인, D-196)
_COUNT_HDR = re.compile(r"(?:자|원|일|건|회|대|명|매|장|개)\s*수$|(?:소계|합계|총계|비율|금액|인원)$")


def _type_label(tid: str, h: str) -> bool:
    return _CELL_LABEL[tid].search(h) is not None and _COUNT_HDR.search(h.strip()) is None


def _labeled_hdr(tid: str, h: str) -> bool:
    return (_type_label(tid, h) or (tid in ("rrn", "frn") and _PLAIN_REG_NO.match(h) is not None)
            or (tid in _CODE_TYPES and _BARE_NO.match(h) is not None))


def _id_checksum(tid: str, raw: str) -> bool:
    """주민·외국인등록번호의 검증번호가 맞는가 (다른 항목은 아니요)"""
    return tid in ("rrn", "frn") and (frn_checksum if tid == "frn" else rrn_checksum)(digits(raw))


def _new_scheme(d: str) -> bool:
    b = _birth_from_rrn(d)
    return b is not None and b >= RRN_NEW_SCHEME


def _row_person(text: str) -> bool:
    """열 제목을 모르는 표 행에 이름만 든 칸('홍길동', '담당자 홍길동')이 있는가"""
    for cell in text.split("\t"):
        w = cell.split()
        if w and len(w) <= 3 and len(w[-1]) == 3 and name_shaped(w[-1]):
            return True
    return False


def _joined_why(ctx, tid: str, m, has_cells: bool, hdr: str):
    """여러 칸에 걸친 번호 — '차체길이·너비·높이·중량' 4칸이 카드번호, '경기'+숫자 칸이 면허번호가 됐음.
    번호를 나눠 적은 열('휴대전화1·2·3', '지역·면허번호1·2·3', '주민번호 앞·뒤')은 그대로 찾는다."""
    raw, s = m.group(0), m.start()
    no = "서로 다른 칸의 숫자를 이어 붙인 것"
    cols, at = [hdr], s
    for piece in raw.split("\t")[:-1]:
        at += len(piece) + 1
        cols.append(ctx.header(at))
    split = all(not h or _SPLIT_PART.match(h) for h in cols)
    if has_cells and any(cols):
        ours = all(not h or _SPLIT_PART.match(h) or _labeled_hdr(tid, h) for h in cols)
        if ours and any(h and _type_label(tid, h) for h in cols):
            return None, None
        if ours and any(_PLAIN_REG_NO.match(h) for h in cols if h) and _id_checksum(tid, raw):
            return None, "여러 칸에 나뉜 숫자"               # '등록번호' 제목 하나가 두 칸에 걸친 표 (D-251)
        if not split:
            return no, None
    if _labeled_hdr(tid, ctx.text[max(0, s - 25):s] + " " + ctx.near):
        return None, None
    d, low = digits(raw), "여러 칸에 나뉜 숫자"
    person = not any(cols) and _row_person(ctx.text)          # 열 제목이 없는 행에 이름 칸이 함께 있음
    if tid == "mobile" and d.startswith("010") or _id_checksum(tid, raw):
        return None, None if person else low
    if tid in ("rrn", "frn") and _new_scheme(d):
        return None, low
    if tid == "card" and all(cols) and len(cols) == 4:       # '앞번호·중간번호1·중간번호2·끝번호'
        return None, low
    if tid in ("tel", "driver", "card") and person:
        return None, low
    return no, None


def _fraction(ctx, tid: str, m, hdr: str) -> bool:
    """소수점 아래 숫자인가 — 위도 '37.8801011234567'. 차례 번호 '1.010…'·'2.010…', 날짜 뒤 '2025.12.21.010…' 은 아님"""
    t, s = ctx.text, m.start()
    if s < 2 or t[s - 1] != "." or not t[s - 2].isdigit():
        return False
    a = s - 2
    while a > 0 and t[a - 1].isdigit():
        a -= 1
    c0 = t.rfind("\t", 0, s) + 1                              # 이 칸의 시작
    if hdr and _labeled_hdr(tid, hdr) or _CELL_LABEL[tid].search(t[max(c0, a - 15):a]):
        return False
    if hdr and (_GEO_HDR.search(hdr) or _CODE_HDR.search(hdr)):
        return True
    if a > c0 and t[a - 1] == "." and t[a - 2:a - 1].isdigit():
        return False                                         # 소수점이 둘 이상이면 소수가 아님
    head = t[a:s - 1]
    if len(head) > 2 or head[0] == "0" or "33" <= head <= "39" or (a > c0 and t[a - 1] not in _LIST_HEAD_BEFORE):
        return True
    c1 = t.find("\t", s)
    whole = a == c0 and m.end() == (len(t) if c1 < 0 else c1)
    if hdr:
        return whole and not _FREE_HDR.search(hdr)           # 칸 전체가 소수 하나 — 증감률·지수 열
    # 글 가운데서는 휴대전화와, 검증번호가 맞거나 새 체계인 주민·외국인번호만 차례 번호 뒤 값으로 봄
    d = digits(m.group(0))
    return not (not t[:a].strip() or tid == "mobile" or (tid == "rrn" and rrn_checksum(d)) or (tid == "frn" and frn_checksum(d))
                or (tid in ("rrn", "frn") and _new_scheme(d)))


def _column_why(ctx, tid: str, m, has_cells: bool):
    """(뺀 사유, '의심'으로 낮추는 사유). 여러 칸에 걸친 번호, 소수점 아래 숫자, 좌표·코드·ID 열의 붙임 숫자를 가려낸다."""
    raw = m.group(0)
    tab, plain = "\t" in raw, raw.isdigit()
    if not tab and not plain and tid not in ("passport", "account"):
        return None, None
    hdr = ctx.header(m.start())
    if tab and tid in _CELL_TYPES:
        return _joined_why(ctx, tid, m, has_cells, hdr)
    if plain and tid in _FRACTION_TYPES and _fraction(ctx, tid, m, hdr):
        return "소수점 아래 숫자", None
    if not hdr or _labeled_hdr(tid, hdr):
        return None, None
    if plain and tid in _FRACTION_TYPES and _GEO_HDR.search(hdr):
        return "좌표 열의 숫자", None
    if tid == "account" and _ACCT_CODE_HDR.search(hdr):
        return "사업자번호·코드 열의 값", None
    if tid in _CODE_TYPES and (plain or tid == "passport"):
        strong = _CODE_HDR.search(hdr) is not None
        if strong or _ANY_NO_HDR.search(hdr):
            # 검증번호가 맞거나 검증번호가 없는 새 체계(2020.10 이후 출생)는 지우지 않고 '의심'으로 (사용자 승인 2026-12-22, D-157)
            d = digits(raw)
            real = tid in ("rrn", "frn") and ((frn_checksum(d) if tid == "frn" else rrn_checksum(d)) or _new_scheme(d))
            if strong and not real and not _PERSON_HDR_WORD.search(hdr):
                return "코드·ID 열의 값", None
            return None, "코드·번호 열의 값 — 우연히 맞은 번호일 수 있음"
    return None, None


def _luhn(d: str) -> bool:
    s, alt = 0, False
    for c in reversed(d):
        n = int(c) * (2 if alt else 1)
        s += n - 9 if n > 9 else n
        alt = not alt
    return s % 10 == 0


def card_brand(d: str):
    """카드 발급사 식별번호(IIN, ISO/IEC 7812 앞자리)와 자리 수로 본 카드 종류. 맞는 것이 없으면 None (D-88).
    국내 전용 카드는 9로 시작하는 16자리(ISO/IEC 7812의 국가 배정 9 계열)."""
    n = len(d)
    p2, p3, p4 = int(d[:2]), int(d[:3]), int(d[:4])
    if d[0] == "4" and n in (13, 16, 19):
        return "비자(VISA)"
    if (51 <= p2 <= 55 or 2221 <= p4 <= 2720) and n == 16:
        return "마스터카드"
    if p2 in (34, 37) and n == 15:
        return "아메리칸 익스프레스"
    if 3528 <= p4 <= 3589 and 16 <= n <= 19:
        return "JCB"
    if (300 <= p3 <= 305 or p2 in (36, 38, 39)) and 14 <= n <= 19:
        return "다이너스"
    if (d.startswith("6011") or 644 <= p3 <= 649 or p2 == 65) and 16 <= n <= 19:
        return "디스커버"
    if p2 == 62 and 16 <= n <= 19:
        return "은련(UnionPay)"
    if d[0] == "9" and n == 16:
        return "국내 전용"
    return None


def _cands(pat, text: str, extra=(), rej=None):
    """후보를 차례로 내준다. 검증에서 떨어진 후보가 있으면 그 후보 안에서 **빈칸 뒤 새로 시작하는 자리**부터 다시 찾는다 (D-173).
    전에는 finditer 가 떨어진 후보의 글자를 다 써 버려, 바로 뒤 진짜 값을 못 봤다 — 예: '010-8148-1181 4570-0533-1886-2662'
    에서 카드 정규식이 '1181 4570-0533-1886'(섞인 구분자, D-163)을 먼저 잡고 Luhn 에서 떨어져 진짜 카드번호를 놓침.
    붙임표·점으로 이어진 번호 속 일부는 다시 보지 않는다(긴 코드 속 숫자를 새로 잡지 않게)."""
    pos, n = 0, len(text)
    while pos <= n:
        m = pat.search(text, pos)
        if not m:
            break
        rej[0] = False
        yield m
        pos = m.end()
        if rej[0]:
            s, e = m.span()
            for i in range(s + 1, e):
                if text[i - 1].isspace() and text[i].isalnum():
                    pos = i
                    break
        if pos == m.start():            # 빈 일치에서 멈추지 않게
            pos += 1
    yield from extra


def check_card(m, ctx):
    raw = m.group(0)
    d = digits(raw)
    if not 13 <= len(d) <= 19 or not _luhn(d) or len(set(d)) < 4 or _neg(ctx, m):
        return None
    brand = card_brand(d)
    if brand is None:
        # Luhn은 아무 숫자나 10분의 1은 통과하므로, 카드 종류별 앞자리·자리 수가 맞아야 카드번호로 본다 (사용자 지시 2026-12-01, D-88)
        return None
    has_sep = not raw.isdigit()
    ev = ["카드번호 형식", "Luhn 검증 통과", f"카드 종류 {brand} (앞자리·자리 수 일치)"]
    kw = ctx.keyword("card", ("카드", "결제", "card"), m.start(), m.end())
    if kw:
        ev.append(kw)
    grade = "sure" if (has_sep or kw) else "likely"
    if has_sep:
        ev.append("구분자 있음")
    if _in_url(ctx, m):
        grade = "suspect"
        ev.append("웹 주소 안의 숫자 — 상품·글 번호일 수 있음")     # D-163
    return grade, ev, mask_card(raw)


REGIONS = ["서울", "부산", "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주", "대구", "인천",
           "광주", "대전", "울산", "세종"]
REGION_RE = "|".join(REGIONS)


_DRIVER_HYPHEN = re.compile(r"\d{2}-\d{2}-\d{6}-\d{2}")


def check_driver(m, ctx):
    raw = m.group(0)
    region = m.group("rname")
    kw = ctx.keyword("driver", ("면허", "운전", "면허번호"), m.start(), m.end())
    if "." in raw and not (kw or region):
        return None                    # 13.19.381726.51 — 점 구분은 '면허' 표지나 지역명이 있을 때만 (D-164)
    if region:
        ev = [f"운전면허 지역명 '{region}'"]
        grade = "sure"
    else:
        code = int(m.group("rcode"))
        if not 11 <= code <= 28:
            return None
        if not kw and _neg(ctx, m):
            return None
        ev = [f"운전면허 지역코드 {code}"]
        if _DRIVER_HYPHEN.fullmatch(raw.replace(".", "-")):
            grade = "likely"
        elif kw:
            grade = "suspect"
        else:
            return None
    if kw:
        ev.append(kw)
    d = digits(raw)
    if kw and _neg_nearer(ctx, m, ("면허", "운전")):
        return None
    masked = (f"{region} " if region else "") + (f"{d[:2]}-{d[2:4]}-******-**" if not region else f"{d[:2]}-******-**")
    return grade, ev, masked


def check_passport(m, ctx):
    """여권번호 형식: ① 종류 기호(M·S·R·G·D·O) + 숫자 8자리 ② 새 형식(2021.12~) 종류 기호 + 숫자 3 + 영문 1 + 숫자 4
    ③ 옛 형식 영문 2자리 + 숫자 7자리 ④ 그 밖의 영문 1자리 + 숫자 8자리(외국 여권 등).
    ③④는 모델·주문번호와 모양이 같아 '여권' 문맥이 있을 때만 본다 (사용자 제안 2026-12-01, D-90)."""
    raw = m.group(0)
    if len(set(digits(raw))) < 2 or _neg(ctx, m):
        return None
    kw = ctx.keyword("passport", ("여권", "passport"), m.start(), m.end())
    if raw != raw.upper():
        if not kw:
            return None                # 소문자로 쓴 여권번호는 '여권' 문맥이 있을 때만 (D-163) — 모델명 m48213097 등
        raw = raw.upper()
    if raw[1].isalpha():
        if not kw:
            return None
        ev = ["옛 여권번호 형식 (영문 2자리 + 숫자 7자리)"]
    elif raw[0] not in "MSRGDO":
        if not kw:
            return None
        ev = [f"여권번호 형식 (영문 {raw[0]} + 숫자 8자리)"]
    else:
        ev = [f"여권번호 형식 (종류 기호 {raw[0]})"]
    if kw:
        ev.append(kw)
    return ("likely" if kw else "suspect"), ev, raw[:3] + "*" * (len(raw) - 3)


_BARE82_SEP = re.compile(r"\(?(?:00)?82\)?[-.\s]0?10([-.\s])\d{4}\1\d{4}")


def check_mobile(m, ctx):
    raw = m.group(0)
    d = digits(raw)
    intl = raw.startswith("+")
    bare82 = not intl and not raw.startswith(("01", "(01"))      # '+' 없이 적은 국가번호 '82-10-…'·'0082-10-…'·'8210…' (D-202)
    if intl or bare82:
        d = d[2:] if d.startswith("00") else d
        d = "0" + (d[2:] if not d[2:].startswith("0") else d[3:])
    if len(d) not in (10, 11) or (d.startswith("010") and len(d) != 11):
        return None
    if d.startswith("010") and d[3] in "01":
        # 010 휴대전화는 010-ABYY-YYYY(A=2～9)에서만 부여 (전기통신번호관리세칙 제20조제4항제1호)
        # → 010-0000-0000·010-1234-5678 같은 번호는 실제 번호가 아님 (사용자 제보 2026-12-01, D-80)
        return None
    if not d.startswith("010") and d[3] == "0":     # 011-000-1234처럼 국번 첫 자리가 0인 옛 식별번호 모양 제외 (D-132)
        return None
    has_sep = _SEP_CHAR.search(raw) is not None
    kw = ctx.keyword("mobile", ("휴대", "핸드폰", "연락처", "전화", "HP", "mobile", "phone"), m.start(), m.end())
    if not has_sep and not intl and not kw and _neg(ctx, m):
        return None
    if bare82 and not kw:
        # 표지가 없으면 '82-10-2345-6789' 처럼 끊어 쓴 것만 '의심', 붙여 쓴 긴 숫자는 다른 번호일 수 있어 뺌
        if not _BARE82_SEP.fullmatch(raw) or _neg(ctx, m):
            return None
        return "suspect", ["국가번호 82와 이동통신 식별번호 010 ('+' 없음, 전화 표지 없음)"], mask_phone(d)
    ev = [f"이동통신 식별번호 {d[:3]}"]
    if d.startswith("010") and (has_sep or intl):
        grade = "sure"
    else:
        grade = "likely"
        if not has_sep:
            ev.append("구분자 없음")
    if kw:
        ev.append(kw)
    if _in_url(ctx, m):
        grade = "suspect"
        ev.append("웹 주소 안의 숫자 — 글·상품 번호일 수 있음")     # D-163
    if d.startswith("010") and len(set(d[3:7])) == 1 and (len(set(d[7:])) == 1 or d[7:] in "0123456789"):
        grade = "suspect"                                            # 010-2222-3333·010-3333-1234: 견본으로 흔히 적지만 실제로 쓰는 번호일 수도 있어 남김 (D-209)
        ev.append("같은 숫자가 반복되는 번호 — 작성 예시로 적은 번호일 수 있음")
    return grade, ev, mask_phone(d)


AREA = {"02": "서울", "031": "경기", "032": "인천", "033": "강원", "041": "충남", "042": "대전", "043": "충북",
        "044": "세종", "051": "부산", "052": "울산", "053": "대구", "054": "경북", "055": "경남", "061": "전남",
        "062": "광주", "063": "전북", "064": "제주", "070": "인터넷전화"}


def check_tel(m, ctx):
    d = digits(m.group(0))
    if m.group(0).isdigit():
        # 0212345678 처럼 붙여 쓴 일반전화는 '전화·연락처' 표지가 있을 때만 (D-164, KDPII 표기 변형 — 주문·관리번호가 흔해 좁게)
        if not ctx.keyword("tel", ("전화", "연락처", "자택", "TEL", "팩스", "FAX", "번호로", "phone"), m.start(), m.end()):
            return None
    if m.group(0).lstrip().startswith("+82"):          # 국제 표기 +82-2-…, +82 (0)31-… → 0으로 시작하는 국내 번호로 (D-161 ③)
        d = d[2:]
        d = d if d.startswith("0") else "0" + d
    code = "02" if d.startswith("02") else d[:3]
    if code not in AREA or len(d) not in (9, 10, 11):
        return None
    if d[len(code)] in "01":
        # 국번 첫 자리 0·1은 일반 전화 국번이 아님(전기통신번호관리세칙 제7조: 0·1은 0N0 공통서비스 국번에만 예외로 허용, D-87)
        return None
    ev = [f"지역번호 {code}({AREA[code]})"]
    # 기관 번호(대표·부서 대표·민원실·콜센터·팩스)는 개인정보가 아님 — 값에 가장 가까운 전화 표지가 기관 표지면 뺌 (D-180, 사용자 기준표)
    office = _tel_office_label(ctx, m)
    if office:
        return _drop(ctx, f"기관 번호 표지 '{office}' 뒤의 일반전화")
    personal = ctx.keyword("tel", TEL_PRIVATE_KW, m.start(), m.end())
    if not personal and _biz_row(ctx, m):
        return _drop(ctx, "사업자 정보 — 업체·시설 목록의 전화")
    if not personal and _dept_before(ctx.text, m.start()) and not _person_before_dept(ctx.text, m.start()):    # '정책과 044-…' — 부서 공용번호 (D-181, 사적 표지가 없을 때)
        return _drop(ctx, "부서·기관 이름 바로 뒤의 공용번호")
    if not personal and ctx.near:
        hit = _private_near(ctx.near_lines)
        if hit:
            personal = f"근처 줄 키워드 '{hit}'"
    general = None if personal else ctx.keyword("tel", ("전화", "TEL", "팩스", "FAX", "연락처", "phone"), m.start(), m.end())
    if not personal and not general and _neg(ctx, m):    # 전화 표지 없이 문서번호·관리번호·송장번호 뒤에 온 번호 제외 (D-132)
        return None
    if personal:
        ev.append(personal)
        return "likely", ev, mask_phone(d)
    # 개인 표지가 없는 일반전화(담당자 직통·부서 번호·표지 없음)는 같은 줄·근처 줄에 이름이 있을 때만 남긴다 —
    # 이름이 없으면 기관·업무 번호로 보고 뺀다. 판단은 Detector._scan 이 이름 후보를 모은 뒤에 (D-180)
    if general:
        ev.append(general)
    ev.append(TEL_NEED_NAME)                          # 업무 표지는 이름과 이어진 번호에만 _tel_with_name 에서 (D-182 L-01)
    return "suspect", ev, mask_phone(d)


TEL_NEED_NAME = "\x00이름 필요"        # 내부 표시 — 결과에는 남지 않음 (D-180)
# 사적인 전화임을 뜻하는 표지: 집·자택·본인·신청인 등 (D-180 — '연락처'·'담당자'는 기관 업무에도 흔해 여기서 뺌)
TEL_PRIVATE_KW = ("자택", "집", "집전화", "본인", "신청인", "보호자", "수령인", "민원인", "환자", "학부모",
                  "보증인", "피해자", "비상연락", "긴급연락", "제 번호", "제 전화", "저희 집", "내 번호")
_NEAR_LABEL = re.compile(r"전화|연락처|번호|성명|이름|주소")


def _private_near(lines) -> Optional[str]:
    """앞 두 줄의 사적 표지 — 칸 제목('신청인 연락처'·'자택')이나 그 사람 이름이 있는 줄만.
    '신청인 자격 요건 및 제출 서류 안내' 같은 안내문은 아님 (D-192)"""
    for ln in lines or ():
        compact = ln.replace(" ", "")                    # PDF 변환에서 '보 호 자'처럼 띄어진 글자도 인정
        for k in TEL_PRIVATE_NEAR:
            if k in compact and (len(compact) - len(k) <= 8 or _NEAR_LABEL.search(compact) or _name_word_spans(ln)):
                return k
    return None


TEL_PRIVATE_NEAR = ("자택", "집전화", "보호자", "신청인", "수령인", "학부모", "비상연락", "긴급연락")
# 공무원·직원 업무 표지 — 이름과 함께여도 '의심'(정보공개법 제9조제1항제6호 라목: 직무를 수행한 공무원의 성명·직위는 비공개 대상 아님)
TEL_WORK_WORDS = ("담당자", "담당", "주무관", "사무관", "서기관", "연구관", "연구사", "주사", "과장", "팀장", "계장", "국장", "실장",
                  "부서", "문의", "업무")
# 기관 번호 표지 — 값에 가장 가까운 전화 표지가 이것이면 개인정보 아님 (사용자 기준표 2026-12-15)
TEL_OFFICE_KW = ("대표전화", "대표 전화", "대표번호", "대표 번호", "민원실", "민원콜", "민원 전화", "민원전화", "콜센터", "고객센터",
                 "상담센터", "상담실", "안내전화", "안내데스크", "안내 데스크", "안내실", "종합상황실", "상황실", "당직실",
                 "교환대", "교환번호", "대표교환", "ars", "팩스", "fax", "팩스전송",
                 "기관 문의 전화", "기관문의전화", "기관 문의", "기관문의", "기관 전화", "문의처", "공용 전화", "공용전화",
                 # D-192 — 표의 열 제목. '행정전화'는 직원별 직통번호에도 쓰여 넣지 않음
                 "기관전화", "기관연락처", "기관 연락처", "부서전화", "부서 전화", "부서연락처", "부서 연락처", "부서대표", "부서 대표",
                 "공용번호", "업체전화", "업체 전화", "매장전화", "매장 전화", "시설전화", "시설 전화", "사업장전화", "사업장 전화")   # D-187    # '문자 전송'·'상품 교환'은 아님 (D-182, H-06)
# 사적 표지(두 글자 이상)도 넣어 값에 가장 가까운 표지가 '보호자'면 앞의 '팩스'로 버리지 않음 — '팩스 없음, 보호자 031-…' (D-182, H-06)
_TEL_ANY_LABEL = re.compile(_kw_alt(
    TEL_OFFICE_KW + ("전화", "tel", "연락처", "phone", "휴대", "핸드폰", "자택", "직통", "담당")
    + tuple(k for k in TEL_PRIVATE_KW if len(k) >= 2)))


# 부서·기관 이름 꼬리 — 번호 바로 앞 낱말이 이것으로 끝나면 부서·기관 공용번호 (D-181). '사무실'은 개인의 사무실 번호로도 흔해 뺌
_DEPT_WORD = re.compile(r"((?<![가-힣A-Za-z0-9])(?:[A-Za-z]{2,10}|제?\d{1,2}|[가-힣]{2,14}|[A-Za-z]{2,10}[가-힣]{0,8})"
                        r"(?:과|팀|실|센터|청|부|국|처|단|본부|사업소|사무소|위원회|공단|공사|재단|협회|학교|병원|주민센터))"
                        r"[ :：()\[\]|·,]*$")      # 칸 구분자(탭)·줄바꿈은 넘지 않음 (D-182, H-02) · 'IT팀'·'1팀'·'제1과' (M-03)
# 부서 꼬리 글자로 끝나는 일상 낱말 — 부서가 아님 (D-182, H-02)
_DEPT_NOT_TAIL = ("결과", "효과", "성과", "통과", "경과", "초과", "사과", "요청", "신청", "경청", "수단", "여부", "산부", "학부",
                  "내부", "외부", "전부", "일부", "세부", "간부", "확실", "사실", "현실", "진실", "분실", "손실", "충실", "판단",
                  "일단", "계단", "결국", "전국", "출처", "대처", "조처", "진단", "명단", "청부", "포부", "여부")
_DEPT_NOT = {"사무실", "자택", "본부장", "연락처", "근무처", "거래처", "소속처", "직장처", "휴대폰", "핸드폰",
             "문의처", "접수처", "담당처", "제출처", "신청처", "발급처", "회신처"}          # D-192


def _dept_before(text: str, s: int) -> Optional[str]:
    win = text[max(0, s - 24): s]
    win = win[max(win.rfind("\t"), win.rfind("\n")) + 1:]
    m = _DEPT_WORD.search(win)
    if not m:
        return None
    w = m.group(1)
    if (w in _DEPT_NOT or w.endswith(tuple(_DEPT_NOT)) or w.endswith(_DEPT_NOT_TAIL) or w.endswith(PERSON_TITLES)
            or near_name_ok(w) or (w.endswith("과") and near_name_ok(w[:-1]))):      # '홍길동과' — 이름 + 조사
        return None
    return w


def _person_before_dept(text: str, s: int) -> bool:
    """'홍길동 주무관 (기획조정과) 044-…'·'홍길동  기획조정과  044-…' — 이름 바로 뒤에 소속을 적고 그 사람의 번호를 쓴 꼴 (D-192).
    이름과 소속 사이에 항목 구분자(쉼표·빗금 등)나 다른 번호가 있으면 아님('담당 홍길동 / 기획조정과 044-…')"""
    a = max(0, s - 50)
    a = max(a, text.rfind("\n", a, s) + 1, text.rfind("\t", a, s) + 1)
    win = text[a:s]
    m = _DEPT_WORD.search(win)
    if not m:
        return False
    pre = win[:m.start(1)]
    for x, y in _name_word_spans(pre):
        gap = pre[y:]
        if len(gap) <= 14 and not re.search(r"[,/|;·\d]", gap):
            return True
    return False


_TEL_PRIVATE_IN = None


# 업체(사업자) 목록 행 (D-189, 사용자 결정 2026-12-21 '안 A'): 개인사업자의 상호·사업장 주소·사업장 전화는 사업체 운영 정보라
# 개인정보로 보지 않는다. 대표자 휴대전화는 그대로 개인정보(휴대전화는 이름 유무와 관계없이 검출).
# 단서 ① 행이 영업 상태어로 끝남('… 02-123-4567 www.… 영업'·'휴업'·'폐업') ② 표의 열 제목에 상호·업체명·업소명·사업장명이 있고
# 값의 열 제목이 담당자·개인·휴대가 아님
_BIZ_STATUS_END = re.compile(r"(?<![가-힣])(?:영업|휴업|폐업|영업중|휴업중|폐업중|정상영업|휴·폐업|휴폐업)\s*(?:\([^)]{0,30}\))?\s*$")
_BIZ_HDR = re.compile(r"상호|업체명|업소명|사업장명|사업체명|업체 명|상호명|시설명|가맹점명")
_PERSON_HDR = re.compile(r"담당|개인|휴대|핸드폰|자택|보호자|신청인")


_BIZ_STATUS_ANY = re.compile(r"(?<![가-힣])(?:영업|휴업|폐업|영업중|휴업중|폐업중|정상영업)(?![가-힣])")
_BIZ_DATE = re.compile(r"(?<!\d)\d{2,4}\.\s?\d{1,2}\.\s?\d{1,2}|https?://|www\.")


@functools.lru_cache(maxsize=1024)
def _biz_table(hall: str) -> bool:
    """업체 목록 표인가 (행의 열 제목 전체로, D-213 한 번만 판정)."""
    return _BIZ_HDR.search(hall) is not None


def _biz_row(ctx, m) -> bool:
    t = ctx.text
    a = t.rfind("\n", 0, m.start()) + 1
    b = t.find("\n", m.end())
    line = t[a: b if b >= 0 else len(t)]
    if _BIZ_STATUS_END.search(line):
        return True
    # 상태어 뒤에 처분일자·처분 내용 칸이 더 붙은 행 — 상태어가 값 뒤에 있고 등록일(날짜)·홈페이지가 함께 있음
    if _BIZ_STATUS_ANY.search(t, m.end(), b if b >= 0 else len(t)) and _BIZ_DATE.search(line):
        return True
    # 상태어가 다음 줄로 넘어간 표 — 바로 앞 줄들이 업체 행(상태어 + 날짜)이고 이 줄에도 날짜·홈페이지가 있음
    if ctx.near and _BIZ_STATUS_ANY.search(ctx.near) and _BIZ_DATE.search(ctx.near) and _BIZ_DATE.search(line):
        return True
    hdr = ctx.header(m.start()) or ""
    if hdr and _PERSON_HDR.search(hdr):
        return False
    hall = getattr(ctx, "hdr_all", "")
    return bool(hall and (_biz_table(hall) or (_facility_table(hall) and not _other_person_cell(ctx) and not _HEAD_HDR.search(re.split(r"\s*(?:연락처|직통|전화)", hdr)[0]))))


# 시설·기관 현황표 (D-202, 사용자 승인 2026-12-22): '어린이집명·원장명·전화번호·소재지' 처럼 줄의 주인이 시설이고 사람 열이 그 시설의 장뿐이면
# 전화·소재지는 시설의 것(안 A 와 같은 원칙). 시설장 이름은 성명으로 찾는다. 성명·담당자·학생·직위 같은 다른 사람 열이 있으면 적용하지 않는다
_FAC_HDR = re.compile(r"(?<!\S)(?:[가-힣]{0,6}(?:어린이집|유치원|학교|대학교?|학원|교습소|기관|시설|센터|병원|의원|약국|도서관|박물관|미술관|체육관|복지관|경로당"
                      r"|회관|요양원|보건소|보육원|수련원|공공기관|단체|법인|지점|지사|협회|조합|재단))\s?(?:명칭|이름|명)(?!\S)")
_SCHOOL_HDR = re.compile(r"(?:학교|대학교?|학원)\s?(?:명칭|이름|명)(?!\S)")
_HEAD_ROLE = r"(?:원장|교장|교감|기관장|시설장|센터장|병원장|관장|이사장|학장|총장|지점장|지사장|협회장|조합장|단체장|시설\s?대표|기관\s?대표)"
_HEAD_HDR = re.compile(r"(?<!\S)[가-힣]{0,6}?(?:" + _HEAD_ROLE + r"(?:\s?(?:성명|이름|명))?|소장\s?(?:성명|이름|명))(?:\([가-힣]{1,6}\))?(?!\S)")
_CEO_HDR = re.compile(r"(?<!\S)(?:대표|대표자|설립자|운영자|설치자)\s?(?:성명|이름|명)?(?!\S)")
_FAC_PERSON = re.compile(r"성명|이름|담당|학생|학년|보호자|학부모|신청|회원|고객|직원|교직|사원|환자|원아|아동명|대상자|생년|생일|나이|연령|성별|직위|직급|직책|부서"
                         r"|소속|주민|휴대|핸드폰|자택|개인|사번|학번|강사|교사|위원|참석자|참가자|참여자|수료|교육생|수강생|수령|예금|계좌|응시|합격|지원자|선수|교수|작성자|추천"
                         r"|(?<![a-z])(?:hp|mobile|cell|birth|gender|sex|age|user|member|emp|name)(?![a-z])", re.I)
_FAC_ROW: dict[str, bool] = {}


# 사람을 적는 열이 아닌 것 — '담당부서'·'소속교육청'·'학생수'·'정원' (D-202 보완)
_FAC_NOT_PERSON = re.compile(r"(?<!\S)(?:(?:담당|소관|관할|주관|관리|운영|소속)?\s?(?:부서|과|교육청|교육지원청|지자체|시군구)명?|\S*(?:학생|재학생|원아|아동|직원|회원|환자|강사|교사|위원|사원|대상자|참가자|참여자|참석자|교육생|수강생|수료생|수료자|보호자|고객|지원자|합격자|응시자|이용자|종사자)\s?수|\S*(?:정원|현원|인원))(?:\([명인]\))?(?!\S)")


def _other_person_cell(ctx) -> bool:
    """이 행에서 시설장 열이 아닌 칸에 사람이 있는가 — 성명 열로 아는 제목(영문·역할 포함)이거나, 제목은 몰라도 칸 전체가 이름 모양 (D-202 보완, GPT 검토).
    열 제목을 다 적어 둘 수 없으므로('수신자'·'튜터'·'받는 분') 값으로도 본다. 하나라도 있으면 시설 현황표로 보지 않는다."""
    r = getattr(ctx, "_opc", None)
    if r is None:
        r = False
        for c in ctx.cells or ():
            h = (c[-1] or "").strip()
            if h and (_HEAD_HDR.fullmatch(h) or _FAC_HDR.fullmatch(h) or _FAC_NOT_PERSON.fullmatch(h)):
                continue
            if h and not _CEO_HDR.fullmatch(h) and _header_kind(h) in ("name", "name?"):
                r = True
                break
            v = ctx.text[c[0]:c[1]].strip()
            if 2 <= len(v) <= 5 and not _CEO_HDR.fullmatch(h) and near_name_ok(v.replace(" ", "")) and not _dong_name(v) and v not in _CITY_NAMES:
                r = True
                break
        ctx._opc = r
    return r


def _facility_table(hall: str) -> bool:
    """열 제목 전체로 '시설·기관 현황표'인지 (같은 표에서 행마다 다시 계산하지 않음)."""
    r = _FAC_ROW.get(hall)
    if r is None:
        r = False
        if _FAC_HDR.search(hall):
            rest = _FAC_NOT_PERSON.sub(" ", _HEAD_HDR.sub(" ", _FAC_HDR.sub(" ", hall)))
            if not _SCHOOL_HDR.search(hall):             # '학교명·대표자'는 학생 대표일 수 있음
                rest = _CEO_HDR.sub(" ", rest)
            r = not _FAC_PERSON.search(rest) and not _CEO_HDR.search(rest)
        if len(_FAC_ROW) > 4096:
            _FAC_ROW.clear()
        _FAC_ROW[hall] = r
    return r


INQUIRY_GAP = 8          # 이름과 '문의처' 사이 글자 수(직위까지) — D-192


# 공문 바닥글의 '전송'(팩스 번호의 우리말 이름표) — 번호 바로 앞이고 그 앞이 줄 시작·구분자·숫자일 때만. '문자 전송 031-…'·'자료전송'은 아님 (D-202)
_FAX_KO = re.compile(r"(?:^|[/,|;·()\[\]\t\n\d])\s*(?:전송\s?번호|전송)\s*(?:\((?:fax|팩스)\))?\s*[)\]]?\s*[:：]?\s*\(?\Z", re.I)
# '전송번호' 열만 있고 다른 전화 열이 없으면 팩스인지 문자 받을 번호인지 알 수 없음 → 버리지 않고 '의심' (GPT 검토)
_OTHER_TEL_HDR = re.compile(r"전화|연락처|직통|휴대|핸드폰|(?<![a-z])(?:tel|phone|hp|mobile)(?![a-z])", re.I)
_FAX_KO_HDR = re.compile(r"\s*(?:전송|전송\s?번호)\s*(?:\((?:fax|팩스)\))?\s*", re.I)


def _tel_office_label(ctx, m) -> Optional[str]:
    """값이 기관 공용 번호인가 — ① 값의 열 제목이 기관 표지('대표전화' 열)면 앞 칸의 '담당' 같은 일반 표지보다 먼저 따른다
    (같은 칸 바로 앞에 자택·신청인 같은 사적 표지가 있으면 예외) ② 아니면 값에 가장 가까운 전화 표지가 기관 표지인가 (D-180·D-182)"""
    global _TEL_PRIVATE_IN
    if _TEL_PRIVATE_IN is None:
        _TEL_PRIVATE_IN = re.compile(_kw_alt(TEL_PRIVATE_KW))
    win = ctx.text[max(0, m.start() - 25): m.start()].lower()
    win = win[max(win.rfind("\t"), win.rfind("\n")) + 1:]          # 같은 칸·줄 안만 (D-182, H-06·M-04)
    hdr = (ctx.header(m.start()) or "").lower()
    if "전송" in win and _FAX_KO.search(win) or "전송" in hdr and _FAX_KO_HDR.fullmatch(hdr) and _OTHER_TEL_HDR.search(getattr(ctx, "hdr_all", "")):
        return "전송(팩스)"
    if hdr:
        hh = list(_TEL_ANY_LABEL.finditer(hdr))
        if hh and hh[-1].group(0) in TEL_OFFICE_KW:
            cell = re.split(r"[,|;]", win)[-1]             # 같은 칸 안(구분자 뒤)의 사적 표지만 예외로
            if not _TEL_PRIVATE_IN.search(cell):
                return hh[-1].group(0)
    hits = list(_TEL_ANY_LABEL.finditer(win))
    if hits:
        k = hits[-1].group(0)
        if k not in TEL_OFFICE_KW:
            return None
        # '문의처: 담당 홍길동 02-…' 처럼 '문의처' 와 번호 사이에 사람 이름이 있으면 그 사람의 번호 (D-187).
        # 대표전화·민원실·팩스 등은 이름이 있어도 공용번호(사용자 판정 기준)라 이 예외를 두지 않음
        # '담당자 홍길동 문의처: 02-…' 처럼 이름 바로 뒤에 붙은 것도 (D-192)
        if k == "문의처" and (_name_word_spans(win[hits[-1].end():])
                           or any(hits[-1].start() - y <= INQUIRY_GAP for _, y in _name_word_spans(win[:hits[-1].start()]))):
            return None
        return k
    return None


ACCOUNT_KW = ("계좌", "은행", "입금", "예금주", "송금", "환불", "통장", "이체", "account", "bank")   # 통장·이체: 2026-12-05 다른 엔진 코드 점검(D-163)
# 일상 낱말·지명과 겹치는 은행 약칭은 복합어('부산광역시'·'중소기업'·'하나씩')나 먼 문맥('우리 부서 과제 …')에서 제외 (D-132)
_AMBIG_BANKS = ("국민", "우리", "하나", "기업", "산업", "부산", "경남", "대구", "광주", "전북", "제주")
_CLEAR_BANKS = tuple(b for b in BANKS if b not in _AMBIG_BANKS)
_BANK_TAIL = ("은행", "뱅크", "카드", "금융", "금고", "저축", "캐피탈", "투자")
_ADJ_SEP = re.compile(r"[\s:：()\[\]/|,-]{0,5}\Z")


def _bank_word_in(text: str, b: str, adjacent_only: bool = False) -> bool:
    start = 0
    blen = len(b)
    tlen = len(text)
    while True:
        i = text.find(b, start)
        if i < 0:
            return False
        start = i + 1
        if i > 0 and "가" <= text[i - 1] <= "힣":
            continue
        j = i + blen
        k = j
        while k < tlen and "가" <= text[k] <= "힣":
            k += 1
        tail_ko = text[j:k]
        if tail_ko and not tail_ko.startswith(_BANK_TAIL):
            continue
        if adjacent_only and not tail_ko and _ADJ_SEP.match(text, j) is None:
            continue
        return True


# 일반전화 모양: 지역번호(02·031~064·070) - 국번 3~4자리(첫 자리 2~9) - 번호 4자리 (D-87)
_TEL_SHAPE = re.compile(r"\(?0(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]|70)\)?[-.\s)]\s?[2-9]\d{2,3}[-.\s]\d{4}")
_BIZNO_SHAPE = re.compile(r"\d{3}-\d{2}-\d{5}")
_DATE_HEAD = re.compile(r"(19|20)\d{2}-\d{1,2}-\d{1,2}")


_ACCT_LABEL = re.compile(r"(?:계좌\s*번호|계좌|입금\s*계좌|환불\s*계좌|지급\s*계좌|account\s*(?:no\.?|number)?)\s*[:：]?\s*$", re.I)


# 은행이 공개한 계좌 형식 — 1차 출처를 원문으로 대조한 것만 (D-163, docs/RESEARCH_PII_ENGINES.md 5장).
# 형식만으로는 계좌로 판정하지 않는다(다른 엔진도 같음). 문맥이 있을 때 근거로만 덧붙인다.
_SRC_FSS = "금융감독원·경찰청 2024 적금 계좌 체계"
_SRC_SEMAS = "소상공인시장진흥공단 안내"
_ACCT_FORMATS = tuple((n, b, re.compile(r), src) for n, b, r, src in (
    ("농협 신계좌", "농협", r"(?:301|302|312)-\d{4}-\d{4}-\d{2}", _SRC_SEMAS),
    ("지역농협 신계좌", "농협", r"(?:351|352|356)-\d{4}-\d{4}-\d{2}", _SRC_SEMAS),
    ("농협 구계좌", "농협", r"\d{3}-(?:01|02|12)-\d{6}", _SRC_SEMAS),
    ("지역농협 구계좌", "농협", r"\d{6}-(?:51|52|56)-\d{6}", _SRC_SEMAS),
    ("카카오뱅크 입출금", "카카오뱅크", r"3333-\d{2}-\d{7}", "카카오뱅크 안내"),
    ("국민은행 적금", "국민", r"\d{4}(?:03|23|26)-\d{2}-\d{6}", _SRC_FSS),
    ("신한은행 적금", "신한", r"(?:230|223)-\d{3}-\d{6}", _SRC_FSS),
    ("하나은행 적금", "하나", r"\d{3}-\d{6}-\d{3}(?:21|25)", _SRC_FSS),
    ("수협 적금", "수협", r"(?:1400|1410)-\d{4}-\d{4}", _SRC_FSS),
    ("기업은행 적금", "기업", r"\d{3}-\d{6}-14-\d{3}", _SRC_FSS),
    ("산업은행 적금", "산업", r"(?:031|032|037)-\d{4}-\d{4}-\d{3}", _SRC_FSS),
    ("카카오뱅크 적금", "카카오뱅크", r"\d355-\d{2}-\d{7}", _SRC_FSS),
    ("케이뱅크 적금", "케이뱅크", r"110-2\d{2}-\d{6}", _SRC_FSS),
    ("토스뱅크 적금", "토스뱅크", r"300\d-\d{4}-\d{4}", _SRC_FSS),
    ("부산은행 적금", "부산", r"104-\d{4}-\d{4}-\d{2}", _SRC_FSS),
))
_BANK_ALIAS = {"카뱅": "카카오뱅크", "케뱅": "케이뱅크", "K뱅크": "케이뱅크", "토뱅": "토스뱅크", "NH": "농협", "KB": "국민", "IBK": "기업"}
# 문맥 낱말이 문장을 넘어 다른 값의 문맥이 되지 않게 — 줄바꿈, 문장 끝(. ! ? 뒤 빈칸), ; 에서 끊는다(쉼표는 끊지 않음)
_CLAUSE_END = re.compile(r"\n|;|(?<![0-9A-Za-z])[.!?。](?=\s)|(?<=[가-힣])[.!?。](?=\s|$)")


def _clause(ctx, m, before: int = 30, after: int = 10) -> tuple:
    b = ctx.text[max(0, m.start() - before): m.start()]
    ends = list(_CLAUSE_END.finditer(b))
    if ends and re.search(r"[가-힣A-Za-z]", b[ends[-1].end():]):
        b = b[ends[-1].end():]     # 경계 뒤에 다른 낱말이 있을 때만 끊음 — '입금은 아래로. 110-…'처럼 값만 오면 앞 문장이 값의 문맥
    a = ctx.text[m.end(): m.end() + after]
    e = _CLAUSE_END.search(a)
    if e:
        a = a[:e.start()]
    return b, a


def _account_kw(ctx, m) -> Optional[str]:
    """ctx.keyword 와 같되 값이 든 문장 안에서만 (D-163)"""
    kws = list(ACCOUNT_KW + _CLEAR_BANKS) + list(ctx.custom.get("account", []))
    hdr = ctx.header(m.start())
    if hdr:
        hl = hdr.lower()
        if any(k.lower() in hl for k in kws if k):
            return f"열 제목 '{hdr}'"
    b, a = _clause(ctx, m)
    win = (b + " \x00 " + a).lower()
    for k in kws:
        if k and k.lower() in win:
            if k.isascii() and not re.search(r"(?<![a-z0-9])(?<![0-9] )" + re.escape(k.lower()) + r"(?![a-z])", win):
                continue                   # 'KB' 가 '500 KB'·'500KB' 용량 표기에 든 것 (D-167)
            return f"문맥 키워드 '{k}'"
    return None


# 값 바로 앞·뒤 은행명: 일반 낱말과 겹치는 약칭(부산·하나·우리·기업 …)은 '은행'이 붙을 때만, 영문 약칭(KB·NH·IBK)은
# 앞이 숫자가 아닐 때만('500 KB' 용량 표기 제외) (D-167, 릴리스 전 검토)
_CLEAR_ALT = "|".join(sorted(map(re.escape, (b for b in BANKS if b not in _AMBIG_BANKS)), key=len, reverse=True))
_AMBIG_ALT = "|".join(sorted(map(re.escape, _AMBIG_BANKS), key=len, reverse=True))
_BANK_BEFORE = re.compile(r"(?<![A-Za-z0-9가-힣])(?<![0-9] )(?:(?:" + _CLEAR_ALT + r")(?:은행|뱅크)?|(?:" + _AMBIG_ALT + r")은행)\s*[:：]?\s*$")
_BANK_ALT_KO = "|".join(sorted((re.escape(x) for x in BANKS if not x.isascii() and x not in _AMBIG_BANKS), key=len, reverse=True))
# 묶어 쓴 계좌 모양('999999-99-999999 국민으로', '999 999999 99 999 기업')에서는 약칭도 인정 — 연도 나열·금액은 제외
_BANK_BEFORE_AMB = re.compile(r"(?<![A-Za-z0-9가-힣])(?:" + _AMBIG_ALT + r")\s*[:：]?\s*$")
_BANK_AFTER_AMB = re.compile(r"\s?(?P<b>" + _AMBIG_ALT + r")(?=으로|로|에|을|를|이|가|은|는|의|와|과|이고|이며|입니다|이에요|예요|요|[\s,.)!?]|$)(?!\s*(?:원|명|건|개|년|월|일|%))")
_ACCT_CTX = re.compile(r"계좌|입금|송금|이체|통장|예금주")
_YEAR_LIST = re.compile(r"(?:(?:19|20)\d{2}[ .-]){2,}(?:19|20)\d{2}")
_BANK_AFTER = re.compile(r"\s?(?P<b>(?:" + _BANK_ALT_KO + r")(?:은행)?|(?:" + _AMBIG_ALT + r")은행)(?=으로|로|에|을|를|이|가|은|는|의|와|과|도|만|이고|이며|입니다|이에요|요|[\s,.)]|$)")


def _bank_adjacent(ctx, m) -> Optional[str]:
    """값 바로 앞·뒤에 붙은 은행명 — '케이뱅크 110…', '110-234-567890 국민으로', '351 1234 5678 91 농협으로' (D-164, KDPII)"""
    before = ctx.text[max(0, m.start() - 12):m.start()]
    if _BANK_BEFORE.search(before):
        return "은행명 바로 뒤"
    a = _BANK_AFTER.match(ctx.text, m.end())
    if a:
        return f"은행명 '{a.group('b')}' 바로 앞"
    raw = m.group(0)
    if raw.isdigit():
        # 붙여 쓴 번호는 '국민으로·국민입니다', 또는 같은 문장에 '계좌·입금·이체' 등이 있을 때만 — 지명·일반 낱말 약칭은 오탐이 많음 (D-167)
        a = _BANK_AFTER_AMB.match(ctx.text, m.end())
        cb, ca = _clause(ctx, m, 30, 20)
        acct = _ACCT_CTX.search(cb + " " + ca)
        if a and (acct or re.match(r"\s?국민(?:으로|로|입니다|이에요|요)", ctx.text[m.end():m.end() + 7])):
            return f"은행명 '{a.group('b')}' 바로 앞"
        if (acct or re.search(r"(?<![가-힣])국민\s*[:：]?\s*$", before)) and _BANK_BEFORE_AMB.search(before):
            return "은행명 바로 뒤"
        return None
    if _YEAR_LIST.fullmatch(raw.strip()):
        return None                        # 붙여 쓴 긴 번호('601234567890 부산으로')·연도 나열('부산 2023 2024 2025')은 약칭으로 판단하지 않음 (D-167)
    if _BANK_BEFORE_AMB.search(before) and not re.match(r"\s*(?:원|명|건|개|%)", ctx.text[m.end():m.end() + 3]):
        return "은행명 바로 뒤"
    a = _BANK_AFTER_AMB.match(ctx.text, m.end())
    if a:
        return f"은행명 '{a.group('b')}' 바로 앞"
    return None


def check_account(m, ctx):
    raw = m.group(0)
    d = digits(raw)
    if " " in raw or "." in raw:
        # 띄어 쓴·점 구분 묶음(110 234 567890)은 바로 앞 '계좌(번호)' 표지, 계좌 열 제목, 바로 앞·뒤 은행명이 있을 때만 (D-163·D-164)
        hdr = ctx.header(m.start())
        if not (_ACCT_LABEL.search(ctx.text[max(0, m.start() - 15):m.start()]) or (hdr and "계좌" in hdr) or _bank_adjacent(ctx, m)):
            return None
        if d.startswith("01") or _TEL_SHAPE.fullmatch(raw.strip()):
            return None                    # 전화번호를 띄어 쓴 것(02 2345 6789, 010 …) — 산업은행 '031 …'계좌는 남김 (D-167)
        if len(d) == 13 and _birth_from_rrn(d) is not None and (rrn_checksum(d) or frn_checksum(d)):
            return None
    if "-" not in raw and " " not in raw and "." not in raw:
        # 붙여 쓴 숫자는 바로 앞에 '계좌(번호)' 표지, 계좌 열 제목, 바로 앞·뒤 은행명이 있을 때만 (D-161 ②·D-164 — 주문·관리번호 같은 긴 숫자가 많아 좁게)
        hdr = ctx.header(m.start())
        if not (_ACCT_LABEL.search(ctx.text[max(0, m.start() - 15):m.start()]) or (hdr and "계좌" in hdr) or _bank_adjacent(ctx, m)):
            return None
        if len(d) == 13 and _birth_from_rrn(d) is not None and (rrn_checksum(d) or frn_checksum(d)):
            return None                    # 주민·외국인 검증식에 맞는 13자리는 그쪽이 판정
        if d.startswith("01") and len(d) in (10, 11):
            return None                    # 휴대전화를 붙여 쓴 것
    if not 10 <= len(d) <= 14 or len(set(d)) < 3 or _neg(ctx, m):
        return None
    if _TEL_SHAPE.fullmatch(raw.strip()):
        # 043-931-5499처럼 지역번호-국번-번호 모양이면 계좌가 아니라 전화번호로 본다
        # (사용자 제보 2026-12-01: 근처에 '계좌'·은행명이 있어도 전화번호, D-87)
        return None
    if _BIZNO_SHAPE.fullmatch(raw) and bizno_ok(d) and "사업자" in ctx.text[max(0, m.start() - 20):m.start()]:
        return None                    # '사업자등록번호 123-45-67891' — 검증번호가 맞는 사업자등록번호 (D-89)
    if _DATE_HEAD.match(raw):
        return None
    kw = _account_kw(ctx, m)
    if not kw:
        hdr = ctx.header(m.start())
        if hdr and any(_bank_word_in(hdr, b) for b in _AMBIG_BANKS):
            kw = f"열 제목 '{hdr}'"
        else:
            before = _clause(ctx, m)[0]
            hit_b = next((b for b in _AMBIG_BANKS if _bank_word_in(before, b, adjacent_only=True)), None)
            if hit_b:
                kw = f"문맥 키워드 '{hit_b}'"
            else:
                kw = _bank_adjacent(ctx, m)          # '… 국민으로'처럼 짧은 은행명이 값 바로 뒤 (D-164)
    if not kw:
        return None  # 문맥 필수
    ev = ["숫자 그룹 계좌번호 형식", kw]
    rec = ctx.text
    bank = next((b for b in BANKS if (b in _CLEAR_BANKS and b in rec) or (b in _AMBIG_BANKS and _bank_word_in(rec, b))), None)
    if bank and "예금주" in rec:
        ev.append(f"은행명 '{bank}'과 '예금주'가 함께 있음")
        grade = "sure"
    else:
        grade = "likely"
    # 은행명과 형식의 은행이 같을 때만 근거로 — 형식만으로는 은행을 단정할 수 없음(예: 110-2… 는 케이뱅크 적금이자 신한 입출금 모양) (D-163)
    fmt = bank and next((f for f in _ACCT_FORMATS if f[1] == _BANK_ALIAS.get(bank, bank) and f[2].fullmatch(raw)), None)
    if fmt:
        ev.append(f"은행명과 계좌 형식 일치 — {fmt[0]}({fmt[3]})")
    keep = mask_keep(raw, 3, 3)
    return grade, ev, keep


ROLE_ACCOUNTS = {"info", "admin", "help", "webmaster", "noreply", "no-reply", "support", "master", "contact",
                 "sales", "root", "postmaster", "office", "service", "cs", "hr", "privacy"}


# 로마자 성씨 — 주소의 앞부분('hong.gildong', 'gildong.hong')에 사람 이름이 드러나는지 (D-188)
_ROMAN_SURNAMES = {
    "kim", "gim", "lee", "yi", "rhee", "park", "pak", "bak", "choi", "choe", "jung", "jeong", "chung", "kang", "cho", "jo", "yoon",
    "yun", "jang", "chang", "lim", "im", "han", "oh", "seo", "suh", "shin", "sin", "kwon", "gwon", "hwang", "ahn", "an", "song",
    "jeon", "jun", "chun", "hong", "yu", "yoo", "ryu", "ko", "go", "moon", "mun", "yang", "son", "sohn", "bae", "baek", "paik",
    "heo", "huh", "nam", "sim", "shim", "noh", "roh", "ha", "kwak", "sung", "seong", "cha", "joo", "ju", "woo", "koo", "ku",
    "min", "na", "jin", "ji", "eom", "um", "chae", "won", "cheon", "bang", "gong", "kong", "hyun", "ham", "byun", "byeon",
    "yeom", "yeo", "chu", "choo", "seok", "suk", "seol", "sul", "ma", "gil", "kil", "yeon", "wi", "pyo", "myung", "ban",
    "ra", "wang", "geum", "ok", "yook", "maeng", "je", "mo", "tak", "kook", "guk", "kye", "gye", "nah", "lyu", "doh"}
_NAME_LOCAL_SPLIT = re.compile(r"[._-]")


def email_local_has_name(local: str) -> bool:
    """주소 앞부분이 '성씨 + 이름' 꼴인가 — 'hong.gildong', 'gildong_hong', 'kim-minsu' (구분자로 나뉜 영문 낱말 둘 이상 중 하나가 성씨)"""
    parts = [p for p in _NAME_LOCAL_SPLIT.split(local.lower()) if p]
    if len(parts) < 2 or not all(p.isalpha() and 2 <= len(p) <= 10 for p in parts[:3]):
        return False
    if any(p in _NOT_GIVEN_WORDS for p in parts[:3]):
        return False                                   # 'kim.data', 'lee.team' — 이름이 아닌 흔한 영어 낱말
    return any(p in _ROMAN_SURNAMES for p in parts[:3]) and any(p not in _ROMAN_SURNAMES and len(p) >= 2 for p in parts[:3])


_NOT_GIVEN_WORDS = {"data", "team", "test", "dev", "web", "mail", "info", "help", "office", "admin", "news", "sales", "work",
                    "biz", "lab", "center", "dept", "staff", "user", "group", "kr", "korea", "official", "public", "service"}


EMAIL_NEED_LINK = "\x00결합 확인"     # 내부 표시 — 결과에는 남지 않음 (D-188)
_ROLE_PREFIX = re.compile(r"^(?:" + "|".join(sorted(map(re.escape, ROLE_ACCOUNTS), key=len, reverse=True)) + r")(?:[._-]?\d*|[._-][a-z]+)?$")


def check_email(m, ctx):
    """이메일 (D-188, 사용자 원칙 2026-12-21 '특정인을 유추할 수 있으면 개인정보 — 이메일 하나만으로는 어렵지만 다른 정보와 조합해
    특정인을 알 수 있으면 개인정보'): 공유 역할 주소는 뺌, 주소에 이름이 드러나면 '가능성 높음', 그 밖에는 같은 줄·행·기록·앞 줄의
    이름·개인 번호와 이어질 때만 올리고 혼자면 '의심' — 판단은 Detector._email_with_link"""
    v = m.group(0)
    local, _, dom = v.lower().partition("@")
    if re.search(r"\.(png|jpe?g|gif|svg|js|css|webp)$", dom):
        return None
    ev = [f"이메일 형식 (@{dom})"]
    if local in ROLE_ACCOUNTS or _ROLE_PREFIX.match(local):
        return _drop(ctx, "공유 역할 주소(info@·webmaster@ 등) — 특정인을 가리키지 않음")
    if email_local_has_name(local):
        ev.append("주소에 이름이 드러남")
        return "likely", ev, mask_email(v)
    ev.append(EMAIL_NEED_LINK)
    return "suspect", ev, mask_email(v)


BIRTH_KW = ("생년월일", "생일", "출생", "생년", "DOB", "birth")


# 생일이 아닌 날짜 표지 — 값에 생년월일 표지보다 더 가까우면 그 날짜는 생년월일이 아님 (D-163, 공개 엔진 2곳)
_NOT_BIRTH = re.compile(r"발급일|발행일|입고일|출고일|점검일|검수일|입사일|퇴사일|가입일|접수일|시행일|등록일|작성일|신청일|계약일|만료일|유효기간|제조일|처리일|방문일|결제일|"
                        r"납부일|변경일|수정일|발령일|입학일|졸업일|기준일|issue|expir|join", re.I)
# '발생일자'·'발생년월일'·'재생일시' 속 '생일'·'생년'은 생일이 아님 (D-194, 수행사 정형데이터 생년월일 142,369건 중 106,235건)
_BIRTH_KW_RE = re.compile(r"(?:(?<![발재학])|(?<=기재)|(?<=등재))(?:생년월일|생일|생년)|출생|(?<![a-z])dob(?![a-z])|birth", re.I)


_CUTOFF_AFTER = re.compile(r"\s?(?:이전|이후|전에|전까지|후에|전부터|부터|까지|현재|당시|기준|전\s?(?:출생|태어))")


def _birth_label(ctx, m) -> Optional[str]:
    """값 앞(같은 문장 30자)과 바로 뒤에서 생년월일 표지 찾기 — 더 가까운 다른 날짜 표지가 있으면 없음.
    뒤쪽 표지는 그 뒤에 다른 값이 이어지면(가입일: 2024.03.15 생년월일: 1990…) 다음 값의 표지이므로 세지 않는다."""
    hdr = ctx.header(m.start())
    if hdr:
        if _NOT_BIRTH.search(hdr):
            return None
        if _BIRTH_KW_RE.search(hdr):
            return f"열 제목 '{hdr}'"
    b, a = _clause(ctx, m, 30, 12)
    custom = [k for k in ctx.custom.get("birth", []) if k]
    if custom:                                   # 설정에서 더한 문맥 낱말
        lb = b.lower()
        for k in custom:
            if k.lower() in lb and not (_NOT_BIRTH.search(b[lb.rfind(k.lower()):])):
                return f"문맥 키워드 '{k}'"
    kb = list(_BIRTH_KW_RE.finditer(b))
    nb = list(_NOT_BIRTH.finditer(b))
    if kb and not (nb and nb[-1].start() > kb[-1].start()):
        return f"문맥 키워드 '{kb[-1].group(0)}'"
    if nb:
        return None
    ka = _BIRTH_KW_RE.search(a)
    if ka and not _NEXT_VALUE.match(a, ka.end()) and not _NOT_BIRTH.search(a[:ka.start()]):
        return f"문맥 키워드 '{ka.group(0)}'"
    return None


# 날짜 바로 뒤의 '생' — '1985.3.15.생'·'1985년 3월 15일생'. '생산'·'생방송'과 '…생부터·까지·이후'(대상 기준)는 아님 (D-197)
_BORN_AFTER = re.compile(r"\.?(?! 생 [가-힣])[ ]?생(?:(?=입니다|이며|이고|으로|임)|(?![가-힣A-Za-z0-9]))"
                         r"(?!\s?(?:이후|이전|부터|까지|이상|이하|미만|기준|[~∼–]))")
_BORN_ANY = re.compile(r"\d ?[일.]? ?생(?![가-힣])|\d ?[일.]? ?생(?:입니다|이며|이고|으로|임)")
_RANGE_BEFORE = re.compile(r"[~∼–]\s*$|부터\s*$")


def _born_after(ctx, m) -> bool:
    return (_BORN_AFTER.match(ctx.text, m.end()) is not None
            and _RANGE_BEFORE.search(ctx.text[max(0, m.start() - 6): m.start()]) is None
            and _NOT_BIRTH.search(ctx.text, max(0, m.start() - 12), m.start()) is None       # '입고일 2024. 3. 15. 생' (D-199)
            and not _NOT_BIRTH.search(ctx.header(m.start()) or ""))


def check_birth(m, ctx):
    raw = m.group(0)
    nums = re.findall(r"\d+", raw)
    short = len(nums) == 3 and len(nums[0]) == 2 or len(nums) == 1 and len(nums[0]) == 6
    if len(nums) == 1 and len(nums[0]) == 8:      # YYYYMMDD
        s = nums[0]
        y, mo, dd = int(s[:4]), int(s[4:6]), int(s[6:8])
    elif len(nums) == 1:              # YYMMDD
        s = nums[0]
        y, mo, dd = int(s[:2]), int(s[2:4]), int(s[4:6])
    else:
        y, mo, dd = (int(x) for x in nums[:3])
    if short:
        y += 1900 if y > date.today().year % 100 else 2000
    try:
        b = date(y, mo, dd)
    except ValueError:
        return None
    if b > date.today() or y < 1900:
        return None
    kw = _birth_label(ctx, m) or ("날짜 바로 뒤 '생'" if _born_after(ctx, m) else None)
    if not kw:
        return None  # 날짜는 너무 흔해 문맥 없으면 제외
    cut = _CUTOFF_AFTER.match(ctx.text, m.end())
    now_of = re.match(r"\s?(?:현재|당시)(?:의|에|까지|로|를)", ctx.text[m.end():m.end() + 6])     # '현재의 태아' — '현재 주소:' 칸 제목은 아님 (D-167)
    if cut and (now_of or not _BIRTH_KW_RE.search(_clause(ctx, m, 30, 0)[0])):
        # 표지가 날짜 뒤에 올 때만('… 이전에 출생한 사람') — '생년월일 1990-01-15 기준으로'처럼 표지가 앞이면 진짜 생일
        return _drop(ctx, "기준 날짜(…이전·이후·현재) — 한 사람의 생일이 아님")   # '1990년 1월 1일 이전에 출생한 사람' (D-166, 법령)
    if len(nums) > 1:
        keep = raw.index(nums[0]) + len(nums[0])              # 연도까지만 보이게 — 두 자리 연도 '88.07.14' 도 (D-167)
        masked = raw[:keep] + re.sub(r"\d", "*", raw[keep:])
    else:
        masked = raw[:(4 if len(raw) == 8 else 2)] + "****"
    return "likely", ["생년월일 유효", kw], masked


VEHICLE_CHARS = "가나다라마거너더러머버서어저고노도로모보소오조구누두루무부수우주아바사자배허하호"
_LEAD_DIGITS = re.compile(r"\d+")
_VEHICLE_BAD_TAIL = re.compile(
    r"\s*(?:년|월|일|원|만\s*원?|억\s*원?|천\s*원?|조\s*원?|명|인|세대|가구|건|개|회|차|점|등급|단계|퍼센트|%)(?![가-힣])"
)


# 법원 사건번호는 번호판과 모양이 같다 (D-207, 사용자 결과 2026-12-22 150건): 2000년 전 '98누1234', 줄여 쓴 '25누1234'(2025누1234).
# 요즘 연도를 줄인 꼴은 행정사건 부호(구·누·두)만. 같은 줄이나 앞 줄에 법원·소송 낱말이 있고 차를 가리키는 말이 없을 때만 뺀다
_CASE_NO = re.compile(r"[4-9]\d[나다라마그구누두루무부아노도모로보오고허후]\d{1,6}|[0-2]\d[나다라마그구누두루무부아노도모로보오고허후]\d{1,6}")
CASE_ADMIN = "구누두"
_CASE_NEAR = re.compile(r"선고|판결|사건\s?번호|파기\s?환송|상고심|항소심")            # 요즘 연도 + 민사·형사 부호('25나1234')는 더 뚜렷한 말이 있을 때만
_COURT_END = re.compile(r"(?:법원|고법|지법|대법)\s*$")
_COURT = re.compile(r"대법원|(?:고등|지방|행정|가정|특허)법원|(?:서울|부산|대구|광주|대전|수원)\s?(?:고법|지법)|선고|판결|상고|항소|사건\s?번호|행정소송|처분\s?취소|취소\s?(?:청구|소송)|파기\s?환송|승소|패소|원심|\d{2,4}(?:구합|구단)\d")
_CAR_WORD = re.compile(r"차량|승용|승합|화물|택시|버스|트럭|번호판|오토바이|이륜|운전|주차")


def check_vehicle(m, ctx):
    raw = m.group(0)
    head = _LEAD_DIGITS.match(raw).group(0)
    if (len(head) == 2 and head == "00") or (len(head) == 3 and head[0] == "0") or raw[-4:] == "0000":
        # 두 자리 차종 분류기호 '00'(D-89), 0으로 시작하는 세 자리 차종기호, 일련번호 '0000'은 등록번호판이 아님 (D-132)
        return None
    kw = ctx.keyword("vehicle", ("차량", "차번", "번호판", "자동차", "이륜차"), m.start(), m.end())
    spaced = not raw[len(head)].strip()
    # '12 가 3456'처럼 띄운 꼴은 D-133 에서 '차량' 문맥이 있을 때만 봤으나, 대화·녹취 글에 흔하고(KDPII 52건 모두 이 꼴)
    # 법령·BMT·공개 저장소 약 7천만 자에서 문맥 없는 이 모양이 0건이라 문맥 없이도 '의심'으로 남김 (D-165)
    if not kw and _VEHICLE_BAD_TAIL.match(ctx.text, m.end()) is not None:
        return None   # '101호 1200만원'·'302호 2026년'·'12조 2026년'처럼 호실·조문 뒤 연도·금액·인원 제외 (D-132)
    if (not kw and _CASE_NO.fullmatch(raw) and not _CAR_WORD.search(ctx.text)
            and (_COURT.search(ctx.text) or (ctx.near and _COURT.search(ctx.near)))
            and (raw[0] > "2" or raw[2] in CASE_ADMIN or _CASE_NEAR.search(ctx.text) or _COURT_END.search(ctx.text, 0, m.start()))):
        return _drop(ctx, "법원 사건번호")           # D-207
    ev = ["번호판 형식" + (" (띄어 씀)" if spaced else "")]
    if kw:
        ev.append(kw)
    before = ctx.text[max(0, m.start() - 3): m.start()].rstrip()
    region = next((r for r in REGIONS if before.endswith(r)), "")
    if not region and m.start() > 0 and "가" <= ctx.text[m.start() - 1] <= "힣":
        return None   # '제12가3456'처럼 한글 낱말에 붙은 숫자는 번호판으로 보지 않음
    compact = region + raw.replace(" ", "")
    return ("likely" if kw else "suspect"), ev, compact[:-4] + "**" + compact[-2:]


SIDO = ("서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|세종특별자치시|경기도|"
        "강원특별자치도|강원도|충청북도|충청남도|전북특별자치도|전라북도|전라남도|경상북도|경상남도|제주특별자치도|"
        "서울시|부산시|대구시|인천시|광주시|대전시|울산시|서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|"
        "전북|전남|경북|경남|제주")
_NOT_ROAD_WORDS = frozenset((
    "절차로", "근거로", "사유로", "결과로", "규모로", "추가로", "별도로", "신규로", "최초로", "수시로", "정기로", "비율로",
))
# 지번주소 끝 글자(동·리·가)로 끝나지만 법정동·리가 아닌 일반 행정 명사 — 실제 동 이름('이동'·'상동' 등)은 넣지 않는다 (D-132)
_NOT_JIBUN_WORDS = frozenset((
    "관리", "처리", "수리", "정리", "분리", "권리", "원리", "금리", "격리", "비리", "복리", "심리", "윤리", "합리",
    "평가", "참가", "단가", "추가", "인가", "허가", "국가", "물가", "원가", "증가", "휴가", "병가", "공가", "여가", "호가", "불가",
    "아동", "공동", "활동", "행동", "변동", "작동", "자동", "수동", "협동", "연동", "가동", "기동", "출동", "감동", "진동",
))
_ADDR_BAD_UNIT = re.compile(
    r"\s*(?:명|인|원|억|만\s*원?|천\s*원?|조\s*원?|건|개|개소|회|차|년|월|일|시|분|초|세|살|팀|과|부|반|종|점|위|배|등급|단계|퍼센트|%)(?![가-힣])"
)
_DONG_HO_RE = re.compile(r"\s*,?\s*(?:\d+\s*동\s*)?\d+\s*호")


_SEJONG = ("세종특별자치시", "세종시", "세종")
_ADDR_LABEL = re.compile(r"(?:주소|배송지|거주지|주거지|주소지|소재지|현주소|도로명주소|지번주소)\s*(?:는|은)?\s*[:：]?\s*$")
_ADDR_LABEL_ANY = re.compile(r"주소|배송지|거주지|주거지|소재지")


def check_address(m, ctx):
    if _biz_row(ctx, m):
        return _drop(ctx, "사업자 정보 — 업체·시설 목록의 주소")
    road = m.group("road")
    jibun = m.group("jibun")
    sido, sgg = m.group("sido"), m.group("sgg")
    if not sido and sgg == "세종시":            # '세종시'는 시·도 목록에 없어 시·군·구 자리로 읽힘
        sido, sgg = sgg, None
    labeled = None
    if not (sido and sgg):
        if sido and not sgg:
            if sido not in _SEJONG:
                return None            # 세종 말고는 시·군·구가 있어야 (서울 한빛로 12 같은 글은 그대로 뺌)
        else:
            # 시·도가 없으면 바로 앞 '주소·배송지' 표지(같은 칸)나 주소 열 제목이 있을 때만 (D-163)
            hdr = ctx.header(m.start())
            if _ADDR_LABEL.search(ctx.text[max(0, m.start() - 15):m.start()]):
                labeled = "주소 표지 바로 뒤"
            elif hdr and _ADDR_LABEL_ANY.search(hdr) and sgg:
                labeled = f"열 제목 '{hdr}'"         # 열 제목만이면 시·군·구까지 있어야 — 주소 칸 안의 '101동 1203호'를 한 번 더 세지 않게
            else:
                return None
            if jibun and jibun[0].isdigit():
                return None                          # '101동' — 아파트 동 번호이지 지번 동 이름이 아님
    if road and (road.endswith("으로") or road in _NOT_ROAD_WORDS):
        return None
    if jibun and jibun in _NOT_JIBUN_WORDS:
        return None
    tail = ctx.text[m.end(): m.end() + 20]
    if _ADDR_BAD_UNIT.match(tail) is not None:
        return None
    ev = ["도로명주소 형식" if road else "지번주소 형식"]
    if labeled:
        ev.append(labeled + (" (시·도 없음)" if not sido else ""))
        head = m.group("head").strip()
        shown = head or (road or jibun)
        return ("likely" if sgg else "suspect"), ev, f"{shown} ***"
    if _DONG_HO_RE.match(tail) is not None:
        ev.append("동·호수 포함")
        grade = "sure"
    else:
        kw = ctx.keyword("address", ("주소", "거주지", "배송지", "주거지", "소재지"), m.start(), m.end())
        if kw:
            ev.append(kw)
        grade = "likely" if kw else "suspect"
    head = m.group("head").strip()
    return grade, ev, f"{head} ***"


# 표가 줄로 쪼개진 문서에서 바로 뒤 줄의 이름을 성명으로 보게 하는 직위·역할어 (D-36)
ROLE_WORDS = ("책임자", "담당자", "성명", "이름", "사무관", "주무관", "연구관", "연구사", "서기관", "과장", "팀장", "국장", "실장",
              "부장", "차장", "대리", "주임", "연구원", "선임", "책임", "수석", "위원장", "단장", "센터장", "원장", "교수",
              "대표자", "신청인", "보호자", "예금주", "수령인", "작성자", "문의")
NEAR_PERSONAL = ("담당자", "책임자", "연락처", "문의", "사무관", "주무관", "연구관", "서기관", "자택", "휴대")
NAME_MARKERS = ("성명", "이름", "고객명", "성함", "신청인", "보호자", "예금주", "수령인", "담당자")
# 공공·수사·민원·의료 서식의 역할 표지어 — 일반 낱말로도 흔해 '역할어: 이름'처럼 쌍점(=, |)이 있을 때만 (D-163, 공개 엔진 2곳)
NAME_ROLE_MARKERS = ("민원인", "청구인", "피의자", "피해자", "신고자", "신고인", "참고인", "고소인", "고발인", "원고", "피고",
                     "환자명", "환자", "수취인", "받는 분", "받는분", "발신인", "응답자", "피평가자")
NAME_STOP_ROLE = {"경비실", "관리실", "주식회사", "회사", "법인", "기관", "미기재", "익명", "무기명", "해당없음", "해당", "다수", "불명",
                  "미확인", "관리사무소", "사무실", "본사", "지점", "센터", "대표", "가족", "보호자", "대리인", "아동", "학생"}
NAME_STOP = {"없음", "미상", "입력", "확인", "기재", "작성", "본인", "고객", "담당", "성명", "이름", "주소", "연락처",
             "생년월일", "번호", "직급", "부서", "서명", "날짜", "일자", "안내", "변경", "등록", "정보", "미정",
             "요청", "참고", "기타", "날인", "일동", "지정", "배정", "선임", "란", "칸", "표시", "필수", "선택",
             "공란", "별도", "동일", "동의", "전화", "주소지", "가족", "신청", "접수", "명의", "전원", "명단", "목록",
             "현황", "변경", "수정", "삭제", "추가", "기준", "정정", "공개", "비공개", "제외", "포함", "부분", "배포", "보도",
             "사무관", "주무관", "연구관", "연구사", "서기관", "국장", "부장", "차장", "주임", "사원", "선임", "수석", "위원",
             "위원장", "단장", "원장", "정책", "기획", "전략", "총괄", "지원", "운영", "관리", "협력", "조정", "평가", "사업",
             "확인필", "미기재", "부재중", "부재시", "동반시", "변경시", "본인만"}


# '이'+조사·어미 꼴 (이나·이며 …) — 앞 낱말에 붙은 조사가 따로 떨어져 '성씨 이 + 한 글자'처럼 보이는 것
_COPULA = {"이나", "이며", "이면", "이고", "이다", "이라", "이랑", "이든", "이야", "이요", "이여", "이지", "이니", "이자",
           "이건", "이란", "이므로", "이어서", "이었다", "이며서", "이거나", "이든지", "이라도", "이라면", "이었고", "하여금"}
_JOSA_TAIL = set("이의을를는에로와과도")
_JOSA_HARD = set("의을를는에로와과")
_VERB_FORM = ("하여", "되어", "하며", "하면", "하고", "한", "할", "된", "될")
_JOSA1 = set("는가을를의에도와과로")      # '은'·'이'는 뺌 — 하은·지은·다은처럼 이름 끝에 흔함 (이하+은 ≠ 이하은)
_STATUS_END = ("중", "됨", "함", "음", "에", "에서", "으로", "께")


_VERB_END = ("다", "요", "니다", "고", "며", "면", "게", "까", "데", "죠", "습", "는", "던", "던가")


# 성씨 글자로 시작하는 문서 낱말 — 담당·문의·작성·강사 옆에서 이름으로 읽히던 것 (D-209, 사용자 결과 파일 2026-12-22)
_NOT_NAME_RAW = _load_words("not_name_words_ko.txt")
_NOT_NAME = frozenset(w.lstrip("~=") for w in _NOT_NAME_RAW)      # '…로 보내 주시기 바랍니다'·'지난주' — 이름일 수 없는 일상 낱말 (D-242)
# 사람 이름이기도 한 낱말('노숙자 지원'과 '성명: 노숙자') — 표지·직위가 붙었거나 번호가 바로 이어질 때만 이름 (D-246)
_WORD_NAMES = frozenset(w[1:] for w in _NOT_NAME_RAW if w[0] == "~")
# 직위가 뒤따라도 낱말인 것 — '조선대 교수'. '성명:' 바로 뒤와 '성명' 열에서만 이름 (D-252)
_LABEL_ONLY = frozenset(w[1:] for w in _NOT_NAME_RAW if w[0] == "=")
_GIVEN2 = _load_words("given_names_ko.txt")                      # 두 글자 이름 — 이름일 근거를 더하고(D-242), 드문 글자가 든 이름도 찾음(D-246)
_COMMON_GIVEN = frozenset(w for w in _GIVEN2 if w[0] not in "-+")
_GIVEN3 = _load_words("given_names_more_ko.txt")                 # 덜 흔한 이름 — 앞 두 글자가 보통 낱말이 아닐 때만 근거로 씀 (D-246)
_LESS_GIVEN = frozenset(w[0] + c for w in _GIVEN3 if w[0] != "-" for c in w[2:])         # '경:은혜선' → 경은·경혜·경선
_COMMON_GIVEN_NOT = frozenset(w[1:] for w in _GIVEN2 + _GIVEN3 if w[0] == "-")
_NAME_ANYWAY = frozenset(w[1:3] + c for w in _GIVEN2 if w[0] == "+" for c in w[4:])      # '+이미:나란' → 이미나·이미란 (D-246)
# 문장에서는 늘 낱말로 읽히지만 '성명:' 바로 뒤·'성명' 열에 있으면 이름인 것 — '이동한 거리'와 '성명: 이동한' (D-246)
_LABEL_NAMES = frozenset("이동한 이상은 이상인 이수한 이용한 이주한 조성하 조성한 조정은 지정은".split()) | _WORD_NAMES | _LABEL_ONLY
_COMMON_SURNAMES = frozenset("김이박최정강조윤장임한오서신권황안송전홍유고문양손배백허남심노하곽성차주우구민류나진지엄채원천방공현")
_DOC_WORDS = frozenset("""부서명 부호명 부품명 차량명 강의명 도서명 양식명 원본명 장소명 전시명 문서명 서류명 하시기 하시면 경영진 임원진 단시간
장애성 성지향 정례화 정식화 방법론 최종본 황금률 인솔자 고시문 고지문 표준임""".split())


# 성씨 글자로 시작하는 두 글자 보통 낱말 — '유명인'·'우주인'의 앞 두 글자 (D-246)
_NAME_HEADS = frozenset(_load_words("name_heads_ko.txt")) | frozenset(w for w in COMMON2 | LAW_WORDS if len(w) == 2)


# 두 글자 성('동방'·'서문'·'선우')과 모양이 같은 상호의 끝 — '동방의원'·'서문화원'. 덜 흔한 이름과 같은 것(석재·화원)도 상호로 봄 (D-252)
_FIRM_TAIL = frozenset("의원 학원 화재 운수 석재 철강 세탁 미용 보석 정육 화원 중학 요양 안과 소아".split())


def _has_final(c: str) -> bool:
    """받침이 있는 글자인가 — 조사 '은'은 받침 뒤에만 온다 ('목록은'은 낱말+조사, '유지은'은 이름)"""
    return (ord(c) - 0xAC00) % 28 != 0


def _josa_fits(v: str) -> bool:
    """끝 글자가 앞 글자의 받침과 맞는 조사(또는 님·씨)인가 — '박서연과'·'김민수가'는 예, '신정상가'·'서문상가'는 아니요 (D-252)"""
    return v[-1] in "님씨" or (v[-1] in "과은이") == _has_final(v[-2]) and not v.endswith("안과")      # '강서안과 02-…'는 병원


def _particle_form(v: str) -> bool:
    """'이동은'·'상황은'처럼 '보통 낱말 + 조사 은·이'로도 읽히는 세 글자 (D-252). 공개 글 2,368만 자에 나온 867번이 모두 낱말이었다.
    '박정은'·'이영은'처럼 이름으로 읽히는 것은 given_names_ko.txt 에 '+'로 적어 둔다."""
    return len(v) == 3 and v[2] in "은이" and v[:2] in _NAME_HEADS and _has_final(v[1]) and v not in _NAME_ANYWAY


def _known_word(v: str) -> bool:
    """낱말 목록에 그대로 있는 말"""
    return v in NAME_STOP or v in SENT_STOP or v in COMMON2 or v in _COPULA or v in LAW_WORDS or v in _DOC_WORDS or v in _NOT_NAME


def _did(v: str) -> bool:
    """흔한 낱말 + '해' — '문의해'·'방문해'. 문장에서는 동사이지만 '성명:' 바로 뒤에서는 이름('이수해')일 수 있다 (D-246)"""
    return len(v) == 3 and v[2] == "해" and (v[:2] in COMMON2 or v[:2] in SENT_STOP or v[:2] in LAW_WORDS)


def _word_and_tail(v: str) -> bool:
    """흔한 낱말 + 활용형·상태·접미사·조사 — 지명+한·문의+해·진행+중·가산+세·목록+은"""
    if _did(v):
        return True
    if len(v) >= 3 and v.endswith(_VERB_FORM):    # 위하여·인하여·지명한·송달한·처리된 — 동사 활용형
        stem = v[:-1] if v[-1] in "한할된될" else v[:-2]
        if v.endswith(("하여", "되어", "하며", "하면", "하고")) or stem in COMMON2 or stem in SENT_STOP or len(stem) >= 2 and stem[-1] == "하":
            return True
    for suf in _STATUS_END:          # 진행+중·반려+됨·정보+에: 앞부분이 흔한 낱말일 때만 (김대중 같은 이름은 그대로)
        stem = v[:-len(suf)]
        if v.endswith(suf) and len(stem) >= 2 and (stem in COMMON2 or stem in SENT_STOP or stem in NAME_STOP):
            return True
    if len(v) == 3 and v[:2] in LAW_WORDS and v[2] in _LAW_TAIL:
        return True                    # 가산+세·감모+율·경위+서·소재+지 (D-80: 이름 끝 글자로 흔한 지·서·인·원 등은 앞이 흔한 낱말일 때만 아래 규칙)
    # 목록+은·공간+이·서명+란 ('은'·'이'는 앞부분이 흔한 명사일 때만 — 하은·지은은 그대로. '은'은 받침 뒤에만: 유지은·정보은은 이름, D-246)
    return len(v) == 3 and v[:2] in COMMON2 and (v[2] in NOUN_SUFFIX or v[2] in _JOSA1 or v[2] == "이" or v[2] == "은" and _has_final(v[1]))


def plain_word(v: str) -> bool:
    """성씨 글자로 시작해도 이름이 아닌 흔한 낱말 (사용자 제보 2026-12-01: 추진내용·동기화·승인·반려·정보에).
    흔한 낱말 그대로 / 흔한 명사+조사 / 흔한 명사+접미사(화·자·원 등) / 상태·조사로 끝남(진행중·반려됨·정보에)."""
    if _known_word(v):
        return True
    if len(v) == 2 and v[1] in _JOSA_TAIL:        # 길+이·심+의: 한 글자 낱말에 조사가 붙은 꼴 (두 글자 이름 끝으로 드묾)
        return True
    if len(v) == 3 and v[2] in _JOSA_HARD:         # 오행+의·권한+을·당시+의: 이름 끝으로 거의 안 쓰는 조사
        return True
    # 한다·합니다·하고 — 동사·형용사 어미로 끝나는 말 (이름 끝으로는 드묾)
    return v.endswith(_VERB_END) or _word_and_tail(v)


@functools.lru_cache(maxsize=16384)
def listed_name(v: str) -> bool:
    """흔한 성 50개(두 글자 성은 모두) + 이름 목록에 있는 두 글자인가 — '김형준'·'이상원' (D-246).
    성과 합치면 보통 낱말이 되는 것(유성구·이정표 …)과 낱말 목록에 있는 말은 아님. '정상화'처럼 앞 두 글자만 낱말인 것은
    여기서 거르지 않는다 — '성명:' 뒤처럼 자리가 분명하면 이름이고, 문장 속에서는 _sent_name_ok 가 가른다."""
    given = v[1:] if len(v) == 3 and v[0] in _COMMON_SURNAMES else v[2:] if len(v) == 4 and v[:2] in SURNAMES else ""
    if given not in _COMMON_GIVEN and (given not in _LESS_GIVEN or (v[:2] in _NAME_HEADS if len(v) == 3 else given in _FIRM_TAIL)):
        return False
    return (v not in _COMMON_GIVEN_NOT and v not in _ADJ_STOP and v not in _DONG_NAMES and v not in _CITY_NAMES
            and (v in _NAME_ANYWAY or not _known_word(v)))


_KO_2_4 = re.compile(r"[가-힣]{2,4}")
_KO_3_4 = re.compile(r"[가-힣]{3,4}")


def is_korean_name(v: str) -> bool:
    """'성명:' 표지어 뒤·'성명' 열처럼 맥락이 확실할 때의 이름 모양. 네 글자는 두 글자 성(남궁 등)일 때만
    (전에는 첫 글자만 성씨면 '추진내용'·'사업개요' 같은 네 글자 낱말도 통과 — 사용자 제보 2026-12-01).
    흔한 낱말(plain_word)은 뺀다. 단, 흔한 성 + 이름 목록의 이름이면 그대로 이름 — '이상원'은 '이상'+'원'이 아님 (D-246)."""
    if listed_name(v) or v in _LABEL_NAMES:
        return True
    if _KO_2_4.fullmatch(v) is None or plain_word(v) and (not _did(v) or _known_word(v)):
        return False
    given = v[2:] if len(v) >= 3 and v[:2] in SURNAMES else v[1:]
    if not given or any(g not in GIVEN_EXT for g in given):   # 이름에 쓰이는 글자인지 (드문 이름 글자까지 넓힌 목록, D-72)
        return False
    if len(v) >= 3 and v[:2] in SURNAMES:
        return True
    return len(v) <= 3 and v[0] in SURNAMES


def name_shaped(v: str) -> bool:
    """이름 모양이지만 표지가 이름을 곧바로 가리키지 않는 자리('이름이 …', 열 제목 없는 칸, 민감정보 낱말이 든 세 글자).
    '성명:' 뒤와 달리 보통 낱말로 읽히는 것(이상한·정상화·지문식)은 이름으로 보지 않는다 (D-246)."""
    if v in _COMMON_GIVEN_NOT:
        return False
    if listed_name(v):
        return v in _NAME_ANYWAY or not _word_and_tail(v)
    return is_korean_name(v) and not plain_word(v)


@functools.lru_cache(maxsize=16384)          # 표·목록은 같은 낱말이 되풀이됨 — 메모리에만 (D-192)
def near_name_ok(v: str) -> bool:
    """앞 줄 표지어 규칙(D-36)용: 줄 하나가 통째로 이름일 때. 표가 줄로 풀린 한글 문서에서 '담당자' 다음 줄의
    '추진내용'·'기관명' 같은 머리글 칸을 이름으로 보지 않도록 문장 속 이름(D-61)과 같은 엄격한 판정을 쓴다.
    두 글자는 성 + 흔한 이름 글자이고 흔한 낱말이 아닐 때만."""
    if len(v) == 2:
        return v[0] in SURNAMES and v[1] in GIVEN_SYL and not plain_word(v)
    return _sent_name_ok(v)


@functools.lru_cache(maxsize=8192)
def known_name(v: str) -> bool:
    """이름 목록에 있고 문장 속에서도 이름 모양인가 — 표지·직위가 붙어 이름인 것이 분명한 자리에서 쓴다 (D-252)"""
    return listed_name(v) and near_name_ok(v)


@functools.lru_cache(maxsize=8192)
def common_name(v: str) -> bool:
    """문장 속에서도 흔한 이름인가 ('박서연'은 예, '이야길'은 아니요). 이름일 근거를 더하는 데 쓴다 — 아니라고 해서 이름이 아니라고 보지 않음 (D-242).
    '이동은'처럼 낱말 + 조사로도, '강진서'처럼 지명 + 관서로도 읽히는 것은 모양만 이름인 낱말로 다룬다 (D-252)"""
    return known_name(v) and not _particle_form(v) and not _short_office(v)


def has_common_name(text: str) -> bool:
    """줄(행)에 흔한 이름이 적혀 있는가 — 명단의 번호를 다른 숫자와 따로 셀 때 (D-251)"""
    for w in _HANGUL_WORD.finditer(text):
        v = w.group()
        if len(v) > 2 and (known_name(v) and not _word_here(text, *w.span()) or v[-1] in "님씨" and known_name(v[:-1])):
            return True
    return False


# ------------------------------------------------------------------ 문장 속 이름 (D-61)
# "홍길동 주무관", "담당 홍길동", "홍길동님"처럼 표지어("성명:")나 표 열 제목 없이 문장에 쓴 이름.
# 성씨 목록이 넓어(126개) 흔한 낱말도 성씨로 시작하므로 '의심'으로 두고, 같은 줄에 연락처가 있거나
# 앞뒤 모두 직위·역할어가 있을 때만 '가능성 높음'으로 올린다. 오탐 측정: tools/name_rule_check.py
PERSON_TITLES = ("주무관", "사무관", "서기관", "부이사관", "이사관", "연구관", "연구사", "행정관", "조사관", "감사관", "전문관",
                 "주사보", "주사", "과장", "팀장", "국장", "실장", "부장", "차장", "대리", "주임", "사원", "연구원", "선임연구원",
                 "책임연구원", "수석연구원", "전임연구원", "교수", "부교수", "조교수", "박사", "위원장", "부위원장", "원장",
                 "부원장", "단장", "센터장", "본부장", "소장", "대표이사", "이사장", "기자", "변호사", "노무사", "세무사",
                 "회계사", "법무사", "간호사", "선생님", "강사", "씨")
ROLE_BEFORE = ("담당", "작성자", "작성", "문의", "연구책임자", "책임자", "발표자", "보고자", "기안자", "검토자",
               "결재자", "승인자", "확인자", "수신자", "발신자", "참석자", "신청자", "제출자", "대리인", "강사")
_JOSA = r"(?:님)?(?:께서|에게|한테|께|은|는|이|가|을|를|의|과|와|도|으로|로|이며|이고|입니다|이다|만)?(?=[^가-힣]|$)"
# 직위어를 먼저 찾고(빠름) 그 바로 앞 낱말만 본다
SENT_TITLE = re.compile(r"(?<=[가-힣])[ \t]+(?P<kw>" + "|".join(sorted(map(re.escape, PERSON_TITLES), key=len, reverse=True)) + r")" + _JOSA)
_PREV_WORD = re.compile(r"(?<![가-힣])[가-힣]{3,4}$")
SENT_NIM = re.compile(r"(?<=[가-힣])님" + _JOSA[len("(?:님)?"):])
SENT_ROLE = re.compile(r"(?P<kw>" + "|".join(sorted(map(re.escape, ROLE_BEFORE), key=len, reverse=True)) +
                       r")(?:[ \t]*[:：][ \t]*|[ \t]+)(?P<word>[가-힣]{2,6})(?P<tail>[ \t]+(?:" +
                       "|".join(sorted(map(re.escape, PERSON_TITLES), key=len, reverse=True)) + r")" + _JOSA + r")?(?=[^가-힣]|$)")
# 편지·메일의 맺음말 (D-252): '박서연 드림', '총무과 박서연 올림', '박서연 배상'. '배상'·'씀'은 줄 끝일 때만 — '손해 배상 청구'·'글을 씀으로써'
_SIGN_WORDS = ("드림", "올림", "배상", "씀")
SENT_SIGN = re.compile(r"(?<=[가-힣])[ \t]+(?P<kw>(?:드림|올림)(?![가-힣])|(?:배상|씀)(?=[ \t.]*(?:\n|$)))")
# 이름 뒤 영문 직함 (D-131): '박서연 PM'·'한도윤PL'
EN_TITLES = ("PMO", "PM", "PL", "PO", "PD", "CEO", "CTO", "CFO", "COO", "CIO", "CISO", "CPO")
SENT_EN_TITLE = re.compile(r"(?<=[가-힣])[ \t]*(?P<kw>" + "|".join(sorted(EN_TITLES, key=len, reverse=True)) +
                           r")(?![A-Za-z])")
# 묶음 항목명·역할 표시 (D-131): '성명 · 전화 : (총괄)박서연', '성명/연락처: 한도윤', '성명: [총괄] 최지훈'
_ROLE_TAG = r"(?:[\(\[（［][가-힣A-Za-z ]{1,8}[\)\]）］][ \t]*)"
SENT_LABEL = re.compile(r"(?<![가-힣])(?P<kw>성명|이름|성함|담당자)(?P<more>(?:[ \t]*[·,/][ \t]*[가-힣A-Za-z]{1,6}){0,3})"
                        r"[ \t]*[:：][ \t]*(?P<tag>" + _ROLE_TAG + r")?(?P<val>[가-힣]{3,4})(?![가-힣])")
# 역할어·항목명 뒤에 이어 쓴 이름 (D-131): '작성 박서연 한도윤', '담당 박서연, 한도윤 및 최지훈'
_CHAIN_SEP = re.compile(r"[ \t]*[,，·/][ \t]*|[ \t]+(?:(?:및|와|과)[ \t]+)?")
_CHAIN_WORD = re.compile(r"[가-힣]{3,4}(?![가-힣])")
# 거름은 낱말만 찾음(앞 한글은 본 규칙이 봄) — 한글 글자 묶음으로 시작하면 모든 한글 위치를 시도해 약 9배 느림 (D-135)
_SENT_GATE2 = re.compile("|".join(sorted(EN_TITLES, key=len, reverse=True)) + "|성명|이름|성함|담당자")
_JOSA_WORDS = ("께서", "에게", "한테", "으로", "이며", "이고", "입니다", "이다", "께", "은", "는", "이", "가", "을", "를", "의",
               "과", "와", "도", "로", "만", "님")
SENT_GATE = re.compile("|".join(sorted(map(re.escape, PERSON_TITLES + ROLE_BEFORE + ("님",) + _SIGN_WORDS), key=len, reverse=True)))
# 성씨로 시작하지만 이름이 아닌 흔한 낱말 (문장 규칙에만 적용; 측정으로 보탬)
SENT_STOP = NAME_STOP | {
    "공무원", "연구원", "관리자", "사용자", "담당자", "책임자", "신청자", "부서장", "기관장", "작성자", "실무자", "대상자", "이용자",
    "고객", "가장", "전체", "전부", "모든", "모두", "각각", "해당", "다른", "같은", "이번", "지난", "다음", "향후", "기존", "신규",
    "우리", "저희", "본인", "상기", "하기", "위의", "아래", "이상", "이하", "이전", "이후", "현재", "최근", "당시", "당일", "금일",
    "사항", "방법", "내용", "결과", "자료", "문서", "파일", "양식", "서식", "업무", "부서", "기관", "회사", "센터", "본부", "사무",
    "인사", "총무", "홍보", "감사", "예산", "회계", "법무", "기술", "개발", "연구", "교육", "행정", "민원", "시설", "안전", "보안",
    "정보", "전산", "통계", "경영", "재무", "구매", "계약", "영업", "마케팅", "고객지원", "기획조정", "정보화", "디지털", "인공지능",
    "시장", "국회", "정부", "부처", "공공", "민간", "외부", "내부", "현장", "본사", "지사", "지점", "학교", "병원", "대학",
    "공동", "주관", "주무", "소관", "관계", "관련", "유관", "상위", "하위", "선임", "후임", "전임", "신임", "명예", "객원", "초빙",
    "수석", "책임", "선임", "전문", "일반", "임시", "기간제", "정규", "계약직", "파견", "외국", "한국", "국내", "해외", "세계",
    "사업", "과제", "회의", "보고", "보고서", "검토", "확인", "결재", "승인", "요청", "제출", "작성", "수정", "배포", "공지",
    "문의", "연락", "전화", "메일", "번호", "주소", "부탁", "감사합니다", "안녕", "고맙", "수고", "축하", "환영", "소개",
    "모집", "채용", "선발", "임명", "위촉", "발령", "승진", "전보", "퇴직", "휴직", "복직", "신청", "접수", "처리", "완료",
    "방문", "참석", "참여", "출장", "회신", "답변", "질문", "의견", "검사", "점검", "조사", "분석", "평가", "심사", "관리",
    "운영", "지원", "협력", "협조", "조정", "총괄", "기획", "전략", "정책", "제도", "법령", "규정", "지침", "기준", "원칙",
    "시스템", "프로그램", "서비스", "플랫폼", "데이터", "설정", "화면", "결정", "구현", "시험", "기록", "변경", "추가",
    "연구소", "위원회", "사무국", "사무처", "비서실", "대변인", "대표", "이사", "위원", "부장", "과장", "팀장", "국장", "실장",
    "원장", "단장", "소장", "사장", "회장", "의장", "총장", "학장", "교장", "장관", "차관", "청장", "시장님", "구청장", "군수",
    "도지사", "선생", "기자", "강사", "교수", "박사", "석사", "학사", "변호사", "의사", "간호사", "약사", "주임", "대리", "사원",
    "주사", "주무관", "사무관", "서기관", "연구관", "연구사", "행정관", "조사관", "감사관", "전문관", "어머", "아버", "할머",
    "할아버", "고객님", "회원", "회원님", "문화재", "최우수", "우수상", "최우선", "주민", "시민", "국민", "학생", "학부모", "보호자", "환자", "직원", "임원", "구성원",
    "동아리", "동주민", "시상식", "기동대", "경비대", "민수용", "군수용", "업무용", "교육용", "시험용", "보고용", "참고용", "소위원",
}


# 이름 끝으로는 드문 어미·명사형 끝 글자 ("하세요", "합니다", "알림" 등)
_SENT_END = ("들", "요", "다", "고", "며", "면", "게", "까", "데", "죠", "음", "함", "됨", "습", "니다",
             # '문의시'·'권익위'·'예매가'·'단기간' — 이름 목록의 두 글자 이름 8,000여 개에서 끝에 쓰이지 않는 글자('민시'만 예외) (D-252)
             "시", "위", "가", "각", "간", "류", "마", "바", "야")


# 세 글자 시 이름 중 이름 모양(성씨 + 흔한 이름 글자)과 겹치는 것 — 시설 목록의 기관 전화가 '같은 줄에 이름' 으로 남던 원인 (D-192)
_CITY_NAMES = frozenset((
    "수원시 성남시 안양시 부천시 광명시 평택시 안산시 고양시 과천시 구리시 남양주 오산시 시흥시 군포시 의왕시 하남시 용인시 파주시 이천시 "
    "안성시 김포시 화성시 광주시 양주시 포천시 여주시 춘천시 원주시 강릉시 동해시 태백시 속초시 삼척시 청주시 충주시 제천시 천안시 공주시 "
    "보령시 아산시 서산시 논산시 계룡시 당진시 전주시 군산시 익산시 정읍시 남원시 김제시 목포시 여수시 순천시 나주시 광양시 포항시 경주시 "
    "김천시 안동시 구미시 영주시 영천시 상주시 문경시 경산시 창원시 진주시 통영시 사천시 김해시 밀양시 거제시 양산시 제주시 이태원 노량진").split())


def _sent_name_ok(v: str) -> bool:
    """문장 속 이름: 성(1자) + 이름 2자, 또는 두 글자 성 + 이름 2자. 이름 두 글자가 모두 흔한 이름 글자이거나, 흔한 성 + 이름 목록의
    이름이어야 한다('김형준'·'박가을', D-246). 목록의 이름도 앞 두 글자가 보통 낱말이면(정상+화) 읽어 보고 고른 것(이미나·이상원)만.
    두 글자 이름(성+1자)은 흔한 낱말과 가를 수 없어 문장 속 규칙으로는 찾지 않는다."""
    if listed_name(v):
        return v in _NAME_ANYWAY or not _word_and_tail(v)
    if v in SENT_STOP or v in _CITY_NAMES or v.endswith(_SENT_END) or _KO_3_4.fullmatch(v) is None or plain_word(v) or _short_office(v):
        return False
    if len(v) == 4:
        sur, given = v[:2], v[2:]
        if given in _FIRM_TAIL or given in _NAME_HEADS or given in SENT_STOP or given in _NOT_NAME:      # '동방건설' — 이름 목록에 없는 보통 낱말 (D-252)
            return False
    else:
        sur, given = v[0], v[1:]
    if len(v) == 3 and v[:2] in COMMON2 and v[2] in NOUN_SUFFIX:   # 정보원·신청인·소비자·공정성 …
        return False
    return sur in SURNAMES and given[0] in GIVEN_SYL and given[1] in GIVEN_SYL


def sentence_names(text: str) -> list:
    """문장 속 이름 후보 → [(start, end, grade, evidence, masked)]."""
    if not SENT_GATE.search(text) and not _SENT_GATE2.search(text):
        return []
    found: dict = {}
    chain_from: list = []                    # 이어 쓴 이름을 찾을 시작점 [(끝 위치, 근거, 강함)]

    def add(s, e, v, ev, strong):
        old = found.get((s, e))
        if old:
            old[1].extend(x for x in ev if x not in old[1])
            old[2] = old[2] or strong
        else:
            found[(s, e)] = [v, list(ev), strong]

    for m in SENT_TITLE.finditer(text):
        lo = max(0, m.start() - 5)
        pw = _PREV_WORD.search(text, lo, m.start())
        if pw and (_sent_name_ok(pw.group()) or pw.group() in _WORD_NAMES):
            add(pw.start(), pw.end(), pw.group(), [f"뒤에 직위·호칭 '{m.group('kw')}'"], False)
    for m in SENT_NIM.finditer(text):
        pw = _PREV_WORD.search(text, max(0, m.start() - 4), m.start())
        if pw and (_sent_name_ok(pw.group()) or pw.group() in _WORD_NAMES):
            add(pw.start(), pw.end(), pw.group(), ["뒤에 호칭 '님'"], False)
    for m in SENT_SIGN.finditer(text) if any(k in text for k in _SIGN_WORDS) else ():       # 이름 목록에 있는 이름만 — '배송해 드림'·'제보자 드림' (D-252)
        pw = _PREV_WORD.search(text, max(0, m.start() - 5), m.start())
        if pw and known_name(pw.group()) and not (pw.group()[-1] == "해" and pw.group()[:2] in _NAME_HEADS):
            add(pw.start(), pw.end(), pw.group(), [f"뒤에 맺음말 '{m.group('kw')}'"], False)
    for m in SENT_ROLE.finditer(text):
        if m.start() and "가" <= text[m.start() - 1] <= "힣":     # 낱말 가운데(정보화담당관실 등)는 역할어가 아님
            continue
        w, tail = m.group("word"), m.group("tail")
        # 낱말 끝이 조사일 수 있음: '방법은'(방법+은)은 버리고 '정다은'은 이름으로. 조사를 뗀 형태가 흔한 낱말이면 버림.
        # '은'은 받침 뒤에만 오는 조사라 '정보은'은 '정보'+'은'이 아님 (D-246)
        if any(w.endswith(j) and w[:-len(j)] in SENT_STOP and (j != "은" or _has_final(w[-2])) for j in _JOSA_WORDS):
            continue
        stripped = [w[:-len(j)] for j in _JOSA_WORDS if w.endswith(j) and len(w) - len(j) >= 2]
        # 이름 끝 글자로 흔한 조사 모양은 '은'(다은·지은)뿐 — 그 밖의 조사로 끝나면 이름 목록에 있을 때(김영만·박가을)만 그대로, 아니면 조사를 뗀다
        opts = ([w] if not stripped or w.endswith("은") or listed_name(w) else []) + stripped
        # '담당 정상화 과장'처럼 앞뒤에 모두 표지가 있으면 앞 두 글자가 보통 낱말인 이름도 이름으로 (D-246)
        v = next((o for o in opts if _sent_name_ok(o) or tail and (listed_name(o) or o in _WORD_NAMES)), None)
        s0 = m.start("word")
        if not v or v == w and _word_here(text, s0, s0 + len(v)):      # '문의 방향은 다음과 같다' (D-252)
            continue
        # 뒤에 직위가 있으면 직위 근거는 위 규칙(SENT_TITLE)이 이미 적었으므로 역할어만 보태고 '가능성 높음'으로
        add(s0, s0 + len(v), v, [f"앞에 역할어 '{m.group('kw')}'"], bool(tail))
        if v == w:                            # 조사를 뗀 이름 뒤로는 잇지 않음
            chain_from.append((s0 + len(v), f"앞에 역할어 '{m.group('kw')}'", bool(tail)))
    for m in SENT_EN_TITLE.finditer(text):
        pw = _PREV_WORD.search(text, max(0, m.start() - 5), m.start())
        if pw and _sent_name_ok(pw.group()):
            add(pw.start(), pw.end(), pw.group(), [f"뒤에 직함 '{m.group('kw')}'"], False)
    for m in SENT_LABEL.finditer(text):
        if not (m.group("more") or m.group("tag")):
            continue                          # '성명: 박서연'은 원래 표지어 규칙이 찾음
        v = m.group("val")
        if _sent_name_ok(v):
            ev = [f"표지어 '{m.group('kw')}{m.group('more').strip()}'"]
            add(m.start("val"), m.end("val"), v, ev, True)
            chain_from.append((m.end("val"), ev[0], True))
    for pos, why, strong in chain_from:
        for _ in range(5):
            sep = _CHAIN_SEP.match(text, pos)
            if not sep or sep.end() == pos:
                break
            w = _CHAIN_WORD.match(text, sep.end())
            if not w or not _sent_name_ok(w.group()):
                break
            add(w.start(), w.end(), w.group(), [why, "앞 이름에 이어 씀"], strong)
            pos = w.end()
    out = []
    for (s, e), (v, ev, strong) in found.items():
        out.append((s, e, "likely" if strong else "suspect", ev + ["성씨 목록 일치", "문장 속 이름 (오탐일 수 있음)"], mask_name(v)))
    return out


# '파일이름:'·'서버이름:'처럼 사람이 아닌 대상 뒤에 붙은 '이름' 표지어는 제외 (D-132, NOT_PERSON_HEADER와 맞춤)
_NOT_PERSON_PREFIX = re.compile(
    r"(?:파일|폴더|기관|회사|업체|법인|단체|사업|과제|제품|상품|품목|항목|프로그램|시스템|서버|도메인|변수|필드|"
    r"시트|표|문서|양식|서식|부서|팀|학교|은행|지점|기업|브랜드|모델|장비|자산|계정|그룹|역할|권한|코드|"
    r"과목|강좌|행사|프로젝트|앱|사이트|메뉴|화면|테이블|컬럼|열|칼럼|태그|카테고리|분류|지역|도시|국가)\s*\Z"
)


_HANGUL_NEXT = re.compile(r"[ \t]*[가-힣]")
_DO_AUX = re.compile(r"[ \t]+(?:주(?!소|민|임|무|사)|드[리립려림]|달라|놓|두|보[세시내]|(?:야|서|도)(?![가-힣]))")      # '…해 주십시오'·'…해 드립니다'
# '이름이 유명한 곳'처럼 뒤에 꾸밈을 받는 말이 이어지는가. 다음 항목(전화·주소 …)이나 '입니다'·'씨'가 오면 앞말은 이름 (D-246)
_NEXT_WORD = re.compile(r"[ \t]+(?!입니|이고|이며|이에|예요|이라|라고|라는|이야|[씨님](?![가-힣])|전화|연락|번호|휴대|핸드|이메일|메일|주소|생년|생일|나이|성별"
                        r"|직업|직급|직위|소속|부서|사번|학번|회원|고객|주민)[가-힣]")
_NEXT_NOUN = re.compile(r"[ \t]+(?:곳|것|경우|때|점(?![가-힣])|데(?![가-힣])|사람|분(?![가-힣])|가게|회사|카페|식당|제품|상품|파일|문서|나라|마을|동네|거리"
                        r"|이름|낱말|단어|글자|숫자|영문|한글|한자|영어)")


def check_name(m, ctx):
    """'성명: 홍길동'(쌍점) → 성씨로 시작하는 이름 모양이면 인정(흔한 낱말은 뺌).
    '성명 홍길동'(띄어쓰기만) → 이름 글자까지 보는 엄격한 판정. '이름이나'처럼 붙어 있으면 조사·낱말로 보고
    세 글자 이상만 엄격하게 (사용자 제보 2026-12-01: 이름이나·성명 추천·이름 한다, D-71)."""
    kw = m.group("kw")
    if kw == "이름" and _NOT_PERSON_PREFIX.search(ctx.text[max(0, m.start("kw") - 8): m.start("kw")]) is not None:
        return None
    v = m.group("val")
    sep = ctx.text[m.end("kw"):m.start("val")]
    colon = any(c in sep for c in ":：=|")
    if kw in NAME_ROLE_MARKERS and not colon:
        return None                    # 역할어는 쌍점이 있을 때만 — '피해자 지원'·'환자 관리' (D-163)
    cop = m.group("cop")
    if kw == "저는":
        # '저는 ○○○입니다'는 서술어가 붙고 세 글자 이상 이름 모양일 때만 — '저는 학생입니다'·'저는 괜찮아요' (D-165)
        if not cop or cop in ("씨", "님") or len(v) < 3 or not near_name_ok(v) or not is_korean_name(v):
            return None
        return "likely", ["자기소개 '저는 … 입니다'", "성씨·이름 글자 일치"], mask_name(v)
    if v in NAME_STOP:
        return None
    if m.group("pt"):
        if not sep[len(m.group("pt")):].strip(" \t") and " " not in sep and "\t" not in sep:
            return None                # '이름이구나'·'이름은요' — 조사 뒤에 빈칸·쌍점 없이 붙은 글자는 이름이 아님
        colon = True                   # '이름은 김재형이에요'·'성함은 …' — 표지가 분명해 쌍점과 같게 (D-165)
    if v in NAME_STOP_ROLE:
        return None
    if colon:
        ok = is_korean_name(v)
        if ok and not cop and _did(v) and _DO_AUX.match(ctx.text, m.end()):
            ok = False                 # '성명: 기재해 주십시오' (D-246)
        if ok and m.group("pt") and not cop and not _TITLE_AFTER.match(ctx.text, m.end()) \
                and (_NEXT_WORD if kw == "이름" and m.group("pt") == "이" else _NEXT_NOUN).match(ctx.text, m.end()):
            # 조사 뒤에는 꾸미는 말이 흔함 — '이름이 이상한 파일'·'이름이 유명한 곳'·'이름이 하나인 경우' (D-246)
            ok = name_shaped(v) and (listed_name(v) or v[-1] not in "한인해라")
        why = "성씨 목록 일치"
    elif sep:                          # 띄어쓰기만: 두 글자는 낱말과 구분이 어려워 세 글자 이상만 ('이름 모양'·'성명 표지')
        ok = len(v) >= 3 and (near_name_ok(v) and not _word_here(ctx.text, *m.span("val"))        # '담당자 변동은 따로 알립니다' (D-252)
                              or (v in _WORD_NAMES or _did(v) and not _known_word(v)) and not _HANGUL_NEXT.match(ctx.text, m.end()))
        why = "성씨·이름 글자 일치"
    else:
        ok = len(v) >= 3 and near_name_ok(v)
        why = "성씨·이름 글자 일치"
    if not ok:
        return None
    return "likely", [f"표지어 '{kw}' 뒤", why], mask_name(v)


_MASK_CHARS = re.compile(r"[*●•xX#]+")
_HANGUL_ONLY = re.compile(r"[가-힣.,·]+")
_PW_STOP = frozenset((
    "true", "false", "null", "none", "undefined", "nil", "nan", "default", "empty",
    "required", "optional", "string", "boolean", "bool", "number", "integer", "text",
))


def check_password(m, ctx):
    v = m.group("val").strip("\"'`,;")
    if not v or _MASK_CHARS.fullmatch(v) is not None or _HANGUL_ONLY.fullmatch(v) is not None:
        return None
    low = v.lower()
    if low in _PW_STOP or low.startswith(("http://", "https://", "ftp://", "mailto:")):
        return None
    if v.startswith(("/", "./", "../", "~/", "${", "{{", "<")):
        return None
    return "likely", [f"표지어 '{m.group('kw')}' 뒤 값"], "****"


OTHER_ID_KW = ("건강보험증", "보험증번호", "학번", "사번", "회원번호", "고객번호", "환자번호")
_ISO_DATE = re.compile(r"(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])")


def check_other_id(m, ctx):
    v = m.group("val")
    if sum(c.isdigit() for c in v) < 4 or _ISO_DATE.fullmatch(v) is not None:
        return None
    return "likely", [f"문맥 키워드 '{m.group('kw')}'"], mask_keep(v, 2, 2)


_IP_FW_PREFIX = re.compile(r"(?:펌웨어|firmware|붙임|별첨|항목|section|sec\.|fig\.|figure|appendix)\s*[.:=#-]?\s*\Z")
_IP_VER_PREFIX = re.compile(
    r"(?:(?<![a-z])(?:v|ver|version|release|build|patch|rev)|버전|빌드|패치|배포판|"
    r"(?<![가-힣])(?:표|그림|도표|별표|제?\s*\d*\s*장|제?\s*\d*\s*절))\s*[.:=#-]?\s*\Z"
)


# IP 주소가 특정 사람과 연결되는 문맥 (D-143, 사용자 지시 2026-12-04: 탐지하되 개인과의 연결 가능성으로 구분)
_IP_PERSON = re.compile(r"(?<![a-z])(?:user(?:name|id)?|uid|login|account)(?![a-z])|사용자|접속자|계정|성명|이름|아이디|로그인|회원")
_IP_PRIVATE = (ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("172.16.0.0/12"), ipaddress.ip_network("192.168.0.0/16"))


def _ip_person_link(ctx, m) -> bool:
    win = ctx.text[max(0, m.start() - 60): m.end() + 40].lower()
    hdr = ctx.header(m.start()).lower()
    return bool(_IP_PERSON.search(win) or (hdr and _IP_PERSON.search(hdr)))


# 문서용 예시 대역(RFC 5737)과 널리 알려진 공용 DNS — 사람에게 배정되는 주소가 아님 (D-161 ⑥)
_IP_DOC = tuple(ipaddress.IPv4Network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))
_PUBLIC_DNS = {"8.8.8.8", "8.8.4.4", "1.1.1.1", "1.0.0.1", "9.9.9.9", "149.112.112.112", "208.67.222.222", "208.67.220.220",
               "168.126.63.1", "168.126.63.2", "164.124.101.2", "164.124.107.9", "210.220.163.82", "219.250.36.130"}


def check_ip(m, ctx):
    v = m.group(0)
    if ":" in v:
        if v.count(":") < 2:
            return None
        try:
            ipaddress.IPv6Address(v)
        except ValueError:
            return None
        if v in ("::", "::1") or (v.startswith("::") and v.count(":") <= 3 and not v.lower().startswith("::ffff:")):
            return None             # '::12:30'·'::1:2' — 구분 기호 뒤의 시각·비율. '::' 로 시작하는 실제 단말 주소는 없음 (D-209)
        groups = v.split(":")
        masked = ":".join(groups[:2]) + ":*:*"
        ev = ["IPv6 주소 형식"]
    else:
        if not v.isascii():
            return None     # 정규식 \d 는 태국·데바나가리 등 다른 문자권 숫자도 받음 — IP 가 아니고, 주소 변환이 오류를 내 파일 전체가 '열 수 없음'이 되던 결함 (2026-12-05)
        parts = v.split(".")
        if any(int(p) > 255 or (len(p) > 1 and p[0] == "0") for p in parts):
            return None
        first = int(parts[0])
        if first in (0, 127) or first >= 224:    # 루프백·멀티캐스트(224~239)·예약·서브넷 마스크(240~255) 제외 (D-132)
            return None
        before = ctx.text[max(0, m.start() - 16): m.start()].lower()
        if _IP_VER_PREFIX.search(before) is not None:
            return None
        if all(len(p) == 1 for p in parts) and not ctx.keyword("ip", ("IP", "접속", "아이피"), m.start(), m.end()):
            return None             # 3.1.2.4 — 네 마디 모두 한 자리면 목차·절 번호 (D-163, pii-guard-ko 보다 좁게 — 10.1.2.3 은 남김)
        if _IP_FW_PREFIX.search(before) or v.startswith("169.254."):
            return None             # 펌웨어·붙임·Section 번호, 링크 로컬 (D-163)
        net = re.match(r"/(\d{1,2})(?!\d)", ctx.text[m.end():m.end() + 4])
        if net and int(net.group(1)) < 32:
            host_bits = 32 - int(net.group(1))
            if int(ipaddress.IPv4Address(v)) & ((1 << host_bits) - 1) == 0:
                return None         # 10.20.30.0/24 — 망 주소(대역), 사람 단말이 아님 (D-163)
        if v in _PUBLIC_DNS or any(ipaddress.IPv4Address(v) in n for n in _IP_DOC):
            return _drop(ctx, "문서용 예시 IP 대역·공용 DNS 주소")      # 사람에게 배정되지 않는 주소 (D-161 ⑥)
        masked = f"{parts[0]}.{parts[1]}.*.*"
        ev = ["IPv4 주소 형식"]
    kw = ctx.keyword("ip", ("IP", "접속", "아이피"), m.start(), m.end())
    if kw:
        ev.append(kw)
    # 'IP'라고 적혀 있다는 것만으로는 사람과 이어지지 않는다 — 사용자·계정·성명 등이 함께 있을 때만 '가능성 높음'
    if _ip_person_link(ctx, m):
        ev.append("사용자·계정 등 사람과 연결되는 문맥")
        return "likely", ev, masked
    private = ":" not in v and any(ipaddress.IPv4Address(v) in n for n in _IP_PRIVATE)
    ev.append(("내부망 주소 — " if private else "") + "사람과 연결되는 문맥 없음")
    return "suspect", ev, masked


def check_mac(m, ctx):
    v = m.group(0)
    if len(v) == 14 and v[4] == ".":
        # 0a1b.2c3d.4e5f — 'MAC' 문맥이 있고 영문 16진 글자가 섞여 있을 때만 (숫자뿐이면 버전·번호) (D-163)
        if v.replace(".", "").isdigit() or len(set(v.lower().split("."))) == 1:
            return None
        if not ctx.keyword("mac", ("MAC", "맥 주소", "물리 주소", "물리주소"), m.start(), m.end()):
            return None
        p = v.lower().split(".")
        return "likely", ["MAC 주소 형식(점 구분)", "문맥 키워드 'MAC'"], f"{p[0]}.****.****"
    sep = v[2]
    p = v.upper().split(sep)
    if len(set(p)) == 1:
        return None
    return "likely", ["MAC 주소 형식"], sep.join(p[:3] + ["**"] * 3)


def check_geo(m, ctx):
    lat, lon = m.group("lat"), m.group("lon")
    ev = ["한반도 범위 위도·경도 좌표쌍"]
    kw = ctx.keyword("geo", ("위도", "경도", "좌표", "GPS", "lat", "lon"), m.start(), m.end())
    if kw:
        ev.append(kw)
    mk = lambda v: v[: v.index(".") + 2] + "***"
    return "suspect", ev, f"{mk(lat)}, {mk(lon)}"


def bizno_ok(d: str) -> bool:
    """사업자등록번호 10자리 검증번호."""
    if len(d) != 10:
        return False
    w = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    s = sum(int(a) * b for a, b in zip(d[:9], w)) + (int(d[8]) * 5) // 10
    return (10 - s % 10) % 10 == int(d[9])


def check_bizno(m, ctx):
    d = digits(m.group(0))
    if not bizno_ok(d):
        return None
    return "suspect", ["사업자등록번호 검증번호 일치"], f"{d[:3]}-{d[3:5]}-*****"


_CORP_CTX = _CORP_KW + ("법인",)


def check_corp(m, ctx):
    """법인등록번호 (D-150, 기본 꺼짐 — 사용자 결정 2026-12-04: A 제품 기본 패턴, 개인정보 아님 → 참고 항목).
    - 주민·외국인 검증식에도 맞는 개인 번호 모양은 가져가지 않는다(개인정보 우선 — 주민·외국인 탐지가 판정)
    - 하이픈 없는 13자리는 '법인' 문맥이 있을 때만(바코드 등 13자리 숫자 오탐 방지)
    - 검증식(별표 5) 맞음 → 문맥·법인 표기 있으면 '가능성 높음', 없으면 '의심'
    - 검증식 틀림 → '법인' 문맥이 있을 때만 '의심'(2024.11.29 이후 부여분은 검증번호 규칙이 다를 수 있음), 없으면 버림"""
    raw = m.group(0)
    d = digits(raw)
    if len(d) != 13 or len(set(d)) < 3:
        return None
    if d[6] in "12345678" and _birth_from_rrn(d) is not None:
        if d[6] in "1234" and rrn_checksum(d) and not _surely_corp(ctx, m, d):
            return None                         # 주민 검증식에 맞음 — 주민 탐지가 판정(법인 열이면 주민 '의심', D-146)
        if d[6] in "5678" and frn_checksum(d) and not _surely_corp(ctx, m, d):
            return None                         # 외국인 검증식에 맞음 — 외국인 탐지가 판정(법인 표지 가까우면 외국인 '의심', D-157)
    kw = ctx.keyword("corp", _CORP_CTX, m.start(), m.end(), before=25, after=0)
    org = bool(_ORG_MARK.search(ctx.text) or (ctx.near and _ORG_MARK.search(ctx.near)))
    hyphen = "-" in raw
    if not hyphen and not kw:
        return None
    if not kw and (_neg(ctx, m) or _lot_context(ctx, m)[0]):
        return None                             # 주문·바코드·로트 문맥의 같은 모양 번호 (BMT 로트 함정, D-150 보완)
    ok = corp_checksum(d)
    ev = []
    if ok:
        ev.append("법인등록번호 검증번호 일치")
        grade = "likely" if (kw or org) else "suspect"
    elif kw:
        ev.append("검증번호 불일치 — '법인' 문맥이라 남김(2024.11.29 이후 부여분일 수 있음)")
        grade = "suspect"
    else:
        return None
    if org and not kw:
        ev.append("같은 줄에 법인 표기")
    if kw:
        ev.append(kw)
    return grade, ev, f"{d[:6]}-*******"


HEALTH_KW = ("건강보험증", "건강보험", "보험증", "건보", "의료보험", "피보험자", "가입자번호")
_MOBILE_PREFIX = re.compile(r"01[016789]")


def check_health(m, ctx):
    """건강보험증번호 (D-150, 기본 꺼짐). 공개된 검증식이 없어 검증식을 지어내지 않고 '건강보험' 문맥(값 앞 25자·열 제목)이
    있을 때만 잡는다. 휴대전화 모양(01x)은 뺀다. 이 항목을 꺼 두어도 '건강보험증·보험증번호' 표지는 기타 식별번호가 잡는다."""
    raw = m.group(0)
    d = digits(raw)
    if len(d) != 11 or len(set(d)) < 3 or _MOBILE_PREFIX.match(d):
        return None
    kw = ctx.keyword("health", HEALTH_KW, m.start(), m.end(), before=25, after=0)
    if not kw:
        return None
    return "likely", ["11자리 번호 + 건강보험 문맥", "공개된 검증식 없음 — 문맥으로만 판정", kw], d[:2] + "*" * 9


# ------------------------------------------------------------------ 항목 표 (3.2) — rank가 작을수록 우선
def _kwpat(words):
    return "|".join(sorted(map(re.escape, words), key=len, reverse=True))


TYPES: list[TypeDef] = [
    TypeDef("rrn", "주민등록번호", "A", 1, ("주민", "등록번호"),
            re.compile(D1 + r"\d{5}\s?[-.]?\s?[0-49]\d{6}" + NA), _id13(False)),      # 점 구분은 표지 필수 (D-164)
    TypeDef("frn", "외국인등록번호", "A", 2, ("외국인",),
            re.compile(D1 + r"\d{5}\s?[-.]?\s?[5-8]\d{6}" + NA), _id13(True)),
    TypeDef("card", "신용카드번호", "B", 3, ("카드",),
            re.compile(r"(?<!\d[-.])" + D1 + r"\d{3}(?:([-\s.])\d{4}\1\d{4}\1\d{1,7}|[-\s]\d{6}[-\s]\d{5}|\d{9,15}|(?:(?:\s?[-.]\s?|\s{1,2})\d{4}){3})" + NA + r"(?![-.]\d)"),   # 섞인 구분자·두 칸·' - ' (D-163). 붙임표·점으로 이어진 번호의 중간에서 시작·끝나지 않음 — '010-6451-2498 5409-8534-…'를 이어 붙인 가짜 카드 (D-173)
            check_card),
    TypeDef("driver", "운전면허번호", "A", 4, ("면허",),
            re.compile(NB + r"(?:(?P<rname>" + REGION_RE + r")\s?|(?P<rcode>\d{2})[-\s.]?)\d{2}[-\s.]?\d{6}[-\s.]?\d{2}" + NA),      # 점 구분은 표지·지역명 필요 (D-164)
            check_driver),
    TypeDef("passport", "여권번호", "A", 5, ("여권",),
            re.compile(NB + r"(?:[A-Za-z]\d{8}|[MSRGDOmsrgdo]\d{3}[A-Za-z]\d{4}|[A-Za-z]{2}\d{7})" + NA), check_passport),   # 소문자는 문맥 필수 (D-163)
    TypeDef("mobile", "휴대전화번호", "C", 6, ("휴대",),
            re.compile(r"(?<![0-9A-Za-z+])(?:\+82[-\s]?(?:\(0\))?1[016789]|01[016789]|\(01[016789]\)\s?|(?<![-.])(?:(?:00)?82|\((?:00)?82\))[-.\s]?0?10(?=[-.\s]?[2-9]))(?:\s?[-.]\s?|\s)?\d{3,4}(?:\s?[-.]\s?|\s)?\d{4}" + NA),   # 붙임표 앞뒤 빈칸 (D-163)
            check_mobile),
    TypeDef("tel", "일반전화번호", "C", 7, ("전화",),
            re.compile(r"(?:" + NB + r"\(?0|(?<![0-9A-Za-z+])\+82[-\s]?(?:\(0\))?)(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]|70)\)?(?:\s?[-.]\s?|\s|\)\s?)\d{3,4}(?:\s?[-.]\s?|\s)\d{4}" + NA
                       + r"|" + NB + r"0(?:2[2-9]\d{6,7}|(?:3[1-3]|4[1-4]|5[1-5]|6[1-4]|70)[2-9]\d{6,7})" + NA),   # 붙임표 앞뒤 빈칸 (D-163), 구분자 없음은 표지 필수 (D-164)
            check_tel),
    TypeDef("account", "계좌번호", "B", 8, ACCOUNT_KW,
            re.compile(D1 + r"(?:\d{1,5}(?:-\d{2,7}){1,3}|\d{1,5}(?: \d{2,7}){2,3}|\d{1,5}(?:\.\d{1,7}){2,3}|\d{9,13})" + NA), check_account),   # 점 구분 (D-164)
    TypeDef("email", "이메일", "C", 9, ("메일",),
            re.compile(r"(?<![A-Za-z0-9_.%+\-*])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9_])"), check_email,   # 앞뒤 한글 허용(조사·표지에 붙어 씀) D-163
            needs_digit=False),
    TypeDef("birth", "생년월일", "C", 10, BIRTH_KW,
            re.compile(NB + r"(?:(?:19|20)\d{2}\s?[.\-/]\s?\d{1,2}\s?[.\-/]\s?\d{1,2}\.?|(?:19|20)?\d{2}\s?년\s?\d{1,2}\s?월\s?\d{1,2}\s?일"
                       r"|\d{2}([.\-])\d{2}\1\d{2}|(?:19|20)\d{6}|\d{6})" + NA),     # 두 자리 연도·8자리·띄어 쓴 년월일 (D-163)
            check_birth),
    TypeDef("vehicle", "차량번호", "C", 11, ("차량",),
            re.compile(r"(?<![0-9A-Za-z-])\d{2,3}\s?[" + VEHICLE_CHARS + r"]\s?\d{4}(?![0-9])"),
            check_vehicle),
    TypeDef("address", "주소", "C", 12, ("주소",),
            # 시·도 없는 주소는 '주소·배송지' 표지가 있을 때만, 세종은 시·군·구 단계 없이도 (check_address, D-163)
            re.compile(r"(?P<head>(?:(?P<sido>" + SIDO + r")\s+)?(?:(?P<sgg>[가-힣]{1,6}(?:시|군|구))\s+)?(?:[가-힣]{1,6}(?:구|읍|면)\s+)?)"
                       r"(?:(?P<road>[가-힣0-9]{1,12}(?:로|길))\s*\d+(?:-\d+)?|(?P<jibun>[가-힣0-9]{1,8}(?:동|리|가))\s+(?:산\s?)?\d+(?:-\d+)?(?:번지)?)"),
            check_address, needs_digit=True),
    TypeDef("name", "성명", "C", 13, NAME_MARKERS,
            # 이름 자리가 다른 표지어로 시작하면 건너뜀 — '신청인 성명: 박서연'에서 '신청인'이 '성명'을 먹지 않게 (D-134)
            # 표지 꾸밈: '성명(한글)', '[성명]', '**성명**', 구분 '=' '|' (D-163). 띄어 쓴 '성 명'은 join_labels 가 붙여 둠 (D-252)
            # 자기소개형: '이름은 김재형이에요', '제 이름이 박지훈입니다', '저는 김완수입니다' (D-165, KDPII)
            re.compile(r"(?P<kw>" + _kwpat(NAME_MARKERS + NAME_ROLE_MARKERS) + r"|(?<![가-힣])저는)(?:\((?:한글|국문|실명)\))?[\]】*]{0,2}"
                       r"(?P<pt>(?<=이름|성함)(?:은|는|이))?[ \t]*[:：=|]?[ \t]*(?!" + _kwpat(NAME_MARKERS + NAME_ROLE_MARKERS) +
                       r")(?P<val>[가-힣]{2,4}?)(?P<cop>이에요|예요|입니다|이고|이며|이라고|라고|이야|이요|이래요|래요|씨|님)?(?![가-힣])"),
            check_name, needs_digit=False, group="val"),
    TypeDef("password", "비밀번호", "B", 14, ("비밀번호",),
            # '초기비밀번호'·'DB_PASSWORD'처럼 앞에 붙은 글자는 허용, 짧은 'pwd'·'PW'만 영문·숫자 낱말 가운데를 뺌 (D-133).
            # 'reset_password = false'·'mypwd = /app/v1' 같은 코드 값은 check_password 의 값 거르기가 막음 (D-132)
            re.compile(r"(?P<kw>비밀번호|패스워드|(?i:password|passwd)|(?<![A-Za-z0-9])(?i:pwd)|(?<![A-Za-z0-9])PW)"
                       r"\s*[:=]\s*(?P<val>\S{4,})"),
            check_password, needs_digit=False, group="val"),
    TypeDef("other_id", "기타 식별번호", "C", 15, OTHER_ID_KW,
            re.compile(r"(?P<kw>" + _kwpat(OTHER_ID_KW) + r")(?:번호)?\s*[:：]?\s*(?P<val>(?<![A-Za-z0-9-])[A-Za-z0-9-]{6,14})(?![A-Za-z0-9-])"),
            check_other_id, group="val"),
    TypeDef("ip", "IP 주소", "D", 16, ("IP",),
            re.compile(r"(?<![A-Za-z0-9_.])(?:\d{1,3}\.){3}\d{1,3}(?![A-Za-z0-9_]|\.\d)"),     # 앞뒤 한글 허용 D-163
            check_ip),
    TypeDef("mac", "MAC 주소", "D", 17, ("MAC",),
            re.compile(r"(?<![0-9A-Fa-f:-])[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])"
                       r"|(?<![0-9A-Fa-f.])[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}(?![0-9A-Fa-f.])"),   # 시스코 점 형식 (D-163)
            check_mac),
    TypeDef("geo", "위도·경도", "E", 18, ("위도",),
            re.compile(r"(?<![\d.])(?P<lat>3[3-9]\.\d{4,})(?![\d.])\D{1,12}?(?<![\d.])(?P<lon>1(?:2[4-9]|3[0-2])\.\d{4,})(?![\d.])"),
            check_geo),
    TypeDef("bizno", "사업자등록번호", "X", 19, ("사업자",),
            re.compile(D1 + r"\d{2}-\d{2}-\d{5}" + NA), check_bizno),
    # 법인등록번호·건강보험증번호 (D-150, 기본 꺼짐)
    TypeDef("corp", "법인등록번호", "X", 20, ("법인",),
            re.compile(r"(?<![\d-])\d{6}-?\d{7}(?![\d-])"), check_corp),
    TypeDef("health", "건강보험증번호", "C", 14.5, HEALTH_KW,
            re.compile(r"(?<![\d-])\d(?:-?\d){10}(?![\d-])"), check_health),
]
TYPE_MAP = {t.id: t for t in TYPES}
IPV6 = re.compile(r"(?<![A-Za-z0-9_:.])(?=[0-9A-Fa-f:]*::?[0-9A-Fa-f])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![A-Za-z0-9_:])")
_GEO = re.compile(r"3[3-9]\.\d{4}")
TYPE_NAMES = {t.id: t.name for t in TYPES}
TYPE_NAMES["masked"] = "부분 마스킹된 값"

_NAME_BEFORE = re.compile(r"(?<![가-힣])(?P<n>[가-힣]{2,4})[ \t]*[,(|/·:]?[ \t]*$")
_NAME_AFTER = re.compile(r"[ \t]*[,)|/·]?[ \t]*(?P<n>[가-힣]{2,4})(?![가-힣])")

# 줄이 바뀌며 끊긴 주민번호의 앞·뒤 조각, 앞 7자리만 적은 값 (D-197)
_RRN_HEAD = re.compile(r"(?<![0-9A-Za-z-])(\d{6})\s?(-?)\s*$", re.A)
_RRN_HEAD_BAD = re.compile(r"[._=?&%#]$|[0-9A-Za-z]/$|(?:https?://|www\.)\S*$", re.I | re.A)      # 웹 주소·파일 이름·소수점 뒤 (D-199)
_RRN_TAIL = re.compile(r"\s*(-?)\s?([1-8]\d{6})(?![0-9A-Za-z-])", re.A)
_RRN_FRONT7 = re.compile(r"(?<![0-9A-Za-z-])(\d{6})-([1-8])(?![0-9A-Za-z*●○•-]|\s?(?:호|번|차|권|판|항|조|개|건|명|부))", re.A)
_FRONT7_LABEL = re.compile(r"(?:주민(?:등록)?\s?번호|외국인등록번호)(?:\s?\(?앞\s?[67일칠]\s?자리)?[^0-9\n]{0,15}$")

_FRONT7_HDR = re.compile(r"주민|생년|생일|출생|인적|성별|birth|brth|jumin|ssn", re.I)


def _rrn_front7(text: str, header_at) -> list:
    """'홍길동(850315-1)'·'주민번호 앞 7자리: 850315-1' — 생년월일·성별이 드러나므로 생년월일 '의심' (D-197).
    문서·관리번호 '240315-1'과 헷갈리지 않게 바로 옆에 이름이 있거나 주민번호 표지가 있고, 100세 미만일 때만 — 올해·지난해 문서번호는 1900년대생으로 읽혀 빠짐."""
    out = []
    for m in _RRN_FRONT7.finditer(text):
        s, e = m.span()
        birth = _birth_from_rrn(m.group(1) + m.group(2))
        if birth is None or date.today().year - birth.year >= 100:
            continue
        head = text[max(0, s - 40): s]
        hdr = header_at(s) or ""
        if _has_corp_label(head) or _has_corp_label(hdr):
            continue
        if _FRONT7_LABEL.search(head) or "주민" in hdr:
            why = "주민번호 표지"
        else:
            b = _NAME_BEFORE.search(text, max(0, s - 12), s)
            if not (b and len(b.group("n")) >= 3 and near_name_ok(b.group("n"))):
                continue
            if hdr and "\t" in text[b.end("n"): s] and not _FRONT7_HDR.search(hdr):     # 표의 옆 칸 이름 — '관리번호'·'번호' 열의 값 (D-199)
                continue
            why = "바로 앞에 이름"
        out.append((GRADE_ORDER["suspect"], -TYPE_MAP["birth"].rank, -(e - s), "birth", s, e, "suspect",
                    ["주민등록번호 앞 7자리 모양(생년월일·성별)", why], m.group(1)[:2] + "****-" + m.group(2)))
    return out


# 이미 가려진 값 (2.6)
MASKED_PATTERNS = [
    re.compile(NB + r"\d{6}\s?-\s?[0-9*]\*{5,6}" + r"(?![0-9A-Za-z*])"),
    re.compile(r"(?<![0-9A-Za-z*])\*{6}\s?-\s?\*{7}(?![0-9A-Za-z*])"),
    re.compile(NB + r"0\d{1,2}-(?=[\d*]*\*)[\d*]{3,4}-[\d*]{4}(?![0-9A-Za-z*])"),
    re.compile(NB + r"\d{4}-(?=[\d*-]*\*)[\d*]{4}-[\d*]{4}-[\d*]{4}(?![0-9A-Za-z*])"),
    re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]*\*{2,}[A-Za-z0-9._%+-]*@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
]


def masked_rrn_kind(raw: str, text: str = "", start: int = 0):
    """가린 주민·외국인등록번호('790908-1******')의 남은 앞자리 검증 (사용자 지시 2026-12-01, D-82).
    월 01~12·그 달에 있는 날(성별 숫자로 세기를 알면 윤년까지)·미래 날짜 아님·성별 1~4(내국인)·5~8(외국인).
    9·0(1800년대 출생)·법인 문맥은 아님. 맞으면 'national'·'foreign'·'unknown'(성별까지 가림), 아니면 None."""
    d = re.sub(r"\D", "", raw.split("-")[0])
    tail = raw.split("-", 1)[1].strip() if "-" in raw else ""
    if len(d) != 6 or not tail:
        return None
    if _has_corp_label(text[max(0, start - 20):start]):
        return None
    yy, mm, dd = int(d[:2]), int(d[2:4]), int(d[4:6])
    g = tail[0]

    def ok(century):
        try:
            b = date(century + yy, mm, dd)
        except ValueError:
            return False
        return b <= date.today()
    if g.isdigit():
        if g in "90":
            return None
        if not ok(1900 if g in "1256" else 2000):
            return None
        return "foreign" if g in "5678" else "national"
    return "unknown" if (ok(1900) or ok(2000)) else None


def catalog() -> list[dict]:
    from .settings import DEFAULT_OFF
    return [{"id": t.id, "name": t.name, "category": t.category, "category_name": CATEGORIES[t.category]["name"],
             "default_on": t.id not in DEFAULT_OFF, "rank": t.rank} for t in TYPES]


# ------------------------------------------------------------------ 표 열 제목 기반 검출 (성명·비밀번호·기타 식별번호)
NAME_HEADER = re.compile(r"성명|이름|고객명|성함|신청인|보호자|예금주|수령인|담당자|환자명|대표자|수취인|받는\s?분|민원인|피의자|피해자|신고자|신고인|청구인|"
                         r"참고인|발신인|customer_?name|full_?name|person_?name|수취인명|담당자명", re.I)     # 역할·영문 열 제목 (D-163)
# 역할 이름으로 끝나는 열과 줄임 영문 열 — '강사료'·'참석자 수'·'교육생 소속'은 아님 (D-197, 수행사 원본의 '강사명' 열 놓침)
_ROLE_NAME_HDR = re.compile(r"(?:강사|교육생|수강생|참석자|참가자|참여자|수료생|수료자|심사위원|평가위원|심의위원|자문위원|위원|위원장|주문자)"     # 주문자: D-215
                            r"\s*(?:명|이름)?\s*(?:\d{1,2}|\((?:성명|이름|명|한글|국문|영문|실명|정|부|주|대표|\d{1,2})\))?$"     # '교육생(지역)'·'강사(소속)'은 아님 (D-199)
                            r"|(?<![a-z])(?<!db_)(?<!sys_)(?<!file_)(?<!table_)(?<!schema_)(?<!window_)(?<!device_)(?<!task_)(?:emp|empl|employee|user|cust|cstmr|rprsv|rprsntv|ceo|mber|mbr|member|stdnt|student|tchr|teacher|instr|instrctr"
                            r"|instructor|chrgr|mngr|manager|owner|wrter|writer|ptnt|patient|applcnt|applicant|psn|prsn)[ _-]?(?:nm|name)(?![a-z_])", re.I)
# 같은 표에 이런 열이 있을 때만 'name' 열을 사람 이름으로 봄 — 'name,price' 같은 품목표는 아님 (D-199)
_PERSON_COLS = re.compile(r"메일|연락처|전화|휴대|핸드폰|주소|생년|생일|나이|연령|성별|직위|직급|직책|부서|소속|주민|회원|고객|사번|학번"
                          r"|(?<![a-z])(?:e[_-]?mail|phone|mobile|addr|birth|gender|user|member|employee|dept|position|jumin"
                          r"|(?:tel|hp|dob|age|sex|ssn|emp)(?:[_-]?(?:no|num))?(?![a-z]))", re.I)
_BARE_NAME_HDR = re.compile(r"\s*name\s*", re.I)      # 사람 이름인지 물건·장소 이름인지 알 수 없는 열 → 엄격한 이름 모양만 '의심'
# 강사·위원은 표의 연락처 주인이 아닌 경우가 많음 (강좌 목록의 '강사명' + 기관 문의 전화)
_OTHER_ROLE_HDR = re.compile(r"강사|위원|instr|tchr|teacher", re.I)
# 강좌 표에서 '강사 전화번호'처럼 주인이 분명한 전화 열, '문의전화'·'기관 연락처'처럼 공용 번호가 분명한 전화 열 (D-199)
_ROLE_TEL_HDR = re.compile(r"(?:강사|위원)(?!실|회|료)|instr|tchr|teacher|본인|개인|자택", re.I)
_SHARED_TEL_HDR = re.compile(r"문의|대표|접수|안내|기관|시설|센터|장소|부서|학교|기업|업체")
# 강좌·행사 목록에만 있는 열 — '소속기관'·'담당과목'·'부서'는 강사·위원 명부에도 있어 넣지 않음 (D-199)
_COURSE_HDR = re.compile(r"(?<!담당)(?<!담당 )(?<!소속)(?:강좌|강의(?!\s?(?:분야|과목|경력))|과정|프로그램|강습|행사|수강료|모집"
                         r"|교육\s?(?:명|시간|장소|기간|대상|일정))")
# '파일 이름'·'기관 이름'처럼 사람이 아닌 것의 이름 열은 성명 열로 보지 않음 (D-72)
NOT_PERSON_HEADER = re.compile(r"(파일|폴더|기관|회사|업체|법인|단체|사업|과제|제품|상품|품목|항목|프로그램|시스템|서버|도메인|변수|필드|"
                               r"시트|표|문서|양식|서식|부서|팀|학교|은행|지점|기업|브랜드|모델|장비|자산|계정|그룹|역할|권한|코드|"
                               r"과목|강좌|행사|프로젝트|앱|사이트|메뉴|화면|테이블|컬럼|열|칼럼|태그|카테고리|분류|지역|도시|국가)\s*(명|이름)")
PASSWORD_HEADER = re.compile(r"비밀번호|패스워드|password|passwd|pwd|^\s*PW\s*$", re.I)
# '비밀번호 찾기'·'비밀번호 변경 방법'처럼 설명·기능을 적는 열은 비밀번호 열이 아님 (D-129)
NOT_PASSWORD_HEADER = re.compile(r"찾기|분실|변경|재설정|설정|수정|초기화|방법|안내|절차|정책|규칙|설명|여부|주기|기한|화면|페이지|"
                                 r"기능|메뉴|버튼|단추|입력란|오류|실패|만료|조건|항목", re.I)
# 비밀번호처럼 생긴 값: 띄어쓰기 없음, 4~64글자, 한글만으로 된 말('없음'·'미설정')이 아님 (D-129)
_PW_CELL = re.compile(r"\S{4,64}")
_MASK_DOTS = re.compile(r"[*●•]+")
_OTHER_ID_CELL = re.compile(r"[A-Za-z0-9-]{6,14}")
OTHER_ID_HEADER = re.compile("|".join(OTHER_ID_KW))
# '시군구이름'·'정류장이름'처럼 곳의 이름 열 — '고양시'·'남양주'를 사람 이름으로 봤음 (D-194). '시설이름 및 담당자명'처럼 사람 낱말이 함께 있으면 그대로
_PLACE_HEADER = re.compile(r"(?:시도|시군구|시군|구군|자치구|읍면동|읍면|행정동|법정동|행정구역|관할구역|정류장|정류소|노선|도로|시설|장소|건물|공원|"
                           r"(?<!복)지사|하천|항만|(?:지하철|전철|철도)\s*역)\s*이름$|^(?:시|군|구|동|읍|면|리|산|강|역)\s*이름$")
_PERSON_IN_HEADER = re.compile(r"성명|담당자|대표자|보호자|신청인|고객|예금주|수령인|환자|복지사|상담사|교사|강사|관리자|작성자|소유자|회원|직원|학생")


def text_hdr(cells, pos: int) -> str:
    """pos 가 든 칸의 열 제목."""
    return next((c[-1] for c in cells if c[0] <= pos < c[1]), "") or ""


def _place_name_hdr(hdr: str) -> bool:
    return _PLACE_HEADER.search(hdr.strip()) is not None and _PERSON_IN_HEADER.search(hdr) is None


@functools.lru_cache(maxsize=4096)
def _tight_hdr(hdr: str) -> str:
    """열 제목 '성    명'·'이 름' → '성명'·'이름' (D-252)"""
    return join_labels(hdr).strip()


# 열 제목이 곳·노선·물건을 가리키는 칸('동명'·'행정동'·'지역'·'노선명') — 그 칸의 '구로동'·'서대문'은 사람이 아님 (D-252)
_PLACE_COL = re.compile(r"(?:시도|시군구|시군|구군|자치구|읍면동|읍면|행정동|법정동|행정구역|관할구역|관할지역|권역|지역|구역|동|역|노선|정류장|정류소|건물|지점|지사|장소|위치"
                        r"|소재지|하천|품목|품|상품|제품|메뉴|브랜드)(?:명|명칭|이름)?")


@functools.lru_cache(maxsize=4096)
def _place_col(hdr: str) -> bool:
    return _PLACE_COL.fullmatch(re.sub(r"[\s·/]", "", hdr)) is not None


_VACANT = frozenset(("공석", "공석중"))      # 자리가 빈 칸 — 성씨 '공'으로 보이던 것 (D-202)
_HDR_KIND: dict[str, str] = {}


def _header_kind(hdr: str) -> str:
    """열 제목 종류 캐시(D-132): 같은 열 제목이 수십만 행 이어질 때 정규식 3개를 매 칸마다 돌리지 않는다."""
    kind = _HDR_KIND.get(hdr)
    if kind is None:
        key, hdr = hdr, _tight_hdr(hdr)
        if ((NAME_HEADER.search(hdr) or _ROLE_NAME_HDR.search(hdr.strip())) and not NOT_PERSON_HEADER.search(hdr)
                and not _place_name_hdr(hdr)):
            kind = "name"
        elif _HEAD_HDR.fullmatch(hdr.strip()):
            kind = "head"
        elif _BARE_NAME_HDR.fullmatch(hdr):
            kind = "name?"
        elif PASSWORD_HEADER.search(hdr) and not NOT_PASSWORD_HEADER.search(hdr):
            kind = "password"
        elif OTHER_ID_HEADER.search(hdr):
            kind = "other_id"
        else:
            kind = ""
        if len(_HDR_KIND) > 4096:
            _HDR_KIND.clear()
        _HDR_KIND[key] = kind
    return kind


def _password_cell_val(val: str) -> bool:
    if _PW_CELL.fullmatch(val) is None or _MASK_DOTS.fullmatch(val) is not None:
        return False
    return _HANGUL_ONLY.fullmatch(val) is None


def _password_cell(hdr: str, val: str) -> bool:
    return _header_kind(hdr) == "password" and _password_cell_val(val)


def header_cells(text: str, cells) -> list:
    """cells: [(start, end, header)] 또는 [(start, end, suffix, header)] → 열 제목으로 판단하는 추가 후보"""
    out = []
    for cell in cells:
        hdr = cell[-1]
        if not hdr:
            continue
        kind = _header_kind(hdr)
        if not kind:
            continue
        s, e = cell[0], cell[1]
        raw_cell = text[s:e]
        val = raw_cell.strip()
        if not val:
            continue
        vs = s + (0 if len(val) == len(raw_cell) else raw_cell.index(val))
        # 시설장 열(D-202)은 '원장'(장부)처럼 다른 뜻일 수 있어 두 글자는 더 엄격한 이름 모양만
        if (kind == "name" and is_korean_name(val) or kind == "head" and (is_korean_name(val) if len(val) > 2 else near_name_ok(val))) \
                and val not in _CITY_NAMES and val not in _VACANT:
            out.append(("name", vs, vs + len(val), "likely", [f"열 제목 '{hdr}'", "칸 전체가 이름", "성씨 목록 일치"],
                        mask_name(val)))
        elif kind == "name?" and len(val) >= 3 and near_name_ok(val) and not _dong_name(val) and any(
                c[-1] and _PERSON_COLS.search(c[-1]) for c in cells):
            out.append(("name", vs, vs + len(val), "suspect", [f"열 제목 '{hdr}'", "칸 전체가 이름 모양 — 사람 이름 열인지 확인 필요"],
                        mask_name(val)))
        elif kind == "password" and _password_cell_val(val):
            out.append(("password", vs, vs + len(val), "likely", [f"열 제목 '{hdr}'"], "****"))
        elif (kind == "other_id" and _OTHER_ID_CELL.fullmatch(val) is not None
              and sum(c.isdigit() for c in val) >= 4 and _ISO_DATE.fullmatch(val) is None):
            out.append(("other_id", vs, vs + len(val), "likely", [f"열 제목 '{hdr}'"], mask_keep(val, 2, 2)))
    return out


# ------------------------------------------------------------------ 휴대전화 바로 옆 이름·쉼표로 이은 이름 명단 (D-214)
# '박서연 010-…'·'010-… 박서연'·'참석: 박서연, 한도윤, 최지훈'은 표지어도 직위도 없어 이름을 놓쳤다. 이름 모양(세·네 글자)만 보고
# 판단하므로 늘 '의심'이고, 다른 항목의 연결 판단(전화·주소 등)에는 쓰지 않는다.
_ROSTER_SEP = r"[ \t]*[,，、·/][ \t]*"
_NAME_BY_TEL = re.compile(r"(?<![가-힣])(?P<n>[가-힣]{3,4})(?:[ \t]?[씨님])?[ \t]*[(\[:：,/|·\-]?[ \t]*"
                          r"(?:(?:HP|H\.P\.?|M|T|휴대폰|휴대전화(?:번호)?|핸드폰|연락처|전화(?:번호)?)[ \t]*[.:：)]?[ \t]*)?\(?$", re.I)
_TEL_BY_NAME = re.compile(r"[ \t]*[)\],/|·\-]?[ \t]*\(?(?P<n>[가-힣]{3,4})(?:[ \t]?[씨님])?(?![가-힣])")
_ROSTER = re.compile(r"(?<![가-힣])[가-힣]{3,4}(?:" + _ROSTER_SEP + r"[가-힣]{3,4}(?![가-힣])){2,}")
_ROSTER_WORD = re.compile(r"[가-힣]{3,4}")
# 이름 글자로만 된 다른 낱말 — 지명·시설·물건·비고 낱말과 법령·정책 문서의 낱말 (D-215)
_ADJ_STOP = frozenset(_load_words("shape_stop_ko.txt"))
_ADJ_END = ("동", "대", "류", "역", "군", "구", "강", "도")
_ADJ_BAD_HDR = re.compile(r"상호|업체|업소|기관|회사|법인|기업|시설|단체|부서|소속|지역|주소|소재|품목|품명|상품|제품|메뉴|학교|브랜드|노선|정류|직위|직급|분류|구분"
                          r"|상태|종류|설치처|관할|내용|시간|용도|목적|사유|지점|지사|매장|점포|가맹|장소|(?:사업|과제|강좌|행사|파일|시스템|프로그램)\s*명")


def _adj_name_ok(v: str) -> bool:
    if listed_name(v):                                  # '김성구'·'이형도' — 지명·물건 낱말은 목록에서 이미 뺌 (D-246)
        return _sent_name_ok(v)
    return v not in _ADJ_STOP and not v.endswith(_ADJ_END) and (_sent_name_ok(v) or v in _WORD_NAMES) and not _dong_name(v)


@functools.lru_cache(maxsize=4096)
def _adj_bad_hdr(hdr: str) -> bool:
    return _ADJ_BAD_HDR.search(hdr) is not None


SHAPE_ONLY = "표지 없이 이름 모양만 봄 — 확인 필요"


def shape_only_name(f) -> bool:
    """이름 모양만 보고 찾은 성명(D-214) — 결합 판단·다른 항목의 등급에는 쓰지 않는다"""
    return f.type_id == "name" and SHAPE_ONLY in f.evidence


class _Spans:
    """겹치지 않는 구간 모음 — 겹침 확인이 구간 수에 비례하지 않게 시작 위치로 정렬해 둔다 (D-215)"""

    def __init__(self):
        self.s, self.e = [], []

    def add(self, s: int, e: int):
        i = bisect.bisect_left(self.s, s)
        self.s.insert(i, s)
        self.e.insert(i, e)

    def hit(self, s: int, e: int) -> bool:
        i = bisect.bisect_left(self.s, e)                # 시작이 e 앞인 마지막 구간만 보면 됨
        return i > 0 and self.e[i - 1] > s


_NAME_BY_ID = re.compile(r"(?<![가-힣])(?P<n>[가-힣]{3,4})(?:[ \t]?[씨님])?[ \t]*[(\[:：,/|·\-]?[ \t]*"
                         r"(?:(?:주민(?:등록)?(?:번호)?|외국인(?:등록)?번호)[ \t]*[.:：)]?[ \t]*)?\(?$")


def adjacent_names(text: str, mobiles, header_at, known=(), ids=()) -> list:
    """[(시작, 끝, 근거)] — mobiles: 휴대전화 검출의 [(시작, 끝)], known: 이미 찾은 성명의 [(시작, 끝)],
    ids: 주민·외국인등록번호 검출의 [(시작, 끝, 항목 이름, 표지도 붙임표도 없는 번호인가)] (D-252)"""
    out, used = [], _Spans()
    for a, b in known:
        if not used.hit(a, b):
            used.add(a, b)

    def add(s, e, why):
        h = header_at(s)
        if not (h and _adj_bad_hdr(h)):
            out.append((s, e, why))
            used.add(s, e)
    for a, b in mobiles:
        for m in (_NAME_BY_TEL.search(text, max(0, a - 24), a), _TEL_BY_NAME.match(text, b)):
            if m and not used.hit(*m.span("n")) and _adj_name_ok(m.group("n")) and not _word_here(text, *m.span("n")):
                add(*m.span("n"), "휴대전화번호 바로 옆")
    for a, b, what, bare in ids:
        for m in (_NAME_BY_ID.search(text, max(0, a - 24), a), _TEL_BY_NAME.match(text, b)):
            if m and not used.hit(*m.span("n")) and _adj_name_ok(m.group("n")) and not _word_here(text, *m.span("n")) \
                    and (not bare or common_name(m.group("n"))):
                add(*m.span("n"), what + " 바로 옆")
    if text.count(",") + text.count("·") + text.count("/") + text.count("、") + text.count("，") >= 2:
        for m in _ROSTER.finditer(text):
            run = []
            for w in list(_ROSTER_WORD.finditer(text, m.start(), m.end())) + [None]:
                if w and _adj_name_ok(w.group()):
                    run.append(w)
                    continue
                if len(run) >= 3 and 2 * sum(x.group() in _WORD_NAMES for x in run) < len(run):      # '방문수, 주문수, 채용수'는 명단이 아님 (D-246)
                    for x in run:
                        if not used.hit(*x.span()):
                            add(*x.span(), "이름이 셋 이상 이어진 명단")
                run = []
    return out


# ------------------------------------------------------------------ 탐지기
_D4 = re.compile(r"\d{4}")
_DIGIT = re.compile(r"\d")
_HANGUL = re.compile(r"[가-힣]")
_D5 = re.compile(r"\d{5}")
_D6 = re.compile(r"\d{6}")
# 거름망: 낱말 여러 개를 한 번에 찾음. 주소는 정식 도 이름(전라남도·경상북도·충청북도 등)도 — 줄임말(전남·경북)만 보면
# 그런 주소는 아예 검사하지 않았음 (D-134)
_REGION_ANY = re.compile("|".join(map(re.escape, REGIONS + ["충청", "전라", "경상"])))
_NAME_ANY = re.compile("|".join(map(re.escape, NAME_MARKERS + NAME_ROLE_MARKERS)) + "|저는")
_OTHER_ANY = re.compile("|".join(map(re.escape, OTHER_ID_KW)))
# 아래는 각 항목 정규식이 일치하려면 **반드시** 들어 있어야 하는 짧은 조각 (D-213) — 없으면 그 정규식을 돌리지 않음.
# 정규식을 넓힐 때는 조각도 함께 넓힐 것 (tests/test_gate_equiv.py 가 조각 없이 돌린 결과와 견줌)
_PASSPORT_ANY = re.compile(r"[A-Za-z]\d{3}")      # 여권 형식 (영문, 소문자는 문맥 필수 D-90·D-163)
_ID13_ANY = re.compile(r"\d{6}\s?[-.]?\s?\d{7}")      # 주민·외국인·법인등록번호
_DRIVER_ANY = re.compile(r"\d{2}[-\s.]?\d{6}[-\s.]?\d{2}")
_TEL_ANY = re.compile(r"0(?<![0-9A-Za-z]0)(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]|70)")
_PW_ANY = re.compile("비밀번호|패스워드|password|passwd|pwd")
# 주소의 뼈대 '…로 12'·'…동 산 34'. 주소 정규식은 모든 글자에서 시·도부터 맞춰 보느라 표 검사 시간의 30%까지 썼음 (D-213)
_ADDR_CORE = re.compile(r"[로길]\s*\d|[동리가]\s+(?:산\s?)?\d")
_ADDR_BREAK = re.compile(r"[^가-힣0-9\s]")


class _AddrPattern:
    """주소 정규식의 search 와 결과가 같되, 뼈대가 없으면 바로 끝내고 있으면 시작할 수 있는 자리부터만 찾는다.
    주소는 한글·숫자·빈칸으로만 이어지므로, 첫 뼈대 앞의 다른 글자보다 왼쪽에서 시작하는 일치는 있을 수 없다."""

    @staticmethod
    def search(text: str, pos: int = 0):
        core = _ADDR_CORE.search(text, pos)
        if core is None:
            return None
        brk = _ADDR_BREAK.search(text[pos: core.start()][::-1])
        return TYPE_MAP["address"].pattern.search(text, core.start() - brk.start() if brk else pos)


# 지역 이름이 없는 글에서는 운전면허번호를 숫자 형식으로만 찾는다(지역 이름 17개를 모든 위치에서 시도하지 않음 — 11번 속도)
DRIVER_DIGITS = re.compile(r"(?P<rcode>" + D1 + r"\d)[-\s.]?\d{2}[-\s.]?\d{6}[-\s.]?\d{2}" + NA + r"(?P<rname>(?!x)x)?")   # 점 구분 (D-164)
_vh_fn = None


# 같은 줄(행)에 있으면 개인 연락처 행으로 보는 항목 — 사람에게 붙는 번호 (D-180, 이메일은 기관 담당자 주소가 흔해 뺌)
_PERSON_ID_TYPES = ("mobile", "rrn", "frn", "card", "account", "passport", "driver")
_HANGUL_WORD = re.compile(r"(?<![가-힣])[가-힣]{2,4}(?![가-힣])")


# 이름과 번호 사이의 '다른 전화번호' — 0으로 시작하는 전화 모양만 (학번·사번 '2024123456' 은 연결을 끊지 않음, D-182 H-07)
_PHONE_LIKE = re.compile(r"(?<!\d)0\d{1,2}[-.)\s]?\s?\d{3,4}[-.\s]?\d{4}(?!\d)")


_OFFICER = re.compile(r"담당자?\s*[:：(]?\s*([가-힣]{3})\s*(?:" + "|".join(sorted((t for t in PERSON_TITLES if len(t) >= 2), key=len, reverse=True))
                      + r")(?![가-힣])")


def _name_word_spans(text: str) -> tuple:
    """글 안의 이름 모양 낱말·'성명:' 칸 값 구간"""
    return _name_words(text)[0]


@functools.lru_cache(maxsize=32)
def _name_words(text: str) -> tuple:
    """(이름 모양 낱말·'성명:' 칸 값의 구간들, 그 가운데 '성명:' 같은 표지가 붙은 구간). 같은 줄의 전화·이메일·주소가 차례로 쓰므로
    한 번만 구한다 (D-182 L-01, D-242)"""
    spans = [w.span() for w in _HANGUL_WORD.finditer(text) if text[w.start()] in SURNAMES and _name_word_ok(text, w)]
    if "담당" in text:                                 # '담당자 ○○○ 주무관'·'담당 ○○○주무관' — 드문 이름 글자여도 앞뒤 표지로 확실 (D-192)
        for w in _OFFICER.finditer(text):
            v = w.group(1)
            if listed_name(v) or v in _WORD_NAMES or v[0] in SURNAMES and not plain_word(v) and v not in _CITY_NAMES:
                spans.append(w.span(1))
    labeled = set()
    if _LABELED_NAME.search(text):
        for lm in _LABELED_NAME.finditer(text):      # '성명: 홍 길 동', '성명: 홍길둥'(글자 인식 오류)·로마자 — 이름 칸 표지가 있으면 글자 검사 없이 (D-182 H-07)
            v = _labeled_value(text, lm)
            if v:
                spans.append(v.span(1))
                labeled.add(v.span(1))
    return tuple(spans), frozenset(labeled)


def _row_words(text: str, cells) -> tuple:
    """_name_words 에서, 표의 '동명'·'지역'·'노선명' 같은 열에 든 낱말을 뺀 것 (D-252)"""
    spans, labeled = _name_words(text)
    if cells and spans:
        places = [(c[0], c[1]) for c in cells if c[-1] and _place_col(c[-1])]
        if places:
            spans = tuple(w for w in spans if w in labeled or not any(a <= w[0] < b for a, b in places))
    return spans, labeled


_PERSON_NO_LINE = re.compile(r"(?<!\d)01[016789][-. ]?\d{3,4}[-. ]?\d{4}(?!\d)|(?<!\d)\d{6}-[1-4]\d{6}(?!\d)")
# 한 사람의 기록이 줄마다 이어지는 메모·양식 — 바로 앞 줄들의 개인 표지 (D-191)
_PERSON_LABEL_LINE = re.compile(r"성명|이름\s*[:：]|주민|자택|여권|운전면허|외국인등록|예금주|계좌|카드번호|휴대전화|핸드폰|보호자|신청인"
                                r"|생년월일[^가-힣\d]{0,4}\d")     # 값이 적힌 생년월일 줄 — 다음 줄 주소와 한 사람의 기록 (D-242)
QUASI_TYPES = ("address", "birth", "vehicle")     # 결합 식별형 — 혼자면 '의심' (D-191)
_NEVER = re.compile(r"(?!x)x")                     # 사이 글자 검사를 하지 않음(이름과 준식별자 사이의 다른 번호는 연결을 끊지 않음)
_EMAIL_LIKE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


# ------------------------------------------------------------------ 이름 근거의 세기 (D-242)
# 전화·이메일·주소가 이름과 이어지면 등급이 올라간다. 그런데 '지난주 관련 자료는 …@…'의 '지난주'처럼 모양만 이름인 낱말이 있어,
# 이어진 항목의 등급이 이름의 근거보다 높아지지 않게 한다 (이메일 기준. 이름과 이어진 일반전화는 '가능성 높음'이 가장 높음):
#   이름의 근거                      번호 바로 옆      떨어져 있음
#   표지('성명:'·성명 열)              확실            확실
#   직위·역할·호칭 + 흔한 이름         확실            확실
#   흔한 이름(given_names_ko.txt)     확실            가능성 높음 (같은 줄에 휴대전화 같은 개인 번호가 있으면 확실)
#   직위·역할·호칭만                  가능성 높음      가능성 높음
#   이름 모양뿐                       가능성 높음      의심
NAME_SHAPE, NAME_KNOWN, NAME_BESIDE, NAME_TITLE, NAME_SURE = 1, 2, 3, 4, 5
_T2 = "|".join(sorted((re.escape(t) for t in PERSON_TITLES if len(t) >= 2), key=len, reverse=True))
# 이름 바로 뒤의 직위·호칭 — '박서연 주무관'·'박서연(행정주사)'·'박서연 총무과 과장'·'박서연씨'·'박서연 PM'
_TITLE_AFTER = re.compile(r"[ \t]?(?:씨|님)" + _JOSA[len("(?:님)?"):]
                          + r"|[ \t]*[(（\[/,·|]?[ \t]*(?:[가-힣]{1,8}[ \t]*)?(?:" + _T2 + r")" + _JOSA
                          + r"|[ \t]*[(（\[/,·|]?[ \t]*(?:" + "|".join(sorted(EN_TITLES, key=len, reverse=True)) + r")(?![A-Za-z])")
# 이름 바로 앞의 직위·역할 — '주무관 박서연'·'총무과장 박서연'·'담당: 박서연'·'작성자(박서연'
_TITLE_BEFORE = re.compile(r"(?:(?P<t>" + _T2 + r")|" + "|".join(sorted(map(re.escape, ROLE_BEFORE + ("담당자", "성명", "이름", "성함", "고객명")),
                                                                     key=len, reverse=True))
                           + r")[ \t]*[:：(（\[/|·-]?[ \t]*$")
_LAST_WORD = re.compile(r"([가-힣]{2,4})[ \t]*$")
# 이름과 번호 사이에 있어도 '바로 옆'으로 보는 것: 조사·구두점, '담당자', 이름 바로 뒤에 적은 소속, 값의 칸 이름
_BESIDE_GAP = re.compile(r"(?:[ \t]?(?:씨|님))?(?:과|와|은|는|이|가|의)?[\s:：;,，、·ㆍ/|()（）\[\]<>{}\"'=~*○●■□-]*"
                         r"(?:담당자[\s:：,/|()（）-]*)?"
                         r"(?:(?P<dept>(?!연락처)[가-힣A-Za-z0-9·]{1,14}(?:과|팀|실|센터|청|부|국|처|단|본부|사업소|사무소|위원회|공단|공사|재단|협회|학교|병원))[\s:：,/|()（）-]*)?"
                         r"(?:(?:직통|내선|전화|전화번호|연락처|번호|휴대폰|휴대전화|핸드폰|TEL|HP|H\.P|T|M|☎|☏|이메일|전자우편|전자메일|메일|E-?mail"
                         r"|주소|거주지|주소지|배송지|자택|집|생년월일|생일|출생|생년|DOB|차량|차량번호|차번호)(?:번호)?(?:은|는)?\.?[\s:：;,/|()（）\[\]\"'=-]*){0,3}", re.I)


_CONTACT_VALUE = re.compile(_PHONE_LIKE.pattern + "|" + _EMAIL_LIKE.pattern)


# ------------------------------------------------------------------ '이동은'·'방향은' — 이름인가, 낱말 + 조사인가 (D-252)
_WORD_BEFORE = re.compile(r"(?<![가-힣])([가-힣]{1,13}) +$")
# 이름 앞에 오는 말: 부서·기관('총무과 이동은 044-…'), 지역, 직위
_LEAD_ORG = re.compile(r"[가-힣]{1,12}(?:과|팀|실|부|국|처|단|청|센터|본부|사업소|사무소|연구소|보건소|위원회|공단|공사|재단|협회|조합|은행|학교|대학|병원|의원|의회|지사|지점)")
_REGION_FULL = "(?:" + "|".join(REGIONS) + r")(?:특별시|광역시|특별자치시|특별자치도|시|도)?"
_LEAD_OTHER = re.compile(_REGION_FULL + r"|[가-힣]{2,3}[군구](?<!입구)(?<!상구)(?<!출구)"
                         r"|[가-힣]{0,8}(?:위원|의원|회장|사장|대표|장관|차관|교장|교감|계장|조합장|사무장|관장|반장|지점장|학예사|지도사|수사관|수의사|비서|상무|전무"
                         r"|경감|경위|경장|경사|경정)")
# 번호에 조사가 붙음 — '차량 이동은 044-…로 연락 바랍니다'
_SENT_NUMBER = re.compile(r"[^\n\t]{0,30}?(?:" + _CONTACT_VALUE.pattern + r"|\d{6}[- ]?\d{7})[)）\]]? ?(?:번)?(?:으로|로|에서|에게|에)(?![가-힣])")
# 이름 뒤에 이어질 수 있는 말 — '이동은 외 2명'·'이동은 여 1985년'·'이동은 서울특별시 …'
_AFTER_NAME = re.compile(r" +(?:(?:외|등|및|군|양|여사|[남녀여])|" + _REGION_FULL + r")(?![가-힣])")
_NEXT_HANGUL = re.compile(r" +([가-힣]{2,4})(?![가-힣])")
# 이름 뒤에 적는, 사람을 가리키는 말 — 바로 뒤가 연락처이거나 줄·칸의 끝일 때만: '이동은 매니저 044-…'. '이동은 담당자에게 문의'는 문장이다.
# 직위 목록(PERSON_TITLES)에 아직 없는 말들이라 이름의 근거로는 세지 않는다 (BACKLOG B-67)
_PERSON_NEXT = re.compile(r"[ \t]+[가-힣]{0,6}(?:매니저|실무관|실무원|팀원|부원|직원|요원|대원|위원|의원|상담원|상담사|복지사|영양사|치료사|설계사|중개사|지도사|학예사|기사"
                          r"|간사|감사|이사|상무|전무|대표|고문|회장|사장|점장|파트장|계장|반장|조장|통장|이장|동장|면장|읍장|교장|교감|교사|조교|사서|총무|서무|비서|코치"
                          r"|감독|작가|선생|책임|선임|수석|프로|담당|담당자|담당관|실무자|관리자|접수자|회원|고객|학생|원아|원생|수강생|교육생)(?:님)?"
                          r"(?=(?P<num>[ \t]*[(（\[/,·|:：☎☏]?[ \t]*(?:(?:\+82|0\d{1,2})[-.) ]{0,2}\d{3}|[A-Za-z0-9][A-Za-z0-9._%+-]*@))|[ \t]*(?:$|[\n\t|;,)）]))")


def _after_word(text: str, x: int) -> bool:
    """바로 앞이 이름을 이끄는 말(부서·기관·지역·직위·역할·다른 사람)이 아니라 보통 낱말인가 — '차량 이동은'·'진행 방향은'"""
    m = _WORD_BEFORE.search(text, max(0, x - 16), x)
    if not m:
        return False
    w = m.group(1)
    if w.endswith(("작성", "문의")):                     # '문의 방향은'·'작성 방향은' — 역할어로도 쓰이지만 여기서는 문장
        return True
    if _TITLE_BEFORE.search(text, max(0, x - 16), x):
        return False
    if _LEAD_ORG.fullmatch(w):
        return w in _DEPT_NOT or w.endswith(_DEPT_NOT_TAIL)
    return _LEAD_OTHER.fullmatch(w) is None and w not in _CITY_NAMES and not known_name(_bare_name(w))


def _word_here(text: str, s: int, e: int) -> bool:
    """text[s:e]('이동은')가 그 자리에서 이름이 아니라 낱말 + 조사로 읽히는가: 뒤에 문장이 이어지거나('이동은 버스로 …'),
    보통 낱말 뒤에 있고 번호에 조사가 붙었을 때('차량 이동은 044-…로 연락'). 직위·부서·다른 이름이 이어지면 이름이다."""
    if not _particle_form(text[s:e]) or _TITLE_AFTER.match(text, e):
        return False
    m = _PERSON_NEXT.match(text, e)
    if m:                                                                # '이동은 매니저 044-…' — 이름일 수 있음
        return _after_word(text, s) and (m.group("num") is None or _SENT_NUMBER.match(text, e) is not None)
    if text[e: e + 1] == " " and _THEN_WORD.match(text, e) and not _AFTER_NAME.match(text, e):
        m = _NEXT_HANGUL.match(text, e)
        return not (m and known_name(_bare_name(m.group(1))))            # '이동은 박서연 …' — 이름을 늘어놓은 것
    return _after_word(text, s) and _SENT_NUMBER.match(text, e) is not None


def _name_reason(rank: int, who: str, what: str, above: bool = False) -> str:
    """이름과 이어졌다는 근거 문구 — 어느 낱말을 이름으로 보았는지 가려서 적는다. what: '번호와'·'이메일과'·'값과'"""
    name = f"이름 '{who}'" if who else "이름"
    if rank == NAME_TITLE:
        name = "직위·호칭이 붙은 " + name
    elif rank == NAME_BESIDE:
        name = f"이름 모양 낱말 '{who}'"
    if above:
        return f"앞 줄에 {name}"
    if rank == NAME_BESIDE:
        return f"{what[:-1]} 바로 옆에 {name}"
    return f"같은 줄에 {name}({what} {'떨어져 있음' if rank == NAME_KNOWN else '이어짐'})"


def _shape_reason(who: str, what: str, above: bool) -> str:
    return f"{'앞 줄' if above else '같은 줄'}에 이름 모양 낱말 '{who}' — 직위·표지가 없고 {what} 떨어져 있어 사람 이름인지 확인 필요"


def _weak_id_reason(tid: str) -> str:
    return f"같은 행·기록에 {TYPE_MAP[tid].name} 모양의 값이 있지만 그 값도 '의심'임"


def _bare_name(v: str) -> str:
    """조사가 붙은 이름 모양 낱말에서 이름만 — '박서연과' → '박서연'"""
    return v[:-1] if len(v) >= 3 and not near_name_ok(v) and v[-1] in "과와님씨은는이가" and _josa_fits(v) and near_name_ok(v[:-1]) else v


def _veil_name(v: str) -> str:
    """근거에 적을 이름 — 가운데를 가림. 로마자는 첫 글자만"""
    v = _bare_name(v.replace(" ", ""))
    return mask_name(v) if len(v) >= 2 and _HANGUL.match(v) else v[:1] + "***"


def _title_beside(text: str, x: int, y: int) -> bool:
    """이름 모양 낱말 바로 앞뒤에 직위·역할·호칭이 붙어 있는가. '이야기 담당'처럼 뒤에 온 '담당'은 이름의 표지가 아님"""
    if _TITLE_AFTER.match(text, y):
        return True
    m = _TITLE_BEFORE.search(text, max(0, x - 16), x)
    if not m:
        return False
    if m.group("t"):                                   # '김가나 과장 마무리 …' — 앞사람의 직위
        w = _LAST_WORD.search(text, max(0, m.start() - 6), m.start())
        if w and near_name_ok(w.group(1)):
            return False
    return True


def _beside(gap: str) -> bool:
    """이름과 번호 사이의 글자가 구두점·칸 이름·소속과 다른 연락처뿐인가 — '박서연 / 044-… / …@…'의 이메일도 바로 옆으로 봄"""
    if len(gap) > 12:
        gap = _CONTACT_VALUE.sub(" ", gap)
    if len(gap) > 48:
        return False
    m = _BESIDE_GAP.fullmatch(gap)
    if not m:
        return False
    d = m.group("dept")
    return not d or not (d in _DEPT_NOT or d.endswith(_DEPT_NOT_TAIL))


# 낱말 뒤에 붙는 말의 끝 글자 — 공개 글에서 '보통 낱말 + 한 글자'로 두 가지 넘게 나온 것 (전송용·서식지·하천수·민법중)
_NOUN_TAIL = frozenset("은이인지도용대서명기한중보라성수임나원후안해소권석록자하만문량선병학설목무정화월초리법식심금비유담란채주장품물점실역")


def _noun_head(v: str) -> bool:
    """'보통 낱말 + 한 글자'로 읽히고 이름 두 글자는 이름 목록에 없는 세 글자인가 — '상담용'·'조선소'·'전문지' (D-252).
    '이동은'(동은)처럼 이름 두 글자가 목록에 있거나 '이영갑'·'최종균'처럼 끝 글자가 낱말의 꼬리가 아닌 것은 아님"""
    return (len(v) == 3 and v[2] in _NOUN_TAIL and v[1:] not in _COMMON_GIVEN and v[1:] not in _LESS_GIVEN
            and (v[:2] in _NAME_HEADS or v[:2] in SENT_STOP or v[:2] in _NOT_NAME or v[:2] in _PLACE_HEADS))


def _rank_name(v: str, title: bool, beside: bool) -> int:
    """표지 없는 이름 모양 낱말의 근거 세기. title: 앞뒤에 직위·역할·호칭이 붙음, beside: 번호 바로 옆"""
    if title:
        return NAME_SURE if known_name(v) else NAME_TITLE
    if common_name(v):
        return NAME_SURE if beside else NAME_KNOWN
    # 이름이기도 한 사전 낱말('채점자'·'지정석'), 동 이름, '상담용'·'조선소'·'강진서' 같은 것은 번호 바로 옆이어도 '의심'까지 (D-252)
    word = v in _ADJ_STOP or v in _WORD_NAMES or _dong_name(v) or _noun_head(v) or _office_like(v)
    return NAME_BESIDE if beside and len(v) >= 3 and not word else NAME_SHAPE


def _word_rank(text: str, s: int, e: int, x: int, y: int) -> int:
    v = _bare_name(text[x:y])
    beside = _beside(text[y:s] if y <= s else text[e:x])
    if beside and common_name(v):                      # 흔한 이름이 번호 바로 옆 — 직위를 찾아볼 필요가 없음
        return NAME_SURE
    if beside and y - x == 3 and _particle_form(v) and _after_word(text, x):      # '관련 이동은 044-…' — 어느 쪽인지 알 수 없음 (D-252)
        beside = False
    return _rank_name(v, _title_beside(text, x, y) or (y - x > len(v) and text[y - 1] in "님씨"), beside)


def _name_link(text: str, s: int, e: int, named, words, labeled=(), between=None) -> tuple:
    """같은 줄에서 번호와 이어지는 이름 가운데 근거가 가장 센 것 → (근거 세기, 가린 이름), 없으면 (0, "").
    이어짐: 앞 80자(줄 안)·뒤 20자, 사이에 다른 번호·기관 표지가 없음 (D-181). '주무관 홍길동(044-…)'처럼 이름 탐지기가 일부러
    잡지 않는 꼴도 쓴다(결과에 이름으로 넣지 않음). named: 이름 검출 [(시작, 끝, 근거 세기)], words: 이름 모양 낱말 [(시작, 끝)]"""
    a = max(0, s - 80)
    nl = text.rfind("\n", a, s)
    a = nl + 1 if nl >= 0 else a
    b = min(len(text), e + 20)
    nl = text.find("\n", e, b)
    b = nl if nl >= 0 else b
    best, who = 0, None
    for x, y, r in [*named, *((x, y, 0) for x, y in words)]:
        if not (a <= x and y <= b) or (s <= x < e):
            continue
        gap = text[y:s] if y <= s else text[e:x]
        if (between or _PHONE_LIKE).search(gap):
            continue
        if between is None:
            off = _TEL_OFFICE_IN.search(gap.lower())
            if off and not (y <= s and off.group(0) == "문의처" and off.start() <= INQUIRY_GAP
                            and _TEL_OFFICE_IN.search(gap.lower(), off.end()) is None):
                continue
            if x >= e and _next_phone_owner(text, y, words):
                continue
        r = r or (NAME_SURE if (x, y) in labeled else _word_rank(text, s, e, x, y))
        if r > best:
            best, who = r, (x, y)
            if r == NAME_SURE:
                break
    return best, _veil_name(text[who[0]:who[1]]) if who else ""


def _next_phone_owner(text: str, y: int, word_spans) -> bool:
    """번호 뒤에 나온 이름이 실은 그다음 번호의 주인인가 — '본관 044-…, 담당 홍길동 044-…' (D-192).
    줄의 마지막 번호 뒤에도 이름이 있으면 '번호 이름, 번호 이름' 순서의 목록이라 아님"""
    end = text.find("\n", y)
    end = end if end >= 0 else len(text)
    if _PHONE_LIKE.search(text, y, min(end, y + 30)) is None:
        return False
    last = y
    for p in _PHONE_LIKE.finditer(text, y, end):
        last = p.end()
    return not any(last <= x and b <= end for x, b in word_spans)


_NAME_MARK_NEAR = PERSON_TITLES + ROLE_BEFORE + ("담당자", "성명", "이름", "성함", "고객명")


# 이름과 모양이 같은 세 글자 지명('정자동 15'·'분당구 정자동') — 앞 낱말이 시·도·군·구이거나 뒤가 행정구역·지번·기관 낱말 (D-192)
_PLACE_BEFORE = re.compile(r"(?:[가-힣](?:시|군|구|도)|서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)\s*$")
_PLACE_AFTER = re.compile(r"\s*(?:[가-힣0-9]{1,8}(?:구|군|읍|면|동|리|로|길|가)(?![가-힣])|(?!0\d{1,2}[-.)\s])\d{1,4}(?:-\d{1,4})?(?:번지|\s|,|$)"
                          r"|[가-힣]{0,6}(?:청|소|센터|관|회|공단|공사|재단|병원|학교|역)(?![가-힣]))")
# 사람 이름과 모양이 같은 실제 동 이름 — 앞이 시·군·구면 지명 ('성남시 정자동 031-…', D-197·D-199). '홍길동'은 넣지 않음
_DONG_NAMES = frozenset((
    "정자동 이매동 구미동 금곡동 금광동 신흥동 신정동 신길동 신당동 신사동 신림동 신월동 신천동 신촌동 신대동 신창동 신내동 방배동 방이동 방학동 방화동 "
    "문정동 문래동 문현동 문화동 양재동 양평동 양정동 양지동 오금동 오류동 오산동 오정동 우면동 우산동 우이동 원천동 이문동 이촌동 이화동 "
    "인계동 인창동 장안동 장지동 장위동 장충동 장항동 전농동 전포동 전하동 정릉동 정왕동 조원동 주안동 주례동 주교동 지산동 지축동 진관동 진안동 "
    "천호동 천연동 하계동 하안동 한남동 황금동 고덕동 고척동 권선동 남현동 남산동 남천동 노량동 도곡동 도봉동 도마동 도화동 명륜동 명일동 명지동 "
    "반포동 반여동 반송동 백석동 백현동 봉천동 봉덕동 봉명동 서초동 서교동 서현동 석촌동 석관동 석남동 성수동 성산동 성내동 성북동 송파동 송정동 "
    "송도동 송현동 송천동 안암동 안국동 안양동 안락동 연남동 연희동 연산동 연수동 염창동 옥수동 용두동 용산동 용현동 용호동 유천동 은행동 이현동 "
    "제기동 홍은동 홍제동 홍익동 임학동 주월동 지행동 차암동 현저동 "
    # 이름 목록의 이름과 겹쳐 '가능성 높음'으로 나오던 동 (D-252). '이호동'·'문수동'처럼 사람 이름으로 더 자연스러운 것은 넣지 않음
    "강일동 황학동 남영동 구기동 신영동 현석동 용문동 도원동 신수동 우정동 문학동 금정동 문원동 노은동 이의동 봉선동 서석동 지원동 경원동 장현동 장기동 연지동 석수동 "
    "강정동 노형동 서정동 신현동 장수동 신학동 송학동 선학동 주성동 신성동 남수동 여수동 지영동 안영동 하원동 도순동").split())


# 두 글자 지명 — 시·도, 시, 군, 구, 권역 이름의 앞부분 (D-252). 동 이름은 넣지 않음 — '이현동'·'백현동' 때문에 '이현서'·'백현서'가 관서로 읽힘
_PLACE_HEADS = frozenset(REGIONS) | frozenset(c[:2] for c in _CITY_NAMES if c[-1] == "시") | frozenset((
    "기장 달성 군위 강화 옹진 울주 연천 가평 양평 홍천 횡성 영월 평창 정선 철원 화천 양구 인제 고성 양양 보은 옥천 영동 진천 괴산 음성 단양 증평 금산 부여 서천 "
    "청양 홍성 예산 태안 완주 진안 무주 장수 임실 순창 고창 부안 담양 곡성 구례 고흥 보성 화순 장흥 강진 해남 영암 무안 함평 영광 장성 완도 진도 신안 의성 청송 "
    "영양 영덕 청도 고령 성주 칠곡 예천 봉화 울진 울릉 의령 함안 창녕 남해 하동 산청 함양 거창 합천 종로 용산 성동 광진 중랑 성북 강북 도봉 노원 은평 마포 양천 "
    "강서 구로 금천 동작 관악 서초 강남 송파 강동 영도 동래 사하 금정 연제 수영 사상 수성 달서 연수 남동 부평 계양 광산 유성 대덕 장안 권선 팔달 영통 수정 중원 "
    "분당 만안 동안 원미 소사 오정 상록 단원 덕양 일산 처인 기흥 수지 상당 서원 흥덕 청원 완산 덕진 마산 진해 의창 성산 중부 동부 서부 남부 북부 서해 남해 동해 "
    "호남 영남 충청 전라 경상 수도 경인 방배 수서").split())


def _short_office(v: str) -> bool:
    """지명 + 학교·관서를 줄인 한 글자인가 — '강남중'·'제주대'·'제주청'·'안양서' (D-252). 이름 두 글자가 이름 목록에 있으면
    ('강진서') 사람 이름일 수도 있으므로, 부르는 쪽이 직위가 붙었는지 보고 가른다"""
    return len(v) == 3 and v[2] in "초중대청서" and v[:2] in _PLACE_HEADS


def _office_like(v: str) -> bool:
    """학교·관서를 줄인 말일 수 있는가 — 지명이 아니어도 '…초·…중·…대·…청'이고 이름 두 글자가 이름 목록에 없음 ('목동중'·'명동초')"""
    return _short_office(v) or len(v) == 3 and v[2] in "초중대청" and v[1:] not in _COMMON_GIVEN and v[1:] not in _LESS_GIVEN


def _dong_name(v: str) -> bool:
    """동 이름인가 — 목록에 있는 것과, 이름 목록에 없는 세 글자 '…동'('구로동'·'상도동'·'사무동'). '홍길동'·'김일동'은 아님 (D-252)"""
    return v in _DONG_NAMES or len(v) == 3 and v[2] == "동" and not listed_name(v)


_DONG_OFFICE = re.compile(r"\s*(?:주민센터|행정복지센터|동?사무소|구청|보건소)")


def _place_like(seg: str, a: int, b: int) -> bool:
    before = _PLACE_BEFORE.search(seg, max(0, a - 8), a) is not None
    after = _PLACE_AFTER.match(seg, b) is not None
    if seg[b - 1] in "시군읍면":
        return before or after
    if (before or after) and _dong_name(seg[a:b]):       # 앞뒤에 아무 표지가 없으면 _tel_with_name 이 '의심'으로 (D-199)
        return True
    # '홍길동'·'김용구' 처럼 이름 끝에도 흔한 글자 — '성남시 홍길동 031-…' 을 놓치지 않게 앞뒤가 모두 주소 모양이거나 주민센터가 붙을 때만
    return (before and after) or _DONG_OFFICE.match(seg, b) is not None


# '이상일 경우'·'이상일 수도 있음' — '김영일 수석'·'김영일 수사관'의 '수'는 아님
_IF_AFTER = re.compile(r"[ \t]+(?:경우(?!회)|때|뿐|것|텐데|가능성|확률|수(?:[도는가]|밖에)?(?![가-힣]))")
# 사람 이름이기도 하지만 문서에서는 '기준 이상일 것'·'그 이유나 증거'·'정지나 취소'·'인사 이동건 문의'처럼 낱말로 쓰이는 것
# (앞의 다섯 개는 공개 문서 1,393개에서 125번 모두 낱말). 뒤에 다른 말이 이어지면 낱말로 보고, 표지·직위·호칭·부서가 붙었거나
# 번호가 바로 이어질 때만 이름 (D-246)
_OFTEN_WORD = frozenset("이상일 이유나 유지나 정지나 정관철 이동건 이상건 조성건 최종건 조성일 최종인 이하나 이해나".split())
_THEN_WORD = re.compile(r"[ \t]+(?!(?:전화|연락처|직통|내선|휴대|핸드폰|이메일|전자우편|메일)(?!로|으로|를|을)"
                        r"|[가-힣]{2,13}(?:과|팀|실|부|국|처|단|청|센터|공사|공단|학교|병원|위원회|사업소|사무소|보건소|연구소)(?![가-힣])"
                        + "".join(f"(?<!{w})" for w in ("다음과", "이와") + _DEPT_NOT_TAIL) +              # '이동은 다음과 같다' (D-252)
                        # 직위 목록에 아직 없는 직위 (BACKLOG B-67). '담당'은 넣지 않음 — '인사 이동건 담당'은 '이동 건'의 담당
                        r"|(?:지점장|계장|교장|교감|교사|사장|이사|회장|감사|상무|전무|의원|조합장|학예사|사무장|관장|반장|지도사|수석|수사관|수의사|비서"
                        r"|경감|경위|경장|경사|경정)(?![가-힣]))[가-힣]")


_CONTACT_NEXT = re.compile(r"[ \t]*[(（\[/,·|:：]?[ \t]*(?:(?:\+82|0\d{1,2})[-.) ]{0,2}\d{3}|[A-Za-z0-9][A-Za-z0-9._%+-]*@)")


def _name_word_ok(seg: str, w) -> bool:
    """이름 모양 낱말인가 — 두 글자는 바로 앞뒤(4자)에 직위·역할·성명 표지가 붙을 때만 ('원주 033-…' 같은 지명 제외, D-182 M-03)"""
    v = w.group(0)
    if v in _WORD_NAMES:                       # '노숙자 지원 044-…'는 낱말, '노숙자 044-…'·'노숙자 과장'은 이름 (D-246). '노선명 044-…'은 낱말 (D-252)
        return v not in _ADJ_STOP and _CONTACT_NEXT.match(seg, w.end()) is not None or _title_beside(seg, w.start(), w.end())
    if v[-1] in "은이" and _word_here(seg, w.start(), w.end()):   # '차량 이동은 버스로' (D-252)
        return False
    if v[-1] == "일" and _IF_AFTER.match(seg, w.end()):          # '이상일 경우'·'전상일 때' — 이름이 아니라 '…이다'의 활용 (D-246)
        return False
    if not near_name_ok(v):
        if len(v) >= 3 and v[-1] in "과와님씨은는이가" and _josa_fits(v) and near_name_ok(v[:-1]):     # '홍길동과 02-…' (D-182 H-02)
            v = v[:-1]
        else:
            return False
    if v in _OFTEN_WORD and _THEN_WORD.match(seg, w.end()) and not _title_beside(seg, w.start(), w.end()):
        return False
    if len(v) >= 3 and not (v[-1] in "시군구읍면동리로길" and _place_like(seg, w.start(), w.end())):
        return True
    if v + "시" in _CITY_NAMES and not _title_beside(seg, w.start(), w.end()):       # '부천 담당 032-…'·'전주 문의' (D-252)
        return False
    around = (seg[max(0, w.start() - 5): w.start()] + seg[w.end(): w.end() + 5]).replace(" ", "")
    return any(k in around for k in _NAME_MARK_NEAR)


_NAME_HDR = re.compile(r"성명|이름|성함|고객명|신청인|담당자명|사용자명|(?<![A-Za-z])name(?![A-Za-z])", re.I)


def _row_name_cell(text: str, cells) -> bool:
    """표 행에 '성명' 열이 있고 그 칸에 글자(띄어 쓴 한글·로마자 포함)가 있는가 (D-182 H-07)"""
    for c in cells or ():
        h = _tight_hdr(c[-1]) if c[-1] else ""
        if h and _NAME_HDR.search(h) and not _place_name_hdr(h):
            v = text[c[0]:c[1]].strip()
            if v and re.search(r"[가-힣A-Za-z]", v) and v.replace(" ", "") not in NAME_STOP_ROLE \
                    and not (_DEPT_CELL.fullmatch(v) and not is_korean_name(v)):
                return True
    return False


# '담당자명' 칸에 적힌 '총무과'·'고객지원팀' (D-242). '김은실'처럼 이름 모양인 값은 남김
_DEPT_CELL = re.compile(r"[가-힣0-9]{2,14}(?:과|팀|실|센터|부|국|처|단|본부|사업소|사무소|위원회)")


_TEL_OFFICE_IN = re.compile("|".join(re.escape(k) for k in sorted(TEL_OFFICE_KW, key=len, reverse=True)))
_CELL_MAX = 30          # 표 칸이 한 줄씩 풀린 문서로 보는 줄 길이
_ANY_PHONE_SHAPE = re.compile(r"(?<!\d)0\d{1,2}[-.)\s]\s?\d{3,4}[-.\s]\d{4}(?!\d)")   # D-182: 921줄 _TEL_SHAPE(계좌 판정용)와 이름을 나눔
_LABELED_NAME = re.compile(r"(?:성명|이름|고객명|성함|신청인|예금주|수령인|담당자명|사용자명|(?<![A-Za-z])(?:full_?|user_?|customer_?)?name|applicant)"
                           r"[\"'\s]*[:：=>]", re.I)          # 영문 키(JSON)·XML 태그 '<고객명>' (D-182 H-07)
# 이름을 찾는 표지 가운데 위에 없는 것 — 바로 앞 줄이거나 연락처 묶음(ⓕ)일 때만 아래 줄과 잇는다 (D-252)
_LABELED_ROLE = re.compile(r"(?<![가-힣])(?:보호자|" + "|".join(NAME_ROLE_MARKERS) + r")[ \t]*[:：=]")
_ORG_NAME_LABEL = re.compile(r"(?:기관|부서|단체|회사|업체|업소|시설|사업|과제|학교|병원|센터|상품|제품|파일|기업|매장|상호|식당|약국|도로|건물)\s*(?:이름|name)", re.I)
_LABEL_VALUE = re.compile(r"[\"'\s]*([가-힣](?: ?[가-힣]){1,3}|[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+){1,3})(?![가-힣A-Za-z])")
# 영문 자료의 사람이 아닌 이름 칸 'org_name'·'store_name' (D-192). 모르는 앞말('xxx_name')은 값이 엄격한 이름 모양일 때만
_ORG_KEY = re.compile(r"(?:org|organ|inst|institution|agency|dept|department|company|comp|corp|biz|business|store|shop|facility|fclty|center|school"
                      r"|hospital|hosp|item|prod|product|goods|file|menu|road|street|sido|sigungu|sgg|dong|bldg|building|site|place|project"
                      r"|event|city|region|area|brand|service|table|column|code|category|title|host|domain|group|team|office)[ _-]*$", re.I)


def _labeled_value(text: str, lm):
    """'성명: 홍길동'·'"name": "홍길동"' 의 값 — 사람 이름 칸이 아니면 None"""
    a = lm.start()
    if _ORG_NAME_LABEL.search(text, max(0, a - 6), a + 2):
        return None                                    # '기관 이름'·'회사명'·'부서 이름' 은 사람 이름 칸이 아님
    v = _LABEL_VALUE.match(text, lm.end())
    if not v or v.group(1).replace(" ", "") in NAME_STOP_ROLE:
        return None
    if lm.group(0)[:4].lower() == "name" and a > 0 and text[a - 1] in "_- ":
        if _ORG_KEY.search(text, max(0, a - 14), a) or (text[a - 1] == "_" and not near_name_ok(v.group(1).replace(" ", ""))
                                                       and re.match(r"[가-힣]", v.group(1))):
            return None
    return v


_TEL_CELL_LABEL = re.compile(r"(?:전화|연락처|번호)\s*[:：]?$")       # '담당자 연락처'·'사무실 전화번호' 같은 칸 이름 (D-192)


@functools.lru_cache(maxsize=8192)
def _line_label(x: str) -> tuple:
    """줄에 '성명: 홍길동' 같은 이름 칸이 있으면 가린 이름, 전화번호가 있는가 — 뒤의 여러 줄이 같은 줄을 보므로 한 번만 구한다"""
    lm = _LABELED_NAME.search(x)
    v = lm and _labeled_value(x, lm)
    return _veil_name(v.group(1)) if v else "", _PHONE_LIKE.search(x) is not None


# ⓕ 이름 아래에 여러 줄로 적은 연락처 (D-252): '담당자: 박서연' / '소속: 총무과' / '전화: 044-…' / '이메일: …'
_BLOCK_SELF = (r"(?:담당자?\s?)?(?:전화|전화번호|연락처|직통|직통번호|직통전화|내선|내선번호|유선|유선전화|유선번호|사무실|사무실\s?전화|일반전화|이메일|이메일\s?주소|전자우편"
               r"|전자우편\s?주소|전자메일|메일|메일\s?주소|e-?mail|tel|phone|t|e|m)(?![가-힣A-Za-z])")
_BLOCK_LEAD = re.compile(r"(?:[\s○●■□▪•ㆍ·※*☎☏✉/|,.:：=()\[\]<>-]|" + _BLOCK_SELF + r")*", re.I)            # 값 앞에 칸 이름만 있음
_BLOCK_FAX = re.compile(r"팩스|전송|(?<![A-Za-z])f(?:ax)?(?![A-Za-z])", re.I)
_BLOCK_FIELD = re.compile(r"[\s○●■□▪•ㆍ·※*-]*(?:" + _BLOCK_SELF + r"|(?:소속|소속기관|소속부서|부서|부서명|기관|기관명|회사|회사명|직위|직급|직책|직위\s?/\s?직급|담당업무|업무"
                          r"|주소|근무지|우편번호|팩스|팩스번호|전송|fax|f|휴대전화|휴대폰|핸드폰|h\.?p|모바일|mobile|홈페이지|누리집|웹사이트|생년월일|성별|나이)(?![가-힣A-Za-z])).{0,60}", re.I)
_BLOCK_ORG = re.compile(r"[가-힣A-Za-z0-9·()（）㈜&., ]{0,30}(?:과|팀|실|센터|청|부|국|처|단|본부|사업소|사무소|연구소|보건소|위원회|공단|공사|재단|협회|조합|은행|학교|대학|대학원|병원"
                        r"|진흥원|연구원|평가원|관리원|정보원|교육원|개발원|주식회사|" + _T2 + r")|(?:\(주\)|㈜|주식회사)[가-힣A-Za-z0-9 ]{1,20}")
# 이 사람의 연락처라고 하기 어려운 것 — 업체·기관의 대표자(사용자 결정 '안 A'), 강사·발표자, 전문직 사무소
_BLOCK_NOT = re.compile(r"대표|이사장|원장|소장|단장|센터장|본부장|위원장|강사|발표자|참석자|변호사|노무사|세무사|회계사|법무사")
_BLOCK_TALK = re.compile(r"(?:다|요|음|함|임|됨|까)[.!?]?$|[.!?]\s+\S|에게|께서|으로부터|하였|하고|하여|하며|합니다")            # 문장
_ASK_WHO = re.compile(r"문의|연락|담당")
_OFFICE_PHONE = re.compile(r"(?<!\d)0(?!1[016789])\d{1,2}[-.)\s]?\s?\d{3,4}[-.\s]?\d{4}(?!\d)")


def _talks_about(t: str) -> bool:
    """이름이 든 줄이 그 사람에 관한 이야기일 뿐인가 — '박서연 주무관에게 자료를 요청하였음'. '문의는 박서연 주무관에게'는 아님"""
    return _BLOCK_TALK.search(t) is not None and _ASK_WHO.search(t) is None


def _block_line(t: str) -> bool:
    """이름과 연락처 사이에 올 수 있는 줄 — 소속·직위·주소·다른 연락처. '접수처: …'·'붙임 1' 같은 다른 말이 나오면 묶음이 끝난 것으로 본다"""
    if _BLOCK_FIELD.fullmatch(t) or _BLOCK_LEAD.fullmatch(_CONTACT_VALUE.sub(" ", t)):
        return True
    if len(t) <= _CELL_MAX and _BLOCK_ORG.fullmatch(t):
        w = t.split()[-1]
        return w not in _DEPT_NOT and not w.endswith(_DEPT_NOT_TAIL)
    return _REGION_ANY.search(t) is not None and _ADDR_CORE.search(t) is not None


def _block_person(lines: list, kind: str) -> tuple:
    """위로 여섯 줄 안의 '담당자: 박서연'·'팀장 박서연'·'박서연 드림' 줄 — 같은 종류의 연락처(앞 기록의 것)나 묶음에 올 수 없는 줄이 나오면 멈춤"""
    none = 0, 0, ""
    value = _EMAIL_LIKE if kind == "email" else _OFFICE_PHONE
    for x in reversed(lines[-6:]):
        t = x.strip()
        if len(t) > 60 or t[:1] in ("{", "}", "[", "]", "<", '"', "'") or value.search(t) and not (kind == "tel" and _BLOCK_FAX.search(t)):
            return none
        if len(t) >= 3 and near_name_ok(t):              # 이름 한 줄은 ⓑ·ⓓ가 봄
            return none
        hit = _line_words(t) if len(t) <= 40 else none
        if hit[0] >= NAME_TITLE:
            return none if _BLOCK_NOT.search(t) or _talks_about(t) else hit
        if not _block_line(t):
            return none
    return none


def _name_line_before(short: bool, lines: list, kind: str = "") -> tuple:
    """앞 줄에 있는 이름 → (근거 세기, 번호가 줄 앞머리에 있지 않을 때의 세기, 가린 이름), 없으면 (0, 0, ""). short: 지금 줄이 짧은 칸인가,
    kind: 'tel'·'email' — 지금 줄의 값 앞에 '전화:' 같은 칸 이름만 있을 때 (ⓕ)
    ⓑ 바로 앞 줄이 이름 한 줄·'직위+이름' 줄(앞 줄이 '전화'·'연락처' 같은 짧은 칸 이름이면 그 앞 줄)
    ⓔ 앞 네 줄 안의 '성명: 홍길동' 같은 이름 칸(한 기록이 여러 줄인 JSON·양식 — 앞 기록의 전화가 나오면 멈춤)
    ⓕ 앞 여섯 줄 안의 '담당자: 홍길동'·'홍길동 드림' — 사이에 소속·직위·주소·다른 연락처만 있을 때 (D-252)
    ⓓ 지금 줄과 앞 줄들이 모두 짧은 칸(표가 한 줄씩 풀림)이면 앞 여섯 줄 안의 이름 한 줄 (D-181)"""
    none = 0, 0, ""
    if not lines:
        return none
    prev = lines[-1].strip()
    hit = _line_person(lines, len(lines) - 1)
    if hit[0]:
        return hit
    if len(prev) <= 12 and not re.search(r"\d", prev):
        if _TEL_OFFICE_IN.search(prev.lower()) and "문의처" not in prev:        # 바로 앞 칸 이름이 '대표전화'·'부서전화' — 공용번호 (D-192)
            return none
        if len(lines) >= 2 and prev[:1] not in ("{", "}", "[", "]") and (len(prev) <= 6 or _TEL_CELL_LABEL.search(prev)) \
                and not (_BLOCK_ORG.fullmatch(prev) and _talks_about(lines[-2].strip())):       # 문장 / '총무과' / '전화: …' — 부서의 번호 (D-252)
            hit = _line_person(lines, len(lines) - 2)
            if hit[0]:
                return hit
    phone = False
    for i, x in enumerate(reversed(lines[-6:])):   # ⓔ 한 기록이 여러 줄인 자료('"성명": "홍길동",' … '"연락처": "02-…"') — 기록 경계에서 멈춤
        t = x.strip()
        if t[:1] in ("}", "]") or t.startswith(("</record", "</row", "</item")) or (t[:1] == "{" and t.rstrip(",").endswith("}")):
            break
        if i >= 4 and (phone or t[:1] not in ('"', "'", "<", "{")):      # 다섯·여섯 줄 앞은 JSON·XML 이고 사이에 다른 전화가 없을 때만 (D-192)
            break
        who, tel = _line_label(x)
        if who:
            return NAME_SURE, NAME_SURE, who
        if t[:1] in ("{", "[") or t.startswith(("<record", "<row", "<item")):      # 기록이 시작되는 줄 — 이 줄의 이름까지만 봄 (D-192)
            break
        phone = phone or tel
    if kind:
        hit = _block_person(lines, kind)
        if hit[0]:
            return hit
    if not short:
        return none
    for i in range(len(lines) - 1, max(-1, len(lines) - 7), -1):
        t = lines[i].strip()
        if len(t) > _CELL_MAX:
            if _REGION_ANY.search(t) and len(t) <= 60 and not _ANY_PHONE_SHAPE.search(t):
                continue                       # 줄 풀린 표의 주소 칸 하나로 끊기지 않게 (D-182 H-07)
            return none
        if len(t) >= 3 and near_name_ok(t):
            return _cell_person(lines, i)
    return none


# 표가 한 줄씩 풀린 문서의 칸: 이름 칸 제목, 직위 칸, 전화 칸 제목, 개인 번호
_NAME_CELL = re.compile(r"(?:성\s?명|이\s?름|성함|고객명|담당자(?:명|\s?성명)?|신청인|예금주|수령인|보호자|대표자(?:명)?|작성자|책임자|강사(?:명)?)\s*[:：]?")
_TITLE_CELL = re.compile(r"[가-힣]{0,8}(?:" + _T2 + r")")
_PHONE_CELL = re.compile(r"[가-힣 ]{0,8}(?:전화|전화번호|연락처|내선|직통|휴대폰|핸드폰|번호|TEL|HP)\s*[:：]?|[^가-힣]*0\d{1,2}[-.)\s]\s?\d{3,4}[-.\s]\d{4}", re.I)
_PERSON_NO_CELL = re.compile(_PERSON_NO_LINE.pattern + r"|(?<!\d)\d{2}-\d{2}-\d{6}-\d{2}(?!\d)|(?<!\d)\d{4}-\d{4}-\d{4}-\d{4}(?!\d)|(?<![A-Z])[A-Z]\d{3}[A-Z0-9]\d{4}(?!\d)")


def _cell_person(lines: list, i: int) -> tuple:
    """줄 하나가 통째로 이름 모양일 때 — 위아래 칸을 이어 붙여 한 줄처럼 판단한다 (D-242)"""
    v, up, below = lines[i].strip(), lines[i - 1].strip() if i else "", [x.strip() for x in lines[i + 1:]]
    who = mask_name(v)
    if _NAME_CELL.fullmatch(up):
        return NAME_SURE, NAME_SURE, who
    title = _TITLE_CELL.fullmatch(up) is not None or bool(below) and _TITLE_CELL.fullmatch(below[0]) is not None
    # 앞 행이 전화번호(나 '연락처' 제목)로 끝나고 이 이름으로 새 행이 시작되거나, 사이에 휴대전화·면허번호 칸이 있으면 한 사람의 행
    row = _PHONE_CELL.fullmatch(up) is not None or any(_PERSON_NO_CELL.search(x) for x in below)
    far = _rank_name(v, title, row)
    return max(far, _rank_name(v, title, _beside(" ".join(below)))), far, who


@functools.lru_cache(maxsize=4096)
def _name_line_before_cached(short: bool, lines: tuple, kind: str) -> tuple:
    """앞 줄 판단 — 같은 앞 줄들이면 다시 계산하지 않음 (D-182 L-01)"""
    return _name_line_before(short, [x for x in lines if x is not None], kind)


def _line_link(text: str, s: int, near, kind: str = "") -> tuple:
    """앞 줄의 이름과 이 번호 — (근거 세기, 가린 이름). 번호가 줄 앞머리(칸 이름만 앞에 있음)에 있어야 '바로 옆' (D-242)"""
    head = text[text.rfind("\n", 0, s) + 1: s]
    if kind and (len(head) > 60 or not _BLOCK_LEAD.fullmatch(_CONTACT_VALUE.sub(" ", head))):
        kind = ""
    rank, far, who = _name_line_before_cached(len(text.strip()) <= _CELL_MAX, tuple(near[-6:]), kind)
    if rank != far and not _beside(head):
        rank = far
    return rank, who


@functools.lru_cache(maxsize=256)
def _near_line(x: str) -> str:
    """앞 줄 다듬기 — 한 줄이 뒤의 여섯 줄에서 다시 쓰이므로 한 번만 계산한다 (D-252)"""
    return join_labels(normalize(x))


def _line_person(lines: list, i: int) -> tuple:
    """그 줄이 이름 한 낱말이거나, 이름 모양 낱말 바로 앞뒤에 직위·역할어가 있는가 (D-180) → _name_line_before 와 같은 꼴"""
    t = lines[i].strip()
    if len(t) >= 3 and near_name_ok(t):            # 두 글자 한 줄('원주')은 지명일 수 있어 뺌 (D-182)
        return _cell_person(lines, i)
    return _line_words(t)


@functools.lru_cache(maxsize=8192)
def _line_words(t: str) -> tuple:
    lm = _LABELED_NAME.search(t) or _LABELED_ROLE.search(t)
    v = lm and _labeled_value(t, lm)
    if v and near_name_ok(v.group(1).replace(" ", "")):
        return NAME_SURE, NAME_SURE, _veil_name(v.group(1))
    best = 0, 0, ""
    for x, y, grade, _, who in sentence_names(t):
        r = NAME_SURE if grade != "suspect" or known_name(t[x:y]) else NAME_TITLE
        if r > best[0]:
            best = r, r, who
    if best[0]:
        return best
    for w in _HANGUL_WORD.finditer(t):
        if near_name_ok(w.group(0)) and not _word_here(t, *w.span()):
            around = (t[max(0, w.start() - 6): w.start()] + t[w.end(): w.end() + 6]).replace(" ", "")
            if any(k in around for k in PERSON_TITLES + ROLE_BEFORE + ("담당자", "성명", "이름")):
                r = _rank_name(w.group(0), _title_beside(t, w.start(), w.end()), False)
                if r > best[0]:
                    best = r, r, mask_name(w.group(0))
    return best


class Detector:
    _accepts_raw_cells = True

    def __init__(self, enabled=None, custom_keywords=None, neg_keywords=None, value_key: bytes = b""):
        from .settings import ALL_TYPES, DEFAULT_OFF
        keys = set(enabled) if enabled is not None else {t for t in ALL_TYPES if t not in DEFAULT_OFF}
        self.types = [t for t in TYPES if t.id in keys]
        self.enabled = keys
        self.custom = custom_keywords or {}
        self._kwre: dict = {}
        self._kw_pairs: dict = {}
        self._hdr_kw: dict = {}
        # 사용자가 정한 '오탐 문맥 단어' — 값 바로 앞(20자)이나 열 제목에 있으면 그 값은 검출하지 않는다 (D-31)
        words = [w.strip().lower() for w in (neg_keywords or []) if w and w.strip()]
        self.neg_re = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))) if words else None
        self.value_key = value_key
        self.dropped = collections.Counter()   # 문맥으로 뺀 후보 사유별 개수 (D-142 — 값은 남기지 않음)
        self.loose: dict = {}                  # 방금 검사한 글의 표지·붙임표 없는 13자리 (위치 → 판단 재료, loose13 이 셈, D-241)

    def fingerprint(self, tid: str, value: str) -> str:
        """값 지문(HMAC). 비밀키가 없으면 빈 글자."""
        if not self.value_key:
            return ""
        from .actions import value_hash
        return value_hash(self.value_key, tid, value)

    def _user_neg(self, text: str, s: int, header_at) -> bool:
        if self.neg_re is None:
            return False
        win = text[max(0, s - 20): s].lower()
        hdr = (header_at(s) or "").lower()
        return bool(self.neg_re.search(win) or (hdr and self.neg_re.search(hdr)))

    def _kw(self, tid, base, low, hdr) -> bool:
        rx = self._kwre.get(tid)
        if rx is None:
            words = list(base) + list(self.custom.get(tid, []))
            rx = self._kwre[tid] = re.compile("|".join(re.escape(w.lower()) for w in sorted(words, key=len, reverse=True)))
        if rx.search(low) is not None:
            return True
        if not hdr:
            return False
        hit = self._hdr_kw.get((tid, hdr))           # 열 제목은 모든 행이 같음 — 한 번만 판정 (D-213)
        if hit is None:
            if len(self._hdr_kw) > 4096:
                self._hdr_kw.clear()
            hit = self._hdr_kw[(tid, hdr)] = rx.search(hdr) is not None
        return hit

    def _gates(self, text: str, cells, has_digit: bool, hdr_low: Optional[str] = None) -> dict:
        """사전 필터 (설계서 5.5): 항목별 필수 조건이 없으면 그 항목의 정규식을 돌리지 않는다."""
        low = text.lower()
        d4 = has_digit and _D4.search(text) is not None
        if cells and d4:
            hdr = hdr_low if hdr_low is not None else " ".join(c[-1] for c in cells if c[-1]).lower()
        else:
            hdr = ""
        d5 = d4 and _D5.search(text) is not None
        d6 = d5 and _D6.search(text) is not None     # 주민·외국인·운전면허번호는 숫자 6자리가 이어진 부분이 꼭 있음
        id13 = d6 and _ID13_ANY.search(text) is not None
        region = _REGION_ANY.search(text) is not None
        return {
            "rrn": id13, "frn": id13, "driver": d6 and _DRIVER_ANY.search(text) is not None, "bizno": d5, "corp": id13,
            "health": d5 and self._kw("health", HEALTH_KW, low, hdr), "card": d4,
            "mobile": d4 and ("01" in text or "82" in text), "tel": d4 and ("+82" in text or _TEL_ANY.search(text) is not None), "vehicle": d4,
            "passport": d4 and _PASSPORT_ANY.search(text) is not None,
            "account": d4 and self._kw("account", ACCOUNT_KW + tuple(BANKS), low, hdr),
            "birth": has_digit and (self._kw("birth", BIRTH_KW, low, hdr) or ("생" in text and _BORN_ANY.search(text) is not None)),     # 두 자리 연도(88.07.14)는 4자리 숫자가 없음 (D-163)
            "email": "@" in text,
            "d6": d6,
            "address": region or _ADDR_LABEL_ANY.search(text) is not None
                       or ("주소" in hdr) or ("배송" in hdr) or ("거주" in hdr),
            "name": _NAME_ANY.search(text) is not None,
            "password": _PW_ANY.search(low) is not None or "PW" in text,
            "other_id": _OTHER_ANY.search(text) is not None,
            "ip": (has_digit and text.count(".") >= 3) or text.count(":") >= 2,
            "mac": text.count(":") >= 5 or text.count("-") >= 5 or (text.count(".") >= 2 and ("mac" in low or "mac" in hdr or "물리" in text or "맥 주소" in text)),     # 점 형식 (D-163·D-167)
            "geo": d4 and _GEO.search(text) is not None,
        }

    def scan(self, text: str, header_at: Optional[Callable[[int], str]] = None, cells=None, near=None,
             hdr_low: Optional[str] = None, lot_hdr: str = "") -> list[Finding]:
        """레코드 하나를 검사한다. header_at(pos) → 그 위치의 열 제목, cells → [(start, end, ..., header)]"""
        self.loose = {}
        out = self._scan(text, header_at, cells, near, hdr_low, lot_hdr)
        if cells or not text:
            return out
        nt = normalize(text)                       # 전각 숫자·NBSP 로 띄운 꼴도 (D-167)
        if " " not in nt or _SPACED_DIGITS.search(nt) is None:
            return out
        kept, self.dropped = self.dropped, None    # 두 번째 검사의 뺀 사유는 다시 세지 않음 (D-167)
        loose = self.loose
        try:
            return out + self._scan_spaced(nt, header_at, near, lot_hdr, out)
        finally:
            self.dropped, self.loose = kept, loose

    def _scan_spaced(self, t: str, header_at, near, lot_hdr, found) -> list[Finding]:
        """'0 1 0 2 3 4 5 …'처럼 숫자를 한 글자씩 띄운 구간(PDF 글자 간격·받아쓰기)은 빈칸을 지운 사본을 한 번 더 검사해
        위치를 원문으로 되돌린다. 설문 응답 같은 한 자리 숫자 나열과 구분되지 않아 그 항목의 문맥 표지가 있을 때만
        (휴대전화는 010 식별번호가 뚜렷해 표지 없이도) 남긴다 (D-165, KDPII 표기 변형)."""
        mp, parts, last = [], [], 0
        runs = []
        for r in _SPACED_DIGITS.finditer(t):
            parts.append(t[last:r.start()]); mp.extend(range(last, r.start()))
            for i in range(r.start(), r.end()):
                if t[i] != " ":
                    parts.append(t[i]); mp.append(i)
            runs.append((r.start(), r.end())); last = r.end()
        parts.append(t[last:]); mp.extend(range(last, len(t)))
        mp.append(len(t))
        col = "".join(parts)
        hdr = header_at or (lambda pos: "")
        extra = []
        for f in self._scan(col, lambda p: hdr(mp[min(p, len(mp) - 1)]), None, near, None, lot_hdr):
            if f.type_id not in _SPACED_TYPES:
                continue
            st, en = mp[f.start], mp[f.end - 1] + 1
            if not any(a <= st and en <= b for a, b in runs) or any(g.start < en and st < g.end for g in found):
                continue
            if f.type_id != "mobile" and not any(e.startswith(("문맥 키워드", "열 제목", "표지어")) for e in f.evidence):
                continue
            extra.append(replace(f, start=st, end=en, evidence=list(f.evidence) + ["글자 사이 빈칸을 붙여 읽음"]))
        return extra

    def _scan(self, text: str, header_at: Optional[Callable[[int], str]] = None, cells=None, near=None,
              hdr_low: Optional[str] = None, lot_hdr: str = "") -> list[Finding]:
        if not text or not text.strip():
            return []
        text = join_labels(normalize(text))
        header_at = header_at or (lambda pos: "")
        has_digit = _DIGIT.search(text) is not None
        has_star = "*" in text
        near = [_near_line(x) for x in (near or []) if x] if not cells else []
        broken = None                                # 두 줄로 끊긴 주민번호 (뒷자리 시작, 전체 값) — 값 지문은 전체 값으로 (D-199)
        ctx = Ctx(text, header_at, self.custom, " ".join(near[-2:]), self._kw_pairs)
        ctx.near_lines = near[-2:]
        ctx.dropped = self.dropped
        ctx.lot_hdr = lot_hdr or ""
        ctx.cells = cells
        ctx.hdr_all = " ".join(c[-1] for c in cells if c[-1]) if cells else ""    # 행의 열 제목 전체 (D-189 업체 목록 판단)
        cands = []   # (grade_order, rank, -len, type_id, start, end, grade, evidence, masked)
        mrrn: dict = {}                              # 가린 주민·외국인번호 (시작, 끝) → 종류 (D-82)
        if has_star:
            for i, p in enumerate(MASKED_PATTERNS):
                for m in p.finditer(text):
                    if i == 0:                           # 주민·외국인번호 모양: 남은 앞자리를 검증, 아니면 가린 값으로도 보지 않음
                        kind = masked_rrn_kind(m.group(0), text, m.start())
                        if kind is None:
                            continue
                        mrrn[(m.start(), m.end())] = kind
                    shown = m.group(0)
                    if i == 0:                           # 결과에는 월·일도 가려 적음 ('79****-1******') — 생년월일이 결과에 남지 않게
                        shown = re.sub(r"^(\d{2})\d{4}", r"\1****", shown)
                    cands.append((9, 0, -(m.end() - m.start()), "masked", m.start(), m.end(), None,
                                  ["일부가 이미 가려진 값"], shown))
            if mrrn and "name" in self.enabled:          # 가린 번호 바로 앞뒤의 이름 ('홍길동 790908-1******')
                for (ms, me) in mrrn:
                    for mm_ in (_NAME_BEFORE.search(text, max(0, ms - 12), ms), _NAME_AFTER.match(text, me)):
                        if mm_ and near_name_ok(mm_.group("n")):
                            ns, ne = mm_.span("n")
                            cands.append((GRADE_ORDER["likely"], -TYPE_MAP["name"].rank, -(ne - ns), "name", ns, ne, "likely",
                                          ["가린 주민등록번호 바로 옆", "성씨·이름 글자 일치"], mask_name(mm_.group("n"))))
        has_hangul = _HANGUL.search(text) is not None
        ex_spans, ex_maybe = None, True
        if has_digit or "@" in text or has_hangul:
            gate = self._gates(text, cells, has_digit, hdr_low)
            for t in self.types:
                if (t.needs_digit and not has_digit) or not gate.get(t.id, True):
                    continue
                pat = t.pattern
                if t.id == "driver" and not gate["address"]:      # 지역 이름이 없으면 숫자 형식만
                    pat = DRIVER_DIGITS
                elif t.id == "address":
                    pat = _AddrPattern
                extra = list(IPV6.finditer(text)) if t.id == "ip" and text.count(":") >= 2 else []
                rej = [False]                  # 이 유형의 '방금 후보가 떨어짐' 표시 (스레드마다 따로)
                for m in _cands(pat, text, extra, rej):
                    try:
                        r = t.check(m, ctx)
                    except Exception as e:      # 검증 하나의 오류로 파일 전체를 '열 수 없음'으로 잃지 않게 — 형식만 맞은 '의심'으로 남김 (D-163)
                        r = ("suspect", [f"형식 일치 — 검증 중 오류({type(e).__name__})로 확인 못 함"], "*" * min(len(m.group(0)), 12))
                    if not r:
                        rej[0] = True
                        continue
                    grade, ev, masked = r
                    if t.id in _COLUMN_TYPES:                # 형식·검증까지 맞은 후보만 (속도)
                        why, low_why = _column_why(ctx, t.id, m, bool(cells))
                        if why:
                            rej[0] = True
                            _drop(ctx, why)
                            if ctx.loose and ("\t" not in m.group(0) or ctx.header(m.start())):
                                ctx.loose.pop(m.span(), None)      # 열 제목·소수점으로 가려낸 것은 묶음 판단(D-241)에 셀 필요가 없음
                            continue
                        if low_why:
                            grade, ev = "suspect", list(ev) + [low_why]
                    s, e = m.span(t.group)
                    cands.append((GRADE_ORDER[grade], -t.rank, -(e - s), t.id, s, e, grade, ev, masked))
        if has_digit:
            if near:
                c = self._rrn_broken(text, near)
                if c:
                    cands.append(c)
                    broken = (c[4], _RRN_HEAD.search(near[-1]).group(1) + text[c[4]: c[5]])
            if gate["d6"] and "birth" in self.enabled and "-" in text:
                cands.extend(_rrn_front7(text, header_at))
        # 줄 전체가 이름이고 바로 앞 줄(두 글자 이름) 또는 앞 두 줄 안(세·네 글자)에 직위어가 있으면 성명 (D-36)
        if near and "name" in self.enabled:
            val = text.strip()
            if near_name_ok(val):
                for dist, prev in enumerate(reversed(near[-2:]), 1):
                    if dist == 2 and len(val) == 2:
                        break
                    kw = next((w for w in ROLE_WORDS if w in prev.replace(" ", "")), None)
                    if kw:
                        s0 = text.index(val)
                        cands.append((GRADE_ORDER["likely"], -TYPE_MAP["name"].rank, -len(val), "name", s0, s0 + len(val),
                                      "likely", [f"{'바로 ' if dist == 1 else ''}앞 줄 표지어 '{kw}'", "성씨·이름 글자 일치"],
                                      mask_name(val)))
                        break
        # 문장 속 이름 (D-61): 같은 줄에 연락처(휴대전화·전화·이메일)가 있으면 '가능성 높음'
        sn_up = []
        if "name" in self.enabled:
            for s, e, grade, ev, masked in sentence_names(text):
                if grade == "suspect":
                    sn_up.append(len(cands))           # 연락처가 남으면 '가능성 높음'으로 — 판단은 거르기·일반전화 정리 뒤 (D-182)
                cands.append((GRADE_ORDER[grade], -TYPE_MAP["name"].rank, -(e - s), "name", s, e, grade, ev, masked))
        if cells:
            for tid, s, e, grade, ev, masked in header_cells(text, cells):
                if tid in self.enabled:
                    if tid == "other_id":
                        # '회원번호' 열의 검증번호 맞는 주민번호 — '기타 식별번호'에 가려지지 않게 (외부 검토, D-194 보완)
                        i = next((i for i, c in enumerate(cands) if c[3] in ("rrn", "frn") and c[4] < e and s < c[5]
                                  and "검증번호 일치" in c[7]), None)
                        if i is not None:
                            c = cands[i]
                            if c[6] == "suspect":
                                cands[i] = (GRADE_ORDER["likely"],) + c[1:6] + ("likely",) + c[7:]
                            continue
                    cands.append((GRADE_ORDER[grade], -TYPE_MAP[tid].rank, -(e - s), tid, s, e, grade, ev, masked))
        # 예시 문맥·영문 식별자 안의 값은 이름 연결·연락처 판단에 쓰기 전에 뺀다 — 뺀 값이 같은 줄 기관 번호를 살리지 않게 (D-182)
        blocked = []
        if cands:
            ex_maybe = _EX_QUICK.search(text) is not None          # 예시 표지 글자가 아예 없으면 정규식을 돌리지 않음 (L-01)
            url_tail = near[-1] if near and not cells else ""     # 바로 앞 줄 — 웹 주소가 줄바꿈으로 끊긴 경우 (D-186)
            ex_spans = example_line_spans(text) if ex_maybe and "\n" in text and _example_word_in(text) else None
            keep, up2 = [], []
            for i, c in enumerate(cands):
                why = None if c[3] == "masked" else self._ctx_why(text, c[4], c[5], c[3], header_at, ex_spans, ex_maybe, url_tail)
                if why:
                    blocked.append((c[4], c[5], c[0], c[1]))
                    ctx.loose.pop((c[4], c[5]), None)
                    if self.dropped is not None:
                        self.dropped[why] += 1
                    continue
                if i in sn_up:
                    up2.append(len(keep))
                keep.append(c)
            cands, sn_up = keep, up2
        if any(c[3] == "tel" and TEL_NEED_NAME in c[7] for c in cands):
            cands = self._tel_with_name(cands, text, cells, near, ctx.loose)
        if any(c[3] == "email" and EMAIL_NEED_LINK in c[7] for c in cands):
            cands = self._email_with_link(cands, text, cells, near, ctx.loose)
        if any(c[3] in QUASI_TYPES for c in cands):
            cands = self._quasi_with_link(cands, text, cells, near, ctx.loose)
        if sn_up and any(c[3] in ("mobile", "tel", "email") for c in cands):
            ids = {id(cands[i]) for i in sn_up if i < len(cands)}
            cands = [(GRADE_ORDER["likely"], c[1], c[2], c[3], c[4], c[5], "likely", c[7][:-1] + ["같은 줄에 연락처"], c[8])
                     if id(c) in ids else c for c in cands]
        if "name" in self.enabled and has_hangul:                # 연결 판단이 모두 끝난 뒤 — 다른 항목의 등급을 바꾸지 않게 (D-214)
            ids = [(c[4], c[5], TYPE_MAP[c[3]].name, (c[4], c[5]) in ctx.loose) for c in cands if c[3] in ("rrn", "frn") and c[6] != "suspect"]
            ids = [x for x in ids if not (x[3] and " " in text[x[0]: x[1]])]        # '250315 3012341' — 날짜와 금액일 수 있음 (D-241)
            for s, e, why in adjacent_names(text, [(c[4], c[5]) for c in cands if c[3] == "mobile"], header_at,
                                             [(c[4], c[5]) for c in cands if c[3] == "name"], ids):
                if self._ctx_why(text, s, e, "name", header_at, ex_spans, ex_maybe, None) is None:
                    cands.append((GRADE_ORDER["suspect"], -TYPE_MAP["name"].rank, -(e - s), "name", s, e, "suspect",
                                  [why, "성씨·이름 글자 일치", SHAPE_ONLY], mask_name(text[s:e])))
        # 겹치면 등급 높은 것 → 순위 높은 것 → 긴 것 하나만 (3.1)
        cands.sort(key=lambda c: (-c[0], -c[1], c[2]))
        taken = _Spans()
        out: list[Finding] = []
        global _vh_fn
        if self.value_key and _vh_fn is None:
            from .actions import value_hash as _fn
            _vh_fn = _fn
        vkey = self.value_key
        for o0, o1, _, tid, s, e, grade, ev, masked in cands:
            if taken.hit(s, e):
                continue
            if blocked and any(s < be and bs < e and (bo, br) >= (o0, o1) for bs, be, bo, br in blocked):
                continue                                # 뺀 예시·식별자 값보다 낮은 순위의 겹친 후보도 내지 않음 (전과 같게)
            taken.add(s, e)
            if tid == "masked":
                out.append(Finding("masked", TYPE_NAMES["masked"], "", None, masked, ev, s, e))
            else:
                if self._user_neg(text, s, header_at):
                    continue
                t = TYPE_MAP[tid]
                f = Finding(tid, t.name, t.category, grade, masked, list(ev), s, e, priority=t.rank)
                if vkey:
                    f.vh = _vh_fn(vkey, tid, broken[1] if broken and broken[0] == s and tid in ("rrn", "frn") else text[s:e])
                out.append(f)
        if len(out) > 1:
            out.sort(key=lambda f: f.start)
        if mrrn:
            out = self._masked_rrn_with_partner(out, mrrn, text)
        self.loose = ctx.loose
        return out

    def _rrn_broken(self, text: str, near: list):
        """줄이 바뀌며 끊긴 주민·외국인번호 — 앞 줄 끝 '850315-' + 이 줄 처음 '1234567' (D-197).
        붙임표가 어느 한쪽에 있고 검증번호까지 맞을 때만. 위치는 이 줄의 뒷자리로 적는다."""
        b = _RRN_TAIL.match(text)
        a = _RRN_HEAD.search(near[-1]) if b else None
        if not a or bool(a.group(2)) == bool(b.group(1)):
            return None
        d = a.group(1) + b.group(2)
        foreign = d[6] in "5678"
        tid = "frn" if foreign else "rrn"
        if tid not in self.enabled or not (frn_checksum(d) if foreign else rrn_checksum(d)):
            return None
        # 두 줄을 이어 한 줄일 때와 같은 판정을 거침 — 예시·웹 주소·문서번호·법인번호 등을 똑같이 뺌 (D-199)
        head = near[-1][: a.start(1)]
        if _RRN_HEAD_BAD.search(head):
            return None
        one = next((f for f in self._scan(head + d[:6] + "-" + d[6:] + text[b.end(2):], None, None, near[:-1])
                    if f.type_id == tid and f.start == len(head)), None)
        if one is None:
            return None
        birth = _birth_from_rrn(d)
        label = any("주민" in x or "외국인등록" in x for x in near[-2:])
        if birth is None or date.today().year - birth.year > 105 or any(_has_corp_label(x) for x in near[-2:]):
            return None
        grade = "suspect" if one.grade == "suspect" else "sure" if label else "suspect" if corp_checksum(d) else "likely"     # 표지 없이 법인번호 검증식도 맞으면 '의심'
        s, e = b.span(2)
        return (GRADE_ORDER[grade], -TYPE_MAP[tid].rank, -(e - s), tid, s, e, grade,
                ["앞 줄 끝 6자리와 이어짐", "생년월일 유효", "검증번호 일치"] + (["앞 줄 표지어 '주민·외국인등록번호'"] if label else []),
                mask_rrn(d[:6] + "-" + d[6:]))

    def _ctx_why(self, text: str, s: int, e: int, tid: str, header_at, ex_spans=None, ex_maybe=True, url_tail=None) -> Optional[str]:
        """예시 문맥·영문 식별자 안이면 뺀 사유 (D-179, D-182)"""
        if tid not in ("ip", "mac", "email") and ":" in text and identifier_token(text, s):
            return "URN 등 영문 식별자 안의 번호"
        if ex_maybe and (example_context(text, s, e) or (ex_spans and any(a <= s < b for a, b in ex_spans))):
            return "예시 문맥(작성 예로 든 값)"
        h = header_at(s)
        if h and _example_hdr(h):
            return "예시 문맥(작성 예로 든 값)"
        if url_tail is not None and url_continuation(text, s, e, url_tail):
            return "줄바꿈으로 이어진 웹 주소 안의 숫자"
        return None

    def _row_rank(self, cands, text: str, cells, skip=()) -> int:
        """표의 같은 행에 있는 이름의 근거 세기 — '성명' 열이나 표지 있는 이름이면 표지, 문장 속 이름(직위·호칭)이면 직위 (D-242)"""
        if cells is None:
            return 0
        if _row_name_cell(text, cells):
            return NAME_SURE
        return max((r for _, _, r in self._named(cands, text, skip)), default=0)

    @staticmethod
    def _named(cands, text: str, skip=()) -> list:
        """이름 검출 [(시작, 끝, 근거 세기)] — '의심'은 직위·역할어·호칭만 보고 찾은 문장 속 이름"""
        return [(c[4], c[5], NAME_SURE if c[6] != "suspect" or known_name(text[c[4]: c[5]]) else NAME_TITLE)
                for i, c in enumerate(cands) if c[3] == "name" and i not in skip]

    @staticmethod
    def _id_near(cands, s0: int, loose, types=_PERSON_ID_TYPES) -> tuple:
        """150자 안의 개인 번호 → (항목, 믿을 만한가). 그 번호인지부터 확실하지 않은 값('의심'이거나 표지·붙임표 없는 13자리)은
        옆 항목의 등급을 올리는 근거로 쓰지 않는다 — 날짜와 금액일 수 있음 (D-241·D-242)"""
        weak = None
        for n in cands:
            if n[3] in types and abs(n[4] - s0) <= 150 and TEL_NEED_NAME not in n[7]:
                if n[6] != "suspect" and (n[4], n[5]) not in loose:
                    return n[3], True
                weak = weak or n[3]
        return weak, False

    def _tel_with_name(self, cands: list, text: str, cells, near, loose=()) -> list:
        """개인 표지 없는 일반전화는 특정 사람과 '명시적으로 연결'될 때만 남긴다 (D-180·D-181, 사용자 판정 기준 2026-12-15).
        연결: ⓐ 같은 줄에서 이름과 번호 사이에 다른 번호가 없음(이름이 앞 80자 또는 뒤 20자 안) ⓑ 바로 앞 줄이 이름 한 줄이나
        '직위+이름' 줄 ⓒ 표의 같은 행(칸 정보가 있는 행에 이름, 또는 같은 줄에 휴대전화·주민·카드 같은 개인 번호)
        ⓓ 짧은 칸이 이어지는 표 모양(표 칸이 한 줄씩 풀린 문서)에서 앞 여섯 줄 안의 이름 한 줄.
        연결되면 '가능성 높음' — 담당자·주무관 같은 업무 표지가 있으면 근거에 '담당자 업무 연락처'를 적는다.
        이름의 근거가 모양뿐이고 번호와 떨어져 있거나, 함께 있는 개인 번호가 '의심'이면 '의심'까지만 (D-242)."""
        row_rank = self._row_rank(cands, text, cells)
        if cells is not None and not row_rank and "name" not in self.enabled and any(t == "name" for t, *_ in header_cells(text, cells)):
            row_rank = NAME_SURE
        other = set()
        if cells and _COURSE_HDR.search(" ".join(c[-1] for c in cells if c[-1])):     # 강좌·기관 표의 강사·위원은 연락처 주인으로 단정하지 않음 (D-197·D-199)
            other = {i for i, c in enumerate(cands) if c[3] == "name" and c[7] and c[7][0].startswith("열 제목")
                     and _OTHER_ROLE_HDR.search(c[7][0]) and not NAME_HEADER.search(c[7][0])}
            if other and row_rank:
                row_rank = self._row_rank(cands, text, cells, other)
        named = self._named(cands, text, other)
        line = None                                     # 앞 줄 판단은 글 하나에 한 번만 (D-182 L-01)
        word_spans, labeled = None, ()
        out = []
        for c in cands:
            if c[3] != "tel" or TEL_NEED_NAME not in c[7]:
                out.append(c)
                continue
            ev = [x for x in c[7] if x != TEL_NEED_NAME]
            s0, e0 = c[4], c[5]
            pid, strong = self._id_near(cands, s0, loose)
            if not row_rank and word_spans is None:     # 표 행에 이미 이름이 있으면 이름 모양 낱말을 찾지 않음 (D-187, GPT 검토 성능 제안)
                word_spans, labeled = _row_words(text, cells)
                if other:                               # 강사 이름은 낱말로도 이어 보지 않음
                    word_spans = [w for w in word_spans if not any(cands[i][4] <= w[0] and w[1] <= cands[i][5] for i in other)]
                adr = [(n[4], n[5]) for n in cands if n[3] == "address"]      # 주소로 잡힌 구간 안의 '성남시'·'정자동' 은 이름이 아님 (D-192)
                if adr:
                    word_spans = [w for w in word_spans if not any(a <= w[0] and w[1] <= b for a, b in adr)]
            tel_hdr = next((x[-1] for x in cells if x[0] <= s0 < x[1]), "") or "" if other else ""
            sure_words = [w for w in word_spans or () if not _dong_name(text[w[0]: w[1]])]
            rank, who = (row_rank, "") if row_rank else _name_link(text, s0, e0, named, sure_words, labeled)
            if rank < NAME_SURE and other and _ROLE_TEL_HDR.search(tel_hdr):
                rank, who = NAME_SURE, ""
            lrank, lwho = 0, ""
            if rank < NAME_KNOWN and not (pid and strong) and near and not cells:
                if line is None:
                    line = _line_link(text, s0, near, "tel")
                lrank, lwho = line
            g = "likely"
            if rank >= NAME_KNOWN:
                where = _name_reason(rank, who, "번호와")
            elif pid and strong:
                where = f"같은 행·기록에 {TYPE_MAP[pid].name}"
            elif lrank >= NAME_KNOWN:
                where = _name_reason(lrank, lwho, "번호와", True)
            elif rank or lrank:
                g, where = "suspect", _shape_reason(who or lwho, "번호와", not rank)
            elif pid:
                g, where = "suspect", _weak_id_reason(pid)
            else:
                where = None
            if where is None and len(sure_words) < len(word_spans or ()) and _name_link(text, s0, e0, named, word_spans, labeled)[0]:
                out.append((GRADE_ORDER["suspect"], c[1], c[2], c[3], c[4], c[5], "suspect",
                            ev + ["옆의 낱말이 동 이름과 같음 — 사람 이름인지 확인 필요"], c[8]))       # '임학동 032-…' (D-199)
                continue
            if where is None and other and not _SHARED_TEL_HDR.search(tel_hdr):     # 강사 개인 번호인지 강좌 문의번호인지 알 수 없음 (D-199)
                out.append((GRADE_ORDER["suspect"], c[1], c[2], c[3], c[4], c[5], "suspect",
                            ev + ["같은 행에 강사·위원 이름 — 강좌·기관의 문의번호일 수 있어 확인 필요"], c[8]))
                continue
            if where is None:
                if self.dropped is not None and not any(n[3] != "tel" and n[4] < e0 and s0 < n[5] for n in cands):
                    self.dropped["이름과 이어지지 않은 일반전화(기관·업무 번호로 봄)"] += 1     # 다른 항목으로 잡힌 자리는 세지 않음 (D-182)
                continue
            ev.append(where)
            win = (" ".join(near[-2:]) if near else "") + " " + text[max(0, s0 - 40): s0]
            work = next((k for k in TEL_WORK_WORDS if k in win.replace(" ", "")), None)
            if work:
                ev.insert(len(ev) - 1, f"업무 표지 '{work}'")
                if g != "suspect":
                    ev.append("담당자 업무 연락처(이름과 이어진 업무 전화)")
            if cells and "전송" in text_hdr(cells, s0) and _FAX_KO_HDR.fullmatch(text_hdr(cells, s0)):
                g, ev = "suspect", ev + ["'전송번호' 열 — 팩스 번호일 수 있어 확인 필요"]
            out.append((GRADE_ORDER[g], c[1], c[2], c[3], c[4], c[5], g, ev, c[8]))
        return out

    def _email_with_link(self, cands: list, text: str, cells, near, loose=()) -> list:
        """이메일은 특정인과 이어질 때 개인정보 (D-188): 같은 줄의 이름(사이에 다른 이메일이 없음)·표의 같은 행 이름 → '확실'.
        다만 이름의 근거가 약하면 '가능성 높음'이나 '의심'까지(D-242, NAME_SHAPE 위의 표). 같은 행·기록의 휴대전화·주민번호 등
        개인 번호나 남은 일반전화, 앞 줄의 이름 → '가능성 높음', 혼자면 '의심'(근거: 이메일만 있음). 일반전화 정리(_tel_with_name) 뒤에 부른다."""
        row_rank = self._row_rank(cands, text, cells)
        named = self._named(cands, text)
        word_spans, labeled = None, ()
        line = None
        out = []
        for c in cands:
            if c[3] != "email" or EMAIL_NEED_LINK not in c[7]:
                out.append(c)
                continue
            ev = [x for x in c[7] if x != EMAIL_NEED_LINK]
            s0, e0 = c[4], c[5]
            if not row_rank and word_spans is None:
                word_spans, labeled = _row_words(text, cells)
            pid, strong = self._id_near(cands, s0, loose)
            rank, who = (row_rank, "") if row_rank else _name_link(text, s0, e0, named, word_spans, labeled, between=_EMAIL_LIKE)
            sure = rank == NAME_SURE or (rank == NAME_KNOWN and pid and strong)      # 흔한 이름 + 휴대전화 같은 개인 번호 — 한 사람의 행
            if not (pid and strong):
                tel, tel_ok = self._id_near(cands, s0, loose, ("tel",))
                pid, strong = (tel, tel_ok) if tel_ok or not pid else (pid, strong)
            lrank, lwho = 0, ""
            if rank < NAME_KNOWN and not (pid and strong) and near and not cells:
                if line is None:
                    line = _line_link(text, s0, near, "email")
                lrank, lwho = line
            grade = "suspect"
            if rank >= NAME_KNOWN:
                grade, where = "sure" if sure else "likely", _name_reason(NAME_SURE if sure else rank, who, "이메일과")
            elif pid and strong:
                grade, where = "likely", f"같은 행·기록에 {TYPE_MAP[pid].name}"
            elif lrank >= NAME_KNOWN:
                grade, where = "likely", _name_reason(lrank, lwho, "이메일과", True)
            elif near and not cells and any(_PERSON_NO_LINE.search(x) for x in near[-2:]):
                grade, where = "likely", "바로 앞 줄에 휴대전화·주민번호"       # 양식의 '연락처: 010-…' ⏎ '이메일: …'
            elif rank or lrank:
                where = _shape_reason(who or lwho, "이메일과", not rank)
            elif pid:
                where = _weak_id_reason(pid)
            else:
                where = "이메일만 있음 — 다른 정보와 결합해 특정인을 알 수 있으면 개인정보"
            ev.append(where)
            out.append((GRADE_ORDER[grade], c[1], c[2], c[3], c[4], c[5], grade, ev, c[8]))
        return out

    def _quasi_with_link(self, cands: list, text: str, cells, near, loose=()) -> list:
        """주소·생년월일·차량번호는 그것만으로 특정인을 알기 어려워, 다른 정보와 이어질 때만 원래 등급 — 혼자면 '의심' (D-191,
        사용자 결정 2026-12-21, 개인정보 보호법 제2조제1호 나목). 이어짐: 표의 같은 행 이름·성명 열, 같은 줄의 이름(이름 모양 낱말·
        '성명:' 칸), 같은 행·기록 150자 안의 휴대전화·주민번호·카드·계좌·여권·운전면허·이름과 이어진 일반전화·이메일, 다른 준식별자
        (주소+생년월일처럼 둘 이상이 함께 있으면 결합해 알아볼 수 있음), 바로 앞 줄의 이름·휴대전화·주민번호.
        이름의 근거가 약하면 '가능성 높음'이나 '의심'까지 (D-242, NAME_SHAPE 위의 표)."""
        row_rank = self._row_rank(cands, text, cells)
        named = self._named(cands, text)
        word_spans, labeled = None, ()
        line = None
        out = []
        for c in cands:
            if c[3] not in QUASI_TYPES or c[6] == "suspect":
                out.append(c)
                continue
            s0, e0 = c[4], c[5]
            if not row_rank and word_spans is None:
                word_spans, labeled = _row_words(text, cells)
            pid, strong = self._id_near(cands, s0, loose)
            partner = (pid and strong) or any(
                n is not c and abs(n[4] - s0) <= 150 and (n[3] in ("tel", "email") and n[6] != "suspect" or n[3] in QUASI_TYPES and n[3] != c[3])
                for n in cands)
            rank, who = (row_rank, "") if row_rank else _name_link(text, s0, e0, named, word_spans, labeled, between=_NEVER)
            if rank == NAME_SURE or partner:                  # 근거가 센 이름·개인 번호와 이어짐 — 원래 등급
                out.append(c)
                continue
            above = False
            if near and not cells:
                if any(_PERSON_NO_LINE.search(x) or _PERSON_LABEL_LINE.search(x) for x in near[-2:]):
                    out.append(c)                             # 한 사람의 기록이 줄마다 이어지는 메모·양식
                    continue
                if line is None:
                    line = _line_link(text, s0, near)
                if line[0] == NAME_SURE:
                    out.append(c)
                    continue
                if line[0] > rank:
                    rank, who, above = *line, True
            if rank >= NAME_KNOWN:
                if c[6] == "sure":                            # 이름의 근거보다 높아지지 않게 (D-242)
                    c = (GRADE_ORDER["likely"], c[1], c[2], c[3], c[4], c[5], "likely", list(c[7]) + [_name_reason(rank, who, "값과", above)], c[8])
                out.append(c)
                continue
            why = f"{TYPE_MAP[c[3]].name}만 있음 — 다른 정보와 결합해 특정인을 알 수 있으면 개인정보"
            extra = [_shape_reason(who, "값과", above)] if rank else [_weak_id_reason(pid)] if pid else []
            out.append((GRADE_ORDER["suspect"], c[1], c[2], c[3], c[4], c[5], "suspect", list(c[7]) + extra + [why], c[8]))
        return out

    def _masked_rrn_with_partner(self, out: list, mrrn: dict, text: str) -> list:
        """가린 주민·외국인번호라도 같은 줄·행에 성명·식별정보가 있으면 생년월일·성별로 사람을 알아볼 수 있으므로
        '가려진 값(조치 완료)'이 아니라 생년월일·성별 검출로 센다 (개인정보 보호법 제2조제1호 가·나목, D-82)."""
        if "birth" not in self.enabled:
            return out
        partners = [f for f in out if f.type_id not in ("masked", "birth") and (f.type_id == "name" or f.category in ("A", "B", "C"))
                    and not shape_only_name(f)]
        if not partners:
            return out
        who = "성명" if any(f.type_id == "name" for f in partners) else partners[0].type_name
        t = TYPE_MAP["birth"]
        res = []
        for f in out:
            kind = mrrn.get((f.start, f.end)) if f.type_id == "masked" else None
            if kind is None:
                res.append(f)
                continue
            what = {"national": "주민등록번호", "foreign": "외국인등록번호"}.get(kind, "주민·외국인등록번호")
            g = Finding("birth", t.name, t.category, "likely", f.masked,
                        [f"{what} 뒷자리가 가려졌지만 생년월일" + ("" if kind == "unknown" else "·성별") + "이 남음",
                         f"같은 줄·행에 {who} 함께 있음"], f.start, f.end, priority=t.rank)
            if self.value_key:
                g.vh = _vh_fn(self.value_key, "birth", text[f.start:f.end])
            res.append(g)
        return res
