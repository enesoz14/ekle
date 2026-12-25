"""MCP onay penceresi (5.5): dava için yapay zekâ ile metin paylaşımına onay penceresi.

Yalnız arayüz: onay KAYDETMEZ, kullanıcının seçimini ``secim`` alanında döner
(``"onayla"`` / ``"geri_cek"`` / ``None``). Onayı yazan taraf ana penceredir
(`src.mcp_server.onay` üzerinden).
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout, QWidget,
)

from src import yasal_metinler

BASLIK = "Yapay zekâ uygulamasıyla metin paylaşımı — onay"


class McpOnayDialog(QDialog):
    """Dava bazlı onay penceresi: sorumluluk reddi, kapsam ve onay durumu."""

    def __init__(self, durum: dict, dilekce_adi: str, belge_sayisi: int,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.durum = durum
        #: Kullanıcının seçimi: "onayla" / "geri_cek" / None (kapatıldı).
        self.secim: Optional[str] = None

        self.setWindowTitle(BASLIK)
        self.setModal(True)
        self.setMinimumSize(560, 420)

        kok = QVBoxLayout(self)

        baslik = QLabel(yasal_metinler.SORUMLULUK_BASLIGI)
        tip = baslik.font()
        tip.setBold(True)
        baslik.setFont(tip)
        kok.addWidget(baslik)

        self.metin = QTextBrowser(self)
        self.metin.setReadOnly(True)
        self.metin.setPlainText(yasal_metinler.SORUMLULUK_REDDI)
        kok.addWidget(self.metin, 1)

        self.kapsam = QLabel(yasal_metinler.ONAY_KAPSAMI, self)
        self.kapsam.setWordWrap(True)
        kok.addWidget(self.kapsam)

        self.ozet = QLabel(f"Dilekçe: {dilekce_adi} · {belge_sayisi} belge", self)
        kok.addWidget(self.ozet)

        self.durum_etiketi = QLabel(self._durum_metni(durum), self)
        self.durum_etiketi.setWordWrap(True)
        kok.addWidget(self.durum_etiketi)

        self.kutu = QCheckBox(yasal_metinler.ONAY_KUTUSU, self)
        kok.addWidget(self.kutu)

        dugmeler = QHBoxLayout()
        dugmeler.addStretch(1)
        self.geri_cek_btn = QPushButton("Onayı geri çek", self)
        self.geri_cek_btn.clicked.connect(self._geri_cek)
        dugmeler.addWidget(self.geri_cek_btn)
        self.onayla_btn = QPushButton("Onayla", self)
        self.onayla_btn.setEnabled(False)
        self.onayla_btn.clicked.connect(self._onayla)
        dugmeler.addWidget(self.onayla_btn)
        self.kapat_btn = QPushButton("Kapat", self)
        self.kapat_btn.clicked.connect(self.reject)
        dugmeler.addWidget(self.kapat_btn)
        kok.addLayout(dugmeler)

        self.kutu.toggled.connect(self.onayla_btn.setEnabled)
        self._gorunurluk_ayarla()

    @staticmethod
    def _durum_metni(durum: dict) -> str:
        """Onay durumunu tek cümleyle anlatır (beş hâl)."""
        kaynak = str(durum.get("onay_kaynagi") or "yok")
        if durum.get("onayli") and kaynak == "dosya":
            return f"Bu dava için onay verildi ({durum.get('onay_zamani')})."
        if kaynak == "ortam":
            return "Bu dava için onay bilgisayar yapılandırmasıyla verilmiş; buradan geri çekilemez."
        if kaynak == "yasal_metin_degisti":
            return yasal_metinler.YASAL_METIN_DEGISTI
        if kaynak == "surum_degisti":
            return "Klasördeki belgeler değiştiği için önceki onay geçersiz; yeniden onay gerekir."
        return "Bu dava için henüz onay verilmedi."

    def _gorunurluk_ayarla(self) -> None:
        """Onaylıyken kutu ve Onayla gizlenir; geri çek yalnız dosya onayında görünür."""
        onayli = bool(self.durum.get("onayli"))
        dosya_onayi = onayli and str(self.durum.get("onay_kaynagi") or "") == "dosya"
        self.geri_cek_btn.setVisible(dosya_onayi)
        for bilesen in (self.kutu, self.onayla_btn):
            bilesen.setVisible(not onayli)

    def _onayla(self) -> None:
        self.secim = "onayla"
        self.accept()

    def _geri_cek(self) -> None:
        self.secim = "geri_cek"
        self.accept()
