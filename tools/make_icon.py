"""앱 아이콘(installer/pi-scan.ico) 생성 — 방패 + 돋보기."""
import sys
import os
from PIL import Image, ImageDraw

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
shield = [(128, 12), (24, 50), (24, 128), (40, 180), (80, 222), (128, 246), (176, 222), (216, 180), (232, 128), (232, 50)]
d.polygon(shield, fill=(19, 48, 74, 255), outline=(62, 224, 196, 255), width=12)
d.ellipse((76, 72, 160, 156), outline=(62, 224, 196, 255), width=16)
d.line((148, 146, 190, 188), fill=(62, 224, 196, 255), width=20)
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "installer", "pi-scan.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(out)
