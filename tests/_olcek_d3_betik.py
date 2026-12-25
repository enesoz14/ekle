"""D3 ölçek denetimi — ALT SÜREÇ betiği (`tests/test_olcek_d3.py` çağırır; pytest toplamaz).

Gerçek `QT_SCALE_FACTOR` ile (offscreen) ana pencere ve ana diyalogları, 1920×1080 fiziksel
ekranın mantıksal karşılığında (%125 → 1536×864, %150 → 1280×720; görev çubuğu payı düşülmüş)
açar ve programatik denetler:

  * pencere / diyalog boyutu ve asgari boyut ipucu kullanılabilir alana sığıyor mu,
  * görünür düğme/etiket metni kırpılıyor mu (sizeHint > gerçek genişlik; sarılan etiketin
    yüksekliği `heightForWidth`'ten küçük mü),
  * görünür düğmeler kardeşleriyle üst üste biniyor mu,
  * alt bileşenler (kaydırma alanları dışında) pencere dikdörtgenini aşıyor mu,
  * rehber baloncuğu her adımda pencere içinde mi ve vurgulanan alanı örtüyor mu.

Çıktı: son satırda JSON `{"oran":…, "sonuc": {"<ekran>/<pencere>": [sorun, …]}}`.
Kullanım: `python tests/_olcek_d3_betik.py <ekran_klasoru|-> <yapay|test_data>`.
Ekran görüntüleri yalnız verilen klasöre yazılır; gerçek ortama/ayar dosyalarına dokunulmaz.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))

GECICI = Path(tempfile.mkdtemp(prefix="ekle_d3_"))
os.environ["EKLE_AYAR_KLASORU"] = str(GECICI / "ayar")
os.environ["EKLE_MCP_ONAY_KLASORU"] = str(GECICI / "onay")

from PyQt6.QtCore import QPoint, QRect, QSettings, Qt, QThread  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QAbstractButton, QAbstractScrollArea, QAbstractSpinBox, QApplication, QCheckBox, QLabel, QPushButton, QRadioButton,
    QStyle, QStyleOptionFrame, QToolButton, QWidget,
)
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtGui import QScreen  # noqa: E402

#: (ad, mantıksal ekran genişliği, yüksekliği, kullanılabilir yükseklik) — fiziksel 1920×1080.
#: Görev çubuğu 40 fiziksel px ≈ %125'te 32, %150'de 27 mantıksal px.
EKRANLAR = {1.0: (1280, 720, 720 - 40), 1.25: (1536, 864, 864 - 32), 1.5: (1280, 720, 720 - 27)}

_SINIR = {"en": 0, "boy": 0, "kullanilabilir": 0}


def _ekrani_ayarla(en: int, boy: int, kullanilabilir: int) -> None:
    """Offscreen ekranı (800×800) hedef mantıksal çözünürlüğe yamar."""
    _SINIR.update(en=en, boy=boy, kullanilabilir=kullanilabilir)
    QScreen.geometry = lambda self: QRect(0, 0, _SINIR["en"], _SINIR["boy"])
    QScreen.availableGeometry = lambda self: QRect(0, 0, _SINIR["en"], _SINIR["kullanilabilir"])


def _gorunur(w: QWidget) -> bool:
    return bool(w.isVisible()) and w.width() > 0 and w.height() > 0


def _kaydirma_icinde(w: QWidget, kok: QWidget) -> bool:
    p = w.parentWidget()
    while p is not None and p is not kok:
        if isinstance(p, QAbstractScrollArea):
            return True
        p = p.parentWidget()
    return False


def denetle(pencere: QWidget, ad: str, kullanilabilir: tuple[int, int], tam_ekran: bool = False) -> list[str]:
    """Bir pencere/diyalog için sorun listesi (boşsa sorunsuz)."""
    sorun: list[str] = []
    en, boy = kullanilabilir
    if pencere.width() > en or pencere.height() > boy:
        sorun.append(f"boyut {pencere.width()}×{pencere.height()} > alan {en}×{boy}")
    ms = pencere.minimumSizeHint()
    if ms.width() > en or ms.height() > boy:
        sorun.append(f"minimumSizeHint {ms.width()}×{ms.height()} > alan {en}×{boy}")
    mn = pencere.minimumSize()
    if mn.width() > en or mn.height() > boy:
        sorun.append(f"minimumSize {mn.width()}×{mn.height()} > alan {en}×{boy}")
    sinir = pencere.rect()
    dugmeler: list[QWidget] = []
    for w in pencere.findChildren(QWidget):
        if not _gorunur(w):
            continue
        if isinstance(w, (QPushButton, QToolButton)):
            dugmeler.append(w)
            metin = w.text()
            if metin:
                # Gerçek kırpılma ölçütü: metin genişliği/yüksekliği düğme içine sığmıyor
                # (sizeHint dolgu payını da sayar; dolgu sıkışması kırpılma değildir).
                fm = w.fontMetrics()
                kutu_en = w.width() - (w.iconSize().width() + 6 if not w.icon().isNull() else 0)
                if fm.horizontalAdvance(metin) + 4 > kutu_en:
                    sorun.append(f"düğme {w.objectName() or type(w).__name__}[{metin[:24]!r}] "
                                 f"genişlik {w.width()} < metin {fm.horizontalAdvance(metin)}")
                if fm.height() > w.height():
                    sorun.append(f"düğme {w.objectName() or type(w).__name__}[{metin[:24]!r}] "
                                 f"yükseklik {w.height()} < metin {fm.height()}")
        elif isinstance(w, QAbstractSpinBox) and w.lineEdit() is not None:
            le = w.lineEdit()
            metin = w.text()
            sec = QStyleOptionFrame()
            sec.rect = le.rect()
            ic = le.style().subElementRect(QStyle.SubElement.SE_LineEditContents, sec, le)   # QSS dolgusu düşülmüş alan
            gerekli = le.fontMetrics().horizontalAdvance(metin) + 2
            if metin and gerekli > ic.width():
                sorun.append(f"sayı kutusu {w.objectName() or 'QSpinBox'}[{metin!r}] metin {gerekli} > alan {ic.width()}")
        elif isinstance(w, (QCheckBox, QRadioButton)) and w.text():
            # sığmayan onay/seçenek metni sarılmaz, kırpılır: gerekli genişlik = sizeHint (gösterge + boşluk + metin)
            gerekli = w.sizeHint().width()
            if gerekli > w.width():
                sorun.append(f"onay/seçenek {w.objectName() or type(w).__name__}[{w.text()[:30]!r}] "
                             f"genişlik {w.width()} < gerekli {gerekli}")
        elif isinstance(w, QLabel) and w.text() and w.pixmap().isNull():
            if w.wordWrap():
                gerekli = w.heightForWidth(w.width())
                if gerekli > 0 and w.height() + 2 < gerekli:
                    sorun.append(f"etiket {w.objectName() or 'QLabel'}[{w.text()[:30]!r}] "
                                 f"yükseklik {w.height()} < sarılı gerekli {gerekli}")
            elif w.textFormat() != Qt.TextFormat.RichText:
                gerekli = w.fontMetrics().horizontalAdvance(w.text())
                if gerekli > w.width():
                    sorun.append(f"etiket {w.objectName() or 'QLabel'}[{w.text()[:30]!r}] "
                                 f"genişlik {w.width()} < metin {gerekli}")
        if not _kaydirma_icinde(w, pencere) and not tam_ekran:
            kutu = QRect(w.mapTo(pencere, QPoint(0, 0)), w.size())
            if not sinir.contains(kutu):
                sorun.append(f"taşma {w.objectName() or type(w).__name__}: {kutu.getRect()} ∉ {sinir.getRect()}")
    # kardeş düğmeler üst üste binmesin
    for i, a in enumerate(dugmeler):
        for b in dugmeler[i + 1:]:
            if a.parentWidget() is not b.parentWidget():
                continue
            ra, rb = a.geometry(), b.geometry()
            kesisim = ra.intersected(rb)
            if kesisim.width() > 1 and kesisim.height() > 1:
                sorun.append(f"düğmeler üst üste: {a.text()[:16]!r} × {b.text()[:16]!r}")
    return sorun


def _otur(app: QApplication) -> None:
    """Yerleşim ve sıfır süreli zamanlayıcılar (ekrana sığdırma) tamamlansın."""
    for _ in range(8):
        app.processEvents()
        QThread.msleep(5)


def kaydet(pencere: QWidget, klasor: str, ad: str) -> None:
    if klasor and klasor != "-":
        Path(klasor).mkdir(parents=True, exist_ok=True)
        pencere.grab().save(str(Path(klasor) / f"{ad}.png"))


def main() -> int:
    klasor = sys.argv[1] if len(sys.argv) > 1 else "-"
    veri = sys.argv[2] if len(sys.argv) > 2 else "yapay"
    app = QApplication([])
    app.setStyle("windows11")      # gerçek Windows 11 görünümü (offscreen varsayılanı Fusion, onay kutusunu çizmez)
    oran = app.devicePixelRatio()
    olcek = round(oran, 2)
    if olcek not in EKRANLAR:
        print(json.dumps({"oran": oran, "hata": "QT_SCALE_FACTOR 1, 1.25 veya 1.5 olmalı"}))
        return 2
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(GECICI))
    from src.ui.widgets import export_panel as ep

    ep.QSettings = lambda *_a, **_k: QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "EKLE", "EKLE")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    from src.plat import yazi as _yazi

    aile, boyut = _yazi.arayuz_yazi_tipi()
    app.setFont(QFont(aile, boyut) if aile else app.font())

    from src.ui.controller import EkleController
    from src.ui.main_window import MainWindow

    if veri == "test_data":
        dilekce = KOK / "test_data" / "dilekce_ornek.docx"
        klasor_v = KOK / "test_data" / "client_folder"
    else:
        from tests._session_yardim import dava_kur

        dilekce, klasor_v = dava_kur(GECICI / "dava")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor_v, GECICI / "cikti"
    ctl.run_analysis(lambda *_a: False)

    sonuc: dict[str, list[str]] = {}
    en, boy, kul = EKRANLAR[olcek]
    _ekrani_ayarla(en, boy, kul)
    etiket = f"{round(olcek * 100)}"
    alan = (en, kul)

    for ad_pencere, (pw, ph) in {"ana": (en, kul)}.items():
        win = MainWindow(controller=ctl, poll_ollama=False, show_summary=False)
        win.resize(pw, ph)
        win.show()
        win.refresh_all()
        _otur(app)
        k = f"{etiket}/ana_pencere"
        sonuc[k] = denetle(win, k, alan)
        kaydet(win, klasor, f"{etiket}_ana_pencere")
        # bilgi şeridi açıkken (iki not) asgari yükseklik ekranı aşmasın
        win.bilgi_seridi.notlari_goster(["Birinci deneme notu", "İkinci deneme notu"])
        win._cikti_alani_ayarla()
        _otur(app)
        sonuc[f"{etiket}/ana_pencere_notlu"] = denetle(win, k, alan)
        win._bilgi_seridi_guncelle()
        app.processEvents()

        # --- Ayarlar
        from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

        d = AyarlarDialog(win, ortam={a: str(GECICI / "yok") for a in ("APPDATA", "USERPROFILE", "LOCALAPPDATA", "HOME")})
        d.show()
        app.processEvents()
        sonuc[f"{etiket}/ayarlar"] = denetle(d, "ayarlar", alan)
        if not (0 < d.kapat_btn.mapTo(d, QPoint(0, 0)).y() + d.kapat_btn.height() <= d.height()):
            sonuc[f"{etiket}/ayarlar"].append("Kapat düğmesi pencere içinde değil")
        kaydet(d, klasor, f"{etiket}_ayarlar")
        d.close()

        # --- Onay (SORUMLULUK metni; ana pencere bağlamından)
        from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog

        for durum_ad, durum in (("onaysiz", {"onayli": False, "onay_kaynagi": "yok"}),
                                ("onayli", {"onayli": True, "onay_kaynagi": "dosya", "onay_zamani": "12.11.2026 10:00"})):
            o = McpOnayDialog(durum, "dilekce_ornek.docx", 7, win)
            o.show()
            app.processEvents()
            sonuc[f"{etiket}/onay_{durum_ad}"] = denetle(o, "onay", alan)
            kaydet(o, klasor, f"{etiket}_onay_{durum_ad}")
            o.close()

        # --- MCP bilgi
        from src.ui.dialogs.mcp_bilgi_dialog import McpBilgiDialog

        b = McpBilgiDialog(win)
        b.show()
        app.processEvents()
        sonuc[f"{etiket}/mcp_bilgi"] = denetle(b, "bilgi", alan)
        kaydet(b, klasor, f"{etiket}_mcp_bilgi")
        b.close()

        # --- Dışa aktarma paneli (ana pencerede kaydırma alanı içinde): genişlik ve düğme
        panel = win.export_panel
        sp: list[str] = []
        kaydirma = win.export_scroll
        if panel.width() > kaydirma.viewport().width():
            sp.append(f"panel genişliği {panel.width()} > görünür alan {kaydirma.viewport().width()}")
        for w in panel.findChildren(QWidget):
            if not _gorunur(w):
                continue
            if isinstance(w, (QPushButton, QToolButton)) and w.text() and                     w.fontMetrics().horizontalAdvance(w.text()) + 4 > w.width():
                sp.append(f"düğme {w.text()[:20]!r} genişlik {w.width()} < metin")
            if isinstance(w, QLabel) and w.wordWrap() and w.text():
                g = w.heightForWidth(w.width())
                if g > 0 and w.height() + 2 < g:
                    sp.append(f"etiket {w.text()[:24]!r} yükseklik {w.height()} < {g}")
        # Dışa aktar düğmesi görünür kalmalı (altbilgi sabit ya da kaydırma ile erişilir)
        btn = panel.btn
        if btn.isVisible():
            alt = btn.mapTo(win, QPoint(0, btn.height())).y()
            if alt > win.height():
                sp.append(f"'{btn.text()}' pencere altından taşıyor ({alt} > {win.height()})")
        sonuc[f"{etiket}/disa_aktarma_paneli"] = sp
        kaydet(win.export_scroll.parentWidget() or win, klasor, f"{etiket}_disa_aktarma_paneli")

        # --- Önizleme + Büyüt
        from src.ui.widgets.match_tree import C_NAME, ROLE_MATCH

        belge_oge = None
        for i in range(win.tree.topLevelItemCount()):
            top = win.tree.topLevelItem(i)
            for j in range(top.childCount()):
                if top.child(j).data(C_NAME, ROLE_MATCH):
                    belge_oge = top.child(j)
                    break
            if belge_oge:
                break
        buyut_sorun: list[str] = []
        if belge_oge is None:
            buyut_sorun.append("ağaçta belge satırı yok (Büyüt denenemedi)")
        else:
            win.tree.setCurrentItem(belge_oge)
            app.processEvents()
            win.preview.buyut()
            bd = win.preview.buyut_dialog
            app.processEvents()
            if bd is None:
                buyut_sorun.append("Büyüt penceresi açılmadı")
            else:
                buyut_sorun += denetle(bd, "buyut", alan)
                kaydet(bd, klasor, f"{etiket}_buyut")
                bd.close()
        sonuc[f"{etiket}/onizleme_buyut"] = buyut_sorun

        # --- Belge yerine koy (en büyük diyalog)
        if belge_oge is not None:
            from src.ui.dialogs.replace_dialog import ReplaceDocumentDialog

            mid = belge_oge.data(C_NAME, ROLE_MATCH)
            try:
                r = ReplaceDocumentDialog(ctl, mid if isinstance(mid, str) else getattr(mid, "match_id", str(mid)), win)
                r.show()
                app.processEvents()
                sonuc[f"{etiket}/belge_yerine_koy"] = denetle(r, "replace", alan)
                kaydet(r, klasor, f"{etiket}_belge_yerine_koy")
                r.close()
            except Exception as hata:  # noqa: BLE001
                sonuc[f"{etiket}/belge_yerine_koy"] = [f"açılamadı: {hata!r}"]

        # --- Rehber: her adımda baloncuk pencere içinde, vurgulanan alanı örtmüyor
        from src.ui.widgets import rehber

        kat = rehber.RehberKatmani(win, kalici=False)
        kat.baslat(0)
        rs: list[str] = []
        for sira in range(len(kat.adimlar)):
            kat.sira = sira
            kat._goster()
            app.processEvents()
            bal = kat.balon
            kutu = bal.geometry()
            if not kat.rect().contains(kutu):
                rs.append(f"adım {sira}: baloncuk {kutu.getRect()} pencere dışında")
            gerekli = bal.layout().totalHeightForWidth(bal.width())
            if bal.height() + 2 < gerekli:
                rs.append(f"adım {sira}: baloncuk yüksekliği {bal.height()} < {gerekli}")
            if kat._delik is not None:
                ortak = kat._delik.toRect().intersected(kutu)
                if ortak.width() > 2 and ortak.height() > 2:
                    rs.append(f"adım {sira} ({kat.adimlar[sira].baslik}): baloncuk vurgulanan alanı örtüyor {ortak.getRect()}")
            if sira in (0, 4, 8):
                kaydet(win, klasor, f"{etiket}_rehber_adim{sira}")
        sonuc[f"{etiket}/rehber"] = rs
        kat.hide()
        kat.deleteLater()
        win.close()
    print(json.dumps({"oran": oran, "sonuc": sonuc}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
