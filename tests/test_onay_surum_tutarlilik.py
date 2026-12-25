"""SIRA5C C4 — masaüstü arayüzü ile MCP aynı davayı aynı kimlik/sürümle görmeli.

Gerçek müvekkil verisi kullanılmaz; yapay dava `tests/_session_yardim.py` ile kurulur.
Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`). Bu test YALNIZ okur: onay kaydı
`tmp_path` altına yazılır (`EKLE_MCP_ONAY_KLASORU`), gerçek profil klasörüne dokunulmaz.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.mcp_server import onay
from src.session import CaseSession
from tests._session_yardim import belge_pdf, dava_kur, oturum_kur


# --------------------------------------------------------------- test yardımcıları
def kimlik(oturum: CaseSession) -> str:
    """Oturumun dava kimliği (dilekçe + müvekkil klasörü yollarından)."""
    motor = oturum.engine
    return onay.dava_kimligi(motor.petition, motor.client_folder)


def dava_hazirla(oturum: CaseSession) -> None:
    """Analiz → karar → indeksleme (MCP akışının izlediği sıra)."""
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()


def ikinci_oturum(dilekce: Path, klasor: Path, cikti: Path) -> CaseSession:
    """MCP tarafındaki gibi `open_case` ile kurulan ikinci oturum (aynı dilekçe/klasör)."""
    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.open_case(dilekce, klasor, cikti)
    dava_hazirla(oturum)
    return oturum


# ------------------------------------------------------ (a) iki oturum aynı özeti verir
def test_masaustu_ve_mcp_ayni_kimlik_ve_surum(tmp_path: Path) -> None:
    """Aynı dava için masaüstü ve MCP benzeri oturum aynı kimlik/metin sürümünü üretir."""
    masaustu = oturum_kur(tmp_path)
    oturum = masaustu                      # oturum_kur yalnız analiz eder: karar + indeks ekle
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    motor = oturum.engine

    mcp = ikinci_oturum(motor.petition, motor.client_folder, tmp_path / "cikti_mcp")

    assert kimlik(masaustu) == kimlik(mcp)
    assert onay.metin_surumu(masaustu) == onay.metin_surumu(mcp)
    assert len(mcp.engine.documents) == len(motor.documents) == 4


# ------------------------------------------------- (b) yol yazımı farkı kimliği bozmaz
def test_yol_yazimi_kimligi_degistirmez(tmp_path: Path) -> None:
    """Büyük/küçük harf ve eğik çizgi yönü farkı aynı dava kimliğini verir."""
    dilekce, klasor = dava_kur(tmp_path)
    beklenen = onay.dava_kimligi(dilekce, klasor)

    assert onay.dava_kimligi(str(dilekce).upper(), str(klasor).upper()) == beklenen
    if "\\" in str(dilekce):               # yalnız ters eğik çizgili (masaüstü) yollarda
        assert onay.dava_kimligi(str(dilekce).replace("\\", "/"),
                                 str(klasor).replace("\\", "/")) == beklenen
    assert onay.dava_kimligi(str(dilekce) + "", str(klasor) + "") == beklenen


# ------------------------------------------- (c) belge eklenince eski onay geçersizleşir
def test_belge_eklenince_surum_degisir_ve_onay_duser(tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Klasöre yeni belge eklenip yeniden indekslenince sürüm değişir; eski onay düşer."""
    monkeypatch.setenv(onay.ONAY_KLASORU_DEGISKENI, str(tmp_path / "onay_kayit"))
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)

    oturum = oturum_kur(tmp_path)
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    dava = kimlik(oturum)
    eski_surum = onay.metin_surumu(oturum)

    onay.onay_ver(dava, eski_surum)
    assert onay.durum(dava, eski_surum)["onayli"] is True

    belge_pdf(oturum.engine.client_folder / "yeni_belge.pdf",
              ["YENI BELGE", "Sonradan klasore eklendi.", "Tarih: 06.11.2026"])
    oturum.index()                         # yeniden indeksleme (MCP klasor_tara akışıyla aynı)

    yeni_surum = onay.metin_surumu(oturum)
    assert yeni_surum != eski_surum
    durum = onay.durum(dava, yeni_surum)
    assert durum["onayli"] is False
    assert durum["onay_kaynagi"] == "surum_degisti"
    assert durum["onaylanan_metin_surumu"] == eski_surum
