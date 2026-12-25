"""MCP `klasor_tara` arka plan taraması + `tarama_durumu` (gerçek ortamda dakikalarca süren
senkron indeksleme istemci zaman aşımına takılıyordu) ve `disa_aktar`/`delil_tablosu_ekle`
"çıkarılacak ek yok" uyarıları.

Yapay dava; indeksleme `pipeline.index_client_folder` mock'uyla yavaşlatılır/başarısızlaştırılır.
Ollama/Tesseract gerekmez. Gerçek müvekkil verisi yok.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from src import pipeline
from src.mcp_server import onay
from src.session import CaseSession
from tests._session_yardim import dava_kur
from tests.test_mcp_okuma import arac_cagir, arac_hatasi, arac_json, sunucu_kur

GERCEK_ADLAR = ("kira_sozlesmesi", "banka_dekontu", "irsaliye", "fatura")


def _hazir(tmp_path: Path, monkeypatch):
    """Dava açık + kararlar verilmiş (DECIDED) sunucu; onay YOK."""
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    oturum = CaseSession(use_llm=False, ocr=False)
    server = sunucu_kur(oturum)
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor),
                                  "cikti": str(tmp_path / "cikti")})
    arac_json(server, "dilekce_analiz")
    arac_json(server, "kararlari_tamamla", {"onayla": True})
    return server, oturum


class _YavasIndeks:
    """`index_client_folder` yerine geçen sahte: kapı açılana dek bekler, ilerleme bildirir."""

    def __init__(self, gercek, hata: str | None = None) -> None:
        self.gercek = gercek
        self.hata = hata
        self.kapi = threading.Event()
        self.basladi = threading.Event()
        self.cagri = 0

    def __call__(self, *a, progress=None, **k):
        self.cagri += 1
        if progress:
            progress(1, 4, "kira_sozlesmesi.pdf")      # gerçek ad ilerlemeye SIZMAMALI
        self.basladi.set()
        assert self.kapi.wait(30), "test kapıyı açmadı"
        if self.hata:
            raise ValueError(self.hata)
        return self.gercek(*a, progress=progress, **k)


def test_klasor_tara_taraniyor_sonra_tarama_durumu_tam_sonuc(tmp_path, monkeypatch) -> None:
    server, oturum = _hazir(tmp_path, monkeypatch)
    sahte = _YavasIndeks(pipeline.index_client_folder)
    monkeypatch.setattr(pipeline, "index_client_folder", sahte)

    ilk = arac_json(server, "klasor_tara", {"bekle_sn": 0})
    assert ilk["durum"] == "taraniyor"
    assert sahte.basladi.wait(10)
    ilk = arac_json(server, "tarama_durumu", {"bekle_sn": 0})
    assert ilk["durum"] == "taraniyor"
    assert ilk["ilerleme"]["islenen"] == 1 and ilk["ilerleme"]["toplam"] == 4
    assert ilk["ilerleme"]["yuzde"] == 25

    # ikinci klasor_tara taramayı yeniden başlatmaz
    ikinci = arac_json(server, "klasor_tara", {"bekle_sn": 0})
    assert ikinci["durum"] == "taraniyor"
    assert sahte.cagri == 1

    # tarama sürerken başka araç Türkçe hata verir (CaseSession iş parçacığı güvenli değil)
    for arac in ("belge_listesi", "dilekce_analiz", "ek_eslestir"):
        assert "Tarama sürüyor, tarama_durumu ile bekleyin" in arac_hatasi(server, arac)
    # dava_ac de taramayı bozamaz
    assert "Tarama sürüyor" in arac_hatasi(server, "dava_ac", {"dilekce": str(tmp_path / "dilekce.docx"),
                                                                "klasor": str(tmp_path / "gelen")})

    sahte.kapi.set()
    tam = arac_json(server, "tarama_durumu", {"bekle_sn": 30})
    assert "durum" not in tam
    assert tam["belge_sayisi"] == 4 and len(tam["belgeler"]) == 4
    assert tam["asama"] == "indexed"
    assert sahte.cagri == 1
    # bitince normal araçlar yeniden çalışır; klasor_tara bugünkü tam çıktıyı hemen döner
    assert arac_json(server, "belge_listesi")["belge_sayisi"] == 4
    assert arac_json(server, "klasor_tara")["belge_sayisi"] == 4
    assert arac_json(server, "tarama_durumu")["belge_sayisi"] == 4


def test_onaysiz_modda_cikti_dosya_adi_icermez(tmp_path, monkeypatch) -> None:
    server, _ = _hazir(tmp_path, monkeypatch)
    sahte = _YavasIndeks(pipeline.index_client_folder)
    monkeypatch.setattr(pipeline, "index_client_folder", sahte)

    _, taraniyor = arac_cagir(server, "klasor_tara", {"bekle_sn": 0})
    assert sahte.basladi.wait(10)
    _, ilerleme = arac_cagir(server, "tarama_durumu", {"bekle_sn": 0})
    sahte.kapi.set()
    _, tam = arac_cagir(server, "tarama_durumu", {"bekle_sn": 30})
    for metin in (taraniyor, ilerleme, tam):
        for ad in GERCEK_ADLAR:
            assert ad not in metin, metin
    assert json.loads(tam)["belgeler"][0]["ad"].startswith("belge_001")


def test_varsayilan_bekleme_icinde_biten_tarama_senkron_gibi_tam_sonuc(tmp_path, monkeypatch) -> None:
    server, _ = _hazir(tmp_path, monkeypatch)
    sonuc = arac_json(server, "klasor_tara")          # bekle_sn verilmedi (varsayılan 20)
    assert sonuc["belge_sayisi"] == 4 and "durum" not in sonuc
    # sınır dışı bekle_sn güvenle kısılır
    assert arac_json(server, "klasor_tara", {"bekle_sn": 9999})["belge_sayisi"] == 4
    assert arac_json(server, "klasor_tara", {"bekle_sn": -5})["belge_sayisi"] == 4


def test_tarama_hatasi_turkce_hata_olarak_doner(tmp_path, monkeypatch) -> None:
    server, oturum = _hazir(tmp_path, monkeypatch)
    sahte = _YavasIndeks(pipeline.index_client_folder, hata="Klasör okunamadı (yapay hata).")
    monkeypatch.setattr(pipeline, "index_client_folder", sahte)

    assert arac_json(server, "klasor_tara", {"bekle_sn": 0})["durum"] == "taraniyor"
    assert sahte.basladi.wait(10)
    sahte.kapi.set()
    assert "Klasör okunamadı (yapay hata)." in arac_hatasi(server, "tarama_durumu", {"bekle_sn": 30})
    # hata bir kez bildirilir; sonrasında araçlar kilitli kalmaz, tarama yeniden denenebilir
    assert oturum.stage.value == "decided"
    assert "çalışan bir tarama yok" in arac_json(server, "tarama_durumu")["mesaj"].lower() \
        or arac_json(server, "tarama_durumu")["durum"] == "baslamadi"
    monkeypatch.setattr(pipeline, "index_client_folder", sahte.gercek)
    assert arac_json(server, "klasor_tara")["belge_sayisi"] == 4


def test_tarama_durumu_taramasiz_baslamadi(tmp_path, monkeypatch) -> None:
    server, _ = _hazir(tmp_path, monkeypatch)
    assert arac_json(server, "tarama_durumu")["durum"] == "baslamadi"


def test_klasor_tara_kararlar_verilmeden_hata(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)
    dilekce, klasor = dava_kur(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor)})
    assert "dilekce_analiz" in arac_hatasi(server, "klasor_tara")


# ----------------------------------------------------------- 0 ek: disa_aktar / delil_tablosu_ekle
def _eksiz_dava(tmp_path: Path, monkeypatch):
    """Dilekçede hiç ek atfı yok → eşleşen ek/sayfa yok."""
    from scripts.sentetik import dilekce as dk
    from tests._session_yardim import klasor_yaz

    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)
    dilekce = dk.write_docx([
        "17. ASİYE TİCARET MAHKEMESİ'NE",
        "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
        "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
        "AÇIKLAMALAR",
        "Taraflar arasındaki uyuşmazlık sözleşmeden kaynaklanmaktadır.",
        "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
    ], tmp_path / "dilekce_eksiz.docx")
    klasor = klasor_yaz(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor),
                                  "cikti": str(tmp_path / "cikti")})
    return server


def test_disa_aktar_ek_yokken_tamamlandi_demez(tmp_path, monkeypatch) -> None:
    server = _eksiz_dava(tmp_path, monkeypatch)
    arac_json(server, "dilekce_analiz")
    arac_json(server, "kararlari_tamamla", {"onayla": True})
    arac_json(server, "klasor_tara")
    arac_json(server, "ek_eslestir")
    hata, metin = arac_cagir(server, "disa_aktar", {"mod": "Tek PDF"})
    if hata:        # motor 0 ekte kendi Türkçe hatasını veriyorsa 'tamamlandı' denmemiştir
        assert "tamamland" not in metin.lower().replace("tamamlanamad", "")
        return
    sonuc = json.loads(metin)
    assert sonuc["uyari"].startswith("Çıkarılacak ek yok")
    assert sonuc["uygulandi"] is False and sonuc["tamamlandi"] is False
    assert "tamamlandı" not in sonuc["mesaj"]
    assert sonuc["ayri_dosyalar"] == [] and sonuc["birlesik_pdf"] is None
    assert "birlesik_pdf" in sonuc and "uyap_dosyalari" in sonuc       # mevcut alanlar korunur


def test_delil_tablosu_ekle_ek_yokken_uyari(tmp_path, monkeypatch) -> None:
    server = _eksiz_dava(tmp_path, monkeypatch)
    arac_json(server, "dilekce_analiz")
    sonuc = arac_json(server, "delil_tablosu_ekle", {"onayla": True})
    if sonuc.get("tablo_var"):
        pytest.skip("yapay dilekçede tablo zaten algılandı")
    assert sonuc["uyari"].startswith("Çıkarılacak ek yok")
    assert sonuc["satir_sayisi"] == 0
