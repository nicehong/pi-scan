"""PDF(pypdfium2)·한글 HWP(olefile)·이미지(Tesseract OCR) 추출기."""
from __future__ import annotations

import io
import logging
import os
import threading
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
import zlib

from .base import CannotScan, MemPath, OcrFail, OcrOff, OcrTimeout, Segment, context_only, note_unread, resume_marker, source

log = logging.getLogger("pi-scan")

OCR_TIMEOUT = 120          # 글자 인식 한 번의 시간 제한(초) — 넘으면 그 프로그램을 끝내고 '응답 없음' (D-119 B1)
OCR_SEC_PER_MP = 2.0       # 큰 이미지는 100만 화소당 2초까지 기다림 (잔무늬 많은 사진 측정 약 0.33초/100만 화소의 6배, D-121)
OCR_TIMEOUT_LIMIT = 3      # 한 파일에서 이만큼 응답 없으면 그 파일의 나머지 글자 인식은 바로 건너뜀
OCR_OFF_KEY = "__noocr__"  # 작업자 공유 사전: 사용자가 검사 중 글자 인식을 끔 (D-121)


def ocr_timeout_for(img, settings: dict) -> float:
    """이 이미지의 글자 인식 시간 제한(초): 기본 2분, 큰 이미지는 화소 수에 맞춰 늘림 (D-121 — 정상 인식을 끊지 않게)."""
    base = float(settings.get("ocr_timeout", OCR_TIMEOUT))
    return max(base, img.width * img.height / 1e6 * OCR_SEC_PER_MP)


def ocr_switched_off(settings: dict) -> bool:
    """검사 중 사용자가 [글자 인식 끄고 계속]을 골랐는지 — 같은 프로세스는 함수, 작업자는 공유 사전으로 (D-121)."""
    fn = settings.get("_ocr_off_fn")
    if fn is not None:
        try:
            return bool(fn())
        except Exception:
            return False
    pb = settings.get("_progress_box")
    if pb:
        try:
            return bool(pb[0].get(OCR_OFF_KEY))
        except Exception:
            return False
    return False

OCR_NOTE = "이미지 글자 인식(OCR) 결과"
OCR_FIX_NOTE = "글자 인식 보정"

# 글자 인식이 전화번호를 잘못 읽는 흔한 경우 (D-153, BMT 시료 3판 미탐 3건): 줄 길이를 바꾸지 않고 고친다(위치 정보 유지)
# ① 지역·휴대전화 번호 첫 자리 0 을 6·8·O 로 읽음 — 고친 결과가 실제 번호대(02, 031~033, 041~044, 051~055, 061~064, 070, 010)일 때만
# ② 번호 묶음 안에 빈칸 하나가 끼어듦 — 빈칸을 번호 끝으로 옮겨 붙인다 ('1 559' → '1559 ')
_AREA = r"(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]|70|1[0O])"
_FIX_LEAD = re.compile(r"(?<![0-9A-Za-z])[68O](?=" + _AREA + r"[-.)][ ]?\d{3,4}[-.][ ]?\d{4}(?!\d))")
_FIX_SPACE = re.compile(r"(?<![0-9])(0\d{1,2}[-.)])(\d{1,4}) (\d{1,4})([-.])(\d{4})(?!\d)|(?<![0-9])(0\d{1,2}[-.)]\d{3,4}[-.])(\d{1,3}) (\d{1,3})(?![\d])")


# 검출 시작 위치가 괄호 등 앞 글자에 잡힐 수 있어 고친 자리 구간은 두 글자 앞부터 잡는다
class OcrLine(str):
    """글자 인식 한 줄 — fixes: [(시작, 끝, 근거)] 고친 자리 (D-153)"""
    fixes: list = []


def ocr_fix(line: str) -> "OcrLine":
    out = list(line)
    fixes = []
    for m in _FIX_LEAD.finditer(line):
        out[m.start()] = "0"
        if line[m.start() + 1:m.start() + 3] in ("1O",):
            out[m.start() + 2] = "0"
        fixes.append((max(0, m.start() - 2), m.start() + 13, f"{OCR_FIX_NOTE}(첫 자리 '{line[m.start()]}'→'0')"))
    t = "".join(out)
    for m in _FIX_SPACE.finditer(t):
        if m.group(1) is not None:
            a, b = m.group(2), m.group(3)
            if not 3 <= len(a) + len(b) <= 4:
                continue
            st, en = m.start(2), m.end(5)
            out[st:en] = list(a + b + m.group(4) + m.group(5) + " ")      # 빈칸은 번호 전체 끝으로
            fixes.append((max(0, m.start() - 2), en, f"{OCR_FIX_NOTE}(번호 안 빈칸)"))
            continue
        else:
            a, b = m.group(7), m.group(8)
            if len(a) + len(b) != 4:
                continue
            st, en = m.start(7), m.end(8)
        out[st:en] = list(a + b + " ")
        fixes.append((max(0, m.start() - 2), en, f"{OCR_FIX_NOTE}(번호 안 빈칸)"))
    t = "".join(out)
    # ④ 여권번호 앞 'M' 이 『/·)/·)ㅅ/ 로, 가운데 영문 E·J 가 ㄷ·) 로 뭉개진 경우 (D-166, BMT 5판 스캔 PDF) — 길이 유지
    for m in _PASS_GARBLE.finditer(t):
        g, body = m.group(1), m.group(2)
        body2 = body[:3] + {"ㄷ": "E", ")": "J"}.get(body[3], body[3]) + body[4:] if len(body) == 8 and not body.isdigit() else body
        t = t[:m.start(1)] + " " * (len(g) - 1) + "M" + body2 + t[m.end(2):]
        fixes.append((max(0, m.start(1) - 2), m.end(2), f"{OCR_FIX_NOTE}(여권 종류 기호 'M')"))
    for m in _PASS_INNER.finditer(t):
        t = t[:m.start(1)] + {"ㄷ": "E", ")": "J"}[m.group(1)] + t[m.end(1):]
        fixes.append((max(0, m.start() - 2), m.end(), f"{OCR_FIX_NOTE}(여권 가운데 영문)"))
    out = list(t)
    # ③ 숫자 10개 이상인 덩어리 안에 끼어든 빈칸·한글 자모 (D-166, BMT 5판 남은 놓침 — '3712-1 28887-59604', '01 0-9626-…',
    # '3ㅋ712-…', '457002881331 7370'): 원래 줄에서 번호를 못 찾고, 끼어든 글자를 덩어리 끝으로 옮긴 줄에서는 검증식까지 맞는
    # 번호가 덩어리 전체를 덮을 때만 쓴다(서로 다른 번호를 잇는 일을 막음). 길이는 그대로.
    for m in list(_NUM_RUN.finditer(t)):
        run = m.group(0)
        if " " not in run and not _JAMO.search(run):
            continue
        det = _num_detector()
        if any(f.start < m.end() and m.start() < f.end and f.type_id in _NUM_TYPES for f in det.scan(t)):
            continue
        toks = [(x.start() + m.start(), x.end() + m.start()) for x in re.finditer(r"\S+", run)]
        best = None
        for i in range(len(toks)):
            for j in range(min(len(toks) - 1, i + 3), i - 1, -1):   # 지우는 글자가 3개까지라 조각 4개 범위만 (D-167 — 긴 숫자 줄에서 시간 폭증)
                st, en = toks[i][0], toks[j][1]
                seg = t[st:en]
                kept = "".join(c for c in seg if c.isdigit() or c == "-")
                removed = len(seg) - len(kept)
                nd = sum(c.isdigit() for c in kept)
                if not removed or removed > 3 or not 10 <= nd <= 19:
                    continue
                cand = t[:st] + kept + " " * removed + t[en:]
                if any(f.type_id in _NUM_TYPES and f.start <= st + 1 and f.end >= st + len(kept) for f in det.scan(cand)):
                    if best is None or (len(kept), removed) < (len(best[2]), best[3]):
                        best = (st, en, kept, removed)     # 가장 짧은 범위 — 옆 칸 숫자까지 이어 붙이지 않게
        if not best:
            continue
        st, en, kept, _ = best
        t = t[:st] + kept + " " * (en - st - len(kept)) + t[en:]
        out = list(t)
        fixes.append((max(0, st - 2), st + len(kept), f"{OCR_FIX_NOTE}(번호 안 빈칸·자모)"))
    r = OcrLine("".join(out))
    r.fixes = fixes
    return r


_PASS_GARBLE = re.compile(r"(?<![0-9A-Za-z])(『/|\)ㅅ/|\)/)(\d{8}|\d{3}[A-Zㄷ)]\d{4})(?![0-9A-Za-z])")
_PASS_INNER = re.compile(r"(?<![0-9A-Za-z])M\d{3}([ㄷ)])\d{4}(?![0-9A-Za-z])")
_NUM_RUN = re.compile(r"(?<![0-9A-Za-z])[0-9](?:[0-9-]| (?=[0-9])|[ㄱ-ㅎㅏ-ㅣ](?=[0-9]))+[0-9](?![0-9])")
_JAMO = re.compile(r"[ㄱ-ㅎㅏ-ㅣ]")
_NUM_TYPES = frozenset(("card", "mobile", "tel", "rrn", "frn", "driver", "account", "passport"))
_NUM_DET = []


def _num_detector():
    if not _NUM_DET:
        from ..detectors import Detector
        _NUM_DET.append(Detector())
    return _NUM_DET[0]


# 글자 인식에서 값이 뭉개진 부분만 다시 읽기 (D-155, 2026-12-04 외부 검토 반영: 뭉개진 구간만 바꾸고 줄의 나머지는 그대로).
# 다시 읽을 곳(구간): ① '이메일·전화' 등 표지 바로 뒤의 낱말(전화는 3개까지)이 값을 닮았지만 값 모양이 아닌 경우
# ② 표처럼 표지가 다른 줄에 있어 '@'가 든 6자 이상 낱말이 이메일 모양이 아닌 경우.
# 위치 인식(image_to_data)에서 같은 낱말을 찾아 그 부분만 잘라 2배로 키워 한 줄 방식으로 다시 읽고,
# 값 모양이 나올 때만 그 구간만 바꾼다. 한 줄의 여러 구간을 따로 처리하고, 일반 문장에는 시간을 쓰지 않는다.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE = re.compile(r"(?<!\d)0\d{1,2}[-. )]{1,2}\d{3,4}[-. ]\d{4}(?!\d)")
_REREAD = (
    # 종류, 표지, 값 모양, 뭉개진 낱말 모양, 표지 뒤 낱말 수 상한
    ("email", re.compile(r"이메일|전자우편|e-?mail", re.I), _EMAIL,
     re.compile(r"^[^\s가-힣]*[A-Za-z0-9@._$()%+×-]{6,}[^\s가-힣]*$"), 1),
    ("phone", re.compile(r"전화|연락처|휴대폰|핸드폰|\b[Tt][Ee][Ll]\b|☎"), _PHONE,
     re.compile(r"^[0-9OoIlSBAZGg|()\[\].~-]+[,;]?$"), 3),
)
REREAD_MAX = 6                 # 그림 한 장에서 다시 읽는 곳 수 상한
_DET = {}


def _value(kind: str, text: str):
    """값 모양 판단은 탐지기와 같은 정규식으로 — 탐지기가 이미 잡는 값은 다시 읽지 않고 등급도 낮추지 않는다
    (2026-12-04 Rocky·Tesseract 4.1: 탐지기는 '확실'로 잡는 이메일을 다시 읽기 쪽 정규식이 값이 아니라고 봐 '가능성 높음'으로 낮춘 결함)"""
    if not _DET:
        from ..detectors import TYPES
        rx = {t.id: t.pattern for t in TYPES}
        _DET["email"] = (rx["email"],)
        _DET["phone"] = (rx["mobile"], rx["tel"])
    for r in _DET["phone" if kind == "phone" else "email"]:
        m = r.search(text)
        if m:
            return m
    return None
REREAD_NOTE = f"{OCR_FIX_NOTE}(이 부분만 확대해 다시 읽음)"


def reread_spots(line: str) -> list:
    """다시 읽을 구간 [(종류, 시작, 끝)] — 겹치지 않음, 앞에서부터"""
    toks = [(m.start(), m.end()) for m in re.finditer(r"\S+", line)]
    spots = []
    for kind, lab, val, shape, most in _REREAD:
        for m in lab.finditer(line):
            # 표지 뒤 낱말 — 표지에 붙어 쓴 값('이메일:abc')도 표지 끝부터 자름
            after = [(m.end() + x.start(), m.end() + x.end()) for x in re.finditer(r"\S+", line[m.end():])]
            run = []
            for t in after[:most]:
                w = line[t[0]:t[1]].lstrip(":：")
                if not w or not shape.match(w):
                    break
                run.append(t)
            if not run:
                continue
            st, en = run[0][0], run[-1][1]
            if line[st] in ":：":
                st += 1
            piece = line[st:en]
            digits = sum(ch.isdigit() for ch in piece)
            if _value(kind, piece) or (kind == "phone" and digits < 4):
                continue
            spots.append((kind, st, en))
    for t in toks:
        w = line[t[0]:t[1]]
        if "@" in w and not _value("email", w):
            k = max((i + 1 for i, ch in enumerate(w[:w.index("@")]) if "가" <= ch <= "힣" or ch in ":："), default=0)
            if len(w) - k >= 6:                          # 앞에 붙은 한글·표지('이메일:')는 남김
                spots.append(("at", t[0] + k, t[1]))
    spots.sort(key=lambda x: (x[1], -x[2]))
    out, last = [], -1
    for sp in spots:                                    # 겹치면 앞의 것만
        if sp[1] >= last:
            out.append(sp)
            last = sp[2]
    return out


def reread_kinds(line: str) -> list:
    """(호환) 다시 읽을 만한 줄이면 [(종류, 구간 시작)]"""
    return [(k, st) for k, st, _ in reread_spots(line) if k != "at"]


def bad_at_words(line: str) -> list:
    """'@'가 들어 있는데 이메일 모양이 아닌 6자 이상 낱말"""
    return [line[st:en] for k, st, en in reread_spots(line) if k == "at"]


def replace_span(line, st: int, en: int, rep: str, note: str) -> "OcrLine":
    """line[st:en] 만 rep 로 바꾸고, 앞뒤 보정 자리(fixes)는 위치를 맞춰 그대로 둔다"""
    if en < len(line) and line[en] != " " and rep and rep[-1] != " ":
        rep += " "                                      # 뒤에 붙은 조각과 떼어 값 끝을 분명하게
    new = OcrLine(line[:st] + rep + line[en:])
    shift = len(rep) - (en - st)
    old = getattr(line, "fixes", [])
    new.fixes = ([f for f in old if f[1] <= st] + [(st, st + len(rep.rstrip()), note)]
                 + [(f[0] + shift, f[1] + shift, f[2]) for f in old if f[0] >= en])
    return new


def _norm(t: str) -> str:
    return re.sub(r"\s+", "", t)


def _reread(img, lines: list, pytesseract, limit: float) -> list:
    from difflib import SequenceMatcher
    from PIL import Image
    want = {n: reread_spots(ln) for n, ln in enumerate(lines)}
    want = {n: sp for n, sp in want.items() if sp}
    if not want:
        return lines
    d = pytesseract.image_to_data(img, lang="kor+eng", config="--psm 4", output_type=pytesseract.Output.DICT, timeout=limit)
    groups = {}
    for i, w in enumerate(d["text"]):
        if w.strip():
            groups.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(i)
    groups = list(groups.values())
    out, used, tries = list(lines), set(), 0
    for n, spots in want.items():
        # 글자만 인식한 줄과 같은 줄(글자가 가장 비슷한 위치 인식 줄)
        best, score = None, 0.6
        for g, ix in enumerate(groups):
            if g in used:
                continue
            r = SequenceMatcher(None, _norm(lines[n]), _norm("".join(d["text"][i] for i in ix))).ratio()
            if r > score:
                best, score = g, r
        if best is None:
            continue
        used.add(best)
        ix = groups[best]
        words = [d["text"][i] for i in ix]
        for kind, st, en in sorted(spots, key=lambda x: -x[1]):     # 뒤에서부터 바꿔 앞 구간 위치가 그대로
            if tries >= REREAD_MAX:
                return out
            toks = lines[n][st:en].split()
            # 같은 낱말 (위치 인식에서는 표지와 붙어 한 낱말일 수 있어 '포함'으로 비교)
            pos = next((k for k in range(len(words) - len(toks) + 1)
                        if all(_norm(t).lstrip(":：") in _norm(w) for t, w in zip(toks, words[k:k + len(toks)]))), None)
            if pos is None and len(toks) == 1:
                # 글자만 인식한 쪽은 한 낱말인데 위치 인식이 뒤 조각을 떼어 낸 경우('…00ㅁ7' ↔ '…00'·'ㅁ7'): 그 낱말 부분만
                tok = lines[n][st:en]
                pos = next((k for k, w in enumerate(words) if len(w) >= 6 and w in tok
                            and (kind != "at" or "@" in w)), None)
                if pos is not None:
                    st += tok.index(words[pos])
                    en = st + len(words[pos])
                    toks = [words[pos]]
            if pos is None:
                continue
            part = ix[pos:pos + len(toks)]
            whole = all(_norm(t).lstrip(":：") == _norm(w).lstrip(":：") for t, w in zip(toks, words[pos:pos + len(toks)]))
            tries += 1
            pad = 8
            box = (max(0, min(d["left"][i] for i in part) - pad), max(0, min(d["top"][i] for i in ix) - pad),
                   min(img.width, max(d["left"][i] + d["width"][i] for i in part) + pad),
                   min(img.height, max(d["top"][i] + d["height"][i] for i in ix) + pad))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            crop = img.crop(box)
            crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
            text = (pytesseract.image_to_string(crop, lang="eng", config="--psm 7", timeout=limit) or "").strip()
            got = _value(kind, text)
            if not got:
                continue
            if kind == "at" and whole and len(text) <= (en - st) + 12 and "\n" not in text:
                rep = text                                  # 같은 칸에 붙어 있던 앞 조각(번지 등)도 함께 살림
            else:
                rep = got.group(0)
            out[n] = replace_span(out[n], st, en, rep, REREAD_NOTE)
    return out

# ------------------------------------------------------------------ OCR 공통
def tesseract_cmd(settings: dict) -> str:
    """묶음 Tesseract를 우선 쓴다 (설계서 4.2). 개발 실행에서만 PATH를 보조로 쓴다 (DECISIONS D-05)."""
    from ..settings import bundled_tesseract
    custom = (settings.get("tesseract_path") or "").strip()
    for cand in (custom, bundled_tesseract()):
        if cand and os.path.isfile(cand):
            return cand
    if not getattr(sys, "frozen", False):
        found = shutil.which("tesseract")
        if found:
            return found
    raise CannotScan("글자 인식 프로그램 없음 (PI-Scan을 다시 설치해 주세요)")


ENGINE_MIN = (5, 0)            # 지원 최소 Tesseract 버전 (docs/PORTING_LINUX.md 3-3, D-138)
_ENGINE_CACHE: dict = {}


def engine_info(cmd: str) -> tuple:
    """(버전 (주, 부) 또는 None, 설치된 언어 집합). 실행 파일마다 한 번만 묻는다 (D-138).
    호출하는 쪽이 TESSDATA_PREFIX를 맞춰 둬야 언어 목록이 그 데이터 폴더 기준이 된다. 묻지 못하면 (None, 빈 집합)."""
    if cmd in _ENGINE_CACHE:
        return _ENGINE_CACHE[cmd]
    ver, langs = None, frozenset()
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}      # CREATE_NO_WINDOW: 검은 창을 띄우지 않음
    try:
        r = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, **kw)
        m = re.search(r"tesseract\s+(\d+)\.(\d+)", (r.stdout or "") + (r.stderr or ""))
        if m:
            ver = (int(m.group(1)), int(m.group(2)))
        r = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, **kw)
        lines = ((r.stdout or "") + (r.stderr or "")).splitlines()
        langs = frozenset(x.strip() for x in lines[1:] if x.strip())    # 첫 줄은 '사용 가능한 언어 …' 안내
    except (OSError, subprocess.SubprocessError):
        pass
    _ENGINE_CACHE[cmd] = (ver, langs)
    return ver, langs


_OCR_TLS = threading.local()
_OCR_PATCH_LOCK = threading.Lock()


def _fail_code(e) -> str:
    """글자 인식 오류의 종류와 번호 — 원인 확인용. 메시지에는 경로가 들 수 있어 남기지 않음 (D-222)"""
    no = getattr(e, "status", None)
    if no is None:
        no = getattr(e, "winerror", None) or getattr(e, "errno", None)
    return type(e).__name__ + (f" {no}" if no is not None else "")


def _run_piped(pt, image, extension, lang, config, timeout, return_bytes):
    """tesseract 를 표준 입력·출력으로 부른다 — 임시 파일이 없어 보안 프로그램이 그림·결과 파일을 잠그거나 암호화할 일이 없음 (D-222)"""
    image, _ = pt.prepare(image)
    buf = io.BytesIO()
    image.save(buf, format=image.format)
    cmd = [pt.tesseract_cmd, "stdin", "stdout"]
    if lang is not None:
        cmd += ["-l", lang]
    cmd += shlex.split(config, posix=os.name != "nt") if config else []
    cmd += [x for x in extension.split() if x not in {"box", "osd", "tsv", "xml"}]
    try:
        proc = subprocess.Popen(cmd, **pt.subprocess_args())
    except FileNotFoundError:
        raise pt.TesseractNotFoundError()
    with proc:
        try:
            out, err = proc.communicate(buf.getvalue(), timeout=timeout or None)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise RuntimeError("Tesseract process timeout")
        except BaseException:
            proc.kill()
            raise
    if proc.returncode:
        raise pt.TesseractError(proc.returncode, err.decode("utf-8", "replace").strip()[:300])
    out = out.replace(b"\r\n", b"\n")
    return out if return_bytes else out.decode("utf-8", "replace")


def _ocr_patch(pt):
    """pytesseract 의 임시 파일을 '지금 글자 인식 중인 전용 폴더'에 쓰고, 지울 때 덮어써 지우게 한 번만 바꿔 둔다 (D-174).
    pytesseract 는 인식할 이미지·인식 결과 글자를 시스템 임시 폴더(%TEMP%)에 tess_* 로 쓰고 그냥 지웠다 — 개인정보가 든
    이미지·글자가 덮어쓰지 않은 채 남았다(보안성 검토 2026-12-10 '이미지 학습 기능 확인' 중 발견)."""
    with _OCR_PATCH_LOCK:
        if getattr(pt, "_piscan_patched", False):
            return
        import tempfile as _tf
        from . import archive as _ar

        def ntf(*a, **k):
            d = getattr(_OCR_TLS, "dir", None)
            if d:
                k["dir"] = d
            return _tf.NamedTemporaryFile(*a, **k)

        def cleanup(temp_name):
            import glob as _glob
            for fn in _glob.glob(f"{temp_name}*") if temp_name else []:
                _ar._shred(fn)
        pt.NamedTemporaryFile = ntf
        pt.cleanup = cleanup
        by_file = getattr(pt, "run_and_get_output", None)

        def run(image, extension="", lang=None, config="", nice=0, timeout=0, return_bytes=False):
            """그림을 파일로 쓰지 않고 바로 넘기고 결과도 바로 받음. 실패하면 잠깐 쉬고 전처럼 파일로, 그래도 안 되면 한 번 더 (D-222)"""
            for i in range(3):
                try:
                    if i == 1:
                        return by_file(image, extension, lang, config, nice, timeout, return_bytes)
                    return _run_piped(pt, image, extension, lang, config, timeout, return_bytes)
                except pt.TesseractNotFoundError:
                    raise
                except (pt.TesseractError, OSError) as e:
                    if i == 2:
                        raise
                    log.warning("글자 인식 실패 — 다시 시도 (%s)", _fail_code(e))
                    time.sleep(0.3 * (i + 1))
        if by_file is not None:
            pt.run_and_get_output = run
        pt._piscan_patched = True


class _OcrTmp:
    """글자 인식 한 번(이미지 한 장)마다 전용 임시 폴더(주인 표시 — 강제 종료로 남으면 다음 실행 때 정리, D-103)를 만들고
    끝나면 남은 파일까지 덮어써 지운다 (D-174)."""

    def __enter__(self):
        from ..tempfiles import make_dir
        self.prev = getattr(_OCR_TLS, "dir", None)
        self.dir = make_dir()
        _OCR_TLS.dir = self.dir
        return self.dir

    def __exit__(self, *exc):
        from ..tempfiles import wipe_dir
        _OCR_TLS.dir = self.prev
        try:
            wipe_dir(self.dir)
        except Exception:
            pass
        return False


def ocr_lines(img, settings: dict) -> list[str]:
    try:
        import pytesseract
        from PIL import Image, ImageOps
    except ImportError:
        raise CannotScan("글자 인식 구성요소(pytesseract·Pillow)가 없음")
    cmd = tesseract_cmd(settings)
    pytesseract.pytesseract.tesseract_cmd = cmd
    _ocr_patch(pytesseract.pytesseract)
    tessdata = os.path.join(os.path.dirname(cmd), "tessdata")
    # --psm 4: 문서처럼 줄이 나열된 이미지에 맞는 분석 방식 (DECISIONS D-06)
    config = "--psm 4"
    img = ImageOps.exif_transpose(img).convert("L")
    if img.width < 2000:                                  # 작은 이미지는 2배 확대 (4.1, D-06)
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    # 학습 데이터 폴더는 환경 변수로 넘기고 끝나면 되돌린다. pytesseract는 Windows에서 설정 문자열의
    # 따옴표를 벗기지 않아(shlex posix=False) '--tessdata-dir "경로"'가 깨진다 (DECISIONS D-26)
    # Tesseract가 한 장마다 여러 스레드(OpenMP)를 띄우면, 작업자 여러 개가 동시에 인식할 때 스레드끼리 CPU를 두고
    # 기다리며 크게 느려진다(측정: 3장 동시 20~30초 → 0.3초, 결과 같음). 한 장 단독은 차이 없음 → 1개로 (B-25)
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    # 여러 스레드가 동시에 부를 수 있어(동영상, D-96): 처음 쓰는 쪽이 설정하고 마지막으로 끝나는 쪽이 되돌린다
    stats = settings.get("_ocr_stats")
    if ocr_switched_off(settings):
        if stats is not None:
            stats["off"] = stats.get("off", 0) + 1
        raise OcrOff("글자 인식을 끔 — 검사 중 '글자 인식 응답 없음'이 이어져 [글자 인식 끄고 계속]을 고름")
    if stats is not None and stats.get("timeouts", 0) >= OCR_TIMEOUT_LIMIT:
        raise OcrTimeout(f"글자 인식 응답 없음이 {OCR_TIMEOUT_LIMIT}번 넘어 이 파일의 나머지 글자 인식은 건너뜀")
    limit = ocr_timeout_for(img, settings)
    use = os.path.isdir(tessdata)
    if use:
        _env_enter(tessdata)
    try:
        ver, langs = engine_info(cmd)
        if langs and not {"kor", "eng"} <= langs:      # 언어 데이터가 없으면 글자를 읽지 못함 — 조용히 넘기지 않고 실패로 알림
            raise CannotScan("한국어(kor)·영어(eng) 학습 데이터가 없음 — 이미지 속 글자를 읽을 수 없음 (설치 안내: docs/PORTING_LINUX.md)")
        if ver is not None and ver < ENGINE_MIN and stats is not None:
            stats["old"] = f"{ver[0]}.{ver[1]}"        # 지원 최소 버전 아래 — 검사는 계속하고 결과에 '일부만 검사'로 표시 (D-138)
        if settings.get("_test_ocr_timeout_w") and img.width == int(settings["_test_ocr_timeout_w"]):
            raise RuntimeError("Tesseract process timeout")     # 시험 전용: 글자 인식에 넘기는 폭(확대 뒤)이 이 값인 그림은 응답 없음 (D-137)
        with _OcrTmp():                                     # 임시 이미지·글자는 전용 폴더에, 끝나면 덮어써 지움 (D-174)
            text = pytesseract.image_to_string(img, lang="kor+eng", config=config, timeout=limit)
            lines = [ocr_fix(ln) for ln in text.splitlines()]     # 흔한 전화번호 오인식 보정 (D-153)
            try:
                lines = _reread(img, lines, pytesseract, limit)   # 표지 뒤 값이 뭉개진 줄만 다시 읽기 (D-155)
            except (RuntimeError, pytesseract.TesseractError):
                pass                                            # 다시 읽기는 덤 — 실패해도 처음 결과를 그대로 씀
    except pytesseract.TesseractNotFoundError:
        raise CannotScan("글자 인식 프로그램 없음 (PI-Scan을 다시 설치해 주세요)")
    except (RuntimeError, OSError) as e:                # TesseractError 도 RuntimeError 의 하나 — 먼저 가려야 함 (D-222)
        if isinstance(e, (pytesseract.TesseractError, OSError)) or "timeout" not in str(e).lower():
            if stats is not None:
                stats["fails"] = stats.get("fails", 0) + 1
                stats.setdefault("code", _fail_code(e))
            raise OcrFail(f"글자 인식 실패 ({type(e).__name__})")
        if stats is not None:
            stats["timeouts"] = stats.get("timeouts", 0) + 1
        raise OcrTimeout(f"글자 인식 응답 없음 ({int(limit)}초 넘게 끝나지 않음 — "
                         "보안 프로그램이 글자 인식(tesseract.exe)을 멈췄을 수 있음)")
    finally:
        if use:
            _env_exit()
    return lines


_ENV_LOCK = threading.Lock()
_ENV = {"n": 0, "old": None}


def _env_enter(tessdata):
    with _ENV_LOCK:
        if _ENV["n"] == 0:
            _ENV["old"] = os.environ.get("TESSDATA_PREFIX")
        os.environ["TESSDATA_PREFIX"] = tessdata
        _ENV["n"] += 1


def _env_exit():
    with _ENV_LOCK:
        _ENV["n"] -= 1
        if _ENV["n"] == 0:
            if _ENV["old"] is None:
                os.environ.pop("TESSDATA_PREFIX", None)
            else:
                os.environ["TESSDATA_PREFIX"] = _ENV["old"]


# ------------------------------------------------------------------ 사진 부가 정보 (EXIF·PNG 글자 칸, D-53)
IMG_TAGS = {0x013B: "만든 사람", 0x9C9D: "만든 사람", 0x010E: "설명", 0x9C9C: "설명", 0x9C9B: "제목",
            0x9C9F: "주제", 0x8298: "저작권", 0x9C9E: "키워드"}
IMG_EXIF_TAGS = {0x9286: "설명", 0xA430: "소유자"}          # Exif 하위 칸: 사용자 메모, 카메라 소유자 이름
PNG_KEYS = {"author": "만든 사람", "artist": "만든 사람", "description": "설명", "comment": "설명", "title": "제목",
            "copyright": "저작권", "subject": "주제", "keywords": "키워드"}


def _meta_text(v) -> str:
    """EXIF 값 → 글자. UTF-16(XP 칸)·UserComment 머리표·UTF-8이 Latin-1로 잘못 읽힌 경우·CP949를 바로잡는다."""
    if isinstance(v, (bytes, bytearray)):
        b = bytes(v)
        if b[:8] in (b"UNICODE\0", b"ASCII\0\0\0", b"JIS\0\0\0\0\0", b"\0" * 8):
            head, b = b[:8], b[8:]
            if head.startswith(b"UNICODE"):
                le, be = b.decode("utf-16-le", "replace"), b.decode("utf-16-be", "replace")
                return (le if sum(c.isprintable() for c in le) >= sum(c.isprintable() for c in be) else be).strip("\x00 ")
        if len(b) >= 2 and len(b) % 2 == 0 and b[1:2] in (b"\x00",) or (len(b) > 3 and b.count(b"\x00") >= len(b) // 3):
            t = b.decode("utf-16-le", "replace").strip("\x00 ")
            if t and "\ufffd" not in t:
                return t
        for enc in ("utf-8", "cp949"):
            try:
                return b.decode(enc).strip("\x00 ")
            except UnicodeDecodeError:
                pass
        return b.decode("latin-1").strip("\x00 ")
    t = str(v).strip("\x00 ")
    if t and all(ord(c) < 256 for c in t) and any(ord(c) > 127 for c in t):
        try:
            return t.encode("latin-1").decode("utf-8")
        except UnicodeDecodeError:
            try:
                return t.encode("latin-1").decode("cp949")
            except UnicodeDecodeError:
                pass
    return t


def _gps(ifd) -> str:
    def deg(x):
        d, m, sec = (float(v) for v in x)
        return d + m / 60 + sec / 3600
    try:
        lat, lon = deg(ifd[2]), deg(ifd[4])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return ""
    if str(ifd.get(1, "N")).upper().startswith("S"):
        lat = -lat
    if str(ifd.get(3, "E")).upper().startswith("W"):
        lon = -lon
    return f"(GPS 위도·경도) {lat:.4f}, {lon:.4f}"


def image_meta_lines(img):
    """사진의 부가 정보 → [(칸 이름, 검사할 글자)]. '만든 사람' 칸에는 성명 표지를 붙인다(동영상과 같게, D-51)."""
    out, seen = [], set()

    def add(name, val):
        val = (val or "").strip()
        if not val or (name, val) in seen:
            return
        seen.add((name, val))
        label = f"{name} 성명" if name in ("만든 사람", "소유자") else name
        out.append((name, f"{label}: {val}"))
    try:
        ex = img.getexif()
    except Exception:
        ex = None
    if ex:
        for tag, name in IMG_TAGS.items():
            if tag in ex:
                add(name, _meta_text(ex[tag]))
        try:
            sub = ex.get_ifd(0x8769)
            for tag, name in IMG_EXIF_TAGS.items():
                if tag in sub:
                    add(name, _meta_text(sub[tag]))
        except Exception:
            pass
        try:
            g = _gps(ex.get_ifd(0x8825))
            if g:
                add("촬영 위치", g)
        except Exception:
            pass
    for k, v in (getattr(img, "text", None) or {}).items():     # PNG 글자 칸
        name = PNG_KEYS.get(str(k).lower())
        if name:
            add(name, _meta_text(v))
    return out


_HEIF = {}


def _heif_opener():
    """아이폰 사진(HEIC·HEIF) 읽기: pi-heif(읽기 전용, LGPLv3 — docs/RESEARCH_FORMATS.md)를 처음 쓸 때 등록 (D-68)."""
    if "ok" not in _HEIF:
        try:
            import pi_heif
            pi_heif.register_heif_opener()
            _HEIF["ok"] = True
        except ImportError:
            raise CannotScan("HEIC 구성요소(pi-heif)가 없음")


def extract_image(path: str, settings: dict):
    """사진: ① 부가 정보(촬영 위치·만든 사람 등, image_meta) ② 이미지 속 글자(OCR, ocr_enabled)."""
    do_meta = settings.get("image_meta", True)
    do_ocr = settings.get("ocr_enabled", True)
    if not do_meta and not do_ocr:
        raise CannotScan("이미지 속 글자 읽기가 꺼져 있음")
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 200_000_000
        if path.lower().endswith((".heic", ".heif")):
            _heif_opener()
        img = Image.open(source(path))
        img.load()
    except Exception as e:
        raise CannotScan(f"이미지를 열 수 없음 ({type(e).__name__})")
    try:          # 여러 장면 GIF·WebP는 파일을 열어 둔 채라, 끝나면 꼭 닫는다(Windows에서 열린 파일은 지우지 못함)
        rid = 0
        if do_meta:
            for name, text in image_meta_lines(img):
                rid += 1
                yield Segment(f"부가 정보 '{name}'", text, rid, "항목")
        if not do_ocr:
            if rid == 0:
                raise CannotScan("이미지 속 글자 읽기가 꺼져 있음 (부가 정보는 검사했으나 없음)")
            return
        n = 0
        for line in ocr_lines(img, settings):
            if not line.strip():
                continue
            n += 1
            rid += 1
            yield Segment(f"이미지 글자 {n}번째 줄", line, rid, "줄", notes=[(0, len(line), OCR_NOTE)] + list(getattr(line, "fixes", [])))
    finally:
        img.close()


# ------------------------------------------------------------------ PDF
def extract_pdf(path: str, settings: dict):
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise CannotScan("PDF 구성요소(pypdfium2)가 없음")
    from ..pdfium_lock import PDFIUM_LOCK          # PDFium은 동시 호출 불가 → 부르는 짧은 구간만 잠금 (D-75)
    try:
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(path.data if isinstance(path, MemPath) else path)
    except pdfium.PdfiumError as e:
        msg = str(e).lower()
        if "password" in msg:
            raise CannotScan("암호가 걸린 문서")
        raise CannotScan("파일이 손상되었거나 열 수 없음")
    # 레코드 번호는 쪽마다 1부터, seg.zidx = 쪽 번호(0부터) — 쪽을 나눠 검사해도 같은 번호 (D-78).
    # settings['_pdf_pages'](쪽 번호 집합)가 있으면 그 쪽만 읽는다(나눠 검사·[검출 값 보기]).
    only = settings.get("_pdf_pages")
    stats = settings.get("_part_stats")
    found = 0
    ocr_failed = None
    try:
        with PDFIUM_LOCK:
            n_pages = len(pdf)
        chk = settings.get("_checkpoint")              # 중지·일시 중지 (글자 없는 쪽이 길게 이어져도 바로 듣게, D-92)
        prog = settings.get("_progress")               # 파일 안 진행 정도 (D-97)
        mine = sorted(only) if only is not None else None
        # 큰 파일 안에서 이어서 검사 (D-109): 쪽마다 '여기까지 끝남', 이어서 할 때는 그 다음 쪽부터
        resumable = bool(settings.get("_resumable")) and only is None
        rck = settings.get("_resume_ck")
        rck = rck if (rck and rck.get("kind") == "pdf" and only is None) else None
        if rck:
            found, ocr_failed = int(rck.get("found") or 0), rck.get("ocr_failed")

        def read_page(pno):
            nonlocal ocr_failed

            def failed(why):
                nonlocal ocr_failed
                ocr_failed = why
                if stats is not None:
                    stats["ocr_failed"] = (pno, why)
                note_unread(settings, f"{pno + 1}쪽")

            def broken(e):
                """이 쪽만 못 읽음 — 파일의 나머지 쪽은 계속 검사 (D-222)"""
                st = settings.get("_ocr_stats")
                if st is not None:
                    st["fails"] = st.get("fails", 0) + 1
                    st.setdefault("code", _fail_code(e))
                failed(f"쪽을 읽지 못함 ({type(e).__name__})")
            try:
                with PDFIUM_LOCK:
                    page = pdf[pno]
                    try:
                        tp = page.get_textpage()
                        text = tp.get_text_range() or ""
                        tp.close()
                    except Exception:
                        page.close()
                        raise
            except (pdfium.PdfiumError, MemoryError) as e:
                broken(e)
                return [], False
            lines = [ln for ln in re.split(r"\r\n|\r|\n", text)]
            ocr = False
            try:
                if not any(ln.strip() for ln in lines) and settings.get("ocr_enabled", True):
                    try:
                        with PDFIUM_LOCK:
                            img = page.render(scale=2.5).to_pil()     # 메모리에서만 처리 (8장)
                        lines = ocr_lines(img, settings)          # 글자 인식은 잠금 밖에서
                        ocr = True
                    except CannotScan as e:
                        failed(str(e))
                        lines = []
                    except (pdfium.PdfiumError, MemoryError) as e:
                        broken(e)
                        lines = []
            finally:
                with PDFIUM_LOCK:
                    page.close()
            return lines, ocr

        def page_segments(pno, lines, ocr):
            rid = n = 0
            for ln in lines:
                if not ln.strip():
                    continue
                n += 1
                rid += 1
                seg = Segment(f"{pno + 1}쪽 {n}번째 줄", ln, rid, "줄")
                seg.zidx = seg.ctx_page = pno
                if ocr:
                    seg.notes.append((0, len(ln), OCR_NOTE))
                    seg.notes.extend(getattr(ln, "fixes", []))
                yield seg

        for pno in range(n_pages):
            if only is not None and pno not in only:
                continue
            if rck and pno < int(rck["page"]):
                continue
            if chk is not None and chk():
                return
            if prog is not None:
                k = mine.index(pno) if mine is not None else pno
                tot = len(mine) if mine is not None else n_pages
                prog(frac=k / max(1, tot), text=f"{pno + 1}/{n_pages}쪽")
            if rck and pno == int(rck["page"]):
                # 멈춘 쪽: 근처 줄 문맥만 되살림 (이 쪽의 탐지·집계는 이미 함)
                lines, ocr = read_page(pno)
                for seg in list(page_segments(pno, lines, ocr))[-6:]:   # 근처 줄 6줄·예시 상태 (D-182, M-06)
                    yield context_only(seg)
                continue
            lines, ocr = read_page(pno)
            segs = list(page_segments(pno, lines, ocr))
            found += len(segs)
            yield from segs
            if resumable and len(segs) >= 2:          # 이 쪽만으로 근처 줄 문맥이 정해짐 → 여기서 다시 시작할 수 있음
                yield resume_marker({"kind": "pdf", "page": pno, "found": found, "ocr_failed": ocr_failed})
    finally:
        with PDFIUM_LOCK:
            pdf.close()
    if found == 0 and ocr_failed and only is None:      # 나눠 검사하면 합칠 때 판단 (partscan.merge)
        raise CannotScan(f"글자 없는 PDF — {ocr_failed}")


# ------------------------------------------------------------------ HWP (한글 바이너리)
HWPTAG_PARA_HEADER = 66
HWPTAG_PARA_TEXT = 67


HWPTAG_PARA_LINE_SEG = 69
PAGE_FIRST_LINE = 0x1        # 줄 배치 정보 태그 0번 비트: 쪽의 첫 줄 (HWP 5.0 문단 레이아웃)


def hwp_para_text(body: bytes) -> str:
    return hwp_para_text_map(body)[0]


def hwp_para_text_map(body: bytes):
    """문단 텍스트 레코드 해석 (설계서 4.2) → (글자, [(원래 글자 칸 번호, 바뀐 글자 위치)]).
    0·10·13·24~31 → 1글자 제어문자, 그 밖 32 미만 → 8글자(16바이트) 확장 제어문자, 탭(9)은 공백.
    줄 배치 정보의 글자 위치(textpos)는 원래 칸 번호라, 쪽 표시를 바뀐 글자 위치로 옮길 때 쓴다 (D-54)."""
    out, i, idx = [], 0, []
    n = len(body) // 2
    olen = 0
    while i < n:
        idx.append((i, olen))
        ch = struct.unpack_from("<H", body, i * 2)[0]
        if ch < 32:
            if ch in (0, 10, 13) or 24 <= ch <= 31:
                out.append(" " if ch in (10, 13) else "")
                olen += 1 if ch in (10, 13) else 0
                i += 1
            elif ch == 9:
                out.append(" ")
                olen += 1
                i += 8
            else:
                i += 8
            continue
        out.append(chr(ch))
        olen += 1
        i += 1
    return "".join(out), idx


def hwp_records(data: bytes):
    """(태그, 레벨, 본문) 레코드 목록."""
    pos = 0
    while pos + 4 <= len(data):
        hdr = struct.unpack_from("<I", data, pos)[0]
        tag, level, size = hdr & 0x3FF, (hdr >> 10) & 0x3FF, (hdr >> 20) & 0xFFF
        pos += 4
        if size == 0xFFF:
            if pos + 4 > len(data):
                break
            size = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        yield tag, level, data[pos:pos + size]
        pos += size


def hwp_flags(file_header: bytes) -> dict:
    if not file_header.startswith(b"HWP Document File"):
        raise CannotScan("한글(HWP) 문서 구조가 아님")
    flags = struct.unpack_from("<I", file_header, 36)[0]
    return {"compressed": bool(flags & 0x01), "password": bool(flags & 0x02), "distribution": bool(flags & 0x04)}


def _map_pos(idx, textpos: int) -> int:
    """idx는 원래 칸 번호 순으로 정렬돼 있으므로 이분 탐색 (전에는 줄마다 처음부터 훑어 큰 문단에서 느렸음)."""
    import bisect
    k = bisect.bisect_right(idx, (textpos, float("inf"))) - 1
    return idx[k][1] if k >= 0 else 0


def hwp_segments_from_sections(sections: list[bytes], compressed: bool):
    """문단마다 글자를 내보낸다. 본문 문단(레벨 0)의 줄 배치 정보(PARA_LINE_SEG)에서 '쪽의 첫 줄' 표시를 세어
    저장 당시의 쪽을 붙인다 (D-54). 줄 배치 정보가 없는 파일은 쪽을 적지 않는다.
    줄 배치 정보는 문단 글자 뒤에 오므로, 문단 하나를 다음 문단 머리가 나올 때까지 잡아 두었다가 내보낸다."""
    pno = rid = 0
    page, seen, paged = 1, False, False
    decided = False             # 문서 첫 줄에 '쪽의 첫 줄' 표시가 있어야 쪽 정보가 있는 파일 (실제 한글 2005 등은 없음)
    top_page = 1
    host = 0
    pending = None              # [문단 번호, 글자, 칸 번호 표, 쪽 표시, 본문 문단인지, 든 표(본문 문단이면 -1)]

    from .pages import PageEstimator
    est = PageEstimator("hwp")      # 줄 배치 정보가 없는 파일용 '약 N쪽' (D-55) — 있는 파일은 정확한 쪽을 쓴다

    def flush():
        nonlocal rid
        if pending is None:
            return None
        n, t, _idx, marks, _top, tbl = pending
        approx = est.paragraph(t) if t.strip() else (est.empty() or None)
        if not t.strip():
            return None
        rid += 1
        if paged:
            return Segment(f"{n}번째 문단", t, rid, "문단", pages=marks, tbl=tbl)
        return Segment(f"{n}번째 문단", t, rid, "문단", pages=approx, pages_approx=True, tbl=tbl)

    total = sum(len(x) for x in sections)
    for raw in sections:
        if compressed:
            try:
                raw = zlib.decompress(raw, -15)
            except zlib.error:
                raise CannotScan("본문을 풀 수 없음 — DRM 등으로 암호화되었거나 손상된 문서")
        first = True
        for tag, level, body in hwp_records(raw):
            if first:
                first = False
                # 정상 본문 구역은 늘 문단 머리 레코드(레벨 0)로 시작한다 → 아니면 뒤섞인 내용(DRM 등)
                if tag != HWPTAG_PARA_HEADER or level != 0:
                    raise CannotScan("본문을 해석할 수 없음 — DRM 등으로 암호화되었거나 손상된 문서")
            if tag == HWPTAG_PARA_HEADER:
                seg = flush()
                if seg is not None:
                    yield seg
                pno += 1
                top = level == 0
                if top:
                    top_page = page
                    host = pno                       # 표가 든 본문 문단 — 한 문단에 나란히 놓인 표들은 한 묶음 (D-207)
                pending = [pno, "", [], [(0, page if top else top_page)], top, -1 if top else host]
            elif tag == HWPTAG_PARA_TEXT and pending is not None:
                pending[1], pending[2] = hwp_para_text_map(body)
            elif tag == HWPTAG_PARA_LINE_SEG and pending is not None and pending[4]:
                if not decided:
                    decided = True
                    paged = len(body) >= 36 and bool(struct.unpack_from("<I", body, 32)[0] & PAGE_FIRST_LINE)
                if not paged:
                    continue
                for k in range(len(body) // 36):
                    textpos = struct.unpack_from("<I", body, k * 36)[0]
                    flags = struct.unpack_from("<I", body, k * 36 + 32)[0]
                    if flags & PAGE_FIRST_LINE:
                        if seen:
                            page += 1
                        pos = _map_pos(pending[2], textpos)
                        if pos == 0:
                            pending[3][0] = (0, page)
                            top_page = page
                        else:
                            pending[3].append((pos, page))
                    seen = True
    seg = flush()
    if seg is not None:
        yield seg
    if pno == 0 and total > 1024:     # 본문은 있는데 문단을 하나도 못 찾음 → 뒤섞인 내용(DRM 등)
        raise CannotScan("본문을 해석할 수 없음 — DRM 등으로 암호화되었거나 손상된 문서")


def extract_hwp(path: str, settings: dict):
    try:
        import olefile
    except ImportError:
        raise CannotScan("HWP 구성요소(olefile)가 없음")
    try:          # 파일을 한 번만 연다(DRM 프로그램은 파일을 열 때마다 끼어들어 느릴 수 있음)
        ole = olefile.OleFileIO(source(path))
    except Exception:                      # 올레 형식이 아니거나 손상(olefile은 판마다 예외 종류가 다름)
        raise CannotScan("파일이 손상되었거나 한글(HWP) 문서가 아님")
    try:
        if not ole.exists("FileHeader"):
            raise CannotScan("한글(HWP) 문서 구조가 아님")
        f = hwp_flags(ole.openstream("FileHeader").read())
        if f["password"]:
            raise CannotScan("암호가 걸린 문서")
        if f["distribution"] or ole.exists("ViewText"):
            raise CannotScan("배포용 문서(읽기 전용) — 내용이 암호화되어 있어 검사할 수 없음")
        secs = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText"),
                      key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        data = [ole.openstream(e).read() for e in secs]
    finally:
        ole.close()
    yield from hwp_segments_from_sections(data, f["compressed"])
