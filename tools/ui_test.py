"""화면 자동 시험 (D-63, 0.6.0 화면은 D-259) — 검사할 곳 → 검사 → 정리할 파일 → 파일 하나 → 표 → 실행 → 마침 → 닫기 확인 → 다시 켜기.

    python tools/ui_test.py 출력폴더 --exe dist\\PI-SCAN\\PI-SCAN.exe   # Windows: 빌드한 프로그램의 실제 WebView2 창
    python tools/ui_test.py 출력폴더                                  # 어디서나: 개발용 브라우저 모드(Chromium)
    PISCAN_UI_SIZE=1028x753 을 주면 빌드 서버와 같은 작은 창으로 돈다 — 빌드 전에는 두 크기 모두 돌린다

Windows 에서는 WebView2 원격 디버깅 포트(PISCAN_UI_TEST_PORT → pywebview REMOTE_DEBUGGING_PORT)로 실제 창에 붙으므로
화면과 Python 사이의 연결(js_api)까지 시험한다. 닫기 확인 창은 Windows 창 메시지(WM_CLOSE)로 확인한다.
합성 자료만 쓴다: tests/samples 의 사본과 여기서 지어낸 파일. 지우고 보관하는 것도 실제로 해 보므로 모두 임시 폴더에 만들고, 설정·결과도 임시 APPDATA 에 둔다.
화면마다 넘치거나 잘리거나 겹친 것이 없는지도 살핀다(LAYOUT). 결과: 출력폴더/ui_test.md, *.png
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _s in (sys.stdout, sys.stderr):
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

SAMPLES = os.path.join(ROOT, "tests", "samples")
RESULTS: list = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(("통과 " if ok else "실패 ") + name + (f" — {detail}" if detail else ""), flush=True)
    return ok


def view_size() -> dict:
    """브라우저 모드의 창 크기: PISCAN_UI_SIZE=1028x753 이면 빌드 서버(1024x768 화면)와 같은 작은 창."""
    w, h = (os.environ.get("PISCAN_UI_SIZE") or "1360x880").split("x")
    return {"width": int(w), "height": int(h)}


def wait_target(port, timeout) -> bool:
    """원격 디버깅 쪽에 화면(page)이 생길 때까지 기다린다. 화면이 생기기 전에 연결하면 Playwright 는 새 화면 신호를 받아야 하는데,
    time.sleep 으로 기다리는 동안은 신호를 처리하지 않아 끝까지 0개로 보였다(T-48, 빌드마다 1회차가 실패하던 원인)."""
    import urllib.request
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    t = time.time()
    while time.time() - t < timeout:
        try:
            with op.open(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                if any(x.get("type") == "page" for x in json.load(r)):
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(0.3)
    return False


def pump(browser):
    """연결 뒤에 생긴 화면의 신호를 처리하게 한다 — 아무 요청이나 한 번 주고받으면 된다."""
    try:
        browser.new_browser_cdp_session().detach()
    except Exception:
        pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


# ------------------------------------------------------------------ Windows 창 다루기 (ctypes)
def _win_windows(pid):
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(h):
            n = u.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            out.append((h, buf.value))
        return True
    u.EnumWindows(cb, 0)
    return out


def _child_texts(h):
    """확인 창 안의 글자(문구·단추) — 왜 물었는지 기록용."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(c, _):
        n = u.GetWindowTextLengthW(c)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(c, buf, n + 1)
            out.append(buf.value[:300])
        return True
    u.EnumChildWindows(h, cb, 0)
    return out


def _post(h, msg, wp=0, lp=0):
    import ctypes
    ctypes.windll.user32.PostMessageW(h, msg, wp, lp)


WM_CLOSE, WM_COMMAND, IDCANCEL = 0x0010, 0x0111, 2


# ------------------------------------------------------------------ 프로그램 띄우기
class App:
    def __init__(self, pw, exe, appdata, out):
        self.pw, self.exe, self.appdata, self.out = pw, exe, appdata, out
        self.proc = self.browser = self.page = None
        self.errors: list = []                                    # 화면에서 난 오류 (주소의 접속 값은 남기지 않음)

    def listen(self, page):
        page.on("pageerror", lambda e: self.errors.append(f"{str(e)[:200]}"))
        page.on("console", lambda m: self.errors.append(f"{m.type}: {m.text[:200]}") if m.type == "error" else None)

    def start(self):
        env = dict(os.environ, APPDATA=self.appdata, PYTHONUTF8="1")
        port = free_port()
        if self.exe:
            env["PISCAN_UI_TEST_PORT"] = str(port)        # app.py 가 pywebview 의 REMOTE_DEBUGGING_PORT 로 넘김
            self.proc = subprocess.Popen([self.exe], env=env, cwd=os.path.dirname(self.exe))
            if not wait_port(port, 90):
                raise RuntimeError("WebView2 원격 디버깅 포트가 열리지 않음")
            print(f"화면 준비 {'됨' if wait_target(port, 90) else '안 됨 — 그대로 연결해 봄'}", flush=True)
            self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            self.page = None
            seen = {}
            t = time.time()
            while not self.page and time.time() - t < 120:        # 빌드 서버가 느릴 때가 있어 2분까지 (0.5.19·0.5.24 1회씩 실패)
                for ctx in self.browser.contexts:
                    for pg in ctx.pages:
                        if id(pg) not in seen:
                            self.listen(pg)
                        try:
                            seen[id(pg)] = pg.evaluate("[location.href, document.readyState, typeof S, typeof call, document.title]")
                            if seen[id(pg)][2] == "object" and seen[id(pg)][3] == "function":
                                self.page = pg
                        except Exception as e:
                            seen[id(pg)] = f"{type(e).__name__}: {str(e)[:150]}"
                time.sleep(0.5)
                pump(self.browser)
            if not self.page:
                # 원인을 남김 (전에는 '화면을 찾지 못함'만 남아 원인을 알 수 없었음)
                diag = {"페이지": list(seen.values()), "화면 오류": self.errors[-20:], "프로그램 실행 중": self.proc.poll() is None,
                        "창": [t for _, t in _win_windows(self.proc.pid)] if os.name == "nt" else []}
                try:
                    import shutil as _sh
                    _sh.copytree(os.path.join(self.appdata, "PI-SCAN", "logs"), os.path.join(self.out, "app_logs"), dirs_exist_ok=True)
                except Exception:
                    pass
                raise RuntimeError("PI-Scan 화면을 찾지 못함 — " + json.dumps(diag, ensure_ascii=False)[:1500])
        else:
            py = os.environ.get("PISCAN_PYTHON", sys.executable)     # 검사 엔진 패키지가 있는 Python
            self.proc = subprocess.Popen([py, os.path.join(ROOT, "app.py"), "--browser", "--no-open",
                                          "--port", str(port)], env=env, cwd=ROOT, stdout=subprocess.PIPE, text=True,
                                         encoding="utf-8")
            url = ""
            t = time.time()
            while not url and time.time() - t < 60:
                line = self.proc.stdout.readline()
                if "http://" in line:
                    url = line[line.index("http://"):].strip()
            exe_path = os.environ.get("PW_CHROMIUM_PATH")             # 미리 설치된 Chromium 을 쓸 때
            self.browser = self.pw.chromium.launch(**({"executable_path": exe_path} if exe_path else {}))
            self.page = self.browser.new_page(viewport=view_size())
            self.listen(self.page)
            self.page.goto(url)
        self.page.wait_for_selector("#boot", state="detached", timeout=60000)
        return self.page

    def shot(self, name):
        try:
            self.page.screenshot(path=os.path.join(self.out, name + ".png"))
        except Exception as e:
            print("화면 캡처 실패", name, e)

    def kill(self):
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(20)


def wait_js(page, expr, timeout=300):
    """화면의 보안 정책(CSP)이 글자열 실행을 막아 wait_for_function 을 못 쓰므로 직접 물어보며 기다린다."""
    t = time.time()
    while time.time() - t < timeout:
        try:
            if page.evaluate(f"() => !!({expr})"):
                return
        except Exception:
            pass
        time.sleep(0.3)
    raise TimeoutError(f"{timeout}초 안에 바뀌지 않음: {expr}")


# ------------------------------------------------------------------ 배치 살피기
# 화면마다: 가로로 넘침 · 잘린 글 · 칸이나 화면 밖으로 나간 단추 · 겹친 단추 · 처음 화면에서 보여야 할 단추(must)
LAYOUT = r"""(must) => {
  const out = [], W = innerWidth, H = innerHeight, box = document.querySelector('.o'), css = (e) => getComputedStyle(e), at = (e) => e.getBoundingClientRect();
  const seen = (e) => { const s = css(e), r = at(e); return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0 && +s.opacity > 0; };
  const name = (e) => (e.getAttribute('aria-label') || e.textContent || e.className || e.tagName).trim().replace(/\s+/g, ' ').slice(0, 40);
  const pane = (e) => { for (let p = e.parentElement; p; p = p.parentElement) if (/(auto|scroll)/.test(css(p).overflowY) && p.scrollHeight > p.clientHeight + 1) return p; return null; };
  if (document.scrollingElement.scrollWidth > W + 1) out.push(`가로로 넘침 ${document.scrollingElement.scrollWidth} > ${W}`);
  const all = [...(box || document).querySelectorAll('button,input,select,textarea,h1,h2,h3,p,b,span,div[data-mid],td,th,li,label,dt,dd')].filter(seen);
  for (const e of all) {
    const s = css(e), r = at(e), ctl = /^(BUTTON|INPUT|SELECT|TEXTAREA)$/.test(e.tagName), dots = s.textOverflow === 'ellipsis';
    if (!ctl && !dots && s.overflow !== 'visible' && !/(auto|scroll)/.test(s.overflowX + s.overflowY) && e.clientWidth && e.scrollWidth > e.clientWidth + 1) out.push(`글이 잘림: ${name(e)}`);
    if (e.tagName === 'BUTTON' && !dots && s.whiteSpace !== 'normal' && e.scrollWidth > e.clientWidth + 1) out.push(`단추 글이 넘침: ${name(e)}`);
    if (!ctl) continue;
    const c = e.closest('.cd,.w,.bn,.tp,.ft'), end = c && c !== e ? at(c).right - (pane(e) ? 0 : parseFloat(css(c).paddingRight)) : W;
    if (r.right > end + 1.5 || r.left < -1) out.push(`칸 밖으로 나감: ${name(e)} (${Math.round(r.right)} > ${Math.round(end)})`);
    if ((r.bottom > H + 1 || r.top < -1) && !pane(e)) out.push(`화면 아래로 나감: ${name(e)}`);
  }
  for (const e of all.filter((x) => 'mid' in x.dataset)) if (at(e.lastElementChild).right > at(e.closest('td,th,li,.tt,.gr') || e).right + 1.5) out.push(`이름 끝이 잘림: ${name(e)}`);
    else if (e.children.length > 1 && e.firstElementChild.scrollWidth > e.firstElementChild.clientWidth && e.firstElementChild.clientWidth < 28) out.push(`이름 앞이 보이지 않음: ${name(e)}`);
  // 고르기 칸과 찾는 칸의 처음 글은 다 보여야 한다 (사용자의 폴더와 파일 이름을 고른 칸은 길 수 있어 재지 않는다). 16: 찾는 칸의 지우는 단추 자리
  const pen = document.createElement('canvas').getContext('2d');
  for (const e of all.filter((x) => (x.tagName === 'SELECT' && !x.value) || (x.tagName === 'INPUT' && x.placeholder && !x.value))) {
    const s = css(e), t = e.tagName === 'SELECT' ? e.selectedOptions[0].text : e.placeholder; pen.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    if (pen.measureText(t).width + parseFloat(s.paddingLeft) + parseFloat(s.paddingRight) + 2 + (e.type === 'search' ? 16 : 0) > at(e).width + 1) out.push(`안내 글이 잘림: ${t}`);
  }
  for (const e of document.querySelectorAll('.st p:first-child')) if (e.scrollWidth > e.clientWidth) out.push(`수 칸의 이름이 잘림: ${e.textContent}`);
  // 칸 너비 (D-260): 글을 모두 적을 자리가 있는 표에서는 잘린 글이 없어야 한다
  const fits = {}; document.querySelectorAll('[data-fit]').forEach((t) => (fits[t.dataset.fit] = fits[t.dataset.fit] || []).push(t));
  for (const [k, T] of Object.entries(fits)) {
    const f = T[0].__fit, sum = (A) => A.reduce((a, x) => a + x, 0);
    if (!f) { out.push(`칸 너비를 맞추지 않은 표: ${k}`); continue; }
    if (sum(f.w) < sum(f.need.map((x) => x.full)) || T[0].querySelector('[data-w]:not([data-w=""])')) continue;
    for (const e of T.flatMap((t) => [...t.querySelectorAll('.e,.w2,[data-mid]>span:first-child')]).filter(seen)) if (e.scrollWidth > e.clientWidth + 1) out.push(`자리가 남는데 글이 잘림: ${name(e)}`);
  }
  const L = all.filter((e) => /^(BUTTON|INPUT|SELECT)$/.test(e.tagName));
  L.forEach((a, i) => L.slice(i + 1).forEach((b) => {
    if (a.contains(b) || b.contains(a) || a.closest('tr,li') !== b.closest('tr,li') || pane(a) !== pane(b)) return;
    const p = at(a), q = at(b);
    if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 2 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 2) out.push(`단추가 겹침: ${name(a)} / ${name(b)}`);
  }));
  for (const t of must) {
    const e = L.find((x) => x.textContent.includes(t) || (x.getAttribute('aria-label') || '') === t);
    if (!e) { out.push(`단추가 없음: ${t}`); continue; }
    const r = at(e), top = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    if (r.top < 0 || r.bottom > H + 1 || !top || !(e.contains(top) || top.contains(e))) out.push(`처음 화면에서 보이지 않음: ${t}`);
  }
  return [...new Set(out)];
}"""


class UI:
    """화면을 사람처럼 다루는 짧은 말. 화면 안의 app 은 화면 하나(ui/app.js 의 Main)이다."""

    def __init__(self, app):
        self.app, self.bad, self.shots = app, [], 0

    @property
    def page(self):
        return self.app.page

    def js(self, expr, arg=None):
        return self.page.evaluate(f"(a) => ({expr})", arg)

    def tidy(self, what, *args):
        return self.page.evaluate("([w, a]) => call('tidy', w, ...a)", [what, list(args)])

    def wait(self, expr, timeout=60):
        wait_js(self.page, expr, timeout)

    def click(self, sel):
        self.page.click(sel, timeout=15000)

    def nav(self, name):
        self.click(f"header button:has-text('{name}')")

    def footer(self) -> str:
        return self.page.inner_text("footer.ft")

    def said(self) -> str:
        return self.page.inner_text("footer.ft [role=status]")

    def row(self, name, tab="todo"):
        return next((x for x in self.tidy("files", tab, "risk", name, "", 0, 50)["rows"] if x["name"] == name), None)

    def list(self, tab="정리할 파일"):
        """목록 화면으로 간다."""
        self.nav("파일 정리")
        self.wait("app.state.scr === 'list' && !app.moving")
        if tab != "정리할 파일":
            self.click(f"[aria-label='파일 묶음'] button:has-text('{tab}')")
            self.wait("app.state.L.tab !== 'todo'")

    def open(self, name):
        """목록에서 파일을 눌러 연다."""
        self.list()
        self.click(f".l button.nm[title='{name}']")
        self.wait("app.state.scr === 'file' && !app.moving")

    def shot(self, name, *must):
        """화면을 찍고 배치를 살핀다."""
        time.sleep(0.2)
        self.bad += [f"{name}: {x}" for x in self.page.evaluate(LAYOUT, list(must))]
        self.shots += 1
        self.app.shot(name)

    def scan(self, paths, timeout=600, wait=True):
        """검사할 곳을 새로 골라 검사한다. 앞 결과가 화면에 남아 있어도 새 결과가 나올 때까지 기다린다."""
        self.js("(app.setState({targets: []}), app.add(a))", paths)
        self.nav("새로 검사")
        self.wait("app.state.scr === 'start' && app.state.targets.length > 0")
        self.js("(window.was = app.state.sum, 0)")
        self.click("footer button:has-text('검사 시작')")
        time.sleep(0.2)
        if self.js("app.state.box") == "again":
            self.click("[role=dialog] button:has-text('새로 검사')")
        if wait:
            self.finished(timeout)

    def finished(self, timeout=600):
        self.wait("app.state.sum && app.state.sum !== window.was && !app.state.on && app.state.L && app.state.L.counts.files === app.state.sum.files_total", timeout)


# ------------------------------------------------------------------ 합성 자료 (값은 모두 지어낸 것)
LONG = "2026년도 공공서비스 이용 활성화 사업 참여자 명단과 비상 연락처 정리(최종)_수정본_v"
NAMES = ["김서연", "이민준", "박도윤", "최하은", "정지훈", "강수아", "조예준", "윤지우", "장현우", "임서윤"]


def mobile(n) -> str:
    return f"010-{5200 + n * 37 % 700}-{1000 + n * 7919 % 9000:04d}"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def make_small(d):
    """답하고, 정하고, 실행해 볼 파일. 모두 이 시험이 만든 임시 폴더에 둔다."""
    def w(name, text):
        return write(os.path.join(d, *name.split("/")), text)
    w("민원/회신할 주소.txt", "회신할 곳\n" + "".join(f"{i + 1}. {a}{17 + i}@mail.example.com\n" for i, a in enumerate(("hana", "duri", "sejin", "nemo", "daseot", "yeoseot", "ilgop", "yeodeol"))))
    w("민원/상담 기록.txt", "".join(f"{n} 님({mobile(i)})이 우울증 진료 기록을 문의함\n" for i, n in enumerate(NAMES[:3])) + f"담당 {NAMES[4]} {mobile(40)}\n")
    w("인사/참석 연락처.csv", "성명,휴대전화\n" + "".join(f"{NAMES[i % 10]},{mobile(100 + i)}\n" for i in range(30)))
    for i, n in enumerate(("다 쓴 메모", "바뀔 메모", "함께 쓰는 메모", "고칠 메모")):
        w(f"총무/{n}.txt", f"담당 {NAMES[i]} {mobile(200 + i)}\n")
    for i in (1, 2):
        w(f"보관/명부 {i}.csv", "성명,휴대전화\n" + "".join(f"{NAMES[k]},{mobile(300 + 10 * i + k)}\n" for k in range(5)))
    for i in (3, 4):                                           # 끝의 판 번호만 다른 긴 이름
        w(f"총무/{LONG}{i}.csv", f"성명,휴대전화\n{NAMES[i]},{mobile(400 + i)}\n")
    doc, z = io.BytesIO(), io.BytesIO()                        # 안의 문서를 하나도 읽을 수 없는 압축 (D-248)
    with zipfile.ZipFile(doc, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document><w:body>")
    with zipfile.ZipFile(z, "w") as zf:
        for n in ("보고서.docx", "붙임.docx"):
            zf.writestr(n, doc.getvalue())
    w("보관/결산 자료.zip", z.getvalue())


def make_many(d):
    """메모 130개(파일마다 지어낸 휴대전화 번호 2~4개) + 1,500건짜리 고객 명부 1개 → 파일 131개·검출 1,889건."""
    for i in range(130):
        write(os.path.join(d, f"메모_{i:03d}.txt"), "".join(f"{'전과 있음, ' if (i, j) == (99, 1) else ''}담당 {j}번 연락처 010-5{i % 10}{j}{i % 7}-{(i * 37 + j * 11) % 10000:04d}\n" for j in range(2 + i % 3)))
    shutil.copy(os.path.join(SAMPLES, "01_고객명부.csv"), d)
    write(os.path.join(d, "그림.png"), b"\x89PNG\r\n\x1a\n")            # 이미지를 끄고 검사해 '끈 형식' 알림을 본다


def make_behind(d):
    """줄로 적지 않는 것이 있는 파일: 사건번호 목록(검사할 때 뺌)과, 찾은 것이 많아 앞쪽만 적는 표."""
    write(os.path.join(d, "사건 목록.txt"), "".join(f"{i + 1} 25누{1103 + i * 37}\n" for i in range(6)))
    for n in ("주차 메모", "방문 기록"):
        write(os.path.join(d, f"{n}.txt"), "주차 차량 25누1103 확인\n")
    write(os.path.join(d, "긴 명단.csv"), "번호,성명,휴대전화\n" + "".join(f"{i},{NAMES[i % 10]},{mobile(i)}\n" for i in range(60000)))


def make_slow(d):
    """검사하는 동안의 화면을 볼 수 있게 오래 걸리는 표 네 개."""
    for k in range(4):
        write(os.path.join(d, f"큰 명단 {k + 1}.csv"), "번호,성명,휴대전화,이메일\n" + "".join(f"{i},{NAMES[i % 10]},{mobile(i * 4 + k)},abcd{i}@mail.example.com\n" for i in range(120000)))


def make_big(d):
    """실행을 그만둘 틈이 있게 큰 파일 16개 (한 개 16MB, 크기 상한을 1MB 로 낮춰 읽지 않는다)."""
    block = os.urandom(1 << 20)
    for i in range(16):
        with open(os.path.join(d, f"묵은 자료 {i + 1:02d}.txt"), "wb") as fh:
            for _ in range(16):
                fh.write(block)


def ends(t, sel):
    """가운데를 줄인 이름마다, 화면에 실제로 보이는 끝부분."""
    return sorted(t.js("""[...document.querySelectorAll(a)].filter((e) => e.children.length > 1 && e.firstElementChild.scrollWidth > e.firstElementChild.clientWidth).map((e) => {
      const x = e.lastElementChild.getBoundingClientRect(), c = e.closest('td,th,li,.tt').getBoundingClientRect(); return x.width && x.right <= c.right + 1 ? e.lastElementChild.textContent : '(잘림)'; })""", sel))


# ------------------------------------------------------------------ 화면마다 하는 시험
def first_start(t, work):
    p = t.page
    info = t.js("[document.title, S.info.version, document.querySelector('h1').textContent]")
    check("화면 열림", "PI-Scan" in info[0] and bool(info[1]), info)
    # 화면마다 쓰는 상태를 한 곳에 모아 두므로 이름이 겹치면 한쪽이 다른 쪽을 지운다 (다시 켰을 때 지난 결과 안내가 사라지던 까닭)
    clash = t.js("""(() => { class Only extends Main { blank() { return {}; } }
      const base = new Only().state, seen = {}, out = Object.keys(base).filter((k) => k in app.blank());
      [app.blankFile(), app.blankTable(), app.blankRun()].forEach((p) => Object.keys(p).forEach((k) => {
        const v = JSON.stringify(p[k]); if (k in seen && seen[k] !== v) out.push(k); seen[k] = v; }));
      return out; })()""")
    check("화면끼리 같은 이름의 상태를 다르게 쓰지 않음", not clash, ", ".join(clash))
    check("처음 켜면 지난 결과가 없고, 고른 곳이 없으면 [검사 시작]을 누를 수 없음", t.js("app.vLeft(app.state) === null") and p.is_disabled("footer button:has-text('검사 시작')"))
    t.wait("app.state.drives !== null", 120)
    t.shot("1_start", "파일 고르기", "폴더 고르기", "검사 시작")
    # 끌다가 취소: 강조가 남지 않아야 함 (사용자 제보 2026-12-02, D-106). 끌기가 창 밖에서 끝나면 끝 신호가 오지 않을 수 있어(CDP 의 dragCancel 도
    # 아무 신호를 주지 않음), 끝 신호 없이 시작 신호만 낸 뒤 ① 마우스를 움직이면 바로 ② 그냥 두어도 잠시 뒤 사라지는지 실제 창에서 확인
    drag = ("(() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.txt')); for (const n of ['dragenter', 'dragover'])"
            " document.body.dispatchEvent(new DragEvent(n, {bubbles: true, cancelable: true, dataTransfer: dt})); })()")
    lit = "!!document.querySelector('[data-drop=true]')"
    p.evaluate(drag)
    shown = t.js(lit)
    p.mouse.move(40, 400)
    p.mouse.move(60, 420)
    time.sleep(0.2)
    moved = t.js(lit)
    p.evaluate(drag)
    time.sleep(1.5)
    check("끌기 중에는 놓는 칸을 강조하고, 끝 신호 없이 멈춰도 강조가 사라짐", shown and not moved and not t.js(lit), f"강조={shown}, 마우스를 움직인 뒤={moved}")
    t.js("App.onDropPaths(a)", [work])
    t.wait("app.state.targets.length === 1")
    text = p.inner_text("main")
    p.click("button:has-text('빼기') >> nth=-1")
    check("끌어다 놓은 폴더가 검사할 곳에 들어가고 [빼기]로 빠짐", "직접 고른 곳 1개" in text and t.js("app.state.targets.length") == 0)
    t.js("App.onDropPaths(a)", [os.path.join(work, "총무", f"{LONG}{i}.csv") for i in (3, 4)])          # 긴 경로의 뒤가 잘려 모두 같아 보이면 안 된다
    t.wait("app.state.targets.length === 2")
    tail = ends(t, ".ls li b[data-mid]")
    p.click("button:has-text('모두 빼기')")
    check("직접 고른 곳: 이름이 길어도 끝(판 번호)이 보여 구분할 수 있음", len(tail) == 2 and tail[0].endswith("v3.csv") and tail[1].endswith("v4.csv") and t.js("app.state.targets.length") == 0, tail)


def scan_and_list(t, work):
    p = t.page
    t.scan([work])
    s, c = t.js("app.state.sum"), t.js("app.state.L.counts")
    check("검사 완료", s["state"] == "done", f"파일 {s['files_total']}개, 정리할 파일 {c['todo']}개, 읽지 못한 파일 {c['unread']}개")
    check("정리할 파일의 수가 제목·탭·표에서 같음", c["todo"] >= 15 and f"정리할 파일이 {c['todo']}개" in p.inner_text("h1") and p.locator(".l tbody tr").count() == c["todo"], p.inner_text("h1"))
    rank = {"매우 높음": 0, "높음": 1, "보통": 2, "낮음": 3, "": 4}
    risks = t.js("app.state.L.rows.map((x) => x.risk)")
    check("위험한 것부터 나옴", [rank[x] for x in risks] == sorted(rank[x] for x in risks) and risks[0] == "매우 높음", risks)
    t.shot("2_list", "정리할 파일", "여러 개 고르기", "하나씩 살펴보며 정하기", "확인하고 실행하기")
    names = "app.state.L.rows.map((x) => x.name)"
    p.select_option("select[aria-label='폴더']", t.js("app.state.L.folders.find((x) => /민원.$/.test(x.path)).path"))
    t.wait("app.state.L.total === 2")
    folder = sorted(t.js(names))
    p.select_option("select[aria-label='폴더']", "")
    p.fill("input[aria-label='파일 이름이나 폴더 찾기']", "명부")
    t.wait("app.state.L.rows.length && app.state.L.rows.every((x) => x.name.includes('명부'))")
    found = t.js(names)
    p.fill("input[aria-label='파일 이름이나 폴더 찾기']", "수정본")
    t.wait("app.state.L.rows.length === 2 && app.state.L.rows.every((x) => x.name.includes('수정본'))")
    tail = ends(t, ".l .nm")
    check("목록: 이름이 길어도 끝(판 번호)이 보여 구분할 수 있음", len(tail) == 2 and tail[0].endswith("v3.csv") and tail[1].endswith("v4.csv"), tail)
    p.click(".l .nm[title$='v3.csv']")                          # 파일 하나만 표로: 이름이 길어도 건수와 찾기 칸이 그대로 보인다
    t.wait("app.state.scr === 'file' && !app.moving")
    p.click("button:has-text('표로 보기')")
    t.wait("app.state.scr === 'table' && app.state.T")
    head = t.js("(() => { const h = document.querySelector('.tv h1'), r = h.lastElementChild.getBoundingClientRect(), f = document.querySelector('.tv .fd').getBoundingClientRect(); return [h.textContent, h.lastElementChild.scrollWidth <= h.lastElementChild.clientWidth + 1 && r.right < f.left, Math.round(f.width)]; })()")
    t.shot("2c_one_table", "‹ 파일로 돌아가기", "거르기 지우기", "같은 값 묶기")
    check("파일 하나를 표로: 이름이 길어도 찾은 수와 찾기 칸이 그대로 보임", head[0].endswith("v3.csv에서 찾은 것 2건") and head[1] and head[2] >= 200, head)
    p.click("button:has-text('‹ 파일로 돌아가기')")
    t.wait("app.state.scr === 'file'")
    t.list()
    p.fill("input[aria-label='파일 이름이나 폴더 찾기']", "")
    p.select_option("select[aria-label='차례']", "name")
    t.wait(f"app.state.L.total === {c['todo']} && app.state.L.rows[0].name.startsWith('01_')")
    got = t.js(names)
    p.select_option("select[aria-label='차례']", "risk")
    check("목록: 폴더·이름으로 거르고 이름 차례로", folder == ["상담 기록.txt", "회신할 주소.txt"] and len(found) == 3 and got == sorted(got), f"{folder} {found}")
    # 정하기: 같은 단추를 한 번 더 누르면 취소되므로 [되돌리기]를 보이지 않는다
    t.wait("app.state.L.sort !== 'name' || app.state.sort === 'risk'")
    b = "button[aria-label='다 쓴 메모.txt 지우기']"
    p.click(b)
    t.wait("app.state.L.counts.del === 1")
    on = p.get_attribute(b, "aria-pressed"), p.inner_text(b), t.footer()
    p.click(b)
    t.wait("app.state.L.counts.del === 0")
    check("[지우기]를 누르면 '지울 예정', 한 번 더 누르면 취소", on[0] == "true" and on[1] == "지울 예정" and "정한 일 1개" in on[2] and "되돌리기" not in on[2] and p.inner_text(b) == "지우기", on[1])
    p.click("button:has-text('여러 개 고르기')")
    for n in ("다 쓴 메모.txt", "명부 1.csv", "명부 2.csv"):
        p.click(f"input[aria-label='{n} 고르기']")
    t.shot("2a_many", "암호 보관으로", "지우기로", "그대로 두기", "개인정보 아님", "다시 검사")
    p.click("button:has-text('암호 보관으로')")
    t.wait("app.state.L.counts.lock === 3")
    foot = t.footer()
    p.click("footer button:has-text('되돌리기')")
    t.wait("app.state.L.counts.lock === 0")
    check("여러 개를 골라 한꺼번에 정하고, [되돌리기]를 누르면 고른 것까지 돌아옴", "암호 보관 3" in foot and "되돌렸습니다" in t.said() and t.js("app.picked(app.state).length") == 3, foot.replace("\n", " "))
    p.click(".bn button:has-text('다시 검사')")
    t.wait("app.state.msg.includes('파일 3개를 다시 검사했습니다')")
    n = c["todo"]
    same = t.js("app.state.L.counts.todo") == n
    for x in ("명부 1.csv", "명부 2.csv"):
        p.click(f"input[aria-label='{x} 고르기']")
    p.click(".bn button:has-text('개인정보 아님')")
    p.wait_for_selector("[role=dialog]")
    text = p.inner_text("[role=dialog]")
    t.shot("2b_many_none", "취소", "모두 ‘아님’으로 답하기")
    p.click("[role=dialog] button:has-text('모두 ‘아님’으로 답하기')")
    t.wait(f"app.state.L.counts.todo === {n - 2} && app.state.L.counts.fin === 2")
    p.click("footer button:has-text('되돌리기')")
    t.wait(f"app.state.L.counts.todo === {n} && app.state.L.counts.fin === 0")
    check("고른 파일을 한꺼번에 다시 검사하거나, 물어본 뒤 개인정보가 아닌 파일로 표시하고 되돌림", same and "파일 2개를 개인정보가 아닌 파일로" in text and "명부 1.csv" in text and "‘확실’하거나" in text, text.split("\n")[0])
    if t.js("app.state.multi"):
        p.keyboard.press("Escape")


def one_file(t):
    p = t.page
    t.open("01_고객명부.csv")
    heads = t.js("app.state.F.groups.map((g) => g.type)")
    check("파일 하나: 찾은 것이 묶음으로 나옴", "주민등록번호" in heads and "건" in p.inner_text(".ct h2"), f"{p.inner_text('.ct h2')} · {len(heads)}묶음")
    head = t.js("app.vFile(app.state).day")
    # 같은 값이 있는 다른 파일을 열어 본다
    t.open("상담 기록.txt")
    i = t.js("app.state.f")
    s = next(k for k in range(t.js("app.state.F.n")) if t.tidy("file", i, {"sel": [k]})["card"].get("n_others"))
    t.js("app.peek({ sel: [a], ask: '' })", s)
    t.wait(f"app.state.F.card && app.state.sel[0] === {s}")
    p.click("aside dd button:has-text('인지 보기')")
    p.wait_for_selector("[role=dialog]")
    t.shot("3g_same", "닫기")
    val, to = t.js("[document.querySelector('.qv b').textContent, app.state.F.card.others[0].name]")
    p.click("[role=dialog] li button")
    t.wait("!app.state.box && !app.moving && app.state.F.card")
    check("파일의 형식과 크기가 보이고, 같은 값이 있는 다른 파일로 바로 감", "CSV" in head and "KB" in head and t.js("[document.querySelector('.qv b').textContent, app.state.F.name]") == [val, to], f"{head} · {to}")
    t.open("01_고객명부.csv")
    t.shot("3_file", "계속 쓸 파일", "다 쓴 파일", "그대로 두기", "직접 고친 뒤 다시 검사", "다음 파일 보기", "확인하고 실행하기")
    # 의심만 있는 파일: 맞는지부터 묻는다
    t.open("회신할 주소.txt")
    check("'의심'만 있는 파일은 묻는 칸부터 보이고, 바로 정할 수도 있음", "개인이 쓰는 이메일인가요?" in p.inner_text("aside") and p.is_visible("aside button[aria-label='지우기']"), p.inner_text("aside h2"))
    t.shot("3a_ask", "8건 모두 개인 이메일이에요", "8건 모두 기관 이메일이에요", "하나씩 보고 답하기", "지우기")
    p.click("button:has-text('하나씩 보고 답하기')")
    t.wait("app.state.sel.length === 1")
    first = t.js("app.state.sel[0]")
    p.keyboard.press("v")
    t.wait("app.state.shown")
    see = t.js("[app.state.shown.value.includes('@mail.example.com') && !app.state.shown.value.includes('*'), document.querySelector('.qv b').textContent === app.state.shown.value]")
    t.shot("3b_value", "개인 이메일이에요", "기관 이메일이에요", "지금 가리기")
    p.keyboard.press("o")
    t.wait(f"app.state.F.left === 7 && app.state.sel.length === 1 && app.state.sel[0] !== {first} && app.state.shown && app.state.shown.i === app.state.sel[0]")
    check("원래 값을 보고 O로 답하면 다음 값이 이어서 보임", all(see), see)
    t.js("window.dispatchEvent(new Event('blur'))")
    time.sleep(0.2)
    check("다른 창으로 옮겨 가면 원래 값을 바로 가림", t.js("app.state.shown === null && document.querySelector('.qv b').textContent.includes('*')"))
    second = t.js("app.state.sel[0]")
    p.keyboard.press("x")
    t.wait(f"app.state.F.left === 6 && app.state.sel.length === 1 && app.state.sel[0] !== {second}")
    p.keyboard.press("Control+z")
    t.wait("app.state.F.left === 7")
    check("Ctrl+Z 로 방금 한 답을 되돌리면 그 값이 다시 골라짐", "되돌렸습니다" in t.said() and t.js("app.state.sel.join()") == str(second), t.said())
    at = t.js("app.state.F.groups[0].k")
    t.js("app.peek({ sel: [], next: { key: a } })", at)                       # 묶음의 물음으로 돌아가기
    t.wait("app.state.ask && !app.state.sel.length")
    p.click("button:has-text('하나씩 보고 답하기')")
    t.wait("app.state.sel.length === 1")
    a = t.js("app.state.sel[0]")
    p.click("button:has-text('모르겠어요, 넘어가기')")
    t.wait(f"app.state.sel.length === 1 && app.state.sel[0] !== {a}")
    check("모르는 값은 답하지 않고 넘어감", t.js("app.state.F.left") == 7)
    t.js("app.peek({ sel: [], ask: '', skip: {}, next: { key: a } })", at)
    t.wait("app.state.ask && !app.state.sel.length")
    p.click("aside .as button >> nth=1")
    t.wait("app.state.F.left === 0 && !app.state.ask")
    check("남은 것에 한꺼번에 답하면 '이 파일을 어떻게 할까요?'로 넘어감", "이 파일을 어떻게 할까요?" in p.inner_text("aside"), t.said())
    p.keyboard.press("2")
    t.wait("app.state.F.plan === 'del'")
    p.keyboard.press("1")
    t.wait("app.state.F.plan === 'lock'")
    t.shot("3c_planned", "계속 쓸 파일", "목록 보기", "확인하고 실행하기")
    p.keyboard.press("1")
    t.wait("!app.state.F.plan")
    check("1·2 글쇠로 정하고, 같은 글쇠로 취소", True)
    p.keyboard.press("Escape")
    t.wait("app.state.scr === 'list'")
    # 그대로 두기: 까닭을 적고, 설정에서 취소하면 다시 정리할 파일로 (D-259)
    t.open("상담 기록.txt")
    notes = p.inner_text(".ct")
    p.keyboard.press("3")
    p.wait_for_selector("[role=dialog]")
    p.fill("[role=dialog] input[type=text]", "화면 자동 시험")
    t.shot("3d_keep", "그대로 두기", "취소")
    p.keyboard.press("Escape")
    time.sleep(0.2)
    shut = t.js("app.state.box === '' && app.state.scr === 'file' && !app.state.F.end")
    p.keyboard.press("3")
    p.fill("[role=dialog] input[type=text]", "화면 자동 시험")
    p.click("[role=dialog] button:has-text('그대로 두기')")
    t.wait("app.state.F.end")
    check("그대로 두기: Esc 로 닫으면 그대로, 까닭을 적고 누르면 끝낸 파일로", shut and "민감정보가 함께 있습니다: 건강" in notes and "이 파일은 끝났습니다" in p.inner_text("aside") and "화면 자동 시험" in p.inner_text("aside"), notes.split("\n")[-1])
    t.list("끝낸 파일")
    t.shot("3e_done_files", "정한 것 취소")
    kept = p.inner_text("main")
    t.nav("설정")
    p.click("[role=tab]:has-text('답한 기록')")
    t.wait("app.state.ex && document.querySelectorAll('.ex li').length >= 2")
    t.shot("3f_rules", "취소", "저장")
    p.click(".ex li:has-text('상담 기록.txt') button")
    t.wait("app.state.ex.files.length === 0")
    p.click("[role=dialog] .pc button:has-text('닫기')")
    t.list()
    check("설정 › 답한 기록에서 취소하면 정리할 파일로 돌아옴", "화면 자동 시험" in kept and t.row("상담 기록.txt") is not None and p.is_visible(".l button.nm[title='상담 기록.txt']"))
    # 직접 고친 뒤 다시 검사
    t.open("고칠 메모.txt")
    p.keyboard.press("5")
    p.click("button:has-text('다 고쳤어요, 다시 검사')")
    t.wait("/그대로입니다/.test(document.querySelector('#toast').textContent)", 20)              # 앞에서 띄운 알림이 아직 보일 수 있다
    same = p.inner_text("#toast")
    with open(t.js("app.state.F.path"), "w", encoding="utf-8") as fh:
        fh.write("담당 업무 메모\n")
    p.click("button:has-text('다 고쳤어요, 다시 검사')")
    t.wait("app.state.F.end")
    check("고치지 않았으면 알리고, 고쳤으면 끝낸 파일로", "그대로입니다" in same and "개인정보가 나오지 않아" in t.said(), t.said())


def table(t):
    p = t.page
    t.nav("찾은 것 모두")
    t.wait("app.state.scr === 'table' && app.state.T")
    total = t.js("app.state.T.total")
    rows = p.locator(".d tbody tr")
    check("찾은 것 모두: 한 쪽에 50줄", total > 1500 and rows.count() == 50 and f"{total:,}건" in p.inner_text("h1"), p.inner_text("h1"))
    t.shot("4_table", "처음", "이전", "다음", "마지막", "같은 값 묶기", "파일 살펴보기", "확인하고 실행하기")
    p.click("button:has-text('다음 ›')")
    t.wait("app.state.T.offset === 50")
    second = p.inner_text("nav[aria-label='표 쪽']")
    n = {x["id"]: x["n"] for x in t.js("app.state.T.types")}
    p.click("[aria-label='항목으로 거르기'] button:has-text('외국인등록번호')")
    t.wait(f"app.state.T.total === {n['frn']}")
    check("쪽을 넘기고, 항목으로 거르면 첫 쪽부터", ("\n2\n" in f"\n{second}\n" or f"2 / {-(-total // 50)}쪽" in second) and t.js("app.state.T.offset") == 0 and "한꺼번에 답하기" in p.inner_text("main"), f"외국인등록번호 {n['frn']}건")
    # 칸 너비 (D-208·D-260): 끌면 그 칸만 바뀌고 왼쪽 칸은 그대로, Home 이면 다시 글에 맞춤
    w = "[...document.querySelectorAll('.d thead th')].map((e) => Math.round(e.getBoundingClientRect().width))"
    p.focus(".cg[data-col=ty]")
    p.keyboard.press("Home")
    time.sleep(0.6)
    w0 = t.js(w)
    g = p.locator(".cg[data-col=ty]").bounding_box()
    x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x + 15, y)
    p.mouse.move(x + 30, y)
    p.mouse.up()
    time.sleep(0.6)
    w1 = t.js(w)
    kept = t.js("S.settings.col_widths")
    p.focus(".cg[data-col=ty]")
    p.keyboard.press("Home")
    time.sleep(0.6)
    check("칸 너비: 끌면 그 칸만 바뀌고 Home 이면 다시 글에 맞춤", abs(w1[2] - w0[2] - 30) <= 2 and w1[:2] == w0[:2] and abs(sum(w1) - sum(w0)) <= 2 and kept == {"ty": w1[2]} and t.js(w) == w0, f"{w0} → {w1} {kept}")
    p.click("button:has-text('거르기 지우기')")
    t.wait(f"app.state.T.total === {total}")
    p.click("[aria-label='항목으로 거르기'] button:has-text('민감정보(건강)')")
    t.wait("app.state.t.sens === '건강' && app.state.T.rows.every((x) => x.sens === '건강')")
    check("민감정보가 함께 있는 것만 보기", 0 < t.js("app.state.T.total") < total, t.js("app.state.T.total"))
    # 줄을 누르면 그 자리에서 원래 값이 보이고, O·X 로 답하면 다음 줄로
    p.click(".d tbody tr >> nth=0")
    t.wait("app.state.shown")
    cell = t.js("[document.querySelector('.d tbody tr [data-eye=true]').textContent.trim() === app.state.shown.value, document.querySelector('.tp').textContent.includes('앞뒤 글')]")
    t.shot("4a_value", "맞음", "아님", "지금 가리기", "파일 살펴보기")
    cur = t.js("app.state.cur")
    p.keyboard.press("o")
    t.wait(f"app.state.cur.join() !== '{cur[0]},{cur[1]}'")
    check("표에서 줄을 누르면 원래 값, O 로 답하면 다음 줄", all(cell) and "맞다고 답했습니다" in t.said(), f"{cell} {t.said()}")
    p.click("footer button:has-text('되돌리기')")
    t.wait("app.state.T.rows.every((x) => !x.a)")
    p.click("button:has-text('거르기 지우기')")
    t.wait(f"app.state.T.total === {total}")
    # 같은 열에 한꺼번에: 답 기록은 한 줄, 되돌리면 모두 돌아옴 (D-127·D-201)
    i = t.row("참석 연락처.csv")["i"]
    p.select_option("select[aria-label='파일로 거르기']", str(i))
    t.wait("app.state.T.total === 60")
    p.click("[aria-label='항목으로 거르기'] button:has-text('성명')")
    t.wait("app.state.T.total === 30")
    p.click(".d tbody tr >> nth=3")
    t.wait("app.state.RW.scopes.some((x) => x.v === 'col')")
    time.sleep(0.3)
    p.select_option("select[aria-label='어디까지 똑같이 답할까요']", "col")
    p.click(".tp button:has-text('아님')")
    t.wait("app.state.T.rows.every((x) => x.a === 'no')")
    rules = t.js("call('list_exceptions').then((r) => [r.file_cols.length, r.locations.length])")
    p.click("footer button:has-text('되돌리기')")
    t.wait("app.state.T.rows.every((x) => !x.a)")
    check("'이 문서의 같은 열'에 한꺼번에 답하면 기록은 한 줄, 되돌리면 모두 돌아옴", rules[0] == 1, rules)
    p.click("button:has-text('거르기 지우기')")
    t.wait(f"app.state.T.total === {total}")
    p.click("[aria-label='항목으로 거르기'] button:has-text('주민등록번호')")
    t.wait("app.state.t.type === 'rrn'")
    p.click("button:has-text('모두 아님')")
    p.wait_for_selector("[role=dialog]")
    text = p.inner_text("[role=dialog]")
    t.shot("4b_all_no", "취소", "모두 아님")
    p.keyboard.press("Escape")
    time.sleep(0.3)
    check("여러 파일의 '확실'한 것까지 한꺼번에 아니라고 하면 먼저 물음 — Esc 면 창만 닫히고 그대로", "파일 " in text and "‘확실’인 것이" in text and t.js("app.state.scr === 'table' && !app.state.box && !app.state.T.rows.some((x) => x.a)"), text.split("\n")[0])
    p.click("button:has-text('거르기 지우기')")
    t.wait(f"app.state.T.total === {total}")
    p.click("button:has-text('같은 값 묶기')")
    t.wait("app.state.group && app.state.T.total < app.state.T.base")
    same = p.inner_text("h1")
    p.click("[aria-label='항목으로 거르기'] button:has-text('성명')")
    t.wait("app.state.t.type === 'name' && app.state.T.hits < app.state.T.base")
    n = t.js("[app.state.T.total, app.state.T.hits, app.state.T.yet, document.querySelector('.tv h1').textContent, document.querySelector('.tv').innerText]")
    t.shot("4c_group", "거르기 지우기", "모두 맞음", "모두 아님")
    j = t.js("app.state.T.rows.findIndex((x) => x.n > 1)")                     # 묶은 줄에 답하면 묶은 것 모두에 답한다: 아래 칸에도 그렇게 적혀야 한다
    p.click(f".tv tbody tr >> nth={j}")
    t.wait(f"app.state.cur && app.state.cur[1] === app.state.T.rows[{j}].s && app.state.RW.s === app.state.cur[1]")
    many = t.js(f"[app.state.T.rows[{j}].n, document.querySelector(\"select[aria-label='어디까지 똑같이 답할까요']\").options[0].text]")
    check("같은 값 묶기 — 묶은 줄의 답이 어디까지 걸리는지 적혀 있음", many[0] > 1 and many[1] == f"묶은 {many[0]:,}건 모두", many)
    p.click("button:has-text('같은 값 묶기')")
    t.wait("!app.state.group && app.state.T.total === app.state.T.hits")
    ungrouped = t.js("app.state.T.yet")
    p.click("button:has-text('거르기 지우기')")
    t.wait(f"app.state.T.total === {total}")
    check("같은 값 묶기 — 묶어 보아도 한꺼번에 답할 건수는 실제로 답하는 건수", "같은 값끼리 묶어" in same and n[0] < n[1] and n[2] == ungrouped and f"{n[1]:,}건을 {n[0]:,}줄로 묶음" in n[3]
          and f"아직 답하지 않은 {n[2]:,}건" in n[4], (same, n[:4], ungrouped))
    # 표에서 파일로, 파일에서 표로 오가기
    p.fill("input[aria-label='파일·위치·값 찾기']", "상담 기록")
    t.wait("app.state.T.total > 0 && app.state.T.rows.every((x) => x.file === '상담 기록.txt')")
    p.click(".d tbody tr >> nth=1")
    time.sleep(0.4)
    s = t.js("app.state.cur[1]")
    p.click("button:has-text('파일 살펴보기')")
    t.wait("app.state.scr === 'file' && !app.moving")
    there = t.js("app.state.sel[0]") == s and p.is_visible("button:has-text('‹ 표')")
    p.click("button:has-text('‹ 표')")
    t.wait("app.state.scr === 'table'")
    back = t.js("app.state.t.text") == "상담 기록"
    t.open("상담 기록.txt")
    p.click(".ct button:has-text('표로 보기')")
    t.wait("app.state.scr === 'table' && app.state.t.file !== ''")
    p.click("button:has-text('파일로 돌아가기')")
    t.wait("app.state.scr === 'file'")
    check("표 ↔ 파일: 고른 값·거르기를 지닌 채 오감", there and back and p.is_visible("button:has-text('‹ 목록')"), [there, back])


def unread_files(t):
    p = t.page
    t.list("읽지 못한 파일")
    text = p.inner_text("main")
    t.shot("5_unread", "다시 검사", "정하기")
    p.click("button:has-text('안의 파일 2개 보기')")
    p.wait_for_selector("[role=dialog]")
    inner = p.inner_text("[role=dialog]")
    p.keyboard.press("Escape")
    check("하나도 읽지 못한 압축은 '읽지 못한 파일'이고 안의 파일마다 까닭이 보임", "결산 자료.zip" in text and "보고서.docx" in inner and "붙임.docx" in inner and inner.count("손상") == 2, inner.replace("\n", " / "))
    p.click("button[aria-label='결산 자료.zip 정하기']")
    p.wait_for_selector("[role=dialog]")
    off = p.is_disabled("[role=dialog] .bs button:has-text('정하기')")
    t.shot("5a_unread_set", "직접 열어 보니 개인정보가 없음", "지우기", "정하기")
    p.click("[role=dialog] [role=radio] >> nth=0")
    p.click("[role=dialog] .bs button:has-text('정하기')")
    t.wait("app.state.L.counts.unread_set === 1")
    b = "button[aria-label='결산 자료.zip 정하기']"
    said = p.inner_text(b)
    p.click(b)
    kept = p.get_attribute("[role=dialog] [role=radio] >> nth=0", "aria-checked")
    p.click("[role=dialog] button:has-text('정한 것 취소')")
    t.wait("app.state.L.counts.unread_set === 0")
    check("읽지 못한 파일: 직접 확인한 결과를 적고, 다시 열면 골라 둔 것이 보이고, 취소할 수 있음", off and kept == "true" and p.inner_text(b) == "정하기", said)


def run_plan(t, work, out):
    """정한 대로 실행: 대상 빼기·비밀번호 확인을 거쳐 실제로 지우고 보관한다 (모두 이 시험이 만든 파일)."""
    p = t.page
    paths = {n: t.row(n)["path"] for n in ("다 쓴 메모.txt", "바뀔 메모.txt", "함께 쓰는 메모.txt", "명부 1.csv", "명부 2.csv", "참석 연락처.csv")}
    t.list()
    for n in ("다 쓴 메모.txt", "바뀔 메모.txt", "함께 쓰는 메모.txt", "참석 연락처.csv"):
        p.click(f"button[aria-label='{n} 지우기']")
        t.wait(f"app.state.L.rows.find((x) => x.name === '{n}').plan === 'del'")
    for n in ("명부 1.csv", "명부 2.csv"):
        p.click(f"button[aria-label='{n} 암호 보관']")
        t.wait(f"app.state.L.rows.find((x) => x.name === '{n}').plan === 'lock'")
    p.click("footer button:has-text('확인하고 실행하기')")
    t.wait("app.state.scr === 'run'")
    go = "aside button:has-text('보관하기')"
    n0 = p.inner_text(go)
    p.click("button[aria-label='참석 연락처.csv 빼기']")
    t.wait("app.state.R.n_del === 3")
    check("실행 화면에서 대상을 보고 뺌", n0 == "4개 지우고 2개 보관하기" and p.inner_text(go) == "3개 지우고 2개 보관하기", f"{n0} → {p.inner_text(go)}")
    # 비밀번호: 보기·한글 막기·규칙·Caps Lock (D-212)
    box = "aside input[autocomplete='new-password']"
    kind = "[...document.querySelectorAll(\"aside input[autocomplete='new-password']\")].map((e) => e.type).join()"
    why = "app.vRun(app.state).wait"
    seen, holds = [t.js(kind)], [p.is_disabled(go)]
    for _ in range(2):
        p.click("label:has-text('비밀번호 보기') input")
        seen.append(t.js(kind))
    for a, b in (("비밀번호1234", "비밀번호1234"), ("abcd", "abcd"), ("Synthetic-1234", "Synthetic-1235"), ("Synthetic-1234", "Synthetic-1234")):
        p.fill(box + " >> nth=0", a)
        p.fill(box + " >> nth=1", b)
        t.wait("!app.vRun(app.state).wait.includes('확인하고 있습니다')")
        holds.append((p.is_disabled(go), t.js(why)))
    caps = t.js("""(() => { const e = document.querySelector("aside input[autocomplete='new-password']"), r = [];
        for (const on of [true, false]) { e.dispatchEvent(new KeyboardEvent('keydown', {key: 'a', modifierCapsLock: on, bubbles: true})); r.push(app.state.caps); } return r; })()""")
    check("비밀번호: 보기·한글 막기·규칙·두 칸이 같은지·Caps Lock", seen == ["password,password", "text,text", "password,password"] and holds[0] and [h[0] for h in holds[1:]] == [True, True, True, False]
          and "한글이 들어 있습니다" in holds[1][1] and "똑같이" in holds[3][1] and caps == [True, False], f"{seen} {holds} {caps}")
    if not t.app.exe:                                          # 저장 장치를 알 수 있는 곳에서만 나오는 안내라 글이 있는지만 본다
        t.js("app.setState({ RN: [{ t: 'SSD 에서는 덮어써도 지운 내용이 남을 수 있습니다.', more: '저장 장치를 버릴 때는 드라이브 전체 암호화나 초기화를 함께 해 주세요.' }] })")
    p.click("[role=radio]:has-text('휴지통으로 보내기')")
    bin_ = p.inner_text("main h2 >> nth=0")
    p.click("[role=radio]:has-text('완전 삭제')")
    t.shot("6_run", "돌아가서 다시 정하기", "3개 지우고 2개 보관하기")
    check("지우는 방법을 바꾸면 화면의 말도 바뀜", "휴지통으로 보낼 파일 3개" in bin_ and "완전히 지울 파일 3개" in p.inner_text("main h2 >> nth=0"), bin_)
    # 검사한 뒤에 바뀐 파일(D-228), 내용을 다른 이름과 함께 쓰는 파일(D-239)
    with open(paths["바뀔 메모.txt"], "a", encoding="utf-8") as fh:
        fh.write(f"추가 연락처 {mobile(900)}\n")
    other = os.path.join(out, "다른_폴더의_파일.txt")
    os.link(paths["함께 쓰는 메모.txt"], other)
    p.fill("aside input[type=text][maxlength]", "화면 시험에서 지움")
    p.click(go)
    t.wait("app.state.scr === 'done' && app.state.result", 120)
    hist = t.js("call('get_history')")
    why = [h["action"] for h in hist if "화면 시험에서 지움" in h["detail"]]
    check("실행할 때 적은 까닭이 지운 것과 보관한 것의 조치 이력에 남음", sorted(why) == ["encrypt", "encrypt", "wipe", "wipe"], why)
    left = {n: os.path.exists(x) for n, x in paths.items()}
    zips = [os.path.exists(paths[n][:-4] + "_암호화.zip") for n in ("명부 1.csv", "명부 2.csv")]
    text = p.inner_text("main")
    t.shot("7_done", "남은 파일 정리하기", "엑셀", "CSV", "JSON", "요약 보고서")
    check("정한 대로 실행: 지울 것은 지우고, 보관할 것은 암호 압축 파일로 바꿈", left == {"다 쓴 메모.txt": False, "바뀔 메모.txt": True, "함께 쓰는 메모.txt": False, "명부 1.csv": False, "명부 2.csv": False, "참석 연락처.csv": True}
          and zips == [True, True], f"{left} {zips}")
    check("검사한 뒤 바뀐 파일은 건드리지 않고 알림", "바뀔 메모.txt 파일은 건드리지 않았습니다" in text)
    cells = {r[0]: r[1:] for r in t.js("[...document.querySelectorAll('[data-fit=done] tbody tr')].map((r) => [r.querySelector('[data-mid]').textContent, r.querySelector('.nf .sm').textContent, ...[...r.cells].slice(1).map((c) => c.textContent)])")}
    one = cells["명부 1.csv"]
    check("마침 표: 파일의 폴더와 들어 있던 것을 모두 적음", one[0] and "암호를 걸어 보관" in one[1] and one[2] == "휴대전화번호 5 · 성명 5", one)
    with open(other, encoding="utf-8") as fh:
        same = NAMES[2] in fh.read()
    p.click("button:has-text('어디에 남았는지 보기')")
    where = p.inner_text("[role=dialog]")
    p.keyboard.press("Escape")
    check("내용을 다른 이름과 함께 쓰는 파일은 고른 이름만 지우고 알림", same and "함께 쓰는 메모.txt" in where, where.replace("\n", " / "))
    p.click("button:has-text('이 파일 다시 검사')")
    t.wait("app.state.scr === 'list'")
    row = t.row("바뀔 메모.txt")
    check("바뀐 파일을 다시 검사하면 새 내용으로 다시 정함", row and row["n"] == 3 and not row["plan"], row and row["n"])
    t.list("끝낸 파일")
    fin = p.inner_text("main")
    check("끝낸 파일에 한 일이 남음", all(x in fin for x in ("명부 1_암호화.zip", "암호를 걸어 보관", "다 쓴 메모.txt", "완전 삭제", "고칠 메모.txt", "고친")), fin.replace("\n", " / ")[-420:])
    # 여러 파일을 하나로 묶기
    t.list()
    i = t.row("바뀔 메모.txt")["i"], t.row("참석 연락처.csv")["i"]
    t.js("app.decide(a, 'lock')", list(i))
    t.wait("app.state.L.counts.lock === 2")
    p.click("footer button:has-text('확인하고 실행하기')")
    t.wait("app.state.scr === 'run'")
    p.click("[role=radio]:has-text('하나로 묶기')")
    name = t.js("app.state.R.bundle")
    for k in (0, 1):
        p.fill(f"{box} >> nth={k}", "Synthetic-1234")
    t.wait("!app.vRun(app.state).wait")
    p.click("aside button:has-text('2개 보관하기')")
    t.wait("app.state.scr === 'done' && !app.state.going", 120)
    made = [os.path.join(r, f) for r, _, F in os.walk(work) for f in F if f == name]
    check("하나로 묶기: 두 파일이 암호 압축 파일 하나로", len(made) == 1 and not os.path.exists(paths["바뀔 메모.txt"]) and not os.path.exists(paths["참석 연락처.csv"]), name)


def settings_and_help(t):
    p = t.page
    t.nav("설정")
    tabs = p.locator("[role=tab]")
    for i in range(tabs.count()):
        tabs.nth(i).click()
        time.sleep(0.15)
        t.shot(f"8_set_{i + 1}", "저장", "취소")
    p.click("[role=tab]:has-text('화면')")
    p.click("[role=dialog] [role=radio]:has(b:text-is('어둡게'))")
    p.keyboard.press("Escape")
    held = t.js("app.state.box") == "set"
    p.click("[role=dialog] footer button:has-text('저장')")
    t.wait("!app.state.box")
    dark = t.js("document.documentElement.dataset.theme") == "dark"
    check("설정: 바꾼 것이 있으면 Esc 로 닫히지 않고, 저장하면 바로 바뀜", held and dark, [held, dark])
    t.list()
    t.shot("8a_dark_list", "확인하고 실행하기")
    p.click(".l button.nm >> nth=0")
    t.wait("app.state.scr === 'file' && !app.moving")
    t.shot("8b_dark_file", "계속 쓸 파일", "다음 파일 보기")
    p.keyboard.press("Escape")
    t.js("saveSettings({ theme: 'system' }).then(applyTheme)")
    t.nav("도움말")
    n = p.locator("[role=tab]").count()
    texts = []
    for i in range(n):
        p.locator("[role=tab]").nth(i).click()
        time.sleep(0.1)
        texts.append(len(p.inner_text(".pc")))
        t.shot(f"8c_help_{i + 1}", "닫기")
    check("도움말의 갈래마다 글이 있음", n == 8 and min(texts) > 100, texts)
    p.keyboard.press("Escape")


def many_files(t, d):
    """파일 131개·검출 1,889건: 쪽 넘김, 늦게 온 답."""
    p = t.page
    t.js("saveSettings({ file_groups: S.info.file_groups.map((x) => x.id).filter((x) => x !== 'image') })")
    t.scan([d])
    c = t.js("app.state.L.counts")
    t.nav("마침과 보고서")
    p.click(".nt button:has-text('끈 형식')")
    off = p.inner_text("[role=dialog]")
    t.shot("9c_facts", "닫기")
    p.click("[role=dialog] button:has-text('닫기')")
    check("설정에서 끈 형식의 파일은 검사하지 않았다고 알림", "끈 형식의 파일 1개" in off and "이미지 1개" in off, off.replace("\n", " / "))
    t.js("saveSettings({ file_groups: null })")
    t.list()
    p.click("nav[aria-label='목록 쪽'] button:has-text('다음 ›')")
    t.wait("app.state.L.offset === 100")
    mid = t.js("[document.querySelector(\"nav[aria-label='목록 쪽'] [aria-current=page]\").textContent, app.state.L.offset + 1, app.state.L.offset + app.state.L.rows.length].join()")
    t.shot("9_many")
    p.select_option("select[aria-label='차례']", "many")
    t.wait("app.state.L.offset === 0 && app.state.L.rows[0].name === '01_고객명부.csv'")
    n = t.js("app.state.L.rows.map((x) => x.n)")
    check("목록: 100개씩 넘기고, 차례를 바꾸면 첫 쪽부터", c["todo"] == 131 and c["found"] == 1889 and mid == "2,101,131" and n == sorted(n, reverse=True), f"{mid} · {c['found']}건")
    # 앞에 물은 것의 답이 늦게 와도 뒤에 고른 것을 덮지 않음 (D-217·D-225)
    late = t.js("""(async () => {
      const real = call, L = app.state.L.rows; let first = true;
      call = async (...a) => { const r = await real(...a); if (a[1] === 'file' && first) { first = false; await new Promise((k) => setTimeout(k, 500)); } return r; };
      try { const old = app.enter(L[0].i); await app.enter(L[5].i); await old; await new Promise((k) => setTimeout(k, 200)); } finally { call = real; }
      return [app.state.F.name, L[5].name, document.querySelector('.tt h1').textContent]; })()""")
    check("다른 파일로 바로 옮겨도 앞 파일의 답이 덮지 않음", late[0] == late[1] == late[2], late)
    t.nav("찾은 것 모두")
    t.wait("app.state.scr === 'table'")
    t.js("app.turnTo(99999)")
    t.wait("app.state.T.offset === 1850")
    pg = t.js("app.vTable(app.state).pg.list.map((x) => (x.gap ? '…' : x.n)).join(' ')")
    check("표의 끝을 넘기면 마지막 쪽", t.js("app.state.T.rows.length") == 39 and p.is_disabled("button:has-text('다음 ›')") and p.is_disabled("button:has-text('마지막')"))
    p.click("button:has-text('처음')")
    t.wait("app.state.T.offset === 0")
    t.js("app.turnTo(500)")
    t.wait("app.state.T.offset === 500")
    pg = pg, t.js("app.vTable(app.state).pg.list.map((x) => (x.gap ? '…' : x.n)).join(' ')")
    check("쪽 번호: 번호 칸의 수가 늘 같음", pg == ("1 … 34 35 36 37 38", "1 … 10 11 12 … 38"), pg)
    p.click("[aria-label='항목으로 거르기'] button:has-text('민감정보(범죄경력)')")
    t.wait("app.state.T.total === 1")
    check("민감정보로 거르면 그것만 보임 (D-224)", t.js("app.state.T.rows[0].file") == "메모_099.txt")


def rows_behind(t, d):
    """검사할 때 뺀 줄과, 많이 나와 적지 않은 줄에도 답이 맞게 걸린다 (D-264)."""
    p = t.page
    t.scan([d])
    c = t.js("app.state.L.counts")
    t.nav("찾은 것 모두")
    t.wait("app.state.scr === 'table' && app.state.T")
    p.click("[aria-label='항목으로 거르기'] button:has-text('차량번호')")
    t.wait("app.state.t.type === 'vehicle' && app.state.T.total === 2 && app.state.RW")
    p.select_option("select[aria-label='어디까지 똑같이 답할까요']", "every")
    p.click(".tp button:has-text('맞음')")
    t.wait("app.state.T.total === 3 && app.state.T.rows.every((x) => x.a === 'ok')")
    said, now = t.said(), t.tidy("counts")
    check("검사할 때 뺀 값도 '모든 파일의 같은 값'에 맞다고 답하면 찾은 것에 들어감", (c["todo"], c["none"], now["todo"], now["none"]) == (3, 1, 4, 0) and "뺐던 같은 값 1건도" in said, said)
    t.open("사건 목록.txt")
    p.click(".fs [data-i='0']")
    p.click("aside button:has-text('답 지우기')")
    t.wait("app.state.F.place === 'none'")
    said = t.said()
    t.shot("9d_nothing_left", "‹ 목록")
    gone = "나온 것이 없는 파일" in p.inner_text("aside") and "나오지 않았습니다" in p.inner_text(".ct") and not p.locator(".gh").count()
    p.click("footer button:has-text('되돌리기')")
    t.wait("app.state.F.place === 'todo'")
    check("그 답을 지우면 다시 빠지고, 되돌리면 다시 나옴", gone and "다시 뺐습니다" in said, said)
    # 찾은 것이 많아 앞쪽만 적은 파일: 다시 읽는 데 오래 걸리면 알리고, 누르면 그때 읽는다
    t.open("긴 명단.csv")
    p.click(".fs section[aria-label*='휴대전화'] .gr button")
    p.click("button:has-text('건 모두 아니에요')")
    p.click("[role=dialog] button:has-text('모두 ‘아님’으로 답하기')")
    t.wait("app.state.F.stale")
    t.shot("9e_read_again")
    t.list()
    p.click(".nt button:has-text('다시 읽어야 하는 파일 1개')")
    text = p.inner_text("[role=dialog]")
    t.shot("9f_read_again", "닫기", "지금 다시 읽기")
    p.click("[role=dialog] button:has-text('지금 다시 읽기')")
    t.wait("app.state.L.counts.stale === 0 && !document.querySelector('.nt')", 120)
    f = t.tidy("file", t.row("긴 명단.csv")["i"], {})
    check("많이 나온 파일에 한 답은 다시 읽어 끝까지 적용함", "긴 명단.csv" in text and "모두 적용했습니다" in t.said() and f["n"] == 120000 and t.row("긴 명단.csv")["n"] == 60000, f"{f['n']:,}건 가운데 남은 것 {t.row('긴 명단.csv')['n']:,}건")


def stop_running(t, d):
    """실행하다가 그만두기: 하던 파일까지만 끝내고 나머지는 정해 둔 대로 둔다. 크기 상한을 넘어 읽지 못한 큰 파일을 암호로 보관한다."""
    p = t.page
    t.js("saveSettings({ max_file_mb: 1 })")
    t.scan([d])
    n = len(os.listdir(d))
    t.list("읽지 못한 파일")
    p.click("button:has-text('여러 개 고르기')")
    p.click("input[aria-label='모두 고르기']")
    p.click(".bn button:has-text('정하기')")
    p.click("[role=dialog] [role=radio]:has-text('암호 보관')")
    p.click("[role=dialog] .bs button:has-text('정하기')")
    t.wait(f"app.state.L.counts.lock === {n}")
    p.click("footer button:has-text('확인하고 실행하기')")
    t.wait("app.state.scr === 'run'")
    for k in (0, 1):
        p.fill(f"aside input[autocomplete='new-password'] >> nth={k}", "Synthetic-1234")
    t.wait("!app.vRun(app.state).wait")
    p.click(f"aside button:has-text('{n}개 보관하기')")
    t.wait("app.state.going && app.state.job && app.state.job.k > 0", 60)
    shut = t.js("[...document.querySelectorAll('header nav button')].every((b) => b.disabled)"), t.js("call('close_warning')")
    t.shot("9a_running", "그만두기")
    p.click("aside button:has-text('그만두기')")
    t.wait("app.state.scr === 'done' && !app.state.going && app.state.D", 120)
    text, zips, c = p.inner_text("main"), [f for f in os.listdir(d) if f.endswith("_암호화.zip")], t.tidy("counts")
    t.shot("9b_stopped", "남은 파일 정리하기")
    check("실행하는 동안에는 다른 화면으로 못 가고, 창을 닫으면 물음", shut[0] and "보관하는 중입니다" in shut[1], shut[1].split("\n")[0])
    check("실행을 그만두면 하던 파일까지만 하고 나머지는 정해 둔 대로", "실행을 그만두어" in text and 0 < len(zips) < n and c["lock"] == n - len(zips), f"{n}개 가운데 보관 {len(zips)}개, 남음 {c['lock']}개")
    t.js("saveSettings({ max_file_mb: 500 })")


def while_scanning(t, d):
    """검사하는 동안: 파일별 진행, 잠시 멈추기, 이어서, 그만두기, 그만둔 검사 이어서 하기."""
    p = t.page
    t.scan([d], wait=False)
    t.wait("app.state.on && app.state.p && (app.state.p.current_files || []).length", 60)
    if p.is_visible("button:has-text('파일별로 보기')"):
        p.click("button:has-text('파일별로 보기')")
    t.wait("document.querySelectorAll('.pf li').length > 0", 30)
    t.wait("app.state.p.done >= 1 && app.state.L.rows.length", 120)          # 먼저 끝난 파일은 검사하는 동안에도 열어 볼 수 있다
    t.shot("10_scanning", "잠시 멈추기", "그만두기", "접기")
    first = t.js("app.state.L.rows[0].name")
    p.click(f".l button.nm[title='{first}']")
    t.wait("app.state.scr === 'file' && !app.moving")
    early = t.js("app.state.on") and p.is_visible("aside button:has-text('지우기')")
    p.click("button:has-text('‹ 목록')")
    t.wait("app.state.scr === 'list'")
    warn = t.js("call('close_warning')")
    p.click("button:has-text('잠시 멈추기')")
    t.wait("app.state.paused && app.state.p && app.state.p.state === 'paused' && !app.state.p.pause_settling", 60)
    a = t.js("JSON.stringify([app.state.p.done, (app.state.p.current_files || []).map((x) => x.frac)])")
    time.sleep(1.2)
    b = t.js("JSON.stringify([app.state.p.done, (app.state.p.current_files || []).map((x) => x.frac)])")
    t.shot("10a_paused", "이어서 검사", "그만두기")
    title = p.inner_text("h1")
    p.click("button:has-text('이어서 검사')")
    t.wait("!app.state.paused && app.state.p.state !== 'paused'", 30)
    late = t.js("(App.onProgress({ ...app.state.p, state: 'paused', flips: app.flips - 1 }), app.state.paused)")         # 단추를 누르기 전에 떠난 소식이 늦게 옴
    check("검사하는 동안: 먼저 찾은 파일을 열어 볼 수 있고, 잠시 멈추면 나아가지 않음", early and a == b and "멈추" in title and not late and "검사가 진행 중입니다" in warn, f"{first} {a}")
    p.click("button:has-text('그만두기')")
    t.finished(120)
    s = t.js("app.state.sum.state")
    t.nav("새로 검사")
    t.wait("app.cut(app.state)", 30)
    t.shot("10b_resume", "이어서 검사", "찾은 것만 보기", "지난 결과 지우기", "새로 검사 시작")
    band = p.inner_text(".bn >> nth=-1")
    t.js("(window.was = app.state.sum, 0)")
    p.click(".bn button:has-text('이어서 검사')")
    t.wait("app.state.on", 30)
    p.click("button:has-text('그만두기')")
    t.finished(120)
    check("그만둔 검사는 그 자리에서 [이어서 검사]", s == "cancelled" and "검사를 끝까지 하지 않았습니다" in band, band.split("\n")[0])


def closing(t, work):
    """창 닫기 확인 (Windows 실제 창)."""
    p, app, pid = t.page, t.app, t.app.proc.pid
    wins = lambda: _win_windows(pid)                            # noqa: E731

    def close():
        _post(next(h for h, x in wins() if "PI-Scan" in x and "닫기" not in x), WM_CLOSE)
        dlg, t0 = [], time.time()
        while not dlg and time.time() - t0 < 15 and app.proc.poll() is None:
            time.sleep(0.5)
            dlg = [(h, x) for h, x in wins() if "닫기" in x]
        return dlg

    def cancel(dlg):
        _post(dlg[0][0], WM_COMMAND, IDCANCEL)
        time.sleep(2)
        return app.proc.poll() is None and not [x for _, x in wins() if "닫기" in x]
    t.scan([os.environ.get("SystemRoot", r"C:\Windows")], wait=False)
    t.wait("app.state.on", 30)
    time.sleep(1.5)
    dlg = close()
    check("검사 중 닫으면 확인 창", dlg, [x for _, x in wins()] + (_child_texts(dlg[0][0]) if dlg else []))
    if dlg:
        check("확인 창에서 [취소]하면 창 유지", cancel(dlg))
    p.click("button:has-text('그만두기')")
    t.finished(300)
    t.scan([work])
    i = t.js("app.state.L.rows[0].i")
    t.js("app.decide(a, 'del')", [i])
    t.wait("app.state.L.counts.del === 1")
    dlg = close()
    text = _child_texts(dlg[0][0]) if dlg else []
    check("정해 두고 실행하지 않은 것이 있으면 닫을 때 알림", dlg and "실행하지 않은 파일이 1개" in " ".join(text) and cancel(dlg), text)
    t.js("app.decide(a, '')", [i])
    t.wait("app.state.L.counts.del === 0")
    time.sleep(1)
    close()
    try:
        app.proc.wait(30)
    except subprocess.TimeoutExpired:
        pass
    why = ""
    if app.proc.poll() is None:
        why = [x for _, x in wins()] + [y for h, x in wins() if "닫기" in x for y in _child_texts(h)]
        try:
            shutil.copytree(os.path.join(app.appdata, "PI-SCAN", "logs"), os.path.join(app.out, "app_logs_close"), dirs_exist_ok=True)
        except Exception:
            pass
    check("검사가 끝나고 정한 것이 없으면 묻지 않고 닫힘", app.proc.poll() is not None, why)


def start_again(t, work):
    """다시 켜면 지난 결과를 이어서 정리한다. 그대로 두기로 한 것과 답한 것이 남아 있다."""
    p = t.page
    t.list()
    i = t.row("상담 기록.txt")["i"]
    t.js("app.finish([a], 'keep', '화면 자동 시험', '')", i)
    t.wait("app.state.L.counts.fin > 0")
    n = t.js("app.state.L.counts.todo")
    time.sleep(1.5)                                            # 뒤에서 보관하는 동안
    t.app.kill()
    p = t.app.start()
    t.wait("app.state.drives !== null", 120)
    band = p.inner_text(".bn >> nth=-1")
    t.shot("11_start_again", "이어서 정리하기", "지난 결과 지우기", "새로 검사 시작")
    picked = t.js("app.state.same && app.state.targets.length > 0")
    p.click("button:has-text('이어서 정리하기')")
    t.wait("app.state.has && app.state.scr !== 'start'", 60)
    row = t.row("상담 기록.txt", "fin")
    check("다시 켜면 이어서 정리: 지난번에 검사한 곳을 미리 고르고, 남은 수와 정한 것이 그대로", f"{n:,}개" in band and picked and t.js("app.counts(app.state).todo") == n and row and row["why"] == "화면 자동 시험", band.split("\n")[0])


def other_account(t):
    """다른 PC·다른 Windows 계정에서 옮겨 온 자료 (D-240): 지난 결과를 열 수 없다고 알리고, 맞춰 볼 수 없는 답을 표시한다."""
    t.app.kill()
    d = os.path.join(t.app.appdata, "PI-SCAN")
    kept = os.path.join(d, "last_result.json.gz")
    with open(kept, "wb") as fh:
        fh.write(b"PI-SCAN LOCKED 1\n" + (64).to_bytes(4, "little") + os.urandom(64))
    with open(os.path.join(d, "actions.json"), encoding="utf-8") as fh:
        a = json.load(fh)
    a["values"].append({"hash": "0" * 40, "type_id": "mobile", "masked": "010-****-0000", "reason": "합성", "at": "2026-01-01 00:00",
                        "user": "", "first_path": "", "dead": True})
    with open(os.path.join(d, "actions.json"), "w", encoding="utf-8") as fh:
        json.dump(a, fh, ensure_ascii=False)
    p = t.app.start()
    t.wait("app.state.drives !== null", 120)
    text, names = p.inner_text(".bn >> nth=-1"), t.js("app.vLeft(app.state).btns.map((b) => b.name)")
    check("다른 계정에서 보관한 지난 결과는 열 수 없다고 알림", "열 수 없습니다" in text and "1개도 적용되지 않" in text and names == ["지난 결과 지우기"], text.replace("\n", " "))
    t.shot("12_other_account", "지난 결과 지우기")
    was = t.js("app.state.last")
    t.js("app.setState({ last: { exists: false, locked: true, no_lock: true, lost_rules: 0 } })")          # 이번 실행에서만 잠금을 쓸 수 없음 (D-250)
    text = p.inner_text(".bn >> nth=-1")
    check("이번 실행에서만 못 여는 것이면 다시 켜라고 알림", "다시 켜면 열립니다" in text and "보관하지 않습니다" in text and "새로 보관" not in text and not t.js("app.vLeft(app.state).btns.length"), text.replace("\n", " "))
    t.js("app.setState({ last: a })", was)
    t.nav("설정")
    p.click("[role=tab]:has-text('답한 기록')")
    t.wait("document.querySelector('.ex') && document.querySelector('.pc').textContent.includes('010-****-0000')", 10)
    check("맞춰 볼 수 없는 답은 '적용 안 됨'으로 보임", "적용 안 됨" in p.inner_text(".ex li:has-text('010-****-0000')"))
    p.keyboard.press("Escape")
    p.click("button:has-text('지난 결과 지우기')")
    p.click("[role=dialog] .bs button:has-text('지난 결과 지우기')")
    t.wait("!app.state.box && !app.vLeft(app.state)", 10)
    check("[지난 결과 지우기]로 열 수 없는 결과를 지움", not os.path.exists(kept))


def run(out, exe):
    from playwright.sync_api import sync_playwright
    os.makedirs(out, exist_ok=True)
    appdata, tmp = tempfile.mkdtemp(prefix="piscan_ui_"), tempfile.mkdtemp(prefix="ui_data_")
    work, many, slow, big, other, behind = (os.path.join(tmp, n) for n in ("자료", "많은 파일", "오래 걸리는 파일", "큰 파일", "다른 곳", "뺀 줄"))
    shutil.copytree(SAMPLES, os.path.join(work, "시료"), ignore=shutil.ignore_patterns("long"))        # 원래 시료는 건드리지 않는다
    make_small(work)
    os.makedirs(many)
    make_many(many)
    make_slow(slow)
    make_behind(behind)
    os.makedirs(big)
    make_big(big)
    os.makedirs(other)
    with sync_playwright() as pw:
        app = App(pw, exe, appdata, out)
        t = UI(app)
        try:
            app.start()
            first_start(t, work)
            scan_and_list(t, work)
            one_file(t)
            table(t)
            unread_files(t)
            run_plan(t, work, other)
            settings_and_help(t)
            many_files(t, many)
            rows_behind(t, behind)
            stop_running(t, big)
            while_scanning(t, slow)
            if exe:
                closing(t, work)
                app.kill()
                app.start()
            t.scan([work])
            start_again(t, work)
            other_account(t)
        except Exception as e:
            import traceback
            check("시험 진행", False, f"{type(e).__name__}: {e} @ {traceback.extract_tb(e.__traceback__)[1:][-1].line if e.__traceback__.tb_next else ''}")
            print(traceback.format_exc(), flush=True)
            app.shot("error")
        finally:
            app.kill()
            for d in (appdata, tmp):
                shutil.rmtree(d, ignore_errors=True)
    # 배치: 빌드한 프로그램에서는 글꼴과 창 크기가 서버마다 달라 알리기만 하고, 개발용 화면에서는 실패로 본다
    check(f"배치: 화면 {t.shots}장에서 넘치거나 잘리거나 겹친 것 없음", bool(exe) or not t.bad, "; ".join(t.bad[:12]))
    check("화면 스크립트 오류 없음", not app.errors, "; ".join(app.errors[:5]))
    ok = all(r[1] for r in RESULTS)
    lines = ["# 화면 자동 시험 결과", "", f"- 방식: {'빌드한 프로그램(WebView2 창)' if exe else '개발용 브라우저 모드 ' + (os.environ.get('PISCAN_UI_SIZE') or '1360x880')}",
             f"- 결과: {'통과' if ok else '실패'} ({sum(r[1] for r in RESULTS)}/{len(RESULTS)})", "",
             "| 확인 | 결과 | 내용 |", "|---|---|---|"]
    lines += [f"| {n} | {'통과' if k else '**실패**'} | {d.replace('|', '/').replace(chr(10), ' ')[:200]} |" for n, k, d in RESULTS]
    with open(os.path.join(out, "ui_test.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(out, "ui_test.json"), "w", encoding="utf-8") as fh:
        json.dump({"ok": ok, "results": RESULTS, "layout": t.bad}, fh, ensure_ascii=False, indent=1)
    return 0 if ok else 1


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        sys.exit(2)
    exe = a[a.index("--exe") + 1] if "--exe" in a else ""
    sys.exit(run(a[0], os.path.abspath(exe) if exe else ""))
