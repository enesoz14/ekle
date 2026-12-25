"""04.11.2026 — MCP istemci çevirisi: `ceviri_bekleyenler` ve `ceviri_ver`.

Yerel çeviri ilk sürümde askıdadır (`src/features.py`); istemci kendi yapay zekâsıyla çevirip
`ceviri_ver` ile iletir. Yapay dava (`tests/_session_yardim.py`); Ollama/Tesseract gerekmez.
Bayrak bu dosyada KAPALI çalıştırılır (gerçek varsayılan); ayrıca bayrak AÇIKKEN de çalıştığı sınanır.
"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from src import features
from src.mcp_server import gunluk
from src.models.schemas import ExportMode, PageVariant, SessionStage
from tests.test_mcp_ceviri_disa import (
    _onayla, arac_cagir, arac_json, eslesmis_oturum, ekteki_eslesmeler,
)

GIZLI = "GIZLI TURKCE CEVIRI METNI"


@pytest.fixture(autouse=True)
def yerel_ceviri_kapali(monkeypatch):
    """Gerçek varsayılan: yerel çeviri askıda (conftest test oturumunda bayrağı açar)."""
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", False)


def _yabanci_oturum(tmp_path: Path, sayfa: int = 1):
    """EK-1 belgesi yabancı dilli (en) işaretlenmiş eşleşmiş oturum. `sayfa` > 1: belge sayfa sayısı yapılır."""
    oturum, server = eslesmis_oturum(tmp_path)
    motor = oturum.engine
    m = ekteki_eslesmeler(oturum, 1)[0]
    for b in motor.documents:        # dil algılayıcı yapay dekontu "id" bulabilir: yalnız EK-1 yabancı olsun
        b.language = "tr"
        for seg in b.segments:
            seg.language = "tr"
    belge = motor.doc_by_id(m.document_id)
    belge.language = "en"
    for seg in belge.segments:
        seg.language = "en"
        if sayfa > 1:
            seg.page_end = sayfa - 1
    if sayfa > 1:
        belge.page_count = sayfa
    return oturum, server, m, belge


def _alinan(oturum) -> list[dict]:
    """Günlükteki 'ceviri_alindi' (istemci çevirisi alındı) kayıtları."""
    return [k for k in gunluk.satirlar(oturum.engine.output_dir) if k.get("olay") == "ceviri_alindi"]


def _sayfalar(*numaralar: int, metin: str = GIZLI) -> list[dict]:
    return [{"sayfa": n, "metin": f"{metin} {n}"} for n in numaralar]


# --------------------------------------------------------------------------- ceviri_bekleyenler
def test_bekleyenler_onaysiz_ad_ve_metin_yok(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    metin = json.dumps(arac_json(server, "ceviri_bekleyenler"), ensure_ascii=False)
    sonuc = json.loads(metin)
    assert sonuc["onayli"] is False and sonuc["yerel_ceviri"] is False
    assert sonuc["belge_sayisi"] == 1 and sonuc["bekleyen_sayisi"] == 1
    satir = sonuc["belgeler"][0]
    assert satir["belge_id"] == belge.id and satir["ek_no"] == 1 and satir["belge_no"] == 1
    assert satir["dil"] == "en" and satir["sayfa_sayisi"] == 1 and satir["cevrilmis"] is False
    assert satir["ad"].startswith("belge_") and satir["ad"].endswith(".pdf")
    assert belge.original_name not in metin and "kira_sozlesmesi" not in metin
    assert "kendi yapay zekânızla" in sonuc["mesaj"]


def test_bekleyenler_onayli_gercek_ad_ve_ek_filtresi(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    sonuc = arac_json(server, "ceviri_bekleyenler")
    assert sonuc["onayli"] is True
    assert sonuc["belgeler"][0]["ad"] == belge.original_name
    assert arac_json(server, "ceviri_bekleyenler", {"ek_no": 2})["belge_sayisi"] == 0
    assert all(len(v) <= 500 for v in (satir["ad"] for satir in sonuc["belgeler"]))


def test_bekleyenler_turkce_belge_listelenmez(tmp_path: Path) -> None:
    oturum, server = eslesmis_oturum(tmp_path)
    for b in oturum.engine.documents:
        b.language = "tr"
        for seg in b.segments:
            seg.language = "tr"
    assert arac_json(server, "ceviri_bekleyenler")["belge_sayisi"] == 0


# --------------------------------------------------------------------------- ceviri_ver: kapılar
def test_ceviri_ver_onaysizken_hata(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    hata, metin = arac_cagir(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert hata and "kullanıcı onayı" in metin
    assert m.id not in oturum.engine.translations and GIZLI not in metin


def test_ceviri_ver_uydurma_belge_kimligi_reddedilir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    hata, metin = arac_cagir(server, "ceviri_ver", {"belge_id": "uydurma-kimlik", "sayfalar": _sayfalar(1)})
    assert hata and "Belge bulunamadı" in metin
    hata, metin = arac_cagir(server, "ceviri_ver", {
        "belge_id": belge.id, "alt_belge_id": "uydurma-alt", "sayfalar": _sayfalar(1)})
    assert hata and "alt belge yok" in metin


def test_ceviri_ver_eslesmemis_belge_reddedilir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    fatura = next(b for b in oturum.engine.documents
                  if b.id not in {x.document_id for x in oturum.engine.matching.matches})
    hata, metin = arac_cagir(server, "ceviri_ver", {"belge_id": fatura.id, "sayfalar": _sayfalar(1)})
    assert hata and "hiçbir eke eşleşmemiş" in metin


@pytest.mark.parametrize("sayfalar,parca", [
    ([], "En az bir sayfa"),
    ([{"sayfa": 1}], "biçiminde olmalı"),
    ([{"sayfa": "1", "metin": "x"}], "tam sayı olmalı"),
    ([{"sayfa": 1, "metin": "   "}], "boş olamaz"),
    ([{"sayfa": 1, "metin": "a" * 8001}], "en çok 8000"),
    ([{"sayfa": 1, "metin": "a"}, {"sayfa": 1, "metin": "b"}], "birden çok kez"),
    ([{"sayfa": 7, "metin": "a"}], "aralık dışında"),
    ([{"sayfa": 0, "metin": "a"}], "aralık dışında"),
])
def test_ceviri_ver_girdi_sinirlari(tmp_path: Path, sayfalar, parca) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    hata, metin = arac_cagir(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": sayfalar, "onayla": True})
    assert hata and parca in metin, metin
    assert m.id not in oturum.engine.translations


def test_ceviri_ver_sinir_8000_gecerli_ve_21_sayfa_reddi(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path, sayfa=25)
    _onayla(oturum)
    tam = arac_json(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": [{"sayfa": 1, "metin": "abcdefg " * 999 + "abcdefgh"}]})   # K28: tek kelime ≤300
    assert tam["dry_run"] is True and tam["alinan_karakter"] == 8000
    hata, metin = arac_cagir(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": [{"sayfa": n, "metin": "x"} for n in range(1, 22)]})
    assert hata and "en çok 20 sayfa" in metin


# --------------------------------------------------------------------------- ceviri_ver: kuru / uygulanan
def test_ceviri_ver_kuru_calisma_varsayilan(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    sonuc = arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1)})
    assert sonuc["dry_run"] is True and sonuc["uygulandi"] is False and sonuc["onay_bekliyor"] is True
    assert sonuc["tamamlandi"] is True and sonuc["ceviri_baglandi"] is False
    assert m.id not in oturum.engine.translations and m.translate is False
    assert _alinan(oturum) == []                    # kuru çalışma 'ceviri_alindi' kaydı yazmaz


def test_ceviri_ver_uygulanir_ve_istemci_olarak_isaretlenir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    sonuc = arac_json(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert sonuc["uygulandi"] is True and sonuc["ceviri_baglandi"] is True
    assert sonuc["kaynak"] == "istemci_uretimi" and sonuc["geri_alinabilir"] is False
    assert "geri alınamaz" in sonuc["geri_alma_notu"]
    tr = oturum.engine.translations[m.id]
    assert tr.model == features.ISTEMCI_MODEL and features.istemci_cevirisi_mi(tr)
    assert m.translate is True and Path(tr.pdf_path).is_file()
    with pymupdf.open(tr.pdf_path) as pdf:
        assert GIZLI in " ".join(p.get_text() for p in pdf)
    # Çıktıya metin sızmaz; tüm metin alanları sınırlı
    assert GIZLI not in json.dumps(sonuc, ensure_ascii=False)
    # Günlük: yalnız alan/sayfa/karakter; METİN YOK
    ham = gunluk.gunluk_yolu(oturum.engine.output_dir).read_text(encoding="utf-8")
    assert GIZLI not in ham
    kayit = _alinan(oturum)[-1]
    assert kayit["olay"] == "ceviri_alindi" and kayit["kaynak"] == "istemci_uretimi"
    assert kayit["sayfalar"] == [1] and kayit["karakter"] == len(f"{GIZLI} 1") and kayit["tamamlandi"] is True
    # Bekleyenler artık 'çevrilmiş' der
    satir = arac_json(server, "ceviri_bekleyenler")["belgeler"][0]
    assert satir["cevrilmis"] is True and satir["ceviri_kaynagi"] == "istemci"


def test_ceviri_ver_parca_parca_tamamlanir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path, sayfa=3)
    _onayla(oturum)
    ilk = arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1, 3), "onayla": True})
    assert ilk["tamamlandi"] is False and ilk["eksik_sayfalar"] == [2] and ilk["ceviri_baglandi"] is False
    assert m.id not in oturum.engine.translations
    son = arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(2), "onayla": True})
    assert son["tamamlandi"] is True and son["ceviri_baglandi"] is True
    with pymupdf.open(oturum.engine.translations[m.id].pdf_path) as pdf:
        metin = " ".join(p.get_text() for p in pdf)
    assert metin.index(f"{GIZLI} 1") < metin.index(f"{GIZLI} 2") < metin.index(f"{GIZLI} 3")


def test_ceviri_ver_ciktida_once_turkce_sonra_orijinal(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    sonuc = oturum.export(ExportMode.SEPARATE_FOLDER)
    ek1 = [it for it in oturum.engine.plan.items if it.annex_number == 1]
    assert [it.variant for it in ek1] == [PageVariant.TRANSLATION, PageVariant.ORIGINAL]
    assert not any("yerel çeviri yoktur" in u for u in sonuc.warnings)   # bu belge çevrildi
    ayri = next(p for p in sonuc.separate_files if p.name.startswith("EK-1_"))
    with pymupdf.open(ayri) as pdf:
        ilk, son = pdf[0].get_text(), pdf[len(pdf) - 1].get_text()
    assert "EK-1" in ilk and "TR" in ilk and GIZLI in ilk
    assert "Orijinal" in son and "KIRA" in son.upper()
    # Damga: kırmızı RGB(200,0,0) (proje kuralı) — ilk sayfada kırmızı yazı bulunmalı
    with pymupdf.open(ayri) as pdf:
        renkler = {s["color"] for b in pdf[0].get_text("dict")["blocks"] for l in b.get("lines", [])
                   for s in l["spans"] if "EK-1" in s["text"]}
    assert 0xC80000 in renkler


def test_ceviri_ver_tekrar_cagri_ceviriyi_degistirir(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1, metin="BIRINCI"), "onayla": True})
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1, metin="IKINCI"), "onayla": True})
    assert "IKINCI" in oturum.engine.translations[m.id].translated_text
    assert "BIRINCI" not in oturum.engine.translations[m.id].translated_text


def test_ceviri_ver_exported_asamayi_matched_yapar(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    oturum.export(ExportMode.SINGLE_MERGED)
    assert oturum.stage is SessionStage.EXPORTED
    arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert oturum.stage is SessionStage.MATCHED


def test_ceviri_ver_gunluk_yazilamazsa_uygulanmaz(tmp_path: Path, monkeypatch) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    monkeypatch.setattr(gunluk, "ceviri_kaydet", lambda *a, **k: None)
    hata, metin = arac_cagir(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert hata and "günlüğü yazılamadığı" in metin
    assert m.id not in oturum.engine.translations


# --------------------------------------------------------------------------- cevir (yerel) yönlendirmesi
def test_cevir_bayrak_kapaliyken_yerel_model_calistirmaz(tmp_path: Path, monkeypatch) -> None:
    from src.ai_local import ollama_client

    oturum, server, m, belge = _yabanci_oturum(tmp_path)

    def yasak(*a, **k):
        raise AssertionError("yerel model çağrılmamalı")

    monkeypatch.setattr(ollama_client, "generate", yasak, raising=False)
    monkeypatch.setattr(ollama_client, "is_available", yasak)
    monkeypatch.setattr(oturum, "translate", yasak)
    sonuc = arac_json(server, "cevir", {})
    assert sonuc["uygulandi"] is False and sonuc["yerel_ceviri"] is False
    assert "ceviri_bekleyenler → sayfa_metni → ceviri_ver" in sonuc["mesaj"]
    assert "Bu sürümde yerel çeviri yok" in sonuc["mesaj"]


def test_bayrak_aciksa_ceviri_ver_de_calisir(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", True)
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    sonuc = arac_json(server, "ceviri_ver", {"belge_id": belge.id, "sayfalar": _sayfalar(1), "onayla": True})
    assert sonuc["ceviri_baglandi"] is True
    assert oturum.engine.translations[m.id].model == features.ISTEMCI_MODEL
