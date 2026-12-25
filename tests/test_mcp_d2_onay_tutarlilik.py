"""SIRA4D D2 — KUSUR-68a: sarmalayıcı ile araç AYNI onay anlık görüntüsünü kullanır.

`_gizliligi_uygula` sarmalayıcısı, maskeleme kararını araç çağrıldıktan SONRA aracın içinde
`durum.al()` ile alınan thread-local anlık görüntüden (`araclar._IS_PARCACIGI.onay_basta`) okur;
snapshot yoksa çağrı öncesi okumaya düşer. Böylece onay araç çalışırken kalkarsa maskeleme
araçla aynı karara bağlanır ve gerçek ad sızmaz. Yalnız yapay veri.
"""

from __future__ import annotations

import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from src.mcp_server import araclar, onay
from src.mcp_server import server as sunucu_modu
from tests.test_mcp_onay import hazir_oturum, kimlik, onayla

#: Yapay davanın belgelerinden birinin gerçek adı (maskelenmezse sızıntı sayılır).
GERCEK_AD = "kira_sozlesmesi.pdf"


def _sahte_sunucu(oturum, arac_govdesi):
    """Yalnız test aracını taşıyan, GERÇEK `_gizliligi_uygula` sarmalayıcısıyla kurulmuş sunucu."""
    sunucu = MCPServer("EKLE-Test")
    durum = araclar.PaylasilanOturum(lambda: oturum)
    durum.oturum = oturum
    sunucu.oturum_durumu = durum

    @sunucu.tool(name="sahte_arac", description="D2 testi için sahte araç")
    def sahte_arac() -> dict:
        return arac_govdesi(durum)

    sunucu_modu._gizliligi_uygula(sunucu)
    return {a.name: a for a in sunucu._tool_manager.list_tools()}["sahte_arac"]


def _cagir(arac) -> dict:
    """Sarmalanmış aracı doğrudan çağırır (MCP taşıması gerekmez)."""
    sonuc = arac.fn()
    return json.loads(json.dumps(sonuc, ensure_ascii=False, default=str))


def test_arac_calisirken_onay_kalkarsa_gercek_ad_sizmaz(tmp_path: Path) -> None:
    """Onay araç çalışırken kaldırılır; araç anlık görüntüyü onaysız alır → sarmalayıcı maskeler."""
    oturum, _server, _cikti = hazir_oturum(tmp_path)
    onayla(oturum)
    assert onay.durum(kimlik(oturum), onay.metin_surumu(oturum))["onayli"] is True

    def govde(durum) -> dict:
        onay.onay_kaldir(kimlik=kimlik(oturum))     # onay araç çalışırken kaldırıldı
        durum.al()                                 # aracın onay anlık görüntüsü: ONAYSIZ
        return {"ad": GERCEK_AD, "mesaj": f"{GERCEK_AD} dışa aktarıldı",
                "belgeler": [{"ad": GERCEK_AD}]}

    arac = _sahte_sunucu(oturum, govde)
    veri = _cagir(arac)
    ham = json.dumps(veri, ensure_ascii=False)
    assert GERCEK_AD not in ham, f"gerçek ad sızdı: {ham[:300]}"
    assert veri["ad"].startswith("belge_") and veri["ad"].endswith(".pdf")


def test_arac_onayli_snapshot_alirsa_sarmalayici_da_onayli_karar_verir(tmp_path: Path) -> None:
    """Araç önce onaylı anlık görüntü alır, sonra onay kalkar: sarmalayıcı da onaylı karar verir."""
    oturum, _server, _cikti = hazir_oturum(tmp_path)
    onayla(oturum)

    def govde(durum) -> dict:
        durum.al()                                  # anlık görüntü: ONAYLI
        onay.onay_kaldir(kimlik=kimlik(oturum))     # sonra onay kalktı (araç kararı değişmedi)
        return {"ad": GERCEK_AD}

    veri = _cagir(_sahte_sunucu(oturum, govde))
    assert veri["ad"] == GERCEK_AD, "sarmalayıcı araçla aynı (onaylı) karara uymalı"


def test_bayat_snapshot_kullanilmaz(tmp_path: Path) -> None:
    """Araç anlık görüntü ALMAZSA çağrı öncesi okumaya düşülür (önceki çağrının snapshot'ı kullanılmaz)."""
    oturum, _server, _cikti = hazir_oturum(tmp_path)
    onayla(oturum)

    onayli_arac = _sahte_sunucu(oturum, lambda durum: (durum.al(), {"ad": GERCEK_AD})[1])
    assert _cagir(onayli_arac)["ad"] == GERCEK_AD
    # `_IS_PARCACIGI.onay_basta` şimdi onaylı; onayı kaldırıp snapshot ALMAYAN aracı çağır
    onay.onay_kaldir(kimlik=kimlik(oturum))
    sessiz_arac = _sahte_sunucu(oturum, lambda durum: {"ad": GERCEK_AD})
    veri = _cagir(sessiz_arac)
    assert veri["ad"] != GERCEK_AD, f"bayat onaylı snapshot kullanıldı: {veri}"
    assert veri["ad"].startswith("belge_")
