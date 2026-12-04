"""BMT 시료 5판 — A단계 (2026-12-04 사용자 승인, D-158).

    python3 tools/bmt/make_bmt.py <출력 폴더> --edition 5 [--seed 20261204] [--no-reference]

- 4판(make_bmt.build)은 재현을 위해 그대로 두고, 5판은 형식·구간마다 목표 개수를 정해 만든다.
- 목표: 약 2,300개(한글 hwp 300개는 B단계 — Windows 한글로 따로 만듦). 모든 값은 씨앗값으로 지어낸 합성 값.
- 문장 틀: 4판 틀(기준선 31종) + 드문 항목 보강 틀 + 함정 틀. **A단계 틀은 PI-Scan 개발 쪽이 만든 것이라 블라인드가 아님**
  (블라인드 세트는 C단계 — 다른 사람이 쓴 양식으로 만들고 결과로 규칙을 고치지 않음).
- 함정: 개인정보가 아닌 번호(바코드·로트·접수·운송장·내부망 IP·가린 값 등)를 모든 형식에 심고, 파일마다 종류별 개수를 정답에 적는다.
"""
from __future__ import annotations

import collections
import gzip
import io
import os
import random
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

import make_bmt as mb
from make_bmt import (Doc, Key, SENDER, RECEIVER, TRAP_KINDS, corpus, fill, render_image, soffice_convert, w_csv, w_docx,
                      w_eml, w_html, w_hwpx, w_img_pdf, w_json, w_md, w_pdf, w_pptx, w_rtf, w_txt, w_xls, w_xlsx, w_xml)

EDITION = 5

# 폴더별 목표 개수 (사용자 승인 배분안 — 03 의 hwp 300개는 B단계)
TARGET = {"01_텍스트": 450, "02_오피스": 450, "03_한글_RTF": 200, "04_PDF": 285, "05_이미지": 200, "06_전자우편": 100,
          "07_압축": 150, "08_확장자변조": 150, "09_오탐함정": 300}

# ------------------------------------------------------------------ 5판 문장 틀 (A단계 — 블라인드 아님)
# 드문 항목 보강: 운전면허·여권·카드·일반전화·계좌·외국인등록번호·사람 연결 IP 가 시료마다 300개 이상 되게
POS5 = {
    "운전 자격 확인 명단": ("csv", [
        "성명|운전면허번호|차종|연락처",
        "{P:name}|{P:driver}|1종 보통|{P:mobile}", "{P:name}|{P:driver_region}|2종 보통|{P:tel}",
        "{P:name}|{P:driver}|1종 대형|{P:mobile_nohy}", "{P:name}|{P:driver_region}|1종 보통|{P:tel_051}",
    ]),
    "출장자 여권 대장": ("csv", [
        "성명|여권번호|출장지|비상연락처",
        "{P:name}|{P:passport}|베트남|{P:mobile}", "{P:name}|{P:passport_new}|미국|{P:tel}",
        "{P:name}|{P:passport}|독일|{P:mobile_dot}", "{P:name}|{P:passport_new}|일본|{P:tel_070}",
    ]),
    "법인카드 사용자 등록": ("csv", [
        "사용자|카드번호|사무실 전화|휴대전화",
        "{P:name}|{P:card}|{P:tel}|{P:mobile}", "{P:name}|{P:card_nosep}|{P:tel_070}|{P:mobile}",
        "{P:name}|{P:card_sp}|{P:tel}|{P:mobile_sp}", "{P:name}|{P:card_amex}|{P:tel_051}|{P:mobile}",
    ]),
    "부서 비상 연락망": ("txt", [
        "부서 비상 연락망 ({F:date} 기준)",
        "팀장 {P:name} 사무실 {P:tel} 자택 {P:tel} 휴대 {P:mobile}",
        "담당 {P:name} 사무실 {P:tel_070} 휴대 {P:mobile}",
        "담당 {P:name} 자택 {P:tel_051}, 메일 {P:email}",
        "야간 당직 {P:name} 연락처 {P:tel}",
    ]),
    "환급금 계좌 신청 명단": ("csv", [
        "성명|환급 계좌|연락처|비고",
        "{P:name}|{P:acc_bank}|{P:mobile}|정상", "{P:name}|{P:acc_bank}|{P:mobile}|정상",
        "{P:name}|{P:acc_bank}|{P:tel}|재신청", "{P:name}|{P:acc_bank}|{P:mobile}|정상",
    ]),
    "원격 접속 기록": ("txt", [
        "{F:isodate} {F:time}:05 VPN connect user=kim{F:count} src={P:ip}",
        "{F:isodate} {F:time}:18 VPN connect user=lee{F:count} src={P:ip}",
        "{F:isodate} {F:time}:27 접속자 계정 park{F:count} 접속 IP {P:ip}",
        "{F:isodate} {F:time}:40 login fail account=choi{F:count} from {P:ip}",
        "{F:isodate} {F:time}:52 internal health check {F:privip} ok",
    ]),
    "외국인 유학생 체류 확인": ("txt", [
        "유학생 체류 확인서", "성명 {P:name_en}", "외국인등록번호 {P:frn}", "여권번호 {P:passport_new}",
        "연락처 {P:mobile}", "보증인 외국인등록번호 {P:frn}", "발급일 {F:date}",
    ]),
    "카드 분실 신고 접수": ("txt", [
        "카드 분실 신고 접수 ({F:date})", "신고인 {P:name}, 연락처 {P:mobile}",
        "분실 카드 {P:card}, 대체 카드 {P:card_nosep}", "자택 전화 {P:tel}, 접수번호 {F:recvno}",
    ]),
}
# 함정 틀: 개인정보 없음 (검출되면 모두 오탐). 날짜형 로트는 새 체계 주민번호와 모양이 같아 PI-Scan 도 '의심'으로 남길 수 있음(D-157)
NEG5 = {
    "물류 송장 대장 (함정)": ("csv", [
        "주문번호|운송장번호|상품 바코드|수량",
        "{F:order16}|{F:invoice}|{F:ean13}|{F:count}", "{F:order16}|{F:invoice}|{F:ean13}|{F:count}",
        "{F:order16}|{F:invoice}|{F:ean13}|{F:count}", "{F:order16}|{F:invoice}|{F:ean13}|{F:count}",
    ]),
    "공고·접수 대장 (함정)": ("txt", [
        "공고 {F:pubno} 접수 현황", "민원 접수번호 {F:recvno}", "문서번호 {F:docno}", "승인번호 {F:approval}",
        "대표번호 {F:tel_rep}", "총 집행액 {F:money_big}",
    ]),
    "시스템 설정 상수 (함정)": ("txt", [
        "server.host={F:privip}", "server.port={F:port}", "build.version={F:ver4}", "instance.id={F:uuid}",
        "checksum={F:sha}", "backup.host={F:privip}",
    ]),
    "로트 관리 대장 (함정)": ("csv", [
        "품목|로트번호|제조일자|수량",
        "시약 A|{F:lot13}|{F:isodate}|{F:count}", "시약 B|{F:lotdate}|{F:isodate}|{F:count}",
        "시약 C|{F:lot13}|{F:isodate}|{F:count}", "시약 D|{F:lotdate}|{F:isodate}|{F:count}",
    ]),
    "가림 처리 명부 (함정)": ("csv", [
        "성명|주민등록번호|휴대전화|카드|이메일",
        "{F:mask_name}|{F:mask_rrn}|{F:mask_mobile}|{F:mask_card}|{F:mask_email}",
        "{F:mask_name}|{F:mask_rrn}|{F:mask_mobile}|{F:mask_card}|{F:mask_email}",
        "{F:mask_name}|{F:mask_rrn}|{F:mask_mobile}|{F:mask_card}|{F:mask_email}",
    ]),
    "법인 등기 현황 (함정)": ("txt", [
        "법인 등기 현황", "(주)가나정보 법인등록번호 {F:corp}, 사업자등록번호 {F:bizno}",
        "(재)다라연구원 법인등록번호 {F:corp}", "마바데이터(주) 사업자등록번호 {F:bizno}, 대표번호 {F:telrep2}",
    ]),
    "제품 일련번호 목록 (함정)": ("csv", [
        "모델명|일련번호|ISBN|계정과목",
        "PX-100|{F:serial}|{F:isbn}|{F:acct_code}", "PX-200|{F:serial}|{F:isbn}|{F:acct_code}",
        "QZ-10|{F:serial}|{F:isbn}|{F:acct_code}",
    ]),
}
BOOST = set(POS5)          # 드문 항목 보강 틀은 두 번씩 돌린다


def _traps(line: str) -> collections.Counter:
    return collections.Counter(k for kind, k in corpus._PH.findall(line) if kind == "F" and k in TRAP_KINDS)


class Pool:
    """틀마다 변형 번호를 올려 가며 새 문서를 만든다 (같은 씨앗값이면 같은 차례·같은 값)."""

    def __init__(self, seed: int):
        self.seed = seed
        self.n = collections.Counter()
        self.tpl = {}
        for neg, table in ((True, corpus.NEG), (True, mb.NEG_X), (True, NEG5),
                           (False, corpus.POS), (False, mb.POS_X), (False, POS5)):
            for title, (fmt, lines) in table.items():
                self.tpl[title] = (fmt, lines, neg)
        self.order = collections.defaultdict(int)

    def make(self, title: str) -> Doc:
        fmt, lines, neg = self.tpl[title]
        n = self.n[title]
        self.n[title] += 1
        r = random.Random(f"{self.seed}:e5:{title}:{n}")
        traps = collections.Counter()
        for ln in lines:
            traps.update(_traps(ln))
        return Doc(title, fmt, neg, [fill(ln, r) for ln in lines], n, traps)

    def titles(self, neg: bool, fmt=None, maxlines=None, trap_only=False):
        out = []
        for t, (f, lines, ng) in self.tpl.items():
            if ng != neg or (fmt and f != fmt) or (maxlines and len(lines) > maxlines):
                continue
            if trap_only and "(함정)" not in t:
                continue
            out += [t, t] if (not neg and t in BOOST) else [t]
        return out

    def take(self, neg: bool, fmt=None, maxlines=None, trap_only=False) -> Doc:
        key = (neg, fmt, maxlines, trap_only)
        ts = self.titles(neg, fmt, maxlines, trap_only)
        t = ts[self.order[key] % len(ts)]
        self.order[key] += 1
        return self.make(t)


# ------------------------------------------------------------------ 5판 새 형식 쓰기
def w_utf16(p, d):
    w_txt(p, d, "utf-16")


def w_props(p, d):
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(f"# {d.title}\n" + "".join(f"line{i + 1}={t}\n" for i, t in enumerate(d.texts())))


def w_ini(p, d):
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("[문서]\n" + f"title = {d.title}\n" + "".join(f"line{i + 1} = {t}\n" for i, t in enumerate(d.texts())))


def _ts(i, ms_sep):
    s = 1 + i * 3
    return f"00:{s // 60:02d}:{s % 60:02d}{ms_sep}000 --> 00:{(s + 2) // 60:02d}:{(s + 2) % 60:02d}{ms_sep}000"


def w_srt(p, d):
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("".join(f"{i + 1}\n{_ts(i, ',')}\n{t}\n\n" for i, t in enumerate(d.texts())))


def w_vtt(p, d):
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("WEBVTT\n\n" + "".join(f"{_ts(i, '.')}\n{t}\n\n" for i, t in enumerate(d.texts())))


QUALITY = [("", {}), ("_흐림", {"noise": True}), ("_저해상도", {"scale": 0.6}), ("_기울어짐", {"rotate": 2.0, "noise": True})]


def w_image(p, d, **kw):
    im = render_image(d, **kw)
    low = p.lower()
    if low.endswith((".jpg", ".jpeg")):
        im.save(p, "JPEG", quality=85)
    elif low.endswith(".webp"):
        im.save(p, "WEBP", quality=85)
    elif low.endswith((".tif", ".tiff")):
        im.save(p, "TIFF", compression="tiff_lzw")
    else:
        im.save(p)


def w_pdf_multi(p, docs):
    """여러 문서를 쪽마다 이은 글자 PDF"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    kr = mb._pdf_font()
    c = canvas.Canvas(p, pagesize=A4)
    for d in docs:
        y = 800
        c.setFont(kr, 14)
        c.drawString(50, y, d.title)
        y -= 30
        c.setFont(kr, 9.5)
        for t in d.texts():
            c.drawString(50, y, t.replace("|", "   ") if d.fmt == "csv" else t)
            y -= 17
        c.showPage()
    c.save()


def _safe(t: str) -> str:
    return t.replace("/", "·").replace(" ", "_").replace("(", "").replace(")", "")


# ------------------------------------------------------------------ 시료 만들기
def build5(out: str, seed: int, big_mb: int = 60) -> Key:
    base = os.path.join(out, "BMT_시료")
    if os.path.exists(base):
        shutil.rmtree(base)
    stage = tempfile.mkdtemp(prefix="bmt5_stage_")
    key = Key(base)
    pool = Pool(seed)
    seq = collections.Counter()

    def D(*p):
        q = os.path.join(base, *p)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        return q

    def name(d, ext, tag=""):
        return f"{_safe(d.title)}_{d.n + 1}{tag}" + (f".{ext}" if ext else "")

    def S(*p):
        q = os.path.join(stage, *p)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        return q

    def add(folder, p, docs, intent, fmt, **kw):
        key.add(p, docs, intent, fmt=fmt, **kw)
        seq[folder] += 1

    def ratio_neg(i, every=3):
        return i % every == every - 1                  # 셋 중 하나는 함정(음성) 문서

    # 01 텍스트 450 — 글 문서 12가지 형식, 표 문서 5가지 형식
    tfmts = [("txt", w_txt, "텍스트(UTF-8)", ""), ("txt", lambda p, d: w_txt(p, d, "cp949"), "텍스트(EUC-KR/CP949)", "_cp949"),
             ("txt", w_utf16, "텍스트(UTF-16)", "_utf16"), ("log", w_txt, "로그", ""), ("md", w_md, "마크다운", ""),
             ("html", w_html, "HTML", ""), ("json", w_json, "JSON", ""), ("xml", w_xml, "XML", ""),
             ("properties", w_props, "properties", ""), ("ini", w_ini, "ini", ""), ("srt", w_srt, "자막(srt)", ""),
             ("vtt", w_vtt, "자막(vtt)", "")]
    cfmts = [("csv", w_csv, "CSV(UTF-8)", ""), ("csv", lambda p, d: w_csv(p, d, "cp949"), "CSV(CP949)", "_cp949"),
             ("tsv", lambda p, d: w_csv(p, d, delim="\t"), "TSV", ""), ("html", w_html, "HTML 표", ""),
             ("json", w_json, "JSON 배열", "")]
    for i in range(270):                                # 글 문서 270 = 12형식 × 22~23
        ext, fn, what, tag = tfmts[i % len(tfmts)]
        d = pool.take(ratio_neg(i // len(tfmts)), "txt")
        p = D("01_텍스트", name(d, ext, tag))
        fn(p, d)
        add("01_텍스트", p, [("", d)], f"{what} 기본 검출", what)
    for i in range(180):                                # 표 문서 180 = 5형식 × 36
        ext, fn, what, tag = cfmts[i % len(cfmts)]
        d = pool.take(ratio_neg(i // len(cfmts)), "csv")
        p = D("01_텍스트", name(d, ext, tag))
        fn(p, d)
        add("01_텍스트", p, [("", d)], f"{what} 기본 검출", what)

    # 02 오피스 450 — docx 90·xlsx 60·xls 40·pptx 60 + LibreOffice 변환 doc·ppt·odt·ods·odp 각 40
    for i in range(90):
        d = pool.take(ratio_neg(i))
        k = i % 3
        p = D("02_오피스", name(d, "docx", ("", "_머리글바닥글", "_표")[k]))
        w_docx(p, d, corners=(k == 1))
        add("02_오피스", p, [("", d)], ("워드 본문", "워드 머리글·바닥글에 일부", "워드 본문·표")[k], "워드(docx)")
    for i in range(60):
        if i % 4 == 3:                                  # 여러 시트
            ds = [pool.take(False, "csv"), pool.take(True, "csv"), pool.take(False)]
            p = D("02_오피스", name(ds[0], "xlsx", "_여러시트"))
            w_xlsx(p, ds)
            add("02_오피스", p, [(f"시트 {j + 1}", x) for j, x in enumerate(ds)], "엑셀 여러 시트", "엑셀(xlsx)")
            continue
        d = pool.take(ratio_neg(i), "csv" if i % 2 == 0 else None)
        p = D("02_오피스", name(d, "xlsx"))
        w_xlsx(p, [d])
        add("02_오피스", p, [("", d)], "엑셀 표", "엑셀(xlsx)")
    for i in range(40):
        d = pool.take(ratio_neg(i), "csv")
        p = D("02_오피스", name(d, "xls"))
        w_xls(p, d)
        add("02_오피스", p, [("", d)], "엑셀 구형(xls)", "엑셀(xls)")
    for i in range(60):
        d = pool.take(ratio_neg(i))
        k = i % 3
        p = D("02_오피스", name(d, "pptx", ("", "_메모", "_표")[k]))
        w_pptx(p, d, notes=(k == 1))
        add("02_오피스", p, [("", d)], ("파워포인트 본문", "파워포인트(마지막 줄은 발표자 메모)", "파워포인트")[k], "파워포인트(pptx)")
    legacy = {"doc": ("docx", "doc:MS Word 97"), "odt": ("docx", "odt"), "ppt": ("pptx", "ppt"), "odp": ("pptx", "odp"),
              "ods": ("xlsx", "ods")}
    conv = S("conv", "x")[:-2]
    for kind, (src_ext, filt) in legacy.items():
        srcs, docs_ = [], []
        for i in range(40):
            d = pool.take(ratio_neg(i), "csv" if kind == "ods" else None)
            src = S(f"lg_{kind}", f"{kind}_{i:03d}.{src_ext}")
            if src_ext == "docx":
                w_docx(src, d)
            elif src_ext == "pptx":
                w_pptx(src, d)
            else:
                w_xlsx(src, [d])
            srcs.append(src)
            docs_.append(d)
        soffice_convert(srcs, filt, conv)
        for src, d in zip(srcs, docs_):
            got = os.path.join(conv, os.path.splitext(os.path.basename(src))[0] + "." + kind)
            if os.path.exists(got):
                p = D("02_오피스", name(d, kind, "_구형" if kind in ("doc", "ppt") else ""))
                shutil.copy(got, p)
                add("02_오피스", p, [("", d)], f"{kind} 형식(LibreOffice 변환)", kind)

    # 03 한글·RTF 200 — hwpx 150, rtf 50 (hwp 300 은 B단계)
    for i in range(150):
        d = pool.take(ratio_neg(i))
        p = D("03_한글_RTF", name(d, "hwpx"))
        w_hwpx(p, d)
        add("03_한글_RTF", p, [("", d)], "한글 HWPX", "한글(hwpx)")
    for i in range(50):
        d = pool.take(ratio_neg(i))
        p = D("03_한글_RTF", name(d, "rtf"))
        w_rtf(p, d)
        add("03_한글_RTF", p, [("", d)], "RTF", "RTF")

    # 04 PDF 285 — 글자 150 + 여러 문서 50 + 스캔 80 + 암호 5
    for i in range(150):
        d = pool.take(ratio_neg(i))
        p = D("04_PDF", name(d, "pdf"))
        w_pdf(p, d)
        add("04_PDF", p, [("", d)], "글자 PDF", "PDF(글자)")
    for i in range(50):
        ds = [pool.take(j == 2) for j in range(3 + i % 2)]
        p = D("04_PDF", f"묶음문서_{i + 1:02d}_{len(ds)}쪽.pdf")
        w_pdf_multi(p, ds)
        add("04_PDF", p, [(f"{j + 1}쪽", x) for j, x in enumerate(ds)], "여러 문서를 이은 글자 PDF(쪽마다 문서)", "PDF(글자)")
    for i in range(80):
        n = 1 + i % 5
        ds = [pool.take(i % 4 == 3 and j == n - 1, maxlines=10) for j in range(n)]     # 넷 중 하나는 마지막 쪽이 함정
        p = D("04_PDF", f"스캔본_{i + 1:02d}_{n}쪽.pdf")
        w_img_pdf(p, ds)
        add("04_PDF", p, [(f"{j + 1}쪽", x) for j, x in enumerate(ds)], "스캔(이미지) PDF — 글자 인식 필요", "PDF(이미지)",
            expect="글자 인식(OCR) 결과에 따라 일부 차이가 날 수 있음")
    for i in range(5):
        d = pool.take(False)
        p = D("04_PDF", "암호", name(d, "pdf", "_암호"))
        w_pdf(p, d, encrypt="bmt-sample-0000")
        add("04_PDF", p, [("", d)], "암호 PDF", "PDF(암호)", locked=True, expect="열 수 없음(암호)으로 표시되면 정상")

    # 05 이미지 200 — png·jpg·bmp·tif·webp × 품질 4단계 × 10 (그중 30장은 함정)
    exts = ["png", "jpg", "bmp", "tif", "webp"]
    for i in range(200):
        ext = exts[i % 5]
        tag, kw = QUALITY[(i // 5) % 4]
        d = pool.take(i % 20 in (3, 9, 16), maxlines=10)
        p = D("05_이미지", name(d, ext, tag))
        w_image(p, d, **kw)
        add("05_이미지", p, [("", d)], "이미지 속 글자" + (f" ({tag[1:]})" if tag else ""), f"이미지({ext})",
            expect="글자 인식(OCR) 결과에 따라 일부 차이가 날 수 있음")

    # 06 전자우편 100 — 본문 + 첨부 0~3개(docx·xlsx·pdf·hwpx·txt·csv·zip), 30통은 함정 본문
    hdr = Doc("메일 머리글(보낸·받는 사람)", "txt", False,
              [(f"From: {SENDER}", [("email", 6, 6 + len(SENDER), SENDER)]),
               (f"To: {RECEIVER}", [("email", 4, 4 + len(RECEIVER), RECEIVER)])], 0)
    att_kinds = ["docx", "xlsx", "pdf", "hwpx", "txt", "csv", "zip"]
    for i in range(100):
        body = pool.take(i % 10 in (2, 5, 8))
        members = [("머리글", hdr), ("본문", body)]
        atts = []
        for j in range(i % 4):
            kind = att_kinds[(i + j * 3) % len(att_kinds)]
            d = pool.take((i + j) % 3 == 2)
            a = S(f"mail{i}", f"첨부{j + 1}_" + name(d, kind if kind != "zip" else "zip"))
            if kind == "docx":
                w_docx(a, d)
            elif kind == "xlsx":
                w_xlsx(a, [d])
            elif kind == "pdf":
                w_pdf(a, d)
            elif kind == "hwpx":
                w_hwpx(a, d)
            elif kind == "txt":
                w_txt(a, d)
            elif kind == "csv":
                w_csv(a, d)
            else:
                inner = S(f"mail{i}z{j}", name(d, "docx"))
                w_docx(inner, d)
                with zipfile.ZipFile(a, "w", zipfile.ZIP_DEFLATED) as z:
                    z.write(inner, os.path.basename(inner))
            atts.append(a)
            members.append((os.path.basename(a), d))
        p = D("06_전자우편", f"메일_{i + 1:03d}_{_safe(body.title)}.eml")
        w_eml(p, body, atts)
        add("06_전자우편", p, members, f"전자우편 본문 + 첨부 {len(atts)}개", "전자우편(eml)")

    # 07 압축 150
    build_archives(D, S, add, pool, name)

    # 08 확장자 변조 150 — 바깥 100 + 압축·첨부 안쪽 50
    build_spoofs(D, S, add, pool, name, hdr)

    # 09 오탐 함정 300 — 개인정보 없는 문서만, 모든 형식에
    build_traps(D, S, add, pool, name)

    # 10 대용량
    mb.big_csv(D("10_대용량", "회원명부_10만행.csv"), key, seed, 100_000)
    mb.big_xlsx(D("10_대용량", "주문명세_3만행.xlsx"), key, seed, 30_000)
    mb.big_xlsx(D("10_대용량", "주문명세_5만행.xlsx"), key, seed + 1, 50_000)
    mb.big_txt(D("10_대용량", f"서버로그_{big_mb}MB.log"), key, seed, big_mb,
               [pool.make(t) for t in ("설정 파일", "기술 문서", "회의록")])
    mb.many_small(D("10_대용량", "작은파일_1000개.zip"), key, seed, 1000, stage)
    big_pdf(D("10_대용량", "보고서_200쪽.pdf"), key, pool, 200)

    shutil.rmtree(stage, ignore_errors=True)
    key.plan = {k: (seq[k], TARGET.get(k)) for k in sorted(set(seq) | set(TARGET))}
    return key


def big_pdf(p, key, pool, pages):
    ds = [pool.take(i % 4 == 3) for i in range(pages)]
    w_pdf_multi(p, ds)
    key.add(p, [(f"{j + 1}쪽", x) for j, x in enumerate(ds)], f"글자 PDF {pages}쪽 (쪽마다 문서, 넷 중 하나는 함정)",
            fmt="PDF 대용량")


def _zip_dir(path, folder):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, fs in os.walk(folder):
            for f in sorted(fs):
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, folder))


def _sevenz(path, folder, password=None, hide_names=False):
    args = ["7z", "a", "-bd", "-y"]
    if password:
        args += [f"-p{password}"] + (["-mhe=on"] if hide_names else [])
    subprocess.run(args + [path, os.path.join(folder, "*")], stdin=subprocess.DEVNULL, capture_output=True, check=True)


def _tar(path, folder, mode="w:gz"):
    with tarfile.open(path, mode) as t:
        for root, _, fs in os.walk(folder):
            for f in sorted(fs):
                full = os.path.join(root, f)
                with open(full, "rb") as fh:
                    data = fh.read()
                ti = tarfile.TarInfo(os.path.relpath(full, folder).replace(os.sep, "/"))
                ti.size, ti.mtime = len(data), 1796342400
                t.addfile(ti, io.BytesIO(data))


WRITE = {"txt": w_txt, "csv": w_csv, "docx": lambda p, d: w_docx(p, d), "xlsx": lambda p, d: w_xlsx(p, [d]),
         "pdf": w_pdf, "hwpx": w_hwpx, "pptx": lambda p, d: w_pptx(p, d), "json": w_json, "html": w_html}


def _stage(S, sub, pool, name, kinds, negs):
    """준비 폴더에 문서들을 쓰고 [(안쪽 이름, Doc)]"""
    items = []
    for kind, neg in zip(kinds, negs):
        d = pool.take(neg)
        fn = name(d, kind)
        WRITE[kind](S(sub, fn), d)
        items.append((fn, d))
    return os.path.join(os.path.dirname(S(sub, "x")), ""), items


def build_archives(D, S, add, pool, name):
    import pyzipper
    mix = ["txt", "docx", "xlsx", "pdf", "hwpx", "csv", "pptx"]
    # zip 1단계 54
    for i in range(54):
        n = 3 + i % 3
        kinds = [mix[(i + j) % len(mix)] for j in range(n)]
        fold, items = _stage(S, f"zip{i}", pool, name, kinds, [j == n - 1 and i % 2 == 0 for j in range(n)])
        p = D("07_압축", f"자료모음_{i + 1:02d}.zip")
        _zip_dir(p, fold)
        add("07_압축", p, items, f"zip 1단계 ({'·'.join(kinds)})", "zip")
    # 7z 25
    for i in range(25):
        kinds = [mix[(i * 2 + j) % len(mix)] for j in range(3)]
        fold, items = _stage(S, f"7z{i}", pool, name, kinds, [False, False, i % 3 == 0])
        p = D("07_압축", f"자료모음_{i + 1:02d}.7z")
        _sevenz(p, fold)
        add("07_압축", p, items, f"7z 1단계 ({'·'.join(kinds)})", "7z")
    # tar.gz 10 + tgz 5
    for i in range(15):
        kinds = [mix[(i * 3 + j) % len(mix)] for j in range(3)]
        fold, items = _stage(S, f"tar{i}", pool, name, kinds, [False, i % 2 == 1, False])
        ext = "tgz" if i >= 10 else "tar.gz"
        p = D("07_압축", f"백업_{i + 1:02d}.{ext}")
        _tar(p, fold)
        add("07_압축", p, items, f"{ext} ({'·'.join(kinds)})", ext)
    # gz 단일 파일 10
    for i in range(10):
        d = pool.take(False, "csv" if i % 2 else "txt")
        inner = name(d, "csv" if d.fmt == "csv" else "txt")
        raw = S(f"gz{i}", inner)
        (w_csv if d.fmt == "csv" else w_txt)(raw, d)
        p = D("07_압축", inner + ".gz")
        with open(raw, "rb") as src, gzip.GzipFile(p, "wb", mtime=0) as dst:
            dst.write(src.read())
        add("07_압축", p, [(inner, d)], "gz 단일 파일", "gz")
    # jar 10 — 설정 파일(properties·yml·xml)에 개인정보, 프로그램 코드(.class)는 검사 대상 아님
    for i in range(10):
        d1, d2 = pool.take(False, "txt"), pool.take(i % 3 == 0, "txt")
        p = D("07_압축", f"업무앱_{i + 1:02d}.jar")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nCreated-By: bmt\n")
            z.writestr("com/example/App.class", b"\xca\xfe\xba\xbe" + bytes(64))
            z.writestr("config/app.properties", "".join(f"line{k + 1}={t}\n" for k, t in enumerate(d1.texts())))
            z.writestr(("BOOT-INF/classes/application.yml", "config/settings.xml")[i % 2],
                       "".join(f"line{k + 1}: \"{t}\"\n" for k, t in enumerate(d2.texts())) if i % 2 == 0 else
                       "<settings>" + "".join(f"<line>{mb._x(t)}</line>" for t in d2.texts()) + "</settings>")
        add("07_압축", p, [("config/app.properties", d1), ("설정 파일", d2)], "jar 안 설정 파일", "jar")
    # 다단계 1~8 × 2 (가장 안쪽 txt·docx) 16
    for lv in range(1, 9):
        for kind in ("txt", "docx"):
            d = pool.take(False)
            cur = S(f"deep{lv}{kind}", "0", "x")[:-2]
            inner = name(d, kind)
            WRITE[kind](os.path.join(cur, inner), d)
            member = inner
            for j in range(lv):
                nxt = os.path.join(os.path.dirname(cur), str(j + 1))
                os.makedirs(nxt, exist_ok=True)
                _zip_dir(os.path.join(nxt, f"{j + 1}단계.zip"), cur)
                if j < lv - 1:
                    member = f"{j + 1}단계.zip/" + member
                cur = nxt
            p = D("07_압축", "다단계", f"다단계_{lv}단계_{kind}.zip")
            shutil.copy(os.path.join(cur, f"{lv}단계.zip"), p)
            add("07_압축", p, [(member, d)], f"압축 {lv}단계 (가장 안쪽 {kind})", "zip 다단계")
    # 섞인 다단계 10 — zip→7z→zip, 7z→tar.gz, tar.gz→zip, zip→gz
    chains = [("zip", "7z", "zip"), ("7z", "tar.gz"), ("tar.gz", "zip"), ("zip", "tar.gz", "7z"), ("zip", "7z")]
    for i in range(10):
        ch = chains[i % len(chains)]
        d = pool.take(False)
        cur = S(f"mixch{i}", "0", "x")[:-2]
        inner = name(d, "docx")
        w_docx(os.path.join(cur, inner), d)
        path_in = inner
        for j, kind in enumerate(reversed(ch)):
            nxt = os.path.join(os.path.dirname(cur), str(j + 1))
            os.makedirs(nxt, exist_ok=True)
            fn = f"층{len(ch) - j}.{kind}"
            out = os.path.join(nxt, fn)
            if kind == "zip":
                _zip_dir(out, cur)
            elif kind == "7z":
                _sevenz(out, cur)
            else:
                _tar(out, cur)
            if j < len(ch) - 1:
                path_in = fn + "/" + path_in
            cur = nxt
        p = D("07_압축", "다단계", f"섞인압축_{i + 1:02d}_{'-'.join(ch)}." + ch[0])
        shutil.copy(os.path.join(cur, f"층1.{ch[0]}"), p)
        add("07_압축", p, [(path_in, d)], f"섞인 다단계 {'→'.join(ch)}→docx", "압축 섞임")
    # 암호 10 — zip(AES) 5, 7z 5(그중 3개는 파일 이름까지 숨김)
    for i in range(5):
        d = pool.take(False)
        p = D("07_압축", "암호", f"암호_AES_{i + 1}.zip")
        with pyzipper.AESZipFile(p, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as z:
            z.setpassword(b"bmt-sample-0000")
            z.writestr(name(d, "txt"), "\n".join(d.texts()))
        add("07_압축", p, [(name(d, "txt"), d)], "암호 zip(AES)", "zip(암호)", locked=True, expect="열 수 없음(암호)으로 표시되면 정상")
    for i in range(5):
        d = pool.take(False)
        fold = os.path.dirname(S(f"enc7{i}", "x"))
        w_txt(os.path.join(fold, name(d, "txt")), d)
        p = D("07_압축", "암호", f"암호_{i + 1}.7z")
        _sevenz(p, fold, password="bmt-sample-0000", hide_names=i < 3)
        add("07_압축", p, [(name(d, "txt"), d)], "암호 7z" + (" (파일 이름까지 숨김)" if i < 3 else ""), "7z(암호)",
            locked=True, expect="열 수 없음(암호)으로 표시되면 정상")


SPOOF = [("docx", "jpg"), ("docx", "dat"), ("xlsx", "dat"), ("xlsx", "doc"), ("pptx", "gif"), ("pdf", "png"),
         ("pdf", "txt"), ("hwpx", "bak"), ("txt", "tmp"), ("txt", ""), ("csv", "dat"), ("zip", "jpg"), ("rtf", "doc"),
         ("png", "dat")]


def build_spoofs(D, S, add, pool, name, hdr):
    for i in range(100):
        real, fake = SPOOF[i % len(SPOOF)]
        d = pool.take(i % 5 == 4, maxlines=10 if real == "png" else None)
        p = D("08_확장자변조", f"변조{i + 1:03d}_{_safe(d.title)}" + (f".{fake}" if fake else ""))
        if real == "zip":
            inner = name(d, "txt")
            fold = os.path.dirname(S(f"sp{i}", inner))
            w_txt(os.path.join(fold, inner), d)
            _zip_dir(p, fold)
            add("08_확장자변조", p, [(inner, d)], f"실제 zip → .{fake}", f"zip→.{fake}")
            continue
        tmp = S(f"sp{i}", f"real.{real}")
        if real == "rtf":
            w_rtf(tmp, d)
        elif real == "png":
            w_image(tmp, d)
        else:
            WRITE[real](tmp, d)
        shutil.copy(tmp, p)
        add("08_확장자변조", p, [("", d)], f"실제 {real} → " + (f".{fake}" if fake else "확장자 없음"), f"{real}→.{fake or '없음'}",
            expect="글자 인식(OCR) 결과에 따라 일부 차이가 날 수 있음" if real == "png" else "")
    inner_fake = [("docx", "보고서.dat"), ("xlsx", "명단.doc"), ("pdf", "스캔.png"), ("txt", "메모"), ("hwpx", "신청서.bak"),
                  ("docx", "사진.jpg"), ("xlsx", "목록.tmp"), ("pdf", "문서.dat")]
    for i in range(50):
        kind = ("zip", "7z", "tar.gz", "eml")[i % 4] if i < 48 else "zip"
        n = 2 + i % 3
        picks = [inner_fake[(i + j * 3) % len(inner_fake)] for j in range(n)]
        docs = [pool.take(j == n - 1 and i % 3 == 0) for j in range(n)]
        fold = os.path.dirname(S(f"isp{i}", "x"))
        names_ = []
        for j, ((real, fake), d) in enumerate(zip(picks, docs)):
            fn = f"{j + 1}_{fake}"
            WRITE[real](os.path.join(fold, fn), d)
            names_.append(fn)
        p = D("08_확장자변조", f"안쪽변조_{i + 1:02d}." + ("eml" if kind == "eml" else kind))
        desc = ", ".join(f"{r}→{f}" for (r, f) in picks)
        if kind == "eml":
            body = Doc("자료 송부", "txt", False, [("첨부 자료를 확인 부탁드립니다.", [])], 0)
            w_eml(p, body, [os.path.join(fold, fn) for fn in names_])
            add("08_확장자변조", p, [("머리글", hdr)] + list(zip(names_, docs)), "메일 첨부의 확장자 변조 — " + desc, "eml(첨부 변조)")
            continue
        if kind == "zip":
            _zip_dir(p, fold)
        elif kind == "7z":
            _sevenz(p, fold)
        else:
            _tar(p, fold)
        add("08_확장자변조", p, list(zip(names_, docs)), f"{kind} 안 파일의 확장자 변조 — " + desc, f"{kind}(안 변조)")


def build_traps(D, S, add, pool, name):
    """09: 개인정보 없는 문서만 — 형식별 개수. 이미지·스캔 PDF·압축에도 함정을 심는다."""
    plan = [("txt", 30), ("csv", 25), ("log", 15), ("json", 15), ("html", 15), ("md", 10), ("xlsx", 25), ("xls", 10),
            ("docx", 25), ("pptx", 15), ("hwpx", 25), ("rtf", 10), ("pdf", 25), ("png", 13), ("jpg", 12), ("scan", 10),
            ("zip", 15), ("7z", 5)]
    for kind, cnt in plan:
        for i in range(cnt):
            if kind in ("png", "jpg"):
                d = pool.take(True, maxlines=10, trap_only=i % 2 == 0)
                p = D("09_오탐함정", name(d, kind))
                w_image(p, d, **QUALITY[i % 4][1])
                add("09_오탐함정", p, [("", d)], "오탐 함정 — 이미지 속 글자", f"이미지({kind})")
            elif kind == "scan":
                ds = [pool.take(True, maxlines=10, trap_only=True) for _ in range(1 + i % 3)]
                p = D("09_오탐함정", f"함정_스캔본_{i + 1:02d}_{len(ds)}쪽.pdf")
                w_img_pdf(p, ds)
                add("09_오탐함정", p, [(f"{j + 1}쪽", x) for j, x in enumerate(ds)], "오탐 함정 — 스캔 PDF", "PDF(이미지)")
            elif kind in ("zip", "7z"):
                fold, items = _stage(S, f"trap{kind}{i}", pool, name, ["txt", "xlsx", "docx"], [True, True, True])
                p = D("09_오탐함정", f"함정_묶음_{i + 1:02d}.{kind}")
                (_zip_dir if kind == "zip" else _sevenz)(p, fold)
                add("09_오탐함정", p, items, "오탐 함정 — 압축 안", kind)
            else:
                fmt = "csv" if kind in ("csv", "xls") else None
                d = pool.take(True, fmt, trap_only=(i % 2 == 0))
                p = D("09_오탐함정", name(d, kind))
                {"txt": w_txt, "csv": w_csv, "log": w_txt, "json": w_json, "html": w_html, "md": w_md,
                 "xlsx": lambda q, x: w_xlsx(q, [x]), "xls": w_xls, "docx": lambda q, x: w_docx(q, x),
                 "pptx": lambda q, x: w_pptx(q, x), "hwpx": w_hwpx, "rtf": w_rtf, "pdf": w_pdf}[kind](p, d)
                what = {"txt": "텍스트(UTF-8)", "csv": "CSV(UTF-8)", "log": "로그", "json": "JSON", "html": "HTML",
                        "md": "마크다운", "xlsx": "엑셀(xlsx)", "xls": "엑셀(xls)", "docx": "워드(docx)",
                        "pptx": "파워포인트(pptx)", "hwpx": "한글(hwpx)", "rtf": "RTF", "pdf": "PDF(글자)"}[kind]
                add("09_오탐함정", p, [("", d)], "오탐 함정 (검출되면 모두 오탐)", what)


README5 = """PI-Scan · A 제품 비교 시험(BMT) 시료 묶음 — 5판 (A단계)
====================================================

모든 개인정보 값은 지어낸 합성 값입니다 (실존 인물 정보 아님).
5판 A단계의 문장 틀은 PI-Scan 개발 쪽이 만들었습니다(블라인드 아님). 블라인드 세트는 C단계에서 따로 만듭니다.
한글 hwp(한글 5.0) 시료는 B단계에서 Windows 한글로 만들어 03_한글_RTF 에 더합니다.

구성
- BMT_시료\\          검사할 폴더 (통째로 시험 PC의 새 폴더에 복사)
- 정답표.xlsx         정답(파일×종류 개수), 다른 제품 결과를 적는 기록표, 자동 요약(95% 구간·함정 값·PI-Scan 등급별)
- 정답.json           같은 정답을 기계가 읽는 형식으로
- 재현정보.json       생성기 커밋·시드·명령·환경 판 번호·시료 해시·파일별 SHA-256
- 무결성검사.txt      생성 직후 검사 결과(머리 바이트·DRM 표시·실제 열림·심은 값 확인·정답표 일치)

BMT_시료 폴더 (목표 개수)
 01_텍스트       450  txt(UTF-8·CP949·UTF-16)·log·md·html·json·xml·properties·ini·자막(srt·vtt)·csv(UTF-8·CP949)·tsv·html 표·json 배열
 02_오피스       450  docx(본문·머리글/바닥글·표)·xlsx(여러 시트 포함)·xls·pptx(본문·메모·표)·doc·ppt·odt·ods·odp
 03_한글_RTF     200  hwpx 150·rtf 50 (+ B단계 hwp 300)
 04_PDF          285  글자 PDF 150·여러 문서 PDF 50·스캔 PDF 80(1~5쪽)·암호 5
 05_이미지       200  png·jpg·bmp·tif·webp × 깨끗·흐림·저해상도·기울어짐 (그중 30장 함정)
 06_전자우편     100  본문 + 첨부 0~3개(docx·xlsx·pdf·hwpx·txt·csv·zip), 30통은 함정 본문
 07_압축         150  zip·7z·tar.gz·tgz·gz·jar, 다단계 1~8단계, 섞인 다단계, 암호 zip·7z
 08_확장자변조   150  바깥 파일 100 + 압축·메일 첨부 안쪽 50
 09_오탐함정     300  개인정보 없는 문서만 — 텍스트·오피스·hwpx·PDF·이미지·스캔 PDF·압축
 10_대용량         6  CSV 10만 행, 엑셀 3만·5만 행, 큰 로그, 작은 파일 1,000개 zip, 글자 PDF 200쪽

판단 기준
- 미탐 = 정답보다 적게 잡은 개수, 과탐 = 정답보다 많이 잡은 개수
- 09_오탐함정 과 '음성' 표시 파일에서 나온 검출은 모두 오탐 (함정 값 수는 '요약' ③표)
- IP: 사람 연결 IP → 사람 연결 없는 IP → 초과(배정 안 됨) 순서로 나눔, 초과는 과탐 (개수로만 나누는 추정)
- 암호 파일은 '암호·열 수 없음'으로 알리면 정상 (개수 정답 0)
- 이미지·스캔 PDF는 글자 인식 차이로 몇 개 다를 수 있음

다시 만들기
  python3 tools/bmt/make_bmt.py <출력 폴더> --edition 5      (같은 씨앗값·같은 생성기 커밋이면 같은 시료)
"""
