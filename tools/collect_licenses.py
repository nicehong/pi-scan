"""설치된 패키지의 라이선스 파일을 dist 의 licenses/packages 로 복사 (설계서 11장 고지 의무)."""
import os
import shutil
import sys
from importlib import metadata

PKGS = ["pywebview", "openpyxl", "xlrd", "pypdfium2", "olefile", "pytesseract", "Pillow", "charset-normalizer",
        "pythonnet", "bottle", "proxy_tools", "et_xmlfile", "clr_loader", "cffi", "pycparser", "typing_extensions"]
out = os.path.join(sys.argv[1] if len(sys.argv) > 1 else "dist/PI-SCAN", "licenses", "packages")
os.makedirs(out, exist_ok=True)
for name in PKGS:
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        continue
    files = [f for f in (dist.files or []) if any(k in f.name.upper() for k in ("LICENSE", "LICENCE", "COPYING", "NOTICE"))]
    for f in files:
        src = f.locate()
        if os.path.isfile(src):
            shutil.copy(src, os.path.join(out, f"{name}-{dist.version}-{f.name}"))
    print(f"{name} {dist.version}: {len(files)}개")
