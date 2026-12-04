"""BMT C단계 블라인드 세트 — 빈 양식에 합성 값을 채워 시료와 정답을 만든다 (docs/BLIND_PLAN.md, D-160).

    python tools/blind/fill_forms.py make <양식 폴더> <출력 폴더> [--variants 20] [--seed 숫자] [--mapping 대응표.csv]
                                          [--pdf-ratio 0.3] [--wrap-ratio 0.15]
    python tools/blind/fill_forms.py add-scans <출력 폴더> <스캔 폴더>
    python tools/blind/fill_forms.py names

- 양식 제공자는 빈 양식의 칸에 {{성명}}·{{주민등록번호}}·{{휴대전화_2}}·{{함정:######-#######}} 처럼 적는다.
- 지원 양식: hwpx·docx·xlsx·pptx(글자 조각이 여러 덩어리로 나뉘어 있어도 이어서 찾음), txt·csv·tsv·md·html·json·xml·log
- 화면에는 값·문장을 내지 않고 개수만 알린다(블라인드 유지). 모르는 칸 이름은 멈추고 알린다(조용히 넘어가지 않음).
- 결과는 BMT 5판과 같은 형식(정답표.xlsx·정답.json·정답상세.json·재현정보.json·무결성검사.txt) — 채점 도구 그대로.
- 모든 값은 지어낸 합성 값이다.
"""
from __future__ import annotations

import argparse
import collections
import csv
import html
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
sys.path.insert(0, os.path.join(ROOT, "tools", "realdoc"))

import corpus  # noqa: E402
import make_bmt as mb  # noqa: E402

# ------------------------------------------------------------------ 값 만들기: 종류 → (정답 종류, 만들기)
P = corpus.PII
X = mb.PII_X


def _bank(r):
    bank, mk = r.choice(mb.BANK_ACC)
    return bank + " ", mk(r)                       # (앞에 붙는 글, 정답 값)


GEN = {
    "rrn": ("rrn", P["rrn"]), "rrn:붙여씀": ("rrn", X["rrn_nohy"][1]), "rrn:띄어씀": ("rrn", X["rrn_sp"][1]),
    "rrn:신규": ("rrn", X["rrn_new"][1]),
    "frn": ("frn", mb._frn),
    "driver": ("driver", P["driver"]), "driver:지역": ("driver", X["driver_region"][1]),
    "passport": ("passport", P["passport"]), "passport:신형": ("passport", X["passport_new"][1]),
    "card": ("card", P["card"]), "card:붙여씀": ("card", X["card_nosep"][1]), "card:띄어씀": ("card", X["card_sp"][1]),
    "card:아멕스": ("card", X["card_amex"][1]),
    "account": ("account", P["account"]), "account:은행": ("account", _bank),
    "mobile": ("mobile", P["mobile"]), "mobile:붙여씀": ("mobile", X["mobile_nohy"][1]), "mobile:점": ("mobile", X["mobile_dot"][1]),
    "mobile:띄어씀": ("mobile", X["mobile_sp"][1]), "mobile:국제": ("mobile", X["mobile_intl"][1]),
    "tel": ("tel", P["tel"]), "tel:070": ("tel", X["tel_070"][1]), "tel:051": ("tel", X["tel_051"][1]),
    "email": ("email", P["email"]), "email:기관": ("email", X["email_co"][1]),
    "ip": ("ip", P["ip"]), "ip_other": ("ip_other", P["ip"]),
    "name": ("name", P["name"]), "name:영문": ("name", X["name_en"][1]), "address": ("address", P["address"]),
    "birth": ("birth", P["birth"]), "vehicle": ("vehicle", P["vehicle"]), "password": ("password", P["password"]),
    "other_id": ("other_id", P["other_id"]), "health": ("health", X["health"][1]),
    "corp": ("corp", mb._corp), "bizno": ("bizno", mb.FILL_X["bizno"]),
}
# 기본으로 알아듣는 칸 이름 → 종류 (띄어쓰기는 무시)
NAMES = {
    "성명": "name", "이름": "name", "성함": "name", "신청인": "name", "담당자": "name", "예금주": "name", "영문성명": "name:영문",
    "주민등록번호": "rrn", "주민번호": "rrn", "외국인등록번호": "frn", "운전면허번호": "driver", "면허번호": "driver",
    "여권번호": "passport", "카드번호": "card", "신용카드번호": "card", "계좌번호": "account", "계좌": "account:은행",
    "휴대전화": "mobile", "휴대전화번호": "mobile", "휴대폰": "mobile", "핸드폰": "mobile", "연락처": "mobile",
    "전화번호": "tel", "일반전화": "tel", "사무실전화": "tel", "자택전화": "tel", "이메일": "email", "전자우편": "email",
    "접속ip": "ip", "사용자ip": "ip", "서버ip": "ip_other", "장비ip": "ip_other", "주소": "address", "생년월일": "birth",
    "차량번호": "vehicle", "비밀번호": "password", "사번": "other_id", "학번": "other_id", "회원번호": "other_id",
    "건강보험증번호": "health", "법인등록번호": "corp", "사업자등록번호": "bizno",
}
STYLE = {"붙여씀", "띄어씀", "신규", "지역", "신형", "아멕스", "은행", "점", "국제", "070", "051", "기관", "영문"}
_PH = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
FMT = {".docx": "워드(docx)", ".xlsx": "엑셀(xlsx)", ".pptx": "파워포인트(pptx)", ".hwpx": "한글(hwpx)",
       ".txt": "텍스트(UTF-8)", ".csv": "CSV(UTF-8)", ".tsv": "TSV", ".md": "마크다운", ".html": "HTML",
       ".htm": "HTML", ".json": "JSON", ".xml": "XML", ".log": "로그", ".pdf": "PDF(글자)"}
ZIPX = {".docx", ".xlsx", ".pptx", ".hwpx"}
TEXT = {".txt", ".csv", ".tsv", ".md", ".html", ".htm", ".json", ".xml", ".log"}


class FormError(Exception):
    pass


def _key(name: str) -> str:
    return re.sub(r"\s+", "", name).lower()


class Filler:
    """한 문서(변형 하나)의 칸 → 값. 같은 칸 이름은 같은 값."""

    def __init__(self, r: random.Random, mapping: dict, form: str):
        self.r, self.mapping, self.form = r, mapping, form
        self.vals = {}                                   # 칸 이름 → (글, 정답 종류, 정답 값) 또는 함정
        self.answers = collections.Counter()             # 정답 종류 → 나온 횟수
        self.detail = []                                 # (칸 이름, 종류, 값) — 정답 상세
        self.traps = collections.Counter()

    def kind_of(self, field: str) -> str:
        base, _, style = field.partition(":")
        k = _key(re.sub(r"_\d+$", "", base.strip()))
        kind = self.mapping.get(k) or NAMES.get(k)
        if kind is None:
            raise FormError(f"'{self.form}': 모르는 칸 이름 '{base.strip()}' — 대응표(--mapping)에 적어 주세요 (python tools/blind/fill_forms.py names)")
        if style:
            if style.strip() not in STYLE:
                raise FormError(f"'{self.form}': 모르는 모양 '{style.strip()}' (칸 '{base.strip()}')")
            kind = kind.split(":")[0] + ":" + style.strip()
            if kind not in GEN:
                raise FormError(f"'{self.form}': '{base.strip()}' 에는 모양 '{style.strip()}' 을 쓸 수 없음")
        return kind

    def value(self, field: str) -> str:
        field = field.strip()
        if field.startswith("함정:"):                     # 개인정보가 아닌 번호 — 양식 제공자가 정한 모양
            shape = field[3:]
            if field not in self.vals:
                self.vals[field] = "".join(str(self.r.randint(0, 9)) if c == "#" else
                                           (chr(self.r.randint(65, 90)) if c == "A" else c) for c in shape)
            self.traps["양식 함정"] += 1
            return self.vals[field]
        kind = self.kind_of(field)
        if field not in self.vals:
            t, gen = GEN[kind]
            v = gen(self.r)
            pre, v = v if isinstance(v, tuple) else ("", v)
            self.vals[field] = (pre + v, t, v)
        text, t, v = self.vals[field]
        self.answers[t] += 1
        self.detail.append((field, t, v))
        return text


# ------------------------------------------------------------------ 양식 형식별 채우기
_TOK = re.compile(r"(<[^>]+>)")


def fill_xml(xml: str, f: Filler, count: bool = True) -> str:
    """XML 글자 조각을 이어 '{{…}}' 를 찾는다 — 워드·한글이 칸 이름을 여러 덩어리로 나눠 저장해도 찾음.
    칸이 여러 덩어리에 걸치면 첫 덩어리에 모으고 나머지 덩어리 글자는 비운다(그 칸 안의 글꼴 차이만 사라짐)."""
    toks = _TOK.split(xml)
    texts = [i for i in range(0, len(toks), 2)]
    k = 0
    while k < len(texts):
        i = texts[k]
        t = toks[i]
        last = t.rfind("{{")
        if last >= 0 and "}}" not in t[last:]:
            buf, used = t, [i]
            for j in texts[k + 1:k + 40]:
                buf += toks[j]
                used.append(j)
                if "}}" in toks[j]:
                    break
            if "}}" in buf[last:]:
                toks[used[0]] = buf
                for j in used[1:]:
                    toks[j] = ""
        k += 1
    def rep(m):
        field = html.unescape(m.group(1))
        return html.escape(f.value(field) if count else _mute(f, field), quote=False)
    for i in texts:
        if "{{" in toks[i]:
            toks[i] = _PH.sub(rep, toks[i])
    return "".join(toks)


def fill_zipx(src: str, dst: str, f: Filler):
    with zipfile.ZipFile(src) as zs, zipfile.ZipFile(dst, "w") as zd:
        for info in zs.infolist():
            data = zs.read(info.filename)
            name = info.filename
            if name.endswith((".xml", ".rels", ".hpf")) or name == "Preview/PrvText.txt":
                try:
                    s = data.decode("utf-8")
                except UnicodeDecodeError:
                    s = None
                if s is not None and "{{" in s:
                    # 정답 수는 본문만 센다 (문서 속성·미리보기 글자는 같은 값을 넣되 세지 않음)
                    count = not (name.startswith("docProps/") or name.startswith("Preview/") or name.endswith(".rels"))
                    s = fill_xml(s, f, count) if name.endswith((".xml", ".hpf")) else _PH.sub(lambda m: _mute(f, m.group(1)), s)
                    data = s.encode("utf-8")
            zi = zipfile.ZipInfo(name, (2026, 12, 4, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            zd.writestr(zi, data)


def _mute(f: Filler, field: str) -> str:
    """같은 값을 넣되 정답 수에는 세지 않음 (문서 속성·미리보기 글자)"""
    field = field.strip()
    if field not in f.vals:
        tmp = Filler(f.r, f.mapping, f.form)
        tmp.value(field)
        f.vals[field] = tmp.vals[field]
    v = f.vals[field]
    return v if isinstance(v, str) else v[0]


def _read_text(p: str):
    raw = open(p, "rb").read()
    for enc in ("utf-8-sig", "cp949", "utf-16"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise FormError(f"'{os.path.basename(p)}': 글자 인코딩을 알 수 없음")


def fill_text(src: str, dst: str, f: Filler):
    s, enc = _read_text(src)
    with open(dst, "w", encoding=enc, newline="") as fh:
        fh.write(_PH.sub(lambda m: f.value(m.group(1)), s))


def count_fields(path: str) -> int:
    ext = os.path.splitext(path)[1].lower()
    if ext in ZIPX:
        with zipfile.ZipFile(path) as z:
            return sum(len(_PH.findall(re.sub(r"<[^>]+>", "", z.read(n).decode("utf-8", "ignore"))))
                       for n in z.namelist() if n.endswith(".xml") and not n.startswith(("docProps/", "Preview/")))
    return len(_PH.findall(_read_text(path)[0]))


# ------------------------------------------------------------------ 시료 만들기
def load_mapping(path):
    out = {}
    if not path:
        return out
    with open(path, encoding="utf-8-sig") as fh:
        for row in csv.reader(fh):
            if len(row) < 2 or not row[0].strip() or row[0].strip() in ("칸 이름", "칸이름"):
                continue
            kind = row[1].strip()
            kind = NAMES.get(_key(kind), kind)
            if kind.split(":")[0] not in {k.split(":")[0] for k in GEN}:
                raise FormError(f"대응표: '{row[0]}' 의 항목 '{row[1]}' 을 모름 (python tools/blind/fill_forms.py names)")
            out[_key(row[0])] = kind
    return out


def _doc(title, n, f: Filler):
    lines = [(fld, [(t, 0, len(v), v)]) for fld, t, v in f.detail]
    d = mb.Doc(title, "txt", not f.answers, lines, n, f.traps)
    return d


def _fit_xlsx(src, dst):
    import openpyxl
    from openpyxl.utils import get_column_letter
    wb = openpyxl.load_workbook(src)
    for ws in wb.worksheets:
        widths = {}
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None:
                    n = sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(c.value))
                    widths[c.column] = max(widths.get(c.column, 0), n)
        for col, n in widths.items():
            ws.column_dimensions[get_column_letter(col)].width = n + 4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.page_setup.orientation = "landscape"
    wb.save(dst)


def _pdf(paths, outdir):
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe or not paths:
        return False
    prof = tempfile.mkdtemp()
    try:
        subprocess.run([exe, f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", "pdf", "--outdir", outdir, *paths],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=1800)
    finally:
        shutil.rmtree(prof, ignore_errors=True)
    return True


def make(forms_dir, out, variants=20, seed=20261205, mapping=None, pdf_ratio=0.3, wrap_ratio=0.15):
    mp = load_mapping(mapping)
    forms = sorted(p for p in os.listdir(forms_dir) if os.path.splitext(p)[1].lower() in ZIPX | TEXT)
    skipped = sorted(p for p in os.listdir(forms_dir) if p not in forms and not p.startswith("."))
    if not forms:
        raise FormError("양식 폴더에 지원하는 양식(hwpx·docx·xlsx·pptx·txt·csv 등)이 없음")
    for p in forms:
        if count_fields(os.path.join(forms_dir, p)) == 0:
            raise FormError(f"'{p}': '{{{{칸 이름}}}}' 표시가 하나도 없음")
    base = os.path.join(out, "BMT_시료")
    if os.path.exists(base):
        shutil.rmtree(base)
    key = mb.Key(base)
    stage = tempfile.mkdtemp(prefix="blind_")
    made = []                                          # (경로, Doc)
    for fi, form in enumerate(forms):
        stem, ext = os.path.splitext(form)
        ext = ext.lower()
        for v in range(variants):
            r = random.Random(f"{seed}:{form}:{v}")
            f = Filler(r, mp, form)
            dst = os.path.join(base, "01_양식", f"{stem}_{v + 1:03d}{ext}")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            (fill_zipx if ext in ZIPX else fill_text)(os.path.join(forms_dir, form), dst, f)
            d = _doc(stem, v, f)
            key.add(dst, [("", d)], f"블라인드 양식 '{stem}'", fmt=FMT.get(ext, ext.lstrip(".")))
            made.append((dst, d))
    # 일부를 PDF 로 (워드·엑셀·파워포인트 — LibreOffice)
    rr = random.Random(f"{seed}:mix")
    pick = [m for m in made if os.path.splitext(m[0])[1].lower() in (".docx", ".xlsx", ".pptx") and rr.random() < pdf_ratio]
    if pick:
        conv = os.path.join(stage, "pdf")
        os.makedirs(conv)
        srcs = []
        for p, _ in pick:
            if p.lower().endswith(".xlsx"):          # 엑셀은 열 너비대로 인쇄돼 긴 값이 잘림 → 복사본의 열을 넓히고 쪽 너비에 맞춤
                q = os.path.join(stage, "xl", os.path.basename(p))
                os.makedirs(os.path.dirname(q), exist_ok=True)
                _fit_xlsx(p, q)
                srcs.append(q)
            else:
                srcs.append(p)
        if not _pdf(srcs, conv):
            print(f"※ LibreOffice 가 없어 PDF 변환 {len(srcs)}개를 건너뜀 — PDF 시료가 필요하면 LibreOffice 를 설치하고 다시 만들어 주세요")
        for p, d in pick:
            got = os.path.join(conv, os.path.splitext(os.path.basename(p))[0] + ".pdf")
            if os.path.exists(got):
                dst = os.path.join(base, "02_PDF", os.path.basename(got))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy(got, dst)
                key.add(dst, [("", d)], f"블라인드 양식 '{d.title}' (PDF 변환)", fmt="PDF(글자)")
    # 일부를 압축·메일 첨부로 (원래 파일은 그대로 두고 복사본을 묶음)
    pool = [m for m in made if rr.random() < wrap_ratio]
    for i in range(0, len(pool), 3):
        grp = pool[i:i + 3]
        if i // 3 % 2 == 0:
            dst = os.path.join(base, "03_압축", f"양식묶음_{i // 3 + 1:03d}.zip")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
                for p, _ in grp:
                    z.write(p, os.path.basename(p))
            key.add(dst, [(os.path.basename(p), d) for p, d in grp], "블라인드 양식 묶음(zip)", fmt="zip")
        else:
            dst = os.path.join(base, "04_전자우편", f"양식메일_{i // 3 + 1:03d}.eml")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            body = mb.Doc("자료 송부", "txt", True, [("첨부 자료를 확인 부탁드립니다.", [])], 0)
            mb.w_eml(dst, body, [p for p, _ in grp])
            hdr = mb.Doc("메일 머리글(보낸·받는 사람)", "txt", False,
                         [(f"From: {mb.SENDER}", [("email", 6, 6 + len(mb.SENDER), mb.SENDER)]),
                          (f"To: {mb.RECEIVER}", [("email", 4, 4 + len(mb.RECEIVER), mb.RECEIVER)])], 0)
            key.add(dst, [("머리글", hdr)] + [(os.path.basename(p), d) for p, d in grp], "블라인드 양식 메일 첨부", fmt="전자우편(eml)")
    shutil.rmtree(stage, ignore_errors=True)
    finish(out, key, seed, " ".join(["python", "tools/blind/fill_forms.py", "make", "<양식 폴더>", "<출력 폴더>",
                                     f"--variants {variants}", f"--seed {seed}"] + (["--mapping <대응표>"] if mapping else [])
                                    + [f"--pdf-ratio {pdf_ratio}", f"--wrap-ratio {wrap_ratio}"]),
           {"forms": len(forms), "variants": variants, "skipped_forms": skipped})
    return key


def finish(out, key, seed, command, extra):
    meta = mb.run_meta(seed, key)
    meta.update(extra)
    with open(os.path.join(out, "정답.json"), "w", encoding="utf-8") as fh:
        json.dump({"seed": seed, "edition": "C단계 블라인드", "meta": meta,
                   "files": {k: {x: v.get(x) for x in ("fmt", "intent", "counts", "locked", "neg", "expect", "traps")}
                             for k, v in key.files.items()}, "pi_scan_reference": None}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "정답상세.json"), "w", encoding="utf-8") as fh:
        json.dump({k: v["detail"] for k, v in key.files.items()}, fh, ensure_ascii=False)
    mb.write_answer(out, key, None, 0.0, meta)
    import verify5
    n, summary = verify5.verify(out, command)
    c = collections.Counter()
    for v in key.files.values():
        c.update({t: x for t, x in v["counts"].items()})
    print(f"시료 {len(key.files):,}개 · 정답 {sum(c.values()):,}개 (" + ", ".join(f"{mb.TYPE_NAME.get(t, t)} {x}" for t, x in c.most_common()) + ")")
    print(f"함정 {sum(sum((v.get('traps') or {}).values()) for v in key.files.values()):,}개 · 무결성 문제 {n}건 (무결성검사.txt)")
    if extra.get("skipped_forms"):
        print(f"※ 지원하지 않아 건너뛴 양식 {len(extra['skipped_forms'])}개 — hwp·doc 등은 hwpx·docx 로 저장해 주세요")
    return n


def load_key(out):
    a = json.load(open(os.path.join(out, "정답.json"), encoding="utf-8"))
    det = json.load(open(os.path.join(out, "정답상세.json"), encoding="utf-8"))
    key = mb.Key(os.path.join(out, "BMT_시료"))
    for k, v in a["files"].items():
        key.files[k] = dict(v, detail=[tuple(x) for x in det.get(k, [])], inner_counts={}, docs=[], traps=v.get("traps") or {})
    return key, a


def add_scans(out, scans_dir):
    """인쇄해 찍은 파일(<원래 이름>_스캔.<pdf|jpg|png>)에 원래 파일의 정답을 붙인다."""
    key, a = load_key(out)
    by_stem = {os.path.splitext(os.path.basename(k))[0]: k for k in key.files if k.startswith(("01_양식/", "02_PDF/"))}
    added, unknown = 0, []
    for fn in sorted(os.listdir(scans_dir)):
        stem, ext = os.path.splitext(fn)
        if not stem.endswith("_스캔") or ext.lower() not in (".pdf", ".jpg", ".jpeg", ".png"):
            unknown.append(fn)
            continue
        src = by_stem.get(stem[:-3])
        if src is None:
            unknown.append(fn)
            continue
        dst = os.path.join(out, "BMT_시료", "05_실물스캔", fn)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(scans_dir, fn), dst)
        info = key.files[src]
        rel = key.rel(dst)
        key.files[rel] = dict(info, intent=info["intent"] + " (인쇄해 실물 스캔)",
                              fmt=("PDF(이미지) 실물 스캔" if ext.lower() == ".pdf" else f"이미지({ext.lower().lstrip('.').replace('jpeg', 'jpg')}) 실물 스캔"),
                              expect="글자 인식(OCR) 결과에 따라 일부 차이가 날 수 있음")
        added += 1
    print(f"실물 스캔 {added}개 등록" + (f", 이름이 맞지 않아 뺀 파일 {len(unknown)}개: " + ", ".join(unknown[:10]) if unknown else ""))
    return finish(out, key, a["seed"], "python tools/blind/fill_forms.py add-scans <출력 폴더> <스캔 폴더>", {k: v for k, v in a["meta"].items()
                                                                                                      if k in ("forms", "variants", "skipped_forms")})


def names():
    print("기본으로 알아듣는 칸 이름 (띄어쓰기 무시, 뒤에 _1·_2 처럼 번호를 붙여도 됨)")
    for k, v in NAMES.items():
        print(f"  {k:10s} → {mb.TYPE_NAME.get(GEN[v][0], GEN[v][0])}" + (f" ({v.split(':')[1]})" if ":" in v else ""))
    print("\n모양 고르기: {{칸 이름:모양}} — " + ", ".join(sorted(k for k in GEN if ":" in k)))
    print("함정(개인정보 아닌 번호): {{함정:######-#######}} — # 숫자, A 영문 대문자, 나머지 그대로")
    print("대응표(UTF-8 CSV): 칸 이름,항목  예) 보호자연락처,휴대전화")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("forms")
    m.add_argument("out")
    m.add_argument("--variants", type=int, default=20)
    m.add_argument("--seed", type=int, default=20261205)
    m.add_argument("--mapping")
    m.add_argument("--pdf-ratio", type=float, default=0.3)
    m.add_argument("--wrap-ratio", type=float, default=0.15)
    s = sub.add_parser("add-scans")
    s.add_argument("out")
    s.add_argument("scans")
    sub.add_parser("names")
    a = ap.parse_args()
    try:
        if a.cmd == "names":
            names()
            return 0
        if a.cmd == "make":
            os.makedirs(a.out, exist_ok=True)
            make(a.forms, a.out, a.variants, a.seed, a.mapping, a.pdf_ratio, a.wrap_ratio)
        else:
            add_scans(a.out, a.scans)
    except FormError as e:
        print("멈춤:", e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
