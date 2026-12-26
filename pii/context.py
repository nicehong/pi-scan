"""레코드 단위 결합 판단과 민감정보 표지 (설계서 2.4·2.5)."""
from __future__ import annotations

import bisect
import functools
import os
import re

from .detectors import Finding, known_name, shape_only_name
from .legal_basis import CATEGORIES
from .settings import GRADE_ORDER, resource_dir

IDENTIFIER_CATS = {"A", "B", "C"}
RAISE = {"suspect": "likely", "likely": "sure", "sure": "sure"}
KCD = re.compile(r"(?<![A-Za-z0-9])[A-Z]\d{2}(?:\.\d{1,2})?(?![A-Za-z0-9])")
_name_shaped = None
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
           r"전과(?!목|정|제|하|\s*(?:같|동일|비교|비슷|다르|다른|다름|달리|후\b|대비|\()"
           r"|\s*(?:신청|희망|승인|허가|전형|모집|시기|절차|요강|안내|학과|및\s*(?:복수|부)전공)|\s+\S{1,6}\s*(?:후|이후|뒤)(?![가-힣]))",
    "수형": r"(?<!특)수형(?!목|태|자원|상)",
    "국적": r"(?<![전다초범])국적",
    "인종": r"(?:(?<![가-힣])|(?<=유색)|(?<=소수)|(?<=혼혈)|(?<=다))인종(?!\s?(?:차별|청소|주의|갈등|화합|[·ㆍ,/]|이나|및|등))",
    "민족": r"(?:(?<=소수)민족|민족(?=\s*(?:[:：|=\t]|구분|명(?!절))))",               # '우리 민족'·'배달의민족'·'민족 고유의 명절'은 그 사람의 민족이 아님
    "임신": r"(?:(?<![가-힣])임신|임신(?!고|탁|청|분|규|용|임|설))",
    "입원": r"(?<![편가수구도유신전투취매삽반출])입원(?!실(?!\s?\d)|병동|전담|의학|\s?가능|\s?일당|\s?보험)",
    "수술": r"수술(?!실(?!\s?(?:입실|이송|도착|\d))|센터|간호|복(?![가-힣])|용|기구|도구|로봇|장갑|가운|\s(?:장면|기법|로봇|장비|기구|도구|시스템))",
    "입당": r"(?<![가-힣])입당(?!시|일|초|사|해)",
    "탈당": r"(?<![가-힣])탈당",
    "당원": r"(?<![담해배식상수건일할병성비])당원(?!천)",
    "조합원": r"(?<![비준])조합원(?!입주권|총회|아파트|분양|주택)",
    "처방": r"(?<![대조약])처방(?!안(?!내)|침|향|전전달|전달|조제|의약품|\s?시스템)",
    "질환": r"질환(?!경|산|원)",
    "상병": r"상병(?!리|수당)",
    "병명": r"(?<![장사])병명(?!단|부|령)",
    "정신과": r"(?:(?<![가-힣])|(?<=신경)|(?<=일반)|(?<=협동)|(?<=사회)|(?<=소아)|(?<=노인)|(?<=병원))정신과",
    "종교": r"(?:(?<![가-힣])|(?<=무)|(?<=타)|(?<=비)|(?<=특정)|(?<=신흥)|(?<=기성))종교"
           r"(?!\s?(?:단체|시설|계(?![가-힣]{2})|적|의식|행사|용지|부지|건물|법인|지도자|문화|학|중립|편향|차별|화합|갈등|재단|기관|부문|분야|음악|예술|전쟁|교육|과목|인소득|관련))",
    "신앙": r"(?<!민간)(?<!민속)(?<!토착)(?<!무속)(?<!전통)신앙",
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
    if w in _PLACE_WORDS and _FAITH.search(text, max(0, i - 300), i + 300) is None:
        if places is None or _PLACE_AFTER.match(text, i + len(w)) or _ADDR_BEFORE.search(text, max(0, i - 60), i):
            return False
        k = bisect.bisect_right(places, i, key=lambda p: p[1]) - 1         # 바로 앞에서 끝난 주소 (places 는 자리 순서)
        if k >= 0 and i <= places[k][1] + 30 and "|" not in text[places[k][1]:i] and "\n" not in text[places[k][1]:i]:
            return False
    return True


# ---- 낱말은 맞아도 그 줄에 적힌 사람의 일이 아닌 자리 (D-263, 사용자 제보 2026-12-26)
# '○○○ 교수(가나대 심혈관대사질환센터) 연구팀'의 '질환'은 기관 이름의 일부이고, '담당자 ○○○ 주무관 044-… 임신·출산 진료비 지원'의 '임신'은 맡은 일이다.
# 공개 문서에서 낱말이 든 1만 1천 줄의 앞뒤를 모아 정함. 여기서 걸러도 표시만 빠지고 검출은 그대로 남는다.
# ① 기관·부서·직업·법의 이름
_MID = ("전문|치료|관리|예방|연구|진료|통합|권역|거점|지역|광역|상담|재활|안전|건강|대응|정책|지원|교육|임상|중개|기초|융합|응급|외래|특화|맞춤|정보|기술|개발|혁신|복지"
        "|보건|의료|극복|퇴치|환자|아동|노인|청소년|산모|출산|육아|종합|심리|정신|중앙|국립")
_ORG_AFTER = re.compile(r"자?[의별]?(?:\s?(?:및\s?|[·ㆍ]\s?)?(?:" + _MID + r")|[·ㆍ][가-힣]{1,6}){0,5}\s?(?:센터|연구소|연구실|연구단|연구부|연구회|병원|의원|클리닉|학회|협회|협의회|재단"
                        r"|사업단|지원단|추진단|교실|병동|[가-힣]{2}[과팀](?![가-힣])|본부|위원회|진흥원|관리원|상담소|상담실|쉼터|포털|전문의|주치의|의사(?![가-힣])"
                        r"|(?:관리|특별|보호|지원|기본)법|시행령|시행규칙|조례)")
_ORG_WORDS = {"질환", "우울증", "정신과", "임신", "장애등급", "수형", "종교", "노동조합", "유전자검사"}
# '가나병원 정신과', '정신과 ○○○ 교수', '○○○ 교수(정신과)' 는 진료과 이름. '가나병원 정신과 진료'·'정신과에서' 는 그 사람의 진료
_CLINIC_BEFORE = re.compile(r"(?:병원|의료원|의원|센터|보건소|대학교?|의대)\s?[가-힣]{0,6}$|(?:교수|전문의|의사|과장|원장)\s?[가-힣]{0,4}\s?[(:]\s?$")
_CLINIC_CARE = re.compile(r"\s?(?:에서|에\s|진료|치료|입원|상담|처방|약|통원|외래|환자|질환|기록|방문|내원|이력|병력)")
_CLINIC_STAFF = re.compile(r"\s[가-힣]{2,4}\s?(?:교수|부교수|조교수|전문의|과장|원장|의사|박사|선생)|\s?(?:간호|과장|교수|전공의|레지던트|임상강사|전임의|봉직의|개원의|원장)")
# ② 연구·기술의 주제
_TOPIC_AFTER = re.compile(r"자?(?:\s?(?:예방|치료|진단|이해|관련))?\s?(?:연구(?!\s?(?:참여|대상))|분야|치료제|신약|치료법|백신|유병률|발병률|발생률|사망률|통계|기전|바이오마커|모델|알고리즘|논문"
                          r"|학술지|심포지엄|세미나|강좌|특강|교육|캠페인|정책|예산|시장|산업|기술|솔루션|시스템|플랫폼|소프트웨어|엔진|AI|인공지능|비서|스피커|챗봇|단말기|장비|기기|비상벨)")
# 그 기관을 쓰거나 그 연구에 참여한 사람을 적은 말이 가까이 있으면 ①·②여도 인정
_TAKES_PART = re.compile(r"명단|명부|대장(?![가-힣])|대상자|이용자|이용\s?내역|방문|내원|입소|퇴소|참여자|피험자|수급자|신청자|신청인|신청서|등록|환자\s?(?:명|번호|[:：])")
# ③ 하는 일·소속을 적은 칸. 사업·과제의 이름을 적은 칸은 맡은 사람이나 연락처만 있을 때 (신청한 사람의 명단일 수 있음)
_WORK_LABEL = re.compile(r"(?:담당\s?업무|주요\s?업무|업무\s?내용|연구\s?(?:과제|분야|주제)|(?:관심|전문|전공)\s?분야|논문(?:명|\s?제목)?|(?:강의|발표|강연)\s?(?:명|제목|주제)|소속|부서명?"
                         r"|근무처|근무지|직장명?|전공|학과|진료\s?과목?|직위|직책|직무)\s*[:：|=]\s*[^,;/|\t\n]{0,60}$")
_WORK_HEAD = re.compile(r"부서|소속|기관|근무|직위|직급|직책|직함|직무|업무|업종|업태|종목|품목|연구|논문|사업\s?내용|(?:강의|발표|강연)\s?(?:명|제목|주제)|강좌|과목|전공|전문\s?분야|진료\s?(?:과|분야)|학과|학력|경력|자격|면허")
_PLAN_HEAD = re.compile(r"사업|과제|교육|과정|행사|프로그램|제목|주제|서비스")
_LOG_HEAD = re.compile(r"상담|증상|소견|병력|특이|비고|상태|사유|경과|조치|호소")
# ④ 법에 적힌 민감정보의 차례, 차별하지 않는다는 말
_LAW_LIST = re.compile(r"사상\s?[·ㆍ,]\s?신념|노동조합\s?[·ㆍ,]\s?정당|정치적\s?견해\s?[·ㆍ,]\s?건강")
_NO_BIAS = re.compile(r"[^\n.]{0,40}?(?:차별|관계\s?없이|상관\s?없이|불문|무관하게|구분\s?없이)")
# '조합원'은 노동조합이라는 말 없이 농협·재건축 조합과 함께 적혔으면 노조가 아님 (B-46)
_UNION = re.compile(r"노조|노동조합|노총|쟁의|파업|단체교섭|단체협약")
_COOP = re.compile(r"농협|축협|수협|신협|생협|협동조합|산림조합|영농조합|영어조합|새마을금고|재건축|재개발|정비사업|주택조합|가로주택|출자금|시공사")
# ⑤ 일하는 사람만 적힌 줄: 이름은 모두 직위·역할로만 찾았고 그 밖에는 연락처뿐. 그 사람의 일이라는 말이 있을 때만 붙인다
_WORK_EV = re.compile(r"뒤에 직함 '|뒤에 직위·호칭 '(?!씨'|선생님')|(?:앞에 역할어|표지어|앞 줄 표지어|열 제목) '[^']*(?:담당|작성|문의|책임|발표|보고|기안|검토|결재|승인|확인|발신|강사|교수|연구|의사"
                      r"|주치의|사무관|주무관|서기관|과장|팀장|국장|실장|부장|차장|대리|주임|선임|수석|위원장|단장|센터장|원장)")
_CONTACT = {"name", "tel", "mobile", "email", "address"}
_WHO = re.compile(r"(?:환자|피보험자|수검자|내담자|대상자|수급자|이용자|입소자|신청인|신청자|피해자|피의자|피고인|수형자|참여자|보호자|학생)(?:\s?(?:성명|이름)|명)?"
                  r"(?P<c>\s?[:：(]\s?|\s)(?P<n>[가-힣]{2,4}(?![가-힣])|[가-힣][○*Oo]{1,2})|(?<![가-힣])(?P<b>[가-힣]{3,4})\s?(?:환자|어르신|학생|님|씨|군|양)(?![가-힣])")
_LABELED = re.compile(r"(?:진단명|병명|상병(?:명|코드)?|질환명?|질병명|장애\s?등급|장애\s?정도|종교|전과|범죄경력)\s*[:：|=]\s*[^\s,]")
_OWN = re.compile(r"(?<!육아)(?<!출산)(?<!인한 )(?<!위한 )휴직(?=\s?(?:중[인이에]?(?![가-힣])|$|[,.)]|했|하였|함(?![가-힣])|예정|\d))"
                  r"|병가(?=\s?(?:중[인이에]?(?![가-힣])|$|[,.)]|\d|를?\s?(?:냈|내고|썼|사용\s?중)))|투병|결근|별세"
                  r"|[으로]로\s?징계|(?:벌금형|집행유예)[가-힣]{0,2}\s?(?:\d+년\s?)?(?:확정(?!된|되)|선고받았|받았)")
_LAW_TEXT = re.compile(r"제\s?\d+조|「|개정규정|하는\s?경우|아니한\s?(?:사람|자)")
_NOT_SELF = re.compile(r"연구|논문|임상|분석|환자|학회|학술|분야|발표|강연|강의|특강|세미나|심포지엄|칼럼|저자|기고|인터뷰|밝혔|말했|강조|설명했|전했|덧붙|개발|사업|정책|지원|담당|문의|안내|예방|홍보|교육|업무"
                       r"|기술|시스템|솔루션|서비스|집도|전문")
_UNION_POST = re.compile(r"위원장|지부장|지회장|분회장|본부장|사무국장|사무처장|간부|대의원|전임|조합원|당원")
_SELF_BETWEEN = re.compile(r"[가-힣 ]{0,8}?\s?[,:(/-]?\s?(?:[^\s,.]{1,8}\s){0,3}[^\s,.]{0,6}")
_SELF_AFTER = re.compile(r"\s*(?:$|[,.)\]/])|\s?(?:중[인이에]?(?![가-힣])|으로|로(?![가-힣])|때문|증상|치료\s?(?:중|로|차)|진단\s?(?:$|[,.)]|을?\s?받)|상담\s?(?:$|내역|기록|중|을?\s?받)|의심|재발|판정|확진|예정|함|했|하였"
                         r"|하여|해서|을?\s?받|확정|있음|등록(?:\s?(?:완료|일)|함|됨|$)|\d+\s?(?:일|주|회|개월|차|급|범))")
# '질환'·'정신과'처럼 넓은 말은 끝에 홀로 놓여도 맡은 일일 수 있어('○○○ 사무관 희귀질환') 앓거나 진료받았다는 말이 이어질 때만
_WIDE_WORDS = {"질환", "정신과", "처방", "종교", "인종", "민족", "노동조합", "조합원"}
_WIDE_AFTER = re.compile(r"\s?(?:으로|을\s?앓|이\s?있|의심|보유|재발|진단\s?(?:$|[,.)]|을?\s?받)|치료\s?(?:중|를?\s?받)|진료\s?(?:$|[,.)]|중|를?\s?받|이력|기록)|상담\s?(?:$|중|을?\s?받)|약\s?복용|통원)")
# ⑥ 이름 없이 연락처만 있는 안내
_SERVICE = re.compile(r"문의|안내|예약\s?(?:전화|번호)|접수처|대표\s?(?:전화|번호)|콜센터|고객센터|담당(?:자|부서|과)|홈페이지|https?://|www\.|모집|설명회|캠페인|운영\s?시간|평일")


class _Record:
    """한 레코드에 적힌 사람이 누구인지. 민감정보 낱말이 있을 때만 만든다"""

    def __init__(self, text: str, idents, cells=None):
        self.text = text
        self.cells = cells if cells and any(c[-1] for c in cells) else None
        self.names = [f for f in idents if f.type_id == "name"]
        contact = all(f.type_id in _CONTACT for f in idents)
        self.workers = bool(self.names) and contact and all(any(_WORK_EV.search(str(e)) for e in f.evidence) for f in self.names)
        self.no_name = not self.names and contact
        self.patient = (self.workers or self.no_name) and any(map(_patient, _WHO.finditer(text)))

    def head(self, i: int) -> str:
        return next((c[-1] or "" for c in self.cells if c[0] <= i < c[1]), "") if self.cells else ""

    @functools.cached_property
    def labeled(self) -> bool:
        return _LABELED.search(self.text) is not None

    @functools.cached_property
    def own(self) -> bool:
        return _OWN.search(self.text) is not None and _LAW_TEXT.search(self.text) is None

    @functools.cached_property
    def service(self) -> bool:
        return _SERVICE.search(self.text) is not None

    @functools.cached_property
    def of_others(self) -> bool:
        return _NOT_SELF.search(self.text) is not None

    @functools.cached_property
    def posts(self) -> set:
        """노조 간부·신도처럼 이름 바로 옆에 적은 직책으로 드러나는 범주"""
        return {c for c, r in (("노조·정당", _UNION_POST), ("사상·신념", _FAITH))
                if any(r.search(self.text, max(0, f.start - 8), f.end + 8) for f in self.names)}

    @functools.cached_property
    def ends(self) -> list:
        return sorted(f.end for f in self.names)

    def self_told(self, cat: str, w: str, i: int, j: int) -> bool:
        """일하는 사람만 적힌 줄에서, 그 낱말이 그 사람의 일로 적혔는가 ('○○○ 주무관 우울증으로 휴직')"""
        t = self.text
        if self.labeled or cat in self.posts or self.own and not (cat == "범죄경력" and "변호사" in t):
            return True
        if self.of_others or not (_WIDE_AFTER if w in _WIDE_WORDS else _SELF_AFTER).match(t, j):
            return False
        lo, hi = bisect.bisect_left(self.ends, i - 40), bisect.bisect_right(self.ends, i)
        return any(_SELF_BETWEEN.fullmatch(t, e, i) for e in self.ends[lo:hi])


def _patient(m) -> bool:
    """'환자 ○○○'·'환자명: ○○○'·'○○○ 환자' 의 ○○○ 이 사람 이름인가"""
    n = m.group("n") or m.group("b")
    return n[-1] in "○*Oo" or known_name(n) or m.group("n") is not None and m.group("c").strip() in (":", "：") and _shaped(n)


def _theirs(text: str, cat: str, w: str, i: int, j: int, rec) -> bool:
    """i~j 의 낱말이 그 레코드에 적힌 사람의 일인가 (D-263). rec 이 없으면 글만 보고 판단"""
    a, b = max(0, i - 200), j + 200
    if _WORK_LABEL.search(text, max(0, i - 80), i) is not None:
        return False
    if any(a + m.start() - 40 <= i <= a + m.end() + 120 for m in _LAW_LIST.finditer(text[a:b])):
        return False
    if cat in ("사상·신념", "인종·민족", "노조·정당", "성생활") and "성별" in text[max(0, i - 30):j + 40] and _NO_BIAS.match(text, j):
        return False
    if w == "조합원" and _COOP.search(text, a, b) and not _UNION.search(text, a, b):
        return False
    head = rec.head(i) if rec is not None else ""
    if head and _WORK_HEAD.search(head) and not _LOG_HEAD.search(head):
        return False
    if rec is not None and rec.patient:
        return True
    org = w in _ORG_WORDS and _ORG_AFTER.match(text, j) is not None
    if w == "정신과" and not org:
        org = _CLINIC_STAFF.match(text, j) is not None or \
            _CLINIC_BEFORE.search(text, max(0, i - 20), i) is not None and _CLINIC_CARE.match(text, j) is None
    if (org or _TOPIC_AFTER.match(text, j)) and not _TAKES_PART.search(text, max(0, i - 60), j + 60):
        return False
    if rec is None or head and _LOG_HEAD.search(head):
        return True
    if rec.workers:
        return rec.self_told(cat, w, i, j)
    return not (rec.no_name and (rec.service or head and _PLAN_HEAD.search(head))) or rec.labeled


def _shaped(v: str) -> bool:
    global _name_shaped
    if _name_shaped is None:
        from .detectors import name_shaped as _fn
        _name_shaped = _fn
    return _name_shaped(v)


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


def _keyword_hits_low(text: str, low: str, w: str, ascii_alnum: bool, spans, places=(), cat: str = "", rec=None) -> bool:
    """키워드가 검출값(성명 등) 범위와 겹치거나 독립된 세 글자 이름의 일부이면 인정하지 않는다.
    예: 이름 '홍채원' 안의 '홍채'(생체특징) — DECISIONS D-17"""
    start = 0
    wlen = len(w)
    tlen = len(text)
    while True:
        i = low.find(w, start)
        if i < 0:
            return False
        start = i + 1
        j = i + wlen
        k = bisect.bisect_left(spans, (j,)) - 1             # j 앞에서 시작한 마지막 검출 (spans 는 겹치지 않게 합친 것)
        if k >= 0 and spans[k][1] > i:
            continue
        # 영문·숫자 키워드(DNA 등)는 앞뒤가 영문·숫자가 아닐 때만 인정 — 'aDNAx' 같은 데이터 조각 제외 (D-36)
        if ascii_alnum:
            if (i > 0 and text[i - 1].isascii() and text[i - 1].isalnum()) or \
               (j < tlen and text[j].isascii() and text[j].isalnum()):
                continue
        if not _word_ok(text, low, w, i, places) or not _theirs(text, cat, w, i, j, rec):
            continue
        # 키워드를 포함한 한글 덩어리가 이름 모양(2~4자, 성씨로 시작)이면 이름으로 본다
        a, b = i, j
        while a > 0 and "가" <= text[a - 1] <= "힣":
            a -= 1
        while b < tlen and "가" <= text[b] <= "힣":
            b += 1
        token = text[a:b]
        if token != text[i:j] and len(token) == 3 and _shaped(token):
            continue
        return True


def _merged(spans) -> list:
    """자리들을 차례로 늘어놓고 겹친 것은 합친다 — 검출과 낱말이 모두 많은 긴 줄에서 하나씩 견주지 않게"""
    out: list = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(e, out[-1][1]))
        else:
            out.append((s, e))
    return out


def sensitive_categories(text: str, dictionary: dict[str, list[str]], spans=(), places=(), record=None) -> list[tuple[str, str]]:
    """[(범주, 근거 키워드)] — 상병코드는 '상병·진단' 키워드가 있을 때만 근거로 쓴다. record: _Record 를 만드는 함수 (낱말이 있을 때만 부름)"""
    if not dictionary or not text:
        return []
    low = text.lower()
    gate, entries = _compile_sensitive(dictionary)
    if gate.search(low) is None:
        return []
    found = []
    spans = _merged(spans)
    rec = record() if record is not None else None
    diag = "상병" in text or "진단" in text
    kcd_checked = False
    has_kcd = False
    for cat, words in entries:
        hit = next((orig for orig, wl, aln in words if wl in low and _keyword_hits_low(text, low, wl, aln, spans, places, cat, rec)), None)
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
                       sensitive: dict | None = None, use_sensitive: bool = True, cells=None) -> dict:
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
        places = sorted((f.start, f.end) for f in idents if f.type_id == "address")
        if len(places) == len(idents):
            places = None                                  # 주소만 있는 줄
        for cat, hit in sensitive_categories(text, sensitive, [(f.start, f.end) for f in findings], places,
                                             lambda: _Record(text, idents, cells)):
            tags.append(cat)
            for f in real:
                f.sensitive_tags.append(cat)
                f.evidence.append(f"민감정보 동반: {cat} ('{hit}')")
        if tags:
            for f in real:
                f.risk = "매우 높음"
    return {"combo": combo, "types": sorted(types), "sensitive": tags}
