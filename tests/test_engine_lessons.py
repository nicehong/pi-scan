"""D-163: 공개 엔진 10곳의 판정 코드를 읽고 찾은 빈틈·오탐 (2026-12-05). 값은 모두 합성.
(묶음, 문장, 항목, 기대) — 'hit' 검출, 'miss' 검출 안 됨, 숫자는 그 항목 검출 수, 그 밖의 글자는 첫 검출의 등급."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402

D = Detector(enabled=ALL_TYPES)
D0 = Detector()

C=[
# 1 이메일·IP 한글 경계
("경계","문의는 hong@example.com으로 주세요","email","hit"),("경계","jy.lee@corp.kr에게 보냄","email","hit"),
("경계","이메일kim.minjun@naver.com","email","hit"),("경계","lee.sy@company.co.kr에서","email","hit"),
("경계","파일 logo@2x.png로","email","miss"),("경계","icon@3x.png를","email","miss"),
("경계","사용자 홍민준이 121.55.66.77에서 접속","ip","hit"),("경계","접속IP:58.120.33.4로 로그인","ip","hit"),
("경계","2400:cb00:2048:1::c629:d7a2에서","ip","hit"),("경계","v1.2.3.4버전","ip","miss"),("경계","버전 2.10.4.5에서","ip","miss"),
# 2 짧은 문맥 낱말
("짧은낱말","Adobe Reader 2023.08.15 설치","birth","miss"),("짧은낱말","DOB 1979.06.23","birth","hit"),
("짧은낱말","PHP 7.4 서버 관리번호 01023456789","mobile","miss"),("짧은낱말","HP 010-2345-6789","mobile","hit"),
("짧은낱말","신입 모집 안내 02-3456-7890","tel","suspect"),("짧은낱말","자료 수집 협조 031-234-5678","tel","suspect"),("짧은낱말","집 02-3456-7890","tel","likely"),
# 3 생년월일
("생년월일","생년월일 88.07.14","birth","hit"),("생년월일","생년월일: 1988 년 7 월 14 일","birth","hit"),("생년월일","생년월일 19880714","birth","hit"),
("생년월일","생년월일 88년 7월 14일","birth","hit"),("생년월일","생년월일 : 85-03-14","birth","hit"),
("생년월일","생년월일 19881314","birth","miss"),("생년월일","생년월일 20991231","birth","miss"),("생년월일","20230115 회의","birth","miss"),("생년월일","버전 90.01.15","birth","miss"),
("생년월일-거름","생년월일 1988-07-14, 발급일자 2021-03-02","birth",1),("생년월일-거름","가입일: 2024.03.15 생년월일: 1990.01.15","birth",1),
("생년월일-거름","성명 홍민준 생년월일 1988.07.14 입사일 2015.03.02","birth",1),
# 4 전화·카드 구분자
("구분자","연락처 010 - 2345 - 6789","mobile","hit"),("구분자","전화 031 - 234 - 5678","tel","hit"),("구분자","010·2345·6789","mobile","hit"),("구분자","010ㆍ2345ㆍ6789","mobile","hit"),
("구분자","010−2847−3915","mobile","hit"),("구분자","결제카드 5409 2618  3745 1024","card","hit"),("구분자","카드 5409-1234 5678-9011","card","hit"),
("구분자","2019 - 2020 - 2021","mobile","miss"),("구분자","3·1절 기념","mobile","miss"),
# 5 보이지 않는 글자
("숨은글자","주민번호 900315​-1234568","rrn","hit"),("숨은글자","연락처 010​2345​6789","mobile","hit"),("숨은글자","주민번호 900315−" + "1234568","rrn","hit"),
# 6 성명
("성명","성 명 : 홍민준","name","hit"),("성명","성명(한글): 홍민준","name","hit"),("성명","[성명] 박지훈","name","hit"),("성명","**성명**: 홍민준","name","hit"),
("성명","민원인: 홍민준","name","hit"),("성명","피의자: 홍민준","name","hit"),("성명","피해자: 김서연","name","hit"),("성명","신고자: 박지훈","name","hit"),
("성명","수취인: 김민준","name","hit"),("성명","받는 분: 이서연","name","hit"),("성명","환자명: 박지훈","name","hit"),("성명","참고인: 김민준","name","hit"),
("성명","피해자: 미상","name","miss"),("성명","환자: 없음","name","miss"),("성명","원고: 주식회사한빛","name","miss"),("성명","수취인: 경비실","name","miss"),("성명","민원인: 본인","name","miss"),
# 7 주소
("주소","주소: 성남시 분당구 판교역로 235","address","hit"),("주소","주소: 강남구 테헤란로 152, 1203호","address","hit"),("주소","배송지: 수원시 팔달구 효원로 482","address","hit"),
("주소","세종특별자치시 한누리대로 2130","address","hit"),("주소","세종시 조치원읍 한빛리 482","address","hit"),
("주소","세종대왕 동상 1번","address","miss"),("주소","세종문화회관 3층","address","miss"),("주소","강남구 3개 동","address","miss"),("주소","주소: 미기재","address","miss"),
# 8 기타
("기타","여권번호 m48213097","passport","hit"),("기타","m48213097 모델","passport","miss"),
("기타","번호 13-45-381726-51","driver","likely"),("기타","게이트웨이 10.1.2.3","ip","suspect"),("기타","면허번호 13-19-381726-51","driver","hit"),
("기타","허용 대역 10.20.30.0/24 사용자 그룹","ip","miss"),("기타","3.1.2.4 세부 절차","ip","miss"),("기타","펌웨어 10.2.31.4","ip","miss"),("기타","169.254.12.7","ip","miss"),("기타","접속 IP 1.2.3.45","ip","hit"),
("기타","MAC 0a1b.2c3d.4e5f","mac","hit"),("기타","버전 1234.5678.9012","mac","miss"),
("기타","https://shop.example.kr/item/5409261837451024","card","suspect"),("기타","https://blog.example.kr/01028473915","mobile","suspect"),
("기타","회원코드 K48201937 여권번호 M48201937","passport",1),
("기타","운전면허 소지, 주문번호 13-42-581937-62","driver","miss"),
]

ACCOUNT = [  # 계좌: 은행 줄임말·통장·이체·띄어 쓴 묶음·문장 경계·형식 근거
    ("카뱅 3333-12-1234567", "hit"), ("K뱅크 110-234-567890", "hit"), ("통장 110-234-567890", "hit"),
    ("이체 110-234-567890", "hit"), ("계좌 110 234 567890", "hit"), ("입금은 아래로. 110-234-567890", "hit"),
    ("110-234-567890 신한은행으로 보내 주세요", "hit"),
    ("은행 방문 예정. 문서 110-234-567890", "miss"), ("관리 110 234 567890", "miss"), ("계좌 010 9876 5432", "miss"),
]


class Lessons(unittest.TestCase):
    def test_cases(self):
        bad = []
        for g, t, tid, exp in C:
            fs = [f for f in D.scan(t) if f.type_id == tid]
            if exp == "hit":
                ok = bool(fs)
            elif exp == "miss":
                ok = not fs
            elif isinstance(exp, int):
                ok = len(fs) == exp
            else:
                ok = bool(fs) and fs[0].grade == exp
            if not ok:
                bad.append((g, t, tid, exp, [f.grade for f in fs]))
        self.assertEqual(bad, [])

    def test_account(self):
        for t, exp in ACCOUNT:
            got = [f for f in D0.scan(t) if f.type_id == "account"]
            self.assertEqual(bool(got), exp == "hit", t)

    def test_account_format_evidence_only_with_matching_bank(self):
        ev = [f.evidence for f in D0.scan("농협 계좌 302-1234-5678-91") if f.type_id == "account"][0]
        self.assertTrue(any("은행명과 계좌 형식 일치 — 농협 신계좌" in e for e in ev))
        ev = [f.evidence for f in D0.scan("신한 110-234-567890") if f.type_id == "account"][0]
        self.assertFalse(any("형식" in e and "케이뱅크" in e for e in ev))       # 110-2… 는 케이뱅크 적금이자 신한 입출금 모양

    def test_grades_unchanged_by_format(self):
        g = [f.grade for f in D0.scan("농협 계좌 302-1234-5678-91") if f.type_id == "account"]
        self.assertEqual(g, ["likely"])

    def test_back_label_belongs_to_next_value(self):
        # '사무실 031-… 자택 031-…' — 앞 번호가 뒤 번호의 표지 '자택'을 빌리지 않음
        r = [(f.grade, f.evidence[-1]) for f in D0.scan("사무실 031-728-4595 자택 031-427-8194") if f.type_id == "tel"]
        self.assertEqual(r[0][0], "suspect")
        self.assertEqual(r[1], ("likely", "문맥 키워드 '자택'"))

    def test_check_error_keeps_file(self):
        import pii.detectors as det
        t = det.TYPE_MAP["mobile"]
        orig = t.check
        try:
            t.check = lambda m, ctx: 1 / 0
            r = [f for f in Detector().scan("연락처 010-2345-6789") if f.type_id == "mobile"]
        finally:
            t.check = orig
        self.assertEqual(r[0].grade, "suspect")
        self.assertIn("검증 중 오류", r[0].evidence[0])


if __name__ == "__main__":
    unittest.main()
