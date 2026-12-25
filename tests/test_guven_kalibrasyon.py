"""Güven etiketi kalibrasyonu: "Kesin" gerçekten kesin mi?

Yapay davalar (`tools/olc_kalibrasyon.py`, sabit tohum, Ollama kapalı, OCR kapalı) üzerinde 300+ eşleşme ölçülür;
doğruluk üretim bilgisinden (gerçek ek no -> dosya/sayfa aralığı) belirlenir, etiket `src.ui.style` ile aynen verilir.

* "Kesin" doğruluğu >= %98 ASSERT edilir (tutmazsa test KALIR; xfail yok, sonuç BULGU olarak raporlanır).
* "Muhtemel" / "Kontrol edin" hata oranları yalnız RAPORLANIR (`pytest -rP` ile görünür, record_property'ye yazılır).
  Öneri (ölçüm sonrası gerçekçi üst sınırlar, bkz. rapor): Muhtemel hata <= %15, Kontrol edin hata <= %30.
"""
from __future__ import annotations

import time

import pytest

from tools import olc_kalibrasyon as k

KESIN_HEDEF = 98.0
MIN_ESLESME = 300
SURE_SINIRI_SN = 60.0      # işlemci süresi: bilgisayarın o anki yoğunluğundan etkilenmez


@pytest.fixture(scope="module")
def olcum():
    t0 = time.process_time()
    r = k.olc(tohum=k.TOHUM, olcek=1.0)
    r["toplam_sure"] = time.process_time() - t0
    return r


def test_uretim_belirlenimli():
    """Aynı tohum -> aynı yapay davalar (paragraflar, dosya adları, cevap anahtarı)."""
    a, b = k.uret_davalar(k.TOHUM, 0.3), k.uret_davalar(k.TOHUM, 0.3)
    assert [(d.ad, d.paras, [x.ad for x in d.dosyalar], d.gercek) for d in a] == \
           [(d.ad, d.paras, [x.ad for x in d.dosyalar], d.gercek) for d in b]
    assert {d.senaryo for d in a} >= {"dosya_adinda_ek_no", "belge_icinde_ek_no", "bilesik_pdf", "yabanci_dil",
                                      "taranmis_ocrsiz", "benzer_fatura_dekont", "belgesi_eksik_tuzak"}


def test_olcum_kapsami_ve_sure(olcum):
    oz = olcum["ozet"]
    assert oz["toplam_eslesme"] >= MIN_ESLESME, oz["toplam_eslesme"]
    assert olcum["toplam_sure"] < SURE_SINIRI_SN, f"{olcum['toplam_sure']:.1f} sn"
    for e in k.ETIKETLER:                       # her etiketten örnek olmalı (kalibrasyon anlamlı olsun)
        assert oz["etiket"][e]["n"] > 0, e


def test_kesin_dogrulugu(olcum):
    oz = olcum["ozet"]
    kesin = oz["etiket"]["Kesin"]
    print("\n" + k.tablo(oz) + "\n" + k.senaryo_tablosu(oz) + "\n" + "\n".join(k.bulgular(oz)))
    assert kesin["dogruluk_yuzde"] >= KESIN_HEDEF, (
        f"BULGU: 'Kesin' doğruluğu %{kesin['dogruluk_yuzde']} < %{KESIN_HEDEF:g} "
        f"(n={kesin['n']}, yanlış={kesin['yanlis']}); " + " | ".join(k.bulgular(oz)[1:6]))


def test_muhtemel_ve_kontrol_edin_raporu(olcum, record_property):
    """Assert yok (yalnız bütünlük): oranlar rapora yazılır."""
    oz = olcum["ozet"]
    for e in ("Muhtemel", "Kontrol edin"):
        v = oz["etiket"][e]
        record_property(f"hata_yuzde_{e.replace(' ', '_')}", f"{v['hata_yuzde']} (n={v['n']}, yanlış={v['yanlis']})")
        print(f"\n{e}: n={v['n']} doğru={v['dogru']} yanlış={v['yanlis']} hata=%{v['hata_yuzde']}")
        assert v["dogru"] + v["yanlis"] == v["n"]
