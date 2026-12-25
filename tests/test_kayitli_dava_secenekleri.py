"""D6/KUSUR-5 — kayıtlı dava açıldıktan sonra onay kutuları MOTOR değerlerini gösterir.

Offscreen; yapay dava (`tests/_session_yardim.py`), Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.session import CaseSession  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from tests._session_yardim import oturum_kur  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    """Panel ayarları gerçek kayıt defterine yazmasın (test_ui.py ile aynı izolasyon)."""
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings",
                        lambda *_a, **_k: QSettings(QSettings.Format.IniFormat,
                                                    QSettings.Scope.UserScope, "EKLE", "EKLE"))


def _kaydet(tmp_path: Path, use_llm: bool, translate: bool) -> Path:
    """Seçenekleri verilen değerlerle kayıtlı bir oturum dosyası üretir."""
    s = oturum_kur(tmp_path, use_llm=False, analiz=False)
    s.engine.use_llm = use_llm
    s.engine.translate_enabled = translate
    dosya = tmp_path / "kayit.json"
    s.save(dosya)
    return dosya


def test_kapali_secenekler_kayittan_sonra_kutulara_yansir(qapp, tmp_path: Path, monkeypatch) -> None:
    """D6/KUSUR-5: `use_llm=False`, `translate_enabled=False` kaydedilmiş oturum açılınca
    iki onay kutusu da işaretsiz olur (pencere varsayılanı işaretli olsa bile)."""
    import src.ui.main_window as mw

    dosya = _kaydet(tmp_path, use_llm=False, translate=False)
    temiz = CaseSession()   # varsayılan: use_llm=True, translate_enabled=True
    assert temiz.engine.use_llm is True and temiz.engine.translate_enabled is True
    pencere = MainWindow(session=temiz, poll_ollama=False, show_summary=False)
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(dosya), "")))
    monkeypatch.setattr(mw.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    try:
        assert pencere.left.llm_check.isChecked() is True
        assert pencere.export_panel.translate_check.isChecked() is True
        pencere.open_saved_case()

        assert temiz.engine.use_llm is False
        assert temiz.engine.translate_enabled is False
        assert pencere.left.llm_check.isChecked() is False, "kutu motor değerini göstermeli"
        assert pencere.export_panel.translate_check.isChecked() is False, "kutu motor değerini göstermeli"
    finally:
        pencere.close()


def test_acik_secenekler_isaretli_kalir(qapp, tmp_path: Path, monkeypatch) -> None:
    """D6/KUSUR-5 (ters yön): açık seçeneklerle kaydedilen oturumda kutular işaretli kalır."""
    import src.ui.main_window as mw

    dosya = _kaydet(tmp_path, use_llm=True, translate=True)
    temiz = CaseSession()
    pencere = MainWindow(session=temiz, poll_ollama=False, show_summary=False)
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(dosya), "")))
    monkeypatch.setattr(mw.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    # Önce kutuları elle kapat: açılış motorun (True) değerini geri getirmeli.
    pencere.left.llm_check.setChecked(False)
    pencere.export_panel.translate_check.setChecked(False)
    try:
        pencere.open_saved_case()

        assert temiz.engine.use_llm is True and temiz.engine.translate_enabled is True
        assert pencere.left.llm_check.isChecked() is True
        assert pencere.export_panel.translate_check.isChecked() is True
    finally:
        pencere.close()
