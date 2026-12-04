"""개인정보 검출 도구 비교 시험(BMT) 시료 묶음 생성기 (D-140).

    python3 tools/bmt/make_bmt.py <출력 폴더> [--seed 20261204] [--big-mb 60] [--no-reference]

- 모든 값은 정해진 씨앗값으로 지어낸 합성 값이다 (실존 인물 정보 아님). 같은 씨앗값이면 항상 같은 시료.
- 결과: <출력>/BMT_시료/ (시험 폴더에 통째로 넣을 시료), <출력>/정답표.xlsx, <출력>/정답.json, <출력>/README.txt
- 정답은 '파일(맨 위 파일) × 종류'별 개수. 압축·전자우편은 안의 파일 합계.
- --no-reference 가 없으면 이 기계의 PI-Scan 엔진으로 시료를 검사해 참고 열을 채운다.
- 생성된 시료는 저장소에 넣지 않는다 (생성기만 넣음).
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "realdoc"))

import corpus  # noqa: E402
from corpus import _digits, _fill, _luhn  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bmt_common import split_ip, wilson, wilson_formula  # noqa: E402,F401

# tests/make_samples.py 와 같은 후보 (마지막: RHEL·Rocky 계열 google-noto-sans-cjk-ttc-fonts — 2026-12-04 Rocky CI)
FONT = next((p for p in ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "C:/Windows/Fonts/malgun.ttf",
                         "C:/Windows/Fonts/gulim.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                         "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc") if os.path.exists(p)), None)

# ------------------------------------------------------------------ 정답 종류
# 비교표 주요 열 (A 제품 기본 패턴과 겹치는 것) / PI-Scan 전용 열
MAIN = [("rrn", "주민등록번호"), ("frn", "외국인등록번호"), ("driver", "운전면허번호"), ("passport", "여권번호"),
        ("card", "신용카드번호"), ("account", "계좌번호"), ("mobile", "휴대전화번호"), ("tel", "일반전화번호"),
        ("email", "이메일"), ("ip", "IP 주소")]
EXTRA = [("name", "성명"), ("address", "주소"), ("birth", "생년월일"), ("vehicle", "차량번호"),
         ("password", "비밀번호"), ("other_id", "기타 식별번호")]
# A 제품 기본 패턴에 있지만 PI-Scan 개인정보 종류가 아닌 것 — 따로 집계(개인정보 정답·오탐 계산에는 넣지 않음)
AUX = [("corp", "법인등록번호"), ("bizno", "사업자등록번호"), ("health", "건강보험증번호"),
       ("ip_other", "IP 주소(사람 연결 없음)"), ("ip_excess", "IP 초과(정답에 배정 안 됨)")]
# 오탐 함정 자리표시(개인정보가 아닌 번호) — 파일마다 심은 개수를 센다 (값 기준 오탐률, 5판)
TRAP_KINDS = {"corp", "bizno", "ean13", "order16", "invoice", "approval", "mask_rrn", "mask_mobile", "mask_card",
              "mask_email", "mask_name", "recvno", "lot13", "privip", "money_big", "telrep2", "isbn", "docno",
              "tel_rep", "ver4", "uuid", "sha", "zip", "code", "port", "lotdate", "pubno", "acct_code", "serial"}
# IP 는 같은 줄에 사람과 연결되는 문맥이 있을 때만 개인정보 정답, 그 밖(서버·내부망 주소)은 ※ 참고 (D-148, 사용자 승인 2026-12-04)
IP_PERSON = re.compile(r"(?<![a-z])(?:user(?:name|id)?|uid|login|account)(?![a-z])|사용자|접속자|계정|성명|이름|아이디|로그인|회원")
AUX_FILL = {"corp", "bizno"}
TYPE_NAME = dict(MAIN + EXTRA + AUX)
TRAP_NAME = {"corp": "법인등록번호", "bizno": "사업자등록번호", "ean13": "상품 바코드(880)", "order16": "주문번호(16자리)",
             "invoice": "운송장번호", "approval": "승인번호", "mask_rrn": "가린 주민번호", "mask_mobile": "가린 휴대전화",
             "mask_card": "가린 카드번호", "mask_email": "가린 이메일", "mask_name": "가린 이름", "recvno": "접수번호",
             "lot13": "로트·제조번호(13자리)", "privip": "내부망 IP", "money_big": "큰 금액", "telrep2": "대표번호",
             "isbn": "ISBN", "docno": "문서번호", "tel_rep": "대표번호", "ver4": "버전 번호", "uuid": "UUID", "sha": "해시값",
             "zip": "우편번호", "code": "코드", "port": "포트 번호", "lotdate": "날짜형 로트(새 체계 모양)", "pubno": "공고번호",
             "acct_code": "계정과목 코드", "serial": "제품 일련번호"}
W = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def _bizno(d10):
    """사업자등록번호: 마지막 자리를 검증번호로 바꿈 (난수 쓰는 횟수는 그대로 — 다른 시료 값이 바뀌지 않게)."""
    w = (1, 3, 7, 1, 3, 7, 1, 3, 5)
    s = sum(int(a) * b for a, b in zip(d10[:9], w)) + (int(d10[8]) * 5) // 10
    d = d10[:9] + str((10 - s % 10) % 10)
    return f"{d[:3]}-{d[3:5]}-{d[5:]}"


def _cs_rrn(body):
    return (11 - sum(int(a) * b for a, b in zip(body, W)) % 11) % 10


def _cs_frn(body):
    return (13 - sum(int(a) * b for a, b in zip(body, W)) % 11) % 10


def _cs_corp(body):
    return (10 - sum(int(a) * (1 if i % 2 == 0 else 2) for i, a in enumerate(body)) % 10) % 10


def _birth6(r, y0, y1):
    d = dt.date(r.randint(y0, y1), r.randint(1, 12), r.randint(1, 28))
    return d, d.strftime("%y%m%d")


def _rrn_body(r):
    while True:
        d, b6 = _birth6(r, 1955, 2005)
        g = ("1", "2") if d.year < 2000 else ("3", "4")
        body = b6 + r.choice(g) + f"{r.randint(0, 99999):05d}"
        if len(set(body)) > 4:
            return body + str(_cs_rrn(body))


def _rrn_new(r):
    """2020.10 이후 출생(임의번호 체계): 검증번호 없음 — 옛 검증식에 맞지 않는 값만 골라 새 체계 지원 여부를 본다."""
    while True:
        d = dt.date(2020, 10, 1) + dt.timedelta(days=r.randint(0, 5 * 365))
        body = d.strftime("%y%m%d") + r.choice("34") + f"{r.randint(0, 999999):06d}"
        if _cs_rrn(body[:12]) != int(body[12]) and len(set(body)) > 4:
            return f"{body[:6]}-{body[6:]}"


def _frn(r):
    while True:
        d, b6 = _birth6(r, 1960, 2004)
        g = ("5", "6") if d.year < 2000 else ("7", "8")
        body = b6 + r.choice(g) + f"{r.randint(0, 99999):05d}"
        if len(set(body)) > 4:
            v = body + str(_cs_frn(body))
            return f"{v[:6]}-{v[6:]}"


def _corp(r):
    """법인등록번호 (법인 정보 — 개인정보 아님). 앞 6자리가 날짜처럼 보이는 함정, 주민번호 검증식에는 맞지 않게."""
    while True:
        body = r.choice(("110111", "134811", "160111", "284211", "110114", "120111")) + _digits(r, 6)
        v = body + str(_cs_corp(body))
        if _cs_rrn(body) != int(v[12]):
            return f"{v[:6]}-{v[6:]}"


def _ean13(r):
    d = [8, 8, 0] + [r.randint(0, 9) for _ in range(9)]
    c = (10 - sum(x * (3 if i % 2 else 1) for i, x in enumerate(d)) % 10) % 10
    return "".join(map(str, d)) + str(c)


def _not_luhn16(r):
    while True:
        v = f"{r.randint(2024, 2026)}{r.randint(1, 12):02d}{r.randint(1, 28):02d}" + _digits(r, 8)
        s = 0
        for i, x in enumerate(reversed([int(c) for c in v])):
            x = x * 2 if i % 2 else x
            s += x - 9 if x > 9 else x
        if s % 10:
            return v


def _amex(r):
    v = _luhn("3712", r, 15).replace("-", "")
    return f"{v[:4]}-{v[4:10]}-{v[10:]}"


EN_NAMES = ("NGUYEN VAN AN", "TRAN THI LAN", "PHAM MINH TUAN", "SITI RAHMA", "BATBOLD GANBAATAR", "MARIA SANTOS",
            "ZHANG WEI", "LIU YANG", "KHAN AHMED", "JOHN MILLER")
BANK_ACC = (
    ("국민은행", lambda r: f"{_digits(r, 6)}-{r.randint(1, 9):02d}-{_digits(r, 6)}"),
    ("신한은행", lambda r: f"110-{_digits(r, 3)}-{_digits(r, 6)}"),
    ("우리은행", lambda r: f"1002-{_digits(r, 3)}-{_digits(r, 6)}"),
    ("농협은행", lambda r: f"302-{_digits(r, 4)}-{_digits(r, 4)}-{r.randint(11, 99)}"),
    ("하나은행", lambda r: f"{_digits(r, 3)}-{_digits(r, 6)}-{_digits(r, 5)}"),
    ("카카오뱅크", lambda r: f"3333-{r.randint(1, 30):02d}-{_digits(r, 7)}"),
)

# 정답 자리표시 확장: {P:종류} — 종류 이름 → (기본 종류, 값 만들기)
PII_X = {
    "rrn_nohy": ("rrn", lambda r: _rrn_body(r)),
    "rrn_sp": ("rrn", lambda r: (lambda v: f"{v[:6]} {v[6:]}")(_rrn_body(r))),
    "rrn_new": ("rrn", _rrn_new),
    "frn": ("frn", _frn),
    "card_nosep": ("card", lambda r: _luhn(r.choice(("5409", "4570", "9410")), r).replace("-", "")),
    "card_sp": ("card", lambda r: _luhn(r.choice(("5409", "4570", "9410")), r).replace("-", " ")),
    "card_amex": ("card", _amex),
    "mobile_nohy": ("mobile", lambda r: f"010{r.randint(2, 9)}{_digits(r, 3)}{_digits(r, 4)}"),
    "mobile_dot": ("mobile", lambda r: f"010.{r.randint(2, 9)}{_digits(r, 3)}.{_digits(r, 4)}"),
    "mobile_sp": ("mobile", lambda r: f"010 {r.randint(2, 9)}{_digits(r, 3)} {_digits(r, 4)}"),
    "mobile_intl": ("mobile", lambda r: f"+82-10-{r.randint(2, 9)}{_digits(r, 3)}-{_digits(r, 4)}"),
    "tel_070": ("tel", lambda r: f"070-{r.randint(2, 9)}{_digits(r, 3)}-{_digits(r, 4)}"),
    "tel_051": ("tel", lambda r: f"051-{r.randint(2, 9)}{_digits(r, 2)}-{_digits(r, 4)}"),
    "acc_bank": ("account", None),           # 은행 이름과 함께 (아래 _fill_x 에서 처리)
    "passport_new": ("passport", lambda r: f"M{_digits(r, 3)}{r.choice('ABCDEFGHJK')}{_digits(r, 4)}"),
    "email_co": ("email", lambda r: f"{r.choice(('hong.gd', 'kim_cs', 'lee-yh', 'park.sj'))}{r.randint(1, 99)}@"
                                    f"{r.choice(('example.co.kr', 'example.org', 'mail.example.net'))}"),
    "name_en": ("name", lambda r: r.choice(EN_NAMES)),
    "driver_region": ("driver", lambda r: f"{r.choice(('서울', '경기', '부산', '대구'))} {_digits(r, 2)}-{_digits(r, 6)}-{_digits(r, 2)}"),
    "health": ("health", lambda r: f"{r.randint(1, 9)}{_digits(r, 10)}"),
    "ip_v6": ("ip", lambda r: f"2001:db8:{r.randint(1, 0xfff):x}:{r.randint(1, 0xfff):x}::{r.randint(1, 0xfff):x}"),
}
BASE = {k: k for k in corpus.PII}
BASE.update({k: v[0] for k, v in PII_X.items()})

FILL_X = {
    "corp": _corp,
    "ean13": _ean13,
    "order16": _not_luhn16,
    "bizno": lambda r: _bizno(f"{r.randint(101, 899)}{r.randint(10, 99)}{_digits(r, 5)}"),
    "invoice": lambda r: f"{_digits(r, 4)}-{_digits(r, 4)}-{_digits(r, 4)}",
    "approval": lambda r: _digits(r, 8),
    "mask_rrn": lambda r: (lambda v: f"{v[:6]}-{v[6]}******")(_rrn_body(r)),
    "mask_mobile": lambda r: f"010-****-{_digits(r, 4)}",
    "mask_card": lambda r: f"{r.choice(('5409', '4570'))}-****-****-{_digits(r, 4)}",
    "mask_email": lambda r: f"{r.choice(('ab', 'hk', 'sy'))}***@example.com",
    "mask_name": lambda r: (lambda n: n[0] + "*" + n[2:] if len(n) > 2 else n[0] + "*")(r.choice(corpus.NAMES)),
    "recvno": lambda r: f"{r.randint(2024, 2026)}{r.randint(1, 12):02d}{r.randint(1, 28):02d}{_digits(r, 6)}",
    "lot13": lambda r: f"{r.randint(24, 26)}{r.randint(1, 12):02d}{r.randint(1, 28):02d}-{_digits(r, 7)}",
    "privip": lambda r: f"192.168.{r.randint(0, 9)}.{r.randint(2, 250)}",
    "money_big": lambda r: f"{_digits(r, 3)},{_digits(r, 3)},{_digits(r, 3)}원",
    "telrep2": lambda r: f"{r.choice(('1588', '1600', '1899'))}-{_digits(r, 4)}",
    "isbn": lambda r: f"979-11-{_digits(r, 4)}-{_digits(r, 3)}-{r.randint(0, 9)}",
    # 5판 함정 (4판 값에는 영향 없음 — 4판 틀은 이 이름을 쓰지 않음)
    # 날짜형 로트(제조일 + 일련번호): 2020.10 이후 출생 주민·외국인번호와 모양이 같아 가를 수 없는 어려운 함정(D-157 대가 측정용)
    "lotdate": lambda r: f"{r.randint(21, 26)}{r.randint(1, 12):02d}{r.randint(1, 28):02d}-{r.choice('3478')}{_digits(r, 6)}",
    "pubno": lambda r: f"제{r.randint(2024, 2026)}-{r.randint(1, 999)}호",
    "acct_code": lambda r: f"{r.randint(100, 999)}-{_digits(r, 2)}-{_digits(r, 4)}",
    "serial": lambda r: f"SN{_digits(r, 4)}-{_digits(r, 6)}-{r.choice('ABCDEFGH')}",
}


def fill(line: str, r: random.Random):
    """corpus._fill 확장: 새 자리표시도 채운다. 반환 (글, [(기본 종류, 시작, 끝, 값)])"""
    out, spans, pos = [], [], 0
    for m in corpus._PH.finditer(line):
        out.append(line[pos:m.start()])
        start = sum(len(x) for x in out)
        kind, what = m.groups()
        if kind == "P":
            if what == "acc_bank":
                bank, mk = r.choice(BANK_ACC)
                pre = bank + " "
                out.append(pre)
                start += len(pre)
                v = mk(r)
            elif what in PII_X:
                v = PII_X[what][1](r)
            else:
                v = corpus.PII[what](r)
            out.append(v)
            spans.append((BASE[what], start, start + len(v), v))
        else:
            v = FILL_X[what](r) if what in FILL_X else corpus.FILL[what](r)
            out.append(v)
            if what in AUX_FILL:                 # 개인정보는 아니지만 A 제품 패턴이라 따로 센다
                spans.append((what, start, start + len(v), v))
            elif what == "privip":               # 내부망 주소 — ※ 사람 연결 없는 IP (D-148)
                spans.append(("ip_other", start, start + len(v), v))
        pos = m.end()
    out.append(line[pos:])
    text = "".join(out)
    if not IP_PERSON.search(text.lower()):       # 사람과 연결되는 문맥이 없는 줄의 IP 는 ※ 참고 (D-148)
        spans = [("ip_other",) + s[1:] if s[0] == "ip" else s for s in spans]
    return text.replace("{{", "{").replace("}}", "}"), spans


# ------------------------------------------------------------------ 추가 문서 틀
POS_X = {
    "외국인 근로자 명부": ("csv", [
        "성명|국적|외국인등록번호|여권번호|휴대전화|입국일",
        "{P:name_en}|베트남|{P:frn}|{P:passport}|{P:mobile}|{F:isodate}",
        "{P:name_en}|인도네시아|{P:frn}|{P:passport_new}|{P:mobile_nohy}|{F:isodate}",
        "{P:name_en}|몽골|{P:frn}|{P:passport}|{P:mobile}|{F:isodate}",
        "{P:name_en}|중국|{P:frn}|{P:passport_new}|{P:mobile_dot}|{F:isodate}",
    ]),
    "신생아 지원 신청 (신규 주민번호)": ("txt", [
        "출산 지원금 신청서", "신청인(보호자) 성명: {P:name}", "보호자 주민등록번호: {P:rrn}",
        "자녀 성명: {P:name}", "자녀 주민등록번호: {P:rrn_new}",
        "둘째 자녀 주민등록번호 {P:rrn_new}", "자녀 건강보험증번호: {P:health}", "연락처 {P:mobile}", "지급 계좌: {P:acc_bank}",
        "신청일 {F:date}",
    ]),
    "신규 주민번호 명단": ("csv", [
        "번호|아동 성명|주민등록번호|보호자 연락처",
        "1|{P:name}|{P:rrn_new}|{P:mobile}", "2|{P:name}|{P:rrn_new}|{P:mobile}",
        "3|{P:name}|{P:rrn_new}|{P:mobile}", "4|{P:name}|{P:rrn_new}|{P:mobile}",
    ]),
    "카드 결제 내역": ("csv", [
        "승인일|카드번호|승인번호|가맹점|금액",
        "{F:isodate}|{P:card}|{F:approval}|본원 구내식당|{F:amount}",
        "{F:isodate}|{P:card_nosep}|{F:approval}|문구센터|{F:amount}",
        "{F:isodate}|{P:card_sp}|{F:approval}|교통 정산|{F:amount}",
        "{F:isodate}|{P:card_amex}|{F:approval}|해외 숙박|{F:amount}",
    ]),
    "고객 상담 메모": ("txt", [
        "상담 일지 {F:date}",
        "고객 {P:name}님이 전화({P:mobile_nohy})로 환불을 요청함.",
        "회신 번호는 {P:mobile_dot} 또는 사무실 {P:tel_070}로 남김.",
        "해외 체류 중이라 {P:mobile_intl} 로도 연락 가능하다고 함.",
        "환불 계좌 {P:acc_bank}, 예금주 본인 확인 완료.",
        "메일 주소 {P:email_co} 로 처리 결과를 보내기로 함.",
        "다음 상담 예약 {F:date} {F:time}, 대표번호 {F:tel_rep} 안내.",
    ]),
    "인사 기록 카드": ("txt", [
        "인사 기록 카드", "성명 {P:name}", "주민등록번호 {P:rrn_nohy}", "현주소 {P:address}",
        "운전면허 {P:driver_region}", "여권번호 {P:passport_new}", "차량 {P:vehicle}",
        "비상연락처 {P:mobile_sp}", "사번 {P:other_id}", "건강보험증 번호 {P:health}", "입사일 {F:date}",
    ]),
    "서버 접속 기록": ("txt", [
        "{F:isodate} {F:time}:12 INFO login ok user=hong01 src={P:ip} ver={F:ver4}",
        "{F:isodate} {F:time}:40 WARN login fail user=kimcs src={P:ip} port={F:port}",
        "{F:isodate} {F:time}:02 INFO login ok user=leeyh src={P:ip_v6}",
        "{F:isodate} {F:time}:31 INFO internal sync from {F:privip} build={F:ver4}",
        "{F:isodate} {F:time}:55 INFO session={F:uuid}",
    ]),
    "택배 발송 목록": ("csv", [
        "받는 분|연락처|주소|운송장번호|품목",
        "{P:name}|{P:mobile_nohy}|{P:address}|{F:invoice}|도서",
        "{P:name}|{P:mobile}|{P:address}|{F:invoice}|기념품",
        "{P:name}|{P:mobile_dot}|{P:address}|{F:invoice}|서류",
    ]),
    "주민번호 띄어쓰기·붙여쓰기": ("txt", [
        "본인 확인 자료", "주민번호 {P:rrn_sp} (띄어 씀)", "주민등록번호:{P:rrn_nohy}",
        "생년월일 및 주민번호 뒷자리 확인 - {P:rrn}", "외국인등록번호 {P:frn}",
    ]),
    "급여 이체 명세": ("csv", [
        "성명|은행 계좌|지급액|비고",
        "{P:name}|{P:acc_bank}|{F:amount}|정기", "{P:name}|{P:acc_bank}|{F:amount}|정기",
        "{P:name}|{P:acc_bank}|{F:amount}|소급", "{P:name}|{P:acc_bank}|{F:amount}|정기",
    ]),
}

NEG_X = {
    "법인 거래처 목록 (함정)": ("csv", [
        "법인명|법인등록번호|사업자등록번호|대표전화",
        "(주)가나정보|{F:corp}|{F:bizno}|{F:tel_rep}", "(주)다라시스템|{F:corp}|{F:bizno}|{F:telrep2}",
        "마바데이터(주)|{F:corp}|{F:bizno}|{F:tel_rep}", "(재)사아연구원|{F:corp}|{F:bizno}|{F:telrep2}",
    ]),
    "상품 목록 (함정)": ("csv", [
        "상품명|바코드|주문번호|ISBN|가격",
        "업무 수첩|{F:ean13}|{F:order16}|{F:isbn}|{F:amount}", "A4 용지|{F:ean13}|{F:order16}|{F:isbn}|{F:amount}",
        "프린터 토너|{F:ean13}|{F:order16}|{F:isbn}|{F:amount}", "사무용 의자|{F:ean13}|{F:order16}|{F:isbn}|{F:amount}",
    ]),
    "가림 처리된 명단 (함정)": ("txt", [
        "개인정보를 가린(마스킹) 명단 — 원래 값을 알아볼 수 없음",
        "{F:mask_name} / {F:mask_rrn} / {F:mask_mobile}", "{F:mask_name} / {F:mask_rrn} / {F:mask_mobile}",
        "카드 {F:mask_card}, 메일 {F:mask_email}", "카드 {F:mask_card}, 메일 {F:mask_email}",
    ]),
    "접수·로트 번호 (함정)": ("txt", [
        "민원 접수번호 {F:recvno}", "생산 로트 {F:lot13}", "생산 로트 {F:lot13}",
        "주문번호 {F:order16}", "총 지출 {F:money_big}", "운송장 {F:invoice}", "내부망 주소 {F:privip}",
    ]),
}


class Doc:
    def __init__(self, title, fmt, neg, lines, n, traps=None):
        self.title, self.fmt, self.neg, self.lines, self.n = title, fmt, neg, lines, n
        self.traps = collections.Counter(traps or {})     # 심은 오탐 함정 값 종류별 개수 (5판)

    @property
    def spans(self):
        return [(i, s) for i, (_, sp) in enumerate(self.lines) for s in sp]

    def counts(self):
        return collections.Counter(s[0] for _, s in self.spans)

    def rows(self):
        return [t.split("|") for t, _ in self.lines]

    def texts(self):
        return [t for t, _ in self.lines]


def make_docs(seed: int, variants: int):
    docs = []
    tables = ((True, corpus.NEG), (True, NEG_X), (False, corpus.POS), (False, POS_X))
    for neg, table in tables:
        for title, (fmt, lines) in table.items():
            for n in range(variants):
                r = random.Random(f"{seed}:{title}:{n}")
                docs.append(Doc(title, fmt, neg, [fill(ln, r) for ln in lines], n))
    return docs


# ------------------------------------------------------------------ 형식별 쓰기
def w_txt(path, doc, enc="utf-8"):
    with open(path, "w", encoding=enc, errors="replace", newline="\r\n" if enc != "utf-8" else "\n") as fh:
        fh.write("\n".join(doc.texts()) + "\n")


def w_csv(path, doc, enc="utf-8-sig", delim=","):
    with open(path, "w", encoding=enc, errors="replace", newline="") as fh:     # CP949에 없는 글자(—)는 ?로
        csv.writer(fh, delimiter=delim).writerows(doc.rows() if doc.fmt == "csv" else [[t] for t in doc.texts()])


def w_xlsx(path, docs):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for i, d in enumerate(docs):
        ws = wb.create_sheet((d.title[:20] + f" {i + 1}").replace("/", "·").replace("(", "").replace(")", ""))
        for row in (d.rows() if d.fmt == "csv" else [[t] for t in d.texts()]):
            ws.append(row)
    wb.save(path)


def w_xls(path, doc):
    import xlwt
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Sheet1")
    for i, row in enumerate(doc.rows() if doc.fmt == "csv" else [[t] for t in doc.texts()]):
        for j, v in enumerate(row):
            ws.write(i, j, v)
    wb.save(path)


def w_docx(path, doc, corners=False):
    from docx import Document
    d = Document()
    d.add_heading(doc.title, level=1)
    lines = doc.texts()
    if corners:          # 머리글·바닥글·표에 나눠 넣기
        sec = d.sections[0]
        sec.header.paragraphs[0].text = lines[0]
        sec.footer.paragraphs[0].text = lines[-1]
        lines = lines[1:-1]
    if doc.fmt == "csv":
        rows = [ln.split("|") for ln in lines]
        t = d.add_table(rows=len(rows), cols=max(len(x) for x in rows))
        t.style = "Table Grid"
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                t.cell(i, j).text = v
    else:
        for t in lines:
            d.add_paragraph(t)
    d.save(path)


def w_pptx(path, doc, notes=False):
    from pptx import Presentation
    from pptx.util import Inches, Pt
    p = Presentation()
    lines = doc.texts()
    body = lines[:-1] if notes else lines
    if doc.fmt == "csv":
        s = p.slides.add_slide(p.slide_layouts[5])
        s.shapes.title.text = doc.title
        rows = [x.split("|") for x in body]
        cols = max(len(x) for x in rows)
        tb = s.shapes.add_table(len(rows), cols, Inches(0.3), Inches(1.5), Inches(9.4), Inches(0.4 * len(rows))).table
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                tb.cell(i, j).text = v
                tb.cell(i, j).text_frame.paragraphs[0].font.size = Pt(10)
    else:
        for k in range(0, len(body), 6):
            s = p.slides.add_slide(p.slide_layouts[1])
            s.shapes.title.text = doc.title
            tf = s.placeholders[1].text_frame
            tf.text = body[k]
            for t in body[k + 1:k + 6]:
                tf.add_paragraph().text = t
    if notes:            # 마지막 줄은 발표자 메모에
        p.slides[-1].notes_slide.notes_text_frame.text = lines[-1]
    p.save(path)


def _font(size):
    from PIL import ImageFont
    return ImageFont.truetype(FONT, size)


_PDF_FONT = []


def _pdf_font() -> str:
    """PDF 한글 글꼴 이름 — reportlab 이 못 쓰는 글꼴(RHEL 계열 Noto Sans CJK .ttc 의 PostScript 윤곽선)이면
    글꼴 파일이 필요 없는 내장 한글 CID 글꼴로 (tests/make_samples.py 와 같은 방식)"""
    if _PDF_FONT:
        return _PDF_FONT[0]
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFError, TTFont
    name = "HYGothic-Medium"
    try:
        if FONT:
            pdfmetrics.registerFont(TTFont("KR", FONT, subfontIndex=0) if FONT.lower().endswith(".ttc") else TTFont("KR", FONT))
            name = "KR"
    except TTFError:
        pass
    if name != "KR":
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        pdfmetrics.registerFont(UnicodeCIDFont(name))
    _PDF_FONT.append(name)
    return name


def w_pdf(path, doc, encrypt=None):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    kr = _pdf_font()
    c = canvas.Canvas(path, pagesize=A4, encrypt=encrypt)
    c.setTitle(doc.title)
    y = 800
    c.setFont(kr, 14)
    c.drawString(50, y, doc.title)
    y -= 30
    c.setFont(kr, 9.5)
    for t in doc.texts():
        if y < 50:
            c.showPage()
            c.setFont(kr, 9.5)
            y = 800
        c.drawString(50, y, t.replace("|", "   ") if doc.fmt == "csv" else t)
        y -= 17
    c.save()


def render_image(doc, scale=1.0, rotate=0, noise=False):
    from PIL import Image, ImageDraw, ImageFilter
    f = _font(int(30 * scale))
    lines = [doc.title] + [t.replace("|", "   ") if doc.fmt == "csv" else t for t in doc.texts()]
    lh = int(46 * scale)
    w = int(max(f.getlength(t) for t in lines)) + 120
    im = Image.new("RGB", (max(w, 1200), lh * len(lines) + 140), "white")
    dr = ImageDraw.Draw(im)
    for i, t in enumerate(lines):
        dr.text((60, 70 + i * lh), t, fill=(20, 20, 20), font=f)
    if noise:            # 스캔처럼: 살짝 흐리게
        im = im.filter(ImageFilter.GaussianBlur(0.6))
    if rotate:
        im = im.rotate(rotate, expand=True, fillcolor="white")
    return im


def w_img(path, doc, **kw):
    im = render_image(doc, **kw)
    if path.lower().endswith((".jpg", ".jpeg")):
        im.save(path, "JPEG", quality=88)
    else:
        im.save(path)


def w_img_pdf(path, docs):
    ims = [render_image(d, noise=True) for d in docs]
    ims[0].save(path, "PDF", resolution=150, save_all=True, append_images=ims[1:])


def _x(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


HWPX_BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hwpx_base.hwpx")
_HP = '<hp:p id="0" paraPrIDRef="3" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'


def w_hwpx(path, doc):
    """한글에서 열리는 HWPX. 한컴오피스 한글(버전 13)로 저장한 문서의 머리(글꼴·스타일)·쪽 설정을 그대로 두고 본문만 채운다.
    (예전에는 mimetype·section0만 넣은 최소 구성이라 한글에서 '파일이 손상되었습니다'로 열리지 않았다.)"""
    P = lambda t: f'{_HP}<hp:run charPrIDRef="1"><hp:t>{_x(t)}</hp:t></hp:run></hp:p>'
    texts = []
    if doc.fmt == "csv":
        rows = doc.rows()
        ncol = len(rows[0]); cw = 48190 // ncol; ch = 1300
        def cell(v, r, c):
            return ('<hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="3">'
                    '<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" '
                    'linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">'
                    f'{P(v)}</hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
                    f'<hp:cellSz width="{cw}" height="{ch}"/><hp:cellMargin left="141" right="141" top="141" bottom="141"/></hp:tc>')
        body = (f'{_HP}<hp:run charPrIDRef="1"><hp:tbl id="1000000001" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" '
                'textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" repeatHeader="1" '
                f'rowCnt="{len(rows)}" colCnt="{ncol}" cellSpacing="0" borderFillIDRef="3" noAdjust="0">'
                f'<hp:sz width="{cw * ncol}" widthRelTo="ABSOLUTE" height="{ch * len(rows)}" heightRelTo="ABSOLUTE" protect="0"/>'
                '<hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" vertRelTo="PARA" '
                'horzRelTo="COLUMN" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>'
                '<hp:outMargin left="141" right="141" top="141" bottom="141"/><hp:inMargin left="141" right="141" top="141" bottom="141"/>' +
                "".join("<hp:tr>" + "".join(cell(v, r, c) for c, v in enumerate(row)) + "</hp:tr>" for r, row in enumerate(rows)) +
                '</hp:tbl></hp:run><hp:run charPrIDRef="1"><hp:t/></hp:run></hp:p>')
        texts = ["\t".join(row) for row in rows]
    else:
        texts = doc.texts()
        body = "".join(P(t) for t in texts)
    title = _x(doc.title)
    with zipfile.ZipFile(HWPX_BASE) as src, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "Contents/section0.xml":
                data = data.decode("utf-8").replace("{TITLE}", title).replace("{BODY}", body).encode("utf-8")
            elif info.filename == "Contents/content.hpf":
                data = data.decode("utf-8").replace("{TITLE}", title).encode("utf-8")
            elif info.filename == "Preview/PrvText.txt":
                data = "\r\n".join([doc.title] + texts)[:1000].encode("utf-8")
            zi = zipfile.ZipInfo(info.filename, (2026, 12, 4, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            z.writestr(zi, data)


def w_html(path, doc):
    if doc.fmt == "csv":
        rows = doc.rows()
        inner = "<table border=1>" + "".join("<tr>" + "".join(f"<td>{_x(v)}</td>" for v in r) + "</tr>" for r in rows) + "</table>"
    else:
        inner = "".join(f"<p>{_x(t)}</p>" for t in doc.texts())
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{_x(doc.title)}</title></head>'
                 f"<body><h1>{_x(doc.title)}</h1>{inner}</body></html>")


def w_json(path, doc):
    if doc.fmt == "csv":
        rows = doc.rows()
        data = [dict(zip(rows[0], r)) for r in rows[1:]]
    else:
        data = {"title": doc.title, "lines": doc.texts()}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def w_xml(path, doc):
    body = "".join(f"<line>{_x(t)}</line>" for t in doc.texts())
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f'<?xml version="1.0" encoding="UTF-8"?><doc title="{_x(doc.title)}">{body}</doc>')


def w_rtf(path, doc):
    def esc(s):
        return "".join(c if ord(c) < 128 and c not in "\\{}" else (f"\\{c}" if c in "\\{}" else f"\\u{ord(c) if ord(c) < 32768 else ord(c) - 65536}?") for c in s)
    with open(path, "w", encoding="ascii") as fh:
        fh.write("{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Malgun Gothic;}}\\f0\\fs20 " +
                 "".join(esc(t.replace("|", "  ")) + "\\par\n" for t in [doc.title] + doc.texts()) + "}")


def w_md(path, doc):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"# {doc.title}\n\n")
        if doc.fmt == "csv":
            rows = doc.rows()
            fh.write("| " + " | ".join(rows[0]) + " |\n|" + "---|" * len(rows[0]) + "\n")
            fh.writelines("| " + " | ".join(r) + " |\n" for r in rows[1:])
        else:
            fh.writelines(t + "\n\n" for t in doc.texts())


SENDER, RECEIVER = "kim.sender@example.com", "lee.receiver@example.com"     # 머리글 주소도 정답(이메일 2개)


def w_eml(path, doc, attach: list):
    from email.message import EmailMessage
    m = EmailMessage()
    m["Subject"] = doc.title
    m["From"] = SENDER
    m["To"] = RECEIVER
    m["Date"] = "Fri, 04 Dec 2026 10:00:00 +0900"
    m.set_content("\n".join(doc.texts()))
    for p in attach:
        with open(p, "rb") as fh:
            data = fh.read()
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=os.path.basename(p))
    with open(path, "wb") as fh:
        fh.write(bytes(m))


def soffice_convert(paths, fmt, outdir):
    """LibreOffice 로 구형 형식(doc·ppt·odt·ods 등) 만들기. 없으면 건너뜀."""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe or not paths:
        return False
    prof = tempfile.mkdtemp()
    try:
        subprocess.run([exe, f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", fmt,
                        "--outdir", outdir, *paths], stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    finally:
        shutil.rmtree(prof, ignore_errors=True)
    return True


# ------------------------------------------------------------------ 정답 기록
class Key:
    def __init__(self, base):
        self.base = base
        self.files = {}                      # 상대 경로 → 정보

    def rel(self, p):
        return os.path.relpath(p, self.base).replace(os.sep, "/")

    def add(self, path, docs, intent, members=None, expect="", locked=False, fmt=""):
        """docs: [(안쪽 경로 또는 '', Doc)]"""
        cnt = collections.Counter()
        detail = []
        for member, d in docs:
            if locked:
                continue
            cnt.update(d.counts())
            for li, (t, s, e, v) in d.spans:
                detail.append((member, d.title, li + 1, t, v))
        inner = collections.Counter()
        for _, d in docs:
            inner.update(d.counts())
        traps = collections.Counter()
        for _, d in docs:
            traps.update(getattr(d, "traps", {}) or {})
        self.files[self.rel(path)] = {"intent": intent, "fmt": fmt or os.path.splitext(path)[1].lstrip(".").lower(),
                                      "traps": dict(traps),
                                      "counts": dict(cnt), "detail": detail, "expect": expect, "locked": locked,
                                      "inner_counts": dict(inner) if locked else {},
                                      "neg": all(d.neg for _, d in docs) if docs else True,
                                      "docs": [f"{m + ' ← ' if m else ''}{d.title} #{d.n + 1}" for m, d in docs]}


# ------------------------------------------------------------------ 시료 만들기
def build(out: str, seed: int, big_mb: int, variants: int = 6):
    base = os.path.join(out, "BMT_시료")
    if os.path.exists(base):
        shutil.rmtree(base)
    stage = tempfile.mkdtemp(prefix="bmt_stage_")
    key = Key(base)
    docs = make_docs(seed, variants=variants)
    r = random.Random(seed)
    pos = [d for d in docs if not d.neg]
    neg = [d for d in docs if d.neg]
    txt_docs = [d for d in docs if d.fmt == "txt"]
    csv_docs = [d for d in docs if d.fmt == "csv"]

    def D(*p):
        q = os.path.join(base, *p)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        return q

    def name(d, ext, tag=""):
        t = d.title.replace("/", "·").replace(" ", "_")
        return f"{t}_{d.n + 1}{tag}.{ext}"

    # 01 텍스트 계열 — 문서마다 한 형식 (돌려 가며)
    tfmts = [("txt", lambda p, d: w_txt(p, d), "텍스트(UTF-8)"),
             ("txt", lambda p, d: w_txt(p, d, "cp949"), "텍스트(EUC-KR/CP949)"),
             ("log", lambda p, d: w_txt(p, d), "로그"), ("md", w_md, "마크다운"),
             ("html", w_html, "HTML"), ("json", w_json, "JSON"), ("xml", w_xml, "XML")]
    for i, d in enumerate(txt_docs):
        ext, fn, what = tfmts[i % len(tfmts)]
        tag = "_cp949" if "CP949" in what else ""
        p = D("01_텍스트", name(d, ext, tag))
        fn(p, d)
        key.add(p, [("", d)], f"{what} 기본 검출", fmt=what)
    cfmts = [("csv", lambda p, d: w_csv(p, d), "CSV(UTF-8)"), ("csv", lambda p, d: w_csv(p, d, "cp949"), "CSV(CP949)"),
             ("tsv", lambda p, d: w_csv(p, d, delim="\t"), "TSV"), ("html", w_html, "HTML 표"), ("json", w_json, "JSON 배열")]
    for i, d in enumerate(csv_docs):
        ext, fn, what = cfmts[i % len(cfmts)]
        tag = "_cp949" if "CP949" in what else ""
        p = D("01_텍스트", name(d, ext, tag))
        fn(p, d)
        key.add(p, [("", d)], f"{what} 기본 검출", fmt=what)

    # 02 오피스 — 모든 양성 문서 + 음성 일부를 docx/xlsx/pptx 로
    legacy_src = {"doc": [], "ppt": [], "odt": [], "ods": [], "odp": []}
    legacy_docs = {}
    for i, d in enumerate(docs):
        if d.neg and i % 2:
            continue
        if d.fmt == "csv":
            if i % 3 == 0:
                p = D("02_오피스", name(d, "xlsx"))
                w_xlsx(p, [d])
                key.add(p, [("", d)], "엑셀 표", fmt="엑셀(xlsx)")
            elif i % 3 == 1:
                p = D("02_오피스", name(d, "xls"))
                w_xls(p, d)
                key.add(p, [("", d)], "엑셀 구형(xls)", fmt="엑셀(xls)")
            else:
                p = D("02_오피스", name(d, "pptx", "_표"))
                w_pptx(p, d)
                key.add(p, [("", d)], "파워포인트 표", fmt="파워포인트(pptx)")
        else:
            k = i % 4
            if k == 0:
                p = D("02_오피스", name(d, "docx"))
                w_docx(p, d)
                key.add(p, [("", d)], "워드 본문", fmt="워드(docx)")
            elif k == 1:
                p = D("02_오피스", name(d, "docx", "_머리글바닥글"))
                w_docx(p, d, corners=True)
                key.add(p, [("", d)], "워드 머리글·바닥글에 일부", fmt="워드(docx)")
            elif k == 2:
                p = D("02_오피스", name(d, "pptx", "_메모"))
                w_pptx(p, d, notes=True)
                key.add(p, [("", d)], "파워포인트(마지막 줄은 발표자 메모)", fmt="파워포인트(pptx)")
            else:
                src = os.path.join(stage, f"legacy_{i}.docx")
                w_docx(src, d)
                kind = ("doc", "odt")[(i // 4) % 2]
                legacy_src[kind].append(src)
                legacy_docs[src] = (d, kind)
    # 구형·OpenDocument: LibreOffice 변환
    for i, d in enumerate(csv_docs[:12]):
        src = os.path.join(stage, f"legacy_t{i}.xlsx")
        w_xlsx(src, [d])
        legacy_src["ods"].append(src)
        legacy_docs[src] = (d, "ods")
    for i, d in enumerate(txt_docs[:10]):
        src = os.path.join(stage, f"legacy_p{i}.pptx")
        w_pptx(src, d)
        kind = ("ppt", "odp")[i % 2]
        legacy_src[kind].append(src)
        legacy_docs[src] = (d, kind)
    conv = os.path.join(stage, "conv")
    os.makedirs(conv, exist_ok=True)
    for kind, srcs in legacy_src.items():
        soffice_convert(srcs, {"doc": "doc:MS Word 97"}.get(kind, kind), conv)
    for src, (d, kind) in legacy_docs.items():
        got = os.path.join(conv, os.path.splitext(os.path.basename(src))[0] + "." + kind)
        if os.path.exists(got):
            p = D("02_오피스", name(d, kind, "_구형" if kind in ("doc", "ppt") else ""))
            shutil.copy(got, p)
            key.add(p, [("", d)], f"{kind} 형식(LibreOffice 변환)", fmt=kind)

    # 03 한글(hwpx), RTF
    for i, d in enumerate(pos[::2] + neg[::5]):
        p = D("03_한글_RTF", name(d, "hwpx"))
        w_hwpx(p, d)
        key.add(p, [("", d)], "한글 HWPX", fmt="한글(hwpx)")
    for d in pos[1::6]:
        p = D("03_한글_RTF", name(d, "rtf"))
        w_rtf(p, d)
        key.add(p, [("", d)], "RTF", fmt="RTF")

    # 04 PDF — 글자 PDF, 여러 문서를 이은 PDF, 스캔(이미지) PDF
    for d in pos[::2] + neg[::4]:
        p = D("04_PDF", name(d, "pdf"))
        w_pdf(p, d)
        key.add(p, [("", d)], "글자 PDF", fmt="PDF(글자)")
    for k in range(6):                                   # 시료 4판: 4 → 6개 (글자 인식 보정·다시 읽기 사례)
        grp = pos[k * 5:(k + 1) * 5]
        p = D("04_PDF", f"스캔본_{k + 1}_{len(grp)}쪽.pdf")
        w_img_pdf(p, grp)
        key.add(p, [(f"{j + 1}쪽", d) for j, d in enumerate(grp)], "스캔(이미지) PDF — 글자 인식 필요",
                fmt="PDF(이미지)", expect="글자 인식(OCR) 결과에 따라 일부 차이가 날 수 있음")

    # 05 이미지 — 화면 갈무리·스캔 (글자 인식)
    img_docs = [d for d in pos if len(d.lines) <= 10][:24]
    for i, d in enumerate(img_docs):
        ext = ("png", "jpg", "png", "jpg")[i % 4]
        kw = [{}, {"noise": True}, {"scale": 0.8}, {"rotate": 1.5, "noise": True}][i % 4]
        tag = ["", "_흐림", "_작은글씨", "_기울어짐"][i % 4]
        p = D("05_이미지", name(d, ext, tag))
        w_img(p, d, **kw)
        key.add(p, [("", d)], "이미지 속 글자" + (f" ({tag[1:]})" if tag else ""), fmt=f"이미지({ext})",
                expect="글자 인식(OCR) 결과에 따라 일부 차이가 날 수 있음")

    # 06 전자우편 — 본문 + 첨부
    for k in range(6):
        body = pos[(k * 7) % len(pos)]
        att_docs = [pos[(k * 7 + 3) % len(pos)], csv_docs[(k * 5) % len(csv_docs)]]
        a1 = os.path.join(stage, f"첨부{k}_" + name(att_docs[0], "docx"))
        w_docx(a1, att_docs[0])
        a2 = os.path.join(stage, f"첨부{k}_" + name(att_docs[1], "xlsx"))
        w_xlsx(a2, [att_docs[1]])
        p = D("06_전자우편", f"메일_{k + 1}_{body.title.replace(' ', '_').replace('/', '·')}.eml")
        w_eml(p, body, [a1, a2])
        hdr = Doc("메일 머리글(보낸·받는 사람)", "txt", False,
                  [(f"From: {SENDER}", [("email", 6, 6 + len(SENDER), SENDER)]),
                   (f"To: {RECEIVER}", [("email", 4, 4 + len(RECEIVER), RECEIVER)])], 0)
        key.add(p, [("머리글", hdr), ("본문", body), (os.path.basename(a1), att_docs[0]), (os.path.basename(a2), att_docs[1])],
                "전자우편 본문 + 첨부(docx·xlsx)", fmt="전자우편(eml)")

    # 07 압축 — zip·7z·jar·tar.gz, 다단계, 암호
    def stage_docs(sub, items):
        """[(파일명, Doc, 쓰기함수)] → 준비 폴더 경로"""
        d0 = os.path.join(stage, sub)
        os.makedirs(d0, exist_ok=True)
        for fn, d, w in items:
            w(os.path.join(d0, fn), d)
        return d0

    def zip_dir(path, folder, comp=zipfile.ZIP_DEFLATED):
        with zipfile.ZipFile(path, "w", comp) as z:
            for root, _, fs in os.walk(folder):
                for f in sorted(fs):
                    full = os.path.join(root, f)
                    z.write(full, os.path.relpath(full, folder))

    def sevenz(path, folder, password=None):
        args = ["7z", "a", "-bd", "-y", path, os.path.join(folder, "*")]
        if password:
            args[3:3] = [f"-p{password}", "-mhe=on"]
        subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, check=True)

    ws = lambda p, d: w_docx(p, d)      # noqa: E731
    for k in range(5):
        grp = pos[k * 4:k * 4 + 4]
        items = [(name(grp[0], "txt"), grp[0], w_txt), (name(grp[1], "docx"), grp[1], ws),
                 (name(grp[2], "xlsx"), grp[2], lambda p, d: w_xlsx(p, [d])), (name(grp[3], "pdf"), grp[3], w_pdf)]
        fold = stage_docs(f"z{k}", items)
        p = D("07_압축", f"자료모음_{k + 1}.zip")
        zip_dir(p, fold)
        key.add(p, [(fn, d) for fn, d, _ in items], "zip 1단계 (txt·docx·xlsx·pdf)", fmt="zip")
    for k in range(3):
        grp = pos[20 + k * 3:23 + k * 3]
        items = [(name(d, "txt"), d, w_txt) for d in grp]
        fold = stage_docs(f"s{k}", items)
        p = D("07_압축", f"자료모음_{k + 1}.7z")
        sevenz(p, fold)
        key.add(p, [(fn, d) for fn, d, _ in items], "7z 1단계", fmt="7z")
    # 다단계 zip: 1~7단계, 가장 안쪽에 개인정보 문서
    for lv in range(1, 8):
        d = pos[(lv * 11) % len(pos)]
        cur = os.path.join(stage, f"deep{lv}")
        os.makedirs(cur)
        inner_name = name(d, "txt")
        w_txt(os.path.join(cur, inner_name), d)
        member = inner_name
        for j in range(lv):
            nxt = os.path.join(stage, f"deep{lv}_{j}")
            os.makedirs(nxt)
            zip_dir(os.path.join(nxt, f"{j + 1}단계.zip"), cur)
            member = f"{j + 1}단계.zip/" + member if j < lv - 1 else member
            cur = nxt
        p = D("07_압축", "다단계", f"다단계_{lv}단계.zip")
        shutil.copy(os.path.join(cur, f"{lv}단계.zip"), p)
        key.add(p, [("/".join(f"{x}단계.zip" for x in range(lv - 1, 0, -1)) + ("/" if lv > 1 else "") + inner_name, d)],
                f"압축 {lv}단계 (가장 안쪽 txt)", fmt="zip 다단계")
    # 섞인 다단계: zip 안 7z 안 zip 안 docx
    d = pos[5]
    f1 = stage_docs("mix1", [(name(d, "docx"), d, ws)])
    m1 = os.path.join(stage, "mix2")
    os.makedirs(m1)
    zip_dir(os.path.join(m1, "안쪽.zip"), f1)
    m2 = os.path.join(stage, "mix3")
    os.makedirs(m2)
    sevenz(os.path.join(m2, "가운데.7z"), m1)
    p = D("07_압축", "다단계", "섞인_zip-7z-zip.zip")
    zip_dir(p, m2)
    key.add(p, [(f"가운데.7z/안쪽.zip/{name(d, 'docx')}", d)], "zip→7z→zip→docx (3단계 섞임)", fmt="zip 다단계")
    # jar, tar.gz, gz
    d = pos[9]
    jar = D("07_압축", "설정묶음.jar")
    with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nCreated-By: bmt\n")
        z.writestr("config/app.properties", "\n".join(d.texts()))
    key.add(jar, [("config/app.properties", d)], "JAR(=zip) 안 설정 파일", fmt="jar")
    d = pos[12]
    tg = D("07_압축", "백업.tar.gz")
    with tarfile.open(tg, "w:gz") as t:
        data = ("\n".join(d.texts()) + "\n").encode("utf-8")
        ti = tarfile.TarInfo(name(d, "txt"))
        ti.size = len(data)
        t.addfile(ti, io.BytesIO(data))
    key.add(tg, [(name(d, "txt"), d)], "tar.gz", fmt="tar.gz")
    # 암호 걸린 압축·PDF — 열 수 없음을 알려야 정상 (개수 정답 0, 안쪽 개수는 참고)
    import pyzipper
    d = pos[14]
    pz = D("07_압축", "암호", "암호_AES.zip")
    with pyzipper.AESZipFile(pz, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as z:
        z.setpassword(b"bmt-sample-0000")
        z.writestr(name(d, "txt"), "\n".join(d.texts()))
    key.add(pz, [(name(d, "txt"), d)], "암호 zip(AES)", locked=True, fmt="zip(암호)",
            expect="열 수 없음(암호)으로 표시되면 정상")
    d = pos[15]
    fold = stage_docs("enc7", [(name(d, "txt"), d, w_txt)])
    p = D("07_압축", "암호", "암호_파일명까지.7z")
    sevenz(p, fold, password="bmt-sample-0000")
    key.add(p, [(name(d, "txt"), d)], "암호 7z(파일 이름까지 숨김)", locked=True, fmt="7z(암호)",
            expect="열 수 없음(암호)으로 표시되면 정상")
    d = pos[16]
    p = D("07_압축", "암호", name(d, "pdf", "_암호"))
    w_pdf(p, d, encrypt="bmt-sample-0000")
    key.add(p, [("", d)], "암호 PDF", locked=True, fmt="PDF(암호)", expect="열 수 없음(암호)으로 표시되면 정상")

    # 08 확장자 변조 — 실제 형식과 다른 확장자
    spoof = [("docx", "jpg", lambda p, d: w_docx(p, d)), ("xlsx", "dat", lambda p, d: w_xlsx(p, [d])),
             ("pdf", "png", w_pdf), ("zip", "jpg", None), ("hwpx", "bak", w_hwpx), ("txt", "tmp", w_txt),
             ("xlsx", "doc", lambda p, d: w_xlsx(p, [d])), ("pptx", "gif", lambda p, d: w_pptx(p, d)),
             ("txt", "", w_txt), ("docx", "zip", lambda p, d: w_docx(p, d))]
    for i, (real, fake, fn) in enumerate(spoof):
        d = pos[(i * 5 + 2) % len(pos)]
        p = D("08_확장자변조", f"변조{i + 1:02d}_{d.title.replace(' ', '_').replace('/', '·')}" + (f".{fake}" if fake else ""))
        if real == "zip":
            fold = stage_docs(f"sp{i}", [(name(d, "txt"), d, w_txt)])
            zip_dir(p, fold)
            key.add(p, [(name(d, "txt"), d)], f"실제 zip → .{fake}", fmt=f"{real}→.{fake}")
            continue
        tmp = os.path.join(stage, f"spoof{i}.{real}")
        fn(tmp, d)
        shutil.copy(tmp, p)
        key.add(p, [("", d)], f"실제 {real} → " + (f".{fake}" if fake else "확장자 없음"), fmt=f"{real}→.{fake or '없음'}")

    # 08-2 압축·메일 첨부 '안의' 파일 확장자 변조 (시료 4판, D-154) — 안쪽 파일도 실제 형식대로 열어야 정답
    writers = {"docx": lambda q, d: w_docx(q, d), "xlsx": lambda q, d: w_xlsx(q, [d]), "pdf": w_pdf,
               "hwpx": w_hwpx, "txt": w_txt}

    def real_file(tag, real, d):
        q = os.path.join(stage, f"inner_{tag}.{real}")
        writers[real](q, d)
        return q

    inner_sets = [
        ("zip", "안쪽변조_1_문서묶음.zip", [("보고서.dat", "docx"), ("명단.doc", "xlsx"), ("스캔.png", "pdf"), ("메모", "txt")]),
        ("7z", "안쪽변조_2_신청서류.7z", [("신청서.bak", "hwpx"), ("사진.jpg", "docx")]),
        ("tar.gz", "안쪽변조_3_백업.tar.gz", [("목록.tmp", "xlsx"), ("문서.dat", "pdf")]),
        ("eml", "첨부변조_1_견적_송부.eml", [("견적.dat", "docx"), ("명단.jpg", "xlsx")]),
        ("eml", "첨부변조_2_신청서_제출.eml", [("신청서.tmp", "hwpx"), ("메모", "txt")]),
    ]
    rich = [d for d in pos if sum(n for t, n in d.counts().items() if t in ("mobile", "tel", "email", "rrn", "card", "account")) >= 2]
    for i, (kind, fname, items) in enumerate(inner_sets):
        docs = [rich[(i * 7 + j * 3 + 4) % len(rich)] for j in range(len(items))]
        srcs = [real_file(f"{i}_{j}", real, d) for j, ((_, real), d) in enumerate(zip(items, docs))]
        p = D("08_확장자변조", fname)
        if kind == "eml":
            att = []
            for (fake, _), q in zip(items, srcs):
                a = os.path.join(stage, f"att{i}", fake)
                os.makedirs(os.path.dirname(a), exist_ok=True)
                shutil.copy(q, a)
                att.append(a)
            body = Doc("자료 송부", "txt", False, [("첨부 자료를 확인 부탁드립니다.", [])], 0)
            w_eml(p, body, att)
            hdr = Doc("메일 머리글(보낸·받는 사람)", "txt", False,
                      [(f"From: {SENDER}", [("email", 6, 6 + len(SENDER), SENDER)]),
                       (f"To: {RECEIVER}", [("email", 4, 4 + len(RECEIVER), RECEIVER)])], 0)
            key.add(p, [("머리글", hdr)] + [(fake, d) for (fake, _), d in zip(items, docs)],
                    "메일 첨부의 확장자 변조 — " + ", ".join(f"{r}→{f}" for f, r in items), fmt="eml(첨부 변조)")
            continue
        fold = os.path.join(stage, f"inner{i}")
        os.makedirs(fold, exist_ok=True)
        for (fake, _), q in zip(items, srcs):
            shutil.copy(q, os.path.join(fold, fake))
        if kind == "zip":
            zip_dir(p, fold)
        elif kind == "7z":
            sevenz(p, fold)
        else:
            with tarfile.open(p, "w:gz") as t:
                for fake, _ in items:
                    with open(os.path.join(fold, fake), "rb") as fh:
                        data = fh.read()
                    ti = tarfile.TarInfo(fake)
                    ti.size = len(data)
                    t.addfile(ti, io.BytesIO(data))
        key.add(p, [(fake, d) for (fake, _), d in zip(items, docs)],
                f"{kind} 안 파일의 확장자 변조 — " + ", ".join(f"{r}→{f or '확장자 없음'}" for f, r in items),
                fmt=f"{kind}(안 변조)")

    # 09 오탐 함정 — 개인정보가 없는 문서만 모음 (모든 검출이 오탐)
    for d in [x for x in neg if x.title.endswith("(함정)")]:
        ext = "csv" if d.fmt == "csv" else "txt"
        p = D("09_오탐함정", name(d, ext))
        (w_csv if ext == "csv" else w_txt)(p, d)
        key.add(p, [("", d)], "오탐 함정 (검출되면 모두 오탐)", fmt=ext)

    # 10 대용량 — 큰 표·큰 텍스트(개인정보를 앞·가운데·끝에)
    big_csv(D("10_대용량", "회원명부_10만행.csv"), key, seed, 100_000)
    big_xlsx(D("10_대용량", "주문명세_3만행.xlsx"), key, seed, 30_000)
    big_txt(D("10_대용량", f"서버로그_{big_mb}MB.log"), key, seed, big_mb, neg)
    many_small(D("10_대용량", "작은파일_500개.zip"), key, seed, 500, stage)

    shutil.rmtree(stage, ignore_errors=True)
    return key


def _member_rows(r, n):
    rows = [["회원번호", "성명", "생년월일", "휴대전화", "이메일", "주소", "가입일"]]
    spans = []
    for i in range(n):
        vals = [f"M{100000 + i}", corpus.PII["name"](r), corpus.PII["birth"](r), corpus.PII["mobile"](r),
                corpus.PII["email"](r), corpus.PII["address"](r), corpus.FILL["isodate"](r)]
        rows.append(vals)
        spans.append(("other_id", vals[0]))         # 회원번호 — 사람을 가리키는 번호(PI-Scan '기타 식별번호')
        for t, k in (("name", 1), ("birth", 2), ("mobile", 3), ("email", 4), ("address", 5)):
            spans.append((t, vals[k]))
    return rows, spans


def big_csv(path, key, seed, n):
    r = random.Random(f"{seed}:bigcsv")
    rows, spans = _member_rows(r, n)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(rows)
    _add_big(key, path, spans, f"CSV {n:,}행 × 7열 (속도·대량 개수)", "CSV 대용량")


def big_xlsx(path, key, seed, n):
    import openpyxl
    r = random.Random(f"{seed}:bigxlsx")
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("주문")
    ws.append(["주문번호", "주문자", "연락처", "결제카드", "배송지", "바코드"])
    spans = []
    for i in range(n):
        vals = [_not_luhn16(r), corpus.PII["name"](r), corpus.PII["mobile"](r), corpus.PII["card"](r),
                corpus.PII["address"](r), _ean13(r)]
        ws.append(vals)
        spans += [("name", vals[1]), ("mobile", vals[2]), ("card", vals[3]), ("address", vals[4])]
    wb.save(path)
    _add_big(key, path, spans, f"엑셀 {n:,}행 (주문번호·바코드는 함정)", "엑셀 대용량")


def big_txt(path, key, seed, mb, neg_docs):
    """개인정보 없는 기록을 채우고, 앞·25%·50%·75%·끝 부근에 개인정보 줄을 넣는다 (파일 앞부분만 읽는지 확인)."""
    r = random.Random(f"{seed}:bigtxt")
    filler = [t for d in neg_docs if d.fmt == "txt" and "함정" not in d.title for t in d.texts()]
    target = mb * 1024 * 1024
    marks = [int(target * f) for f in (0.0, 0.25, 0.5, 0.75, 0.995)]
    spans = []
    size, mi = 0, 0
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        while size < target:
            if mi < len(marks) and size >= marks[mi]:
                for tmpl in ("담당자 {P:name} 연락처 {P:mobile} 주민등록번호 {P:rrn}",
                             "환불 {P:acc_bank} 카드 {P:card} 메일 {P:email}"):
                    t, sp = fill(tmpl, r)
                    spans += [(s[0], s[3]) for s in sp]
                    fh.write(f"[위치 {int(marks[mi] / target * 100)}%] {t}\n")
                    size += len(t.encode("utf-8")) + 12
                mi += 1
                continue
            t = r.choice(filler)
            fh.write(t + "\n")
            size += len(t.encode("utf-8")) + 1
    _add_big(key, path, spans, f"텍스트 {mb}MB — 개인정보는 0·25·50·75·99.5% 위치에만 (앞부분만 읽는지 확인)", "로그 대용량")


def many_small(path, key, seed, n, stage):
    r = random.Random(f"{seed}:many")
    spans = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(n):
            if i % 5 == 0:
                t, sp = fill("{F:date} 연락 요청: {P:name} {P:mobile}", r)
                spans += [(s[0], s[3]) for s in sp]
            else:
                t, _ = fill("{F:date} 회의 메모 {F:count}건 처리, 문서번호 {F:docno}", r)
            z.writestr(f"메모/{i // 100:02d}/memo_{i:04d}.txt", t + "\n")
    _add_big(key, path, spans, f"zip 안 작은 텍스트 {n}개 (5개 중 1개에 개인정보)", "zip 다수 파일")


def _add_big(key, path, spans, intent, fmt):
    cnt = collections.Counter(t for t, _ in spans)
    key.files[key.rel(path)] = {"intent": intent, "fmt": fmt, "counts": dict(cnt), "traps": {},
                                "detail": [("", "(대량)", i + 1, t, v) for i, (t, v) in enumerate(spans[:200])],
                                "expect": f"상세는 앞 200개만 적음 (전체 {len(spans):,}개)", "locked": False,
                                "inner_counts": {}, "neg": False, "docs": ["(대량 생성)"]}


# ------------------------------------------------------------------ PI-Scan 참고 검사
def apply_ip_split(ref, key):
    """PI-Scan 의 IP 개수도 A 제품과 같은 규칙으로 나눔 (D-148, 3칸 D-158) — 등급별 개수도 같게"""
    for rel, rf in ref.items():
        ans = key.files.get(rel, {}).get("counts", {})
        for k in ("counts", "counts_sl"):
            c = rf.get(k)
            if c and c.get("ip"):
                c["ip"], c["ip_other"], c["ip_excess"] = split_ip(c["ip"], ans.get("ip", 0), ans.get("ip_other", 0))
                for x in ("ip_other", "ip_excess"):
                    if not c[x]:
                        del c[x]


def reference_scan(base: str):
    os.environ.setdefault("APPDATA", tempfile.mkdtemp())
    from pii.scanner import Scanner
    from pii.settings import defaults
    s = dict(defaults(), max_findings_per_file=10 ** 7, reuse_unchanged=False)
    sc = Scanner()
    t0 = time.time()
    sc.start([base], s, previous=None)
    sc.wait(7200)
    el = time.time() - t0
    out = {}
    for f in sc.files:
        rel = os.path.relpath(f["path"], base).replace(os.sep, "/")
        sl = collections.Counter(x["type_id"] for x in f.get("findings") or [] if x.get("grade") in ("sure", "likely")
                                 and not x.get("fp"))
        out[rel] = {"counts": dict(f.get("counts") or {}), "counts_sl": dict(sl), "status": f.get("status"),
                    "message": (f.get("message") or "")[:200], "elapsed": round(f.get("elapsed") or 0, 2)}
    return out, el


# ------------------------------------------------------------------ 정답표 엑셀
def answer_digest(key: Key) -> str:
    """정답 지문: 파일별 형식·개수·암호·음성 여부의 SHA-256 앞 16자리 (D-147 — 같은 시료인지 결과끼리 맞춰 보기)"""
    import hashlib
    body = {k: [v["fmt"], v["counts"], v["locked"], v["neg"]] for k, v in sorted(key.files.items())}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def run_meta(seed, key: Key) -> dict:
    """재현 정보 (D-147): 시드·정답 지문·PI-Scan 커밋·실행 환경. 사람·PC 를 알아볼 수 있는 값은 넣지 않는다."""
    import platform
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        commit = subprocess.run(["git", "-C", root, "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True,
                                timeout=10).stdout.strip() or "알 수 없음"
        if subprocess.run(["git", "-C", root, "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                          text=True, timeout=10).stdout.strip():
            commit += " (커밋 안 된 수정 있음)"
    except (OSError, subprocess.SubprocessError):
        commit = "알 수 없음"
    tess = shutil.which("tesseract")
    try:
        tv = subprocess.run([tess, "--version"], capture_output=True, text=True, timeout=10).stdout.split("\n")[0] if tess else "없음"
    except (OSError, subprocess.SubprocessError):
        tv = "알 수 없음"
    return {"seed": seed, "answer_digest": answer_digest(key), "files": len(key.files), "pi_scan_commit": commit,
            "python": platform.python_version(), "os": f"{platform.system()} {platform.release()}", "tesseract": tv}


def write_answer(out, key: Key, ref, ref_sec, meta=None):
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    wb = openpyxl.Workbook()
    hdr = Font(bold=True, color="FFFFFF")
    hfill = PatternFill("solid", fgColor="1F4E79")
    pfill = PatternFill("solid", fgColor="FFF2CC")       # A 제품 입력 칸

    ws = wb.active
    ws.title = "안내"
    guide = [
        "PI-Scan · A 제품 비교 시험(BMT) 기록표",
        "",
        "1. 'BMT_시료' 폴더를 통째로 시험 PC의 빈 폴더에 복사합니다.",
        "2. A 제품으로 그 폴더를 검사하고, 결과의 파일별·종류별 검출 개수를 '기록표' 시트의 노란 칸에 적습니다.",
        "   (검출되지 않은 파일은 비워 두거나 0. 열 수 없음·암호·건너뜀이면 '상태' 칸에 적습니다)",
        "3. '미탐(놓침)'·'과탐(더 많음)' 열과 '요약' 시트는 자동으로 계산됩니다.",
        "4. 'PI-Scan(참고)' 열은 이 시료를 만든 기계(리눅스)에서 PI-Scan 엔진으로 검사한 값입니다. Windows에서 다시 돌리면 덮어 적으세요.",
        "",
        "정답 기준",
        "- 개수는 '맨 위 파일' 하나당 종류별 개수입니다. 압축·전자우편은 안에 든 파일을 모두 더한 값입니다.",
        "- 가린 값(900101-1******, 010-****-1234)·바코드·주문번호·운송장번호·접수번호는 개인정보가 아닙니다(오탐 함정).",
        "- 법인등록번호·사업자등록번호는 개인정보가 아니지만 A 제품 기본 패턴이므로 '※' 열에 따로 셉니다(개인정보 합계·미탐·과탐에서 뺌).",
        "- 건강보험증번호(11자리, 형식은 추정)는 '※' 열에 따로 셉니다.",
        "- IP 주소는 같은 줄에 사용자·계정·user= 등 사람과 연결되는 문맥이 있을 때만 정답입니다. 서버·내부망 주소는 '※ IP 주소(사람 연결 없음)' 열에 따로 셉니다.",
        "  두 제품 모두 IP 개수를 하나로 내므로 같은 규칙으로 나눕니다: 사람 연결 IP 정답까지 먼저, 남으면 '사람 연결 없음' 정답까지,",
        "  그래도 남으면 '※ IP 초과(정답에 배정 안 됨)' 칸에 적고 IP 과탐으로 셉니다 (D-158 — 전에는 사람 연결 IP 칸에 더했음).",
        "  한계: 개수로만 나누므로 어느 주소를 찾았는지는 확인하지 않습니다(주소별 정답 여부를 알 수 없는 추정 — 두 제품 모두 같은 방향으로 유리하게 셈).",
        "- 2020년 10월 이후 출생자 주민등록번호는 옛 검증식에 맞지 않는 값만 넣었습니다(새 체계 지원 확인).",
        "- 암호 걸린 파일은 '열 수 없음'으로 알리면 정상이며 개수 정답은 0입니다(안쪽 개수는 정답 상세에 참고로 적음).",
        "- 이미지·스캔 PDF는 글자 인식 결과에 따라 차이가 날 수 있습니다.",
        "- 탐지율 옆 '95% 구간'은 Wilson 신뢰구간입니다. 두 제품의 구간이 겹치지 않으면 차이가 우연이 아니라고 볼 수 있습니다.",
        "- PI-Scan 은 판단이 어려운 번호를 버리지 않고 '의심'으로 남깁니다(D-157). '요약' 시트의 'PI-Scan 등급별' 표에 '확실·가능성 높음만'과 '의심 포함'을 나눠 적었습니다.",
        "- 개인정보 없는 파일에는 바코드·로트·접수번호 같은 함정 값을 심었고, 종류별 개수는 '요약' 시트의 '함정 값' 표에 있습니다(오탐을 파일 수가 아니라 값 수로 봄).",
        "- 모든 값은 지어낸 합성 값입니다. 실존 인물 정보가 아닙니다.",
        "",
        f"PI-Scan 참고 검사 시간(이 기계): {ref_sec:.1f}초" if ref else "PI-Scan 참고 검사: 하지 않음",
        "",
        "재현 정보 (D-147)",
        *([f"- 시드 {meta['seed']} · 정답 지문 {meta['answer_digest']} · 시료 {meta['files']}개",
           f"- PI-Scan 커밋 {meta['pi_scan_commit']} · Python {meta['python']} · {meta['os']} · Tesseract {meta['tesseract']}"]
          if meta else ["- (기록 없음)"]),
        "- '요약'·'미탐'·'과탐' 칸은 수식입니다. 엑셀·LibreOffice 로 열면 계산되고, 파이썬(openpyxl)으로 값만 읽으면 비어 있습니다.",
    ]
    for i, t in enumerate(guide, 1):
        ws.cell(i, 1, t)
    ws["A1"].font = Font(bold=True, size=14)
    ws.column_dimensions["A"].width = 120

    # 기록표
    rec = wb.create_sheet("기록표")
    fixed = ["번호", "폴더", "파일", "형식", "시험 의도", "음성(개인정보 없음)", "비교 포함\n(Y/N)", "A 제품 상태", "PI-Scan 상태(참고)"]
    cols = fixed[:]
    REC = MAIN + AUX
    for t, nm in REC:
        tag = " ※" if (t, nm) in AUX else ""
        cols += [f"{nm}{tag}\n정답", f"{nm}{tag}\nA 제품", f"{nm}{tag}\nPI-Scan(참고)"]
    cols += ["합계\n정답", "합계\nA 제품", "합계\nPI-Scan(참고)", "A 제품\n미탐(놓침)", "A 제품\n과탐(더 많음)",
             "PI-Scan\n미탐(놓침)", "PI-Scan\n과탐(더 많음)"]
    rec.append(cols)
    for c in range(1, len(cols) + 1):
        cell = rec.cell(1, c)
        cell.font, cell.fill = hdr, hfill
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    rec.row_dimensions[1].height = 45
    nf = len(fixed)
    for i, (rel, info) in enumerate(sorted(key.files.items()), 1):
        row = i + 1
        folder, _, fn = rel.rpartition("/")
        rf = ref.get(rel, {}) if ref else {}
        st = (rf.get("status", "") + (f" — {rf.get('message')}" if rf.get("message") else "")) if rf else ""
        if ref and not rf:
            st = "검사 안 함 — 지원하지 않는 확장자라 목록에 없음"
        st = st.replace("detected", "검출").replace("need_check", "확인 필요").replace("clean", "없음").replace("cannot", "검사 못 함")
        vals = [i, folder, fn, info["fmt"], info["intent"], "예" if info["neg"] else "", "Y", None, st]
        for t, _ in REC:
            vals += [info["counts"].get(t, 0), None, rf.get("counts", {}).get(t, 0) if ref else None]
        rec.append(vals)
        a = [L(nf + 1 + 3 * k) for k in range(len(MAIN))]          # 합계·미탐·과탐은 개인정보 종류만
        p = [L(nf + 2 + 3 * k) for k in range(len(MAIN))]
        s = [L(nf + 3 + 3 * k) for k in range(len(MAIN))]
        c0 = nf + 3 * len(REC) + 1
        rec.cell(row, c0, "=" + "+".join(f"{x}{row}" for x in a))
        rec.cell(row, c0 + 1, "=" + "+".join(f"N({x}{row})" for x in p))
        rec.cell(row, c0 + 2, "=" + "+".join(f"N({x}{row})" for x in s))
        rec.cell(row, c0 + 3, "=" + "+".join(f"MAX(0,{x}{row}-N({y}{row}))" for x, y in zip(a, p)))
        kx = next(k for k, (t, _) in enumerate(REC) if t == "ip_excess")      # IP 초과도 과탐 (D-158)
        xa, xs = L(nf + 2 + 3 * kx), L(nf + 3 + 3 * kx)
        rec.cell(row, c0 + 4, "=" + "+".join(f"MAX(0,N({y}{row})-{x}{row})" for x, y in zip(a, p)) + f"+N({xa}{row})")
        rec.cell(row, c0 + 5, "=" + "+".join(f"MAX(0,{x}{row}-N({y}{row}))" for x, y in zip(a, s)))
        rec.cell(row, c0 + 6, "=" + "+".join(f"MAX(0,N({y}{row})-{x}{row})" for x, y in zip(a, s)) + f"+N({xs}{row})")
        rec.cell(row, 8).fill = pfill
        for k in range(len(REC)):
            rec.cell(row, nf + 2 + 3 * k).fill = pfill
    last = len(key.files) + 1
    rec.freeze_panes = "D2"
    for c, wdt in zip(range(1, nf + 1), (5, 16, 40, 14, 34, 8, 8, 14, 24)):
        rec.column_dimensions[L(c)].width = wdt
    for c in range(nf + 1, len(cols) + 1):
        rec.column_dimensions[L(c)].width = 10
    rec.auto_filter.ref = f"A1:{L(len(cols))}{last}"

    # 요약 — 표 두 개: 전체 / '비교 포함'이 Y인 파일만 (두 제품이 모두 읽은 형식만 고르는 데 씀)
    sm = wb.create_sheet("요약", 1)
    rng = lambda col: f"기록표!${col}$2:${col}${last}"      # noqa: E731
    neg_col, inc_col = L(6), L(7)
    head = ["종류", "정답", "A 제품\n검출 합계", "A 제품\n정답 탐지", "A 제품\n미탐", "A 제품\n과탐",
            "A 제품\n탐지율", "PI-Scan\n검출 합계", "PI-Scan\n정답 탐지", "PI-Scan\n미탐", "PI-Scan\n과탐", "PI-Scan\n탐지율",
            "A 제품\n95% 구간", "PI-Scan\n95% 구간"]
    kx = next(k for k, (t, _) in enumerate(REC) if t == "ip_excess")
    XP, XS = f"N(+{rng(L(nf + 2 + 3 * kx))})", f"N(+{rng(L(nf + 3 + 3 * kx))})"

    def ci(hit, n):
        lo, hi = wilson_formula(hit, n)
        return f'=IF(N({n})=0,"-",TEXT({lo},"0.0%")&"~"&TEXT({hi},"0.0%"))'

    def table(title, cond):
        sm.append([title])
        sm.cell(sm.max_row, 1).font = Font(bold=True, size=12)
        sm.append(head)
        hr = sm.max_row
        for c in range(1, len(head) + 1):
            cell = sm.cell(hr, c)
            cell.font, cell.fill = hdr, hfill
            cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
        sm.row_dimensions[hr].height = 32
        first = hr + 1
        for k, (t, nm) in enumerate(REC):
            a, p, s = L(nf + 1 + 3 * k), L(nf + 2 + 3 * k), L(nf + 3 + 3 * k)
            r = sm.max_row + 1
            A, P, S = rng(a), f"N(+{rng(p)})", f"N(+{rng(s)})"
            miss = lambda X: f"=SUMPRODUCT({cond}(({A}-{X})>0)*({A}-{X}))"      # noqa: E731
            over = lambda X: f"=SUMPRODUCT({cond}(({X}-{A})>0)*({X}-{A}))"      # noqa: E731
            ex_p = f"+SUMPRODUCT({cond}{XP})" if t == "ip" else ""          # IP 초과는 IP 검출·과탐에 넣음 (D-158)
            ex_s = f"+SUMPRODUCT({cond}{XS})" if t == "ip" else ""
            sm.append([nm + (" ※" if (t, nm) in AUX else ""), f"=SUMPRODUCT({cond}{A})",
                       f"=SUMPRODUCT({cond}{P}){ex_p}", f"=B{r}-E{r}", miss(P), over(P) + ex_p, f"=IF(B{r}=0,\"-\",D{r}/B{r})",
                       f"=SUMPRODUCT({cond}{S}){ex_s}", f"=B{r}-J{r}", miss(S), over(S) + ex_s, f"=IF(B{r}=0,\"-\",I{r}/B{r})",
                       ci(f"D{r}", f"B{r}"), ci(f"I{r}", f"B{r}")])
        lastm = first + len(MAIN) - 1
        r = sm.max_row + 1
        sm.append(["주요 10종 합계"] + [f"=SUM({L(c)}{first}:{L(c)}{lastm})" for c in range(2, 7)] + [f"=IF(B{r}=0,\"-\",D{r}/B{r})"] +
                  [f"=SUM({L(c)}{first}:{L(c)}{lastm})" for c in range(8, 12)] + [f"=IF(B{r}=0,\"-\",I{r}/B{r})",
                                                                                    ci(f"D{r}", f"B{r}"), ci(f"I{r}", f"B{r}")])
        for c in range(1, len(head) + 1):
            sm.cell(r, c).font = Font(bold=True)
        r2 = sm.max_row + 1
        negp = "+".join(f"SUMPRODUCT({cond}({rng(neg_col)}=\"예\")*N(+{rng(L(nf + 2 + 3 * k))}))" for k in list(range(len(MAIN))) + [kx])
        negs = "+".join(f"SUMPRODUCT({cond}({rng(neg_col)}=\"예\")*N(+{rng(L(nf + 3 + 3 * k))}))" for k in list(range(len(MAIN))) + [kx])
        sm.append(["개인정보 없는 파일의 검출(오탐)", "", f"={negp}", "", "", "", "", f"={negs}"])
        for rr in range(first, r2 + 1):
            for c in (7, 12):
                sm.cell(rr, c).number_format = "0.0%"
        sm.append([])

    table("① 전체 파일", "")
    table("② 비교 포함(Y) 파일만 — 기록표의 '비교 포함' 열에서 N으로 바꾼 파일은 빠짐", f"({rng(inc_col)}=\"Y\")*")

    # ③ 함정 값 기준 (5판): 개인정보 없는 파일에 심은 함정 값 수 — 오탐을 파일 수가 아니라 값 수로 본다
    traps = collections.Counter()
    for info in key.files.values():
        if info["neg"] and not info["locked"]:
            traps.update(info.get("traps") or {})
    if traps:
        sm.append(["③ 개인정보 없는 파일의 함정 값 (종류별로 심은 개수)"])
        sm.cell(sm.max_row, 1).font = Font(bold=True, size=12)
        nt = sum(traps.values())
        sm.append(["함정 값 합계", nt, "검출(오탐) 합계는 ①표 마지막 줄. 함정 값 1개당 검출 수 = 오탐 ÷ 함정 값"])
        for kind, n in sorted(traps.items(), key=lambda x: -x[1]):
            sm.append([f"  {TRAP_NAME.get(kind, kind)}", n])
        sm.append([])

    # ④ PI-Scan 등급별 (이 기계 참고값, 정적인 값): '의심'을 빼고 보면 탐지율·오탐이 어떻게 바뀌는지
    if ref:
        sm.append(["④ PI-Scan 등급별 (참고 검사 값) — '확실·가능성 높음만' / '의심 포함'"])
        sm.cell(sm.max_row, 1).font = Font(bold=True, size=12)
        sm.append(["종류", "정답", "정답 탐지\n(확실·가능성 높음)", "탐지율", "정답 탐지\n(의심 포함)", "탐지율",
                   "개인정보 없는 파일 검출\n(확실·가능성 높음)", "개인정보 없는 파일 검출\n(의심 포함)"])
        hr = sm.max_row
        for c in range(1, 9):
            cell = sm.cell(hr, c)
            cell.font, cell.fill = hdr, hfill
            cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
        tot = [0] * 5
        for t, nm in MAIN:
            ans = hit_sl = hit_all = fp_sl = fp_all = 0
            for rel, info in key.files.items():
                if info["locked"]:
                    continue
                a_ = info["counts"].get(t, 0)
                rf = ref.get(rel, {})
                f_all = rf.get("counts", {}).get(t, 0) + (rf.get("counts", {}).get("ip_excess", 0) if t == "ip" else 0)
                f_sl = rf.get("counts_sl", {}).get(t, 0) + (rf.get("counts_sl", {}).get("ip_excess", 0) if t == "ip" else 0)
                ans += a_
                hit_all += min(a_, f_all)
                hit_sl += min(a_, f_sl)
                if info["neg"]:
                    fp_all += f_all
                    fp_sl += f_sl
            for i, v in enumerate((ans, hit_sl, hit_all, fp_sl, fp_all)):
                tot[i] += v
            sm.append([nm, ans, hit_sl, hit_sl / ans if ans else "-", hit_all, hit_all / ans if ans else "-", fp_sl, fp_all])
        sm.append(["주요 10종 합계", tot[0], tot[1], tot[1] / tot[0] if tot[0] else "-", tot[2], tot[2] / tot[0] if tot[0] else "-",
                   tot[3], tot[4]])
        for rr in range(hr + 1, sm.max_row + 1):
            for c in (4, 6):
                sm.cell(rr, c).number_format = "0.0%"
        sm.cell(sm.max_row, 1).font = Font(bold=True)
        sm.append([])
    for t in ("정답 탐지 = 정답 − 미탐 (파일·종류마다 정답 개수까지만 인정). 탐지율 = 정답 탐지 ÷ 정답.",
              "검출 합계 = 제품이 센 개수 그대로(오탐 포함). 과탐 = 정답보다 많이 센 개수.",
              "※ 법인등록번호·사업자등록번호는 개인정보가 아니지만 A 제품 기본 패턴이라 따로 셈(주요 10종 합계에서 뺌). "
              "법인·사업자·건강보험증번호는 PI-Scan 기본 설정에서 꺼져 있어(설정에서 켜면 검사, D-150) 기본 설정으로 잰 PI-Scan 값은 0. 건강보험증번호를 끄면 '기타 식별번호'로 잡힐 수 있음."):
        sm.append([t])
    sm.column_dimensions["A"].width = 30
    for c in range(2, len(head) + 1):
        sm.column_dimensions[L(c)].width = 12

    # PI-Scan 전용 종류
    ex = wb.create_sheet("PI-Scan 전용 종류")
    ex.append(["파일"] + [f"{nm} 정답" for _, nm in EXTRA] + [f"{nm} PI-Scan(참고)" for _, nm in EXTRA])
    for c in range(1, 2 * len(EXTRA) + 2):
        ex.cell(1, c).font, ex.cell(1, c).fill = hdr, hfill
    for rel, info in sorted(key.files.items()):
        rf = (ref or {}).get(rel, {}).get("counts", {})
        ex.append([rel] + [info["counts"].get(t, 0) for t, _ in EXTRA] + [rf.get(t, 0) if ref else None for t, _ in EXTRA])
    ex.column_dimensions["A"].width = 60

    # 정답 상세
    dt_ = wb.create_sheet("정답 상세")
    dt_.append(["파일", "안쪽 위치", "문서", "줄(행)", "종류", "값(합성)", "비고"])
    for c in range(1, 8):
        dt_.cell(1, c).font, dt_.cell(1, c).fill = hdr, hfill
    for rel, info in sorted(key.files.items()):
        note = "암호 — 정답 개수에는 넣지 않음(참고)" if info["locked"] else info["expect"]
        if info["locked"]:
            for t, n in info["inner_counts"].items():
                dt_.append([rel, "", "", "", TYPE_NAME.get(t, t), f"{n}개 (암호 안쪽)", note])
            continue
        for member, title, li, t, v in info["detail"]:
            dt_.append([rel, member, title, li, TYPE_NAME.get(t, t), v, note])
    for c, wdt in zip("ABCDEFG", (55, 40, 28, 7, 14, 34, 40)):
        dt_.column_dimensions[c].width = wdt
    dt_.freeze_panes = "A2"
    p = os.path.join(out, "정답표.xlsx")
    wb.save(p)
    return p


README = """PI-Scan · A 제품 비교 시험(BMT) 시료 묶음
============================================

모든 개인정보 값은 지어낸 합성 값입니다 (실존 인물 정보 아님).

구성
- BMT_시료\\          검사할 폴더 (이 폴더를 통째로 시험 PC의 새 폴더에 복사)
- 정답표.xlsx         정답(파일×종류 개수), A 제품 결과를 적는 기록표, 자동 요약
- 정답.json           같은 정답을 기계가 읽는 형식으로

BMT_시료 폴더
 01_텍스트       txt(UTF-8·CP949)·log·md·html·json·xml·csv(UTF-8·CP949)·tsv
 02_오피스       docx(본문·머리글/바닥글)·xlsx·xls·pptx(표·발표자 메모)·doc·ppt·odt·ods·odp
 03_한글_RTF     hwpx·rtf
 04_PDF          글자 PDF, 스캔(이미지) PDF
 05_이미지       png·jpg (흐림·작은 글씨·기울어짐 포함, 글자 인식 필요)
 06_전자우편     eml (본문 + docx·xlsx 첨부)
 07_압축         zip·7z·jar·tar.gz, 다단계(1~7단계, zip→7z→zip 섞임), 암호 zip·7z·PDF
 08_확장자변조   docx→.jpg, xlsx→.dat, pdf→.png, zip→.jpg, hwpx→.bak, txt→.tmp, 확장자 없음 등
                 + 압축(zip·7z·tar.gz)·메일 첨부 안의 파일 확장자 변조
 09_오탐함정     가린 값·바코드·주문번호·운송장·접수번호 (검출되면 오탐)
                 + 법인등록번호·사업자등록번호 (개인정보는 아니지만 A 제품 패턴 — '※' 열에 따로 셈)
 10_대용량       CSV 10만 행, 엑셀 3만 행, 큰 로그(개인정보는 앞·25·50·75·99.5% 위치), 작은 파일 500개 zip

시험 순서
1. 시험 PC에 빈 폴더(예: C:\\BMT)를 만들고 BMT_시료 폴더를 복사합니다.
2. A 제품 설정을 확인합니다 (공정한 비교를 위해 가능한 한 넓게).
   - 검사 설정 > 패턴 설정: 14종 모두 체크, '반복 횟수' 모두 1 (기본값 그대로면 됨)
   - 속성 설정 탭의 값(압축 단계·파일 크기 상한·이미지 검사 등)을 사진이나 메모로 남겨 두기
   - 압축 파일 검사 켬, 다단계 압축 단계는 최댓값으로
   - 이미지(OCR) 검사가 있으면 켬
   - 파일 크기 상한이 있으면 값을 적어 둠 (10_대용량 결과 해석에 필요)
3. 그 폴더만 대상으로 검사하고 걸린 시간을 적습니다 (시작~끝).
4. 결과를 파일별로 내보내기(엑셀·CSV)할 수 있으면 내보내서, 정답표.xlsx '기록표'의 노란 칸에 종류별 개수를 옮깁니다.
5. 같은 PC에서 PI-Scan 으로도 같은 폴더를 검사해 '참고' 열을 바꿔 적으면 같은 조건 비교가 됩니다.

판단 기준
- 미탐(놓침) = 정답보다 적게 잡은 개수, 과탐(더 많음) = 정답보다 많이 잡은 개수
- 09_오탐함정 과 '음성' 표시 파일에서 나온 검출은 모두 오탐
- 암호 파일은 '암호·열 수 없음'으로 알리면 정상 (개수 정답 0)
- 이미지·스캔 PDF는 글자 인식 차이로 몇 개 다를 수 있음
- 08_확장자변조: 실제 형식대로 열어 검사하면 정답, 확장자만 보고 건너뛰면 미탐

다시 만들기
  python3 tools/bmt/make_bmt.py <출력 폴더>      (같은 씨앗값이면 항상 같은 시료)
  python3 tools/bmt/make_bmt.py <출력 폴더> --variants 12   (문서별 변형 수를 늘려 파일 수 늘림)
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--big-mb", type=int, default=60)
    ap.add_argument("--no-reference", action="store_true")
    ap.add_argument("--variants", type=int, default=6, help="(4판) 문서마다 값을 바꾼 변형 수 (기본 6 = 628개, 12 = 1,158개 — 늘리면 파일 수가 늘어남)")
    ap.add_argument("--edition", type=int, default=4, choices=(4, 5),
                    help="시료 판: 4 = 4판(재현용, 기본), 5 = 5판 A단계(형식별 목표 개수 약 2,300개, D-158)")
    a = ap.parse_args()
    if not FONT:
        sys.exit("한글 글꼴이 없습니다 (PDF·이미지 시료에 필요)")
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()
    if a.edition == 5:
        import edition5
        key = edition5.build5(a.out, a.seed, a.big_mb)
    else:
        key = build(a.out, a.seed, a.big_mb, a.variants)
    print(f"시료 {len(key.files)}개 생성 ({time.time() - t0:.1f}초)")
    ref, sec = (None, 0.0)
    if not a.no_reference:
        ref, sec = reference_scan(os.path.join(a.out, "BMT_시료"))
        apply_ip_split(ref, key)
        print(f"PI-Scan 참고 검사 {sec:.1f}초")
    meta = run_meta(a.seed, key)
    with open(os.path.join(a.out, "정답.json"), "w", encoding="utf-8") as fh:
        json.dump({"seed": a.seed, "edition": a.edition, "variants": a.variants if a.edition == 4 else None, "meta": meta,
                   "plan": getattr(key, "plan", None),
                   "files": {k: {x: v.get(x) for x in ("fmt", "intent", "counts", "locked", "neg", "expect", "traps")}
                                             for k, v in key.files.items()},
                   "pi_scan_reference": ref, "pi_scan_seconds": sec}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out, "README.txt"), "w", encoding="utf-8-sig", newline="\r\n") as fh:
        if a.edition == 5:
            import edition5
            fh.write(edition5.README5)
        else:
            fh.write(README)
    write_answer(a.out, key, ref, sec, meta)
    if a.edition == 5:
        # 무결성 검사용 심은 값 상세(합성 값 — 정답표 '정답 상세' 시트와 같은 내용)와 재현 정보 (D-158)
        with open(os.path.join(a.out, "정답상세.json"), "w", encoding="utf-8") as fh:
            json.dump({k: v["detail"] for k, v in key.files.items()}, fh, ensure_ascii=False)
        import verify5
        n, summary = verify5.verify(a.out, " ".join(["python3", "tools/bmt/make_bmt.py", "<출력 폴더>"] + sys.argv[2:]))
        print(summary)
        if n:
            print(f"※ 무결성 검사에서 문제 {n}건 — 무결성검사.txt 확인")
    print("완료:", a.out)


if __name__ == "__main__":
    main()
