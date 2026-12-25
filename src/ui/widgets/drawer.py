"""Açıkta Kalan Belgeler çekmecesi (katlanabilir): dosya → içindeki belgeler ağacı."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QDrag, QFont, QFontMetrics, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QStyle, QStyleOptionViewItem,
    QScrollArea, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from src.models.schemas import UnmatchedDocument
from src.plat import sistem as _plat_sistem
from src.ui import style
from src.ui.controller import SIMILAR_MIN_SCORE, EkleController
from src.ui.widgets.common import match_mime_coz, unmatched_mime_verisi

TITLE = "Klasörde Bulunan Ama Dilekçede Bahsedilmeyen Belgeler"
# KUSUR-13 (D11): 1280×720'de düğme sütunu 316 px yer yiyip “Dosya” sütununu 55 px'e indiriyordu
# (“fa…” diye kırpılıyordu). Görünen etiketler kısaltılır; tam metin ipucunda (tooltip) durur ve
# sütuna üst sınır konur (bkz. DUGME_EN_FAZLA / DOSYA_EN_AZ).
BUTTON_TEXT = "Yeni Ek Olarak Ekle"
BUTTON_TAM_METIN = "Yeni Ek Olarak Dilekçeye ve Listeye Dahil Et"
PART_BUTTON_TEXT = "Yeni Ek Yap"
PART_TAM_METIN = "Bu Belgeyi Yeni Ek Yap"
DUGME_EN_FAZLA = 200   # düğme sütununun üst sınırı: “Dosya” sütununa en az 80 px kalsın
DOSYA_EN_AZ = 80       # “Dosya / içindeki belgeler” sütununun asgarisi
HEADER_H = 34
C_NAME, C_PAGES, C_CAND, C_BTN = range(4)
ROLE_SRC = Qt.ItemDataRole.UserRole + 1   # (document_id, segment_id | None)
ROLE_FILE = Qt.ItemDataRole.UserRole + 2  # dosya adı (görünen metinde açıklama da olabilir)
ROW_H = 34


def _pages(rng) -> str:
    if not rng:
        return ""
    a, b = rng
    return f"s. {a}" if a == b else f"s. {a}–{b}"


def _similar(u: UnmatchedDocument, fallback: str) -> str:
    """'EK-3'e benziyor' (yüzde gösterilmez); yeterince yakın aday yoksa ``fallback``."""
    n = u.best_candidate_annex
    if n and u.best_candidate_score >= SIMILAR_MIN_SCORE:
        return f"EK-{n}'{style.annex_dative(n)} benziyor"
    return fallback


SATIR_EN_AZ = 3        # KUSUR-21: 1280×720'de çekmecede görünmesi gereken en az satır sayısı
NOT_ESIK = 210         # bundan alçak çekmecede açıklama notu gizlenir (3 satıra yer kazanılır)
CEKMECE_EN_AZ = 110    # KUSUR-21 (F4): açık çekmecenin asgari yüksekliği (≈ 3 satır)
# KUSUR-21a (SIRA3G G3): satır yokken çekmece yalnız başlık + boş mesajı gösterir (≈ 60–80 px);
# kalan dikey alan eşleştirme ağacına kalır (ağaç görünür alanı ≥ 200 px hedeflenir).
CEKMECE_BOS_EN_AZ = 60
CEKMECE_BOS_EN_FAZLA = 80
BOS_MESAJ = "Açıkta kalan belge yok — klasördeki bütün belgeler bir eke bağlandı."
# Analizden ÖNCE (ya da dilekçe/klasör değiştikten sonra) "hepsi bağlandı" denemez.
BOS_ONCE_MESAJ = "Analizden sonra, dilekçede geçmeyen belgeler burada listelenir."
BOS_BELGESIZ_MESAJ = "Klasörde incelenebilecek belge bulunamadı."
# KUSUR-31 (SIRA3I I6): çekmece BOŞKEN de ağaçtan bırakma hedefi olur; sürükleme üzerine
# gelince boş mesaj yerine bu ipucu gösterilir (bırakma bırakılınca `BOS_MESAJ`'a döner).
BIRAKMA_IPUCU = "Buraya bırakın — belge açıkta kalanlar çekmecesine döner."


class _DrawerTree(QTreeWidget):
    """Çekmece ağacı: satırları ek ağacına sürükleyerek ekleme (SIRA3E 3.7a / 3.7b).

    Sürükleme paketi ortak MIME türüyle (`common.MIME_UNMATCHED`) üretilir; `MatchTree` bu paketi
    kabul eder. Paket, seçili satırların **çekmecedeki görünüm sırasını** korur.

    SIRA3H H4 (3.B(d)) — TERS yön: ek ağacından sürüklenen belge satırları (`common.MIME_MATCH`)
    bu ağaca bırakılabilir; bırakma `belgelerBirakildi` sinyaliyle eşleşme kimliklerini yukarı
    verir (eşleşmeyi kaldırma işini oturum yapar). Yalnız `MIME_MATCH` kabul edilir; çekmecenin
    KENDİ paketi (`MIME_UNMATCHED`) ve diğer türler yok sayılır — çekmece içi taşıma yoktur.
    """

    belgelerBirakildi = pyqtSignal(object)      # list[str] — ağaçtan sürüklenen belge kimlikleri
    secimDegisti = pyqtSignal(int)              # SIRA3H H5: seçili satır sayısı ("N belge seçili")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # SIRA3H H5 (3.B(e)): her satırın solunda onay kutusu. TEK doğruluk kaynağı SEÇİM
        # MODELİDİR: kutular seçimden türetilir (`_secim_kutularini_esitle`), kutuya tıklamak
        # seçimi değiştirir (`_on_item_changed`). `_senkron`, iki yönün birbirini sonsuz
        # döngüde tetiklemesini engeller.
        self._senkron = False
        self.itemChanged.connect(self._on_item_changed)
        self.itemSelectionChanged.connect(self._secim_degisti)
        self.setDragEnabled(True)                                  # KUSUR: sürükleme hiç başlamıyordu
        # KUSUR-26 (SIRA3G G2): kaydırma piksel biriminde (kenar adımı piksel sayar).
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        # KUSUR-21b (SIRA3G G3): dikey kaydırma yeter; yatay çubuk dar pencerede sütunları
        # kırpıyordu (dar ekranda). Sütunlar görünür alana sığdırılır (bkz. `_sutunlari_sigdir`).
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # SIRA3H H4: sürükleme KAYNAĞI olmanın yanında `MIME_MATCH` için HEDEF de olur
        # (`DragDrop`; bırakma işini kendimiz yaparız, Qt'nin satır taşıması kullanılmaz).
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)

    # ---------------------------------------- H4 (3.B(d)): ağaçtan gelen belgeler
    def _belge_paketi(self, event) -> list[str]:
        """Olay ağaçtan sürüklenen BELGE paketini mi taşıyor? Kimlik listesi (yoksa boş)."""
        md = event.mimeData() if event is not None else None
        return match_mime_coz(md)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        kimlikler = self._belge_paketi(event)
        if not kimlikler:            # kendi paketimiz / yabancı tür: çekmeceye bırakma yok
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        if not self._belge_paketi(event):
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        event.accept()

    def dropEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        kimlikler = self._belge_paketi(event)
        if not kimlikler:            # yalnız belgeler: ek başlığı pakette hiç yoktur
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.belgelerBirakildi.emit(kimlikler)   # eşleşmeyi kaldırma işini oturum yapar

    def _sira_anahtari(self, item: QTreeWidgetItem) -> tuple[int, ...]:
        """Ağaçtaki görünüm sırası (üst satır + alt satırlar)."""
        anahtar: list[int] = []
        cur: Optional[QTreeWidgetItem] = item
        while cur is not None:
            par = cur.parent()
            anahtar.append(par.indexOfChild(cur) if par is not None else self.indexOfTopLevelItem(cur))
            cur = par
        return tuple(reversed(anahtar))

    def secili_kimlikler(self, items=None) -> list[tuple[str, Optional[str]]]:
        """Seçili (ya da verilen) satırların kimlikleri; çekmecedeki görünüm sırasıyla."""
        secili = list(self.selectedItems() if items is None else items)
        secili.sort(key=self._sira_anahtari)
        out: list[tuple[str, Optional[str]]] = []
        for it in secili:
            src = it.data(C_NAME, ROLE_SRC)
            if src and (src[0], src[1]) not in out:
                out.append((src[0], src[1]))
        return out

    # ------------------------------------------- SIRA3H H5 (3.B(e)): onay kutuları + sayaç
    def _satirlar(self) -> list[QTreeWidgetItem]:
        """Ağaçtaki TÜM satırlar (dosya satırları + alt belgeler), görünüm sırasıyla."""
        kok = self.invisibleRootItem()
        yigin = [kok.child(i) for i in range(kok.childCount())]
        out: list[QTreeWidgetItem] = []
        while yigin:
            it = yigin.pop(0)
            out.append(it)
            yigin[0:0] = [it.child(j) for j in range(it.childCount())]
        return out

    def secim_sayisi(self) -> int:
        """Seçili satır sayısı (çekmece başlığındaki "N belge seçili" sayacı)."""
        return len(self.selectedItems())

    def isaretli_satirlar(self) -> list[QTreeWidgetItem]:
        """Onay kutusu İŞARETLİ satırlar (seçim modeliyle her zaman eşzamanlıdır)."""
        return [it for it in self._satirlar() if it.checkState(C_NAME) == Qt.CheckState.Checked]

    def onay_kutusu_ekle(self, item: QTreeWidgetItem) -> None:
        """Satıra EN SOLDAKİ onay kutusunu ekler (başlangıçta boş; seçimle eşitlenir)."""
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(C_NAME, Qt.CheckState.Unchecked)

    def kutu_dikdortgeni(self, item: QTreeWidgetItem) -> QRect:
        """Onay kutusunun (check indicator) viewport koordinatındaki dikdörtgeni."""
        r = self.visualItemRect(item)
        opt = QStyleOptionViewItem()
        opt.initFrom(self)
        opt.rect = QRect(r.left(), r.top(), max(r.width(), 40), r.height())
        opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        opt.checkState = item.checkState(C_NAME)
        return self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, self)

    def mousePressEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        """SIRA3H H5: kutuya tıklama SEÇİMİ SİLMEZ (Ctrl+tıklama gibi).

        Qt'nin varsayılan davranışında kutuya tıklamak seçimi tek satıra indiriyordu; bu yüzden
        kutuyu kendimiz çeviririz (`itemChanged` → `_on_item_changed` seçimi eşitler) ve olayı
        yutmadan döneriz. Kutu DIŞINA yapılan tıklamalar normal seçim davranışını korur.
        """
        if event.button() == Qt.MouseButton.LeftButton:
            nokta: QPoint = event.position().toPoint()
            it = self.itemAt(nokta)
            if it is not None and self.kutu_dikdortgeni(it).adjusted(-2, -2, 2, 2).contains(nokta):
                yeni = (Qt.CheckState.Unchecked if it.checkState(C_NAME) == Qt.CheckState.Checked
                        else Qt.CheckState.Checked)
                it.setCheckState(C_NAME, yeni)      # itemChanged → _on_item_changed
                event.accept()
                return
        super().mousePressEvent(event)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """Kutuya tıklama: satırı seçime ekler/çıkarır (Ctrl+tıklama gibi, diğerleri korunur)."""
        if self._senkron or column != C_NAME:
            return
        isaretli = item.checkState(C_NAME) == Qt.CheckState.Checked
        if item.isSelected() == isaretli:      # metin/renk değişimi: seçimle ilgisi yok
            return
        self._senkron = True
        try:
            item.setSelected(isaretli)
        finally:
            self._senkron = False
        self._secim_kutularini_esitle()
        self.secimDegisti.emit(self.secim_sayisi())

    def _secim_kutularini_esitle(self) -> None:
        """Seçim modelini onay kutularına yansıtır (kutular seçimden türetilir)."""
        if self._senkron:
            return
        self._senkron = True
        try:
            for it in self._satirlar():
                durum = Qt.CheckState.Checked if it.isSelected() else Qt.CheckState.Unchecked
                if it.checkState(C_NAME) != durum:
                    it.setCheckState(C_NAME, durum)
        finally:
            self._senkron = False

    def _secim_degisti(self) -> None:
        """Seçim değişti: kutuları eşitler ve sayaç sinyalini yayar."""
        if self._senkron:
            return
        self._secim_kutularini_esitle()
        self.secimDegisti.emit(self.secim_sayisi())

    def mimeData(self, items):  # noqa: N802 — Qt API adı
        return unmatched_mime_verisi(self.secili_kimlikler(items))

    def surukleme_ipucu(self, adet: int) -> QPixmap:
        """Sürükleme imlecinin yanındaki küçük etiket ("3 belge")."""
        metin = f"{adet} belge"
        yazi = QFont(self.font())
        yazi.setBold(True)
        fm = QFontMetrics(yazi)
        pix = QPixmap(max(fm.horizontalAdvance(metin) + 20, 1), max(fm.height() + 10, 1))
        pix.fill(QColor(style.ACCENT))
        p = QPainter(pix)
        p.setPen(QColor("white"))
        p.setFont(yazi)
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, metin)
        p.end()
        return pix

    # KUSUR-26 (SIRA3G G2): çekmece yalnız sürükleme KAYNAĞI (`DragOnly`, `acceptDrops(False)`);
    # Qt bu görünüme sürükleme (dragMove) olayı hiç göndermiyordu — buradaki kenar kaydırma kopyası
    # ölü koddur ve kaldırıldı. Kenar otomatik kaydırma, sürükleme sırasında HEDEF olan
    # `MatchTree.dragMoveEvent` içinde çalışır (bkz. src/ui/widgets/common.py).

    def startDrag(self, actions) -> None:  # noqa: N802 — Qt API adı
        # SIRA3H H5: çoklu sürükleme paketi yalnız İŞARETLİ satırları taşır (seçim modeliyle
        # eşzamanlıdır; işaretlenmemiş bir satır seçimde kalmış olsa bile pakete girmez).
        kimlikler = self.secili_kimlikler(self.isaretli_satirlar())
        if not kimlikler:
            return
        surukle = QDrag(self)
        surukle.setMimeData(unmatched_mime_verisi(kimlikler))
        surukle.setPixmap(self.surukleme_ipucu(len(kimlikler)))
        surukle.exec(Qt.DropAction.CopyAction)


class UnmatchedDrawer(QFrame):
    includeRequested = pyqtSignal(object)        # UnmatchedDocument
    previewRequested = pyqtSignal(str, object)   # document_id, segment_id | None
    undoRequested = pyqtSignal()                 # SIRA3H H1: geri al düğmesi (işlem bölgesinde)
    removeRequested = pyqtSignal(object)         # SIRA3H H4: ağaçtan çekmeceye bırakılan belgeler

    def __init__(self, controller: EkleController, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.ctl = controller
        self._open = True
        self._bos = False          # KUSUR-21a: çekmecede görünen satır yok (yalnız başlık + boş mesaj)
        # KUSUR-31 (SIRA3I I6): çekmece BOŞKEN liste gizlendiği için hiçbir bırakma hedefi
        # kalmıyordu. Artık çerçevenin KENDİSİ `MIME_MATCH` hedefidir: Qt, sürüklemeyi imlecin
        # altındaki çocuktan yukarı doğru `acceptDrops()` olan ilk bileşene verir; böylece
        # başlık, çerçeve ve boş mesaj üzerine bırakma da ağaçtan gelen belgeleri kabul eder.
        self.setAcceptDrops(True)
        self._bayat = False        # analizden sonra dilekçe/klasör değişti
        self._son_anahtar = None   # son uygulanan yükseklik öbeği (bölücü her yenilemede oynamasın)
        self._entries: list[dict] = []
        lay = QVBoxLayout(self)
        # KUSUR-21 (F4): dikey dolgu 8/12 → 4/8; dar pencerede kazanılan 8 px listeye kalır.
        lay.setContentsMargins(16, 4, 16, 8)
        lay.setSpacing(4)
        head = QHBoxLayout()
        self.toggle = QPushButton()
        self.toggle.setObjectName("link")
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.clicked.connect(lambda: self.set_open(not self._open))
        head.addWidget(self.toggle, 1)
        # SIRA3H H1 (kullanıcı bulgusu 02.11): "Geri Al" yalnız pencerenin sağ üstünde durduğu için
        # fark edilmiyordu. Çekmecenin başlık satırına da (işlemin yapıldığı yerin yanına) konur.
        self.undo_btn = QPushButton("↶ Geri Al")
        self.undo_btn.setObjectName("soft")
        self.undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_btn.setToolTip(_plat_sistem.kisayol("Son değiştirmeyi geri alır (Ctrl+Z)"))
        self.undo_btn.setVisible(False)
        self.undo_btn.clicked.connect(self.undoRequested.emit)
        head.addWidget(self.undo_btn)
        # SIRA3H H5 (3.B(e)): "N belge seçili" sayacı — çekmece başlık satırında, seçim yoksa gizli.
        # Tek doğruluk kaynağı seçim modelidir: `_DrawerTree.secimDegisti` sayıyı yukarı verir.
        self.secim_label = QLabel()
        self.secim_label.setObjectName("muted")
        self.secim_label.setToolTip(
            _plat_sistem.kisayol("Seçili belgeler birlikte sürüklenir (çoklu seçim: Ctrl/Shift ya da kutu)"))
        self.secim_label.setVisible(False)
        head.addWidget(self.secim_label)
        lay.addLayout(head)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(4)
        self.note = QLabel("Bir dosyada birden çok belge varsa her biri ayrı satırda görünür; dosyanın tamamını ya da "
                           "yalnız bir belgesini yeni ek yapabilirsiniz. Satıra tıklayınca belge önizlemede açılır. "
                           "Dahil ettiğiniz belge sıradaki numarayla yeni ek olur ve dilekçe sonundaki ekler "
                           "tablosuna eklenir.")
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        bl.addWidget(self.note)
        # okunmayan (desteklenmeyen tür) dosyaların tek satırlık bilgisi: listenin üstünde, boşsa gizli
        self.unsupported_label = QLabel()
        self.unsupported_label.setObjectName("muted")
        self.unsupported_label.setWordWrap(True)
        # Uzun bilgi en çok 3 satır yer tutar, fazlası kaydırılır: çekmecede metin yarım kesilmez.
        self.bilgi_alani = QScrollArea()
        self.bilgi_alani.setWidgetResizable(True)
        self.bilgi_alani.setFrameShape(QFrame.Shape.NoFrame)
        self.bilgi_alani.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.bilgi_alani.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.bilgi_alani.setWidget(self.unsupported_label)
        self.bilgi_alani.setVisible(False)
        bl.addWidget(self.bilgi_alani)
        # KUSUR-21a (SIRA3G G3): satır kalmadığında liste tamamen gizlenir, yerine tek satır mesaj.
        self.bos_mesaj = QLabel(BOS_ONCE_MESAJ)
        self.bos_mesaj.setObjectName("muted")
        self.bos_mesaj.setWordWrap(True)
        self.bos_mesaj.setVisible(False)
        bl.addWidget(self.bos_mesaj)
        self.tree = _DrawerTree()   # SIRA3E 3.7a: satırlardan ek ağacına sürükleme
        # SIRA3H H4: ağaçtan çekmeceye bırakılan belgeler (eşleşme kimlikleri) yukarı iletilir;
        # eşleşmeyi kaldırma işini oturum yapar (bu bileşen yazma çağrısı yapmaz).
        self.tree.belgelerBirakildi.connect(self.removeRequested.emit)
        # SIRA3H H5: seçim sayacı (kutular/seçim değişince güncellenir; seçim yoksa gizlenir)
        self.tree.secimDegisti.connect(self._secim_sayaci_guncelle)
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Dosya / içindeki belgeler", "Sayfa", "Durum / en yakın ek", ""])
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(18)
        # SIRA3E 3.7b: Ctrl/Shift ile çoklu seçim; seçilen bütün satırlar birlikte sürüklenir
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.tree.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(C_NAME, QHeaderView.ResizeMode.Stretch)
        for c in (C_PAGES, C_CAND):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(C_BTN, QHeaderView.ResizeMode.Fixed)   # düğmelere göre refresh'te ayarlanır
        hh.setMinimumSectionSize(DOSYA_EN_AZ)   # dar pencerede “Dosya” sütunu kırpılmasın
        self.tree.currentItemChanged.connect(self._on_current)
        bl.addWidget(self.tree, 1)
        lay.addWidget(self.body, 1)
        # KUSUR-21 (F4): liste `SATIR_EN_AZ` satırın altına inmesin (1280×720'de 1 satıra sıkışıyordu).
        self.tree.setMinimumHeight(self.liste_asgarisi())
        self.refresh()
        self.set_open(True)

    # ---------------------------------------------------------------- durum
    def _secim_sayaci_guncelle(self, adet: int) -> None:
        """SIRA3H H5: çekmece başlığındaki "N belge seçili" sayacını tazeler."""
        n = int(adet)
        self.secim_label.setText(f"{n} belge seçili" if n > 0 else "")
        self.secim_label.setVisible(n > 0)

    def set_undo(self, var: bool, etiket: str = "") -> None:
        """SIRA3H H1: çekmece başlığındaki "Geri Al" düğmesini son işleme göre gösterir/gizler."""
        self.undo_btn.setEnabled(bool(var))
        self.undo_btn.setVisible(bool(var))
        ipucu = (f"{etiket} — Geri Al: {_plat_sistem.kisayol('Ctrl+Z')}" if (var and etiket)
                 else _plat_sistem.kisayol("Son değiştirmeyi geri alır (Ctrl+Z)"))
        self.undo_btn.setToolTip(ipucu)

    # ------------------------------------- KUSUR-31 (SIRA3I I6): boş çekmeceye bırakma
    def birakma_bolgesi(self) -> bool:
        """Çekmece bırakma hedefi mi? (çerçevenin kendisi her zaman hedeftir)."""
        return self.acceptDrops()

    def _agactan_gelen_belgeler(self, event) -> list[str]:
        """Olay ağaçtan sürüklenen BELGE paketini taşıyor mu? (eşleşme kimlikleri | boş)."""
        md = event.mimeData() if event is not None else None
        return match_mime_coz(md)

    def _birakma_vurgu(self, acik: bool) -> None:
        """Bırakma hedefi vurgusunu açar/kapatır; boş mesajı ipucuna çevirir.

        Vurgu QSS ile çizilir (`QFrame#card[birakma="true"]`); özellik değişince stil yeniden
        uygulanmalıdır. Çekmece boşken "Buraya bırakın" ipucu görünür, ayrılınca eski mesaj döner.
        """
        if bool(self.property("birakma")) == bool(acik):
            return
        self.setProperty("birakma", bool(acik))
        self.style().unpolish(self)
        self.style().polish(self)
        self.bos_mesaj.setText(BIRAKMA_IPUCU if acik else self.bos_metni())

    def bos_metni(self) -> str:
        """Satır yokken gösterilecek, o anki duruma uyan ileti."""
        if self._bayat or not self.ctl.matching:
            return BOS_ONCE_MESAJ
        if not self.ctl.documents:
            return BOS_BELGESIZ_MESAJ
        return BOS_MESAJ

    def set_bayat(self, value: bool) -> None:
        """Dilekçe/klasör değişti (True) ya da yeni sonuç geldi (False): boş ileti buna göre yazılır."""
        self._bayat = bool(value)
        self.bos_mesaj.setText(self.bos_metni())

    def dragEnterEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        if not self._agactan_gelen_belgeler(event):
            event.ignore()          # çekmecenin kendi paketi / yabancı tür: bırakma yok
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self._birakma_vurgu(True)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        if not self._agactan_gelen_belgeler(event):
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self._birakma_vurgu(True)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        self._birakma_vurgu(False)
        event.accept()

    def dropEvent(self, event) -> None:  # noqa: N802 — Qt API adı
        kimlikler = self._agactan_gelen_belgeler(event)
        if not kimlikler:            # yalnız belgeler: ek başlığı pakette hiç yoktur
            self._birakma_vurgu(False)
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self._birakma_vurgu(False)
        # Eşleşmeyi kaldırma işini oturum yapar (`session.unassign_many`): tek geri alma adımı.
        self.removeRequested.emit(kimlikler)

    def set_open(self, value: bool) -> None:
        self._open = value
        self.body.setVisible(value)
        self.bos_mesaj.setVisible(value and self._bos)
        # KUSUR-21 (F4): açıkken asgari yükseklik korunur (0 verilince çekmece 1 satıra iniyordu).
        # KUSUR-21a (SIRA3G G3): satır yoksa çekmece başlık + boş mesaj kadardır, yer ağaca kalır.
        self._yukseklik_uyarla()
        self.notu_ayarla()
        self._title()

    # ------------------------------------------------ KUSUR-21: dar pencerede yer kazanımı
    def satir_yuksekligi(self) -> int:
        """Liste satırının piksel yüksekliği (yazı tipi ölçeğine göre)."""
        h = self.tree.sizeHintForRow(0)
        return h if h > 0 else self.tree.fontMetrics().height()

    def liste_asgarisi(self) -> int:
        """Listenin `SATIR_EN_AZ` satırı gösterecek yüksekliği (liste başlığı + çerçeve dahil)."""
        t = self.tree
        baslik = max(t.header().sizeHint().height(), t.header().height())
        return baslik + 2 * t.frameWidth() + SATIR_EN_AZ * self.satir_yuksekligi()

    def en_az_yukseklik(self) -> int:
        """En az `SATIR_EN_AZ` satırın görünmesi için gereken çekmece yüksekliği (KUSUR-21).

        Değer yerleşimin kendi asgarisinden türetilir: çerçeve + başlık + liste başlığı ve
        liste asgarisi. Açıklama notunun yüksekliği yalnız not GÖRÜNÜRKEN katılır; dar pencerede
        not gizlenir, böylece liste 1280×720'de 1 satıra sıkışmaz.
        KUSUR-21a (SIRA3G G3): hiç satır yoksa gereken yükseklik yalnız başlık + boş mesajdır
        (≈ 60–80 px); kalan alan eşleştirme ağacına verilir.
        """
        if not self._open:
            return HEADER_H + 8
        if self._bos:
            bilgi = self.bilgi_alani.minimumHeight() if self.unsupported_label.text() else 0
            return max(CEKMECE_BOS_EN_AZ,
                       min(self.minimumSizeHint().height(), CEKMECE_BOS_EN_FAZLA + bilgi))
        return max(CEKMECE_EN_AZ, self.minimumSizeHint().height())

    def _yukseklik_uyarla(self) -> None:
        """KUSUR-21a (SIRA3G G3): çekmece yüksekliğini içeriğe uyarlar.

        Satır yokken ÜST sınır da düşürülür: çekmece başlık + boş mesaj kadar kalır, boşalan
        dikey alanı eşleştirme ağacı alır (1280×720'de ağaç görünür alanı ≥ 200 px). Satır
        geldiğinde F4 davranışı korunur (asgari ≈ 3 satır, kullanıcı ayırıcıyı sürükleyebilir).
        """
        hedef = self.en_az_yukseklik()
        self.setMinimumHeight(hedef)
        if not self._open:
            self.setMaximumHeight(HEADER_H + 8)
        elif self._bos:
            self.setMaximumHeight(hedef)
        else:
            self.setMaximumHeight(16777215)

    def satir_sayisi(self) -> int:
        """Çekmecede görünen satır sayısı (dosya satırları + alt belge satırları)."""
        n = 0
        for i in range(self.tree.topLevelItemCount()):
            n += 1 + self.tree.topLevelItem(i).childCount()
        return n

    def notu_ayarla(self, yukseklik: Optional[int] = None) -> None:
        """Açıklama notunu çekmece yüksekliğine göre gösterir/gizler (yer kazanımı).

        ``yukseklik`` verilirse o yükseklik için karar verilir (yerleşim öncesi hesap).
        """
        h = self.height() if yukseklik is None else int(yukseklik)
        gorunur = self._open and h >= NOT_ESIK
        if gorunur == self.note.isVisibleTo(self):
            return
        self.note.setVisible(gorunur)
        if self._open:      # not görünürlüğü asgari yüksekliği değiştirir: liste 3 satırda kalır
            self.setMinimumHeight(self.en_az_yukseklik())

    def resizeEvent(self, e) -> None:  # noqa: N802 — Qt API adı
        super().resizeEvent(e)
        self.notu_ayarla()
        if self.unsupported_label.text() and self._bilgi_yuksekligi():
            self._yukseklik_uyarla()
        self._sutunlari_sigdir()      # KUSUR-21b: daralan genişlikte yatay kaydırma çıkmasın

    def is_open(self) -> bool:
        return self._open

    def count(self) -> int:
        """Açıkta parçası olan dosya sayısı."""
        return self.tree.topLevelItemCount()

    def _title(self) -> None:
        self.toggle.setText(f"{'▾' if self._open else '▸'}  {TITLE} ({self.count()})")

    def rows(self) -> list[UnmatchedDocument]:
        return list(self.ctl.matching.unmatched_documents) if self.ctl.matching else []

    def file_names(self) -> list[str]:
        return [self.tree.topLevelItem(i).data(C_NAME, ROLE_FILE) for i in range(self.count())]

    def part_labels(self, filename: str) -> list[str]:
        for i in range(self.count()):
            top = self.tree.topLevelItem(i)
            if top.data(C_NAME, ROLE_FILE) == filename:
                return [top.child(j).text(C_NAME) for j in range(top.childCount())]
        return []

    def buttons(self) -> list[QPushButton]:
        out = []
        it = self.tree.invisibleRootItem()
        stack = [it.child(i) for i in range(it.childCount())]
        while stack:
            x = stack.pop(0)
            w = self.tree.itemWidget(x, C_BTN)
            if isinstance(w, QPushButton):
                out.append(w)
            stack[0:0] = [x.child(j) for j in range(x.childCount())]
        return out

    # ---------------------------------------------------------------- kurma
    def _button(self, item: QTreeWidgetItem, text: str, u: UnmatchedDocument,
                ipucu: str | None = None) -> None:
        btn = QPushButton(text)
        btn.setObjectName("soft")
        btn.setToolTip(ipucu or text)   # kısa etiketin tam karşılığı ipucunda
        btn.setFixedHeight(ROW_H - 8)   # satıra sığsın (metin dikey kırpılıyordu)
        btn.setStyleSheet("padding: 2px 10px;")
        btn.ensurePolished()
        f = QFont(self.tree.font())
        f.setBold(True)   # düğme stili kalın yazı kullanır
        w = int(QFontMetrics(f).horizontalAdvance(text) * 1.12) + 36   # metin + iç boşluk: kırpılmasın
        btn.setMinimumWidth(w)
        item.setSizeHint(C_BTN, QSize(w + 8, ROW_H))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _=False, x=u: self.includeRequested.emit(x))
        self.tree.setItemWidget(item, C_BTN, btn)

    def _refresh_unsupported_info(self) -> None:
        """Okunmayan dosya ve birebir aynı dosya özetleri varsa alt alta bilgi; yoksa etiket gizli."""
        satirlar: list[str] = []
        try:
            if hasattr(self.ctl, "unsupported_summary"):
                satirlar.append(self.ctl.unsupported_summary() or "")
            if hasattr(self.ctl, "duplicate_summary"):
                satirlar.append(self.ctl.duplicate_summary() or "")
            if hasattr(self.ctl, "warning_summary"):    # KUSUR-25c: 0 belge kaldıysa uyarı
                satirlar.append(self.ctl.warning_summary() or "")
        except Exception:                                   # özet üretilemezse bilgi satırı gösterilmez
            satirlar = []
        ozet = "\n".join(s for s in satirlar if s)
        self.unsupported_label.setText(ozet)
        self.unsupported_label.setVisible(bool(ozet))
        self.bilgi_alani.setVisible(bool(ozet))
        self._bilgi_yuksekligi()

    def _bilgi_yuksekligi(self) -> bool:
        """Bilgi alanının yüksekliğini metne göre ayarlar; değiştiyse True."""
        fm = self.unsupported_label.fontMetrics()
        genislik = max(200, self.width() - 40)
        gerek = self.unsupported_label.heightForWidth(genislik)
        yeni = max(fm.height(), min(gerek, 3 * fm.lineSpacing())) + 2
        if yeni == self.bilgi_alani.minimumHeight():
            return False
        self.bilgi_alani.setFixedHeight(yeni)
        return True

    def refresh(self) -> None:
        self._entries = self.ctl.drawer_entries() if self.ctl.matching else []
        self._refresh_unsupported_info()
        # KUSUR-21a (SIRA3G G3): satır kalmadıysa liste gizlenir, boş mesaj gösterilir.
        self._bos = not self._entries
        self.tree.setVisible(not self._bos)
        self.bos_mesaj.setText(self.bos_metni())
        self.bos_mesaj.setVisible(self._open and self._bos)
        # Sütun genişlikleri içerikten yeniden hesaplansın (önceki daralmadan kalan sabit
        # genişlikler yeni içerikle uyuşmasın); sonra görünür alana sığdırılır.
        _h = self.tree.header()
        _h.setSectionResizeMode(C_PAGES, QHeaderView.ResizeMode.ResizeToContents)
        _h.setSectionResizeMode(C_CAND, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.clear()
        bold = QFont(self.tree.font())
        bold.setBold(True)
        gray = QBrush(QColor(style.MUTED))
        for e in self._entries:
            d, whole, parts = e["doc"], e["whole"], e["parts"]
            # tek parçalı dosyada belgenin ne olduğu dosya adının yanında yazılır ("belge_036.pdf · 15.03.2024 tarihli Fatura")
            shown = d.original_name
            if not parts and d.segments:
                lab = self.ctl.segment_label_ai(d, d.segments[0])
                if not lab.startswith("Sayfa"):
                    shown += f"  ·  {lab}"
            top = QTreeWidgetItem(self.tree, [shown, _pages((1, max(d.page_count, 1))), "", ""])
            top.setData(C_NAME, ROLE_FILE, d.original_name)
            top.setSizeHint(C_NAME, QSize(0, ROW_H))
            top.setFont(C_NAME, bold)
            top.setData(C_NAME, ROLE_SRC, (d.id, None))
            top.setToolTip(C_NAME, shown)
            self.tree.onay_kutusu_ekle(top)     # SIRA3H H5: EN SOLDA onay kutusu
            if whole is not None:
                top.setText(C_CAND, _similar(whole, "—"))
                self._button(top, BUTTON_TEXT, whole, BUTTON_TAM_METIN)
            else:
                n_free = sum(1 for p in parts if p.get("unmatched"))
                top.setText(C_CAND, f"kısmen eklendi · {n_free} belge açıkta")
            for p in parts:
                child = QTreeWidgetItem(top, [p["label"], _pages(p["pages"]), "", ""])
                child.setSizeHint(C_NAME, QSize(0, ROW_H))
                child.setData(C_NAME, ROLE_SRC, (d.id, p["seg"].id))
                child.setToolTip(C_NAME, p["label"])
                self.tree.onay_kutusu_ekle(child)   # SIRA3H H5: alt belge satırı da işaretlenebilir
                u = p.get("unmatched")
                if u is not None:
                    child.setText(C_CAND, _similar(u, "açıkta"))
                    self._button(child, PART_BUTTON_TEXT, u, PART_TAM_METIN)
                else:
                    child.setText(C_CAND, (f"→ EK-{p['annex']}'{style.annex_dative(p['annex'])} eklendi"
                                           if p.get("annex") else "eklendi"))
                    for c in (C_NAME, C_PAGES, C_CAND):
                        child.setForeground(c, gray)
            top.setExpanded(True)
            if whole is None:
                top.setForeground(C_CAND, QBrush(QColor(style.AMBER)))
        widths = [b.minimumWidth() for b in self.buttons()]
        # KUSUR-13: düğme sütununa üst sınır — aksi hâlde “Dosya” sütununa yer kalmıyordu.
        self.tree.setColumnWidth(C_BTN, min((max(widths) + 12) if widths else 40, DUGME_EN_FAZLA))
        # KUSUR-21 (F4): asgari yükseklikler satır YÜKSEKLİĞİNE göre yeniden hesaplanır — kurulumda
        # liste boşken `sizeHintForRow` gerçek satır yüksekliğini vermiyordu (1280×720'de 2 satır).
        self.tree.setMinimumHeight(self.liste_asgarisi())
        self._sutunlari_sigdir()
        self._yukseklik_uyarla()
        self._title()

    # ------------------------------------------- KUSUR-21b (SIRA3G G3): sütunlar sığsın
    def _sutunlari_sigdir(self) -> None:
        """Sütunları görünür alana sığdırır: dar pencerede yatay kaydırma çubuğu çıkmaz.

        “Dosya” sütunu en az ``DOSYA_EN_AZ`` kalır (D11); “Sayfa”/“Durum · en yakın ek”
        sütunları önce kendi içerik/asgari genişliklerine kadar kırpılır. Asgariler bile
        sığmazsa oranlı küçültme yapılır — yatay kaydırma hiçbir durumda gerekmez.
        """
        t, h = self.tree, self.tree.header()
        vw = t.viewport().width()
        if vw < 200:                       # pencere henüz yerleşmedi: ölçüm anlamsız
            return
        dugme = min(max(t.columnWidth(C_BTN), 40), DUGME_EN_FAZLA)
        kalan = vw - dugme - DOSYA_EN_AZ   # “Dosya” sütununa en az DOSYA_EN_AZ kalsın
        if kalan < 60:                     # aşırı dar: düğme sütunu da paylaşır
            dugme = max(40, vw - DOSYA_EN_AZ - 60)
            kalan = max(vw - dugme - DOSYA_EN_AZ, 60)
        # Her ölçümde önce içeriğe (ve başlığa) göre genişlet: önceki dar bir ölçümde kırpılan sütun, pencere
        # genişleyince de dar kalıp başlığı kesiyordu. ``sectionSize`` bekleyen yeniden boyutlandırmayı uygular.
        for sutun in (C_PAGES, C_CAND):
            h.setSectionResizeMode(sutun, QHeaderView.ResizeMode.ResizeToContents)
        sayfa = max(h.sectionSize(C_PAGES), 0)
        durum = max(h.sectionSize(C_CAND), 0)
        if sayfa + durum <= kalan:
            return
        hfm = h.fontMetrics()
        sayfa_en_az = hfm.horizontalAdvance(t.headerItem().text(C_PAGES)) + 16
        durum_en_az = max(hfm.horizontalAdvance("açıkta") + 16, 48)
        fazla = sayfa + durum - kalan
        kirp = min(fazla, max(sayfa - sayfa_en_az, 0))
        sayfa -= kirp
        fazla -= kirp
        kirp = min(fazla, max(durum - durum_en_az, 0))
        durum -= kirp
        fazla -= kirp
        if fazla > 0:                      # asgariler de sığmıyor: oranlı küçült
            oran = kalan / max(sayfa + durum, 1)
            sayfa = int(sayfa * oran)
            durum = int(durum * oran)
        h.setSectionResizeMode(C_PAGES, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(C_CAND, QHeaderView.ResizeMode.Interactive)
        t.setColumnWidth(C_PAGES, max(sayfa, 24))
        t.setColumnWidth(C_CAND, max(durum, 24))

    def _on_current(self, cur, _prev) -> None:
        if cur is None:
            return
        src = cur.data(C_NAME, ROLE_SRC)
        if src:
            self.previewRequested.emit(src[0], src[1])

    def set_enabled_actions(self, enabled: bool) -> None:
        for b in self.buttons():
            b.setEnabled(enabled)
