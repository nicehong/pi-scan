"""찾은 것을 묶고, 다음에 물을 것과 화면에 적을 글을 정하는 규칙 (pii/review.py, D-258). 합성 값만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii import review as R, scanner as SC, settings as ST                  # noqa: E402
from pii.compact import CFinding, compact_file                                # noqa: E402
from pii.detectors import TYPE_NAMES                                          # noqa: E402
from pii.extractors import pieces                                             # noqa: E402


def x(n, type_id="mobile", at="1번째 줄, 1~13번째 글자", grade="sure", masked=None, vh=None, record=0, why=("근거",), **more):
    """검출 하나. vh 가 없으면 번호마다 다른 값."""
    return CFinding(dict({"type_id": type_id, "type_name": TYPE_NAMES[type_id], "category": "C", "grade": grade, "masked": masked or f"010-****-{1000 + n}",
                          "evidence": list(why), "location": at, "column": "", "record_id": record, "start": 0, "end": 13, "sensitive_tags": [], "combo": False,
                          "risk": "보통", "vh": vh or f"{n:040x}", "fp": ""}, **more))


def view(rows):
    return R.FileView({"findings": rows})


class GroupTest(unittest.TestCase):
    def test_group_by_document_column_and_doubt(self):
        rows = [x(0, "name", "2행, 열 '성명'"), x(1, at="2행, 열 '연락처'"), x(2, "name", "3행, 열 '성명'"), x(3, at="3행, 열 '연락처'", grade="suspect"),
                x(4, "rrn", "자료/명단.csv › 2행, 열 '주민등록번호'"), x(5, "name", "자료/명단.csv › 2행, 열 '성명'")]
        v = view(rows)
        self.assertEqual([(g.type_id, g.doubt, g.where, [s for _, s in g.items]) for g in v.groups],
                         [("mobile", True, "'연락처' 열", [[3]]), ("mobile", False, "'연락처' 열", [[1]]), ("name", False, "'성명' 열", [[0], [2]]),
                          ("rrn", False, "명단.csv › '주민등록번호' 열", [[4]]), ("name", False, "명단.csv › '성명' 열", [[5]])])       # 의심 먼저, 문서 차례, 위험한 항목부터
        self.assertEqual((v.docs, v.place(2)[1]), (2, 1))

    def test_same_value_once(self):
        """같은 값은 한 번만, 몇 번 나왔는지와 함께. 가린 글자가 같아도 값이 다르면 따로 (지문으로 견줌)."""
        a = "a" * 40
        rows = [x(0, masked="김*나", vh=a), x(1, masked="김*나", vh="b" * 40), x(2, masked="김*나", vh=a, at="3번째 줄, 1~3번째 글자")]
        v = view(rows)
        d = v.rows_view(rows, opened={"0"})[0]
        self.assertEqual((d["n"], d["values"], [(i["i"], i["n"]) for i in d["items"]]), (3, 2, [(0, 2), (1, 1)]))
        self.assertEqual(d["where"], "1·3번째 줄")
        self.assertIn("외 1곳", v.card(rows, [0])["where"])

    def test_long_group_shows_unusual_ones_first(self):
        """30건이 넘으면 30건만: 꼴이 드문 것을 먼저, 나머지는 고르게. 고른 값이 없으면 그 둘레를 보여 준다."""
        rows = [x(i, at=f"{i + 2}행, 열 '연락처'") for i in range(300)]
        rows[120] = x(120, at="122행, 열 '연락처'", masked="+82-10-****-1120")
        v = view(rows)
        g = v.groups[0]
        at = v.shown(rows, g)
        self.assertEqual((len(at), at[0]), (R.CUT, 120))
        self.assertGreater(max(at[1:]) - min(at[1:]), 200)
        self.assertIn(77, v.shown(rows, g, must=[77]))
        self.assertEqual(v.shown(rows, g, 200), list(range(200)))
        self.assertEqual(len(v.shown(rows, g, 300)), 300)
        d = v.rows_view(rows, opened={"0"}, sel=[77])[0]
        self.assertEqual((d["unseen"], 77 in [i["i"] for i in d["items"]]), (300 - R.CUT, True))

    def test_near(self):
        rows = [x(0, "name", "2행, 열 '성명'", masked="김*나", record=2), x(1, at="2행, 열 '연락처'", record=2), x(2, at="3행, 열 '연락처'", record=3)]
        v = view(rows)
        self.assertEqual((v.near(rows, 1), v.near(rows, 2)), ("성명 김*나", ""))


class AskTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(R.question("account", False)[0], "계좌번호가 맞나요?")
        self.assertEqual(R.question("name", True)[0], "사람 이름이 맞나요?")
        self.assertEqual(R.question("mobile", True), ("개인이 쓰는 번호인가요?", "개인 번호예요", "기관 번호예요"))
        self.assertEqual(R.question("mobile", False)[0], "휴대전화번호가 맞나요?")
        for t in TYPE_NAMES:
            if t != "masked":
                self.assertTrue(all(R.question(t, d)[0].endswith("?") for d in (True, False)), t)

    def answered(self, rows, seqs, a="ok"):
        return [CFinding(dict(y, **({"ok": "맞음"} if a == "ok" else {"fp": "오탐"}))) if i in seqs else y for i, y in enumerate(rows)]

    def test_few_one_by_one_many_together(self):
        few = [x(i, "email", f"{i + 1}번째 줄, 1~9번째 글자", "suspect") for i in range(3)]
        v = view(few)
        self.assertEqual(v.ask(few), ("0", 0))
        rows = self.answered(few, [0])
        self.assertEqual(v.ask(rows, "0", 0), ("0", 1))                       # 답하면 같은 묶음의 다음 것
        self.assertEqual(v.ask(rows, "0", 0, skip=[1]), ("0", 2))              # 나중에 보기로 한 것은 건너뜀
        self.assertEqual(v.ask(self.answered(few, [0, 1, 2]), "0", 2), ("", None))
        self.assertEqual(v.ask(self.answered(few, [1, 2], "no"), "0", 2), ("0", 0))      # 끝까지 가면 앞에 남은 것으로
        many = [x(i, "email", f"{i + 2}행, 열 '이메일'", "suspect") for i in range(9)]
        v = view(many)
        self.assertEqual(v.ask(many), ("0", None))                            # 많으면 묶어서 묻는다
        self.assertEqual(v.ask(self.answered(many, [4]), "0", 4), ("0", 5))       # 하나씩 보기 시작했으면 이어서 하나씩

    def test_next_group(self):
        rows = [x(0, "email", "1번째 줄, 1~9번째 글자", "suspect"), x(1, "address", "2번째 줄, 1~9번째 글자", "suspect"), x(2)]
        v = view(rows)
        key, one = v.ask(self.answered(rows, [0]), v.place(0)[0].key, 0)
        self.assertEqual((v.group(key).type_id, one), ("address", 1))

    def test_card(self):
        rows = [x(0, "email", "2행, 열 '이메일'", "suspect", why=("이메일 형식", "이메일만 있음 — 다른 정보와 결합하면 개인정보"), record=2),
                x(1, "email", "3행, 열 '이메일'", "suspect", why=("이메일 형식", "표지어 '문의'"), record=3), x(2, "name", "2행, 열 '성명'", masked="김*나", record=2)]
        v = view(rows)
        one = v.card(rows, [0])
        self.assertEqual((one["one"], one["ask"], one["near"], one["row"], one["nth"], one["of"]), (True, "개인이 쓰는 이메일인가요?", "성명 김*나", "행", 1, 2))
        both = v.card(rows, [], v.place(0)[0].key)
        self.assertEqual((both["one"], both["n"], both["why"]), (False, 2, "이메일 형식 · 1건은 이메일만 있음 — 다른 정보와 결합하면 개인정보 · 1건은 표지어 '문의'"))
        self.assertEqual(v.card(rows, [0, 2])["ask"], "모두 개인정보가 맞나요?")
        self.assertEqual(v.card(rows, []), {})


class TextTest(unittest.TestCase):
    def test_contents(self):
        rows = [x(0, "rrn", sensitive_tags=["건강"]), x(1, "name"), x(2, "name", sensitive_tags=["건강", "종교"], fp="값")]
        self.assertEqual(R.tags({"sensitive": ["건강", "종교"], "findings": rows}), {"건강": 1})              # '아님'으로 답한 것은 세지 않는다
        self.assertEqual(R.contents({"name": 40, "rrn": 3, "mobile": 40}, {"건강": 1}), ([["주민등록번호", 3], ["민감정보(건강)", 1]], [["휴대전화번호", 40], ["성명", 40]]))
        self.assertEqual(R.contents({"name": 4, "mobile": 4}, {"건강": 1})[0], [["민감정보(건강)", 1], ["휴대전화번호", 4], ["성명", 4]])       # 칸이 좁아도 '그 밖에'로 숨지 않게 앞에
        self.assertEqual(R.contents({}), ([], []))
        self.assertEqual(R.contents_short({"name": 4}), "성명 4")
        self.assertEqual(R.contents_short({"rrn": 280, "mobile": 280, "address": 280, "name": 281}), "주민등록번호 280 · 그 밖에 841")
        self.assertEqual(R.answers_text(2, 0, 1), "맞음 2 · 확인 안 함 1")

    def test_short_reason(self):
        for why, want in ((["이메일 형식 (@example.kr)", "이메일만 있음 — 다른 정보와 결합하면 개인정보"], "이메일만 있음"),
                          (["검증번호 일치", "생년월일 올바름"], "검증번호 일치"), (["이동통신 번호 형식"], "번호 형식"), ([], "")):
            self.assertEqual(R.main_reason(why), want)


class UnreadTest(unittest.TestCase):
    CASES = [("암호가 걸린 문서", "암호"), ("암호가 걸린 압축 파일 (암호화 보관한 파일일 수 있음)", "암호"), ("배포용 문서(읽기 전용) — 한글에서 풀어 주세요", "암호"),
             ("Fasoo 등으로 암호화된 문서로 보임", "문서보안"), ("DRM 등으로 암호화되었거나 확장자와 내용이 다른 파일", "문서보안"), ("파일이 손상되었거나 열 수 없음", "손상"),
             ("압축 파일이 손상되었거나 열 수 없음", "손상"), ("이미지를 열 수 없음", "손상"), ("파일 크기 상한(500MB) 초과", "크기·시간"), ("압축 안의 파일이 너무 많음", "크기·시간"),
             ("압축을 여는 데 너무 오래 걸려 중단함", "크기·시간"), ("이미지 속 글자 읽기가 꺼져 있음", "설정으로 끔"), ("검사하지 않음 — 동영상 (설정에서 동영상 검사를 모두 끔)", "설정으로 끔"),
             ("글자 인식 프로그램 없음", "구성요소"), ("파일 접근 권한 없음 (다른 프로그램에서 열려 있을 수 있음)", "접근"), ("메모리가 부족해 검사하지 못함", "PC 자원"),
             ("여러 조각으로 나눈 압축(.001) — 조각째로는 열 수 없음. 압축을 푼 폴더를 검사해 주세요", "조각"), (pieces.LONE, "조각"), ("압축 안에 검사할 수 있는 파일이 없음 (건너뛴 파일 3개)", "내용 없음"),
             ("검사 중 오류 (ValueError)", "손상")]

    def test_kinds(self):
        for msg, kind in self.CASES:
            with self.subTest(msg):
                got, why, how = R.unread({"status": "cannot", "message": msg})
                self.assertEqual((got, why), (kind, msg))
                self.assertTrue(kind == "내용 없음" or how.endswith("주세요.") or "수 있습니다." in how, how)
        self.assertEqual(R.unread({"status": "clean", "message": "글자 인식 실패"})[0], "일부만 읽음")

    def test_place(self):
        base = {"total": 0, "message": ""}
        for more, want in (({"status": "clean"}, "none"), ({"status": "clean", "fp_count": 2}, "fin"), ({"status": "need_check", "partial": {"n": 1}}, "unread"),
                           ({"status": "detected", "total": 3, "partial": {"n": 1}}, "todo"), ({"status": "need_check", "total": 3}, "todo"), ({"status": "cannot"}, "unread"),
                           ({"status": "cannot", "message": "압축 안에 검사할 수 있는 파일이 없음 (건너뛴 파일 1개)"}, "empty"), ({"status": "cannot", "vault": True}, "fin"),
                           ({"status": "removed"}, "fin"), ({"status": "excepted"}, "fin"), ({"status": "clean", "end": {"what": "fix"}}, "fin")):
            self.assertEqual(R.place({**base, **more}), want, more)

    def test_archive_with_unread_files(self):
        """안의 파일을 읽지 못한 압축은 나온 것이 없어도 '읽지 못한 파일'이다. 설정에서 끈 형식과 압축 안의 동영상뿐이면 아니다 (D-259)."""
        bad, off, mov = ({"name": "보고서.docx", "reason": "문서 내용(XML)이 손상됨"}, {"name": "그림.png", "reason": "설정 › 파일 형식에서 끈 형식"},
                         {"name": "행사.mp4", "reason": "동영상 — 내용은 검사하지 않음"})
        some = {"status": "clean", "total": 0, "message": "압축 안 파일 중 1개는 검사하지 못함 — 보고서.docx: 문서 내용(XML)이 손상됨", "zip_skipped": [off, bad]}
        none = {"status": "cannot", "total": 0, "message": "압축 안에 검사할 수 있는 파일이 없음 (건너뛴 파일 2개)", "zip_skipped": [bad, bad]}
        for res, want in ((some, "unread"), (none, "unread"), ({**some, "zip_skipped": [off, mov]}, "none"), ({**none, "zip_skipped": [off]}, "empty"),
                          ({**some, "status": "detected", "total": 3}, "todo"), ({**some, "zip_skipped": []}, "none")):
            self.assertEqual(R.place(res), want, res)
        self.assertEqual(R.unread(none), ("손상", "안의 파일 2개를 하나도 읽지 못함 — 보고서.docx: 문서 내용(XML)이 손상됨 외", R._UNREAD[-1][2]))
        self.assertEqual(R.unread(some)[:2], ("일부만 읽음", some["message"]))

    def test_half_read_says_what_to_do(self):
        """일부만 검사한 파일은 까닭마다 무엇을 하면 되는지 알린다 (D-259)."""
        for p, what, how in (({"reason": "ocr_timeout", "count": 3}, "글자 인식이 3번 대답하지 않음", "정보보안 담당자"), ({"reason": "ocr_off", "count": 1}, "검사하는 중에 글자 인식을 끔", "보안 프로그램"),
                             ({"reason": "ocr_old", "version": "4.1"}, "글자 인식 도구가 오래됨 (Tesseract 4.1)", "5.0 이상"),
                             ({"reason": "video_ocr_cap", "at": "00:10:00", "cap": "600장"}, "00:10:00 이후 화면은 읽지 않음", "제한 없음")):
            got = R.half_read(p)
            self.assertTrue(what == got[0] and how in got[2], got)
        p = {"reason": "ocr_fail", "count": 12, "code": "OSError", "where": [f"{i}쪽" for i in range(1, 13)]}
        self.assertEqual(R.half_read(p), ("그림·쪽 12개를 읽지 못함", "나머지는 모두 검사했습니다. (오류 이름 OSError)",
                                          "다시 검사하거나 직접 열어 확인해 주세요. 읽지 못한 곳: " + ", ".join(f"{i}쪽" for i in range(1, 11)) + " 외 2곳"))
        self.assertEqual(R.unread({"status": "clean", "partial": p, "message": "⚠"}),
                         ("일부만 읽음", "그림·쪽 12개를 읽지 못함 — 나머지는 모두 검사했습니다. (오류 이름 OSError)", "다시 검사하거나 직접 열어 확인해 주세요. 읽지 못한 곳: 1쪽, 2쪽, 3쪽 외 9곳"))

    def test_short_reason_and_told_advice(self):
        """목록에는 짧은 까닭만 적고, 까닭 글에 들어 있던 할 일은 ‘이렇게 하면 됩니다’ 칸으로 옮긴다."""
        for msg, want, how in ((pieces.LONE, "여러 조각으로 나눈 압축의 한 조각", "압축을 푼 폴더를 검사해 주세요."),
                               ("글자 인식 프로그램 없음 (PI-Scan을 다시 설치해 주세요)", "글자 인식 프로그램 없음", "PI-Scan을 다시 설치해 주세요."),
                               ("글자 없는 PDF — 글자 인식 프로그램 없음 (PI-Scan을 다시 설치해 주세요)", "글자 없는 PDF", "PI-Scan을 다시 설치해 주세요."),
                               ("파일이 손상되었거나 열 수 없음 (BadZipFile)", "파일이 손상되었거나 열 수 없음", R._UNREAD[-1][2]),
                               ("검사하지 않음 — 동영상 (설정에서 동영상 검사를 모두 끔)", "동영상 검사를 모두 끔", "설정에서 켠 뒤 다시 읽어 주세요."),
                               ("배포용 문서(읽기 전용) — 내용이 암호화되어 있어 검사할 수 없음", "배포용 문서(읽기 전용)", "암호를 푼 파일로 저장한 뒤 다시 읽어 주세요."),
                               ("파일 크기 상한(500MB) 초과", "파일 크기 상한(500MB) 초과", "설정의 상한을 올리거나, 파일을 나눈 뒤 다시 읽어 주세요."), ("PDF 구성요소(pypdfium2)가 없음", "PDF 구성요소(pypdfium2)가 없음", "PI-Scan을 다시 설치하거나 빠진 구성요소를 설치해 주세요.")):
            got = R.unread({"status": "cannot", "message": msg})
            self.assertEqual((R.short(got[1]), got[1], got[2]), (want, msg, how))

    def test_count_of_files_not_read_inside(self):
        """압축 안에서 읽지 못한 파일은 200개까지만 적지만, 수는 모두 센 것으로 알린다."""
        bad = [{"name": f"{i}.docx", "reason": "문서 내용(XML)이 손상됨"} for i in range(200)]
        self.assertEqual(R.n_missed({"zip_skipped": bad, "message": "압축 안 파일 중 350개는 검사하지 못함 — 0.docx: 문서 내용(XML)이 손상됨 외"}), 350)
        self.assertEqual(R.n_missed({"zip_skipped": bad, "message": "압축 안에 검사할 수 있는 파일이 없음 (건너뛴 파일 1,350개)"}), 1350)
        self.assertEqual((R.n_missed({"zip_skipped": bad[:3], "message": ""}), R.n_missed({})), (3, 0))


class ScannedTest(unittest.TestCase):
    def test_real_files(self):
        """실제 검사 결과로: 묶음의 수를 더하면 모든 검출이고, 화면 글에 원래 값이 없다."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "명단.csv")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("성명,연락처,이메일\n" + "".join(f"박서연,010-2345-{1000 + i},abcd{i}@example.kr\n" for i in range(60)))
        r = SC.scan_file(p, ST.normalize({}))
        compact_file(r)
        v = R.FileView(r)
        self.assertEqual(sum(g.n for g in v.groups), len(r["findings"]))
        text = str(v.rows_view(r["findings"], opened={g.key for g in v.groups})) + str([v.card(r["findings"], [i]) for i in range(0, len(r["findings"]), 7)])
        self.assertNotRegex(text, r"010-2345-\d{4}|abcd\d+@|박서연")


if __name__ == "__main__":
    unittest.main()
