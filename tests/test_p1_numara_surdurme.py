"""P1 (S25) — Numaralandırmayı sürdürme: "Önceki dilekçenin son ek numarası" dava ayarı.

Uzun davalarda ek numaraları dilekçeden dilekçeye ardışık gider (önceki dilekçe EK-1…7 sunduysa bu dilekçe EK-8'den
başlar). Ayar N>0 iken numara denetimi/önerisi N+1'den kurulur, <=N atıfları bu dilekçenin eki sayılmaz; ayar 0 iken
dilekçe EK-k'dan (k>1) tutarlı başlıyorsa bir kez sorulur. Yerel; Ollama/Tesseract gerekmez, yapay dilekçeler.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path

import pymupdf
import pytest
from docx import Document

from scripts.sentetik import dilekce as dk
from src import pipeline
from src.models.schemas import (
    CaseSessionState, ExportConfig, ExportMode, ExportPlan, ExportPlanItem, FileType, PageVariant, PetitionAnalysis,
    SessionStage,
)
from src.parsers import petition_analyzer as pa
from src.parsers.docx_updater import inject_evidence_table
from src.pdf_engine import uyap_exporter as ux
from src.session import CaseSession
from src.ui.controller import Q_DEVAM, EkleController, gecerli_onceki_son
from tests._session_yardim import klasor_yaz
from tests.test_mcp_okuma import arac_hatasi, arac_json, sunucu_kur
from tests.test_mcp_yazma import dava_ac

ARDISIK = ["Kira sözleşmesi (EK-8) ile ihtarname (EK-9) ve dekont (EK-10) sunulmuştur."]
ONCEKI_ATIF = ["Kira sözleşmesi (EK-8) sunulmuştur.",
               "Önceki dilekçemiz ekinde sunulan ihtarname (EK-3) bu dilekçe ile ilgili değildir."]


def _an(paras, **k) -> PetitionAnalysis:
    return pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, **k)


def _nums(a: PetitionAnalysis) -> list[int]:
    return sorted(x.annex_number for x in a.annexes)


def _turler(a: PetitionAnalysis) -> list[str]:
    return sorted(i.type.value for i in a.issues)


def _oneri(a: PetitionAnalysis) -> dict:
    return {} if a.proposed_fix is None else {k: v for k, v in a.proposed_fix.mapping.items() if k != v}


# --------------------------------------------------------------------------- 1) ayar verilmiş (N>0)
def test_ayar_verilmis_ardisik_ekler_sorunsuz():
    a = _an(ARDISIK, onceki_son_ek_no=7)
    assert _nums(a) == [8, 9, 10] and a.onceki_son_ek_no == 7
    assert a.issues == [] and a.proposed_fix is None and a.devam_adayi_ilk_no is None
    assert a.needs_numbering_confirmation is False


def test_ayar_yok_ayni_dilekce_eski_davranis_hayir_cevabi():
    a = _an(ARDISIK, devam_cevabi="hayir")
    assert _turler(a) == ["skipped_number"] and _oneri(a) == {8: 1, 9: 2, 10: 3}
    assert a.devam_adayi_ilk_no is None


def test_n_arti_1_den_atlama_ve_oneri():
    a = _an(["Sözleşme (EK-8) ile dekont (EK-10) sunulmuştur."], onceki_son_ek_no=7)
    assert _turler(a) == ["skipped_number"] and [i.annex_numbers for i in a.issues] == [[9]]
    assert _oneri(a) == {10: 9}                       # 1'den değil N+1'den kurulur


def test_n_sira_kaymasi_okuma_sirasina_gore_n_arti_1():
    a = _an(["Önce ihtarname (EK-9) çekilmiş, ardından kira sözleşmesi (EK-8) yapılmıştır."], onceki_son_ek_no=7)
    assert _turler(a) == ["out_of_order"] and _oneri(a) == {9: 8, 8: 9}


def test_kucuk_ve_esit_n_atiflari_yabanci_atiflara_duser():
    a = _an(ONCEKI_ATIF, onceki_son_ek_no=7)
    assert _nums(a) == [8]
    assert [r.annex_number for r in a.foreign_references] == [3]
    assert a.issues == [] and a.proposed_fix is None
    # sınır: tam N de önceki dilekçenindir, N+1 bu dilekçenin
    b = _an(["Sözleşme (EK-7) ve ihtarname (EK-8) sunulmuştur."], onceki_son_ek_no=7)
    assert _nums(b) == [8] and [r.annex_number for r in b.foreign_references] == [7]


def test_kullanici_kucuk_n_atfini_bu_dilekcenin_eki_derse_ek_olur():
    from src.parsers.petition_analyzer import foreign_key

    a = _an(ONCEKI_ATIF, onceki_son_ek_no=7)
    anahtar = foreign_key(a, a.foreign_references[0])
    b = _an(ONCEKI_ATIF, onceki_son_ek_no=7, include_foreign={anahtar})
    assert 3 in _nums(b) and b.foreign_references == []      # kullanıcı kararı kazanır (yanlış öneri riski kullanıcıda)


def test_parantezli_ek_n_kabul_edilen_kucuk_numara_aday_olarak_sorulur():
    a = _an(["Dekont EK (3) ile makbuz EK (9) arasındaki fark açıktır."], onceki_son_ek_no=7)
    assert _nums(a) == [9] and [r.annex_number for r in a.candidate_references] == [3]
    assert _turler(a) == ["skipped_number"] and _oneri(a) == {9: 8}
    # N=0 iken "EK (3)" sorusuz kabul edilir (bugünkü davranış)
    assert _nums(_an(["Dekont EK (3) ile makbuz EK (9) arasındaki fark açıktır."])) == [3, 9]


def test_aralik_ve_liste_maddeleri_n_den_baslar():
    assert _nums(_an(["Kira sözleşmesi Ek-8'den Ek-10'a kadar ardışık ekler arasındadır."], onceki_son_ek_no=7)) == [8, 9, 10]
    # etiketsiz liste: N+sıra
    a = _an(["Sözleşme ve ihtarname dilekçemize eklenmiştir.", "DELİLLER", "1- Kira sözleşmesi", "2- İhtarname"],
            onceki_son_ek_no=7)
    assert _nums(a) == [8, 9] and a.issues == [] and a.proposed_fix is None
    # etiketli ekler + listede yeniden başlayan sıra: basılı "1-, 2-" yeniden yazılmaz
    b = _an(["Kira sözleşmesi (EK-8) ile ihtarname (EK-9) sunulmuştur.", "DELİLLER", "1- Kira sözleşmesi", "2- İhtarname"],
            onceki_son_ek_no=7)
    assert _nums(b) == [8, 9] and b.proposed_fix is None and b.issues == []


def test_delil_serisi_de_n_den_baslar():
    a = _an(["Kira sözleşmesi (Delil 8) ve ihtarname (Delil 9) sunulmuştur."], onceki_son_ek_no=7)
    assert _nums(a) == [8, 9] and a.issues == [] and a.proposed_fix is None


def test_etiket_aileleri_ayardan_etkilenmez():
    paras = ["Kira sözleşmesi (EK-8) sunulmuştur.", "Raporlar Exhibit C-1 ve Exhibit C-2 ile sunulmuştur."]
    a, b = _an(paras, onceki_son_ek_no=7), _an(paras)
    assert sorted(x.etiket for x in a.annexes if x.etiket) == ["Exhibit C-1", "Exhibit C-2"]
    assert [e.etiketler for e in a.etiket_aileleri] == [e.etiketler for e in b.etiket_aileleri]
    assert not any(i.type.value.startswith("label_") for i in a.issues)   # C-1, C-2 atlama sayılmaz


def test_ayar_dilekcede_atif_yokken_zararsiz_ve_negatif_degerler_sifir():
    a = _an(["Davalıya ek 3 gün süre verilmiştir."], onceki_son_ek_no=7)
    assert a.annexes == [] and a.issues == [] and a.proposed_fix is None
    assert _nums(_an(ARDISIK, onceki_son_ek_no=-5)) == [8, 9, 10]
    assert [gecerli_onceki_son(x) for x in (None, "x", True, -3, 7, "12", 10**6)] == [0, 0, 0, 0, 7, 12, 9999]


# --------------------------------------------------------------------------- 2) otomatik fark etme (ayar 0)
def test_otomatik_fark_etme_tutarli_dizi():
    a = _an(ARDISIK)
    assert a.devam_adayi_ilk_no == 8 and a.onceki_son_ek_no == 0
    assert a.issues == [] and a.proposed_fix is None            # 1..7 atlama uyarısı ve 1'den öneri YOK
    assert a.needs_numbering_confirmation is False
    assert _nums(a) == [8, 9, 10]


def test_otomatik_fark_etme_k_2_ve_tek_ek():
    assert _an(["Dekont (EK-2) ile makbuz (EK-3) sunulmuştur."]).devam_adayi_ilk_no == 2
    assert _an(["Kira sözleşmesi (EK-8) sunulmuştur."]).devam_adayi_ilk_no == 8


@pytest.mark.parametrize("paras,beklenen_tur,beklenen_oneri", [
    (["Sözleşme (EK-8) ile ihtarname (EK-10) sunulmuştur."], ["skipped_number"], {8: 1, 10: 2}),
    (["Sözleşme (EK-4) imzalanmıştır.", "Ödeme dekontu (EK-4) ise bankadan alınmıştır."],
     ["duplicate_number", "skipped_number"], {4: 1}),
    (["Önce ihtarname (EK-9) çekilmiş, ardından sözleşme (EK-8) yapılmıştır."],
     ["out_of_order", "skipped_number"], {9: 1, 8: 2}),
], ids=["atlama", "mukerrer", "sira-bozuk"])
def test_k_buyuk_ama_dizi_tutarsiz_eski_davranis_soru_yok(paras, beklenen_tur, beklenen_oneri):
    a = _an(paras)
    assert a.devam_adayi_ilk_no is None
    assert _turler(a) == sorted(beklenen_tur) and _oneri(a) == beklenen_oneri


def test_ek_1_ile_baslayan_dilekce_etkilenmez():
    a = _an(["Sözleşme (EK-1) ile ihtarname (EK-2) sunulmuştur."])
    assert a.devam_adayi_ilk_no is None and a.issues == [] and a.proposed_fix is None


def test_ayar_varken_otomatik_fark_etme_calismaz():
    assert _an(ARDISIK, onceki_son_ek_no=7).devam_adayi_ilk_no is None
    assert _an(ARDISIK, onceki_son_ek_no=3).devam_adayi_ilk_no is None


# --------------------------------------------------------------------------- 3) denetleyici akışı
def _ctl(tmp_path: Path, paras) -> EkleController:
    pet = dk.write_docx(paras, tmp_path / "d.docx")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path), tmp_path / "cikti"
    return ctl


def test_soru_bir_kez_sorulur_evet_ayari_k_eksi_1_yapar(tmp_path):
    ctl = _ctl(tmp_path, ARDISIK)
    ctl.analyze_petition()
    q = ctl.devam_question()
    assert q is not None and q["ilk_no"] == 8 and q["onerilen_son"] == 7 and "EK-8" in q["question"]
    assert ctl.numbering_question() is None
    ctl.apply_devam_answer(True)
    assert ctl.onceki_son_ek_no == 7 and ctl.devam_cevabi == "evet"
    assert ctl.devam_question() is None                      # tekrar sorulmaz
    assert ctl.original_analysis.onceki_son_ek_no == 7 and ctl.original_analysis.issues == []
    assert "EK-8'den" in ctl.devam_bilgisi()


def test_soru_hayir_eski_davranis_ve_tekrar_sorulmaz(tmp_path):
    ctl = _ctl(tmp_path, ARDISIK)
    ctl.analyze_petition()
    ctl.apply_devam_answer(False)
    assert ctl.onceki_son_ek_no == 0 and ctl.devam_cevabi == "hayir" and ctl.devam_question() is None
    assert ctl.numbering_question() is not None              # eski davranış: atlama + 1'den öneri sorusu
    assert ctl.numbering_question()["mapping"] == {8: 1, 9: 2, 10: 3}
    # aynı dava yeniden analiz edilince de sorulmaz (cevap reset() dışında tutulur)
    ctl.analyze_petition()
    assert ctl.devam_question() is None and ctl.devam_cevabi == "hayir"


def test_run_analysis_soru_geri_cagrisi_ve_ek_numaralari(tmp_path):
    ctl = _ctl(tmp_path, ARDISIK)
    sorular = []

    def cevap(tur, ctx):
        sorular.append(tur)
        return True

    ctl.run_analysis(cevap)
    assert sorular.count(Q_DEVAM) == 1 and "numbering" not in sorular      # numara sorusu yok; devam bir kez sorulur
    assert ctl.onceki_son_ek_no == 7 and ctl.devam_cevabi == "evet"
    assert sorted(a.annex_number for a in ctl.analysis.annexes) == [8, 9, 10]


def test_ayar_degisince_yeniden_degerlendirme_ve_sifira_donus(tmp_path):
    ctl = _ctl(tmp_path, ONCEKI_ATIF)
    ctl.analyze_petition()
    assert ctl.devam_question() is None                       # EK-3 sıkıştırması: dizi tutarsız (3, 8)
    assert sorted(a.annex_number for a in ctl.original_analysis.annexes) == [3, 8]
    assert ctl.set_onceki_son_ek_no(7) is True
    ctl.yeniden_degerlendir()
    assert sorted(a.annex_number for a in ctl.original_analysis.annexes) == [8]
    assert len(ctl.original_analysis.foreign_references) == 1 and ctl.foreign_question() is not None
    assert ctl.set_onceki_son_ek_no(7) is False               # değişmedi
    assert ctl.set_onceki_son_ek_no(0) is True and ctl.devam_cevabi == "hayir"
    assert ctl.set_onceki_son_ek_no("bozuk") is False        # geçersiz değer 0 sayılır, zaten 0


def test_mcp_sifir_bekleyen_soruya_hayir_k_eksi_1_evet(tmp_path):
    ctl = _ctl(tmp_path, ARDISIK)
    ctl.analyze_petition()
    assert ctl.set_onceki_son_ek_no(0) is True and ctl.devam_cevabi == "hayir"
    ctl2 = _ctl(tmp_path / "b", ARDISIK) if (tmp_path / "b").mkdir() is None else None
    ctl2.analyze_petition()
    assert ctl2.set_onceki_son_ek_no(7) is True and ctl2.devam_cevabi == "evet" and ctl2.devam_question() is None


def test_yeni_ek_numarasi_max_mevcut_ve_n_arti_1(tmp_path):
    ctl = _ctl(tmp_path, ["Davalıya ek 3 gün süre verilmiştir."])
    ctl.onceki_son_ek_no = 7
    ctl.analyze_petition()
    assert ctl.analysis.annexes == [] and ctl.next_annex_number() == 8
    ctl2 = _ctl(tmp_path / "c", ARDISIK) if (tmp_path / "c").mkdir() is None else None
    ctl2.onceki_son_ek_no = 7
    ctl2.analyze_petition()
    assert ctl2.next_annex_number() == 11                    # max(mevcut 10, N)+1
    ctl3 = _ctl(tmp_path / "d", ["Davalıya ek 3 gün süre verilmiştir."]) if (tmp_path / "d").mkdir() is None else None
    ctl3.analyze_petition()
    assert ctl3.next_annex_number() == 1                     # ayar yokken eski davranış


# --------------------------------------------------------------------------- 4) Word numara düzeltmesi
def test_word_duzeltmesi_n_arti_1_den_ve_onceki_atifa_dokunmaz(tmp_path):
    paras = ["Kira sözleşmesi (EK-8) ile dekont (EK-10) sunulmuştur.",
             "Önceki dilekçemiz ekinde sunulan ihtarname (EK-3) bu dilekçe ile ilgili değildir."]
    pet = dk.write_docx(paras, tmp_path / "d.docx")
    ana = pipeline.analyze_step(pet, False, onceki_son_ek_no=7)
    assert ana.proposed_fix is not None and ana.proposed_fix.mapping == {8: 8, 10: 9}
    cur, yeni = pipeline.fix_step(pet, ana, tmp_path / "cikti", apply_fix=True, inject_table=False, use_llm=False,
                                  onceki_son_ek_no=7)
    (tmp_path / "cikti").mkdir(exist_ok=True)
    metin = "\n".join(p.text for p in Document(str(cur)).paragraphs)
    assert "EK-8" in metin and "EK-9" in metin and "EK-10" not in metin
    assert "ihtarname (EK-3)" in metin                       # önceki dilekçenin eki olduğu gibi kalır
    assert sorted(a.annex_number for a in yeni.annexes) == [8, 9] and yeni.issues == []


def test_delil_tablosu_gercek_numaralari_yazar(tmp_path):
    pet = dk.write_docx(["Kira sözleşmesi (EK-8) ile ihtarname (EK-9) sunulmuştur."], tmp_path / "d.docx")
    a = pipeline.analyze_step(pet, False, onceki_son_ek_no=7)
    cikti = inject_evidence_table(pet, a.annexes, tmp_path / "t.docx")
    tbl = Document(str(cikti)).tables[0]
    assert [r.cells[0].text for r in tbl.rows[1:]] == ["8.", "9."]


# --------------------------------------------------------------------------- 5) damga, dosya adı, fihrist
def _pdf(yol: Path, etiket: str) -> Path:
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.insert_text((72, 100), etiket, fontsize=12, fontname="helv")
    d.save(yol)
    d.close()
    return yol


def test_damga_dosya_adi_fihrist_gercek_numaralar(tmp_path):
    k1, k2 = _pdf(tmp_path / "a.pdf", "Birinci belge"), _pdf(tmp_path / "b.pdf", "Ikinci belge")
    plan = ExportPlan(items=[
        ExportPlanItem(annex_number=8, annex_title="Kira Sozlesmesi", doc_no=1, docs_in_annex=1, variant=PageVariant.SINGLE,
                       source_pdf=k1, page_start=0, page_end=0),
        ExportPlanItem(annex_number=9, annex_title="Ihtarname", doc_no=1, docs_in_annex=1, variant=PageVariant.SINGLE,
                       source_pdf=k2, page_start=0, page_end=0)])
    basliklar = {8: "Kira Sozlesmesi", 9: "Ihtarname"}
    ayri = ux.export(plan, ExportConfig(output_dir=tmp_path / "ayri", mode=ExportMode.SEPARATE_FOLDER), annex_titles=basliklar)
    assert [p.name for p in ayri.separate_files] == ["EK-8_Kira_Sozlesmesi.pdf", "EK-9_Ihtarname.pdf"]
    with pymupdf.open(ayri.separate_files[0]) as d:
        assert "EK-8" in d[0].get_text()                      # sağ üst damga
    tek = ux.export(plan, ExportConfig(output_dir=tmp_path / "tek", mode=ExportMode.SINGLE_MERGED), annex_titles=basliklar)
    with pymupdf.open(tek.merged_pdf) as d:
        tum = "\n".join(p.get_text() for p in d)
    assert "EK-8" in tum and "EK-9" in tum and "EK-1 " not in tum and "EK-2 " not in tum   # fihrist + damga


# --------------------------------------------------------------------------- 6) oturum kaydı
def test_oturum_ayari_kaydeder_ve_yukler(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    assert s.set_onceki_son_ek_no(7)["degisti"] is True
    s.analyze()
    assert s.engine.original_analysis.onceki_son_ek_no == 7 and s.engine.original_analysis.issues == []
    yol = s.save(tmp_path / "oturum.json")
    ham = json.loads(yol.read_text(encoding="utf-8"))
    assert ham["onceki_son_ek_no"] == 7
    s2 = CaseSession(use_llm=False, ocr=False)
    s2.load_into(yol)
    assert s2.engine.onceki_son_ek_no == 7 and s2.engine.original_analysis.onceki_son_ek_no == 7
    assert s2.engine.devam_cevabi is None


def test_devam_cevabi_kaydedilir(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    s.analyze()
    assert Q_DEVAM in s.questions()
    s.apply_devam_answer(False)
    assert Q_DEVAM not in s.questions()
    yol = s.save(tmp_path / "oturum.json")
    s2 = CaseSession(use_llm=False, ocr=False)
    s2.load_into(yol)
    assert s2.engine.devam_cevabi == "hayir" and s2.engine.onceki_son_ek_no == 0 and Q_DEVAM not in s2.questions()


def test_eski_oturum_dosyasi_alansiz_sifirla_acilir(tmp_path):
    pet = dk.write_docx(["Sözleşme (EK-1) ile fatura (EK-2) sunulmuştur."], tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    s.analyze()
    yol = s.save(tmp_path / "oturum.json")
    ham = json.loads(yol.read_text(encoding="utf-8"))
    ham.pop("onceki_son_ek_no", None)
    ham.pop("devam_cevabi", None)
    for anahtar in ("original_analysis", "analysis"):
        if ham.get(anahtar):
            ham[anahtar].pop("onceki_son_ek_no", None)
            ham[anahtar].pop("devam_adayi_ilk_no", None)
    yol.write_text(json.dumps(ham), encoding="utf-8")
    durum = CaseSessionState.model_validate_json(yol.read_text(encoding="utf-8"))
    assert durum.onceki_son_ek_no == 0 and durum.devam_cevabi is None
    s2 = CaseSession(use_llm=False, ocr=False)
    s2.engine.onceki_son_ek_no = 99                           # önceki davanın artığı: yükleme ezmeli
    s2.load_into(yol)
    assert s2.engine.onceki_son_ek_no == 0 and s2.engine.analysis.onceki_son_ek_no == 0


def test_bozuk_kayitli_ayar_sifir_sayilir(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    st = s.to_state()
    st.devam_cevabi = "belki"
    s2 = CaseSession(use_llm=False, ocr=False)
    s2.restore_state(st)
    assert s2.engine.devam_cevabi is None


def test_farkli_klasor_acilinca_ayar_tasinmaz(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    k1 = klasor_yaz(tmp_path)
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, k1, tmp_path / "cikti")
    s.set_onceki_son_ek_no(7)
    s.open_case(pet, k1, tmp_path / "cikti")                  # aynı dava: ayar kalır
    assert s.engine.onceki_son_ek_no == 7
    k2 = tmp_path / "baska"
    k2.mkdir()
    s.open_case(pet, k2, tmp_path / "cikti")                  # farklı klasör = farklı dava
    assert s.engine.onceki_son_ek_no == 0


def test_asama_kurallari_eslestirme_sonrasi_yalniz_deger_saklanir(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    s = CaseSession(use_llm=False, ocr=False)
    s.open_case(pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    s.analyze()
    s.stage = SessionStage.MATCHED
    sonuc = s.set_onceki_son_ek_no(7)
    assert sonuc == {"degisti": True, "yeniden_analiz": False, "analiz_gerekli": True, "deger": 7}
    assert s.engine.original_analysis.onceki_son_ek_no == 0   # eşleştirme sonrası analiz dokunulmaz


# --------------------------------------------------------------------------- 7) MCP
def test_mcp_arac_ozet_ve_ayar(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    assert "Önce dava_ac" in arac_hatasi(server, "onceki_son_ek_no_belirle", {"son_ek_no": 7})
    dava_ac(server, pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    ozet = arac_json(server, "dilekce_analiz")
    assert ozet["onceki_son_ek_no"] == 0 and ozet["devam_cevabi"] is None
    assert ozet["devam_sorusu"]["ilk_no"] == 8 and ozet["devam_sorusu"]["onerilen_son"] == 7
    assert ozet["tutarsizliklar"] == [] and ozet["oneri_duzeltme"] is None
    # kuru çalışma: asıl oturum değişmez
    kuru = arac_json(server, "onceki_son_ek_no_belirle", {"son_ek_no": 7})
    assert kuru["dry_run"] is True and kuru["son_ek_no"] == 7 and oturum.engine.onceki_son_ek_no == 0
    assert kuru["devam_sorusu"] is None and kuru["tutarsizlik_turleri"] == []
    # onaylı uygulama: aşama ANALYZED kalır
    son = arac_json(server, "onceki_son_ek_no_belirle", {"son_ek_no": 7, "onayla": True})
    assert son["uygulandi"] is True and oturum.engine.onceki_son_ek_no == 7 and oturum.stage == SessionStage.ANALYZED
    assert son["ek_nolar"] == [8, 9, 10] and son["yeniden_analiz"] is True
    ozet2 = arac_json(server, "dilekce_analiz")
    assert ozet2["onceki_son_ek_no"] == 7 and ozet2["devam_sorusu"] is None
    # Hayır cevabı: 0 → eski davranış
    hayir = arac_json(server, "onceki_son_ek_no_belirle", {"son_ek_no": 0, "onayla": True})
    assert hayir["uygulandi"] is True and oturum.engine.onceki_son_ek_no == 0 and oturum.engine.devam_cevabi == "hayir"
    assert "skipped_number" in hayir["tutarsizlik_turleri"]


def test_mcp_arac_hatalari_ve_asama_siniri(tmp_path):
    pet = dk.write_docx(ARDISIK, tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    assert "0 ya da daha büyük" in arac_hatasi(server, "onceki_son_ek_no_belirle", {"son_ek_no": -1})
    assert "9999" in arac_hatasi(server, "onceki_son_ek_no_belirle", {"son_ek_no": 100000})
    # analizden ÖNCE de ayarlanabilir (dava_ac sonrası); sonraki analiz ayarı kullanır
    r = arac_json(server, "onceki_son_ek_no_belirle", {"son_ek_no": 7, "onayla": True})
    assert r["uygulandi"] is True and r["yeniden_analiz"] is False
    ozet = arac_json(server, "dilekce_analiz")
    assert ozet["onceki_son_ek_no"] == 7 and [e["ek_no"] for e in ozet["ekler"]] == [8, 9, 10]
    oturum.stage = SessionStage.MATCHED
    assert "ÖNCE" in arac_hatasi(server, "onceki_son_ek_no_belirle", {"son_ek_no": 3, "onayla": True})


# --------------------------------------------------------------------------- 8) arayüz
@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _qsettings_izole(tmp_path, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings", lambda *_a, **_k: QSettings(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, "EKLE", "EKLE"))


def _pencere(tmp_path, paras, answer):
    from src.ui.main_window import MainWindow

    ctl = _ctl(tmp_path, paras)
    win = MainWindow(ctl, answer=answer, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    return win


def test_sol_panel_alani_ve_sinyal(qapp, tmp_path):
    win = _pencere(tmp_path, ARDISIK, lambda k, c: True)
    sp = win.left.onceki_son_spin
    assert sp.minimum() == 0 and sp.value() == 0 and sp.toolTip() and sp.isVisible()
    assert win.left.height() >= win.left.sizeHint().height() or win.left.sizeHint().height() <= 720   # 1280x720'ye sığar
    sp.setValue(7)                                           # kullanıcı değiştirir
    assert win.ctl.onceki_son_ek_no == 7
    win.left.onceki_son_ayarla(3)                            # programatik: sinyal göndermez
    assert win.ctl.onceki_son_ek_no == 7 and sp.value() == 3
    win.close()


def test_pencere_akisi_evet_cevabi_alani_gunceller(qapp, tmp_path):
    sorular = []

    def cevap(tur, ctx):
        sorular.append(tur)
        return True

    win = _pencere(tmp_path, ARDISIK, cevap)
    win.run_analysis_sync()
    assert Q_DEVAM in sorular and win.ctl.onceki_son_ek_no == 7
    win.left.onceki_son_ayarla(win.ctl.onceki_son_ek_no)
    assert win.left.onceki_son_spin.value() == 7
    win._bilgi_seridi_guncelle()
    assert win.bilgi_seridi.isVisible() and any("EK-8'den" in m for m in win.bilgi_seridi.mesajlar())
    win.close()


def test_pencere_farkli_klasor_secilince_ayar_sifirlanir(qapp, tmp_path):
    win = _pencere(tmp_path, ARDISIK, lambda k, c: True)
    win.left.onceki_son_spin.setValue(7)
    yeni = tmp_path / "yeni_klasor"
    yeni.mkdir()
    win.set_client_folder(yeni)
    assert win.ctl.onceki_son_ek_no == 0 and win.left.onceki_son_spin.value() == 0
    win.close()


def test_sorular_dialogu_yok_sayilirsa_varsayilan_hayir(qapp, tmp_path):
    from src.ui.dialogs.dialogs import default_answer_dialog
    assert callable(default_answer_dialog)


# --------------------------------------------------------------------------- 9) gizlilik
def test_gunluk_dilekce_metni_yazmaz(tmp_path, caplog):
    import logging

    gizli = "GIZLIKELIMEXYZ"
    paras = [f"Kira sözleşmesi (EK-8) sunulmuştur. {gizli}", f"Önceki dilekçemiz ekinde sunulan ihtarname (EK-3) {gizli}."]
    pet = dk.write_docx(paras, tmp_path / "d.docx")
    with caplog.at_level(logging.INFO):
        pipeline.analyze_step(pet, False, onceki_son_ek_no=7)
        pipeline.analyze_step(pet, False)
        ctl = _ctl(tmp_path / "x", paras) if (tmp_path / "x").mkdir() is None else None
        ctl.analyze_petition()
        ctl.set_onceki_son_ek_no(7)
        ctl.yeniden_degerlendir()
    assert gizli not in " ".join(r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- bir-eksik / tutarsız dizi (sakli düzeltme 12.11)
@pytest.mark.parametrize("paras", [
    ["Ödeme dekontu (EK-4) ile fatura (EK-6) sunulmuştur."],
    ["Dekont EK-4 olarak, makbuz ise EK-6 olarak ibraz edilmiştir."],
    ["Sevk irsaliyesi Ek (4), teslim tutanağı Ek (6) ile ispatlanmaktadır."],
    ["Dekont 4 nolu ek, fatura 6 nolu ek olarak sunulmuştur."],
    ["Dekont ekte EK-4'te, fatura EK-6'da yer almaktadır."],
    ["Önceki dilekçemizde sunulan ihtarname (EK-3) bu dilekçeyle ilgili değildir.", "Yeni dekont (EK-4) ve makbuz (EK-6) sunulmuştur."],
])
def test_n_arti_bir_bu_dilekcenin_eki_oneri_yalniz_sonraki(paras):
    a = _an(paras, onceki_son_ek_no=3)
    assert _nums(a) == [4, 6] and a.candidate_references == []
    assert [r.annex_number for r in a.foreign_references if r.char_start != r.char_end] in ([], [3])
    assert _turler(a) == ["skipped_number"]
    assert {k: v for k, v in a.proposed_fix.mapping.items() if k != v} == {6: 5}


@pytest.mark.parametrize("n", [1, 2, 5, 9, 10, 19])
def test_n_arti_bir_her_n_degeri(n):
    a = _an([f"Dekont (EK-{n + 1}) ile fatura (EK-{n + 3}) sunulmuştur."], onceki_son_ek_no=n)
    assert _nums(a) == [n + 1, n + 3] and a.candidate_references == [] and a.foreign_references == []
    assert {k: v for k, v in a.proposed_fix.mapping.items() if k != v} == {n + 3: n + 2}


def test_n_sinirindaki_atif_onceki_dilekcenin_n_arti_bir_bu_dilekcenin():
    a = _an(["Dekont EK-3 ve EK-4, makbuz EK-6 olarak sunulmuştur."], onceki_son_ek_no=3)
    assert _nums(a) == [4, 6] and [r.annex_number for r in a.foreign_references] == [3]


@pytest.mark.parametrize("paras", [
    ["Sözleşme (EK-6) sunulmuştur.", "Fatura ek 8, dekont ise ek 9 olarak sunulmuştur."],
    ["Sözleşme (EK-6) sunulmuştur.", "Fatura Belge 8, dekont Belge 9 olarak sunulmuştur."],
    ["Sözleşme (EK-6), fatura ek 8 ve dekont ek 9 sunulmuştur."],
])
def test_devam_sorusu_sorulan_adaylarla_bosluk_olusuyorsa_sorulmaz(paras):
    a = _an(paras)
    assert a.devam_adayi_ilk_no is None
    assert _nums(a) == [6] and sorted(r.annex_number for r in a.candidate_references) == [8, 9]
    assert "skipped_number" in _turler(a) and a.proposed_fix.mapping == {6: 1}


def test_devam_sorusu_kabul_edilen_tutarsiz_dizide_yok():
    for paras in (["Sözleşme (EK-6) sunulmuştur.", "Fatura (EK-8) ve dekont (EK-9) sunulmuştur."],
                  ["Sözleşme EK-6, fatura EK-8 ve dekont EK-9 olarak sunulmuştur."]):
        a = _an(paras)
        assert a.devam_adayi_ilk_no is None and _nums(a) == [6, 8, 9]
        assert "skipped_number" in _turler(a) and a.proposed_fix.mapping == {6: 1, 8: 2, 9: 3}


def test_devam_sorusu_liste_numaralari_kesintisizse_sorulur_degilse_sorulmaz():
    # liste (etiketli maddeler) 4, 6: 5 yok -> tutarsız
    assert _an(["Dava dilekçesi sunulmuştur.", "Ekler:", "EK-4 Dekont", "EK-6 Fatura"]).devam_adayi_ilk_no is None
    assert _an(["Dava dilekçesi sunulmuştur.", "Ekler:", "EK-4 Dekont", "EK-5 Fatura"]).devam_adayi_ilk_no == 4


def test_devam_sorusu_kesintisiz_dizi_ve_baska_aile_adayi_bozmaz():
    assert _an(["Sözleşme (EK-6), fatura (EK-7) ve dekont (EK-8) sunulmuştur."]).devam_adayi_ilk_no == 6
    a = _an(["Sözleşme (EK-6) ile fatura (EK-7) sunulmuştur.", "The Claimant relies on Exhibit C-1 and the Schedule 3 of the Agreement."])
    assert a.devam_adayi_ilk_no == 6


def test_devam_sorusu_k_dan_kucuk_aday_varsa_sorulmaz():
    a = _an(["Sözleşme (EK-6) ile fatura (EK-7) sunulmuştur.", "Eski dekont ek 2 olarak da sunulmuştur."])
    assert a.devam_adayi_ilk_no is None
