"""MCP kullanım rehberi: bağlanınca açılır, örnek cümle kopyalanır, kurulum bitişinde tek başına gösterilir.

Gerçek ayar dosyalarına dokunulmaz: profil klasörleri `tmp_path` altında, pencereler sahte.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import main as ana  # noqa: E402
from src.ui.dialogs import mcp_kullanim_dialog as mk  # noqa: E402
from src.ui.dialogs.ayarlar_dialog import AyarlarDialog  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def dlg(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    (tmp_path / "ad").mkdir()
    (tmp_path / "up" / ".cursor").mkdir(parents=True)
    d = AyarlarDialog(ortam={"APPDATA": str(tmp_path / "ad"), "USERPROFILE": str(tmp_path / "up")})
    d.acilan, d.bilgiler = [], []
    d._evet_mi = lambda _soru: True
    d._kullanim_goster = lambda adlar="": d.acilan.append(adlar)
    d._bilgi = d.bilgiler.append
    yield d
    d.close()


def _sec(d, kimlik: str) -> None:
    for satir in range(d.tablo.rowCount()):
        if d.tablo.item(satir, 0).data(Qt.ItemDataRole.UserRole) == kimlik:
            d.tablo.selectRow(satir)
            return
    raise AssertionError(kimlik)


def test_baglaninca_rehber_acilir_kaldirinca_acilmaz(dlg):
    _sec(dlg, "cursor")
    assert dlg.islem("kur")["yazildi"] is True
    assert dlg.acilan == ["Cursor"] and dlg.bilgiler == []
    _sec(dlg, "cursor")
    assert dlg.islem("kaldir")["yazildi"] is True
    assert dlg.acilan == ["Cursor"] and len(dlg.bilgiler) == 1


def test_baglanti_yazilamazsa_rehber_degil_hata_iletisi(dlg, monkeypatch):
    from src.mcp_server import istemciler

    monkeypatch.setattr(istemciler, "uygula", lambda _p: {"yazildi": False, "mesaj": "yazılamadı"})
    _sec(dlg, "cursor")
    dlg.islem("kur")
    assert dlg.acilan == [] and dlg.bilgiler == ["yazılamadı"]


def test_ayarlardan_yeniden_acilir(dlg):
    dlg.kullanim_btn.click()
    assert dlg.acilan == [""]


def test_rehber_icerigi_kopyalama_ve_boyut(qapp):
    d = mk.McpKullanimDialog(None, "Claude Desktop")
    try:
        assert "Claude Desktop" in d.baglandi_etiketi.text() and not d.baglandi_etiketi.isHidden()
        assert len(d.kopyala_dugmeleri) == len(mk.ADIMLAR)
        for dugme, (_b, _a, ornek) in zip(d.kopyala_dugmeleri, mk.ADIMLAR):
            dugme.click()
            assert QApplication.clipboard().text() == ornek
            assert [x.text() for x in d.kopyala_dugmeleri].count("Kopyalandı") == 1
        assert d.minimumWidth() <= 1280 and d.sizeHint().height() <= 720
        d.show()
        qapp.processEvents()
        assert d.kaydirma.horizontalScrollBar().maximum() == 0
        d.tamam_btn.click()
        assert not d.isVisible()
    finally:
        d.close()
    bos = mk.McpKullanimDialog()
    assert bos.baglandi_etiketi.isHidden()
    bos.close()


@pytest.mark.parametrize("deger, beklenen", [
    (["claude_desktop,cursor"], "Claude Desktop, Cursor"), (["sahte<b>"], ""), ([], "")])
def test_komut_satiri_yalniz_rehberi_acar(qapp, monkeypatch, deger, beklenen):
    gorulen = []

    class Sahte:
        def __init__(self, _ust, adlar):
            gorulen.append(adlar)

        def setStyleSheet(self, _s):  # noqa: N802 (Qt adı)
            pass

        def exec(self):
            return 1

    argv = [ana.KULLANIM_REHBERI_SECENEGI, *deger]
    assert ana.kullanim_rehberi_isteniyor(argv) and not ana.kullanim_rehberi_isteniyor(["--mcp"])
    assert ana.kullanim_rehberi_calistir(argv, Sahte) == 0
    assert gorulen == [beklenen]


def test_kurulum_sihirbazi_rehberi_yalniz_baglanti_varsa_gosterir():
    iss = (Path(__file__).resolve().parent.parent / "packaging" / "ekle_setup.iss").read_text(encoding="utf-8-sig")
    satir = next(s for s in iss.splitlines()
                 if s.startswith("Filename") and ana.KULLANIM_REHBERI_SECENEGI in s)
    assert "Check: IstemciBaglandi" in satir and "skipifsilent" in satir and "nowait" not in satir
    assert "BaglananKimlikler := Secilen;" in iss
