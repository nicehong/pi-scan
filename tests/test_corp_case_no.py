"""법인등록번호를 주민·외국인번호로, 법원 사건번호를 차량번호로 보던 오탐 (D-207, 사용자 제보 2026-12-22). 값은 모두 합성."""
import collections
import os
import random
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pii import settings  # noqa: E402
from pii.detectors import corp_checksum, frn_checksum, normalize, rrn_checksum  # noqa: E402
from pii.scanner import scan_file  # noqa: E402


def scan(text, name="a.txt", **opt):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        s = dict(settings.defaults(), _exceptions={"key": "5a" * 32}, **opt)      # 실제 프로그램처럼 비밀키가 있어야 같은 번호를 하나로 셈
        return collections.Counter(f["type_id"] for f in scan_file(p, s)["findings"])


def corp(sex, want=None, seed=1):
    """'110111-' 모양의 합성 법인번호. want: 우연히 맞을 개인 번호 검증식."""
    rnd = random.Random(seed)
    while True:
        b = f"110111{sex}{rnd.randrange(10**5):05d}"
        d = next(b + str(i) for i in range(10) if corp_checksum(b + str(i)))
        if want is None or want(d):
            return d


R = corp("4", rrn_checksum)                      # 주민 검증식에도 맞는 법인번호
F = corp("7", frn_checksum)                      # 외국인 검증식에도 맞는 법인번호
X = corp("7", lambda d: not frn_checksum(d))     # 외국인 검증식은 틀림


def h(d):
    return d[:6] + "-" + d[6:]


class CorpNumberTest(unittest.TestCase):
    def test_company_name_before(self):
        for d in (R, F, X):
            for v in (d, h(d)):
                for line in (f"푸른솔㈜ (舊 옛솔㈜) {v}", f"(주)한빛테크 {v}", f"주식회사 가람 {v} 서울"):
                    self.assertEqual(sum(scan(line + "\n").values()), 0, line[:12])

    def test_spaced_label(self):
        for lab in ("법 인 등록번호", "법인 등록번호", "법 인 등 록 번 호", "법인등록번호", "법 인 번 호", "등 기 번 호"):
            for d in (R, F, X):
                self.assertEqual(sum(scan(f"{lab} {h(d)} 매출액 25,460,911 24,599,944\n").values()), 0, lab)

    def test_header_line_and_column(self):
        body = "".join(f"{i} 가람물산 {h(d)} 비상장\n" for i, d in enumerate((R, F, X)))
        self.assertEqual(sum(scan("연번 회사명 법인등록번호 비고\n" + body).values()), 0)
        self.assertEqual(sum(scan("연번 회사명 법 인 등록번호 비고\n" + body).values()), 0)
        self.assertEqual(sum(scan(f"회사명,법인등록번호\n가람,{h(R)}\n가람,{h(F)}\n", "a.csv").values()), 0)

    def test_people_kept(self):
        """같은 모양이어도 주민·외국인 표지가 있거나 법인 단서가 없으면 그대로 찾는다."""
        self.assertEqual(scan(f"성명,주민등록번호\n박서연,{h(R)}\n", "a.csv")["rrn"], 1)
        self.assertEqual(scan(f"푸른솔㈜ 가족 주민번호 {h(R)}\n")["rrn"], 1)
        self.assertEqual(scan(f"푸른솔㈜ 외국인등록번호 {h(F)}\n")["frn"], 1)
        self.assertEqual(scan(f"주민(법인)등록번호 {h(R)}\n")["rrn"], 1)
        self.assertEqual(scan(f"박서연 {h(R)}\n")["rrn"], 1)
        self.assertEqual(scan(f"외국인등록번호 {h(X)}\n")["frn"], 1)

    def test_other_person_numbers_on_company_line_kept(self):
        """법인 모양이 아닌 주민번호는 회사 이름 옆이어도 그대로."""
        rnd = random.Random(3)
        while True:
            d = f"850321{rnd.choice('12')}{rnd.randrange(10**6):06d}"
            if rrn_checksum(d):
                break
        self.assertEqual(scan(f"푸른솔㈜ 대표 {h(d)}\n")["rrn"], 1)
        self.assertEqual(scan(f"법인등록번호 {h(R)} 대표자 주민번호 {h(d)}\n")["rrn"], 1)

    def test_shown_as_corp_when_enabled(self):
        got = scan(f"푸른솔㈜ 법인등록번호 {h(R)}\n", enabled_types=["rrn", "frn", "corp"])
        self.assertEqual(dict(got), {"corp": 1})


class ExampleNumberTest(unittest.TestCase):
    """작성 방법을 알려 주는 예시 번호 (D-207, 사용자 제보 2026-12-22)."""
    V = "760123-2134567"

    def test_pdf_invisible_char(self):
        q = "\ufffe"
        t = f"주민번호는{q}‘-’{q}없이{q}숫자만{q}입력하며(예{q}:{q}7601232134567),{q}날짜를{q}입력할{q}경우"
        self.assertEqual(sum(scan(t + "\n").values()), 0)
        self.assertEqual(scan(f"주민번호{q}{self.V}{q}입력\n")["rrn"], 1)

    def test_example_forms(self):
        for t in ("(예 : {})", "(예:{})", "예) {}", "(ex. {})", "작성례 : {}", "{} (예시)"):
            self.assertEqual(sum(scan("주민번호 " + t.format(self.V) + "\n").values()), 0, t)

    def test_value_after_closed_example_kept(self):
        for t in ("날짜 입력(예 : 2020-01-01), 주민번호 {}", "이름(예: 홍길동(가명)) 주민번호 {}", "예금주 주민번호 {}", "차례: 주민번호 {}"):
            self.assertEqual(scan(t.format(self.V) + "\n")["rrn"], 1, t)

    def test_filler_tail(self):
        for v in ("600201-1234567", "850321-2234567", "900101-1111111", "900101-1000000", "210315-3234567"):
            ok = rrn_checksum(v.replace("-", ""))
            got = scan(f"주민등록번호 : {v} (주민번호 전체기재)\n")
            self.assertEqual(got["rrn"], 1 if ok else 0, v)
        self.assertEqual(sum(scan("주민등록번호 : 600201-1234567 (주민번호 전체기재)\n").values()), 0)
        self.assertEqual(scan("주민등록번호 : 600201-1234576\n")["rrn"], 1)          # 이어진 숫자가 아니면 그대로

    def test_filler_tail_with_valid_checksum(self):
        """검증번호까지 우연히 맞는 견본: 1234567 은 빼고(사용자 결정), 그 밖의 견본 뒷자리는 '의심'."""
        days = [f"{y:02d}{m:02d}05" for y in range(50, 99) for m in range(1, 13)]
        d = next(x + "1234567" for x in days if rrn_checksum(x + "1234567"))
        self.assertEqual(sum(scan(f"주민등록번호 {h(d)}\n").values()), 0)
        self.assertEqual(sum(scan("주민등록번호 901206-1234567\n").values()), 0)
        d = next(x + "2234567" for x in days if rrn_checksum(x + "2234567"))
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(f"주민등록번호 {h(d)}\n")
            self.assertEqual([(f["type_id"], f["grade"]) for f in scan_file(p, settings.defaults())["findings"]], [("rrn", "suspect")])

    def test_line_end_hyphen_from_pdf(self):
        self.assertEqual(normalize("031-729\ufffe\n2114"), "031-729-\n2114")
        self.assertEqual(normalize("가\ufffe나 12\ufffe34"), "가 나 12 34")


def person(seed):
    rnd = random.Random(seed)
    while True:
        d = f"{rnd.randrange(60, 99)}{rnd.randrange(1, 13):02d}{rnd.randrange(1, 29):02d}{rnd.choice('12')}{rnd.randrange(10**6):06d}"
        if rrn_checksum(d):
            return d


class PatentNumberTest(unittest.TestCase):
    def test_patent_no(self):
        for t in ("기능성 음료(No. 1005123220000)", "특허 1005123220000", "등록번호 1005123220000", "1005123220000", "발명의 명칭 음료 1005123220001"):
            self.assertEqual(sum(scan(t + "\n").values()), 0, t)

    def test_people_kept(self):
        self.assertEqual(scan("주민등록번호 1005123220000\n")["rrn"], 1)
        d = person(5)
        for t in (f"No. {d}", f"No. 3 박서연 {d}", f"특허 발명자 박서연 {d}", d):
            self.assertEqual(scan(t + "\n")["rrn"], 1, t[:8])


class ExampleTableTest(unittest.TestCase):
    """표 제목에 '예시'가 있으면 그 표 전체가 예시, 표가 끝난 뒤는 그대로 검사 (사용자 제보 2026-12-22)."""
    TITLE = "< (예시) 개인식별정보 가명처리 방법 >"
    HEAD = ["주민등록번호", "암호화된 값", "통계고유번호"]

    def rows(self, n):
        return [self.HEAD] + [[person(i), "ABEEE8F0D3ABE6A3" * 4, str(183191613 + i)] for i in range(n)]

    @staticmethod
    def hwpx(path, *parts):
        """parts: 글(문단) 또는 행 목록(표)"""
        P = lambda t: f'<hp:p><hp:run><hp:t>{t.replace("<", "&lt;").replace(">", "&gt;")}</hp:t></hp:run></hp:p>'
        T = lambda rs: "<hp:p><hp:run><hp:tbl>" + "".join("<hp:tr>" + "".join(
            f"<hp:tc><hp:subList>{P(c)}</hp:subList></hp:tc>" for c in r) + "</hp:tr>" for r in rs) + "</hp:tbl></hp:run></hp:p>"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/hwp+zip")
            z.writestr("Contents/section0.xml", '<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
                       'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">' + "".join(P(x) if isinstance(x, str) else T(x) for x in parts) + "</hs:sec>")

    @staticmethod
    def docx(path, *parts):
        import docx
        d = docx.Document()
        for x in parts:
            if isinstance(x, str):
                d.add_paragraph(x)
                continue
            t = d.add_table(0, len(x[0]))
            for r in x:
                for c, v in zip(t.add_row().cells, r):
                    c.text = v
            d.add_paragraph("")
        d.save(path)

    def n(self, maker, *parts):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a." + maker.__name__)
            maker(p, *parts)
            return sum(1 for f in scan_file(p, settings.defaults())["findings"] if f["type_id"] == "rrn")

    def test_whole_table_is_example(self):
        for mk in (self.hwpx, self.docx):
            for title in (self.TITLE, "[작성 예시]", "표 3. 가명처리 예시", [[self.TITLE]]):
                self.assertEqual(self.n(mk, title, self.rows(8)), 0, (mk.__name__, title))

    def test_hwpx_two_tables_in_one_paragraph(self):
        """한 문단에 나란히 놓인 표(주민번호 표·외국인번호 표)도 같은 제목에 딸린 것 — 올려 주신 한글 파일의 모양."""
        two = self.rows(3)
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.hwpx")
            self.hwpx(p, self.TITLE, two, two)
            with zipfile.ZipFile(p) as z:
                x = z.read("Contents/section0.xml").decode()
            x = x.replace("</hp:tbl></hp:run></hp:p><hp:p><hp:run><hp:tbl>", "</hp:tbl></hp:run><hp:run><hp:tbl>")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("mimetype", "application/hwp+zip")
                z.writestr("Contents/section0.xml", x)
            self.assertEqual(scan_file(p, settings.defaults())["findings"], [])

    def test_hwp_cells_know_their_table(self):
        import struct
        from pii.extractors.binary import HWPTAG_PARA_HEADER, HWPTAG_PARA_TEXT, hwp_segments_from_sections
        rec = lambda tag, lv, b: struct.pack("<I", tag | lv << 10 | len(b) << 20) + b
        para = lambda lv, t: rec(HWPTAG_PARA_HEADER, lv, b"\0" * 22) + (rec(HWPTAG_PARA_TEXT, lv + 1, t.encode("utf-16le")) if t else b"")
        raw = para(0, self.TITLE) + para(0, "") + para(2, "주민등록번호") + para(2, "가") + para(0, "본문") + para(0, "") + para(2, "나")
        got = [s.tbl for s in hwp_segments_from_sections([raw], False)]
        self.assertEqual(got[0], -1)
        self.assertEqual(got[3], -1)
        self.assertEqual(got[1], got[2])
        self.assertNotIn(got[4], (-1, got[1]))

    def test_after_table_is_real(self):
        for mk in (self.hwpx, self.docx):
            self.assertEqual(self.n(mk, self.TITLE, self.rows(5), "실제 명단", self.rows(4)), 4, mk.__name__)
            self.assertEqual(self.n(mk, self.TITLE, self.rows(5), f"박서연 {person(77)}"), 1, mk.__name__)

    def test_guide_line_before_real_form(self):
        """'예시를 참고하여 작성하세요' 뒤의 표는 실제로 채운 양식 — 표 전체를 빼지 않는다."""
        for mk in (self.hwpx, self.docx):
            self.assertGreaterEqual(self.n(mk, "예시를 참고하여 작성하세요", self.rows(8)), 5, mk.__name__)

    def test_long_table_is_not_all_example(self):
        self.assertEqual(self.n(self.docx, self.TITLE, self.rows(100)), 71)          # 칸 제목 + 29행까지만 예시

    def test_flattened_pdf_lines(self):
        body = "".join(f"{a} {b[:30]}\n{b[30:]}\n{c}\n" for a, b, c in self.rows(6)[1:])
        text = f"{self.TITLE}\n주민등록번호 암호화된 값 통계고유번호\n{body}"
        self.assertEqual(scan(text)["rrn"], 0)
        self.assertEqual(scan(text + f"가 문단\n나 문단\n다 문단\n박서연 {person(78)}\n")["rrn"], 1)


class CaseNumberTest(unittest.TestCase):
    def test_court_case(self):
        for line in ("서울고등법원 25누1234 시정명령 취소소송", "25누1234 과징금 처분취소", "대법원 98두5678 2001. 3. 2. 선고", "92다4567 판결", "사건번호 25도1234", "대법원 24다5678", "25나1234 판결"):
            self.assertEqual(scan(line + "\n")["vehicle"], 0, line)

    def test_plates_kept(self):
        for line in ("25누1234", "차량번호 25누1234", "판결문 피고 승용차 25누1234", "법원 주차장 25누1234 주차", "법원 방문 25나1234"):
            self.assertEqual(scan(line + "\n")["vehicle"], 1, line)


class ResultReviewTest(unittest.TestCase):
    """사용자 결과 파일 검토에서 나온 나머지 오탐 (D-209)."""

    def test_case_number_list_without_court_word(self):
        rnd = random.Random(4)
        case = "".join(f"{i} 25누{rnd.randrange(1000, 9999)} 원고 일부\n" for i in range(12))
        self.assertEqual(sum(scan(case).values()), 0)
        self.assertEqual(sum(scan(case + "12 26구4321 각하\n").values()), 0)
        self.assertEqual(scan("".join(f"{i} 25누{rnd.randrange(1000, 9999)}\n" for i in range(4)))["vehicle"], 4)      # 몇 건뿐이면 그대로
        self.assertEqual(scan("".join(f"차량번호 25누{rnd.randrange(1000, 9999)}\n" for i in range(12)))["vehicle"], 12)

    def test_plate_list_kept(self):
        rnd = random.Random(5)
        plates = "".join(f"{i} {rnd.randrange(10, 70)}{rnd.choice('가나다라마거너더러머구누두루무')}{rnd.randrange(1000, 9999)}\n" for i in range(40))
        self.assertEqual(scan(plates)["vehicle"], 40)

    def test_counts_after_drop(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("".join(f"{i} 25누{1100 + i * 37}\n" for i in range(9)))
            r = scan_file(p, settings.defaults())
        self.assertEqual((r["status"], r["total"], r["findings"], r["max_risk"], sum(r["grade_counts"].values())), ("clean", 0, [], "", 0))
        self.assertEqual(r["dropped"], {"법원 사건번호": 9})

    def test_document_words_are_not_names(self):
        for w in ("부서명", "경영진", "단시간", "하시기", "차량명", "고지문", "방법론"):
            for t in ("담당 {}", "강사 {}", "문의 {}", "담당자 {}", "보고자 {}", "{} 교수"):
                self.assertEqual(scan(t.format(w) + "\n")["name"], 0, t.format(w))
        self.assertEqual(scan("담당자 하시은\n")["name"], 1)

    def test_repeated_digit_mobile_is_suspect(self):
        for v, g in (("010-3333-4444", "suspect"), ("010-9999-9999", "suspect"), ("010-3333-1234", "suspect"), ("010-3333-4445", "sure"), ("010-2345-6789", "sure")):
            with tempfile.TemporaryDirectory() as t:
                p = os.path.join(t, "a.txt")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(f"연락처 {v}\n")
                self.assertEqual([f["grade"] for f in scan_file(p, settings.defaults())["findings"]], [g], v)

    def test_colons_are_not_ipv6(self):
        for t in ("시간 ::12:30", "가나::1:2 다라"):
            self.assertEqual(scan(t + "\n")["ip"], 0, t)
        self.assertEqual(scan("접속 IP fe80::1:2\n")["ip"], 1)


class BareNumberTest(unittest.TestCase):
    """표기도 붙임표도 없고 검증번호까지 틀린 13자리는 뺀다 (붙여 쓴 것은 D-210, 사용자 결정 2026-12-22.
    6자리와 7자리가 빈칸이나 칸으로 나뉜 것은 D-244, 사용자 결정 2026-12-25)"""
    BAD, BADF, NEW = "8503211234576", "8503215234576", "2205153234576"
    OK = next(f"850321123457{i}" for i in range(10) if rrn_checksum(f"850321123457{i}"))

    def test_dropped_without_label(self):
        for v in (self.BAD, self.BADF):
            for t in ("{}", "전자문서 {} 처리함", "결재 목록\n\n1 {} 완료"):
                self.assertEqual(sum(scan(t.format(v) + "\n").values()), 0, (t, v))

    def test_kept_with_hyphen_checksum_or_new_scheme(self):
        for v in (h(self.BAD), self.OK, self.NEW, "850321 " + self.OK[6:], "220515 3234576"):
            self.assertEqual(scan(f"전자문서 {v} 처리함\n")["rrn"], 1, v)

    def test_spaced_is_dropped_the_same_way(self):
        for v in ("850321 1234576", "850321  1234576", "850321\t1234576", "850321 5234576"):
            for t in ("{}", "{} 입금", "박서연 {} 서울", "결재 목록\n\n1 {} 완료"):
                self.assertEqual(sum(scan(t.format(v) + "\n").values()), 0, (t, v))
        self.assertEqual(scan("박서연,850321,1234576\n이도윤,850321 1234576,서울\n", "a.csv")["rrn"], 0)

    def test_spaced_is_kept_with_label_or_column_title(self):
        v = "850321 1234576"
        for t in (f"주민번호 {v}\n", f"등록번호 {v}\n", f"{v} (주민번호)\n", f"성명 주민등록번호\n\n박서연 {v}\n",
                  f"생년월일과 연락처\n\n박서연 {v}\n", f'{{"jumin": "{v}"}}\n'):
            self.assertEqual(scan(t)["rrn"], 1, t)
        for head in ("성명,주민등록번호,주소", "성명,신분확인번호,주소", "성명,번호,주소"):
            self.assertEqual(scan(f"{head}\n박서연,{v},서울\n", "a.csv")["rrn"], 1, head)
        for head in ("성명,주민등록번호,", "성명,,주민등록번호", "성명,주민번호 앞,주민번호 뒤"):      # 앞뒤 자리를 다른 칸에 적은 표
            self.assertEqual(scan(f"{head}\n박서연,850321,1234576\n", "a.csv")["rrn"], 1, head)

    def test_kept_with_label_anywhere_on_page(self):
        row = f"박서연 {self.BAD} 010-2345-6781\n"
        for head in ("주민등록번호", "성명 주민번호 연락처", "주 민 등 록 번 호", "성명 생년월일 연락처", "성 명 외국인등록번호", "실명번호", "고유식별번호"):
            self.assertEqual(scan(head + "\n\n" + row * 3)["rrn"], 3, head)
        self.assertEqual(scan(f"주민번호 {self.BAD}\n")["rrn"], 1)
        self.assertEqual(scan(f"등록번호 {self.BAD}\n")["rrn"], 1)

    def test_kept_under_column_title(self):
        for head in ("주민등록번호", "신분확인번호", "번호", "내용"):
            self.assertEqual(scan(f"성명,{head}\n박서연,{self.BAD}\n", "a.csv")["rrn"], 1, head)
        self.assertEqual(scan('{"jumin": "%s"}' % self.BAD, "a.json")["rrn"], 1)

    def test_label_in_other_archive_member_does_not_count(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.zip")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("1.txt", "주민등록번호 안내\n")
                z.writestr("2.txt", f"전자문서 {self.BAD} 처리함\n")
                z.writestr("3.txt", f"주민등록번호\n\n{self.BAD}\n")
            got = [f["location"] for f in scan_file(p, settings.defaults())["findings"] if f["type_id"] == "rrn"]
        self.assertEqual(len(got), 1)
        self.assertIn("3.txt", got[0])


class ExternalReviewTest(unittest.TestCase):
    """외부 검토(2026-12-23)에서 나와 재현한 것 (D-211)"""
    BAD = "8503211234576"

    @staticmethod
    def docx(*parts):
        import docx
        from docx.enum.text import WD_BREAK
        x = docx.Document()
        for p in parts:
            if p is None:
                x.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
            elif isinstance(p, list):
                t = x.add_table(rows=0, cols=len(p[0]))
                for r in p:
                    for c, v in zip(t.add_row().cells, r):
                        c.text = v
            else:
                x.add_paragraph(p)
        with tempfile.TemporaryDirectory() as d:
            q = os.path.join(d, "a.docx")
            x.save(q)
            return collections.Counter(f["type_id"] for f in scan_file(q, settings.defaults())["findings"])

    def grades(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
            return [(f["type_id"], f["grade"]) for f in scan_file(p, settings.defaults())["findings"] if f["type_id"] in ("rrn", "frn")]

    def test_employee_line_is_suspect_not_dropped(self):
        for t in ("주식회사 가람테크 직원 김민수 {}", "김민수 {} ㈜가람테크 재직", "㈜가람테크 근로자 {}"):
            self.assertEqual(self.grades(t.format(h(R))), [("rrn", "suspect")], t)
            self.assertEqual(self.grades(t.format(h(F))), [("frn", "suspect")], t)

    def test_company_lists_still_dropped(self):
        for t in ("주식회사 가람테크 대표이사 김민수 {}", "㈜가람테크 {} 대표 김민수", "㈜가람테크 {} 직원 수 120명", "㈜가람테크 {} 직원 120명",
                  "주식회사 가람테크 직원 (법인등록번호 {})"):
            self.assertEqual(self.grades(t.format(h(R))) + self.grades(t.format(h(F))), [], t)

    def test_no_mark_follows_page_label(self):
        for t in ("주민등록번호\n\nNo. {}", "성명 주민등록번호\n1 No. {}", "Resident Registration No. {}"):
            self.assertEqual(self.grades(t.format(self.BAD)), [("rrn", "suspect")], t)
        self.assertEqual(self.grades(f"기능성 음료(No. {self.BAD})"), [])

    def test_example_title_and_following_table(self):
        table = [["성명", "주민등록번호"]] + [["김민수", "850321-" + BareNumberTest.OK[6:]]] * 4
        n = lambda *a: self.docx(*a)["rrn"]  # noqa: E731
        self.assertEqual(n("<작성 예시>", table), 0)
        self.assertEqual(n("<작성 예시>", "(단위: 명)", table), 0)
        self.assertEqual(n("<작성 예시>", "아래와 같이 작성합니다.", table), 0)
        self.assertEqual(n("<작성 예시>", None, table), 0, "제목 바로 뒤 표가 다음 쪽으로 넘어감")
        self.assertEqual(n("<작성 예시>", "신청 현황", table), 4)
        self.assertEqual(n("<작성 예시>", table, "신청 현황", table), 4)

    def test_example_title_does_not_cross_page_for_text(self):
        line = "신청인 김민수 주민등록번호 850321-" + BareNumberTest.OK[6:]
        self.assertEqual(self.docx("<작성 예시>", line)["rrn"], 0)
        self.assertEqual(self.docx("<작성 예시>", None, line)["rrn"], 1)

    def test_label_after_row_50_without_titles(self):
        text = ",\n" + "가나,다라\n" * 60 + "주민등록번호,\n" + self.BAD + ",\n"
        self.assertEqual(scan(text, "a.csv")["rrn"], 1)


if __name__ == "__main__":
    unittest.main()
