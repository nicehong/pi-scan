"""법인등록번호·건강보험증번호 탐지 (D-150, 기본 꺼짐 — 사용자 결정 2026-12-04). 합성 값만 — 검증번호는 시험 안에서 계산."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector, bizno_ok, corp_checksum, frn_checksum, rrn_checksum  # noqa: E402
from pii.settings import ALL_TYPES, DEFAULTS, DEFAULT_OFF  # noqa: E402

W = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def corp(body12: str, ok: bool = True) -> str:
    c = (10 - sum(int(a) * (1 if i % 2 == 0 else 2) for i, a in enumerate(body12)) % 10) % 10
    d = body12 + str(c if ok else (c + 1) % 10)
    assert corp_checksum(d) == ok
    return f"{d[:6]}-{d[6:]}"


def rrn(body12: str) -> str:
    c = (11 - sum(int(a) * b for a, b in zip(body12, W)) % 11) % 10
    return f"{body12[:6]}-{body12[6:]}{c}"


# 주민 검증식에는 맞지 않는 법인 번호 (일곱째 자리 0 — 법인 번호에 흔함)
C_OK = next(v for v in (corp(f"1101110{i:05d}") for i in range(100)) if not rrn_checksum(v.replace("-", "")))


class Defaults(unittest.TestCase):
    def test_off_by_default(self):
        self.assertTrue({"corp", "health", "bizno"} <= DEFAULT_OFF)
        self.assertFalse({"corp", "health"} & set(DEFAULTS["enabled_types"]))
        self.assertTrue({"corp", "health"} <= set(ALL_TYPES))
        d = Detector()                                    # 기본 설정
        self.assertEqual([f.type_id for f in d.scan(f"법인등록번호 {C_OK}") if f.type_id == "corp"], [])


class Corp(unittest.TestCase):
    def setUp(self):
        self.det = Detector(enabled=ALL_TYPES)

    def _t(self, text, header=""):
        h = (lambda pos: header) if header else None
        return [(f.type_id, f.grade) for f in self.det.scan(text, header_at=h)]

    def test_checksum_and_context(self):
        self.assertEqual(self._t(f"법인등록번호 {C_OK}"), [("corp", "likely")])
        self.assertEqual(self._t(f"(주)가나정보 {C_OK}"), [("corp", "likely")])
        self.assertEqual(self._t(C_OK, header="법인등록번호"), [("corp", "likely")])
        self.assertEqual(self._t(f"법인번호 {C_OK.replace('-', '')}"), [("corp", "likely")])

    def test_bad_checksum_needs_context(self):
        bad = corp(C_OK.replace("-", "")[:12], ok=False)
        self.assertEqual(self._t(f"법인등록번호 {bad}"), [("corp", "suspect")])
        self.assertNotIn("corp", [t for t, _ in self._t(f"번호 {bad}")])

    def test_unhyphenated_without_context_not_corp(self):
        self.assertNotIn("corp", [t for t, _ in self._t(f"상품코드 {C_OK.replace('-', '')}")])

    def test_personal_numbers_stay_personal(self):
        v = rrn("900101123456")
        self.assertEqual(self._t(f"법인등록번호 {v}")[0][0], "rrn")
        self.assertEqual(self._t(f"주민등록번호 {v}"), [("rrn", "sure")])

    def test_no_context_keeps_rrn_priority(self):
        # 문맥 없는 법인 모양 값이 1900년대 생 모양이면 개인정보 우선 — 주민번호 '의심'이 이긴다
        v = next(x for x in (corp(f"8501011{i:05d}") for i in range(100)) if not rrn_checksum(x.replace("-", "")))
        self.assertEqual(self._t(v)[0][0], "rrn")
        # 1800년대 생 모양(일곱째 자리 0)은 살아 있는 사람 번호가 아니라 주민번호에서 빠지고 법인 '의심'
        self.assertEqual(self._t(C_OK), [("corp", "suspect")])

    def test_frn_shape_in_corp_column(self):
        # 법인 검증식·외국인 검증식에 모두 맞는 값: 둘 다 버리던 구멍(BMT 재측정)은 막혀 있어야 한다.
        # 2026-12-04 D-157 은 외국인 '의심'으로 남겼으나, 2026-12-22 사용자 제보로 바꿈(D-207): 등기관서·법인 종류 모양과 법인 검증식,
        # 법인 표지가 모두 맞으면 법인번호 — 법인 항목을 켰을 때만 보인다
        v = next(x for x in (corp(f"1201117{i:05d}") for i in range(2000)) if frn_checksum(x.replace("-", "")))
        self.assertEqual(self._t(v, header="법인등록번호"), [("corp", "likely")])
        self.assertEqual(self._t(f"법인등록번호 {v}"), [("corp", "likely")])
        self.assertEqual(self._t(f"외국인등록번호 {v}")[0][0], "frn")

    def test_lot_context_not_corp(self):
        v = next(x for x in (corp(f"2509016{i:05d}") for i in range(100)) if not rrn_checksum(x.replace("-", "")))
        self.assertNotIn("corp", [t for t, _ in self._t(f"생산 로트 {v}")])
        self.assertNotIn("corp", [t for t, _ in self._t(f"주문번호 {v}")])
        # 외국인 검증식이 우연히 맞는 값이면 외국인 '의심'(D-157), 아니면 법인 '가능성 높음'
        want = [("frn", "suspect")] if frn_checksum(v.replace("-", "")) else [("corp", "likely")]
        self.assertEqual(self._t(f"법인등록번호 {v}"), want)


class Health(unittest.TestCase):
    def setUp(self):
        self.det = Detector(enabled=ALL_TYPES)

    def _t(self, text, header=""):
        h = (lambda pos: header) if header else None
        return [(f.type_id, f.grade) for f in self.det.scan(text, header_at=h)]

    def test_context_required(self):
        self.assertEqual(self._t("건강보험증번호: 51234567890"), [("health", "likely")])
        self.assertEqual(self._t("보험증 5-1234567890"), [("health", "likely")])
        import shutil
        from pii.scanner import scan_file
        from pii.settings import defaults
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "a.csv")
            with open(p, "w", encoding="utf-8-sig") as fh:
                fh.write("구분,건강보험증 번호\n1,51234567890\n")
            r = scan_file(p, dict(defaults(), enabled_types=ALL_TYPES, _exceptions={}))
            self.assertEqual(r["counts"].get("health"), 1, r["counts"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertNotIn("health", [t for t, _ in self._t("주문번호 51234567890")])
        self.assertNotIn("health", [t for t, _ in self._t("51234567890")])

    def test_mobile_shape_excluded(self):
        self.assertNotIn("health", [t for t, _ in self._t("건강보험 상담 01052345678")])

    def test_off_still_caught_as_other_id(self):
        # 건강보험증번호를 꺼도 표지가 있으면 기타 식별번호로 잡힌다 (개인정보를 놓치지 않음)
        d = Detector(enabled=[t for t in ALL_TYPES if t != "health"])
        self.assertIn("other_id", [f.type_id for f in d.scan("건강보험증번호: 51234567890")])


class Bizno(unittest.TestCase):
    def test_checksum(self):
        det = Detector(enabled=ALL_TYPES)
        good = next(f"{b[:3]}-{b[3:5]}-{b[5:]}" for b in (f"1208{i:06d}" for i in range(100000)) if bizno_ok(b))
        body = good.replace("-", "")
        bad = f"{body[:3]}-{body[3:5]}-{body[5:9]}{(int(body[9]) + 1) % 10}"
        self.assertIn("bizno", [f.type_id for f in det.scan(f"사업자등록번호 {good}")])
        self.assertNotIn("bizno", [f.type_id for f in det.scan(f"사업자등록번호 {bad}")])


if __name__ == "__main__":
    unittest.main()
