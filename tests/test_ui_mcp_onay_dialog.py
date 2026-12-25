"""SIRA5C C1 — MCP onay penceresi (`McpOnayDialog`) testleri. Ollama gerekmez, pencere açılmaz."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import yasal_metinler  # noqa: E402
from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panel ayarları geçici INI dosyasına yönlendirilir (gerçek kayıt defterine yazılmaz)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def _durum(onayli: bool = False, kaynak: str = "yok", zaman=None) -> dict:
    """`onay.durum(...)` sözlüğünün yapay karşılığı."""
    return {
        "dava_kimligi": "0123456789abcdef",
        "metin_surumu": "abcdef012345",
        "onayli": onayli,
        "onay_kaynagi": kaynak,
        "onay_zamani": zaman,
        "onaylanan_metin_surumu": None,
    }


def _pencere(durum: dict) -> McpOnayDialog:
    return McpOnayDialog(durum, "dilekce.docx", 4)


def test_dort_durum_metni(qapp) -> None:
    """Onay durumunun dört hâli kullanıcıya doğru metinle anlatılır."""
    dosya = _pencere(_durum(True, "dosya", "06.11.2026 10:00"))
    assert dosya.durum_etiketi.text() == "Bu dava için onay verildi (06.11.2026 10:00)."

    ortam = _pencere(_durum(True, "ortam"))
    assert ortam.durum_etiketi.text() == (
        "Bu dava için onay bilgisayar yapılandırmasıyla verilmiş; buradan geri çekilemez."
    )

    degisti = _pencere(_durum(False, "surum_degisti"))
    assert degisti.durum_etiketi.text() == (
        "Klasördeki belgeler değiştiği için önceki onay geçersiz; yeniden onay gerekir."
    )

    yok = _pencere(_durum())
    assert yok.durum_etiketi.text() == "Bu dava için henüz onay verilmedi."


def test_onayla_dugmesi_kutu_isaretlenmeden_pasif(qapp) -> None:
    """Onayla düğmesi ancak kutu işaretlenince etkinleşir."""
    dlg = _pencere(_durum())
    assert dlg.onayla_btn.isEnabled() is False
    dlg.kutu.setChecked(True)
    assert dlg.onayla_btn.isEnabled() is True


def test_onayla_secimi_doner(qapp) -> None:
    """Onayla'ya basınca seçim 'onayla' olur; pencere onay YAZMAZ."""
    dlg = _pencere(_durum())
    assert dlg.secim is None
    dlg.kutu.setChecked(True)
    dlg.onayla_btn.click()
    assert dlg.secim == "onayla"


def test_geri_cek_yalniz_dosya_onayinda_gorunur(qapp) -> None:
    """Geri çek düğmesi yalnız dosyadan verilmiş onayda görünür."""
    dosya = _pencere(_durum(True, "dosya", "06.11.2026 10:00"))
    assert not dosya.geri_cek_btn.isHidden()
    assert dosya.kutu.isHidden() and dosya.onayla_btn.isHidden()

    ortam = _pencere(_durum(True, "ortam"))
    assert ortam.geri_cek_btn.isHidden()

    yok = _pencere(_durum())
    assert yok.geri_cek_btn.isHidden()
    assert not yok.kutu.isHidden()


def test_geri_cek_secimi_doner(qapp) -> None:
    dlg = _pencere(_durum(True, "dosya", "06.11.2026 10:00"))
    dlg.geri_cek_btn.click()
    assert dlg.secim == "geri_cek"


def test_metin_ve_ozet(qapp) -> None:
    """Sorumluluk reddi pencerede görünür, özet dava bilgisini verir."""
    dlg = _pencere(_durum())
    metin = dlg.metin.toPlainText()
    assert "6698 sayılı" in metin
    assert dlg.metin.isReadOnly() is True
    assert dlg.ozet.text() == "Dilekçe: dilekce.docx · 4 belge"
    assert dlg.windowTitle() == "Yapay zekâ uygulamasıyla metin paylaşımı — onay"
    assert yasal_metinler.ONAY_KAPSAMI[:20] in dlg.kapsam.text()


def test_kapat_secim_dondurmez(qapp) -> None:
    dlg = _pencere(_durum())
    dlg.kapat_btn.click()
    assert dlg.secim is None
