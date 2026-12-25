"""화면 자동 시험 (D-63) — 검사 → 결과 → 조치 → 닫기 확인 → 다시 켜서 [지난 결과 열기].

    python tools/ui_test.py 출력폴더 --exe dist\\PI-SCAN\\PI-SCAN.exe   # Windows: 빌드한 프로그램의 실제 WebView2 창
    python tools/ui_test.py 출력폴더                                  # 어디서나: 개발용 브라우저 모드(Chromium)
    PISCAN_UI_SIZE=1028x753 을 주면 빌드 서버와 같은 작은 창으로 돈다 — 빌드 전에는 두 크기 모두 돌린다

Windows 에서는 WebView2 원격 디버깅 포트(PISCAN_UI_TEST_PORT → pywebview REMOTE_DEBUGGING_PORT)로 실제 창에 붙으므로
화면과 Python 사이의 연결(js_api)까지 시험한다. 닫기 확인 창은 Windows 창 메시지(WM_CLOSE)로 확인한다.
합성 시료(tests/samples)만 쓰고, 설정·결과는 임시 APPDATA 에 둔다. 결과: 출력폴더/ui_test.md, *.png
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
KEEP_FILE = "10_업무메모.txt"
RESULTS: list = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(("통과 " if ok else "실패 ") + name + (f" — {detail}" if detail else ""), flush=True)
    return ok


def click_pager(page, sel):
    """결과 칸의 쪽 번호를 누른다. 높이 780px 이하 창은 위쪽 쪽 번호를 숨기므로(D-200) 사용자처럼 보이는 쪽을 누른다."""
    page.click(("#pgTop " if page.is_visible("#pgTop") else "#pgBot ") + sel)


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
            seen, errs = {}, []
            t = time.time()
            while not self.page and time.time() - t < 120:        # 빌드 서버가 느릴 때가 있어 2분까지 (0.5.19·0.5.24 1회씩 실패)
                for ctx in self.browser.contexts:
                    for pg in ctx.pages:
                        if id(pg) not in seen:
                            pg.on("console", lambda m: errs.append(f"console {m.type}: {m.text[:200]}") if m.type in ("error", "warning") else None)
                            pg.on("pageerror", lambda e: errs.append(f"pageerror: {str(e)[:200]}"))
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
                diag = {"페이지": list(seen.values()), "화면 오류": errs[-20:], "프로그램 실행 중": self.proc.poll() is None,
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


def make_many(d):
    """합성 시료: 메모 130개(파일마다 지어낸 휴대전화 번호 2~4개) + 1,500건짜리 고객 명부 1개 → 파일 131개·검출 1,800건 넘게."""
    os.makedirs(d, exist_ok=True)
    for i in range(130):
        with open(os.path.join(d, f"메모_{i:03d}.txt"), "w", encoding="utf-8") as fh:
            for j in range(2 + i % 3):
                fh.write(f"{'전과 있음, ' if (i, j) == (99, 1) else ''}담당 {j}번 연락처 010-5{i % 10}{j}{i % 7}-{(i * 37 + j * 11) % 10000:04d}\n")
    shutil.copy(os.path.join(SAMPLES, "01_고객명부.csv"), d)
    return d


def many_files(page, app):
    d = make_many(tempfile.mkdtemp(prefix="ui_many_"))
    try:
        page.evaluate("(p) => { S.targets = []; return addTargets([p]); }", d)
        page.click("#btnRescan" if page.is_visible("#btnRescan") else "#btnStart")    # 결과 화면에서는 [다시 검사]
        wait_js(page, "S.summary && !S.scanning && S.files.length >= 131", 600)
        time.sleep(1.0)
        heads = "[...document.querySelectorAll('#rows .fhead')].map(h => h.classList.contains('open') ? 1 : 0).join('')"
        st = page.evaluate(heads)
        check("요약: 위험도 높은 파일 20개", len(st) == 20, len(st))
        # 검사 중에 물은 파일 목록의 답이 '검사 끝'보다 늦게 와도 결과 화면을 진행 중 화면으로 덮지 않음 (2026-12-24)
        late = page.evaluate("""async () => {
          const real = call; let first = true;
          call = async (n, ...a) => { const r = await real(n, ...a); if (n === "get_files" && first) { first = false; await new Promise((k) => setTimeout(k, 400)); } return r; };
          try { const old = refreshFiles(); await refreshFiles(true); await old; await new Promise((k) => setTimeout(k, 300)); } finally { call = real; }
          return document.querySelectorAll('#rows .fhead').length;
        }""")
        check("요약: 늦게 온 목록 답이 결과 화면을 덮지 않음", late == 20, str(late))
        check("요약: 첫 파일만 펼침", st == "1" + "0" * 19, st)
        page.locator("#rows .fhead .fh-meta").nth(2).click()
        a = page.evaluate(heads)
        page.locator("#rows .fhead .fh-meta").nth(2).click()
        b = page.evaluate(heads)
        check("요약: 머리줄 누르면 펼침(다른 파일 유지)·다시 누르면 접힘", a[:3] == "101" and b[:3] == "100", f"{a[:5]} → {b[:5]}")
        page.click("[data-foldall]")
        check("요약: 모두 접기", "1" not in page.evaluate(heads), page.evaluate(heads)[:5])
        check("요약: 그 밖의 검출 파일 안내", "그 밖의 검출 파일" in (page.text_content("#sumMore") or ""), page.text_content("#sumMore"))
        page.evaluate("$('pane').scrollTo(0, $('pane').scrollHeight)")
        time.sleep(0.3)
        stuck = page.evaluate("Math.round(document.querySelector('#sumFilters').getBoundingClientRect().top - $('pane').getBoundingClientRect().top)")
        check("요약: 거름 상자 위에 고정", -20 <= stuck <= 20, stuck)
        app.shot("6_many_summary")
        # 전체 발견 위치: 파일 20개씩
        page.click("#btnAllRows")
        wait_js(page, "document.querySelector('#pgTop .pg-cnt')", 30)
        cnt = page.text_content("#pgTop .pg-cnt")
        check("전체 발견 위치: 파일 20개씩 쪽", cnt.startswith("1~20 / 131개 파일"), cnt)
        # 칸 너비 조절 (D-208): 위치 칸은 내용만큼, 끌면 바뀌고, Home 이면 처음으로
        widths = "[...document.querySelectorAll('#pane .tbl .th > span')].map(e => Math.round(e.getBoundingClientRect().width))"
        if page.evaluate("getComputedStyle(document.querySelector('#pane .tbl .th')).display !== 'none'"):
            w0 = page.evaluate(widths)
            b = page.locator(".colgrip[data-col=loc]").bounding_box()
            x, y = b["x"] + 5, b["y"] + b["height"] / 2
            page.mouse.move(x, y); page.mouse.down(); page.mouse.move(x - 10, y); page.mouse.move(x - 20, y); page.mouse.up()
            w1 = page.evaluate(widths)
            page.focus(".colgrip[data-col=loc]"); page.keyboard.press("Home")
            w2 = page.evaluate(widths)
            check("칸 너비: 끌면 바뀌고 Home 이면 처음으로", abs(w0[2] - w1[2] - 20) <= 2 and w2 == w0 and w0[4] >= 98 and w0[2] >= 85, f"{w0} → {w1} → {w2}")
        else:
            check("칸 너비: 좁은 창에서는 칸 제목 숨김", True)
        grouped = page.is_checked("#fGroup")
        page.uncheck("#fGroup")
        wait_js(page, "document.querySelector('#pgTop .pg-cnt').textContent.includes('검출 1,')", 30)
        all_cnt = page.text_content("#pgTop .pg-cnt")
        page.check("#fGroup")
        wait_js(page, "document.querySelector('#pgTop .pg-cnt').textContent.includes('같은 값 묶음')", 30)
        check("'같은 값 묶어 보기' 기본 켜짐·풀면 모두 보임", grouped and "검출 1,889건" in all_cnt, f"기본={grouped}, 풀면 {all_cnt}")
        first = page.text_content("#rows .fhead .fh-name b")
        click_pager(page, '[data-page="2"]')
        wait_js(page, "S.pane.page === 2", 30)
        time.sleep(0.5)
        check("전체 발견 위치: 2쪽 이동", page.text_content("#pgTop .pg-cnt").startswith("21~40") and page.text_content("#rows .fhead .fh-name b") != first,
              page.text_content("#pgTop .pg-cnt"))
        page.select_option("#fGrade", "sure")
        time.sleep(1.0)
        check("거름 바꾸면 1쪽", page.evaluate("S.pane.page") == 1, page.evaluate("S.pane.page"))
        page.select_option("#fGrade", "")
        time.sleep(1.0)
        page.evaluate("S.pane.page = 999; S.pane.loadPage()")
        time.sleep(1.0)
        check("조치 등으로 지금 쪽이 비면 마지막 쪽", page.evaluate("S.pane.page") == 7, page.evaluate("S.pane.page"))
        page.uncheck("#fByFile")
        time.sleep(1.0)
        cnt = page.text_content("#pgTop .pg-cnt")
        check("전체 발견 위치(묶지 않음): 100줄씩", cnt.startswith("1~100 /") and page.locator("#rows .tr").count() == 100, cnt)
        page.evaluate("$('pane').scrollTo(0, 3000)")
        time.sleep(0.5)
        geo = page.evaluate("[Math.round(document.querySelector('#pane .filters').getBoundingClientRect().top - $('pane').getBoundingClientRect().top), !$('toTop').hidden]")
        check("거름 상자·표 제목 고정, [맨 위로] 보임", -20 <= geo[0] <= 20 and geo[1], geo)
        page.click("#toTop")
        time.sleep(1.2)
        check("[맨 위로]", page.evaluate("$('pane').scrollTop") < 50, page.evaluate("$('pane').scrollTop"))
        page.check("#fByFile")
        time.sleep(0.8)
        # 결과 상세: 1,500건 → 100줄씩 15쪽
        page.evaluate("(() => { const f = S.files.find(x => x.name === '01_고객명부.csv'); S.sel = f.index; S.pane = {type:'', grade:'', text:'', offset:0, total:0, group:false, risk:''}; renderFileList(); renderPane(); })()")
        wait_js(page, "document.querySelector('#pgTop .pg-cnt')", 30)
        click_pager(page, '[data-page="15"]')
        wait_js(page, "S.pane.page === 15", 30)
        time.sleep(0.5)
        cnt = page.text_content("#pgTop .pg-cnt")
        check("결과 상세: 100줄씩·마지막 쪽", cnt.startswith("1,401~1,500 / 1,500") and page.locator("#rows .tr").count() == 100, cnt)
        click_pager(page, '[aria-label="첫 쪽"]')
        wait_js(page, "document.querySelector('#pgTop .pg-cnt').textContent.startsWith('1~100')", 30)   # 다시 그린 뒤
        page.click('#pgBot [aria-label="끝 쪽"]')
        wait_js(page, "document.querySelector('#pgTop .pg-cnt').textContent.startsWith('1,401')", 30)
        check("결과 칸 '« 처음'·'마지막 »' 바로가기", page.text_content("#pgTop .pg-cnt").startswith("1,401~"), page.text_content("#pgTop .pg-cnt"))
        # 왼쪽 목록: 100개씩·정렬·요약 고정
        page.click('#fileFoot [aria-label="끝 쪽"]')                   # » 끝 쪽 바로가기 (사용자 요청 2026-12-03)
        time.sleep(0.3)
        check("왼쪽 목록 '»' 끝 쪽·'«' 첫 쪽", "2/2" in page.text_content("#fileFoot"), page.text_content("#fileFoot"))
        page.click('#fileFoot [aria-label="첫 쪽"]')
        time.sleep(0.3)
        page.click('#fileFoot [data-page="2"]')
        time.sleep(0.3)
        lf = page.text_content("#fileFoot")
        check("왼쪽 목록: 100개씩 쪽·요약은 맨 위 고정", "2/2" in lf and page.text_content("#fileList .fitem .n") in ("전체 결과 요약", "검사 진행 요약"), lf)
        order = {}
        for key in ("", "count", "name", "folder"):
            page.select_option("#listSort", key)
            time.sleep(0.3)
            order[key] = page.evaluate("S.visibleIdx.slice(0, 3).map(i => { const f = S.files.find(x => x.index === i); return [f.name, f.total]; })")
        ok_sort = (order["count"][0][1] >= order["count"][1][1] >= order["count"][2][1]
                   and [n for n, _ in order["name"]] == sorted(n for n, _ in order["name"]) and order[""][0][0] == "01_고객명부.csv")
        check("왼쪽 목록 정렬(위험도·검출 수·이름·폴더)", ok_sort, json.dumps(order, ensure_ascii=False)[:180])
        app.shot("6_many_detail")
        # 3차 검토 T-2: 예외 파일의 결과 상세 상태 표시(B-1)와 설정 › 예외·오탐 [해제] 뒤 상태가 돌아오는지(B-2)
        name = "메모_000.txt"
        fi = page.evaluate(f"S.files.find(f => f.name === '{name}').index")
        page.evaluate(f"call('act_files', [{fi}], 'keep', '화면 자동 시험').then(r => {{ S.summary = r.summary; return refreshFiles(true); }})")
        wait_js(page, f"S.files.some(f => f.name === '{name}' && f.status === 'excepted')", 60)
        page.click(f'#fileList [data-sel="{fi}"]')
        time.sleep(0.5)
        badge = page.text_content("#pane .pane-head .badge") or ""
        check("예외 파일 결과 상세의 상태 표시(undefined 아님)", badge.strip() == "예외", badge)
        page.click("#btnSettings")
        page.click('[data-tab="except"]')
        time.sleep(0.8)
        page.evaluate(f"""[...document.querySelectorAll('#setBody [data-unex="files"]')]
                          .find(b => b.parentElement.textContent.includes('{name}')).click()""")
        wait_js(page, f"S.files.some(f => f.name === '{name}' && f.status === 'detected')", 60)
        check("설정 › 예외·오탐 [해제] 뒤 다시 검사해 상태가 돌아옴", True, name)
        page.keyboard.press("Escape")
        # 0.5.29 검토 N-1: '이 파일의 같은 항목 모두 오탐'은 설정에 한 줄, [해제] 한 번으로 모두 돌아옴 (D-127)
        big = "01_고객명부.csv"
        info = page.evaluate(f"""(() => {{ const f = S.files.find(x => x.name === '{big}');
            const t = Object.entries(f.counts).sort((a, b) => b[1] - a[1])[0]; return [f.index, t[0], t[1]]; }})()""")
        fi, tid, n0 = info
        seq = page.evaluate(f"call('get_findings', {fi}, '{tid}', '', 0, 1).then(r => r.items[0].seq)")
        page.evaluate(f"call('mark_finding', {fi}, {seq}, 'file_type', '화면 자동 시험').then(r => {{ S.summary = r.summary; return refreshFiles(true); }})")
        wait_js(page, f"!(S.files.find(f => f.name === '{big}').counts['{tid}'])", 60)
        page.click("#btnSettings")
        page.click('[data-tab="except"]')
        time.sleep(0.8)
        rows = page.evaluate("""[...document.querySelectorAll('#setBody [data-unex="file_types"]')].length""")
        locs = page.evaluate("""[...document.querySelectorAll('#setBody [data-unex="locations"]')].length""")
        page.evaluate("""document.querySelector('#setBody [data-unex="file_types"]').click()""")
        wait_js(page, f"(S.files.find(f => f.name === '{big}').counts['{tid}'] || 0) === {n0}", 60)
        check("항목 단위 오탐: 설정에 한 줄·[해제] 한 번으로 모두 돌아옴", rows == 1 and locs == 0, f"{tid} {n0}건, 항목 규칙 {rows}줄, 위치 {locs}줄")
        page.keyboard.press("Escape")
        page.evaluate(f"(() => {{ S.sel = {fi}; S.pane = {{type:'', grade:'', text:'', offset:0, total:0, group:true, risk:''}}; renderFileList(); renderPane(); }})()")
        wait_js(page, "document.querySelector('#fText')", 30)
        ph = page.get_attribute("#fText", "placeholder") or ""
        check("검색 칸 안내에 '가린 값'·'근거'", "가린 값" in ph and "근거" in ph, ph)
        # 파일 머리의 '민감정보 동반: 범죄경력' 을 누르면 그 표시가 붙은 검출만 (D-224)
        si = page.evaluate("S.files.find(f => f.name === '메모_099.txt').index")
        page.evaluate(f"(() => {{ S.sel = {si}; S.pane = {{type:'', grade:'', text:'', offset:0, total:0, group:true, risk:''}}; renderFileList(); renderPane(); }})()")
        wait_js(page, "document.querySelector('#pane [data-sens]') && document.querySelectorAll('#rows [data-row]').length === 2", 30)
        time.sleep(1.0)                                    # 앞서 고른 큰 파일의 목록이 늦게 와도 덮지 않아야 함 (D-225)
        before = page.evaluate("document.querySelectorAll('#rows [data-row]').length")
        check("다른 파일로 바로 옮겨도 앞 파일의 목록이 덮지 않음", before == 2, f"{before}줄")
        page.click('#pane [data-sens="범죄경력"]')
        wait_js(page, f"document.querySelector('#fText').value.includes('범죄경력') && [0, {before}].indexOf(document.querySelectorAll('#rows [data-row]').length) < 0", 30)      # 0줄은 아직 채워지기 전
        after = page.evaluate("[...document.querySelectorAll('#rows [data-row]')].map(r => r.textContent)")
        check("민감정보 표시를 누르면 그 검출만 보임", 0 < len(after) < before and all("범죄경력" in x for x in after), f"{before}줄 → {len(after)}줄")
        changed_files(page, app, d)
        linked_file(page, app, d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def changed_files(page, app, d):
    """검사한 뒤 바뀐 파일 (D-228): 지우거나 오탐으로 적지 않고 알려 준 뒤, 다시 검사하면 새 내용을 보여 준다. d 는 시험이 만든 임시 폴더."""
    names = ["메모_001.txt", "메모_002.txt"]
    paths = [os.path.join(d, n) for n in names]
    ids = page.evaluate("(n) => n.map(x => S.files.find(f => f.name === x).index)", names)

    def add(k):                                          # 사용자가 다른 프로그램에서 한 줄 더 적고 저장한 것처럼
        with open(paths[0], "a", encoding="utf-8") as fh:
            fh.write(f"추가 연락처 010-5999-{k:04d}\n")
    title = "!document.querySelector('#actScrim').hidden && document.querySelector('#actTitle').textContent.includes('바뀐 파일')"
    total = f"fileOf({ids[0]}).total"
    n0 = page.evaluate(total)
    add(1)
    page.evaluate(f"confirmAction('wipe', {ids})")
    wait_js(page, "!document.querySelector('#actScrim').hidden && document.querySelector('#actOk').textContent.includes('완전 삭제')", 60)
    page.click("#actOk")
    wait_js(page, title, 60)
    body = page.text_content("#actBody") or ""
    check("검사한 뒤 바뀐 파일은 지우지 않고 알림", os.path.exists(paths[0]) and not os.path.exists(paths[1])
          and names[0] in body and names[1] not in body and "지우지 않고 그대로 두었습니다" in body, page.text_content("#actTitle"))
    app.shot("7_changed")
    page.click("#actOk")
    wait_js(page, f"{total} === {n0 + 1} && document.querySelector('#actScrim').hidden", 60)
    check("[다시 검사]하면 새 내용의 결과가 나옴", True, f"{n0}건 → {n0 + 1}건")
    # 연속 검토: 바뀐 것을 안 뒤에 밀려 있던 답도 적지 않음
    page.evaluate(f"(() => {{ S.sel = {ids[0]}; S.pane = {{type:'', grade:'', text:'', offset:0, total:0, group:true, risk:''}}; renderFileList(); return renderPane(); }})()")
    page.click("#btnReview")
    wait_js(page, "S.rv && !S.rv.busy && document.querySelectorAll('#rows [data-row]').length > 1", 10)
    rules = "call('list_exceptions').then(r => r.locations.length)"
    r0 = page.evaluate(rules)
    add(2)
    page.evaluate("(() => { reviewKey('fp'); reviewKey('fp'); })()")
    wait_js(page, title, 30)
    time.sleep(0.5)
    body = page.text_content("#actBody") or ""
    check("연속 검토 중 바뀐 파일에는 답을 적지 않음", page.evaluate(rules) == r0 and page.evaluate("S.rv") is None
          and "맞음·오탐을 적지 않고 그대로 두었습니다" in body, page.text_content("#actTitle"))
    page.click("#actCancel")
    # 한 건 오탐: 확인 창 없이 바로 처리하던 것도 같은 안내
    page.evaluate(f"markNow('mark_finding', 'location', {ids[0]}, 0)")
    wait_js(page, title, 30)
    page.click("#actOk")
    wait_js(page, f"{total} === {n0 + 2} && document.querySelector('#actScrim').hidden", 60)
    page.evaluate(f"markNow('mark_finding', 'location', {ids[0]}, 0)")
    wait_js(page, f"(fileOf({ids[0]}).fp_count || 0) === 1", 60)
    check("다시 검사한 뒤에는 오탐을 적을 수 있음", page.evaluate(rules) == r0 + 1)
    page.evaluate("undoReview()")
    wait_js(page, f"!(fileOf({ids[0]}).fp_count)", 60)


def linked_file(page, app, d):
    """내용을 고르지 않은 다른 파일과 함께 쓰는 파일 (D-239): 고른 이름만 지우고, 내용이 어디에 남았는지 알려 준다."""
    name, out = "메모_003.txt", tempfile.mkdtemp(prefix="pi_ui_out_")
    p, other = os.path.join(d, name), os.path.join(out, "다른_폴더의_파일.txt")
    try:
        os.link(p, other)                                # 검사한 뒤에 만들어도 크기·고친 시각은 그대로라 '바뀐 파일'이 아님
        with open(other, encoding="utf-8") as fh:
            text = fh.read()
        fi = page.evaluate("(n) => S.files.find(f => f.name === n).index", name)
        page.evaluate(f"confirmAction('wipe', [{fi}])")
        wait_js(page, "!document.querySelector('#actScrim').hidden && document.querySelector('#actOk').textContent.includes('완전 삭제')", 60)
        check("누르기 전에도 고른 이름만 없앤다고 알림", "고른 이름만 없애고" in (page.text_content("#actWarn") or "") and page.is_visible("#actCancel"))
        app.shot("8a_shared_before")
        page.click("#actOk")
        wait_js(page, "!document.querySelector('#actScrim').hidden && document.querySelector('#actTitle').textContent.includes('다른 파일에 남아')", 60)
        with open(other, encoding="utf-8") as fh:
            same = fh.read() == text
        body = page.text_content("#actBody") or ""
        check("다른 파일과 내용을 함께 쓰면 고른 이름만 지우고 알림", same and not os.path.exists(p) and name in body
              and "덮어쓰지 않았습니다" in body and not page.is_visible("#actCancel"), page.text_content("#actTitle"))
        app.shot("8_shared")
        page.click("#actOk")
        wait_js(page, "document.querySelector('#actScrim').hidden", 10)
        check("파일 목록에도 이 이름만 지웠다고 적음", "이 이름만 지움" in page.evaluate(f"fileOf({fi}).message"), page.evaluate(f"fileOf({fi}).message"))
    finally:
        shutil.rmtree(out, ignore_errors=True)


def unread_archive(page, app):
    """안의 파일을 하나도 읽지 못한 압축 (D-248): '이상 없음'이 아니라 '검사 못함'이고, 파일마다 까닭이 보인다."""
    d = tempfile.mkdtemp(prefix="pi_ui_zip_")
    try:
        doc = io.BytesIO()
        with zipfile.ZipFile(doc, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document><w:body>")
        with zipfile.ZipFile(os.path.join(d, "결산 자료.zip"), "w") as zf:
            for n in ("보고서.docx", "붙임.docx"):
                zf.writestr(n, doc.getvalue())
        page.evaluate("(p) => { S.targets = []; window._was = S.summary; return addTargets([p]); }", d)
        page.click("#btnRescan")
        wait_js(page, "S.summary && S.summary !== window._was && !S.scanning && S.files.length === 1", 60)
        page.click("#fileList .fitem >> nth=1")
        wait_js(page, "document.querySelector('.zipskip')", 10)
        text = page.inner_text(".zipskip")
        check("하나도 읽지 못한 압축은 '검사 못함'이고 파일마다 까닭이 보임", page.evaluate("S.files[0].status") == "cannot"
              and "2개" in text and "보고서.docx" in text and "붙임.docx" in text and text.count("손상") == 2, text.replace("\n", " / "))
        app.shot("8b_unread_archive")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def other_account(app):
    """다른 PC·다른 Windows 계정에서 옮겨 온 자료 (D-240): 지난 결과를 열 수 없다고 알리고, 맞춰 볼 수 없는 '항상 제외'를 표시한다."""
    app.kill()
    d = os.path.join(app.appdata, "PI-SCAN")
    kept = os.path.join(d, "last_result.json.gz")
    with open(kept, "wb") as fh:
        fh.write(b"PI-SCAN LOCKED 1\n" + (64).to_bytes(4, "little") + os.urandom(64))
    with open(os.path.join(d, "actions.json"), encoding="utf-8") as fh:
        a = json.load(fh)
    a["values"].append({"hash": "0" * 40, "type_id": "mobile", "masked": "010-****-0000", "reason": "합성", "at": "2026-01-01 00:00",
                        "user": "", "first_path": "", "dead": True})
    with open(os.path.join(d, "actions.json"), "w", encoding="utf-8") as fh:
        json.dump(a, fh, ensure_ascii=False)
    page = app.start()
    text = page.text_content("#lastText") or ""
    check("다른 계정에서 보관한 지난 결과는 열 수 없다고 알림", "열 수 없습니다" in text and "1개도 적용되지 않" in text
          and [page.is_visible("#" + b) for b in ("btnOpenLast", "btnResumeLast", "btnRestartLast", "btnForgetLast")] == [False, False, False, True], text)
    app.shot("9_other_account")
    page.evaluate("renderLastBox({exists: false, locked: true, no_lock: true, lost_rules: 0})")          # 이번 실행에서만 잠금을 쓸 수 없음 (D-250)
    text = page.text_content("#lastText") or ""
    check("이번 실행에서만 못 여는 것이면 다시 켜라고 알림", "다시 켜면 열립니다" in text and "보관하지 않습니다" in text and "새로 보관" not in text, text)
    app.shot("9_no_lock")
    page.click("#btnSettings")
    page.click("#setTabs [data-tab=except]")
    wait_js(page, "document.querySelector('#exValues').textContent.includes('010-****-0000')", 10)
    check("맞춰 볼 수 없는 값은 '적용 안 됨'으로 보임", (page.text_content("#exValues") or "").count("적용 안 됨") == 2)
    app.shot("9_other_account_rules")
    page.keyboard.press("Escape")
    page.click("#btnForgetLast")
    wait_js(page, "document.querySelector('#lastBox').hidden", 10)
    check("[지우기]로 열 수 없는 결과를 지움", not os.path.exists(kept))


def run(out, exe):
    from playwright.sync_api import sync_playwright
    os.makedirs(out, exist_ok=True)
    appdata = tempfile.mkdtemp(prefix="piscan_ui_")
    with sync_playwright() as pw:
        app = App(pw, exe, appdata, out)
        try:
            page = app.start()
            ver = page.text_content("#verText") or ""
            check("화면 열림", "PI-Scan" in ver, ver)
            check("시작 화면: 지난 결과 없음", page.eval_on_selector("#lastBox", "e => e.hidden"))

            # 1) 검사
            page.evaluate("(p) => addTargets([p])", SAMPLES)
            page.click("#btnStart")
            wait_js(page, "S.summary && !S.scanning", 600)
            s = page.evaluate("S.summary")
            check("검사 완료", s["state"] == "done", f"파일 {s['files_total']}개, 검출 파일 {s['files_detected']}개")
            check("검출 파일 10개 이상", s["files_detected"] >= 10, s["files_detected"])
            try:                                 # 검사가 끝난 직후 화면이 제목을 그리기 전에 읽던 경합 (0.5.43 게시 빌드 1회 실패)
                wait_js(page, "(document.getElementById('sTitle')||{}).textContent", 15)
            except TimeoutError:
                pass
            check("요약 제목", "개인정보 발견" in (page.text_content("#sTitle") or ""), page.text_content("#sTitle"))
            # 저장 버튼: [결과 저장 ▾](엑셀·CSV·JSON) 옆에 [요약 보고서 (PDF 한 장)] (사용자 요청 2026-12-01)
            page.click("#btnSave")
            fmts = page.evaluate("[...document.querySelectorAll('#menuSave [data-fmt]')].map(b => b.dataset.fmt).join(',')")
            check("결과 저장 메뉴(엑셀·CSV·JSON)", fmts == "xlsx,csv,json", fmts)
            page.keyboard.press("Escape")
            check("요약 보고서 버튼 보임", page.is_visible("#btnPdf"), page.text_content("#btnPdf"))
            # 결과 화면은 검사 대상 칸을 접고, [검사 대상 ▾]로 폄 (D-200)
            shut = not page.is_visible("#targetBar")
            page.click("#btnTargets")
            opened = page.is_visible("#targetBar")
            page.click("#btnTargets")
            check("검사 대상 칸 접힘·펴짐", shut and opened and not page.is_visible("#targetBar"))
            check("다시 검사 단추 보임(대상 칸을 접어도)", page.is_visible("#btnRescan"))
            ns = page.evaluate("[document.querySelectorAll('#pane .callout > ul > li').length, (document.querySelector('.nsmore')||{}).open === false]")
            check("다음에 할 일: 세 가지만 보이고 나머지는 접힘", ns[0] == 3 and ns[1], ns)
            hits = page.evaluate("(() => { const d = document.createElement('div'); d.innerHTML = scanHits(); const b = [...d.querySelectorAll('.hit')]; return [b.length, b[0] && b[0].querySelector('.riskpill').className] })()")
            check("검사 중 발견 파일: 위험도 높은 순 8개", hits[0] == 8 and "risk-a" in (hits[1] or ""), hits)
            # 요약 칸을 누르면 그 조건의 목록으로 (D-86): 고유식별정보 → 위험도 A 로 거른 전체 검출 목록
            page.click('#kpis [data-go="riskA"]')
            wait_js(page, "S.sel === 'all' && S.pane.risk === 'A'", 10)
            check("고유식별정보 칸 → 위험도 A 목록", page.evaluate("S.sel === 'all' && S.pane.risk === 'A'"))
            page.click('#kpis [data-kpi="detected"]')
            app.shot("1_result")

            # 2) 파일 상세 + 검출 값 보기(화면→Python 연결)
            fi = page.evaluate("S.files.find(f => f.name === '01_고객명부.csv').index")
            page.click(f'#fileList [data-sel="{fi}"]')
            page.wait_for_selector("#rows .tr", timeout=30000)
            check("파일 상세의 발견 위치", page.locator("#rows .tr").count() > 0, page.locator("#rows .tr").count())
            rv = page.evaluate(f"call('reveal_value', {fi}, 0)")
            check("검출 값 보기(파일에서 다시 읽기)", bool(rv.get("value")) and "error" not in rv,
                  "값 길이 %d" % len(rv.get("value") or ""))
            # 위험도 높은 항목(A·B)은 항목 이름을 색 알약으로 (사용자 요청 2026-12-01)
            check("A 항목 색 표시(주민등록번호 등)", page.locator("#rows .riskpill.risk-a").count() > 0,
                  page.locator("#rows .riskpill.risk-a").count())
            check("검토 결과 거름 상자", page.is_visible("#fReview"))
            app.shot("2_file")

            # 연속 검토·되돌리기·열 단위 (D-201)
            fp_ok = "(() => { const f = fileOf(%d); return [f.fp_count || 0, f.ok_count || 0]; })()" % fi
            page.click("#btnReview")
            wait_js(page, "S.rv && !document.querySelector('#rvBar').hidden", 10)
            for k in ("x", "o", "ArrowDown", "x"):
                page.keyboard.press(k)
            page.keyboard.press("Control+z")
            wait_js(page, "S.rv.hist.length === 2 && !S.rv.busy", 10)
            page.evaluate("S.rv.q")
            check("연속 검토: 글쇠로 고르고 다음 줄로, Ctrl+Z", page.evaluate("[S.rv.i, S.rv.marks.size]") == [3, 2]
                  and page.evaluate(fp_ok) == [0, 0], page.evaluate("[S.rv.i, S.rv.marks.size]"))
            app.shot("2a_review")
            page.keyboard.press("Escape")
            wait_js(page, f"!S.rv && {fp_ok}[0] > 0 && {fp_ok}[1] > 0", 30)
            check("[검토 마침] 뒤 건수 반영", True, page.evaluate(fp_ok))
            page.evaluate("undoReview()")
            page.evaluate("undoReview()")
            time.sleep(0.5)
            wait_js(page, f"{fp_ok}.join() === '0,0'", 30)
            check("검토 되돌리기", True)
            wait_js(page, "(S.pageRows || []).some(x => x.col && x.col_count > 1 && !x.fp)"
                    " && document.querySelectorAll('#rows [data-row]').length === S.pageRows.length", 10)
            page.evaluate("document.querySelectorAll('#rows [data-row]')[S.pageRows.findIndex(x => x.col && x.col_count > 1 && !x.fp)].click()")
            n = page.evaluate("S.pageRows.find(x => x.col && x.col_count > 1 && !x.fp).col_count")
            page.click("[data-more]:not([hidden]) [data-fp=file_col]")
            page.wait_for_selector("#actScrim:not([hidden])", timeout=10000)
            page.click("#actOk")
            wait_js(page, f"{fp_ok}[0] === {n}", 30)
            page.click("#btnUndo")
            wait_js(page, f"{fp_ok}[0] === 0", 30)
            check("이 열 모두 오탐·되돌리기", True, f"{n}건")

            # 끌다가 취소: 강조(검사 대상 칸)가 남지 않아야 함 (사용자 제보 2026-12-02, D-106). 끌기가 창 밖에서 끝나면
            # 끝 신호가 오지 않을 수 있어(CDP 의 dragCancel 도 아무 신호를 주지 않음), 끝 신호 없이 시작 신호만 낸 뒤
            # ① 마우스를 움직이면 바로 ② 그냥 두어도 잠시 뒤 사라지는지 실제 창(WebView2)에서 확인
            try:
                start = ("(() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.txt'));"
                         " document.body.dispatchEvent(new DragEvent('dragenter', {bubbles: true, dataTransfer: dt}));"
                         " document.body.dispatchEvent(new DragEvent('dragover', {bubbles: true, dataTransfer: dt})); })()")
                stuck = "document.body.classList.contains('filedrag') || !document.querySelector('#dropOverlay').hidden"
                page.evaluate(start)
                shown = page.evaluate("document.body.classList.contains('filedrag')")
                app.shot("2b_drag")
                page.mouse.move(40, 400)
                page.mouse.move(60, 420)
                time.sleep(0.2)
                after_move = page.evaluate(stuck)
                page.evaluate(start)
                time.sleep(1.5)
                after_wait = page.evaluate(stuck)
                check("끌기 중 검사 대상 칸 강조", shown)
                check("끌기가 끝 신호 없이 멈춰도 강조가 사라짐(마우스 이동·시간)", not after_move and not after_wait,
                      f"마우스 이동 뒤 남음={after_move}, 1.5초 뒤 남음={after_wait}")
            except Exception as e:
                check("끌기가 끝 신호 없이 멈춰도 강조가 사라짐(마우스 이동·시간)", False, f"{type(e).__name__}: {e}")

            # 3) 조치: 한 파일을 '예외(업무상 보관)'로
            ki = page.evaluate(f"S.files.find(f => f.name === '{KEEP_FILE}').index")
            page.check(f'#fileList [data-pick="{ki}"]')
            page.click("#btnSelAct")
            page.click('#selActMenu [data-act="keep"]')
            page.wait_for_selector("#actScrim:not([hidden])", timeout=10000)
            page.click("#actCancel")
            # 확인 창에서 대상 전체를 보고 그 자리에서 빼기 (D-203) — 두 파일을 골라 하나를 빼면 하나만 조치
            other = page.evaluate(f"S.files.find(f => f.status === 'detected' && f.index !== {ki}).index")
            page.evaluate(f"confirmAction('keep', [{ki}, {other}])")
            page.wait_for_selector("#actScrim:not([hidden])", timeout=10000)
            page.uncheck(f'[data-tg="{other}"]')
            check("조치 확인 창: 대상 목록에서 빼기", "(1개)" in (page.text_content("#actOk") or ""), page.text_content("#tgCount"))
            app.shot("3a_targets")
            page.fill("#actReason", "화면 자동 시험")
            page.click("#actOk")
            wait_js(page, f"S.files.some(f => f.name === '{KEEP_FILE}' && f.status === 'excepted')", 60)
            check("조치(예외) 반영", True, KEEP_FILE)
            check("뺀 파일은 조치하지 않음", page.evaluate(f"fileOf({other}).status") == "detected")
            app.shot("3_action")

            # 3-1) 암호화 보관 창: 비밀번호 보기·한글 입력 막기·Caps Lock, '의심'만 있는 파일 빼기 (D-212) — 실제로 조치하지는 않음
            # 시험 자료에는 '의심'만 나온 파일이 없어 화면 쪽 상태만 잠깐 바꿔 봄 (아래에서 목록을 다시 받아 되돌림)
            page.evaluate("S.files.filter(f => f.status === 'detected').slice(0, 3).forEach(f => (f.status = 'need_check'))")
            page.evaluate("confirmAction('encrypt', S.files.filter(HAS_PII).map(f => f.index))")
            page.wait_for_selector("#encPw", timeout=10000)
            types = "[document.querySelector('#encPw').type, document.querySelector('#encPw2').type].join()"
            seen = [page.evaluate(types)]
            for _ in range(2):
                page.click("#encShow")
                seen.append(page.evaluate(types))
            page.fill("#encPw", "비밀번호1234")
            page.fill("#encPw2", "비밀번호1234")
            hangul = page.is_disabled("#actOk")
            page.fill("#encPw", "Synthetic-1234")
            page.fill("#encPw2", "Synthetic-1234")
            good = page.is_disabled("#actOk")
            caps = page.evaluate("""() => { const hid = () => document.querySelector('#encCaps').hidden, r = [hid()];
                const e = document.querySelector('#encPw2').nextElementSibling; if (!e || e.id !== 'encCaps') return ['자리'];     // 비밀번호 칸 바로 아래 — 작은 창에서도 보이게
                for (const on of [true, false]) { document.querySelector('#encPw').dispatchEvent(new KeyboardEvent('keydown', {key: 'a', modifierCapsLock: on, bubbles: true})); r.push(hid()); }
                return r; }""")
            check("암호화 창: 비밀번호 보기·한글 막기·Caps Lock 알림",
                  seen == ["password,password", "text,text", "password,password"] and hangul and not good and caps == [True, False, True],
                  f"{seen} 한글 막힘={hangul} 정상 막힘={good} {caps}")
            weak = page.evaluate("S.files.filter(ONLY_SUSPECT).length")
            total = page.evaluate("S.files.filter(HAS_PII).length")
            on = "document.querySelector('#tgCount').textContent"
            before = page.evaluate(on)
            page.check("#actNoWeak")
            after = page.evaluate(on)
            page.click("#tgAll")
            check("조치 창: '의심'만 있는 파일 한 번에 빼기",
                  weak == 3 and f" {total}개" in before and f" {total - weak}개" in after and not page.is_checked("#actNoWeak"), f"{before} → {after}")
            page.check("#actNoWeak")
            wipe = page.text_content("#encWipe") or ""
            low = page.evaluate("(() => { const m = document.querySelector('#actScrim .modal'); m.scrollTop = 0; return document.querySelector('#encWipe').getBoundingClientRect().bottom < document.querySelector('#actOk').getBoundingClientRect().top; })()")
            check("암호화 창: 원본을 지울 때의 SSD 안내가 굴리지 않아도 보임", low and "원본을 덮어써 지워도" in wipe and "SSD" in wipe, wipe[:80])
            app.shot("3b_encrypt")
            page.click("#actCancel")
            page.evaluate("refreshFiles(true)")

            # 4) 닫기 확인 (Windows 실제 창)
            if exe:
                page.evaluate("(p) => { S.targets = []; return addTargets([p]); }", os.environ.get("SystemRoot", r"C:\Windows"))
                page.click("#btnRescan")   # 결과 화면에서는 [다시 검사]
                wait_js(page, "S.scanning", 30)
                time.sleep(1.5)
                mains = [h for h, t in _win_windows(app.proc.pid) if "PI-Scan" in t]
                check("프로그램 창 찾음", mains, [t for _, t in _win_windows(app.proc.pid)])
                _post(mains[0], WM_CLOSE)
                dlg = []
                t0 = time.time()
                while not dlg and time.time() - t0 < 15:
                    time.sleep(0.5)
                    dlg = [(h, t) for h, t in _win_windows(app.proc.pid) if "닫기" in t]
                check("검사 중 닫으면 확인 창", dlg, [t for _, t in _win_windows(app.proc.pid)] + (_child_texts(dlg[0][0]) if dlg else []))
                if dlg:
                    _post(dlg[0][0], WM_COMMAND, IDCANCEL)
                    time.sleep(2)
                    left = [t for _, t in _win_windows(app.proc.pid) if "닫기" in t]
                    check("확인 창에서 [취소]하면 창 유지", app.proc.poll() is None and not left,
                          f"남은 확인 창 {left}" if left else "")
                page.click("#btnStop")
                wait_js(page, "!S.scanning", 300)
                # 중지한 결과로 바뀌었으므로 다시 시료를 검사해 둔다(바뀌지 않은 파일은 지난 결과 다시 쓰기)
                page.evaluate("(p) => { S.targets = []; return addTargets([p]); }", SAMPLES)
                page.evaluate("window._oldSummary = S.summary")
                page.click("#btnRescan")   # 결과 화면에서는 [다시 검사]
                # 새 검사의 결과가 나올 때까지 (전에는 누른 직후 화면에 남은 '이전 결과'를 보고 끝났다고 판단해,
                # 실제로는 돌고 있는 검사 중에 닫아 '검사가 진행 중입니다'가 떴음 — 0.5.23~0.5.25 21/22)
                wait_js(page, "S.summary && S.summary !== window._oldSummary && !S.scanning", 600)
                mains = [h for h, t in _win_windows(app.proc.pid) if "PI-Scan" in t]
                _post(mains[0], WM_CLOSE)
                try:
                    app.proc.wait(30)
                except subprocess.TimeoutExpired:
                    pass
                why = ""
                if app.proc.poll() is None:
                    wins = _win_windows(app.proc.pid)
                    why = [t for _, t in wins] + [x for h, t in wins if "닫기" in t for x in _child_texts(h)]
                    try:
                        import shutil as _sh
                        _sh.copytree(os.path.join(app.appdata, "PI-SCAN", "logs"), os.path.join(out, "app_logs_close"),
                                     dirs_exist_ok=True)
                    except Exception:
                        pass
                check("검사가 끝난 뒤에는 묻지 않고 닫힘", app.proc.poll() is not None, why)
            app.kill()

            # 5) 다시 켜서 지난 결과 열기
            page = app.start()
            check("다시 켜면 [지난 결과 열기] 보임", not page.eval_on_selector("#lastBox", "e => e.hidden"),
                  page.text_content("#lastText"))
            app.shot("4_start_again")
            page.click("#btnOpenLast")
            wait_js(page, "S.view === 'result' && S.files.length > 0", 60)
            st = page.evaluate(f"(S.files.find(f => f.name === '{KEEP_FILE}') || {{}}).status")
            check("지난 결과에 조치가 남아 있음", st == "excepted", st)
            check("지난 결과 표시", "보관해 둔 지난 결과" in (page.text_content("#sEyebrow") or ""),
                  page.text_content("#sEyebrow"))
            app.shot("5_reopened")

            # 6) 0.5.27 새 화면 기능 (2차 심층 QA ⑧, D-123): 파일 130개 넘게·검출 250건 넘게의 합성 폴더로
            many_files(page, app)
            unread_archive(page, app)
            other_account(app)
        except Exception as e:
            check("시험 진행", False, f"{type(e).__name__}: {e}")
            app.shot("error")
        finally:
            app.kill()
            shutil.rmtree(appdata, ignore_errors=True)
    ok = all(r[1] for r in RESULTS)
    lines = ["# 화면 자동 시험 결과", "", f"- 방식: {'빌드한 프로그램(WebView2 창)' if exe else '개발용 브라우저 모드'}",
             f"- 결과: {'통과' if ok else '실패'} ({sum(r[1] for r in RESULTS)}/{len(RESULTS)})", "",
             "| 확인 | 결과 | 내용 |", "|---|---|---|"]
    lines += [f"| {n} | {'통과' if k else '**실패**'} | {d.replace('|', '/')[:200]} |" for n, k, d in RESULTS]
    with open(os.path.join(out, "ui_test.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(out, "ui_test.json"), "w", encoding="utf-8") as fh:
        json.dump({"ok": ok, "results": RESULTS}, fh, ensure_ascii=False, indent=1)
    return 0 if ok else 1


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        sys.exit(2)
    exe = a[a.index("--exe") + 1] if "--exe" in a else ""
    sys.exit(run(a[0], os.path.abspath(exe) if exe else ""))
