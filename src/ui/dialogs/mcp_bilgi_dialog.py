"""MCP bilgi penceresi (5.4): yapay zekâ uygulamasıyla kullanmanın avantaj ve dezavantajları.

Metinler `src/yasal_metinler.py`'den gelir; bu modül yalnız yerleşim yapar.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QDialog, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src import yasal_metinler

#: Ekranda izin verilen en büyük pencere (1280×720 ekranlara sığsın).
EN_GENIS = 900
EN_YUKSEK = 680


class McpBilgiDialog(QDialog):
    """Bilgilendirme penceresi: tek düğmeyle kapanır."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(yasal_metinler.MCP_BILGI_BASLIK)
        self.setModal(True)
        self.setMinimumSize(560, 480)
        self.setMaximumSize(EN_GENIS, EN_YUKSEK)
        self.resize(640, 600)

        kok = QVBoxLayout(self)

        icerik = QWidget(self)
        icerik_kok = QVBoxLayout(icerik)

        icerik_kok.addWidget(_baslik(yasal_metinler.MCP_BILGI_BASLIK))
        icerik_kok.addWidget(_paragraf(yasal_metinler.MCP_BILGI_GIRIS))

        icerik_kok.addWidget(_baslik("Avantajlar"))
        for madde in yasal_metinler.MCP_AVANTAJLAR:
            icerik_kok.addWidget(_paragraf(f"• {madde}"))

        icerik_kok.addWidget(_baslik("Dezavantajlar"))
        for madde in yasal_metinler.MCP_DEZAVANTAJLAR:
            icerik_kok.addWidget(_paragraf(f"• {madde}"))
        icerik_kok.addStretch(1)

        self.kaydirma = QScrollArea(self)
        self.kaydirma.setWidgetResizable(True)
        self.kaydirma.setWidget(icerik)
        kok.addWidget(self.kaydirma, 1)

        self.not_etiketi = _paragraf(yasal_metinler.MCP_BILGI_NOTU)
        kok.addWidget(self.not_etiketi)

        self.tamam_btn = QPushButton("Anladım", self)
        self.tamam_btn.clicked.connect(self.accept)
        kok.addWidget(self.tamam_btn)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt adı)
        """Uzun metinlere rağmen ipucu boyutu ekran sınırını aşmasın."""
        ipucu = super().sizeHint()
        return QSize(min(ipucu.width(), EN_GENIS), min(ipucu.height(), EN_YUKSEK))


def _baslik(metin: str) -> QLabel:
    etiket = QLabel(metin)
    tip = etiket.font()
    tip.setBold(True)
    etiket.setFont(tip)
    etiket.setWordWrap(True)
    return etiket


def _paragraf(metin: str) -> QLabel:
    """Kaydırılabilir, seçilebilir metin etiketi (satır sonuna göre sarar)."""
    etiket = QLabel(metin)
    etiket.setWordWrap(True)
    etiket.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return etiket
