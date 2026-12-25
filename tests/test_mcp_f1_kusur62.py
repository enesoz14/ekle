"""SIRA5F F1 — KUSUR-62 kalıntı doğrulaması (yalnız test; `src/` değişmez).

`METIN_ALANLARI` kümesinde `ad`, `uyarilar`, `hatalar`, `belge_adi` alanları var. Bu test ONAYLI
modda gerçekten sınırın (500 karakter) ve günlüğün uygulandığını doğrular:

(a) `ek_eslestir` çıktısındaki `eslesmeler[].belge_adi` ≤ 500; `mcp_gunluk.jsonl` satırında alan
    adı `belge_adi` geçer, belge adının METNİ geçmez;
(b) `disa_aktar` çıktısındaki `uyarilar` öğeleri ≤ 500 (gerçek dışa aktarma uyarı üretmezse aynı
    sınır yapay uzun uyarıyla sınanır) ve günlükte `uyarilar` karakter sayısı yazılır, metin yazılmaz;
(c) `cevir` Ollama yokken anlaşılır Türkçe hata verir; çıktıda/günlükte belge metni yoktur.

Yalnız yapay veri; Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

import json
from pathlib import Path

from src.mcp_server import gunluk
from src.models.schemas import ExportResult
from tests.test_mcp_ceviri_disa import _onayla, arac_cagir, arac_json, eslesmis_oturum

SINIR = 500
#: Yapay (uydurma) uzun belge adı: 700 karakteri aşar, gerçek müvekkil verisi DEĞİLDİR.
UZUN_AD = "yapay_uzun_belge_adi_" + "z" * 700 + ".pdf"


def _uzun_adli_belge(oturum) -> str:
    """Eşleşmiş ilk belgenin adını yapay uzun adla değiştirir; eşleşme kimliğini döner."""
    m = oturum.engine.matching.matches[0]
    belge = next(b for b in oturum.engine.documents if b.id == m.document_id)
    belge.original_name = UZUN_AD
    return m.id


def _gunluk_metni(cikti: Path) -> str:
    """Günlük dosyası varsa tüm metni; yoksa boş dizge (hiçbir metin sızmadı sayılır)."""
    yol = gunluk.gunluk_yolu(cikti)
    return yol.read_text(encoding="utf-8") if yol.is_file() else ""


# ------------------------------------------------ (a) ek_eslestir → belge_adi
def test_ek_eslestir_belge_adi_sinirli_ve_metinsiz_gunluk(tmp_path: Path) -> None:
    """Onaylı modda 700 karakterlik belge adı 500'e iner; günlüğe yalnız alan adı yazılır."""
    oturum, server = eslesmis_oturum(tmp_path)
    eslesme_id = _uzun_adli_belge(oturum)
    _onayla(oturum)
    cikti = oturum.engine.output_dir

    veri = arac_json(server, "ek_eslestir")
    satir = next(e for e in veri["eslesmeler"] if e["eslesme_id"] == eslesme_id)
    ad = satir["belge_adi"]
    assert ad, "onaylı modda belge adı verilmeli"
    assert len(ad) <= SINIR, f"belge_adi sınırı aştı: {len(ad)}"
    assert ad.endswith("…"), "kısaltma işareti yok"
    assert UZUN_AD not in json.dumps(veri, ensure_ascii=False), "uzun ad kırpılmadan döndü"

    ham = _gunluk_metni(cikti)
    assert "z" * 100 not in ham, "günlüğe belge adı METNİ yazıldı"
    kayitlar = [k for k in gunluk.satirlar(cikti) if k.get("arac") == "ek_eslestir"]
    assert kayitlar, "ek_eslestir günlüğe yazılmadı"
    alanlar = kayitlar[-1]["alanlar"]
    assert "belge_adi" in alanlar, alanlar
    # Günlükte alan başına TOPLAM karakter sayısı yazılır (eşleşme sayısıyla artabilir);
    # sınır tek tek değerlere uygulanır — burada ölçülen şey yalnız "kayıt yazıldı" bilgisidir.
    assert alanlar["belge_adi"] > 0


# ----------------------------------------------------- (b) disa_aktar → uyarilar
def test_disa_aktar_uyarilar_sinirli(tmp_path: Path, monkeypatch) -> None:
    """`uyarilar` öğeleri 500 karakteri aşmaz; günlükte metin değil karakter sayısı olur."""
    oturum, server = eslesmis_oturum(tmp_path)
    _uzun_adli_belge(oturum)
    _onayla(oturum)
    cikti = oturum.engine.output_dir

    veri = arac_json(server, "disa_aktar", {"mod": "Tek PDF"})
    for uyari in veri.get("uyarilar") or []:
        assert len(uyari) <= SINIR, f"uyarı sınırı aştı: {len(uyari)}"

    if not veri.get("uyarilar"):
        # Gerçek dışa aktarma uyarı üretmedi: aynı sınır yolunu yapay uzun uyarıyla sına.
        uzun_uyari = "Yapay uzun uyarı: " + "u" * 700
        sonuc = ExportResult(
            merged_pdf=tmp_path / "birlesik.pdf",
            separate_files=[],
            total_pages=3,
            warnings=[uzun_uyari],
        )
        monkeypatch.setattr(oturum, "export", lambda mode: sonuc)
        ikinci = arac_json(server, "disa_aktar", {"mod": "Tek PDF"})
        assert ikinci["uyarilar"], ikinci
        assert len(ikinci["uyarilar"][0]) <= SINIR, ikinci["uyarilar"][0][:20]
        assert "u" * 600 not in json.dumps(ikinci, ensure_ascii=False), "uzun uyarı kırpılmadı"

    ham = _gunluk_metni(cikti)
    assert "u" * 600 not in ham and "z" * 100 not in ham, "günlüğe metin sızdı"
    kayitlar = [k for k in gunluk.satirlar(cikti) if k.get("arac") == "disa_aktar"]
    assert kayitlar, "disa_aktar günlüğe yazılmadı"
    alanlar = kayitlar[-1]["alanlar"]
    assert "uyarilar" in alanlar, alanlar
    assert alanlar["uyarilar"] > 0


# --------------------------------------------------------------- (c) cevir hatası
def test_cevir_ollama_yokken_turkce_hata_ve_metin_yok(tmp_path: Path, monkeypatch) -> None:
    """Ollama yokken `cevir` çökmez; çıktıda ve günlükte belge METNİ bulunmaz."""
    from src.ai_local import ollama_client

    oturum, server = eslesmis_oturum(tmp_path)
    _uzun_adli_belge(oturum)
    _onayla(oturum)
    cikti = oturum.engine.output_dir
    monkeypatch.setattr(oturum.engine, "use_llm", True)
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)

    hata, metin = arac_cagir(server, "cevir", {})
    assert hata, metin
    assert "Ollama çalışmıyor ya da kurulu değil" in metin, metin
    assert "z" * 100 not in metin, "belge adı metni istemciye sızdı"
    assert oturum.engine.translations == {}, "başarısız çeviri yazılmamalı"
    assert "z" * 100 not in _gunluk_metni(cikti), "günlüğe metin sızdı"
