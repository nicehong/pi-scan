"""찾은 것을 정리하는 흐름 (0.6.0 화면, D-258): 목록과 표, 답, 파일마다 어떻게 할지 정하기, 되돌리기, 정한 대로 한 번에 실행, 마침.

검사기(Scanner)가 들고 있는 결과 위에서 움직인다. 파일을 바꾸는 것은 실행(run_start) 하나뿐이고, 나머지는 답하거나 정한 것을 적을 뿐이다.
정한 것(plan: del 지우기 · lock 암호 보관)과 끝낸 기록(end)은 파일 결과에 함께 적어 지난 결과로 보관된다."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
import re
import threading
import time
import zlib
from collections import Counter

from . import actions as A
from . import review as R
from .answers import Answers, unlisted
from .compact import gkey, is_fp
from .detectors import GRADE_ORDER, TYPE_NAMES
from .extractors import GROUP_NAME, MAIL_EXT
from .extractors.base import long_path
from .legal_basis import RISK_ORDER, type_basis
from .locs import col_key, column, short, split
from .scanner import STATUS_LABEL

log = logging.getLogger("pii-scan")
WIDE = 200         # 한 파일에서 이보다 많이 한꺼번에 답하면 자리마다 적지 않고 열·항목 하나로 적는다
TABLE = 50         # 표의 한 쪽
LIST = 100         # 목록의 한 쪽
SHOW = 200         # 실행 화면에 줄로 보여 줄 파일 수
FACTS = 300        # 알림 창 하나에 적는 줄 수
SAME = 100         # 같은 값이 있는 다른 파일로 보여 줄 수
QUICK = 2.0        # 답한 뒤 다시 읽어야 맞는 파일(찾은 것이 많아 줄로 다 적지 못한 것)을 그 자리에서 읽는 한도: 지난번에 걸린 시간을 더해 이 초까지
VIEW_ROWS = 300_000                             # 묶음을 기억해 둘 줄 수의 합
WAY = {"del": "지우기", "lock": "암호 보관"}
DID = {"wipe": "완전 삭제", "recycle": "휴지통으로 보냄", "encrypt": "암호를 걸어 보관", "fix": "직접 고친 뒤 다시 검사", "gone": "직접 지움",
       "keep": "그대로 두기", "seen": "직접 확인함", "fp": "개인정보가 아닌 파일"}
RAN = ("wipe", "recycle", "encrypt", "fix", "gone")        # 파일이 바뀐 것 — 되돌릴 수 없다
WORD = {"ok": "ok", "no": "fp", "": ""}          # 화면의 답 → 답 기록의 말
DOING = {"compress": "암호를 걸어 압축하는 중", "verify": "압축 파일을 열어 내용을 확인하는 중", "wipe": "원본을 지우는 중", "done": "마무리하는 중"}
SCOPES = ("one", "col", "doc", "every", "kind")
BUSY = {"error": "실행이 끝난 뒤 할 수 있습니다."}
MOVED = {"error": "그사이 이 파일의 결과가 바뀌어 답을 적지 않았습니다. 다시 보고 답해 주세요.", "gone": True}
SCANNING = {"error": "검사가 끝난 뒤 할 수 있습니다."}


def day_text(ts) -> str:
    d = dt.date.fromtimestamp(ts)
    return f"{d.year}년 {d.month}월 {d.day}일"


def ago_text(ts, now=None) -> str:
    n = (dt.date.fromtimestamp(now or time.time()) - dt.date.fromtimestamp(ts)).days
    return "오늘" if n < 1 else "어제" if n == 1 else f"{n}일 전" if n < 31 else f"{n // 30}달 전" if n < 365 else f"{n // 365}년 전"


def size_text(n) -> str:
    return f"{n:,}바이트" if n < 1024 else f"{n / 1024:,.0f}KB" if n < 1024 ** 2 else f"{n / 1024 ** 2:,.1f}MB" if n < 1024 ** 3 else f"{n / 1024 ** 3:,.1f}GB"


def _when() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def ended(res: dict) -> dict:
    """끝낸 파일의 기록 {what, at, why, zip, had, rest}. 새 검사나 0.5.49까지의 결과에는 end 가 없어 상태와 문구에서 만든다."""
    e = res.get("end")
    if e:
        return e
    msg = res.get("message") or ""
    if res["status"] == "removed":
        what = "encrypt" if msg.startswith("암호화 보관함") else "recycle" if "휴지통" in msg else "wipe"
        return {"what": what, **({"zip": re.split(r"→ | \(", msg)[1]} if what == "encrypt" and "→ " in msg else {})}
    if res["status"] == "excepted":
        return {"what": {"false_positive": "fp"}.get(res.get("exception"), res.get("exception") or "keep"),
                "why": res.get("reason") or msg.partition(" — ")[2]}              # 0.5.49까지는 까닭이 문구에만 있다
    if res.get("vault"):
        return {"what": "encrypt", "vault": True}
    return {"what": "fp", "why": f"찾은 것 {res.get('fp_count', 0):,}건에 모두 ‘아님’으로 답함", "answers": True}


def _risky(f) -> tuple:
    """목록의 처음 차례: 맞는지 물을 것이 아닌 파일, 위험한 정도, 건수가 많은 것부터"""
    return f["status"] != "detected", -RISK_ORDER.get(f["max_risk"], 0), -f["total"], f["path"]


class Tidy:
    UNDO_MAX = 50

    def __init__(self, scanner, changed=None):
        self.sc = scanner
        self.changed = changed or (lambda: None)      # 답하거나 정할 때마다 — 지난 결과 보관
        self.lock = threading.RLock()                 # 답·정하기·되돌리기는 한 번에 하나
        self.job = None
        self._undo_id = 0
        self.reset()

    def reset(self):
        """새 검사를 시작하거나 지난 결과를 열 때."""
        self.hist: list = []          # 되돌릴 것 {id, label, ch 답 기록에서 바뀐 것, path, plans {번호: 앞에 정한 것}, put {번호: 앞 결과}, targets}
        self.kept: dict = {}          # 그대로 두기로 한 파일의 앞 결과 — 취소하면 다시 검사하지 않고 되돌린다
        self.order: list = []         # 목록에 마지막으로 보인 차례 — 답하는 동안 '다음 파일'이 바뀌지 않게
        self._views: dict = {}
        self._moves: dict = {}        # 마지막 답으로 적힌 줄이 달라진 파일 {번호: {앞의 검출 번호: 지금의 검출 번호}}
        self._pl = self._cells = (None,)
        self._pack = ""               # 하나로 묶을 때 만들 파일의 이름 — 실행 화면에 적은 것

    @property
    def running(self) -> bool:
        return bool(self.job and self.job["running"])

    # ------------------------------------------------------------ 파일의 자리와 수
    def _places(self) -> tuple:
        key = self.sc._gen, self.sc.touched, len(self.sc.files)
        if self._pl[0] != key:
            with self.sc.lock:
                files = list(self.sc.files)
            self._pl = key, files, [R.place(f) for f in files]
        return self._pl[1], self._pl[2]

    @staticmethod
    def _decided(f) -> bool:
        """읽지 못한 파일 가운데 이번에 정한 것 — 읽지 못한 파일 칸에 남겨 두고 바꿀 수 있게 한다."""
        e = f.get("end") or {}
        return bool(e.get("unread")) and e.get("what") in ("keep", "seen")           # 지우거나 보관한 것은 끝난 일이라 더는 바꿀 수 없다

    @staticmethod
    def _found(f) -> int:
        """찾은 것의 수. 많이 나온 파일은 앞쪽만 적어 두므로(상세 상한) 적어 둔 줄보다 많을 수 있다."""
        return f["total"] + f.get("fp_count", 0)

    def counts(self) -> dict:
        files, at = self._places()
        c, plan = Counter(at), Counter(f["plan"] for f in files if f.get("plan"))
        planned = sum(1 for f, p in zip(files, at) if p == "todo" and f.get("plan"))
        un = [f for f, p in zip(files, at) if p == "unread" or self._decided(f)]
        return {"files": len(files), "found": sum(map(self._found, files)), "todo": c["todo"], "planned": planned, "unread": len(un), "fin": c["fin"], "none": c["none"], "empty": c["empty"],
                "unread_set": sum(1 for f in un if f.get("plan") or f.get("end")), "del": plan["del"], "lock": plan["lock"],
                "stale": len(self.sc.stale), "undo": self._last()}

    def _last(self):
        return {"id": self.hist[-1]["id"], "label": self.hist[-1]["label"]} if self.hist else None

    # ------------------------------------------------------------ 목록
    def _listed(self, tab: str, text: str = "", folder: str = "") -> list:
        files, at = self._places()
        t = (text or "").strip().lower()
        return [f for f, p in zip(files, at) if (p == tab or tab == "unread" and self._decided(f))
                and (not t or t in f["path"].lower()) and (not folder or f["path"].startswith(folder))]

    def ids(self, tab: str = "todo", text: str = "", folder: str = "") -> list:
        """[모두 고르기]: 지금 거른 목록 전체의 파일 번호 (다른 쪽에 있는 것까지)."""
        return [f["index"] for f in self._listed(tab, text, folder)]

    def hard(self, indices) -> dict:
        """고른 파일을 그대로 두기 전에 알릴 말 (암호화해야 하는 정보가 들어 있을 때)."""
        return {"text": self._hard(self._pick(indices))}

    def files(self, tab: str = "todo", sort: str = "risk", text: str = "", folder: str = "", offset: int = 0, limit: int = LIST) -> dict:
        files, at = self._places()
        L = self._listed(tab, text, folder)
        if tab == "todo":
            L.sort(key={"old": lambda f: (f.get("mtime_ns") or 0, f["path"]), "many": lambda f: (-f["total"], f["path"]),
                        "name": lambda f: (f["name"].lower(), f["path"])}.get(
                sort, _risky))
            self.order = [f["index"] for f in L]
        elif tab == "fin":
            L.sort(key=lambda f: (ended(f).get("at") or "", -f["index"]), reverse=True)
        elif tab == "unread":                           # 까닭이 같은 것끼리 — 여러 개를 골라 한꺼번에 정하기 쉽게
            L.sort(key=lambda f: (f["end"]["kind"] if self._decided(f) else R.unread(f)[0], f["path"]))
        out = {"tab": tab, "total": len(L), "offset": offset, "counts": self.counts(),
               "rows": [getattr(self, "_row_" + tab)(f) for f in L[offset: offset + limit]]}
        if tab == "todo":
            out["next"] = next((f["index"] for f in L if not f.get("plan")), None)
            dirs = Counter(os.path.dirname(f["path"]) + os.sep for f, p in zip(files, at) if p == "todo")
            out["folders"] = [{"path": d, "name": self._folder(d.rstrip("\\/")), "n": n} for d, n in dirs.most_common(200)] if len(dirs) > 1 else []
        if tab == "fin":
            out["ran"] = sum(1 for f in L if self._ran(f))
        if tab != "fin":
            out["facts"] = self.facts(*(("dirs", "off") if tab == "unread" else ("answers", "stale")))
        if text and text.strip() and not L:
            out["other"] = self._elsewhere(tab, text.strip().lower())
        return out

    def _elsewhere(self, tab: str, text: str) -> str:
        """찾는 말이 이 목록에 없을 때: 다른 칸에 있는지, 읽었지만 나온 것이 없었는지, 검사한 파일 가운데 아예 없는지."""
        files, at = self._places()
        c = Counter("none" if p == "empty" else p for f, p in zip(files, at) if text in f["path"].lower())
        name = {"todo": "‘정리할 파일’에", "unread": "‘읽지 못한 파일’에", "fin": "‘끝낸 파일’에", "none": "개인정보가 나오지 않은 파일에", tab: "다른 폴더에"}
        L = [f"{say} {c[p]:,}개" for p, say in name.items() if c[p]]
        return ", ".join(L) + " 있습니다." if L else f"검사한 파일 {len(files):,}개 가운데 없습니다. 다른 말로 찾아보세요."

    def facts(self, *only) -> list:
        """검사하며 알게 된 것: [{k, t 한 줄, sub, more 자세히 [..], warn}]. 파일 하나에만 딸린 것은 그 파일의 알림(_notes)에 있다."""
        files, at = self._places()
        dirs, off, out = self.sc.unreadable_dirs, self.sc.skipped_by_type, []

        def add(k, n, t, sub, make, warn=False, act=""):
            if n and (not only or k in only):
                L = make()
                out.append({"k": k, "t": t.format(f"{n:,}"), "sub": sub, "warn": warn, "act": act,
                            "more": L[:FACTS] + ([f"그 밖에 {len(L) - FACTS:,}개가 더 있습니다. 엑셀로 저장하면 모두 볼 수 있습니다."] if len(L) > FACTS else [])})

        def of(test, say):
            L = [f for f, p in zip(files, at) if test(f, p)]
            return len(L), lambda: [f"{f['path']}{say(f)}" for f in L]
        add("answers", self.sc.unread_answers, "전에 한 답을 이 결과에 적용하지 못했습니다", "답을 적어 둔 아래 파일을 읽지 못해, 전에 ‘맞음’이나 ‘아님’으로 답한 것이 답하지 않은 것으로 나올 수 있습니다. 답은 지워지지 않았습니다. "
            "이 파일을 쓰고 있는 프로그램이 있으면 닫고 [다시 적용]을 눌러 주세요.", lambda: [A._path()], True, "다시 적용")
        add("stale", len(self.sc.stale), "답을 모두 적용하려면 다시 읽어야 하는 파일 {}개", "찾은 것이 많아 앞쪽만 적어 둔 파일 등입니다. 적어 두지 않은 것에도 답을 적용하려면 파일을 다시 읽어야 하고, 그 전에는 건수가 맞지 않을 수 있습니다. "
            "결과를 저장할 때에는 먼저 다시 읽습니다.", lambda: [files[i]["path"] for i in sorted(self.sc.stale)], True, "지금 다시 읽기")
        add("dirs", len(dirs), "열지 못한 폴더 {}곳", "이 폴더 안의 파일은 검사하지 못했습니다. 폴더를 열 수 있는 권한을 받은 뒤 다시 검사해 주세요.",
            lambda: [f"{d['path']} — {d['reason']}" for d in dirs], True)
        add("off", sum(off.values()), "설정에서 끈 형식의 파일 {}개", "검사하지 않았습니다. 설정의 ‘파일 형식’에서 켜고 다시 검사하면 읽습니다.",
            lambda: [f"{GROUP_NAME.get(g, g)} {n:,}개" for g, n in sorted(off.items(), key=lambda x: -x[1])])
        if only and not {"link", "pii", "masked", "none"} & set(only):
            return out
        n, make = of(lambda f, p: f.get("real_path"), lambda f: f" → {f['real_path']}")
        add("link", n, "연결 폴더로 이어진 곳의 파일 {}개", "고른 폴더 안에 다른 곳으로 이어진 폴더가 있어 그곳의 파일도 검사했습니다. 지우거나 보관하면 실제 위치의 파일이 바뀝니다.", make)
        n, make = of(lambda f, p: f.get("is_pii_file"), lambda f: f" — {f.get('pii_file_reason', '')}")
        add("pii", n, "개인정보파일일 수 있는 파일 {}개", "같은 항목이 여러 행에 되풀이되는 표입니다. 개인정보를 쉽게 찾을 수 있게 정리한 파일이면 개인정보 보호법에 따라 관리해야 합니다.", make)
        _, make = of(lambda f, p: f.get("masked_count"), lambda f: f" — {f['masked_count']:,}건")
        add("masked", sum(f.get("masked_count") or 0 for f in files), "이미 가려진 값 {}건", "가려서 적은 값이어서 개인정보로 세지 않았습니다.", make)
        n, make = of(lambda f, p: p in ("none", "empty"), lambda f: " — 검사할 내용이 없음" if R.place(f) == "empty" else "")
        add("none", n, "나온 것이 없는 파일 {}개", "검사했지만 개인정보가 나오지 않은 파일입니다.", make)
        return out

    def _folder(self, d: str) -> str:
        """폴더를 검사한 곳의 이름부터 적은 짧은 글 (예: 문서\\민원). 이름이 같은 곳을 함께 검사했으면 헷갈리지 않게 전체 경로."""
        roots = [t.rstrip("\\/") for t in self.sc.targets]
        names = Counter(os.path.basename(t).lower() for t in roots)
        for t in sorted(roots, key=len, reverse=True):
            if (d == t or d.startswith(t + os.sep)) and names[os.path.basename(t).lower()] == 1 and os.path.basename(t):
                return os.path.basename(t) + d[len(t):]
        return d

    def _base(self, f) -> dict:
        d = {"i": f["index"], "name": f["name"], "path": f["path"], "at": f.get("real_path") and os.path.dirname(f["real_path"]) or self._folder(os.path.dirname(f["path"])), "real": bool(f.get("real_path")),
             "plan": f.get("plan") or "", "zip": bool(f.get("docs"))}
        if f.get("mtime_ns"):
            ts = f["mtime_ns"] / 1e9
            d.update(day=day_text(ts), ago=ago_text(ts))
        return d

    def _row_todo(self, f) -> dict:
        top, low = R.contents(f["counts"], R.tags(f))
        check = f["status"] == "need_check"                    # '의심'만 있고 아직 맞다고 답한 것이 없음
        d = dict(self._base(f), n=f["total"], docs=f.get("docs") or 0, top=top, low=low, check=check, risk="" if check else f["max_risk"],
                 answered=f.get("ok_count", 0) + f.get("fp_count", 0), partial=bool(f.get("partial")))
        if d["docs"]:
            d["hit"] = self.view(f).docs
        return d

    def _row_unread(self, f) -> dict:
        e = f.get("end") or {}
        kind, why, how = (e["kind"], e["cause"], "") if self._decided(f) else R.unread(f)
        return dict(self._base(f), kind=kind, why=why, short=R.short(why), how=how, said=e.get("opt", ""), pieces=f.get("pieces") or 0, skips=R.n_missed(f) if f.get("zip_skipped") else 0)

    @staticmethod
    def _ran(f) -> bool:
        return ended(f)["what"] in RAN

    def _row_fin(self, f) -> dict:
        e = ended(f)
        w = e["what"]
        d = dict(self._base(f), what=DID.get(w, w), did=w, day=day_text(time.mktime(time.strptime(e["at"], "%Y-%m-%d %H:%M"))) if e.get("at") else "",
                 why=e.get("why") or "", rest=e.get("rest") or "", vault=bool(e.get("vault")), ran=self._ran(f))
        if w == "encrypt" and e.get("zip"):
            d["name"] = os.path.basename(e["zip"])
        spot = e.get("zip") if w == "encrypt" and not e.get("vault") else f["path"] if w in ("encrypt", "fix") else ""
        d["spot"] = spot if spot and os.path.isabs(spot) else ""              # [위치 열기]로 열 수 있는 것 (옛 결과에는 보관본의 이름만 있다)
        if not d["ran"]:
            d["ans"] = "검사하지 못함" if e.get("unread") else R.answers_text(*self._said(f, e)) or "이번에는 읽지 않음"
        return d

    @staticmethod
    def _said(f, e) -> tuple:
        if e.get("said"):
            return tuple(e["said"])
        ok, no = f.get("ok_count", 0), f.get("fp_count", 0)
        return ok, no, f["total"] - ok

    # ------------------------------------------------------------ 파일 하나
    @staticmethod
    def _listing(f) -> tuple:
        """적힌 줄이 무엇인지의 표. 답만 바뀌면 그대로고, 다시 읽었거나 검사할 때 뺀 줄이 나오고 들어가면 달라진다 (answers.lay)."""
        return f["path"], f.get("mtime_ns"), len(f["findings"]), f.get("rescanned"), tuple(n for n, _ in f.get("hid") or ())

    def _mark(self, f) -> str:
        """_listing 을 짧게. 화면은 검출을 번호로 부르므로, 이것이 달라졌으면 같은 번호가 다른 줄일 수 있다."""
        return f"{zlib.crc32(repr(self._listing(f)).encode()):08x}"

    def same_rows(self, i: int, sig: str) -> bool:
        """화면이 sig 를 받은 뒤로 이 파일에 적힌 줄이 그대로인가. sig 가 없으면 묻지 않은 것으로 본다."""
        return not sig or sig == self._mark(self.sc.files[i])

    def view(self, f) -> R.FileView:
        """이 파일의 묶음. 답이 바뀌어도 줄이 그대로면 기억해 둔 것을 쓴다."""
        sig = self._listing(f)
        got = self._views.pop(f["index"], None)
        if not got or got[0] != sig:
            got = sig, R.FileView(f)
        self._views[f["index"]] = got                          # 가장 최근 것이 맨 뒤
        while len(self._views) > 1 and sum(v[0][2] for v in self._views.values()) > VIEW_ROWS:
            self._views.pop(next(iter(self._views)))
        return got[1]

    def _near(self, i: int) -> tuple:
        """목록에서의 자리: (몇 번째, 모두 몇 개, 앞 파일, 다음 파일). 끝낸 파일은 건너뛴다."""
        files, at = self._places()
        L = [k for k in self.order if k < len(files) and (at[k] == "todo" or k == i)]
        if i not in L:
            L = [f["index"] for f, p in zip(files, at) if p == "todo" or f["index"] == i]
        k = L.index(i)
        on = at[i] == "todo"
        return (k + 1 if on else 0), len(L) - (not on), L[k - 1] if k else None, L[k + 1] if k + 1 < len(L) else None

    def file(self, i: int, q: dict = None) -> dict:
        """파일 하나의 화면. q: opened 펼친 묶음 · show {묶음: 보여 줄 수} · sel 고른 값 · ask 묻는 묶음 · next {key, after} 다음 물음을 찾아 줌 ·
        enter 처음 열 때(의심만 있으면 물음부터) · to 표에서 고른 검출(그 묶음을 펼쳐 보여 줌) · skip 넘어간 값 · offset 묶음의 쪽 ·
        sig 이 번호들을 얻은 화면의 sig. 그 뒤 적힌 줄이 달라졌으면(moved) 번호로 된 것은 모두 버리고 처음 물음부터 찾는다."""
        q = q or {}
        f = self.sc.files[int(i)]
        sig = self._mark(f)
        moved = not self.same_rows(f["index"], q.get("sig"))
        if moved:
            q = {"next": {}} if q.get("next") else {}
        rows, v, at = f["findings"], self.view(f), R.place(f)
        open_ = at in ("todo", "unread")
        sel, key = [s for s in q.get("sel") or () if 0 <= s < len(rows)], str(q.get("ask") or "")
        opened = {str(k) for k in q.get("opened") or ()}
        only = bool(rows) and all(x["grade"] == "suspect" for x in rows)
        if q.get("to") is not None and 0 <= int(q["to"]) < len(rows):
            g, k = v.place(int(q["to"]))
            sel = [g.items[k][1][0]]
            opened |= {g.key} if len(g.items) > 1 else set()
            key = g.key if g.doubt and open_ and not v.answer_of(rows, g.items[k]) else ""
        nxt = q.get("next") or ({} if q.get("enter") and only and open_ and not f.get("plan") else None)
        if nxt is not None and open_:
            key, one = v.ask(rows, str(nxt.get("key") or ""), nxt.get("after"), q.get("skip") or ())
            sel = [] if one is None else [one]
        if key and (sel or nxt is not None):
            opened.add(key)
        n, of, prev, nx = self._near(f["index"])
        offset = int(q.get("offset") or 0)
        if sel:
            offset = int(v.place(sel[0])[0].key) // R.PAGE * R.PAGE
        found, grades = self._found(f), Counter(f.get("grade_counts") or {}) + Counter(x["grade"] for x in rows if x.get("fp"))
        if sum(grades.values()) != found:                  # 줄로 다 적지 못한 '아님'이 있음 — 그 등급은 알 수 없으므로 모자란 수를 보이지 않는다
            grades.clear()
        d = dict(self._base(f), kind=f.get("format") or "", size=size_text(f.get("size") or 0), place=at, n=found, listed=len(rows), docs=f.get("docs") or 0, hit=v.docs, only=only,
                 grades=[{"g": g, "n": grades[g]} for g in ("sure", "likely", "suspect") if grades[g]], left=sum(1 for x in rows if x["grade"] == "suspect" and not R.said(x)),
                 firm=sum(1 for x in rows if x["grade"] != "suspect" and R.said(x) != "no"),
                 pos=n, of=of, prev=prev, next=nx, groups=v.rows_view(rows, opened, q.get("show"), offset, sel), n_groups=len(v.groups), offset=offset,
                 ask=key if key and v.group(key) else "", sel=sel, opened=sorted(opened), hard=self._hard([f]), stale=f["index"] in self.sc.stale, notes=self._notes(f),
                 unseen_total=0, undo=self._last(), counts=self.counts(), sig=sig, moved=moved)
        d["unseen_total"] = len(rows) - sum(g["n"] - g["unseen"] for g in d["groups"])         # 화면에 나올 수 있는 것보다 많은 것
        d["card"] = self._card(f, v, sel, d["ask"])
        if at in ("none", "empty"):
            d["end"] = {"what": "나온 것이 없는 파일", "did": "", "why": "", "gone": False, "ran": True}
        elif not open_:
            e = ended(f)
            d["end"] = {"what": DID.get(e["what"], e["what"]), "did": e["what"], "why": e.get("why") or "", "gone": f["status"] == "removed", "ran": self._ran(f)}
        return d

    def _card(self, f, v, sel, key) -> dict:
        rows = f["findings"]
        c = v.card(rows, sel, key if not sel else "")
        if c and c["one"]:
            s = sel[0]
            c["law"] = type_basis(c["tid"])
            here, others = self._same(f, rows[s])
            c["same"] = " · ".join(([f"이 파일에 {len(here):,}곳"] if len(here) > 1 else []) + ([f"다른 파일 {len(others):,}개"] if others else []))
            c["spots"], c["n_here"] = [rows[j]["location"] for j in here[:SAME]] if len(here) > 1 else [], len(here)
            c["others"] = [{"i": j, "s": k, "name": self.sc.files[j]["name"], "path": self.sc.files[j]["path"], "n": n} for j, n, k in others[:SAME]]
            c["n_others"] = len(others)
        return c

    def _same(self, f, x) -> tuple:
        """같은 값이 있는 곳: (이 파일의 검출 번호들, [(다른 파일 번호, 건수, 그 파일의 첫 검출 번호)…]). 값 지문에는 항목도 들어 있다."""
        v, k, here, others = x.vh, gkey(x), [], []
        for g in list(self.sc.files):
            rows = self.sc._compact_findings(g)
            hit = [j for j, y in enumerate(rows) if (y.vh == v if v else gkey(y) == k)]
            if g["index"] == f["index"]:
                here = hit
            elif hit:
                others.append((g["index"], len(hit), hit[0]))
        return here, sorted(others, key=lambda o: self.sc.files[o[0]]["path"].lower())

    @staticmethod
    def _hard(files) -> str:
        """그대로 둘 때 알릴 말: 업무용 PC에 저장할 때 암호화해야 하는 정보 (안전성 확보조치 기준 제7조제5항 — 고유식별정보는 누구의 것이든,
        카드·계좌번호는 이용자의 것일 때). '의심'은 빼고 센다."""
        c = Counter(x["type_id"] for f in files for x in f["findings"] if x["grade"] != "suspect" and not x.get("fp"))
        A_, B_ = {t: c[t] for t in ("rrn", "frn", "passport", "driver") if c[t]}, {t: c[t] for t in ("card", "account") if c[t]}

        def text(d):
            L = [f"{TYPE_NAMES[t]} {n:,}건" for t, n in R.kinds(d)]
            return " · ".join(L)
        if A_:
            return f"{text(A_)}이 들어 있습니다. 업무용 PC에 저장할 때는 암호화해야 하는 정보입니다."
        return f"{text(B_)}이 들어 있습니다. 서비스 이용자의 정보라면 업무용 PC에 저장할 때 암호화해야 합니다." if B_ else ""

    @staticmethod
    def _notes(f) -> list:
        """파일 이름 아래에 적을 알림: [{t 한 줄, more 자세히 [..], warn}]"""
        out = []

        def add(t, more=(), warn=False):
            out.append({"t": t, "more": list(more), "warn": warn})
        if f.get("partial"):
            why, more, how = R.half_read(f["partial"])
            add("일부만 검사했습니다", [f"{why} — {more}", how], True)
        if f.get("is_pii_file"):
            add("개인정보파일일 수 있습니다", [f"같은 항목이 여러 행에 되풀이됩니다: {f.get('pii_file_reason', '')}",
                                 "개인정보를 쉽게 찾을 수 있게 정리한 파일이면 개인정보 보호법에 따라 관리해야 합니다."])
        if f.get("sensitive"):
            add("민감정보가 함께 있습니다: " + ", ".join(f["sensitive"]), ["건강·사상 같은 정보가 개인을 알아볼 수 있는 정보와 같은 곳에 있습니다. 접근 권한을 최소로 해 주세요."])
        if f.get("truncated"):
            cap = re.search(r"앞쪽 ([\d,]+)건씩", f.get("message") or "")          # 안의 문서마다 앞쪽만 적은 압축 (D-215)
            add(f"안의 파일 {f.get('cut_files') or 1:,}개는 찾은 것이 많아 앞쪽 {cap[1]}건씩만 적었습니다" if cap else f"찾은 것이 많아 앞쪽 {len(f['findings']):,}건만 적었습니다",
                ["건수는 모두 센 것입니다. 파일을 나눠 검사하면 나머지도 볼 수 있습니다."])
        if f.get("zip_skipped"):
            L, n = f["zip_skipped"], R.n_missed(f)
            add(f"{'메일' if f.get('ext') in MAIL_EXT else '압축'} 안에서 검사하지 못한 파일 {n:,}개", [f"{x['name']} — {x['reason']}" for x in L] + ([f"그 밖에 {n - len(L):,}개가 더 있습니다."] if n > len(L) else []), True)
        if f.get("real_path"):
            add("연결 폴더로 이어진 곳의 파일입니다", [f"실제 위치: {f['real_path']}", "지우거나 보관하면 실제 위치의 파일이 바뀝니다."])
        if f.get("pieces"):
            add(f"여러 조각으로 나눈 압축입니다 — 조각 {f['pieces']}개를 함께 검사했습니다", ["지우거나 보관하면 이 조각만 바뀝니다. 같은 폴더의 나머지 조각도 함께 정리해 주세요."])
        if f.get("video_report"):
            add("동영상 검사", f["video_report"])
        if f.get("masked_count"):
            add(f"이미 가려진 값 {f['masked_count']:,}건은 세지 않았습니다")
        return out

    # ------------------------------------------------------------ 답
    def answer_file(self, i: int, what: dict, verdict: str, reason: str = "") -> dict:
        """파일 화면에서 한 답. what: items 고른 값(첫 검출 번호) / group 묶음(left 면 아직 답하지 않은 것만) / all 모두 · sig 화면이 받은 file 의 sig.
        묶음이나 모두에 답할 때 unseen 은 화면에 나오지 않은 건수 — 몇 건을 보고 답했는지 답 기록과 결과 저장에 남긴다 (D-237)."""
        f = self.sc.files[int(i)]
        if not self.same_rows(f["index"], what.get("sig")):
            return MOVED
        rows, v = f["findings"], self.view(f)
        if what.get("all"):
            seqs = list(range(len(rows)))
        elif what.get("group") is not None:
            g = v.group(str(what["group"]))
            seqs = [s for item in g.items if not what.get("left") or not v.answer_of(rows, item) for s in item[1]]
        else:
            seqs = [s for a in what.get("items") or () for s in v.place(int(a))[0].items[v.place(int(a))[1]][1]]
        if not what.get("items") and len(seqs) > 1:
            hid = min(int(what.get("unseen") or 0), len(seqs))
            reason = reason or (f"{len(seqs):,}건 가운데 {len(seqs) - hid:,}건을 보고 답함" if hid else f"{len(seqs):,}건에 한꺼번에 답함")
        return self._answer([(f["index"], seqs)], verdict, reason=reason)

    def about(self, indices) -> dict:
        """고른 파일을 한꺼번에 ‘개인정보가 아닌 파일’로 표시하기 전에 알릴 것: 찾은 것이 많은 파일부터 이름과 건수, 그 가운데 ‘확실’·‘가능성 높음’인 것의 수."""
        L = sorted(self._pick(indices), key=lambda f: (-len(f["findings"]), f["name"]))
        firm = {f["index"]: sum(1 for x in self.sc._compact_findings(f) if x.grade != "suspect" and not is_fp(x)) for f in L}
        return {"n": sum(len(f["findings"]) for f in L), "firm": sum(firm.values()), "firm_files": sum(1 for n in firm.values() if n), "files": len(L),
                "list": [{"name": f["name"], "n": len(f["findings"])} for f in L[:8]]}

    def answer_files(self, indices, verdict: str) -> dict:
        """고른 파일들에서 찾은 것 모두에 답한다."""
        L = self._pick(indices)
        return self._answer([(f["index"], range(len(f["findings"]))) for f in L], verdict, reason=f"파일 {len(L):,}개의 {sum(len(f['findings']) for f in L):,}건에 한꺼번에 답함")

    def answer_row(self, i: int, s: int, verdict: str, scope: str = "one", grouped: bool = False, sig: str = "") -> dict:
        """표에서 고른 줄에 한 답. scope: one 이 한 건 / col 같은 열 / doc 이 파일의 같은 값 / every 모든 파일의 같은 값 / kind 이 파일의 같은 항목. sig: 표의 그 줄에 있던 sig.
        돌려주는 것에 at 답한 줄의 지금 자리 (답을 지워 줄이 빠졌으면 없음) · next 아직 답하지 않은 다음 줄."""
        if scope not in SCOPES:
            return {"error": "알 수 없는 범위입니다."}          # 모르는 이름을 '이 한 건'으로 보지 않는다 (D-264)
        f = self.sc.files[int(i)]
        if not self.same_rows(f["index"], sig):
            return MOVED
        scope = "doc" if grouped and scope == "one" else scope
        parts = [(f["index"], self._reach(f, int(s), scope))]
        if scope == "every" and not verdict:                    # 답을 지우는 것은 파일마다
            k = gkey(f["findings"][int(s)])
            parts += [(j, [n for n, y in enumerate(self.sc.files[j]["findings"]) if gkey(y) == k]) for j, *_ in self._same(f, f["findings"][int(s)])[1]]
        refs = self._cells[1]["refs"] if len(self._cells) > 1 else []          # 답하기 전에 보고 있던 표의 차례
        out = self._answer(parts, verdict, scope)
        if out.get("ok"):
            out["at"] = self._now_at(f["index"], int(s))
            if verdict:
                out["next"] = self._next_yet(refs, f["index"] << 32 | int(s))
        return out

    def _now_at(self, i: int, s: int):
        """마지막 답을 하기 전의 검출 번호 → 지금의 자리 [파일 번호, 검출 번호]. 지금은 적혀 있지 않으면 None."""
        s = self._moves[i].get(s) if i in self._moves else s
        return None if s is None or s >= len(self.sc.files[i]["findings"]) else [i, s]

    def _next_yet(self, refs, r: int):
        """표에서 답한 줄 다음의 아직 답하지 않은 줄 [파일 번호, 검출 번호]. 끝까지 없으면 처음부터 찾는다."""
        k = refs.index(r) if r in refs else -1
        for q in (*refs[k + 1:], *refs[:max(k, 0)]):
            at, f = self._now_at(q >> 32, q & 0xFFFFFFFF), self.sc.files[q >> 32]
            if at and not R.said(f["findings"][at[1]]) and R.place(f) in ("todo", "unread"):
                return at
        return None

    def _moved(self, was: dict) -> dict:
        """was {파일 번호: 앞 결과} 가운데 적힌 줄이 달라진 파일의 {앞의 검출 번호: 지금의 검출 번호}. 같은 자리의 같은 값이면 같은 줄로 본다."""
        out = {}
        for i, a in was.items():
            b = self.sc.files[i]
            if a is not b and self._listing(a) != self._listing(b):
                at: dict = {}
                for k, x in enumerate(b["findings"]):
                    at.setdefault(self._item(x)[:2] + (gkey(x),), k)
                out[i] = {s: at[k] for s, x in enumerate(a["findings"]) if (k := self._item(x)[:2] + (gkey(x),)) in at}
        return out

    def _reach(self, f, s: int, scope: str) -> list:
        rows = f["findings"]
        x, k = rows[s], None
        if scope == "col":
            k = col_key(x["location"])
            if not k:
                g, _ = self.view(f).place(s)
                return [j for _, L in g.items for j in L]
            return [j for j, y in enumerate(rows) if y["type_id"] == x["type_id"] and col_key(y["location"]) == k]
        if scope in ("doc", "every"):
            k = gkey(x)
            return [j for j, y in enumerate(rows) if y["type_id"] == x["type_id"] and gkey(y) == k]
        return [j for j, y in enumerate(rows) if y["type_id"] == x["type_id"]] if scope == "kind" else [s]

    def answer_table(self, q: dict, verdict: str) -> dict:
        """표에서 거른 것 가운데 아직 답하지 않은 것 모두에 답한다."""
        by: dict = {}
        for r in self._table(dict(q, answer=q.get("answer") or "yet", group=False))["refs"]:
            if not R.said(self.sc.files[r >> 32]["findings"][r & 0xFFFFFFFF]):
                by.setdefault(r >> 32, []).append(r & 0xFFFFFFFF)
        return self._answer(list(by.items()), verdict, reason=f"표에서 {sum(map(len, by.values())):,}건에 한꺼번에 답함")

    def _answer(self, parts, verdict: str, scope: str = "one", reason: str = "") -> dict:
        if self.running:
            return BUSY
        want: dict = {}                                         # {파일 번호: 검출 번호} — 겹쳐 고른 것은 한 번만
        for i, seqs in parts:
            want.setdefault(i, set()).update(seqs)
        if verdict not in WORD or not any(want.values()):
            return {"error": "답할 것을 골라 주세요."}
        with self.lock:
            files, self._moves = self.sc.files, {}
            targets, bad, n, types = set(), [], 0, set()
            try:
                with A.together():                              # 파일이 많아도 저장은 한 번
                    before = A.snapshot()
                    for i, seqs in ((i, sorted(s)) for i, s in want.items() if s):
                        f = files[i]
                        try:
                            targets |= self._write(f, seqs, verdict, scope, reason, want)
                            n += len(seqs)
                            types |= {f["findings"][s]["type_id"] for s in seqs}
                        except (A.ActionError, OSError, ValueError) as e:
                            bad.append(self._bad(f, e, "답을 적지 못했습니다"))
                    ch = A.changes(before)
            except (A.ActionError, OSError) as e:
                return {"error": str(e) if isinstance(e, A.ActionError) else f"답을 적지 못했습니다 ({type(e).__name__})"}
            if not ch:
                return dict(bad[0], bad=bad) if bad else {"ok": True, "n": n, "moved": [], "bad": [], "undo": self._last()}
            was = {i: files[i] for i in targets | self.sc.stale}
            self._settle(sorted(targets))
            self._moves = self._moved(was)
            back = sum(self._back(files[i]) - self._back(was[i]) for i in self._moves)
            plans, moved = {}, []
            for i in targets:
                if R.place(files[i]) == "fin":
                    if files[i].get("plan"):
                        plans[i] = files[i]["plan"]
                        self.sc.patch(i, plan=None)
                    if R.place(was[i]) != "fin":
                        moved.append(files[i]["name"])
            what = f"{TYPE_NAMES[next(iter(types))]} " if len(types) == 1 else ""
            label = f"{what}{n:,}건에 " + {"ok": "맞다고 답함", "no": "아니라고 답함", "": "답한 것을 지움"}[verdict]
            self._push(label, ch=ch, path=files[next(iter(want))]["path"], plans=plans, targets=sorted(targets))
            self.changed()
            return {"ok": True, "n": n, "what": what.strip(), "moved": moved, "bad": bad, "back": back, "undo": self._last()}

    @staticmethod
    def _back(f) -> int:
        """검사할 때 뺐지만 사람이 그 값에 답해 나온 줄의 수 (answers.lay)."""
        return sum(1 for x in f["findings"] if x.get("gone"))

    def _settle(self, indices) -> None:
        """바뀐 답을 결과에 맞춘다. 다시 읽어야 맞는 파일은 금방 읽을 수 있으면 바로 읽고, 아니면 다시 읽을 파일로 남겨 화면에 알린다."""
        self.sc.apply_answers(indices)
        self.refresh(QUICK)

    @staticmethod
    def _bad(f, e, text: str) -> dict:
        return {"i": f["index"], "name": f["name"], "error": str(e) if isinstance(e, A.ActionError) else f"{text} ({type(e).__name__})",
                **({"changed": True} if isinstance(e, A.ScannedChanged) else {})}

    def _write(self, f, seqs, verdict: str, scope: str = "one", reason: str = "", want: dict = None) -> set:
        """답을 답 기록에 적는다. 돌려주는 것: 답이 걸릴 수 있는 파일 번호 — 내용이 같은 파일에도 걸리므로 크기가 같은 파일 모두."""
        rows, path, seen = f["findings"], f["path"], A.scan_mark(f)
        A.check_seen(path, seen)
        targets = {g["index"] for g in self.sc.files if g["size"] == f["size"]}
        if not verdict:
            return targets | self._clear(f, seqs, seen, want or {f["index"]: set(seqs)})
        no, word = verdict == "no", WORD[verdict]
        pick = [rows[s] for s in seqs]
        types = dict.fromkeys(x["type_id"] for x in pick)
        rest: list = []

        def col_rule(t, c):
            (A.mark_file_col if no else A.confirm_file_col)(path, t, c, reason, seen)

        def type_rule(t):
            (A.mark_file_type if no else A.confirm_file_type)(path, t, reason, seen)
        if scope == "every" and all(x.get("vh") for x in pick):
            values = {(x["vh"], x["type_id"]): x["masked"] for x in pick}
            for (vh, t), masked in values.items():
                (A.mark_value if no else A.confirm_value)(vh, t, masked, path, reason)
            targets |= self._having({vh for vh, _ in values}) | self._cut(types)
        elif scope == "kind":
            for t in types:
                type_rule(t)
        elif scope == "col" and all(col_key(x["location"]) for x in pick):
            for t, c in dict.fromkeys((x["type_id"], col_key(x["location"])) for x in pick):
                col_rule(t, c)
        elif len(seqs) <= WIDE:
            rest = pick
        else:                                                   # 많으면 자리마다 적지 않고 넓은 답 하나로 — 고른 것이 그 열·항목의 모두일 때만
            want, cols = set(seqs), Counter((x["type_id"], col_key(x["location"])) for x in pick)
            every = Counter((x["type_id"], col_key(x["location"])) for x in rows)
            whole = {t for t in types if all(s in want for s, x in enumerate(rows) if x["type_id"] == t)}
            for t in whole:
                type_rule(t)
            wide = {k for k, n in cols.items() if k[0] not in whole and k[1] and n == every[k]}
            for t, c in wide:
                col_rule(t, c)
            rest = [x for x in pick if x["type_id"] not in whole and (x["type_id"], col_key(x["location"])) not in wide]
        if rest:
            A.answer_locations(path, [self._item(x) for x in rest], word, reason, seen)
        if len(rest) < len(pick):                               # 넓은 답보다 앞서는 답이 남아 있는 자리에는 자리마다도 — 마지막에 한 답이 이긴다
            self._insist(f, pick, verdict, reason)
            for g in (self.sc.files[i] for i in (sorted(self._having({pick[0]["vh"]}) - {f["index"]}) if scope == "every" else ())):
                try:
                    self._insist(g, [x for x in g["findings"] if x.vh == pick[0].vh], verdict, reason)
                except (A.ActionError, OSError):
                    pass                                        # 검사한 뒤 바뀐 파일 — 다시 검사할 때 이 값의 답이 걸린다
        return targets

    def _insist(self, f, rows, verdict: str, reason: str):
        judge = self._rules(f).judge
        left = [x for x in rows if self._word(judge(x["type_id"], x["location"], x.get("vh") or "")) != verdict]
        if left:
            A.answer_locations(f["path"], [self._item(x) for x in left], WORD[verdict], reason, A.scan_mark(f))

    @staticmethod
    def _item(x) -> tuple:
        return x["type_id"], x["location"], x["masked"], x.get("vh") or ""

    @staticmethod
    def _word(judged: tuple) -> str:
        return "no" if judged[0] else "ok" if judged[1] else ""

    def _rules(self, f) -> Answers:
        return Answers(A.exceptions_for_scan(), f["size"], lambda: A.file_print(f["path"]))

    def _having(self, values: set) -> set:
        """이 값 지문이 나온 파일 번호. 검사할 때 뺀 줄에만 있는 파일도 — 값에 답하면 그 줄이 나온다 (answers.shown)."""
        want = {bytes.fromhex(v) for v in values}
        return {g["index"] for g in self.sc.files if any(x.vh in want for x in self.sc._compact_findings(g)) or any(x["vh"] in values for _, x in g.get("hid") or ())}

    def _cut(self, types) -> set:
        """이 항목을 줄로 다 적지 못한 파일 번호 — 값에 한 답은 적지 않은 것에도 걸릴 수 있다 (answers.reapply 가 다시 읽을지 정한다)."""
        return {g["index"] for g in self.sc.files if not unlisted(g).isdisjoint(types)}

    def _clear(self, f, seqs, seen, picked: dict) -> set:
        """답을 지운다. 그 답이 고른 것(picked {파일 번호: 검출 번호})에만 걸린 넓은 답(열·항목·값)이면 그 답째 지우고, 다른 것에도 걸리면 이 자리만 뺀다."""
        rows, path, want = f["findings"], f["path"], picked[f["index"]]
        rules, sha, targets, wide = self._rules(f), A.file_print(path), set(), {}
        for s in seqs:
            for rule in rules.wide(*(rows[s].get(k) or "" for k in ("type_id", "location", "vh"))):
                wide[rule] = None
        for kind, key in wide:
            if kind in ("values", "ok_values"):
                hit = self._having({key[0]})
                targets |= hit | self._cut({rows[s]["type_id"] for s in seqs})
                if all(s in picked.get(i, ()) for i in hit for s, x in enumerate(self.sc.files[i]["findings"]) if x.get("vh") == key[0]):
                    A.remove_exception(kind, key[0])
                continue
            same = {"file_types": lambda x: x["type_id"] == key[0], "file_cols": lambda x: (x["type_id"], col_key(x["location"])) == key,
                    "files": lambda x: True, "locations": lambda x: (x["type_id"], x["location"]) == key[:2]}[kind.removeprefix("ok_")]
            if all(s in want for s, x in enumerate(rows) if same(x)):
                A.remove_exception(kind, "|".join([sha, *key[:2]]) if key else sha, **({"vh": ""} if kind.endswith("locations") else {}))
        A.answer_locations(path, [self._item(rows[s]) for s in seqs], None, seen=seen)
        rules = self._rules(f)
        left = [rows[s] for s in seqs if self._word(rules.judge(rows[s]["type_id"], rows[s]["location"], rows[s].get("vh") or ""))]
        if left:
            A.answer_locations(path, [self._item(x) for x in left], "", seen=seen)
        return targets

    # ------------------------------------------------------------ 파일을 어떻게 할지 정하기 (파일은 실행할 때만 바뀜)
    def _pick(self, indices) -> list:
        return [self.sc.files[i] for i in dict.fromkeys(map(int, indices or ())) if 0 <= i < len(self.sc.files)]

    def _who(self, L) -> str:
        return f"{L[0]['name']} 파일" if len(L) == 1 else f"파일 {len(L):,}개"

    def decide(self, indices, way: str) -> dict:
        """del 지우기 · lock 암호 보관 · 빈 글자는 정한 것 취소."""
        if self.running:
            return BUSY
        if way and way not in WAY:
            return {"error": "알 수 없는 처리입니다."}
        with self.lock:
            L = [f for f in self._pick(indices) if R.place(f) in ("todo", "unread") or self._decided(f)]
            if not L:
                return {"error": "정할 파일을 골라 주세요."}
            put, ch, again = {}, {}, [f["index"] for f in L if self._decided(f)]
            if again:                                           # 읽지 못한 파일에 정한 것을 바꿈: 앞에 정한 것부터 푼다
                ch, put, _ = self._reopen(again)
            plans = {f["index"]: f.get("plan") for f in L}
            for i in plans:
                self.sc.patch(i, plan=way or None)
            self._push(f"{self._who(L)}: " + (f"‘{WAY[way]}’" if way else "정한 것 취소"), ch=ch, path=L[0]["path"], plans=plans, put=put)
            self.changed()
            return {"ok": True, "who": self._who(L), "n": len(L), "undo": self._last()}

    def finish(self, indices, how: str, reason: str = "", opt: str = "") -> dict:
        """그대로 두기(keep)·직접 확인함(seen). 파일은 바뀌지 않는다. 내용이 그대로인 동안은 다음 검사에서도 다시 묻지 않는다.
        opt: 읽지 못한 파일에서 고른 것(no 개인정보 없음 · yes 있음 · keep 확인하지 않음)."""
        if self.running:
            return BUSY
        if how not in ("keep", "seen"):
            return {"error": "알 수 없는 처리입니다."}
        with self.lock:
            L = [f for f in self._pick(indices) if R.place(f) in ("todo", "unread") or self._decided(f)]
            if not L:
                return {"error": "파일을 골라 주세요."}
            put, bad, again = {}, [], [f["index"] for f in L if self._decided(f)]
            before = A.snapshot()
            if again:
                put = self._reopen(again)[1]
            for f in L:
                i = f["index"]
                f, once = self.sc.files[i], False
                try:
                    A.mark_file(f["path"], how, reason, seen=A.scan_mark(f))
                except (A.ActionError, OSError) as e:
                    if isinstance(e, A.ScannedChanged) and f.get("mtime_ns") or R.place(f) != "unread":
                        bad.append(self._bad(f, e, "처리하지 못했습니다"))
                        continue
                    once = True                                 # 열 수 없는 파일은 지문을 만들 수 없어 이번 결과에만 적는다
                put.setdefault(i, f)
                self.kept[i] = f
                self.sc.put(i, self._as_ended(f, how, reason, opt, once))
            if not put:
                return dict(bad[0], bad=bad)
            done = [f for f in L if not any(b["i"] == f["index"] for b in bad)]
            self._push(f"{self._who(done or L)}: {DID[how]}", ch=A.changes(before), path=L[0]["path"], put=put)
            self.changed()
            return {"ok": True, "who": self._who(done or L), "n": len(done), "bad": bad, "undo": self._last(),
                    "once": any((self.sc.files[f["index"]].get("end") or {}).get("once") for f in done)}

    @staticmethod
    def _as_ended(f, how: str, reason: str, opt: str, once: bool) -> dict:
        """파일째 끝낸 결과 — 다시 검사했을 때(scanner.scan_file 의 '예외')와 같은 모양에 끝낸 기록을 더한 것."""
        keep = ("path", "name", "ext", "format", "size", "mtime", "mtime_ns", "exc_sig", "real_path", "real_ext", "elapsed", "docs", "pieces")
        end = {"what": how, "at": _when(), "why": reason, **Tidy._held(f),
               "said": [f.get("ok_count", 0), f.get("fp_count", 0), f["total"] - f.get("ok_count", 0)]}
        if R.place(f) == "unread":
            kind, why, _ = R.unread(f)
            end.update(unread=True, kind=kind, cause=why, opt=opt or "keep")
        if once:
            end["once"] = True
        return {**{k: f[k] for k in keep if k in f}, "status": "excepted", "status_label": STATUS_LABEL["excepted"], "exception": how, "reason": reason,
                "message": f"예외: {A.FILE_STATUS_LABEL[how]}" + (f" — {reason}" if reason else ""), "counts": {}, "total": 0, "findings": [],
                "grade_counts": {"sure": 0, "likely": 0, "suspect": 0}, "truncated": False, "record_combos": 0, "is_pii_file": False, "masked_count": 0,
                "sensitive": [], "max_risk": "", "a_count": 0, "protected": False, "fp_count": 0, "ok_count": 0, "fp_types": {}, "end": end}

    def _reopen(self, indices) -> tuple:
        """그대로 두기로 한 것을 푼다. (답 기록에서 바뀐 것, 앞 결과, 다시 검사한 파일)"""
        before, put, rescan = A.snapshot(), {}, []
        for i in indices:
            f = self.sc.files[i]
            put[i] = f
            if not (f.get("end") or {}).get("once"):
                A.remove_exception("files", f.get("sha") or A.file_print(f["path"]))
            old = self.kept.pop(i, None)
            if old and old["path"] == f["path"]:
                self.sc.put(i, {k: v for k, v in old.items() if k != "plan"})
            else:
                rescan.append(i)
        ch = A.changes(before)
        self._settle([i for i in put if i not in rescan])
        if rescan:
            self.sc.rescan(rescan)
        return ch, put, rescan

    def reopen(self, i: int) -> dict:
        """끝낸 파일(그대로 두기·직접 확인함·개인정보가 아닌 파일)을 다시 정할 수 있게 한다."""
        if self.running:
            return BUSY
        with self.lock:
            f = self.sc.files[int(i)]
            if f["status"] == "removed" or R.place(f) != "fin":
                return {"error": "다시 정할 수 없는 파일입니다."}
            try:
                if f["status"] == "excepted":
                    if self.sc.running and f["index"] not in self.kept:
                        return SCANNING
                    ch, put, _ = self._reopen([f["index"]])
                    self._push(f"{f['name']} 파일: 다시 정하기", ch=ch, path=f["path"], put=put)
                else:
                    r = self._answer([(f["index"], list(range(len(f["findings"]))))], "")
                    if "error" in r:
                        return r
            except (A.ActionError, OSError) as e:
                return {"error": str(e) if isinstance(e, A.ActionError) else f"처리하지 못했습니다 ({type(e).__name__})"}
            self.changed()
            return {"ok": True, "name": f["name"], "undo": self._last()}

    def unsay(self, kind: str, ident: str) -> dict:
        """설정 › 답한 기록의 [취소]: 적어 둔 답 하나, 또는 그대로 두기로 한 파일 하나를 지운다. 파일은 다시 읽지 않고 [되돌리기]로 되돌릴 수 있다."""
        if self.running:
            return BUSY
        with self.lock:
            files, before, mine = self.sc.files, A.snapshot(), []
            if kind not in before:
                return {"error": "알 수 없는 기록입니다."}
            try:
                if kind == "files":
                    size = next((x.get("size") for x in before[kind] if x["sha"] == ident), None)
                    mine = [f["index"] for f in files if f["status"] == "excepted" and f["size"] == size and self._sha_is(f, ident)
                            and (not self.sc.running or f["index"] in self.kept)]          # 검사하는 동안에는 이번에 정한 것만 바로 되돌린다
                put = self._reopen(mine)[1] if mine else {}
                A.remove_exception(kind, ident)
                ch = A.changes(before)
            except (A.ActionError, OSError, ValueError) as e:
                return {"error": str(e) if isinstance(e, A.ActionError) else f"취소하지 못했습니다 ({type(e).__name__})"}
            if not ch:
                return {"error": "이미 취소한 기록입니다."}
            touched = [] if put else list(range(len(files)))
            self._settle(touched)
            self._push(f"{self._who([files[i] for i in mine])}: 다시 정하기" if mine else "답한 기록 하나를 취소함", ch=ch, put=put, targets=touched)
            self.changed()
            return {"ok": True, "n": len(mine), "undo": self._last()}

    @staticmethod
    def _sha_is(f, sha: str) -> bool:
        try:
            return (f.get("sha") or A.file_print(f["path"])) == sha
        except OSError:                                     # 그사이 옮기거나 지운 파일
            return False

    # ------------------------------------------------------------ 되돌리기
    def _push(self, label, ch=None, path="", plans=None, put=None, targets=()):
        self._undo_id += 1
        self.hist.append({"id": self._undo_id, "label": label, "ch": ch or {}, "path": path, "plans": plans or {}, "put": put or {}, "targets": list(targets)})
        del self.hist[:-self.UNDO_MAX]

    def undo(self) -> dict:
        """마지막에 답하거나 정한 것 하나를 되돌린다. 그때 바꾼 것만 거꾸로 하므로 다른 답은 그대로다."""
        if self.running:
            return BUSY
        with self.lock:
            if not self.hist:
                return {"error": "되돌릴 것이 없습니다."}
            u = self.hist[-1]
            try:
                if u["ch"]:
                    A.revert(u["ch"], u["path"], u["label"])
            except (A.ActionError, OSError, ValueError) as e:
                return {"error": f"되돌리지 못했습니다 ({e if isinstance(e, A.ActionError) else type(e).__name__})"}
            self.hist.pop()
            for i, old in u["put"].items():
                self.kept.pop(i, None)
                if old["status"] == "excepted":                 # '다시 정하기'를 되돌림 → 그대로 두기로 한 상태로
                    self.kept[i] = self.sc.files[i]
                self.sc.put(i, old)
            self._settle(sorted({*u["targets"], *(i for i, f in u["put"].items() if f["status"] != "excepted")}))
            for i, plan in u["plans"].items():
                self.sc.patch(i, plan=plan)
            self.changed()
            return {"ok": True, "id": u["id"], "label": u["label"], "undo": self._last()}

    @staticmethod
    def _took(f) -> float:
        """다시 읽는 데 걸릴 시간의 어림(초): 지난번에 걸린 시간. 모르면 1MB에 1초로 본다."""
        return f.get("took") or f.get("elapsed") or f["size"] / 1024 ** 2

    def refresh(self, within: float = None) -> dict:
        """답을 모두 적용하려면 다시 읽어야 하는 파일(찾은 것이 많아 줄로 다 적지 못한 것)을 다시 읽는다. within: 걸릴 시간을 더해 이 초까지만.
        검사할 때 읽지 못한 답 기록이 있으면 먼저 적용해 본다. 검사한 뒤 고쳤거나 없어진 파일은 앞의 결과와 답을 그대로 둔다 (Scanner.rescan 의 same)."""
        n = 0
        if within is None and self.sc.unread_answers and not (self.running or self.sc.running):
            with self.lock:
                self.sc.apply_answers()
            n = not self.sc.unread_answers
        for i in sorted(self.sc.stale, key=lambda i: self._took(self.sc.files[i])):
            with self.lock:                                     # 한 파일마다 — 많으면 그 사이에 다른 답도 할 수 있게
                if self.running or self.sc.running:
                    break
                if within is not None and (within := within - self._took(self.sc.files[i])) < 0:
                    break
                n += len(self.sc.rescan([i], same=True))
        if n and within is None:
            self.changed()
        return {"ok": True, "n": int(n), "left": len(self.sc.stale), "unread": self.sc.unread_answers}

    # ------------------------------------------------------------ 직접 고친 뒤·읽지 못한 파일 다시 검사
    def recheck(self, indices) -> dict:
        """여러 파일을 다시 검사한다 (정한 대로 실행할 때 바뀌어 있던 파일)."""
        L = [r for r in (self.check(f["index"]) for f in self._pick(indices))]
        return next((r for r in L if "error" in r), {"ok": True, "n": len(L)})

    def check(self, i: int, fixed: bool = False) -> dict:
        """파일 하나를 다시 검사한다. fixed: 사람이 고친 뒤 — 나온 것이 없으면 '고쳐서 없앰'으로 끝낸다. 남은 값에는 앞에서 한 답을 이어 적는다."""
        if self.running:
            return BUSY
        if self.sc.running:
            return SCANNING
        with self.lock:
            old = self.sc.files[int(i)]
            i, was = old["index"], R.place(old)
            if not os.path.lexists(long_path(old["path"])):       # 사람이 지웠거나 옮김
                self.sc.mark_removed(i, "파일이 없음 — 직접 지웠거나 옮김", {"what": "gone", "at": _when(), **self._had(old)})
                A.log_action("fixed", old["path"], "완료", "파일이 없음 — 직접 지웠거나 옮김")
                self.changed()
                return {"ok": True, "name": old["name"], "gone": True, "same": False, "clean": True, "place": "fin", "had": R.contents_short(old["counts"]), "now": "", "n": 0}
            said: dict = {}
            for x in old["findings"]:
                said.setdefault((x["type_id"], x.get("vh")), set()).add(R.said(x))
            self.sc.rescan([i])
            new = self.sc.files[i]
            same = (old["size"], old.get("mtime_ns")) == (new["size"], new.get("mtime_ns"))
            if not same and new["findings"]:
                carry = {"ok": [], "no": []}
                for s, x in enumerate(new["findings"]):
                    a = said.get((x["type_id"], x.get("vh")), set())
                    if x.get("vh") and len(a) == 1 and a & {"ok", "no"} and not R.said(x):
                        carry[next(iter(a))].append(s)
                try:
                    for a, seqs in carry.items():
                        if seqs:
                            self._write(new, seqs, a, reason="고치기 전에 한 답")
                    self.sc.apply_answers([i])
                except (A.ActionError, OSError) as e:
                    log.warning("앞의 답을 이어 적지 못함 (%s)", type(e).__name__)
                new = self.sc.files[i]
            clean = R.place(new) == "none"                         # 나온 것이 없어도 읽지 못한 것이 있으면 아직 끝난 것이 아니다
            if fixed and clean and not same:
                new = self.sc.patch(i, end={"what": "fix", "at": _when(), **self._held(old)}, plan=None)
                A.log_action("fixed", new["path"], "완료", f"고치기 전 {R.contents_short(old['counts'])}")
            elif fixed or was == "unread":
                A.log_action("rescan", new["path"], "완료")
            self.changed()
            return {"ok": True, "name": new["name"], "same": same, "clean": clean, "place": R.place(new), "status": new["status"], "message": new.get("message") or "",
                    "had": R.contents_short(old["counts"]), "now": R.contents_short(new["counts"]), "n": new["total"]}

    # ------------------------------------------------------------ 찾은 것 모두 (표)
    def _table(self, q: dict) -> dict:
        """거른 것의 번호(파일 번호 << 32 | 검출 번호)와 거르기 줄에 적을 수. 조건과 결과가 그대로면 다시 세지 않는다.
        refs 는 표의 줄(묶어 보면 같은 값에서 첫째 것), hits 는 거르기에 맞는 것 모두 — 묶지 않으면 둘이 같다."""
        ty, g, sens, ans = (q.get(k) or "" for k in ("type", "grade", "sens", "answer"))
        only = "" if q.get("file") in (None, "") else int(q["file"])
        text, group, sort = (q.get("text") or "").strip().lower(), bool(q.get("group")), q.get("sort") or "file"
        busy = self.sc.running
        key = self.sc._gen, len(self.sc.files), ty, g, sens, ans, only, text, group, sort, busy
        if self._cells[0] == key:
            return self._cells[1]
        with self.sc.lock:
            files = list(self.sc.files)
        if not busy:                                       # 검사하는 동안에는 끝난 차례로(보던 쪽에 줄이 끼어들지 않게). 그 차례는 검사할 때마다 뒤섞이므로 끝나면 폴더와 이름 차례로
            files.sort(key=lambda f: f["path"].lower())
        types, grades, tags, base, found, cut, one, per_file = Counter(), Counter(), Counter(), 0, 0, 0, 0, []
        ends: dict = {}
        refs: list = []
        hits: list = []
        for f in files:
            rows = self.sc._compact_findings(f)
            if not rows:
                continue
            base += len(rows)
            found += self._found(f)
            cut += bool(f.get("truncated"))
            per_file.append((f["index"], f["name"], len(rows)))
            if only != "" and f["index"] != only:
                continue
            one = self._found(f)
            seen, tagged = set(), set()
            for i, x in enumerate(rows):
                if ans and (R.said(x) or "yet") != ans:
                    continue
                if text and text not in f"{f['path']} {x.location} {x.type_name} {x.masked or ''} {' '.join(x.evidence or ())}".lower():
                    continue
                t_ok, g_ok = not ty or x.type_id == ty, not g or x.grade == g
                k, mine = (x.type_id, gkey(x)) if group else None, x.get("sensitive_tags") or ()
                if mine and t_ok and g_ok and k not in tagged:
                    tags.update(mine)
                    if group:
                        tagged.add(k)
                if sens and sens not in mine:
                    continue
                if group:
                    if t_ok and g_ok:
                        hits.append(f["index"] << 32 | i)
                    if k in seen:
                        continue
                    seen.add(k)
                if g_ok:
                    types[x.type_id] += 1
                if t_ok:
                    grades[x.grade] += 1
                if t_ok and g_ok:
                    r = f["index"] << 32 | i
                    if sort == "risk":
                        ends.setdefault((is_fp(x), -RISK_ORDER.get(x.risk, 0), -GRADE_ORDER[x.grade]), []).append(r)
                    else:
                        refs.append(r)
        for k in sorted(ends):
            refs.extend(ends[k])
        types.update({ty: 0} if ty else {})                 # 고른 것은 0건이어도 단추를 남겨 풀 수 있게 한다
        tags.update({sens: 0} if sens else {})
        d = {"refs": refs, "hits": hits if group else refs, "types": types, "grades": grades, "tags": tags, "base": base, "found": found, "cut": cut, "one": one, "files": per_file}       # one: 파일 하나만 볼 때 그 파일에서 찾은 수
        self._cells = key, d
        return d

    def table(self, q: dict = None, offset: int = 0, cur=None) -> dict:
        """표 한 쪽. cur: 고른 줄 [파일 번호, 검출 번호] — 이 쪽에 없으면 그 줄이 있는 쪽을 준다."""
        q = q or {}
        d = self._table(q)
        refs = d["refs"]
        if cur is not None:
            r = int(cur[0]) << 32 | int(cur[1])
            if r in refs:
                offset = refs.index(r) // TABLE * TABLE
        offset = max(0, min(int(offset or 0), (len(refs) - 1) // TABLE * TABLE if refs else 0))
        page = [self._cell(r, bool(q.get("group"))) for r in refs[offset: offset + TABLE]]
        sigs = {i: self._mark(self.sc.files[i]) for i in {x["i"] for x in page}}
        for x in page:
            x["sig"] = sigs[x["i"]]
        yet = Counter()
        sure = 0
        filtered = any(q.get(k) not in (None, "") for k in ("type", "grade", "sens", "answer", "file", "text"))
        if filtered:                                       # 한꺼번에 답할 건수: 묶어 보아도 답은 거른 것 모두에 한다
            for r in d["hits"]:
                x = self.sc.files[r >> 32]["findings"][r & 0xFFFFFFFF]
                if not R.said(x):
                    yet[r >> 32] += 1
                    sure += x.grade == "sure"
        return {"total": len(refs), "hits": len(d["hits"]), "base": d["base"], "found": d["found"], "cut": d["cut"], "one": d["one"], "offset": offset, "size": TABLE, "rows": page, "filtered": filtered,
                "types": [{"id": t, "name": TYPE_NAMES.get(t, t), "n": n} for t, n in R.kinds(d["types"])], "all_types": sum(d["types"].values()),
                "grades": [{"g": g, "name": R.SURE[g], "n": d["grades"][g]} for g in ("sure", "likely", "suspect")],
                "tags": [{"id": t, "n": n} for t, n in d["tags"].most_common()], "n_files": len(d["files"]),
                "files": [{"i": i, "name": n, "n": c} for i, n, c in sorted(d["files"], key=lambda a: -a[2])[:300]],
                "yet": sum(yet.values()), "yet_files": len(yet), "yet_sure": sure,
                "yet_list": [{"name": self.sc.files[i]["name"], "n": n} for i, n in yet.most_common(8)], "undo": self._last(), "counts": self.counts()}

    def _cell(self, r: int, group: bool) -> dict:
        f, s = self.sc.files[r >> 32], r & 0xFFFFFFFF
        rows = f["findings"]
        x = rows[s]
        doc, at = split(x["location"])
        head = column(x["location"])[0] or (f"'{x['column']}' 열" if x.get("column") else "")
        near = [rows[j] for j in self.view(f).records[R.FileView._record(x)] if j != s]
        n = sum(1 for y in rows if y["type_id"] == x["type_id"] and gkey(y) == gkey(x)) if group else 1
        return {"i": f["index"], "s": s, "file": f["name"], "doc": re.split(r"[\\/]| › ", doc)[-1] if doc else "", "at": short(at), "col": head, "tip": x["location"],
                "tid": x["type_id"], "type": x["type_name"], "sens": ", ".join(x.get("sensitive_tags") or ()), "t": x["masked"], "g": x["grade"], "sure": R.SURE[x["grade"]],
                "near": [f"{y['type_name']} {y['masked']}" for y in near[:R.NEAR]], "kin": [y["type_name"] for y in near[:R.NEAR]], "beside": len(near), "main": R.main_reason(x["evidence"]),
                "why": " · ".join(x["evidence"]), "a": R.said(x), "n": n, "open": R.place(f) in ("todo", "unread", "fin") and f["status"] != "removed"}

    def row(self, i: int, s: int, grouped: bool = False) -> dict:
        """표에서 고른 줄의 자세한 것: 위치, 근거, 관련 법, 같은 값, 한꺼번에 답할 수 있는 범위와 건수.
        grouped: 같은 값을 묶어 보는 중 — 한 줄의 답이 묶은 것 모두에 걸리므로(answer_row) 그렇게 적는다."""
        f = self.sc.files[int(i)]
        x = f["findings"][int(s)]
        here, others = self._same(f, x)
        col = col_key(x["location"])
        scopes = [("one", "이 한 건에만", 1), ("col", "이 문서의 같은 열" if col else "이 문서의 같은 항목", len(self._reach(f, int(s), "col"))),
                  ("doc", "이 파일의 같은 값", len(here)), ("every", "모든 파일의 같은 값", len(here) + sum(n for _, n, _ in others)),
                  ("kind", "이 파일의 같은 항목", len(self._reach(f, int(s), "kind")))]
        if grouped and len(here) > 1:
            scopes = [("one", f"묶은 {len(here):,}건 모두", 1)] + [x for x in scopes if x[0] not in ("one", "doc")]
        return {"i": f["index"], "s": int(s), "file": f["name"], "at": x["location"], "t": x["masked"], "type": x["type_name"], "why": " · ".join(x["evidence"]),
                "law": type_basis(x["type_id"]), "a": R.said(x), "scopes": [{"v": v, "name": n if not k else f"{n} {c:,}건"} for k, (v, n, c) in enumerate(scopes) if not k or c > 1]}

    # ------------------------------------------------------------ 정한 대로 한 번에 실행
    def _planned(self) -> list:
        files, at = self._places()
        return sorted((f for f, p in zip(files, at) if f.get("plan") and p in ("todo", "unread")), key=lambda f: f["path"].lower())      # 검사가 끝난 차례는 파일마다 뒤섞인다

    @staticmethod
    def _sig(L) -> str:
        return hashlib.sha256(repr([(f["index"], f["path"], f["plan"], f["size"], f.get("mtime_ns")) for f in L]).encode()).hexdigest()[:16]

    def run_info(self) -> dict:
        """실행 화면: 지울 것과 보관할 것. sig 는 화면에서 본 것과 실행할 것이 같은지 확인하는 표시."""
        L = self._planned()
        out = {"sig": self._sig(L), "encrypt": A.encrypt_enabled(), "bundle": ""}
        for way in ("del", "lock"):
            mine = [f for f in L if f["plan"] == way]
            out["n_" + way] = len(mine)
            out[way] = [self._run_row(f) for f in mine[:SHOW]]
        # 만들 압축 파일의 이름은 여기에 적은 그대로 만든다. 느린 네트워크 폴더에서 화면이 늦게 열리지 않게, 1초가 지나면 같은 이름이 이미 있는지는 보지 않는다
        taken, end = set(), time.monotonic() + 1
        for r in out["lock"]:
            p = A.zip_path(self.sc.files[r["i"]]["path"], taken, time.monotonic() < end)
            taken.add(p.lower())
            r["zipname"] = os.path.basename(p)
        if out["n_lock"] > 1:
            out["bundle"] = os.path.basename(A.pack_path(self.sc.files[out["lock"][0]["i"]]["path"]))
        self._pack = out["bundle"]
        return out

    def _run_row(self, f) -> dict:
        un, docs = R.place(f) == "unread" and not f["total"], f.get("docs") or 0
        return dict(self._base(f), had="알 수 없음" if un else "", kinds=[] if un else sum(R.contents(f["counts"], R.tags(f)), []), n=f["total"], unread=un, docs=docs, pieces=f.get("pieces") or 0, doubt=self._doubt(f))

    @staticmethod
    def _doubt(f) -> bool:
        """‘의심’만 나왔고 아직 맞다고 답한 것이 없는 파일 (D-212)"""
        return f["status"] == "need_check" and f["total"] > 0

    def run_notes(self) -> list:
        """누르기 전에 알릴 것: ‘의심’만 나온 파일, 저장 장치, 연결 폴더, 조각, 내용을 함께 쓰는 파일. 저장 장치를 물어보느라 오래 걸릴 수 있어 따로 부른다."""
        L = self._planned()
        kinds, memo, cache = {}, {}, {}
        for f in L[:5000]:
            d = os.path.dirname(f["path"])
            if d not in cache:
                cache[d] = A.disk_kind(A.real_place(f["path"], memo) or f["path"])
            kinds[f["index"]] = cache[d]
        out = []
        weak = [f for f in L if self._doubt(f)]
        if weak:
            out.append({"t": f"{weak[0]['name']} 파일에서는 ‘의심’만 나왔습니다." if len(weak) == 1 else f"파일 {len(weak):,}개에서는 ‘의심’만 나왔습니다.",
                        "more": "개인정보가 아닐 수 있습니다. 아직 확인하지 않았으면 [빼기]를 누르고 먼저 살펴봐 주세요."})
        ssd, net = ([f for f in L if kinds.get(f["index"]) == k] for k in ("ssd", "network"))
        if ssd:
            who = {"del": "지울 파일", "lock": "보관할 파일"}
            ways = [who[w] for w in ("del", "lock") if any(f["plan"] == w for f in ssd)]
            out.append({"t": f"{'과 '.join(ways)}의 원본이 SSD에 있습니다.", "more": "SSD는 저장 위치를 안에서 옮겨 쓰기 때문에, 덮어써도 앞의 내용이 남을 수 있습니다. "
                        "장비를 버리거나 돌려줄 때는 디스크 전체 암호화나 전용 파기 절차를 함께 써 주세요."})
        if net:
            out.append({"t": f"파일 {len(net):,}개는 네트워크 위치에 있습니다.", "more": "파일 서버의 백업이나 이전 버전에 내용이 남아 있을 수 있습니다. 휴지통으로 보낼 수 없는 곳이면 그대로 두고 알려 드립니다."})
        link = [f for f in L if f.get("real_path")]
        if link:
            out.append({"t": f"파일 {len(link):,}개는 연결 폴더로 이어진 다른 곳에 있습니다.", "more": "목록에 적은 실제 위치의 파일이 바뀝니다."})
        part = [f for f in L if f.get("pieces")]
        if part:
            out.append({"t": f"파일 {len(part):,}개는 여러 조각으로 나눈 압축입니다.", "more": "고른 조각만 바뀝니다. 같은 폴더의 나머지 조각에도 내용이 들어 있으니 함께 정리해 주세요."})
        near = [f["path"] for f in L if kinds.get(f["index"]) != "network"]
        n = sum(1 for m in A.shared_before(near) if m)
        if n:
            out.append({"t": f"파일 {n:,}개는 내용을 고르지 않은 다른 파일과 함께 씁니다.", "more": "고른 이름만 없애고 내용은 덮어쓰지 않습니다. 어느 파일에 남았는지는 끝난 뒤에 알려 드립니다."})
        return out

    def run_start(self, sig: str, wipe: bool = True, each: bool = True, password: str = "", reason: str = "") -> dict:
        """정한 대로 실행한다: 지우기를 먼저, 암호 보관을 나중에. 뒤에서 돌고 진행은 run_status 로. 비밀번호는 끝나면 버리고 적지 않는다."""
        if self.running:
            return {"error": "이미 실행하고 있습니다."}
        if self.sc.running:
            return {"error": "검사가 끝나거나 중지한 뒤 실행할 수 있습니다."}
        L = self._planned()
        if not L:
            return {"error": "정해 둔 파일이 없습니다."}
        if sig != self._sig(L):
            return {"error": "그 사이 정한 것이나 결과가 바뀌어 아무 파일도 바꾸지 않았습니다. 목록을 다시 확인해 주세요.", "stale": True}
        dels, locks = (A.links_first([f for f in L if f["plan"] == w], key=lambda f: f["path"]) for w in ("del", "lock"))
        if locks:
            msg = "" if A.encrypt_enabled() else A.ENCRYPT_OFF_MSG
            msg = msg or A.check_password(password or "")
            if msg:
                return {"error": msg}
        # 막대에서 파일마다 차지하는 몫: 덮어쓰기는 크기의 3배, 보관은 4배(압축·확인·원본 확인·지우기)를 읽고 쓴다. 작은 파일도 여닫는 시간이 든다
        work = {f["index"]: 200_000 + (f["size"] or 0) * (4 if f["plan"] == "lock" else 3 if wipe else 0) for f in L}
        self.job = {"running": True, "stop": threading.Event(), "lock": threading.Lock(), "phase": "work", "total": len(L), "res": {}, "now": None, "stage": "",
                    "part": 0.0, "work": work, "pack": set() if each else {f["index"] for f in locks}, "at": time.monotonic(), "result": None, "shown": [f["index"] for w in ("del", "lock") for f in [f for f in L if f["plan"] == w][:SHOW]]}
        th = self.job["thread"] = threading.Thread(target=self._run, args=(self.job, dels, locks, bool(wipe), bool(each), password, reason), daemon=True, name="pi-scan-run")
        th.start()
        return {"ok": True, "total": len(L)}

    def _run(self, job, dels, locks, wipe, each, password, reason):
        shared: list = []
        try:
            with self.lock:
                if dels:
                    self._run_delete(job, dels, wipe, reason, shared)
                if locks and not job["stop"].is_set():
                    self._run_lock(job, locks, each, password, reason, shared)
                self.hist.clear()                              # 실행을 마친 것은 되돌릴 수 없다
        except Exception as e:                                 # 예상하지 못한 오류도 화면이 멈추지 않게 결과로 돌려준다
            log.exception("실행 중 오류")
            job["error"] = f"실행하다 멈추었습니다 ({type(e).__name__})"
        finally:
            res = job["res"]
            job["result"] = {"ok": sum(1 for r in res.values() if r["s"] == "ok"), "total": job["total"], "stopped": job["stop"].is_set(), "error": job.get("error", ""),
                             "changed": [r for r in res.values() if r["s"] == "chg"], "failed": [r for r in res.values() if r["s"] == "err"], "shared": shared,
                             "left": job["total"] - len(res)}
            job["now"], job["running"] = None, False
            self.changed()

    @staticmethod
    def _held(f) -> dict:
        """끝낸 기록에 남기는, 들어 있던 것: 항목마다의 수와 민감정보 표시의 수. 찾은 값은 남기지 않는다."""
        marks = R.tags(f)
        return {"had": dict(f["counts"]), "doubt": f["status"] == "need_check", **({"tags": marks} if marks else {})}

    @staticmethod
    def _had(f) -> dict:
        return {**Tidy._held(f), **({"docs": f["docs"]} if f.get("docs") else {}),
                **({"unread": True, "cause": R.unread(f)[0]} if R.place(f) == "unread" else {})}

    def _done_one(self, job, f, s: str, error: str = ""):
        job["res"][f["index"]] = {"i": f["index"], "name": f["name"], "path": f["path"], "s": s, **({"error": error} if error else {})}
        if f["index"] not in job["pack"]:                      # 하나로 묶을 때는 묶음 전체의 진행이라 파일 하나가 끝나도 그대로 둔다
            job["part"] = 0.0
        if s == "chg":                                         # 검사한 뒤 바뀐 파일: 지금 내용을 보고 다시 정하게 정한 것을 푼다
            self.sc.patch(f["index"], plan=None)

    def _run_delete(self, job, files, wipe, reason, shared):
        did = "wipe" if wipe else "recycle"
        text = {"wipe": "완전 삭제함 ({t})", "recycle": "휴지통으로 보냄 ({t}) — 휴지통을 비워야 파기됩니다"}[did]
        marks = A.file_marks([f["path"] for f in files]) if wipe else {}
        out = []
        for f in files:
            if job["stop"].is_set():
                break
            job["now"], job["stage"], job["part"] = f["index"], "덮어쓰고 지우는 중" if wipe else "휴지통으로 보내는 중", 0.0
            size, seen = max(1, f["size"] or 0), A.scan_mark(f)

            def on_bytes(n):
                job["part"] = min(1.0, job["part"] + n / size)
            try:
                r = A.wipe_file(f["path"], on_bytes=on_bytes, seen=seen, reason=reason) if wipe else A.recycle_file(f["path"], seen=seen, reason=reason)
            except A.ScannedChanged as e:
                A.log_action(did, f["path"], "보류", str(e))
                self._done_one(job, f, "chg", str(e))
                continue
            except (A.ActionError, OSError) as e:
                msg = str(e) if isinstance(e, A.ActionError) else f"처리하지 못했습니다 ({e.strerror or e})"
                A.log_action(did, f["path"], getattr(e, "result", "실패"), msg)
                self._done_one(job, f, "err", msg)
                continue
            self.sc.mark_removed(f["index"], text.format(t=time.strftime("%H:%M")), {"what": did, "at": _when(), **self._had(f)})
            self._done_one(job, f, "ok")
            out.append(dict(r, f=f))
        for r in A.settle_shared(out, moved=not wipe):
            if r.get("shared"):
                self._left_in(r["f"], r["shared"], {"wipe": "지움", "recycle": "휴지통으로 보냄"}[did], shared)
        if wipe:
            self._forget({r["f"]["path"] for r in out if not r.get("shared")}, marks)

    def _run_lock(self, job, files, each, password, reason, shared):
        by, ready = {f["path"]: f for f in files}, []
        for f in files:                                         # 하나가 없거나 권한이 없어도 나머지는 보관하게 먼저 걸러 둔다
            try:
                A._check_target(f["path"])
                ready.append(f)
            except (A.ActionError, OSError) as e:
                msg = str(e) if isinstance(e, A.ActionError) else f"처리하지 못했습니다 ({e.strerror or e})"
                A.log_action("encrypt", f["path"], "실패", msg)
                self._done_one(job, f, "err", msg)
        if not ready:
            return
        first = {"done": 0}

        def progress(info):
            f = by.get(info["path"])
            if f and f["index"] != job["now"]:
                job["now"], first["done"] = f["index"], info["done"]
            job["stage"] = DOING.get(info["stage"], "")
            job["part"] = min(1.0, (info["done"] - first["done"]) / (4 * max(1, (f or {}).get("size") or 1))) if each else info["done"] / max(1, info["total"])

        def enter():
            with job["lock"]:
                if job["stop"].is_set():
                    return False
                job["phase"] = "wipe"
                return True

        def leave():
            with job["lock"]:
                job["phase"] = "work"
        try:
            res = A.encrypt_files([f["path"] for f in ready], password, not each, reason, name="" if each else self._pack, progress=progress, cancel=job["stop"].is_set,
                                  enter_wipe=enter, leave_wipe=leave, on_result=lambda r: self._locked(job, by[r["path"]], r))
        except A.ActionError as e:
            for f in ready:
                if f["index"] not in job["res"]:
                    self._done_one(job, f, "err", str(e))
            return
        for r in res:
            if r["ok"] and r.get("shared"):
                self._left_in(by[r["path"]], r["shared"], "지움", shared, r["zip"])

    def _locked(self, job, f, r):
        if r["ok"]:
            self.sc.mark_removed(f["index"], f"암호화 보관함 → {os.path.basename(r['zip'])}", {"what": "encrypt", "at": _when(), "zip": r["zip"], **self._had(f)})
            self._done_one(job, f, "ok")
        elif not r.get("cancelled"):
            self._done_one(job, f, "err", r.get("error", ""))

    def _left_in(self, f, m, did, shared, zip_=""):
        """고른 이름만 처리하고 내용은 다른 파일에 남은 것 (D-239) — 기록에도 '완전 삭제'라고만 적지 않는다."""
        i, end = f["index"], self.sc.files[f["index"]].get("end") or {}
        rest = "링크만 지웠습니다. 원본은 그대로 있습니다" if m["kind"] == "sym" else f"이 이름만 지웠습니다. 같은 내용을 쓰는 다른 파일 {m['n']}개는 그대로 있습니다"
        if did != "지움":
            rest = rest.replace("지웠습니다", "휴지통으로 보냈습니다")
        rest += (": " + ", ".join(m["names"][:3])) if m["names"] else ""
        how = f"암호화 보관함 → {os.path.basename(zip_)} (원본 내용은 다른 파일에 그대로 있습니다)" if zip_ else f"{rest} ({time.strftime('%H:%M')})"
        self.sc.mark_removed(i, how, dict(end, rest=rest))
        shared.append({"i": i, "name": f["name"], "text": rest})

    def _forget(self, paths: set, marks: dict):
        """완전 삭제한 파일의 답 기록을 지운다 (D-240)."""
        if not paths:
            return
        try:
            A.forget_wiped(paths, marks, [(f["path"], f.get("size")) for f in self.sc.files if f["status"] != "removed"])
        except (A.ActionError, OSError) as e:
            log.warning("완전 삭제한 파일의 답 기록을 지우지 못함 (%s)", type(e).__name__)

    def run_status(self) -> dict:
        job = self.job
        if not job:
            return {"running": False}
        res = dict(job["res"])
        now, part, work, pack = job["now"], job["part"], job["work"], job["pack"]
        done = sum(n for i, n in work.items() if i in res and i not in pack)
        done += part * (sum(work[i] for i in pack) if now in pack else 0 if now is None or now in res else work[now])
        frac, spent = min(1.0, done / max(1, sum(work.values()))), time.monotonic() - job["at"]
        d = {"running": job["running"], "stopping": job["stop"].is_set() and job["running"], "total": job["total"], "k": len(res),
             "now": now, "name": self.sc.files[now]["name"] if now is not None else "", "stage": job["stage"], "part": round(part, 3),
             "frac": round(frac, 4), "wait": round(spent * (1 - frac) / frac) if frac > .02 and spent > 2 else 0,          # 남은 시간(초). 아직 어림할 수 없으면 0
             "res": {str(i): res[i]["s"] for i in job["shown"] if i in res}}
        if not job["running"]:
            d["result"] = job["result"]
        return d

    def run_stop(self, wait: float = 0) -> dict:
        """지금 하는 파일까지만 하고 멈춘다. 압축하거나 확인하던 파일은 원본을 그대로 두고 만들던 압축 파일을 지운다. wait: 멈출 때까지 기다릴 초."""
        job = self.job
        if not job or not job["running"]:
            return {"ok": False}
        with job["lock"]:
            job["stop"].set()
        if wait:
            job["thread"].join(float(wait))
        return {"ok": True, "wiping": job["phase"] == "wipe"}

    # ------------------------------------------------------------ 마침과 보고서
    def done(self, offset: int = 0) -> dict:
        """마침 화면: 끝낸 것과 남은 것의 수, 파일마다 한 일. 나온 것이 없는 파일은 넣지 않는다."""
        files, at = self._places()
        ends, left, L = Counter(), Counter(), []
        for f, p in zip(files, at):
            if p == "fin":
                ends[ended(f)["what"]] += not ended(f).get("vault")
                if not ended(f).get("vault"):
                    L.append(f)
            elif p in ("todo", "unread"):
                left[p] += 1
                L.append(f)
        un = Counter(R.unread(f)[0] for f, p in zip(files, at) if p == "unread")
        planned = sum(1 for f, p in zip(files, at) if p == "todo" and f.get("plan"))
        rank = {"todo": 0, "unread": 1, "fin": 2}
        L.sort(key=lambda f: (rank[at[f["index"]]], *(_risky(f) if at[f["index"]] == "todo" else (f["path"].lower(),))))
        return {"files": len(files), "all": len(L), "ends": {k: ends[k] for k in DID}, "end": sum(ends.values()), "todo": left["todo"], "planned": planned, "unread": left["unread"],
                "kinds": [{"name": k, "n": n} for k, n in un.most_common()], "offset": offset, "rows": [self._done_row(f, at[f["index"]]) for f in L[offset: offset + LIST]],
                "facts": self.facts(), "result": (self.job or {}).get("result")}

    def _done_row(self, f, p: str) -> dict:
        d = self._base(f)
        if p == "fin":
            e = ended(f)
            what, had = DID.get(e["what"], e["what"]), e.get("had")
            more = os.path.basename(e["zip"]) if e.get("zip") else "나온 것 없음" if e["what"] == "fix" else e.get("why") or ""
            counts = {} if e.get("unread") else had or (f.get("fp_types") if e["what"] == "fp" else None) or {}
            pre, post = "고치기 전 " if e["what"] == "fix" and counts else "", " (의심)" if e.get("doubt") and counts else ""
            return dict(d, what=what + (f" · {more}" if more else ""), did=what, more=more, wait="", had="알 수 없음" if e.get("unread") else "", kinds=sum(R.contents(counts, e.get("tags")), []), pre=pre, post=post,
                        ans="검사하지 못함" if e.get("unread") else R.answers_text(*self._said(f, e)) if e["what"] in ("keep", "fp") else "")
        if p == "unread":
            return dict(d, what="", wait=WAY[f["plan"]] + " 예정" if f.get("plan") else "읽지 못함 · " + R.unread(f)[0], had="알 수 없음", kinds=[], ans="검사하지 못함")
        ok, no, post = f.get("ok_count", 0), f.get("fp_count", 0), " (의심)" if f["status"] == "need_check" else ""
        return dict(d, what="", wait={"del": "지울 예정", "lock": "암호 보관 예정"}.get(f.get("plan"), "아직 정하지 않음"),
                    had="", kinds=sum(R.contents(f["counts"], R.tags(f)), []), pre="", post=post, ans=R.answers_text(ok, no, f["total"] - ok))
