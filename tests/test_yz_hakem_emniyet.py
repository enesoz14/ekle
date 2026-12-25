"""YZ hakem emniyeti (uçtan uca bulgular).

Genel ilke: yerel yapay zekâ (7B hakem, gömme sırası, dilekçe çözümlemesinden gelen çoğul başlık) kural tabanlı yolun
yanlış 0 verdiği yerde sayfayı yanlış eke GÖTÜRMEZ; emin değilse parça açıkta kalır.

Ollama sahte; ``_score_pair`` kontrollü puanlarla değiştirilir (gerçek içerik yok, yapay kurgular)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.models.schemas import (
    ClientDocument,
    DocumentSegment,
    FileType,
    MatchEvidence,
    PageText,
    PetitionAnnex,
)
from tests.test_matcher import mk_analysis, mk_doc


# --------------------------------------------------------------------------- yardımcılar
def _kanit(*alanlar: tuple[str, float]) -> list[MatchEvidence]:
    return [MatchEvidence(field=f, value="x", weight=w) for f, w in alanlar]


def _skorla(monkeypatch, tablo: dict[tuple[int, str], tuple[float, list[tuple[str, float]]]]):
    """(ek no, belge adı) -> (puan, kanıtlar). Tabloda olmayan çift 0 puan."""
    def sahte(a, c, *args, **kw):
        s = mt._Score()
        v, ev = tablo.get((a.number, c.doc.original_name), (0.0, []))
        s.value, s.evidence, s.rationale = v, _kanit(*ev), "sahte"
        return s
    monkeypatch.setattr(mt, "_score_pair", sahte)


def _hakem(monkeypatch, *, check=(True, 95.0), secim=(-1, 0)):
    """Tekli hakem ``check`` döner; adaylar arası seçim ``secim`` döner. Gömme yok."""
    cagri = {"check": 0, "secim": 0}

    def gen(prompt, **kw):
        if "ADAYLAR:" in prompt:
            cagri["secim"] += 1
            return {"choice": secim[0], "confidence": secim[1]}
        cagri["check"] += 1
        return {"match": check[0], "confidence": check[1]}

    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
    monkeypatch.setattr(ollama_client, "generate_json", gen)
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("gömme yok")))
    return cagri


def _cok_sayfali(ad: str, sayfa: int, metin: str = "genel yazışma"):
    d = ClientDocument(path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="0", size_bytes=1,
                       page_count=sayfa, pages=[PageText(page_index=i, text=metin) for i in range(sayfa)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=ad, page_start=0, page_end=sayfa - 1, doc_type="",
                                  title="")]
    return d


def _ek(no: int, baslik: str) -> PetitionAnnex:
    return PetitionAnnex(annex_number=no, title=baslik)


def _atananlar(rep) -> dict[str, int]:
    by = {}
    for m in rep.matches:
        by[m.document_id] = m.annex_number
    return by


def _ad_ek(rep, docs) -> dict[str, int]:
    ad = {d.id: d.original_name for d in docs}
    return {ad[m.document_id]: m.annex_number for m in rep.matches}


# --------------------------------------------------------------------------- 1. onay değeri sıralamayı korur
def test_onay_degeri_sirayi_korur_ve_esigin_ustunde():
    esik = 60.0
    ham = [48.0, 54.0, 60.5, 65.9, 67.0, 67.9]
    onayli = [mt._approved_value(h, esik, 95.0) for h in ham]
    assert all(v >= esik + 2.0 for v in onayli)
    assert onayli == sorted(onayli) and len(set(onayli)) == len(onayli), onayli
    # modelin güveni yalnız ikincil berabere bozucu: güven farkı ham puan farkını geçemez
    assert mt._approved_value(65.9, esik, 100.0) < mt._approved_value(67.0, esik, 50.0)


def test_ayni_eke_evet_alan_iki_adayda_kural_puani_yuksek_olan_kazanir(monkeypatch):
    """İki belge de aynı tek eke "evet" aldı; ham puanı yüksek olan doğru belge, az farkla geride kalan
    yanlış belgeyle eşitlenip berabere bozmada kaybediyordu."""
    ek = _ek(2, "Tutanak")
    yanlis = mk_doc("a.pdf", "TUTANAK A", "TUTANAK alfa beta gamma teslim", "Tutanak")
    dogru = mk_doc("b.pdf", "TUTANAK B", "TUTANAK delta epsilon zeta devir", "Tutanak")
    _skorla(monkeypatch, {(2, "a.pdf"): (65.9, [("tarih", 25.0), ("atıf_paragrafı", 12.0)]),
                          (2, "b.pdf"): (67.0, [("tarih", 25.0), ("atıf_paragrafı", 12.0)])})
    cagri = _hakem(monkeypatch, check=(True, 95.0))
    rep = mt.match_annexes(mk_analysis(ek), [yanlis, dogru], use_llm=True)
    assert cagri["check"] == 2, "kurgu hakem bandına girmedi"
    atama = _ad_ek(rep, [yanlis, dogru])
    assert atama == {"b.pdf": 2}, atama


# --------------------------------------------------------------------------- 2. büyük parça + yalnız zayıf kanıt
@pytest.mark.parametrize("sayfa,kanit,atanir", [
    (7, [("atıf_paragrafı", 30.3)], False),                      # uzun yazışma, yalnız paragraf sözcükleri
    (2, [("atıf_paragrafı", 30.3)], True),                       # küçük parça: model onayı yeter 
    (7, [("atıf_paragrafı", 12.0), ("tarih", 25.0)], True),      # büyük ama somut kanıtlı (tarih)
])
def test_buyuk_parca_zayif_kanitla_model_onayiyla_atanmaz(monkeypatch, sayfa, kanit, atanir):
    ek = _ek(7, "Yazışmalar")
    d = _cok_sayfali("buyuk.pdf", sayfa)
    _skorla(monkeypatch, {(7, "buyuk.pdf"): (56.2, kanit)})
    cagri = _hakem(monkeypatch, check=(True, 95.0))
    rep = mt.match_annexes(mk_analysis(ek), [d], use_llm=True)
    assert cagri["check"] == 1, "kurgu hakem bandına girmedi"
    assert bool(rep.matches) is atanir, [(m.confidence, m.rationale) for m in rep.matches]


# --------------------------------------------------------------------------- 3. yapay zekâ seçimi dolu eke uyan belgeyi taşımaz
@pytest.mark.parametrize("rakip_puan,atanir", [(69.5, False), (20.0, True)])
def test_secim_kapasite_nedeniyle_acikta_kalan_belgeyi_baska_eke_tasimaz(monkeypatch, rakip_puan, atanir):
    """Tek belge alan eke uyan ama kapasite yüzünden açıkta kalan belge, dilekçedeki tesadüfi
    boş bir eke model seçimiyle verilmişti. Dolu eke eşiği geçecek kadar uyan belge boş eke taşınmaz."""
    ek3, ek20 = _ek(3, "Ek-3"), _ek(20, "Ek-20")
    ana = mk_doc("ana.pdf", "", "ana belge", "")
    artik = mk_doc("artik.pdf", "", "artık belge", "")
    _skorla(monkeypatch, {
        (3, "ana.pdf"): (90.0, [("tarih", 25.0), ("atıf_paragrafı", 30.0)]),
        (3, "artik.pdf"): (rakip_puan, [("atıf_paragrafı", 20.0)]),
        (20, "artik.pdf"): (30.8, [("atıf_paragrafı", 14.1)]),
    })
    cagri = _hakem(monkeypatch, check=(False, 50.0), secim=(0, 90.0))
    rep = mt.match_annexes(mk_analysis(ek3, ek20), [ana, artik], use_llm=True)
    assert cagri["secim"] >= 1, "yapay zekâ seçimi çalışmadı"
    atama = _ad_ek(rep, [ana, artik])
    assert atama.get("ana.pdf") == 3
    assert (atama.get("artik.pdf") == 20) is atanir, atama


# --------------------------------------------------------------------------- 4. çoğul ek, rakipli ikinci belge
def _faturali_kurgu(monkeypatch, ek_puani, rakip_puani, kanit):
    irs = mk_doc("irs.pdf", "", "irsaliye", "")
    f1 = mk_doc("f1.pdf", "FATURA", "FATURA seri A fiyat nakliye deniz", "Fatura")
    f2 = mk_doc("f2.pdf", "FATURA", "FATURA seri B sirket usd bedel", "Fatura")
    _skorla(monkeypatch, {
        (6, "irs.pdf"): (91.4, [("belge_türü", 35.0), ("atıf_paragrafı", 34.4)]),
        (7, "f1.pdf"): (73.2, kanit),
        (6, "f1.pdf"): (57.5, [("belge_türü", 35.0), ("atıf_paragrafı", 22.7)]),
        (7, "f2.pdf"): (ek_puani, kanit),
        (6, "f2.pdf"): (rakip_puani, [("belge_türü", 35.0), ("atıf_paragrafı", 22.7)]),
    })
    return [irs, f1, f2]


@pytest.mark.parametrize("ek_puani,rakip_puani,kanit,f2_girer", [
    (72.7, 57.0, [("belge_türü", 35.0), ("atıf_paragrafı", 16.0)], False),   # rakip makul, fark < 20: belirsiz
    (70.0, 40.0, [("belge_türü", 35.0), ("atıf_paragrafı", 16.0)], True),    # rakip zayıf: çoğul ek alır
    (72.7, 57.0, [("belge_türü", 35.0), ("tutar", 30.0)], True),             # somut kanıt (tutar): kural uygulanmaz
])
def test_cogul_ekte_rakipli_ikinci_belge(monkeypatch, ek_puani, rakip_puani, kanit, f2_girer):
    docs = _faturali_kurgu(monkeypatch, ek_puani, rakip_puani, kanit)
    ek6 = PetitionAnnex(annex_number=6, title="Sevk irsaliyesi ve fatura")
    ek7 = PetitionAnnex(annex_number=7, title="Faturalar")
    _hakem(monkeypatch)
    rep = mt.match_annexes(mk_analysis(ek6, ek7), docs, use_llm=False)
    atama = _ad_ek(rep, docs)
    assert atama.get("irs.pdf") == 6 and atama.get("f1.pdf") == 7, atama
    assert (atama.get("f2.pdf") == 7) is f2_girer, atama


def test_cogul_ek_ikinci_belge_sorusu_helper():
    """Yardımcı: rakip yok / çok zayıf rakip -> belirsiz değil."""
    ek_a, ek_b = _ek(1, "A"), _ek(2, "B")
    ek_a.title = "A"
    a = mt._build_annexes(mk_analysis(ek_a, ek_b), None)
    sc = {(0, 0): mt._Score(value=72.0, evidence=_kanit(("belge_türü", 35.0))),
          (1, 0): mt._Score(value=45.0, evidence=_kanit(("belge_türü", 35.0)))}
    assert not mt._extra_doc_contested(a, sc, 0, 0, 60.0)          # rakip 45 < 50
    sc[(1, 0)].value = 58.0
    assert mt._extra_doc_contested(a, sc, 0, 0, 60.0)              # makul rakip, fark 14 < 20
    sc[(0, 0)].value = 80.0
    assert not mt._extra_doc_contested(a, sc, 0, 0, 60.0)          # fark 22 >= 20


# --------------------------------------------------------------------------- 5. komşu birleştirme sert kanıtlı parçayı ezmez
def _uc_parcali(ad="rapor.pdf"):
    d = ClientDocument(path=Path(ad), original_name=ad, file_type=FileType.PDF, sha256="0", size_bytes=1,
                       page_count=3, pages=[PageText(page_index=i, text=f"sayfa {i}") for i in range(3)])
    d.segments = [DocumentSegment(document_id=d.id, source_file=ad, page_start=i, page_end=i, doc_type="Rapor",
                                  title="Rapor") for i in range(3)]
    return d


class _Anahtar:
    """_score_pair sahtesi: parça sayfasına (page_start) göre puan."""


def _parca_skorla(monkeypatch, tablo):
    def sahte(a, c, *args, **kw):
        s = mt._Score()
        v, ev = tablo.get((a.number, c.seg.page_start), (0.0, []))
        s.value, s.evidence, s.rationale = v, _kanit(*ev), "sahte"
        return s
    monkeypatch.setattr(mt, "_score_pair", sahte)


@pytest.mark.parametrize("sert_rakip,birlesir", [(True, False), (False, True)])
def test_komsu_birlestirme_baska_ekin_sert_kanitini_ezmez(monkeypatch, sert_rakip, birlesir):
    """Komşu parçada başka ekin tarih/tutar kanıtı varken gömme sırası (+12) onu sert kanıtsız eke birleştirmesin."""
    d = _uc_parcali()
    ek1, ek2 = _ek(1, "Rapor"), _ek(2, "Tutanak")
    rakip = [("tarih", 25.0)] if sert_rakip else [("belge_türü", 10.0)]
    _parca_skorla(monkeypatch, {
        (1, 0): (85.0, [("belge_türü", 35.0), ("başlık_sözcükleri", 15.0), ("atıf_paragrafı", 30.0)]),
        (1, 1): (46.0, [("başlık_sözcükleri", 12.0), ("anlamsal_en_yakın", 12.0)]),   # gömme sırası ile önde
        (2, 1): (40.0, rakip),
    })
    rep = mt.match_annexes(mk_analysis(ek1, ek2), [d], use_llm=False)
    ek1_sayfalar = {p for m in rep.matches if m.annex_number == 1 for p in range(
        *(lambda s: (s.page_start, s.page_end + 1))(next(x for x in d.segments if x.id == m.segment_id)))}
    assert (1 in ek1_sayfalar) is birlesir, (ek1_sayfalar, [(m.annex_number, m.confidence) for m in rep.matches])


# --------------------------------------------------------------------------- 6. iki ek aynı belgeyi seçerse belirsiz
@pytest.mark.parametrize("ek7_guveni,atanir", [(70.0, False), (40.0, True)])
def test_iki_ek_ayni_belgeyi_secerse_somut_kanitsiz_atanmaz(monkeypatch, ek7_guveni, atanir):
    """Küçük model aynı kanıtsız belgeyi iki ek için de seçip yüksek güvenle yanlış eke atayabiliyordu. Somut kural kanıtı yokken iki ek de aynı belgeyi seçiyorsa belge açıkta kalır."""
    ek4, ek7 = _ek(4, "Ek-4"), _ek(7, "Ek-7")
    d = mk_doc("x.eml", "", "yazışma metni", "")
    _skorla(monkeypatch, {(4, "x.eml"): (22.9, [("atıf_paragrafı", 4.5)]),
                          (7, "x.eml"): (12.0, [("atıf_paragrafı", 2.0)])})

    def gen(prompt, **kw):
        if "ADAYLAR:" in prompt:
            return {"choice": 0, "confidence": ek7_guveni if "EK-7:" in prompt else 92.0}
        return {"match": False, "confidence": 50.0}

    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
    monkeypatch.setattr(ollama_client, "generate_json", gen)
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("gömme yok")))
    rep = mt.match_annexes(mk_analysis(ek4, ek7), [d], use_llm=True)
    assert bool(rep.matches) is atanir, [(m.annex_number, m.confidence, m.rationale) for m in rep.matches]
    if atanir:
        assert rep.matches[0].annex_number == 4


def test_iki_ek_ayni_belgeyi_secse_de_somut_kanitli_secim_atanir(monkeypatch):
    """Tutar/tarih gibi somut kural kanıtı olan seçim, başka ek de aynı belgeyi adlandırsa bile korunur."""
    ek4, ek7 = _ek(4, "Ek-4"), _ek(7, "Ek-7")
    d = mk_doc("x.eml", "", "yazışma metni", "")
    _skorla(monkeypatch, {(4, "x.eml"): (22.9, [("tutar", 24.0)]),
                          (7, "x.eml"): (12.0, [("atıf_paragrafı", 2.0)])})
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
    monkeypatch.setattr(ollama_client, "generate_json",
                        lambda prompt, **kw: {"choice": 0, "confidence": 85.0} if "ADAYLAR:" in prompt
                        else {"match": False, "confidence": 50.0})
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("gömme yok")))
    rep = mt.match_annexes(mk_analysis(ek4, ek7), [d], use_llm=True)
    assert [m.annex_number for m in rep.matches] == [4], [(m.annex_number, m.rationale) for m in rep.matches]


@pytest.mark.parametrize("guven,atanir", [(85.0, False), (92.0, True)])
def test_somut_kanitsiz_tek_secim_icin_yuksek_guven_gerekir(monkeypatch, guven, atanir):
    """Hiç somut kanıtı olmayan (yalnız tek paragraf eşleşmesi) aday için model %90'dan düşük güvenle seçerse atanmaz."""
    ek4 = _ek(4, "Ek-4")
    d = mk_doc("x.eml", "", "yazışma metni", "")
    _skorla(monkeypatch, {(4, "x.eml"): (22.9, [("atıf_paragrafı", 4.5)])})
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
    monkeypatch.setattr(ollama_client, "generate_json",
                        lambda prompt, **kw: {"choice": 0, "confidence": guven} if "ADAYLAR:" in prompt
                        else {"match": False, "confidence": 50.0})
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("gömme yok")))
    rep = mt.match_annexes(mk_analysis(ek4), [d], use_llm=True)
    assert bool(rep.matches) is atanir, [(m.annex_number, m.confidence, m.rationale) for m in rep.matches]


@pytest.mark.parametrize("ikinci_puan,atanir", [(22.0, False), (12.0, True)])
def test_esit_puanli_adaylar_arasinda_modelin_tek_basina_secimi_atanmaz(monkeypatch, ikinci_puan, atanir):
    """Aynı şablondaki belgelerin kural puanları birbirine çok yakınken (somut kanıt yok) model yazı-tura
    atar; seçim kabul edilmez. Fark açıksa (>3 puan) model seçimi atanır."""
    ek4 = _ek(4, "Ek-4")
    d1 = mk_doc("a.eml", "", "birinci", "")
    d2 = mk_doc("b.eml", "", "ikinci", "")
    _skorla(monkeypatch, {(4, "a.eml"): (22.9, [("belge_türü", 20.0), ("atıf_paragrafı", 2.9)]),
                          (4, "b.eml"): (ikinci_puan, [("belge_türü", 20.0)])})
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")
    monkeypatch.setattr(ollama_client, "generate_json",
                        lambda prompt, **kw: {"choice": 0, "confidence": 95.0} if "ADAYLAR:" in prompt
                        else {"match": False, "confidence": 50.0})
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("gömme yok")))
    rep = mt.match_annexes(mk_analysis(ek4), [d1, d2], use_llm=True)
    assert bool(rep.matches) is atanir, [(m.annex_number, m.confidence, m.rationale) for m in rep.matches]
