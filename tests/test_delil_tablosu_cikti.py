"""HMK delil tablosu çıktısı (Y4).

Yalnız `tmp_path` içinde python-docx ile üretilen yapay dilekçeler kullanılır; Ollama/Tesseract gerekmez
(`use_llm=False, ocr=False`). `src/` DEĞİŞMEZ: kusur bulunursa test `xfail` + KARAR_BEKLİYOR.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from src.models.schemas import PetitionAnnex, SessionStage
from src.parsers import docx_updater as du
from src.ui.controller import Q_TABLE
from tests._session_yardim import belge_pdf

# ---------------------------------------------------------------- yapay veriler

# 4 ekli, tablosuz yapay dilekçe (4. ek çok satırlı uzun başlıklı)
DILEKCE = [
    "17. ASİYE TİCARET MAHKEMESİ'NE",
    "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
    "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
    "AÇIKLAMALAR",
    "Taraflar arasındaki kira sözleşmesi EK-1 ile sunulmuştur.",
    "Ödemeye ilişkin banka dekontu EK-2 ile sunulmuştur.",
    "Temerrüde ilişkin ihtarname EK-3 ile sunulmuştur.",
    "Zarar miktarına ilişkin bilirkişi raporu EK-4 ile sunulmuştur.",
    "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
    "Davacı Vekili Av. Örnek Avukat",
]

UZUN_BASLIK = "Bilirkişi Raporu ve Ekleri\n(2026 tarihli, 12 sayfa)\nAra karar üzerine alınan"

EKLER = [
    PetitionAnnex(annex_number=1, title="Kira Sözleşmesi", evidence_subject="Sözleşme ilişkisini"),
    PetitionAnnex(annex_number=2, title="Banka Dekontu", evidence_subject="Ödemenin yapıldığını"),
    PetitionAnnex(annex_number=3, title="İhtarname", evidence_subject="Temerrüdün oluştuğunu"),
    PetitionAnnex(annex_number=4, title=UZUN_BASLIK, evidence_subject="Zarar miktarını"),
]


def _dilekce_yaz(kok: Path, satirlar: list[str] | None = None) -> Path:
    d = Document()
    for s in satirlar or DILEKCE:
        d.add_paragraph(s)
    yol = Path(kok) / "dilekce.docx"
    yol.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(yol))
    return yol


def _tablolu_dilekce_yaz(kok: Path) -> Path:
    """Delil tablosu ZATEN olan yapay dilekçe (başlık satırı tanınan biçimde)."""
    d = Document()
    for s in DILEKCE:
        d.add_paragraph(s)
    t = d.add_table(rows=1, cols=3)
    for ci, h in enumerate(("Ek No.", "Belge Niteliği", "İspat Konusu")):
        t.rows[0].cells[ci].text = h
    yol = Path(kok) / "dilekce_tablolu.docx"
    yol.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(yol))
    return yol


def _klasor_yaz(kok: Path, ek_belge: bool = False) -> Path:
    """3 yapay belgeli müvekkil klasörü (dışa aktarma yolu için).

    `ek_belge=True`: dilekçedeki eklerle eşleşmeyen fazladan bir belge (çekmecede açıkta kalır).
    """
    klasor = Path(kok) / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    for ad, satirlar in (("kira_sozlesmesi.pdf", ["KIRA SOZLESMESI", "Kira bedeli aylik 1.000,00 TL'dir."]),
                         ("banka_dekontu.pdf", ["BANKA DEKONTU", "Tutar: 1.000,00 TL", "Tarih: 05.06.2026"]),
                         ("ihtarname.pdf", ["IHTARNAME", "Temerrut bildirimi", "Tarih: 20.06.2026"])):
        belge_pdf(klasor / ad, satirlar)
    if ek_belge:
        belge_pdf(klasor / "elden_teslim_tutanagi.pdf",
                  ["ELDEN TESLIM TUTANAGI", "Teslim edilen evraklar sayildi.", "Teslim tarihi: 01.07.2026"])
    return klasor


def _oturum_kur(kok: Path, dilekce: Path, ek_belge: bool = False):
    """Tablolu yapay dilekçe + müvekkil klasörüyle `CaseSession` kurar ve analiz eder."""
    from src.session import CaseSession

    oturum = CaseSession(use_llm=False, ocr=False)
    oturum.open_case(Path(dilekce), _klasor_yaz(kok, ek_belge=ek_belge), Path(kok) / "cikti")
    oturum.analyze()
    return oturum


# ---------------------------------------------------------------- 1) başlık + satır sayısı


def test_baslik_satiri_ek_no_ile_baslar_ve_satir_sayisi_ek_sayisi_arti_bir(tmp_path: Path) -> None:
    src = _dilekce_yaz(tmp_path)
    out = du.inject_evidence_table(src, EKLER, tmp_path / "tablo.docx")

    doc = Document(str(out))
    assert len(doc.tables) == 1
    tablo = doc.tables[0]
    baslik = [c.text for c in tablo.rows[0].cells]
    assert baslik == list(du.TABLE_HEADERS)
    assert baslik[0] == "Ek No."                      # başlık satırı "Ek No." ile başlar
    assert len(tablo.rows) == len(EKLER) + 1          # satır sayısı = ek sayısı + 1
    assert [r.cells[0].text for r in tablo.rows[1:]] == ["1.", "2.", "3.", "4."]
    assert [r.cells[2].text for r in tablo.rows[1:]] == [e.evidence_subject for e in EKLER]


# ---------------------------------------------------------------- 2) çok satırlı hücre


def test_cok_satirli_uzun_baslik_bolunmeden_yazilir(tmp_path: Path) -> None:
    src = _dilekce_yaz(tmp_path)
    out = du.inject_evidence_table(src, EKLER, tmp_path / "tablo.docx")

    doc = Document(str(out))
    hucre = doc.tables[0].rows[4].cells[1]
    assert len(hucre.paragraphs) == 1                 # satırlar bölünmez, tek paragrafta satır sonuyla
    assert hucre.text.split("\n") == UZUN_BASLIK.split("\n")
    # satır sonları gerçek `w:br` ile yazılır (kelime bölünmez, metin korunur)
    br = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br"
    runlar = hucre.paragraphs[0].runs
    assert sum(len(r._r.findall(".//" + br)) for r in runlar) == 2
    assert "Ara karar üzerine alınan" in hucre.text
    # diğer satırlar tek satırlık, gereksiz satır sonu yok
    assert "\n" not in doc.tables[0].rows[1].cells[1].text


# ---------------------------------------------------------------- 3) is_user_added ek


def test_kullanici_eklenen_ek_de_tabloda_satir_alir(tmp_path: Path) -> None:
    ekler = [
        PetitionAnnex(annex_number=1, title="Kira Sözleşmesi", evidence_subject="Sözleşme ilişkisini"),
        PetitionAnnex(annex_number=2, title="Elden Teslim Tutanağı", evidence_subject="Teslimin yapıldığını",
                      is_user_added=True),
    ]
    src = _dilekce_yaz(tmp_path)
    out = du.inject_evidence_table(src, ekler, tmp_path / "tablo.docx")

    tablo = Document(str(out)).tables[0]
    assert len(tablo.rows) == 3
    eklenen = tablo.rows[2]
    assert eklenen.cells[0].text == "2."
    assert eklenen.cells[1].text == "Elden Teslim Tutanağı"
    assert eklenen.cells[2].text == "Teslimin yapıldığını"


# ---------------------------------------------------------------- 4) boş ek listesi


def test_ek_yoksa_yalniz_baslik_satiri(tmp_path: Path) -> None:
    src = _dilekce_yaz(tmp_path)
    out = du.inject_evidence_table(src, [], tmp_path / "tablo.docx")

    doc = Document(str(out))
    assert len(doc.tables) == 1
    assert len(doc.tables[0].rows) == 1               # 0 ek + 1
    assert doc.tables[0].rows[0].cells[0].text == "Ek No."
    assert du.has_evidence_table(out) is True


# ---------------------------------------------------------------- 5) tablolu dilekçe: soru sorulmaz


def test_tablolu_dilekce_has_evidence_table_ve_tablo_sorusu_yok(tmp_path: Path) -> None:
    dilekce = _tablolu_dilekce_yaz(tmp_path)
    assert du.has_evidence_table(dilekce) is True

    oturum = _oturum_kur(tmp_path, dilekce)
    assert Q_TABLE not in oturum.questions()          # tablo zaten var: soru sorulmaz
    assert oturum.engine.analysis.has_evidence_table is True


# ---------------------------------------------------------------- 6) tablolu dilekçede ikinci tablo


# KARAR Y4 (ana oturum, 29.10): dilekçede delil tablosu ZATEN varsa `_export_phase` ikinci tablo
# eklemez (proje kuralı: tablo yoksa sorulur/eklenir; varsa dokunulmaz).
def test_tablolu_dilekcede_session_yolu_ikinci_tablo_eklemez(tmp_path: Path) -> None:
    dilekce = _tablolu_dilekce_yaz(tmp_path)
    oturum = _oturum_kur(tmp_path, dilekce)
    oturum.decide(apply_fix=False, add_table=True)
    oturum.index()
    oturum.match()
    assert oturum.stage == SessionStage.MATCHED
    oturum.export()
    assert oturum.stage == SessionStage.EXPORTED

    # Tablo zaten var: yeni dilekçe kopyası ÜRETİLMEZ, dilekçe olduğu gibi kalır.
    guncel = tmp_path / "cikti" / f"{dilekce.stem}_guncel.docx"
    assert not guncel.is_file(), "tablo varken ikinci tablo için kopya üretilmemeli"
    assert oturum.engine.current_petition == dilekce
    assert len(Document(str(dilekce)).tables) == 1     # ikinci tablo EKLENMEZ
    assert du.has_evidence_table(dilekce) is True


# ---------------------------------------------------------------- 7) tablolu dilekçe + sonradan ek
def test_tablolu_dilekcede_sonradan_eklenen_ek_uyarisi(tmp_path: Path) -> None:
    """KUSUR-11: tablo zaten varsa sonradan eklenen ek tabloya yazılmaz; kullanıcı uyarılır."""
    dilekce = _tablolu_dilekce_yaz(tmp_path)
    oturum = _oturum_kur(tmp_path, dilekce, ek_belge=True)
    oturum.decide(apply_fix=False, add_table=True)
    oturum.index()
    oturum.match()
    assert oturum.stage == SessionStage.MATCHED

    acikta = oturum.engine.matching.unmatched_documents
    assert acikta, "yapay davada açıkta kalan belge yok (test kurulumu bozuk)"
    u = acikta[0]
    annex = oturum.add_annex(u.document_id, u.segment_id,
                             title="Elden Teslim Tutanağı", subject="Teslimin yapıldığını")
    assert annex.is_user_added is True

    sonuc = oturum.export()
    assert oturum.stage == SessionStage.EXPORTED
    uyarilar = [w for w in sonuc.warnings if "delil tablosu zaten var" in w]
    assert uyarilar, sonuc.warnings
    assert "sonradan eklenen 1 ek tabloya yazılmadı, elle ekleyin" in uyarilar[0], uyarilar
    # Tablo GÜNCELLENMEZ (aşama 2): tablo içeren dilekçe olduğu gibi kalır, kopya üretilmez.
    guncel = tmp_path / "cikti" / f"{dilekce.stem}_guncel.docx"
    assert not guncel.is_file()
    assert len(Document(str(dilekce)).tables) == 1
