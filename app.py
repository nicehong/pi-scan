"""PI-Scan 진입점: pywebview 창 + 화면(JS) 연결 (설계서 5.4).

    python app.py              # 데스크톱 창 (pywebview, Windows는 WebView2)
    python app.py --browser    # 개발·화면 시험용: 127.0.0.1 전용 로컬 서버 (DECISIONS D-08)
"""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()   # PyInstaller + 프로세스 풀 (설계서 11장)

import json  # noqa: E402
import os  # noqa: E402
import platform  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

from pii import APP_NAME, APP_TITLE, VERSION  # noqa: E402
from pii import session_store, winlock  # noqa: E402
from pii.compact import jsonable  # noqa: E402
from pii import settings as cfg  # noqa: E402
from pii.applog import setup_logging  # noqa: E402
from pii.detectors import catalog  # noqa: E402
from pii.exporter import export as do_export  # noqa: E402
from pii.extractors import FILE_GROUPS, SUPPORTED_EXT  # noqa: E402
from pii.legal_basis import (CATEGORIES, DISCLAIMER, GUIDANCE, LAW_BASE_DATE, LAW_TABLE,  # noqa: E402
                             LAW_VERSIONS, TYPE_BASIS)
from pii.scanner import Scanner  # noqa: E402
from pii import update as upd  # noqa: E402
from pii import startwatch  # noqa: E402
from pii import actions as _actions  # noqa: E402
from pii.tidy import Tidy  # noqa: E402
import logging  # noqa: E402

log = logging.getLogger("pi-scan")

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
EXPORT_TYPES = {"xlsx": "엑셀 파일 (*.xlsx)", "csv": "CSV 파일 (*.csv)", "json": "JSON 파일 (*.json)",
                "pdf": "PDF 파일 (*.pdf)"}


_DRIVE_KINDS = {2: "이동식 디스크", 3: "로컬 디스크", 4: "네트워크 드라이브", 5: "CD/DVD", 6: "RAM 디스크"}


def _win_drive_info(letter: str) -> dict:
    """Windows 드라이브 하나의 종류·이름·용량. 대답하지 않는 드라이브에서는 오래 멈출 수 있어 따로 스레드에서 부른다."""
    import ctypes
    import shutil
    k32 = ctypes.windll.kernel32
    root = f"{letter}:\\"
    dtype = k32.GetDriveTypeW(root)
    label = ctypes.create_unicode_buffer(261)
    ready = bool(k32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0))
    size = ""
    if ready:
        try:
            u = shutil.disk_usage(root)
            size = f"{u.used / 1024 ** 3:,.0f} / {u.total / 1024 ** 3:,.0f}GB 사용"
        except OSError:
            pass
    return {"label": label.value, "kind": _DRIVE_KINDS.get(dtype, "드라이브"), "ready": ready, "size": size}


def probe_drives(letters, info, timeout: float) -> list[dict]:
    """드라이브마다 info(글자)를 따로 스레드에서 부르고, 전체 timeout 안에 대답한 것만 기다린다 (D-169).
    대답하지 않은 드라이브는 '응답 없음'(고를 수 없음)으로 넣고, 그 스레드는 데몬이라 프로그램 종료를 막지 않는다."""
    res: dict = {}

    def one(letter):
        try:
            res[letter] = info(letter)
        except Exception:
            res[letter] = {"label": "", "kind": "드라이브", "ready": False, "size": ""}

    threads = [threading.Thread(target=one, args=(c,), daemon=True, name=f"pi-scan-drive-{c}") for c in letters]
    for t in threads:
        t.start()
    deadline = time.monotonic() + timeout
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    sysd = os.environ.get("SystemDrive", "C:")[:1].upper()
    out = []
    for c in letters:
        d = res.get(c)
        if d is None:
            log.warning("드라이브 %s: %.0f초 안에 대답하지 않아 '응답 없음'으로 표시", c, timeout)
            d = {"label": "", "kind": "응답 없음", "ready": False, "size": ""}
        out.append({"path": f"{c}:\\", "name": f"{c}:", "system": c == sysd, **d})
    return out


def _cleanup_temp():
    """켤 때: 강제 종료 등으로 남은 임시 폴더(압축·첨부에서 꺼낸 원본)를 덮어써 지운다 (D-103). 수만 기록."""
    try:
        from pii.tempfiles import cleanup_orphans
        n = cleanup_orphans()
        if n:
            log.info("temp cleanup: removed %d leftover folder(s)", n)
    except Exception:
        log.warning("temp cleanup failed", exc_info=True)
    try:
        n = _actions.finish_wipes()              # 지우는 도중에 꺼져 남은 파일을 마저 지운다 (D-262)
        if n:
            log.info("finished %d interrupted wipe(s)", n)
    except Exception:
        log.warning("finishing wipes failed", exc_info=True)


SHOW_SECS = 15                   # 원래 값을 화면에 보이는 시간(초). 규칙은 프로그램 쪽에 둔다 (D-237)
KNOWN_FOLDERS = (("다운로드", "Downloads", "374DE290-123F-4565-9164-39C4925E467B"), ("바탕 화면", "Desktop", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
                 ("문서", "Documents", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"))


def _win_known_folder(guid: str) -> str:
    """Windows 가 알려 주는 폴더의 실제 위치 — OneDrive 나 다른 드라이브로 옮겨 쓰는 PC가 많다. 알 수 없으면 빈 글자."""
    import ctypes
    import uuid
    from ctypes import wintypes
    fn, free = ctypes.windll.shell32.SHGetKnownFolderPath, ctypes.windll.ole32.CoTaskMemFree
    fn.argtypes = [ctypes.c_char_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    free.argtypes, free.restype = [ctypes.c_void_p], None
    p = ctypes.c_void_p()
    try:
        return ctypes.wstring_at(p) if fn(uuid.UUID(guid).bytes_le, 0, None, ctypes.byref(p)) == 0 else ""
    finally:
        free(p)


class Api:
    """화면에서 부르는 함수 (pywebview js_api). 밑줄로 시작하는 이름은 화면에 노출되지 않는다."""

    def __init__(self, mode: str):
        self._mode = mode
        self._scanner = Scanner()
        self._tidy = Tidy(self._scanner, self._persist)      # 목록·답·정하기·실행 (0.6.0 화면, D-258)
        self._undo: list = []                    # 되돌릴 검토 판단 (이번 실행 동안만, D-201)
        self._review_lock = threading.Lock()     # 검토 판단 하나를 '전 상태 보기 → 적기 → 바뀐 것 기록'까지 끊기지 않게 (D-204)
        self._acting = False                     # 조치하는 중 (D-204)
        self._review_dirty: set = set()          # 연속 검토로 저장했지만 아직 결과에 반영하지 않은 파일
        self._window = None
        self._events: list = []          # 브라우저 모드용 콜백 대기열
        self._lock = threading.Lock()
        self._enc = None                 # 암호화 보관 작업 상태 (BACKLOG B-02)
        self._unsaved = False            # 보관·엑셀 저장 어느 쪽으로도 남기지 않은 결과가 있음 (닫기 확인, D-59)
        self._save_lock = threading.Lock()   # 지난 결과 보관은 뒤에서, 연달은 요청은 한 번으로 묶음
        self._save_pending = False
        self._save_thread = None
        self._update_url = upd.LATEST_URL     # 새 버전 알림이 읽는 주소 (시험에서만 바꿈, D-99)
        import queue
        self._ui_queue = queue.Queue()
        threading.Thread(target=self._ui_loop, daemon=True, name="pi-scan-ui").start()
        self._store_lock = threading.Lock()   # 보관 파일 쓰기는 한 번에 하나 (검사 중 자동 보관과 끝난 뒤 보관이 겹치지 않게, D-108)
        self._autosave_now = threading.Event()
        self.AUTOSAVE_EVERY = 30.0
        threading.Thread(target=_cleanup_temp, daemon=True, name="pi-scan-tmpclean").start()

    # ---------------------------------------------------------------- 정보·설정
    def init(self):
        if not getattr(self, "_init_logged", False):
            self._init_logged = True
            startwatch.mark("화면이 시작 정보를 요청함")
            t = threading.Timer(1.0, self._lock_old_data)          # 화면이 지난 결과의 머리를 읽은 뒤에
            t.daemon = True
            t.start()
        return {
            "app": APP_NAME, "title": APP_TITLE, "version": VERSION, "mode": self._mode, "os": platform.system(),
            "catalog": catalog(), "categories": CATEGORIES, "law_table": LAW_TABLE, "type_basis": TYPE_BASIS,
            "law_base_date": LAW_BASE_DATE, "law_versions": LAW_VERSIONS, "guidance": GUIDANCE,
            "disclaimer": DISCLAIMER, "settings": cfg.load(), "defaults": cfg.defaults(),
            "extensions": sorted(SUPPORTED_EXT), "cpu": os.cpu_count() or 2,
            "file_groups": [{"id": g, "name": n, "exts": e, "note": t} for g, n, e, t in FILE_GROUPS],
            "ocr_ready": self._ocr_ready(), "licenses": self._licenses(),
            "last_result": self.last_result_info(),
            "data_locked": winlock.available(),             # 지난 결과와 비밀키를 Windows 계정으로 잠그는가 (D-240)
            "encrypt": _actions.encrypt_enabled(),          # 암호화 보관 메뉴 (D-177, 기본 켜짐 — 기관이 끌 수 있음)
            "pw_rule": _actions.PW_RULE,
        }

    def ping(self):
        """브라우저 화면이 열려 있음을 알림 (D-172 — 탭을 닫으면 프로그램이 저절로 끝나게)."""
        return True

    def client_error(self, msg):
        """화면 스크립트 오류를 로그에 (D-170). 글자 수만 제한 — 화면 오류 문구에는 파일 내용이 들어가지 않는다."""
        log.error("화면 스크립트 오류: %s", str(msg)[:500])
        return True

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
        out = cfg.save(s)
        if not out.get("keep_last_result", True):
            self._flush_save()
            session_store.delete()       # 보관을 끄면 이미 보관한 결과도 지운다 (D-59)
        return out

    # ---------------------------------------------------------------- 지난 결과 보관 (D-59)
    def _persist(self, from_scan=False):
        """지금 결과를 보관한다(설정에서 켠 경우). 검사·조치·오탐 처리·암호화 보관 뒤에 부른다.
        from_scan: 검사 스레드가 끝나며 부름(아직 스레드가 살아 있어 running이 참)."""
        if (self._scanner.running and not from_scan) or (not self._scanner.files and self._scanner.state == "idle"):
            return
        if not cfg.load().get("keep_last_result", True):
            return
        with self._save_lock:
            self._save_pending = True
            if self._save_thread and self._save_thread.is_alive():
                return                      # 저장 중이면 끝난 뒤 최신 상태로 한 번 더
            self._save_thread = threading.Thread(target=self._save_loop, daemon=True, name="pi-scan-keep")
            self._save_thread.start()

    def _save_loop(self):
        while True:
            with self._save_lock:
                if not self._save_pending:
                    return
                self._save_pending = False
            with self._store_lock:
                ok = session_store.save(self._scanner.snapshot())
            if ok:
                self._unsaved = False

    def _flush_save(self, timeout=30.0):
        """보관이 끝날 때까지 기다린다(창을 닫을 때·시험)."""
        t = self._save_thread
        if t and t.is_alive():
            t.join(timeout)

    def _lock_old_data(self):
        """예전 판(0.5.49까지)이 잠그지 않고 둔 비밀키와 지난 결과를 Windows 계정으로 잠그고(D-240), 답 기록의 파일 지문을 비밀키를
        거친 것으로 바꾼다(D-250)."""
        try:
            session_store.drop_leftovers()
            _actions.current()
            if winlock.available():
                with self._store_lock:
                    if session_store.lock_old():
                        log.info("예전 지난 결과를 Windows 계정으로 잠금")
        except Exception:
            log.warning("data lock failed", exc_info=True)

    def last_result_info(self):
        if not cfg.load().get("keep_last_result", True):
            return {"exists": False}
        info = session_store.info()
        if info.get("locked"):
            info["lost_rules"] = _actions.lost_rules()      # 같은 까닭으로 적용되지 않는 답의 수
        return info

    def open_last_result(self):
        if self._scanner.running:
            return {"error": "검사 중에는 지난 결과를 열 수 없습니다."}
        if self._enc_running():
            return {"error": "암호화 보관이 끝난 뒤 열 수 있습니다."}
        if self._acting or self._tidy.running:
            return {"error": "조치가 끝난 뒤 열 수 있습니다."}
        self._flush_save()
        with self._store_lock:
            data = session_store.load(compact=True)
        if not data:
            return {"error": "보관해 둔 지난 결과가 없습니다."}
        self._scanner.restore(data)
        self._tidy.reset()
        self._unsaved = False
        return {"ok": True, "summary": self._scanner.summary()}

    def forget_last_result(self):
        """보관해 둔 결과와 지금 열려 있는 결과를 지운다. 검사한 파일과 답 기록(actions.json)은 그대로 둔다."""
        if self._scanner.running or self._acting or self._enc_running() or self._tidy.running:
            return {"error": "검사나 실행이 끝난 뒤 지울 수 있습니다."}
        self._flush_save()
        session_store.delete()
        self._scanner.clear()
        self._tidy.reset()
        self._unsaved = False
        return {"ok": True}

    def close_warning(self):
        """창을 닫기 전에 물어볼 내용. 없으면 빈 문자열."""
        if self._enc_running():
            return ("암호화 보관이 진행 중입니다. 지금 닫으면 만들던 압축 파일이 덜 만들어진 채 남거나, "
                    "원본 삭제 단계라면 일부 파일만 지워질 수 있습니다.\n\n그래도 닫을까요?")
        if self._tidy.running:
            s = self._tidy.run_status()
            return (f"정한 대로 파일을 지우거나 보관하는 중입니다 ({s['total']:,}개 중 {s['k']:,}개 끝남). 닫으면 지금 하는 파일까지만 하고 멈춥니다. "
                    "나머지 파일은 그대로 있습니다.\n\n그래도 닫을까요?")
        if self._scanner.running and self._scanner.state in ("done", "cancelled"):
            self._scanner.wait(5)          # 검사는 끝났고 마무리(결과 알림·보관 시작) 중 — 잠깐 기다림
        if self._scanner.running:
            log.info("close_warning: running state=%s", self._scanner.state)     # 왜 묻는지 (이유 종류만, D-113)
            if cfg.load().get("keep_last_result", True):
                return ("검사가 진행 중입니다. 닫으면 검사를 멈춥니다.\n\n지금까지 끝난 파일의 결과는 보관되며, 다음에 켜서 "
                        "[이어서 검사]를 누르면 나머지 파일만 검사합니다.\n\n그래도 닫을까요?")
            return ("검사가 진행 중입니다. 닫으면 검사를 멈추며, 결과 보관이 꺼져 있어 이번 결과는 남지 않습니다.\n\n그래도 닫을까요?")
        if self._review_dirty:             # 연속 검토 중 (D-201) — 큰 파일이면 오래 걸리므로 여기서 다시 검사하지 않고 알림
            return ("연속 검토 중입니다. 고른 맞음·오탐은 저장되었지만 결과 건수에는 아직 반영하지 않았습니다. [검토 마침]을 누르면 "
                    "반영되고, 지금 닫으면 다음에 검사할 때 반영됩니다.\n\n그래도 닫을까요?")
        keep = cfg.load().get("keep_last_result", True)
        if self._unsaved and keep:
            self._flush_save(15)           # 뒤에서 보관 중이면 끝날 때까지 (끝나자마자 닫을 때 잘못 묻던 문제, 0.5.14 화면 시험)
            if self._unsaved:
                # 보관을 켰는데 보관하지 못함(파일 잠김 등) — 전에는 '보관하지 않도록 설정'이라고 잘못 물었음
                log.info("close_warning: unsaved (keep on, save not done) thread_alive=%s",
                         bool(self._save_thread and self._save_thread.is_alive()))
                return ("이번 검사 결과를 보관하지 못했습니다(보관 파일이 잠겨 있을 수 있음). 엑셀 등으로 저장하지 않았다면 "
                        "닫은 뒤 이번 결과를 다시 볼 수 없습니다.\n\n그래도 닫을까요?")
        c = self._tidy.counts()
        n = c["del"] + c["lock"]
        plan = f"지우거나 보관하기로 정해 두고 실행하지 않은 파일이 {n:,}개 있습니다. 파일은 아직 그대로입니다.\n" if n else ""
        if plan and keep:
            return plan + "정한 것은 보관되어, 다음에 켜서 지난 결과를 열면 이어서 할 수 있습니다.\n\n그래도 닫을까요?"
        if self._unsaved or plan:
            log.info("close_warning: unsaved (keep off)")
            return (plan + "검사 결과를 보관하지 않도록 설정되어 있" + ("고 엑셀 등으로 저장하지도 않았습니다. 닫으면 이번 결과를 다시 볼 수 없습니다."
                    if self._unsaved else "습니다. 닫으면 정한 것이 사라집니다.") + "\n\n그래도 닫을까요?")
        return ""

    def _shutdown(self):
        """창을 닫을 때: 검사·암호화를 멈춘다(작업자 프로세스가 남지 않게)."""
        self._closing = True
        try:
            if self._scanner.running:
                self._scanner.cancel()
                self._scanner.wait(15)       # 작업자를 끝내고 끝난 파일까지의 결과를 보관하도록 (이어서 검사, D-108)
            if self._enc_running():
                self.cancel_encrypt()
            if self._tidy.running:
                self._tidy.run_stop(wait=20)     # 덮어쓰던 파일은 마저 지우고, 압축하던 파일은 원본을 그대로 둠
            self._flush_save(10.0)       # 하던 보관은 마치고 닫음(원자적 저장이라 멈춰도 앞 보관본은 그대로)
        except Exception:
            pass

    # ---------------------------------------------------------------- 새 버전 알림 (D-99)
    def update_status(self):
        """도움말·처음 묻기용: 설정값, 현재 버전, 마지막 확인 결과."""
        s = cfg.load()
        st = upd.load_state()
        return {"pref": s.get("update_check"), "skip": s.get("update_skip", ""), "current": VERSION,
                "last_check": st.get("last_check"), "last": st.get("last")}

    def check_update(self, manual=False):
        """manual=False(켤 때): 켜 둔 경우만, 하루에 한 번만. manual=True([새 버전 확인] 버튼): 설정과 관계없이 지금."""
        s = cfg.load()
        if not manual:
            if s.get("update_check") is not True or not upd.due(upd.load_state().get("last_check")):
                return {"status": "not_checked"}
        res = upd.check(VERSION, self._update_url, s.get("update_skip", ""))
        if res.get("status") == "error":
            log.info("update check: error %s", res.get("kind", ""))
        else:
            log.info("update check: %s latest=%s", res["status"], res.get("version", ""))
        return res

    def set_update_pref(self, on):
        s = cfg.load()
        s["update_check"] = bool(on)
        cfg.save(s)
        return {"ok": True, "pref": s["update_check"]}

    def skip_update(self, version):
        s = cfg.load()
        s["update_skip"] = str(version or "")[:20]
        cfg.save(s)
        return {"ok": True}

    def open_release_page(self, url):
        """기본 브라우저로 릴리스 페이지만 연다 (파일을 직접 받거나 실행하지 않음)."""
        url = str(url or "")
        if not url.startswith(upd.PAGE_PREFIX) or any(c in url for c in "\"'<> \n\r\t\\"):
            return {"ok": False, "error": "릴리스 페이지 주소가 아닙니다"}
        import webbrowser
        webbrowser.open(url)
        return {"ok": True}

    def verify_installer(self):
        """[설치 파일 확인]: 받은 설치 파일을 골라 SHA-256을 최신 릴리스에 적힌 값과 비교."""
        if self._window is not None:
            types = ("PI-Scan 설치 파일 (*.exe;*.zip)", "모든 파일 (*.*)")
            r = self._window.create_file_dialog(_dialog_type("open"), allow_multiple=False, file_types=types)
            paths = list(r or [])
        else:
            paths = self._tk("files")
        if isinstance(paths, dict):
            return paths
        if not paths:
            return {"cancelled": True}
        known = ((upd.load_state().get("last") or {}).get("sha256")) or {}
        if not known:
            try:
                known = upd.fetch(self._update_url).get("sha256") or {}
            except Exception:
                return {"ok": False, "reason": "최신 릴리스 정보를 받지 못해 비교할 수 없습니다 (인터넷 연결 확인)"}
        try:
            return upd.verify_installer(paths[0], known)
        except OSError as e:
            return {"ok": False, "reason": f"파일을 읽지 못함 ({type(e).__name__})"}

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

    # ---------------------------------------------------------------- 검사 대상
    DRIVE_TIMEOUT = 3.0     # 드라이브 하나가 이 시간 안에 대답하지 않으면 '응답 없음'으로 두고 기다리지 않음 (D-169)

    def list_drives(self):
        """드라이브 목록 (시작 화면의 '드라이브 전체 검사').
        드라이브마다 따로 묻고 DRIVE_TIMEOUT 까지만 기다린다 — 끊긴 네트워크 드라이브·고장 난 외장 디스크처럼 대답하지
        않는 드라이브 하나 때문에 목록 전체가(그리고 시작 화면이) 멈추던 문제 (사용자 제보 2026-12-06, D-169)."""
        out = []
        if os.name == "nt":
            import ctypes
            import string
            k32 = ctypes.windll.kernel32
            k32.SetErrorMode(0x0001)          # 준비 안 된 드라이브의 오류 창을 띄우지 않음
            mask = k32.GetLogicalDrives()
            letters = [c for i, c in enumerate(string.ascii_uppercase) if (mask >> i) & 1]
            out = probe_drives(letters, _win_drive_info, self.DRIVE_TIMEOUT)
        else:
            home = os.path.expanduser("~")
            out = [{"path": "/", "name": "/", "label": "루트", "kind": "로컬 디스크", "ready": True, "size": "", "system": True},
                   {"path": home, "name": "~", "label": "내 폴더", "kind": "폴더", "ready": True, "size": "", "system": False}]
        return out

    def known_places(self):
        """시작 화면에 늘 보이는 폴더: 다운로드·바탕 화면·문서."""
        out = []
        for name, sub, guid in KNOWN_FOLDERS:
            p = os.path.join(os.path.expanduser("~"), sub)
            if os.name == "nt":
                try:
                    p = _win_known_folder(guid) or p
                except (OSError, AttributeError, ValueError):
                    log.warning("폴더 위치를 알 수 없음: %s", sub)
            if os.path.isdir(p):
                out.append({"name": name, "path": p})
        return out

    def describe_paths(self, paths):
        """끌어다 놓거나 고른 경로가 파일·폴더·드라이브 중 무엇인지 알려 준다."""
        import re as _re
        out = []
        for p in paths or []:
            if not p:
                continue
            if _re.fullmatch(r"[A-Za-z]:\\?", p) or p == "/":
                kind = "드라이브"
            elif os.path.isdir(p):
                kind = "폴더"
            elif os.path.isfile(p):
                kind = "파일"
            else:
                kind = "없음"
            out.append({"path": p, "kind": kind})
        return out

    # ---------------------------------------------------------------- 검사
    def start_scan(self, paths, options=None):
        if self._enc_running():
            return {"error": "암호화 보관이 끝난 뒤 검사할 수 있습니다."}
        if self._acting or self._tidy.running:
            return {"error": "조치가 끝난 뒤 검사할 수 있습니다."}
        paths = [p for p in (paths or []) if p]
        if not paths:
            return {"error": "검사할 파일이나 폴더를 골라 주세요."}
        missing = [p for p in paths if not os.path.exists(p)]
        if missing:
            return {"error": "찾을 수 없는 경로가 있습니다: " + ", ".join(os.path.basename(m) for m in missing[:3])}
        if self._scanner.running:
            return {"error": "이미 검사가 진행 중입니다."}
        s = cfg.normalize(options or cfg.load())
        s.update({k: v for k, v in (options or {}).items() if isinstance(k, str) and k.startswith("_test_")})   # 시험 전용 (D-123)
        previous = None
        compare_base = self._compare_base(s)
        reuse = s.get("reuse_unchanged", True)
        if reuse and self._scanner.files and self._scanner.fingerprint:   # 바뀌지 않은 파일은 지난 결과를 다시 씀 (D-60)
            previous = {"fingerprint": self._scanner.fingerprint, "files": self._scanner.files}
        elif s.get("keep_last_result", True) and not self._scanner.files:
            # 보관본: 크면 수 초 → 검사 스레드에서 한 번만 읽어 '다시 쓰기'와 '지난 검사와 비교'가 함께 씀 (D-79, D-127 N-2)
            self._flush_save()
            snap = self._last_snapshot_loader(reuse)
            if reuse:
                previous = lambda fp: snap(fp, "prev")      # noqa: E731
            compare_base = lambda: self._base_from(snap(None, "cmp"))   # noqa: E731
        self._events.clear()
        self._tidy.reset()
        self._review_dirty.clear()                  # 새 검사가 검토 판단까지 다시 적용함 (D-201)
        self._scanner.start(paths, s, self._on_progress, self._on_done, self._on_error, previous=previous,
                            compare_base=compare_base)
        self._start_autosave()
        return {"ok": True}

    # ---------------------------------------------------------------- 이어서 검사 (D-108, 사용자 결정 2026-12-02 ⑥)
    def _start_autosave(self):
        """검사 중에도 끝난 파일 결과를 보관한다: 30초마다(보관이 오래 걸리면 그 5배마다), 일시 중지할 때 바로.
        프로그램이 강제로 꺼지거나 PC가 꺼져도 다음에 켜서 [이어서 검사]로 끝난 파일은 건너뛸 수 있게."""
        if not cfg.load().get("keep_last_result", True):
            return
        self._autosave_now.clear()

        def loop(th=self._scanner.thread):
            last, every, count, sig_saved, told = time.time(), self.AUTOSAVE_EVERY, -1, None, self._scanner.touched
            while th and th.is_alive():
                now_flag = self._autosave_now.wait(1.0)
                if not (th.is_alive() and self._scanner.state in ("scanning", "paused")):
                    break
                sc = self._scanner
                n = len(sc.files)
                sig = tuple(sorted((p, id(v)) for p, v in list(sc.partials.items())))   # 큰 파일의 '멈춘 자리'가 바뀜 (D-109)
                paused = sc.pause_event.is_set()
                settled = paused and sc.progress()["pause_settling"] == 0
                # 일시 중지: 바로, 그리고 읽던 파일이 모두 멈춘 뒤 끝난 파일이나 멈춘 자리가 바뀌었으면 한 번 더
                # 평소: 30초(보관이 오래 걸리면 그 5배)마다, 새로 끝난 파일이나 멈춘 자리가 바뀌었거나 사람이 답하거나 정했을 때만 (D-257)
                due = now_flag or (paused and sig != sig_saved) or (settled and (n, sc.touched) != (count, told)) or (
                    time.time() - last >= every and (n, sig, sc.touched) != (count, sig_saved, told))
                if (n or sig) and due:
                    self._autosave_now.clear()
                    t0, now = time.time(), sc.touched
                    with self._store_lock:
                        if th.is_alive() and sc.state in ("scanning", "paused"):
                            session_store.save(sc.snapshot())
                    took = time.time() - t0
                    every = max(self.AUTOSAVE_EVERY, took * 5)       # 결과가 아주 크면 덜 자주 (보관 1회가 수 초 걸림)
                    last, count, sig_saved, told = time.time(), n, sig, now
                elif now_flag:
                    self._autosave_now.clear()
        threading.Thread(target=loop, daemon=True, name="pi-scan-autosave").start()

    def resume_last(self, fresh=False):
        """보관해 둔 '중간에 멈춘 검사'를 같은 대상·같은 설정으로 다시 시작한다.
        fresh=False([이어서 검사]): 끝난 파일(그 사이 바뀌지 않은 것)은 보관한 결과를 다시 쓰고 나머지만 검사.
        fresh=True([처음부터]): 같은 대상을 처음부터 모두 검사."""
        if self._scanner.running:
            return {"error": "이미 검사가 진행 중입니다."}
        if self._enc_running():
            return {"error": "암호화 보관이 끝난 뒤 검사할 수 있습니다."}
        if self._acting or self._tidy.running:
            return {"error": "조치가 끝난 뒤 검사할 수 있습니다."}
        self._flush_save()
        h = session_store.header()
        if not h or not h.get("targets"):
            return {"error": "이어서 검사할 지난 검사가 없습니다."}
        targets = [p for p in h["targets"] if os.path.exists(p)]
        if not targets:
            return {"error": "지난 검사 대상을 찾을 수 없습니다 (옮겼거나 지웠거나 연결이 끊긴 드라이브)."}
        s = cfg.normalize(dict(cfg.load(), **{k: v for k, v in (h.get("options") or {}).items()}))   # 그때 설정 그대로 → 조건 지문이 같음
        s["reuse_unchanged"] = not fresh
        previous = None if fresh else (lambda fp: session_store.load(compact=True, fingerprint=fp))   # noqa: E731
        self._events.clear()
        self._tidy.reset()
        self._scanner.start(targets, s, self._on_progress, self._on_done, self._on_error, previous=previous, keep_marks=not fresh)
        self._start_autosave()
        return {"ok": True, "targets": targets, "missing": len(h["targets"]) - len(targets),
                "include_subfolders": s.get("include_subfolders", True)}

    def _compare_base(self, s: dict):
        """지난 검사와 비교할 기준 (3차 검토 ②) — 지금 열린 결과(같은 실행)만. 보관본은 start_scan이 검사 스레드에서 읽음.
        끝까지 마친 검사만 기준으로 씀(중지·강제 종료한 검사는 검사하지 못한 파일이 '새로 생김'으로 잡힘, D-127 N-2).
        지난 검사 대상·하위 폴더 포함 여부도 담아 그 범위 안에서만 비교. 보관을 끄면 비교하지 않음."""
        if not s.get("keep_last_result", True):
            return None
        sc = self._scanner
        if not sc.files or sc.state != "done":
            return None
        return {"at": sc.finished_at or sc.started_at or sc.restored_at, "targets": list(sc.targets),
                "include_subfolders": sc.options.get("include_subfolders", True),
                "files": {f["path"]: f["status"] for f in sc.files}}

    @staticmethod
    def _base_from(snap):
        """보관본 → 비교 기준. 끝까지 마친 검사(state=done)만 (D-127 N-2)."""
        if not snap or snap.get("state", "done") != "done" or not snap.get("files"):
            return None
        return {"at": snap.get("finished_at") or snap.get("saved_at") or 0, "targets": list(snap.get("targets") or []),
                "include_subfolders": (snap.get("options") or {}).get("include_subfolders", True),
                "files": {f["path"]: f["status"] for f in snap["files"] if isinstance(f, dict) and f.get("path")}}

    @staticmethod
    def _last_snapshot_loader(reuse: bool):
        """보관본을 검사 스레드에서 한 번만 읽는 함수 (D-127 N-2). 머리만 먼저 읽고, 목록이 필요할 때만(조건 지문이 같아
        다시 쓸 수 있거나, 끝까지 마친 검사라 비교에 쓸 때) 전체를 읽는다 — 둘 다 아니면 목록은 읽지 않음(D-79와 같음)."""
        cache: dict = {}

        def get(fp, who):
            if who == "prev":
                cache["fp"] = fp
            if "d" not in cache:
                try:
                    h = session_store.header()
                    need = bool(h) and ((reuse and h.get("fingerprint") == cache.get("fp"))
                                        or h.get("state", "done") == "done")
                    cache["d"] = session_store.load(compact=True) if need else h
                except Exception:
                    log.exception("지난 결과를 읽지 못함")
                    cache["d"] = None
            d = cache["d"]
            if who == "prev":
                return d if d and d.get("files") is not None and d.get("fingerprint") == fp else None
            return d
        return get

    def cancel_scan(self):
        self._scanner.cancel()
        return {"ok": True}

    def pause_scan(self):
        self._scanner.pause()
        self._autosave_now.set()          # 일시 중지하면 바로 보관 (그대로 꺼도 이어서 할 수 있게, D-108)
        return {"ok": True, "paused": self._scanner.paused, "flips": self._scanner.flips}

    def resume_scan(self):
        self._scanner.resume()
        return {"ok": True, "paused": self._scanner.paused, "flips": self._scanner.flips}

    def ocr_decision(self, choice):
        """글자 인식 응답 없음 알림의 선택 (D-121): off·skip·stop. 사용자가 고른 것만 실행한다."""
        if choice not in ("off", "skip", "stop"):
            return {"error": "알 수 없는 선택"}
        self._scanner.ocr_decision(choice)
        return {"ok": True, "paused": self._scanner.paused}

    def get_summary(self):
        return self._scanner.summary()

    def get_files(self):
        return self._scanner.file_rows()

    def get_top_findings(self, n=20):
        return self._scanner.top_findings(int(n))

    def get_findings(self, file_index=None, type_id="", grade="", offset=0, limit=60, text="", group=False, risk="",
                     review="", order="", per_file=0, file_offset=0, file_limit=0):
        return self._scanner.get_findings(file_index, type_id or "", grade or "", int(offset or 0),
                                          int(limit or 60), text or "", order=order if order in ("risk", "byfile") else "file",
                                          group=bool(group), risk=risk or "", review=review or "",
                                          per_file=int(per_file or 0), file_offset=int(file_offset or 0),
                                          file_limit=int(file_limit or 0))

    def poll_events(self):
        """브라우저 모드: 쌓인 콜백을 꺼내 간다 (데스크톱 모드는 evaluate_js로 바로 부름)."""
        with self._lock:
            ev, self._events = self._events, []
        return ev

    def _ui_loop(self):
        while True:
            js = self._ui_queue.get()
            if getattr(self, "_closing", False) or self._window is None:
                continue
            # 진행 알림이 밀려 있으면 마지막 것만 (화면이 바쁠 때 쌓이지 않게)
            if js.startswith("App.onProgress("):
                try:
                    while True:
                        nxt = self._ui_queue.get_nowait()
                        if nxt.startswith("App.onProgress("):
                            js = nxt
                        else:
                            self._eval(js)
                            js = nxt
                            break
                except Exception:
                    pass
            self._eval(js)

    def _eval(self, js):
        try:
            self._window.evaluate_js(js)
        except Exception:
            pass

    def _emit(self, name, payload):
        if getattr(self, "_closing", False):
            return                           # 닫는 중: 창에 알리지 않음 (닫기 처리가 검사 끝을 기다리는 동안 서로 기다리지 않게)
        if self._window is not None:
            # 창에 알리기는 알림 전담 스레드가 차례대로 한다: 검사 스레드가 창의 응답을 기다리며 멈추지 않게.
            # (검사가 끝나자마자 창을 닫으면, 닫기 처리가 검사 스레드 끝을 기다리고 검사 스레드는 창에 '끝남'을
            #  알리려 기다려 서로 기다리다 '검사 중'으로 잘못 물었음 — 0.5.23 화면 자동 시험)
            self._ui_queue.put(f"App.{name}({json.dumps(payload, ensure_ascii=False, default=jsonable)})")
        else:
            with self._lock:
                if name == "onProgress":
                    self._events = [e for e in self._events if e[0] != "onProgress"]
                self._events.append([name, payload])

    def _on_progress(self, p):
        self._emit("onProgress", p)

    def _on_done(self, s):
        self._unsaved = bool(self._scanner.files)
        if self._scanner.files:       # 시작하자마자 멈춘 빈 결과로 보관해 둔 결과를 덮어쓰지 않는다
            self._persist(from_scan=True)
        self._emit("onDone", s)

    def _on_error(self, e):
        self._emit("onError", e)

    # ---------------------------------------------------------------- 결과 활용
    def export(self, fmt="xlsx"):
        if fmt not in EXPORT_TYPES:
            return {"error": "지원하지 않는 형식입니다."}
        if not self._scanner.files:
            return {"error": "저장할 검사 결과가 없습니다."}
        if self._review_dirty and not self._scanner.running:
            self._review_apply(list(self._review_dirty))     # 연속 검토 중이면 판단을 먼저 결과에 반영 (D-201)
        self._tidy.refresh()
        name = time.strftime(f"PI-Scan_{'요약보고서' if fmt == 'pdf' else '검사결과'}_%Y%m%d_%H%M.{fmt}")
        if self._window is not None:
            r = self._window.create_file_dialog(_dialog_type("save"), save_filename=name, file_types=(EXPORT_TYPES[fmt],))
            path = (r[0] if isinstance(r, (list, tuple)) and r else r) or None
        else:
            path = self._tk("save", name, fmt)
        if not path or isinstance(path, dict):
            return {"cancelled": True}
        from pii.pdfmini import FontError
        try:
            out = do_export(self._scanner, path, fmt)
        except OSError as e:
            return {"error": f"저장하지 못했습니다 ({e.strerror or e})"}
        except FontError as e:
            return {"error": str(e)}
        self._unsaved = False
        return {"ok": True, "path": out}

    # ---------------------------------------------------------------- 정리하는 흐름 (D-258)
    _TIDY = frozenset(("counts", "files", "ids", "hard", "file", "about", "answer_file", "answer_files", "answer_row", "answer_table", "decide", "finish", "reopen", "unsay", "undo", "refresh", "check",
                       "recheck", "table", "row", "run_info", "run_notes", "run_start", "run_status", "run_stop", "done"))

    def tidy(self, what, *args):
        """목록·파일·표를 보고, 답하고, 정하고, 되돌리고, 실행한다 — pii/tidy.py 의 함수를 이름으로 부른다."""
        if what not in self._TIDY:
            return {"error": "알 수 없는 요청입니다."}
        if self._acting or self._enc_running():
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        try:
            return getattr(self._tidy, what)(*args)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            log.exception("정리 화면 요청 실패: %s", what)       # 화면을 연 뒤 새 검사로 목록이 바뀐 경우 등 (요청의 값은 적지 않음)
            return {"error": "목록이 바뀌었습니다. 목록에서 다시 골라 주세요.", "gone": True}

    # ---------------------------------------------------------------- 조치·예외 (D-31)
    _CHANGED_MSG = "확인 창을 연 뒤 검사 결과가 바뀌어 아무 파일도 조치하지 않았습니다. 파일을 다시 골라 주세요."

    def _confirmed(self, indices, paths):
        """확인 창에서 보여 준 파일과 지금 목록의 파일이 모두 같은가 (D-204). 파일 번호는 검사할 때마다 새로 매기므로,
        창이 떠 있는 사이 다시 검사하면 같은 번호가 다른 파일일 수 있다. 하나라도 다르면 전체를 조치하지 않는다."""
        files = self._scanner.files
        idx = [int(i) for i in indices or []]
        return len(paths) == len(idx) and all(0 <= i < len(files) and files[i]["path"] == p for i, p in zip(idx, paths))

    def act_files(self, indices, action, reason="", paths=None):
        """여러 파일에 조치: wipe(완전 삭제) / recycle(휴지통) / keep·false_positive(예외) / unexcept / rescan"""
        if self._scanner.running:
            return {"error": "검사 중에는 조치할 수 없습니다. 검사가 끝나거나 중지한 뒤 해 주세요."}
        if self._enc_running():
            return {"error": "암호화 보관이 끝난 뒤 조치할 수 있습니다."}
        if action not in ("wipe", "recycle", "keep", "false_positive", "unexcept", "rescan"):
            return {"error": "알 수 없는 조치입니다."}
        if paths is not None and not self._confirmed(indices, paths):
            return {"error": self._CHANGED_MSG}
        if self._acting or self._tidy.running:
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        self._acting = True                                  # 조치하는 동안 새 검사가 목록을 바꾸지 못하게 (D-204)
        try:
            # 지울 경로는 여기서 정해 둔다 — 도중에 목록이 바뀌어도 확인한 파일에만 조치
            files = self._scanner.files
            items = list(zip([int(i) for i in indices or []], paths)) if paths is not None else \
                [(int(i), files[int(i)]["path"]) for i in indices or [] if 0 <= int(i) < len(files)]
            return self._act_files(items, action, reason)
        finally:
            self._acting = False

    def _mark_removed(self, i, path, how):
        files = self._scanner.files
        if 0 <= i < len(files) and files[i]["path"] == path:
            self._scanner.mark_removed(i, how)

    def _act_files(self, items, action, reason):
        from pii import actions as A
        # 사용자가 화면에서 본 결과의 파일 정보. 아래의 다시 검사가 새 정보로 바꾸기 전에 적어 둔다 (D-228)
        seen = {i: A.scan_mark(self._scanner.files[i]) for i, _ in items}
        fresh = set(self._review_dirty)
        if fresh:
            self._review_apply(list(fresh))                  # (D-201)
        results, rescan = [], []
        marks = A.file_marks([p for _, p in items]) if action == "wipe" else {}
        gone = {"wipe": "완전 삭제함 ({t})", "recycle": "휴지통으로 보냄 ({t}) — 휴지통을 비워야 파기됩니다"}.get(action, "")
        for i, path in A.links_first(items, key=lambda x: x[1]) if gone else items:
            done = {}
            try:
                if gone:
                    done = (A.wipe_file if action == "wipe" else A.recycle_file)(path, seen=seen[i], reason=reason)
                    self._mark_removed(i, path, gone.format(t=time.strftime("%H:%M")))
                elif action in ("keep", "false_positive"):
                    A.mark_file(path, action, reason, seen=seen[i])
                    rescan.append(i)
                elif action == "unexcept":
                    A.remove_exception("files", A.file_print(path))
                    rescan.append(i)
                else:
                    A.log_action("rescan", path, "완료")
                    if path not in fresh:                    # 검토 반영으로 방금 다시 검사한 파일은 두 번 하지 않음
                        rescan.append(i)
                results.append({**done, "index": i, "ok": True, **({"name": os.path.basename(path), "path": path} if done.get("shared") else {})})
            except A.ScannedChanged as e:                    # 검사한 뒤 바뀐 파일은 그대로 두고 화면이 다시 검사할지 묻는다 (D-228)
                A.log_action(action, path, "보류", str(e))
                results.append({"index": i, "ok": False, "changed": True, "error": str(e), "name": os.path.basename(path)})
            except A.ActionError as e:
                A.log_action(action, path, e.result, str(e))
                results.append({"index": i, "ok": False, "error": str(e), "name": os.path.basename(path)})
            except OSError as e:
                A.log_action(action, path, "실패", type(e).__name__)
                results.append({"index": i, "ok": False, "error": f"처리하지 못했습니다 ({e.strerror or e})",
                                "name": os.path.basename(path)})
        for r in A.settle_shared(results, moved=action == "recycle"):
            if r.get("shared"):
                self._mark_shared(r["index"], r["path"], r["shared"], {"wipe": "지움", "recycle": "휴지통으로 보냄"}[action])
        if action == "wipe":
            where = dict(items)
            self._forget_wiped({where[r["index"]] for r in results if r["ok"] and not r.get("shared")}, marks)
        if rescan:
            self._scanner.rescan(rescan)
        self._persist()
        return {"ok": True, "results": results, "summary": self._scanner.summary()}

    def _forget_wiped(self, paths, marks):
        """완전 삭제한 파일의 맞음·오탐 기록과 되돌리기 목록을 지운다 (D-240)."""
        if not paths:
            return
        with self._review_lock:
            try:
                gone = _actions.forget_wiped(paths, marks, [(f["path"], f.get("size")) for f in self._scanner.files if f["status"] != "removed"])
            except (_actions.ActionError, OSError) as e:
                log.warning("완전 삭제한 파일의 답 기록을 지우지 못함 (%s)", type(e).__name__)      # 파일은 이미 지웠으므로 조치는 성공
                gone = set()
            self._undo = [u for u in self._undo if u["path"] not in paths
                          and not any((x.get("size"), x.get("sha")) in gone for added, cut in u["ch"].values() for x in added + cut)]

    def _mark_shared(self, i, path, shared, did):
        """고른 이름만 처리하고 내용은 다른 파일에 남은 것 (D-239) — '완전 삭제함'이라고 적지 않는다."""
        what = f"링크만 {did} ({time.strftime('%H:%M')}) — 원본은 그대로 있습니다" if shared["kind"] == "sym" else \
            f"이 이름만 {did} ({time.strftime('%H:%M')}) — 같은 내용을 쓰는 다른 파일 {shared['n']}개는 그대로 있습니다"
        self._mark_removed(i, path, what)

    def _enc_running(self):
        return bool(self._enc and self._enc.get("running"))

    def _enc_prepare(self, indices, password):
        from pii import actions as A
        if not A.encrypt_enabled():
            return None, {"error": A.ENCRYPT_OFF_MSG}             # 기관이 끈 경우만 (D-177)
        if self._scanner.running:
            return None, {"error": "검사 중에는 조치할 수 없습니다."}
        if self._enc_running():
            return None, {"error": "암호화 보관이 이미 진행 중입니다."}
        idx = [int(i) for i in indices or [] if 0 <= int(i) < len(self._scanner.files)]
        if not idx:
            return None, {"error": "암호화할 파일을 골라 주세요."}
        msg = A.check_password(password or "")
        if msg:
            return None, {"error": msg}
        return idx, None

    def _enc_finish(self, idx, res):
        out = []
        for i, r in zip(idx, res):
            if r["ok"]:
                self._mark_removed(i, r["path"], f"암호화 보관함 → {os.path.basename(r['zip'])}"
                                   + (" (원본 내용은 다른 파일에 그대로 있습니다)" if r.get("shared") else ""))
            out.append({"index": i, "ok": r["ok"], "error": r.get("error", ""), "zip": r.get("zip", ""), "path": r["path"],
                        "cancelled": bool(r.get("cancelled")), "name": os.path.basename(r["path"]), "shared": r.get("shared")})
        self._persist()
        return {"ok": True, "results": out, "summary": self._scanner.summary()}

    def encrypt_files(self, indices, password, bundle=False, reason=""):
        """암호화 보관을 끝까지 하고 결과를 돌려준다(시험·명령줄용). 화면은 start_encrypt를 쓴다."""
        from pii import actions as A
        idx, err = self._enc_prepare(indices, password)
        if err:
            return err
        try:
            res = A.encrypt_files([self._scanner.files[i]["path"] for i in idx], password, bool(bundle), reason)
        except A.ActionError as e:
            return {"error": str(e)}
        return self._enc_finish(idx, res)

    def start_encrypt(self, indices, password, bundle=False, reason="", paths=None):
        """암호화 보관을 뒤에서 시작한다 (BACKLOG B-02). 진행은 get_encrypt_status로, 취소는 cancel_encrypt로.
        비밀번호는 작업이 끝나면 버리고 저장·기록하지 않는다."""
        from pii import actions as A
        if self._acting or self._tidy.running:
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        if paths is not None and not self._confirmed(indices, paths):
            return {"error": self._CHANGED_MSG}
        idx, err = self._enc_prepare(indices, password)
        if err:
            return err
        paths = [self._scanner.files[i]["path"] for i in idx]
        cancel = threading.Event()
        # phase: work(압축·검증) / wipe(원본 삭제). 취소 수락과 삭제 단계 진입은 같은 잠금 안에서 한쪽만 확정 (D-123)
        job = {"running": True, "cancelling": False, "info": {"stage": "compress", "stage_label": "준비", "name": "",
               "done": 0, "total": 1, "files_done": 0, "files_total": len(paths)}, "result": None, "cancel": cancel,
               "started": time.time(), "lock": threading.Lock(), "phase": "work"}
        self._enc = job

        def progress(info):
            job["info"] = info

        def enter_wipe():
            with job["lock"]:
                if cancel.is_set():
                    return False                      # 취소가 먼저 수락됨 → 지우지 않음
                job["phase"] = "wipe"
                return True

        def leave_wipe():
            with job["lock"]:
                job["phase"] = "work"                  # 이 묶음은 다 지움 — 남은 묶음은 다시 취소할 수 있음

        def run(pw=password):
            try:
                res = A.encrypt_files(paths, pw, bool(bundle), reason, progress=progress, cancel=cancel.is_set,
                                      enter_wipe=enter_wipe, leave_wipe=leave_wipe)
                job["result"] = self._enc_finish(idx, res)
            except A.ActionError as e:
                job["result"] = {"error": str(e)}
            except Exception as e:      # 예상 못 한 오류도 화면이 멈추지 않게 결과로 돌려준다
                job["result"] = {"error": f"암호화하지 못했습니다 ({type(e).__name__})"}
            finally:
                job["running"] = False
        threading.Thread(target=run, daemon=True, name="pi-scan-encrypt").start()
        return {"ok": True, "started": True, "files": len(paths)}

    def get_encrypt_status(self):
        job = self._enc
        if not job:
            return {"running": False}
        info = dict(job["info"])
        out = {"running": job["running"], "cancelling": job["cancelling"], "info": info,
               "elapsed": round(time.time() - job["started"], 1)}
        if not job["running"]:
            out["result"] = job["result"]
        return out

    def cancel_encrypt(self):
        job = self._enc
        if not job or not job["running"]:
            return {"ok": False}
        with job["lock"]:                             # 삭제 단계 진입과 겹쳐도 한쪽만 확정 (D-123)
            if job["phase"] == "wipe":
                return {"ok": False, "error": "원본 삭제 단계에서는 취소할 수 없습니다(검증이 끝난 묶음은 끝까지 지웁니다)."}
            job["cancelling"] = True
            job["cancel"].set()
        return {"ok": True}

    def check_password(self, password):
        from pii import actions as A
        return {"message": A.check_password(password or "")}

    def reveal_value(self, file_index, seq, sig=""):
        """[검출 값 보기] (D-45): 한 건의 원래 값을 파일에서 다시 읽어 돌려준다. sig: 화면이 이 번호를 받은 때의 표시 (tidy.same_rows).
        저장·로그·조치 이력에 남기지 않는다(사용자 결정 2026-11-30). 화면은 secs 초 뒤 다시 가린다."""
        if not cfg.load().get("allow_reveal", True):
            return {"error": "원래 값 보기가 꺼져 있습니다 (설정 › 결과 기준)."}
        # 검사 중이어도 이미 검사가 끝난 파일이면 보여 준다(사용자 요청 2026-12-01, D-75). 화면 요청은 따로 스레드에서
        # 처리되므로 새 스레드는 필요 없고, 같은 프로세스에서 겹칠 수 있는 PDFium만 잠금으로 순서를 지킨다.
        try:
            fi, sq = int(file_index), int(seq)
            if not (0 <= fi < len(self._scanner.files)) or not (0 <= sq < len(self._scanner.files[fi]["findings"])):
                return {"error": "검출을 찾을 수 없습니다."}
        except (TypeError, ValueError):
            return {"error": "검출을 찾을 수 없습니다."}
        if not self._tidy.same_rows(fi, sig):                  # 같은 번호가 다른 줄일 수 있음 — 다른 값을 보이지 않게 (D-264)
            return {"error": "그사이 이 파일의 결과가 바뀌었습니다. 다시 눌러 주세요.", "gone": True}
        return dict(self._scanner.reveal(fi, sq), secs=SHOW_SECS)

    # ------------------------------------------------------------ 사람 검토 (D-84·D-201)
    _UNDO_MAX = 100

    def mark_finding(self, file_index, seq, scope, reason=""):
        """검출 하나를 오탐 처리: scope = location(이 파일·이 위치) / file_value(이 파일의 같은 값) / file_col(이 열의 이 항목) /
        file_type(이 파일의 이 항목) / value(이 값은 어디서나 제외)"""
        return self._review("fp", file_index, seq, scope, reason)

    def confirm_finding(self, file_index, seq, scope, reason=""):
        """사람 검토 '개인정보 맞음' (D-84): scope = mark_finding 과 같고 file(이 파일 전체)이 더 있음.
        등급은 그대로 두고 검토 결과만 적는다. 같은 대상의 오탐 처리는 지운다."""
        return self._review("ok", file_index, seq, scope, reason)

    def review_mark(self, file_index, seqs, verdict):
        """연속 검토 (D-201): 여러 위치를 오탐(fp)·맞음(ok)으로 바로 저장하되, 파일은 [검토 마침] 때 한 번만 다시 검사한다."""
        return self._review("fp" if verdict == "fp" else "ok", file_index, seqs, "location", "", later=True)

    def _review(self, verdict, file_index, seq, scope, reason="", later=False):
        if self._scanner.running:
            return {"error": "검사 중에는 처리할 수 없습니다."}
        if self._acting or self._tidy.running:                 # 파일을 바꾸는 동안에는 답을 적지 않는다 (D-264)
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        with self._review_lock:
            r = self._review_save(verdict, file_index, seq, scope, reason)
        if "error" in r:
            return r
        if later:
            self._review_dirty.update(r["paths"])
            return {"ok": True, "undo": len(self._undo)}
        return self._review_apply(r["paths"])

    def _review_save(self, verdict, file_index, seq, scope, reason):
        """판단 하나를 적고 되돌리기 목록에 넣는다 (_review_lock 안에서 부름)."""
        from pii import actions as A
        fp = verdict == "fp"
        try:
            fi = int(file_index)
            seqs = [int(i) for i in (seq if isinstance(seq, (list, tuple)) else [seq or 0])]
            f = self._scanner.files[fi]
            path, targets = f["path"], [fi]
            seen = A.scan_mark(f)                            # 판단은 검사한 그 내용에만 적는다 (D-228)
            before = A.snapshot()
            if scope == "file":
                if fp:
                    return {"error": "알 수 없는 범위입니다."}
                A.confirm_file(path, reason, seen)
                label = "파일 전체"
            else:
                x = f["findings"][seqs[0]]
                label = f"{x['type_name']} {x['masked']}"
                if scope == "value":
                    (A.mark_value if fp else A.confirm_value)(x.get("vh", ""), x["type_id"], x["masked"], path, reason)
                    targets = [g["index"] for g in self._scanner.files
                               if any(y.get("vh") == x.get("vh") for y in g.get("findings", []))]
                elif scope == "file_type":
                    # 이 파일의 같은 항목(예: IP 주소) 모두 — 규칙 한 줄(지문 계산·저장 한 번, 상세 상한 뒤 검출까지) (D-127)
                    (A.mark_file_type if fp else A.confirm_file_type)(path, x["type_id"], reason, seen)
                    label = f"{x['type_name']} 모두"
                elif scope == "file_col":            # 이 열의 이 항목 모두 — 규칙 한 줄 (D-201)
                    col = A.col_key(x["location"])
                    (A.mark_file_col if fp else A.confirm_file_col)(path, x["type_id"], col, reason, seen)
                    label = f"{x['type_name']} — {col} 모두"
                else:
                    # file_value: 이 파일 안에서 같은 값인 검출 모두 (B-01 ④), location: 고른 위치들 — 지문 계산·저장 한 번 (D-127)
                    js = self._scanner.same_value_seqs(fi, seqs[0], include_fp=not fp) if scope == "file_value" else seqs
                    items = [(f["findings"][j]["type_id"], f["findings"][j]["location"], f["findings"][j]["masked"]) for j in js]
                    (A.mark_locations if fp else A.confirm_locations)(path, items, reason, seen)
            ch = A.changes(before)
        except A.ScannedChanged as e:
            return {"error": str(e), "changed": True, "index": fi, "name": os.path.basename(path)}
        except A.ActionError as e:
            return {"error": str(e)}
        except (OSError, ValueError, IndexError, TypeError) as e:
            return {"error": f"처리하지 못했습니다 ({type(e).__name__})"}
        paths = [self._scanner.files[t]["path"] for t in targets]
        self._undo.append({"ch": ch, "path": path, "paths": paths, "label": label})
        del self._undo[:-self._UNDO_MAX]
        return {"paths": paths}

    def _review_apply(self, paths):
        """판단을 결과에 반영: 해당 파일만 다시 검사한다."""
        want = set(paths)
        targets = [g["index"] for g in self._scanner.files if g["path"] in want and g["status"] != "removed"]
        self._scanner.rescan(targets)
        self._review_dirty -= want
        self._persist()
        return {"ok": True, "rescanned": len(targets), "undo": len(self._undo), "summary": self._scanner.summary()}

    def review_done(self):
        """[검토 마침]: 연속 검토한 파일을 한 번 다시 검사해 건수·상태에 반영한다."""
        if self._scanner.running:
            return {"error": "검사 중에는 처리할 수 없습니다."}
        if self._acting or self._tidy.running:                 # 파일을 바꾸는 동안에는 답을 적지 않는다 (D-264)
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        return self._review_apply(list(self._review_dirty))

    def undo_review(self):
        """마지막 검토 판단 하나를 되돌린다. 그 판단이 바꾼 것만 거꾸로 하므로 다른 판단은 그대로다 (D-201)."""
        from pii import actions as A
        if self._scanner.running:
            return {"error": "검사 중에는 처리할 수 없습니다."}
        if self._acting or self._tidy.running:                 # 파일을 바꾸는 동안에는 답을 적지 않는다 (D-264)
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        with self._review_lock:
            if not self._undo:
                return {"error": "되돌릴 검토가 없습니다."}
            u = self._undo.pop()
            try:
                A.revert(u["ch"], u["path"], u["label"])
            except (OSError, ValueError, A.ActionError) as e:
                self._undo.append(u)
                return {"error": f"되돌리지 못했습니다 ({e if isinstance(e, A.ActionError) else type(e).__name__})"}
        if set(u["paths"]) <= self._review_dirty:          # 연속 검토 중이라 아직 결과에 반영하지 않은 판단
            return {"ok": True, "undo": len(self._undo), "label": u["label"], "pending": True}
        r = self._review_apply(u["paths"])
        r["label"] = u["label"]
        return r

    def list_exceptions(self):
        from pii import actions as A
        try:
            d = A.list_exceptions()
        except A.ActionError as e:
            return {"error": str(e)}
        for v in d["values"]:
            v.pop("hash_full", None)
        return d

    def remove_exception(self, kind, ident):
        from pii import actions as A
        if kind not in ("files", "locations", "values", "ok_files", "ok_locations", "ok_values", "file_types", "ok_file_types",
                        "file_cols", "ok_file_cols"):
            return {"error": "알 수 없는 예외 종류"}
        if self._tidy.running:
            return {"error": "앞의 조치가 끝난 뒤 할 수 있습니다."}
        with self._review_lock:
            try:
                r = A.remove_exception(kind, ident)
            except A.ActionError as e:
                return {"error": str(e)}
        rescanned = 0
        if not self._scanner.running and self._scanner.files:
            # '개인정보 맞음' 해제는 확인이 붙은 파일을, 예외·오탐 해제는 예외·오탐이 있는 파일을 다시 검사 (3차 검토 B-2)
            ok_kind = kind.startswith("ok_")
            targets = [f["index"] for f in self._scanner.files
                       if (f.get("ok_count") if ok_kind else (f["status"] == "excepted" or f.get("fp_count")))]
            if targets:
                self._scanner.rescan(targets)
                rescanned = len(targets)
            self._persist()                       # 해제가 지난 결과 보관에도 남게
        r["rescanned"] = rescanned
        r["summary"] = self._scanner.summary() if self._scanner.files else None
        return r

    def get_history(self, limit=300):
        from pii import actions as A
        return list(reversed(A.history()))[: int(limit)]

    def path_kinds(self, paths):
        """고른 파일들의 위치 종류: 'network' / 'ssd' / 'hdd' / '' — 휴지통·완전 삭제·암호화 보관 확인 창 안내용 (D-56).
        같은 폴더는 한 번만 판별하고, Windows 에서는 드라이브마다 한 번만 물어본다(D-228).
        shared: 내용을 고르지 않은 파일과 함께 쓰는 파일의 번호 (D-239). 네트워크 위치는 하나씩 물어보면 오래 걸려 빼고, 끝난 뒤에 알린다."""
        from pii import actions as A
        cache, out, memo = {}, [], {}
        known = {f["path"] for f in self._scanner.files}
        paths = (paths or [])[:5000]
        for p in paths:
            if p not in known:
                out.append("")
                continue
            d = os.path.dirname(p)
            if d not in cache:
                cache[d] = A.disk_kind(A.real_place(p, memo) or p)      # 연결 폴더로 이어진 곳이면 그 디스크 (D-247)
            out.append(cache[d])
        near = [i for i, p in enumerate(paths) if p in known and out[i] != "network"]
        return {"kinds": out, "shared": [i for i, m in zip(near, A.shared_before([paths[i] for i in near])) if m]}

    def _known(self, path):
        """검사한 파일이거나 PI-Scan 이 만든 보관본인가 — 화면이 시키는 대로 아무 파일이나 열지 않는다."""
        return any(f["path"] == path or (f.get("end") or {}).get("zip") == path for f in self._scanner.files)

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
                    reveal_in_explorer(path)
                else:
                    os.startfile(path)  # noqa: S606 — 사용자가 고른 검사 대상 파일만 연다
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path] if select else ["open", path])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(path) if select else path])
        except OSError as e:
            return {"error": str(e)}
        return {"ok": True}


def explorer_select_command(path: str) -> str:
    """탐색기 /select 명령 문자열. 경로는 반드시 큰따옴표로 감싼다 — 감싸지 않으면 탐색기가
    경로 속 쉼표(,)를 구분 기호로 읽어 경로가 잘리고 바탕화면 등 기본 위치를 연다 (0.3.0 버그, D-38).
    Windows 경로에는 큰따옴표가 들어갈 수 없으므로 따옴표로 감싸는 것만으로 안전하다."""
    return f'explorer.exe /select,"{os.path.normpath(path)}"'


def reveal_in_explorer(path: str):
    """탐색기에서 파일을 선택한 채로 연다.
    1) 셸 API(SHOpenFolderAndSelectItems) — 쉼표·괄호·한글·긴 경로와 무관
    2) 실패하면 따옴표로 감싼 explorer /select 명령
    3) 그래도 안 되면 상위 폴더만 연다"""
    full = os.path.abspath(path)
    try:
        import ctypes
        from ctypes import wintypes
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
        shell32.ILCreateFromPathW.restype = ctypes.c_void_p
        shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
        shell32.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD]
        shell32.ILFree.argtypes = [ctypes.c_void_p]
        hr_init = ole32.CoInitializeEx(None, 0x2)            # 화면 연결 스레드마다 COM 준비
        try:
            pidl = shell32.ILCreateFromPathW(full)
            if pidl:
                try:
                    if shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0) == 0:
                        return
                finally:
                    shell32.ILFree(pidl)
        finally:
            if hr_init in (0, 1):
                ole32.CoUninitialize()
    except Exception:
        pass
    try:
        subprocess.Popen(explorer_select_command(full))       # 문자열 그대로 전달(재인용 없음)
        return
    except OSError:
        pass
    os.startfile(os.path.dirname(full))  # noqa: S606


# ==================================================================== 데스크톱 모드
def build_inline_ui() -> str:
    """화면 파일(HTML·CSS·JS)을 한 문서로 합친다. index.html 이 부르는 파일을 그 자리에 넣는다.
    pywebview 내장 웹서버를 거치지 않고 바로 띄워, 시작 직후 '인터넷 연결 없음' 페이지가 뜨는 문제를 없앤다 (D-28)."""
    def read(name):
        with open(os.path.join(UI_DIR, name), encoding="utf-8") as fh:
            return fh.read()
    html = read("index.html").replace('<link rel="icon" href="icon.svg">', "")
    html = re.sub(r'<link rel="stylesheet" href="([\w-]+\.css)">', lambda m: "<style>\n" + read(m[1]) + "\n</style>", html)
    return re.sub(r'<script src="([\w-]+\.js)"></script>', lambda m: "<script>\n" + read(m[1]).replace("</script", "<\\/script") + "\n</script>", html)


def _window_bg() -> str:
    """설정 테마 또는 Windows 앱 테마(밝게/어둡게)에 맞는 창 배경색."""
    theme = cfg.load().get("theme", "auto")
    dark = theme == "dark"
    if theme == "auto" and os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                dark = winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    return "#0E1116" if dark else "#F4F5F7"


def run_desktop() -> bool:
    try:
        import webview
    except ImportError:
        return False
    if "--window" not in sys.argv and _flag_matches("webview2_failed.txt"):
        log.info("시작: 이 PC 는 지금 WebView2 판에서 창 화면이 열리지 않아 브라우저 화면으로 엶 (창으로 시도하려면 --window)")
        return False
    api = Api("desktop")
    if os.name == "nt":
        # 설치·제거 프로그램이 'PI-Scan이 켜져 있음'을 알 수 있게 이름 붙은 표시(mutex)를 만들어 둠 (3차 검토 S-4).
        # 여러 개 실행을 막지는 않음(같은 이름을 열기만 함). 프로세스가 끝나면 Windows가 자동으로 닫음
        try:
            import ctypes
            api._instance_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "PI-Scan-Instance-Mutex")
        except Exception:
            pass
    # 화면 자동 시험(tools/ui_test.py, D-63)만: 이 환경 변수가 있을 때만 WebView2 원격 디버깅 포트를 연다(127.0.0.1).
    # pywebview가 WebView2 추가 인자를 직접 정해 WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS는 무시되므로 이 설정을 쓴다.
    test_port = os.environ.get("PISCAN_UI_TEST_PORT", "")
    if test_port.isdigit():
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(test_port)
    log.info("시작: %s %s · %s · WebView2 런타임 %s · pywebview %s", APP_NAME, VERSION, platform.platform(),
             startwatch.webview2_version(), _pkg_version("pywebview"))
    win = webview.create_window(APP_TITLE, html=build_inline_ui(), js_api=api, width=1360, height=880,
                                min_size=(1080, 700), background_color=_window_bg(), text_select=True)
    api._window = win
    startwatch.mark("창을 만듦")
    started = threading.Event()          # 화면이 한 번이라도 열렸는가 — 시작 감시용 (D-168)
    failed = threading.Event()           # 화면 부품이 'WebView2 시작 실패'를 기록함 (D-171)
    logging.getLogger("pywebview").addHandler(startwatch.FailSignal(failed))
    compat = os.environ.get("PISCAN_WV2_COMPAT") == "1" or _compat_marked()

    def relaunch_compat():
        """기본 방식(개인 모드·매번 새 임시 자료 폴더)으로 WebView2 가 시작하지 못하면, 일반 모드·고정 자료 폴더로
        프로그램을 한 번 다시 띄운다 (D-171, 사용자 제보 2026-12-06: Edge 업데이트 뒤 0x8007139F). 이미 그 방식이면 False."""
        if compat:
            _mark_flag("webview2_failed.txt")   # 두 방식 모두 실패 — 같은 WebView2 판이면 다음부터 브라우저 화면으로 바로 (D-172)
            return False
        log.info("시작 감시: 일반 모드·고정 자료 폴더로 다시 띄움")
        _spawn_self(sys.argv[1:], PISCAN_WV2_COMPAT="1")
        try:
            win.destroy()
        except Exception:
            log_exc("빈 창 닫기 실패")
        return True

    def fallback_to_browser():
        """화면이 끝내 열리지 않을 때: 브라우저 화면(D-20)을 **별도 프로그램**(`--browser`)으로 띄우고 빈 창은 닫는다.
        전에는 같은 프로그램 안 스레드로 띄웠는데, 빈 창을 닫으면 프로그램이 통째로 끝나 브라우저 화면이 뜨지 않았다
        (사용자 제보 2026-12-06, 0.5.37 — D-172)."""
        _spawn_self(["--browser"])
        try:
            win.destroy()
        except Exception:
            log_exc("빈 창 닫기 실패")

    def on_loaded(window):
        """화면이 (다시) 열릴 때마다 끌어놓기 감지를 등록한다.
        전에는 시작 직후 한 번만 등록해, 첫 화면이 오류 페이지였거나 새로고침하면 끌어놓기가 동작하지 않았다 (D-28)."""
        if not started.is_set():
            startwatch.mark("화면(HTML)을 불러옴")
            if compat:
                _mark_compat()           # 이 PC 는 다음부터 바로 일반 모드로 (WebView2 판이 바뀌면 다시 기본 방식부터)
        started.set()
        try:
            from webview.dom import DOMEventHandler

            def on_drop(e):
                files = (e.get("dataTransfer") or {}).get("files") or []
                paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
                if paths:
                    window.evaluate_js(f"App.onDropPaths({json.dumps(paths, ensure_ascii=False)})")
                else:
                    window.evaluate_js("App.onDropFailed && App.onDropFailed()")

            noop = lambda e: None  # noqa: E731
            doc = window.dom.document
            doc.events.dragenter += DOMEventHandler(noop, True, True)
            doc.events.dragover += DOMEventHandler(noop, True, True, debounce=500)
            doc.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception:
            log_exc("끌어놓기 등록 실패")

    def on_closing():
        """검사·암호화 중이거나 남기지 않은 결과가 있으면 닫기 전에 묻는다 (D-59). False를 돌려주면 닫지 않음."""
        try:
            msg = api.close_warning()
            if msg and not win.create_confirmation_dialog(f"{APP_NAME} 닫기", msg):
                return False
        except Exception:
            log_exc("닫기 확인 실패")
        api._shutdown()
        return True

    win.events.loaded += on_loaded
    win.events.closing += on_closing
    ask = startwatch.win_ask(f"{APP_NAME} 화면이 열리지 않음") if os.name == "nt" and not test_port else None
    threading.Thread(target=startwatch.watch, args=(started, ask, fallback_to_browser),
                     kwargs={"failed": failed, "on_fail": relaunch_compat}, daemon=True,
                     name="pi-scan-startwatch").start()
    if compat:
        store = _wv2_store()
        startwatch.mark("WebView2 일반 모드·고정 자료 폴더로 시작")
        webview.start(private_mode=False, storage_path=store)
    else:
        webview.start(private_mode=True)
    return True


def _wv2_store() -> str:
    """일반 모드 WebView2 자료 폴더 — %LOCALAPPDATA%\\PI-SCAN\\WebView2 (화면 자료만, 검사 결과는 들어가지 않음)."""
    base = os.environ.get("LOCALAPPDATA") or cfg.data_dir()
    d = os.path.join(base, "PI-SCAN", "WebView2")
    os.makedirs(d, exist_ok=True)
    return d


def _flag_matches(name: str) -> bool:
    """표시 파일에 적힌 WebView2 판이 지금 판과 같은가 — 판이 바뀌면(업데이트) 다시 기본 방식부터 시도."""
    try:
        with open(os.path.join(cfg.data_dir(), name), encoding="utf-8") as fh:
            return fh.read().strip() == startwatch.webview2_version()
    except OSError:
        return False


def _mark_flag(name: str):
    try:
        os.makedirs(cfg.data_dir(), exist_ok=True)
        with open(os.path.join(cfg.data_dir(), name), "w", encoding="utf-8") as fh:
            fh.write(startwatch.webview2_version())
    except OSError:
        log_exc("표시 파일 저장 실패")


def _compat_marked() -> bool:
    """전에 일반 모드로만 열렸고, 그때와 WebView2 판이 같으면 처음부터 일반 모드로 (D-171)."""
    return _flag_matches("webview2_compat.txt")


def _mark_compat():
    _mark_flag("webview2_compat.txt")


def _spawn_self(args, **env_add):
    """이 프로그램을 새 프로세스로 띄운다(실행 파일이면 PI-SCAN.exe, 소스면 python app.py)."""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable] + list(args)
    else:
        cmd = [sys.executable, os.path.abspath(sys.argv[0])] + list(args)
    env = dict(os.environ, **env_add) if env_add else None
    log.info("새 프로세스로 띄움: %s", " ".join(a for a in args if a.startswith("--")) or "(기본)")
    return subprocess.Popen(cmd, env=env, close_fds=True)


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "?"


def log_exc(msg):
    import logging
    logging.getLogger("pi-scan").exception(msg)


# ==================================================================== 개발용 브라우저 모드 (D-08)
_SEEN = [time.monotonic()]       # 브라우저 화면의 마지막 요청 시각
BROWSER_IDLE = 300.0             # 브라우저 탭을 닫고 이만큼 요청이 없으면 끝냄(숨긴 탭은 타이머가 1분에 한 번까지 느려질 수 있어 넉넉히)


def _browser_idle_exit(api, srv, idle: float = None, tick: float = 15.0):
    """브라우저 화면만 쓰는 경우(D-172): 탭을 닫으면 프로그램이 뒤에 남지 않게, 요청이 끊기고 검사·암호화가 없으면 끝낸다."""
    idle = BROWSER_IDLE if idle is None else idle
    while True:
        time.sleep(tick)
        busy = api._scanner.running or api._enc_running() or api._tidy.running
        if not busy and time.monotonic() - _SEEN[0] > idle:
            log.info("브라우저 화면: %d초 동안 요청이 없어 끝냄", int(idle))
            try:
                api._shutdown()
            finally:
                srv.shutdown()
            return


def run_browser(port=0, open_browser=True):
    import webbrowser
    api = Api("browser")
    token = secrets.token_urlsafe(16)
    ctypes = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
              ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
    files = {"/" + n: n for n in os.listdir(UI_DIR) if os.path.splitext(n)[1] in ctypes}       # 화면 폴더에 있는 것만 준다
    files["/"] = "index.html"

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
            _SEEN[0] = time.monotonic()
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
            self._send(200, json.dumps(res, ensure_ascii=False, default=jsonable).encode())

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    if open_browser and not port:             # 개발용(포트 지정·브라우저 안 엶)은 끝내지 않고 계속 실행
        threading.Thread(target=_browser_idle_exit, args=(api, srv), daemon=True, name="pi-scan-idle").start()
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
    """빌드 점검용: 화면 없이 검사해 요약을 JSON으로 저장 (build.bat이 묶음 OCR 동작을 확인)."""
    sc = Scanner()
    sc.start(paths, cfg.load())
    sc.wait()
    data = {"summary": sc.summary(), "files": [{k: f[k] for k in ("name", "status", "message", "counts")} for f in sc.files]}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def main():
    setup_logging()
    startwatch.install_excepthooks()
    args = sys.argv[1:]
    if "--selftest" in args:
        i = args.index("--selftest")
        return selftest(args[i + 2:], args[i + 1])
    if "--browser" in args or not run_desktop():
        port = int(args[args.index("--port") + 1]) if "--port" in args else 0
        run_browser(port, "--no-open" not in args)


if __name__ == "__main__":
    main()
