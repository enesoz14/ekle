"""4.10: hakem_dosyasi — kararsız durumlar tek yerde, metin alanları onaya bağlı."""

from pathlib import Path

from tests.test_mcp_onay import onayla
from tests.test_mcp_yazma import arac_cagir, arac_json, eslesmis_oturum


def test_hakem_dosyasi_yapisi_ve_onay_kapisi(tmp_path: Path) -> None:
    oturum, server = eslesmis_oturum(tmp_path)
    onaysiz = arac_json(server, "hakem_dosyasi")
    assert onaysiz["onay_gerekli"] is True
    assert {"belge_bulunamayan_ekler", "dusuk_guvenli_eslesmeler", "karar_notu"} <= set(onaysiz)
    for ek in onaysiz["belge_bulunamayan_ekler"]:
        assert ek.get("baslik", "") == "" and ek["atif_baglamlari"] == []
    for m in onaysiz["dusuk_guvenli_eslesmeler"]:
        assert m["gerekce"] == "" and m["guven"] < 80

    onayla(oturum)
    onayli = arac_json(server, "hakem_dosyasi")
    assert onayli["onayli"] is True
    assert len(onayli["belge_bulunamayan_ekler"]) == len(onaysiz["belge_bulunamayan_ekler"])


def test_hakem_dosyasi_eslestirmeden_once_hata(tmp_path: Path) -> None:
    from tests._session_yardim import dava_kur
    from tests.test_mcp_okuma import sunucu_kur
    from src.session import CaseSession

    dilekce, klasor = dava_kur(tmp_path)
    server = sunucu_kur(CaseSession(use_llm=False, ocr=False))
    arac_json(server, "dava_ac", {"dilekce": str(dilekce), "klasor": str(klasor)})
    hata, metin = arac_cagir(server, "hakem_dosyasi")
    assert hata and "ek_eslestir" in metin, metin
