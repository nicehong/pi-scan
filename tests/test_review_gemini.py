"""D-182: 외부 AI(제미나이) 검토 재현 사례 고정 — D-179~D-181 의 놓침·오탐 경계 (2026-12-15).
H-01 계좌·JSON 기록 / H-02 부서 꼬리 오판 / H-03 '(예)'·'예시원'·'샘플링' / H-04 값 있는 예시 줄·표 예시 행 / H-05 쌍점·빗금 기록 /
H-06 '전송'·'교환'·사적 표지 / H-07 표·JSON·XML·긴 앞 줄·학번·글자 인식 이름 / M-01 거르기 순서 / M-02 '집행'·'질환자' /
M-03 두 글자 지명·영문 부서 / M-04 팩스번호 열 / M-05 예시 블록 이름·여러 줄 덩어리 / M-06 메일 첨부 압축 / L-02 이중 집계.
값은 모두 합성 값."""
import io
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

ST = dict(defaults(), reuse_unchanged=False)


def S(t, near=None):
    return sorted((f.type_id, f.grade) for f in Detector().scan(t, near=near) if f.type_id != "masked")


def F(name, body, binary=False):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, name)
        with open(p, "wb" if binary else "w", **({} if binary else {"encoding": "utf-8"})) as fh:
            fh.write(body)
        r = scan_file(p, ST)
    return sorted((x["type_id"], x["grade"]) for x in r["findings"])


def has(r, t):
    return any(x[0] == t for x in r)


def no(r, t):
    return not has(r, t)


def _cases():
    C = []

    def case(id, desc, ok, got):
        C.append((id, desc, ok, got))
    def case(id, desc, ok, got): C.append((id, desc, ok, got))

    # H-01
    for t in ("계좌번호 산업은행 031 0123 4567", "환불 계좌 국민은행 012-0012-3456 예금주 홍길동", "입금계좌 기업은행 001-0234-5678"):
        r = S(t); case("H-01", t, has(r, "account"), r)
    r = S('  "전화번호": "02-2345-6789"', near=['{', '  "성명": "홍길동",', '  "휴대전화": "010-2345-6789",']); case("H-01", "JSON 휴대전화 다음 전화", has(r, "tel"), r)
    # H-02
    r = F("a.csv", "성명,소속부서,직통전화\n홍길동,기획조정과,044-215-3456\n김민수,인사팀,02-2345-6789\n"); case("H-02", "표 부서열 뒤 직통", sum(1 for x in r if x[0]=="tel")==2, r)
    r = F("b.csv", "성명,처리상태,동의여부,전화번호\n홍길동,가입신청,동의여부,02-2345-6789\n"); case("H-02", "표 동의여부 뒤", has(r, "tel"), r)
    for t in ("홍길동 연락요청: 02-2345-6789", "박서연 상담결과: 02-2345-6789", "김민수 연락수단: 02-2345-6789", "박서연 (임산부) 02-2345-6789", "홍길동과 02-2345-6789 통화함"):
        r = S(t); case("H-02", t, has(r, "tel"), r)
    # H-03
    for t, want in (("개인정보 수집 동의: (예) 휴대전화 010-2345-6789", "mobile"), ("고유식별정보 처리 동의 (예) 주민등록번호: 820301-1234565", "rrn"),
                    ("성명: 예시원, 휴대전화: 010-2345-6789, 주민번호: 820301-1234565", "rrn"), ("혈액 샘플링 담당 박서연 010-2345-6789", "mobile"),
                    ("시료(sample) 채취자 김민수 010-2345-6789", "mobile"), ("문서 4절(e.g.1) 연락처: 010-2345-6789", "mobile")):
        r = S(t); case("H-03", t, has(r, want), r)
    r = F("c.csv", "참고사항,성명,휴대전화\n작성예시 준수,박서연,010-2345-6789\n"); case("H-03", "표 옆 칸 작성예시", has(r, "mobile"), r)
    # H-04
    r = F("d.txt", "작성예시: 010-0000-0000\n성명: 박서연, 휴대전화: 010-2345-6789\n주민등록번호: 820301-1234565\n이메일: real.user@test.co.kr\n")
    case("H-04", "인라인 예시 줄 뒤 3줄", has(r, "rrn") and has(r, "email") and has(r, "mobile"), r)
    r = F("e.csv", "구분,연락처\n예시,010-0000-0000\n박서연,010-2345-6789\n김민수,010-3456-7890\n이서준,010-4567-8901\n최지우,010-5678-9012\n")
    case("H-04", "표 예시 행 뒤", sum(1 for x in r if x[0]=="mobile")==4, r)
    # H-05
    for t, want in (("TEL:02-2345-6789/HP:010-2345-6789", "mobile"), ("Name:김민수/주민번호:820301-1234565", "rrn"),
                    ("ID:admin/PW:Qw!9zx72k", "password"), ("app:prod:password=Qw!9zx72k", "password"), ("user1:홍길동:010-2345-6789:820301-1234565", "rrn")):
        r = S(t); case("H-05", t, has(r, want), r)
    # H-06
    for t in ("문자 전송: 홍길동 02-2345-6789", "재전송 대상 박서연 02-2345-6789", "상품 교환 신청인 02-2345-6789", "팩스 없음, 보호자 031-234-5678"):
        r = S(t); case("H-06", t, has(r, "tel"), r)
    # H-07
    r = F("f.csv", "성명,전화번호\n홍 길 동,02-2345-6789\nNGUYEN VAN AN,031-234-5678\n"); case("H-07", "표 띄어쓴·로마자 성명", sum(1 for x in r if x[0]=="tel")==2, r)
    r = F("g.json", '{\n  "name": "홍길동",\n  "dept": "총무",\n  "tel": "02-2345-6789"\n}'); case("H-07", "영문키 JSON", has(r, "tel"), r)
    r = F("h.xml", '<record>\n  <고객명>박서연</고객명>\n  <등급>일반</등급>\n  <전화>031-234-5678</전화>\n</record>'); case("H-07", "XML", has(r, "tel"), r)
    r = S("02-2345-6789", near=["홍길동", "서울특별시 강남구 테헤란로 123 현대아파트 101동 1202호"]); case("H-07", "줄 풀린 표 긴 주소칸", has(r, "tel"), r)
    r = F("i.txt", "성명: 홍길동 | 주소: 서울특별시 강남구 테헤란로 123 현대아파트 101동 1202호 | 비고: 평일 오후 방문 희망 및 부재 시 경비실 보관 요망\n전화번호: 02-2345-6789\n"); case("H-07", "80자 넘는 앞 줄", has(r, "tel"), r)
    for t in ("성명: 홍길동, 학번: 2024123456, 전화: 02-2345-6789", "성명: 홍 길 동  전화: 02-2345-6789", "성명: 홍길둥, 전화: 02-2345-6789"):
        r = S(t); case("H-07", t, has(r, "tel"), r)
    # M-01
    r = S("항로표지 대표MRN urn:mrn:iala:aton:kr:820301-1234565 관리 전화 044-215-3456"); case("M-01", "URN 동반 기관전화", no(r, "tel"), r)
    r = S("기관 문의: 044-215-3456 (작성예시: 010-2345-6789)"); case("M-01", "작성예시 동반 기관전화", no(r, "tel"), r)
    r = S("홍길동 교수가 자문회의에 참석하여 올해 연구 방향과 내년도 세부 일정 및 예산 집행에 관한 종합 추진 계획을 상세히 발표함. 관련 기관 안내 문의는 044-215-3000")
    case("M-01", "먼 기관전화로 이름 상향", ("name", "likely") not in r, r)
    # M-02
    for t in ("예산 집행 문의 044-215-3456", "통계 집계 문의 044-215-3456", "집합교육 안내 02-2345-6789", "집단민원 접수 02-2345-6789", "중증질환자 지원 안내 02-2345-6789"):
        r = S(t); case("M-02", t, no(r, "tel"), r)
    # M-03
    for t in ("원주 033-737-2114", "전주 063-281-2114", "김해 055-330-3114", "성남 031-729-2114", "고양 031-8075-2114"):
        r = S(t); case("M-03", t, no(r, "tel"), r)
    for t in ("담당 홍길동, IT팀 02-2345-6789", "담당 홍길동, AI센터 02-2345-6789", "담당 홍길동, 1팀 02-2345-6789"):
        r = S(t); case("M-03", t, no(r, "tel"), r)
    # M-04
    r = F("j.csv", "담당자,비고,팩스번호\n홍길동,연락처 확인,02-2100-3399\n"); case("M-04", "팩스번호 열", no(r, "tel"), r)
    # M-05
    r = F("k.txt", "〈예시〉\n1번 항목\n2번 항목\n홍길동\n044-215-3456\n"); case("M-05", "예시 블록 이름 잔류", no(r, "tel"), r)
    r = S("〈예시〉\n공소외 김가상(820301-1234565)에게 전달"); case("M-05", "다중 줄 Segment 예시", no(r, "rrn"), r)
    # M-06 mail attached zip
    from email.message import EmailMessage
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w") as z:
        z.writestr("01_guide.txt", "안내문\n〈예시〉\n"); z.writestr("02_real_roster.txt", "박서연 010-2345-6789\n주민등록번호 820301-1234565\n")
    m = EmailMessage(); m["Subject"] = "자료"; m["From"] = "a@test.co.kr"; m["To"] = "b@test.co.kr"; m.set_content("첨부 확인")
    m.add_attachment(zb.getvalue(), maintype="application", subtype="zip", filename="bundle.zip")
    r = F("m.eml", m.as_bytes(), binary=True); case("M-06", "메일 첨부 zip 예시 누수", has(r, "rrn") and has(r, "mobile"), r)
    # L-02
    d = Detector(); r = d.scan("회원번호: 02-2345-6789"); case("L-02", "other_id 이중 집계", not d.dropped.get("이름과 이어지지 않은 일반전화(기관·업무 번호로 봄)"), dict(d.dropped))

    return C


class GeminiReview(unittest.TestCase):
    def test_all_cases(self):
        bad = [(c[0], c[1], c[3]) for c in _cases() if not c[2]]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
