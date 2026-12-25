"""P2 / S26 — HMK m.194/2 uyarısı: delil tablosu eklenirken ispat konusu boş kalan ekler.

Davranış kuralı: tablo yazımı DEĞİŞMEZ (boş ispat konusu boş hücre olarak yazılır); yalnız uyarı üretilir.
Masaüstü: onay penceresi ("Yine de ekle" / "Vazgeç (düzenleyeyim)") + kalıcı bilgi şeridi; MCP: ``ispat_konusu_bos`` +
``hmk_uyarisi`` alanları. Hepsi sentetik veriyle; Ollama/Word gerekmez.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from docx import Document

from src.models.schemas import FileType, PetitionAnalysis, PetitionAnnex
from src.parsers import docx_updater as du

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]


def _annexes(**konular) -> list[PetitionAnnex]:
    """konular: {"1": "ispat metni", "2": ""} -> ek listesi (anahtar ek numarası)."""
    return [PetitionAnnex(annex_number=int(n), title=f"Belge {n}", evidence_subject=k)
            for n, k in konular.items()]


# ------------------------------------------------------------------ saf yardımcılar
def test_bos_ispat_konusu_ekleri_bulunur_bosluk_da_bos_sayilir() -> None:
    ekler = _annexes(**{"3": "", "1": "Borcun varlığı", "2": "   \n", "5": "x"})
    assert du.ispat_konusu_bos_ekler(ekler) == [2, 3]
    assert du.ispat_konusu_bos_ekler([]) == []
    assert du.ispat_konusu_bos_ekler(_annexes(**{"1": "a", "2": "b"})) == []


def test_uyari_metni_turkce_kisa_ve_ek_listesi_icerir() -> None:
    m = du.hmk_194_2_uyarisi([2, 5])
    assert "EK-2, EK-5" in m and "HMK m.194/2" in m and "vakıanın ispatı" in m
    assert m.count(".") <= 4 and len(m) < 300                     # 1-2 cümle
    kisa = du.hmk_194_2_uyarisi([2], kisa=True)
    assert "EK-2" in kisa and "HMK m.194/2" in kisa and "elle" not in kisa
    assert du.hmk_194_2_uyarisi([]) == "" and du.hmk_194_2_uyarisi([], kisa=True) == ""


def test_cok_ek_varsa_liste_kisaltilir() -> None:
    m = du.hmk_194_2_uyarisi(list(range(1, 21)))
    assert "EK-1," in m and "(+12 ek)" in m and "EK-20" not in m


# ------------------------------------------------------------------ tablo davranışı DEĞİŞMEDİ
def test_tablo_bos_ispat_konusunu_bos_hucre_yazar(tmp_path: Path) -> None:
    kaynak = tmp_path / "d.docx"
    d = Document()
    d.add_paragraph("DAVA DİLEKÇESİ")
    d.add_paragraph("SONUÇ ve İSTEM")
    d.save(kaynak)
    cikti = du.inject_evidence_table(kaynak, _annexes(**{"1": "Borcun varlığı", "2": ""}), tmp_path / "o.docx")
    tablo = Document(str(cikti)).tables[0]
    satirlar = [[c.text for c in r.cells] for r in tablo.rows]
    assert satirlar[0] == ["Ek No.", "Ne Olduğu", "Neyi Kanıtladığı"]
    assert satirlar[1] == ["1.", "Belge 1", "Borcun varlığı"]
    assert satirlar[2] == ["2.", "Belge 2", ""]                   # boş hücre korunur, metin uydurulmaz


# ------------------------------------------------------------------ masaüstü: onay penceresi
class _SahteKutu:
    """QMessageBox yerine geçer: kurulan metin/düğmeleri kaydeder, ``clicked`` düğmesi sınıf özelliğiyle seçilir."""

    son: "_SahteKutu | None" = None
    tikla = "yes"

    class Icon:
        Question = "q"
        Warning = "w"

    class ButtonRole:
        YesRole = "y"
        NoRole = "n"

    def __init__(self, parent=None) -> None:
        _SahteKutu.son = self
        self.dugmeler: list[tuple[str, str]] = []
        self.icon = None
        self.baslik = self.metin = self.bilgi = ""

    def setIcon(self, i): self.icon = i                                   # noqa: N802
    def setWindowTitle(self, t): self.baslik = t                          # noqa: N802
    def setText(self, t): self.metin = t                                  # noqa: N802
    def setInformativeText(self, t): self.bilgi = t                       # noqa: N802
    def setDefaultButton(self, b): pass                                   # noqa: N802
    def exec(self): pass

    def addButton(self, etiket, rol):                                     # noqa: N802
        b = (etiket, rol)
        self.dugmeler.append(b)
        return b

    def clickedButton(self):                                              # noqa: N802
        return self.dugmeler[0] if _SahteKutu.tikla == "yes" else self.dugmeler[1]


@pytest.fixture
def sahte_kutu(monkeypatch):
    from src.ui.dialogs import dialogs

    monkeypatch.setattr(dialogs, "QMessageBox", _SahteKutu)
    _SahteKutu.son, _SahteKutu.tikla = None, "yes"
    return dialogs


def test_onay_penceresi_bos_ispatta_uyarir_ve_dugmeleri_degistirir(sahte_kutu) -> None:
    ctx = {"annexes": [], "can_apply": True, "ispat_bos": [2, 5], "hmk_uyari": du.hmk_194_2_uyarisi([2, 5])}
    assert sahte_kutu.ask_table(ctx) is True
    kutu = _SahteKutu.son
    assert [d[0] for d in kutu.dugmeler] == ["Yine de ekle", "Vazgeç (düzenleyeyim)"]
    assert "EK-2, EK-5" in kutu.bilgi and "HMK m.194/2" in kutu.bilgi
    assert kutu.icon == _SahteKutu.Icon.Warning
    _SahteKutu.tikla = "no"
    assert sahte_kutu.ask_table(ctx) is False                             # Vazgeç -> tablo eklenmez


def test_onay_penceresi_ispat_doluysa_eski_gibi(sahte_kutu) -> None:
    assert sahte_kutu.ask_table({"annexes": [], "can_apply": True, "ispat_bos": [], "hmk_uyari": ""}) is True
    kutu = _SahteKutu.son
    assert [d[0] for d in kutu.dugmeler] == ["Evet", "Hayır"]
    assert "HMK" not in kutu.bilgi and kutu.icon == _SahteKutu.Icon.Question
    assert sahte_kutu.ask_table({"annexes": []}) is True                  # eski bağlam (alanlar yok) kırılmaz


# ------------------------------------------------------------------ denetleyici
def _denetleyici(ekler: list[PetitionAnnex], tablo_var: bool = False, uzanti: str = ".docx"):
    from src.ui.controller import EkleController

    c = EkleController(use_llm=False, ocr=False)
    c.petition = Path("dilekce" + uzanti)
    a = PetitionAnalysis(source_path=c.petition, file_type=FileType.DOCX, full_text="", annexes=ekler,
                         has_evidence_table=tablo_var)
    c.original_analysis = c.analysis = a
    c.base_petition = c.current_petition = c.petition
    return c


def test_table_question_baglami_uyariyi_tasir(monkeypatch) -> None:
    from src.ui import controller

    monkeypatch.setattr(controller, "has_evidence_table", lambda p: False)
    c = _denetleyici(_annexes(**{"1": "Borç", "2": "", "3": ""}))
    q = c.table_question()
    assert q["ispat_bos"] == [2, 3] and "EK-2, EK-3" in q["hmk_uyari"]
    assert {"question", "annexes", "can_apply"} <= set(q)                 # mevcut alanlar korunur
    q2 = _denetleyici(_annexes(**{"1": "Borç"})).table_question()
    assert q2["ispat_bos"] == [] and q2["hmk_uyari"] == ""


def test_bilgi_seridi_uyarisi_yalniz_tablo_onaylandiysa() -> None:
    c = _denetleyici(_annexes(**{"1": "", "2": "x"}))
    assert c.hmk_ispat_uyarisi() == ""                                    # tablo istenmedi
    c.add_table = True
    u = c.hmk_ispat_uyarisi()
    assert "EK-1" in u and "EK-2" not in u and "HMK m.194/2" in u
    c.analysis.annexes[0].evidence_subject = "Borcun varlığı"
    assert c.hmk_ispat_uyarisi() == ""                                    # doldurulunca kalkar
    c2 = _denetleyici(_annexes(**{"1": ""}), tablo_var=True)
    c2.add_table = True
    assert c2.hmk_ispat_uyarisi() == ""                                   # dilekçede tablo zaten var
    c3 = _denetleyici(_annexes(**{"1": ""}), uzanti=".pdf")
    c3.add_table = True
    assert c3.hmk_ispat_uyarisi() == ""                                   # yalnız .docx'e tablo yazılır


def test_bilgi_seridi_widget_uyariyi_gosterir() -> None:
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    from src.ui.widgets.bilgi_seridi import BilgiSeridi, sade_mesajlar

    _ = QApplication.instance() or QApplication([])
    s = BilgiSeridi()
    s.notlari_goster(sade_mesajlar([du.hmk_194_2_uyarisi([4], kisa=True)]))
    assert s.mesajlar() and "EK-4" in s.mesajlar()[0]


# ------------------------------------------------------------------ MCP
def test_mcp_delil_tablosu_ekle_ispat_bos_alanlari(tmp_path: Path) -> None:
    from tests.test_mcp_yazma import analizli_oturum, arac_json

    oturum, server, analiz = analizli_oturum(tmp_path)
    for a in analiz.annexes:                      # tüm ispat konularını boşalt, biri dolu kalsın
        a.evidence_subject = ""
    analiz.annexes[0].evidence_subject = "Sözleşmenin varlığı"
    beklenen = sorted(a.annex_number for a in analiz.annexes[1:])

    yanit = arac_json(server, "delil_tablosu_ekle")
    assert yanit["ispat_konusu_bos"] == beklenen and beklenen
    assert "HMK m.194/2" in yanit["hmk_uyarisi"]
    for n in beklenen:
        assert f"EK-{n}" in yanit["hmk_uyarisi"]
    # mevcut alanlar değişmedi
    assert yanit["satir_sayisi"] == len(analiz.annexes)
    assert yanit["sutunlar"] == ["Ek No", "Belge Niteliği", "İspat Konusu"]
    assert yanit["dry_run"] is True and oturum.engine.add_table is False


def test_mcp_ispat_dolu_ise_uyari_bos(tmp_path: Path) -> None:
    from tests.test_mcp_yazma import analizli_oturum, arac_json

    _, server, analiz = analizli_oturum(tmp_path)
    for a in analiz.annexes:
        a.evidence_subject = "Vakıa"
    yanit = arac_json(server, "delil_tablosu_ekle")
    assert yanit["ispat_konusu_bos"] == [] and yanit["hmk_uyarisi"] == ""
