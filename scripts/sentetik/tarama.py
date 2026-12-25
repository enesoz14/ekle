"""Tarama efekti: metinli PDF'i "taranmış" görüntü PDF'ine çevirir (metin katmanı kalmaz).

Adımlar (sayfa başına): 150 dpi'de görüntüye çevir -> hafif eğ (2-5 derece, rastgele yön) -> gürültü + hafif bulanıklık ->
JPEG sıkıştırma -> görüntüyü tek tam sayfa resim olarak yeni PDF'e koy. Tohumla (seed) tekrarlanabilir.

Kullanım (kitaplık): ``from scripts.sentetik.tarama import scan_pdf``; ``scan_pdf(src, dst, dpi=150, seed=1)``.
Komut satırı: .venv\\Scripts\\python.exe scripts\\sentetik\\tarama.py <giriş.pdf> <çıkış.pdf> [--dpi 150] [--skew 3.5]
"""
from __future__ import annotations

import io
import random
import sys
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter


def scan_page_image(img: Image.Image, rnd: random.Random, skew: float | None = None, noise: float = 6.0,
                    blur: float = 0.6, jpeg_quality: int = 70) -> bytes:
    """Tek sayfa görüntüsüne tarama efekti uygular; JPEG baytları döner."""
    img = img.convert("L")
    angle = skew if skew is not None else rnd.choice([-1, 1]) * rnd.uniform(2.0, 5.0)
    if angle:
        img = img.rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=255)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img, dtype=np.float32)
    nrng = np.random.default_rng(rnd.randrange(1 << 30))
    arr = arr + nrng.normal(0, noise, arr.shape)
    # kenarlarda hafif gölge (tarayıcı kapağı)
    h, w = arr.shape
    shade = np.linspace(0, 10, 25)
    arr[:, :25] -= shade[::-1][None, :]
    arr[:, -25:] -= shade[None, :]
    img = Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=jpeg_quality)
    return buf.getvalue()


def scan_pdf(src: Path, dst: Path, dpi: int = 150, seed: int = 1, skew: float | None = None) -> Path:
    """``src`` PDF'ini taranmış görünümlü, metin katmanı olmayan ``dst`` PDF'ine çevirir."""
    rnd = random.Random(seed)
    out = pymupdf.open()
    with pymupdf.open(str(src)) as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
            img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            data = scan_page_image(img, rnd, skew=skew)
            new = out.new_page(width=page.rect.width, height=page.rect.height)
            new.insert_image(new.rect, stream=data)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    out.save(str(dst), garbage=3, deflate=True)
    out.close()
    return Path(dst)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = dict(zip(sys.argv[1:], sys.argv[2:]))
    scan_pdf(Path(args[0]), Path(args[1]), dpi=int(opts.get("--dpi", 150)),
             skew=float(opts["--skew"]) if "--skew" in opts else None)


if __name__ == "__main__":
    main()
