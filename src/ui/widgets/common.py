"""Ortak küçük bileşenler: (i) bilgi simgesi, özet kartı, adım simgesi (dönen halka / tik / çarpı)."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Iterable, Optional

from PyQt6.QtCore import QMimeData, QPointF, QRectF, QStandardPaths, Qt, QTimer
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QFrame, QGridLayout, QLabel, QWidget

from src import ayarlar
from src.plat.dosya import erisim_yolu
from src.ui import style

#: Klasör varlık denetiminin süre sınırı: kopmuş ağ klasörü programı bekletmesin.
KLASOR_DENETIM_SN = 1.5

# KUSUR-21b (SIRA3F F4) / KUSUR-26 (SIRA3G G2): sürükleme sırasında otomatik kaydırma.
# İmleç viewport kenarına bu kadar yaklaşınca kaydırma başlar. Kaydırma PİKSEL birimlidir
# (görünümler `ScrollPerPixel`; eskiden `ScrollPerItem` idi ve 24 „birim“ ≈ 18 satır atlıyordu).
# Tek olayda en çok `KENAR_SATIR_EN_COK` satır kaydırılır; imleç kenar bölgesinde kaldıkça
# `QTimer` (~40 ms) ile tekrarlanır — böylece uzak eke bırakma doğru satıra düşer.
KENAR_ESIK = 24
KENAR_SATIR_EN_COK = 1        # tek olay/tikte en çok kaydırılacak SATIR sayısı
KENAR_TIK_MS = 40             # sürekli kaydırma aralığı
KENAR_EN_YAVAS = 0.25         # eşik sınırındaki hız oranı (tam derinlikte 1.0)


def _kenar_zamanlayici(view) -> QTimer:
    """Kenar kaydırma zamanlayıcısı (view'a bir kez bağlanır; view yıkılınca birlikte gider)."""
    t = getattr(view, "_kenar_zamanlayici", None)
    if t is None:
        t = QTimer(view)
        t.setInterval(KENAR_TIK_MS)
        t.timeout.connect(lambda: _kenar_tik(view))
        view._kenar_zamanlayici = t
    return t


def _satir_yuksekligi(view) -> int:
    """Görünümdeki bir satırın piksel yüksekliği (satır/olay sınırı bundan hesaplanır)."""
    try:
        h = int(view.sizeHintForRow(0))
    except (AttributeError, TypeError, RuntimeError):   # satır yok / desteklenmiyor
        h = 0
    if h <= 0:
        h = view.fontMetrics().height() + 10
    return max(h, 8)


def _kenar_hedefi(view, y: float) -> Optional[tuple[int, float]]:
    """İmleç kenar bölgesindeyse ``(yön, derinlik 0..1)``; orta bölgede ``None``."""
    try:
        bar = view.verticalScrollBar()
    except AttributeError:
        return None
    if bar is None:
        return None
    yukseklik = view.viewport().height()
    if yukseklik <= 2 * KENAR_ESIK:      # çok küçük alanda kenar bölgeleri çakışır: kaydırma yok
        return None
    y = float(y)
    if y <= KENAR_ESIK:
        yon, mesafe = -1, max(y, 0.0)
    elif y >= yukseklik - KENAR_ESIK:
        yon, mesafe = 1, max(yukseklik - y, 0.0)
    else:
        return None
    return yon, min(1.0, max(0.0, 1.0 - mesafe / KENAR_ESIK))


def _kenar_adimi(view, y: float) -> int:
    """Bir adımda kaydırılacak piksel: kenara yaklaştıkça hızlanır, 2 satırı AŞMAZ."""
    hedef = _kenar_hedefi(view, y)
    if hedef is None:
        return 0
    yon, derinlik = hedef
    satir = _satir_yuksekligi(view)
    hiz = KENAR_EN_YAVAS + (1.0 - KENAR_EN_YAVAS) * derinlik
    adim = int(round(satir * KENAR_SATIR_EN_COK * hiz))
    adim = max(1, min(adim, satir * KENAR_SATIR_EN_COK))
    return yon * adim


def _kenar_uygula(view, y: float) -> int:
    """Adımı kaydırma çubuğuna uygular; döner: gerçekten kaydırılan piksel."""
    adim = _kenar_adimi(view, y)
    if adim == 0:
        return 0
    bar = view.verticalScrollBar()
    once = bar.value()
    bar.setValue(once + adim)
    return abs(bar.value() - once)


def _kenar_tik(view) -> None:
    """Zamanlayıcı tiki: imleç hâlâ kenarda ise bir adım daha kaydırır."""
    y = getattr(view, "_kenar_y", None)
    if y is None or _kenar_hedefi(view, y) is None:
        kenar_kaydirmayi_durdur(view)
        return
    if _kenar_uygula(view, y) == 0:      # çubuğun ucu: boşuna zamanlayıcı çalıştırma
        kenar_kaydirmayi_durdur(view)


def kenar_kaydirmayi_durdur(view) -> None:
    """Kenar kaydırmayı durdurur (kenardan çıkınca, bırakınca, `dragLeave`'de)."""
    t = getattr(view, "_kenar_zamanlayici", None)
    if t is not None:
        t.stop()
    if hasattr(view, "_kenar_y"):
        view._kenar_y = None


def kenar_otomatik_kaydir(view, y: Optional[float]) -> int:
    """Sürükleme sırasında imleç dikey kenara yaklaştığında kaydırma çubuğunu kaydırır.

    Kenara yaklaştıkça adım büyür (hız artan); orta bölgede kaydırma olmaz ve sürekli
    kaydırma (zamanlayıcı) durdurulur. Tek olayda en çok ``KENAR_SATIR_EN_COK`` satır
    kaydırılır; imleç kenarda kaldıkça ``QTimer`` tekrarlar (KUSUR-26). ``view`` bir
    ``QAbstractItemView``/``QAbstractScrollArea`` olmalı. Döner: kaydırılan piksel (0 → yok).
    """
    if y is None:
        kenar_kaydirmayi_durdur(view)
        return 0
    if _kenar_hedefi(view, y) is None:      # orta bölge: kaydırma yok, zamanlayıcı dursun
        kenar_kaydirmayi_durdur(view)
        return 0
    zamanlayici = _kenar_zamanlayici(view)
    view._kenar_y = float(y)
    zamanlayici.start()
    kaydirilan = _kenar_uygula(view, y)
    if kaydirilan == 0:                     # çubuk sınırda: zamanlayıcıyı boşuna çalıştırma
        kenar_kaydirmayi_durdur(view)
    return kaydirilan


# SIRA3E E1/E2: Açıkta Kalan Belgeler çekmecesinden ek ağacına sürükle-bırak paketi.
# Paket, çekmece satırlarının (document_id, segment_id | None) kimliklerini görünüm sırasıyla taşır.
MIME_UNMATCHED = "application/x-ekle-unmatched"


def unmatched_mime_verisi(ogeler: Iterable[tuple[str, Optional[str]]]) -> QMimeData:
    """[(belge kimliği, parça kimliği | None)] → çekmece sürükleme paketi (JSON, UTF-8)."""
    veri = [{"document_id": str(d), "segment_id": (str(s) if s is not None else None)} for d, s in ogeler]
    md = QMimeData()
    md.setData(MIME_UNMATCHED, json.dumps(veri, ensure_ascii=False).encode("utf-8"))
    return md


def unmatched_mime_coz(md: Optional[QMimeData]) -> list[tuple[str, Optional[str]]]:
    """Çekmece sürükleme paketini çözer; paket yoksa/bozuksa boş liste (çökme yok)."""
    if md is None or not md.hasFormat(MIME_UNMATCHED):
        return []
    try:
        veri = json.loads(bytes(md.data(MIME_UNMATCHED)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):     # bozuk paket: sessizce yok sayılır
        return []
    if not isinstance(veri, list):
        return []
    out: list[tuple[str, Optional[str]]] = []
    for x in veri:
        if not isinstance(x, dict) or not x.get("document_id"):
            continue
        seg = x.get("segment_id")
        out.append((str(x["document_id"]), str(seg) if seg is not None else None))
    return out


# SIRA3H H4 (3.B(d)): TERS yön — ek ağacındaki BELGE satırları çekmeceye sürüklenip bırakılınca
# eşleşme kaldırılır (belge yeniden "açıkta kalan" olur). Paket yalnız belge satırlarının
# EŞLEŞME kimliklerini taşır; ek başlık satırları pakete hiç girmez (yalnız belgeler taşınır).
MIME_MATCH = "application/x-ekle-match"


def match_mime_ekle(md: QMimeData, match_ids: Iterable[str]) -> None:
    """Var olan sürükleme paketine belge (eşleşme) kimliklerini ekler (JSON, UTF-8)."""
    veri = [str(m) for m in (match_ids or []) if m]
    md.setData(MIME_MATCH, json.dumps(veri, ensure_ascii=False).encode("utf-8"))


def match_mime_verisi(match_ids: Iterable[str]) -> QMimeData:
    """Yalnız belge kimliklerini taşıyan sürükleme paketi (ağaçtan çekmeceye)."""
    md = QMimeData()
    match_mime_ekle(md, match_ids)
    return md


def match_mime_coz(md: Optional[QMimeData]) -> list[str]:
    """Belge kimliği paketini çözer; paket yoksa/bozuksa boş liste (çökme yok)."""
    if md is None or not md.hasFormat(MIME_MATCH):
        return []
    try:
        veri = json.loads(bytes(md.data(MIME_MATCH)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):     # bozuk paket: sessizce yok sayılır
        return []
    if not isinstance(veri, list):
        return []
    return [str(x) for x in veri if isinstance(x, (str, int)) and str(x)]


def tip_html(title: str, body: str) -> str:
    """Okunaklı, sarılı ipucu metni (QToolTip zengin metin)."""
    return (f"<div style='width:270px'><b>{title}</b><br>"
            f"<span style='color:#4A5260'>{body}</span></div>")


# SIRA3H H7 (3.B(g)): "Büyüt" düğmesinin BÜYÜTEÇ simgesi. Emoji/yazı tipi bağımlı simgeler ve
# `QStyle` standart simgeleri (eskiden `SP_TitleBarMaxButton`) platforma/temaya göre boş ya da
# bambaşka bir şekil (kare) çizilebiliyor. Bu simge QPainter ile ÇİZİLİR (daire halkası + 45°
# sap): yazı tipinden bağımsız, her ortamda aynı görünür ve yüksek DPI'da da keskindir.
BUYUT_IKON_BOY = 20           # düğmede varsayılan simge kutusu (px)


def buyut_ikon_pikselleri(boy: int = BUYUT_IKON_BOY, renk: Optional[str] = None) -> QPixmap:
    """Büyüteç (daire + çapraz sap) pikselini çizer; `boy` px kare, arka plan saydam."""
    renk = renk or style.ACCENT_DARK
    boy = max(int(boy), 8)
    pm = QPixmap(boy, boy)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        olcek = boy / float(BUYUT_IKON_BOY)                    # 20 px'lik tasarımdan ölçekle
        merkez = QPointF(8.5 * olcek, 8.5 * olcek)             # halka sol üstte
        yaricap = 5.5 * olcek
        pen = QPen(QColor(renk), max(1.4, 2.1 * olcek))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(merkez, yaricap, yaricap)
        # Sap: halkanın sağ alt kenarından 45° dışa (köşegene yakın, sağ üst köşe boş kalır).
        k = yaricap * 0.7071
        bas = QPointF(merkez.x() + k, merkez.y() + k)
        uc = QPointF(bas.x() + 5.0 * olcek, bas.y() + 5.0 * olcek)
        sap = QPen(QColor(renk), max(1.6, 2.6 * olcek))
        sap.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(sap)
        p.drawLine(bas, uc)
    finally:
        p.end()
    return pm


def buyut_ikonu(renk: Optional[str] = None) -> QIcon:
    """Büyüteç simgesi (`QIcon`); birkaç boy için çizilir ki ölçekte bulanıklaşmasın."""
    ikon = QIcon()
    for boy in (16, 20, 24, 32, 40):
        ikon.addPixmap(buyut_ikon_pikselleri(boy, renk))
    return ikon


class InfoIcon(QLabel):
    """Üzerine gelince açıklama gösteren küçük (i) simgesi."""

    def __init__(self, title: str, body: str, parent=None) -> None:
        super().__init__("i", parent)
        self.setObjectName("info")
        self.setFixedSize(16, 16)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setToolTip(tip_html(title, body))
        self.setToolTipDuration(30000)


class KpiCard(QFrame):
    """Pastel zeminli özet kartı: başlık, büyük sayı, alt açıklama."""

    def __init__(self, title: str, sub: str = "", color: str = style.CARD, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("kpi")
        self.setStyleSheet(f"QFrame#kpi {{ background: {color}; }}")
        lay = QGridLayout(self)
        self.title = QLabel(title)
        self.title.setObjectName("kpiTitle")
        self.value = QLabel("—")
        self.value.setObjectName("kpiValue")
        self.sub = QLabel(sub)
        self.sub.setObjectName("kpiSub")
        self.yogun: Optional[bool] = None
        self.set_yogun(False)

    def set_yogun(self, yogun: bool) -> None:
        """Alçak pencere: büyük sayı solda, başlık ve açıklama yanında iki satır (metin kaybolmaz)."""
        if yogun == self.yogun:
            return
        self.yogun = yogun
        lay = self.layout()
        for w in (self.title, self.value, self.sub):
            lay.removeWidget(w)
        if yogun:
            lay.setContentsMargins(14, 5, 10, 5)
            lay.setHorizontalSpacing(10)
            lay.setVerticalSpacing(0)
            lay.addWidget(self.value, 0, 0, 2, 1)
            lay.addWidget(self.title, 0, 1)
            lay.addWidget(self.sub, 1, 1)
            lay.setColumnStretch(0, 0)
            lay.setColumnStretch(1, 1)
        else:
            lay.setContentsMargins(18, 14, 18, 14)
            lay.setVerticalSpacing(2)
            lay.addWidget(self.title, 0, 0)
            lay.addWidget(self.value, 1, 0)
            lay.addWidget(self.sub, 2, 0)
            lay.setColumnStretch(0, 1)
            lay.setColumnStretch(1, 0)
        self.setMinimumHeight(0 if yogun else 92)
        self.value.setProperty("yogun", yogun)
        self.value.style().unpolish(self.value)
        self.value.style().polish(self.value)

    def set(self, value, sub: str | None = None) -> None:
        self.value.setText(str(value))
        if sub is not None:
            self.sub.setText(sub)


class StepIcon(QWidget):
    """Adım durumu simgesi: bekliyor (gri halka), sürüyor (dönen yay), bitti (yeşil tik), hata (kırmızı çarpı)."""

    PENDING, ACTIVE, DONE, FAILED = "pending", "active", "done", "failed"

    def __init__(self, size: int = 22, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.state = self.PENDING
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        self.state = state
        if state == self.ACTIVE:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(2.5, 2.5, self.width() - 5, self.height() - 5)
        if self.state == self.PENDING:
            p.setPen(QPen(QColor("#D5D9E0"), 2))
            p.drawEllipse(r)
        elif self.state == self.ACTIVE:
            p.setPen(QPen(QColor(style.BORDER_STRONG), 2.6))
            p.drawEllipse(r)
            pen = QPen(QColor(style.ACCENT), 2.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(r, int(-self._angle * 16), int(100 * 16))
        else:
            ok = self.state == self.DONE
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(style.GREEN if ok else style.BADGE_RED))
            p.drawEllipse(r)
            pen = QPen(QColor("white"), 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            w, h = self.width(), self.height()
            if ok:
                p.drawLine(int(w * 0.30), int(h * 0.52), int(w * 0.45), int(h * 0.66))
                p.drawLine(int(w * 0.45), int(h * 0.66), int(w * 0.71), int(h * 0.37))
            else:
                p.drawLine(int(w * 0.36), int(h * 0.36), int(w * 0.64), int(h * 0.64))
                p.drawLine(int(w * 0.64), int(h * 0.36), int(w * 0.36), int(h * 0.64))
        p.end()


# --------------------------------------------------------------------------- #
# Seçme pencerelerinin başlangıç klasörü
# --------------------------------------------------------------------------- #
def _klasor_var_mi(yol: str) -> bool:
    """Klasör duruyor mu? Ayrı iş parçacığında, süre sınırlı; yanıt gelmezse "yok" sayılır."""
    sonuc: list[bool] = []

    def denetle() -> None:
        try:
            sonuc.append(os.path.isdir(erisim_yolu(Path(yol))))
        except (OSError, ValueError):
            sonuc.append(False)

    isci = threading.Thread(target=denetle, daemon=True)
    isci.start()
    isci.join(KLASOR_DENETIM_SN)
    return bool(sonuc and sonuc[0])


def baslangic_klasoru(oncelikli=None) -> str:
    """Sırayla: ``oncelikli`` klasör, en son kullanılan klasör, Belgeler."""
    for aday in (oncelikli, ayarlar.son_klasor()):
        if aday and _klasor_var_mi(str(aday)):
            return str(aday)
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


def klasoru_hatirla(klasor) -> None:
    """Seçilen klasörü saklar; yazılamazsa seçim yine de sürer."""
    try:
        ayarlar.yaz("son_klasor", str(klasor))
    except OSError:
        logging.getLogger("ekle.ui").warning("Son klasör kaydedilemedi", exc_info=True)
