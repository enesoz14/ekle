"""SIRA3H H7 — 3.B(g): "Büyüt" düğmesinde büyüteç (teleskop) simgesi görünsün.

Kullanıcı bulgusu (02.11): sağ önizlemedeki "Büyüt" düğmesinde simge görünmüyor. Eski kod
`QStyle.standardIcon(SP_TitleBarMaxButton)` kullanıyordu; bu simge platform/tema yazı tipine ve
stiline bağlı olarak boş çizilebiliyor. Çözüm yazı tipinden BAĞIMSIZ olmalı: `QPainter` ile
çizilen büyüteç (daire + sap) → `QIcon`.

Olay GERÇEK yoldan geçer: `MainWindow` (show() edilmiş, 1280×720, yapay dava) + QTest fare
tıklaması ile ağaçtan bir BELGE satırı seçilir (sağ önizleme yüklenir, "Büyüt" etkinleşir);
ölçüm düğmenin kendi `grab()` görüntüsünden ve `QIcon.pixmap()` çıktısından yapılır.
%150 ölçek ayrıca GERÇEK `QT_SCALE_FACTOR=1.5` ile bir alt süreçte ölçülür (yazı tipi yok).

Offscreen; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QSize, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QIcon, QPixmap  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.widgets.match_tree import C_NAME, ROLE_MATCH  # noqa: E402
from tests._session_yardim import dava_kur  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
IKON_BOY = 20          # düğmede beklenen simge kutusu (px)
ALFA_ESIK = 40         # "mürekkep" sayılan en küçük alfa


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pencere(tmp_path: Path):
    """Ana pencere + eşleştirmesi yapılmış yapay oturum (ağaçta EN AZ 1 belge satırı)."""
    from src.ui.main_window import MainWindow

    dilekce, klasor = dava_kur(tmp_path)
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor, tmp_path / "cikti")
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    if not s.engine.matching.matches:      # yapay eşleştirme boş kaldıysa çekmeceden tamamla
        ogeler = [(u.document_id, u.segment_id)
                  for u in s.engine.matching.unmatched_documents][:1]
        if ogeler:
            s.assign_many(1, ogeler)
    win = MainWindow(session=s, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win, s


def _belge_satirlari(win) -> list:
    out = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            it = top.child(j)
            if it.data(C_NAME, ROLE_MATCH):
                out.append(it)
    return out


def _belge_sec(win) -> None:
    """Kullanıcı gibi: ağaçtaki ilk belge satırına QTest fare tıklaması."""
    satirlar = _belge_satirlari(win)
    assert satirlar, "ağaçta en az bir BELGE satırı olmalı"
    tree = win.tree
    tree.scrollToItem(satirlar[0])
    QApplication.processEvents()
    r = tree.visualItemRect(satirlar[0])
    assert r.isValid() and r.height() > 0, "belge satırı görünür olmalı"
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, r.center())
    QApplication.processEvents()
    assert win.preview.btn_buyut.isEnabled(), "belge seçilince Büyüt düğmesi etkinleşmeli"


def _alfa(img, x: int, y: int) -> int:
    return QColor(img.pixelColor(x, y)).alpha()


def _murekkep(img) -> tuple[int, tuple[int, int, int, int]]:
    """Alfa>eşik piksellerin sayısı ve sınır kutusu (sol, üst, sağ, alt)."""
    n = 0
    sol, ust, sag, alt = img.width(), img.height(), -1, -1
    for y in range(img.height()):
        for x in range(img.width()):
            if _alfa(img, x, y) > ALFA_ESIK:
                n += 1
                sol, ust = min(sol, x), min(ust, y)
                sag, alt = max(sag, x), max(alt, y)
    return n, (sol, ust, sag, alt)


def _bolge_murekkep(img, x0: float, y0: float, x1: float, y1: float) -> int:
    """Göreli (0..1) bölgedeki mürekkep piksel sayısı."""
    w, h = img.width(), img.height()
    n = 0
    for y in range(int(y0 * h), int(y1 * h)):
        for x in range(int(x0 * w), int(x1 * w)):
            if _alfa(img, x, y) > ALFA_ESIK:
                n += 1
    return n


def _dugme_ikon_farki(btn) -> tuple[int, tuple[int, int, int, int]]:
    """Düğmenin grab()'ında SİMGE alanındaki boş olmayan pikseller.

    Simge, aynı boyutta SAYDAM bir simgeyle değiştirilip iki görüntü karşılaştırılır (düğme
    yerleşimi değişmesin diye saydam simge de ikon boyutunu rezerve eder). Fark pikselleri
    "simgenin çizdiği pikseller"dir; dönen kutu farkın sınır kutusudur.
    """
    ikon = btn.icon()
    boy = btn.iconSize()
    once = btn.grab().toImage()
    bos_pm = QPixmap(boy)
    bos_pm.fill(Qt.GlobalColor.transparent)
    btn.setIcon(QIcon(bos_pm))
    QApplication.processEvents()
    sonra = btn.grab().toImage()
    btn.setIcon(ikon)
    QApplication.processEvents()
    assert once.size() == sonra.size(), "simge temizlenince düğme yerleşimi değişmemeli"
    n = 0
    sol, ust, sag, alt = once.width(), once.height(), -1, -1
    for y in range(once.height()):
        for x in range(once.width()):
            if once.pixel(x, y) != sonra.pixel(x, y):
                n += 1
                sol, ust = min(sol, x), min(ust, y)
                sag, alt = max(sag, x), max(alt, y)
    return n, (sol, ust, sag, alt)


def _pencere_icinde(win, w) -> tuple[bool, str]:
    from PyQt6.QtCore import QPoint
    if not w.isVisible() or w.visibleRegion().isEmpty():
        return False, f"görünmüyor (isVisible={w.isVisible()})"
    kutu = w.rect().translated(w.mapTo(win, QPoint(0, 0)))
    if not win.rect().contains(kutu):
        return False, f"dikdörtgen pencere dışında: {kutu.getRect()} / {win.rect().getRect()}"
    return True, f"{kutu.getRect()}"


# --------------------------------------------------------------------------- 1) simge çiziliyor
def test_buyut_dugmesinde_buyutec_ikonu_gorunur(qapp, tmp_path: Path) -> None:
    """1280×720'de belge seçilince "Büyüt" düğmesinde büyüteç simgesi gerçekten boyanır."""
    win, _s = _pencere(tmp_path)
    try:
        _belge_sec(win)
        btn = win.preview.btn_buyut
        ok, nerede = _pencere_icinde(win, btn)
        assert ok, f"Büyüt düğmesi pencere içinde görünmeli: {nerede}"
        assert btn.text() == "Büyüt", "düğme metni korunmalı"

        ikon = btn.icon()
        assert not ikon.isNull(), "Büyüt düğmesinin simgesi boş olmamalı"

        pm = ikon.pixmap(QSize(IKON_BOY, IKON_BOY))
        assert not pm.isNull() and pm.width() >= IKON_BOY - 2
        img = pm.toImage()
        sayi, kutu = _murekkep(img)
        alan = img.width() * img.height()
        assert sayi >= alan * 0.08, f"simge neredeyse boş (mürekkep={sayi}/{alan})"
        assert sayi <= alan * 0.60, "simge dolu leke gibi olmamalı (halka + sap beklenir)"
        sol, ust, sag, alt = kutu
        assert sag - sol >= img.width() * 0.6 and alt - ust >= img.height() * 0.6, \
            f"simge kutusu çok küçük: {kutu}"
        # Büyüteç ayırt edici özellikleri (kare/pencere simgesinden ayrılır):
        assert _bolge_murekkep(img, 0.30, 0.30, 0.52, 0.52) == 0, "halka içi boş olmalı"
        assert _bolge_murekkep(img, 0.68, 0.68, 1.0, 1.0) > 0, "sap sağ altta olmalı"
        # Sol yay ve üst yay çizilmeli (halka), sağ üst köşe BOŞ kalmalı (kare çerçeve değil)…
        assert _bolge_murekkep(img, 0.04, 0.28, 0.30, 0.62) > 0, "halkanın sol yayı yok"
        assert _bolge_murekkep(img, 0.28, 0.02, 0.62, 0.26) > 0, "halkanın üst yayı yok"
        assert _bolge_murekkep(img, 0.70, 0.04, 0.98, 0.26) == 0, \
            "sağ üst köşe boş olmalı (pencere/kare simgesi olmamalı)"
        # …ve sap ÇAPRAZ olmalı: köşegen bandında mürekkep var (kare çerçevede yok).
        capraz = 0
        for y in range(int(0.62 * img.height()), int(0.94 * img.height())):
            for x in range(int(0.62 * img.width()), int(0.94 * img.width())):
                if abs(x - y) <= 2 and _alfa(img, x, y) > ALFA_ESIK:
                    capraz += 1
        assert capraz > 0, "sap köşegen değil (büyüteç sapı beklenir)"

        # Düğmenin kendi görüntüsünde simge alanında boş olmayan piksel var mı?
        fark, fk = _dugme_ikon_farki(btn)
        assert fark >= 25, f"düğmede simge alanı boş (fark={fark})"
        fsol, _fust, _fsag, _falt = fk
        assert fsol < btn.width() * 0.5, f"simge düğmenin solunda değil: {fk}"
        assert fk[2] - fk[0] >= 8 and fk[3] - fk[1] >= 8, f"düğmedeki simge izi çok küçük: {fk}"
    finally:
        win.close()


# --------------------------------------------------------------- 2) %150 DPI'da da görünür
def test_buyut_ikonu_yuksek_dpi_uretimi_bos_degil(qapp, tmp_path: Path) -> None:
    """Simge %150 aygıt piksel oranında da (QIcon.pixmap dpr=1.5) çizilir."""
    win, _s = _pencere(tmp_path)
    try:
        _belge_sec(win)
        ikon = win.preview.btn_buyut.icon()
        pm = ikon.pixmap(QSize(IKON_BOY, IKON_BOY), 1.5)
        assert not pm.isNull()
        assert abs(pm.devicePixelRatio() - 1.5) < 0.01, pm.devicePixelRatio()
        assert pm.width() >= int(IKON_BOY * 1.5) - 2, f"fiziksel genişlik {pm.width()}"
        sayi, kutu = _murekkep(pm.toImage())
        assert sayi >= 40, f"%150 ölçekte simge boş (mürekkep={sayi})"
    finally:
        win.close()


# ------------------------------------- 3) GERÇEK QT_SCALE_FACTOR=1.5 (ayrı süreç, yazı tipi yok)
BETIK = r'''
import json, os, sys
os.environ["QT_SCALE_FACTOR"] = "1.5"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QToolButton
app = QApplication([])
from src.ui.widgets.common import buyut_ikonu
btn = QToolButton()
btn.setText("Büyüt")
btn.setIcon(buyut_ikonu())
btn.show()
pm = btn.icon().pixmap(QSize(20, 20))
img = pm.toImage()
n = sum(1 for y in range(img.height()) for x in range(img.width())
        if QColor(img.pixelColor(x, y)).alpha() > 40)
print(json.dumps({"oran": app.devicePixelRatio(), "ikon": n,
                  "gen": img.width(), "yuk": img.height()}))
'''


def test_buyut_ikonu_qt_scale_factor_150() -> None:
    """Gerçek `QT_SCALE_FACTOR=1.5` sürecinde de düğme simgesi çizilir (yazı tipi bağımsız)."""
    env = dict(os.environ)
    env["QT_SCALE_FACTOR"] = "1.5"
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"]
                                     if env.get("PYTHONPATH") else "")
    r = subprocess.run([sys.executable, "-c", BETIK], cwd=str(ROOT), env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"alt süreç başarısız:\n{r.stdout}\n{r.stderr}"
    satir = [s for s in r.stdout.splitlines() if s.strip().startswith("{")]
    assert satir, f"ölçüm çıktısı yok:\n{r.stdout}\n{r.stderr}"
    veri = json.loads(satir[-1])
    assert abs(float(veri["oran"]) - 1.5) < 0.01, f"ölçek uygulanmadı: {veri}"
    assert veri["gen"] >= 28 and veri["yuk"] >= 28, f"simge fiziksel boyutu küçük: {veri}"
    assert veri["ikon"] >= 40, f"%150 ölçekte simge boş: {veri}"
