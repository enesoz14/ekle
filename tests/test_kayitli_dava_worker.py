"""D12/KUSUR-15 — kayıtlı dava açılışında klasör yeniden okuma arka planda çalışır.

`open_saved_case`, çalışma kopyaları silinmiş oturumda `index()` + `match()` çağırır; bu iş
büyük/OCR'lı klasörde arayüzü donduruyordu. Test: iş YALNIZ arka plan iş parçacığında yapılır
(ana iş parçacığında index/match çağrılmaz), bitince arayüz yenilenir.

Offscreen; yapay dava (`tests/_session_yardim.py`), Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import json
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import SessionStage  # noqa: E402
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


def _kayitli_oturum_eksik_belgeyle(tmp_path: Path) -> tuple[CaseSession, Path]:
    """Eşleşmiş yapay oturumu kaydeder, sonra bir belgenin çalışma kopyası yolunu bozar.

    Böylece açılışta `YENIDEN_OKUMA_UYARISI` doğar ve klasör yeniden okunur (D1/KUSUR-1 yolu).
    """
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    dosya = tmp_path / "kayit.json"
    s.save(dosya)
    veri = json.loads(dosya.read_text(encoding="utf-8"))
    assert veri["documents"], "yapay davada indekslenmiş belge olmalı"
    veri["documents"][0]["path"] = str(tmp_path / "silinmis" / "yok.pdf")
    dosya.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    return s, dosya


def _pencere_kur(s: CaseSession, dosya: Path, monkeypatch):
    import src.ui.main_window as mw

    pencere = MainWindow(session=s, poll_ollama=False, show_summary=False)
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(dosya), "")))
    monkeypatch.setattr(mw.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(mw.QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    return pencere


def _worker_bitene_kadar_bekle(pencere, zaman_ms: int = 20000) -> None:
    """Arka plan işçisini bekler ve sıraya girmiş sinyalleri ana iş parçacığında işler."""
    w = pencere._worker
    assert w is not None, "yeniden okuma arka plan işçisiyle yapılmalı"
    assert w.wait(zaman_ms), "arka plan işçisi zamanında bitmedi"
    for _ in range(400):
        QApplication.processEvents()
        if not pencere._busy:
            break
    assert pencere._busy is False, "işçi bitince pencere meşgul kalmamalı"


def test_yeniden_okuma_arka_planda_worker_ile_yapilir(qapp, tmp_path: Path, monkeypatch) -> None:
    """index()+match() ana iş parçacığında DEĞİL, `TaskWorker` içinde çağrılır."""
    s, dosya = _kayitli_oturum_eksik_belgeyle(tmp_path)
    ana = threading.main_thread()
    cagrilar: list[tuple[str, threading.Thread]] = []

    gercek_index, gercek_match = s.index, s.match

    def sahte_index(progress=None, cancel=None):
        cagrilar.append(("index", threading.current_thread()))
        return gercek_index(progress, cancel)

    def sahte_match(progress=None, cancel=None):
        cagrilar.append(("match", threading.current_thread()))
        return gercek_match(progress, cancel)

    monkeypatch.setattr(s, "index", sahte_index)
    monkeypatch.setattr(s, "match", sahte_match)

    # Kırmızı ölçüt: açılış dönmeden iş yapılıyorsa çağrılar burada görünür (ana iş parçacığı).
    pencere = _pencere_kur(s, dosya, monkeypatch)
    try:
        pencere.open_saved_case()
        assert pencere._worker is not None, "yeniden okuma worker'a taşınmalı"
        assert pencere._busy is True, "açılış sürerken pencere meşgul olmalı (iptal edilebilir)"
        assert pencere._worker.cancel_token is pencere._cancel
        # İşçi hızlı makinede bu satırdan önce başlayabilir: ölçüt "çağrılmadı" değil, "ana iş parçacığında çağrılmadı".
        assert all(t is not ana for _, t in cagrilar), "index/match ana iş parçacığında çağrılmamalı"

        _worker_bitene_kadar_bekle(pencere)

        assert [ad for ad, _ in cagrilar] == ["index", "match"], cagrilar
        assert all(t is not ana for _, t in cagrilar), "index/match ana iş parçacığında çalışmamalı"
        assert s.stage == SessionStage.MATCHED
        assert s.engine.matching is not None, "klasör gerçekten yeniden okunmalı"
        assert pencere.tree.topLevelItemCount() > 0, "bitince ağaç yeniden dolmalı"
        assert pencere.left.llm_check.isChecked() == bool(s.engine.use_llm)
        assert pencere.export_panel.translate_check.isChecked() == bool(s.engine.translate_enabled)
    finally:
        if pencere._worker is not None and pencere._worker.isRunning():
            pencere._cancel.cancel()
            pencere._worker.wait(20000)
        if pencere._prog is not None:       # 0,9 sn sonra kendisi kapanır; sonraki teste açık pencere kalmasın
            pencere._prog.accept()
        pencere.close()


def test_yeniden_okuma_gerekmeyen_oturum_worker_kurmaz(qapp, tmp_path: Path, monkeypatch) -> None:
    """Belgeler yerindeyse açılış yine senkron kalır (gereksiz iş parçacığı kurulmaz)."""
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    s.match()
    dosya = tmp_path / "saglam.json"
    s.save(dosya)

    temiz = CaseSession()
    pencere = _pencere_kur(temiz, dosya, monkeypatch)
    try:
        pencere.open_saved_case()
        assert pencere._worker is None, "yeniden okuma yoksa worker kurulmamalı"
        assert pencere._busy is False
        assert temiz.engine.matching is not None, "dosyadaki eşleştirme yüklenmeli"
    finally:
        pencere.close()
