"""Onay belge İÇERİĞİNE bağlıdır: aynı ad ve sayfa sayısıyla değişen dosya eski onayla gönderilmez.

Yapay dava `tests/_session_yardim.py` ile kurulur; Ollama/Tesseract gerekmez.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from src.mcp_server import onay
from src.session import CaseSession
from scripts.sentetik import dilekce as dk
from tests._session_yardim import DILEKCE_PARAGRAFLARI, belge_pdf, dava_kur


@pytest.fixture(autouse=True)
def _onay_klasoru(tmp_path, monkeypatch):
    monkeypatch.setenv(onay.ONAY_KLASORU_DEGISKENI, str(tmp_path / "onay"))
    monkeypatch.delenv(onay.ONAY_ORTAM_DEGISKENI, raising=False)


def _oku(dilekce: Path, klasor: Path, cikti: Path) -> CaseSession:
    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.open_case(dilekce, klasor, cikti)
    oturum.analyze()
    oturum.decide(apply_fix=False, add_table=False)
    oturum.index()
    return oturum


def _onayla(oturum: CaseSession) -> str:
    motor = oturum.engine
    kimlik = onay.dava_kimligi(motor.petition, motor.client_folder)
    onay.onay_ver(kimlik, onay.metin_surumu(oturum))
    return kimlik


def _zip_yaz(yol: Path, gecici: Path, satir: str) -> None:
    pdf = belge_pdf(gecici / "ic.pdf", ["ARSIV BELGESI", satir])
    with zipfile.ZipFile(yol, "w") as z:
        z.writestr("ic.pdf", pdf.read_bytes())


def _ozet(oturum: CaseSession) -> list[tuple[str, int]]:
    return [(b.original_name, b.page_count) for b in oturum.engine.documents]


def test_icerigi_degisen_belge_onayi_dusurur(tmp_path: Path) -> None:
    dilekce, klasor = dava_kur(tmp_path)
    oturum = _oku(dilekce, klasor, tmp_path / "cikti")
    kimlik, once = _onayla(oturum), _ozet(oturum)
    belge_pdf(klasor / "kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Kira bedeli aylik 9.000,00 TL'dir."])
    oturum.index()
    assert _ozet(oturum) == once                       # ad ve sayfa sayısı aynı
    durum = onay.durum(kimlik, onay.metin_surumu(oturum))
    assert durum["onayli"] is False and durum["onay_kaynagi"] == "surum_degisti"


def test_degismeyen_belgelerle_ve_degisen_dilekceyle_onay_durur(tmp_path: Path) -> None:
    dilekce, klasor = dava_kur(tmp_path)
    kimlik = _onayla(_oku(dilekce, klasor, tmp_path / "cikti"))
    yeni = _oku(dilekce, klasor, tmp_path / "cikti2")
    assert onay.durum(kimlik, onay.metin_surumu(yeni))["onayli"] is True
    dk.write_docx(DILEKCE_PARAGRAFLARI + ["Sonradan eklenen paragraf."], dilekce)
    yeni = _oku(dilekce, klasor, tmp_path / "cikti3")
    assert onay.durum(kimlik, onay.metin_surumu(yeni))["onayli"] is True


def test_zip_icindeki_belge_degisince_onay_duser(tmp_path: Path) -> None:
    dilekce, klasor = dava_kur(tmp_path)
    _zip_yaz(klasor / "arsiv.zip", tmp_path / "gecici", "Ilk hali")
    oturum = _oku(dilekce, klasor, tmp_path / "cikti")
    kimlik, once = _onayla(oturum), _ozet(oturum)
    ic = [b for b in oturum.engine.documents if b.original_name == "ic.pdf"]
    assert ic and ic[0].parent_id and ic[0].sha256
    _zip_yaz(klasor / "arsiv.zip", tmp_path / "gecici", "Son hali")
    oturum.index()
    assert _ozet(oturum) == once
    assert onay.durum(kimlik, onay.metin_surumu(oturum))["onayli"] is False
    # yalnız iç belgenin özeti de sürümü değiştirir (kapsayıcıdan bağımsız)
    onceki = onay.metin_surumu(oturum)
    next(b for b in oturum.engine.documents if b.original_name == "ic.pdf").sha256 = "0" * 64
    assert onay.metin_surumu(oturum) != onceki


def test_kaydet_yeniden_ac_ozet_ayni(tmp_path: Path) -> None:
    dilekce, klasor = dava_kur(tmp_path)
    _zip_yaz(klasor / "arsiv.zip", tmp_path / "gecici", "Ilk hali")
    oturum = _oku(dilekce, klasor, tmp_path / "cikti")
    once = onay.metin_surumu(oturum)
    yol = oturum.save()
    acilan = CaseSession(use_llm=False, ocr=False)
    acilan.load_into(yol)
    assert onay.metin_surumu(acilan) == once


def test_ozeti_bos_belge_ad_ve_sayfa_sayisiyla_ozetlenir(tmp_path: Path) -> None:
    dilekce, klasor = dava_kur(tmp_path)
    oturum = _oku(dilekce, klasor, tmp_path / "cikti")
    for belge in oturum.engine.documents:
        belge.sha256 = ""
    once = onay.metin_surumu(oturum)
    oturum.engine.documents[0].page_count += 1
    assert onay.metin_surumu(oturum) != once
