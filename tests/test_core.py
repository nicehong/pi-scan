"""단위·통합 테스트 (표준 unittest):  python -m unittest discover -s tests -v"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SAMPLES = os.path.join(ROOT, "tests", "samples")

from pii.context import apply_record_rules, load_sensitive  # noqa: E402
from pii.detectors import Detector, normalize  # noqa: E402
from pii.extractors import CannotScan, iter_segments  # noqa: E402
from pii.extractors.base import detect_encoding  # noqa: E402
from pii.extractors.binary import hwp_flags, hwp_para_text, hwp_segments_from_sections  # noqa: E402
from pii.settings import ALL_TYPES, defaults  # noqa: E402

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

ALL = Detector(ALL_TYPES)
DEFAULT = Detector()                     # 기본 설정 (선택 항목 꺼짐)
SENS = load_sensitive()


def kinds(text, det=ALL):
    return [(f.type_id, f.grade) for f in det.scan(text)]


def record(text, det=ALL):
    fs = det.scan(text)
    info = apply_record_rules(fs, text, "행", SENS, True)
    return fs, info


def ensure_samples():
    if not os.path.exists(os.path.join(SAMPLES, "answers.json")):
        subprocess.run([sys.executable, os.path.join(ROOT, "tests", "make_samples.py")], check=True)


# ====================================================================== M2 탐지기
class DetectorRules(unittest.TestCase):
    def test_rrn_grades(self):
        self.assertEqual(kinds("주민번호 900101-1234568"), [("rrn", "sure")])
        self.assertEqual(kinds("900101-1234576"), [("rrn", "suspect")])       # 2020.10 이전 출생인데 검증번호 불일치 (D-81)
        self.assertEqual(kinds("주민등록번호 900101-1234576"), [("rrn", "likely")])
        self.assertEqual(kinds("220315-3123456"), [("rrn", "likely")])        # 2020.10 이후 새 체계(검증번호 없음)
        self.assertEqual(kinds("9001051234576"), [("rrn", "suspect")])        # 문맥·하이픈 없음
        self.assertEqual(kinds("주민 9001051234576"), [("rrn", "likely")])
        self.assertEqual(kinds("주민등록번호 900101-1234567"), [])             # 견본 번호 (D-207, 사용자 결정)
        self.assertEqual(kinds("901301-1234568"), [])                         # 날짜 무효
        self.assertEqual(kinds("990101-3234568"), [])                         # 2099년 → 미래
        self.assertEqual(kinds("99900101-12345680"), [])                      # 긴 숫자열 일부

    def test_rrn_1800s_gender(self):
        self.assertEqual(kinds("주민 990101-9234567"), [])                     # 일곱째 자리 9·0 은 표지가 있어도 제외 (D-184)
        self.assertEqual(kinds("990101-9234567"), [])                          # 1800년대 출생 — 살아 있는 사람 아님 (D-81)

    def test_corporate_registration_number(self):
        """법인등록번호는 주민등록번호가 아님 (사용자 제보 2026-12-01, D-81)."""
        self.assertEqual(kinds("140111-0049096", DEFAULT), [])                 # 일곱째 자리 0 (기본 설정 — 법인 항목 꺼짐)
        self.assertEqual(kinds("법인등록번호 110111-1234565", DEFAULT), [])    # 법인 번호라고 적혀 있음
        self.assertEqual(kinds("140111-0049096"), [("corp", "suspect")])       # 법인 항목을 켜면 법인 번호로 (D-150)
        self.assertEqual(kinds("법인등록번호 110111-1234565"), [("corp", "suspect")])  # 법인 검증식 틀림 + 법인 문맥
        # 등기관서(1101)·법인 종류(11) 번호 모양 + 주민 검증식 틀림 → 주민번호 아님, 법인 항목을 켜면 법인 번호로 (D-190, 전에는 주민 '의심')
        self.assertEqual(kinds("110111-2345670"), [("corp", "suspect")])
        self.assertEqual(kinds("110111-2345670", DEFAULT), [])
        self.assertEqual(kinds("주민등록번호 110111-2345670"), [("rrn", "likely")])   # 주민번호 문맥이면 남김
        self.assertEqual(kinds("주민번호 900101-1234568"), [("rrn", "sure")])

    def test_frn(self):
        self.assertEqual(kinds("외국인 900101-5234561"), [("frn", "sure")])
        self.assertEqual(kinds("900101-5234560"), [("frn", "likely")])

    def test_fullwidth_digits_keep_offsets(self):
        t = "연락처 ０１０－５２３４－５６７８ 끝"
        self.assertEqual(len(normalize(t)), len(t))
        f = ALL.scan(t)[0]
        self.assertEqual((f.type_id, f.grade, f.start, f.end), ("mobile", "sure", 4, 17))

    def test_card(self):
        self.assertEqual(kinds("4556-7375-8689-9855"), [("card", "sure")])
        self.assertEqual(kinds("4556737586899855"), [("card", "likely")])
        self.assertEqual(kinds("결제 카드 4556737586899855"), [("card", "sure")])
        self.assertEqual(kinds("4556-7375-8689-9856"), [])                   # Luhn 실패
        self.assertEqual(kinds("3782-822463-10005"), [("card", "sure")])     # 아멕스 4-6-5

    def test_driver(self):
        self.assertEqual(kinds("서울 12-345678-90"), [("driver", "sure")])
        self.assertEqual(kinds("11-23-456789-01"), [("driver", "likely")])
        self.assertEqual(kinds("면허 112345678901"), [("driver", "suspect")])
        self.assertEqual(kinds("112345678901"), [])
        self.assertEqual(kinds("31-23-456789-01"), [])                        # 지역코드 범위 밖

    def test_passport(self):
        self.assertEqual(kinds("여권 M12345678"), [("passport", "likely")])
        self.assertEqual(kinds("M123A4567"), [("passport", "suspect")])

    def test_mobile_tel(self):
        self.assertEqual(kinds("010-5234-5678"), [("mobile", "sure")])
        self.assertEqual(kinds("01052345678"), [("mobile", "likely")])
        self.assertEqual(kinds("016-234-5678"), [("mobile", "likely")])
        self.assertEqual(kinds("+82 10-5234-5678"), [("mobile", "sure")])
        self.assertEqual(kinds("자택 031-523-4567"), [("tel", "likely")])
        self.assertEqual(kinds("02-5234-5678"), [])          # 이름·개인 표지 없는 일반전화는 기관·업무 번호로 봄 (D-180)
        self.assertEqual(kinds("홍길동 02-5234-5678")[-1], ("tel", "likely"))
        self.assertEqual(kinds("021234 5678"), [])
        self.assertEqual(kinds("대표번호 1588-1234"), [])

    def test_account(self):
        self.assertEqual(kinds("123-456-789012"), [])                         # 문맥 필수
        self.assertEqual(kinds("입금 계좌 123-456-789012"), [("account", "likely")])
        fs = ALL.scan("우리은행 1002-123-456789 예금주 김철수")
        self.assertEqual([(f.type_id, f.grade) for f in fs], [("account", "sure"), ("name", "likely")])

    def test_email(self):
        self.assertEqual(kinds("hong@example.com"), [("email", "suspect")])        # 이메일만 있음 — 결합하면 개인정보 (D-188)
        self.assertEqual(kinds("홍길동 hong@example.com")[-1], ("email", "sure"))  # 같은 줄에 이름
        self.assertEqual(kinds("noreply@example.com"), [])                         # 공유 역할 주소 (D-188)

    def test_birth_requires_context(self):
        self.assertEqual(kinds("1990.01.01"), [])
        self.assertEqual(kinds("생년월일 1990년 1월 1일"), [("birth", "suspect")])          # 생년월일만 있음 (D-191)
        self.assertIn(("birth", "likely"), kinds("홍길동 생년월일 1990년 1월 1일"))         # 이름과 이어지면 표지 등급
        self.assertIn(("birth", "likely"), kinds("홍길동 DOB 900101"))

    def test_vehicle_address_name(self):
        self.assertEqual(kinds("12가3456"), [("vehicle", "suspect")])
        self.assertEqual(kinds("차량 123가 4567"), [("vehicle", "suspect")])  # 차량번호만 있음 (D-191)
        self.assertIn(("vehicle", "likely"), kinds("홍길동 차량 123가 4567"))
        self.assertEqual(kinds("12퍼3456"), [])                               # 허용 목록 밖 글자
        self.assertEqual(kinds("부산광역시 해운대구 센텀로 99"), [("address", "suspect")])
        self.assertEqual(kinds("거주지: 부산광역시 해운대구 센텀로 99"), [("address", "suspect")])   # 주소만 있음 (D-191)
        self.assertIn(("address", "likely"), kinds("홍길동 거주지: 부산광역시 해운대구 센텀로 99"))
        self.assertIn(("address", "sure"), kinds("홍길동 부산광역시 해운대구 센텀로 99, 101동 1202호"))
        self.assertEqual(kinds("성명: 홍길동"), [("name", "likely")])
        self.assertEqual(kinds("담당자 안내"), [])
        self.assertEqual(kinds("이름 표시"), [])
        self.assertEqual(kinds("홍길동"), [])                                 # 표지어 없으면 탐지 안 함

    def test_password_other_ids(self):
        self.assertEqual(kinds("PW: qwer1234"), [("password", "likely")])
        self.assertEqual(kinds("비밀번호 = ********"), [])
        self.assertEqual(kinds("사번 2024-00123"), [("other_id", "likely")])
        self.assertEqual(kinds("학번: 20241234"), [("other_id", "likely")])

    def test_ip_mac_geo_bizno(self):
        self.assertEqual(kinds("192.168.10.20"), [("ip", "suspect")])
        self.assertEqual(kinds("접속 IP 192.168.10.20"), [("ip", "suspect")])   # 사람과 연결되는 문맥 없음 (D-143)
        self.assertEqual(kinds("사용자 kim 접속 IP 192.168.10.20")[-1], ("ip", "likely"))
        self.assertEqual(kinds("127.0.0.1 0.0.0.0"), [])
        self.assertEqual(kinds("version 1.2.3.4"), [])
        self.assertEqual(kinds("fe80::1ff:fe23:4567:890a"), [("ip", "suspect")])
        self.assertEqual(kinds("AA-BB-CC-11-22-33"), [("mac", "likely")])
        self.assertEqual(kinds("37.5665, 126.9780"), [("geo", "suspect")])
        self.assertEqual(kinds("12.5678 127.1234"), [])
        self.assertEqual(kinds("사업자 220-81-62517"), [("bizno", "suspect")])
        self.assertEqual(Detector().scan("220-81-62517"), [])                 # 기본 꺼짐

    def test_false_positive_list(self):
        for t in ["2026-11-30", "2026.11.30", "1,234,567원", "버전 1.2.3.4", "우편번호 06236", "1588-0000",
                  "제2026-123호", "주문번호 20261130123456", "송장번호 6012-3456-7890", "엑셀 일련번호 45291",
                  "3.14159 2.71828", "바코드 8801234567893", "주문번호 4556737586899855", "주문번호 9001051234568", "10:30:00"]:
            got = [k for k in kinds(t) if k[1] in ("sure", "likely")]
            self.assertEqual(got, [], t)

    def test_masked_values(self):
        fs = ALL.scan("900101-1******, 010-****-1234, 1234-****-****-5678, ab***@example.com")
        self.assertEqual([f.type_id for f in fs], ["masked"] * 4)
        self.assertTrue(all(f.grade is None for f in fs))

    def test_overlap_keeps_one(self):
        fs = ALL.scan("계좌 010-5234-5678")
        self.assertEqual([(f.type_id, f.grade) for f in fs], [("mobile", "sure")])

    def test_custom_keywords(self):
        d = Detector(ALL_TYPES, {"passport": ["PP No"]})
        self.assertEqual(kinds("PP No M12345678", d), [("passport", "likely")])

    def test_header_column_rules(self):
        text = "1\t김철수\tqwer1234\tP-123456"
        cells = [(0, 1, "번호"), (2, 5, "고객명"), (6, 14, "비밀번호"), (15, 23, "환자번호")]
        got = {(f.type_id, f.grade) for f in ALL.scan(text, lambda p: next((h for s, e, h in cells if s <= p <= e), ""), cells)}
        self.assertEqual(got, {("name", "likely"), ("password", "likely"), ("other_id", "likely")})


# ====================================================================== M2 결합 판단·민감정보
class ContextRules(unittest.TestCase):
    def test_combo_and_raise(self):
        fs, info = record("성명: 김민수, 접속 IP 10.1.2.3")
        self.assertTrue(info["combo"])
        ip = next(f for f in fs if f.type_id == "ip")
        self.assertEqual(ip.grade, "sure")
        self.assertIn("같은 행에 성명 함께 있음", ip.evidence)

    def test_geo_with_identifier(self):
        fs, _ = record("010-5234-5678 37.5665, 126.9780")
        g = next(f for f in fs if f.type_id == "geo")
        self.assertEqual((g.grade, g.risk), ("likely", "보통"))

    def test_sensitive_only_with_identifier(self):
        fs, info = record("진단명: 우울증, 연락처 010-5234-5678")
        self.assertEqual(info["sensitive"], ["건강"])
        self.assertEqual(fs[0].risk, "매우 높음")
        fs, info = record("진단명: 우울증 환자 수 120명")
        self.assertEqual((fs, info["sensitive"]), ([], []))

    def test_sensitive_keyword_inside_name_ignored(self):
        _, info = record("성명: 홍채원, 연락처 010-5234-5678")
        self.assertEqual(info["sensitive"], [])
        _, info = record("홍채원 연락처 010-5234-5678")
        self.assertEqual(info["sensitive"], [])
        _, info = record("홍채 인식 등록, 연락처 010-5234-5678")
        self.assertEqual(info["sensitive"], ["생체특징"])

    def test_kcd_needs_diagnosis_keyword(self):
        _, info = record("상병 J18.9 연락처 010-5234-5678")
        self.assertEqual(info["sensitive"], ["건강"])
        _, info = record("코드 J18.9 연락처 010-5234-5678")
        self.assertEqual(info["sensitive"], [])

    def test_bizno_with_name(self):
        d = Detector(ALL_TYPES)
        fs = d.scan("대표자 홍길동 사업자번호 220-81-62517")
        apply_record_rules(fs, "대표자 홍길동 사업자번호 220-81-62517", "행", SENS)
        self.assertEqual(next(f for f in fs if f.type_id == "bizno").grade, "likely")


# ====================================================================== M3·M4 추출기
class Extractors(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def w(self, name, data: bytes):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def test_encodings(self):
        self.assertEqual(detect_encoding("가나다".encode("utf-8")), "utf-8")
        self.assertEqual(detect_encoding("가나다라마".encode("cp949")), "cp949")
        self.assertEqual(detect_encoding("﻿가".encode("utf-8")), "utf-8-sig")
        self.assertEqual(detect_encoding("연락처 abc".encode("utf-16-le")), "utf-16-le")

    def test_csv_options(self):
        p = self.w("a.csv", "이름;연락처\n홍길동;010-5111-2222\n".encode("cp949"))
        segs = list(iter_segments(p, defaults()))
        loc = segs[1].locate(4, 17)
        self.assertEqual(loc, ("2행, 열 '연락처'", "연락처"))
        s = defaults()
        s["csv"]["header"] = "no"
        segs = list(iter_segments(p, s))
        self.assertEqual(segs[1].locate(4, 17)[0], "2행, 2열")

    def test_zip_and_unknown(self):
        p = self.w("a.zip", b"PK\x05\x06" + bytes(18))
        with self.assertRaises(CannotScan):
            list(iter_segments(p, defaults()))     # 압축은 읽어 나갈 때 판정 (빈 압축 → 검사할 파일 없음)

    def test_hwp_records(self):
        def rec(tag, body=b"", level=0):
            return struct.pack("<I", tag | (level << 10) | (len(body) << 20)) + body
        text = "성명: 홍길동".encode("utf-16-le") + struct.pack("<H", 9) + bytes(14) + \
            struct.pack("<H", 11) + bytes(14) + " 010-5234-5678".encode("utf-16-le") + struct.pack("<H", 13)
        sec = rec(66) + rec(67, text) + rec(66) + rec(66) + rec(67, "주민 900101-1234568".encode("utf-16-le"))
        self.assertEqual(hwp_para_text(text), "성명: 홍길동  010-5234-5678 ")
        comp = zlib.compressobj(9, zlib.DEFLATED, -15)
        raw = comp.compress(sec) + comp.flush()
        segs = list(hwp_segments_from_sections([raw], True))
        self.assertEqual([s.base for s in segs], ["1번째 문단", "3번째 문단"])
        head = b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000000, 0x03)
        self.assertEqual(hwp_flags(head), {"compressed": True, "password": True, "distribution": False})

    def test_hwp_password_vs_distribution_reason(self):
        """B-06: 암호 문서와 배포용 문서의 '검사 못함' 사유를 구분한다."""
        from unittest import mock
        import olefile
        from pii.extractors.binary import extract_hwp

        class FakeOle:
            def __init__(self, flags): self.flags = flags
            def exists(self, n): return n == "FileHeader"
            def openstream(self, n):
                import io
                return io.BytesIO(b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000000, self.flags))
            def listdir(self): return []
            def close(self): pass
        p = self.w("x.hwp", b"dummy")
        for flags, word in ((0x03, "암호가 걸린 문서"), (0x05, "배포용 문서")):
            with mock.patch.object(olefile, "isOleFile", return_value=True), \
                    mock.patch.object(olefile, "OleFileIO", return_value=FakeOle(flags)):
                with self.assertRaises(CannotScan) as cm:
                    list(extract_hwp(p, defaults()))
                self.assertIn(word, str(cm.exception))

    def test_excel_zero_restore_note(self):
        import openpyxl
        p = os.path.join(self.tmp, "a.xlsx")
        wb = openpyxl.Workbook()
        wb.active.append(["연락처"])
        wb.active.append([1052345678])
        wb.save(p)
        from pii.scanner import scan_file
        r = scan_file(p, defaults())
        f = r["findings"][0]
        self.assertEqual((f["type_id"], f["masked"]), ("mobile", "010-****-5678"))
        self.assertIn("엑셀 숫자형에서 앞 0 복원", f["evidence"])


# ====================================================================== DRM·일시 중지·열지 못한 폴더 (D-27·D-29)
class DrmPauseDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _w(self, name, data: bytes):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def test_drm_and_encrypted_files_are_not_clean(self):
        from pii.scanner import scan_file
        cases = {"a.txt": os.urandom(8000), "b.csv": os.urandom(8000), "c.docx": os.urandom(5000),
                 "d.hwp": b"FASOO" + os.urandom(5000), "e.pdf": os.urandom(5000), "f.png": os.urandom(3000)}
        for name, data in cases.items():
            r = scan_file(self._w(name, data), defaults())
            self.assertEqual(r["status"], "cannot", name)
            self.assertTrue(r["protected"], name)
            self.assertIn("암호화", r["message"], name)
        r = scan_file(self._w("g.hwp", b"FASOO" + os.urandom(5000)), defaults())
        self.assertIn("Fasoo", r["message"])

    def test_normal_text_not_flagged(self):
        from pii.scanner import scan_file
        txt = ("개인정보 보호 업무 안내 연락처 010-5234-5678 " * 500).encode("cp949")
        r = scan_file(self._w("n.txt", txt), defaults())
        self.assertEqual(r["status"], "detected")
        self.assertFalse(r["protected"])

    def _pause_resume(self, workers, nfiles):
        import time as _t
        from pii.scanner import Scanner
        for i in range(nfiles):
            self._w(f"f{i:03d}.txt", ("연락처 010-5234-5678\n" * 3000).encode("utf-8"))
        s = defaults()
        s["workers"] = workers
        sc = Scanner()
        sc.start([self.tmp], s)
        while sc.progress()["done"] < 1 and sc.running:
            _t.sleep(0.01)
        sc.pause()
        _t.sleep(0.6)
        done_at_pause = len(sc.files)
        _t.sleep(1.0)
        self.assertEqual(sc.progress()["state"], "paused" if sc.running else sc.state)
        if sc.running:
            self.assertLessEqual(len(sc.files) - done_at_pause, workers * 2)   # 진행 중이던 것만 끝남
        el1 = sc.progress()["elapsed"]
        _t.sleep(0.5)
        self.assertAlmostEqual(sc.progress()["elapsed"], el1, delta=0.2)           # 일시 중지 시간은 빼고 셈
        sc.resume()
        sc.wait(120)
        self.assertEqual(sc.state, "done")
        self.assertEqual(len(sc.files), nfiles)                                     # 하나도 빠지지 않음

    def test_pause_resume_single_process(self):
        self._pause_resume(1, 30)

    def test_pause_resume_process_pool(self):
        self._pause_resume(2, 40)

    def test_unreadable_dirs_recorded_and_exported(self):
        from pii.exporter import export
        from pii.scanner import Scanner
        self._w("a.txt", "연락처 010-5234-5678".encode())
        sc = Scanner()
        sc.start([self.tmp], defaults())
        sc.wait()
        sc._dir_error(PermissionError(13, "Permission denied", os.path.join(self.tmp, "잠긴폴더")))
        s = sc.summary()
        self.assertEqual(s["unreadable_dirs_total"], 1)
        self.assertEqual(s["unreadable_dirs"][0]["reason"], "접근 권한 없음")
        import openpyxl
        out = export(sc, os.path.join(self.tmp, "r.xlsx"))
        wb = openpyxl.load_workbook(out)
        self.assertIn("검사 못한 폴더", wb.sheetnames)
        self.assertEqual(wb["검사 못한 폴더"]["B2"].value, "접근 권한 없음")


# ====================================================================== HTML·근처 줄 문맥 (D-36, 0.3.0 버그 리포트)
class LinuxPseudoDirs(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "리눅스 전용")
    def test_pseudo_filesystems_skipped(self):
        """D-40: '/' 를 검사해도 /proc·/sys·/dev·/run 에는 들어가지 않는다."""
        from pii.scanner import Scanner
        sc = Scanner()
        sc.options = defaults()
        for p in ("/proc", "/sys", "/dev", "/run"):
            self.assertTrue(sc._excluded(os.path.basename(p), p), p)
        self.assertFalse(sc._excluded("home", "/home"))
        self.assertFalse(sc._excluded("proc", "/home/user/proc"))      # 같은 이름의 일반 폴더는 검사


class HtmlAndNearContext(unittest.TestCase):
    def _html(self, body, head=""):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.html")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(f"<html><head>{head}</head><body>{body}</body></html>")
        from pii.scanner import scan_file
        try:
            return scan_file(p, defaults())
        finally:
            shutil.rmtree(d)

    def test_script_style_comments_ignored(self):
        r = self._html("<p>본문</p><!-- 담당 x@example.com -->",
                       "<script>// a@example.com</script><style>/* b@example.com */</style>")
        self.assertEqual(r["total"], 0)

    def test_tags_inside_numbers_joined(self):
        r = self._html('<div>연락처 010-5234-<span class="_ _1"></span>5678</div>')
        self.assertEqual([(x["type_id"], x["masked"]) for x in r["findings"]], [("mobile", "010-****-5678")])

    def test_base64_not_sensitive(self):
        r = self._html('<img src="data:image/png;base64,AbdNaXyz"><div>연락처 010-5234-5678</div>')
        self.assertEqual(r["sensitive"], [])
        self.assertEqual(sensitive_check("xDNAy 010-5234-5678"), [])
        self.assertEqual(sensitive_check("DNA 검사, 연락처 010-5234-5678"), ["유전정보"])

    def test_page_location_and_near_name(self):
        r = self._html('<div class="pf w0">' + "".join(f"<div>{t}</div>" for t in
                       ["담당자", "사무관", "홍길동", "(02-5234-5678)", "배포"]) + "</div>")
        got = {(x["type_id"], x["location"], x["grade"]) for x in r["findings"]}
        self.assertEqual(got, {("name", "1쪽 3번째 줄", "likely"), ("tel", "1쪽 4번째 줄", "likely")})   # 이름과 이어진 업무 전화 (D-181)

    def test_role_words_not_names(self):
        for w in ("사무관", "주무관", "국장", "배포"):
            self.assertFalse(Detector(ALL_TYPES).scan(w, near=["담당자"]), w)


def sensitive_check(text):
    from pii.context import sensitive_categories
    return [c for c, _ in sensitive_categories(text, SENS)]


# ====================================================================== OCR 묶음 경로 (D-26)
class BundledOcr(unittest.TestCase):
    def test_tessdata_passed_by_env_not_quoted_config(self):
        """Windows(pytesseract 는 shlex posix=False)에서도 깨지지 않도록 경로를 설정 문자열에 넣지 않는다."""
        import shlex
        import pytesseract
        from unittest import mock
        from PIL import Image
        from pii.extractors import binary
        seen = {}

        def fake(img, lang=None, config="", timeout=0):
            seen["config"] = config
            seen["split_win"] = shlex.split(config, posix=False)
            seen["prefix"] = os.environ.get("TESSDATA_PREFIX")
            return "연락처 010-5234-5678"
        tmp = tempfile.mkdtemp(prefix="pi scan 공백 ")
        try:
            os.makedirs(os.path.join(tmp, "tessdata"))
            exe = os.path.join(tmp, "tesseract.exe" if os.name == "nt" else "tesseract")
            open(exe, "w").close()
            with mock.patch.object(pytesseract, "image_to_string", fake):
                lines = binary.ocr_lines(Image.new("L", (50, 20), 255), {"tesseract_path": exe})
            self.assertEqual(lines, ["연락처 010-5234-5678"])
            self.assertNotIn('"', seen["config"])
            self.assertTrue(all('"' not in a for a in seen["split_win"]))
            self.assertEqual(seen["prefix"], os.path.join(tmp, "tessdata"))
            self.assertNotEqual(os.environ.get("TESSDATA_PREFIX"), seen["prefix"])   # 끝나면 되돌림
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ====================================================================== 정확도·검사기·저장 (M3~M5)
class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_samples()
        from accuracy import evaluate, run
        cls.sc = run(workers=1)
        cls.rep = evaluate(cls.sc)

    def test_accuracy_criteria(self):
        r = self.rep
        self.assertGreaterEqual(r["a_recall"], 0.99)
        self.assertGreaterEqual(r["ab_precision"], 0.95)
        for k in ("status_errors", "missing", "extra", "grade_mismatch", "fp_violations", "other_errors"):
            self.assertEqual(r[k], [], k)
        self.assertEqual(r["loc_accuracy"], 1.0, r["missing"][:5])
        if r["ocr_line_diff"]:   # OCR 줄 번호 차이는 실패가 아니라 참고 정보 (D-25)
            print("\n[참고] OCR 줄 번호 차이:", r["ocr_line_diff"])
        if r.get("ocr_fix_grade"):  # 글자 인식 보정으로 찾은 값의 등급 상한 — 참고 (D-153·D-155)
            print("\n[참고] 글자 인식 보정으로 찾아 '가능성 높음'으로 둔 값:", r["ocr_fix_grade"])
        if r["missing_ocr_old"]:  # 낮은 엔진 경고가 붙은 파일의 OCR 미탐 — 참고 (D-144)
            print("\n[참고] 지원 최소 버전 아래 엔진에서 못 읽은 그림 속 값:", len(r["missing_ocr_old"]), "건")

    def test_process_pool_same_result(self):
        from accuracy import evaluate, run
        sc2 = run(workers=3)
        self.assertEqual(sc2.summary()["findings_total"], self.sc.summary()["findings_total"])
        self.assertEqual(evaluate(sc2)["missing"], [])

    def test_exports_have_no_raw_values(self):
        from pii.exporter import export
        with open(os.path.join(ROOT, "tests", "raw_values.json"), encoding="utf-8") as fh:
            raw = json.load(fh)
        tmp = tempfile.mkdtemp()
        try:
            blobs = []
            for fmt in ("xlsx", "csv", "json"):
                p = export(self.sc, os.path.join(tmp, "r." + fmt))
                if fmt == "xlsx":
                    # 셀 값을 직접 읽는다 (openpyxl 은 한글을 &#...; 문자 참조로 저장해 XML 글자 검색으로는 못 찾음)
                    import openpyxl
                    wb = openpyxl.load_workbook(p, read_only=True)
                    blobs.append("\n".join(str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True)
                                           for v in row if v is not None))
                    wb.close()
                else:
                    with open(p, encoding="utf-8-sig") as fh:
                        blobs.append(fh.read())
            all_text = "\n".join(blobs)
            leaked = [v for v in raw if v in all_text]
            self.assertEqual(leaked, [])
            self.assertIn("010-****-", all_text)
        finally:
            shutil.rmtree(tmp)

    def test_cancel_returns_partial(self):
        from pii.scanner import Scanner
        s = defaults()
        s["workers"] = 1
        sc = Scanner()
        sc.start([SAMPLES], s)
        sc.cancel()
        sc.wait(30)
        self.assertIn(sc.state, ("cancelled", "done"))
        self.assertLessEqual(len(sc.files), self.sc.summary()["files_total"])

    def test_findings_cap_but_full_counts(self):
        from pii.scanner import scan_file
        s = defaults()
        s["max_findings_per_file"] = 50
        r = scan_file(os.path.join(SAMPLES, "01_고객명부.csv"), s)
        self.assertEqual(len(r["findings"]), 50)
        self.assertTrue(r["truncated"])
        self.assertEqual(r["total"], 1500)

    def test_exclude_dirs(self):
        from pii.scanner import Scanner
        tmp = tempfile.mkdtemp()
        try:
            for d in ("AppData", "업무"):
                os.makedirs(os.path.join(tmp, d))
                with open(os.path.join(tmp, d, "a.txt"), "w", encoding="utf-8") as fh:
                    fh.write("연락처 010-5234-5678")
            sc = Scanner()
            sc.start([tmp], defaults())
            sc.wait()
            self.assertEqual([os.path.basename(os.path.dirname(f["path"])) for f in sc.files], ["업무"])
        finally:
            shutil.rmtree(tmp)


class Rrn1800sShape(unittest.TestCase):
    """D-184: 일곱째 자리 9·0(1800년대 출생 모양)은 '주민' 표지가 있거나 검증번호가 맞아도 주민번호로 보지 않음 —
    수행사 재검사 결과 주민번호 443건 중 259건이 '110111-0…' 같은 법인등록번호 모양이었음. 값은 합성 값."""
    def _mk(self, front, g):
        from pii.detectors import rrn_checksum
        for c in "0123456789":
            d = front + g + "23456" + c
            if rrn_checksum(d):
                return f"{front}-{g}23456{c}"
        raise AssertionError

    def test_dropped_with_reason(self):
        from pii.detectors import Detector
        for t in (self._mk("110111", "0"), "주민등록번호 " + self._mk("110111", "0"), "주민 " + self._mk("900101", "9")):
            det = Detector()
            self.assertEqual([f.type_id for f in det.scan(t) if f.type_id == "rrn"], [], t)
            self.assertTrue(any("1800년대" in k for k in det.dropped), t)

    def test_other_genders_kept(self):
        from pii.detectors import Detector
        self.assertEqual([f.grade for f in Detector().scan("주민등록번호 " + self._mk("820301", "1")) if f.type_id == "rrn"], ["sure"])

if __name__ == "__main__":
    unittest.main()
