"""Örnek ortam benzeri yapay dava, yalnız MCP araçlarıyla uçtan uca.

Sahte istemci (bellek içi MCP) tüm akışı araçlarla yürütür: dava_ac -> dilekce_analiz ->
numaralari_duzelt / delil_tablosu_ekle -> klasor_tara -> ek_eslestir -> acikta_kalanlar ->
ek_ata / ek_belge_degistir -> disa_aktar. Sonuç, masaüstü yolunun (`CaseSession.decide` +
`assign/replace` + `export`) ürettiği ek sırası/numaraları/dosya adları/birleşik PDF ile
BİREBİR aynı olmalıdır. Gerçek ortam verisi YOK; belgeler ve dilekçe kodla üretilir.
"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from scripts.sentetik import dilekce as dk
from src.models.schemas import ExportMode, SessionStage
from src.session import CaseSession
from tests._session_yardim import belge_pdf
from tests.test_mcp_okuma import arac_cagir, arac_json, sunucu_kur
from tests.test_mcp_yazma import NUMARALI_PARAGRAFLAR

# Örnek ortam benzeri: ek numarası atlamalı (EK-1, EK-4, EK-5), delil tablosu yok, 1 açıkta belge.
BELGELER = {
    "navlun_sozlesmesi.pdf": ["NAVLUN SOZLESMESI", "Tarih: 12.04.2025", "Navlun bedeli 10.000 USD"],
    "liman_demuraj_faturasi.pdf": ["LIMAN DEMURAJ VE KONTEYNER HIZMET FATURASI", "Fatura No: 1"],
    "ihtarname.pdf": ["BEYOGLU 12. NOTERLIGI IHTARNAME", "Ihtar ederiz"],
    "banka_dekontu.pdf": ["BANKA DEKONTU", "Tutar 5.000 TL"],
}


def _dava(kok: Path) -> tuple[Path, Path, Path]:
    """(dilekçe, klasör, çıktı) — her çağrıda ayrı kök; içerik aynı."""
    klasor = kok / "gelen"
    for ad, satirlar in BELGELER.items():
        belge_pdf(klasor / ad, satirlar)
    dilekce = dk.write_docx(NUMARALI_PARAGRAFLAR, kok / "dilekce.docx")
    return dilekce, klasor, kok / "cikti"


def _id(oturum: CaseSession, ad: str) -> str:
    return next(b.id for b in oturum.engine.documents if b.original_name == ad)


def _imza(oturum: CaseSession) -> list[tuple]:
    """Eşleşmelerin kimlikten bağımsız imzası: (ek, sıra, belge adı, alt belge var mı, aralık)."""
    rapor = oturum.engine.matching
    ad = {b.id: b.original_name for b in oturum.engine.documents}
    return sorted(
        (m.annex_number, m.order_in_annex, ad[m.document_id], m.segment_id is not None,
         tuple(m.page_range) if getattr(m, "page_range", None) else None)
        for m in rapor.matches if m.status.value != "user_rejected")


def _birlesik_metin(yol: Path) -> list[str]:
    with pymupdf.open(yol) as pdf:
        return [sayfa.get_text() for sayfa in pdf]


def _tablolar(docx_yolu: Path) -> list[list[list[str]]]:
    import docx

    d = docx.Document(str(docx_yolu))
    return [[[h.text for h in satir.cells] for satir in t.rows] for t in d.tables]


def _dis_ozet(oturum: CaseSession, sonuc) -> dict:
    """Masaüstü/MCP karşılaştırması için dışa aktarma özeti (yoldan bağımsız)."""
    return {
        "imza": _imza(oturum),
        "ayri": sorted(p.name for p in sonuc.separate_files),
        "birlesik_adi": sonuc.merged_pdf.name if sonuc.merged_pdf else None,
        "toplam_sayfa": sonuc.total_pages,
        "metin": _birlesik_metin(sonuc.merged_pdf) if sonuc.merged_pdf else [],
    }


def _masaustu(kok: Path, apply_fix: bool, add_table: bool, islem=None) -> tuple[dict, CaseSession]:
    """Masaüstü yolu: open_case -> analyze -> decide -> index -> match -> (islem) -> export."""
    dilekce, klasor, cikti = _dava(kok)
    o = CaseSession(use_llm=False, ocr=False)
    o.open_case(dilekce, klasor, cikti)
    o.analyze()
    o.decide(apply_fix=apply_fix, add_table=add_table)
    o.index()
    o.match()
    if islem:
        islem(o)
    sonuc = o.export(ExportMode.BOTH)
    return _dis_ozet(o, sonuc), o


def _mcp_ac(kok: Path):
    dilekce, klasor, cikti = _dava(kok)
    o = CaseSession(use_llm=False, ocr=False)
    s = sunucu_kur(o)
    arac_json(s, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor), "cikti": str(cikti)})
    return o, s


def _mcp_disa(oturum: CaseSession, s) -> dict:
    """MCP `disa_aktar('İkisi')` çıktısını oturumdaki ExportResult ile aynı özet biçimine çevirir."""
    yanit = arac_json(s, "disa_aktar", {"mod": "İkisi"})
    assert yanit["mod_kodu"] == "both" and oturum.stage is SessionStage.EXPORTED
    # Onaysız modda MCP çıktısındaki yollar `dosya_NNN.pdf` olarak maskelenir (KUSUR-51);
    # gerçek dosyalar motorun son dışa aktarma sonucundan okunur.
    sonuc = oturum.engine.export_result
    assert len(yanit["ayri_dosyalar"]) == len(sonuc.separate_files)
    assert all(a.startswith("dosya_") for a in map(str, yanit["ayri_dosyalar"]))
    assert sonuc.merged_pdf.is_file() and all(p.is_file() for p in sonuc.separate_files)
    assert Path(oturum.engine.output_dir) in sonuc.merged_pdf.parents
    assert yanit["toplam_sayfa"] == sonuc.total_pages
    return {
        "imza": _imza(oturum), "ayri": sorted(p.name for p in sonuc.separate_files),
        "birlesik_adi": sonuc.merged_pdf.name, "toplam_sayfa": sonuc.total_pages,
        "metin": _birlesik_metin(sonuc.merged_pdf),
    }


# ------------------------------------------------------------------ senaryo 1
def test_mcp_zinciri_numara_duzeltme_ek_ata_masaustu_ile_ayni(tmp_path: Path) -> None:
    """dava_ac -> analiz -> numaralari_duzelt -> tara -> eşleştir -> ek_ata -> disa_aktar."""
    o, s = _mcp_ac(tmp_path / "mcp")

    analiz = arac_json(s, "dilekce_analiz")
    assert [e["ek_no"] for e in analiz["ekler"]] == [1, 4, 5]
    assert analiz["oneri_duzeltme"]["esleme"] == {"1": 1, "4": 2, "5": 3}
    assert analiz["delil_tablosu_var"] is False

    duzelt = arac_json(s, "numaralari_duzelt", {"onayla": True})
    assert duzelt["uygulandi"] is True and o.stage is SessionStage.DECIDED
    tarama = arac_json(s, "klasor_tara")
    assert tarama["belge_sayisi"] == 4

    esles = arac_json(s, "ek_eslestir")
    assert esles["eslesme_sayisi"] == 3 and esles["acikta_kalan_sayisi"] == 1
    cekmece = arac_json(s, "acikta_kalanlar")
    dekont = cekmece["belgeler"][0]
    # Dekontun EK-2 (fatura) adaylığı yalnız anlamsal benzerlikten gelir: yerel gömme modeli yoksa aday çıkmaz.
    assert dekont["en_iyi_ek_adayi"] in (2, None)
    hakem = arac_json(s, "hakem_dosyasi")
    assert hakem["acikta_kalan_sayisi"] == 1

    dekont_id = _id(o, "banka_dekontu.pdf")
    kuru = arac_json(s, "ek_ata", {"ek_no": 2, "belge_id": dekont_id})
    assert kuru["dry_run"] is True and kuru["uygulandi"] is False
    uygulanan = arac_json(s, "ek_ata", {"ek_no": 2, "belge_id": dekont_id, "onayla": True})
    assert uygulanan["uygulandi"] is True and uygulanan["belge_no"] >= 1
    assert arac_json(s, "acikta_kalanlar")["acikta_kalan_sayisi"] == 0

    mcp = _mcp_disa(o, s)

    masaustu, _ = _masaustu(tmp_path / "masaustu", True, False,
                            lambda x: x.assign(2, _id(x, "banka_dekontu.pdf")))
    assert mcp["imza"] == masaustu["imza"]
    assert mcp["ayri"] == masaustu["ayri"]
    assert mcp["birlesik_adi"] == masaustu["birlesik_adi"]
    assert mcp["toplam_sayfa"] == masaustu["toplam_sayfa"] == len(masaustu["metin"])
    assert mcp["metin"] == masaustu["metin"], "birleşik PDF sayfa metni (damga/fihrist) farklı"
    # numaralar 1..3 ardışık; EK-2'de iki belge (Belge No. 1 ve 2)
    assert sorted({k[0] for k in mcp["imza"]}) == [1, 2, 3]
    assert [k[1] for k in mcp["imza"] if k[0] == 2] == [1, 2]
    assert any("EK-2" in ad for ad in mcp["ayri"])


# ------------------------------------------------------------------ senaryo 2
def test_mcp_zinciri_belge_degistir_masaustu_ile_ayni(tmp_path: Path) -> None:
    """ek_belge_degistir: EK-1'deki navlun sözleşmesi yerine dekont; masaüstü replace ile aynı."""
    o, s = _mcp_ac(tmp_path / "mcp")
    arac_json(s, "dilekce_analiz")
    arac_json(s, "kararlari_tamamla", {"onayla": True})
    arac_json(s, "ek_eslestir")
    dekont_id = _id(o, "banka_dekontu.pdf")
    yanit = arac_json(s, "ek_belge_degistir", {"ek_no": 1, "belge_no": 1,
                                               "yeni_belge": dekont_id, "onayla": True})
    assert yanit["uygulandi"] is True
    mcp = _mcp_disa(o, s)

    def degistir(x: CaseSession) -> None:
        eski = next(m for m in x.engine.matching.matches if m.annex_number == 1)
        x.replace(eski.id, _id(x, "banka_dekontu.pdf"))

    masaustu, _ = _masaustu(tmp_path / "masaustu", False, False, degistir)
    assert mcp["imza"] == masaustu["imza"] and mcp["ayri"] == masaustu["ayri"]
    assert mcp["toplam_sayfa"] == masaustu["toplam_sayfa"]
    assert mcp["metin"] == masaustu["metin"]
    # kararlari_tamamla = masaüstündeki "değişiklik yok" yanıtı: numaralar 1,4,5 korunur
    assert sorted({k[0] for k in mcp["imza"]}) == [1, 4, 5]


# ------------------------------------------------------------------ senaryo 3
def test_mcp_delil_tablosu_masaustu_ile_ayni(tmp_path: Path) -> None:
    """delil_tablosu_ekle: dilekçe tablosu ve ek çıktıları masaüstü `decide(add_table=True)` ile aynı."""
    o, s = _mcp_ac(tmp_path / "mcp")
    arac_json(s, "dilekce_analiz")
    yanit = arac_json(s, "delil_tablosu_ekle", {"onayla": True})
    assert yanit["uygulandi"] is True and yanit["sutunlar"] == ["Ek No", "Belge Niteliği",
                                                                "İspat Konusu"]
    arac_json(s, "ek_eslestir")
    mcp = _mcp_disa(o, s)
    masaustu, od = _masaustu(tmp_path / "masaustu", False, True)
    assert mcp["imza"] == masaustu["imza"] and mcp["ayri"] == masaustu["ayri"]
    assert mcp["metin"] == masaustu["metin"]
    t_mcp = _tablolar(Path(o.engine.output_dir) / "dilekce_guncel.docx")
    t_masa = _tablolar(Path(od.engine.output_dir) / "dilekce_guncel.docx")
    assert t_mcp and t_mcp == t_masa
    assert t_mcp[-1][0][:3] == ["Ek No.", "Belge Niteliği", "İspat Konusu"] or \
        t_mcp[-1][0][0].startswith("Ek No")


# ------------------------------------------------------------------ senaryo 4
def test_mcp_numara_duzeltme_ve_tablo_birlikte(tmp_path: Path) -> None:
    o, s = _mcp_ac(tmp_path / "mcp")
    arac_json(s, "dilekce_analiz")
    arac_json(s, "numaralari_duzelt", {"onayla": True, "delil_tablosu_da": True})
    arac_json(s, "ek_eslestir")
    mcp = _mcp_disa(o, s)
    masaustu, od = _masaustu(tmp_path / "masaustu", True, True)
    assert mcp["imza"] == masaustu["imza"] and mcp["metin"] == masaustu["metin"]
    assert _tablolar(Path(o.engine.output_dir) / "dilekce_guncel.docx") == \
        _tablolar(Path(od.engine.output_dir) / "dilekce_guncel.docx")


# ------------------------------------------------------------------ yardımcı denetimler
def test_mcp_zinciri_cikti_dosya_adlari_kurallara_uygun(tmp_path: Path) -> None:
    """Ayrı PDF adları `EK-n_...pdf` biçiminde, ardışık ve ASCII; birleşik PDF tıklanabilir fihristli."""
    o, s = _mcp_ac(tmp_path)
    arac_json(s, "dilekce_analiz")
    arac_json(s, "numaralari_duzelt", {"onayla": True})
    arac_json(s, "ek_eslestir")
    mcp = _mcp_disa(o, s)
    import re
    for ad in mcp["ayri"]:
        assert re.fullmatch(r"EK-\d+(_Belge_No_\d+)?_[A-Za-z0-9_]+\.pdf", ad) or ad.startswith("EK-"), ad
        assert ad.isascii()
    numaralar = [int(re.match(r"EK-(\d+)", a).group(1)) for a in mcp["ayri"]]
    assert numaralar == sorted(numaralar) == [1, 2, 3]
    with pymupdf.open(Path(o.engine.output_dir) / mcp["birlesik_adi"]) as pdf:
        assert pdf.get_toc() or any(sayfa.get_links() for sayfa in pdf), "fihrist/bağlantı yok"
