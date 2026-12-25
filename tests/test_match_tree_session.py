"""U4c — `MatchTree` yazma çağrılarının oturum API'sine taşınması.

Offscreen; yapay dava (`tests/_session_yardim.py`), Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # offscreen eklentisinde yazı tipi bulunsun

from pathlib import Path  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.models.schemas import MatchStatus, SessionStage  # noqa: E402
from src.session import CaseSession  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets.match_tree import C_TR, MatchTree  # noqa: E402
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


def _eslesmis_oturum(tmp_path: Path) -> CaseSession:
    """Eşleştirmesi yapılmış yapay oturum (MATCHED)."""
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    assert s.engine.matching is not None and s.engine.matching.matches
    return s


def _ilk_eslesme(s: CaseSession):
    return sorted(s.engine.matching.matches, key=lambda m: (m.annex_number, m.order_in_annex))[0]


class _SahteOge:
    """`_on_item_changed` için asgari QTreeWidgetItem taklidi."""

    def __init__(self, match_id: str, isaretli: bool) -> None:
        self._mid = match_id
        self._isaretli = isaretli

    def data(self, _col: int, _role: int):
        return self._mid

    def checkState(self, _col: int):  # noqa: N802 (Qt adı)
        return Qt.CheckState.Checked if self._isaretli else Qt.CheckState.Unchecked


def test_mutasyonlar_oturum_uzerinden_gider(qapp, tmp_path: Path, monkeypatch) -> None:
    """session verilince üç yazma noktası session yöntemlerini çağırır, ctl'yi çağırmaz."""
    s = _eslesmis_oturum(tmp_path)
    ctl = s.engine
    mid = _ilk_eslesme(s).id

    # Denetleyicinin mutasyon yöntemleri doğrudan çağrılırsa yakalansın.
    monkeypatch.setattr(ctl, "set_status", MagicMock(side_effect=AssertionError("ctl.set_status çağrıldı")))
    monkeypatch.setattr(ctl, "set_translate", MagicMock(side_effect=AssertionError("ctl.set_translate çağrıldı")))
    monkeypatch.setattr(ctl, "move_match", MagicMock(side_effect=AssertionError("ctl.move_match çağrıldı")))

    sahte = MagicMock()
    agac = MatchTree(ctl, session=sahte)

    assert agac._set_status(mid, MatchStatus.USER_CONFIRMED) is None
    sahte.set_status.assert_called_once_with(mid, MatchStatus.USER_CONFIRMED)

    agac._on_item_changed(_SahteOge(mid, True), C_TR)
    sahte.set_translate.assert_called_once_with(mid, True)

    agac.drop_match(mid, 2, 0)
    sahte.move.assert_called_once_with(mid, 2, 0)
    assert sahte.set_translate.call_count == 1
    assert sahte.set_status.call_count == 1


def test_session_yoksa_eski_yol_kullanilir(qapp, tmp_path: Path, monkeypatch) -> None:
    """session=None (geriye uyum): eski `ctl` yazma yolu çalışır."""
    s = _eslesmis_oturum(tmp_path)
    ctl = s.engine
    mid = _ilk_eslesme(s).id

    izle = MagicMock(side_effect=ctl.set_status)
    monkeypatch.setattr(ctl, "set_status", izle)

    agac = MatchTree(ctl)
    assert agac.session is None
    agac._set_status(mid, MatchStatus.USER_CONFIRMED)

    izle.assert_called_once_with(mid, MatchStatus.USER_CONFIRMED)
    assert ctl.match_by_id(mid).status == MatchStatus.USER_CONFIRMED


def test_drop_match_exported_asamayi_matched_e_indirir(qapp, tmp_path: Path) -> None:
    """Eşleşme düzeltmesi yapıldığında çıktı yeniden üretilmeli: EXPORTED → MATCHED."""
    s = _eslesmis_oturum(tmp_path)
    mid = _ilk_eslesme(s).id
    s.stage = SessionStage.EXPORTED

    agac = MatchTree(s.engine, session=s)
    hedef = 1 if s.engine.match_by_id(mid).annex_number != 1 else 2
    agac.drop_match(mid, hedef, None)

    assert s.stage == SessionStage.MATCHED
    assert s.engine.match_by_id(mid).annex_number == hedef


def test_asama_matched_altinda_slotlar_cokmez_gercek_oturum(qapp, tmp_path: Path) -> None:
    """D1/D8: eşleştirme hiç yapılmamış (ANALYZED) gerçek oturumda slotlar çökmez, ileti verir."""
    s = oturum_kur(tmp_path, analiz=True)   # ANALYZED — `matching` yok
    assert s.stage == SessionStage.ANALYZED
    assert s.engine.matching is None

    agac = MatchTree(s.engine, session=s)
    mesajlar: list[str] = []
    agac.problemRaised.connect(mesajlar.append)
    duzenlemeler: list[int] = []
    agac.edited.connect(lambda: duzenlemeler.append(1))

    agac.drop_match("olmayan-eslesme", 1, None)                        # sürükle-bırak yolu
    agac._on_item_changed(_SahteOge("olmayan-eslesme", True), C_TR)    # çeviri kutusu yolu
    agac._set_status("olmayan-eslesme", MatchStatus.USER_CONFIRMED)    # sağ tık yolu (çökmez)

    assert len(mesajlar) == 2, "aşama denetimi olan iki slot ileti göstermeli"
    assert all("eşleştir" in m.lower() or "aşama" in m.lower() for m in mesajlar), mesajlar
    assert not duzenlemeler, "reddedilen düzenleme `edited` yaymamalı"
    assert s.engine.matching is None, "başarısız düzenleme eşleştirme verisi üretmemeli"


def test_set_translate_gercek_oturumda_calisir(qapp, tmp_path: Path) -> None:
    """D8: `set_translate` gerçek `CaseSession` üzerinden yazar (MagicMock yok)."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    eski = m.translate
    yeni = not eski

    agac = MatchTree(s.engine, session=s)
    duzenlemeler: list[int] = []
    agac.edited.connect(lambda: duzenlemeler.append(1))

    agac._on_item_changed(_SahteOge(m.id, yeni), C_TR)

    assert s.engine.match_by_id(m.id).translate is yeni, "motor değeri gerçekten değişmeli"
    assert duzenlemeler == [1], "başarılı düzenleme `edited` yaymalı"


def test_move_gercek_oturumda_calisir(qapp, tmp_path: Path) -> None:
    """D8: `move` gerçek `CaseSession` üzerinden eşleşmeyi başka eke taşır."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    hedef = 1 if m.annex_number != 1 else 2

    agac = MatchTree(s.engine, session=s)
    agac.drop_match(m.id, hedef, None)

    tasinan = s.engine.match_by_id(m.id)
    assert tasinan.annex_number == hedef
    hedefte = sorted((x for x in s.engine.matching.matches if x.annex_number == hedef),
                     key=lambda x: x.order_in_annex)
    assert tasinan in hedefte
    assert [x.order_in_annex for x in hedefte] == list(range(1, len(hedefte) + 1)), \
        "hedef ekin sıra numaraları 1..n olarak yeniden numaralanmalı"
    assert s.stage in (SessionStage.MATCHED, SessionStage.EXPORTED)


def _kayitli_oturum_eksik_belgeyle(tmp_path: Path) -> tuple[CaseSession, Path]:
    """Eşleşmiş oturumu kaydeder, sonra bir belgenin çalışma kopyası yolunu bozar."""
    import json

    s = _eslesmis_oturum(tmp_path)
    dosya = tmp_path / "kayit.json"
    s.save(dosya)
    veri = json.loads(dosya.read_text(encoding="utf-8"))
    assert veri["documents"], "yapay davada indekslenmiş belge olmalı"
    veri["documents"][0]["path"] = str(tmp_path / "silinmis" / "yok.pdf")
    dosya.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    return s, dosya


def test_eksik_kopyayla_acilan_oturumda_agac_duzenlemesi_cokmez(qapp, tmp_path: Path) -> None:
    """D1/KUSUR-1: aşama MATCHED altına indiyse ağaç düzenlemesi çöker değil, ileti verir."""
    s, dosya = _kayitli_oturum_eksik_belgeyle(tmp_path)
    uyarilar = s.load_into(dosya)

    assert any("yeniden okunacak" in u for u in uyarilar)
    assert s.stage != SessionStage.MATCHED
    assert s.engine.matching is None, "eski eşleştirme denetleyicide kalmamalı (ağaç boş görünür)"

    agac = MatchTree(s.engine, session=s)
    mesajlar: list[str] = []
    agac.problemRaised.connect(mesajlar.append)

    agac.drop_match("olmayan-eslesme", 1, None)                        # sürükle-bırak yolu
    agac._on_item_changed(_SahteOge("olmayan-eslesme", True), C_TR)    # çeviri kutusu yolu
    agac._set_status("olmayan-eslesme", MatchStatus.USER_CONFIRMED)    # sağ tık yolu (çökmez)

    assert len(mesajlar) == 2, "iki reddedilen düzenleme için iki ileti gösterilmeli"
    assert agac.topLevelItemCount() == 0


def _worker_bekle(pencere, zaman_ms: int = 20000) -> None:
    """D12/KUSUR-15: yeniden okuma arka planda; bitmesini bekle ve sinyalleri işle."""
    w = pencere._worker
    assert w is not None, "yeniden okuma worker'da yapılmalı"
    assert w.wait(zaman_ms)
    for _ in range(400):
        QApplication.processEvents()
        if not pencere._busy:
            return
    raise AssertionError("pencere meşgul kaldı")


def test_kayitli_dava_acilirken_klasor_gercekten_yeniden_okunur(qapp, tmp_path: Path, monkeypatch) -> None:
    """D1/KUSUR-1 (a): 'yeniden okunacak' uyarısı yerine getirilir, ağaç yeniden dolar.

    D12/KUSUR-15: okuma arka plandadır; sonuç için worker beklenir.
    """
    import src.ui.main_window as mw

    s, dosya = _kayitli_oturum_eksik_belgeyle(tmp_path)
    pencere = MainWindow(session=s, poll_ollama=False, show_summary=False)
    kutular: list[str] = []
    monkeypatch.setattr(mw.QMessageBox, "information",
                        staticmethod(lambda *a, **k: kutular.append(a[2])))
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(dosya), "")))
    try:
        pencere.open_saved_case()
        _worker_bekle(pencere)
        assert s.stage == SessionStage.MATCHED
        assert s.engine.matching is not None, "klasör gerçekten yeniden okunmalı"
        assert pencere.tree.topLevelItemCount() > 0, "ağaç yeniden dolmalı"
        assert kutular and "yeniden okundu" in kutular[0]
    finally:
        if pencere._worker is not None and pencere._worker.isRunning():
            pencere._cancel.cancel()
            pencere._worker.wait(20000)
        pencere.close()


def test_main_window_agaca_oturumu_verir(qapp, tmp_path: Path) -> None:
    """MainWindow, MatchTree'yi aynı oturumla kurar (else dalı canlıda kullanılmaz)."""
    s = _eslesmis_oturum(tmp_path)
    pencere = MainWindow(session=s, poll_ollama=False, show_summary=False)
    try:
        assert pencere.tree.session is pencere.session
        assert pencere.tree.ctl is pencere.session.engine
        assert pencere.session.engine is s.engine
    finally:
        pencere.close()
