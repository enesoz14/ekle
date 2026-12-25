"""MCP kullanım rehberi: yapay zekâ uygulaması bağlanınca "nasıl kullanılır, ne yazılır" sayfası.

Bağlantı kurulduğunda kendiliğinden açılır (Ayarlar ▸ "MCP olarak kur" ve kurulum sihirbazı); sonradan
Ayarlar ▸ "Nasıl kullanılır?" ile yeniden açılabilir. Yalnız metin gösterir ve örnek cümleyi panoya kopyalar.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src import plat

#: Ekranda izin verilen en büyük pencere (1280×720 ekranlara sığsın).
EN_GENIS = 900
EN_YUKSEK = 680

BASLIK = "Yapay zekâ ile nasıl kullanılır?"

GIRIS = ("Bağladıktan sonra düğmelere basmak yerine ne istediğinizi yapay zekâya yazarsınız; "
         "işi EKLE bilgisayarınızda yapar.")

#: (başlık, açıklama, kopyalanabilir örnek cümle ya da "")
ADIMLAR = (
    ("Dosyaları gösterin",
     "Dilekçenin ve belge klasörünün yolunu yazın. Yolu almak için dosyaya sağ tıklayıp "
     "“Yol olarak kopyala” deyin.",
     "EKLE ile şu dilekçeyi ve belge klasörünü aç, ekleri eşleştir.\n"
     "Dilekçe: (dilekçenin yolunu yapıştırın)\n"
     "Klasör: (klasörün yolunu yapıştırın)"),
    ("Onay verin",
     "EKLE'nin onay penceresi açılır; okuyup onaylayın. Açılmazsa aşağıdaki cümleyi yazın. Onay her dava için "
     "ayrı verilir. Onaylamazsanız yapay zekâ belgelerin içeriğini göremez.",
     "EKLE onay penceresini aç."),
    ("Eşleştirmeyi kontrol edin",
     "Hangi ekin hangi belge olduğunu sorun, yanlış olanı yazarak düzeltin.",
     "Hangi eke hangi belgeyi koyduğunu listele, emin olmadıklarını bana sor."),
    ("İsterseniz düzeltme ve çeviri isteyin",
     "Gerekmiyorsa bu adımı atlayın.",
     "Dilekçedeki ek numaralarını düzelt, yabancı dildeki belgeleri Türkçeye çevir."),
    ("Dosyaları alın",
     "Hazır PDF'ler bilgisayarınıza kaydedilir. Sunmadan önce mutlaka kontrol edin.",
     "Ekleri UYAP'a uygun olarak dışa aktar ve hangi klasöre kaydettiğini söyle."),
)

GIZLILIK = ("Gizlilik: yapay zekâ uygulamanız internet üzerinden çalışıyorsa, onayınızdan sonra okuduğu belge "
            "metinleri bilgisayarınızdan çıkar.")
#: Mac'te ilk adımın açıklaması (Finder'da "Yol olarak kopyala" yoktur).
MAC_YOL_ACIKLAMASI = ("Dilekçenin ve belge klasörünün yolunu yazın. Yolu almak için dosyaya sağ tıklayın, "
                      "Option (⌥) tuşunu basılı tutun ve “Yol Adı Olarak Kopyala”yı seçin.")


def adimlar() -> tuple:
    """Bu bilgisayara göre adımlar (yalnız ilk açıklama platforma bağlıdır)."""
    if not plat.mac_mu():
        return ADIMLAR
    baslik, _aciklama, ornek = ADIMLAR[0]
    return ((baslik, MAC_YOL_ACIKLAMASI, ornek),) + ADIMLAR[1:]


TEKRAR = "Bu sayfayı Ayarlar ▸ “Nasıl kullanılır?” ile yeniden açabilirsiniz."


def baglandi_metni(adlar: str) -> str:
    """Bağlantı yeni kurulduysa en üstte gösterilen satır."""
    nasil = " (⌘Q ile)" if plat.mac_mu() else ""
    return (f"{adlar} bağlandı. Önce bu uygulamayı tamamen kapatıp{nasil} yeniden açın; "
            "EKLE ancak ondan sonra görünür.")


class McpKullanimDialog(QDialog):
    """Kullanım rehberi. `adlar` verilirse "bağlandı, yeniden başlatın" satırı da gösterilir."""

    def __init__(self, parent: Optional[QWidget] = None, adlar: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(BASLIK)
        self.setModal(True)
        self.setMinimumSize(560, 460)
        self.setMaximumSize(EN_GENIS, EN_YUKSEK)
        self.resize(700, 660)

        kok = QVBoxLayout(self)
        icerik = QWidget(self)
        govde = QVBoxLayout(icerik)
        govde.setSpacing(10)

        self.baglandi_etiketi = _paragraf(baglandi_metni(adlar) if adlar else "", kalin=True)
        self.baglandi_etiketi.setVisible(bool(adlar))
        govde.addWidget(self.baglandi_etiketi)
        govde.addWidget(_paragraf(GIRIS))

        self.kopyala_dugmeleri: list[QPushButton] = []
        for sira, (baslik, aciklama, ornek) in enumerate(adimlar(), start=1):
            govde.addWidget(_paragraf(f"{sira}. {baslik}", kalin=True))
            govde.addWidget(_paragraf(aciklama))
            govde.addWidget(self._ornek(ornek))
        govde.addStretch(1)

        self.kaydirma = QScrollArea(self)
        self.kaydirma.setWidgetResizable(True)
        self.kaydirma.setFrameShape(QFrame.Shape.NoFrame)
        self.kaydirma.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.kaydirma.setWidget(icerik)
        kok.addWidget(self.kaydirma, 1)

        kok.addWidget(_paragraf(GIZLILIK))
        alt = QHBoxLayout()
        alt.addWidget(_paragraf(TEKRAR), 1)
        self.tamam_btn = QPushButton("Anladım", self)
        self.tamam_btn.setObjectName("primary")
        self.tamam_btn.setDefault(True)
        self.tamam_btn.clicked.connect(self.accept)
        alt.addWidget(self.tamam_btn)
        kok.addLayout(alt)

    def _ornek(self, metin: str) -> QFrame:
        """Yapay zekâya yazılacak örnek cümle kutusu ve "Kopyala" düğmesi."""
        kutu = QFrame(self)
        kutu.setObjectName("mcpOrnek")
        kutu.setStyleSheet("QFrame#mcpOrnek { background: #FFFFFF; border: 1px solid #C3C8D0; border-radius: 10px; }")
        satir = QHBoxLayout(kutu)
        satir.addWidget(_paragraf(metin), 1)
        dugme = QPushButton("Kopyala", kutu)
        dugme.setAutoDefault(False)
        dugme.clicked.connect(lambda _=False, m=metin, d=dugme: self._kopyala(m, d))
        satir.addWidget(dugme, 0, Qt.AlignmentFlag.AlignTop)
        self.kopyala_dugmeleri.append(dugme)
        return kutu

    def _kopyala(self, metin: str, dugme: QPushButton) -> None:
        """Örneği panoya koyar; yalnız son kopyalanan düğme "Kopyalandı" yazar."""
        QApplication.clipboard().setText(metin)
        for d in self.kopyala_dugmeleri:
            d.setText("Kopyalandı" if d is dugme else "Kopyala")

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt adı)
        """Uzun metinlere rağmen ipucu boyutu ekran sınırını aşmasın."""
        ipucu = super().sizeHint()
        return QSize(min(ipucu.width(), EN_GENIS), min(ipucu.height(), EN_YUKSEK))


def _paragraf(metin: str, kalin: bool = False) -> QLabel:
    etiket = QLabel(metin)
    etiket.setTextFormat(Qt.TextFormat.PlainText)
    etiket.setWordWrap(True)
    etiket.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if kalin:
        tip = etiket.font()
        tip.setBold(True)
        etiket.setFont(tip)
    return etiket
