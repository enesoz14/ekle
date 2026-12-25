"""Ayarlar penceresi (SIRA5D): yapay zekâ uygulamaları bağlantısı ve diğer ayarlar.

Bölüm 1: `AyarlarDialog` + istemci listesi (yalnız okur; hiçbir dosyaya yazmaz, alt süreç yok).
Bölüm 2: "MCP olarak kur"/"Kaldır" (kullanıcıya değişecek dosya gösterilir; yedek `istemciler` alır).
Bölüm 3: elle ekleme metni (kopyalanabilir JSON) ve adresle bağlantı ayarı (varsayılan kapalı).

`ortam` parametresi testler için verilir: profil klasörleri sahte ortamla gösterilir, böylece
gerçek uygulama ayar dosyalarına dokunulmaz.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import Mapping, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QGroupBox, QHBoxLayout, QHeaderView,
    QFrame, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from src import ayarlar
from src.mcp_server import istemciler, kayit
from src.ui.dialogs.mcp_bilgi_dialog import McpBilgiDialog
from src.ui.dialogs.mcp_kullanim_dialog import McpKullanimDialog

#: Ekranda izin verilen en büyük pencere (1280×720 ekranlara sığsın).
EN_GENIS = 1280
EN_YUKSEK = 720
#: Açılışta tercih edilen boyut ve kullanılabilir alandan bırakılan pay (görev çubuğu + başlık çubuğu).
ACILIS_EN = 760
ACILIS_YUKSEK = 700
EKRAN_PAYI = 44

#: Durum sütununun metinleri.
DURUM_BULUNAMADI = "Bilgisayarda bulunamadı"
DURUM_OKUNAMADI = "Ayar dosyası okunamadı — elle ekleyin"
DURUM_BAGLI = "Bağlı"
DURUM_BAGLI_DEGIL = "Bağlı değil"
DURUM_KOMUTLA = "Komutla bağlanır"
DENEYSEL_EKI = " (deneysel)"

MCP_ACIKLAMA = ("EKLE'yi bilgisayarınızdaki yapay zekâ uygulamalarına bağlayabilirsiniz. "
                "Bağlantı yalnız EKLE'nin kendi kaydını ekler; uygulamanın diğer ayarlarına dokunmaz.")

ELLE_ACIKLAMA = ("Uygulamanız listede yoksa aşağıdaki yapılandırmayı uygulamanın MCP ayarlarına "
                 "kendiniz ekleyebilirsiniz.")

PENCERE_BASLIGI = "Yapay Zekâ Uygulamasına Bağla"

ONAY_BAGLI_DEGIL = "Onay, açık olan dava için verilir. Önce dilekçeyi ve ek belgeler klasörünü seçip analiz edin."

HTTP_KUTU ="Adresle bağlantıya izin ver (yalnız bu bilgisayar)"

KOPYALANDI = "Kopyalandı."


def durum_metni(satir: Mapping) -> str:
    """`istemciler.algila` satırından kullanıcıya gösterilecek durum metni."""
    if not satir.get("kurulu"):
        metin = DURUM_BULUNAMADI
    elif satir.get("ekle_kayitli") is None:
        metin = DURUM_OKUNAMADI
    elif satir.get("ekle_kayitli"):
        metin = DURUM_BAGLI
    else:
        metin = DURUM_BAGLI_DEGIL
    if satir.get("dogrulama_gerekir"):
        metin += DENEYSEL_EKI
    return metin


class AyarlarDialog(QDialog):
    """Ayarlar penceresi: uygulama listesi, elle ekleme metni ve adresle bağlantı ayarı."""

    #: Adresle bağlantı ayarı değişti (True: açıldı). Ana pencere yerel sunucuyu açar/kapatır.
    httpDegisti = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None,
                 ortam: Optional[Mapping[str, str]] = None,
                 which=None, calistir=None) -> None:
        super().__init__(parent)
        self._ortam = ortam
        self._satirlar: dict = {}       # kimlik → son `algila` satırı
        self._which = shutil.which if which is None else which
        self._calistir = subprocess.run if calistir is None else calistir
        self._claude_var = False        # `claude` komutu bulundu mu? (Claude Code satırı)
        self._onay_ozeti = None         # () -> (dava var mı, durum cümlesi); ana pencere bağlar
        self._onay_ac = None            # () -> onay penceresini açar
        self.setWindowTitle(PENCERE_BASLIGI)
        self.setMinimumSize(640, 480)
        self.setMaximumSize(EN_GENIS, EN_YUKSEK)
        self.resize(*self._acilis_boyutu())

        # D2: içerik kaydırma alanında; "Kapat" altta sabit. Böylece yazı tipi/ölçek/QSS yüzünden
        # gereken yükseklik büyüse de düğme ekran dışında kalmaz (asgari boyut içeriğe bağlı değildir).
        kok = QVBoxLayout(self)
        self.kaydirma = QScrollArea(self)
        self.kaydirma.setObjectName("ayarlarKaydirma")
        self.kaydirma.setWidgetResizable(True)
        self.kaydirma.setFrameShape(QFrame.Shape.NoFrame)
        self.kaydirma.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        icerik = QWidget(self.kaydirma)
        icerik.setObjectName("ayarlarIcerik")
        govde = QVBoxLayout(icerik)
        govde.setContentsMargins(0, 0, 6, 0)
        govde.addWidget(self._mcp_grubu(), 1)
        govde.addWidget(self._onay_grubu())
        govde.addWidget(self._elle_ekleme_grubu())
        govde.addWidget(self._adres_grubu())
        self.kaydirma.setWidget(icerik)
        kok.addWidget(self.kaydirma, 1)

        alt = QHBoxLayout()
        alt.addStretch(1)
        self.kapat_btn = QPushButton("Kapat", self)
        self.kapat_btn.clicked.connect(self.accept)
        alt.addWidget(self.kapat_btn)
        kok.addLayout(alt)

        self.yenile()

    @staticmethod
    def _acilis_boyutu() -> tuple[int, int]:
        """Açılış boyutu: tercih edilen boyut, kullanılabilir ekran alanına (görev çubuğu payıyla) sığdırılır."""
        en, yuk = ACILIS_EN, ACILIS_YUKSEK
        ekran = QApplication.primaryScreen()
        if ekran is not None:
            alan = ekran.availableGeometry()
            en = min(en, max(640, alan.width() - EKRAN_PAYI))
            yuk = min(yuk, max(480, alan.height() - EKRAN_PAYI))
        return en, min(yuk, EN_YUKSEK)

    # ---- yerleşim -------------------------------------------------------

    def _mcp_grubu(self) -> QGroupBox:
        """Yapay zekâ uygulamaları grubu: açıklama, tablo ve bilgi düğmesi."""
        grup = QGroupBox("Yapay zekâ uygulamaları (MCP)", self)
        yerlesim = QVBoxLayout(grup)

        aciklama = QLabel(MCP_ACIKLAMA, grup)
        aciklama.setWordWrap(True)
        yerlesim.addWidget(aciklama)

        self.tablo = QTableWidget(0, 2, grup)
        self.tablo.setHorizontalHeaderLabels(["Uygulama", "Durum"])
        self.tablo.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tablo.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tablo.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tablo.verticalHeader().setVisible(False)
        self.tablo.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tablo.itemSelectionChanged.connect(self._dugmeleri_guncelle)
        self.tablo.setMinimumHeight(260)             # 7 satır (6 uygulama + Claude Code) kaydırmasız görünsün
        yerlesim.addWidget(self.tablo, 1)

        dugmeler = QHBoxLayout()
        self.kur_btn = QPushButton("MCP olarak kur", grup)
        self.kur_btn.clicked.connect(lambda: self.islem("kur"))
        self.kaldir_btn = QPushButton("Kaldır", grup)
        self.kaldir_btn.clicked.connect(lambda: self.islem("kaldir"))
        dugmeler.addWidget(self.kur_btn)
        dugmeler.addWidget(self.kaldir_btn)
        dugmeler.addStretch(1)
        self.kullanim_btn = QPushButton("Nasıl kullanılır?", grup)
        self.kullanim_btn.clicked.connect(lambda: self._kullanim_goster())
        dugmeler.addWidget(self.kullanim_btn)
        self.bilgi_btn = QPushButton("ⓘ Bu nedir?", grup)
        self.bilgi_btn.clicked.connect(self._bilgi_goster)
        dugmeler.addWidget(self.bilgi_btn)
        yerlesim.addLayout(dugmeler)
        return grup

    def _onay_grubu(self) -> QGroupBox:
        """Açık dava için yapay zekâ ile metin paylaşımı onayı (eski "Dava ▾ → MCP veri onayı")."""
        grup = QGroupBox("Bu dava için veri paylaşımı onayı", self)
        yerlesim = QHBoxLayout(grup)
        self.onay_durumu = QLabel(ONAY_BAGLI_DEGIL, grup)
        self.onay_durumu.setWordWrap(True)
        yerlesim.addWidget(self.onay_durumu, 1)
        self.onay_btn = QPushButton("Onayı görüntüle / ver…", grup)
        self.onay_btn.setEnabled(False)
        self.onay_btn.clicked.connect(self._onay_tiklandi)
        yerlesim.addWidget(self.onay_btn)
        return grup

    def dava_onayi_bagla(self, ozet, ac) -> None:
        """Ana pencere bağlar: ``ozet() -> (dava var mı, durum cümlesi)``, ``ac()`` onay penceresini açar."""
        self._onay_ozeti, self._onay_ac = ozet, ac
        self._onay_yenile()

    def _onay_yenile(self) -> None:
        if self._onay_ozeti is None:
            return
        dava_var, metin = self._onay_ozeti()
        self.onay_durumu.setText(metin)
        self.onay_btn.setEnabled(bool(dava_var))

    def _onay_tiklandi(self) -> None:
        if self._onay_ac is not None:
            self._onay_ac()
            self._onay_yenile()

    def _bilgi_goster(self) -> None:
        """MCP bilgi penceresini açar."""
        McpBilgiDialog(self).exec()

    def _kullanim_goster(self, adlar: str = "") -> None:
        """Kullanım rehberini açar; `adlar` doluysa "bağlandı, yeniden başlatın" satırı da görünür."""
        McpKullanimDialog(self, adlar).exec()

    def _elle_ekleme_grubu(self) -> QGroupBox:
        """Listede olmayan uygulamalar için kopyalanabilir yapılandırma metni."""
        grup = QGroupBox("Elle ekleme", self)
        yerlesim = QVBoxLayout(grup)

        aciklama = QLabel(ELLE_ACIKLAMA, grup)
        aciklama.setWordWrap(True)
        yerlesim.addWidget(aciklama)

        self.json_kutusu = QPlainTextEdit(kayit.istemci_json("stdio"), grup)
        self.json_kutusu.setReadOnly(True)
        self.json_kutusu.setFixedHeight(88)
        yerlesim.addWidget(self.json_kutusu)

        alt = QHBoxLayout()
        self.kopyala_btn = QPushButton("Kopyala", grup)
        self.kopyala_btn.clicked.connect(self._kopyala)
        alt.addWidget(self.kopyala_btn)
        self.kopyala_durum = QLabel("", grup)
        alt.addWidget(self.kopyala_durum)
        alt.addStretch(1)
        yerlesim.addLayout(alt)
        return grup

    def _kopyala(self) -> None:
        """Yapılandırma metnini panoya kopyalar ve kısa bir durum yazısı gösterir."""
        QApplication.clipboard().setText(self.json_kutusu.toPlainText())
        self.kopyala_durum.setText(KOPYALANDI)

    def _adres_grubu(self) -> QGroupBox:
        """Adresle (HTTP) bağlantı ayarı: varsayılan kapalı, yalnız bu bilgisayar."""
        grup = QGroupBox("Adresle bağlantı", self)
        yerlesim = QVBoxLayout(grup)

        self.http_kutusu = QCheckBox(HTTP_KUTU, grup)
        self.http_kutusu.setChecked(ayarlar.mcp_http_etkin())
        self.http_kutusu.toggled.connect(self._http_degisti)   # işaretleme sonrası bağlanır
        yerlesim.addWidget(self.http_kutusu)

        url = kayit.istemci_tanimi("http")["url"]
        self.http_aciklama = QLabel(
            "Yalnız, program başlatarak bağlanamayan yapay zekâ uygulamaları için gerekir. "
            "Açıkken, EKLE penceresi açık olduğu sürece bu bilgisayardaki uygulamalar şu adresten "
            f"bağlanabilir: {url}. Başka bilgisayarlar bağlanamaz.", grup)
        self.http_aciklama.setWordWrap(True)
        yerlesim.addWidget(self.http_aciklama)
        return grup

    def _http_degisti(self, acik: bool) -> None:
        """Onay kutusu değişince ayarı yazar ve `httpDegisti` sinyalini yayar."""
        ayarlar.yaz("mcp_http_etkin", bool(acik))
        self.httpDegisti.emit(bool(acik))

    # ---- kullanıcıya soru/bilgi (testler bunları değiştirir) -------------

    def _evet_mi(self, soru: str) -> bool:
        """Kullanıcıya Evet/Hayır sorar; Evet ise True."""
        cevap = QMessageBox.question(
            self, "Ayarlar", soru,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return cevap == QMessageBox.StandardButton.Yes

    def _bilgi(self, metin: str) -> None:
        """Kullanıcıya bilgi penceresi gösterir."""
        QMessageBox.information(self, "Ayarlar", metin)

    # ---- seçim ve işlem --------------------------------------------------

    def _secili_kimlik(self) -> Optional[str]:
        """Seçili satırın istemci kimliği; seçim yoksa None."""
        secim = self.tablo.selectionModel()
        satirlar = [] if secim is None else secim.selectedRows()
        if not satirlar:
            return None
        oge = self.tablo.item(satirlar[0].row(), 0)
        return None if oge is None else oge.data(Qt.ItemDataRole.UserRole)

    def _dugmeleri_guncelle(self) -> None:
        """Seçili satıra göre "kur"/"kaldır" düğmelerini etkinleştirir/pasifleştirir."""
        kimlik = self._secili_kimlik()
        if kimlik == istemciler.CLAUDE_CODE_KIMLIK:      # komutla bağlanan uygulama
            self.kur_btn.setEnabled(self._claude_var)
            self.kaldir_btn.setEnabled(self._claude_var)
            return
        satir = self._satirlar.get(kimlik or "")
        kayitli = None if satir is None else satir.get("ekle_kayitli")
        self.kur_btn.setEnabled(kayitli is False)
        self.kaldir_btn.setEnabled(kayitli is True)

    def islem(self, eylem: str) -> Optional[dict]:
        """Seçili uygulamaya "kur" / "kaldir" işlemini onay alarak uygular."""
        kimlik = self._secili_kimlik()
        if kimlik is None:
            return None
        if kimlik == istemciler.CLAUDE_CODE_KIMLIK:
            p = istemciler.claude_code_plan(eylem, self._which)
        else:
            p = istemciler.plan(kimlik, eylem, self._ortam)
        if p["sonuc"] in ("degisiklik_yok", "istemci_yok", "okunamadi", "tasinmali"):
            self._bilgi(p["mesaj"])
            return None
        if not self._evet_mi(p["mesaj"] + "\n\nDevam edilsin mi?"):
            return None
        if kimlik == istemciler.CLAUDE_CODE_KIMLIK:
            r = istemciler.claude_code_uygula(p, self._calistir)
        else:
            r = istemciler.uygula(p)
        self.yenile()
        if eylem == "kur" and r.get("yazildi"):          # yeni bağlandı: ne yazacağını gösteren rehber
            self._kullanim_goster(self._uygulama_adi(kimlik))
        else:
            self._bilgi(r["mesaj"])
        return r

    @staticmethod
    def _uygulama_adi(kimlik: str) -> str:
        """Kimliğin ekranda gösterilen adı."""
        if kimlik == istemciler.CLAUDE_CODE_KIMLIK:
            return istemciler.CLAUDE_CODE_AD
        return istemciler.istemci(kimlik).ad

    # ---- tablo ----------------------------------------------------------

    def yenile(self) -> None:
        """Tabloyu `istemciler.algila` sonucuyla yeniden doldurur (yalnız okur)."""
        satirlar = istemciler.algila(self._ortam)
        self._satirlar = {str(s.get("kimlik")): s for s in satirlar}
        self.tablo.setRowCount(0)
        self.tablo.setRowCount(len(satirlar) + 1)       # + Claude Code (komutla bağlanır)
        for indeks, satir in enumerate(satirlar):
            ad = QTableWidgetItem(str(satir.get("ad") or satir.get("kimlik") or ""))
            ad.setData(Qt.ItemDataRole.UserRole, satir.get("kimlik"))
            if satir.get("yol"):
                ad.setToolTip(str(satir["yol"]))
            durum = QTableWidgetItem(durum_metni(satir))
            durum.setData(Qt.ItemDataRole.UserRole, satir.get("kimlik"))
            if satir.get("yol"):
                durum.setToolTip(str(satir["yol"]))
            self.tablo.setItem(indeks, 0, ad)
            self.tablo.setItem(indeks, 1, durum)
        self._claude_code_satiri(len(satirlar))
        self._dugmeleri_guncelle()

    def _claude_code_satiri(self, indeks: int) -> None:
        """Tabloya "Claude Code" satırını ekler: ayar dosyası yoktur, komutla bağlanır.

        Durum: `claude` komutu bulunamadıysa "Bilgisayarda bulunamadı", bulunduysa
        "Komutla bağlanır". İpucu her durumda elle çalıştırılacak komutu gösterir.
        """
        plan = istemciler.claude_code_plan("kur", self._which)
        self._claude_var = plan.get("sonuc") != "istemci_yok"
        metin = DURUM_KOMUTLA if self._claude_var else DURUM_BULUNAMADI
        ad = QTableWidgetItem(istemciler.CLAUDE_CODE_AD)
        ad.setData(Qt.ItemDataRole.UserRole, istemciler.CLAUDE_CODE_KIMLIK)
        ad.setToolTip(plan["komut_metni"])
        durum = QTableWidgetItem(metin)
        durum.setData(Qt.ItemDataRole.UserRole, istemciler.CLAUDE_CODE_KIMLIK)
        durum.setToolTip(plan["komut_metni"])
        self.tablo.setItem(indeks, 0, ad)
        self.tablo.setItem(indeks, 1, durum)
