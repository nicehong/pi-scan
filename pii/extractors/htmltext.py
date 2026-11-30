"""HTML 추출기 — 화면에 보이는 글자만 줄 단위로 꺼낸다 (D-36).

전에는 HTML 소스를 그대로 줄 단위로 검사해 다음 문제가 있었다 (PI-SCAN 0.3.0 버그 리포트, 보도자료 HTML):
  - 스크립트 주석 속 개발자 이메일을 '확실'로 검출(오탐)
  - 본문 전체가 소스 한 줄이라 이미지 base64 데이터 속 'dNa' 를 유전정보 키워드로 판단(민감정보 오탐)
  - 숫자 사이에 끼인 간격 태그 때문에 번호가 끊김, 위치가 '1969번째 줄 80552번째 글자'처럼 표시됨
이제 script·style·주석·head 는 빼고, 블록 요소(div·p·li·td·br 등)마다 한 줄로 나눈다.
pdf2htmlEX 로 PDF 를 바꾼 문서는 쪽(div.pf)을 세어 'N쪽 M번째 줄'로 위치를 표시한다.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

from .base import Segment, open_text

SKIP = {"script", "style", "noscript", "template", "head", "svg", "object", "iframe"}
BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article",
         "header", "footer", "ul", "ol", "dl", "dt", "dd", "blockquote", "pre", "hr", "form", "nav", "aside", "main",
         "caption", "figcaption", "address", "body", "title", "option", "label", "fieldset", "legend", "summary"}
_WS = re.compile(r"\s+")


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[tuple[int, str]] = []   # (쪽, 글자)
        self.buf: list[str] = []
        self.skip = 0
        self.page = 0
        self.title: list[str] = []
        self.in_title = False

    def _flush(self):
        t = _WS.sub(" ", "".join(self.buf)).strip()
        if t:
            self.lines.append((self.page, t))
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
            return
        if tag == "body":
            self.skip = 0                        # </head> 가 빠진 문서에서도 본문은 읽는다
        if tag in SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag in BLOCK:
            self._flush()
        a = dict(attrs)
        if tag == "div" and re.search(r"(^|\s)pf(\s|$)", a.get("class") or ""):
            self.page += 1                       # pdf2htmlEX 쪽 시작
        if tag in ("img", "area", "input"):
            for k in ("alt", "title"):
                v = (a.get(k) or "").strip()
                if v:
                    self._flush()
                    self.lines.append((self.page, v))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in SKIP and self.skip:
            self.skip -= 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
            return
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if not self.skip and tag in BLOCK:
            self._flush()

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.skip:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush()


def extract_html(path: str, settings: dict):
    fh, _ = open_text(path, settings.get("csv", {}).get("encoding", "auto"))
    with fh:
        text = fh.read()
    p = _Parser()
    p.feed(text)
    p.close()
    rid = 0
    title = _WS.sub(" ", "".join(p.title)).strip()
    if title:
        rid += 1
        yield Segment("문서 제목", title, rid, "줄")
    paged = p.page > 0
    counters: dict[int, int] = {}
    for page, line in p.lines:
        counters[page] = counters.get(page, 0) + 1
        rid += 1
        label = f"{page}쪽 {counters[page]}번째 줄" if paged and page else f"본문 {counters[page]}번째 줄"
        yield Segment(label, line, rid, "줄", char_pos=False)
