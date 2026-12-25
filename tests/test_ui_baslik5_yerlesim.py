"""Başlık 5 — 1280×720 yerleşim duman testi (yapay/offscreen).

Gerçek ekran gerekmez: `QT_QPA_PLATFORM=offscreen`. Ollama'ya bağlanılmaz (`poll_ollama=False`),
profil klasörleri tmp'ye yönlendirilir. Yalnız yerleşim/ölçü denetlenir; dosya yazılmaz.
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog  # noqa: E402

from src.ui.dialogs.ayarlar_dialog import AyarlarDialog  # noqa: E402
from src.ui.dialogs.mcp_bilgi_dialog import McpBilgiDialog  # noqa: E402
from src.ui.dialogs.mcp_onay_dialog import McpOnayDialog  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402

#: Test edilen hedef çözünürlük (en küçük desteklenen pencere).
EN, BOY = 1280, 720


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Panelin `QSettings`i geçici INI dosyasına yönlendirilir (gerçek kayıt defterine yazılmaz)."""
    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))
    if sys.platform != "darwin":     # Mac'te Windows taklidi pencereyi kurarken süreci düşürüyor
        monkeypatch.setattr("src.plat._ZORLA", "windows")


@pytest.fixture()
def sahte_ortam(tmp_path: Path) -> dict:
    """Yapay kullanıcı profili: istemci ayar klasörleri tmp'de (gerçek profile dokunulmaz)."""
    for alt in ("appdata/Claude", "ev/.cursor", "appdata/Code/User", "ev/.gemini", "local"):
        (tmp_path / alt).mkdir(parents=True, exist_ok=True)
    return {
        "APPDATA": str(tmp_path / "appdata"),
        "USERPROFILE": str(tmp_path / "ev"),
        "LOCALAPPDATA": str(tmp_path / "local"),
        "HOME": str(tmp_path / "ev"),
    }


def _sag_kenar_pencerede_mi(btn, pencere) -> bool:
    """Düğmenin sağ kenarı pencere genişliğini aşıyor mu?"""
    sag = btn.mapTo(pencere, QPoint(btn.width(), 0)).x()
    return sag <= pencere.width()


# --------------------------------------------------------------------------- #
# Ana pencere
# --------------------------------------------------------------------------- #


def test_ana_pencere_dugmeleri_1280x720_icinde(qapp) -> None:
    """`ayarlar_btn`, `open_case_btn` görünür ve sağ kenarı pencereyi aşmıyor."""
    pencere = MainWindow(poll_ollama=False, show_summary=False)
    try:
        pencere.resize(EN, BOY)
        pencere.show()
        qapp.processEvents()

        assert pencere.width() <= EN and pencere.height() <= BOY
        for ad in ("ayarlar_btn", "open_case_btn"):
            btn = getattr(pencere, ad)
            assert btn.isVisible(), f"{ad} görünmüyor"
            assert btn.width() > 0 and btn.height() > 0, f"{ad} sıfır boyutlu"
            assert _sag_kenar_pencerede_mi(btn, pencere), f"{ad} pencerenin dışına taşıyor"

        # Düğmeler üst çubukta: üst üste binmemeli (yatay sıra korunur)
        dugmeler = [pencere.ayarlar_btn, pencere.open_case_btn]
        sol_kenarlar = [b.mapTo(pencere, QPoint(0, 0)).x() for b in dugmeler]
        assert sol_kenarlar == sorted(sol_kenarlar)
    finally:
        pencere.close()


# --------------------------------------------------------------------------- #
# İletişim kutuları
# --------------------------------------------------------------------------- #


def test_ayarlar_dialog_ekrana_sigar(qapp, sahte_ortam) -> None:
    """`AyarlarDialog`: sizeHint ve minimumSize 1280×720'yi aşmaz; show/close hatasız."""
    kutu = AyarlarDialog(ortam=sahte_ortam)
    try:
        # Pencere açık `resize(760, 660)` ile açılır; sizeHint tablo/yazı tipi
        # durumuna göre (tam pakette 788'e) büyüyebilir ama gerçek boyutu belirlemez.
        # Ekrana sığmayı belirleyenler: açılış boyutu ve yerleşimin asgari boyutu.
        assert kutu.size().width() <= EN
        assert kutu.size().height() <= BOY
        assert kutu.minimumSizeHint().width() <= EN
        assert kutu.minimumSizeHint().height() <= BOY, (kutu.minimumSizeHint(), kutu.size())
        assert kutu.minimumSize().width() <= EN
        assert kutu.minimumSize().height() <= BOY
        kutu.show()
        qapp.processEvents()
        assert kutu.isVisible()
    finally:
        kutu.close()


def test_mcp_onay_dialog_ekrana_sigar(qapp) -> None:
    """`McpOnayDialog`: ölçüler 1280×720'yi aşmaz; show/close hatasız."""
    kutu = McpOnayDialog({"onayli": False, "onay_kaynagi": "yok"}, "dilekce.docx", 3)
    try:
        assert kutu.sizeHint().width() <= EN
        assert kutu.sizeHint().height() <= BOY
        assert kutu.minimumSize().width() <= EN
        assert kutu.minimumSize().height() <= BOY
        kutu.show()
        qapp.processEvents()
        assert kutu.isVisible()
    finally:
        kutu.close()


def test_mcp_bilgi_dialog_ekrana_sigar(qapp) -> None:
    """`McpBilgiDialog`: ölçüler 1280×720'yi aşmaz; show/close hatasız."""
    kutu = McpBilgiDialog()
    try:
        assert isinstance(kutu, QDialog)
        assert kutu.sizeHint().width() <= EN
        assert kutu.sizeHint().height() <= BOY
        assert kutu.minimumSize().width() <= EN
        assert kutu.minimumSize().height() <= BOY
        kutu.show()
        qapp.processEvents()
        assert kutu.isVisible()
    finally:
        kutu.close()
