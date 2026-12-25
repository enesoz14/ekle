"""Ana penceredeki bilgi şeridi: dilekçe analizinden çıkan BİLGİ amaçlı notlar (soru sormaz, işi durdurmaz).

Hangi uyarılar: ``PetitionAnalysis.info_notes`` (numaralandırma sorusunu tetiklemeyen tüm türler: okunmayan Word
bölgesi, aynı belgeye iki numara, listede/metinde eksik atıf, tablo-metin çelişkisi, Delil dizisi uyarıları).
Not yoksa şerit gizlidir. Başlık "N bilgi notu", altında madde madde mesajlar; × ile kapatılır. Alçak pencerede
(``kucuk_ayarla``) tek satırdır: başlık, ilk notun başı ve "Tümünü göster".
Renkler QSS'te (``style.QSS``: ``bilgiSeridi*``) sabit sarı/uyarı tonudur; açık/koyu sistem temasından bağımsız okunur.
"""

from __future__ import annotations

from typing import Iterable, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

#: Gövde alanının en çok gösterdiği satır sayısı (fazlası kaydırılır): pencere en küçük boyutunu büyütmez.
EN_COK_SATIR = 3


def sade_mesajlar(notlar: Iterable) -> list[str]:
    """``ConsistencyIssue`` listesinden tek satırlık, tekrarsız mesajlar (boşlar atılır)."""
    gorulen: set[str] = set()
    out: list[str] = []
    for n in notlar:
        m = " ".join(str(getattr(n, "message", n) or "").split())
        if m and m not in gorulen:
            gorulen.add(m)
            out.append(m)
    return out


class BilgiSeridi(QFrame):
    """Sarı bilgi şeridi. ``notlari_goster(mesajlar)`` ile doldurulur; boş liste şeridi gizler."""

    kapatildi = pyqtSignal()
    boyutDegisti = pyqtSignal()  # şeridin yeri değişti: ana pencere ekrana sığmayı yeniden denetler
    eylem = pyqtSignal()        # `bildir` ile eklenen eylem düğmesi

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("bilgiSeridi")
        self._mesajlar: list[str] = []
        self._kucuk = False             # alçak pencere: notlar tek satıra iner
        self._acik = False              # ... kullanıcı "Tümünü göster" dedi
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 8, 8)
        lay.setSpacing(2)
        ust = QHBoxLayout()
        ust.setSpacing(6)
        self.baslik = QLabel("")
        self.baslik.setObjectName("bilgiSeridiBaslik")
        ust.addWidget(self.baslik, 1)
        self.ozet = QLabel("")          # yalnız tek satırlık biçimde: ilk notun başı
        self.ozet.setObjectName("bilgiSeridiMetin")
        self.ozet.setTextFormat(Qt.TextFormat.PlainText)
        self.ozet.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ust.addWidget(self.ozet, 1)
        self.ac_btn = QPushButton("")
        self.ac_btn.setObjectName("bilgiSeridiAc")
        self.ac_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ac_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ac_btn.clicked.connect(self._ac_kapa)
        ust.addWidget(self.ac_btn)
        self._ust = ust
        self.kapat_btn = QPushButton("×")
        self.kapat_btn.setObjectName("bilgiSeridiKapat")
        self.kapat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.kapat_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.kapat_btn.setToolTip("Bu bilgi notlarını kapat")
        self.kapat_btn.clicked.connect(self._kapat)
        ust.addWidget(self.kapat_btn)
        lay.addLayout(ust)
        self.metin = QLabel("")
        self.metin.setObjectName("bilgiSeridiMetin")
        self.metin.setWordWrap(True)
        self.metin.setTextFormat(Qt.TextFormat.PlainText)
        self.metin.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.metin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self.govde = QScrollArea()
        self.govde.setObjectName("bilgiSeridiGovde")
        self.govde.setWidgetResizable(True)
        self.govde.setFrameShape(QFrame.Shape.NoFrame)
        self.govde.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.govde.setWidget(self.metin)
        lay.addWidget(self.govde)
        self.eylem_btn = QPushButton("")
        self.eylem_btn.setObjectName("soft")
        self.eylem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eylem_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.eylem_btn.setVisible(False)
        self.eylem_btn.clicked.connect(self.eylem.emit)
        lay.addWidget(self.eylem_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.sure = QTimer(self)          # kendiliğinden kapanma
        self.sure.setSingleShot(True)
        self.sure.timeout.connect(self.gizle)
        self._bicimle()
        self.setVisible(False)

    def bildir(self, baslik: str, metin: str, eylem: str = "", sure_ms: int = 0) -> None:
        """Kısa bildirim (şeridin aynı görünümü): başlık, tek metin, isteğe bağlı düğme ve kendiliğinden kapanma."""
        self._mesajlar = [metin]
        self.baslik.setText(baslik)
        self.metin.setText(metin)
        self.eylem_btn.setText(eylem)
        self.eylem_btn.setVisible(bool(eylem))
        self._yuksekligi_ayarla()
        self.setVisible(True)
        self.sure.stop()
        if sure_ms:
            self.sure.start(sure_ms)

    # ------------------------------------------------------------------ içerik
    def mesajlar(self) -> list[str]:
        return list(self._mesajlar)

    def notlari_goster(self, mesajlar: Iterable[str]) -> None:
        """Mesaj yoksa şerit gizlenir; varsa başlık ve maddeler yazılır ve şerit görünür olur."""
        self._mesajlar = [m for m in mesajlar if m]
        if not self._mesajlar:
            self.gizle()
            return
        self.baslik.setText(f"{len(self._mesajlar)} bilgi notu")
        self.metin.setText("\n".join(f"• {m}" for m in self._mesajlar))
        self._bicimle()
        self._yuksekligi_ayarla()
        self.setVisible(True)

    def gizle(self) -> None:
        self.sure.stop()
        self._mesajlar = []
        self.setVisible(False)

    def _kapat(self) -> None:
        self.sure.stop()
        self.setVisible(False)
        self.kapatildi.emit()

    # ------------------------------------------------------------------ tek satırlık biçim
    def kucuk_ayarla(self, kucuk: bool) -> None:
        """Alçak pencerede notlar önizlemenin yerini almasın: şerit tek satıra iner, "Tümünü göster" ile açılır."""
        if kucuk != self._kucuk:
            self._kucuk, self._acik = kucuk, False
            self._bicimle()

    def _ac_kapa(self) -> None:
        self._acik = not self._acik
        self._bicimle()
        self._yuksekligi_ayarla()

    def _bicimle(self) -> None:
        tek = self._kucuk and not self._acik
        self.govde.setVisible(not tek)
        self.ozet.setVisible(tek)
        self.ac_btn.setText("Daralt" if self._acik else "Tümünü göster")
        self.ac_btn.setVisible(self._kucuk)
        self._ust.setStretchFactor(self.baslik, 0 if tek else 1)
        self.layout().setContentsMargins(12, 4 if tek else 6, 8, 4 if tek else 8)
        self._ozeti_yaz()

    def _ozeti_yaz(self) -> None:
        """İlk notu satıra sığdığı kadar yazar; tek not satıra tümüyle sığıyorsa "Tümünü göster" gerekmez."""
        if not (self._kucuk and not self._acik and self._mesajlar):
            return
        fm, metin = self.ozet.fontMetrics(), self._mesajlar[0]
        dugme = self.ac_btn.sizeHint().width() + self._ust.spacing()
        bos = self.ozet.width() + (0 if self.ac_btn.isHidden() else dugme)      # düğmesiz genişlik
        sigar = len(self._mesajlar) == 1 and fm.horizontalAdvance(metin) <= bos
        self.ac_btn.setVisible(not sigar)
        self.ozet.setText(metin if sigar else fm.elidedText(metin, Qt.TextElideMode.ElideRight, max(0, bos - dugme)))

    # ------------------------------------------------------------------ yerleşim
    def _yuksekligi_ayarla(self) -> None:
        """Gövde yüksekliği içeriğe göre, en çok ``EN_COK_SATIR`` satır: şerit pencerede az yer tutar, fazlası kayar."""
        fm = self.metin.fontMetrics()
        en_cok = fm.lineSpacing() * EN_COK_SATIR + 4
        def boy(g: int) -> int:
            return self.metin.heightForWidth(g) if self.metin.hasHeightForWidth() else self.metin.sizeHint().height()

        genislik = max(200, self.govde.width() if self.isVisible() else self.width() - 20)
        gerek = boy(genislik)
        sigar = gerek + 2 <= en_cok
        if not sigar:                      # çubuk yer kaplar: metin daha dar alana sarılır
            gerek = boy(genislik - self.govde.verticalScrollBar().sizeHint().width())
        # Sığan metinde çubuk hiç çıkmaz. Sarmalı QLabel'ın kendi en küçük boyu dar genişliğe göre hesaplanıp
        # tek satırlık notta bile kaydırma açıyordu; en küçük boy bu yüzden açıkça verilir.
        self.govde.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if sigar
                                              else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.metin.setMinimumHeight(max(1, gerek))
        self.govde.setFixedHeight(max(fm.lineSpacing() + 4, min(en_cok, gerek + 2)))

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if self._mesajlar:
            self._yuksekligi_ayarla()
            self._ozeti_yaz()
        self.boyutDegisti.emit()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if self._mesajlar:
            self._yuksekligi_ayarla()
            self._ozeti_yaz()
