"""SIRA5F F2 — Ağaçta “Çeviri hazır” rozeti (çeviri askıya alma açığı).

Yerel çeviri ASKIDAYKEN istemci (MCP) çevirisi gelmiş belgeler dışa aktarmada çevirili yer alır; ağaçta
“Dil” hücresinin sonunda “✓” ve satır ipucunda “Çeviri hazır…” görünür. Çeviri yoksa işaret YOKTUR;
çeviri kaldırılınca işaret kalkar. Yalnız OKUMA (denetleyicinin `translations` sözlüğü ve
`ceviri_izinli` sorgusu); eşleşme durumu değiştirilmez. Offscreen Qt; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import features  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets.match_tree import (  # noqa: E402
    C_LANG, C_NAME, CEVIRI_HAZIR_IPUCU, CEVIRI_HAZIR_ISARET, ROLE_MATCH)
from tests.test_ceviri_askiya import _eslesmis  # noqa: E402

CEVIRI_METNI = "Yapay Türkçe çeviri metni."


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panel ayarları gerçek kayıt defterine yazılmasın (tests/test_ui.py ile aynı yalıtım)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def _satir(tree, match_id: str):
    """Ağaçta verilen eşleşmenin belge satırını bulur (yoksa test açık mesajla düşer)."""
    for i in range(tree.topLevelItemCount()):
        grup = tree.topLevelItem(i)
        for j in range(grup.childCount()):
            cocuk = grup.child(j)
            if cocuk.data(C_NAME, ROLE_MATCH) == match_id:
                return cocuk
    raise AssertionError(f"Eşleşme satırı ağaçta yok: {match_id}")


def _pencere_ac(oturum, tmp_path: Path) -> MainWindow:
    """Yapay dava penceresi (görünmez Qt); test sonunda kapatılır."""
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    win.refresh_all()
    QApplication.processEvents()
    return win


def test_ceviri_hazirsa_dil_sutununda_isaret_ve_ipucu(qapp, tmp_path: Path, monkeypatch) -> None:
    """İstemci çevirisi hazır olunca “Dil” metni “✓” ile biter; ipucu “Çeviri hazır” der."""
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", False)      # yerel çeviri askıda
    oturum, m1 = _eslesmis(tmp_path)
    win = _pencere_ac(oturum, tmp_path)
    try:
        assert _satir(win.tree, m1.id).text(C_LANG).endswith(CEVIRI_HAZIR_ISARET) is False

        oturum.set_client_translation([m1.id], CEVIRI_METNI)
        win.tree.refresh()
        QApplication.processEvents()

        satir = _satir(win.tree, m1.id)
        assert satir.text(C_LANG).endswith(CEVIRI_HAZIR_ISARET), satir.text(C_LANG)
        assert "Çeviri hazır" in satir.toolTip(C_LANG)
        assert satir.toolTip(C_LANG) == CEVIRI_HAZIR_IPUCU
    finally:
        win.close()


def test_cevirisiz_yabanci_belgede_isaret_yok(qapp, tmp_path: Path, monkeypatch) -> None:
    """Çevirisi olmayan yabancı belgede ne “✓” ne “Çeviri hazır” ipucu bulunur."""
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", False)
    oturum, m1 = _eslesmis(tmp_path)
    win = _pencere_ac(oturum, tmp_path)
    try:
        satir = _satir(win.tree, m1.id)
        assert CEVIRI_HAZIR_ISARET not in satir.text(C_LANG), satir.text(C_LANG)
        assert "Çeviri hazır" not in satir.toolTip(C_LANG)
        assert satir.text(C_LANG).strip(), "dil adı yine görünmeli"
    finally:
        win.close()


def test_ceviri_kaldirilinca_isaret_kalkar(qapp, tmp_path: Path, monkeypatch) -> None:
    """`clear_client_translation` sonrası “✓” ve ipucu geri çekilir."""
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", False)
    oturum, m1 = _eslesmis(tmp_path)
    win = _pencere_ac(oturum, tmp_path)
    try:
        oturum.set_client_translation([m1.id], CEVIRI_METNI)
        win.tree.refresh()
        assert _satir(win.tree, m1.id).text(C_LANG).endswith(CEVIRI_HAZIR_ISARET)

        kaldirilan = oturum.clear_client_translation([m1.id])
        assert kaldirilan == [m1.id], kaldirilan
        win.tree.refresh()
        QApplication.processEvents()

        satir = _satir(win.tree, m1.id)
        assert CEVIRI_HAZIR_ISARET not in satir.text(C_LANG), satir.text(C_LANG)
        assert "Çeviri hazır" not in satir.toolTip(C_LANG)
    finally:
        win.close()
