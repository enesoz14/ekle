"""PDF sayfalarını QImage'a çizen yardımcılar (pymupdf)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pymupdf
from PyQt6.QtGui import QImage

from src.models.schemas import ExportConfig
from src.pdf_engine import translator_stamper as ts

# Kullanıcıya istisna metni / dosya yolu gösterilmez; ayrıntı yalnız günlüktedir.
CIZIM_HATASI = "Sayfa görüntülenemedi.\nDosya taşınmış, silinmiş ya da\nbozuk olabilir."


def _pix_to_image(pix: "pymupdf.Pixmap") -> QImage:
    fmt = QImage.Format.Format_RGBA8888 if pix.alpha else QImage.Format.Format_RGB888
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt)
    return img.copy()  # samples tamponundan bağımsız kopya


def render_page(pdf: Path, page_index: int, width_px: int, stamp: Optional[str] = None,
                cfg: Optional[ExportConfig] = None) -> QImage:
    """``width_px`` genişliğinde sayfa görüntüsü. ``stamp`` doluysa damgalı (ölçekli) sürüm çizilir."""
    width_px = max(int(width_px), 80)
    doc = pymupdf.open(str(pdf))
    stamped = None
    try:
        if not (0 <= page_index < len(doc)):
            raise IndexError(f"Sayfa yok: {page_index + 1}")
        src = doc
        idx = page_index
        if stamp:
            cfg = cfg or ExportConfig(output_dir=Path("."))
            stamped = ts.stamp_pages(doc, page_index, page_index, stamp, cfg)
            src, idx = stamped, 0
        page = src[idx]
        zoom = width_px / max(page.rect.width, 1.0)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return _pix_to_image(pix)
    finally:
        if stamped is not None:
            stamped.close()
        doc.close()
