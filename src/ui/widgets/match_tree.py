"""Ek Eşleştirme Tablosu: ek başına grup satırı, altında eşleşen belge (veya belge bölümü) satırları."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Optional

from PyQt6.QtCore import (
    QEasingCurve, QMimeData, QPoint, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import QBrush, QColor, QDrag, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QToolButton, QTreeWidget, QTreeWidgetItem, QWidget,
)

from src import plat
from src import features
from src.models.schemas import MatchResult, MatchStatus
from src.ui import style
from src.ui.controller import AnnexGroup, EkleController
from src.ui.widgets.common import (
    MIME_UNMATCHED, kenar_kaydirmayi_durdur, kenar_otomatik_kaydir, match_mime_ekle,
    unmatched_mime_coz,
)

if TYPE_CHECKING:  # yalnız tip ipucu için; çalışma anında içe aktarma yok (döngü yok)
    from src.session import CaseSession

log = logging.getLogger("ekle.ui")

COLS = ["Ek / Belge", "Dosya · Sayfa", "Güven", "Neden eşleşti?", "Dil", "Çevir", ""]
LANG_NAMES = {"tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca", "it": "İtalyanca",
              "es": "İspanyolca", "ru": "Rusça", "ar": "Arapça", "nl": "Felemenkçe", "zh-cn": "Çince"}
C_NAME, C_FILE, C_CONF, C_WHY, C_LANG, C_TR, C_ACT = range(7)
ROW_H = 34
# KUSUR-21c: bırakma sonrası hedef ek, görünür alan sonradan daralsa bile bu süre boyunca izlenir
# (sn). Süre kısa tutulur: kullanıcı sonradan pencereyi boyutlandırınca kaydırma yeri sıçramasın.
HEDEF_IZLEME_SN = 2.0
# KUSUR-6b (D4) asgarileri; KUSUR-13/14 (D11): “Ek / Belge” en az 110 px, “Neden eşleşti?” en az 120 px.
# KUSUR-17 (D14): “Güven” rozeti ile “Dil”/“Çevir” başlıklarının asgarisi sabit sayı değil, yazı tipinden
# ölçülür (bkz. `_asgari_sutunlar`); buradaki değerler yalnız alt sınırdır.
SUTUN_EN_AZ = {C_NAME: 110, C_FILE: 72, C_CONF: 58, C_LANG: 24, C_TR: 20, C_ACT: 96}
NEDEN_EN_AZ = 120   # “Neden eşleşti?” (stretch) asgarisi: gerekçe okunabilir kalsın
# K11 (F6c): “İşlem” sütunu düğme çubuğundan dar olamaz; “Değiştir” düğmesi kırpılmaz ve metni
# kenara yapışmaz. Genişlik sabit sayı değil, yazı tipinden ölçülür (bkz. `_islem_asgarisi`).
# Mac yazısı daha geniş yer tutar: düğmeler ve iç boşlukları orada biraz dar, sütunlar dar ekranda da sığsın.
ISLEM_DUGME_EN = 20 if plat.mac_mu() else 24     # ✓ / ✕ düğmeleri
DEGISTIR_QSS = "padding: 0px 4px;" if plat.mac_mu() else ""     # boş: stil sayfasındaki 9 px
ISLEM_DOLGU = 4         # çubuk kenar dolgusu (2 + 2)
ISLEM_BOSLUK = 2        # düğmeler arası boşluk (QHBoxLayout spacing)
DEGISTIR_DOLGU = 18     # “Değiştir” metnine eklenen iç boşluk (iki yan)
DEGISTIR_METIN = "Değiştir"
ISLEM_HUCRE_PAY = 4 if plat.mac_mu() else 0   # Mac: ağaç hücresi ile düğme çubuğu arasındaki kenar (ölçülen)
# Rozet (BadgeDelegate) kalın yazılır; en uzun metin “Kontrol edin”. Sütun asgarisi = en uzun metin + hap dolgusu.
ROZET_METINLERI = ("Kesin", "Muhtemel", "Kontrol edin", "Onaylandı", "Reddedildi", "Elle seçildi")
ROZET_DOLGU = 20     # BadgeDelegate: hap genişliği = metin + 20 px
BASLIK_DOLGU = 12    # QHeaderView::section padding (style.py: 6 + 6 px)
# Tercih edilen (geniş penceredeki) genişlikler: pencere genişlerse sütunlar buraya geri döner.
DIL_DOLGU = 16   # “Dil” hücresi iç dolgusu (iki yan), yazı kırpılmasın
# SIRA5F F2: çevirisi HAZIR eşleşmelerin “Dil” hücresine eklenen işaret ve satır ipucu. Yerel çeviri
# askıdayken istemci (MCP) çevirisi gelmiş belgeler dışa aktarmada çevirili olarak yer alır; kullanıcı
# bunu ağaçtan görsün. Genişlik hesabı bu işaretin ölçüsünü de katar (kırpılmasın).
CEVIRI_HAZIR_ISARET = " ✓"
CEVIRI_HAZIR_IPUCU = ("Çeviri hazır: dışa aktarmada önce Türkçe çeviri, hemen arkasından "
                      "orijinal belge konur.")
SUTUN_TERCIH = {C_NAME: 150, C_FILE: 168, C_CONF: 108, C_LANG: 64, C_TR: 48, C_ACT: 150}

ROLE_MATCH = Qt.ItemDataRole.UserRole          # match id (çocuk satır)
ROLE_ANNEX = Qt.ItemDataRole.UserRole + 1      # ek numarası (grup satırı)
ROLE_CONF = Qt.ItemDataRole.UserRole + 2       # güven (rozet)
ROLE_REJECTED = Qt.ItemDataRole.UserRole + 3
ROLE_KIND = Qt.ItemDataRole.UserRole + 4       # rozet rengi türü (green/amber/red/gray/blue)

# SIRA3E 3.7a: çekmeceden sürüklenen belge bırakılırken hedef ek satırı bu renkle vurgulanır
# (drop indicator). Normal ek grup zemini `GRUP_RENK` (bkz. `_group_item`).
VURGU_RENK = style.ACCENT_SOFT
GRUP_RENK = style.CARD
# KUSUR-20 (F3): QSS (`QTreeWidget::item`) öğe zemin fırçasını ezip VURGU_RENK/GRUP_RENK farkını
# görünmez kılıyordu. Bu yüzden vurgu, satırın ÜSTÜNE viewport'a çizilir: yarı saydam mavi zemin +
# 2 px koyu mavi çerçeve (tema/QSS'ten bağımsız, yüksek karşıtlık).
VURGU_CERCEVE = style.ACCENT_DARK   # "#3478E5"
VURGU_ZEMIN_ALFA = 64               # başlık satırı dolgu saydamlığı (0-255) — daha koyu
# SIRA3H 3.B(a): hedef ekin ALTINDAKİ belge/alt belge satırları da hedef sayılır. Başlık biraz daha
# koyu, belgeler daha açık boyanır; ikisi de QSS'ten bağımsız (viewport üstüne çizilir).
VURGU_BELGE_ALFA = 40               # belge satırı dolgu saydamlığı (0-255)
# SIRA3H 3.B(b): belgeler ARASINA bırakmada satır aralığı yumuşakça açılır ve ekleme çizgisi
# kalınlaşır (Qt'nin ince/silik göstergesi belge satırlarında hiç çizilmiyordu).
ARALIK_AZAMI = 10                   # açılan satır aralığı (px) — görev aralığı ≈8–12 px
ARALIK_SURE_MS = 140                # açılma/kapanma süresi (100–150 ms, yumuşak animasyon)
BIRAKMA_CIZGI_KALINLIK = 3          # ekleme çizgisi kalınlığı (px, ≥3)
# SIRA3I I3 (kullanıcı isteği 03.11.2026): sürükleme görüntüsü seçili satırların TAM ekran
# görüntüsü DEĞİLDİR (imleçte "tüm pencere kayıyor" hissi veriyordu). Yerine küçük, yarı saydam,
# yuvarlak köşeli bir kart çizilir: her belge için tek satır "Belge No. n · dosya adı".
SURUKLEME_EN_FAZLA = 320            # kart genişliği üst sınırı (mantıksal px; DPI ile ölçeklenir)
SURUKLEME_SATIR_H = 16              # karttaki satır yüksekliği (px)
SURUKLEME_DOLGU = 6                 # kart iç dolgusu (px)
SURUKLEME_EN_COK_SATIR = 5          # fazlası tek bir "+N belge" özet satırına düşer
SURUKLEME_KOSE = 6                  # yuvarlak köşe yarıçapı (px)
SURUKLEME_ZEMIN_ALFA = 235          # kart zemini saydamlığı (0-255) — yarı saydam
# Ağaç içi taşımanın (Qt'nin varsayılan öğe modeli) MIME türü. `QAbstractItemView.dragEnterEvent`
# `source() == this` şartını aradığı için bu bilgiyi taşımayan yollarda olayı KABUL ETMİYOR; Qt de
# kabul edilmeyen bir DragEnter'dan sonra `dragMoveEvent`'ları hiç göndermiyordu (aralık açılmıyor,
# kalın ekleme çizgisi çizilmiyordu). Aşağıda bu paket türü kendimiz kabul edilir.
MIME_AGAC_ICI = "application/x-qabstractitemmodeldatalist"

STATUS_TEXT = {
    MatchStatus.AUTO: "",
    MatchStatus.USER_CONFIRMED: "Onaylandı",
    MatchStatus.USER_REJECTED: "Reddedildi",
    MatchStatus.MANUAL: "Elle seçildi",
}


class BadgeDelegate(QStyledItemDelegate):
    """Sözlü güven etiketini renkli hap (pill) olarak çizer: Kesin yeşil, Muhtemel sarı, Kontrol edin kırmızı."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        kind = index.data(ROLE_KIND)
        if kind is None:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        style_ = opt.widget.style() if opt.widget else None
        if style_:
            style_.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        bg, fg = style.BADGES[kind]
        f = QFont(painter.font())
        f.setBold(True)
        fm = QFontMetrics(f)   # rozet kalın yazılır: genişlik de kalın yazıya göre
        w = min(fm.horizontalAdvance(text) + 20, option.rect.width() - 8)
        h = fm.height() + 6
        r = QRectF(option.rect.x() + 4, option.rect.center().y() - h / 2 + 0.5, w, h)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(bg)))
        painter.drawRoundedRect(r, h / 2, h / 2)
        painter.setPen(QColor(fg))
        painter.setFont(f)
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        s = super().sizeHint(option, index)
        return QSize(max(s.width(), 64), max(s.height(), 24))


class _ActionBar(QWidget):
    def __init__(self, on_ok, on_no, rejected: bool, on_replace=None, emphasize: bool = False) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(ISLEM_DOLGU // 2, 0, ISLEM_DOLGU // 2, 0)   # K11: kenarda iç boşluk
        lay.setSpacing(ISLEM_BOSLUK)
        ok = QToolButton()
        ok.setObjectName("ok")
        ok.setText("↺" if rejected else "✓")
        ok.setToolTip("Eşleşmeyi geri al ve onayla" if rejected else "Eşleşmeyi onayla")
        ok.setFixedSize(ISLEM_DUGME_EN, 22)
        ok.clicked.connect(on_ok)
        lay.addWidget(ok)
        if not rejected:
            no = QToolButton()
            no.setObjectName("no")
            no.setText("✕")
            no.setToolTip("Eşleşmeyi reddet")
            no.setFixedSize(ISLEM_DUGME_EN, 22)
            no.clicked.connect(on_no)
            lay.addWidget(no)
        if on_replace is not None:
            rp = QToolButton()
            rp.setObjectName("replaceStrong" if emphasize else "replace")
            rp.setText(DEGISTIR_METIN)
            rp.setToolTip("Yerine Belge Seç…")
            en_dar = _degistir_metin_en(rp.font()) + DEGISTIR_DOLGU
            if plat.mac_mu():            # Mac yazısı daha geniş: ölçü stil sayfasıyla gerçek düğmeden alınır
                rp.setStyleSheet(DEGISTIR_QSS)
                rp.ensurePolished()
                en_dar = max(en_dar, rp.sizeHint().width())
            rp.setMinimumWidth(en_dar)
            rp.setFixedHeight(22)
            rp.clicked.connect(on_replace)
            lay.addWidget(rp)
        lay.addStretch(1)


def _degistir_metin_en(font: QFont) -> int:
    """“Değiştir” metninin genişliği (kalın ölçülür): QSS “replaceStrong” düğmeyi kalın çizer."""
    kalin = QFont(font)
    kalin.setBold(True)
    return QFontMetrics(kalin).horizontalAdvance(DEGISTIR_METIN)


def _degistir_dugme_en(ust: QWidget) -> int:
    """Kalın “Değiştir” düğmesinin stil sayfasıyla gerçek genişliği (yazı tipine ve platforma göre değişir)."""
    deneme = QToolButton(ust)
    deneme.setObjectName("replaceStrong")
    deneme.setText(DEGISTIR_METIN)
    deneme.setStyleSheet(DEGISTIR_QSS)
    deneme.ensurePolished()
    en = deneme.sizeHint().width()
    deneme.hide()
    deneme.deleteLater()
    return en


def _islem_asgarisi(font: QFont, ust: Optional[QWidget] = None) -> int:
    """“İşlem” sütununun asgari genişliği: ✓/✕/“Değiştir” düğmeleri kırpılmadan sığsın (K11/F6c).

    “Değiştir” metni yazı tipinden ölçülür (geniş/kalın yazı tipinde düğme dar kalmaz) ve iki
    yanına iç boşluk (`DEGISTIR_DOLGU`) eklenir; metin düğme kenarına yapışmaz.
    """
    dugme = _degistir_metin_en(font) + DEGISTIR_DOLGU
    if ust is not None and plat.mac_mu():
        dugme = max(dugme, _degistir_dugme_en(ust))
    return ISLEM_HUCRE_PAY + ISLEM_DOLGU + 2 * ISLEM_BOSLUK + 2 * ISLEM_DUGME_EN + dugme


class MatchTree(QTreeWidget):
    matchSelected = pyqtSignal(str)
    # SIRA3H H6 (3.B(f)): çoklu seçimde seçili BELGE satırlarının kimlikleri (ağaç sırasıyla).
    # Seçim kuralı: çoklu seçim yalnız belge satırlarından oluşur; ek başlık satırı ile belge
    # satırı karışık seçilirse BELGELER tercih edilir, başlık satırları seçimden çıkarılır.
    matchesSelected = pyqtSignal(list)
    edited = pyqtSignal()
    replaceRequested = pyqtSignal(str)   # match id: "Yerine Belge Seç…"
    problemRaised = pyqtSignal(str)      # oturum yazma çağrısı reddedildi (kusur sessizce yutulmaz)
    # SIRA3I I4 (kullanıcı isteği 03.11.2026): belge satırlarındaki onay kutuları SEÇİM MODELİYLE
    # eşzamanlıdır (tek doğruluk kaynağı seçim); seçili BELGE sayısı ağaç kartı başlığındaki
    # "N belge seçili" sayacına bu sinyalle gider.
    secimDegisti = pyqtSignal(int)

    def __init__(self, controller: EkleController, parent=None,
                 session: Optional["CaseSession"] = None) -> None:
        super().__init__(parent)
        self.ctl = controller
        self.session = session
        # SIRA3I I4: kutu ↔ seçim eşitlemesinin iki yönü birbirini sonsuz döngüde tetiklemesin.
        self._senkron = False
        self.setColumnCount(len(COLS))
        self.setHeaderLabels(COLS)
        self.setUniformRowHeights(False)
        self.setAlternatingRowColors(False)
        self.setRootIsDecorated(True)
        self.setIndentation(16)
        self.setExpandsOnDoubleClick(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        # SIRA3H H6: Ctrl/Shift ile çoklu BELGE seçimi (başlık satırları seçimden çıkarılır).
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # KUSUR-26 (SIRA3G G2): kaydırma PİKSEL biriminde — kenar otomatik kaydırma adımı
        # satır değil piksel saydığı için tek olayda ~18 satır atlanmıyor.
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setItemDelegateForColumn(C_CONF, BadgeDelegate(self))
        h = self.header()
        h.setStretchLastSection(False)
        h.setSectionResizeMode(C_NAME, h.ResizeMode.Interactive)
        h.setSectionResizeMode(C_FILE, h.ResizeMode.Interactive)
        h.setSectionResizeMode(C_CONF, h.ResizeMode.Fixed)
        h.setSectionResizeMode(C_WHY, h.ResizeMode.Stretch)
        h.setSectionResizeMode(C_LANG, h.ResizeMode.Fixed)
        h.setSectionResizeMode(C_TR, h.ResizeMode.Fixed)
        h.setSectionResizeMode(C_ACT, h.ResizeMode.Fixed)
        for _c, _w in SUTUN_TERCIH.items():
            self.setColumnWidth(_c, _w)
        # KUSUR-6b (D4): dar pencerede sütunlar görünür alana sığdırılır (bkz. `_sutunlari_sigdir`).
        self._sutunlari_sigdir()
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.headerItem().setToolTip(C_TR, "İşaretli belgeler Türkçeye çevrilir; çeviri, orijinalin hemen önüne konur.")
        # Yerel çeviri bu sürümde askıda: “Çevir” sütunu gizlenir; “Dil” sütunu (yabancı belge görünürlüğü) kalır.
        self._tr_gizli = not features.yerel_ceviri_etkin()
        if self._tr_gizli:
            self.setColumnHidden(C_TR, True)
            self.headerItem().setToolTip(C_LANG, "Belgenin dili. " + features.YEREL_CEVIRI_YOK_IPUCU)
        self.headerItem().setToolTip(C_CONF, "Belgenin bu eke ait olduğundan ne kadar emin olunduğu. " + style.CONFIDENCE_HELP + ".")
        self.itemChanged.connect(self._on_item_changed)
        self.currentItemChanged.connect(self._on_current)
        self._son_yayin: Optional[list[str]] = None   # H6: aynı seçimi iki kez yayınlamayalım
        self.itemSelectionChanged.connect(self._on_selection_changed)   # H6: çoklu seçim
        self._building = False
        self._vurgu_oge: Optional[QTreeWidgetItem] = None   # sürükleme sırasında vurgulanan ek satırı
        self._hedef_ek: Optional[int] = None                # bırakma sonrası görünür/seçili tutulacak ek
        self._hedef_ek_gorunur: Optional[int] = None        # KUSUR-21c: kaydırma tazelenirken hedef ek
        self._hedef_son_durum: Optional[tuple] = None       # KUSUR-21c: son ölçüm (max, vp, değer)
        self._hedef_deneme = 0                              # KUSUR-21c: sonsuz yeniden deneme yok
        self._hedef_ek_son: Optional[int] = None            # KUSUR-21c: son bırakma hedefi (kısa süre izlenir)
        self._hedef_zaman = 0.0                             # son bırakmanın zamanı (monotonic)
        # 3.B(b): ağaç içi sürüklemede açılan satır aralığı ve kalın bırakma çizgisi
        self._birakma_oge: Optional[QTreeWidgetItem] = None  # aralığı açılan (çizginin ÜSTÜNDEKİ) satır
        self._birakma_alt: Optional[QTreeWidgetItem] = None  # çizginin ALTINDAKİ satır
        self._birakma_taban = 0                             # satırın aralık açılmadan önceki boyu (px)
        self._aralik_deger = 0.0                            # şu an açık olan aralık (px)
        self._aralik_anim: Optional[QVariantAnimation] = None   # tek, yeniden kullanılan animasyon

    # ------------------------------------------------------------------ kurma
    def refresh(self) -> None:
        keep = self.selected_match_id()
        expanded = {self.topLevelItem(i).data(C_NAME, ROLE_ANNEX)
                    for i in range(self.topLevelItemCount()) if self.topLevelItem(i).isExpanded()}
        first = not expanded and self.topLevelItemCount() == 0
        self._building = True
        self.blockSignals(True)
        self._vurgu_oge = None      # satırlar siliniyor: eski vurgu öğesine dokunma
        self._araligi_kapat(aninda=True)   # 3.B(b): satırlar siliniyor, açık aralık referansı kalmasın
        self.clear()
        sel_item: Optional[QTreeWidgetItem] = None
        for g in self.ctl.annex_groups():
            top = self._group_item(g)
            self.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)
            if not g.matches:
                w = QTreeWidgetItem(top, ["⚠  Bu ek için eşleşen belge bulunamadı — çekmeceden ekleyebilir veya bir belgeyi buraya sürükleyebilirsiniz."])
                w.setFlags(Qt.ItemFlag.ItemIsEnabled)
                w.setForeground(0, QBrush(QColor(style.AMBER)))
                w.setFirstColumnSpanned(True)
                w.setData(C_NAME, ROLE_ANNEX, g.annex_number)
            for m in g.matches:
                it = self._match_item(top, g, m)
                if m.id == keep:
                    sel_item = it
            top.setExpanded(first or g.annex_number in expanded or not expanded)
        self.blockSignals(False)
        self._building = False
        for r in range(self.topLevelItemCount()):
            top = self.topLevelItem(r)
            for c in range(top.childCount()):
                it = top.child(c)
                mid = it.data(C_NAME, ROLE_MATCH)
                if mid:
                    m = self.ctl.match_by_id(mid)
                    weak = m.status == MatchStatus.AUTO and style.badge_kind(m.confidence) != "green"
                    self.setItemWidget(it, C_ACT, _ActionBar(
                        lambda _=False, i=mid: self._set_status(i, MatchStatus.USER_CONFIRMED),
                        lambda _=False, i=mid: self._set_status(i, MatchStatus.USER_REJECTED),
                        m.status == MatchStatus.USER_REJECTED,
                        on_replace=lambda _=False, i=mid: self.replaceRequested.emit(i),
                        emphasize=weak))
        self._son_yayin = None      # H6: satırlar yeniden kuruldu, seçim yeniden yayınlanabilir
        if sel_item is not None:
            self.setCurrentItem(sel_item)
        self._sutunlari_sigdir()
        # SIRA3I I4: satırlar yeni kuruldu — onay kutuları seçimle eşitlenir, sayaç tazelenir
        # (`self.clear()` seçimi boşalttığı için sayaç da sıfıra döner).
        self._secim_kutularini_esitle()
        self._sayaci_yayin()

    # ------------------------------------------------------------ sütun genişlikleri (KUSUR-6b)
    def _asgari_sutunlar(self) -> dict[int, int]:
        """Sütun asgarileri: “Güven” rozeti ve “Dil”/“Çevir” başlığı kırpılmasın (KUSUR-17/D14).

        Sabit sayı yerine yazı tipinden ölçülür: rozet kalın çizildiği için kalın metrik kullanılır;
        başlık metnine QHeaderView bölüm dolgusu eklenir. Böylece 1280×720 (%150 ölçekli dizüstü)
        gibi dar pencerelerde “Kontrol edin” rozeti “ontrol ed” diye, “Çevir” başlığı “Çe” diye kesilmez.
        """
        rozet_f = QFont(self.font())
        rozet_f.setBold(True)            # BadgeDelegate rozeti kalın çizer
        rozet_fm = QFontMetrics(rozet_f)
        rozet = max(rozet_fm.horizontalAdvance(t) for t in ROZET_METINLERI) + ROZET_DOLGU
        hfm = self.header().fontMetrics()
        en_az = dict(SUTUN_EN_AZ)
        en_az[C_CONF] = max(en_az[C_CONF], rozet)
        en_az[C_LANG] = max(en_az[C_LANG], hfm.horizontalAdvance(COLS[C_LANG]) + BASLIK_DOLGU)
        en_az[C_TR] = max(en_az[C_TR], hfm.horizontalAdvance(COLS[C_TR]) + BASLIK_DOLGU)
        # K11 (F6c): “Dosya · Sayfa” başlığı kırpılmaz; “İşlem” düğme çubuğuna göre ölçülür.
        en_az[C_FILE] = max(en_az[C_FILE], hfm.horizontalAdvance(COLS[C_FILE]) + BASLIK_DOLGU)
        en_az[C_ACT] = max(en_az[C_ACT], _islem_asgarisi(self.font(), self))
        if getattr(self, "_tr_gizli", False):
            en_az[C_TR] = 0
        return en_az

    def _dil_metinleri(self) -> set[str]:
        return {self.topLevelItem(i).child(j).text(C_LANG) for i in range(self.topLevelItemCount())
                for j in range(self.topLevelItem(i).childCount())}

    def _ad_asgarisi(self) -> int:
        """“Belge No. N” kırpılmadan sığsın: girinti (2 düzey) + onay kutusu + metin."""
        metin = "Belge No. " + "0" * len(str(max((self.topLevelItem(i).childCount()
                                                   for i in range(self.topLevelItemCount())), default=1)))
        kutu = self.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, self)
        return 2 * self.indentation() + kutu + self.fontMetrics().horizontalAdvance(metin) + 28

    def _sutunlari_sigdir(self) -> None:
        """Sütunları görünür alana sığdır: “Dil”/“Çevir”/“İşlem” yatay kaydırma gerektirmez.

        Tercih edilen genişlikler sığmıyorsa Dosya · Sayfa, İşlem, Güven, Dil, Çevir, Ad sütunları asgari
        genişliğe kadar kırpılır; “Neden eşleşti?” esnek sütunu ASGARİ 120 px, “Ek / Belge” 110 px korunur
        (KUSUR-14/D11). “Güven” ve “Dil”/“Çevir” asgarileri yazı tipinden ölçülür (KUSUR-17/D14). Asgariler
        bile sığmazsa oranlı küçültme yapılır — hiçbir durumda yatay kaydırma çubuğu çıkmaz.
        """
        h = self.header()
        vw = self.viewport().width()
        if vw < 200:                     # pencere henüz yerleşmedi: ölçüm anlamsız
            return
        h.setMinimumSectionSize(20)      # esnek sütun gerektiğinde küçülebilsin
        en_az = self._asgari_sutunlar()
        # D11: pencere genişlediğinde sütunlar tercih edilen genişliğe geri döner; asgarinin altına inmez.
        genislik = {c: max(w, en_az[c]) for c, w in SUTUN_TERCIH.items()}
        if getattr(self, "_tr_gizli", False):
            genislik[C_TR] = 0                   # gizli sütun yer tutmaz
            # K28: “Çevir” gizliyken boşalan yer “Dil” sütununa verilir; en uzun dil adı (“İngilizce”,
            # “Felemenkçe”…) tam görünür. Gerekirse diğer sütunlar eskisi gibi asgariye kadar kırpılır.
            lfm = self.fontMetrics()
            # SIRA5F F2: hazır çeviri işareti (“ ✓”) dil metnine eklenir; asgari genişlik onunla
            # birlikte ölçülür ki “İngilizce ✓” kırpılmasın.
            # Yalnız ağaçta GEÇEN diller ölçülür: %150 ölçekte "Felemenkçe ✓" için boş yer ayrılmasın.
            dil_tam = max((lfm.horizontalAdvance(a) for a in self._dil_metinleri()), default=0) + DIL_DOLGU
            en_az[C_LANG] = max(en_az[C_LANG], dil_tam)
            genislik[C_LANG] = max(genislik[C_LANG], dil_tam)
        en_az[C_NAME] = max(en_az[C_NAME], self._ad_asgarisi())
        genislik[C_NAME] = max(genislik[C_NAME], en_az[C_NAME])
        neden = NEDEN_EN_AZ
        fazla = sum(genislik.values()) + neden - vw
        for c in (C_FILE, C_ACT, C_CONF, C_LANG, C_TR, C_NAME):
            if fazla <= 0:
                break
            kirp = min(max(genislik[c] - en_az[c], 0), fazla)
            genislik[c] -= kirp
            fazla -= kirp
        if fazla > 0:  # %150 ölçek: önce gerekçe sütunu başlığına kadar daralır (tam metin ipucunda)
            dar = min(neden, self.header().fontMetrics().horizontalAdvance(COLS[C_WHY]) + BASLIK_DOLGU)
            fazla -= neden - dar
            neden = dar
        if fazla > 0:  # asgariler bile sığmıyor: oranlı küçült (kaydırma yerine kırpma)
            # Mac: “İşlem” sütunu küçültülmez; düğmeler kısaltılamaz, kenarlarından kesilir.
            sabit = genislik.get(C_ACT, 0) if plat.mac_mu() else 0
            oran = max(vw - neden - sabit, 160) / max(sum(genislik.values()) - sabit, 1)
            genislik = {c: w if sabit and c == C_ACT else max(int(w * oran), 20) for c, w in genislik.items()}
        for c, w in genislik.items():
            if c == C_TR and getattr(self, "_tr_gizli", False):
                continue
            if h.sectionSize(c) != w:
                h.resizeSection(c, w)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API adı
        super().resizeEvent(event)
        self._sutunlari_sigdir()
        # KUSUR-21c: görünür alan (ör. çekmece yenilenince) daraldığında hedef ek yeniden
        # görünür alana getirilir; hedef tam görünür olduğunda bekleme kendiliğinden biter.
        if self._hedef_ek_gorunur is not None:
            self._hedefe_kaydir()
        elif (self._hedef_ek_son is not None
              and time.monotonic() - self._hedef_zaman < HEDEF_IZLEME_SN):
            # KUSUR-21c: bırakma sonrası çekmece yenilenince ağacın görünür alanı KÜÇÜLÜR; bu
            # yeniden boyutlanma bizim tazeleme turlarımızdan SONRA gelebilir. Son bırakma hedefi
            # bu kısa süre boyunca izlenir: blok kırpıldıysa yeniden ortalanır (kullanıcı uzaklaşıp
            # pencereyi sonradan boyutlandırırsa kaydırma yeri DEĞİŞMEZ).
            grup = self._ek_ogesi(self._hedef_ek_son)
            if grup is not None and not self._hedef_blok_gorunur(grup):
                self._hedef_ek_gorunur = self._hedef_ek_son
                self._hedef_son_durum = None
                self._hedef_deneme = 0
                self._hedefe_kaydir()

    def _group_item(self, g: AnnexGroup) -> QTreeWidgetItem:
        n_act = len(g.active_matches)
        extra = "  ·  yeni ek" if g.is_user_added else ""
        it = QTreeWidgetItem([f"{g.label} — {g.title}      ·  {n_act} belge{extra}"])
        f = QFont(self.font())
        f.setBold(True)
        bg = QBrush(QColor(GRUP_RENK))
        for c in range(len(COLS)):
            it.setFont(c, f)
            it.setBackground(c, bg)
        it.setData(C_NAME, ROLE_ANNEX, g.annex_number)
        it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDropEnabled)
        tip = g.title + (f"\nİspat konusu: {g.evidence_subject}" if g.evidence_subject else "")
        it.setToolTip(C_NAME, tip)
        if g.is_user_added:
            it.setForeground(C_NAME, QBrush(QColor(style.ACCENT_DARK)))
        return it

    def _match_item(self, top: QTreeWidgetItem, g: AnnexGroup, m: MatchResult) -> QTreeWidgetItem:
        rejected = m.status == MatchStatus.USER_REJECTED
        a, b = self.ctl.page_range(m)
        pages = f"s. {a}" if a == b else f"s. {a}–{b}"
        no = "—" if rejected else str(self.ctl.doc_no(m))
        status = STATUS_TEXT[m.status]
        mark = {"Onaylandı": "✓ ", "Elle seçildi": "＋ "}.get(status, "")
        label, kind = style.verbal_badge(m.confidence, m.status)
        dil = LANG_NAMES.get(self.ctl.language_of(m).lower(), self.ctl.language_of(m).upper())
        # SIRA5F F2: yalnız OKUMA — çeviri kaydı var ve kullanılabilir mi (mutasyon YOK).
        ceviri_hazir = m.id in self.ctl.translations and self.ctl.ceviri_izinli(m)
        if ceviri_hazir:
            dil += CEVIRI_HAZIR_ISARET
        it = QTreeWidgetItem(top, [
            f"{mark}Belge No. {no}" + (" · parça" if m.part_of else "") + (f"  ({status})" if rejected else ""),
            f"{self.ctl.file_name(m)} · {pages}",
            label,   # yüzde yok; kanıt puanı yalnız ipucunda
            m.rationale,
            dil,
            "",
            "",
        ])
        it.setData(C_NAME, ROLE_MATCH, m.id)
        it.setSizeHint(C_ACT, QSize(0, ROW_H))   # düğmeler (22 px) QSS dolgusu düşülünce sığsın
        it.setData(C_CONF, ROLE_CONF, m.confidence)
        it.setData(C_CONF, ROLE_REJECTED, rejected)
        it.setData(C_CONF, ROLE_KIND, kind)
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
        # SIRA3I I4 (kullanıcı isteği 03.11.2026): her BELGE satırının EN SOLUNDA onay kutusu
        # (ek başlığı satırında YOK). Kutu başlangıçta boş; seçimle eşzamanlı tutulur.
        it.setFlags(flags | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(C_NAME, Qt.CheckState.Unchecked)
        if self.ctl.is_foreign(m) and features.yerel_ceviri_etkin():  # Türkçe belgede "Çevir" kutusu anlamsız
            it.setCheckState(C_TR, Qt.CheckState.Checked if m.translate else Qt.CheckState.Unchecked)
        else:
            it.setText(C_TR, "—")
            it.setTextAlignment(C_TR, Qt.AlignmentFlag.AlignCenter)
        it.setTextAlignment(C_LANG, Qt.AlignmentFlag.AlignCenter)
        if ceviri_hazir:      # SIRA5F F2: “✓” işaretinin anlamı satır ipucunda yazılı
            it.setToolTip(C_LANG, CEVIRI_HAZIR_IPUCU)
        ev = "\n".join(f"• {e.field}: {e.value}" for e in m.evidence)
        tip = f"{label}\n{m.rationale}"
        if m.status == MatchStatus.MANUAL:
            tip += "\nBu eşleşmeyi siz seçtiniz."
        else:   # yüzde yalnız burada ve "kanıt puanı" adıyla
            tip += f"\nAyrıntılar: kanıt puanı %{m.confidence:.0f}"
        tip += (f"\n\nDayanaklar:\n{ev}" if ev else "")
        tip += "\n\nYanlışsa “Değiştir” ile klasörden başka bir belge seçebilirsiniz."
        tip += "\nSürükleyerek sırayı değiştirebilir veya başka eke taşıyabilirsiniz."
        for c in (C_NAME, C_FILE, C_CONF, C_WHY):
            it.setToolTip(c, tip)
        if rejected:
            gray = QBrush(QColor(style.MUTED))
            f = QFont(self.font())
            f.setStrikeOut(True)
            for c in (C_NAME, C_FILE, C_WHY, C_LANG):
                it.setForeground(c, gray)
                it.setFont(c, f)
        return it

    # ----------------------------------------------------------------- olaylar
    def selected_match_id(self) -> Optional[str]:
        it = self.currentItem()
        return it.data(C_NAME, ROLE_MATCH) if it else None

    # ------------------------------------------------- H6 (3.B(f)): çoklu seçim
    def _secili_belge_kimlikleri(self) -> list[str]:
        """Seçili BELGE satırlarının eşleşme kimlikleri — AĞAÇ SIRASIYLA.

        Seçim kuralı: çoklu seçim yalnız belge satırlarından oluşur; ek başlık satırı ile belge
        satırı karışık seçilirse belgeler tercih edilir (başlıklar listeye girmez). Ağaç sırası
        `topLevelItemCount`/`childCount` üzerinden yürünerek kurulur; `selectedItems()` sırası
        tıklama sırasıdır ve taşıma sırasını bozabilir.
        """
        # NOT: `QTreeWidgetItem` PyQt6'da HASH'lenemez (set/dict anahtarı olamaz) — kimlik
        # karşılaştırması listeyle yapılır (Shiboken sarmalayıcıları `is` ile aynı nesnedir).
        secili = [it for it in self.selectedItems() if it is not None]
        out: list[str] = []
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            for j in range(top.childCount()):
                it = top.child(j)
                if any(it is s for s in secili):
                    mid = it.data(C_NAME, ROLE_MATCH)
                    if mid and mid not in out:
                        out.append(str(mid))
        return out

    # --------------------- SIRA3I I4 (kullanıcı isteği 03.11.2026): belge satırlarında onay kutusu
    def _belge_ogeleri(self) -> list[QTreeWidgetItem]:
        """Ağaçtaki BELGE satırları (ek başlıkları hariç), görünüm sırasıyla."""
        out: list[QTreeWidgetItem] = []
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            for j in range(top.childCount()):
                it = top.child(j)
                if it.data(C_NAME, ROLE_MATCH):
                    out.append(it)
        return out

    def secim_sayisi(self) -> int:
        """Seçili BELGE sayısı (ağaç kartı başlığındaki "N belge seçili" sayacı)."""
        return len(self._secili_belge_kimlikleri())

    def kutu_dikdortgeni(self, it: QTreeWidgetItem, sutun: int = C_NAME) -> QRect:
        """Onay kutusunun (check indicator) viewport koordinatındaki dikdörtgeni."""
        r = self.visualItemRect(it)
        opt = QStyleOptionViewItem()
        opt.initFrom(self)
        opt.rect = QRect(r.left(), r.top(), max(r.width(), 40), r.height())
        opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        opt.checkState = it.checkState(sutun)
        return self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, self)

    def _secim_kutularini_esitle(self) -> None:
        """Seçim modelini onay kutularına yansıtır (kutular seçimden türetilir)."""
        if self._senkron:
            return
        self._senkron = True
        try:
            for it in self._belge_ogeleri():
                durum = Qt.CheckState.Checked if it.isSelected() else Qt.CheckState.Unchecked
                if it.checkState(C_NAME) != durum:
                    it.setCheckState(C_NAME, durum)
        finally:
            self._senkron = False

    def _kutu_degisti(self, it: QTreeWidgetItem) -> None:
        """Kutuya tıklama satırı seçime ekler/çıkarır (Ctrl+tıklama gibi, diğerleri korunur)."""
        if self._senkron or not it.data(C_NAME, ROLE_MATCH):
            return
        isaretli = it.checkState(C_NAME) == Qt.CheckState.Checked
        if it.isSelected() == isaretli:        # seçimle ilgisiz bir veri değişimi
            return
        self._senkron = True
        try:
            it.setSelected(isaretli)
        finally:
            self._senkron = False
        self._secim_kutularini_esitle()
        self._sayaci_yayin()

    def _sayaci_yayin(self) -> None:
        """Seçili belge sayısını yukarı bildirir (sayaç etiketi `MainWindow`dadır)."""
        self.secimDegisti.emit(self.secim_sayisi())

    def mousePressEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        """SIRA3I I4: kutuya tıklama SEÇİMİ SİLMEZ (Ctrl+tıklama gibi); diğerleri normal.

        Qt'nin varsayılan davranışında kutuya tıklamak seçimi tek satıra indiriyordu; bu yüzden
        kutuyu kendimiz çeviririz (`itemChanged` → `_kutu_degisti` seçimi eşitler) ve olayı
        yutmadan döneriz. Kutu DIŞINA yapılan tıklamalar normal seçim/sürükleme davranışını korur.
        """
        if event.button() == Qt.MouseButton.LeftButton and not self._building:
            nokta: QPoint = event.position().toPoint()
            it = self.itemAt(nokta)
            if it is not None and it.data(C_NAME, ROLE_MATCH):
                if self.kutu_dikdortgeni(it).adjusted(-2, -2, 2, 2).contains(nokta):
                    yeni = (Qt.CheckState.Unchecked if it.checkState(C_NAME) == Qt.CheckState.Checked
                            else Qt.CheckState.Checked)
                    it.setCheckState(C_NAME, yeni)      # itemChanged → _kutu_degisti
                    event.accept()
                    return
        super().mousePressEvent(event)

    def _on_selection_changed(self) -> None:
        """Seçim değişti: ek başlıklarını seçimden çıkarır, belge kimliklerini yayınlar (H6).

        Tek doğruluk kaynağı Qt'nin seçim modelidir; başlık satırları çoklu seçime dahil
        EDİLMEZ (kural tests/test_coklu_secim.py başında belgelendi). Aynı seçim iki kez
        yayınlanmaz; boş seçimde yayın YOK (başlık tıklaması önizlemeyi bozmasın — mevcut
        tekli davranış `_on_current` üzerinden korunur).
        """
        if self._building:
            return
        secili = list(self.selectedItems())
        basliklar = [it for it in secili if it is not None and not it.data(C_NAME, ROLE_MATCH)]
        if basliklar:                     # karışık seçim: belgeler tercih edilir
            self.blockSignals(True)
            try:
                for it in basliklar:
                    it.setSelected(False)
            finally:
                self.blockSignals(False)
        kimlikler = self._secili_belge_kimlikleri()
        # SIRA3I I4: kutular SEÇİMDEN türetilir (tek doğruluk kaynağı seçim modelidir) ve sayaç
        # her seçim değişiminde — boş seçim dahil — tazelenir.
        self._secim_kutularini_esitle()
        self._sayaci_yayin()
        if not kimlikler:
            self._son_yayin = []          # boş seçim yayınlanmaz ama son durum tazelenir
            return
        if kimlikler == self._son_yayin:
            return
        self._son_yayin = list(kimlikler)
        self.matchesSelected.emit(list(kimlikler))

    def _on_current(self, cur: Optional[QTreeWidgetItem], _prev) -> None:
        if self._building or cur is None:
            return
        # H6: çoklu BELGE seçiminde önizleme `matchesSelected` ile yönetilir; Ctrl+tıklamaların
        # ürettiği currentItemChanged tekli önizlemeyi ezmesin.
        if len(self._secili_belge_kimlikleri()) > 1:
            return
        mid = cur.data(C_NAME, ROLE_MATCH)
        if mid is None and cur.childCount():
            mid = cur.child(0).data(C_NAME, ROLE_MATCH)
        if mid:
            self.matchSelected.emit(mid)

    def _on_item_changed(self, it: QTreeWidgetItem, col: int) -> None:
        if self._building:
            return
        if col == C_NAME:
            # SIRA3I I4: onay kutusu değişti → satır seçime eklenir/çıkarılır (Ctrl+tıklama gibi).
            self._kutu_degisti(it)
            return
        if col != C_TR or not features.yerel_ceviri_etkin():   # yerel çeviri askıda: kutu işlenmez
            return
        mid = it.data(C_NAME, ROLE_MATCH)
        if mid:
            isaretli = it.checkState(C_TR) == Qt.CheckState.Checked
            try:
                if self.session is not None:
                    self.session.set_translate(mid, isaretli)
                else:
                    self.ctl.set_translate(mid, isaretli)  # geriye uyum (session=None)
            except ValueError as e:   # D1/KUSUR-1: aşama düştüyse çökme yok, ileti göster
                self._problem(e)
                # Kutuyu eski hâline döndür (motor yazmadı); sinyal yeniden tetiklenmesin.
                if hasattr(it, "setCheckState"):
                    self.blockSignals(True)
                    try:
                        it.setCheckState(C_TR, Qt.CheckState.Unchecked if isaretli
                                         else Qt.CheckState.Checked)
                    finally:
                        self.blockSignals(False)
                return
            self.edited.emit()

    def _context_menu(self, pos) -> None:
        from PyQt6.QtWidgets import QMenu

        it = self.itemAt(pos)
        mid = it.data(C_NAME, ROLE_MATCH) if it else None
        if not mid:
            return
        menu = QMenu(self)
        a_rep = menu.addAction("Yerine Belge Seç…")
        a_ok = menu.addAction("Onayla")
        a_no = menu.addAction("Reddet")
        act = menu.exec(self.viewport().mapToGlobal(pos))
        if act is a_rep:
            self.replaceRequested.emit(mid)
        elif act is a_ok:
            self._set_status(mid, MatchStatus.USER_CONFIRMED)
        elif act is a_no:
            self._set_status(mid, MatchStatus.USER_REJECTED)

    def _set_status(self, match_id: str, status: MatchStatus) -> None:
        try:
            if self.session is not None:
                self.session.set_status(match_id, status)
            else:
                self.ctl.set_status(match_id, status)  # geriye uyum (session=None)
        except ValueError as e:   # D1/KUSUR-1: aşama düştüyse çökme yok, ileti göster
            self._problem(e)
            return
        QTimer.singleShot(0, self._after_edit)

    def _problem(self, exc: Exception) -> None:
        """Oturum yazma çağrısı reddedildiğinde çökme yerine kullanıcıya ileti gösterir."""
        mesaj = str(exc) or type(exc).__name__
        log.warning("Ağaç düzenlemesi uygulanamadı: %s", mesaj)
        self.problemRaised.emit(mesaj)

    def _after_edit(self) -> None:
        hedef, self._hedef_ek = self._hedef_ek, None
        self.refresh()
        if hedef is not None:
            self._hedefi_goster(hedef)
        self.edited.emit()

    def _hedefi_goster(self, ek: int) -> None:
        """Bırakma/taşıma sonrası hedef ek satırını (ve ALT satırlarını) görünür alana getirir.

        KUSUR-24: ağaç yeniden kurulunca kaydırma en üste sıçrıyordu; hedef satır ZATEN tamamen
        görünüyorsa kaydırma konumu DEĞİŞMEZ.
        KUSUR-21c (SIRA3G G3): 1280×720'de bırakma sonrası eklenen ALT satır yarı kırpık
        kalıyordu. Hedef satır + alt satırlar TEK bir blok gibi `PositionAtCenter` ile
        ortalanır; blok görünür alandan yüksekse hedef satır üstte kalır.
        """
        grup = self._ek_ogesi(int(ek))
        if grup is None:
            return
        if grup.parent() is None:
            grup.setExpanded(True)
        # Taşınan belge satırı hedef eke aitse onu koru; değilse (çekmeceden ekleme) grup satırını seç.
        mevcut = self.currentItem()
        oge = (mevcut if mevcut is not None and mevcut is not grup and self.hedef_ek(mevcut) == int(ek)
               else grup)
        if self.currentItem() is not oge:
            self.setCurrentItem(oge)
        # KUSUR-21c: hedef satır + alt satırlar bloğu ortalanır. `refresh()` ile yeniden kurulan
        # ağaçta yerleşim ve kaydırma çubuğu aralığı HENÜZ güncellenmemiştir; ayrıca çekmece
        # yenilenince ağacın görünür alanı KÜÇÜLÜR (elle ölçüldü: 179 → 171 px). Bu yüzden hedef
        # "görünür olana kadar" beklemede tutulur: hemen, bir sonraki olay döngüsünde ve görünüm
        # yeniden boyutlandığında yeniden uygulanır (bkz. `_hedefe_kaydir`, `resizeEvent`).
        self._hedef_ek_son = int(ek)             # KUSUR-21c: görünür alan sonradan daralırsa düzeltilsin
        self._hedef_zaman = time.monotonic()
        self._hedef_ek_gorunur = int(ek)
        self._hedef_son_durum = None
        self._hedef_deneme = 0
        self._hedefe_kaydir()

    def _hedef_blok_yuksekligi(self, grup: QTreeWidgetItem) -> int:
        """Hedef satır + alt satırların toplam piksel yüksekliği (satırlar farklı yükseklikte)."""
        r = self.visualItemRect(grup)
        toplam = r.height() if r.isValid() and r.height() > 0 else self.sizeHintForRow(0)
        for i in range(grup.childCount()):
            rc = self.visualItemRect(grup.child(i))
            h = rc.height() if rc.isValid() and rc.height() > 0 else self.sizeHintForRow(0)
            toplam += max(h, 0)
        return max(toplam, 0)

    def _hedef_blok_gorunur(self, grup: QTreeWidgetItem) -> bool:
        """Hedef blok görünür alanda mı? Blok sığmıyorsa hedef SATIRIN görünmesi yeter."""
        r = self.visualItemRect(grup)
        vh = self.viewport().height()
        if not r.isValid() or vh <= 0:
            return False
        if self._hedef_blok_yuksekligi(grup) > vh:      # blok sığmaz: hedef satır yeter
            return r.top() >= 0 and r.bottom() <= vh
        return r.top() >= 0 and r.top() + self._hedef_blok_yuksekligi(grup) <= vh

    def _hedefe_kaydir(self) -> None:
        """Bekleyen hedef eki görünür alana getirir; YERLEŞİM OTURUNCA beklemeden çıkarır.

        KUSUR-21c: ilk turda satır yükseklikleri/kaydırma aralığı henüz oturmamış olabilir —
        ölçülen aralık (ör. maks. 513) gerçek aralıktan (521) küçük çıkar, değer kırpılır ve blok
        görünür alanın altında kırpık kalır. Bu yüzden "tam göründü" kararı tek başına yetmez:
        (maksimum, görünür alan yüksekliği, değer) İKİ tur üst üste aynı olmalı.
        """
        ek = self._hedef_ek_gorunur
        grup = self._ek_ogesi(int(ek)) if ek is not None else None
        if grup is None:
            self._hedef_ek_gorunur = None
            return
        try:
            # Yeniden kurulan ağaçta bekleyen yerleşimi HEMEN uygula: kaydırma çubuğu aralığı
            # güncellenmeden hesaplanan değer yanlış yere kırpılırdı (KUSUR-21c).
            self.executeDelayedItemsLayout()
        except (AttributeError, RuntimeError):     # alternatif Qt sürümü / silinmiş görünüm
            pass
        self._hedef_blogu_ortala(grup)
        bar = self.verticalScrollBar()
        durum = (bar.maximum(), self.viewport().height(), bar.value())
        oturdu = durum == self._hedef_son_durum
        self._hedef_son_durum = durum
        if oturdu and self._hedef_blok_gorunur(grup):
            self._hedef_ek_gorunur = None
            return
        self._hedef_deneme += 1
        if self._hedef_deneme >= 8:                # güvenlik: sonsuz yeniden deneme olmasın
            log.warning("Hedef ek (EK-%s) görünür alana tam getirilemedi", ek)
            self._hedef_ek_gorunur = None
            return
        QTimer.singleShot(0, self._hedefe_kaydir_gecikmis)

    def _hedefe_kaydir_gecikmis(self) -> None:
        """Yerleşim oturduktan sonra (QTimer 0) kaydırmayı bir kez daha dener."""
        try:
            self._hedefe_kaydir()
        except RuntimeError:                       # pencere bu arada kapatıldı: çökme yok
            pass

    def _hedef_blogu_ortala(self, grup: QTreeWidgetItem) -> None:
        """Hedef satır + alt satırlar bloğunu görünür alanın ortasına getirir (KUSUR-21c).

        Blok görünür alandan yüksekse hedef satır en üstte tutulur (alt satırlar kaydırılarak
        görülür). Kaydırma çubuğu değeri, satırın içerikteki MUTLAK konumundan hesaplanır ve
        çubuğun sınırlarına kırpılır (KUSUR-21c: önceki sürümde işaret tersti; hedef satır
        görünür alanın 4 px altına düşüyordu).
        """
        r = self.visualItemRect(grup)
        vh = self.viewport().height()
        if not r.isValid() or vh <= 0:
            return
        blok = self._hedef_blok_yuksekligi(grup)
        hedef_ust = 0 if blok > vh else max(0, (vh - blok) // 2)
        bar = self.verticalScrollBar()
        mutlak_ust = r.top() + bar.value()          # satırın içerikteki y konumu
        yeni = max(bar.minimum(), min(mutlak_ust - hedef_ust, bar.maximum()))
        if yeni != bar.value():
            bar.setValue(yeni)

    # --------------------------------------------- çekmeceden sürükle - bırak (3.7a)
    def hedef_ek(self, item: Optional[QTreeWidgetItem]) -> Optional[int]:
        """Bırakılan öğenin eki: ek grup satırı ya da ek altındaki belge satırı → ek numarası.

        Ek ile ilgisi olmayan öğe (kök/boşluk) → ``None``; bu durumda yazma yapılmaz.
        """
        cur = item
        while cur is not None:
            n = cur.data(C_NAME, ROLE_ANNEX)
            if n is not None:
                return int(n)
            cur = cur.parent()
        return None

    def _ek_ogesi(self, ek: int) -> Optional[QTreeWidgetItem]:
        """Verilen ek numarasının grup satırı."""
        for i in range(self.topLevelItemCount()):
            it = self.topLevelItem(i)
            if it.data(C_NAME, ROLE_ANNEX) == ek:
                return it
        return None

    def _vurgula(self, ek: Optional[int]) -> None:
        """Bırakma hedefi ek satırını vurgular (drop indicator); ``None`` → yalnız temizler.

        KUSUR-20: öğe zemin fırçası QSS ile ezildiği için görünür vurgu `paintEvent` içinde
        viewport'a çizilir (bkz. `_vurguyu_ciz`).
        """
        self._vurgu_temizle()
        if ek is None:
            return
        it = self._ek_ogesi(int(ek))
        if it is None:
            return
        self._vurgu_oge = it
        firca = QBrush(QColor(VURGU_RENK))
        for oge in self._vurgu_ogeleri():   # başlık + altındaki belge/alt belge satırları
            for c in range(len(COLS)):
                oge.setBackground(c, firca)
        self.viewport().update()

    def _vurgu_temizle(self) -> None:
        """Vurguyu kaldırır (satır silinmişse de çökmez)."""
        it = self._vurgu_oge
        ogeler = self._vurgu_ogeleri()      # başlık + alt satırlar (hâlâ `_vurgu_oge` dolu)
        self._vurgu_oge = None
        self.viewport().update()
        if it is None:
            return
        try:
            baslik = QBrush(QColor(GRUP_RENK))
            for oge in ogeler:
                firca = baslik if oge is it else QBrush()   # belge satırı: özel zemin yok (QSS)
                for c in range(len(COLS)):
                    oge.setBackground(c, firca)
        except RuntimeError:   # satır bu arada silinmiş (C++ nesnesi yok) — çökme yok
            pass

    def _vurgu_dikdortgeni(self) -> Optional[QRect]:
        """Vurgulanan ek BAŞLIK satırının viewport koordinatlarındaki dikdörtgeni (görünmüyorsa ``None``)."""
        it = self._vurgu_oge
        if it is None:
            return None
        try:
            r = self.visualItemRect(it)
        except RuntimeError:   # satır silinmiş
            self._vurgu_oge = None
            return None
        if not r.isValid() or r.height() <= 0 or r.isEmpty():
            return None
        # Satır tam genişlikte çizilir (grup satırı ilk sütunda birleştirilmiş olsa da).
        return QRect(0, r.top(), self.viewport().width(), r.height())

    def _vurgu_ogeleri(self) -> list[QTreeWidgetItem]:
        """Hedef ek başlığı + ALTINDAKİ tüm belge/alt belge satırları (3.B(a))."""
        kok = self._vurgu_oge
        if kok is None:
            return []
        out: list[QTreeWidgetItem] = []
        try:
            self._alt_ogeleri_topla(kok, out)
        except RuntimeError:   # satır bu arada silinmiş (C++ nesnesi yok) — çökme yok
            self._vurgu_oge = None
            return []
        return out

    def _alt_ogeleri_topla(self, oge: QTreeWidgetItem, out: list[QTreeWidgetItem]) -> None:
        """Öğeyi ve tüm alt öğelerini derinlemesine toplar (alt belge satırları dahil)."""
        out.append(oge)
        for i in range(oge.childCount()):
            self._alt_ogeleri_topla(oge.child(i), out)

    def _vurgu_satirlari(self) -> list[tuple[QRect, bool]]:
        """Vurgulanacak satırların viewport'a KIRPILMIŞ dikdörtgenleri ve başlık olup olmadıkları.

        Başlık satırı kaydırmayla görünür alan dışındaysa yalnız görünen belge satırları döner;
        böylece ≥15 belgeli eklerde de bırakma hedefi ekranda belirgin kalır.
        """
        vp = self.viewport().rect()
        out: list[tuple[QRect, bool]] = []
        for oge in self._vurgu_ogeleri():
            try:
                r = self.visualItemRect(oge)
            except RuntimeError:
                continue
            if not r.isValid() or r.height() <= 0 or r.isEmpty():
                continue
            kutu = QRect(0, r.top(), vp.width(), r.height()).intersected(vp)
            if kutu.isEmpty() or kutu.height() <= 0:
                continue
            out.append((kutu, oge is self._vurgu_oge))
        return out

    def _vurguyu_ciz(self) -> None:
        """Hedef grubun zeminini + 2 px çerçevesini satırların ÜSTÜNE çizer (QSS'ten bağımsız).

        Başlık satırı daha koyu (VURGU_ZEMIN_ALFA) ve kendi çerçeveli; belge/alt belge satırları
        daha açık (VURGU_BELGE_ALFA) ama belirgin. Tüm grup tek blok gibi çerçevelenir.
        """
        satirlar = self._vurgu_satirlari()
        if not satirlar:
            return
        vp = self.viewport().rect()
        p = QPainter(self.viewport())
        try:
            vurgu = QColor(VURGU_CERCEVE)
            # Vurgu koyu grafittir; koyu zeminde görünmez kalmasın diye orada açık renge döner.
            if self.viewport().palette().color(self.viewport().backgroundRole()).lightness() < 110:
                vurgu = QColor("#FFFFFF")
            belge_zemini = QColor(vurgu)
            belge_zemini.setAlpha(VURGU_BELGE_ALFA)
            baslik_zemini = QColor(vurgu)
            baslik_zemini.setAlpha(VURGU_ZEMIN_ALFA)
            kalem = QPen(QColor(vurgu))
            kalem.setWidth(2)
            # 1) Belge/alt belge satırları: açık ama QSS'ten bağımsız belirgin zemin
            for r, baslik in satirlar:
                if not baslik:
                    p.fillRect(r, belge_zemini)
            # 2) Grubun tamamı tek blok gibi çerçevelenir (görünen kısım)
            ust = min(r.top() for r, _b in satirlar)
            alt = max(r.bottom() for r, _b in satirlar)
            blok = QRect(0, ust, vp.width(), alt - ust + 1).intersected(vp)
            p.setPen(kalem)
            p.setBrush(Qt.BrushStyle.NoBrush)
            if blok.height() > 4:
                p.drawRect(blok.adjusted(1, 1, -2, -2))
            # 3) Başlık satırı: daha koyu zemin + kendi çerçevesi (belge satırlarından ayrışsın)
            for r, baslik in satirlar:
                if baslik:
                    p.fillRect(r, baslik_zemini)
                    p.setPen(kalem)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(r.adjusted(1, 1, -2, -2))
        finally:
            p.end()

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        super().paintEvent(event)
        self._vurguyu_ciz()
        self._birakma_cizgisini_ciz()

    # ------------------------------------- ağaç içi sürükleme: aralık + kalın çizgi (3.B(b))
    def _birakma_sinirlari(self, nokta) -> tuple[Optional[QTreeWidgetItem], Optional[QTreeWidgetItem]]:
        """İmlecin yerine göre ``(çizginin üstündeki satır, altındaki satır)``.

        Belge satırları `ItemIsDropEnabled` taşımadığı için Qt `AboveItem/BelowItem` HESAPLAMIYOR
        (her zaman `OnItem` döner; bu yüzden ekleme çizgisi de hiç çizilmiyordu). Sınır bu yüzden
        imlecin satır içindeki yerinden ÖLÇÜLÜR: satırın üst yarısı → satırın ÖNÜNE, alt yarısı →
        satırın ARKASINA. `_birakma_yeri` (bırakma) aynı kuralı kullanır; gösterilen çizgi ile
        belgenin düştüğü yer ayrışmaz. Ek başlığı/boşluk → ``(None, None)``.
        """
        hedef = self.itemAt(nokta)
        if hedef is None or hedef.parent() is None:
            return None, None
        r = self.visualItemRect(hedef)
        if not r.isValid() or r.height() <= 0:
            return None, None
        if nokta.y() < r.top() + r.height() // 2:      # satırın üst yarısı: ÖNÜNE bırakılır
            return self.itemAbove(hedef), hedef
        return hedef, self.itemBelow(hedef)

    def _satir_boyu_ayarla(self, oge: Optional[QTreeWidgetItem], yukseklik: int) -> None:
        """Satırın görünen boyunu ayarlar (belge satırı: “İşlem”, ek başlığı: ad sütunu).

        ``yukseklik<=0`` ek başlığında varsayılan boya döner (belge satırı ROW_H'tan küçülmez).
        """
        if oge is None:
            return
        if oge.parent() is None:      # ek grup satırı (ilk sütunda birleştirilmiş)
            oge.setSizeHint(C_NAME, QSize(0, yukseklik) if yukseklik > 0 else QSize())
        else:
            oge.setSizeHint(C_ACT, QSize(0, max(int(yukseklik), ROW_H)))

    def _aralik_animasyonu(self, hedef: float) -> None:
        """Açık aralığı `hedef` piksele YUMUŞAKÇA taşır (tek animasyon nesnesi yeniden kullanılır)."""
        if self._aralik_anim is None:
            a = QVariantAnimation(self)
            a.setDuration(ARALIK_SURE_MS)
            a.setEasingCurve(QEasingCurve.Type.InOutQuad)
            a.valueChanged.connect(self._aralik_uygula)
            a.finished.connect(self._aralik_bitti)
            self._aralik_anim = a
        a = self._aralik_anim
        a.stop()
        a.setStartValue(float(self._aralik_deger))
        a.setEndValue(float(hedef))
        a.start()

    def _aralik_uygula(self, deger) -> None:
        """Animasyon değerini YALNIZ ilgili satırın boyuna uygular (ağaç yeniden kurulmaz)."""
        self._aralik_deger = float(deger)
        oge = self._birakma_oge
        if oge is None:
            return
        try:
            self._satir_boyu_ayarla(oge, self._birakma_taban + int(round(self._aralik_deger)))
            self.doItemsLayout()       # tek satırın boyu değişti: yeniden düzenleme minimum
        except RuntimeError:           # satır bu arada silinmiş (C++ nesnesi yok)
            self._birakma_oge = None
            return
        self.viewport().update()

    def _aralik_bitti(self) -> None:
        """Animasyon bitti: kapanma tamamlandıysa satır boyunu eski değerine döndürür."""
        if self._aralik_deger <= 0.5:
            self._aralik_geri_yukle()

    def _aralik_geri_yukle(self) -> None:
        """Açılan aralığı sıfırlar ve satır boyunu ilk hâline döndürür."""
        oge, self._birakma_oge = self._birakma_oge, None
        self._birakma_alt = None
        self._aralik_deger = 0.0
        if oge is not None:
            try:
                self._satir_boyu_ayarla(oge, 0 if oge.parent() is None else ROW_H)
                self.doItemsLayout()
            except RuntimeError:
                pass
        self.viewport().update()

    def _araligi_kapat(self, aninda: bool = False) -> None:
        """Açık aralığı kapatır (`aninda` → animasyonsuz: bırakma/ayrılma/yenileme)."""
        if self._birakma_oge is None:
            if aninda and self._aralik_anim is not None:
                self._aralik_anim.stop()
                self._aralik_deger = 0.0      # KUSUR-28: yeni sınır 0'dan açılsın
            return
        if aninda:
            if self._aralik_anim is not None:
                self._aralik_anim.stop()
            self._aralik_geri_yukle()
            return
        self._aralik_animasyonu(0.0)

    def _birakma_guncelle(self, nokta) -> None:
        """İmlecin yerine göre satır aralığını açar / taşır / kapatır (ağaç içi sürükleme).

        KUSUR-28: sınır DEĞİŞTİĞİNDE önceki aralık ANINDA kapatılır (satır boyu eski hâline döner,
        açık aralık değeri 0'lanır), yeni sınır `0 → ARALIK_AZAMI` animasyonuyla açılır. Aksi hâlde
        animasyonun başlangıç değeri önceki aralıktan (10) geliyor, başlangıç = bitiş = 10 olduğu
        için `valueChanged` hiç gelmiyor ve yeni satırda aralık açılmıyordu (yalnız kalın çizgi
        kalıyordu).
        """
        ust, alt = self._birakma_sinirlari(nokta)
        if ust is self._birakma_oge and alt is self._birakma_alt:
            return                            # sınır değişmedi: animasyon yeniden başlamaz
        if ust is None:
            self._araligi_kapat()
            return
        self._araligi_kapat(aninda=True)      # önceki sınır kapanır (değer 0, satır boyu döner)
        try:
            r = self.visualItemRect(ust)
        except RuntimeError:                  # satır bu arada silinmiş (C++ nesnesi yok)
            return
        if not r.isValid() or r.height() <= 0:
            return
        self._birakma_taban = r.height()
        self._birakma_oge = ust
        self._birakma_alt = alt
        self._aralik_animasyonu(float(ARALIK_AZAMI))

    def _birakma_cizgisini_ciz(self) -> None:
        """Bırakma sınırına KALIN vurgu çizgisi çizer (açılan aralığın ortasına, QSS'ten bağımsız)."""
        ust = self._birakma_oge
        if ust is None:
            return
        try:
            ru = self.visualItemRect(ust)
            ra = self.visualItemRect(self._birakma_alt) if self._birakma_alt is not None else QRect()
        except RuntimeError:               # satır silinmiş
            return
        if not ru.isValid() or ru.height() <= 0:
            return
        vp = self.viewport().rect()
        alt_ust = ra.top() if (ra.isValid() and ra.height() > 0) else ru.bottom() + 1
        ara = max(alt_ust - ru.bottom() - 1, 0)          # açılan aralık (px)
        y = ru.bottom() + 1 + ara // 2                   # çizgi aralığın ORTASINDA
        kalem = QRect(0, y - BIRAKMA_CIZGI_KALINLIK // 2,
                      vp.width(), BIRAKMA_CIZGI_KALINLIK).intersected(vp)
        if kalem.isEmpty():
            return
        p = QPainter(self.viewport())
        try:
            p.fillRect(kalem, QColor(VURGU_CERCEVE))
        finally:
            p.end()

    def _birakma_yeri(self, nokta, mid) -> tuple[Optional[int], Optional[int]]:
        """Bırakma noktasından ``(ek numarası, eklenecek sıra)`` — geçersizse ``(None, None)``.

        `_birakma_sinirlari` ile AYNI kural (üst yarı → satırın önüne, alt yarı → arkasına), böylece
        kullanıcıya gösterilen çizgi ile belgenin gerçekten düştüğü yer ayrışmaz.
        `mid`: sürüklenen eşleşme kimliği; çoklu taşımada (H6) kimlik listesi verilebilir —
        hepsi sıra hesabından düşülür.
        """
        haric = {str(mid)} if isinstance(mid, str) else {str(m) for m in (mid or []) if m}
        hedef = self.itemAt(nokta)
        if hedef is None:
            return None, None
        ek = self.hedef_ek(hedef)
        if ek is None:
            return None, None
        parent = hedef.parent()
        if parent is None:                 # ek başlığı → grubun sonuna eklenir
            return int(ek), None
        _ust, alt = self._birakma_sinirlari(nokta)
        sonra = alt is not hedef          # alt satır hedefin kendisiyse: hedefin ÖNÜNE
        idx = parent.indexOfChild(hedef) + (1 if sonra else 0)
        position = 0
        for i in range(idx):
            cid = parent.child(i).data(C_NAME, ROLE_MATCH)
            if cid and cid not in haric:   # sürüklenen satır(lar) kendi sırasına sayılmaz
                position += 1
        return int(ek), position

    def drop_unmatched(self, kimlikler, ek: Optional[int]) -> bool:
        """Çekmeceden gelen belgeleri `ek`e atar; hedef/oturum geçersizse sessizce ``False``.

        `kimlikler`: ``(document_id, segment_id | None)`` çiftleri (çekmece görünüm sırasıyla).
        Yazma çağrısı oturum üzerinden gider: tek belgede `CaseSession.assign`, birden çok
        belgede `CaseSession.assign_many` (atomik, TEK geri alma adımı; 3.7b). İşlem Geri Al
        ile döner (motor anlık görüntüyü kendisi saklar).
        """
        ogeler = [(str(d), (str(s) if s is not None else None)) for d, s in (kimlikler or [])]
        if not ogeler:
            return False
        try:
            n = int(ek) if ek is not None else None
        except (TypeError, ValueError):
            return False
        if n is None:
            return False
        if self.session is None:   # geriye uyum yolu yok: yazma çağrısı yalnız oturumda
            self._problem(ValueError("Belge eklemek için açık bir dava oturumu gerekli."))
            return False
        try:
            if len(ogeler) > 1:      # 3.7b: çoklu bırakma atomik + tek geri alma adımı
                self.session.assign_many(n, ogeler)
            else:
                self.session.assign(n, *ogeler[0])
        except ValueError as e:    # D1/KUSUR-1: aşama/eşleşme yoksa çökme değil ileti
            self._problem(e)
            return False
        self._hedef_ek = n        # KUSUR-24: bırakılan ekin satırı görünür ve seçili kalsın
        self._after_edit()
        return True

    def _cekmece_paketi_mi(self, event) -> bool:
        """Olay çekmeceden gelen belge paketini mi taşıyor (ağaç içi taşıma değil)?"""
        md = event.mimeData() if event is not None else None
        return md is not None and md.hasFormat(MIME_UNMATCHED)

    def _agac_ici_paketi_mi(self, event) -> bool:
        """Olay ağaç İÇİ taşıma paketini mi taşıyor (geçerli bir belge satırı sürükleniyor mu)?"""
        md = event.mimeData() if event is not None else None
        if md is None or not md.hasFormat(MIME_AGAC_ICI):
            return False
        it = self.currentItem()
        return it is not None and it.data(C_NAME, ROLE_MATCH) is not None

    def _agac_ici_kabul(self, event) -> None:
        """Ağaç içi taşımayı Qt kabul etmediyse kendimiz kabul ederiz (aralık/çizgi için şart).

        Qt kabul edilmeyen bir `DragEnter` sonrasında `DragMove`/`Drop` olaylarını hiç göndermiyor;
        bu yüzden aralık animasyonu ve kalın ekleme çizgisi hiç çalışmıyordu.
        """
        if not event.isAccepted() and self._agac_ici_paketi_mi(event):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()

    # ---------------------------------- H4 (3.B(d)): ağaçtan çekmeceye sürükleme
    def surukleme_paketi(self, ogeler=None) -> Optional[QMimeData]:
        """Sürükleme paketi: Qt'nin ağaç içi paketi + belge (eşleşme) kimlikleri (H4).

        `ogeler` verilmezse seçili satırlar kullanılır. Pakete YALNIZ belge satırları girer;
        ek başlık satırı seçiliyse paket ``None`` döner (sürükleme başlamaz, bırakma yok sayılır).
        Ağaç içi taşımanın davranışı değişmesin diye Qt'nin model paketi AYNEN korunur
        (`MIME_AGAC_ICI`), üzerine yalnız `MIME_MATCH` eklenir.
        """
        satirlar = [it for it in (ogeler if ogeler is not None else self.selectedItems())
                    if it is not None and it.data(C_NAME, ROLE_MATCH)]
        if not satirlar:
            return None
        indeksler = [self.indexFromItem(it, c) for it in satirlar
                     for c in range(self.columnCount())]
        md = self.model().mimeData([i for i in indeksler if i.isValid()])
        if md is None:                       # model paketi yoksa yine de kimlik paketi üret
            md = QMimeData()
        match_mime_ekle(md, [it.data(C_NAME, ROLE_MATCH) for it in satirlar])
        return md

    # ---------------------------------------- I3: sade sürükleme görüntüsü (küçük kart)
    def surukleme_satirlari(self, satirlar) -> list[str]:
        """Küçük kartın satır metinleri: her belge için tek satır "Belge No. n · dosya adı".

        En çok `SURUKLEME_EN_COK_SATIR` satır çizilir; fazlası son satırda "+N belge" özetine
        düşer (imleçte uzun bir liste taşınmasın). Liste boşsa boş liste döner.
        """
        metinler: list[str] = []
        for it in satirlar:
            if it is None:
                continue
            mid = it.data(C_NAME, ROLE_MATCH)
            m = self.ctl.match_by_id(mid) if mid else None
            if m is not None:
                metinler.append(f"Belge No. {self.ctl.doc_no(m)} · {self.ctl.file_name(m)}")
            else:
                metin = str(it.text(C_NAME) or "").strip()
                if metin:
                    metinler.append(metin)
        if len(metinler) > SURUKLEME_EN_COK_SATIR:
            fazla = len(metinler) - (SURUKLEME_EN_COK_SATIR - 1)
            metinler = metinler[:SURUKLEME_EN_COK_SATIR - 1] + [f"+{fazla} belge"]
        return metinler

    def surukleme_gorseli(self, satirlar) -> QPixmap:
        """İmlecin yanında taşınan SADE kart: yarı saydam, yuvarlak köşeli, en çok 5 satır.

        Seçili satırların tam ekran görüntüsü yerine kendi çizdiğimiz küçük kart kullanılır
        (kullanıcı isteği 03.11.2026); genişlik `SURUKLEME_EN_FAZLA` mantıksal pikseli aşmaz,
        uzun adlar tek satırda kısaltılır (elide). Pixmap cihaz pikseliyle üretilir, DPI'ya göre
        `setDevicePixelRatio` verilir; böylece yüksek DPI'da da keskin görünür.
        """
        metinler = self.surukleme_satirlari(satirlar)
        if not metinler:
            return QPixmap()
        yazi = QFont(self.font())
        fm = QFontMetrics(yazi)
        dpr = float(self.devicePixelRatioF() or 1.0)
        ic_en = max(SURUKLEME_EN_FAZLA - 2 * SURUKLEME_DOLGU - 4, 40)
        kisaltilmis = [fm.elidedText(m, Qt.TextElideMode.ElideRight, ic_en) for m in metinler]
        gen = max(fm.horizontalAdvance(m) for m in kisaltilmis) + 2 * SURUKLEME_DOLGU + 4
        gen = min(max(gen, 90), SURUKLEME_EN_FAZLA)
        boy = 2 * SURUKLEME_DOLGU + len(metinler) * SURUKLEME_SATIR_H
        pix = QPixmap(max(int(round(gen * dpr)), 1), max(int(round(boy * dpr)), 1))
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.scale(dpr, dpr)                    # çizim mantıksal koordinatta; DPI sonra verilir
            p.setPen(QPen(QColor(style.ACCENT_DARK), 1))
            p.setBrush(QColor(255, 255, 255, SURUKLEME_ZEMIN_ALFA))
            p.drawRoundedRect(QRectF(0.5, 0.5, gen - 1, boy - 1), SURUKLEME_KOSE, SURUKLEME_KOSE)
            p.setFont(yazi)
            p.setPen(QColor(style.TEXT))
            y = SURUKLEME_DOLGU
            for metin in kisaltilmis:
                p.drawText(QRectF(SURUKLEME_DOLGU + 2, y, ic_en, SURUKLEME_SATIR_H),
                           int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), metin)
                y += SURUKLEME_SATIR_H
        finally:
            p.end()
        pix.setDevicePixelRatio(dpr)
        return pix

    def surukleme_ipucu_noktasi(self) -> QPoint:
        """İmlecin kart üzerindeki noktası: ilk satırın sol başı (kart imlecin altında kalır)."""
        return QPoint(SURUKLEME_DOLGU + 2, SURUKLEME_DOLGU + SURUKLEME_SATIR_H // 2)

    def startDrag(self, actions) -> None:  # noqa: N802 — Qt API adı
        """Qt'nin ağaç içi sürüklemesini başlatır; pakete belge kimlikleri de eklenir (H4).

        Böylece belge satırları çekmeceye bırakılabilir (ters yön); ağaç içi taşıma Qt'nin
        kendi paketiyle aynı şekilde çalışmaya devam eder. Satırları BURADA silmiyoruz:
        bırakma sonrası ağaç oturum verisinden yeniden kurulur.
        """
        satirlar = [it for it in self.selectedItems() if it.data(C_NAME, ROLE_MATCH)]
        md = self.surukleme_paketi(satirlar)
        if md is None:              # yalnız ek başlığı seçili: belge sürüklemesi başlamaz
            return
        surukle = QDrag(self)
        surukle.setMimeData(md)
        pix = self.surukleme_gorseli(satirlar)      # I3: tam satır görüntüsü değil, sade kart
        if not pix.isNull():
            surukle.setPixmap(pix)
            surukle.setHotSpot(self.surukleme_ipucu_noktasi())
        surukle.exec(actions)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        if not self._cekmece_paketi_mi(event):
            super().dragEnterEvent(event)
            self._agac_ici_kabul(event)          # 3.B(b): sonraki DragMove'lar gelsin
            if self._agac_ici_paketi_mi(event):
                self._birakma_guncelle(event.position().toPoint())   # aralık hemen açılsın
            return
        if self.hedef_ek(self.itemAt(event.position().toPoint())) is None:
            event.ignore()      # geçersiz hedef: bırakma hiç kabul edilmez
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        kenar_otomatik_kaydir(self, event.position().y())   # KUSUR-21b: kenarda otomatik kaydırma
        if not self._cekmece_paketi_mi(event):
            super().dragMoveEvent(event)     # ağaç içi taşıma: Qt'nin kendi göstergesi
            self._agac_ici_kabul(event)      # 3.B(b): Qt kabul etmese de sürükleme sürsün
            self._birakma_guncelle(event.position().toPoint())   # 3.B(b): aralık + kalın çizgi
            return
        hedef = self.hedef_ek(self.itemAt(event.position().toPoint()))
        self._vurgula(hedef)
        if hedef is None:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        kenar_kaydirmayi_durdur(self)       # KUSUR-26: ayrılınca sürekli kaydırma durur
        self._vurgu_temizle()
        self._araligi_kapat()               # 3.B(b): açılan aralık yumuşakça kapanır
        super().dragLeaveEvent(event)

    # ------------------------------------------------------- sürükle - bırak
    def drop_match(self, match_id: str, to_annex: int, position: Optional[int]) -> None:
        try:
            if self.session is not None:
                self.session.move(match_id, to_annex, position)
            else:
                self.ctl.move_match(match_id, to_annex, position)  # geriye uyum (session=None)
        except ValueError as e:   # D1/KUSUR-1: aşama düştüyse çökme yok, ileti göster
            self._problem(e)
            return
        self._hedef_ek = int(to_annex)   # KUSUR-24: hedef ek satırı görünür ve seçili kalsın
        self._after_edit()

    def drop_matches(self, kimlikler, to_annex: int, position: Optional[int] = None) -> None:
        """Seçili BELGE satırlarını TEK adımda eke taşır (H6 / 3.B(f)).

        Tek belgede `CaseSession.move` (mevcut davranış AYNEN), birden çok belgede
        `CaseSession.move_many` — atomik, TEK geri alma adımı. Yazma yalnız oturum üzerinden
        gider; oturum yoksa geriye uyum için denetleyiciye düşülür (yalnız tekli).
        """
        kimlikler = [str(m) for m in (kimlikler or []) if m]
        if not kimlikler:
            return
        try:
            if self.session is not None:
                if len(kimlikler) > 1:
                    self.session.move_many(kimlikler, int(to_annex), position)
                else:
                    self.session.move(kimlikler[0], int(to_annex), position)
            else:
                for mid in kimlikler:      # tek tek
                    self.ctl.move_match(mid, int(to_annex), position)  # geriye uyum (session=None)
        except ValueError as e:   # D1/KUSUR-1: aşama düştüyse çökme yok, ileti göster
            self._problem(e)
            return
        self._hedef_ek = int(to_annex)   # KUSUR-24: hedef ek satırı görünür ve seçili kalsın
        self._after_edit()

    def dropEvent(self, event) -> None:  # noqa: N802
        kenar_kaydirmayi_durdur(self)             # KUSUR-26: bırakınca sürekli kaydırma durur
        self._araligi_kapat(aninda=True)          # 3.B(b): bırakınca aralık hemen kapanır
        if self._cekmece_paketi_mi(event):        # 3.7a: çekmeceden gelen belgeler
            hedef = self.hedef_ek(self.itemAt(event.position().toPoint()))
            self._vurgu_temizle()
            if not self.drop_unmatched(unmatched_mime_coz(event.mimeData()), hedef):
                event.ignore()
                return
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return
        # H6: çoklu seçili belgeler TEK adımda taşınır; seçim yoksa currentItem'a düşülür.
        kimlikler = self._secili_belge_kimlikleri()
        if not kimlikler:
            dragged = self.currentItem()
            mid = dragged.data(C_NAME, ROLE_MATCH) if dragged else None
            if mid:
                kimlikler = [str(mid)]
        nokta = event.position().toPoint()
        target = self.itemAt(nokta)
        event.ignore()  # taşımayı kendimiz yapıyoruz; Qt'nin satır taşımasını engelle
        if not kimlikler or target is None:
            return
        # 3.B(b): belgenin düştüğü sıra, kullanıcıya GÖSTERİLEN kalın çizgiyle aynı kuraldan gelir.
        # (`dropIndicatorPosition()` belge satırlarında her zaman `OnItem` döndüğü için kullanılamaz.)
        annex, position = self._birakma_yeri(nokta, kimlikler)
        if annex is not None:
            QTimer.singleShot(0, lambda: self.drop_matches(kimlikler, int(annex), position))
