"""SIRA4D D5 — `ceviri_geri_al`: istemci (MCP) çevirisini geri alma aracı.

Kurallar: yalnız `model="istemci"` çevirisi kaldırılır (yerel/başka çeviriye dokunulmaz);
veri gönderme onayı ŞARTTIR (onaysız: hata, kuru çalışma dahil); varsayılan kuru çalışmadır;
olmayan çeviri için Türkçe hata; günlüğe yalnız olay adı (`ceviri_geri_alindi`) ve SAYILAR
yazılır (metin yazılmaz). Çıktı yeniden üretilirse "önce Türkçe, sonra orijinal" kuralı korunur;
çeviri kaldırılınca yalnız orijinal kalır.

Yapay dava (`tests/_session_yardim.py`); Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from src import features
from src.mcp_server import gunluk
from src.models.schemas import ExportMode, PageVariant, SessionStage, TranslationResult
from tests.test_mcp_ceviri_disa import _onayla, arac_cagir, arac_json, ceviri_ekle
from tests.test_mcp_ceviri_ver import _sayfalar, _yabanci_oturum


@pytest.fixture(autouse=True)
def yerel_ceviri_kapali(monkeypatch):
    """Gerçek varsayılan: yerel çeviri askıda (conftest test oturumunda bayrağı açar)."""
    monkeypatch.setattr(features, "YEREL_CEVIRI_ETKIN", False)


def _geri_alma_kayitlari(oturum) -> list[dict]:
    """Günlükteki `ceviri_geri_alindi` olay kayıtları."""
    return [k for k in gunluk.satirlar(oturum.engine.output_dir)
            if k.get("olay") == "ceviri_geri_alindi"]


def _ceviri_ver(server, belge, metin: str = "GIZLI CEVIRI METNI") -> dict:
    """Onaylı istemci çevirisi verir (tek sayfa)."""
    return arac_json(server, "ceviri_ver", {
        "belge_id": belge.id, "sayfalar": _sayfalar(1, metin=metin), "onayla": True})


# --------------------------------------------------------------------------- ana akış
def test_ceviri_geri_al_istemci_cevirisini_kaldirir(tmp_path: Path) -> None:
    """ceviri_ver → ceviri_geri_al: çeviri silinir, çıktıda YALNIZ orijinal kalır."""
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    _ceviri_ver(server, belge)
    assert m.id in oturum.engine.translations and m.translate is True

    sonuc = arac_json(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    assert sonuc["uygulandi"] is True and sonuc["dry_run"] is False
    assert sonuc["kaldirilan_ceviri_sayisi"] == 1
    assert sonuc["eslesme_idleri"] == [m.id]
    assert m.id not in oturum.engine.translations
    assert m.translate is False                    # yerel çeviri askıda: çeviri işareti kapanır

    # Çıktı yeniden üretildiğinde ekin tek sayfası ORİJİNAL olur (Türkçe çeviri artık yok).
    cikti = oturum.export(ExportMode.SEPARATE_FOLDER)
    ek1 = [it for it in oturum.engine.plan.items if it.annex_number == 1]
    # Çeviri yokken plan tek varyant üretir (SINGLE = "yalnız orijinal"); TRANSLATION ÖĞESİ YOKTUR.
    assert [it.variant for it in ek1] == [PageVariant.SINGLE]
    assert PageVariant.TRANSLATION not in {it.variant for it in ek1}
    ayri = next(p for p in cikti.separate_files if p.name.startswith("EK-1_"))
    with pymupdf.open(ayri) as pdf:
        metin = " ".join(p.get_text() for p in pdf)
    assert "KIRA" in metin.upper() and "GIZLI CEVIRI METNI" not in metin

    # Bekleyenler listesi çeviriyi yeniden "bekliyor" gösterir.
    satir = arac_json(server, "ceviri_bekleyenler")["belgeler"][0]
    assert satir["cevrilmis"] is False and satir["ceviri_kaynagi"] == "yok"


def test_ceviri_geri_al_exported_asamayi_matched_yapar(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    _ceviri_ver(server, belge)
    oturum.export(ExportMode.SINGLE_MERGED)
    assert oturum.stage is SessionStage.EXPORTED
    sonuc = arac_json(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    assert sonuc["asama"] == SessionStage.MATCHED.value
    assert oturum.stage is SessionStage.MATCHED


# --------------------------------------------------------------------------- onay / kuru çalışma
def test_ceviri_geri_al_onaysiz_hata_ve_kuru_dahil_calismaz(tmp_path: Path) -> None:
    """Onay yokken hata döner; kuru çalışma bile yapılmaz (çeviri yerinde kalır)."""
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    _ceviri_ver(server, belge)
    # Onayı kaldır (kullanıcı verisini geri çekti)
    from src.mcp_server import onay
    motor = oturum.engine
    onay.onay_kaldir(cikti=motor.output_dir,
                     kimlik=onay.dava_kimligi(motor.petition, motor.client_folder))

    hata, metin = arac_cagir(server, "ceviri_geri_al", {"belge_id": belge.id})
    assert hata, metin
    assert "onay" in metin and "ceviri_geri_al" in metin
    assert m.id in oturum.engine.translations     # hiçbir şey değişmedi
    assert _geri_alma_kayitlari(oturum) == []


def test_ceviri_geri_al_kuru_calisma_varsayilan(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    _ceviri_ver(server, belge)
    sonuc = arac_json(server, "ceviri_geri_al", {"belge_id": belge.id})
    assert sonuc["dry_run"] is True and sonuc["uygulandi"] is False
    assert sonuc["onay_bekliyor"] is True and sonuc["kaldirilacak_ceviri_sayisi"] == 1
    assert m.id in oturum.engine.translations     # kuru çalışma değiştirmez
    assert _geri_alma_kayitlari(oturum) == []     # günlüğe de yazılmaz


# --------------------------------------------------------------------------- hatalar
def test_ceviri_geri_al_olmayan_ceviri_turkce_hata(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    hata, metin = arac_cagir(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    assert hata, metin
    assert "istemci çevirisi yok" in metin
    assert _geri_alma_kayitlari(oturum) == []


def test_ceviri_geri_al_yerel_ceviriye_dokunmaz(tmp_path: Path) -> None:
    """`model="istemci"` olmayan (yerel) çeviri korunur; araç Türkçe hata verir."""
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    yerel = TranslationResult(
        document_id=m.document_id, segment_id=m.segment_id, source_language="en",
        target_language="tr", translated_text="YEREL CEVIRI", model="qwen2.5:14b")
    oturum.engine.translations[m.id] = yerel
    hata, metin = arac_cagir(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    assert hata, metin
    assert "yerel" in metin
    assert oturum.engine.translations[m.id] is yerel and yerel.translated_text == "YEREL CEVIRI"

    # İstemci çevirisi de varsa yalnız o kaldırılır (istemci kaydı silinir, yerel kayıt kalır).
    ceviri_ekle(oturum, m, metin="GIZLI CEVIRI METNI")
    # (ceviri_ekle "sahte-model" yazar; istemci işaretiyle değiştir)
    oturum.engine.translations[m.id].model = features.ISTEMCI_MODEL
    sonuc = arac_json(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    assert sonuc["kaldirilan_ceviri_sayisi"] == 1
    assert yerel.model == "qwen2.5:14b"           # yerel nesne değişmedi
    assert m.id not in oturum.engine.translations  # istemci kaydı silindi


# --------------------------------------------------------------------------- günlük
def test_ceviri_geri_al_gunluge_yalniz_olay_ve_sayi_yazar(tmp_path: Path) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    _ceviri_ver(server, belge)
    sonuc = arac_json(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    satirlar = _geri_alma_kayitlari(oturum)
    assert len(satirlar) == 1
    kayit = satirlar[0]
    assert kayit["kaldirilan_ceviri"] == 1 and kayit["sayfalar"] == [1]
    assert "belge_id" in kayit and "dava_kimligi" in kayit
    ham = gunluk.gunluk_yolu(oturum.engine.output_dir).read_text(encoding="utf-8")
    assert "GIZLI CEVIRI METNI" not in ham and "GIZLI CEVIRI METNI" not in json.dumps(
        sonuc, ensure_ascii=False)


def test_ceviri_geri_al_gunluk_yazilamazsa_uygulanmaz(tmp_path: Path, monkeypatch) -> None:
    oturum, server, m, belge = _yabanci_oturum(tmp_path)
    _onayla(oturum)
    _ceviri_ver(server, belge)
    monkeypatch.setattr(gunluk, "ceviri_geri_alma_kaydet", lambda *a, **k: None)
    hata, metin = arac_cagir(server, "ceviri_geri_al", {"belge_id": belge.id, "onayla": True})
    assert hata and "günlüğü yazılamadığı" in metin
    assert m.id in oturum.engine.translations     # günlük yazılamadı → çeviri kaldırılmadı
