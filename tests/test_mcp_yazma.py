"""SIRA4A M4 — MCP yazma araçları (4.3b, 4.4) testleri.

Gerçek `mcp` 2.x istemcisi bellek içi taşımayla "sahte istemci" olarak sürülür; araçlar
HTTP'siz çağrılır. Yapay dava `tests/_session_yardim.py` ile kurulur; Ollama/Tesseract
gerekmez (`use_llm=False, ocr=False`). Kural: `onayla` açıkça true değilse araç HİÇBİR
durumu değiştirmez (kuru çalışma); uygulanan eşleşme düzeltmeleri tek `undo` adımıdır.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.sentetik import dilekce as dk
from src.models.schemas import SessionStage
from src.session import CaseSession
from tests._session_yardim import dava_kur, klasor_yaz

#: Numara tutarsızlığı (EK-1, EK-4, EK-5: EK-2/3 atlanmış) olan yapay dilekçe.
NUMARALI_PARAGRAFLAR = [
    "İSTANBUL 5. ASLİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "AÇIKLAMALAR",
    "1. Navlun sözleşmesi imzalanmıştır (EK-1: 12.04.2025 Tarihli Navlun Sözleşmesi).",
    "2. Faturalar ödenmiştir (EK-4: Liman Demuraj ve Konteyner Hizmet Faturaları).",
    "3. İhtarname keşide edilmiştir (EK-5: Beyoğlu 12. Noterliği İhtarnamesi).",
    "SONUÇ VE İSTEM : Kabulüne karar verilmesini arz ederiz.",
]


# --------------------------------------------------------------- test yardımcıları
def arac_cagir(server, ad: str, argumanlar: dict | None = None) -> tuple[bool, str]:
    """Aracı gerçek MCP istemcisiyle bellek içinde çağırır; (hata_mı, metin) döner."""
    import anyio
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    alt_sunucu = server._lowlevel_server      # MCPServer'ın alt düzey sunucusu (yalnız test)

    async def sunucu_tur(okuma, yazma):
        await alt_sunucu.run(okuma, yazma, alt_sunucu.create_initialization_options())

    async def tur():
        with anyio.fail_after(120):
            async with create_client_server_memory_streams() as (istemci_akis, sunucu_akis):
                async with ClientSession(*istemci_akis) as istemci:
                    async with anyio.create_task_group() as gorev:
                        gorev.start_soon(sunucu_tur, *sunucu_akis)
                        await istemci.initialize()
                        sonuc = await istemci.call_tool(ad, argumanlar or {})
                        gorev.cancel_scope.cancel()
                        metin = sonuc.content[0].text if sonuc.content else ""
                        return bool(sonuc.is_error), metin

    return anyio.run(tur)


def arac_json(server, ad: str, argumanlar: dict | None = None) -> dict:
    """Araç çağrısının JSON çıktısı; hata varsa testi açık Türkçe mesajla düşürür."""
    hata, metin = arac_cagir(server, ad, argumanlar)
    assert not hata, f"{ad} hata döndü: {metin}"
    return json.loads(metin)


def sunucu_kur(oturum: CaseSession):
    """Verilen oturumu kullanan MCP sunucusu (araçlar paylaşılan oturumla çalışır)."""
    from src.mcp_server.server import olustur_server

    return olustur_server(lambda: oturum)


def dava_ac(server, dilekce: Path, klasor: Path, cikti: Path) -> dict:
    """MCP `dava_ac` aracıyla oturumu bağlar (paylaşılan oturum ancak böyle tanınır)."""
    return arac_json(server, "dava_ac", {
        "dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(cikti)})


def eslesmis_oturum(tmp_path: Path) -> tuple[CaseSession, object]:
    """Yapay dava: analiz + karar + indeks + eşleştirme tamam (aşama MATCHED)."""
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, dilekce, klasor, tmp_path / "cikti")
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    oturum.match()
    assert oturum.stage is SessionStage.MATCHED
    return oturum, server


def analizli_oturum(tmp_path: Path) -> tuple[CaseSession, object, object]:
    """Yapay dava: yalnız dilekçe analizi yapıldı (aşama ANALYZED, dilekçe soruları açık)."""
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, dilekce, klasor, tmp_path / "cikti")
    analiz = oturum.analyze()
    assert oturum.stage is SessionStage.ANALYZED
    return oturum, server, analiz


def ekteki_eslesmeler(oturum: CaseSession, ek_no: int) -> list:
    """Ekin reddedilmemiş eşleşmeleri, ek içi sıraya göre (belge_no 1 tabanlı)."""
    return sorted(
        (m for m in oturum.engine.matching.matches
         if m.annex_number == ek_no and m.status.value != "user_rejected"),
        key=lambda m: m.order_in_annex,
    )


def eslesmeyen(oturum: CaseSession):
    """Çekmecedeki ilk belge (yapay davada 3 ek dolu, bir belge açıkta kalır)."""
    acikta = oturum.engine.matching.unmatched_documents
    assert acikta, "yapay davada beklenen açıkta kalan belge yok"
    return acikta[0]


# ------------------------------------------------------------------ genel kurallar
def test_oturum_yoksa_yazma_araclari_uyarir() -> None:
    """Dava açılmadan tüm yazma araçları 'Önce dava_ac çağırın.' der (Türkçe)."""
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    cagrilar = [
        ("ek_ata", {"ek_no": 1, "belge_id": "x"}),
        ("ek_belge_degistir", {"ek_no": 1, "belge_no": 1, "yeni_belge": "x"}),
        ("belge_adi_ver", {"belge_id": "x", "ad": "y"}),
        ("numaralari_duzelt", {}),
        ("delil_tablosu_ekle", {}),
    ]
    for ad, argumanlar in cagrilar:
        hata, metin = arac_cagir(server, ad, argumanlar)
        assert hata, f"{ad} oturumsuz çağrıda hata vermedi: {metin}"
        assert "Önce dava_ac çağırın." in metin, f"{ad}: {metin}"


def test_eslesme_oncesi_yazma_araci_uyarir(tmp_path: Path) -> None:
    """Eşleştirme yokken yazma araçları anlaşılır Türkçe ön koşul hatası verir."""
    oturum, server, _ = analizli_oturum(tmp_path)
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()                                  # aşama INDEXED (MATCHED değil)
    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 1, "belge_id": "x"})
    assert hata and "ek_eslestir" in metin, metin
    hata, metin = arac_cagir(server, "belge_adi_ver", {"belge_id": "x", "ad": "y"})
    assert hata and "ek_eslestir" in metin, metin


# ---------------------------------------------------------------------- ek_ata
def test_kuru_calisma_durumu_degistirmez(tmp_path: Path) -> None:
    """`onayla` verilmeden hiçbir şey değişmez; yalnız plan ve onay notu döner."""
    oturum, server = eslesmis_oturum(tmp_path)
    u = eslesmeyen(oturum)
    onceki = len(oturum.engine.matching.matches)
    yanit = arac_json(server, "ek_ata", {"ek_no": 1, "belge_id": u.document_id})
    assert yanit["uygulandi"] is False
    assert yanit["dry_run"] is True
    assert yanit["onay_bekliyor"] is True
    assert yanit["onay_notu"]
    assert yanit["geri_alinabilir"] is True
    assert len(oturum.engine.matching.matches) == onceki
    assert any(x.document_id == u.document_id
               for x in oturum.engine.matching.unmatched_documents)
    assert oturum.engine._undo_stack == []


def test_ek_ata_uygular_ve_geri_alinir(tmp_path: Path) -> None:
    """Onaylı `ek_ata` eşleşme üretir; tek `undo` adımı geri alır."""
    oturum, server = eslesmis_oturum(tmp_path)
    u = eslesmeyen(oturum)
    yanit = arac_json(server, "ek_ata", {"ek_no": 3, "belge_id": u.document_id,
                                         "onayla": True})
    assert yanit["uygulandi"] is True
    assert yanit["dry_run"] is False
    m = oturum.engine.match_by_id(yanit["eslesme_id"])
    assert m is not None and m.annex_number == 3 and m.document_id == u.document_id
    assert not any(x.document_id == u.document_id
                   for x in oturum.engine.matching.unmatched_documents)
    assert oturum.engine._undo_stack, "ek_ata geri alma adımı yazmadı"

    etiket = oturum.undo()
    assert etiket, "ek_ata geri alınabilir adım yazmadı"
    assert not any(x.document_id == u.document_id and x.annex_number == 3
                   for x in ekteki_eslesmeler(oturum, 3))
    assert any(x.document_id == u.document_id
               for x in oturum.engine.matching.unmatched_documents)


def test_ek_ata_sayfa_araligi_ve_hatali_girdiler(tmp_path: Path) -> None:
    """Sayfa aralığı 1 tabanlı doğrulanır; hatalı girdiler anlaşılır Türkçe hata verir."""
    oturum, server = eslesmis_oturum(tmp_path)
    u = eslesmeyen(oturum)
    yanit = arac_json(server, "ek_ata", {"ek_no": 2, "belge_id": u.document_id,
                                         "sayfa_araligi": [1, 1], "onayla": True})
    assert yanit["uygulandi"] is True and yanit["sayfa_araligi"] == "1-1"
    oturum.undo()

    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 1, "belge_id": "uydurma-kimlik"})
    assert hata and "Belge bulunamadı" in metin, metin
    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 0, "belge_id": u.document_id})
    assert hata and "1 veya daha büyük" in metin, metin
    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 1, "belge_id": u.document_id,
                                                "sayfa_araligi": [3, 1]})
    assert hata and "geçersiz" in metin.lower(), metin
    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 99, "belge_id": u.document_id,
                                                "onayla": True})
    assert hata and "EK-99" in metin, metin
    # Hatalı çağrılar oturumu değiştirmedi ve geri alma adımı yazmadı.
    assert not any(x.document_id == u.document_id and x.annex_number == 99
                   for x in ekteki_eslesmeler(oturum, 99))


# ------------------------------------------------------------- ek_belge_degistir
def test_ek_belge_degistir_kuru_ve_uygula(tmp_path: Path) -> None:
    """Belge değiştirme onaysız uygulanmaz; onaylı çağrı sırayı korur ve geri alınır."""
    oturum, server = eslesmis_oturum(tmp_path)
    eski = ekteki_eslesmeler(oturum, 1)[0]
    u = eslesmeyen(oturum)
    eski_doc = eski.document_id

    yanit = arac_json(server, "ek_belge_degistir",
                      {"ek_no": 1, "belge_no": 1, "yeni_belge": u.document_id})
    assert yanit["dry_run"] is True and yanit["uygulandi"] is False
    assert oturum.engine.match_by_id(eski.id).document_id == eski_doc

    yanit = arac_json(server, "ek_belge_degistir",
                      {"ek_no": 1, "belge_no": 1, "yeni_belge": u.document_id,
                       "onayla": True})
    assert yanit["uygulandi"] is True
    assert yanit["eski_belge_id"] == eski_doc
    yeni = oturum.engine.match_by_id(yanit["eslesme_id"])
    assert yeni.document_id == u.document_id
    assert yeni.annex_number == 1 and yeni.order_in_annex == eski.order_in_annex

    assert oturum.undo()
    assert ekteki_eslesmeler(oturum, 1)[0].document_id == eski_doc


def test_ek_belge_degistir_hatali_girdiler(tmp_path: Path) -> None:
    """Belge numarası aralık denetimi ve 'aynı belge' koruması Türkçe hata verir."""
    oturum, server = eslesmis_oturum(tmp_path)
    eski = ekteki_eslesmeler(oturum, 1)[0]
    hata, metin = arac_cagir(server, "ek_belge_degistir",
                             {"ek_no": 1, "belge_no": 9, "yeni_belge": "x"})
    assert hata and "aralık dışında" in metin, metin
    hata, metin = arac_cagir(server, "ek_belge_degistir",
                             {"ek_no": 1, "belge_no": 1, "yeni_belge": eski.document_id})
    assert hata and "zaten bu eşleşmede" in metin, metin
    hata, metin = arac_cagir(server, "ek_belge_degistir",
                             {"ek_no": 1, "belge_no": 1, "yeni_belge": "uydurma"})
    assert hata and "Belge bulunamadı" in metin, metin


# ---------------------------------------------------------------- belge_adi_ver
def test_belge_adi_ver_uygular_ve_geri_alinir(tmp_path: Path) -> None:
    """Ad verme geri alınabilir; onaysız çağrı yalnız plan döner."""
    oturum, server = eslesmis_oturum(tmp_path)
    belge = oturum.engine.documents[0]
    eski_ad = belge.original_name
    yeni_ad = "Kira Sözleşmesi (2026)"

    hata, metin = arac_cagir(server, "belge_adi_ver", {"belge_id": belge.id, "ad": yeni_ad})
    assert hata and "onay" in metin, metin      # KUSUR-61: onaysız modda adlandırma kapalı
    from tests.test_mcp_onay import onayla
    onayla(oturum)
    yanit = arac_json(server, "belge_adi_ver", {"belge_id": belge.id, "ad": yeni_ad})
    assert yanit["dry_run"] is True and yanit["eski_ad"] == eski_ad
    assert yanit["yeni_ad"] == yeni_ad
    assert oturum.engine.doc_by_id(belge.id).original_name == eski_ad

    yanit = arac_json(server, "belge_adi_ver",
                      {"belge_id": belge.id, "ad": yeni_ad, "onayla": True})
    assert yanit["uygulandi"] is True
    assert oturum.engine.doc_by_id(belge.id).original_name == yeni_ad
    assert oturum.undo()
    assert oturum.engine.doc_by_id(belge.id).original_name == eski_ad


def test_belge_adi_ver_uydurma_korumasi(tmp_path: Path) -> None:
    """Yalnız MEVCUT belge kimliklerine ad yazılır; uydurma kimlik belge üretmez."""
    oturum, server = eslesmis_oturum(tmp_path)
    onceki = len(oturum.engine.documents)
    hata, metin = arac_cagir(server, "belge_adi_ver",
                             {"belge_id": "uydurma-kimlik", "ad": "X", "onayla": True})
    assert hata and "Belge bulunamadı" in metin, metin
    assert len(oturum.engine.documents) == onceki
    hata, metin = arac_cagir(server, "belge_adi_ver",
                             {"belge_id": oturum.engine.documents[0].id, "ad": "   "})
    assert hata and "boş olamaz" in metin, metin


# ------------------------------------------------------------- dilekçe kararları
def test_numaralari_duzelt_kuru_ve_uygula(tmp_path: Path) -> None:
    """Numara düzeltmesi onay ister; onaylı çağrı dilekçe kararını uygular (aşama DECIDED)."""
    klasor = klasor_yaz(tmp_path)
    dilekce = dk.write_docx(NUMARALI_PARAGRAFLAR, tmp_path / "dilekce.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, dilekce, klasor, tmp_path / "cikti")
    analiz = oturum.analyze()
    assert analiz.proposed_fix is not None, "yapay dilekçe numara tutarsızlığı üretmedi"

    yanit = arac_json(server, "numaralari_duzelt")
    assert yanit["dry_run"] is True and yanit["uygulandi"] is False
    assert yanit["esleme"] == {str(k): v for k, v in analiz.proposed_fix.mapping.items()}
    assert oturum.stage is SessionStage.ANALYZED
    assert oturum.engine.apply_fix is False

    yanit = arac_json(server, "numaralari_duzelt", {"onayla": True})
    assert yanit["uygulandi"] is True and yanit["dry_run"] is False
    assert oturum.stage is SessionStage.DECIDED
    assert oturum.engine.apply_fix is True

    hata, metin = arac_cagir(server, "numaralari_duzelt", {"onayla": True})
    assert hata and "eşleştirmeden ÖNCE" in metin, metin


def test_delil_tablosu_ekle_kuru_ve_uygula(tmp_path: Path) -> None:
    """Delil tablosu onay ister; onaylı çağrı tablo kararını uygular (sütunlar bildirilir)."""
    oturum, server, analiz = analizli_oturum(tmp_path)
    assert analiz.has_evidence_table is False

    yanit = arac_json(server, "delil_tablosu_ekle")
    assert yanit["dry_run"] is True and yanit["uygulandi"] is False
    assert yanit["satir_sayisi"] == len(analiz.annexes)
    assert oturum.stage is SessionStage.ANALYZED
    assert oturum.engine.add_table is False

    yanit = arac_json(server, "delil_tablosu_ekle", {"onayla": True})
    assert yanit["uygulandi"] is True
    assert yanit["sutunlar"] == ["Ek No", "Belge Niteliği", "İspat Konusu"]
    assert oturum.stage is SessionStage.DECIDED
    assert oturum.engine.add_table is True


# ------------------------------------------------------------ alt_belge_id (KUSUR-42)
def test_ek_ata_alt_belge_id_ile_atar(tmp_path: Path) -> None:
    """Çıktıların verdiği `alt_belge_id` girdi olarak kabul edilir; tek geri alma adımıdır."""
    oturum, server = eslesmis_oturum(tmp_path)
    u = eslesmeyen(oturum)
    derinlik = len(oturum.engine._undo_stack)
    sonuc = arac_json(server, "ek_ata", {"ek_no": 1, "belge_id": u.document_id,
                                          "alt_belge_id": u.segment_id, "onayla": True})
    assert sonuc["uygulandi"] is True, sonuc
    assert len(oturum.engine._undo_stack) == derinlik + 1
    atanan = [m for m in oturum.engine.matching.matches
              if m.document_id == u.document_id and m.annex_number == 1]
    assert atanan, "belge EK-1'e atanmadı"
    oturum.undo()
    assert len(oturum.engine._undo_stack) == derinlik


def test_ek_ata_alt_belge_id_hatalari(tmp_path: Path) -> None:
    """Olmayan alt belge kimliği ve sayfa aralığıyla birlikte verilme anlaşılır hata verir."""
    oturum, server = eslesmis_oturum(tmp_path)
    u = eslesmeyen(oturum)
    once = len(oturum.engine.matching.matches)
    hata, metin = arac_cagir(server, "ek_ata", {"ek_no": 1, "belge_id": u.document_id,
                                                 "alt_belge_id": "uydurma", "onayla": True})
    assert hata and "alt belge" in metin, metin
    belge = next(b for b in oturum.engine.documents if b.id == u.document_id)
    hata, metin = arac_cagir(server, "ek_ata", {
        "ek_no": 1, "belge_id": u.document_id, "alt_belge_id": belge.segments[0].id,
        "sayfa_araligi": [1, 1], "onayla": True})
    assert hata and "birlikte" in metin, metin
    assert len(oturum.engine.matching.matches) == once

