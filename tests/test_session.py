"""Başlık 3 — `CaseSession` (Grup A / E2).

Yalnız yapay veriler (`tmp_path`); Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.models.schemas import (
    CaseSessionState,
    ExportMode,
    ExportResult,
    ExternalDecision,
    ExternalDecisionKind,
    MatchResult,
    MatchStatus,
    MatchingReport,
    SessionStage,
)
from src.session import TUTARSIZ_OTURUM_UYARISI, CaseSession
from src.ui.controller import Q_FOREIGN, Q_NUMBERING, Q_SUGGEST, Q_TABLE, EkleController
from tests._session_yardim import dava_kur, oturum_kur

PROJE_KOK = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def _dava_kur(tmp_path: Path) -> tuple[Path, Path]:
    """Yapay dilekçe dosyası + yapay müvekkil klasörü (içi boş)."""
    dilekce = tmp_path / "dilekce.docx"
    dilekce.write_bytes(b"yapay dilekce")
    klasor = tmp_path / "müvekkil_klasoru"
    klasor.mkdir()
    return dilekce, klasor


# --------------------------------------------------------------------------- #
# E2 — iskelet + open_case
# --------------------------------------------------------------------------- #


def test_session_engine_verilmezse_kurulur() -> None:
    s = CaseSession(use_llm=False, ocr=False, threshold=72.5)
    assert isinstance(s.engine, EkleController)
    assert s.engine.use_llm is False
    assert s.engine.ocr is False
    assert s.engine.threshold == 72.5
    assert s.stage == SessionStage.NEW


def test_session_verilen_engine_aynen_kullanilir() -> None:
    c = EkleController(use_llm=False, ocr=False)
    s = CaseSession(engine=c)
    assert s.engine is c


def test_open_case_olmayan_dilekce_hata(tmp_path: Path) -> None:
    _, klasor = _dava_kur(tmp_path)
    s = CaseSession(use_llm=False, ocr=False)
    with pytest.raises(ValueError, match="Dilekçe dosyası bulunamadı"):
        s.open_case(tmp_path / "yok.docx", klasor)
    assert s.stage == SessionStage.NEW


def test_open_case_klasor_yerine_dosya_hata(tmp_path: Path) -> None:
    dilekce, _ = _dava_kur(tmp_path)
    s = CaseSession(use_llm=False, ocr=False)
    with pytest.raises(ValueError, match="Müvekkil klasörü bulunamadı"):
        s.open_case(dilekce, dilekce)   # klasör olarak dosya verildi
    assert s.stage == SessionStage.NEW


def test_open_case_varsayilan_cikti_klasoru(tmp_path: Path) -> None:
    dilekce, klasor = _dava_kur(tmp_path)
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(dilekce, klasor)
    assert s.stage == SessionStage.OPENED
    assert s.engine.petition == dilekce
    assert s.engine.client_folder == klasor
    assert s.engine.output_dir == dilekce.parent / "EKLE_Cikti"


def test_open_case_verilen_cikti_klasoru(tmp_path: Path) -> None:
    dilekce, klasor = _dava_kur(tmp_path)
    cikti = tmp_path / "cikti"
    s = CaseSession(use_llm=False, ocr=False)
    # Yollar metin olarak da verilebilir
    s.open_case(str(dilekce), str(klasor), output_dir=str(cikti))
    assert s.engine.output_dir == cikti
    assert s.stage == SessionStage.OPENED


def test_require_erken_asamada_hata_verir() -> None:
    s = CaseSession(use_llm=False, ocr=False)
    with pytest.raises(ValueError, match="önce dilekçe analiz edilmeli"):
        s._require(SessionStage.ANALYZED)
    # Sonraki aşamalarda aynı koşul geçerlidir (OPENED+)
    s.stage = SessionStage.MATCHED
    s._require(SessionStage.OPENED)


# --------------------------------------------------------------------------- #
# E3 — analyze / questions / decide / renumber / inject_table
# --------------------------------------------------------------------------- #


def _yapay_oturum(tmp_path: Path, alt: str = "dava") -> CaseSession:
    """Yapay dilekçe + 4 belgeli klasörle açılmış oturum (henüz analiz yok)."""
    return oturum_kur(tmp_path / alt, analiz=False)


def test_analyze_asamasi_ve_ekler(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path)
    analiz = s.analyze()
    assert s.stage == SessionStage.ANALYZED
    assert analiz is not None and s.engine.analysis is not None
    assert len(analiz.annexes) >= 1


def test_analyze_once_dava_acilmali(tmp_path: Path) -> None:
    s = CaseSession(use_llm=False, ocr=False)
    with pytest.raises(ValueError, match="önce dava açılmalı"):
        s.analyze()
    assert s.stage == SessionStage.NEW


def test_questions_anahtarlari(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path)
    assert s.questions() == {}          # analiz öncesi soru yok
    s.analyze()
    sorular = s.questions()
    izinli = {Q_FOREIGN, Q_SUGGEST, Q_NUMBERING, Q_TABLE}
    assert set(sorular) <= izinli
    assert all(isinstance(v, dict) for v in sorular.values())
    assert Q_TABLE in sorular           # yapay dilekçede delil tablosu yok


def test_decide_run_analysis_ile_ayni_ek_numaralari(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path, "a")
    s.analyze()
    s.decide()
    assert s.stage == SessionStage.DECIDED

    # Aynı yapay dava, denetleyicinin tek çağrılık akışıyla
    dilekce, klasor = dava_kur(tmp_path / "b")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = dilekce, klasor, tmp_path / "b" / "cikti"
    ctl.run_analysis(lambda tur, baglam: False)

    assert ([a.annex_number for a in s.engine.analysis.annexes]
            == [a.annex_number for a in ctl.analysis.annexes])


def test_decide_onkosulsuz_hata(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path)
    with pytest.raises(ValueError, match="yalnız dilekçe analizinden sonra"):
        s.decide()
    assert s.stage == SessionStage.OPENED
    # Eşleştirme sonrası da karar verilemez (yalnız ANALYZED'dan)
    s.stage = SessionStage.MATCHED
    with pytest.raises(ValueError, match="yalnız dilekçe analizinden sonra"):
        s.decide()


def test_inject_table_bayragi(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path)
    with pytest.raises(ValueError, match="önce dilekçe analiz edilmeli"):
        s.inject_table()
    s.analyze()
    s.inject_table()
    assert s.engine.add_table is True
    s.inject_table(False)
    assert s.engine.add_table is False


def test_renumber_yalniz_analizde(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path)
    s.analyze()
    s.renumber(apply=True)
    assert s.stage == SessionStage.DECIDED
    assert s.engine.apply_fix is True
    with pytest.raises(ValueError, match="Numara düzeltmesi eşleştirmeden önce yapılır."):
        s.renumber(apply=False)


# --------------------------------------------------------------------------- #
# E4 — index_and_match ayıklaması (davranış değişmez)
# --------------------------------------------------------------------------- #


def test_index_and_match_iki_fazi_sirayla_cagirir(monkeypatch: pytest.MonkeyPatch) -> None:
    """`index_and_match` önce indeks, sonra eşleştirme fazını çağırır; sonucu match fazından döner."""
    c = EkleController(use_llm=False, ocr=False)
    s = CaseSession(engine=c)
    cagrilar: list[str] = []

    def sahte_index(progress=None, cancel=None):
        cagrilar.append("index")
        return ["belge"]

    def sahte_match(progress=None, cancel=None):
        cagrilar.append("match")
        return "eslesme_raporu"

    monkeypatch.setattr(c, "_index_phase", sahte_index)
    monkeypatch.setattr(c, "_match_phase", sahte_match)
    assert s.engine.index_and_match() == "eslesme_raporu"
    assert cagrilar == ["index", "match"]


# --------------------------------------------------------------------------- #
# E5 — translate_and_export ayıklaması (davranış değişmez)
# --------------------------------------------------------------------------- #


def test_translate_and_export_iki_fazi_sirayla_cagirir(monkeypatch: pytest.MonkeyPatch) -> None:
    """`translate_and_export` önce çeviri, sonra dışa aktarma fazını çağırır; sonucu export fazından döner."""
    c = EkleController(use_llm=False, ocr=False)
    cagrilar: list[tuple] = []

    def sahte_ceviri(progress=None, cancel=None, translate_progress=None):
        cagrilar.append(("translate", progress, cancel, translate_progress))

    def sahte_export(mode=None, progress=None, cancel=None):
        cagrilar.append(("export", mode, progress, cancel))
        return "export_sonucu"

    monkeypatch.setattr(c, "_translate_phase", sahte_ceviri)
    monkeypatch.setattr(c, "_export_phase", sahte_export)
    sonuc = c.translate_and_export(ExportMode.SINGLE_MERGED, progress="p", cancel="c",
                                   translate_progress="tp")
    assert sonuc == "export_sonucu"
    assert [cagri[0] for cagri in cagrilar] == ["translate", "export"]
    assert cagrilar[0][1:] == ("p", "c", "tp")
    assert cagrilar[1][1:] == (ExportMode.SINGLE_MERGED, "p", "c")


# --------------------------------------------------------------------------- #
# E6 — index / match / run_analysis / translate / export
# --------------------------------------------------------------------------- #


def _kararli_oturum(tmp_path: Path, alt: str = "dava") -> CaseSession:
    """Analizi yapılmış ve kararları verilmiş oturum (DECIDED, indeksleme öncesi)."""
    s = _yapay_oturum(tmp_path, alt)
    s.analyze()
    s.decide()
    assert s.stage == SessionStage.DECIDED
    return s


def test_uctan_uca_adim_adim_akis_birlesik_pdf(tmp_path: Path) -> None:
    """analyze → decide → index → match → translate → export birleşik PDF üretir."""
    s = _kararli_oturum(tmp_path)
    docs = s.index()
    assert s.stage == SessionStage.INDEXED
    assert docs and s.engine.documents
    s.match()
    assert s.stage == SessionStage.MATCHED
    assert s.engine.matching is not None and s.engine.matching.matches
    s.translate()
    assert s.stage == SessionStage.MATCHED      # çeviri aşamayı değiştirmez
    sonuc = s.export()
    assert s.stage == SessionStage.EXPORTED
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()
    assert sonuc.total_pages >= 1


def test_run_analysis_ve_adim_adim_ayni_eslesmeler(tmp_path: Path) -> None:
    """`run_analysis` yolu ile adım adım yol aynı eşleşme kümesini verir."""
    adim = _kararli_oturum(tmp_path, "adim")
    adim.index()
    adim.match()

    tek = oturum_kur(tmp_path / "tek", analiz=False)
    tek.run_analysis(lambda tur, baglam: False)
    assert tek.stage == SessionStage.MATCHED

    def kume(oturum: CaseSession) -> set[tuple[int, str]]:
        # Belge kimlikleri her indekslemede yeniden üretilir; iki ayrı yapay davada
        # kimlikler eşleşmez, bu yüzden (ek no, özgün dosya adı) karşılaştırılır.
        return {(m.annex_number, oturum.engine.file_name(m))
                for m in oturum.engine.matching.matches}

    assert kume(adim) == kume(tek)
    # Kimlikler de oturum içinde gerçek belgelere işaret ediyor
    for m in adim.engine.matching.matches:
        assert adim.engine.doc_by_id(m.document_id) is not None


def test_match_oncesi_index_hata(tmp_path: Path) -> None:
    s = _kararli_oturum(tmp_path)
    with pytest.raises(ValueError, match="önce ek belgeler okunmalı"):
        s.match()
    assert s.stage == SessionStage.DECIDED


def test_eslestirme_oncesi_ceviri_ve_export_hata(tmp_path: Path) -> None:
    s = _yapay_oturum(tmp_path)
    s.analyze()
    with pytest.raises(ValueError, match="önce analiz kararları verilmeli"):
        s.index()
    assert s.stage == SessionStage.ANALYZED
    with pytest.raises(ValueError, match="önce ekler belgelerle eşleştirilmeli"):
        s.translate()
    with pytest.raises(ValueError, match="önce ekler belgelerle eşleştirilmeli"):
        s.export()
    assert s.stage == SessionStage.ANALYZED


def test_exported_sonrasi_index_tekrar_cagrilabilir(tmp_path: Path) -> None:
    s = _kararli_oturum(tmp_path)
    s.index()
    s.match()
    s.export()
    assert s.stage == SessionStage.EXPORTED
    s.index()
    assert s.stage == SessionStage.INDEXED


def test_oturum_translate_and_export(tmp_path: Path) -> None:
    """Oturum düzeyinde çeviri + dışa aktarma tek çağrıda EXPORTED'a götürür."""
    s = _kararli_oturum(tmp_path)
    s.index()
    s.match()
    sonuc = s.translate_and_export(ExportMode.SINGLE_MERGED)
    assert s.stage == SessionStage.EXPORTED
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()


def test_adimlar_ilerleme_ve_iptali_engine_devreder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Oturum adımları ilerleme/iptal argümanlarını denetleyiciye AYNEN aktarır."""
    s = CaseSession(use_llm=False, ocr=False)
    cagrilar: list[tuple] = []

    monkeypatch.setattr(s.engine, "_index_phase",
                        lambda progress=None, cancel=None: cagrilar.append(("index", progress, cancel)) or [])
    rapor = MatchingReport()
    sonuc = ExportResult()
    monkeypatch.setattr(s.engine, "_match_phase",
                        lambda progress=None, cancel=None: cagrilar.append(("match", progress, cancel)) or rapor)
    monkeypatch.setattr(
        s.engine, "_translate_phase",
        lambda progress=None, cancel=None, translate_progress=None:
            cagrilar.append(("translate", progress, cancel, translate_progress)))
    monkeypatch.setattr(
        s.engine, "_export_phase",
        lambda mode=None, progress=None, cancel=None:
            cagrilar.append(("export", mode, progress, cancel)) or sonuc)

    s.stage = SessionStage.DECIDED
    assert s.index(progress="p", cancel="c") == []
    assert s.match(progress="p", cancel="c") is rapor
    s.translate(progress="p", cancel="c", translate_progress="tp")
    assert s.export(ExportMode.SEPARATE_FOLDER, progress="p", cancel="c") is sonuc

    assert cagrilar == [
        ("index", "p", "c"),
        ("match", "p", "c"),
        ("translate", "p", "c", "tp"),
        ("export", ExportMode.SEPARATE_FOLDER, "p", "c"),
    ]
    assert s.stage == SessionStage.EXPORTED


# --------------------------------------------------------------------------- #
# E7 — eşleşme düzeltmeleri (confirm/unassign/move/replace/undo/add_annex/çeviri)
# --------------------------------------------------------------------------- #


def _eslesmis_oturum(tmp_path: Path, alt: str = "dava") -> CaseSession:
    """Eşleştirmesi yapılmış oturum (MATCHED)."""
    s = _kararli_oturum(tmp_path, alt)
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    assert s.engine.matching is not None and s.engine.matching.matches
    return s


def _ilk_eslesme(s: CaseSession):
    return sorted(s.engine.matching.matches, key=lambda m: (m.annex_number, m.order_in_annex))[0]


def test_confirm_eslesmeyi_onaylar(tmp_path: Path) -> None:
    """confirm → USER_CONFIRMED; bilinmeyen match_id → Türkçe hata."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    s.confirm(m.id)
    assert s.engine.match_by_id(m.id).status == MatchStatus.USER_CONFIRMED
    with pytest.raises(ValueError, match="Eşleşme bulunamadı"):
        s.confirm("olmayan-kimlik")


def test_unassign_belgeyi_cekmeceye_dondurur(tmp_path: Path) -> None:
    """unassign → reddedildi, belge açıkta kalanlar listesine döner."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    onceki_ek = m.annex_number
    s.unassign(m.id)
    assert s.engine.match_by_id(m.id).status == MatchStatus.USER_REJECTED
    acikta = s.engine.matching.unmatched_documents
    assert any(u.document_id == m.document_id for u in acikta)
    # ekte kalan eşleşme yoksa ek boş kalır, sıra numaraları bozulmaz
    kalanlar = [x for x in s.engine.matching.matches
                if x.annex_number == onceki_ek and x.status != MatchStatus.USER_REJECTED]
    assert [x.order_in_annex for x in sorted(kalanlar, key=lambda x: x.order_in_annex)] == \
        list(range(1, len(kalanlar) + 1))


def test_move_baska_eke_tasir(tmp_path: Path) -> None:
    """move → eşleşme hedef eke geçer ve ekteki sıra yeniden numaralanır."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    hedefler = sorted({a.annex_number for a in s.engine.analysis.annexes} - {m.annex_number})
    assert hedefler, "yapay davada en az iki ek olmalı"
    s.move(m.id, hedefler[0])
    assert s.engine.match_by_id(m.id).annex_number == hedefler[0]
    hedeftekiler = sorted((x for x in s.engine.matching.matches if x.annex_number == hedefler[0]),
                          key=lambda x: x.order_in_annex)
    assert [x.order_in_annex for x in hedeftekiler] == list(range(1, len(hedeftekiler) + 1))


def test_replace_ve_undo(tmp_path: Path) -> None:
    """replace → aynı ekte başka belge; undo → işlem öncesi eşleşmeler geri gelir."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    onceki_kimlikler = {x.id for x in s.engine.matching.matches}
    yeni_belge = next(d for d in s.engine.documents
                      if d.id != m.document_id and not s.engine.is_container(d))
    yeni = s.replace(m.id, yeni_belge.id)
    assert yeni.document_id == yeni_belge.id
    assert yeni.annex_number == m.annex_number
    assert "değiştirildi" in (s.undo() or "")
    assert {x.id for x in s.engine.matching.matches} == onceki_kimlikler


def test_add_annex_cekmeceden_yeni_ek(tmp_path: Path) -> None:
    """add_annex → açıkta kalan belge yeni ek olur; bilinmeyen belge → hata."""
    s = _eslesmis_oturum(tmp_path)
    if not s.engine.matching.unmatched_documents:
        pytest.skip("yapay davada açıkta kalan belge yok")
    u = s.engine.matching.unmatched_documents[0]
    onceki = len(s.engine.analysis.annexes)
    annex = s.add_annex(u.document_id, u.segment_id, title="Yeni Ek", subject="Kira")
    assert annex.annex_number == onceki + 1
    assert annex.title == "Yeni Ek" and annex.is_user_added
    assert any(x.annex_number == annex.annex_number for x in s.engine.matching.matches)
    with pytest.raises(ValueError, match="açıkta kalan belgeler"):
        s.add_annex("olmayan-belge", None, title="X")


def test_set_translate_ve_translate_all(tmp_path: Path) -> None:
    """set_translate tek eşleşmeyi, set_translate_all tüm yabancıları değiştirir."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    s.set_translate(m.id, True)
    assert s.engine.match_by_id(m.id).translate is True
    s.set_translate(m.id, False)
    assert s.engine.match_by_id(m.id).translate is False
    s.set_translate_all(False)
    assert s.engine.translate_enabled is False
    assert all(x.translate is False for x in s.engine.foreign_matches())


def test_duzeltmeler_asama_ister_ve_exported_iner(tmp_path: Path) -> None:
    """Düzeltmeler MATCHED ister; EXPORTED'den sonra aşama MATCHED'e iner."""
    s = _kararli_oturum(tmp_path)
    with pytest.raises(ValueError, match="önce ekler belgelerle eşleştirilmeli"):
        s.confirm("herhangi")
    s.index()
    s.match()
    s.export()
    assert s.stage == SessionStage.EXPORTED
    s.confirm(_ilk_eslesme(s).id)
    assert s.stage == SessionStage.MATCHED


# --------------------------------------------------------------------------- #
# E8 — assign (açıkta kalan belgeyi doğrudan eke ekleme)
# --------------------------------------------------------------------------- #


def _acikta_belge(s: CaseSession):
    """Eşleştirmeden sonra çekmecede kalan bir belge satırı (yapay davada en az bir tane var)."""
    assert s.engine.matching is not None
    acikta = s.engine.matching.unmatched_documents
    assert acikta, "yapay davada açıkta kalan belge olmalı"
    return acikta[0]


def test_assign_acikta_belgeyi_eke_ekler(tmp_path: Path) -> None:
    """assign → MANUAL eşleşme, güven 100, sıra numaraları düzgün, eşleşme kimliğiyle bulunur."""
    s = _eslesmis_oturum(tmp_path)
    u = _acikta_belge(s)
    hedef = s.engine.analysis.annexes[0].annex_number
    onceki = len(s.engine.matching.matches)
    m = s.assign(hedef, u.document_id, u.segment_id)
    assert isinstance(m, MatchResult)
    assert (m.annex_number, m.document_id) == (hedef, u.document_id)
    assert m.status == MatchStatus.MANUAL and m.confidence == 100.0
    assert "Kullanıcı tarafından eklendi" in m.rationale
    assert [e.value for e in m.evidence] == ["Elle seçim"]
    assert len(s.engine.matching.matches) == onceki + 1
    assert s.engine.match_by_id(m.id) is m
    sira = sorted(x.order_in_annex for x in s.engine.matching.matches if x.annex_number == hedef)
    assert sira == list(range(1, len(sira) + 1))
    assert m.order_in_annex == max(sira)


def test_assign_sayfa_araligi_sanal_parca_uretir(tmp_path: Path) -> None:
    """page_range verilirse 1 tabanlı aralık 0 tabanlı sanal parçaya çevrilir (kapsayıcı)."""
    s = _eslesmis_oturum(tmp_path)
    u = _acikta_belge(s)
    d = s.engine.doc_by_id(u.document_id)
    hedef = s.engine.analysis.annexes[-1].annex_number
    onceki_parca = len(d.segments)
    m = s.assign(hedef, d.id, page_range=(1, 1))
    assert m.segment_id is not None
    assert len(d.segments) == onceki_parca + 1
    seg = next(x for x in d.segments if x.id == m.segment_id)
    assert (seg.page_start, seg.page_end) == (0, 0)
    assert seg.is_virtual is True
    assert m.segment_id in s.engine._custom_segments


def test_assign_cakisan_belge_hata_verir(tmp_path: Path) -> None:
    """Başka bir eke bağlı belge yeniden atanamaz (Türkçe hata)."""
    s = _eslesmis_oturum(tmp_path)
    m0 = _ilk_eslesme(s)
    hedef = next(a.annex_number for a in s.engine.analysis.annexes if a.annex_number != m0.annex_number)
    with pytest.raises(ValueError, match="önce oradan çıkarın"):
        s.assign(hedef, m0.document_id, m0.segment_id)


def test_assign_kapsayici_ve_gecersiz_girdiler(tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Kapsayıcı dosya, bilinmeyen belge/parça ve olmayan ek numarası reddedilir."""
    s = _eslesmis_oturum(tmp_path)
    u = _acikta_belge(s)
    hedef = s.engine.analysis.annexes[0].annex_number
    monkeypatch.setattr(EkleController, "is_container", lambda self, d: True)
    with pytest.raises(ValueError, match="kapsayıcı"):
        s.assign(hedef, u.document_id, u.segment_id)
    monkeypatch.undo()
    with pytest.raises(ValueError, match="Belge bulunamadı"):
        s.assign(hedef, "olmayan-belge")
    with pytest.raises(ValueError, match="Seçilen parça"):
        s.assign(hedef, u.document_id, "olmayan-parca")
    with pytest.raises(ValueError, match="EK-99"):
        s.assign(99, u.document_id)
    with pytest.raises(ValueError, match="Sayfa aralığı geçersiz"):
        s.assign(hedef, u.document_id, page_range=(3, 1))


def test_assign_undo_geri_alir(tmp_path: Path) -> None:
    """assign sonrası undo → eşleşmeler, parçalar ve sanal parça kümesi aynen geri gelir."""
    s = _eslesmis_oturum(tmp_path)
    u = _acikta_belge(s)
    hedef = s.engine.analysis.annexes[0].annex_number
    onceki = {(x.id, x.annex_number, x.segment_id) for x in s.engine.matching.matches}
    onceki_parca = {d.id: len(d.segments) for d in s.engine.documents}
    s.assign(hedef, u.document_id, u.segment_id, page_range=(1, 1))
    assert "EK-" in (s.undo() or "")
    assert {(x.id, x.annex_number, x.segment_id) for x in s.engine.matching.matches} == onceki
    assert {d.id: len(d.segments) for d in s.engine.documents} == onceki_parca


def test_assign_belge_cekmeceden_duser(tmp_path: Path) -> None:
    """assign edilen belge açıkta kalanlar listesinden çıkar."""
    s = _eslesmis_oturum(tmp_path)
    u = _acikta_belge(s)
    hedef = s.engine.analysis.annexes[0].annex_number
    s.assign(hedef, u.document_id, u.segment_id)
    assert not any(x.document_id == u.document_id for x in s.engine.matching.unmatched_documents)


def test_assign_asama_ister(tmp_path: Path) -> None:
    """assign MATCHED/EXPORTED ister (eşleştirme öncesi Türkçe hata)."""
    s = _kararli_oturum(tmp_path)
    with pytest.raises(ValueError, match="önce ekler belgelerle eşleştirilmeli"):
        s.assign(1, "herhangi")


# --------------------------------------------------------------------------- #
# E9 — to_state / restore_state (bellekte)
# --------------------------------------------------------------------------- #


def _eslesme_ozeti(s: CaseSession) -> list[tuple]:
    """Eşleşmelerin karşılaştırılabilir özeti (ek no, belge, parça, sıra, durum, güven)."""
    assert s.engine.matching is not None
    return sorted(
        (m.annex_number, m.document_id, m.segment_id or "", m.order_in_annex,
         m.status.value, round(float(m.confidence), 3))
        for m in s.engine.matching.matches
    )


def _duzenlenmis_oturum(tmp_path: Path, alt: str = "dava") -> CaseSession:
    """Eşleştirme + replace + unassign + sayfa aralığıyla assign yapılmış oturum (MATCHED)."""
    s = _eslesmis_oturum(tmp_path, alt)
    s.engine.matching.matches.sort(key=lambda m: (m.annex_number, m.order_in_annex))
    ilk = s.engine.matching.matches[0]
    son = s.engine.matching.matches[-1]
    u = _acikta_belge(s)
    s.replace(ilk.id, u.document_id, u.segment_id)      # açıkta kalan belge ilk ekin yerine geçer
    cikan = s.unassign(son.id)                          # belge çekmeceye döner
    hedef = s.engine.analysis.annexes[0].annex_number
    s.assign(hedef, cikan.document_id, None, (1, 1))    # sayfa aralığından sanal parça
    assert s.engine._custom_segments
    return s


def test_to_state_ve_restore_state_ayni_eslesmeleri_korur(tmp_path: Path) -> None:
    """to_state → yeni oturuma restore_state: eşleşmeler, ek numaraları ve parça kimlikleri aynı."""
    s = _duzenlenmis_oturum(tmp_path)
    beklenen = _eslesme_ozeti(s)
    parcalar = sorted(s.engine._custom_segments)
    ekler = [a.annex_number for a in s.engine.analysis.annexes]

    durum = s.to_state()
    yeni = CaseSession(use_llm=False, ocr=False)
    yeni.restore_state(durum)

    assert yeni.stage == s.stage == SessionStage.MATCHED
    assert _eslesme_ozeti(yeni) == beklenen
    assert sorted(yeni.engine._custom_segments) == parcalar
    assert [a.annex_number for a in yeni.engine.analysis.annexes] == ekler
    assert yeni.engine.include_foreign == s.engine.include_foreign
    assert yeni.engine.output_dir == s.engine.output_dir
    assert durum.custom_segment_ids == parcalar


def test_restore_state_ayni_engine_nesnesini_kullanir(tmp_path: Path) -> None:
    """restore_state yeni denetleyici KURMAZ; durum var olan nesneye yerinde yazılır."""
    s = _duzenlenmis_oturum(tmp_path)
    durum = s.to_state()
    hedef_engine = s.engine

    s.restore_state(durum)

    assert s.engine is hedef_engine
    assert id(s.engine) == id(hedef_engine)
    assert s.engine.petition == durum.petition_path
    assert s.engine.client_folder == durum.client_folder
    assert s.engine.threshold == durum.threshold
    assert s.stage == SessionStage.MATCHED


def test_restore_state_geri_alma_yigini_ve_onbellegi_temizler(tmp_path: Path) -> None:
    """restore_state sonrası geri alma yığını boş, ad önbelleği temiz, kopya grupları hesaplanmış."""
    s = _duzenlenmis_oturum(tmp_path)
    assert s.engine._undo_stack, "düzeltmeler geri alma kaydı bırakmalı"
    durum = s.to_state()
    s.engine._label_ai_cache = {"belge-1": "eski ad"}

    s.restore_state(durum)

    assert s.engine._undo_stack == []
    assert s.engine._label_ai_cache == {}
    assert isinstance(s.engine.duplicate_groups, list)
    assert s.undo() is None      # geri alınacak işlem kalmadı


def test_to_state_derin_kopya_uretir(tmp_path: Path) -> None:
    """to_state sonrası denetleyicide yapılan değişiklik durum nesnesine yansımaz."""
    s = _duzenlenmis_oturum(tmp_path)
    durum = s.to_state()
    onceki_ek = durum.analysis.annexes[0].title
    onceki_sayfa = durum.documents[0].page_count

    s.engine.analysis.annexes[0].title = "DEĞİŞTİRİLDİ"
    s.engine.documents[0].page_count = 99

    assert durum.analysis.annexes[0].title == onceki_ek
    assert durum.documents[0].page_count == onceki_sayfa


def test_restore_state_bos_durum(tmp_path: Path) -> None:
    """Boş (NEW) durum yüklenince oturum başlangıç hâline döner."""
    s = _duzenlenmis_oturum(tmp_path)
    s.restore_state(CaseSessionState())

    assert s.stage == SessionStage.NEW
    assert s.engine.documents == []
    assert s.engine.matching is None
    assert s.engine.analysis is None
    assert s.engine._custom_segments == set()
    assert s.engine._undo_stack == []


def test_save_load_eslesmeler_ve_parcalar_ayni(tmp_path: Path) -> None:
    """save → CaseSession.load: eşleşmeler, ek numaraları ve sanal parçalar aynı kalır."""
    s = _duzenlenmis_oturum(tmp_path)
    beklenen = _eslesme_ozeti(s)
    parcalar = sorted(s.engine._custom_segments)
    dosya = s.save(tmp_path / "kayit" / "oturum.json")

    assert dosya.is_file()
    yeni, uyarilar = CaseSession.load(dosya)

    assert uyarilar == []
    assert yeni.stage == SessionStage.MATCHED
    assert _eslesme_ozeti(yeni) == beklenen
    assert sorted(yeni.engine._custom_segments) == parcalar
    assert yeni.engine.output_dir == s.engine.output_dir
    assert yeni.engine.petition == s.engine.petition
    assert yeni.engine.duplicate_groups == s.engine.duplicate_groups


def test_save_varsayilan_yol_calisma_klasoru(tmp_path: Path) -> None:
    """save() yolu verilmezse `engine.work_dir/ekle_oturum.json` yazar; .tmp dosyası kalmaz."""
    s = _duzenlenmis_oturum(tmp_path)
    dosya = s.save()

    assert dosya == s.engine.work_dir / "ekle_oturum.json"
    assert dosya.is_file()
    assert list(dosya.parent.glob("*.tmp")) == []
    assert '"schema_version"' in dosya.read_text(encoding="utf-8")


def test_load_bozuk_json_anlasilir_hata(tmp_path: Path) -> None:
    """Bozuk JSON dosyası anlaşılır Türkçe ValueError üretir."""
    yol = tmp_path / "bozuk.json"
    yol.write_text("{ bu bir json değil", encoding="utf-8")

    with pytest.raises(ValueError, match="bozuk"):
        CaseSession().load_into(yol)


def test_load_olmayan_dosya_hata(tmp_path: Path) -> None:
    """Olmayan oturum dosyası Türkçe ValueError üretir."""
    with pytest.raises(ValueError, match="bulunamadı"):
        CaseSession().load_into(tmp_path / "yok.json")


def test_load_yeni_surum_reddedilir(tmp_path: Path) -> None:
    """schema_version > 1 olan dosya reddedilir."""
    s = _duzenlenmis_oturum(tmp_path)
    dosya = s.save(tmp_path / "yeni.json")
    durum = CaseSessionState.model_validate_json(dosya.read_text(encoding="utf-8"))
    durum.schema_version = 2
    dosya.write_text(durum.model_dump_json(indent=1), encoding="utf-8")

    with pytest.raises(ValueError, match="daha yeni bir sürümle"):
        CaseSession().load_into(dosya)


def test_load_eksik_calisma_kopyasi_uyari_ve_asama(tmp_path: Path) -> None:
    """Çalışma kopyası silinmişse uyarı verilir ve aşama en çok DECIDED'e iner."""
    s = _duzenlenmis_oturum(tmp_path)
    dosya = s.save(tmp_path / "eksik.json")
    assert s.engine.documents
    for d in s.engine.documents:      # çalışma kopyalarını diskten sil
        Path(d.path).unlink(missing_ok=True)

    yeni, uyarilar = CaseSession.load(dosya)

    assert any("Çalışma kopyaları bulunamadı" in u for u in uyarilar)
    assert yeni.stage == SessionStage.DECIDED
    # D1/KUSUR-1: aşama MATCHED'in altına indiğine göre eski eşleştirme GEÇERSİZDİR; denetleyicide
    # bırakılsaydı ağaç eski veriyi gösterip düzenlemeler sessizce reddedilirdi (ya da çökerdi).
    assert yeni.engine.matching is None
    # Aşama DECIDED olduğu için eşleştirme ancak yeniden indekslemeden sonra yapılabilir.
    with pytest.raises(ValueError, match="ek belgeler okunmalı"):
        yeni.match()


def test_load_tutarsiz_eslesme_reddedilir(tmp_path: Path) -> None:
    """D5/KUSUR-9: aşama MATCHED ama `matching` None olan dosya anlaşılır reddedilir.

    Böyle bir dosya açılsaydı oturum MATCHED görünüp `assign` gibi düzeltmeler
    `AttributeError: 'NoneType' object has no attribute 'matches'` ile çökerdi.
    """
    s = _duzenlenmis_oturum(tmp_path)
    dosya = s.save(tmp_path / "tutarsiz.json")
    durum = CaseSessionState.model_validate_json(dosya.read_text(encoding="utf-8"))
    durum.stage = SessionStage.MATCHED
    durum.matching = None
    dosya.write_text(durum.model_dump_json(indent=1), encoding="utf-8")

    yeni = CaseSession()
    uyarilar = yeni.load_into(dosya)

    assert TUTARSIZ_OTURUM_UYARISI in uyarilar
    # Durum UYGULANMADI: oturum olduğu gibi (boş) kalır, arayüz eski durumunu korur.
    assert yeni.stage == SessionStage.NEW
    assert yeni.engine.matching is None
    assert yeni.engine.documents == []


def test_eslesme_yokken_assign_attributeerror_vermez(tmp_path: Path) -> None:
    """D5/KUSUR-9: MATCHED aşamasında eşleşme verisi yoksa `assign` Türkçe ValueError verir."""
    s = _eslesmis_oturum(tmp_path)
    s.engine.matching = None      # tutarsız durum: aşama MATCHED ama eşleşme verisi yok

    with pytest.raises(ValueError, match="Eşleştirme verisi"):
        s.assign(1, s.engine.documents[0].id)

    # dış kararlarda da istisna değil, ok=False döner
    sonuc = s.apply_external_decisions([_karar(ExternalDecisionKind.UNASSIGN, match_id="x")])
    assert [x.ok for x in sonuc] == [False]
    assert "Eşleştirme verisi" in sonuc[0].message


def test_save_load_turkce_karakterli_yol(tmp_path: Path) -> None:
    """Türkçe karakterli dosya/klasör yolunda gidiş-dönüş bozulmaz."""
    s = _duzenlenmis_oturum(tmp_path, alt="dava_çğıöşü")
    hedef = tmp_path / "kayıtlar" / "çalışma ğüşi" / "oturum.json"

    dosya = s.save(hedef)
    yeni, uyarilar = CaseSession.load(dosya)

    assert uyarilar == []
    assert yeni.engine.petition == s.engine.petition
    assert _eslesme_ozeti(yeni) == _eslesme_ozeti(s)


# --------------------------------------------------------------------------- #
# E12 — apply_external_decisions (eşleşme kararları, atomiklik, dry_run)
# --------------------------------------------------------------------------- #


def _karar(tur: ExternalDecisionKind, **alanlar) -> ExternalDecision:
    """Kısa yol: gerekçesi dolu yapay dış karar üretir."""
    return ExternalDecision(kind=tur, rationale="Yapay test kararı", **alanlar)


def _assign_karari(s: CaseSession) -> ExternalDecision:
    """Çekmecedeki ilk belgeyi ilk eke ekleyen dış karar (yapay dava için)."""
    u = _acikta_belge(s)
    return _karar(ExternalDecisionKind.ASSIGN, annex_number=s.engine.analysis.annexes[0].annex_number,
                  document_id=u.document_id, segment_id=u.segment_id, confidence=87.5,
                  source="mcp-test")


def test_dis_karar_assign_eslesmeye_iz_birakir(tmp_path: Path) -> None:
    """assign kararı → AUTO eşleşme; güven/gerekçe/kaynak karardan gelir, denetim izine yazılır."""
    s = _eslesmis_oturum(tmp_path)
    karar = _assign_karari(s)
    sonuc = s.apply_external_decisions([karar])
    assert len(sonuc) == 1 and sonuc[0].ok is True
    assert sonuc[0].kind == ExternalDecisionKind.ASSIGN and sonuc[0].index == 0
    m = s.engine.match_by_id(sonuc[0].match_id)
    assert m is not None
    assert m.annex_number == karar.annex_number == sonuc[0].annex_number
    assert m.status == MatchStatus.AUTO
    assert m.confidence == 87.5 and m.rationale == "Yapay test kararı"
    assert [(e.field, e.value, e.weight) for e in m.evidence] == [("dış karar", "yapay zekâ (dış): mcp-test", 87.5)]
    assert [k.kind for k in s.decision_log] == [ExternalDecisionKind.ASSIGN]


def test_dis_kararlar_unassign_replace_ve_ceviri(tmp_path: Path) -> None:
    """Tek çağrıda unassign + replace + set_translate: sırayla uygulanır, hepsi ok=True."""
    s = _eslesmis_oturum(tmp_path)
    eslesmeler = sorted(s.engine.matching.matches, key=lambda m: (m.annex_number, m.order_in_annex))
    assert len(eslesmeler) >= 3, "yapay davada en az üç eşleşme olmalı"
    ceviri, degisecek, silinecek = eslesmeler[0], eslesmeler[1], eslesmeler[2]
    bagli = {x.document_id for x in s.engine.matching.matches}
    yeni = next(d for d in s.engine.documents
                if d.id not in bagli and not s.engine.is_container(d))

    sonuc = s.apply_external_decisions([
        _karar(ExternalDecisionKind.SET_TRANSLATE, match_id=ceviri.id, value=True),
        _karar(ExternalDecisionKind.REPLACE, match_id=degisecek.id, document_id=yeni.id),
        _karar(ExternalDecisionKind.UNASSIGN, match_id=silinecek.id),
    ])

    assert [x.ok for x in sonuc] == [True, True, True]
    assert [x.index for x in sonuc] == [0, 1, 2]
    assert s.engine.match_by_id(ceviri.id).translate is True
    yeni_eslesme = s.engine.match_by_id(sonuc[1].match_id)
    assert yeni_eslesme.document_id == yeni.id
    assert yeni_eslesme.annex_number == degisecek.annex_number
    assert yeni_eslesme.status == MatchStatus.AUTO
    assert s.engine.match_by_id(silinecek.id).status == MatchStatus.USER_REJECTED
    assert [k.kind for k in s.decision_log] == [ExternalDecisionKind.SET_TRANSLATE,
                                                ExternalDecisionKind.REPLACE,
                                                ExternalDecisionKind.UNASSIGN]


def test_dis_karar_add_annex_cekmeceden_ek_uretir(tmp_path: Path) -> None:
    """add_annex kararı → yeni ek; sonuçta eşleşme kimliği yok, ek numarası var."""
    s = _eslesmis_oturum(tmp_path)
    u = _acikta_belge(s)
    onceki = len(s.engine.analysis.annexes)
    sonuc = s.apply_external_decisions([_karar(
        ExternalDecisionKind.ADD_ANNEX, document_id=u.document_id, segment_id=u.segment_id,
        title="Dış kararla ek", subject="Test")])
    assert sonuc[0].ok is True and sonuc[0].match_id is None
    assert sonuc[0].annex_number == onceki + 1
    ek = next(a for a in s.engine.analysis.annexes if a.annex_number == sonuc[0].annex_number)
    assert ek.is_user_added is True


def test_dis_kararlar_karisik_gonderim_reddedilir(tmp_path: Path) -> None:
    """Dilekçe + eşleşme kararı aynı çağrıda → hepsi ok=False, durum değişmez."""
    s = _eslesmis_oturum(tmp_path)
    onceki = _eslesme_ozeti(s)
    sonuc = s.apply_external_decisions([
        _assign_karari(s),
        _karar(ExternalDecisionKind.ADD_TABLE, value=True),
    ])
    assert [x.ok for x in sonuc] == [False, False]
    assert all("ayrı gönderilmeli" in x.message for x in sonuc)
    assert _eslesme_ozeti(s) == onceki
    assert s.decision_log == []


def test_dis_kararlar_hatali_kararda_toplu_geri_alma(tmp_path: Path) -> None:
    """İkinci karar hata verirse oturum kararlar öncesine döner; hepsi ok=False."""
    s = _eslesmis_oturum(tmp_path)
    karar = _assign_karari(s)
    onceki = _eslesme_ozeti(s)
    asama = s.stage
    sonuc = s.apply_external_decisions([
        karar,
        _karar(ExternalDecisionKind.SET_TRANSLATE, match_id="olmayan-kimlik", value=True),
    ])
    assert [x.ok for x in sonuc] == [False, False]
    assert "Eşleşme bulunamadı" in sonuc[1].message
    assert sonuc[0].message == "Toplu karar geri alındı."
    assert _eslesme_ozeti(s) == onceki
    assert s.stage == asama
    assert s.decision_log == []
    # geri alınan belge çekmecede yeniden görünür
    assert any(u.document_id == karar.document_id for u in s.engine.matching.unmatched_documents)


def test_dis_kararlar_hatali_kararda_geri_alma_yigini_korunur(tmp_path: Path) -> None:
    """D5/KUSUR-4: toplu karar geri alınırken kullanıcının geri alma yığını SİLİNMEZ.

    `restore_state` geri alma yığınını boşaltır; toplu dış karar başarısız olduğunda bu yığın
    yedekten geri konmazsa kullanıcı "Geri Al" düğmesini kaybeder (`can_undo` False'a düşer).
    """
    s = _eslesmis_oturum(tmp_path)
    # Kullanıcı elle bir düzeltme yaptı: geri alma yığınında bir kayıt var.
    u = _acikta_belge(s)
    s.assign(s.engine.analysis.annexes[0].annex_number, u.document_id, u.segment_id)
    assert s.engine.can_undo is True
    etiket = s.engine.last_replace_label

    sonuc = s.apply_external_decisions([
        _karar(ExternalDecisionKind.SET_TRANSLATE, match_id="olmayan-kimlik", value=True),
    ])

    assert [x.ok for x in sonuc] == [False]
    assert s.engine.can_undo is True
    assert s.engine.last_replace_label == etiket


def test_dis_kararlar_dry_run_durumu_degistirmez(tmp_path: Path) -> None:
    """dry_run=True → kararlar denenir (ok=True) ama asıl oturum ve denetim izi değişmez."""
    s = _eslesmis_oturum(tmp_path)
    onceki = _eslesme_ozeti(s)
    sonuc = s.apply_external_decisions([_assign_karari(s)], dry_run=True)
    assert sonuc[0].ok is True and sonuc[0].match_id
    assert _eslesme_ozeti(s) == onceki
    assert s.decision_log == []
    assert s.engine.match_by_id(sonuc[0].match_id) is None


def test_dis_kararlar_yanlis_asamada_ok_false_doner(tmp_path: Path) -> None:
    """D5/KUSUR-9: eşleştirme öncesi (ANALYZED) eşleşme kararı istisna değil, ok=False üretir.

    Dilekçe kararları zaten böyle davranıyordu (`_dilekce_kararlari`); tutarlılık için eşleşme
    kararları da `ValueError` fırlatmaz, karar başına açıklayıcı sonuç döner.
    """
    s = oturum_kur(tmp_path)
    assert s.stage == SessionStage.ANALYZED
    sonuc = s.apply_external_decisions([_karar(ExternalDecisionKind.UNASSIGN, match_id="x")])
    assert [x.ok for x in sonuc] == [False]
    assert "eşleştirilmeli" in sonuc[0].message
    assert s.stage == SessionStage.ANALYZED
    assert s.decision_log == []
    assert s.engine.matching is None


def test_decision_log_durumda_tasinir(tmp_path: Path) -> None:
    """Denetim izi `to_state`/`restore_state` ile taşınır (derin kopya)."""
    s = _eslesmis_oturum(tmp_path)
    s.apply_external_decisions([_assign_karari(s)])
    durum = s.to_state()
    assert len(durum.decision_log) == 1
    yeni = CaseSession()
    yeni.restore_state(durum)
    assert [k.kind for k in yeni.decision_log] == [ExternalDecisionKind.ASSIGN]
    assert yeni.decision_log[0].rationale == "Yapay test kararı"
    yeni.decision_log[0].rationale = "değişti"
    assert s.decision_log[0].rationale == "Yapay test kararı"


# --------------------------------------------------------------------------- #
# E13 — dilekçe kararları (apply_numbering_fix / add_table / foreign_answer /
#        accept_suggestions → tek `decide` çağrısı)
# --------------------------------------------------------------------------- #


def _ek_numaralari(s: CaseSession) -> list[int]:
    """Dilekçe eklerinin numaraları (sırayla)."""
    return [a.annex_number for a in s.engine.analysis.annexes]


def test_dilekce_kararlari_decide_ile_esdeger(tmp_path: Path) -> None:
    """Aynı yapay davada decide(...) ile dış kararlar aynı sonucu verir (ekler, bayraklar, aşama)."""
    a = oturum_kur(tmp_path / "a")
    b = oturum_kur(tmp_path / "b")
    a.decide(apply_fix=True, add_table=True)

    sonuc = b.apply_external_decisions([
        _karar(ExternalDecisionKind.APPLY_NUMBERING_FIX, value=True),
        _karar(ExternalDecisionKind.ADD_TABLE, value=True),
        _karar(ExternalDecisionKind.ACCEPT_SUGGESTIONS, value=True),
    ])

    assert [x.ok for x in sonuc] == [True, True, True]
    assert [x.index for x in sonuc] == [0, 1, 2]
    assert a.stage == b.stage == SessionStage.DECIDED
    assert _ek_numaralari(b) == _ek_numaralari(a)
    assert b.engine.apply_fix is a.engine.apply_fix is True
    assert b.engine.add_table is a.engine.add_table is True
    assert b.engine.current_petition.name == a.engine.current_petition.name
    assert [k.kind for k in b.decision_log] == [ExternalDecisionKind.APPLY_NUMBERING_FIX,
                                                ExternalDecisionKind.ADD_TABLE,
                                                ExternalDecisionKind.ACCEPT_SUGGESTIONS]
    assert all(x.message for x in sonuc)


def test_dilekce_karari_foreign_answer_uygular(tmp_path: Path) -> None:
    """foreign_answer kararı → anahtarlar include_foreign'e yazılır ve karar DECIDED'a taşır."""
    s = oturum_kur(tmp_path)
    sonuc = s.apply_external_decisions([
        _karar(ExternalDecisionKind.FOREIGN_ANSWER, foreign_keys=[(2, 0)]),
    ])
    assert sonuc[0].ok is True
    assert s.engine.include_foreign == {(2, 0)}
    assert s.stage == SessionStage.DECIDED
    assert "şüpheli atıf" in sonuc[0].message


def test_dilekce_kararlari_analized_degilken_reddedilir(tmp_path: Path) -> None:
    """ANALYZED dışındaki aşamada dilekçe kararı → hepsi ok=False, durum değişmez."""
    s = _eslesmis_oturum(tmp_path)
    onceki = _eslesme_ozeti(s)
    sonuc = s.apply_external_decisions([_karar(ExternalDecisionKind.ADD_TABLE, value=True)])
    assert sonuc[0].ok is False
    assert "eşleştirmeden önce" in sonuc[0].message
    assert s.stage == SessionStage.MATCHED
    assert _eslesme_ozeti(s) == onceki
    assert s.decision_log == []


def test_dilekce_kararlari_cift_tur_reddedilir(tmp_path: Path) -> None:
    """Aynı karar türü iki kez gönderilirse hiçbiri uygulanmaz."""
    s = oturum_kur(tmp_path)
    onceki = _ek_numaralari(s)
    sonuc = s.apply_external_decisions([
        _karar(ExternalDecisionKind.ADD_TABLE, value=True),
        _karar(ExternalDecisionKind.ADD_TABLE, value=False),
    ])
    assert [x.ok for x in sonuc] == [False, False]
    assert all("Aynı karar türü" in x.message for x in sonuc)
    assert s.stage == SessionStage.ANALYZED
    assert s.engine.add_table is False
    assert _ek_numaralari(s) == onceki
    assert s.decision_log == []


def test_dilekce_kararlari_dry_run_durumu_degistirmez(tmp_path: Path) -> None:
    """dry_run=True → karar denenir (ok=True) ama durum, aşama ve denetim izi değişmez."""
    s = oturum_kur(tmp_path)
    karar = _karar(ExternalDecisionKind.APPLY_NUMBERING_FIX, value=True)
    sonuc = s.apply_external_decisions([karar], dry_run=True)
    assert sonuc[0].ok is True
    assert s.stage == SessionStage.ANALYZED
    assert s.engine.apply_fix is False
    assert s.decision_log == []

    # gerçek uygulama sonrası aynı karar yazılır
    sonuc = s.apply_external_decisions([karar])
    assert sonuc[0].ok is True
    assert s.stage == SessionStage.DECIDED
    assert s.engine.apply_fix is True
    assert [k.kind for k in s.decision_log] == [ExternalDecisionKind.APPLY_NUMBERING_FIX]


def test_dilekce_kararlari_hatada_geri_alinir(tmp_path: Path, monkeypatch) -> None:
    """Kararlar uygulanırken hata çıkarsa oturum kararlar öncesine döner; hepsi ok=False."""
    s = oturum_kur(tmp_path)
    onceki = _ek_numaralari(s)

    def _patlat(*_a, **_k):
        raise RuntimeError("yapay hata")

    monkeypatch.setattr(s.engine, "apply_decisions", _patlat)
    sonuc = s.apply_external_decisions([
        _karar(ExternalDecisionKind.ADD_TABLE, value=True),
        _karar(ExternalDecisionKind.APPLY_NUMBERING_FIX, value=True),
    ])
    assert [x.ok for x in sonuc] == [False, False]
    assert all("yapay hata" in x.message for x in sonuc)
    assert s.stage == SessionStage.ANALYZED
    assert s.engine.add_table is False
    assert _ek_numaralari(s) == onceki
    assert s.decision_log == []


def test_session_pyqt6_yuklemez() -> None:
    """`src.session` içe aktarımı arayüz kütüphanesini yüklememeli (MCP/sunucu tarafı)."""
    sonuc = subprocess.run(
        [sys.executable, "-c", "import src.session, sys; print('PyQt6' in sys.modules)"],
        cwd=str(PROJE_KOK), capture_output=True, text=True, timeout=180,
    )
    assert sonuc.returncode == 0, sonuc.stderr
    assert sonuc.stdout.strip() == "False"


# --------------------------------------------------------------------------- #
# U2 — arayüz ince temsilcileri (MainWindow artık session'ı çağırıyor)
# --------------------------------------------------------------------------- #
def _arayuz_engine(tmp_path: Path) -> EkleController:
    """Arayüzün dosya seçiminde yaptığı gibi denetleyici alanlarını doldurur (open_case yok)."""
    dilekce, klasor = dava_kur(tmp_path)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder = dilekce, klasor
    ctl.output_dir = tmp_path / "cikti"
    return ctl


def test_arayuz_temsilcileri_asamayi_gunceller(tmp_path: Path) -> None:
    ctl = _arayuz_engine(tmp_path)
    s = CaseSession(engine=ctl, use_llm=False, ocr=False)
    assert s.stage == SessionStage.NEW

    s.analyze()                       # arayüzden devralma: dava açılmış sayılır
    assert s.stage == SessionStage.ANALYZED
    s.apply_foreign_answer(set())     # boş cevap: yeniden analiz yok, aşama korunur
    assert s.stage == SessionStage.ANALYZED
    s.accept_suggestions()
    assert s.stage == SessionStage.ANALYZED
    s.apply_decisions(False, False)
    assert s.stage == SessionStage.DECIDED

    rapor = s.index_and_match()
    assert s.stage == SessionStage.MATCHED
    assert rapor is s.engine.matching
    assert rapor.matches


def test_arayuzden_devral_eksik_secimde_hata(tmp_path: Path) -> None:
    dilekce, _ = dava_kur(tmp_path)
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition = dilekce            # klasör seçilmedi → dava açılmış sayılmaz
    s = CaseSession(engine=ctl, use_llm=False, ocr=False)
    with pytest.raises(ValueError, match="önce dava açılmalı"):
        s.analyze()
    assert s.stage == SessionStage.NEW


def test_arayuz_run_analysis_temsilcisi(tmp_path: Path) -> None:
    ctl = _arayuz_engine(tmp_path)
    s = CaseSession(engine=ctl, use_llm=False, ocr=False)
    rapor = s.run_analysis(lambda tur, baglam: False)
    assert s.stage == SessionStage.MATCHED
    assert rapor.matches
    assert s.engine.matching is rapor


# --------------------------------------------------------------------------- #
# U4a — ince temsilciler: set_status / add_unmatched_as_annex
# --------------------------------------------------------------------------- #
def test_set_status_temsilcisi(tmp_path: Path) -> None:
    """`set_status` doğrudan denetleyiciye devreder; aşama geri alınmaz."""
    s = _eslesmis_oturum(tmp_path)
    m = _ilk_eslesme(s)
    s.set_status(m.id, MatchStatus.USER_CONFIRMED)
    assert s.engine.match_by_id(m.id).status == MatchStatus.USER_CONFIRMED
    assert s.stage == SessionStage.MATCHED


def test_set_translate_all_analiz_oncesi(tmp_path: Path) -> None:
    """Arayüz analizden önce kutuyu kapatabilir: eşleştirme yokken aşama ön koşulu aranmaz."""
    s = oturum_kur(tmp_path, analiz=False)      # OPENED
    s.set_translate_all(False)
    assert s.engine.translate_enabled is False
    assert s.stage == SessionStage.OPENED


def test_add_unmatched_as_annex_temsilcisi(tmp_path: Path) -> None:
    """`add_unmatched_as_annex(u, …)` açıkta kalan belgeyi yeni ek yapar (add_annex'e zorlamaz)."""
    s = _eslesmis_oturum(tmp_path)
    if not s.engine.matching.unmatched_documents:
        pytest.skip("yapay davada açıkta kalan belge yok")
    u = s.engine.matching.unmatched_documents[0]
    onceki = len(s.engine.analysis.annexes)
    annex = s.add_unmatched_as_annex(u, "Konşimento", "Yükün teslim alındığının ispatı")
    assert annex.annex_number == onceki + 1
    assert annex.title == "Konşimento" and annex.is_user_added
    assert any(x.annex_number == annex.annex_number for x in s.engine.matching.matches)
    assert s.stage == SessionStage.MATCHED
