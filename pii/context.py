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


def _keyword_hits_low(text: str, low: str, w: str, ascii_alnum: bool, spans) -> bool:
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


def sensitive_categories(text: str, dictionary: dict[str, list[str]], spans=()) -> list[tuple[str, str]]:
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
        hit = next((orig for orig, wl, aln in words if wl in low and _keyword_hits_low(text, low, wl, aln, spans)), None)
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
    idents = [f for f in real if f.category in IDENTIFIER_CATS]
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
        for cat, hit in sensitive_categories(text, sensitive, [(f.start, f.end) for f in findings]):
            tags.append(cat)
            for f in real:
                f.sensitive_tags.append(cat)
                f.evidence.append(f"민감정보 동반: {cat} ('{hit}')")
        if tags:
            for f in real:
                f.risk = "매우 높음"
    return {"combo": combo, "types": sorted(types), "sensitive": tags}
