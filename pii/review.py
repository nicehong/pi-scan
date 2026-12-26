"""찾은 것을 살피고 답하기 좋게 묶고, 다음에 물을 것과 화면에 적을 글을 정한다 (0.6.0 화면, D-258).

화면(ui/app.js)은 그리기만 한다 — 묶는 규칙·대표 근거·물음의 차례는 모두 여기에 둔다. 원래 값은 다루지 않는다(결과에 처음부터 없음)."""
from __future__ import annotations

import re
from collections import Counter

from .compact import gkey
from .detectors import TYPE_MAP, TYPE_NAMES
from .legal_basis import CATEGORIES, RISK_ORDER
from .locs import column, short, span, split

SURE = {"sure": "확실", "likely": "가능성 높음", "suspect": "의심"}
CUT = 30          # 이보다 큰 묶음은 먼저 이만큼만 보여 준다
MORE = 200        # [더 보기]를 누를 때마다 늘리는 수
PAGE = 100        # 한 번에 보이는 묶음 수
NEAR = 8          # 같은 행에 함께 있는 것을 이만큼까지 적는다

# '의심'에 묻는 말: (물음, 맞으면, 아니면). 여기 없는 항목은 '○○번호가 맞나요?' — 맞아요 — 아니에요
ASK = {"mobile": ("개인이 쓰는 번호인가요?", "개인 번호예요", "기관 번호예요"),
       "tel": ("한 사람의 번호인가요?", "한 사람의 번호예요", "부서·기관 번호예요"),
       "email": ("개인이 쓰는 이메일인가요?", "개인 이메일이에요", "기관 이메일이에요"),
       "address": ("개인의 집 주소인가요?", "집 주소예요", "기관 주소예요"),
       "birth": ("사람의 생년월일인가요?", "생년월일이에요", "다른 날짜예요"),
       "vehicle": ("개인 차량의 번호인가요?", "개인 차량이에요", "기관 차량이에요"),
       "other_id": ("한 사람을 가리키는 번호인가요?", "맞아요", "아니에요"),
       "ip": ("한 사람이 쓰는 기기의 주소인가요?", "맞아요", "아니에요"),
       "mac": ("한 사람이 쓰는 기기의 주소인가요?", "맞아요", "아니에요"),
       "geo": ("한 사람이 있던 위치인가요?", "맞아요", "아니에요")}


def josa(word: str, final: str, open_: str) -> str:
    """받침이 있으면 final, 없으면 open_ ('이'·'가')."""
    c = ord(word[-1]) - 0xAC00 if word else -1
    return final if 0 <= c < 11172 and c % 28 else open_


def question(type_id: str, doubt: bool) -> tuple:
    if doubt and type_id in ASK:
        return ASK[type_id]
    name = "사람 이름" if type_id == "name" else TYPE_NAMES[type_id]
    return f"{name}{josa(name, '이', '가')} 맞나요?", "맞아요", "아니에요"


def type_key(type_id: str) -> tuple:
    """위험한 항목부터: 분류의 위험도 → 항목 차례."""
    t = TYPE_MAP.get(type_id)
    return (-RISK_ORDER[CATEGORIES[t.category]["risk"]], t.rank) if t else (0, 99)


def kinds(counts: dict) -> list:
    return sorted(counts.items(), key=lambda a: type_key(a[0]))


def say(pairs) -> str:
    """'주민등록번호 3 · 성명 40' — 항목과 수가 줄 사이에서 나뉘지 않게 붙인다."""
    return " · ".join(f"{TYPE_NAMES.get(t, t)} {n:,}" for t, n in pairs)


def named(counts: dict) -> list:
    """위험한 것부터 [항목 이름, 수] — 화면이 칸에 들어가는 데까지 적고 나머지는 수만 적는다."""
    return [[TYPE_NAMES.get(t, t), n] for t, n in kinds(counts)]


def tags(res: dict) -> dict:
    """민감정보 표시가 붙은 것의 수 {'건강': 6}. '아님'으로 답한 것은 세지 않는다."""
    return dict(Counter(t for x in res["findings"] if not x.get("fp") for t in x.get("sensitive_tags") or ()).most_common(2)) if res.get("sensitive") else {}


def contents(counts: dict, marks: dict = None) -> tuple:
    """들어 있는 것 두 줄([항목 이름, 수]의 나열): 가장 위험한 항목들과 민감정보, 그리고 나머지. 한 줄로 적는 표에서는 둘을 이어 적는다."""
    L = kinds(counts)
    if not L:
        return [], []
    top = type_key(L[0][0])[0]
    first, sens = named({t: n for t, n in L if type_key(t)[0] == top}), [[f"민감정보({t})", n] for t, n in (marks or {}).items()]
    # 칸이 좁으면 뒤에서부터 '그 밖에'로 줄이므로, 가장 위험한 항목(주민등록번호 등)이 없으면 민감정보를 앞에 적는다
    return first + sens if -top == max(RISK_ORDER.values()) else sens + first, named({t: n for t, n in L if type_key(t)[0] != top})


def contents_short(counts: dict) -> str:
    """한 줄로: 길면 가장 위험한 항목만 적고 나머지는 수만."""
    L = kinds(counts)
    text = say(L)
    if len(text) < 36 or len(L) < 2:
        return text
    top = [a for a in L if type_key(a[0])[0] == type_key(L[0][0])[0]]
    if len(top) == len(L):
        top = L[:2]
    rest = sum(n for _, n in L) - sum(n for _, n in top)
    return say(top) + (f" · 그 밖에 {rest:,}" if rest else "")


def answers_text(ok: int, no: int, todo: int) -> str:
    return " · ".join(f"{w} {n:,}" for w, n in (("맞음", ok), ("아님", no), ("확인 안 함", todo)) if n)


def main_reason(evidence) -> str:
    """표에 적을 짧은 근거 하나 — 등급을 정한 까닭을 고른다. 모든 근거는 값을 눌렀을 때 적는다."""
    E = list(evidence or ()) or [""]

    def has(pattern):
        return next((e for e in E if re.search(pattern, e)), None)
    if has("새 체계"):
        return "2020.10 이후 번호"
    if has("문장 속 이름"):
        return "문장 속 이름"
    e = has("만 있음") or has("^검증번호") or has("같은 줄에 이름") or has("^이동통신") or has("^(열 제목|표지어)") or E[0]
    return re.split(r" — |\(", e)[0].replace("이동통신 ", "").strip()


def said(x) -> str:
    """검출 하나의 답: 'no' 아님 · 'ok' 맞음 · '' 아직 답하지 않음."""
    return "no" if x.get("fp") else "ok" if x.get("ok") else ""


def _shape(text: str) -> str:
    """값의 꼴: 글자의 종류만 남긴다. 이름은 글자 수가, 긴 글은 낱말의 차례가 남게 네 글자 넘게 이어지면 줄인다."""
    out = re.sub(r"[가-힣]", "가", re.sub(r"[A-Za-z]", "a", re.sub(r"\d", "0", text or "")))
    return re.sub(r"(.)\1{3,}", r"\1\1\1\1", out)


class Group:
    """같은 문서·같은 열에서 나온 같은 항목. '의심'은 따로 묶는다. items: [(등급, [검출 번호…])…] — 같은 값은 하나로."""
    __slots__ = ("key", "doc", "sheet", "label", "type_id", "doubt", "items", "n", "where", "at", "why", "why_n", "sample")

    def __init__(self, key: str, head: tuple, items: list, rows):
        self.key, self.items = key, items
        self.doc, self.sheet, self.label, self.type_id, self.doubt = head
        self.n = sum(len(s) for _, s in items)
        self.sample = None
        self.at = (f"{self.sheet} · " if self.sheet else "") + (self.label or span([short(split(rows[i]["location"])[1]) for i in sorted(i for _, s in items for i in s)]))
        self.where = (re.split(r"[\\/]| › ", self.doc)[-1] + " › " if self.doc else "") + self.at
        why = Counter(tuple(rows[i]["evidence"]) for _, s in items for i in s)
        self.why, self.why_n = why.most_common(1)[0]


class FileView:
    """파일 하나에서 찾은 것의 묶음과, 같은 행에 함께 있는 것. 답이 바뀌어도 줄의 차례는 그대로라 다시 만들지 않는다 (scanner.apply_answers)."""

    def __init__(self, res: dict):
        rows = res["findings"]
        box: dict = {}
        docs: dict = {}
        self.records: dict = {}
        for i, x in enumerate(rows):
            at = x["location"]
            doc = split(at)[0]
            label, sheet = column(at)
            if not label and x.get("column"):
                label = f"표의 '{x['column']}' 열"
            docs.setdefault(doc, len(docs))
            head = doc, sheet, label, x["type_id"], x["grade"] == "suspect"
            box.setdefault(head, {}).setdefault((x["grade"], gkey(x)), []).append(i)
            self.records.setdefault(self._record(x), []).append(i)
        order = sorted(box, key=lambda h: (not h[4], docs[h[0]], type_key(h[3]), next(iter(box[h].values()))[0]))
        self.groups = [Group(str(k), h, [(g, s) for (g, _), s in box[h].items()], rows) for k, h in enumerate(order)]
        self.docs = len(docs)
        self._place = None

    @staticmethod
    def _record(x) -> tuple:
        return x.get("zi", -1), x.get("zj", -1), x["record_id"]

    def place(self, seq: int) -> tuple:
        """검출 번호 → (묶음, 그 안의 차례)."""
        if self._place is None:
            self._place = {i: (g, k) for g in self.groups for k, (_, s) in enumerate(g.items) for i in s}
        return self._place[seq]

    def group(self, key: str):
        return next((g for g in self.groups if g.key == key), None)

    # ------------------------------------------------------------ 답과 물음
    @staticmethod
    def answer_of(rows, item) -> str:
        """한 값의 답. 같은 값이 여러 곳이면 모두 같은 답일 때만."""
        a = said(rows[item[1][0]])
        return a if all(said(rows[i]) == a for i in item[1][1:]) else ""

    def ask(self, rows, key: str = "", after=None, skip=()) -> tuple:
        """아직 답하지 않은 '의심' 가운데 다음에 물을 것: (묶음 열쇠, 고를 검출 번호 또는 None).
        3건까지는 하나씩, 그보다 많으면 묶어서 묻는다. 하나에 답한 뒤(after)에는 같은 묶음의 다음 것으로 간다."""
        skip = set(skip)                                 # 넘어간 값의 번호, 통째로 넘어간 묶음의 열쇠

        def wait(item):
            return item[1][0] not in skip and not self.answer_of(rows, item)
        todo = [g for g in self.groups if g.doubt and g.key not in skip and any(map(wait, g.items))]
        if not todo:
            return "", None
        g = next((g for g in todo if g.key == key), todo[0])
        if len(g.items) >= 4 and (after is None or g.key != key):
            return g.key, None
        j = next((k for k, item in enumerate(g.items) if item[1][0] == after), -1)
        return g.key, next(t for t in g.items[j + 1:] + g.items[:j + 1] if wait(t))[1][0]

    # ------------------------------------------------------------ 보여 줄 것
    def shown(self, rows, g: Group, limit: int = 0, must=()) -> list:
        """묶음에서 보여 줄 값의 차례. 30건이 넘으면 꼴이 드문 것부터, 나머지는 고르게 30건 — 잘못 찾은 것은 꼴이 다른 것에 많다.
        must: 꼭 보여야 하는 차례(고른 값). 뽑은 것에 없으면 그 앞뒤를 보여 준다."""
        n = len(g.items)
        if n <= CUT or limit >= n:
            return list(range(n))
        if limit:
            out = list(range(limit))
        else:
            if g.sample is None:
                looks = [(_shape(rows[s[0]]["masked"]), main_reason(rows[s[0]]["evidence"])) for _, s in g.items]
                count, took, rare = Counter(looks), Counter(), []
                for k in sorted(range(n), key=lambda k: (count[looks[k]], k)):
                    if count[looks[k]] * 5 > n or len(rare) == CUT // 2:
                        break
                    if took[looks[k]] < 3:
                        took[looks[k]] += 1
                        rare.append(k)
                rest = [k for k in range(n) if k not in set(rare)]
                m = CUT - len(rare)
                g.sample = rare + [rest[int((j + 0.5) * len(rest) / m)] for j in range(m)]
            out = list(g.sample)
        gone = [k for k in must if k not in set(out)]
        if gone:
            a = max(0, min(gone) - CUT // 3)
            return sorted({*range(a, min(n, a + CUT)), *gone})
        return out

    def rows_view(self, rows, opened=(), show=None, offset: int = 0, sel=()) -> list:
        """왼쪽 표의 묶음들. opened: 펼친 묶음 열쇠 · show: {열쇠: 보여 줄 수} · sel: 고른 검출 번호."""
        out, picked = [], {}
        for i in sel:
            g, k = self.place(i)
            picked.setdefault(g.key, []).append(k)
        for g in self.groups[offset: offset + PAGE]:
            answers = Counter()
            grades = Counter()
            for item in g.items:
                answers[self.answer_of(rows, item)] += len(item[1])
                grades[item[0]] += len(item[1])
            first = rows[g.items[0][1][0]]
            d = {"k": g.key, "where": g.where, "tip": g.doc, "tid": g.type_id, "type": TYPE_NAMES[g.type_id], "n": g.n, "values": len(g.items),
                 "i1": g.items[0][1][0] if len(g.items) == 1 else -1, "first": first["masked"], "first_n": len(g.items[0][1]),
                 "g": grades.most_common(1)[0][0], "doubt": g.doubt, "left": answers[""], "ok": answers["ok"], "no": answers["no"],
                 "main": main_reason(g.why), "why": " · ".join(g.why), "why_rest": g.n - g.why_n, "items": None, "unseen": 0}
            at = self.shown(rows, g, int((show or {}).get(g.key) or 0), picked.get(g.key, ()))
            d["unseen"] = g.n - sum(len(g.items[k][1]) for k in at)
            if g.key in opened:
                d["items"] = [self._item(rows, g, k) for k in at]
            out.append(d)
        return out

    def _item(self, rows, g: Group, k: int) -> dict:
        grade, seqs = g.items[k]
        x = rows[seqs[0]]
        return {"i": seqs[0], "n": len(seqs), "at": short(split(x["location"])[1]), "tip": x["location"], "t": x["masked"], "g": grade,
                "a": self.answer_of(rows, g.items[k]), "sens": ", ".join(x.get("sensitive_tags") or ())}

    def near(self, rows, seq: int) -> str:
        """같은 행(줄·문단)에 함께 있는 다른 것: '성명 김*나 · 휴대전화번호 010-****-1234'."""
        L = [f"{rows[i]['type_name']} {rows[i]['masked']}" for i in self.records[self._record(rows[seq])] if i != seq]
        return " · ".join(L[:NEAR]) + (f" 외 {len(L) - NEAR}" if len(L) > NEAR else "")

    def card(self, rows, sel=(), key: str = "") -> dict:
        """오른쪽 칸에 적을 것: 고른 값들(sel) 또는 묶음(key)에서 아직 답하지 않은 것."""
        spots = [self.place(i) for i in sel]
        if not spots:
            g = self.group(key)
            spots = [(g, k) for k, item in enumerate(g.items) if not self.answer_of(rows, item)] if g else []
        if not spots:
            return {}
        items = [g.items[k] for g, k in spots]
        n = sum(len(s) for _, s in items)
        g, k = spots[0]
        x = rows[items[0][1][0]]
        one, types = len(items) == 1 and bool(sel), {h.type_id for h, _ in spots}
        doubt = all(h.doubt for h, _ in spots)
        ask = question(g.type_id, doubt) if len(types) == 1 else ("모두 개인정보가 맞나요?", "맞아요", "아니에요")
        d = {"one": one, "n": n, "values": len(items), "seqs": [s[0] for _, s in items] if sel else [], "g": items[0][0] if one else "suspect" if doubt and not sel else "",
             "ask": ask[0], "yes": ask[1], "no": ask[2], "doubt": any(h.doubt for h, _ in spots), "a": self.answer_of(rows, items[0]) if one else "",
             "why": self._why(rows, items), "vals": [{"i": s[0], "t": rows[s[0]]["masked"], "n": len(s)} for _, s in items[:6]]}
        if one:
            doc, at = split(x["location"])
            at = at if len(items[0][1]) < 2 else f"{at} 외 {len(items[0][1]) - 1}곳"
            d.update(tid=g.type_id, type=TYPE_NAMES[g.type_id], t=x["masked"], where=(doc + " · " if doc else "") + at, near=self.near(rows, items[0][1][0]),
                     row="행" if column(x["location"])[0] or x.get("column") else "줄", sens=", ".join(x.get("sensitive_tags") or ()))
            q = [s[0] for h in self.groups if h.doubt for _, s in h.items]
            d.update(nth=q.index(items[0][1][0]) + 1 if g.doubt else 0, of=len(q))
        elif sel:
            at = [short(split(rows[s[0]]["location"])[1]) for _, s in items]
            d["where"] = " · ".join(at[:6]) + (f" 외 {len(at) - 6}곳" if len(at) > 6 else "")
        else:
            d["where"] = g.where
        return d

    @staticmethod
    def _why(rows, items) -> str:
        """여럿의 근거를 한 줄로: 모두에 있는 것을 먼저, 나머지는 '12건은 …'."""
        part = Counter(tuple(rows[i]["evidence"]) for _, s in items for i in s).most_common()
        if len(part) == 1:
            return " · ".join(part[0][0])
        both = [t for t in part[0][0] if all(t in e for e, _ in part)]
        rest = [(n, [t for t in e if t not in both]) for e, n in part]
        rest = [f"{n:,}건은 {' · '.join(L)}" for n, L in rest if L]
        return " · ".join(both + rest[:4]) + (f" · 그 밖의 근거 {len(rest) - 4}가지" if len(rest) > 4 else "")


# ------------------------------------------------------------------ 파일의 자리
# 읽지 못한 까닭: (갈래, 문구의 표지, 어떻게 하면 되는지). 앞에서부터 처음 맞는 것
_UNREAD = [
    ("조각", r"조각", ""),
    ("내용 없음", r"검사할 수 있는 파일이 없음", ""),
    ("암호", r"암호가 걸린|배포용 문서", "암호를 푼 파일로 저장한 뒤 다시 읽어 주세요."),
    ("설정으로 끔", r"꺼져 있음|검사하지 않음 — ", "설정에서 켠 뒤 다시 읽어 주세요."),
    ("크기·시간", r"상한|너무 많음|너무 오래|시간", "설정의 상한을 올리거나, 파일을 나눈 뒤 다시 읽어 주세요."),
    ("구성요소", r"프로그램 없음|구성요소|학습 데이터|글자 없는 PDF", "PI-Scan을 다시 설치하거나 빠진 구성요소를 설치해 주세요."),
    ("접근", r"접근 권한|열려 있을", "파일을 연 프로그램을 닫고 다시 읽어 주세요."),
    ("PC 자원", r"메모리|공간", "다른 프로그램을 닫거나 디스크를 비운 뒤 다시 읽어 주세요."),
    ("문서보안", r"DRM|암호화된 문서|본문을 (풀|해석)", "문서보안을 푼 파일로 저장해 다시 읽거나, 정보보안 담당자에게 PI-Scan을 허용 프로그램으로 등록해 달라고 해 주세요."),
    ("형식", r"지원하지 않는", "직접 열어 확인해 주세요."),
    ("손상", r"", "파일이 열리는지 확인해 주세요. 열리면 새로 저장한 뒤 다시 읽을 수 있습니다."),
]


_NOT_READ_ON_PURPOSE = re.compile(r"끈 형식$|^동영상 — ")       # 사용자가 설정에서 끈 형식, 압축 안에서는 원래 읽지 않는 동영상


def missed(res: dict):
    """압축·메일 안에서 읽지 못한 첫 파일 {name, reason}. 없으면 None."""
    return next((x for x in res.get("zip_skipped") or () if not _NOT_READ_ON_PURPOSE.search(x.get("reason") or "")), None)


def n_missed(res: dict) -> int:
    """압축·메일 안에서 검사하지 못한 파일의 수. 이름과 까닭은 200개까지만 적으므로 수는 안내 글에서 읽는다."""
    m = re.search(r"(?:안 파일 중|건너뛴 파일) ([\d,]+)개", res.get("message") or "")
    return max(len(res.get("zip_skipped") or ()), int(m[1].replace(",", "")) if m else 0)


def half_read(p: dict, top: int = 10) -> tuple:
    """일부만 검사한 파일(D-116·D-119): (짧은 까닭, 자세한 말, 어떻게 하면 되는지). 읽지 못한 곳은 top 개까지 적는다."""
    n, w = p.get("count") or 0, p.get("where") or []
    if p.get("reason") == "ocr_timeout":
        return (f"글자 인식이 {n:,}번 대답하지 않음", "그 화면이나 쪽의 글자는 읽지 않았습니다.",
                "보안 프로그램이 글자 인식(tesseract.exe)을 멈췄을 수 있습니다. 정보보안 담당자에게 확인한 뒤 다시 검사해 주세요.")
    if p.get("reason") == "ocr_fail":
        more = f" 외 {max(n, len(w)) - top:,}곳" if max(n, len(w)) > top else ""
        return (f"그림·쪽 {n:,}개를 읽지 못함", "나머지는 모두 검사했습니다." + (f" (오류 이름 {p['code']})" if p.get("code") else ""),
                "다시 검사하거나 직접 열어 확인해 주세요." + (f" 읽지 못한 곳: {', '.join(w[:top])}{more}" if w else ""))
    if p.get("reason") == "ocr_old":
        return f"글자 인식 도구가 오래됨 (Tesseract {p.get('version', '?')})", "그림 속 글자가 빠지거나 틀릴 수 있습니다.", "Tesseract 5.0 이상을 설치한 뒤 다시 검사해 주세요."
    if p.get("reason") == "ocr_off":
        return "검사하는 중에 글자 인식을 끔", "이 파일의 화면이나 쪽 속 글자는 읽지 않았습니다.", "보안 프로그램의 설정을 확인한 뒤 다시 검사해 주세요."
    if p.get("reason") == "stop":
        return ("끝까지 읽지 못함", f"{p['why']}. 읽은 데까지만 검사했습니다.",
                next(a[2] for a in _UNREAD if re.search(a[1], p["why"])) or "나머지는 직접 열어 확인해 주세요.")
    return (f"{p.get('at', '')} 이후 화면은 읽지 않음", f"한 영상에서 읽을 화면 수({p.get('cap', '')})를 채웠습니다.",
            "끝까지 읽으려면 설정의 ‘파일 형식’에서 ‘영상 하나에서 읽을 화면’을 ‘제한 없음’으로 바꾸고 다시 검사해 주세요.")


def short(msg: str) -> str:
    """목록에 적을 짧은 까닭. 뒤에 붙은 설명(' — …', ' (…)')을 뗀다 — 모두 적은 글은 말풍선과 [정하기] 창에 보인다."""
    return "동영상 검사를 모두 끔" if msg.startswith("검사하지 않음 — 동영상") else re.split(r" — | \(", msg, maxsplit=1)[0]


def unread(res: dict) -> tuple:
    """(갈래, 까닭, 어떻게 하면 되는지). 까닭에 이미 할 일이 적혀 있으면 그것을 어떻게 하면 되는지로 쓴다."""
    msg, first = res.get("message") or "읽지 못함", missed(res)
    if res["status"] != "cannot" and res.get("partial"):
        why, more, how = half_read(res["partial"], 3)
        return "일부만 읽음", f"{why} — {more}", how
    told = re.search(r"([^.(—;:]*[가-힣] 주세요)", msg)
    if res["status"] != "cannot":
        return "일부만 읽음", msg, f"{told[1].strip()}." if told else "읽지 못한 부분은 직접 열어 확인해 주세요."
    why = msg
    if first:                                                  # 안의 파일을 하나도 읽지 못한 압축: 안의 파일의 까닭을 적는다 (D-248)
        n, why = n_missed(res), first["reason"]
        msg = f"안의 파일 {n:,}개를 하나도 읽지 못함 — {first['name']}: {why}" + (" 외" if n > 1 else "")
    kind, _, how = next(a for a in _UNREAD if re.search(a[1], why))
    return kind, msg, f"{told[1].strip()}." if told else how


def place(res: dict) -> str:
    """정리 화면의 어느 칸에 놓을지: todo 정리할 파일 · unread 읽지 못한 파일 · fin 끝낸 파일 · empty 검사할 내용이 없는 압축 · none 나온 것 없음."""
    st = res["status"]
    if res.get("end") or st in ("removed", "excepted"):
        return "fin"
    if st == "cannot":
        return "fin" if res.get("vault") else "empty" if "검사할 수 있는 파일이 없음" in (res.get("message") or "") and not missed(res) else "unread"
    if res.get("total"):
        return "todo"
    return "unread" if res.get("partial") or missed(res) else "fin" if res.get("fp_count") else "none"
