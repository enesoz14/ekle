"""MCP onay ve veri azaltma.

(a) onaysızken HİÇBİR araç çıktısında sayfa metni sentinel'i yok; (b) onaylıyken `sayfa_metni`
yalnız istenen sayfaları verir, sayfa başına <=2000 karakter; (c) çıktılarda görsel/base64/bytes
yok; (d) her sayfa_metni çağrısı `mcp_gunluk.jsonl`'e yazılır, günlükte metin YOK; (e) günlük
yazılamazsa metin verilmez. Yalnız yapay veri.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pymupdf

from src.mcp_server import gunluk
from src.session import CaseSession
from tests._session_yardim import dava_kur
from tests.test_mcp_okuma import arac_cagir, sunucu_kur
from tests.test_mcp_onay import dava_ac, gorsel_alan_var_mi, onayla

S1 = "ZORBAUNIKSENTINELBIR"
S2 = "ZORBAUNIKSENTINELIKI"
S3 = "ZORBAUNIKSENTINELUC"
S3_SON = "ZORBAUNIKSENTINELSON"       # 3. sayfanın 2000. karakterinden sonra
SENTINELLER = (S1, S2, S3, S3_SON)


def _sentinelli_pdf(yol: Path) -> Path:
    """3 sayfalı yapay PDF: sayfa başına özgün sözcük; 3. sayfa 2000 karakterden uzun."""
    yol.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as belge:
        for satirlar in (
            [f"KIRA SOZLESMESI {S1}", "Taraflar anlasmistir."],
            [f"EK PROTOKOL {S2}", "Ikinci sayfa icerigi."],
            [f"UZUN SAYFA {S3}"] + [f"UZUN SATIR {i:02d} " + "x" * 40 for i in range(48)]
            + [f"SON {S3_SON}"],
        ):
            sayfa = belge.new_page()
            y = 20
            for satir in satirlar:
                sayfa.insert_text((30, y), satir, fontsize=6)
                y += 8
        belge.save(yol)
    return yol


def _kur(tmp_path: Path):
    """Sentinelli belge eklenmiş, analiz+karar+indeks tamam yapay dava."""
    dilekce, klasor = dava_kur(tmp_path)
    _sentinelli_pdf(klasor / "ozel_sentinel.pdf")
    cikti = tmp_path / "cikti"
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    dava_ac(server, dilekce, klasor, cikti)
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    belge = next(b for b in oturum.engine.documents if b.original_name == "ozel_sentinel.pdf")
    assert belge.page_count == 3 and S1 in belge.pages[0].text and S3_SON in belge.pages[2].text
    return oturum, server, cikti, belge


def _tum_cikti(server, oturum, belge) -> list[str]:
    """Oturumdaki her aracı (yazmalar kuru çalışma) çağırır; ham çıktı + hata metinlerini döner."""
    oturum.match()
    u = oturum.engine.matching.unmatched_documents
    ciktilar: list[str] = []
    cagrilar = [
        ("dilekce_analiz", {}), ("klasor_tara", {}), ("belge_listesi", {}),
        ("sayfa_metni", {"belge_id": belge.id, "sayfalar": [1, 2, 3]}),
        ("ek_eslestir", {}), ("acikta_kalanlar", {}), ("hakem_dosyasi", {}),
        ("veri_gonderme_onayi_iste", {}),
        ("ek_ata", {"ek_no": 1, "belge_id": belge.id}),
        ("ek_belge_degistir", {"ek_no": 1, "belge_no": 1, "yeni_belge": belge.id}),
        ("belge_adi_ver", {"belge_id": belge.id, "ad": "yeni_ad.pdf"}),
        ("cevir", {}), ("disa_aktar", {"mod": "Ayrı"}),
    ]
    assert u is not None
    for ad, arg in cagrilar:
        _, metin = arac_cagir(server, ad, arg)
        ciktilar.append(f"{ad}: {metin}")
    return ciktilar


# ---------------------------------------------------------------- (a) onaysız
def test_onaysiz_hicbir_ciktida_sayfa_metni_yok(tmp_path: Path) -> None:
    oturum, server, cikti, belge = _kur(tmp_path)
    for metin in _tum_cikti(server, oturum, belge):
        for s in SENTINELLER:
            assert s not in metin, f"{s} onaysız çıktıda sızdı: {metin[:300]}"
    # onaysız modda günlüğe metin verilişi de yazılmamış olmalı
    assert not [k for k in gunluk.satirlar(cikti) if k.get("olay") == "metin_gonderildi"]


# ------------------------------------------------------------------ (b) onaylı
def test_onayli_yalniz_istenen_sayfalar_ve_sinir(tmp_path: Path) -> None:
    oturum, server, _, belge = _kur(tmp_path)
    onayla(oturum)
    hata, metin = arac_cagir(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1, 3]})
    assert not hata, metin
    veri = json.loads(metin)
    assert [s["sayfa"] for s in veri["sayfalar"]] == [1, 3]
    ham = json.dumps(veri, ensure_ascii=False)
    assert S1 in ham and S3 in ham
    assert S2 not in ham, "istenmeyen 2. sayfanın metni sızdı"
    for s in veri["sayfalar"]:
        assert len(s["metin"]) <= 2000 and s["karakter"] == len(s["metin"])
    uzun = veri["sayfalar"][1]
    assert uzun["kisaltildi"] is True and uzun["tam_karakter"] > 2000
    assert S3_SON not in ham, "2000 karakter sınırından sonraki metin sızdı"
    assert veri["gonderilen_karakter"] == sum(s["karakter"] for s in veri["sayfalar"])


def test_onayli_tek_sayfa_istegi_digerlerini_vermez(tmp_path: Path) -> None:
    oturum, server, _, belge = _kur(tmp_path)
    onayla(oturum)
    veri = json.loads(arac_cagir(server, "sayfa_metni",
                                 {"belge_id": belge.id, "sayfalar": [2]})[1])
    ham = json.dumps(veri, ensure_ascii=False)
    assert S2 in ham and S1 not in ham and S3 not in ham
    assert len(veri["sayfalar"]) == 1


def test_onayli_diger_araclar_sayfa_govdesi_vermez(tmp_path: Path) -> None:
    """Onaylı modda bile okuma araçları (sayfa_metni hariç) sayfa gövdesi sentinel'i taşımaz."""
    oturum, server, _, belge = _kur(tmp_path)
    onayla(oturum)
    for ad in ("dilekce_analiz", "klasor_tara", "belge_listesi", "ek_eslestir",
               "acikta_kalanlar", "hakem_dosyasi", "veri_gonderme_onayi_iste"):
        hata, metin = arac_cagir(server, ad, {})
        assert not S3_SON in metin and S2 not in metin, f"{ad}: {metin[:300]}"


# ------------------------------------------------- (c) görsel/base64/bytes yok
_BASE64 = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")


def test_ciktilarda_gorsel_base64_bytes_yok(tmp_path: Path) -> None:
    for onayli in (False, True):
        kok = tmp_path / ("onayli" if onayli else "onaysiz")
        oturum, server, _, belge = _kur(kok)
        if onayli:
            onayla(oturum)
        for kayit in _tum_cikti(server, oturum, belge):
            ad, _, metin = kayit.partition(": ")
            assert not _BASE64.search(metin), f"{ad}: base64 benzeri uzun dizi"
            assert "data:image" not in metin and "\\x" not in metin
            assert "b'" not in metin and "bytearray" not in metin
            assert "%PDF" not in metin, f"{ad}: ham PDF baytı"
            try:
                veri = json.loads(metin)
            except ValueError:
                continue                      # hata iletisi (düz metin)
            assert not gorsel_alan_var_mi(veri), f"{ad}: görsel alan"


# ------------------------------------------------------------- (d) günlük
def test_her_sayfa_metni_cagrisi_gunluge_yazilir_metinsiz(tmp_path: Path) -> None:
    oturum, server, cikti, belge = _kur(tmp_path)
    onayla(oturum)
    istekler = [[1], [2, 3], [1, 2, 3]]
    for s in istekler:
        hata, metin = arac_cagir(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": s})
        assert not hata, metin
    satirlar = [k for k in gunluk.satirlar(cikti) if k.get("olay") == "metin_gonderildi"]
    assert len(satirlar) == len(istekler)
    for k, s in zip(satirlar, istekler):
        assert k["belge_id"] == belge.id and k["sayfalar"] == s
        assert isinstance(k["karakter"], int) and k["karakter"] > 0
        assert k["zaman"] and re.match(r"\d{4}-\d{2}-\d{2}T", k["zaman"])
        assert set(k) == {"zaman", "olay", "dava_kimligi", "belge_id", "sayfalar", "karakter",
                          "kisaltildi"}, "günlükte beklenmeyen (metin?) alan var"
    ham = gunluk.gunluk_yolu(cikti).read_text(encoding="utf-8")
    for s in SENTINELLER + ("KIRA", "SOZLESMESI", "UZUN SATIR"):
        assert s not in ham, f"günlükte metin sızıntısı: {s}"


def test_hatali_sayfa_istegi_gunluge_yazmaz(tmp_path: Path) -> None:
    oturum, server, cikti, belge = _kur(tmp_path)
    onayla(oturum)
    hata, _ = arac_cagir(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [99]})
    assert hata
    assert not [k for k in gunluk.satirlar(cikti) if k.get("olay") == "metin_gonderildi"]


# ---------------------------------------------- (e) günlük yazılamıyor → metin yok
def test_gunluk_klasoru_dosya_ise_metin_verilmez(tmp_path: Path) -> None:
    """`_calisma` yerine aynı adlı DOSYA konur (klasör oluşturulamaz) → metin verilmez."""
    oturum, server, cikti, belge = _kur(tmp_path)
    onayla(oturum)
    calisma = cikti / "_calisma"
    if calisma.exists():
        # onay dosyası da burada olabilir: yedekleyip günlük için engel kur
        yedek = tmp_path / "_calisma_yedek"
        shutil.move(str(calisma), str(yedek))
    calisma.write_text("engel", encoding="utf-8")
    try:
        hata, metin = arac_cagir(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1]})
    finally:
        calisma.unlink()
    for s in SENTINELLER:
        assert s not in metin, f"günlük yazılamıyorken metin verildi: {metin[:200]}"
    assert hata and "günlüğü" in metin, metin      # onay hâlâ geçerli; reddin nedeni günlük


def test_gunluk_dosyasi_klasor_ise_metin_verilmez(tmp_path: Path) -> None:
    """`mcp_gunluk.jsonl` yolu klasör olarak işgal edilmiş → yazma OSError → metin verilmez."""
    oturum, server, cikti, belge = _kur(tmp_path)
    onayla(oturum)
    yol = gunluk.gunluk_yolu(cikti)
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.mkdir()
    hata, metin = arac_cagir(server, "sayfa_metni", {"belge_id": belge.id, "sayfalar": [1, 2]})
    assert hata, f"günlük yazılamıyorken hata bekleniyordu: {metin[:200]}"
    assert "günlüğü" in metin
    for s in SENTINELLER:
        assert s not in metin
