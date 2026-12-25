"""Bilgi şeridi (ana pencere) + "Delil N" ile "Ek N" aynı dilekçede: bir kez sor (iki ayrı dizi / tek dizi).

Yerel; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`). Gerçek müvekkil verisi yok (yapay dilekçeler).
"""

from __future__ import annotations

import json
import logging
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path

import pytest
from docx import Document

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from scripts.sentetik import dilekce as dk
from src.models.schemas import (
    DELIL_EK_CEVAPLARI, CaseSessionState, ConsistencyIssue, ConsistencyIssueType as T, ExternalDecision,
    ExternalDecisionKind, FileType, PetitionAnalysis, SessionStage,
)
from src.parsers import petition_analyzer as pa
from src.session import CaseSession
from src.ui.controller import (
    Q_CANDIDATE, Q_DELIL_EK, Q_FOREIGN, EkleController, delil_ek_soru_metni, numara_ozeti,
)
from src.ui.dialogs.dialogs import DelilEkDialog, NumberingDialog, default_answer_dialog
from src.ui.main_window import MainWindow
from src.ui.widgets.bilgi_seridi import BilgiSeridi, sade_mesajlar
from tests._session_yardim import klasor_yaz
from tests.test_mcp_okuma import arac_json, sunucu_kur
from tests.test_mcp_yazma import dava_ac

GIZLI = "GIZLIKELIMEXYZ"

# Delil 1-3 ve Ek-1-3 birlikte (iki ayrı numara dizisi)
KARISIK = [
    "17. ASLİYE TİCARET MAHKEMESİ'NE",
    "KONU : Beyanlarımızın sunumudur.",
    "AÇIKLAMALAR",
    f"Olay tanık beyanı (Delil 1) ve bilirkişi raporu (Delil 2) ile sabittir. {GIZLI}",
    "Taraflar arasındaki kira sözleşmesi EK-1 ile sunulmuştur.",
    "Ödemeye ilişkin banka dekontu EK-2 ile sunulmuştur.",
    "Teslimi gösteren irsaliye EK-3 ile sunulmuştur.",
    "Ayrıca keşif tutanağı (Delil 3) ile ispatlanmıştır.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
]


def _an(paras, **k) -> PetitionAnalysis:
    return pa.analyze_paragraphs(paras, Path("x.docx"), FileType.DOCX, use_llm=False, **k)


def _nums(a: PetitionAnalysis) -> list[int]:
    return sorted(x.annex_number for x in a.annexes)


def _ctl(tmp_path: Path, paras=KARISIK, cevap=None) -> EkleController:
    pet = dk.write_docx(paras, tmp_path / "d.docx")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path), tmp_path / "cikti"
    ctl.analyze_petition()
    if cevap:
        ctl.apply_delil_ek_answer(cevap)
    return ctl


# --------------------------------------------------------------------------- analiz: üç durum
def test_karisik_kullanim_isaretlenir_ve_numaralar_toplanir():
    a = _an(KARISIK)
    assert a.delil_ek_birlikte is True and a.delil_numaralari == [1, 2, 3]
    assert _nums(a) == [1, 2, 3]                       # cevap yok: Delil ek sayılmaz (K6 davranışı)
    assert sorted(r.annex_number for r in a.candidate_references) == [1, 2, 3]
    assert all(r.raw_text.startswith("Delil") for r in a.candidate_references)


def test_tek_ailede_isaret_yok():
    assert _an(["Fatura (Ek-1) ve dekont (Ek-2) sunulmuştur."]).delil_ek_birlikte is False
    assert _an(["Fatura (Delil 1) ve dekont (Delil 2) sunulmuştur."]).delil_ek_birlikte is False


def test_ayri_dizi_delil_ek_listesine_girmez_ve_aday_sorulmaz():
    a = _an(KARISIK, delil_modu="ayri")
    assert _nums(a) == [1, 2, 3]
    assert all("EK" in r.raw_text.upper() for x in a.annexes for r in x.references)   # yalnız Ek etiketleri
    assert a.candidate_references == []                  # kullanıcı "ayrı dizi" dedi: Delil tekrar sorulmaz
    assert a.delil_ek_birlikte is True
    assert a.issues == [] and a.proposed_fix is None     # Delil 1-3 düzgün: uyarı yok


def test_ayri_dizi_delil_tekrar_atlama_sira_uyarilari_delil_n_der_ve_numara_duzeltmez():
    paras = ["Tanık (Delil 3) ve rapor (Delil 1) ile; keşif (Delil 5) ile sabittir.",
             "Sözleşme EK-1 ve dekont EK-2 sunulmuştur."]
    a = _an(paras, delil_modu="ayri")
    tur = {i.type: i for i in a.issues}
    assert set(tur) == {T.DELIL_SKIPPED_NUMBER, T.DELIL_OUT_OF_ORDER}
    assert tur[T.DELIL_SKIPPED_NUMBER].annex_numbers == [2, 4]
    assert "Delil 2" in tur[T.DELIL_SKIPPED_NUMBER].message and "Delil 4" in tur[T.DELIL_SKIPPED_NUMBER].message
    assert "Delil 3 → Delil 1 → Delil 5" in tur[T.DELIL_OUT_OF_ORDER].message
    for i in a.issues:
        assert "EK-" not in i.message and "Ek " not in i.message
    # numara düzeltmesi Delil dizisinde YAPILMAZ: ek dizisi düzgün olduğundan öneri yok ve soru tetiklenmez
    assert a.proposed_fix is None and not a.needs_numbering_confirmation
    assert [i.type for i in a.info_notes] == [i.type for i in a.issues]


def test_ayri_dizi_mukerrer_delil_numarasi_uyarisi():
    paras = ["Kira sözleşmesi (Delil 1) ve ihtarname (Delil 1) ile sabittir.", "Fatura EK-1 sunulmuştur."]
    a = _an(paras, delil_modu="ayri")
    assert T.DELIL_DUPLICATE_NUMBER in {i.type for i in a.issues}
    i = next(i for i in a.issues if i.type == T.DELIL_DUPLICATE_NUMBER)
    assert i.annex_numbers == [1] and "Delil 1" in i.message and "EK-" not in i.message
    assert "ihtarname" not in i.message and "sözleşme" not in i.message.lower()   # dilekçe metni mesaja girmez


def test_ayri_dizide_ek_dizisi_kendi_sorunlari_ek_n_der():
    paras = ["Tanık (Delil 1) ve rapor (Delil 2).", "Sözleşme EK-2 ile; fatura EK-1 ile sunulmuştur."]
    a = _an(paras, delil_modu="ayri")
    assert [i.type for i in a.issues] == [T.OUT_OF_ORDER] and "EK-2" in a.issues[0].message
    assert a.needs_numbering_confirmation and a.proposed_fix is not None
    assert {k for k in a.proposed_fix.mapping} == {1, 2}          # yalnız Ek numaraları; Delil dokunulmaz


def test_tek_dizi_delil_n_ek_n_tek_listede_birlesir():
    a = _an(KARISIK, delil_modu="tek")
    assert a.candidate_references == []
    # Delil N = Ek N: aynı numaralar tek listede; farklı belgelere verilenler için mevcut mükerrer denetimi uyarır
    assert sorted(set(_nums(a))) == [1, 2, 3] and len(_nums(a)) > 3
    assert T.DUPLICATE_NUMBER in {i.type for i in a.issues}
    assert a.needs_numbering_confirmation
    # numara düzeltmesi tek listeye uygulanır: Delil etiketleri de eşlemede
    assert a.proposed_fix is not None and any("Delil" in r.raw_text for r in a.proposed_fix.affected_references)


def test_tek_dizi_ardisik_numaralar_sorunsuz_siralanir():
    paras = ["Tanık (Delil 1) ve rapor (Delil 2) ile sabittir.", "Sözleşme EK-3 ve dekont EK-4 sunulmuştur."]
    a = _an(paras, delil_modu="tek")
    assert _nums(a) == [1, 2, 3, 4] and a.issues == []


def test_yalniz_delil_dilekcesinde_mesajlar_delil_n_der():
    a = _an(["Fatura (Delil 2) ile; sözleşme (Delil 1) ile sabittir."])
    assert [i.type for i in a.issues] == [T.OUT_OF_ORDER]
    assert "Delil 2 → Delil 1" in a.issues[0].message and "EK-" not in a.issues[0].message
    assert a.etiket_oneki == "Delil " and a.consistency_report.etiket == "Delil "
    b = _an(["Fatura (Belge-2) ile; sözleşme (Belge-4) ile sabittir."])
    assert "Belge 1, Belge 3" in b.issues[0].message and b.consistency_report.missing_annexes == ["Belge 1", "Belge 3"]
    c = _an(["Fatura (Ek-2) ile; sözleşme (Ek-1) ile sabittir."])
    assert "EK-2 → EK-1" in c.issues[0].message and c.etiket_oneki == "EK-"
    assert c.consistency_report.missing_annexes == []


def test_numaralandirma_penceresi_delil_etiketini_kullanir(qapp):
    a = _an(["Fatura (Delil 2) ile; sözleşme (Delil 1) ile sabittir."])
    ctx = {"report": a.consistency_report, "issues": a.issues, "mapping": dict(a.proposed_fix.mapping),
           "can_apply": True, "etiket": a.etiket_oneki}
    from PyQt6.QtWidgets import QTableWidget

    dlg = NumberingDialog(ctx)
    tablo = dlg.findChild(QTableWidget)
    assert tablo.item(0, 0).text().startswith("Delil ") and tablo.item(0, 2).text().startswith("Delil ")


# --------------------------------------------------------------------------- bilgi / numaralandırma türleri
def test_bilgi_notlari_numaralandirma_turlerini_icermez():
    sorunlar = [ConsistencyIssue(type=t, annex_numbers=[1], message=f"m-{t.value}") for t in T]
    a = PetitionAnalysis(source_path=Path("x.docx"), file_type=FileType.DOCX, full_text="", issues=sorunlar)
    bilgi = {i.type for i in a.info_notes}
    assert not bilgi & {T.DUPLICATE_NUMBER, T.SKIPPED_NUMBER, T.OUT_OF_ORDER}
    assert {T.UNREAD_REGION, T.SAME_DOCUMENT_TWO_NUMBERS, T.MISSING_IN_TEXT, T.MISSING_IN_LIST, T.TABLE_TEXT_MISMATCH,
            T.DELIL_DUPLICATE_NUMBER, T.DELIL_SKIPPED_NUMBER, T.DELIL_OUT_OF_ORDER,
            T.LABEL_DUPLICATE_NUMBER, T.LABEL_SKIPPED_NUMBER, T.LABEL_OUT_OF_ORDER} == bilgi   # P4: yabancı etiket aileleri
    assert a.needs_numbering_confirmation        # numaralandırma türleri hâlâ soruyu tetikler


def test_delil_uyarilari_tek_basina_numaralandirma_sorusunu_tetiklemez(tmp_path):
    ctl = _ctl(tmp_path, ["Tanık (Delil 1) ve rapor (Delil 4).", "Sözleşme EK-1 ve dekont EK-2 sunulmuştur."], "ayri")
    assert ctl.original_analysis.info_notes and ctl.numbering_question() is None


# --------------------------------------------------------------------------- soru metni ve denetleyici
def test_numara_ozeti_ve_soru_metni():
    assert numara_ozeti([1, 2, 3, 5]) == "1–3, 5" and numara_ozeti([2, 4]) == "2, 4" and numara_ozeti([1, 2]) == "1, 2"
    m = delil_ek_soru_metni([1, 2, 3], [1, 2, 3, 4, 5])
    assert "Delil 1–3, Ek-1–5" in m and "iki ayrı" in m and "tek dizi" in m and "aynı dizinin devamı" in m


def test_soru_uretimi_bir_kez_ve_cevapsiz_davranis_korunur(tmp_path):
    ctl = _ctl(tmp_path)
    q = ctl.delil_ek_question()
    assert q is not None and q["delil_numaralari"] == [1, 2, 3] and q["ek_numaralari"] == [1, 2, 3]
    assert "Delil 1–3, Ek-1–3" in q["question"]
    assert [s["deger"] for s in q["secenekler"]] == ["ayri", "tek"]
    assert GIZLI not in json.dumps(q, ensure_ascii=False)        # yalnız numaralar, dilekçe metni yok
    for bos in (None, False, True, "belki", ""):
        ctl.apply_delil_ek_answer(bos)
    assert ctl.delil_modu is None and ctl.delil_ek_question() is not None   # cevap yok: aday olarak sorulmaya devam
    assert ctl.candidate_question() is not None and len(ctl.candidate_question()["items"]) == 3
    assert _ctl(tmp_path, ["Fatura (Ek-1) sunulmuştur."]).delil_ek_question() is None


@pytest.mark.parametrize("cevap", DELIL_EK_CEVAPLARI)
def test_cevap_yeniden_analizde_korunur_ve_bir_daha_sorulmaz(tmp_path, cevap):
    ctl = _ctl(tmp_path, cevap=cevap)
    assert ctl.delil_modu == cevap and ctl.delil_ek_question() is None
    assert ctl.candidate_question() is None                       # Delil artık aday olarak sorulmaz
    ctl.apply_foreign_answer({(0, 0)})                            # başka bir cevap → yeniden analiz
    ctl.original_analysis = ctl._yeniden_analiz(set(ctl.include_foreign))
    assert ctl.delil_modu == cevap and ctl.original_analysis.delil_ek_birlikte
    if cevap == "ayri":
        assert _nums(ctl.original_analysis) == [1, 2, 3] and ctl.original_analysis.candidate_references == []
    else:
        assert len(ctl.original_analysis.annexes) == 5   # Delil 1 = EK-1 tek listede birleşir


def test_run_analysis_akisi_soruyu_foreign_ile_aday_arasinda_sorar(tmp_path):
    pet = dk.write_docx(KARISIK, tmp_path / "d.docx")
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path), tmp_path / "cikti"
    sorulan: list[str] = []

    def cevap(kind, ctx):
        sorulan.append(kind)
        return "ayri" if kind == Q_DELIL_EK else False

    ctl.run_analysis(cevap)
    assert sorulan.count(Q_DELIL_EK) == 1 and Q_CANDIDATE not in sorulan and Q_FOREIGN not in sorulan
    assert ctl.delil_modu == "ayri"


# --------------------------------------------------------------------------- oturum
def test_oturum_cevabi_kaydeder_yukler_ve_eski_oturumlar_acilir(tmp_path):
    ctl = _ctl(tmp_path)
    s = CaseSession(engine=ctl)
    s.stage = SessionStage.ANALYZED
    s.apply_delil_ek_answer("ayri")
    durum = s.to_state()
    assert durum.delil_ek_cevabi == "ayri"
    yol = s.save(tmp_path / "o.json")
    veri = json.loads(Path(yol).read_text(encoding="utf-8"))
    assert veri["delil_ek_cevabi"] == "ayri"
    yeni = CaseSession(use_llm=False, ocr=False)
    yeni.load_into(Path(yol))
    assert yeni.engine.delil_modu == "ayri" and yeni.engine.delil_ek_question() is None
    assert yeni.engine.original_analysis.delil_ek_birlikte is True
    # eski oturum: alan yok → None, sorunsuz açılır ve soru yeniden sorulabilir
    veri.pop("delil_ek_cevabi")
    veri["original_analysis"].pop("delil_ek_birlikte", None)
    veri["original_analysis"].pop("delil_numaralari", None)
    eski = tmp_path / "eski.json"
    eski.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    e = CaseSession(use_llm=False, ocr=False)
    e.load_into(eski)
    assert e.engine.delil_modu is None and e.engine.original_analysis.delil_ek_birlikte is False
    # bozuk değer yok sayılır
    veri["delil_ek_cevabi"] = "saçma"
    bozuk = tmp_path / "bozuk.json"
    bozuk.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    b = CaseSession(use_llm=False, ocr=False)
    b.load_into(bozuk)
    assert b.engine.delil_modu is None
    assert CaseSessionState().delil_ek_cevabi is None


def test_dis_karar_delil_ek_answer(tmp_path):
    ctl = _ctl(tmp_path)
    s = CaseSession(engine=ctl)
    s.stage = SessionStage.ANALYZED
    k = ExternalDecision(kind=ExternalDecisionKind.DELIL_EK_ANSWER, delil_ek="tek", rationale="kullanıcı: tek dizi")
    sonuc = s.apply_external_decisions([k], dry_run=True)
    assert sonuc[0].ok and "tek dizi" in sonuc[0].message and ctl.delil_modu is None   # kuru çalışma: asıl durum değişmez
    sonuc = s.apply_external_decisions([k])
    assert sonuc[0].ok and ctl.delil_modu == "tek" and s.stage == SessionStage.DECIDED
    kotu = ExternalDecision(kind=ExternalDecisionKind.DELIL_EK_ANSWER, delil_ek="belki", rationale="x")
    s2 = CaseSession(engine=_ctl(tmp_path / "b"))
    s2.stage = SessionStage.ANALYZED
    assert not s2.apply_external_decisions([kotu])[0].ok


def test_questions_sozlugu_delil_ek_icerir(tmp_path):
    s = CaseSession(engine=_ctl(tmp_path))
    s.stage = SessionStage.ANALYZED
    assert Q_DELIL_EK in s.questions()
    s.apply_delil_ek_answer("ayri")
    assert Q_DELIL_EK not in s.questions()


# --------------------------------------------------------------------------- günlük gizliliği
def test_gunluk_dilekce_metni_yazmaz(tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        ctl = _ctl(tmp_path)
        ctl.apply_delil_ek_answer("ayri")
        from src import pipeline
        pipeline.analyze_step(ctl.petition, False, delil_modu="ayri")
    tum = " ".join(r.getMessage() for r in caplog.records)
    assert GIZLI not in tum


# --------------------------------------------------------------------------- MCP
def test_mcp_ozet_ve_delil_ek_dizisi_araci(tmp_path):
    pet = dk.write_docx(KARISIK, tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    arac_json(server, "dilekce_analiz")
    from src.mcp_server import onay
    motor = oturum.engine      # onayı kullanıcı tarafı verir: dilekçe içerikli alanlar (aday_atiflar) onaysızda boş döner
    onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder), onay.metin_surumu(oturum), motor.output_dir)
    ozet = arac_json(server, "dilekce_analiz")
    assert ozet["delil_ek_birlikte"] is True and ozet["delil_numaralari"] == [1, 2, 3]
    assert ozet["delil_ek_cevabi"] is None and "Delil 1–3, Ek-1–3" in ozet["delil_ek_sorusu"]["question"]
    assert len(ozet["aday_atiflar"]) == 3
    # kuru çalışma: asıl oturum değişmez
    kuru = arac_json(server, "delil_ek_dizisi", {"dizi": "iki ayrı dizi"})
    assert kuru["dry_run"] is True and kuru["dizi"] == "ayri" and oturum.engine.delil_modu is None
    assert kuru["numaralandirma_sorusu"] is False and kuru["ek_sayisi"] == 3
    # onaylı uygulama: aşama ANALYZED kalır (numara/tablo kararları hâlâ verilebilir)
    son = arac_json(server, "delil_ek_dizisi", {"dizi": "ayri", "onayla": True})
    assert son["uygulandi"] is True and oturum.engine.delil_modu == "ayri" and oturum.stage == SessionStage.ANALYZED
    ozet2 = arac_json(server, "dilekce_analiz")
    assert ozet2["delil_ek_cevabi"] == "ayri" and ozet2["delil_ek_sorusu"] is None and ozet2["aday_atiflar"] == []
    assert any(t["tur"] == "delil_skipped_number" for t in ozet2["tutarsizliklar"]) is False   # Delil 1-3 düzgün


def test_mcp_delil_ek_dizisi_hatalari(tmp_path):
    from tests.test_mcp_okuma import arac_hatasi

    pet = dk.write_docx(["Fatura (Ek-1) sunulmuştur."], tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    assert "Önce dava_ac" in arac_hatasi(server, "delil_ek_dizisi", {"dizi": "tek"})
    dava_ac(server, pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    arac_json(server, "dilekce_analiz")
    assert "'ayri'" in arac_hatasi(server, "delil_ek_dizisi", {"dizi": "belki"})
    yok = arac_json(server, "delil_ek_dizisi", {"dizi": "tek", "onayla": True})
    assert yok["uygulandi"] is False and "birlikte kullanılmıyor" in yok["mesaj"]


# --------------------------------------------------------------------------- bilgi şeridi (bileşen)
@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def qsettings_izole(tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings

    from src.ui.widgets import export_panel as ep

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    monkeypatch.setattr(ep, "QSettings", lambda *_a, **_k: QSettings(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, "EKLE", "EKLE"))


def test_serit_not_yoksa_gizli_varsa_baslik_ve_maddeler(qapp):
    from PyQt6.QtWidgets import QVBoxLayout, QWidget
    host = QWidget()
    s = BilgiSeridi(host)
    QVBoxLayout(host).addWidget(s)
    host.show()                                    # ana pencere gibi: şerit kendiliğinden görünmez
    assert not s.isVisible()
    s.notlari_goster([])
    assert not s.isVisible()
    s.notlari_goster(["Word'ün alt bilgi bölümünde 1 ek atfı var; okunmadı, kontrol edin.", "EK-1 ve EK-2 aynı belge olabilir."])
    assert s.isVisible() and s.baslik.text() == "2 bilgi notu"
    assert s.metin.text().splitlines() == ["• Word'ün alt bilgi bölümünde 1 ek atfı var; okunmadı, kontrol edin.",
                                           "• EK-1 ve EK-2 aynı belge olabilir."]
    s.notlari_goster(["tek not"])
    assert s.baslik.text() == "1 bilgi notu"
    s.notlari_goster([])
    assert not s.isVisible()


def test_serit_kapatma_sinyali_ve_sade_mesajlar(qapp):
    s = BilgiSeridi()
    s.show()
    s.notlari_goster(["a", "b"])
    geldi = []
    s.kapatildi.connect(lambda: geldi.append(1))
    s.kapat_btn.click()
    assert geldi == [1] and not s.isVisible()
    n = [ConsistencyIssue(type=T.UNREAD_REGION, message="  Aynı   not "), ConsistencyIssue(type=T.UNREAD_REGION, message="Aynı not"),
         ConsistencyIssue(type=T.UNREAD_REGION, message="")]
    assert sade_mesajlar(n) == ["Aynı not"]


def test_serit_cok_not_kisa_yukseklik_kaydirir(qapp):
    s = BilgiSeridi()
    s.resize(900, 200)
    s.show()
    s.notlari_goster([f"Not numarası {i} " + "uzun açıklama " * 12 for i in range(15)])
    qapp.processEvents()
    assert s.govde.height() <= s.metin.fontMetrics().lineSpacing() * 3 + 6
    assert s.sizeHint().height() < 140


def _footer_docx(path: Path) -> Path:
    d = Document()
    d.add_paragraph("Sözleşme (EK-1) ve fatura (EK-2) sunulmuştur.")
    d.sections[0].footer.paragraphs[0].text = "Dipte Ek-3 yazıyor"
    d.save(str(path))
    return path


def _pencere(tmp_path, pet: Path, answer) -> MainWindow:
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path), tmp_path / "cikti"
    win = MainWindow(ctl, answer=answer, poll_ollama=False, show_summary=False)
    win.resize(1280, 720)
    win.show()
    return win


def test_ana_pencerede_serit_analizden_sonra_gorunur_ve_not_yoksa_gizli(qapp, tmp_path):
    sorulan: list[str] = []

    def cevap(kind, ctx):
        sorulan.append(kind)
        return True

    win = _pencere(tmp_path, _footer_docx(tmp_path / "f.docx"), cevap)
    try:
        assert not win.bilgi_seridi.isVisible()
        boy_once = win.minimumSize()
        win.run_analysis_sync()
        qapp.processEvents()
        assert win.bilgi_seridi.isVisible() and win.bilgi_seridi.baslik.text() == "1 bilgi notu"
        assert "alt bilgi" in win.bilgi_seridi.metin.text() and "okunmadı" in win.bilgi_seridi.metin.text()
        assert win.minimumSize() == boy_once                       # en küçük pencere boyutu büyümedi
        assert win.bilgi_seridi.height() <= 90
        assert sorulan == [] or "numbering" not in sorulan         # bilgi notu soru açmaz
        # × → kapanır; yenileme geri getirmez
        win.bilgi_seridi.kapat_btn.click()
        win.refresh_all()
        assert not win.bilgi_seridi.isVisible()
        # yeniden analiz: yeniden görünür
        win.run_analysis_sync()
        assert win.bilgi_seridi.isVisible()
        # not olmayan dilekçe: gizli
        win.ctl.petition = dk.write_docx(["Sözleşme (EK-1) ve fatura (EK-2) sunulmuştur."], tmp_path / "temiz.docx")
        win.bilgi_seridi.gizle()
        win.run_analysis_sync()
        assert not win.bilgi_seridi.isVisible()
    finally:
        win.close()


def test_ana_pencere_delil_ek_sorusu_ve_serit_delil_uyarisi(qapp, tmp_path):
    paras = ["Tanık (Delil 1) ve rapor (Delil 4) ile sabittir.", "Sözleşme EK-1 ve dekont EK-2 sunulmuştur."]
    sorulan: list[tuple[str, dict]] = []

    def cevap(kind, ctx):
        sorulan.append((kind, ctx))
        return "ayri" if kind == Q_DELIL_EK else False

    win = _pencere(tmp_path, dk.write_docx(paras, tmp_path / "d.docx"), cevap)
    try:
        win.run_analysis_sync()
        qapp.processEvents()
        kinds = [k for k, _ in sorulan]
        assert kinds.count(Q_DELIL_EK) == 1 and Q_CANDIDATE not in kinds
        assert win.ctl.delil_modu == "ayri"
        assert win.bilgi_seridi.isVisible() and "Delil 2, Delil 3" in win.bilgi_seridi.metin.text()
        # oturumdaki cevap kaydedilir
        assert win.session.to_state().delil_ek_cevabi == "ayri"
    finally:
        win.close()


def test_serit_1280x720de_agac_asgari_yuksekligini_korur(qapp, tmp_path):
    from src.ui.main_window import AGAC_EN_AZ

    win = _pencere(tmp_path, _footer_docx(tmp_path / "f.docx"), lambda k, c: True)
    try:
        win.run_analysis_sync()
        win.bilgi_seridi.notlari_goster([f"Not {i} " + "açıklama " * 15 for i in range(8)])
        qapp.processEvents()
        assert win.bilgi_seridi.height() <= 96
        assert win.tree.height() >= AGAC_EN_AZ - 40
    finally:
        win.close()


# --------------------------------------------------------------------------- iletişim kutusu
def test_delil_ek_penceresi_secenekleri(qapp):
    ctx = {"question": "Soru metni", "secenekler": [{"deger": "ayri", "etiket": "İki ayrı dizi"},
                                                    {"deger": "tek", "etiket": "Tek dizi"}]}
    d = DelilEkDialog(ctx)
    assert set(d.buttons) == {"ayri", "tek"} and d.buttons["ayri"].text() == "İki ayrı dizi"
    d.buttons["tek"].click()
    assert d.secim == "tek"
    d2 = DelilEkDialog(ctx)
    assert d2.secim is None                                   # kapatılırsa cevap yok
    assert all(isinstance(b, QPushButton) for b in d2.buttons.values())
    assert callable(default_answer_dialog)


# --------------------------------------------------------------------------- "ayrı dizi" uyarısı (Delil belgeleri pakete girmez)
AYRI_UYARI = ("Ayrı dizi seçtiniz: dilekçedeki Delil 1–3 ek paketine dahil edilmeyecek. Bu delillerden ek olarak "
              "sunulmasını istediğiniz varsa, dilekçede o delile bir ek atfı (ör. “EK-4”) ekleyin; yalnız ek atfı olan "
              "belgeler pakete girer.")


def test_uyari_metni_numaralarla_dolar_ve_tek_dizide_yoktur(tmp_path):
    from src.ui.controller import delil_ayri_uyari_metni

    assert delil_ayri_uyari_metni([1, 2, 3], [1, 2, 3]) == AYRI_UYARI
    assert delil_ayri_uyari_metni([2, 4], [1, 2, 3, 4, 5]).startswith("Ayrı dizi seçtiniz: dilekçedeki Delil 2, 4 ek paketine")
    assert "“EK-6”" in delil_ayri_uyari_metni([2, 4], [1, 2, 3, 4, 5])
    assert delil_ayri_uyari_metni([1, 2, 3], [1], onceden=True).startswith("Ayrı dizi seçerseniz")
    ctl = _ctl(tmp_path)
    assert ctl.delil_ayri_uyarisi() is None                  # cevap yok
    ctl.apply_delil_ek_answer("ayri")
    assert ctl.delil_ayri_uyarisi() == AYRI_UYARI
    assert GIZLI not in ctl.delil_ayri_uyarisi()             # yalnız numaralar, dilekçe metni yok
    tek = _ctl(tmp_path / "t", cevap="tek")
    assert tek.delil_ayri_uyarisi() is None
    assert _ctl(tmp_path / "e", ["Fatura (Ek-1) sunulmuştur."], "ayri").delil_ayri_uyarisi() is None   # karışık kullanım yok


def test_ayri_dizide_delil_belgeleri_ek_listesine_ve_pakete_girmez(tmp_path):
    ctl = _ctl(tmp_path, cevap="ayri")
    assert sorted(x.annex_number for x in ctl.original_analysis.annexes) == [1, 2, 3]
    assert all("EK" in r.raw_text.upper() for x in ctl.original_analysis.annexes for r in x.references)
    assert ctl.original_analysis.candidate_references == []


def test_soru_baglami_ayri_uyariyi_onceden_icerir(tmp_path):
    q = _ctl(tmp_path).delil_ek_question()
    assert q["ayri_uyari"].startswith("Ayrı dizi seçerseniz: dilekçedeki Delil 1–3 ek paketine dahil edilmeyecek.")
    assert "ek atfı" in q["ayri_uyari"] and GIZLI not in q["ayri_uyari"]


def test_delil_ek_penceresi_ayri_secenegin_sonucunu_onceden_soyler(qapp, tmp_path):
    q = _ctl(tmp_path).delil_ek_question()
    d = DelilEkDialog(q)
    d.show()
    assert d.ayri_uyari.isVisible() and d.ayri_uyari.text() == q["ayri_uyari"]
    assert "Delil 1–3" in d.ayri_uyari.text() and "pakete girer" in d.ayri_uyari.text()
    d.buttons["tek"].click()
    assert d.secim == "tek"
    # bağlamda metin yoksa (eski çağrı) açıklama kutusu gizli kalır
    bos = DelilEkDialog({"question": "x", "secenekler": q["secenekler"]})
    bos.show()
    assert not bos.ayri_uyari.isVisible()


def test_serit_ayri_sonrasi_notu_gosterir_tek_sonrasi_gostermez(qapp, tmp_path):
    for cevap, beklenen in (("ayri", True), ("tek", False)):
        def yanit(kind, ctx, c=cevap):
            return c if kind == Q_DELIL_EK else False

        win = _pencere(tmp_path / cevap, dk.write_docx(KARISIK, tmp_path / f"{cevap}.docx"), yanit)
        try:
            win.run_analysis_sync()
            qapp.processEvents()
            metin = win.bilgi_seridi.metin.text() if win.bilgi_seridi.isVisible() else ""
            assert (AYRI_UYARI in metin) is beklenen
            assert GIZLI not in metin
        finally:
            win.close()


def test_serit_ayri_notu_yeniden_analizde_ve_oturum_yuklemede_korunur(qapp, tmp_path):
    win = _pencere(tmp_path, dk.write_docx(KARISIK, tmp_path / "d.docx"), lambda k, c: "ayri" if k == Q_DELIL_EK else False)
    try:
        win.run_analysis_sync()
        assert AYRI_UYARI in win.bilgi_seridi.metin.text()
        # yeniden analiz (aynı cevapla): not hâlâ orada
        win.run_analysis_sync()
        qapp.processEvents()
        assert win.ctl.delil_modu == "ayri" and AYRI_UYARI in win.bilgi_seridi.metin.text()
        # kayıtlı cevapla yeniden analiz (başka bir karardan sonra)
        win.ctl.original_analysis = win.ctl._yeniden_analiz(set(win.ctl.include_foreign))
        win.refresh_all()
        assert AYRI_UYARI in win.bilgi_seridi.metin.text()
        yol = win.session.save(tmp_path / "oturum.json")
    finally:
        win.close()
    # oturum yükleme: yeni pencere, kayıtlı dava arayüzü
    win2 = _pencere(tmp_path / "y", dk.write_docx(KARISIK, tmp_path / "d2.docx"), lambda k, c: False)
    try:
        win2.session.load_into(Path(yol))
        win2._saved_case_arayuzu(Path(yol))
        assert win2.bilgi_seridi.isVisible() and AYRI_UYARI in win2.bilgi_seridi.metin.text()
    finally:
        win2.close()


def test_mcp_ayri_uyari_alani_ozet_ve_arac_sonucunda(tmp_path):
    pet = dk.write_docx(KARISIK, tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, pet, klasor_yaz(tmp_path), tmp_path / "cikti")
    once = arac_json(server, "dilekce_analiz")
    assert once["delil_ayri_uyarisi"] is None                    # cevap yok
    assert once["delil_ek_sorusu"]["ayri_uyari"].startswith("Ayrı dizi seçerseniz")
    kuru = arac_json(server, "delil_ek_dizisi", {"dizi": "ayri"})
    assert kuru["dry_run"] is True and kuru["delil_ayri_uyarisi"] == AYRI_UYARI and oturum.engine.delil_modu is None
    tek = arac_json(server, "delil_ek_dizisi", {"dizi": "tek", "onayla": True})
    assert tek["uygulandi"] is True and tek["delil_ayri_uyarisi"] is None
    assert arac_json(server, "dilekce_analiz")["delil_ayri_uyarisi"] is None      # tek dizi: uyarı yok
    # ayrı dizi (yeni dava)
    oturum2 = CaseSession(use_llm=False, ocr=False)
    server2 = sunucu_kur(oturum2)
    dava_ac(server2, pet, klasor_yaz(tmp_path / "k2"), tmp_path / "cikti2")
    arac_json(server2, "dilekce_analiz")
    son = arac_json(server2, "delil_ek_dizisi", {"dizi": "ayri", "onayla": True})
    assert son["uygulandi"] is True and son["delil_ayri_uyarisi"] == AYRI_UYARI
    ozet = arac_json(server2, "dilekce_analiz")
    assert ozet["delil_ayri_uyarisi"] == AYRI_UYARI
    assert GIZLI not in json.dumps({"s": son["delil_ayri_uyarisi"], "o": ozet["delil_ayri_uyarisi"]}, ensure_ascii=False)


def test_kisa_notta_kaydirma_yok_uzun_notta_var(qapp):
    """Sığan notta iç kaydırma açılmaz; çok satırlı notta metnin tamamına kaydırarak ulaşılır."""
    from src.ui import style
    from src.ui.widgets.bilgi_seridi import BilgiSeridi
    from PyQt6.QtWidgets import QVBoxLayout, QWidget

    p = QWidget()
    p.setStyleSheet(style.QSS)
    s = BilgiSeridi()
    lay = QVBoxLayout(p)
    lay.addWidget(s)
    lay.addStretch(1)
    p.resize(900, 300)
    p.show()
    for notlar, kayar in ((["EK-4 (Banka dekontu) delil listesinde var ancak dilekçe metninde atıf yapılmamış."], False),
                          (["Birinci kısa not.", "İkinci kısa not."], False),
                          ([f"{i}. not: " + "uzun bir açıklama " * 12 for i in range(6)], True)):
        s.notlari_goster(notlar)
        for _ in range(4):
            qapp.processEvents()
        assert (s.govde.verticalScrollBar().maximum() > 0) is kayar, notlar[0]
        assert s.metin.height() >= s.metin.heightForWidth(s.metin.width())
    p.close()
