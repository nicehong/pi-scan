"""PI-SCAN 진입점: pywebview 창 + 화면(JS) 연결 (설계서 5.4).

    python app.py              # 데스크톱 창 (pywebview, Windows 는 WebView2)
    python app.py --browser    # 개발·화면 시험용: 127.0.0.1 전용 로컬 서버 (DECISIONS D-08)
"""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()   # PyInstaller + 프로세스 풀 (설계서 11장)

import json  # noqa: E402
import os  # noqa: E402
import platform  # noqa: E402
import secrets  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

from pii import APP_NAME, APP_TITLE, VERSION  # noqa: E402
from pii import settings as cfg  # noqa: E402
from pii.applog import setup_logging  # noqa: E402
from pii.detectors import catalog  # noqa: E402
from pii.exporter import export as do_export  # noqa: E402
from pii.extractors import SUPPORTED_EXT  # noqa: E402
from pii.legal_basis import (CATEGORIES, DISCLAIMER, GUIDANCE, LAW_BASE_DATE, LAW_TABLE,  # noqa: E402
                             LAW_VERSIONS, TYPE_BASIS)
from pii.scanner import Scanner  # noqa: E402

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

UI_DIR = os.path.join(cfg.resource_dir(), "ui")


def _dialog_type(kind: str):
    """pywebview 6.x: FileDialog.OPEN/FOLDER/SAVE (5.x 이하 상수와도 호환)."""
    import webview
    fd = getattr(webview, "FileDialog", None)
    if fd is not None:
        return {"open": fd.OPEN, "folder": fd.FOLDER, "save": fd.SAVE}[kind]
    return {"open": webview.OPEN_DIALOG, "folder": webview.FOLDER_DIALOG, "save": webview.SAVE_DIALOG}[kind]
EXPORT_TYPES = {"xlsx": "엑셀 파일 (*.xlsx)", "csv": "CSV 파일 (*.csv)", "json": "JSON 파일 (*.json)"}


class Api:
    """화면에서 부르는 함수 (pywebview js_api). 밑줄로 시작하는 이름은 화면에 노출되지 않는다."""

    def __init__(self, mode: str):
        self._mode = mode
        self._scanner = Scanner()
        self._window = None
        self._events: list = []          # 브라우저 모드용 콜백 대기열
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- 정보·설정
    def init(self):
        return {
            "app": APP_NAME, "title": APP_TITLE, "version": VERSION, "mode": self._mode, "os": platform.system(),
            "catalog": catalog(), "categories": CATEGORIES, "law_table": LAW_TABLE, "type_basis": TYPE_BASIS,
            "law_base_date": LAW_BASE_DATE, "law_versions": LAW_VERSIONS, "guidance": GUIDANCE,
            "disclaimer": DISCLAIMER, "settings": cfg.load(), "defaults": cfg.defaults(),
            "extensions": sorted(SUPPORTED_EXT), "cpu": os.cpu_count() or 2,
            "ocr_ready": self._ocr_ready(), "licenses": self._licenses(),
        }

    def _ocr_ready(self):
        from pii.extractors.binary import tesseract_cmd
        try:
            tesseract_cmd(cfg.load())
            return True
        except Exception:
            return False

    def _licenses(self):
        d = os.path.join(cfg.app_dir(), "licenses")
        if not os.path.isdir(d):
            d = os.path.join(cfg.resource_dir(), "licenses")
        try:
            with open(os.path.join(d, "THIRD_PARTY_NOTICES.md"), encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""

    def get_settings(self):
        return cfg.load()

    def save_settings(self, s):
        return cfg.save(s)

    # ---------------------------------------------------------------- 대화상자
    def pick_files(self):
        if self._window is not None:
            types = ("검사할 수 있는 파일 (" + ";".join("*" + e for e in sorted(SUPPORTED_EXT)) + ")", "모든 파일 (*.*)")
            r = self._window.create_file_dialog(_dialog_type("open"), allow_multiple=True, file_types=types)
            return list(r or [])
        return self._tk("files")

    def pick_folder(self):
        if self._window is not None:
            r = self._window.create_file_dialog(_dialog_type("folder"))
            return list(r or [])
        return self._tk("folder")

    def _tk(self, kind, name="", ext="xlsx"):
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            try:
                if kind == "files":
                    return list(filedialog.askopenfilenames(parent=root))
                if kind == "folder":
                    d = filedialog.askdirectory(parent=root)
                    return [d] if d else []
                return filedialog.asksaveasfilename(parent=root, initialfile=name, defaultextension="." + ext) or None
            finally:
                root.destroy()
        except Exception:
            if kind == "save":
                d = os.path.join(os.path.expanduser("~"), "Downloads")
                os.makedirs(d, exist_ok=True)
                return os.path.join(d, name)
            return {"error": "이 환경에서는 선택 창을 열 수 없습니다. 끌어다 놓기를 이용하세요."}

    # ---------------------------------------------------------------- 검사
    def start_scan(self, paths, options=None):
        paths = [p for p in (paths or []) if p]
        if not paths:
            return {"error": "검사할 파일이나 폴더를 골라 주세요."}
        missing = [p for p in paths if not os.path.exists(p)]
        if missing:
            return {"error": "찾을 수 없는 경로가 있습니다: " + ", ".join(os.path.basename(m) for m in missing[:3])}
        if self._scanner.running:
            return {"error": "이미 검사가 진행 중입니다."}
        s = cfg.normalize(options or cfg.load())
        self._events.clear()
        self._scanner.start(paths, s, self._on_progress, self._on_done, self._on_error)
        return {"ok": True}

    def cancel_scan(self):
        self._scanner.cancel()
        return {"ok": True}

    def get_progress(self):
        return self._scanner.progress()

    def get_summary(self):
        return self._scanner.summary()

    def get_files(self):
        return self._scanner.file_rows()

    def get_top_findings(self, n=20):
        return self._scanner.top_findings(int(n))

    def get_findings(self, file_index=None, type_id="", grade="", offset=0, limit=60, text=""):
        return self._scanner.get_findings(file_index, type_id or "", grade or "", int(offset or 0),
                                          int(limit or 60), text or "")

    def poll_events(self):
        """브라우저 모드: 쌓인 콜백을 꺼내 간다 (데스크톱 모드는 evaluate_js 로 바로 부름)."""
        with self._lock:
            ev, self._events = self._events, []
        return ev

    def _emit(self, name, payload):
        if self._window is not None:
            try:
                self._window.evaluate_js(f"App.{name}({json.dumps(payload, ensure_ascii=False)})")
            except Exception:
                pass
        else:
            with self._lock:
                if name == "onProgress":
                    self._events = [e for e in self._events if e[0] != "onProgress"]
                self._events.append([name, payload])

    def _on_progress(self, p):
        self._emit("onProgress", p)

    def _on_done(self, s):
        self._emit("onDone", s)

    def _on_error(self, e):
        self._emit("onError", e)

    # ---------------------------------------------------------------- 결과 활용
    def export(self, fmt="xlsx"):
        if fmt not in EXPORT_TYPES:
            return {"error": "지원하지 않는 형식입니다."}
        if not self._scanner.files:
            return {"error": "저장할 검사 결과가 없습니다."}
        name = time.strftime(f"PI-SCAN_검사결과_%Y%m%d_%H%M.{fmt}")
        if self._window is not None:
            r = self._window.create_file_dialog(_dialog_type("save"), save_filename=name, file_types=(EXPORT_TYPES[fmt],))
            path = (r[0] if isinstance(r, (list, tuple)) and r else r) or None
        else:
            path = self._tk("save", name, fmt)
        if not path or isinstance(path, dict):
            return {"cancelled": True}
        try:
            out = do_export(self._scanner, path, fmt)
        except OSError as e:
            return {"error": f"저장하지 못했습니다 ({e.strerror or e})"}
        return {"ok": True, "path": out}

    def _known(self, path):
        return any(f["path"] == path for f in self._scanner.files)

    def open_file(self, path):
        if not self._known(path) or not os.path.exists(path):
            return {"error": "파일을 찾을 수 없습니다."}
        return self._launch(path, select=False)

    def open_folder(self, path):
        if not self._known(path) or not os.path.exists(path):
            return {"error": "파일을 찾을 수 없습니다."}
        return self._launch(path, select=True)

    def _launch(self, path, select):
        try:
            if os.name == "nt":
                if select:
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
                else:
                    os.startfile(path)  # noqa: S606 — 사용자가 고른 검사 대상 파일만 연다
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path] if select else ["open", path])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(path) if select else path])
        except OSError as e:
            return {"error": str(e)}
        return {"ok": True}


# ==================================================================== 데스크톱 모드
def run_desktop() -> bool:
    try:
        import webview
    except ImportError:
        return False
    api = Api("desktop")
    win = webview.create_window(APP_TITLE, os.path.join(UI_DIR, "index.html"), js_api=api, width=1360, height=880,
                                min_size=(1080, 700), background_color="#0B1622", text_select=True)
    api._window = win

    def on_start(w):
        try:
            from webview.dom import DOMEventHandler

            def on_drop(e):
                files = (e.get("dataTransfer") or {}).get("files") or []
                paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
                if paths:
                    w.evaluate_js(f"App.onDropPaths({json.dumps(paths, ensure_ascii=False)})")

            noop = lambda e: None  # noqa: E731
            w.dom.document.events.dragenter += DOMEventHandler(noop, True, True)
            w.dom.document.events.dragover += DOMEventHandler(noop, True, True, debounce=500)
            w.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception:
            pass

    webview.start(on_start, win, private_mode=True)
    return True


# ==================================================================== 개발용 브라우저 모드 (D-08)
def run_browser(port=0, open_browser=True):
    import webbrowser
    api = Api("browser")
    token = secrets.token_urlsafe(16)
    files = {"/": "index.html", "/index.html": "index.html", "/style.css": "style.css", "/app.js": "app.js",
             "/icon.svg": "icon.svg"}
    ctypes = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
              ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; "
                             "style-src 'self' 'unsafe-inline'; connect-src 'self'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self):
            return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

        def do_GET(self):
            u = urlparse(self.path)
            if not self._host_ok() or u.path not in files:
                return self._send(404, b"{}")
            if u.path in ("/", "/index.html") and parse_qs(u.query).get("t", [""])[0] != token:
                return self._send(403, "다시 실행해 주세요.".encode(), "text/plain; charset=utf-8")
            name = files[u.path]
            with open(os.path.join(UI_DIR, name), "rb") as fh:
                self._send(200, fh.read(), ctypes[os.path.splitext(name)[1]])

        def do_POST(self):
            u = urlparse(self.path)
            name = u.path.rsplit("/", 1)[-1]
            if not self._host_ok() or self.headers.get("X-Token") != token:
                return self._send(403, b'{"error":"forbidden"}')
            fn = getattr(api, name, None)
            if not u.path.startswith("/api/") or name.startswith("_") or not callable(fn):
                return self._send(404, b'{"error":"not found"}')
            n = int(self.headers.get("Content-Length") or 0)
            args = json.loads(self.rfile.read(n) or b"[]") if n else []
            try:
                res = fn(*args)
            except Exception as e:
                res = {"error": f"{type(e).__name__}"}
            self._send(200, json.dumps(res, ensure_ascii=False).encode())

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{srv.server_address[1]}/?t={token}"
    if sys.stdout:
        print(f"{APP_NAME} 개발용 브라우저 모드: {url}", flush=True)
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def selftest(paths, out):
    """빌드 점검용: 화면 없이 검사해 요약을 JSON 으로 저장 (build.bat 이 묶음 OCR 동작을 확인)."""
    sc = Scanner()
    sc.start(paths, cfg.load())
    sc.wait()
    data = {"summary": sc.summary(), "files": [{k: f[k] for k in ("name", "status", "message", "counts")} for f in sc.files]}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def main():
    setup_logging()
    args = sys.argv[1:]
    if "--selftest" in args:
        i = args.index("--selftest")
        return selftest(args[i + 2:], args[i + 1])
    if "--browser" in args or not run_desktop():
        port = int(args[args.index("--port") + 1]) if "--port" in args else 0
        run_browser(port, "--no-open" not in args)


if __name__ == "__main__":
    main()
