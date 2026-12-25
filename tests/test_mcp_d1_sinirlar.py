"""SIRA4D D1 — KUSUR-67a: `belge_listesi.hatalar` ve `disa_aktar` yol alanları sınırı.

(a) `belge_listesi` çıktısındaki `hatalar` 500 karakterle sınırlanır ve iletideki MUTLAK dosya
yolu yalnız dosya adına indirilir; (b) `disa_aktar` çıktısındaki `birlesik_pdf`, `ayri_dosyalar`,
`uyap_dosyalari[].dosya` / `icerik`, `ceviri_pdf` alanları onaylı modda 500 karaktere sınırlanır
ve `mcp_gunluk.jsonl`'e yalnız alan adı/karakter sayısı yazılır (metin YAZILMAZ).

Yalnız yapay veri; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import json
from pathlib import Path

from src.mcp_server import gunluk
from src.models.schemas import ExportResult, PackedFileInfo
from tests.test_mcp_onay import arac_cagir, arac_json, hazir_oturum, onayla

SINIR = 500

#: Yapay uzun dosya adı (700 karakterden uzun) ve onu taşıyan mutlak yol.
UZUN_AD = "gizli_musteri_eki_" + "x" * 700 + ".pdf"
MUTLAK_YOL = "C:\\Muvekkil\\Dosyalar\\" + UZUN_AD
#: `disa_aktar` için yapay uzun çıktı yolu ve içerik metni.
UZUN_CIKTI = "C:\\cikti\\" + "A" * 700 + ".pdf"
UZUN_ICERIK = "B" * 700


def _sahte_export(monkeypatch, oturum) -> None:
    """Dışa aktarmayı, uzun yollar içeren yapay bir `ExportResult` ile değiştirir."""
    sonuc = ExportResult(
        merged_pdf=Path(UZUN_CIKTI),
        separate_files=[Path(UZUN_CIKTI)],
        total_pages=3,
        warnings=["uyarı"],
        packed_files=[PackedFileInfo(order=1, path=Path(UZUN_CIKTI), contents=[UZUN_ICERIK],
                                     size_mb=1.5, pages=3)],
    )
    monkeypatch.setattr(oturum, "export", lambda mode: sonuc)


# ------------------------------------------------- (a) belge_listesi.hatalar
def test_belge_listesi_hatalar_sinirli_ve_yalniz_dosya_adi(tmp_path: Path) -> None:
    oturum, server, cikti = hazir_oturum(tmp_path)
    belge = oturum.engine.documents[0]
    belge.errors = [
        f"Okunamadı: {MUTLAK_YOL} (izin yok)",
        "Okunamadı: C:\\Muvekkil\\Dosyalar\\kira sozlesmesi.pdf (izin yok)",
        "OCR atlandı: Tesseract bulunamadı",
    ]
    onayla(oturum)

    veri = arac_json(server, "belge_listesi")
    hedef = next(b for b in veri["belgeler"] if b["belge_id"] == belge.id)
    assert len(hedef["hatalar"]) == 3
    ilk, kisa, duz = hedef["hatalar"]
    assert len(ilk) <= SINIR, f"hata iletisi sınırı aştı: {len(ilk)}"
    assert "C:\\" not in ilk and "Muvekkil" not in ilk, "mutlak yol sızdı"
    # kısa yol: yalnız dosya adı kalır, iletinin geri kalanı korunur
    assert kisa == "Okunamadı: kira sozlesmesi.pdf (izin yok)", kisa
    assert duz == "OCR atlandı: Tesseract bulunamadı"
    for hata in hedef["hatalar"]:
        assert len(hata) <= SINIR

    ham = gunluk.gunluk_yolu(cikti).read_text(encoding="utf-8")
    assert "Muvekkil" not in ham and "Tesseract" not in ham, "günlüğe metin yazıldı"
    kayit = [k for k in gunluk.satirlar(cikti) if k.get("arac") == "belge_listesi"]
    assert kayit and "hatalar" in kayit[-1]["alanlar"], kayit


def test_belge_listesi_onaysiz_hatalar_bos(tmp_path: Path) -> None:
    """Onaysız modda hata iletileri hiç verilmez (mevcut davranış korunur)."""
    oturum, server, _ = hazir_oturum(tmp_path)
    oturum.engine.documents[0].errors = [f"Okunamadı: {MUTLAK_YOL}"]
    veri = arac_json(server, "belge_listesi")
    assert all(not b["hatalar"] for b in veri["belgeler"])


# ---------------------------------------------------- (b) disa_aktar yolları
def test_disa_aktar_yol_alanlari_sinirli(tmp_path: Path, monkeypatch) -> None:
    oturum, server, cikti = hazir_oturum(tmp_path)
    onayla(oturum)
    oturum.match()
    _sahte_export(monkeypatch, oturum)

    hata, metin = arac_cagir(server, "disa_aktar", {"mod": "İkisi"})
    assert not hata, metin
    veri = json.loads(metin)
    assert len(veri["birlesik_pdf"]) <= SINIR, "birlesik_pdf sınırı aştı"
    for yol in veri["ayri_dosyalar"]:
        assert len(yol) <= SINIR, "ayri_dosyalar sınırı aştı"
    for paket in veri["uyap_dosyalari"]:
        assert len(paket["dosya"]) <= SINIR, "uyap dosya yolu sınırı aştı"
        for icerik in paket["icerik"]:
            assert len(icerik) <= SINIR, "uyap içerik sınırı aştı"
    assert "A" * 600 not in metin and "B" * 600 not in metin

    # günlüğe yalnız alan adı/karakter sayısı yazılır; metin YAZILMAZ
    ham = gunluk.gunluk_yolu(cikti).read_text(encoding="utf-8")
    assert "A" * 600 not in ham and "B" * 600 not in ham, "günlüğe metin sızdı"
    kayit = [k for k in gunluk.satirlar(cikti) if k.get("arac") == "disa_aktar"]
    assert kayit, "disa_aktar günlüğe yazılmadı"
    alanlar = kayit[-1]["alanlar"]
    for ad in ("birlesik_pdf", "ayri_dosyalar", "dosya", "icerik"):
        assert ad in alanlar, (ad, alanlar)
        assert alanlar[ad] > 0
