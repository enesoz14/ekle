"""EKLE Hakkında: sürüm, telif, lisans, kaynak kodu adresi ve açılıştaki güncelleme denetimi ayarı.

Sol çubuğun altındaki sürüm yazısından açılır. Lisans metni ve bileşen listesi aynı pencerede gösterilir.
"""

from __future__ import annotations

import logging
from typing import Optional

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QDesktopServices, QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout,
    QWidget,
)

from src import ayarlar, plat
from src.plat import sistem
from src.plat.yollar import kaynak_yolu
from src.ui import style
from src.version import APP_VERSION, GUNCELLEME_DEPOSU

log = logging.getLogger("ekle.ui")

#: Ekranda izin verilen en büyük pencere (1280×693 alana sığsın).
EN_GENIS = 760
EN_YUKSEK = 640
GENISLIK = 620       # ilk sayfanın eni; boyu içeriğe göre

BASLIK = "EKLE Hakkında"
TELIF = "© 2026 Enes Özhan"
LISANS_OZETI = ("EKLE özgür yazılımdır. GNU AGPL sürüm 3 ya da sonrası altında kullanabilir, inceleyebilir, "
                "değiştirebilir ve aynı lisansla paylaşabilirsiniz. Program hiçbir garanti olmadan sunulur.")
KAYNAK_ADRESI = f"https://github.com/{GUNCELLEME_DEPOSU}"
DENETIM_METNI = "Açılışta yeni sürüm var mı diye bak"

#: (düğme yazısı, dosya adı, dosya yoksa gösterilen cümle)
LISANS_DOSYASI = ("Lisans metni", "LICENSE", "Lisans metni dosyası bu kurulumda bulunamadı.")
BILESEN_DOSYASI = ("Kullanılan bileşenler", "UCUNCU_TARAF_LISANSLARI.txt",
                   "Kullanılan bileşenlerin listesi bu kurulumda bulunamadı.")


MAC_SURUM_METNI = ("Yeni sürüm: EKLE Mac'te kendini güncellemez. Yeni dosyayı yukarıdaki adresten indirip "
                   "eskisinin üzerine sürükleyin.")


def dosya_metni(ad: str, yoksa: str) -> str:
    try:
        return kaynak_yolu(ad).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        log.warning("Lisans dosyası okunamadı: %s", ad, exc_info=True)
        return yoksa


def _paragraf(metin: str, ad: str = "") -> QLabel:
    etiket = QLabel(metin)
    etiket.setWordWrap(True)
    if ad:
        etiket.setObjectName(ad)
    return etiket


class HakkindaDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(BASLIK)
        self.setModal(True)
        self.setMinimumWidth(520)
        self.setMaximumSize(EN_GENIS, EN_YUKSEK)

        kok = QVBoxLayout(self)
        kok.setContentsMargins(20, 18, 20, 16)
        kok.setSpacing(12)
        self.sayfalar = QStackedWidget()
        kok.addWidget(self.sayfalar, 1)

        # ---- 1. sayfa: bilgiler
        bilgi = QWidget()
        bl = QVBoxLayout(bilgi)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        bl.addWidget(_paragraf(f"EKLE {APP_VERSION}", "title"))
        bl.addWidget(_paragraf(TELIF, "muted"))
        bl.addWidget(_paragraf(LISANS_OZETI))
        bl.addWidget(_paragraf("Kaynak kodu", "sectionTitle"))
        self.kaynak = _paragraf(f'<a href="{KAYNAK_ADRESI}" style="color: {style.TEXT};">{KAYNAK_ADRESI}</a>')
        self.kaynak.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.kaynak.linkActivated.connect(self.kaynagi_ac)
        bl.addWidget(self.kaynak)
        dugmeler = QHBoxLayout()
        dugmeler.setSpacing(8)
        self.lisans_btn = QPushButton(LISANS_DOSYASI[0])
        self.bilesen_btn = QPushButton(BILESEN_DOSYASI[0])
        for dugme, dosya in ((self.lisans_btn, LISANS_DOSYASI), (self.bilesen_btn, BILESEN_DOSYASI)):
            dugme.setAutoDefault(False)
            dugme.setCursor(Qt.CursorShape.PointingHandCursor)
            dugme.clicked.connect(lambda _=False, d=dosya: self.metni_goster(d))
            dugmeler.addWidget(dugme)
        dugmeler.addStretch(1)
        bl.addLayout(dugmeler)
        bl.addSpacing(6)
        self.denetim_kutusu = QCheckBox(DENETIM_METNI)
        self.denetim_kutusu.setChecked(ayarlar.guncelleme_denetimi_acik())
        self.denetim_kutusu.toggled.connect(self._denetimi_kaydet)
        bl.addWidget(self.denetim_kutusu)
        if not sistem.guncelleme_destekleniyor():        # kendini güncellemeyen platformda ayar anlamsız
            self.denetim_kutusu.hide()
        if plat.mac_mu():
            bl.addWidget(_paragraf(MAC_SURUM_METNI, "muted"))
        bl.addStretch(1)
        self.sayfalar.addWidget(bilgi)

        # ---- 2. sayfa: lisans / bileşen metni
        okuma = QWidget()
        ol = QVBoxLayout(okuma)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(8)
        self.metin_basligi = _paragraf("", "sectionTitle")
        ol.addWidget(self.metin_basligi)
        self.metin = QPlainTextEdit()
        self.metin.setReadOnly(True)
        ol.addWidget(self.metin, 1)
        self.sayfalar.addWidget(okuma)

        alt = QHBoxLayout()
        self.geri_btn = QPushButton("Geri")
        self.geri_btn.setAutoDefault(False)
        self.geri_btn.setVisible(False)
        self.geri_btn.clicked.connect(self.geri)
        alt.addWidget(self.geri_btn)
        alt.addStretch(1)
        self.kapat_btn = QPushButton("Kapat")
        self.kapat_btn.setObjectName("primary")
        self.kapat_btn.setDefault(True)
        self.kapat_btn.clicked.connect(self.accept)
        alt.addWidget(self.kapat_btn)
        kok.addLayout(alt)
        self.resize(GENISLIK, self._ilk_sayfa_boyu())

    def metni_goster(self, dosya: tuple[str, str, str]) -> None:
        baslik, ad, yoksa = dosya
        self.metin_basligi.setText(baslik)
        self.metin.setPlainText(dosya_metni(ad, yoksa))
        self.sayfalar.setCurrentIndex(1)
        self.geri_btn.setVisible(True)
        self.resize(EN_GENIS, self._en_yuksek())     # uzun metin için pencere büyür
        self._ekrana_al()
        self.metin.setFocus()

    def geri(self) -> None:
        self.sayfalar.setCurrentIndex(0)
        self.geri_btn.setVisible(False)
        self.resize(GENISLIK, self._ilk_sayfa_boyu())

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if self.sayfalar.currentIndex() == 0:        # yazı tipi ve biçem uygulandıktan sonraki gerçek boy
            self.resize(GENISLIK, self._ilk_sayfa_boyu())

    def _ilk_sayfa_boyu(self) -> int:
        self.ensurePolished()
        kok = self.layout()
        kenar = kok.contentsMargins()
        yerlesim = self.sayfalar.widget(0).layout()
        for i in range(yerlesim.count()):
            if yerlesim.itemAt(i).widget() is not None:
                yerlesim.itemAt(i).widget().ensurePolished()
        yerlesim.invalidate()
        sayfa = yerlesim.totalHeightForWidth(GENISLIK - kenar.left() - kenar.right())
        return sayfa + kenar.top() + kenar.bottom() + kok.spacing() + self.kapat_btn.sizeHint().height()

    def _en_yuksek(self) -> int:
        ekran = self.screen()
        boy = ekran.availableGeometry().height() - 60 if ekran is not None else EN_YUKSEK
        return min(EN_YUKSEK, boy)

    def _ekrana_al(self) -> None:
        """Büyüyen pencerenin altındaki düğmeler ekranın dışında kalmasın."""
        ekran = self.screen()
        if ekran is None or not self.isVisible():
            return
        alan, cerceve = ekran.availableGeometry(), self.frameGeometry()
        self.move(max(alan.left(), min(cerceve.x(), alan.right() + 1 - cerceve.width())),
                  max(alan.top(), min(cerceve.y(), alan.bottom() + 1 - cerceve.height())))

    def kaynagi_ac(self, adres: str) -> None:
        """Adresi tarayıcıda açar; açılamazsa panoya kopyalar (geri bildirimdeki yol)."""
        if QDesktopServices.openUrl(QUrl(adres, QUrl.ParsingMode.StrictMode)):
            return
        QGuiApplication.clipboard().setText(adres)
        QMessageBox.information(self, BASLIK, "Tarayıcı açılamadı. Adres panoya kopyalandı; "
                                "tarayıcınıza yapıştırabilirsiniz.")

    def _denetimi_kaydet(self, acik: bool) -> None:
        try:
            ayarlar.yaz("guncelleme_denetimi", bool(acik))
        except OSError:
            log.warning("Güncelleme denetimi ayarı kaydedilemedi", exc_info=True)
            QMessageBox.warning(self, BASLIK, "Ayar kaydedilemedi. Program bir sonraki açılışta eski ayarı kullanır.")
