"""Uçtan uca EKLE akışı: dilekçe analizi -> numara düzeltme -> delil tablosu -> klasör indeksleme
-> otomatik bölme -> eşleştirme -> çeviri -> damgalı UYAP çıktısı.

UI aynı adımları kullanıcı onaylarıyla tek tek çağırır; bu modül onayların önceden verildiği
(toplu / test) senaryo içindir. Onay kararları ``PipelineOptions`` ile verilir.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from src import features
from src.gunluk_maske import gizli
from src.ai_local.document_splitter import segment_all
from src.ai_local.matcher import match_annexes
from src.models.schemas import (
    ClientDocument,
    ConsistencyReport,
    DocumentSegment,
    ExportConfig,
    ExportMode,
    ExportPlan,
    ExportResult,
    MatchingReport,
    PetitionAnalysis,
    TranslationResult,
)
from src.parsers.client_folder_indexer import ensure_pdf, index_client_folder
from src.parsers.docx_updater import apply_numbering_fix, has_evidence_table, inject_evidence_table
from src.parsers.petition_analyzer import analyze_petition, promote_suggestions
from src.plat import dosya as _plat_dosya
from src.pdf_engine.uyap_exporter import build_export_plan, export, prepare_translations

ProgressFn = Callable[[str], None]
log = logging.getLogger("ekle.pipeline")


@dataclass
class PipelineOptions:
    apply_numbering_fix: bool = True   # "Ek numaraları okuma sırasına göre düzeltilsin mi?" -> Evet
    inject_evidence_table: bool = True  # "HMK Delil Tablosu eklensin mi?" -> Evet
    use_llm: bool = True
    ocr: bool = True
    match_threshold: float = 60.0
    export_mode: ExportMode = ExportMode.SINGLE_MERGED
    translate: bool = True  # False: yabancı belgeler çevrilmeden (tek blok) çıktıya girer
    # "Dilekçede numaralı ek atfı yok; '… ekinde sunulan …' ile anılan belgeler ek olarak eklensin mi?" -> Evet
    accept_suggestions: bool = True
    # P1 (S25): önceki dilekçenin son ek numarası (0 = yok / ilk dilekçe); numaralar N+1'den başlar
    onceki_son_ek_no: int = 0


@dataclass
class PipelineResult:
    original_analysis: PetitionAnalysis
    consistency_report: ConsistencyReport
    final_analysis: PetitionAnalysis
    updated_petition: Path
    documents: list[ClientDocument]
    segments: list[DocumentSegment]
    matching: MatchingReport
    translations: dict[str, TranslationResult]
    plan: ExportPlan
    export: ExportResult
    log: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Yeniden kullanılabilir adım fonksiyonları (run_pipeline ve UI aynı adımları çağırır)
# --------------------------------------------------------------------------- #


def analyze_step(petition: Path, use_llm: bool = True, include_foreign=False,
                 petition_type_hint: Optional[str] = None, delil_modu: Optional[str] = None,
                 onceki_son_ek_no: int = 0, devam_cevabi: Optional[str] = None) -> PetitionAnalysis:
    """1) Dilekçe analizi ve tutarlılık denetimi (Karar 2).

    ``include_foreign``: başka belgenin eki gibi görünen atıflardan kullanıcının "bu dilekçenin eki" dedikleri
    ({(paragraf, karakter)} kümesi) ya da True (hepsi). ``petition_type_hint``: kural dilekçe türünü bulamazsa
    kullanılacak tür (Y4 model yedeği, denetleyici verir). ``delil_modu``: "Delil N" ile "Ek N" birlikte sorusunun
    cevabı ("ayri" | "tek" | None). ``onceki_son_ek_no`` (P1/S25): önceki dilekçenin son ek numarası (0 = yok);
    ``devam_cevabi``: "ekler EK-k'dan başlıyor" sorusunun cevabı ("evet" | "hayir" | None)."""
    started = time.perf_counter()
    analysis = analyze_petition(Path(petition), use_llm=use_llm, include_foreign=include_foreign,
                                petition_type_hint=petition_type_hint, delil_modu=delil_modu,
                                onceki_son_ek_no=onceki_son_ek_no, devam_cevabi=devam_cevabi)
    if analysis.foreign_references:
        # Gizlilik: günlüğe dilekçe metni (atıf bağlamı) yazılmaz, yalnız sayı (12.11 tam paket bulgusu)
        log.info("Başka belgenin eki gibi görünen %d atıf ek sayılmadı (sorulacak)", len(analysis.foreign_references))
    if analysis.candidate_references:
        log.info("Ek atfı olabilecek %d ifade ek sayılmadı (sorulacak)", len(analysis.candidate_references))
    if analysis.suggested_annexes:
        log.info("Numaralı ek atfı yok; 'ekinde sunulan' ifadesiyle anılan %d belge öneri olarak ayrıldı: %s",
                 len(analysis.suggested_annexes), gizli("; ".join(a.title for a in analysis.suggested_annexes)))
    log.info("Dilekçe: %d ek bulundu (%s); %d tutarlılık sorunu; %.1f sn",
             len(analysis.annexes), gizli(", ".join(f"EK-{a.annex_number} {a.title[:40]}" for a in analysis.annexes)),
             len(analysis.issues), time.perf_counter() - started)
    for issue in analysis.issues:
        log.info("   Sorun: %s", gizli(issue.message))
    return analysis


def fix_step(
    petition: Path,
    original: PetitionAnalysis,
    output_dir: Path,
    apply_fix: bool = True,
    inject_table: bool = True,
    use_llm: bool = True,
    progress: Optional[ProgressFn] = None,
    include_foreign=False,
    delil_modu: Optional[str] = None,
    onceki_son_ek_no: int = 0,
    devam_cevabi: Optional[str] = None,
) -> tuple[Path, PetitionAnalysis]:
    """2) Onaylanan düzeltmeler -> güncellenmiş dilekçe. Orijinal dosyanın üzerine yazılmaz.

    Dönüş: (güncel dilekçe yolu, güncel analiz).
    """
    petition, output_dir = Path(petition), Path(output_dir)
    note = progress or (lambda _m: None)
    current, analysis = petition, original
    stem = petition.stem
    if petition.suffix.lower() != ".docx" and (apply_fix or inject_table):
        # PDF / UDF / DOC / RTF / ODT dilekçe değiştirilemez: ekler yine hazırlanır, yalnız dilekçe düzenlemesi atlanır
        note("Dilekçe Word dosyası olmadığı için ek numarası düzeltmesi ve delil tablosu eklenmedi")
        return current, analysis
    if apply_fix and original.proposed_fix and not original.proposed_fix.is_noop:
        note("Ek numaraları okuma sırasına göre düzeltiliyor")
        current = apply_numbering_fix(petition, original, original.proposed_fix,
                                      output_dir / f"{stem}_numara_duzeltilmis{petition.suffix}")
        # Kullanıcının "bu dilekçenin eki" dediği şüpheli atıflar (paragraf, sıra) anahtarıyla tutulur;
        # numara düzeltmesi bu anahtarları değiştirmez.
        analysis = analyze_petition(current, use_llm=use_llm, include_foreign=include_foreign,
                                    petition_type_hint=original.petition_type, delil_modu=delil_modu,
                                    onceki_son_ek_no=onceki_son_ek_no, devam_cevabi=devam_cevabi)
    if inject_table and not has_evidence_table(current):
        note("HMK delil tablosu ekleniyor")
        current = inject_evidence_table(current, analysis.annexes,
                                        output_dir / f"{stem}_guncel{petition.suffix}")
        analysis = analysis.model_copy(update={"has_evidence_table": True})
    return current, analysis


def index_step(
    client_folder: Path, work_dir: Path, ocr: bool = True, use_llm: bool = True,
    progress: Optional[ProgressFn] = None,
) -> tuple[list[ClientDocument], list[DocumentSegment]]:
    """3) Müvekkil klasörü: indeksleme, OCR, otomatik bölme (Karar 1)."""
    note = progress or (lambda _m: None)
    note("Müvekkil klasörü taranıyor")
    docs = index_client_folder(Path(client_folder), Path(work_dir), ocr=ocr)
    note("Birleşik belgeler ayrıştırılıyor")
    docs = segment_all(docs, use_llm=use_llm)
    return docs, [s for d in docs for s in d.segments]


def match_step(analysis: PetitionAnalysis, docs: list[ClientDocument], threshold: float = 60.0,
               use_llm: bool = True) -> MatchingReport:
    """4) Eşleştirme + açıkta kalan belgeler (Karar 3)."""
    started = time.perf_counter()
    report = match_annexes(analysis, docs, threshold=threshold, use_llm=use_llm)
    names = {d.id: d.original_name for d in docs}
    for m in sorted(report.matches, key=lambda m: (m.annex_number, m.order_in_annex)):
        log.info("   EK-%d Belge %d ← %s (%%%.0f%s): %s", m.annex_number, m.order_in_annex,
                 names.get(m.document_id, "?"), m.confidence, ", çeviri" if m.translate else "", gizli(m.rationale))
    for u in report.unmatched_documents:
        log.info("   Açıkta: %s", u.filename)
    log.info("Eşleştirme: %d eşleşme, %d açıkta belge, %.1f sn", len(report.matches),
             len(report.unmatched_documents), time.perf_counter() - started)
    return report


def translate_step(
    matching: MatchingReport,
    docs: list[ClientDocument],
    work_dir: Path,
    use_llm: bool = True,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, TranslationResult]:
    """5a) translate=True olan eşleşmeleri çevirir (Karar 4). Anahtar: MatchResult.id."""
    if not features.yerel_ceviri_etkin():   # yerel çeviri askıda (src/features.py): hiçbir belge çevrilmez
        return {}
    work_dir = Path(work_dir)
    by_id = {d.id: d for d in docs}
    resolver = lambda d: ensure_pdf(d, work_dir)  # noqa: E731
    return prepare_translations(matching, by_id, work_dir / "ceviriler", use_llm=use_llm,
                                pdf_for_document=resolver, progress=progress)


def export_step(
    analysis: PetitionAnalysis,
    matching: MatchingReport,
    docs: list[ClientDocument],
    translations: dict[str, TranslationResult],
    output_dir: Path,
    work_dir: Path,
    mode: ExportMode = ExportMode.SINGLE_MERGED,
    petition_label: str = "",
    cancel: Optional[object] = None,
    petition_pdf: Optional[Path] = None,
    petition_refs=None,
) -> tuple[ExportPlan, ExportResult]:
    """5b) Damgalı UYAP çıktısı (Karar 4 + 5).

    ``cancel`` verilirse dışa aktarma içinde blok/dosya başına iptal denetlenir (KARAR K4).
    S27: ``petition_pdf`` verilirse dilekçe birleşik PDF'in başına eklenir ve ``petition_refs`` ((ek no, atıf)
    çiftleri) eklere bağlanır; verilmezse (varsayılan) çıktı öncekiyle aynıdır.
    """
    work_dir = Path(work_dir)
    by_id = {d.id: d for d in docs}
    resolver = lambda d: ensure_pdf(d, work_dir)  # noqa: E731
    plan = build_export_plan(analysis, matching, by_id, translations, pdf_for_document=resolver)
    cfg = ExportConfig(output_dir=Path(output_dir), mode=mode, include_petition=petition_pdf is not None)
    titles = {a.annex_number: a.title for a in analysis.annexes}
    return plan, export(plan, cfg, annex_titles=titles, petition_label=petition_label,
                        cancel=cancel, petition_pdf=petition_pdf, petition_refs=petition_refs)


def run_pipeline(
    petition: Path,
    client_folder: Path,
    output_dir: Path,
    work_dir: Optional[Path] = None,
    options: Optional[PipelineOptions] = None,
    progress: Optional[ProgressFn] = None,
) -> PipelineResult:
    opts = options or PipelineOptions()
    petition, client_folder, output_dir = Path(petition), Path(client_folder), Path(output_dir)
    work_dir = Path(work_dir) if work_dir else output_dir / "_calisma"
    if _plat_dosya.cikti_klasoru_uzun_mu(output_dir):
        raise ValueError("Çıktı klasörünün yolu çok uzun. Daha kısa bir klasör seçin.")
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    if _plat_dosya.uzun_mu(petition):
        petition = _plat_dosya.kisa_kopya(petition, work_dir, en_uzun_ad=50)
    log: list[str] = []

    def step(msg: str) -> None:
        log.append(msg)
        if progress:
            progress(msg)

    step("Dilekçe analiz ediliyor")
    original = analyze_step(petition, opts.use_llm, onceki_son_ek_no=opts.onceki_son_ek_no)
    if opts.accept_suggestions and original.suggested_annexes:
        original = promote_suggestions(original)
    report = original.consistency_report

    current, analysis = fix_step(petition, original, output_dir, opts.apply_numbering_fix,
                                 opts.inject_evidence_table, opts.use_llm, progress=step,
                                 onceki_son_ek_no=opts.onceki_son_ek_no)

    docs, segments = index_step(client_folder, work_dir, opts.ocr, opts.use_llm, progress=step)

    step("Ekler belgelerle eşleştiriliyor")
    matching = match_step(analysis, docs, opts.match_threshold, opts.use_llm)

    if not features.yerel_ceviri_etkin():     # yerel çeviri askıda: yabancı belgeler yalnız orijinal eklenir
        for _m in matching.matches:
            _m.translate = False
    step("Yabancı dildeki belgeler çevriliyor")
    translations = (translate_step(matching, docs, work_dir, opts.use_llm)
                    if opts.translate and features.yerel_ceviri_etkin() else {})
    step("UYAP çıktısı üretiliyor")
    plan, result = export_step(analysis, matching, docs, translations, output_dir, work_dir,
                               opts.export_mode, petition.name)

    return PipelineResult(
        original_analysis=original, consistency_report=report, final_analysis=analysis,
        updated_petition=current, documents=docs, segments=segments, matching=matching,
        translations=translations, plan=plan, export=result, log=log,
    )
