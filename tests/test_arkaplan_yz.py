"""Arka planda yapay zekâ ile boş ek doldurma (11.11.2026).

Ollama gerekmez: eşleştirici çağrısı ve Ollama durumu monkeypatch'lenir. Doğrulananlar:
  * `llm_fill_empty_annexes` YALNIZ kural sonucunda boş kalan eklere öneri üretir, kuralın bağladığı sayfalara dokunmaz,
    güveni "Kontrol edin" bandında (<75) sınırlar;
  * `CaseSession.assign_suggested` kullanıcının bu arada yaptığı işi ezmez (dolan ek, bağlanan belge, aşama) ve geri alınabilir;
  * `EkleController.background_refine` kapalıyken eşleştirme eski eşzamanlı davranışı korur; açıkken önce yapay zekâsız yapar.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from src.ai_local import matcher, ollama_client
from src.models.schemas import (MatchEvidence, MatchingReport, MatchResult, MatchStatus, SessionStage)
from tests._session_yardim import oturum_kur


@pytest.fixture()
def oturum(tmp_path: Path):
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    return s


def _bos_ek_hazirla(s):
    """Bir ekin eşleşmesini kaldırır (kural sonucu boş ek); (ek no, kaldırılan eşleşme) döner."""
    m = next(x for x in s.engine.matching.matches if x.status != MatchStatus.USER_REJECTED)
    s.unassign(m.id)
    return m.annex_number, m


def _fill(s, ek, m, **kw):
    d = s.engine.doc_by_id(m.document_id)
    seg = next((x for x in d.segments if x.id == m.segment_id), None)
    a, b = (seg.page_start, seg.page_end) if seg else (0, max(d.page_count, 1) - 1)
    return matcher.LLMFill(annex_number=ek, document_id=m.document_id, page_start=a, page_end=b,
                           confidence=kw.get("confidence", 90.0), rationale="deneme",
                           evidence=[MatchEvidence(field="yapay_zekâ_seçimi", value="x", weight=0.0)])


# ------------------------------------------------------------------ matcher.llm_fill_empty_annexes
def test_fill_yalniz_bos_ekleri_doldurur_ve_guveni_sinirlar(oturum, monkeypatch):
    e = oturum.engine
    ek, eski = _bos_ek_hazirla(oturum)
    diger = next(x for x in e.matching.matches if x.annex_number != ek and x.status != MatchStatus.USER_REJECTED)
    kural = MatchingReport(matches=[x for x in e.matching.matches if x.status != MatchStatus.USER_REJECTED],
                           unmatched_documents=[], unmatched_annexes=[ek], threshold=60.0)
    # yapay zekâlı tam sonuç: boş eke eski belgeyi %95 ile verir, dolu bir eki de FARKLI belgeye çevirir (yok sayılmalı)
    tam = MatchingReport(matches=[
        eski.model_copy(update={"confidence": 95.0}),
        diger.model_copy(update={"document_id": eski.document_id}),
    ], unmatched_documents=[], unmatched_annexes=[], threshold=60.0)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(matcher, "match_annexes_with_ids", lambda *a, **k: (tam, {}))
    fills = matcher.llm_fill_empty_annexes(e.analysis, copy.deepcopy(e.documents), kural)
    assert [f.annex_number for f in fills] == [ek]
    assert fills[0].confidence == matcher.FILL_MAX_CONF < 75
    assert matcher.FILL_NOTE.strip("; ") in fills[0].rationale


def test_fill_kuralin_baglad_sayfalara_dokunmaz(oturum, monkeypatch):
    e = oturum.engine
    ek, _eski = _bos_ek_hazirla(oturum)
    diger = next(x for x in e.matching.matches if x.annex_number != ek and x.status != MatchStatus.USER_REJECTED)
    kural = MatchingReport(matches=[x for x in e.matching.matches if x.status != MatchStatus.USER_REJECTED],
                           unmatched_documents=[], unmatched_annexes=[ek], threshold=60.0)
    # yapay zekâ, boş eke kuralın başka eke BAĞLADIĞI belgeyi önerir -> öneri yok
    tam = MatchingReport(matches=[diger.model_copy(update={"annex_number": ek})],
                         unmatched_documents=[], unmatched_annexes=[], threshold=60.0)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(matcher, "match_annexes_with_ids", lambda *a, **k: (tam, {}))
    assert matcher.llm_fill_empty_annexes(e.analysis, copy.deepcopy(e.documents), kural) == []


def test_fill_bos_ek_yoksa_ya_da_ollama_yoksa_bos_liste(oturum, monkeypatch):
    e = oturum.engine
    cagri = []
    monkeypatch.setattr(matcher, "match_annexes_with_ids", lambda *a, **k: cagri.append(1) or (None, {}))
    dolu = MatchingReport(matches=[], unmatched_documents=[], unmatched_annexes=[], threshold=60.0)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    assert matcher.llm_fill_empty_annexes(e.analysis, e.documents, dolu) == []
    bos = dolu.model_copy(update={"unmatched_annexes": [1]})
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)
    assert matcher.llm_fill_empty_annexes(e.analysis, e.documents, bos) == []
    assert cagri == []   # ikisinde de ağır eşleştirme hiç başlatılmadı


# ------------------------------------------------------------------ CaseSession.assign_suggested
def test_assign_suggested_ekler_auto_ve_kontrol_edin_ve_geri_alinir(oturum):
    ek, eski = _bos_ek_hazirla(oturum)
    adet = len(oturum.engine.matching.matches)
    m = oturum.assign_suggested(_fill(oturum, ek, eski, confidence=99.0))
    assert m is not None
    assert m.status == MatchStatus.AUTO and m.annex_number == ek and m.confidence <= 74.0
    assert len(oturum.engine.matching.matches) == adet + 1
    oturum.undo()
    assert not any(x.id == m.id for x in oturum.engine.matching.matches)


def test_assign_suggested_dolu_eki_ve_baglanmis_belgeyi_ezmez(oturum):
    ek, eski = _bos_ek_hazirla(oturum)
    # kullanıcı bu arada ekle kendisi ilgilendi
    oturum.assign(ek, eski.document_id, eski.segment_id)
    assert oturum.assign_suggested(_fill(oturum, ek, eski)) is None
    # başka bir ek boşken ama belge zaten başka eke bağlıyken de eklenmez
    diger_ek = next(a.annex_number for a in oturum.engine.analysis.annexes if a.annex_number != ek)
    oturum.engine.matching.matches = [x for x in oturum.engine.matching.matches if x.annex_number != diger_ek]
    assert oturum.assign_suggested(_fill(oturum, diger_ek, eski)) is None


def test_assign_suggested_asama_matched_degilse_ve_gecersizse_atlar(oturum):
    ek, eski = _bos_ek_hazirla(oturum)
    oturum.stage = SessionStage.EXPORTED
    assert oturum.assign_suggested(_fill(oturum, ek, eski)) is None
    oturum.stage = SessionStage.MATCHED
    kotu = _fill(oturum, ek, eski)
    kotu.document_id = "yok"
    assert oturum.assign_suggested(kotu) is None
    kotu2 = _fill(oturum, 99, eski)
    assert oturum.assign_suggested(kotu2) is None   # dilekçede olmayan ek


def test_assign_suggested_ayni_ekin_ikinci_belgesi_ek_dolduktan_sonra_eklenir(oturum):
    ek, eski = _bos_ek_hazirla(oturum)
    ikinci = next(x for x in oturum.engine.matching.matches
                  if x.annex_number != ek and x.status != MatchStatus.USER_REJECTED)
    oturum.unassign(ikinci.id)
    assert oturum.assign_suggested(_fill(oturum, ek, eski)) is not None
    # aynı grubun ikinci belgesi: ek artık dolu ama grup içi olduğundan ek_bos_olmali=False ile eklenir
    assert oturum.assign_suggested(_fill(oturum, ek, ikinci), ek_bos_olmali=True) is None
    assert oturum.assign_suggested(_fill(oturum, ek, ikinci), ek_bos_olmali=False) is not None


# ------------------------------------------------------------------ EkleController bayrağı
def _match_hazir(tmp_path, monkeypatch, arka_plan: bool):
    s = oturum_kur(tmp_path, analiz=False)
    s.analyze()
    s.decide()
    s.index()
    e = s.engine
    e.use_llm = True
    e.background_refine = arka_plan
    monkeypatch.setattr(e, "precompute_labels", lambda *a, **k: 0)   # model çağrısı yok
    gelen = []
    from src import pipeline
    gercek = pipeline.match_step
    monkeypatch.setattr(pipeline, "match_step",
                        lambda an, docs, thr, llm: gelen.append(llm) or gercek(an, docs, thr, False))
    s.match()
    return s, gelen


def test_bayrak_kapaliyken_eslestirme_eski_esanli_davranisi_korur(tmp_path, monkeypatch):
    s, gelen = _match_hazir(tmp_path, monkeypatch, arka_plan=False)
    assert gelen == [True] and s.engine.refine_pending is False
    assert s.engine.refine_snapshot() is None


def test_bayrak_aciksa_once_yapay_zekasiz_eslestirir_ve_kopya_verir(tmp_path, monkeypatch):
    s, gelen = _match_hazir(tmp_path, monkeypatch, arka_plan=True)
    e = s.engine
    assert gelen == [False] and e.refine_pending is True
    if not e.matching.unmatched_annexes:   # yapay dava tüm ekleri bağlıyorsa bir ek boşalt
        e.matching.unmatched_annexes = [e.matching.matches[0].annex_number]
    snap = e.refine_snapshot()
    assert snap is not None and e.refine_pending is False     # bayrak tek kullanımlık
    analiz, belgeler, rapor, esik = snap
    assert analiz is not e.analysis and belgeler is not e.documents and rapor is not e.matching
    assert belgeler[0] is not e.documents[0]                  # derin kopya: arka plan canlı veriye dokunamaz
    assert e.refine_snapshot() is None


# ------------------------------------------------------------------ MainWindow akışı (offscreen)
@pytest.fixture(scope="session")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])   # referans tutulmazsa nesne çöpe gidip süreci düşürür
    yield app


@pytest.fixture()
def pencere(qapp, oturum):
    """Ana pencere; test bitince KAPATILIR (günlük işleyicisi ayrılır — yoksa sonraki testte süreç düşer)."""
    from src.ui.main_window import MainWindow
    win = MainWindow(session=oturum, poll_ollama=False, show_summary=False)
    win.refresh_all()
    yield win
    win.close()


def test_pencere_oneriyi_uygular_ve_kullaniciya_haber_verir(pencere, oturum):
    win = pencere
    ek, eski = _bos_ek_hazirla(oturum)
    win._refine_base = "Analiz tamamlandı."
    win._refine_done(win._refine_nesil, [_fill(oturum, ek, eski)])
    assert any(x.annex_number == ek and x.status == MatchStatus.AUTO for x in oturum.engine.matching.matches)
    assert f"EK-{ek}" in win.top_status.text() and "Kontrol edin" in win.top_status.text()


def test_pencere_eski_nesil_ya_da_mesgul_iken_oneriyi_atar(pencere, oturum):
    win = pencere
    ek, eski = _bos_ek_hazirla(oturum)
    adet = len(oturum.engine.matching.matches)
    win._refine_done(win._refine_nesil - 1, [_fill(oturum, ek, eski)])   # kullanıcı yeni analize geçmiş
    win._busy = True
    win._refine_done(win._refine_nesil, [_fill(oturum, ek, eski)])       # dışa aktarma sürüyor
    win._busy = False
    assert len(oturum.engine.matching.matches) == adet


def test_pencere_kullanicinin_doldurdugu_eki_ezmez(pencere, oturum):
    win = pencere
    ek, eski = _bos_ek_hazirla(oturum)
    oturum.assign(ek, eski.document_id, eski.segment_id)
    adet = len(oturum.engine.matching.matches)
    win._refine_base = "Hazır."
    win._refine_done(win._refine_nesil, [_fill(oturum, ek, eski)])
    assert len(oturum.engine.matching.matches) == adet
    assert win.top_status.text() == "Hazır."


def test_pencere_arka_plan_isi_gercek_iplikte_calisir_ve_oneriyi_ekler(pencere, oturum, qapp, monkeypatch):
    """_start_refine -> QThread -> sinyal -> _refine_done zinciri uçtan uca (model çağrısı sahte)."""
    ek, eski = _bos_ek_hazirla(oturum)
    e = oturum.engine
    e.use_llm = True   # refine_snapshot yalnız yapay zekâ açıkken girdi üretir
    e.refine_pending = True
    e.matching.unmatched_annexes = [ek]
    fill = _fill(oturum, ek, eski)
    monkeypatch.setattr(type(e), "run_refine", staticmethod(lambda snap: [fill]))
    pencere._start_refine("Analiz tamamlandı.")
    assert pencere._refine_worker is not None
    pencere._refine_worker.wait(20000)
    for _ in range(50):   # kuyruktaki sinyal ana iş parçacığında işlensin
        qapp.processEvents()
        if any(x.annex_number == ek and x.status == MatchStatus.AUTO for x in e.matching.matches):
            break
    assert any(x.annex_number == ek and x.status == MatchStatus.AUTO for x in e.matching.matches)
    assert e.refine_pending is False
