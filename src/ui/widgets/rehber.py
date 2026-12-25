"""İlk açılış rehberi (kullanıcı isteği 11.11.2026; 22.12.2026'da yeniden düzenlendi).

Pencerenin üstüne yarı saydam bir katman çizer: anlatılan bölge parlak bir çerçeveyle öne çıkar,
gerisi kararır ve o bölgeyi gösteren bir baloncuk açıklama verir. İki bölümdür:

* **A** (ilk açılışta hemen): karşılama → dilekçe → klasör → Analiz Et. Dosya adımları seçim yapılınca
  kendiliğinden ilerler; analiz başlatılınca bölüm tamamlanır.
* **B** (ilk analiz bitip soru ve ilerleme pencereleri kapandıktan sonra, bir kez): sonuç ekranı.

Her adımda "Atla" (ve Esc) rehberi kalıcı olarak bitirir; "?" düğmesi yeniden açar. Yapay zekâ
bileşenlerinin indirilmesi rehberi bekletmez.

Katman, vurgulanan bölgede fare/sürükle-bırak olaylarını ALTTAKİ bileşene geçirir (maske ile);
böylece kullanıcı rehber açıkken dilekçeyi seçebilir ya da sürükleyebilir.
Adım, bölüm ve tamamlanma bilgisi `src/ayarlar.py` (ayarlar.json) içinde tutulur.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QRegion, QShortcut
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from src import ayarlar
from src.ui import style

log = logging.getLogger(__name__)

KARARTMA = QColor(12, 12, 12, 175)
DOLGU = 8              # vurgu çerçevesinin bileşenden taşma payı (px)
BALON_EN = 340
BALON_ARALIK = 22      # baloncuk ile vurgu arasındaki boşluk
KOSUL_ARALIGI_MS = 250


@dataclass(frozen=True)
class Adim:
    """Tek rehber adımı. `hedef` None ise baloncuk ortada durur (karşılama)."""

    baslik: str
    metin: str
    hedef: Optional[Callable[[], object]] = None   # QWidget ya da pencere koordinatında QRect döndürür
    yer: str = "sag"                                # baloncuğun tercih edilen yanı: sag/sol/ust/alt
    kosul: Optional[Callable[[], bool]] = None     # sağlanmadan "İleri" kapalı; sağlanınca kendiliğinden ilerler
    dugme: str = "İleri ›"


KARSILAMA_METNI = "Dilekçe eklerini birlikte hazırlayalım. Önce dilekçeyi ve ek belgeleri seçeceğiz."


def karsilama_metni(yz_gb: Optional[int] = None) -> str:
    """Bileşen indirilecekse boyutu karşılamada söylenir (habersiz indirme olmaz)."""
    if yz_gb is None:
        return KARSILAMA_METNI
    return ("Dilekçe eklerini birlikte hazırlayalım. Yapay zekâ bileşenleri (yaklaşık "
            f"{yz_gb} GB) bu sırada arka planda inecek; beklemeden çalışabilirsiniz.")


def adimlar_a(win) -> list[Adim]:
    """A bölümü: karşılama + dosyalar + analiz."""
    ctl = win.ctl
    return [
        Adim("EKLE'ye hoş geldiniz", KARSILAMA_METNI, dugme="Başlayalım"),
        Adim("Dilekçeyi seçin",
             "Dilekçeyi buraya <b>sürükleyin</b> ya da <b>“Dilekçe Seç…”</b>e tıklayın. Word, PDF, "
             "UYAP (.udf), RTF ve ODT olur.",
             lambda: win.left.petition_card, "sag", lambda: bool(ctl.petition)),
        Adim("Ek belgeler klasörünü seçin",
             "Müvekkilden gelen belgelerin klasörünü seçin. Alt klasörler, ZIP, e-posta ve taramalar da okunur.",
             lambda: win.left.folder_card, "sag", lambda: bool(ctl.client_folder)),
        Adim("Analizi başlatın",
             "<b>“Analiz Et”</b>e basın. Her şey bu bilgisayarda yapılır, hiçbir belge dışarı çıkmaz.",
             lambda: win.left.analyze_btn, "sag", lambda: bool(ctl.ready)),
    ]


def adimlar_b(win) -> list[Adim]:
    """B bölümü: sonuç ekranı."""

    def guven_sutunu():
        from src.ui.widgets.match_tree import C_CONF

        t = win.tree
        if not t.isVisible():
            return t
        bas = t.header()
        sol = t.viewport().mapTo(win, t.viewport().rect().topLeft()).x() + bas.sectionViewportPosition(C_CONF)
        ust = t.mapTo(win, t.rect().topLeft()).y()
        return QRect(sol, ust, bas.sectionSize(C_CONF), t.height())

    def ozet():
        a, b = win.kpi_annex, win.kpi_translate
        return QRect(a.mapTo(win, a.rect().topLeft()), b.mapTo(win, b.rect().bottomRight()))

    def disa_aktar():
        """Çıktı seçenekleri + altındaki “Ek Dosyalarını Oluştur” düğmesi birlikte."""
        a, b = win.export_scroll, win.export_panel.btn
        r = QRect(a.mapTo(win, a.rect().topLeft()), a.size())
        if b.isVisible():
            r = r.united(QRect(b.mapTo(win, b.rect().topLeft()), b.size()))
        return r

    return [
        Adim("Bir bakışta özet",
             "Bulunan ekler, bağlanan ve açıkta kalan belgeler burada sayılır.", ozet, "alt"),
        Adim("Eşleşmeler",
             "Her başlık bir ek, altındakiler o eke bağlanan belgeler. Tıklayınca belge sağda açılır; "
             "<b>sürükleyerek</b> sıralar ya da taşırsınız.", lambda: win.tree, "sag"),
        Adim("Güven düzeyi",
             "<b>Kesin</b> açıkça uyuyor, <b>Muhtemel</b> için bir göz atın. <b>Kontrol edin</b>: kanıt "
             "zayıf, yanlışsa değiştirin.", guven_sutunu, "sag"),
        Adim("Açıkta kalan belgeler",
             "Dilekçede adı geçmeyen belgeler burada durur. Bir eke <b>sürükleyin</b> ya da "
             "“Yeni Ek Olarak Ekle” deyin.", lambda: win.drawer, "ust"),
        Adim("UYAP'a hazırlayın",
             "Kontrol bitince ek dosyalarını buradan oluşturun. Damga ve sıkıştırma kendiliğinden yapılır.",
             disa_aktar, "sol", dugme="Bitir"),
    ]


def baslangic_adimi(liste: list[Adim], kayitli: int) -> int:
    """Kaldığı yerden sürme: kayıtlı adımdan önceki ilk SAĞLANMAMIŞ koşullu adıma döner."""
    kayitli = max(0, min(int(kayitli or 0), len(liste) - 1))
    for i in range(kayitli):
        kosul = liste[i].kosul
        if kosul is not None and not kosul():
            return i
    return kayitli


def kayitli_durum(durum: Optional[dict] = None) -> tuple[str, int]:
    """Kayıtlı (bölüm, adım). Eski tek bölümlü kayıtta 4–8. adımlar sonuç ekranıydı → B bölümü."""
    durum = ayarlar.oku() if durum is None else durum
    try:
        adim = max(0, int(durum.get("rehber_adim") or 0))
    except (TypeError, ValueError):
        adim = 0
    if durum.get("rehber_bolum") == "b":
        return "b", adim
    return ("b", adim - 4) if adim >= 4 else ("a", adim)


class _Balon(QFrame):
    """Rehber baloncuğu: adım sayacı, başlık, açıklama, Geri / Atla / İleri."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("rehberBalon")
        self.setFixedWidth(BALON_EN)
        self.setStyleSheet(style.mac_olcek(
            f"QFrame#rehberBalon {{ background: {style.SURFACE}; border-radius: 14px; }}"
            f"QLabel {{ background: transparent; color: {style.TEXT}; }}"
            f"QLabel#rehberSayac {{ color: {style.MUTED}; font-size: 8pt; font-weight: 600; }}"
            f"QLabel#rehberNokta {{ color: {style.MUTED}; font-size: 8pt; letter-spacing: 2px; }}"
            "QLabel#rehberBaslik { font-size: 12pt; font-weight: 700; }"
            "QLabel#rehberMetin { font-size: 10pt; }"
            f"QPushButton#rehberIleri {{ background: {style.ACCENT}; color: white; border: none;"
            " border-radius: 8px; padding: 7px 18px; font-weight: 600; min-width: 96px; }"
            f"QPushButton#rehberIleri:disabled {{ background: {style.BORDER_STRONG}; color: {style.MUTED}; }}"
            f"QPushButton#rehberGeri, QPushButton#rehberAtla {{ background: transparent; color: {style.MUTED};"
            " border: none; padding: 7px 6px; }"
            f"QPushButton#rehberGeri:hover, QPushButton#rehberAtla:hover {{ color: {style.TEXT}; }}"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)
        ust = QHBoxLayout()
        self.sayac = QLabel()
        self.sayac.setObjectName("rehberSayac")
        self.noktalar = QLabel()
        self.noktalar.setObjectName("rehberNokta")
        self.noktalar.setTextFormat(Qt.TextFormat.RichText)
        ust.addWidget(self.sayac)
        ust.addStretch(1)
        ust.addWidget(self.noktalar)
        lay.addLayout(ust)
        self.baslik = QLabel()
        self.baslik.setObjectName("rehberBaslik")
        self.baslik.setWordWrap(True)
        lay.addWidget(self.baslik)
        self.metin = QLabel()
        self.metin.setObjectName("rehberMetin")
        self.metin.setWordWrap(True)
        self.metin.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.metin)
        alt = QHBoxLayout()
        self.geri = QPushButton("‹ Geri")
        self.geri.setObjectName("rehberGeri")
        self.geri.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ileri = QPushButton()
        self.ileri.setObjectName("rehberIleri")
        self.ileri.setCursor(Qt.CursorShape.PointingHandCursor)
        self.atla = QPushButton("Atla")
        self.atla.setObjectName("rehberAtla")
        self.atla.setCursor(Qt.CursorShape.PointingHandCursor)
        self.atla.setToolTip("Rehberi kapat (Esc). “?” düğmesiyle yeniden açabilirsiniz.")
        alt.addWidget(self.geri)
        alt.addStretch(1)
        alt.addWidget(self.atla)
        alt.addWidget(self.ileri)
        lay.addSpacing(4)
        lay.addLayout(alt)


class RehberKatmani(QWidget):
    """Ana pencerenin üstündeki rehber katmanı. `baslat()` ile açılır; son adım ya da "Atla" kapatır."""

    def __init__(self, win, liste: Optional[list[Adim]] = None, kalici: bool = True, bolum: str = "a") -> None:
        super().__init__(win)
        self.win = win
        self.bolum = bolum
        self.yz_gb: Optional[int] = None      # karşılamada söylenen indirme boyutu
        self.karsilama_gecildi: Optional[Callable[[], None]] = None   # boyut söylendiyse indirmeyi başlatır
        self.adimlar = liste if liste is not None else (adimlar_b(win) if bolum == "b" else adimlar_a(win))
        self.kalici = kalici             # False → ayarlar.json'a yazılmaz (testler / önizleme)
        self.sira = 0
        self._delik: Optional[QRectF] = None
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.balon = _Balon(self)
        self.balon.geri.clicked.connect(self.geri)
        self.balon.ileri.clicked.connect(self.ileri)
        self.balon.atla.clicked.connect(self.atla)
        self._esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)     # odak katmanda olmasa da çalışır
        self._esc.activated.connect(self.atla)
        self._zamanlayici = QTimer(self)
        self._zamanlayici.setInterval(KOSUL_ARALIGI_MS)
        self._zamanlayici.timeout.connect(self._denetle)
        win.installEventFilter(self)
        self.hide()

    # ------------------------------------------------------------------ yaşam döngüsü
    def baslat(self, sira: int = 0) -> None:
        self.sira = max(0, min(sira, len(self.adimlar) - 1))
        self.setGeometry(self.win.rect())
        self.show()
        self.raise_()
        self._goster()
        self._zamanlayici.start()

    def yz_bildir(self, gb: int) -> bool:
        """Karşılama adımındaysa indirme boyutunu metne ekler; eklenebildiyse True."""
        if self.bolum != "a" or self.sira != 0 or not self.isVisible():
            return False
        self.yz_gb = int(gb)
        self._goster()
        return True

    def bitir(self, atlandi: bool = False) -> None:
        self._karsilamayi_gec()
        self._zamanlayici.stop()
        self._esc.setEnabled(False)
        self.hide()
        self._kaydet(bitti=atlandi or self.bolum == "b", a_tamam=not atlandi and self.bolum == "a")
        self.deleteLater()

    def atla(self) -> None:
        """Rehberi kalıcı olarak bitirir ("Atla" / Esc)."""
        if self.isVisible():
            self.bitir(atlandi=True)

    def _karsilamayi_gec(self) -> None:
        if self.yz_gb is None:
            return
        geri_cagri, self.karsilama_gecildi = self.karsilama_gecildi, None
        if geri_cagri is not None:
            try:
                geri_cagri()
            except Exception:                  # noqa: BLE001 — geri çağrı hatası arayüzü düşürmemeli
                log.warning("Rehber karşılama geri çağrısı başarısız", exc_info=True)

    @property
    def acik(self) -> bool:
        return self.isVisible()

    def _kaydet(self, bitti: bool = False, a_tamam: bool = False) -> None:
        if not self.kalici:
            return
        try:
            ayarlar.yaz("rehber_adim", 0 if (bitti or a_tamam) else self.sira)
            ayarlar.yaz("rehber_bolum", "b" if (a_tamam or (self.bolum == "b" and not bitti)) else "")
            if bitti:
                ayarlar.yaz("rehber_bitti", True)
        except OSError:
            log.warning("Rehber durumu kaydedilemedi", exc_info=True)

    # ------------------------------------------------------------------ gezinme
    def ileri(self) -> None:
        adim = self.adimlar[self.sira]
        if adim.kosul is not None and not adim.kosul():
            return
        if self.sira >= len(self.adimlar) - 1:
            self.bitir()
            return
        self._karsilamayi_gec()
        self.sira += 1
        self._kaydet()
        self._goster()

    def geri(self) -> None:
        if self.sira > 0:
            self.sira -= 1
            self._kaydet()
            self._goster()

    def _denetle(self) -> None:
        """Koşullu adım sağlandıysa kendiliğinden ilerler; konum değişimlerini izler."""
        if not self.isVisible():
            return
        adim = self.adimlar[self.sira]
        if adim.kosul is not None and adim.kosul():
            self.ileri()
            return
        self._yerlestir()

    # ------------------------------------------------------------------ çizim / yerleşim
    def _goster(self) -> None:
        adim = self.adimlar[self.sira]
        b = self.balon
        # Sayaç bölüm içidir; A'da karşılama sayılmaz.
        ilk = 1 if self.bolum == "a" else 0
        toplam = len(self.adimlar) - ilk
        no = self.sira + 1 - ilk
        b.sayac.setText(f"{no}/{toplam}" if no else "")
        b.noktalar.setText("".join(
            f"<span style='color:{style.ACCENT if i <= no else style.BORDER_STRONG}'>●</span>"
            for i in range(1, toplam + 1)) if no else "")
        b.sayac.setVisible(bool(no))
        b.noktalar.setVisible(bool(no))
        b.baslik.setText(adim.baslik)
        metin = karsilama_metni(self.yz_gb) if adim.metin == KARSILAMA_METNI else adim.metin
        b.metin.setText(f"<div style='line-height:135%'>{metin}</div>")
        b.ileri.setText(adim.dugme)
        b.ileri.setEnabled(adim.kosul is None or adim.kosul())
        b.geri.setVisible(no > 1)
        self._hedefi_gorunur_yap()
        self._yerlestir()

    def _hedefi_gorunur_yap(self) -> None:
        """Hedef bir kaydırma alanının içindeyse (küçük ekranda sol sütun kaydırılır) görünür bölgeye getirir."""
        from PyQt6.QtWidgets import QScrollArea

        adim = self.adimlar[self.sira]
        if adim.hedef is None:
            return
        try:
            hedef = adim.hedef()
        except Exception:                      # noqa: BLE001
            return
        if not isinstance(hedef, QWidget):
            return
        p = hedef.parentWidget()
        while p is not None and p is not self.win:
            if isinstance(p, QScrollArea) and p.widget() is not None and p.widget().isAncestorOf(hedef):
                p.ensureWidgetVisible(hedef, 0, 12)
            p = p.parentWidget()

    def _hedef_alani(self) -> Optional[QRectF]:
        adim = self.adimlar[self.sira]
        if adim.hedef is None:
            return None
        try:
            hedef = adim.hedef()
        except Exception:                      # noqa: BLE001 — rehber hiçbir koşulda pencereyi düşürmemeli
            log.debug("Rehber hedefi bulunamadı", exc_info=True)
            return None
        if isinstance(hedef, QRect):
            r = hedef
        elif isinstance(hedef, QWidget) and hedef.isVisible():
            r = QRect(hedef.mapTo(self.win, hedef.rect().topLeft()), hedef.size())
        else:
            return None
        return QRectF(r).adjusted(-DOLGU, -DOLGU, DOLGU, DOLGU)

    def _yerlestir(self) -> None:
        if self.geometry() != self.win.rect():
            self.setGeometry(self.win.rect())
        delik = self._hedef_alani()
        en, boy = self.width(), self.height()
        bw = self.balon.width()
        bh = self.balon.layout().totalHeightForWidth(bw)   # sarılan metne göre gerçek yükseklik
        if delik is None:
            x, y = (en - bw) / 2, (boy - bh) / 2
        else:
            yer = self.adimlar[self.sira].yer
            adaylar = {
                "sag": (delik.right() + BALON_ARALIK, delik.top()),
                "sol": (delik.left() - BALON_ARALIK - bw, delik.top()),
                "alt": (delik.left(), delik.bottom() + BALON_ARALIK),
                "ust": (delik.left(), delik.top() - BALON_ARALIK - bh),
            }
            x, y = adaylar.get(yer, adaylar["sag"])
            # Sığmazsa karşı yana geç (ör. dar pencerede sağ yerine sol).
            if yer == "sag" and x + bw > en - 12:
                x = delik.left() - BALON_ARALIK - bw
            if yer == "ust" and y < 12:
                y = delik.bottom() + BALON_ARALIK
            if yer == "alt" and y + bh > boy - 12:
                y = delik.top() - BALON_ARALIK - bh
        x = max(12, min(x, en - bw - 12))
        y = max(12, min(y, boy - bh - 12))
        self.balon.setGeometry(int(x), int(y), bw, bh)
        if delik != self._delik:
            self._delik = delik
            # Vurgulanan bölge fare/sürükle-bırak için ALTTAKİ bileşene açık kalır.
            bolge = QRegion(self.rect())
            if delik is not None:
                yol = QPainterPath()
                yol.addRoundedRect(delik, 12, 12)
                bolge = bolge.subtracted(QRegion(yol.toFillPolygon().toPolygon()))
            self.setMask(bolge)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tum = QPainterPath()
        tum.addRect(QRectF(self.rect()))
        delik = self._delik
        if delik is not None:
            d = QPainterPath()
            d.addRoundedRect(delik, 12, 12)
            tum = tum.subtracted(d)
        p.fillPath(tum, KARARTMA)
        if delik is not None:
            p.setBrush(Qt.BrushStyle.NoBrush)
            for kalinlik, alfa in ((10, 40), (6, 70), (2.5, 255)):
                p.setPen(QPen(QColor(255, 255, 255, alfa), kalinlik))
                p.drawRoundedRect(delik, 12, 12)
            self._ok_ciz(p, delik)

    def _ok_ciz(self, p: QPainter, delik: QRectF) -> None:
        """Baloncuktan vurguya doğru küçük üçgen."""
        b = QRectF(self.balon.geometry())
        uc = QPainterPath()
        if b.left() >= delik.right():                       # baloncuk sağda
            y = max(b.top() + 20, min(delik.center().y(), b.bottom() - 20))
            uc.moveTo(b.left(), y - 9); uc.lineTo(b.left() - 11, y); uc.lineTo(b.left(), y + 9)
        elif b.right() <= delik.left():                     # solda
            y = max(b.top() + 20, min(delik.center().y(), b.bottom() - 20))
            uc.moveTo(b.right(), y - 9); uc.lineTo(b.right() + 11, y); uc.lineTo(b.right(), y + 9)
        elif b.bottom() <= delik.top():                     # üstte
            x = max(b.left() + 24, min(delik.center().x(), b.right() - 24))
            uc.moveTo(x - 9, b.bottom()); uc.lineTo(x, b.bottom() + 11); uc.lineTo(x + 9, b.bottom())
        elif b.top() >= delik.bottom():                     # altta
            x = max(b.left() + 24, min(delik.center().x(), b.right() - 24))
            uc.moveTo(x - 9, b.top()); uc.lineTo(x, b.top() - 11); uc.lineTo(x + 9, b.top())
        else:
            return
        uc.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(style.SURFACE))
        p.drawPath(uc)

    # ------------------------------------------------------------------ pencere olayları
    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        # Pencere yok edilirken Python alanları Qt nesnesinden önce silinebilir; buradaki hata süreci düşürür.
        win = getattr(self, "win", None)
        if win is not None and obj is win and e.type() in (QEvent.Type.Resize, QEvent.Type.Show,
                                                           QEvent.Type.WindowStateChange):
            if self.isVisible():
                QTimer.singleShot(0, self._yerlestir)
        return False

    def mousePressEvent(self, e) -> None:  # noqa: N802
        e.accept()                       # karartılmış alana tıklama hiçbir şey yapmaz

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Right):
            self.ileri()
        elif e.key() == Qt.Key.Key_Left:
            self.geri()
        elif e.key() == Qt.Key.Key_Escape:
            self.atla()
        else:
            e.accept()


def gerekiyorsa_baslat(win) -> Optional[RehberKatmani]:
    """İlk açılışta (rehber bitmediyse) sıradaki bölümü kaldığı adımdan başlatır; B analiz sonucu ister."""
    durum = ayarlar.oku()
    if durum.get("rehber_bitti") is True:
        return None
    bolum, adim = kayitli_durum(durum)
    if bolum == "b" and not win.ctl.ready:
        return None
    katman = RehberKatmani(win, bolum=bolum)
    katman.baslat(baslangic_adimi(katman.adimlar, adim))
    return katman


def yeniden_baslat(win) -> RehberKatmani:
    """Kullanıcı isteğiyle rehber: analiz sonucu varsa sonuç bölümü, yoksa dosya seçme bölümü, baştan."""
    katman = RehberKatmani(win, bolum="b" if win.ctl.ready else "a")
    katman.baslat(0)
    return katman
