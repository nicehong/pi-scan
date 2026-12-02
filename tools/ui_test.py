"""화면 자동 시험 (D-63) — 검사 → 결과 → 조치 → 닫기 확인 → 다시 켜서 [지난 결과 열기].

    python tools/ui_test.py 출력폴더 --exe dist\\PI-SCAN\\PI-SCAN.exe   # Windows: 빌드한 프로그램의 실제 WebView2 창
    python tools/ui_test.py 출력폴더                                  # 어디서나: 개발용 브라우저 모드(Chromium)

Windows 에서는 WebView2 원격 디버깅 포트(PISCAN_UI_TEST_PORT → pywebview REMOTE_DEBUGGING_PORT)로 실제 창에 붙으므로
화면과 Python 사이의 연결(js_api)까지 시험한다. 닫기 확인 창은 Windows 창 메시지(WM_CLOSE)로 확인한다.
합성 시료(tests/samples)만 쓰고, 설정·결과는 임시 APPDATA 에 둔다. 결과: 출력폴더/ui_test.md, *.png
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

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
            self.page = self.browser.new_page(viewport={"width": 1360, "height": 880})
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
            check("요약 제목", "개인정보 발견" in (page.text_content("#sTitle") or ""), page.text_content("#sTitle"))
            # 저장 버튼: [결과 저장 ▾](엑셀·CSV·JSON) 옆에 [요약 보고서 (PDF 한 장)] (사용자 요청 2026-12-01)
            page.click("#btnSave")
            fmts = page.evaluate("[...document.querySelectorAll('#menuSave [data-fmt]')].map(b => b.dataset.fmt).join(',')")
            check("결과 저장 메뉴(엑셀·CSV·JSON)", fmts == "xlsx,csv,json", fmts)
            page.keyboard.press("Escape")
            check("요약 보고서 버튼 보임", page.is_visible("#btnPdf"), page.text_content("#btnPdf"))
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
            page.fill("#actReason", "화면 자동 시험")
            page.click("#actOk")
            wait_js(page, f"S.files.some(f => f.name === '{KEEP_FILE}' && f.status === 'excepted')", 60)
            check("조치(예외) 반영", True, KEEP_FILE)
            app.shot("3_action")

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
