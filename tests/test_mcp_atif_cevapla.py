"""GÖREV B1 — MCP `atif_cevapla`: soru bekleyen şüpheli/aday atıfları MCP'den yanıtlama.

Masaüstündeki "evet ek / hayır" cevabıyla AYNI fonksiyonlar çalışır (`EkleController.apply_atif_cevaplari` →
`_yeniden_analiz` / `_oneriyi_yenile` → `refresh_numbering_fix`). Yapay dilekçe; Ollama/Tesseract gerekmez.
Onay kaydı `tests/conftest.py` içindeki geçici klasöre yazılır (kullanıcı profiline dokunulmaz).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest

from scripts.sentetik import dilekce as dk
from src.mcp_server import onay
from src.parsers import petition_analyzer as pa
from src.session import CaseSession
from tests._session_yardim import klasor_yaz
from tests.test_mcp_okuma import arac_cagir, arac_hatasi, arac_json, sunucu_kur

#: EK-4 şüpheli (önceki dilekçenin eki olabilir), EK_5 aday (işaretsiz); ekler 6 ve 7 → öneri iki soruya da bağlı.
IKI_SORU = ["Davalının Ek-4 olarak sunduğu belge sahtedir.", "Dekont EK_5 ile ispatlanmıştır.",
            "Kira bedeli ödenmiştir (EK-6).", "Dekont (EK-7) sunulmuştur."]
#: Yalnız şüpheli atıf var (önceki dilekçe 3 ek sundu).
BIR_SORU = ["Davalının Ek-4 olarak sunduğu belge sahtedir.", "Kira bedeli ödenmiştir (EK-6).",
            "Dekont (EK-7) sunulmuştur."]


def _kur(tmp_path: Path, paras, onayli: bool = True, n: int = 3):
    pet = dk.write_docx(paras, tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.engine.onceki_son_ek_no = n
    sunucu = sunucu_kur(oturum)
    arac_json(sunucu, "dava_ac", {"dilekce": str(pet), "klasor": str(klasor_yaz(tmp_path)),
                                  "cikti": str(tmp_path / "cikti")})
    if onayli:
        motor = oturum.engine
        onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder), onay.metin_surumu(oturum))
    analiz = arac_json(sunucu, "dilekce_analiz")
    return oturum, sunucu, analiz


def _oneri(analiz: dict):
    o = analiz.get("oneri_duzeltme")
    return None if o is None else {int(k): v for k, v in o["esleme"].items() if int(k) != v}


def _kimlikler(analiz: dict) -> dict:
    return {s["tur"]: s["kimlik"] for s in analiz["bekleyen_sorular"]}


# --------------------------------------------------------------------------- bekleyen soruların listesi
def test_bekleyen_sorular_listelenir_konum_ve_baglamla(tmp_path: Path) -> None:
    _, _, analiz = _kur(tmp_path, IKI_SORU)
    assert analiz["bekleyen_soru_sayisi"] == 2
    ks = {s["tur"]: s for s in analiz["bekleyen_sorular"]}
    assert ks["supheli"]["kimlik"] == "S1.1" and ks["supheli"]["paragraf"] == 1
    assert ks["supheli"]["ek_nolar"] == [4] and "sahte" in ks["supheli"]["baglam"]
    assert ks["aday"]["kimlik"].startswith("A2.") and ks["aday"]["paragraf"] == 2
    assert ks["aday"]["ek_nolar"] == [5] and "Dekont" in ks["aday"]["baglam"]
    # yabanci_atiflar / aday_atiflar öğeleri de aynı kimliği taşır
    assert analiz["yabanci_atiflar"][0]["kimlik"] == "S1.1"
    assert analiz["aday_atiflar"][0]["kimlik"] == ks["aday"]["kimlik"]
    assert analiz["oneri_duzeltme"] is None             # iki soru da öneriyi askıda tutuyor


def test_onaysiz_modda_soru_metni_yok_ama_sayi_var(tmp_path: Path) -> None:
    _, sunucu, analiz = _kur(tmp_path, IKI_SORU, onayli=False)
    assert analiz["bekleyen_sorular"] == [] and analiz["bekleyen_soru_sayisi"] == 2
    mesaj = arac_hatasi(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": False}], "onayla": True})
    assert "onay" in mesaj.lower()


# --------------------------------------------------------------------------- cevap işleme
def test_hayir_cevabi_oneriyi_acar_masaustuyle_ayni(tmp_path: Path) -> None:
    oturum, sunucu, analiz = _kur(tmp_path / "mcp", BIR_SORU)
    assert analiz["oneri_duzeltme"] is None
    kuru = arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": False}]})
    assert kuru["dry_run"] is True and kuru["uygulandi"] is False
    assert oturum.engine.cevaplanan_atiflar == set()            # kuru çalışma oturumu değiştirmez
    assert oturum.engine.original_analysis.proposed_fix is None
    sonuc = arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": False}], "onayla": True})
    assert sonuc["uygulandi"] is True and sonuc["bekleyen_soru_sayisi"] == 0 and sonuc["bekleyen_sorular"] == []
    assert _oneri(sonuc) == {6: 4, 7: 5} and sonuc["oneri_askida"] is False
    assert kuru["oneri_duzeltme"] == sonuc["oneri_duzeltme"]   # kuru çalışma sonucu önceden gösterir

    # masaüstü: aynı dilekçe, aynı cevap
    pet = dk.write_docx(BIR_SORU, tmp_path / "ma" / "d.docx")
    from src.ui.controller import EkleController
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path / "ma"), tmp_path / "ma" / "cikti"
    ctl.onceki_son_ek_no = 3
    ctl.analyze_petition()
    ctl.apply_foreign_answer(set())
    assert {k: v for k, v in ctl.original_analysis.proposed_fix.mapping.items() if k != v} == _oneri(sonuc)
    assert ctl.cevaplanan_atiflar == oturum.engine.cevaplanan_atiflar

    # numaralari_duzelt artık askıda değil; öneriyi uygular
    duzelt = arac_json(sunucu, "numaralari_duzelt", {"onayla": True})
    assert duzelt["uygulandi"] is True and "oneri_askida" not in duzelt


def test_evet_cevabi_dilekceyi_yeniden_analiz_eder(tmp_path: Path) -> None:
    oturum, sunucu, _ = _kur(tmp_path / "mcp", BIR_SORU)
    sonuc = arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": True}], "onayla": True})
    assert sonuc["ek_nolar"] == [4, 6, 7] and sonuc["ek_olarak_eklenen_sayisi"] == 1
    assert _oneri(sonuc) == {6: 5, 7: 6}
    assert oturum.engine.include_foreign == {(0, 0)}
    # masaüstü karşılığı
    pet = dk.write_docx(BIR_SORU, tmp_path / "ma" / "d.docx")
    from src.ui.controller import EkleController
    ctl = EkleController(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = pet, klasor_yaz(tmp_path / "ma"), tmp_path / "ma" / "cikti"
    ctl.onceki_son_ek_no = 3
    ctl.analyze_petition()
    ctl.apply_foreign_answer({(0, 0)})
    assert sorted(a.annex_number for a in ctl.original_analysis.annexes) == sonuc["ek_nolar"]
    assert ctl.include_foreign == oturum.engine.include_foreign


def test_kismi_cevap_kalan_soruyu_dondurur_oneri_askida_kalir(tmp_path: Path) -> None:
    oturum, sunucu, analiz = _kur(tmp_path, IKI_SORU)
    k = _kimlikler(analiz)
    ilk = arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": k["supheli"], "ek_mi": False}], "onayla": True})
    assert ilk["bekleyen_soru_sayisi"] == 1 and ilk["bekleyen_sorular"][0]["kimlik"] == k["aday"]
    assert ilk["oneri_duzeltme"] is None and ilk["oneri_askida"] is True
    # cevaplanmayan aday sorusu "hayır" sayılmadı
    assert len(oturum.engine.cevaplanan_atiflar) == 1
    # numaralari_duzelt hâlâ askıda, mesaj atif_cevapla'ya yönlendirir
    askida = arac_json(sunucu, "numaralari_duzelt", {"onayla": True})
    assert askida["oneri_askida"] is True and "atif_cevapla" in askida["mesaj"]
    ikinci = arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": k["aday"], "ek_mi": False}], "onayla": True})
    assert ikinci["bekleyen_soru_sayisi"] == 0 and ikinci["oneri_askida"] is False
    assert ikinci["oneri_duzeltme"] is not None
    # kalan soru kalmadı: yeni çağrı açık hata verir
    hata = arac_hatasi(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": k["aday"], "ek_mi": False}], "onayla": True})
    assert "bekleyen" in hata


def test_aday_evet_cevabi_aday_anahtariyla_ek_olur(tmp_path: Path) -> None:
    oturum, sunucu, analiz = _kur(tmp_path, IKI_SORU)
    k = _kimlikler(analiz)
    sonuc = arac_json(sunucu, "atif_cevapla", {"cevaplar": [
        {"kimlik": k["supheli"], "ek_mi": False}, {"kimlik": k["aday"], "ek_mi": True}], "onayla": True})
    assert 5 in sonuc["ek_nolar"] and sonuc["bekleyen_soru_sayisi"] == 0
    assert any(key[1] < 0 for key in oturum.engine.include_foreign)


def test_oturum_durumu_cevaplari_saklar(tmp_path: Path) -> None:
    oturum, sunucu, analiz = _kur(tmp_path, BIR_SORU)
    arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": False}], "onayla": True})
    durum = oturum.to_state()
    assert durum.cevaplanan_atiflar == [(0, 0)]
    yeni = CaseSession(use_llm=False, ocr=False)
    yeni.restore_state(durum)
    assert yeni.engine.cevaplanan_atiflar == {(0, 0)}


# --------------------------------------------------------------------------- hatalar: oturum bozulmaz
@pytest.mark.parametrize("cevaplar,parca", [
    ([{"kimlik": "S9.9", "ek_mi": True}], "Geçersiz atıf kimliği"),
    ([{"kimlik": "S1.1", "ek_mi": "evet"}], "ek_mi"),
    ([{"kimlik": "S1.1"}], "ek_mi"),
    ([{"ek_mi": True}], "kimlik"),
    ([{"kimlik": "S1.1", "ek_mi": True, "fazla": 1}], "bilinmeyen alan"),
    (["S1.1"], "girdi hatası"),          # şema katmanı: liste öğesi nesne değil
    ([{"kimlik": "S1.1", "ek_mi": True}, {"kimlik": "s1.1", "ek_mi": False}], "çelişen"),
    ([{"kimlik": "S1.1", "ek_mi": False}, {"kimlik": "X0", "ek_mi": False}], "Hiçbir cevap uygulanmadı"),
    ([], "boş olmayan"),
])
def test_gecersiz_cevap_acik_hata_oturum_bozulmaz(tmp_path: Path, cevaplar, parca) -> None:
    oturum, sunucu, _ = _kur(tmp_path, BIR_SORU)
    once = oturum.to_state().model_dump_json()
    hata = arac_hatasi(sunucu, "atif_cevapla", {"cevaplar": cevaplar, "onayla": True})
    assert parca in hata, hata
    assert oturum.to_state().model_dump_json() == once
    assert oturum.engine.cevaplanan_atiflar == set()


def test_analizden_once_ve_kararlardan_sonra_hata(tmp_path: Path) -> None:
    pet = dk.write_docx(BIR_SORU, tmp_path / "d.docx")
    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.engine.onceki_son_ek_no = 3
    sunucu = sunucu_kur(oturum)
    arac_json(sunucu, "dava_ac", {"dilekce": str(pet), "klasor": str(klasor_yaz(tmp_path)),
                                  "cikti": str(tmp_path / "cikti")})
    assert "dilekce_analiz" in arac_hatasi(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": True}]})
    motor = oturum.engine
    onay.onay_ver(onay.dava_kimligi(motor.petition, motor.client_folder), onay.metin_surumu(oturum))
    arac_json(sunucu, "dilekce_analiz")
    arac_json(sunucu, "kararlari_tamamla", {"onayla": True})
    hata = arac_hatasi(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": True}], "onayla": True})
    assert "ÖNCE" in hata or "önce" in hata


def test_uygulama_hatasinda_oturum_geri_doner(tmp_path: Path, monkeypatch) -> None:
    oturum, sunucu, _ = _kur(tmp_path, BIR_SORU)
    once = oturum.to_state().model_dump_json()

    def bozuk(self, include):
        raise RuntimeError("yapay hata")

    monkeypatch.setattr(type(oturum.engine), "_yeniden_analiz", bozuk)
    hata = arac_hatasi(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": True}], "onayla": True})
    assert "önceki haline" in hata
    assert oturum.to_state().model_dump_json() == once


def test_arac_sozlesmesi_ve_log_metin_icermez(tmp_path: Path) -> None:
    """Araç kayıtlı; günlüğe dilekçe metni değil yalnız karakter sayıları yazılır."""
    oturum, sunucu, analiz = _kur(tmp_path, BIR_SORU)
    adlar = {t.name for t in sunucu._tool_manager.list_tools()}
    assert "atif_cevapla" in adlar and len(adlar) == 25
    arac_json(sunucu, "atif_cevapla", {"cevaplar": [{"kimlik": "S1.1", "ek_mi": False}], "onayla": True})
    gunluk_dosyalari = list((tmp_path / "cikti").rglob("*.jsonl")) + list((tmp_path / "cikti").rglob("*.log"))
    for g in gunluk_dosyalari:
        assert "sahtedir" not in g.read_text(encoding="utf-8", errors="ignore")
