"""Dilekçe ek-atfı tespiti K3: yakalama ağı (aday atıflar).

Kural yolunun almadığı geniş atıf biçimleri ("EK_1", "3 nolu dosya", "Ek (1)", "1 sıra no'lu belge", "Ekler 1-3 ile") SESSİZCE kaybolmaz,
``candidate_references`` olarak sorulur (varsayılan: ek sayılmaz). Ollama gerekmez; yalnız kural tabanlı yol.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from scripts.sentetik import dilekce as dk
from src.models.schemas import (
    CaseSessionState, ExtractionMethod, FileType, ReferenceKind,
)
from src.parsers import petition_analyzer as pa


def _an(paras, **kw):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False, **kw)


def _nums(a):
    return sorted(x.annex_number for x in a.annexes)


def _cand(a):
    """Sorulan aday atıfların numaraları (aralık ortaları sayılmaz)."""
    return sorted({r.annex_number for r in a.candidate_references if r.char_start != r.char_end})


# --------------------------------------------------------------------------- yakalama (S5, S10-S13 biçimleri)

# P4/İş 2a (S5): bu beş biçim artık KURAL atfıdır (belirsizlik yok: kapanış parantezi + birim yok, "ekli/ekteki" kanıtı, "eklerin N numaralısı")
@pytest.mark.parametrize("paras, expected", [
    (["Kira sözleşmesi EK (1) ile sabittir.", "İhtarname EK (2) olarak sunulmuştur."], [1, 2]),
    (["Dekontlar Ek (1)'de, makbuzlar ise Ek (2)'de yer almaktadır."], [1, 2]),
    (["Ödeme kayıtları ekteki 1 nolu dosyada, banka yazısı ise 2 nolu dosyada bulunmaktadır."], [1, 2]),
    (["Tespit tutanağı ekli belge 1'de, fotoğraflar ekli belge 2'de yer almaktadır."], [1, 2]),
    (["Hesap dökümü eklerin 1 numaralısıdır.", "İhtarname eklerin 2 numaralısıdır."], [1, 2]),
])
def test_s5_guvenli_bicimler_kural_atfi(paras, expected):
    a = _an(paras)
    assert _nums(a) == expected
    assert _cand(a) == []


@pytest.mark.parametrize("paras, expected", [
    (["Teslim tutanağı 1 sıra no'lu belge olarak sunulmuştur.", "Fatura 2 sıra no'lu belgedir."], [1, 2]),
    (["Hesap özeti EK_1 başlıklı dosyada, ihtarname EK_2 başlıklı dosyadadır."], [1, 2]),
    # K6 (12.11): "EK_1", "Delil N", "Ek-Belge N", "[EK-1]", "EK/1", "N No.lu ek", "1. ek", "(Ekler: 1, 2)" vb. artık KURAL atfı;
    # bunların testleri tests/test_dilekce_k5_k6.py içindedir. Burada yalnız hâlâ aday (sorulan) kalan biçimler vardır.
])
def test_ag_atifi_aday_olarak_sorar_ek_saymaz(paras, expected):
    a = _an(paras)
    assert _cand(a) == expected
    assert a.annexes == []   # varsayılan: ek sayılmaz
    for r in a.candidate_references:
        assert r.kind == ReferenceKind.INLINE_TAG and r.context
        assert a.paragraphs[r.paragraph_index][r.char_start:r.char_end] == r.raw_text


def test_aralik_aday_uclari_sorulur_ortasi_kabulde_gelir():
    a = _an(["Faturalar Ekler 1-3 ile ispatlanmıştır."])
    assert _cand(a) == [1, 3]
    key = pa.candidate_key(a, a.candidate_references[0])
    assert {pa.candidate_key(a, r) for r in a.candidate_references} == {key}   # tek grup, tek anahtar
    b = _an(["Faturalar Ekler 1-3 ile ispatlanmıştır."], include_foreign={key})
    assert _nums(b) == [1, 2, 3] and not b.candidate_references and not b.issues


# --------------------------------------------------------------------------- tuzaklar ağa düşmez

@pytest.mark.parametrize("text", [
    "12.03.2024 tarihli belge 12.03.2024 ile ek süre verilmiştir.",
    "Ek 3 gün süre verilmiştir; ek 3 adet sunuldu; ek 2 sayfa; delil 3 adet.",
    "Kanunun Ek 2. maddesi uyarınca; ek 5. madde gereği.",
    "1 numaralı ek protokol ile 2 nolu ek sözleşme imzalanmıştır.",
    "Ek sözleşme, ek karar ve ek ödeme yapılmıştır; ek-a ve ek-b etiketleri.",
    "3. madde ve 5. fıkra; 7 numaralı madde; 2 nolu daire.",
    "Ek 5.000,00 TL ödenmiştir; ek 100 TL; belge 12 Mart 2024 tarihli.",
    "belge no 123; belge 2024 yılında; delil 12/03/2024 tarihli.",
    "Belge 7 numaralı dairede muhafaza edilmektedir.",
    "[BURAYA EK-2 KOYUNUZ] Fatura ödenmemiştir.",
    "2. Ek sözleşme yapılmıştır. Ek olarak 3 delil sunulmuştur.",
    "HMK 194. maddede delil 1 hafta; belge 3 nüsha.",
    "16.11.2023 tarihli 1. Ek ve 06.08.2024 tarihli 2. Ek bilirkişi raporları sunulmuştur.",
])
def test_tuzaklar_aday_cikarmaz(text):
    a = _an(["Başlık satırı.", text])
    assert a.candidate_references == [], text


def test_kural_yolunun_kabul_ettigi_atif_aday_olmaz():
    a = _an(["Sözleşme (EK-1) ve ihtarname Ek-2 ile sunulmuştur."])
    assert _nums(a) == [1, 2] and a.candidate_references == []


def test_supheli_yabanci_atif_aday_olmaz():
    a = _an(["Dava Dilekçemize Ek-16 olarak sunulan belge.", "Ayrıca Ek-1 sunulmuştur."])
    assert [r.annex_number for r in a.foreign_references] == [16]
    assert a.candidate_references == []


def test_delil_listesi_bolgesi_taranmaz():
    a = _an(["Sözleşme Ek-1 ile sabittir.", "DELİLLER", "1- Kira sözleşmesi (delil 1)", "2- İhtarname EK_2"])
    assert a.candidate_references == []


# --------------------------------------------------------------------------- anahtar kararlılığı

def test_aday_anahtari_negatif_sabit_ve_yabanciyla_cakismaz():
    paras = ["Sözleşme Ek-1 ile, ihtarname EK_2 ile, dekont EK_3 ile sunulmuştur."]
    a = _an(paras)
    keys = [pa.candidate_key(a, r) for r in a.candidate_references]
    assert keys == [(0, -2), (0, -3)]   # kural yolunun kabul ettiği Ek-1 de ağ sırası (-1) almıştır
    assert all(k[1] < 0 for k in keys)
    # ikinci adayı kabul etmek anahtarları değiştirmez
    b = _an(paras, include_foreign={(0, -3)})
    assert len(b.annexes) == 2 and 3 in _nums(b) or _nums(b) == [1, 2]
    assert [pa.candidate_key(b, r) for r in b.candidate_references] == [(0, -2)]


def test_kabul_edilen_aday_gercek_ek_olur_tutarlilik_ve_numara_onerisi():
    paras = ["Sözleşme Ek-1 ile sabittir.", "İhtarname EK_3 ile sabittir."]
    a = _an(paras)
    assert _cand(a) == [3]
    key = pa.candidate_key(a, a.candidate_references[0])
    assert key == (1, -1)
    b = _an(paras, include_foreign={key})
    assert _nums(b) == [1, 3]
    assert "skipped_number" in {i.type.value for i in b.issues}
    assert b.proposed_fix is not None and b.proposed_fix.mapping[3] == 2
    ref = next(r for x in b.annexes if x.annex_number == 3 for r in x.references)
    assert ref.kind == ReferenceKind.INLINE_TAG and ref.method == ExtractionMethod.REGEX
    assert not b.candidate_references


def test_numara_duzeltmesi_kabul_edilen_adayi_yeniden_numaralar(tmp_path: Path):
    from src.parsers.docx_updater import apply_numbering_fix
    from docx import Document

    src = dk.write_docx(["Sözleşme Ek-1 ile sabittir.", "İhtarname EK_3 ile sabittir.",
                         "Dekont (Delil 4) ile ödenmiştir."], tmp_path / "d.docx")
    a = pa.analyze_petition(src, use_llm=False, ocr_quotes=False)
    assert _cand(a) == [3, 4]
    keys = {pa.candidate_key(a, r) for r in a.candidate_references}
    b = pa.analyze_petition(src, use_llm=False, ocr_quotes=False, include_foreign=keys)
    assert _nums(b) == [1, 3, 4] and b.proposed_fix is not None
    out = apply_numbering_fix(src, b, b.proposed_fix, tmp_path / "duz.docx")
    metin = "\n".join(p.text for p in Document(str(out)).paragraphs)
    assert "EK_2 ile sabittir" in metin and "Delil 3" in metin and "Ek-1" in metin
    # düzeltilmiş dosyada anahtarlar aynı kalır: aynı küme aynı sonucu verir
    c = pa.analyze_petition(out, use_llm=False, ocr_quotes=False, include_foreign=keys)
    assert _nums(c) == [1, 2, 3] and not c.candidate_references


# --------------------------------------------------------------------------- denetleyici / oturum / MCP

def _denetleyici(tmp_path: Path, paras):
    from src.ui.controller import EkleController

    pet = dk.write_docx(paras, tmp_path / "dilekce.docx")
    klasor = tmp_path / "gelen"
    klasor.mkdir()
    ctl = EkleController(use_llm=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor, tmp_path / "cikti"
    ctl.analyze_petition()
    return ctl


def test_denetleyici_aday_sorusu_gruplar_ve_varsayilan_isaretsiz(tmp_path: Path):
    from src.ui.controller import Q_CANDIDATE, Q_CANDIDATE_TEXT

    ctl = _denetleyici(tmp_path, ["Faturalar Ekler 1-3 ile ispatlanmıştır.", "Sözleşme EK_5 ile sabittir."])
    q = ctl.candidate_question()
    assert Q_CANDIDATE == "candidate_references" and q["question"] == Q_CANDIDATE_TEXT
    assert "Ek atfı olabilir" in Q_CANDIDATE_TEXT
    assert [it["label"] for it in q["items"]] == ["Ek-1, Ek-3", "Ek-5"]
    assert all(it["oneri"] is None and it["gerekce"] == "" and it["guven"] is None for it in q["items"])
    assert ctl.original_analysis.annexes == []
    ctl.apply_candidate_answer(None)       # boş/None cevap: hiçbiri ek sayılmaz
    ctl.apply_candidate_answer(True)
    ctl.apply_candidate_answer(set())
    assert ctl.original_analysis.annexes == [] and ctl.include_foreign == set()
    ctl.apply_candidate_answer({tuple(q["items"][1]["key"])})
    assert _nums(ctl.original_analysis) == [5] and ctl.include_foreign == {tuple(q["items"][1]["key"])}
    # ikinci cevap öncekini silmez (birleşim)
    ctl.apply_candidate_answer({tuple(q["items"][0]["key"])})
    assert _nums(ctl.original_analysis) == [1, 2, 3, 5] and len(ctl.include_foreign) == 2
    assert ctl.candidate_question() is None


def test_run_analysis_sorulari_yabanci_aday_sirasiyla_sorar(tmp_path: Path):
    from src.ui.controller import Q_CANDIDATE, Q_FOREIGN

    ctl = _denetleyici(tmp_path, ["Dava Dilekçemize Ek-16 olarak sunulan belge.", "Sözleşme Ek-1 ile sabittir.",
                                  "İhtarname EK_2 ile sabittir."])
    sorular: list[str] = []

    def cevap(kind, ctx):
        sorular.append(kind)
        if kind == Q_CANDIDATE:
            return {tuple(it["key"]) for it in ctx["items"]}
        return False

    ctl.run_analysis(cevap)
    assert sorular[:2] == [Q_FOREIGN, Q_CANDIDATE]
    assert 2 in {a.annex_number for a in ctl.original_analysis.annexes}


def test_oturum_sorulari_ve_kalicilik_negatif_anahtar(tmp_path: Path):
    from src.session import CaseSession
    from src.ui.controller import Q_CANDIDATE
    from tests._session_yardim import klasor_yaz

    pet = dk.write_docx(["Sözleşme Ek-1 ile sabittir.", "İhtarname EK_2 ile sabittir."], tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    s.analyze()
    sorular = s.questions()
    assert Q_CANDIDATE in sorular
    key = tuple(sorular[Q_CANDIDATE]["items"][0]["key"])
    s.apply_candidate_answer({key})
    assert s.engine.include_foreign == {key} and key[1] < 0
    durum = s.to_state()
    assert durum.include_foreign == [key]
    geri = CaseSessionState.model_validate_json(durum.model_dump_json())   # JSON gidiş-dönüş
    assert [tuple(k) for k in geri.include_foreign] == [key]
    s2 = CaseSession(use_llm=False, ocr=False)
    s2.restore_state(geri)
    assert s2.engine.include_foreign == {key}


def test_mcp_karari_aday_anahtarini_kabul_eder_ve_ozet_aday_listeler(tmp_path: Path):
    from src.mcp_server.araclar import _analiz_ozeti
    from src.models.schemas import ExternalDecision, ExternalDecisionKind
    from src.session import CaseSession
    from tests._session_yardim import klasor_yaz

    pet = dk.write_docx(["Sözleşme Ek-1 ile sabittir.", "İhtarname EK_2 ile sabittir."], tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    analiz = s.analyze()
    ozet = _analiz_ozeti(s, analiz, onayli=True)
    assert [(x["ek_no"], x["anahtar"]) for x in ozet["aday_atiflar"]] == [(2, [1, -1])]
    assert _analiz_ozeti(s, analiz, onayli=False)["aday_atiflar"] == []   # onaysızda metin/atıf verilmez
    json.dumps(ozet, ensure_ascii=False)
    sonuc = s.apply_external_decisions([ExternalDecision(
        kind=ExternalDecisionKind.FOREIGN_ANSWER, foreign_keys=[(1, -1)], rationale="test")])
    assert sonuc[0].ok and "aday atıf" in sonuc[0].message
    assert s.engine.include_foreign == {(1, -1)}
    assert sorted(a.annex_number for a in s.engine.original_analysis.annexes) == [1, 2]


def test_aday_dialogu_varsayilan_isaretsiz_ve_oneri_alani_istege_bagli():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from src.ui.controller import Q_CANDIDATE
    from src.ui.dialogs import dialogs as dg

    app = QApplication.instance() or QApplication([])   # referans tutulur (silinirse Qt çöker)
    ctx = {"question": "q", "items": [
        {"key": (3, -1), "label": "Ek-1", "context": "Sözleşme EK_1 ile sabittir.", "ifade": "EK_1"},
        {"key": (4, -2), "label": "Ek-2", "context": "x", "ifade": "", "oneri": True, "gerekce": "Cümle ek diyor",
         "guven": 80.0},
    ]}
    dlg = dg.CandidateRefsDialog(ctx)
    assert dlg.included() == {(4, -2)}   # yalnız yapay zekâ önerdiği önceden işaretli; ötekiler işaretsiz
    dlg.boxes[0][0].setChecked(True)
    assert dlg.included() == {(3, -1), (4, -2)}
    ctx["items"][1].pop("oneri")
    assert dg.CandidateRefsDialog(ctx).included() == set()
    assert Q_CANDIDATE == "candidate_references" and app is not None
