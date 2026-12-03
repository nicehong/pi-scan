"""업무 문서 모양 시료 (D-134). 실제 개인정보는 쓰지 않는다 — 모든 값은 정해진 씨앗값으로 지어낸 값.

문서 하나 = 줄 목록(txt) 또는 행 목록(csv, 첫 행은 열 제목). 칸 구분은 '|'.
자리표시:
  {P:종류}  개인정보 (정답) — name·mobile·tel·email·rrn·card·account·address·vehicle·driver·passport·birth·password·ip·other_id
  {F:종류}  개인정보가 아닌 채움 값 — 문서번호·금액·날짜 등 (여기서 나온 검출은 모두 오탐)
neg = 개인정보가 없는 문서, pos = 개인정보가 섞인 문서(정답 밖의 검출은 오탐).
"""
from __future__ import annotations

import random
import re

NAMES = ("박서연 한도윤 최지훈 정다은 윤서준 강민지 조하은 임수아 오예준 서시우 신지호 권유진 황민준 안서현 송지민 "
         "류하준 홍채윤 문태윤 배수빈 남궁민서 김도현 이서윤 장현우 노은서 하지원").split()
ROADS = ("서울특별시 강남구 테헤란로", "서울특별시 마포구 월드컵로", "부산광역시 해운대구 해운대로", "대구광역시 수성구 달구벌대로",
         "경기도 성남시 분당구 판교역로", "강원특별자치도 춘천시 중앙로", "전라남도 나주시 빛가람로")
BANKS = ("국민은행", "신한은행", "우리은행", "하나은행", "농협은행", "기업은행", "카카오뱅크")
W = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def _rrn(r):
    while True:
        body = f"{r.randint(55, 99):02d}{r.randint(1, 12):02d}{r.randint(1, 28):02d}{r.choice('12')}{r.randint(0, 99999):05d}"
        c = (11 - sum(int(a) * b for a, b in zip(body, W)) % 11) % 10
        if len(set(body)) > 4:
            return f"{body[:6]}-{body[6:]}{c}"


def _luhn(prefix, r, n=16):
    d = [int(x) for x in prefix] + [r.randint(0, 9) for _ in range(n - 1 - len(prefix))]
    s = 0
    for i, x in enumerate(reversed(d)):
        x = x * 2 if i % 2 == 0 else x
        s += x - 9 if x > 9 else x
    d.append((10 - s % 10) % 10)
    x = "".join(map(str, d))
    return f"{x[:4]}-{x[4:8]}-{x[8:12]}-{x[12:]}"


def _digits(r, n):
    while True:
        v = "".join(str(r.randint(0, 9)) for _ in range(n))
        if len(set(v)) >= min(n, max(2, n // 2)) and v[0] != "0":    # 반복 무늬(1111 등) 피함
            return v


PII = {
    "name": lambda r: r.choice(NAMES),
    "mobile": lambda r: f"010-{r.randint(2, 9)}{_digits(r, 3)}-{_digits(r, 4)}",
    "tel": lambda r: r.choice((f"02-{r.randint(2, 9)}{_digits(r, 3)}-{_digits(r, 4)}",
                               f"031-{r.randint(2, 9)}{_digits(r, 2)}-{_digits(r, 4)}")),
    "email": lambda r: f"{r.choice(('dyhan', 'sypark', 'jhchoi', 'msyoon', 'kangmj'))}{r.randint(10, 99)}@example.com",
    "rrn": _rrn,
    "card": lambda r: _luhn(r.choice(("5409", "4570", "9410")), r),
    "account": lambda r: f"{_digits(r, 3)}-{_digits(r, 3)}-{_digits(r, 6)}",
    "address": lambda r: f"{r.choice(ROADS)} {r.randint(10, 480)}",
    "vehicle": lambda r: f"{r.randint(12, 69)}{r.choice('가나다라마거너더러머버서어저')}{_digits(r, 4)}",
    "driver": lambda r: f"{r.randint(11, 28)}-{_digits(r, 2)}-{_digits(r, 6)}-{_digits(r, 2)}",
    "passport": lambda r: f"M{_digits(r, 8)}",
    "birth": lambda r: f"{r.randint(1955, 2001)}.{r.randint(1, 12):02d}.{r.randint(1, 28):02d}",
    "password": lambda r: r.choice(("Qw!9zx72k", "Tmp4821!a", "Zx81!qwe", "Ab7#kLm29", "Hn5$pq83r")),
    "ip": lambda r: f"{r.choice((61, 112, 175, 211))}.{r.randint(10, 250)}.{r.randint(10, 250)}.{r.randint(10, 250)}",
    "other_id": lambda r: f"{r.randint(2015, 2026)}{_digits(r, 4)}",
}

FILL = {
    "docno": lambda r: f"제{r.randint(2024, 2026)}-{r.randint(10, 999)}호",
    "date": lambda r: f"{r.randint(2024, 2026)}. {r.randint(1, 12)}. {r.randint(1, 28)}.",
    "isodate": lambda r: f"{r.randint(2024, 2026)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}",
    "time": lambda r: f"{r.randint(9, 17)}:{r.choice(('00', '30'))}",
    "amount": lambda r: f"{r.randint(1, 999):,}{r.choice((',000', ',500,000', '00,000'))}원",
    "won": lambda r: f"{r.randint(1, 98)}억 {r.randint(1, 9)}천만원",
    "count": lambda r: str(r.randint(2, 480)),
    "pct": lambda r: f"{r.randint(1, 99)}.{r.randint(0, 9)}%",
    "ver": lambda r: f"{r.randint(1, 9)}.{r.randint(0, 20)}.{r.randint(0, 30)}",
    "ver4": lambda r: f"{r.randint(1, 9)}.{r.randint(0, 9)}.{r.randint(0, 9)}.{r.randint(10, 999)}",
    "budget": lambda r: f"{r.randint(1000, 9999)}-{r.randint(100, 999)}-{r.randint(100, 999)}",
    "code": lambda r: f"R{r.randint(24, 26)}BK{_digits(r, 8)}",
    "port": lambda r: str(r.choice((22, 80, 443, 3306, 5432, 8080, 8443))),
    "uuid": lambda r: "-".join("".join(r.choice("0123456789abcdef") for _ in range(n)) for n in (8, 4, 4, 4, 12)),
    "sha": lambda r: "".join(r.choice("0123456789abcdef") for _ in range(40)),
    "tel_rep": lambda r: f"{r.choice(('1588', '1544', '1661'))}-{_digits(r, 4)}",
    "screen": lambda r: f"{r.choice(('USR', 'ADM', 'CMN'))}-{r.randint(1, 30):03d}",
    "article": lambda r: f"제{r.randint(2, 40)}조제{r.randint(1, 5)}항제{r.randint(1, 9)}호",
    "zip": lambda r: _digits(r, 5),
    "orgaddr": lambda r: r.choice(("세종특별자치시 도움6로 11", "대구광역시 동구 첨단로 53", "전라북도 전주시 덕진구 기린대로 418")),
}

# ------------------------------------------------------------------ 개인정보가 없는 문서 (여기서 나온 검출은 모두 오탐)
NEG = {
    "공고문": ("txt", [
        "{F:docno}", "정보시스템 고도화 사업 입찰 공고",
        "1. 사업명: 인공지능 학습 데이터 품질 관리 체계 구축",
        "2. 사업기간: 계약일로부터 {F:count}일", "3. 사업예산: 금{F:won}(부가가치세 포함)",
        "4. 입찰 방식: 제한경쟁입찰(협상에 의한 계약)",
        "5. 제안서 제출 마감: {F:date}({F:time}까지), 조달청 국가종합전자조달시스템",
        "6. 제안설명회: {F:date} {F:time}, 본원 대회의실",
        "7. 입찰참가자격: 「소프트웨어 진흥법」 {F:article}에 따른 사업자",
        "8. 기타 문의: 고객센터 대표번호 {F:tel_rep}",
        "제출처: {F:orgaddr}",
        "공고 {F:docno} 관련 질의는 {F:date}까지 전자조달시스템으로 등록하시기 바랍니다.",
        "평가 결과 상위 {F:count}개 업체를 대상으로 협상합니다.",
    ]),
    "제안서 본문": ("txt", [
        "Ⅰ. 사업 개요", "과제번호 {F:code}",
        "본 사업은 3D 이미지영상 어노테이션 도구를 고도화하여 학습 데이터 품질을 높이는 것을 목표로 한다.",
        "Ⅱ. 수행 조직", "사업 총괄 PM은 착수 후 {F:count}일 안에 수행계획서를 제출한다.",
        "PMO 운영: 주간 보고와 월간 보고를 통해 일정과 위험을 관리한다.",
        "품질 담당 PL 1명, 개발 PL 2명, 분석 PL 1명을 둔다.",
        "총괄 책임자는 발주기관 담당 부서와 협의하여 일정을 조정한다.",
        "Ⅲ. 추진 일정", "착수 {F:date}, 중간보고 {F:date}, 완료보고 {F:date}",
        "Ⅳ. 소요 예산", "인건비 {F:amount}, 장비비 {F:amount}, 기타 {F:amount}",
        "참여 인력 {F:count}명, 투입 공수 {F:count} M/M",
        "예산으로 {F:count}명 규모의 교육을 운영한다.",
        "평가 1등급 기준 충족률 {F:pct}",
    ]),
    "기능 설명서": ("csv", [
        "화면ID|화면명|설명",
        "{F:screen}|로그인|아이디와 비밀번호 확인 후 로그인 됩니다. 로그인이 완료되면 메인화면으로 이동합니다.",
        "{F:screen}|회원가입|신규 사용자는 공유 데이터 플랫폼 링크를 통해 회원가입합니다.",
        "{F:screen}|아이디 찾기|아이디찾기 클릭 시 통합 플랫폼 아이디찾기로 페이지 이동됩니다.",
        "{F:screen}|비밀번호 찾기|이메일을 입력하고 이메일 인증 버튼을 클릭 후 이메일로 발송되는 인증코드를 입력합니다.",
        "{F:screen}|비밀번호 변경|인증 후, 클릭 시 비밀번호 수정페이지로 이동합니다.",
        "{F:screen}|정보 수정|수정 버튼 클릭 시 수정을 확인하는 팝업이 나타납니다.",
        "{F:screen}|휴대폰 인증|연락처를 입력하고 SMS 인증 버튼을 클릭 후 문자로 발송되는 인증 번호를 입력합니다.",
    ]),
    "기능 설명서(열 제목 비밀번호)": ("csv", [
        "구분|비밀번호 찾기|비밀번호 변경",
        "1|이메일 인증 후 임시 번호를 발송합니다.|현재 비밀번호를 확인한 뒤 새 비밀번호를 입력합니다.",
        "2|분실 시 통합 플랫폼에서 찾기를 하셔야 합니다.|변경 주기는 90일입니다.",
    ]),
    "회의록": ("txt", [
        "회의록", "일시: {F:date} {F:time}", "장소: 본관 3층 중회의실",
        "참석: 정보화팀 외 {F:count}명, 각 부서 담당자", "작성: 정보화팀",
        "안건 1. 개인정보 검출 도구 도입 검토",
        "- 담당 부서는 시범 운영 결과를 {F:date}까지 보고한다.",
        "- 인사 팀장이 교육 일정을 안내하였다.", "- 문의 사항은 대표번호 {F:tel_rep}로 한다.",
        "결정 사항: 시범 운영 대상 {F:count}개 부서, 예산 {F:amount}",
        "다음 회의: {F:date} {F:time}",
    ]),
    "예산표": ("csv", [
        "항목|예산과목|금액|비고",
        "인건비|{F:budget}|{F:amount}|참여 인력 {F:count}명",
        "장비 구입|{F:budget}|{F:amount}|서버 {F:count}대",
        "용역비|{F:budget}|{F:amount}|계약번호 {F:docno}",
        "여비|{F:budget}|{F:amount}|국내 출장",
        "합계||{F:amount}|",
    ]),
    "설정 파일": ("txt", [
        "[database]", "host = db.internal.example", "port = {F:port}", "user = app_reader",
        "password = ${{DB_PASS}}", "pool_size = {F:count}", "timeout = 30",
        "reset_password = false", "[app]", "version = {F:ver}", "build = {F:ver4}",
        "netmask = 255.255.255.0", "broadcast = 224.0.0.1", "session_id = {F:uuid}",
        "checksum = {F:sha}", "log_path = /var/log/app/{F:isodate}.log",
    ]),
    "법령 인용": ("txt", [
        "「개인정보 보호법」 제2조제1호에 따른 개인정보를 말한다.",
        "같은 법 {F:article}에 따라 고유식별정보를 처리할 수 없다.",
        "별표 1 제3호 가목 및 나목의 기준을 따른다.", "시행일: {F:date}",
        "부칙 제2조(경과조치) 이 영 시행 당시 종전의 규정에 따라 처리한 것은 이 영에 따라 처리한 것으로 본다.",
        "[본조신설 {F:isodate}]", "표 1.2.3.4 처리 단계별 보호조치",
    ]),
    "통계표": ("csv", [
        "지역|대상 인원|참여 인원|참여율",
        "서울|{F:count}|{F:count}|{F:pct}", "부산|{F:count}|{F:count}|{F:pct}",
        "대구|{F:count}|{F:count}|{F:pct}", "세종|{F:count}|{F:count}|{F:pct}",
        "강원 춘천시|{F:count}|{F:count}|{F:pct}",
    ]),
    "기술 문서": ("txt", [
        "시스템 구성도 v{F:ver}", "웹 서버 {F:count}대, 데이터베이스 서버 2대(이중화)",
        "서비스 포트 {F:port}, 관리 포트 {F:port}", "서브넷 마스크 255.255.255.0, 게이트웨이는 망 관리 지침에 따른다.",
        "배포 버전: {F:ver4}", "작업 번호 {F:uuid}", "해시값 {F:sha}",
        "최종 수정 {F:isodate} {F:time}", "우편번호 {F:zip}",
    ]),
}

# ------------------------------------------------------------------ 개인정보가 섞인 문서 (정답: {P:…})
POS = {
    "제안서 수행조직": ("txt", [
        "Ⅱ. 수행 조직 및 인력",
        "성명 · 전화 : (총괄){P:name} PM · {P:mobile},",
        "성명/연락처: {P:name} / {P:mobile}",
        "품질 담당 {P:name} 책임연구원, 개발 PL {P:name}",
        "사업 책임: {P:name} PMO",
        "문의: {P:name} 주무관({P:tel}), 이메일 {P:email}",
    ]),
    "문서 이력": ("csv", [
        "버전|일자|내용|작성자",
        "V1.0|{F:isodate}|최초 작성|{P:name}",
        "V1.1|{F:isodate}|최초 작성 {P:name} {P:name}|",
        "V1.2|{F:isodate}|검토 반영 (검토자: {P:name}·{P:name})|",
    ]),
    "회원 명부": ("csv", [
        "성명|생년월일|휴대전화|주소|이메일",
        "{P:name}|{P:birth}|{P:mobile}|{P:address}|{P:email}",
        "{P:name}|{P:birth}|{P:mobile}|{P:address}|{P:email}",
        "{P:name}|{P:birth}|{P:mobile}|{P:address}|{P:email}",
    ]),
    "신청서": ("txt", [
        "개인정보 수집·이용 동의서", "성명: {P:name}", "주민등록번호: {P:rrn}",
        "주소: {P:address}", "연락처: {P:mobile}",
        "환불 계좌: 국민은행 {P:account} 예금주 {P:name}",
        "신청일 {F:date}",
    ]),
    "계정 안내": ("txt", [
        "계정 발급 안내", "아이디: app_admin",
        "초기비밀번호: {P:password}", "DB_PASSWORD={P:password}",
        "관리 서버 IP {P:ip}, 포트 {F:port}", "비밀번호: {P:password}",
    ]),
    "출입·차량 신청": ("txt", [
        "출입 신청서", "신청인 성명: {P:name}", "차량번호: {P:vehicle}",
        "운전면허번호 {P:driver}", "여권번호: {P:passport}", "사번: {P:other_id}",
    ]),
    "보고서 문장": ("txt", [
        "이번 점검은 담당 {P:name} 주무관({P:mobile})이 진행하였다.",
        "회의 참석: 작성 {P:name}, {P:name} 및 {P:name}",
        "결과는 {P:name} 과장님께 보고하였다.",
        "관련 문의는 정보화팀({F:tel_rep})으로 하시기 바랍니다.",
    ]),
    "카드 결제": ("txt", [
        "법인카드 사용 내역", "카드번호 {P:card}", "결제 금액 {F:amount}, 승인일 {F:date}",
        "결제 담당자 {P:name}, 연락처 {P:mobile}",
    ]),
}

_PH = re.compile(r"\{(P|F):(\w+)\}")


def _fill(line: str, r: random.Random):
    """자리표시를 채운 줄과 정답 [(종류, 시작, 끝)]"""
    out, spans, pos = [], [], 0
    for m in _PH.finditer(line):
        out.append(line[pos:m.start()])
        start = sum(len(x) for x in out)
        kind, what = m.groups()
        v = (PII if kind == "P" else FILL)[what](r)
        out.append(v)
        if kind == "P":
            spans.append((what, start, start + len(v)))
        pos = m.end()
    out.append(line[pos:])
    return "".join(out).replace("{{", "{").replace("}}", "}"), spans


def build(variants: int = 3, seed: int = 20261204):
    """[{'doc', 'neg', 'fmt', 'n', 'lines': [(글, 정답)] }] — 같은 씨앗값이면 항상 같은 시료"""
    docs = []
    for neg, table in ((True, NEG), (False, POS)):
        for title, (fmt, lines) in table.items():
            for n in range(variants):
                r = random.Random(f"{seed}:{title}:{n}")
                docs.append({"doc": title, "neg": neg, "fmt": fmt, "n": n,
                             "lines": [_fill(ln, r) for ln in lines]})
    return docs
