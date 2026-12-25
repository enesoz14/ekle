"""F5 (KUSUR-23) — EKLE'nin kendi çıktı ağacı indekslenmemeli.

Varsayılan çıktı `dilekçe klasörü\\EKLE_Cikti` müvekkil klasörünün İÇİNDE kalabiliyor; oradaki
önceki oturum çıktıları (`EKLE_Cikti\\_calisma\\pdf\\...`) bir sonraki analizde belge olarak
indekslenip "açıkta kalan belge" gibi görünüyordu. Testler yapay dava kullanır
(`tests/_session_yardim.py`); Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`).
"""

from __future__ import annotations

from pathlib import Path

from src.ui.controller import EkleController
from tests._session_yardim import belge_pdf, dava_kur, dilekce_yaz


def _denetleyici(dilekce: Path, klasor: Path, cikti: Path) -> EkleController:
    """Arayüzün dosya seçiminde yaptığı gibi denetleyici alanlarını doldurur."""
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder = dilekce, klasor
    ctl.output_dir = cikti
    return ctl


def _belgeler(ctl: EkleController) -> list[str]:
    """Analiz + kararlar + indeksleme/eşleştirme (gerçek yol, canlı çağrı yok)."""
    ctl.run_analysis(lambda tur, baglam: False)
    return [d.original_name for d in ctl.documents]


def _onceki_cikti(cikti: Path) -> Path:
    """Önceki oturumdan kalmış çıktı PDF'i (çıktı klasörü müvekkil klasörünün içinde)."""
    return belge_pdf(Path(cikti) / "_calisma" / "pdf" / "eski_cikti.pdf",
                     ["ONCEKI OTURUM CIKTISI", "Bu dosya indekslenmemeli."])


# --------------------------------------------------------------------------- #
# 1) Çıktı klasörü müvekkil klasörünün içinde → belge sayısı değişmemeli
# --------------------------------------------------------------------------- #
def test_cikti_klasoru_icerdeyse_belge_sayisi_ayni(tmp_path: Path) -> None:
    icerde, disarda = tmp_path / "icerde", tmp_path / "disarda"

    d1, k1 = dava_kur(icerde)
    cikti1 = k1 / "EKLE_Cikti"                    # müvekkil klasörünün İÇİNDE
    _onceki_cikti(cikti1)
    adlar1 = _belgeler(_denetleyici(d1, k1, cikti1))

    d2, k2 = dava_kur(disarda)
    adlar2 = _belgeler(_denetleyici(d2, k2, disarda / "cikti"))   # klasör DIŞINDA

    assert "eski_cikti.pdf" not in adlar1
    assert sorted(adlar1) == sorted(adlar2)
    assert len(adlar1) == 4                        # 4 yapay belge, çıktı PDF'i sayılmaz


def test_cikti_pdf_i_eslesmeye_girmez(tmp_path: Path) -> None:
    """Çıktı ağacındaki PDF eşleşme/açıkta kalan listelerine de düşmemeli."""
    kok = tmp_path / "eslesme"
    dilekce, klasor = dava_kur(kok)
    cikti = klasor / "EKLE_Cikti"
    _onceki_cikti(cikti)

    ctl = _denetleyici(dilekce, klasor, cikti)
    rapor = ctl.run_analysis(lambda tur, baglam: False)

    adlar = {d.original_name for d in ctl.documents}
    assert "eski_cikti.pdf" not in adlar
    assert all(u.filename != "eski_cikti.pdf" for u in rapor.unmatched_documents)
    assert all(ctl.doc_by_id(u.document_id).original_name != "eski_cikti.pdf"
               for u in rapor.unmatched_documents)


# --------------------------------------------------------------------------- #
# 2) Büyük/küçük harf farkı: EKLE_CIKTI
# --------------------------------------------------------------------------- #
def test_buyuk_harfli_cikti_klasoru_de_haric(tmp_path: Path) -> None:
    kok = tmp_path / "buyukharf"
    dilekce, klasor = dava_kur(kok)
    cikti = klasor / "EKLE_CIKTI"                  # çıktı klasörü büyük harfle (başka oturum)
    _onceki_cikti(cikti)

    # Denetleyicinin output_dir'i farklı: hariç tutma (2) kuralı klasör adından çalışmalı
    adlar = _belgeler(_denetleyici(dilekce, klasor, tmp_path / "baska_cikti"))

    assert "eski_cikti.pdf" not in adlar
    assert len(adlar) == 4


# --------------------------------------------------------------------------- #
# 3) Benzer adlı klasör HARİÇ TUTULMAZ
# --------------------------------------------------------------------------- #
def test_benzer_adli_klasor_haric_tutulmaz(tmp_path: Path) -> None:
    kok = tmp_path / "benzer"
    dilekce, klasor = dava_kur(kok)
    eski = klasor / "EKLE_Cikti_eski_belgeler"     # adı TAM "EKLE_Cikti" değil
    belge_pdf(eski / "eski_belge.pdf", ["ESKI BELGE", "Bu belge indekslenmeli."])

    adlar = _belgeler(_denetleyici(dilekce, klasor, tmp_path / "cikti"))

    assert "eski_belge.pdf" in adlar
    assert len(adlar) == 5


# --------------------------------------------------------------------------- #
# 4) Aynı klasördeki diğer belgeler ve dilekçe davranışı etkilenmez
# --------------------------------------------------------------------------- #
def test_ayni_klasordeki_belgeler_etkilenmez(tmp_path: Path) -> None:
    kok = tmp_path / "ayni"
    dilekce, klasor = dava_kur(kok)
    cikti = klasor / "EKLE_Cikti"
    _onceki_cikti(cikti)

    adlar = _belgeler(_denetleyici(dilekce, klasor, cikti))

    for ad in ("kira_sozlesmesi.pdf", "banka_dekontu.pdf", "irsaliye.pdf", "fatura.pdf"):
        assert ad in adlar


# --------------------------------------------------------------------------- #
# 5) KUSUR-25: çıktı klasörü müvekkil klasörüne EŞİT → tüm belgeler dışlanmamalı
# --------------------------------------------------------------------------- #
def test_cikti_muvekkil_klasoru_ise_belgeler_kaybolmaz(tmp_path: Path) -> None:
    """Çıktı klasörü olarak müvekkil klasörünün kendisi seçilirse hiçbir belge dışlanmaz.

    Arayüzde kullanıcı çıktı klasörüne müvekkil klasörünü gösterip "Analiz Et"e basınca
    liste sessizce 0 belgeye düşüyordu (KUSUR-25)."""
    icerde, disarda = tmp_path / "esit_icerde", tmp_path / "esit_disarda"

    d1, k1 = dava_kur(icerde)
    ctl1 = _denetleyici(d1, k1, k1)              # çıktı = müvekkil klasörü
    adlar1 = _belgeler(ctl1)

    d2, k2 = dava_kur(disarda)
    adlar2 = _belgeler(_denetleyici(d2, k2, disarda / "cikti"))   # çıktı klasör DIŞINDA

    assert sorted(adlar1) == sorted(adlar2)
    assert len(adlar1) == 4
    # belgeler duruyor; yalnız "çıktı = müvekkil klasörü" uyarısı var (KUSUR-27)
    assert len(ctl1.warnings) == 1 and "aynı" in ctl1.warnings[0]


def test_cikti_musteri_klasoru_onceki_cikti_dislanir(tmp_path: Path) -> None:
    """KUSUR-27: çıktı = müvekkil klasörü iken önceki çıktı kalıpları belge sayılmaz."""
    dilekce, klasor = dava_kur(tmp_path / "k27")
    belge_pdf(klasor / "UYAP_Ekler" / "EK-1_x.pdf", ["ESKI", "cikti"])
    belge_pdf(klasor / "Dilekce_Ekleri.pdf", ["ESKI", "birlesik"])
    (klasor / f"{dilekce.stem}_guncel{dilekce.suffix}").write_bytes(dilekce.read_bytes())
    ctl = _denetleyici(dilekce, klasor, klasor)

    adlar = _belgeler(ctl)

    assert len(adlar) == 4
    assert not any(a.startswith(("EK-1_x", "Dilekce_Ekleri")) or a.endswith("_guncel.docx")
                   for a in adlar)


# --------------------------------------------------------------------------- #
# 6) KUSUR-25: çıktı klasörü müvekkil klasörünün ÜST klasörü → aynı sonuç
# --------------------------------------------------------------------------- #
def test_cikti_ust_klasor_ise_belgeler_kaybolmaz(tmp_path: Path) -> None:
    kok = tmp_path / "ust"
    dilekce, klasor = dava_kur(kok)              # dilekçe + gelen/ aynı üst klasörde
    ctl = _denetleyici(dilekce, klasor, kok)     # çıktı = müvekkil klasörünün üstü

    adlar = _belgeler(ctl)

    assert len(adlar) == 4
    assert ctl.warnings == []


# --------------------------------------------------------------------------- #
# 7) KUSUR-25: müvekkil yolunun ÜST bileşeninde "EKLE_Cikti" → ad kuralı saymaz
# --------------------------------------------------------------------------- #
def test_ust_bilesen_ekle_cikti_belgeleri_dislemez(tmp_path: Path) -> None:
    kok = tmp_path / "EKLE_Cikti" / "dava"       # üst klasör adı "EKLE_Cikti"
    dilekce, klasor = dava_kur(kok)
    ctl = _denetleyici(dilekce, klasor, tmp_path / "baska_cikti")

    adlar = _belgeler(ctl)

    assert len(adlar) == 4
    assert ctl.warnings == []


# --------------------------------------------------------------------------- #
# 8) KUSUR-25: çıktı = müvekkil/alt (adı EKLE_Cikti olmayan ALT klasör) → alt ağaç hariç
# --------------------------------------------------------------------------- #
def test_alt_cikti_agaci_haric_tutulur(tmp_path: Path) -> None:
    kok = tmp_path / "altcikti"
    dilekce, klasor = dava_kur(kok)
    cikti = klasor / "alt"                       # müvekkil klasörünün KESİN İÇİNDE
    _onceki_cikti(cikti)                         # alt ağaçtaki eski çıktı PDF'i

    adlar = _belgeler(_denetleyici(dilekce, klasor, cikti))

    assert "eski_cikti.pdf" not in adlar
    assert len(adlar) == 4


# --------------------------------------------------------------------------- #
# 9) KUSUR-25(c): hariç tutma her şeyi dışlarsa sessiz kalmamalı (uyarı)
# --------------------------------------------------------------------------- #
def test_hepsi_dislaniyorsa_uyari_verilir(tmp_path: Path) -> None:
    """Müvekkil klasöründe yalnız EKLE_Cikti ağacı varsa 0 belge kalır: kullanıcı uyarılmalı."""
    kok = tmp_path / "uyari"
    dilekce = dilekce_yaz(kok)
    klasor = kok / "gelen"
    _onceki_cikti(klasor / "EKLE_Cikti")         # klasörün TEK içeriği çıktı ağacı
    ctl = _denetleyici(dilekce, klasor, tmp_path / "baska_cikti")

    adlar = _belgeler(ctl)

    assert adlar == []                           # dışlamasız listeye sessizce dönülmez
    assert ctl.warnings                          # ama kullanıcıya uyarı gösterilir
    assert any("Ek belge bulunamadı" in u or "dışlandı" in u for u in ctl.warnings)
