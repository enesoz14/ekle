from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pymupdf
import pytest

from src.models.schemas import (
    ClientDocument,
    DocumentSegment,
    ExportConfig,
    ExportMode,
    ExportPlan,
    ExportPlanItem,
    FileType,
    MatchingReport,
    MatchResult,
    MatchStatus,
    PageVariant,
    PetitionAnalysis,
    PetitionAnnex,
    TranslationResult,
)
from src.pdf_engine import translator_stamper as ts
from src.pdf_engine import uyap_exporter as ux

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "test_workspace" / "muvekkil_gelen_ham_dosyalar"
INV1 = RAW / "IMG_9921_inv1.pdf"
INV2 = RAW / "IMG_9922_inv2.pdf"

pytestmark = pytest.mark.skipif(not INV1.exists(), reason="test_workspace yok: setup_test_env.py çalıştırın")


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def client_doc(path: Path, language: str = "tr", segments=None) -> ClientDocument:
    data = path.read_bytes()
    with pymupdf.open(path) as d:
        n = len(d)
    doc = ClientDocument(path=path, original_name=path.name, file_type=FileType.PDF,
                         sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
                         page_count=n, language=language)
    if segments:
        doc.segments = [DocumentSegment(document_id=doc.id, source_file=path.name, page_start=a, page_end=b,
                                        language=lang) for a, b, lang in segments]
    return doc


def turkish_pdf(path: Path, pages: int = 1, label: str = "KİRA SÖZLEŞMESİ") -> Path:
    d = pymupdf.open()
    for i in range(pages):
        p = d.new_page()
        p.insert_text((60, 100), f"{label} sayfa {i + 1}", fontsize=14)
    d.save(path)
    return path


def fake_llm(monkeypatch):
    monkeypatch.setattr(ts.ollama_client, "model_available", lambda m, timeout=5.0: True)
    calls = []

    def gen(prompt, model=None, system=None, json_mode=False, temperature=0.0, timeout=0):
        calls.append(prompt)
        return "TİCARİ FATURA\nToplam Tutar: (çeviri)"

    monkeypatch.setattr(ts.ollama_client, "generate", gen)
    return calls


def red_texts(page) -> list[str]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            for s in line["spans"]:
                if s["color"] == 0xC80000 and s["text"].strip():
                    out.append(s["text"])
    return out


def analysis_for(annexes: dict[int, str]) -> PetitionAnalysis:
    return PetitionAnalysis(source_path=Path("dilekce.docx"), file_type=FileType.DOCX, full_text="",
                            annexes=[PetitionAnnex(annex_number=n, title=t) for n, t in annexes.items()])


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    """EK-1: Türkçe tek belge, EK-2: tek yabancı belge (çevirili), EK-3: iki fatura (çevirili)."""
    fake_llm(monkeypatch)
    kira = client_doc(turkish_pdf(tmp_path / "kira.pdf", pages=2))
    combo = tmp_path / "combo.pdf"
    d = pymupdf.open()
    d.insert_pdf(pymupdf.open(INV2))
    d.insert_pdf(pymupdf.open(INV1))
    d.save(combo)
    combo_doc = client_doc(combo, "en", segments=[(0, 0, "en"), (1, 1, "en")])
    inv1 = client_doc(INV1, "en")
    inv2 = client_doc(INV2, "en")
    docs = {x.id: x for x in (kira, combo_doc, inv1, inv2)}
    report = MatchingReport(matches=[
        # sıralama karışık verilir; for_annex düzenlemeli
        MatchResult(annex_number=3, document_id=inv2.id, confidence=90, rationale="r", order_in_annex=2,
                    translate=True),
        MatchResult(annex_number=1, document_id=kira.id, confidence=95, rationale="r"),
        MatchResult(annex_number=3, document_id=inv1.id, confidence=92, rationale="r", order_in_annex=1,
                    translate=True),
        MatchResult(annex_number=2, document_id=combo_doc.id, segment_id=combo_doc.segments[1].id,
                    confidence=80, rationale="r", translate=True),
        MatchResult(annex_number=3, document_id=kira.id, confidence=10, rationale="r", order_in_annex=3,
                    status=MatchStatus.USER_REJECTED),
    ])
    analysis = analysis_for({1: "Kira Sözleşmesi", 2: "İngilizce Yazışma", 3: "Liman Faturaları (Demuraj)"})
    tr = ux.prepare_translations(report, docs, tmp_path / "ceviri")
    plan = ux.build_export_plan(analysis, report, docs, tr)
    return dict(docs=docs, report=report, analysis=analysis, translations=tr, plan=plan, tmp=tmp_path,
                inv1=inv1, inv2=inv2, combo=combo_doc, kira=kira)


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #


def test_slugify():
    assert ux.slugify("Kira Sözleşmesi") == "Kira_Sozlesmesi"
    assert ux.slugify("İhtarname, Ödeme & Çek (2024)") == "Ihtarname_Odeme_Cek_2024"
    assert ux.slugify("ğüşıöç ĞÜŞİÖÇ") == "gusioc_GUSIOC"
    assert ux.slugify("") == "Ek"
    assert len(ux.slugify("Çok " * 40)) <= 40


def test_plan_order_and_variants(scenario):
    plan = scenario["plan"]
    assert [it.stamp_text for it in plan.items] == [
        "EK-1",
        "EK-2 TR", "EK-2 Orijinal",
        "EK-3 Belge No. 1 TR", "EK-3 Belge No. 1 Orijinal",
        "EK-3 Belge No. 2 TR", "EK-3 Belge No. 2 Orijinal",
    ]
    ExportPlan(items=plan.items)  # kendi doğrulayıcısından geçer
    kira = plan.items[0]
    assert (kira.page_start, kira.page_end) == (0, 1)  # segment_id=None -> belgenin tamamı
    ek2_orig = plan.items[2]
    assert ek2_orig.source_pdf.name == "combo.pdf" and (ek2_orig.page_start, ek2_orig.page_end) == (1, 1)
    assert plan.items[1].source_pdf.name.startswith("ceviri_")
    assert plan.items[3].annex_title == "Liman Faturaları (Demuraj)"
    assert all(it.docs_in_annex == 2 for it in plan.items[3:])  # reddedilen sayılmaz


def test_prepare_translations_keys_and_dedup(tmp_path, monkeypatch):
    calls = fake_llm(monkeypatch)
    inv = client_doc(INV1, "en")
    m1 = MatchResult(annex_number=1, document_id=inv.id, confidence=90, rationale="r", translate=True)
    m2 = MatchResult(annex_number=2, document_id=inv.id, confidence=90, rationale="r", translate=True)
    m3 = MatchResult(annex_number=3, document_id=inv.id, confidence=90, rationale="r", translate=False)
    tr = ux.prepare_translations(MatchingReport(matches=[m1, m2, m3]), {inv.id: inv}, tmp_path)
    assert set(tr) == {m1.id, m2.id}
    assert tr[m1.id] is tr[m2.id]
    assert len(calls) == 1


def test_prepare_translations_uses_ocr_text(tmp_path, monkeypatch):
    calls = fake_llm(monkeypatch)
    from src.models.schemas import PageText
    inv = client_doc(INV1, "en")
    inv.pages = [PageText(page_index=0, text="OCR TEXT FROM SCAN", ocr_applied=True)]
    m = MatchResult(annex_number=1, document_id=inv.id, confidence=90, rationale="r", translate=True)
    ux.prepare_translations(MatchingReport(matches=[m]), {inv.id: inv}, tmp_path)
    assert "OCR TEXT FROM SCAN" in calls[0]


def test_translate_without_translation_falls_back_to_single(tmp_path):
    inv = client_doc(INV1, "en")
    m = MatchResult(annex_number=4, document_id=inv.id, confidence=90, rationale="r", translate=True)
    plan = ux.build_export_plan(None, MatchingReport(matches=[m]), {inv.id: inv}, {})
    assert [it.variant for it in plan.items] == [PageVariant.SINGLE]
    assert plan.items[0].stamp_text == "EK-4" and plan.items[0].annex_title == "EK-4"


# --------------------------------------------------------------------------- #
# 2.9b — birebir aynı içerik (kopya dosya)
# --------------------------------------------------------------------------- #


def _kopya_cift(tmp_path) -> tuple[Path, Path]:
    """Birebir aynı içerikli iki ayrı adlı PDF (aynı baytlar → aynı sha256)."""
    import shutil

    a = tmp_path / "kira_asil.pdf"
    b = tmp_path / "kira_kopya.pdf"
    shutil.copyfile(INV1, a)
    shutil.copyfile(INV1, b)
    return a, b


def test_ayni_ekteki_kopya_plandan_cikarilir_ve_uyarir(tmp_path):
    a_yolu, b_yolu = _kopya_cift(tmp_path)
    a, b = client_doc(a_yolu, "en"), client_doc(b_yolu, "en")
    assert a.sha256 == b.sha256 and a.size_bytes == b.size_bytes > 0
    report = MatchingReport(matches=[
        MatchResult(annex_number=3, document_id=a.id, confidence=90, rationale="r", order_in_annex=1),
        MatchResult(annex_number=3, document_id=b.id, confidence=88, rationale="r", order_in_annex=2),
    ])
    docs = {a.id: a, b.id: b}
    plan = ux.build_export_plan(None, report, docs)

    assert len(plan.items) == 1
    assert plan.items[0].match_id == report.matches[0].id
    assert (plan.items[0].page_start, plan.items[0].page_end) == (0, plan.items[0].page_end)

    notes = ux.duplicate_notes(plan)
    assert len(notes) == 1
    assert notes[0] == (f"EK-3: '{b.original_name}', '{a.original_name}' ile birebir aynı; "
                        "ikinci kopya çıktıya eklenmedi.")

    cfg = ExportConfig(output_dir=tmp_path / "out", mode=ExportMode.SINGLE_MERGED,
                       include_toc=False, include_cover_pages=False)
    res = ux.export(plan, cfg)
    assert notes[0] in res.warnings
    assert len(pymupdf.open(res.merged_pdf)) == pymupdf.open(a_yolu).page_count  # tek kopya


def test_farkli_eklerdeki_kopya_korunur_ve_uyarilir(tmp_path):
    a_yolu, b_yolu = _kopya_cift(tmp_path)
    a, b = client_doc(a_yolu, "en"), client_doc(b_yolu, "en")
    report = MatchingReport(matches=[
        MatchResult(annex_number=2, document_id=a.id, confidence=90, rationale="r", order_in_annex=1),
        MatchResult(annex_number=5, document_id=b.id, confidence=88, rationale="r", order_in_annex=1),
    ])
    plan = ux.build_export_plan(None, report, {a.id: a, b.id: b})

    assert len(plan.items) == 2  # hiçbir şey çıkarılmaz
    assert [it.annex_number for it in plan.items] == [2, 5]
    notes = ux.duplicate_notes(plan)
    assert len(notes) == 1
    assert notes[0] == (f"'{b.original_name}' ile '{a.original_name}' birebir aynı ve "
                        "farklı eklerde (EK-2, EK-5); kontrol ediniz.")


def test_kopya_yoksa_plan_ve_uyarilar_degismez(tmp_path):
    a = client_doc(INV1, "en")
    b = client_doc(INV2, "en")
    assert a.sha256 != b.sha256
    report = MatchingReport(matches=[
        MatchResult(annex_number=1, document_id=a.id, confidence=90, rationale="r", order_in_annex=1),
        MatchResult(annex_number=1, document_id=b.id, confidence=88, rationale="r", order_in_annex=2),
    ])
    plan = ux.build_export_plan(None, report, {a.id: a, b.id: b})

    assert len(plan.items) == 2
    assert [it.doc_no for it in plan.items] == [1, 2]
    assert ux.duplicate_notes(plan) == []
    cfg = ExportConfig(output_dir=tmp_path / "out3", mode=ExportMode.SINGLE_MERGED,
                       include_toc=False, include_cover_pages=False)
    assert ux.export(plan, cfg).warnings == []


# --------------------------------------------------------------------------- #
# 8a — kopya elenince Belge No. yeniden hesaplanır
# --------------------------------------------------------------------------- #


def _basit_export(plan, klasor):
    """Damga okumak için fihrist/kapaksız birleşik PDF üretir."""
    cfg = ExportConfig(output_dir=klasor, mode=ExportMode.SINGLE_MERGED,
                       include_toc=False, include_cover_pages=False)
    res = ux.export(plan, cfg)
    return res, _stamp_pages_map(pymupdf.open(res.merged_pdf))


def test_kopya_elenince_numaralar_bosluk_birakmaz(tmp_path):
    """A + A-kopya + B -> "Belge No. 1", "Belge No. 2"; kapak parçası ana numarayı paylaşır."""
    a_yolu, b_yolu = _kopya_cift(tmp_path)
    a, b = client_doc(a_yolu, "en"), client_doc(b_yolu, "en")
    c = client_doc(INV2, "en")
    kapak = client_doc(turkish_pdf(tmp_path / "kapak.pdf", pages=1, label="KAPAK SAYFASI"))
    assert len({a.sha256, b.sha256}) == 1 and c.sha256 != a.sha256 and kapak.sha256 != a.sha256

    m_a = MatchResult(annex_number=3, document_id=a.id, confidence=90, rationale="r", order_in_annex=1)
    m_b = MatchResult(annex_number=3, document_id=b.id, confidence=88, rationale="r", order_in_annex=2)
    m_c = MatchResult(annex_number=3, document_id=c.id, confidence=85, rationale="r", order_in_annex=3)
    m_kapak = MatchResult(annex_number=3, document_id=kapak.id, confidence=70, rationale="r", order_in_annex=4,
                          part_of=m_a.id)
    report = MatchingReport(matches=[m_a, m_b, m_c, m_kapak])
    plan = ux.build_export_plan(None, report, {x.id: x for x in (a, b, c, kapak)})

    # kopya (b) elendi: a=1, c=2, kapak=1 (part_of ile ana belgenin numarasını paylaşır); ekte 2 belge var
    assert [it.doc_no for it in plan.items] == [1, 2, 1]
    assert {it.docs_in_annex for it in plan.items} == {2}
    assert m_b.id not in {it.match_id for it in plan.items}

    res, damgalar = _basit_export(plan, tmp_path / "out_8a_1")
    assert set(damgalar) == {"EK-3 Belge No. 1", "EK-3 Belge No. 2"}
    assert res.warnings == ux.duplicate_notes(plan) and len(res.warnings) == 1


def test_kopya_elenince_tek_belge_kalirsa_damga_ek_adi(tmp_path):
    a_yolu, b_yolu = _kopya_cift(tmp_path)
    a, b = client_doc(a_yolu, "en"), client_doc(b_yolu, "en")
    report = MatchingReport(matches=[
        MatchResult(annex_number=3, document_id=a.id, confidence=90, rationale="r", order_in_annex=1),
        MatchResult(annex_number=3, document_id=b.id, confidence=88, rationale="r", order_in_annex=2),
    ])
    plan = ux.build_export_plan(None, report, {a.id: a, b.id: b})

    assert len(plan.items) == 1
    assert plan.items[0].doc_no == 1 and plan.items[0].docs_in_annex == 1
    _, damgalar = _basit_export(plan, tmp_path / "out_8a_2")
    assert set(damgalar) == {"EK-3"}


def test_cevirili_kopya_tek_cift_olarak_kalir(tmp_path):
    a_yolu, b_yolu = _kopya_cift(tmp_path)
    a, b = client_doc(a_yolu, "en"), client_doc(b_yolu, "en")
    tr_pdf = turkish_pdf(tmp_path / "ceviri.pdf", pages=1, label="TÜRKÇE ÇEVİRİ")
    m_a = MatchResult(annex_number=3, document_id=a.id, confidence=90, rationale="r", order_in_annex=1,
                      translate=True)
    m_b = MatchResult(annex_number=3, document_id=b.id, confidence=88, rationale="r", order_in_annex=2,
                      translate=True)
    tr = {m_a.id: TranslationResult(document_id=a.id, segment_id=None, source_language="en",
                                    translated_text="çeviri", pdf_path=tr_pdf, model="sahte")}
    plan = ux.build_export_plan(None, MatchingReport(matches=[m_a, m_b]), {a.id: a, b.id: b}, tr)

    assert [it.variant for it in plan.items] == [PageVariant.TRANSLATION, PageVariant.ORIGINAL]
    assert {it.doc_no for it in plan.items} == {1}
    assert {it.docs_in_annex for it in plan.items} == {1}  # çevirili tek belge -> "EK-3 TR" / "EK-3 Orijinal"
    _, damgalar = _basit_export(plan, tmp_path / "out_8a_3")
    assert set(damgalar) == {"EK-3 TR", "EK-3 Orijinal"}
    assert damgalar["EK-3 TR"][0] < damgalar["EK-3 Orijinal"][0]


def test_farkli_ekteki_kopya_numarayi_degistirmez(tmp_path):
    a_yolu, b_yolu = _kopya_cift(tmp_path)
    a, b = client_doc(a_yolu, "en"), client_doc(b_yolu, "en")
    c = client_doc(INV2, "en")
    report = MatchingReport(matches=[
        MatchResult(annex_number=2, document_id=a.id, confidence=90, rationale="r", order_in_annex=1),
        MatchResult(annex_number=5, document_id=b.id, confidence=88, rationale="r", order_in_annex=1),
        MatchResult(annex_number=5, document_id=c.id, confidence=85, rationale="r", order_in_annex=2),
    ])
    plan = ux.build_export_plan(None, report, {x.id: x for x in (a, b, c)})

    assert [(it.annex_number, it.doc_no, it.docs_in_annex) for it in plan.items] == [(2, 1, 1), (5, 1, 2), (5, 2, 2)]
    notes = ux.duplicate_notes(plan)
    assert len(notes) == 1 and "kontrol ediniz" in notes[0]


# --------------------------------------------------------------------------- #
# Birleşik PDF
# --------------------------------------------------------------------------- #


def _stamp_pages_map(doc) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for i, p in enumerate(doc):
        reds = red_texts(p)
        assert len(reds) <= 1, f"sayfa {i}: birden fazla damga {reds}"
        for r in reds:
            found.setdefault(r, []).append(i)
    return found


def test_merged_pdf_order_stamps_toc_and_bookmarks(scenario):
    plan, tmp = scenario["plan"], scenario["tmp"]
    cfg = ExportConfig(output_dir=tmp / "out", mode=ExportMode.SINGLE_MERGED)
    res = ux.export(plan, cfg, petition_label="İstanbul 5. Asliye Ticaret Mahkemesi")
    assert res.merged_pdf == (tmp / "out" / "Dilekce_Ekleri.pdf").resolve()
    assert res.separate_files == [] and res.oversized_files == []
    doc = pymupdf.open(res.merged_pdf)
    assert res.total_pages == len(doc)
    texts = [p.get_text("text") for p in doc]

    # test_acceptance test 4 mantığı
    seq = ["EK-3 Belge No. 1 TR", "EK-3 Belge No. 1 Orijinal", "EK-3 Belge No. 2 TR", "EK-3 Belge No. 2 Orijinal"]
    idx = [next((i for i, t in enumerate(texts) if s in t), -1) for s in seq]
    assert -1 not in idx and idx == sorted(idx)

    # Daha katı: her damga yalnızca kendi bloğunun sayfalarında
    stamps = _stamp_pages_map(doc)
    for s in seq + ["EK-2 TR", "EK-2 Orijinal"]:
        pages_with_text = [i for i, t in enumerate(texts) if s in t]
        assert pages_with_text == stamps[s], s
    assert set(stamps) == {"EK-1", "EK-2 TR", "EK-2 Orijinal", *seq}
    assert len(stamps["EK-1"]) == 2  # 2 sayfalık Türkçe belge
    # içerik doğru blokta
    assert "INV-2025-01" in texts[stamps["EK-3 Belge No. 1 Orijinal"][0]]
    assert "INV-2025-02" in texts[stamps["EK-3 Belge No. 2 Orijinal"][0]]
    assert "INV-2025-01" in texts[stamps["EK-2 Orijinal"][0]]  # combo.pdf 2. segment
    assert "TÜRKÇE ÇEVİRİ" in texts[stamps["EK-3 Belge No. 1 TR"][0]]

    # Yapı: [fihrist][kapak1][EK-1 x2][kapak2][EK-2 TR][EK-2 Orj][kapak3][TR][Orj][TR][Orj]
    assert len(doc) == 1 + 1 + 2 + 1 + 2 + 1 + 4
    assert "EKLER FİHRİSTİ" in texts[0] and "İstanbul 5. Asliye Ticaret Mahkemesi" in texts[0]
    covers = {1: 1, 2: 4, 3: 7}
    for n, pi in covers.items():
        assert f"EK-{n}" in texts[pi] and red_texts(doc[pi]) == []
    assert "Liman Faturaları (Demuraj)" in texts[7] and "2 belge" in texts[7] and "çeviri" in texts[7]
    # Fihrist/kapak sayfalarında blok damga metinleri yok
    for pi in [0, *covers.values()]:
        for s in seq + ["EK-2 TR", "EK-2 Orijinal"]:
            assert s not in texts[pi]

    links = [l for l in doc[0].get_links() if l["kind"] == pymupdf.LINK_GOTO]
    assert [l["page"] for l in links] == [1, 4, 7]
    for l in links:
        assert l["from"].y0 > 100

    toc = doc.get_toc()
    assert toc[0] == [1, "Ekler Fihristi", 1]
    level1 = [e for e in toc if e[0] == 1][1:]
    assert [e[2] for e in level1] == [2, 5, 8]
    assert level1[2][1] == "EK-3 — Liman Faturaları (Demuraj)"
    level2 = {e[1]: e[2] for e in toc if e[0] == 2}
    assert level2["EK-3 Belge No. 2 Orijinal"] == stamps["EK-3 Belge No. 2 Orijinal"][0] + 1
    assert len(level2) == 7


def test_merged_without_toc_and_covers(scenario):
    cfg = ExportConfig(output_dir=scenario["tmp"] / "o2", include_toc=False, include_cover_pages=False)
    res = ux.export(scenario["plan"], cfg)
    doc = pymupdf.open(res.merged_pdf)
    assert len(doc) == 2 + 2 + 4
    assert all(len(red_texts(p)) == 1 for p in doc)
    assert doc.get_toc()[0] == [1, "EK-1 — Kira Sözleşmesi", 1]


def test_separate_folder(scenario):
    tmp = scenario["tmp"]
    cfg = ExportConfig(output_dir=tmp / "out", mode=ExportMode.SEPARATE_FOLDER)
    res = ux.export(scenario["plan"], cfg, annex_titles={2: "Yazışma (e-posta)"})
    assert res.merged_pdf is None
    names = [p.name for p in res.separate_files]
    assert names == ["EK-1_Kira_Sozlesmesi.pdf", "EK-2_Yazisma_e_posta.pdf", "EK-3_Liman_Faturalari_Demuraj.pdf"]
    for p in res.separate_files:
        assert p.parent == (tmp / "out" / "UYAP_Ekler").resolve() and p.exists()
    d3 = pymupdf.open(res.separate_files[2])
    assert [red_texts(p)[0] for p in d3] == [
        "EK-3 Belge No. 1 TR", "EK-3 Belge No. 1 Orijinal", "EK-3 Belge No. 2 TR", "EK-3 Belge No. 2 Orijinal"]
    assert "FİHRİST" not in "".join(p.get_text() for p in d3)
    assert res.total_pages == 2 + 2 + 4


def test_both_mode_compresses_and_flags_oversized(tmp_path):
    # Yüksek çözünürlüklü görsel içeren tek sayfalık PDF (~4 MB ham)
    big = tmp_path / "scan.pdf"
    d = pymupdf.open()
    p = d.new_page()
    pix = pymupdf.Pixmap(pymupdf.csGRAY, 2000, 2000, os.urandom(2000 * 2000), False)
    p.insert_image(p.rect, pixmap=pix)
    d.save(big)
    plan = ExportPlan(items=[ExportPlanItem(annex_number=1, annex_title="Taranmış Belge", doc_no=1,
                                            docs_in_annex=1, variant=PageVariant.SINGLE, source_pdf=big,
                                            page_start=0, page_end=0)])
    plain = ux.export(plan, ExportConfig(output_dir=tmp_path / "plain", mode=ExportMode.SINGLE_MERGED))
    plain_size = plain.merged_pdf.stat().st_size

    cfg = ExportConfig(output_dir=tmp_path / "both", mode=ExportMode.BOTH, max_file_size_mb=0.5)
    assert cfg.compress is True
    res = ux.export(plan, cfg)
    assert res.merged_pdf.exists() and len(res.separate_files) == 1
    assert res.separate_files[0].name == "EK-1_Taranmis_Belge.pdf"
    merged_size = res.merged_pdf.stat().st_size
    assert merged_size < plain_size * 0.6, (merged_size, plain_size)  # görseller 150 dpi'ye indirildi
    # Hâlâ 0.5 MB'ı aşan dosya varsa raporlanır; aşmayan raporlanmaz
    for f in [res.merged_pdf, *res.separate_files]:
        over = f.stat().st_size > 0.5 * 2**20
        assert (f in res.oversized_files) == over
    assert all("UYARI" in w for w in res.warnings)

    tiny = ExportConfig(output_dir=tmp_path / "tiny", mode=ExportMode.BOTH, max_file_size_mb=0.01)
    r2 = ux.export(plan, tiny)
    assert set(r2.oversized_files) == {r2.merged_pdf, *r2.separate_files}
    assert len(r2.warnings) == 2 and "sıkıştırmaya rağmen" in r2.warnings[0]


def test_never_writes_outside_output_dir(scenario):
    cfg = ExportConfig(output_dir=scenario["tmp"] / "safe", merged_filename="../kacak.pdf")
    with pytest.raises(ValueError):
        ux.export(scenario["plan"], cfg)
    assert not (scenario["tmp"] / "kacak.pdf").exists()


def test_empty_plan(tmp_path):
    res = ux.export(ExportPlan(), ExportConfig(output_dir=tmp_path))
    assert res.merged_pdf is None and res.warnings
