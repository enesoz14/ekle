"""`disa_aktar` özeti: UYAP paketinde dilekçe AYRI dosya olarak yazıldıysa (`ExportResult.petition_pdf`) görünür.

Onaylı modda dosya (yol, diğer çıktı dosyalarıyla aynı kural), onaysızda yalnız `dilekce_ayri_dosya: true` ve boyut.
Dışa aktarma sahte sonuçla çağrılır (gerçek PDF motoru gerekmez).
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from src.models.schemas import ExportResult
from tests.test_mcp_ceviri_disa import _onayla, arac_json, eslesmis_oturum


def _sahte_export(oturum, yol: Path | None):
    """`oturum.export`u dilekçe PDF'i (ya da None) döndüren sahte işlevle değiştirir."""
    from src.models.schemas import SessionStage

    def export(mode, *a, **k):
        oturum.stage = SessionStage.EXPORTED
        return ExportResult(petition_pdf=yol, total_pages=2)

    oturum.export = export


def _pdf(yol: Path) -> Path:
    with pymupdf.open() as d:
        d.new_page()
        d.save(yol)
    return yol


def test_onayli_modda_dilekce_dosyasi_gorunur(tmp_path: Path) -> None:
    oturum, server = eslesmis_oturum(tmp_path)
    _onayla(oturum)
    dilekce = _pdf(tmp_path / "cikti" / "Dilekce.pdf")
    _sahte_export(oturum, dilekce)
    yanit = arac_json(server, "disa_aktar", {"mod": "UYAP"})
    assert yanit["dilekce_ayri_dosya"] is True
    assert Path(yanit["dilekce_pdf"]).name == "Dilekce.pdf"
    assert yanit["dilekce_boyut_bayt"] == dilekce.stat().st_size > 0
    assert "dilekçe ayrı PDF" in yanit["mesaj"]


def test_onaysiz_modda_yalniz_bayrak_ve_boyut(tmp_path: Path) -> None:
    oturum, server = eslesmis_oturum(tmp_path)
    dilekce = _pdf(tmp_path / "cikti" / "GizliDilekceAdi.pdf")
    _sahte_export(oturum, dilekce)
    yanit = arac_json(server, "disa_aktar", {"mod": "UYAP"})
    assert yanit["dilekce_ayri_dosya"] is True
    assert yanit["dilekce_boyut_bayt"] == dilekce.stat().st_size
    assert "dilekce_pdf" not in yanit
    assert "GizliDilekceAdi" not in str(yanit)


def test_dilekce_ayri_yazilmadiysa_bayrak_false(tmp_path: Path) -> None:
    oturum, server = eslesmis_oturum(tmp_path)
    _onayla(oturum)
    _sahte_export(oturum, None)
    yanit = arac_json(server, "disa_aktar", {"mod": "UYAP"})
    assert yanit["dilekce_ayri_dosya"] is False and yanit["dilekce_pdf"] is None
    assert yanit["dilekce_boyut_bayt"] is None
