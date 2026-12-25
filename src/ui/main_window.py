"""PyQt6 ana pencere: sol kenar menü + özet kartları + eşleştirme / çekmece + önizleme / çıktı."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import QEvent, QItemSelectionModel, QObject, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton, QSizePolicy,
    QSplitter, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from src import ayarlar, features, logging_setup, plat
from src.gunluk_maske import gizli
from src.models.schemas import ExportMode, ExportResult, MatchStatus
from src.parsers.client_folder_indexer import DUZ_METIN_NOTU
from src.mcp_server import onay
from src.plat import sistem as _plat_sistem, yollar
from src.session import TUTARSIZ_OTURUM_UYARISI, YENIDEN_OKUMA_UYARISI, CaseSession
from src.ui import style
from src.ui.controller import (
    ANALYSIS_STEPS, EXPORT_STEPS, STEPS, CancelToken, Cancelled, EkleController, Q_CANDIDATE, Q_DELIL_EK, Q_DEVAM, Q_FOREIGN, Q_MOVE,
    Q_NUMBERING, Q_SUGGEST, Q_TABLE,
)
from src.ui.dialogs.dialogs import (
    ExportSummaryDialog, NewAnnexDialog, default_answer_dialog,
)
from src.ui.dialogs.hakkinda_dialog import HakkindaDialog
from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog
from src.ui.dialogs.progress_dialog import ProgressDialog
from src.ui.dialogs.replace_dialog import ReplaceDocumentDialog
from src.ui.widgets.bilgi_seridi import BilgiSeridi, sade_mesajlar
from src.ui.widgets.common import InfoIcon, KpiCard, baslangic_klasoru, klasoru_hatirla
from src.ui.widgets.drawer import UnmatchedDrawer
from src.ui.widgets.export_panel import ExportPanel
from src.ui.widgets.left_panel import LeftPanel
from src.ui.widgets.match_tree import MatchTree
from src.ui.widgets.preview import PreviewPanel
from src.ui.workers import (
    OLLAMA_DOWN, OLLAMA_OK, AcilisDenetimWorker, ModelIndirmeWorker, OllamaKurmaWorker, OllamaPoller, TaskWorker,
)

#: macOS 14'ten eski Mac'te Ollama kurulumu önerilmez; yerine bu cümle gösterilir.
MAC_ESKI_OLLAMA_METNI = "Yapay zekâ desteği macOS 14 ve üstünü ister; uygulamanın öteki bölümleri çalışır."
#: Mac'te Word ekleri düz yazıya düştüyse ve LibreOffice yoksa bilgi şeridine eklenir.
MAC_LIBREOFFICE_NOTU = ("Word dosyaları düz yazı olarak alındı. Görünümleriyle girmeleri için ücretsiz LibreOffice'i "
                        "kurun, EKLE'yi kapatıp yeniden açın ve yeniden analiz edin.")

log = logging.getLogger("ekle.ui")

AnswerFn = Callable[[str, dict], bool]
STEP_LABELS = dict(STEPS)
# KUSUR-21 (SIRA3F F4): 1280×720'de eşleştirme ağacının görünür alanı en az bu kadar olmalı.
AGAC_EN_AZ = 200
SECENEK_EN_AZ = 110      # alçak pencerede "Ek dosyaları" seçeneklerinin görünen en az yüksekliği
#: Bundan alçak pencerede yer tabloya verilir: yoğun sayaç kartları, kısa açıklama + (i), dar boşluklar.
ALCAK_PENCERE = 860
#: Dizüstü boyu pencere (%125 ölçekte 1920×1080 ≈1536×785, %150'de ≈1280×641, 1366×768): bundan alçak pencerede
#: "Ek dosyaları" yalnız dört çıktı türü kadar yer tutar (kalanı kaydırılır), kalan yükseklik önizlemeye verilir.
ORTA_UST = 1000          # bu boydan itibaren "Ek dosyaları" en çok pencerenin %30'u kadardır, kalanı önizlemenin
TAM_EKRAN = 1040         # 1920×1080 tam ekran; bundan yüksek pencerede fazlalık önizleme ile ayarlar arasında bölüşülür
TEK_SATIR_NOT = 760      # bundan alçak pencerede bilgi notları tek satıra iner ("Tümünü göster" ile açılır)
#: "Yapay zekâ hazır" bildirimi: kendiliğinden kapanma süresi ve genişliği.
BILDIRIM_MS = 8000
BILDIRIM_EN = 360
#: Kayıtlı dava açılırken çalışma kopyaları silinmişse yapılan yeniden okuma adımları (arka plan).
OKUMA_STEPS = STEPS[2:5]


class _Bridge(QObject):
    """Arka plan iş parçacıklarından ana iş parçacığına güvenli geçiş: günlük satırı ve adım yüzdesi."""

    line = pyqtSignal(str)
    pct = pyqtSignal(str, float, str)


def _card(title: str, hint: str = "") -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 12)
    lay.setSpacing(6)
    t = QLabel(title)
    t.setObjectName("sectionTitle")
    lay.addWidget(t)
    if hint:
        h = QLabel(hint)
        h.setObjectName("muted")
        h.setWordWrap(True)
        lay.addWidget(h)
    return f, lay


def _blend_title_bar(win: QMainWindow) -> None:
    """Windows 11: başlık çubuğunu uygulama arka planıyla aynı renge boyar (siyah bant kalmaz)."""
    if not plat.windows_mu():
        return

    def colorref(hex_color: str) -> int:
        r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
        return r | (g << 8) | (b << 16)

    _plat_sistem.windows_baslik_cubugu_boya(
        int(win.winId()),
        ((20, 0),                         # DWMWA_USE_IMMERSIVE_DARK_MODE: kapalı
         (35, colorref(style.BG)),        # DWMWA_CAPTION_COLOR
         (34, colorref(style.BG)),        # DWMWA_BORDER_COLOR
         (36, colorref(style.TEXT))),     # DWMWA_TEXT_COLOR
    )


class _TitleBar(QWidget):
    """Uygulama arka planıyla aynı renkte, yalnızca sürükleme ve pencere düğmeleri olan çubuk."""

    def __init__(self, win: QMainWindow) -> None:
        super().__init__(win)
        self._win = win
        self.setObjectName("main")
        self.setFixedHeight(32)
        self.setStyleSheet(
            f"QWidget#main {{ background: {style.BG}; }}"
            f"QPushButton {{ background: transparent; border: none; border-radius: 0; color: {style.TEXT};"
            " font-size: 11pt; min-width: 46px; max-width: 46px; min-height: 32px; max-height: 32px; padding: 0; }"
            "QPushButton:hover { background: rgba(0,0,0,0.07); }"
            "QPushButton#close:hover { background: #E81123; color: white; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addStretch(1)
        for text, name, slot in (("–", "min", win.showMinimized), ("▢", "max", self._toggle_max),
                                 ("✕", "close", win.close)):
            b = QPushButton(text)
            b.setObjectName(name)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(slot)
            lay.addWidget(b)

    def _toggle_max(self) -> None:
        self._win.showNormal() if self._win.isMaximized() else self._win.showMaximized()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and not self._win.isMaximized():
            self._win.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        self._toggle_max()


class _CiktiAlani(QScrollArea):
    """Tercih edilen boyu dışarıdan verilebilen kaydırma alanı (Qt kendi önerisini 24 yazı satırıyla sınırlar).
    Asgari boy olarak verilmez: yüksek pencere tek adımda küçültülünce olduğundan uzun kalırdı."""

    _boy = 0

    def boy_oner(self, boy: int) -> None:
        if boy != self._boy:
            self._boy = boy
            self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802
        oneri = super().sizeHint()
        return QSize(oneri.width(), self._boy) if self._boy else oneri


class MainWindow(QMainWindow):
    _GRIP = 6

    def _edges(self, pos) -> Qt.Edge:
        g, e = self._GRIP, Qt.Edge(0)
        if pos.x() <= g:
            e |= Qt.Edge.LeftEdge
        if pos.x() >= self.width() - g:
            e |= Qt.Edge.RightEdge
        if pos.y() <= g:
            e |= Qt.Edge.TopEdge
        if pos.y() >= self.height() - g:
            e |= Qt.Edge.BottomEdge
        return e

    def mousePressEvent(self, e) -> None:  # noqa: N802
        edges = self._edges(e.position().toPoint())
        if e.button() == Qt.MouseButton.LeftButton and edges and not self.isMaximized() and not plat.mac_mu():
            self.windowHandle().startSystemResize(edges)
        else:
            super().mousePressEvent(e)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        _blend_title_bar(self)

    def __init__(
        self,
        controller: Optional[EkleController] = None,
        answer: Optional[AnswerFn] = None,
        poll_ollama: bool = True,
        error_handler: Optional[Callable[[str], None]] = None,
        show_summary: bool = True,
        session: Optional[CaseSession] = None,
    ) -> None:
        super().__init__()
        # U1: pencere artık oturumun sahibi; denetleyici oturumun motoru (aynı nesne).
        self.session = session or CaseSession(engine=controller)
        self.ctl = self.session.engine
        self._answer = answer
        self._error_handler = error_handler
        self._show_summary = show_summary
        self._cancel = CancelToken()
        self._worker: Optional[TaskWorker] = None
        self._refine_worker: Optional[TaskWorker] = None   # arka plan yapay zekâ araması (arayüzü meşgul etmez)
        self._refine_nesil = 0                             # yeni analiz/kayıtlı dava açılınca eski sonuç atılır
        self._refine_base = ""
        self._busy = False
        self._last_step = "analyze"
        self._cur_step: Optional[str] = None
        self._step_t0 = self._task_t0 = time.perf_counter()
        self._prog: Optional[ProgressDialog] = None
        # SIRA5D D5: adresle bağlantı sunucusu. Pencere kurulurken SÜREÇ BAŞLATILMAZ
        # (yalnız `src/main.py:main` içinde, pencere göründükten sonra başlatılır).
        self._http = None
        # KUSUR-21d (SIRA3G G3): durum çubuğu etiketi yalnız YENİ bir geri alınabilir işlemde
        # (bırakma / yerine belge) yazılır; onay/red sonrası “geri alındı.” iletisi korunur.
        self._son_undo_derinligi = 0
        # Bilgi şeridi: kullanıcı × ile kapattığı notların imzası (aynı notlar `refresh_all` ile geri gelmesin);
        # yeni analiz / kayıtlı dava açılınca sıfırlanır.
        self._bilgi_kapali_imza: Optional[tuple] = None
        from src.version import APP_VERSION

        self.setWindowTitle(f"EKLE — Dava Eklerini Hazırlama  (v{APP_VERSION})")
        if style.ICON_PNG.exists():
            self.setWindowIcon(QIcon(str(style.ICON_PNG)))
        # Boyutlar mantıksal piksel (ekran ölçeği uygulanmış) olduğundan, yüksek ölçekte (%125–%200)
        # kullanılabilir ekran alanını aşmasın diye ekrana göre sınırlanır.
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr is not None else None
        w, h = (min(1480, avail.width()), min(920, avail.height())) if avail else (1480, 920)
        self.resize(w, h)
        self.setMinimumSize(min(1180, w), min(720, h))
        self.setStyleSheet(style.QSS)

        # ---- kenar menü
        self.left = LeftPanel()
        # KUSUR-17 (D14): 276 → 246. 1280×720'de eşleştirme ağacında “Güven” rozeti ve “Dil”/“Çevir”
        # başlıkları için yer açılır; 246 sol panelin asgari içerik genişliğidir (onay kutusu 164 +
        # 6 boşluk + 16 bilgi simgesi + panel/çip dolguları).
        self.left.setFixedWidth(246)

        # ---- üst çubuk
        top = QHBoxLayout()
        top.setSpacing(8)
        c1 = QLabel("EKLE")
        c1.setObjectName("crumbMuted")
        sep = QLabel("/")
        sep.setObjectName("crumbMuted")
        self.crumb = QLabel("Ek Eşleştirme")
        self.crumb.setObjectName("crumb")
        self.top_status = QLabel("Başlamak için dilekçeyi ve ek belgeler klasörünü seçin.")
        self.top_status.setObjectName("muted")
        top.addWidget(c1)
        top.addWidget(sep)
        top.addWidget(self.crumb)
        top.addStretch(1)
        top.addWidget(self.top_status)
        # SIRA5C C3 + SIRA5D D5: yapay zekâ uygulaması bağlantısı ve dava bazlı veri paylaşımı onayı
        # TEK pencerededir (kullanıcı isteği 11.11.2026: eski "Dava ▾" menüsü kaldırıldı; onay,
        # "Yapay Zekâ Uygulamasına Bağla" penceresindeki bölümden verilir).
        self.mcp_onay_eylemi = QAction("Veri paylaşımı onayı…", self)
        self.mcp_onay_eylemi.triggered.connect(self.mcp_onay_ac)
        self.ayarlar_btn = QPushButton("Yapay Zekâ Uygulamasına Bağla")
        self.ayarlar_btn.setObjectName("soft")
        self.ayarlar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ayarlar_btn.setToolTip("Yapay zekâ uygulaması bağlantısı ve bu dava için veri paylaşımı onayı")
        self.ayarlar_btn.clicked.connect(self.ayarlar_ac)
        top.addWidget(self.ayarlar_btn)
        self.open_case_btn = QPushButton("Kayıtlı Davayı Aç…")
        self.open_case_btn.setObjectName("soft")
        self.open_case_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_case_btn.setToolTip("Daha önce hazırlanmış bir dava çalışmasını kaldığı yerden açar.")
        self.open_case_btn.clicked.connect(self.open_saved_case)
        top.addWidget(self.open_case_btn)
        # İlk açılış rehberi (11.11.2026): ilk açılışta kendiliğinden; bu düğme baştan gösterir.
        self.rehber_btn = QPushButton("?")
        self.rehber_btn.setObjectName("soft")
        self.rehber_btn.setFixedWidth(34)
        self.rehber_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rehber_btn.setToolTip("Rehber: ekranın bölümlerini adım adım tanıtır")
        self.rehber_btn.clicked.connect(lambda: self.rehberi_baslat(yeniden=True))
        top.addWidget(self.rehber_btn)
        self.rehber = None
        # Yapay zekâ bileşenlerinin (Ollama modelleri) ilk açılışta indirilmesi: bkz. `acilis_akisi`.
        self._acilis_isci: Optional[AcilisDenetimWorker] = None
        self._yz_isci: Optional[ModelIndirmeWorker] = None
        self._yz_eksik: list[str] = []
        self._yz_hazir_bekliyor = False         # indirme bitti; bildirim meşguliyet bitince gösterilecek
        self._yz_sunucu_bekleniyor = False      # açılışta Ollama yoktu: belirince denetim yinelenir
        self._yz_baslatma_denemesi = 0
        self._mac_oneri_yapildi = False
        self._ollama_isci: Optional[OllamaKurmaWorker] = None
        self._ollama_kurulamadi = False
        self._analiz_yzsiz = False              # açık davanın analizi yapay zekâ hazır değilken yapıldı
        self._rehber_b_bekliyor = False         # sonuç bölümü ilerleme penceresi kapanınca açılacak
        self._rehber_devam = False              # "?" ile tekrar edilen dosya bölümünden sonra sonuç bölümü
        self._acilis_rehberi_yapildi = False    # ana rehber açılış akışında en çok bir kez başlatılır
        # LibreOffice ihtiyaç anında önerisi (oturum başına en çok bir kez otomatik sorulur).
        self._libreoffice_soruldu = False
        self._lo_isci: Optional[TaskWorker] = None
        self._lo_pencere = None
        # SIRA3I I2 (kullanıcı isteği 03.11): pencerenin en sağ üstündeki "Geri Al" düğmesi
        # KALDIRILDI. Tek "Geri Al" vardır ve son değişikliğin ETKİ BÖLGESİNDE görünür:
        # ağaç kartı başlığı (`tree_undo_btn`, aşağıda) ya da çekmece başlığı
        # (`UnmatchedDrawer.undo_btn`). Bölge `_undo_dugmeleri` içinde belirlenir.

        # ---- özet kartları
        kpis = QHBoxLayout()
        kpis.setSpacing(16)
        self.kpi_annex = KpiCard("Dilekçedeki ekler", "dilekçede tespit edildi", style.KPI_COLORS[0])
        self.kpi_matched = KpiCard("Eşleşen belgeler", "bir eke bağlandı", style.KPI_COLORS[1])
        self.kpi_unmatched = KpiCard("Açıkta kalan belgeler", "dilekçede adı geçmiyor", style.KPI_COLORS[2])
        if features.yerel_ceviri_etkin():
            self.kpi_translate = KpiCard("Çevrilecek belgeler", "Türkçeye çevrilecek", style.KPI_COLORS[3])
        else:   # yerel çeviri askıda: yabancı belgeler görünür kalır, orijinal haliyle eklenir
            self.kpi_translate = KpiCard("Yabancı dilde belgeler", "orijinal haliyle eklenecek", style.KPI_COLORS[3])
        for k in (self.kpi_annex, self.kpi_matched, self.kpi_unmatched, self.kpi_translate):
            kpis.addWidget(k, 1)

        # ---- orta: eşleştirme + çekmece
        center = QSplitter(Qt.Orientation.Vertical)
        center.setChildrenCollapsible(False)
        tree_card, tl = _card("Ek Eşleştirme",
                              "Belgeleri sürükleyerek aynı ek içinde sıralayabilir veya başka bir eke "
                              "taşıyabilirsiniz. Güven — " + style.CONFIDENCE_HELP + ".")
        # Başlık satırı: başlık + (alçak pencerede) kısa açıklama ve (i) + seçim sayacı + Geri Al.
        baslik = tl.takeAt(0).widget()
        self.tree_ipucu = tl.itemAt(0).widget()
        self.tree_kisa_ipucu = QWidget()
        kl = QHBoxLayout(self.tree_kisa_ipucu)
        kl.setContentsMargins(4, 0, 0, 0)
        kl.setSpacing(6)
        kisa_metin = QLabel("Sürükleyerek sıralayın ya da taşıyın")
        kisa_metin.setObjectName("muted")
        kl.addWidget(kisa_metin)
        kl.addWidget(InfoIcon("Ek Eşleştirme", self.tree_ipucu.text()))
        self.tree_kisa_ipucu.setVisible(False)
        # KUSUR-17 (D14): yalnız ağaç kartının yatay dolgusu 16 → 12 (8 px kazanç); diğer kartlar değişmez.
        tl.setContentsMargins(8, 14, 8, 12)
        self.tree_card = tree_card
        # SIRA3H H1 (kullanıcı bulgusu 02.11): "Geri Al" düğmesi yalnız pencerenin en sağ üstünde
        # durduğu için kullanıcı fark etmiyordu. Düğme + son işlem etiketi, İŞLEMİN YAPILDIĞI YERİN
        # (ağacın) hemen üstünde, ağaç kartının başlık satırında da gösterilir.
        undo_row = QHBoxLayout()
        undo_row.setSpacing(6)
        baslik.setMinimumHeight(30)     # "Geri Al" belirince satır büyüyüp tablo oynamasın (sürükleme sırasında)
        undo_row.addWidget(baslik)
        undo_row.addWidget(self.tree_kisa_ipucu)
        undo_row.addStretch(1)
        self.tree_undo_hint = QLabel()
        self.tree_undo_hint.setObjectName("muted")
        self.tree_undo_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.tree_undo_hint.setVisible(False)
        undo_row.addWidget(self.tree_undo_hint, 8)
        # SIRA3I I4 (kullanıcı isteği 03.11.2026): seçili BELGE sayısı ağaç kartı başlığında görünür.
        # Tek doğruluk kaynağı seçim modelidir; kutu tıklamaları da seçimi değiştirdiği için sayaç
        # `MatchTree.secimDegisti` sinyaliyle tazelenir.
        self.tree_secim_label = QLabel()
        self.tree_secim_label.setObjectName("muted")
        self.tree_secim_label.setVisible(False)
        undo_row.addWidget(self.tree_secim_label)
        self.tree_undo_btn = QPushButton("↶ Geri Al")
        self.tree_undo_btn.setObjectName("soft")
        self.tree_undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tree_undo_btn.setToolTip(_plat_sistem.kisayol("Son değiştirmeyi geri alır (Ctrl+Z)"))
        self.tree_undo_btn.setVisible(False)
        self.tree_undo_btn.clicked.connect(self.undo_replace)
        undo_row.addWidget(self.tree_undo_btn)
        tl.insertLayout(0, undo_row)
        self.tree = MatchTree(self.ctl, session=self.session)
        self.empty = QLabel("Dilekçeyi ve ek belgeler klasörünü seçip “Analiz Et”e basın.\n"
                            "Eşleştirme sonuçları burada listelenecek.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("muted")
        self.stack = QStackedWidget()
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.tree)
        tl.addWidget(self.stack, 1)
        self.drawer = UnmatchedDrawer(self.ctl)
        # KUSUR-21 (F4): dar pencerede ağaç ve çekmece ASGARİ yüksekliklerine kadar korunur;
        # varsayılan bölüşüm ≈ 65:35 (ağaç üstte, çekmece altta). 1920×1080 düzeni bozulmaz.
        self.tree.setMinimumHeight(AGAC_EN_AZ)
        self.drawer.setMinimumHeight(self.drawer.en_az_yukseklik())
        center.addWidget(tree_card)
        center.addWidget(self.drawer)
        center.setStretchFactor(0, 2)
        center.setStretchFactor(1, 1)
        center.setSizes([500, 270])
        self.center = center

        # ---- sağ: önizleme + çıktı
        right = QWidget()
        right.setObjectName("panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(16)
        self._sag_sutun = rl
        prev_card, pl = _card("Önizleme")
        self._onizleme_yerlesimi = pl
        # Başlık satırı: orta boy pencerede sayfa açıklaması da buraya alınır (önizlemeye bir satır kazandırır).
        self._onizleme_basligi = QHBoxLayout()
        self._onizleme_basligi.setSpacing(12)
        self._onizleme_basligi.addWidget(pl.takeAt(0).widget())
        pl.insertLayout(0, self._onizleme_basligi)
        self.preview = PreviewPanel(self.ctl)
        pl.addWidget(self.preview, 1)
        self.export_panel = ExportPanel()
        # KARAR Y6 (Y6b): sağ panel dikey kaydırma alanına alınır — 1280×720'de içerik kırpılmaz,
        # gerekirse dikey kaydırılır. Yatay kaydırma kapalı (panel genişliğe uyar).
        self.export_scroll = _CiktiAlani()
        self.export_scroll.setObjectName("export_scroll")
        self.export_scroll.setWidgetResizable(True)
        self.export_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.export_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.export_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.export_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.export_scroll.setWidget(self.export_panel)
        rl.addWidget(prev_card, 1)
        rl.addWidget(self.export_scroll)
        # KUSUR-6a (D4): oluştur düğmesi kaydırma alanının dışında, sabit alt şeritte (1280×720'de görünür).
        rl.addWidget(self.export_panel.footer)
        right.setMinimumWidth(360)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        # D3: 1280×720 mantıksal alanda (örn. %150 ölçekli 1080p, ~693 px) eşleştirme ağacı + çekmece
        # asgari yükseklikleriyle (≈503 px) sığmıyor, her şey sıkışıp kırpılıyordu. Sol sütun dikey kaydırma
        # alanındadır: sığıyorsa görünüm eskisiyle aynı, sığmıyorsa ağaç/çekmece asgari yüksekliklerinde kalır
        # ve sütun kaydırılır. Sağ sütun (önizleme + çıktı + "Ek Dosyalarını Oluştur") kaydırma dışında kalır,
        # böylece ana işlem düğmesi hep görünür. Yatay kaydırma yok.
        self.calisma_kaydirma = QScrollArea()
        self.calisma_kaydirma.setObjectName("calismaKaydirma")
        self.calisma_kaydirma.setWidgetResizable(True)
        self.calisma_kaydirma.setFrameShape(QFrame.Shape.NoFrame)
        self.calisma_kaydirma.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.calisma_kaydirma.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.calisma_kaydirma.setWidget(center)
        self.splitter.addWidget(self.calisma_kaydirma)
        self.splitter.addWidget(right)
        self.calisma_kaydirma.verticalScrollBar().rangeChanged.connect(self._calisma_kenar_boslugu)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([840, 360])

        # Gri zemin üzerinde yüzen, köşeleri yuvarlak beyaz çalışma yüzeyi (kenar menü zeminde kalır).
        main = QFrame()
        main.setObjectName("surface")
        ml = QVBoxLayout(main)
        # KUSUR-17 (D14): yatay kenar 26 → 22 → 16 (tasarım yenilemesi sonrası 1280×720 sütun asgarileri için).
        ml.setContentsMargins(14, 18, 14, 16)
        self._yuzey_kenar = ml
        self._alcak: Optional[bool] = None
        self._orta = False
        ml.setSpacing(16)
        ml.addLayout(top)
        ml.addLayout(kpis)
        # Bilgi şeridi (dilekçe analizinden sonra, bilgi amaçlı notlar varsa): soru sormaz, işi durdurmaz.
        self.bilgi_seridi = BilgiSeridi()
        self.bilgi_seridi.kapatildi.connect(self._bilgi_seridi_kapatildi)
        ml.addWidget(self.bilgi_seridi)
        ml.addWidget(self.splitter, 1)

        root = QWidget()
        root.setObjectName("main")
        rlay = QHBoxLayout(root)
        rlay.setContentsMargins(0, 0, 6, 12)
        rlay.setSpacing(0)
        rlay.addWidget(self.left)
        rlay.addWidget(main, 1)
        # Çerçevesiz pencere: sistemin siyah başlık çubuğu yerine uygulamanın kendi rengiyle çubuk.
        # Mac'te yerel çerçeve kalır (kapat/küçült/büyüt düğmeleri ve pencere davranışları sistemindir).
        if not plat.mac_mu():
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        shell = QWidget()
        shell.setObjectName("main")
        shell_lay = QVBoxLayout(shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)
        self.title_bar = _TitleBar(self)
        shell_lay.addWidget(self.title_bar)
        if plat.mac_mu():
            self.title_bar.hide()
        shell_lay.addWidget(root, 1)
        self.setCentralWidget(shell)
        self.setMouseTracking(True)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().hide()

        # Kısa bildirim ("Yapay zekâ hazır"): bilgi şeridinin ikinci örneği; yerleşimi oynatmasın diye yüzer.
        self.yz_bildirim = BilgiSeridi(self)
        self.yz_bildirim.eylem.connect(self._yeniden_analiz)
        self.yz_bildirim.kapat_btn.setToolTip("Bildirimi kapat")

        # ---- bağlantılar
        self.left.petition_card.picked.connect(self.set_petition)
        self.left.folder_card.picked.connect(self.set_client_folder)
        self.left.analyzeClicked.connect(self.start_analysis)
        self.left.cancelClicked.connect(self.cancel_task)
        self.left.llm_check.toggled.connect(lambda v: setattr(self.ctl, "use_llm", v))
        self.left.oncekiSonChanged.connect(self._onceki_son_degisti)
        self.tree.matchSelected.connect(self.preview.show_match)
        # SIRA3H H6 (3.B(f)): çoklu BELGE seçiminde önizleme seçilenleri bilir; "Büyüt" bu
        # belgeler arasında gezinir (tek seçimde `matchSelected` yolu AYNEN korunur).
        self.tree.matchesSelected.connect(self.preview.show_matches)
        # SIRA3I I4: ağaç kartı başlığındaki "N belge seçili" sayacı (seçim/kutu değişiminde).
        self.tree.secimDegisti.connect(self._agac_secim_sayaci_guncelle)
        self.tree.edited.connect(self._on_edited)
        self.tree.replaceRequested.connect(self.open_replace_dialog)
        # D1/KUSUR-1: oturum yazma çağrısı reddedilirse (aşama düştü) çökme yok — durum çubuğu.
        self.tree.problemRaised.connect(self.top_status.setText)
        self._undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self._undo_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._undo_shortcut.activated.connect(self.undo_replace)
        self.drawer.includeRequested.connect(self.include_unmatched)
        self.drawer.previewRequested.connect(self.preview.show_unmatched)
        self.drawer.undoRequested.connect(self.undo_replace)   # SIRA3H H1: çekmece başlığındaki düğme
        # SIRA3H H4 (3.B(d)): ağaçtan çekmeceye sürükleme → eşleşmeyi kaldır (ters yön)
        self.drawer.removeRequested.connect(self.remove_matches)
        self.export_panel.exportClicked.connect(self.start_export)
        self.export_panel.outputDirChanged.connect(self.set_output_dir)
        self.export_panel.translateToggled.connect(self._on_translate_all)
        self.export_panel.petitionToggled.connect(self._on_petition_toggled)
        self.export_panel.libreofficeKurIstegi.connect(lambda: self._libreoffice_oner(zorla=True))
        self.left.indirmeYenidenDene.connect(self._yz_yeniden_dene)
        self.left.hakkindaIstendi.connect(self.hakkinda_ac)
        for r in self.export_panel.radios.values():
            r.toggled.connect(lambda _=None: self._sync_mode())

        # Günlük: logs/ekle.log'a yazılır; işlem sürerken ilerleme penceresindeki "Ayrıntılar"a akar.
        self._bridge = _Bridge(self)
        self._bridge.line.connect(self._on_log_line)
        self._bridge.pct.connect(self._on_pct)
        handler = logging_setup.attach_callback(self._bridge.line.emit)
        self._log_handler = handler
        self.destroyed.connect(handler.sok)
        self.ctl.percent_cb = self._bridge.pct.emit

        self.poller: Optional[OllamaPoller] = None
        if poll_ollama:
            self.poller = OllamaPoller(10.0, self)
            self.poller.state.connect(self.left.set_ollama)
            self.poller.state.connect(self._yz_sunucu_yoklandi)
            self.poller.start()
        self._analiz_yzsiz_aday = False
        self._secenek_istenen = 0
        self._tasma_sayaci = QTimer(self)
        self._tasma_sayaci.setSingleShot(True)
        self._tasma_sayaci.setInterval(0)
        self._tasma_sayaci.timeout.connect(self._ekrana_sigdir)
        self.bilgi_seridi.boyutDegisti.connect(self._tasma_sayaci.start)
        # Panelde sonradan bir not açılıp kapanınca (hızlı mod, LibreOffice önerisi) alan yeniden hesaplanır.
        self._cikti_sayaci = QTimer(self)
        self._cikti_sayaci.setSingleShot(True)
        self._cikti_sayaci.setInterval(0)
        self._cikti_sayaci.timeout.connect(self._cikti_alani_ayarla)
        self.export_panel.installEventFilter(self)
        self._update_kpis()
        self._yogunluk_ayarla()

    # ------------------------------------------------------------- alçak pencere
    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._yogunluk_ayarla()
        if hasattr(self, "yz_bildirim"):
            self._bildirimi_yerlestir()

    def eventFilter(self, nesne, olay) -> bool:  # noqa: N802
        # getattr: pencere yok edilirken alanlar Qt nesnesinden önce silinebilir (bkz. rehber.py eventFilter).
        sayac = getattr(self, "_cikti_sayaci", None)
        if sayac is not None and olay.type() == QEvent.Type.LayoutRequest and nesne is getattr(self, "export_panel", None):
            sayac.start()
        return super().eventFilter(nesne, olay)

    def _yogunluk_ayarla(self) -> None:
        """Alçak pencerede (< ``ALCAK_PENCERE``) yer tabloya ve çıktı seçeneklerine verilir."""
        if not hasattr(self, "_alcak"):      # kurulum sürerken gelen boyut olayı
            return
        alcak = self.height() < ALCAK_PENCERE
        if alcak != self._alcak:
            self._alcak = alcak
            for k in (self.kpi_annex, self.kpi_matched, self.kpi_unmatched, self.kpi_translate):
                k.set_yogun(alcak)
            self.tree_ipucu.setVisible(not alcak)
            self.tree_kisa_ipucu.setVisible(alcak)
            m = self._yuzey_kenar.contentsMargins()
            self._yuzey_kenar.setContentsMargins(m.left(), 10 if alcak else 18, m.right(), 10 if alcak else 16)
            self._yuzey_kenar.setSpacing(8 if alcak else 16)
        self.bilgi_seridi.kucuk_ayarla(self.height() < TEK_SATIR_NOT)
        orta = self.height() < ORTA_UST
        if orta != self._orta:
            self._orta = orta
            self.preview.aciklamayi_tasi(self._onizleme_basligi if orta else None)
            self.export_panel.sikisik_ayarla(orta)
        dar = alcak or orta            # sağ sütunda dar boşluk
        self._sag_sutun.setSpacing(8 if dar else 16)
        self._onizleme_yerlesimi.setContentsMargins(16, 8 if dar else 14, 16, 8 if dar else 12)
        self._cikti_alani_ayarla()

    def _serit_boyu(self) -> int:
        """Açık bilgi şeridinin tablo ve önizlemeden aldığı yükseklik (kapalıysa 0)."""
        s = self.bilgi_seridi
        return 0 if s.isHidden() else s.sizeHint().height() + self._yuzey_kenar.spacing()

    def _cikti_alani_ayarla(self) -> None:
        """"Ek dosyaları" seçeneklerinin hepsi kaydırmadan görünsün; önizlemeye de yer kalsın. Yüksek pencerede alan
        "Dilekçeyi PDF'in başına ekle" satırından kısa olmaz, yer varsa bütün ayarlar görünür."""
        panel = self.export_panel
        panel.ensurePolished()
        if panel.layout() is not None:
            panel.layout().activate()

        def alt(w: QWidget) -> int:
            return w.mapTo(panel, w.rect().bottomLeft()).y() + 7

        oran = int(self.height() * 0.30) + max(0, self.height() - TAM_EKRAN) // 2
        secenek_alt = max(alt(r.parentWidget()) for r in panel.radios.values())     # çerçeveli seçenek satırları
        en_az = oneri = 0
        if self._orta:                 # fazlası önizlemenin
            en_az = tavan = max(0, secenek_alt)
        else:
            # Bilgi şeridi açıkken aldığı yükseklik önizlemeden değil, önce bu ayarlardan düşülür.
            tavan = max(secenek_alt, max(alt(panel.petition_check), oran) - self._serit_boyu())
            icerik = panel.heightForWidth(panel.width()) if panel.hasHeightForWidth() else panel.sizeHint().height()
            oneri = min(icerik, tavan)
        self._secenek_istenen = en_az
        simdi = self.export_scroll.minimumHeight()
        if not self._alcak or en_az == 0 or simdi == 0 or simdi > en_az:
            self.export_scroll.setMinimumHeight(en_az)
        self.export_scroll.setMaximumHeight(tavan)
        self.export_scroll.boy_oner(oneri)
        if self._alcak:
            self._tasma_sayaci.start()      # yerleşim oturunca (ör. bilgi şeridi açıldı) ekrana sığma denetlenir

    def _ekrana_sigdir(self) -> None:
        """%150 ölçekli 1080p ekranda (693 px) bilgi şeridi açıkken pencerenin asgari yüksekliği ekranı aşıyordu:
        taşan kadar "Ek dosyaları" seçenek alanından düşülür (seçenekler kaydırılır); yer açılınca geri verilir."""
        if not self._alcak or self.screen() is None:
            return
        ekran = self.screen().availableGeometry().height()
        simdi = self.export_scroll.minimumHeight()
        # Asgari boy ipuçları iç içe yerleşimlerde önbellekte bekler; eskisiyle hesaplanırsa seçenek alanı gidip gelir.
        for w in (self.bilgi_seridi, self.export_scroll):
            while w is not None and w is not self:
                w.updateGeometry()
                w = w.parentWidget()
        tasan = self.centralWidget().minimumSizeHint().height() - min(self.height(), ekran)
        yeni = max(min(SECENEK_EN_AZ, self._secenek_istenen), min(self._secenek_istenen, simdi - tasan))
        if yeni != simdi:
            self.export_scroll.setMinimumHeight(yeni)
            self._tasma_sayaci.start()      # yeni asgari boy yerleşime işlenince bir kez daha bakılır
        if self.height() > ekran and not self.isMaximized():
            self.layout().activate()        # pencerenin eski asgari boyu küçülmeye engel olmasın
            self.resize(self.width(), ekran)

    # ------------------------------------------------------------- girişler
    def set_petition(self, path: Path) -> None:
        petition_acikti = self.export_panel.petition_check.isChecked()
        if self.ctl.petition is not None and Path(path) != Path(self.ctl.petition):
            self.ctl.devam_cevabi = None   # P1: "ekler EK-k'dan başlıyor" sorusu dilekçe başınadır (ayarın kendisi davada kalır)
        if self.ctl.petition is not None and Path(path) != Path(self.ctl.petition):
            self.drawer.set_bayat(True)
        self.ctl.petition = Path(path)
        self.left.petition_card.set_path(self.ctl.petition)
        if self.ctl.output_dir is None or getattr(self, "_auto_out", True):
            self.ctl.output_dir = self.ctl.default_output_dir()
            self._auto_out = True
            self.export_panel.set_output_dir(self.ctl.output_dir)
        self._update_enabled()
        if petition_acikti:                     # seçenek açıkken yeni dilekçe seçildi: Word/LibreOffice gerekiyorsa sor
            self._libreoffice_oner()

    def _onceki_son_degisti(self, deger: int) -> None:
        """P1/S25: sol paneldeki "Önceki dilekçenin son ek no" değişti. Eşleştirmeden önce dilekçe hemen yeniden
        değerlendirilir; sonrasında ekler değişebileceğinden kullanıcıya yeniden analiz gerektiği söylenir."""
        if self._busy:
            self.left.onceki_son_ayarla(self.ctl.onceki_son_ek_no)
            return
        try:
            sonuc = self.session.set_onceki_son_ek_no(deger)
        except Exception as exc:  # noqa: BLE001 — ayar akışı bozmamalı
            log.warning("Önceki son ek no ayarı uygulanamadı: %s", exc)
            self.left.onceki_son_ayarla(self.ctl.onceki_son_ek_no)
            return
        if not sonuc["degisti"]:
            return
        if sonuc["analiz_gerekli"]:
            self.top_status.setText("Önceki dilekçenin son ek numarası değişti: yeni ayarın uygulanması için "
                                    "“Analiz Et”e yeniden basın (mevcut eşleştirme değişmedi).")
        elif sonuc["yeniden_analiz"]:
            self._bilgi_seridi_guncelle()
            self.top_status.setText("Önceki dilekçenin son ek numarası değişti: dilekçe yeniden değerlendirildi.")

    def set_client_folder(self, path: Path) -> None:
        eski = self.ctl.client_folder
        if eski is not None and Path(path) != Path(eski) and (self.ctl.onceki_son_ek_no or self.ctl.devam_cevabi):
            # Farklı klasör = farklı dava: bir önceki davanın "önceki dilekçenin son ek no" ayarı taşınmaz
            self.ctl.onceki_son_ek_no, self.ctl.devam_cevabi = 0, None
            self.left.onceki_son_ayarla(0)
        if eski is not None and Path(path) != Path(eski):
            self.drawer.set_bayat(True)
        self.ctl.client_folder = Path(path)
        self.left.folder_card.set_path(self.ctl.client_folder)
        self._update_enabled()

    def set_output_dir(self, path: Path) -> None:
        self._auto_out = False
        self.ctl.output_dir = Path(path)
        self.export_panel.set_output_dir(self.ctl.output_dir)

    def _on_translate_all(self, value: bool) -> None:
        self.session.set_translate_all(value)
        if self.ctl.ready:
            self.tree.refresh()
        self._update_kpis()

    def _on_petition_toggled(self, value: bool) -> None:
        self.ctl.petition_ekle = bool(value)      # S27: oturuma kaydedilmez, varsayılan kapalı
        if value:
            self._libreoffice_oner()

    def _sync_mode(self) -> None:
        self.ctl.export_mode = self.export_panel.mode()

    def _update_enabled(self) -> None:
        busy = self._busy
        self.left.analyze_btn.setEnabled(self.ctl.can_analyze() and not busy)
        self.left.cancel_btn.setEnabled(busy)
        self.left.petition_card.setEnabled(not busy)
        self.left.folder_card.setEnabled(not busy)
        self.left.llm_check.setEnabled(not busy)
        self.export_panel.btn.setEnabled(self.ctl.ready and not busy)
        for r in self.export_panel.radios.values():
            r.setEnabled(not busy)
        self.export_panel.translate_check.setEnabled(not busy and features.yerel_ceviri_etkin())
        uygun, neden = self.ctl.dilekce_pdf_secenegi() if self.ctl.petition is not None else (False, "")
        self.export_panel.set_petition_option(uygun, neden, busy)
        self.export_panel.set_libreoffice_kur_gorunur(self._libreoffice_kurulabilir(uygun) and not busy)
        self.tree.setEnabled(not busy)
        self.drawer.set_enabled_actions(not busy)
        self.open_case_btn.setEnabled(not busy)
        if self.ctl.can_analyze() and not self.ctl.ready and not busy:
            self.top_status.setText("Hazır — “Analiz Et”e basabilirsiniz.")

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_enabled()
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            QApplication.restoreOverrideCursor()

    def _update_kpis(self) -> None:
        if not self.ctl.ready:
            for k in (self.kpi_annex, self.kpi_matched, self.kpi_unmatched, self.kpi_translate):
                k.set("—")
            return
        active = [m for m in self.ctl.matching.matches if m.status != MatchStatus.USER_REJECTED]
        empty = sum(1 for g in self.ctl.annex_groups() if not g.active_matches)
        self.kpi_annex.set(len(self.ctl.analysis.annexes),
                           f"{empty} ek için belge bulunamadı" if empty else "hepsine belge bulundu")
        self.kpi_matched.set(len(active), "bir eke bağlandı")
        self.kpi_unmatched.set(len(self.ctl.matching.unmatched_documents), "dilekçede adı geçmiyor")
        if features.yerel_ceviri_etkin():
            self.kpi_translate.set(sum(1 for m in active if m.translate), "Türkçeye çevrilecek")
        else:
            orijinal, hazir = len(self.ctl.foreign_without_translation()), len(self.ctl.foreign_with_translation())
            if orijinal or not hazir:
                self.kpi_translate.set(orijinal, "orijinal haliyle eklenecek")
            else:
                self.kpi_translate.set(hazir, "Türkçe çevirisi hazır")
        n, pages, minutes, measured = self.ctl.translation_estimate_ex()
        if features.yerel_ceviri_etkin():
            self.export_panel.set_translation_info(n, pages, minutes, len(self.ctl.foreign_matches()),
                                                   len(self.ctl.untranslated_foreign()), measured)
        else:       # yerel çeviri askıda: yalnız çevirisi OLMAYANlar "orijinal haliyle", hazır olanlar ayrı bilgi
            self.export_panel.set_translation_info(
                n, pages, minutes, len(self.ctl.foreign_without_translation()),
                len(self.ctl.untranslated_foreign()), measured,
                n_ready=len(self.ctl.foreign_with_translation()))

    # ------------------------------------------------------------- hatalar
    def show_error(self, msg: str) -> None:
        log.error(msg)
        if self._error_handler:
            self._error_handler(msg)
        elif self._prog is None:
            QMessageBox.critical(self, "Hata", f"İşlem sırasında bir hata oluştu:\n\n{msg}")

    # ------------------------------------------------------------- ilerleme
    def _open_progress(self, title: str, steps) -> None:
        if self._prog is not None:
            self._prog.close()
        self._prog = ProgressDialog(title, list(steps), self)
        self._prog.cancelRequested.connect(self.cancel_task)
        self._prog.finished.connect(self._progress_closed)
        self._prog.show()

    def _progress_closed(self, *_):
        self._prog = None
        if self._rehber_b_bekliyor:
            QTimer.singleShot(0, self._rehber_b_dene)

    def _close_progress(self, ok: bool, message: str, auto_close: bool) -> None:
        dlg = self._prog
        if dlg is None:
            return
        dlg.finish(ok, message)
        if auto_close:
            QTimer.singleShot(900, dlg.accept)

    def _on_log_line(self, line: str) -> None:
        if self._prog is not None:
            self._prog.append_log(line)

    def _on_pct(self, step: str, frac: float, detail: str) -> None:
        if self._prog is not None:
            self._prog.set_fraction(step, frac, detail)

    # ------------------------------------------------------------- worker
    def _run(self, fn, on_ok, on_cancel_msg: str = "İşlem iptal edildi", on_cancel=None) -> None:
        self._cancel.reset()
        w = TaskWorker(fn, self._cancel, self)
        self._worker = w
        w.progress.connect(self._on_progress)
        w.translate_progress.connect(self._on_translate_progress)
        w.succeeded.connect(lambda r: self._finish(on_ok, r))
        w.failed.connect(self._on_failed)
        w.cancelled.connect(lambda: self._on_cancelled(on_cancel_msg, on_cancel))
        self._cur_step = None
        self._task_t0 = time.perf_counter()
        self.set_busy(True)
        w.start()

    def _close_step(self, outcome: str = "tamamlandı") -> None:
        now = time.perf_counter()
        if self._cur_step:
            log.info("■ %s %s — %.1f sn", STEP_LABELS.get(self._cur_step, self._cur_step), outcome,
                     now - self._step_t0)
        self._cur_step = None

    def _end_task(self, outcome: str) -> None:
        self._close_step(outcome)
        log.info("Toplam süre: %.1f sn (%s)", time.perf_counter() - self._task_t0, outcome)

    def _finish(self, on_ok, result) -> None:
        self._end_task("tamamlandı")
        self.set_busy(False)
        try:
            on_ok(result)
        except Exception as e:  # noqa: BLE001
            log.exception("Sonuç işlenemedi")
            self._close_progress(False, f"Hata: {e}", auto_close=False)
            self.show_error(f"{type(e).__name__}: {e}")

    def _on_failed(self, msg: str) -> None:
        self._end_task("hata")
        self.set_busy(False)
        self._close_progress(False, f"Bir hata oluştu: {msg}", auto_close=False)
        self.top_status.setText("İşlem bir hata nedeniyle durdu.")
        self.show_error(msg)

    def _on_cancelled(self, msg: str, on_cancel=None) -> None:
        self._end_task("iptal")
        self.set_busy(False)
        log.info(msg)
        self._close_progress(False, msg, auto_close=False)
        self.top_status.setText(msg)
        if on_cancel is not None:  # yarım kalan durumu arayüze yansıt (bkz. kayıtlı dava açma)
            try:
                on_cancel()
            except Exception as e:  # noqa: BLE001 — iptal sonrası temizlik akışı durdurmasın
                log.exception("İptal sonrası arayüz yenilenemedi")
                self.show_error(f"{type(e).__name__}: {e}")

    def _on_progress(self, step: str, msg: str) -> None:
        self._last_step = step
        if step != self._cur_step:
            self._close_step()
            self._cur_step, self._step_t0 = step, time.perf_counter()
            log.info("▶ %s", STEP_LABELS.get(step, step))
        if self._prog is not None:
            self._prog.activate(step)
        log.info("   %s", msg)
        self.top_status.setText(msg)

    def _on_translate_progress(self, i: int, n: int, msg: str) -> None:
        log.info("   [%d/%d] %s", i, n, msg)

    def cancel_task(self) -> None:
        self._cancel.cancel()
        log.info("İptal istendi; geçerli adım bitince durdurulacak…")

    # ---------------------------------------------------------------- analiz
    def _ask_raw(self, kind: str, ctx: dict):
        if self._answer is not None:
            return self._answer(kind, ctx)
        return default_answer_dialog(kind, ctx, self._prog or self)

    def _ask(self, kind: str, ctx: dict) -> bool:
        return bool(self._ask_raw(kind, ctx))

    def start_analysis(self) -> None:
        if not self.ctl.can_analyze() or self._busy:
            return
        self._refine_nesil += 1   # önceki analizin bekleyen arka plan sonucu atılır
        self.stack.setCurrentIndex(0)
        self.preview.show_match(None)
        self._bilgi_kapali_imza = None
        self.bilgi_seridi.gizle()   # yeni analiz: önceki dilekçenin notları kalmasın
        self.yz_bildirim.gizle()
        self._analiz_baslarken()
        self._open_progress("Analiz yapılıyor", ANALYSIS_STEPS)
        self._run(lambda prog, cancel: self.session.analyze(prog, cancel), self._after_petition)

    def _after_petition(self, _analysis) -> None:
        if self._prog is not None:
            self._prog.complete("analyze")
            self._prog.activate("decide")
        apply_fix = add_table = False
        q = self.ctl.foreign_question()
        if q is not None:
            self.session.apply_foreign_answer(self._ask_raw(Q_FOREIGN, q))
        q = self.ctl.delil_ek_question()
        if q is not None:    # "Delil N" + "Ek N" birlikte: iki ayrı dizi mi, tek dizi mi? (BİR KEZ sorulur)
            self.session.apply_delil_ek_answer(self._ask_raw(Q_DELIL_EK, q))
        q = self.ctl.devam_question()
        if q is not None:    # P1/S25: ekler EK-k'dan başlıyor; önceki dilekçenin devamı mı? (BİR KEZ sorulur)
            self.session.apply_devam_answer(self._ask_raw(Q_DEVAM, q))
            self.left.onceki_son_ayarla(self.ctl.onceki_son_ek_no)
        q = self.ctl.candidate_question()
        if q is not None:
            self.session.apply_candidate_answer(self._ask_raw(Q_CANDIDATE, q))
        q = self.ctl.suggestion_question()
        if q is not None and self._ask(Q_SUGGEST, q):
            self.session.accept_suggestions()
        self._bilgi_seridi_guncelle()   # dilekçe analizi bitti: bilgi notları (varsa) hemen görünür
        q = self.ctl.numbering_question()
        if q is not None:
            apply_fix = self._ask(Q_NUMBERING, q)
        q = self.ctl.table_question()
        if q is not None:
            add_table = self._ask(Q_TABLE, q)

        def job(prog, cancel):
            self.session.apply_decisions(apply_fix, add_table, prog, cancel)
            return self.session.index_and_match(prog, cancel)

        self._run(job, self._after_analysis)

    def _after_analysis(self, _matching) -> None:
        self._undo_dugmeleri(False)
        self.drawer.set_bayat(False)
        self.refresh_all()
        n = len(self.ctl.matching.matches)
        u = len(self.ctl.matching.unmatched_documents)
        msg = f"Analiz tamamlandı: {n} belge eşleşti, {u} belge açıkta kaldı."
        if getattr(self.ctl, "yz_bilgisi", ""):
            msg += " " + self.ctl.yz_bilgisi    # Y1: yapay zekâ ön işaretlemesi atlandıysa kısa bilgi
        self.top_status.setText(msg)
        self._close_progress(True, msg, auto_close=True)
        self._auto_save()
        self._start_refine(msg)
        self._analiz_bitince_rehber()

    # --------------------------------------------- arka plan yapay zekâ (boş ekleri doldurma)
    def _start_refine(self, base_msg: str) -> None:
        """Kural sonucunda boş kalan ekler varsa yapay zekâyı ARKA PLANDA çalıştırır; sonuç hemen kullanılabilir."""
        self._refine_nesil += 1
        snap = self.ctl.refine_snapshot()
        if snap is None:
            return
        nesil = self._refine_nesil
        w = TaskWorker(lambda _prog, _cancel: self.ctl.run_refine(snap), CancelToken(), self)
        w.succeeded.connect(lambda fills, g=nesil: self._refine_done(g, fills))
        w.failed.connect(lambda msg: log.warning("Arka plan yapay zekâ araması başarısız: %s", msg))
        self._refine_worker = w
        self._refine_base = base_msg
        self.top_status.setText(f"{base_msg} Boş kalan ekler için yapay zekâ arka planda aranıyor…")
        w.start()

    def _refine_done(self, nesil: int, fills) -> None:
        """Arka plan önerilerini uygular. Kullanıcı bu arada başka bir işe geçtiyse atılır; kullanıcı elle doldurduğu ek
        korunur (`CaseSession.assign_suggested`). Her öneri ayrı geri alma adımıdır."""
        base = self._refine_base
        if nesil != self._refine_nesil or self._busy:
            return
        eklenen: list[int] = []
        for f in fills or []:
            ilk = f.annex_number not in eklenen
            try:
                m = self.session.assign_suggested(f, ek_bos_olmali=ilk)
            except Exception:  # noqa: BLE001 — öneri uygulanamazsa akış bozulmasın
                log.exception("Yapay zekâ önerisi uygulanamadı (EK-%s)", f.annex_number)
                continue
            if m is not None and f.annex_number not in eklenen:
                eklenen.append(f.annex_number)
        if not eklenen:
            self.top_status.setText(base or "Hazır.")
            return
        self.refresh_all()
        self._auto_save()
        liste = ", ".join(f"EK-{n}" for n in eklenen)
        self.top_status.setText(f"{base} Yapay zekâ {liste} için belge buldu (“Kontrol edin”); Geri Al ile kaldırabilirsiniz.")

    def _auto_save(self) -> None:
        """U6a: oturumu sessizce kaydeder. Hata kullanıcıya gösterilmez, akış bozulmaz."""
        try:
            self.session.save()
        except Exception as exc:  # noqa: BLE001 — otomatik kayıt akışı durdurmamalı
            log.warning("Oturum otomatik kaydedilemedi: %s", exc)

    def run_analysis_sync(self) -> None:
        """Test/ekran görüntüsü için: akışı arka plan iş parçacığı olmadan çalıştırır."""
        self._bilgi_kapali_imza = None   # start_analysis ile aynı: yeni analizde önceki kapatma unutulur
        self._analiz_baslarken()
        self.session.run_analysis(lambda k, c: self._ask_raw(k, c))
        self._after_analysis(None)

    # ------------------------------------------------------------- açılış akışı: rehber + yapay zekâ bileşenleri
    def acilis_akisi(self) -> None:
        """Açılışta (pencere yerleştikten sonra): rehber HEMEN başlar; yapay zekâ bileşenleri arka planda denetlenir.

        Eksik bileşen varsa: onay verilmişse (``yz_indirme_onaylandi``) sessizce indirilir. Verilmemişse rehberin
        karşılama balonu boyutu söyler ve balon geçilince (Başlayalım/Atla) indirme başlar; karşılama
        gösterilmiyorsa yalnız sol karttaki "İndir" düğmesi çıkar. Ağ/süreç çağrıları arka plandadır."""
        self._acilis_rehberini_baslat()
        self._yz_denetle()

    def _yz_denetle(self) -> None:
        """Ollama sunucusunu ve eksik modelleri arka planda denetler (zaten sürüyorsa bir şey yapmaz)."""
        if self._acilis_isci is not None and self._acilis_isci.isRunning():
            return
        isci = AcilisDenetimWorker(self)
        isci.sonuc.connect(self._acilis_denetimi_bitti)
        self._acilis_isci = isci
        isci.start()

    def _mac_ollama_soru(self) -> str:
        """Mac'te Ollama yok: "İndir ve kur" → "kur"; "İndirme sayfasını aç" → "sayfa"; vazgeçilirse "".
        Testlerde bu yöntem değiştirilir."""
        from src.ai_local import model_indirici, ollama_kurucu

        gb = max(1, round(model_indirici.toplam_gb(model_indirici.gerekli_modeller())))
        kutu = QMessageBox(self)
        kutu.setIcon(QMessageBox.Icon.Information)
        kutu.setWindowTitle("Yapay zekâ bileşeni gerekli")
        kutu.setText("Yapay zekâ destekli eşleştirme için ücretsiz Ollama uygulaması gerekir; bu bilgisayarda "
                     "bulunamadı.")
        kutu.setInformativeText(
            f"EKLE, Ollama'yı (yaklaşık {ollama_kurucu.MAC_MB} MB) resmî dağıtım sayfasından indirip kurabilir; "
            f"ardından yaklaşık {gb} GB'lık yapay zekâ bileşenini indirir. Kurmasanız da EKLE çalışır, ancak ekler "
            "daha az isabetli eşleştirilir.")
        kur = kutu.addButton("İndir ve kur", QMessageBox.ButtonRole.AcceptRole)
        sayfa = kutu.addButton("İndirme sayfasını aç", QMessageBox.ButtonRole.ActionRole)
        kutu.addButton("Şimdilik hayır", QMessageBox.ButtonRole.RejectRole)
        kutu.setDefaultButton(kur)
        kutu.exec()
        if kutu.clickedButton() is kur:
            return "kur"
        return "sayfa" if kutu.clickedButton() is sayfa else ""

    def _mac_ollama_oner(self) -> None:
        """Yalnız Mac'te ve Ollama bulunamadığında. Kılavuz ya da bir iş sürerken bekler; açılışı kesmez."""
        if not plat.mac_mu() or yollar.ollama_kurulu_mu():
            return
        if self._acik_rehber() is not None or self._mesgul_mu():
            QTimer.singleShot(1000, self._mac_ollama_oner)
            return
        try:
            if not _plat_sistem.ollama_destekleniyor():
                self.yz_bildirim.bildir("Yapay zekâ kullanılamıyor", MAC_ESKI_OLLAMA_METNI)
                self._bildirimi_yerlestir()
                self.yz_bildirim.raise_()
                return
            secim = self._mac_ollama_soru()
            if not secim:
                return
            try:        # soru, ardından inecek bileşenin boyutunu da söyledi: ikinci kez onay istenmez
                ayarlar.yaz("yz_indirme_onaylandi", True)
            except OSError:
                log.warning("İndirme onayı kaydedilemedi", exc_info=True)
            if secim == "kur":
                self._ollama_kurmayi_baslat()
            else:
                QDesktopServices.openUrl(QUrl(yollar.OLLAMA_INDIRME_ADRESI))
        except Exception:                       # noqa: BLE001
            log.warning("Ollama önerisi gösterilemedi", exc_info=True)

    def _ollama_kurmayi_baslat(self) -> None:
        """Mac: Ollama'yı arka planda indirip kurar; ilerleme sol kartta görünür."""
        if self._ollama_isci is not None and self._ollama_isci.isRunning():
            return
        self._ollama_kurulamadi = False
        self.left.set_indirme_hatasi(None)
        self._ollama_ilerledi(0, 0)
        isci = OllamaKurmaWorker(self)
        isci.ilerleme.connect(self._ollama_ilerledi)
        isci.bitti.connect(self._ollama_kurma_bitti)
        self._ollama_isci = isci
        isci.start()

    def _ollama_ilerledi(self, biten: int, toplam: int) -> None:
        from src.ai_local import model_indirici

        yuzde = min(100.0, 100.0 * biten / toplam) if toplam > 0 else 0.0
        metin = "Ollama kuruluyor…" if toplam > 0 and biten >= toplam else "Ollama indiriliyor…"
        self.left.set_indirme(model_indirici.IndirmeDurumu(
            "Ollama", 1, 1, yuzde, yuzde, int(biten), int(toplam), None, metin))

    def _ollama_kurma_bitti(self, basari: bool, mesaj: str) -> None:
        self.left.set_indirme(None)
        if not basari:
            if mesaj:
                self._ollama_kurulamadi = True
                self.left.set_indirme_hatasi(mesaj)          # kart "indirilemedi" + "Yeniden dene"
            return
        self._yz_sunucu_bekleniyor = False
        self._yz_denetle()                 # sunucuyu başlatır, eksik modelleri bulup indirir

    def _yz_sunucu_yoklandi(self, durum: str, _eksik: list) -> None:
        """Açılışta Ollama yoktuysa: sonradan kurulup belirdiğinde EKLE kapatılıp açılmadan devam edilir."""
        if not self._yz_sunucu_bekleniyor:
            return
        if self._ollama_isci is not None and self._ollama_isci.isRunning():
            return
        if self._acilis_isci is not None and self._acilis_isci.isRunning():
            return
        if durum == OLLAMA_DOWN:
            # Kurulmuş ama hiç açılmamış olabilir: program dosyası belirdiyse sunucuyu EKLE başlatır (en çok 3 kez).
            if self._yz_baslatma_denemesi >= 3 or not yollar.ollama_kurulu_mu():
                return
            self._yz_baslatma_denemesi += 1
        self._yz_sunucu_bekleniyor = False
        self._yz_denetle()

    def _acilis_denetimi_bitti(self, hazir: bool, eksik: list) -> None:
        self._yz_sunucu_bekleniyor = not hazir
        if not hazir and not self._mac_oneri_yapildi:
            self._mac_oneri_yapildi = True
            self._mac_ollama_oner()
        if not hazir or not eksik:
            return
        self._yz_eksik = list(eksik)
        if ayarlar.oku().get("yz_indirme_onaylandi") is True:
            self._yz_indirmeyi_baslat()
            return
        from src.ai_local import model_indirici

        gb = max(1, round(model_indirici.toplam_gb(self._yz_eksik)))
        self.left.set_eksik(gb)
        r = self._acik_rehber()
        if r is not None and r.yz_bildir(gb):
            r.karsilama_gecildi = self._yz_onaylandi

    def _acilis_rehberini_baslat(self) -> None:
        """Rehberi açılış akışında en çok BİR kez başlatır."""
        if self._acilis_rehberi_yapildi:
            return
        self._acilis_rehberi_yapildi = True
        self.rehberi_baslat()

    def _acik_rehber(self):
        try:
            return self.rehber if self.rehber is not None and self.rehber.acik else None
        except RuntimeError:              # C++ nesnesi silinmiş
            return None

    def _yz_onaylandi(self) -> None:
        """Kullanıcı indirmeyi kabul etti (boyutlu karşılamayı geçti ya da "İndir" dedi): kalıcı yazılır, başlar."""
        try:
            ayarlar.yaz("yz_indirme_onaylandi", True)
        except OSError:
            log.warning("İndirme onayı kaydedilemedi", exc_info=True)
        self._yz_indirmeyi_baslat()

    def _yz_indirmeyi_baslat(self) -> None:
        """Eksik modelleri arka planda indirir (zaten sürüyorsa bir şey yapmaz)."""
        from src.ai_local import model_indirici

        if self._yz_isci is not None and self._yz_isci.isRunning():
            return
        modeller = list(self._yz_eksik)
        if not modeller:
            return
        self.left.set_indirme_hatasi(None)
        self.left.set_indirme(model_indirici.IndirmeDurumu(
            modeller[0], 1, len(modeller), 0.0, 0.0, 0, int(model_indirici.toplam_gb(modeller) * 1_000_000_000),
            None, "Hazırlanıyor…"))
        isci = ModelIndirmeWorker(modeller, self)
        isci.ilerleme.connect(self.left.set_indirme)
        isci.bitti.connect(self._yz_indirme_bitti)
        self._yz_isci = isci
        isci.start()

    def _yz_yeniden_dene(self) -> None:
        """Sol karttaki düğme: "Yeniden dene" (indirme başarısız) ya da "İndir" (onay yok)."""
        if self._ollama_kurulamadi:
            self._ollama_kurmayi_baslat()
            return
        self._yz_onaylandi()

    def _yz_indirme_bitti(self, basari: bool, mesaj: str) -> None:
        """İndirme bitti: kart güncellenir; hiçbir pencere/karartma açılmaz, başarıda yalnız küçük bildirim."""
        if basari or not mesaj:
            self.left.set_indirme_hatasi(None)           # başarı ya da iptal: normal görünüm
        else:
            self.left.set_indirme_hatasi(mesaj)          # kart "indirilemedi" + "Yeniden dene"
        if basari:
            self.left.set_eksik(None)
            self.left.set_ollama(OLLAMA_OK, [])          # yoklayıcının sonraki turu beklenmesin
            self._yz_hazir_bekliyor = True
            self._yz_hazir_bildir()
        if self.poller is not None:
            self.poller.refresh()

    # ------------------------------------------------------------- "Yapay zekâ hazır" bildirimi
    def _mesgul_mu(self) -> bool:
        return self._busy or self._prog is not None or QApplication.activeModalWidget() is not None

    def _yz_hazir_bildir(self) -> None:
        """Analiz/dışa aktarma ya da bir soru penceresi sürerken ertelenir."""
        if not self._yz_hazir_bekliyor:
            return
        if self._mesgul_mu():
            QTimer.singleShot(1000, self._yz_hazir_bildir)
            return
        self._yz_hazir_bekliyor = False
        if self._analiz_yzsiz and self.ctl.ready:
            self.yz_bildirim.bildir("Yapay zekâ hazır", "Bu dava yapay zekâ hazır olmadan analiz edildi.",
                                    eylem="Yeniden analiz et")
        else:
            self.yz_bildirim.bildir("Yapay zekâ hazır", "Bileşenler indirildi.", sure_ms=BILDIRIM_MS)
        self._bildirimi_yerlestir()
        self.yz_bildirim.raise_()

    def _bildirimi_yerlestir(self) -> None:
        """Sağ üstte, üst çubuğun altında; yerleşime katılmaz (tablo oynamaz)."""
        b = self.yz_bildirim
        b.setFixedWidth(BILDIRIM_EN)
        b.layout().activate()
        b._yuksekligi_ayarla()                 # gövde yüksekliği gerçek genişlikle
        b.layout().activate()
        b.setFixedHeight(b.sizeHint().height())
        cubuk = 0 if self.title_bar.isHidden() else self.title_bar.height()      # Mac'te çubuk yok
        b.move(self.width() - BILDIRIM_EN - 24, cubuk + 58)

    def _analiz_baslarken(self) -> None:
        self._analiz_yzsiz_aday = bool(self.ctl.use_llm) and self.left.yz_hazir_degil
        r = self._acik_rehber()
        if r is not None and r.bolum == "a" and r.kalici:
            self._rehber_devam = True
            r.bitir()                        # "Analiz Et"e basıldı: dosya bölümü tamamlandı

    def _elle_duzeltme_var(self) -> bool:
        if self.ctl.can_undo:
            return True
        m = self.ctl.matching
        return bool(m) and any(x.status in (MatchStatus.USER_CONFIRMED, MatchStatus.USER_REJECTED, MatchStatus.MANUAL)
                               for x in m.matches)

    def _yeniden_analiz_onayi(self) -> bool:
        """Elle yapılan düzeltmeler silinecekse sorulur. Testlerde değiştirilir."""
        return QMessageBox.question(
            self, "Yeniden analiz",
            "Elle yaptığınız düzeltmeler (taşıma, onay/ret, ekleme) kaybolacak. Yeniden analiz edilsin mi?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _yeniden_analiz(self) -> None:
        if self._busy or not self.ctl.can_analyze():
            return
        if self._elle_duzeltme_var() and not self._yeniden_analiz_onayi():
            return
        self.yz_bildirim.gizle()
        self.start_analysis()

    # ------------------------------------------------------------- rehber: sonuç bölümü
    def _analiz_bitince_rehber(self) -> None:
        self._analiz_yzsiz = self._analiz_yzsiz_aday
        durum = ayarlar.oku()
        from src.ui.widgets import rehber

        otomatik = durum.get("rehber_bitti") is not True and rehber.kayitli_durum(durum)[0] == "b"
        if otomatik or self._rehber_devam:
            self._rehber_b_bekliyor = True
            QTimer.singleShot(0, self._rehber_b_dene)

    def _rehber_b_dene(self) -> None:
        """Soru ve ilerleme pencereleri kapandıktan sonra sonuç bölümünü bir kez açar."""
        if not self._rehber_b_bekliyor or not self.ctl.ready:
            return
        if self._mesgul_mu():
            QTimer.singleShot(500, self._rehber_b_dene)
            return
        self._rehber_b_bekliyor = False
        if self._acik_rehber() is not None:
            return
        from src.ui.widgets import rehber

        if self._rehber_devam:
            self._rehber_devam = False
            self.rehber = rehber.yeniden_baslat(self)
        else:
            self.rehber = rehber.gerekiyorsa_baslat(self)
        self.yz_bildirim.raise_()

    # ------------------------------------------------------------- LibreOffice ihtiyaç anında önerisi
    def _libreoffice_kurulabilir(self, uygun: bool) -> bool:
        """Dilekçe seçeneği kapalıyken nedeni Word/LibreOffice yokluğuysa "LibreOffice'i kur…" düğmesi görünür."""
        if uygun or self.ctl.petition is None:
            return False
        from src.plat import libreoffice

        try:
            return libreoffice.gerekli_mi(self.ctl.petition)
        except Exception:                       # noqa: BLE001
            return False

    def _libreoffice_soru(self) -> bool:
        """Kurulum sorusu; "Kur" → True. Testlerde bu yöntem değiştirilerek sınanır."""
        kutu = QMessageBox(self)
        kutu.setIcon(QMessageBox.Icon.Question)
        kutu.setWindowTitle("LibreOffice gerekli")
        if plat.mac_mu():     # Mac'te Word ile dönüştürme yok; kurulum indirme sayfasından elle yapılır
            kutu.setText("Dilekçeyi PDF'e çevirmek için ücretsiz LibreOffice gerekir; bu bilgisayarda bulunamadı. "
                         "LibreOffice'in indirme sayfası açılsın mı?")
            kutu.setInformativeText(
                "\"Kur\" derseniz indirme sayfası açılır. Kurduktan sonra EKLE'yi kapatıp yeniden açın. Kurmazsanız "
                "dilekçeyi Word ya da Pages'te PDF olarak kaydedip PDF dilekçe seçebilirsiniz.")
        else:
            kutu.setText("Dilekçeyi PDF'e çevirmek için Microsoft Word ya da ücretsiz LibreOffice gerekir; bu "
                         "bilgisayarda ikisi de bulunamadı. LibreOffice şimdi kurulsun mu?")
            kutu.setInformativeText(
                "Yaklaşık 350 MB indirilir, 5–10 dakika sürer ve Windows yönetici izni isteyebilir. LibreOffice ayrı "
                "bir ofis programı olarak kurulur; istediğinizde kaldırabilirsiniz. Kurmazsanız dilekçeyi Word'den "
                "PDF olarak kaydedip PDF dilekçe seçebilirsiniz.")
        kur = kutu.addButton("Kur", QMessageBox.ButtonRole.AcceptRole)
        kutu.addButton("Şimdilik hayır", QMessageBox.ButtonRole.RejectRole)
        kutu.setDefaultButton(kur)
        kutu.exec()
        return kutu.clickedButton() is kur

    def _libreoffice_oner(self, zorla: bool = False) -> None:
        """Dilekçeyi PDF'e çevirecek Word/LibreOffice yoksa kurulum önerir. Otomatik çağrıda oturum başına en çok BİR
        kez sorar; ``zorla`` (kullanıcı düğmeye bastı) bu sınırı aşar."""
        if self._lo_isci is not None and self._lo_isci.isRunning():
            return
        if self._libreoffice_soruldu and not zorla:
            return
        from src.plat import libreoffice

        try:
            gerekli = libreoffice.gerekli_mi(self.ctl.petition)
        except Exception:                       # noqa: BLE001 — öneri hiçbir koşulda akışı bozmamalı
            log.warning("LibreOffice gereksinimi denetlenemedi", exc_info=True)
            return
        if not gerekli:
            return
        self._libreoffice_soruldu = True
        if not self._libreoffice_soru():
            return
        self._libreoffice_kur()

    def _libreoffice_kur(self) -> None:
        """Onaylanan kurulum: winget varsa arka planda kurar (arayüz donmaz); yoksa indirme adresini önerir."""
        from src.plat import libreoffice
        from src.ui.controller import CancelToken

        if plat.mac_mu():
            QDesktopServices.openUrl(QUrl(libreoffice.INDIRME_ADRESI))
            return
        if not libreoffice.winget_var():
            self._libreoffice_adres_oner("Otomatik kurulum için gereken Windows paket yöneticisi (winget) "
                                         "bulunamadı.")
            return
        self._lo_pencere = self._libreoffice_ilerleme_penceresi()
        isci = TaskWorker(lambda _p, _c: libreoffice.kur(), CancelToken(), self)
        isci.succeeded.connect(lambda ok: self._libreoffice_bitti(bool(ok)))
        isci.failed.connect(lambda _m: self._libreoffice_bitti(False))
        self._lo_isci = isci
        isci.start()

    def _libreoffice_ilerleme_penceresi(self):
        """Belirsiz ilerleme penceresi (iptal düğmesiz; kurulum winget'e bırakılmıştır)."""
        from PyQt6.QtWidgets import QProgressDialog

        pencere = QProgressDialog("LibreOffice kuruluyor… (yaklaşık 5–10 dk)", "", 0, 0, self)
        pencere.setWindowTitle("LibreOffice kuruluyor")
        pencere.setCancelButton(None)
        pencere.setWindowModality(Qt.WindowModality.WindowModal)
        pencere.setMinimumDuration(0)
        pencere.setAutoClose(False)
        pencere.setAutoReset(False)
        pencere.show()
        return pencere

    def _libreoffice_bitti(self, basarili: bool) -> None:
        """Kurulum bitti: pencere kapanır; başarılıysa dilekçe seçeneği yeniden denetlenir."""
        if self._lo_pencere is not None:
            self._lo_pencere.close()
            self._lo_pencere = None
        if basarili:
            self.ctl._pdf_durum.clear()          # uzantı başına önbellek: LibreOffice artık var
            self._update_enabled()
            QMessageBox.information(self, "LibreOffice kuruldu",
                                    "LibreOffice kuruldu. Artık dilekçeyi çıktıya ekleyebilirsiniz.")
        else:
            self._libreoffice_adres_oner("LibreOffice otomatik kurulamadı (kurulum iptal edilmiş ya da "
                                         "yönetici izni verilmemiş olabilir).")

    def _libreoffice_adres_sor(self, neden: str) -> bool:
        """İndirme sayfasını açmayı sorar; "Evet" → True. Testlerde değiştirilir."""
        from src.plat import libreoffice

        yanit = QMessageBox.question(
            self, "LibreOffice kurulamadı",
            f"{neden}\n\nLibreOffice'i kendiniz kurmak için indirme sayfasını ({libreoffice.INDIRME_ADRESI}) "
            "açalım mı? Ya da dilekçeyi Word'den PDF olarak kaydedip PDF dilekçe seçebilirsiniz.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
        return yanit == QMessageBox.StandardButton.Yes

    def _libreoffice_adres_oner(self, neden: str) -> None:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices

        from src.plat import libreoffice

        if self._libreoffice_adres_sor(neden):
            QDesktopServices.openUrl(QUrl(libreoffice.INDIRME_ADRESI))

    def rehberi_baslat(self, yeniden: bool = False):
        """İlk açılış rehberi: `yeniden` değilse yalnız tamamlanmamışsa açılır (kaldığı adımdan)."""
        from src.ui.widgets import rehber

        if self.rehber is not None:
            try:
                if self.rehber.acik:
                    return self.rehber
            except RuntimeError:          # C++ nesnesi silinmiş (rehber bitti)
                pass
            self.rehber = None
        self.rehber = rehber.yeniden_baslat(self) if yeniden else rehber.gerekiyorsa_baslat(self)
        return self.rehber

    def _bilgi_seridi_guncelle(self) -> None:
        """Bilgi şeridini güncel analizin bilgi notlarıyla doldurur (not yoksa ya da kullanıcı kapattıysa gizli)."""
        a = self.ctl.analysis if self.ctl.analysis is not None else self.ctl.original_analysis
        mesajlar = sade_mesajlar(a.info_notes) if a is not None else []
        hmk_uyari = self.ctl.hmk_ispat_uyarisi()   # S26: ispat konusu boş ek için HMK m.194/2 uyarısı
        if hmk_uyari:
            mesajlar = sade_mesajlar([*mesajlar, hmk_uyari])
        ayri_uyari = self.ctl.delil_ayri_uyarisi()   # "iki ayrı dizi" cevabı sürdükçe kalıcı not (yeniden analiz/oturum yükleme dahil)
        if ayri_uyari:
            mesajlar = sade_mesajlar([ayri_uyari, *mesajlar])
        devam_notu = self.ctl.devam_bilgisi()   # P1/S25: numaralandırma önceki dilekçeden sürüyor (ayar açıkken kalıcı not)
        if devam_notu and a is not None:
            mesajlar = sade_mesajlar([devam_notu, *mesajlar])
        if self._mac_libreoffice_gerekli():
            mesajlar = sade_mesajlar([*mesajlar, MAC_LIBREOFFICE_NOTU])
        okunamayan = self.ctl.okunamayan_uyarilari()   # eksik okunan klasör en başta: kaydırmadan görünsün
        if okunamayan:
            mesajlar = sade_mesajlar([*okunamayan, *mesajlar])
        if not mesajlar or self._bilgi_kapali_imza == tuple(mesajlar):
            self.bilgi_seridi.gizle()
            self._yogunluk_ayarla()
            return
        self.bilgi_seridi.notlari_goster(mesajlar)
        self._yogunluk_ayarla()

    def _mac_libreoffice_gerekli(self) -> bool:
        """Mac: düz yazıya düşen Word eki var ve LibreOffice yok."""
        if not plat.mac_mu() or not any(DUZ_METIN_NOTU in d.errors for d in self.ctl.documents):
            return False
        from src.plat import libreoffice

        return not libreoffice.soffice_var()

    def _bilgi_seridi_kapatildi(self) -> None:
        self._bilgi_kapali_imza = tuple(self.bilgi_seridi.mesajlar())
        self._yogunluk_ayarla()

    def _calisma_kenar_boslugu(self, _en_az: int = 0, en_cok: int = 0) -> None:
        """Sol sütun kaydırılırken çubuk genişliği yüzeyin sağ boşluğundan düşülür: ağaç sütunları daralmasın."""
        cubuk = self.calisma_kaydirma.verticalScrollBar().sizeHint().width() if en_cok > 0 else 0
        m = self._yuzey_kenar.contentsMargins()
        sag = max(4, 14 - cubuk)
        if m.right() != sag:
            self._yuzey_kenar.setContentsMargins(m.left(), m.top(), sag, m.bottom())
            self._yuzey_kenar.activate()    # eşzamanlı yerleşim: ağaç genişliği bir an bile oynamasın

    def refresh_all(self) -> None:
        self._bilgi_seridi_guncelle()
        self.tree.refresh()
        self.stack.setCurrentIndex(1 if self.ctl.ready else 0)
        self.drawer.refresh()
        if self.ctl.ready:
            self.drawer.set_open(self.drawer.count() > 0 or self.drawer.is_open())
        self._update_enabled()
        self._update_kpis()
        mid = self.tree.selected_match_id()
        if mid is None and self.tree.topLevelItemCount():
            for r in range(self.tree.topLevelItemCount()):
                t = self.tree.topLevelItem(r)
                if t.childCount() and t.child(0).data(0, Qt.ItemDataRole.UserRole):
                    self.tree.setCurrentItem(t.child(0))
                    break
        else:
            self.preview.refresh()

    def _agac_secim_sayaci_guncelle(self, adet: int) -> None:
        """SIRA3I I4: ağaç kartı başlığındaki "N belge seçili" sayacını tazeler."""
        n = int(adet)
        self.tree_secim_label.setText(f"{n} belge seçili" if n > 0 else "")
        self.tree_secim_label.setVisible(n > 0)

    def _on_edited(self) -> None:
        self.drawer.refresh()
        self.preview.refresh()
        self._update_kpis()
        # KUSUR-18: sürükle-bırak/bırakma ile yapılan eklemeler de geri alınabilir; düğme ve
        # durum çubuğu ileti güncellenmezse kullanıcı yalnız gizli Ctrl+Z olduğunu bilmiyordu.
        self._show_undo()

    # ------------------------------------------- MCP veri onayı (SIRA5C C3)
    def _mcp_onay_baglami(self) -> Optional[tuple[str, str, str, int]]:
        """Onay için (dava kimliği, metin sürümü, dilekçe adı, belge sayısı); dava yoksa ``None``."""
        if self.ctl.petition is None or self.ctl.client_folder is None or not self.ctl.documents:
            return None
        return (
            onay.dava_kimligi(self.ctl.petition, self.ctl.client_folder),
            onay.metin_surumu(self.session),
            Path(self.ctl.petition).name,
            len(self.ctl.documents),
        )

    def mcp_onay_ac(self, dialog_sinifi=None) -> Optional[str]:
        """Onay penceresini açar; seçime göre onayı verir/geri çeker (``"onayla"``/``"geri_cek"``/``None``)."""
        baglam = self._mcp_onay_baglami()
        if baglam is None:
            QMessageBox.information(
                self, "MCP veri onayı",
                "Önce dilekçeyi ve ek belgeler klasörünü seçip analiz edin; onay o dava için verilir.",
            )
            return None
        kimlik, surum, ad, belge_sayisi = baglam
        durum = onay.durum(kimlik, surum)
        dlg = (dialog_sinifi or McpOnayDialog)(durum, ad, belge_sayisi, self)
        dlg.exec()
        if dlg.secim == "onayla":
            try:
                onay.onay_ver(kimlik, surum)
            except (OSError, ValueError) as hata:      # kayıt yazılamadı: kullanıcıya söylenir
                QMessageBox.warning(self, "MCP veri onayı", str(hata))
            else:
                self.top_status.setText(
                    "Bu dava için yapay zekâ ile metin paylaşımına onay verildi.")
        elif dlg.secim == "geri_cek":
            onay.onay_kaldir(kimlik=kimlik)
            self.top_status.setText("Bu dava için onay geri çekildi.")
        return dlg.secim

    # ------------------------------------------------- ayarlar (SIRA5D D5)
    def http_sunucusunu_baslat(self, yonetici=None) -> bool:
        """Adresle bağlantı açıksa yerel sunucuyu başlatır (süreç yalnız burada doğar)."""
        from src.ui.http_sunucu import HttpSunucuYoneticisi

        self._http = yonetici or HttpSunucuYoneticisi()
        return self._http.baslat()

    def _http_ayari_degisti(self, acik: bool) -> None:
        """Ayarlar penceresindeki "Adresle bağlantı" kutusu değişti."""
        if acik:
            self.http_sunucusunu_baslat(self._http)
        elif self._http is not None:
            self._http.durdur()

    def ayarlar_ac(self, dialog_sinifi=None) -> None:
        """Ayarlar penceresini açar; adres ayarı değişirse yerel sunucu buna göre çalışır."""
        from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

        dlg = (dialog_sinifi or AyarlarDialog)(self)
        sinyal = getattr(dlg, "httpDegisti", None)     # sahte pencerede sinyal olmayabilir
        if sinyal is not None:
            sinyal.connect(self._http_ayari_degisti)
        bagla = getattr(dlg, "dava_onayi_bagla", None)  # sahte pencerede bölüm olmayabilir
        if bagla is not None:
            bagla(self._mcp_onay_ozeti, self.mcp_onay_ac)
        dlg.exec()

    def _mcp_onay_ozeti(self) -> tuple[bool, str]:
        """Bağlantı penceresindeki onay bölümü için (dava var mı, tek cümlelik durum)."""
        baglam = self._mcp_onay_baglami()
        if baglam is None:
            return False, "Önce dilekçeyi ve ek belgeler klasörünü seçip analiz edin; onay o dava için verilir."
        kimlik, surum, ad, _belge_sayisi = baglam
        return True, f"{ad}: " + McpOnayDialog._durum_metni(onay.durum(kimlik, surum))

    # ------------------------------------------------- hakkında
    def hakkinda_ac(self) -> None:
        HakkindaDialog(self).exec()

    # ------------------------------------------------- kayıtlı dava (U6b)
    def open_saved_case(self) -> None:
        """Daha önce kaydedilmiş bir dava çalışmasını kaldığı yerden açar."""
        if self._busy:
            return
        self._refine_nesil += 1   # önceki davanın bekleyen arka plan önerisi bu davaya uygulanmasın
        # `work_dir` çıktı klasörü seçilmeden okunamaz (assert) — boş dizin de geçerlidir.
        baslangic = baslangic_klasoru(self.ctl.output_dir)
        yol, _filtre = QFileDialog.getOpenFileName(
            self, "Kayıtlı Davayı Aç", baslangic, "Dava çalışması (*.json)")
        if not yol:
            return
        klasoru_hatirla(Path(yol).parent)
        try:
            uyarilar = self.session.load_into(Path(yol))
        except Exception as exc:  # noqa: BLE001 — kullanıcıya anlaşılır kutu gösterilir
            QMessageBox.warning(self, "Kayıtlı Dava Açılamadı", str(exc))
            return
        # D5/KUSUR-9: tutarsız dosya yüklenmedi (aşama MATCHED ama eşleşme verisi yok); arayüz
        # eski durumunu korur, kullanıcıya neden açılmadığı söylenir.
        if TUTARSIZ_OTURUM_UYARISI in uyarilar:
            QMessageBox.warning(self, "Kayıtlı Dava Açılamadı", "\n".join(uyarilar))
            return
        # D1/KUSUR-1: "klasör yeniden okunacak" uyarısı GERÇEKTEN yerine getirilir; aksi hâlde
        # eşleştirme boş kalır ve ağaçtaki düzenlemeler sessizce reddedilirdi. Okunamazsa
        # uyarı metni gerçeği söyleyecek şekilde değiştirilir.
        # D12/KUSUR-15: bu okuma artık ARKA PLANDA yapılır — büyük/OCR'lı klasörde index()+match()
        # ana iş parçacığını donduruyordu. İlerleme ve iptal, analizdeki `_run` yoluyla aynıdır.
        if YENIDEN_OKUMA_UYARISI in uyarilar:
            self._open_progress("Kayıtlı dava açılıyor", OKUMA_STEPS)
            self._run(
                self._klasoru_yeniden_oku,
                lambda hata: self._saved_case_bitti(yol, uyarilar, hata),
                on_cancel_msg=("Kayıtlı dava açma iptal edildi; klasör yeniden okunmadı, "
                               "davayı yeniden açabilirsiniz."),
                on_cancel=lambda: self._saved_case_arayuzu(yol),
            )
            return
        self._saved_case_arayuzu(yol)
        self.top_status.setText(f"Kayıtlı dava açıldı: {Path(yol).name}")
        if uyarilar:
            QMessageBox.information(self, "Kayıtlı Dava Açıldı", "\n".join(uyarilar))

    # ------------------------------------------ kayıtlı dava: arka plan okuma
    def _klasoru_yeniden_oku(self, prog, cancel) -> Optional[str]:
        """ARKA PLAN: çalışma kopyaları silinmişse müvekkil klasörünü yeniden oku ve eşleştir.

        Hatayı YUTAR ve metin olarak döndürür: açılış tamamen düşmesin, kullanıcıya
        "yeniden okunamadı" uyarısı gösterilsin (önceki senkron davranışla aynı).
        İptal (`Cancelled`) olduğu gibi yukarı bırakılır; `TaskWorker` iptal sinyali üretir.
        """
        try:
            self.session.index(prog, cancel)
            self.session.match(prog, cancel)
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 — açılış yine de tamamlanmalı
            log.warning("Çalışma kopyaları yeniden okunamadı: %s", exc)
            return str(exc)
        return None

    def _saved_case_bitti(self, yol: Path, uyarilar: list[str], hata: Optional[str]) -> None:
        """Arka plandaki yeniden okuma bitti: uyarıyı gerçeğe göre düzelt, arayüzü yenile."""
        self._saved_case_arayuzu(yol)
        self.top_status.setText(f"Kayıtlı dava açıldı: {Path(yol).name}")
        self._close_progress(True, "Kayıtlı dava açıldı.", auto_close=True)
        son = self._yeniden_okuma_uyarisi(uyarilar, hata)
        if son:
            QMessageBox.information(self, "Kayıtlı Dava Açıldı", "\n".join(son))

    @staticmethod
    def _yeniden_okuma_uyarisi(uyarilar: list[str], hata: Optional[str]) -> list[str]:
        """`YENIDEN_OKUMA_UYARISI` metnini gerçekleşen sonuca göre değiştirir (D1/KUSUR-1)."""
        if hata is None:
            yeni = ("Çalışma kopyaları bulunamadı; klasör yeniden okundu ve eşleştirme "
                    "yenilendi (elle yaptığınız eşleştirme düzeltmeleri yok).")
        else:
            yeni = ("Çalışma kopyaları bulunamadı; klasör otomatik yeniden okunamadı "
                    f"({hata}). Ekleri 'Tara ve Eşleştir' ile kendiniz yeniden okutun.")
        return [yeni if u == YENIDEN_OKUMA_UYARISI else u for u in uyarilar]

    def _saved_case_arayuzu(self, yol: Path) -> None:
        """Yüklenen oturumun arayüzünü yeniler: kartlar, çıktı klasörü, kutular, ağaç (D6 yolu)."""
        self.left.petition_card.set_path(self.ctl.petition)
        self.left.folder_card.set_path(self.ctl.client_folder)
        self.left.onceki_son_ayarla(self.ctl.onceki_son_ek_no)   # P1: kayıtlı davanın "önceki son ek no" ayarı
        if self.ctl.output_dir is not None:
            self.export_panel.set_output_dir(self.ctl.output_dir)
        self._undo_dugmeleri(False)
        self._sync_options_from_engine()
        self.drawer.set_bayat(False)
        self._analiz_yzsiz = False
        self.yz_bildirim.gizle()
        self._bilgi_kapali_imza = None   # yüklenen dava: bilgi notları yeniden gösterilir
        self.refresh_all()

    def _sync_options_from_engine(self) -> None:
        """D6/KUSUR-5: onay kutuları MOTORUN gerçek değerlerini göstersin.

        Kayıtlı dava açıldığında `use_llm`/`translate_enabled` dosyadan gelir; kutular
        pencere kurulurken işaretli varsayılana döndüğü için ikisi eşitsiz kalıyordu.
        Sinyaller bloklanır: kutu değişimi denetleyiciyi/oturumu yeniden yazmasın
        (değerler `restore_state` ile zaten yüklendi; `set_translate_all` tüm belgelerin
        çeviri işaretini ezmesin).
        """
        for kutu, deger in ((self.left.llm_check, bool(self.ctl.use_llm)),
                            (self.export_panel.translate_check,
                             bool(self.ctl.translate_enabled) and features.yerel_ceviri_etkin())):
            kutu.blockSignals(True)
            kutu.setChecked(deger)
            kutu.blockSignals(False)

    # ------------------------------------------------------- yerine belge seç
    def open_replace_dialog(self, match_id: str) -> None:
        if self._busy or self.ctl.match_by_id(match_id) is None:
            return
        dlg = ReplaceDocumentDialog(self.ctl, match_id, self)
        if dlg.exec() != ReplaceDocumentDialog.DialogCode.Accepted:
            return
        sel = dlg.selection()
        if sel:
            self.apply_replacement(match_id, *sel)

    def apply_replacement(self, match_id: str, document_id: str, segment_id=None, page_range=None) -> bool:
        """Seçilen belgeyi eşleşmenin yerine koyar. Belge başka bir ekteyse önce taşınıp taşınmayacağını sorar.
        Yapıldıysa True; kullanıcı vazgeçtiyse ya da hata olduysa False."""
        info = self.ctl.conflict_info(match_id, document_id, segment_id, page_range)
        if info is not None and not self._ask(Q_MOVE, self.ctl.move_question(info["annex"], info["pages"])):
            return False
        try:
            self.session.replace(match_id, document_id, segment_id, page_range)
        except ValueError as e:
            self.top_status.setText(str(e))
            return False
        self.refresh_all()
        self._show_undo()
        return True

    def _show_undo(self) -> None:
        """KUSUR-18: geri alınabilir son işlemi düğme + durum çubuğu iletisiyle gösterir.

        KUSUR-21d (SIRA3G G3): ileti YALNIZ yeni bir geri alınabilir işlemde (bırakma ya da
        yerine belge seçme) yazılır. Onay/red gibi düzenlemeler geri alma yığınını büyütmediği
        için, Geri Al sonrası yazılan “… geri alındı.” iletisi EZİLMEZ.
        """
        var = self.ctl.can_undo
        derinlik = self.ctl.undo_depth
        etiket = self.ctl.last_replace_label if var else ""
        if var and derinlik > self._son_undo_derinligi:
            self.top_status.setText(f"{etiket} — Geri Al: {_plat_sistem.kisayol('Ctrl+Z')}")
        self._son_undo_derinligi = derinlik
        self._undo_dugmeleri(var, etiket)

    def _undo_dugmeleri(self, var: bool, etiket: str = "") -> None:
        """SIRA3I I2: TEK “Geri Al”, son değişikliğin ETKİ BÖLGESİNDE görünür (en çok bir tane).

        Kullanıcı isteği (03.11): pencerenin en sağ üstündeki Geri Al düğmesi KALDIRILDI.
        Adım ağacı etkilediyse (belgeler arası taşıma, sıralama, ek başlığı işlemleri,
        çekmeceden ağaca bırakma) düğme ağaç kartı başlığında; ağaçtan çekmeceye bırakma ise
        çekmece başlığında görünür. Bölge, yığının en üstündeki adımdan (`ctl.last_undo_bolge`)
        gelir; yığın boşsa ikisi de gizlenir.
        """
        bolge = self.ctl.last_undo_bolge if var else ""
        agac = bolge == "agac"
        cekmece = bolge == "cekmece"
        self.tree_undo_btn.setEnabled(agac)
        self.tree_undo_btn.setVisible(agac)
        kisa = etiket if len(etiket) <= 70 else etiket[:69] + "…"
        self.tree_undo_hint.setText(kisa if agac else "")
        self.tree_undo_hint.setVisible(bool(agac and kisa))
        self.tree_undo_hint.setToolTip(f"{etiket} — Geri Al: {_plat_sistem.kisayol('Ctrl+Z')}" if (agac and etiket) else "")
        self.drawer.set_undo(cekmece, etiket if cekmece else "")

    def undo_replace(self) -> None:
        if self._busy or not self.ctl.can_undo:
            return
        label = self.session.undo()
        if label:
            self.refresh_all()
            self.top_status.setText(f"{label} — geri alındı.")
        # KUSUR-18: yığın boşaldıysa düğmeler gizlenir; kalan adım varsa etkin kalır.
        # KUSUR-29 (SIRA3I I2): geri alınca derinlik DÜŞER; sayaç güncellenmezse sonraki yeni
        # bırakma “yeni işlem” sayılmıyor ve durum çubuğu “… geri alındı.” iletisinde kalıyordu.
        self._son_undo_derinligi = self.ctl.undo_depth
        var = self.ctl.can_undo
        self._undo_dugmeleri(var, self.ctl.last_replace_label if var else "")

    # ---------------------------------------------------------------- çekmece
    def remove_matches(self, match_ids) -> None:
        """SIRA3H H4 (3.B(d)): ağaçtan çekmeceye bırakılan belgeleri eklerinden çıkarır.

        Akış: çekmece ağacı `MIME_MATCH` paketini kabul eder → `belgelerBirakildi` →
        `UnmatchedDrawer.removeRequested` → bu yöntem. İşi OTURUM yapar
        (`session.unassign_many`): hepsi çıkar ya da hiçbiri, TEK geri alma adımı oluşur.
        Ardından ağaç/çekmece/önizleme yenilenir ve H1 Geri Al düğmeleri görünür olur.
        """
        if self._busy:
            return
        kimlikler = [str(m) for m in (match_ids or []) if m]
        if not kimlikler:
            return
        try:
            sonuc = self.session.unassign_many(kimlikler)
        except ValueError as exc:      # aşama düştü / eşleşme yok: çökme yok, ileti göster
            self.top_status.setText(str(exc))
            return
        self.refresh_all()
        # KUSUR-18/H1: bırakma sonrası geri alma düğmeleri görünür (üst çubuk + ağaç kartı +
        # çekmece başlığı) ve durum çubuğu "… çıkarıldı — Geri Al: Ctrl+Z" yazar.
        self._show_undo()
        log.info("%d belge ekten çıkarıldı (ağaçtan çekmeceye bırakma)", len(sonuc))

    def include_unmatched(self, u) -> None:
        n = self.ctl.next_annex_number()
        dlg = NewAnnexDialog(u.filename, self.ctl.suggest_annex_title(u), n, self)
        if dlg.exec() != NewAnnexDialog.DialogCode.Accepted:
            return
        self.add_unmatched(u, *dlg.values())

    def add_unmatched(self, u, title: str, subject: str):
        annex = self.session.add_unmatched_as_annex(u, title, subject)
        self.refresh_all()
        log.info("EK-%d eklendi: %s — ek tablosuna dosyalar oluşturulurken eklenecek.",
                 annex.annex_number, gizli(annex.title))
        self.top_status.setText(f"EK-{annex.annex_number} eklendi: {annex.title}")
        return annex

    # ---------------------------------------------------------------- çıktı
    def start_export(self) -> None:
        if not self.ctl.ready or self._busy:
            return
        mode = self.export_panel.mode()

        def job(prog, cancel):
            return self.session.translate_and_export(
                mode, prog, cancel, translate_progress=lambda i, n, m: self._worker.translate_progress.emit(i, n, m))

        adimlar = [s for s in EXPORT_STEPS if s[0] != "translate" or features.yerel_ceviri_etkin()]
        self._open_progress("Ek dosyaları hazırlanıyor", adimlar)
        self._run(job, self._after_export)

    def _after_export(self, res: ExportResult) -> None:
        msg = f"Tamamlandı: {res.total_pages} sayfa" + (f" · {len(res.warnings)} uyarı" if res.warnings else "")
        self.export_panel.status.setText(msg)
        self.top_status.setText(msg)
        self.preview.refresh()
        self._close_progress(True, msg, auto_close=True)
        self._auto_save()
        if self._show_summary:
            upd = self.ctl.current_petition if self.ctl.current_petition != self.ctl.petition else None
            QTimer.singleShot(950, lambda: ExportSummaryDialog(res, self.ctl.output_dir, upd, self).exec())

    def export_sync(self, mode: Optional[ExportMode] = None) -> ExportResult:
        res = self.session.translate_and_export(mode or self.export_panel.mode())
        self.export_panel.status.setText(f"Tamamlandı: {res.total_pages} sayfa")
        self.preview.refresh()
        return res

    # ---------------------------------------------------------------- kapanış
    def closeEvent(self, e) -> None:  # noqa: N802
        self._cancel.cancel()
        self._refine_nesil += 1
        if self._worker and self._worker.isRunning():
            self._worker.wait(5000)
        if self._refine_worker and self._refine_worker.isRunning():
            self._refine_worker.wait(5000)
        if self._yz_isci is not None and self._yz_isci.isRunning():
            # Model indirmesi iptal edilir; Ollama kısmi indirmeyi sonraki açılışta kaldığı yerden sürdürür.
            self._yz_isci.durdur()
            if not self._yz_isci.wait(4000):
                self._yz_isci.terminate()        # kapanış: bağlantı bir satır beklemesinde asılı kaldı
                self._yz_isci.wait(1000)
        if self._ollama_isci is not None and self._ollama_isci.isRunning():
            self._ollama_isci.durdur()
            if not self._ollama_isci.wait(4000):
                self._ollama_isci.terminate()
                self._ollama_isci.wait(1000)
        if self._acilis_isci is not None and self._acilis_isci.isRunning():
            self._acilis_isci.wait(3000)
        if self._lo_isci is not None and self._lo_isci.isRunning():
            if not self._lo_isci.wait(1000):     # winget kurulumu kendi sürecinde sürer; yalnız bekleyen iş parçacığı bırakılır
                self._lo_isci.terminate()
                self._lo_isci.wait(1000)
        if self.poller:
            self.poller.stop()
        logging_setup.detach(self._log_handler)
        super().closeEvent(e)
        # SIRA5D D5: kapanış kabul edildiyse yerel sunucu süreci de durdurulur.
        if e.isAccepted() and self._http is not None:
            self._http.durdur()
