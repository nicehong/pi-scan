"""레코드 단위 결합 판단과 민감정보 표지 (설계서 2.4·2.5)."""
from __future__ import annotations

import os
import re

from .detectors import Finding, shape_only_name
from .legal_basis import CATEGORIES
from .settings import GRADE_ORDER, resource_dir

IDENTIFIER_CATS = {"A", "B", "C"}
RAISE = {"suspect": "likely", "likely": "sure", "sure": "sure"}
KCD = re.compile(r"(?<![A-Za-z0-9])[A-Z]\d{2}(?:\.\d{1,2})?(?![A-Za-z0-9])")
_is_korean_name = None
_SENS_MEMO: tuple = (None, None, ())
_SENS_BY_KEY: dict = {}


def load_sensitive(path: str | None = None) -> dict[str, list[str]]:
    path = path or os.path.join(resource_dir(), "pii", "dictionaries", "sensitive_ko.txt")
    out: dict[str, list[str]] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            cat, words = line.split(":", 1)
            out[cat.strip()] = [w.strip() for w in words.split(",") if w.strip()]
    return out


# ---- 민감정보 낱말이 다른 말의 일부이거나 사람 이야기가 아닌 경우 (D-224, 사용자 제보 2026-12-24)
# '시민안전과'(전과)·'학교회계'(교회)·'편입원서'(입원)·'수질환경'(질환)·'책임신고'(임신)·'전국적'(국적)·'작성당시'(성당) 처럼 낱말 가운데에 낀 것은
# 세지 않는다. 여기 없는 낱말(사용자가 사전에 더한 것 포함)은 전처럼 들어 있기만 하면 인정. 실제 문서 3천여 개에 나온 낱말로 정함
_WORD_OK = {w: re.compile(p) for w, p in {
    "전과": r"(?:(?<![가-힣])|(?<=동종)|(?<=이종)|(?<=폭력)|(?<=마약)|(?<=범죄)|(?<=음주)|(?<=사기)|(?<=절도)|(?<=강도))"
           r"전과(?!목|정|제|하|\s*(?:같|동일|비교|비슷|다르|다른|다름|달리|후\b|대비|\())",
    "수형": r"(?<!특)수형(?!목|태|자원|상)",
    "국적": r"(?<![전다초범])국적",
    "인종": r"(?:(?<![가-힣])|(?<=유색)|(?<=소수)|(?<=혼혈)|(?<=다))인종",
    "민족": r"민족(?!문화|통일|행위|정신|공동체|사관|대표|운동|주의|대학)",
    "임신": r"(?:(?<![가-힣])임신|임신(?!고|탁|청|분|규|용|임|설))",
    "입원": r"(?<![편가수구도유신전투취매삽반출])입원",
    "입당": r"(?<![가-힣])입당(?!시|일|초|사|해)",
    "탈당": r"(?<![가-힣])탈당",
    "당원": r"(?<![담해배식상수건일할병성])당원(?!천)",
    "처방": r"(?<![대조])처방(?!안(?!내)|침|향)",
    "질환": r"질환(?!경|산|원)",
    "상병": r"상병(?!리)",
    "병명": r"(?<![장사])병명(?!단|부|령)",
    "정신과": r"(?:(?<![가-힣])|(?<=신경)|(?<=일반)|(?<=협동)|(?<=사회)|(?<=소아)|(?<=노인)|(?<=병원))정신과",
    "종교": r"(?:(?<![가-힣])|(?<=무)|(?<=타)|(?<=비)|(?<=특정)|(?<=신흥)|(?<=기성))종교",
    "교회": r"(?<![학외])교회(?!계|의실|의록|칙|직)",
    "성당": r"성당(?!시|일|초|사|월|해|분|한)",
    "사찰": r"(?<!전통)사찰(?!림)",
    "성생활": r"(?<![여남양이])성생활",
}.items()}
# 'DNA'·'유전체'는 사람을 검사한 내용일 때만 — 효소·생물 연구 글의 DNA 는 그 줄에 나온 사람의 유전정보가 아님
_GENE_WORDS = {"dna", "유전체"}
_GENE_OK = re.compile(r"(?:dna|유전체)\s*(?:[:|]|.{0,8}?(?:검사|감정|감식|채취|시료|검체|일치|프로필|식별|신원|대조|정보|등록|데이터베이스|db|결과))"
                      r"|(?:친자|신원|혈액|타액|구강|모발).{0,12}(?:dna|유전체)")
_GENE_STUDY = re.compile(r"연구|논문|교수|합성|효소|염기서열|시퀀싱|증폭|개체|품종|균주|미생물|작물|종자|식물|가축|백신")
_GENE_PERSON = re.compile(r"참여자|대상자|피험자|환자|피의자|용의자|본인|친자|수형|유족|보호자")
# 교회·성당·사찰이 주소·위치의 건물 이름이면 그 사람의 신앙이 아님. 신도·직분을 적은 말이 있으면 인정
_PLACE_WORDS = {"교회", "성당", "사찰"}
_FAITH = re.compile(r"(?<![가-힣])(?:신도(?!시|림|심|로)|교인|신자|성도|집사|권사|장로(?!\s*\d)|목사|전도사|신부|수녀|스님|교적|세례)|안수집사|담임목사|부목사|세례명|직분|출석")
_ADDR_BEFORE = re.compile(r"(?:[로길]\s?\d+(?:-\d+)?|\d+-\d+|번지|번길|\d+호|[동리]\s?\d+)[^\n|\t]{0,20}$")
_PLACE_AFTER = re.compile(r"[가-힣]{0,2}\s*(?:앞|옆|뒤|맞은편|건너편|인근|입구|주차장|사거리|삼거리|방면|정류장|부근|근처|주변|부지|신축|공사)")


def _word_ok(text: str, low: str, w: str, i: int, places) -> bool:
    """i 자리의 민감정보 낱말을 그 사람에 관한 것으로 볼 수 있는가. places: 주소 자리들(None = 이 레코드의 식별자가 주소뿐)"""
    ok = _WORD_OK.get(w)
    if ok is not None and ok.match(low, i) is None:
        return False
    if w in _GENE_WORDS:
        a, b = max(0, i - 200), i + 200
        near = low[a:b]
        return any(m.start() <= i - a < m.end() for m in _GENE_OK.finditer(near)) \
            and (_GENE_STUDY.search(near) is None or _GENE_PERSON.search(near) is not None)
    if w in _PLACE_WORDS and _FAITH.search(text) is None:
        if places is None or _PLACE_AFTER.match(text, i + len(w)) or _ADDR_BEFORE.search(text, max(0, i - 60), i):
            return False
        if any(e <= i <= e + 30 and "|" not in text[e:i] and "\n" not in text[e:i] for _, e in places):
            return False
    return True


def _compile_sensitive(dictionary: dict[str, list[str]]):
    """사전 단어와 '상병·진단'을 한 번에 훑는 정규식 거름망(D-132). 걸리지 않는 행은 낱말별 반복 탐색을 건너뛴다."""
    global _SENS_MEMO
    if _SENS_MEMO[0] is dictionary:
        return _SENS_MEMO[1], _SENS_MEMO[2]
    key = tuple((cat, tuple(words)) for cat, words in dictionary.items())
    cached = _SENS_BY_KEY.get(key)
    if cached is None:
        entries = []
        all_words = {"상병", "진단"}
        for cat, words in dictionary.items():
            prepped = []
            for w in words:
                wl = w.lower()
                prepped.append((w, wl, wl.isascii() and wl.isalnum()))
                if wl:
                    all_words.add(wl)
            entries.append((cat, tuple(prepped)))
        gate = re.compile("|".join(re.escape(w) for w in sorted(all_words, key=len, reverse=True)))
        if len(_SENS_BY_KEY) > 16:
            _SENS_BY_KEY.clear()
        cached = _SENS_BY_KEY[key] = (gate, tuple(entries))
    _SENS_MEMO = (dictionary, cached[0], cached[1])
    return cached


def _keyword_hits_low(text: str, low: str, w: str, ascii_alnum: bool, spans, places=()) -> bool:
    """키워드가 검출값(성명 등) 범위와 겹치거나 독립된 세 글자 이름의 일부이면 인정하지 않는다.
    예: 이름 '홍채원' 안의 '홍채'(생체특징) — DECISIONS D-17"""
    global _is_korean_name
    if _is_korean_name is None:
        from .detectors import is_korean_name as _fn
        _is_korean_name = _fn
    start = 0
    wlen = len(w)
    tlen = len(text)
    while True:
        i = low.find(w, start)
        if i < 0:
            return False
        start = i + 1
        j = i + wlen
        if any(i < e and s < j for s, e in spans):
            continue
        # 영문·숫자 키워드(DNA 등)는 앞뒤가 영문·숫자가 아닐 때만 인정 — 'aDNAx' 같은 데이터 조각 제외 (D-36)
        if ascii_alnum:
            if (i > 0 and text[i - 1].isascii() and text[i - 1].isalnum()) or \
               (j < tlen and text[j].isascii() and text[j].isalnum()):
                continue
        if not _word_ok(text, low, w, i, places):
            continue
        # 키워드를 포함한 한글 덩어리가 이름 모양(2~4자, 성씨로 시작)이면 이름으로 본다
        a, b = i, j
        while a > 0 and "가" <= text[a - 1] <= "힣":
            a -= 1
        while b < tlen and "가" <= text[b] <= "힣":
            b += 1
        token = text[a:b]
        if token != text[i:j] and len(token) == 3 and _is_korean_name(token):
            continue
        return True


def _keyword_hits(text: str, word: str, spans) -> bool:
    wl = word.lower()
    return _keyword_hits_low(text, text.lower(), wl, wl.isascii() and wl.isalnum(), spans)


def sensitive_categories(text: str, dictionary: dict[str, list[str]], spans=(), places=()) -> list[tuple[str, str]]:
    """[(범주, 근거 키워드)] — 상병코드는 '상병·진단' 키워드가 있을 때만 근거로 쓴다."""
    if not dictionary or not text:
        return []
    low = text.lower()
    gate, entries = _compile_sensitive(dictionary)
    if gate.search(low) is None:
        return []
    found = []
    diag = "상병" in text or "진단" in text
    kcd_checked = False
    has_kcd = False
    for cat, words in entries:
        hit = next((orig for orig, wl, aln in words if wl in low and _keyword_hits_low(text, low, wl, aln, spans, places)), None)
        if cat == "건강" and diag:
            if not kcd_checked:
                has_kcd = KCD.search(text) is not None
                kcd_checked = True
            if hit is None and has_kcd:
                hit = "상병코드"
            elif hit and has_kcd:
                hit = f"{hit}, 상병코드"
        if hit:
            found.append((cat, hit))
    return found


def apply_record_rules(findings: list[Finding], text: str, record_word: str = "행",
                       sensitive: dict | None = None, use_sensitive: bool = True) -> dict:
    """한 레코드의 검출 목록을 받아 결합 판단·등급 상향·민감정보 표지를 적용한다. 레코드 요약을 돌려준다."""
    # 이름 모양만 보고 찾은 성명(D-214)은 다른 항목의 등급·결합 판단에 쓰지 않는다
    real = [f for f in findings if f.type_id != "masked" and not shape_only_name(f)]
    for f in findings:
        if f.type_id == "name":
            f.risk = CATEGORIES[f.category]["risk"]
    types = {f.type_id for f in real}
    combo = len(types) >= 2
    # 표지 없이 6자리와 7자리가 떨어진 번호(갈래 A, D-241)는 날짜와 금액일 수 있어 사람의 기록이라는 근거로 쓰지 않는다 (D-242)
    idents = [f for f in real if f.category in IDENTIFIER_CATS and f.group[:1] != "A"]
    has_name = any(f.type_id == "name" for f in real)

    for f in real:
        f.combo = combo
        # D·E 항목은 같은 레코드의 성명·A~C 항목과 함께면 한 단계 상향 (2.4)
        if f.category in ("D", "E") and idents:
            partner = "성명" if has_name else idents[0].type_name
            f.grade = RAISE[f.grade]
            f.evidence.append(f"같은 {record_word}에 {partner} 함께 있음")
        # 사업자등록번호: 같은 레코드에 성명·대표자명 → 가능성 높음 (3.2 순위 19)
        if f.type_id == "bizno" and (has_name or "대표자" in text):
            f.grade = "likely" if GRADE_ORDER[f.grade] < GRADE_ORDER["likely"] else f.grade
            f.evidence.append(f"같은 {record_word}에 성명·대표자 함께 있음")
        f.risk = CATEGORIES[f.category]["risk"]
        if f.category == "E" and idents:
            f.risk = "보통"

    tags: list[str] = []
    if use_sensitive and idents and sensitive:
        places = [(f.start, f.end) for f in idents if f.type_id == "address"]
        if len(places) == len(idents):
            places = None                                  # 주소만 있는 줄
        for cat, hit in sensitive_categories(text, sensitive, [(f.start, f.end) for f in findings], places):
            tags.append(cat)
            for f in real:
                f.sensitive_tags.append(cat)
                f.evidence.append(f"민감정보 동반: {cat} ('{hit}')")
        if tags:
            for f in real:
                f.risk = "매우 높음"
    return {"combo": combo, "types": sorted(types), "sensitive": tags}
