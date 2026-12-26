"""한 장 요약 보고서용 작은 PDF 그리기 (D-62) — 새 구성요소 없이 이미 쓰는 pypdfium2(PDFium)로 만든다.

- 한글 글꼴: 이 PC의 TrueType 글꼴(Windows 맑은 고딕, 없으면 나눔고딕 등)을 찾아 넣는다.
- 글꼴 줄이기: 보고서에 쓴 글자의 모양만 남기고 나머지 글자 모양은 비운다(글자 번호·글자표는 그대로 →
  PDFium이 만드는 글자 폭·복사용 글자표가 바뀌지 않음). 맑은 고딕 전체(수 MB)를 넣지 않아 PDF가 작다.
- 글꼴의 포함 허용 표시(OS/2 fsType)를 지킨다: '포함 금지(Restricted)'·'비트맵만' 글꼴은 쓰지 않고,
  '줄이기 금지' 글꼴은 줄이지 않고 통째로 넣는다.
"""
from __future__ import annotations

import ctypes
import glob
import os
import struct

KEEP_TABLES = (b"cmap", b"head", b"hhea", b"hmtx", b"maxp", b"name", b"OS/2", b"post", b"glyf", b"loca",
               b"cvt ", b"fpgm", b"prep", b"gasp")


class FontError(Exception):
    pass


# ------------------------------------------------------------------ TrueType 읽기·줄이기
class TrueType:
    def __init__(self, data: bytes, path: str = ""):
        self.data, self.path = data, path
        if data[:4] not in (b"\x00\x01\x00\x00", b"true"):
            raise FontError("TrueType(glyf) 글꼴이 아님")
        n = struct.unpack(">H", data[4:6])[0]
        self.tables = {}
        for i in range(n):
            tag, _, off, ln = struct.unpack(">4sIII", data[12 + 16 * i: 28 + 16 * i])
            self.tables[tag] = (off, ln)
        for need in (b"cmap", b"head", b"hhea", b"hmtx", b"maxp", b"glyf", b"loca"):
            if need not in self.tables:
                raise FontError(f"글꼴에 {need.decode()} 표가 없음")
        head = self.t(b"head")
        self.upem = struct.unpack(">H", head[18:20])[0]
        self.long_loca = struct.unpack(">h", head[50:52])[0] == 1
        self.num_glyphs = struct.unpack(">H", self.t(b"maxp")[4:6])[0]
        self.num_hm = struct.unpack(">H", self.t(b"hhea")[34:36])[0]
        os2 = self.t(b"OS/2") if b"OS/2" in self.tables else b""
        self.fs_type = struct.unpack(">H", os2[8:10])[0] if len(os2) >= 10 else 0
        self.cmap = self._read_cmap()
        self._hmtx = self.t(b"hmtx")

    def t(self, tag: bytes) -> bytes:
        off, ln = self.tables[tag]
        return self.data[off: off + ln]

    # 포함 허용 (OpenType OS/2 fsType)
    @property
    def embeddable(self) -> bool:
        return not (self.fs_type & 0x000F == 0x0002 or self.fs_type & 0x0200)

    @property
    def subsettable(self) -> bool:
        return not self.fs_type & 0x0100

    def _read_cmap(self) -> dict:
        cm = self.t(b"cmap")
        n = struct.unpack(">H", cm[2:4])[0]
        subs = {}
        for i in range(n):
            pid, eid, off = struct.unpack(">HHI", cm[4 + 8 * i: 12 + 8 * i])
            subs[(pid, eid)] = off
        out: dict = {}
        if (3, 10) in subs and struct.unpack(">H", cm[subs[(3, 10)]: subs[(3, 10)] + 2])[0] == 12:
            o = subs[(3, 10)]
            ng = struct.unpack(">I", cm[o + 12: o + 16])[0]
            for k in range(ng):
                a, b, g = struct.unpack(">III", cm[o + 16 + 12 * k: o + 28 + 12 * k])
                for c in range(a, b + 1):
                    out[c] = g + c - a
            return out
        o = subs.get((3, 1), subs.get((0, 3)))
        if o is None or struct.unpack(">H", cm[o: o + 2])[0] != 4:
            raise FontError("유니코드 글자표(cmap 형식 4·12)가 없음")
        seg2 = struct.unpack(">H", cm[o + 6: o + 8])[0]
        ends = struct.unpack(f">{seg2 // 2}H", cm[o + 14: o + 14 + seg2])
        starts = struct.unpack(f">{seg2 // 2}H", cm[o + 16 + seg2: o + 16 + 2 * seg2])
        deltas = struct.unpack(f">{seg2 // 2}h", cm[o + 16 + 2 * seg2: o + 16 + 3 * seg2])
        ro_pos = o + 16 + 3 * seg2
        ranges = struct.unpack(f">{seg2 // 2}H", cm[ro_pos: ro_pos + seg2])
        for i, (s, e, d, r) in enumerate(zip(starts, ends, deltas, ranges)):
            if s == 0xFFFF:
                continue
            for c in range(s, e + 1):
                if r == 0:
                    g = (c + d) & 0xFFFF
                else:
                    p = ro_pos + 2 * i + r + 2 * (c - s)
                    g = struct.unpack(">H", cm[p: p + 2])[0]
                    g = (g + d) & 0xFFFF if g else 0
                if g:
                    out[c] = g
        return out

    def has(self, ch: str) -> bool:
        return ord(ch) in self.cmap

    def advance(self, ch: str) -> float:
        """글자 폭(em 비율)."""
        g = self.cmap.get(ord(ch), 0)
        i = min(g, self.num_hm - 1)
        return struct.unpack(">H", self._hmtx[4 * i: 4 * i + 2])[0] / self.upem

    def width(self, s: str, size: float) -> float:
        return sum(self.advance(c) for c in s) * size

    def _loca(self):
        loca = self.t(b"loca")
        if self.long_loca:
            return struct.unpack(f">{self.num_glyphs + 1}I", loca[: 4 * (self.num_glyphs + 1)])
        return [x * 2 for x in struct.unpack(f">{self.num_glyphs + 1}H", loca[: 2 * (self.num_glyphs + 1)])]

    def subset(self, chars) -> bytes:
        """쓴 글자의 모양(+ 합성 글자가 가리키는 부품, 0번 '없는 글자')만 남긴 글꼴. 글자 번호는 그대로 둔다."""
        if not self.subsettable:
            return self.data
        loca, glyf = self._loca(), self.t(b"glyf")
        keep = {0} | {self.cmap[ord(c)] for c in chars if ord(c) in self.cmap}
        todo = list(keep)
        while todo:                                  # 합성 글자의 부품
            g = todo.pop()
            a, b = loca[g], loca[g + 1]
            if b - a < 10 or struct.unpack(">h", glyf[a: a + 2])[0] >= 0:
                continue
            p = a + 10
            while True:
                flags, comp = struct.unpack(">HH", glyf[p: p + 4])
                if comp not in keep:
                    keep.add(comp)
                    todo.append(comp)
                p += 4 + (4 if flags & 0x1 else 2)
                p += 2 if flags & 0x8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0
                if not flags & 0x20:
                    break
        new_glyf, new_loca = bytearray(), []
        for g in range(self.num_glyphs):
            new_loca.append(len(new_glyf))
            if g in keep:
                new_glyf += glyf[loca[g]: loca[g + 1]]
                new_glyf += b"\0" * (-len(new_glyf) % 4)
        new_loca.append(len(new_glyf))
        head = bytearray(self.t(b"head"))
        head[8:12] = b"\0\0\0\0"                      # checkSumAdjustment
        head[50:52] = struct.pack(">h", 1)           # 긴 loca
        tables = {tag: self.t(tag) for tag in KEEP_TABLES if tag in self.tables}
        tables[b"head"], tables[b"glyf"] = bytes(head), bytes(new_glyf)
        tables[b"loca"] = struct.pack(f">{len(new_loca)}I", *new_loca)
        return _build_sfnt(tables)


def _checksum(b: bytes) -> int:
    b = b + b"\0" * (-len(b) % 4)
    return sum(struct.unpack(f">{len(b) // 4}I", b)) & 0xFFFFFFFF


def _build_sfnt(tables: dict) -> bytes:
    tags = sorted(tables)
    n = len(tags)
    es = max(i for i in range(16) if 2 ** i <= n)
    out = bytearray(struct.pack(">IHHHH", 0x00010000, n, 16 * 2 ** es, es, 16 * n - 16 * 2 ** es))
    off = 12 + 16 * n
    body = bytearray()
    for tag in tags:
        d = tables[tag]
        out += struct.pack(">4sIII", tag, _checksum(d), off + len(body), len(d))
        body += d + b"\0" * (-len(d) % 4)
    out += body
    head_pos = out.find(b"head", 12, 12 + 16 * n)
    if head_pos >= 0:
        hoff = struct.unpack(">I", out[head_pos + 8: head_pos + 12])[0]
        adj = (0xB1B0AFBA - _checksum(bytes(out))) & 0xFFFFFFFF
        out[hoff + 8: hoff + 12] = struct.pack(">I", adj)
    return bytes(out)


# ------------------------------------------------------------------ 글꼴 찾기
def _candidates(bold: bool):
    win = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    names = (["malgunbd.ttf", "NanumGothicBold.ttf", "NanumBarunGothicBold.ttf"] if bold else
             ["malgun.ttf", "NanumGothic.ttf", "NanumBarunGothic.ttf"])
    dirs = [win, os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"),
            "/usr/share/fonts/truetype/nanum", os.path.expanduser("~/.fonts"), os.path.expanduser("~/.local/share/fonts"),
            "/Library/Fonts", "/System/Library/Fonts/Supplemental"]
    for d in dirs:
        for n in names:
            yield os.path.join(d, n)
    # 그 밖의 한글 TrueType 글꼴 (리눅스 등)
    for pat in ("/usr/share/fonts/**/*Gothic*.ttf", "/usr/share/fonts/**/*KR*.ttf", "/usr/share/fonts/**/*Nanum*.ttf"):
        yield from sorted(glob.glob(pat, recursive=True))


def find_font(bold: bool = False) -> TrueType:
    tried = []
    for p in _candidates(bold):
        if not os.path.isfile(p) or p in tried:
            continue
        tried.append(p)
        try:
            with open(p, "rb") as fh:
                f = TrueType(fh.read(), p)
        except (OSError, FontError, struct.error):
            continue
        if f.embeddable and f.has("가") and f.has("힣"):
            return f
    if bold:
        return find_font(False)
    raise FontError("PDF에 넣을 한글 글꼴(맑은 고딕·나눔고딕 등 TrueType)을 찾지 못했습니다")


# ------------------------------------------------------------------ PDF 그리기
class Canvas:
    """A4 세로 한 쪽. 좌표는 위에서부터(mm가 아닌 pt, 원점 왼쪽 위)로 받아 PDF 좌표로 바꾼다."""
    W, H = 595.28, 841.89

    def __init__(self):
        self.reg = find_font(False)
        self.bold = find_font(True)
        self.ops = []                 # 나중에 한꺼번에 그림(글꼴을 쓴 글자만으로 줄이기 위해)
        self.chars = {id(self.reg): set(), id(self.bold): set()}

    def font(self, bold):
        return self.bold if bold else self.reg

    def width(self, s, size, bold=False):
        return self.font(bold).width(s, size)

    def text(self, x, y, s, size=10, bold=False, color=(33, 37, 41)):
        f = self.font(bold)
        s = "".join(c if f.has(c) or c in "\n\r" else "?" for c in s)
        self.chars[id(f)].update(s)
        self.ops.append(("text", x, y, s, size, f, color))

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.6):
        self.ops.append(("rect", x, y, w, h, fill, stroke, lw))

    def line(self, x1, y1, x2, y2, color=(206, 212, 218), lw=0.6):
        self.ops.append(("line", x1, y1, x2, y2, color, lw))

    def wrap(self, s, max_w, size, bold=False) -> list:
        """글자 단위로 줄 나누기(한글 문서처럼). 띄어쓰기 자리에서 나눌 수 있으면 그곳에서."""
        lines, cur = [], ""
        for ch in s:
            if self.width(cur + ch, size, bold) <= max_w:
                cur += ch
                continue
            sp = cur.rfind(" ")
            if sp > len(cur) * 0.6:
                lines.append(cur[:sp])
                cur = cur[sp + 1:] + ch
            else:
                lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
        return lines

    def ellipsis(self, s, max_w, size, bold=False, middle=False) -> str:
        """칸보다 길면 뒤를 줄인다. middle 이면 가운데를 줄여 끝(판 번호·날짜·확장자)을 남긴다."""
        if self.width(s, size, bold) <= max_w:
            return s
        n = 0
        while middle and self.width(s[-n - 1:], size, bold) <= max_w * 0.45:
            n += 1
        end = s[len(s) - n:].lstrip()
        s = s[:len(s) - n]
        while s and self.width(s + "…" + end, size, bold) > max_w:
            s = s[:-1]
        return s + "…" + end

    def save(self, path: str):
        import pypdfium2 as pdfium
        import pypdfium2.raw as R
        from .pdfium_lock import PDFIUM_LOCK
        with PDFIUM_LOCK:                      # 검사 중 PDF 읽기와 겹치지 않게 (D-75)
            self._save(path, pdfium, R)

    def _save(self, path, pdfium, R):
        pdf = pdfium.PdfDocument.new()
        keep = []                     # PDFium이 저장할 때까지 쓰는 메모리
        try:
            page = pdf.new_page(self.W, self.H)
            handles = {}
            for f in {id(self.reg): self.reg, id(self.bold): self.bold}.values():
                data = f.subset(self.chars[id(f)] | set("?…"))
                buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
                keep.append(buf)
                h = R.FPDFText_LoadFont(pdf.raw, buf, len(data), R.FPDF_FONT_TRUETYPE, 1)
                if not h:
                    raise FontError(f"글꼴을 PDF에 넣지 못했습니다 ({os.path.basename(f.path)})")
                handles[id(f)] = h
            H = self.H
            for op in self.ops:
                if op[0] == "text":
                    _, x, y, s, size, f, color = op
                    o = R.FPDFPageObj_CreateTextObj(pdf.raw, handles[id(f)], size)
                    b = ctypes.create_string_buffer((s + "\0").encode("utf-16-le"))
                    keep.append(b)
                    R.FPDFText_SetText(o, ctypes.cast(b, R.FPDF_WIDESTRING))
                    R.FPDFPageObj_SetFillColor(o, *color, 255)
                    R.FPDFPageObj_Transform(o, 1, 0, 0, 1, x, H - y - size * 0.82)
                    R.FPDFPage_InsertObject(page.raw, o)
                elif op[0] == "rect":
                    _, x, y, w, h, fill, stroke, lw = op
                    o = R.FPDFPageObj_CreateNewRect(x, H - y - h, w, h)
                    if fill:
                        R.FPDFPageObj_SetFillColor(o, *fill, 255)
                    if stroke:
                        R.FPDFPageObj_SetStrokeColor(o, *stroke, 255)
                        R.FPDFPageObj_SetStrokeWidth(o, lw)
                    R.FPDFPath_SetDrawMode(o, R.FPDF_FILLMODE_WINDING if fill else R.FPDF_FILLMODE_NONE, bool(stroke))
                    R.FPDFPage_InsertObject(page.raw, o)
                else:
                    _, x1, y1, x2, y2, color, lw = op
                    o = R.FPDFPageObj_CreateNewPath(x1, H - y1)
                    R.FPDFPath_LineTo(o, x2, H - y2)
                    R.FPDFPageObj_SetStrokeColor(o, *color, 255)
                    R.FPDFPageObj_SetStrokeWidth(o, lw)
                    R.FPDFPath_SetDrawMode(o, R.FPDF_FILLMODE_NONE, True)
                    R.FPDFPage_InsertObject(page.raw, o)
            R.FPDFPage_GenerateContent(page.raw)
            pdf.save(path)
        finally:
            pdf.close()
