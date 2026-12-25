"""UYAP çıktısı: tek birleşik PDF (fihrist + ara kapak + yer imleri) / ayrı PDF klasörü /
sıkıştırma (Karar 5).

Akış:
    prepare_translations(report, documents, out_dir)  -> {match_id: TranslationResult}
    build_export_plan(analysis, report, documents, translations) -> ExportPlan
    export(plan, cfg, annex_titles)                   -> ExportResult

Çeviriler **MatchResult.id** ile anahtarlanır. Aynı (document_id, segment_id) birden fazla
eşleşmede geçse de yalnızca bir kez çevrilir; sözlükte her match_id aynı sonucu gösterir.
"""

from __future__ import annotations

import logging
import math
import os
import re
import unicodedata
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

import pymupdf

from src.models.schemas import (
    AnnexReference,
    ClientDocument,
    ExportConfig,
    ExportMode,
    ExportPlan,
    ExportPlanItem,
    ExportResult,
    MatchingReport,
    MatchResult,
    MatchStatus,
    PageVariant,
    PetitionAnalysis,
    TranslationResult,
)
from src import gunluk_maske
from src.pdf_engine import translator_stamper as ts

log = logging.getLogger(__name__)

PdfResolver = Callable[[ClientDocument], Path]
ProgressFn = Callable[[int, int, str], None]

# --------------------------------------------------------------------------- #
# UYAP boyut sınırı (D15 / KUSUR-16)
# UYAP'ın "10 MB"ı ONDALIK megabayttır (10.000.000 bayt), 10 MiB (10.485.760) değil.
# Sınırı hesaplayan bütün yerler (paketleme, sıkıştırma hedefi, 'sınır aşıldı' uyarısı)
# bu yardımcıları kullanır; böylece tek bir birim tanımı kalır.
# --------------------------------------------------------------------------- #
UYAP_MB_BAYT = 1_000_000        # UYAP "1 MB" = ondalık megabayt (ana oturum kararı, 31.10.2026)
UYAP_GUVENLIK_PAYI = 0.95       # paketleme/sıkıştırma hedefi: üst sınırın %95'i


def uyap_sinir_bayt(mb: float) -> int:
    """UYAP üst sınırını bayta çevirir (ondalık MB): 10.0 -> 10.000.000."""
    return int(round(float(mb) * UYAP_MB_BAYT))


def uyap_guvenli_sinir_bayt(mb: float) -> int:
    """Paketleme/sıkıştırma HEDEFİ: üst sınır × güvenlik payı: 10.0 -> 9.500.000."""
    return int(uyap_sinir_bayt(mb) * UYAP_GUVENLIK_PAYI)


def mb_ondalik(bayt: float) -> float:
    """Baytı ondalık MB'ye çevirir (sınırla aynı birim): 10.000.000 -> 10.0."""
    return float(bayt) / UYAP_MB_BAYT


_TR_FOLD = str.maketrans({
    "ş": "s", "Ş": "S", "ğ": "g", "Ğ": "G", "ı": "i", "İ": "I",
    "ö": "o", "Ö": "O", "ü": "u", "Ü": "U", "ç": "c", "Ç": "C",
})


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def slugify(title: str, max_len: int = 40) -> str:
    """'Kira Sözleşmesi (2024)' -> 'Kira_Sozlesmesi_2024'. Türkçe ASCII katlama, noktalama atılır."""
    s = unicodedata.normalize("NFC", title or "").replace(" ", " ").translate(_TR_FOLD)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9\s_-]+", "", s)
    s = re.sub(r"[\s-]+", "_", s.strip())
    s = re.sub(r"_+", "_", s).strip("_")
    if len(s) > max_len:
        s = s[:max_len].rstrip("_")
    return s or "Ek"


def _default_pdf(doc: ClientDocument) -> Path:
    return Path(doc.path)


def _match_range(match: MatchResult, doc: ClientDocument, pdf_path: Path) -> tuple[int, int]:
    """Eşleşmenin 0 tabanlı kapsayıcı sayfa aralığı; segment_id=None -> belgenin tamamı."""
    if match.segment_id:
        seg = next((s for s in doc.segments if s.id == match.segment_id), None)
        if seg is None:
            raise ValueError(f"Segment bulunamadı: {match.segment_id} (belge {doc.original_name})")
        return seg.page_start, seg.page_end
    n = doc.page_count
    if not n:
        with pymupdf.open(pdf_path) as d:
            n = len(d)
    return 0, max(n - 1, 0)


def _match_language(match: MatchResult, doc: ClientDocument) -> str:
    if match.segment_id:
        seg = next((s for s in doc.segments if s.id == match.segment_id), None)
        if seg is not None:
            return seg.language
    return doc.language


def _pdf_page_count(path: Path) -> int:
    with pymupdf.open(path) as d:
        return len(d)


# --------------------------------------------------------------------------- #
# Çeviri hazırlığı
# --------------------------------------------------------------------------- #


def prepare_translations(
    report: MatchingReport,
    documents: Mapping[str, ClientDocument],
    out_dir: Path,
    use_llm: bool = True,
    pdf_for_document: Optional[PdfResolver] = None,
    progress: Optional[ProgressFn] = None,
) -> dict[str, TranslationResult]:
    """translate=True olan (reddedilmemiş) her eşleşmeyi çevirir. Anahtar: MatchResult.id.

    Aynı (document_id, segment_id) tek kez çevrilir. Belgenin OCR metni (ClientDocument.pages)
    varsa o kullanılır; yoksa PDF'ten metin çıkarılır.
    """
    resolve = pdf_for_document or _default_pdf
    todo = [m for m in report.matches if m.translate and m.status != MatchStatus.USER_REJECTED]
    cache: dict[tuple[str, Optional[str]], TranslationResult] = {}
    out: dict[str, TranslationResult] = {}
    for i, m in enumerate(todo, 1):
        key = (m.document_id, m.segment_id)
        if key not in cache:
            doc = documents[m.document_id]
            pdf = resolve(doc)
            a, b = _match_range(m, doc, pdf)
            if progress:
                progress(i, len(todo), f"Çevriliyor: {doc.original_name} ({a + 1}-{b + 1})")
            page_texts = [p.text for p in doc.pages if a <= p.page_index <= b]
            src_text = "\n\n".join(page_texts) if any(t.strip() for t in page_texts) else None
            cache[key] = ts.translate_segment(
                pdf, a, b, doc.id, m.segment_id, _match_language(m, doc), Path(out_dir),
                use_llm=use_llm, source_text=src_text, source_label=doc.original_name,
            )
        out[m.id] = cache[key]
    return out


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 2.9b — kopya notları
# --------------------------------------------------------------------------- #
# ExportPlan şemasında uyarı alanı yok (şema değiştirilmiyor). Bu yüzden
# build_export_plan ürettiği kopya notlarını planın imzasıyla küçük ve sınırlı bir
# bellekte tutar; export() aynı planı yeniden tarayarak notları ExportResult.warnings'e taşır.

# Not: bu yapı kilitlenmez; uygulama plan üretimini tek iş parçacığında (arayüz iş parçacığı)
# yapar, ayrıca sınırlı boyutu sayesinde yarış durumunda yalnız uyarı kaybı olur (davranış değişmez).
_KOPYA_NOTLARI: "OrderedDict[tuple, list[str]]" = OrderedDict()
_KOPYA_NOTLARI_SINIR = 8


def _plan_imzasi(plan: ExportPlan) -> tuple:
    """Planı yeniden tarar: kalem sırası + kimlik bilgileri."""
    return tuple(
        (str(it.source_pdf), it.page_start, it.page_end, str(it.variant.value), it.annex_number, it.doc_no,
         it.match_id or "")
        for it in plan.items
    )


def _remember_duplicate_notes(plan: ExportPlan, notes: list[str]) -> None:
    key = _plan_imzasi(plan)
    if not notes:
        _KOPYA_NOTLARI.pop(key, None)
        return
    _KOPYA_NOTLARI[key] = list(notes)
    _KOPYA_NOTLARI.move_to_end(key)
    while len(_KOPYA_NOTLARI) > _KOPYA_NOTLARI_SINIR:
        _KOPYA_NOTLARI.popitem(last=False)


def duplicate_notes(plan: ExportPlan) -> list[str]:
    """Plan için build_export_plan'ın ürettiği kopya uyarıları (yoksa boş liste)."""
    return list(_KOPYA_NOTLARI.get(_plan_imzasi(plan), []))


def build_export_plan(
    analysis: Optional[PetitionAnalysis],
    report: MatchingReport,
    documents: Mapping[str, ClientDocument],
    translations: Optional[Mapping[str, TranslationResult]] = None,
    pdf_for_document: Optional[PdfResolver] = None,
) -> ExportPlan:
    """Ek numarası sırasıyla, her ekte Belge No. sırasıyla blok listesi üretir.

    * Reddedilen eşleşmeler atlanır (``report.for_annex``).
    * ``match.translate`` ve ``translations[match.id]`` (pdf_path dolu) varsa:
      TRANSLATION (çeviri PDF'inin tüm sayfaları) + hemen ardından ORIGINAL; aksi halde SINGLE.
    * ``translations`` MatchResult.id ile anahtarlanır.
    * ``pdf_for_document``: ClientDocument -> PDF yolu (docx/görsel için dönüştürülmüş PDF).
      Verilmezse ``doc.path`` kullanılır.
    * 2.9b: Aynı ekte aynı ``sha256`` + aynı sayfa aralığını taşıyan ikinci belge plandan
      çıkarılır (uyarı ``duplicate_notes()`` ile ``export()`` sonucuna taşınır). Aynı içerik
      farklı eklerdeyse hiçbir şey çıkarılmaz; yalnız uyarı üretilir.
    * 8a: Belge No. / ``docs_in_annex`` kopya elemesinden SONRA hesaplanır; böylece kopya çıkınca
      numaralarda boşluk kalmaz (A + A-kopya + B -> "Belge No. 1", "Belge No. 2"). ``part_of``
      (kapak/devam parçası) kuralı korunur; ekte tek belge kalırsa damga ``EK-N`` olur.
    """
    resolve = pdf_for_document or _default_pdf
    translations = translations or {}
    titles: dict[int, str] = {}
    etiketler: dict[int, str] = {}      # P4: dilekçedeki yabancı/tahkim etiketi ("Exhibit C-1"); yoksa "EK-N"
    if analysis is not None:
        for a in analysis.annexes:
            titles.setdefault(a.annex_number, a.title)
            if a.etiket:
                etiketler.setdefault(a.annex_number, a.etiket)
    numbers = sorted(set(titles) | {m.annex_number for m in report.matches})

    items: list[ExportPlanItem] = []
    # 2.9b: AYNI ek içinde birebir aynı içerik (sha256) + aynı sayfa aralığı ikinci kez eklenmez.
    # ek_gorulen[ek no][içerik anahtarı] -> o içeriği ilk taşıyan belgenin adı
    ek_gorulen: dict[int, dict[tuple, str]] = {}
    # sha256 -> [(ek no, belge adı)] (belge sırasıyla); farklı ek uyarısı için
    # KUSUR-56: anahtar (sha, sayfa aralığı, ...) — aynı dosyanın FARKLI parçaları farklı eklerde
    # birebir aynı sayılmaz.
    sha_ekler: dict[tuple, list[tuple[int, str]]] = {}
    notes: list[str] = []

    def _not_yaz(metin: str) -> None:
        if metin not in notes:
            notes.append(metin)

    def _icerik_anahtari(variant: PageVariant, page_start: int, page_end: int, sha: str) -> tuple:
        # TRANSLATION ayrı tutulur: aynı sha256'lı çeviri ve orijinal bloğu birbirini düşürmesin.
        return (sha, page_start, page_end, variant == PageVariant.TRANSLATION)

    # 8a: Belge No. ancak kopya elemesi BİTTİKTEN sonra, plana giren belgeler üzerinden hesaplanır;
    # bu yüzden önce belge başına ham bloklar toplanır, numaralama sonra yapılır.
    for n in numbers:
        matches = report.for_annex(n)
        if not matches:
            continue
        title = titles.get(n, "") or f"EK-{n}"
        gorulen = ek_gorulen.setdefault(n, {})
        # (eşleşme, [(tür, kaynak PDF, sayfa başı, sayfa sonu), ...]) — kopya elenince buraya girmez
        secilen: list[tuple[MatchResult, list[tuple[PageVariant, Path, int, int]]]] = []
        for m in matches:
            doc = documents[m.document_id]
            pdf = Path(resolve(doc))
            a, b = _match_range(m, doc, pdf)
            tr = translations.get(m.id) if m.translate else None
            yeni: list[tuple[PageVariant, Path, int, int]] = []
            if tr is not None and tr.pdf_path is not None:
                tpdf = Path(tr.pdf_path)
                yeni.append((PageVariant.TRANSLATION, tpdf, 0, max(_pdf_page_count(tpdf) - 1, 0)))
                yeni.append((PageVariant.ORIGINAL, pdf, a, b))
            else:
                yeni.append((PageVariant.SINGLE, pdf, a, b))

            sha = (doc.sha256 or "").strip()
            tekillestirilebilir = bool(sha) and doc.size_bytes > 0
            if tekillestirilebilir:
                anahtarlar = [_icerik_anahtari(tur, bas, son, sha) for tur, _, bas, son in yeni]
                # Çeviri/orijinal çiftinin yalnız bir yarısı düşerse plan doğrulayıcısı kırılır:
                # bu yüzden ya hepsi düşer ya hepsi kalır.
                if all(k in gorulen for k in anahtarlar):
                    for k in anahtarlar:
                        _not_yaz(f"{etiketler.get(n) or f'EK-{n}'}: '{doc.original_name}', '{gorulen[k]}' ile birebir aynı; "
                                 "ikinci kopya çıktıya eklenmedi.")
                    kayitlar = sha_ekler.setdefault(anahtarlar[-1], [])
                    if (n, doc.original_name) not in kayitlar:
                        kayitlar.append((n, doc.original_name))
                    continue
                for k in anahtarlar:
                    gorulen.setdefault(k, doc.original_name)
                kayitlar = sha_ekler.setdefault(anahtarlar[-1], [])
                if (n, doc.original_name) not in kayitlar:
                    kayitlar.append((n, doc.original_name))
            secilen.append((m, yeni))

        # 8a: numaralama kopya elendikten sonra; kapak/devam parçaları (part_of) ana belgenin
        # numarasını ve damgasını paylaşmaya devam eder. Ekte tek belge kalırsa damga "EK-N"
        # (çeviri varsa "EK-N TR" / "EK-N Orijinal") olur.
        giren = {m.id for m, _ in secilen}
        ana_belgeler = [m for m, _ in secilen if not (m.part_of and m.part_of in giren)]
        numara = {m.id: k for k, m in enumerate(ana_belgeler, 1)}
        for m, _ in secilen:
            if m.id not in numara:
                numara[m.id] = numara.get(m.part_of, 1)
        total = len(ana_belgeler)

        for m, bloklar in secilen:
            doc_no = numara[m.id]
            if m.translate:
                tr = translations.get(m.id)
                if tr is None or tr.pdf_path is None:
                    log.warning("EK-%s Belge %s için çeviri yok; tek blok olarak eklendi", n, doc_no)
            common = dict(annex_number=n, annex_title=title, doc_no=doc_no, docs_in_annex=total, match_id=m.id,
                          annex_label=etiketler.get(n, ""))
            for tur, kaynak, bas, son in bloklar:
                items.append(ExportPlanItem(variant=tur, source_pdf=kaynak, page_start=bas, page_end=son, **common))

    # AYNI içerik FARKLI eklerde: hiçbir şey çıkarılmaz, yalnız uyarılır.
    for sha, kayitlar in sha_ekler.items():
        ilk_ek, ilk_ad = kayitlar[0]
        for n, ad in kayitlar[1:]:
            if n == ilk_ek:
                continue
            _not_yaz(f"'{ad}' ile '{ilk_ad}' birebir aynı ve farklı eklerde "
                     f"({etiketler.get(ilk_ek) or f'EK-{ilk_ek}'}, {etiketler.get(n) or f'EK-{n}'}); kontrol ediniz.")

    plan = ExportPlan(items=items)
    _remember_duplicate_notes(plan, notes)
    return plan


# --------------------------------------------------------------------------- #
# Fihrist / ara kapak
# --------------------------------------------------------------------------- #

_A4 = pymupdf.paper_rect("a4")
_TOC_LINES_PER_PAGE = 26
_TOC_FIRST_Y = 150.0
_TOC_LEAD = 24.0


def _annex_groups(plan: ExportPlan) -> "OrderedDict[int, list[ExportPlanItem]]":
    groups: OrderedDict[int, list[ExportPlanItem]] = OrderedDict()
    for it in plan.items:
        groups.setdefault(it.annex_number, []).append(it)
    return groups


def _centered(page: pymupdf.Page, y: float, text: str, size: float, bold: bool = False, color=(0, 0, 0)) -> None:
    f = ts.get_fonts()
    font = f.bold if bold else f.reg
    lines = ts.wrap_line(text, font, size, page.rect.width - 120)
    for ln in lines:
        w = font.text_length(ln, fontsize=size)
        f.put(page, ((page.rect.width - w) / 2, y), ln, size, bold=bold, color=color)
        y += size * 1.35


def etiket_of(items: list[ExportPlanItem]) -> str:
    """P4: ekin görünen etiketi: dilekçedeki yabancı/tahkim etiketi ("Exhibit C-1") ya da "EK-N"."""
    for it in items:
        if it.annex_label:
            return it.annex_label
    return f"EK-{items[0].annex_number}"


def baslik_satiri(items: list[ExportPlanItem], title: str) -> str:
    """Fihrist/yer imi satırı: "EK-3 — Başlık"; özel etiketli ekte başlık etiketin kendisiyse yalnız etiket."""
    lab = etiket_of(items)
    return lab if (items[0].annex_label and title.strip() == lab) else f"{lab} — {title}"


def etiket_dosya_adi(label: str) -> str:
    """Etiketi dosya adına uygun yazar ("Exhibit C-1" -> "Exhibit_C-1")."""
    return re.sub(r'[\\/:*?"<>|{}\s]+', "_", label).strip("_")


def _draw_cover(page: pymupdf.Page, annex_number: int, title: str, items: list[ExportPlanItem]) -> None:
    """Ek-düzeyi ara kapak. Blok damga metinleri (ör. 'EK-3 Belge No. 1 TR') burada YAZILMAZ."""
    h = page.rect.height
    n_docs = max(it.docs_in_annex for it in items)
    has_tr = any(it.variant == PageVariant.TRANSLATION for it in items)
    page.draw_rect(pymupdf.Rect(60, h * 0.30, page.rect.width - 60, h * 0.30 + 2), color=None,
                   fill=(0.78, 0, 0))
    _centered(page, h * 0.30 + 70, etiket_of(items), 48, bold=True, color=(0.78, 0, 0))
    if not (items[0].annex_label and title.strip() == items[0].annex_label):
        _centered(page, h * 0.30 + 125, title, 20, bold=True)
    _centered(page, h * 0.30 + 175, f"Bu ek {n_docs} belgeden oluşmaktadır.", 12, color=(0.25, 0.25, 0.25))
    if has_tr:
        _centered(page, h * 0.30 + 197,
                  "Yabancı dildeki belgelerin Türkçe çevirileri, orijinallerinin hemen önünde sunulmuştur.",
                  10.5, color=(0.25, 0.25, 0.25))
    pages = sum(it.page_end - it.page_start + 1 for it in items if it.variant != PageVariant.TRANSLATION)
    _centered(page, h * 0.30 + 230, f"Orijinal belge sayfa sayısı: {pages}", 10, color=(0.4, 0.4, 0.4))


def _toc_hit_rects(page_width: float, count: int) -> list[pymupdf.Rect]:
    return [pymupdf.Rect(58, _TOC_FIRST_Y + j * _TOC_LEAD - 13, page_width - 58, _TOC_FIRST_Y + j * _TOC_LEAD + 6)
            for j in range(count)]


def _add_toc_links(doc: pymupdf.Document, toc_pages: int, entries: list[tuple[int, str, int, int]],
                   ilk_sayfa: int = 0) -> None:
    """Fihrist satırlarına hedef ekin ilk sayfasına (ara kapak ya da ilk blok) giden LINK_GOTO ekler.

    ``ilk_sayfa``: fihristin belgedeki ilk sayfası (S27: başa dilekçe eklenmişse dilekçe sayfa sayısı; varsayılan 0)."""
    for k in range(toc_pages):
        page = doc[ilk_sayfa + k]
        chunk = entries[k * _TOC_LINES_PER_PAGE:(k + 1) * _TOC_LINES_PER_PAGE]
        for rect, (_, _, _, target) in zip(_toc_hit_rects(page.rect.width, len(chunk)), chunk):
            page.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": target,
                              "to": pymupdf.Point(0, 0), "zoom": 0})


def _draw_toc_text(doc: pymupdf.Document, toc_pages: int, entries: list[tuple[int, str, int, int]],
                   petition_label: str, labels: Optional[Mapping[int, str]] = None) -> None:
    """entries: (annex_number, title, n_docs, target_page_index). Yalnızca ek düzeyi satırlar yazılır."""
    f = ts.get_fonts()
    for k in range(toc_pages):
        page = doc[k]
        w = page.rect.width
        y = 95.0
        if k == 0:
            _centered(page, y, "EKLER FİHRİSTİ", 20, bold=True)
            if petition_label:
                _centered(page, y + 24, petition_label, 10.5, color=(0.3, 0.3, 0.3))
        else:
            _centered(page, y, "EKLER FİHRİSTİ (devam)", 14, bold=True)
        page.draw_line((60, 128), (w - 60, 128), color=(0.6, 0.6, 0.6), width=0.6)
        chunk = entries[k * _TOC_LINES_PER_PAGE:(k + 1) * _TOC_LINES_PER_PAGE]
        y = _TOC_FIRST_Y
        for annex_number, title, n_docs, target in chunk:
            ozel = (labels or {}).get(annex_number)
            label = (ozel if title.strip() == ozel else f"{ozel} — {title}") if ozel else f"EK-{annex_number} — {title}"
            suffix = f"  ({n_docs} belge)" if n_docs > 1 else ""
            right = f"{target + 1}"
            rw = f.reg.text_length(right, fontsize=11)
            maxw = w - 120 - rw - 30
            text = label + suffix
            while f.reg.text_length(text, fontsize=11) > maxw and len(text) > 4:
                text = text[:-2].rstrip() + "…"
                if text.endswith("……"):
                    text = text[:-1]
            f.put(page, (60, y), text, 11, color=(0, 0, 0.55))
            f.put(page, (w - 60 - rw, y), right, 11)
            tw = f.reg.text_length(text, fontsize=11)
            dots_x0, dots_x1 = 60 + tw + 8, w - 60 - rw - 8
            if dots_x1 > dots_x0:
                page.draw_line((dots_x0, y), (dots_x1, y), color=(0.7, 0.7, 0.7), width=0.5, dashes="[1 3] 0")
            y += _TOC_LEAD


# --------------------------------------------------------------------------- #
# Kaydetme / sıkıştırma
# --------------------------------------------------------------------------- #


def _ek_no_genisligi(numaralar) -> int:
    """Ayrı PDF adlarındaki sıfır dolgusu genişliği.

    Yalnız en büyük ek numarası >= 10 ise dolgu uygulanır (10-99 ekte 2,
    100+ ekte 3 hane); aksi halde ad "EK-1_..." biçiminde kalır. Böylece
    dosya gezgini/UYAP yükleme penceresindeki sözlüksel sıra sayısal sıraya uyar.
    """
    numaralar = list(numaralar)
    en_buyuk = max(numaralar) if numaralar else 0
    return len(str(en_buyuk)) if en_buyuk >= 10 else 1


def _inside(path: Path, root: Path) -> Path:
    p = path.resolve()
    r = root.resolve()
    if p != r and r not in p.parents:
        raise ValueError(f"Çıktı yolu çıkış klasörünün dışında: {p}")
    return p


def _gecici_yol(path: Path, ek: str) -> Path:
    """Hedefin yanında, bu çalıştırmaya ait geçici yolu üretir (ör. ``EK-1_x.pdf.tmp``)."""
    return path.with_name(path.name + ek)


def _save(doc: pymupdf.Document, path: Path, cfg: ExportConfig, warnings: list[str],
          gecici: Optional[list[Path]] = None,
          yedekler: Optional[dict[Path, Path]] = None) -> bool:
    """Kaydeder; sıkıştırma açıksa boyut sınırını uygular. Sınır içindeyse True.

    Yazım atomiktir (D3 / KUSUR-3): önce ``<ad>.tmp`` dosyasına yazılır (gerekirse sıkıştırma
    da bu geçici dosya üzerinde yapılır), sonra ``os.replace`` ile hedefe konur. Hedef daha
    önce varsa (önceki turdan geçerli çıktı) ``<ad>.tmp.eski`` yedeğine taşınır; iptal
    durumunda ``_kismi_ciktilari_sil`` bu yedeği geri koyar. Üretilen geçici yollar
    ``gecici``/``yedekler`` ile izlenir; temizlik yalnız bu çalıştırmanın dosyalarına dokunur.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    limit = uyap_sinir_bayt(cfg.max_file_size_mb)   # D15: ondalık MB (10 MB = 10.000.000 bayt)
    gecici = [] if gecici is None else gecici
    tmp = _gecici_yol(path, ".tmp")
    gecici.append(tmp)
    doc.save(tmp, garbage=4 if cfg.compress else 3, deflate=True, clean=cfg.compress,
             deflate_images=cfg.compress, deflate_fonts=cfg.compress)
    if cfg.compress and tmp.stat().st_size > limit:
        before = tmp.stat().st_size
        try:
            if hasattr(doc, "rewrite_images"):
                dpi = cfg.image_dpi_on_compress
                doc.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=75)
            else:  # pragma: no cover - eski PyMuPDF
                _rasterize_image_pages(doc, cfg.image_dpi_on_compress)
            tmp2 = _gecici_yol(path, ".tmp2")
            gecici.append(tmp2)
            doc.save(tmp2, garbage=4, deflate=True, clean=True, deflate_images=True, deflate_fonts=True)
            os.replace(tmp2, tmp)
        except Exception as exc:
            warnings.append(f"Görsel sıkıştırma başarısız ({path.name}): {exc}")
        after = tmp.stat().st_size
        log.info("Sıkıştırma %s: %.1f MB -> %.1f MB", path.name, mb_ondalik(before), mb_ondalik(after))
    boyut = tmp.stat().st_size
    if path.exists():
        yedek = _gecici_yol(path, ".tmp.eski")
        os.replace(path, yedek)          # önceki geçerli çıktı yedeğe; iptalde geri konur
        gecici.append(yedek)
        if yedekler is not None:
            yedekler[path] = yedek
    os.replace(tmp, path)
    return boyut <= limit


def _rasterize_image_pages(doc: pymupdf.Document, dpi: int) -> None:  # pragma: no cover
    for i in range(len(doc)):
        page = doc[i]
        if not page.get_images() or page.get_text().strip():
            continue
        pix = page.get_pixmap(dpi=dpi)
        r = page.rect
        doc.delete_page(i)
        np_ = doc.new_page(i, width=r.width, height=r.height)
        np_.insert_image(r, stream=pix.tobytes("jpeg", jpg_quality=75))


# --------------------------------------------------------------------------- #
# Dışa aktarma
# --------------------------------------------------------------------------- #


def _iptal_kontrol(cancel: Optional[object]) -> None:
    """İptal token'ı verilmişse ``check()`` ile denetler (KARAR K4).

    Token duck-typed bir nesnedir (`cancelled` özelliği + `check()`); hata türünü token
    kendisi fırlatır (arayüzdeki ``Cancelled``). Böylece pdf_engine katmanı arayüz
    katmanına bağımlı olmaz; ``cancel=None`` ile davranış eskisi gibidir.
    """
    if cancel is not None:
        cancel.check()


def _kismi_ciktilari_sil(yazilanlar: list[Path],
                         gecici: Optional[list[Path]] = None,
                         yedekler: Optional[dict[Path, Path]] = None) -> None:
    """İptalde bu çalıştırmanın yazdıklarını geri alır/siler (D3 / KUSUR-3).

    - Üzerine yazılmış bir çıktı varsa **yedeğinden geri konur** (önceki geçerli çıktı korunur).
    - Bu çalıştırmada yeni oluşturulan çıktılar silinir.
    - Yalnız bu çalıştırmanın izlediği geçici (``.tmp*``) yollar silinir; çıktı klasöründeki
      kullanıcı dosyalarına (ör. ``notlarim.tmpl``) hiç dokunulmaz (eski ``rglob`` taraması kaldırıldı).
    """
    yedekler = yedekler or {}
    for p in yazilanlar:
        p = Path(p)
        yedek = yedekler.get(p)
        try:
            if yedek is not None and Path(yedek).exists():
                os.replace(yedek, p)          # eski geçerli çıktıyı geri koy
            else:
                p.unlink(missing_ok=True)     # bu çalıştırmanın yeni çıktısı
        except OSError:  # pragma: no cover - kilitli dosya
            log.warning("Yarım çıktı geri alınamadı/silinemedi: %s", p)
    _gecici_temizle(gecici or [])


def _gecici_temizle(yollar) -> None:
    """İzlenen geçici yolları sessizce siler (yalnız bu çalıştırmanın ürettikleri)."""
    for tmp in yollar:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:  # pragma: no cover - kilitli dosya
            log.warning("Geçici dosya silinemedi: %s", tmp)


def _render_blocks(plan: ExportPlan, cfg: ExportConfig,
                   warnings: Optional[list[str]] = None,
                   cancel: Optional[object] = None) -> list[pymupdf.Document]:
    """Her plan öğesi için damgalı, ölçeklenmiş blok belgesi (plan sırasıyla).

    ``warnings`` verilirse katman uyarıları (yapışkan not / e-imza / karartma) bu listeye eklenir.
    ``cancel`` verilirse her blok öncesinde iptal denetlenir (KARAR K4).
    """
    cache: dict[Path, pymupdf.Document] = {}
    blocks: list[pymupdf.Document] = []
    try:
        for it in plan.items:
            _iptal_kontrol(cancel)
            src = cache.get(it.source_pdf)
            if src is None:
                src = cache[it.source_pdf] = pymupdf.open(it.source_pdf)
            if warnings is not None:
                for u in ts.katman_uyarilari(src, it.page_start, it.page_end):
                    if u not in warnings:
                        warnings.append(u)
            blocks.append(ts.stamp_pages(src, it.page_start, it.page_end, it.stamp_text, cfg))
    finally:
        for d in cache.values():
            d.close()
    return blocks


def export(
    plan: ExportPlan,
    cfg: ExportConfig,
    annex_titles: Optional[Mapping[int, str]] = None,
    petition_label: str = "",
    cancel: Optional[object] = None,
    petition_pdf: Optional[Path] = None,
    petition_refs: Optional[Sequence[tuple[int, "AnnexReference"]]] = None,
) -> ExportResult:
    """ExportPlan'ı cfg.mode'a göre birleşik PDF ve/veya ayrı PDF klasörü olarak yazar.

    S27: ``cfg.include_petition`` açık ve ``petition_pdf`` verilmişse birleşik PDF'in BAŞINA dilekçe eklenir;
    ``petition_refs`` ((ek no, atıf) çiftleri) dilekçedeki yerlerinde ekin ilk sayfasına bağlanır. Seçenek
    kapalıyken (varsayılan) çıktı öncekiyle aynıdır.

    12.11: ``UYAP_PACKED`` modunda dosyalar alt klasörsüz, doğrudan ``cfg.output_dir``'e yazılır ve (seçenek açıksa)
    dilekçe aynı klasöre AYRI bir PDF olarak eklenir (``ExportResult.petition_pdf``; ek dosyası sınırına katılmaz).

    ``annex_titles`` verilmezse başlıklar plan öğelerindeki ``annex_title``'dan alınır.
    Hiçbir dosya ``cfg.output_dir`` dışına yazılmaz.
    ``cancel`` (KARAR K4): blok başına ve her çıktı dosyası yazılmadan önce iptal denetlenir;
    iptalde yarım yazılmış çıktılar silinip hata yeniden fırlatılır.
    """
    out_root = Path(cfg.output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    result = ExportResult()
    if not plan.items:
        result.warnings.append("Dışa aktarılacak ek bulunamadı.")
        return result

    _iptal_kontrol(cancel)
    if cfg.mode == ExportMode.UYAP_PACKED:
        from src.pdf_engine.uyap_packer import export_packed
        # 12.11 kararı: paket çıktısı alt klasörsüz, doğrudan çıktı klasörüne; dilekçe (seçenek açıksa) AYRI dosya.
        packed = export_packed(plan, cfg, annex_titles, cancel=cancel,
                               petition_pdf=petition_pdf, petition_label=petition_label)
        packed.warnings.extend(duplicate_notes(plan))
        return packed

    groups = _annex_groups(plan)
    titles = {n: (annex_titles or {}).get(n) or items[0].annex_title or f"EK-{n}" for n, items in groups.items()}
    warnings: list[str] = duplicate_notes(plan)
    warnings.extend(_dilekce_mod_uyarisi(cfg, petition_pdf))
    blocks: list[pymupdf.Document] = []
    pet_doc: Optional[pymupdf.Document] = None   # S27: başa eklenecek dilekçe (seçenek açıksa)
    yazilanlar: list[Path] = []          # KARAR K4: iptalde silinecek bu çalıştırmanın çıktıları
    gecici: list[Path] = []              # D3: bu çalıştırmanın kendi .tmp yolları
    yedekler: dict[Path, Path] = {}      # D3: üzerine yazılan çıktıların yedekleri (iptalde geri)
    oversized: list[Path] = []

    try:
        blocks = _render_blocks(plan, cfg, warnings, cancel=cancel)
        block_of = {id(it): blk for it, blk in zip(plan.items, blocks)}
        if cfg.wants_merged:
            merged_path = _inside(out_root / cfg.merged_filename, out_root)
            toc_pages = math.ceil(len(groups) / _TOC_LINES_PER_PAGE) if cfg.include_toc else 0
            pet_doc = _dilekce_ac(cfg, petition_pdf, warnings)
            pet_n = len(pet_doc) if pet_doc is not None else 0     # S27: kapalıyken 0 -> çıktı değişmez
            # 1) Sayfa yerleşimini hesapla
            entries: list[tuple[int, str, int, int]] = []
            pos = pet_n + toc_pages
            for n, items in groups.items():
                entries.append((n, titles[n], max(i.docs_in_annex for i in items), pos))
                pos += (1 if cfg.include_cover_pages else 0) + sum(len(block_of[id(i)]) for i in items)
            # 2) Fihrist + ara kapakları ayrı bir "çerçeve" belgede üret (fontlar yalnız burada
            #    alt kümeye indirilir; müvekkil belgelerinin fontlarına dokunulmaz)
            frame = pymupdf.open()
            for _ in range(toc_pages):
                frame.new_page(width=_A4.width, height=_A4.height)
            if toc_pages:
                _draw_toc_text(frame, toc_pages, entries, petition_label,
                               {n: its[0].annex_label for n, its in groups.items() if its[0].annex_label})
            cover_idx: dict[int, int] = {}
            if cfg.include_cover_pages:
                for n, items in groups.items():
                    cover_idx[n] = len(frame)
                    _draw_cover(frame.new_page(width=_A4.width, height=_A4.height), n, titles[n], items)
            ts.finalize_fonts(frame)
            # 3) Birleştir
            doc = pymupdf.open()
            if pet_n:
                doc.insert_pdf(pet_doc)
            if toc_pages:
                doc.insert_pdf(frame, from_page=0, to_page=toc_pages - 1)
            outline: list[list] = []
            if pet_n:
                outline.append([1, "Dilekçe", 1])
            if toc_pages:
                outline.append([1, "Ekler Fihristi", pet_n + 1])
            for n, items in groups.items():
                outline.append([1, baslik_satiri(items, titles[n]), len(doc) + 1])
                if cfg.include_cover_pages:
                    doc.insert_pdf(frame, from_page=cover_idx[n], to_page=cover_idx[n])
                for it in items:
                    if not (outline and outline[-1][0] == 2 and outline[-1][1] == it.stamp_text):
                        outline.append([2, it.stamp_text, len(doc) + 1])  # aynı belgenin parçaları tek yer imi
                    doc.insert_pdf(block_of[id(it)])
            frame.close()
            if toc_pages:
                _add_toc_links(doc, toc_pages, entries, pet_n)
            if pet_n:
                _dilekce_koprusunu_kur(doc, pet_n, petition_refs, entries, warnings)
            doc.set_toc(outline)
            _iptal_kontrol(cancel)
            if not _save(doc, merged_path, cfg, warnings, gecici, yedekler):
                oversized.append(merged_path)
            yazilanlar.append(merged_path)
            result.merged_pdf = merged_path
            result.total_pages = len(doc)
            doc.close()

        if cfg.wants_separate:
            sub = _inside(out_root / cfg.separate_subdir, out_root)
            sub.mkdir(parents=True, exist_ok=True)
            used: set[str] = set()
            genislik = _ek_no_genisligi(groups)
            duz_kalic = "{annex_number}" in cfg.separate_filename_pattern
            for n, items in groups.items():
                # Kalıpta biçim belirteçsiz "{annex_number}" varsa dolgu biz uygularız;
                # kullanıcı kendi belirtecini yazdıysa (ör. "{annex_number:03d}") int geçer.
                numara = str(n).zfill(genislik) if duz_kalic else n
                kalip = cfg.separate_filename_pattern
                if items[0].annex_label and "{annex_number" in kalip:
                    # P4: yabancı/tahkim etiketi dosya adında korunur ("Exhibit_C-1_Slug.pdf"); EK-N yerine geçer
                    ozel = etiket_dosya_adi(items[0].annex_label)
                    kalip = re.sub(r"EK-\{annex_number[^}]*\}", lambda _m: ozel, kalip, count=1)
                    if "{annex_number" in kalip:
                        kalip = re.sub(r"\{annex_number[^}]*\}", lambda _m: ozel, kalip)
                    if titles[n].strip() == items[0].annex_label:
                        kalip = kalip.replace("_{slug}", "").replace("{slug}", "")
                name = kalip.format(annex_number=numara, slug=slugify(titles[n]))
                name = re.sub(r'[\\/:*?"<>|]+', "_", name)
                if not name.lower().endswith(".pdf"):
                    name += ".pdf"
                base, k = name[:-4], 2
                while name.lower() in used:
                    name = f"{base}_{k}.pdf"
                    k += 1
                used.add(name.lower())
                gunluk_maske.belge_adi_kaydet(name)     # ek başlığından türer: günlükte etiket görünür
                path = _inside(sub / name, out_root)
                d = pymupdf.open()
                for it in items:
                    d.insert_pdf(block_of[id(it)])
                d.set_toc([[1, baslik_satiri(items, titles[n]), 1]] +
                          [[2, it.stamp_text, p] for it, p in _block_starts(items, block_of)])
                _iptal_kontrol(cancel)
                if not _save(d, path, cfg, warnings, gecici, yedekler):
                    oversized.append(path)
                yazilanlar.append(path)
                result.separate_files.append(path)
                if not cfg.wants_merged:
                    result.total_pages += len(d)
                d.close()
    except Exception:
        # KARAR K4: yalnız iptalde temizlik yapılır; diğer hataların davranışı değişmez.
        if cancel is not None and getattr(cancel, "cancelled", False):
            _kismi_ciktilari_sil(yazilanlar, gecici, yedekler)
            result.separate_files.clear()
            result.merged_pdf = None
        raise
    finally:
        _gecici_temizle(gecici)          # D3: başarılı yazımda da .tmp / yedek kalıntısı bırakma
        for b in blocks:
            b.close()
        if pet_doc is not None:
            pet_doc.close()

    limit = cfg.max_file_size_mb
    for p in oversized:
        mb = mb_ondalik(p.stat().st_size)
        why = "sıkıştırmaya rağmen" if cfg.compress else "(sıkıştırma kapalı)"
        warnings.append(
            f"UYARI: {p.name} {why} {mb:.1f} MB; UYAP sınırı {limit:g} MB. "
            "Yüklemeden önce dosyayı bölmeniz veya sıkıştırmayı açmanız gerekebilir."
        )
    result.oversized_files = oversized
    result.warnings = warnings
    return result


# --------------------------------------------------------------------------- #
# S27 (P3): dilekçeyi birleşik PDF'in başına ekleme + EK-N atıflarını eklere bağlama
# (mantık src/pdf_engine/dilekce_koprusu.py'de; burada yalnız ince, yerel sarmalayıcılar)
# --------------------------------------------------------------------------- #


def _dilekce_mod_uyarisi(cfg: ExportConfig, petition_pdf: Optional[Path]) -> list[str]:
    """Seçenek açık ama çıktı türü dilekçeyi yazmıyorsa (Ayrı klasör) tek satırlık Türkçe not.

    Birleşik PDF dilekçeyi başa ekler; UYAP paketi (12.11) dilekçeyi çıktı klasörüne ayrı dosya olarak yazar."""
    if (not (cfg.include_petition and petition_pdf is not None) or cfg.wants_merged
            or cfg.mode == ExportMode.UYAP_PACKED):
        return []
    return ["Dilekçe yalnız birleşik PDF'in başına (ya da UYAP paketinde ayrı dosya olarak) eklenir; seçtiğiniz "
            "çıktı türünde dilekçe eklenmedi (UYAP'ta dilekçe ayrı yüklenir)."]


def _dilekce_ac(cfg: ExportConfig, petition_pdf: Optional[Path], warnings: list[str]) -> Optional[pymupdf.Document]:
    """Seçenek açık ve dilekçe PDF'i varsa açık ``pymupdf.Document`` döner; aksi halde (ya da açılamazsa) None."""
    if not (cfg.include_petition and petition_pdf is not None):
        return None
    try:
        d = pymupdf.open(petition_pdf)
    except Exception as exc:  # noqa: BLE001 - bozuk dilekçe PDF'i çıktıyı engellemesin
        log.warning("Dilekçe PDF'i açılamadı (%s)", type(exc).__name__)
        warnings.append("Dilekçe PDF'i açılamadığı için birleşik PDF'e eklenmedi.")
        return None
    if len(d) == 0:
        d.close()
        return None
    return d


def _dilekce_koprusunu_kur(doc: pymupdf.Document, pet_n: int,
                           refs: Optional[Sequence[tuple[int, AnnexReference]]],
                           entries: list[tuple[int, str, int, int]], warnings: list[str]) -> None:
    """Dilekçe sayfalarındaki EK-N atıflarını ekin ilk sayfasına bağlar (hedefler: fihrist girdileriyle aynı)."""
    from src.pdf_engine import dilekce_koprusu

    hedefler = {n: target for n, _t, _d, target in entries}
    sonuc = dilekce_koprusu.baglantilari_ekle(doc, 0, pet_n, list(refs or []), hedefler)
    if sonuc.bulunamayan:       # yalnız sayı: dilekçe metni uyarıya girmez
        warnings.append(f"Dilekçedeki {sonuc.bulunamayan} ek atfı sayfada bulunamadığı için ekine bağlanamadı.")


def _block_starts(items: list[ExportPlanItem], block_of: dict) -> list[tuple[ExportPlanItem, int]]:
    out, pos = [], 1
    for it in items:
        out.append((it, pos))
        pos += len(block_of[id(it)])
    return out
