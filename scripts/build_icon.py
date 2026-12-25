"""src/ui/resources/ekle_icon.svg -> ekle_icon.png (256) + ekle.ico (16..256).

Qt ile Pillow aynı süreçte yüklenince Windows'ta çöküyor (DLL çakışması); bu yüzden
SVG Qt ile bir alt süreçte PNG'ye, PNG Pillow ile ICO'ya çevrilir.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

RES = Path(__file__).resolve().parents[1] / "src" / "ui" / "resources"
BIG = RES / "_ekle_icon_512.png"

_QT_RENDER = r"""
import sys
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication, QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer
app = QGuiApplication(sys.argv)
img = QImage(512, 512, QImage.Format.Format_ARGB32)
img.fill(Qt.GlobalColor.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
QSvgRenderer(sys.argv[1]).render(p)
p.end()
sys.exit(0 if img.save(sys.argv[2]) else 1)
"""


def main() -> None:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR=r"C:\Windows\Fonts")
    subprocess.run([sys.executable, "-c", _QT_RENDER, str(RES / "ekle_icon.svg"), str(BIG)], env=env, check=True)

    from PIL import Image

    # Platin klasör logosu yazısızdır; "EKLE" adı kenar menüde logonun yanında yazılır.
    big = Image.open(BIG).convert("RGBA")
    big.resize((256, 256), Image.LANCZOS).save(RES / "ekle_icon.png")
    big.save(RES / "ekle.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    BIG.unlink()
    print("ok:", RES / "ekle_icon.png", RES / "ekle.ico")


if __name__ == "__main__":
    main()
