"""열 제목에 '비밀번호'가 들어 있을 때 설명 문장을 비밀번호로 잡지 않는지 (D-129, 합성 자료)"""
import unittest

from pii.detectors import header_cells


def run(header, value):
    text = value
    return [r[0] for r in header_cells(text, [(0, len(text), header)])]


class PasswordHeader(unittest.TestCase):
    def test_description_sentences_not_password(self):
        # 기능 설명서 표처럼 문장이 들어 있는 칸 — 비밀번호가 아님
        sentences = [
            "메일 주소를 넣고 인증 단추를 누른 뒤 받은 인증 숫자를 넣습니다.",
            "인증 후, 누르면 비밀번호 변경 화면으로 넘어갑니다.",
            "저장 단추를 누르면 확인 창이 뜹니다.",
            "아이디와 비밀번호를 확인한 뒤 들어갑니다. 끝나면 첫 화면으로 갑니다.",
            "처음 쓰는 사람은 연결된 누리집에서 가입합니다.",
        ]
        for hdr in ("비밀번호", "비밀번호 찾기", "비밀번호 수정 화면", "Password"):
            for s in sentences:
                self.assertEqual(run(hdr, s), [], (hdr, s))

    def test_password_value_still_found(self):
        for hdr in ("비밀번호", "초기 비밀번호", "PW", "Password", "pwd"):
            self.assertEqual(run(hdr, "Qw!9zx72k"), ["password"], hdr)
            self.assertEqual(run(hdr, "tmp4821"), ["password"], hdr)

    def test_not_password_column_headers(self):
        # 설명·방법·정책 열은 값이 비밀번호처럼 생겨도 비밀번호 열이 아님
        for hdr in ("비밀번호 찾기", "비밀번호 변경 방법", "비밀번호 정책", "비밀번호 재설정 절차",
                    "비밀번호 설정 여부", "비밀번호 변경 주기", "비밀번호 안내"):
            self.assertEqual(run(hdr, "Qw!9zx72k"), [], hdr)

    def test_plain_korean_words_not_password(self):
        for v in ("해당없음", "미설정", "변경필요", "없음없음"):
            self.assertEqual(run("비밀번호", v), [], v)

    def test_masked_and_short(self):
        self.assertEqual(run("비밀번호", "****"), [])
        self.assertEqual(run("비밀번호", "abc"), [])
        self.assertEqual(run("비밀번호", "a" * 65), [])


if __name__ == "__main__":
    unittest.main()
