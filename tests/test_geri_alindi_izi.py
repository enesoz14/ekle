"""B9 — decision_log `geri_alindi` izi (yalnız yapay veri, Ollama gerekmez).

Dış karar → CaseSession.undo → karar kaydı silinmez, `geri_alindi=True` olur.
Masaüstünün kendi (dış karar olmayan) geri almaları hiçbir kaydı işaretlemez.
"""

from __future__ import annotations

from pathlib import Path

from src.models.schemas import ExternalDecisionKind
from tests.test_session import (
    _assign_karari,
    _eslesmis_oturum,
    _ilk_eslesme,
    _karar,
)


def test_dis_karar_undo_kaydi_isaretler(tmp_path: Path) -> None:
    s = _eslesmis_oturum(tmp_path)
    sonuc = s.apply_external_decisions([_assign_karari(s)])
    assert sonuc[0].ok
    assert [k.geri_alindi for k in s.decision_log] == [False]
    assert s.undo()
    assert len(s.decision_log) == 1                       # kayıt silinmez
    assert s.decision_log[0].geri_alindi is True


def test_toplu_karar_yalniz_geri_alinan_adimin_kaydini_isaretler(tmp_path: Path) -> None:
    s = _eslesmis_oturum(tmp_path)
    eslesmeler = sorted(s.engine.matching.matches, key=lambda m: (m.annex_number, m.order_in_annex))
    bagli = {x.document_id for x in s.engine.matching.matches}
    yeni = next(d for d in s.engine.documents if d.id not in bagli and not s.engine.is_container(d))
    s.apply_external_decisions([
        _karar(ExternalDecisionKind.SET_TRANSLATE, match_id=eslesmeler[0].id, value=True),
        _karar(ExternalDecisionKind.REPLACE, match_id=eslesmeler[1].id, document_id=yeni.id),
        _karar(ExternalDecisionKind.UNASSIGN, match_id=eslesmeler[2].id),
    ])
    # set_translate / unassign geri alma adımı üretmez; yığındaki tek adım REPLACE'in adımıdır.
    assert s.undo()
    assert [k.geri_alindi for k in s.decision_log] == [False, True, False]
    assert not s.undo()                                    # başka adım yok; kayıtlar değişmez
    assert [k.geri_alindi for k in s.decision_log] == [False, True, False]


def test_masaustu_replace_undo_kayit_isaretlemez(tmp_path: Path) -> None:
    s = _eslesmis_oturum(tmp_path)
    s.apply_external_decisions([_assign_karari(s)])
    m = _ilk_eslesme(s)
    yeni_belge = next(d for d in s.engine.documents
                      if d.id != m.document_id and not s.engine.is_container(d))
    s.replace(m.id, yeni_belge.id)                         # masaüstü işlemi (dış karar değil)
    assert s.undo()                                        # yalnız replace geri alınır
    assert [k.geri_alindi for k in s.decision_log] == [False]


def test_dry_run_kayit_yazmaz_ve_undo_isaretlemez(tmp_path: Path) -> None:
    s = _eslesmis_oturum(tmp_path)
    derinlik = s.engine.undo_depth
    sonuc = s.apply_external_decisions([_assign_karari(s)], dry_run=True)
    assert sonuc[0].ok
    assert s.decision_log == []
    assert s.engine.undo_depth == derinlik                 # asıl oturumda adım oluşmadı


def test_geri_alindi_to_state_restore_state_korunur(tmp_path: Path) -> None:
    s = _eslesmis_oturum(tmp_path)
    s.apply_external_decisions([_assign_karari(s)])
    s.undo()
    durum = s.to_state()
    assert durum.decision_log[0].geri_alindi is True
    s.restore_state(durum)
    assert s.decision_log[0].geri_alindi is True
    # eski kayıtlarda alan yoksa varsayılan False
    from src.models.schemas import ExternalDecision
    assert ExternalDecision(kind=ExternalDecisionKind.UNASSIGN, rationale="x").geri_alindi is False


# --------------------------------------------------- KUSUR-56 / 57 / 59 (MCP araçları)
def test_gosterim_araligi_alt_belgenin_kendi_araligini_verir() -> None:
    from types import SimpleNamespace

    from src.mcp_server.araclar import _gosterim_araligi

    belge = SimpleNamespace(page_count=6, segments=[
        SimpleNamespace(id="a", page_start=0, page_end=2),
        SimpleNamespace(id="b", page_start=3, page_end=4)])
    assert _gosterim_araligi(belge, None, "b") == "4-5"          # alt belge (1 tabanlı)
    assert _gosterim_araligi(belge, None, None) == "1-6"         # tüm belge
    assert _gosterim_araligi(belge, (2, 3), None) == "2-3"       # açık aralık önceliklidir


def test_belge_adi_ver_onaysiz_her_ad_reddedilir(tmp_path: Path) -> None:
    """KUSUR-61: onaysızken ad kabul/ret farkı varlık kestirimi vermesin; her ad reddedilir."""
    from tests.test_mcp_yazma import arac_cagir, eslesmis_oturum

    oturum, server = eslesmis_oturum(tmp_path)
    belgeler = oturum.engine.documents
    gercek = belgeler[1].original_name
    for ad in (gercek, gercek.upper(), "Tamamen Farklı Ad"):
        hata, metin = arac_cagir(server, "belge_adi_ver",
                                 {"belge_id": belgeler[0].id, "ad": ad})
        assert hata and "onay" in metin, (ad, metin)

def test_belge_adi_ver_onayli_gercek_ad_serbest_ve_500_sinir_gunluk(tmp_path: Path) -> None:
    from src.mcp_server import gunluk
    from tests.test_mcp_onay import onayla
    from tests.test_mcp_yazma import arac_json, eslesmis_oturum

    oturum, server = eslesmis_oturum(tmp_path)
    onayla(oturum)
    belgeler = oturum.engine.documents
    gercek = belgeler[1].original_name
    yanit = arac_json(server, "belge_adi_ver",
                      {"belge_id": belgeler[0].id, "ad": gercek, "onayla": True})
    assert yanit["uygulandi"] is True                     # onaylı modda serbest
    uzun = "U" * 700
    onayla(oturum)                                        # ad değişince metin sürümü değişebilir
    yanit = arac_json(server, "belge_adi_ver",
                      {"belge_id": belgeler[0].id, "ad": uzun, "onayla": True})
    assert len(yanit["yeni_ad"]) <= 500 and len(yanit["eski_ad"]) <= 500
    assert len(yanit["mesaj"]) <= 500
    kayitlar = [k for k in gunluk.satirlar(oturum.engine.output_dir)
                if k.get("arac") == "belge_adi_ver"]
    assert kayitlar and "yeni_ad" in kayitlar[-1]["alanlar"]
    assert uzun not in json_metni(oturum)                 # metnin kendisi günlüğe yazılmaz


def json_metni(oturum) -> str:
    from src.mcp_server import gunluk

    yol = gunluk.gunluk_yolu(oturum.engine.output_dir)
    return yol.read_text(encoding="utf-8") if yol and yol.is_file() else ""


def test_onayli_uyarilar_ve_hatalar_sinirli_ve_gunlukte(tmp_path: Path) -> None:
    """KUSUR-62/63: uyarılar/hatalar alanları onaylı modda 500'e kesilir, günlüğe yalnız sayıyla yazılır."""
    from src.mcp_server import araclar, gunluk
    from tests.test_mcp_onay import onayla
    from tests.test_mcp_yazma import eslesmis_oturum

    oturum, _ = eslesmis_oturum(tmp_path)
    onayla(oturum)
    araclar._IS_PARCACIGI.onay_basta = araclar._onay_durumu(oturum)
    cikti = araclar._yazma_cikti(oturum, "disa_aktar", {"uyarilar": ["u" * 900], "hatalar": ["h" * 900]})
    assert len(cikti["uyarilar"][0]) <= 500 and len(cikti["hatalar"][0]) <= 500
    kayit = [k for k in gunluk.satirlar(oturum.engine.output_dir) if k.get("arac") == "disa_aktar"]
    assert kayit and set(kayit[-1]["alanlar"]) >= {"uyarilar", "hatalar"}
