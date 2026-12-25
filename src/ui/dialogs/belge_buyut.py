"""SIRA3E E3 — Sağ önizlemedeki belgeyi büyük pencerede gösteren görüntüleyici (3.8a).

Sayfa çizimi mevcut önizleme render yolunu (`src.ui.render.render_page`) kullanır;
yeni dış bağımlılık/HTTP yoktur. Yakınlaştırma (düğme + Ctrl+tekerlek), "Sığdır"
(genişliğe) ve kaydırma vardır; Esc kapatır.
"""

from __future__ import annotations

import logging
from typing import Optional, Sequence

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QScrollArea, QSpinBox, QToolButton, QVBoxLayout,
    QWidget,
)

from src.plat import sistem as _plat_sistem
from src.ui.controller import PreviewPage
from src.ui.render import CIZIM_HATASI, render_page

log = logging.getLogger("ekle.ui")

OLCEK_ADIMI = 1.25
EN_KUCUK_OLCEK = 0.2
# KUSUR-22a (F6): 8x ölçek gereksizdi (sayfa zaten 8 kat büyütülünce okunmuyor, çizim pahalı):
# en fazla ≈4x; ayrıca tek bir çizim isteği `EN_BUYUK_PIKSEL` cihaz pikselini aşmaz.
EN_BUYUK_OLCEK = 4.0
EN_BUYUK_PIKSEL = 4000
# Art arda gelen yakınlaştırma tıkları tek çizimde birleştirilir (her tıkta yeniden çizim yok).
CIZIM_GECIKME_MS = 120


class _BuyutAlan(QScrollArea):
    """Kaydırmalı büyük görüntü alanı; Ctrl+tekerlek yakınlaştırır, düz tekerlek kaydırır."""

    def __init__(self, dialog: "BelgeBuyutDialog", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._dialog = dialog

    def wheelEvent(self, e) -> None:  # noqa: N802
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if e.angleDelta().y() > 0:
                self._dialog.yakinlastir()
            elif e.angleDelta().y() < 0:
                self._dialog.uzaklastir()
            e.accept()
            return
        super().wheelEvent(e)


class BelgeBuyutDialog(QDialog):
    """Önizlenen belgeyi (o an gösterilen sayfa kümesini) büyük gösteren modeless pencere."""

    def __init__(self, pages: Sequence[PreviewPage], index: int = 0,
                 parent: Optional[QWidget] = None,
                 belgeler: Optional[Sequence[str]] = None,
                 sayfa_getir=None) -> None:
        super().__init__(parent)
        self.pages: list[PreviewPage] = list(pages)
        self.index = max(0, min(int(index), len(self.pages) - 1)) if self.pages else 0
        self.zoom = 1.0
        # H6 (3.B(f)): çoklu seçimde ağaçtaki belgeler AĞAÇ SIRASIYLA. `belgeler[0]` ekranda
        # gösterilen belgedir (`pages` onun sayfaları); gezinme bunlar arasında döner.
        # `sayfa_getir(match_id)` bir belgenin sayfalarını verir (damga durumu çağıranda).
        self.belgeler: list[str] = [str(b) for b in (belgeler or []) if b]
        self.sayfa_getir = sayfa_getir
        self.belge_index = 0
        self.setWindowTitle("Belgeyi Büyüt")
        self.setModal(False)
        # KUSUR-22b (F6): kapanan diyalog silinsin; aç/kapat döngüsünde pencere çocukları birikmez.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._ciz_timer = QTimer(self)          # geciktirilmiş çizim (yakınlaştırma tıkları birleşir)
        self._ciz_timer.setSingleShot(True)
        self._ciz_timer.setInterval(CIZIM_GECIKME_MS)
        self._ciz_timer.timeout.connect(self._ciz)
        self._boyut_ve_konum()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.caption = QLabel("")
        self.caption.setObjectName("muted")
        self.caption.setWordWrap(True)
        lay.addWidget(self.caption)

        self.scroll = _BuyutAlan(self)
        self.scroll.setObjectName("previewArea")
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.resim = QLabel("")
        self.resim.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.resim)
        lay.addWidget(self.scroll, 1)

        # --- belge gezinme çubuğu (H6 / 3.B(f)): yalnız çoklu seçimde görünür ----
        self.belge_gezinme = QHBoxLayout()
        self.belge_gezinme.setSpacing(4)
        self.btn_belge_onceki = QToolButton()
        self.btn_belge_onceki.setText("‹ Önceki belge")
        self.btn_belge_onceki.setToolTip("Seçili belgeler arasında öncekine geç")
        self.btn_belge_sonraki = QToolButton()
        self.btn_belge_sonraki.setText("Sonraki belge ›")
        self.btn_belge_sonraki.setToolTip("Seçili belgeler arasında sonrakine geç")
        self.belge_sayaci = QLabel("")
        self.belge_sayaci.setMinimumWidth(48)
        self.belge_sayaci.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.belge_sayaci.setToolTip("Seçili belgeler arasında kaçıncı belge")
        self.btn_belge_onceki.clicked.connect(lambda: self.belge_git(self.belge_index - 1))
        self.btn_belge_sonraki.clicked.connect(lambda: self.belge_git(self.belge_index + 1))
        self.belge_gezinme.addWidget(self.btn_belge_onceki)
        self.belge_gezinme.addWidget(self.btn_belge_sonraki)
        self.belge_gezinme.addWidget(self.belge_sayaci)
        self.belge_gezinme.addStretch(1)
        lay.addLayout(self.belge_gezinme)

        # --- sayfa gezinme çubuğu (3.8b) --------------------------------
        gezinme = QHBoxLayout()
        gezinme.setSpacing(4)
        self.btn_onceki = QToolButton()
        self.btn_onceki.setText("‹ Önceki")
        self.btn_onceki.setToolTip("Önceki sayfa (← / PageUp)")
        self.btn_sonraki = QToolButton()
        self.btn_sonraki.setText("Sonraki ›")
        self.btn_sonraki.setToolTip("Sonraki sayfa (→ / PageDown)")
        self.sayfa_etiketi = QLabel("Sayfa")
        self.sayfa_kutu = QSpinBox()
        self.sayfa_kutu.setToolTip("Sayfa numarası (1 tabanlı)")
        self.sayfa_kutu.setKeyboardTracking(False)
        self.sayfa_kutu.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sayfa_kutu.setMinimumWidth(62)
        self.sayfa_kutu.setRange(1, max(1, len(self.pages)))
        self.sayfa_kutu.setValue(self.index + 1)
        self.sayfa_toplam = QLabel("")
        self.btn_onceki.clicked.connect(self.onceki)
        self.btn_sonraki.clicked.connect(self.sonraki)
        self.sayfa_kutu.valueChanged.connect(self._kutu_degisti)
        gezinme.addWidget(self.btn_onceki)
        gezinme.addWidget(self.btn_sonraki)
        gezinme.addSpacing(8)
        gezinme.addWidget(self.sayfa_etiketi)
        gezinme.addWidget(self.sayfa_kutu)
        gezinme.addWidget(self.sayfa_toplam)
        gezinme.addStretch(1)
        lay.addLayout(gezinme)

        nav = QHBoxLayout()
        nav.setSpacing(4)
        self.zout = QToolButton()
        self.zout.setText("−")
        self.zout.setToolTip(_plat_sistem.kisayol("Uzaklaştır (Ctrl+tekerlek aşağı)"))
        self.zin = QToolButton()
        self.zin.setText("+")
        self.zin.setToolTip(_plat_sistem.kisayol("Yakınlaştır (Ctrl+tekerlek yukarı)"))
        self.fit = QToolButton()
        self.fit.setText("Sığdır")
        self.fit.setToolTip("Sayfayı alan genişliğine sığdır")
        self.zoom_lbl = QLabel("")
        self.zoom_lbl.setMinimumWidth(56)
        self.zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.kapat = QToolButton()
        self.kapat.setText("Kapat (Esc)")
        self.zout.clicked.connect(self.uzaklastir)
        self.zin.clicked.connect(self.yakinlastir)
        self.fit.clicked.connect(self.sigdir)
        self.kapat.clicked.connect(self.close)
        for w in (self.zout, self.zin, self.fit, self.zoom_lbl):
            nav.addWidget(w)
        nav.addStretch(1)
        nav.addWidget(self.kapat)
        lay.addLayout(nav)

        self._durum()
        if self.pages:
            self._ciz()
        self._klavye_kur()

    # ------------------------------------------------------------ yerleşim
    def _boyut_ve_konum(self) -> None:
        """Ana pencerenin ≈%85'i boyutunda, ortasına ortalanmış (ekran dışına taşmaz)."""
        ebeveyn = self.parentWidget()
        geo = ebeveyn.window().geometry() if ebeveyn is not None else None
        if geo is None or geo.width() < 200 or geo.height() < 200:
            ekran = QApplication.primaryScreen()
            geo = ekran.availableGeometry() if ekran is not None else None
        if geo is None:                                  # çok nadir: ekran yok
            self.resize(900, 650)
            return
        w = min(max(int(geo.width() * 0.85), 560), geo.width())
        h = min(max(int(geo.height() * 0.85), 420), geo.height())
        self.resize(w, h)
        self.move(geo.center().x() - w // 2, geo.center().y() - h // 2)

    # ------------------------------------------------------------ gezinme
    def onceki(self) -> None:
        """Önceki sayfaya geçer (ilk sayfada etkisiz)."""
        self.sayfa_git(self.index - 1)

    def sonraki(self) -> None:
        """Sonraki sayfaya geçer (son sayfada etkisiz)."""
        self.sayfa_git(self.index + 1)

    def sayfa_git(self, indeks: int) -> None:
        """0 tabanlı `indeks` sayfasına gider; sınır dışı istek kırpılır.

        `pages` listesi zaten yalnız önizlenen belgenin/alt belgenin sayfalarını
        (`page_start..page_end` aralığı) taşıdığı için aralık dışına çıkılamaz.
        """
        if not self.pages:
            self._gezinme_durum()
            return
        yeni = max(0, min(int(indeks), len(self.pages) - 1))
        if yeni == self.index:
            self._gezinme_durum()
            return
        self.index = yeni
        self._ciz()
        self.scroll.verticalScrollBar().setValue(0)

    def _kutu_degisti(self, deger: int) -> None:
        """Sayfa kutusu (1 tabanlı gösterim) → 0 tabanlı iç indeks."""
        self.sayfa_git(int(deger) - 1)

    # ------------------------------------------- belge gezinmesi (H6 / 3.B(f))
    def belge_git(self, indeks: int) -> None:
        """Seçili BELGELER arasında `indeks`'e geçer; sınır dışı istek kırpılır.

        `belgeler` ağaç sırasıyla verilir (`preview.selection`); her belgenin sayfaları
        `sayfa_getir(match_id)` ile çağırandan alınır (damga durumu orada bilinir). Yeni
        belgeye geçerken sayfa başa alınır; tek belgede/destek yoksa hiçbir şey değişmez.
        """
        if len(self.belgeler) <= 1 or not callable(self.sayfa_getir):
            self._belge_durum()
            return
        yeni = max(0, min(int(indeks), len(self.belgeler) - 1))
        if yeni == self.belge_index:
            self._belge_durum()
            return
        sayfalar = list(self.sayfa_getir(self.belgeler[yeni]) or [])
        if not sayfalar:            # belge çizilemiyorsa konum değişmesin
            self._belge_durum()
            return
        self.belge_index = yeni
        self.pages = sayfalar
        self.index = 0
        self.scroll.verticalScrollBar().setValue(0)
        self._ciz()                 # `_ciz` → `_durum` → `_belge_durum` (sayaç/düğmeler tazelenir)

    def _belge_durum(self) -> None:
        """Belge gezinme çubuğunu günceller: çoklu seçimde görünür, sayaç "n / m" (H6)."""
        coklu = len(self.belgeler) > 1
        for w in (self.btn_belge_onceki, self.btn_belge_sonraki, self.belge_sayaci):
            w.setVisible(coklu)
        if not coklu:
            return
        self.belge_index = max(0, min(self.belge_index, len(self.belgeler) - 1))
        self.btn_belge_onceki.setEnabled(self.belge_index > 0)
        self.btn_belge_sonraki.setEnabled(self.belge_index < len(self.belgeler) - 1)
        self.belge_sayaci.setText(f"{self.belge_index + 1} / {len(self.belgeler)}")

    def _gezinme_durum(self) -> None:
        """Önceki/sonraki düğmeleri ile sayfa kutusunun etkinliğini günceller."""
        n = len(self.pages)
        tek = n <= 1
        self.btn_onceki.setEnabled((not tek) and self.index > 0)
        self.btn_sonraki.setEnabled((not tek) and self.index < n - 1)
        self.sayfa_kutu.setEnabled(not tek)
        self.sayfa_kutu.blockSignals(True)
        self.sayfa_kutu.setRange(1, max(1, n))
        self.sayfa_kutu.setValue(self.index + 1)
        self.sayfa_kutu.blockSignals(False)
        self.sayfa_toplam.setText(f"/ {n}" if n else "/ 0")

    # ------------------------------------------------------------- çizim
    def yakinlastir(self) -> None:
        self._olcek(self.zoom * OLCEK_ADIMI)

    def uzaklastir(self) -> None:
        self._olcek(self.zoom / OLCEK_ADIMI)

    def sigdir(self) -> None:
        """Sayfayı alan genişliğine sığdır (ölçek 1.0 = sığdır)."""
        self._olcek(1.0)

    def _olcek(self, deger: float) -> None:
        """Ölçeği ayarlar; çizim kısa süre geciktirilir (KUSUR-22a: art arda tıklar tek çizim)."""
        self.zoom = max(EN_KUCUK_OLCEK, min(float(deger), EN_BUYUK_OLCEK))
        self._durum()                 # ölçek etiketi/düğmeler hemen güncellenir
        self._ciz_timer.start()       # yeniden başlar: yalnız son tık çizdirir

    def _durum(self) -> None:
        self.zoom_lbl.setText(f"%{int(round(self.zoom * 100))}")
        for b in (self.zin, self.zout, self.fit):
            b.setEnabled(bool(self.pages))
        self._gezinme_durum()
        self._belge_durum()

    def _ciz(self) -> None:
        if self._ciz_timer.isActive():   # bekleyen gecikmeli çizim varsa iptal (tek çizim)
            self._ciz_timer.stop()
        self._durum()
        if not self.pages:
            self.caption.setText("Gösterilecek belge yok.")
            self.resim.setPixmap(QPixmap())
            self.resim.adjustSize()
            return
        p = self.pages[self.index]
        self.caption.setText(p.caption)
        dpr = self.devicePixelRatioF() or 1.0
        taban = max(self.scroll.viewport().width() - 18, 240)
        # KUSUR-22a: tek çizim isteği EN_BUYUK_PIKSEL cihaz pikselini AŞMAZ (4x + yüksek DPI'da
        # 4640 px isteniyordu); sınır aşılırsa istenen genişlik kırpılır.
        genislik = max(1, min(int(int(taban * self.zoom) * dpr), EN_BUYUK_PIKSEL))
        try:
            img = render_page(p.pdf, p.page_index, genislik, stamp=p.stamp)
        except Exception:  # noqa: BLE001
            log.exception("Büyük görüntüleyici sayfayı çizemedi")
            self.resim.setPixmap(QPixmap())
            self.resim.setText(CIZIM_HATASI)
            self.resim.adjustSize()
            return
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self.resim.setText("")
        self.resim.setPixmap(pm)
        self.resim.setStyleSheet("background: white; border: 1px solid #C8CCD3;")
        self.resim.adjustSize()

    # ------------------------------------------------------- olaylar
    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if self.pages:
            self._ciz()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if self.pages:
            self._ciz()

    def _klavye_kur(self) -> None:
        """Klavye gezinmesini diyalog düzeyinde yakala (KUSUR-19).

        Odak kaydırma alanında/düğmede/sayfa kutusunda olsa da tuşlar aynı işi
        yapmalı; kaydırma alanı ←/→ tuşlarını kendi tüketiyor, sayfa kutusu ise
        PageUp/PageDown ile değeri 10'ar artırıyordu. Bu yüzden diyaloğun kendisi
        ve tüm alt widget'ları için olay süzgeci kurulur.
        """
        for w in [self, *self.findChildren(QWidget)]:
            w.installEventFilter(self)

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if e.type() == QEvent.Type.KeyPress and self._tus_isle(e, obj):
            return True
        return super().eventFilter(obj, e)

    def _tus_isle(self, e, kaynak: Optional[QWidget] = None) -> bool:
        """Tuşu işler; tükettiyse True. `kaynak`: olayın gittiği widget (odak)."""
        tus = e.key()
        if tus == Qt.Key.Key_Escape:
            self.close()
            e.accept()
            return True
        if not self.pages:                   # belge yokken gezinme tuşları yok sayılır
            return False
        kutu = self.sayfa_kutu
        kutu_odakta = kaynak is kutu or (kutu.lineEdit() is not None
                                         and kaynak is kutu.lineEdit())
        if kutu_odakta:
            if tus in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                kutu.interpretText()          # yazılan değeri kutuya işle
                self.sayfa_git(kutu.value() - 1)
                e.accept()
                return True
            if tus in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                return False                  # metin imleci: kutuya bırak
        if tus in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            self.sonraki()
            e.accept()
            return True
        if tus in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.onceki()
            e.accept()
            return True
        if tus == Qt.Key.Key_Home:
            self.sayfa_git(0)
            e.accept()
            return True
        if tus == Qt.Key.Key_End:
            self.sayfa_git(len(self.pages) - 1)
            e.accept()
            return True
        return False

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if self._tus_isle(e, self):
            return
        super().keyPressEvent(e)
