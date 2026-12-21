"""오탐 감소 및 탐지·추출 성능 보강 시험 (D-132). 모두 합성(지어낸) 값만 사용."""
from __future__ import annotations

import hmac
import hashlib
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.actions import value_hash  # noqa: E402
from pii.context import apply_record_rules, load_sensitive  # noqa: E402
from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402

ALL = Detector(ALL_TYPES)
SENS = load_sensitive()


def kinds(text: str, det: Detector = ALL) -> list[tuple[str, str]]:
    return [(f.type_id, f.grade) for f in det.scan(text)]


class FalsePositiveReductionTest(unittest.TestCase):
    def test_account_ambiguous_bank_words_not_detected(self):
        negatives = [
            "부산광역시 공고 2026-105-0023",
            "우리 부서 과제 2026-001-1234",
            "중소기업 지원 2026-100-2345",
            "국민 참여 사업 100-2000-3000",
            "산업통상자원부 고시 2026-100-1234",
            "하나씩 확인 100-200-30000",
            "제주특별자치도 고시 2026-12-3456",
            "대구광역시 조례 2026-10-1234",
        ]
        for s in negatives:
            self.assertEqual(kinds(s), [], s)

        positives = [
            ("입금 계좌 123-456-789012", [("account", "likely")]),
            ("우리은행 1002-123-456789 예금주 김철수", [("account", "sure"), ("name", "likely")]),
            ("환불 계좌: 국민은행 123-456-789012", [("account", "likely")]),
            ("계좌 우리 1002-123-456789", [("account", "likely")]),
            ("(국민) 123-45-678901 입금", [("account", "likely")]),
            ("신한 110-234-567890", [("account", "likely")]),
            ("카카오뱅크 3333-01-1234567", [("account", "likely")]),
        ]
        for s, want in positives:
            self.assertEqual(kinds(s), want, s)

    def test_driver_and_passport_false_positives(self):
        for s in [
            "1204-20261203",
            "2026-00012345",
            "1100-00001234",
            "주문번호 11-23-456789-01",
            "관리번호 12-24-123456-01",
            "M00000000",
            "S00000000",
        ]:
            self.assertEqual(kinds(s), [], s)

        self.assertEqual(kinds("서울 12-345678-90"), [("driver", "sure")])
        self.assertEqual(kinds("11-23-456789-01"), [("driver", "likely")])
        self.assertEqual(kinds("면허 112345678901"), [("driver", "suspect")])
        self.assertEqual(kinds("여권 M12345678"), [("passport", "likely")])
        self.assertEqual(kinds("M123A4567"), [("passport", "suspect")])

    def test_address_prose_and_counters_not_detected(self):
        for s in [
            "서울시 강남구 대상으로 100명 모집",
            "인천시 연수구 예산으로 50억원 편성",
            "대전시 유성구 기준으로 10점 부여",
            "강원도 춘천시 관리 1팀",
            "부산시 동래구 평가 1등급",
            "경기도 성남시 아동 50명 지원",
            "충북 청주시 처리 3건",
            "경북 포항시 참가 50명",
        ]:
            self.assertEqual(kinds(s), [], s)

        self.assertEqual(kinds("부산광역시 해운대구 센텀로 99"), [("address", "suspect")])
        self.assertEqual(kinds("거주지: 부산광역시 해운대구 센텀로 99"), [("address", "suspect")])   # 주소만 있음 (D-191)
        self.assertEqual(kinds("홍길동 부산광역시 해운대구 센텀로 99, 101동 1202호"), [("address", "sure")])   # 이름과 이어진 상세 주소 (D-191 — 주소만 있으면 의심)
        self.assertEqual(kinds("경기도 안산시 상록구 이동 715-2"), [("address", "suspect")])
        self.assertEqual(kinds("홍길동 경기도 부천시 원미구 상동 541-1, 102동 304호"), [("address", "sure")])   # 이름과 이어진 상세 주소 (D-191 — 주소만 있으면 의심)

    def test_vehicle_false_positives(self):
        for s in [
            "101호 1200만원",
            "302호 2026년 계약",
            "공고 2026-12호 1000명",
            "12조 2026년 시행",
            "012가3456",
            "12가0000",
        ]:
            self.assertEqual(kinds(s), [], s)

        self.assertEqual(kinds("12가3456"), [("vehicle", "suspect")])
        self.assertEqual(kinds("차량 123가 4567"), [("vehicle", "suspect")])                        # 차량번호만 있음 (D-191)
        self.assertEqual(kinds("서울 12나 3456"), [("vehicle", "suspect")])

    def test_password_inline_false_positives(self):
        for s in [
            "비밀번호: 해당없음",
            "비밀번호: 별도안내",
            "비밀번호: 미설정",
            "비밀번호: 변경필요",
            "password: false # 1",
            "password = null # 기본",
            "reset_password = false # 1",
            "mypwd = /app/v1",
            "pwd = /usr/local/bin1",
            "password: https://example.com/reset1",
        ]:
            self.assertEqual(kinds(s), [], s)

        self.assertEqual(kinds("PW: qwer1234"), [("password", "likely")])
        self.assertEqual(kinds("비밀번호: Pa55word!"), [("password", "likely")])
        self.assertEqual(kinds("초기 비밀번호 = Qw!9zx72k"), [("password", "likely")])
        self.assertEqual(kinds("password=admin1234"), [("password", "likely")])

    def test_name_prefix_and_common_nouns_false_positives(self):
        for s in [
            "파일이름: 한도윤",
            "서버이름: 박서연",
            "폴더이름 정다은",
            "시스템이름: 최지훈",
            "담당자 확인필",
            "신청인 본인만",
            "동아리 과장이 말했다.",
            "동주민 팀장이 말했다.",
            "상금은 주무관이 말했다.",
            "시상식 과장이 말했다.",
            "기동대 팀장이 말했다.",
            "경비대 주무관이 말했다.",
            "민수용 과장이 말했다.",
            "소위원 과장이 보고했다.",
        ]:
            self.assertEqual([k for k in kinds(s) if k[0] == "name"], [], s)

        self.assertEqual(kinds("성명: 홍길동"), [("name", "likely")])
        self.assertEqual(kinds("민원인 성명: 김민준"), [("name", "likely")])
        self.assertEqual(kinds("신청자성명: 박서연"), [("name", "likely")])
        self.assertEqual(kinds("박상식 과장이 보고했다."), [("name", "suspect")])
        self.assertEqual(kinds("최원식 팀장이 참석했다."), [("name", "suspect")])

    def test_ip_phone_other_id_false_positives(self):
        for s in [
            "프로그램 버전: 1.2.3.4",
            "Version=1.0.2.3",
            "빌드: 10.0.19045.1",
            "표 1.2.3.4 참조",
            "그림 2.1.1.1 구성도",
            "서브넷 마스크 255.255.255.0",
            "브로드캐스트 255.255.0.0",
            "멀티캐스트 224.0.0.1",
            "SSDP 239.255.255.250",
            "문서번호 02-2345-6789",
            "관리번호 031-234-5678",
            "송장번호 042-345-6789",
            "바코드 01052345678",
            "건강보험증 2026-12-03 발급",
            "사번 2024-03-02 입사",
            "011-000-1234",
        ]:
            self.assertEqual(kinds(s), [], s)

        self.assertEqual(kinds("192.168.10.20"), [("ip", "suspect")])
        self.assertEqual(kinds("접속 IP 192.168.10.20"), [("ip", "suspect")])   # 사람과 연결되는 문맥 없음 (D-143)
        self.assertEqual(kinds("사용자 kim 접속 IP 192.168.10.20")[-1], ("ip", "likely"))
        self.assertEqual(kinds("fe80::1ff:fe23:4567:890a"), [("ip", "suspect")])
        self.assertEqual(kinds("02-5234-5678"), [])                        # 이름·개인 표지 없는 일반전화 (D-180)
        self.assertEqual(kinds("자택 031-523-4567"), [("tel", "likely")])
        self.assertEqual(kinds("010-5234-5678"), [("mobile", "sure")])
        self.assertEqual(kinds("016-234-5678"), [("mobile", "likely")])
        self.assertEqual(kinds("사번 2024-00123"), [("other_id", "likely")])
        self.assertEqual(kinds("건강보험증 12345678901", Detector()), [("other_id", "likely")])   # 기본 설정
        self.assertEqual(kinds("건강보험증 12345678901"), [("health", "likely")])               # 건강보험증번호 켬 (D-150)


class ValueHashAndContextEquivalenceTest(unittest.TestCase):
    def test_value_hash_matches_rfc_hmac(self):
        for key in (b"", b"short-key", bytes.fromhex("12" * 32), bytes.fromhex("ab" * 80)):
            samples = [
                ("mobile", "010-5234-5678", "01052345678"),
                ("rrn", "900101-1234568", "9001011234568"),
                ("email", "Hong.Gil@Example.COM", "hong.gil@example.com"),
                ("name", "홍 길 동", "홍길동"),
                ("ip", "192.168.10.20", "192.168.10.20"),
            ]
            for tid, raw, norm_v in samples:
                expect = hmac.new(key, f"{tid}:{norm_v}".encode("utf-8"), hashlib.sha256).hexdigest()[:40]
                self.assertEqual(value_hash(key, tid, raw), expect, tid)

    def test_sensitive_fast_gate_preserves_behavior(self):
        fs1 = ALL.scan("성명: 홍채원, 연락처 010-5234-5678")
        r1 = apply_record_rules(fs1, "성명: 홍채원, 연락처 010-5234-5678", "행", SENS, True)
        self.assertEqual(r1["sensitive"], [])

        fs2 = ALL.scan("성명: 김민수, 진단명: 우울증, 상병 J18.9")
        r2 = apply_record_rules(fs2, "성명: 김민수, 진단명: 우울증, 상병 J18.9", "행", SENS, True)
        self.assertEqual(r2["sensitive"], ["건강"])
        self.assertTrue(any("진단명, 상병코드" in e for e in fs2[0].evidence))

    def test_cell_binary_search_and_header_tuples(self):
        from pii.detectors import header_cells
        from pii.extractors.base import Segment, build_row

        vals = [f"값{i}" for i in range(20)]
        vals[1] = "홍길동"
        vals[3] = "qwer1234"
        vals[5] = "P-123456"
        hdrs = [""] * 20
        hdrs[1], hdrs[3], hdrs[5] = "성명", "비밀번호", "환자번호"
        sufs = [f", {i + 1}열" for i in range(20)]
        text, cells4 = build_row(vals, sufs, hdrs)
        seg = Segment("2행", text, 2, "행", cells=cells4, hdr_low="성명 비밀번호 환자번호")
        for pos in range(len(text) + 2):
            linear = next((c for c in cells4 if c[0] <= pos < c[1] + 1), None)
            self.assertEqual(seg.cell_at(pos), linear, pos)
        cells3 = [(s, e, h) for s, e, _, h in cells4]
        self.assertEqual(header_cells(text, cells4), header_cells(text, cells3))
        self.assertEqual([x[0] for x in header_cells(text, cells4)], ["name", "password", "other_id"])

    def test_drmone_header_recognized_as_fasoo(self):
        from pii.extractors.protect import check_protected

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
            tf.write(b"\x9b DRMONE  This Document is encrypted and protected.")
            p = tf.name
        try:
            reason = check_protected(p, ".txt")
            self.assertIsNotNone(reason)
            self.assertIn("Fasoo DRM", reason)
        finally:
            os.unlink(p)


if __name__ == "__main__":
    unittest.main()
