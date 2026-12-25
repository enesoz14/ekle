"""Kenar menü: logo, dosya seçimi, yapay zekâ durumu ve 'Analiz Et'."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEvent, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QFont, QFontMetrics, QGuiApplication, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLayout, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QSpinBox, QVBoxLayout, QWidget,
)

from src import plat
from src import features, geri_bildirim
from src.plat.dosya import erisim_yolu
from src.plat import sistem as _plat_sistem
from src.ui import style
from src.version import APP_VERSION
from src.ui.widgets.common import InfoIcon, baslangic_klasoru, klasoru_hatirla
from src.ui.workers import OLLAMA_DOWN, OLLAMA_OK, OLLAMA_PARTIAL

PETITION_EXTS = {".docx", ".pdf", ".udf", ".doc", ".rtf", ".odt"}
#: Kartın içindeki yazı genişliği (246 px panel - kenar boşlukları): uzun dosya adı buna göre kısaltılır.
AD_GENISLIGI = 176
#: Yoğunluk kademeleri: 0 = tam görünüm; panel yüksekliğine sığan İLK kademe kullanılır.
EN_YOGUN = 3


def _satirlara_bol(ad: str, fm: QFontMetrics, satir: int) -> str:
    """Boşluksuz uzun adlar kartı genişletmesin/uzatmasın: en çok ``satir`` satır, fazlası ortadan kısaltılır."""
    out: list[str] = []
    while len(out) < satir - 1 and fm.horizontalAdvance(ad) > AD_GENISLIGI:
        n = len(ad)
        while n > 1 and fm.horizontalAdvance(ad[:n]) > AD_GENISLIGI:
            n -= 1
        out.append(ad[:n])
        ad = ad[n:]
    out.append(fm.elidedText(ad, Qt.TextElideMode.ElideMiddle, AD_GENISLIGI))
    return "\n".join(out)


class DropCard(QFrame):
    """Düğme + sürükle-bırak ile dosya/klasör seçimi."""

    picked = pyqtSignal(object)  # Path
    degisti = pyqtSignal()       # seçim değişti: kenar menü yoğunluğu yeniden hesaplanır

    def __init__(self, title: str, button_text: str, hint: str, folder: bool, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("dropzone")
        self.folder = folder
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        t = QLabel(title)
        t.setObjectName("sectionTitle")
        self.value = QLabel(hint)
        self.value.setObjectName("muted")
        self.value.setWordWrap(True)
        self.btn = QPushButton(button_text)
        self.btn.setObjectName("soft")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.clicked.connect(self._browse)
        lay.addWidget(t)
        lay.addWidget(self.value)
        lay.addWidget(self.btn)
        self._hint = hint
        self._button_text = button_text
        self._ad: Optional[str] = None
        self._kademe = 0
        self.yol: Optional[Path] = None
        #: Seçme penceresinin öncelikli başlangıç klasörünü veren işlev (ek klasörü: dilekçenin klasörü).
        self.oncelikli_klasor = lambda: None

    def set_path(self, p: Optional[Path]) -> None:
        self.yol = Path(p) if p else None
        if p:
            self._ad = Path(p).name or str(p)
            self.value.setToolTip(str(p))
            self.value.setStyleSheet(f"color: {style.TEXT}; font-weight: 600;")
            self.btn.setText("Değiştir")
        else:
            self._ad = None
            self.value.setToolTip("")
            self.value.setStyleSheet("")
            self.btn.setText(self._button_text)
        self.setProperty("filled", bool(p))
        self.style().unpolish(self)
        self.style().polish(self)
        self.yogunluk(self._kademe)
        self.degisti.emit()

    def yogunluk(self, kademe: int) -> None:
        """Alçak panel: dar dolgu; boş karttaki açıklama ipucuna alınır; uzun ad tek satır."""
        self._kademe = kademe
        lay = self.layout()
        lay.setContentsMargins(14, (12, 8, 6, 4)[kademe], 14, (12, 8, 6, 4)[kademe])
        lay.setSpacing((6, 4, 3, 2)[kademe])
        if self._ad is None:
            self.value.setText(self._hint)
            self.value.setVisible(kademe < 2)
            self.setToolTip(self._hint if kademe >= 2 else "")
        else:
            f = QFont(self.value.font())
            f.setWeight(QFont.Weight.DemiBold)
            self.value.setText(_satirlara_bol(self._ad, QFontMetrics(f), 2 if kademe < 2 else 1))
            self.value.setVisible(True)
            self.setToolTip("")

    def _browse(self) -> None:
        baslangic = baslangic_klasoru(self.oncelikli_klasor())
        if self.folder:
            d = QFileDialog.getExistingDirectory(self, "Ek belgelerin bulunduğu klasörü seçin", baslangic)
            if d:
                klasoru_hatirla(Path(d))
                self.picked.emit(Path(d))
        else:
            f, _ = QFileDialog.getOpenFileName(self, "Dilekçeyi seçin", baslangic,
                                               "Dilekçe (*.docx *.pdf *.udf *.doc *.rtf *.odt);;Tüm dosyalar (*.*)")
            if f:
                klasoru_hatirla(Path(f).parent)
                self.picked.emit(Path(f))

    def _ok(self, mime) -> Optional[Path]:
        if not mime.hasUrls():
            return None
        for u in mime.urls():
            p = Path(u.toLocalFile())
            # 260+ karakterlik yol Windows'ta önekisiz "yok" görünür: denetim önekli, iletilen yol aynen.
            yol = erisim_yolu(p)
            if self.folder and os.path.isdir(yol):
                return p
            if not self.folder and p.suffix.lower() in PETITION_EXTS and os.path.isfile(yol):
                return p
        return None

    def _hover(self, v: bool) -> None:
        self.setProperty("hover", v)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if self._ok(e.mimeData()):
            e.acceptProposedAction()
            self._hover(True)

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        self._hover(False)

    def dropEvent(self, e) -> None:  # noqa: N802
        self._hover(False)
        p = self._ok(e.mimeData())
        if p:
            e.acceptProposedAction()
            klasoru_hatirla(p if self.folder else p.parent)
            self.picked.emit(p)


class _TiklanirEtiket(QLabel):
    """Görünümü düz yazı olan, fareyle ya da klavyeyle (Sekme, sonra Boşluk/Enter) açılan etiket."""

    tiklandi = pyqtSignal()

    def __init__(self, metin: str, parent=None) -> None:
        super().__init__(metin, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(metin + ". Sürüm, lisans ve kaynak kodu")

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.tiklandi.emit()
        else:
            super().mouseReleaseEvent(e)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.tiklandi.emit()
        else:
            super().keyPressEvent(e)

    def _alti_cizili(self, evet: bool) -> None:
        f = self.font()
        f.setUnderline(evet)     # klavye odağı görünür olsun (yeni renk/çerçeve eklemeden)
        self.setFont(f)

    def focusInEvent(self, e) -> None:  # noqa: N802
        super().focusInEvent(e)
        self._alti_cizili(True)

    def focusOutEvent(self, e) -> None:  # noqa: N802
        super().focusOutEvent(e)
        self._alti_cizili(False)


AI_TEXT = {
    OLLAMA_OK: (style.GREEN, "Yapay zekâ hazır",
                "Belgeler bu bilgisayarda işlenir, internete gönderilmez."),
    OLLAMA_PARTIAL: (style.AMBER, "Yapay zekâ kısmen hazır",
                     "Bazı bileşenler eksik; analiz daha yavaş veya sınırlı olabilir."),
    OLLAMA_DOWN: (style.BADGE_RED, "Yapay zekâ kapalı",
                  "Temel modda çalışır; yabancı dildeki belgeler çevrilemez."),
    None: ("#A3A9B2", "Yapay zekâ denetleniyor…", ""),
}


class LeftPanel(QFrame):
    analyzeClicked = pyqtSignal()
    cancelClicked = pyqtSignal()
    oncekiSonChanged = pyqtSignal(int)   # P1/S25: dava ayarı "önceki dilekçenin son ek numarası" (0 = yok)
    indirmeYenidenDene = pyqtSignal()    # kullanıcı "Yeniden dene" (indirme başarısız) ya da "İndir" (onay yok) dedi
    hakkindaIstendi = pyqtSignal()       # alttaki sürüm yazısı: "EKLE Hakkında" penceresi

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        # Kenar menü SABİTTİR: içerik panel yüksekliğine kademeli sıkılaşarak sığar (bkz. `_sigdir`), alt bölüm
        # (geri bildirim + gizlilik + sürüm) her zaman en alttadır. Kaydırma alanı yalnız desteklenen en küçük
        # pencerenin altında (küçük ekran / yüksek ölçek) emniyet olarak çalışır.
        dis = QVBoxLayout(self)
        dis.setContentsMargins(0, 0, 0, 0)
        dis.setSpacing(0)
        self.kaydirma = QScrollArea(self)
        self.kaydirma.setObjectName("sidebarKaydirma")
        self.kaydirma.setWidgetResizable(True)
        self.kaydirma.setFrameShape(QFrame.Shape.NoFrame)
        self.kaydirma.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.kaydirma.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        govde = QWidget()
        govde.setObjectName("sidebarGovde")
        self.kaydirma.setWidget(govde)
        dis.addWidget(self.kaydirma, 1)
        lay = QVBoxLayout(govde)
        self._govde_kenar = lay
        self._govde = govde
        lay.setContentsMargins(18, 20, 18, 16)
        lay.setSpacing(10)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        self._logo = logo = QLabel()
        pm = QPixmap(str(style.ICON_PNG))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        logo.setFixedSize(60, 60)
        names = QVBoxLayout()
        names.setSpacing(0)
        t = QLabel("EKLE")
        t.setObjectName("brand")
        s = QLabel("Dilekçe eklerini hazırlama")
        s.setObjectName("brandSub")
        self._alt_baslik = s
        names.addWidget(t, 0, Qt.AlignmentFlag.AlignLeft)
        names.addWidget(s)
        brand.addWidget(logo)
        brand.addLayout(names, 1)
        lay.addLayout(brand)
        lay.addSpacing(10)
        ara = [lay.itemAt(lay.count() - 1).spacerItem()]

        cap = QLabel("DOSYALAR")
        cap.setObjectName("navCaption")
        self._basliklar = [cap]
        lay.addWidget(cap)
        self.petition_card = DropCard("Dilekçe", "Dilekçe Seç…",
                                      "Word, PDF veya UYAP dosyasını buraya sürükleyin", folder=False)
        self.folder_card = DropCard("Ek Belgeler Klasörü", "Klasör Seç…",
                                    "Müvekkilden gelen belgelerin bulunduğu klasörü sürükleyin", folder=True)
        self.folder_card.oncelikli_klasor = lambda: (self.petition_card.yol.parent
                                                     if self.petition_card.yol else None)
        lay.addWidget(self.petition_card)
        # P1 (S25): numaralandırmayı sürdürme. Uzun davalarda ek numaraları dilekçeden dilekçeye ardışık gider
        # (önceki dilekçe EK-1…7 sunduysa bu dilekçe EK-8'den başlar). 0 = yok / ilk dilekçe.
        onceki = QHBoxLayout()
        onceki.setSpacing(6)
        self._onceki_etiket = onceki_etiket = QLabel("Önceki dilekçenin son ek no")
        onceki_etiket.setObjectName("muted")
        onceki_etiket.setWordWrap(True)
        self.onceki_son_spin = QSpinBox()
        self.onceki_son_spin.setRange(0, 9999)
        self.onceki_son_spin.setValue(0)
        self.onceki_son_spin.setSpecialValueText("yok")
        self.onceki_son_spin.setFixedWidth(84)    # gerçek genişlik `_spin_genislik` ile içeriğe göre ayarlanır
        self.onceki_son_spin.setToolTip("Önceki dilekçenin son ek numarası (devam eden numaralandırma). 0/yok = ilk dilekçe.")
        self.onceki_son_spin.setAccessibleName("Önceki dilekçenin son ek numarası (devam eden numaralandırma)")
        self.onceki_son_spin.valueChanged.connect(self.oncekiSonChanged)
        onceki.addWidget(onceki_etiket, 1)
        onceki.addWidget(self.onceki_son_spin)
        onceki.addWidget(InfoIcon(
            "Devam eden numaralandırma",
            "Uzun davalarda ek numaraları dilekçeden dilekçeye ardışık gider: önceki dilekçe EK-1…EK-7 sunduysa bu "
            "alana 7 yazın; bu dilekçenin ekleri EK-8'den başlar. EK-1…EK-7 eksik sayılmaz, 1'den yeniden "
            "numaralandırma önerilmez ve “önceki dilekçemiz ekinde sunulan EK-3” gibi atıflar bu dilekçenin eki "
            "sayılmaz. 0 = önceki dilekçe yok (ilk dilekçe). Dilekçe EK-8'den tutarlı başlıyorsa uygulama bunu "
            "kendisi fark edip sorar."))
        lay.addLayout(onceki)
        lay.addWidget(self.folder_card)
        lay.addSpacing(6)
        ara.append(lay.itemAt(lay.count() - 1).spacerItem())

        cap2 = QLabel("YAPAY ZEKÂ")
        cap2.setObjectName("navCaption")
        self._basliklar.append(cap2)
        lay.addWidget(cap2)
        chip = QFrame()
        chip.setObjectName("chip")
        self.ai_kart = chip          # açılış rehberi (model indirme bilgilendirmesi) bu kartı vurgular
        self._kart_yerlesimi = cl = QVBoxLayout(chip)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.dot = QLabel("●")
        self.dot.setFixedWidth(12)
        self.ollama_label = QLabel()
        self.ollama_label.setStyleSheet("font-weight: 600;")
        self.ollama_label.setWordWrap(True)   # "Yapay zekâ bileşenleri indirilemedi" dar kartta kırpılmasın
        row.addWidget(self.dot)
        row.addWidget(self.ollama_label, 1)
        cl.addLayout(row)
        self.ai_sub = QLabel()
        self.ai_sub.setObjectName("muted")
        self.ai_sub.setWordWrap(True)
        cl.addWidget(self.ai_sub)
        # Model indirme ilerlemesi: indirme sürerken görünür (ince, metinsiz çubuk); başarısızlıkta "Yeniden dene".
        self.indirme_cubugu = QProgressBar()
        self.indirme_cubugu.setRange(0, 1000)
        self.indirme_cubugu.setTextVisible(False)
        self.indirme_cubugu.setFixedHeight(6)
        self.indirme_cubugu.setVisible(False)
        cl.addWidget(self.indirme_cubugu)
        self.indirme_yeniden_btn = QPushButton("Yeniden dene")
        self.indirme_yeniden_btn.setObjectName("soft")
        self.indirme_yeniden_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.indirme_yeniden_btn.setVisible(False)
        self.indirme_yeniden_btn.clicked.connect(self.indirmeYenidenDene)
        cl.addWidget(self.indirme_yeniden_btn)
        crow = QHBoxLayout()
        crow.setSpacing(6)
        # Mac yazısında uzun ad sabit genişlikli çubuğa sığmıyor.
        self.llm_check = QCheckBox("Yapay zekâ desteği" if plat.mac_mu() else "Yapay zekâ desteğini kullan")
        # Mac stili onay kutusuna yerleşimde gerçek boyundan dar yer ayırır; yandaki (i) simgesi son harfin üstüne biner.
        self.llm_check.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.llm_check.setChecked(True)
        crow.addWidget(self.llm_check)
        crow.addWidget(InfoIcon(
            "Yapay zekâ desteği",
            ("Açıkken ekler ve belgeler daha isabetli tanınır, eşleştirilir ve yabancı dildeki belgeler "
             "Türkçeye çevrilir; işlem biraz daha uzun sürer. Kapalıyken yalnızca metin kuralları "
             "kullanılır ve çeviri yapılmaz. Her iki durumda da hiçbir belge bilgisayardan dışarı çıkmaz.")
            if features.yerel_ceviri_etkin() else
            ("Açıkken ekler ve belgeler daha isabetli tanınır ve eşleştirilir; işlem biraz daha uzun sürer. "
             "Kapalıyken yalnızca metin kuralları kullanılır. Her iki durumda da hiçbir belge "
             "bilgisayardan dışarı çıkmaz.")))
        crow.addStretch(1)
        cl.addLayout(crow)
        lay.addWidget(chip)
        self._ai_durumu: Optional[str] = None
        self._indirme_durumu = None                 # IndirmeDurumu: indirme sürerken
        self._indirme_hatasi: Optional[str] = None  # indirme başarısız olduysa kısa neden
        self._eksik_gb: Optional[int] = None        # bileşen eksik, indirme onayı yok: "İndir" düğmesi
        self.set_ollama(None, [])

        lay.addSpacing(6)
        ara.append(lay.itemAt(lay.count() - 1).spacerItem())
        self._aralar = ara
        self.analyze_btn = QPushButton("Analiz Et")
        self.analyze_btn.setObjectName("primary")
        self.analyze_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analyze_btn.setEnabled(False)
        self.analyze_btn.clicked.connect(self.analyzeClicked)
        lay.addWidget(self.analyze_btn)
        # İptal, ilerleme penceresinden yapılır; düğme uyumluluk için gizli tutulur.
        self.cancel_btn = QPushButton("İptal")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self.cancelClicked)

        lay.addStretch(1)
        # Sabit alt bölüm: kaydırma alanının DIŞINDA.
        self.alt_bolum = QWidget(self)
        dis.addWidget(self.alt_bolum)
        alt = QVBoxLayout(self.alt_bolum)
        self._alt_kenar = alt
        alt.setContentsMargins(18, 0, 18, 16)
        alt.setSpacing(10)
        # Geri bildirim (kullanıcı isteği 11.11.2026): kullanıcının e-posta programında, konusu ve
        # sistem bilgileri hazır bir taslak açar. Uygulama hiçbir şey göndermez; dava verisi eklenmez.
        self.geri_bildirim_btn = QPushButton("✉  Geri Bildirim Gönder")
        self.geri_bildirim_btn.setObjectName("soft")
        self.geri_bildirim_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geri_bildirim_btn.setToolTip("Hata, öneri veya sorunuzu e-postayla iletin. "
                                          "Sürüm ve sistem bilgileri taslağa kendiliğinden eklenir.")
        self.geri_bildirim_btn.clicked.connect(self.geri_bildirim_ac)
        alt.addWidget(self.geri_bildirim_btn)
        foot = QLabel("🔒  Tüm işlemler bu bilgisayarda yapılır.")
        foot.setObjectName("footnote")
        foot.setWordWrap(True)
        alt.addWidget(foot)
        self.imza = _TiklanirEtiket(f"v{APP_VERSION} · {geri_bildirim.GELISTIREN}")
        self.imza.setObjectName("footnote")
        self.imza.setToolTip("Sürüm, lisans ve kaynak kodu")
        self.imza.tiklandi.connect(self.hakkindaIstendi)
        alt.addWidget(self.imza, 0, Qt.AlignmentFlag.AlignLeft)

        self._kademe = 0
        self.petition_card.degisti.connect(self._sigdir)
        self.folder_card.degisti.connect(self._sigdir)
        self.onceki_son_spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.onceki_son_spin.installEventFilter(self)   # odaksızken tekerlek değeri değiştirmesin
        self._sigdir()

    # ------------------------------------------------------------- yoğunluk
    def eventFilter(self, nesne, olay) -> bool:  # noqa: N802
        # getattr: panel yok edilirken alanlar Qt nesnesinden önce silinebilir (bkz. rehber.py eventFilter).
        if nesne is getattr(self, "onceki_son_spin", None) and olay.type() == QEvent.Type.Wheel and not nesne.hasFocus():
            olay.ignore()
            return True
        return super().eventFilter(nesne, olay)

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._sigdir()

    def _gereken_yukseklik(self) -> int:
        # İç kartların yerleşim önbellekleri de tazelenmeli (yeni görünen düğme / değişen sarılı metin).
        self.indirme_yeniden_btn.ensurePolished()
        for ic in reversed(self.findChildren(QLayout)):
            ic.invalidate()
        for kart in (self.petition_card, self.folder_card, self.ai_kart):
            kart.layout().activate()
            kart.updateGeometry()
        self._govde_kenar.activate()
        govde = max(self._govde.minimumSizeHint().height(), self._govde_kenar.heightForWidth(self.width()))
        self._alt_kenar.activate()
        alt = self._alt_kenar.heightForWidth(self.width())
        return govde + (alt if alt > 0 else self.alt_bolum.sizeHint().height())

    def _sigdir(self) -> None:
        """Panele kaydırmasız sığan en ferah kademeyi uygular (sığan yoksa en yoğunu)."""
        if not hasattr(self, "_kademe"):          # kurulum sürüyor
            return
        self._kenar_boslugu(False)
        for kademe in range(EN_YOGUN + 1):
            self._uygula(kademe)
            sigdi = self._gereken_yukseklik() <= self.height()
            if sigdi:
                break
        self._kenar_boslugu(not sigdi)

    def _uygula(self, k: int) -> None:
        self._kademe = k
        lay = self._govde_kenar
        sag = lay.contentsMargins().right()      # `_kenar_boslugu` belirler
        lay.setContentsMargins(18, (20, 10, 8, 4)[k], sag, (16, 8, 6, 4)[k])
        lay.setSpacing((10, 6, 4, 3)[k])
        for bosluk, tam in zip(self._aralar, (10, 6, 6)):
            bosluk.changeSize(0, (tam, 2, 0, 0)[k])
        boy = (60, 44, 40, 32)[k]
        pm = QPixmap(str(style.ICON_PNG))
        if self._logo.width() != boy and not pm.isNull():
            self._logo.setPixmap(pm.scaled(boy, boy, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
            self._logo.setFixedSize(boy, boy)
        self._alt_baslik.setVisible(k < 3)
        for b in self._basliklar:
            b.setVisible(k < 3)
        self.petition_card.yogunluk(k)
        self.folder_card.yogunluk(k)
        uzun = "Önceki dilekçenin son ek no"
        self._onceki_etiket.setWordWrap(True)        # tek satıra zorlanırsa satır panelden geniş olur
        self._onceki_etiket.setText(uzun if k < 2 else "Önceki son ek no")
        self._onceki_etiket.setToolTip("" if k < 2 else uzun)
        self._kart_yerlesimi.setContentsMargins(12, (10, 8, 6, 4)[k], 12, (10, 8, 6, 4)[k])
        self._kart_yerlesimi.setSpacing((6, 4, 3, 2)[k])
        self.analyze_btn.setStyleSheet("" if k < 2 else "padding: 6px 18px;")
        self._ai_aciklama()
        self._alt_kenar.setContentsMargins(18, 0, 18, (16, 8, 6, 4)[k])
        self._alt_kenar.setSpacing((10, 6, 4, 3)[k])

    def _ai_aciklama(self) -> None:
        """Yapay zekâ kartının açıklaması: duruma ve yoğunluğa göre."""
        k = self._kademe
        ipucu = ""
        if self._indirme_durumu is not None:
            from src.ai_local.model_indirici import kalan_sure_metni

            sure = kalan_sure_metni(self._indirme_durumu.kalan_sn)
            metin, gizli = "Beklemeden çalışabilirsiniz" + (f"\n{sure}" if sure else ""), False
            ipucu = self._indirme_durumu.metin
        elif self._indirme_hatasi is not None:
            metin, gizli = self._indirme_hatasi, False
        elif self._eksik_gb is not None:
            metin, gizli = "", True
        else:
            metin = AI_TEXT.get(self._ai_durumu, AI_TEXT[None])[2]
            gizli = k >= 2     # alt bölümdeki gizlilik satırı zaten görünür; tamamı ipucunda
        sinir = 160 if k < 2 else (100, 60)[k - 2]
        kisa = metin if len(metin) <= sinir else metin[:sinir - 3] + "…"
        if self._indirme_hatasi is None and self._indirme_durumu is None:
            kisa = metin
        self.ai_sub.setText(kisa)
        self.ai_sub.setVisible(bool(kisa) and not gizli)
        self.ai_kart.setToolTip(ipucu or (metin if (gizli or kisa != metin) else ""))
        self.ai_sub.setToolTip(metin if kisa != metin else "")

    #: Emniyet kaydırma çubuğu görünürken içerik sağ boşluğu (çubuk genişliği ≈14 px kadar daraltılır).
    _SAG_BOSLUK = 18
    _CUBUK_PAYI = 14

    def _kenar_boslugu(self, cubuk: bool) -> None:
        sag = self._SAG_BOSLUK - self._CUBUK_PAYI if cubuk else self._SAG_BOSLUK
        m = self._govde_kenar.contentsMargins()
        if m.right() != sag:
            self._govde_kenar.setContentsMargins(m.left(), m.top(), sag, m.bottom())
            self._govde_kenar.activate()

    def _spin_genislik(self) -> None:
        """Sayı kutusu genişliği içeriğe göre: metin ("yok"/4 hane) + oklar, stil ve QSS dolguları dahil."""
        sb = self.onceki_son_spin
        sb.ensurePolished()
        gerekli = sb.sizeHint().width() + 4
        if sb.width() != gerekli or sb.minimumWidth() != gerekli:
            sb.setFixedWidth(gerekli)

    def showEvent(self, e) -> None:  # noqa: N802
        self._spin_genislik()
        super().showEvent(e)

    def changeEvent(self, e) -> None:  # noqa: N802
        super().changeEvent(e)
        if e.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange, QEvent.Type.PolishRequest):
            self._spin_genislik()

    def onceki_son_ayarla(self, deger: int) -> None:
        """Alanı sinyal göndermeden günceller (oturum yükleme, soru cevabı, farklı dava)."""
        self.onceki_son_spin.blockSignals(True)
        try:
            self.onceki_son_spin.setValue(max(0, int(deger or 0)))
        finally:
            self.onceki_son_spin.blockSignals(False)

    # ------------------------------------------------------------- geri bildirim
    def _ekran_bilgisi(self) -> str:
        scr = self.screen() or QGuiApplication.primaryScreen()
        if scr is None:
            return ""
        g = scr.geometry()
        oran = scr.devicePixelRatio()
        return (f"{round(g.width() * oran)}×{round(g.height() * oran)}, "
                f"ölçek %{round(oran * 100)}")

    def geri_bildirim_govdesi(self) -> str:
        bilgiler = geri_bildirim.sistem_bilgileri(
            ai_durumu=self._ai_durumu, ai_acik=self.llm_check.isChecked(),
            modeller=geri_bildirim.aktif_model_adlari() if self._ai_durumu != OLLAMA_DOWN else "",
            ekran=self._ekran_bilgisi())
        return geri_bildirim.govde(bilgiler)

    def geri_bildirim_ac(self) -> None:
        """Taslağın nerede açılacağını sorar (11.11.2026, kullanıcı isteği).

        Windows'ta varsayılan e-posta programı yokken ``mailto:`` çoğu zaman hata VERMEZ, “uygulama seçin”
        penceresi açar; bu yüzden program olup olmadığı güvenilir anlaşılamaz. Kullanıcı tek tıkla seçer:
        kendi e-posta programı ya da tarayıcıda dolu açılan Gmail / Outlook taslağı. Son çare kopyalamadır.
        """
        metin = self.geri_bildirim_govdesi()
        kutu = QMessageBox(self)
        kutu.setIcon(QMessageBox.Icon.Question)
        kutu.setWindowTitle("Geri Bildirim Gönder")
        kutu.setText("Geri bildiriminizi nereden göndermek istersiniz?")
        kutu.setInformativeText(
            "Seçtiğiniz yerde alıcı, konu ve sürüm bilgileri hazır bir ileti açılır; mesajınızı yazıp "
            "“Gönder”e basmanız yeterlidir. Gmail ve Outlook tarayıcınızda açılır.\n\n"
            "EKLE hiçbir şeyi kendisi göndermez; iletiye dava bilgisi eklenmez.")
        program = kutu.addButton("E-posta Programım", QMessageBox.ButtonRole.AcceptRole)
        gmail = kutu.addButton("Gmail", QMessageBox.ButtonRole.AcceptRole)
        outlook = kutu.addButton("Outlook", QMessageBox.ButtonRole.AcceptRole)
        kopyala = kutu.addButton("Bilgileri Kopyala", QMessageBox.ButtonRole.ActionRole)
        kutu.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
        kutu.setDefaultButton(gmail)
        kutu.exec()
        secilen = kutu.clickedButton()
        url = {program: geri_bildirim.mailto_url, gmail: geri_bildirim.gmail_url,
               outlook: geri_bildirim.outlook_url}.get(secilen)
        if url is not None:
            if QDesktopServices.openUrl(QUrl(url(metin), QUrl.ParsingMode.StrictMode)):
                return
            secilen = kopyala   # açılamadıysa: bilgileri panoya al ve nasıl gönderileceğini söyle
        if secilen is kopyala:
            QGuiApplication.clipboard().setText(geri_bildirim.kopyalanacak_metin(metin))
            QMessageBox.information(
                self, "Geri Bildirim Gönder",
                _plat_sistem.kisayol(
                    f"Adres, konu ve sistem bilgileri panoya kopyalandı.\n\nHerhangi bir e-posta hesabından "
                    f"{geri_bildirim.GERI_BILDIRIM_ADRESI} adresine yeni ileti açıp yapıştırabilirsiniz (Ctrl+V)."))

    # ------------------------------------------------------------- durum
    @property
    def indirme_suruyor(self) -> bool:
        return self._indirme_durumu is not None

    def set_ollama(self, state: Optional[str], missing: list[str]) -> None:
        """Yoklayıcının (10 sn) durumunu saklar. Model indirmesi sürerken ya da başarısız kalmışken kartın
        metnini EZMEZ; indirme bitince son durum uygulanır."""
        self._ai_durumu = state
        if self._indirme_durumu is not None or self._indirme_hatasi is not None:
            return
        if state == OLLAMA_OK:
            self._eksik_gb = None          # bileşenler başka yoldan tamamlanmış
        elif self._eksik_gb is not None:
            return
        self._ai_normal()

    def set_eksik(self, gb: Optional[int]) -> None:
        """Bileşenler eksik ve indirme onayı yok: kartta boyut + "İndir". None → normal görünüm."""
        self._eksik_gb = gb
        if self._indirme_durumu is None and self._indirme_hatasi is None:
            self._ai_normal() if gb is None else self._ai_eksik()

    def _ai_eksik(self) -> None:
        self.dot.setStyleSheet(style.mac_olcek(f"color: {style.AMBER}; font-size: 11pt;"))
        self.ollama_label.setText(f"Yapay zekâ bileşenleri eksik (yaklaşık {self._eksik_gb} GB)")
        self.indirme_cubugu.setVisible(False)
        self.indirme_yeniden_btn.setText("İndir")
        self.indirme_yeniden_btn.setVisible(True)
        self._yenile()

    @property
    def yz_hazir_degil(self) -> bool:
        """Şu an analiz yapılırsa yapay zekâ desteği eksik kalır mı?"""
        return (self._indirme_durumu is not None or self._indirme_hatasi is not None or self._eksik_gb is not None
                or self._ai_durumu in (OLLAMA_DOWN, OLLAMA_PARTIAL))

    def _ai_normal(self) -> None:
        if self._eksik_gb is not None:
            self._ai_eksik()
            return
        color, title, sub = AI_TEXT.get(self._ai_durumu, AI_TEXT[None])
        self.dot.setStyleSheet(style.mac_olcek(f"color: {color}; font-size: 11pt;"))
        self.ollama_label.setText(title)
        self.indirme_cubugu.setVisible(False)
        self.indirme_yeniden_btn.setVisible(False)
        self._yenile()

    def _yenile(self) -> None:
        if hasattr(self, "_kademe"):
            self._sigdir()
        else:                                   # kurulum: yalnız metni yaz
            sub = AI_TEXT.get(self._ai_durumu, AI_TEXT[None])[2]
            self.ai_sub.setText(sub)
            self.ai_sub.setVisible(bool(sub))

    def set_indirme(self, durum) -> None:
        """Model indirme ilerlemesi (``IndirmeDurumu``); None → indirme bitti, normal görünüme dön."""
        self._indirme_durumu = durum
        if durum is None:
            self._ai_normal() if self._indirme_hatasi is None else self._ai_hata()
            return
        self._indirme_hatasi = None
        self._eksik_gb = None
        self.dot.setStyleSheet(style.mac_olcek(f"color: {style.AMBER}; font-size: 11pt;"))
        self.ollama_label.setText(f"Yapay zekâ iniyor · %{int(durum.genel_yuzde)}")
        self.indirme_cubugu.setValue(max(0, min(1000, int(round(durum.genel_yuzde * 10)))))
        self.indirme_cubugu.setVisible(True)
        self.indirme_yeniden_btn.setVisible(False)
        self._yenile()

    def set_indirme_hatasi(self, neden: Optional[str]) -> None:
        """İndirme başarısız: kart "indirilemedi" + kısa neden + "Yeniden dene" gösterir. None/boş → hata temizlenir
        (yeniden deneme başlarken ya da indirme başarıyla bitince)."""
        self._indirme_durumu = None
        self._indirme_hatasi = (neden or "Bağlantı kurulamadı.") if neden is not None else None
        if self._indirme_hatasi is None:
            self._ai_normal()
        else:
            self._ai_hata()

    def _ai_hata(self) -> None:
        self.dot.setStyleSheet(style.mac_olcek(f"color: {style.BADGE_RED}; font-size: 11pt;"))
        self.ollama_label.setText("Yapay zekâ bileşenleri indirilemedi")
        self.indirme_yeniden_btn.setText("Yeniden dene")
        self.indirme_cubugu.setVisible(False)
        self.indirme_yeniden_btn.setVisible(True)
        self._yenile()
