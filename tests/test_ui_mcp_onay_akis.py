"""SIRA5C C3 — ana pencereden MCP onay akışı: bağlam, onay verme/geri çekme, menü.

Pencere gerçekten açılmaz (`exec()` sahte); onay kaydı geçici klasöre yazılır. Ollama gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from src.mcp_server import onay  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from tests._session_yardim import oturum_kur  # noqa: E402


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


@pytest.fixture(autouse=True)
def onay_klasoru(tmp_path, monkeypatch):
    """Onay kayıtları gerçek profil klasörüne DEĞİL, geçici klasöre yazılır."""
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))
    monkeypatch.delenv("EKLE_MCP_ONAY", raising=False)


def _sahte(secim):
    """`exec()` hiçbir şey yapmayan, seçimi sabit sahte onay penceresi sınıfı."""

    class _Sahte:
        def __init__(self, durum, dilekce_adi, belge_sayisi, parent=None) -> None:
            self.durum = durum
            self.dilekce_adi = dilekce_adi
            self.belge_sayisi = belge_sayisi
            self.secim = secim

        def exec(self) -> int:
            return 1

    return _Sahte


def _pencere(oturum) -> MainWindow:
    return MainWindow(session=oturum, poll_ollama=False, show_summary=False)


def _kimlik_surum(oturum) -> tuple[str, str]:
    motor = oturum.engine
    return onay.dava_kimligi(motor.petition, motor.client_folder), onay.metin_surumu(oturum)


def _hazir_oturum(tmp_path):
    """Analiz + kararlar + indeksleme bitmiş oturum (onay bağlamı hazır)."""
    oturum = oturum_kur(tmp_path)
    oturum.decide()
    oturum.index()
    return oturum


def test_onayla_onay_kaydedilir(qapp, tmp_path) -> None:
    oturum = _hazir_oturum(tmp_path)
    pencere = _pencere(oturum)
    try:
        assert pencere.mcp_onay_ac(dialog_sinifi=_sahte("onayla")) == "onayla"
        kimlik, surum = _kimlik_surum(oturum)
        assert onay.durum(kimlik, surum)["onayli"] is True
        assert "onay verildi" in pencere.top_status.text()
    finally:
        pencere.close()


def test_geri_cek_onayi_kaldirir(qapp, tmp_path) -> None:
    oturum = _hazir_oturum(tmp_path)
    pencere = _pencere(oturum)
    try:
        pencere.mcp_onay_ac(dialog_sinifi=_sahte("onayla"))
        assert pencere.mcp_onay_ac(dialog_sinifi=_sahte("geri_cek")) == "geri_cek"
        kimlik, surum = _kimlik_surum(oturum)
        assert onay.durum(kimlik, surum)["onayli"] is False
        assert "geri çekildi" in pencere.top_status.text()
    finally:
        pencere.close()


def test_kapat_secimi_islem_yapmaz(qapp, tmp_path) -> None:
    """Pencere kapatılırsa (secim None) onay yazılmaz."""
    oturum = _hazir_oturum(tmp_path)
    pencere = _pencere(oturum)
    try:
        assert pencere.mcp_onay_ac(dialog_sinifi=_sahte(None)) is None
        kimlik, surum = _kimlik_surum(oturum)
        assert onay.durum(kimlik, surum)["onayli"] is False
    finally:
        pencere.close()


def test_dava_yokken_bilgi_kutusu(qapp, monkeypatch) -> None:
    """Dava seçilmemişse onay verilemez; kullanıcıya kısa bilgi gösterilir."""
    cagri: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "information",
                        lambda *a, **_k: cagri.append(a) or QMessageBox.StandardButton.Ok)
    pencere = _pencere(CaseSession(use_llm=False, ocr=False))
    try:
        assert pencere.mcp_onay_ac(dialog_sinifi=_sahte("onayla")) is None
        assert len(cagri) == 1
        assert "analiz edin" in str(cagri[0][2])
    finally:
        pencere.close()


def test_onay_baglanti_penceresindeki_bolumden_verilir(qapp, tmp_path) -> None:
    """Onay, "Yapay Zekâ Uygulamasına Bağla" penceresindeki bölümden açılır ("Dava ▾" menüsü yok)."""
    from src.ui.dialogs.ayarlar_dialog import AyarlarDialog

    pencere = _pencere(CaseSession(use_llm=False, ocr=False))
    try:
        assert not hasattr(pencere, "dava_btn")
        assert pencere.ayarlar_btn.text() == "Yapay Zekâ Uygulamasına Bağla"
        assert pencere.ayarlar_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor

        dlg = AyarlarDialog(ortam={"APPDATA": str(tmp_path), "USERPROFILE": str(tmp_path)})
        assert not dlg.onay_btn.isEnabled()              # bağlanmadan önce pasif
        acildi: list[int] = []
        dlg.dava_onayi_bagla(lambda: (True, "dilekce.docx: onay verilmedi"), lambda: acildi.append(1))
        assert dlg.onay_btn.isEnabled()
        assert "onay verilmedi" in dlg.onay_durumu.text()
        dlg.onay_btn.click()
        assert acildi == [1]

        dava_var, metin = pencere._mcp_onay_ozeti()      # dava yokken düğme pasif kalır
        assert dava_var is False and "analiz edin" in metin
        dlg.close()
    finally:
        pencere.close()
