"""대략적인 쪽 계산 (D-55) — 저장 당시 쪽 정보가 없는 워드·한글 문서에 '약 N쪽'을 붙인다.

글자 양으로 줄 수를 세고, 한 쪽에 들어가는 줄 수를 채우면 다음 쪽으로 넘긴다. 직접 넣은 쪽 나누기가 있으면
그 자리에서 쪽을 넘겨 오차를 바로잡는다. 문서를 그리지 않으므로 매우 빠르다(문단당 수 마이크로초).
쪽 크기·글꼴·여백을 읽지 않고 형식별 기본값(A4·10pt)을 쓰므로 실제와 1~2쪽 다를 수 있다 → 표기에 '약'.
기본값은 합성 문서를 LibreOffice로 그린 쪽 번호와 비교해 정했다(docs/DECISIONS.md D-55).
"""
from __future__ import annotations

import math

# (한 줄 글자 수(한글 기준), 한 쪽 줄 수, 문단 뒤 띄움(줄), 표 행 띄움(줄))
PROFILES = {
    # 워드: 10pt·줄간격 1.08·문단 뒤 8pt·A4·여백 25.4mm 합성 문서를 LibreOffice로 그린 쪽과 맞춰 정함 (D-55).
    # 확인용 문서 3종(표지 68개): 정확 79%, ±1쪽 100%. tools/calibrate_pages.py(6종, 표지 138개): 정확 71%, ±1쪽 99%.
    # 처음 어림값(43, 47)은 정확 6% 였음.
    "word": (56.0, 50.0, 0.5, 0.35),
    # 한글 기본(함초롬바탕 10pt, 줄간격 160%, A4, 여백 왼·오 30mm, 위 20+머리말 15, 아래 15+꼬리말 15)에서 계산한 값.
    # 한글로 그린 문서와는 비교하지 못함(이 환경에 한글 없음). 한글로 저장한 문서는 줄 배치 정보로 정확한 쪽을 쓰므로
    # 이 값은 다른 프로그램으로 만든 hwp·hwpx에만 쓰인다.
    "hwp": (42.0, 41.0, 0.0, 0.35),
}


def text_width(t: str) -> float:
    """한글·기호 밖 넓은 글자 = 1, 영문·숫자·기호 = 0.55 (고정폭이 아닌 글꼴의 평균 폭 비율)."""
    w = 0.0
    for ch in t:
        if ch < "\u3130":
            w += 0.55
        else:
            w += 1.0 if ("\uac00" <= ch <= "\ud7a3" or "\u3130" <= ch <= "\u318f"
                         or "\u4e00" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff") else 0.55
    return w


class PageEstimator:
    def __init__(self, profile: str = "word"):
        self.cpl, self.lpp, self.gap, self.row_gap = PROFILES[profile]
        self.page = 1
        self.used = 0.0           # 이번 쪽에서 쓴 줄 수

    def _advance(self, lines: float):
        self.used += lines
        while self.used > self.lpp:
            self.used -= self.lpp
            self.page += 1

    def paragraph(self, text: str) -> list:
        """문단 하나 → [(글자 위치, 쪽)]. 문단이 쪽을 넘기면 넘어가는 글자 위치에 표시를 더한다."""
        marks = [(0, self.page)]
        if self.used + 1 > self.lpp:          # 남은 줄이 없으면 다음 쪽에서 시작
            self.page += 1
            self.used = 0.0
            marks = [(0, self.page)]
        per_line = self.cpl
        lpp = self.lpp
        line_w, n_lines = 0.0, 0
        for i, ch in enumerate(text):
            if ch < "\u3130":
                cw = 0.55
            else:
                cw = 1.0 if ("\uac00" <= ch <= "\ud7a3" or "\u3130" <= ch <= "\u318f"
                             or "\u4e00" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff") else 0.55
            if line_w + cw > per_line:
                n_lines += 1
                line_w = 0.0
                if self.used + n_lines >= lpp:           # 이 줄부터 다음 쪽
                    self.page += 1
                    self.used = -n_lines                 # 아래에서 n_lines를 더하면 0부터
                    marks.append((i, self.page))
            line_w += cw
        n_lines += 1
        self._advance(n_lines + self.gap)
        return marks

    def table_row(self, cells: list) -> list:
        """표 한 행 → [(0, 쪽)]. 행 높이는 가장 긴 칸의 줄 수."""
        n = max(1, len(cells))
        per = max(4.0, self.cpl / n - 1)
        lines = max([1] + [math.ceil(text_width(c) / per) or 1 for c in cells])
        if self.used + lines > self.lpp:
            self.page += 1
            self.used = 0.0
        marks = [(0, self.page)]
        self._advance(lines + self.row_gap)
        return marks

    def empty(self):
        """빈 문단 한 줄."""
        self._advance(1 + self.gap)

    def page_break(self):
        """직접 넣은 쪽 나누기."""
        if self.used > 0:
            self.page += 1
            self.used = 0.0
