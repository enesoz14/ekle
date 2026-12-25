"""Sağ panel: seçili belge/segmentin canlı önizlemesi (Orijinal / Damgalı)."""

from __future__ import annotations

import logging
from typing import Optional

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from src import plat
from src.ui import style
from src.ui.controller import EkleController, PreviewPage
from src.ui.render import CIZIM_HATASI, render_page
from src.ui.widgets.common import buyut_ikonu

log = logging.getLogger("ekle.ui")

# Kullanıcıya istisna metni / dosya yolu gösterilmez; ayrıntı yalnız günlüktedir.
HAZIRLAMA_HATASI = "Önizleme hazırlanamadı. Dosya taşınmış, silinmiş ya da bozuk olabilir."
BOS_STIL = f"background: transparent; color: {style.MUTED}; padding: 40px;"


class PreviewPanel(QWidget):
    def __init__(self, controller: EkleController, parent=None) -> None:
        super().__init__(parent)
        self.ctl = controller
        self.match_id: Optional[str] = None
        # H6 (3.B(f)): ağaçta seçili BELGE kimlikleri (ağaç sırasıyla). Tek belgede 0/1 öğe.
        # Önizleme ilkini gösterir; Büyüt diyaloğu bu liste arasında gezinir.
        self.selection: list[str] = []
        self._unmatched: Optional[tuple[str, Optional[str]]] = None   # çekmeceden: (belge, parça)
        self.pages: list[PreviewPage] = []
        self.index = 0
        self.zoom = 1.0
        self.stamped = False
        self.buyut_dialog = None   # açık "Belgeyi Büyüt" penceresi (E3)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        seg = QHBoxLayout()
        seg.setSpacing(4)
        self.btn_orig = QPushButton("Orijinal")
        self.btn_stamp = QPushButton("Damgalı hali")
        self.btn_stamp.setToolTip("Belgenin, ek dosyasında görüneceği gibi kırmızı ek damgasıyla önizlemesi.")
        self.btn_orig.setObjectName("seg")
        self.btn_stamp.setObjectName("seg")
        self.btn_stamp.setProperty("stamp", True)
        self.btn_stamp.setObjectName("segStamp")
        for b in (self.btn_orig, self.btn_stamp):
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_orig.setChecked(True)
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        grp.addButton(self.btn_orig)
        grp.addButton(self.btn_stamp)
        self.btn_orig.clicked.connect(lambda: self.set_stamped(False))
        self.btn_stamp.clicked.connect(lambda: self.set_stamped(True))
        seg.addWidget(self.btn_orig)
        seg.addWidget(self.btn_stamp)
        seg.addStretch(1)
        self.btn_buyut = QToolButton()
        self.btn_buyut.setText("Büyüt")
        self.btn_buyut.setToolTip("Önizlenen belgeyi büyük pencerede aç")
        # H7 (3.B(g)): yazı tipinden bağımsız, QPainter ile çizilen büyüteç simgesi.
        self.btn_buyut.setIcon(buyut_ikonu())
        self.btn_buyut.setIconSize(QSize(20, 20))
        self.btn_buyut.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_buyut.setEnabled(False)
        self.btn_buyut.clicked.connect(self.buyut)
        seg.addWidget(self.btn_buyut)
        lay.addLayout(seg)

        self.caption = QLabel("Önizleme için bir belge seçin")
        self.caption.setObjectName("muted")
        self.caption.setWordWrap(True)
        lay.addWidget(self.caption)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("previewArea")
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.page_label = QLabel("Henüz bir belge seçilmedi.")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setStyleSheet(BOS_STIL)
        self.scroll.setWidget(self.page_label)
        lay.addWidget(self.scroll, 1)

        nav = QHBoxLayout()
        nav.setSpacing(4)
        self.prev = QToolButton()
        self.prev.setText("◀")
        self.next = QToolButton()
        self.next.setText("▶")
        self.pos = QLabel("0 / 0")
        self.pos.setMinimumWidth(56)
        self.pos.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zout = QToolButton()
        self.zout.setText("−")
        self.zin = QToolButton()
        self.zin.setText("+")
        self.fit = QToolButton()
        self.fit.setText("Sığdır" if plat.mac_mu() else "Genişliğe sığdır")   # Mac yazısında uzun ad kesiliyor
        self.fit.setToolTip("Genişliğe sığdır")
        self.prev.clicked.connect(lambda: self.go(-1))
        self.next.clicked.connect(lambda: self.go(1))
        self.zout.clicked.connect(lambda: self.set_zoom(self.zoom / 1.25))
        self.zin.clicked.connect(lambda: self.set_zoom(self.zoom * 1.25))
        self.fit.clicked.connect(lambda: self.set_zoom(1.0))
        for w in (self.prev, self.pos, self.next):
            nav.addWidget(w)
        nav.addStretch(1)
        for w in (self.zout, self.zin, self.fit):
            nav.addWidget(w)
        lay.addLayout(nav)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.render)
        self._update_nav()

    def aciklamayi_tasi(self, satir: Optional[QHBoxLayout]) -> None:
        """Sayfa açıklamasını kart başlığının yanına alır; ``None``: eski yerine (düğmelerin altına) döner."""
        if satir is None:
            self.layout().insertWidget(1, self.caption)
            self.caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        else:
            satir.addWidget(self.caption, 1)
            self.caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    # ------------------------------------------------------------------ durum
    def show_match(self, match_id: Optional[str]) -> None:
        self.match_id = match_id
        self.selection = [match_id] if match_id else []
        self._unmatched = None
        self.index = 0
        self._load_pages()

    def show_matches(self, kimlikler) -> None:
        """Ağaçta çoklu seçilen BELGELERİ gösterir (H6 / 3.B(f)).

        İlkinin sayfaları önizlenir; "Büyüt" bu sırayla belgeler arasında gezinir. Boş liste
        yok sayılır (ek başlığına tıklama mevcut önizlemeyi bozmasın).
        """
        kimlikler = [str(m) for m in (kimlikler or []) if m]
        if not kimlikler:
            return
        ilk = kimlikler[0]
        self.match_id = ilk
        self._unmatched = None
        self.index = 0
        self._load_pages()
        self.selection = list(kimlikler)   # `show_match` tek öğeye indirir; listeyi geri koy

    def _belge_sayfalari(self, match_id: str) -> list[PreviewPage]:
        """Büyüt diyaloğunun belge gezinmesi için bir belgenin sayfaları (damga durumu korunur)."""
        try:
            return list(self.ctl.preview_pages(match_id, self.stamped))
        except Exception:  # noqa: BLE001 — bir belge çizilemezse diyalog çökmesin
            log.exception("Belge sayfaları hazırlanamadı: %s", match_id)
            return []

    def show_unmatched(self, document_id: str, segment_id: Optional[str]) -> None:
        """Çekmecedeki (henüz eke bağlanmamış) bir dosyanın ya da içindeki bir belgenin sayfaları."""
        self.match_id = None
        self.selection = []          # H6: çekmece önizlemesi ağaç seçimine ait değil
        self._unmatched = (document_id, segment_id)
        self.index = 0
        self._load_pages()

    def set_stamped(self, value: bool) -> None:
        self.stamped = value
        self.btn_stamp.setChecked(value)
        self.btn_orig.setChecked(not value)
        self._load_pages()

    def refresh(self) -> None:
        """Çeviri vb. değişince sayfaları yeniden kur."""
        self._load_pages()

    def _load_pages(self) -> None:
        self.pages = []
        if self._unmatched:
            try:
                self.pages = self.ctl.unmatched_preview_pages(*self._unmatched)
            except Exception:  # noqa: BLE001
                log.exception("Önizleme sayfaları hazırlanamadı")
                self._hazirlanamadi()
        elif self.match_id:
            try:
                self.pages = self.ctl.preview_pages(self.match_id, self.stamped)
            except Exception:  # noqa: BLE001
                log.exception("Önizleme sayfaları hazırlanamadı")
                self._hazirlanamadi()
        self.index = min(self.index, max(len(self.pages) - 1, 0))
        self.render()

    def _hazirlanamadi(self) -> None:
        self.caption.setText(HAZIRLAMA_HATASI)
        self._sayfa_iletisi("")

    def _sayfa_iletisi(self, metin: str) -> None:
        """Sayfa alanında resim yerine düz ileti (önceki sayfanın resmi/çerçevesi kalmaz)."""
        self.page_label.setPixmap(QPixmap())
        self.page_label.setStyleSheet(BOS_STIL)
        self.page_label.setText(metin)
        self.page_label.adjustSize()

    def go(self, delta: int) -> None:
        if not self.pages:
            return
        self.index = max(0, min(self.index + delta, len(self.pages) - 1))
        self.render()

    def set_zoom(self, z: float) -> None:
        self.zoom = max(0.3, min(z, 4.0))
        self.render()

    def _update_nav(self) -> None:
        n = len(self.pages)
        self.pos.setText(f"{self.index + 1} / {n}" if n else "0 / 0")
        self.prev.setEnabled(self.index > 0)
        self.next.setEnabled(self.index < n - 1)
        for b in (self.zin, self.zout, self.fit, self.btn_buyut):
            b.setEnabled(n > 0)

    # ----------------------------------------------------- büyük görüntüleyici
    def buyut(self) -> None:
        """O an önizlenen belgeyi/sayfa kümesini büyük görüntüleyicide açar (3.8a)."""
        if not self.pages:
            return
        if self.buyut_dialog is not None:
            try:
                self.buyut_dialog.close()
            except RuntimeError:      # KUSUR-22b: C++ nesnesi zaten silinmiş (WA_DeleteOnClose)
                pass
            self.buyut_dialog = None
        from src.ui.dialogs.belge_buyut import BelgeBuyutDialog

        self.buyut_dialog = BelgeBuyutDialog(
            self.pages, self.index, parent=self.window(),
            belgeler=list(self.selection), sayfa_getir=self._belge_sayfalari)
        # KUSUR-22b: diyalog kapanınca C++ nesnesi silinir (WA_DeleteOnClose); `finished`
        # silmeden ÖNCE geldiği için referansı burada bırakıyoruz (yoksa silinmiş nesneye
        # `close()` çağrısı süreci çökertiyordu: 0xC0000409).
        self.buyut_dialog.finished.connect(self._buyut_kapandi)
        self.buyut_dialog.show()
        self.buyut_dialog.raise_()

    def _buyut_kapandi(self, *_bilgi) -> None:
        """Kapanan Büyüt diyaloğunun bayat referansını bırakır (KUSUR-22b)."""
        self.buyut_dialog = None

    # --------------------------------------------------------------- çizim
    def render(self) -> None:
        self._update_nav()
        if not self.pages:
            if not self.match_id and not self._unmatched:
                self.page_label.setPixmap(QPixmap())
                self.page_label.setText("Önizleme için eşleşme tablosundan bir belge seçin.")
                self.page_label.adjustSize()
            return
        p = self.pages[self.index]
        self.caption.setText(p.caption)
        dpr = self.devicePixelRatioF() or 1.0
        avail = max(self.scroll.viewport().width() - 18, 120)
        width = int(avail * self.zoom)
        try:
            img = render_page(p.pdf, p.page_index, int(width * dpr), stamp=p.stamp)
        except Exception:  # noqa: BLE001
            log.exception("Sayfa çizilemedi")
            self._sayfa_iletisi(CIZIM_HATASI)
            return
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self.page_label.setText("")
        self.page_label.setPixmap(pm)
        self.page_label.setStyleSheet("background: white; border: 1px solid #C8CCD3;")
        self.page_label.adjustSize()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if self.pages:
            self._timer.start()
