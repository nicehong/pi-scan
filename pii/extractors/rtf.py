"""RTF 문서 (D-65) — 워드패드·워드·한글이 '서식 있는 텍스트'로 저장한 파일. 새 구성요소 없음.

조절 낱말을 따라가며 글자만 뽑는다: \\par·\\line → 문단 나눔, \\'hh → 문서 코드 페이지(\\ansicpg, 한국어는 949)의 바이트,
\\uN → 유니코드 글자(뒤의 대체 글자 \\ucN 개는 건너뜀), 글꼴표·색표·스타일·그림·개체 같은 부분은 건너뛴다.
문서 정보(\\info: 만든 사람·제목 등)는 따로 레코드로 낸다. 위치: 'N번째 문단'
"""
from __future__ import annotations

import re

from .base import CannotScan, Segment, open_rb

SKIP_DEST = {"fonttbl", "colortbl", "stylesheet", "listtable", "listoverridetable", "rsidtbl", "generator", "pict", "object",
             "objdata", "themedata", "colorschememapping", "datastore", "latentstyles", "xmlnstbl", "fldinst", "filetbl",
             "revtbl", "pgdsctbl", "bkmkstart", "bkmkend",
             "shppict", "nonshppict", "blipuid", "mmathPr", "wgrffmtfilter", "passwordhash", "docvar"}
INFO_DEST = {"author": "만든 사람", "operator": "마지막 수정한 사람", "title": "제목", "subject": "주제", "company": "회사",
             "manager": "관리자", "doccomm": "설명", "keywords": "키워드"}
_TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([^\\{}\r\n]+)|[\r\n]+", re.S)
MAX_BYTES = 200 * 1024 * 1024


def _parse(raw: str):
    """→ (블록 목록, [(정보 이름, 값)]). 블록: ("p", 문단) 또는 ("table", [[칸, …], …]) — 표는 \\cell·\\row로 나눔."""
    cp = "cp1252"
    stack = []
    state = {"skip": False, "uc": 1, "info": None}
    paras, cur, infos, info_buf = [], [], [], []
    cells, rows = [], []          # 표: 지금 행의 칸, 지금 표의 행
    intbl = False
    bytes_buf = bytearray()
    pending_skip = 0
    star = False

    def flush_bytes():
        if bytes_buf:
            s = bytes(bytes_buf).decode(cp, errors="replace")
            (info_buf if state["info"] else cur).append(s)
            bytes_buf.clear()

    def emit(s):
        flush_bytes()
        (info_buf if state["info"] else cur).append(s)

    for m in _TOKEN.finditer(raw):
        word, arg, hexb, sym, brace, text = m.groups()
        if pending_skip and (hexb or text or sym):
            if text:
                n = min(pending_skip, len(text))
                pending_skip -= n
                text = text[n:]
                if not text:
                    continue
            else:
                pending_skip -= 1
                continue
        if brace == "{":
            flush_bytes()
            stack.append(dict(state))
            star = False
            continue
        if brace == "}":
            flush_bytes()
            if state["info"] and (not stack or stack[-1].get("info") != state["info"]):
                v = "".join(info_buf).strip()
                if v:
                    infos.append((INFO_DEST[state["info"]], v))
                info_buf.clear()
            state = stack.pop() if stack else {"skip": False, "uc": 1, "info": None}
            continue
        if state["skip"]:
            if word == "bin" and arg:
                pass
            continue
        if sym is not None:
            if sym == "*":
                star = True
            elif sym in "\\{}":
                emit(sym)
            elif sym == "~":
                emit(" ")
            elif sym in "-_":
                emit("-" if sym == "_" else "")
            continue
        if hexb is not None:
            bytes_buf.append(int(hexb, 16))
            continue
        if word is not None:
            if star or word in SKIP_DEST:
                state["skip"] = True
                star = False
                continue
            if word in INFO_DEST:
                flush_bytes()
                state["info"] = word
                info_buf.clear()
                continue
            if word == "info":
                continue
            if word == "ansicpg" and arg:
                cp = "cp" + arg
                try:
                    "".encode(cp)
                except LookupError:
                    cp = "cp1252"
            elif word == "uc" and arg is not None:
                state["uc"] = int(arg)
            elif word == "u" and arg is not None:
                n = int(arg)
                emit(chr(n + 65536 if n < 0 else n))
                pending_skip = state["uc"]
            elif word == "pard":
                intbl = False
            elif word == "intbl":
                intbl = True
            elif word in ("par", "line", "sect", "page") and not state["info"]:
                if intbl:                         # 칸 안의 줄 나눔
                    emit(" ")
                    continue
                flush_bytes()
                t = re.sub(r"[ \t]+", " ", "".join(cur)).strip()
                if rows:
                    paras.append(("table", rows))
                    rows = []
                if t:
                    paras.append(("p", t))
                cur = []
            elif word == "cell" and not state["info"]:
                flush_bytes()
                cells.append(re.sub(r"\s+", " ", "".join(cur)).strip())
                cur = []
            elif word == "row" and not state["info"]:
                flush_bytes()
                if cells:
                    rows.append(cells)
                cells, cur = [], []
            elif word == "tab":
                emit("\t")
            elif word in ("emdash", "endash"):
                emit("-")
            elif word in ("lquote", "rquote"):
                emit("'")
            elif word in ("ldblquote", "rdblquote"):
                emit('"')
            elif word == "bin" and arg:
                pending_skip = int(arg)
            continue
        if text:
            emit(text)
    flush_bytes()
    if cells:
        rows.append(cells)
    if rows:
        paras.append(("table", rows))
    t = re.sub(r"[ \t]+", " ", "".join(cur)).strip()
    if t:
        paras.append(("p", t))
    return paras, infos


def extract_rtf(path: str, settings: dict):
    try:
        with open_rb(path) as fh:
            data = fh.read(MAX_BYTES + 1)
    except OSError as e:
        raise CannotScan(f"파일을 열 수 없음 ({type(e).__name__})")
    if not data.lstrip().startswith(b"{\\rtf"):
        raise CannotScan("RTF 형식이 아님")
    paras, infos = _parse(data.decode("latin-1"))
    rid = 0
    for name, v in infos:
        rid += 1
        yield Segment(f"문서 정보 '{name}'", v, rid, "항목")
    from .base import build_row, norm_header
    para = tbl = 0
    for kind, val in paras:
        if kind == "p":
            para += 1
            rid += 1
            yield Segment(f"{para}번째 문단", val, rid, "문단")
            continue
        tbl += 1                                  # 표: 첫 행을 열 제목으로 (워드 표와 같은 위치 표기)
        headers = [norm_header(v) for v in val[0]]
        for r, row in enumerate(val, 1):
            if not any(c for c in row):
                continue
            sufs = [f"표 {tbl}의 {r}행 {i + 1}열" for i in range(len(row))]
            hdrs = [""] * len(row) if r == 1 else [headers[i] if i < len(headers) else "" for i in range(len(row))]
            text, offs = build_row(row, sufs, hdrs)
            rid += 1
            yield Segment("", text, rid, "행", cells=offs)
