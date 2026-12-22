"""보조 프로그램을 부를 때 검은 명령 창이 잠깐 뜨지 않게 한다 (D-205, 사용자 제보 2026-12-22).

우리가 직접 부르는 곳(7-Zip·Tesseract 확인·디스크 종류)은 창 숨김을 줬지만 라이브러리 안에서 부르는 곳이 빠져 있었다:
- pytesseract 는 글자 인식을 처음 할 때 'tesseract --version' 을 창 숨김 없이 부른다 (검사 작업자마다 한 번)
- Python 의 platform 은 WMI 를 못 쓰는 PC 에서 'cmd /c ver' 를 부른다
부르는 곳마다 고치면 또 빠지므로, 창이 없는 프로그램으로 돌 때는 subprocess 의 기본값을 '창 없음'으로 바꾼다.
명령 창에서 돌릴 때(개발·시험)는 자식이 그 창을 함께 써서 새 창이 뜨지 않으므로 그대로 둔다.
"""
import os
import subprocess

NO_WINDOW = 0x08000000                        # CREATE_NO_WINDOW — 창 프로그램(탐색기 등)에는 영향이 없음
_OWN = 0x00000010 | 0x00000008                # 부르는 쪽이 새 콘솔·콘솔 분리를 골랐으면(함께 쓸 수 없음) 그대로 둠
_FLAGS_POS = 13                               # Popen.__init__(self, args, …) 에서 creationflags 의 자리(self 제외)


def needed() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        return not ctypes.windll.kernel32.GetConsoleWindow()
    except Exception:
        return True


def install(popen=subprocess.Popen) -> None:
    if getattr(popen, "_piscan_quiet", False):
        return
    real = popen.__init__

    def init(self, *a, **k):
        if len(a) <= _FLAGS_POS:
            f = k.get("creationflags") or 0
            if not f & _OWN:
                k["creationflags"] = f | NO_WINDOW
        real(self, *a, **k)
    popen.__init__ = init
    popen._piscan_quiet = True


if needed():
    install()
