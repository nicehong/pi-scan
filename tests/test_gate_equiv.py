"""검사 전 거르기(필수 조각)가 결과를 바꾸지 않는지 (D-213).
정규식이 일치하는 글은 반드시 그 항목의 거르기를 통과해야 하고, 주소는 줄인 찾기와 원래 찾기의 결과가 같아야 한다.
정규식을 넓히고 조각을 그대로 두면 여기서 실패한다. 자료는 모두 합성."""
import random
import unittest

import tests._ocr_env  # noqa: F401
from pii import detectors as D

PIECES = ["850315", "1234568", "8503151", "010", "02", "031", "070", "+82", "82", "(010)", "(02)", "0", "10", "2345", "6789", "123", "12", "34",
          "1", "2", "3", "7", "9", "-", "-", "-", " ", " ", ".", "  ", "\t", "\t", "\n", "/", "(", ")", ",", "@", "=", "M", "m", "AB", "K", "x",
          "서울", "서울특별시", "경기도", "전라남도", "세종", "강남구", "수원시", "고양시 덕양구", "테헤란로", "한빛길", "로", "길", "동", "리", "가",
          "역삼동", "산", "산 ", "번지", "주소", "면허", "여권", "주민", "가나", "12가", "호", "３", "１２", "김", "이다", "으로", "101동 1203호"]
GATED = ("rrn", "frn", "corp", "driver", "passport", "mobile", "tel")


def texts(n, seed):
    r = random.Random(seed)
    for _ in range(n):
        yield "".join(r.choice(PIECES) for _ in range(r.randint(2, 14)))
    # 형식을 거의 갖춘 값의 변형 — 무작위만으로는 긴 번호가 잘 나오지 않음
    sep = ["", "", "-", " ", ".", " - ", "- ", " -", "  ", "\t", "/"]
    d = lambda k: "".join(r.choice("0123456789") for _ in range(k))      # noqa: E731
    for _ in range(n):
        a, b, c = r.choice(sep), r.choice(sep), r.choice(sep)
        v = r.choice([
            lambda: d(6) + a + r.choice("12345678") + d(6),
            lambda: r.choice(["010", "011", "(010)", "+8210", "+82-10", "+82(0)10", "82-10", "008210", "(82)10", "(0082) 10"]) + a + d(4) + b + d(4),
            lambda: r.choice(["02", "(02)", "031", "(064)", "070", "+822", "+82-31", "+82(0)2", "+82 (0)51"]) + a + d(r.choice((3, 4))) + b + d(4),
            lambda: r.choice(["서울", "경기", "11", "28"]) + a + d(2) + b + d(6) + c + d(2),
            lambda: r.choice(["M", "s", "AB", "K", "k"]) + r.choice([d(8), d(7), d(3) + "A" + d(4)]),
        ])()
        yield r.choice(["", "전화 ", "x", "7", "가", "\t", "(", "주민번호:", "2024-01-02\t"]) + v + r.choice(["", " 끝", "\t3", "x", "-1", "번", ")"])


class GateEquivTest(unittest.TestCase):
    def test_pattern_match_passes_gate(self):
        det = D.Detector(enabled=[t.id for t in D.TYPES])
        hits = dict.fromkeys(GATED, 0)
        for raw in texts(12000, 7):
            t = D.normalize(raw)
            if not t.strip():
                continue
            g = det._gates(t, None, D._DIGIT.search(t) is not None)
            for tid in GATED:
                pats = [D.TYPE_MAP[tid].pattern] + ([D.DRIVER_DIGITS] if tid == "driver" else [])
                if any(p.search(t) for p in pats):
                    hits[tid] += 1
                    self.assertTrue(g[tid], (tid, raw))
        for tid, n in hits.items():
            self.assertGreater(n, 100, tid)            # 시험이 실제로 그 형식을 만들어 냈는지

    def test_address_search_same(self):
        pat, n = D.TYPE_MAP["address"].pattern, 0
        r = random.Random(3)
        for raw in texts(12000, 11):
            t = D.normalize(raw)
            for pos in (0, r.randint(0, len(t))):
                a, b = pat.search(t, pos), D._AddrPattern.search(t, pos)
                self.assertEqual(a and (a.span(), a.groupdict()), b and (b.span(), b.groupdict()), (raw, pos))
                n += a is not None
        self.assertGreater(n, 1000)

    def test_same_as_ungated(self):
        """거르기를 모두 연 탐지기와 최종 검출이 같음."""
        class Open(D.Detector):
            def _gates(self, *a, **k):
                g = super()._gates(*a, **k)
                return dict(g, **{t: True for t in GATED if t != "driver"}, d6=True)
        types = [t.id for t in D.TYPES]
        a, b = D.Detector(enabled=types), Open(enabled=types)
        found = 0
        for raw in texts(5000, 23):
            x = [f.to_dict() for f in a.scan(raw)]
            self.assertEqual(x, [f.to_dict() for f in b.scan(raw)], raw)
            found += len(x)
        self.assertGreater(found, 300)


if __name__ == "__main__":
    unittest.main()
