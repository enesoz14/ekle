"""D3 + D2 — %125 / %150 Windows ölçeğinde arayüz ve Ayarlar penceresinin ekrana sığması.

İki bölüm:

1. **Ayarlar (D2, süreç içi, kararlı):** İçerik kaydırma alanındadır, "Kapat" altta sabittir; pencerenin asgari
   boyutu yazı tipi / QSS / ekran durumuna BAĞLI DEĞİLDİR. (Eski kararsızlık: asgari yükseklik, uygulama yazı
   tipinin ve QSS'in o an hangi testten kalma durumda olduğuna göre 683–758 px arasında değişiyordu; üst sınır 720
   olduğundan alt düğmeler kırpılabiliyordu.)
2. **Ölçek denetimi (D3, alt süreç):** `tests/_olcek_d3_betik.py` gerçek `QT_SCALE_FACTOR=1.25/1.5` ile, 1920×1080
   fiziksel ekranın mantıksal karşılığında (1536×864 / 1280×720, görev çubuğu payı düşülmüş) ana pencereyi ve ana
   diyalogları açar; kırpılan/taşan metin, üst üste binen düğme, sığmayan boyut, rehber baloncuğu konumu denetlenir.

Offscreen Qt; Ollama/Tesseract gerekmez; yalnız yapay (kodla üretilen) veri; ekran görüntüsü alınmaz.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, QRect  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication, QScrollArea  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BETIK = ROOT / "tests" / "_olcek_d3_betik.py"
BOS_ORTAM = {a: r"C:\ekle_yok" for a in ("APPDATA", "USERPROFILE", "LOCALAPPDATA", "HOME")}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _izole(tmp_path, monkeypatch):
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))


# --------------------------------------------------------------------------- #
# 1) Ayarlar penceresi (D2)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("qss", [False, True], ids=["qsssiz", "qsli"])
@pytest.mark.parametrize("yazi", [None, ("Segoe UI", 9), ("Segoe UI", 12)],
                         ids=["varsayilan_yazi", "segoe9", "segoe12"])
def test_ayarlar_asgari_boyut_duruma_bagli_degil(qapp, qss, yazi) -> None:
    """Uygulama yazı tipi/QSS ne olursa olsun asgari boyut ≤ 1280×680 ve düğme pencerenin içinde kalır."""
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog
    from src.ui.style import QSS

    eski_yazi = qapp.font()
    eski_qss = qapp.styleSheet()
    try:
        if yazi:
            qapp.setFont(QFont(*yazi))
        qapp.setStyleSheet(QSS if qss else "")
        kutu = AyarlarDialog(ortam=BOS_ORTAM)
        try:
            assert kutu.minimumSizeHint().height() <= 680, kutu.minimumSizeHint()
            assert kutu.minimumSizeHint().width() <= 1280
            assert kutu.minimumSize().height() <= 680
            assert kutu.maximumHeight() <= 720
            kutu.show()
            qapp.processEvents()
            assert kutu.height() <= 720 and kutu.width() <= 1280
            alt = kutu.kapat_btn.mapTo(kutu, QPoint(0, kutu.kapat_btn.height())).y()
            assert kutu.kapat_btn.isVisible() and 0 < alt <= kutu.height(), (alt, kutu.height())
        finally:
            kutu.close()
    finally:
        qapp.setFont(eski_yazi)
        qapp.setStyleSheet(eski_qss)


@pytest.mark.parametrize("kullanilabilir", [(1280, 680), (1280, 560), (1024, 600)])
def test_ayarlar_kucuk_ekranda_kapat_gorunur(qapp, monkeypatch, kullanilabilir) -> None:
    """Kullanılabilir alan küçüldükçe pencere küçülür; içerik kaydırılır, Kapat görünür kalır."""
    from PyQt6.QtGui import QScreen

    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    en, boy = kullanilabilir
    monkeypatch.setattr(QScreen, "availableGeometry", lambda self: QRect(0, 0, en, boy))
    kutu = AyarlarDialog(ortam=BOS_ORTAM)
    try:
        kutu.show()
        qapp.processEvents()
        assert kutu.height() <= boy and kutu.width() <= en, (kutu.size(), kullanilabilir)
        kaydirma = kutu.findChild(QScrollArea, "ayarlarKaydirma")
        assert kaydirma is not None and kaydirma.widgetResizable()
        # içerik sığmıyorsa dikey kaydırma çubuğu aracılığıyla erişilebilir
        if kaydirma.widget().sizeHint().height() > kaydirma.viewport().height():
            assert kaydirma.verticalScrollBar().maximum() > 0
        alt = kutu.kapat_btn.mapTo(kutu, QPoint(0, kutu.kapat_btn.height())).y()
        assert 0 < alt <= kutu.height()
    finally:
        kutu.close()


def test_ayarlar_icerigi_kaydirmayla_tamamen_erisilebilir(qapp) -> None:
    """Dört grup da kaydırma alanının içeriğindedir; yatay kaydırma yok, genişlik kırpılmaz."""
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    kutu = AyarlarDialog(ortam=BOS_ORTAM)
    try:
        kutu.show()
        qapp.processEvents()
        kaydirma = kutu.findChild(QScrollArea, "ayarlarKaydirma")
        assert kaydirma.horizontalScrollBar().maximum() == 0
        icerik = kaydirma.widget()
        for ad in ("tablo", "onay_durumu", "json_kutusu", "http_kutusu"):
            w = getattr(kutu, ad)
            assert icerik.isAncestorOf(w), ad
            sag = w.mapTo(icerik, QPoint(w.width(), 0)).x()
            assert sag <= icerik.width(), (ad, sag, icerik.width())
        assert not icerik.isAncestorOf(kutu.kapat_btn)
    finally:
        kutu.close()


# --------------------------------------------------------------------------- #
# 2) Ölçek denetimi (D3): gerçek QT_SCALE_FACTOR, alt süreç
# --------------------------------------------------------------------------- #

OLCEKLER = ["125", "150"]
KUTULAR = ["ayarlar", "onay_onaysiz", "onay_onayli", "mcp_bilgi", "disa_aktarma_paneli",
           "onizleme_buyut", "belge_yerine_koy", "rehber"]


def _calistir(olcek: float) -> dict:
    env = dict(os.environ)
    env.update(QT_SCALE_FACTOR=str(olcek), QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR=r"C:\Windows\Fonts",
               PYTHONPATH=str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""))
    r = subprocess.run([sys.executable, "-X", "utf8", str(BETIK), "-", "yapay"], cwd=str(ROOT), env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=540)
    assert r.returncode == 0, f"alt süreç başarısız ({olcek}):\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}"
    satirlar = [s for s in r.stdout.splitlines() if s.startswith("{")]
    assert satirlar, f"ölçüm çıktısı yok:\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}"
    veri = json.loads(satirlar[-1])
    assert abs(float(veri["oran"]) - olcek) < 0.01, f"ölçek uygulanmadı: {veri.get('oran')}"
    return veri["sonuc"]


@pytest.fixture(scope="module")
def olcum() -> dict:
    """{'125': {...}, '150': {...}} — her ölçek için bir alt süreç."""
    return {"125": _calistir(1.25), "150": _calistir(1.5)}


def test_olcum_tum_kutular_denetlendi(olcum) -> None:
    """Denetim sessizce atlanmasın: her ölçekte ana pencere + tüm diyaloglar raporlanmış olmalı."""
    for o in OLCEKLER:
        beklenen = {f"{o}/ana_pencere", *(f"{o}/{k}" for k in KUTULAR)}
        assert beklenen <= set(olcum[o]), beklenen - set(olcum[o])


@pytest.mark.parametrize("olcek", OLCEKLER)
@pytest.mark.parametrize("kutu", KUTULAR)
def test_diyalog_olcekte_sigiyor(olcum, olcek, kutu) -> None:
    """Diyalog/panel: boyut ve asgari boyut alana sığar; kırpılan metin, taşan veya örtüşen düğme yok."""
    sorunlar = olcum[olcek][f"{olcek}/{kutu}"]
    assert not sorunlar, f"%{olcek} / {kutu}: " + "; ".join(sorunlar[:8])


@pytest.mark.skipif(sys.platform == "darwin", reason="Ölçü/piksel denetimi Windows görünümüne göre; Mac'te ekran görüntüsünden bakılır")
@pytest.mark.parametrize("olcek", OLCEKLER)
def test_ana_pencere_olcekte_sigiyor(olcum, olcek) -> None:
    """Ana pencere (%125: 1536×864, %150: 1280×720): kırpılan metin/sayı kutusu, taşan veya örtüşen düğme yok,
    asgari boyut ipucu kullanılabilir alana sığar (sol panel ve sol sütun küçük ekranda kaydırılır)."""
    sorunlar = olcum[olcek][f"{olcek}/ana_pencere"]
    assert not sorunlar, f"%{olcek}: " + "; ".join(sorunlar[:8])


# --------------------------------------------------------------------------- #
# 3) Sol panel ve çalışma alanı kaydırma alanlarında (D3 düzeltmesi), süreç içi
# --------------------------------------------------------------------------- #


@pytest.mark.skipif(sys.platform == "darwin", reason="Piksel ölçüsü Windows görünümüne göre; Mac'te gerçek ekranda bakılacak")
def test_sol_panel_kaydirma_alaninda_ve_sayi_kutusu_sigiyor(qapp) -> None:
    """Sol panel dikey kaydırmalı (yatay yok); "yok" + oklar sayı kutusunda kırpılmaz; kartlar içeride."""
    from PyQt6.QtWidgets import QStyle, QStyleOptionFrame

    from src.ui.style import QSS
    from src.ui.widgets.left_panel import LeftPanel

    eski_stil = qapp.style().objectName()
    qapp.setStyle("windows11")
    eski = qapp.styleSheet()
    qapp.setStyleSheet(QSS)
    try:
        lp = LeftPanel()
        lp.setFixedWidth(246)
        lp.resize(246, 250)          # aşırı kısa (yoğun kademe de sığmaz): emniyet kaydırması
        lp.show()
        qapp.processEvents()
        k = lp.kaydirma
        assert k.horizontalScrollBarPolicy().name == "ScrollBarAlwaysOff"
        assert k.horizontalScrollBar().maximum() == 0
        assert k.verticalScrollBar().maximum() > 0, "250 px yükseklikte sol panel kaydırılabilir olmalı"
        assert k.widget().isAncestorOf(lp.petition_card) and k.widget().isAncestorOf(lp.folder_card)
        assert lp.minimumSizeHint().height() < 200            # içeriğe bağlı asgari yükseklik yok
        sb = lp.onceki_son_spin
        le = sb.lineEdit()
        opt = QStyleOptionFrame()
        opt.rect = le.rect()
        alan = le.style().subElementRect(QStyle.SubElement.SE_LineEditContents, opt, le).width()
        assert le.fontMetrics().horizontalAdvance(sb.text()) + 2 <= alan, (sb.text(), alan)
        lp.close()
    finally:
        qapp.setStyleSheet(eski)
        qapp.setStyle(eski_stil)
