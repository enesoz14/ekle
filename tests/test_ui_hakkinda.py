""""EKLE Hakkında" penceresi: sürüm yazısından açılır, lisans/kaynak bilgisi ve güncelleme denetimi ayarı."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QRect, Qt  # noqa: E402
from PyQt6.QtGui import QScreen  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import ayarlar  # noqa: E402
from src.ui import update_flow  # noqa: E402
from src.ui.dialogs import hakkinda_dialog as hd  # noqa: E402
from src.ui.widgets.left_panel import LeftPanel  # noqa: E402
from src.version import APP_VERSION  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _izole(tmp_path, monkeypatch):
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))


def test_surum_yazisi_fare_ve_klavyeyle_acar(qapp) -> None:
    sol = LeftPanel()
    sol.resize(246, 800)
    sol.show()
    sayac: list[int] = []
    sol.hakkindaIstendi.connect(lambda: sayac.append(1))
    assert sol.imza.toolTip() == "Sürüm, lisans ve kaynak kodu"
    assert sol.imza.cursor().shape() == Qt.CursorShape.PointingHandCursor
    assert sol.imza.focusPolicy() != Qt.FocusPolicy.NoFocus
    QTest.mouseClick(sol.imza, Qt.MouseButton.LeftButton)
    QTest.keyClick(sol.imza, Qt.Key.Key_Return)
    QTest.keyClick(sol.imza, Qt.Key.Key_Space)
    assert len(sayac) == 3
    sol.close()


def test_icerik(qapp) -> None:
    from PyQt6.QtWidgets import QLabel

    d = hd.HakkindaDialog()
    yazilar = " ".join(e.text() for e in d.findChildren(QLabel))
    for parca in (f"EKLE {APP_VERSION}", "© 2026 Enes Özhan", "hiçbir garanti olmadan", hd.KAYNAK_ADRESI):
        assert parca in yazilar
    d.close()


def test_kaynak_adresi_tarayicida_acilir(qapp, monkeypatch) -> None:
    acilan: list[str] = []
    monkeypatch.setattr(hd.QDesktopServices, "openUrl", lambda u: acilan.append(u.toString()) or True)
    d = hd.HakkindaDialog()
    d.kaynak.linkActivated.emit(hd.KAYNAK_ADRESI)
    assert acilan == [hd.KAYNAK_ADRESI]
    d.close()


def test_lisans_metni_pencerede_gosterilir(qapp, tmp_path, monkeypatch) -> None:
    (tmp_path / "LICENSE").write_text("GNU AFFERO GENERAL PUBLIC LICENSE", encoding="utf-8")
    monkeypatch.setattr(hd, "kaynak_yolu", lambda *p: tmp_path.joinpath(*p))
    d = hd.HakkindaDialog()
    d.lisans_btn.click()
    assert d.metin.isReadOnly() and "AFFERO" in d.metin.toPlainText()
    d.geri_btn.click()
    assert d.sayfalar.currentIndex() == 0
    d.bilesen_btn.click()                        # dosya yok
    assert d.metin.toPlainText() == hd.BILESEN_DOSYASI[2]
    d.close()


def test_1280x693_ekrana_sigar(qapp, monkeypatch) -> None:
    monkeypatch.setattr(QScreen, "availableGeometry", lambda self: QRect(0, 0, 1280, 693))
    d = hd.HakkindaDialog()
    d.show()
    d.lisans_btn.click()
    qapp.processEvents()
    assert d.width() <= 1280 and d.height() <= 693 - 40
    assert d.minimumSizeHint().height() <= 640
    d.close()


def test_metin_acilinca_pencere_ekranda_kalir(qapp) -> None:
    """Büyüyen pencerenin "Geri" ve "Kapat" düğmeleri ekranın altında kalıyordu (24.12.2026)."""
    d = hd.HakkindaDialog()
    d.show()
    alan = d.screen().availableGeometry()
    d.move(alan.right() - 200, alan.bottom() - 300)
    d.metni_goster(hd.LISANS_DOSYASI)
    qapp.processEvents()
    assert d.height() > 400
    assert alan.contains(d.frameGeometry())
    d.close()


def test_denetim_kutusu_saklanir(qapp) -> None:
    d = hd.HakkindaDialog()
    assert d.denetim_kutusu.isChecked()
    d.denetim_kutusu.setChecked(False)
    d.close()
    assert ayarlar.guncelleme_denetimi_acik() is False
    assert not hd.HakkindaDialog().denetim_kutusu.isChecked()


@pytest.mark.parametrize("destek", [True, False])
def test_denetim_kutusu_yalniz_guncelleyen_platformda(qapp, monkeypatch, destek) -> None:
    monkeypatch.setattr(hd.sistem, "guncelleme_destekleniyor", lambda: destek)
    d = hd.HakkindaDialog()
    d.show()
    assert d.denetim_kutusu.isVisible() is destek
    d.close()


def test_ilk_sayfa_boyu_icerige_gore(qapp) -> None:
    d = hd.HakkindaDialog()
    d.show()
    qapp.processEvents()
    ilk = d.height()
    son = d.denetim_kutusu if d.denetim_kutusu.isVisible() else d.lisans_btn
    bosluk = d.kapat_btn.mapTo(d, d.kapat_btn.rect().topLeft()).y() - son.mapTo(d, son.rect().bottomLeft()).y()
    assert 0 < bosluk <= 40
    d.lisans_btn.click()
    assert d.height() > ilk
    d.geri_btn.click()
    assert d.height() == ilk
    d.close()


@pytest.mark.parametrize("acik, beklenen", [(True, 1), (False, 0)])
def test_kapaliyken_acilista_ag_istegi_yok(qapp, monkeypatch, acik, beklenen) -> None:
    from PyQt6.QtWidgets import QWidget

    baslatilan: list[int] = []

    class _Sahte:
        class found:
            @staticmethod
            def connect(_f) -> None:
                pass

        def start(self) -> None:
            baslatilan.append(1)

    monkeypatch.setattr(update_flow, "_CheckThread", _Sahte)
    monkeypatch.setattr(update_flow.sys, "frozen", True, raising=False)
    monkeypatch.setattr(update_flow.sistem, "guncelleme_destekleniyor", lambda: True)
    ayarlar.yaz("guncelleme_denetimi", acik)
    pencere = QWidget()
    update_flow.UpdateFlow(pencere).start()
    assert len(baslatilan) == beklenen
